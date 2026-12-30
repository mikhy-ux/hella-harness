#!/usr/bin/env python3
"""Rodada 54: hash do gate streaming so-regular.

Antes: snapshot/hash_artifact/_sha_file eram f.read() inteiro (64 MiB =
pico ~81 MB) e FIFO na pasta vigiada travava o hook pra sempre
(timeout provado). Agora regular hasheia em pedacos, symlink hasheia o
alvo, especial entra como marcador sem abrir e nunca vira prova."""
import hashlib, os, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "gate"))
import hook, ledger  # noqa: E402

n = 0
def ok(cond, msg):
    global n; n += 1
    assert cond, msg
    print("PASS", msg)

with tempfile.TemporaryDirectory() as d:
    grande = os.path.join(d, "grande.bin")
    with open(grande, "wb") as f:
        f.truncate(64 * 1024 * 1024)
    code = (f"import sys,resource;sys.path.insert(0,{os.path.join(HERE,'gate')!r});"
            f"import ledger;r=ledger.hash_artifact(None,{grande!r},'write');"
            "print(r['size'],resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                         text=True, timeout=30).stdout.split()
    ok(out[0] == str(64 * 1024 * 1024) and int(out[1]) < 40 * 1024,
       f"64 MiB streaming, pico {out[1]} KiB")

    fifo = os.path.join(d, "fifo"); os.mkfifo(fifo)
    alvo = os.path.join(d, "alvo.txt"); open(alvo, "w").write("oi")
    link = os.path.join(d, "link"); os.symlink(alvo, link)
    link_zero = os.path.join(d, "link-zero"); os.symlink("/dev/zero", link_zero)
    # snapshot com FIFO/link em subprocess com timeout: nao trava
    code = (f"import sys,json;sys.path.insert(0,{os.path.join(HERE,'gate')!r});"
            f"import hook;print(json.dumps(hook.snapshot([{d!r}])))")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                       text=True, timeout=10)
    ok(r.returncode == 0, "snapshot com FIFO nao trava")
    snap = hook.snapshot([d])
    ok(snap[alvo]["sha256"] == hashlib.sha256(b"oi").hexdigest(),
       "regular hasheia conteudo")
    ok(snap[link]["sha256"] != snap[alvo]["sha256"], "symlink hasheia alvo")
    antes = dict(snap)
    os.unlink(link); os.symlink(grande, link)
    esc, _, _ = hook.diff_snapshot(antes, hook.snapshot([d]))
    ok(link in esc, "retarget de symlink detectado como escrita")
    ok(ledger.hash_artifact(None, fifo, "write")["sha256"] is None,
       "FIFO nao vira prova de conteudo")
    ok(ledger.hash_artifact(None, link_zero, "write")["sha256"] is None,
       "symlink p/ /dev/zero nao vira prova nem le sem fim")
    ok(ledger.hash_artifact(None, link, "write")["size"] == 64 * 1024 * 1024,
       "symlink p/ regular hasheia o alvo")
    for arq in ("gate/hook.py", "gate/ledger.py", "gate/gate_saida.py"):
        fonte = open(os.path.join(HERE, arq)).read()
        ok(".read())" not in fonte.replace(" ", ""), f"sem read() inteiro em {arq}")
print(f"PASS gate-hash-limitado {n} checks")
