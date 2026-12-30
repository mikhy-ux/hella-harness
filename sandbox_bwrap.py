"""Sandbox real do trabalhador via bubblewrap (codigo nosso, desenho srt).

Fecha a fronteira mesmo-UID que o sandbox leve (mission_guard: cwd +
env-scrub + rlimits) nao fecha: dentro do bwrap so existe o que foi
bindado. Sistema somente leitura, escrita so nas pastas declaradas,
skill somente leitura recebe a pasta de trabalho ro-bind (a escrita e
IMPEDIDA, nao so detectada depois pelo diff), rede isolada salvo
pedido explicito. Com proxy_allowlist.py da pra isolar a rede e deixar
sair so CONNECT p/ dominio na allowlist (socket unix bindado, unica
saida); sem proxy, rede compartilhada segue sem fronteira (declarado).

Fail-closed: sandbox pedido sem bwrap disponivel = erro, nunca roda
sem sandbox em silencio. Nada de terceiro instalado: bwrap e do
sistema; se nao existir no notebook, a integracao recusa e declara.
"""
import os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from leitura_limitada import executar_limitado  # noqa: E402

SISTEMA_RO = ("/usr", "/lib", "/lib64", "/bin", "/sbin", "/etc")
# Nunca bindar (nem leitura) diretorio de segredo, nem escrita na raiz/home.
SEGREDO_DIRS = (".ssh", ".aws", ".gnupg", ".config/hella-app")
_probe_cache = {}


class SandboxIndisponivel(RuntimeError):
    pass


def _probe(com_proc):
    chave = bool(com_proc)
    if chave in _probe_cache:
        return _probe_cache[chave]
    exe = shutil.which("bwrap")
    ok = False
    if exe:
        argv = [exe]
        for p in SISTEMA_RO:
            if os.path.exists(p):
                argv += ["--ro-bind", p, p]
        argv += ["--tmpfs", "/tmp"]
        if com_proc:
            argv += ["--proc", "/proc"]
        argv += ["--unshare-all", "--die-with-parent", "/usr/bin/true"]
        try:
            ok = executar_limitado(argv, 64 * 1024, 10,
                                   modo="cabeca").returncode == 0
        except Exception:
            ok = False
    _probe_cache[chave] = ok
    return ok


def disponivel():
    """(ok, com_proc): sonda de verdade, nao presume pelo binario existir."""
    if _probe(True):
        return True, True
    if _probe(False):
        return True, False
    return False, False


def _validar(pasta, escrita):
    real = os.path.realpath(os.path.expanduser(pasta))
    if not os.path.isdir(real):
        raise SandboxIndisponivel(f"pasta nao existe: {pasta}")
    if real == "/" or real == os.path.realpath(os.path.expanduser("~")):
        raise SandboxIndisponivel(f"bind amplo demais recusado: {pasta}")
    partes = real.split(os.sep)
    for seg in SEGREDO_DIRS:
        if seg.split("/")[-1] in partes and seg in real:
            raise SandboxIndisponivel(f"diretorio de segredo recusado: {pasta}")
    return real


def _validar_arquivo(caminho, socket=False):
    real = os.path.realpath(os.path.expanduser(caminho))
    if socket:
        import stat as _stat
        if not os.path.exists(real) or not _stat.S_ISSOCK(os.stat(real).st_mode):
            raise SandboxIndisponivel(f"socket nao existe: {caminho}")
    elif not os.path.isfile(real):
        raise SandboxIndisponivel(f"arquivo nao existe: {caminho}")
    for seg in SEGREDO_DIRS:
        if seg in real:
            raise SandboxIndisponivel(f"arquivo de segredo recusado: {caminho}")
    return real


def montar_comando(cmd, escrita=(), leitura=(), rede=False, env=None,
                   home="/tmp/hella-home", arquivos_ro=(), sockets=(),
                   nota_rede=None):
    """argv completo do bwrap. Levanta SandboxIndisponivel (fail-closed)."""
    if not cmd:
        raise SandboxIndisponivel("comando vazio")
    ok, com_proc = disponivel()
    if not ok:
        raise SandboxIndisponivel(
            "bwrap indisponivel ou sem namespace neste ambiente; "
            "recusando rodar sem sandbox")
    argv = [shutil.which("bwrap"), "--die-with-parent", "--unshare-all"]
    if rede:
        argv.append("--share-net")
    for p in SISTEMA_RO:
        if os.path.exists(p):
            argv += ["--ro-bind", p, p]
    if com_proc:
        argv += ["--proc", "/proc"]
    argv += ["--dev", "/dev", "--tmpfs", "/tmp",
             "--dir", home]
    vistos = set()
    for pasta in leitura:
        real = _validar(pasta, escrita=False)
        if real not in vistos:
            argv += ["--ro-bind", real, real]
            vistos.add(real)
    for pasta in escrita:
        real = _validar(pasta, escrita=True)
        if real not in vistos:
            argv += ["--bind", real, real]
            vistos.add(real)
    for arquivo in arquivos_ro:
        real = _validar_arquivo(arquivo)
        if real not in vistos:
            argv += ["--ro-bind", real, real]
            vistos.add(real)
    for sock in sockets:
        # Socket unix do proxy allowlist: bind (conectar exige escrita no
        # inode); e a UNICA saida de rede quando rede=False.
        real = _validar_arquivo(sock, socket=True)
        if real not in vistos:
            argv += ["--bind", real, real]
            vistos.add(real)
    argv.append("--clearenv")
    for k, v in sorted((env or {}).items()):
        argv += ["--setenv", k, str(v)]
    argv += ["--setenv", "HOME", home, "--setenv", "TMPDIR", "/tmp",
             "--setenv", "HELLA_SANDBOX",
             "bwrap: sistema ro, escrita so nas pastas declaradas, "
             + (nota_rede or ("rede compartilhada (modelo), sem proxy allowlist"
                              if rede else "rede isolada"))]
    argv += ["--"] + list(cmd)
    return argv
