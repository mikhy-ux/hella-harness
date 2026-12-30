#!/usr/bin/env python3
"""Proxy CONNECT com allowlist de dominios p/ o trabalhador no sandbox.

Fecha o resto do item #2 da fila novidades-harness: com o bwrap ligado o
trabalhador tinha rede COMPARTILHADA (o modelo precisa) sem fronteira
nenhuma. Agora da pra isolar a rede (--unshare-net) e deixar sair so por
este proxy: ele escuta num socket unix no host (bindado pra dentro do
sandbox), aceita so CONNECT host:443 de dominio na allowlist, resolve e
conecta no IP conferido (anti DNS-rebinding/SSRF: IP privado/loopback/
link-local/reservado recusado) e faz relay opaco (TLS ponta a ponta, nao
ve conteudo nem caminho). Dentro do sandbox, `executar` sobe um
encaminhador TCP 127.0.0.1 -> socket unix e exporta HTTPS_PROXY pro
comando filho, que e o que cliente HTTP entende.

Fail-closed: allowlist vazia = nada sai; dominio fora da lista, porta
fora da lista, IP literal e metodo != CONNECT = 403 sem conectar.
Sem log de conteudo/header: so contadores (aceitas/recusadas por motivo).
"""
import ipaddress, os, select, socket, sys, threading

MAX_HEADER = 16 * 1024
MAX_CONEXOES = 16
TIMEOUT_CONECTAR = 10
TIMEOUT_OCIOSO = 300  # streaming de modelo pode pausar; nao e infinito


def _normalizar_dominio(d):
    d = (d or "").strip().lower().rstrip(".")
    return d


def dominio_permitido(host, allowlist):
    """allowlist: 'api.exemplo.com' exato; '.exemplo.com' sufixo (subdominio
    qualquer, mas nao o dominio pelado). IP literal nunca passa."""
    host = _normalizar_dominio(host)
    if not host or "_" in host or " " in host:
        return False
    try:
        ipaddress.ip_address(host)
        return False  # IP literal: API de modelo e dominio, nao IP
    except ValueError:
        pass
    for entrada in allowlist:
        e = _normalizar_dominio(entrada)
        if not e:
            continue
        if e.startswith("."):
            if host.endswith(e) and host != e[1:]:
                return True
        elif host == e:
            return True
    return False


_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def _ip_publico(ip):
    a = ipaddress.ip_address(ip)
    # Rodada 71: so negar is_private deixava passar CGNAT 100.64/10
    # (is_private=False, is_global=False) -- faixa do Tailscale, ou
    # seja DNS rebinding alcancava a rede privada dele. Exigir
    # is_global fecha CGNAT e qualquer faixa especial nao-global.
    # NAT64 64:ff9b::/96 embute IPv4 e conta como global mesmo com
    # alvo privado embutido: conferir o IPv4 de dentro.
    if isinstance(a, ipaddress.IPv6Address):
        if a.ipv4_mapped is not None:
            a = a.ipv4_mapped
        elif a in _NAT64:
            a = ipaddress.IPv4Address(int(a) & 0xFFFFFFFF)
    return bool(a.is_global and not a.is_private and not a.is_loopback
                and not a.is_link_local and not a.is_multicast
                and not a.is_reserved and not a.is_unspecified)


def _relay(a, b):
    """Relay bidirecional ate fechar ou ficar ocioso demais."""
    for s in (a, b):
        s.setblocking(False)
    abertos = [a, b]
    while abertos:
        try:
            prontos, _, _ = select.select(abertos, [], [], TIMEOUT_OCIOSO)
        except (OSError, ValueError):
            return
        if not prontos:
            return  # ocioso alem do teto: fecha
        for s in prontos:
            outro = b if s is a else a
            try:
                dados = s.recv(65536)
            except OSError:
                dados = b""
            if not dados:
                try:
                    outro.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
                abertos.remove(s)
                continue
            try:
                # Rodada 71: sendall bloqueante sem timeout travava o
                # relay pra sempre se o outro lado parasse de ler (o
                # TIMEOUT_OCIOSO do select nunca voltava a rodar) e
                # segurava o slot do semaforo; 16 assim = proxy morto.
                outro.settimeout(TIMEOUT_OCIOSO)
                outro.sendall(dados)
                outro.setblocking(False)
            except OSError:
                return


class ProxyAllowlist:
    """Servidor CONNECT em socket unix. Uso: p=ProxyAllowlist([...], path);
    p.iniciar(); ...; p.parar(). permitir_privado existe SO p/ teste local
    (upstream em 127.0.0.1); producao nunca liga."""

    def __init__(self, allowlist, socket_path, portas=(443,),
                 permitir_privado=False):
        self.allowlist = [d for d in (allowlist or []) if d and d.strip()]
        self.socket_path = socket_path
        self.portas = tuple(portas)
        self.permitir_privado = permitir_privado
        self.contadores = {"aceitas": 0, "recusadas": 0}
        self._semaforo = threading.BoundedSemaphore(MAX_CONEXOES)
        self._srv = None
        self._thread = None
        self._parar = threading.Event()

    def iniciar(self):
        if os.path.exists(self.socket_path):
            os.unlink(self.socket_path)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(self.socket_path)
        os.chmod(self.socket_path, 0o600)
        srv.listen(32)
        srv.settimeout(0.5)
        self._srv = srv
        self._thread = threading.Thread(target=self._aceitar, daemon=True)
        self._thread.start()
        return self

    def parar(self):
        self._parar.set()
        if self._srv is not None:
            try:
                self._srv.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2)
        try:
            os.unlink(self.socket_path)
        except OSError:
            pass

    def _aceitar(self):
        while not self._parar.is_set():
            try:
                conn, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            if not self._semaforo.acquire(blocking=False):
                self._recusar(conn, "503 lotado")
                continue
            threading.Thread(target=self._atender, args=(conn,),
                             daemon=True).start()

    def _recusar(self, conn, status):
        self.contadores["recusadas"] += 1
        try:
            conn.sendall(f"HTTP/1.1 {status}\r\nContent-Length: 0\r\n\r\n"
                         .encode())
        except OSError:
            pass
        try:
            conn.close()
        except OSError:
            pass

    def _atender(self, conn):
        try:
            self._atender_interno(conn)
        finally:
            self._semaforo.release()
            try:
                conn.close()
            except OSError:
                pass

    def _atender_interno(self, conn):
        conn.settimeout(TIMEOUT_CONECTAR)
        buf = b""
        try:
            while b"\r\n\r\n" not in buf and len(buf) <= MAX_HEADER:
                parte = conn.recv(4096)
                if not parte:
                    return
                buf += parte
        except OSError:
            return
        if len(buf) > MAX_HEADER:
            return self._recusar(conn, "431 header grande")
        linha = buf.split(b"\r\n", 1)[0].decode("latin-1", "replace")
        partes = linha.split()
        if len(partes) != 3 or partes[0].upper() != "CONNECT":
            return self._recusar(conn, "403 so CONNECT")
        destino = partes[1]
        if destino.count(":") != 1:
            return self._recusar(conn, "403 destino invalido")
        host, _, porta_s = destino.rpartition(":")
        try:
            porta = int(porta_s)
        except ValueError:
            return self._recusar(conn, "403 porta invalida")
        if porta not in self.portas:
            return self._recusar(conn, "403 porta fora da allowlist")
        if not dominio_permitido(host, self.allowlist):
            return self._recusar(conn, "403 dominio fora da allowlist")
        # Resolve e conecta no IP CONFERIDO (nao re-resolve: sem janela
        # pra DNS rebinding entre conferir e conectar).
        try:
            infos = socket.getaddrinfo(host, porta, proto=socket.IPPROTO_TCP)
        except OSError:
            return self._recusar(conn, "502 DNS falhou")
        upstream = None
        for familia, tipo, proto, _nome, endereco in infos:
            ip = endereco[0]
            if not self.permitir_privado and not _ip_publico(ip):
                continue
            try:
                upstream = socket.socket(familia, tipo, proto)
                upstream.settimeout(TIMEOUT_CONECTAR)
                upstream.connect(endereco)
                break
            except OSError:
                if upstream is not None:
                    upstream.close()
                upstream = None
        if upstream is None:
            return self._recusar(conn, "502 sem IP publico alcancavel")
        self.contadores["aceitas"] += 1
        try:
            conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            resto = buf.split(b"\r\n\r\n", 1)[1]
            if resto:
                upstream.sendall(resto)
            _relay(conn, upstream)
        except OSError:
            pass
        finally:
            try:
                upstream.close()
            except OSError:
                pass


def _encaminhador(socket_path, porta):
    """TCP 127.0.0.1:porta -> socket unix (dentro do sandbox)."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", porta))
    srv.listen(32)
    # Rodada 71: sem teto, cada conexao do trabalhador virava uma
    # thread (40 conexoes = 40 threads provado); o proxy ja capa em
    # MAX_CONEXOES, aqui o dobro so p/ nao virar o gargalo antes dele.
    semaforo = threading.BoundedSemaphore(MAX_CONEXOES * 2)

    def atender(cliente):
        try:
            alvo = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            alvo.settimeout(TIMEOUT_CONECTAR)
            alvo.connect(socket_path)
            _relay(cliente, alvo)
            alvo.close()
        except OSError:
            pass
        finally:
            semaforo.release()
            try:
                cliente.close()
            except OSError:
                pass

    def loop():
        while True:
            try:
                cliente, _ = srv.accept()
            except OSError:
                return
            if not semaforo.acquire(blocking=False):
                try:
                    cliente.close()  # excedente recusado, nao enfileirado
                except OSError:
                    pass
                continue
            threading.Thread(target=atender, args=(cliente,),
                             daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()
    return srv


def executar(argv):
    """executar <socket-unix> <porta> -- <cmd...>: sobe o encaminhador,
    exporta HTTPS_PROXY/HTTP_PROXY e executa o comando (sem shell)."""
    if len(argv) < 4 or argv[2] != "--":
        print("uso: proxy_allowlist.py executar <socket> <porta> -- <cmd...>",
              file=sys.stderr)
        return 2
    socket_path, porta, cmd = argv[0], int(argv[1]), argv[3:]
    if not os.path.exists(socket_path):
        print("proxy: socket nao existe, recusando rodar sem fronteira",
              file=sys.stderr)
        return 1
    _encaminhador(socket_path, porta)
    env = dict(os.environ)
    proxy = f"http://127.0.0.1:{porta}"
    env["HTTPS_PROXY"] = proxy
    env["HTTP_PROXY"] = proxy
    env["https_proxy"] = proxy
    env["http_proxy"] = proxy
    env["NO_PROXY"] = ""
    env["no_proxy"] = ""
    import subprocess
    return subprocess.run(cmd, env=env).returncode


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "executar":
        sys.exit(executar(sys.argv[2:]))
    print(__doc__)
