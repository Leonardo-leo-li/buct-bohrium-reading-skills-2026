"""Audit who contributes to each contrast. Never replace original observations."""
from fractions import Fraction as F
from decimal import Decimal
from collections import Counter
from statistics import mean
from run import exact_unit, numeric
from multi import screen, brown_forsythe
from diagnose import compute, figure

def windows(p):
    bounds=p.get('outcome_bounds')
    if 'outcome_bounds' not in p:
        return
    if (not isinstance(bounds,list) or len(bounds)!=2 or
        not all(type(a) in (int,Decimal) for a in bounds) or bounds[0]>=bounds[1]):
        raise ValueError('outcome_bounds must contain two ordered, independently justified endpoints')
    return list(map(F,bounds))

def robustness(p,audit,units,claims):
    paired=p['design']=='paired'
    bounds=windows(p)
    groups=p['groups']
    data={g:{} for g in groups}
    ids={g:set() for g in groups}
    counts={g:Counter() for g in groups}
    for r in audit:
        g=r['group']
        ids[g].add(r['sample'])
        counts[g][r['status']]+=1
    for r in units:
        val=exact_unit(r)
        if bounds and not bounds[0]<=val<=bounds[1]:
            raise ValueError('outcome_bounds are inconsistent with observed unit '+r['sample'])
        data[r['group']][r['sample']]=val
    track={g:dict(rows=dict(counts[g]),registered=len(ids[g]),eligible=len(data[g]),
                  collapsed=counts[g]['keep']-len(data[g]),no_value=sorted(ids[g]-data[g].keys()))
           for g in groups}
    notes=[]
    for c in claims:
        a,b=c['groups']
        x,y=data[a],data[b]
        who=ids[a]|ids[b]
        complete=sorted(x.keys()&y.keys())
        r=dict(groups=[a,b],by_group={g:track[g] for g in (a,b)})
        if paired:
            paired_data={s:y[s]-x[s] for s in complete}
            r.update(pairs=dict(registered=len(who),complete=len(complete),
                                only_first=sorted(x.keys()-y.keys()),only_second=sorted(y.keys()-x.keys()),
                                neither=sorted(who-(x.keys()|y.keys()))),
                     differences=screen(list(paired_data.values()),complete))
            notes.append(f"记录中可识别 {len(who)} 个配对单位，完整 {len(complete)} 对，只有 {a} 有值 {len(x)-len(complete)} 个，只有 {b} 有值 {len(y)-len(complete)} 个，两侧均无有效值 {len(r['pairs']['neither'])} 个。")
            seq=[paired_data]
        else:
            seq=[x,y]
            if min(map(len,seq))>=2:
                r['brown_forsythe']=brown_forsythe([list(z.values()) for z in seq])
        # Deletion means are updated in O(n), excluding whole independent units or whole pairs.
        if min(map(len,seq))>=2:
            mx,my=[mean(z.values()) for z in seq] if not paired else [0,mean(paired_data.values())]
            base=my-mx
            extremes=[]
            for col,z in enumerate(seq):
                m=mean(z.values())
                dx=1 if paired or col else -1
                extremes.extend((base+dx*(m-v)/(len(z)-1),s) for s,v in z.items())
            first,last=min(extremes),max(extremes)
            r['leave_one']=dict(range=[numeric(first[0]),numeric(last[0])],
                 lower_without=first[1],upper_without=last[1],
                 reversal=bool(first[0]*base<0 or last[0]*base<0),
                 touches_zero=bool(first[0]<=0<=last[0]))
        missing=[sorted((who if paired else ids[g])-data[g].keys()) for g in (a,b)]
        r['unobserved_cells']=dict(zip((a,b),missing))
        if any(missing) and bounds:
            def means(values,nulls):
                return [(sum(values.values())+len(nulls)*z)/(len(values)+len(nulls)) for z in bounds]
            lo,hi=means(x,missing[0])
            lo2,hi2=means(y,missing[1])
            l,h=lo2-hi,hi2-lo
            r['identification']=dict(range=[numeric(l),numeric(h)],unit=p['unit'],
                exact=[str(l),str(h)],assumed_bounds=list(map(str,bounds)),
                zero_possible=bool(l<=0<=h),population='units with any raw record in design',
                interpretation='bounds on the observed roster mean difference, no sampling interval')
        c['sensitivity']=r
    mode='complete-pair differences' if paired else 'independent groups'
    plotted=({b+' minus '+a:list(paired_data.values())} if paired else
             {g:list(x.values()) for g,x in data.items()})
    out={}
    if any(plotted.values()):
        try:
            limits,stats=compute(plotted)
            svg=figure(p['unit'],mode,limits,stats)
            out.update({'distribution.svg':svg,'distribution.json':dict(mode=mode,unit=p['unit'],
                         boundaries_exact=list(map(str,limits)),closure='left-closed, last bin right-closed',groups=stats)})
            notes.append('分布图按完整配对差值绘制。' if paired else '分布图按独立单位绘制，组间共用分箱和频数尺度。')
            notes.append('对照 Q-Q 点检查偏态及尾部。小样本不能凭目测确认正态。')
        except (ValueError,ArithmeticError) as exc:
            notes.append('分布图未生成，请复核标签及量纲。'+str(exc))
    else:
        notes.append('没有可用于分布诊断的有效观测。')
    return out,notes,track

def explain(c,fmt,band):
    if 'sensitivity' not in c:
        return ''
    s=[]
    r=c['sensitivity']
    e=c['details'].get('standardized_effect',{})
    if e:
        s.append(f"{e['estimator']} = {fmt(e['value'])}，无量纲，仅点估计。")
    if 'p' in r.get('brown_forsythe',{}):
        s.append('Brown–Forsythe 方差诊断 p = '+fmt(r['brown_forsythe']['p'])+'，保持预定均差检验。')
    z=r.get('leave_one')
    if z:
        s.append('逐一移除独立单位或完整配对，均差范围 '+band(z['range'])+' '+c['unit']+'。')
        if z['reversal']:
            s.append('单个单位可改变方向。请核查影响点，保留原估计。')
        elif z['touches_zero']:
            s.append('删一范围涉及零，方向需谨慎解释。')
    k=r.get('identification')
    if k:
        s.append('按给定结局界限补足所有已登记单位时，均差可取范围 '+band(k['range'])+' '+c['unit']+'。该范围仅反映缺测不确定性，不含抽样误差。')
        if k['zero_possible']:
            s.append('缺测值可使差异归零。')
    elif any(r['unobserved_cells'].values()):
        s.append('有单位缺测，未给出可信结局界限，缺失偏倚尚未量化。')
    return ''.join(s)
