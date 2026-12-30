#!/usr/bin/env python3
"""Intake do gate do Protocolo Cérbero (passo 1, DeepSeek secoes 4/6).

Lista de entregaveis extraida do pedido literal e CONGELADA antes do
trabalho: {task_id, request_raw, request_raw_sha256,
deliverables[{id,texto,tipo:file|message|external_state|answer,modo?}],
frozen_at, deliverables_sha256}. O agente pode propor a lista, mas ela
congela no intake; entregavel fora da lista nao conta para o status
(pode aparecer como comentario). Sem lista -> gate_saida devolve parcial
reason_code=no_deliverables (nunca "feito" sobre itens escolhidos depois).

Congelar de novo a mesma task_id com conteudo diferente e recusado
(frozen e frozen); recongelar identico devolve o registro existente.

Uso:
  intake.py freeze --store DIR --task-id T --request "pedido literal" \
      --deliverables '[{"id":"d1","texto":"...","tipo":"file"}]'
  intake.py show --store DIR --task-id T
Exit: 0 ok, 1 erro de validacao/conflito.
"""
import argparse, hashlib, json, os, sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import leitura_gate

TIPOS = ("file", "message", "external_state", "answer")
MODOS = ("produzir", "analisar")


def _sha(texto):
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def _canon(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def validate_deliverables(deliverables):
    erros = []
    if not isinstance(deliverables, list):
        return ["deliverables nao e lista"]
    ids = set()
    for d in deliverables:
        if not isinstance(d, dict):
            erros.append(f"entregavel nao e objeto: {d!r}")
            continue
        if not str(d.get("id") or "").strip():
            erros.append("entregavel sem id")
        elif d["id"] in ids:
            erros.append(f"id duplicado: {d['id']}")
        ids.add(d.get("id"))
        if not str(d.get("texto") or "").strip():
            erros.append(f"{d.get('id')}: texto vazio")
        if d.get("tipo") not in TIPOS:
            erros.append(f"{d.get('id')}: tipo invalido {d.get('tipo')!r} "
                         f"(esperado {TIPOS})")
        if d.get("modo") is not None and d["modo"] not in MODOS:
            erros.append(f"{d.get('id')}: modo invalido {d['modo']!r}")
    return erros


def _path(store_dir, task_id):
    seguro = "".join(c if c.isalnum() or c in "-_." else "_" for c in task_id)
    return os.path.join(store_dir, f"intake-{seguro}.json")


def freeze(store_dir, task_id, request_raw, deliverables):
    """Congela e persiste. Levanta ValueError em validacao/conflito."""
    if not str(task_id or "").strip():
        raise ValueError("task_id obrigatorio")
    if not str(request_raw or "").strip():
        raise ValueError("request_raw (pedido literal) obrigatorio")
    erros = validate_deliverables(deliverables)
    if erros:
        raise ValueError("; ".join(erros))
    record = {
        "task_id": task_id,
        "request_raw": request_raw,
        "request_raw_sha256": _sha(request_raw),
        "deliverables": deliverables,
        "deliverables_sha256": _sha(_canon(deliverables)),
        "frozen_at": datetime.now(timezone.utc).isoformat(),
    }
    os.makedirs(store_dir, exist_ok=True)
    path = _path(store_dir, task_id)
    if os.path.exists(path):
        existente = leitura_gate.ler_json_limitado(path)
        if not isinstance(existente, dict):
            raise ValueError(f"intake existente invalido: {path}")
        if (existente.get("request_raw_sha256") == record["request_raw_sha256"]
                and existente.get("deliverables_sha256")
                == record["deliverables_sha256"]):
            return existente
        raise ValueError(
            f"intake de {task_id} ja congelado com outro conteudo; "
            "lista nao muda depois do intake (nova task_id para novo pedido)")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return record


def load(store_dir, task_id):
    path = _path(store_dir, task_id)
    if not os.path.exists(path):
        return None
    return leitura_gate.ler_json_limitado(path)


def verify_record(record):
    """Reconfere hashes do registro (adulteracao do intake detectavel)."""
    if not isinstance(record, dict):
        return ["intake nao e objeto"]
    erros = []
    if record.get("request_raw_sha256") != _sha(record.get("request_raw") or ""):
        erros.append("request_raw_sha256 nao confere")
    if record.get("deliverables_sha256") != _sha(
            _canon(record.get("deliverables"))):
        erros.append("deliverables_sha256 nao confere")
    erros += validate_deliverables(record.get("deliverables"))
    return erros


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    fr = sub.add_parser("freeze")
    fr.add_argument("--store", required=True)
    fr.add_argument("--task-id", required=True)
    fr.add_argument("--request", required=True)
    fr.add_argument("--deliverables", required=True,
                    help="JSON: [{id,texto,tipo,modo?}]")
    sh = sub.add_parser("show")
    sh.add_argument("--store", required=True)
    sh.add_argument("--task-id", required=True)
    a = p.parse_args(argv)
    try:
        if a.cmd == "freeze":
            record = freeze(a.store, a.task_id, a.request,
                            json.loads(a.deliverables))
        else:
            record = load(a.store, a.task_id)
            if record is None:
                print("intake nao encontrado", file=sys.stderr)
                return 1
    except (ValueError, json.JSONDecodeError) as e:
        print("RECUSADO", e, file=sys.stderr)
        return 1
    print(json.dumps(record, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
