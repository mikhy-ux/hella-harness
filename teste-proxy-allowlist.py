#!/usr/bin/env python3
"""Prova do proxy CONNECT allowlist: so dominio da lista sai, resto 403
sem conectar; IP privado recusado (SSRF/rebinding); dentro do bwrap com
rede isolada a unica saida e o socket do proxy."""
import os, socket, subprocess, sys, tempfile, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import proxy_allowlist as pa
import sandbox_bwrap as sb

falhas = []
def ok(cond, nome):
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas.append(nome)

# --- regra de dominio (pura) ---
ok(pa.dominio_permitido("api.exemplo.com", ["api.exemplo.com"]),
   "dominio exato passa")
ok(not pa.dominio_permitido("outro.exemplo.com", ["api.exemplo.com"]),
   "irmao fora da lista nao passa")
ok(pa.dominio_permitido("api.exemplo.com", [".exemplo.com"]),
   "sufixo .exemplo.com passa subdominio")
ok(not pa.dominio_permitido("exemplo.com", [".exemplo.com"]),
   "sufixo nao passa o dominio pelado")
ok(not pa.dominio_permitido("api.exemplo.com.evil.com", [".exemplo.com"]),
   "sufixo no meio nao engana")
ok(not pa.dominio_permitido("127.0.0.1", ["127.0.0.1"]),
   "IP literal nunca passa, nem listado")
ok(not pa.dominio_permitido("qualquer.com", []),
   "allowlist vazia = nada sai (fail-closed)")

# --- IP publico de verdade (rodada 71) ---
ok(pa._ip_publico("8.8.8.8") and pa._ip_publico("2001:4860:4860::8888"),
   "IP global v4/v6 passa")
ok(not pa._ip_publico("100.64.0.1") and not pa._ip_publico("100.127.0.1"),
   "CGNAT 100.64/10 (faixa Tailscale) nao e publico")
ok(not pa._ip_publico("10.0.0.1") and not pa._ip_publico("127.0.0.1")
   and not pa._ip_publico("::1") and not pa._ip_publico("169.254.0.1"),
   "privado/loopback/link-local nao passa")
ok(not pa._ip_publico("::ffff:127.0.0.1")
   and not pa._ip_publico("64:ff9b::127.0.0.1")
   and not pa._ip_publico("64:ff9b::a00:1"),
   "mapped/NAT64 com privado embutido nao passa")
ok(pa._ip_publico("64:ff9b::8.8.8.8"),
   "NAT64 com global embutido passa")

# --- relay nao trava em sendall sem leitor (rodada 71) ---
import time as _time
_ocioso = pa.TIMEOUT_OCIOSO
pa.TIMEOUT_OCIOSO = 1
try:
    _a1, _a2 = socket.socketpair()
    _b1, _b2 = socket.socketpair()
    for _s in (_a1, _a2, _b1, _b2):
        _s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
        _s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    _t = threading.Thread(target=pa._relay, args=(_a1, _b1), daemon=True)
    _t.start()
    _a2.setblocking(False)
    _fim = _time.time() + 2
    while _time.time() < _fim:  # enche o buffer p/ _b2, que ninguem le
        try:
            _a2.send(b"x" * 65536)
        except BlockingIOError:
            _time.sleep(0.05)
    _t.join(timeout=5)
    ok(not _t.is_alive(),
       "relay com leitor parado morre no timeout, nao trava p/ sempre")
    for _s in (_a1, _a2, _b1, _b2):
        _s.close()
finally:
    pa.TIMEOUT_OCIOSO = _ocioso

# --- encaminhador com teto de conexoes/threads (rodada 71) ---
with tempfile.TemporaryDirectory() as _td:
    _path = os.path.join(_td, "u.sock")
    _srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    _srv.bind(_path)
    _srv.listen(64)
    _held = []
    def _acc():
        while True:
            try:
                _c, _ = _srv.accept()
                _held.append(_c)
            except OSError:
                return
    threading.Thread(target=_acc, daemon=True).start()
    _tmp = socket.socket()
    _tmp.bind(("127.0.0.1", 0))
    _porta = _tmp.getsockname()[1]
    _tmp.close()
    _enc = pa._encaminhador(_path, _porta)
    _conns = []
    for _ in range(pa.MAX_CONEXOES * 2 + 8):
        _s = socket.socket()
        _s.connect(("127.0.0.1", _porta))
        _conns.append(_s)
    _time.sleep(1)
    ok(len(_held) <= pa.MAX_CONEXOES * 2,
       f"encaminhador capa conexoes ({len(_held)} aceitas no unix)")
    for _s in _conns:
        _s.close()
    _enc.close()
    _srv.close()

# --- upstream local de mentira (HTTP simples) ---
upstream = socket.socket()
upstream.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
upstream.bind(("127.0.0.1", 0))
upstream.listen(8)
porta_up = upstream.getsockname()[1]
recebidos = []
def servir_upstream():
    while True:
        try:
            c, _ = upstream.accept()
        except OSError:
            return
        dados = c.recv(4096)
        recebidos.append(dados)
        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
        c.close()
threading.Thread(target=servir_upstream, daemon=True).start()

def via_proxy(sock_path, pedido):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(10)
    s.connect(sock_path)
    s.sendall(pedido)
    resp = b""
    try:
        while True:
            parte = s.recv(4096)
            if not parte:
                break
            resp += parte
            if b"\r\n\r\nok" in resp or resp.count(b"\r\n\r\n") >= 1 \
                    and b"403" in resp[:20]:
                break
    except socket.timeout:
        pass
    s.close()
    return resp

with tempfile.TemporaryDirectory() as td:
    # permitir_privado=True SO aqui: upstream de teste mora em 127.0.0.1.
    sock = os.path.join(td, "proxy.sock")
    proxy = pa.ProxyAllowlist(["localhost"], sock, portas=(porta_up,),
                              permitir_privado=True).iniciar()
    try:
        r = via_proxy(sock, f"CONNECT localhost:{porta_up} HTTP/1.1\r\n"
                            f"Host: localhost:{porta_up}\r\n\r\n"
                            f"GET / HTTP/1.0\r\n\r\n".encode())
        ok(b"200 Connection Established" in r and r.endswith(b"ok"),
           "CONNECT dominio permitido relay ate o upstream")
        r = via_proxy(sock, f"CONNECT evil.com:{porta_up} HTTP/1.1\r\n\r\n"
                            .encode())
        ok(b"403" in r[:20], "dominio fora da lista = 403")
        r = via_proxy(sock, b"CONNECT localhost:22 HTTP/1.1\r\n\r\n")
        ok(b"403" in r[:20], "porta fora da lista = 403")
        r = via_proxy(sock, f"GET http://localhost:{porta_up}/ HTTP/1.1"
                            f"\r\n\r\n".encode())
        ok(b"403" in r[:20], "metodo != CONNECT = 403")
        ok(proxy.contadores["aceitas"] == 1
           and proxy.contadores["recusadas"] == 3,
           f"contadores honestos {proxy.contadores}")
    finally:
        proxy.parar()

    # Sem permitir_privado: localhost resolve p/ 127.0.0.1 = recusado
    # (e o que barra SSRF/DNS-rebinding pra dentro da maquina).
    sock2 = os.path.join(td, "proxy2.sock")
    proxy2 = pa.ProxyAllowlist(["localhost"], sock2,
                               portas=(porta_up,)).iniciar()
    try:
        r = via_proxy(sock2, f"CONNECT localhost:{porta_up} HTTP/1.1\r\n\r\n"
                             .encode())
        ok(b"502" in r[:20] and proxy2.contadores["aceitas"] == 0,
           "IP privado/loopback recusado sem flag de teste")
    finally:
        proxy2.parar()

    # --- dentro do bwrap: rede isolada, unica saida = socket do proxy ---
    disponivel, _proc = sb.disponivel()
    ok(disponivel, "bwrap disponivel p/ prova de rede isolada")
    if disponivel:
        sock3 = os.path.join(td, "proxy3.sock")
        proxy3 = pa.ProxyAllowlist(["localhost"], sock3,
                                   portas=(porta_up,),
                                   permitir_privado=True).iniciar()
        proxy_py = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "proxy_allowlist.py")
        filho = (
            "import os,socket,urllib.request;"
            "print('proxy-env', os.environ.get('HTTPS_PROXY'));"
            # direto (sem proxy) tem que falhar: rede isolada
            "s=socket.socket(); s.settimeout(3);"
            f"r=s.connect_ex(('127.0.0.1',{porta_up}));"
            "print('direto', r);"
            # via proxy (CONNECT p/ localhost) tem que passar
            "import http.client;"
            "c=http.client.HTTPConnection('127.0.0.1',18080,timeout=10);"
            f"c.set_tunnel('localhost',{porta_up});"
            "c.request('GET','/'); resp=c.getresponse();"
            "print('via-proxy', resp.status, resp.read().decode())"
        )
        try:
            argv = sb.montar_comando(
                [sys.executable, proxy_py, "executar", sock3, "18080", "--",
                 sys.executable, "-c", filho],
                rede=False, env={"PATH": "/usr/bin:/bin"},
                arquivos_ro=[proxy_py], sockets=[sock3],
                nota_rede="rede isolada, saida so via proxy allowlist")
            r = subprocess.run(argv, capture_output=True, text=True,
                               timeout=60)
            ok(r.returncode == 0 and "proxy-env http://127.0.0.1:18080"
               in r.stdout, f"executar exporta HTTPS_PROXY ({r.stdout!r} "
               f"{r.stderr[-200:]!r})")
            ok("direto 0" not in r.stdout,
               "conexao direta de dentro do sandbox falha (rede isolada)")
            ok("via-proxy 200 ok" in r.stdout,
               "saida via proxy allowlist funciona de dentro do sandbox")
        finally:
            proxy3.parar()

upstream.close()
print("teste-proxy-allowlist:", "FAIL " + ", ".join(falhas) if falhas
      else "todos PASS")
sys.exit(1 if falhas else 0)
