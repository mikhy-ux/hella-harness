#!/usr/bin/env python3
"""Checkpoint/recuperação de tarefa A2A (Q5, código nosso, stdlib).

Padrões (ideia, sem código de terceiro): task store persistido do SDK A2A
oficial, checkpoint/shadow do Cline, event log tipado local. Regras:
- checkpoint nunca guarda prompt nem chave com cara de segredo;
- submitted/working no boot = órfã de restart -> failed(recuperável),
  para ser persistida+ auditada UMA vez (idempotente no próximo boot);
- input-required/auth-required aguardam humano: sobrevivem, não são órfãs;
- metadados de observabilidade (permissão/compact/snapshot/diff/tool
  cards/terminal) sobrevivem ao restart, com teto de tamanho.
"""
import json

ORPHAN_STATES = ("submitted", "working")
META_FIELDS = ("permission", "compact", "snapshot", "diff",
               "tool_cards", "terminal")
_SECRET = ("token", "secret", "password", "senha", "credential", "api_key")


def _bounded(value, limit=8000):
    """Cópia JSON-segura, sem segredo por nome de chave, com teto."""
    if isinstance(value, dict):
        return {k: _bounded(v, limit) for k, v in value.items()
                if not any(s in str(k).lower() for s in _SECRET)}
    if isinstance(value, (list, tuple)):
        return [_bounded(v, limit) for v in value[:100]]
    if isinstance(value, str):
        return value[:limit]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:limit]


def checkpoint_record(task):
    """Registro persistível da tarefa: estado + metadados, sem prompt."""
    rec = {
        "id": task["id"], "context_id": task.get("context_id"),
        "state": task["state"], "created": task.get("created"),
        "updated": task.get("updated"), "started": task.get("started"),
        "prompt_chars": task.get("prompt_chars"),
        "skill": task.get("skill"), "message_id": task.get("message_id"),
        "error": task.get("error", ""), "error_kind": task.get("error_kind"),
        "duration_sec": task.get("duration_sec"), "seq": task.get("seq"),
        "artifacts": _bounded(task.get("artifacts", [])),
        "history": [
            {"role": h.get("role"), "messageId": h.get("messageId"),
             "parts": [{"kind": "text",
                        "text": str(p.get("text", ""))[:1000]}
                       for p in h.get("parts", [])]}
            for h in task.get("history", [])[:4]],
    }
    for field in META_FIELDS:
        if task.get(field) is not None:
            rec[field] = _bounded(task[field])
    # Teto duro do registro: terminal/diff são os primeiros a encolher.
    if len(json.dumps(rec, ensure_ascii=False)) > 60000:
        rec.pop("terminal", None)
    if len(json.dumps(rec, ensure_ascii=False)) > 60000:
        rec["artifacts"] = []
    return rec


def recover_records(records, now_iso):
    """Último registro por id vence. Retorna (tasks, orphans).

    tasks: dict id->registro já recuperado; orphans: registros convertidos
    que o chamador deve persistir+auditar uma vez (próximo boot: 0 órfãs).
    """
    tasks = {}
    for rec in records:
        if isinstance(rec, dict) and rec.get("id"):
            tasks[rec["id"]] = dict(rec)
    orphans = []
    for rec in tasks.values():
        if rec.get("state") in ORPHAN_STATES:
            rec["state"] = "failed"
            rec["error"] = ("serviço A2A reiniciou durante a tarefa "
                            "(recuperável: reenvie no mesmo contextId)")
            rec["error_kind"] = "restart"
            rec["updated"] = now_iso
            rec["recovered_orphan"] = True
            orphans.append(rec)
    return tasks, orphans
