from figure import chart
from source import main,dump,sha,exact_unit,finite_display,read_json,read_plan
from fractions import Fraction
from collections import defaultdict
from pathlib import Path
import sys, sqlite3, math, re, tempfile, subprocess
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
    empty_reasons=meta.get('empty_group_reasons',{})
    groups,caption=chart(out,p,units,empty_reasons)
    with closing(sqlite3.connect(out/'analysis.sqlite')) as db:
        counts=dict(db.execute('SELECT outcome, COUNT(*) FROM lineage GROUP BY outcome'))
        if counts!=meta['status'] or sum(counts.values())!=meta['records']:
            raise ValueError('row accounting failed')
        by_group=defaultdict(dict)
        for arm,outcome,nobs in db.execute('SELECT arm,outcome,COUNT(*) FROM lineage GROUP BY arm,outcome'):
            by_group[arm][outcome]=nobs
        count_sql='SELECT arm,COUNT(*) FROM sample_values GROUP BY arm'
        exact_sql='SELECT arm,sample_id,value_num,value_den FROM sample_values ORDER BY arm,sample_id'
        with open(out/'verify.sql','w',encoding='utf8') as script:
            script.write('-- Counts and exact fraction operands; do not aggregate the approximate REAL column.\n')
            script.write(count_sql+';\n'+exact_sql+';\n')
            if empty_reasons:
                script.write('-- Compare planned groups in plan.json with the raw lineage counts below.\n'
                             'SELECT arm,outcome,COUNT(*) FROM lineage GROUP BY arm,outcome ORDER BY arm,outcome;\n')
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
    if set(calculated)!={g['group'] for g in groups if g['n']}: raise ValueError('lost group')
    claims=[]
    lines=['# 样本汇总与复核','共读取 '+str(meta['records'])+' 行。逐行去向见 audit.json。有效行 '+str(counts['keep'])+'，按样本和组归并为 '+str(len(units))+' 个图点。','![样本分布](figure.svg)',caption]
    for i,g in enumerate(groups):
        values=calculated[g['group']]
        n=sample_counts.get(g['group'],0)
        tally=by_group[g['group']]
        excluded={k:tally.get(k,0) for k in ('missing','invalid','nonfinite','out_of_range')}
        total=sum(tally.values())
        kept=tally.get('keep',0)
        if total!=kept+sum(excluded.values()) or kept<n:
            raise ArithmeticError('group row accounting failed')
        if n!=len(values) or n!=g['n']:
            raise ArithmeticError('table/chart sample count mismatch')
        if n:
            v=sum(values,Fraction(0))/n
            if v!=Fraction(g['mean_exact']):
                raise ArithmeticError('table/chart mismatch')
            center=g['mean_exact'] if v.denominator==1 else f"{g['mean']:.6g}（精确分数 {g['mean_exact']}）"
            claim=f"{g['group']} 组有 {n} 个样本，均值为 {center} {p['unit']}。"
            svg_id='mean-'+str(i)
        else:
            status='all_rows_excluded' if total else 'no_source_rows'
            if kept or g['status']!=status or any(g[k] is not None for k in ('mean','mean_exact','sd','segment')):
                raise ArithmeticError('table/chart empty group mismatch')
            reason='原始记录均被排除' if total else '无源记录'
            claim=f"{g['group']} 组有 0 个有效样本（{reason}）；不计算统计量。"
            svg_id='group-empty-'+str(i)
        claims.append(dict(text=claim,table='summary.json#/'+str(i),svg='figure.svg#'+svg_id,sql='verify.sql'))
        claims[-1]['flow']=dict(raw=total,kept=kept,excluded=excluded,merged=kept-n,samples=n)
        lines.append(claim+f" 原始 {total} 行，缺失 {excluded['missing']}、无效 {excluded['invalid']}、"
                     f"非有限 {excluded['nonfinite']}、越界 {excluded['out_of_range']}；"
                     f"保留 {kept} 行，组内按样本归并减少 {kept-n} 行。")
    if len(groups)==2 and not empty_reasons:
        delta=Fraction(groups[1]['mean_exact'])-Fraction(groups[0]['mean_exact'])
        display=finite_display(delta)
        delta_text=str(delta) if delta.denominator==1 else f"{display:.6g}（精确分数 {delta}）"
        claim=f"{groups[1]['group']} 减 {groups[0]['group']} 的样本均值差为 {delta_text} {p['unit']}。"
        claims.append(dict(text=claim,calculation='summary.json[1].mean_exact - summary.json[0].mean_exact',
                           value=display,value_exact=str(delta)))
        lines.append(claim)
    elif len(groups)==2:
        lines.append('至少一组没有有效样本，不计算组间均值差。')
    lines.append('上述为观测样本的描述，不推断因果或统计显著性。漏测可能影响比较。检查量纲、抽样依赖和排除规则后再扩大解释范围。')
    dump(out/'claims.json',claims)
    (out/'report.md').write_text('\n\n'.join(lines)+'\n',encoding='utf8')
    log=[]
    for stage,files in WORKFLOW:
        log.append(dict(stage=stage,previous=log[-1]['stage'] if log else None,files={f:sha(out/f) for f in files}))
    dump(out/'stages.json',log)


def verify(out):
    if out.is_symlink() or not out.is_dir(): raise ValueError("invalid working directory")
    paths=list(out.iterdir())
    expected=EXPECTED_FILES|{"manifest.json"}
    if {p.name for p in paths} != expected:
        raise ValueError("required workflow output set mismatch")
    if any(p.is_symlink() or not p.is_file() or p.stat().st_size==0 for p in paths):
        raise ValueError("workflow outputs must be regular nonempty files")

    read_plan(out/'plan.json')
    m=read_json(out/'manifest.json',encoding='utf8')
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

    stages=read_json(out/'stages.json',encoding='utf8')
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


def reconcile(db,plan,out):
    # Trust the caller's input pair, not the files bundled inside a run.
    def check_inputs():
        verify(out)
        if sha(db)!=read_json(out/'source.json')['db_sha256']:
            raise ValueError('source snapshot changed; start a new run')
        if sha(plan)!=sha(out/'plan.json'):
            raise ValueError('source plan changed; start a new run')
    check_inputs()
    with tempfile.TemporaryDirectory(prefix='q04-') as temp:
        fresh=Path(temp)/'replay'
        subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),str(db.resolve()),
                        str(plan.resolve()),str(fresh)],stdout=subprocess.DEVNULL,check=True)
        verify(fresh)
        check_inputs()
        changed=[name for name in sorted(EXPECTED_FILES|{'manifest.json'})
                 if sha(out/name)!=sha(fresh/name)]
        if changed:
            raise ValueError('replay mismatch: '+', '.join(changed))
    print("LOCAL_REPLAY_MATCH: source, plan and all workflow files match a fresh local replay.")


if __name__=='__main__':
    if sys.argv[1:2]==['--reconcile']:
        if len(sys.argv)!=5: raise SystemExit('usage: python run.py --reconcile DB PLAN OUT')
        reconcile(*map(Path,sys.argv[2:]))
    elif sys.argv[1:2]==['--verify']:
        if len(sys.argv)!=3: raise SystemExit('usage: python run.py --verify OUT')
        verify(Path(sys.argv[2]))
        print("LOCAL_CONSISTENCY_ONLY: required workflow, output and code hashes match. Use --reconcile DB PLAN OUT before delivery; not proof of provenance.")
    else: main(solve,('scale','label'),manifest_contract=(EXPECTED_FILES,EXPECTED_CODE))
