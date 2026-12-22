#!/usr/bin/env python3
"""Prova do event log tipado + inbox. Rodar: python3 teste-event-log.py"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from event_log import make_event, normalize, summarize, validate_event

T = {"id": "t1", "context_id": "c1", "state": "completed",
     "skill": "missao-codigo", "prompt_chars": 42, "duration_sec": 12.5,
     "permission": {"verdict": "allow"}, "compact": {"tier": "12k"},
     "prompt": "NUNCA deve vazar", "error_kind": None}
ev = make_event(T, "completed", "2026-12-21T21:00:00-03:00")
assert ev["type"] == "RUN_FINISHED" and ev["phase"] == "completed"
assert ev["gen_ai.operation.name"] == "invoke_agent" and ev["traceId"]
assert "prompt" not in ev and "NUNCA" not in json.dumps(ev)
assert ev["permission"] == "allow" and ev["compact"] == "12k"
print("PASS evento tipado AG-UI/OTel sem prompt, legado event/state mantido")

for bad in ({**ev, "prompt": "x"}, {**ev, "token": "x"},
            {**ev, "type": "INVENTADO"}, {**ev, "campoNovo": 1}):
    assert validate_event(bad), bad
try:
    make_event(T, "evento-livre-sem-tipo", "ts"); assert False
except ValueError:
    pass
print("PASS validação falha fechada: prompt/token/tipo/campo fora do schema")

legacy = {"ts": "t", "taskId": "old1", "contextId": "c9",
          "skill": "missao-codigo", "event": "failed", "state": "failed",
          "errorKind": "quota", "promptChars": 10, "durationSec": 3}
n = normalize(legacy)
assert n["type"] == "RUN_ERROR" and n["phase"] == "failed" and n["traceId"]
assert normalize({"lixo": 1}) is None and normalize("str") is None
print("PASS log antigo normaliza sem inventar; lixo descartado")

recs = [legacy,
        {"ts": "t", "taskId": "t2", "event": "submitted", "state": "submitted"},
        {"ts": "t", "taskId": "t2", "event": "input-required",
         "state": "input-required", "skill": "missao-codigo"},
        {"ts": "t", "taskId": "t3", "event": "recovered-orphan",
         "state": "failed", "errorKind": "restart", "durationSec": 9},
        {"ts": "t", "taskId": "t4", "event": "completed",
         "state": "completed", "durationSec": 21}]
s = summarize(recs)
assert s["tasks"] == 4 and s["events"] == 5, s
assert s["awaitingHuman"] == ["t2"] and s["recoveredOrphans"] == 1
assert s["quotaFailures"] == 1 and s["medianDurationSec"] == 9, s
print("PASS inbox: último por tarefa, aguardando humano, órfã, quota, mediana")

src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "a2a_server.py"), encoding="utf-8").read()
assert "make_event" in src, "a2a_server ainda não emite evento tipado"
print("PASS integração: _audit do a2a_server usa make_event")
print("TOTAL PASS 5")
