#!/usr/bin/env python3
"""Rodada 60: validar-card lia o Agent Card sem teto (json.load(resp))
e quebrava com AttributeError se o card nao fosse objeto."""
import importlib.util, io, json, pathlib, sys

AQUI = pathlib.Path(__file__).parent
spec = importlib.util.spec_from_file_location("validar_card", AQUI / "validar-card.py")
vc = importlib.util.module_from_spec(spec); spec.loader.exec_module(vc)

falhas = []
def check(nome, cond):
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond: falhas.append(nome)

def espera_erro(nome, bruto):
    try:
        vc.ler_card(io.BytesIO(bruto)); check(nome, False)
    except ValueError:
        check(nome, True)

espera_erro("gigante recusado", json.dumps({"name": "x" * (vc.MAX_CARD_BYTES + 10)}).encode())
espera_erro("lista recusada sem crash", b"[1,2]")
espera_erro("json quebrado recusado", b"{quebrado")
espera_erro("nao-utf8 recusado", b"\xff\xfe{}")
card = vc.ler_card(io.BytesIO(json.dumps({"name": "Hella"}).encode()))
check("normal le", card == {"name": "Hella"})

ids, erros = vc.validar({"capabilities": "x", "securitySchemes": [],
                         "skills": [{"id": 1}, "solto"]})
check("tipos errados viram erro nomeado, sem crash",
      any("streaming" in e for e in erros)
      and any("bearerAuth" in e for e in erros)
      and any("skill sem id" in e for e in erros) and ids == [])
ids, erros = vc.validar({})
check("vazio lista campos ausentes", len(erros) >= 9 and ids == [])

fonte = "\n".join(l for l in (AQUI / "validar-card.py").read_text().splitlines()
                  if not l.lstrip().startswith("#"))
check("regressao fonte sem json.load(resp)", "json.load(" not in fonte)

print(f"{'FALHOU' if falhas else 'OK'}: {8 - len(falhas)}/8")
sys.exit(1 if falhas else 0)
