#!/usr/bin/env python3
"""Event log tipado local + inbox de missões (Q6, código nosso, stdlib).

Padrões roubados (ideia/vocabulário, nenhum código de terceiro):
- AG-UI 1.0 (MIT, CopilotKit): ciclo de vida tipado RUN_STARTED /
  RUN_FINISHED / RUN_ERROR, CUSTOM p/ pausa humana. Não adotamos SDK/React.
- OpenTelemetry GenAI conventions v0.1.0 (Apache-2.0, ainda Development —
  nomes podem mudar; por isso vão como campos gen_ai.* ao lado dos nossos,
  nunca como única chave): gen_ai.operation.name=invoke_agent.
- MCP 2026-07-28: input_required como resultado (não callback) — nosso
  input-required/auth-required já segue isso; aqui vira CUSTOM tipado.

Regras: evento NUNCA guarda prompt nem chave com cara de segredo
(validação falha fechada p/ escrita nova; leitura de log antigo normaliza
sem inventar campo). Auditoria nunca derruba o serviço: quem chama captura.
Uso somente leitura: python3 event_log.py [a2a-audit.jsonl] [--json]
"""
import hashlib, json, os, statistics, sys
from collections import Counter

SCHEMA = 1
# audit event/state -> (tipo AG-UI, fase nossa)
TYPES = {
    "submitted": ("RUN_STARTED", "submitted"),
    "working": ("STEP_STARTED", "working"),
    "completed": ("RUN_FINISHED", "completed"),
    "canceled": ("RUN_FINISHED", "canceled"),
    "failed": ("RUN_ERROR", "failed"),
    "rejected": ("RUN_ERROR", "rejected"),
    "input-required": ("CUSTOM", "input-required"),
    "auth-required": ("CUSTOM", "auth-required"),
    "recovered-orphan": ("RUN_ERROR", "recovered-orphan"),
}
TERMINAL = ("completed", "failed", "canceled", "rejected")
AWAITING = ("input-required", "auth-required")
_FORBIDDEN = ("prompt", "token", "secret", "password", "senha",
              "credential", "authorization", "cookie")
_ALLOWED = {"schemaVersion", "type", "phase", "ts", "taskId", "contextId",
            "skill", "event", "state", "errorKind", "permission",
            "compact", "promptChars", "durationSec", "traceId",
            "gen_ai.operation.name", "gen_ai.agent.name"}


def _trace_id(task):
    seed = str(task.get("context_id") or task.get("contextId")
               or task.get("id") or task.get("taskId") or "")
    return hashlib.sha256(seed.encode()).hexdigest()[:32] if seed else None


def validate_event(ev):
    """Lista de erros; vazia = válido. Falha fechada em segredo/prompt."""
    if not isinstance(ev, dict):
        return ["evento não é objeto"]
    errs = []
    for k in ev:
        lk = str(k).lower()
        if k not in _ALLOWED:
            errs.append(f"campo fora do schema: {k}")
        if any(f in lk for f in _FORBIDDEN) and k != "promptChars":
            errs.append(f"campo proibido: {k}")
    if ev.get("schemaVersion") != SCHEMA:
        errs.append("schemaVersion != 1")
    if ev.get("type") not in {t for t, _ in TYPES.values()}:
        errs.append(f"type desconhecido: {ev.get('type')!r}")
    if ev.get("phase") not in {p for _, p in TYPES.values()}:
        errs.append(f"phase desconhecida: {ev.get('phase')!r}")
    if not ev.get("taskId"):
        errs.append("sem taskId")
    return errs


def make_event(task, event, ts):
    """Evento tipado a partir da tarefa. Levanta ValueError se inválido
    (o chamador decide; _audit captura e não derruba o serviço).
    Mantém event/state legados p/ leitores antigos."""
    # Estrito: evento desconhecido NÃO cai no state (mal-tipava em
    # silêncio — erro pego pelo teste); quem chama passa evento conhecido.
    if event not in TYPES:
        raise ValueError(f"evento sem tipo conhecido: {event!r}")
    phase = event
    agui, phase = TYPES[phase]
    ev = {
        "schemaVersion": SCHEMA, "type": agui, "phase": phase, "ts": ts,
        "taskId": task.get("id") or task.get("taskId"),
        "contextId": task.get("context_id") or task.get("contextId"),
        "skill": task.get("skill"), "event": event,
        "state": task.get("state"), "errorKind": task.get("error_kind"),
        "permission": _verdict(task.get("permission")),
        "compact": _tier(task.get("compact")),
        "promptChars": task.get("prompt_chars"),
        "durationSec": task.get("duration_sec"),
        "traceId": _trace_id(task),
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.agent.name": "hella-a2a-opencode",
    }
    errs = validate_event(ev)
    if errs:
        raise ValueError("; ".join(errs))
    return ev


def _verdict(p):
    return p.get("verdict") if isinstance(p, dict) else p


def _tier(c):
    return c.get("tier") if isinstance(c, dict) else c


def normalize(rec):
    """Log antigo (sem type) -> evento tipado, ou None se ilegível.
    Não inventa: campo ausente continua ausente/None."""
    if not isinstance(rec, dict) or not rec.get("taskId"):
        return None
    if rec.get("type") and not validate_event(rec):
        return rec
    phase = rec.get("event") if rec.get("event") in TYPES else rec.get("state")
    if phase not in TYPES:
        return None
    agui, phase = TYPES[phase]
    ev = dict(rec)
    ev.update(schemaVersion=SCHEMA, type=agui, phase=phase,
              traceId=rec.get("traceId") or _trace_id(rec),
              **{"gen_ai.operation.name": "invoke_agent",
                 "gen_ai.agent.name": "hella-a2a-opencode"})
    ev["permission"] = _verdict(ev.get("permission"))
    ev["compact"] = _tier(ev.get("compact"))
    ev = {k: v for k, v in ev.items() if k in _ALLOWED}
    return ev if not validate_event(ev) else None


# Rodada 62: leitura do audit linha a linha sem teto -- FIFO travava
# pra sempre (timeout 124 provado) e linha gigante era carregada
# inteira. Evento de auditoria real tem poucos KiB; tetos declarados.
LINHA_MAX_BYTES = 64 * 1024
TOTAL_MAX_BYTES = 64 * 1024 * 1024


def ler_registros(path):
    """(records, descartadas, erro|None) do audit JSONL sob teto.

    Linha acima do teto/quebrada conta em descartadas (nunca some em
    silencio); arquivo especial/acima do teto total volta erro com o
    parcial declarado. Ausente = vazio sem erro (inbox nova).
    """
    from leitura_limitada import iter_linhas_limitado
    records, descartadas = [], 0
    if not os.path.exists(path):
        return records, descartadas, None
    try:
        for _n, cru in iter_linhas_limitado(path, LINHA_MAX_BYTES,
                                            TOTAL_MAX_BYTES):
            if cru is None:
                descartadas += 1
                continue
            if not cru.strip():
                continue
            try:
                records.append(json.loads(cru.decode("utf-8")))
            except (UnicodeDecodeError, ValueError):
                descartadas += 1  # linha truncada de crash, contada
    except (OSError, ValueError) as e:
        return records, descartadas, str(e)
    return records, descartadas, None


def summarize(records, descartadas=0):
    """Inbox de missões: último evento por tarefa vence."""
    events = [e for e in (normalize(r) for r in records) if e]
    latest = {}
    for e in events:
        latest[e["taskId"]] = e
    tasks = list(latest.values())
    durations = [t["durationSec"] for t in tasks
                 if isinstance(t.get("durationSec"), (int, float))]
    return {
        "events": len(events), "tasks": len(tasks),
        "discardedLines": descartadas,
        "byPhase": dict(Counter(t["phase"] for t in tasks)),
        "byErrorKind": dict(Counter(t["errorKind"] for t in tasks
                                    if t.get("errorKind"))),
        "awaitingHuman": [t["taskId"] for t in tasks
                          if t["phase"] in AWAITING],
        "recoveredOrphans": sum(1 for e in events
                                if e["phase"] == "recovered-orphan"),
        "quotaFailures": sum(1 for t in tasks
                             if t.get("errorKind") == "quota"),
        "medianDurationSec": (round(statistics.median(durations), 1)
                              if durations else None),
        "recent": [{"taskId": t["taskId"], "phase": t["phase"],
                    "skill": t.get("skill"), "errorKind": t.get("errorKind"),
                    "durationSec": t.get("durationSec"), "ts": t.get("ts")}
                   for t in tasks[-10:]],
    }


def main(argv):
    path = next((a for a in argv[1:] if not a.startswith("--")),
                os.path.expanduser(
                    "~/.local/state/hella-app/a2a-audit.jsonl"))
    records, descartadas, erro = ler_registros(path)
    s = summarize(records, descartadas)
    if erro:
        s["erroLeitura"] = erro
    if "--json" in argv:
        print(json.dumps(s, ensure_ascii=False, indent=2))
    else:
        print(f"inbox: {s['tasks']} tarefa(s), {s['events']} evento(s) "
              f"({path})")
        print(f"  fases: {s['byPhase'] or '{}'}  erros: "
              f"{s['byErrorKind'] or '{}'}")
        print(f"  aguardando humano: {s['awaitingHuman'] or 'nenhuma'}; "
              f"órfãs recuperadas: {s['recoveredOrphans']}; "
              f"quota: {s['quotaFailures']}; "
              f"duração mediana: {s['medianDurationSec']}s")
        for r in s["recent"]:
            print(f"  {r['ts']} {r['phase']:<16} {r['skill']} "
                  f"{r['errorKind'] or ''} {r['durationSec']}s {r['taskId']}")
        if descartadas:
            print(f"  AVISO: {descartadas} linha(s) descartada(s) "
                  "(quebrada ou acima do teto)")
        if erro:
            print(f"  ERRO de leitura (inbox parcial): {erro}")
    return 1 if erro else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
