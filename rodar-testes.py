#!/usr/bin/env python3
"""Runner unico da suite de testes (2026-12-24, loop 24h rodada 5).

Problema: testes espalhados na raiz, em skills/economia-tokens/scripts/ e
gate/, nenhum comando unico — regressao so aparecia se alguem
lembrasse de rodar cada um na mao (parcial por omissão vendido como suíte verde).

Aqui: descoberta por glob (teste novo entra sozinho, sem registro),
timeout por teste, resumo pass/fail/timeout com a ultima linha de cada
um, exit 1 se qualquer um falhar, exit 2 se nenhum teste for achado
(suite vazia nao e verde). --json p/ consumo mecanico.

Uso:
  rodar-testes.py [--timeout 90] [--json] [DIR ...]
  (sem DIR: raiz + skills/economia-tokens/scripts + gate)
"""
import argparse, glob, json, os, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from leitura_limitada import executar_limitado  # noqa: E402

SAIDA_MAX_BYTES = 64 * 1024  # so a ultima linha importa; resto e contado

HERE = os.path.dirname(os.path.abspath(__file__))
PADRAO = [HERE,
          os.path.join(HERE, "skills", "economia-tokens", "scripts"),
          os.path.join(HERE, "gate")]


def descobrir(dirs):
    achados = []
    for d in dirs:
        achados += sorted(glob.glob(os.path.join(d, "teste-*.py"))
                           + glob.glob(os.path.join(d, "teste_*.py")))
    return [os.path.normpath(p) for p in achados]


def rodar(arquivos, timeout):
    resultados = []
    for arq in arquivos:
        t0 = time.monotonic()
        try:
            # rodada 50: capture_output guardava tudo (teste cuspindo
            # 64 MiB = pico 192 MiB); agora so a cauda sob teto, total
            # contado e truncamento declarado no resultado.
            r = executar_limitado([sys.executable, arq], SAIDA_MAX_BYTES,
                                  timeout, cwd=os.path.dirname(arq))
            # stdout manda no resumo; stderr de ferramenta interna (ffmpeg
            # sondando arquivo ausente) nao pode virar a "ultima linha"
            texto = (r.stdout.strip() or r.stderr.strip()).decode(
                "utf-8", errors="replace")
            saida = texto.splitlines()
            ultima = saida[-1] if saida else ""
            if len(ultima) > 500:
                ultima = ultima[:500] + "...[linha cortada]"
            resultados.append({"teste": arq, "exit": r.returncode,
                               "segundos": round(time.monotonic() - t0, 2),
                               "ultima_linha": ultima,
                               "saida_bytes": r.stdout_total + r.stderr_total,
                               "saida_truncada": r.truncado})
        except subprocess.TimeoutExpired:
            resultados.append({"teste": arq, "exit": None,
                               "segundos": round(time.monotonic() - t0, 2),
                               "ultima_linha": f"TIMEOUT >{timeout}s",
                               "saida_bytes": None, "saida_truncada": None})
    return resultados


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="*")
    ap.add_argument("--timeout", type=int, default=90)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    arquivos = descobrir(a.dirs or PADRAO)
    if not arquivos:
        print("rodar-testes: nenhum teste-*.py encontrado (suite vazia != verde)")
        return 2
    resultados = rodar(arquivos, a.timeout)
    falhas = [r for r in resultados if r["exit"] != 0]
    if a.json:
        print(json.dumps({"total": len(resultados), "falhas": len(falhas),
                          "resultados": resultados}, ensure_ascii=False))
    else:
        for r in resultados:
            marca = "PASS" if r["exit"] == 0 else "FAIL"
            print(f"{marca} {os.path.basename(r['teste'])} "
                  f"exit={r['exit']} {r['segundos']}s {r['ultima_linha']}")
        print(f"rodar-testes: {len(resultados) - len(falhas)}/{len(resultados)} PASS"
              + (f" — FALHOU: {', '.join(os.path.basename(r['teste']) for r in falhas)}"
                 if falhas else ""))
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
