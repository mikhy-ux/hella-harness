#!/usr/bin/env python3
"""Prova Q5: checkpoint/recuperação de órfã idempotente, sem prompt/segredo,
metadados sobrevivem, input-required não é órfã, servidor importa.
Rodar: python3 teste-task-recovery.py"""
import json, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from task_recovery import checkpoint_record, recover_records

NOW = "2026-12-21T21:00:00-03:00"
task = {"id": "t1", "context_id": "c1", "state": "working",
        "prompt": "SEGREDO-DO-PROMPT", "prompt_chars": 16,
        "skill": "missao-codigo", "permission": {"decision": "allow"},
        "compact": {"tokensAfter": 10}, "snapshot": {"fileCount": 3},
        "diff": {"counts": {"changed": 1}},
        "tool_cards": [{"tool": "bash", "count": 2, "samples": ["bash: ls"],
                        "token": "NAO-PODE-IR"}],
        "terminal": {"readOnly": True, "lines": ["x" * 9000]},
        "artifacts": [], "history": []}
rec = checkpoint_record(task)
blob = json.dumps(rec)
assert "SEGREDO-DO-PROMPT" not in blob and "NAO-PODE-IR" not in blob
assert rec["snapshot"]["fileCount"] == 3 and rec["diff"]["counts"]["changed"] == 1
assert len(blob) <= 60000, len(blob)
print("PASS checkpoint sem prompt/segredo, metadados+teto ok")

records = [rec,
           {"id": "t2", "state": "submitted"},
           {"id": "t3", "state": "input-required"},
           {"id": "t4", "state": "working"}, {"id": "t4", "state": "completed"},
           {"id": "t5", "state": "auth-required"}]
tasks, orphans = recover_records(records, NOW)
assert sorted(o["id"] for o in orphans) == ["t1", "t2"], orphans
assert tasks["t1"]["state"] == "failed" and tasks["t1"]["error_kind"] == "restart"
assert tasks["t3"]["state"] == "input-required"
assert tasks["t5"]["state"] == "auth-required"
assert tasks["t4"]["state"] == "completed"  # último registro vence
print("PASS órfãs working/submitted -> failed(recuperável); input/auth sobrevivem")

# Idempotência: persistir órfãs convertidas e recuperar de novo = 0 órfãs.
records2 = records + [checkpoint_record({**t, "prompt_chars": 0})
                      for t in orphans]
_, orphans2 = recover_records(records2, NOW)
assert orphans2 == [], orphans2
print("PASS idempotente: segundo boot 0 órfãs (sem fantasma repetido)")

# Integração: servidor importa (card/módulo) e usa o checkpoint.
os.environ["HOME"] = tempfile.mkdtemp()
import a2a_server  # noqa: E402
assert a2a_server.AGENT_CARD["name"]
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "a2a_server.py"), encoding="utf-8").read()
assert "recover_records" in src and "recovered-orphan" in src
assert '"recovery": getattr' in src
print("PASS integração a2a_server importa + recovery no /health")
print("TOTAL PASS 4")
