#!/usr/bin/env python3
"""Rodada 39: cauda/inicio de arquivo sem carregar o arquivo inteiro."""
import os
import sys
import tempfile
import tracemalloc

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from leitura_limitada import (ler_arquivo_limitado, ler_cauda,
                              ler_inicio, ler_json_limitado,
                              ler_stream_limitado)  # noqa: E402

falhas = []


def check(nome, cond):
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas.append(nome)


d = tempfile.mkdtemp()

# log grande: detecta o sinal na cauda sem pico de RAM proporcional
p = os.path.join(d, "opencode-x.log")
with open(p, "wb") as fh:
    fh.write(b"x" * (32 * 1024 * 1024))
    fh.write(b" FREE USAGE LIMIT")
tracemalloc.start()
tail = ler_cauda(p)[-20000:].lower()
pico = tracemalloc.get_traced_memory()[1]
tracemalloc.stop()
check("log 32MiB: sinal da cauda detectado", "free usage limit" in tail)
check(f"log 32MiB: pico {pico // 1024}KiB < 1MiB", pico < 1024 * 1024)
check("cauda limitada a 64KiB", len(ler_cauda(p)) <= 64 * 1024)

# pequeno e vazio: inteiro, sem erro
p2 = os.path.join(d, "pequeno.log")
open(p2, "w", encoding="utf-8").write("sem token aqui")
check("arquivo pequeno inteiro", ler_cauda(p2) == "sem token aqui")
p3 = os.path.join(d, "vazio.log")
open(p3, "wb").close()
check("arquivo vazio = ''", ler_cauda(p3) == "" and ler_inicio(p3) == "")

# corte no meio de multibyte nao quebra nem esconde ASCII depois
p4 = os.path.join(d, "utf8.log")
with open(p4, "wb") as fh:
    fh.write("ç".encode() * 50000)  # 100000 bytes de 2 bytes
    fh.write(b" limit reached")
t = ler_cauda(p4)
check("multibyte na fronteira: ASCII detectado", "limit reached" in t)

# inicio: teto respeitado, comeco preservado
p5 = os.path.join(d, "config.jsonc")
with open(p5, "wb") as fh:
    fh.write(b'{"compaction": {"model": "m1"}}')
    fh.write(b"y" * (1024 * 1024))
ini = ler_inicio(p5)
check("inicio limitado a 256KiB", len(ini) <= 256 * 1024)
check("inicio preserva o comeco", '"model": "m1"' in ini)

# regressao: nenhum dos dois chamadores volta ao read() inteiro
aqui = os.path.dirname(os.path.abspath(__file__))
for nome in ("a2a_server.py", "hella.py"):
    fonte = open(os.path.join(aqui, nome), encoding="utf-8").read()
    check(f"{nome} sem read()[-20000:]", "read()[-20000" not in fonte)
check("a2a_server.py usa ler_cauda",
      "ler_cauda(" in open(os.path.join(aqui, "a2a_server.py"),
                           encoding="utf-8").read())
# 2026-12-28: hella.py NAO le mais o log p/ re-derivar quota (sem TTL
# era o deadlock); quem le cauda com TTL e o servidor.
_fonte_hella = open(os.path.join(aqui, "hella.py"), encoding="utf-8").read()
check("hella.py nao re-deriva quota do log",
      "ler_cauda(" not in _fonte_hella
      and "free usage limit" not in _fonte_hella)

# rodada 40: arquivo inteiro com teto (imagem colada/anexada)
TETO = 5 * 1024 * 1024
p6 = os.path.join(d, "img-ok.png")
open(p6, "wb").write(b"\x89PNG" + b"x" * 1000)
check("imagem sob o teto: bytes inteiros",
      ler_arquivo_limitado(p6, TETO) == b"\x89PNG" + b"x" * 1000)
p7 = os.path.join(d, "img-exata.png")
with open(p7, "wb") as fh:
    fh.truncate(TETO)
check("imagem exatamente no teto: aceita",
      len(ler_arquivo_limitado(p7, TETO)) == TETO)
p8 = os.path.join(d, "img-grande.png")
with open(p8, "wb") as fh:
    fh.truncate(64 * 1024 * 1024)  # sparse: 64MiB sem ocupar disco
tracemalloc.start()
r = ler_arquivo_limitado(p8, TETO)
pico = tracemalloc.get_traced_memory()[1]
tracemalloc.stop()
check("imagem 64MiB: recusada (None)", r is None)
check(f"imagem 64MiB: pico {pico // 1024}KiB < 1MiB (nao leu o arquivo)",
      pico < 1024 * 1024)
fonte_h = open(os.path.join(aqui, "hella.py"), encoding="utf-8").read()
check("hella.py sem fh.read() de imagem", "raw = fh.read()" not in fonte_h)
check("hella.py usa ler_arquivo_limitado nos 2 caminhos",
      fonte_h.count("ler_arquivo_limitado(path, IMAGE_MAX_BYTES)") == 2)

# rodada 41: JSON local com teto (ui-state/comando)
pj = os.path.join(d, "comando.json")
open(pj, "w", encoding="utf-8").write('{"send": "oi", "image": "abc"}')
check("json sob o teto: parseado",
      ler_json_limitado(pj, 1024) == {"send": "oi", "image": "abc"})
pg = os.path.join(d, "comando-gigante.json")
with open(pg, "wb") as fh:
    fh.truncate(64 * 1024 * 1024)  # sparse corrompido
tracemalloc.start()
try:
    ler_json_limitado(pg, 16 * 1024 * 1024)
    recusou = False
except ValueError:
    recusou = True
pico = tracemalloc.get_traced_memory()[1]
tracemalloc.stop()
check("json 64MiB acima do teto: ValueError", recusou)
check(f"json 64MiB: pico {pico // 1024}KiB < 1MiB (nao leu o arquivo)",
      pico < 1024 * 1024)
try:
    ler_json_limitado(os.path.join(d, "nao-existe.json"), 1024)
    ausente = False
except FileNotFoundError:
    ausente = True
check("json ausente: FileNotFoundError (ui-state ignora)", ausente)
check("hella.py sem json.load de arquivo local",
      "json.load(fh)" not in fonte_h)
check("hella.py descarta comando invalido (sem loop de 1,5s)",
      "comando local invalido (descartado)" in fonte_h
      and "COMMAND_MAX_BYTES" in fonte_h
      and "UI_STATE_MAX_BYTES" in fonte_h)

# rodada 42: resposta HTTP do painel com teto durante a leitura
import io  # noqa: E402

check("stream sob o teto: bytes inteiros",
      ler_stream_limitado(io.BytesIO(b'{"status":"ok"}'), 1024)
      == b'{"status":"ok"}')
check("stream exatamente no teto: aceito",
      len(ler_stream_limitado(io.BytesIO(b"x" * 1024), 1024)) == 1024)


class StreamInfinito:
    """Gera sem parar; conta quanto foi realmente lido."""

    def __init__(self):
        self.lidos = 0

    def read(self, n=-1):
        self.lidos += n
        return b"y" * n


inf = StreamInfinito()
tracemalloc.start()
try:
    ler_stream_limitado(inf, 256 * 1024)
    recusou = False
except ValueError:
    recusou = True
pico = tracemalloc.get_traced_memory()[1]
tracemalloc.stop()
check("stream infinito acima do teto: ValueError", recusou)
check(f"stream infinito: leu so {inf.lidos // 1024}KiB (parou no teto)",
      inf.lidos <= 256 * 1024 + 1)
check(f"stream infinito: pico {pico // 1024}KiB < 1MiB",
      pico < 1024 * 1024)


class StreamCurto:
    """read() devolve menos que o pedido (stream de rede real)."""

    def __init__(self, dados):
        self.dados = dados

    def read(self, n=-1):
        pedaco, self.dados = self.dados[:3], self.dados[3:]
        return pedaco


check("stream com leitura curta: remontado inteiro",
      ler_stream_limitado(StreamCurto(b"0123456789"), 1024)
      == b"0123456789")
check("hella.py sem resp.read() sem teto", "resp.read()" not in fonte_h)
check("hella.py usa ler_stream_limitado nos 2 caminhos HTTP",
      fonte_h.count("ler_stream_limitado(") == 2
      and "A2A_HEALTH_MAX_BYTES" in fonte_h
      and "A2A_LIST_MAX_BYTES" in fonte_h)


# rodada 44: FIFO/device nao trava nem le sem fim; configs com teto
import subprocess
fifo = os.path.join(d, "fifo44")
os.mkfifo(fifo)
try:
    r = subprocess.run([sys.executable, "-c",
                        "import sys; sys.path.insert(0, %r);"
                        "from leitura_limitada import ler_arquivo_limitado;"
                        "print(ler_arquivo_limitado(%r, 1024))" % (
                            os.path.dirname(os.path.abspath(__file__)), fifo)],
                       timeout=5, capture_output=True, text=True)
    check("FIFO: recusado sem travar", r.stdout.strip() == "None")
except subprocess.TimeoutExpired:
    check("FIFO: recusado sem travar", False)
check("symlink p/ /dev/zero: recusado",
      ler_arquivo_limitado("/dev/zero", 1024) is None)

import a2a_server as a2a  # noqa: E402
import arquivo_contexto as actx  # noqa: E402
import rollback_missao as rb  # noqa: E402
gigante = os.path.join(d, "chamadores-gigante.json")
with open(gigante, "wb") as fh:
    fh.write(b'{"chamadores":[],"pad":"' + b"x" * (64 * 1024 * 1024) + b'"}')
os.chmod(gigante, 0o600)
tracemalloc.start()
res = a2a.carregar_chamadores(gigante)
pico = tracemalloc.get_traced_memory()[1]
tracemalloc.stop()
check("chamadores 64MiB: recusado fail-closed", res == [])
check(f"chamadores 64MiB: pico {pico // 1024}KiB < 1MiB", pico < 1024 * 1024)
ctx_g = os.path.join(d, "ctx-gigante.json")
with open(ctx_g, "wb") as fh:
    fh.write(b'{"pastas_permitidas":[],"pad":"' + b"x" * (8 * 1024 * 1024) + b'"}')
check("config @arquivo gigante: fail-closed",
      actx.carregar_config(ctx_g)["config_ok"] is False)
state = os.path.join(d, "state44")
snap = os.path.join(state, "rollback", "t1")
os.makedirs(snap)
with open(os.path.join(snap, "manifesto.json"), "wb") as fh:
    fh.write(b'{"taskId":"t1","ts":1,"pad":"' + b"x" * (8 * 1024 * 1024) + b'"}')
check("manifesto gigante: poda ignora sem apagar",
      rb.podar_snapshots(state)["ignorados"] == ["t1"]
      and os.path.isdir(snap))
try:
    rb._carregar(state, "t1")
    check("manifesto gigante: _carregar recusa", False)
except ValueError:
    check("manifesto gigante: _carregar recusa", True)
fonte_a2a = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "a2a_server.py"), encoding="utf-8").read()
check("a2a token/chamadores com teto na fonte",
      "fh.read(TOKEN_MAX_BYTES + 1)" in fonte_a2a
      and "ler_json_limitado(path, CHAMADORES_MAX_BYTES)" in fonte_a2a)
check("hella.py token com teto na fonte",
      "A2A_TOKEN_MAX_BYTES" in fonte_h
      and "open(A2A_TOKEN_PATH" not in fonte_h)

print(f"\n{len(falhas)} falhas" if falhas else "\nTODOS PASS")
sys.exit(1 if falhas else 0)
