#!/usr/bin/env python3
"""Allowlist de skills por chamador do A2A (rodada 22, 2026-12-25, Q2.3).

Antes: um bearer unico = todas as skills + ler/cancelar qualquer tarefa.
Agora: principal intacto; chamador restrito opcional (hash sha256 em
arquivo 600) so usa as skills da lista e so ve as proprias tarefas
(get/list/cancel/stream/retomada). Config invalida/aberta = restritos
negados. Prova via HTTP real em porta efemera, echo (sem OpenCode).
"""
import hashlib
import json
import os
import sys
import tempfile
import threading
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a2a_server as a2a

tmp = tempfile.mkdtemp(prefix="a2a-allowlist-")
a2a.STATE_DIR = tmp
a2a.TASKS_PATH = os.path.join(tmp, "tasks.jsonl")
a2a.AUDIT_PATH = os.path.join(tmp, "audit.jsonl")
a2a.LOG_PATH = os.path.join(tmp, "a2a.log")
a2a.DATA_DIR = tmp

falhas = []
def check(nome, cond):
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas.append(nome)

TOK_P = "token-principal-teste"
TOK_R = "token-restrito-teste"
cfg = os.path.join(tmp, "chamadores.json")
def grava(obj, modo=0o600):
    with open(cfg, "w", encoding="utf-8") as fh:
        json.dump(obj, fh)
    os.chmod(cfg, modo)

grava({"chamadores": [{"nome": "critico",
                       "token_sha256": hashlib.sha256(TOK_R.encode()).hexdigest(),
                       "skills": ["auditoria-codigo"]}]})
chamadores = a2a.carregar_chamadores(cfg)
check("config 600 valida carrega 1 restrito", len(chamadores) == 1)
check("autenticar principal = todas", a2a.autenticar(
    TOK_P.encode(), TOK_P.encode(), chamadores)["skills"] is None)
check("autenticar restrito = so auditoria", a2a.autenticar(
    TOK_R.encode(), TOK_P.encode(), chamadores)["skills"] == ("auditoria-codigo",))
check("token errado = None", a2a.autenticar(
    b"errado", TOK_P.encode(), chamadores) is None)
grava({"chamadores": [{"nome": "x", "token_sha256": "0" * 64,
                       "skills": ["auditoria-codigo"]}]}, modo=0o644)
check("config permissao aberta recusada", a2a.carregar_chamadores(cfg) == [])
grava({"chamadores": [{"nome": "x", "token_sha256": "0" * 64,
                       "skills": ["skill-inventada"]}]})
check("skill desconhecida na config recusada", a2a.carregar_chamadores(cfg) == [])
check("config ausente = so principal",
      a2a.carregar_chamadores(os.path.join(tmp, "nada.json")) == [])

mgr = a2a.TaskManager()
srv = a2a.A2AServer(("127.0.0.1", 0), a2a.A2AHandler, manager=mgr,
                    token_bytes=TOK_P.encode(), chamadores=chamadores)
porta = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

n = [0]
def rpc(token, method, params):
    n[0] += 1
    body = json.dumps({"jsonrpc": "2.0", "id": n[0], "method": method,
                       "params": params}).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{porta}/a2a", data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())

def enviar(token, texto, skill=None, ctx=None):
    meta = {"x-hella-echo": True}
    if skill:
        meta["skill"] = skill
    return rpc(token, "SendMessage", {
        "contextId": ctx or f"ctx-{n[0]}", "metadata": meta,
        "message": {"role": "user", "messageId": f"m-{token[:4]}-{n[0]}",
                    "parts": [{"kind": "text", "text": texto}]}})

r = enviar(TOK_R, "audita isso", skill="auditoria-codigo")
check("restrito usa skill permitida", "result" in r)
tid_r = r["result"]["id"]
r = enviar(TOK_R, "mexe no codigo", skill="missao-codigo")
check("restrito skill fora da lista = -32003",
      r.get("error", {}).get("code") == -32003)
r = enviar(TOK_R, "sem skill declarada")
check("restrito sem skill = -32003", r.get("error", {}).get("code") == -32003)
r = enviar(TOK_P, "missao do principal", skill="missao-codigo")
check("principal segue com todas as skills", "result" in r)
tid_p = r["result"]["id"]
r = enviar(TOK_P, "principal sem skill")
check("principal sem skill segue ok (compat)", "result" in r)

r = rpc(TOK_R, "GetTask", {"id": tid_p})
check("restrito nao le tarefa alheia (-32001)",
      r.get("error", {}).get("code") == -32001)
r = rpc(TOK_R, "GetTask", {"id": tid_r})
check("restrito le a propria tarefa", r.get("result", {}).get("id") == tid_r)
r = rpc(TOK_R, "ListTasks", {"limit": 50})
ids = [t["id"] for t in r["result"]["tasks"]]
check("list do restrito so tem as dele", tid_r in ids and tid_p not in ids)
r = rpc(TOK_R, "CancelTask", {"id": tid_p})
check("restrito nao cancela tarefa alheia",
      r.get("error", {}).get("code") == -32001)
r = rpc(TOK_R, "SubscribeToTask", {"id": tid_p})
check("restrito nao assina stream alheio",
      r.get("error", {}).get("code") == -32001)
r = rpc("token-errado", "ListTasks", {}) if False else None
try:
    rpc("token-errado", "ListTasks", {})
    check("token errado = 401", False)
except urllib.error.HTTPError as e:
    check("token errado = 401", e.code == 401)

# retomada: restrito nao aprova input-required do principal
snap, _ = mgr.submit("apagar arquivo velho", {"messageId": "ask-1"},
                     "ctx-ask", echo=True)
check("ask do principal vira input-required",
      snap["status"]["state"] == "input-required")
restrito = {"nome": "critico", "skills": ("auditoria-codigo",)}
snap2, _ = mgr.submit("APROVADO", {"messageId": "ask-2"}, "ctx-ask",
                      echo=True, chamador=restrito)
check("restrito nao retoma tarefa alheia",
      snap2["id"] != snap["id"]
      and mgr.get(snap["id"])["status"]["state"] == "input-required")

srv.shutdown()
print(f"\n{len(falhas)} falha(s)")
sys.exit(1 if falhas else 0)
