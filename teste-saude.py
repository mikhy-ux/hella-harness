#!/usr/bin/env python3
"""Fixture Q6: /proc falso em tmp; prova soma, teto, nao-vazamento, exit."""
import json, os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import saude

falhas = []
def check(nome, cond):
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas.append(nome)

def proc_falso(raiz, disponivel_kb, processos):
    os.makedirs(raiz, exist_ok=True)
    with open(os.path.join(raiz, "meminfo"), "w") as fh:
        fh.write(f"MemTotal:        8192000 kB\n"
                 f"MemAvailable:    {disponivel_kb} kB\n")
    for pid, cmdline, rss_kb in processos:
        d = os.path.join(raiz, str(pid))
        os.makedirs(d)
        with open(os.path.join(d, "cmdline"), "wb") as fh:
            fh.write(b"\0".join(c.encode() for c in cmdline) + b"\0")
        with open(os.path.join(d, "status"), "w") as fh:
            fh.write("Name:\tx\n" + (f"VmRSS:\t{rss_kb} kB\n"
                                     if rss_kb is not None else ""))
        # stat: pid (comm com espaco) state + 10 campos + utime stime
        with open(os.path.join(d, "stat"), "w") as fh:
            fh.write(f"{pid} (proc com espaco) S " + "0 " * 10 + "30 12 0 0\n")

# rodada 73: classificacao por posicao no argv, nao substring.
# Quem so MENCIONA o nome nao entra na soma.
for cmd, esperado in [
        (["grep", "hella.py", "log.txt"], None),
        (["vim", "/opt/x/a2a_server.py"], None),
        (["tail", "-f", "waydroid.log"], None),
        (["python3", "-c", "print('opencode')"], None),
        (["python3", "-m", "hella"], None),
        (["less", "RELATORIO-opencode.md"], None),
        (["python3", "/opt/x/hella.py.bak"], None),
        (["python3", "/opt/x/meuhella.py"], None),
        (["bash", "-c", "echo appafk"], None),
        (["firefox", "https://x/opencode"], None),
        (["python3", "/opt/x/hella.py"], "hella-app"),
        (["python3", "-u", "-W", "ignore", "/opt/x/a2a_server.py"], "a2a"),
        (["/opt/x/hella.py"], "hella-app"),
        (["env", "FOO=1", "python3", "/opt/x/a2a_server.py"], "a2a"),
        (["waydroid", "session"], "farm"),
        (["python3", "/usr/lib/waydroid/waydroid.py", "container"], "farm"),
        (["com.exemplo.appafk"], "farm"),
        (["com.exemplo.appafk:remote"], "farm"),
        (["lxc-start", "-n", "waydroid", "-F"], "farm"),
        (["lxc-start", "-n", "outro"], None),
        (["opencode", "run"], "opencode"),
        (["/opt/x/.opencode/bin/opencode", "run"], "opencode"),
        ([], None),
]:
    check(f"classificar {cmd[:2]} -> {esperado}",
          saude.classificar(cmd) == esperado)

with tempfile.TemporaryDirectory() as tmp:
    # cenario ok: hella 300MiB + a2a 100MiB + farm 2000MiB, folga grande
    p1 = os.path.join(tmp, "proc-ok")
    proc_falso(p1, 4_000_000, [
        (101, ["python3", "/opt/x/hella.py", "--token=NAO-VAZAR-123"],
         300 * 1024),
        (102, ["python3", "/opt/x/a2a_server.py"], 100 * 1024),
        (103, ["waydroid", "session"], 2000 * 1024),
        (104, ["firefox"], 500 * 1024),  # fora das categorias
        # rodada 73: impostor mencionando os nomes, RSS gigante --
        # nao pode inflar nenhuma categoria nem disparar teto
        (105, ["grep", "-r", "hella.py a2a_server.py waydroid opencode"],
         9000 * 1024),
    ])
    snap = saude.coletar(p1)
    check("coleta ok e memoria", snap["ok"]
          and snap["memoria"]["total_mib"] == 8000
          and snap["memoria"]["disponivel_mib"] == 3906)
    check("soma por categoria", snap["categorias"]["hella-app"]["rss_mib"] == 300
          and snap["categorias"]["a2a"]["rss_mib"] == 100
          and snap["categorias"]["farm"]["rss_mib"] == 2000)
    check("processo fora da categoria ignorado",
          all(p["pid"] != 104 for p in snap["processos"]))
    check("cpu_ticks do stat com comm espacado",
          all(p["cpu_ticks"] == 42 for p in snap["processos"]))
    check("cmdline/segredo nao vaza", "NAO-VAZAR-123" not in json.dumps(snap)
          and "hella.py" not in json.dumps(snap))
    check("cenario ok sem achados", saude.avaliar(snap) == [])
    check("farm nunca e vitima na degradacao",
          "nunca" in snap["degradacao"][-1]
          and "farm" in snap["degradacao"][-1])

    # cenario pressao: hella+a2a estoura teto erro, disponivel baixo
    p2 = os.path.join(tmp, "proc-pressao")
    proc_falso(p2, 300 * 1024, [
        (201, ["python3", "hella.py"], 1500 * 1024),
        (202, ["python3", "a2a_server.py"], 500 * 1024),
        (203, ["com.exemplo.appafk"], None),  # sem VmRSS
    ])
    achados = saude.avaliar(saude.coletar(p2))
    regras = {(n, r) for n, r, _ in achados}
    check("teto hella+a2a erro", ("ERRO", "teto-hella-a2a") in regras)
    check("mem disponivel erro nomeia farm intocado",
          ("ERRO", "mem-disponivel") in regras
          and any("farm intocado" in d for _, _, d in achados))
    check("rss desconhecido vira aviso, soma e piso",
          ("AVISO", "rss-desconhecido") in regras)

    # CLI: exit codes e json
    aqui = os.path.dirname(os.path.abspath(__file__))
    r_ok = subprocess.run([sys.executable, os.path.join(aqui, "saude.py"),
                           "--proc", p1, "--json"],
                          capture_output=True, text=True)
    r_pressao = subprocess.run([sys.executable, os.path.join(aqui, "saude.py"),
                                "--proc", p2], capture_output=True, text=True)
    r_sem = subprocess.run([sys.executable, os.path.join(aqui, "saude.py"),
                            "--proc", os.path.join(tmp, "nada")],
                           capture_output=True, text=True)
    check("CLI ok exit 0 json valido", r_ok.returncode == 0
          and json.loads(r_ok.stdout)["ok"] is True)
    check("CLI pressao exit 2", r_pressao.returncode == 2
          and "ERRO" in r_pressao.stdout)
    check("CLI proc ausente exit 2 honesto", r_sem.returncode == 2
          and "nao encontrado" in r_sem.stdout)

    # somente leitura: fixture intacta apos coletar/avaliar/CLI
    antes = sorted(os.path.relpath(os.path.join(r, f), p1)
                   for r, _, fs in os.walk(p1) for f in fs)
    saude.avaliar(saude.coletar(p1))
    depois = sorted(os.path.relpath(os.path.join(r, f), p1)
                    for r, _, fs in os.walk(p1) for f in fs)
    check("somente leitura: nenhum arquivo criado", antes == depois)

print(f"teste-saude: {'FAIL ' + ', '.join(falhas) if falhas else 'todos PASS'}")
sys.exit(1 if falhas else 0)
