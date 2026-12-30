#!/usr/bin/env python3
"""Fixture Q3: allowlist fail-closed, segredo, symlink, teto, binario."""
import json, os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import arquivo_contexto as ac

falhas = []
def check(nome, cond):
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas.append(nome)

def escreve(caminho, conteudo, modo="w"):
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, modo) as fh:
        fh.write(conteudo)

with tempfile.TemporaryDirectory() as tmp:
    projeto = os.path.join(tmp, "projeto")
    fora = os.path.join(tmp, "fora")
    escreve(os.path.join(projeto, "notas.md"), "conteudo ok\n")
    escreve(os.path.join(projeto, "src", "main.py"), "print(1)\n")
    escreve(os.path.join(projeto, ".env"), "CHAVE=nao-pode-sair\n")
    escreve(os.path.join(projeto, "api-token.txt"), "nao-pode-sair\n")
    escreve(os.path.join(projeto, ".ssh", "config"), "nao-pode-sair\n")
    escreve(os.path.join(projeto, "disfarce.md"),
            "-----BEGIN RSA PRIVATE KEY-----\nnao-pode-sair\n")
    escreve(os.path.join(projeto, "bin.dat"), b"a\0b", "wb")
    escreve(os.path.join(projeto, "grande.md"), "x" * 5000)
    escreve(os.path.join(fora, "segredo-fora.md"), "nao-pode-sair\n")
    os.symlink(os.path.join(fora, "segredo-fora.md"),
               os.path.join(projeto, "atalho.md"))
    cfg_path = os.path.join(tmp, "contexto.json")
    escreve(cfg_path, json.dumps({
        "pastas_permitidas": [projeto], "teto_bytes": 1000,
        "teto_tokens_aprox": 100}))
    cfg = ac.carregar_config(cfg_path)

    check("config valida carrega pasta+teto",
          cfg["config_ok"] and len(cfg["pastas_permitidas"]) == 1
          and cfg["teto_bytes"] == 1000)
    sem = ac.carregar_config(os.path.join(tmp, "nao-existe.json"))
    check("sem config = fail-closed",
          sem["pastas_permitidas"] == [] and not sem["config_ok"])
    try:
        ac.ler(os.path.join(projeto, "notas.md"), sem)
        check("ler sem pasta permitida recusa", False)
    except ac.Recusa:
        check("ler sem pasta permitida recusa", True)

    r = ac.ler(os.path.join(projeto, "notas.md"), cfg)
    check("le arquivo permitido", r["texto"] == "conteudo ok\n"
          and not r["truncado"] and r["exibicao"].endswith("notas.md"))

    for nome, caminho in [
            ("fora da allowlist", os.path.join(fora, "segredo-fora.md")),
            ("dotdot nao escapa", os.path.join(projeto, "..", "fora",
                                               "segredo-fora.md")),
            ("symlink pra fora", os.path.join(projeto, "atalho.md")),
            (".env dentro da pasta", os.path.join(projeto, ".env")),
            ("token no nome", os.path.join(projeto, "api-token.txt")),
            (".ssh dentro da pasta", os.path.join(projeto, ".ssh", "config")),
            ("chave privada no conteudo", os.path.join(projeto, "disfarce.md")),
            ("binario", os.path.join(projeto, "bin.dat"))]:
        try:
            ac.ler(caminho, cfg)
            check(f"recusa {nome}", False)
        except ac.Recusa as exc:
            check(f"recusa {nome}", "nao-pode-sair" not in str(exc))

    g = ac.ler(os.path.join(projeto, "grande.md"), cfg)
    check("teto corta e declara", g["truncado"] and g["bytes_total"] == 5000
          and g["chars_entregues"] <= 400 and g["tokens_aprox"] <= 100)

    b = ac.buscar("", cfg)
    nomes = {os.path.basename(a["caminho"]) for a in b["achados"]}
    check("busca lista permitidos", {"notas.md", "main.py"} <= nomes)
    check("busca nao lista segredo nem symlink pra fora",
          not ({".env", "api-token.txt", "atalho.md", "config"} & nomes))
    b2 = ac.buscar("main", cfg)
    check("busca filtra por trecho",
          [os.path.basename(a["caminho"]) for a in b2["achados"]] == ["main.py"])

    aqui = os.path.dirname(os.path.abspath(__file__))
    cli = subprocess.run([sys.executable, os.path.join(aqui, "arquivo_contexto.py"),
                          "--config", cfg_path, "ler",
                          os.path.join(projeto, ".env")],
                         capture_output=True, text=True)
    check("CLI recusa .env exit 2 sem vazar",
          cli.returncode == 2 and "nao-pode-sair" not in cli.stdout)
    cli2 = subprocess.run([sys.executable, os.path.join(aqui, "arquivo_contexto.py"),
                           "--config", cfg_path, "buscar", "notas"],
                          capture_output=True, text=True)
    check("CLI buscar exit 0", cli2.returncode == 0
          and "notas.md" in cli2.stdout)

    # rodada 68: teto da busca conta diretorio, limite e tetos da config
    for i in range(60):
        os.makedirs(os.path.join(projeto, f"vazia{i:03d}"), exist_ok=True)
    escreve(os.path.join(projeto, "vazia059", "alvo68.txt"), "x")
    teto_antigo = ac.MAX_ENTRADAS_BUSCA
    ac.MAX_ENTRADAS_BUSCA = 10
    try:
        b68 = ac.buscar("alvo68", cfg)
    finally:
        ac.MAX_ENTRADAS_BUSCA = teto_antigo
    check("busca conta diretorio e declara truncado",
          b68["truncado"] and b68["achados"] == [])
    check("limite 0 nao devolve achado a mais",
          len(ac.buscar("notas", cfg, limite=0)["achados"]) == 1)
    cfg_absurda = os.path.join(tmp, "absurda.json")
    escreve(cfg_absurda, json.dumps({"pastas_permitidas": [projeto],
            "teto_bytes": 10**12, "teto_tokens_aprox": 10**12}))
    ca = ac.carregar_config(cfg_absurda)
    check("teto da config tem teto proprio",
          ca["teto_bytes"] == ac.TETO_BYTES_MAX
          and ca["teto_tokens_aprox"] == ac.TETO_TOKENS_MAX)
    fifo = os.path.join(projeto, "cano.txt")
    os.mkfifo(fifo)
    try:
        ac.ler(fifo, cfg)
        check("FIFO recusado sem travar", False)
    except ac.Recusa:
        check("FIFO recusado sem travar", True)
    atalho_ok = os.path.join(projeto, "atalho-ok.md")
    os.symlink(os.path.join(projeto, "notas.md"), atalho_ok)
    escreve(os.path.join(projeto, "multibyte.md"), "á" * 5000)
    cfg_mb = dict(cfg, teto_bytes=998, teto_tokens_aprox=10000)
    r_mb = ac.ler(os.path.join(projeto, "multibyte.md"), cfg_mb)
    check("corte multibyte no teto nao recusa UTF-8 valido",
          r_mb["truncado"] and r_mb["chars_entregues"] == 499)
    escreve(os.path.join(projeto, "invalido.md"), b"\xff\xfeabc", "wb")
    try:
        ac.ler(os.path.join(projeto, "invalido.md"), cfg)
        check("UTF-8 invalido segue recusado", False)
    except ac.Recusa:
        check("UTF-8 invalido segue recusado", True)
    check("symlink pra dentro segue legivel",
          ac.ler(atalho_ok, cfg)["texto"] == "conteudo ok\n")
    # rodada 79: credencial em arquivo de nome inocente + nomes irmaos.
    # Valores falsos montados em runtime (lint E15 nao ve literal).
    disfarces = {
        "notas-aws.md": "chave: " + "AKIA" + "IOSFODNN7EXAMPLE\n",
        "config-app.md": "api_key = " + "sk-" + "proj-1234567890abcdefghij\n",
        "cabecalho.md": "Authorization: " + "Bearer " + "a" * 24 + "\n",
        "auth.json": '{"x": 1}\n',
        ".envrc": "export X=1\n",
        "cofre.kdbx": "dados\n",
    }
    for nome, conteudo in disfarces.items():
        escreve(os.path.join(projeto, nome), conteudo)
        try:
            ac.ler(os.path.join(projeto, nome), cfg)
            check(f"segredo disfarcado recusado: {nome}", False)
        except ac.Recusa:
            check(f"segredo disfarcado recusado: {nome}", True)
    escreve(os.path.join(projeto, "mencao.md"),
            "o token do A2A e a password do cofre ficam fora daqui\n")
    check("mencao sem valor segue legivel",
          "token do A2A" in ac.ler(os.path.join(projeto, "mencao.md"),
                                   cfg)["texto"])
    achados = ac.buscar("", cfg, limite=100)["achados"]
    nomes = {os.path.basename(a["caminho"]) for a in achados}
    check("busca nao lista auth.json/.envrc/kdbx",
          not ({"auth.json", ".envrc", "cofre.kdbx"} & nomes))

print(f"{'FAIL' if falhas else 'OK'}: {len(falhas)} falhas")
sys.exit(1 if falhas else 0)
