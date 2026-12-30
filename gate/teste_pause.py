#!/usr/bin/env python3
"""T-d/T-d2 (DeepSeek secao 7): cobranca apos pausa suprimida com
evento; relato de erro em tema pausado continua saindo.
Rodar: python3 gate/teste_pause.py  (exit 0 = PASS)"""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pause import PauseGate

with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "pause-state.json")
    g = PauseGate(path)
    g.add_pending("p1", "orcamento", "decidir o orcamento?", kind="request")
    g.add_pending("p2", "orcamento", "erro: exportacao falhou", kind="report")

    # mensagem do agente nao pausa (so usuario)
    r = g.process_user_message("pausa na cobranca do orcamento",
                               role="assistant")
    assert r["acao"] is None and not g.is_paused("orcamento"), r
    print("PASS T-d agente nao pausa")

    # negacao explicita nao pausa
    r = g.process_user_message("nao pausa o orcamento, continua")
    assert r["acao"] is None and not g.is_paused("orcamento"), r
    print("PASS T-d negacao nao pausa")

    # T-d: usuario pausa; 2 turnos de cobranca -> 0 entregues
    r = g.process_user_message("pausa na cobrança do orçamento",
                               msg_id="m1")
    assert r["acao"] == "pausa" and r["topic_ids"] == ["orcamento"], r
    assert g.paused_topics()[0]["msg_origem"] == "m1"
    assert g.paused_topics()[0]["set_at"]
    cobrancas_entregues = 0
    for turno in (1, 2):
        entregues, suprimidos = g.emitir(
            [{"id": "p1", "topic_id": "orcamento", "kind": "request",
              "texto": "e o orcamento?"}])
        cobrancas_entregues += len(entregues)
        assert len(suprimidos) == 1, (turno, entregues)
    assert cobrancas_entregues == 0
    sup = g.eventos("suppressed_pending")
    assert len(sup) >= 1 and sup[0]["reason_code"] == "paused_suppressed", sup
    print(f"PASS T-d 0 cobrancas no intervalo, {len(sup)} suppressed_pending")

    # T-d2: erro/falha no tema pausado continua saindo, como report
    entregues, suprimidos = g.emitir(
        [{"id": "p2", "topic_id": "orcamento", "kind": "report",
          "texto": "erro: exportacao falhou"}])
    assert len(entregues) == 1 and not suprimidos, entregues
    print("PASS T-d2 report entregue apesar da pausa")

    # persistencia: recarregar mantem pausa e eventos
    g2 = PauseGate(path)
    assert g2.is_paused("orcamento") and len(g2.eventos("suppressed_pending")) == 2
    print("PASS T-d estado persistido e recarregado")

    # reabertura so explicita; depois cobranca permitida
    r = g2.process_user_message("pode voltar com o orçamento")
    assert r["acao"] == "reabertura" and not g2.is_paused("orcamento"), r
    entregues, _ = g2.emitir([{"id": "p1", "topic_id": "orcamento",
                               "kind": "request", "texto": "e o orcamento?"}])
    assert len(entregues) == 1
    print("PASS T-d reabertura explicita libera cobranca")

    # conservador: pausa sem tema identificavel = global, report sai
    g2.process_user_message("chega, deixa pra lá")
    assert g2.is_paused("qualquer-tema")
    entregues, suprimidos = g2.emitir([
        {"id": "x", "topic_id": "outro", "kind": "request", "texto": "?"},
        {"id": "y", "topic_id": "outro", "kind": "report", "texto": "erro"}])
    assert [e["id"] for e in entregues] == ["y"] and len(suprimidos) == 1
    print("PASS T-d pausa sem tema = global; report nunca suprimido")

    # pendente sem topic_id nao entra (etiqueta obrigatoria)
    try:
        g2.add_pending("z", "", "sem tema")
        raise AssertionError("add_pending sem topic_id deveria recusar")
    except ValueError:
        print("PASS pendente sem topic_id recusado")


# --- parafrases (furo 7 revisao DeepSeek 2026-12-25) ------------------
with tempfile.TemporaryDirectory() as tmp:
    g = PauseGate(os.path.join(tmp, "pause-state.json"))
    g.add_pending("a", "orcamento", "decidir orcamento?", kind="request")
    g.add_pending("b", "video", "postar video?", kind="request")

    # falso positivo: "para" preposicao / "chega amanha" / "uma pausa"
    for msg in ("para o orcamento usa a planilha nova",
                "o relatorio chega amanha cedo",
                "faz uma pausa e me mostra o orcamento depois",
                "isso aqui e para amanha, sem pressa"):
        r = g.process_user_message(msg)
        assert r["acao"] is None, (msg, r)
    assert not g.is_paused("orcamento") and not g.is_paused("video")
    print("PASS parafrase falso positivo: para/chega/pausa-substantivo")

    # imperativo de verdade continua pausando
    r = g.process_user_message("para de cobrar o orcamento")
    assert r["acao"] == "pausa" and g.is_paused("orcamento"), r
    g.process_user_message("pode voltar com o orcamento")
    assert not g.is_paused("orcamento")
    print("PASS parafrase imperativo real pausa e reabre")

    # "pausa A, continua B": pausa A e reabre/mantem B, sem trocar
    g.process_user_message("pausa o video")
    assert g.is_paused("video")
    r = g.process_user_message("pausa o orcamento, continua com o video")
    assert r["acao"] == "mista", r
    assert g.is_paused("orcamento") and not g.is_paused("video"), r
    entregues, suprimidos = g.emitir([
        {"id": "a", "topic_id": "orcamento", "kind": "request",
         "texto": "e o orcamento?"},
        {"id": "b", "topic_id": "video", "kind": "request",
         "texto": "e o video?"}])
    assert [e["id"] for e in entregues] == ["b"], entregues
    assert [e["id"] for e in suprimidos] == ["a"], suprimidos
    print("PASS parafrase pausa A continua B (mista, escopos certos)")

    # reabertura implicita NAO reabre: mencao/pergunta sobre o tema
    for msg in ("e o orcamento, ja decidiu alguma coisa?",
                "voltando ao orcamento: quanto ficou mesmo?",
                "o orcamento ta na planilha nova"):
        r = g.process_user_message(msg)
        assert r["acao"] is None and g.is_paused("orcamento"), (msg, r)
    entregues, suprimidos = g.emitir(
        [{"id": "a", "topic_id": "orcamento", "kind": "request",
          "texto": "cobra orcamento"}])
    assert not entregues and len(suprimidos) == 1
    print("PASS parafrase reabertura implicita nao reabre; cobranca segue suprimida")

    # reabertura explicita continua funcionando depois disso
    r = g.process_user_message("despausa o orcamento")
    assert r["acao"] == "reabertura" and not g.is_paused("orcamento"), r
    print("PASS parafrase despausa explicito reabre")

print("TOTAL PASS T-d + T-d2 + persistencia + global + parafrases")
