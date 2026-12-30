#!/usr/bin/env python3
"""Teste dedup eco x extraída. Rodar: python3 teste-dedup-eco.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dedup_eco import baseline, reconcile

def U(t, **kw): return {"role": "user", "text": t, **kw}
def A(t): return {"role": "hella", "text": t}
def copies(merged, t):
    return sum(1 for m in merged if m["text"].strip().lower() == t)

base_msgs = [U("oi"), A("fala")]
# 1. baseline ANTES, real extraída rápido: 1 cópia (bug era 2)
b = baseline(base_msgs, "mensagem nova")
p = {"text": "mensagem nova", "match": "mensagem nova", "ts": 100, **b}
rem, exp, merged = reconcile(base_msgs + [U("mensagem nova")], [p], 101)
assert not rem and copies(merged, "mensagem nova") == 1, merged
print("PASS 1 real rapida reconcilia, 1 copia")

# 2. real ainda não extraída: eco é a única cópia, antes da resposta
rem, exp, merged = reconcile(base_msgs, [p], 105)
assert len(rem) == 1 and copies(merged, "mensagem nova") == 1
rem, exp, merged = reconcile(base_msgs + [A("resposta")], [p], 110)
assert [m["text"] for m in merged][-2:] == ["mensagem nova", "resposta"]
print("PASS 2 eco unico e posicionado antes da resposta")

# 3. lag real 34s + assistente respondeu: NÃO expira (log 11:24)
rem, exp, merged = reconcile(base_msgs + [A("resposta")], [p], 100 + 34)
assert len(rem) == 1 and exp == 0 and copies(merged, "mensagem nova") == 1
rem, exp, merged = reconcile(
    base_msgs + [U("mensagem nova"), A("resposta")], [p], 100 + 35)
assert not rem and copies(merged, "mensagem nova") == 1
print("PASS 3 lag 34s sem expirar, real chega e reconcilia")

# 4. texto idêntico já existia: eco soma, real soma, reconcilia
msgs = [U("oi"), A("fala"), U("oi"), A("de novo")]
b = baseline(msgs, "oi")
p2 = {"text": "oi", "match": "oi", "ts": 100, **b}
rem, exp, merged = reconcile(msgs, [p2], 101)
assert copies(merged, "oi") == 3  # 2 reais + eco aguardando
rem, exp, merged = reconcile(msgs + [U("oi")], [p2], 102)
assert not rem and copies(merged, "oi") == 3
print("PASS 4 repeticao legitima nao some nem duplica")

# 5. janela virtualizada derrubou cópia antiga: total+rabo reconcilia
msgs_v = [A("fala"), U("oi"), A("de novo")]  # 1o "oi" fora da janela
rem, exp, merged = reconcile(msgs_v + [U("oi")], [p2], 103)
# matches=2 == baseline 2, mas user_total 3>2? total aqui=2... janela
# menor: total nao aumenta; eco fica (1 copia a mais temporaria, sem
# apagar legitima) e expira so sem resposta apos TTL
assert copies(merged, "oi") >= 2
print("PASS 5 janela virtualizada nao apaga copia legitima")

# 6. imagem sem texto: display com selo, match vazio, reconcilia
b = baseline(base_msgs, "")
p3 = {"text": "[imagem anexada]", "match": "", "has_image": True,
      "ts": 100, **b}
rem, exp, merged = reconcile(base_msgs, [p3], 101)
assert copies(merged, "[imagem anexada]") == 1
rem, exp, merged = reconcile(
    base_msgs + [U("", images=[{"src": "data:image/png;base64,x"}])],
    [p3], 102)
assert not rem, rem
print("PASS 6 imagem sem texto reconcilia por total+imagem")

# 7. envio fantasma sem resposta nem extração: expira no TTL novo
rem, exp, merged = reconcile(base_msgs, [p], 100 + 91)
assert exp == 1 and not rem and copies(merged, "mensagem nova") == 0
print("PASS 7 fantasma expira (90s, nao 30s)")
print("TOTAL PASS 7 cenarios dedup eco")
