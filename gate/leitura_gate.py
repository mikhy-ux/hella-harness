#!/usr/bin/env python3
"""Leitura limitada dos arquivos de estado do gate (rodada 57).

Antes intake/pause/claims/spec/ledger/sombra eram json.load/open sem
teto: FIFO travava o gate pra sempre (provado timeout) e arquivo
gigante estourava RAM antes de qualquer validacao. So arquivo regular
(symlink p/ regular vale; p/ FIFO/device nao), checado no fd com
O_NONBLOCK, leitura teto+1. Acima do teto/especial = ValueError
(fail-closed: nunca parse parcial como se fosse o todo).
"""
import json, os, stat


def ler_bytes_limitado(path, max_bytes):
    try:
        st = os.stat(path)
    except OSError as e:
        raise ValueError(f"ilegivel: {path}: {e}") from e
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"nao e arquivo regular: {path}")
    if st.st_size > max_bytes:
        raise ValueError(f"acima do teto de {max_bytes} bytes: {path}")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"nao e arquivo regular: {path}")
        with os.fdopen(fd, "rb") as f:
            fd = None
            dados = f.read(max_bytes + 1)
    finally:
        if fd is not None:
            os.close(fd)
    if len(dados) > max_bytes:
        raise ValueError(f"acima do teto de {max_bytes} bytes: {path}")
    return dados


def ler_json_limitado(path, max_bytes=1024 * 1024):
    return json.loads(ler_bytes_limitado(path, max_bytes).decode("utf-8"))


def ler_linhas_jsonl(path, max_linha, max_total):
    """Lista de (n_linha, texto); linha/total acima do teto = ValueError
    nomeando a linha, sem devolver parcial como completo."""
    try:
        st = os.stat(path)
    except OSError as e:
        raise ValueError(f"ilegivel: {path}: {e}") from e
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"nao e arquivo regular: {path}")
    if st.st_size > max_total:
        raise ValueError(f"acima do teto de {max_total} bytes: {path}")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    linhas, total = [], 0
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"nao e arquivo regular: {path}")
        with os.fdopen(fd, "rb") as f:
            fd = None
            n = 0
            while True:
                cru = f.readline(max_linha + 2)
                if not cru:
                    break
                n += 1
                total += len(cru)
                if len(cru) > max_linha + 1 or \
                        (len(cru) == max_linha + 1 and not cru.endswith(b"\n")):
                    raise ValueError(
                        f"linha {n} acima do teto de {max_linha} bytes: {path}")
                if total > max_total:
                    raise ValueError(
                        f"acima do teto de {max_total} bytes: {path}")
                linhas.append((n, cru.decode("utf-8")))
    finally:
        if fd is not None:
            os.close(fd)
    return linhas
