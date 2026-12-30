# Auditoria de resíduo pessoal — como reproduzir

Critério de publicação deste repo: **zero dado pessoal do dono** na
árvore publicada — nome, e-mail, handle, projeto/canal, caminho
pessoal, IP/host, saudação/estilo pessoal, título de conversa, exemplo
com dado pessoal, metadado. Exemplo que tinha dado pessoal foi
**traduzido pra versão genérica** preservando a lição; só fica fora o
que não dá pra genericizar sem vazar (segredo/credencial).

## Comandos

```sh
# 1) termos pessoais do dono (troque pelos seus): esperado zero hits
grep -rinE "SEU-NOME|SEU-HANDLE|SEU-PROJETO|SUA-SAUDACAO" . --exclude=hella.png
# exit 1 do grep = nenhum hit

# 2) auditor automático (padrões genéricos + termos extras)
python3 auditar-residuo.py . --termo "seu-nome" --termo "seu-projeto"
python3 auditar-residuo.py --autoteste --termo exemplo   # prova que pega
```

## Hits esperados do auditor automático (allowlist justificada)

O auditor acusa padrões genéricos mesmo quando são fixture. Sem termos
extras (`python3 auditar-residuo.py .`) são 20 hits, todos nestas
categorias — nenhum é dado pessoal. Com os `--termo` do comando acima
somam-se 28 hits: as 8 ocorrências extras são os próprios termos nos
comandos de exemplo em `README.md`, `docs/protocolo-cerbero.md` e neste
documento; a tabela abaixo cobre os 20 hits de padrão.

| Categoria | Onde | Por que é legítimo |
|---|---|---|
| Fixture do próprio auditor | `auditar-residuo.py` (autoteste) | dado falso criado pra provar que a varredura pega resíduo |
| Fixture de segredo falso | `teste-conferida-pos.py`, `teste-gate-log.py`, `teste-saude.py` | strings falsas que os testes usam pra provar recusa de segredo |
| E-mail de exemplo | `teste-inspector-brief.py`, `gate/teste_furos.py`, `gate/tests/gate/fixtures/T-e2.json`, `skills/economia-tokens/scripts/teste-conferida.py` | domínios de exemplo/local, ids fabricados de fixture |
| IP de faixa CGNAT em teste | `teste-proxy-allowlist.py` | endereços de faixa reservada usados pra provar que IP não-público é recusado; não é IP de ninguém |
| Caminho placeholder | `validar-card.py`, `skills/economia-tokens/scripts/teste-conferida.py` | usuário genérico de exemplo / padrão que o validador deve recusar |
| Nome de função | `a2a_server.py` | chamada que carrega/gera o token local; nenhum valor de segredo no código |

Se um hit novo aparecer fora dessas categorias, trate como resíduo até
provar o contrário: traduza pra genérico ou tire do pacote.

## Binário e histórico

- `ui/hella.png` é o único binário: ícone do app, sem metadado textual
  (chunks de texto/EXIF ausentes), sha256
  `738055b56f4267a08585fa757ec45150aeb030f39761102c9bc7b00374f11102`.
  Ele já existe no repo; snapshots de texto não o alteram.
- A auditoria acima cobre a **árvore atual**. Histórico git antigo
  continua público mesmo depois de limpar a árvore: quem auditar deve
  olhar também o histórico, e quem publica decide conscientemente se
  reescreve o histórico ou aceita o que já estava público.
