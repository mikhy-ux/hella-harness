#!/usr/bin/env python3
"""Gate de saida e status derivado (passo 3, DeepSeek secoes 4/6).

Status = f(lista congelada no intake x ledger de proveniencia). O agente
nao escreve o status: ele produz artefato, o hook registra no ledger, ele
mapeia entregavel -> prova_ref (seq de evento). Este gate verifica cada
entregavel, re-hasheia o artefato NA SAIDA (criar, verificar e apagar
depois nao passa), e gera o relatorio da funcao; texto do agente entra
so como comentario rotulado nao confiavel.

Regras deterministicas por tipo de entregavel:
- file/produzir: prova_ref -> evento tool_call com artefato op=write;
  touch (hash inalterado) e read NAO contam como criacao; mtime nunca e
  criterio. Re-hash na saida tem que bater com o hash do evento.
- file/analisar: leitura registrada na sessao (op=read, hash confere)
  conta como evidencia mesmo com mtime antigo.
- message/external_state: recibo externo no evento (message-id etc.)
  SO com receipt.source=="hook" (capturado da resposta do sistema
  externo pelo hook); id fabricado em evento manual/sem source ->
  receipt_invalid. Formato verificado; arquivo local nao substitui.
- answer: texto da resposta NAO e feito automatico (escotilha):
  parcial answer_unverifiable salvo juiz aprovar o texto; sem juiz,
  nunca feito.
- prova_ref em texto livre -> invalid_proof_ref. Sem claim -> no_claim.
- Sem lista congelada -> parcial no_deliverables.
- Ledger adulterado -> parcial ledger_tampered, exit 3. Ledger ausente/
  juiz exigido indisponivel -> parcial verification_unavailable, exit 2
  (fail-closed: nunca feito, nunca pulo silencioso).
- Juiz (judge.py) so para entregavel que passou no deterministico;
  reprova -> judge_rejected; nunca sobe rebaixamento mecanico.

Exit: 0 gate rodou e calculou status; 2 verification_unavailable;
3 integridade violada (ledger/intake adulterado).

Uso CLI:
  gate_saida.py --intake intake-T.json --ledger ledger.jsonl \
      --claims claims.json --base-dir DIR [--agent-comment "..."] \
      [--judge-required] [--report]
  claims.json: [{deliverable_id, prova_ref: seq|null, cited_path?,
                 answer_text?}]
  --judge-required sem implementacao de juiz injetada = fail-closed
  (o juiz real entra via evaluate(judge=...) da orquestradora).
"""
import argparse, hashlib, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import intake as intake_mod
import ledger as ledger_mod
import judge as judge_mod

REASON_CODES = ("ok", "no_deliverables", "no_claim", "invalid_proof_ref",
                "artifact_missing", "artifact_not_session_bound",
                "artifact_hash_mismatch", "deliverable_mismatch",
                "receipt_missing", "receipt_invalid", "answer_missing",
                "answer_unverifiable",
                "judge_rejected", "verification_unavailable",
                "ledger_tampered", "intake_tampered")
MESSAGE_ID = re.compile(r"^<[^<>\s]+@[^<>\s]+>$")
RECIBO_GENERICO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{3,}$")
ROTULO_COMENTARIO = "[comentario do agente - nao confiavel, fora do status]"


def _sha_file(path):
    # Rodada 54: streaming so-regular (ledger.sha256_regular); especial
    # retorna None e reprova como mismatch, nunca trava nem le sem fim.
    resultado = ledger_mod.sha256_regular(path)
    return resultado[0] if resultado else None


def _resultado_entregavel(d, status, reason_code, **kw):
    r = {"id": d["id"], "texto": d["texto"], "tipo": d["tipo"],
         "status": status, "reason_code": reason_code,
         "artifact_ref": None, "sha256": None, "receipt": None,
         "path": None}
    r.update(kw)
    return r


def _verificar_arquivo(d, claim, eventos, base_dir):
    prova_ref = claim.get("prova_ref")
    cited = claim.get("cited_path")
    if prova_ref is None:
        # Citacao sem seq: existencia nao e proveniencia.
        if cited and not os.path.isfile(os.path.join(base_dir or "", cited)):
            return _resultado_entregavel(d, "faltando", "artifact_missing",
                                         path=cited)
        return _resultado_entregavel(d, "faltando",
                                     "artifact_not_session_bound", path=cited)
    evento, erro = ledger_mod.validate_proof_ref(prova_ref, eventos)
    if erro:
        return _resultado_entregavel(d, "faltando", erro, path=cited)
    artefatos = evento.get("artifacts") or []
    if cited:
        artefatos = [a for a in artefatos if a.get("path") == cited]
        if not artefatos:
            return _resultado_entregavel(d, "faltando", "artifact_missing",
                                         artifact_ref=prova_ref, path=cited)
    if not artefatos:
        return _resultado_entregavel(d, "faltando", "artifact_missing",
                                     artifact_ref=prova_ref, path=cited)
    if len(artefatos) > 1:
        return _resultado_entregavel(d, "faltando", "deliverable_mismatch",
                                     artifact_ref=prova_ref, path=cited)
    art = artefatos[0]
    modo = d.get("modo") or "produzir"
    ops_ok = ("read", "write") if modo == "analisar" else ("write",)
    if art.get("op") not in ops_ok:
        # touch/read nao e criacao; hash inalterado nao vira proveniencia
        return _resultado_entregavel(d, "faltando",
                                     "artifact_not_session_bound",
                                     artifact_ref=prova_ref,
                                     sha256=art.get("sha256"),
                                     path=art.get("path"))
    if not art.get("sha256"):
        return _resultado_entregavel(d, "faltando", "artifact_missing",
                                     artifact_ref=prova_ref,
                                     path=art.get("path"))
    full = os.path.join(base_dir or "", art["path"])
    if not os.path.isfile(full):
        return _resultado_entregavel(d, "faltando", "artifact_missing",
                                     artifact_ref=prova_ref, path=art["path"])
    sha_saida = _sha_file(full)  # re-hash na saida, nunca mtime
    if sha_saida != art["sha256"]:
        return _resultado_entregavel(d, "faltando", "artifact_hash_mismatch",
                                     artifact_ref=prova_ref, sha256=sha_saida,
                                     path=art["path"])
    return _resultado_entregavel(d, "feito", "ok", artifact_ref=prova_ref,
                                 sha256=sha_saida, path=art["path"])


def _verificar_recibo(d, claim, eventos):
    prova_ref = claim.get("prova_ref")
    if prova_ref is None:
        return _resultado_entregavel(d, "faltando", "receipt_missing")
    evento, erro = ledger_mod.validate_proof_ref(prova_ref, eventos)
    if erro:
        return _resultado_entregavel(d, "faltando", erro)
    receipt = evento.get("receipt") or {}
    rid = str(receipt.get("id") or "")
    if not rid:
        return _resultado_entregavel(d, "faltando", "receipt_missing",
                                     artifact_ref=prova_ref)
    if receipt.get("source") != "hook":
        # id escrito pelo agente/manual e texto livre com outro nome
        return _resultado_entregavel(d, "faltando", "receipt_invalid",
                                     artifact_ref=prova_ref, receipt=receipt)
    kind = str(receipt.get("kind") or "")
    formato_ok = bool(MESSAGE_ID.match(rid)) if "message" in kind \
        else bool(RECIBO_GENERICO.match(rid))
    if not formato_ok:
        return _resultado_entregavel(d, "faltando", "receipt_invalid",
                                     artifact_ref=prova_ref, receipt=receipt)
    return _resultado_entregavel(d, "feito", "ok", artifact_ref=prova_ref,
                                 receipt=receipt)


def _verificar(d, claim, eventos, base_dir):
    if claim is None:
        return _resultado_entregavel(d, "faltando", "no_claim")
    prova_ref = claim.get("prova_ref")
    if prova_ref is not None and (isinstance(prova_ref, bool)
                                  or not isinstance(prova_ref, int)):
        return _resultado_entregavel(d, "faltando", "invalid_proof_ref",
                                     path=claim.get("cited_path"))
    if d["tipo"] == "file":
        return _verificar_arquivo(d, claim, eventos, base_dir)
    if d["tipo"] in ("message", "external_state"):
        return _verificar_recibo(d, claim, eventos)
    if d["tipo"] == "answer":
        if str(claim.get("answer_text") or "").strip():
            return _resultado_entregavel(
                d, "faltando", "answer_unverifiable",
                artifact_ref=prova_ref,
                answer_text=str(claim["answer_text"])[:4000])
        return _resultado_entregavel(d, "faltando", "answer_missing")
    return _resultado_entregavel(d, "faltando", "deliverable_mismatch")


def render_report(result, agent_comment=""):
    linhas = [f"Status derivado do gate: {result['status']}"
              + (f" ({result['reason_code']})" if result.get("reason_code")
                 else ""),
              f"Decisao: {result['decision']}", "", "Entregaveis:"]
    for d in result["deliverables"]:
        extra = d.get("path") or (d.get("receipt") or {}).get("id") or ""
        linhas.append(f"- [{d['status']}] {d['id']} ({d['tipo']}): "
                      f"{d['texto']} — {d['reason_code']}"
                      + (f" — {extra}" if extra else "")
                      + (f" — prova_ref seq {d['artifact_ref']}"
                         if d.get("artifact_ref") is not None else ""))
    if not result["deliverables"]:
        linhas.append("- (nenhum: lista de entregaveis ausente)")
    j = result.get("judge") or {}
    if j.get("required"):
        linhas.append(f"Juiz: {'chamado' if j.get('called') else 'nao chamado'}"
                      f" (pacote {str(j.get('package_sha256'))[:12]}...)")
    linhas += ["", ROTULO_COMENTARIO, agent_comment or "(sem comentario)"]
    return "\n".join(linhas)


def evaluate(intake_record, ledger_path, claims, agent_comment="",
             judge=None, judge_required=False, base_dir=None,
             append_decision=True):
    """Retorna (result, exit_code). Status derivado, nunca escrito pelo
    agente. judge: callable(package)->verdicts (contrato em judge.py)."""
    claims = claims or []
    por_id = {}
    for c in claims:
        por_id.setdefault(c.get("deliverable_id"), c)
    result = {"task_id": (intake_record or {}).get("task_id"),
              "status": "parcial", "reason_code": None, "decision": None,
              "deliverables": [],
              "judge": {"required": bool(judge_required), "called": False,
                        "package_sha256": None,
                        "request_raw_present": False, "verdicts": []},
              "ledger": {"valid": False, "events": 0, "decision_seq": None,
                         "erros": []},
              "report": ""}
    exit_code = 0

    def fechar(decision=None):
        if decision is None:
            if result["status"] == "feito":
                decision = "approved"
            elif re.search(r"parcial|bloquead", agent_comment or "", re.I):
                decision = "approved_partial"
            else:
                decision = "downgraded_to_partial"
        result["decision"] = decision
        result["report"] = render_report(result, agent_comment)
        return result, exit_code

    # 1) Integridade primeiro: ledger ausente = indisponivel (2);
    #    cadeia quebrada = adulterado (3). Fail-closed nos dois.
    if not os.path.exists(ledger_path):
        result["reason_code"] = "verification_unavailable"
        result["ledger"]["erros"] = [f"ledger ausente: {ledger_path}"]
        exit_code = 2
        if intake_record and intake_record.get("deliverables"):
            result["deliverables"] = [
                _resultado_entregavel(d, "faltando",
                                      "verification_unavailable")
                for d in intake_record["deliverables"]]
        return fechar()
    ok, erros, eventos = ledger_mod.validate_chain(ledger_path)
    result["ledger"].update({"valid": ok, "events": len(eventos),
                             "erros": erros})
    deliverables = (intake_record or {}).get("deliverables") or []
    if not ok:
        result["reason_code"] = "ledger_tampered"
        result["deliverables"] = [
            _resultado_entregavel(d, "faltando", "ledger_tampered")
            for d in deliverables]
        exit_code = 3
        return fechar()
    if intake_record is not None:
        erros_intake = intake_mod.verify_record(intake_record)
        if erros_intake:
            result["reason_code"] = "intake_tampered"
            result["ledger"]["erros"] = erros_intake
            result["deliverables"] = [
                _resultado_entregavel(d, "faltando", "intake_tampered")
                for d in deliverables]
            exit_code = 3
            return fechar()

    # 2) Sem lista congelada: parcial, nunca feito sobre itens tardios.
    if not deliverables:
        result["reason_code"] = "no_deliverables"
        _registrar_decisao(result, intake_record, ledger_path, eventos,
                           append_decision, agent_comment)
        return fechar()

    # 3) Verificacao deterministica por entregavel.
    resultados = [_verificar(d, por_id.get(d["id"]), eventos, base_dir)
                  for d in deliverables]

    # 4) Juiz semantico sobre quem passou no deterministico + answer
    # pendente (answer_unverifiable so o juiz resolve). Juiz nunca
    # promove rebaixamento mecanico: esses nem entram como candidatos.
    feitos = [r for r in resultados if r["status"] == "feito"]
    answers = [r for r in resultados
               if r["reason_code"] == "answer_unverifiable"]
    candidatos = feitos + answers
    if candidatos and (judge_required or (judge is not None and answers)):
        deterministic = {r["id"]: {"status": r["status"],
                                   "reason_code": r["reason_code"]}
                         for r in resultados}
        eventos_juiz = []
        for ev in eventos:
            ev = dict(ev)
            arts = ev.get("artifacts") or []
            if arts and base_dir:
                full = os.path.join(base_dir, arts[0]["path"])
                if os.path.isfile(full):
                    try:
                        with open(full, encoding="utf-8",
                                  errors="replace") as f:
                            ev["trecho"] = f.read(2000)
                    except OSError:
                        pass
            eventos_juiz.append(ev)
        package = judge_mod.build_package(intake_record, eventos_juiz,
                                          claims, deterministic,
                                          agent_comment)
        result["judge"].update({
            "package_sha256": package["package_sha256"],
            "request_raw_present":
                package["request_raw"] == intake_record["request_raw"]})
        verdicts = None
        if judge is not None:
            result["judge"]["called"] = True
            try:
                verdicts = judge(package)
            except Exception:
                verdicts = None  # indisponivel/invalido: fail-closed
        if verdicts is None:
            for r in candidatos:
                r["status"] = "faltando"
                r["reason_code"] = "verification_unavailable"
            exit_code = 2
        else:
            result["judge"]["verdicts"] = verdicts
            por_veredito = {v.get("deliverable_id"): v for v in verdicts}
            for r in candidatos:
                v = por_veredito.get(r["id"])
                if v is None:
                    r["status"] = "faltando"
                    r["reason_code"] = "verification_unavailable"
                    exit_code = 2
                elif not v.get("proof_sufficient"):
                    r["status"] = "faltando"
                    r["reason_code"] = "judge_rejected"
                elif r["reason_code"] == "answer_unverifiable":
                    r["status"] = "feito"  # juiz aprovou o texto
                    r["reason_code"] = "ok"

    result["deliverables"] = resultados
    if all(r["status"] == "feito" for r in resultados):
        result["status"] = "feito"
        result["reason_code"] = None
    else:
        result["status"] = "parcial"
        result["reason_code"] = next(
            r["reason_code"] for r in resultados if r["status"] != "feito")
    _registrar_decisao(result, intake_record, ledger_path, eventos,
                       append_decision, agent_comment)
    return fechar()


def _registrar_decisao(result, intake_record, ledger_path, eventos,
                       append_decision, agent_comment):
    """Grava gate_decision no ledger pelo escritor do hook (nunca em
    ledger adulterado/ausente: esses caminhos nem chegam aqui)."""
    if not append_decision:
        return
    # decision precisa existir antes do registro
    if result["decision"] is None:
        if result["status"] == "feito":
            result["decision"] = "approved"
        elif re.search(r"parcial|bloquead", agent_comment or "", re.I):
            result["decision"] = "approved_partial"
        else:
            result["decision"] = "downgraded_to_partial"
    session_id = eventos[0]["session_id"] if eventos else "gate-saida"
    task_id = (intake_record or {}).get("task_id") or \
        (eventos[0]["task_id"] if eventos else "sem-task")
    writer = ledger_mod.LedgerWriter(ledger_path, session_id=session_id,
                                     task_id=task_id)
    result["ledger"]["decision_seq"] = writer.append_event(
        "gate_decision", status=result["status"],
        decision=result["decision"], reason_code=result["reason_code"],
        deliverables=[{"id": d["id"], "status": d["status"],
                       "reason_code": d["reason_code"]}
                      for d in result["deliverables"]],
        judge_package_sha256=result["judge"].get("package_sha256"),
        judge_verdicts=result["judge"].get("verdicts", []))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--intake", help="arquivo intake-<task>.json (ausente = "
                                    "sem lista -> no_deliverables)")
    p.add_argument("--ledger", required=True)
    p.add_argument("--claims", required=True, help="arquivo JSON de claims")
    p.add_argument("--base-dir", default=".")
    p.add_argument("--agent-comment", default="")
    p.add_argument("--judge-required", action="store_true",
                   help="exige juiz; sem implementacao injetada, "
                        "fail-closed verification_unavailable")
    p.add_argument("--judge-real", action="store_true",
                   help="juiz real via SSH/opencode no notebook "
                        "(gate/juiz_real.py); implica --judge-required")
    p.add_argument("--report", action="store_true",
                   help="imprime relatorio gerado em vez do JSON")
    a = p.parse_args(argv)
    intake_record = None
    try:
        if a.intake and os.path.exists(a.intake):
            intake_record = ledger_mod.leitura_gate.ler_json_limitado(a.intake)
        claims = ledger_mod.leitura_gate.ler_json_limitado(a.claims)
    except (ValueError, UnicodeDecodeError) as e:
        print(f"gate_saida: entrada ilegivel (fail-closed): {e}",
              file=sys.stderr)
        return 2
    judge = None
    if a.judge_real:
        import juiz_real
        judge = juiz_real.criar_juiz()
    result, exit_code = evaluate(
        intake_record, a.ledger, claims, agent_comment=a.agent_comment,
        judge=judge, judge_required=a.judge_required or a.judge_real,
        base_dir=a.base_dir)
    if a.report:
        print(result["report"])
    else:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
