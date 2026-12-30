#!/usr/bin/env python3
"""Juiz REAL do gate do Protocolo Cérbero (Frente B, 2026-12-25).

modelo_fn(prompt)->str chamando o OpenCode no notebook via SSH
(~/bin/hella-ssh.sh), sessao NOVA a cada chamada
(sem --continue/--session), modelo opencode/deepseek-v4.1-flash-free.
Prompt vai por stdin do ssh p/ arquivo temporario remoto (mktemp,
apagado no fim) e entra como mensagem do `opencode run`; nunca via
linha de comando local (sem vazamento em ps local, sem quoting).

Contrato com judge.py: integra via judge.modelo_judge(modelo_fn, nome)
— veredito invalido/refs fora do ledger viram JudgeUnavailable
(fail-closed verification_unavailable no gate_saida). Exit != 0,
timeout ou stdout vazio levantam JuizRealIndisponivel com a evidencia
(exit/stderr); nunca devolve veredito inventado.

Briefs genericos, sem dado pessoal: quem chama garante que o prompt
(pedido literal + trechos) pode ir ao modelo externo gratuito.
Uso CLI: juiz_real.py [--timeout 180] < prompt.txt  (stdout cru)
         exit 0 ok; 2 indisponivel/timeout.
"""
import argparse, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import judge as judge_mod

MODELO = "opencode/deepseek-v4.1-flash-free"
SSH_SCRIPT = os.path.expanduser("~/bin/hella-ssh.sh")
TIMEOUT_PADRAO = 240


class JuizRealIndisponivel(Exception):
    """SSH/modelo fora, timeout ou resposta vazia (fail-closed)."""


def modelo_fn(prompt, timeout=TIMEOUT_PADRAO, ssh_script=None,
              modelo=None):
    """Chama o modelo real; devolve stdout cru. Levanta
    JuizRealIndisponivel com exit/stderr em qualquer falha."""
    ssh_script = ssh_script or os.environ.get("JUIZ_SSH_SCRIPT",
                                              SSH_SCRIPT)
    modelo = modelo or os.environ.get("JUIZ_MODELO", MODELO)
    # Remoto: prompt stdin -> mktemp -> opencode run (sessao nova) ->
    # apaga tmp -> exit do opencode preservado.
    remoto = (
        'f=$(mktemp /tmp/juiz-prompt.XXXXXX.txt) || exit 97; '
        'cat > "$f"; '
        f'opencode run -m {modelo} "$(cat "$f")"; '
        'rc=$?; rm -f "$f"; exit $rc')
    # Saida com teto (rodada 55): veredito e JSON curto; stdout acima
    # do teto = truncado = indisponivel (fail-closed), nunca veredito
    # parseado da metade que coube.
    import hook as hook_mod
    try:
        res = hook_mod.executar_limitado(
            [ssh_script, remoto], entrada=prompt, timeout=timeout,
            teto=1024 * 1024, modo="cabeca")
    except OSError as exc:
        raise JuizRealIndisponivel(
            f"falha ao executar ssh do juiz: {exc}") from exc
    if res["timeout"]:
        raise JuizRealIndisponivel(
            f"timeout {timeout}s aguardando juiz real "
            f"(modelo={modelo})")
    if res["exit_code"] != 0:
        raise JuizRealIndisponivel(
            f"juiz real exit={res['exit_code']} modelo={modelo} "
            f"stderr={res['stderr'].strip()[-500:]!r} "
            f"stdout={res['stdout'].strip()[-300:]!r}")
    if res["truncado"]:
        raise JuizRealIndisponivel(
            f"juiz real stdout truncado ({res['stdout_total']} bytes) "
            f"modelo={modelo}")
    if not res["stdout"].strip():
        raise JuizRealIndisponivel(
            f"juiz real exit=0 mas stdout vazio modelo={modelo} "
            f"stderr={res['stderr'].strip()[-500:]!r}")
    return res["stdout"]


def criar_juiz(timeout=TIMEOUT_PADRAO, registro_path=None):
    """Callable judge(package)->verdicts p/ gate_saida.evaluate,
    com validacao de refs/fail-closed de judge.modelo_judge."""
    return judge_mod.modelo_judge(
        lambda prompt: modelo_fn(prompt, timeout=timeout),
        f"real:{MODELO} via ssh/opencode (sessao nova)",
        registro_path=registro_path)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--timeout", type=int, default=TIMEOUT_PADRAO)
    a = p.parse_args(argv)
    # Rodada 56: prompt sem teto no stdin; pacote real <<1 MiB. Acima
    # do teto = indisponível (exit 2), nunca juiz julgando a metade.
    raw = sys.stdin.buffer.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        print("prompt acima do teto de 1 MiB", file=sys.stderr)
        return 2
    prompt = raw.decode("utf-8", errors="ignore")
    if not prompt.strip():
        print("prompt vazio no stdin", file=sys.stderr)
        return 2
    try:
        sys.stdout.write(modelo_fn(prompt, timeout=a.timeout))
    except JuizRealIndisponivel as exc:
        print(f"verification_unavailable: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
