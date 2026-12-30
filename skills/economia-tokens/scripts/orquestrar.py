#!/usr/bin/env python3
"""Plano de orquestração Hella -> OpenCode: quebrar, delegar em paralelo, integrar.

Ordem do dono (2026-12-22): "você tem que quebrar a tarefa em vários
modelos, foda-se se são os mesmos modelos pra fazer várias coisas diferentes
em várias abas diferentes, tipo em várias conversas. A questão é você quebrar
a tarefa e delegar a função pra que nem um orquestrador."

Ou seja: a Hella é a orquestradora. Tarefa grande NÃO vai inteira pra um
modelo só: quebra em subtarefas independentes, cada uma numa sessão/conversa
separada do OpenCode (pode ser o MESMO modelo em várias sessões paralelas —
esperado e desejado), cada sessão curta, brief autocontido, teto próprio.
A Hella integra os resultados e só recebe resumo + prova de cada operário,
nunca o transcript/raciocínio inteiro. Economia vem disso: contexto pequeno
por sessão, paralelismo, modelo barato por subtarefa.

Este script NÃO despacha, NÃO lê chave, NÃO faz rede. Ele produz o plano:
subtarefas com papel/modelo/teto/dependências, ondas de execução paralela e
orçamento total (= soma dos tetos). Roteamento de cada subtarefa reusa o
delegar.py (que reusa roteador-modelos.py + compact_matrix.py).

Uso:
  python3 orquestrar.py "corrigir bug do botão; revisar screenshot do layout; resumir o log; depois integrar e rodar teste"
  python3 orquestrar.py "tarefa" --sub "sub 1" --sub "sub 2" --dep 2:1
  python3 orquestrar.py --brief tarefa.md [--sensivel] [--pago-ok]
                        [--cooldown zen,openrouter] [--json]

Quebra automática (sem --sub): separa por lista numerada/bullet, quebra de
linha e ";". Segmento que começa com depois/então/em seguida/integrar/
consolidar depende de todas as anteriores. Tarefa pequena sem separador
NÃO quebra: vira delegação direta, 1 sessão.
"""
import argparse, importlib.util, json, re, sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "delegar", Path(__file__).with_name("delegar.py"))
delegar = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(delegar)

# Teto de sessões simultâneas no mesmo provider free: fan-out é desejado,
# mas RPM/cota free derruba todo mundo junto se abrir 10 de uma vez.
# Ondas maiores que isso executam em lotes; 429 = cooldown + re-fila em
# sessão nova (regra do delegar.py), nunca retry cego.
MAX_PARALELO_POR_PROVIDER = 3

RE_SEPARADOR = re.compile(r'\n+|;')
RE_ITEM_LISTA = re.compile(r'^\s*(?:[-*•]|\d+\s*[).\-])\s*')
RE_DEPENDENTE = re.compile(
    r'^\s*(depois|ent[ãa]o|em seguida|por fim|integr\w*|consolid\w*|junt\w*|'
    r'ap[óo]s|com (isso|o resultado))', re.I)

def quebrar(texto):
    """Quebra heurística conservadora. Retorna [(missao, depende_de_todas_anteriores)]."""
    partes = []
    for bruto in RE_SEPARADOR.split(texto):
        item = RE_ITEM_LISTA.sub("", bruto).strip(" \t.,")
        # "título: sub1" — descarta o título antes do primeiro ':' se ele
        # for curto e não tiver verbo de ação (é rótulo, não subtarefa).
        if not partes and ":" in item:
            cabeca, resto = item.split(":", 1)
            if len(cabeca.split()) <= 6 and len(resto.split()) >= 3:
                item = resto.strip()
        if len(item.split()) >= 3:  # fragmento curto não é subtarefa
            partes.append(item)
    if len(partes) < 2:
        return [(texto.strip(), False)]
    return [(p, bool(RE_DEPENDENTE.match(p)) and i > 0)
            for i, p in enumerate(partes)]

def _ondas(subs):
    """Níveis topológicos: quem pode rodar em paralelo com quem.
    Retorna (ondas, erro). Ciclo = erro, nada despacha."""
    deps = {s["id"]: set(s["depende_de"]) for s in subs}
    feitas, ondas = set(), []
    while len(feitas) < len(subs):
        onda = sorted(i for i, d in deps.items()
                      if i not in feitas and d <= feitas)
        if not onda:
            return None, "dependência circular entre subtarefas"
        for i in onda:
            next(s for s in subs if s["id"] == i)["onda"] = len(ondas) + 1
        feitas.update(onda); ondas.append(onda)
    return ondas, None

def plano_orquestracao(texto, subtarefas=None, deps_explicitas=None,
                       sensivel=False, pago_ok=False, cooldown=(),
                       principal=None, porque="", sem_conferida=False):
    """deps_explicitas: {id_subtarefa: [ids dos quais depende]} (1-based)."""
    if subtarefas:
        itens = [(s.strip(), False) for s in subtarefas if s.strip()]
    else:
        itens = quebrar(texto)
    subs, bloqueadas = [], []
    for i, (missao, dep_anteriores) in enumerate(itens, start=1):
        p = delegar.plano(missao, sensivel=sensivel, pago_ok=pago_ok,
                          cooldown=cooldown)
        depende = list(range(1, i)) if dep_anteriores else []
        if deps_explicitas and i in deps_explicitas:
            depende = sorted(set(depende) | set(deps_explicitas[i]))
        sub = {"id": i, "missao": missao, "depende_de": depende,
               "sessao": f"sessão nova separada #{i} (conversa própria, curta)",
               "retorno": "resumo curto + prova (teste/log/print/diff); nunca transcript inteiro"}
        if p["decisao"] in ("nao_delegar", "sem_modelo"):
            sub.update({"decisao": p["decisao"], "motivo": p["motivo"]})
            bloqueadas.append(i)
        else:
            sub.update({"decisao": p["decisao"], "papel": p["papel"],
                        "modelo": p["modelo"], "provider": p["provider"],
                        "custo": p["custo"], "privacidade": p["privacidade"],
                        "teto_brief": p["teto_brief"],
                        "brief_tokens_est": p["brief_tokens_est"],
                        "brief_cabe": p["brief_cabe"],
                        "residuos_pessoais": p["residuos_pessoais"],
                        "fallback_429": p["fallback_429"]})
        subs.append(sub)
    base = {"tarefa": texto.strip(), "n_subtarefas": len(subs),
            "subtarefas": subs}
    if bloqueadas:
        return {**base, "decisao": "nao_delegar", "bloqueadas": bloqueadas,
                "acao": "reescrever a(s) subtarefa(s) bloqueada(s) fora da zona "
                        "negada/sem segredo e replanejar; nada despacha pela metade"}
    ids = {s["id"] for s in subs}
    for s in subs:
        if not set(s["depende_de"]) <= ids or s["id"] in s["depende_de"]:
            return {**base, "decisao": "erro",
                    "motivo": f"dependência inválida na subtarefa {s['id']}: {s['depende_de']}"}
    ondas, erro = _ondas(subs)
    if erro:
        return {**base, "decisao": "erro", "motivo": erro}
    modelos = [s["modelo"] for s in subs]
    repetidos = sorted({m for m in modelos if modelos.count(m) > 1})
    # Conferida do DeepSeek (segundo orquestrador só de conferida, ordem do
    # dono 2026-12-22 02:00): tarefa principal = quebrada em subtarefas
    # ou decisão/arquitetura. Tarefa pequena/mecânica dispensa.
    if principal is None:
        principal = len(subs) >= 2 or delegar.eh_principal(texto)
    orcamento_subs = sum(s["teto_brief"] for s in subs)
    if principal and not sem_conferida:
        linhas = [f"Tarefa: {texto.strip()}",
                  f"Quebra em {len(subs)} subtarefas, ondas {ondas}, "
                  f"orçamento das subtarefas {orcamento_subs} tokens:"]
        for s in subs:
            dep = f" (depende de {s['depende_de']})" if s["depende_de"] else ""
            linhas.append(f"  #{s['id']} [{s['papel']}] {s['missao']} -> "
                          f"{s['modelo']}, teto {s['teto_brief']}{dep}")
        linhas.append("Integração: Hella confere resumo+prova de cada "
                      "subtarefa e só então entrega.")
        conf = delegar.conferida("\n".join(linhas), porque=porque,
                                 sensivel=sensivel, cooldown=cooldown)
    else:
        conf = {"obrigatoria": False,
                "motivo": ("dispensada explicitamente (--sem-conferida)"
                           if sem_conferida else
                           "tarefa pequena/mecânica: conferida custaria "
                           "mais que o risco que ela cobre")}
    return {
        **base,
        "decisao": "delegar_direto" if len(subs) == 1 else "orquestrar",
        "ondas": ondas,
        "paralelismo_max": max(len(o) for o in ondas),
        "max_paralelo_por_provider": MAX_PARALELO_POR_PROVIDER,
        "mesmo_modelo_repetido": repetidos,
        "nota_mesmo_modelo": ("mesmo modelo em sessões separadas é esperado e "
                              "desejado (ordem do dono); o que não se repete "
                              "é contexto — cada sessão nasce limpa e curta"
                              if repetidos else None),
        "principal": principal,
        "conferida": conf,
        "orcamento_subtarefas_tokens": orcamento_subs,
        "orcamento_total_tokens": orcamento_subs + (
            conf["teto_brief"] if conf["obrigatoria"] else 0),
        "orcamento_nota": "soma dos tetos das subtarefas + teto da "
                          "conferida (quando obrigatória); teto é limite de "
                          "brief por sessão, não meta de gasto",
        "integracao": "Hella confere resumo+prova de cada subtarefa, resolve "
                      "conflito entre resultados e só então entrega; "
                      "subtarefa sem prova volta pra sessão nova, não passa",
        "retorno_para_hella": "1 resumo + prova por subtarefa; transcript e "
                              "raciocínio do operário ficam na sessão dele",
        "em_429": "provider em cooldown até o reset; subtarefa re-fila em "
                  "sessão nova no fallback, as outras ondas não param",
    }

def _parse_deps(texto):
    """'3:1,2;4:3' -> {3:[1,2], 4:[3]}"""
    deps = {}
    for grupo in filter(None, texto.split(";")):
        alvo, _, fontes = grupo.partition(":")
        deps[int(alvo)] = [int(x) for x in fontes.split(",") if x]
    return deps

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("tarefa", nargs="?", default="")
    ap.add_argument("--brief", help="arquivo com a tarefa completa")
    ap.add_argument("--sub", action="append", default=[],
                    help="subtarefa explícita (repete pra cada uma)")
    ap.add_argument("--dep", default="",
                    help="dependências '3:1,2;4:3' (ids 1-based)")
    ap.add_argument("--principal", action="store_true",
                    help="força tarefa principal (conferida do DeepSeek)")
    ap.add_argument("--sem-conferida", action="store_true",
                    help="dispensa a conferida mesmo em tarefa principal")
    ap.add_argument("--porque", default="",
                    help="porquê da decisão da Hella (brief da conferida)")
    ap.add_argument("--brief-conferida", action="store_true",
                    help="imprime o brief da conferida pronto pra enviar")
    ap.add_argument("--sensivel", action="store_true")
    ap.add_argument("--pago-ok", action="store_true",
                    help="só com OK explícito do dono p/ gastar")
    ap.add_argument("--cooldown", default="",
                    help="providers descansando, separados por vírgula")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        texto = delegar.ler_brief(a.brief) if a.brief else a.tarefa
    except (OSError, ValueError) as e:
        ap.error(str(e))
    if not texto.strip() and not a.sub:
        ap.error("passe a tarefa, --brief arquivo ou --sub")
    p = plano_orquestracao(texto or "tarefa quebrada em --sub",
                           subtarefas=a.sub or None,
                           deps_explicitas=_parse_deps(a.dep) or None,
                           sensivel=a.sensivel, pago_ok=a.pago_ok,
                           cooldown=[x for x in a.cooldown.split(",") if x],
                           principal=True if a.principal else None,
                           porque=a.porque, sem_conferida=a.sem_conferida)
    if a.json:
        print(json.dumps(p, indent=2, ensure_ascii=False)); sys.exit(0)
    print(f"decisao: {p['decisao']}  subtarefas: {p['n_subtarefas']}")
    for s in p["subtarefas"]:
        dep = f" depende_de={s['depende_de']}" if s["depende_de"] else ""
        if "modelo" in s:
            print(f"  #{s['id']} [onda {s.get('onda','?')}] {s['papel']} -> "
                  f"{s['modelo']} teto={s['teto_brief']}{dep} :: {s['missao']}")
        else:
            print(f"  #{s['id']} BLOQUEADA ({s['decisao']}): {s['motivo']} :: {s['missao']}")
    if "ondas" in p:
        print(f"ondas: {p['ondas']}  paralelismo_max: {p['paralelismo_max']}")
        conf = p["conferida"]
        if conf["obrigatoria"]:
            print(f"conferida: {conf['modelo']} teto={conf['teto_brief']} "
                  f"resposta_max={conf['resposta_max_tokens']} "
                  f"(antes de despachar, só problema gritante; detalhe "
                  f"pequeno olha também se tiver dado dele)")
            if conf.get("bloqueada_por_dado_pessoal"):
                print(f"  BLOQUEADA: resíduo pessoal no plano "
                      f"({', '.join(conf['residuos_pessoais'])}) — "
                      f"genericizar antes de enviar a conferida")
        else:
            print(f"conferida: dispensada — {conf['motivo']}")
        print(f"orcamento_total_tokens: {p['orcamento_total_tokens']} "
              f"(subtarefas {p['orcamento_subtarefas_tokens']}"
              + (f" + conferida {conf['teto_brief']})" if conf["obrigatoria"] else ")"))
        if p["mesmo_modelo_repetido"]:
            print(f"mesmo_modelo_repetido: {p['mesmo_modelo_repetido']} (ok, sessões separadas)")
        if a.brief_conferida and conf["obrigatoria"]:
            print("\n--- brief da conferida ---\n" + conf["brief"])
