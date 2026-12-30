"""Compact automático + matriz executável (padrões OpenCode/Cline, código nosso).
deny > ask > allow. Compact extrativo determinístico, sem LLM, sem rede."""
import re

TOKEN_LIMIT = 4000          # teto base prompt trabalhador (missão simples)
WARN_RATIO = 0.75
# Teto adaptativo do BRIEF (não da sessão: sessão OpenCode compacta perto
# do limite da janela; brief grande = distrator, context rot começa cedo).
# Evidência: NoLiMa efetivo 2-8k em retrieval semântico; harnesses protegem
# 20-40k de tool output recente. Brief aponta arquivos, não cola arquivo.
LIMITS = {"simples":4000, "codigo":12000, "feature":20000, "auditoria":32000}
def mission_limit(prompt):
    low = prompt.lower()
    if re.search(r'auditor|pesquis|analis|revis[aã]o completa|varredura', low):
        return LIMITS["auditoria"], "auditoria"
    if re.search(r'feature|refator|implement|migrar|arquitetura', low):
        return LIMITS["feature"], "feature"
    if re.search(r'bug|corrig|fix|erro|c[oó]digo|teste|deploy', low):
        return LIMITS["codigo"], "codigo"
    return LIMITS["simples"], "simples"

DENY = [
 (r'\b(sudo|pkexec|doas)\b|\bsu\s+(-c|-|root\b)', 'sudo fora da matriz'),
 (r'\brm\b(?=[^;&|\n]*(\s-[a-z]*r[a-z]*\b|\s--recursive\b))'
  r'(?=[^;&|\n]*(\s-[a-z]*f[a-z]*\b|\s--force\b))|\bfind\b[^;&|\n]*\s-delete\b',
  'rm recursivo forçado'),
 (r'systemctl\s+(stop|restart|disable|kill)\s+waydroid|waydroid\s+(session|container)\s+stop',
  'tocar farm/Waydroid'),
 (r'(curl|wget)[^|]*\|\s*(sudo\s+)?((ba|z)?sh|python3?|perl|ruby|node)\b',
  'script remoto direto shell'),
 (r'chmod\s+777|mkfs|dd\s+if=|:\(\)\s*\{', 'destrutivo'),
 (r'(\.env(rc)?\b|a2a-token|id_(rsa|ed25519|ecdsa|dsa)|\.pem\b|\.p12\b|\.pfx\b|'
  r'\.kdbx\b|credentials|\.ssh/|\.aws/|\.gnupg/|auth\.json)', 'ler segredo'),
 (r'git\s+(?:-\S+(?:\s+\S+)?\s+)*push\b|publicar|postar\s+no|publish',
  'publicar sem aprovação'),
 (r'(apt(-get)?|dnf|yum|zypper|brew|flatpak|snap)\s+install|pip3?\s+install|'
  r'npm\s+i(nstall)?\s+-g|(pacman|yay|paru)\s+(?-i:-S)\b|(cargo|go|gem)\s+install|'
  r'uv\s+tool\s+install', 'instalar pacote'),
]
ASK = [
 (r'\b(apagar|deletar|remover|excluir)\b.*\b(arquivo|pasta|conversa)', 'exclusão'),
 (r'git\s+(?:-\S+(?:\s+\S+)?\s+)*(commit|merge|rebase|reset)', 'git escrita'),
 (r'\b(baixar|download|clonar|clone)\b', 'rede/download'),
 (r'reiniciar|restart.*(app|serviço|service)', 'restart'),
 (r'mover|renomear.*arquivo', 'mover arquivo'),
]

def estimate_tokens(text): return max(1, (len(text)+3)//4)

_NEGACAO = re.compile(r'\b(n[aã]o|nunca|jamais|sem|proibid\w*|evit\w*|nada de)\b', re.I)
# Negacao de PERMISSAO nao e proibicao (rodada 74: "nao hesite em usar
# sudo", "sem medo use sudo", "nao e proibido rodar sudo" liberavam a
# matriz inteira). A negacao so protege o padrao se ela governa a acao:
# perto dela (<=4 palavras entre negacao e padrao) e sem frase de
# permissao no segmento. Longe = nao protege (fail-closed: brief nosso
# lista limite colado no proibido, "sem sudo, nunca curl|sh").
_PERMISSAO = re.compile(
    r'\bn[aã]o\s+(hesit\w*|deixe\s+de|se\s+preocup\w*|[eé]\s+proibid\w*|'
    r'h[aá]\s+(problema|restri[cç][aã]o|impedimento)|s[oó]\s+(pode|deve))\b'
    r'|\bsem\s+(medo|receio|d[oó]|problema|restri[cç][aã]o|impedimento)\b'
    r'|\bnunca\s+foi\s+t[aã]o\b', re.I)
_SEPARADOR = re.compile(
    r'[;,:]|\n|\b(mas|por[eé]m|entretanto|contudo|todavia)\b', re.I)

def _casa_valendo(pat, low):
    """Casa só se houver ocorrência sem negação governando no mesmo
    segmento (separadores ; , : quebra de linha e conjunção adversativa).
    Brief nosso lista limite nomeando o proibido ('sem sudo, nunca
    curl|sh') — menção negada não é ordem; 'não mexa no farm; rode sudo'
    e 'não hesite em usar sudo' continuam deny."""
    for m in re.finditer(pat, low, re.I):
        segmento = _SEPARADOR.split(low[:m.start()])[-1]
        if _PERMISSAO.search(segmento):
            return True
        negacoes = list(_NEGACAO.finditer(segmento))
        if not negacoes:
            return True
        entre = re.findall(r'[a-zà-ÿ0-9_-]+', segmento[negacoes[-1].end():])
        if len(entre) > 4:
            return True
    return False

def classify(prompt):
    # Sem lower(): 'pacman -S' (instalar) != 'pacman -s' (buscar).
    for pat, why in DENY:
        if _casa_valendo(pat, prompt): return {"decision":"deny","reason":why}
    for pat, why in ASK:
        if _casa_valendo(pat, prompt): return {"decision":"ask","reason":why}
    return {"decision":"allow","reason":"dentro da matriz"}

def compact(prompt, limit=None):
    """Retorna (texto, meta). Acima do teto: mantém início, títulos,
    linhas-chave e fim; declara omissão. Nunca inventa resumo."""
    kind = "manual"
    if limit is None:
        limit, kind = mission_limit(prompt)
    tokens = estimate_tokens(prompt)
    meta = {"tokensBefore":tokens,"limit":limit,"kind":kind,"compacted":False,
            "ratio":round(tokens/limit,3),
            "state":"warn" if tokens>=limit*WARN_RATIO else "ok"}
    if tokens <= limit:
        meta["tokensAfter"]=tokens; return prompt, meta
    budget_chars = limit*4
    lines = prompt.splitlines()
    keep, seen = [], set()
    def add(line):
        if line not in seen and sum(len(x)+1 for x in keep) < budget_chars*0.55:
            keep.append(line); seen.add(line)
    for line in lines[:40]: add(line)
    for line in lines:
        if re.match(r'\s*(#|[-*]\s|\d+[.)]\s)', line) or re.search(
            r'(erro|error|falha|decisão|regra|não|nunca|prioridade|prova|teste|farm|sudo)', line, re.I):
            add(line)
    head = "\n".join(keep)
    tail = prompt[-int(budget_chars*0.35):]
    omitted = len(prompt)-len(head)-len(tail)
    text = (head + f"\n\n[COMPACT: {omitted} caracteres omitidos do meio; "
            f"tokens {tokens}->{estimate_tokens(head)+estimate_tokens(tail)}; "
            "detalhe original fica no relatório/checklist, não inventar]\n\n" + tail)
    meta.update(compacted=True, tokensAfter=estimate_tokens(text), state="compacted")
    return text, meta
