#!/usr/bin/env python3
"""Card do A2A por chamador (rodada 26, 2026-12-25, novidades-harness #6).

Antes: o card era igual pra todo mundo — chamador restrito (allowlist
rodada 22) via missao-codigo no card e so descobria a proibicao no
-32003 ao tentar. Padrao agentgateway: matriz esconde skill proibida
do card por chamador. Com Authorization valido, o card lista so as
skills permitidas; token invalido apresentado = 401 (nao cai pro card
publico completo); sem header segue o card publico de descoberta
(localhost, sem segredo). Prova via HTTP real em porta efemera.
"""
import hashlib
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a2a_server as a2a

tmp = tempfile.mkdtemp(prefix="a2a-card-")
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
chamadores = [{"nome": "critico",
               "token_sha256": hashlib.sha256(TOK_R.encode()).hexdigest(),
               "skills": ("auditoria-codigo",)}]
mgr = a2a.TaskManager()
srv = a2a.A2AServer(("127.0.0.1", 0), a2a.A2AHandler, manager=mgr,
                    token_bytes=TOK_P.encode(), chamadores=chamadores)
porta = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

def card(token=None):
    headers = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"http://127.0.0.1:{porta}/.well-known/agent-card.json",
        headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, {}

def ids(c):
    return [s["id"] for s in c.get("skills", [])]

st, c = card(TOK_R)
check("restrito: card 200 so com a skill permitida",
      st == 200 and ids(c) == ["auditoria-codigo"])
check("restrito: missao-codigo nao aparece em lugar nenhum do card",
      "missao-codigo" not in json.dumps(c, ensure_ascii=False))
st, c = card(TOK_P)
check("principal: card com as 3 skills",
      st == 200 and ids(c) == list(a2a.SKILLS_CONHECIDAS))
st, c = card()
check("sem header: card publico de descoberta intacto",
      st == 200 and ids(c) == list(a2a.SKILLS_CONHECIDAS))
st, c = card("token-errado")
check("token invalido apresentado = 401, sem card completo",
      st == 401 and not c.get("skills"))
# unidade: filtro nao muta o AGENT_CARD global
antes = [s["id"] for s in a2a.AGENT_CARD["skills"]]
a2a._agent_card({"nome": "critico", "skills": ("critica-projeto",)})
check("filtro nao muta AGENT_CARD global",
      [s["id"] for s in a2a.AGENT_CARD["skills"]] == antes
      and ids(a2a._agent_card(
          {"nome": "critico", "skills": ("critica-projeto",)}))
      == ["critica-projeto"])

srv.shutdown()
print(f"\n{len(falhas)} falha(s)")
sys.exit(1 if falhas else 0)
