#!/usr/bin/env python3
"""Snapshot de CONTEUDO + rollback aprovado de missao (Q4, stdlib).

O snapshot do mission_guard e manifesto de hash: detecta o que mudou,
mas nao restaura nada (hash nao e conteudo). Este modulo guarda copia
limitada dos arquivos antes da missao e restaura SO com aprovacao
explicita por acao (flag --aprovado + id da tarefa), nunca automatico.

Regras: mesmos excludes do mission_guard (segredo nunca copiado),
symlink pulado, teto por arquivo e total declarados no manifesto
(arquivo fora do teto entra como nao_restauravel, nao some em
silencio), sha256 inteiro conferido antes de restaurar (snapshot
adulterado = recusa), escrita atomica por arquivo, estado atual
sobrescrito vai pra pre-rollback/ antes, arquivo ADICIONADO pela
missao so e apagado com --incluir-adicionados explicito.
Retencao (rodada 32): podar_snapshots mantem os N mais novos e apaga
os alem do teto ou mais velhos que o limite de idade; diretorio sem
manifesto valido (ou symlink) nunca e apagado, so declarado ignorado;
id protegido (missao viva) nunca sai.

Rodada 65 (provado antes): a lista nao_restauraveis nao tinha teto --
20.000 diretorios geravam manifesto de 1,1 MiB, acima do teto de
leitura de 1 MiB, e o preview do proprio snapshot quebrava; arquivo
adicionado symlink era copiado pelo alvo (conteudo de fora entrava no
pre-rollback), FIFO crashava no meio do restaurar e diretorio trocado
por symlink fazia o restaurar escrever FORA da raiz. Agora: varredura
com teto de entradas e ordem deterministica, manifesto que cabe no
proprio teto (lista cortada com total declarado; snapshot truncado =
lista de adicionados NAO confiavel e --incluir-adicionados recusa,
porque arquivo pre-existente fora da lista pareceria "da missao"),
copia/hash sempre O_NOFOLLOW+regular com teto em streaming,
adicionado symlink/nao-regular/grande vira recusado declarado (nunca
copiado nem apagado), pai symlink na raiz recusa em preflight antes
de tocar em qualquer arquivo, estado atual gigante (>32 MiB) recusa
nomeado em vez de encher o disco no pre-rollback, task_id validado
(sem separador/..: id vira caminho).
Rodada 70 (provado antes): irmao da rodada 69 no rollback -- symlink
de diretorio e pasta vazia nao entravam em snapshot nem preview
(escrita atraves do link, link/pasta adicionados e retarget davam
preview vazio com adicionadosConfiavel=true) e diretorio nao contava
no teto de entradas (3.000 pastas vazias = 0 entradas: varredura sem
teto de verdade). Agora diretorio conta no teto nos dois walks, dir
sem acesso conta e trunca, symlink de dir pre-existente e declarado
nao-restauravel com hash do alvo (retarget vira
alterados_nao_restauraveis, nunca seguido nem apagado), pasta vazia
pre-existente e registrada (removida = recriar_diretorios no
restaurar aprovado; lista com teto e total declarado), diretorio
adicionado (vazio ou nao) e recusado declarado em vez de invisivel,
recusados_adicionados tem teto com total, e --incluir-adicionados
recusa tambem quando a varredura do PREVIEW truncou (antes apagava a
lista parcial em silencio).
CLI: snapshot RAIZ STATE ID | preview STATE ID | restaurar STATE ID --aprovado [--incluir-adicionados] | podar STATE [--manter N] [--dias N]
"""
import hashlib, json, os, re, shutil, stat, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mission_guard import EXCLUDE_DIRS, EXCLUDE_RE  # noqa: E402
from leitura_limitada import ler_json_limitado  # noqa: E402

MAX_FILE = 2 * 1024 * 1024
MAX_TOTAL = 32 * 1024 * 1024
MAX_FILES = 400
MAX_ENTRADAS_WALK = 20000  # rodada 65: mesmo teto do manifest (rodada 64)
MAX_NAO_LISTADOS = 400     # rodada 65: manifesto cabe no teto de leitura
MAX_PRE_ROLLBACK = 32 * 1024 * 1024  # copia do estado atual, por arquivo
MANIFESTO_MAX_BYTES = 1024 * 1024  # rodada 44: <=400 arquivos cabem folgado
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _validar_task_id(task_id):
    if not isinstance(task_id, str) or not _TASK_ID_RE.match(task_id) \
            or task_id in (".", ".."):
        raise ValueError(f"task_id recusado: {task_id!r}")
    return task_id


def _abrir_regular(path):
    """fd O_NOFOLLOW de arquivo regular, ou ValueError nomeado.

    Fecha symlink/FIFO/device e a troca entre lstat e abertura: quem
    chama le no maximo o teto declarado, nunca o alvo de um link."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0))
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"nao e arquivo regular: {path}")
        return fd, st
    except BaseException:
        os.close(fd)
        raise


def _sha_regular(path, teto):
    """sha256 de regular <= teto, ou None (ausente/link/grande/erro)."""
    try:
        fd, st = _abrir_regular(path)
    except (OSError, ValueError):
        return None
    try:
        if st.st_size > teto:
            return None
        h = hashlib.sha256(); total = 0
        while True:
            pedaco = os.read(fd, min(65536, teto + 1 - total))
            if not pedaco:
                break
            total += len(pedaco)
            if total > teto:
                return None
            h.update(pedaco)
        return h.hexdigest()
    finally:
        os.close(fd)


def _garantir_dirs(base, rel_dir):
    """mkdir -p de base/rel_dir recusando componente symlink/nao-dir."""
    if os.path.islink(base):
        raise ValueError(f"diretorio symlink recusado: {base}")
    os.makedirs(base, exist_ok=True)
    atual = base
    for parte in rel_dir.split(os.sep) if rel_dir else []:
        if parte in ("", "."):
            continue
        atual = os.path.join(atual, parte)
        if os.path.islink(atual):
            raise ValueError(f"diretorio symlink recusado: {atual}")
        if os.path.isdir(atual):
            continue
        if os.path.lexists(atual):
            raise ValueError(f"caminho nao e diretorio: {atual}")
        os.mkdir(atual)
    return atual


def _copiar_limitado(origem, base_destino, rel, teto):
    """Copia regular (sem seguir link) p/ base_destino/rel com teto.

    Retorna (size, sha256). Acima do teto ou nao-regular: ValueError
    e nenhum parcial fica no destino."""
    fd, st = _abrir_regular(origem)
    try:
        if st.st_size > teto:
            raise ValueError(f"arquivo acima do teto de {teto} bytes: {origem}")
        destino = os.path.join(
            _garantir_dirs(base_destino, os.path.dirname(rel)),
            os.path.basename(rel))
        if os.path.islink(destino):
            raise ValueError(f"destino symlink recusado: {destino}")
        out = os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_TRUNC
                      | getattr(os, "O_NOFOLLOW", 0), 0o600)
        h = hashlib.sha256(); total = 0
        try:
            while True:
                pedaco = os.read(fd, min(65536, teto + 1 - total))
                if not pedaco:
                    break
                total += len(pedaco)
                if total > teto:
                    raise ValueError(
                        f"arquivo cresceu alem do teto de {teto} bytes: {origem}")
                h.update(pedaco)
                os.write(out, pedaco)
        except BaseException:
            os.close(out)
            try:
                os.remove(destino)
            except OSError:
                pass
            raise
        os.close(out)
        return total, h.hexdigest()
    finally:
        os.close(fd)


def _safe_rel(rel):
    return bool(rel) and not rel.startswith("/") and ".." not in rel.split(os.sep)


def _pai_symlink(root, rel):
    """Componente pai de root/rel que e symlink, ou None."""
    atual = root
    for parte in os.path.dirname(rel).split(os.sep) if os.path.dirname(rel) else []:
        atual = os.path.join(atual, parte)
        if os.path.islink(atual):
            return atual
    return None


def snapshot_conteudo(root, state_dir, task_id):
    _validar_task_id(task_id)
    root = os.path.realpath(root)
    dest = os.path.join(state_dir, "rollback", task_id)
    if os.path.islink(dest):
        raise ValueError(f"destino do snapshot e symlink: {dest}")
    files_dir = os.path.join(dest, "arquivos")
    if os.path.islink(files_dir):
        raise ValueError(f"destino do snapshot e symlink: {files_dir}")
    os.makedirs(files_dir, exist_ok=True)
    manifesto = {"taskId": task_id, "ts": int(time.time()), "root": root,
                 "arquivos": {}, "nao_restauraveis": [],
                 "diretorios_vazios": []}
    total = 0; entradas = 0; truncado = False; nao_total = 0
    vazios_total = 0; sem_acesso = 0

    def declarar_nao(rel, motivo, size=None, alvo_sha=None):
        nonlocal nao_total
        nao_total += 1
        if len(manifesto["nao_restauraveis"]) < MAX_NAO_LISTADOS:
            item = {"rel": rel, "motivo": motivo}
            if size is not None:
                item["size"] = size
            if alvo_sha is not None:
                item["alvoSha256"] = alvo_sha
            manifesto["nao_restauraveis"].append(item)

    def _sem_acesso(_e):
        nonlocal sem_acesso, truncado
        sem_acesso += 1
        truncado = True  # conteudo invisivel: adicionados nao confiavel

    for base, dirs, files in os.walk(root, onerror=_sem_acesso):
        descer = []
        for dname in sorted(dirs):
            entradas += 1
            if entradas > MAX_ENTRADAS_WALK:
                truncado = True
                break
            p = os.path.join(base, dname)
            rel = os.path.relpath(p, root)
            if os.path.islink(p):
                # Rodada 70: era filtrado em silencio. Declarado com
                # hash da string do alvo (destino nunca aberto).
                if not EXCLUDE_RE.search(rel):
                    try:
                        alvo = hashlib.sha256(os.readlink(p).encode(
                            "utf-8", "surrogateescape")).hexdigest()
                    except OSError:
                        alvo = None
                    declarar_nao(rel, "symlink_diretorio", alvo_sha=alvo)
                continue
            if dname in EXCLUDE_DIRS:
                continue
            descer.append(dname)
            if EXCLUDE_RE.search(rel):
                continue
            try:
                with os.scandir(p) as it:
                    vazia = next(it, None) is None
            except OSError:
                vazia = False  # walk conta sem_acesso ao descer
            if vazia:
                vazios_total += 1
                if len(manifesto["diretorios_vazios"]) < MAX_NAO_LISTADOS:
                    manifesto["diretorios_vazios"].append(rel)
        dirs[:] = descer
        if entradas > MAX_ENTRADAS_WALK:
            break
        for nome in sorted(files):
            entradas += 1
            if entradas > MAX_ENTRADAS_WALK:
                truncado = True
                break
            p = os.path.join(base, nome)
            rel = os.path.relpath(p, root)
            if EXCLUDE_RE.search(rel):
                continue  # segredo: nem copia, nem lista
            if len(manifesto["arquivos"]) >= MAX_FILES:
                truncado = True
                declarar_nao(rel, "max_files")
                continue
            try:
                st = os.lstat(p)
            except OSError:
                declarar_nao(rel, "ilegivel")
                continue
            if not stat.S_ISREG(st.st_mode):
                alvo = None
                if stat.S_ISLNK(st.st_mode):
                    try:
                        alvo = hashlib.sha256(os.readlink(p).encode(
                            "utf-8", "surrogateescape")).hexdigest()
                    except OSError:
                        alvo = None
                declarar_nao(rel, "symlink_ou_nao_regular", alvo_sha=alvo)
                continue
            size = st.st_size
            if size > MAX_FILE or total + size > MAX_TOTAL:
                declarar_nao(rel, "teto_tamanho", size)
                continue
            try:
                copiado, sha = _copiar_limitado(
                    p, files_dir, rel, min(MAX_FILE, MAX_TOTAL - total))
            except (OSError, ValueError):
                declarar_nao(rel, "ilegivel_ou_cresceu", size)
                continue
            manifesto["arquivos"][rel] = {"size": copiado, "sha256": sha}
            total += copiado
        if entradas > MAX_ENTRADAS_WALK:
            break
    manifesto["totalBytes"] = total
    manifesto["varredura"] = {
        "entradas": entradas, "truncado": truncado,
        "limiteArquivos": MAX_FILES, "semAcesso": sem_acesso,
        "naoRestauraveisTotal": nao_total,
        "naoRestauraveisListados": len(manifesto["nao_restauraveis"]),
        "diretoriosVaziosTotal": vazios_total,
        "diretoriosVaziosListados": len(manifesto["diretorios_vazios"])}
    # Manifesto tem que caber no proprio teto de leitura: corta as
    # listas declaradas (totais ja registrados) antes de desistir.
    texto = json.dumps(manifesto, ensure_ascii=False)
    while len(texto.encode("utf-8")) > MANIFESTO_MAX_BYTES and (
            manifesto["nao_restauraveis"] or manifesto["diretorios_vazios"]):
        for chave, campo in (("nao_restauraveis", "naoRestauraveisListados"),
                             ("diretorios_vazios",
                              "diretoriosVaziosListados")):
            if manifesto[chave]:
                manifesto[chave] = manifesto[chave][:len(manifesto[chave]) // 2]
                manifesto["varredura"][campo] = len(manifesto[chave])
        texto = json.dumps(manifesto, ensure_ascii=False)
    if len(texto.encode("utf-8")) > MANIFESTO_MAX_BYTES:
        raise ValueError("manifesto passa do teto de leitura mesmo sem a "
                         "lista de nao-restauraveis; snapshot recusado")
    tmp = os.path.join(dest, "manifesto.json.tmp")
    if os.path.islink(tmp) or os.path.islink(os.path.join(dest, "manifesto.json")):
        raise ValueError(f"manifesto symlink recusado em {dest}")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(texto)
    os.replace(tmp, os.path.join(dest, "manifesto.json"))
    return manifesto


def _carregar(state_dir, task_id):
    _validar_task_id(task_id)
    dest = os.path.join(state_dir, "rollback", task_id)
    m = ler_json_limitado(os.path.join(dest, "manifesto.json"),
                          MANIFESTO_MAX_BYTES)
    if not isinstance(m, dict) or not isinstance(m.get("root"), str) \
            or not isinstance(m.get("arquivos"), dict) \
            or not isinstance(m.get("nao_restauraveis"), list) \
            or not isinstance(m.get("diretorios_vazios", []), list) \
            or not all(isinstance(x, str)
                       for x in m.get("diretorios_vazios", [])):
        raise ValueError(f"manifesto invalido: {dest}/manifesto.json")
    return dest, m


def _adicionados_confiavel(m):
    """Snapshot truncado: pre-existente fora da lista pareceria da
    missao. Legado sem varredura: lista era completa, exceto o marcador
    "(teto de arquivos)" do corte antigo."""
    varredura = m.get("varredura")
    if isinstance(varredura, dict):
        return not varredura.get("truncado") and \
            varredura.get("naoRestauraveisTotal", 0) <= \
            varredura.get("naoRestauraveisListados", 0)
    return not any(isinstance(n, dict) and n.get("motivo") == "max_files"
                   for n in m["nao_restauraveis"])


def preview(state_dir, task_id):
    dest, m = _carregar(state_dir, task_id)
    root = m["root"]
    vazios = [x for x in m.get("diretorios_vazios", []) if _safe_rel(x)]
    out = {"taskId": task_id, "restaurar": [], "apagar_se_incluir": [],
           "recusados_adicionados": [], "recriar_diretorios": [],
           "alterados_nao_restauraveis": [],
           "nao_restauraveis": m["nao_restauraveis"], "adulterados": [],
           "adicionadosConfiavel": _adicionados_confiavel(m)}
    recusados_total = 0

    def recusar(rel, motivo, size=None):
        nonlocal recusados_total
        recusados_total += 1
        if len(out["recusados_adicionados"]) < MAX_NAO_LISTADOS:
            item = {"rel": rel, "motivo": motivo}
            if size is not None:
                item["size"] = size
            out["recusados_adicionados"].append(item)

    for rel, meta in sorted(m["arquivos"].items()):
        if not isinstance(meta, dict) \
                or not isinstance(meta.get("size"), int) \
                or not isinstance(meta.get("sha256"), str) \
                or not _safe_rel(rel):
            out["adulterados"].append(rel)
            continue
        guardado = os.path.join(dest, "arquivos", rel)
        # Tamanho diferente ja prova diferenca: nao hasheia arquivo que
        # cresceu sem teto (rodada 43, mesma auditoria do mission_guard).
        if _sha_regular(guardado, meta["size"]) != meta["sha256"]:
            out["adulterados"].append(rel)
            continue
        atual = os.path.join(root, rel)
        if _sha_regular(atual, meta["size"]) != meta["sha256"]:
            out["restaurar"].append(rel)
    # Pasta vazia pre-existente removida = recriar; substituida por
    # nao-diretorio = recusado declarado (o arquivo no lugar entra
    # como adicionado normal abaixo, vazios nao sao "conhecidos").
    for rel in vazios:
        atual = os.path.join(root, rel)
        if not os.path.lexists(atual):
            if _pai_symlink(root, rel):
                recusar(rel, "pai_symlink")
            else:
                out["recriar_diretorios"].append(rel)
        elif os.path.islink(atual) or not os.path.isdir(atual):
            recusar(rel, "diretorio_vazio_substituido")
    nao_por_rel = {n["rel"]: n for n in m["nao_restauraveis"]
                   if isinstance(n, dict) and isinstance(n.get("rel"), str)}
    conhecidos = set(m["arquivos"]) | set(nao_por_rel)
    dirs_conhecidos = set(vazios)
    for rel in conhecidos | set(vazios):
        pai = os.path.dirname(rel)
        while pai:
            dirs_conhecidos.add(pai)
            pai = os.path.dirname(pai)

    def conferir_link(rel, p):
        # Link pre-existente com alvo trocado: declarado, nao seguido.
        meta = nao_por_rel.get(rel)
        if meta and isinstance(meta.get("alvoSha256"), str):
            try:
                atual = hashlib.sha256(os.readlink(p).encode(
                    "utf-8", "surrogateescape")).hexdigest()
            except OSError:
                atual = None
            if atual != meta["alvoSha256"]:
                out["alterados_nao_restauraveis"].append(
                    {"rel": rel, "motivo": "link_retarget"})

    entradas = 0; truncado = False; sem_acesso = 0

    def _sem_acesso(_e):
        nonlocal sem_acesso, truncado
        sem_acesso += 1
        truncado = True

    for base, dirs, files in os.walk(root, onerror=_sem_acesso):
        descer = []
        for dname in sorted(dirs):
            entradas += 1
            if entradas > MAX_ENTRADAS_WALK:
                truncado = True
                break
            p = os.path.join(base, dname)
            rel = os.path.relpath(p, root)
            if os.path.islink(p):
                if rel in nao_por_rel:
                    conferir_link(rel, p)
                elif not EXCLUDE_RE.search(rel):
                    recusar(rel, "symlink_diretorio")
                continue
            if dname in EXCLUDE_DIRS:
                continue
            descer.append(dname)
            if rel in dirs_conhecidos or EXCLUDE_RE.search(rel):
                continue
            # Diretorio que o snapshot nao conhecia: adicionado (ou
            # pre-existente so com segredo/excluido dentro). Declarado
            # recusado: rollback nao apaga diretorio, nem vazio.
            try:
                with os.scandir(p) as it:
                    vazia = next(it, None) is None
            except OSError:
                vazia = False
            recusar(rel, "diretorio_vazio" if vazia
                    else "diretorio_adicionado")
        dirs[:] = descer
        if entradas > MAX_ENTRADAS_WALK:
            break
        for nome in sorted(files):
            entradas += 1
            if entradas > MAX_ENTRADAS_WALK:
                truncado = True
                break
            rel = os.path.relpath(os.path.join(base, nome), root)
            if rel in conhecidos:
                if os.path.islink(os.path.join(base, nome)):
                    conferir_link(rel, os.path.join(base, nome))
                continue
            if EXCLUDE_RE.search(rel):
                continue
            try:
                st = os.lstat(os.path.join(base, nome))
            except OSError:
                recusar(rel, "ilegivel")
                continue
            if not stat.S_ISREG(st.st_mode):
                # Symlink/FIFO/device: nunca copiar pelo alvo nem
                # apagar as cegas; declarado, fica onde esta.
                recusar(rel, "symlink_ou_nao_regular")
            elif st.st_size > MAX_FILE:
                # Sem copia pre-rollback completa nao apaga.
                recusar(rel, "teto_tamanho", st.st_size)
            else:
                out["apagar_se_incluir"].append(rel)
        if entradas > MAX_ENTRADAS_WALK:
            break
    out["apagar_se_incluir"].sort()
    out["recriar_diretorios"].sort()
    out["varredura"] = {"entradas": entradas, "truncado": truncado,
                        "semAcesso": sem_acesso,
                        "recusadosTotal": recusados_total,
                        "recusadosListados":
                            len(out["recusados_adicionados"])}
    return out


def restaurar(state_dir, task_id, aprovado=False, incluir_adicionados=False):
    if not aprovado:
        raise PermissionError("rollback exige aprovacao explicita por acao (--aprovado)")
    dest, m = _carregar(state_dir, task_id)
    p = preview(state_dir, task_id)
    if p["adulterados"]:
        raise ValueError(f"snapshot adulterado, recuso restaurar: {p['adulterados']}")
    if incluir_adicionados and not p["adicionadosConfiavel"]:
        raise ValueError("snapshot truncado: lista de adicionados nao e "
                         "confiavel (pre-existente fora da lista pareceria "
                         "da missao); recuso --incluir-adicionados")
    if incluir_adicionados and p["varredura"]["truncado"]:
        # Rodada 70: preview truncado = lista parcial; apagar so o
        # que coube fingia rollback completo dos adicionados.
        raise ValueError("varredura do preview truncada: lista de "
                         "adicionados parcial; recuso "
                         "--incluir-adicionados")
    root = m["root"]
    # Preflight inteiro antes de tocar: pai symlink escreveria fora da
    # raiz, caminho recusado e estado atual gigante idem -- nada de
    # restaurar metade e crashar no meio sem declarar.
    for rel in p["restaurar"]:
        if not _safe_rel(rel) or EXCLUDE_RE.search(rel):
            raise ValueError(f"caminho recusado no manifesto: {rel}")
        pai = _pai_symlink(root, rel)
        if pai:
            raise ValueError(f"diretorio symlink na raiz, recuso restaurar "
                             f"{rel}: {pai}")
        atual = os.path.join(root, rel)
        try:
            st = os.lstat(atual)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and st.st_size > MAX_PRE_ROLLBACK:
            raise ValueError(f"estado atual de {rel} tem {st.st_size} bytes "
                             f"(> teto pre-rollback {MAX_PRE_ROLLBACK}); "
                             "recuso sobrescrever sem copia completa")
    for rel in p["recriar_diretorios"]:
        if not _safe_rel(rel) or _pai_symlink(root, rel):
            raise ValueError(f"caminho recusado p/ recriar diretorio: {rel}")
    pre = os.path.join(dest, "pre-rollback")
    restaurados, apagados, recusados = [], [], []
    recriados = []
    for rel in p["recriar_diretorios"]:
        _garantir_dirs(root, rel)
        recriados.append(rel)
    for rel in p["restaurar"]:
        atual = os.path.join(root, rel)
        if os.path.lexists(atual) and stat.S_ISREG(os.lstat(atual).st_mode):
            _copiar_limitado(atual, pre, rel, MAX_PRE_ROLLBACK)
        _garantir_dirs(root, os.path.dirname(rel))
        tmp_rel = rel + ".rollback-tmp"
        _copiar_limitado(os.path.join(dest, "arquivos", rel),
                         root, tmp_rel, MAX_FILE)
        os.replace(os.path.join(root, tmp_rel), atual)
        restaurados.append(rel)
    if incluir_adicionados:
        for rel in p["apagar_se_incluir"]:
            if not _safe_rel(rel) or _pai_symlink(root, rel):
                recusados.append({"rel": rel, "motivo": "caminho_recusado"})
                continue
            atual = os.path.join(root, rel)
            try:
                _copiar_limitado(atual, os.path.join(pre, "adicionados"),
                                 rel, MAX_FILE)
            except (OSError, ValueError) as e:
                recusados.append({"rel": rel, "motivo": str(e)})
                continue  # sem copia completa, nao apaga
            os.remove(atual)
            apagados.append(rel)
    return {"restaurados": restaurados, "apagados": apagados,
            "recusados": recusados, "diretoriosRecriados": recriados,
            "recusadosAdicionados": p["recusados_adicionados"],
            "alteradosNaoRestauraveis": p["alterados_nao_restauraveis"],
            "varreduraTruncada": p["varredura"]["truncado"],
            "preRollback": pre if (restaurados or apagados) else None}


def podar_snapshots(state_dir, manter=20, max_idade_dias=30,
                    proteger=(), agora=None):
    """Apaga snapshot velho/excedente; nunca o protegido nem o invalido."""
    base = os.path.join(state_dir, "rollback")
    out = {"removidos": [], "mantidos": [], "ignorados": []}
    if not os.path.isdir(base) or os.path.islink(base):
        return out
    agora = int(time.time()) if agora is None else agora
    proteger = set(proteger)
    validos = []
    for nome in sorted(os.listdir(base)):
        dest = os.path.join(base, nome)
        try:
            if os.path.islink(dest) or not os.path.isdir(dest):
                raise ValueError("nao e diretorio regular")
            m = ler_json_limitado(os.path.join(dest, "manifesto.json"),
                                  MANIFESTO_MAX_BYTES)
            if not isinstance(m, dict) or m.get("taskId") != nome \
                    or not isinstance(m.get("ts"), int):
                raise ValueError("manifesto nao confere com o diretorio")
        except (OSError, ValueError):
            out["ignorados"].append(nome)  # sem prova, nao apaga
            continue
        validos.append((m["ts"], nome))
    validos.sort(reverse=True)  # mais novo primeiro
    limite = agora - max_idade_dias * 86400
    for i, (ts, nome) in enumerate(validos):
        if nome in proteger or (i < manter and ts >= limite):
            out["mantidos"].append(nome)
            continue
        shutil.rmtree(os.path.join(base, nome))
        out["removidos"].append(nome)
    return out


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    try:
        if cmd == "snapshot":
            m = snapshot_conteudo(argv[2], argv[3], argv[4])
            print(json.dumps({"taskId": m["taskId"], "arquivos": len(m["arquivos"]),
                              "totalBytes": m["totalBytes"],
                              "varredura": m["varredura"],
                              "naoRestauraveis": m["nao_restauraveis"]}, ensure_ascii=False))
        elif cmd == "preview":
            print(json.dumps(preview(argv[2], argv[3]), ensure_ascii=False))
        elif cmd == "restaurar":
            r = restaurar(argv[2], argv[3], aprovado="--aprovado" in argv,
                          incluir_adicionados="--incluir-adicionados" in argv)
            print(json.dumps(r, ensure_ascii=False))
        elif cmd == "podar":
            def _opt(flag, padrao):
                return int(argv[argv.index(flag) + 1]) if flag in argv else padrao
            print(json.dumps(podar_snapshots(
                argv[2], manter=_opt("--manter", 20),
                max_idade_dias=_opt("--dias", 30)), ensure_ascii=False))
        else:
            print(__doc__)
            return 2
    except (PermissionError, ValueError, OSError, IndexError) as e:
        print(f"recusado: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
