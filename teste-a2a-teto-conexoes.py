#!/usr/bin/env python3
"""Teto de conexoes/streams do A2A (rodada 34, 2026-12-26).

Antes (provado com fixture): 12/12 streams SSE aceitos, 1 thread cada,
timeout desligado -- cliente local bugado/restrito prendia threads pra
sempre num notebook de 8 GB com o farm junto. Agora: teto de conexoes
simultaneas (503 sem thread nova), teto de streams SSE (503 honesto,
GetTask segue) e duracao maxima de stream. Prova via HTTP real em
porta efemera, caps pequenos injetados no servidor de teste.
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

tmp = tempfile.mkdtemp(prefix="a2a-teto-")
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
                    max_conexoes=6, max_streams=2, stream_max_seg=1.2)
porta = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

def post(obj):
    req = urllib.request.Request(
        f"http://127.0.0.1:{porta}/a2a",
        data=json.dumps(obj).encode(),
        headers={"Authorization": f"Bearer {TOK}",
                 "Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=10).read())

def abrir_stream(task_id):
    s = socket.create_connection(("127.0.0.1", porta), timeout=5)
    body = json.dumps({"jsonrpc": "2.0", "id": 1,
                       "method": "SubscribeToTask",
                       "params": {"id": task_id}}).encode()
    s.sendall(b"POST /a2a HTTP/1.0\r\nHost: 127.0.0.1\r\n"
              b"Authorization: Bearer " + TOK.encode() + b"\r\n"
              b"Content-Type: application/json\r\nContent-Length: "
              + str(len(body)).encode() + b"\r\n\r\n" + body)
    # Le cabecalho inteiro + corpo declarado (recv unico pode vir
    # partido e o check de maxStreams falhava por flake, nao por bug).
    s.settimeout(2)
    dados = b""
    try:
        while b"\r\n\r\n" not in dados:
            parte = s.recv(4096)
            if not parte:
                break
            dados += parte
        cab, _, corpo = dados.partition(b"\r\n\r\n")
        for linha in cab.decode(errors="replace").splitlines():
            if linha.lower().startswith("content-length:"):
                falta = int(linha.split(":", 1)[1]) - len(corpo)
                while falta > 0:
                    parte = s.recv(4096)
                    if not parte:
                        break
                    corpo += parte
                    falta -= len(parte)
                dados = cab + b"\r\n\r\n" + corpo
    except OSError:
        pass
    s.settimeout(5)
    return s, dados.decode(errors="replace")

r = post({"jsonrpc": "2.0", "id": 1, "method": "SendMessage",
          "params": {"message": {"role": "user", "parts": [
              {"kind": "text", "text": "eco lento"}]},
              "metadata": {"x-hella-echo": True,
                           "x-hella-echo-delay": 10}}})
tid = r["result"]["id"]

s1, resp1 = abrir_stream(tid)
s2, resp2 = abrir_stream(tid)
check("2 streams dentro do teto: 200 text/event-stream",
      "200" in resp1.splitlines()[0] and "200" in resp2.splitlines()[0])

s3, resp3 = abrir_stream(tid)
check("3o stream acima do teto: 503 honesto, sem prender thread",
      "503" in resp3.splitlines()[0] and "maxStreams" in resp3)
s3.close()

# GetTask segue funcionando com os streams abertos.
snap = post({"jsonrpc": "2.0", "id": 2, "method": "GetTask",
             "params": {"id": tid}})
check("GetTask funciona com teto de streams atingido",
      snap["result"]["id"] == tid)

# Duracao maxima: stream fecha sozinho (~1.2s) e libera a vaga.
s1.settimeout(5)
inicio = time.monotonic()
try:
    while s1.recv(4096):
        pass
except OSError:
    pass
dur = time.monotonic() - inicio
check(f"stream fecha na duracao maxima (medido {dur:.1f}s < 4s)",
      dur < 4)
s1.close(); s2.close()
time.sleep(0.6)
s4, resp4 = abrir_stream(tid)
check("vaga liberada apos fechamento: novo stream 200",
      "200" in resp4.splitlines()[0])
s4.close()

# Teto de conexoes: segurar conexoes cruas (sem mandar request) ate
# passar do teto; a excedente recebe 503 sem thread nova.
cruas = []
for _ in range(6):
    cruas.append(socket.create_connection(("127.0.0.1", porta),
                                          timeout=5))
time.sleep(0.4)
extra = socket.create_connection(("127.0.0.1", porta), timeout=5)
extra.settimeout(5)
resp_extra = extra.recv(4096).decode(errors="replace")
check("conexao acima do teto: 503 imediato",
      "503" in resp_extra.splitlines()[0])
extra.close()
for s in cruas:
    s.close()
time.sleep(0.6)
snap = post({"jsonrpc": "2.0", "id": 3, "method": "GetTask",
             "params": {"id": tid}})
check("apos liberar, servidor responde normal (semaforo nao vaza)",
      snap["result"]["id"] == tid)

srv.shutdown()
print(f"\n{len(falhas)} falhas" if falhas else "\ntodos PASS")
sys.exit(1 if falhas else 0)
