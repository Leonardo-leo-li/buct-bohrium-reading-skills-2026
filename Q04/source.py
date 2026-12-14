"""Read-only SQLite projection and explicit unit-of-analysis audit. Stdlib only."""
from collections import defaultdict, Counter
from contextlib import closing
import json, math, sqlite3, statistics, hashlib, sys
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from pathlib import Path


def finite_display(x):
    try:
        approx=float(x)
    except OverflowError as exc:
        raise ValueError("rescale: value outside plotting range") from exc
    if not math.isfinite(approx) or (approx==0 and x!=0):
        raise ValueError("rescale: value outside plotting range")
    return x.numerator if isinstance(x,Fraction) and x.denominator==1 else approx


def exact_value(raw):
    if isinstance(raw,int):
        return Fraction(raw)
    if isinstance(raw,float):
        return Fraction(raw) if math.isfinite(raw) else None
    if not isinstance(raw,str) or len(raw.strip())>128:
        raise ValueError("expected a bounded decimal number")
    d=Decimal(raw.strip())
    if not d.is_finite():
        return None
    if d!=0 and abs(d.as_tuple().exponent)>400:
        raise ValueError("decimal scale outside supported range")
    return Fraction(d)


def exact_unit(unit):
    if 'value_ratio' in unit:
        return Fraction(*map(int,unit['value_ratio']))
    return Fraction(unit['value'])


def standard_deviation(values):
    v=statistics.variance(values)
    with localcontext() as ctx:
        ctx.prec=70
        return Fraction((Decimal(v.numerator)/Decimal(v.denominator)).sqrt())


def dump(p, obj):
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf8')


def sha(path):
    with path.open('rb') as f:
        h=hashlib.sha256()
        for block in iter(lambda:f.read(1048576),b''):
            h.update(block)
        return h.hexdigest()


def q(x):
    return '"'+x.replace('"','""')+'"'


def key(x):
    if x is None or not str(x).strip() or isinstance(x,(float,bytes)):
        raise ValueError('keys must be nonempty integer/text values')
    return str(x)


def get_db(path):
    db=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("BEGIN")
    return db


def inventory(db):
    return {name:[r[1] for r in db.execute('PRAGMA table_info('+q(name)+')')]
            for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")}


def project(db,schema,name,cols):
    if name not in schema or not set(cols)<=set(schema[name]):
        raise ValueError('unknown table or column '+name+' '+repr(cols))
    sql='SELECT '+', '.join(map(q,cols))+' FROM '+q(name)+' ORDER BY 1'
    return sql,list(db.execute(sql))


def read_data(db,plan,plan_options):
    schema=inventory(db)
    common={'table','row','sample','group','value','unit','groups','lookup','unit_col','replicates','missing','min','max'}
    allowed=common|set(plan_options)
    if set(plan)-allowed: raise ValueError('unknown option(s): '+str(set(plan)-allowed))
    if not isinstance(plan.get('groups'),list) or not plan['groups'] or not all(isinstance(x,str) and x.strip() for x in plan['groups']):
        raise ValueError('supply all expected groups as an ordered list of strings')
    if 'missing' in plan and (not isinstance(plan['missing'],list) or not all(isinstance(x,str) for x in plan['missing'])):
        raise ValueError('use a list of string missing codes')
    if not all(isinstance(plan[t],(float,int)) and math.isfinite(plan[t]) for t in ['min','max'] if t in plan):
        raise ValueError('invalid limit')
    if plan.get('min',-math.inf)>plan.get('max',math.inf): raise ValueError('reversed limits')
    if not plan['unit'].strip(): raise ValueError('specify a verified unit, or dimensionless')
    lookup=plan.get('lookup')
    dimension={}
    queries=[]
    if lookup is not None:
        if set(lookup)!={'key','table','fk'}: raise ValueError('invalid lookup options')
        sql,rows=project(db,schema,lookup['table'],[lookup['key'],plan['group']])
        queries.append(sql)
        for k,g in rows:
            k=key(k)
            if k in dimension: raise ValueError('dimension key is not unique: '+k)
            dimension[k]=key(g)
    fields=[plan['row'],plan['sample'],lookup['fk'] if lookup is not None else plan['group'],plan['value']]
    if 'unit_col' in plan: fields.append(plan['unit_col'])
    sql,records=project(db,schema,plan['table'],fields)
    queries.append(sql)
    seen=set()
    audit=[]
    cells=defaultdict(list)
    used=set()
    for r,s,g,raw,*unit in records:
        r,s,g=key(r),key(s),key(g)
        if r in seen: raise ValueError('duplicate observation id: '+r)
        seen.add(r)
        fk=g if lookup is not None else None
        if lookup is not None:
            if fk not in dimension: raise ValueError('unmatched foreign key: '+fk)
            g=dimension[fk]
            used.add(fk)
        if unit and unit[0]!=plan['unit']: raise ValueError('inconsistent unit at '+r)
        status='keep'
        if raw is None or str(raw).strip() in plan.get('missing',['']):
            status='missing'
        else:
            try:
                x=exact_value(raw)
                if x is None: status='nonfinite'
                elif ('min' in plan and x<Fraction(str(plan['min']))) or ('max' in plan and x>Fraction(str(plan['max']))):
                    status='out_of_range'
            except (ValueError,TypeError,OverflowError,InvalidOperation):
                status='invalid'
        if status=='keep': cells[g,s].append((r,x))
        audit.append(dict(row=r,sample=s,group=g,lookup_key=fk,raw=repr(raw),status=status))
    if not cells: raise ValueError('no eligible observations')
    policy=plan.get('replicates','reject')
    if policy not in ('reject','mean'): raise ValueError('invalid replicate policy')
    units=[]
    for (g,s),values in sorted(cells.items()):
        if len(values)>1 and policy!='mean': raise ValueError('repeated measurement without explicit mean policy')
        exact=statistics.mean(v for _,v in values)
        units.append(dict(group=g,sample=s,value=finite_display(exact),
                          value_ratio=[str(exact.numerator),str(exact.denominator)],rows=[r for r,_ in values]))
    if set(plan['groups'])!={r['group'] for r in audit}: raise ValueError('unexpected or missing group in raw source')
    expected=plan.get('groups')
    if expected is not None and (set(expected)!={u['group'] for u in units} or len(set(expected))!=len(expected)):
        raise ValueError('group mismatch or empty group after filtering')
    return dict(schema=schema,queries=queries,records=len(audit),kept_units=len(units),
                status=dict(Counter(a['status'] for a in audit)),
                dimension_rows=len(dimension),matched_keys=len(used)),audit,units


def main(solve,options=(),*,manifest_contract=None):
    if len(sys.argv)==2:
        with closing(get_db(Path(sys.argv[1]))) as db:
            print(json.dumps(inventory(db),ensure_ascii=False,indent=2))
        return
    if len(sys.argv)!=4: raise SystemExit('usage: python run.py data.sqlite [plan.json NEW_DIR]')
    path,planfile,out=map(Path,sys.argv[1:])
    plan=json.loads(planfile.read_text(encoding='utf-8-sig'))
    if out.exists(): raise FileExistsError('choose a fresh run directory')
    wal=Path(str(path)+'-wal')
    if wal.exists() and wal.stat().st_size: raise ValueError('use a consistent SQLite snapshot, active WAL')
    digest=sha(path)
    with closing(get_db(path)) as db:
        meta,audit,units=read_data(db,plan,options)
    if digest!=sha(path) or (wal.exists() and wal.stat().st_size): raise ValueError('source changed during read')
    out.mkdir(parents=True)
    dump(out/'plan.json',plan)
    dump(out/'audit.json',audit)
    dump(out/'units.json',units)
    dump(out/'source.json',dict(meta,db_sha256=digest))
    with closing(sqlite3.connect(out/'analysis.sqlite')) as output:
        output.execute('CREATE TABLE sample_values (arm TEXT, sample_id TEXT, value REAL, value_num TEXT NOT NULL, value_den TEXT NOT NULL, PRIMARY KEY(arm,sample_id))')
        output.execute('CREATE TABLE lineage (row_id TEXT PRIMARY KEY, arm TEXT, sample_id TEXT, original_repr TEXT, outcome TEXT)')
        output.executemany('INSERT INTO sample_values VALUES (?,?,?,?,?)',
                           [(u['group'],u['sample'],float(u['value']),*u['value_ratio']) for u in units])
        output.executemany('INSERT INTO lineage VALUES (?,?,?,?,?)',[(r['row'],r['group'],r['sample'],r['raw'],r['status']) for r in audit])
        output.commit()
    solve(out,plan,meta,units)
    base=Path(__file__).parent
    if manifest_contract is None:
        files={p.name:sha(p) for p in sorted(out.iterdir()) if p.is_file()}
        code={p.name:sha(p) for p in base.glob('*.py')}
    else:
        names,modules=manifest_contract
        actual=list(out.iterdir())
        if {p.name for p in actual}!=names or any(p.is_symlink() or not p.is_file() or p.stat().st_size==0 for p in actual):
            raise ValueError("cannot manifest an incomplete workflow")
        files={name:sha(out/name) for name in sorted(names)}
        code={name:sha(base/name) for name in sorted(modules)}
    dump(out/'manifest.json',dict(files=files,code=code))
    print('wrote',len(files),'files and manifest')


if __name__=='__main__':
    with closing(get_db(Path(sys.argv[1]))) as con:
        print(json.dumps(inventory(con),ensure_ascii=False,indent=2))
