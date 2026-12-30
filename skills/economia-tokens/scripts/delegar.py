#!/usr/bin/env python3
"""Plano de delegação Hella -> OpenCode com economia de tokens como critério nº1.

Consolida (não duplica) o que já existe na raiz do repo:
  roteador-modelos.py  -> catálogo free/pago, privacidade, cadeia, cooldown
  compact_matrix.py    -> teto de brief por tipo, compact extrativo, matriz deny/ask

Este script NÃO despacha missão, NÃO lê chave e NÃO faz rede. Ele responde:
qual papel, qual modelo (o mais barato que entrega), qual teto de brief,
se o brief cabe, e o que fazer em 429. Quem despacha é a Hella via A2A/SSH,
sempre em sessão nova curta (sem --continue/--session).

Uso:
  python3 delegar.py "corrigir bug do botão enviar e rodar teste"
  python3 delegar.py --brief arquivo.md [--sensivel] [--pago-ok]
                     [--cooldown openrouter,nvidia] [--json]
"""
import argparse, importlib.util, json, os, re, stat, sys
from pathlib import Path

HELLA_APP = Path(os.environ.get("HELLA_APP_DIR") or Path(__file__).resolve().parents[3])

# Brief é texto curto por desenho: maior teto de tokens é 32k (auditoria,
# compact_matrix), ~128 KiB de texto. Rodada 61 do loop 24h: o arquivo era
# lido inteiro sem teto — FIFO travava o planejador pra sempre e arquivo
# gigante era escaneado inteiro só pra concluir que não cabe. Acima do
# teto NÃO se planeja com a metade: scan parcial esconderia segredo/
# resíduo pessoal no rabo do brief (parcial com risco de vazamento).
MAX_BRIEF_BYTES = 256 * 1024

def ler_brief(caminho):
    """Lê o brief só se for arquivo regular sob o teto; senão ValueError
    nomeado. Symlink pra regular vale; pra FIFO/device é recusado."""
    fd = os.open(caminho, os.O_RDONLY | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"brief não é arquivo regular: {caminho}")
        partes, total = [], 0
        while True:
            bloco = os.read(fd, 65536)
            if not bloco:
                break
            total += len(bloco)
            if total > MAX_BRIEF_BYTES:
                raise ValueError(
                    f"brief acima do teto de {MAX_BRIEF_BYTES} bytes: "
                    f"{caminho} (brief aponta arquivo, não cola arquivo; "
                    "compactar ou quebrar a missão)")
            partes.append(bloco)
    finally:
        os.close(fd)
    try:
        return b"".join(partes).decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"brief não é UTF-8: {caminho}") from None

def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HELLA_APP / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

roteador = _load("roteador_modelos", "roteador-modelos.py")
compact_matrix = _load("compact_matrix", "compact_matrix.py")
# Inspector determinístico (padrão Goose, fila novidades-harness #3,
# rodada 17 do loop 24h): egress/loop/repetição no brief antes da
# matriz. Erro bloqueia; aviso vai sinalizado no plano.
inspector = _load("inspector_brief", "inspector_brief.py")

# Papel por tipo de missão. Ordem importa: mecânico < visão < longo < código.
# (inferência nossa a partir dos papéis do roteador; ajustar com uso real)
REGRAS_PAPEL = [
    ("pequeno", r'\b(t[ií]tulo|resum\w*|classific\w*|extrair (lista|nomes)|renomear em lote|traduzir (curto|frase)|legenda curta)'),
    ("visao",   r'\b(screenshot|print|imagem|foto|ocr|layout|visual|ui|interface)\b'),
    ("longo",   r'\b(auditor\w*|varredura|documento (grande|inteiro)|revis[aã]o completa|analisar (o|todo o) (repo|projeto|hist[oó]rico))'),
    ("codigo",  r'\b(bug|corrig\w*|fix|erro|feature|implement\w*|refator\w*|teste|deploy|script|c[oó]digo|instalar|configurar)'),
]
# Brief com segredo de verdade nunca vai pra operário — nem free, nem pago.
RE_SEGREDO = re.compile(
    r'(sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY'
    r'|api[_-]?key\s*[:=]\s*\S+|password\s*[:=]\s*\S+|senha\s*[:=]\s*\S+)', re.I)
RE_SENSIVEL = re.compile(
    r'\b(segredo|credencial|dado pessoal|conversa privada|cofre|\.env\b)', re.I)
# Gate do Protocolo Cérbero (E42, 2026-12-23): brief estruturado sem
# prova_exigida preenchida não despacha; missão curta sem o campo
# despacha com status_maximo=parcial declarado. Valor vazio/TBD
# não conta (mesma regra do lint-erros.py E42).
RE_PROVA_EXIGIDA = re.compile(
    r'prova[ _]exigida\s*[:=]\s*(\S[^\n]*)', re.I)
RE_PROVA_VAZIA = re.compile(r'(tbd|a definir|pendente|n/?a|-{2,}|\?+)\s*$', re.I)

def prova_exigida(texto):
    m = RE_PROVA_EXIGIDA.search(texto)
    if not m or RE_PROVA_VAZIA.match(m.group(1).strip()):
        return None
    return m.group(1).strip()
# Resíduo pessoal do dono: detalhe pequeno TAMBÉM olha se tiver dado dele.
# Vazamento de dado dele é gritante por definição, mesmo pequeno — o scan
# local roda ANTES de montar/enviar o brief da conferida, pra o dado nem
# chegar ao modelo conferente. Só padrões óbvios e baratos; devolve o TIPO
# do resíduo, nunca o valor encontrado.
PADROES_PESSOAIS = [
    ("e-mail", re.compile(r'\b[\w.+-]+@[\w-]+\.[\w.]+\b')),
    ("handle/@", re.compile(r'(?<![\w.])@[A-Za-z0-9_.]{3,}')),
    ("caminho pessoal", re.compile(r'/home/[A-Za-z0-9_.-]+')),
    ("telefone", re.compile(r'\b(?:\+?55\s?)?\(?\d{2}\)?\s?9\d{4}[- ]\d{4}\b')),
    ("cpf", re.compile(r'\b\d{3}\.\d{3}\.\d{3}-\d{2}\b')),
]

def _termos_configurados():
    """Termos pessoais do dono (nome, handle, projeto) vêm de
    HELLA_TERMOS_PESSOAIS (separados por vírgula), nunca hardcoded no repo."""
    bruto = os.environ.get("HELLA_TERMOS_PESSOAIS", "")
    return [x.strip() for x in bruto.split(",") if x.strip()]

def residuos_pessoais(texto):
    """Tipos de resíduo pessoal óbvio no texto (lista vazia = limpo)."""
    texto = texto or ""
    achados = [tipo for tipo, pat in PADROES_PESSOAIS if pat.search(texto)]
    if any(re.search(re.escape(termo), texto, re.I)
           for termo in _termos_configurados()):
        achados.append("termo pessoal configurado")
    return achados
# Tarefa principal (decisão/arquitetura/antes de entregar) passa pela
# conferida do DeepSeek — segundo orquestrador só de conferida, ordem do
# dono (2026-12-22 02:00). Subtarefa mecânica e tarefa pequena, não.
RE_PRINCIPAL = re.compile(
    r'\b(arquitet\w*|migra\w*|redesenh\w*|decis[aã]o|decidir|estrat[eé]gia|'
    r'publicar|lan[çc]ar|antes de entregar|tarefa principal)\b', re.I)
MODELO_CONFERIDA = "opencode/deepseek-v4.1-flash-free"
# Conferida barata por desenho: brief curto, resposta curta, diálogo curto.
# (tetos nossos, validar com uso — ver SKILL.md, seção Inferências)
TETO_BRIEF_CONFERIDA = 2000
RESPOSTA_MAX_CONFERIDA = 300
RODADAS_DIALOGO_MAX = 2
TETO_RODADA_DIALOGO = 1000

def papel_da_missao(texto):
    low = texto.lower()
    for papel, pat in REGRAS_PAPEL:
        if re.search(pat, low):
            return papel
    return "geral"

def ordenar(cadeia):
    """Mais barato que entrega: free antes de pago; sem chave (nativo Zen)
    antes de com chave/stored (Nvidia, cadastro confirmado 2026-12-22);
    provider sem cadastro nem entra na cadeia (roteador filtra); depois
    privacidade e contexto."""
    return sorted(cadeia, key=lambda c: (
        c["custo"] != "free",
        c["env"] is not None,
        roteador.PESO_PRIV[c["privacidade"]],
        c["model"] != "opencode/deepseek-v4.1-flash-free",
        -c["context"]))

def eh_principal(texto):
    return bool(RE_PRINCIPAL.search(texto))

def brief_conferida(plano_resumo, porque=""):
    """Brief da conferida: plano + porquê da Hella + 'só gritante'.

    Conferida por cima, não revisão linha a linha: o DeepSeek só fala se
    achar problema gritante ou melhoria de alto impacto; se estiver ok,
    aprovação curta e acabou. É isso que faz ela custar pouco.
    """
    porque = porque.strip() or ("(preencher antes de enviar, 2-3 linhas: "
                                 "por que decidi fazer assim)")
    return (
        "CONFERIDA RÁPIDA — segundo orquestrador, só por cima.\n"
        "Você NÃO vai executar nada nem revisar linha a linha. Leia o plano "
        "e o porquê, e só aponte problema GRITANTE (erro que quebra, risco "
        "real, desperdício grande de token) ou melhoria de alto impacto. "
        "Detalhe pequeno, gosto e micro-otimização: ignore — EXCETO se "
        "tiver dado do dono (dado pessoal, nome, handle, e-mail, caminho "
        "pessoal, projeto dele): resíduo pessoal, mesmo detalhe pequeno, "
        "é GRITANTE por definição, sempre aponte.\n"
        f"Resposta máx. {RESPOSTA_MAX_CONFERIDA} tokens, num destes formatos:\n"
        "  OK — sem problema gritante.\n"
        "  GRITANTE: <problema> | impacto: <por que importa> | sugestão: <correção>\n"
        "  MELHORIA: <o que muda> | ganho: <por que vale>\n"
        "Não reescreva o plano. Se apontar algo, a Hella explica a decisão "
        f"e vocês dialogam até consenso (máx. {RODADAS_DIALOGO_MAX} rodadas curtas).\n\n"
        f"PLANO:\n{plano_resumo.strip()}\n\n"
        f"PORQUÊ DA HELLA:\n{porque}"
    )

def conferida(plano_resumo, porque="", sensivel=False, cooldown=()):
    """Etapa de conferida do DeepSeek p/ tarefa principal. Não despacha:
    devolve modelo/tetos/brief prontos pra Hella enviar em sessão nova."""
    cadeia = ordenar(roteador.cadeia("geral", sensivel=sensivel,
                                     pago_ok=False, cooldown=cooldown))
    escolhido = next((c for c in cadeia
                      if c["model"] == MODELO_CONFERIDA), None) \
        or next((c for c in cadeia if c["custo"] == "free"), None)
    # Scan local ANTES de montar o brief: se o plano/porquê tem resíduo
    # pessoal, o brief nem é gerado com ele (senão o dado vazaria pro
    # conferente na própria conferida). Bloqueia e manda genericizar.
    residuos = residuos_pessoais(f"{plano_resumo}\n{porque}")
    if residuos:
        brief = ("NÃO ENVIAR — scan local achou resíduo pessoal no plano/"
                 f"porquê ({', '.join(residuos)}). Dado do dono, mesmo "
                 "detalhe pequeno, é gritante por definição: genericizar "
                 "(exemplo neutro, sem nome/handle/caminho/projeto dele) "
                 "e replanejar antes da conferida.")
    else:
        brief = brief_conferida(plano_resumo, porque)
    return {
        "obrigatoria": True,
        "bloqueada_por_dado_pessoal": bool(residuos),
        "residuos_pessoais": residuos,
        "papel": "segundo orquestrador só de conferida (crítico por cima)",
        "momento": "antes de despachar/entregar: conferir o plano custa "
                   "quase nada; refazer execução custa a missão inteira",
        "modelo": escolhido["model"] if escolhido else None,
        "provider": escolhido["provider"] if escolhido else None,
        "custo": "free",
        "nota_modelo": ("DeepSeek free é o conferente padrão (ordem do "
                        "dono); em cooldown dele, próximo free da cadeia; "
                        "conferida nunca usa pago sem --pago-ok"
                        if escolhido else
                        "sem modelo free disponível: aguardar reset, "
                        "não pular a conferida em tarefa principal"),
        "sessao": "nova e curta, separada das sessões operárias",
        "teto_brief": TETO_BRIEF_CONFERIDA,
        "brief_tokens_est": compact_matrix.estimate_tokens(brief),
        "brief_cabe": compact_matrix.estimate_tokens(brief) <= TETO_BRIEF_CONFERIDA,
        "resposta_max_tokens": RESPOSTA_MAX_CONFERIDA,
        "rodadas_dialogo_max": RODADAS_DIALOGO_MAX,
        "teto_por_rodada_dialogo": TETO_RODADA_DIALOGO,
        "se_ok": "aprovação curta ('OK') e despacha/entrega; nada mais se gasta",
        "se_gritante": "diálogo Hella<->DeepSeek até consenso: Hella explica "
                       "a decisão, DeepSeek responde; rodadas curtas e "
                       "limitadas; o que for refeito volta pro plano de "
                       "orquestração antes de despachar",
        "brief": brief,
    }

def plano(texto, sensivel=False, pago_ok=False, cooldown=(),
          principal=None, porque="", estruturado=False):
    prova = prova_exigida(texto)
    if estruturado and not prova:
        return {"decisao": "nao_delegar", "prova_exigida": None,
                "status_maximo": "parcial",
                "motivo": "brief estruturado sem prova_exigida preenchida (gate E42)",
                "acao": "adicionar 1 linha 'prova_exigida: <prova por tipo>' "
                        "(UI=screenshot/estado no alvo, código=diff+teste exit, "
                        "conta=leitura fresca, mídia=frames/áudio) e re-despachar"}
    if RE_SEGREDO.search(texto):
        return {"decisao": "nao_delegar",
                "motivo": "brief contém segredo; missão com segredo não é missão de operário",
                "acao": "remover o segredo e referenciar só o NOME da variável {env:...}"}
    insp = inspector.resumo(texto)
    if insp["bloqueia"]:
        return {"decisao": "nao_delegar",
                "motivo": "inspector determinístico bloqueou o brief: "
                          + ", ".join(sorted({a["id"]
                                              for a in insp["erros"]})),
                "inspector_erros": insp["erros"],
                "acao": "reescrever sem download-e-executa/exfiltração/"
                        "segredo; proibição nomeada ('nunca rode X') passa"}
    matriz = compact_matrix.classify(texto)
    if matriz["decision"] == "deny":
        return {"decisao": "nao_delegar", "motivo": f"matriz deny: {matriz['reason']}",
                "acao": "reescrever a missão fora da zona negada ou pedir aprovação do dono"}
    residuos = residuos_pessoais(texto)
    # Resíduo pessoal no brief = sensível (só zero-retention) e sinalizado
    # no plano; na conferida ele bloqueia o envio (ver conferida()).
    sensivel = sensivel or bool(RE_SENSIVEL.search(texto)) or bool(residuos)
    papel = papel_da_missao(texto)
    cadeia = ordenar(roteador.cadeia(papel, sensivel=sensivel,
                                     pago_ok=pago_ok, cooldown=cooldown))
    if not cadeia:
        return {"decisao": "sem_modelo", "papel": papel, "sensivel": sensivel,
                "motivo": "cadeia vazia (cooldown/sensível sem pago)",
                "acao": "esperar reset do provider ou pedir --pago-ok ao dono; nunca retry cego"}
    limite, tipo = compact_matrix.mission_limit(texto)
    tokens = compact_matrix.estimate_tokens(texto)
    escolhido, resto = cadeia[0], cadeia[1:4]
    if principal is None:
        principal = eh_principal(texto)
    resultado = {
        "decisao": "delegar" if matriz["decision"] == "allow" else "delegar_com_aprovacao",
        "matriz": matriz, "papel": papel, "tipo_teto": tipo,
        "sensivel": sensivel, "residuos_pessoais": residuos,
        "modelo": escolhido["model"], "provider": escolhido["provider"],
        "custo": escolhido["custo"], "privacidade": escolhido["privacidade"],
        "requer_chave_env": escolhido["env"],  # só o NOME, nunca o valor
        "nota_limite": escolhido["nota"],
        "fallback_429": [c["model"] for c in resto],
        "brief_tokens_est": tokens, "teto_brief": limite,
        "brief_cabe": tokens <= limite,
        "sessao": "nova e curta, sem --continue/--session; 1 missão = 1 sessão",
        "em_429": "marcar provider em cooldown até o reset e re-despachar em sessão nova no próximo da cadeia; não retentar no mesmo",
        "catalogo_verificado": roteador.VERIFICADO,
        "principal": principal,
        "inspector_avisos": insp["avisos"],
        "prova_exigida": prova,
        "status_maximo": "completo" if prova else "parcial",
    }
    if not prova:
        resultado["aviso_prova"] = (
            "sem prova_exigida: entrega fecha no máximo como parcial "
            "até a prova por tipo ser definida e conferida")
    if principal:
        resumo = (f"Missão: {texto.strip()}\n"
                  f"Roteamento: papel {papel} -> {escolhido['model']} "
                  f"({escolhido['custo']}), teto de brief {limite} tokens, "
                  f"sessão nova curta.")
        resultado["conferida"] = conferida(resumo, porque=porque,
                                           sensivel=sensivel,
                                           cooldown=cooldown)
    return resultado

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("missao", nargs="?", default="")
    ap.add_argument("--brief", help="arquivo com o brief completo")
    ap.add_argument("--sensivel", action="store_true")
    ap.add_argument("--pago-ok", action="store_true",
                    help="só com OK explícito do dono p/ gastar")
    ap.add_argument("--principal", action="store_true",
                    help="tarefa principal: inclui conferida do DeepSeek")
    ap.add_argument("--porque", default="",
                    help="porquê da decisão da Hella (vai no brief da conferida)")
    ap.add_argument("--cooldown", default="", help="providers descansando, separados por vírgula")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        texto = ler_brief(a.brief) if a.brief else a.missao
    except (OSError, ValueError) as e:
        ap.error(str(e))
    if not texto.strip():
        ap.error("passe a missão ou --brief arquivo")
    p = plano(texto, a.sensivel, a.pago_ok,
              [x for x in a.cooldown.split(",") if x],
              principal=True if a.principal else None, porque=a.porque,
              estruturado=bool(a.brief))
    if a.json:
        print(json.dumps(p, indent=2, ensure_ascii=False)); sys.exit(0)
    for k, v in p.items():
        print(f"{k}: {v}")
