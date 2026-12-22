"""Alarme 'ponte degradada: X' (Q1) — lógica pura, testável headless.

Fecha o ponto cego provado em RELATORIO-Q1Q2-AUDITORIA.md: se o seletor
de itens de mensagem for renomeado, rawItems e mensagens vão a 0 juntos
e a condição antiga (raw>0 e msgs==0) nunca disparava. Aqui cada probe
do JS_POLL tem máquina própria: ausente por LIMIAR ciclos seguidos em
estado ready vira degradado; recuperação limpa. Login/loading/error
nunca alarma (error já tem aviso próprio). Conversa nova vazia
declarada pelo JS (emptyConversation) não alarma mensagens.

Sem GTK, sem rede, sem arquivo: hella.py alimenta com o payload do
poll e recebe (degradados, eventos) — evento é linha pronta pro
fake.log, 1 por episódio (degradada/recuperada), sem spam por ciclo.
"""

LIMIAR = 3

# Críticos quebram a conversa (composer/mensagens/enviar); leves só
# degradam um recurso (conversas/voz). Anexo NÃO alarma: input file
# pode só existir após clicar em anexar — probe vai no payload só
# pra diagnóstico, sem virar falso positivo.
CRITICOS = ("composer", "mensagens", "enviar")
LEVES = ("conversas", "voz")
TODOS = CRITICOS + LEVES


def _num(probes, nome):
    try:
        return int(probes.get(nome) or 0)
    except (TypeError, ValueError):
        return 0


def avaliar_probes(data):
    """Payload do JS_POLL -> {probe: ok}. Só chamar em state=ready."""
    probes = data.get("probes") or {}
    mensagens = data.get("messages") or []
    return {
        # composer existe por construção em ready; probe confirma.
        "composer": _num(probes, "composer") > 0,
        # O coração do Q1: mensagens extraídas OU conversa nova vazia
        # declarada. Itens renomeados (items=0, msgs=0, conversa com
        # título) = não-ok e alarma após LIMIAR ciclos.
        "mensagens": len(mensagens) > 0
        or bool(probes.get("emptyConversation")),
        # Botão enviar só existe com texto no composer (provado ao
        # vivo 2026-12-21: banner falso com composer vazio). Sem
        # texto, ausência é normal; com texto e sem botão = degradado
        # (Enter continua fallback do JS_SEND).
        "enviar": _num(probes, "sendButton") > 0
        or _num(probes, "composerText") == 0,
        "conversas": _num(probes, "threads") > 0,
        "voz": _num(probes, "voiceButton") > 0,
    }


class PonteDegradada:
    """Máquina por probe: misses seguidos -> degradado -> recuperado."""

    def __init__(self, limiar=LIMIAR):
        self.limiar = limiar
        self.misses = {nome: 0 for nome in TODOS}
        self.ativos = set()

    def ciclo(self, data):
        """Um poll -> (degradados ordenados, eventos de log do ciclo)."""
        if (data or {}).get("state") != "ready":
            # Login/loading/error: não alarma nem zera episódio em
            # curso; quem limpa aviso nesses estados é o hella.py.
            return sorted(self.ativos), []
        eventos = []
        for nome, ok in avaliar_probes(data).items():
            if ok:
                if nome in self.ativos:
                    self.ativos.discard(nome)
                    eventos.append(f"ponte recuperada: {nome}")
                self.misses[nome] = 0
            else:
                self.misses[nome] += 1
                if self.misses[nome] >= self.limiar \
                        and nome not in self.ativos:
                    self.ativos.add(nome)
                    eventos.append(
                        f"ponte degradada: {nome} "
                        f"(0 ha {self.misses[nome]} ciclos)")
        return sorted(self.ativos), eventos

    @property
    def critico_ativo(self):
        return any(nome in self.ativos for nome in CRITICOS)

    def texto_banner(self):
        """Texto do banner da UI, ou '' se nada degradado."""
        if not self.ativos:
            return ""
        nomes = ", ".join(sorted(self.ativos))
        return (f"Ponte degradada: {nomes} — o layout pode ter "
                "mudado; o debug do cabeçalho mostra a conversa real "
                "(veja fake.log).")
