#!/usr/bin/env python3
"""Ledger de proveniencia do gate do Protocolo Cérbero (passo 2, DeepSeek 4/6).

JSONL append-only com cadeia de hash (prev_hash -> hash), schema v2:
  {"seq","ts","session_id","task_id","event","tool_call_id","tool_name",
   "cmd","exit_code","output_sha256","artifacts":[{"path","sha256","size",
   "op":write|read|touch}],"receipt"?,"prev_hash","hash"}

Escritor separado: quem escreve e o HOOK do gate (este modulo/CLI, chamado
logo apos cada tool-call), nunca o caminho de escrita do agente. O hook
calcula o sha256 dos artefatos no momento da chamada; mtime nunca e
criterio. prova_ref passa a ser o SEQ (inteiro) de um evento; texto livre
e rejeitado por validate_proof_ref.

LIMITE HONESTO (declarado, nao vendido como seguro): numa maquina de
usuario unico onde o agente roda shell como o mesmo usuario, prova
criptografica contra o proprio agente e impossivel — ele pode chamar o
escritor ou reescrever o arquivo inteiro recalculando a cadeia. O objetivo
realista e tornar a forja deliberada, trabalhosa e DETECTAVEL: linha
injetada/editada quebra a cadeia e o validador recusa (exit 3,
ledger_tampered). Schema valido nao e autenticidade.

Convencao de exit: 0 ok; 2 verificacao indisponivel (arquivo ausente/
ilegivel); 3 integridade violada (cadeia quebrada).

Uso (hook):
  ledger.py append --ledger L --session S --task T --base-dir DIR \
      --event-json '{"event":"tool_call","tool_name":"write","cmd":"...",
                     "exit_code":0,"output":"...",
                     "artifacts":[{"path":"relatorio.md","op":"write"}]}'
  ledger.py validate --ledger L
  ledger.py show --ledger L
"""
import argparse, hashlib, json, os, stat, sys, uuid
from datetime import datetime, timezone

import leitura_gate

GENESIS = "0" * 64
EVENTOS = ("tool_call", "user_msg", "pending_attempt", "gate_decision")
OPS = ("write", "read", "touch")


def _canon(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def _sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def event_hash(ev):
    """Hash do evento sem o campo hash (prev_hash entra no calculo)."""
    corpo = {k: v for k, v in ev.items() if k != "hash"}
    return _sha_bytes(_canon(corpo).encode("utf-8"))


def sha256_regular(path):
    """(sha256, size) streaming de arquivo regular, ou None.

    Rodada 54: hash era f.read() inteiro (64 MiB = pico ~81 MB) e abrir
    FIFO/device travava/lia sem fim. So regular (symlink p/ regular
    vale; p/ FIFO/device nao), checado no fd com O_NONBLOCK; memoria
    O(pedaco), nunca O(arquivo)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        h, size = hashlib.sha256(), 0
        with os.fdopen(fd, "rb") as f:
            fd = None
            for pedaco in iter(lambda: f.read(1024 * 1024), b""):
                h.update(pedaco); size += len(pedaco)
    finally:
        if fd is not None:
            os.close(fd)
    return h.hexdigest(), size


def hash_artifact(base_dir, path, op):
    full = os.path.join(base_dir, path) if base_dir else path
    resultado = sha256_regular(full)
    if resultado is None:
        # ausente ou especial (FIFO/device/symlink p/ especial): nunca
        # vira prova de conteudo -- sha None reprova na saida.
        return {"path": path, "sha256": None, "size": None, "op": op,
                "missing": True}
    sha, size = resultado
    return {"path": path, "sha256": sha, "size": size, "op": op}


def read_events(path):
    """(eventos, erros). Linha corrompida vira erro, nao some."""
    eventos, erros = [], []
    if not os.path.exists(path):
        return eventos, [f"ledger ausente: {path}"]
    try:
        # Rodada 57: FIFO travava e linha gigante estourava RAM.
        linhas = leitura_gate.ler_linhas_jsonl(
            path, 1024 * 1024, 128 * 1024 * 1024)
    except (ValueError, UnicodeDecodeError) as e:
        return [], [f"ledger ilegivel: {e}"]
    if True:
        for i, ln in linhas:
            if not ln.strip():
                continue
            try:
                ev = json.loads(ln)
            except json.JSONDecodeError as e:
                erros.append(f"linha {i}: JSON invalido ({e.msg})")
                continue
            if not isinstance(ev, dict):
                erros.append(f"linha {i}: evento nao e objeto")
                continue
            eventos.append(ev)
    return eventos, erros


def validate_chain(path):
    """Valida por recalculo: seq 1..n, prev_hash encadeado, hash confere,
    schema v2 por tipo de evento. Retorna (ok, erros, eventos)."""
    eventos, erros = read_events(path)
    if erros:
        return False, erros, eventos
    prev = GENESIS
    for i, ev in enumerate(eventos, 1):
        for campo in ("seq", "ts", "session_id", "task_id", "event",
                      "prev_hash", "hash"):
            if campo not in ev:
                erros.append(f"seq {i}: campo obrigatorio ausente: {campo}")
        if ev.get("seq") != i:
            erros.append(f"linha {i}: seq={ev.get('seq')!r}, esperado {i}")
        if ev.get("prev_hash") != prev:
            erros.append(f"seq {i}: prev_hash nao encadeia com o anterior")
        if "hash" in ev and ev["hash"] != event_hash(ev):
            erros.append(f"seq {i}: hash nao confere (linha adulterada)")
        if ev.get("event") not in EVENTOS:
            erros.append(f"seq {i}: event desconhecido {ev.get('event')!r}")
        if ev.get("event") == "tool_call":
            for campo in ("tool_call_id", "tool_name", "cmd", "exit_code",
                          "output_sha256", "artifacts"):
                if campo not in ev:
                    erros.append(f"seq {i}: tool_call sem {campo}")
            for art in ev.get("artifacts") or []:
                if not isinstance(art, dict) or "path" not in art \
                        or "sha256" not in art or art.get("op") not in OPS:
                    erros.append(f"seq {i}: artefato invalido {art!r}")
        prev = ev.get("hash", prev)
    return not erros, erros, eventos


def validate_proof_ref(prova_ref, eventos):
    """prova_ref = seq inteiro de evento existente. Texto livre rejeitado.
    Retorna (evento|None, reason_code|None)."""
    if isinstance(prova_ref, bool) or not isinstance(prova_ref, int):
        return None, "invalid_proof_ref"
    for ev in eventos:
        if ev.get("seq") == prova_ref:
            return ev, None
    return None, "invalid_proof_ref"


class LedgerWriter:
    """Escritor do hook. Unico caminho legitimo de escrita do ledger."""

    def __init__(self, path, session_id, task_id, base_dir=None):
        self.path = path
        self.session_id = session_id
        self.task_id = task_id
        self.base_dir = base_dir

    def create(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        if not os.path.exists(self.path):
            open(self.path, "a", encoding="utf-8").close()

    def _tail(self):
        eventos, erros = read_events(self.path)
        if erros and eventos == [] and not os.path.exists(self.path):
            return 0, GENESIS
        if not eventos:
            return 0, GENESIS
        ultimo = eventos[-1]
        return int(ultimo["seq"]), ultimo["hash"]

    def _append(self, ev):
        seq, prev = self._tail()
        ev.update({"seq": seq + 1,
                   "ts": datetime.now(timezone.utc).isoformat(),
                   "session_id": self.session_id, "task_id": self.task_id,
                   "prev_hash": prev})
        ev["hash"] = event_hash(ev)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(_canon(ev) + "\n")
        return ev["seq"]

    def append_tool_call(self, tool_name, cmd, exit_code, output="",
                         artifacts=None, receipt=None, tool_call_id=None):
        ev = {"event": "tool_call",
              "tool_call_id": tool_call_id or uuid.uuid4().hex[:16],
              "tool_name": tool_name, "cmd": cmd, "exit_code": exit_code,
              "output_sha256": _sha_bytes((output or "").encode("utf-8")),
              "artifacts": [hash_artifact(self.base_dir, a["path"], a["op"])
                            for a in (artifacts or [])]}
        if receipt:
            ev["receipt"] = receipt
        return self._append(ev)

    def append_event(self, event, **campos):
        if event not in EVENTOS:
            raise ValueError(f"event desconhecido: {event!r}")
        return self._append({"event": event, **campos})


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    ap = sub.add_parser("append")
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--session", required=True)
    ap.add_argument("--task", required=True)
    ap.add_argument("--base-dir")
    ap.add_argument("--event-json", required=True)
    va = sub.add_parser("validate"); va.add_argument("--ledger", required=True)
    sh = sub.add_parser("show"); sh.add_argument("--ledger", required=True)
    a = p.parse_args(argv)

    if a.cmd == "append":
        try:
            dados = json.loads(a.event_json)
        except json.JSONDecodeError as e:
            print("RECUSADO event-json invalido:", e, file=sys.stderr)
            return 2
        writer = LedgerWriter(a.ledger, a.session, a.task, base_dir=a.base_dir)
        writer.create()
        if dados.get("event") == "tool_call":
            seq = writer.append_tool_call(
                tool_name=dados["tool_name"], cmd=dados.get("cmd", ""),
                exit_code=dados.get("exit_code", 0),
                output=dados.get("output", ""),
                artifacts=dados.get("artifacts"),
                receipt=dados.get("receipt"),
                tool_call_id=dados.get("tool_call_id"))
        else:
            campos = {k: v for k, v in dados.items() if k != "event"}
            seq = writer.append_event(dados["event"], **campos)
        print(json.dumps({"seq": seq}))
        return 0

    if not os.path.exists(a.ledger):
        print(f"verification_unavailable: ledger ausente {a.ledger}",
              file=sys.stderr)
        return 2
    ok, erros, eventos = validate_chain(a.ledger)
    if a.cmd == "show":
        for ev in eventos:
            print(_canon(ev))
        return 0 if ok else 3
    for e in erros:
        print("FAIL", e)
    print(f"ledger: {'cadeia valida' if ok else 'CADEIA QUEBRADA'} "
          f"({len(eventos)} evento(s))")
    return 0 if ok else 3


if __name__ == "__main__":
    raise SystemExit(main())
