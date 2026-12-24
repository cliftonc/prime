"""Finds names primegen should reject but accepts. Not part of run.sh: with no
arguments it takes about four minutes.

    names.py [roles] [words-file]

Each word from `ultra spec` and the compiler binary is used as a table, column,
primary key and struct name. App code using every generated function is built
against stub/lib.ultra, which prints the SQL, and run. The output must match
that of an ordinary name. Words primegen rejects are skipped.
"""
import re, subprocess, sys, os, shutil, tempfile
from concurrent.futures import ThreadPoolExecutor
HERE=os.path.dirname(os.path.abspath(__file__))
ULTRA=os.environ.get('ULTRA',os.path.expanduser('~/.local/share/ultralang/latest/bin/ultra'))
env=dict(os.environ); env.setdefault('ULTRA_LIB_PATH',os.path.dirname(os.path.dirname(ULTRA))+'/lib')
TMP=tempfile.mkdtemp(prefix='primegen-names.')
G=TMP+'/primegen'; STUB=HERE+'/stub'
ZW='zqzqzq'
def spec(i,role,w):
    t=w if role in('table','plain') else f'mod_{i}'
    head=f"table {t}"+({'plain':'','struct':' as '+w}.get(role,' as Probe'))+"\n"
    n=w if role=='col' else 'n9'; a=w if role=='text' else 'a9'; k=w if role=='pk' else 'key9'
    return head+f"  {k} int primary\n  {a} text maybe\n  {n} int maybe references {t}\n",t,n,k,a
def attempt(items,dorun):
    d=tempfile.mkdtemp(dir=TMP)
    try:
        sp=[spec(i,*it) for i,it in enumerate(items)]
        open(d+'/t.prime','w').write(''.join(s[0] for s in sp))
        shutil.copytree(STUB,d+'/lib/prime')
        r=subprocess.run([G,d+'/t.prime',d+'/schema'],capture_output=True,text=True)
        if r.returncode: return 'gen: '+r.stderr.strip().replace(d,'')
        o='use prime as p\nuse ./schema/store as store\n'+''.join(f'use ./schema/{s[1]} as {s[1]}\n' for s in sp)
        E='# @effects(read,write,alloc,io,state,trap)\n'
        for i,(src,t,n,k,a) in enumerate(sp):
            S=[l for l in open(f'{d}/schema/{t}.ultra') if l.startswith('struct ')][0].split()[1]
            o+=f'''io probe_{i} (local_zdb) {E}  local_zx:{t}.{S} = {t}.fresh
  local_zx.{n} = 40
  local_zx.{n} += 2
  local_zu = {t}.set_{a} local_zx (p.lit "local_zz")
  {t}.set_{n} local_zx local_zx.{n}
  local_za = {t}.add local_zdb local_zx
  println "a={{local_za}} {{local_zx.{n}}} {{local_zx.{k}}}"
  if local_zx.{n} == 42 && local_zx.{k} > 3
    println "fields ok"
  end
  local_zy:{t}.{S} = {t}.find local_zdb 5
  local_zt:bytes = local_zy.{a}
  local_zq = local_zy.{n} + 1
  println "{{local_zt}} {{local_zq}} {{local_zy.{k}}}"
  local_zs = {t}.save local_zdb local_zy
  local_zr = {t}.remove local_zdb 5
  local_zv:vec = {t}.page local_zdb (p.both ({t}.{n}_is 1) ({t}.{n}_over 1)) {t}.by_{n} 1 2
  local_zw:vec = {t}.all local_zdb ({t}.{k}_under 4)
  local_zw2:vec = {t}.all local_zdb ({t}.{a}_not (p.lit "q"))
  local_zw3:vec = {t}.all local_zdb ({t}.{n}_not 4)
  println "{{local_zs}} {{local_zr}} {{vec_len local_zv}} {{vec_len local_zw}} {{vec_len local_zw2}} {{vec_len local_zw3}}"
  {t}.save local_zdb local_zy
  if {t}.remove local_zdb 5 == 1
    println "removed"
  end
  user_{i} local_zdb local_zy
  if local_zy.{n}
    local_zy.{n} -= 1
  end
  while local_zy.{n} > 100
    local_zy.{n} -= 1
  end
  for local_zi 0 local_zy.{n}
    local_zc = local_zi + local_zy.{n}
  end
  local_zy.{n} = local_zy.{n}
  local_zd = if local_zy.{n} > 1 then local_zy.{n} else 9 end
  println "{{local_zc}} {{local_zd}}"
  local_ks:vec = {t}.keys local_zw
  local_zk:vec = {t}.with_{n} local_zw local_zy.{n}
  println "{{local_zu}} {{vec_len local_ks}} {{vec_len local_zk}} {{local_zy.has_{n}}} {{local_zy.has_{a}}}"
  local_z1:vec = {t}.all local_zdb (p.both ({t}.{n}_in local_ks) (p.both ({t}.{n}_missing) ({t}.{a}_missing)))
  local_z2:vec = {t}.page local_zdb (p.both {t}.{n}_present {t}.{a}_present) (p.down {t}.by_{a}) 1 2
  local_z3:vec = {t}.all local_zdb ({t}.{k}_in local_ks)
  local_z4:vec = {t}.{n}_keys local_zw
  println "{{vec_len local_z4}}"
  println "{{vec_len local_z1}} {{vec_len local_z2}} {{vec_len local_z3}}"
  local_zy.has_{n} = 0
  if {t}.save local_zdb local_zy == 0
    println "refused"
  end
  {t}.clear_{n} local_zy
  local_zm = {t}.clear_{a} local_zy
  if local_zy.has_{n} == 0 && local_zy.has_{a} == 0
    println "cleared {{local_zm}} {{{t}.save local_zdb local_zy}}"
  end
  {t}.set_{n} local_zy 5
  return local_zy.{n}
io user_{i} (local_zdb, local_zrow:{t}.{S}) {E}  return ({t}.save local_zdb local_zrow)
'''
        o+=f'io main () {E}  local_zdb = store.open "h" 1 "u" "d"\n'+''.join(f'  println "@@"\n  probe_{i} local_zdb\n' for i in range(len(sp)))+'  return 0\n'
        open(d+'/main.ultra','w').write(o)
        b=subprocess.run([ULTRA,'build',d,'-o',d+'/x'],capture_output=True,text=True,env=env,timeout=120)
        if b.returncode: return 'build: '+(b.stderr or b.stdout).strip().replace(d,'')
        if not dorun: return None
        r=subprocess.run([d+'/x'],capture_output=True,text=True,timeout=30)
        if r.returncode: return f'rc{r.returncode}'
        parts=r.stdout.split('@@\n')[1:]
        return [(items[i],parts[i]) for i in range(len(items))]
    except subprocess.TimeoutExpired: return 'timeout'
    finally: shutil.rmtree(d,ignore_errors=True)
def expect(role,w,i,part,base):
    s,t,n,k,a=spec(i,role,w)
    return base.replace(ZW,t).replace('n9',n).replace('a9',a).replace('key9',k)
def solve(items,base,out):
    r=attempt(items,True)
    if isinstance(r,str):
        if len(items)==1: out.append((*items[0],r)); return
        m=len(items)//2; solve(items[:m],base,out); solve(items[m:],base,out); return
    for i,(it,part) in enumerate(r):
        if part!=expect(*it,i,part,base): out.append((*it,'WRONG OUTPUT '+part))
def words_from_compiler():
    text=subprocess.run([ULTRA,'spec'],capture_output=True,text=True,env=env).stdout
    text+=' '+' '.join(m.decode() for m in re.findall(rb'[\x20-\x7e]{2,}',open(ULTRA,'rb').read()))
    return sorted(set(re.findall(r'(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9_]{0,40}(?![A-Za-z0-9_])',text)))
def main():
    b=subprocess.run([ULTRA,'build',HERE+'/../../tools/primegen','-o',G],capture_output=True,text=True,env=env)
    if b.returncode: sys.exit(b.stderr or b.stdout)
    roles=(sys.argv[1] if len(sys.argv)>1 else 'table,col,text,pk,struct').split(',')
    words=open(sys.argv[2]).read().split() if len(sys.argv)>2 else words_from_compiler()
    r=attempt([('table',ZW)],True)
    if isinstance(r,str): sys.exit(r)
    base=r[0][1]; jobs=[]
    for role in roles:
        ws=[w for w in words if (w[0].isupper() and '_' not in w if role=='struct' else w==w.lower())]
        jobs+=[[(role,w) for w in ws[i:i+60]] for i in range(0,len(ws),60)]
    def go(c):
        out=[]; solve(c,base,out); return out
    rejected=[]; bad=0
    with ThreadPoolExecutor(8) as ex:
        for out in ex.map(go,jobs):
            for role,w,why in out:
                if why.startswith('gen: '): rejected.append(f'{role} {w}')
                else: bad+=1; print(f'FAIL {role} {w}:',why.replace('\n','; ')[:200],flush=True)
    print('rejected by primegen:',', '.join(rejected))
    print(f'{sum(map(len,jobs))} names tried, {len(rejected)} rejected, {bad} accepted but broken')
    return bad>0
try: code=main()
finally: shutil.rmtree(TMP,ignore_errors=True)
sys.exit(code)
