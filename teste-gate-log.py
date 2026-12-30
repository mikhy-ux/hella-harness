#!/usr/bin/env python3
"""Prova do gate_log: escrita valida, recusa sem gravar, taxa honesta.
Rodar: python3 teste-gate-log.py"""
import json, os, tempfile
import gate_log as g

tmp = tempfile.mkdtemp()
arq = os.path.join(tmp, "metricas-gate.jsonl")

def reg(**kw):
    base = {"sessao_id": "s1", "tarefa_id": "t1"}
    return g.registrar(arq, {**base, **kw})

# 1. conclusao aprovada SEM prova: recusada e nao grava
erros = reg(tipo="conclusao_aprovada")
assert erros and not os.path.exists(arq), erros
print("PASS conclusao sem prova recusada sem gravar:", erros[0])

# 2. segredo/prompt e tipo desconhecido recusados
assert reg(tipo="bloqueio_lint", regra="E37", token="x")
assert reg(tipo="inventado", detalhe="x")
assert reg(tipo="bloqueio_lint", detalhe="chave sk-abcdefghijklmnop1234")
assert not os.path.exists(arq)
print("PASS segredo/tipo desconhecido recusados")

# 3. fluxo honesto: 2 aprovadas, 1 parcial, 1 correcao sobre aprovada,
#    1 reprovacao na MESMA tarefa (dedup), 1 bloqueio (prevencao)
assert not reg(tipo="conclusao_aprovada", prova_tipo="teste",
               prova_ref="teste-gate-log.py exit 0")
assert not reg(tipo="conclusao_aprovada", tarefa_id="t2",
               prova_tipo="screenshot", prova_ref="print.png")
assert not reg(tipo="conclusao_parcial", tarefa_id="t3",
               detalhe="falta tela dele")
assert not reg(tipo="correcao_dono", detalhe="rotulo maior que prova")
assert not reg(tipo="reprovacao_juiz", regra="E37", detalhe="sem prova")
assert not reg(tipo="bloqueio_lint", tarefa_id="t4", regra="E42")
assert not reg(tipo="correcao_dono", tarefa_id="t3",
               detalhe="corrigiu o parcial (nao e falsa conclusao)")
evs, erros = g.ler(arq)
assert not erros, erros
r = g.resumo(evs)
assert r["tarefas_conclusao_aprovada"] == 2, r
assert r["tarefas_falsa_conclusao"] == 1, r  # dedup + parcial fora
assert r["taxa_falsa_conclusao"] == 0.5, r
print("PASS taxa 1/2=0.5 com dedup, parcial e bloqueio fora:", r)

# 4. sem denominador: taxa None, nunca 0 inventado
r0 = g.resumo([{"tipo": "bloqueio_lint", "data": "2026-12-23"}])
assert r0["taxa_falsa_conclusao"] is None and r0["legados"] == 1, r0
print("PASS sem aprovada taxa=None (legado contado a parte)")

# 5. linha corrompida aparece como erro com numero, nao some
with open(arq, "a") as f:
    f.write("{quebrado\n")
evs, erros = g.ler(arq)
assert any("linha 8" in e for e in erros), erros
print("PASS linha corrompida reportada:", erros)

# 6. arquivo real atual valida (legados aceitos)
evs, erros = g.ler(g.DEFAULT)
assert not erros, erros
print(f"PASS metricas-gate.jsonl real: {len(evs)} eventos, "
      f"resumo={g.resumo(evs)}")
print("TOTAL PASS gate_log (6 checks)")
