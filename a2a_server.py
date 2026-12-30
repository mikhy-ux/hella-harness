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
import hashlib
import hmac
import json
import os
import queue
import re
import secrets
import signal
import socket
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
from task_recovery import checkpoint_record, compact_records, recover_records
from event_log import make_event
from leitura_limitada import (executar_limitado, iter_linhas_limitado,
                              ler_cauda, ler_inicio, ler_json_limitado)
from verificacao_missao import verification_gate, review_packet

DATA_DIR = os.path.expanduser("~/.local/share/hella-app")
CONFIG_DIR = os.path.expanduser("~/.config/hella-app")
TOKEN_PATH = os.path.join(CONFIG_DIR, "a2a-token")
CHAMADORES_PATH = os.path.join(CONFIG_DIR, "a2a-chamadores.json")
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
# Teto de conexoes/streams simultaneos (rodada 34): ThreadingHTTPServer
# sem limite + SSE com timeout desligado = cliente local bugado/restrito
# abre N streams e prende N threads pra sempre num notebook de 8 GB com
# o farm junto. Acima do teto: 503 honesto, nunca thread nova.
MAX_CONEXOES = 32
MAX_STREAMS = 8
STREAM_MAX_SEG = TASK_TIMEOUT + 120
# Deadline ABSOLUTO da requisicao (rodada 35): o settimeout(20) do
# setup e por recv -- gotejar 1 byte a cada poucos segundos resetava
# o relogio e prendia a thread pra sempre (slow-loris), furando o
# teto de conexoes. Estourou o deadline, o socket fecha. Stream SSE
# aceito cancela o deadline: quem manda nele e STREAM_MAX_SEG.
REQUEST_DEADLINE_SEG = 30
# Teto de tarefas aguardando aprovacao (rodada 38): a poda (rodada 36)
# nunca derruba viva, entao flood de prompt "ask" criava input-required
# sem teto, cada uma retendo o prompt inteiro (ate 20k chars) -- provado
# 150 vivas / 3,7M chars com MAX_TASKS_KEPT=100. Acima do teto a nova
# nasce rejected(backpressure), podavel; as pendentes nao somem (Q5).
MAX_INPUT_REQUIRED = 20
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

# Skills do card: auditoria/critica prometem "sem alterar arquivos".
# Ate 2026-12-25 isso era so rotulo (mesmo opencode, sem trava). Agora:
# contrato somente-leitura no prompt enviado + gate de diff no _finish
# (mudou arquivo = failed(somente-leitura), saida preservada). Limite
# declarado: o gate DETECTA a escrita depois, nao a impede (sem sandbox
# de escrita; rollback segue manual com aprovacao por acao).
SKILLS_CONHECIDAS = ("missao-codigo", "auditoria-codigo", "critica-projeto")
SKILLS_SOMENTE_LEITURA = ("auditoria-codigo", "critica-projeto")
CONTRATO_SOMENTE_LEITURA = (
    "[CONTRATO SOMENTE LEITURA] Esta e uma missao de auditoria/critica: "
    "NAO crie, edite, apague nem mova arquivo nenhum, nao rode comando "
    "que escreva em disco e nao instale nada. Apenas leia e responda em "
    "texto. Qualquer alteracao de arquivo reprova a missao no gate de "
    "diff.\n\n")


def prompt_para_skill(skill, prompt):
    """Prompt efetivamente enviado ao trabalhador, por skill."""
    if skill in SKILLS_SOMENTE_LEITURA:
        return CONTRATO_SOMENTE_LEITURA + prompt
    return prompt


def violacao_somente_leitura(skill, diff):
    """None se ok; dict com contagens se skill de leitura alterou algo.

    diff=None (nao deu pra calcular) tambem viola: sem prova de que nada
    mudou, a promessa do card nao fecha como completed.
    Rodada 76: diff com cobertura incompleta declarada (truncado/link
    nao auditado/sem acesso, rodadas 64/69) e counts 0 passava como
    "nada mudou" -- escrita alem do teto furava a trava em silencio,
    fail-open no mesmo espirito que o diff=None ja fechava."""
    if skill not in SKILLS_SOMENTE_LEITURA:
        return None
    if not isinstance(diff, dict):
        return {"motivo": "diff indisponivel: nao foi possivel provar "
                          "que nenhum arquivo mudou", "counts": None}
    counts = diff.get("counts") or {}
    total = sum(int(counts.get(k) or 0)
                for k in ("added", "removed", "changed"))
    if total == 0:
        if diff.get("coberturaIncompleta") or diff.get("truncado"):
            return {"motivo": "diff com cobertura incompleta "
                              "(truncado/link nao auditado/sem acesso): "
                              "nao foi possivel provar que nenhum "
                              "arquivo mudou", "counts": counts}
        return None
    return {"motivo": f"{total} arquivo(s) alterado(s) numa skill "
                      "somente leitura", "counts": counts}

# -------------------------------------- allowlist de skills por chamador (Q2.3)
# Token principal (a2a-token): todas as skills, comportamento historico.
# Chamador restrito opcional em a2a-chamadores.json (600), SO hash:
# {"chamadores":[{"nome":"critico","token_sha256":"<hex sha256 do token>",
#                 "skills":["auditoria-codigo"]}]}
# Restrito: skill fora da lista (ou ausente) = negado; tarefa de outro
# chamador e invisivel (get/list/cancel/stream/retomada/dedup). Arquivo
# ausente = so o principal. Arquivo invalido = restritos negados
# (fail-closed), principal intacto, erro logado sem conteudo.
CHAMADOR_PRINCIPAL = {"nome": "principal", "skills": None}
# tetos (rodada 44): config de chamadores (max 32) e token gerado
# (43 chars) cabem folgado; arquivo gigante/corrompido e recusado
# sem carregar inteiro (64 MiB = pico de 128 MiB medido)
CHAMADORES_MAX_BYTES = 64 * 1024
TOKEN_MAX_BYTES = 4096


def carregar_chamadores(path=None):
    """Lista validada de chamadores restritos; [] se ausente/invalido."""
    path = path or CHAMADORES_PATH
    try:
        st = os.stat(path)
    except OSError:
        return []
    try:
        if st.st_mode & 0o077:
            raise ValueError("permissao aberta (exige 600)")
        dados = ler_json_limitado(path, CHAMADORES_MAX_BYTES)
        lista = dados["chamadores"]
        if not isinstance(lista, list) or len(lista) > 32:
            raise ValueError("chamadores invalido")
        out, nomes = [], set()
        for c in lista:
            nome = c["nome"]; h = c["token_sha256"]; skills = c["skills"]
            if (not isinstance(nome, str) or not nome or len(nome) > 64
                    or nome in nomes or nome == "principal"
                    or not isinstance(h, str)
                    or not re.fullmatch(r"[0-9a-f]{64}", h)
                    or not isinstance(skills, list) or not skills
                    or any(sk not in SKILLS_CONHECIDAS for sk in skills)):
                raise ValueError("chamador invalido")
            nomes.add(nome)
            out.append({"nome": nome, "token_sha256": h,
                        "skills": tuple(dict.fromkeys(skills))})
        return out
    except Exception as exc:  # noqa: BLE001 - fail-closed, sem vazar conteudo
        log(f"a2a-chamadores.json recusado ({type(exc).__name__}); "
            "chamadores restritos negados")
        return []


def autenticar(provided_bytes, token_bytes, chamadores):
    """Chamador autenticado ou None. Comparacao em tempo constante."""
    if hmac.compare_digest(provided_bytes, token_bytes):
        return dict(CHAMADOR_PRINCIPAL)
    digest = hashlib.sha256(provided_bytes).hexdigest()
    for c in chamadores or []:
        if hmac.compare_digest(digest, c["token_sha256"]):
            return {"nome": c["nome"], "skills": c["skills"]}
    return None


def skill_permitida(chamador, skill):
    if chamador is None:
        return False
    if chamador.get("skills") is None:
        return True
    return skill in chamador["skills"]


def _dono(task, chamador):
    """Principal ve tudo; restrito so as proprias tarefas."""
    if chamador is None or chamador.get("skills") is None:
        return True
    return task.get("caller") == chamador.get("nome")


def _ler_registros(path):
    """Registros do JSONL (e do .1 legado da rotação antiga, antes dele),
    só o último por id, em ordem de última ocorrência. Streaming com
    dedup: memória = tarefas distintas, sem teto de linhas — o teto
    antigo de 2000 linhas no boot enterrava tarefa viva antiga."""
    last = {}
    for candidate in (path + ".1", path):
        try:
            # Rodada 62: linha sem teto carregava registro gigante
            # inteiro e FIFO travava o boot. Registro legitimo
            # (prompt 20k + saida 60k + history) cabe em 1 MiB;
            # acima e drenado e pulado, as seguintes seguem legiveis.
            for _n, cru in iter_linhas_limitado(candidate, 1024 * 1024):
                if cru is None:
                    continue
                try:
                    rec = json.loads(cru.decode("utf-8", errors="ignore"))
                except Exception:  # noqa: BLE001 - linha ruim não derruba
                    continue
                if isinstance(rec, dict) and rec.get("id"):
                    last.pop(rec["id"], None)
                    last[rec["id"]] = rec
        except (OSError, ValueError):
            continue  # ausente ou especial: nunca trava o boot
    return list(last.values())


def _compactar_tasks():
    """Tasks JSONL cheio: compacta (viva nunca some), não roda cego.

    Escrita atômica via tmp+replace no mesmo diretório; o .1 legado é
    fundido na leitura e removido só depois do replace — crash no meio
    deixa o arquivo antigo intacto. Falha aqui não derruba o append:
    o arquivo só fica grande até a próxima tentativa."""
    global _tasks_compactado_em
    try:
        tamanho = os.path.getsize(TASKS_PATH)
    except OSError:
        tamanho = 0
    # Histerese: se mesmo compactado segue > teto (muita tarefa viva),
    # não recompactar a cada append — só após crescer mais 512 KiB.
    if (_tasks_compactado_em[0] == TASKS_PATH and _tasks_compactado_em[1]
            and tamanho < _tasks_compactado_em[1] + 512 * 1024):
        return
    kept = compact_records(_ler_registros(TASKS_PATH))
    tmp_path = TASKS_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        for rec in kept:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_path, TASKS_PATH)
    try:
        os.remove(TASKS_PATH + ".1")
    except OSError:
        pass
    try:
        _tasks_compactado_em = (TASKS_PATH, os.path.getsize(TASKS_PATH))
    except OSError:
        _tasks_compactado_em = (TASKS_PATH, 0)


_tasks_compactado_em = ("", 0)  # (path, tamanho pos-compactacao)


def _append_jsonl(path, obj):
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > JSONL_MAX_BYTES:
            if path == TASKS_PATH:
                _compactar_tasks()
            else:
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
_worker_lock = threading.Lock()
_worker_refreshing = {"on": False}
_farm_cache = {"at": 0.0, "state": "unknown"}
# Sinal "limited" de log velho nao bloqueia pra sempre (deadlock
# 2026-12-28: log de 21/12 segurava o painel e rejeitava tarefa nova).
# Passado o TTL o estado vira "unknown" e a proxima tarefa e a sonda:
# submit so rejeita "limited" fresco, nunca "unknown".
QUOTA_LIMITED_TTL_SEC = 3600
WORKER_CACHE_TTL_SEC = 30
FARM_CACHE_TTL_SEC = 10


def _iso_at(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def _quota_from_signal(raw_state, source_mtime, now_epoch):
    """Puro/testavel: raw_state do log + mtime da fonte -> quota honesta.

    limited so vale com fonte fresca (<= TTL); fonte velha/sem mtime
    vira unknown (sonda liberada), nunca limited eterno. Sem inventar
    reset/limite: so estado, idade da fonte e se expirou."""
    age = None
    if source_mtime:
        age = max(0, int(now_epoch - source_mtime))
    if raw_state == "sem token/limite":
        if age is not None and age <= QUOTA_LIMITED_TTL_SEC:
            return {"state": "limited", "expired": False, "sourceAgeSec": age}
        return {"state": "unknown", "expired": True, "sourceAgeSec": age}
    if raw_state == "sem sinal de limite":
        return {"state": "ok", "expired": False, "sourceAgeSec": age}
    return {"state": "unknown", "expired": False, "sourceAgeSec": age}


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


def _eh_farm(tokens):
    """True se o argv EXECUTA o farm (rodada 73).

    O `pgrep -f waydroid` anterior casava substring em qualquer posição:
    `tail waydroid.log`, editor aberto num arquivo do farm ou um shell
    mencionando a palavra faziam o /health dizer farm "running" com o
    farm parado. Só conta argv[0]/script-python sendo waydroid, o
    pacote do jogo como argv[0] (processo Android) ou lxc-start do
    container waydroid. Mesma regra de saude.classificar (duplicada
    aqui de propósito: a2a não ganha dependência de import nova)."""
    tokens = list(tokens)
    while tokens and tokens[0].rstrip("/").rsplit("/", 1)[-1] == "env":
        tokens = tokens[1:]
        while tokens and (tokens[0].startswith("-")
                          or re.match(r"[A-Za-z_][A-Za-z0-9_]*=",
                                      tokens[0])):
            tokens = tokens[1:]
    if not tokens:
        return False
    exe = tokens[0].rstrip("/").rsplit("/", 1)[-1].lower()
    if exe in ("waydroid", "waydroid.py"):
        return True
    if tokens[0] == "com.exemplo.appafk" \
            or tokens[0].startswith("com.exemplo.appafk:"):
        return True
    if exe == "lxc-start" and "waydroid" in tokens[1:]:
        return True
    if re.fullmatch(r"python(\d+(\.\d+)?)?", exe):
        i = 1
        while i < len(tokens):
            t = tokens[i]
            if t in ("-c", "-m"):
                return False
            if t in ("-W", "-X", "--check-hash-based-pycs"):
                i += 2
                continue
            if t.startswith("-") and t != "-":
                i += 1
                continue
            return t.rstrip("/").rsplit("/", 1)[-1].lower() \
                in ("waydroid", "waydroid.py")
    return False


def _farm_rodando(proc="/proc", limite=20000):
    """True/False, ou None se a varredura não concluiu (inconclusivo
    nunca vira "parado" nem "rodando"). Somente leitura de /proc,
    cmdline com teto, sem subprocesso."""
    try:
        nomes = os.listdir(proc)
    except OSError:
        return None
    vistos = 0
    for nome in nomes:
        if not (nome.isascii() and nome.isdigit()):
            continue
        vistos += 1
        if vistos > limite:
            return None
        try:
            fd = os.open(os.path.join(proc, nome, "cmdline"),
                         os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
            try:
                with os.fdopen(fd, "rb") as fh:
                    fd = None
                    bruto = fh.read(64 * 1024 + 1)
            finally:
                if fd is not None:
                    os.close(fd)
        except OSError:
            continue  # processo sumiu no meio: corrida normal
        if len(bruto) > 64 * 1024:
            continue  # cmdline gigante não é o farm; não parsear parcial
        tokens = [p.decode("utf-8", "replace")
                  for p in bruto.split(b"\0") if p]
        if _eh_farm(tokens):
            return True
    return False


def _farm_state_cached():
    now = time.monotonic()
    if now - _farm_cache["at"] < FARM_CACHE_TTL_SEC:
        return _farm_cache["state"]
    state = "running" if _farm_rodando() else "unknown"
    _farm_cache["at"] = now
    _farm_cache["state"] = state
    return state


def _worker_info():
    """Stale-while-revalidate: health nunca espera o DB (cache-miss
    estourava o timeout de 1,5s do painel). Cache fresco devolve;
    cache velho devolve velho e refresca em thread (single-flight);
    sem cache devolve placeholder unknown honesto e refresca."""
    now = time.monotonic()
    with _worker_lock:
        info = _worker_cache["info"]
        fresh = info is not None and now - _worker_cache["at"] < WORKER_CACHE_TTL_SEC
        start = not fresh and not _worker_refreshing["on"]
        if start:
            _worker_refreshing["on"] = True
    if start:
        threading.Thread(target=_refresh_worker_info, daemon=True).start()
    if info is not None:
        return info
    return {
        "name": "opencode", "model": None, "modelSource": None,
        "state": "unknown", "stateSource": None, "stateSourceAt": None,
        "stateDetail": "coletando (primeira leitura em andamento)",
        "rotation": ROTATION_RULE, "lastSession": None,
        "lastMissionSession": None,
        "quota": {"state": "unknown", "expired": False,
                  "sourceAgeSec": None, "sourceAt": None,
                  "detail": "coletando; sem fonte ainda",
                  "checkedAt": None},
        "context": {"usedTokens": None, "limitTokens": None,
                    "note": "coletando; limite nao mensuravel localmente"},
        "collectedAt": None, "stale": True,
    }


def _refresh_worker_info():
    try:
        info = _collect_worker_info()
        with _worker_lock:
            _worker_cache["info"] = info
            _worker_cache["at"] = time.monotonic()
    except Exception:  # noqa: BLE001 - refresh falho mantem o stale
        pass
    finally:
        with _worker_lock:
            _worker_refreshing["on"] = False


def _collect_worker_info():
    info = {
        "name": "opencode",
        "mode": "opencode run (subprocess, sem shell, sessão nova)",
        "model": None,
        "modelSource": None,
        "state": "desconhecido",
        "stateSource": None,
        "stateSourceAt": None,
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
            # Cauda com seek (rodada 39): read() inteiro de log grande
            # estourava RAM so pra olhar os ultimos 20k chars.
            tail = ler_cauda(logs[0])[-20000:].lower()
            if ("free usage limit" in tail or "limit reached" in tail
                    or "sem token" in tail):
                info["state"] = "sem token/limite"
            else:
                info["state"] = "sem sinal de limite"
            info["stateSource"] = f"log {os.path.basename(logs[0])}"
            try:
                info["_source_mtime"] = os.path.getmtime(logs[0])
                info["stateSourceAt"] = _iso_at(info["_source_mtime"])
            except OSError:
                info["_source_mtime"] = None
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
            m = re.search(r'"compaction"\s*:\s*\{\s*"model"\s*:'
                          r'\s*"([^"]+)"', ler_inicio(OPENCODE_CONFIG))
            if m:
                info["model"] = m.group(1)
                info["modelSource"] = ("config opencode.jsonc "
                                       "(agents.compaction.model; sem model "
                                       "principal fixado)")
        except Exception:  # noqa: BLE001
            pass
    quota = _quota_from_signal(info["state"], info.pop("_source_mtime", None),
                               time.time())
    limited = quota["state"] == "limited"
    if quota["expired"]:
        # Sinal velho nao e estado atual: unknown libera a sonda.
        info["state"] = "desconhecido (sinal de limite expirado)"
    detail = (f"{info['state']} (fonte: {info['stateSource']}"
              f"{' de ' + info['stateSourceAt'] if info['stateSourceAt'] else ''})"
              if info["stateSource"] else info["state"])
    if quota["expired"]:
        detail += (f"; sinal com {quota['sourceAgeSec']}s passou do TTL de "
                   f"{QUOTA_LIMITED_TTL_SEC}s: quota unknown, sonda liberada, "
                   "reset/limite sem fonte local (nao inventado)")
    info["quota"] = {
        "state": quota["state"],
        "expired": quota["expired"],
        "sourceAgeSec": quota["sourceAgeSec"],
        "sourceAt": info["stateSourceAt"],
        "detail": detail,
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
    info["collectedAt"] = _iso_now()
    info["stale"] = False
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
                bruto = fh.read(TOKEN_MAX_BYTES + 1)
            tok = bruto.strip()
            if len(bruto) <= TOKEN_MAX_BYTES and len(tok) >= 32:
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


class SaidaLimitada:
    """Captura de stdout com teto DURANTE a leitura (rodada 37).

    Antes: proc.communicate() acumulava a saida INTEIRA em memoria e
    _truncate so cortava depois -- trabalhador cuspindo sem parar
    (cat de arquivo gigante, loop de print) estourava a RAM do
    notebook de 8 GB muito antes do TASK_TIMEOUT. Agora guarda a
    cabeca e a cauda (erro/quota costuma vir no fim), descarta o
    meio contando quantos chars cairam. Memoria: ~2*teto, sempre.
    """

    def __init__(self, teto=MAX_OUTPUT):
        self.teto = teto
        self._cabeca = []
        self._cabeca_len = 0
        self._cauda = ""
        self.total = 0

    def append(self, chunk):
        if not chunk:
            return
        self.total += len(chunk)
        if self._cabeca_len < self.teto:
            falta = self.teto - self._cabeca_len
            self._cabeca.append(chunk[:falta])
            self._cabeca_len += min(len(chunk), falta)
            chunk = chunk[falta:]
            if not chunk:
                return
        self._cauda = (self._cauda + chunk)[-self.teto:]

    def texto(self):
        cabeca = "".join(self._cabeca)
        if self.total <= self.teto:
            return cabeca
        cauda = self._cauda
        # Sem sobreposicao: cabeca+cauda nao pode passar do total.
        excesso = len(cabeca) + len(cauda) - self.total
        if excesso > 0:
            cauda = cauda[excesso:]
        descartados = self.total - len(cabeca) - len(cauda)
        if descartados <= 0:
            return cabeca + cauda
        return (cabeca
                + f"\n\n[{descartados} caracteres de saida descartados "
                  f"no meio; total {self.total}]\n\n" + cauda)


def _drenar_saida(proc, captura):
    """Thread leitora: consome o pipe sem parar (pipe cheio travaria
    o trabalhador) guardando so o que a SaidaLimitada aceita."""
    try:
        while True:
            chunk = proc.stdout.read(8192)
            if not chunk:
                break
            captura.append(chunk)
    except Exception:  # noqa: BLE001 - pipe fechado no kill/cancel
        pass


class TaskManager:
    """Fila com UM trabalhador (concorrencia maxima 1) e estado em memoria."""

    def __init__(self, max_input_required=MAX_INPUT_REQUIRED):
        self.max_input_required = max_input_required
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
        # .1 legado + arquivo atual, sem teto de linhas (rodada 25):
        # tarefa viva antiga não some por rotação nem por enterro.
        records = _ler_registros(TASKS_PATH)
        if not records:
            return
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
                "caller": s.get("caller"),
                "duration_sec": s.get("duration_sec"), "echo": False,
                "started_mono": None, "seq": s.get("seq") or 0,
                "permission": s.get("permission"),
                "compact": s.get("compact"), "snapshot": s.get("snapshot"),
                "diff": s.get("diff"), "tool_cards": s.get("tool_cards", []),
                "terminal": s.get("terminal"),
                "verification": s.get("verification"),
                "review_packet": s.get("review_packet"),
            }
            self.tasks[task["id"]] = task
            if task["message_id"]:
                self.by_message_id[task["message_id"]] = task["id"]
            self.last_task_id = task["id"]
        # Teto de memória sem derrubar tarefa viva: mantém toda
        # não-terminal + as 200 terminais mais recentes (ordem de
        # última ocorrência); by_message_id reconstruído junto.
        if len(self.tasks) > 200:
            keep = {rec["id"] for rec in compact_records(
                [{"id": t["id"], "state": t["state"]}
                 for t in self.tasks.values()], max_terminal=200)}
            keep |= {rec["id"] for rec in orphans}  # persistir 1x (Q5)
            self.tasks = {tid: t for tid, t in self.tasks.items()
                          if tid in keep}
            self.by_message_id = {
                mid: tid for mid, tid in self.by_message_id.items()
                if tid in self.tasks}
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
    def _retomar_input_required(self, prompt, history_message, context_id,
                                chamador=None):
        """Retomada Q2: tarefa input-required (matriz ask) só sai do limbo
        com APROVADO/RECUSADO explícito no MESMO contextId. Sem isso ela
        ficava pendurada pra sempre e a aprovação virava tarefa nova.
        Devolve snapshot ou None (sem candidata -> fluxo normal)."""
        m = re.match(r"\s*(APROVADO|RECUSADO)\b", prompt or "",
                     re.IGNORECASE)
        if not m or not context_id:
            return None
        with self.lock:
            cand = [t for t in self.tasks.values()
                    if t.get("state") == "input-required"
                    and t.get("context_id") == context_id
                    and _dono(t, chamador)]
            if not cand:
                return None
            task = max(cand, key=lambda t: t.get("seq") or 0)
            # History sem spam (rodada 38): reenvio do mesmo messageId nao
            # duplica, e APROVADO com fila cheia nao consome nem anexa --
            # antes cada retry anexava a mensagem inteira, sem teto.
            if (m.group(1).upper() == "APROVADO"
                    and (task.get("prompt") or "").strip()
                    and classify(task["prompt"])["decision"] != "deny"
                    and self.queue.qsize() >= MAX_QUEUE):
                return self._public(task)  # segue aguardando, sem anexar
            hist = task.setdefault("history", [])
            if not any(h.get("messageId") == history_message.get("messageId")
                       and history_message.get("messageId")
                       for h in hist):
                hist.append(history_message)
            task["updated"] = _iso_now()
            if m.group(1).upper() == "RECUSADO":
                task["state"] = "rejected"
                task["error"] = "recusado pelo aprovador (contextId)"
                task["error_kind"] = "approval"
                snap = self._public(task)
                _persist_task(task); _audit(task, "rejected")
                return snap
            if not (task.get("prompt") or "").strip():
                # Prompt não é persistido: após restart não há o que retomar.
                task["state"] = "rejected"
                task["error"] = ("prompt original nao persistido apos "
                                 "restart; reenvie a missao")
                task["error_kind"] = "approval"
                snap = self._public(task)
                _persist_task(task); _audit(task, "rejected")
                return snap
            # Aprovação não fura deny: reclassifica o prompt original.
            decision = classify(task["prompt"])
            if decision["decision"] == "deny":
                task["state"] = "rejected"
                task["error"] = f"matriz deny: {decision['reason']}"
                task["error_kind"] = "permission"
                snap = self._public(task)
                _persist_task(task); _audit(task, "rejected")
                return snap
            if self.queue.qsize() >= MAX_QUEUE:
                return self._public(task)  # segue aguardando, sem perder
            task["permission"] = dict(decision, approved=True)
            task["state"] = "submitted"
            task["error"] = ""; task["error_kind"] = None
            self.queue.put_nowait(task["id"])
            self.last_task_id = task["id"]
            snap = self._public(task)
            _persist_task(task); _audit(task, "resumed")
            return snap

    def _podar_locked(self, proteger_id=None):
        """Teto de memoria (rodada 36): poda terminal mais antiga ate
        MAX_TASKS_KEPT, em TODOS os caminhos do submit -- antes so o
        sucesso podava e spam de negada (deny/quota/fila) crescia sem
        teto. Viva nunca sai (espera humano, Q5); by_message_id da
        podada sai junto (antes vazava uma entrada por poda).
        Chamar com self.lock segurado."""
        while len(self.tasks) > MAX_TASKS_KEPT:
            alvo = next((tid for tid, t in self.tasks.items()
                         if tid != proteger_id
                         and t["state"] in TERMINAL_STATES), None)
            if alvo is None:
                break  # so vivas/protegida: teto cede, viva nao some
            self.tasks.pop(alvo, None)
            orfaos = [m for m, tid in self.by_message_id.items()
                      if tid == alvo]
            for m in orfaos:
                self.by_message_id.pop(m, None)

    def submit(self, prompt, history_message, context_id, skill=None,
               echo=False, echo_delay=0.6, chamador=None):
        retomada = self._retomar_input_required(
            prompt, history_message, context_id, chamador=chamador)
        if retomada is not None:
            return retomada, None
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
            "caller": (chamador or CHAMADOR_PRINCIPAL)["nome"],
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
                if old is not None and _dono(old, chamador):
                    return self._public(old), None
            # Trabalhador limitado conhecido: rejected com motivo, em vez
            # de aceitar e falhar depois (§8.3). Eco de teste é exceção
            # declarada (não chama o OpenCode).
            if decision["decision"] in ("deny", "ask"):
                aguardando = sum(
                    1 for t in self.tasks.values()
                    if t["state"] in ("input-required", "auth-required"))
                if (decision["decision"] == "ask"
                        and aguardando >= self.max_input_required):
                    task["state"] = "rejected"
                    task["error"] = (
                        f"limite de {self.max_input_required} tarefas "
                        "aguardando aprovacao atingido; aprove ou recuse "
                        "as pendentes antes de enviar outra")
                    task["error_kind"] = "backpressure"
                    task["prompt"] = ""  # terminal nao retem prompt
                else:
                    task["state"] = "rejected" if decision["decision"] == "deny" else "input-required"
                    task["error"] = f"matriz {decision['decision']}: {decision['reason']}"
                    task["error_kind"] = "permission"
                    if task["state"] == "rejected":
                        task["prompt"] = ""
                self.tasks[task_id] = task; self.last_task_id = task_id
                if mid: self.by_message_id[mid] = task_id
                self._podar_locked(proteger_id=task_id)
                snap = self._public(task); _persist_task(task); _audit(task, task["state"])
                return snap, None
            if not echo and _worker_info()["quota"]["state"] == "limited":
                task["state"] = "rejected"
                task["error"] = ("trabalhador OpenCode sem token/limite "
                                 "(ver /health quota); tente quando voltar")
                task["error_kind"] = "quota"
                task["prompt"] = ""
                self.tasks[task_id] = task
                self.last_task_id = task_id
                if mid:
                    self.by_message_id[mid] = task_id
                self._podar_locked(proteger_id=task_id)
                snap = self._public(task)
                _persist_task(task)
                _audit(task, "rejected")
                return snap, None
            if self.queue.qsize() >= MAX_QUEUE:
                task["state"] = "rejected"
                task["error"] = "fila cheia, tente novamente em instantes"
                task["error_kind"] = "backpressure"
                task["prompt"] = ""
                self.tasks[task_id] = task
                self.last_task_id = task_id
                if mid:
                    self.by_message_id[mid] = task_id
                self._podar_locked(proteger_id=task_id)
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
                task["prompt"] = ""
                self._podar_locked(proteger_id=task_id)
                snap = self._public(task)
                _persist_task(task)
                _audit(task, "rejected")
                return snap, None
            if task["message_id"]:
                self.by_message_id[task["message_id"]] = task_id
            _persist_task(task)
            _audit(task, "submitted")
            self._podar_locked(proteger_id=task_id)
            snap = self._public(task)
        log(f"task {task_id[:8]} criada (chars={task['prompt_chars']}, estado=submitted)")
        return snap, None

    def list_tasks(self, limit=20, state=None, chamador=None):
        try:
            limit = max(1, min(100, int(limit)))
        except (TypeError, ValueError):
            limit = 20
        with self.lock:
            tasks = sorted(
                (t for t in self.tasks.values() if _dono(t, chamador)),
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

    def get(self, task_id, chamador=None):
        with self.lock:
            task = self.tasks.get(task_id)
            if not task or not _dono(task, chamador):
                return None
            return self._public(task)

    def cancel(self, task_id, chamador=None):
        proc = None
        with self.lock:
            task = self.tasks.get(task_id)
            if not task or not _dono(task, chamador):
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
        # Farm: só leitura de /proc, sem tocar no Waydroid; varredura
        # com cache de 10s (health nao varre /proc a cada poll).
        farm_state = _farm_state_cached()
        return {
            "collectedAt": _iso_now(),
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
            "farm": {"state": farm_state},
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
                "verification": task.get("verification"),
                "reviewPacket": task.get("review_packet"),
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
        if os.environ.get("HELLA_A2A_ROLLBACK") == "1":
            # Opt-in: copia de conteudo p/ rollback aprovado (Q4).
            # Manifesto de hash so detecta; isto restaura. Falha =
            # missao nao roda sem a protecao pedida (fail-closed).
            try:
                from rollback_missao import podar_snapshots, snapshot_conteudo
                m = snapshot_conteudo(DATA_DIR, STATE_DIR, task["id"])
                task["rollback"] = {"arquivos": len(m["arquivos"]),
                                    "totalBytes": m["totalBytes"],
                                    "naoRestauraveis": m["nao_restauraveis"]}
                try:  # retencao: casa arrumada, missao viva protegida
                    poda = podar_snapshots(
                        STATE_DIR,
                        manter=int(os.environ.get("HELLA_A2A_ROLLBACK_MANTER", "20")),
                        max_idade_dias=int(os.environ.get("HELLA_A2A_ROLLBACK_DIAS", "30")),
                        proteger={task["id"]})
                    task["rollback"]["podados"] = poda["removidos"]
                except Exception as exc:  # noqa: BLE001 - poda nao derruba missao
                    task["rollback"]["podaErro"] = str(exc)
            except Exception as exc:  # noqa: BLE001
                self._finish(task, "failed",
                             error=f"snapshot de rollback recusou: {exc}")
                return
        env = sandbox_env()
        # Lista de argumentos, SEM shell. `--` impede que um prompt comecando
        # com '-' seja interpretado como flag do opencode.
        cmd = ["opencode", "run", "--title",
                   f"A2A Hella {task['id'][:8]}", "--",
                   prompt_para_skill(task.get("skill"), task["prompt"])]
        if os.environ.get("HELLA_A2A_SANDBOX") == "bwrap":
            # Opt-in (deploy/restart agrupado): fronteira real mesmo-UID.
            # Skill somente leitura recebe a pasta de trabalho ro-bind:
            # escrita impedida, nao so detectada pelo diff. bwrap
            # indisponivel = falha honesta, nunca roda sem sandbox.
            # Rede: sem HELLA_A2A_PROXY_DOMINIOS segue compartilhada
            # (modelo precisa, sem fronteira -- declarado). Com a lista
            # (ex.: "api.exemplo.com,.exemplo.com"), a rede isola e so
            # sai CONNECT p/ dominio da lista via proxy_allowlist
            # (socket unix bindado = unica saida; parado no _finish).
            try:
                from sandbox_bwrap import montar_comando, SandboxIndisponivel
                somente_leitura = task.get("skill") in SKILLS_SOMENTE_LEITURA
                extras = [p for p in (
                    os.path.expanduser("~/.config/opencode"),
                    os.path.expanduser("~/.local/share/opencode"),
                    os.path.expanduser("~/.local/bin")) if os.path.isdir(p)]
                dominios = [d.strip() for d in os.environ.get(
                    "HELLA_A2A_PROXY_DOMINIOS", "").split(",") if d.strip()]
                if dominios:
                    from proxy_allowlist import ProxyAllowlist
                    os.makedirs(STATE_DIR, exist_ok=True)
                    sock = os.path.join(
                        STATE_DIR, f"proxy-{task['id'][:8]}.sock")
                    task["_proxy"] = ProxyAllowlist(
                        dominios, sock).iniciar()
                    proxy_py = os.path.join(
                        os.path.dirname(os.path.abspath(__file__)),
                        "proxy_allowlist.py")
                    cmd = montar_comando(
                        [sys.executable, proxy_py, "executar", sock,
                         "18080", "--"] + cmd,
                        rede=False, env=env,
                        escrita=[] if somente_leitura else [DATA_DIR],
                        leitura=([DATA_DIR] if somente_leitura else [])
                        + extras,
                        arquivos_ro=[proxy_py], sockets=[sock],
                        nota_rede="rede isolada, saida so via proxy "
                                  "allowlist de dominios")
                else:
                    cmd = montar_comando(
                        cmd, rede=True, env=env,
                        escrita=[] if somente_leitura else [DATA_DIR],
                        leitura=([DATA_DIR] if somente_leitura else [])
                        + extras)
                # env do Popen segue scrubbed; o filho recebe via --setenv
            except Exception as exc:  # noqa: BLE001
                self._finish(task, "failed",
                             error=f"sandbox bwrap recusou: {exc}")
                return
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
        # Leitura com teto (rodada 37): thread drena o pipe pra
        # SaidaLimitada; communicate() guardava tudo em memoria.
        captura = SaidaLimitada()
        leitor = threading.Thread(target=_drenar_saida,
                                  args=(proc, captura),
                                  name="a2a-saida", daemon=True)
        leitor.start()
        timed_out = False
        deadline = time.monotonic() + TASK_TIMEOUT
        cancel_term_at = None
        cancel_kill_sent = False
        while proc.poll() is None:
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
                break
            time.sleep(0.2)
        try:
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            _signal_group(proc, signal.SIGKILL)
            try:
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                pass
        leitor.join(timeout=5)
        with self.lock:
            task["proc"] = None
        out = captura.texto()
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
                _worker_cache["info"] = None; _worker_cache["at"] = 0.0  # quota re-checa já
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
        proxy = task.pop("_proxy", None)
        if proxy is not None:
            try:
                proxy.parar()
            except Exception:  # noqa: BLE001
                pass
        text = _clean_output(output)
        task["tool_cards"]=tool_cards(text); task["terminal"]=terminal_view(text)
        if task.get("_snap"):
            try: task["diff"]=diff_summary(task["_snap"], DATA_DIR)
            except Exception: task["diff"]=None
        # Gate de verificação (padrão Superpowers destilado, código
        # nosso): completed com diff e sem prova fresca NÃO fecha —
        # vira failed(verification) com saída preservada pra review.
        # Eco de transporte é exceção declarada (não chama OpenCode).
        if state == "completed" and not task.get("echo"):
            viol = violacao_somente_leitura(task.get("skill"),
                                             task.get("diff"))
            if viol is not None:
                state = "failed"
                error_kind = "somente-leitura"
                error = ("gate somente leitura: " + viol["motivo"]
                         + "; saida preservada, nada desfeito "
                           "automaticamente (rollback manual com "
                           "aprovacao)")
        if state == "completed" and not task.get("echo"):
            gate = verification_gate(text, task.get("diff"),
                                     task.get("prompt", ""))
            task["verification"] = gate
            task["review_packet"] = review_packet(
                task["id"], task.get("prompt_chars", 0), text,
                task.get("diff"), task.get("tool_cards"), gate)
            if gate["status"] == "blocked":
                state = "failed"
                error_kind = "verification"
                error = ("gate de verificação: " + gate["reason"]
                         + "; reenvie com prova ou peça review do packet")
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
        "apenas via SSH/Tailscale do usuário. Missão que a matriz marca "
        "ask fica input-required e só retoma com APROVADO/RECUSADO "
        "explícito no mesmo contextId (aprovação não fura deny)."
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
                "sem alterar arquivos (contrato somente leitura no "
                "prompt + gate de diff: alterou arquivo, a tarefa "
                "fecha failed(somente-leitura); o gate detecta, "
                "não impede a escrita)."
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
                "código ou documentos do projeto Hella, entregue como texto, "
                "sob o mesmo contrato somente leitura + gate de "
                "diff da auditoria."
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
        "maxInputRequired": MAX_INPUT_REQUIRED,
        "timeoutSeconds": TASK_TIMEOUT,
        "maxOutputChars": MAX_OUTPUT,
        "sessionPolicy": ("sessão nova curta por missão/tarefa, sem "
                          "--continue/--session; brief autocontido, sem "
                          "arrastar histórico (regra do usuário, missão 7)"),
    },
}


def _agent_card(chamador=None):
    """Card público rico (§8.1), sem segredos: modelo vem da fonte real
    (_worker_info); estado detalhado só no /health autenticado.
    Chamador restrito autenticado ve so as skills da allowlist dele
    (padrao agentgateway: matriz esconde skill proibida do card, em
    vez de o modelo descobrir no -32003). Sem chamador (descoberta
    publica em localhost) e principal veem o card completo."""
    card = json.loads(json.dumps(AGENT_CARD))
    if chamador is not None and chamador.get("skills") is not None:
        permitidas = set(chamador["skills"])
        card["skills"] = [s for s in card["skills"]
                          if s["id"] in permitidas]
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

    def __init__(self, addr, handler, manager, token_bytes,
                 chamadores=None, max_conexoes=MAX_CONEXOES,
                 max_streams=MAX_STREAMS, stream_max_seg=STREAM_MAX_SEG,
                 request_deadline_seg=REQUEST_DEADLINE_SEG):
        self.manager = manager
        self.token_bytes = token_bytes
        self.chamadores = chamadores or []
        self.max_streams = max(1, int(max_streams))
        self.stream_max_seg = max(0.1, float(stream_max_seg))
        self.request_deadline_seg = max(0.1, float(request_deadline_seg))
        self._sema_conexoes = threading.BoundedSemaphore(
            max(1, int(max_conexoes)))
        self._sema_streams = threading.BoundedSemaphore(self.max_streams)
        super().__init__(addr, handler)

    def process_request(self, request, client_address):
        if not self._sema_conexoes.acquire(blocking=False):
            try:
                corpo = b'{"error":"servidor ocupado, tente de novo"}'
                request.sendall(
                    b"HTTP/1.0 503 Service Unavailable\r\n"
                    b"Content-Type: application/json; charset=utf-8\r\n"
                    b"Cache-Control: no-store\r\n"
                    b"Content-Length: " + str(len(corpo)).encode()
                    + b"\r\n\r\n" + corpo)
            except OSError:
                pass
            self.shutdown_request(request)
            log("conexao recusada: teto de conexoes simultaneas")
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._sema_conexoes.release()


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
        self._timer_deadline = threading.Timer(
            self.server.request_deadline_seg, self._prazo_estourado)
        self._timer_deadline.daemon = True
        self._timer_deadline.start()

    def _prazo_estourado(self):
        # Deadline absoluto: fecha o socket mesmo com byte gotejando.
        # Quem estava lendo/escrevendo cai em OSError, ja tratado.
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        log("conexao fechada: deadline absoluto de requisicao")

    def _cancelar_deadline(self):
        timer = getattr(self, "_timer_deadline", None)
        if timer is not None:
            timer.cancel()
            self._timer_deadline = None

    def finish(self):
        self._cancelar_deadline()
        super().finish()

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

    def _send_card(self, obj):
        """Agent-card com ETag forte (sha256 do corpo exato) + GET
        condicional (novidades-harness #7). O card varia por chamador
        (rodada 26), entao: Cache-Control private (nunca cache
        compartilhado) + no-cache (guardar pode, revalidar tem que) +
        Vary: Authorization. Como o ETag sai do corpo da variante,
        ETag de uma variante nunca da 304 em outra. Demais rotas
        seguem no-store via _send_json."""
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        etag = '"' + hashlib.sha256(body).hexdigest() + '"'
        inm = self.headers.get("If-None-Match") or ""
        candidatos = [c.strip() for c in inm.split(",") if c.strip()]
        casa = any(c == "*" or c.removeprefix("W/") == etag
                   for c in candidatos)
        try:
            self.send_response(304 if casa else 200)
            self.send_header("Content-Type",
                             "application/json; charset=utf-8")
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "private, no-cache")
            self.send_header("Vary", "Authorization")
            self.send_header("X-Content-Type-Options", "nosniff")
            if not casa:
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if not casa and self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        return 304 if casa else 200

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
            self._chamador = None
            return False
        provided = parts[1].strip().encode("utf-8", "replace")
        self._chamador = autenticar(provided, self.server.token_bytes,
                                     self.server.chamadores)
        return self._chamador is not None

    # -- GET ---------------------------------------------------------------
    def do_GET(self):
        path = urlsplit(self.path).path
        if not self._host_allowed():
            self._send_json(403, {"error": "host nao permitido"})
            log("GET bloqueado por Host")
            return
        if path == "/.well-known/agent-card.json":
            # Authorization apresentado tem que valer: token errado nao
            # cai pro card publico completo (seria furar o filtro).
            if self.headers.get("Authorization"):
                if not self._auth_ok():
                    self._send_json(401, {"error": "unauthorized"})
                    log("GET card com token invalido -> 401")
                    return
                status = self._send_card(_agent_card(self._chamador))
            else:
                status = self._send_card(_agent_card())
            log(f"GET card -> {status}")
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
                    self.server.manager.get(task_id, chamador=getattr(self, "_chamador", None)) is None:
                self._send_json(200, _rpc_error(
                    req.get("id"), -32001, "tarefa nao encontrada"))
                return
        if not self.server._sema_streams.acquire(blocking=False):
            self._send_json(503, {"error": "teto de streams simultaneos; "
                                           "use GetTask",
                                  "maxStreams": self.server.max_streams})
            log(f"POST /a2a SSE {method} recusado: teto de streams")
            return
        try:
            # Stream aceito sai do deadline de requisicao; o teto dele
            # e STREAM_MAX_SEG (rodada 34).
            self._cancelar_deadline()
            self.connection.settimeout(None)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            last_state = None
            last_beat = time.monotonic()
            prazo = last_beat + self.server.stream_max_seg
            while True:
                if time.monotonic() >= prazo:
                    # Stream nao e eterno: fecha e o cliente reassina
                    # ou usa GetTask (fonte da verdade).
                    log(f"POST /a2a SSE {method} task={task_id[:8]} "
                        "fechado por duracao maxima")
                    break
                snap = self.server.manager.get(task_id, chamador=getattr(self, "_chamador", None))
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
        finally:
            self.server._sema_streams.release()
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
            if skill is not None and skill not in SKILLS_CONHECIDAS:
                return (_rpc_error(rid, -32602, "skill desconhecida"),
                        method_tag, None)
            chamador = getattr(self, "_chamador", None)
            if not skill_permitida(chamador, skill):
                log("POST /a2a skill fora da allowlist do chamador")
                return (_rpc_error(
                    rid, -32003,
                    "skill nao permitida para este chamador"),
                    method_tag, None)
            echo = bool(meta.get("x-hella-echo"))
            try:
                echo_delay = min(10.0, max(0.0, float(
                    meta.get("x-hella-echo-delay", 0.6))))
            except (TypeError, ValueError):
                echo_delay = 0.6
            snap, err = self.server.manager.submit(
                prompt, history_message, context_id, skill=skill,
                echo=echo, echo_delay=echo_delay, chamador=chamador)
            if err:
                return _rpc_error(rid, -32000, err), method_tag, None
            return ({"jsonrpc": "2.0", "id": rid, "result": snap},
                    method_tag, snap["id"][:8])

        if method in ("ListTasks", "tasks/list"):
            tasks = self.server.manager.list_tasks(
                limit=params.get("limit", 20), state=params.get("state"),
                chamador=getattr(self, "_chamador", None))
            return ({"jsonrpc": "2.0", "id": rid,
                     "result": {"tasks": tasks}}, method_tag, None)

        if method in ("GetTask", "tasks/get"):
            task_id = params.get("id") or params.get("taskId")
            if not isinstance(task_id, str) or not task_id:
                return _rpc_error(rid, -32602, "id da tarefa obrigatorio"), method_tag, None
            snap = self.server.manager.get(task_id, chamador=getattr(self, "_chamador", None))
            if snap is None:
                return _rpc_error(rid, -32001, "tarefa nao encontrada"), method_tag, None
            return ({"jsonrpc": "2.0", "id": rid, "result": snap},
                    method_tag, task_id[:8])

        if method in ("CancelTask", "tasks/cancel"):
            task_id = params.get("id") or params.get("taskId")
            if not isinstance(task_id, str) or not task_id:
                return _rpc_error(rid, -32602, "id da tarefa obrigatorio"), method_tag, None
            snap, err = self.server.manager.cancel(task_id, chamador=getattr(self, "_chamador", None))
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
        chamadores = carregar_chamadores()
        server = A2AServer((HOST, PORT), A2AHandler,
                           manager=manager,
                           token_bytes=token.encode("utf-8"),
                           chamadores=chamadores)
    except OSError as exc:
        log(f"falha ao abrir {HOST}:{PORT}: {type(exc).__name__}")
        print(f"hella-a2a: falha ao abrir {HOST}:{PORT}", file=sys.stderr)
        return 1
    log(f"servidor iniciado em {HOST}:{PORT} "
        f"(pid={os.getpid()}, card=/.well-known/agent-card.json, auth=bearer, "
        f"chamadores_restritos={len(chamadores)})")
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
