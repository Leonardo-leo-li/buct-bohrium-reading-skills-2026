"""Reconcile two snapshots and optionally run a fully covered CSV analysis."""
import batch, tempfile, math
from contextlib import redirect_stdout
from source import read_json, read_plan, dump
from pathlib import Path
from collections import defaultdict, Counter
from contextlib import closing
from decimal import Decimal
import csv, hashlib, json, sqlite3, re, sys

def check(b,reason):
    if not b:raise ValueError(reason)
def quoted(t):
    check(isinstance(t,str) and t.strip() and '\0' not in t,'invalid identifier')
    return '"'+t.replace('"','""')+'"'
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def val(v):
    if isinstance(v,bytes):return {'unhandled_blob_hex':v.hex()}
    if isinstance(v,float):return {'stored_real':repr(v)}
    return v
def exact(v,kind):
    if kind=='real':
        if type(v)==float:
            check(math.isfinite(v),'nonfinite REAL')
            return v
        d=exact(v,'decimal')
        number=float(d)
        check(math.isfinite(number) and (not d or number!=0) and abs(d)<2**53,'outside supported REAL range')
        return number
    if kind in ('text','unit'):
        check(isinstance(v,str),'expected text')
        return v
    check(type(v) in (str,int) and re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?',str(v)),'expected exact decimal text or integer')
    return Decimal(v)
def compare(csv_path,db_path,map_path):
    a,b,m=map(Path,(csv_path,db_path,map_path))
    def snapshot():
        for ext in ('-wal','-journal'):
            f=Path(str(b)+ext)
            check(not f.exists() or not f.stat().st_size,'use a static database snapshot without a journal')
        return dict(csv=sha(a),sqlite=sha(b),mapping=sha(m))
    hashes=snapshot()
    p=read_json(m)
    check(set(p)=={'table','locator','keys','fields'},'specify table, locator, keys and fields only')
    table,loc,keys,fields=[p[k] for k in ('table','locator','keys','fields')]
    check(isinstance(keys,list) and keys,'no stable key supplied; cannot compare rows by position')
    check(isinstance(fields,list) and fields,'no mapped observations')
    for f in keys:
        check(set(f)<={'csv','sql','type'} and f.get('type','text') in ('text','integer'),'key type must be text or integer')
    for f in fields:
        check(set(f)<={'csv','sql','kind','expected','missing_csv','missing_sql'} and f['kind'] in ('text','decimal','unit','real'),'unknown field option or kind')
        if f['kind']=='unit':
            check(isinstance(f.get('expected'),str) and f['expected'].strip(),'declare expected unit')
        else:check('expected' not in f,'expected only for units')
        for k in ['missing_csv','missing_sql']:
            check(isinstance(f.get(k,[]),list) and all(isinstance(s,str) for s in f.get(k,[])),'missing codes must be strings')
    left=[z['csv'] for z in keys+fields]
    right=[z['sql'] for z in keys+fields]
    for side in (left,right):
        check(len(side)==len(set(side)),'reuse of a mapped column')
        for name in side:quoted(name)
    quoted(loc)
    out=dict(status='REVIEW',hashes=hashes,mapping=p,records={},matched_keys=0,compared={},issues=[])
    issues=out['issues']
    compared=Counter()
    def add(idx,side,where,row):
        def keypart(f):
            v=row[f[side]]
            if f.get('type')=='integer':
                if type(v) not in (int,str) or not re.fullmatch(r'0|-?[1-9][0-9]*',str(v)):return None
                return str(v)
            return v
        k=tuple(keypart(f) for f in keys)
        if not all(isinstance(v,str) and v.strip() for v in k):
            issues.append(dict(reason='missing_or_nontext_key',side=side,at=where,raw=[val(row[f[side]]) for f in keys]))
            return
        idx[k].append((where,row))
    A,B=defaultdict(list),defaultdict(list)
    with a.open('r',encoding='utf-8-sig',newline='') as fp:
        check(a.suffix.lower() in ('.csv','.tsv'),'require CSV or TSV')
        rows=csv.reader(fp,strict=True,delimiter='\t' if a.suffix.lower()=='.tsv' else ',')
        names=next(rows,[])
        check(len(names)==len(set(names)) and set(left)<=set(names) and all(n.strip() for n in names),'missing, empty or duplicate CSV header')
        out['records']['csv']=0
        for line in rows:
            check(len(line)==len(names),'ragged CSV record ending at line '+str(rows.line_num))
            add(A,'csv',rows.line_num,dict(zip(names,line)))
            out['records']['csv']+=1
    with closing(sqlite3.connect(b.resolve().as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        sch=db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()
        check(sch and sch[0] and not re.search(r'CREATE\s+VIRTUAL',sch[0],re.I),'require a named ordinary table')
        cols=[r[1] for r in db.execute('PRAGMA table_info('+quoted(table)+')')]
        check(set([loc]+right)<=set(cols),'unknown SQL column')
        select=[loc]+[c for c in right if c!=loc]
        sql='SELECT '+','.join(map(quoted,select))+' FROM '+quoted(table)+' ORDER BY '+quoted(loc)
        out['sql']=sql
        seen=set()
        for line in db.execute(sql):
            where=line[0]
            check(type(where) in (str,int) and str(where).strip() and where not in seen,'missing or repeated SQL locator')
            seen.add(where)
            add(B,'sql',where,dict(zip(select,line)))
        out['records']['sql']=len(seen)
    check(snapshot()==hashes,'snapshot changed while reading')
    check(min(out['records'].values())>0,'empty source')
    for k in sorted(A.keys()|B.keys()):
        info=dict(key=list(k),csv_end_lines=[n for n,_ in A[k]],sql_positions=[n for n,_ in B[k]])
        for side,source in [('csv',A),('sql',B)]:
            if len(source[k])!=1:
                issues.append(dict(info,reason=('missing_' if not source[k] else 'duplicate_')+side+'_key'))
        if len(A[k])!=1 or len(B[k])!=1:continue
        out['matched_keys']+=1
        for f in fields:
            v,w=A[k][0][1][f['csv']],B[k][0][1][f['sql']]
            detail=dict(info,csv_field=f['csv'],sql_field=f['sql'],reference=val(v),candidate=val(w))
            na=v is None or v in ('',*f.get('missing_csv',[]))
            nb=w is None or w in ('',*f.get('missing_sql',[]))
            if na or nb:
                reason='both_missing' if na and nb else ('missing_csv_value' if na else 'missing_sql_value')
                issues.append(dict(detail,reason=reason))
                continue
            if f['kind']=='real' and type(w) is not float:
                issues.append(dict(detail,reason='unresolved_type_or_precision'))
                continue
            try:u=exact(v,f['kind']);z=exact(w,f['kind'])
            except (ValueError,ArithmeticError):
                issues.append(dict(detail,reason='unresolved_type_or_precision'));continue
            compared[f['kind']]+=1
            if f['kind']=='unit' and (u!=f['expected'] or z!=f['expected']):
                issues.append(dict(detail,reason='unit_conflict',expected=f['expected']))
            elif u!=z:issues.append(dict(detail,reason='changed_'+f['kind']))
    out['compared']=dict(compared)
    review={'missing_or_nontext_key','both_missing','unresolved_type_or_precision'}
    out['status']='CONFLICT' if any(i['reason'] not in review for i in issues) else 'REVIEW' if issues else 'MATCH'
    out['counts']=dict(Counter(i['reason'] for i in issues))
    return out

def coverage(p,m):
    keys={f['csv'] for f in m['keys']}
    fields={f['csv']:f for f in m['fields']}
    check('table' not in p,'select the flat file as the analysis source')
    for role in ('row','sample','group'):
        if role in p:
            name=p[role]
            check(name in keys or fields.get(name,{}).get('kind')=='text','map identity/group as text or key: '+name)
    for name,spec in p['measures'].items():
        check(fields.get(name,{}).get('kind') in ('decimal','real'),'map a numeric field for '+name)
        if isinstance(spec,dict) and 'unit_col' in spec:
            f=fields.get(spec['unit_col'],{})
            check(f.get('kind')=='unit' and f['expected']==spec['unit'],'map and check unit for '+name)

def run(args):
    replay=args[:1]==['--check']
    if replay:args=args[1:]
    check(len(args)==5 or (len(args)==3 and not replay),'cross.py [--check] DATA.csv DB MAP.json [RULES.json OUT]')
    a,b,m=map(Path,args[:3])
    report=compare(a,b,m)
    if len(args)==3:
        print(json.dumps(report,ensure_ascii=True,allow_nan=False))
        return report['status']
    plan,out=map(Path,args[3:])
    if not replay:check(not out.exists() and not out.is_symlink(),'choose fresh OUT')
    out.parent.mkdir(parents=True,exist_ok=True)
    report['hashes'].update(rules=sha(plan),cross_code=sha(Path(__file__)))
    report['analysis']='held'
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        w=Path(tmp)/'run'
        w.mkdir()
        if report['status']=='MATCH':
            try:
                coverage(read_plan(plan),report['mapping'])
                with redirect_stdout(sys.stderr):batch.build(a,plan,w/'analysis')
            except Exception as e:
                raise ValueError('mapped data agreed but analysis failed: '+str(e)) from e
            report['analysis']='flat snapshot only'
        for f,name in [(a,'csv'),(b,'sqlite'),(m,'mapping'),(plan,'rules')]:
            check(sha(f)==report['hashes'][name],'input changed: '+name)
        dump(w/'reconciliation.json',report)
        if replay:
            check(batch.hashes(w)==batch.hashes(out),'replay mismatch')
        else:
            check(not out.exists() and not out.is_symlink(),'choose fresh OUT')
            w.rename(out)
    brief={k:report[k] for k in ['status','matched_keys','compared','counts','analysis']}
    brief['first_issues']=report['issues'][:3]
    brief['replay']=replay
    print(json.dumps(brief,ensure_ascii=True))
    return report['status']

if __name__=='__main__':
    try:status=run(sys.argv[1:])
    except Exception as e:
        print(json.dumps(dict(status='REVIEW',error=str(e)),ensure_ascii=True))
        status='REVIEW'
    sys.exit({'MATCH':0,'CONFLICT':1,'REVIEW':2}[status])
