#!/usr/bin/env python3
"""Prova visual repetivel: screenshot antes/depois + diff mecanico.

Gap fechado 2026-12-24 (loop 24h rodada 4): "prova na tela dele" era
screenshot solto julgado no olho — sem par antes/depois, sem hash, sem
limiar, sem como reverificar depois. Este pipeline registra o par com
sha256+dimensoes, mede o diff de pixels (com tolerancia por canal e
regioes ignoradas p/ relogio/cursor), declara o esperado ANTES do
veredito (mudou|igual) e grava manifesto `prova-visual-<tarefa>.json`
que o lint E45 audita e `verificar` revalida (hash/diff adulterado ou
arquivo trocado = falha). Screenshot solto sem manifesto nao e prova
fechada de UI.

Captura continua na superficie real (notebook/app dele via SSH, ex.
gnome-screenshot/grim/scrot conforme a sessao; navegador via browser) —
este script nao captura nem faz rede, so compara e registra. Diff
mecanico prova que algo mudou na tela, nao que mudou certo: o olho
(ou juiz da conferida_pos) ainda le o antes/depois/diff.

Uso:
  prova_visual.py comparar ANTES.png DEPOIS.png [--esperado mudou|igual]
      [--limiar-pct 0.05] [--tolerancia 8] [--ignorar x,y,w,h]...
      [--diff-out diff.png]
  prova_visual.py registrar ANTES.png DEPOIS.png --tarefa T
      --superficie "app hella notebook" --esperado mudou
      [--saida prova-visual-T.json] [mesmas opcoes de comparar]
  prova_visual.py verificar prova-visual-T.json
Saida JSON; exit 0 aprovado, 1 reprovado/erro, 2 uso errado (argparse).
Requer Pillow (presente neste ambiente; no notebook, rodar aqui com os
PNGs trazidos por SSH — nao instalar nada la sem aprovacao).
"""
import argparse, hashlib, json, os, stat, sys
from datetime import datetime, timezone

try:
    from PIL import Image, ImageChops, ImageDraw
except ImportError:  # pragma: no cover
    print(json.dumps({"erro": "Pillow ausente neste ambiente"}))
    raise SystemExit(1)


# Rodada 63: screenshot sem teto era bomba de descompressao — PNG de
# 531 KiB declarando 13000x13000 (169 Mpx, abaixo do erro do Pillow)
# comparava com pico de 2,8 GiB/22,7s (copias a/d/diff/mascara), FIFO
# travava pra sempre e >178 Mpx era traceback sem nome. Screenshot
# real: 1080p=2 Mpx, 4K=8,3, dual 4K=16,6, 8K=33,2 — teto 40 Mpx
# cobre com folga e bounda o pico. Arquivo: PNG de tela poucos MiB,
# BMP 4K ~33 MiB; 64 MiB de teto.
MAX_PIXELS = 40_000_000
MAX_ARQUIVO_BYTES = 64 * 1024 * 1024


def _abrir_regular(path):
    """File object so p/ arquivo regular sob teto; resto = ValueError."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"{path}: nao e arquivo regular")
        if st.st_size > MAX_ARQUIVO_BYTES:
            raise ValueError(f"{path}: {st.st_size} bytes acima do teto "
                             f"de {MAX_ARQUIVO_BYTES}")
        fh = os.fdopen(fd, "rb")
        fd = None
        return fh
    finally:
        if fd is not None:
            os.close(fd)


def sha256(path):
    h = hashlib.sha256()
    with _abrir_regular(path) as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def _abrir(path):
    with _abrir_regular(path) as f:
        # teto nosso abaixo manda; warning do Pillow (>89 Mpx) e ruido
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            img = Image.open(f)
        largura, altura = img.size
        if largura * altura > MAX_PIXELS:
            raise ValueError(
                f"{path}: {largura}x{altura} = {largura * altura} pixels "
                f"acima do teto de {MAX_PIXELS} (screenshot, nao bomba)")
        rgb = img.convert("RGB")
        rgb.load()
        return rgb


def comparar(antes, depois, esperado="mudou", limiar_pct=0.05,
             tolerancia=8, ignorar=(), diff_out=None):
    """Diff de pixels entre dois screenshots. Retorna dict do veredito."""
    if diff_out and os.path.lexists(diff_out) and \
            not stat.S_ISREG(os.stat(diff_out).st_mode):
        return {"erro": f"diff-out {diff_out}: existe e nao e arquivo "
                        "regular (FIFO travaria a escrita)",
                "aprovado": False}
    try:
        a, d = _abrir(antes), _abrir(depois)
        sha_antes, sha_depois = sha256(antes), sha256(depois)
    except (OSError, ValueError) as e:
        return {"erro": f"imagem ilegivel: {e}", "aprovado": False}
    if a.size != d.size:
        return {"erro": f"dimensoes diferentes {a.size} vs {d.size} "
                        "(mesma janela/tamanho, ou nao e o mesmo par)",
                "aprovado": False}
    diff = ImageChops.difference(a, d)
    # maior diferenca entre canais, nao media: mudanca num canal conta
    r, g, b = diff.split()
    maior = ImageChops.lighter(ImageChops.lighter(r, g), b)
    mascara = maior.point(lambda v: 255 if v > tolerancia else 0)
    if ignorar:
        desenho = ImageDraw.Draw(mascara)
        for x, y, w, h in ignorar:
            desenho.rectangle([x, y, x + w - 1, y + h - 1], fill=0)
    alterados = mascara.histogram()[255]
    total = a.size[0] * a.size[1]
    diff_pct = round(100.0 * alterados / total, 6)
    resultado = "mudou" if diff_pct > limiar_pct else "igual"
    if diff_out:
        destaque = Image.merge("RGB", (mascara, mascara.point(
            lambda v: 0), mascara.point(lambda v: 0)))
        Image.blend(d, destaque, 0.55).save(diff_out)
    return {
        "esperado": esperado, "resultado": resultado,
        "aprovado": resultado == esperado,
        "diff_pct": diff_pct, "pixels_alterados": alterados,
        "pixels_total": total, "limiar_pct": limiar_pct,
        "tolerancia_canal": tolerancia,
        "ignorar": [list(r_) for r_ in ignorar],
        "antes": {"arquivo": antes, "sha256": sha_antes,
                  "largura": a.size[0], "altura": a.size[1]},
        "depois": {"arquivo": depois, "sha256": sha_depois,
                   "largura": d.size[0], "altura": d.size[1]},
        "diff_imagem": diff_out,
    }


def registrar(antes, depois, tarefa, superficie, saida=None, **kw):
    """Compara e grava o manifesto; reprovado tambem grava (sem cherry)."""
    if not tarefa.strip() or not superficie.strip():
        return None, "registrar exige --tarefa e --superficie"
    if os.path.abspath(antes) == os.path.abspath(depois):
        return None, "antes e depois sao o mesmo arquivo"
    r = comparar(antes, depois, **kw)
    if "erro" in r:
        return None, r["erro"]
    manifesto = {"tipo": "prova_visual", "versao": 1,
                 "status": "fechado" if r["aprovado"] else "reprovado",
                 "tarefa": tarefa, "superficie": superficie,
                 "criado_em": datetime.now(timezone.utc).isoformat(),
                 **r}
    saida = saida or f"prova-visual-{tarefa}.json"
    if os.path.lexists(saida) and not stat.S_ISREG(os.stat(saida).st_mode):
        return None, f"saida {saida}: existe e nao e arquivo regular"
    try:
        with open(saida, "w", encoding="utf-8") as f:
            json.dump(manifesto, f, ensure_ascii=False, indent=2)
    except OSError as e:
        return None, f"manifesto nao gravado: {e}"
    manifesto["manifesto"] = saida
    return manifesto, None


MAX_MANIFESTO_BYTES = 256 * 1024  # manifesto real <1 KiB (rodada 56)


def verificar(caminho):
    """Revalida manifesto: hashes, diff recalculado e coerencia."""
    # Rodada 56: json.load sem teto — FIFO travava pra sempre (provado)
    # e manifesto-lista quebrava com AttributeError em m.get. Só
    # regular com teto (standalone, sem import) e não-objeto = inválido.
    import stat as _stat
    try:
        st = os.stat(caminho)
        if not _stat.S_ISREG(st.st_mode) or st.st_size > MAX_MANIFESTO_BYTES:
            raise ValueError("especial ou acima do teto de "
                             f"{MAX_MANIFESTO_BYTES} bytes")
        fd = os.open(caminho, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        try:
            if not _stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("nao e arquivo regular")
            with os.fdopen(fd, "rb") as fh:
                fd = None
                raw = fh.read(MAX_MANIFESTO_BYTES + 1)
        finally:
            if fd is not None:
                os.close(fd)
        if len(raw) > MAX_MANIFESTO_BYTES:
            raise ValueError("acima do teto")
        m = json.loads(raw.decode("utf-8"))
        if not isinstance(m, dict):
            raise ValueError("manifesto nao e objeto JSON")
    except (OSError, ValueError) as e:
        return {"valido": False, "problemas": [f"manifesto ilegivel: {e}"]}
    problemas = []
    for lado in ("antes", "depois"):
        info = m.get(lado)
        if not isinstance(info, dict):
            problemas.append(f"{lado}: info ausente ou nao-objeto")
            continue
        arq = info.get("arquivo") or ""
        if not os.path.lexists(arq):
            problemas.append(f"{lado}: arquivo ausente {arq!r}")
            continue
        try:
            bate = sha256(arq) == info.get("sha256")
        except (OSError, ValueError) as e:
            problemas.append(f"{lado}: ilegivel: {e}")
            continue
        if not bate:
            problemas.append(f"{lado}: sha256 nao bate (arquivo trocado)")
    if not problemas:
        r = comparar(m["antes"]["arquivo"], m["depois"]["arquivo"],
                     esperado=m.get("esperado", "mudou"),
                     limiar_pct=m.get("limiar_pct", 0.05),
                     tolerancia=m.get("tolerancia_canal", 8),
                     ignorar=[tuple(x) for x in m.get("ignorar", [])])
        if "erro" in r:
            problemas.append(r["erro"])
        elif r["diff_pct"] != m.get("diff_pct"):
            problemas.append(f"diff_pct recalculado {r['diff_pct']} != "
                             f"registrado {m.get('diff_pct')}")
        elif r["resultado"] != m.get("resultado"):
            problemas.append("resultado nao bate com o recalculado")
    if m.get("aprovado") and m.get("esperado") != m.get("resultado"):
        problemas.append("aprovado com esperado != resultado")
    return {"valido": not problemas, "problemas": problemas,
            "tarefa": m.get("tarefa"), "status": m.get("status")}


def _regiao(texto):
    partes = [int(p) for p in texto.split(",")]
    if len(partes) != 4:
        raise argparse.ArgumentTypeError("ignorar espera x,y,w,h")
    return tuple(partes)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    for nome in ("comparar", "registrar"):
        s = sub.add_parser(nome)
        s.add_argument("antes"); s.add_argument("depois")
        s.add_argument("--esperado", choices=["mudou", "igual"],
                       default="mudou")
        s.add_argument("--limiar-pct", type=float, default=0.05)
        s.add_argument("--tolerancia", type=int, default=8)
        s.add_argument("--ignorar", type=_regiao, action="append",
                       default=[], help="regiao x,y,w,h (relogio/cursor)")
        s.add_argument("--diff-out")
        if nome == "registrar":
            s.add_argument("--tarefa", required=True)
            s.add_argument("--superficie", required=True)
            s.add_argument("--saida")
    v = sub.add_parser("verificar"); v.add_argument("manifesto")
    a = p.parse_args(argv)
    if a.cmd == "verificar":
        r = verificar(a.manifesto)
        print(json.dumps(r, ensure_ascii=False))
        return 0 if r["valido"] else 1
    kw = dict(esperado=a.esperado, limiar_pct=a.limiar_pct,
              tolerancia=a.tolerancia, ignorar=a.ignorar,
              diff_out=a.diff_out)
    if a.cmd == "comparar":
        r = comparar(a.antes, a.depois, **kw)
        print(json.dumps(r, ensure_ascii=False))
        return 0 if r.get("aprovado") else 1
    r, erro = registrar(a.antes, a.depois, a.tarefa, a.superficie,
                        saida=a.saida, **kw)
    if erro:
        print(json.dumps({"erro": erro}, ensure_ascii=False))
        return 1
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r["aprovado"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
