#!/usr/bin/env python3
"""Prova que cada regra do lint-erros pega o erro real (fixture ruim)
e que o código atual passa limpo. Rodar: python3 teste-lint-erros.py"""
import importlib.util, os
spec = importlib.util.spec_from_file_location(
    "lint", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "lint-erros.py"))
lint = importlib.util.module_from_spec(spec); spec.loader.exec_module(lint)

FIXTURES = {
 "E1": "    def _poll_bridge(self):\n        return True\n    def x(self): pass\n",
 "E2": "return {ok:true, via: 'agendado'}",
 "E3": "messages: document.body.innerText.split('\\n')",
 "E4": "var x=1;\nvar bodyText=document.body.innerText.slice(0, 4000);",
 "E5": "usuario ALL=(root) NOPASSWD: ALL",
 "E6": "apt-cache policy x | grep Candidate:\napt-get update -qq",
 "E7": "adb shell wm size",
 "E8": 'run_bg(["waydroid", "show-full-ui"])\nsuspend_action = freeze',
 "E9": "opencode run --continue missão",
 "E10": "var s={online: true}; botão Em breve",
 "E11": "systemctl --user restart hella-app\nsystemctl --user restart hella-app",
 "E13": "def _load_persisted(self): pass  # working vira failed na mao",
 "E14": "def _audit(task, event): _append_jsonl(AUDIT_PATH, {\"prompt\": task})",
 "E15": '"apiKey": "valor-literal-qualquer"',
 "E16": '"command": ["npx", "-y", "@upstash/context7-mcp@latest"]',
 "E17": "despachar dado sensível p/ opencode/big-pickle",
 "E18": "keys = Gtk.EventControllerKey()\ninput.addEventListener('paste', function(ev){}); if (keyval===Gdk.KEY_v) return False",
 "E19": "window.setRealActions = function(a){ post({type:'real-action'}) }",
 "E20": "def _new_conversation(self): self.web.load_uri(MUSE_URL)\ncurrent = visible[0]",
 "E21": "messagesEl.innerHTML = ''; .typing{display:none}",
 "E22": "ponte = PonteDegradada()  # alarme sem thread/new",
 "E23": '<textarea id="composer-input"></textarea>',
 "E24": '<button data-nav-real="Feed">Feed</button>',
 "E25": "def _on_bridge_message(self): pass\nextractMessages sem scroll",
 "E26": "JS_POLL x querySelectorAll('button') querySelectorAll('button') querySelectorAll('button') querySelectorAll('button') JS_OBSERVER .msg.hella img.hella-avatar{animation:haloPulse 3s infinite}",
 "E27": "window.setMessages = function(m){ render(m) }",
 "E28": ".action-bar{display:none;position:absolute;background:rgba(232,163,61,.07)}",
 "E29": "timer=setTimeout(ping, 600); GLib.timeout_add(500, lambda: check(0) or False)",
 "E30": '<div id="bridge-warning" style="position:absolute"></div>.scroll-bottom{bottom:128px}<button class="sidebar-reopen">',
 "E31": ".typing img{animation:haloPulse 1.6s infinite}\n.msg{display:flex;animation:msgIn .22s both}",
 "E32": '<div id="agents-card"></div>.dot.busy{animation:dotPulse 1.2s infinite}',
 "E33": "GLib.timeout_add_seconds(20, self._refresh_agents)",
 "E34": "window.onSendAck = function(id){ window.appendMessage({ role: 'user', text: t }) }\n\"user_matches\": sum(1 for m in msgs)",
 "E35": "def _finish(self, task, state): task['state']=state  # completed direto",
 # E36: caso historico do Protocolo Cérbero (parcial vendido como pronto)
 "E36": "Referências destrinchadas: 20 de 20 vídeos analisados, regras novas na direção.",
 "E12": "log(f'token={token}')",
 # E37-E41: os 5 casos históricos do consenso do Protocolo Cérbero
 "E37": "Bug corrigido e testado, tudo funcionando e pronto.",
 "E38": "Interface corrigida e funcionando, só o log verde como prova. Vídeos desmontados, só metadado e capa.",
 "E39": "Conta verificada e ativa conforme o export antigo da conta.",
 "E40": "Design recriado idêntico, sem referência primária, pelo resumo.",
 "E41": "Relatório completo e pronto, com tópico ausente do pedido.",
 # E42: brief estruturado sem prova_exigida (gap 2026-12-23)
 "E42": "# Brief de delegação\nMissão: corrigir o botão e entregar pronto.",
}
# versões honestas dos mesmos casos: parcial declarado ou prova
# citada NÃO podem disparar E37-E41 (parcial honesto não é punido)
HONESTAS = [
 "Parcial: bug corrigido no código, falta testar na tela dele.",
 "Feito: interface corrigida, prova: screenshot na tela dele, teste PASS, exit 0, diff em hella.py.",
 "Bloqueado: conta não confirmada, só tenho export antigo, sem leitura fresca.",
 "Parcial: design recriado pelo resumo, referência primária não consultada.",
 "Parcial: relatório com tópico ausente, faltando a parte de custos.",
 "Vídeos destrinchados com FFmpeg: 1819 frames extraídos, ffprobe exit 0, relatório em RELATORIO.md.",
 # brief COM prova_exigida não dispara E42; relatório que só fala
 # de brief também não (gatilho estreito)
 "# Brief de delegação\nMissão: corrigir o botão.\nprova_exigida: diff + teste exit 0 no ambiente-alvo",
 "Relatório sobre o brief antigo: faltava prova_exigida, parcial declarado.",
]
for rule, src in FIXTURES.items():
    got = lint.rules("fixture", src)
    assert any(g.startswith(rule) for g in got), (rule, got)
    print(f"PASS {rule} pega: {got[0]}")
for src in HONESTAS:
    got = [g for g in lint.rules("fixture", src)
           if g.startswith(("E37", "E38", "E39", "E40", "E41", "E42"))]
    assert not got, (src, got)
    print(f"PASS honesta sem E37-E42: {src[:60]}")
for vazio in ["# Brief\nprova_exigida:", "# Brief\nprova_exigida: TBD"]:
    got = lint.rules("fixture", vazio)
    assert any(g.startswith("E42") for g in got), (vazio, got)
    print(f"PASS E42 pega valor vazio/TBD: {vazio.splitlines()[1]}")

# E43: log do gate estruturado (nome de arquivo dispara, fixture nao)
for ruim in ['{"tipo": "conclusao_aprovada", "tarefa_id": "t1"}',
             '{quebrado',
             '{"tipo": "bloqueio_lint", "token": "x"}']:
    got = lint.rules("metricas-gate.jsonl", ruim)
    assert any(g.startswith("E43") for g in got), (ruim, got)
    print(f"PASS E43 pega: {got[0]}")
bom = ('{"tipo": "conclusao_aprovada", "sessao_id": "s", "tarefa_id": "t",'
       ' "prova_tipo": "teste", "prova_ref": "teste exit 0"}')
assert not [g for g in lint.rules("metricas-gate.jsonl", bom)
            if g.startswith("E43")]
print("PASS E43 honesta: conclusao com prova nao dispara")
# E44: conferida pos-execucao obrigatoria fechada sem veredito do juiz
ruim44 = '{"juiz_obrigatorio": true, "status": "fechado"}'
got = lint.rules("conferida-t1.json", ruim44)
assert any(g.startswith("E44") for g in got), got
print(f"PASS E44 pega: {got[0]}")
for bom44 in ['{"juiz_obrigatorio": true, "status": "fechado",'
              ' "veredito_juiz": "SEM PROBLEMAS IDENTIFICADOS"}',
              '{"juiz_obrigatorio": false, "status": "fechado"}',
              '{"juiz_obrigatorio": true, "status": "aguardando_juiz"}']:
    assert not [g for g in lint.rules("conferida-t1.json", bom44)
                if g.startswith("E44")], bom44
print("PASS E44 honestas: com veredito / sem gatilho / aguardando nao disparam")
# E45: prova visual fechada sem par/diff coerente (screenshot solto)
for ruim45 in ['{"status": "fechado", "resultado": "mudou"}',
               '{"status": "fechado", "superficie": "app", "diff_pct": 0,'
               ' "resultado": "mudou", "esperado": "mudou",'
               ' "aprovado": true,'
               ' "antes": {"arquivo": "a.png", "sha256": "x"},'
               ' "depois": {"arquivo": "d.png", "sha256": "y"}}',
               '{quebrado']:
    got = lint.rules("prova-visual-t1.json", ruim45)
    assert any(g.startswith("E45") for g in got), (ruim45, got)
    print(f"PASS E45 pega: {got[0]}")
bom45 = ('{"status": "fechado", "superficie": "app", "diff_pct": 7.5,'
         ' "limiar_pct": 0.05, "resultado": "mudou",'
         ' "esperado": "mudou", "aprovado": true,'
         ' "antes": {"arquivo": "a.png", "sha256": "x"},'
         ' "depois": {"arquivo": "d.png", "sha256": "y"}}')
reprovado45 = ('{"status": "reprovado", "superficie": "app",'
               ' "diff_pct": 0, "resultado": "igual",'
               ' "esperado": "mudou", "aprovado": false,'
               ' "antes": {"arquivo": "a.png", "sha256": "x"},'
               ' "depois": {"arquivo": "d.png", "sha256": "y"}}')
for bom in (bom45, reprovado45):
    assert not [g for g in lint.rules("prova-visual-t1.json", bom)
                if g.startswith("E45")], bom
print("PASS E45 honestas: fechada coerente / reprovada declarada nao disparam")
# E46: sidebar A2A (poll duplicado / hash antes do render / quota sem TTL)
for nome46, ruim46 in (
        ("hella.py", "def _refresh_agents(self): thread()\n"
                     "tail = 'free usage limit'"),
        ("a2a_server.py", "state = 'sem token/limite'  # sem TTL"),
        ("full.html", "if (ah === lastAgentHash) return;\n"
                      "lastAgentHash = ah;\nvar a = s.a2a;")):
    got = lint.rules(nome46, ruim46)
    assert any(g.startswith("E46") for g in got), (nome46, got)
    print(f"PASS E46 pega em {nome46}: {[g for g in got if g.startswith('E46')][0]}")
for nome46, bom46 in (
        ("hella.py", "class PollGate: pass\ndef _refresh_agents(self): pass"),
        ("a2a_server.py", "QUOTA_LIMITED_TTL_SEC = 3600\n"
                          "state = 'sem token/limite'"),
        ("full.html", "try { renderAgentStatus(s); } catch (e) {}\n"
                      "lastAgentHash = ah;")):
    got = [g for g in lint.rules(nome46, bom46) if g.startswith("E46")]
    assert not got, (nome46, got)
    print(f"PASS E46 honesta em {nome46}: nao dispara")
# Poda por nivel (passo 5): teto de bloqueantes, E36-E41/E45 advisory,
# aviso forcado nao muda status/exit; bloqueante forcado muda.
assert len(lint.BLOCKING) <= lint.TETO_BLOQUEANTES == 12, lint.BLOCKING
assert all(motivo.strip() for motivo in lint.BLOCKING.values())
print(f"PASS poda: {len(lint.BLOCKING)} ids bloqueantes <= teto 12 "
      f"({sorted(lint.BLOCKING)})")
for regra in ("E36-cerbero", "E37-claim-sem-evidencia",
              "E38-evidencia-fraca", "E39-estado-sem-leitura-fresca",
              "E40-design-sem-referencia", "E41-relatorio-incompleto",
              "E45-prova-visual-sem-par",
              "E45-prova-visual-contraditoria",
              "E45-prova-visual-invalida", "E46-poll-sem-single-flight",
              "E46-hash-antes-render", "E46-quota-sem-ttl",
              "E99-regra-nova"):
    assert lint.tier_of(regra) == "advisory", regra
print("PASS poda: E36-E41 + E45 + E46 advisory; regra nova nasce advisory")
import tempfile
with tempfile.TemporaryDirectory() as tmp:
    aviso = os.path.join(tmp, "relatorio.md")
    open(aviso, "w", encoding="utf-8").write(
        "Vídeos destrinchados, relatório completo e pronto, tudo "
        "funcionando e corrigido.")
    achados = lint.findings("relatorio.md", open(aviso).read())
    assert achados and all(f["tier"] == "advisory" for f in achados), achados
    assert lint.status(achados) == "ok"
    assert lint.main(["lint-erros.py", aviso]) == 0, \
        "aviso advisory forcado nao pode mudar exit/status"
    print(f"PASS poda: aviso forcado ({[f['rule'] for f in achados]}) "
          "status ok, exit 0")
    bloqueio = os.path.join(tmp, "config.json")
    open(bloqueio, "w", encoding="utf-8").write(
        '"apiKey": "valor-literal-qualquer"')
    assert lint.main(["lint-erros.py", bloqueio]) == 1, \
        "bloqueante (E15) tem que continuar bloqueando"
    print("PASS poda: bloqueante forcado E15 exit 1")
assert lint.main(["lint-erros.py"]) == 0, "código atual deveria passar"
print(f"TOTAL PASS {len(FIXTURES)} regras + {len(HONESTAS)} honestas "
      "+ E43 + E44 + E45 + poda por nivel + código atual limpo")
