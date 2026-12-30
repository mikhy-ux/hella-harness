#!/usr/bin/env python3
"""Prova do gate destilado do Superpowers (código nosso)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from verificacao_missao import (verification_gate, review_packet,
                                debugging_brief, plan_gate, needs_sdd)

diff = {"added": [], "removed": [], "changed": ["hella.py"],
        "counts": {"added": 0, "removed": 0, "changed": 1}}

# 1. Mexeu em arquivo, só afirmou "pronto" -> bloqueia.
g = verification_gate("Pronto, corrigido e funcionando!", diff)
assert g["status"] == "blocked" and g["claimWithoutProof"], g
print("PASS 1 claim sem prova com diff bloqueia")

# 2. Mexeu e mostrou prova fresca -> verifica.
g = verification_gate("Corrigido.\nProva: teste-dedup 7/7 PASS, lint 0 falha(s)", diff)
assert g["status"] == "verified" and g["evidence"], g
print("PASS 2 prova fresca verifica")

# 3. Só texto, sem diff, sem prova -> fecha marcado não-verificado.
g = verification_gate("Resumo: o farm está rodando.", None)
assert g["status"] == "unverified_text", g
print("PASS 3 texto sem prova não vira fato provado")

# 4. Limiar SDD: >3 arquivos ou risco alto.
assert needs_sdd(["a", "b", "c", "d"])
assert needs_sdd(["a.py"], "mexer no farm com sudo")
assert not needs_sdd(["a.py"], "ajustar texto do botão")
print("PASS 4 limiar SDD >3 arquivos/risco")

# 5. Review packet: checklist, riscos, sem prompt inteiro.
p = review_packet("t1", 500, "feito", diff, [{"tool": "bash", "count": 3}])
assert p["verification"] == "blocked" and p["risks"] and len(p["checklist"]) == 4, p
assert "prompt" not in p
print("PASS 5 review packet passada única sem prompt")

# 6. Debugging brief: 4 fases, sem fix antes de causa.
b = debugging_brief("mensagem duplicada")
for fase in ("Reproduzir", "Isolar", "Hipótese", "Fix + prova"):
    assert fase in b, fase
print("PASS 6 debugging 4 fases")

# 7. Plan gate: passo vago reprova, passo com path+verificação passa.
assert not plan_gate(["arrumar o negócio"])["ok"]
assert plan_gate(["editar hella-app/hella.py e rodar teste de prova"])["ok"]
print("PASS 7 plan gate path+verificação")

# 8. Rodada 76: evidencia zero/negada nao e prova ("0 pass, 12 fail"
# fechava verified; "prova: nenhuma" idem).
for saida in ("teste: 0 pass, 12 fail", "Prova: nenhuma",
              "testes nao ok", "suite: 10 pass, 2 fail"):
    g = verification_gate("Feito.\n" + saida, diff)
    assert g["status"] == "blocked" and not g["evidence"], (saida, g)
g = verification_gate("Feito.\nteste: 10 pass, 0 fail", diff)
assert g["status"] == "verified", g
print("PASS 8 evidencia zero/negada nao verifica")

# 9. Rodada 76: diff cego declarado nao fecha verified nem claim sem
# prova; com prova vira verified_partial_coverage + risco no packet.
cego = {"added": [], "removed": [], "changed": [],
        "counts": {"added": 0, "removed": 0, "changed": 0},
        "truncado": True, "coberturaIncompleta": True}
g = verification_gate("Pronto, corrigido", cego)
assert g["status"] == "blocked" and g["coberturaIncompleta"], g
parcial = dict(cego, changed=["x.py"],
               counts={"added": 0, "removed": 0, "changed": 1})
g = verification_gate("Feito.\nteste: 10 pass exit code = 0", parcial)
assert g["status"] == "verified_partial_coverage", g
assert g["sddRequired"], g
p = review_packet("t2", 10, "Feito.\nteste: 10 pass", parcial)
assert any("cobertura incompleta" in r for r in p["risks"]), p
g = verification_gate("Resumo qualquer.", cego)
assert g["status"] == "unverified_text" and g["coberturaIncompleta"], g
print("PASS 9 diff cego nao infla rotulo nem fecha claim sem prova")

print("TOTAL PASS 9 gate/review/debugging/plan")
