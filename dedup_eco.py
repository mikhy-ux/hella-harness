#!/usr/bin/env python3
"""Reconciliação eco local x mensagem extraída (bug duplicada 2026-12-22).

Causa raiz: baseline de contagem capturado DEPOIS do envio — poll
rápido já tinha extraído a mensagem real, matches == baseline, o eco
pendente nunca reconciliava e era inserido ao lado da real (2 cópias
por 30s, até expirar; log 11:24:47 pendentes=1 -> 11:25:21 expirado).
Segunda fonte: UI appendMessage no ack + eco GTK no merged.

Regras:
- baseline() é capturado ANTES de enviar.
- Eco tem UMA fonte: o pending do GTK inserido no merged.
- Reconcilia quando matches > baseline, ou total user aumentou e o
  texto casa no rabo (janela virtualizada derrubou cópia antiga).
- Imagem sem texto reconcilia por total user + imagem no rabo.
- Eco não expira se assistente já respondeu depois do envio: a real
  existe, só a extração atrasou (lag real medido: 34s); expirar
  apagava a única cópia e a real chegava 1s depois (pisca/troca).
"""
PENDING_TTL = 90          # extração real já atrasou 34s; 30 expirava
PENDING_TTL_ANSWERED = 900


def norm_text(s):
    return " ".join(str(s or "").split()).strip().lower()


def baseline(messages, match_text):
    want = norm_text(match_text)
    return {
        "user_matches": sum(1 for m in messages
                            if m.get("role") == "user"
                            and norm_text(m.get("text")) == want),
        "user_total": sum(1 for m in messages if m.get("role") == "user"),
        "assistant_count": sum(1 for m in messages
                               if m.get("role") == "hella"),
    }


def _reconciled(messages, p):
    want = norm_text(p.get("match", p.get("text")))
    matches = sum(1 for m in messages
                  if m.get("role") == "user"
                  and norm_text(m.get("text")) == want)
    if want and matches > p.get("user_matches", 0):
        return True
    users = [m for m in messages if m.get("role") == "user"]
    if len(users) > p.get("user_total", 0):
        tail = users[-6:]
        if want and any(norm_text(m.get("text")) == want for m in tail):
            return True
        if p.get("has_image") and any(m.get("images") for m in tail):
            return True
        if not want and not p.get("has_image"):
            return True
    return False


def reconcile(messages, pending, now):
    """Retorna (remaining, expired, merged)."""
    assistant_now = sum(1 for m in messages if m.get("role") == "hella")
    remaining, expired = [], 0
    for p in pending:
        if _reconciled(messages, p):
            continue
        answered = assistant_now > p.get("assistant_count", 0)
        ttl = PENDING_TTL_ANSWERED if answered else PENDING_TTL
        if now - float(p.get("ts", now)) > ttl:
            expired += 1
            continue
        remaining.append(p)
    merged = [dict(m) for m in messages]
    for p in remaining:
        insert_at = len(merged)
        asst_seen = 0
        for idx, m in enumerate(merged):
            if m["role"] == "hella":
                asst_seen += 1
                if asst_seen > p.get("assistant_count", 0):
                    insert_at = idx
                    break
        merged.insert(insert_at, {"role": "user", "text": p["text"]})
    return remaining, expired, merged
