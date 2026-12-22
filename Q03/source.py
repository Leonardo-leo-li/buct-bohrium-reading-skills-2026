"""Read-only SQLite projection and explicit unit-of-analysis audit. Stdlib only."""
from collections import defaultdict, Counter
from contextlib import closing
import json, math, sqlite3, statistics, hashlib, sys, re
from pathlib import Path
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction

DECIMAL_TEXT=re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
NONFINITE_TEXT=re.compile(r"[+-]?(?:nan|inf(?:inity)?)", re.ASCII|re.IGNORECASE)


def text_decimal(raw):
    token=raw.strip()
    if len(token)>128:
        raise ValueError('number too long to reconcile')
    if NONFINITE_TEXT.fullmatch(token):
        return None
    if not DECIMAL_TEXT.fullmatch(token):
        raise ValueError('expected ASCII decimal or scientific notation')
    d=Decimal(token)
    if d!=0 and abs(d.as_tuple().exponent)>400:
        raise ValueError('decimal scale outside supported range')
    return d


def numeric_missing(codes):
    integers, reals=set(),set()
    for code in codes:
        try:
            d=text_decimal(code)
        except (ValueError,InvalidOperation):
            continue  # Such codes still match literal TEXT.
        if d is None:
            continue
        if -(2**63)<=d<2**63 and d==d.to_integral_value():
            integers.add(int(d))
        f=float(d)
        if not math.isfinite(f) or (f==0 and d!=0):
            continue
        # Accept canonical decimals (e.g. 0.1) or exact binary64 expansions.
        # Reject precision-losing aliases (e.g. 0.10000000000000001 -> 0.1).
        if Decimal(str(f))==d or Decimal.from_float(f)==d:
            reals.add(f)
    return integers,reals


def is_missing(raw, texts, integers, reals):
    return (raw is None
            or type(raw) is str and raw.strip() in texts
            or type(raw) is int and raw in integers
            or type(raw) is float and raw in reals)


def exact_value(raw):
    if type(raw) is int:
        return Fraction(raw)
    if type(raw) is float:
        return Fraction(raw) if math.isfinite(raw) else None
    if type(raw) is str:
        d=text_decimal(raw)
        return Fraction(d) if d is not None else None
    raise ValueError('unsupported SQLite value type')



def sample_sd(values):
    """Sample SD of plotted floats; never force their variance into binary64."""
    var=statistics.variance(Fraction.from_float(x) for x in values)
    with localcontext() as ctx:
        ctx.prec=90
        return float((Decimal(var.numerator)/Decimal(var.denominator)).sqrt())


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


def key(x,storage,role):
    # Check the stored SQLite type before rendering IDs for the report.
    kind={int:'INTEGER',str:'TEXT'}.get(type(x))
    if kind is None or kind=='TEXT' and not x.strip():
        raise ValueError('identity '+role+' must be a nonempty SQLite INTEGER or TEXT')
    previous=storage.setdefault(role,kind)
    if previous!=kind:
        raise ValueError('mixed SQLite identity storage for '+role+': '+previous+' vs '+kind)
    return kind,x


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
    if not all(type(plan[t]) in (float,int,Decimal) and (type(plan[t]) is int or math.isfinite(plan[t])) for t in ['min','max'] if t in plan):
        raise ValueError('invalid limit')
    if plan.get('min',-math.inf)>plan.get('max',math.inf): raise ValueError('reversed limits')
    if not isinstance(plan.get('unit'),str) or not plan['unit'] or plan['unit'].strip()!=plan['unit']:
        raise ValueError('specify one exact verified unit without surrounding whitespace, or dimensionless')
    missing_text=frozenset(plan.get('missing',['']))
    missing_int,missing_real=numeric_missing(missing_text)
    # Decimal JSON endpoints stay exact for TEXT/INTEGER; REAL uses binary64.
    binary_limits={k:Fraction(float(plan[k]) if type(plan[k]) is Decimal else plan[k])
                   for k in ('min','max') if k in plan}
    decimal_limits={k:Fraction(str(plan[k])) for k in binary_limits}
    lookup=plan.get('lookup')
    dimension={}
    storage={}
    queries=[]
    if lookup is not None:
        if set(lookup)!={'key','table','fk'}: raise ValueError('invalid lookup options')
        sql,rows=project(db,schema,lookup['table'],[lookup['key'],plan['group']])
        queries.append(sql)
        for k,g in rows:
            k=key(k,storage,'dimension_pk')
            if k in dimension: raise ValueError('dimension key is not unique: '+str(k[1]))
            dimension[k]=key(g,storage,'group')
    fields=[plan['row'],plan['sample'],lookup['fk'] if lookup is not None else plan['group'],plan['value']]
    if 'unit_col' in plan: fields.append(plan['unit_col'])
    sql,records=project(db,schema,plan['table'],fields)
    queries.append(sql)
    seen=set()
    audit=[]
    cells=defaultdict(list)
    used=set()
    for r,s,g,raw,*unit in records:
        rid=key(r,storage,'row')
        sid=key(s,storage,'sample')
        r,s=str(rid[1]),str(sid[1])
        if rid in seen: raise ValueError('duplicate observation id: '+r)
        seen.add(rid)
        fk=None
        key_storage={'row':rid[0],'sample':sid[0]}
        if lookup is not None:
            foreign=key(g,storage,'lookup_key')
            if 'dimension_pk' in storage and foreign[0]!=storage['dimension_pk']:
                raise ValueError('SQLite identity storage mismatch between dimension_pk and lookup_key: '+
                                 storage['dimension_pk']+' vs '+foreign[0])
            if foreign not in dimension: raise ValueError('unmatched foreign key: '+str(foreign[1]))
            fk=str(foreign[1])
            key_storage['lookup_key']=foreign[0]
            group=dimension[foreign]
            used.add(foreign)
        else:
            group=key(g,storage,'group')
        g=str(group[1])
        key_storage['group']=group[0]
        observed_unit=unit[0] if unit else None
        unit_missing=bool(unit) and (observed_unit is None or (isinstance(observed_unit,str) and not observed_unit.strip()))
        if unit and not unit_missing and observed_unit!=plan['unit']:
            raise ValueError('conflicting unit at '+r+': '+repr(observed_unit)+' != '+repr(plan['unit']))
        status='keep'
        if unit_missing:
            status='missing_unit'
        elif is_missing(raw,missing_text,missing_int,missing_real):
            status='missing'
        else:
            try:
                x=exact_value(raw)
                limits=binary_limits if type(raw) is float else decimal_limits
                if x is None: status='nonfinite'
                elif ('min' in limits and x<limits['min']) or ('max' in limits and x>limits['max']): status='out_of_range'
            except (ValueError,TypeError,OverflowError,InvalidOperation): status='invalid'
        if status=='keep':
            # Only the collision guard uses the round-trip decimal for REAL.
            # Filtering, aggregation and the saved audit retain original precision.
            intent=Fraction(str(raw)) if type(raw) is float else x
            cells[g,s].append((r,x,intent))
        audit.append(dict(row=r,sample=s,group=g,lookup_key=fk,key_storage=key_storage,raw=repr(raw),unit_observed_repr=repr(observed_unit),unit_basis=('row' if unit else 'declared_plan'),status=status))
    if not cells: raise ValueError('no eligible observations')
    policy=plan.get('replicates','reject')
    if policy not in ('reject','mean'): raise ValueError('invalid replicate policy')
    units=[]
    distinct_display=defaultdict(list)
    group_values=defaultdict(list)
    for (g,s),values in sorted(cells.items()):
        if len(values)>1 and policy!='mean': raise ValueError('repeated measurement without explicit mean policy')
        exact=statistics.mean(v for _,v,_ in values)
        intent=statistics.mean(v for _,_,v in values)
        try:
            display=float(exact)
        except OverflowError as exc:
            raise ValueError('rescale: analytical units are outside plotting resolution') from exc
        if not math.isfinite(display) or (display==0 and exact!=0):
            raise ValueError('rescale: analytical units are outside plotting resolution')
        distinct_display[display].append((exact,intent))
        group_values[g].append((exact,intent,display))
        units.append(dict(group=g,sample=s,unit=plan['unit'],value=display,
                          rows=[r for r,_,_ in values]))
    def collapsed(bins):
        return any(len({x for x,_ in values})>1 and len({i for _,i in values})>1
                   for values in bins.values())
    if collapsed(distinct_display):
        raise ValueError('rescale: distinct sample values collapse at plotting precision')
    mean_display=defaultdict(list)
    for values in group_values.values():
        exact_mean=statistics.mean(x for x,_,_ in values)
        intended_mean=statistics.mean(x for _,x,_ in values)
        plotted=[x for _,_,x in values]
        visible_mean=statistics.mean(plotted)
        mean_display[visible_mean].append((exact_mean,intended_mean))
        if len(set(plotted))>1:
            try:
                deviation=sample_sd(plotted)
            except (OverflowError,AssertionError) as exc:
                raise ValueError('rescale: nonzero deviation falls outside plotting precision') from exc
            if not math.isfinite(deviation) or deviation==0:
                raise ValueError('rescale: nonzero deviation falls outside plotting precision')
            if plan.get('scale','linear')=='linear' and not visible_mean-deviation<visible_mean<visible_mean+deviation:
                raise ValueError('rescale: nonzero deviation collapses in linear display')
    if collapsed(mean_display):
        raise ValueError('rescale: distinct group means collapse at plotting precision')
    if set(plan['groups'])!={r['group'] for r in audit}: raise ValueError('unexpected or missing group in raw source')
    expected=plan.get('groups')
    if expected is not None and (set(expected)!={u['group'] for u in units} or len(set(expected))!=len(expected)):
        raise ValueError('group mismatch or empty group after filtering')
    return dict(schema=schema,queries=queries,records=len(audit),kept_units=len(units),
                status=dict(Counter(a['status'] for a in audit)),
                dimension_rows=len(dimension),matched_keys=len(used),key_storage=storage),audit,units


def unique_pairs(pairs):
    seen={}
    for key,val in pairs:
        if key in seen:
            raise ValueError('duplicate JSON key: '+key)
        seen[key]=val
    return seen


def reject_constant(value):
    raise ValueError('invalid JSON constant: '+value)


def bounded_json_float(token):
    value=float(token)
    if not math.isfinite(value) or (value==0 and Decimal(token)!=0):
        raise ValueError('rescale: JSON number is outside binary64 range')
    return Decimal(token) if value else Decimal(0)


def read_json(path, encoding='utf-8-sig', with_source=False):
    # Save the text we parsed; serializing float endpoints loses decimal digits.
    raw=path.read_text(encoding=encoding)
    obj=json.loads(raw,object_pairs_hook=unique_pairs,parse_constant=reject_constant,
                   parse_float=bounded_json_float)
    return (obj,raw) if with_source else obj


def read_plan(path,with_source=False):
    plan,raw=read_json(path,with_source=True)
    if not isinstance(plan,dict):
        raise ValueError('plan must be a JSON object')
    return (plan,raw) if with_source else plan


def main(solve,options=()):
    if len(sys.argv)==2:
        with closing(get_db(Path(sys.argv[1]))) as db:
            print(json.dumps(inventory(db),ensure_ascii=False,indent=2))
        return
    if len(sys.argv)!=4: raise SystemExit('usage: python run.py data.sqlite [plan.json NEW_DIR]')
    path,planfile,out=map(Path,sys.argv[1:])
    plan,raw_plan=read_plan(planfile,with_source=True)
    if out.exists(): raise FileExistsError('choose a fresh run directory')
    wal=Path(str(path)+'-wal')
    if wal.exists() and wal.stat().st_size: raise ValueError('use a consistent SQLite snapshot, active WAL')
    digest=sha(path)
    with closing(get_db(path)) as db:
        meta,audit,units=read_data(db,plan,options)
        # Independent SQLite typeof() projection checks identities from the same
        # read snapshot including excluded observations and unused dimension rows.
        from inverse_audit import verify_source_identities
        verify_source_identities(db,plan,audit,meta)
    if digest!=sha(path) or (wal.exists() and wal.stat().st_size): raise ValueError('source changed during read')
    out.mkdir(parents=True)
    (out/'plan.json').write_text(raw_plan,encoding='utf-8')
    dump(out/'audit.json',audit)
    dump(out/'units.json',units)
    dump(out/'source.json',dict(meta,db_sha256=digest))
    with closing(sqlite3.connect(out/'analysis.sqlite')) as output:
        output.execute('CREATE TABLE sample_values (arm TEXT, sample_id TEXT, value REAL, PRIMARY KEY(arm,sample_id))')
        output.execute('CREATE TABLE lineage (row_id TEXT PRIMARY KEY, arm TEXT, sample_id TEXT, original_repr TEXT, outcome TEXT, unit_observed_repr TEXT, unit_basis TEXT)')
        output.executemany('INSERT INTO sample_values VALUES (?,?,?)',[(u['group'],u['sample'],u['value']) for u in units])
        output.executemany('INSERT INTO lineage VALUES (?,?,?,?,?,?,?)',[(r['row'],r['group'],r['sample'],r['raw'],r['status'],r['unit_observed_repr'],r['unit_basis']) for r in audit])
        output.commit()
    solve(out,plan,meta,units)
    files={p.name:sha(p) for p in sorted(out.iterdir()) if p.is_file()}
    code={p.name:sha(p) for p in Path(__file__).parent.glob('*.py')}
    dump(out/'manifest.json',dict(files=files,code=code))
    print('wrote',len(files),'files and manifest')


if __name__=='__main__':
    with closing(get_db(Path(sys.argv[1]))) as con:
        print(json.dumps(inventory(con),ensure_ascii=False,indent=2))
