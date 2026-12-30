#!/usr/bin/env python3
"""Q3 backend: @arquivo somente leitura com allowlist de pastas.

Fail-closed: sem config valida (ou sem pastas), nada e buscado nem lido.
A config mora fora do repo (~/.config/hella-app/contexto-pastas.json) e as
pastas sao escolha do usuário; este modulo nunca cria a config.

Garantias:
- caminho resolvido (realpath) precisa estar dentro de uma pasta permitida
  -> symlink pra fora e recusado, ".." nao escapa;
- segredo nunca sai: nome padrao de segredo (.env*, chave, token, credential)
  e diretorio sensivel (.ssh/.aws/.gnupg) sao recusados mesmo dentro da
  allowlist, e conteudo com cara de credencial (chave privada, AKIA, sk-,
  Bearer, api_key=valor...) tambem -- nome inocente nao protege;
- teto de bytes e de tokens aproximados (chars/4) declarados; corte vem
  marcado truncado=True com os totais, nunca silencioso;
- binario / nao-UTF8 recusado com motivo, nao despejado no composer;
- busca nao lista segredo nem entra em .git/node_modules/__pycache__.
Somente leitura: nenhuma funcao escreve.
"""
import argparse, codecs, json, os, re, stat, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from leitura_limitada import ler_json_limitado  # noqa: E402

CONFIG_PADRAO = os.path.expanduser("~/.config/hella-app/contexto-pastas.json")
CONFIG_MAX_BYTES = 256 * 1024  # rodada 44: lista de pastas cabe folgado
TETO_BYTES_PADRAO = 64 * 1024
TETO_TOKENS_PADRAO = 16000
MAX_ENTRADAS_BUSCA = 20000
# rodada 68: teto da config tem teto proprio -- config com 10**12 fazia
# ler() tentar alocar o arquivo inteiro; busca contava so arquivos.
TETO_BYTES_MAX = 1024 * 1024
TETO_TOKENS_MAX = 64000
LIMITE_BUSCA_MAX = 100
DIRS_IGNORADOS = {".git", "node_modules", "__pycache__", ".venv", "venv"}
DIRS_SENSIVEIS = {".ssh", ".aws", ".gnupg"}
NOME_SECRETO = re.compile(
    r"(^\.env($|\.)|^\.envrc$|^\.(npmrc|pypirc)$|^auth\.json$"
    r"|\.(pem|key|p12|pfx|keystore|jks|kdbx)$|^id_(rsa|ed25519|ecdsa|dsa)"
    r"|token|secret|credential|passwd|password|\.netrc$|a2a.*\.json$)",
    re.IGNORECASE)
# Rodada 79: conteudo so barrava cabecalho de chave privada -- notas.md
# com AKIA/sk-/api_key=valor dentro da pasta permitida entrava no
# composer. Mesmos padroes do CARA_DE_CHAVE de conferida_pos.py (rodada
# 78), duplicados de proposito pra nao acoplar o deploy deste modulo;
# mencao sem valor ("token do A2A") nao recusa. Recusa o arquivo inteiro
# (nao redige): placeholder tipo api_key=<sua-chave> tambem recusa --
# fail-closed declarado, motivo nomeado deixa o usuário decidir.
CARA_DE_CHAVE = re.compile(
    r"(sk-[A-Za-z0-9_-]{16,}|ctx7sk-[A-Za-z0-9_-]{8,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|glpat-[A-Za-z0-9_-]{16,}|hf_[A-Za-z0-9]{20,}|npm_[A-Za-z0-9]{20,}"
    r"|AKIA[0-9A-Z]{16}|AIza[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\bBearer\s+[A-Za-z0-9._~+/=-]{16,}"
    r"|://[^/\s:@]+:[^/\s@]{4,}@"
    r"|\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|password|passwd"
    r"|senha|secret|token)\s*[:=]\s*[^\s'\"]{8,})",
    re.IGNORECASE)


class Recusa(Exception):
    """Recusa honesta com motivo; nunca carrega conteudo do arquivo."""


def carregar_config(caminho=CONFIG_PADRAO):
    """Config ausente/invalida = nenhuma pasta (fail-closed), tetos padrao."""
    cfg = {"pastas_permitidas": [], "teto_bytes": TETO_BYTES_PADRAO,
           "teto_tokens_aprox": TETO_TOKENS_PADRAO, "config_ok": False}
    try:
        bruto = ler_json_limitado(caminho, CONFIG_MAX_BYTES)
    except (OSError, ValueError):
        return cfg
    if not isinstance(bruto, dict):
        return cfg
    pastas = bruto.get("pastas_permitidas")
    if isinstance(pastas, list):
        cfg["pastas_permitidas"] = [
            os.path.realpath(os.path.expanduser(p)) for p in pastas
            if isinstance(p, str) and os.path.isdir(os.path.expanduser(p))]
    for chave in ("teto_bytes", "teto_tokens_aprox"):
        valor = bruto.get(chave)
        if isinstance(valor, int) and not isinstance(valor, bool) and valor > 0:
            teto = TETO_BYTES_MAX if chave == "teto_bytes" else TETO_TOKENS_MAX
            cfg[chave] = min(valor, teto)
    cfg["config_ok"] = True
    return cfg


def _e_secreto(caminho_real):
    partes = caminho_real.split(os.sep)
    if any(p in DIRS_SENSIVEIS for p in partes):
        return True
    return bool(NOME_SECRETO.search(os.path.basename(caminho_real)))


def _raiz_de(caminho_real, cfg):
    for raiz in cfg["pastas_permitidas"]:
        if caminho_real == raiz or caminho_real.startswith(raiz + os.sep):
            return raiz
    return None


def buscar(consulta, cfg, limite=20):
    """Busca por trecho do nome dentro das pastas permitidas."""
    consulta = (consulta or "").strip().lower()
    limite = max(1, min(int(limite), LIMITE_BUSCA_MAX))
    achados, entradas, truncado = [], 0, False
    for raiz in cfg["pastas_permitidas"]:
        for dirpath, dirnames, filenames in os.walk(raiz):
            dirnames[:] = sorted(
                d for d in dirnames
                if d not in DIRS_IGNORADOS and d not in DIRS_SENSIVEIS)
            # rodada 68: diretorio tambem conta -- arvore de pastas vazias
            # andava sem teto (so arquivo contava).
            entradas += len(dirnames)
            if entradas > MAX_ENTRADAS_BUSCA:
                truncado = True
                break
            for nome in sorted(filenames):
                entradas += 1
                if entradas > MAX_ENTRADAS_BUSCA:
                    truncado = True
                    break
                if consulta and consulta not in nome.lower():
                    continue
                real = os.path.realpath(os.path.join(dirpath, nome))
                if _raiz_de(real, cfg) is None or _e_secreto(real):
                    continue
                try:
                    tamanho = os.path.getsize(real)
                except OSError:
                    continue
                achados.append({
                    "caminho": real,
                    "exibicao": os.path.join(os.path.basename(raiz),
                                             os.path.relpath(real, raiz)),
                    "bytes": tamanho})
                if len(achados) >= limite:
                    return {"achados": achados, "truncado": True,
                            "pastas": len(cfg["pastas_permitidas"])}
            if truncado:
                break
        if truncado:
            break
    return {"achados": achados, "truncado": truncado,
            "pastas": len(cfg["pastas_permitidas"])}


def ler(caminho, cfg):
    """Le texto de arquivo permitido, com teto declarado. Recusa o resto."""
    if not cfg["pastas_permitidas"]:
        raise Recusa("nenhuma pasta permitida configurada (fail-closed)")
    real = os.path.realpath(os.path.expanduser(caminho))
    raiz = _raiz_de(real, cfg)
    if raiz is None:
        raise Recusa("fora das pastas permitidas")
    if _e_secreto(real):
        raise Recusa("arquivo com padrao de segredo: leitura recusada")
    # rodada 68: abre o caminho REAL com O_NOFOLLOW+O_NONBLOCK e confere
    # fstat -- troca entre realpath e open (symlink/FIFO) nao escapa nem
    # trava; symlink legitimo ja foi resolvido no realpath acima.
    try:
        fd = os.open(real, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise Recusa("nao e arquivo regular legivel")
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise Recusa("nao e arquivo regular")
        total_bytes = info.st_size
        partes, restante = [], cfg["teto_bytes"] + 1
        while restante > 0:
            pedaco = os.read(fd, min(65536, restante))
            if not pedaco:
                break
            partes.append(pedaco)
            restante -= len(pedaco)
        bruto = b"".join(partes)
    finally:
        os.close(fd)
    if b"\0" in bruto:
        raise Recusa("arquivo binario: nao entra no composer")
    try:
        # rodada 68: corte no teto pode partir caractere multibyte --
        # decodificador incremental segura a cauda incompleta quando ha
        # mais arquivo; invalido de verdade continua recusado, e arquivo
        # inteiro (sem corte) segue estrito ate o fim.
        texto = codecs.getincrementaldecoder("utf-8")().decode(
            bruto, final=total_bytes <= cfg["teto_bytes"])
    except UnicodeDecodeError:
        raise Recusa("arquivo nao-UTF8: nao entra no composer")
    if CARA_DE_CHAVE.search(texto):
        raise Recusa("conteudo com cara de credencial: leitura recusada")
    truncado = total_bytes > cfg["teto_bytes"]
    teto_chars = cfg["teto_tokens_aprox"] * 4
    if len(texto) > teto_chars:
        texto = texto[:teto_chars]
        truncado = True
    return {"caminho": real,
            "exibicao": os.path.join(os.path.basename(raiz),
                                     os.path.relpath(real, raiz)),
            "texto": texto, "bytes_total": total_bytes,
            "chars_entregues": len(texto),
            "tokens_aprox": (len(texto) + 3) // 4,
            "truncado": truncado}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", default=CONFIG_PADRAO)
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("buscar"); b.add_argument("consulta", nargs="?", default="")
    b.add_argument("--limite", type=int, default=20)
    l = sub.add_parser("ler"); l.add_argument("caminho")
    args = p.parse_args(argv)
    cfg = carregar_config(args.config)
    try:
        if args.cmd == "buscar":
            print(json.dumps(buscar(args.consulta, cfg, args.limite),
                             ensure_ascii=False))
        else:
            print(json.dumps(ler(args.caminho, cfg), ensure_ascii=False))
    except Recusa as exc:
        print(json.dumps({"erro": str(exc)}, ensure_ascii=False))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
