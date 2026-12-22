#!/usr/bin/env python3
"""Hella A2A — ponte A2A local (stdlib apenas) para o trabalhador OpenCode.

- Escuta SOMENTE em 127.0.0.1:8317 (nada em 0.0.0.0 / LAN / internet).
- Agent Card público em GET /.well-known/agent-card.json (sem auth).
- Todo o resto exige Authorization: Bearer <token> (arquivo local 600 em
  ~/.config/hella-app/a2a-token; comparacao em tempo constante).
- POST /a2a: JSON-RPC 2.0 (SendMessage / tasks/send / message/send,
  GetTask / tasks/get, CancelTask / tasks/cancel).
- Executa `opencode run -- <prompt>` via subprocess com lista de argumentos
  (sem shell), cwd ~/.local/share/hella-app, timeout maximo, 1 tarefa por vez
  (fila limitada), saida truncada como artefato de texto.
- Log em a2a.log sem token, sem headers e sem o texto do prompt.
"""
import hmac
import json
import os
import queue
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from compact_matrix import classify, compact
from mission_guard import snapshot, diff_summary, tool_cards, terminal_view, sandbox_env, sandbox_preexec, SANDBOX_DESIGN
from task_recovery import checkpoint_record, recover_records
from event_log import make_event

DATA_DIR = os.path.expanduser("~/.local/share/hella-app")
CONFIG_DIR = os.path.expanduser("~/.config/hella-app")
TOKEN_PATH = os.path.join(CONFIG_DIR, "a2a-token")
LOG_PATH = os.path.join(DATA_DIR, "a2a.log")

HOST = "127.0.0.1"
PORT = 8317
VERSION = "0.2.0"
MAX_BODY = 256 * 1024
MAX_PROMPT = 20000
MAX_OUTPUT = 60000
MAX_QUEUE = 8
MAX_TASKS_KEPT = 100
TASK_TIMEOUT = 900
TERMINAL_STATES = ("completed", "failed", "canceled", "rejected")

# ------------------------------------------- persistência/auditoria (§8.6)
STATE_DIR = os.path.expanduser("~/.local/state/hella-app")
TASKS_PATH = os.path.join(STATE_DIR, "a2a-tasks.jsonl")
AUDIT_PATH = os.path.join(STATE_DIR, "a2a-audit.jsonl")
JSONL_MAX_BYTES = 5 * 1024 * 1024
ALL_STATES = ("submitted", "working", "input-required", "auth-required",
              "completed", "failed", "canceled", "rejected")
# Estados em que o stream fecha (input/auth aguardam humano, sem processo).
STREAM_END_STATES = TERMINAL_STATES + ("input-required", "auth-required")


def _append_jsonl(path, obj):
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > JSONL_MAX_BYTES:
            os.replace(path, path + ".1")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 - auditoria nunca derruba o serviço
        pass


def _audit(task, event):
    # Evento tipado (AG-UI/OTel, event_log.py): sem prompt/segredo,
    # validado; falha de auditoria nunca derruba o serviço.
    try:
        _append_jsonl(AUDIT_PATH, make_event(task, event, _iso_now()))
    except Exception:  # noqa: BLE001
        pass


def _persist_task(task):
    _append_jsonl(TASKS_PATH, checkpoint_record(task))

# ------------------------------------------------- trabalhador (missão 7)
# Fontes reais, somente leitura: opencode.db (session_v2: modelo/tokens da
# última sessão) e o log da missão mais recente (sinal de limite). Nada de
# número inventado: sem fonte, o campo vai null e a fonte é declarada.
OPENCODE_DB = os.path.expanduser("~/.local/share/opencode/opencode.db")
OPENCODE_CONFIG = os.path.expanduser("~/.config/opencode/opencode.jsonc")
ROTATION_RULE = ("sessão nova curta por missão (sem --continue/--session), "
                 "brief autocontido, sem arrastar histórico")
_worker_cache = {"at": 0.0, "info": None}


def _fmt_tokens(n):
    n = int(n or 0)
    if n >= 1000000:
        return f"{n / 1000000:.1f}M"
    if n >= 1000:
        return f"{n / 1000:.0f}k"
    return str(n)


def _session_info(row):
    if not row:
        return None
    (title, model, tin, tout, treas, tcache, cost, updated) = row
    model_name = None
    if model:
        try:
            m = json.loads(model)
            model_name = str(m.get("id") or "") or None
            if model_name and m.get("providerID"):
                model_name = f"{m['providerID']}/{model_name}"
            if model_name and m.get("variant"):
                model_name += f" ({m['variant']})"
        except Exception:  # noqa: BLE001
            model_name = str(model)[:80]
    total = int(tin or 0) + int(tout or 0) + int(treas or 0)
    return {
        "title": (str(title)[:80] if title else None),
        "model": model_name,
        "tokensIn": int(tin or 0),
        "tokensOut": int(tout or 0),
        "tokensReasoning": int(treas or 0),
        "tokensCacheRead": int(tcache or 0),
        "tokensTotal": total,
        "tokensTotalFmt": _fmt_tokens(total),
        "cost": float(cost or 0),
        "updated": (time.strftime("%Y-%m-%d %H:%M",
                                  time.localtime(updated / 1000))
                    if updated else None),
    }


def _worker_info():
    now = time.monotonic()
    if _worker_cache["info"] is not None and now - _worker_cache["at"] < 30:
        return _worker_cache["info"]
    info = {
        "name": "opencode",
        "mode": "opencode run (subprocess, sem shell, sessão nova)",
        "model": None,
        "modelSource": None,
        "state": "desconhecido",
        "stateSource": None,
        "rotation": ROTATION_RULE,
        "lastSession": None,
        "lastMissionSession": None,
    }
    # Sinal de limite: log da missão OpenCode mais recente neste diretório.
    try:
        logs = sorted(
            (os.path.join(DATA_DIR, n) for n in os.listdir(DATA_DIR)
             if n.startswith("opencode-") and n.endswith(".log")),
            key=os.path.getmtime, reverse=True)
        if logs:
            with open(logs[0], "r", encoding="utf-8", errors="ignore") as fh:
                tail = fh.read()[-20000:].lower()
            if ("free usage limit" in tail or "limit reached" in tail
                    or "sem token" in tail):
                info["state"] = "sem token/limite"
            else:
                info["state"] = "sem sinal de limite"
            info["stateSource"] = f"log {os.path.basename(logs[0])}"
    except Exception:  # noqa: BLE001
        pass
    # Modelo/sessão/tokens: opencode.db somente leitura (mode=ro).
    try:
        import sqlite3
        conn = sqlite3.connect(f"file:{OPENCODE_DB}?mode=ro", uri=True,
                               timeout=2)
        try:
            cols = ("title, model, tokens_input, tokens_output, "
                    "tokens_reasoning, tokens_cache_read, cost, time_updated")
            row = conn.execute(
                f"SELECT {cols} FROM session_v2 ORDER BY time_updated "
                "DESC LIMIT 1").fetchone()
            info["lastSession"] = _session_info(row)
            row = conn.execute(
                f"SELECT {cols} FROM session_v2 WHERE directory = ? "
                "ORDER BY time_updated DESC LIMIT 1",
                (DATA_DIR,)).fetchone()
            info["lastMissionSession"] = _session_info(row)
            row = conn.execute(
                "SELECT model FROM session_v2 WHERE model IS NOT NULL "
                "ORDER BY time_updated DESC LIMIT 1").fetchone()
            if row:
                parsed = _session_info((None, row[0], 0, 0, 0, 0, 0, None))
                info["model"] = parsed["model"] if parsed else None
                info["modelSource"] = ("última sessão com modelo no "
                                       "opencode.db (session_v2)")
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        info["dbError"] = type(exc).__name__
    if not info["model"]:
        # Fallback declarado: modelo de compactação da config (não é
        # necessariamente o modelo principal; a config não fixa um).
        try:
            with open(OPENCODE_CONFIG, "r", encoding="utf-8",
                      errors="ignore") as fh:
                m = re.search(r'"compaction"\s*:\s*\{\s*"model"\s*:'
                              r'\s*"([^"]+)"', fh.read())
            if m:
                info["model"] = m.group(1)
                info["modelSource"] = ("config opencode.jsonc "
                                       "(agents.compaction.model; sem model "
                                       "principal fixado)")
        except Exception:  # noqa: BLE001
            pass
    limited = info["state"] == "sem token/limite"
    info["quota"] = {
        "state": ("limited" if limited else
                  "ok" if info["state"] == "sem sinal de limite"
                  else "unknown"),
        "detail": (f"{info['state']} (fonte: {info['stateSource']})"
                   if info["stateSource"] else info["state"]),
        "checkedAt": _iso_now(),
    }
    ls = info.get("lastMissionSession") or info.get("lastSession") or {}
    info["context"] = {
        "usedTokens": ls.get("tokensTotal"),
        "limitTokens": None,
        "note": ("tokens da última sessão no opencode.db; limite da "
                 "janela não é mensurável localmente (null, nunca "
                 "inventado)"),
    }
    info["stateDetail"] = info["state"]
    info["state"] = "limited" if limited else (
        "ready" if info["state"] == "sem sinal de limite" else "unknown")
    _worker_cache["at"] = now
    _worker_cache["info"] = info
    return info


LOG_MAX_BYTES = 2 * 1024 * 1024
STARTED_AT = time.monotonic()


def _iso_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _safe(value, limit=80):
    """Texto seguro para log (sem quebras de linha nem controle)."""
    return "".join(ch for ch in str(value) if ch.isprintable())[:limit]


def log(msg):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        try:
            if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > LOG_MAX_BYTES:
                os.replace(LOG_PATH, LOG_PATH + ".1")
        except OSError:
            pass
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except Exception:  # noqa: BLE001
        pass


def load_or_create_token():
    """Le (ou gera) o token local. Nunca imprime nem loga o valor."""
    os.makedirs(CONFIG_DIR, mode=0o700, exist_ok=True)
    try:
        os.chmod(CONFIG_DIR, 0o700)
    except OSError:
        pass
    try:
        st = os.lstat(TOKEN_PATH)
        if not os.path.islink(TOKEN_PATH) and st.st_uid == os.getuid():
            fd = os.open(TOKEN_PATH, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "r", encoding="utf-8") as fh:
                tok = fh.read().strip()
            if len(tok) >= 32:
                if st.st_mode & 0o077:
                    os.chmod(TOKEN_PATH, 0o600)
                return tok
    except FileNotFoundError:
        pass
    except OSError:
        pass
    tok = secrets.token_urlsafe(32)
    tmp = f"{TOKEN_PATH}.tmp-{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, (tok + "\n").encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.chmod(tmp, 0o600)
    os.replace(tmp, TOKEN_PATH)
    return tok


def _signal_group(proc, sig):
    """Sinaliza o grupo do processo (start_new_session=True)."""
    try:
        os.killpg(os.getpgid(proc.pid), sig)
        return
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.send_signal(sig)
    except Exception:  # noqa: BLE001
        pass


def _make_artifact(text, name, description):
    return {
        "artifactId": str(uuid.uuid4()),
        "name": name,
        "description": description,
        "parts": [{"kind": "text", "text": text}],
    }


ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def _clean_output(text):
    text = ANSI_RE.sub("", text or "").strip()
    return text


def _truncate(text):
    text = _clean_output(text)
    if len(text) > MAX_OUTPUT:
        return text[:MAX_OUTPUT] + f"\n\n[saída truncada em {MAX_OUTPUT} caracteres]"
    return text


class TaskManager:
    """Fila com UM trabalhador (concorrencia maxima 1) e estado em memoria."""

    def __init__(self):
        self.lock = threading.Lock()
        self.tasks = {}
        self.by_message_id = {}
        self.last_task_id = None
        self._load_persisted()
        self.queue = queue.Queue(maxsize=MAX_QUEUE)
        self.worker = threading.Thread(
            target=self._worker_loop, name="a2a-worker", daemon=True)
        self.worker.start()

    def _load_persisted(self):
        """Checkpoint Q5: ListTasks sobrevive a restart; órfã submitted/
        working vira failed(recuperável) persistida+ auditada UMA vez;
        input/auth-required aguardam humano e sobrevivem; metadados de
        observabilidade (snapshot/diff/toolCards/terminal) restaurados."""
        self.recovery = {"orphansRecovered": 0, "recoveredAt": None}
        try:
            with open(TASKS_PATH, "r", encoding="utf-8") as fh:
                lines = fh.readlines()[-2000:]
        except Exception:  # noqa: BLE001
            return
        records = []
        for line in lines:
            try:
                records.append(json.loads(line))
            except Exception:  # noqa: BLE001
                continue
        recovered, orphans = recover_records(records, _iso_now())
        for s in recovered.values():
            task = {
                "id": s["id"], "context_id": s.get("context_id"),
                "state": s.get("state", "failed"),
                "created": s.get("created"), "updated": s.get("updated"),
                "started": s.get("started"), "prompt": "",
                "prompt_chars": s.get("prompt_chars") or 0,
                "cancel": False, "proc": None,
                "artifacts": s.get("artifacts", []),
                "history": s.get("history", []),
                "error": s.get("error", ""),
                "error_kind": s.get("error_kind"),
                "skill": s.get("skill"), "message_id": s.get("message_id"),
                "duration_sec": s.get("duration_sec"), "echo": False,
                "started_mono": None, "seq": s.get("seq") or 0,
                "permission": s.get("permission"),
                "compact": s.get("compact"), "snapshot": s.get("snapshot"),
                "diff": s.get("diff"), "tool_cards": s.get("tool_cards", []),
                "terminal": s.get("terminal"),
            }
            self.tasks[task["id"]] = task
            if task["message_id"]:
                self.by_message_id[task["message_id"]] = task["id"]
            self.last_task_id = task["id"]
        if len(self.tasks) > 200:
            for old_id in list(self.tasks)[:-200]:
                self.tasks.pop(old_id, None)
        # Órfã convertida entra no JSONL+auditoria: próximo boot, 0 órfãs.
        for rec in orphans:
            task = self.tasks.get(rec["id"])
            if task is not None:
                _persist_task(task)
                _audit(task, "recovered-orphan")
        if orphans:
            self.recovery = {"orphansRecovered": len(orphans),
                             "recoveredAt": _iso_now()}

    # -- API chamada pelas threads HTTP -----------------------------------
    def submit(self, prompt, history_message, context_id, skill=None,
               echo=False, echo_delay=0.6):
        decision = classify(prompt)
        prompt, compact_meta = compact(prompt)
        task_id = str(uuid.uuid4())
        now = _iso_now()
        task = {
            "id": task_id,
            "context_id": context_id,
            "state": "submitted",
            "created": now,
            "updated": now,
            "prompt": prompt,
            "prompt_chars": len(prompt),
            "permission": decision, "compact": compact_meta,
            "cancel": False,
            "proc": None,
            "artifacts": [],
            "history": [history_message],
            "error": "",
            "error_kind": None,
            "skill": skill,
            "message_id": history_message.get("messageId"),
            "echo": echo,
            "echo_delay": echo_delay,
            "started": None,
            "started_mono": None,
            "duration_sec": None,
            "seq": time.time_ns(),
        }
        with self.lock:
            # Dedup por messageId (§8.3): reenvio devolve a mesma tarefa.
            mid = task["message_id"]
            if mid and mid in self.by_message_id:
                old = self.tasks.get(self.by_message_id[mid])
                if old is not None:
                    return self._public(old), None
            # Trabalhador limitado conhecido: rejected com motivo, em vez
            # de aceitar e falhar depois (§8.3). Eco de teste é exceção
            # declarada (não chama o OpenCode).
            if decision["decision"] in ("deny", "ask"):
                task["state"] = "rejected" if decision["decision"] == "deny" else "input-required"
                task["error"] = f"matriz {decision['decision']}: {decision['reason']}"
                task["error_kind"] = "permission"
                self.tasks[task_id] = task; self.last_task_id = task_id
                if mid: self.by_message_id[mid] = task_id
                snap = self._public(task); _persist_task(task); _audit(task, task["state"])
                return snap, None
            if not echo and _worker_info()["quota"]["state"] == "limited":
                task["state"] = "rejected"
                task["error"] = ("trabalhador OpenCode sem token/limite "
                                 "(ver /health quota); tente quando voltar")
                task["error_kind"] = "quota"
                self.tasks[task_id] = task
                self.last_task_id = task_id
                if mid:
                    self.by_message_id[mid] = task_id
                snap = self._public(task)
                _persist_task(task)
                _audit(task, "rejected")
                return snap, None
            if self.queue.qsize() >= MAX_QUEUE:
                task["state"] = "rejected"
                task["error"] = "fila cheia, tente novamente em instantes"
                task["error_kind"] = "backpressure"
                self.tasks[task_id] = task
                self.last_task_id = task_id
                if mid:
                    self.by_message_id[mid] = task_id
                snap = self._public(task)
                _persist_task(task)
                _audit(task, "rejected")
                return snap, None
            self.tasks[task_id] = task
            self.last_task_id = task_id
            try:
                self.queue.put_nowait(task_id)
            except queue.Full:
                task["state"] = "rejected"
                task["error"] = "fila cheia, tente novamente em instantes"
                task["error_kind"] = "backpressure"
                snap = self._public(task)
                _persist_task(task)
                _audit(task, "rejected")
                return snap, None
            if task["message_id"]:
                self.by_message_id[task["message_id"]] = task_id
            _persist_task(task)
            _audit(task, "submitted")
            # Limita a memoria: mantem no maximo MAX_TASKS_KEPT tarefas
            # finalizadas (nunca remove a que acabou de ser criada).
            if len(self.tasks) > MAX_TASKS_KEPT:
                for old_id in list(self.tasks):
                    if len(self.tasks) <= MAX_TASKS_KEPT:
                        break
                    if old_id == task_id:
                        continue
                    if self.tasks[old_id]["state"] in TERMINAL_STATES:
                        self.tasks.pop(old_id, None)
            snap = self._public(task)
        log(f"task {task_id[:8]} criada (chars={task['prompt_chars']}, estado=submitted)")
        return snap, None

    def list_tasks(self, limit=20, state=None):
        try:
            limit = max(1, min(100, int(limit)))
        except (TypeError, ValueError):
            limit = 20
        with self.lock:
            tasks = sorted(self.tasks.values(),
                           key=lambda t: (t.get("created") or "", t.get("seq") or 0),
                           reverse=True)
            if state:
                tasks = [t for t in tasks if t["state"] == state]
            out = []
            for t in tasks[:limit]:
                snap = self._public(t)
                # Sem corpo pesado: artefato vira resumo (§8.3).
                snap["artifacts"] = [
                    {"artifactId": a.get("artifactId"),
                     "name": a.get("name"),
                     "chars": sum(len(p.get("text", ""))
                                  for p in a.get("parts", []))}
                    for a in snap["artifacts"]]
                snap["history"] = []
                out.append(snap)
            return out

    def get(self, task_id):
        with self.lock:
            task = self.tasks.get(task_id)
            return self._public(task) if task else None

    def cancel(self, task_id):
        proc = None
        with self.lock:
            task = self.tasks.get(task_id)
            if not task:
                return None, "not_found"
            if task["state"] in TERMINAL_STATES:
                return self._public(task), "terminal"
            task["cancel"] = True
            task["state"] = "canceled"
            task["updated"] = _iso_now()
            proc = task["proc"]
            snap = self._public(task)
            _persist_task(task)
            _audit(task, "canceled")
        log(f"task {task_id[:8]} -> canceled (pedido recebido)")
        if proc is not None:
            _signal_group(proc, signal.SIGTERM)
        return snap, None

    def health(self):
        with self.lock:
            active = sum(1 for t in self.tasks.values()
                         if t["state"] == "working")
            queued = sum(1 for t in self.tasks.values()
                         if t["state"] == "submitted")
            last = self.tasks.get(self.last_task_id) if self.last_task_id else None
            last_info = None
            if last:
                last_info = {
                    "id": last["id"][:8],
                    "state": last["state"],
                    "updated": last["updated"],
                    "promptChars": last["prompt_chars"],
                }
        worker = dict(_worker_info())
        if active > 0 and worker["state"] == "ready":
            worker["state"] = "busy"
        with self.lock:
            cur = next((t for t in self.tasks.values()
                        if t["state"] == "working"), None)
            current = None
            if cur:
                current = {
                    "id": cur["id"][:8], "state": "working",
                    "skill": cur.get("skill"),
                    "startedAt": cur.get("started"),
                    "elapsedSec": (int(time.monotonic()
                                       - cur["started_mono"])
                                   if cur.get("started_mono") else None),
                }
            last_full = None
            if last:
                last_full = {
                    "id": last["id"][:8], "state": last["state"],
                    "skill": last.get("skill"),
                    "finishedAt": last.get("updated"),
                    "durationSec": last.get("duration_sec"),
                    "errorKind": last.get("error_kind"),
                }
        return {
            "status": ("degraded" if worker["quota"]["state"] == "limited"
                       else "ok"),
            "service": "hella-a2a",
            "version": VERSION,
            "bind": f"{HOST}:{PORT}",
            "worker": worker,
            "queue": {"running": active, "waiting": queued,
                      "maxWaiting": MAX_QUEUE},
            "currentTask": current,
            "lastTask": last_full,
            "server": {"version": VERSION,
                       "uptimeSec": int(time.monotonic() - STARTED_AT),
                       "bind": f"{HOST}:{PORT}"},
            "maxConcurrency": 1,
            "active": active,
            "busy": active > 0,
            "queued": queued,
            "maxQueue": MAX_QUEUE,
            "timeoutSeconds": TASK_TIMEOUT,
            "recovery": getattr(self, "recovery",
                                {"orphansRecovered": 0, "recoveredAt": None}),
            "last_task": last_info,
            "uptimeSeconds": int(time.monotonic() - STARTED_AT),
        }

    # -- interno -----------------------------------------------------------
    def _public(self, task):
        status = {"state": task["state"], "timestamp": task["updated"]}
        if task["state"] in ("failed", "rejected", "input-required",
                             "auth-required") and task["error"]:
            status["message"] = {
                "role": "agent",
                "messageId": str(uuid.uuid4()),
                "parts": [{"kind": "text", "text": task["error"]}],
            }
        elif task["state"] == "canceled":
            status["message"] = {
                "role": "agent",
                "messageId": str(uuid.uuid4()),
                "parts": [{"kind": "text", "text": "tarefa cancelada"}],
            }
        return {
            "kind": "task",
            "id": task["id"],
            "contextId": task["context_id"],
            "status": status,
            "artifacts": [dict(a) for a in task["artifacts"]],
            "history": [dict(h) for h in task["history"]],
            "metadata": {
                "worker": "opencode-run",
                "promptChars": task["prompt_chars"],
                "timeoutSeconds": TASK_TIMEOUT,
                "skill": task.get("skill"),
                "errorKind": task.get("error_kind"),
                "permission": task.get("permission"),
                "compact": task.get("compact"), "snapshot": task.get("snapshot"),
                "diff": task.get("diff"), "toolCards": task.get("tool_cards",[]),
                "terminal": task.get("terminal"), "sandbox": SANDBOX_DESIGN,
                "created": task.get("created"),
                "started": task.get("started"),
                "durationSec": task.get("duration_sec"),
            },
        }

    def _worker_loop(self):
        while True:
            task_id = self.queue.get()
            task = None
            try:
                with self.lock:
                    task = self.tasks.get(task_id)
                    if task is None:
                        continue
                    if task["cancel"] or task["state"] == "canceled":
                        continue
                    task["state"] = "working"
                    task["updated"] = _iso_now()
                    task["started"] = task["updated"]
                    task["started_mono"] = time.monotonic()
                    _persist_task(task)
                    _audit(task, "working")
                log(f"task {task_id[:8]} -> working")
                self._run_task(task)
                with self.lock:
                    final = task["state"]
                    task["prompt"] = ""  # nao manter o texto do prompt em memoria
                log(f"task {task_id[:8]} -> {final}")
            except Exception as exc:  # noqa: BLE001
                log(f"task {task_id[:8]} erro interno: {type(exc).__name__}")
                with self.lock:
                    if task is not None and task["state"] not in TERMINAL_STATES:
                        task["state"] = "failed"
                        task["error"] = f"erro interno: {type(exc).__name__}"
                        task["updated"] = _iso_now()
                        task["prompt"] = ""
            finally:
                self.queue.task_done()

    def _run_task(self, task):
        if task.get("echo"):
            # Eco controlado autenticado: prova transporte/SSE/estados sem
            # chamar o OpenCode (útil com trabalhador limitado).
            deadline = time.monotonic() + float(task.get("echo_delay") or 0.6)
            while time.monotonic() < deadline:
                with self.lock:
                    if task["cancel"]:
                        break
                time.sleep(0.05)
            with self.lock:
                canceled = bool(task["cancel"])
            if canceled:
                self._finish(task, "canceled")
            else:
                self._finish(task, "completed",
                             output=f"echo ok ({task['prompt_chars']} chars)")
            return
        pub, snap = snapshot(DATA_DIR, STATE_DIR, task["id"])
        task["snapshot"]=pub; task["_snap"]=snap
        env = sandbox_env()
        # Lista de argumentos, SEM shell. `--` impede que um prompt comecando
        # com '-' seja interpretado como flag do opencode.
        cmd = ["opencode", "run", "--title",
                   f"A2A Hella {task['id'][:8]}", "--", task["prompt"]]
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=DATA_DIR,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                start_new_session=True,
                env=env, preexec_fn=sandbox_preexec(TASK_TIMEOUT),
            )
        except FileNotFoundError:
            self._finish(task, "failed", error="opencode não encontrado no PATH")
            return
        except Exception as exc:  # noqa: BLE001
            self._finish(task, "failed",
                         error=f"falha ao iniciar opencode: {type(exc).__name__}")
            return
        with self.lock:
            task["proc"] = proc
        out = ""
        timed_out = False
        deadline = time.monotonic() + TASK_TIMEOUT
        cancel_term_at = None
        cancel_kill_sent = False
        while True:
            try:
                out, _ = proc.communicate(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                with self.lock:
                    cancel_requested = bool(task["cancel"])
                now = time.monotonic()
                if cancel_requested:
                    if cancel_term_at is None:
                        cancel_term_at = now
                        _signal_group(proc, signal.SIGTERM)
                    elif not cancel_kill_sent and now - cancel_term_at >= 5:
                        _signal_group(proc, signal.SIGKILL)
                        cancel_kill_sent = True
                elif now > deadline:
                    timed_out = True
                    _signal_group(proc, signal.SIGKILL)
                    try:
                        out, _ = proc.communicate(timeout=5)
                    except Exception:  # noqa: BLE001
                        pass
                    break
            except Exception:  # noqa: BLE001
                break
        with self.lock:
            task["proc"] = None
        out = out or ""
        rc = proc.returncode
        with self.lock:
            canceled = bool(task["cancel"])
        if canceled:
            self._finish(task, "canceled", output=out)
        elif timed_out:
            self._finish(task, "failed",
                         error=f"timeout após {TASK_TIMEOUT}s", output=out)
        elif rc == 0:
            self._finish(task, "completed", output=out)
        else:
            low = _clean_output(out).lower()
            if ("free usage limit" in low or "limit reached" in low
                    or "quota" in low):
                _worker_cache["info"] = None  # quota re-checa já
                self._finish(task, "failed", error_kind="quota",
                             error=("trabalhador sem token/limite "
                                    "(quota)"), output=out)
            elif ("password is required" in low
                    or "a password is required" in low
                    or "sudo:" in low or "approval" in low
                    or "permission denied" in low):
                self._finish(
                    task, "input-required", error_kind="approval",
                    error=("missão precisa de aprovação/entrada do usuário "
                           "(ex.: sudo fora do escopo); retome com novo "
                           "SendMessage no mesmo contextId"), output=out)
            elif ("unauthorized" in low or "not logged in" in low
                    or "authentication" in low):
                self._finish(task, "auth-required", error_kind="auth",
                             error="trabalhador precisa de autenticação",
                             output=out)
            else:
                self._finish(task, "failed",
                             error=f"opencode terminou com código {rc}",
                             output=out)

    def _finish(self, task, state, output="", error="", error_kind=None):
        text = _clean_output(output)
        task["tool_cards"]=tool_cards(text); task["terminal"]=terminal_view(text)
        if task.get("_snap"):
            try: task["diff"]=diff_summary(task["_snap"], DATA_DIR)
            except Exception: task["diff"]=None
        with self.lock:
            if task["cancel"] and state != "canceled":
                state = "canceled"
            task["state"] = state
            task["updated"] = _iso_now()
            task["error"] = "" if state == "canceled" else (error or "")
            task["error_kind"] = None if state == "canceled" else error_kind
            if task.get("started_mono"):
                task["duration_sec"] = round(
                    time.monotonic() - task["started_mono"], 1)
            if state == "canceled":
                pass
            elif state in ("failed", "input-required", "auth-required"):
                if text:
                    task["artifacts"] = [_make_artifact(
                        _truncate(text), "saida-parcial",
                        "saída parcial de opencode run antes da falha")]
            elif state == "completed":
                task["artifacts"] = [_make_artifact(
                    _truncate(text), "saida", "saída de opencode run")]
            _persist_task(task)
            _audit(task, state)


AGENT_CARD = {
    "name": "Hella A2A — OpenCode Worker",
    "description": (
        "Agente trabalhador local da interface Hella neste notebook: "
        "executa missões de código ou texto com o OpenCode CLI "
        "(modelo conforme a configuração local do OpenCode; observado: "
        "deepseek-v4.1-flash-free) e critica projetos. Ponte A2A fina em "
        "stdlib Python, acessível SOMENTE em 127.0.0.1; acesso remoto "
        "apenas via SSH/Tailscale do dono."
    ),
    "version": VERSION,
    "protocolVersion": "1.0",
    "url": f"http://{HOST}:{PORT}/a2a",
    "preferredTransport": "JSONRPC",
    "supportedInterfaces": [
        {"url": f"http://{HOST}:{PORT}/a2a", "transport": "JSONRPC",
         "protocolBinding": "JSONRPC", "protocolVersion": "1.0"},
    ],
    "provider": {
        "organization": "Hella local (uso pessoal)",
        "url": f"http://{HOST}:{PORT}/.well-known/agent-card.json",
    },
    "capabilities": {
        "streaming": True,
        "pushNotifications": False,
        "stateTransitionHistory": True,
        "extendedAgentCard": False,
    },
    "defaultInputModes": ["text/plain"],
    "defaultOutputModes": ["text/plain", "application/json"],
    "skills": [
        {
            "id": "missao-codigo",
            "name": "Missão de código",
            "description": (
                "Roda `opencode run` sem shell com o prompt recebido, no "
                "diretório do app, com timeout de 900s, uma tarefa por vez, "
                "e devolve a saída como artefato de texto."
            ),
            "tags": ["codigo", "texto", "opencode", "deepseek"],
            "examples": ["responda apenas: A2A OK"],
            "inputModes": ["text/plain"],
            "outputModes": ["text/plain"],
        },
        {
            "id": "auditoria-codigo",
            "name": "Auditoria de código",
            "description": (
                "Revisa código/projeto e devolve achados priorizados, "
                "sem alterar arquivos."
            ),
            "tags": ["auditoria", "revisao"],
            "examples": ["Audite a2a_server.py e liste riscos."],
            "inputModes": ["text/plain"],
            "outputModes": ["text/plain"],
        },
        {
            "id": "critica-projeto",
            "name": "Criticar projeto",
            "description": (
                "Revisão crítica (pontos fortes, riscos, melhorias) de "
                "código ou documentos do projeto Hella, entregue como texto."
            ),
            "tags": ["critica", "revisao", "projeto"],
            "examples": ["Critique a ponte do app Hella e liste riscos."],
            "inputModes": ["text/plain"],
            "outputModes": ["text/plain"],
        },
    ],
    "securitySchemes": {
        "bearerAuth": {
            "type": "http",
            "scheme": "bearer",
            "description": (
                "Bearer token local gerado aleatoriamente, guardado em "
                "arquivo local com permissão 600."
            ),
        },
    },
    "security": [{"bearerAuth": []}],
    "securityRequirements": [{"bearerAuth": []}],
    "limits": {
        "maxBodyBytes": MAX_BODY,
        "maxPromptChars": MAX_PROMPT,
        "maxConcurrency": 1,
        "maxQueue": MAX_QUEUE,
        "timeoutSeconds": TASK_TIMEOUT,
        "maxOutputChars": MAX_OUTPUT,
        "sessionPolicy": ("sessão nova curta por missão/tarefa, sem "
                          "--continue/--session; brief autocontido, sem "
                          "arrastar histórico (regra do projeto, missão 7)"),
    },
}


def _agent_card():
    """Card público rico (§8.1), sem segredos: modelo vem da fonte real
    (_worker_info); estado detalhado só no /health autenticado."""
    card = json.loads(json.dumps(AGENT_CARD))
    info = _worker_info()
    models = []
    if info.get("model"):
        raw = info["model"].split(" (")[0]
        provider, _, mid = raw.partition("/")
        models.append({"id": mid or raw, "provider": provider or None,
                       "role": "default", "source": info.get("modelSource")})
    card["metadata"] = {"x-hella": {
        "worker": "opencode",
        "concurrency": 1,
        "models": models,
        "skillsSource": "~/.agents/skills (SKILL.md)",
        "sessionPolicy": ROTATION_RULE,
        "notes": ("localhost only; estado detalhado (quota/contexto) só "
                  "via /health autenticado"),
    }}
    return card


def _rpc_error(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid,
            "error": {"code": code, "message": message}}


class A2AServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, manager, token_bytes):
        self.manager = manager
        self.token_bytes = token_bytes
        super().__init__(addr, handler)


class A2AHandler(BaseHTTPRequestHandler):
    server_version = "HellaA2A/" + VERSION
    sys_version = ""
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):  # silencia log padrao (stderr)
        return

    def log_error(self, fmt, *args):
        return

    def setup(self):
        super().setup()
        try:
            self.connection.settimeout(20)
        except Exception:  # noqa: BLE001
            pass

    # -- helpers -----------------------------------------------------------
    def _send_json(self, status, obj):
        try:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        except Exception:  # noqa: BLE001
            body = b'{"error":"internal"}'
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if status == 401:
                self.send_header("WWW-Authenticate", 'Bearer realm="hella-a2a"')
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _host_allowed(self):
        host = (self.headers.get("Host") or "").strip().lower()
        if not host:
            return True  # clientes HTTP/1.0 sem Host (curl sempre manda)
        if host.startswith("["):
            hostname = host[1:].split("]", 1)[0]
        else:
            hostname = host.rsplit(":", 1)[0] if ":" in host else host
        return hostname in ("127.0.0.1", "localhost", "::1")

    def _auth_ok(self):
        header = self.headers.get("Authorization", "")
        parts = header.strip().split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return False
        provided = parts[1].strip().encode("utf-8", "replace")
        return hmac.compare_digest(provided, self.server.token_bytes)

    # -- GET ---------------------------------------------------------------
    def do_GET(self):
        path = urlsplit(self.path).path
        if not self._host_allowed():
            self._send_json(403, {"error": "host nao permitido"})
            log("GET bloqueado por Host")
            return
        if path == "/.well-known/agent-card.json":
            self._send_json(200, _agent_card())
            log("GET card -> 200")
            return
        if not self._auth_ok():
            self._send_json(401, {"error": "unauthorized"})
            log(f"GET {_safe(path)} -> 401")
            return
        if path == "/health":
            self._send_json(200, self.server.manager.health())
            log("GET /health -> 200")
            return
        if path == "/a2a":
            self._send_json(405, {"error": "use POST /a2a"})
            log("GET /a2a -> 405")
            return
        self._send_json(404, {"error": "not found"})
        log(f"GET {_safe(path)} -> 404")

    # -- POST --------------------------------------------------------------
    def do_POST(self):
        path = urlsplit(self.path).path
        if not self._host_allowed():
            self._send_json(403, {"error": "host nao permitido"})
            log("POST bloqueado por Host")
            return
        # Navegador manda Origin em fetch/CORS; cliente local/SSH nao manda.
        if self.headers.get("Origin"):
            self._send_json(403, {"error": "origin nao permitido"})
            log("POST bloqueado por Origin")
            return
        if not self._auth_ok():
            self._send_json(401, {"error": "unauthorized"})
            log(f"POST {_safe(path)} -> 401")
            return
        if path != "/a2a":
            self._send_json(404, {"error": "not found"})
            log(f"POST {_safe(path)} -> 404")
            return
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._send_json(415, {"error": "Content-Type deve ser application/json"})
            log("POST /a2a -> 415")
            return
        try:
            clen = int(self.headers.get("Content-Length"))
        except (TypeError, ValueError):
            self._send_json(411, {"error": "Content-Length obrigatorio"})
            log("POST /a2a -> 411")
            return
        if clen < 0:
            self._send_json(400, {"error": "Content-Length invalido"})
            log("POST /a2a -> 400 content-length")
            return
        if clen > MAX_BODY:
            self._send_json(413, {"error": "payload muito grande",
                                  "maxBytes": MAX_BODY})
            log(f"POST /a2a -> 413 (bytes={clen})")
            return
        try:
            raw = self.rfile.read(clen) if clen else b""
        except Exception:  # noqa: BLE001
            self._send_json(400, {"error": "falha ao ler corpo"})
            log("POST /a2a -> 400 leitura")
            return
        if len(raw) != clen:
            self._send_json(400, {"error": "corpo incompleto"})
            log("POST /a2a -> 400 incompleto")
            return
        try:
            req = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            self._send_json(400, _rpc_error(None, -32700, "Parse error"))
            log("POST /a2a -> 400 parse error")
            return
        method = req.get("method") if isinstance(req, dict) else None
        if method in ("SendStreamingMessage", "SubscribeToTask",
                      "tasks/sendSubscribe", "tasks/resubscribe"):
            self._handle_stream(req, method)
            return
        resp, method_tag, task_tag = self._dispatch(req)
        self._send_json(200, resp)
        extra = f" task={task_tag}" if task_tag else ""
        if "error" in resp:
            extra += f" erro={resp['error'].get('code')}"
        log(f"POST /a2a -> 200 {method_tag}{extra}")

    def _handle_stream(self, req, method):
        """SSE de status (§8.4): emite estado atual e cada transição,
        heartbeat 15s, fecha no estado terminal/aguardando humano.
        GetTask continua sendo a fonte da verdade."""
        if method in ("SendStreamingMessage", "tasks/sendSubscribe"):
            req = dict(req)
            req["method"] = "SendMessage"
            resp, _tag, _task = self._dispatch(req)
            if "error" in resp:
                self._send_json(200, resp)
                return
            task_id = resp["result"]["id"]
        else:
            params = req.get("params") or {}
            task_id = params.get("id") or params.get("taskId")
            if not isinstance(task_id, str) or \
                    self.server.manager.get(task_id) is None:
                self._send_json(200, _rpc_error(
                    req.get("id"), -32001, "tarefa nao encontrada"))
                return
        try:
            self.connection.settimeout(None)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            last_state = None
            last_beat = time.monotonic()
            while True:
                snap = self.server.manager.get(task_id)
                if snap is None:
                    break
                state = snap["status"]["state"]
                if state != last_state:
                    event = {"kind": "status_update", "taskId": task_id,
                             "state": state,
                             "timestamp": snap["status"]["timestamp"],
                             "final": state in STREAM_END_STATES}
                    self.wfile.write(
                        f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                        .encode("utf-8"))
                    if state in STREAM_END_STATES and snap["artifacts"]:
                        event = {"kind": "artifact_update",
                                 "taskId": task_id,
                                 "artifact": snap["artifacts"][0]}
                        self.wfile.write(
                            f"data: {json.dumps(event, ensure_ascii=False)}"
                            "\n\n".encode("utf-8"))
                    self.wfile.flush()
                    last_state = state
                    last_beat = time.monotonic()
                    if state in STREAM_END_STATES:
                        break
                if time.monotonic() - last_beat >= 15:
                    self.wfile.write(b": heartbeat\n\n")
                    self.wfile.flush()
                    last_beat = time.monotonic()
                time.sleep(0.4)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        log(f"POST /a2a SSE {method} task={task_id[:8]} encerrado")

    def _dispatch(self, req):
        if not isinstance(req, dict):
            return _rpc_error(None, -32600, "Invalid Request"), "invalid", None
        if req.get("jsonrpc") != "2.0" or not isinstance(req.get("method"), str):
            rid = req.get("id") if isinstance(req.get("id"), (str, int, type(None))) \
                and not isinstance(req.get("id"), bool) else None
            return _rpc_error(rid, -32600, "Invalid Request"), "invalid", None
        if "id" not in req:
            return _rpc_error(None, -32600, "Invalid Request: id obrigatorio"), "invalid", None
        rid = req["id"]
        if isinstance(rid, bool) or not isinstance(rid, (str, int, type(None))):
            return _rpc_error(None, -32600, "Invalid Request: id invalido"), "invalid", None
        method = req["method"]
        method_tag = _safe(method, 40)
        params = req.get("params", {})
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _rpc_error(rid, -32602, "params deve ser objeto"), method_tag, None

        if method in ("SendMessage", "tasks/send", "message/send"):
            msg = params.get("message")
            if not isinstance(msg, dict):
                return _rpc_error(rid, -32602, "message ausente"), method_tag, None
            role = msg.get("role", "user")
            if role != "user":
                return _rpc_error(rid, -32602, "role deve ser 'user'"), method_tag, None
            parts = msg.get("parts")
            if not isinstance(parts, list) or not parts:
                return _rpc_error(rid, -32602, "message.parts obrigatorio"), method_tag, None
            texts = []
            for part in parts:
                if not isinstance(part, dict):
                    return _rpc_error(rid, -32602, "part invalida"), method_tag, None
                kind = part.get("kind") or part.get("type") or ""
                if kind != "text":
                    return _rpc_error(
                        rid, -32602, "somente parts kind=text sao aceitas"), method_tag, None
                text = part.get("text")
                if not isinstance(text, str):
                    return _rpc_error(rid, -32602, "part.text deve ser texto"), method_tag, None
                texts.append(text)
            prompt = "\n".join(texts).strip()
            if not prompt:
                return _rpc_error(rid, -32602, "prompt vazio"), method_tag, None
            if len(prompt) > MAX_PROMPT:
                return _rpc_error(
                    rid, -32602,
                    f"prompt excede {MAX_PROMPT} caracteres"), method_tag, None
            context_id = params.get("contextId") or msg.get("contextId") \
                or str(uuid.uuid4())
            if not isinstance(context_id, str) or len(context_id) > 128:
                return _rpc_error(rid, -32602, "contextId invalido"), method_tag, None
            message_id = msg.get("messageId") or str(uuid.uuid4())
            if not isinstance(message_id, str) or len(message_id) > 128:
                message_id = str(uuid.uuid4())
            history_message = {
                "role": "user",
                "messageId": message_id,
                "parts": [{"kind": "text", "text": prompt}],
            }
            meta = params.get("metadata") or msg.get("metadata") or {}
            if not isinstance(meta, dict):
                meta = {}
            skill = meta.get("skill")
            if skill is not None and skill not in (
                    "missao-codigo", "auditoria-codigo", "critica-projeto"):
                return (_rpc_error(rid, -32602, "skill desconhecida"),
                        method_tag, None)
            echo = bool(meta.get("x-hella-echo"))
            try:
                echo_delay = min(10.0, max(0.0, float(
                    meta.get("x-hella-echo-delay", 0.6))))
            except (TypeError, ValueError):
                echo_delay = 0.6
            snap, err = self.server.manager.submit(
                prompt, history_message, context_id, skill=skill,
                echo=echo, echo_delay=echo_delay)
            if err:
                return _rpc_error(rid, -32000, err), method_tag, None
            return ({"jsonrpc": "2.0", "id": rid, "result": snap},
                    method_tag, snap["id"][:8])

        if method in ("ListTasks", "tasks/list"):
            tasks = self.server.manager.list_tasks(
                limit=params.get("limit", 20), state=params.get("state"))
            return ({"jsonrpc": "2.0", "id": rid,
                     "result": {"tasks": tasks}}, method_tag, None)

        if method in ("GetTask", "tasks/get"):
            task_id = params.get("id") or params.get("taskId")
            if not isinstance(task_id, str) or not task_id:
                return _rpc_error(rid, -32602, "id da tarefa obrigatorio"), method_tag, None
            snap = self.server.manager.get(task_id)
            if snap is None:
                return _rpc_error(rid, -32001, "tarefa nao encontrada"), method_tag, None
            return ({"jsonrpc": "2.0", "id": rid, "result": snap},
                    method_tag, task_id[:8])

        if method in ("CancelTask", "tasks/cancel"):
            task_id = params.get("id") or params.get("taskId")
            if not isinstance(task_id, str) or not task_id:
                return _rpc_error(rid, -32602, "id da tarefa obrigatorio"), method_tag, None
            snap, err = self.server.manager.cancel(task_id)
            if err == "not_found":
                return _rpc_error(rid, -32001, "tarefa nao encontrada"), method_tag, None
            if err == "terminal":
                state = snap["status"]["state"] if snap else "?"
                return _rpc_error(
                    rid, -32002, f"tarefa ja finalizada ({state})"), method_tag, task_id[:8]
            return ({"jsonrpc": "2.0", "id": rid, "result": snap},
                    method_tag, task_id[:8])

        return _rpc_error(rid, -32601, "metodo nao encontrado"), method_tag, None


def main():
    os.umask(0o077)
    try:
        token = load_or_create_token()
    except Exception as exc:  # noqa: BLE001
        log(f"falha ao carregar/criar token: {type(exc).__name__}")
        print("hella-a2a: falha ao carregar/criar token", file=sys.stderr)
        return 1
    manager = TaskManager()
    try:
        server = A2AServer((HOST, PORT), A2AHandler,
                           manager=manager, token_bytes=token.encode("utf-8"))
    except OSError as exc:
        log(f"falha ao abrir {HOST}:{PORT}: {type(exc).__name__}")
        print(f"hella-a2a: falha ao abrir {HOST}:{PORT}", file=sys.stderr)
        return 1
    log(f"servidor iniciado em {HOST}:{PORT} "
        f"(pid={os.getpid()}, card=/.well-known/agent-card.json, auth=bearer)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        log("servidor encerrado")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
