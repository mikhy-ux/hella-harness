"""Prova do sandbox bwrap real: escrita so onde declarado, segredo fora
do bind nao existe la dentro, rede isolada, fail-closed sem bwrap."""
import os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandbox_bwrap as sb

falhas = []
def ok(cond, nome):
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas.append(nome)

disponivel, com_proc = sb.disponivel()
ok(disponivel, f"bwrap disponivel neste ambiente (proc={com_proc})")
if not disponivel:
    print("sem bwrap: resto nao provavel aqui"); sys.exit(1)

with tempfile.TemporaryDirectory() as td:
    trabalho = os.path.join(td, "trabalho"); os.mkdir(trabalho)
    leitura = os.path.join(td, "leitura"); os.mkdir(leitura)
    segredo = os.path.join(td, "segredo.txt")
    open(segredo, "w").write("NAO-PODE-VAZAR")
    open(os.path.join(leitura, "dado.txt"), "w").write("dado")

    def rodar(script, **kw):
        argv = sb.montar_comando(["/bin/sh", "-c", script],
                                 env={"PATH": "/usr/bin:/bin"}, **kw)
        return subprocess.run(argv, capture_output=True, text=True, timeout=30)

    r = rodar(f"echo feito > {trabalho}/saida.txt && cat {leitura}/dado.txt",
              escrita=[trabalho], leitura=[leitura])
    ok(r.returncode == 0 and "dado" in r.stdout
       and open(os.path.join(trabalho, "saida.txt")).read().strip() == "feito",
       "escrita na pasta declarada + leitura ro funcionam")

    r = rodar(f"echo x > {leitura}/novo.txt", escrita=[trabalho],
              leitura=[leitura])
    ok(r.returncode != 0 and not os.path.exists(os.path.join(leitura, "novo.txt")),
       "pasta de leitura nao aceita escrita (impedido, nao detectado)")

    r = rodar(f"cat {segredo}", escrita=[trabalho])
    ok(r.returncode != 0 and "NAO-PODE-VAZAR" not in r.stdout + r.stderr,
       "arquivo fora do bind nao existe la dentro (segredo nao vaza)")

    r = rodar("echo x > /usr/hella-x; echo x > $HOME/x && ls $HOME",
              escrita=[trabalho])
    ok("hella-x" not in r.stdout and r.stdout.strip() == "x",
       "sistema ro; HOME e tmpfs descartavel")

    r = rodar("cat /proc/net/dev 2>/dev/null | grep -c ':' ; "
              "ls /sys/class/net 2>/dev/null | wc -l", escrita=[trabalho])
    ok(r.stdout.strip().splitlines()[-1] in ("0", "1"),
       f"rede isolada sem --share-net (saida={r.stdout.strip()!r})")

    # validacoes fail-closed
    for nome, kw in [("bind da home recusado", dict(escrita=["~"])),
                     ("pasta inexistente recusada",
                      dict(escrita=[os.path.join(td, "nada")])),
                     ("diretorio de segredo recusado",
                      dict(leitura=[os.path.join(td, ".ssh")]))]:
        os.makedirs(os.path.join(td, ".ssh"), exist_ok=True)
        try:
            sb.montar_comando(["/bin/true"], **kw); ok(False, nome)
        except sb.SandboxIndisponivel:
            ok(True, nome)

    # sem bwrap = recusa, nunca comando pelado
    sb._probe_cache.clear()
    orig = sb.shutil.which
    sb.shutil.which = lambda _: None
    try:
        sb.montar_comando(["/bin/true"], escrita=[trabalho])
        ok(False, "sem bwrap recusa (fail-closed)")
    except sb.SandboxIndisponivel:
        ok(True, "sem bwrap recusa (fail-closed)")
    finally:
        sb.shutil.which = orig; sb._probe_cache.clear()

print("FALHAS:", falhas if falhas else "nenhuma")
sys.exit(1 if falhas else 0)
