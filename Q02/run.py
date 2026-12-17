"""Two prespecified groups only. B minus A, Welch or complete pairs."""
import math, statistics as st
from source import main,dump,requested_standardized_effect
from fractions import Fraction
from decimal import Decimal, localcontext


def beta_fraction(a,b,x):
    # Continued fraction for the regularized incomplete beta.
    def nz(v): return v if abs(v)>1e-280 else math.copysign(1e-280,v)
    c=1.
    d=1/nz(1-(a+b)*x/(a+1))
    f=d
    for k in range(1,500):
        t=a+2*k
        for v in (k*(b-k)*x/((t-1)*t),-(a+k)*(a+b+k)*x/(t*(t+1))):
            c=nz(1+v/c)
            d=1/nz(1+v*d)
            delta=c*d
            f*=delta
        if abs(delta-1)<1e-13: return f
    raise ArithmeticError('beta fraction did not converge')


def log_tail(t,df):
    if t==0:
        return 0.
    if df==1:
        if abs(t)<=1:
            return math.log1p(-(2/math.pi)*math.atan(abs(t)))
        return math.log(2/math.pi)+math.log(math.atan2(1,abs(t)))
    # Log of x=df/(df+t*t), avoiding overflow and x underflow.
    q=2*math.log(abs(t))-math.log(df)
    if q>=0:
        log_x=-q-math.log1p(math.exp(-q))
    else:
        log_x=-math.log1p(math.exp(q))
    x=math.exp(log_x)
    # Evaluate the small ratio t²/(df+t²) directly; 1-x may round to zero.
    log_y=q+log_x if q<0 else -math.log1p(math.exp(-q))
    a,b=df/2,.5
    log_norm=math.lgamma(a+b)-math.lgamma(a)-math.lgamma(b)
    log_s=log_norm+a*log_x+b*log_y
    if x<(a+1)/(a+b+2):
        return log_s+math.log(beta_fraction(a,b,x))-math.log(a)
    complement=math.exp(log_s)*beta_fraction(b,a,math.exp(log_y))/b
    if not 0<=complement<1:
        raise ArithmeticError('t-tail complement out of bounds')
    return math.log1p(-complement)


def tail(t,df):
    return math.exp(log_tail(t,df))


def numeric(x):
    # Keep exact integral values for JSON; otherwise convert at output boundary.
    try:
        y=x.numerator if isinstance(x,Fraction) and x.denominator==1 else float(x)
        valid=math.isfinite(y) and not (y==0 and x!=0)
    except OverflowError:
        valid=False
    if not valid:
        raise ValueError("rescale: result outside representable resolution")
    return y


def evaluated_t(delta, se, df):
    ratio=delta/Fraction.from_float(se)
    if ratio and abs(ratio)<=Fraction(1,2**1075):
        # Round-to-nearest-even below half a binary64 subnormal would hide a
        # nonzero ratio. For df>=1 the centered t density is <1/2, so the
        # two-sided tail differs from 1 by less than |ratio| and rounds to 1.
        return None,0.,dict(t_status='below_binary64_range',
                           t_ratio_over_binary64_se=str(ratio))
    t=numeric(ratio)
    return t,log_tail(t,df),{}


def sqrt_fraction(x):
    if x<0:
        raise ArithmeticError('negative variance')
    if x==0:
        return 0.
    with localcontext() as ctx:
        ctx.prec=70
        value=(Decimal(x.numerator)/Decimal(x.denominator)).sqrt()
    return numeric(value)


def exact_unit(u):
    if "value_ratio" in u:
        return Fraction(int(u["value_ratio"][0]),int(u["value_ratio"][1]))
    return Fraction(u["value"])


def describe(x):
    mu,med = (st.mean(x),st.median(x)) if x else (None,None)
    return dict(n=len(x),mean=numeric(mu) if x else None,median=numeric(med) if x else None,
                mean_exact=str(mu) if x else None,sd=sqrt_fraction(st.variance(x)) if len(x)>1 else None)


def standardized_ratio(base, delta, variance, sd_field):
    # The standardized statistic is optional; a display-range limit must not
    # discard independently valid original-unit statistics.
    try:
        sd=sqrt_fraction(variance)
    except ValueError:
        return dict(base,value=None,reason='standardizer outside representable resolution',**{sd_field:None})
    try:
        legacy=delta/sd
        if legacy==0 and delta!=0:
            # Division through float loses the nonzero signal on underflow.
            legacy=numeric(delta/Fraction.from_float(sd))
        value=numeric(legacy)
    except (ValueError,OverflowError):
        return dict(base,value=None,reason='standardized effect outside representable resolution',**{sd_field:sd})
    return dict(base,value=value,**{sd_field:sd})


def effect_size(p,pair,x,y,diffs):
    # Opt-in standardized mean difference. It never replaces the raw-scale
    # contrast and carries no interval: none is validated in this package.
    if not requested_standardized_effect(p): return None
    base=dict(interval=None,interval_reason='no standardized interval is provided or validated')
    if pair:
        k=len(diffs)
        base.update(estimator='cohen_dz',diff_df=k-1 if k>=2 else None,
                    definition='mean of complete-pair differences divided by their sample SD (ddof=1)')
        if k<2:
            return dict(base,value=None,diff_sd=None,
                        reason='difference SD needs at least two complete pairs')
        s2=st.variance(diffs)
        if s2==0:
            return dict(base,value=None,diff_sd=0.,reason='zero variance of complete-pair differences')
        return standardized_ratio(base,st.mean(diffs),s2,"diff_sd")
    m,n=len(x),len(y)
    base.update(estimator='cohen_d',
                definition='difference of group means divided by the pooled sample SD over both groups (ddof=1)')
    if min(m,n)<2:
        return dict(base,value=None,pooled_sd=None,pooled_df=None,
                    reason='each group SD needs at least two units')
    sx,sy=st.variance(x),st.variance(y)
    s2=((m-1)*sx+(n-1)*sy)/(m+n-2)
    base['pooled_df']=m+n-2
    if s2==0:
        return dict(base,value=None,pooled_sd=0.,reason='zero pooled variance')
    return standardized_ratio(base,st.mean(y)-st.mean(x),s2,"pooled_sd")


def contrast(p,units):
    a,b=p['groups']
    if a==b: raise ValueError('distinct groups required')
    pair=p['design']=='paired'
    if not pair and p['design']!='independent': raise ValueError('specify paired or independent')
    X,Y=({u['sample']:exact_unit(u) for u in units if u['group']==g} for g in (a,b))
    complete=sorted(X.keys()&Y.keys())
    if not pair and complete: raise ValueError('shared sample id in independent groups')
    if pair:
        x,y=([col[k] for k in complete] for col in (X,Y))
    else:
        x,y=list(X.values()),list(Y.values())
    ans=dict(design=p['design'],direction=[b,'minus',a],unit=p['unit'],
             available={a:len(X),b:len(Y)},analysed={a:describe(x),b:describe(y)},
             unpaired_ids=sorted(X.keys()^Y.keys()) if pair else [],status='descriptive')
    es=effect_size(p,pair,x,y,[Y[k]-X[k] for k in complete] if pair else [])
    if es: ans['standardized_effect']=es
    m,n=len(x),len(y)
    if min(m,n):
        delta=st.mean(y)-st.mean(x)
        ans.update(delta=numeric(delta),delta_exact=str(delta))
    if min(m,n)<2: return dict(ans,reason='fewer than two eligible units')
    if pair:
        diffs=[Y[k]-X[k] for k in complete]
        ans['pairs']={key:numeric(d) for key,d in zip(complete,diffs)}
        delta=st.mean(diffs)
        ans.update(delta=numeric(delta),delta_exact=str(delta))
        se=sqrt_fraction(st.variance(diffs)/m)
        df=m-1
    else:
        u,v=st.variance(x)/m,st.variance(y)/n
        if u+v<=0: return dict(ans,reason='zero group variance')
        se=sqrt_fraction(u+v)
        scale=max(u,v)
        a,b=u/scale,v/scale
        df=(a+b)**2/(a*a/(m-1)+b*b/(n-1))
    if not se: return dict(ans,reason='zero variance of differences')
    lo,hi=0.,16.
    for _ in range(50):
        mid=(lo+hi)/2
        if tail(mid,df)>.05:lo=mid
        else:hi=mid
    t,logp,t_extra=evaluated_t(delta,se,df)
    if t is not None: t=float(t)
    if not math.isfinite(logp) or logp>1e-12:
        raise ArithmeticError('invalid t tail')
    pval=math.exp(logp)
    margin=Fraction.from_float(mid)*Fraction.from_float(se)
    # If either bound rounds to the center, preserve the resolvable
    # mean/margin and leave the numerical endpoints explicitly unavailable.
    try:
        interval=[numeric(delta-margin),numeric(delta+margin)]
    except ValueError:
        interval=None
    try:
        half_width=numeric(margin)
    except ValueError:
        half_width=None
    resolved=(half_width is not None and interval is not None and
              float(interval[0])<float(ans['delta'])<float(interval[1]))
    interval_status=('computed' if resolved else
                     'rescale_for_numeric_endpoints_and_half_width' if half_width is None else
                     'rescale_for_numeric_endpoints')
    return dict(ans,status='computed',method='paired t' if pair else 'Welch t',df=float(df),
                se=se,t=t,p_two_sided=pval or None,log10_p=logp/math.log(10),
                p_status=('rounded_to_one_below_t_range' if t_extra else
                          'computed' if pval else 'below_binary64_range'),
                ci95=interval if interval_status=='computed' else None,
                ci95_half_width=half_width,ci95_status=interval_status,**t_extra)


def solve(out,p,meta,units):
    r=contrast(p,units)
    import sqlite3
    from contextlib import closing
    # The display column is binary64 or a bounded integer. Exact persisted
    # rational values are available independently through SQL; avoid AVG's
    # order-dependent cancellation, overflow and display loss.
    expected={ (u['group'],u['sample']):exact_unit(u) for u in units }
    with closing(sqlite3.connect(out/'analysis.sqlite')) as db:
        scope=''
        if p['design']=='paired':
            scope=' WHERE sample_id IN (SELECT sample_id FROM sample_values GROUP BY sample_id HAVING COUNT(*)=2)'
        count_sql='SELECT arm, COUNT(*) FROM sample_values'+scope+' GROUP BY arm ORDER BY arm'
        value_sql='SELECT arm, sample_id, value_numerator, value_denominator FROM sample_values'+scope+' ORDER BY arm, sample_id'
        all_sql='SELECT arm, sample_id, value_numerator, value_denominator FROM sample_values ORDER BY arm, sample_id'
        def rationals(sql):
            return {(g,s):Fraction(int(num),int(den)) for g,s,num,den in db.execute(sql)}
        if rationals(all_sql)!=expected:
            raise ArithmeticError('SQL exact sample identity/value check failed')
        rows=rationals(value_sql)
        counts=dict(db.execute(count_sql))
        if set(counts)!={g for g,_ in rows}:
            raise ArithmeticError('SQL exact grouped count check failed')
        for g,a in r['analysed'].items():
            values=[v for (group,_),v in rows.items() if group==g]
            if a['n']!=len(values) or a['n']!=counts.get(g,0):
                raise ArithmeticError('SQL sample count check failed')
            if values and sum(values,Fraction(0))/len(values)!=Fraction(a['mean_exact']):
                raise ArithmeticError('SQL exact mean check failed')
        positive=[g for g,a in r['analysed'].items() if a['n']]
        if len(positive)==2:
            a,b=p['groups']
            means={g:sum((v for (arm,_),v in rows.items() if arm==g),Fraction(0))/counts[g] for g in (a,b)}
            if means[b]-means[a]!=Fraction(r['delta_exact']):
                raise ArithmeticError('SQL exact contrast direction/value check failed')
        (out/'recheck.sql').write_text(';\n'.join((count_sql,value_sql,all_sql))+';\n',encoding='utf8')
    dump(out/'contrast.json',r)
    a,b=p['groups']
    text=['# 两组对比',f"对比方向为 {b} 减 {a}。单位为 {p['unit']}。",f"原始记录 {meta['records']} 条，有效样本与组的组合 {len(units)} 个。"]
    for g in [a,b]:
        z=r['analysed'][g]
        if not z['n']:
            text.append(f"{g} 可用 {r['available'][g]} 个，纳入 0 个，均值与样本标准差不可估计。")
            continue
        text.append(f"{g} 可用 {r['available'][g]} 个，纳入 {z['n']} 个，均值 {z['mean_exact']}（精确有理值），样本标准差 {z['sd'] if z['sd'] is not None else '不可估计（仅一个样本）'}。")
    if p['design']=='paired' and not r['analysed'][a]['n']:
        text.append("完整配对 0 对，无法估计配对差值。请复核原始记录与缺失原因。")
    if r['unpaired_ids']: text.append(f"仅分析完整配对，未配对样本 {len(r['unpaired_ids'])} 个。需评估缺失引入的选择偏倚。")
    if r['status']=='computed':
        interval=r['ci95']
        p_label=(str(r['p_two_sided']) if r['p_two_sided'] is not None else
                 f"低于浮点直接表达范围（log10 p = {r['log10_p']:.6g}）")
        effect=f"{r['delta']:.6g}"
        if interval:
            # Round the center and endpoints together; a narrow CI must stay visible.
            values=interval[0],r['delta'],interval[1]
            tol=Fraction(r['ci95_half_width'])/10000
            for digits in range(6,18):
                labels=[format(x,f'.{digits}g') for x in values]
                if (all(math.isfinite(float(s)) for s in labels) and float(labels[0])<float(labels[1])<float(labels[2]) and
                    all(abs(Fraction(s)-Fraction(x))<=tol for s,x in zip(labels,values))):
                    break
            else:
                labels=list(map(str,values))  # shortest round-trip or exact integer
            left,effect,right=labels
            ci_label=f"[{left}, {right}]"
        else:
            half_width=r['ci95_half_width']
            width_label=f"{half_width:.6g}" if half_width is not None else "超出可表示范围"
            ci_label=f"端点数值精度不足（精确均差 {r['delta_exact']}，半宽 {width_label}）"
        text.append(f"{r['method']} 均差 {effect}，95% 置信区间 {ci_label}，双侧 p {p_label}。")
        if r.get('t_status')=='below_binary64_range':
            text.append('非零 t 太小，无法用二进制双精度表示；按输出精度 p 舍入为 1，不代表均差为零。')
        if interval and interval[0]<=0<=interval[1]:
            text.append('区间包含零，两组可能无差异，也可能存在区间内的效应。不能据此断言等效。')
        elif interval:
            text.append('在模型假设成立时，均差方向为'+('正' if interval[0]>0 else '负')+'。实际意义还需比较领域阈值。')
    else: text.append('暂停推断，原因见 contrast.json 的 reason 字段。')
    es=r.get('standardized_effect')
    if es:
        if es['value'] is None:
            text.append(f"标准化效应量 {es['estimator']} 不可估计：{es['reason']}。")
        else:
            name={'cohen_d':'Cohen d（合并样本标准差）','cohen_dz':'Cohen d_z（完整对差值样本标准差）'}[es['estimator']]
            text.append(f"标准化均差 {name}为 {es['value']:.6g}；仅为标准化描述，不提供标准化区间，也不替代上方原量纲均差与区间。")
    text.append('解释以独立抽样以及组内数值或配对差值近似正态为前提。请核对分布、离群点与选择偏倚。单次比较未校正多重性。观察性差异不能确证因果。')
    (out/'report.md').write_text('\n\n'.join(text)+'\n',encoding='utf8')


if __name__=='__main__': main(solve,('design','effect_size'))
