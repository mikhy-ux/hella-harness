# Audit a Package Before Sharing

> Por que existe: resíduo pessoal se esconde em exemplo, default e comentário — detalhe pequeno com dado pessoal já quase escapou em pacote compartilhado. Auditar o pacote exato que vai sair, montado por allowlist, é mais barato que limpar depois de publicado. Parte do Protocolo Cérbero (regra 15).

## Fix the scope before auditing

- Share only the project, idea or material the user named. Remove cards, features, examples and notes from other projects even when they sit in the same folder.

- Treat the user's configured style, greetings, slang, persona, memory, conversation names and personal setup details as private by default. A small detail carrying their data counts as a finding, not as harmless flavor.

- Confirm whether the destination is public, link-only or one named person before preparing the package. Do not widen that audience on your own.

## Scan the exact package that will leave

- List every file in the final package and read the text files, example data, screenshots, filenames and metadata, not only the main document. Residue usually hides in examples, defaults and hardcoded strings.

- Search for names, handles, project and conversation titles, local paths, tokens, cookies, credentials, account identifiers and personal details from the user's setup. Remove or replace each hit with a generic example.

- Check images and binaries separately from text. An upload route that drops a binary or a screenshot changes what the recipient actually receives, so verify the package still works without it or find a route that carries it.

- Run the package's own tests or install check after cleaning it. Cleaning must not leave a broken or misleading project behind.

## Verify the copy that arrived

- Open the shared copy where the recipient will see it and confirm the cleaned files are the ones that arrived. A local clean folder does not prove the public or sent copy is clean.

- Remove a personal detail the user flags from every shared copy, then recheck the destination and say where you verified the removal. Do not argue that the detail was small.

- Send a second model or reviewer only project information when the user asks for an outside review. Keep personal material out of that brief as well.


## Alternatives for better results

- Build the shareable package from an allowlist of named files instead of copying a working folder and deleting from it. Starting from what may leave catches less residue than starting from everything.

- Keep a generic public variant beside the personal one when the same project is shared often. Updating the generic variant prevents each share from needing the same cleanup.
