#!/usr/bin/env python3
"""Validador de skills (2026-12-21). Erro vira regra, com poda:
regra nova só com erro real/risco datado + fixture em teste-validar-skills.py;
regra que nunca pega ou duplica outra sai. Não duplica o scan de conteúdo
externo do find_skills.py (aquele audita skill de terceiro antes de adaptar;
este valida as NOSSAS instaladas: metadado, caminho, script, supply-chain).
Uso: python3 validar-skills.py [raiz]  (default ./skills)
FAIL = quebra descoberta/segurança. WARN = portabilidade/confiança."""
import os, re, stat, sys

SPEC_NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
DANGER = [
 ("S6-curl-pipe", re.compile(r"\b(curl|wget)\b[^|\n]*\|\s*(sudo\s+)?(ba|z)?sh\b")),
 ("S6-run-on-install", re.compile(r"Action-Required[^\n]*(run|execute|rode)", re.I)),
 ("S6-install-sem-confirmar", re.compile(r"skills add[^\n]*\s-y\b")),
 ("S6-rm-raiz", re.compile(r"rm\s+-rf\s+/(\s|$)")),
 ("S10-allowed-tools-amplo", re.compile(r"allowed-tools:[^\n]*(\*|Bash\(\*\))")),
]
NEG = re.compile(r"\b(nunca|não|nao|never|jamais)\b", re.I)
# S11 risco datado 2026-12-21 (auditoria externa citada em
# RELATORIO-NOVIDADES-SKILLS-APIS.md): zero-width/bidi esconde instrução
# do olho humano mas não do modelo. ZWJ entre emoji é uso legítimo.
INVISIVEL = {"\u200b": "ZWSP", "\u200c": "ZWNJ", "\u200d": "ZWJ",
             "\u2060": "WJ", "\ufeff": "BOM/ZWNBSP",
             "\u202a": "LRE", "\u202b": "RLE", "\u202c": "PDF",
             "\u202d": "LRO", "\u202e": "RLO", "\u2066": "LRI",
             "\u2067": "RLI", "\u2068": "FSI", "\u2069": "PDI"}
# S12 contexto dinâmico executa comando ao carregar a skill, antes de
# qualquer aprovação do conteúdo: !`cmd` e bloco ```! (sintaxe Claude).
DINAMICO = re.compile(r"!`[^`\n]+`|^\s*```!\s*$", re.M)
# S13 hook no frontmatter/yaml roda sozinho em evento da sessão.
HOOK = re.compile(r"^\s*(hooks?|pre[-_]?tool[-_]?use|post[-_]?tool[-_]?use|"
                  r"session[-_]?start|user[-_]?prompt[-_]?submit|"
                  r"on[-_]?(install|load|invoke|start))\s*:", re.I | re.M)

# S14 risco datado 2026-12-27 (loop 24h rodada 45): leitura sem teto --
# nota.txt FIFO travava o validador pra sempre e symlink p/ /dev/zero
# lia sem fim (provado timeout >3s). Arquivo de skill real maior hoje:
# 30 KiB; teto 1 MiB = folga de 32x. Acima/especial = FAIL, nunca pular
# em silencio (pular seria esconder o padrao perigoso atras de padding).
MAX_ARQUIVO_BYTES = 1024 * 1024
# S15 risco datado 2026-12-29 (loop 24h rodada 67): os.walk nao desce
# symlink de diretorio -- scripts/ -> fora escondia .py quebrado, texto
# invisivel e .exe do validador (provado: 0 FAIL), e o break do
# node_modules encerrava a varredura S5 na ordem do filesystem, pulando
# o resto em silencio. Symlink de dir e FAIL declarado (nao auditado),
# node_modules e podado sem encerrar, e a varredura tem teto de entradas
# (skill real maior hoje: 14 entradas) com estouro declarado.
MAX_ENTRADAS_SKILL = 20000

def _ler(path):
    """Texto do arquivo, ou None se especial/acima do teto/ilegivel."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_ARQUIVO_BYTES:
        return None
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "rb") as fh:
            fd = None
            raw = fh.read(MAX_ARQUIVO_BYTES + 1)
    except OSError:
        return None
    finally:
        if fd is not None:
            os.close(fd)
    if len(raw) > MAX_ARQUIVO_BYTES:
        return None
    return raw.decode("utf-8", errors="ignore")

def parse_meta(d):
    """(fonte, name, description) de frontmatter ou skill.yaml (Muse)."""
    t = _ler(os.path.join(d, "SKILL.md"))
    if t is None:
        return "ilegivel", "", "", None
    if t.startswith("---\n"):
        fm = t.split("---", 2)[1]
        name = (re.search(r"^name:\s*(.+)$", fm, re.M) or [None, ""])[1].strip().strip('"')
        m = re.search(r"^description:\s*>\n((?:[ ]+.*\n?)+)", fm, re.M)
        desc = " ".join(x.strip() for x in m.group(1).splitlines()) if m else \
            (re.search(r"^description:\s*(.+)$", fm, re.M) or [None, ""])[1].strip().strip('"')
        return "frontmatter", name, desc, t
    y = os.path.join(d, "skill.yaml")
    if os.path.exists(y):
        yt = _ler(y) or ""
        name = (re.search(r'^name:\s*"?([^"\n]+)', yt, re.M) or [None, ""])[1].strip()
        desc = (re.search(r'^description:\s*"?([^"\n]+)', yt, re.M) or [None, ""])[1].strip()
        return "skill.yaml", name, desc, t
    return None, "", "", t

def check(root):
    fails, warns, descs = [], [], {}
    for entry in sorted(os.listdir(root)):
        d = os.path.join(root, entry)
        if not os.path.isdir(d) or not os.path.exists(os.path.join(d, "SKILL.md")):
            continue
        src, name, desc, t = parse_meta(d)
        reportados = set()
        def falha_arquivo(rel):
            if rel not in reportados:
                reportados.add(rel)
                fails.append(f"S14-arquivo-grande-ou-especial {entry}/{rel}: "
                             f"nao regular ou acima de {MAX_ARQUIVO_BYTES} bytes, nao auditado")
        if t is None:
            falha_arquivo("SKILL.md")
            t = ""
        descs[entry] = set(re.findall(r"[a-zà-ÿ]{4,}", desc.lower()))
        # S1 erro real: Projeto Exemplo-direcao sem FM nem yaml (2026-12-21) — fora da
        # lista injetada, nenhum cliente descobre quando disparar.
        if src is None:
            fails.append(f"S1-sem-metadado {entry}: nem frontmatter nem skill.yaml")
        # S2 spec agentskills: name=pasta, [a-z0-9-]. skill.yaml do Muse usa
        # underscore por convenção interna -> WARN portabilidade, não FAIL.
        if name and name != entry:
            fails.append(f"S2-name-pasta {entry}: name={name!r} != pasta")
        if name and not SPEC_NAME.match(name):
            (warns if src == "skill.yaml" else fails).append(
                f"S2-name-spec {entry}: {name!r} fora de [a-z0-9-] (não portável p/ OpenCode/spec)")
        # S3 description é o gatilho (progressive disclosure): curta/sem
        # "quando usar" = skill que não dispara; >1024 estoura a spec.
        if src and src != "ilegivel" and not (40 <= len(desc) <= 1024):
            fails.append(f"S3-description {entry}: {len(desc)} chars (esperado 40..1024)")
        elif src and src != "ilegivel" and not re.search(r"\b(use|usar|quando|when)\b", desc, re.I):
            warns.append(f"S3-sem-gatilho {entry}: description sem quando-usar")
        # S4 caminho citado que não existe = instrução morta (stale).
        for p in sorted(set(re.findall(r"~/workspace/[\w./-]+", t))):
            p = p.rstrip(".,)`")
            if "<" not in p and not os.path.exists(os.path.expanduser(p)):
                fails.append(f"S4-caminho-morto {entry}: {p}")
        # Varredura única determinística (S15): coleta os arquivos uma vez
        # p/ S5/S7/S11, podando node_modules sem encerrar e declarando
        # symlink de diretório e estouro de entradas em vez de pular.
        arquivos, entradas, estourou, node_visto = [], 0, False, False
        for dirpath, dirnames, files in os.walk(d):
            manter = []
            for dn in sorted(dirnames):
                entradas += 1
                p = os.path.join(dirpath, dn)
                if dn == "node_modules":
                    if not node_visto:
                        node_visto = True
                        fails.append(f"S7-node-modules {entry}: pacote embutido (padrão LeaderboardCoup)")
                    continue
                if os.path.islink(p):
                    fails.append(f"S15-symlink-dir {entry}/{os.path.relpath(p, d)}: "
                                 "diretório symlink não auditado")
                    continue
                manter.append(dn)
            dirnames[:] = manter
            for f in sorted(files):
                entradas += 1
                if entradas > MAX_ENTRADAS_SKILL:
                    estourou = True
                    break
                arquivos.append(os.path.join(dirpath, f))
            if estourou or entradas > MAX_ENTRADAS_SKILL:
                estourou = True
                break
        if estourou:
            fails.append(f"S15-entradas {entry}: mais de {MAX_ENTRADAS_SKILL} "
                         "entradas, varredura incompleta")
        # S5 script da skill tem que compilar (sintaxe), sem executar.
        for p in arquivos:
            f = os.path.basename(p)
            if f.endswith((".exe", ".dll", ".so", ".dylib")):
                fails.append(f"S7-binario {entry}: {f}")
            if f.endswith(".py"):
                codigo = _ler(p)
                if codigo is None:
                    falha_arquivo(os.path.relpath(p, d))
                    continue
                try:
                    compile(codigo, f, "exec")
                except SyntaxError as e:
                    fails.append(f"S5-script-quebrado {entry}/{f}: {e.msg} linha {e.lineno}")
        # S6/S10 perigoso, ignorando linha que ALERTA contra o padrão.
        for ln in t.splitlines():
            if NEG.search(ln):
                continue
            for rule, rx in DANGER:
                if rx.search(ln):
                    fails.append(f"{rule} {entry}: {ln.strip()[:80]}")
        # S11 invisível em qualquer texto da skill (md/py/sh/yaml/json).
        for p in arquivos:
            f = os.path.basename(p)
            if f.endswith((".md", ".py", ".sh", ".yaml", ".yml", ".json", ".txt")):
                rel = os.path.relpath(p, d)
                txt = _ler(p)
                if txt is None:
                    falha_arquivo(rel)
                    continue
                for i, c in enumerate(txt):
                    if c not in INVISIVEL:
                        continue
                    if c == "\u200d" and 0 < i < len(txt) - 1 \
                       and ord(txt[i-1]) > 0x2000 and ord(txt[i+1]) > 0x2000:
                        continue  # ZWJ juntando emoji
                    if c == "\ufeff" and i == 0:
                        continue  # BOM inicial é só encoding
                    linha = txt.count("\n", 0, i) + 1
                    fails.append(f"S11-invisivel {entry}/{rel}:{linha}: {INVISIVEL[c]} U+{ord(c):04X}")
                    break
        # S12 comando dinâmico no SKILL.md (linha que alerta contra não conta).
        for ln in t.splitlines():
            if not NEG.search(ln) and DINAMICO.search(ln):
                fails.append(f"S12-comando-dinamico {entry}: {ln.strip()[:80]}")
        # S13 hook só onde cliente lê metadado: frontmatter ou skill.yaml.
        meta = ""
        if t.startswith("---\n"):
            meta = t.split("---", 2)[1]
        y = os.path.join(d, "skill.yaml")
        if os.path.exists(y):
            meta += "\n" + (_ler(y) or "")
        m = HOOK.search(meta)
        if m:
            fails.append(f"S13-hook {entry}: metadado declara {m.group(1)!r} (executa sem invocação)")
        # S8 risco datado 2026-12-21: LeaderboardCoup inflou ~101M installs
        # falsos no skills.sh; installs/stars como gate de confiança apodreceu.
        # "quality gates: stars<100" e aviso negado ("nunca gate") nao sao
        # confianca em popularidade (falso positivo real 2026-12-26).
        s8 = re.compile(r"prova social[^\n]*(installs|stars)"
                        r"|(installs|stars)[^\n]*(prova social|validou|gate de confian)"
                        r"|prefira[^\n]*(installs|stars)", re.I)
        if any(s8.search(ln) for ln in t.splitlines() if not NEG.search(ln)):
            warns.append(f"S8-installs-confianca {entry}: installs/stars como prova social (LeaderboardCoup 2026-12-21)")
    # S9 colisão de gatilho: descriptions quase iguais disputam o disparo.
    keys = list(descs)
    for i, a in enumerate(keys):
        for b in keys[i+1:]:
            u = descs[a] | descs[b]
            if u and len(descs[a] & descs[b]) / len(u) > 0.6:
                warns.append(f"S9-colisao {a} ~ {b}: descriptions >60% iguais")
    return fails, warns

def main(argv):
    root = argv[1] if len(argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "skills")
    fails, warns = check(root)
    for w in warns: print("WARN", w)
    for f in fails: print("FAIL", f)
    print(f"validar-skills: {len(fails)} FAIL, {len(warns)} WARN em {root}")
    return 1 if fails else 0

if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
