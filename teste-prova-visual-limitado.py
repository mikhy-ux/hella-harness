#!/usr/bin/env python3
"""Rodada 63: prova_visual com teto de pixels/arquivo, FIFO nao trava.

Antes: PNG 531 KiB 13000x13000 comparava com pico 2,8 GiB; FIFO
timeout 124; >178 Mpx traceback. Fixtures: cabecalho PNG declarando
dimensao gigante (sem alocar), FIFO via subprocess com timeout,
manifesto apontando p/ FIFO, normais intactos.
"""
import json, os, struct, subprocess, sys, tempfile, zlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prova_visual as pv
from PIL import Image

tmp = tempfile.mkdtemp(prefix="prova-visual-lim-")
checks = 0
def ok(cond, rotulo):
    global checks
    assert cond, rotulo
    checks += 1
    print(f"PASS {rotulo}")

def png_cabecalho(nome, largura, altura):
    """PNG minimo: IHDR declara a dimensao, IDAT truncado de proposito.
    O teto tem que barrar pelo cabecalho, antes de decodificar."""
    def chunk(tipo, dados):
        c = struct.pack(">I", len(dados)) + tipo + dados
        return c + struct.pack(">I", zlib.crc32(tipo + dados) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", largura, altura, 8, 2, 0, 0, 0)
    caminho = os.path.join(tmp, nome)
    with open(caminho, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
                + chunk(b"IDAT", zlib.compress(b"\x00" * 64))
                + chunk(b"IEND", b""))
    return caminho

ok_png = os.path.join(tmp, "ok.png")
Image.new("RGB", (200, 120), (30, 30, 40)).save(ok_png)
bomba = png_cabecalho("bomba.png", 7000, 7000)  # 49 Mpx > teto 40 Mpx
r = pv.comparar(bomba, bomba, esperado="igual")
ok("erro" in r and "pixels" in r["erro"] and not r["aprovado"],
   f"bomba 49Mpx barrada pelo cabecalho: {r.get('erro')}")
r = pv.comparar(ok_png, ok_png, esperado="igual")
ok(r["aprovado"] and r["diff_pct"] == 0, "normal intacto: igual aprovado")

r = pv.comparar(os.path.join(tmp, "nada.png"), ok_png)
ok("erro" in r and not r["aprovado"], "ausente = erro nomeado, sem traceback")
lixo = os.path.join(tmp, "lixo.png")
open(lixo, "wb").write(b"isto nao e imagem")
r = pv.comparar(lixo, ok_png)
ok("erro" in r and not r["aprovado"], "nao-imagem = erro nomeado")

# FIFO: subprocess com timeout (se travar, o teste falha, nao pendura)
fifo = os.path.join(tmp, "fifo.png")
os.mkfifo(fifo)
cli = [sys.executable, os.path.join(os.path.dirname(
    os.path.abspath(__file__)), "prova_visual.py")]
p = subprocess.run(cli + ["comparar", fifo, ok_png],
                   capture_output=True, text=True, timeout=10)
ok(p.returncode == 1 and "regular" in p.stdout,
   f"FIFO comparar: exit 1 nomeado ({p.stdout.strip()[:80]})")
p = subprocess.run(cli + ["comparar", ok_png, ok_png, "--esperado", "igual",
                          "--diff-out", fifo],
                   capture_output=True, text=True, timeout=10)
ok(p.returncode == 1 and "diff-out" in p.stdout,
   "diff-out FIFO: exit 1 nomeado, sem travar escrita")
ok2 = os.path.join(tmp, "ok2.png")
Image.new("RGB", (200, 120), (30, 30, 40)).save(ok2)
m, erro = pv.registrar(ok_png, ok2, "t-fifo", "fixture",
                       saida=fifo, esperado="igual")
ok(m is None and "regular" in erro, "registrar saida FIFO: erro nomeado")

# manifesto apontando p/ FIFO: verificar nomeia, nao trava nem crasha
man = os.path.join(tmp, "prova-visual-fifo.json")
json.dump({"antes": {"arquivo": fifo, "sha256": "x"},
           "depois": {"arquivo": ok_png, "sha256": pv.sha256(ok_png)},
           "esperado": "igual", "resultado": "igual", "aprovado": True,
           "diff_pct": 0.0}, open(man, "w"))
v = pv.verificar(man)
ok(not v["valido"] and any("ilegivel" in x for x in v["problemas"]),
   f"verificar manifesto->FIFO: invalido nomeado {v['problemas']}")
json.dump({"antes": "texto", "depois": None}, open(man, "w"))
v = pv.verificar(man)
ok(not v["valido"] and len(v["problemas"]) == 2,
   "verificar antes/depois nao-objeto: invalido sem crash")

# arquivo gigante sparse acima do teto de bytes
gigante = os.path.join(tmp, "gigante.png")
with open(gigante, "wb") as f:
    f.truncate(pv.MAX_ARQUIVO_BYTES + 1)
r = pv.comparar(gigante, ok_png)
ok("erro" in r and "teto" in r["erro"], "arquivo >64MiB barrado pelo teto")

fonte = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "prova_visual.py")).read()
ok("MAX_PIXELS" in fonte and "Image.open(path)" not in fonte,
   "regressao de fonte: teto presente, sem Image.open direto no path")

print(f"teste-prova-visual-limitado: {checks} PASS")
