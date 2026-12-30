#!/usr/bin/env python3
"""Compactacao do a2a-tasks.jsonl (rodada 25, 2026-12-25).

Bug provado antes do conserto: a rotacao cega (>5 MB -> .1,
sobrescrevendo o .1 anterior) apagava o unico checkpoint de tarefa
input-required antiga; no restart ela sumia em silencio. O teto de
2000 linhas no boot enterrava a mesma tarefa. Agora: compacta
(viva nunca some), le o .1 legado e nao tem teto de linhas.
Auditoria continua rodando (historico, nao estado).
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a2a_server as a2a
from task_recovery import compact_records

falhas = []
total = [0]


def check(nome, cond):
    total[0] += 1
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas.append(nome)


def rec(tid, state, **kw):
    base = {"id": tid, "state": state, "context_id": "ctx-" + tid,
            "history": [], "artifacts": []}
    base.update(kw)
    return base


# --- puro: compact_records -------------------------------------------
regs = [rec("viva", "input-required"), rec("trabalhando", "working"),
        rec("estranha", "estado-novo")]
regs += [rec(f"t{i}", "completed") for i in range(10)]
regs.append(rec("t0", "failed"))  # ultimo registro vence
out = compact_records(regs, max_terminal=3)
ids = [r["id"] for r in out]
check("viva/trabalhando/desconhecida ficam",
      all(x in ids for x in ("viva", "trabalhando", "estranha")))
check("terminal capado nas 3 mais recentes (t0 reabriu por ultimo)",
      [i for i in ids if i[0] == "t" and i[1:].isdigit()]
      == ["t8", "t9", "t0"]
      and out[-1]["state"] == "failed")

# --- integracao: flood com rotacoes nao apaga quem espera humano -----
tmp = tempfile.mkdtemp(prefix="a2a-compact-")
a2a.STATE_DIR = tmp
a2a.TASKS_PATH = os.path.join(tmp, "tasks.jsonl")
a2a.AUDIT_PATH = os.path.join(tmp, "audit.jsonl")
a2a.JSONL_MAX_BYTES = 2000
a2a._append_jsonl(a2a.TASKS_PATH, rec("esperando", "input-required"))
for i in range(60):
    a2a._append_jsonl(a2a.TASKS_PATH,
                      rec(f"t{i}", "completed", pad="x" * 200))
mgr = a2a.TaskManager()
check("input-required sobrevive a flood+restart",
      mgr.tasks.get("esperando", {}).get("state") == "input-required")
check("sem .1 de tasks (compactou, nao rodou)",
      not os.path.exists(a2a.TASKS_PATH + ".1"))
check("arquivo de tasks limitado apos compactacoes",
      os.path.getsize(a2a.TASKS_PATH) < 20000)

# --- legado: .1 da rotacao antiga e lido, main vence ------------------
tmp2 = tempfile.mkdtemp(prefix="a2a-legado-")
a2a.STATE_DIR = tmp2
a2a.TASKS_PATH = os.path.join(tmp2, "tasks.jsonl")
a2a.AUDIT_PATH = os.path.join(tmp2, "audit.jsonl")
with open(a2a.TASKS_PATH + ".1", "w", encoding="utf-8") as fh:
    fh.write(json.dumps(rec("antiga", "input-required")) + "\n")
    fh.write(json.dumps(rec("orfan", "working")) + "\n")
    fh.write(json.dumps(rec("mudou", "working")) + "\n")
    fh.write("linha quebrada {\n")
with open(a2a.TASKS_PATH, "w", encoding="utf-8") as fh:
    fh.write(json.dumps(rec("mudou", "completed")) + "\n")
mgr2 = a2a.TaskManager()
check(".1 legado: input-required recuperada",
      mgr2.tasks.get("antiga", {}).get("state") == "input-required")
check(".1 legado: orfan working -> failed(recuperavel)",
      mgr2.tasks.get("orfan", {}).get("state") == "failed"
      and mgr2.tasks["orfan"].get("error_kind") == "restart")
check("registro novo no main vence o .1",
      mgr2.tasks.get("mudou", {}).get("state") == "completed")

# --- enterro: viva sob 2500 linhas terminais --------------------------
tmp3 = tempfile.mkdtemp(prefix="a2a-enterro-")
a2a.STATE_DIR = tmp3
a2a.TASKS_PATH = os.path.join(tmp3, "tasks.jsonl")
a2a.AUDIT_PATH = os.path.join(tmp3, "audit.jsonl")
with open(a2a.TASKS_PATH, "w", encoding="utf-8") as fh:
    fh.write(json.dumps(rec("enterrada", "input-required")) + "\n")
    for i in range(2500):
        fh.write(json.dumps(rec(f"t{i}", "completed")) + "\n")
mgr3 = a2a.TaskManager()
check("viva sob 2500 linhas nao some (sem teto de linhas)",
      mgr3.tasks.get("enterrada", {}).get("state") == "input-required")
check("memoria capada: viva + <=200 terminais",
      len(mgr3.tasks) <= 201)

# --- auditoria continua rodando p/ .1 ---------------------------------
a2a.JSONL_MAX_BYTES = 500
for i in range(20):
    a2a._append_jsonl(a2a.AUDIT_PATH, {"evento": i, "pad": "y" * 100})
check("auditoria roda p/ .1 (historico, nao estado)",
      os.path.exists(a2a.AUDIT_PATH + ".1"))

print(f"teste-a2a-compactacao: {total[0] - len(falhas)}/{total[0]} PASS"
      if not falhas else f"FALHOU: {falhas}")
sys.exit(1 if falhas else 0)
