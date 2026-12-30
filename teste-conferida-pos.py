#!/usr/bin/env python3
"""Teste do gatilho da conferida pos-execucao. Exit 0 = PASS."""
import json, os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conferida_pos as cp, gate_log

falhas = []
def check(nome, cond):
    print(("PASS" if cond else "FAIL"), nome)
    if not cond:
        falhas.append(nome)

# gatilho: tipos de risco obrigam, codigo/relatorio nao
for tipo in ("ui", "midia", "conta_estado"):
    check(f"tipo {tipo} obriga juiz", cp.decidir(tipo)["juiz_obrigatorio"])
check("codigo sem flag dispensa", not cp.decidir("codigo")["juiz_obrigatorio"])
# flag dura vence trivial e tipo comum
check("mutacao externa obriga mesmo trivial",
      cp.decidir("codigo", trivial=True, mutacao_externa=True)["juiz_obrigatorio"])
check("reabertura obriga", cp.decidir("relatorio", reabertura_erro=True)["juiz_obrigatorio"])
check("trivial ui dispensa sem flag dura",
      not cp.decidir("ui", trivial=True)["juiz_obrigatorio"])
# brief: fechado, com pergunta unica; segredo e vazio recusados
texto, erro = cp.brief("arruma o botao", ["screenshot depois.png"],
                       "botao arrumado, prova no print")
check("brief ok com pedido+prova+pergunta",
      erro is None and "arruma o botao" in texto
      and "SEM PROBLEMAS IDENTIFICADOS" in texto)
check("brief sem prova declara ausencia",
      "(nenhuma prova citada)" in cp.brief("x", [], "y")[0])
check("brief com cara de chave recusado",
      cp.brief("x", [], "usei sk-" + "a" * 24)[0] is None)
check("brief sem rascunho recusado", cp.brief("x", [], "  ")[0] is None)
# veredito: aprovado so curto e explicito; problema vira lista
check("SEM PROBLEMAS aprova", cp.veredito("SEM PROBLEMAS IDENTIFICADOS")["aprovado"])
v = cp.veredito("- claim sem prova\n- requisito 2 ausente")
check("problemas reprovam com lista", not v["aprovado"] and len(v["problemas"]) == 2)
check("veredito vazio reprova", not cp.veredito("")["aprovado"])
check("SEM PROBLEMAS com ressalva longa nao aprova",
      not cp.veredito("SEM PROBLEMAS IDENTIFICADOS, mas " + "x" * 200)["aprovado"])
# rodada 78: substring aprovava veredito negado/com excecao (verde falso)
for negado in ("NÃO é SEM PROBLEMAS IDENTIFICADOS: faltou a prova na tela",
               "SEM PROBLEMAS IDENTIFICADOS? Não: o diff não foi conferido",
               "Não posso dizer SEM PROBLEMAS IDENTIFICADOS, faltou X",
               "SEM PROBLEMAS IDENTIFICADOS, exceto o item 2 sem prova",
               "Problemas: nenhum. SEM PROBLEMAS IDENTIFICADOS."):
    v = cp.veredito(negado)
    check(f"veredito negado/ressalva reprova: {negado[:34]}",
          not v["aprovado"] and v["problemas"])
check("frase limpa com rotulo/markdown aprova",
      cp.veredito("**Veredito:** SEM PROBLEMAS IDENTIFICADOS.")["aprovado"])
# rodada 78: brief so barrava sk-/ctx7sk-; outras credenciais vazavam
for segredo in ("Bearer " + "a" * 24, "ghp_" + "A" * 36, "AKIA" + "A" * 16,
                "-----BEGIN PRIVATE KEY-----", "password=hunter2hunter2",
                "api_key: abcdefghijklmnop",
                "https://user:senhaforte@exemplo.com/x"):
    check(f"brief recusa segredo {segredo[:22]}",
          cp.brief("x", [segredo], "y")[0] is None)
check("brief com mencao sem valor passa",
      cp.brief("x", ["token do A2A nao foi logado"], "y")[0] is not None)
check("provas string nao fura scan de segredo",
      cp.brief("x", "usei sk-" + "a" * 24, "y")[0] is None)
# CLI: exit 2 quando obrigatorio, 0 dispensado, 1 reprovado
here = os.path.dirname(os.path.abspath(__file__))
def cli(*args):
    return subprocess.run([sys.executable, os.path.join(here, "conferida_pos.py"),
                           *args], capture_output=True, text=True)
check("CLI decidir ui exit 2", cli("decidir", "--tipo", "ui").returncode == 2)
check("CLI decidir codigo exit 0", cli("decidir", "--tipo", "codigo").returncode == 0)
check("CLI veredito problema exit 1",
      cli("veredito", "--texto", "faltou prova").returncode == 1)
# registro de reprovacao cai no gate_log (arquivo temporario via monkeypatch
# do DEFAULT nao alcanca subprocess; valida a funcao direto)
with tempfile.TemporaryDirectory() as td:
    arq = os.path.join(td, "metricas-gate.jsonl")
    erros = gate_log.registrar(arq, {"tipo": "reprovacao_juiz",
        "sessao_id": "teste", "tarefa_id": "t1", "detalhe": "claim sem prova"})
    eventos, erros_leitura = gate_log.ler(arq)
    check("reprovacao_juiz registra e le sem erro",
          not erros and not erros_leitura
          and eventos[0]["tipo"] == "reprovacao_juiz")

print(f"teste-conferida-pos: {len(falhas)} falha(s)")
raise SystemExit(1 if falhas else 0)
