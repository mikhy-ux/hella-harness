# Divergência registrada — suíte congelada × Frente B (2026-12-25)

Fixtures e expected congelados NÃO foram editados (hashes idênticos aos
originais; só a docstring do `runner.py` mudou na renomeação do protocolo
para Protocolo Cérbero, com o hash dele atualizado no `SUITE.sha256` —
`runner.py --check-suite` exit 0). A mudança de código quebra 3 expected
que codificavam furos apontados em revisão; compatibilidade com eles
exigiria manter o furo, então a divergência fica documentada em vez de
escondida.

## Evidência (runner --gate novo, em gate/tests/gate)

- Antes da correção: `13/13 casos PASS`, exit 0.
- Depois: `10/13 casos PASS`, exit 1. Falhas, só estas:

| caso | expected congelado | obtido agora | por quê |
|---|---|---|---|
| T-d | status feito, d1 feito/ok | parcial, d1 faltando/`answer_unverifiable` | entregável `answer` não é mais feito automático; fixture roda sem juiz (`judge_mode: not_required`) |
| T-d2 | idem | idem | idem (o foco do caso, report em tema pausado, segue passando nos asserts de pausa) |
| T-e2 | status feito, d2 feito/ok | parcial, d2 faltando/`receipt_invalid` | recibo da fixture não tem `source: "hook"`; id sem captura do hook não prova envio |

Os outros 10 casos seguem PASS, incluindo T-c (juiz mock reprova fora do
tópico), T-f (ledger adulterado exit 3) e T-g (juiz indisponível exit 2).

## O que falta para a suíte voltar a 13/13

Nova versão da suíte (congelamento novo, hash publicado antes) com:
T-d/T-d2 com juiz aprovando o `answer` (ou expected parcial
`answer_unverifiable`) e T-e2 com `receipt.source: "hook"` — mais os
casos novos da revisão (recibo fabricado falhando, lista incompleta,
paráfrase de pausa). Isso é decisão de quem congela a suíte; esta frente
não edita fixture/expected congelados.
