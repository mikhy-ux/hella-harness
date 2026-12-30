#!/usr/bin/env python3
"""Gate de verificação + review packet + debugging (código nosso).

Padrões destilados do Superpowers (obra/superpowers, MIT) — conceito
reescrito, zero código/texto de terceiro, nada instalado:
- verification-before-completion: "pronto" sem prova fresca não fecha;
- review em passada única spec+qualidade com packet pré-gerado;
- systematic-debugging 4 fases: sem fix antes de causa raiz;
- SDD/TDD só acima de limiar (>3 arquivos ou risco alto), não pra tudo.

Diferença pro original: aqui o gate é executável (não só instrução em
Markdown) e respeita o modus operandi do usuário — teto de tokens,
conferida pré-despacho e "para" vencem qualquer loop de review.
"""
import re

# Prova fresca aceita: linha explícita de prova/teste com resultado,
# exit code, PASS, screenshot/print, lint. "Funcionou" sozinho não é prova.
# Rodada 76: "teste: 0 pass, 12 fail" contava como prova e fechava
# verified -- zero/negacao/fail na linha anula a evidencia (fail-closed;
# quem passou de verdade cita a linha limpa). Contagem de pass exige >=1.
_EVIDENCE_RE = re.compile(
    r"(?im)^[^\n]*(?:"
    r"\bprova\b\s*[:\-]|\bteste[s]?\b[^\n]*\b(?:pass|ok|verde|\d+/\d+)\b|"
    r"\bpass\b\s*[1-9]|[1-9]\d*\s*(?:pass|regras pass|testes? ok)\b|"
    r"exit(?:\s*code)?\s*[=:]\s*0\b|lint[^\n]*\b0 falha|"
    r"screenshot|print-[\w.-]+\.png|md5[^\n]*==|hash[^\n]*verificad)"
)
_EVIDENCE_NEG_RE = re.compile(
    r"(?i)(?:\b0\s*(?:pass|testes?\s+ok)\b|\b[1-9]\d*\s*(?:fail|falha)"
    r"|\bfalhou\b|\bfailed\b|\bn[ãa]o\s+(?:ok|passou|pass)\b"
    r"|\bprova\b\s*[:\-]\s*(?:nenhuma|sem\b|n[ãa]o\b))")
_CLAIM_RE = re.compile(
    r"(?i)\b(pronto|feito|corrigido|funcionando|resolvido|completed|done)\b")
_RISK_RE = re.compile(
    r"(?i)\b(sudo|publicar|deploy|migra|apagar|deletar|rm\s|farm|waydroid|"
    r"credencial|senha|token|produção|banco de dados)\b")


def extract_evidence(output):
    """Linhas de prova fresca da saída do operário (máx. 8, truncadas)."""
    out = []
    for line in (output or "").splitlines():
        s = line.strip()
        if s and _EVIDENCE_RE.search(s) and not _EVIDENCE_NEG_RE.search(s):
            out.append(s[:200])
        if len(out) >= 8:
            break
    return out


def changed_files(diff):
    if not isinstance(diff, dict):
        return []
    files = []
    for key in ("added", "removed", "changed"):
        files += [str(f) for f in (diff.get(key) or [])]
    return files


def cobertura_incompleta(diff):
    """Diff cego declarado (rodadas 64/69): truncado no teto, link de
    dir nao auditado ou dir sem acesso. Rodada 76: os consumidores do
    diff ignoravam a declaracao -- prova + diff parcial fechava
    "verified" e claim sem prova com diff cego fechava unverified_text
    (mudanca escondida alem do teto sem prova nenhuma)."""
    return bool(isinstance(diff, dict)
                and (diff.get("coberturaIncompleta")
                     or diff.get("truncado")))


def needs_sdd(files, prompt=""):
    """SDD/TDD pesado só acima do limiar: >3 arquivos ou risco alto."""
    return len(files) > 3 or bool(_RISK_RE.search(prompt or ""))


def verification_gate(output, diff=None, prompt=""):
    """Decide se uma missão pode fechar como completed.

    Regra: mexeu em arquivo e não mostrou prova fresca -> NÃO fecha
    (blocked). Só texto/resumo sem diff -> fecha, mas marcado
    unverified_text pra ninguém confundir com prova. Eco/teste de
    transporte é exceção declarada de quem chama (echo=True fora daqui).
    """
    files = changed_files(diff)
    evidence = extract_evidence(output)
    claim = bool(_CLAIM_RE.search(output or ""))
    incompleta = cobertura_incompleta(diff)
    # Diff cego + claim sem prova bloqueia igual a diff visivel sem
    # prova: a mudanca pode estar escondida alem do teto/link.
    if not evidence and (files or (incompleta and claim)):
        return {
            "status": "blocked",
            "reason": ("missão alterou %d arquivo(s) sem prova fresca "
                       "(teste/lint/print/exit 0) na saída; "
                       "verification-before-completion" % len(files)
                       if files else
                       "claim de conclusão sem prova fresca e diff com "
                       "cobertura incompleta (truncado/link sem acesso): "
                       "não dá pra provar o que mudou"),
            "evidence": [], "changedFiles": files[:20],
            "claimWithoutProof": claim,
            "coberturaIncompleta": incompleta,
            "sddRequired": needs_sdd(files, prompt) or incompleta,
        }
    if evidence and incompleta:
        # Prova existe, mas o escopo do diff nao e total: rotulo
        # parcial declarado, nunca "verified" cheio.
        status = "verified_partial_coverage"
    elif files and evidence:
        status = "verified"
    elif evidence:
        status = "verified_text"
    else:
        status = "unverified_text"
    return {
        "status": status,
        "reason": ("prova fresca presente, mas diff com cobertura "
                   "incompleta: verificado parcial, escopo não total"
                   if status == "verified_partial_coverage" else
                   "prova fresca presente" if evidence else
                   "sem diff e sem prova: resumo não verificado, "
                   "não tratar como fato provado"),
        "evidence": evidence, "changedFiles": files[:20],
        "claimWithoutProof": bool(claim and not evidence),
        "coberturaIncompleta": incompleta,
        "sddRequired": needs_sdd(files, prompt) or incompleta,
    }


def review_packet(task_id, prompt_chars, output, diff=None,
                  tool_cards=None, gate=None):
    """Packet pré-gerado pra review spec+qualidade em passada única.

    O revisor (DeepSeek juiz ou Hella) lê isto em vez de reler tudo:
    arquivos tocados, prova, ferramentas, riscos e o checklist fechado.
    Nunca inclui o prompt inteiro nem segredo.
    """
    files = changed_files(diff)
    gate = gate or verification_gate(output, diff)
    risks = []
    if gate["status"] == "blocked":
        risks.append("sem prova fresca com diff presente")
    if gate.get("coberturaIncompleta") or cobertura_incompleta(diff):
        risks.append("diff com cobertura incompleta (truncado/link de "
                     "dir não auditado/sem acesso): escopo real pode "
                     "ser maior que o diff mostrado")
    if gate.get("sddRequired"):
        risks.append("acima do limiar SDD (>3 arquivos ou risco alto): "
                     "review spec+qualidade obrigatória")
    if any(re.search(r"(?i)(token|secret|credential|\.env|senha)", f)
           for f in files):
        risks.append("arquivo com cara de segredo no diff: conferir resíduo")
    return {
        "taskId": task_id,
        "promptChars": prompt_chars,
        "changedFiles": files[:20],
        "changedCount": len(files),
        "evidence": gate.get("evidence", []),
        "verification": gate.get("status"),
        "toolCards": [{"tool": c.get("tool"), "count": c.get("count")}
                      for c in (tool_cards or [])][:10],
        "risks": risks,
        "checklist": [
            "spec: entregou o que o brief pediu, sem escopo extra?",
            "qualidade: prova fresca roda de novo e passa?",
            "resíduo: nenhum dado pessoal/segredo no diff ou na saída?",
            "lint: regra nova tem fixture e código atual limpo?",
        ],
        "reviewMode": ("passada-unica spec+qualidade"
                       if gate.get("sddRequired") else
                       "conferida curta (só gritante)"),
    }


def debugging_brief(sintoma, contexto=""):
    """Brief de systematic-debugging em 4 fases, sem fix prematuro."""
    return (
        "DEBUG SISTEMÁTICO — sem conserto antes de causa raiz.\n"
        f"Sintoma: {sintoma}\n"
        + (f"Contexto: {contexto}\n" if contexto else "")
        + "Fase 1 Reproduzir: comando/print/log que mostra o bug, "
          "com saída real.\n"
          "Fase 2 Isolar: menor caso que ainda quebra; o que mudou "
          "desde a última vez que funcionava.\n"
          "Fase 3 Hipótese: uma causa provável + teste que a refuta "
          "ou confirma (não três fixes de uma vez).\n"
          "Fase 4 Fix + prova: correção mínima, teste/lint que falha "
          "se voltar (erro vira lint), prova fresca na saída.\n"
          "Retorno: causa raiz em 1 linha + prova. Sem prova, não é "
          "'corrigido'."
    )


def plan_gate(steps):
    """Writing-plans destilado: passo sem path/verificação não despacha."""
    bad = []
    for i, step in enumerate(steps or [], 1):
        s = str(step)
        if "/" not in s and "." not in s:
            bad.append(f"passo {i} sem arquivo/path exato")
        if not re.search(r"(?i)(teste|prova|verific|lint|print|exit)", s):
            bad.append(f"passo {i} sem verificação declarada")
    return {"ok": not bad, "problems": bad}
