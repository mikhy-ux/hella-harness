# Bloqueantes do lint (12) — tabela verificavel

Extraida de `lint-erros.py` real (`BLOCKING`, teto `TETO_BLOQUEANTES=12`)
em 2026-12-25 (furo 8 da revisao DeepSeek: contagem sem lista nao prova
que nenhuma regra textual de claim sobrou bloqueante). Tier blocking so
p/ estrutura/estado/ledger/seguranca; todo o resto e advisory (E36-E41
claim textual e E45 incluidos). Conferir: `python3 gate/teste_bloqueantes.py`
(ids e motivos desta tabela == `lint.BLOCKING`; fixture citada existe).

| id | por que bloqueia (estado/estrutura/ledger/seguranca) | fixture |
|---|---|---|
| `E5-sudoers` | segurança: sudoers quebrado/passe livre | teste-lint-erros.py FIXTURES['E5'] (NOPASSWD: ALL) |
| `E12-segredo-log` | segurança: segredo em log | teste-lint-erros.py FIXTURES['E12'] (token em log) |
| `E14-audit-sem-tipo` | ledger: auditoria sem schema | teste-lint-erros.py FIXTURES['E14'] (audit sem tipo) |
| `E14-audit-prompt` | ledger/segurança: prompt vazando p/ log | teste-lint-erros.py FIXTURES['E14'] (prompt no audit) |
| `E15-chave-literal` | segurança: chave literal em config | teste-lint-erros.py FIXTURES['E15'] (apiKey literal) + bloqueante forcado exit 1 |
| `E35-pronto-sem-prova` | estrutura do gate: completed sem gate | teste-lint-erros.py FIXTURES['E35'] (completed direto sem gate) |
| `E42-brief-sem-prova-exigida` | estrutura do intake: sem prova | teste-lint-erros.py FIXTURES['E42'] + prova_exigida vazia/TBD |
| `E43-gate-log-invalido` | ledger: log do gate corrompido | teste-lint-erros.py secao E43 ('{quebrado' em metricas-gate.jsonl) |
| `E43-gate-log-segredo` | ledger/segurança: segredo no log do gate | teste-lint-erros.py secao E43 (bloqueio_lint com token) |
| `E43-conclusao-sem-prova` | ledger: conclusão aprovada sem prova | teste-lint-erros.py secao E43 (conclusao_aprovada sem prova) + honesta com prova |
| `E44-conferida-invalida` | estado: registro de conferida inválido | teste-lint-erros.py secao E44 (conferida-t1.json) |
| `E44-conferida-sem-veredito` | estado: conferida fechada sem juiz | teste-lint-erros.py secao E44 (juiz_obrigatorio fechado sem veredito) + honestas |

Regra de admissao (cabecalho de `lint-erros.py`): bloqueante nova so com
(1) fixture que falha sem ela, (2) incidente real, (3) teto de 12 — no teto,
outra degrada p/ advisory na mesma mudanca. Regra nova nasce advisory.
