#!/usr/bin/env python3
"""Testes do orquestrar.py — rode: python3 teste-orquestrar.py (exit 0 = PASS)."""
import importlib.util, pathlib, sys
spec = importlib.util.spec_from_file_location(
    "orquestrar", pathlib.Path(__file__).with_name("orquestrar.py"))
o = importlib.util.module_from_spec(spec); spec.loader.exec_module(o)

falhas = []
def check(nome, cond, detalhe=""):
    print(("PASS " if cond else "FAIL ") + nome + (f" — {detalhe}" if detalhe and not cond else ""))
    if not cond: falhas.append(nome)

# 1. Tarefa grande quebra em N subtarefas, paralelas, integração depende de todas
p = o.plano_orquestracao(
    "arrumar a interface: corrigir bug do botão enviar e rodar teste; "
    "revisar screenshot do layout; resumir o log da noite em 5 linhas; "
    "depois integrar tudo e rodar o teste final")
check("grande orquestra", p["decisao"] == "orquestrar", str(p))
check("grande vira 4 subtarefas", p["n_subtarefas"] == 4, str(p["n_subtarefas"]))
check("onda 1 paralela (1,2,3)", p["ondas"][0] == [1, 2, 3], str(p["ondas"]))
check("integração na onda 2", p["ondas"][1] == [4], str(p["ondas"]))
check("integração depende de 1,2,3",
      p["subtarefas"][3]["depende_de"] == [1, 2, 3], str(p["subtarefas"][3]))
check("papéis por subtarefa",
      [s["papel"] for s in p["subtarefas"]] == ["codigo", "visao", "pequeno", "codigo"],
      str([s["papel"] for s in p["subtarefas"]]))
check("mesmo modelo repetido é ok e sinalizado",
      "opencode/deepseek-v4.1-flash-free" in p["mesmo_modelo_repetido"],
      str(p["mesmo_modelo_repetido"]))
check("orçamento subtarefas = soma dos tetos",
      p["orcamento_subtarefas_tokens"] == sum(s["teto_brief"] for s in p["subtarefas"])
      and p["orcamento_subtarefas_tokens"] == 32000, str(p["orcamento_subtarefas_tokens"]))
check("orçamento total inclui teto da conferida",
      p["orcamento_total_tokens"] == 32000 + p["conferida"]["teto_brief"],
      str(p["orcamento_total_tokens"]))
check("cada subtarefa tem sessão própria e retorno resumo+prova",
      all("sessão nova separada" in s["sessao"] and "prova" in s["retorno"]
          for s in p["subtarefas"]))
check("tudo free sem pago-ok",
      all(s["custo"] == "free" for s in p["subtarefas"]))

# 2. Tarefa pequena NÃO quebra à toa: delegação direta, 1 sessão
p = o.plano_orquestracao("corrigir bug do botão enviar e rodar o teste")
check("pequena delega direto", p["decisao"] == "delegar_direto", str(p))
check("pequena 1 subtarefa", p["n_subtarefas"] == 1 and p["ondas"] == [[1]])
check("pequena orçamento = teto único", p["orcamento_total_tokens"] == 12000)

# 3. Dependência explícita respeitada nas ondas
p = o.plano_orquestracao("tarefa", subtarefas=[
        "corrigir bug do parser e rodar teste",
        "resumir o log de erros",
        "implementar a feature usando o parser corrigido"],
    deps_explicitas={3: [1]})
check("dep explícita: onda1 = 1,2", p["ondas"][0] == [1, 2], str(p["ondas"]))
check("dep explícita: 3 espera o 1", p["ondas"][1] == [3], str(p["ondas"]))

# 4. Dependência circular / inválida = erro, nada despacha
p = o.plano_orquestracao("tarefa", subtarefas=[
        "corrigir bug um aqui", "corrigir bug dois aqui"],
    deps_explicitas={1: [2], 2: [1]})
check("ciclo vira erro", p["decisao"] == "erro", str(p))
p = o.plano_orquestracao("tarefa", subtarefas=["corrigir bug um aqui"],
                         deps_explicitas={1: [9]})
check("dep inválida vira erro", p["decisao"] == "erro", str(p))

# 5. Subtarefa bloqueada (deny/segredo) trava o plano inteiro
p = o.plano_orquestracao(
    "corrigir bug do botão e rodar teste; rodar sudo apt install pacote")
check("sub bloqueada trava tudo",
      p["decisao"] == "nao_delegar" and p["bloqueadas"] == [2], str(p))

# 6. Lista numerada também quebra
p = o.plano_orquestracao(
    "1) corrigir bug do login e rodar teste\n2) resumir o log da noite")
check("lista numerada quebra em 2",
      p["decisao"] == "orquestrar" and p["n_subtarefas"] == 2, str(p))

print(f"\n{'PASS' if not falhas else 'FAIL'}: {len(falhas)} falha(s)")
sys.exit(1 if falhas else 0)
