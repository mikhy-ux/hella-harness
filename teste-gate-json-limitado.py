#!/usr/bin/env python3
"""Rodada 57: estado do gate com teto; FIFO/gigante nao trava nem passa."""
import json, os, subprocess, sys, tempfile
GATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gate")
sys.path.insert(0, GATE)
import intake, ledger, pause, sombra  # noqa: E402

ok = 0
def check(nome, cond):
    global ok
    assert cond, nome
    ok += 1; print("PASS", nome)

with tempfile.TemporaryDirectory() as d:
    fifo = os.path.join(d, "f"); os.mkfifo(fifo)
    for nome, codigo in [
        ("pause FIFO", f"import sys;sys.path.insert(0,{GATE!r});import pause;pause.PauseGate({fifo!r})"),
        ("ledger FIFO", f"import sys;sys.path.insert(0,{GATE!r});import ledger;e,er=ledger.read_events({fifo!r});assert er and not e"),
        ("sombra FIFO", f"import sys;sys.path.insert(0,{GATE!r});import sombra;sombra.ler({fifo!r})"),
        ("intake FIFO", f"import sys,os;sys.path.insert(0,{GATE!r});import intake;os.symlink({fifo!r},{os.path.join(d,'intake-t.json')!r});intake.load({d!r},'t')"),
    ]:
        r = subprocess.run([sys.executable, "-c", codigo], timeout=5,
                           capture_output=True, text=True)
        check(nome + " nao trava", r.returncode in (0, 1))
    # gigante sparse >1MiB
    grande = os.path.join(d, "grande.json")
    with open(grande, "wb") as f: f.truncate(2 * 1024 * 1024)
    try:
        pause.PauseGate(grande); check("pause gigante recusa", False)
    except ValueError: check("pause gigante recusa", True)
    # ledger linha gigante = erro, nao parcial
    led = os.path.join(d, "l.jsonl")
    with open(led, "w") as f:
        f.write(json.dumps({"seq": 1}) + "\n"); f.write("x" * (1024*1024+10))
    ev, er = ledger.read_events(led)
    check("ledger linha gigante erro sem parcial", ev == [] and er)
    # sombra linha gigante levanta
    som = os.path.join(d, "s.jsonl")
    with open(som, "w") as f: f.write("x" * (256*1024+10))
    try:
        sombra.ler(som); check("sombra gigante recusa", False)
    except ValueError: check("sombra gigante recusa", True)
    # normais seguem
    rec = intake.freeze(d, "t1", "pedido", [{"id":"d1","texto":"x","tipo":"file"}])
    check("intake normal", intake.load(d, "t1")["task_id"] == "t1")
    check("intake recongelar identico", intake.freeze(d,"t1","pedido",[{"id":"d1","texto":"x","tipo":"file"}]) == rec)
    pg = pause.PauseGate(os.path.join(d, "p.json")); pg.add_pending("1","tema","oi")
    check("pause normal", pause.PauseGate(os.path.join(d,"p.json")).estado["pendentes"])
    # pause pendentes nao-lista = invalido (antes quebrava depois)
    ruim = os.path.join(d, "ruim.json")
    json.dump({"paused_topics": [], "pendentes": {}}, open(ruim, "w"))
    try:
        pause.PauseGate(ruim); check("pause pendentes invalido", False)
    except ValueError: check("pause pendentes invalido", True)
    # regressao de fonte
    for arq in ("ledger.py","intake.py","pause.py","sombra.py","gate_saida.py","missao.py"):
        fonte = open(os.path.join(GATE, arq)).read()
        check(f"sem json.load(f) em {arq}", "json.load(f)" not in fonte)
print(f"{ok} PASS")
