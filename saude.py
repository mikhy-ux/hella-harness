#!/usr/bin/env python3
"""Painel de saude somente leitura (Q6, loop 24h rodada 7).

Problema: o app mostra RAM total da maquina, mas nao quanto o app+ponte+A2A
consomem ao lado do farm, nem teto declarado — num notebook de 8 GB com o
farm 24h, pressao de memoria aparece como travamento sem culpado nomeado.

Aqui: leitura pura de /proc (meminfo + status/stat/cmdline por pid),
classificacao por padrao de cmdline (hella-app, a2a, farm, opencode),
soma de RSS por categoria, tetos declarados e ordem de degradacao.
NUNCA mata, sinaliza ou escreve nada; cmdline nunca sai daqui (argumento
pode carregar segredo — so categoria/pid/rss/cpu saem). Farm nunca e a
vitima: a ordem de degradacao comeca pelo polling da ponte.

Uso: saude.py [--json] [--proc /proc]   exit 0=ok 1=aviso 2=erro
"""
import argparse, json, os, re, sys

# Tetos declarados (MiB), a calibrar com medicao real no notebook.
# Nao sao medicao: sao o limite a partir do qual o painel acusa.
TETOS = {
    "hella_mais_a2a_aviso_mib": 1200,
    "hella_mais_a2a_erro_mib": 1800,
    "mem_disponivel_aviso_mib": 800,
    "mem_disponivel_erro_mib": 400,
}

# O que degrada primeiro sob pressao — farm fora da lista por regra.
DEGRADACAO = [
    "polling da ponte suspende (janela inativa)",
    "painel de agentes/farm espaca a coleta",
    "missao nova do trabalhador espera (backpressure A2A)",
    "farm: nunca — nao matar, nao pausar, nao reiniciar",
]

APP_FARM = os.environ.get("HELLA_ANDROID_APP", "com.exemplo.appafk")


def _base(token):
    return token.rstrip("/").rsplit("/", 1)[-1].lower()


def _desembrulhar(cmdline):
    """Remove invólucro `env VAR=valor ...` da frente do argv."""
    tokens = list(cmdline)
    while tokens and _base(tokens[0]) == "env":
        tokens = tokens[1:]
        while tokens and (tokens[0].startswith("-")
                          or re.match(r"[A-Za-z_][A-Za-z0-9_]*=", tokens[0])):
            tokens = tokens[1:]
    return tokens


def _script_python(tokens):
    """Script executado por `python3 [flags] script.py ...`, ou None.

    `-c`/`-m` não têm script: o texto do `-c` é argumento, não programa
    (rodada 73: `python3 -c "print('opencode')"` virava opencode)."""
    if not tokens or not re.fullmatch(r"python(\d+(\.\d+)?)?",
                                      _base(tokens[0])):
        return None
    i = 1
    while i < len(tokens):
        t = tokens[i]
        if t in ("-c", "-m"):
            return None
        if t in ("-W", "-X", "--check-hash-based-pycs"):
            i += 2  # flag com argumento: o próximo token não é script
            continue
        if t.startswith("-") and t != "-":
            i += 1
            continue
        return t
    return None


def classificar(cmdline):
    """Categoria pela POSIÇÃO no argv, ou None (rodada 73).

    Antes era substring no cmdline inteiro: `grep hella.py`,
    `vim a2a_server.py`, `tail waydroid.log` e `less RELATORIO-opencode.md`
    entravam na soma de RSS como hella/a2a/farm/opencode — o painel
    acusava teto (ou farm pesado) por processo que só MENCIONA o nome.
    Agora só conta quem EXECUTA: argv[0] é o programa, ou é o script
    de um `python3 script.py`. Ordem importa: a2a antes de hella."""
    tokens = _desembrulhar(cmdline)
    if not tokens:
        return None
    exe = _base(tokens[0])
    script = _script_python(tokens)
    script_base = _base(script) if script else None
    if exe == "a2a_server.py" or script_base == "a2a_server.py":
        return "a2a"
    if exe == "hella.py" or script_base == "hella.py":
        return "hella-app"
    if (exe in ("waydroid", "waydroid.py")
            or script_base in ("waydroid", "waydroid.py")
            or tokens[0] == APP_FARM
            or tokens[0].startswith(APP_FARM + ":")
            or (exe == "lxc-start" and "waydroid" in tokens[1:])):
        return "farm"
    if exe == "opencode" or exe.startswith("opencode-"):
        return "opencode"
    return None


MAX_LEITURA = 256 * 1024  # rodada 56: meminfo/status/stat reais <4 KiB


def _ler(path):
    # Rodada 56: read() sem teto; O_NONBLOCK nao trava em FIFO e
    # acima do teto = None (inconclusivo), nunca metade como inteiro.
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        try:
            with os.fdopen(fd, "rb") as fh:
                fd = None
                raw = fh.read(MAX_LEITURA + 1)
        finally:
            if fd is not None:
                os.close(fd)
    except OSError:
        return None
    return raw if len(raw) <= MAX_LEITURA else None


def ler_meminfo(proc):
    bruto = _ler(os.path.join(proc, "meminfo"))
    if bruto is None:
        return None
    mem = {}
    for linha in bruto.decode("utf-8", "replace").splitlines():
        if ":" in linha:
            chave, resto = linha.split(":", 1)
            partes = resto.split()
            if partes and partes[0].isdigit():
                mem[chave.strip()] = int(partes[0]) // 1024  # kB -> MiB
    if "MemTotal" not in mem:
        return None
    return {"total_mib": mem.get("MemTotal"),
            "disponivel_mib": mem.get("MemAvailable")}


def ler_processo(proc, pid):
    """{pid, categoria, rss_mib, cpu_ticks} ou None se nao classificado.

    Processo que some no meio da leitura (corrida normal em /proc) vira
    None, nao erro. cmdline e lido so p/ classificar e descartado."""
    bruto = _ler(os.path.join(proc, str(pid), "cmdline"))
    if not bruto:
        return None
    cmdline = [p.decode("utf-8", "replace")
               for p in bruto.split(b"\0") if p]
    categoria = classificar(cmdline)
    if categoria is None:
        return None
    rss_mib = None
    status = _ler(os.path.join(proc, str(pid), "status"))
    if status:
        for linha in status.decode("utf-8", "replace").splitlines():
            if linha.startswith("VmRSS:"):
                partes = linha.split()
                if len(partes) >= 2 and partes[1].isdigit():
                    rss_mib = int(partes[1]) // 1024
    cpu_ticks = None
    stat = _ler(os.path.join(proc, str(pid), "stat"))
    if stat:
        # comm pode ter espacos/parenteses: campos apos o ultimo ')'
        resto = stat.decode("utf-8", "replace").rsplit(")", 1)[-1].split()
        # resto[0]=state(campo3); utime=campo14 -> resto[11], stime -> [12]
        if len(resto) > 12 and resto[11].isdigit() and resto[12].isdigit():
            cpu_ticks = int(resto[11]) + int(resto[12])
    return {"pid": pid, "categoria": categoria,
            "rss_mib": rss_mib, "cpu_ticks": cpu_ticks}


def coletar(proc="/proc"):
    if not os.path.isdir(proc):
        return {"ok": False, "erro": f"proc nao encontrado: {proc}"}
    mem = ler_meminfo(proc)
    if mem is None:
        return {"ok": False, "erro": "meminfo ilegivel ou sem MemTotal"}
    processos = []
    for nome in sorted(os.listdir(proc)):
        if nome.isdigit():
            p = ler_processo(proc, int(nome))
            if p:
                processos.append(p)
    categorias = {}
    for p in processos:
        c = categorias.setdefault(p["categoria"],
                                  {"processos": 0, "rss_mib": 0,
                                   "rss_desconhecido": 0})
        c["processos"] += 1
        if p["rss_mib"] is None:
            c["rss_desconhecido"] += 1
        else:
            c["rss_mib"] += p["rss_mib"]
    return {"ok": True, "memoria": mem, "categorias": categorias,
            "processos": processos, "tetos": TETOS,
            "degradacao": DEGRADACAO}


def avaliar(snap):
    """Lista de (nivel, regra, detalhe); nivel AVISO|ERRO."""
    if not snap.get("ok"):
        return [("ERRO", "coleta", snap.get("erro", "snapshot invalido"))]
    achados = []
    cats = snap["categorias"]
    hella_a2a = (cats.get("hella-app", {}).get("rss_mib", 0)
                 + cats.get("a2a", {}).get("rss_mib", 0))
    if hella_a2a >= TETOS["hella_mais_a2a_erro_mib"]:
        achados.append(("ERRO", "teto-hella-a2a",
                         f"hella+a2a RSS {hella_a2a} MiB >= teto erro "
                         f"{TETOS['hella_mais_a2a_erro_mib']} MiB"))
    elif hella_a2a >= TETOS["hella_mais_a2a_aviso_mib"]:
        achados.append(("AVISO", "teto-hella-a2a",
                         f"hella+a2a RSS {hella_a2a} MiB >= teto aviso "
                         f"{TETOS['hella_mais_a2a_aviso_mib']} MiB"))
    disp = snap["memoria"].get("disponivel_mib")
    if disp is None:
        achados.append(("AVISO", "mem-disponivel",
                         "MemAvailable ausente no meminfo (nao inventar)"))
    elif disp <= TETOS["mem_disponivel_erro_mib"]:
        achados.append(("ERRO", "mem-disponivel",
                         f"MemAvailable {disp} MiB <= "
                         f"{TETOS['mem_disponivel_erro_mib']} MiB; degradar "
                         "na ordem declarada, farm intocado"))
    elif disp <= TETOS["mem_disponivel_aviso_mib"]:
        achados.append(("AVISO", "mem-disponivel",
                         f"MemAvailable {disp} MiB <= "
                         f"{TETOS['mem_disponivel_aviso_mib']} MiB"))
    for nome, c in cats.items():
        if c["rss_desconhecido"]:
            achados.append(("AVISO", "rss-desconhecido",
                             f"{nome}: {c['rss_desconhecido']} processo(s) "
                             "sem VmRSS legivel (soma e piso, nao total)"))
    return achados


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--proc", default="/proc")
    a = ap.parse_args(argv)
    snap = coletar(a.proc)
    achados = avaliar(snap)
    nivel = 2 if any(n == "ERRO" for n, _, _ in achados) else \
        1 if achados else 0
    if a.json:
        print(json.dumps({**snap, "achados": [
            {"nivel": n, "regra": r, "detalhe": d}
            for n, r, d in achados]}, ensure_ascii=False))
    elif not snap["ok"]:
        print(f"saude: ERRO {snap['erro']}")
    else:
        mem = snap["memoria"]
        print(f"RAM total {mem['total_mib']} MiB · disponivel "
              f"{mem['disponivel_mib']} MiB")
        for nome in sorted(snap["categorias"]):
            c = snap["categorias"][nome]
            print(f"{nome}: {c['processos']} processo(s), "
                  f"RSS {c['rss_mib']} MiB")
        for n, r, d in achados:
            print(f"{n} {r}: {d}")
        print("saude: " + ("ok" if nivel == 0 else
                           "avisos" if nivel == 1 else "erros"))
    return nivel


if __name__ == "__main__":
    sys.exit(main())
