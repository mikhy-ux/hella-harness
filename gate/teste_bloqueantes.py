#!/usr/bin/env python3
"""BLOQUEANTES.md == lint.BLOCKING real (ids, motivos, teto 12) e a
fixture citada existe em teste-lint-erros.py.
Rodar: python3 gate/teste_bloqueantes.py  (exit 0 = PASS)"""
import importlib.util, os, re

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
spec = importlib.util.spec_from_file_location(
    "lint", os.path.join(RAIZ, "lint-erros.py"))
lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lint)

tabela = open(os.path.join(AQUI, "BLOQUEANTES.md"),
              encoding="utf-8").read()
linhas = re.findall(r"^\| `([^`]+)` \| ([^|]+) \| ([^|]+) \|$",
                    tabela, re.M)
assert len(linhas) == 12, linhas
assert {rid for rid, _, _ in linhas} == set(lint.BLOCKING), \
    ({rid for rid, _, _ in linhas} ^ set(lint.BLOCKING))
assert len(lint.BLOCKING) <= lint.TETO_BLOQUEANTES == 12
teste_lint = open(os.path.join(RAIZ, "teste-lint-erros.py"),
                  encoding="utf-8").read()
for rid, motivo, fixture in linhas:
    assert motivo.strip() == lint.BLOCKING[rid], (rid, motivo)
    assert re.search(r"estado|estrutura|ledger|seguran", motivo), rid
    familia = rid.split("-")[0]
    assert f'"{familia}"' in teste_lint or f"# {familia}" in teste_lint, \
        (rid, "fixture nao encontrada em teste-lint-erros.py")
    assert "teste-lint-erros.py" in fixture, (rid, fixture)
    print(f"PASS {rid}: motivo confere, fixture {familia} existe")
print("TOTAL PASS 12 bloqueantes == lint.BLOCKING, tabela fiel")
