#!/usr/bin/env python3
"""Skill somente leitura do A2A nao e so rotulo (rodada 19, 2026-12-25).

Antes: auditoria-codigo/critica-projeto prometiam "sem alterar arquivos"
no card, mas rodavam o mesmo opencode sem contrato nem trava. Agora:
contrato no prompt enviado + gate de diff no _finish (mudou arquivo ou
diff indisponivel = failed(somente-leitura), saida preservada). Limite:
detecta depois, nao impede a escrita.
"""
import os
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a2a_server as a2a

falhas = []


def check(nome, cond):
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas.append(nome)


# --- helpers puros -----------------------------------------------------
for skill in ("auditoria-codigo", "critica-projeto"):
    p = a2a.prompt_para_skill(skill, "audite x.py")
    check(f"{skill}: contrato no prompt", p.startswith("[CONTRATO")
          and p.endswith("audite x.py"))
check("missao-codigo: prompt intacto",
      a2a.prompt_para_skill("missao-codigo", "faca y") == "faca y")
check("sem skill: prompt intacto",
      a2a.prompt_para_skill(None, "faca y") == "faca y")

limpo = {"added": [], "removed": [], "changed": [],
         "counts": {"added": 0, "removed": 0, "changed": 0}}
sujo = {"added": ["novo.py"], "removed": [], "changed": ["x.py"],
        "counts": {"added": 1, "removed": 0, "changed": 1}}
check("leitura + diff limpo = ok",
      a2a.violacao_somente_leitura("auditoria-codigo", limpo) is None)
v = a2a.violacao_somente_leitura("critica-projeto", sujo)
check("leitura + diff sujo = violacao com contagem",
      v is not None and "2 arquivo" in v["motivo"])
check("leitura + diff None = violacao (sem prova, nao fecha)",
      a2a.violacao_somente_leitura("auditoria-codigo", None) is not None)
check("missao-codigo + diff sujo = ok (pode escrever)",
      a2a.violacao_somente_leitura("missao-codigo", sujo) is None)
# Rodada 76: diff cego declarado (truncado/cobertura incompleta) com
# counts 0 nao prova "nada mudou" -- escrita alem do teto furava.
cego = dict(limpo, truncado=True, coberturaIncompleta=True)
v = a2a.violacao_somente_leitura("auditoria-codigo", cego)
check("leitura + diff cego counts 0 = violacao (sem prova total)",
      v is not None and "cobertura incompleta" in v["motivo"])
check("missao-codigo + diff cego = ok (pode escrever)",
      a2a.violacao_somente_leitura("missao-codigo", cego) is None)
check("card declara a trava (detecta, nao impede)",
      "gate de diff" in str(a2a.AGENT_CARD["skills"])
      and "não impede" in str(a2a.AGENT_CARD["skills"]))

# --- _finish de verdade, persistencia em tmp ---------------------------
tmp = tempfile.mkdtemp(prefix="a2a-leitura-")
a2a.STATE_DIR = tmp
a2a.TASKS_PATH = os.path.join(tmp, "tasks.jsonl")
a2a.AUDIT_PATH = os.path.join(tmp, "audit.jsonl")
mgr = object.__new__(a2a.TaskManager)
mgr.lock = threading.Lock()


def tarefa(skill, diff):
    return {"id": "t-" + skill, "skill": skill, "cancel": False,
            "prompt": "audite", "prompt_chars": 6, "echo": False,
            "started_mono": None, "_snap": None, "diff": diff,
            "state": "working", "error": "", "error_kind": None,
            "artifacts": [], "history": [], "context_id": "c",
            "created": a2a._iso_now(), "updated": a2a._iso_now(),
            "message_id": "m-" + skill, "permission": None,
            "compact": None, "snapshot": None, "duration_sec": None,
            "started": None, "seq": 1}


# _finish recalcula diff se houver _snap; sem _snap usa task["diff"].
t = tarefa("auditoria-codigo", sujo)
mgr._finish(t, "completed", output="achei 3 riscos")
check("auditoria que escreveu fecha failed(somente-leitura)",
      t["state"] == "failed" and t["error_kind"] == "somente-leitura")
check("saida preservada como artefato parcial",
      bool(t["artifacts"])
      and "achei 3 riscos" in str(t["artifacts"]))

t = tarefa("auditoria-codigo", limpo)
mgr._finish(t, "completed", output="achei 3 riscos, prova: li x.py:10")
check("auditoria limpa nao cai no gate de leitura",
      t["error_kind"] != "somente-leitura")

t = tarefa("missao-codigo", sujo)
mgr._finish(t, "completed",
            output="feito. prova: teste-x.py exit 0, 5 PASS")
check("missao-codigo com diff nao cai no gate de leitura",
      t["error_kind"] != "somente-leitura")

print(f"\n{len(falhas)} falha(s)")
sys.exit(1 if falhas else 0)
