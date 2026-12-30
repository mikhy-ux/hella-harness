# Hella Harness — interface desktop própria pro Muse + Protocolo Cérbero

> **Vai auditar este projeto (sozinho ou com um modelo)? Comece aqui:**
> 1. [docs/protocolo-cerbero.md](docs/protocolo-cerbero.md) — as regras
>    e o porquê de cada uma (pedido × execução × evidência);
> 2. [docs/arquitetura.md](docs/arquitetura.md) — mapa do projeto e
>    fluxo de uma missão ponta a ponta;
> 3. [gate/README.md](gate/README.md) — o gate em detalhe, com limites;
> 4. rode `python3 rodar-testes.py` e confira o exit code — regra sem
>    teste citado é rotulada só-texto no documento do protocolo.

App desktop Linux (GTK4 + WebKitGTK, Python) com uma interface customizada
na frente da conversa real do muse.ai, um servidor A2A local que delega
missões pro OpenCode, e o método que foi sendo construído pra assistente
errar menos: gate de saída com ledger, lint de erros com fixture e skills
de orquestração/verificação.

Atualizado em 2026-12-30 (revisão da matriz do gate abaixo nessa data).

## Como funciona

Não existe API pra plugar uma interface customizada na conversa do Muse.
Então o app roda **duas webviews** na mesma janela:

1. **A visível** — `ui/full.html`, HTML/CSS/JS local (sidebar, composer,
   cards, configurações, painel de agentes/A2A, painel Android AFK).
2. **A escondida** — o muse.ai de verdade, logado na sua conta, com
   cookies persistentes. Se cair na tela de login, ela aparece em tela
   cheia e só volta a esconder quando o composer é detectado.

Uma **ponte de JS injetado** (`hella.py`) liga as duas: digita e envia na
página real, extrai só as mensagens reais, observa mudanças com
`MutationObserver`, confirma o envio e reconcilia o eco local. Opções
clicáveis, aprovações e artefatos são desenhados na interface local e o
clique é executado no elemento real da página escondida.

O **A2A** (`a2a_server.py`, só biblioteca padrão) escuta apenas em
`127.0.0.1:8317`, exige token Bearer (gerado na primeira execução em
`~/.config/hella-app/a2a-token`, permissão 600) e fala JSON-RPC
(`SendMessage`, `GetTask`, `CancelTask`, streaming SSE). Cada missão
dispara `opencode run` como subprocesso, sem shell, em sessão nova e
curta, com teto de contexto, matriz de permissões, sandbox opcional
(bubblewrap), proxy com allowlist e gate de verificação: missão que
alterou arquivo sem mostrar prova fresca não fecha como sucesso.

## O Protocolo Cérbero

Três camadas, todas com teste:

- **`gate/`** — status de entrega deixa de ser texto do agente e vira
  função de estado verificável: lista de entregáveis congelada/hasheada
  no intake (`intake.py`), ledger JSONL append-only com cadeia de hash
  (`ledger.py`, escritor separado em `hook.py`), re-hash dos artefatos na
  saída e status derivado (`gate_saida.py`), pausa determinística
  (`pause.py`) e juiz semântico que só rebaixa (`judge.py`,
  `juiz_real.py`). Suíte congelada em `gate/tests/gate/`. Detalhes e
  limites em [gate/README.md](gate/README.md).
- **`lint-erros.py`** — cada erro que já quebrou virou checagem com
  fixture em `teste-lint-erros.py`. Bloqueante só estrutura/estado/
  ledger/segurança (teto de 12); regra textual nova nasce advisory.
- **`skills/`** — método em formato de skill: `economia-tokens`
  (orquestração: quebrar em sessões curtas paralelas, modelo barato por
  subtarefa, conferida de um segundo modelo antes de despachar/entregar,
  `prova_exigida` por tipo de tarefa), `audit_package_before_sharing`,
  `confirm_scope_before_reframing`, `consult_models_to_consensus`,
  `prove_fix_on_users_screen`, `verify_account_before_acting`.
  Scripts do planejador em `skills/economia-tokens/scripts/`
  (`delegar.py`, `orquestrar.py` — não despacham, não leem chave, não
  fazem rede).
- **`auditar-residuo.py`** — varre um staging antes de publicar em repo
  público (e-mail, caminho pessoal, IP CGNAT, cara de segredo, telefone,
  termos extras via `--termo`); `--autoteste` prova que pega resíduo.

### O que o gate cobre / não cobre (2026-12-30)

| Cobre | Não cobre (parcial declarado) |
|---|---|
| Claim sem evidência compatível vira parcial/bloqueado, com `reason_code` | Fiação do hook a **cada** tool-call do orquestrador: o escritor existe e executa comando com snapshot, mas a fiação automática em toda chamada não está ligada |
| Ledger adulterado/truncado é detectado (cadeia de hash, exit 3) | Forja impossível: mesmo usuário com shell pode reescrever o ledger recalculando a cadeia — é detectável/trabalhoso, não impossível |
| Juiz semântico com pedido literal, só rebaixa, fail-closed sem juiz | Juiz plugado em **tudo**: dispara nos caminhos previstos do gate, não em toda entrega |
| Suíte congelada/hasheada antes da implementação (armadilhas T-a…T-h) | Taxa de acerto do juiz em produção: medida só em conjunto rotulado pequeno |
| Leitura/escrita fora dos diretórios vigiados: modo sombra mede cobertura | Leitura detectada por snapshot: não é (atime não é confiável); leitura só entra registrada de fora |

Resumo honesto: gate **condicional e probatório** — prova o que viu,
mede parte do que não viu, não impede o que passa por fora dele.

## Requisitos

- Linux com GTK4, libadwaita e WebKitGTK 6. No Ubuntu/Debian:
  `sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-webkit-6.0`
- Conta no Muse (o login é feito por você, na primeira abertura)
- Opcional: OpenCode no PATH, pro A2A delegar missões; bubblewrap pro
  sandbox do trabalhador; Waydroid pro painel Android AFK

## Instalar

```sh
./install.sh
hella            # ou abra "Hella" no menu de aplicativos
python3 ~/.local/share/hella-app/a2a_server.py   # opcional, A2A
```

O `install.sh` copia app, UI, gate e skills pra
`~/.local/share/hella-app/`, cria o comando `hella` em `~/.local/bin/` e
a entrada no menu. Não pede sudo, não mexe em nada fora da sua home.

## Configuração (variáveis de ambiente)

- `HELLA_ANDROID_APP` — id do app Android monitorado no painel AFK
  (padrão: placeholder `com.exemplo.appafk`; troque pelo seu).
- `HELLA_TERMOS_PESSOAIS` — termos pessoais (nome, handle, projeto,
  separados por vírgula) que o scan de resíduo do `delegar.py` deve
  bloquear antes de enviar brief a outro modelo. Nunca hardcoded.
- `HELLA_SSH_SCRIPT` / `JUIZ_SSH_SCRIPT` — script SSH pra máquina onde
  roda o OpenCode (âncora do ledger e juiz real). Padrão
  `~/bin/hella-ssh.sh`; sem ele, essas funções falham fechado
  (`verification_unavailable`), nunca fingem sucesso.
- `HELLA_APP_DIR` — onde os scripts de `skills/economia-tokens` acham os
  módulos da raiz (padrão: a raiz deste repo).

## Estrutura

- `hella.py` — casca GTK, as duas webviews e a ponte JS
- `ui/full.html` — interface visível; `ui/index.html` — layout antigo
- `a2a_server.py` — servidor A2A local pro OpenCode
- `gate/` — gate do Protocolo Cérbero (intake, ledger, hook, saída, juiz)
- `lint-erros.py`, `gate_log.py`, `conferida_pos.py`, `prova_visual.py`,
  `verificacao_missao.py`, `inspector_brief.py` — verificação e métricas
- `bridge_health.py`, `dedup_eco.py`, `event_log.py`,
  `compact_matrix.py`, `mission_guard.py`, `task_recovery.py`,
  `roteador-modelos.py`, `arquivo_contexto.py`, `git_leitura.py`,
  `leitura_limitada.py`, `proxy_allowlist.py`, `rollback_missao.py`,
  `sandbox_bwrap.py`, `saude.py`, `validar-card.py`, `validar-skills.py`
  — apoio (leitura com teto, matriz de permissões, saúde de processos…)
- `skills/` — método em skills + planejador de delegação
- `teste-*.py`, `gate/teste_*.py`, `rodar-testes.py` — suíte
- `rust-core/` — protótipo do núcleo em Rust; ainda não substitui a
  casca Python

## Testes

```sh
python3 rodar-testes.py            # raiz + skills + gate, timeout por teste
python3 gate/tests/gate/runner.py --check-suite   # hashes da suíte: OK
python3 gate/tests/gate/runner.py --gate novo     # esperado: 10/13, exit 1
# (3 expected congelados codificavam furos já corrigidos; divergência
#  registrada em gate/DIVERGENCIA-SUITE-CONGELADA.md, não falha escondida)
python3 auditar-residuo.py . --termo "seu-nome" --termo "seu-projeto"
# hits esperados e justificativas: docs/auditoria-residuo.md
```

## Limites honestos

- A ponte é frágil por natureza: se o Muse mudar o DOM da página, algum
  seletor quebra e a interface pode congelar até ajustar.
- Widget embutido, tool cards, terminal e voz ponta a ponta ainda não
  atravessam de verdade.
- O WebKit é quem mais consome RAM.
- Use com a sua própria conta. Nada aqui coleta ou envia dado pra fora:
  o A2A é só localhost e o login fica nos cookies locais do WebKit.

## Licença

MIT — veja [LICENSE](LICENSE). Código e skills deste repo são do autor
do projeto, sob a mesma licença. Os tokens de design da interface foram
inspirados no DeepSeek Harness (MIT); nenhum código de terceiros é
vendorizado aqui.
