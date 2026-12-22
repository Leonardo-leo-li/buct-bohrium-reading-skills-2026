"""Prospective estimates from a static SQLite snapshot. Stdlib Python >=3.9."""
from collections import Counter
from contextlib import closing
from fractions import Fraction as F
from pathlib import Path
import json, math, platform, random, statistics as st, sys
from source import (read_plan, read_data, sha, get_db, inventory, project, key,
                    numeric_missing, is_missing, exact_value, dump)
from run import contrast, describe, exact_unit, log_tail, sqrt_fraction, numeric
from multi import screen
from robust import robustness, explain

def critical(df, family=1):
    hi=1.
    target=math.log(.05/family)
    while log_tail(hi,df)>target:
        hi*=2
    lo=0.
    for _ in range(60):
        mid=(lo+hi)/2
        if log_tail(mid,df)>target:
            lo=mid
        else:
            hi=mid
    return hi

def paired_columns(db,p):
    fields=['row','sample','value','x','unit','x_unit','table']
    if not all(isinstance(p.get(f),str) and p[f].strip() for f in fields):
        raise ValueError('specify table, row and sample keys, x and value columns and both units')
    if p['x']==p['value'] or {p['row'],p['sample']}&{p['x'],p['value']}:
        raise ValueError('keys cannot serve as measures; use distinct x and y')
    if p.get('method') not in ('slope','spearman'):
        raise ValueError('choose slope for linear change or spearman for monotone association')
    if set(p)-set(fields)-{'method','design','missing','unit_col','x_unit_col'}:
        raise ValueError('unsupported option; resolve filtering and replication explicitly')
    cols=[p[k] for k in ('row','sample','x','value')]
    tags=[k for k in ('x_unit','unit') if k+'_col' in p]
    sql,rows=project(db,inventory(db),p['table'],cols+[p[k+'_col'] for k in tags])
    codes=p.get('missing',[''])
    if not isinstance(codes,list) or any(type(s)!=str for s in codes):
        raise ValueError('missing must be a list of strings')
    ints,reals=numeric_missing(codes)
    seen=set()
    ids=set()
    storage={}
    audit=[]
    units=[]
    for rid,sid,x,y,*tags_seen in rows:
        r=key(rid,'row',storage)
        s=key(sid,'sample',storage)
        if r in seen or s in ids:
            raise ValueError('association requires one row per independent unit')
        if tags_seen!=[p[k] for k in tags]:
            raise ValueError('mixed or unknown units at '+r)
        seen.add(r)
        ids.add(s)
        bad=[]
        vals=[]
        for name,v in [('x',x),('y',y)]:
            if is_missing(v,codes,ints,reals):
                bad.append('missing_'+name)
                continue
            try:
                a=exact_value(v)
                if a is None:
                    raise ValueError()
                numeric(a)
                vals.append(a)
            except (ValueError,TypeError,ArithmeticError):
                bad.append('invalid_'+name)
        audit.append(dict(row=r,sample=s,raw=[repr(x),repr(y)],status=','.join(bad) or 'keep'))
        if not bad:
            units.append(dict(sample=s,rows=[r],x=str(vals[0]),y=str(vals[1])))
    return dict(queries=[sql],records=len(audit),kept_units=len(units),
                status=dict(Counter(a['status'] for a in audit))),audit,units

def ranks(a):
    order=sorted(range(len(a)),key=a.__getitem__)
    z=[0.]*len(a)
    i=0
    while i<len(a):
        j=i+1
        while j<len(a) and a[order[j]]==a[order[i]]:
            j+=1
        for t in order[i:j]:
            z[t]=(i+1+j)/2
        i=j
    return z

def rho(x,y):
    a,b=ranks(x),ranks(y)
    m=(len(a)+1)/2
    denom=math.sqrt(sum((u-m)**2 for u in a)*sum((v-m)**2 for v in b))
    if denom:
        return sum((u-m)*(v-m) for u,v in zip(a,b))/denom

def rank_fit(c,x,y):
    n=len(x)
    est=rho(x,y)
    c.update(estimate=est,unit='1',method='Spearman',direction='单调关联')
    if est is None or n<8:
        c['reason']='秩无变异或独立单位不足 8 个，只描述'
        return
    rng=random.Random(271828)
    trials=1999
    hits=0
    draws=[]
    for _ in range(trials):
        idx=rng.choices(range(n),k=n)
        val=rho([x[i] for i in idx],[y[i] for i in idx])
        if val is not None:
            draws.append(val)
        z=list(y)
        rng.shuffle(z)
        hits+=abs(rho(x,z))>=abs(est)-1e-14
    c.update(seed=271828,trials=trials,valid_bootstrap=len(draws))
    if len(draws)<.95*trials:
        c['reason']='退化重采样过多，仅描述'
        return
    q=st.quantiles(draws,n=40,method='inclusive')
    c.update(status='computed',ci=[q[0],q[-1]],p=(hits+1)/(trials+1),
             caution='按完整观测对重抽样并重排秩，百分位区间为近似值。双侧置换检验针对独立性，须可交换。小样本或大量并列时从严解读。')

def association(p,units):
    n=len(units)
    x=[F(u['x']) for u in units]
    y=[F(u['y']) for u in units]
    c=dict(n=[n],method='OLS',direction=p['value']+' 随 '+p['x']+' 每增加一单位的变化',
           estimate=None,unit=p['unit']+'/'+p['x_unit'],status='descriptive',ci=None,p=None,
           x_unit=p['x_unit'],variables=[p['x'],p['value']],descriptive=[describe(x),describe(y)])
    if p['method']=='spearman':
        rank_fit(c,x,y)
        return c
    if n<2 or min(x)==max(x):
        c['reason']='样本不足或自变量恒定'
        return c
    mx,my=st.mean(x),st.mean(y)
    dx=[a-mx for a in x]
    xx=sum(a*a for a in dx)
    slope=sum(a*(b-my) for a,b in zip(dx,y))/xx
    resid=[b-my-slope*a for a,b in zip(dx,y)]
    rss=sum(e*e for e in resid)
    tss=sum((b-my)**2 for b in y)
    c.update(estimate=numeric(slope),intercept=numeric(my-slope*mx),
             r2=numeric(1-rss/tss) if tss else None,x_range=[numeric(min(x)),numeric(max(x))])
    if n<3 or not rss:
        c['reason']='无残差自由度或残差为零，仅提供拟合值'
        return c
    df=n-2
    se=sqrt_fraction(rss/df/xx)
    t=numeric(slope/F(se))
    lp=log_tail(t,df)
    margin=F(critical(df))*F(se)
    c.update(method='OLS',status='computed',se=se,t=t,df=df,p=math.exp(lp) or None,
             log10_p=lp/math.log(10),ci=[numeric(slope-margin),numeric(slope+margin)])
    shifts=[]
    sandwich=F(0)
    singular=[]
    for u,d,e in zip(units,dx,resid):
        h=F(1,n)+d*d/xx
        if h==1:
            singular.append(u['sample'])
            continue
        influence=d*e/xx/(1-h)
        shifts.append((abs(influence),u['sample'],slope-influence,h))
        sandwich+=influence**2
    c['singular_deletions']=singular
    if shifts:
        size,sid,other,h=max(shifts)
        c['influence']=dict(sample=sid,deleted_slope=numeric(other),change=numeric(size),
                            leverage=numeric(h),sign_reversal=bool(other*slope<0),
                            range=[numeric(f(z[2] for z in shifts)) for f in (min,max)])
        c['influence']['sign_reversal']=any(other*slope<0 for _,_,other,_ in shifts)
    if not singular and sandwich:
        hc3=sqrt_fraction(sandwich)
        band=F(critical(df))*F(hc3)
        c.update(hc3_se=hc3,hc3_ci=[numeric(slope-band),numeric(slope+band)])
    c['caution']='截距模型仅刻画样本范围内的线性关联。常规 t 区间假设误差独立、同方差且近似正态。检查残差趋势与分层混杂。HC3 区间为异方差敏感性参考，不能推出因果。'
    return c

def differences(p,units):
    gs=p['groups']
    if p['design'] not in ('independent','paired') or not (2<=len(gs)<=12):
        raise ValueError('need paired or independent design and 2 to 12 groups')
    if 'contrasts' in p and p['design']!='independent':
        raise ValueError('planned contrasts require independent groups')
    pairs=p.get('contrasts',[gs] if len(gs)==2 else [])
    if not isinstance(pairs,list) or not pairs:
        raise ValueError('specify planned contrasts, or use multi.py for an omnibus analysis')
    used=set()
    result=[]
    for pair in pairs:
        if not isinstance(pair,list) or len(pair)!=2 or not all(a in gs for a in pair):
            raise ValueError('unknown or malformed contrast')
        a,b=pair
        if a==b or frozenset(pair) in used:
            raise ValueError('duplicate or degenerate comparison')
        used.add(frozenset(pair))
        d=contrast(dict(p,groups=pair),units)
        c=dict(method=d.get('method',p['design']),status=d['status'],unit=p['unit'],
               direction=b+' − '+a,groups=[a,b],n=[d['analysed'][g]['n'] for g in pair],
               estimate=d.get('delta'),ci=d.get('ci95'),p=d.get('p_two_sided'),
               family_size=len(pairs),details=d,unpaired_ids=d['unpaired_ids'])
        if d['status']=='computed':
            c.update(df=d['df'],t=d['t'],se=d['se'],p_raw=c['p'],log10_p=d['log10_p'])
            if len(pairs)>1:
                margin=F(critical(d['df'],len(pairs)))*F(d['se'])
                center=F(d['delta_exact'])
                c.update(ci=[numeric(center-margin),numeric(center+margin)],
                         p=min(1,c['p']*len(pairs)) if c['p'] else None,
                         log10_p=min(0,c['log10_p']+math.log10(len(pairs))))
        else:
            c['reason']=d['reason']
        c['caution']=('仅分析完整配对。核对缺失偏倚和差值分布。' if p['design']=='paired'
                      else '要求独立抽样。若样本小且偏态严重，复核均值是否适用。')
        result.append(c)
    return result

def caption(c):
    fmt=lambda x: '未估计' if x is None else format(x,'.8g')
    def band(x):
        return '不可估计' if not x else '['+', '.join(map(fmt,x))+']'
    n=' / '.join(map(str,c['n']))
    if c['method']=='paired t': n=str(c['n'][0])+' 对'
    s=[f"{c['id']} · {c['method']} · {c['direction']}，n = {n}。"]
    if c.get('estimate') is not None:
        s.append(f"估计 {fmt(c['estimate'])} {c['unit']}。")
    if c['status']=='computed':
        many=c.get('family_size',1)>1
        if many:
            s.append(f"Bonferroni 家族共 {c['family_size']} 项。")
        mark='同时' if many else ''
        label='校正后' if many else ''
        prob=fmt(c['p']) if c['p'] is not None else '低于浮点范围，log10 p = '+fmt(c.get('log10_p'))
        s.append(f"95% {mark}区间 {band(c['ci'])}，{label}双侧 p = {prob}。")
        if 'df' in c:
            s.append(f"t = {fmt(c['t'])}，df = {fmt(c['df'])}，SE = {fmt(c['se'])}。")
        if c.get('method')!='Spearman' and c['ci']:
            if c['ci'][0]<=0<=c['ci'][1]:
                s.append('区间包含零。数据不足以排除零效应，也不能证明等效。')
            else:
                s.append('在模型假设下，区间排除零。实际重要性取决于领域阈值。')
    elif 'reason' in c:
        s.append('仅描述。'+c['reason']+'。')
    if c.get('unpaired_ids'):
        s.append(f"仅单侧有效的样本有 {len(c['unpaired_ids'])} 个，未进入配对估计。")
    if c.get('x_range'):
        s.append('自变量观测范围 '+band(c['x_range'])+' '+c['x_unit']+'，截距 '+fmt(c['intercept'])+'，R² = '+fmt(c['r2'])+'。')
    if 'hc3_ci' in c:
        s.append('HC3 参考区间 '+band(c['hc3_ci'])+'。')
    if c.get('singular_deletions'):
        s.append('删去部分样本后斜率不再可估，结果依赖单个自变量取值，不能据此外推。')
    if 'influence' in c:
        a=c['influence']
        s.append(f"逐一删去样本，斜率范围 {band(a['range'])}。变动最大的样本为 {a['sample']}，去掉后为 {fmt(a['deleted_slope'])}。")
        if a['sign_reversal'] or a['range'][0]<0<a['range'][1]:
            s.append('斜率方向不稳定。保留全样本结果，核对高影响点的来源。')
    return ''.join(s)+explain(c,fmt,band)+c.get('caution','')

def calculate(dbpath,plan):
    digest=sha(dbpath)
    wal=Path(str(dbpath)+'-wal')
    def check():
        if (wal.exists() and wal.stat().st_size) or sha(dbpath)!=digest:
            raise ValueError('use a consistent static snapshot')
    check()
    raw=plan.read_bytes()
    p=read_plan(plan,raw)
    import hashlib
    plan_id=hashlib.sha256(raw).hexdigest()
    target=p.get('design')
    extra,notes,track={},[],{}
    summaries={}
    with closing(get_db(dbpath)) as db:
        if target=='association':
            meta,audit,units=paired_columns(db,p)
            claims=[association(p,units)]
            reason='同一独立单位上的连续观测。按事先指定的目标估计斜率或秩相关，保留原尺度。'
        elif target in ('independent','paired'):
            meta,audit,units=read_data(db,p,{'design','contrasts','effect_size','outcome_bounds'})
            claims=differences(p,units)
            extra,notes,track=robustness(p,audit,units,claims)
            for g in p['groups']:
                us=[u for u in units if u['group']==g]
                summaries[g]=screen([exact_unit(u) for u in us],[u['sample'] for u in us])
            reason=('按样本键取交集，推断使用完整配对的差值。' if target=='paired'
                    else '独立样本按预定方向比较均值，Welch 检验允许异方差。未列入比较的组仅作描述。')
        else:
            raise ValueError('identify independent units and specify design before inference')
    check()
    if plan.read_bytes()!=raw:
        raise ValueError('plan changed during read')
    for i,c in enumerate(claims,1):
        c['id']='R'+hashlib.sha256((digest+plan_id+str(i)).encode()).hexdigest()[:12]
        if c.get('ci') and c['method']!='Spearman' and not c['ci'][0]<c['estimate']<c['ci'][1]:
            c.update(ci=None,ci_status='rescale',caution=c.get('caution','')+'区间精度不足，请换单位重算。')
        c['caption']=caption(c)
    report=['# 统计结果',reason,
            f"原始 {meta['records']} 行。逐行处理计数 {meta['status']}。分析单位键为 {p['sample']}，结局为 {p['value']}，单位 {p['unit']}。"]
    report.extend(notes)
    for g,d in summaries.items():
        t=track[g]
        report.append(f"{g} 记录内有 {t['registered']} 个单位，合并技术重复减少 {t['collapsed']} 条，完全缺测或无效 {len(t['no_value'])} 个单位。")
        report.append(f"{g} 可用 n = {d['n']}，均值 {d['mean']}，标准差 {d['sd']}，中位数 {d['median']}。按四分位距标记 {len(d['flagged_ids'])} 个样本，仅供复核，未删除。")
    if target=='paired':
        z=claims[0]['details']
        report.append('完整配对内的分母与描述如下。')
        for g,d in z['analysed'].items():
            report.append(f"{g} 配对内 n = {d['n']}，均值 {d['mean']}，标准差 {d['sd']}。")
    if target=='association':
        report.append('按完整行分析。若缺失与结局或自变量相关，估计可能偏倚。相关不证明因果。')
    report.extend(c['caption'] for c in claims)
    return {**extra,'plan.json':raw,'source.json':dict(meta,db_sha256=digest,plan_sha256=plan_id),
            'audit.json':audit,'units.json':units,'claims.json':dict(decision=reason,claims=claims,available=summaries),
            'report.md':('\n\n'.join(report)+'\n').encode('utf8')}

def main():
    args=sys.argv[1:]
    verify=args[:1]==['--verify']
    if len(args)!=3+int(verify):
        raise SystemExit('python study.py [--verify] DB PLAN DIR')
    db,plan,out=map(Path,args[-3:])
    data=calculate(db,plan)
    contents={k:v if isinstance(v,bytes) else (json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode('utf8') for k,v in data.items()}
    if verify:
        bad=[k for k,v in contents.items() if not (out/k).is_file() or (out/k).read_bytes()!=v]
        if bad:
            raise SystemExit('recalculation mismatch: '+', '.join(bad))
        print('recalculated: source, plan, exclusions, units, estimates and report match')
        return
    out.mkdir(parents=True)
    for k,v in contents.items():
        (out/k).write_bytes(v)
    dump(out/'manifest.json',dict(python=platform.python_version(),files={k:sha(out/k) for k in contents},
        code={f.name:sha(f) for f in sorted(Path(__file__).parent.glob('*.py'))}))
    print('\n'.join(c['caption'] for c in data['claims.json']['claims']))

if __name__=='__main__':
    main()
