#!/usr/bin/env python3
"""Prova do roteador: privacidade, cooldown, placeholder, config.
Rodar: python3 teste-roteador-modelos.py"""
import importlib.util, json, os
spec = importlib.util.spec_from_file_location(
    "rot", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "roteador-modelos.py"))
rot = importlib.util.module_from_spec(spec); spec.loader.exec_module(rot)

# 1 sensível: só zero-retention (stealth/trial/treina/host fora)
c = rot.cadeia("codigo", sensivel=True)
assert c and all(x["privacidade"] == "zero" for x in c), c
assert not any("big-pickle" in x["model"] or "nvidia" in x["provider"]
               or "gemini" in x["provider"] for x in c)
print("PASS sensivel só zero-retention:", [x["model"] for x in c])

# 2 normal: free antes de pago; pago do catálogo de pesquisa só entra com
# pago_ok E fora do filtro de cadastrados (pago não cadastrado não despacha)
assert all(x["custo"] == "free" for x in rot.cadeia("codigo"))
assert all(x["custo"] == "free" for x in rot.cadeia("codigo", pago_ok=True))
assert any(x["custo"] != "free" for x in rot.cadeia(
    "codigo", pago_ok=True, apenas_cadastrados=False))
print("PASS pago fora sem cadastro; pesquisa com pago_ok+sem filtro")

# 3 cooldown 429: provider descansando sai da cadeia (sem retry cego)
c = rot.cadeia("codigo", cooldown=["zen"])
assert c and all(x["provider"] != "zen" for x in c)
assert rot.em_cooldown({"openrouter": "2999-01-01T00:00:00Z"}) == ["openrouter"]
assert rot.em_cooldown({"openrouter": "2000-01-01T00:00:00Z"}) == []
assert rot.em_cooldown({"x": "lixo"}) == ["x"]  # ilegível = descansa
print("PASS cooldown 429 tira provider e expira no reset")

# 4 config: só {env:PLACEHOLDER}, limit declarado, small_model, compaction
# Providers cadastrados (zen/nvidia) não são reconfigurados; provider sem
# cadastro (openrouter etc.) não entra no fragmento de despacho.
frag = rot.fragmento_config("codigo")
txt = json.dumps(frag)
assert "OPENROUTER_API_KEY" not in txt and "sk-" not in txt
assert frag["_cadastro_confirmado"] == rot.CONFIRMADO_CADASTRO
for p in frag["provider"].values():
    assert p["options"]["apiKey"].startswith("{env:")
    for m in p["models"].values():
        assert m["limit"]["context"] > 0 and m["limit"]["output"] > 0
assert frag["small_model"] and frag["compaction"]["prune"] is True
assert frag["model"] == frag["_cadeia_fallback"][0]
print("PASS config placeholder+limit+small_model+compaction, model=",
      frag["model"], "small=", frag["small_model"])

# 5 visão/pequeno têm cadeia própria (não cai no modelo de código à toa)
assert rot.cadeia("visao") and rot.cadeia("pequeno")
print("PASS papéis visao/pequeno; visao[0]=", rot.cadeia("visao")[0]["model"],
      "pequeno[0]=", rot.cadeia("pequeno")[0]["model"])

# 6 cadastro confirmado 2026-12-22: cadeia de despacho só zen+nvidia;
# fallback de código sem zen é o Kimi Nvidia cadastrado, nunca openrouter/
# gemini/groq (sem cadastro = erro + missão refeita)
for papel in ["codigo", "geral", "visao", "pequeno", "longo"]:
    assert all(x["provider"] in rot.PROVIDERS_CADASTRADOS
               for x in rot.cadeia(papel, pago_ok=True)), papel
c = rot.cadeia("codigo", cooldown=["zen"])
assert [x["model"] for x in c] == ["nvidia/moonshotai/kimi-k3.1-pro"], c
print("PASS só cadastrados na cadeia; fallback sem zen =", c[0]["model"])
print("TOTAL PASS 6 grupos")
