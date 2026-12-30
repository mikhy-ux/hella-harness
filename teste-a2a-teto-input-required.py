#!/usr/bin/env python3
"""Teto de input-required do A2A (rodada 38, 2026-12-26).

Antes: poda nunca derruba viva (Q5), entao flood de prompt "ask" criava
input-required sem teto, cada uma retendo o prompt inteiro -- provado
150 vivas / 3,7M chars com MAX_TASKS_KEPT=100. E APROVADO repetido com
fila cheia anexava a mensagem no history a cada retry, sem teto.
Agora: acima de MAX_INPUT_REQUIRED a nova nasce rejected(backpressure)
sem reter prompt; pendentes nao somem e voltam a aceitar apos RECUSADO;
history nao duplica messageId nem anexa aprovacao nao consumida.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a2a_server as a2a

tmp = tempfile.mkdtemp(prefix="a2a-teto-ask-")
a2a.STATE_DIR = tmp
a2a.TASKS_PATH = os.path.join(tmp, "tasks.jsonl")
a2a.AUDIT_PATH = os.path.join(tmp, "audit.jsonl")

falhas = []
def check(nome, cond):
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas.append(nome)

mgr = a2a.TaskManager(max_input_required=3)
n = [0]
def msg(texto="x"):
    n[0] += 1
    return {"messageId": f"m{n[0]}", "role": "user",
            "parts": [{"kind": "text", "text": texto}]}

snaps = [mgr.submit("apagar arquivo velho do projeto " + "x" * 5000,
                    msg(), f"ctx-{i}", echo=True)[0] for i in range(10)]
vivas = [t for t in mgr.tasks.values() if t["state"] == "input-required"]
check("flood ask capado em 3 vivas", len(vivas) == 3)
check("excedentes rejected backpressure",
      all(s["status"]["state"] == "rejected"
          and s["metadata"]["errorKind"] == "backpressure"
          for s in snaps[3:]))
check("rejected nao retem prompt",
      all(not mgr.tasks[s["id"]]["prompt"] for s in snaps[3:]))
check("pendentes intactas com prompt p/ retomada",
      all(t["prompt"] for t in vivas))

# RECUSADO libera vaga: proxima ask volta a aguardar
mgr.submit("RECUSADO", msg("RECUSADO"), "ctx-0", echo=True)
snap, _ = mgr.submit("apagar arquivo velho do projeto", msg(), "ctx-novo",
                     echo=True)
check("apos RECUSADO nova ask aguarda",
      snap["status"]["state"] == "input-required")

# history: mesmo messageId de aprovacao nao duplica
tid = snap["id"]
antes = len(mgr.tasks[tid]["history"])
aprov = {"messageId": "aprov-1", "role": "user",
         "parts": [{"kind": "text", "text": "RECUSADO"}]}
mgr.submit("RECUSADO", aprov, "ctx-novo", echo=True)
check("history anexa uma vez", len(mgr.tasks[tid]["history"]) == antes + 1)

# APROVADO com fila cheia nao anexa nem consome (retry spam)
snap2, _ = mgr.submit("apagar arquivo velho do projeto", msg(), "ctx-fila",
                      echo=True)
tid2 = snap2["id"]
# fila cheia de verdade: worker ocupado com eco lento + MAX_QUEUE ecos
# enfileirados (ids falsos o worker drena na hora -- flake na suite)
mgr.submit("listar arquivos do projeto", msg(), "ctx-eco",
           echo=True, echo_delay=10)
import time
time.sleep(0.3)  # worker pega o eco lento
for i in range(a2a.MAX_QUEUE):
    mgr.submit("listar arquivos do projeto", msg(), f"ctx-eco-{i}",
               echo=True, echo_delay=10)
for _ in range(20):
    mgr.submit("APROVADO", msg("APROVADO"), "ctx-fila", echo=True)
check("APROVADO com fila cheia nao incha history",
      len(mgr.tasks[tid2]["history"]) == 1
      and mgr.tasks[tid2]["state"] == "input-required")

print(f"{'FALHAS: ' + str(falhas) if falhas else 'TODOS PASS'}")
sys.exit(1 if falhas else 0)
