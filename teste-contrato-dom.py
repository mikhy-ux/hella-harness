#!/usr/bin/env python3
"""Teste headless do contrato do DOM da ponte (Q1) — NÃO toca o app em uso.

1) Confere que cada seletor do inventário continua presente em hella.py
   (se alguém renomear/remover, o teste quebra antes do deploy).
2) Exercita o desenho do alarme 'ponte degradada: X' com payloads
   sintéticos de poll, incluindo o ponto cego atual: se
   [data-message-item] for renomeado, rawItems vira 0 e a condição
   atual (raw>0 e msgs==0) nunca dispara.
Rodar: python3 teste-contrato-dom.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "hella.py"), encoding="utf-8").read()

# Inventário: (nome, trecho que precisa existir em hella.py)
CONTRATO = [
    ("composer", "'textarea, [contenteditable=\"true\"], [contenteditable=\"\"]'"),
    ("login-inputs", "'input[type=\"password\"], input[type=\"email\"], input[type=\"tel\"]'"),
    ("log-mensagens", "'[role=\"log\"][aria-label*=\"Mensagens\" i]'"),
    ("log-fallback", "document.querySelectorAll('[role=\"log\"]')"),
    ("message-item", "'[data-message-item=\"true\"]'"),
    ("message-role", "data-message-role"),
    ("bubble-usuario", "'.hatch-chat-groupable-bubble'"),
    ("body-assistente", "'[data-hatch-assistant-message-body=\"true\"]'"),
    ("surrogate", "'[data-message-accessibility-surrogate]'"),
    ("message-id", "data-message-id"),
    ("thread-row", "'[data-testid=\"hatch-thread-row\"]'"),
    ("typing-aria-busy", "'[aria-busy=\"true\"]'"),
    ("status-panel-exclusao", "hatch-status-panel-sliding-surface"),
    ("send-label", "/enviar|send|submit/i"),
    ("attach-preview", "'img[src^=\"blob:\"], [data-testid*=\"attach\" i], [class*=\"attach\" i]'"),
    ("file-input", "'input[type=\"file\"]'"),
    ("voz-label", "/^(ligar|call)\\b/i"),
    ("observer", "MutationObserver"),
    ("alarme-atual", "_set_bridge_warning"),
    ("probes-js", "emptyConversation"),
    ("probes-payload", "probes: probes"),
    ("alarme-q1", "PonteDegradada"),
    ("banner-ui", "window.setBridgeHealth"),
]

falhas = []


def check(nome, cond, detalhe=""):
    print(f"{'PASS' if cond else 'FAIL'}  {nome}" + (f" — {detalhe}" if detalhe else ""))
    if not cond:
        falhas.append(nome)


for nome, trecho in CONTRATO:
    check(f"seletor presente: {nome}", trecho in SRC)

# --- alarme REAL de produção (bridge_health.py, sem GTK) ---
sys.path.insert(0, HERE)
from bridge_health import PonteDegradada  # noqa: E402


def payload(state="ready", msgs=34, threads=5, send=1, voz=1,
            vazia=False, composer=1):
    return {"state": state,
            "messages": [{"role": "hella", "text": "x"}] * msgs,
            "probes": {"composer": composer, "log": 1, "items": msgs,
                       "roles": msgs, "textBodies": msgs,
                       "threads": threads, "sendButton": send,
                       "fileInputs": 0, "voiceButton": voz, "composerText": 5,
                       "emptyConversation": vazia}}


class Alarme:
    """Adaptador: mesma interface do protótipo, código de produção."""
    def __init__(self):
        self._p = PonteDegradada()
        self.log = []
    def ciclo(self, p):
        deg, ev = self._p.ciclo(p)
        self.log += ev
        return deg


def alarme_atual(p):
    """Condição de hoje em hella.py: rawItems>0 e mensagens==0, 3 ciclos."""
    return p.get("rawItems", 0) > 0 and p.get("messages", 0) == 0


saudavel = payload()
# data-message-item renomeado: items/msgs 0, conversa existente (não vazia)
renomeado = payload(msgs=0)
renomeado["rawItems"] = 0
nova_vazia = payload(msgs=0, vazia=True)
sem_threads = payload(msgs=3, threads=0)
sem_enviar = payload(send=0)
sem_voz = payload(voz=0)

a = Alarme()
check("saudavel nao alarma", all(a.ciclo(saudavel) == [] for _ in range(5)))
check("ponto cego antigo fechado (condicao velha nao disparava)",
      not alarme_atual({"rawItems": 0, "messages": 0}))
a = Alarme()
res = [a.ciclo(renomeado) for _ in range(3)]
check("desenho alarma mensagens apos 3 ciclos", res[-1] == ["mensagens"],
      a.log[-1] if a.log else "")
check("alarme deduplicado (1 log por episodio)",
      len([l for l in a.log if "degradada" in l]) == 1)
check("recuperacao limpa e loga", a.ciclo(saudavel) == []
      and any("recuperada" in l for l in a.log))
a = Alarme()
check("conversa nova vazia nao alarma",
      all(a.ciclo(nova_vazia) == [] for _ in range(5)))
a = Alarme()
res = [a.ciclo(sem_threads) for _ in range(3)]
check("threads sumindo alarma so conversas", res[-1] == ["conversas"])
a = Alarme()
check("login/loading nao alarma",
      all(a.ciclo({"state": "login"}) == [] for _ in range(5)))
a = Alarme()
res = [a.ciclo(sem_enviar) for _ in range(3)]
check("enviar sumindo alarma critico", res[-1] == ["enviar"]
      and a._p.critico_ativo)
a = Alarme()
res = [a.ciclo(sem_voz) for _ in range(3)]
check("voz sumindo alarma leve", res[-1] == ["voz"]
      and not a._p.critico_ativo)
a = Alarme()
check("2 ciclos nao alarma (limiar 3)",
      [a.ciclo(renomeado) for _ in range(2)][-1] == [])
a = Alarme()
vazio = payload(send=0); vazio["probes"]["composerText"] = 0
check("composer vazio sem botao enviar nao alarma",
      all(a.ciclo(vazio) == [] for _ in range(5)))
b = Alarme(); [b.ciclo(renomeado) for _ in range(3)]
check("banner nomeia probe", "mensagens" in b._p.texto_banner())

print(f"\n{len(CONTRATO) + 13 - len(falhas)}/{len(CONTRATO) + 13} PASS"
      + (f" — falhas: {falhas}" if falhas else ""))
sys.exit(1 if falhas else 0)
