"""Prespecified independent groups, continuous outcome; no automated model choice."""
from collections import Counter
from contextlib import closing
from fractions import Fraction as Q
from itertools import combinations
import math, sqlite3, statistics as st
from source import main, dump
from run import exact_unit, describe, numeric, sqrt_fraction, beta_fraction, log_tail, evaluated_t


def probability(lp):
    if not math.isfinite(lp) or lp > 0:
        raise ArithmeticError('invalid tail')
    return dict(p=math.exp(lp) or None, log10_p=lp / math.log(10))


def f_test(f, d1, d2):
    # F survival: I_x(d2/2,d1/2), x=d2/(d2+d1*f). Keep both tails.
    lp=0.
    if f:
        r=f*d1/d2
        z=math.log(r.numerator)-math.log(r.denominator)
        s=math.log1p(math.exp(-abs(z)))
        lx=-max(z,0)-s
        ly=min(z,0)-s
        a,b=float(d2)/2,d1/2
        norm=math.lgamma(a+b)-math.lgamma(a)-math.lgamma(b)
        front=norm+a*lx+b*ly
        if math.exp(lx)<(a+1)/(a+b+2):
            lp=front+math.log(beta_fraction(a,b,math.exp(lx)))-math.log(a)
        else:
            lp=math.log1p(-math.exp(front)*beta_fraction(b,a,math.exp(ly))/b)
    p=probability(lp)
    try:
        F=numeric(f)
    except ValueError:
        # The survival tail above worked from the exact ratio even when F
        # cannot be printed. Do not present a nonzero ratio as exact zero.
        if f<=0:
            raise
        state=('below_binary64_range' if f<=Q(1,2**1075) else 'above_binary64_range')
        if state=='above_binary64_range' and f<=Q.from_float(float.fromhex('0x1.fffffffffffffp1023')):
            raise
        result=dict(F=None,df1=d1,df2=float(d2),**p,F_status=state,F_exact=str(f))
        if p['p'] is None:
            result['p_status']='below_binary64_range_log10_retained'
        elif p['p']==1:
            result['p_status']='rounded_to_one_nonzero_F'
            if lp==0:
                result['log10_p_status']='rounded_to_zero_nonzero_F'
        return result
    return dict(F=F,df1=d1,df2=float(d2),**p)


def report_f(result):
    state=result.get('F_status')
    if state=='below_binary64_range':
        return '非零 F 小到无法以 binary64 显示'
    if state=='above_binary64_range':
        return 'F 大到无法以 binary64 显示'
    return str(result['F'])


def brown_forsythe(xs):
    # Median-centred Levene diagnostic, not a selector of the mean test.
    z=[[abs(v-m) for v in x] for x in xs for m in [st.median(x)]]
    dev=[v for group in z for v in group]
    common=st.mean(dev)
    between=sum(len(g)*(st.mean(g)-common)**2 for g in z)
    within=sum((len(g)-1)*st.variance(g) for g in z)
    if not within:
        return dict(status='unavailable: no within-group deviation spread')
    d1,d2=len(xs)-1,len(dev)-len(xs)
    return f_test((between/d1)/(within/d2),d1,Q(d2))


def welch(xs, groups):
    k=len(xs)
    means=list(map(st.mean,xs))
    n=list(map(len,xs))
    v=[st.variance(x)/len(x) for x in xs]
    weights=[1/a for a in v]
    total=sum(weights)
    center=sum(m*w for m,w in zip(means,weights))/total
    b=sum((1-w/total)**2/(count-1) for w,count in zip(weights,n))
    f=sum(w*(m-center)**2 for w,m in zip(weights,means))/(k-1)/(1+2*(k-2)*b/(k*k-1))
    overall=f_test(f,k-1,(k*k-1)/(3*b))
    m=k*(k-1)//2
    target=math.log(.05/m)
    pairs=[]
    for i,j in combinations(range(k),2):
        delta=means[j]-means[i]
        se=sqrt_fraction(v[i]+v[j])
        df=float((v[i]+v[j])**2/(v[i]**2/(n[i]-1)+v[j]**2/(n[j]-1)))
        t,lp,t_extra=evaluated_t(delta,se,df)
        lo,hi=0.,1.
        while log_tail(hi,df)>target:
            hi*=2
        for _ in range(56):
            mid=(lo+hi)/2
            if log_tail(mid,df)>target: lo=mid
            else: hi=mid
        margin=Q(hi)*Q(se)
        try:
            bounds=[numeric(delta-margin),numeric(delta+margin)]
        except ValueError:
            bounds=None
        try:
            half_width=numeric(margin)
        except ValueError:
            half_width=None
        if (half_width is None or bounds is None or
                not float(bounds[0])<float(numeric(delta))<float(bounds[1])):
            bounds=None
        pairs.append(dict(direction=[groups[j],'minus',groups[i]],delta_exact=str(delta),
                          delta=numeric(delta),se=se,t=t,df=df,two_sided=probability(lp),
                          bonferroni=probability(min(0.,lp+math.log(m))),
                          simultaneous_ci95=bounds,half_width=half_width,**t_extra))
        if half_width is None:
            pairs[-1]["ci_status"]="rescale_for_numeric_endpoints_and_half_width"
    return dict(status='computed conditional on assumptions',welch_anova=overall,
                family_size=m,pairwise=pairs)


def screen(x, ids):
    # Type 7, linear interpolation at zero-based index (n-1)p.
    if not x:
        return dict(**describe(x),q25=None,q75=None,iqr=None,fences=None,flagged_ids=[],
                    trimmed_mean_10pct=None,min=None,max=None)
    y=sorted(x)
    def q(p):
        i,r=divmod((len(y)-1)*p,4)
        return y[i]+(y[i+1]-y[i])*r/4 if r else y[i]
    l,h=q(1),q(3)
    iqr=h-l
    a,b=l-3*iqr/2,h+3*iqr/2
    flags=[s for s,v in zip(ids,x) if v<a or v>b]
    cut=len(y)//10
    return dict(**describe(x),q25=numeric(l),q75=numeric(h),iqr=numeric(iqr),
                fences=[numeric(a),numeric(b)],flagged_ids=flags,
                trimmed_mean_10pct=numeric(st.mean(y[cut:len(y)-cut])) if cut else None,
                min=numeric(y[0]),max=numeric(y[-1]))


def solve(out,p,meta,units):
    groups=p['groups']
    route=p.get('inference','describe')
    if not (2<=len(groups)<=12 and p['design']=='independent' and route in ('describe','welch_all')):
        raise ValueError('require 2-12 independent groups and describe or welch_all')
    val_sql='SELECT arm,sample_id,value_numerator,value_denominator FROM sample_values ORDER BY arm,sample_id'
    count_sql='SELECT arm,outcome,COUNT(*) FROM lineage GROUP BY arm,outcome'
    clash_sql='SELECT sample_id FROM lineage GROUP BY sample_id HAVING COUNT(DISTINCT arm)>1'
    with closing(sqlite3.connect(out/'analysis.sqlite')) as db:
        if db.execute(clash_sql).fetchone():
            raise ValueError('shared sample id: independence not established')
        rows={(g,s):Q(int(a),int(b)) for g,s,a,b in db.execute(val_sql)}
        counts={g:Counter() for g in groups}
        for g,status,n in db.execute(count_sql):
            counts[g][status]=n
    if rows!={(u['group'],u['sample']):exact_unit(u) for u in units}:
        raise ArithmeticError('sample identity or value mismatch')
    if sum(counts.values(),Counter())!=Counter(meta['status']):
        raise ArithmeticError('row disposition mismatch')
    (out/'recheck.sql').write_text(';\n'.join((val_sql,count_sql,clash_sql))+';\n',encoding='utf8')
    gs={}
    xs=[]
    for g in groups:
        ids=[s for h,s in rows if g==h]
        x=[rows[g,s] for s in ids]
        if counts[g]['keep']!=sum(len(u['rows']) for u in units if u['group']==g):
            raise ArithmeticError('raw versus aggregated count mismatch')
        gs[g]=dict(raw_counts=dict(counts[g]),**screen(x,ids))
        xs.append(x)
    r=dict(groups=gs,unit=p['unit'],route=route,status='descriptive only')
    if min(map(len,xs))<2:
        r['reason']='fewer than two units in a group'
    elif route=='welch_all':
        if any(min(x)==max(x) for x in xs):
            r['reason']='zero variance: Welch omnibus undefined'
        else:
            r['median_levene']=brown_forsythe(xs)
            r.update(welch(xs,groups))
    dump(out/'groups.json',r)
    text=['# 独立组：有效样本与分布',f"单位：{p['unit']}。原始 {meta['records']} 行，有效样本 {len(units)} 个（按计划，独立性须由采样设计确认）。"]
    for g,d in gs.items():
        if not d['n']:
            text.append(f"{g}：原始行去向 {d['raw_counts']}，n=0。无有效样本，统计量及围栏不可估计，请复核排除原因。")
            continue
        text.append(f"{g}：原始行去向 {d['raw_counts']}，n={d['n']}，均值 {d['mean']}，SD {d['sd'] if d['sd'] is not None else '不可估计（仅一个样本）'}，中位数 {d['median']}，Q1–Q3：{d['q25']}–{d['q75']}。围栏外 {len(d['flagged_ids'])} 例，保留。")
    if 'welch_anova' in r:
        a=r['welch_anova']
        lev=r['median_levene']
        text.append('中位数中心 Levene 诊断：'+(f"F={report_f(lev)}，log10 p={lev['log10_p']}（不据此切换方法）。" if 'F' in lev else '组内绝对偏差无变异，无法计算。'))
        text.append(f"在独立抽样、均值可解释且组内近似正态等假设下，Welch 总体均值检验 F({a['df1']}, {a['df2']})={report_f(a)}，log10 p={a['log10_p']}。")
        for diagnostic in (lev,a):
            if diagnostic.get('F_status'):
                text.append('超出显示范围的 F 保留精确比值于 groups.json；按精度显示的 p=1 或 log10 p=0 不表示 F 恰为零。')
                break
        text.append(f"预定 {len(r['pairwise'])} 个双侧比较，Bonferroni 家族 95% 区间；总体检验不能指明具体差异。")
        for c in r['pairwise']:
            ci=c['simultaneous_ci95']
            half_width=c['half_width']
            width_label=str(half_width) if half_width is not None else "超出可表示范围"
            label=str(ci) if ci else f"端点精度不足，半宽 {width_label}"
            text.append(f"{' '.join(c['direction'])}：均差 {c['delta']}，区间 {label}，校正 log10 p={c['bonferroni']['log10_p']}。")
            if c.get('t_status')=='below_binary64_range':
                text.append('该对非零 t 太小，无法用二进制双精度表示；按输出精度原始 p 舍入为 1，不代表均差为零。')
    else:
        text.append("仅描述："+r.get('reason','未预定推断'))
    text.append('用按组原始点叠加箱线图核对分布与极端值，检查缺失机制。尤其小样本、偏态或极端值下要复核稳健性；区间含零不证明等效，差异不证明因果。')
    (out/'report.md').write_text('\n\n'.join(text)+'\n',encoding='utf8')


if __name__=='__main__':
    main(solve,('design','inference'))
