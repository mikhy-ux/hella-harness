#!/usr/bin/env python3
"""Conferida pos-execucao por gatilho de risco (2026-12-24, loop 24h rodada 3).

Automatiza a parte mecanica do gap: decidir SE o juiz e obrigatorio,
montar o brief fechado dele (so pedido literal + provas + rascunho),
parsear o veredito e registrar reprovaacao no gate_log. O despacho do
juiz em si continua sessao nova curta do OpenCode (free primeiro), como
a conferida pre-despacho — este script nao faz rede nem gasta modelo.

Gatilho (consenso 2026-12-22, skill economia-tokens): obrigatoria antes
de fechar tarefa de UI, midia, conta/estado, mutacao externa, reabertura
de erro ou reprovacao do gate. Tarefa trivial/comando simples dispensa —
mas flag dura (mutacao/reabertura/reprovacao) vence o trivial.

Uso:
  conferida_pos.py decidir --tipo ui [--mutacao-externa] [--trivial] ...
  conferida_pos.py brief --pedido "..." --prova "teste exit 0" --rascunho "..."
  conferida_pos.py veredito --texto "SEM PROBLEMAS IDENTIFICADOS" \
      [--sessao S --tarefa T --registrar]
Saida JSON; exit 2 = juiz obrigatorio (decidir), 1 = erro/reprovado, 0 ok.
"""
import argparse, json, re, sys

TIPOS_GATILHO = {"ui", "midia", "conta_estado"}
FLAGS_DURAS = ("mutacao_externa", "reabertura_erro", "reprovacao_gate")
PERGUNTA_JUIZ = ("Identifique requisito do pedido nao cumprido e afirmacao "
                 "do rascunho que ultrapasse a evidencia. Nao aceite "
                 "narrativa como prova. Responda so problemas concretos "
                 "ou SEM PROBLEMAS IDENTIFICADOS.")
# Rodada 78: so sk-/ctx7sk- passava Bearer/ghp_/AKIA/private-key/
# password= pro juiz (modelo free pode treinar). Padroes de credencial
# comuns + atribuicao nome=valor; mencao sem valor ("token do A2A")
# nao recusa.
CARA_DE_CHAVE = re.compile(
    r"(sk-[A-Za-z0-9_-]{16,}|ctx7sk-[A-Za-z0-9_-]{8,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|glpat-[A-Za-z0-9_-]{16,}|hf_[A-Za-z0-9]{20,}|npm_[A-Za-z0-9]{20,}"
    r"|AKIA[0-9A-Z]{16}|AIza[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\bBearer\s+[A-Za-z0-9._~+/=-]{16,}"
    r"|://[^/\s:@]+:[^/\s@]{4,}@"
    r"|\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|password|passwd"
    r"|senha|secret|token)\s*[:=]\s*[^\s'\"]{8,})",
    re.I)


def decidir(tipo="codigo", trivial=False, **flags):
    motivos = []
    if tipo in TIPOS_GATILHO:
        motivos.append(f"tipo:{tipo}")
    for f in FLAGS_DURAS:
        if flags.get(f):
            motivos.append(f)
    if trivial and not any(flags.get(f) for f in FLAGS_DURAS):
        return {"juiz_obrigatorio": False, "motivos": [],
                "dispensa": "trivial/comando simples sem flag dura"}
    return {"juiz_obrigatorio": bool(motivos), "motivos": motivos,
            "dispensa": None if motivos else "sem gatilho de risco"}


def brief(pedido, provas, rascunho):
    """Brief fechado do juiz; recusa segredo com cara de chave."""
    # Rodada 78: provas como string era iterada caractere a caractere
    # no join -- o scan de segredo via "s k - ..." e nao pegava nada,
    # e o brief vazava a chave reconstruivel. String vira 1 prova.
    if isinstance(provas, str):
        provas = [provas]
    provas = [str(p) for p in (provas or [])]
    pedido = "" if pedido is None else str(pedido)
    rascunho = "" if rascunho is None else str(rascunho)
    texto = f"{pedido}\n{' '.join(provas)}\n{rascunho}"
    if CARA_DE_CHAVE.search(texto):
        return None, "brief recusado: valor com cara de chave real"
    if not pedido.strip() or not rascunho.strip():
        return None, "brief exige pedido literal e rascunho final"
    linhas = ["# Conferida pos-execucao (juiz, max 2 rodadas)",
              f"Pergunta unica: {PERGUNTA_JUIZ}",
              "", "## Pedido literal", pedido.strip(),
              "", "## Provas da sessao"]
    linhas += [f"- {p}" for p in provas] or ["- (nenhuma prova citada)"]
    linhas += ["", "## Rascunho final", rascunho.strip()]
    return "\n".join(linhas), None


def veredito(texto):
    t = ("" if texto is None else str(texto)).strip()
    if not t:
        return {"aprovado": False, "problemas": ["veredito vazio do juiz"]}
    # Rodada 78: substring aprovava veredito NEGADO ("NAO e SEM
    # PROBLEMAS IDENTIFICADOS: faltou prova", "...? Nao: ...",
    # "..., exceto o item 2") -- verde falso do juiz, o gate
    # do Protocolo Cérbero aprovando o que o juiz reprovou. O juiz foi
    # instruido a responder SO a frase ou os problemas: aprova so a
    # frase inteira (rotulo/pontuacao/markdown tolerados), qualquer
    # ressalva reprova e a linha fica na lista (antes a linha com a
    # frase era apagada dos problemas, escondendo a negacao).
    norm = re.sub(r"[^A-Z ]", " ", t.upper())
    norm = " ".join(norm.split())
    norm = re.sub(r"^(VEREDITO|RESULTADO|RESPOSTA) ", "", norm)
    if norm == "SEM PROBLEMAS IDENTIFICADOS":
        return {"aprovado": True, "problemas": []}
    problemas = [ln.strip("-• ").strip() for ln in t.splitlines()
                 if ln.strip()]
    return {"aprovado": False, "problemas": problemas or [t]}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("decidir")
    d.add_argument("--tipo", default="codigo",
                   choices=["ui", "midia", "conta_estado", "codigo",
                            "relatorio", "design", "outro"])
    d.add_argument("--trivial", action="store_true")
    for f in FLAGS_DURAS:
        d.add_argument("--" + f.replace("_", "-"), action="store_true")
    b = sub.add_parser("brief")
    b.add_argument("--pedido", required=True)
    b.add_argument("--prova", action="append", default=[])
    b.add_argument("--rascunho", required=True)
    v = sub.add_parser("veredito")
    v.add_argument("--texto", required=True)
    v.add_argument("--sessao"); v.add_argument("--tarefa")
    v.add_argument("--registrar", action="store_true",
                   help="registra reprovacao_juiz no metricas-gate.jsonl")
    a = p.parse_args(argv)
    if a.cmd == "decidir":
        r = decidir(a.tipo, a.trivial,
                    **{f: getattr(a, f) for f in FLAGS_DURAS})
        print(json.dumps(r, ensure_ascii=False))
        return 2 if r["juiz_obrigatorio"] else 0
    if a.cmd == "brief":
        texto, erro = brief(a.pedido, a.prova, a.rascunho)
        if erro:
            print("RECUSADO", erro)
            return 1
        print(texto)
        return 0
    r = veredito(a.texto)
    if not r["aprovado"] and a.registrar:
        if not (a.sessao and a.tarefa):
            print("RECUSADO registrar exige --sessao e --tarefa")
            return 1
        import gate_log
        erros = gate_log.registrar(gate_log.DEFAULT, {
            "tipo": "reprovacao_juiz", "sessao_id": a.sessao,
            "tarefa_id": a.tarefa,
            "detalhe": "; ".join(r["problemas"])[:300]})
        r["registrado"] = not erros
        if erros:
            r["erro_registro"] = erros
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r["aprovado"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
