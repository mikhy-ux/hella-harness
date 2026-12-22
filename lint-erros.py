#!/usr/bin/env python3
"""Lint de erros repetidos reais (2026-12-21). Cada regra = erro que já
aconteceu; poda: regra que nunca pega ou duplica teste existente sai.
Não duplica: teste-contrato-dom (seletores/alarme), teste-compact-matriz
(compact/matriz), teste-mission-guard (snapshot/sandbox), validar-card.
Uso: python3 lint-erros.py [arquivos...]  (default: código do app)"""
import os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT = [os.path.join(HERE, f) for f in
           ("hella.py", "a2a_server.py", "ui/full.html",
            "hella-sudo-escopo4.sh")]

def rules(name, src):
    out = []
    def hit(rule, cond, why):
        if cond: out.append(f"{rule} {name}: {why}")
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
    # E11 pipoco: restart do app repetido no mesmo script
    hit("E11-restart-pipoco",
        len(re.findall(r"systemctl.*restart hella-app", src)) > 1,
        ">1 restart hella-app no mesmo arquivo (pipoco/login)")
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
    # E18 colar imagem quebrado : paste so no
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
    # sem draft persistido = imagem/texto do usuário some (pipoco).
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
    return out

def main(argv):
    files = argv[1:] or DEFAULT
    bad = []
    for f in files:
        if os.path.exists(f):
            bad += rules(os.path.basename(f), open(f, encoding="utf-8",
                                                   errors="ignore").read())
    for b in bad: print("FAIL", b)
    print(f"lint-erros: {len(bad)} falha(s) em {len(files)} arquivo(s)")
    return 1 if bad else 0

if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
