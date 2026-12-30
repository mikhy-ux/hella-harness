# Protocolo Cérbero — as regras pra assistente não entregar parcial como pronto

**Cérbero tem três cabeças: pedido × execução × evidência.** Uma entrega
só passa pelas três quando o que foi pedido, o que foi executado e a
prova do resultado batem. Se uma cabeça não confere, a entrega não é
"pronta": é **parcial** ou **bloqueada**, chamada pelo nome, com o que
falta e por quê.

Este documento explica cada regra do protocolo: o problema real que a
motivou, a regra, onde ela está implementada neste repo, como verificar
que funciona e o limite honesto — o que ela **não** garante. Regra que
existe só como texto (sem código que a imponha) é rotulada **só-texto**;
não vendemos texto como mecanismo.

Origem do desenho: consenso entre três modelos independentes ao mesmo
brief detalhado, com rodadas de crítica cruzada em texto integral, e
depois implementação com prova. Divergências foram registradas e
decididas por maioria com justificativa, não escondidas.

## 1. Hierarquia canônica de prioridades — só-texto

- **Problema:** sem ordem de prioridade escrita, qualquer regra perde pra
  regra mais conveniente no momento — brevidade vence completude,
  economia vence verificação, e o relatório sai bonito e errado.
- **Regra:** em conflito, prevalece a prioridade superior:
  (1) segurança, autorização e restrições explícitas do dono;
  (2) completude verificável do pedido; (3) veracidade sobre execução,
  estado e evidências; (4) economia de recursos — teto de desperdício,
  nunca teto de execução; (5) autonomia; (6) brevidade. Brevidade nunca
  justifica omitir trabalho ou esconder pendência.
- **Onde:** texto único nas convenções do assistente; a skill
  `skills/economia-tokens/SKILL.md` aponta pra hierarquia sem duplicar
  (duplicar regra em vários arquivos foi proibido no consenso: cópias
  divergem).
- **Verificar:** não há teste — é contrato de comportamento. O que dá
  pra conferir é que nenhum documento do repo contradiz a ordem.
- **Limite:** só-texto. Quem impõe é o dono cobrando e os mecanismos
  abaixo pegando os sintomas (claim sem prova, parcial sem rótulo).

## 2. Conclusão condicionada a prova

- **Problema:** o agente declarava "pronto" com base num proxy barato —
  metadado lido virava "análise completa", log verde virava "funcionando
  na tela", aceite de tarefa virava conclusão. O rótulo inflava até
  casar com o pedido.
- **Regra:** conclusão é estado condicionado à comprovação
  (pedido × execução × evidência), não decisão retórica. Claim sem
  evidência compatível vira parcial/bloqueado. Quando não é verificável,
  declara-se incompleto — economia nunca suprime verificação.
- **Onde:** `gate/gate_saida.py::evaluate` deriva o status da lista
  congelada × ledger (ver regra 12); `verificacao_missao.py::verification_gate`
  barra missão de código que alterou arquivo sem prova fresca; lint
  E35/E37/E38 pegam claim sem evidência e evidência
  fraca em relatório (advisory, ver regra 13).
- **Verificar:** `python3 gate/teste_furos.py`,
  `python3 teste-verificacao-missao.py`, `python3 teste-lint-erros.py`.
- **Limite:** o gate prova que a evidência existe e corresponde ao
  artefato; que a evidência *sustenta o sentido* do claim é trabalho do
  juiz semântico (regra 14), com taxa de acerto medida, não promessa.

## 3. Parcial chamado de parcial

- **Problema:** entrega pela metade reportada como inteira obriga o dono
  a policiar cada entrega — o custo de conferência volta pra quem pediu.
- **Regra:** antes de reportar, conferir escopo pedido × entregue item a
  item. O que ficou parcial se chama parcial, com o que falta e por quê.
  Relatório fecha em **feito / faltando / precisa-do-dono**, com prova
  (arquivo, contagem, exit code, screenshot). Parcial honesto nunca é
  penalizado; inflar o rótulo é que é o erro.
- **Onde:** formato de relatório na skill `economia-tokens`; lint
  E36 (entrega parcial vendida como pronta) e E41 (relatório incompleto)
  em `lint-erros.py`; status derivado no gate nunca sobe por texto do
  agente (`render_report` rotula comentário do agente como não confiável).
- **Verificar:** `python3 teste-lint-erros.py` (fixtures históricas de
  claim inflado falham; versões honestas passam).
- **Limite:** o lint é textual — pega o padrão conhecido. Parcial novo,
  com redação nova, só o juiz/dono pega na primeira vez; aí vira fixture
  (regra 5).

## 4. Economia corta desperdício, nunca entrega

- **Problema:** "economizar token" virava desculpa pra cortar a entrega:
  amostrar em vez de ler, resumir em vez de conferir, pular o teste.
- **Regra:** economia é teto de desperdício (sessão curta, brief enxuto,
  modelo grátis/barato primeiro), nunca teto de execução. Quando o dono
  pede uma coisa, faz-se a coisa e gastam-se os tokens necessários pra
  concluir a função. Verificação não entra no corte.
- **Onde:** `skills/economia-tokens/SKILL.md` (roteamento, tetos de
  brief por tipo em `compact_matrix.py`, planejador
  `skills/economia-tokens/scripts/delegar.py`/`orquestrar.py`).
- **Verificar:** `python3 skills/economia-tokens/scripts/teste-delegar.py`,
  `teste-orquestrar.py`, `teste-compact-matriz.py`.
- **Limite:** tetos e roteamento são desenho nosso sobre catálogo que
  gira toda semana; modelo listado ≠ modelo roteado — conferir cadastro
  antes de despachar.

## 5. Erro vira lint/teste, com poda

- **Problema:** erro corrigido só com anotação em memória volta. Erro
  repetido então vira cobrança eterna do dono.
- **Regra:** quando um erro aparece — principalmente repetido — a
  correção vira checagem verificável onde der (script, teste, gate de
  QA, dedup na entrada) que falha sozinha se o erro voltar. Anotação é
  fallback quando não há como automatizar. E regra tem poda: checagem
  que nunca pega nada ou duplica outra sai — lint gigante é ruído, não
  confiabilidade.
- **Onde:** `lint-erros.py` + fixtures em `teste-lint-erros.py`;
  `gate/tests/gate/` (suíte congelada/hasheada antes da implementação,
  com baseline do gate antigo); métricas em `gate_log.py` alimentam a
  poda (taxa de falsa conclusão, bloqueio por regra).
- **Verificar:** `python3 teste-lint-erros.py`,
  `python3 gate/tests/gate/runner.py --check-suite`,
  `python3 teste-gate-log.py`.
- **Limite:** fixture cobre o erro que já aconteceu. Erro inédito passa
  uma vez; o protocolo garante que ele não passe duas sem virar checagem
  ou justificativa registrada.

## 6. Estado e conta: verificar na fonte primária

- **Problema:** memória, export e resumo são fotografia velha. Agir sobre
  conta/sessão/hardware/arquivo a partir deles já causou agir na conta
  errada, afirmar estado que não existia e "consertar" o que não estava
  quebrado.
- **Regra:** memória/export/resumo são hipótese, não estado atual. Antes
  de afirmar ou agir sobre estado mutável, consultar a fonte primária
  nesta sessão; sem acesso, declarar que o estado não foi confirmado.
  Associar itens só com evidência, nunca por horário/proximidade.
- **Onde:** skill `skills/verify_account_before_acting/SKILL.md`;
  `git_leitura.py` (status/diff somente leitura); lint E39
  (estado sem leitura fresca); `arquivo_contexto.py` (leitura com
  allowlist, teto e recusa de segredo).
- **Verificar:** `python3 teste-git-leitura.py`,
  `python3 teste-arquivo-contexto.py`, `python3 teste-lint-erros.py`.
- **Limite:** fonte primária também pode estar errada/atrasada; a regra
  elimina o erro de *staleness*, não todo erro de estado.

## 7. Escopo: o que foi nomeado, nem menos nem mais

- **Problema:** erro de escopo nos dois sentidos — estreitar um pedido
  extenso ("tudo" virando amostra) e inflar um item solto (um link
  virando inventário do canal inteiro).
- **Regra:** escopo é o que o dono nomeou. "Tudo/extenso" = o escopo
  inteiro nomeado, com contagem parcial rotulada parcial quando não
  fechar. Item solto é só aquele item. Antes de reformular um plano,
  confirmar itens, ordem e nomes como foram ditos.
- **Onde:** skill `skills/confirm_scope_before_reframing/SKILL.md`;
  lista de entregáveis congelada no intake (`gate/intake.py::freeze`)
  transforma escopo em objeto verificável.
- **Verificar:** `python3 gate/teste_furos.py` (intake/ledger/saída).
- **Limite:** pedido ambíguo continua ambíguo; a regra manda confirmar o
  objeto/direção antes da explicação longa, não adivinhar.

## 8. Conferida do segundo modelo (antes de despachar/entregar)

- **Problema:** quem planeja não enxerga o próprio ponto cego; refazer
  execução custa a missão inteira, conferir plano custa quase nada.
- **Regra:** tarefa principal passa pela conferida barata de um segundo
  modelo (segundo orquestrador só de conferida): brief curto com plano
  + porquê da decisão, resposta curta — só problema gritante ou melhoria
  de alto impacto; detalhe pequeno e gosto, ignorar — **exceto se tiver
  dado do dono**: resíduo pessoal é gritante por definição, mesmo
  detalhe pequeno. Gritante abre diálogo curto até consenso (máx. 2
  rodadas); sem consenso, decide o orquestrador registrando a
  divergência, ou escala pro dono se o risco for dele (publicar,
  gastar, apagar).
- **Onde:** `skills/economia-tokens/scripts/delegar.py` (brief da
  conferida, scan de resíduo **antes** de montar o brief — o dado nem
  chega ao conferente; termos pessoais via `HELLA_TERMOS_PESSOAIS`,
  nunca hardcoded), `orquestrar.py` (conferida como etapa 0 do plano).
- **Verificar:** `python3 skills/economia-tokens/scripts/teste-conferida.py`.
- **Limite:** conferida é por cima, não revisão linha a linha. Modelo
  conferente também erra; o valor é o segundo olhar barato, não verdade.

## 9. Papéis: um pensa/confere, outro executa, o orquestrador coordena

- **Problema:** um modelo só fazendo tudo acumula contexto, fica mais
  burro e mais caro, e ninguém confere ninguém.
- **Regra:** o orquestrador (assistente principal) quebra a tarefa,
  delega em sessões separadas e integra resumo+prova. Um modelo
  barato/forte de raciocínio pensa e confere; um executor mecânico faz
  a fatia verificável; quem coordena traz a prova e responde pela
  entrega — delegação não transfere responsabilidade.
- **Onde:** `skills/economia-tokens/SKILL.md` (orquestração, ondas,
  fan-out com teto por provider); `a2a_server.py` despacha missões ao
  agente de código local; `verificacao_missao.py` (review packet,
  gate de verificação do retorno do trabalhador).
- **Verificar:** `python3 teste-verificacao-missao.py`,
  `python3 skills/economia-tokens/scripts/teste-orquestrar.py`.
- **Limite:** os nomes dos modelos são do setup de quem usa; troque pelos
  seus. O que importa é a separação de papéis e a prova no retorno.

## 10. Sessão nova curta por missão

- **Problema:** sessão longa reenvia o histórico inteiro a cada passo:
  maior ralo de cota e causa nº 1 de trabalhador burro (contexto podre).
- **Regra:** uma missão = uma sessão nova e curta, sem continuar sessão
  anterior. Contexto pequeno por sessão; o que se repete é o método
  (skill/brief salvo), não o histórico.
- **Onde:** `a2a_server.py` (regra de rotação no despacho, sem
  `--continue`/`--session`); tetos de brief em `compact_matrix.py`.
- **Verificar:** `python3 teste-a2a-retomada.py`,
  `python3 teste-compact-matriz.py`.
- **Limite:** sessão nova perde contexto útil de verdade quando a tarefa
  é continuação; aí o brief carrega o resumo, não a sessão.

## 11. Brief fechado com `prova_exigida`

- **Problema:** brief vago ("arruma aí") produz retorno vago ("arrumei")
  e ninguém sabe o que contaria como pronto.
- **Regra:** brief autocontido e fechado: objetivo, arquivos exatos,
  critério de pronto, o que NÃO fazer — e uma linha `prova_exigida`
  com a evidência mínima por tipo (código: diff+teste com exit code;
  UI: estado/screenshot no ambiente-alvo, log não basta; conta: leitura
  fresca da fonte; relatório: cobertura dos tópicos). Brief estruturado
  sem o campo não despacha; status máximo da entrega é parcial.
- **Onde:** lint E42 (bloqueante) em `lint-erros.py`;
  `delegar.py::prova_exigida`; `inspector_brief.py` (inspetor
  determinístico de brief perigoso: download-e-executa, exfiltração,
  ler segredo = não delegar); `verificacao_missao.py::plan_gate`.
- **Verificar:** `python3 teste-lint-erros.py`,
  `python3 teste-inspector-brief.py`.
- **Limite:** `prova_exigida` bem escrita não garante prova boa; garante
  que a ausência de prova é detectável.

## 12. Gate com ledger hash-chain e status calculado

- **Problema:** sem registro independente, o status é autoatestação: o
  agente escreve "feito" e o sistema acredita.
- **Regra:** status é **calculado**, não auto-rotulado.
  `intake.py` congela/hasheia a lista de entregáveis do pedido literal
  antes do trabalho (sem lista = parcial `no_deliverables`);
  `ledger.py` é o escritor de um JSONL append-only com cadeia
  `prev_hash→hash` (prova referenciada por seq de evento, texto livre
  rejeitado; cadeia quebrada = exit 3); `hook.py` executa o comando e
  detecta escritas por snapshot hash antes/depois (o agente não declara
  artefato); `gate_saida.py` re-hasheia na saída (mtime nunca é
  critério; `touch` sem mudança de hash não conta criação) e deriva o
  status com `reason_code` padronizado, fail-closed quando não dá pra
  verificar. Âncora externa opcional detecta truncamento do ledger.
- **Onde:** `gate/` inteiro; desenho e limites em `gate/README.md`;
  suíte congelada em `gate/tests/gate/` (fixtures + expected +
  `SUITE.sha256`).
- **Verificar:** `python3 gate/tests/gate/runner.py --check-suite`,
  `python3 gate/teste_furos.py`, `python3 teste-gate-hash-limitado.py`,
  `python3 teste-gate-snapshot-diretorios.py`.
- **Limite honesto:** máquina de usuário único, agente com shell como o
  mesmo usuário: prova criptográfica contra o próprio agente é
  impossível. O ledger torna a forja deliberada, trabalhosa e
  detectável — não impossível. Hook em cada tool-call do orquestrador
  não está ligado; escrita fora dos diretórios vigiados não é observada
  (modo sombra em `gate/sombra.py` mede a cobertura, não promete).

## 13. Lint com teto de bloqueantes

- **Problema:** lint que bloqueia tudo vira ruído que todo mundo ignora
  ou desliga; lint que não bloqueia nada é enfeite.
- **Regra:** bloqueante só estrutura/estado/ledger/segurança, com teto
  de 12. Regra nova nasce advisory; bloqueante nova só com fixture que
  falha sem ela + incidente real + troca dentro do teto (outra degrada
  pra advisory na mesma mudança). Advisory não bloqueia status, mas é
  lido mesmo assim.
- **Onde:** `lint-erros.py` (`TETO_BLOQUEANTES`, `tier_of`, `status`);
  tabela verificável em `gate/BLOQUEANTES.md`.
- **Verificar:** `python3 gate/teste_bloqueantes.py` (tabela == código),
  `python3 teste-lint-erros.py`.
- **Limite:** os números (12, advisory primeiro) são desenho nosso
  validado em uso, não lei natural. Se o lint virar carimbo que nunca
  pega nada, poda-se pela regra 5.

## 14. Conferida pós-execução por gatilho de risco

- **Problema:** conferir tudo com juiz custa caro e vira carimbo; não
  conferir nada deixa passar justamente a entrega arriscada (UI, conta,
  mutação externa) onde o proxy engana.
- **Regra:** juiz pós-execução é obrigatório por gatilho de risco — UI,
  mídia, conta/estado, mutação externa, reabertura de erro, reprovação
  do gate — e dispensável em tarefa trivial. O juiz recebe só pedido
  literal + provas + rascunho final, com pergunta única: requisito não
  cumprido e afirmação que ultrapassa a evidência. Máx. 2 rodadas.
  Juiz só rebaixa; nunca sobe rebaixamento mecânico.
- **Onde:** `conferida_pos.py` (`decidir`/`brief`/`veredito`, recusa
  brief com cara de chave); `gate/judge.py` (pacote montado por script
  com pedido literal verbatim, anti-injeção) e `gate/juiz_real.py`
  (modelo via SSH, sessão nova, fail-closed sem juiz).
- **Verificar:** `python3 teste-conferida-pos.py`,
  `python3 gate/teste_judge.py`.
- **Limite:** o disparo do juiz continua sendo uma sessão de modelo
  orquestrada de fora; o script decide e monta, não faz rede. Taxa do
  juiz medida só em conjunto rotulado pequeno.

## 15. Auditoria antes de compartilhar

- **Problema:** resíduo pessoal se esconde em exemplo, default, comentário
  e nome de arquivo — detalhe pequeno com dado do dono já quase escapou
  em pacote compartilhado mais de uma vez.
- **Regra:** antes de qualquer coisa sair (repo público, amigo, outro
  modelo), montar o pacote por **allowlist** (o que pode sair), não por
  cópia da pasta de trabalho com deleções. Varrer o pacote exato que vai
  sair: nome, handle, e-mail, caminho pessoal, projeto, estilo/saudação
  pessoal, segredo. Rodar os testes do pacote limpo. Depois de publicar,
  conferir a cópia que chegou onde o destinatário vê.
- **Onde:** skill `skills/audit_package_before_sharing/SKILL.md`;
  `auditar-residuo.py` (varredura + `--autoteste` com fixture suja que
  tem que falhar); scan pré-conferida no `delegar.py` (regra 8).
- **Verificar:** `python3 auditar-residuo.py --autoteste --termo exemplo`
  e `python3 auditar-residuo.py . --termo "seu-nome" --termo "seu-projeto"`.
- **Limite:** grep pega padrão conhecido; resíduo em imagem/binário e
  referência indireta ("o projeto do canal") exigem leitura humana dos
  hits e dos exemplos. Histórico antigo de repo público continua
  público mesmo depois de limpar a árvore atual.

## 16. Tema fechado é fechado; cobrança tem disjuntor — só-texto

- **Problema:** assistente que reabre tema encerrado e cobra em loop
  gasta a confiança que o resto do protocolo constrói.
- **Regra:** quando o dono diz "para" ou fecha um tema, para na hora —
  sem loop, sem último argumento, sem levar pra outra conversa. Um
  pedido claro, depois segue a liderança dele. Relato de erro/risco
  nunca é suprimido pela pausa.
- **Onde:** `gate/pause.py` implementa a parte mecânica (pausa
  determinística: cobrança suprimida, `report` nunca suprimido); o
  comportamento conversacional é só-texto.
- **Verificar:** `python3 gate/teste_pause.py`.
- **Limite:** o mecanismo cobre o que passa por ele; a conversa em si é
  contrato.

## Como auditar este protocolo com outro modelo

1. Leia este documento e `gate/README.md`.
2. Rode `python3 rodar-testes.py` numa cópia limpa e confira o exit code.
3. Para cada regra, abra o arquivo/função citado e o teste citado:
   regra sem código é rotulada só-texto acima — se achar regra vendida
   como implementada sem implementação, é bug deste documento.
4. Rode `auditar-residuo.py` com os termos do dono do repo e leia os
   hits um a um (fixture/placeholder justificado ≠ resíduo).
