#!/usr/bin/env python3
"""Prova do pipeline de screenshot/diff (prova_visual.py).

Fixtures geradas com Pillow em tmp: identico, mudanca real, ruido
abaixo da tolerancia, relogio ignorado, dimensao diferente, manifesto
adulterado. Rodar: python3 teste-prova-visual.py"""
import json, os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prova_visual as pv
from PIL import Image

tmp = tempfile.mkdtemp(prefix="prova-visual-")
def png(nome, cor=(30, 30, 40), caixa=None, tamanho=(200, 120)):
    img = Image.new("RGB", tamanho, cor)
    if caixa:
        x, y, w, h, c = caixa
        for i in range(x, x + w):
            for j in range(y, y + h):
                img.putpixel((i, j), c)
    caminho = os.path.join(tmp, nome)
    img.save(caminho)
    return caminho

antes = png("antes.png")
igual = png("igual.png")
mudou = png("mudou.png", caixa=(50, 40, 60, 30, (220, 60, 60)))
ruido = png("ruido.png", caixa=(0, 0, 200, 120, (34, 34, 44)))  # +4/canal
relogio = png("relogio.png", caixa=(170, 0, 30, 12, (255, 255, 255)))
outra_dim = png("outra.png", tamanho=(100, 120))

checks = 0
def ok(cond, rotulo):
    global checks
    assert cond, rotulo
    checks += 1
    print(f"PASS {rotulo}")

r = pv.comparar(antes, igual, esperado="igual")
ok(r["aprovado"] and r["diff_pct"] == 0, "identico: igual aprovado, diff 0")
r = pv.comparar(antes, igual, esperado="mudou")
ok(not r["aprovado"], "identico esperando mudanca: reprovado (fix invisivel)")
r = pv.comparar(antes, mudou, esperado="mudou")
ok(r["aprovado"] and r["pixels_alterados"] == 60 * 30,
   f"mudanca real: {r['pixels_alterados']}px = caixa exata, diff {r['diff_pct']}%")
r = pv.comparar(antes, ruido, esperado="igual")
ok(r["aprovado"] and r["diff_pct"] == 0,
   "ruido +4/canal abaixo da tolerancia 8 nao conta")
r = pv.comparar(antes, relogio, esperado="igual")
ok(not r["aprovado"], "relogio sem mascara conta como mudanca")
r = pv.comparar(antes, relogio, esperado="igual", ignorar=[(165, 0, 35, 14)])
ok(r["aprovado"] and r["diff_pct"] == 0, "regiao ignorada zera o relogio")
r = pv.comparar(antes, outra_dim)
ok("erro" in r and not r["aprovado"], "dimensao diferente = erro, nao resize")

saida = os.path.join(tmp, "prova-visual-t1.json")
diff_png = os.path.join(tmp, "diff.png")
m, erro = pv.registrar(antes, mudou, "t1", "fixture local", saida=saida,
                       diff_out=diff_png)
ok(erro is None and m["status"] == "fechado" and m["aprovado"]
   and os.path.exists(diff_png), "registrar aprovado grava manifesto+diff")
ok(pv.verificar(saida)["valido"], "verificar manifesto integro: valido")

m2, _ = pv.registrar(antes, igual, "t2", "fixture local",
                     saida=os.path.join(tmp, "prova-visual-t2.json"))
ok(m2["status"] == "reprovado" and not m2["aprovado"],
   "registrar reprovado tambem grava (sem cherry-pick)")

adulterado = json.load(open(saida)); adulterado["diff_pct"] = 99.0
caminho_ad = os.path.join(tmp, "prova-visual-ad.json")
json.dump(adulterado, open(caminho_ad, "w"))
v = pv.verificar(caminho_ad)
ok(not v["valido"] and any("diff_pct" in p for p in v["problemas"]),
   "manifesto adulterado: verificar pega")
png("mudou.png", caixa=(0, 0, 10, 10, (0, 255, 0)))  # troca o depois
v = pv.verificar(saida)
ok(not v["valido"] and any("sha256" in p for p in v["problemas"]),
   "arquivo trocado depois do registro: sha256 pega")

cli = [sys.executable, os.path.join(os.path.dirname(
    os.path.abspath(__file__)), "prova_visual.py")]
p = subprocess.run(cli + ["comparar", antes, relogio, "--esperado", "mudou"],
                   capture_output=True, text=True)
ok(p.returncode == 0 and json.loads(p.stdout)["aprovado"],
   "CLI comparar aprovado exit 0")
p = subprocess.run(cli + ["comparar", antes, igual, "--esperado", "mudou"],
                   capture_output=True, text=True)
ok(p.returncode == 1, "CLI comparar reprovado exit 1")
print(f"TOTAL PASS {checks} checks prova-visual")
