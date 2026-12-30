#!/usr/bin/env python3
"""Rodada 66: snapshot do hook enxerga diretorio e symlink de diretorio.

Antes: snapshot so listava arquivos de os.walk -- symlink de diretorio
nao entrava, entao escrita atraves dele, arquivo novo atras dele e
retarget eram invisiveis no diff (provado: snapshot vazio, diff 0/0/0);
pasta vazia criada/removida idem; e a varredura nao tinha teto.
Agora: diretorio entra como marcador, symlink de diretorio e descido
com anti-ciclo por inode, e acima do teto o hook recusa fail-closed
em vez de truncar em silencio."""
import os, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "gate"))
import hook  # noqa: E402

n = 0
def ok(cond, msg):
    global n; n += 1
    assert cond, msg
    print("PASS", msg)

with tempfile.TemporaryDirectory() as d:
    fora = os.path.join(d, "fora"); vig = os.path.join(d, "vig")
    os.makedirs(fora); os.makedirs(vig)
    alvo = os.path.join(fora, "alvo.txt"); open(alvo, "w").write("antes")
    link = os.path.join(vig, "linkdir"); os.symlink(fora, link)
    vazia = os.path.join(vig, "vazia"); os.makedirs(vazia)
    antes = hook.snapshot([vig])
    ok(link in antes and vazia in antes, "symlink de dir e pasta vazia entram")
    ok(os.path.join(link, "alvo.txt") in antes, "conteudo atras do symlink entra")

    open(os.path.join(link, "alvo.txt"), "w").write("DEPOIS")
    open(os.path.join(link, "novo.txt"), "w").write("novo")
    esc, _, _ = hook.diff_snapshot(antes, hook.snapshot([vig]))
    ok(os.path.join(link, "alvo.txt") in esc, "escrita atraves do symlink detectada")
    ok(os.path.join(link, "novo.txt") in esc, "arquivo novo atras do symlink detectado")

    antes = hook.snapshot([vig])
    os.rmdir(vazia); os.makedirs(os.path.join(vig, "outra"))
    esc, _, rem = hook.diff_snapshot(antes, hook.snapshot([vig]))
    ok(os.path.join(vig, "outra") in esc and vazia in rem,
       "pasta vazia criada/removida detectada")

    antes = hook.snapshot([vig])
    fora2 = os.path.join(d, "fora2"); os.makedirs(fora2)
    os.unlink(link); os.symlink(fora2, link)
    esc, _, rem = hook.diff_snapshot(antes, hook.snapshot([vig]))
    ok(link in esc, "retarget de symlink de dir detectado")

    # ciclo: link pra propria raiz vigiada nao trava nem duplica
    os.symlink(vig, os.path.join(vig, "ciclo"))
    snap = hook.snapshot([vig])
    ok(os.path.join(vig, "ciclo") in snap
       and os.path.join(vig, "ciclo", "ciclo") not in snap,
       "ciclo de symlink nao desce de novo")

    # .git: criacao visivel, conteudo fora por desenho declarado
    os.makedirs(os.path.join(vig, ".git"))
    open(os.path.join(vig, ".git", "config"), "w").write("x")
    snap = hook.snapshot([vig])
    ok(os.path.join(vig, ".git") in snap
       and os.path.join(vig, ".git", "config") not in snap,
       ".git entra sem descer no conteudo")

    # teto: acima dele recusa nomeado, nunca truncado em silencio
    velho = hook.MAX_ENTRADAS_SNAPSHOT
    hook.MAX_ENTRADAS_SNAPSHOT = 3
    try:
        hook.snapshot([vig]); recusou = False
    except hook.HookError as e:
        recusou = "teto" in str(e)
    finally:
        hook.MAX_ENTRADAS_SNAPSHOT = velho
    ok(recusou, "acima do teto de entradas recusa fail-closed")

    # arquivo normal e touch seguem como antes
    arq = os.path.join(vig, "normal.txt"); open(arq, "w").write("oi")
    antes = hook.snapshot([vig])
    open(arq, "w").write("oi2")
    esc, _, _ = hook.diff_snapshot(antes, hook.snapshot([vig]))
    ok(arq in esc, "arquivo normal segue detectado")
print(f"PASS gate-snapshot-diretorios {n} checks")
