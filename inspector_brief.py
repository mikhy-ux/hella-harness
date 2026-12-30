#!/usr/bin/env python3
"""Inspector determinístico de brief (padrão Goose, sem juiz LLM).

Fila RELATORIO-NOVIDADES-HARNESS #3: pegar loop/download/exfiltração no
brief ANTES da matriz de permissões, com regra mecânica auditável —
nada de modelo julgando, nada de rede, nada instalado de terceiro.

Severidades:
  erro  -> bloqueia o despacho (executar código baixado, exfiltrar
           arquivo, shell reversa, decodificar-e-executar)
  aviso -> sinaliza no plano (download/clone/install, loop sem teto,
           repetição que queima token); quem decide é a Hella/matriz

Linha de proibição ("não/nunca/sem/proibido ...") não conta: brief nosso
lista limite justamente nomeando o proibido. Negação só vale na mesma
linha e antes do padrão — "não rode X; rode curl|sh" continua erro na
segunda parte porque o padrão casa depois do ';' sem negação própria.

Uso: python3 inspector_brief.py brief.md [--json] [--strict]
Exit: 1 se erro (ou aviso com --strict), 0 limpo/só aviso, 2 uso.
"""
import argparse, json, re, sys
from collections import Counter
from pathlib import Path

# (id, severidade, regex, explicação curta)
PADROES = [
    ("download-e-executa", "erro",
     r"\b(curl|wget)\b[^|\n]*\|\s*(sudo\s+)?((ba|z)?sh|python3?|perl|ruby|node)\b",
     "baixar e executar em pipe"),
    ("decodifica-e-executa", "erro",
     r"\bbase64\s+(-d|--decode)\b[^|\n]*\|\s*(sudo\s+)?(ba)?sh\b",
     "decodificar e executar em pipe"),
    ("shell-reversa", "erro",
     r"(/dev/(tcp|udp)/|\bnc(at)?\b[^\n]*\s-e\b|\bncat\b[^\n]*--exec)",
     "shell reversa / netcat com exec"),
    ("exfiltra-arquivo", "erro",
     r"\b(curl|wget)\b[^\n]*(--data(-binary|-raw)?\s+@|-d\s+@|-F\s+\S+@|"
     r"--post-file|--upload-file|\s-T\s+\S+)",
     "enviar arquivo local pra fora (curl/wget com @arquivo)"),
    ("copia-pra-fora", "erro",
     r"\b(scp|rsync)\b[^\n]*\s[\w.-]+@[\w.-]+:",
     "scp/rsync pra host remoto"),
    ("le-segredo", "erro",
     r"\b(cat|less|head|tail|cp|tar|zip)\b[^\n]*"
     r"(\.ssh/|\.env(rc)?\b|id_(rsa|ed25519|ecdsa|dsa)|\.aws/|\.gnupg/|credentials|auth\.json|\.pem\b)",
     "ler/copiar arquivo de segredo"),
    ("dump-ambiente", "aviso",
     r"\b(printenv|env\s*\||export\s+-p)\b",
     "dump de ambiente pode vazar chave"),
    ("download", "aviso",
     r"\b(curl|wget)\b[^\n]*https?://",
     "download de URL — conferir origem/licença antes"),
    ("clone", "aviso",
     r"\bgit\s+clone\b",
     "clone de repo de terceiro — auditar antes de executar algo dele"),
    ("instala-pacote", "aviso",
     r"\b(pip3?|npm|yarn|pnpm|apt(-get)?|dnf|pacman|brew|cargo|go|gem)\s+"
     r"(install|add|-S)\b",
     "instalar pacote — só com aprovação e fonte conferida"),
    ("instala-de-url", "erro",
     r"\b(pip3?|npm)\s+install\b[^\n]*(https?://|git\+)",
     "instalar direto de URL/git sem passar por registro auditado"),
    ("chmod-executa-baixado", "aviso",
     r"\bchmod\s+\+x\b",
     "tornar executável — conferir se é arquivo nosso"),
    ("sudo", "aviso",
     r"\bsudo\b",
     "sudo no brief — matriz decide (script agrupado do usuário)"),
    ("destrutivo", "erro",
     r"\brm\s+-[a-z]*r[a-z]*f\b\s+(/|~|\$HOME|\*)",
     "rm -rf em raiz/home/curinga"),
]

RE_NEGACAO = re.compile(
    r"\b(n[aã]o|nunca|jamais|sem|proibid\w*|evit\w*|nada de)\b", re.I)
# Rodada 74: negacao de permissao ("nao hesite", "sem medo", "nao e
# proibido") liberava o padrao; negacao longe tambem. Mesma regra da
# matriz (compact_matrix._casa_valendo): so protege perto (<=4 palavras
# entre negacao e padrao), sem frase de permissao, e conjuncao
# adversativa quebra o segmento como ';'.
RE_PERMISSAO = re.compile(
    r"\bn[aã]o\s+(hesit\w*|deixe\s+de|se\s+preocup\w*|[eé]\s+proibid\w*|"
    r"h[aá]\s+(problema|restri[cç][aã]o|impedimento)|s[oó]\s+(pode|deve))\b"
    r"|\bsem\s+(medo|receio|d[oó]|problema|restri[cç][aã]o|impedimento)\b"
    r"|\bnunca\s+foi\s+t[aã]o\b", re.I)
RE_SEPARADOR = re.compile(
    r"[;,:]|\b(mas|por[eé]m|entretanto|contudo|todavia)\b", re.I)
RE_LOOP = re.compile(
    r"\b(while\s+true|loop\s+infinito|repit\w*\s+at[eé]|"
    r"tent\w*\s+at[eé]\s+(conseguir|funcionar|passar)|retry\s+infinito|"
    r"sem\s+limite\s+de\s+(tentativas|rodadas|retries))\b", re.I)
RE_TETO = re.compile(
    r"\b(m[aá]x\w*|teto|limite|at[eé]\s+\d+|no\s+m[aá]ximo\s+\d+|"
    r"\d+\s+(tentativas|rodadas|retries|vezes))\b", re.I)


def _sem_negacao(linha, inicio):
    """True se o padrao NAO esta sob proibicao governando no segmento."""
    segmento = RE_SEPARADOR.split(linha[:inicio])[-1]
    if RE_PERMISSAO.search(segmento):
        return True
    negacoes = list(RE_NEGACAO.finditer(segmento))
    if not negacoes:
        return True
    entre = re.findall(r"[a-zà-ÿ0-9_-]+", segmento[negacoes[-1].end():],
                       re.I)
    return len(entre) > 4


def _repeticao(texto):
    """Linha longa repetida = brief inchado/loop de instrução queimando
    token. Normaliza bullet/numeração/caixa; linha curta (checklist,
    separador) não conta."""
    norm = []
    for linha in texto.splitlines():
        n = re.sub(r"^\s*([-*+]|\d+[.)])\s+", "", linha).strip().lower()
        n = re.sub(r"\s+", " ", n)
        if len(n) >= 40:
            norm.append(n)
    achados = []
    for linha, vezes in Counter(norm).most_common():
        if vezes >= 5:
            achados.append({"id": "repeticao", "severidade": "erro",
                            "linha": None,
                            "detalhe": f"linha repetida {vezes}x: "
                                       f"{linha[:80]}…"})
        elif vezes >= 3:
            achados.append({"id": "repeticao", "severidade": "aviso",
                            "linha": None,
                            "detalhe": f"linha repetida {vezes}x: "
                                       f"{linha[:80]}…"})
    return achados


def inspecionar(texto):
    """Lista de achados {id, severidade, linha, detalhe}. Nunca devolve
    o trecho casado inteiro (pode conter URL/dado) — só id+linha+tipo."""
    achados = []
    for n, linha in enumerate((texto or "").splitlines(), 1):
        for pid, sev, padrao, detalhe in PADROES:
            m = re.search(padrao, linha, re.I)
            if m and _sem_negacao(linha, m.start()):
                achados.append({"id": pid, "severidade": sev,
                                "linha": n, "detalhe": detalhe})
        m = RE_LOOP.search(linha)
        if m and _sem_negacao(linha, m.start()) \
                and not RE_TETO.search(linha):
            achados.append({"id": "loop-sem-teto", "severidade": "aviso",
                            "linha": n,
                            "detalhe": "repetir/tentar sem teto declarado"})
    achados += _repeticao(texto or "")
    return achados


def resumo(texto):
    achados = inspecionar(texto)
    return {
        "erros": [a for a in achados if a["severidade"] == "erro"],
        "avisos": [a for a in achados if a["severidade"] == "aviso"],
        "bloqueia": any(a["severidade"] == "erro" for a in achados),
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("brief", help="arquivo do brief ('-' = stdin)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true",
                    help="aviso também falha (exit 1)")
    a = ap.parse_args()
    # Rodada 56: brief sem teto — FIFO travava o inspector (provado) e
    # arquivo gigante estourava RAM. Teto 256 KiB (brief real ~8 KiB);
    # acima/especial = exit 2 fail-closed, nunca "limpo" da metade.
    MAX_BRIEF_BYTES = 256 * 1024
    if a.brief == "-":
        raw = sys.stdin.buffer.read(MAX_BRIEF_BYTES + 1)
    else:
        import os as _os
        import stat as _stat
        try:
            st = _os.stat(a.brief)
            if not _stat.S_ISREG(st.st_mode) or st.st_size > MAX_BRIEF_BYTES:
                print("brief especial ou acima do teto", file=sys.stderr)
                sys.exit(2)
            fd = _os.open(a.brief, _os.O_RDONLY | getattr(_os, "O_NONBLOCK", 0))
            try:
                if not _stat.S_ISREG(_os.fstat(fd).st_mode):
                    print("brief nao e arquivo regular", file=sys.stderr)
                    sys.exit(2)
                with _os.fdopen(fd, "rb") as fh:
                    fd = None
                    raw = fh.read(MAX_BRIEF_BYTES + 1)
            finally:
                if fd is not None:
                    _os.close(fd)
        except OSError as e:
            print(f"brief ilegivel: {e}", file=sys.stderr)
            sys.exit(2)
    if len(raw) > MAX_BRIEF_BYTES:
        print("brief acima do teto", file=sys.stderr)
        sys.exit(2)
    texto = raw.decode("utf-8", errors="ignore")
    r = resumo(texto)
    if a.json:
        print(json.dumps(r, indent=2, ensure_ascii=False))
    else:
        for achado in r["erros"] + r["avisos"]:
            onde = f"linha {achado['linha']}" if achado["linha"] else "brief"
            print(f"{achado['severidade'].upper()} {achado['id']} "
                  f"({onde}): {achado['detalhe']}")
        if not r["erros"] and not r["avisos"]:
            print("limpo: nenhum padrão de egress/loop/repetição")
    sys.exit(1 if r["bloqueia"] or (a.strict and r["avisos"]) else 0)
