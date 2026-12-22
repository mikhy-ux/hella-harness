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
 "E12": "log(f'token={token}')",
}
for rule, src in FIXTURES.items():
    got = lint.rules("fixture", src)
    assert any(g.startswith(rule) for g in got), (rule, got)
    print(f"PASS {rule} pega: {got[0]}")
assert lint.main(["lint-erros.py"]) == 0, "código atual deveria passar"
print(f"TOTAL PASS {len(FIXTURES)} regras + código atual limpo")
