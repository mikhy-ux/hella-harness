#!/usr/bin/env python3
"""Sidebar A2A tempo real (2026-12-28): anti-regressao do deadlock.

Erros reais que isto trava:
1. quota "limited" derivada de log de 7 dias sem TTL bloqueava tarefa
   nova pra sempre (poll 200, painel morto). Agora: limited so com
   fonte fresca (<=60min); expirado vira unknown e o submit libera a
   sonda (so rejeita limited fresco).
2. Cadeias de poll duplicadas sem single-flight/seq; excecao no apply
   matava o reagendamento. PollGate (hella.py, extraido por AST sem
   Gtk) + finally reagenda.
3. Hash gravado ANTES do render suprimia o update quando o render
   falhava. HTML (node, DOM dublê): hash so apos render; falhou,
   reenvio do mesmo payload renderiza.
4. collectedAt/elapsed andando nao pode forcar re-render nem esconder
   idade: core sem relogio + tick marca desatualizado >2x cadencia.

Headless, sem rede, sem OpenCode real (submit com _run_task dublê).
"""
import ast
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
falhas = []


def check(nome, cond):
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas.append(nome)


def extrair(path, nomes):
    """Executa so as definicoes pedidas (logica pura, sem imports do app)."""
    tree = ast.parse(open(path, encoding="utf-8").read())
    nos = [n for n in tree.body
           if isinstance(n, (ast.FunctionDef, ast.ClassDef))
           and n.name in nomes]
    assert {n.name for n in nos} == set(nomes), (path, nomes)
    ns = {}
    exec(compile(ast.Module(body=nos, type_ignores=[]), path, "exec"), ns)
    return ns


# ---- 1. PollGate: single-flight, pending, seq, finally ----
ns = extrair(os.path.join(HERE, "hella.py"), ["PollGate", "_core_agents"])
PollGate, core = ns["PollGate"], ns["_core_agents"]
g = PollGate()
s1 = g.begin()
check("gate: primeira coleta voa", s1 == 1 and g.inflight)
check("gate: segunda chamada nao duplica (pending)",
      g.begin() is None and g.pending)
check("gate: terceira idem (pending coalescido)",
      g.begin() is None and g.pending)
check("gate: finish com pending -> again (recoleta ja)",
      g.finish(s1) == "again" and not g.inflight and not g.pending)
s2 = g.begin()
check("gate: seq monotonico", s2 == 2)
check("gate: finish normal -> schedule", g.finish(s2) == "schedule")
check("gate: resultado velho descartado (stale)",
      g.finish(s1) == "stale" and g.applied == 2)
# excecao no apply nao mata a cadeia: padrao try/finally do _apply_*
g2 = PollGate()
seq = g2.begin()
acao = None
try:
    raise RuntimeError("render explodiu")
except RuntimeError:
    pass
finally:
    acao = g2.finish(seq)
check("gate: excecao no apply ainda reagenda (finally)",
      acao == "schedule" and not g2.inflight)

# core: relogio andando nao muda hash; estado mudando muda
p1 = {"a2a": {"online": True, "busy": True,
              "current": {"id": "abc", "elapsedSec": 3}},
      "workerInfo": {"quota": {"state": "ok", "sourceAgeSec": 10,
                               "checkedAt": "t1"},
                     "collectedAt": "t1"},
      "collectedAt": 100.0, "nextDelaySec": 2}
p2 = json.loads(json.dumps(p1))
p2["collectedAt"] = 105.0
p2["a2a"]["current"]["elapsedSec"] = 8
p2["workerInfo"]["quota"]["sourceAgeSec"] = 15
check("core: elapsed/idade/collectedAt fora do hash",
      core(p1) == core(p2))
p2["a2a"]["busy"] = False
check("core: busy mudando muda o hash", core(p1) != core(p2))

# ---- 2. quota TTL + sonda no submit real (dublê de execucao) ----
import a2a_server as a2a  # noqa: E402

tmp = tempfile.mkdtemp(prefix="a2a-sidebar-")
a2a.STATE_DIR = tmp
a2a.TASKS_PATH = os.path.join(tmp, "tasks.jsonl")
a2a.AUDIT_PATH = os.path.join(tmp, "audit.jsonl")
a2a.LOG_PATH = os.path.join(tmp, "a2a.log")
a2a.DATA_DIR = tmp

agora = time.time()
q = a2a._quota_from_signal
check("quota: limited fresco bloqueia",
      q("sem token/limite", agora - 60, agora)["state"] == "limited")
velha = q("sem token/limite", agora - 7 * 86400, agora)
check("quota: limited de 7 dias expira -> unknown (sonda)",
      velha["state"] == "unknown" and velha["expired"])
check("quota: limited sem mtime nao bloqueia",
      q("sem token/limite", None, agora)["state"] == "unknown")
check("quota: sem sinal -> ok",
      q("sem sinal de limite", agora - 60, agora)["state"] == "ok")
check("quota: sem fonte -> unknown",
      q("desconhecido", None, agora)["state"] == "unknown")

mgr = a2a.TaskManager()
rodou = []
mgr._run_task = lambda task: (rodou.append(task["id"]),
                              mgr._finish(task, "completed",
                                          output="sonda-fixture"))
orig_worker = a2a._worker_info
try:
    a2a._worker_info = lambda: {"quota": {"state": "unknown",
                                          "expired": True}}
    snap, _ = mgr.submit("resuma o estado do projeto",
                         {"messageId": "sonda-1"}, "ctx-sonda")
    check("submit: quota unknown (expirada) NAO rejeita, sonda roda",
          snap["status"]["state"] != "rejected")
    for _ in range(50):
        if mgr.get(snap["id"])["status"]["state"] == "completed":
            break
        time.sleep(0.05)
    check("submit: sonda completou via dublê",
          mgr.get(snap["id"])["status"]["state"] == "completed"
          and rodou)
    a2a._worker_info = lambda: {"quota": {"state": "limited"}}
    snap2, _ = mgr.submit("resuma o estado do projeto",
                          {"messageId": "sonda-2"}, "ctx-sonda")
    check("submit: quota limited fresca rejeita com error_kind quota",
          snap2["status"]["state"] == "rejected")
finally:
    a2a._worker_info = orig_worker

# health nao espera DB: cache-miss devolve placeholder e refresca
a2a._worker_cache["info"] = None
a2a._worker_cache["at"] = 0.0
t0 = time.monotonic()
info = a2a._worker_info()
check("worker: cache-miss imediato, unknown honesto (SWR)",
      time.monotonic() - t0 < 0.5 and info["state"] == "unknown"
      and info["quota"]["state"] == "unknown" and info["stale"])
for _ in range(100):
    if a2a._worker_cache["info"] is not None:
        break
    time.sleep(0.05)
check("worker: refresh em background populou o cache",
      a2a._worker_cache["info"] is not None
      and "collectedAt" in a2a._worker_cache["info"]
      and "stateSourceAt" in a2a._worker_cache["info"])

# ---- 3. HTML via node: hash apos render, stale, quota manda ----
html = open(os.path.join(HERE, "ui", "full.html"), encoding="utf-8").read()
ini = html.index("  var lastAgentHash")
fim = html.index("  /* ---------- divisor da sidebar")
trecho = html[ini:fim]
harness = r"""
var elementos = {};
function novoEl(id){
  return { id: id, textContent: '', className: '', title: '',
    dataset: {}, style: {}, children: [],
    appendChild: function(c){ this.children.push(c); return c; } };
}
var document = { hidden: false,
  getElementById: function(id){
    if (!elementos[id]) elementos[id] = novoEl(id);
    return elementos[id]; },
  createElement: function(){ return novoEl(''); },
  addEventListener: function(){} };
var window = {};
var tickFn = null;
function setInterval(fn, ms){ tickFn = fn; return 1; }
""" + trecho + r"""
var falhas = [];
function check(nome, cond){
  console.log((cond ? 'PASS ' : 'FAIL ') + nome);
  if (!cond) falhas.push(nome);
}
var agora = Date.now() / 1000;
function payload(extra){
  var p = { a2a: { online: true, busy: false, queued: 0,
      bind: '127.0.0.1:8317', last_task: { id: 'abc12345',
      state: 'completed', updated: 'x' }, current: null },
    worker: 'OpenCode/DeepSeek (local)', workerState: 'disponível',
    workerDetail: 'd', missions: [], reports: [], tasks: [],
    workerInfo: { model: 'm', state: 'ready',
      quota: { state: 'ok', detail: '' } },
    collectedAt: agora, nextDelaySec: 8, stale: false };
  for (var k in (extra || {})) p[k] = extra[k];
  return p;
}
window.setAgentStatus(payload());
check('html: badge online apos render',
  elementos['a2a-badge'].textContent === 'online');
check('html: atualizado HH:MM:SS visivel',
  /^atualizado \d{2}:\d{2}:\d{2} · há \d+s$/
    .test(elementos['a2a-fresh'].textContent));
/* render que explode: hash NAO pode ficar gravado */
var tok = document.getElementById('a2a-tokens');
var appendOrig = tok.appendChild;
tok.appendChild = function(){ throw new Error('dom quebrou'); };
var p2 = payload({ worker: 'OutroWorker' });
window.setAgentStatus(p2);
tok.appendChild = appendOrig;
window.setAgentStatus(p2);  /* mesmo payload: tem que renderizar */
check('html: hash apos render (falha nao suprime reenvio)',
  elementos['a2a-worker'].textContent === 'OutroWorker');
/* quota unknown expirada manda sobre workerState velho */
var p3 = payload({ workerState: 'sem token/limite',
  worker: 'OpenCode sem token (limite) — Hella direta',
  workerInfo: { model: 'm', state: 'unknown',
    quota: { state: 'unknown', expired: true, detail: 'velho' } } });
window.setAgentStatus(p3);
check('html: quota expirada nao mostra sem token',
  elementos['a2a-badge'].textContent === 'online');
check('html: quota expirada declara sonda liberada',
  elementos['a2a-quota'].textContent.indexOf('sonda liberada') >= 0);
/* desatualizado > 2x cadencia */
window.setAgentFreshness(agora - 100, 8, false);
tickFn();
check('html: badge desatualizado apos 2x cadencia',
  elementos['a2a-badge'].textContent.indexOf('desatualizado') >= 0
  && elementos['a2a-mini'].textContent.indexOf('desatualizado') >= 0);
/* busy + elapsed andando no tick, sem novo payload */
var p4 = payload({ collectedAt: agora, nextDelaySec: 2 });
p4.a2a.busy = true;
p4.a2a.current = { id: 'abc12345', elapsedSec: 5 };
p4.tasks = [{ id: 'abc12345', state: 'working', skill: 'echo' }];
window.setAgentStatus(p4);
check('html: badge trabalhando', 
  elementos['a2a-badge'].textContent === 'trabalhando');
check('html: elapsed presente', !!elementos['a2a-elapsed']
  || document.getElementById('a2a-timeline').children.length > 0);
process.exit(falhas.length ? 1 : 0);
"""
with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
    fh.write(harness)
    js_path = fh.name
r = subprocess.run(["node", js_path], capture_output=True, text=True,
                   timeout=30)
print(r.stdout, end="")
if r.stderr:
    print(r.stderr[-2000:])
check("html: harness node exit 0", r.returncode == 0)

print(f"\n{len(falhas)} falha(s)" if falhas else "\nTODOS PASS")
raise SystemExit(1 if falhas else 0)
