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
ok(classify("systemctl stop servico-qualquer")["decision"]=="deny","matriz nega parar serviço")
txt,meta=compact("bug "+"x "*9000); ok(meta["kind"]=="codigo" and meta["tokensAfter"]<=13000,"compact adaptativo código")
print(f"TOTAL PASS {n}")
