---
name: economia-tokens
description: >
  Economia de tokens ao orquestrar e delegar tarefas a agentes de código: o
  orquestrador quebra tarefa grande em subtarefas independentes, cada uma
  numa sessão/conversa separada (mesmo modelo repetido em paralelo é ok),
  integra resumo+prova. Tarefa principal passa pela conferida barata de um
  segundo modelo (só conferida: só problema gritante — detalhe pequeno olha
  também se tiver dado pessoal, vazamento pessoal é gritante por definição —
  diálogo até consenso). Qual modelo pra cada subtarefa (sempre o mais
  barato que ainda entrega), sessão nova curta, teto de brief, orçamento
  somado, compact, cooldown em 429 e quando NÃO gastar modelo caro nem
  delegar. Use sempre que for dividir tarefa, escolher modelo/provider,
  montar brief de operário, ou quando o usuário falar de token, cota,
  limite, modelo grátis/barato.
---

> Por que esta skill existe: economia mal entendida cortava a entrega, sessão longa deixava o trabalhador burro e caro, e ninguém conferia o plano de quem planejava. Aqui economia é teto de desperdício, nunca de execução; um modelo pensa/confere, outro executa, o orquestrador coordena e traz prova. Parte do Protocolo Cérbero (regras 4, 8, 9, 10 e 11).

# Economia de tokens — como o orquestrador comanda agentes de código

Critério nº 1, definido pelo usuário: **economia de tokens**. Roteamento
de modelos pra agentes de código sempre pela opção mais barata que ainda
entrega qualidade. Modelo caro/forte é exceção justificada, não default.
Economizar não é ficar burra: é gastar o token onde ele decide o resultado
(brief fechado, critério de pronto, prova) e não onde ele só repete histórico.

## De onde vieram as regras (evidência, não invenção)

- **Agente de código com modelo grátis/barato como cérebro, dinheiro só
  onde gera valor.** Assinatura cara não se justifica quando o modelo
  barato entrega a subtarefa; o gasto vai pra onde ele decide o resultado.
- **Paralelizar com modelo barato na subtarefa.** Agente forte no que
  decide, modelo barato documentando/executando o mecânico — desenho
  provado em uso, não teoria.
- **Quebrar e orquestrar, mesmo modelo repetido é ok.** Tarefa grande
  não vai inteira pra um modelo só: quebra em subtarefas, cada uma numa
  sessão separada, e o orquestrador integra — ver seção Orquestração.
- **Segundo modelo como conferente.** Tarefa principal passa por uma
  conferida barata antes de despachar: só problema gritante ou melhoria
  de alto impacto, diálogo curto até consenso. Ver seção Conferida.
- **Detalhe pequeno olha também se tiver dado do usuário.** Vazamento de
  dado pessoal (nome, handle, e-mail, caminho, projeto) é problema
  gritante **por definição**, mesmo sendo detalhe pequeno — a única
  exceção ao "detalhe pequeno, ignorar".
- **Skill = não reensinar (e não repagar) o workflow.** Procedimento
  repetido vira skill/brief salvo, não prompt novo a cada vez.
- **Segredo nunca no relatório nem no prompt.** Brief referencia só o
  nome da variável; valor nunca entra.
- **Sessão nova curta.** Sessão longa fica mais burra e queima mais
  token — uma missão, uma sessão. Já está no A2A (`ROTATION_RULE` em
  `a2a_server.py`): sem `--continue`/`--session`.
- **Free gira e acaba.** Catálogo gratuito troca modelos em semanas e
  tier pequeno morre numa missão de agente (dezenas de chamadas).
  Cota free é recurso que oscila: tratar como tal, com fallback e
  cooldown, nunca retry cego.

## A decisão em 30 segundos

Antes de despachar qualquer missão, rode o planejador (não despacha nada,
não lê chave, não faz rede):

```bash
# tarefa grande / várias frentes: plano de quebra + ondas + conferida
python3 skills/economia-tokens/scripts/orquestrar.py "sub 1; sub 2; depois integrar" --porque "por que decidi assim" --brief-conferida
python3 skills/economia-tokens/scripts/orquestrar.py "tarefa" --sub "sub 1" --sub "sub 2" --dep 2:1
# missão única e fechada: roteamento direto (--principal força a conferida)
python3 skills/economia-tokens/scripts/delegar.py "descrição da missão"
python3 skills/economia-tokens/scripts/delegar.py --brief brief.md [--sensivel] [--cooldown openrouter,nvidia]
```

Ele consolida o que já existe — não duplica: catálogo/cadeia/privacidade de
`roteador-modelos.py`, teto/compact/matriz de
`compact_matrix.py`. Saída: papel, modelo escolhido,
fallback pra 429, teto de brief e se o brief cabe. `--pago-ok` só com OK
explícito do usuário pra gastar. Antes da matriz roda o inspector
determinístico (`inspector_brief.py`, padrão Goose
sem juiz LLM): download-e-executa/exfiltração/ler segredo no brief =
`nao_delegar`; download/clone/install/loop sem teto/repetição = aviso em
`inspector_avisos`. Proibição nomeada ("sem sudo, nunca curl|sh") não
conta nem no inspector nem na matriz — negação vale no mesmo segmento.

## Orquestração: quebrar, delegar em paralelo, integrar

O orquestrador coordena, não uma despachante de missão única. Tarefa
grande **não vai inteira pra um modelo só**: ela quebra em subtarefas, cada
uma numa **sessão/conversa separada** do OpenCode, e integra os resultados.
Pode ser o **mesmo modelo em várias sessões paralelas** — esperado e
desejado (critério do usuário). O que não se repete é contexto:
cada sessão nasce limpa, curta, com brief autocontido e teto próprio.
Economia vem disso: contexto pequeno por sessão (nada de histórico
re-enviado), paralelismo de verdade, modelo barato por subtarefa — e a
O orquestrador só recebe **resumo + prova** de cada operário, nunca o transcript/
raciocínio inteiro dele.

**Como quebrar (critérios):**
- **Independência primeiro:** subtarefas que não leem o resultado uma da
  outra rodam na mesma onda, em paralelo. Quem depende (integrar, usar o
  parser corrigido, consolidar) vai pra onda seguinte, com a dependência
  declarada no plano (`--dep 4:1,2,3`).
- **Granularidade:** uma subtarefa = um resultado verificável (bug corrigido
  + teste, screenshot revisado, log resumido). Quebrou demais (fragmento sem
  prova própria) = overhead de brief/sessão; quebrou de menos = contexto
  gigante numa sessão só. Na dúvida, 3–5 subtarefas por tarefa grande.
- **Quando NÃO quebrar:** tarefa pequena e fechada (1 bug, 1 resumo) vai
  direta, 1 sessão — o `orquestrar.py` já devolve `delegar_direto`. Também
  não quebra o que é sequencial por natureza (diagnóstico que decide o
  próximo passo): aí é missão única ou ondas com dependência total.
- **Brief de cada subtarefa** continua fechado e autocontido (objetivo,
  arquivos exatos, critério de pronto com prova, o que NÃO fazer). Operário
  não recebe a tarefa inteira nem o plano dos irmãos — só a fatia dele.
- **Orçamento total = soma dos tetos** das subtarefas **+ teto da
  conferida** (quando obrigatória, ver abaixo). Teto é limite de brief por
  sessão, não meta: brief que aponta arquivo gasta uma fração. Se a soma
  estourar o razoável pra tarefa, a quebra está errada — juntar subtarefa
  mecânica ou cortar escopo, não subir teto.
- **Fan-out com teto por provider:** paralelo sim, enxurrada não. Máx. ~3
  sessões simultâneas no mesmo provider free (RPM/cota derruba todas
  juntas); onda maior executa em lotes. 429 numa subtarefa = provider em
  cooldown + re-fila em sessão nova no fallback; as outras ondas não param
  e ninguém faz retry cego.
- **Integração e verificação são da orquestradora:** conferir resumo+prova
  de cada subtarefa, resolver conflito entre resultados, rodar a prova
  final. Subtarefa sem prova não passa — volta pra sessão nova com o que
  faltou. Subtarefa bloqueada (segredo/matriz deny) trava o plano inteiro:
  nada despacha pela metade.

Exemplo (saída do `orquestrar.py`): "arrumar a interface" →
#1 corrigir bug do botão + teste (código, modelo free barato, teto 12k),
#2 revisar screenshot do layout (visão, modelo free de visão, 4k) e
#3 resumir log da noite (pequeno, modelo free leve, 4k) em paralelo na onda 1;
#4 integrar tudo + teste final (código, modelo free barato, 12k) na onda 2,
dependendo de 1,2,3. Orçamento: subtarefas 32k + conferida 2k = 34k,
mesmo modelo repetido em 3 sessões operárias + 1 de conferida — e está correto.

## Conferida do segundo modelo: só por cima

Tarefa principal não despacha nem entrega sem a conferida do segundo modelo
(critério do usuário). Ele é
o **segundo orquestrador só de conferida**: não executa, não revisa linha a
linha, não reescreve o plano. Conferida por cima, barata por desenho:

- **Momento: antes de despachar** (etapa 0 do plano), conferindo plano +
  decisão. Conferir plano custa quase nada; refazer execução custa a
  missão inteira. Segunda conferida antes de entregar só se o resultado
  divergiu do plano conferido — automática, não, é gasto sem risco novo.
- **Brief curto e fechado** (teto 2k tokens, gerado por
  `orquestrar.py --brief-conferida` / `delegar.py --principal`): o plano
  resumido (quebra, modelos, tetos, ondas) + **o porquê do orquestrador** (2-3
  linhas: "porque eu decidi fazer isso") + instrução explícita: só apontar
  problema **gritante** (erro que quebra, risco real, desperdício grande)
  ou melhoria de alto impacto; detalhe pequeno e gosto, ignorar —
  **exceto se tiver dado do usuário** (critério do usuário): qualquer dado
  do usuário no plano/brief/código revisado — dado pessoal, nome, handle,
  e-mail, caminho pessoal, nome de projeto do usuário, resíduo pessoal em mock/
  exemplo — é gritante por definição, mesmo detalhe pequeno, e o
  conferente sempre aponta.
- **Scan local antes da conferida:** o `delegar.py` roda uma checagem
  barata de padrões pessoais óbvios (e-mail, @handle, nome/identificadores
  e projetos do usuário, caminho absoluto de usuário, telefone, CPF) sobre plano +
  porquê **antes** de montar o brief. Achou resíduo: a conferida sai
  `bloqueada_por_dado_pessoal`, o brief vira "NÃO ENVIAR" sem ecoar o
  resíduo (senão o dado vazaria pro conferente na própria conferida) e
  a ordem é genericizar e replanejar. No plano de delegação o resíduo
  também é sinalizado (`residuos_pessoais`, só o tipo, nunca o valor) e
  força `sensivel` (só zero-retention).
- **Resposta curta, formato fechado** (máx. 300 tokens): `OK — sem problema
  gritante.` ou `GRITANTE: ... | impacto: ... | sugestão: ...` /
  `MELHORIA: ... | ganho: ...`. OK = aprovação curta e despacha; nada mais
  se gasta. Silêncio/aprovação curta é o resultado esperado na maioria.
- **Se apontar gritante: diálogo até consenso.** O orquestrador se explica (o
  porquê da decisão), o conferente responde, **máx. 2 rodadas curtas** (teto
  1k por rodada) — diálogo longo queimando token é o oposto da ordem.
  Consenso fechado, o que for refeito **volta pro plano de orquestração**
  (re-quebra/re-roteia) antes de despachar qualquer onda. Sem consenso em
  2 rodadas: o orquestrador decide, registra a divergência e segue — ou escala pro
  usuário se o risco for dele (publicar, gastar, apagar).
- **Modelo:** modelo barato da cadeia, sessão nova curta
  separada das operárias. Conferente em cooldown → próximo free da cadeia;
  conferida **nunca** usa pago sem `--pago-ok`, e em tarefa principal ela
  não é pulada por falta de modelo — espera o reset.
- **Orçamento:** o teto da conferida (2k) entra no orçamento total da
  tarefa. Rodadas de diálogo só existem se houver gritante, e são teto,
  não meta.

**Obrigatória:** tarefa principal — quebrada em subtarefas, decisão
arquitetural/estratégica, migração, redesenho, antes de publicar/entregar
algo que o dono vai aprovar. O `orquestrar.py` inclui automática quando
há quebra (≥2 subtarefas) ou palavra de decisão; `--principal` força.
**Dispensável:** subtarefa mecânica (título, resumo, classificação), tarefa
pequena e fechada de 1 sessão — aí a conferida custaria mais que o risco
que cobre. `--sem-conferida` dispensa explicitamente, com o motivo no plano.

## Gate de saída, DoD e conferida pós-execução

A hierarquia canônica fica nas instruções permanentes do projeto (não duplicar aqui).
Conclusão = pedido × execução × evidência; claim sem evidência
compatível vira parcial/bloqueado, nunca rótulo cheio.

**DoD / `prova_exigida` (brief de delegação e tarefa estruturada):**
antes de executar/delegar, 1 linha com resultado + prova exigida por
tipo; brief sem o campo não despacha como tarefa estruturada e o
status máximo da entrega é parcial.

| Tipo | `prova_exigida` mínima |
|---|---|
| Vídeo/mídia | arquivo acessado + frames/áudio inspecionados com timestamp |
| UI | alteração + estado/screenshot no ambiente-alvo (log não basta) |
| Código | diff + teste pertinente com resultado (exit code) |
| Conta/estado | leitura fresca da fonte primária nesta sessão |
| Design | referência primária examinada + requisitos conferidos |
| Relatório | cobertura de todos os tópicos pedidos |

**Checkpoint em transição de etapa** (aquisição → análise →
implementação → teste → entrega): evidência da etapa corresponde ao
tipo esperado antes de avançar? Proxy (resumo antes de inspecionar,
quantidade inferida, teste local como prova de tela, estado antigo
como atual) = interromper e corrigir, não acumular etapa não
verificada como concluída.

**Delegação não transfere responsabilidade** (já valia na integração
acima, aqui é o contrato): worker devolve resultado + prova +
limitações; o orquestrador valida contra a `prova_exigida` antes de fechar.
Resumo sem prova não fecha missão que exige comprovação — rejeita e
rotula parcial.

**Gate de saída com ledger (correção do conferente):** status
é **calculado**, não auto-rotulado. O orquestrador produz artefato, registra
a prova no ledger e mapeia entregável — não escreve "feito".
Mecanismos em `gate/` (README lá): `intake.py`
congela/hasheia a lista de entregáveis do pedido literal antes do
trabalho (sem lista = parcial `no_deliverables`); `ledger.py` é o
escritor-hook do JSONL append-only com cadeia `prev_hash` (schema v2,
`prova_ref` = seq de evento, texto livre rejeitado; cadeia quebrada =
exit 3 `ledger_tampered`); `gate_saida.py` re-hasheia artefato na
saída (mtime nunca é critério; `touch` sem mudança de hash não conta
criação; leitura registrada conta p/ análise), deriva status de
lista×ledger com `reason_code` padronizado, fail-closed exit 2
`verification_unavailable`, relatório gerado da função com texto do
agente como comentário não confiável. Recibo externo (message-id)
p/ entregável `message`/`external_state`; `answer` não exige arquivo
inútil. `pause.py`: temas pausados suprimem cobrança (`request`),
nunca relato de erro (`report`). `judge.py`: pacote montado por
script com pedido literal verbatim+hash; sem disparo p/ claim já
rebaixado mecanicamente. Suíte congelada/hasheada antes da
implementação em `gate/tests/gate/` (baseline gate antigo: 9/9
armadilhas passavam; novo: 13/13 — T-c/T-g com juiz mock rotulado).
Limites honestos: hook ainda não ligado a cada tool-call da
orquestradora e juiz real ainda não plugado (interface pronta);
máquina de usuário único = forja detectável, não impossível;
artefato existente/plausível que não satisfaz o pedido só o juiz com
pedido literal pega, com taxa de erro medida, sem promessa de zero.
Economia nunca suprime verificação.

**Lint textual (poda por nível):**
`lint-erros.py` — bloqueante só
estrutura/estado/ledger/segurança (12 ids, teto ≤12); E36–E41
textuais e E45-como-prova-de-feito são **advisory** (aviso não
bloqueia status; ler os avisos mesmo assim). Regra nova nasce
advisory; bloqueante nova só com fixture que falha sem ela +
incidente real + troca dentro do teto. E42: brief estruturado sem
`prova_exigida` falha no lint e no `delegar.py --brief`. E43 +
`gate_log.py`: log estruturado, segredo/prompt recusados.

**Conferida pós-execução por gatilho de risco** (além da conferida
pré-despacho acima; consenso 2 contra 1 — Gemini+ChatGPT gatilho,
Nemotron preferia retrospectiva): obrigatória antes de fechar tarefa
de UI, mídia, conta/estado, mutação externa, reabertura de erro ou
reprovação do gate. Juiz (modelo barato da cadeia, free primeiro)
recebe só: pedido literal + provas/tool calls da sessão + rascunho
final. Pergunta única: "Identifique requisito do pedido não cumprido
e afirmação do rascunho que ultrapasse a evidência. Não aceite
narrativa como prova. Responda só problemas concretos ou SEM
PROBLEMAS IDENTIFICADOS." Máx. 2 rodadas; tarefa trivial/comando
simples não passa por juiz. Gatilho automatizado (2026-12-24, loop 24h
rodada 3): `conferida_pos.py decidir|brief|veredito`
— decide obrigatoriedade (exit 2 = juiz obrigatório; flag dura vence
trivial), monta o brief fechado recusando cara de chave, parseia o
veredito e registra `reprovacao_juiz` no gate_log com `--registrar`.
Lint E44: registro `conferida*.json` obrigatório fechado sem
`veredito_juiz` falha. Limite declarado: o despacho do juiz continua
sessão nova curta do OpenCode (free primeiro); o script não faz rede.

**Prova visual repetível (UI):** screenshot solto não fecha tarefa de
UI. Par antes/depois na mesma superfície/tamanho + manifesto via
`prova_visual.py registrar ANTES DEPOIS --tarefa
T --superficie "..." --esperado mudou|igual [--ignorar x,y,w,h]
[--diff-out diff.png]` : sha256 dos
dois PNGs, diff de pixels com tolerância/limiar, região ignorável
(relógio/cursor), reprovado também grava. `verificar` recalcula
hash+diff (arquivo trocado/manifesto adulterado falha); lint E45
audita `prova-visual*.json` fechado sem par ou com veredito
contraditório. Limite declarado: diff prova que mudou, não que mudou
certo — ler antes/depois/diff continua obrigatório; captura segue na
superfície real (SSH/browser), script não captura nem instala nada
no ambiente do usuário.

**Métricas e poda:** registrar via
`python3 gate_log.py registrar --tipo <tipo>
--sessao <id> --tarefa <id> [--regra E37] [--detalhe ...]
[--prova-tipo teste --prova-ref "..."]` em
`metricas-gate.jsonl`. Tipos:
`bloqueio_lint|reprovacao_juiz|correcao_dono|conclusao_aprovada|
conclusao_parcial` — conclusão também registra (é o denominador).
`gate_log.py resumo` mede a taxa de falsa conclusão = tarefas com
correção/reprovação ÷ tarefas com conclusão aprovada (bloqueio de
lint é prevenção, fica fora; sem denominador a taxa é `null`, nunca
0 inventado). Registrar todo bloqueio do gate, reprovação do juiz,
correção do usuário sobre rótulo/entrega e conclusão de tarefa
estruturada. Poda quinzenal: avaliar utilidade/cobertura/falsos
positivos de cada regra; regra duplicada funde, regra morta sem
fixture nem disparo sai — mas preventiva que cobre erro real não sai
só por 0 disparos.

## Roteamento: qual modelo pra qual missão

Ordem de preferência (a mais barata que entrega): **free sem chave →
free com cadastro confirmado → pago barato**. Confirme o cadastro no
seu setup (`opencode models` + `opencode auth list`, só nomes) antes de
rotear: provider sem cadastro = erro + missão refeita = token dobrado.
Modelo que só está no catálogo como pesquisa fica fora da cadeia até
cadastrar e reconfirmar. Dentro do free, privacidade desempata
(zero-retention > retém 30d > host > trial > treina).

| Missão | Papel | Modelo (exemplo de catálogo — confira o seu) | Por quê |
|---|---|---|---|
| Bug, feature, script, teste, config | `codigo` | modelo free barato, zero-retention, sem chave | operário provado em uso |
| Título, resumo, classificação, extração mecânica | `pequeno` | modelo free leve | modelo pequeno basta; forte aqui é desperdício |
| Screenshot, layout, OCR, documento visual | `visao` | modelo free de visão (zero-retention) → alternativa de visão | visão sem pagar; trial só se não for sensível |
| Auditoria, varredura, documento grande | `longo` | modelo free de contexto longo (zero-retention) | contexto longo free; teto de brief maior (abaixo) |
| Resto / geral | `geral` | modelo free barato | default barato e provado |
| Sensível (credencial, dado pessoal, conversa) | qualquer + `--sensivel` | só zero-retention | sem exceção; se o brief tem segredo de verdade, **não delega** |

Fallback em 429: marcar o provider em **cooldown até o reset** e re-despachar
em sessão nova no próximo da cadeia (brief original + o que já foi feito).
Nunca retry cego no mesmo provider: alguns contam tentativa falha na cota.
A ferramenta de agentes não tem fallback nativo entre providers — quem roteia é o orquestrador.

Pago só quando: free em cooldown em tudo que serve **e** a missão não
pode esperar, ou qualidade free já falhou 1x na mesma missão.
`--pago-ok` sozinho não cria conta; pago só entra depois de cadastrar +
reconfirmar. Sem `--pago-ok` do usuário, não gasta — espera o reset ou
avisa.

## Tetos e compact (onde o token vaza)

- **Sessão nova curta por missão, sempre.** Sessão longa reenvia o histórico
  inteiro a cada passo: maior ralo de TPM/cota e causa nº 1 de operário burro.
- **Teto de brief por tipo** (`compact_matrix.py`): simples 4k, código 12k,
  feature 20k, auditoria 32k tokens; aviso a 75%. Brief **aponta** arquivo
  (caminho + trecho), não cola arquivo inteiro. Estourou: compact extrativo
  determinístico (início + títulos + linhas-chave + fim, omissão declarada)
  ou quebrar a missão em duas — nunca mandar o despejo.
- **Brief autocontido e fechado:** objetivo, arquivos exatos, critério de
  pronto com prova (teste/log/print), o que NÃO fazer, onde reportar.
  Operário não precisa do histórico do projeto; precisa da tarefa. Brief bom
  é o token mais bem gasto da missão.
- **Saída curta:** diff/arquivo + resumo, não despejo de código na sessão.
  `small_model` barato pra título/resumo interno do OpenCode.
- **Fan-out paralelo com teto por provider** (ver Orquestração): sessões
  separadas em paralelo são o desenho — inclusive mesmo modelo repetido.
  O limite é concorrência no mesmo provider free (~3 simultâneas): acima
  disso, lotes por onda, senão o RPM derruba todas juntas.
- Compactação do OpenCode: `auto + prune` com `limit.context` declarado por
  modelo (sem limit, compact fica cega) — fragmento pronto em
  `roteador-modelos.py --config`, só com `{env:NOME}`, nunca valor de chave.

## Quando NÃO delegar / NÃO gastar

- Segredo no brief (chave, senha, `.env`, cofre): não é missão de operário,
  nem free nem pago. Referenciar só o **nome** da variável.
- Matriz deny (`compact_matrix.py`): sudo, `rm -rf`, farm/Waydroid, publicar,
  instalar pacote, ler segredo → reescrever a missão ou pedir aprovação.
  Ask (excluir, git escrita, download, restart) → aprovação antes.
- Tarefa que o orquestrador resolve com 1 leitura/comando: delegar custa brief +
  sessão + leitura de relatório. Operário é pra trabalho longo/paralelo.
- Modelo forte pra tarefa mecânica, contexto de 1M pra brief de 4k, reasoning
  sempre-ligado pra resumo: desperdício clássico, o planejador já evita.
- Multiplicar conta pra furar limite: nunca. Rodízio é entre providers.

## Medir pra economizar de verdade

Registrar por missão: modelo/provider, papel, tokens do brief, erro
429/401/404, se entregou de primeira. Fonte já existente: `opencode.db`
(`session_v2`: modelo/tokens/custo da última sessão, leitura somente) exposto
no A2A. Em uma semana o registro diz qual tier sustenta o uso real — número
de blog não sustenta. Se um modelo free falhar 2x seguidas no mesmo papel,
rebaixar na cadeia e anotar aqui com data.

## Manutenção do catálogo

Lista free gira toda semana. Antes de cadastrar modelo novo ou confiar num
id: `opencode models` no ambiente e console do provider (vale o console).
Atualizar `CATALOGO`/`VERIFICADO`/`CONFIRMADO_CADASTRO`/
`PROVIDERS_CADASTRADOS` em `roteador-modelos.py` — esta skill e o
`delegar.py` leem de lá, fonte única. Chaves: só nome de variável
(`OPENROUTER_API_KEY`, `NVIDIA_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`…)
em `{env:...}`; valor nunca no chat, no git, no brief ou nesta skill.
Modelo observado ≠ modelo roteado: listado sem privacidade/contexto/papel verificados fica fora da rota até verificar.

## Padrões destilados do Superpowers (sem instalar)

Padrões destilados do Superpowers (obra/superpowers,
MIT) mesmo gastando mais token — padrão reescrito, código nosso em
`verificacao_missao.py`, **nada instalado** (hook
SessionStart soberano compete com o modus operandi; auto-update sem pin
é supply-chain). O que entrou, e o limiar de cada um:

- **Gate de verificação executável** (verification-before-completion):
  missão A2A que alterou arquivo e não mostrou prova fresca
  (teste/lint/print/exit 0) **não fecha** — vira `failed(verification)`
  com saída preservada. Só texto sem diff fecha marcado
  `unverified_text`: resumo de operário não é fato provado. Lint E35
  trava regressão. Queimar token aqui vale: review e prova são onde o
  token decide o resultado.
- **Review pós em passada única spec+qualidade**, com packet pré-gerado
  (`review_packet`: arquivos, prova, riscos, checklist — sem prompt
  inteiro). Obrigatória acima do limiar SDD (>3 arquivos ou risco
  alto); abaixo, conferida curta só-gritante continua bastando.
  Conferida pré (plano) e review pós (resultado) não duplicam.
- **Debugging sistemático 4 fases** em missão de bug: reproduzir →
  isolar → hipótese testável → fix mínimo + lint. Sem conserto antes
  de causa raiz (`debugging_brief()` gera o brief).
- **Plan gate**: passo de plano sem path exato ou sem verificação
  declarada não despacha (`plan_gate()`).
- **Não destilado:** bootstrap obrigatório, worktree sempre, TDD pra
  tudo (só bug/feature acima do limiar), brainstorming pra tarefa
  clara (só ambiguidade grande: parar e apresentar alternativas),
  finishing-branch automático (publicar exige aprovação exata).
- **Hierarquia em conflito:** "para" do usuário > teto de tokens >
  loop de review/TDD. Scan anti-resíduo roda antes de qualquer
  review externo. Padrão que nunca pegar nada sai na poda (erro→lint).

## Inferências (não vieram do usuário — validar com uso)

- A classificação automática de papel por palavra-chave no `delegar.py`, a
  quebra heurística do `orquestrar.py` (separadores `;`/lista e "depois/
  integrar" = dependência), o teto de ~3 sessões simultâneas por provider
  free e a ordem "sem chave antes de com chave" são desenho nosso sobre o
  catálogo do ambiente; ajustar se o uso mostrar outro padrão. Quebra e
  dependência de verdade quem decide é o orquestrador no brief — o script só
  planeja e confere.
- A conferida em si é critério do usuário; os números dela são desenho nosso: teto
  de brief 2k, resposta máx. 300, diálogo máx. 2 rodadas de 1k, momento
  "antes de despachar" e o gatilho automático (quebra ≥2 ou palavra de
  decisão/arquitetura). Se a conferida virar carimbo que nunca pega nada
  — ou ruído que sempre inventa gritante — ajustar teto/formato ou podar,
  pela regra erro→lint.
- Os tetos 4k/12k/20k/32k vieram do `compact_matrix.py` (evidência de
  harness/context-rot citada lá), não de número ditado pelo usuário.
- Quais providers estão cadastrados é fato do seu setup, não desta skill: confirme antes de rotear; o resto é inferência pendente.
