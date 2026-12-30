#!/usr/bin/env python3
"""Hella — app desktop próprio (GTK4 + WebKit), v6 protótipo.

MODO_FALSO=True: interface 100% customizada (ui/full.html, estilo
DeepSeek Harness) em tela cheia; a conversa real do muse.ai roda
numa webview escondida e a ponte abaixo digita/lê via JS injetado.
MODO_FALSO=False: layout v5 (sidebar HTML 280px + muse.ai visível).

A ponte é frágil por natureza: seletores genéricos e defensivos,
toda injeção em try/catch, log em ~/.local/share/hella-app/fake.log.
Se a webview estiver na tela de login, ela aparece (modo login) e
só volta a esconder quando o composer do Muse for detectado.
"""
import base64
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request

import gi

# Otimização de RAM (27/12/2026): renderiza os WebProcess por software (sem
# composição acelerada). Medido: ~100 MB a menos na webview do Muse; o chat
# de texto continua funcionando normal. Reverter = apagar esta linha.
os.environ.setdefault("WEBKIT_DISABLE_COMPOSITING_MODE", "1")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bridge_health import PonteDegradada  # noqa: E402
from leitura_limitada import (executar_limitado, ler_arquivo_limitado,
                              ler_json_limitado,
                              ler_stream_limitado)  # noqa: E402
from dedup_eco import PENDING_TTL, baseline as eco_baseline  # noqa: E402
from dedup_eco import norm_text, reconcile as eco_reconcile  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("WebKit", "6.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, WebKit

MODO_FALSO = True

APP_ID = "ai.muse.Hella"
MUSE_URL = "https://muse.ai"
DATA_DIR = os.path.expanduser("~/.local/share/hella-app")
UI_DIR = os.path.join(DATA_DIR, "ui")
UI_PATH = os.path.join(UI_DIR, "index.html")       # v5: só sidebar
FULL_UI_PATH = os.path.join(UI_DIR, "full.html")   # v6: interface falsa
LOG_PATH = os.path.join(DATA_DIR, "fake.log")
UI_STATE_PATH = os.path.join(DATA_DIR, "ui-state.json")  # estado local da UI
COMMAND_PATH = os.path.join(DATA_DIR, "comando.json")  # CLI local -> app aberto
POLL_SECONDS = 2
AWAIT_TIMEOUT = 60      # segundos aguardando a resposta começar após envio
TYPING_MAX = 180        # teto absoluto do indicador "digitando"
# PENDING_TTL vem de dedup_eco (90s; extração real já atrasou 34s)
A2A_HEALTH_URL = "http://127.0.0.1:8317/health"
DEFAULT_PREFS = {"sidebarWidth": 280, "showFarm": True, "showA2a": True,
                 "density": "normal", "fontSize": 14.5, "accent": "blue"}
IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
IMAGE_MAX_B64 = 7_500_000  # ~5,6 MB de imagem
IMAGE_MAX_BYTES = 5 * 1024 * 1024  # teto ANTES de ler o arquivo (rodada 40)
# tetos dos JSON locais (rodada 41): ui-state sanitizado cabe folgado em
# 1 MiB; comando carrega imagem base64 de ate ~7,5 MB + texto -> 16 MiB
UI_STATE_MAX_BYTES = 1 * 1024 * 1024
COMMAND_MAX_BYTES = 16 * 1024 * 1024
# tetos das respostas HTTP do A2A local (rodada 42): health e pequeno;
# ListTasks limit=5 sem artefato cabe folgado em 2 MiB
A2A_HEALTH_MAX_BYTES = 256 * 1024
A2A_LIST_MAX_BYTES = 2 * 1024 * 1024
A2A_TOKEN_MAX_BYTES = 4096  # rodada 44: token gerado tem 43 chars
A2A_TOKEN_PATH = os.path.expanduser("~/.config/hella-app/a2a-token")


class PollGate:
    """Single-flight + pending coalescido + seq monotonico (2026-12-28).

    Antes: cada _refresh_* abria thread sem trava; _on_ui_loaded/
    janela-ativa/timer criavam cadeias duplicadas, resultado velho
    podia sobrescrever o novo e excecao no apply matava o reagenda.
    begin() devolve seq ou None (ja voando: marca pending, 1 so);
    finish(seq) devolve 'again' (pending: coleta ja), 'schedule'
    (reagenda normal) ou 'stale' (seq velho: descarta, nao mexe no
    voo atual). Quem chama SEMPRE reagenda no finally."""

    def __init__(self):
        self.seq = 0
        self.applied = 0
        self.inflight = False
        self.pending = False

    def begin(self):
        if self.inflight:
            self.pending = True
            return None
        self.inflight = True
        self.seq += 1
        return self.seq

    def finish(self, seq):
        if seq is not None and seq <= self.applied:
            return "stale"
        if seq is not None:
            self.applied = seq
        if seq is None or seq == self.seq:
            self.inflight = False
        if self.pending:
            self.pending = False
            return "again"
        return "schedule"



def _core_agents(payload):
    """Payload sem o que anda sozinho (collectedAt, elapsedSec,
    idade/checkedAt da quota): hash de render nao muda so porque o
    relogio andou; o tick de 1s na UI atualiza o texto."""
    core = {k: v for k, v in (payload or {}).items()
            if k not in ("collectedAt", "nextDelaySec")}
    a2a = dict(core.get("a2a") or {})
    cur = a2a.get("current")
    if isinstance(cur, dict):
        a2a["current"] = {k: v for k, v in cur.items()
                          if k != "elapsedSec"}
    core["a2a"] = a2a
    wi = core.get("workerInfo")
    if isinstance(wi, dict):
        wi = dict(wi)
        wi.pop("collectedAt", None)
        q = wi.get("quota")
        if isinstance(q, dict):
            wi["quota"] = {k: v for k, v in q.items()
                           if k not in ("sourceAgeSec", "checkedAt")}
        core["workerInfo"] = wi
    return core

CSS = """
window { background-color: #1b1b1c; }
headerbar {
  background-image: none; background-color: #1a1a19; color: #d8d5cf;
  border-bottom: 1px solid #2e2e2d; min-height: 42px; box-shadow: none;
}
headerbar button {
  background-image: none; background-color: transparent; border: none;
  box-shadow: none; border-radius: 7px; color: #b8b5ae; min-height: 0;
}
headerbar button:hover { background-color: #2c2c2b; color: white; }
.session-title { color: #d8d5cf; font-size: 13px; font-weight: 500; }
.loadbar trough { background-color: transparent; min-height: 2px; }
.loadbar progress { background-color: #e8a33d; min-height: 2px; }
progressbar.loadbar > trough > progress { background-color: #e8a33d; }
headerbar button.debug-btn { padding: 2px 10px; font-size: 12px; }
"""


_LOG_MAX = 1_000_000  # rotação Q6: fake.log -> fake.log.1 (1 backup)
_log_calls = 0


def log(msg):
    global _log_calls
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        _log_calls += 1
        if _log_calls % 100 == 1 and os.path.exists(LOG_PATH) \
                and os.path.getsize(LOG_PATH) > _LOG_MAX:
            os.replace(LOG_PATH, LOG_PATH + ".1")
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except Exception:  # noqa: BLE001
        pass


def re_search_error(text):
    return bool(re.search(
        r"bloqueado|negado|falha|ultimo erro|último erro|permitir acesso", text or "", re.I))


def run_bg(cmd):
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", "/run/user/1000")
    env.setdefault("WAYLAND_DISPLAY", "wayland-0")
    subprocess.Popen(
        cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


# ---------------------------------------------------------------------------
# JS injetado na webview escondida do muse.ai.
# Tudo defensivo: seletores em cascata, try/catch, retorno JSON simples.
# ---------------------------------------------------------------------------

# Detecta composer (logado) vs tela de login; extrai mensagens do DOM.
JS_POLL = r"""
(function(){
  var __t0 = performance.now();
  try {
    function visible(el){
      if (!el) return false;
      var r = el.getBoundingClientRect();
      if (r.width <= 40 || r.height <= 10) return false;
      var st = getComputedStyle(el);
      return st.display !== 'none' && st.visibility !== 'hidden';
    }
    function findComposer(){
      var cands = document.querySelectorAll(
        'textarea, [contenteditable="true"], [contenteditable=""]');
      var best = null;
      for (var i = 0; i < cands.length; i++){
        if (!visible(cands[i])) continue;
        var ph = (cands[i].getAttribute('placeholder') || '')
          + ' ' + (cands[i].getAttribute('aria-label') || '');
        if (/mensagem|message|pergunt|ask|chat/i.test(ph)) return cands[i];
        if (!best) best = cands[i];
      }
      return best;
    }
    var composer = findComposer();
    var url = location.href;
    function loginishInput(el){
      if (!el) return false;
      var s = (el.getAttribute('type') || '') + ' '
        + (el.getAttribute('autocomplete') || '') + ' '
        + (el.getAttribute('inputmode') || '') + ' '
        + (el.getAttribute('name') || '') + ' '
        + (el.getAttribute('placeholder') || '') + ' '
        + (el.getAttribute('aria-label') || '');
      return /password|senha|e-?mail|phone|mobile|tel|username|usu[aá]rio|number|webauthn/i.test(s);
    }
    /* Performance (2026-12-21): detecção de login só sem composer.
       Antes rodava body.innerText + varredura de clicáveis em TODO
       poll, mesmo logado — layout forçado à toa na webview pesada. */
    var loginHint = false;
    if (!composer) loginHint = /login|sign-?in|signin|auth|entrar|oidc|logged-?out|aymh/i.test(url)
      || !!document.querySelector('input[type="password"], input[type="email"], input[type="tel"]');
    var allInputs = document.querySelectorAll('input');
    if (!composer && !loginHint){
      for (var k = 0; k < allInputs.length; k++){
        if (loginishInput(allInputs[k])) { loginHint = true; break; }
      }
    }
    if (!composer && !loginHint){
      var bodyText = (document.body ? document.body.innerText : '')
        .slice(0, 4000);
      loginHint = /entrar no muse|entre ou crie uma conta|usar outra conta|trocar de conta|iniciar sess[aã]o|fa[cç]a login|sign[ -]?in|log[ -]?in|criar (uma )?conta|create (an )?account/i
        .test(bodyText);
    }
    if (!composer && !loginHint){
      var clickables = document.querySelectorAll('button, [role="button"], a');
      for (var c = 0; c < clickables.length; c++){
        var label = (clickables[c].innerText || '').trim();
        if (/^(entrar|entrar no muse|log in|sign in|iniciar sess[aã]o)$/i.test(label)){
          loginHint = true; break;
        }
      }
    }
    if (!composer){
      return JSON.stringify({state: loginHint ? 'login' : 'loading',
                             url: url, title: document.title,
                             ready: document.readyState,
                             body: (document.body ? document.body.innerText : '')
                               .slice(0, 320),
                             messages: []});
    }

    /* --- extração real: itens de mensagem da conversa (fora do painel
       de atividades/status e da sidebar). Cada item tem data-message-item
       + data-message-role (user|assistant). Mantém ordem e texto limpo. --- */
    function clean(t){
      return (t || '').replace(/\u00a0/g, ' ')
        .replace(/[ \t]+\n/g, '\n').replace(/\n[ \t]+/g, '\n')
        .replace(/\n{3,}/g, '\n\n').trim();
    }
    function stripWidgets(t){
      return t.replace(/\[\[hatch_widget:[^\]]*\]\]/g, '').trim();
    }
    function extractMessages(){
      var out = [], roleCount = 0, bodyCount = 0;
      var logEl = document.querySelector(
        '[role="log"][aria-label*="Mensagens" i]');
      if (!logEl){
        var logs = document.querySelectorAll('[role="log"]');
        for (var li = 0; li < logs.length; li++){
          if (logs[li].querySelector('[data-message-item="true"]')){
            logEl = logs[li]; break;
          }
        }
      }
      if (!logEl) return {msgs: out, raw: 0, roles: 0, bodies: 0};
      /* lista virtualizada: sem rolar pro fim, mensagens novas nao
         renderizam na webview escondida e a extracao congela nas
         antigas (2026-12-21 22:25, hella travada em 22). Rola o
         ancestral rolavel; proximo poll pega o rabo renderizado. */
      var sc = logEl;
      while (sc && sc !== document.body){
        if (sc.scrollHeight > sc.clientHeight + 40){
          sc.scrollTop = sc.scrollHeight; break;
        }
        sc = sc.parentElement;
      }
      var items = logEl.querySelectorAll('[data-message-item="true"]');
      var docItems = document.querySelectorAll(
        '[data-message-item="true"]');
      if (docItems.length > items.length) items = docItems;
      var seen = {};
      for (var n = 0; n < items.length; n++){
        var item = items[n];
        var rr = String(item.getAttribute('data-message-role') || '')
          .toLowerCase();
        var role = (rr === 'user' || rr === 'human') ? 'user'
          : (rr === 'assistant' || rr === 'agent' || rr === 'model')
            ? 'hella' : null;
        if (!role) continue;
        roleCount++;
        var text = '';
        if (role === 'user'){
          var bubble = item.querySelector('.hatch-chat-groupable-bubble');
          if (bubble){ bodyCount++; text = bubble.innerText || bubble.textContent || ''; }
          /* o rótulo "Você:" é um span sr-only dentro do balão */
          text = text.replace(/^\s*Voc[eê]\s*:\s*\n?/i, '');
        } else {
          var body = item.querySelector(
            '[data-hatch-assistant-message-body="true"]');
          if (body){ bodyCount++; text = body.innerText || body.textContent || ''; }
        }
        /* mensagens antigas virtualizadas ficam só com o surrogate
           de acessibilidade (texto completo, com prefixo de autor) */
        if (!text.trim()){
          var sur = item.querySelector(
            '[data-message-accessibility-surrogate]');
          if (sur){
            bodyCount++;
            text = String(sur.textContent || '').replace(
              /^\s*Mensagem do (usu[aá]rio|user|assistant|assistente)\s*:\s*/i,
              '');
          }
        }
        text = stripWidgets(clean(text));
        /* artefatos/links/imagens da mensagem atravessam pra UI falsa:
           http/data renderiza; blob/sandbox vira chip honesto que abre
           a conversa real (o conteudo nao existe fora dela). */
        var links = [], images = [], realOnly = 0;
        var anchors = item.querySelectorAll('a[href]');
        for (var ai = 0; ai < anchors.length && links.length < 6; ai++){
          var href = anchors[ai].href || '';
          var lab = clean(anchors[ai].textContent || ''); /* sem innerText: label nao precisa layout */
          if (!href || /^javascript:/i.test(href)) continue;
          if (/^https?:\/\//i.test(href)) links.push({label: lab || href, href: href});
          else realOnly++;
        }
        var imgs = item.querySelectorAll('img[src]');
        for (var ii = 0; ii < imgs.length && images.length < 4; ii++){
          var src = imgs[ii].src || '';
          if (/^(https?:|data:image\/)/i.test(src)
              && !/hella|avatar/i.test(imgs[ii].alt || ''))
            images.push({src: src, alt: imgs[ii].alt || 'imagem'});
          else if (/^blob:/i.test(src)) realOnly++;
        }
        if (!text && !links.length && !images.length && !realOnly) continue;
        var id = item.getAttribute('data-message-id') || '';
        var key = id || (role + '|' + text.slice(0, 160) + '|' + n);
        if (seen[key]) continue;
        seen[key] = 1;
        out.push({role: role, text: text, links: links,
                  images: images, realOnly: realOnly});
      }
      return {msgs: out, raw: docItems.length, roles: roleCount,
              bodies: bodyCount};
    }

    var extracted = extractMessages();
    var msgs = extracted.msgs;

    /* --- título da conversa + lista real de conversas paralelas --- */
    var threads = [];
    var currentTitle = '';
    var rows = document.querySelectorAll(
      '[data-testid="hatch-thread-row"]');
    for (var r = 0; r < rows.length; r++){
      var row = rows[r];
      var rowText = row.innerText || '';
      if (/somente visualiza[cç][aã]o/i.test(rowText)) continue;
      var lines = rowText.split('\n').map(function(s){ return s.trim(); })
        .filter(function(s){ return !!s; });
      var t = lines.length ? lines[0] : '';
      if (!t) continue;
      var curr = row.getAttribute('aria-current') === 'page';
      if (curr) currentTitle = t;
      var dup = false;
      for (var q = 0; q < threads.length; q++){
        if (threads[q].title === t){
          if (curr) threads[q].current = true;
          dup = true; break;
        }
      }
      if (!dup) threads.push({title: t, current: curr});
    }
    if (!currentTitle){
      var dt = clean(document.title || '');
      if (dt && !/^muse\b/i.test(dt)){
        currentTitle = dt.replace(/\s*[—–-]\s*Hella\s*$/i, '').trim();
      }
    }

    /* --- UMA varredura de botoes (perf 2026-12-22): antes 3 scans
       completos (typing/probes/aprovacoes), cada um visible()=
       getBoundingClientRect+getComputedStyle e innerText em TODOS
       os botoes = reflow forcado ~2x/s no streaming, sob swap.
       Agora: rotulo por atributo/textContent (sem layout) e
       visible() SO no candidato que casa o regex. Saida identica:
       typing, probes send/voice, actions aprovacao/opcao. --- */
    var typing = false;
    var logRegion = document.querySelector('[role="log"]');
    if (logRegion && logRegion.querySelector('[aria-busy="true"]'))
      typing = true;
    function btnLabel(b){
      return clean((b.innerText || b.textContent || '')
        || (b.getAttribute('aria-label') || ''));
    }
    function btnPrefilter(b){
      return clean((b.textContent || '') + ' '
        + (b.getAttribute('aria-label') || ''));
    }
    var actions = [], actSeen = {};
    function addAction(label, kind){
      label = clean(label).slice(0, 90);
      if (!label || label.length < 2) return;
      var key = kind + '|' + label;
      if (actSeen[key] || actions.length >= 12) return;
      actSeen[key] = 1;
      actions.push({label: label, kind: kind});
    }
    var approveRe = /^(aprovar|permitir|allow|approve|aceitar|confirmar|negar|recusar|deny|reject|n[aã]o permitir)\b/i;
    var skipRe = /^(copiar|copy|editar|edit|regenerar|regenerate|curtir|like|descurtir|dislike|compartilhar|share|mais op|more|enviar|send|ligar|call|parar|stop|anexar|attach|microfone|mic|reagir|responder|convidar|abrir imagem)\b/i;
    var stopRe = /^(parar|stop)$|^(parar|stop)\s+(de\s+)?(gerar|gera[cç][aã]o|resposta|mensagem|streaming|generating|response)|(stop[-_ ]?(generating|streaming|response)|parar[-_ ]?(gera[cç][aã]o|resposta|gerar))/i;
    var sendButton = 0, voiceButton = 0;
    var allBtns = document.querySelectorAll('button, [role="button"]');
    for (var b = 0; b < allBtns.length; b++){
      var btn = allBtns[b];
      var lab = ((btn.getAttribute('aria-label') || '') + ' '
        + (btn.getAttribute('title') || '') + ' '
        + (btn.getAttribute('data-testid') || ''))
        .replace(/\s+/g, ' ').trim();
      if (/enviar|send|submit/i.test(lab)) sendButton++;
      if (/\b(ligar|call)\b/i.test(lab)) voiceButton++;
      if (!typing && lab && stopRe.test(lab)
          && !btn.closest(
            '[data-testid="hatch-status-panel-sliding-surface"]')
          && visible(btn))
        typing = true;
      if (btn.disabled) continue;
      if (!approveRe.test(btnPrefilter(btn))) continue;
      var alab = btnLabel(btn);
      if (!alab || !approveRe.test(alab)) continue;
      if (btn.closest('[data-testid="hatch-status-panel-sliding-surface"]')
          || btn.closest('[data-testid="hatch-thread-row"]')) continue;
      if (!visible(btn)) continue;
      var ctx = btn.closest('[role="dialog"], [role="alertdialog"], section, form');
      var ctxText = ctx ? (ctx.innerText || ctx.textContent || '') : '';
      if (/aprova|permiss|permission|approval|autoriz/i.test(ctxText)
          || /^(aprovar|permitir|allow|approve|negar|deny)\b/i.test(alab))
        addAction(alab, 'approval');
    }
    /* opcoes clicaveis das ultimas 3 mensagens (scan pequeno) */
    if (logRegion){
      var itemsNow = logRegion.querySelectorAll('[data-message-item="true"]');
      var fromItem = Math.max(0, itemsNow.length - 3);
      for (var mi = fromItem; mi < itemsNow.length; mi++){
        var mbtns = itemsNow[mi].querySelectorAll('button, [role="button"]');
        for (var mb = 0; mb < mbtns.length; mb++){
          if (mbtns[mb].disabled) continue;
          if (skipRe.test(btnPrefilter(mbtns[mb]))) continue;
          var mlab = btnLabel(mbtns[mb]);
          if (!mlab || skipRe.test(mlab)) continue;
          if (!visible(mbtns[mb])) continue;
          addAction(mlab, approveRe.test(mlab) ? 'approval' : 'option');
        }
      }
    }
    var rawItems = document.querySelectorAll(
      '[data-message-item="true"]').length;
    var probes = {
      composer: composer ? 1 : 0,
      log: document.querySelectorAll('[role="log"]').length,
      items: rawItems,
      roles: document.querySelectorAll(
        '[data-message-item="true"][data-message-role]').length,
      textBodies: document.querySelectorAll(
        '.hatch-chat-groupable-bubble, '
        + '[data-hatch-assistant-message-body="true"], '
        + '[data-message-accessibility-surrogate]').length,
      threads: rows.length,
      sendButton: sendButton,
      composerText: String(composer.value
        || composer.innerText || '').trim().length,
      fileInputs: document.querySelectorAll(
        'input[type="file"]').length,
      voiceButton: voiceButton,
      emptyConversation: rawItems === 0 && msgs.length === 0
        && (url.indexOf('/thread/new') !== -1 || !currentTitle
            || /^(nova conversa|new chat|nova sess[aã]o)$/i
                 .test(currentTitle))
    };
    var composerTextValue = String(composer.value
      || composer.innerText || '').slice(0, 4000);

    return JSON.stringify({state: 'ready', url: url,
                           title: document.title,
                           ready: document.readyState,
                           rawItems: rawItems,
                           probes: probes,
                           messages: msgs.slice(-80),
                           typing: typing,
                           conversationTitle: currentTitle,
                           threads: threads.slice(0, 30), actions: actions,
                           composerTextValue: composerTextValue,
                           pollMs: Math.round(performance.now() - __t0)});
  } catch (e) {
    return JSON.stringify({state: 'error', error: String(e),
                           url: location.href, title: document.title,
                           ready: document.readyState, messages: []});
  }
})()
"""

# MutationObserver (missão 7, crítica Gemini): a página avisa quando o DOM
# muda (debounce 250ms, delay 2026-12-22) via script message handler; polling vira fallback
# lento (15s ativo / 45s inativo) em vez de relógio cego de 2,5-4s.
JS_OBSERVER = r"""
(function(){
  try {
    if (window.__hellaObserver) return 'ja-instalado';
    var timer = null, count = 0;
    function ping(){
      timer = null;
      try {
        window.webkit.messageHandlers.hellaBridge.postMessage(
          JSON.stringify({type: 'mutation', count: count}));
      } catch (e) {}
      count = 0;
    }
    var obs = new MutationObserver(function(muts){
      count += muts.length;
      if (timer) return;
      timer = setTimeout(ping, 250); /* delay: extracao pollMs 2-8ms medido; 600ms era o gargalo percebido */
    });
    obs.observe(document.documentElement,
      {childList: true, subtree: true, characterData: true});
    window.__hellaObserver = obs;
    return 'instalado';
  } catch (e) { return 'erro:' + String(e); }
})()
"""

# Preenche o composer, anexa imagem (se houver) e envia, CONFIRMANDO:
# o resultado fica em window.__hellaSend e o Python le via JS_SEND_CHECK.
# Sem confirmacao (composer nao limpou), ok=false e a UI mantem o texto.
JS_SEND = r"""
(function(){
  var sendId = __SEND_ID__;
  var text = __TEXT__;
  var image = __IMAGE__;
  var state = {id: sendId, done: false, ok: false, via: '', error: ''};
  window.__hellaSend = state;
  function finish(ok, via, error){
    if (state.done) return;
    state.done = true; state.ok = !!ok;
    state.via = via || ''; state.error = error || '';
  }
  try {
    function visible(el){
      if (!el) return false;
      var r = el.getBoundingClientRect();
      var st = getComputedStyle(el);
      return r.width > 40 && r.height > 10
        && st.display !== 'none' && st.visibility !== 'hidden';
    }
    function findComposer(){
      var cands = document.querySelectorAll(
        'textarea, [contenteditable="true"], [contenteditable=""]');
      var fallback = null;
      for (var i = 0; i < cands.length; i++){
        if (!visible(cands[i])) continue;
        var ph = (cands[i].getAttribute('placeholder') || '')
          + ' ' + (cands[i].getAttribute('aria-label') || '');
        if (/mensagem|message|pergunt|ask|chat/i.test(ph)) return cands[i];
        if (!fallback) fallback = cands[i];
      }
      return fallback;
    }
    var composer = findComposer();
    if (!composer){ finish(false, '', 'composer-nao-encontrado'); }
    else {
      function composerText(){
        return (composer.value != null ? composer.value
                : (composer.innerText || composer.textContent || '')).trim();
      }
      function findSend(){
        /* prefere botao perto do composer (sobe ancestrais) */
        var node = composer;
        for (var up = 0; up < 7 && node; up++){
          node = node.parentElement;
          if (!node) break;
          var btns = node.querySelectorAll('button, [role="button"]');
          for (var i = 0; i < btns.length; i++){
            var b = btns[i];
            if (b.disabled || b.getAttribute('aria-disabled') === 'true') continue;
            var label = (b.getAttribute('aria-label') || '') + ' '
              + (b.getAttribute('title') || '') + ' '
              + (b.getAttribute('data-testid') || '');
            if (/enviar|send|submit/i.test(label)) return b;
          }
        }
        var all = document.querySelectorAll('button, [role="button"]');
        for (var j = 0; j < all.length; j++){
          var bb = all[j];
          if (bb.disabled || bb.getAttribute('aria-disabled') === 'true') continue;
          if (bb.closest('[data-testid="hatch-status-panel-sliding-surface"]')) continue;
          var lab = (bb.getAttribute('aria-label') || '') + ' '
            + (bb.getAttribute('title') || '') + ' '
            + (bb.getAttribute('data-testid') || '');
          if (/enviar|send|submit/i.test(lab)) return bb;
        }
        return null;
      }
      function previewPresent(){
        var els = document.querySelectorAll(
          'img[src^="blob:"], [data-testid*="attach" i], [class*="attach" i]');
        for (var i = 0; i < els.length; i++){
          var el = els[i];
          if (el.closest('[role="log"]')) continue;
          var r = el.getBoundingClientRect();
          if (r.width > 24 && r.height > 24) return true;
        }
        if (image && image.name){
          var node = composer;
          for (var up = 0; up < 6 && node; up++){
            node = node.parentElement;
            if (node && (node.innerText || '').indexOf(image.name) !== -1)
              return true;
          }
        }
        return false;
      }
      function makeFile(){
        var b64 = String(image.dataUrl).split(',')[1] || '';
        var bin = atob(b64);
        var bytes = new Uint8Array(bin.length);
        for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        return new File([bytes], image.name || 'imagem.png',
                        {type: image.type || 'image/png'});
      }
      function attachThen(cb){
        if (!image){ cb(true, ''); return; }
        var file;
        try { file = makeFile(); }
        catch (e){ cb(false, 'imagem-ilegivel'); return; }
        var routes = [
          function(){ /* paste sintetico no composer */
            var dt = new DataTransfer(); dt.items.add(file);
            var ev = new ClipboardEvent('paste',
              {bubbles: true, cancelable: true});
            try { Object.defineProperty(ev, 'clipboardData', {value: dt}); }
            catch (e) {}
            composer.focus();
            composer.dispatchEvent(ev);
          },
          function(){ /* drop sintetico no composer e ancestrais */
            [composer, composer.closest('form'),
             composer.parentElement].forEach(function(t){
              if (!t) return;
              var dt = new DataTransfer(); dt.items.add(file);
              var ev = new DragEvent('drop',
                {bubbles: true, cancelable: true});
              try { Object.defineProperty(ev, 'dataTransfer', {value: dt}); }
              catch (e) {}
              t.dispatchEvent(ev);
            });
          },
          function(){ /* input file da pagina */
            var inputs = document.querySelectorAll('input[type="file"]');
            for (var i = 0; i < inputs.length; i++){
              var dt = new DataTransfer(); dt.items.add(file);
              try { inputs[i].files = dt.files; } catch (e) { continue; }
              inputs[i].dispatchEvent(new Event('input', {bubbles: true}));
              inputs[i].dispatchEvent(new Event('change', {bubbles: true}));
            }
          }
        ];
        var idx = 0;
        (function next(){
          if (previewPresent()){ cb(true, 'anexo-detectado'); return; }
          if (idx >= routes.length){ cb(false, 'imagem-nao-anexou'); return; }
          try { routes[idx](); } catch (e) {}
          idx++;
          setTimeout(next, 450);
        })();
      }
      function insertText(){
        if (!text) return;
        composer.focus();
        if (composer.tagName === 'TEXTAREA' || composer.tagName === 'INPUT'){
          var proto = composer.tagName === 'TEXTAREA'
            ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
          var setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
          setter.call(composer, text);
          composer.dispatchEvent(new InputEvent('input',
            {bubbles: true, inputType: 'insertText', data: text}));
          composer.dispatchEvent(new Event('change', {bubbles: true}));
        } else {
          var sel = window.getSelection();
          var range = document.createRange();
          range.selectNodeContents(composer);
          sel.removeAllRanges(); sel.addRange(range);
          var inserted = false;
          try { inserted = document.execCommand('insertText', false, text); }
          catch (e) { inserted = false; }
          if (!inserted){
            composer.textContent = text;
            composer.dispatchEvent(new InputEvent('input',
              {bubbles: true, inputType: 'insertText', data: text}));
          }
        }
      }
      function sentConfirmed(){
        if (text && composerText() !== '') return false;
        if (image && previewPresent()) return false;
        return true;
      }
      function trySend(attempt){
        var btn = findSend();
        if (btn){
          btn.click();
          setTimeout(function(){
            if (sentConfirmed()){ finish(true, 'botao-enviar'); return; }
            if (attempt < 6){ trySend(attempt + 1); return; }
            finish(false, '', 'envio-nao-confirmado');
          }, 220);
          return;
        }
        if (attempt < 6){
          setTimeout(function(){ trySend(attempt + 1); }, 350);
          return;
        }
        ['keydown', 'keypress', 'keyup'].forEach(function(type){
          composer.dispatchEvent(new KeyboardEvent(type, {
            key: 'Enter', code: 'Enter', keyCode: 13, which: 13,
            bubbles: true, cancelable: true}));
        });
        setTimeout(function(){
          if (sentConfirmed()) finish(true, 'enter');
          else finish(false, '', 'botao-enviar-indisponivel');
        }, 500);
      }
      attachThen(function(ok, how){
        if (!ok){ finish(false, '', how || 'imagem-nao-anexou'); return; }
        insertText();
        setTimeout(function(){ trySend(0); }, 60);
      });
    }
  } catch (e) {
    finish(false, '', String(e));
  }
  return JSON.stringify({ok: true, via: 'agendado', id: sendId});
})()
"""

JS_SEND_CHECK = r"""
(function(){
  var st = window.__hellaSend;
  if (!st) return JSON.stringify({done: true, ok: false,
                                  error: 'sem-estado-de-envio'});
  return JSON.stringify(st);
})()
"""

# Sonda (1x por sessao): como a pagina real aceita anexo.
JS_PROBE_ATTACH = r"""
(function(){
  try {
    var inputs = [];
    document.querySelectorAll('input[type="file"]').forEach(function(el){
      inputs.push({accept: el.getAttribute('accept') || '',
                   multiple: !!el.multiple});
    });
    var labels = [];
    document.querySelectorAll('button, [role="button"]').forEach(function(b){
      var lab = ((b.getAttribute('aria-label') || '') + ' '
        + (b.getAttribute('title') || '') + ' '
        + (b.getAttribute('data-testid') || '')).trim();
      if (/anex|attach|imagem|image|foto|photo|upload|arquivo|file/i.test(lab))
        labels.push(lab.slice(0, 80));
    });
    var comp = document.querySelector(
      'textarea, [contenteditable="true"], [contenteditable=""]');
    return JSON.stringify({
      composer: comp ? (comp.tagName + ' ph=' +
        (comp.getAttribute('placeholder') || '')) : 'nenhum',
      fileInputs: inputs, attachButtons: labels.slice(0, 8)});
  } catch (e) {
    return JSON.stringify({error: String(e)});
  }
})()
"""


# Voz: clica em Ligar/Encerrar na pagina real e le o estado da chamada.
JS_VOICE = r"""
(function(){
  try {
    var action = __ACTION__;
    function visible(el){
      if (!el) return false;
      var r = el.getBoundingClientRect();
      return r.width > 8 && r.height > 8;
    }
    function label(b){
      return ((b.getAttribute('aria-label') || '') + ' '
        + (b.getAttribute('title') || '') + ' '
        + (b.innerText || '')).replace(/\s+/g, ' ').trim();
    }
    var btns = Array.prototype.slice.call(
      document.querySelectorAll('button, [role="button"]'))
      .filter(visible);
    if (action === 'call' || action === 'end'){
      var re = action === 'call'
        ? /^(ligar|call)\b/i
        : /(encerrar|desligar|end call|hang ?up|sair da (chamada|liga))/i;
      for (var i = 0; i < btns.length; i++){
        if (re.test(label(btns[i]))){
          btns[i].click();
          return JSON.stringify({ok: true, clicked: label(btns[i]).slice(0, 90)});
        }
      }
      return JSON.stringify({ok: false, error: 'botao-nao-encontrado',
                             labels: btns.map(label).filter(function(x){
                               return /lig|call|micro|mic/i.test(x);
                             }).slice(0, 6)});
    }
    /* state */
    var body = (document.body ? document.body.innerText : '');
    var hits = [];
    [/microfone[^.]{0,60}(bloqueado|negado|permit)/i,
     /falha na liga[^.]{0,60}/i, /erro[^.]{0,60}(chamada|liga)/i,
     /conectando[^.]{0,40}/i, /ouvindo/i, /falando/i,
     /encerrar (chamada|liga)/i, /permitir acesso ao microfone/i
    ].forEach(function(re){
      var m = body.match(re);
      if (m) hits.push(m[0].slice(0, 100));
    });
    var callBtns = btns.map(label).filter(function(x){
      return /ligar|encerrar|desligar|microfone|mudo|mute|call/i.test(x);
    }).slice(0, 8);
    var audios = document.querySelectorAll('audio').length;
    return JSON.stringify({hits: hits, buttons: callBtns, audio: audios});
  } catch (e) {
    return JSON.stringify({ok: false, error: String(e)});
  }
})()
"""


# Clica num botao REAL da conversa (opcao/aprovacao) pelo rotulo exato.
JS_CLICK_REAL = r"""
(function(){
  try {
    var target = __LABEL__;
    function clean(t){ return (t || '').replace(/\s+/g, ' ').trim(); }
    function visible(el){
      var r = el.getBoundingClientRect();
      return r.width > 8 && r.height > 8;
    }
    var btns = document.querySelectorAll('button, [role="button"]');
    for (var i = 0; i < btns.length; i++){
      if (!visible(btns[i]) || btns[i].disabled) continue;
      if (btns[i].closest('[data-testid="hatch-thread-row"]')) continue;
      var lab = clean((btns[i].innerText || btns[i].textContent || '')
        || (btns[i].getAttribute('aria-label') || '')).slice(0, 90);
      if (lab === target){
        btns[i].click();
        return JSON.stringify({ok: true, clicked: lab});
      }
    }
    return JSON.stringify({ok: false, error: 'botao-real-nao-encontrado'});
  } catch (e) {
    return JSON.stringify({ok: false, error: String(e)});
  }
})()
"""

# Parar geracao / ditado: clica no botao real correspondente.
JS_REAL_CONTROL = r"""
(function(){
  try {
    var action = __ACTION__;  /* 'stop' | 'dictate' */
    function visible(el){
      var r = el.getBoundingClientRect();
      return r.width > 8 && r.height > 8;
    }
    function label(b){
      return ((b.getAttribute('aria-label') || '') + ' '
        + (b.getAttribute('title') || '') + ' '
        + (b.innerText || '')).replace(/\s+/g, ' ').trim();
    }
    var re = action === 'stop'
      ? /^(parar|stop)(\s+(de\s+)?(gerar|gera[cç][aã]o|resposta|mensagem|streaming|generating|response))?$/i
      : /(ditar|ditado|dictat|microfone|microphone|\bmic\b|gravar [aá]udio|voice input)/i;
    var btns = document.querySelectorAll('button, [role="button"]');
    for (var i = 0; i < btns.length; i++){
      if (!visible(btns[i])) continue;
      if (btns[i].closest(
          '[data-testid="hatch-status-panel-sliding-surface"]')) continue;
      var lab = label(btns[i]);
      if (action === 'dictate' && /ligar|call|chamada/i.test(lab)) continue;
      if (re.test(lab)){
        btns[i].click();
        return JSON.stringify({ok: true, clicked: lab.slice(0, 90)});
      }
    }
    return JSON.stringify({ok: false, error: 'controle-nao-encontrado',
      labels: Array.prototype.slice.call(btns).filter(visible)
        .map(label).filter(function(x){
          return /parar|stop|micro|mic|ditar|voz|voice/i.test(x);
        }).slice(0, 6)});
  } catch (e) {
    return JSON.stringify({ok: false, error: String(e)});
  }
})()
"""


# Nova conversa REAL: clica no botao da pagina (a raiz muse.ai/ E a
# conversa principal - carregar a raiz puxava a principal de volta,
# bug 2026-12-21). Se nao achar, devolve os rotulos pra diagnostico.
JS_NEW_CONVERSATION = r"""
(function(){
  try {
    function visible(el){
      var r = el.getBoundingClientRect();
      var st = getComputedStyle(el);
      return r.width > 8 && r.height > 8 && st.display !== 'none'
        && st.visibility !== 'hidden';
    }
    function label(b){
      return ((b.getAttribute('aria-label') || '') + ' '
        + (b.getAttribute('title') || '') + ' '
        + (b.innerText || b.textContent || ''))
        .replace(/\s+/g, ' ').trim();
    }
    var btns = Array.prototype.slice.call(document.querySelectorAll(
      'button, [role="button"], a[href]')).filter(visible)
      .filter(function(b){
        return !b.closest('[data-testid="hatch-thread-row"]');
      });
    var re = /^(nova conversa|nova conversa paralela|criar conversa|criar conversa paralela|new chat|new conversation|iniciar conversa|\+ nova)/i;
    for (var i = 0; i < btns.length; i++){
      if (re.test(label(btns[i]))){
        btns[i].click();
        return JSON.stringify({ok: true, clicked: label(btns[i]).slice(0, 90)});
      }
    }
    return JSON.stringify({ok: false, error: 'botao-nova-nao-encontrado',
      labels: btns.map(label).filter(function(x){ return !!x; })
        .slice(0, 40)});
  } catch (e) {
    return JSON.stringify({ok: false, error: String(e)});
  }
})()
"""

JS_PROBE_BUTTONS = r"""
(function(){
  try {
    function visible(el){
      var r = el.getBoundingClientRect();
      return r.width > 8 && r.height > 8;
    }
    var out = [];
    var btns = document.querySelectorAll('button, [role="button"], a[href]');
    for (var i = 0; i < btns.length && out.length < 60; i++){
      if (!visible(btns[i])) continue;
      var lab = ((btns[i].getAttribute('aria-label') || '') + ' | '
        + (btns[i].getAttribute('data-testid') || '') + ' | '
        + (btns[i].innerText || '')).replace(/\s+/g, ' ').trim();
      if (lab.replace(/\|/g, '').trim()) out.push(lab.slice(0, 110));
    }
    return JSON.stringify({url: location.href, buttons: out});
  } catch (e) {
    return JSON.stringify({error: String(e)});
  }
})()
"""


# Clica numa conversa paralela da sidebar real do Muse pelo título.
JS_OPEN_THREAD = r"""
(function(){
  try {
    var target = __TITLE__;
    var rows = document.querySelectorAll('[data-testid="hatch-thread-row"]');
    for (var i = 0; i < rows.length; i++){
      var txt = (rows[i].innerText || '').split('\n')
        .map(function(x){ return x.trim(); })
        .filter(function(x){ return !!x; })[0] || '';
      if (txt === target){
        rows[i].click();
        return JSON.stringify({ok: true, title: txt});
      }
    }
    return JSON.stringify({ok: false, error: 'thread-nao-encontrada'});
  } catch (e) {
    return JSON.stringify({ok: false, error: String(e)});
  }
})()
"""


class HellaWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Hella")
        self.set_default_size(1340, 850)
        self._bridge_state = None
        self._last_messages_json = None
        self._typing = False
        self._login_mode = False
        self._web_load_finished = False
        self._poll_wait_logged = False
        self._last_messages = []
        self._pending = []          # eco local aguardando aparecer no DOM
        self._typing = False        # último estado enviado à UI
        self._typing_shown_since = 0.0
        self._awaiting = False      # enviou e aguarda começar resposta
        self._await_until = 0.0
        self._await_asst_count = 0
        self._await_last_asst = ""
        self._last_conv_title = None
        self._last_threads_json = None
        self._extract_warn_count = 0
        self._ponte = PonteDegradada()  # alarme Q1 por probe
        self._health_warn = ""
        self._last_agent_sig = None
        self._ui_state_loaded = False
        self._ui_state = {"excluded": [],
                          "collapsed": {"farm": False, "a2a": False},
                          "prefs": dict(DEFAULT_PREFS)}
        self._poll_timer = None
        self._poll_idle = 0
        self._last_msg_sig = None
        self._last_status_json = None
        self._last_agents_json = None
        self._farm_timer = None
        self._agents_timer = None
        self._agents_gate = PollGate()
        self._farm_gate = PollGate()
        self._last_agents_payload = None
        self._last_status_payload = None
        self._agents_reports_cache = (0.0, [])
        self._agents_missions_cache = (0.0, [])
        self._agents_tasks_cache = {"at": 0.0, "key": None, "tasks": []}
        self._load_started = 0.0
        self._send_seq = 0
        self._probe_done = False
        self._debug_btn = None
        self._restore_done = False
        # missão 7: transporte por evento + suspensão + métricas
        self._transport = "loading"   # loading|login|idle|streaming|suspended|error
        self._window_active = True
        self._observer_ok = False
        self._poll_count = 0
        self._last_poll_ms = None
        self._mutation_count = 0
        self._metrics_since = time.time()
        self._last_notified_task = None
        # opcoes Muse (2026-12-21): foco p/ Ctrl+V, ditado, acoes reais
        self._focus_where = "composer"
        self._dictating = False
        self._last_actions_json = None
        self._notified_approval = ""
        # nova conversa (bug 2026-12-21): estado fresco suprime a
        # principal ate a conversa nova real confirmar vazia
        self._fresh_new = False
        self._new_confirmed = False
        self._fresh_sent_text = ""
        self._first_extract_done = False
        self._seen_mission_states = {}
        self._load_ui_state()

        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        # --- sessão persistente do Muse (login fica salvo) ---
        os.makedirs(os.path.join(DATA_DIR, "webkit"), exist_ok=True)
        session = WebKit.NetworkSession.new(
            os.path.join(DATA_DIR, "webkit", "data"),
            os.path.join(DATA_DIR, "webkit", "cache"),
        )
        cookies = session.get_cookie_manager()
        cookies.set_accept_policy(WebKit.CookieAcceptPolicy.ALWAYS)
        cookies.set_persistent_storage(
            os.path.join(DATA_DIR, "cookies.sqlite"),
            WebKit.CookiePersistentStorage.SQLITE,
        )

        self.web = WebKit.WebView(network_session=session)
        ws = self.web.get_settings()
        # Otimização de RAM (27/12/2026): a UI local é um related-view e
        # roda no MESMO WebKitWebProcess do Muse. Sem esta feature o WebKit
        # ainda abria 2 processos (UI ~77 MB + Muse ~550 MB); com ela os
        # dois compartilham 1 processo só (testado nesta máquina).
        try:
            fl = WebKit.Settings.get_all_features()
            for i in range(fl.get_length()):
                feat = fl.get(i)
                if feat and feat.get_identifier() == "UsesSingleWebProcess":
                    ws.set_feature_enabled(feat, True)
                    log("feature UsesSingleWebProcess habilitada")
                    break
        except Exception as exc:  # noqa: BLE001
            log(f"nao foi possivel habilitar UsesSingleWebProcess: {exc}")
        ws.set_user_agent(
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
        try:
            ws.set_enable_webrtc(True)
            ws.set_enable_media_stream(True)
            ws.set_media_playback_requires_user_gesture(False)
        except Exception as exc:  # noqa: BLE001
            log(f"nao foi possivel habilitar webrtc/midia: {exc}")
        self.web.set_vexpand(True)
        self.web.set_hexpand(True)
        self.web.connect("notify::estimated-load-progress", self._on_progress)
        self.web.connect("load-changed", self._on_web_load_changed)
        self.web.connect("load-failed", self._on_web_load_failed)
        self.web.connect("map", self._on_web_map)
        self.web.connect("permission-request", self._on_permission_request)
        try:
            wucm = self.web.get_user_content_manager()
            wucm.register_script_message_handler("hellaBridge", None)
            wucm.connect("script-message-received::hellaBridge",
                         self._on_bridge_message)
        except Exception as exc:  # noqa: BLE001
            log(f"handler hellaBridge nao registrado: {exc}")
        self.connect("notify::is-active", self._on_window_active)
        log(f"web criada: uri={self.web.get_uri()!r} "
            f"realized={self.web.get_realized()} mapped={self.web.get_mapped()}")
        # --- interface local ---
        # Otimização de RAM (27/12/2026): related-view + UsesSingleWebProcess
        # = UI e Muse no MESMO WebKitWebProcess e na mesma sessão de rede
        # (antes eram 2 WebKitWebProcess: UI ~77 MB + Muse ~550 MB).
        self.ui = WebKit.WebView(related_view=self.web)
        self.ui.set_vexpand(True)
        ucm = self.ui.get_user_content_manager()
        ucm.register_script_message_handler("hella", None)
        ucm.connect("script-message-received::hella", self._on_ui_message)
        self.ui.connect("load-changed", self._on_ui_loaded)
        # Só navega depois que a related-view existe, para nascerem juntas
        # no único WebProcess.
        self.web.load_uri(MUSE_URL)

        self.loadbar = Gtk.ProgressBar()
        self.loadbar.add_css_class("loadbar")
        self.loadbar.set_show_text(False)

        if MODO_FALSO:
            content = self._build_fake()
        else:
            content = self._build_v5()

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(self._header())
        toolbar.set_content(content)
        self.set_content(toolbar)

        keys = Gtk.EventControllerKey()
        # CAPTURE: em bubble o WebView focado consome Ctrl+V antes de
        # chegar na janela e o colar imagem nunca disparava.
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

        # Status vivo sem poll burro: cadencia adaptativa reagendada a
        # cada coleta (busy=2s, idle=8s, offline=15s, janela inativa=30s;
        # farm 10s/30s). Hash dedup ja evita JS/render repetido.
        GLib.timeout_add(400, self._refresh_status)
        GLib.timeout_add(400, self._refresh_agents)
        if MODO_FALSO:
            self._schedule_poll(600)
            GLib.timeout_add(1500, self._check_command)
            GLib.timeout_add_seconds(60, self._log_transport_metrics)
            log("modo falso iniciado")

    # ------------------------------------------------------------------ UI
    def _header(self):
        header = Adw.HeaderBar()
        header.set_title_widget(Gtk.Box())
        sess = Gtk.Label(label="Hella" if MODO_FALSO else "Nova sessão")
        sess.add_css_class("session-title")
        header.pack_start(sess)
        refresh = Gtk.Button(icon_name="view-refresh-symbolic",
                             tooltip_text="Recarregar a conversa real")
        refresh.connect("clicked", lambda *_: self.web.reload())
        header.pack_start(refresh)
        home = Gtk.Button(
            icon_name="go-home-symbolic",
            tooltip_text="Início: nova conversa (a atual continua na lista)")
        home.connect("clicked", lambda *_: self._new_conversation())
        header.pack_start(home)
        if not MODO_FALSO:
            for icon, tip, cb in [
                    ("sidebar-show-symbolic", "Mostrar/esconder painel",
                     lambda *_: self.ui.set_visible(
                         not self.ui.get_visible())),
                    ("go-previous-symbolic", "Voltar",
                     lambda *_: self.web.go_back()),
                    ("go-next-symbolic", "Avançar",
                     lambda *_: self.web.go_forward())]:
                btn = Gtk.Button(icon_name=icon, tooltip_text=tip)
                btn.connect("clicked", cb)
                header.pack_start(btn)
        else:
            # válvula de escape rotulada: mostra a conversa real (debug)
            # e o mesmo botão volta pra interface Hella.
            self._debug_btn = Gtk.Button(label="Conversa real")
            self._debug_btn.add_css_class("debug-btn")
            self._debug_btn.set_tooltip_text(
                "Debug: mostrar a conversa real do muse.ai")
            self._debug_btn.connect(
                "clicked",
                lambda *_: self._set_login_mode(not self._login_mode))
            header.pack_start(self._debug_btn)
        return header

    def _new_conversation(self):
        """Nova conversa de verdade: clica no botao real da pagina.
        NUNCA carrega a raiz (muse.ai/ e a conversa principal: era o
        bug 'nova conversa puxa principal'). Estado _fresh_new
        suprime mensagens/titulo da principal no poll ate a conversa
        nova confirmar vazia; enviar antes disso e recusado honesto.
        Restaurar ultima conversa so acontece ao reabrir o app
        (_restore_done), nunca ao clicar nova."""
        self._last_messages_json = None
        self._last_messages = []
        self._pending = []
        self._awaiting = False
        self._set_typing_ui(False)
        self._last_conv_title = None
        self._last_threads_json = None
        self._last_msg_sig = None
        self._last_actions_json = None
        self._fresh_new = True
        self._new_confirmed = False
        self._fresh_sent_text = ""
        if self._login_mode:
            self._set_login_mode(False)
        self._restore_done = True
        self._save_ui_state(self._ui_state.get("excluded"),
                            self._ui_state.get("collapsed"),
                            last_conversation="")
        self._ui_js("window.onNewConversation && window.onNewConversation()")
        self._ui_js("window.setRealActions && window.setRealActions([])")

        def done(raw):
            log(f"nova conversa: clique real -> {str(raw)[:500]}")
            try:
                ok = bool(json.loads(raw).get("ok"))
            except Exception:  # noqa: BLE001
                ok = False
            if not ok:
                self._ui_js(
                    "window.setSendNotice && window.setSendNotice("
                    "'Não achei o botão de nova conversa na página real "
                    "— a tela ficou limpa, mas enviar está bloqueado "
                    "pra não cair na principal.', 'err')")
            self._schedule_poll(600)
        self._eval(self.web, JS_NEW_CONVERSATION, done)
        log("nova conversa (estado fresco, aguardando confirmar vazia)")

    def _build_v5(self):
        self.ui.set_size_request(280, -1)
        if os.path.exists(UI_PATH):
            self.ui.load_uri("file://" + UI_PATH)
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        right.append(self.loadbar)
        right.append(self.web)
        split = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        split.append(self.ui)
        split.append(right)
        return split

    def _build_fake(self):
        self.ui.set_hexpand(True)
        self.ui.set_vexpand(True)
        self.ui.set_halign(Gtk.Align.FILL)
        self.ui.set_valign(Gtk.Align.FILL)
        if os.path.exists(FULL_UI_PATH):
            self.ui.load_uri("file://" + FULL_UI_PATH)
        else:
            log(f"full.html nao encontrado em {FULL_UI_PATH}")
        # Overlay: webview do Muse em tamanho cheio ao fundo (realizada,
        # viewport real para o layout/composer); UI falsa opaca por cima.
        self.overlay = Gtk.Overlay()
        self.web.set_size_request(-1, -1)
        self.web.set_hexpand(True)
        self.web.set_vexpand(True)
        self.web.set_halign(Gtk.Align.FILL)
        self.web.set_valign(Gtk.Align.FILL)
        self.web.set_opacity(1)
        self.overlay.set_child(self.web)
        self.overlay.add_overlay(self.ui)
        wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        wrap.append(self.loadbar)
        wrap.append(self.overlay)
        self.overlay.set_vexpand(True)
        return wrap

    def _set_login_mode(self, on):
        """on=True: muse.ai visível em tela cheia (login/debug).
        on=False: esconde atrás da UI falsa (web continua carregada)."""
        if not MODO_FALSO:
            return
        if on:
            self._login_mode = True
            self.ui.set_visible(False)
            self.web.set_opacity(1)
            log("modo login/debug: muse.ai visivel")
        else:
            self._login_mode = False
            self.ui.set_visible(True)
            log("modo falso: muse.ai escondido atras da UI")
        if self._debug_btn is not None:
            self._debug_btn.set_label(
                "Voltar à Hella" if on else "Conversa real")
            self._debug_btn.set_tooltip_text(
                "Voltar para a interface Hella" if on
                else "Debug: mostrar a conversa real do muse.ai")

    # ------------------------------------------------------------- eventos
    def _on_key(self, _ctl, keyval, _code, state):
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if ctrl and keyval in (Gdk.KEY_r, Gdk.KEY_R):
            self.web.reload()
            return True
        if ctrl and keyval in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
            self._set_ui_zoom("in")
            return True
        if ctrl and keyval in (Gdk.KEY_minus, Gdk.KEY_underscore,
                               Gdk.KEY_KP_Subtract):
            self._set_ui_zoom("out")
            return True
        if ctrl and keyval in (Gdk.KEY_0, Gdk.KEY_KP_0):
            self._set_ui_zoom("reset")
            return True
        if ctrl and keyval in (Gdk.KEY_v, Gdk.KEY_V) and MODO_FALSO \
                and not self._login_mode \
                and self._focus_where != "other":
            # Colar imagem: o evento paste do WebKitGTK nao entrega a
            # imagem do clipboard de forma confiavel (usuario nao
            # conseguia colar ate 2026-12-21). Intercepta no GTK e le
            # o clipboard nativo; sem imagem, deixa o paste de texto
            # seguir normal pra UI.
            has_image = self._clipboard_has_image()
            log(f"ctrl+v: foco={self._focus_where} "
                f"clipboard_imagem={has_image}")
            if has_image:
                self._paste_image_from_clipboard("ctrl+v")
                return True
            return False
        if ctrl and keyval in (Gdk.KEY_b, Gdk.KEY_B) and not MODO_FALSO:
            self.ui.set_visible(not self.ui.get_visible())
            return True
        return False

    # ------------------------------------------- colar imagem (Ctrl+V)
    def _clipboard(self):
        try:
            return self.get_display().get_clipboard()
        except Exception:  # noqa: BLE001
            return None

    def _clipboard_has_image(self):
        clip = self._clipboard()
        if clip is None:
            return False
        try:
            formats = clip.get_formats()
            if formats.contain_gtype(Gdk.Texture.__gtype__):
                return True
            if formats.contain_gtype(Gdk.FileList.__gtype__):
                return True
            return any(str(m).startswith("image/")
                       for m in (formats.get_mime_types() or []))
        except Exception as exc:  # noqa: BLE001
            log(f"colar imagem: formatos ilegíveis: {exc}")
            return False

    def _push_pasted_image(self, name, mime, raw, source):
        if len(raw) > IMAGE_MAX_BYTES:
            log(f"colar imagem: grande demais ({len(raw)} bytes) via {source}")
            self._ui_js("window.setSendNotice && window.setSendNotice("
                        "'Imagem colada grande demais (máx. 5 MB).', 'err')")
            return
        data_url = (f"data:{mime};base64,"
                    + base64.b64encode(raw).decode())
        payload = json.dumps({"name": name, "type": mime,
                              "dataUrl": data_url, "size": len(raw)})
        log(f"colar imagem: {name} {mime} {len(raw)} bytes via {source} "
            "-> preview no composer")
        self._ui_js("window.setPastedImage && "
                    f"window.setPastedImage({payload})")

    def _paste_image_from_clipboard(self, source):
        clip = self._clipboard()
        if clip is None:
            log("colar imagem: sem clipboard")
            return
        try:
            mimes = [str(m) for m in
                     (clip.get_formats().get_mime_types() or [])]
        except Exception:  # noqa: BLE001
            mimes = []
        log(f"colar imagem: tentando via {source}; formatos={mimes[:8]}")

        def texture_done(_clip, result):
            try:
                texture = clip.read_texture_finish(result)
            except Exception as exc:  # noqa: BLE001
                log(f"colar imagem: read_texture falhou ({exc}); "
                    "tentando lista de arquivos")
                self._paste_file_from_clipboard(source)
                return
            if texture is None:
                self._paste_file_from_clipboard(source)
                return
            try:
                raw = texture.save_to_png_bytes().get_data()
            except Exception as exc:  # noqa: BLE001
                log(f"colar imagem: save_to_png falhou: {exc}")
                self._ui_js("window.setSendNotice && window.setSendNotice("
                            "'Não consegui ler a imagem colada.', 'err')")
                return
            self._push_pasted_image("imagem-colada.png", "image/png",
                                    bytes(raw), source)
        try:
            clip.read_texture_async(None, texture_done)
        except Exception as exc:  # noqa: BLE001
            log(f"colar imagem: read_texture_async falhou: {exc}")
            self._paste_file_from_clipboard(source)

    def _paste_file_from_clipboard(self, source):
        clip = self._clipboard()
        if clip is None:
            return

        def files_done(_clip, result):
            try:
                value = clip.read_value_finish(result)
                files = value.get_files() if value is not None else []
            except Exception as exc:  # noqa: BLE001
                log(f"colar imagem: lista de arquivos falhou: {exc}")
                files = []
            import mimetypes
            for gfile in files or []:
                path = gfile.get_path()
                if not path or not os.path.isfile(path):
                    continue
                mime = mimetypes.guess_type(path)[0] or ""
                if mime not in IMAGE_TYPES:
                    continue
                # teto antes de ler: arquivo gigante nao entra na RAM
                # so pra ser recusado depois (rodada 40)
                raw = ler_arquivo_limitado(path, IMAGE_MAX_BYTES)
                if raw is None:
                    log(f"colar imagem: arquivo grande demais "
                        f"({os.path.getsize(path)} bytes) via {source}")
                    self._ui_js("window.setSendNotice && "
                                "window.setSendNotice("
                                "'Imagem colada grande demais "
                                "(máx. 5 MB).', 'err')")
                    return
                self._push_pasted_image(os.path.basename(path), mime,
                                        raw, source + "/arquivo")
                return
            log("colar imagem: clipboard sem imagem utilizável")
            self._ui_js("window.setSendNotice && window.setSendNotice("
                        "'Nada de imagem na área de transferência.', 'err')")
        try:
            clip.read_value_async(Gdk.FileList.__gtype__, 0, None,
                                  files_done)
        except Exception as exc:  # noqa: BLE001
            log(f"colar imagem: read_value_async falhou: {exc}")

    def _copy_text(self, text):
        clip = self._clipboard()
        if clip is None or not text:
            return
        try:
            clip.set_content(
                Gdk.ContentProvider.new_for_value(str(text)[:200000]))
            log(f"copiar: {len(text)} chars p/ clipboard do sistema")
            self._ui_js("window.setSendNotice && window.setSendNotice("
                        "'copiado ✓', 'ok')")
        except Exception as exc:  # noqa: BLE001
            log(f"copiar falhou: {exc}")
            self._ui_js("window.setSendNotice && window.setSendNotice("
                        "'Não consegui copiar.', 'err')")

    def _real_control(self, action):
        js = JS_REAL_CONTROL.replace("__ACTION__", json.dumps(action))

        def done(raw):
            log(f"controle real {action}: {str(raw)[:300]}")
            try:
                ok = bool(json.loads(raw).get("ok"))
            except Exception:  # noqa: BLE001
                ok = False
            if action == "stop":
                self._ui_js("window.setSendNotice && window.setSendNotice("
                            + json.dumps(
                                "Parar enviado pra conversa real ✓" if ok
                                else "Não achei o botão Parar na conversa "
                                     "real — abre a conversa real pra parar.",
                                ensure_ascii=False)
                            + f", {'ok' if ok else 'err'!r})")
                if ok:
                    self._awaiting = False
                    self._set_typing_ui(False)
            elif action == "dictate":
                self._dictating = ok and not self._dictating
                self._ui_js("window.setDictateState && "
                            f"window.setDictateState({json.dumps(self._dictating)}, "
                            f"{json.dumps('' if ok else 'sem botão de ditado na conversa real')})")
                if not ok:
                    log("ditado: sem botão real; fallback honesto = "
                        "abrir conversa real pelo botão de voz")
        self._eval(self.web, js, done)
        self._schedule_poll(700)

    def _click_real_action(self, label, kind):
        js = JS_CLICK_REAL.replace("__LABEL__",
                                   json.dumps(label, ensure_ascii=False))

        def done(raw):
            log(f"ação real ({kind}) {label!r}: {str(raw)[:240]}")
            try:
                ok = bool(json.loads(raw).get("ok"))
            except Exception:  # noqa: BLE001
                ok = False
            msg = (f"Opção enviada: {label}" if ok and kind != "approval"
                   else f"Aprovação clicada na conversa real: {label}"
                   if ok else
                   "Essa opção sumiu da conversa real — não cliquei em nada.")
            self._ui_js("window.setSendNotice && window.setSendNotice("
                        f"{json.dumps(msg, ensure_ascii=False)}, "
                        f"{'ok' if ok else 'err'!r})")
            self._last_actions_json = None
            self._schedule_poll(300)
        self._eval(self.web, js, done)

    def _set_ui_zoom(self, action):
        """Zoom da interface falsa: Ctrl + / Ctrl - / Ctrl 0 e Ctrl+scroll
        (ideia adaptada do qwen-studio). Afeta só a UI local, nunca o Muse."""
        try:
            z = float(self.ui.get_zoom_level())
        except Exception:  # noqa: BLE001
            z = 1.0
        if action == "in":
            z = min(1.5, z + 0.1)
        elif action == "out":
            z = max(0.8, z - 0.1)
        elif action == "reset":
            z = 1.0
        else:
            return
        z = round(z, 2)
        try:
            self.ui.set_zoom_level(z)
        except Exception as exc:  # noqa: BLE001
            log(f"zoom falhou: {exc}")
            return
        log(f"zoom da interface: {int(round(z * 100))}%")
        self._ui_js(f"window.setUiZoom && window.setUiZoom({json.dumps(z)})")

    # ------------------------------------------- transporte (missão 7)
    def _set_transport(self, state):
        if state != self._transport:
            log(f"transporte: {self._transport} -> {state}")
            self._transport = state

    def _on_window_active(self, *_):
        try:
            active = bool(self.is_active())
        except Exception:  # noqa: BLE001
            active = True
        if active == self._window_active:
            return
        self._window_active = active
        if active:
            log("janela ativa: transporte retomado")
            if self._transport == "suspended":
                self._set_transport("idle")
            self._schedule_poll(300)
            # status vivo ao voltar: coleta ja, sem duplicar timer
            for attr, fn in (("_agents_timer", self._refresh_agents),
                             ("_farm_timer", self._refresh_status)):
                tid = getattr(self, attr, None)
                if tid:
                    GLib.source_remove(tid)
                    setattr(self, attr, None)
                fn()
        else:
            log("janela inativa: polling/render suspensos (fallback 45s)")
            if self._transport in ("idle", "streaming"):
                self._set_transport("suspended")

    def _on_bridge_message(self, _ucm, value):
        try:
            msg = json.loads(value.to_json(0))
            # Observer posta JSON.stringify: to_json devolve a string
            # JSON escapada, loads 1x da str (crash 2026-12-21 22:20,
            # mutacoes=0 pra sempre). Desembrulha ate virar dict.
            while isinstance(msg, str):
                msg = json.loads(msg)
        except Exception:  # noqa: BLE001
            return
        if not isinstance(msg, dict) or msg.get("type") != "mutation":
            return
        self._mutation_count += 1
        # Janela inativa: coalesce (fallback lento cuida); ativa: extrai já.
        if self._window_active:
            self._schedule_poll(40)

    def _install_observer(self):
        def done(raw):
            ok = "instalado" in str(raw)
            if ok != self._observer_ok:
                self._observer_ok = ok
                log(f"mutation-observer: {raw}")
        self._eval(self.web, JS_OBSERVER, done)

    def _log_transport_metrics(self):
        elapsed = max(1.0, time.time() - self._metrics_since)
        log(f"transporte metricas: polls={self._poll_count} "
            f"({self._poll_count / elapsed:.2f}/s) "
            f"mutacoes={self._mutation_count} estado={self._transport} "
            f"observer={'ok' if self._observer_ok else 'off'} "
            f"janela={'ativa' if self._window_active else 'inativa'} "
            f"pollMs={self._last_poll_ms}")
        self._poll_count = 0
        self._mutation_count = 0
        self._metrics_since = time.time()
        return True

    def _notify_desktop(self, title, body):
        run_bg(["notify-send", "-a", "Hella", "-i", "hella-muse",
                title, body])
        log(f"notificacao desktop: {title} - {body}")

    def _on_web_map(self, web):
        log(f"web mapeada: uri={web.get_uri()!r} "
            f"aloc={web.get_width()}x{web.get_height()} "
            f"opacidade={web.get_opacity()}")

    def _on_web_load_changed(self, web, event):
        names = {
            WebKit.LoadEvent.STARTED: "STARTED",
            WebKit.LoadEvent.REDIRECTED: "REDIRECTED",
            WebKit.LoadEvent.COMMITTED: "COMMITTED",
            WebKit.LoadEvent.FINISHED: "FINISHED",
        }
        log(f"web load-changed={names.get(event, event)} uri={web.get_uri()!r} "
            f"titulo={web.get_title()!r} "
            f"aloc={web.get_width()}x{web.get_height()} "
            f"realized={web.get_realized()} mapped={web.get_mapped()} "
            f"opacidade={web.get_opacity()}")
        if event == WebKit.LoadEvent.FINISHED:
            self._web_load_finished = True
            if hasattr(self, "loadbar"):
                self.loadbar.set_visible(False)
            if MODO_FALSO:
                self._install_observer()
                self._schedule_poll(300)
        elif event == WebKit.LoadEvent.STARTED:
            self._web_load_finished = False
            self._load_started = time.time()

    def _on_permission_request(self, web, request):
        """Permite microfone (nunca câmera) só para o próprio muse.ai.
        Sem isto o botão 'Ligar' real do Muse falha com 'acesso ao
        microfone bloqueado' (o WebKitGTK nega por padrão)."""
        uri = web.get_uri() or ""
        host = ""
        try:
            from urllib.parse import urlparse
            host = (urlparse(uri).hostname or "").lower()
        except Exception:  # noqa: BLE001
            host = ""
        allowed_host = host == "muse.ai" or host.endswith(".muse.ai")
        if isinstance(request, WebKit.UserMediaPermissionRequest):
            want_audio = WebKit.user_media_permission_is_for_audio_device(request)
            want_video = WebKit.user_media_permission_is_for_video_device(request)
            ok = allowed_host and want_audio and not want_video
            log(f"permissao midia: host={host!r} audio={want_audio} "
                f"video={want_video} -> {'permitido' if ok else 'negado'}")
            if ok:
                request.allow()
            else:
                request.deny()
            return True
        log(f"permissao negada: {type(request).__name__} host={host!r}")
        try:
            request.deny()
        except Exception:  # noqa: BLE001
            pass
        return True

    def _on_web_load_failed(self, web, _event, uri, error):
        log(f"web load-failed uri={uri!r} erro={error} "
            f"uri_atual={web.get_uri()!r}")
        return False

    def _on_progress(self, web, _param):
        # Barrinha só quando carrega de verdade e demora (>0,5s);
        # some ao concluir e nunca fica pendurada em 90% de SPA.
        if not hasattr(self, "loadbar"):
            return
        p = web.get_estimated_load_progress()
        elapsed = time.time() - (self._load_started or 0)
        show = (0.02 < p < 0.99 and not self._web_load_finished
                and 0.5 < elapsed < 20)
        if show:
            self.loadbar.set_fraction(p)
        self.loadbar.set_visible(bool(show))

    def _on_ui_loaded(self, _web, event):
        if event == WebKit.LoadEvent.FINISHED:
            if MODO_FALSO and self._ui_state_loaded:
                self._push_ui_state()
            # UI nova nasce vazia: hash/cache velho suprimia o reenvio
            # e a sidebar ficava no placeholder (2026-12-28). Zera e
            # reenvia o ultimo payload ja; coleta fresca em seguida
            # (single-flight coalesce se ja houver uma voando).
            self._last_agents_json = None
            self._last_status_json = None
            self._last_agent_sig = None
            if self._last_status_payload is not None:
                self._ui_js("window.setFarmStatus && window.setFarmStatus("
                            + json.dumps(self._last_status_payload,
                                         ensure_ascii=False) + ")")
            if self._last_agents_payload is not None:
                self._ui_js("window.setAgentStatus && window.setAgentStatus("
                            + json.dumps(self._last_agents_payload,
                                         ensure_ascii=False) + ")")
            self._refresh_status()
            self._refresh_agents()
            if MODO_FALSO:
                self._last_messages_json = None  # força repovoar a UI
                self._last_msg_sig = None
                if self._web_load_finished:
                    self._schedule_poll(300)

    def _on_ui_message(self, _ucm, value):
        try:
            msg = json.loads(value.to_json(0))
        except Exception as exc:  # noqa: BLE001
            log(f"mensagem da UI ilegivel: {exc}")
            return
        mtype = msg.get("type")
        if mtype == "send" and MODO_FALSO:
            self._send_to_muse(str(msg.get("text", "")),
                               image=msg.get("image"),
                               send_id=str(msg.get("id", "")) or None)
            return
        if mtype == "open-thread" and MODO_FALSO:
            self._open_thread(str(msg.get("title", "")))
            return
        if mtype == "ui-state":
            self._save_ui_state(msg.get("excluded"), msg.get("collapsed"),
                                msg.get("prefs"), draft=msg.get("draft"))
            return
        if mtype == "zoom":
            self._set_ui_zoom(str(msg.get("action", "")))
            return
        if mtype == "open-link":
            url = str(msg.get("url", ""))
            try:
                from urllib.parse import urlparse
                p = urlparse(url)
                if p.scheme in ("http", "https") and p.netloc:
                    log(f"abrindo link externo: {url[:160]}")
                    run_bg(["xdg-open", url])
                else:
                    log(f"link recusado: {url[:160]!r}")
            except Exception as exc:  # noqa: BLE001
                log(f"link invalido: {exc}")
            return
        if mtype == "focus":
            self._focus_where = str(msg.get("where", "composer"))
            return
        if mtype == "copy-text":
            self._copy_text(str(msg.get("text", "")))
            return
        if mtype == "paste-image":
            self._paste_image_from_clipboard("botao")
            return
        if mtype == "real-action":
            self._click_real_action(str(msg.get("label", ""))[:90],
                                    str(msg.get("kind", "option")))
            return
        if mtype == "stop-generation":
            self._real_control("stop")
            return
        if mtype == "nav-real":
            label = str(msg.get("label", ""))[:60]
            log(f"nav real: {label!r} (abre conversa real rotulado)")
            js = JS_CLICK_REAL.replace(
                "__LABEL__", json.dumps(label, ensure_ascii=False))
            self._eval(self.web, js,
                       lambda raw: log(f"nav real resultado: {str(raw)[:200]}"))
            if MODO_FALSO:
                self._set_login_mode(True)
            return
        if mtype == "dictate":
            self._real_control("dictate")
            return
        target = msg.get("target", "")
        if target == "open-game":
            # multi-window: so a janela do app (retrato), nunca show-full-ui
            run_bg(["waydroid", "app", "launch", "com.exemplo.appafk"])
        elif target == "voice-call":
            self._voice_call()
        elif target == "voice-end":
            self._voice_end()
        elif target == "open-voice":
            # fallback honesto se a chamada interna falhar
            log("voz: abrindo conversa real (fallback)")
            if MODO_FALSO:
                self._set_login_mode(True)
        elif target == "open-real":
            log("abrindo conversa real (rotulado, a pedido da UI)")
            if MODO_FALSO:
                self._set_login_mode(True)
        elif target == "reload-bridge":
            log("recarregando conversa real (ponte) a pedido da UI")
            self.web.reload()
            self._schedule_poll(800)
        elif target == "collapse" and not MODO_FALSO:
            self.ui.set_visible(False)
        elif target == "new" and MODO_FALSO:
            self._new_conversation()
        elif not MODO_FALSO:
            self.web.load_uri(MUSE_URL)
        else:
            log(f"nav ignorada no modo falso: {target}")

    # ------------------------------------------------- estado local da UI
    @staticmethod
    def _sanitize_prefs(prefs):
        p = prefs if isinstance(prefs, dict) else {}
        out = dict(DEFAULT_PREFS)
        try:
            out["sidebarWidth"] = max(200, min(420,
                                              int(p.get("sidebarWidth", 280))))
        except (TypeError, ValueError):
            pass
        out["showFarm"] = bool(p.get("showFarm", True))
        out["showA2a"] = bool(p.get("showA2a", True))
        if p.get("density") in ("normal", "compact"):
            out["density"] = p["density"]
        try:
            out["fontSize"] = max(13.0, min(17.0,
                                            float(p.get("fontSize", 14.5))))
        except (TypeError, ValueError):
            pass
        if p.get("accent") in ("blue", "amber", "cyan", "purple"):
            out["accent"] = p["accent"]
        return out

    @classmethod
    def _sanitize_ui_state(cls, excluded, collapsed, prefs=None,
                           last_conversation=None, draft=None):
        clean_excluded = []
        if isinstance(excluded, list):
            seen = set()
            for item in excluded[:300]:
                if not isinstance(item, str):
                    continue
                title = item.strip()[:200]
                if title and title not in seen:
                    seen.add(title)
                    clean_excluded.append(title)
        col = collapsed if isinstance(collapsed, dict) else {}
        return {
            "excluded": clean_excluded,
            "collapsed": {
                "farm": bool(col.get("farm", False)),
                "a2a": bool(col.get("a2a", False)),
            },
            "prefs": cls._sanitize_prefs(prefs),
            "lastConversation": str(last_conversation or "").strip()[:200],
            # rascunho do composer (texto, teto 20k; imagem nao persiste)
            "draft": str(draft or "")[:20000],
        }

    def _load_ui_state(self):
        """Carrega ui-state.json (exclusões, cards minimizados e
        preferências). Ausente/corrompido é ignorado sem quebrar."""
        try:
            raw = ler_json_limitado(UI_STATE_PATH, UI_STATE_MAX_BYTES)
        except FileNotFoundError:
            return
        except Exception as exc:  # noqa: BLE001
            log(f"estado UI ilegivel (ignorado): {exc}")
            return
        if not isinstance(raw, dict):
            return
        self._ui_state = self._sanitize_ui_state(
            raw.get("excluded"), raw.get("collapsed"), raw.get("prefs"),
            raw.get("lastConversation"), raw.get("draft"))
        self._ui_state_loaded = True
        c = self._ui_state["collapsed"]
        log(f"estado UI carregado: {len(self._ui_state['excluded'])} "
            f"conversa(s) oculta(s), farm={'min' if c['farm'] else 'exp'}, "
            f"a2a={'min' if c['a2a'] else 'exp'}, "
            f"prefs={self._ui_state['prefs']}")

    def _save_ui_state(self, excluded, collapsed, prefs=None,
                       last_conversation=None, draft=None):
        if prefs is None:
            prefs = self._ui_state.get("prefs")
        if last_conversation is None:
            last_conversation = self._ui_state.get("lastConversation")
        if draft is None:
            draft = self._ui_state.get("draft")
        state = self._sanitize_ui_state(excluded, collapsed, prefs,
                                        last_conversation, draft)
        if state == self._ui_state and self._ui_state_loaded:
            return  # sem spam de log/disco quando nada muda
        self._ui_state = state
        self._ui_state_loaded = True
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = UI_STATE_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, UI_STATE_PATH)
            try:
                os.chmod(UI_STATE_PATH, 0o600)
            except OSError:
                pass
        except Exception as exc:  # noqa: BLE001
            log(f"falha ao salvar estado UI: {exc}")
            return
        log(f"estado UI salvo: prefs={state['prefs']} collapsed={state['collapsed']} "
            f"rascunho={len(state.get('draft') or '')} chars")

    def _push_ui_state(self):
        self._ui_js(
            "window.setUiState && window.setUiState("
            f"{json.dumps(self._ui_state, ensure_ascii=False)})")

    # --------------------------------------------------------------- ponte
    def _eval(self, webview, js, callback=None):
        def done(wv, res):
            try:
                value = wv.evaluate_javascript_finish(res)
            except Exception as exc:  # noqa: BLE001
                log(f"evaluate_javascript_finish falhou: {exc}")
                if callback:
                    callback('{"done":true,"ok":false,'
                             '"error":"eval-falhou","state":"error"}')
                return
            if value is None:
                log("evaluate_javascript retornou None")
                if callback:
                    callback('{"done":true,"ok":false,'
                             '"error":"eval-vazio","state":"error"}')
                return
            try:
                raw = value.to_string()
            except Exception as exc:  # noqa: BLE001
                log(f"resultado JS ilegivel: {exc}")
                return
            if callback:
                callback(raw)
        try:
            webview.evaluate_javascript(
                js, -1, None, None, None, done)
        except Exception as exc:  # noqa: BLE001
            log(f"evaluate_javascript falhou: {exc}")

    def _norm_text(self, s):
        return norm_text(s)

    def _set_typing_ui(self, on):
        on = bool(on)
        if on == self._typing:
            return
        self._typing = on
        if on:
            self._typing_shown_since = time.time()
        else:
            self._typing_shown_since = 0.0
        log(f"digitando: {'on' if on else 'off'}")
        self._ui_js("window.setTyping && "
                    f"window.setTyping({json.dumps(on)})")

    def _send_ack(self, send_id, ok, error, text, has_image):
        self._ui_js(
            "window.onSendAck && window.onSendAck("
            f"{json.dumps(send_id)}, {json.dumps(bool(ok))}, "
            f"{json.dumps(error or '', ensure_ascii=False)}, "
            f"{json.dumps(text, ensure_ascii=False)}, "
            f"{json.dumps(bool(has_image))})")

    def _send_to_muse(self, text, image=None, send_id=None):
        if self._fresh_new and not self._new_confirmed:
            log("envio bloqueado: nova conversa ainda nao confirmada "
                "vazia na pagina real (nao cair na principal)")
            self._send_ack(send_id, False,
                           "nova conversa ainda não confirmou na página "
                           "real — espera uns segundos e tenta de novo",
                           text, bool(image))
            return
        if self._fresh_new:
            self._fresh_sent_text = text or "[imagem]" 
        text = (text or "").strip()
        self._send_seq += 1
        send_id = send_id or f"gtk-{self._send_seq}"
        has_image = isinstance(image, dict) and bool(image.get("dataUrl"))
        if not text and not has_image:
            self._send_ack(send_id, False, "mensagem vazia", text, False)
            return
        if has_image:
            itype = str(image.get("type", ""))
            data_url = str(image.get("dataUrl", ""))
            if itype not in IMAGE_TYPES or not data_url.startswith(
                    "data:image/"):
                self._send_ack(send_id, False,
                               "formato de imagem não suportado",
                               text, True)
                return
            if len(data_url) > IMAGE_MAX_B64:
                self._send_ack(send_id, False,
                               "imagem grande demais (máx. ~5 MB)",
                               text, True)
                return
            image = {"name": str(image.get("name", "imagem.png"))[:120],
                     "type": itype, "dataUrl": data_url}
        else:
            image = None
        if not self._web_load_finished or self._bridge_state != "ready":
            # causa classica do "nao da pra enviar": pagina recarregando
            # (inicio/debug) e o texto sumia. Agora: falha honesta e a
            # UI mantem texto+imagem no composer pra tentar de novo.
            log(f"envio recusado: ponte nao pronta "
                f"(estado={self._bridge_state}, "
                f"load_finished={self._web_load_finished})")
            self._send_ack(send_id, False,
                           "ponte ainda conectando — texto mantido, "
                           "tenta de novo em instantes", text, has_image)
            return
        # E34 duplicada: baseline ANTES de enviar. Capturar no finish
        # incluia a real ja extraida por poll rapido -> eco nunca
        # reconciliava e duplicava ao lado da extraida por 30s.
        eco_base = eco_baseline(self._last_messages, text)
        log(f"enviando {len(text)} chars"
            f"{' + imagem ' + image['name'] if image else ''} "
            f"para o composer escondido (id={send_id})")
        js = (JS_SEND.replace("__SEND_ID__", json.dumps(send_id))
              .replace("__TEXT__", json.dumps(text))
              .replace("__IMAGE__", json.dumps(image)))

        def finish(ok, via, error):
            log(f"resultado do envio id={send_id}: ok={ok} via={via!r} "
                f"erro={error!r}")
            if ok:
                now = time.time()
                # eco fonte unica: este pending no merged. A UI nao
                # appenda mais no ack (2 fontes = duplicada).
                display = text
                if has_image:
                    display = (display + "\n" if display else "") \
                        + "[imagem anexada]"
                self._pending.append({
                    "text": display, "match": text,
                    "has_image": has_image, "ts": now, **eco_base,
                })
                self._awaiting = True
                self._await_until = now + AWAIT_TIMEOUT
                self._await_asst_count = eco_base["assistant_count"]
                self._await_last_asst = next(
                    (m.get("text", "") for m in reversed(self._last_messages)
                     if m.get("role") == "hella"), "")
                self._set_typing_ui(True)
                self._schedule_poll(60)  # eco aparece ja, sem append UI
            self._send_ack(send_id, ok, error, text, has_image)

        def check(attempt):
            def got(raw):
                try:
                    st = json.loads(raw)
                except Exception:  # noqa: BLE001
                    st = {}
                if st.get("done"):
                    finish(bool(st.get("ok")), st.get("via", ""),
                           st.get("error", ""))
                elif attempt < 12:
                    GLib.timeout_add(150, lambda: check(attempt + 1) or False)
                else:
                    finish(False, "", "sem confirmação da página")
            self._eval(self.web, JS_SEND_CHECK, got)

        def done(raw):
            try:
                scheduled = json.loads(raw).get("ok")
            except Exception:  # noqa: BLE001
                scheduled = False
            if not scheduled:
                finish(False, "", "não consegui falar com a página")
                return
            GLib.timeout_add(300, lambda: check(0) or False)

        self._eval(self.web, js, done)

    def _voice_js(self, action, callback):
        js = JS_VOICE.replace("__ACTION__", json.dumps(action))
        self._eval(self.web, js, callback)

    def _set_voice_ui(self, state, detail=""):
        self._ui_js("window.setVoiceState && window.setVoiceState("
                    f"{json.dumps(state)}, "
                    f"{json.dumps(detail, ensure_ascii=False)})")

    def _voice_call(self):
        """Tenta ligacao REAL dentro do app (webrtcbin instalado).
        Monitora o estado na pagina e reporta erro exato se falhar."""
        if not self._web_load_finished or self._bridge_state != "ready":
            log("voz: ponte nao pronta, chamada nao tentada")
            self._set_voice_ui("error", "ponte ainda conectando")
            return
        log("voz: tentando chamada dentro do app")

        def clicked(raw):
            log(f"voz: clique Ligar -> {raw[:300]}")
            try:
                ok = json.loads(raw).get("ok")
            except Exception:  # noqa: BLE001
                ok = False
            if not ok:
                self._set_voice_ui("error", "botão Ligar não encontrado")
                return
            self._voice_watch(0)

        self._voice_js("call", clicked)

    def _voice_watch(self, attempt):
        def got(raw):
            log(f"voz: estado #{attempt} {raw[:400]}")
            try:
                data = json.loads(raw)
            except Exception:  # noqa: BLE001
                data = {}
            hits = " | ".join(data.get("hits") or [])
            buttons = " | ".join(data.get("buttons") or [])
            # erro pode vir no rotulo do botao Ligar ("Ultimo erro: ...")
            if re_search_error(hits + " " + buttons):
                self._set_voice_ui("error", (hits + " " + buttons)[:200])
                return
            # conectada SO com botao de encerrar visivel (texto da
            # conversa ja deu falso positivo com "falando")
            if re.search(r"encerrar|desligar|end call", buttons, re.I):
                log("voz: chamada conectada dentro do app")
                self._set_voice_ui("connected")
                return
            if attempt < 10:
                GLib.timeout_add(
                    2000, lambda: self._voice_watch(attempt + 1) or False)
            else:
                self._set_voice_ui(
                    "error", "sem confirmação de conexão em 20s")
        self._voice_js("state", got)

    def _voice_end(self):
        def done(raw):
            log(f"voz: encerrar -> {raw[:300]}")
            self._set_voice_ui("idle")
        self._voice_js("end", done)

    def _check_command(self):
        """Canal de comando local: a CLI (hella.py --send/--sidebar/
        --voice-test) grava comando.json e o app aberto executa."""
        try:
            if os.path.exists(COMMAND_PATH):
                try:
                    cmd = ler_json_limitado(COMMAND_PATH,
                                            COMMAND_MAX_BYTES)
                    if not isinstance(cmd, dict):
                        raise ValueError("comando nao e um objeto JSON")
                except Exception as exc:  # noqa: BLE001
                    # Invalido/gigante sai da fila: sem isto o poll de
                    # 1,5s relia o arquivo inteiro pra sempre (rodada 41).
                    log(f"comando local invalido (descartado): {exc}")
                    os.unlink(COMMAND_PATH)
                    return True
                os.unlink(COMMAND_PATH)
                log(f"comando local: {sorted(cmd.keys())}")
                if "sidebar" in cmd:
                    prefs = dict(self._ui_state.get("prefs")
                                 or DEFAULT_PREFS)
                    prefs["sidebarWidth"] = max(
                        200, min(420, int(cmd["sidebar"])))
                    self._save_ui_state(self._ui_state.get("excluded"),
                                        self._ui_state.get("collapsed"),
                                        prefs)
                    self._push_ui_state()
                elif cmd.get("reload-ui"):
                    log("recarregando so a UI HTML (janela nao fecha)")
                    # UI nova nasce vazia: sem zerar os caches
                    # anti-re-render, sidebar/título/status nunca
                    # voltam (bug provado em print 2026-12-21).
                    self._last_messages_json = None
                    self._last_threads_json = None
                    self._last_status_json = None
                    self._last_agents_json = None
                    self._health_warn = None
                    self._bridge_state = None
                    self.ui.reload_bypass_cache()
                elif cmd.get("open-thread"):
                    self._open_thread(str(cmd["open-thread"]))
                elif cmd.get("notify-test"):
                    self._notify_desktop(
                        "Hella", "Teste de notificação de missão (missão 7)")
                elif cmd.get("palette-test"):
                    self._ui_js("window.openCommandPalette && "
                                "window.openCommandPalette()")
                elif cmd.get("new-test"):
                    self._new_conversation()
                elif cmd.get("probe-buttons"):
                    self._eval(self.web, JS_PROBE_BUTTONS,
                               lambda raw: log(
                                   f"sonda botoes: {str(raw)[:1800]}"))
                elif cmd.get("paste-test"):
                    self._paste_image_from_clipboard("comando-teste")
                elif cmd.get("composer-send"):
                    self._ui_js("window.__hellaSendFromComposer && "
                                "window.__hellaSendFromComposer()")
                elif cmd.get("voice-test"):
                    self._voice_call()
                elif cmd.get("voice-end"):
                    self._voice_end()
                elif "send" in cmd:
                    self._send_to_muse(str(cmd.get("send", "")),
                                       image=cmd.get("image"),
                                       send_id="cli")
        except Exception as exc:  # noqa: BLE001
            log(f"comando local falhou: {exc}")
        return True

    def _open_thread(self, title):
        title = title.strip()
        if not title:
            return
        self._fresh_new = False
        self._new_confirmed = False
        self._fresh_sent_text = "" 
        log(f"abrindo conversa {title!r}")
        self._pending = []
        self._awaiting = False
        self._set_typing_ui(False)
        js = JS_OPEN_THREAD.replace("__TITLE__", json.dumps(title))

        def done(raw):
            log(f"resultado abrir conversa: {raw}")
            self._last_messages_json = None
            self._last_conv_title = None
            self._last_threads_json = None

        self._eval(self.web, js, done)
        self._schedule_poll(700)

    def _schedule_poll(self, delay_ms):
        """UM timer de poll por vez. Antes, _poll_bridge retornava True
        e cada timeout 'único' de 600/800ms virava um poller permanente
        (3-4 polls/s, re-render e log spam)."""
        if self._poll_timer is not None:
            GLib.source_remove(self._poll_timer)
        self._poll_timer = GLib.timeout_add(delay_ms, self._poll_bridge)

    def _poll_bridge(self):
        self._poll_timer = None
        if not MODO_FALSO:
            return False
        if not self._web_load_finished:
            if not self._poll_wait_logged:
                self._poll_wait_logged = True
                log(f"poll aguardando load-changed FINISHED "
                    f"(uri={self.web.get_uri()!r})")
            self._schedule_poll(1500)
            return False
        self._poll_wait_logged = False
        self._poll_count += 1
        self._eval(self.web, JS_POLL, self._on_poll_result)
        self._schedule_poll(20000)  # watchdog; resultado/mutação reagenda antes
        return False

    def _set_bridge_warning(self, text):
        """Aviso discreto na UI se a extração do Muse quebrar (deduplicado)."""
        text = text or ""
        if text == self._health_warn:
            return
        self._health_warn = text
        if text:
            log(f"saude da ponte: aviso exibido ({text[:60]!r})")
        else:
            log("saude da ponte: normal")
        self._ui_js(
            "window.setBridgeHealth && window.setBridgeHealth("
            f"{json.dumps(not text)}, {json.dumps(text, ensure_ascii=False)})")

    def _on_poll_result(self, raw):
        try:
            data = json.loads(raw)
        except Exception:  # noqa: BLE001
            log(f"poll ilegivel: {raw[:200]}")
            return
        if isinstance(data.get("pollMs"), (int, float)):
            self._last_poll_ms = int(data["pollMs"])
        state = data.get("state", "error")
        if state != self._bridge_state:
            log(f"ponte: {self._bridge_state} -> {state} "
                f"(url={data.get('url', '')!r} "
                f"titulo={data.get('title', '')!r} "
                f"readyState={data.get('ready', '')})")
            if state == "error":
                log(f"erro JS no poll: {data.get('error', '')}")
            elif state in ("loading", "login"):
                log(f"pagina: body={data.get('body', '')[:220]!r}")
            self._bridge_state = state
            if state == "login":
                self._set_login_mode(True)
            elif state == "ready" and self._login_mode:
                self._set_login_mode(False)
            labels = {"ready": "conectada", "login": "login necessário",
                      "loading": "conectando…", "error": "ponte com erro"}
            self._ui_js(
                "window.setBridgeState && window.setBridgeState("
                f"{json.dumps(state)}, {json.dumps(labels.get(state, state))})")
        if state == "error":
            self._set_bridge_warning(
                "Ponte com erro ao ler a conversa (veja fake.log). "
                "O botão de debug do cabeçalho mostra a conversa real.")
        elif state != "ready":
            self._extract_warn_count = 0
            self._set_bridge_warning("")
        if state != "ready":
            self._set_transport(state if state in ("login", "error")
                                else "loading")
            self._awaiting = False
            self._set_typing_ui(False)
            self._schedule_poll(3000 if self._window_active else 20000)
            return
        if not self._probe_done:
            self._probe_done = True
            self._eval(self.web, JS_PROBE_ATTACH,
                       lambda raw: log(f"sonda anexo: {raw[:400]}"))
        messages = []
        for m in data.get("messages", []) or []:
            if not isinstance(m, dict):
                continue
            role = m.get("role")
            text = str(m.get("text", "") or "").strip()
            links = [x for x in (m.get("links") or [])
                     if isinstance(x, dict)][:6]
            images = [x for x in (m.get("images") or [])
                      if isinstance(x, dict)][:4]
            real_only = int(m.get("realOnly") or 0)
            if role in ("user", "hella") and (text or links or images
                                              or real_only):
                messages.append({"role": role, "text": text,
                                 "links": links, "images": images,
                                 "realOnly": real_only})

        # Alarme Q1 'ponte degradada: X' por probe (bridge_health.py):
        # fecha o ponto cego da condição antiga (rawItems>0 e msgs==0),
        # que nunca disparava se o seletor de item fosse renomeado —
        # rawItems e mensagens zeravam juntos, em silêncio. Agora cada
        # probe ausente por 3 ciclos em ready degrada, com 1 log por
        # episódio e banner nomeando o probe. Sem notificação desktop
        # por ora (pergunta 4 da auditoria sem resposta = só banner).
        if self._fresh_new and not self._fresh_sent_text:
            data = dict(data)
            probes = dict(data.get("probes") or {})
            probes["emptyConversation"] = True
            data["probes"] = probes
        _degradados, eventos = self._ponte.ciclo(data)
        for evento in eventos:
            log(evento)
        self._set_bridge_warning(self._ponte.texto_banner())

        # Estado fresco (nova conversa): a principal NUNCA volta pra
        # tela. So confirma quando o poll ve a conversa vazia de
        # verdade; depois do envio, so aceita quando a mensagem
        # enviada aparece (conversa nova real criada).
        if self._fresh_new:
            if not self._fresh_sent_text:
                if not messages:
                    if not self._new_confirmed:
                        self._new_confirmed = True
                        log("nova conversa confirmada vazia na pagina "
                            f"real (url={data.get('url', '')!r})")
                        self._ui_js(
                            "window.setSendNotice && "
                            "window.setSendNotice("
                            "'Nova conversa — manda a primeira mensagem.',"
                            " 'ok')")
                messages = []
                data = dict(data)
                data["conversationTitle"] = ""
                data["actions"] = []
                data["threads"] = [
                    dict(t, current=False)
                    for t in (data.get("threads") or [])
                    if isinstance(t, dict)]
            else:
                want = self._norm_text(self._fresh_sent_text)
                found = any(
                    m.get("role") == "user"
                    and self._norm_text(m.get("text")) == want
                    for m in messages)
                title_now = str(data.get("conversationTitle") or "")
                if found and title_now != "Conversa principal":
                    self._fresh_new = False
                    self._new_confirmed = False
                    log("nova conversa real criada: "
                        f"titulo={title_now!r} url={data.get('url', '')!r}")
                    self._fresh_sent_text = ""
                else:
                    # ainda criando: mostra so o eco local (pending)
                    messages = []
                    data = dict(data)
                    data["conversationTitle"] = ""
                    data["actions"] = []

        # Reconcilia eco local com a extração real (dedup_eco.py,
        # teste-dedup-eco.py): baseline pre-envio, eco fonte unica,
        # nao expira se assistente ja respondeu (extracao atrasada).
        remaining, expired, merged = eco_reconcile(
            messages, self._pending, time.time())
        if expired:
            log(f"eco local expirado: {expired} mensagem(ns) sem confirmacao "
                f"da conversa apos {PENDING_TTL}s")
            self._ui_js(
                "window.setSendNotice && window.setSendNotice("
                f"{json.dumps(f'Envio não confirmado em {PENDING_TTL}s — eco local removido da tela.')}, 'err')")
            if not remaining:
                self._awaiting = False
        self._pending = remaining
        self._last_messages = messages

        if merged:
            self._first_extract_done = True
        encoded = json.dumps(merged, ensure_ascii=False)
        changed = encoded != self._last_messages_json
        if not merged and not self._first_extract_done \
                and not self._fresh_new:
            changed = False  # arranque: nao pisca tela vazia
        if changed:
            self._last_messages_json = encoded
            # log so quando a contagem muda (streaming nao spamma mais)
            sig = (len(merged), len(self._pending))
            if sig != self._last_msg_sig:
                self._last_msg_sig = sig
                n_user = sum(1 for m in merged if m["role"] == "user")
                log(f"mensagens na UI: {len(merged)} "
                    f"(user={n_user}, hella={len(merged)-n_user}, "
                    f"pendentes={len(self._pending)})")
            self._ui_js("window.setMessages && "
                        f"window.setMessages({encoded})")

        # opcoes/aprovacoes reais -> barra de acoes na UI; aprovacao
        # nova notifica no desktop (1x por conjunto de rotulos).
        actions = [a for a in (data.get("actions") or [])
                   if isinstance(a, dict) and a.get("label")][:12]
        actions_enc = json.dumps(actions, ensure_ascii=False)
        if actions_enc != self._last_actions_json:
            self._last_actions_json = actions_enc
            if actions:
                log(f"ações reais na UI: "
                    f"{[(a.get('kind'), a.get('label')) for a in actions]}")
            self._ui_js("window.setRealActions && "
                        f"window.setRealActions({actions_enc})")
            approvals = sorted(a["label"] for a in actions
                               if a.get("kind") == "approval")
            sig = "|".join(approvals)
            if approvals and sig != self._notified_approval:
                self._notified_approval = sig
                self._notify_desktop(
                    "Hella — aprovação aguardando",
                    " / ".join(approvals)[:140])
            elif not approvals:
                self._notified_approval = ""
        # ditado: texto que a conversa real transcreveu volta pro composer
        if self._dictating:
            dictated = str(data.get("composerTextValue") or "")
            if dictated.strip():
                self._ui_js("window.setDictatedText && "
                            "window.setDictatedText("
                            f"{json.dumps(dictated, ensure_ascii=False)})")

        conv_title = str(data.get("conversationTitle") or "").strip()
        if conv_title and conv_title != self._last_conv_title:
            self._last_conv_title = conv_title
            log(f"conversa atual: {conv_title!r}")
            self._ui_js(
                "window.setConversationTitle && "
                "window.setConversationTitle("
                f"{json.dumps(conv_title, ensure_ascii=False)})")

        threads = data.get("threads") or []
        if conv_title and self._restore_done:
            if conv_title != self._ui_state.get("lastConversation"):
                self._save_ui_state(
                    self._ui_state.get("excluded"),
                    self._ui_state.get("collapsed"),
                    last_conversation=conv_title)
        if not self._restore_done and threads:
            self._restore_done = True
            last = (self._ui_state.get("lastConversation") or "").strip()
            titles = [str(t.get("title", "")) for t in threads
                      if isinstance(t, dict)]
            if last and last != conv_title and last in titles:
                log(f"restaurando ultima conversa: {last!r}")
                self._open_thread(last)
            elif last and last not in titles:
                log(f"ultima conversa {last!r} nao existe mais; "
                    f"fica na atual {conv_title!r}")
            elif last:
                log(f"ultima conversa ja e a atual: {last!r}")
        threads_enc = json.dumps(threads, ensure_ascii=False)
        if threads and threads_enc != self._last_threads_json:
            self._last_threads_json = threads_enc
            log(f"conversas na sidebar: {len(threads)}")
            self._ui_js("window.setThreads && "
                        f"window.setThreads({threads_enc})")

        # "digitando": sinal real da página OU espera curta após envio,
        # sempre com timeout (60s espera, 180s teto absoluto).
        now = time.time()
        page_typing = bool(data.get("typing"))
        asst_count = sum(
            1 for m in messages if m.get("role") == "hella")
        last_asst = next(
            (m.get("text", "") for m in reversed(messages)
             if m.get("role") == "hella"), "")
        if self._awaiting:
            if (asst_count > self._await_asst_count
                    or (asst_count > 0
                        and last_asst != self._await_last_asst)):
                self._awaiting = False
            elif now > self._await_until:
                self._awaiting = False
                log("digitando: timeout aguardando resposta")
        show_typing = bool(page_typing or self._awaiting)
        if (show_typing and self._typing_shown_since
                and now - self._typing_shown_since > TYPING_MAX):
            log("digitando: timeout de seguranca")
            self._awaiting = False
            show_typing = False
            self._typing_shown_since = 0.0
        self._set_typing_ui(show_typing)
        # Evento primeiro (MutationObserver), polling só fallback lento:
        # streaming mantém ritmo curto; idle 15s ativo / 45s inativo.
        if not self._window_active:
            self._set_transport("suspended")
            self._schedule_poll(45000)
        elif show_typing or self._awaiting:
            self._set_transport("streaming")
            self._poll_idle = 0
            self._schedule_poll(700)
        elif changed:
            self._set_transport("idle")
            self._poll_idle = 0
            self._schedule_poll(2500)
        else:
            self._set_transport("idle")
            self._poll_idle += 1
            self._schedule_poll(15000 if self._observer_ok else 4000)

    def _ui_js(self, js):
        try:
            self.ui.evaluate_javascript(js, -1, None, None, None, None)
        except Exception as exc:  # noqa: BLE001
            log(f"JS na UI falsa falhou: {exc}")

    # ---------------------------------------------------------- status farm
    def _schedule(self, attr, delay, fn):
        """Reagenda cancelando o timer anterior: uma cadeia só, sempre
        (cadeia duplicada era metade do bug de 2026-12-28)."""
        tid = getattr(self, attr, None)
        if tid:
            try:
                GLib.source_remove(tid)
            except Exception:  # noqa: BLE001 - timer ja disparou
                pass
        if delay <= 0:
            setattr(self, attr, GLib.timeout_add(50, fn))
        else:
            setattr(self, attr, GLib.timeout_add_seconds(delay, fn))

    def _refresh_status(self):
        seq = self._farm_gate.begin()
        if seq is None:
            return False  # ja voando: pending coalescido, apply recoleta

        def work():
            try:
                env = dict(os.environ)
                env.setdefault("XDG_RUNTIME_DIR", "/run/user/1000")
                env.setdefault("WAYLAND_DISPLAY", "wayland-0")
                # rodada 52: teto de saida (status/free reais <1 KiB)
                out = executar_limitado(
                    ["waydroid", "status"], 64 * 1024, 10, env=env,
                    modo="cabeca").stdout.decode("utf-8", "replace")
                frozen = "FROZEN" in out
                running = "RUNNING" in out and not frozen
                mem = executar_limitado(
                    ["free", "-m"], 64 * 1024, 5, modo="cabeca"
                ).stdout.decode("utf-8", "replace").splitlines()[1].split()
                total, used, avail = int(mem[1]), int(mem[2]), int(mem[6])
                payload = {
                    "state": "on" if running else ("frozen" if frozen else "off"),
                    "title": ("Farm rodando" if running else
                              "Farm congelado" if frozen else "Android parado"),
                    "line": ("Android ativo, app AFK no grind" if running else
                             "janela do Android fechada pausou o farm" if frozen
                             else "sessão não iniciada"),
                    "ramFrac": round(used / total, 3) if total else 0,
                    "ramText": (f"RAM {used/1024:.1f} / {total/1024:.1f} GiB"
                                f" · {avail/1024:.1f} livre"),
                    "collectedAt": time.time(), "stale": False,
                }
            except Exception as exc:  # noqa: BLE001
                payload = dict(self._last_status_payload or
                               {"state": "off", "title": "Status indisponível",
                                "line": str(exc)[:60], "ramFrac": 0,
                                "ramText": "", "collectedAt": time.time()})
                payload["stale"] = True
            GLib.idle_add(self._apply_status, payload, seq)

        threading.Thread(target=work, daemon=True).start()
        return False  # one-shot: _apply_status reagenda no finally

    def _apply_status(self, payload, seq=None):
        try:
            if seq is not None and seq <= self._farm_gate.applied:
                return False  # resultado velho: descarta
            payload = dict(payload or {})
            payload.setdefault("collectedAt", time.time())
            payload["nextDelaySec"] = 10 if self._window_active else 30
            self._last_status_payload = payload
            # hash sem collectedAt/nextDelay: frescor vai por canal leve,
            # render so quando o conteudo muda de verdade
            core = {k: v for k, v in payload.items()
                    if k not in ("collectedAt", "nextDelaySec")}
            enc = json.dumps(core, ensure_ascii=False)
            if enc != self._last_status_json:
                self._ui_js("window.setFarmStatus && window.setFarmStatus("
                            + json.dumps(payload, ensure_ascii=False) + ")")
                # hash so DEPOIS do envio sem excecao (antes suprimia)
                self._last_status_json = enc
            else:
                self._ui_js("window.setFarmFreshness && "
                            "window.setFarmFreshness(%r, %r)"
                            % (payload["collectedAt"],
                               payload["nextDelaySec"]))
        except Exception as exc:  # noqa: BLE001
            self._last_status_json = None  # proximo poll reenvia
            log(f"apply status falhou (reagenda mesmo assim): {exc}")
        finally:
            acao = self._farm_gate.finish(seq)
            self._schedule("_farm_timer",
                           0 if acao == "again"
                           else (10 if self._window_active else 30),
                           self._refresh_status)
        return False

    # ------------------------------------------------------ painel agentes
    def _refresh_agents(self):
        """Coleta status real do A2A local, missões e relatórios em thread
        separada (nunca bloqueia a UI; o token só é lido para o header).
        Single-flight: chamada com coleta voando vira 1 pending."""
        seq = self._agents_gate.begin()
        if seq is None:
            return False

        def work():
            try:
                payload = self._collect_agents()
            except Exception as exc:  # noqa: BLE001
                # excecao nao mata a cadeia: payload stale/offline honesto
                payload = dict(self._last_agents_payload or {})
                payload.setdefault("a2a", {"online": False,
                                           "bind": "127.0.0.1:8317",
                                           "busy": False, "queued": 0,
                                           "last_task": None})
                payload["a2a"] = dict(payload["a2a"], online=False)
                payload.setdefault("collectedAt", time.time())
                payload["stale"] = True
                payload.setdefault("workerState", "desconhecido")
                log(f"coleta agentes falhou (stale/offline): {exc}")
            GLib.idle_add(self._apply_agents, payload, seq)

        threading.Thread(target=work, daemon=True).start()
        return False  # one-shot: _apply_agents reagenda no finally

    def _collect_agents(self):
        payload = {
            "a2a": {"online": False, "bind": "127.0.0.1:8317",
                    "busy": False, "queued": 0, "last_task": None},
            "worker": "OpenCode/DeepSeek (local)",
            "workerState": "desconhecido",
            "workerDetail": ("opencode run sem shell, cwd do app; modelo "
                             "conforme config local do OpenCode"),
            "missions": [],
            "reports": [],
            "workerInfo": None,
            "tasks": [],
            "collectedAt": time.time(),
            "stale": False,
        }
        health = None
        token = ""
        opener = None
        try:
            _tok_raw = ler_arquivo_limitado(A2A_TOKEN_PATH,
                                            A2A_TOKEN_MAX_BYTES)
            token = (_tok_raw.decode("utf-8", "ignore").strip()
                     if _tok_raw else "")
            if token:
                req = urllib.request.Request(
                    A2A_HEALTH_URL,
                    headers={"Authorization": "Bearer " + token,
                             "Accept": "application/json"})
                # ProxyHandler vazio: nunca manda o Bearer via proxy.
                opener = urllib.request.build_opener(
                    urllib.request.ProxyHandler({}))
                with opener.open(req, timeout=1.5) as resp:
                    health = json.loads(ler_stream_limitado(
                        resp, A2A_HEALTH_MAX_BYTES).decode("utf-8"))
        except Exception:  # noqa: BLE001
            health = None  # nunca logar token nem detalhes da requisição
        if isinstance(health, dict) and health.get("status") in ("ok", "degraded"):
            a2a = payload["a2a"]
            a2a["online"] = True
            a2a["busy"] = bool(health.get("busy"))
            a2a["queued"] = int(health.get("queued") or 0)
            a2a["active"] = int(health.get("active") or 0)
            a2a["bind"] = str(health.get("bind") or a2a["bind"])
            a2a["current"] = health.get("currentTask")
            a2a["queue"] = health.get("queue")
            if isinstance(health.get("worker"), dict):
                payload["workerInfo"] = health["worker"]
            lt = health.get("last_task")
            if isinstance(lt, dict):
                a2a["last_task"] = {
                    "id": str(lt.get("id") or ""),
                    "state": str(lt.get("state") or ""),
                    "updated": str(lt.get("updated") or ""),
                }
            # ListTasks condicional: so paga a 2a requisicao quando
            # busy/fila, a ultima tarefa mudou, ou o cache passou de
            # 30s. Falha mantem a timeline em cache, nao apaga.
            cache = self._agents_tasks_cache
            cur = a2a.get("current") or {}
            key = (a2a["busy"], a2a["queued"],
                   (a2a["last_task"] or {}).get("id"),
                   (a2a["last_task"] or {}).get("state"),
                   (a2a["last_task"] or {}).get("updated"),
                   cur.get("id"))
            precisa = (a2a["busy"] or a2a["queued"] or key != cache["key"]
                       or time.time() - cache["at"] >= 30)
            if precisa and token and opener is not None:
                try:
                    body = json.dumps({
                        "jsonrpc": "2.0", "id": "painel",
                        "method": "ListTasks", "params": {"limit": 5},
                    }).encode("utf-8")
                    req2 = urllib.request.Request(
                        A2A_HEALTH_URL.replace("/health", "/a2a"), data=body,
                        headers={"Authorization": "Bearer " + token,
                                 "Content-Type": "application/json"})
                    with opener.open(req2, timeout=1.5) as resp:
                        result = json.loads(ler_stream_limitado(
                            resp, A2A_LIST_MAX_BYTES).decode("utf-8"))
                    tasks = (result.get("result") or {}).get("tasks") or []
                    cache["tasks"] = [{
                        "id": str(t.get("id") or "")[:8],
                        "state": (t.get("status") or {}).get("state"),
                        "skill": (t.get("metadata") or {}).get("skill"),
                        "durationSec": (t.get("metadata") or {}).get(
                            "durationSec"),
                        "errorKind": (t.get("metadata") or {}).get(
                            "errorKind"),
                        "diff": (t.get("metadata") or {}).get("diff"),
                        "toolCards": (t.get("metadata") or {}).get(
                            "toolCards") or [],
                    } for t in tasks]
                    cache["at"] = time.time()
                    cache["key"] = key
                except Exception:  # noqa: BLE001
                    pass  # timeline em cache segue valendo
            payload["tasks"] = cache["tasks"]
        # Trabalhador: confia no workerInfo do servidor (quota com TTL
        # la). Re-derivar "limited" do log aqui, sem TTL, era o
        # deadlock de 2026-12-28 (log de 21/12 = sem token pra sempre).
        wi = payload.get("workerInfo") or {}
        quota = wi.get("quota") or {}
        if wi.get("model"):
            payload["workerDetail"] = (
                f"modelo {wi['model']} "
                f"(fonte: {wi.get('modelSource') or '?'}) · "
                f"{wi.get('rotation') or ''}")
        if quota.get("state") == "limited" or wi.get("state") == "limited":
            payload["workerState"] = "sem token/limite"
            payload["worker"] = "OpenCode sem token (limite) — Hella direta"
            payload["workerDetail"] = (
                "OpenCode bateu o limite gratuito (sinal fresco do "
                "servidor); A2A segue online, trabalhador não. "
                + str(quota.get("detail") or ""))
        elif payload["a2a"].get("busy"):
            payload["workerState"] = "trabalhando"
        elif payload["a2a"].get("online"):
            payload["workerState"] = "disponível"
            if quota.get("expired"):
                payload["workerDetail"] = (
                    "sinal de limite antigo expirou: quota desconhecida, "
                    "próxima tarefa é a sonda. "
                    + str(quota.get("detail") or ""))
        else:
            payload["workerState"] = "desconhecido"
        # Missoes/relatorios: cache 30s (listdir/systemctl a cada poll
        # de 2s era custo sem informacao nova).
        now = time.time()
        at, missions = self._agents_missions_cache
        if now - at >= 30 or payload["a2a"].get("busy"):
            env = dict(os.environ)
            env.setdefault("XDG_RUNTIME_DIR", "/run/user/1000")
            try:
                out = executar_limitado(
                    ["systemctl", "--user", "list-units", "opencode-hella*",
                     "--all", "--no-legend", "--plain", "--no-pager"],
                    256 * 1024, 3, env=env, modo="cabeca",
                ).stdout.decode("utf-8", "replace")
                missions = []
                for line in out.splitlines():
                    parts = line.split(None, 4)
                    if len(parts) < 4:
                        continue
                    unit = parts[0].replace(".service", "")
                    active, sub = parts[2], parts[3]
                    state = sub if active == "active" else active
                    missions.append({"name": unit, "state": state})
                missions = missions[:3]
                self._agents_missions_cache = (now, missions)
            except Exception:  # noqa: BLE001
                missions = missions or []
        payload["missions"] = missions
        at, reports = self._agents_reports_cache
        if now - at >= 30:
            try:
                found = []
                for name in os.listdir(DATA_DIR):
                    if name.startswith("RELATORIO-") and name.endswith(".md"):
                        path = os.path.join(DATA_DIR, name)
                        try:
                            mtime = os.path.getmtime(path)
                        except OSError:
                            continue
                        found.append((mtime, name))
                found.sort(reverse=True)
                reports = [
                    {"name": name, "age": self._fmt_age(now - mtime)}
                    for mtime, name in found[:2]
                ]
                self._agents_reports_cache = (now, reports)
            except Exception:  # noqa: BLE001
                reports = reports or []
        payload["reports"] = reports
        payload["collectedAt"] = time.time()
        return payload

    @staticmethod
    def _fmt_age(seconds):
        seconds = max(0, int(seconds))
        if seconds < 60:
            return "agora"
        if seconds < 3600:
            return f"há {seconds // 60} min"
        if seconds < 86400:
            return f"há {seconds // 3600} h"
        return f"há {seconds // 86400} d"

    def _apply_agents(self, payload, seq=None):
        delay = 15
        try:
            if seq is not None and seq <= self._agents_gate.applied:
                return False  # resultado velho: descarta (finally reagenda)
            payload = dict(payload or {})
            payload.setdefault("collectedAt", time.time())
            a2a = payload.get("a2a") or {}
            if not self._window_active:
                delay = 30
            elif a2a.get("busy") or a2a.get("queued"):
                delay = 2   # missao real rodando: status vivo
            elif a2a.get("online"):
                delay = 8
            else:
                delay = 15
            payload["nextDelaySec"] = delay
            self._last_agents_payload = payload
            # Notificação desktop ao fim de missão/tarefa (deduplicada).
            try:
                lt = a2a.get("last_task") or {}
                key = (lt.get("id"), lt.get("state"))
                if (lt.get("state") in ("completed", "failed", "canceled")
                        and key != self._last_notified_task
                        and self._last_notified_task is not None):
                    self._notify_desktop(
                        "Missão A2A " + str(lt.get("state")),
                        "Tarefa " + str(lt.get("id") or "")[:8]
                        + " terminou (" + str(lt.get("state")) + ").")
                if lt.get("state"):
                    self._last_notified_task = key
                for m in payload.get("missions") or []:
                    name, st = m.get("name"), m.get("state")
                    prev = self._seen_mission_states.get(name)
                    if prev in ("running", "active") and st in ("failed", "inactive"):
                        self._notify_desktop(
                            "Missão " + str(name) + " terminou",
                            "Estado final: " + str(st)
                            + ". Veja o relatório no painel Agentes.")
                    self._seen_mission_states[name] = st
            except Exception:  # noqa: BLE001
                pass
            sig = (a2a.get("online"), a2a.get("busy"), a2a.get("queued"))
            if sig != self._last_agent_sig:
                self._last_agent_sig = sig
                log(f"agentes: A2A {'online' if a2a.get('online') else 'offline'} "
                    f"(busy={bool(a2a.get('busy'))}, fila={a2a.get('queued', 0)})")
            enc = json.dumps(_core_agents(payload),
                             ensure_ascii=False)
            if enc != self._last_agents_json:
                self._ui_js("window.setAgentStatus && window.setAgentStatus("
                            + json.dumps(payload, ensure_ascii=False) + ")")
                # hash so depois do envio sem excecao
                self._last_agents_json = enc
            else:
                self._ui_js("window.setAgentFreshness && "
                            "window.setAgentFreshness(%r, %r, %r)"
                            % (payload["collectedAt"], delay,
                               bool(payload.get("stale"))))
        except Exception as exc:  # noqa: BLE001
            self._last_agents_json = None  # proximo poll reenvia tudo
            log(f"apply agentes falhou (reagenda mesmo assim): {exc}")
        finally:
            acao = self._agents_gate.finish(seq)
            self._schedule("_agents_timer",
                           0 if acao == "again" else delay,
                           self._refresh_agents)
        return False

class HellaApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.FLAGS_NONE)
        Adw.StyleManager.get_default().set_color_scheme(
            Adw.ColorScheme.FORCE_DARK)

    def do_activate(self):
        win = self.props.active_window or HellaWindow(self)
        win.present()


def cli_command(argv):
    """hella.py --send "texto" [--attach img.png] | --sidebar 340 |
    --voice-test | --voice-end: grava comando.json pro app aberto."""
    cmd = {}
    i = 1
    while i < len(argv):
        arg = argv[i]
        if arg == "--send" and i + 1 < len(argv):
            cmd["send"] = argv[i + 1]
            i += 2
        elif arg == "--attach" and i + 1 < len(argv):
            import base64
            import mimetypes
            path = argv[i + 1]
            # sem teto aqui, imagem gigante virava base64 + comando.json
            # gigante e o app lia tudo pra recusar no envio (rodada 40)
            raw = ler_arquivo_limitado(path, IMAGE_MAX_BYTES)
            if raw is None:
                print(f"--attach: imagem grande demais (max. 5 MB): "
                      f"{path}", file=sys.stderr)
                return 2
            mime = mimetypes.guess_type(path)[0] or "image/png"
            cmd["image"] = {
                "name": os.path.basename(path), "type": mime,
                "dataUrl": f"data:{mime};base64,"
                           + base64.b64encode(raw).decode(),
            }
            i += 2
        elif arg == "--sidebar" and i + 1 < len(argv):
            cmd["sidebar"] = int(argv[i + 1])
            i += 2
        elif arg == "--reload-ui":
            cmd["reload-ui"] = True
            i += 1
        elif arg == "--open-thread" and i + 1 < len(argv):
            cmd["open-thread"] = argv[i + 1]
            i += 2
        elif arg == "--notify-test":
            cmd["notify-test"] = True
            i += 1
        elif arg == "--palette-test":
            cmd["palette-test"] = True
            i += 1
        elif arg == "--new-test":
            cmd["new-test"] = True
            i += 1
        elif arg == "--probe-buttons":
            cmd["probe-buttons"] = True
            i += 1
        elif arg == "--paste-test":
            cmd["paste-test"] = True
            i += 1
        elif arg == "--composer-send":
            cmd["composer-send"] = True
            i += 1
        elif arg == "--voice-test":
            cmd["voice-test"] = True
            i += 1
        elif arg == "--voice-end":
            cmd["voice-end"] = True
            i += 1
        else:
            i += 1
    if not cmd:
        return None
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = COMMAND_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cmd, fh, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, COMMAND_PATH)
    print("comando enviado pro app Hella aberto:", sorted(cmd.keys()))
    return 0


if __name__ == "__main__":
    import sys
    rc = cli_command(sys.argv)
    raise SystemExit(rc if rc is not None else HellaApp().run())
