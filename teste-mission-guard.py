import os,sys,tempfile
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
from mission_guard import *
from compact_matrix import classify,compact
n=0
def ok(c,m):
 global n; assert c,m; n+=1; print("PASS",m)
with tempfile.TemporaryDirectory() as d:
 open(d+"/a.txt","w").write("oi"); open(d+"/.env","w").write("SECRET=x")
 pub,snap=snapshot(d,d+"/state","t1")
 ok(pub["fileCount"]==1,"snapshot exclui segredo")
 open(d+"/a.txt","w").write("mudou"); open(d+"/b.txt","w").write("novo")
 diff=diff_summary(snap,d)
 ok(diff["counts"]=={"added":1,"removed":0,"changed":1},"diff +1 ~1")
 ok("aprovação" in diff["rollback"],"rollback manual aprovado")
cards=tool_cards("bash: ls\nread: x\nbash: pwd\ntexto")
ok(cards[0]=={"tool":"bash","count":2,"samples":["bash: ls","bash: pwd"]},"tool cards agrupados")
tv=terminal_view("a\nb\nc",2); ok(tv["readOnly"] and tv["lines"]==["b","c"],"terminal somente leitura")
env=sandbox_env({"PATH":"/bin","MY_TOKEN":"x","HOME":"/home/x"})
ok("MY_TOKEN" not in env and env["HOME"]=="/home/x","sandbox env scrub")
ok(classify("sudo systemctl stop waydroid")["decision"]=="deny","matriz nega farm/sudo")
txt,meta=compact("bug "+"x "*9000); ok(meta["kind"]=="codigo" and meta["tokensAfter"]<=13000,"compact adaptativo código")
# Rodada 43: FIFO e symlink pra /dev/zero travavam o manifest pra sempre
# (size 0 <= teto, read sem fim). Subprocess com timeout: regressao
# falha rapido em vez de travar a suite.
import subprocess, textwrap
with tempfile.TemporaryDirectory() as d:
 open(d+"/a.txt","w").write("oi")
 os.mkfifo(d+"/canal"); os.symlink("/dev/zero",d+"/zero")
 os.symlink("a.txt",d+"/atalho")
 code=textwrap.dedent("""
  import json,sys; sys.path.insert(0,sys.argv[1])
  from mission_guard import manifest
  print(json.dumps(manifest(sys.argv[2])))
 """)
 try:
  r=subprocess.run([sys.executable,"-c",code,os.path.dirname(os.path.abspath(__file__)),d],
                   capture_output=True,text=True,timeout=5)
 except subprocess.TimeoutExpired:
  raise AssertionError("manifest travou em FIFO/symlink /dev/zero")
 import json as _json; m=_json.loads(r.stdout)
 ok(m["canal"]["hash"]=="" and m["zero"]["hash"].startswith("link:"),
    "fifo nao aberto, symlink /dev/zero nao seguido")
 ok(m["a.txt"]["hash"] and m["atalho"]["hash"].startswith("link:"),
    "regular hasheado, symlink hasheia o alvo")
 antes={"files":m}
 os.remove(d+"/atalho"); os.symlink("outro.txt",d+"/atalho")
 ok(diff_summary(antes,d)["changed"]==["atalho"],"retarget de symlink detectado")
# Rodada 64: teto MAX_FILES truncava em silencio (450 reais = 400 no
# manifesto, diff 0/0/0 com mudanca alem do teto). Agora declara.
from mission_guard import manifest_info, MAX_FILES, MAX_HASH_BYTES
with tempfile.TemporaryDirectory() as d:
 for i in range(MAX_FILES+50):
  open(f"{d}/f{i:04d}.txt","w").write("x")
 pub,snap=snapshot(d,d+"/state","t64")
 ok(pub["manifest"]=={"truncado":True,"vistos":MAX_FILES+50,
    "limite":MAX_FILES,"semHash":0,"linksDirNaoAuditados":0,
    "semAcesso":0} and pub["fileCount"]==MAX_FILES,
    "truncamento declarado com vistos/limite")
 open(f"{d}/f{MAX_FILES+49:04d}.txt","w").write("MUDOU")
 dif=diff_summary(snap,d)
 ok(dif["truncado"] is True and dif["manifestDepois"]["vistos"]==MAX_FILES+50,
    "diff truncado declarado, nao 0/0/0 fingindo total")
 # snapshot antigo sem info e no teto = truncado declarado
 ok(diff_summary({"files":snap["files"]},d)["truncado"] is True,
    "antes legado no teto declara truncado")
with tempfile.TemporaryDirectory() as d:
 open(d+"/a.txt","w").write("oi")
 with open(d+"/grande.bin","wb") as fh: fh.truncate(MAX_HASH_BYTES+1)
 man,info=manifest_info(d)
 ok(info["truncado"] is False and info["semHash"]==1
    and man["grande.bin"]["hash"]=="",
    "regular acima do teto de hash contado em semHash")
 ok(manifest(d)==man,"manifest() compat devolve so o manifesto")
# Rodada 69: symlink de dir e pasta vazia eram invisiveis (diff 0/0/0
# em escrita atraves do link, retarget e troca de pasta vazia).
with tempfile.TemporaryDirectory() as d, \
     tempfile.TemporaryDirectory() as fora:
 open(fora+"/alvo.txt","w").write("v1")
 os.symlink(fora,d+"/atalho-dir"); os.makedirs(d+"/vazia")
 os.makedirs(d+"/real"); open(d+"/real/x.txt","w").write("x")
 os.symlink(d+"/real",d+"/atalho-interno")
 open(d+"/a.txt","w").write("oi")
 man,info=manifest_info(d)
 ok(man["atalho-dir"]["hash"].startswith("link:")
    and man["vazia/"]["hash"]=="dir:"
    and info["linksDirNaoAuditados"]==1,
    "symlink de dir e pasta vazia no manifesto, link externo declarado")
 antes={"files":man,"manifest":info}
 dif=diff_summary(antes,d)
 ok(dif["counts"]=={"added":0,"removed":0,"changed":0}
    and dif["coberturaIncompleta"] is True
    and dif["linksDirNaoAuditados"]==1,
    "diff limpo com link externo declara cobertura incompleta")
 os.remove(d+"/atalho-dir"); os.symlink("/tmp",d+"/atalho-dir")
 ok(diff_summary(antes,d)["changed"]==["atalho-dir"],
    "retarget de symlink de dir detectado")
 os.rmdir(d+"/vazia"); os.makedirs(d+"/outra-vazia")
 dif=diff_summary(antes,d)
 ok("outra-vazia/" in dif["added"] and "vazia/" in dif["removed"],
    "troca de pasta vazia detectada")
print(f"TOTAL PASS {n}")
