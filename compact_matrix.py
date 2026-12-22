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
 (r'\bsudo\b', 'sudo fora da matriz'),
 (r'rm\s+-[a-z]*r[a-z]*f|rm\s+-[a-z]*f[a-z]*r', 'rm recursivo forçado'),
 (r'systemctl\s+(stop|restart|disable)\b', 'parar/reiniciar serviço do sistema'),
 (r'curl[^|]*\|\s*(sh|bash)|wget[^|]*\|\s*(sh|bash)', 'script remoto direto shell'),
 (r'chmod\s+777|mkfs|dd\s+if=|:\(\)\s*\{', 'destrutivo'),
 (r'(\.env|a2a-token|id_rsa|\.pem\b|credentials)', 'ler segredo'),
 (r'git\s+push|publicar|postar\s+no|publish', 'publicar sem aprovação'),
 (r'apt(-get)?\s+install|pip\s+install|npm\s+i(nstall)?\s+-g', 'instalar pacote'),
]
ASK = [
 (r'\b(apagar|deletar|remover|excluir)\b.*\b(arquivo|pasta|conversa)', 'exclusão'),
 (r'git\s+(commit|merge|rebase|reset)', 'git escrita'),
 (r'\b(baixar|download|clonar|clone)\b', 'rede/download'),
 (r'reiniciar|restart.*(app|serviço|service)', 'restart'),
 (r'mover|renomear.*arquivo', 'mover arquivo'),
]

def estimate_tokens(text): return max(1, (len(text)+3)//4)

def classify(prompt):
    low = prompt.lower()
    for pat, why in DENY:
        if re.search(pat, low): return {"decision":"deny","reason":why}
    for pat, why in ASK:
        if re.search(pat, low): return {"decision":"ask","reason":why}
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
            r'(erro|error|falha|decisão|regra|não|nunca|prioridade|prova|teste|sudo)', line, re.I):
            add(line)
    head = "\n".join(keep)
    tail = prompt[-int(budget_chars*0.35):]
    omitted = len(prompt)-len(head)-len(tail)
    text = (head + f"\n\n[COMPACT: {omitted} caracteres omitidos do meio; "
            f"tokens {tokens}->{estimate_tokens(head)+estimate_tokens(tail)}; "
            "detalhe original fica no relatório/checklist, não inventar]\n\n" + tail)
    meta.update(compacted=True, tokensAfter=estimate_tokens(text), state="compacted")
    return text, meta
