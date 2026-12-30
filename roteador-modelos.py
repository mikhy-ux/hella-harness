#!/usr/bin/env python3
"""Roteador determinístico de modelos p/ OpenCode (2026-12-21, código nosso).

Problema real: lista free gira toda semana (Zen trocou 3 modelos entre
30/11 e 18/12; OpenRouter aposentou Muse Ember :free em 17/12), privacidade
varia por modelo (stealth treina, NVIDIA loga/trial, DeepSeek/Hy4 zero
retention) e 429 num provider não pode virar retry cego queimando cota.
Este módulo decide a CADEIA (quem despacha é Hella/A2A; OpenCode não tem
fallback nativo entre providers) e emite fragmento opencode.json só com
{env:PLACEHOLDER} — chave nunca entra aqui, nunca no chat, nunca no git.

Uso: python3 roteador-modelos.py codigo [--sensivel] [--pago-ok]
     [--cooldown openrouter,nvidia] [--config]
Sem rede, sem sudo, sem instalar nada. Catálogo datado: reverificar com
`opencode models` / console do provider antes de cadastrar (vale o console).
"""
import argparse, json, sys
from datetime import datetime, timezone

VERIFICADO = "2026-12-21"
# Cadastro confirmado no notebook em 2026-12-22 (só nomes, via
# `opencode models` + `opencode auth list`; nenhuma chave lida):
# auth stored só Nvidia; modelos listados só zen (opencode/*) e nvidia/*.
# OpenRouter/Gemini/Groq/ZAI-pago/DeepSeek-pago NÃO estão cadastrados —
# as entradas deles abaixo são pesquisa p/ cadastro futuro e ficam FORA
# da cadeia de despacho até serem cadastradas e reconfirmadas.
CONFIRMADO_CADASTRO = "2026-12-22"
PROVIDERS_CADASTRADOS = {"zen", "nvidia"}
# Observados em 2026-12-22 sem privacidade/contexto/papel verificados —
# fora da rota até verificar (não inventar metadado):
# opencode/iceman-free e os nvidia/* além do kimi-k3.1-pro (minimax-m3.1-flash,
# glm-5.3-flash, nemotron-3-ultra/lightning/super-vl diretos, qwen4-35b-a3b,
# step-5-preview, laguna-xs-2.1, inkling-2-mini/small, etc.).
# privacidade: zero=zero-retention/sem treino | ret30=retém 30d sem treino
# treina=pode treinar/melhorar modelo | trial=loga, só avaliação, sem confidencial
# host=depende do host atrás (OpenRouter: desligar training nas settings)
CATALOGO = [
 # id, provider, ctx, privacidade, custo, papéis, env, baseURL, nota limite
 ("opencode/deepseek-v4.1-flash-free","zen",200_000,"zero","free",
  ["codigo","geral","visao"],None,None,"limite diário não publicado; snapshot 1214"),
 ("opencode/hy4-flash-free","zen",1_048_576,"zero","free",
  ["codigo","geral","visao","longo"],None,None,"1M ctx; limite diário não publicado"),
 ("opencode/mimo-v2.6-flash-free","zen",200_000,"zero","free",
  ["codigo","visao"],None,None,"regra geral zero-retention (sem exceção listada)"),
 ("opencode/subq-savant-1.4-free","zen",4_000_000,"ret30","free",
  ["longo","geral"],None,None,"limite diário próprio; retido p/ abuso, sem treino"),
 ("opencode/muse-ember-1.1-free","zen",1_000_000,"ret30","free",
  ["codigo","visao","longo"],None,None,"só certas regiões; limite diário próprio"),
 ("opencode/flint-v1.1-free","zen",262_144,"treina","free",
  ["codigo"],None,None,"pode melhorar modelo, retém 30d — só código descartável"),
 ("opencode/big-pickle","zen",200_000,"treina","free",
  ["codigo","geral"],None,None,"stealth; default do OpenCode2 — NÃO é o mais privado"),
 ("opencode/nemotron-3.5-lightning-free","zen",262_144,"trial","free",
  ["pequeno","geral"],None,None,"NVIDIA loga; trial; bom p/ título/resumo"),
 ("opencode/nemotron-3.5-super-vl-free","zen",1_048_576,"trial","free",
  ["visao","longo"],None,None,"NVIDIA loga; trial; screenshot/doc"),
 ("recursive/flint-v1.1:free","openrouter",262_144,"host","free",
  ["codigo"],"OPENROUTER_API_KEY","https://openrouter.ai/api/v1","20 RPM; 50/dia (<US$10) ou 1000/dia"),
 ("z-ai/glm-5.3:free","openrouter",1_000_000,"host","free",
  ["codigo","longo"],"OPENROUTER_API_KEY","https://openrouter.ai/api/v1","entrou 17/12; idem cota"),
 ("prime-intellect/intellect-4:free","openrouter",1_000_000,"host","free",
  ["geral","longo"],"OPENROUTER_API_KEY","https://openrouter.ai/api/v1","entrou 20/12; reasoning sempre ligado"),
 ("nvidia/nemotron-3-ultra-550b-a55b:free","openrouter",1_000_000,"host","free",
  ["geral","longo"],"OPENROUTER_API_KEY","https://openrouter.ai/api/v1","pesado; p/ problema difícil"),
 ("google/gemma-4-31b-it:free","openrouter",256_000,"host","free",
  ["visao","geral"],"OPENROUTER_API_KEY","https://openrouter.ai/api/v1","host Google AI Studio"),
 ("nvidia/moonshotai/kimi-k3.1-pro","nvidia",1_048_576,"trial","free",
  ["codigo","longo"],"NVIDIA_API_KEY","https://integrate.api.nvidia.com/v1","auth stored confirmado 2026-12-22; ~40 RPM; ToS avaliação, loga"),
 ("gemini-3.5-flash-lite","gemini",1_000_000,"treina","free",
  ["codigo","visao","pequeno","longo"],"GEMINI_API_KEY",
  "https://generativelanguage.googleapis.com/v1beta/openai/","~500 RPD Flash-Lite; TREINA+revisão humana"),
 ("openai/gpt-oss-120b","groq",131_072,"zero","free",
  ["pequeno","geral"],"GROQ_API_KEY","https://api.groq.com/openai/v1",
  "rápido mas 8K TPM: tarefa curta, não loop de agente"),
 # pago barato (só entra com --pago-ok; preço oficial 13-15/12/2026)
 ("glm-5.3-flash","zai-pago",1_048_576,"host","US$0.15/0.50 por 1M in/out",
  ["codigo","visao","pequeno"],"ZAI_API_KEY",None,"cache US$0.03; conferir baseURL no console"),
 ("deepseek-flash","deepseek-pago",1_000_000,"host","US$0.15-0.30/0.60-1.20 por 1M",
  ["codigo","geral"],"DEEPSEEK_API_KEY",None,"fora de pico metade; cache hit US$0.003-0.006"),
]
PRIV_OK_SENSIVEL = {"zero"}          # sensível: só zero-retention, sem exceção
PRIV_OK_NORMAL = {"zero","ret30","host","trial","treina"}
# ordem de preferência dentro do papel: privacidade > volume > novidade
PESO_PRIV = {"zero":0,"ret30":1,"host":2,"trial":3,"treina":4}

def cadeia(papel="codigo", sensivel=False, pago_ok=False, cooldown=(),
           apenas_cadastrados=True):
    """Retorna lista ordenada de dicts; cooldown = providers descansando (429).
    Por padrão só provider cadastrado no notebook (CONFIRMADO_CADASTRO):
    despachar pra provider sem cadastro = erro + missão refeita.
    apenas_cadastrados=False expõe o catálogo de pesquisa inteiro."""
    ok = PRIV_OK_SENSIVEL if sensivel else PRIV_OK_NORMAL
    cand = []
    for (mid,prov,ctx,priv,custo,papeis,env,base,nota) in CATALOGO:
        if apenas_cadastrados and prov not in PROVIDERS_CADASTRADOS:
            continue
        if papel not in papeis or priv not in ok or prov in cooldown:
            continue
        if custo != "free" and not pago_ok:
            continue
        cand.append({"model":mid,"provider":prov,"context":ctx,
                     "privacidade":priv,"custo":custo,"env":env,
                     "baseURL":base,"nota":nota})
    # codigo: DeepSeek free é o operário provado; ctx maior não = melhor código
    pref = {"opencode/deepseek-v4.1-flash-free":0} if papel=="codigo" else {}
    cand.sort(key=lambda c:(c["custo"]!="free", PESO_PRIV[c["privacidade"]],
                            pref.get(c["model"],1), -c["context"]))
    return cand

def fragmento_config(papel="codigo", sensivel=False, pago_ok=False):
    """Fragmento opencode.json (1.x) da cadeia: só {env:...}, limit declarado
    (sem limit.context a compactação fica cega), small_model barato e
    compaction auto+prune. Tool-output velho é o maior ralo: prune protege
    o recente, sessão nova por missão continua sendo a regra nº1."""
    chain = cadeia(papel, sensivel, pago_ok)
    if not chain:
        raise ValueError("cadeia vazia: relaxar sensivel/cooldown ou pago-ok")
    providers = {}
    for c in chain:
        if c["provider"] in PROVIDERS_CADASTRADOS or not c["baseURL"]:
            continue  # zen/nvidia já cadastrados no OpenCode; não reconfigurar
        p = providers.setdefault(c["provider"]+"-free", {
            "npm":"@ai-sdk/openai-compatible","name":c["provider"]+" (free)",
            "options":{"baseURL":c["baseURL"],"apiKey":"{env:%s}"%c["env"]},
            "models":{}})
        p["models"][c["model"]] = {"name":c["model"],
            "limit":{"context":c["context"],"output":32768}}
    # small_model: nativo sem chave primeiro (título não pode 401 por env vazia)
    small = sorted(cadeia("pequeno", sensivel, pago_ok),
                   key=lambda c: c["provider"] != "zen")
    frag = {"$schema":"https://opencode.ai/config.json",
            "model":chain[0]["model"],
            "small_model":(small[0]["model"] if small else chain[0]["model"]),
            "compaction":{"auto":True,"prune":True,"reserved":20000},
            "provider":providers,
            "_cadeia_fallback":[c["model"] for c in chain],
            "_verificado":VERIFICADO,
            "_cadastro_confirmado":CONFIRMADO_CADASTRO}
    txt = json.dumps(frag)
    assert "sk-" not in txt and "{env:" in txt or not providers
    return frag

def em_cooldown(estado, agora=None):
    """estado: {provider: reset_iso}. 429 = descansar até o reset, não retry."""
    agora = agora or datetime.now(timezone.utc)
    out = []
    for prov, reset in (estado or {}).items():
        try:
            if datetime.fromisoformat(reset.replace("Z","+00:00")) > agora:
                out.append(prov)
        except ValueError:
            out.append(prov)  # reset ilegível: descansar é o lado seguro
    return out

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("papel", nargs="?", default="codigo",
                    choices=["codigo","geral","visao","pequeno","longo"])
    ap.add_argument("--sensivel", action="store_true")
    ap.add_argument("--pago-ok", action="store_true")
    ap.add_argument("--cooldown", default="", help="providers separados por vírgula")
    ap.add_argument("--config", action="store_true")
    a = ap.parse_args()
    cd = [x for x in a.cooldown.split(",") if x]
    if a.config:
        print(json.dumps(fragmento_config(a.papel,a.sensivel,a.pago_ok),
                         indent=2, ensure_ascii=False))
    else:
        for i,c in enumerate(cadeia(a.papel,a.sensivel,a.pago_ok,cd),1):
            print(f"{i}. {c['model']} [{c['privacidade']}/{c['custo']}] "
                  f"ctx={c['context']} — {c['nota']}")
