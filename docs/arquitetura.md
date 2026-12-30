# Arquitetura — mapa do projeto

Este repo tem duas metades que se alimentam: um **app desktop** (a
interface própria na frente do Muse + delegação local) e um **método**
(o Protocolo Cérbero: regras, gate, lint e skills pra assistente não
entregar parcial como pronto — ver
[protocolo-cerbero.md](protocolo-cerbero.md)). O app é onde o método
roda no dia a dia; o método é o que impede o app — e o assistente — de
mentir sobre o próprio estado.

## Mapa

```
┌─────────────────────────────────────────────────────────────┐
│ hella.py (GTK4 + WebKitGTK)                                 │
│  webview visível: ui/full.html (sidebar, composer, cards,   │
│    painel de agentes/A2A, painel Android AFK)               │
│  webview escondida: muse.ai real, cookies persistentes   │
│  ponte JS injetado: envia, extrai mensagens, reconcilia eco,│
│    clica no elemento real (opções/aprovações/artefatos)     │
│  bridge_health.py: alarme de ponte degradada por probe      │
│  dedup_eco.py: reconciliação do eco local × mensagem real   │
└──────────────┬──────────────────────────────────────────────┘
               │ status/missões (localhost)
┌──────────────▼──────────────────────────────────────────────┐
│ a2a_server.py (só stdlib, 127.0.0.1:8317, Bearer)           │
│  JSON-RPC: SendMessage/GetTask/CancelTask + SSE             │
│  cada missão = `opencode run` subprocesso, sessão nova      │
│  compact_matrix.py: teto de brief/compact, matriz deny/ask  │
│  mission_guard.py: snapshot/diff da missão, env saneado     │
│  sandbox_bwrap.py + proxy_allowlist.py: isolamento do       │
│    trabalhador e saída de rede por allowlist                │
│  rollback_missao.py, task_recovery.py: desfazer/recuperar   │
│  verificacao_missao.py: missão sem prova não fecha          │
│  event_log.py: auditoria JSONL sem prompt/token             │
└──────────────┬──────────────────────────────────────────────┘
               │ planeja/confere (não despacha)
┌──────────────▼──────────────────────────────────────────────┐
│ skills/economia-tokens/scripts/                             │
│  delegar.py: papel, modelo barato, teto, conferida, scan    │
│    de resíduo pessoal antes do brief                        │
│  orquestrar.py: quebra em subtarefas, ondas, orçamento       │
│  roteador-modelos.py (raiz): catálogo, privacidade, cadeia  │
└─────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────┐
│ gate/ — Protocolo Cérbero, parte mecânica                   │
│  intake.py: entregáveis congelados/hasheados do pedido      │
│  ledger.py: JSONL append-only, cadeia de hash               │
│  hook.py: executa comando, snapshot hash, detecta escrita,  │
│    âncora externa do ledger                                 │
│  gate_saida.py: re-hash na saída, status calculado          │
│  judge.py/juiz_real.py: juiz semântico que só rebaixa       │
│  pause.py: pausa determinística (cobrança × relato)         │
│  sombra.py: mede cobertura do que o gate não vê             │
│  tests/gate/: suíte congelada (fixtures/expected/hash)      │
│ lint-erros.py: erro que já quebrou vira checagem com fixture│
│ gate_log.py/conferida_pos.py/prova_visual.py: métricas,     │
│   juiz pós-execução por risco, prova visual antes/depois    │
│ skills/: método em formato de skill (ver README)            │
│ auditar-residuo.py: varredura antes de publicar             │
└─────────────────────────────────────────────────────────────┘

Apoio: leitura_limitada.py (leitura com teto em tudo — arquivo gigante
ou FIFO não trava nem estoura memória), arquivo_contexto.py (contexto
de projeto por allowlist), git_leitura.py (git somente leitura),
inspector_brief.py (brief perigoso não delega), saude.py (saúde de
processos/memória por categoria), validar-card.py/validar-skills.py
(contratos do card A2A e das skills), rodar-testes.py (suíte única com
timeout e exit code honesto), rust-core/ (protótipo de núcleo em Rust,
ainda não substitui a casca Python).
```

## Fluxo de uma missão ponta a ponta

1. **Pedido.** O dono pede algo na interface (ou o orquestrador recebe
   uma tarefa estruturada). Escopo é o que foi nomeado; entregáveis são
   congelados no intake do gate com hash do pedido literal.
2. **Plano + conferida.** Tarefa grande é quebrada em subtarefas
   independentes (`orquestrar.py`), cada uma com brief fechado e
   `prova_exigida`. Antes de despachar, um segundo modelo confere o
   plano por cima (só gritante; resíduo pessoal é gritante por
   definição) — o scan local roda antes, pra dado pessoal nem chegar
   ao conferente.
3. **Execução.** Cada subtarefa roda em sessão nova e curta do agente
   de código, via A2A local, com teto de contexto, matriz de permissões
   (sudo/publicar/segredo = negar ou pedir aprovação), sandbox e proxy
   por allowlist quando aplicável. O hook do gate registra eventos no
   ledger com cadeia de hash e detecta escritas por snapshot.
4. **Retorno com prova.** O trabalhador devolve resumo + prova +
   limitações — nunca transcript inteiro. Missão que alterou arquivo
   sem prova fresca não fecha (`verificacao_missao.py`).
5. **Saída.** O gate re-hasheia os artefatos, cruza lista congelada ×
   ledger e **calcula** o status. Claim que ultrapassa a evidência é
   rebaixado; parcial é chamado de parcial. Por gatilho de risco, um
   juiz pós-execução lê pedido literal + provas + rascunho.
6. **Relatório.** Feito / faltando / precisa-do-dono, com prova
   (arquivo, contagem, exit code, screenshot). Erro novo vira
   lint/teste com fixture; métricas do gate alimentam a poda de regras.

## O que é genérico e o que você troca pelo seu setup

**Genérico (adota como está):** gate inteiro, lint e fixtures,
`auditar-residuo.py`, skills de método, planejador de delegação
(roteamento por papel/teto/conferida), leitura com teto, matriz de
permissões, runner de testes, a ponte de duas webviews como desenho.

**Troque pelo seu setup:**

- **Modelos e providers** em `roteador-modelos.py` e nos papéis da
  skill `economia-tokens`: catálogo gira toda semana; confira cadastro
  real (`opencode models` + auth) antes de rotear. Modelo observado ≠
  modelo roteado.
- **Termos pessoais** do scan de resíduo: `HELLA_TERMOS_PESSOAIS`
  (nome, handle, projetos) — nunca hardcoded no repo.
- **Máquina do agente de código**: `HELLA_SSH_SCRIPT`/`JUIZ_SSH_SCRIPT`
  apontam pro seu script SSH; sem ele, âncora e juiz real falham
  fechado.
- **App Android monitorado**: `HELLA_ANDROID_APP` (padrão é placeholder).
- **Identidade visual e textos da UI** (`ui/full.html`): nome, saudação
  e exemplos são genéricos de propósito.
- **Regras só-texto** do Protocolo Cérbero (hierarquia, tema fechado):
  vivem nas convenções do seu assistente; este repo documenta e
  implementa a parte mecânica.

## Limites da arquitetura (honestos)

- A ponte depende do DOM do muse.ai: mudou o layout, algum seletor
  quebra até ajustar. `bridge_health.py` alarma a degradação, não a
  impede.
- Sem API oficial, widget embutido/tool cards/voz ponta a ponta não
  atravessam de verdade pela interface local.
- O gate é condicional e probatório: prova o que viu, mede parte do
  que não viu (modo sombra), não impede o que passa por fora dele.
  Detalhes em [protocolo-cerbero.md](protocolo-cerbero.md) e
  `gate/README.md`.
- A2A é localhost com token; não foi desenhado pra exposição em rede.
