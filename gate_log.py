#!/usr/bin/env python3
"""Log estruturado de sessao do gate do Protocolo Cérbero (2026-12-23, loop 24h).

Fecha dois gaps declarados: lint era so textual (sem log estruturado da
sessao) e metricas-gate.jsonl nao media taxa de falsa conclusao (sem
denominador). Aqui: schema validado na escrita, conclusao aprovada exige
prova (tipo+ref), segredo/prompt recusados, e resumo com taxa honesta
(None sem denominador, nunca 0 inventado).

Taxa de falsa conclusao = tarefas distintas com correcao_dono ou
reprovacao_juiz / tarefas distintas com conclusao_aprovada. bloqueio_lint
e prevencao (pegou antes de entregar), nao falsa conclusao: fica fora do
numerador. Eventos legados (inicio_registro/bloqueio_lint sem sessao_id,
anteriores a este schema) sao aceitos na leitura e contados a parte;
escrita nova exige sessao_id+tarefa_id.

Uso:
  gate_log.py registrar --tipo conclusao_aprovada --sessao S --tarefa T \
      --prova-tipo teste --prova-ref "teste-gate-log.py exit 0" [--regra E43] [--detalhe ...]
  gate_log.py resumo [--arquivo metricas-gate.jsonl]
  gate_log.py validar [--arquivo metricas-gate.jsonl]
"""
import argparse, json, os, re, sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT = os.path.join(HERE, "metricas-gate.jsonl")
TIPOS = {"inicio_registro", "bloqueio_lint", "reprovacao_juiz",
         "correcao_dono", "conclusao_aprovada", "conclusao_parcial"}
PROVA_TIPOS = {"teste", "diff", "screenshot", "frames", "leitura_fresca",
               "arquivo", "exit_code", "estado_alvo"}
CHAVES_PROIBIDAS = {"token", "password", "senha", "secret", "prompt",
                    "api_key", "apikey", "cookie", "authorization"}
CARA_DE_CHAVE = re.compile(r"\b(sk-[A-Za-z0-9_-]{16,}|ctx7sk-[A-Za-z0-9_-]{8,})")
LEGADO_OK = {"inicio_registro", "bloqueio_lint"}
# Rodada 62: leitura linha a linha sem teto -- linha de 64 MiB era
# carregada inteira (pico 173 MB) e FIFO travava. Maior linha real
# hoje: 843 bytes; tetos declarados, acima vira erro nomeado.
LINHA_MAX_BYTES = 256 * 1024
TOTAL_MAX_BYTES = 64 * 1024 * 1024


def validar_evento(ev, novo=True):
    """Retorna lista de erros (vazia = ok). novo=False aceita legado."""
    erros = []
    if not isinstance(ev, dict):
        return ["evento nao e objeto JSON"]
    for k in ev:
        if k.lower() in CHAVES_PROIBIDAS:
            erros.append(f"chave proibida no log: {k}")
    for v in ev.values():
        if isinstance(v, str) and CARA_DE_CHAVE.search(v):
            erros.append("valor com cara de chave real no log")
    tipo = ev.get("tipo")
    if tipo not in TIPOS:
        erros.append(f"tipo desconhecido: {tipo!r}")
        return erros
    legado = not ev.get("sessao_id") and not ev.get("tarefa_id")
    if legado and not novo and tipo in LEGADO_OK:
        if not (ev.get("data") or ev.get("ts")):
            erros.append("legado sem data/ts")
        return erros
    for campo in ("sessao_id", "tarefa_id"):
        if not str(ev.get(campo) or "").strip():
            erros.append(f"{campo} obrigatorio")
    if not (ev.get("ts") or ev.get("data")):
        erros.append("ts/data obrigatorio")
    if tipo == "conclusao_aprovada":
        if ev.get("prova_tipo") not in PROVA_TIPOS:
            erros.append("conclusao_aprovada exige prova_tipo valido "
                         f"({sorted(PROVA_TIPOS)})")
        if not str(ev.get("prova_ref") or "").strip():
            erros.append("conclusao_aprovada exige prova_ref preenchida")
    if tipo in ("bloqueio_lint", "reprovacao_juiz", "correcao_dono") \
            and not str(ev.get("detalhe") or ev.get("regra") or "").strip():
        erros.append(f"{tipo} exige regra ou detalhe")
    return erros


def ler(arquivo):
    """(eventos, erros_com_linha). Linha corrompida vira erro, nao some."""
    from leitura_limitada import iter_linhas_limitado
    eventos, erros = [], []
    if not os.path.exists(arquivo):
        return eventos, erros
    try:
        for i, cru in iter_linhas_limitado(arquivo, LINHA_MAX_BYTES,
                                           TOTAL_MAX_BYTES):
            if cru is None:
                erros.append(f"linha {i}: passa do teto de "
                             f"{LINHA_MAX_BYTES} bytes (descartada)")
                continue
            if not cru.strip():
                continue
            try:
                ev = json.loads(cru.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as e:
                msg = getattr(e, "msg", "nao e UTF-8")
                erros.append(f"linha {i}: JSON invalido ({msg})")
                continue
            for erro in validar_evento(ev, novo=False):
                erros.append(f"linha {i}: {erro}")
            eventos.append(ev)
    except (OSError, ValueError) as e:
        # parcial declarado: resumo/validar saem com erro, nunca verdes
        erros.append(f"arquivo ilegivel/incompleto: {e}")
    return eventos, erros


def registrar(arquivo, ev):
    ev = dict(ev)
    ev.setdefault("ts", datetime.now(timezone.utc).isoformat())
    erros = validar_evento(ev, novo=True)
    if erros:
        return erros
    with open(arquivo, "a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    return []


def resumo(eventos):
    cont = {t: 0 for t in sorted(TIPOS)}
    aprovadas, falsas, legados = set(), set(), 0
    for ev in eventos:
        tipo = ev.get("tipo")
        if tipo in cont:
            cont[tipo] += 1
        if not ev.get("sessao_id") and tipo in LEGADO_OK:
            legados += 1
        tarefa = ev.get("tarefa_id")
        if not tarefa:
            continue
        if tipo == "conclusao_aprovada":
            aprovadas.add(tarefa)
        if tipo in ("correcao_dono", "reprovacao_juiz"):
            falsas.add(tarefa)
    # falsa so conta sobre tarefa que foi dada como aprovada; correcao
    # sobre parcial declarado nao e falsa conclusao
    falsas_aprovadas = falsas & aprovadas
    taxa = (len(falsas_aprovadas) / len(aprovadas)) if aprovadas else None
    return {"eventos": len(eventos), "por_tipo": cont, "legados": legados,
            "tarefas_conclusao_aprovada": len(aprovadas),
            "tarefas_falsa_conclusao": len(falsas_aprovadas),
            "taxa_falsa_conclusao": taxa}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--arquivo", default=DEFAULT)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("registrar")
    r.add_argument("--tipo", required=True)
    r.add_argument("--sessao", required=True)
    r.add_argument("--tarefa", required=True)
    r.add_argument("--regra"); r.add_argument("--detalhe")
    r.add_argument("--prova-tipo"); r.add_argument("--prova-ref")
    sub.add_parser("resumo"); sub.add_parser("validar")
    a = p.parse_args(argv)
    if a.cmd == "registrar":
        ev = {"tipo": a.tipo, "sessao_id": a.sessao, "tarefa_id": a.tarefa}
        for k, v in (("regra", a.regra), ("detalhe", a.detalhe),
                     ("prova_tipo", a.prova_tipo), ("prova_ref", a.prova_ref)):
            if v:
                ev[k] = v
        erros = registrar(a.arquivo, ev)
        if erros:
            for e in erros:
                print("RECUSADO", e)
            return 1
        print("registrado", a.tipo, a.tarefa)
        return 0
    eventos, erros = ler(a.arquivo)
    if a.cmd == "validar":
        for e in erros:
            print("FAIL", e)
        print(f"gate_log: {len(erros)} erro(s) em {len(eventos)} evento(s)")
        return 1 if erros else 0
    print(json.dumps(resumo(eventos), ensure_ascii=False, indent=1))
    if erros:
        print(f"AVISO: {len(erros)} linha(s) invalida(s)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
