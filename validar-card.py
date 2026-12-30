#!/usr/bin/env python3
"""Validador local do Agent Card (§8.6): campos, capabilities x métodos,
skills do card x pastas reais em ~/.agents/skills, sem segredos."""
import json, os, sys, urllib.request

SKILL_DIRS = {"missao-codigo": "hella-missao-opencode",
              "auditoria-codigo": "hella-auditoria-codigo",
              "critica-projeto": "hella-critica-projeto"}

# Rodada 60: json.load(resp) sem teto — resposta gigante do A2A (bug/
# comprometido) estourava a RAM do validador, e card nao-objeto (lista)
# quebrava com AttributeError em vez de INVALIDO nomeado. Card real tem
# poucos KiB; teto 256 KiB, acima/nao-objeto = erro nomeado, sem parcial.
MAX_CARD_BYTES = 256 * 1024


def ler_card(resp):
    bruto = resp.read(MAX_CARD_BYTES + 1)
    if len(bruto) > MAX_CARD_BYTES:
        raise ValueError(f"card acima do teto de {MAX_CARD_BYTES} bytes")
    card = json.loads(bruto.decode("utf-8"))
    if not isinstance(card, dict):
        raise ValueError("card nao e um objeto JSON")
    return card


def validar(card):
    errors = []
    for field in ("name", "description", "version", "supportedInterfaces",
                  "capabilities", "defaultInputModes", "defaultOutputModes",
                  "securitySchemes", "skills"):
        if not card.get(field):
            errors.append(f"campo ausente: {field}")
    caps = card.get("capabilities")
    if not isinstance(caps, dict) or caps.get("streaming") is not True:
        errors.append("capabilities.streaming deveria ser true (SSE no ar)")
    schemes = card.get("securitySchemes")
    if not isinstance(schemes, dict) or "bearerAuth" not in schemes:
        errors.append("securitySchemes.bearerAuth ausente")
    skills = card.get("skills")
    ids = [s["id"] for s in skills
           if isinstance(s, dict) and isinstance(s.get("id"), str)] \
        if isinstance(skills, list) else []
    if isinstance(skills, list) and len(ids) != len(skills):
        errors.append("skill sem id valido no card")
    for sid in ids:
        folder = SKILL_DIRS.get(sid)
        if not folder:
            errors.append(f"skill do card sem pasta mapeada: {sid}")
        elif not os.path.isfile(os.path.expanduser(
                f"~/.agents/skills/{folder}/SKILL.md")):
            errors.append(f"SKILL.md ausente: {folder}")
    blob = json.dumps(card).lower()
    for bad in ("a2a-token", "bearer <", "/home/usuario/.config"):
        if bad in blob:
            errors.append(f"possível segredo/caminho sensível no card: {bad}")
    return ids, errors


def main():
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open("http://127.0.0.1:8317/.well-known/agent-card.json",
                         timeout=5) as resp:
            assert resp.status == 200
            card = ler_card(resp)
    except (ValueError, UnicodeDecodeError) as e:
        print(f"INVALIDO: {e}")
        return 1
    ids, errors = validar(card)
    meta = card.get("metadata")
    xhella = meta.get("x-hella") if isinstance(meta, dict) else None
    models = xhella.get("models", []) if isinstance(xhella, dict) else []
    print(f"card: {card.get('name')} v{card.get('version')} "
          f"skills={ids} models={models}")
    if errors:
        print("INVÁLIDO:"); [print(" -", e) for e in errors]
        return 1
    print("card VÁLIDO")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
