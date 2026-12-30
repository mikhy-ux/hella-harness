#!/usr/bin/env python3
"""Git status/diff SOMENTE LEITURA (FILA-QUALIDADE Q4 item 1, loop 24h 2026-12-24).

Ver antes de poder desfazer: branch, arquivos alterados e diff expansível
sem tocar em nada. Garantias mecânicas, não promessa:
- allowlist de subcomandos git (rev-parse/status/diff); qualquer outro é
  recusado antes de executar — commit/push/rollback continuam fora.
- GIT_OPTIONAL_LOCKS=0: nem o refresh do index escreve no repo.
- --no-ext-diff/--no-textconv: diff não executa driver externo do repo.
- arquivo sensível (.env, chave, token, credencial): nome e status sim,
  conteúdo do diff NUNCA — suprimido com marcador.
- teto de bytes por arquivo e total, com truncamento declarado.

Uso: git_leitura.py status REPO | git_leitura.py diff REPO [--arquivo F]
Saída JSON. Exit 0 ok, 1 não-repo/erro git, 2 uso inválido.
"""
import argparse, fnmatch, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from leitura_limitada import executar_limitado  # noqa: E402

SUBCOMANDOS_OK = {"rev-parse", "status", "diff"}
SENSIVEIS = (".env", ".env.*", ".envrc", "*.key", "*.pem", "*.p12",
             "*.pfx", "*.kdbx", "*token*", "*secret*", "*credential*",
             "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", ".netrc")
# Rodada 72: sensibilidade so do destino vazava no rename (.env ->
# config.txt: status marcava sensivel=False e o diff HEAD -- config.txt
# trazia o conteudo inteiro). Origem OU destino sensivel = suprimido.
# Pasta de credencial no caminho (.ssh/.aws/.gnupg) tambem conta.
PASTAS_SENSIVEIS = {".ssh", ".aws", ".gnupg"}
MAX_ARQUIVO = 20_000
MAX_TOTAL = 120_000
# Rodada 72: teto de bytes nao limitava a QUANTIDADE -- 301 arquivos
# alterados (so mode change) = 301 subprocessos git, ~10s, truncado
# False. Acima do teto de arquivos o resto e omitido DECLARADO.
MAX_ARQUIVOS_DIFF = 100
MAX_NAO_RASTREADOS = 1000
MAX_STATUS_BYTES = 4 * 1024 * 1024  # status --untracked=all de repo gigante
# Rodada 80: sensibilidade era so por nome -- notas.md com
# api_key=sk-... (nome inocente) tinha o diff inteiro exibido (provado;
# limite declarado da rodada 72). Mesmos padroes de arquivo_contexto.py
# (rodada 79), duplicados de proposito pra nao acoplar o deploy; diff
# com cara de credencial e suprimido INTEIRO (linha removida/contexto
# tambem vaza), placeholder recusa junto -- fail-closed declarado.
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


def _git(repo, args, max_bytes=MAX_STATUS_BYTES):
    if not args or args[0] not in SUBCOMANDOS_OK:
        raise ValueError(f"subcomando git fora da allowlist somente-leitura: {args[:1]}")
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
    # rodada 50: capture_output guardava diff/status inteiros antes do
    # corte declarado; agora cabeca sob teto, total contado.
    r = executar_limitado(["git", "-C", repo, *args], max_bytes, 30,
                          env=env, modo="cabeca")
    r.stdout = r.stdout.decode("utf-8", errors="replace")
    r.stderr = r.stderr.decode("utf-8", errors="replace")
    return r


def sensivel(caminho):
    partes = [p.lower() for p in caminho.replace("\\", "/").split("/") if p]
    if any(p in PASTAS_SENSIVEIS for p in partes[:-1]):
        return True
    base = partes[-1] if partes else ""
    return any(fnmatch.fnmatch(base, p) for p in SENSIVEIS)


def status(repo):
    r = _git(repo, ["rev-parse", "--is-inside-work-tree"])
    if r.returncode != 0 or r.stdout.strip() != "true":
        return {"ok": False, "erro": "nao e worktree git", "repo": repo}
    branch = _git(repo, ["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
    head = _git(repo, ["rev-parse", "--short", "HEAD"]).stdout.strip() or None
    r = _git(repo, ["status", "--porcelain=v1", "-z", "--untracked-files=all"])
    if r.truncado:
        return {"ok": False, "repo": repo,
                "erro": f"status passa do teto de {MAX_STATUS_BYTES} bytes "
                        f"({r.stdout_total} no total); lista nao exibida "
                        "pela metade como se fosse inteira"}
    arquivos = []
    entradas = [e for e in r.stdout.split("\0") if e]
    i = 0
    while i < len(entradas):
        e = entradas[i]; i += 1
        xy, caminho = e[:2], e[3:]
        if xy[0] in "RC" and i < len(entradas):  # rename/copy: origem vem a seguir
            caminho = f"{entradas[i]} -> {caminho}"; i += 1
        arquivos.append({"status": xy, "caminho": caminho,
                         "sensivel": any(sensivel(p)
                                         for p in caminho.split(" -> "))})
    return {"ok": True, "repo": os.path.abspath(repo), "branch": branch,
            "head": head, "limpo": not arquivos, "arquivos": arquivos}


def diff(repo, arquivo=None):
    st = status(repo)
    if not st["ok"]:
        return st
    alvos = [a for a in st["arquivos"]
             if a["status"] != "??" and (not arquivo or arquivo in a["caminho"])]
    partes, total, truncado, omitidos = [], 0, False, 0
    for idx, a in enumerate(alvos):
        if len(partes) >= MAX_ARQUIVOS_DIFF:
            omitidos += 1; truncado = True; continue
        caminho = a["caminho"].split(" -> ")[-1]
        if a["sensivel"]:
            partes.append({"caminho": caminho, "diff": None,
                           "suprimido": "arquivo sensivel: conteudo nunca exibido"})
            continue
        r = _git(repo, ["diff", "--no-ext-diff", "--no-textconv", "HEAD", "--", caminho],
                 max_bytes=MAX_ARQUIVO)
        texto = r.stdout
        if CARA_DE_CHAVE.search(texto):
            partes.append({"caminho": caminho, "diff": None,
                           "suprimido": "diff com cara de credencial: "
                                        "conteudo nunca exibido"})
            continue
        if r.truncado or len(texto) > MAX_ARQUIVO:
            texto = texto[:MAX_ARQUIVO]; truncado = True
        if total + len(texto) > MAX_TOTAL:
            texto = texto[:max(0, MAX_TOTAL - total)]; truncado = True
        total += len(texto)
        partes.append({"caminho": caminho, "diff": texto})
        if total >= MAX_TOTAL:
            omitidos += len(alvos) - idx - 1
            if omitidos:
                truncado = True
            break
    nao_rastreados = [a["caminho"] for a in st["arquivos"]
                      if a["status"] == "??"]
    if len(nao_rastreados) > MAX_NAO_RASTREADOS:
        truncado = True
    return {"ok": True, "branch": st["branch"], "head": st["head"],
            "arquivos": partes, "truncado": truncado,
            "omitidos": omitidos,
            "nao_rastreados": nao_rastreados[:MAX_NAO_RASTREADOS],
            "nao_rastreados_total": len(nao_rastreados)}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    for nome in ("status", "diff"):
        s = sub.add_parser(nome); s.add_argument("repo")
        if nome == "diff":
            s.add_argument("--arquivo")
    a = p.parse_args(argv)
    out = status(a.repo) if a.cmd == "status" else diff(a.repo, a.arquivo)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
