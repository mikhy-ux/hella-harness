"""Leitura de arquivo com teto de memoria (loop 24h rodada 39).

Antes: `open(log).read()[-20000:]` carregava o log INTEIRO do OpenCode
pra olhar a cauda -- log de 64 MiB = pico de 128 MiB de RAM medido, a
cada refresh do /health e do painel, num notebook de 8 GB com o farm
junto. Aqui a cauda e lida com seek a partir do fim: memoria =
O(teto), nao O(arquivo). Mesmo vale pra config lida so pra regex.
"""
import json
import os
import stat

CAUDA_MAX_BYTES = 64 * 1024   # > 20000 chars mesmo com UTF-8 multibyte
INICIO_MAX_BYTES = 256 * 1024


def _abrir_regular(path):
    """Arquivo binario aberto, ou ValueError se nao for regular.

    Rodada 62: ler_cauda/ler_inicio abriam direto -- FIFO travava o
    open pra sempre (timeout 124 provado) e symlink p/ /dev/zero nao
    tinha fim. O_NONBLOCK + fstat no fd fecha a troca stat->abertura;
    quem chama ja captura excecao (log/config sao best-effort).
    """
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"nao e arquivo regular: {path}")
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, "rb")


def ler_cauda(path, max_bytes=CAUDA_MAX_BYTES):
    """Ultimos `max_bytes` do arquivo como texto (utf-8, ignore).

    Arquivo menor que o teto: inteiro. Corte no meio de um caractere
    multibyte vira replacement ignorado pelo errors='ignore' -- a
    deteccao por substring ASCII nao e afetada.
    """
    with _abrir_regular(path) as fh:
        fh.seek(0, os.SEEK_END)
        tamanho = fh.tell()
        fh.seek(max(0, tamanho - max_bytes))
        return fh.read(max_bytes).decode("utf-8", errors="ignore")


def ler_inicio(path, max_bytes=INICIO_MAX_BYTES):
    """Primeiros `max_bytes` do arquivo como texto (utf-8, ignore)."""
    with _abrir_regular(path) as fh:
        return fh.read(max_bytes).decode("utf-8", errors="ignore")


def iter_linhas_limitado(path, max_linha_bytes, max_total_bytes=None):
    """(numero, linha_bytes|None) por linha, memoria O(max_linha).

    Rodada 62: os leitores JSONL iteravam `for linha in open(...)` --
    linha unica de 64 MiB (sem \\n) era carregada inteira (pico de
    173 MB medido no gate_log) e FIFO travava pra sempre (timeout 124
    em gate_log/event_log). Linha acima do teto e drenada em pedacos
    e entregue como None (o chamador declara o descarte, nunca parseia
    parcial como inteiro); as linhas seguintes seguem legiveis.
    `max_total_bytes` estourado levanta ValueError no meio da iteracao:
    o que ja saiu e parcial e o chamador tem que declarar isso.
    Nao-regular levanta ValueError; ausente levanta OSError.
    """
    total = 0
    numero = 0
    with _abrir_regular(path) as fh:
        while True:
            pedaco = fh.readline(max_linha_bytes + 2)
            if not pedaco:
                return
            numero += 1
            total += len(pedaco)
            linha = pedaco.rstrip(b"\r\n")
            if len(linha) > max_linha_bytes:
                # drena o resto da linha sem guardar nada
                while not pedaco.endswith(b"\n"):
                    pedaco = fh.readline(64 * 1024)
                    if not pedaco:
                        break
                    total += len(pedaco)
                linha = None
            if max_total_bytes is not None and total > max_total_bytes:
                raise ValueError(
                    f"arquivo passa do teto total de {max_total_bytes} "
                    f"bytes (linha {numero})")
            yield numero, linha


def ler_arquivo_limitado(path, max_bytes):
    """Bytes do arquivo inteiro, ou None se passar de `max_bytes`.

    Rodada 40: imagem colada/anexada era lida inteira (e virada base64)
    ANTES da checagem de 5 MiB -- arquivo de 256 MiB = pico de 256 MiB
    pra ser recusado, num notebook de 8 GB. Aqui o stat barra antes da
    leitura e o read(teto+1) barra crescimento entre stat e leitura:
    memoria = O(teto), nunca O(arquivo).
    """
    # Rodada 44: FIFO/device travava no open (getsize=0) ou lia sem fim
    # (symlink p/ /dev/zero); so arquivo regular, checado no fd aberto
    # com O_NONBLOCK (fecha a troca entre stat e abertura).
    st = os.stat(path)
    if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
        return None
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "rb") as fh:
            fd = None
            raw = fh.read(max_bytes + 1)
    finally:
        if fd is not None:
            os.close(fd)
    return raw if len(raw) <= max_bytes else None


def ler_json_limitado(path, max_bytes):
    """JSON do arquivo inteiro, ou ValueError se passar de `max_bytes`.

    Rodada 41: ui-state.json e comando.json eram json.load sem teto.
    Pior: comando.json corrompido/gigante nunca era removido (o unlink
    vinha depois do load) e o poll de 1,5s relia o arquivo inteiro pra
    sempre -- 64 MiB corrompidos = pico de 128 MiB a cada 1,5s.
    """
    raw = ler_arquivo_limitado(path, max_bytes)
    if raw is None:
        raise ValueError(f"arquivo passa do teto de {max_bytes} bytes")
    return json.loads(raw.decode("utf-8"))


def ler_stream_limitado(stream, max_bytes):
    """Bytes do stream inteiro, ou ValueError se passar de `max_bytes`.

    Rodada 42: resposta HTTP do A2A local (health/ListTasks no painel)
    era `resp.read()` sem teto -- corpo de 64 MiB = pico de 128 MiB
    medido, a cada refresh do painel, num notebook de 8 GB. Le em
    pedacos e para assim que passa do teto (o chamador fecha a
    conexao): memoria = O(teto), nunca O(corpo). Leitura curta de
    stream (read devolvendo menos que o pedido) e remontada.
    """
    partes = []
    total = 0
    while True:
        pedaco = stream.read(min(64 * 1024, max_bytes + 1 - total))
        if not pedaco:
            break
        total += len(pedaco)
        if total > max_bytes:
            raise ValueError(f"stream passa do teto de {max_bytes} bytes")
        partes.append(pedaco)
    return b"".join(partes)


def executar_limitado(argv, max_bytes, timeout, cwd=None, env=None,
                      modo="cauda"):
    """Subprocesso com stdout/stderr drenados sob teto (rodada 50).

    Antes: `capture_output=True` guardava a saida INTEIRA -- teste
    cuspindo 64 MiB = pico de 192 MiB no rodar-testes (splitlines
    copiava tudo) so pra olhar a ultima linha; diff/status do git idem
    antes do corte declarado. Aqui threads drenam os dois pipes sem
    parar (pipe cheio travaria o filho), guardando so a cauda (ultima
    linha) ou a cabeca (diff/status) de `max_bytes` por stream e
    contando o total: memoria = O(teto), truncamento declarado em
    `truncado`/`*_total`, nunca silencioso. Timeout mata o grupo de
    processos inteiro (neto orfao nao segue cuspindo) e levanta
    subprocess.TimeoutExpired, como subprocess.run.
    """
    import signal
    import subprocess
    import threading
    from collections import deque
    from types import SimpleNamespace

    if modo not in ("cauda", "cabeca"):
        raise ValueError(f"modo invalido: {modo!r}")
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, cwd=cwd, env=env,
                            start_new_session=True)
    guardado = {"stdout": deque(), "stderr": deque()}
    tamanhos = {"stdout": 0, "stderr": 0}
    totais = {"stdout": 0, "stderr": 0}

    def drenar(nome, stream):
        while True:
            pedaco = stream.read1(64 * 1024)
            if not pedaco:
                break
            totais[nome] += len(pedaco)
            if modo == "cabeca":
                falta = max_bytes - tamanhos[nome]
                if falta > 0:
                    guardado[nome].append(pedaco[:falta])
                    tamanhos[nome] += min(len(pedaco), falta)
            else:
                guardado[nome].append(pedaco)
                tamanhos[nome] += len(pedaco)
                while tamanhos[nome] > max_bytes:
                    excesso = tamanhos[nome] - max_bytes
                    primeiro = guardado[nome][0]
                    if len(primeiro) <= excesso:
                        guardado[nome].popleft()
                        tamanhos[nome] -= len(primeiro)
                    else:
                        guardado[nome][0] = primeiro[excesso:]
                        tamanhos[nome] -= excesso

    threads = [threading.Thread(target=drenar, args=(nome, stream),
                                 daemon=True)
               for nome, stream in (("stdout", proc.stdout),
                                    ("stderr", proc.stderr))]
    for t in threads:
        t.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        proc.wait()
        for t in threads:
            t.join(timeout=5)
        raise
    for t in threads:
        t.join(timeout=5)
    return SimpleNamespace(
        returncode=proc.returncode,
        stdout=b"".join(guardado["stdout"]),
        stderr=b"".join(guardado["stderr"]),
        stdout_total=totais["stdout"], stderr_total=totais["stderr"],
        truncado=(totais["stdout"] > max_bytes
                  or totais["stderr"] > max_bytes))
