#!/usr/bin/env python3
"""Auditor de residuo pessoal antes de publicar um staging em repo publico.

Uso: python3 auditar-residuo.py DIR [--termo TERMO]... [--max-hits N]
     python3 auditar-residuo.py --autoteste [--termo TERMO]
"""

import argparse
import os
import re
import sys
import tempfile

PADROES = [
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("caminho_home", re.compile(r"/home/[A-Za-z0-9._-]+/", re.IGNORECASE)),
    (
        "ip_cgnat",
        re.compile(
            r"(?<![0-9.])100\.(?:6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])"
            r"\.(?:25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])"
            r"\.(?:25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])(?![0-9.])"
        ),
    ),
    (
        "segredo",
        re.compile(
            r"(?:\b(?:token|senha|password|api[_-]?key|secret)\b\s*[:=]\s*"
            r"[\"']?[A-Za-z0-9_\-./+=]{12,})|"
            r"(?:\b(?:ghp_[A-Za-z0-9]{16,}|sk-[A-Za-z0-9]{16,})\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "telefone_br",
        re.compile(r"(?<!\d)\(\d{2}\)\s*(?:9\d{4}|\d{4})[-.\s]?\d{4}(?!\d)"),
    ),
]

PASTAS_IGNORADAS = {"__pycache__", ".git"}
LIMITE_TRECHO = 120


def varredura(diretorio, termos=(), max_hits=None):
    """Devolve (hits, arquivos_varridos); cada hit e (rel, linha, categoria, trecho)."""
    hits = []
    arquivos = 0
    termos_compilados = [
        ("termo", re.compile(re.escape(t), re.IGNORECASE)) for t in termos if t
    ]
    checagem = PADROES + termos_compilados

    for raiz, subpastas, nomes in os.walk(diretorio):
        subpastas[:] = [d for d in subpastas if d not in PASTAS_IGNORADAS]
        for nome in sorted(nomes):
            if max_hits is not None and len(hits) >= max_hits:
                return hits, arquivos
            caminho = os.path.join(raiz, nome)
            if os.path.islink(caminho) or not os.path.isfile(caminho):
                continue
            try:
                com_bytes = open(caminho, "rb").read()
            except OSError:
                continue
            if b"\x00" in com_bytes:
                continue
            try:
                texto = com_bytes.decode("utf-8")
            except UnicodeDecodeError:
                continue
            arquivos += 1
            rel = os.path.relpath(caminho, diretorio).replace(os.sep, "/")
            for numero, linha in enumerate(texto.splitlines(), 1):
                for categoria, regex in checagem:
                    for _ in regex.finditer(linha):
                        trecho = " ".join(linha.split())[:LIMITE_TRECHO]
                        hits.append((rel, numero, categoria, trecho))
                        if max_hits is not None and len(hits) >= max_hits:
                            return hits, arquivos
    return hits, arquivos


def imprimir(hits, arquivos):
    for rel, numero, categoria, trecho in hits:
        print(f"{rel}:{numero}: {categoria}: {trecho}")
    print(f"hits={len(hits)} arquivos={arquivos}")


def autoteste(termos):
    termo = termos[0] if termos else "termo-falso-xyz"
    sujo = (
        "contato: falso@example.com\n"
        "diretorio: /home/falso/.config/\n"
        "rede: 100.64.1.2\n"
        f"marca: {termo}\n"
        "telefone: (11) 99999-0000\n"
    )
    limpo = "Documento de teste sem informacoes pessoais.\nLinha duas.\n"

    with tempfile.TemporaryDirectory(prefix="auditar-residuo-") as tmp:
        d_sujo = os.path.join(tmp, "sujo")
        d_limpo = os.path.join(tmp, "limpo")
        os.makedirs(os.path.join(d_sujo, "sub"))
        os.makedirs(d_limpo)
        with open(os.path.join(d_sujo, "sub", "amostra.txt"), "w", encoding="utf-8") as f:
            f.write(sujo)
        with open(os.path.join(d_sujo, "binario.bin"), "wb") as f:
            f.write(b"\x00\xff\xfe nao-e-utf8")
        with open(os.path.join(d_limpo, "amostra.txt"), "w", encoding="utf-8") as f:
            f.write(limpo)

        hits_sujo, _ = varredura(d_sujo, [termo])
        hits_limpo, _ = varredura(d_limpo, [termo])

    categorias = {h[2] for h in hits_sujo}
    esperadas = {"email", "caminho_home", "ip_cgnat", "termo"}
    if len(hits_sujo) < 4 or not esperadas.issubset(categorias) or hits_limpo:
        print(
            "AUTOTESTE FALHOU: "
            f"sujo={len(hits_sujo)} categorias={sorted(categorias)} limpo={len(hits_limpo)}"
        )
        return 1

    print("AUTOTESTE OK")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Auditor de residuo pessoal.")
    parser.add_argument("dir", nargs="?", help="pasta a varrer")
    parser.add_argument(
        "--termo", action="append", default=[], help="termo literal extra (case-insensitive)"
    )
    parser.add_argument("--max-hits", type=int, default=None, help="limite de hits")
    parser.add_argument("--autoteste", action="store_true", help="roda o autoteste")
    args = parser.parse_args(argv)

    if args.autoteste:
        return autoteste(args.termo)

    if not args.dir:
        parser.error("informe DIR ou use --autoteste")
    if not os.path.isdir(args.dir):
        print(f"DIR inexistente: {args.dir}", file=sys.stderr)
        return 2
    if args.max_hits is not None and args.max_hits < 0:
        parser.error("--max-hits deve ser >= 0")

    hits, arquivos = varredura(args.dir, args.termo, args.max_hits)
    imprimir(hits, arquivos)
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
