#!/usr/bin/env python3
"""Rodada 62: leitores JSONL linha a linha sem teto.

Antes: gate_log/event_log iteravam `for linha in open(...)` -- FIFO
travava pra sempre (timeout 124 provado nos dois e no ler_cauda) e
linha unica de 64 MiB era carregada inteira (pico 173 MB no gate_log,
aceita como valida). a2a _ler_registros idem no boot.
Agora: iter_linhas_limitado (so regular O_NONBLOCK, linha sob teto
drenada sem guardar, total declarado) nos tres + ler_cauda/inicio
so-regular. Descarte e contado/nomeado, nunca parcial como inteiro.
"""
import json
import os
import subprocess
import sys
import tempfile

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
import event_log
import gate_log
from leitura_limitada import iter_linhas_limitado, ler_cauda, ler_inicio

falhas = []


def check(nome, cond, detalhe=""):
    print(("PASS " if cond else "FAIL ") + nome
          + (f" — {detalhe}" if detalhe and not cond else ""))
    if not cond:
        falhas.append(nome)


tmp = tempfile.mkdtemp(prefix="jsonl-limitado-")
fifo = os.path.join(tmp, "fifo")
os.mkfifo(fifo)

# FIFO: nenhum dos tres trava; erro nomeado/contado
ev, erros = gate_log.ler(fifo)
check("gate_log FIFO = erro nomeado, sem travar",
      ev == [] and any("regular" in e for e in erros), str(erros))
recs, desc, erro = event_log.ler_registros(fifo)
check("event_log FIFO = erro nomeado, sem travar",
      recs == [] and erro and "regular" in erro, str(erro))
for fn, nome in ((ler_cauda, "ler_cauda"), (ler_inicio, "ler_inicio")):
    try:
        fn(fifo)
        check(f"{nome} FIFO recusado", False)
    except ValueError:
        check(f"{nome} FIFO recusado", True)

# linha gigante no meio: descartada nomeada, vizinhas legiveis
bom = {"tipo": "conclusao_aprovada", "sessao_id": "s", "tarefa_id": "t1",
       "ts": "2026-12-28", "prova_tipo": "teste", "prova_ref": "x"}
gigante = dict(bom, tarefa_id="t2", detalhe="A" * (2 * 1024 * 1024))
p = os.path.join(tmp, "gate.jsonl")
with open(p, "w", encoding="utf-8") as f:
    f.write(json.dumps(bom) + "\n" + json.dumps(gigante) + "\n"
            + json.dumps(dict(bom, tarefa_id="t3")) + "\n")
ev, erros = gate_log.ler(p)
check("gate_log linha gigante descartada, vizinhas lidas",
      [e["tarefa_id"] for e in ev] == ["t1", "t3"]
      and any("linha 2" in e and "teto" in e for e in erros),
      f"{[e.get('tarefa_id') for e in ev]} {erros}")

# nao-UTF8 vira erro de linha, nao traceback
p2 = os.path.join(tmp, "gate2.jsonl")
with open(p2, "wb") as f:
    f.write(b'{"tipo": "\xff"}\n' + json.dumps(bom).encode() + b"\n")
ev, erros = gate_log.ler(p2)
check("gate_log nao-UTF8 = erro de linha, resto le",
      len(ev) == 1 and any("linha 1" in e for e in erros), str(erros))

# event_log: gigante + quebrada contam descarte; normal resume
audit = {"ts": "t", "taskId": "a1", "event": "completed",
         "state": "completed", "durationSec": 3}
p3 = os.path.join(tmp, "audit.jsonl")
with open(p3, "w", encoding="utf-8") as f:
    f.write(json.dumps(audit) + "\n{quebrada\n"
            + json.dumps(dict(audit, taskId="a2",
                              skill="x" * (128 * 1024))) + "\n")
recs, desc, erro = event_log.ler_registros(p3)
s = event_log.summarize(recs, desc)
check("event_log descarta contando (quebrada+gigante)",
      erro is None and desc == 2 and s["tasks"] == 1
      and s["discardedLines"] == 2, f"{desc} {erro} {s}")

# total acima do teto: erro, parcial declarado (nao verde)
p4 = os.path.join(tmp, "total.jsonl")
with open(p4, "w", encoding="utf-8") as f:
    for i in range(50):
        f.write(json.dumps(dict(bom, tarefa_id=f"t{i}")) + "\n")
try:
    list(iter_linhas_limitado(p4, 4096, max_total_bytes=1024))
    check("total acima do teto levanta", False)
except ValueError as e:
    check("total acima do teto levanta", "teto total" in str(e))

# linha exatamente no teto le; teto+1 nao
p5 = os.path.join(tmp, "borda.jsonl")
with open(p5, "wb") as f:
    f.write(b"a" * 100 + b"\n" + b"b" * 101 + b"\n" + b"c\n")
linhas = list(iter_linhas_limitado(p5, 100))
check("borda: =teto le, teto+1 vira None, seguinte le",
      linhas[0][1] == b"a" * 100 and linhas[1][1] is None
      and linhas[2][1] == b"c", str([(n, None if v is None else len(v))
                                     for n, v in linhas]))

# normais intactos: metricas reais e cauda/inicio
p_met = os.path.join(tmp, "metricas-gate.jsonl")
with open(p_met, "w", encoding="utf-8") as f:
    f.write('{"tipo": "conclusao_aprovada", "sessao_id": "s", '
            '"tarefa_id": "t", "ts": "2026-01-01T00:00:00Z", '
            '"prova_tipo": "teste", "prova_ref": "fixture exit 0"}\n')
ev, erros = gate_log.ler(p_met)
check("metricas-gate (fixture) le sem erro", len(ev) > 0 and erros == [],
      f"{len(ev)} eventos, erros={erros[:2]}")
p6 = os.path.join(tmp, "log.txt")
with open(p6, "w", encoding="utf-8") as f:
    f.write("inicio " + "x" * 200000 + " fim")
check("ler_cauda/inicio normais intactos",
      ler_cauda(p6).endswith(" fim") and ler_inicio(p6).startswith("inicio"))

# CLI event_log em FIFO sai 1 nomeado (antes: timeout 124)
r = subprocess.run([sys.executable, os.path.join(AQUI, "event_log.py"),
                    fifo, "--json"], capture_output=True, text=True,
                   timeout=10)
check("CLI event_log FIFO exit 1 com erroLeitura",
      r.returncode == 1 and "erroLeitura" in r.stdout, r.stdout[:200])

# regressao de fonte: nenhum leitor volta pro for-sem-teto
for nome in ("gate_log.py", "event_log.py", "a2a_server.py"):
    fonte = open(os.path.join(AQUI, nome), encoding="utf-8").read()
    check(f"{nome} usa iter_linhas_limitado",
          "iter_linhas_limitado(" in fonte)
    check(f"{nome} sem iteracao de linha sem teto",
          "for line in fh" not in fonte
          and "for line in open" not in fonte
          and "enumerate(f, 1)" not in fonte)

print(f"TOTAL {'FAIL ' + str(falhas) if falhas else 'PASS'} "
      f"jsonl-limitado ({'falhas: ' + str(len(falhas)) if falhas else 'ok'})")
sys.exit(1 if falhas else 0)
