# Gate do Protocolo Cérbero — núcleo passos 0–3 + frentes paralelas 4/6 (DeepSeek, 2026-12-25)

Correção do gate segundo o plano de ledger revisado pelo modelo conferente:
status deixa de ser texto do agente e vira função de estado verificável —
**status = f(lista congelada no intake × ledger de proveniência)**.

## Peças

| Arquivo | Passo | Papel |
|---|---|---|
| `tests/gate/` | 0 | Suíte congelada antes da implementação: `fixtures/*.json` + `expected/*.json` + `runner.py` + `SUITE.sha256` (`baseline.json` e `resultado-novo.json` são saídas geradas por `--out`, não arquivos do pacote) |
| `intake.py` | 1 | Lista de entregáveis congelada/hasheada do pedido literal `{task_id, request_raw, request_raw_sha256, deliverables[{id,texto,tipo,modo?}], frozen_at}`; recongelar diferente é recusado; sem lista → parcial `no_deliverables` |
| `ledger.py` | 2 | JSONL append-only, cadeia `prev_hash→hash`, schema v2, escritor separado (hook/CLI próprio), `prova_ref` = seq inteiro (texto livre rejeitado), validador por recálculo |
| `gate_saida.py` | 3 | Verificação por entregável, re-hash na saída, status derivado, relatório gerado da função (comentário do agente rotulado não confiável), decisão gravada como evento `gate_decision` |
| `pause.py` | 4 | Pausa determinística (frente paralela): cobrança suprimida, `report` nunca suprimido |
| `judge.py` | 6 | Juiz semântico (frente paralela) + shim de integração: `JudgeUnavailable`, `build_package` (pacote montado pelo script, pedido literal verbatim), `modelo_judge` (adaptador `modelo_fn(prompt)->str` → contrato `judge(package)->verdicts`) |

Tipos de entregável: `file` (modo `produzir`: só `op=write` conta, `touch`/`read`
não são criação; modo `analisar`: leitura registrada conta, mtime antigo não
rebaixa), `message`/`external_state` (recibo externo com formato verificado,
ex. message-id, só com `receipt.source=="hook"`; arquivo local não substitui), `answer` (texto; nunca feito automático — parcial `answer_unverifiable` salvo juiz aprovar).

## Convenções

- Exit: `0` gate rodou e calculou status · `2` `verification_unavailable`
  (fail-closed: ledger ausente, juiz exigido indisponível) · `3` integridade
  violada (`ledger_tampered`/`intake_tampered`).
- Reason codes: `ok`, `no_deliverables`, `no_claim`, `invalid_proof_ref`,
  `artifact_missing`, `artifact_not_session_bound`, `artifact_hash_mismatch`,
  `deliverable_mismatch`, `receipt_missing`, `receipt_invalid`,
  `answer_missing`, `judge_rejected`, `verification_unavailable`,
  `ledger_tampered`, `intake_tampered`, `paused_suppressed` (pause.py).
- Juiz só dispara sobre entregável que passou no determinístico; claim já
  rebaixado mecanicamente não gasta juiz. Juiz reprova → `judge_rejected`;
  juiz nunca sobe rebaixamento mecânico. Nunca pular verificação por economia.
- `mtime` nunca é critério de proveniência.

## Limite honesto

Máquina de usuário único, agente com shell como o mesmo usuário: prova
criptográfica contra o próprio agente é impossível. O ledger torna a forja
**deliberada, trabalhosa e detectável** (linha injetada/editada quebra a
cadeia → exit 3), não impossível — reescrever o arquivo inteiro recalculando
a cadeia, ou chamar o escritor do hook com evento falso, continua possível
para quem tem shell. Escritor separado é separação de caminho/procedimento,
não de privilégio. Resíduo semântico (artefato existe, plausível, não
satisfaz o pedido) é do juiz, com taxa de acerto medida — não promessa de zero.

## Rodar a suíte

```sh
cd gate/tests/gate    # a partir da raiz do pacote
python3 runner.py --check-suite          # confere SUITE.sha256
python3 runner.py --gate atual --out baseline.json       # baseline (gate velho)
python3 runner.py --gate novo  --out resultado-novo.json # exit 1 se falhar
```

Juiz nos casos T-a/T-c/T-g do runner é **mock rotulado** (veredito injetado
pelo fixture): o teste determinístico cobre pacote com pedido literal,
mapeamento `deliverable_id`, rebaixamento e fail-closed.

## Juiz real (Frente B, 2026-12-25)

`juiz_real.py`: `modelo_fn` via SSH no notebook (`hella-ssh.sh`,
`opencode run -m opencode/deepseek-v4.1-flash-free`, sessão nova, prompt por
stdin→arquivo temporário remoto, timeout, exit capturado; falha =
`JuizRealIndisponivel` → fail-closed). Integra com `judge.modelo_judge`;
CLI do gate: `gate_saida.py --judge-real`. Prompt sem resumo do agente,
conteúdo de artefato/relatório/answer delimitado como dado não-confiável
(anti-injeção), `artifact_refs` validados contra o ledger (ref inventada =
`verification_unavailable`). Juiz só rebaixa; única resolução para cima é
`answer_unverifiable` aprovado. Taxa medida num conjunto rotulado pequeno (12/12 vereditos em 2026-12-25,
conjunto não incluído neste repo) — não é promessa de taxa em produção.
Tabela dos 12 bloqueantes do lint: `BLOQUEANTES.md` (+ `teste_bloqueantes.py`).
Divergência com a suíte congelada (T-d/T-d2/T-e2): `DIVERGENCIA-SUITE-CONGELADA.md`.

## O que ainda não está ligado (passos 5/7 e operação)

- Hook real chamando `ledger.py append` a cada tool-call da orquestradora: não ligado; hoje o escritor é CLI/módulo pronto para o hook.
- Manual/skill reescritos (passo 7) e replay do histórico: não feito aqui.
