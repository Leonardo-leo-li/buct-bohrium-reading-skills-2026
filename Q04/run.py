from figure import chart
from source import (dump,sha,exact_unit,finite_display,read_json,read_plan,
                    snapshot,ingest,get_db,inventory)
from distribution import analyse
from recover import Run,signatures
import json
from fractions import Fraction
from collections import defaultdict
from pathlib import Path
import sys, sqlite3, math, re, tempfile, subprocess
from contextlib import closing

# Fixed contract of this helper's working directory, not the case-specific final output.
WORKFLOW=(
    ('读取与关联', ('source.json','plan.json')),
    ('清洗', ('audit.json',)),
    ('样本归并与分析', ('units.json','analysis.sqlite','distribution.json')),
    ('制图', ('summary.json','marks.json','figure.svg','caption.txt')),
    ('复核与报告', ('verify.sql','claims.json','report.md')),
)
EXPECTED_FILES=frozenset(f for _,artifacts in WORKFLOW for f in artifacts)|{'stages.json'}
EXPECTED_CODE=frozenset(('run.py','source.py','figure.py','distribution.py','recover.py'))


def report(out,p,meta,units,profiles,groups,caption,files):
    empty_reasons=meta.get('empty_group_reasons',{})
    with closing(get_db(out/'analysis.sqlite')) as db:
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
    means=[Fraction(g['mean_exact']) for g in groups if g['n']]
    precision=7
    while precision<17 and len({format(float(v),f'.{precision}g') for v in means})!=len(set(means)):
        precision+=1
    exact_names=len({format(float(v),f'.{precision}g') for v in means})!=len(set(means))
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
            center=g['mean_exact'] if v.denominator==1 or exact_names else f"{g['mean']:.{precision}g}"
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
        profile=profiles[i]
        if any(profile[k]!=g[k] for k in ('n','group','mean_exact','sd')):
            raise ArithmeticError('statistics do not match the figure')
        claims[-1]['distribution']='distribution.json#/'+str(i)
        if n:
            flags=len(profile['flagged_ids'])
            def fmt(v):
                return '未估计' if v is None else format(v,'.6g')
            lines.append(f"### {g['group']}（{p['unit']}）")
            lines.append(f"中位数 {fmt(profile['median'])}，中间 50% 范围 {fmt(profile['q1'])} 至 {fmt(profile['q3'])}，"
                         f"样本标准差 {fmt(profile['sd'])}。围栏外 {flags} 个样本，保留待核。")
        lines.append(claim+f"原始 {total} 行，缺失 {excluded['missing']}、无效 {excluded['invalid']}、"
                     f"非有限 {excluded['nonfinite']}、越界 {excluded['out_of_range']}；"
                     f"保留 {kept} 行，组内按样本归并减少 {kept-n} 行。")
    if len(groups)==2 and not empty_reasons:
        delta=Fraction(groups[1]['mean_exact'])-Fraction(groups[0]['mean_exact'])
        display=finite_display(delta)
        delta_text=str(delta) if delta.denominator==1 else f"{display:.7g}"
        claim=f"{groups[1]['group']} 减 {groups[0]['group']} 的样本均值差为 {delta_text} {p['unit']}。"
        claims.append(dict(text=claim,calculation='summary.json[1].mean_exact - summary.json[0].mean_exact',
                           value=display,value_exact=str(delta)))
        lines.append(claim)
    elif len(groups)==2:
        lines.append('至少一组没有有效样本，不计算组间均值差。')
    lines.append('四分位数按 (n−1)p 位置线性插值，低于 Q1−1.5 IQR 或高于 Q3+1.5 IQR 的样本只作复核标记。'
                 '精确均值、分母、样本标识和图元位置可经 claims.json 追至 distribution.json、units.json 和 audit.json。')
    lines.append('上述为观测样本的描述，不推断因果或统计显著性。漏测可能影响比较。检查量纲、抽样依赖和排除规则后再扩大解释范围。')
    dump(out/'claims.json',claims)
    (out/'report.md').write_text('\n\n'.join(lines)+'\n',encoding='utf8')
    log=[]
    for stage,names in WORKFLOW:
        for f in names:
            if f not in files:
                files[f]=sha(out/f)
        log.append(dict(stage=stage,previous=log[-1]['stage'] if log else None,files={f:files[f] for f in names}))
    dump(out/'stages.json',log)
    files['stages.json']=sha(out/'stages.json')
    return {f:files[f] for f in sorted(files)}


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
        if snapshot(db)!=read_json(out/'source.json')['db_sha256']:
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


def code_hashes():
    folder=Path(__file__).resolve().parent
    return {n:sha(folder/n) for n in sorted(EXPECTED_CODE)}


def execute(path,planfile,final,work=None):
    if final.is_symlink() or final.exists():
        raise FileExistsError('choose a fresh final directory')
    if work is not None and (final.resolve()==work.resolve() or
            work.resolve() in final.resolve().parents or final.resolve() in work.resolve().parents):
        raise ValueError('keep the checkpoint directory separate from the output')
    job=Run(work)
    try:
        digest=snapshot(path)
        raw=planfile.read_bytes()
        p=read_plan(planfile,raw)
        code=code_hashes()
        src_key,stats_key,plot_key=signatures(p,digest,code)
        final.parent.mkdir(parents=True,exist_ok=True)
        job.end(snapshot=digest,plan=sha(planfile),environment=src_key['environment'])
        with tempfile.TemporaryDirectory(prefix='.report-',dir=str(final.parent)) as root:
            out=Path(root)/'payload'
            out.mkdir()
            (out/'plan.json').write_bytes(raw)
            meta,audit,units=job.stage(
                'ingest_clean',('source.json','audit.json','units.json'),out,src_key,
                lambda:ingest(out,path,p,digest),
                lambda:(read_json(out/'source.json'),None,read_json(out/'units.json')))
            job.data['flow']=dict(rows=meta['records'],outcomes=meta['status'],samples=len(units),
                                  merged=meta['status']['keep']-len(units),
                                  unused_lookup=meta['dimension_rows']-meta['matched_keys'])
            profiles=job.stage(
                'analyse',('analysis.sqlite','distribution.json'),out,stats_key,
                lambda:analyse(out,p,meta,audit if audit is not None else read_json(out/'audit.json'),units),
                lambda:read_json(out/'distribution.json'))
            groups,caption=job.stage(
                'plot',WORKFLOW[3][1],out,plot_key,
                lambda:chart(out,p,units,meta.get('empty_group_reasons',{}),profiles),
                lambda:(read_json(out/'summary.json'),(out/'caption.txt').read_text(encoding='utf8').rstrip('\r\n')))
            job.start('report')
            files=report(out,p,meta,units,profiles,groups,caption,dict(job.files))
            dump(out/'manifest.json',dict(files=files,code=code))
            job.end(files=files)
            job.start('publish')
            if (digest!=snapshot(path) or read_json(out/'source.json')['db_sha256']!=digest
                    or raw!=planfile.read_bytes()):
                raise ValueError('input, plan or code changed; start a new run')
            verify(out)
            if final.exists() or final.is_symlink():
                raise FileExistsError('output already exists')
            out.rename(final)
            job.end(manifest_sha256=sha(final/'manifest.json'))
        job.finish()
    except Exception as exc:
        job.finish(exc)
        if work is not None:
            print(json.dumps({k:job.data[k] for k in ('run_id','failed_stage','unavailable','error')},
                             ensure_ascii=False),file=sys.stderr)
        raise
    if work is not None:
        print(json.dumps(dict(log=job.path.name,status=job.data['status'],flow=job.data['flow'],
                              stages=[(x['stage'],x['state'],x.get('reason')) for x in job.data['events']]),
                         ensure_ascii=False))
    else:
        print('wrote',len(files),'files and manifest')


if __name__=='__main__':
    args=sys.argv[1:]
    if args[:1]==['--reconcile'] and len(args)==4:
        reconcile(*map(Path,args[1:]))
    elif args[:1]==['--verify'] and len(args)==2:
        verify(Path(args[1]))
        print("LOCAL_CONSISTENCY_ONLY: use --reconcile DB PLAN OUT before delivery.")
    elif args[:1]==['--resume'] and len(args)==5:
        db,plan,work,final=map(Path,args[1:])
        execute(db,plan,final,work)
    elif len(args)==1 and not args[0].startswith('--'):
        with closing(get_db(Path(args[0]))) as db:
            print(json.dumps(inventory(db),ensure_ascii=False,indent=2))
    elif len(args)==3 and not args[0].startswith('--'):
        execute(*map(Path,args))
    else:
        raise SystemExit('run.py DB [PLAN NEW_DIR] | --resume DB PLAN WORK NEW_DIR | --verify OUT | --reconcile DB PLAN OUT')
