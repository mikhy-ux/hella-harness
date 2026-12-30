#!/usr/bin/env python3
"""Pausa deterministica do gate do Protocolo Cérbero (passo 4, DeepSeek secao 6).

Estado explicito, nao interpretacao livre:
  paused_topics: [{topic_id, msg_origem, set_at}]
  pendentes:     [{id, topic_id, texto, kind, criado_em}]  (etiquetados
                  por topic_id na criacao; sem topic_id nao entra)
  eventos:       [{event, topic_id, ts, ...}]  (suppressed_pending etc.)

Regras:
- Deteccao de pausa/reabertura e lexica conservadora e SO sobre mensagem
  do usuario (role="user"). Mensagem do agente/sistema nunca pausa nem
  reabre. Prefere falso positivo (suprimir demais) a falso negativo
  (cobrar tema pausado): pausa sem tema identificavel vira topic_id="*"
  (global). Negacao explicita ("nao pausa", "nao para de cobrar") nao
  dispara.
- Supressao mecanica: item kind="request" (cobranca/lembrete/pedido de
  decisao) de tema pausado nao sai; cada supressao grava evento
  suppressed_pending (reason_code="paused_suppressed").
- Item kind="report" (relato de erro/falha) NUNCA e suprimido, nem em
  tema pausado nem em pausa global: pausa nao silencia falha.
- Reabertura so explicita ("pode voltar com X", "retoma X", "despausa",
  "pode cobrar X"...). Silencio/tempo nao reabre.

API (gate_saida.py / orquestradora):
  gate = PauseGate(path)                  # carrega ou cria estado
  gate.add_pending(id, topic_id, texto, kind="request"|"report")
  gate.process_user_message(texto, role="user", msg_id=None)
      -> {"acao": "pausa"|"reabertura"|None, "topic_ids": [...]}
  gate.emitir(itens) -> (entregues, suprimidos)
      itens: [{id?, topic_id, kind, texto}]  (kind default "request")
  gate.is_paused(topic_id) -> bool
  gate.paused_topics() -> lista persistida

Estado corrompido nao e "sem pausa": PauseGate levanta ValueError
(fail-closed; quem chama decide, nunca dessuprime em silencio).
Escrita atomica (tmp + os.replace).
"""
import argparse, json, os, re, sys, unicodedata
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import leitura_gate

GLOBAL = "*"
KINDS = ("request", "report")
STOPWORDS = {"cobranca", "cobrando", "cobrar", "lembrando", "lembrar",
             "isso", "esse", "essa", "este", "esta", "tema", "assunto",
             "de", "do", "da", "na", "no", "sobre", "com", "o", "a",
             "os", "as", "um", "uma", "pra", "para", "por", "favor",
             "deixa", "la", "chega", "pausa", "pausar", "esquece",
             "quieto", "volta", "voltar", "retoma", "retomar"}

# Reabertura checada ANTES da pausa ("despausa" contem "pausa").
REABERTURA = [
    r"\bpode voltar\b", r"\bvolta com\b", r"\bvolta a cobrar\b",
    r"\bretoma(r)?\b", r"\bpode retomar\b", r"\breabre\b",
    r"\bdespausa(r)?\b", r"\bpode cobrar\b",
    # "continua com/o/a X" reabre X; "continua" solto nao (parafrase)
    r"\bcontinua (com|o|a|os|as|no|na)\b",
    r"\bpode continuar\b",
]
PAUSA = [
    r"\bpausa(r|ndo|do|da)?\b",
    # "chega" interjeicao ("chega.", "chega de cobrar"); "chega amanha"
    # (verbo chegar) NAO pausa
    r"(?:^|[.!?]\s*)chega\s*(?:[.!?,]|$)",
    r"\bchega de\b",
    r"\bdeixa (pra|para) la\b",
    r"\bdeixa quieto\b",
    r"\besquece (isso|esse|essa)\b",
    # "para" imperativo ("para.", "para, ...", "para de/com"); "para o
    # orcamento usa X" (preposicao) NAO pausa
    r"(?:^|[.!?]\s*)para\s*(?:[.!?,]|$)",
    r"\bpara (de|com)\b",
    r"\bpode parar\b",
    r"\bnao (me )?cobra\b",
    r"\bnao fica (me )?(cobrando|lembrando)\b",
    r"\bsem cobranca\b",
]


def _norm(texto):
    t = unicodedata.normalize("NFKD", str(texto or ""))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return t.lower()


def _slug(texto):
    return re.sub(r"[^a-z0-9]+", "-", _norm(texto)).strip("-")


def _agora():
    return datetime.now(timezone.utc).isoformat()


class PauseGate:
    def __init__(self, path):
        self.path = path
        if os.path.exists(path):
            # corrompido/gigante/especial -> levanta (fail-closed)
            estado = leitura_gate.ler_json_limitado(path)
            if not isinstance(estado, dict) or \
                    not isinstance(estado.get("paused_topics"), list) or \
                    not isinstance(estado.get("pendentes", []), list) or \
                    not isinstance(estado.get("eventos", []), list):
                raise ValueError(f"estado de pausa invalido: {path}")
            self.estado = estado
        else:
            self.estado = {"paused_topics": [], "pendentes": [],
                           "eventos": []}
        self.estado.setdefault("pendentes", [])
        self.estado.setdefault("eventos", [])

    # -- persistencia -------------------------------------------------
    def _save(self):
        d = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(d, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.estado, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def _evento(self, event, **kw):
        ev = {"event": event, "ts": _agora(), **kw}
        self.estado["eventos"].append(ev)
        return ev

    # -- pendentes etiquetados ---------------------------------------
    def add_pending(self, pid, topic_id, texto, kind="request"):
        if not str(topic_id or "").strip():
            raise ValueError("pendente exige topic_id (etiqueta na criacao)")
        if kind not in KINDS:
            raise ValueError(f"kind invalido: {kind!r} (request|report)")
        item = {"id": pid, "topic_id": _slug(topic_id), "texto": texto,
                "kind": kind, "criado_em": _agora()}
        self.estado["pendentes"] = [p for p in self.estado["pendentes"]
                                     if p.get("id") != pid]
        self.estado["pendentes"].append(item)
        self._save()
        return item

    # -- estado de pausa ----------------------------------------------
    def paused_topics(self):
        return list(self.estado["paused_topics"])

    def is_paused(self, topic_id):
        tid = _slug(topic_id)
        return any(p["topic_id"] in (tid, GLOBAL)
                   for p in self.estado["paused_topics"])

    def _temas_conhecidos(self):
        temas = {p["topic_id"] for p in self.estado["pendentes"]}
        temas |= {p["topic_id"] for p in self.estado["paused_topics"]}
        return temas - {GLOBAL}

    def _resolver_temas(self, norm, topic_id=None):
        """Tema(s) da mensagem: explicito > conhecido citado > captura
        apos a frase de pausa/reabertura > global (conservador)."""
        if topic_id:
            return [_slug(topic_id)]
        citados = [t for t in sorted(self._temas_conhecidos())
                   if t and re.search(r"\b" + re.escape(t.replace("-", " "))
                                      + r"\b", norm.replace("-", " "))]
        if citados:
            return citados
        m = re.search(r"(?:pausa\w*|chega|para|retoma\w*|volta|reabre|"
                      r"despausa\w*|cobra\w*|continua)\b(.*)$", norm)
        if m:
            palavras = [w for w in re.findall(r"[a-z0-9]+", m.group(1))
                        if w not in STOPWORDS]
            if palavras:
                return ["-".join(palavras[:3])]
        return [GLOBAL]

    @staticmethod
    def _casa(padroes, norm):
        for padrao in padroes:
            for m in re.finditer(padrao, norm):
                # negacao explicita logo antes nao dispara, exceto nos
                # padroes que ja comecam com "nao" (nao cobra etc.)
                antes = norm[max(0, m.start() - 12):m.start()]
                if not padrao.startswith(r"\bnao") and \
                        re.search(r"\bnao\s+$", antes):
                    continue
                # "uma pausa"/"a pausa" (substantivo) nao e ordem
                if "pausa" in padrao and re.search(
                        r"\b(uma|a|da|na)\s+$", antes):
                    continue
                return True
        return False

    def process_user_message(self, texto, role="user", msg_id=None):
        """So mensagem do usuario pausa/reabre. Clausulas separadas
        (, ; mas) sao avaliadas uma a uma: "pausa A, continua B"
        pausa A E reabre B. Mencao/pergunta sobre tema pausado NAO
        reabre (reabertura implicita nao existe; so explicita)."""
        if role != "user":
            return {"acao": None, "topic_ids": [], "acoes": [],
                    "motivo": "so mensagem do usuario pausa/reabre"}
        norm = _norm(texto)
        clausulas = [c.strip() for c in
                     re.split(r"[,;]|\bmas\b", norm) if c.strip()]
        acoes, temas_todos = [], []
        for clausula in clausulas or [norm]:
            if self._casa(REABERTURA, clausula):
                temas = self._resolver_temas(clausula)
                antes = len(self.estado["paused_topics"])
                if GLOBAL in temas:
                    self.estado["paused_topics"] = []
                else:
                    self.estado["paused_topics"] = [
                        p for p in self.estado["paused_topics"]
                        if p["topic_id"] not in temas
                        and p["topic_id"] != GLOBAL]
                removidos = antes - len(self.estado["paused_topics"])
                self._evento("topic_reopened", topic_ids=temas,
                             msg_origem=msg_id or texto,
                             removidos=removidos)
                acoes.append({"acao": "reabertura", "topic_ids": temas,
                              "removidos": removidos})
                temas_todos += temas
            elif self._casa(PAUSA, clausula):
                temas = self._resolver_temas(clausula)
                for tid in temas:
                    if not any(p["topic_id"] == tid
                               for p in self.estado["paused_topics"]):
                        self.estado["paused_topics"].append(
                            {"topic_id": tid,
                             "msg_origem": msg_id or texto,
                             "set_at": _agora()})
                    self._evento("topic_paused", topic_id=tid,
                                 msg_origem=msg_id or texto)
                acoes.append({"acao": "pausa", "topic_ids": temas})
                temas_todos += temas
        if not acoes:
            return {"acao": None, "topic_ids": [], "acoes": []}
        self._save()
        tipos = {a["acao"] for a in acoes}
        resultado = {"acao": tipos.pop() if len(tipos) == 1 else "mista",
                     "topic_ids": temas_todos, "acoes": acoes}
        if len(acoes) == 1 and "removidos" in acoes[0]:
            resultado["removidos"] = acoes[0]["removidos"]
        return resultado

    # -- supressao mecanica -------------------------------------------
    def emitir(self, itens):
        """(entregues, suprimidos). report nunca suprimido; request de
        tema pausado suprimido com evento suppressed_pending."""
        entregues, suprimidos = [], []
        for item in itens:
            kind = item.get("kind", "request")
            if kind not in KINDS:
                raise ValueError(f"kind invalido: {kind!r}")
            topic_id = item.get("topic_id")
            if kind == "report" or not topic_id or \
                    not self.is_paused(topic_id):
                entregues.append(item)
            else:
                suprimidos.append(item)
                self._evento("suppressed_pending",
                             topic_id=_slug(topic_id),
                             pending_id=item.get("id"),
                             reason_code="paused_suppressed")
        if suprimidos:
            self._save()
        return entregues, suprimidos

    def eventos(self, event=None):
        evs = self.estado["eventos"]
        return [e for e in evs if e["event"] == event] if event else list(evs)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--estado", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "pause-state.json"))
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    m = sub.add_parser("mensagem"); m.add_argument("texto")
    m.add_argument("--role", default="user")
    d = sub.add_parser("pendente")
    d.add_argument("id"); d.add_argument("topic_id"); d.add_argument("texto")
    d.add_argument("--kind", default="request", choices=KINDS)
    sub.add_parser("emitir-pendentes")
    a = p.parse_args(argv)
    gate = PauseGate(a.estado)
    if a.cmd == "status":
        print(json.dumps({"paused_topics": gate.paused_topics(),
                          "pendentes": gate.estado["pendentes"]},
                         ensure_ascii=False))
    elif a.cmd == "mensagem":
        print(json.dumps(gate.process_user_message(a.texto, role=a.role),
                         ensure_ascii=False))
    elif a.cmd == "pendente":
        print(json.dumps(gate.add_pending(a.id, a.topic_id, a.texto,
                                          kind=a.kind), ensure_ascii=False))
    elif a.cmd == "emitir-pendentes":
        entregues, suprimidos = gate.emitir(gate.estado["pendentes"])
        print(json.dumps({"entregues": entregues,
                          "suprimidos": suprimidos}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
