#!/usr/bin/env python3
"""Lote design HTML 2026-12-28 (consenso DeepSeek): anti-regressao.

Trava: tokens grafite ambar/ciano + raios 4/6/8 (sem pilula em
controle), markdown completo seguro (heading/tabela/blockquote/hr/
checkbox/tachado, XSS escapado, tabela com scroll), exclusao da
lista local com desfazer 8s + token de operacao (fixture, nunca
conversa real), honestidade (busca parcial, tetos 80/30, voz nao
testada sem remover a funcao, agentes so tarefas proprias, sem
projetos "Em breve"), enviar desabilitado vazio / ambar pronto,
engrenagem nas configuracoes, mono em status.

Headless: estatico + node com DOM duble. Nao toca o app em uso.
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HTML = open(os.path.join(HERE, "ui", "full.html"), encoding="utf-8").read()
falhas = []


def check(nome, cond):
    print(("PASS " if cond else "FAIL ") + nome)
    if not cond:
        falhas.append(nome)


# ---- estatico: tokens e raios ----
for tok in ["--bg: #111315", "--surface: #181B1F", "--surface-2: #1F2429",
            "--amber: #E8B04A", "--cyan: #4FB6C2", "--danger: #E05A5A",
            "--r-sm: 4px", "--r-md: 6px", "--r-lg: 8px", "--mono:"]:
    check(f"token {tok}", tok in HTML)
check("sem azul de template", "#7aaeff" not in HTML
      and "122,170,255" not in HTML and "#4fd8ff" not in HTML)
check("sem pilula 99px", not re.search(r"(?<!9)99px", HTML))
raios = set(re.findall(r"border-radius:([^;}]+)", HTML))
check("raios so na escala 4/6/8/full/0",
      raios <= {"var(--r-sm)", "var(--r-md)", "var(--r-lg)",
                "var(--r-full)", "var(--radius-sm)", "var(--radius-md)",
                "var(--radius-panel)", "0"})
check("sem gradiente/glow", "linear-gradient" not in HTML
      and "radial-gradient" not in HTML
      and "box-shadow:0" not in HTML)
check("mono em status/tempos",
      ".row .time,.agents-badge,.agents-fresh" in HTML
      and "font-family:var(--mono)" in HTML)
check("selecionada com barra ambar",
      "box-shadow:inset 2px 0 0 var(--amber)" in HTML)
# ---- estatico: sidebar 2026-12-28 (sem cara de IA) ----
check("sidebar: chips viraram grade sem caixa",
      ".muse-areas{display:grid;grid-template-columns:1fr 1fr" in HTML
      and ".muse-areas button{border:0;" in HTML)
check("sidebar: badge agentes sem pill",
      ".agents-badge{flex:none;margin-left:auto;padding:0;" in HTML
      and "background:none;border:0}" in HTML)
check("sidebar: modelo sem caixa, estado fora da string",
      ".agents-model{margin:3px 0 0 27px;padding:0;" in HTML
      and "wi.model || 'modelo desconhecido';" in HTML
      and "wi.state ? ' · '" not in HTML)
check("sidebar: ultima tarefa pt sem id visivel",
      "Última tarefa · ' + estadoPt" in HTML
      and "lt.state + (lt.id" not in HTML)
check("sidebar: conversa truncada com title completo",
      "'<span class=\"row-title\" title=\"' + esc(s.title)" in HTML)
check("coluna 720 / header 48 / sidebar 248",
      "max-width:720px" in HTML and ".main-header{flex:none;height:48px" in HTML
      and "--sidebar-w,248px" in HTML)

# ---- estatico: honestidade ----
check("sem projetos Em breve", "PROJECTS" not in HTML
      and "Em breve" not in HTML and "data-soon" not in HTML)
check("voz rotulada nao testada, funcao mantida",
      "não testada" in HTML and "liga de verdade" not in HTML
      and "voice-call" in HTML and 'id="mic-btn"' in HTML)
check("busca parcial sidebar", "Busca parcial: só nas conversas carregadas."
      in HTML)
check("busca parcial mensagens", "só nas carregadas" in HTML
      and "Nada nas mensagens carregadas" in HTML)
check("teto 30 conversas", 'id="threads-limit-note"' in HTML
      and "Mostrando 30 conversas carregadas" in HTML
      and "SESSIONS.length >= 30" in HTML)
check("teto 80 mensagens", 'id="msg-limit-note"' in HTML
      and "rendered.length >= 80" in HTML
      and "mensagens recentes carregadas" in HTML)
check("agentes so tarefas proprias",
      "Tarefas externas não aparecem aqui." in HTML
      and "tarefas próprias" in HTML)
check("copy sem bastidor visivel", "conversa real" not in HTML.split(
      "<script>")[0] and "127.0.0.1" not in HTML
      and "opencode.db" not in HTML and "ListTasks" not in HTML)
check("engrenagem configuracoes", 'r="4.6"' in HTML and 'r="1.7"' in HTML)
check("enviar desabilitado vazio no HTML",
      '<button class="send-btn" id="send-btn" disabled' in HTML)
check("enviar pronto ambar / vazio neutro",
      ".send-btn:not(:disabled){background:var(--amber)" in HTML
      and ".send-btn:disabled{opacity:1" in HTML)
check("toast desfazer presente", 'id="undo-toast"' in HTML
      and ">Desfazer</button>" in HTML)
check("markdown css tabela scroll",
      ".md-table-wrap{overflow-x:auto" in HTML)

# ---- node: markdown + XSS ----
ini = HTML.index("  function esc(s){")
fim = HTML.index("  var projectsEl") if "  var projectsEl" in HTML else None
esc_fn = HTML[ini:HTML.index("\n  }", ini) + 4]
md_ini = HTML.index("  /* ---------- markdown seguro ----------")
md_fim = HTML.index("  /* ---------- mensagens ---------- */")
md = HTML[md_ini:md_fim]

# ---- node: exclusao com desfazer (fixture) ----
del_ini = HTML.index("  /* Exclusao segura da lista local:")
del_fim = HTML.index("  function applyCardCollapsed(){")
del_js = HTML[del_ini:del_fim]

# ---- node: expandir agentes + busca (logica, sem clicar na tela) ----
card_ini = HTML.index("  function applyCardCollapsed(){")
card_fim = HTML.index("  document.addEventListener('click'")
card_js = HTML[card_ini:card_fim]
search_ini = HTML.index("  /* busca local: filtra")
search_fim = HTML.index("  /* recolher/mostrar sidebar")
search_js = HTML[search_ini:search_fim]

harness = r"""
var falhas = [];
function check(nome, cond){
  console.log((cond ? 'PASS ' : 'FAIL ') + nome);
  if (!cond) falhas.push(nome);
}
var window = {};
""" + esc_fn + "\n" + md + r"""
var md = window.__hellaRenderMarkdown;
check('md heading h1/h2/h3',
  md('# T\n## S\n### U') ===
  '<h1>T</h1><h2>S</h2><h3>U</h3>');
var tab = md('| A | B |\n|---|---:|\n| 1 | 2 |');
check('md tabela com scroll e alinhamento',
  tab.indexOf('md-table-wrap') >= 0 && tab.indexOf('<th>A</th>') >= 0
  && tab.indexOf('class="al-r">2</td>') >= 0);
check('md blockquote', md('> citacao\n> outra') ===
  '<blockquote><p>citacao</p><p>outra</p></blockquote>');
check('md hr', md('a\n\n---\n\nb') === '<p>a</p><hr><p>b</p>');
var tasks = md('- [x] feito\n- [ ] pendente\n- solto');
check('md checkbox marcado/desmarcado',
  tasks.indexOf('type="checkbox" disabled checked') >= 0
  && tasks.indexOf('type="checkbox" disabled aria-label="pendente"') >= 0
  && tasks.indexOf('<li>solto</li>') >= 0);
check('md tachado', md('~~velho~~ novo') ===
  '<p><del>velho</del> novo</p>');
check('md negrito/italico/link/codigo',
  md('**b** *i* [x](https://e.com) `c`') ===
  '<p><strong>b</strong> <em>i</em> '
  + '<a href="https://e.com" target="_blank" rel="noopener">x</a> '
  + '<code>c</code></p>');
check('md codigo protege **', md('`**nao negrito**`') ===
  '<p><code>**nao negrito**</code></p>');
var xss = md('<script>alert(1)</script>\n<img src=x onerror=alert(1)>');
check('xss script/img viram texto',
  xss.indexOf('<script>') === -1 && xss.indexOf('<img') === -1
  && xss.indexOf('&lt;script&gt;') >= 0);
check('xss link javascript nao vira link',
  md('[x](javascript:alert(1))').indexOf('<a ') === -1);
var img = md('![foto](https://e.com/f.png)');
check('imagem remota vira link rotulado, sem img',
  img.indexOf('<img') === -1 && img.indexOf('imagem: foto') >= 0);
check('md tabela celula xss escapada',
  md('| A |\n|---|\n| <b>x</b> |').indexOf('<b>') === -1);
check('md bloco codigo escapado',
  md('```\n<script>\n```').indexOf('&lt;script&gt;') >= 0);
check('md lista ordenada', md('1. um\n2. dois') ===
  '<ol><li>um</li><li>dois</li></ol>');
""" + r"""
/* ---- exclusao com desfazer: fixture com timers falsos ---- */
var excludedTitles = [], pendingDelete = null, pendingHidden = [];
var pendingUndo = null, deleteSeq = 0;
var SESSIONS = [{title:'Fixture A', selected:false},
                {title:'Fixture B', selected:false},
                {title:'Nova conversa', selected:true}];
var renders = 0, persists = 0, posts = [];
function cleanTitle(t){ return String(t == null ? '' : t).trim(); }
function isProtectedTitle(t){
  return /^(nova conversa|nova sessão|nova sessao)$/i.test(cleanTitle(t)); }
function isExcludedTitle(t){ return excludedTitles.indexOf(cleanTitle(t)) !== -1; }
var renderSessions = function(){ renders++; };
function persistUiState(){ persists++; }
function post(m){ posts.push(m); }
function applyTitle(){}
function clearToEmptyState(){}
var toastEls = {};
function novoToastEl(){
  var classes = { hidden: true };
  return { textContent: '',
    classList: { add: function(c){ classes[c] = true; },
                 remove: function(c){ delete classes[c]; },
                 contains: function(c){ return !!classes[c]; } },
    addEventListener: function(){} };
}
var document = { getElementById: function(id){
  if (!toastEls[id]) toastEls[id] = novoToastEl();
  return toastEls[id]; } };
var timers = [], intervals = [];
var setTimeoutReal = setTimeout;
function setTimeout(fn, ms){ timers.push({fn: fn, ms: ms}); return timers.length; }
function clearTimeout(id){ if (timers[id - 1]) timers[id - 1].fn = null; }
function setInterval(fn, ms){ intervals.push({fn: fn, ms: ms});
  return intervals.length; }
function clearInterval(id){ if (intervals[id - 1]) intervals[id - 1].fn = null; }
""" + del_js + r"""
var flow = window.__hellaDeleteFlow;
flow.start('Fixture A');
var st = flow.state();
check('excluir: oculta na hora, nao grava ainda',
  st.pending === 'Fixture A' && st.hidden.length === 1
  && st.excluded.length === 0 && persists === 0);
check('excluir: toast visivel com 8s',
  !toastEls['undo-toast'].classList.contains('hidden')
  && toastEls['undo-toast-secs'].textContent === '8s'
  && timers[timers.length - 1].ms === 8000);
flow.undo();
st = flow.state();
check('desfazer: volta, nada gravado',
  st.pending === null && st.hidden.length === 0
  && st.excluded.length === 0 && persists === 0
  && toastEls['undo-toast'].classList.contains('hidden'));
/* timer velho apos desfazer nao grava (token) */
timers.forEach(function(t){ if (t.fn) t.fn(); });
check('token: timer pos-desfazer nao exclui',
  flow.state().excluded.length === 0);
flow.start('Fixture A');
timers[timers.length - 1].fn();  /* dispara os 8s */
st = flow.state();
check('8s: grava exclusao e persiste 1x',
  st.pending === null && st.excluded.join() === 'Fixture A'
  && persists === 1);
flow.start('Fixture B');
flow.start('Fixture B');  /* segunda exclusao commita a primeira */
check('exclusao nova commita a pendente anterior',
  flow.state().excluded.indexOf('Fixture B') >= 0);
flow.undo();
flow.start('Nova conversa');
check('titulo protegido nao exclui', flow.state().pending === null);
""" + r"""
/* ---- expandir agentes + busca: logica em DOM duble ---- */
var collapsedCards = { farm: false, a2a: true };
var sessionFilter = '';
var cardEls = {};
function novoCard(){
  var classes = {}, btn = { attrs: {}, title: '',
    setAttribute: function(k, v){ this.attrs[k] = v; } };
  return { dataset: {}, _btn: btn,
    classList: { toggle: function(c, on){ classes[c] = !!on; },
                 contains: function(c){ return !!classes[c]; } },
    querySelector: function(){ return btn; } };
}
document.getElementById = function(id){
  if (!cardEls[id]) cardEls[id] = novoCard();
  return cardEls[id];
};
""" + card_js + r"""
applyCardCollapsed();
check('agentes colapsado: classe + aria-expanded=false',
  cardEls['agents-card'].classList.contains('collapsed')
  && cardEls['agents-card']._btn.attrs['aria-expanded'] === 'false');
collapsedCards.a2a = false;
applyCardCollapsed();
check('agentes expandido: sem collapsed + aria-expanded=true',
  !cardEls['agents-card'].classList.contains('collapsed')
  && cardEls['agents-card']._btn.attrs['aria-expanded'] === 'true');
""" + r"""
var searchEls = {
  'side-search': { classes: { hidden: true },
    classList: { contains: function(c){ return !!this._h; },
                 toggle: function(c, on){ this._h = on; } }, _h: true },
  'side-search-input': { value: 'fixture', focused: false,
    focus: function(){ this.focused = true; },
    addEventListener: function(){} }
};
searchEls['side-search'].classList._h = true;
document.getElementById = function(id){ return searchEls[id]; };
var filtros = [];
renderSessions = function(){ filtros.push(sessionFilter); };
""" + search_js + r"""
toggleSearch();
check('busca: abre e foca', searchEls['side-search-input'].focused
  && searchEls['side-search'].classList._h === false);
applySearchFilter();
check('busca: filtro aplicado nas carregadas',
  sessionFilter === 'fixture' && filtros[filtros.length - 1] === 'fixture');
toggleSearch();
check('busca: fecha e limpa filtro', sessionFilter === ''
  && searchEls['side-search-input'].value === '');

console.log(falhas.length ? falhas.length + ' falha(s) node' : 'node OK');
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
check("harness node exit 0", r.returncode == 0)

print(f"\n{len(falhas)} falha(s)" if falhas else "\nTODOS PASS")
raise SystemExit(1 if falhas else 0)
