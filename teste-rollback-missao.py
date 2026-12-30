#!/usr/bin/env python3
"""Prova do rollback de conteudo aprovado. Rodar: python3 teste-rollback-missao.py"""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import json, time
from rollback_missao import snapshot_conteudo, preview, restaurar, podar_snapshots
import rollback_missao as rb

d = tempfile.mkdtemp(); root, state = d + "/proj", d + "/state"
os.makedirs(root + "/sub")
open(root + "/a.txt", "w").write("original")
open(root + "/sub/b.txt", "w").write("bee")
open(root + "/.env", "w").write("SEGREDO=nao-copiar")
os.symlink("/etc/hostname", root + "/link.txt")
open(root + "/grande.bin", "wb").write(b"x" * (2 * 1024 * 1024 + 1))

m = snapshot_conteudo(root, state, "t1")
assert set(m["arquivos"]) == {"a.txt", "sub/b.txt"}, m["arquivos"]
motivos = {n["rel"]: n["motivo"] for n in m["nao_restauraveis"]}
assert motivos["link.txt"] == "symlink_ou_nao_regular" and motivos["grande.bin"] == "teto_tamanho", motivos
assert ".env" not in str(m), "segredo nem listado"
print("PASS snapshot: conteudo copiado, segredo fora, symlink/grande declarados nao-restauraveis")

# missao quebra: altera, apaga, adiciona
open(root + "/a.txt", "w").write("quebrado")
os.remove(root + "/sub/b.txt")
open(root + "/novo.txt", "w").write("da missao")
p = preview(state, "t1")
assert p["restaurar"] == ["a.txt", "sub/b.txt"] and p["apagar_se_incluir"] == ["novo.txt"], p
print("PASS preview: restaurar x apagar-se-incluir separados")

try:
    restaurar(state, "t1"); assert False, "sem aprovacao tinha que recusar"
except PermissionError:
    pass
assert open(root + "/a.txt").read() == "quebrado"
print("PASS sem --aprovado: recusa e nao toca em nada")

r = restaurar(state, "t1", aprovado=True)
assert open(root + "/a.txt").read() == "original"
assert open(root + "/sub/b.txt").read() == "bee"
assert os.path.exists(root + "/novo.txt"), "adicionado fica sem flag explicita"
assert open(r["preRollback"] + "/a.txt").read() == "quebrado", "estado sobrescrito guardado"
print("PASS restaurar aprovado: volta conteudo, adicionado fica, pre-rollback guardado")

r = restaurar(state, "t1", aprovado=True, incluir_adicionados=True)
assert r["apagados"] == ["novo.txt"] and not os.path.exists(root + "/novo.txt")
assert open(r["preRollback"] + "/adicionados/novo.txt").read() == "da missao"
print("PASS incluir-adicionados: apaga so com flag, com copia pre-rollback")

# snapshot adulterado = recusa total
open(root + "/a.txt", "w").write("quebrado2")
open(state + "/rollback/t1/arquivos/a.txt", "w").write("adulterado")
try:
    restaurar(state, "t1", aprovado=True); assert False
except ValueError as e:
    assert "adulterado" in str(e)
assert open(root + "/a.txt").read() == "quebrado2"
print("PASS snapshot adulterado: sha nao bate, recusa sem tocar")
# retencao: teto, idade, protegido e invalido intocado
agora = int(time.time())
for tid, idade_d in [("novo", 0), ("medio", 1), ("velho", 40), ("excedente", 2)]:
    dd = state + "/rollback/" + tid; os.makedirs(dd, exist_ok=True)
    json.dump({"taskId": tid, "ts": agora - idade_d * 86400, "root": root,
               "arquivos": {}, "nao_restauraveis": []},
              open(dd + "/manifesto.json", "w"))
os.makedirs(state + "/rollback/sem-manifesto", exist_ok=True)
os.symlink("/tmp", state + "/rollback/link-dir")
r = podar_snapshots(state, manter=2, max_idade_dias=30,
                    proteger={"excedente"}, agora=agora)
assert "velho" in r["removidos"] and not os.path.exists(state + "/rollback/velho"), r
assert "excedente" in r["mantidos"] and os.path.isdir(state + "/rollback/excedente"), r
assert set(r["ignorados"]) >= {"sem-manifesto", "link-dir"}, r
assert os.path.isdir(state + "/rollback/sem-manifesto"), "invalido nunca apagado"
print("PASS retencao: velho/excedente sai, protegido e invalido ficam")

# rodada 65: manifesto nao estoura o proprio teto; truncado declarado
# e --incluir-adicionados recusa (pre-existente pareceria da missao)
d2 = tempfile.mkdtemp(); root2, state2 = d2 + "/proj", d2 + "/state"
os.makedirs(root2)
for i in range(1000):
    os.makedirs(f"{root2}/d{i:04d}")
    open(f"{root2}/d{i:04d}/f.txt", "w").write("x")
m2 = snapshot_conteudo(root2, state2, "big")
assert len(m2["arquivos"]) == 400 and m2["varredura"]["truncado"], m2["varredura"]
assert m2["varredura"]["naoRestauraveisTotal"] == 600, m2["varredura"]
assert len(m2["nao_restauraveis"]) <= 400
assert os.path.getsize(state2 + "/rollback/big/manifesto.json") <= 1024 * 1024
p2 = preview(state2, "big")  # antes: ValueError teto de leitura
assert p2["adicionadosConfiavel"] is False, p2["adicionadosConfiavel"]
try:
    restaurar(state2, "big", aprovado=True, incluir_adicionados=True)
    assert False, "truncado tinha que recusar incluir-adicionados"
except ValueError as e:
    assert "truncado" in str(e)
print("PASS rodada65 manifesto com teto: preview le, truncado declarado, incluir recusa")

# rodada 65: adicionado symlink/FIFO/grande = recusado declarado,
# nunca copiado pelo alvo nem apagado; normal segue apagando
d3 = tempfile.mkdtemp(); root3, state3 = d3 + "/proj", d3 + "/state"
os.makedirs(root3); open(root3 + "/a.txt", "w").write("orig")
open(d3 + "/segredo.txt", "w").write("SEGREDO-ALVO")
snapshot_conteudo(root3, state3, "t3")
os.symlink(d3 + "/segredo.txt", root3 + "/link-novo.txt")
os.mkfifo(root3 + "/pipe-novo")
open(root3 + "/grande-novo.bin", "wb").write(b"y" * (2 * 1024 * 1024 + 1))
open(root3 + "/novo.txt", "w").write("da missao")
p3 = preview(state3, "t3")
assert p3["apagar_se_incluir"] == ["novo.txt"], p3
assert {x["rel"] for x in p3["recusados_adicionados"]} == \
    {"link-novo.txt", "pipe-novo", "grande-novo.bin"}, p3
r3 = restaurar(state3, "t3", aprovado=True, incluir_adicionados=True)
assert r3["apagados"] == ["novo.txt"], r3
assert os.path.islink(root3 + "/link-novo.txt") and os.path.exists(root3 + "/pipe-novo")
assert not os.path.exists(state3 + "/rollback/t3/pre-rollback/adicionados/link-novo.txt")
print("PASS rodada65 adicionado symlink/FIFO/grande recusado, sem vazar alvo")

# rodada 65: dir trocado por symlink = preflight recusa, nada fora tocado
d4 = tempfile.mkdtemp(); root4, state4, fora = d4 + "/proj", d4 + "/state", d4 + "/fora"
os.makedirs(root4 + "/sub"); os.makedirs(fora)
open(root4 + "/sub/b.txt", "w").write("orig")
open(root4 + "/a.txt", "w").write("orig-a")
snapshot_conteudo(root4, state4, "t4")
os.remove(root4 + "/sub/b.txt"); os.rmdir(root4 + "/sub")
os.symlink(fora, root4 + "/sub"); open(fora + "/b.txt", "w").write("de-fora")
open(root4 + "/a.txt", "w").write("quebrado-a")
try:
    restaurar(state4, "t4", aprovado=True); assert False
except ValueError as e:
    assert "symlink" in str(e)
assert open(fora + "/b.txt").read() == "de-fora", "fora da raiz intocado"
assert open(root4 + "/a.txt").read() == "quebrado-a", "preflight: nem o normal restaurou"
print("PASS rodada65 pai symlink: recusa em preflight, fora intocado")

# rodada 65: task_id com traversal recusado; manifesto invalido nomeado
for tid_ruim in ("../fora", "a/b", "", ".."):
    try:
        snapshot_conteudo(root4, state4, tid_ruim); assert False, tid_ruim
    except ValueError:
        pass
os.makedirs(state4 + "/rollback/quebrado")
open(state4 + "/rollback/quebrado/manifesto.json", "w").write('{"root": 1}')
try:
    preview(state4, "quebrado"); assert False
except ValueError as e:
    assert "invalido" in str(e)
print("PASS rodada65 task_id traversal e manifesto invalido recusados nomeados")

# rodada 70: symlink de dir e pasta vazia declarados; adicionados
# recusados; retarget declarado; vazia removida recriada
d5 = tempfile.mkdtemp(); root5, state5, fora5 = d5 + "/proj", d5 + "/state", d5 + "/fora"
os.makedirs(root5); os.makedirs(fora5)
open(root5 + "/a.txt", "w").write("orig"); open(fora5 + "/x.txt", "w").write("fora")
os.symlink(fora5, root5 + "/linkdir"); os.makedirs(root5 + "/vazia-pre")
m5 = snapshot_conteudo(root5, state5, "t5")
mot5 = {n["rel"]: n["motivo"] for n in m5["nao_restauraveis"]}
assert mot5.get("linkdir") == "symlink_diretorio", m5
assert m5["diretorios_vazios"] == ["vazia-pre"], m5
assert m5["varredura"]["entradas"] == 3, m5["varredura"]  # a.txt+linkdir+vazia
open(root5 + "/linkdir/novo-fora.txt", "w").write("atraves")
os.symlink(fora5, root5 + "/linkdir-novo"); os.makedirs(root5 + "/vazia-nova")
os.makedirs(root5 + "/novo-dir"); open(root5 + "/novo-dir/f.txt", "w").write("novo")
os.remove(root5 + "/linkdir"); os.symlink(root5, root5 + "/linkdir")
os.rmdir(root5 + "/vazia-pre")
p5 = preview(state5, "t5")
rec5 = {x["rel"]: x["motivo"] for x in p5["recusados_adicionados"]}
assert rec5.get("linkdir-novo") == "symlink_diretorio", p5
assert rec5.get("vazia-nova") == "diretorio_vazio", p5
assert rec5.get("novo-dir") == "diretorio_adicionado", p5
assert p5["apagar_se_incluir"] == ["novo-dir/f.txt"], p5
assert p5["recriar_diretorios"] == ["vazia-pre"], p5
assert p5["alterados_nao_restauraveis"] == [{"rel": "linkdir", "motivo": "link_retarget"}], p5
r5 = restaurar(state5, "t5", aprovado=True, incluir_adicionados=True)
assert r5["apagados"] == ["novo-dir/f.txt"] and r5["diretoriosRecriados"] == ["vazia-pre"], r5
assert os.path.isdir(root5 + "/vazia-pre") and os.path.islink(root5 + "/linkdir-novo")
assert os.path.isdir(root5 + "/vazia-nova") and os.path.isdir(root5 + "/novo-dir")
assert open(fora5 + "/novo-fora.txt").read() == "atraves", "fora nunca tocado"
print("PASS rodada70 link-dir/vazia: declarado, recusado, retarget, recriada")

# rodada 70: diretorio conta no teto de entradas (snapshot+preview)
# e preview truncado recusa incluir em vez de apagar lista parcial
d6 = tempfile.mkdtemp(); root6, state6 = d6 + "/proj", d6 + "/state"
os.makedirs(root6); open(root6 + "/a.txt", "w").write("orig")
snapshot_conteudo(root6, state6, "t6")
open(root6 + "/novo.txt", "w").write("da missao")
for i in range(10):
    os.makedirs(f"{root6}/vazia{i}")
teto_orig = rb.MAX_ENTRADAS_WALK
try:
    rb.MAX_ENTRADAS_WALK = 5
    m6 = snapshot_conteudo(root6, state6, "t6b")
    assert m6["varredura"]["truncado"] and m6["varredura"]["entradas"] > 5, m6["varredura"]
    p6 = preview(state6, "t6")
    assert p6["varredura"]["truncado"], p6["varredura"]
    try:
        restaurar(state6, "t6", aprovado=True, incluir_adicionados=True)
        assert False, "preview truncado tinha que recusar incluir"
    except ValueError as e:
        assert "preview truncada" in str(e), e
    assert os.path.exists(root6 + "/novo.txt"), "nada apagado com lista parcial"
finally:
    rb.MAX_ENTRADAS_WALK = teto_orig
print("PASS rodada70 teto conta diretorio; preview truncado recusa incluir")

# rodada 70: recusados_adicionados com teto e total declarado
d7 = tempfile.mkdtemp(); root7, state7 = d7 + "/proj", d7 + "/state"
os.makedirs(root7); open(root7 + "/a.txt", "w").write("orig")
snapshot_conteudo(root7, state7, "t7")
for i in range(6):
    os.symlink("/tmp", f"{root7}/link{i}")
teto_orig = rb.MAX_NAO_LISTADOS
try:
    rb.MAX_NAO_LISTADOS = 2
    p7 = preview(state7, "t7")
finally:
    rb.MAX_NAO_LISTADOS = teto_orig
assert p7["varredura"]["recusadosTotal"] == 6, p7["varredura"]
assert p7["varredura"]["recusadosListados"] == 2, p7["varredura"]
print("PASS rodada70 recusados com teto e total declarado")
print("teste-rollback-missao: 14 PASS")
