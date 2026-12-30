#!/usr/bin/env python3
"""Retomada input-required do A2A (rodada 20, 2026-12-25).

Antes: matriz ask -> input-required sem caminho de volta; APROVADO no
mesmo contextId virava tarefa nova e a original pendurava pra sempre.
Agora: APROVADO retoma a MESMA tarefa (reclassifica: deny continua
negando), RECUSADO fecha rejected, contextId errado nao retoma nada,
prompt perdido no restart fecha rejected honesto em vez de rodar vazio.
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a2a_server as a2a

tmp = tempfile.mkdtemp(prefix="a2a-retomada-")
a2a.STATE_DIR = tmp
a2a.TASKS_PATH = os.path.join(tmp, "tasks.jsonl")
a2a.AUDIT_PATH = os.path.join(tmp, "audit.jsonl")

falhas = []
def check(nome, cond):
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas.append(nome)

mgr = a2a.TaskManager()  # worker real; echo nao chama OpenCode
n = [0]
def msg(texto):
    n[0] += 1
    return {"messageId": f"m{n[0]}", "role": "user",
            "parts": [{"kind": "text", "text": texto}]}

# ask -> input-required
snap, _ = mgr.submit("apagar arquivo velho do projeto", msg("x"), "ctx-1",
                     echo=True)
check("ask vira input-required", snap["status"]["state"] == "input-required")
tid = snap["id"]

# contextId errado nao retoma (vira tarefa normal nova)
snap2, _ = mgr.submit("APROVADO", msg("APROVADO"), "ctx-errado", echo=True)
check("contextId errado nao retoma a original",
      snap2["id"] != tid
      and mgr.get(tid)["status"]["state"] == "input-required")

# texto qualquer no mesmo contextId tambem nao aprova
snap3, _ = mgr.submit("pode ir, confio", msg("pode"), "ctx-1", echo=True)
check("sem APROVADO explicito nao retoma",
      snap3["id"] != tid
      and mgr.get(tid)["status"]["state"] == "input-required")

# APROVADO no mesmo contextId retoma a MESMA tarefa e ela conclui (echo)
snap4, _ = mgr.submit("APROVADO pelo usuário", msg("APROVADO"), "ctx-1",
                      echo=True)
check("APROVADO retoma a mesma tarefa", snap4["id"] == tid)
for _ in range(50):
    if mgr.get(tid)["status"]["state"] in a2a.TERMINAL_STATES:
        break
    time.sleep(0.1)
check("tarefa retomada conclui", mgr.get(tid)["status"]["state"] == "completed")

# RECUSADO fecha rejected
snap5, _ = mgr.submit("git commit das mudancas", msg("x"), "ctx-2", echo=True)
check("segunda ask input-required",
      snap5["status"]["state"] == "input-required")
snap6, _ = mgr.submit("RECUSADO", msg("RECUSADO"), "ctx-2", echo=True)
check("RECUSADO fecha rejected na mesma tarefa",
      snap6["id"] == snap5["id"]
      and snap6["status"]["state"] == "rejected")

# aprovacao nao fura deny: candidata com prompt deny (ex.: matriz mudou)
snap7, _ = mgr.submit("apagar arquivo velho", msg("x"), "ctx-3", echo=True)
mgr.tasks[snap7["id"]]["prompt"] = "rodar sudo apt install x"
snap8, _ = mgr.submit("APROVADO", msg("APROVADO"), "ctx-3", echo=True)
check("APROVADO nao fura deny na reclassificacao",
      snap8["status"]["state"] == "rejected")

# prompt perdido no restart: fecha rejected honesto, nao roda vazio
snap9, _ = mgr.submit("apagar arquivo velho", msg("x"), "ctx-4", echo=True)
mgr.tasks[snap9["id"]]["prompt"] = ""
snap10, _ = mgr.submit("APROVADO", msg("APROVADO"), "ctx-4", echo=True)
check("prompt perdido fecha rejected com motivo",
      snap10["status"]["state"] == "rejected"
      and "reenvie" in str(snap10))

check("card declara a retomada", "APROVADO/RECUSADO" in a2a.AGENT_CARD["description"])

print(f"\n{len(falhas)} falha(s)")
sys.exit(1 if falhas else 0)
