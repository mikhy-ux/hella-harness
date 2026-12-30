#!/usr/bin/env python3
"""Hook executor REAL do gate do Protocolo Cérbero (fiacao, frente A 2026-12-25).

O DeepSeek apontou: sem hook, o ledger so existe se o agente chamar
append = auto-atestacao em JSONL. Este modulo e o escritor de verdade:
ele EXECUTA o comando (subprocess, sem shell por padrao), faz snapshot
hash dos diretorios vigiados antes/depois e detecta as escritas sozinho
(novos/alterados = op write; mtime mudou com hash igual = touch;
removidos registrados em `removed`). O agente nao declara artefato
nenhum. O evento tool_call entra no ledger pela cadeia (ledger.py),
com exit_code, output_sha256 e trecho do output.

Limites honestos:
- LEITURA nao e detectavel por snapshot (atime e relatime/inconfiavel).
  Leitura so entra via `registrar`, para evento capturado de fora
  (ex.: resposta real de sistema externo), sempre com source=hook.
- Escrita fora dos --watch nao e observada. Cobertura se mede no modo
  sombra (sombra.py), nao se promete.
- Mesmo usuario/maquina: quem roda shell pode chamar este CLI ou
  reescrever o ledger. A ancora externa (notebook) detecta truncamento
  de cauda e reescrita posterior a ancoragem; nao torna forja impossivel.

Fail-closed: falha do hook (snapshot, ledger quebrado, append) = exit
90, distinto do exit do comando, com erro explicito em stderr. Ledger
com cadeia quebrada antes de rodar = exit 3 e o comando NAO roda.

Ancora externa: `ancorar` grava o topo do ledger (seq+hash+sha256 do
arquivo) em ~/gate-ancora/ NO NOTEBOOK via hella-ssh.sh (append-only
por convencao >>; sem chattr, que exigiria sudo). `verificar-ancora`
compara: ledger mais curto que o ancorado ou hash do seq ancorado
diferente = truncamento/adulteracao (exit 3). Sem ancora ou SSH fora =
exit 2 (verification_unavailable), nunca "ancorado" fingido.

Uso:
  hook.py run --ledger L --session S --task T --base-dir DIR \
      --watch DIR [--watch DIR2] [--shell] [--cwd DIR] -- <cmd...>
      (output do comando em stdout; ultima linha: HOOK_JSON {...};
       exit = exit do comando; 90 = falha do hook; 3 = ledger quebrado)
  hook.py registrar --ledger L --session S --task T --base-dir DIR \
      --tool-name N --cmd "..." --exit-code 0 [--output "..."] \
      [--receipt-json '{"kind":"message-id","id":"<a@b>"}'] \
      [--artifact caminho:write|read|touch]...
  hook.py ancorar --ledger L [--nome NOME]
  hook.py verificar-ancora --ledger L [--nome NOME]
"""
import argparse, hashlib, json, os, shlex, stat, subprocess, sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger as ledger_mod

EXIT_HOOK_FALHOU = 90
SSH_SCRIPT = os.path.expanduser(os.environ.get("HELLA_SSH_SCRIPT", "~/bin/hella-ssh.sh"))
IGNORAR_DIRS = {"__pycache__", ".git"}
# Rodada 66: snapshot so via arquivos de os.walk -- symlink de diretorio
# nao entrava (escrita atraves dele e retarget invisiveis), pasta vazia
# idem, e a varredura nao tinha teto. Agora diretorio entra como
# marcador, symlink de diretorio e descido com anti-ciclo por inode, e
# acima do teto o hook RECUSA (fail-closed) em vez de truncar em
# silencio e ficar cego sem declarar.
MAX_ENTRADAS_SNAPSHOT = 20000
MAX_PROFUNDIDADE_SNAPSHOT = 128
TRECHO_MAX = 2000
SAIDA_MAX = 256 * 1024  # cauda guardada por stream (rodada 55)


class HookError(Exception):
    """Falha do hook: fail-closed, nunca sucesso silencioso."""


def executar_limitado(cmd, shell=False, cwd=None, timeout=None,
                      entrada=None, mesclar_stderr=False,
                      teto=SAIDA_MAX, modo="cauda"):
    """Subprocesso drenado sob teto, com sha256 do stream INTEIRO.

    Antes (rodada 55): subprocess.run(PIPE) guardava a saida toda --
    comando cuspindo 64 MiB = pico de 131 MiB no hook so pra hashear
    e guardar o trecho final. Aqui threads drenam sem parar (pipe
    cheio travaria o filho), guardando so cauda/cabeca de `teto`
    bytes por stream, mas o sha256 e incremental sobre TODOS os
    bytes: output_sha256 continua prova da saida inteira, nao da
    cauda. Truncamento e total vao declarados no retorno, nunca
    silenciosos. Timeout mata o grupo inteiro e volta timeout=True
    com a cauda parcial (quem chama decide o exit). FileNotFoundError
    propaga, como subprocess.run.
    """
    import signal
    import threading
    from collections import deque
    if modo not in ("cauda", "cabeca"):
        raise ValueError(f"modo invalido: {modo!r}")
    proc = subprocess.Popen(
        cmd, shell=shell, cwd=cwd,
        stdin=subprocess.PIPE if entrada is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT if mesclar_stderr else subprocess.PIPE,
        start_new_session=True)
    streams = {"stdout": proc.stdout}
    if not mesclar_stderr:
        streams["stderr"] = proc.stderr
    guardado = {n: deque() for n in streams}
    tamanhos = {n: 0 for n in streams}
    totais = {n: 0 for n in streams}
    hashes = {n: hashlib.sha256() for n in streams}

    def drenar(nome, stream):
        while True:
            pedaco = stream.read1(64 * 1024)
            if not pedaco:
                break
            totais[nome] += len(pedaco)
            hashes[nome].update(pedaco)
            if modo == "cabeca":
                falta = teto - tamanhos[nome]
                if falta > 0:
                    guardado[nome].append(pedaco[:falta])
                    tamanhos[nome] += min(len(pedaco), falta)
            else:
                guardado[nome].append(pedaco)
                tamanhos[nome] += len(pedaco)
                while tamanhos[nome] > teto:
                    excesso = tamanhos[nome] - teto
                    primeiro = guardado[nome][0]
                    if len(primeiro) <= excesso:
                        guardado[nome].popleft()
                        tamanhos[nome] -= len(primeiro)
                    else:
                        guardado[nome][0] = primeiro[excesso:]
                        tamanhos[nome] -= excesso

    threads = [threading.Thread(target=drenar, args=(n, s), daemon=True)
               for n, s in streams.items()]
    for t in threads:
        t.start()
    if entrada is not None:
        def alimentar():
            try:
                proc.stdin.write(entrada.encode("utf-8")
                                 if isinstance(entrada, str) else entrada)
            except (BrokenPipeError, OSError):
                pass
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
        threading.Thread(target=alimentar, daemon=True).start()
    estourou = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        estourou = True
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            proc.kill()
        proc.wait()
    for t in threads:
        t.join(timeout=5)

    def texto(nome):
        if nome not in guardado:
            return ""
        return b"".join(guardado[nome]).decode("utf-8", "replace")

    return {"exit_code": proc.returncode, "timeout": estourou,
            "stdout": texto("stdout"), "stderr": texto("stderr"),
            "stdout_total": totais["stdout"],
            "stderr_total": totais.get("stderr", 0),
            "stdout_sha256": hashes["stdout"].hexdigest(),
            "truncado": any(totais[n] > tamanhos[n] for n in streams)}


def _sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def _rel(base_dir, full):
    """Path como o gate espera: relativo a base_dir se dentro dela."""
    if base_dir:
        rel = os.path.relpath(full, os.path.abspath(base_dir))
        if not rel.startswith(".."):
            return rel
    return full


def _entradas_vigiadas(raiz, visitados, profundidade=0):
    """Gera caminhos sob `raiz` (sem a raiz), descendo em diretorio real
    e em symlink de diretorio. Anti-ciclo: inode de diretorio ja
    visitado entra como entrada mas nao e descido de novo (alias/ciclo
    nao trava nem duplica a arvore; escrita via alias aparece no hash
    do primeiro caminho). IGNORAR_DIRS entra como entrada sem descer:
    criar .git/__pycache__ e visivel, o conteudo segue fora por desenho.
    """
    if profundidade > MAX_PROFUNDIDADE_SNAPSHOT:
        raise HookError(
            f"snapshot fundo demais (>{MAX_PROFUNDIDADE_SNAPSHOT}): {raiz}")
    try:
        with os.scandir(raiz) as it:
            for entrada in it:
                full = entrada.path
                yield full
                try:
                    lst = os.lstat(full)
                except OSError:
                    continue  # o consumidor relata via lstat dele
                if entrada.name in IGNORAR_DIRS:
                    continue
                if stat.S_ISLNK(lst.st_mode):
                    if not os.path.isdir(full):
                        continue
                elif not stat.S_ISDIR(lst.st_mode):
                    continue
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                chave = (st.st_dev, st.st_ino)
                if chave in visitados:
                    continue
                visitados.add(chave)
                yield from _entradas_vigiadas(full, visitados,
                                              profundidade + 1)
    except HookError:
        raise
    except OSError as e:
        raise HookError(f"snapshot ilegivel em {raiz}: {e}")


def snapshot(watch_dirs, base_dir=None, excluir=()):
    """{path: {sha256,size,mtime_ns}} de tudo que e vigiado: arquivo,
    diretorio (marcador, mtime zerado p/ nao virar touch a cada filho),
    symlink (hash do alvo) e especial (marcador, sem abrir)."""
    excluir_abs = {os.path.abspath(p) for p in excluir}
    snap = {}
    entradas = 0
    for wd in watch_dirs or []:
        wd_abs = os.path.abspath(wd)
        if os.path.isdir(wd_abs):
            try:
                st = os.stat(wd_abs)
            except OSError as e:
                raise HookError(f"snapshot ilegivel em {wd_abs}: {e}")
            candidatos = _entradas_vigiadas(wd_abs, {(st.st_dev, st.st_ino)})
        elif os.path.lexists(wd_abs):
            candidatos = [wd_abs]
        else:
            continue  # dir ainda nao existe: snapshot vazio, criacao detecta
        for full in candidatos:
            if os.path.abspath(full) in excluir_abs:
                continue
            entradas += 1
            if entradas > MAX_ENTRADAS_SNAPSHOT:
                raise HookError(
                    f"snapshot acima do teto de {MAX_ENTRADAS_SNAPSHOT} "
                    f"entradas em {wd_abs}: vigiar pasta menor ou "
                    "excluir subarvore (truncar em silencio = cego)")
            try:
                # Rodada 54: read() inteiro estourava RAM e FIFO na
                # pasta vigiada travava o hook pra sempre. Regular =
                # hash streaming; symlink = hash do alvo (retarget
                # detectado); especial = marcador de tipo, sem abrir.
                lst = os.lstat(full)
                if stat.S_ISREG(lst.st_mode) and full.endswith(".pyc"):
                    continue
                mtime_ns = lst.st_mtime_ns
                if stat.S_ISLNK(lst.st_mode):
                    sha = _sha_bytes(("symlink:" + os.readlink(full))
                                     .encode("utf-8", "surrogateescape"))
                    size = lst.st_size
                elif stat.S_ISDIR(lst.st_mode):
                    sha, size, mtime_ns = _sha_bytes(b"dir"), 0, 0
                elif stat.S_ISREG(lst.st_mode):
                    resultado = ledger_mod.sha256_regular(full)
                    if resultado is None:
                        raise HookError(f"snapshot ilegivel em {full}")
                    sha, size = resultado
                else:
                    sha = _sha_bytes(f"especial:{stat.S_IFMT(lst.st_mode)}"
                                     .encode())
                    size = lst.st_size
            except HookError:
                raise
            except OSError as e:
                raise HookError(f"snapshot ilegivel em {full}: {e}")
            snap[_rel(base_dir, full)] = {
                "sha256": sha, "size": size, "mtime_ns": mtime_ns}
    return snap


def diff_snapshot(antes, depois):
    """(escritas, touches, removidos): listas de paths."""
    escritas, touches = [], []
    for path, info in depois.items():
        velho = antes.get(path)
        if velho is None or velho["sha256"] != info["sha256"]:
            escritas.append(path)
        elif velho["mtime_ns"] != info["mtime_ns"]:
            touches.append(path)
    removidos = [p for p in antes if p not in depois]
    return sorted(escritas), sorted(touches), sorted(removidos)


def _preparar_ledger(ledger_path, session, task, base_dir):
    writer = ledger_mod.LedgerWriter(ledger_path, session, task,
                                     base_dir=base_dir)
    try:
        writer.create()
    except OSError as e:
        raise HookError(f"ledger nao criavel {ledger_path}: {e}")
    ok, erros, _ = ledger_mod.validate_chain(ledger_path)
    if not ok:
        raise HookError("ledger com cadeia quebrada, comando nao roda: "
                        + "; ".join(erros))
    return writer


def run_cmd(ledger_path, session, task, base_dir, watch, cmd, shell=False,
            cwd=None, tool_name="exec", timeout=None):
    """Executa cmd, detecta escritas, appenda tool_call. Retorna dict
    {seq, exit_code, writes, touches, removed, output}. HookError se o
    hook falhar (fail-closed); exit != 0 do comando NAO e erro do hook,
    e fato registrado."""
    if not cmd:
        raise HookError("comando vazio")
    writer = _preparar_ledger(ledger_path, session, task, base_dir)
    antes = snapshot(watch, base_dir, excluir=[ledger_path])
    cmd_str = cmd if isinstance(cmd, str) else shlex.join(cmd)
    output_sha = _sha_bytes(b"")
    output_total, output_truncado = 0, False
    try:
        res = executar_limitado(cmd, shell=shell,
                                cwd=cwd or base_dir or None,
                                timeout=timeout, mesclar_stderr=True)
        exit_code, output = res["exit_code"], res["stdout"]
        output_sha = res["stdout_sha256"]  # sha da saida INTEIRA
        output_total = res["stdout_total"]
        output_truncado = res["truncado"]
        if output_truncado:
            output = (f"[hook: saida truncada, cauda de {SAIDA_MAX} "
                      f"de {output_total} bytes]\n" + output)
        if res["timeout"]:
            exit_code = 124
            output += f"\n[hook: timeout apos {timeout}s]"
    except FileNotFoundError:
        exit_code, output = 127, f"comando nao encontrado: {cmd_str}"
        output_sha = _sha_bytes(output.encode("utf-8"))
        output_total = len(output.encode("utf-8"))
    depois = snapshot(watch, base_dir, excluir=[ledger_path])
    escritas, touches, removidos = diff_snapshot(antes, depois)
    artefatos = [ledger_mod.hash_artifact(base_dir, p, "write")
                 for p in escritas]
    artefatos += [ledger_mod.hash_artifact(base_dir, p, "touch")
                  for p in touches]
    ev = {"event": "tool_call",
          "tool_call_id": hashlib.sha256(
              f"{session}|{task}|{cmd_str}|{datetime.now(timezone.utc)}"
              .encode()).hexdigest()[:16],
          "tool_name": tool_name, "cmd": cmd_str, "exit_code": exit_code,
          "output_sha256": output_sha,
          "output_bytes": output_total,
          "output_truncado": output_truncado,
          "output_excerpt": output[-TRECHO_MAX:],
          "artifacts": artefatos, "removed": removidos,
          "source": "hook", "watch": [str(w) for w in (watch or [])]}
    try:
        seq = writer._append(ev)
    except OSError as e:
        raise HookError(f"append no ledger falhou apos executar: {e}")
    return {"seq": seq, "exit_code": exit_code, "writes": escritas,
            "touches": touches, "removed": removidos, "output": output,
            "output_bytes": output_total,
            "output_truncado": output_truncado}


def registrar(ledger_path, session, task, base_dir, tool_name, cmd,
              exit_code=0, output="", receipt=None, artifacts=None):
    """Evento externo capturado (recibo/leitura). Receipt ganha
    source=hook forcado: recibo sem captura do hook nao nasce aqui."""
    writer = _preparar_ledger(ledger_path, session, task, base_dir)
    if receipt is not None:
        receipt = dict(receipt)
        receipt["source"] = "hook"
    seq = writer.append_tool_call(
        tool_name=tool_name, cmd=cmd, exit_code=exit_code, output=output,
        artifacts=artifacts, receipt=receipt)
    return {"seq": seq, "exit_code": exit_code}


# --- ancora externa (notebook) -------------------------------------------

def _nome_ancora(ledger_path, nome=None):
    if nome:
        seguro = "".join(c if c.isalnum() or c in "-_." else "_"
                         for c in nome)
        return f"{seguro}.jsonl"
    base = os.path.basename(os.path.abspath(ledger_path))
    h = _sha_bytes(os.path.abspath(ledger_path).encode())[:8]
    return f"{base}-{h}.jsonl"


def _topo(ledger_path):
    if not os.path.exists(ledger_path):
        raise HookError(f"ledger ausente: {ledger_path}")
    ok, erros, eventos = ledger_mod.validate_chain(ledger_path)
    if not ok:
        raise HookError("ledger com cadeia quebrada: " + "; ".join(erros))
    resultado = ledger_mod.sha256_regular(ledger_path)
    if resultado is None:
        raise HookError(f"ledger nao e arquivo regular: {ledger_path}")
    file_sha = resultado[0]
    if eventos:
        return eventos[-1]["seq"], eventos[-1]["hash"], file_sha, eventos
    return 0, ledger_mod.GENESIS, file_sha, eventos


def _ssh(comando_remoto, timeout=60):
    """(exit, stdout, stderr). Falha de transporte vira HookError.
    Saida com teto (cauda): ancora e linha curta, cuspe nao estoura
    RAM nem vira confirmacao -- truncado nao parseia como inteiro."""
    try:
        res = executar_limitado([SSH_SCRIPT, comando_remoto],
                                timeout=timeout, teto=64 * 1024)
    except OSError as e:
        raise HookError(f"SSH para o notebook falhou: {e}")
    if res["timeout"]:
        raise HookError(f"SSH para o notebook falhou: timeout {timeout}s")
    return res["exit_code"], res["stdout"], res["stderr"]


def ancorar(ledger_path, nome=None):
    """Grava topo no notebook (append-only). Retorna a linha gravada,
    confirmada por leitura de volta. HookError se nao confirmar."""
    seq, topo_hash, file_sha, _ = _topo(ledger_path)
    linha = {"ledger": os.path.abspath(ledger_path), "seq": seq,
             "hash": topo_hash, "file_sha256": file_sha,
             "ancorado_em": datetime.now(timezone.utc).isoformat()}
    arquivo = _nome_ancora(ledger_path, nome)
    remoto = (f"mkdir -p ~/gate-ancora && "
              f"printf '%s\\n' {shlex.quote(json.dumps(linha))} "
              f">> ~/gate-ancora/{shlex.quote(arquivo)} && "
              f"tail -n 1 ~/gate-ancora/{shlex.quote(arquivo)}")
    rc, out, err = _ssh(remoto)
    if rc != 0:
        raise HookError(f"ancorar falhou no notebook (exit {rc}): "
                        f"{err.strip()[:300]}")
    try:
        confirmado = json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise HookError(f"ancora nao confirmada, retorno ilegivel: {out!r}")
    if confirmado.get("seq") != seq or confirmado.get("hash") != topo_hash:
        raise HookError(f"ancora divergiu: gravado {confirmado} vs "
                        f"topo seq={seq} hash={topo_hash}")
    linha["arquivo_remoto"] = f"~/gate-ancora/{arquivo}"
    return linha


def verificar_ancora(ledger_path, nome=None):
    """Compara ledger atual com a ancora mais recente do notebook.
    Retorna dict {ok, ...}. HookError = indisponivel (sem ancora/SSH);
    ok=False = truncamento/adulteracao detectado."""
    arquivo = _nome_ancora(ledger_path, nome)
    # tail, nao cat: arquivo cresce 1 linha/ancoragem e o teto do _ssh
    # cortaria o comeco de uma linha no meio (corrompida falsa). A
    # ancora valida e a de maior seq = ultima linha (append-only).
    rc, out, err = _ssh(f"tail -n 50 ~/gate-ancora/{shlex.quote(arquivo)}")
    if rc != 0:
        raise HookError(f"sem ancora legivel no notebook "
                        f"(~/gate-ancora/{arquivo}, exit {rc}): "
                        f"{err.strip()[:300]}")
    ancoras = []
    for ln in out.splitlines():
        if ln.strip():
            try:
                ancoras.append(json.loads(ln))
            except ValueError:
                raise HookError(f"linha de ancora corrompida: {ln!r}")
    if not ancoras:
        raise HookError("arquivo de ancora vazio no notebook")
    ancora = max(ancoras, key=lambda a: a.get("seq", 0))
    if not os.path.exists(ledger_path):
        return {"ok": False, "motivo": "ledger ausente com ancora "
                f"seq={ancora['seq']} no notebook", "ancora": ancora}
    ok_cadeia, erros, eventos = ledger_mod.validate_chain(ledger_path)
    if not ok_cadeia:
        return {"ok": False, "motivo": "cadeia quebrada: "
                + "; ".join(erros), "ancora": ancora}
    if len(eventos) < ancora["seq"]:
        return {"ok": False,
                "motivo": f"TRUNCAMENTO: ledger tem {len(eventos)} "
                          f"evento(s), ancora seq={ancora['seq']}",
                "ancora": ancora, "eventos": len(eventos)}
    if ancora["seq"] > 0 and eventos[ancora["seq"] - 1]["hash"] \
            != ancora["hash"]:
        return {"ok": False,
                "motivo": f"hash do seq {ancora['seq']} difere da ancora "
                          "(reescrita posterior a ancoragem)",
                "ancora": ancora, "eventos": len(eventos)}
    return {"ok": True, "ancora": ancora, "eventos": len(eventos),
            "motivo": "topo ancorado confere (ledger pode ter crescido)"}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # separa o comando apos -- antes do argparse
    cmd = []
    if "--" in argv:
        i = argv.index("--")
        cmd, argv = argv[i + 1:], argv[:i]
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="sub", required=True)
    for nome_sub in ("run", "registrar", "ancorar", "verificar-ancora"):
        sp = sub.add_parser(nome_sub)
        sp.add_argument("--ledger", required=True)
        if nome_sub in ("run", "registrar"):
            sp.add_argument("--session", required=True)
            sp.add_argument("--task", required=True)
            sp.add_argument("--base-dir", default=".")
        if nome_sub == "run":
            sp.add_argument("--watch", action="append", default=[])
            sp.add_argument("--shell", action="store_true")
            sp.add_argument("--cwd")
            sp.add_argument("--timeout", type=float)
        if nome_sub == "registrar":
            sp.add_argument("--tool-name", required=True)
            sp.add_argument("--cmd", default="")
            sp.add_argument("--exit-code", type=int, default=0)
            sp.add_argument("--output", default="")
            sp.add_argument("--receipt-json")
            sp.add_argument("--artifact", action="append", default=[],
                            help="caminho:write|read|touch")
        if nome_sub in ("ancorar", "verificar-ancora"):
            sp.add_argument("--nome")
    a = p.parse_args(argv)
    try:
        if a.sub == "run":
            if not cmd:
                print("HOOK FALHOU: nenhum comando apos --", file=sys.stderr)
                return EXIT_HOOK_FALHOU
            r = run_cmd(a.ledger, a.session, a.task, a.base_dir, a.watch,
                        " ".join(cmd) if a.shell else cmd,
                        shell=a.shell, cwd=a.cwd, timeout=a.timeout)
            sys.stdout.write(r.pop("output"))
            print("HOOK_JSON " + json.dumps(r, ensure_ascii=False))
            return r["exit_code"] if r["exit_code"] != EXIT_HOOK_FALHOU \
                else 91  # nao confundir exit do comando com falha do hook
        if a.sub == "registrar":
            arts = []
            for spec in a.artifact:
                path, _, op = spec.rpartition(":")
                if op not in ledger_mod.OPS or not path:
                    print(f"HOOK FALHOU: --artifact invalido {spec!r}",
                          file=sys.stderr)
                    return EXIT_HOOK_FALHOU
                arts.append({"path": path, "op": op})
            receipt = json.loads(a.receipt_json) if a.receipt_json else None
            r = registrar(a.ledger, a.session, a.task, a.base_dir,
                          a.tool_name, a.cmd, a.exit_code, a.output,
                          receipt, arts)
            print("HOOK_JSON " + json.dumps(r, ensure_ascii=False))
            return 0
        if a.sub == "ancorar":
            print(json.dumps(ancorar(a.ledger, a.nome),
                             ensure_ascii=False, indent=1))
            return 0
        r = verificar_ancora(a.ledger, a.nome)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0 if r["ok"] else 3
    except HookError as e:
        # ancora indisponivel = 2; falha de execucao do hook = 90;
        # ledger quebrado = 3. Nunca sucesso fingido.
        msg = str(e)
        print(f"HOOK FALHOU: {msg}", file=sys.stderr)
        if a.sub in ("ancorar", "verificar-ancora"):
            return 3 if "cadeia quebrada" in msg else 2
        return 3 if "cadeia quebrada" in msg else EXIT_HOOK_FALHOU


if __name__ == "__main__":
    raise SystemExit(main())
