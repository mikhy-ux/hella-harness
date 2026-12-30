#!/usr/bin/env python3
"""Rodada 55: saida de subprocesso do gate com teto.

Antes: hook.run_cmd guardava a saida inteira (64 MiB = pico de
131 MiB medido) so pra hashear e guardar o trecho; _ssh, passo
direto da missao e juiz_real idem sem teto. Agora drena sob teto
com sha256 incremental da saida INTEIRA, truncamento declarado no
ledger, juiz truncado = indisponivel (fail-closed)."""
import hashlib, json, os, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "gate"))
import hook, juiz_real  # noqa: E402

n = 0
def ok(cond, msg):
    global n; n += 1
    assert cond, msg
    print("PASS", msg)

CUSPE = "import sys;sys.stdout.write('x'*%d);print('FIM')"

with tempfile.TemporaryDirectory() as d:
    # 1. cuspe grande: cauda limitada, sha/total da saida inteira
    esperado = b"x" * (8 * 1024 * 1024) + b"FIM\n"
    r = hook.run_cmd(os.path.join(d, "l1.jsonl"), "s", "t", d, [d],
                     [sys.executable, "-c", CUSPE % (8 * 1024 * 1024)])
    ok(r["exit_code"] == 0 and r["output_truncado"]
       and r["output_bytes"] == len(esperado)
       and len(r["output"].encode()) <= hook.SAIDA_MAX + 200
       and r["output"].rstrip().endswith("FIM")
       and "truncada" in r["output"],
       "cuspe 8 MiB: cauda sob teto, total exato, truncado declarado")
    ev = json.loads(open(os.path.join(d, "l1.jsonl")).readlines()[-1])
    ok(ev["output_sha256"] == hashlib.sha256(esperado).hexdigest()
       and ev["output_bytes"] == len(esperado)
       and ev["output_truncado"] is True,
       "ledger: output_sha256 e da saida INTEIRA, nao da cauda")

    # 2. saida normal intacta, sha igual ao algoritmo antigo
    r = hook.run_cmd(os.path.join(d, "l2.jsonl"), "s", "t", d, [d],
                     [sys.executable, "-c", "import sys;print('oi',flush=True);print('erro',file=sys.stderr,flush=True)"])
    ev = json.loads(open(os.path.join(d, "l2.jsonl")).readlines()[-1])
    ok(r["output"] == "oi\nerro\n" and not r["output_truncado"]
       and ev["output_sha256"] == hashlib.sha256(b"oi\nerro\n").hexdigest(),
       "saida normal intacta (stderr mesclado), sha inalterado")

    # 3. timeout mata grupo e preserva cauda parcial
    r = hook.run_cmd(os.path.join(d, "l3.jsonl"), "s", "t", d, [d],
                     [sys.executable, "-c",
                      "import time;print('antes',flush=True);time.sleep(30)"],
                     timeout=1)
    ok(r["exit_code"] == 124 and "antes" in r["output"]
       and "timeout" in r["output"], "timeout: exit 124 + cauda parcial")

    # 4. comando inexistente segue 127
    r = hook.run_cmd(os.path.join(d, "l4.jsonl"), "s", "t", d, [d],
                     ["comando-que-nao-existe-xyz"])
    ok(r["exit_code"] == 127, "inexistente: exit 127 preservado")

    # 5. pico de RAM com 64 MiB em subprocess (antes: +131 MiB)
    code = ("import resource,sys,tempfile,os;"
            f"sys.path.insert(0,{os.path.join(HERE,'gate')!r});import hook;"
            "d=tempfile.mkdtemp();"
            "a=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss;"
            "r=hook.run_cmd(os.path.join(d,'l.jsonl'),'s','t',d,[d],"
            "[sys.executable,'-c',\"import sys;sys.stdout.write('x'*64*1024*1024)\"]);"
            "print(r['output_bytes'],"
            "resource.getrusage(resource.RUSAGE_SELF).ru_maxrss-a)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                         text=True, timeout=60).stdout.split()
    ok(out[0] == str(64 * 1024 * 1024) and int(out[1]) < 32 * 1024,
       f"64 MiB drenado sob teto, pico +{out[1]} KiB")

    # 6. juiz: stdout truncado = indisponivel, nunca veredito parcial
    falso = os.path.join(d, "ssh-falso.sh")
    with open(falso, "w") as f:
        f.write("#!/bin/sh\ncat >/dev/null\n"
                "python3 -c \"import sys;sys.stdout.write('y'*2*1024*1024)\"\n")
    os.chmod(falso, 0o755)
    try:
        juiz_real.modelo_fn("prompt", timeout=30, ssh_script=falso)
        ok(False, "juiz truncado deveria levantar")
    except juiz_real.JuizRealIndisponivel as e:
        ok("truncado" in str(e), "juiz truncado = indisponivel fail-closed")
    with open(falso, "w") as f:
        f.write("#!/bin/sh\ncat\n")  # ecoa o prompt
    ok(juiz_real.modelo_fn("veredito", timeout=30,
                           ssh_script=falso) == "veredito",
       "juiz normal: prompt via stdin, stdout intacto")

# 7. regressao de fonte: nenhum capture inteiro no gate
for nome in ("hook.py", "missao.py", "juiz_real.py"):
    linhas = [l for l in open(os.path.join(HERE, "gate", nome))
              if "Antes" not in l and "propaga" not in l]
    fonte = "".join(linhas)
    ok("capture_output" not in fonte and "subprocess.run(" not in fonte,
       f"{nome}: sem capture_output/subprocess.run sem teto")

print(f"{n} PASS")
