#!/usr/bin/env python3
"""Fixture Q4: repo git temporário real; prova somente-leitura de verdade."""
import hashlib, json, os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import git_leitura as g

falhas = []
def check(nome, cond):
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond: falhas.append(nome)

def sh(repo, *args):
    subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})

with tempfile.TemporaryDirectory() as d:
    sh(d, "init", "-q", "-b", "main")
    open(os.path.join(d, "a.txt"), "w").write("linha1\n")
    open(os.path.join(d, ".env"), "w").write("SEGREDO=valor-inicial\n")
    sh(d, "add", "-A"); sh(d, "commit", "-qm", "init")
    open(os.path.join(d, "a.txt"), "a").write("linha2\n")
    open(os.path.join(d, ".env"), "w").write("SEGREDO=valor-trocado-nao-vazar\n")
    open(os.path.join(d, "novo.txt"), "w").write("novo\n")

    antes = {f: hashlib.sha256(open(os.path.join(d, f), "rb").read()).hexdigest()
             for f in ("a.txt", ".env", "novo.txt")}
    head_antes = subprocess.run(["git", "-C", d, "rev-parse", "HEAD"],
                                capture_output=True, text=True).stdout

    st = g.status(d)
    check("status ok branch/head", st["ok"] and st["branch"] == "main" and st["head"])
    check("status lista 3 arquivos", len(st["arquivos"]) == 3 and not st["limpo"])
    check(".env marcado sensivel", any(a["sensivel"] for a in st["arquivos"]))

    df = g.diff(d)
    texto = json.dumps(df)
    check("diff mostra mudanca real", "+linha2" in texto)
    check("diff NAO vaza .env", "valor-trocado-nao-vazar" not in texto
          and "suprimido" in texto)
    check("nao rastreado listado sem diff", df["nao_rastreados"] == ["novo.txt"])

    depois = {f: hashlib.sha256(open(os.path.join(d, f), "rb").read()).hexdigest()
              for f in antes}
    head_depois = subprocess.run(["git", "-C", d, "rev-parse", "HEAD"],
                                 capture_output=True, text=True).stdout
    check("somente leitura: arquivos e HEAD intactos",
          antes == depois and head_antes == head_depois)

    for proibido in (["commit", "-m", "x"], ["push"], ["checkout", "--", "."],
                     ["reset", "--hard"]):
        try:
            g._git(d, proibido); check(f"allowlist recusa {proibido[0]}", False)
        except ValueError:
            check(f"allowlist recusa {proibido[0]}", True)

    # rodada 50: diff gigante cortado no teto com truncado declarado,
    # sem capturar o diff inteiro antes (cabeca sob teto no _git).
    open(os.path.join(d, "a.txt"), "w").write("y" * 300000 + "\n")
    df2 = g.diff(d, arquivo="a.txt")
    parte = [a for a in df2["arquivos"] if a["caminho"] == "a.txt"][0]
    check("diff gigante: teto + truncado declarado",
          df2["truncado"] is True and len(parte["diff"]) <= g.MAX_ARQUIVO)
    fonte = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "git_leitura.py"), encoding="utf-8").read()
    check("git_leitura sem capture_output na fonte",
          "capture_output=True" not in fonte
          and "executar_limitado" in fonte)

    check("nao-repo vira erro honesto", g.status("/tmp")["ok"] is False)

# Rodada 72: rename de sensivel p/ nome inocente vazava o conteudo
# (sensivel so olhava o destino); teto de bytes nao limitava a
# quantidade de subprocessos (301 arquivos = 301 git, truncado False).
with tempfile.TemporaryDirectory() as d:
    sh(d, "init", "-q", "-b", "main")
    open(os.path.join(d, ".env"), "w").write("SEGREDO=nao-vazar-rename\n")
    for i in range(20):
        open(os.path.join(d, f"f{i:02}.txt"), "w").write("x\n")
    sh(d, "add", "-A"); sh(d, "commit", "-qm", "init")
    sh(d, "mv", ".env", "config.txt")
    for i in range(20):
        os.chmod(os.path.join(d, f"f{i:02}.txt"), 0o755)
    st = g.status(d)
    ren = [a for a in st["arquivos"] if "config.txt" in a["caminho"]]
    check("rename .env->config.txt marcado sensivel",
          bool(ren) and ren[0]["sensivel"] is True)
    df = g.diff(d)
    check("diff do rename NAO vaza segredo",
          "nao-vazar-rename" not in json.dumps(df))
    check("sensivel: id_ed25519/.envrc/.ssh/x.p12 sim, config.txt nao",
          g.sensivel("id_ed25519") and g.sensivel(".envrc")
          and g.sensivel(".ssh/config") and g.sensivel("cert.p12")
          and not g.sensivel("config.txt") and not g.sensivel("src/app.py"))
    teto_antigo = g.MAX_ARQUIVOS_DIFF
    g.MAX_ARQUIVOS_DIFF = 5
    try:
        df2 = g.diff(d)
    finally:
        g.MAX_ARQUIVOS_DIFF = teto_antigo
    check("teto de arquivos: partes no teto, omitidos contados, truncado",
          len(df2["arquivos"]) == 5 and df2["omitidos"] == 16
          and df2["truncado"] is True)

# Rodada 80: credencial em nome inocente vazava pelo diff (sensivel so
# por nome). Suprime o diff inteiro; mencao sem valor segue exibida.
with tempfile.TemporaryDirectory() as d:
    sh(d, "init", "-q", "-b", "main")
    open(os.path.join(d, "notas.md"), "w").write("ola\n")
    open(os.path.join(d, "doc.md"), "w").write("token do A2A fica no cofre\n")
    sh(d, "add", "-A"); sh(d, "commit", "-qm", "init")
    open(os.path.join(d, "notas.md"), "a").write(
        "api_key=" + "sk-" + "FAKEFAKEFAKEFAKE1234\n")
    open(os.path.join(d, "doc.md"), "a").write("sem valor aqui\n")
    df = g.diff(d)
    texto = json.dumps(df)
    notas = [a for a in df["arquivos"] if a["caminho"] == "notas.md"][0]
    check("credencial em nome inocente: diff suprimido, nao vaza",
          "sk-FAKE" not in texto and notas["diff"] is None
          and "credencial" in notas["suprimido"])
    check("mencao sem valor segue exibida", "+sem valor aqui" in texto)

print(f"{'FAIL' if falhas else 'PASS'} teste-git-leitura: {len(falhas)} falha(s)")
sys.exit(1 if falhas else 0)
