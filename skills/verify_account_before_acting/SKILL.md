# Verify the Account Before Acting

> Por que existe: agir na conta/sessão errada já aconteceu repetido quando há várias contas do mesmo serviço. Memória é hipótese; a sessão ativa se confirma na fonte primária antes de ler ou mudar qualquer coisa. Parte do Protocolo Cérbero (regra 6).

## Name the intended account first

- Identify the exact account the task belongs to from what the user said or from memory of that service, before opening anything. A service can belong to a different account than the connected mailbox or the account used for another service.

- Ask which account to use when several are plausible and nothing on record settles it. Do not guess from whichever account happens to be connected, saved or already open.

- Carry the exact identifier into the work, in the task's account hint field and in the task text itself. Name the accounts that must not be used when the user has already ruled one out.

## Name the surface as well as the account

- Treat the user's own computer or phone session, the assistant's browser session and a connector as different surfaces. An account signed in on one proves nothing about the others.

- State both the account and the surface before acting when either could be mistaken, such as the account on the user's computer versus the same service in the assistant's browser. Stop before creating or changing anything when that pair is still a guess.

- Follow a standing sign-in method the user already settled, such as always signing in with one provider. Do not ask them to choose it again each time, and do not switch methods without saying why.

## Use the surface the user points at

- When the user says to control their own browser or device because it is already signed in there, start on that surface through the access they gave you. Do not open a separate assistant browser sign-in as a substitute and then discover it holds a different account.

- Say plainly when that surface cannot be driven from your side, and offer the smallest step on it, such as the user opening the page there. A substitute surface is a new choice for the user, not a silent fallback.

- Keep saved logins separate by account. Never overwrite or replace a saved login belonging to one account with another account's login, and stop for a distinct entry or a manual sign-in when the secure entry route would replace it.

- Show the secure entry card or link in the same turn you say the user can enter a credential, and name the account and site it is for. Telling them entry will appear without showing it leaves them with no way to act and invites a password pasted in chat.

## Keep the three layers apart

- Treat a saved login, the browser or provider session, and the target site session as three separate facts. Evidence for one proves nothing about the others.

- Never infer the signed-in account from a masked label, a name suffix, a saved-login list or the fact that a login was saved. Read the account the page itself shows.

- Expect an existing browser session to win over the account you asked for. Instruct the browser task to check the account shown in the chooser or profile and to stop and report a mismatch instead of continuing in the wrong account.

- Select the intended account in the account chooser when several are signed in. Do not sign the other accounts out unless the user asks for that, since several accounts can stay added side by side.

## Stop and restart on a correction

- Stop or supersede the running task as soon as the user corrects the account. Do not let it finish a read or a change in the account they just rejected, and do not reissue it with the old identifier still inside.

- Restart with the corrected identifier and say what changed. Do not claim the account was swapped, the browser was reopened or the login was saved until a result shows it.

- Answer a question about which account is signed in only from page evidence you have actually seen. Say it is still being checked when you have not seen it yet.

## Verify on the target site, then act

- Confirm identity on the target site itself, from its profile, account or settings page showing the email, handle or plan. A provider sign-in succeeding does not prove the site session is the intended one.

- Read balances, credits, usage or plan state only after that identity matches, and report them together with the account they belong to and when they were read.

- Treat a connector that cannot show a value as a limit of that connector, not of the task. Try the service website through the browser tool with the verified account before telling the user the value cannot be seen, and use the access the user has already granted before asking them to look it up themselves.

- Report a mismatch plainly, including anything already read or changed in the wrong account. Own the error once, fix the route, and do not make the user repeat a correction they already gave.


## Alternatives for better results

- Record the account-to-service mapping in memory once the user settles it, so the next sign-in starts from the right account instead of asking again.

- Prefer a connector or API route whose account identity can be checked in its status output when one exists.
