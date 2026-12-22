# Hella Harness — interface desktop própria pro Muse

App desktop Linux (GTK4 + WebKitGTK, Python) com uma interface customizada
na frente da conversa real do muse.ai, mais um servidor A2A local que
delega missões pro OpenCode.

## Como funciona

Não existe API pra plugar uma interface customizada na conversa do Muse.
Então o app roda **duas webviews** na mesma janela:

1. **A visível** — `ui/full.html`, HTML/CSS/JS local (sidebar, composer,
   cards, configurações). Visual inspirado nos tokens de design do
   DeepSeek Harness e do Claude, com identidade própria.
2. **A escondida** — o muse.ai de verdade, logado na sua conta, com
   cookies persistentes. Se cair na tela de login, ela aparece em tela
   cheia e só volta a esconder quando o composer é detectado.

Uma **ponte de JS injetado** (`hella.py`) liga as duas: digita e envia na
página real, extrai só as mensagens reais, observa mudanças com
`MutationObserver`, confirma o envio e reconcilia o eco local. Opções
clicáveis, aprovações e artefatos são desenhados na interface falsa e o
clique é executado no elemento real da página escondida.

O **A2A** (`a2a_server.py`, só biblioteca padrão) escuta apenas em
`127.0.0.1:8317`, exige token Bearer (gerado na primeira execução em
`~/.config/hella-app/a2a-token`, permissão 600) e fala JSON-RPC:
`SendMessage`, `GetTask`, `CancelTask`. Cada missão dispara
`opencode run` como subprocesso, sem shell, em sessão nova e curta.

## Requisitos

- Linux com GTK4, libadwaita e WebKitGTK 6 (testado no Zorin OS 18 /
  Ubuntu 24.04). No Ubuntu/Debian:
  `sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-webkit-6.0`
- Conta no Muse (o login é feito por você, na primeira abertura)
- Opcional: OpenCode no PATH, pro A2A delegar missões

## Instalar

```sh
./install.sh
hella            # ou abra "Hella" no menu de aplicativos
python3 ~/.local/share/hella-app/a2a_server.py   # opcional, A2A
```

O `install.sh` copia os arquivos pra `~/.local/share/hella-app/`, cria o
comando `hella` em `~/.local/bin/` e a entrada no menu. Não pede sudo,
não mexe em nada fora da sua home.

## Estrutura

- `hella.py` — casca GTK, as duas webviews e a ponte JS
- `ui/full.html` — interface visível; `ui/index.html` — layout antigo
  (sidebar + Muse visível, `MODO_FALSO=False` no `hella.py`)
- `a2a_server.py` — servidor A2A local pro OpenCode
- `bridge_health.py`, `event_log.py`, `compact_matrix.py`,
  `mission_guard.py`, `task_recovery.py`, `roteador-modelos.py` — apoio
- `lint-erros.py` + `teste-*.py` — cada erro que já quebrou virou checagem
- `rust-core/` — protótipo do núcleo em Rust (319 KB, ~2 MB de RAM);
  ainda não substitui a casca Python

## Limites honestos

- A ponte é frágil por natureza: se o Muse mudar o DOM da página, algum
  seletor quebra e a interface pode congelar até ajustar.
- Widget embutido, tool cards, terminal e voz ponta a ponta ainda não
  atravessam de verdade.
- O WebKit é quem mais consome RAM (~590 MB medidos).
- Use com a sua própria conta. Nada aqui coleta ou envia dado pra fora:
  o A2A é só localhost e o login fica nos cookies locais do WebKit.

## Testes

```sh
for t in teste-*.py; do python3 "$t" || break; done
python3 lint-erros.py
```

## Licença

MIT — veja [LICENSE](LICENSE). Os tokens de design da interface foram
inspirados no DeepSeek Harness (MIT); nenhum código de terceiros é
vendorizado aqui.
