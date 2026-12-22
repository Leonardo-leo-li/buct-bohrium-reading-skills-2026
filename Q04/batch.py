"""Delimited table or SQLite to linked per-measure reports, with denominator checks."""
from contextlib import closing
from collections import Counter
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import csv, json, sqlite3, sys, tempfile, html
from source import read_plan, read_json, snapshot, get_db, inventory, project, dump, q, key, exact_unit, sha
from run import execute, code_hashes


def encode(x):
    if isinstance(x,Decimal): return str(x)
    if isinstance(x,dict):
        return '{'+','.join(json.dumps(k)+':'+encode(v) for k,v in x.items())+'}'
    return json.dumps(x,ensure_ascii=False,allow_nan=False)


def text(x):
    if not isinstance(x,str) or not x.strip() or any(ord(c)<32 for c in x):
        raise ValueError('expected nonempty printable field, key or unit')
    return x


def load(path,table):
    if path.suffix.lower() in ('.csv','.tsv'):
        if table is not None: raise ValueError('table only applies to SQLite')
        with path.open(encoding='utf-8-sig',newline='') as f:
            reader=csv.reader(f,delimiter=',' if path.suffix.lower()=='.csv' else '\t',strict=True)
            cols=next(reader,[])
            if not cols or len(set(cols))!=len(cols): raise ValueError('empty or duplicate column names')
            rows=[]
            for r in reader:
                if len(r)!=len(cols): raise ValueError('ragged table ending line '+str(reader.line_num))
                rows.append(r)
        return cols,rows,{'format':path.suffix.lower(),'encoding':'utf-8-sig'}
    with closing(get_db(path)) as db:
        schema=inventory(db)
        if table is None and len(schema)==1: table=next(iter(schema))
        if table not in schema: raise ValueError('specify table from '+repr(list(schema)))
        cols=schema[table]
        sql,rows=project(db,schema,table,cols)
        return cols,rows,{'table':table,'query':sql}


def normalize(path,p,target):
    cols,rows,meta=load(path,p.get('table'))
    for c in cols: text(c)
    if not rows: raise ValueError('empty table')
    if 'row' not in p:
        if 'format' not in meta:
            raise ValueError('SQLite requires an explicit unique row column')
        rid='_row'
        while rid.lower() in {k.lower() for k in cols}: rid+='_'
        cols.append(rid)
        rows=[list(r)+[str(i)] for i,r in enumerate(rows,1)]
        p['row']=rid
        meta['record_number']=rid
    names=[p['row'],p.get('sample',p['row'])]
    if 'group' in p: names.append(p['group'])
    if any(k not in cols for k in names+list(p['measures'])):
        raise ValueError('unknown column; available '+repr(cols))
    if set(names)&set(p['measures']) or p.get('group') in names[:2]:
        raise ValueError('review overlapping field roles')
    for c in set(names):
        for r in rows: text(key(r[cols.index(c)]))
    if 'group' not in p:
        c='_all'
        while c.lower() in {k.lower() for k in cols}: c+='_'
        cols.append(c)
        rows=[list(r)+['ALL'] for r in rows]
        p['group']=c
        meta['synthetic_group']=c
    groups=list(dict.fromkeys(key(r[cols.index(p['group'])]) for r in rows))
    if 'groups' not in p: p['groups']=sorted(groups)
    for g in p['groups']: text(g)
    # CSV columns are case-sensitive. SQLite identifiers are not. Keep the
    # original names in rules, reports and labels, remap only internal storage.
    aliases={c:c for c in cols}
    if len(set(c.lower() for c in cols))<len(cols):
        aliases={c:f'field_{i}' for i,c in enumerate(cols)}
        meta['storage_columns']=aliases
    # SQLite columns without affinity preserve the original storage types.
    with closing(sqlite3.connect(target)) as db:
        db.execute('CREATE TABLE data('+','.join(map(q,aliases.values()))+')')
        db.executemany('INSERT INTO data VALUES('+','.join('?' for _ in cols)+')',rows)
        db.commit()
    return dict(meta,rows=len(rows),columns=cols)


def md(s):
    return html.escape(s).replace('\\','\\\\').replace('|','\\|').replace('[','\\[').replace(chr(96),'\\'+chr(96)).replace('*','\\*')


def fmt(x):
    return '—' if x is None else format(float(x),'.7g')


def combine(out,p,meta,parts):
    lines=['# 多指标观测报告','',
           '原始记录 %d 行，各指标按组内可用样本单独计算。共同样本指同组所有所选指标都有效的样本。'%meta['rows'],
           '可用均值是主描述值，变化量为共同样本均值减可用均值。分母变化反映入组构成差异，不能解释为因果效应。空缺用 — 表示。',
           '', '|指标（单位）|组|有效样本|均值|样本 SD|中位数|IQR 复核数|共同样本|共同均值|变化量|',
           '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    detail=[]
    summary=[]
    members={}
    # Keep per-measure row provenance after exclusions and technical means.
    alignment=[]
    provenance={name:{(u['group'],u['sample']):set(u['rows']) for u in part[2]}
                for name,part in parts.items()}
    raw_samples={g:set() for g in p['groups']}
    for r in next(iter(parts.values()))[4]:
        raw_samples[r['group']].add(r['sample'])
    evidence_lines=['','## 样本键与来源行','',
        '共同样本按组内样本键对齐。另核对各指标均有效的原始记录行，行键不能证明同次采集。技术重复仍按每个指标全部有效行归并，不自动限制为共同行。','',
        '|组|共同样本|存在共同行的样本|仅分行有效的共同样本|','|---|---:|---:|---:|']
    for g in p['groups']:
        maps={name:{r['sample']:exact_unit(r) for r in units if r['group']==g} for name,(_,_,units,_,_) in parts.items()}
        common=set.intersection(*(set(m) for m in maps.values()))
        members[g]=sorted(common)
        same=0
        for sample in sorted(raw_samples[g]):
            rowsets={m:v.get((g,sample),set()) for m,v in provenance.items()}
            overlap=set.intersection(*rowsets.values())
            if bool(sample in common)!=all(rowsets.values()):
                raise ValueError('sample membership mismatch')
            same+=int(bool(overlap))
            alignment.append(dict(group=g,sample=sample,common_sample=sample in common,
                has_common_row=bool(overlap),common_rows=sorted(overlap),
                identical_source_rows=bool(overlap) and all(ids==overlap for ids in rowsets.values()),
                measure_rows={m:sorted(ids) for m,ids in rowsets.items()}))
        evidence_lines.append('|%s|%d|%d|%d|'%(md(g),len(common),same,len(common)-same))
        for name,(folder,unit,units,stats,audit) in parts.items():
            d=next(s for s in stats if s['group']==g)
            values=maps[name]
            mu=sum(values.values(),Fraction(0))/len(values) if values else None
            if len(values)!=d['n'] or (mu is not None and str(mu)!=d['mean_exact']):
                raise ValueError('per-measure reconciliation failed')
            shared=sum((values[s] for s in common),Fraction(0))/len(common) if common else None
            shift=shared-mu if common else None
            counts=Counter(a['status'] for a in audit if a['group']==g)
            rec=dict(measure=name,unit=unit,path=folder,**d,flow=dict(counts),common_n=len(common),same_row_sample_n=same,split_only_n=len(common)-same,
                     common_mean_exact=str(shared) if common else None,shift_exact=str(shift) if common else None,
                     omitted_ids=sorted(set(values)-common))
            summary.append(rec)
            cells=[md(name)+' ('+md(unit)+')',md(g),len(values),fmt(mu),fmt(d['sd']),fmt(d['median']),
                   len(d['flagged_ids']),len(common),fmt(shared),fmt(shift)]
            lines.append('|'+'|'.join(map(str,cells))+'|')
    contrasts=[]
    if len(p['groups'])==2:
        a,b=p['groups']
        lines+=['','## 分母敏感性','', '按组序计算 '+md(b)+' 减 '+md(a)+' 的均值差，未做显著性检验。']
        for name,(_,unit,*_) in parts.items():
            pairs=[r for r in summary if r['measure']==name]
            def contrast(k):
                if any(r[k] is None for r in pairs): return None
                return Fraction(pairs[1][k])-Fraction(pairs[0][k])
            main=contrast('mean_exact')
            alt=contrast('common_mean_exact')
            state='无法同时比较' if alt is None else ('方向翻转，核查缺失机制' if main*alt<0 else
                  ('仅一种口径均值相同' if (main==0)!=(alt==0) else '未见方向翻转'))
            lines.append('- %s（%s）可用差 %s，共同差 %s。%s。'%(md(name),md(unit),fmt(main),fmt(alt),state))
            contrasts.append(dict(measure=name,unit=unit,left=a,right=b,available=str(main) if main is not None else None,
                                  common=str(alt) if alt is not None else None,interpretation=state))
    dump(out/'contrasts.json',contrasts)
    dump(out/'alignment.json',alignment)
    detail+=evidence_lines+['','逐样本和各指标有效行号见 [alignment.json](alignment.json)。']
    detail+=['','## 清洗与复核','',
             '不填补。按缺失码、数值合法性和规定范围逐项检查。IQR 围栏外仅作复核，不删除。SD 以 n−1 为分母。共同集合按样本键交集计算，各指标有效技术重复可不同。']
    for name,(folder,unit,units,stats,audit) in parts.items():
        detail+=['','### '+md(name),'','[逐组结果与依据]('+folder+'/report.md) · [逐行去向]('+folder+'/audit.json)',
                 '', '![样本点与均值]('+folder+'/figure.svg)','',(out/folder/'caption.txt').read_text(encoding='utf8').strip(),'']
        for r in summary:
            if r['measure']!=name: continue
            c=Counter(r['flow'])
            detail.append('- %s 组原始 %d，缺失 %d，格式无效 %d，非有限 %d，范围外 %d，保留 %d，重复归并减少 %d。'%(
                md(r['group']),sum(c.values()),c['missing'],c['invalid'],c['nonfinite'],c['out_of_range'],c['keep'],c['keep']-r['n']))
    dump(out/'summary.json',summary)
    dump(out/'common.json',members)
    detail+=['','## 复算','',
            '源 SHA-256 见 source.json，原规则在 rules.json。summary.json 保存精确均值和各组因其他指标缺失而未进入共同集合的样本键。共同集合见 common.json，双组差见 contrasts.json。',
            '按各指标目录下的 units.json 查样本和来源行，在 audit.json 反查原值和状态。用相同源、规则与代码运行 batch.py --check 做全量重放。']
    (out/'report.md').write_text('\n'.join(lines+detail)+'\n',encoding='utf8')


def build(src,plan,out):
    digest=snapshot(src)
    original=plan.read_bytes()
    p=read_plan(plan,original)
    if set(p)-{'table','row','sample','group','groups','measures','replicates','empty_groups'}:
        raise ValueError('require measures; check unknown options')
    measures=p.get('measures')
    if not isinstance(measures,dict) or not measures: raise ValueError('specify measures')
    out.mkdir()
    (out/'rules.json').write_bytes(original)
    parts={}
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        db=Path(tmp)/'source.sqlite'
        meta=normalize(src,p,db)
        dump(out/'source.json',dict(meta,sha256=digest,code=dict(code_hashes(),batch=sha(Path(__file__)))))
        for i,(name,spec) in enumerate(measures.items(),1):
            spec={'unit':spec} if isinstance(spec,str) else spec
            if not isinstance(spec,dict) or set(spec)-{'unit','missing','min','max','unit_col','label','scale'}:
                raise ValueError('unsupported options for '+name)
            unit=text(spec.get('unit'))
            if 'label' in spec: text(spec['label'])
            sub=dict(p,table='data',sample=p.get('sample',p['row']),value=name,**spec)
            del sub['measures']
            if 'storage_columns' in meta:
                for role in ('row','sample','group','unit_col','value'):
                    if role in sub:
                        if sub[role] not in meta['storage_columns']:
                            raise ValueError('unknown source column for '+role)
                        sub[role]=meta['storage_columns'][sub[role]]
                sub.setdefault('label',name)
            subplan=Path(tmp)/'plan.json'
            subplan.write_text(encode(sub),encoding='utf8')
            folder='m%02d'%i
            dest=out/folder
            try:
                execute(db,subplan,dest)
            except Exception as e:
                raise ValueError(name+': '+str(e)) from e
            parts[name]=(folder,unit,*[read_json(dest/f) for f in ('units.json','distribution.json','audit.json')])
    combine(out,p,meta,parts)
    if snapshot(src)!=digest or plan.read_bytes()!=original: raise ValueError('inputs changed')


def hashes(path):
    if not path.is_dir() or path.is_symlink() or any(p.is_symlink() for p in path.rglob('*')):
        raise ValueError('require real directory and files')
    return {p.relative_to(path).as_posix():sha(p) for p in path.rglob('*') if p.is_file()}


def main(args):
    if len(args)==1:
        src=Path(args[0])
        if src.suffix.lower() in ('.csv','.tsv'):
            cols,rows,info=load(src,None)
            print(json.dumps(dict(info,columns=cols,rows=len(rows)),ensure_ascii=False))
        else:
            with closing(get_db(src)) as db: print(json.dumps(inventory(db),ensure_ascii=False))
        return
    check=args[:1]==['--check']
    if len(args)!=3+int(check): raise ValueError('batch.py SOURCE | [--check] SOURCE RULES OUT')
    src,plan,out=map(Path,args[int(check):])
    if not check and (out.exists() or out.is_symlink()): raise ValueError('choose fresh output')
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        work=Path(tmp)/'result'
        build(src,plan,work)
        if check:
            a,b=hashes(work),hashes(out)
            diff=sorted(k for k in a.keys()|b.keys() if a.get(k)!=b.get(k))
            if diff: raise ValueError('replay mismatch '+repr(diff))
            print('REPLAY_MATCH',len(a))
        else:
            if out.exists() or out.is_symlink(): raise ValueError('choose fresh output')
            work.rename(out)
            print(out/'report.md')


if __name__=='__main__':
    try: main(sys.argv[1:])
    except Exception as exc: raise SystemExit(type(exc).__name__+': '+str(exc))
