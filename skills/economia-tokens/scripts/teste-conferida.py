#!/usr/bin/env python3
"""Testes da conferida do DeepSeek — rode: python3 teste-conferida.py (exit 0 = PASS)."""
import importlib.util, pathlib, sys
def _load(nome):
    spec = importlib.util.spec_from_file_location(
        nome, pathlib.Path(__file__).with_name(nome + ".py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m
o, d = _load("orquestrar"), _load("delegar")

falhas = []
def check(nome, cond, detalhe=""):
    print(("PASS " if cond else "FAIL ") + nome + (f" — {detalhe}" if detalhe and not cond else ""))
    if not cond: falhas.append(nome)

# 1. Tarefa principal (quebrada) inclui conferida barata do DeepSeek
p = o.plano_orquestracao(
    "arrumar a interface: corrigir bug do botão enviar e rodar teste; "
    "revisar screenshot do layout; resumir o log da noite em 5 linhas; "
    "depois integrar tudo e rodar o teste final",
    porque="quebrei em frentes independentes pra rodar em paralelo; "
           "integração por último porque depende das três")
c = p["conferida"]
check("principal tem conferida obrigatória", c["obrigatoria"] is True, str(c))
check("conferente é o DeepSeek free",
      c["modelo"] == "opencode/deepseek-v4.1-flash-free" and c["custo"] == "free",
      str(c["modelo"]))
check("conferida barata: teto pequeno + resposta curta",
      c["teto_brief"] <= 2000 and c["resposta_max_tokens"] <= 300
      and c["brief_cabe"], str(c["teto_brief"]))
check("diálogo limitado", c["rodadas_dialogo_max"] <= 2)
check("orçamento total inclui a conferida",
      p["orcamento_total_tokens"]
      == p["orcamento_subtarefas_tokens"] + c["teto_brief"],
      str(p["orcamento_total_tokens"]))

# 2. Brief da conferida: plano + porquê + instrução 'só gritante'
b = c["brief"]
check("brief tem o plano", "PLANO:" in b and "corrigir bug do botão" in b)
check("brief tem o porquê da Hella",
      "PORQUÊ DA HELLA:" in b and "frentes independentes" in b)
check("brief manda só apontar gritante",
      "GRITANTE" in b and "linha a linha" in b and "OK" in b)
check("brief prevê diálogo até consenso", "consenso" in b)

# 3. Tarefa pequena/mecânica NÃO inclui conferida
p = o.plano_orquestracao("corrigir bug do botão enviar e rodar o teste")
check("pequena sem conferida", p["conferida"]["obrigatoria"] is False, str(p))
check("pequena orçamento sem conferida", p["orcamento_total_tokens"] == 12000)
p = d.plano("gerar título e resumir este log em 5 linhas")
check("mecânica sem conferida no delegar", "conferida" not in p, str(p))

# 4. Decisão/arquitetura em missão única também é principal
p = d.plano("decidir a arquitetura da migração do A2A",
            porque="preciso fechar o desenho antes de codar")
check("arquitetura inclui conferida", "conferida" in p
      and p["conferida"]["obrigatoria"] is True, str(p))
check("brief da missão única tem plano+porquê",
      "arquitetura da migração" in p["conferida"]["brief"]
      and "fechar o desenho" in p["conferida"]["brief"])
p = o.plano_orquestracao("corrigir bug do botão enviar e rodar o teste",
                         principal=True, porque="mexe no caminho de envio")
check("--principal força conferida", p["conferida"]["obrigatoria"] is True)

# 5. Dispensar explicitamente funciona (e sai do orçamento)
p = o.plano_orquestracao(
    "corrigir bug do botão e rodar teste; resumir o log da noite",
    sem_conferida=True)
check("--sem-conferida dispensa", p["conferida"]["obrigatoria"] is False)
check("sem conferida orçamento = só subtarefas",
      p["orcamento_total_tokens"] == p["orcamento_subtarefas_tokens"])

# 6. DeepSeek em cooldown: conferida cai pro próximo free, nunca pago
c = d.conferida("PLANO: teste", porque="teste", cooldown=["zen"])
check("cooldown zen: conferida free em outro provider",
      c["custo"] == "free" and c["provider"] != "zen", str(c["modelo"]))

# 7. Sem porquê: brief cobra o preenchimento (não vai vazio)
b = d.brief_conferida("PLANO: x")
check("porquê vazio vira cobrança no brief", "preencher antes de enviar" in b)

import os as _os
_os.environ["HELLA_TERMOS_PESSOAIS"] = "Projeto Exemplo,Outro Projeto,projeto.exemplo"

# 8. Detalhe pequeno olha também se tiver dado dele (ordem 2026-12-22 02:07)
b = d.brief_conferida("PLANO: x", porque="y")
check("brief tem a exceção do dado dele",
      "EXCETO se tiver dado do dono" in b
      and "mesmo detalhe pequeno" in b
      and "GRITANTE por definição" in b)
check("scan acha resíduo óbvio",
      set(d.residuos_pessoais(
          "mock com @projeto.exemplo e /home/usuario/projeto"))
      >= {"handle/@", "caminho pessoal", "termo pessoal configurado"})
check("scan limpo em texto genérico",
      d.residuos_pessoais("corrigir bug do botão e rodar o teste") == [])
c = d.conferida("PLANO: publicar com mock do Projeto Exemplo no título",
                porque="exemplo real dele")
check("conferida bloqueada por dado pessoal",
      c["bloqueada_por_dado_pessoal"] is True
      and "termo pessoal configurado" in c["residuos_pessoais"], str(c))
check("brief bloqueado não vaza o resíduo",
      "NÃO ENVIAR" in c["brief"] and "Projeto Exemplo" not in c["brief"])
c = d.conferida("PLANO: corrigir bug e rodar teste", porque="frentes livres")
check("conferida limpa não bloqueia",
      c["bloqueada_por_dado_pessoal"] is False
      and c["residuos_pessoais"] == [])
p = d.plano("decidir a arquitetura usando o e-mail dele@exemplo.com",
            porque="teste")
check("plano sinaliza resíduo e força sensível",
      "e-mail" in p["residuos_pessoais"] and p["sensivel"] is True
      and p["conferida"]["bloqueada_por_dado_pessoal"] is True, str(p))
p = o.plano_orquestracao(
    "revisar a capa do Outro Projeto; resumir o log da noite",
    porque="duas frentes")
check("orquestração sinaliza e bloqueia a conferida",
      "termo pessoal configurado" in p["subtarefas"][0]["residuos_pessoais"]
      and p["conferida"]["bloqueada_por_dado_pessoal"] is True, str(p))

print(f"\n{'PASS' if not falhas else 'FAIL'}: {len(falhas)} falha(s)")
sys.exit(1 if falhas else 0)
