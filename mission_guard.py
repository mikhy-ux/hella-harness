"""Snapshot/diff somente leitura + sandbox leve + tool cards (código nosso).
Padrões: Cline shadow-git (ideia), Codex sandbox/aprovação separados (ideia).
Nunca escreve no projeto: snapshot é manifesto hash em state dir; git só
status/diff. Rollback NÃO é automático — exige aprovação por ação."""
import hashlib, json, os, re, resource, stat, subprocess, time

EXCLUDE_DIRS={".git","__pycache__","node_modules","webkit",".cache","snapshots"}
EXCLUDE_RE=re.compile(r'(\.env|token|secret|credential|id_rsa|\.pem$|\.key$|cookies|\.log$|\.sqlite)',re.I)
MAX_FILES=400; MAX_HASH_BYTES=2*1024*1024

def _git(cwd,*args):
    try:
        # rodada 50: status/diff --stat inteiros em memoria antes do
        # corte [:4000]; agora cabeca sob teto (uso real <=4000 chars).
        from leitura_limitada import executar_limitado
        r=executar_limitado(["git","-C",cwd,*args],65536,10,modo="cabeca")
        return r.stdout.decode("utf-8",errors="replace").strip() if r.returncode==0 else ""
    except Exception: return ""

def _hash_regular(p):
    """Hash de arquivo regular com teto, ou "" se nao der pra provar.

    Rodada 43: o manifest abria qualquer caminho com size<=teto --
    FIFO travava no open/read pra sempre e symlink pra /dev/zero
    (size 0 no stat) lia infinito ate estourar a RAM, bem no snapshot
    pre/pos-missao. O_NOFOLLOW+O_NONBLOCK+fstat fecham tambem a troca
    do arquivo entre o lstat e a abertura; leitura em pedacos com
    parada no teto+1 cobre crescimento durante a leitura.
    """
    fd=os.open(p,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0)
               |getattr(os,"O_NONBLOCK",0))
    try:
        st=os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size>MAX_HASH_BYTES:
            return ""
        h=hashlib.sha256(); total=0
        while True:
            pedaco=os.read(fd,min(65536,MAX_HASH_BYTES+1-total))
            if not pedaco: break
            total+=len(pedaco)
            if total>MAX_HASH_BYTES: return ""
            h.update(pedaco)
        return h.hexdigest()[:16]
    finally:
        os.close(fd)

MAX_ENTRADAS_WALK=20000

def manifest_info(root):
    """(manifesto, info). Rodada 64: o teto MAX_FILES truncava em
    silencio -- 450 arquivos reais viravam fileCount 400 e o diff
    pos-missao dava 0/0/0 com mudanca/remocao/criacao alem do teto
    (provado). Agora truncamento e declarado (vistos/limite/semHash),
    a ordem e deterministica (dirs ordenados: ponto de corte estavel
    entre antes/depois) e a varredura em si tem teto de entradas.
    Arquivo regular acima de MAX_HASH_BYTES segue sem hash (so size
    detecta), mas contado em semHash em vez de invisivel.
    Rodada 69: symlink de diretorio caia em dirs (os.walk nao desce
    nem lista em files) e pasta vazia idem -- escrita atraves do
    link, retarget e troca de pasta vazia davam diff 0/0/0 (provado);
    diretorio tambem nao contava no teto de entradas. Agora symlink
    de dir entra como link (retarget detectado, destino nunca aberto
    nem descido: alvo fora da raiz, ou em dir excluido, conta em
    linksDirNaoAuditados -- escrita atraves dele segue invisivel,
    mas declarada, nao fingida), pasta vazia entra como marcador
    rel+"/" e diretorio conta no teto. Dir sem acesso conta em
    semAcesso (onerror do walk) em vez de sumir em silencio."""
    out={}; vistos=0; sem_hash=0; entradas=0; truncado=False
    links_dir=0; sem_acesso=0
    raiz_real=os.path.realpath(root)
    def _sem_acesso(_e):
        nonlocal sem_acesso; sem_acesso+=1
    for base,dirs,files in os.walk(root,onerror=_sem_acesso):
        dirs.sort()
        descer=[]
        for dname in dirs:
            entradas+=1
            if entradas>MAX_ENTRADAS_WALK:
                truncado=True; break
            p=os.path.join(base,dname); rel=os.path.relpath(p,root)
            try: st=os.lstat(p)
            except OSError: continue
            if stat.S_ISLNK(st.st_mode):
                if EXCLUDE_RE.search(rel): continue
                alvo=os.path.realpath(p)
                dentro=(alvo==raiz_real or alvo.startswith(
                    raiz_real+os.sep))
                excluido=dentro and bool(EXCLUDE_DIRS.intersection(
                    os.path.relpath(alvo,raiz_real).split(os.sep)))
                if not dentro or excluido: links_dir+=1
                vistos+=1
                if len(out)>=MAX_FILES:
                    truncado=True; continue
                try:
                    h="link:"+hashlib.sha256(
                        os.readlink(p).encode("utf-8","surrogateescape")
                    ).hexdigest()[:16]
                except OSError: continue
                out[rel]={"size":st.st_size,
                          "mtime":int(st.st_mtime),"hash":h}
                continue
            if dname in EXCLUDE_DIRS: continue
            descer.append(dname)
            if EXCLUDE_RE.search(rel): continue
            try:
                with os.scandir(p) as it:
                    vazia=next(it,None) is None
            except OSError:
                vazia=False  # walk conta semAcesso ao tentar descer
            if vazia:
                vistos+=1
                if len(out)>=MAX_FILES:
                    truncado=True; continue
                out[rel+"/"]={"size":0,"mtime":0,"hash":"dir:"}
        dirs[:]=descer
        if entradas>MAX_ENTRADAS_WALK: break
        for f in sorted(files):
            entradas+=1
            if entradas>MAX_ENTRADAS_WALK:
                truncado=True; break
            p=os.path.join(base,f); rel=os.path.relpath(p,root)
            if EXCLUDE_RE.search(rel): continue
            vistos+=1
            if len(out)>=MAX_FILES:
                truncado=True; continue
            try:
                st=os.lstat(p); h=""
                if stat.S_ISLNK(st.st_mode):
                    # Nao segue: hash do alvo (string) detecta retarget
                    # sem abrir o destino, seja ele o que for.
                    h="link:"+hashlib.sha256(
                        os.readlink(p).encode("utf-8","surrogateescape")
                    ).hexdigest()[:16]
                elif stat.S_ISREG(st.st_mode):
                    if st.st_size<=MAX_HASH_BYTES:
                        h=_hash_regular(p)
                    if not h: sem_hash+=1
                # FIFO/device/socket: entra no manifesto (added/removed
                # detectavel) mas nunca e aberto.
                out[rel]={"size":st.st_size,"mtime":int(st.st_mtime),"hash":h}
            except OSError: pass
        if entradas>MAX_ENTRADAS_WALK: break
    info={"truncado":truncado,"vistos":vistos,"limite":MAX_FILES,
          "semHash":sem_hash,"linksDirNaoAuditados":links_dir,
          "semAcesso":sem_acesso}
    return out,info

def manifest(root):
    return manifest_info(root)[0]

def snapshot(root,state_dir,task_id):
    files,info=manifest_info(root)
    snap={"taskId":task_id,"ts":int(time.time()),"root":root,
      "git":{"branch":_git(root,"branch","--show-current"),
             "status":_git(root,"status","--porcelain")[:4000],
             "diffStat":_git(root,"diff","--stat")[:2000]},
      "files":files,"manifest":info}
    snap["fileCount"]=len(snap["files"])
    try:
        d=os.path.join(state_dir,"snapshots"); os.makedirs(d,exist_ok=True)
        path=os.path.join(d,task_id+".json")
        json.dump(snap,open(path,"w"),ensure_ascii=False)
        snap["path"]=path
    except Exception: snap["path"]=None
    return {k:snap[k] for k in ("taskId","ts","fileCount","path","git",
            "manifest")}, snap

def diff_summary(before,root):
    after,info=manifest_info(root); b=before.get("files",{})
    # Snapshot antigo sem info: no teto nao da pra distinguir exatos
    # MAX_FILES de truncado -- declara truncado em vez de fingir total.
    antes_info=before.get("manifest") or {}
    antes_truncado=antes_info.get("truncado", len(b)>=MAX_FILES)
    added=sorted(set(after)-set(b)); removed=sorted(set(b)-set(after))
    changed=sorted(k for k in set(after)&set(b)
                   if after[k]["hash"]!=b[k]["hash"] or after[k]["size"]!=b[k]["size"])
    links_dir=max(antes_info.get("linksDirNaoAuditados",0),
                  info["linksDirNaoAuditados"])
    sem_acesso=max(antes_info.get("semAcesso",0),info["semAcesso"])
    truncado=bool(info["truncado"] or antes_truncado)
    return {"added":added[:50],"removed":removed[:50],"changed":changed[:50],
      "counts":{"added":len(added),"removed":len(removed),"changed":len(changed)},
      "truncado":truncado,
      # Rodada 69: counts nao sao total quando ha link de dir nao
      # auditado ou dir sem acesso -- cobertura declarada parcial.
      "linksDirNaoAuditados":links_dir,"semAcesso":sem_acesso,
      "coberturaIncompleta":bool(truncado or links_dir or sem_acesso),
      "manifestAntes":antes_info,"manifestDepois":info,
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
 "farm":"fora do alcance: matriz nega systemctl waydroid; snapshot não lê Waydroid",
}
