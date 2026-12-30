#!/usr/bin/env python3
"""Lint de erros repetidos reais (2026-12-21). Cada regra = erro que já
aconteceu. Não duplica: teste-contrato-dom (seletores/alarme),
teste-compact-matriz (compact/matriz), teste-mission-guard
(snapshot/sandbox), validar-card.
Uso: python3 lint-erros.py [arquivos...]  (default: código do app)

PODA POR NÍVEL (passo 5, DeepSeek 2026-12-25, seções 3-4/6):
tier "blocking" SÓ p/ estrutura/estado/ledger/segurança — é o único
que muda status/exit. Tier "advisory" (texto/claim/estilo/UI/perf) é
aviso impresso, nunca bloqueia: regra textual bloqueante ensina o
agente a redigir o texto que passa (Goodhart), não a entregar.
Antes: 45 famílias (E1-E45) / 69 ids, TODOS bloqueantes.
Depois: 12 ids bloqueantes (8 famílias) / 57 ids advisory.
Degradadas e por quê (registro em DEGRADADAS abaixo):
- E36-E41 claim/evidência textual -> advisory (motor do Goodhart;
  quem decide feito é o gate de artefato/ledger, não o texto).
- E45 manifesto visual como prova de "feito" -> advisory (diff prova
  que mudou, não que está certo; serve como evidência, não porteira).
- E1-E4, E6-E11, E13, E16-E34, E35-sem-review-packet: comportamento
  de UI/perf/processo/estilo de código -> advisory (regressão real
  continua visível como AVISO e tem fixture; não trava status).
Mantidas bloqueantes (12 ids): E5 sudoers, E12 segredo em log,
E14 schema/prompt de auditoria, E15 chave literal, E35 pronto sem
verification_gate, E42 brief sem prova_exigida, E43 log do gate,
E44 conferida sem veredito — segurança + estrutura do gate/ledger.

REGRA DE ADMISSÃO (anti-regrowth): regra bloqueante nova SÓ entra com
(1) fixture que falha sem ela, (2) incidente real registrado, e
(3) teto de 12 ids bloqueantes respeitado — se estiver no teto, outra
bloqueante degrada p/ advisory na mesma mudança. Regra nova sem os
três nasce advisory (default de tier_of). Revisão por evento, sem
meta percentual; advisory cuja asserção é idêntica a uma bloqueante
sai (duplicação), as demais ficam como aviso."""
import json, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT = [os.path.join(HERE, f) for f in
           ("hella.py", "a2a_server.py", "ui/full.html",
            "hella-sudo-escopo4.sh")]

TETO_BLOQUEANTES = 12
# id -> motivo (estrutura/estado/ledger/segurança). Teto: 12 ids.
BLOCKING = {
    "E5-sudoers": "segurança: sudoers quebrado/passe livre",
    "E12-segredo-log": "segurança: segredo em log",
    "E14-audit-sem-tipo": "ledger: auditoria sem schema",
    "E14-audit-prompt": "ledger/segurança: prompt vazando p/ log",
    "E15-chave-literal": "segurança: chave literal em config",
    "E35-pronto-sem-prova": "estrutura do gate: completed sem gate",
    "E42-brief-sem-prova-exigida": "estrutura do intake: sem prova",
    "E43-gate-log-invalido": "ledger: log do gate corrompido",
    "E43-gate-log-segredo": "ledger/segurança: segredo no log do gate",
    "E43-conclusao-sem-prova": "ledger: conclusão aprovada sem prova",
    "E44-conferida-invalida": "estado: registro de conferida inválido",
    "E44-conferida-sem-veredito": "estado: conferida fechada sem juiz",
}
# família degradada -> por quê (tudo fora de BLOCKING é advisory)
DEGRADADAS = {
    "E36-E41": "claim/evidência textual: aviso, não porteira (Goodhart)",
    "E45": "manifesto visual prova mudança, não correção",
    "E1-E4,E6-E11,E13,E16-E34": "UI/perf/comportamento/estilo de código",
    "E35-sem-review-packet": "processo de review, não estrutura do gate",
}


def tier_of(rule_id):
    """blocking só p/ os 12 ids admitidos; regra nova nasce advisory."""
    return "blocking" if rule_id in BLOCKING else "advisory"


def status(findings_list):
    """Status do lint: advisory NUNCA muda status."""
    return "bloqueado" if any(f["tier"] == "blocking"
                              for f in findings_list) else "ok"

def findings(name, src):
    """Achados estruturados [{rule, tier, file, why}]."""
    out = []
    def hit(rule, cond, why):
        if cond:
            out.append({"rule": rule, "tier": tier_of(rule),
                        "file": name, "why": why})
    lines = src.splitlines()
    # E1 poll eterno: _poll_bridge retornando True vira poller permanente
    m = re.search(r"def _poll_bridge\(self\):(.*?)\n    def ", src, re.S)
    hit("E1-poll-eterno", bool(m and "return True" in m.group(1)),
        "_poll_bridge return True (3-4 polls/s, log spam)")
    # E2 envio falso: 'agendado' sem confirmação real depois
    hit("E2-envio-sem-ack", "via: 'agendado'" in src and "onSendAck" not in src,
        "ok agendado sem ack = texto some sem enviar")
    # E3 extração lixo: mensagens vindas de body.innerText (atividades)
    hit("E3-extracao-lixo",
        bool(re.search(r"messages\s*[:=][^\n]*body\.innerText", src)),
        "mensagens de body.innerText pegam painel de atividades")
    # E4 login varrendo página todo poll (layout forçado, lentidão)
    for i, ln in enumerate(lines):
        if "document.body.innerText" in ln and "slice(0, 4000)" in ln:
            guard = "\n".join(lines[max(0, i-3):i])
            hit("E4-login-varredura", "!composer" not in guard,
                "body.innerText de login sem guard !composer")
    # E5 sudoers: passe livre, wildcard, sed na linha, sem visudo
    if "NOPASSWD" in src:
        hit("E5-sudoers", bool(re.search(r"NOPASSWD:\s*ALL|\*", src)),
            "NOPASSWD ALL/wildcard")
        hit("E5-sudoers", "sed" in src and "sudoers" in src.lower()
            and "visudo" not in src, "sed em sudoers sem visudo (sintaxe quebrou)")
        hit("E5-sudoers", "visudo -c" not in src and "visudo -cf" not in src,
            "script sudoers sem validar visudo")
    # E6 apt locale/args exatos: Candidate: em pt vira Candidato:; -qq não casa NOPASSWD
    hit("E6-apt-locale", "Candidate:" in src and "LC_ALL=C" not in src,
        "grep Candidate: sem LC_ALL=C quebra em pt-BR")
    hit("E6-apt-args", "apt-get update -" in src,
        "apt-get update com flag não casa regra NOPASSWD exata")
    # E7 adb shell consome stdin do script
    for ln in lines:
        if re.search(r"adb(\s+-\S+(\s+\S+)?)*\s+shell\b", ln) and "shell -n" not in ln \
           and not ln.strip().startswith("#"):
            hit("E7-adb-stdin", True, f"adb shell sem -n: {ln.strip()[:70]}")
            break
    # E8 farm: fullscreen bordas/clique morto; freeze pausa farm
    hit("E8-farm-janela", bool(re.search(r'run_bg\(\[.*"show-full-ui"', src)),
        "open-game com show-full-ui (bordas, clique morto)")
    hit("E8-farm-freeze", "suspend_action = freeze" in src
        or "suspend_action=freeze" in src, "suspend freeze pausa o farm")
    # E9 sessão longa OpenCode queima token/deixa burro
    for ln in lines:
        if re.search(r"opencode.*(--continue|--session|--fork)", ln) \
           and "recusa" not in ln and "sem " not in ln and "ROTATION" not in ln:
            hit("E9-sessao-longa", True, f"sessão continuada: {ln.strip()[:70]}")
            break
    # E10 status mentiroso / decorativo sem estado honesto
    hit("E10-status-mentiroso",
        bool(re.search(r"online\s*[:=]\s*true", src, re.I)),
        "online hardcoded (card mente sem token)")
    hit("E10-decorativo", "Em breve" in src and "aria-disabled" not in src,
        "botão Em breve sem aria-disabled/tooltip honesto")
    # E11 restart indevido: restart do app repetido no mesmo script
    hit("E11-restart-indevido",
        len(re.findall(r"systemctl.*restart hella-app", src)) > 1,
        ">1 restart hella-app no mesmo arquivo (reinicio/login)")
    # E12 segredo em log/print
    hit("E12-segredo-log",
        bool(re.search(r"(log|print)\([^\n]*\{(token|password|senha|secret)\b", src, re.I)),
        "log/print interpolando token/senha")
    # E13 tarefa fantasma: load converte working sem checkpoint recuperável
    hit("E13-tarefa-fantasma",
        "_load_persisted" in src and "recover_records" not in src,
        "restart perde/converte tarefa sem checkpoint+órfã auditada (Q5)")
    # E14 auditoria sem tipo: evento livre sem schema = inbox/UI adivinha;
    # dict de auditoria com prompt vaza conversa p/ log (Q6/event_log)
    hit("E14-audit-sem-tipo",
        "def _audit" in src and "make_event" not in src,
        "_audit sem make_event (evento livre, sem schema/validação)")
    m = re.search(r"def _audit\(.*?\n(?=def |class |# -)", src, re.S)
    hit("E14-audit-prompt",
        bool(m and re.search(r'"prompt"\s*:', m.group(0))),
        'dict de auditoria com "prompt": (vaza p/ a2a-audit.jsonl)')
    # E15 chave literal em config (regra APIS: só {env:PLACEHOLDER}; chave
    # no opencode.json vaza p/ git/backup; já houve senha colada no chat)
    for ln in lines:
        m = re.search(r'"apiKey"\s*:\s*"([^"]+)"', ln)
        if m and not m.group(1).startswith("{env:"):
            hit("E15-chave-literal", True, "apiKey literal; usar {env:NOME}")
            break
    hit("E15-chave-literal",
        bool(re.search(r'\b(sk-[A-Za-z0-9_-]{16,}|ctx7sk-[A-Za-z0-9_-]{8,})', src)),
        "token com cara de chave real no arquivo")
    # E16 MCP/plugin sem pin: npx -y @latest auto-instala código novo a cada
    # startup = supply-chain (LeaderboardCoup 21/12; plugins OpenCode idem)
    for ln in lines:
        if re.search(r'\b(npx|uvx)\b[^\n]*@latest\b', ln) \
           and "nunca" not in ln.lower():
            hit("E16-mcp-sem-pin", True,
                f"MCP/plugin sem versão pinada: {ln.strip()[:70]}")
            break
    # E17 modelo que treina/loga p/ dado sensível (stealth Zen treina,
    # NVIDIA trial loga, Gemini free treina; sensível = só zero-retention)
    for ln in lines:
        low = ln.lower()
        if re.search(r'big-pickle|iceman|tidepool|nemotron[^\n]*free|flash-lite', low) \
           and re.search(r'sens[ií]vel|confidencial|segredo', low) \
           and not re.search(r'nunca|n[aã]o|proibid|bloque|fora|s[oó] zero', low):
            hit("E17-treino-sensivel", True,
                f"modelo treina/loga p/ sensível: {ln.strip()[:70]}")
            break
    # E18 colar imagem quebrado (2026-12-21): paste so no
    # textarea + confiar no clipboardData do WebKitGTK = Ctrl+V morto.
    # Exige paste no documento E leitura nativa do clipboard no GTK.
    hit("E18-paste-so-textarea",
        "addEventListener('paste'" in src
        and "document.addEventListener('paste'" not in src,
        "paste so no textarea (foco fora = Ctrl+V nao cola imagem)")
    hit("E18-paste-bubble",
        "EventControllerKey" in src and "PropagationPhase.CAPTURE" not in src,
        "controller de tecla em bubble: WebView consome Ctrl+V antes")
    hit("E18-paste-sem-nativo",
        "KEY_v" in src and "read_texture_async" not in src,
        "Ctrl+V sem read_texture_async (clipboardData WebKit nao entrega)")
    # E19 aprovacao/opcao real sem confirmacao: clicar aprovacao de
    # verdade com 1 clique acidental na barra de acoes.
    hit("E19-aprovacao-sem-confirmar",
        "window.setRealActions = function" in src and "armedApproval" not in src,
        "acoes reais sem armar/confirmar aprovacao (2 cliques)")
    # E20 nova conversa puxa principal (2026-12-21): carregar a raiz
    # ou auto-selecionar a 1a conversa traz a principal de volta.
    hit("E20-nova-puxa-principal",
        "def _new_conversation" in src and "_fresh_new" not in src,
        "nova conversa sem estado fresco (raiz = principal)")
    hit("E20-nova-puxa-principal",
        "current = visible[0]" in src,
        "sidebar auto-seleciona a primeira conversa (principal)")
    # E21 flicker (2026-12-21): rebuild total de mensagens sem hash
    # guard / typing com display none<->flex empurrando layout.
    hit("E21-flicker-rebuild",
        "messagesEl.innerHTML = ''" in src and "msgSig" not in src,
        "setMessages rebuild total sem assinatura anti-re-render")
    hit("E21-flicker-typing",
        ".typing{display:none" in src.replace(" ", ""),
        "typing display none/flex = salto de layout; usar visibility")
    # E22 alarme falso em conversa nova vazia (2026-12-21): banner
    # "ponte degradada: mensagens" em /thread/new = flicker+medo.
    hit("E22-alarme-conversa-vazia",
        "PonteDegradada" in src and "/thread/new" not in src,
        "alarme de ponte sem reconhecer /thread/new vazio")
    # E23 rascunho perdido (2026-12-21): restart/reload apaga composer
    # sem draft persistido = imagem/texto do usuario some no reinicio.
    hit("E23-rascunho-perdido",
        'id="composer-input"' in src and "composerDraft" not in src,
        "composer sem rascunho persistido (restart apaga o texto)")
    hit("E23-rascunho-log",
        bool(re.search(r"log\([^\n]*draft[^\n]*\{", src)),
        "log interpolando conteudo do rascunho")
    # E24 area Muse decorativa: botao data-nav-real sem handler que
    # posta nav-real = clica e nada acontece (decorativo mentiroso).
    hit("E24-nav-decorativo",
        "data-nav-real" in src and "type: 'nav-real'" not in src
        and 'type: "nav-real"' not in src,
        "area Muse sem handler nav-real (botao decorativo)")
    # E25 observer string (2026-12-21): postMessage(JSON.stringify)
    # + loads 1x = str, handler crasha, mutacoes=0, respostas somem.
    hit("E25-observer-string",
        "_on_bridge_message" in src
        and "isinstance(msg, str)" not in src,
        "handler bridge sem desembrulhar string JSON do observer")
    hit("E25-lista-virtualizada",
        "extractMessages" in src and "scrollTop = sc.scrollHeight" not in src,
        "extracao sem rolar lista virtualizada pro fim")
    # E26 poll pesado (2026-12-22): 3 scans de botoes + visible()/
    # innerText em todos = reflow ~2x/s streaming sob swap 5.4GiB.
    # JS_POLL: login guardado + 1 geral + 1 pequeno; render sem
    # content-visibility paga layout de todas as msgs sempre.
    if "JS_POLL" in src:
        seg = src[src.index("JS_POLL"):]
        seg = seg[:seg.index("JS_OBSERVER")] if "JS_OBSERVER" in seg else seg
        hit("E26-poll-scans",
            seg.count("querySelectorAll('button") > 3,
            "JS_POLL com >3 scans de botoes (login guardado+geral+opcoes; fundir o resto)")
    hit("E26-halo-infinito",
        bool(re.search(r"\.msg\.hella img\.hella-avatar\{[^}]*animation:haloPulse[^}]*infinite", src)),
        "halo infinito em todos avatares (repaint box-shadow continuo)")
    # E27 flicker encolhe (2026-12-22): extracao virtualizada menor
    # rebuilda UI piscando/voltando; setMessages sem guard de shrink.
    hit("E27-flicker-encolhe",
        "window.setMessages = function" in src
        and "__hellaMergeShrink" not in src,
        "setMessages sem guard anti-encolhimento virtualizado")
    # E28 sobreposicao card opcoes (print de referencia 2026-12-22):
    # action-bar absoluta translucida flutua sobre chip/avatar da
    # ultima mensagem e o titulo fica ilegivel. Em fluxo + opaco.
    m = re.search(r"\.action-bar\{([^}]*)\}", src)
    hit("E28-card-sobrepoe",
        bool(m and ("position:absolute" in m.group(1).replace(" ", "")
                    or re.search(r"background\s*:\s*rgba\(", m.group(1)))),
        "action-bar absoluta/translucida sobrepoe ultima mensagem")
    # E29 delay por timer fixo (2026-12-22): debounce observer 600ms
    # + poll pos-mutacao 200ms + check envio 500/400 = ~1s percebido
    # com extracao de 2-8ms. Teto: debounce<=300, check<=300/200.
    hit("E29-delay-debounce",
        bool(re.search(r"setTimeout\(ping,\s*([4-9]\d\d|\d{4,})\)", src)),
        "debounce observer >300ms vira delay percebido da resposta")
    hit("E29-delay-check-envio",
        bool(re.search(r"timeout_add\(([5-9]\d\d|\d{4,}), lambda: check\(0\)", src))
        or bool(re.search(r"timeout_add\(([3-9]\d\d|\d{4,}), lambda: check\(attempt", src)),
        "check de envio lento = ack ~1s mesmo com pagina pronta")
    # E30 sobreposicao residual (2026-12-22, mesma classe E28):
    # bridge-warning absoluto translucido sobre 1a msg; scroll-bottom
    # com bottom fixo sobre composer/action-bar; reopen fixo sobre titulo.
    hit("E30-warning-sobrepoe",
        bool(re.search(r'id="bridge-warning"[^>]*position:\s*absolute', src)),
        "bridge-warning absoluto sobrepoe mensagens (em fluxo)")
    hit("E30-scroll-bottom-fixo",
        bool(re.search(r"\.scroll-bottom\{[^}]*bottom:\s*\d+px", src)),
        "scroll-bottom bottom fixo sobrepoe composer/action-bar; usar bottom:100% no composer-wrap")
    hit("E30-reopen-sobre-titulo",
        "sidebar-reopen" in src and "sidebar-collapsed .main-header" not in src,
        "botao reabrir fixo sem reservar padding no header (cobre titulo)")
    # E31 animacao ociosa infinita (2026-12-22): visibility:hidden e
    # estado idle nao param box-shadow repaint no WebKitGTK sob swap;
    # msgIn em todas = rebuild total pisca inteiro.
    hit("E31-halo-ocioso",
        bool(re.search(r"(?m)^\s*\.(typing img|empty-avatar|brand img|brand-name \.halo)\{[^}]*animation:[^}]*infinite", src)),
        "halo/spin infinito incondicional (ocioso/oculto); condicionar a visible/loading/typing")
    hit("E31-msgin-todas",
        bool(re.search(r"(?m)^\s*\.msg\{[^}]*animation:msgIn", src)),
        "msgIn em todas as msgs; so :last-child")
    # E32 A2A parede de texto (2026-12-22, DeepSeek juiz): ~10 linhas
    # planas sem hierarquia/estado em 280px. Resumo visivel
    # (badge+trabalhador+modelo+tarefa) + resto em <details> fechado;
    # dot busy sem pulse infinito (repaint WebKit sob swap).
    hit("E32-a2a-parede-texto",
        'id="agents-card"' in src and 'id="a2a-details"' not in src,
        "card Agentes sem details: historico/execucao despejados na sidebar")
    hit("E32-a2a-sem-badge",
        'id="agents-card"' in src and 'id="a2a-badge"' not in src,
        "card Agentes sem badge de estado (cor sozinha nao basta)")
    hit("E32-a2a-pulse-infinito",
        bool(re.search(r"\.dot\.busy\{[^}]*animation:[^}]*infinite", src)),
        "dot busy com pulse infinito; estado e badge+cor estatica")
    # E33 status morto/poll burro (2026-12-22): agentes 20s + farm 30s
    # fixos = status velho; encurtar fixo = poll burro RAM/CPU.
    # Cadencia adaptativa busy/idle/inativa + hash dedup.
    hit("E33-status-fixo",
        bool(re.search(r"timeout_add_seconds\((?:20, self\._refresh_agents|30, self\._refresh_status)\)", src)),
        "refresh agentes/farm fixo lento; adaptativo busy=2s idle=8s inativa=30s")
    # E34 mensagem duplicada (2026-12-22): eco 2 fontes (append UI no
    # ack + pending GTK no merged) e baseline user_matches capturado
    # no finish pos-envio (poll rapido ja extraiu a real, matches==
    # baseline, eco nao reconcilia, 2 copias ate expirar 30s).
    hit("E34-eco-duas-fontes",
        "window.onSendAck = function" in src
        and "appendMessage({ role: 'user'" in src,
        "ack appenda eco na UI + pending GTK = duplicada; eco fonte unica")
    hit("E34-baseline-tarde",
        '"user_matches": sum(' in src and "eco_baseline" not in src,
        "baseline user_matches pos-envio; capturar antes de enviar (dedup_eco)")
    hit("E34-ack-repetido",
        "window.onSendAck = function" in src
        and "ackedSends" not in src,
        "ack repetido sem guard appenda/processa 2x")
    # E35 pronto sem prova (2026-12-22, padrão Superpowers destilado):
    # _finish completed direto sem gate = operário afirma "corrigido"
    # com diff e nenhuma prova fresca, e a missão fecha verde.
    hit("E35-pronto-sem-prova",
        "def _finish" in src and "verification_gate" not in src,
        "_finish sem verification_gate (completed sem prova fresca)")
    hit("E35-sem-review-packet",
        "def _finish" in src and "review_packet" not in src,
        "_finish sem review_packet (review relê tudo ou não acontece)")
    # E36 Protocolo Cérbero (entrega parcial vendida como pronta) (2026-12-22):
    # análise de vídeo vendida como destrinchada/destilada/completa
    # era só metadado+transcript+print de capa, sem FFmpeg/frames.
    # Claim forte sobre vídeo/referência exige evidência visual no
    # próprio texto (ffmpeg/ffprobe/frames/contact sheet) OU o
    # rótulo honesto de parcial. Sem um dos dois, falha.
    low = src.lower()
    claim = re.search(
        r"(destrinchad|desmontad|destilad|an[áa]lise completa|"
        r"analisad[oa]s?\b)[^\n]{0,60}(v[íi]deo|refer[êe]ncia|reel)|"
        r"(v[íi]deo|refer[êe]ncia|reel)[^\n]{0,60}"
        r"(destrinchad|desmontad|destilad|an[áa]lise completa)", low)
    evidence = re.search(
        r"ffmpeg|ffprobe|contact.?sheet|frames? extra|passada de frames|"
        r"frame a frame|quadro a quadro", low)
    honest = re.search(
        r"parcial|sem bytes|metadado|n[ãa]o verific[áa]vel|"
        r"s[óo] (a )?capa|sem (o )?arquivo de v[íi]deo", low)
    hit("E36-cerbero", bool(claim and not evidence and not honest),
        "claim de vídeo destrinchado/destilado sem evidência FFmpeg/"
        "frames nem rótulo de parcial (metadado não é ver o vídeo)")
    # E37-E41 gate universal de saída (consenso 3 IAs, 2026-12-22):
    # conclusão = pedido x execução x evidência. Escopo: texto de
    # relatório (.md/.txt e fixtures) — código não é claim de entrega.
    # Limite declarado: lint textual não tem log estruturado da
    # sessão; ele pega claim sem prova citada e evidência fraca
    # declarada, não prova semântica completa (juiz pós-execução
    # por gatilho cobre a camada semântica, skill economia-tokens).
    if name == "fixture" or name.lower().endswith((".md", ".txt")):
        parcial = re.search(r"parcial|bloquead", low)
        prova = re.search(
            r"exit\s*0|exit code|diff|screenshot|print da tela|"
            r"teste[s]? (pass|verde|ok)|pass\b|prova:|evid[êe]ncia:|"
            r"ffprobe|ffmpeg|frames? extra|leitura fresca|"
            r"consult\w+ (agora|nesta sess[ãa]o)|refer[êe]ncia prim[áa]ria|"
            r"sandbox://|[\w./-]+\.(md|py|jsonl?|png|mp4)\b", low)
        forte = re.search(
            r"\b(corrigid|testad|funcionando|conclu[íi]d|pronto|"
            r"desmontad|destrinchad|recriad|verificad)[oa]s?\b|"
            r"\b\d+\s*/\s*\d+\b", low)
        # E37 claim forte sem evidência citada nem rótulo honesto
        hit("E37-claim-sem-evidencia",
            bool(forte and not prova and not parcial),
            "claim de conclusão sem evidência citada (arquivo/diff/"
            "exit/screenshot/teste) nem rótulo parcial/bloqueado")
        # E38 evidência fraca: UI provada só por log; vídeo só por
        # metadado/transcript/capa (E36 isenta 'metadado' como
        # honestidade; aqui metadado COMO BASE de claim forte falha)
        ui_fraca = re.search(r"(interface|tela|\bui\b)", low) and \
            re.search(r"funcionando|corrigid", low) and \
            re.search(r"s[óo] (o )?log|log verde|basead[oa] no log", low) and \
            not re.search(r"screenshot|estado (real|p[óo]s)|na tela dele|"
                          r"ambiente[- ]alvo", low)
        video_fraco = re.search(r"v[íi]deo|refer[êe]ncia|reel", low) and \
            re.search(r"desmontad|destrinchad|analisad", low) and \
            re.search(r"s[óo] (o |a )?(metadado|transcript|transcri|"
                      r"print|capa)|basead[oa] (em|no) metadado", low) and \
            not re.search(r"ffmpeg|ffprobe|frames? extra", low)
        hit("E38-evidencia-fraca",
            bool((ui_fraca or video_fraco) and not parcial),
            "evidência mais fraca que o claim (log não prova UI na "
            "tela; metadado/transcript/capa não prova ver o vídeo)")
        # E39 estado/conta afirmado por export/memória sem leitura fresca
        hit("E39-estado-sem-leitura-fresca",
            bool(re.search(r"conta (verificada|ativa|correta)|"
                           r"estado (atual|confirmado)", low)
                 and re.search(r"export|mem[óo]ria|resumo antigo", low)
                 and not re.search(r"leitura fresca|consult\w+ (agora|"
                                   r"nesta sess[ãa]o)|fonte prim[áa]ria", low)
                 and not parcial),
            "conta/estado afirmado por export/memória sem leitura "
            "fresca da fonte primária nesta sessão")
        # E40 design recriado sem referência primária consultada
        hit("E40-design-sem-referencia",
            bool(re.search(r"design|interface|layout", low)
                 and re.search(r"recriad|reproduzid|id[êe]ntic", low)
                 and re.search(r"sem (a )?refer[êe]ncia|sem anexo|"
                               r"n[ãa]o consult|de mem[óo]ria|"
                               r"pelo resumo", low)
                 and not parcial),
            "design dado como recriado sem referência primária "
            "examinada (resumo não é a referência)")
        # E41 relatório dado como completo com tópico pedido ausente
        hit("E41-relatorio-incompleto",
            bool(re.search(r"relat[óo]rio", low)
                 and re.search(r"completo|pronto|conclu[íi]d", low)
                 and re.search(r"t[óo]pico (ausente|faltando|omitido)|"
                               r"faltou o t[óo]pico|sem o t[óo]pico", low)
                 and not parcial),
            "relatório dado como completo com tópico pedido ausente")
        # E42 brief sem prova_exigida (gap fechado 2026-12-23, loop
        # melhoria 24h): antes era só contrato na skill; brief
        # estruturado sem campo preenchido agora falha mecanicamente.
        # Gatilho estreito p/ não punir relatório que FALA de brief:
        # nome do arquivo contém 'brief' OU título/campo de brief
        # nas primeiras linhas. Valor vazio/TBD não conta.
        cabeca = "\n".join(low.splitlines()[:5])
        eh_brief = "brief" in name.lower() or bool(re.search(
            r"^#+\s*brief\b|^brief\s*(de delega[çc][ãa]o)?\s*[:\-]",
            cabeca, re.M))
        prova_campo = re.search(
            r"prova[ _]exigida\s*[:=]\s*(\S[^\n]*)", low)
        prova_ok = bool(prova_campo) and not re.match(
            r"(tbd|a definir|pendente|n/?a\b|-{2,}|\?+)\s*$",
            prova_campo.group(1).strip())
        hit("E42-brief-sem-prova-exigida",
            bool(eh_brief and not prova_ok),
            "brief estruturado sem prova_exigida preenchida "
            "(resultado+prova por tipo antes de despachar; sem o "
            "campo, status máximo = parcial)")
    # E43 log do gate sem estrutura (2026-12-23, loop 24h): conclusao
    # aprovada registrada sem prova, linha corrompida ou segredo no
    # metricas-gate.jsonl = metrica de falsa conclusao vira ficcao.
    # Schema completo em gate_log.py; aqui o minimo mecanico.
    if name.lower().endswith(".jsonl") and ("gate" in name.lower()
                                            or "metrica" in name.lower()):
        for i, ln in enumerate(lines, 1):
            if not ln.strip():
                continue
            try:
                ev = json.loads(ln)
            except ValueError:
                hit("E43-gate-log-invalido", True,
                    f"linha {i} do log do gate nao e JSON")
                continue
            if not isinstance(ev, dict):
                hit("E43-gate-log-invalido", True,
                    f"linha {i} do log do gate nao e objeto")
                continue
            hit("E43-gate-log-segredo",
                bool({k.lower() for k in ev} & {"token", "password",
                     "senha", "secret", "prompt", "cookie"}),
                f"linha {i}: chave proibida no log do gate")
            if ev.get("tipo") == "conclusao_aprovada":
                hit("E43-conclusao-sem-prova",
                    not (ev.get("prova_tipo") and
                         str(ev.get("prova_ref") or "").strip()
                         and ev.get("sessao_id") and ev.get("tarefa_id")),
                    f"linha {i}: conclusao_aprovada sem prova_tipo/"
                    "prova_ref/sessao/tarefa (gate_log.py recusa)")
    # E44 conferida pos-execucao fechada sem veredito (2026-12-24, loop
    # 24h rodada 3): gatilho obrigatorio + status fechado sem
    # veredito_juiz = juiz virou narrativa. Gatilho em conferida_pos.py.
    if name.lower().startswith("conferida") and name.lower().endswith(".json"):
        try:
            reg = json.loads(src)
        except ValueError:
            reg = None
            hit("E44-conferida-invalida", True,
                "registro de conferida nao e JSON")
        if isinstance(reg, dict):
            fechado = str(reg.get("status") or "").lower() in (
                "fechado", "concluido", "concluído", "aprovado", "done")
            hit("E44-conferida-sem-veredito",
                bool(reg.get("juiz_obrigatorio") and fechado
                     and not str(reg.get("veredito_juiz") or "").strip()),
                "conferida obrigatoria fechada sem veredito_juiz "
                "(conferida_pos.py decide/monta brief/parseia veredito)")
    # E45 prova visual fechada sem par/diff coerente (2026-12-24, loop
    # 24h rodada 4): screenshot solto julgado no olho nao fecha UI.
    # Manifesto de prova_visual.py: fechado exige antes/depois com
    # sha256, superficie, diff_pct; aprovado exige esperado=resultado;
    # "mudou" com diff 0 (ou "igual" acima do limiar) e contradicao.
    if name.lower().startswith("prova-visual") and name.lower().endswith(".json"):
        try:
            reg = json.loads(src)
        except ValueError:
            reg = None
            hit("E45-prova-visual-invalida", True,
                "manifesto de prova visual nao e JSON")
        if isinstance(reg, dict):
            fechado = str(reg.get("status") or "").lower() in (
                "fechado", "concluido", "concluído", "aprovado", "done")
            par_ok = all(isinstance(reg.get(lado), dict)
                         and reg[lado].get("sha256")
                         and reg[lado].get("arquivo")
                         for lado in ("antes", "depois"))
            hit("E45-prova-visual-sem-par",
                bool(fechado and not (par_ok
                     and str(reg.get("superficie") or "").strip()
                     and isinstance(reg.get("diff_pct"), (int, float)))),
                "prova visual fechada sem antes/depois+sha256/"
                "superficie/diff_pct (prova_visual.py registrar)")
            diff = reg.get("diff_pct")
            limiar = reg.get("limiar_pct")
            contradiz = bool(
                (reg.get("aprovado")
                 and reg.get("esperado") != reg.get("resultado"))
                or (reg.get("resultado") == "mudou" and diff == 0)
                or (reg.get("resultado") == "igual"
                    and isinstance(diff, (int, float))
                    and isinstance(limiar, (int, float))
                    and diff > limiar))
            hit("E45-prova-visual-contraditoria", contradiz,
                "prova visual com veredito contradizendo esperado/"
                "diff_pct (recalcular com prova_visual.py verificar)")
    # E46 sidebar A2A tempo real (2026-12-28, deadlock real): poll sem
    # single-flight duplica cadeia, hash antes do render suprime
    # update, quota limited sem TTL bloqueia pra sempre. Advisory
    # (comportamento de UI/perf; fixture em teste-lint-erros.py).
    base = name.lower()
    if base == "hella.py" and "_refresh_agents" in src:
        hit("E46-poll-sem-single-flight", "PollGate" not in src,
            "_refresh_agents sem PollGate: cadeia duplicada/sem seq")
        hit("E46-quota-sem-ttl", "free usage limit" in src,
            "hella.py re-derivando limited do log sem TTL "
            "(confiar no workerInfo/quota do servidor)")
    if base == "a2a_server.py" and "sem token/limite" in src:
        hit("E46-quota-sem-ttl", "QUOTA_LIMITED_TTL_SEC" not in src,
            "quota limited sem TTL: log velho bloqueia submit pra sempre")
    if base == "full.html" and "lastAgentHash" in src:
        i_hash = src.find("lastAgentHash = ah")
        i_render = src.find("renderAgentStatus(s)")
        hit("E46-hash-antes-render",
            i_hash >= 0 and (i_render < 0 or i_hash < i_render),
            "hash gravado antes do render: falha suprime o update")
    return out


def rules(name, src):
    """Compat: strings 'E.. arquivo: motivo' (tier via findings())."""
    return [f"{f['rule']} {f['file']}: {f['why']}"
            for f in findings(name, src)]


MAX_ARQUIVO_BYTES = 4 * 1024 * 1024  # maior default real: 137 KiB (rodada 56)


def _ler_limitado(path):
    """Texto do arquivo, ou None se especial/acima do teto/ilegível.

    Rodada 56: `open(f).read()` sem teto — FIFO na lista travava o lint
    pra sempre (provado timeout) e arquivo gigante estourava RAM antes
    de qualquer regra. Só regular, O_NONBLOCK+fstat (fecha troca entre
    stat e abertura), lê teto+1. Standalone de propósito (sem import
    do leitura_limitada), como o validar-skills da rodada 45."""
    import stat as _stat
    try:
        st = os.stat(path)
        if not _stat.S_ISREG(st.st_mode) or st.st_size > MAX_ARQUIVO_BYTES:
            return None
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        try:
            if not _stat.S_ISREG(os.fstat(fd).st_mode):
                return None
            with os.fdopen(fd, "rb") as fh:
                fd = None
                raw = fh.read(MAX_ARQUIVO_BYTES + 1)
        finally:
            if fd is not None:
                os.close(fd)
    except OSError:
        return None
    if len(raw) > MAX_ARQUIVO_BYTES:
        return None
    return raw.decode("utf-8", errors="ignore")


def main(argv):
    files = argv[1:] or DEFAULT
    achados = []
    nao_lidos = []
    for f in files:
        if os.path.exists(f):
            src = _ler_limitado(f)
            if src is None:
                # Arquivo não auditado nunca é "ok" silencioso: padrão
                # perigoso atrás de padding/FIFO passaria. Falha de E/S
                # do próprio lint (exit 1), não regra nova no teto de 12.
                nao_lidos.append(f)
            else:
                achados += findings(os.path.basename(f), src)
    for f in nao_lidos:
        print(f"FAIL arquivo-nao-lido {f}: especial, ilegível ou acima "
              f"de {MAX_ARQUIVO_BYTES} bytes — não auditado")
    bloqueantes = [f for f in achados if f["tier"] == "blocking"]
    avisos = [f for f in achados if f["tier"] == "advisory"]
    for f in bloqueantes:
        print("FAIL", f"{f['rule']} {f['file']}: {f['why']}")
    for f in avisos:
        print("AVISO", f"{f['rule']} {f['file']}: {f['why']}")
    print(f"lint-erros: {len(bloqueantes)} bloqueante(s), "
          f"{len(avisos)} aviso(s) advisory em {len(files)} arquivo(s); "
          f"status={status(achados)}")
    return 1 if bloqueantes or nao_lidos else 0

if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
