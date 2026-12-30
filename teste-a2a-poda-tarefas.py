#!/usr/bin/env python3
"""Poda de tarefas terminais em TODOS os caminhos do submit (rodada 36).

Bug: o teto MAX_TASKS_KEPT so rodava no caminho de sucesso. Rejeitada
por matriz deny/quota/fila cheia entrava em self.tasks sem poda --
spam de prompt negado enchia a memoria do notebook de 8 GB sem teto.
E a poda do sucesso removia a tarefa mas nao o by_message_id:
o indice de dedup vazava uma entrada por tarefa podada, pra sempre.
Viva (input-required) nunca e podada: espera humano (Q5).
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a2a_server as a2a

falhas = []
total = [0]


def check(nome, cond):
    total[0] += 1
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas.append(nome)


tmp = tempfile.mkdtemp(prefix="a2a-poda-")
a2a.STATE_DIR = tmp
a2a.TASKS_PATH = os.path.join(tmp, "tasks.jsonl")
a2a.AUDIT_PATH = os.path.join(tmp, "audit.jsonl")
a2a.LOG_PATH = os.path.join(tmp, "a2a.log")
a2a.MAX_TASKS_KEPT = 10

mgr = a2a.TaskManager()


def enviar(prompt, mid, echo=False):
    hist = {"role": "user", "messageId": mid,
            "parts": [{"kind": "text", "text": prompt}]}
    snap, err = mgr.submit(prompt, hist, "ctx-" + mid, echo=echo)
    assert err is None, err
    return snap


# Viva antiga plantada: poda nenhuma pode derrubar quem espera humano.
mgr.tasks["viva"] = {"id": "viva", "state": "input-required",
                     "context_id": "ctx-viva", "history": [],
                     "artifacts": [], "message_id": "mid-viva",
                     "caller": a2a.CHAMADOR_PRINCIPAL["nome"]}
mgr.by_message_id["mid-viva"] = "viva"

# Flood de negadas (terminal rejected): antes crescia sem teto.
ultima = None
for i in range(30):
    ultima = enviar("sudo systemctl stop waydroid", f"deny-{i}")
check("negada e terminal rejected",
      ultima["status"]["state"] == "rejected")
check(f"teto vale no caminho deny (tasks={len(mgr.tasks)} <= 11)",
      len(mgr.tasks) <= 11)  # 10 do teto + a viva
check("viva sobrevive ao flood de negadas", "viva" in mgr.tasks)
check("ultima negada presente", ultima["id"] in mgr.tasks)
check(f"by_message_id podado junto ({len(mgr.by_message_id)} entradas)",
      len(mgr.by_message_id) == len(mgr.tasks)
      and all(tid in mgr.tasks for tid in mgr.by_message_id.values()))

# Dedup da que ficou continua valendo; da podada, reenvio cria nova
# (declarado: dedup so cobre o que esta em memoria).
de_novo = enviar("sudo systemctl stop waydroid", "deny-29")
check("dedup da retida devolve a mesma", de_novo["id"] == ultima["id"])
recriada = enviar("sudo systemctl stop waydroid", "deny-0")
check("dedup da podada cria nova sem quebrar",
      recriada["id"] != ultima["id"]
      and recriada["status"]["state"] == "rejected")

# Caminho de sucesso (eco) tambem poda indice junto.
for i in range(15):
    enviar(f"eco {i}", f"eco-{i}", echo=True)
check(f"teto vale no sucesso (tasks={len(mgr.tasks)} <= 11)",
      len(mgr.tasks) <= 11)
check("by_message_id sem orfao apos sucesso",
      all(tid in mgr.tasks for tid in mgr.by_message_id.values()))
check("viva segue la no fim", "viva" in mgr.tasks)

print(f"{total[0] - len(falhas)}/{total[0]} PASS")
sys.exit(1 if falhas else 0)
