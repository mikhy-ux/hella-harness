#!/usr/bin/env python3
"""ETag/GET condicional no agent-card (rodada 30, 2026-12-26,
novidades-harness #7, parte ETag).

Antes: card sempre 200 com corpo inteiro e Cache-Control: no-store;
cliente (2o agente/painel) nao tinha como revalidar barato.
Agora: ETag forte = sha256 do corpo exato enviado; If-None-Match
(igual, fraco W/, lista ou *) -> 304 sem corpo; Cache-Control:
private, no-cache (pode guardar, tem que revalidar; nunca cache
compartilhado, porque o card varia por chamador — rodada 26) +
Vary: Authorization. Armadilha provada: ETag do card restrito NAO
casa com o card publico/principal (variantes diferentes, corpos
diferentes) — 304 nunca entrega a variante errada via cache.
A2A-Version/MCP stateless seguem fora (gatilho: 2o agente real).
Prova via HTTP real em porta efemera.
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

tmp = tempfile.mkdtemp(prefix="a2a-etag-")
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

def card(token=None, if_none_match=None):
    headers = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if if_none_match is not None:
        headers["If-None-Match"] = if_none_match
    req = urllib.request.Request(
        f"http://127.0.0.1:{porta}/.well-known/agent-card.json",
        headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()

st, h, corpo = card()
etag_pub = h.get("ETag") or h.get("Etag")
check("publico: 200 com ETag forte sha256 do corpo exato",
      st == 200 and etag_pub == '"' + hashlib.sha256(corpo).hexdigest() + '"')
check("publico: Cache-Control private,no-cache + Vary Authorization",
      "private" in (h.get("Cache-Control") or "")
      and "no-cache" in (h.get("Cache-Control") or "")
      and "Authorization" in (h.get("Vary") or ""))

st, h, corpo304 = card(if_none_match=etag_pub or '"nada"')
check("If-None-Match igual -> 304 sem corpo, ETag repetido",
      st == 304 and corpo304 == b""
      and (h.get("ETag") or h.get("Etag")) == etag_pub)
st, h, _ = card(if_none_match="W/" + (etag_pub or '"nada"'))
check("If-None-Match fraco W/ casa (comparacao fraca RFC)", st == 304)
st, h, _ = card(if_none_match='"outro", ' + (etag_pub or '"nada"'))
check("If-None-Match lista com o ETag casa", st == 304)
st, h, corpo2 = card(if_none_match='"etag-velho"')
check("If-None-Match velho -> 200 com corpo inteiro",
      st == 200 and len(corpo2) > 100)

st, h, corpo_r = card(TOK_R)
etag_r = h.get("ETag") or h.get("Etag")
check("restrito: ETag diferente do publico (variante por chamador)",
      st == 200 and etag_r and etag_r != etag_pub
      and b"missao-codigo" not in corpo_r)
st, h, corpo_x = card(if_none_match=etag_r or '"nada"')
check("ETag do restrito NAO da 304 no publico (sem variante errada)",
      st == 200 and b"missao-codigo" in corpo_x)
st, h, _ = card(TOK_R, if_none_match=etag_r or '"nada"')
check("restrito revalidando o proprio ETag -> 304", st == 304)
st, h, _ = card("token-errado", if_none_match=etag_pub or '"nada"')
check("token invalido + If-None-Match = 401, nunca 304", st == 401)

# /health e demais rotas seguem no-store, sem ETag
req = urllib.request.Request(f"http://127.0.0.1:{porta}/health",
                             headers={"Authorization": f"Bearer {TOK_P}"})
with urllib.request.urlopen(req, timeout=10) as r:
    check("/health segue no-store sem ETag",
          r.status == 200 and "no-store" in (r.headers.get("Cache-Control") or "")
          and not r.headers.get("ETag"))

srv.shutdown()
print(f"\n{len(falhas)} falha(s)")
sys.exit(1 if falhas else 0)
