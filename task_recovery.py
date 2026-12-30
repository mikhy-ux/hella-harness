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
TERMINAL_STATES = ("completed", "failed", "canceled", "rejected")
META_FIELDS = ("permission", "compact", "snapshot", "diff",
               "tool_cards", "terminal", "verification", "review_packet")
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
        "caller": task.get("caller"),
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


def compact_records(records, max_terminal=200):
    """Último registro por id, sem perder tarefa viva (rodada 25).

    A rotação cega do a2a-tasks.jsonl (>5 MB -> .1, sobrescrevendo o .1
    anterior) apagava o único checkpoint de tarefa input-required/
    working antiga: no restart ela sumia em silêncio, quebrando a
    promessa Q5 de sobreviver aguardando humano. Compactar em vez de
    rodar: mantém TODA tarefa não-terminal (estado desconhecido conta
    como viva, fail-safe) + as `max_terminal` terminais mais recentes,
    na ordem da última ocorrência de cada id.
    """
    last = {}
    for i, rec in enumerate(records):
        if isinstance(rec, dict) and rec.get("id"):
            last[rec["id"]] = (i, rec)
    ordered = sorted(last.values(), key=lambda par: par[0])
    terminal = [par for par in ordered
                if par[1].get("state") in TERMINAL_STATES]
    drop = {id(rec) for _, rec in terminal[:-max_terminal]} \
        if max_terminal > 0 else {id(rec) for _, rec in terminal}
    return [rec for _, rec in ordered if id(rec) not in drop]
