#!/usr/bin/env python3
"""Modo sombra do gate do Protocolo Cérbero (fiacao, frente A 2026-12-25).

Ordem do DeepSeek: hook ligado -> rodar em sombra medindo cobertura
antes de bloquear. Cada missao registra uma linha em sombra.jsonl:
{ts, task_id, session_id, escritas_via_hook, escritas_totais,
cobertura, status_calculado, bloqueou: false, ...}. Cobertura =
escritas observadas via hook / escritas totais detectadas no watch
durante a missao (snapshot inicio x fim). Cobertura < 1 = houve
escrita fora do hook: e exatamente o furo que o modo sombra existe
para medir, nao para esconder.

Uso:
  sombra.py resumo [--arquivo sombra.jsonl]
  (registro e feito por missao.py --sombra, via registrar_missao)
"""
import argparse, json, os, sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import leitura_gate

PADRAO = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      "sombra.jsonl")


def caminho_padrao():
    return os.environ.get("GATE_SOMBRA") or PADRAO


def registrar_missao(registro, arquivo=None):
    """Append de uma missao. cobertura calculada aqui, nao declarada."""
    arquivo = arquivo or caminho_padrao()
    via = int(registro.get("escritas_via_hook") or 0)
    total = int(registro.get("escritas_totais") or 0)
    linha = dict(registro)
    linha.setdefault("ts", datetime.now(timezone.utc).isoformat())
    linha["cobertura"] = (via / total) if total else 1.0
    linha["bloqueou"] = False
    os.makedirs(os.path.dirname(os.path.abspath(arquivo)), exist_ok=True)
    with open(arquivo, "a", encoding="utf-8") as f:
        f.write(json.dumps(linha, ensure_ascii=False) + "\n")
    return linha


def ler(arquivo=None):
    arquivo = arquivo or caminho_padrao()
    if not os.path.exists(arquivo):
        return []
    return [json.loads(ln) for _n, ln in
            leitura_gate.ler_linhas_jsonl(
                arquivo, 256 * 1024, 64 * 1024 * 1024) if ln.strip()]


def resumo(arquivo=None):
    missoes = ler(arquivo)
    via = sum(m.get("escritas_via_hook") or 0 for m in missoes)
    total = sum(m.get("escritas_totais") or 0 for m in missoes)
    status = {}
    for m in missoes:
        status[m.get("status_calculado")] = \
            status.get(m.get("status_calculado"), 0) + 1
    return {"missoes": len(missoes), "escritas_via_hook": via,
            "escritas_totais": total,
            "cobertura_agregada": (via / total) if total else None,
            "status_calculado": status,
            "missoes_cobertura_incompleta":
                sum(1 for m in missoes if (m.get("cobertura") or 1) < 1)}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="sub", required=True)
    r = sub.add_parser("resumo")
    r.add_argument("--arquivo")
    a = p.parse_args(argv)
    print(json.dumps(resumo(a.arquivo), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
