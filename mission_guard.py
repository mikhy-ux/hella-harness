"""Snapshot/diff somente leitura + sandbox leve + tool cards (código nosso).
Padrões: Cline shadow-git (ideia), Codex sandbox/aprovação separados (ideia).
Nunca escreve no projeto: snapshot é manifesto hash em state dir; git só
status/diff. Rollback NÃO é automático — exige aprovação por ação."""
import hashlib, json, os, re, resource, subprocess, time

EXCLUDE_DIRS={".git","__pycache__","node_modules","webkit",".cache","snapshots"}
EXCLUDE_RE=re.compile(r'(\.env|token|secret|credential|id_rsa|\.pem$|\.key$|cookies|\.log$|\.sqlite)',re.I)
MAX_FILES=400; MAX_HASH_BYTES=2*1024*1024

def _git(cwd,*args):
    try:
        r=subprocess.run(["git","-C",cwd,*args],capture_output=True,text=True,timeout=10)
        return r.stdout.strip() if r.returncode==0 else ""
    except Exception: return ""

def manifest(root):
    out={}
    for base,dirs,files in os.walk(root):
        dirs[:]=[d for d in dirs if d not in EXCLUDE_DIRS]
        for f in sorted(files):
            if len(out)>=MAX_FILES: return out
            p=os.path.join(base,f); rel=os.path.relpath(p,root)
            if EXCLUDE_RE.search(rel): continue
            try:
                st=os.stat(p); h=""
                if st.st_size<=MAX_HASH_BYTES:
                    h=hashlib.sha256(open(p,'rb').read()).hexdigest()[:16]
                out[rel]={"size":st.st_size,"mtime":int(st.st_mtime),"hash":h}
            except OSError: pass
    return out

def snapshot(root,state_dir,task_id):
    snap={"taskId":task_id,"ts":int(time.time()),"root":root,
      "git":{"branch":_git(root,"branch","--show-current"),
             "status":_git(root,"status","--porcelain")[:4000],
             "diffStat":_git(root,"diff","--stat")[:2000]},
      "files":manifest(root)}
    snap["fileCount"]=len(snap["files"])
    try:
        d=os.path.join(state_dir,"snapshots"); os.makedirs(d,exist_ok=True)
        path=os.path.join(d,task_id+".json")
        json.dump(snap,open(path,"w"),ensure_ascii=False)
        snap["path"]=path
    except Exception: snap["path"]=None
    return {k:snap[k] for k in ("taskId","ts","fileCount","path","git")}, snap

def diff_summary(before,root):
    after=manifest(root); b=before.get("files",{})
    added=sorted(set(after)-set(b)); removed=sorted(set(b)-set(after))
    changed=sorted(k for k in set(after)&set(b)
                   if after[k]["hash"]!=b[k]["hash"] or after[k]["size"]!=b[k]["size"])
    return {"added":added[:50],"removed":removed[:50],"changed":changed[:50],
      "counts":{"added":len(added),"removed":len(removed),"changed":len(changed)},
      "gitDiffStat":_git(root,"diff","--stat")[:2000],
      "rollback":"manual com aprovação explícita por ação; nada desfeito automaticamente"}

TOOL_RE=re.compile(r'^\s*(?:[⚙🛠>*-]\s*)?(bash|shell|read|edit|write|grep|glob|search|fetch|task|tool)[:\s]',re.I)
def tool_cards(output):
    """Agrupa linhas de ferramenta da saída em cards contáveis, sem lixo."""
    groups={}
    for line in (output or "").splitlines():
        m=TOOL_RE.match(line)
        if m:
            k=m.group(1).lower(); g=groups.setdefault(k,{"tool":k,"count":0,"samples":[]})
            g["count"]+=1
            if len(g["samples"])<3: g["samples"].append(line.strip()[:160])
    return sorted(groups.values(),key=lambda g:-g["count"])

def terminal_view(output,limit=80):
    """Terminal somente leitura: últimas linhas, sem executar nada."""
    lines=[l[:240] for l in (output or "").splitlines() if l.strip()]
    return {"readOnly":True,"lines":lines[-limit:],"totalLines":len(lines)}

SECRET_ENV=re.compile(r'(TOKEN|SECRET|KEY|PASSWORD|CREDENTIAL|AUTH)',re.I)
def sandbox_env(base=None):
    env={k:v for k,v in (base or os.environ).items() if not SECRET_ENV.search(k)}
    env["PATH"]="/usr/local/bin:"+env.get("PATH","/usr/bin:/bin")
    env["HELLA_SANDBOX"]="cwd-allowlist+env-scrub+rlimits; rede não isolada (sem namespace)"
    return env

def sandbox_preexec(cpu_seconds=900):
    def _apply():
        resource.setrlimit(resource.RLIMIT_CPU,(cpu_seconds,cpu_seconds+30))
        resource.setrlimit(resource.RLIMIT_NOFILE,(512,512))
        resource.setrlimit(resource.RLIMIT_FSIZE,(256*1024*1024,)*2)
        os.nice(5)
    return _apply

SANDBOX_DESIGN={
 "cwd":"somente ~/.local/share/hella-app (allowlist)",
 "env":"segredos removidos por nome; sem token A2A no ambiente do trabalhador",
 "limites":"RLIMIT_CPU/NOFILE/FSIZE + nice 5 + timeout 900s + 1 tarefa",
 "rede":"NÃO isolada nesta rodada (namespace exige teste/sudo agrupado); matriz nega download sem aprovação",
 "escrita":"matriz deny>ask>allow; snapshot antes, diff depois, rollback manual aprovado",
 "serviços":"fora do alcance: matriz nega systemctl stop/restart/disable",
}
