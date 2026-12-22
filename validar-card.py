#!/usr/bin/env python3
"""Validador local do Agent Card (§8.6): campos, capabilities x métodos,
skills do card x pastas reais em ~/.agents/skills, sem segredos."""
import json, os, sys, urllib.request

SKILL_DIRS = {"missao-codigo": "hella-missao-opencode",
              "auditoria-codigo": "hella-auditoria-codigo",
              "critica-projeto": "hella-critica-projeto"}

def main():
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open("http://127.0.0.1:8317/.well-known/agent-card.json",
                     timeout=5) as resp:
        assert resp.status == 200
        card = json.load(resp)
    errors = []
    for field in ("name", "description", "version", "supportedInterfaces",
                  "capabilities", "defaultInputModes", "defaultOutputModes",
                  "securitySchemes", "skills"):
        if not card.get(field):
            errors.append(f"campo ausente: {field}")
    if card.get("capabilities", {}).get("streaming") is not True:
        errors.append("capabilities.streaming deveria ser true (SSE no ar)")
    if "bearerAuth" not in card.get("securitySchemes", {}):
        errors.append("securitySchemes.bearerAuth ausente")
    ids = [s["id"] for s in card.get("skills", [])]
    for sid in ids:
        folder = SKILL_DIRS.get(sid)
        if not folder:
            errors.append(f"skill do card sem pasta mapeada: {sid}")
        elif not os.path.isfile(os.path.expanduser(
                f"~/.agents/skills/{folder}/SKILL.md")):
            errors.append(f"SKILL.md ausente: {folder}")
    blob = json.dumps(card).lower()
    for bad in ("a2a-token", "bearer <", "/home/"):
        if bad in blob:
            errors.append(f"possível segredo/caminho sensível no card: {bad}")
    models = (card.get("metadata", {}).get("x-hella", {})
              .get("models", []))
    print(f"card: {card.get('name')} v{card.get('version')} "
          f"skills={ids} models={models}")
    if errors:
        print("INVÁLIDO:"); [print(" -", e) for e in errors]
        return 1
    print("card VÁLIDO")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
