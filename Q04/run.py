from figure import chart
from source import main,dump,sha,exact_unit,finite_display
from fractions import Fraction
from collections import defaultdict
from pathlib import Path
import sys, sqlite3, math, json, re
from contextlib import closing

# Fixed contract of this helper's working directory, not the case-specific final output.
WORKFLOW=(
    ('读取与关联', ('source.json','plan.json')),
    ('清洗', ('audit.json',)),
    ('样本归并', ('units.json','analysis.sqlite')),
    ('制图', ('summary.json','marks.json','figure.svg','caption.txt')),
    ('复核与报告', ('verify.sql','claims.json','report.md')),
)
EXPECTED_FILES=frozenset(f for _,artifacts in WORKFLOW for f in artifacts)|{'stages.json'}
EXPECTED_CODE=frozenset(('run.py','source.py','figure.py'))


def solve(out,p,meta,units):
    groups,caption=chart(out,p,units)
    with closing(sqlite3.connect(out/'analysis.sqlite')) as db:
        counts=dict(db.execute('SELECT outcome, COUNT(*) FROM lineage GROUP BY outcome'))
        if counts!=meta['status'] or sum(counts.values())!=meta['records']:
            raise ValueError('row accounting failed')
        count_sql='SELECT arm,COUNT(*) FROM sample_values GROUP BY arm'
        exact_sql='SELECT arm,sample_id,value_num,value_den FROM sample_values ORDER BY arm,sample_id'
        with open(out/'verify.sql','w',encoding='utf8') as script:
            script.write('-- Counts and exact fraction operands; do not aggregate the approximate REAL column.\n')
            script.write(count_sql+';\n'+exact_sql+';\n')
        sample_counts=dict(db.execute(count_sql))
        calculated=defaultdict(list)
        observed={}
        for g,s,n,d in db.execute(exact_sql):
            value=Fraction(int(n),int(d))
            calculated[g].append(value)
            observed[g,s]=value
    expected={(u['group'],u['sample']):exact_unit(u) for u in units}
    if expected!=observed:
        raise ArithmeticError('SQL sample identity or exact value mismatch')
    if set(calculated)!={g['group'] for g in groups}: raise ValueError('lost group')
    claims=[]
    lines=['# 样本汇总与复核','共读取 '+str(meta['records'])+' 行。逐行去向见 audit.json。有效行 '+str(counts['keep'])+'，按样本和组归并为 '+str(len(units))+' 个图点。','![样本分布](figure.svg)',caption]
    for i,g in enumerate(groups):
        values=calculated[g['group']]
        n=sample_counts[g['group']]
        v=sum(values,Fraction(0))/n
        if n!=len(values) or n!=g['n'] or v!=Fraction(g['mean_exact']):
            raise ArithmeticError('table/chart mismatch')
        center=g['mean_exact'] if v.denominator==1 else f"{g['mean']:.6g}（精确分数 {g['mean_exact']}）"
        claim=f"{g['group']} 组有 {n} 个样本，均值为 {center} {p['unit']}。"
        claims.append(dict(text=claim,table='summary.json#/'+str(i),svg='figure.svg#mean-'+str(i),sql='verify.sql'))
        lines.append(claim)
    if len(groups)==2:
        delta=Fraction(groups[1]['mean_exact'])-Fraction(groups[0]['mean_exact'])
        display=finite_display(delta)
        delta_text=str(delta) if delta.denominator==1 else f"{display:.6g}（精确分数 {delta}）"
        claim=f"{groups[1]['group']} 减 {groups[0]['group']} 的样本均值差为 {delta_text} {p['unit']}。"
        claims.append(dict(text=claim,calculation='summary.json[1].mean_exact - summary.json[0].mean_exact',
                           value=display,value_exact=str(delta)))
        lines.append(claim)
    lines.append('上述为观测样本的描述，不推断因果或统计显著性。漏测可能影响比较。检查量纲、抽样依赖和排除规则后再扩大解释范围。')
    dump(out/'claims.json',claims)
    (out/'report.md').write_text('\n\n'.join(lines)+'\n',encoding='utf8')
    log=[]
    for stage,files in WORKFLOW:
        log.append(dict(stage=stage,previous=log[-1]['stage'] if log else None,files={f:sha(out/f) for f in files}))
    dump(out/'stages.json',log)


def unique_pairs(pairs):
    result={}
    for k,v in pairs:
        if k in result: raise ValueError("duplicate JSON key: "+k)
        result[k]=v
    return result


def read_unique(path):
    return json.loads(path.read_text(encoding='utf8'),object_pairs_hook=unique_pairs)


def verify(out):
    if out.is_symlink() or not out.is_dir(): raise ValueError("invalid working directory")
    paths=list(out.iterdir())
    expected=EXPECTED_FILES|{"manifest.json"}
    if {p.name for p in paths} != expected:
        raise ValueError("required workflow output set mismatch")
    if any(p.is_symlink() or not p.is_file() or p.stat().st_size==0 for p in paths):
        raise ValueError("workflow outputs must be regular nonempty files")

    m=read_unique(out/'manifest.json')
    if not isinstance(m,dict) or set(m)!={"files","code"}:
        raise ValueError("invalid manifest fields")
    for kind,required,base in (
        ("files",EXPECTED_FILES,out),("code",EXPECTED_CODE,Path(__file__).parent),
    ):
        mapping=m[kind]
        if not isinstance(mapping,dict) or set(mapping)!=required:
            raise ValueError("required "+kind+" manifest names mismatch")
        for name,recorded in mapping.items():
            if not isinstance(recorded,str) or not re.fullmatch(r"[a-f0-9]{64}",recorded):
                raise ValueError("invalid SHA256: "+name)
            path=base/name
            if path.is_symlink() or not path.is_file() or path.stat().st_size==0 or sha(path)!=recorded:
                raise ValueError("stale or edited artifact: "+name)

    stages=read_unique(out/'stages.json')
    if not isinstance(stages,list) or len(stages)!=len(WORKFLOW):
        raise ValueError("required stage count mismatch")
    prev=None
    for (name,artifacts),record in zip(WORKFLOW,stages):
        if (not isinstance(record,dict) or set(record)!={"stage","previous","files"}
                or record["stage"]!=name or record["previous"]!=prev):
            raise ValueError("invalid stage sequence or preceding link: "+name)
        actual=record["files"]
        if not isinstance(actual,dict) or set(actual)!=set(artifacts):
            raise ValueError("required stage artifact set mismatch: "+name)
        if any(m["files"][f]!=digest for f,digest in actual.items()):
            raise ValueError("stage hash does not match manifest: "+name)
        prev=name
    print("Required workflow, output and code hashes verified. This is a local consistency check, not proof of provenance.")


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--verify': verify(Path(sys.argv[2]))
    else: main(solve,('scale','label'),manifest_contract=(EXPECTED_FILES,EXPECTED_CODE))
