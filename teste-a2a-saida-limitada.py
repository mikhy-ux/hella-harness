#!/usr/bin/env python3
"""Saida do trabalhador com teto DURANTE a leitura (rodada 37).

Bug: proc.communicate() acumulava a saida inteira em memoria e
_truncate so cortava depois (provado: 20.000.000 chars capturados
com MAX_OUTPUT=60000). Trabalhador cuspindo sem parar estourava a
RAM do notebook de 8 GB antes do TASK_TIMEOUT. Agora SaidaLimitada
guarda cabeca+cauda (~2*teto) e conta o meio descartado.
"""
import os
import subprocess
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a2a_server as a2a

falhas = []
total = [0]


def check(nome, cond):
    total[0] += 1
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas.append(nome)


# Pequena: intacta, sem marcador.
c = a2a.SaidaLimitada(teto=100)
c.append("ola ")
c.append("mundo")
check("saida pequena intacta", c.texto() == "ola mundo" and c.total == 9)

# Logo acima do teto: cabeca+cauda sem duplicar nem perder.
c = a2a.SaidaLimitada(teto=10)
c.append("0123456789ABCDE")  # 15 chars
check("pouco acima do teto nao duplica",
      c.texto() == "0123456789ABCDE")

# Gigante em chunks: teto de memoria, cabeca e cauda presentes,
# meio contado.
c = a2a.SaidaLimitada(teto=1000)
c.append("INICIO" + "x" * 500000)
c.append("y" * 500000 + "FIM-QUOTA")
t = c.texto()
check("total conta tudo", c.total == 1000015)
check(f"texto limitado (~2*teto, len={len(t)})", len(t) <= 2100)
check("cabeca preservada", t.startswith("INICIO"))
check("cauda preservada (erro no fim)", t.endswith("FIM-QUOTA"))
check("descartados declarados", "descartados" in t)

# Subprocess real cuspindo 5 MB: dreno nao trava no pipe cheio e
# a captura segue limitada.
proc = subprocess.Popen(
    [sys.executable, "-c",
     "import sys; sys.stdout.write('A'*5000000);"
     " sys.stdout.write('quota no fim')"],
    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    text=True, errors="replace")
cap = a2a.SaidaLimitada()
leitor = threading.Thread(target=a2a._drenar_saida, args=(proc, cap),
                          daemon=True)
leitor.start()
rc = proc.wait(timeout=30)
leitor.join(timeout=10)
t = cap.texto()
check("subprocess 5MB termina rc=0", rc == 0 and not leitor.is_alive())
check(f"captura 5MB limitada (len={len(t)})",
      len(t) <= 2 * a2a.MAX_OUTPUT + 200)
check("cauda do subprocess presente", t.endswith("quota no fim"))
check("total do subprocess exato", cap.total == 5000012)

print(f"\n{total[0] - len(falhas)}/{total[0]} PASS")
sys.exit(1 if falhas else 0)
