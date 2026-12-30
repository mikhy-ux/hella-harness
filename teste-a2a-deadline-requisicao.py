#!/usr/bin/env python3
"""Deadline absoluto de requisicao do A2A (rodada 35, 2026-12-26).

Antes: setup() punha settimeout(20) -- timeout POR recv. Cliente
gotejando 1 byte a cada poucos segundos (slow-loris local/bugado)
resetava o relogio a cada byte e prendia a thread indefinidamente,
furando na pratica o teto de conexoes da rodada 34 (32 threads
presas pra sempre). Agora: deadline absoluto da requisicao
(REQUEST_DEADLINE_SEG, injetavel); estourou, socket fecha. Stream
SSE aceito cancela o deadline (quem manda nele e STREAM_MAX_SEG).
Prova via HTTP/socket real em porta efemera, deadline de teste 1s.
"""
import json
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a2a_server as a2a

tmp = tempfile.mkdtemp(prefix="a2a-deadline-")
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

TOK = "tok-teste"
mgr = a2a.TaskManager()
srv = a2a.A2AServer(("127.0.0.1", 0), a2a.A2AHandler, manager=mgr,
                    token_bytes=TOK.encode(),
                    request_deadline_seg=1.0, stream_max_seg=5)
porta = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

def post(obj, timeout=10):
    req = urllib.request.Request(
        f"http://127.0.0.1:{porta}/a2a",
        data=json.dumps(obj).encode(),
        headers={"Authorization": f"Bearer {TOK}",
                 "Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())

# 1. Requisicao normal segue funcionando.
r = post({"jsonrpc": "2.0", "id": 1, "method": "SendMessage",
          "params": {"message": {"role": "user", "parts": [
              {"kind": "text", "text": "eco"}]},
              "metadata": {"x-hella-echo": True}}})
check("POST normal dentro do deadline: tarefa criada",
      bool(r.get("result", {}).get("id")))

def gotejar(cabecalho, rotulo):
    """Manda cabecalho e goteja byte a byte; servidor tem que fechar
    no deadline absoluto (~1s), nao a cada recv."""
    s = socket.create_connection(("127.0.0.1", porta), timeout=5)
    s.sendall(cabecalho)
    inicio = time.monotonic()
    fechou_em = None
    s.settimeout(0.25)
    while time.monotonic() - inicio < 4:
        try:
            s.sendall(b"x")
        except OSError:
            fechou_em = time.monotonic() - inicio
            break
        try:
            dados = s.recv(4096)
            if not dados:
                fechou_em = time.monotonic() - inicio
                break
        except socket.timeout:
            pass
        except OSError:
            fechou_em = time.monotonic() - inicio
            break
        time.sleep(0.2)
    s.close()
    check(f"{rotulo}: fechou no deadline absoluto "
          f"({fechou_em if fechou_em is None else round(fechou_em, 2)}s)",
          fechou_em is not None and 0.7 < fechou_em < 2.5)

# 2. Slow-loris no corpo: Content-Length grande, corpo gotejando.
gotejar(b"POST /a2a HTTP/1.0\r\nHost: 127.0.0.1\r\n"
        b"Authorization: Bearer " + TOK.encode() + b"\r\n"
        b"Content-Type: application/json\r\n"
        b"Content-Length: 100000\r\n\r\n{",
        "corpo gotejando")

# 3. Slow-loris nos cabecalhos: nunca termina o bloco de headers.
gotejar(b"POST /a2a HTTP/1.0\r\nHost: 127.0.0.1\r\nX-Lento: ",
        "cabecalho gotejando")

# 4. Stream SSE aceito NAO morre no deadline de requisicao: eco com
# delay 2s > deadline 1s tem que entregar o estado final.
r = post({"jsonrpc": "2.0", "id": 2, "method": "SendMessage",
          "params": {"message": {"role": "user", "parts": [
              {"kind": "text", "text": "eco lento"}]},
              "metadata": {"x-hella-echo": True,
                           "x-hella-echo-delay": 2}}})
tid = r["result"]["id"]
s = socket.create_connection(("127.0.0.1", porta), timeout=5)
body = json.dumps({"jsonrpc": "2.0", "id": 3,
                   "method": "SubscribeToTask",
                   "params": {"id": tid}}).encode()
s.sendall(b"POST /a2a HTTP/1.0\r\nHost: 127.0.0.1\r\n"
          b"Authorization: Bearer " + TOK.encode() + b"\r\n"
          b"Content-Type: application/json\r\nContent-Length: "
          + str(len(body)).encode() + b"\r\n\r\n" + body)
s.settimeout(6)
inicio = time.monotonic()
dados = b""
try:
    while b'"final": true' not in dados and time.monotonic() - inicio < 6:
        parte = s.recv(4096)
        if not parte:
            break
        dados += parte
except OSError:
    pass
dur = time.monotonic() - inicio
s.close()
check(f"stream sobrevive ao deadline e entrega final ({dur:.1f}s)",
      b'"final": true' in dados and dur > 1.0)

srv.shutdown()
print(f"TOTAL {'FAIL ' + str(falhas) if falhas else 'PASS'} "
      f"deadline-requisicao ({4 - len(falhas)}/4)")
sys.exit(1 if falhas else 0)
