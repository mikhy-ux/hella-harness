#!/usr/bin/env python3
"""Runner ponta a ponta do gate do Protocolo Cérbero (fiacao, frente A).

Fluxo: intake congelado (pedido literal + entregaveis) -> passos
executados via hook (escritas detectadas por snapshot, nunca
declaradas) -> claims DERIVADOS do ledger (entregavel file com `path`
casa com o ultimo evento tool_call que escreveu esse path; sem evento,
sem claim) -> gate_saida.evaluate -> relatorio com status derivado.

Contrato de exit (furo 6 do DeepSeek: exit 0 != feito):
  0  status feito (e ancorado, se --ancorar)
  4  parcial
  2  verification_unavailable (ledger ausente, juiz exigido sem juiz,
     ancora pedida e nao confirmada)
  3  integridade (ledger/intake adulterado, ancora divergente)
  90 falha do hook/runner (fail-closed, missao nao confiavel)
  Modo --sombra: nao bloqueia (exit 0), registra cobertura em
  sombra.jsonl; falha do hook continua 90 (sombra mede, nao finge).

Spec JSON:
  {"task_id","session_id"?,"request_raw",
   "deliverables":[{"id","texto","tipo","modo"?,"path"?}],
   "base_dir","watch":[DIR...],
   "passos":[{"cmd":[...]} | {"shell":"..."} |
             {"direto":[...]} |          # fora do hook: furo medido
             {"registrar":{...}}],       # evento externo capturado
   "respostas":{"<id answer>":"texto"}?,
   "agent_comment"?,"judge_required"?}
Ledger/store padrao: <base_dir>/.gate/ (fora da contagem de cobertura).

Uso:
  missao.py run --spec spec.json [--sombra] [--ancorar]
                [--ledger L] [--store DIR] [--sombra-arquivo F]
"""
import argparse, json, os, sys, uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gate_saida
import hook as hook_mod
import intake as intake_mod
import ledger as ledger_mod
import sombra as sombra_mod


def derivar_claims(deliverables, eventos, respostas=None):
    """Claims so do ledger: sem evento correspondente, sem claim
    (gate devolve no_claim/parcial — claim sem execucao nao passa)."""
    respostas = respostas or {}
    claims = []
    tool_calls = [e for e in eventos if e.get("event") == "tool_call"]
    for d in deliverables:
        claim = {"deliverable_id": d["id"], "prova_ref": None}
        if d["tipo"] == "file":
            path = d.get("path")
            ops = ("read", "write") if d.get("modo") == "analisar" \
                else ("write",)
            candidatos = []
            for ev in tool_calls:
                for art in ev.get("artifacts") or []:
                    if art.get("op") in ops and \
                            (path is None or art.get("path") == path):
                        candidatos.append((ev["seq"], art["path"]))
            if path:
                if candidatos:
                    claim["prova_ref"] = candidatos[-1][0]
                    claim["cited_path"] = path
            elif len({p for _, p in candidatos}) == 1:
                # sem path declarado: so deriva se inequivoco
                claim["prova_ref"] = candidatos[-1][0]
                claim["cited_path"] = candidatos[-1][1]
        elif d["tipo"] in ("message", "external_state"):
            com_recibo = [e for e in tool_calls if e.get("receipt")]
            if com_recibo:
                claim["prova_ref"] = com_recibo[-1]["seq"]
        elif d["tipo"] == "answer":
            if respostas.get(d["id"]):
                claim["answer_text"] = respostas[d["id"]]
        claims.append(claim)
    return claims


def run_missao(spec, sombra=False, ancorar=False, ledger_path=None,
               store_dir=None, sombra_arquivo=None):
    """Retorna (relatorio_dict, exit_code)."""
    base_dir = os.path.abspath(spec["base_dir"])
    watch = [os.path.join(base_dir, w) if not os.path.isabs(w) else w
             for w in (spec.get("watch") or [base_dir])]
    gate_dir = os.path.join(base_dir, ".gate")
    ledger_path = ledger_path or os.path.join(gate_dir, "ledger.jsonl")
    store_dir = store_dir or gate_dir
    session = spec.get("session_id") or uuid.uuid4().hex[:16]
    task = spec["task_id"]

    record = intake_mod.freeze(store_dir, task, spec["request_raw"],
                               spec["deliverables"])
    writer = ledger_mod.LedgerWriter(ledger_path, session, task,
                                     base_dir=base_dir)
    writer.create()
    excluir = [ledger_path, intake_mod._path(store_dir, task)]

    antes = hook_mod.snapshot(watch, base_dir, excluir=excluir)
    passos_log, escritas_hook = [], set()
    for i, passo in enumerate(spec.get("passos") or []):
        if "registrar" in passo:
            r = passo["registrar"]
            res = hook_mod.registrar(
                ledger_path, session, task, base_dir,
                r.get("tool_name", "externo"), r.get("cmd", ""),
                r.get("exit_code", 0), r.get("output", ""),
                r.get("receipt"), r.get("artifacts"))
            passos_log.append({"passo": i, "via": "registrar", **res})
        elif "direto" in passo:
            # Fora do hook de proposito (medir cobertura na sombra).
            # Em modo normal o entregavel assim escrito nao tem prova
            # no ledger e o gate rebaixa: o furo aparece, nao passa.
            # Saida descartada, mas drenada sob teto (rodada 55):
            # PIPE sem ler travaria, capture inteiro estouraria RAM.
            res = hook_mod.executar_limitado(
                passo["direto"], cwd=base_dir, mesclar_stderr=True,
                teto=64 * 1024)
            passos_log.append({"passo": i, "via": "direto",
                               "exit_code": res["exit_code"]})
        else:
            shell = "shell" in passo
            res = hook_mod.run_cmd(
                ledger_path, session, task, base_dir, watch,
                passo["shell"] if shell else passo["cmd"], shell=shell)
            escritas_hook.update(res["writes"])
            passos_log.append({"passo": i, "via": "hook",
                               "seq": res["seq"],
                               "exit_code": res["exit_code"],
                               "writes": res["writes"],
                               "removed": res["removed"]})
    depois = hook_mod.snapshot(watch, base_dir, excluir=excluir)
    escritas_totais, _, _ = hook_mod.diff_snapshot(antes, depois)
    cobertura = (len(escritas_hook & set(escritas_totais))
                 / len(escritas_totais)) if escritas_totais else 1.0

    _, _, eventos = ledger_mod.validate_chain(ledger_path)
    claims = derivar_claims(record["deliverables"], eventos,
                            spec.get("respostas"))
    juiz = None
    if spec.get("judge_required"):
        import juiz_real
        juiz = juiz_real.criar_juiz()
    result, gate_exit = gate_saida.evaluate(
        record, ledger_path, claims,
        agent_comment=spec.get("agent_comment", ""),
        judge=juiz, judge_required=bool(spec.get("judge_required")),
        base_dir=base_dir)

    ancora_info, ancora_exit = None, 0
    if ancorar:
        try:
            ancora_info = hook_mod.ancorar(ledger_path)
        except hook_mod.HookError as e:
            ancora_info = {"erro": str(e)}
            ancora_exit = 3 if "cadeia quebrada" in str(e) else 2

    if gate_exit == 3 or ancora_exit == 3:
        exit_code = 3
    elif gate_exit == 2 or ancora_exit == 2:
        exit_code = 2
    elif result["status"] == "feito":
        exit_code = 0
    else:
        exit_code = 4

    relatorio = {"task_id": task, "session_id": session,
                 "status": result["status"],
                 "reason_code": result["reason_code"],
                 "decision": result["decision"],
                 "deliverables": result["deliverables"],
                 "claims_derivados": claims, "passos": passos_log,
                 "cobertura": cobertura,
                 "escritas_via_hook": sorted(escritas_hook),
                 "escritas_totais": escritas_totais,
                 "ledger": ledger_path, "ancora": ancora_info,
                 "sombra": sombra, "report": result["report"]}
    if sombra:
        linha = sombra_mod.registrar_missao(
            {"task_id": task, "session_id": session,
             "escritas_via_hook": len(escritas_hook & set(escritas_totais)),
             "escritas_totais": len(escritas_totais),
             "status_calculado": result["status"],
             "reason_code": result["reason_code"]},
            arquivo=sombra_arquivo)
        relatorio["sombra_registro"] = linha
        return relatorio, 0  # sombra nao bloqueia
    return relatorio, exit_code


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="sub", required=True)
    r = sub.add_parser("run")
    r.add_argument("--spec", required=True)
    r.add_argument("--sombra", action="store_true")
    r.add_argument("--ancorar", action="store_true")
    r.add_argument("--ledger")
    r.add_argument("--store")
    r.add_argument("--sombra-arquivo")
    a = p.parse_args(argv)
    try:
        spec = ledger_mod.leitura_gate.ler_json_limitado(a.spec)
        relatorio, exit_code = run_missao(
            spec, sombra=a.sombra, ancorar=a.ancorar,
            ledger_path=a.ledger, store_dir=a.store,
            sombra_arquivo=a.sombra_arquivo)
    except hook_mod.HookError as e:
        print(f"MISSAO FALHOU (hook, fail-closed): {e}", file=sys.stderr)
        return 90
    except (ValueError, KeyError, OSError, json.JSONDecodeError) as e:
        print(f"MISSAO FALHOU (spec/intake): {e}", file=sys.stderr)
        return 90
    print(relatorio.pop("report"))
    print(f"Cobertura de escritas via hook: {relatorio['cobertura']:.0%} "
          f"({len(relatorio['escritas_via_hook'])}/"
          f"{len(relatorio['escritas_totais'])})")
    if relatorio.get("ancora"):
        print(f"Ancora: {json.dumps(relatorio['ancora'], ensure_ascii=False)}")
    print("MISSAO_JSON " + json.dumps(relatorio, ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
