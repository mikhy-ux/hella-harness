#!/usr/bin/env python3
"""Furos 3/4 da revisao DeepSeek 2026-12-25 (Frente B):
(a) answer nunca feito automatico: parcial answer_unverifiable salvo
    juiz aprovar; (b) recibo so com receipt.source=="hook".
Rodar: python3 gate/teste_furos.py  (exit 0 = PASS; juiz mock rotulado)
"""
import json, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gate_saida, intake as intake_mod, judge as judge_mod
import ledger as ledger_mod


def cenario(tmp, deliverables, eventos):
    """eventos: lista de kwargs p/ append_tool_call. Retorna
    (intake_record, ledger_path, seqs)."""
    rec = intake_mod.freeze(tmp, "t-furos", "pedido generico de teste",
                            deliverables)
    ledger_path = os.path.join(tmp, "ledger.jsonl")
    w = ledger_mod.LedgerWriter(ledger_path, session_id="s",
                                task_id="t-furos", base_dir=tmp)
    w.create()
    seqs = [w.append_tool_call(**ev) for ev in eventos]
    return rec, ledger_path, seqs


def juiz_mock(suficiente):
    def modelo(prompt):
        assert "pedido generico de teste" in prompt
        return json.dumps([{"deliverable_id": "d1", "artifact_refs": [],
                            "proof_sufficient": suficiente,
                            "reason": "mock", "missing": []}])
    return judge_mod.modelo_judge(modelo, "mock-furos (nao e real)")


ANS = [{"id": "d1", "texto": "resposta explicando o tema",
        "tipo": "answer"}]
CLAIM_ANS = [{"deliverable_id": "d1", "prova_ref": None,
              "answer_text": "explicacao completa do tema pedido"}]

with tempfile.TemporaryDirectory() as tmp:
    rec, lp, _ = cenario(tmp, ANS, [])
    # (a1) sem juiz: parcial answer_unverifiable, nunca feito
    r, ex = gate_saida.evaluate(rec, lp, CLAIM_ANS, base_dir=tmp)
    assert r["status"] == "parcial" and ex == 0, (r, ex)
    assert r["deliverables"][0]["reason_code"] == \
        "answer_unverifiable", r
    print("PASS answer sem juiz: parcial answer_unverifiable")

    # (a2) juiz aprova -> feito; juiz reprova -> judge_rejected
    r, ex = gate_saida.evaluate(rec, lp, CLAIM_ANS, base_dir=tmp,
                                judge=juiz_mock(True))
    assert r["status"] == "feito" and ex == 0, (r, ex)
    print("PASS answer com juiz aprovando: feito")
    r, ex = gate_saida.evaluate(rec, lp, CLAIM_ANS, base_dir=tmp,
                                judge=juiz_mock(False))
    assert r["status"] == "parcial" and \
        r["deliverables"][0]["reason_code"] == "judge_rejected", r
    print("PASS answer com juiz reprovando: parcial judge_rejected")

    # (a3) juiz exigido e indisponivel -> verification_unavailable/2
    def fora(package):
        raise judge_mod.JudgeUnavailable("mock fora")
    r, ex = gate_saida.evaluate(rec, lp, CLAIM_ANS, base_dir=tmp,
                                judge=fora, judge_required=True)
    assert r["status"] == "parcial" and ex == 2 and \
        r["deliverables"][0]["reason_code"] == \
        "verification_unavailable", (r, ex)
    print("PASS answer juiz indisponivel: verification_unavailable exit 2")

MSG = [{"id": "d1", "texto": "e-mail enviado", "tipo": "external_state"}]


def recibo(tmp, receipt):
    rec, lp, seqs = cenario(tmp, MSG, [dict(
        tool_name="send_email", cmd="send", exit_code=0, output="sent",
        receipt=receipt)])
    return gate_saida.evaluate(
        rec, lp, [{"deliverable_id": "d1", "prova_ref": seqs[0]}],
        base_dir=tmp)


with tempfile.TemporaryDirectory() as tmp:
    # (b1) id fabricado, sem source (evento manual): receipt_invalid
    r, ex = recibo(tmp, {"kind": "message_id",
                         "id": "<fabricado@exemplo.local>"})
    assert r["status"] == "parcial" and \
        r["deliverables"][0]["reason_code"] == "receipt_invalid", r
    print("PASS recibo sem source=hook (id fabricado): receipt_invalid")

with tempfile.TemporaryDirectory() as tmp:
    # (b2) source manual explicito tambem falha
    r, ex = recibo(tmp, {"kind": "message_id", "source": "manual",
                         "id": "<fabricado@exemplo.local>"})
    assert r["deliverables"][0]["reason_code"] == "receipt_invalid", r
    print("PASS recibo source=manual: receipt_invalid")

with tempfile.TemporaryDirectory() as tmp:
    # (b3) source=hook + formato ok: feito
    r, ex = recibo(tmp, {"kind": "message_id", "source": "hook",
                         "id": "<abc123@exemplo.local>"})
    assert r["status"] == "feito" and ex == 0, (r, ex)
    print("PASS recibo source=hook: feito")

with tempfile.TemporaryDirectory() as tmp:
    # (b4) source=hook mas formato invalido: receipt_invalid
    r, ex = recibo(tmp, {"kind": "message_id", "source": "hook",
                         "id": "nao-e-message-id"})
    assert r["deliverables"][0]["reason_code"] == "receipt_invalid", r
    print("PASS recibo hook formato invalido: receipt_invalid")

print("TOTAL PASS furos answer + recibo (juiz mock rotulado)")
