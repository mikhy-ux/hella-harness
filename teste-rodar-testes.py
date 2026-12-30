#!/usr/bin/env python3
"""Fixture do rodar-testes.py: pass/fail/timeout/vazio com dirs temporarios
(nunca roda a suite real de dentro dela mesma)."""
import json, os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
RUNNER = os.path.join(HERE, "rodar-testes.py")
falhas = 0


def check(nome, cond):
    global falhas
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas += 1


def escrever(d, nome, corpo):
    with open(os.path.join(d, nome), "w") as fh:
        fh.write(corpo)


with tempfile.TemporaryDirectory() as d:
    escrever(d, "teste-ok.py", "print('ok')\n")
    escrever(d, "teste-quebra.py", "import sys; print('boom'); sys.exit(3)\n")
    escrever(d, "nao-e-teste.py", "import sys; sys.exit(9)\n")
    r = subprocess.run([sys.executable, RUNNER, d], capture_output=True, text=True)
    check("fail detectado exit 1", r.returncode == 1)
    check("nomeia o que falhou", "FALHOU: teste-quebra.py" in r.stdout)
    check("ignora nao-teste", "nao-e-teste" not in r.stdout)
    check("conta 1/2", "1/2 PASS" in r.stdout)

with tempfile.TemporaryDirectory() as d:
    escrever(d, "teste-ok.py", "print('ok')\n")
    r = subprocess.run([sys.executable, RUNNER, "--json", d],
                       capture_output=True, text=True)
    check("so verdes exit 0 + json", r.returncode == 0 and '"falhas": 0' in r.stdout)

with tempfile.TemporaryDirectory() as d:
    escrever(d, "teste-lento.py", "import time; time.sleep(30)\n")
    r = subprocess.run([sys.executable, RUNNER, "--timeout", "1", d],
                       capture_output=True, text=True)
    check("timeout vira FAIL exit 1", r.returncode == 1 and "TIMEOUT" in r.stdout)

with tempfile.TemporaryDirectory() as d:
    r = subprocess.run([sys.executable, RUNNER, d], capture_output=True, text=True)
    check("suite vazia exit 2 (nao e verde)", r.returncode == 2)

# rodada 50: teste cuspindo 64 MiB nao pode estourar a memoria do runner
# (antes pico 192 MiB) nem esconder a ultima linha; truncamento declarado.
with tempfile.TemporaryDirectory() as d:
    escrever(d, "teste-cuspe.py",
             "import sys; sys.stdout.write('x'*(64*1024*1024)+'\\nfim\\n')\n")
    r = subprocess.run([sys.executable, RUNNER, "--json", d],
                       capture_output=True, text=True)
    res = json.loads(r.stdout)["resultados"][0] if r.returncode == 0 else {}
    check("cuspe 64MiB: exit 0, ultima linha fim, truncado declarado",
          r.returncode == 0 and res.get("ultima_linha") == "fim"
          and res.get("saida_truncada") is True
          and res.get("saida_bytes") == 64 * 1024 * 1024 + 5)

print(f"teste-rodar-testes: {falhas} falha(s)")
sys.exit(1 if falhas else 0)
