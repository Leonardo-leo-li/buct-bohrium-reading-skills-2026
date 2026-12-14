"""Read back persisted sources and reverse their SVG axis without the plotter."""
from collections import Counter,defaultdict
import ast,statistics
from decimal import Decimal, localcontext
import json, math
from xml.etree import ElementTree as ET

NS='{http://www.w3.org/2000/svg}'
PX_TOL=Decimal('0.000001')
TICK_PX_TOL=Decimal('0.1')

def d(v):
    if isinstance(v,(int,float)) and not isinstance(v,bool):
        v=Decimal.from_float(float(v))
    else:
        v=Decimal.from_float(float(v))
    if not v.is_finite():
        raise ValueError('non-finite coordinate or data')
    return v

def require(ok,msg):
    if not ok:
        raise ArithmeticError('persisted SVG inverse audit: '+msg)

def keyed(items,key_func,label):
    answer={}
    for item in items:
        key=key_func(item)
        require(key not in answer,'duplicate '+label+': '+str(key))
        answer[key]=item
    return answer

def derive_units(trace,plan):
    unit=plan.get('unit')
    require(isinstance(unit,str) and bool(unit) and unit==unit.strip(),'missing or ambiguous declared unit')
    require(all(type(plan[k]) in (int,float) and math.isfinite(plan[k]) for k in ('min','max') if k in plan) and plan.get('min',-math.inf)<=plan.get('max',math.inf),'invalid numeric bounds')
    row_units='unit_col' in plan
    groups=plan['groups']
    require(isinstance(groups,list) and all(isinstance(g,str) and g for g in groups)
            and len(set(groups))==len(groups),'invalid ordered group list')
    require(set(groups)=={r['group'] for r in trace},'trace group set mismatch')
    keep=defaultdict(list)
    for r in trace:
        observed=r['unit_observed_repr']
        require(r['unit_basis']==('row' if row_units else 'declared_plan'),'row-unit provenance mismatch')
        if row_units:
            require(isinstance(observed,str) and len(observed)<=2048,'unreadable row unit')
            parsed=ast.literal_eval(observed)
            missing=parsed is None or isinstance(parsed,str) and not parsed.strip()
            if not missing:require(parsed==unit,'conflicting kept or excluded row unit')
        else:
            require(observed=='None','unexpected per-row unit in case-wide mode')
            missing=False
        if missing:
            require(r['status']=='missing_unit','missing unit not isolated')
            continue
        require(r['status'] in {'keep','missing','nonfinite','invalid','out_of_range'},'unknown or false unit disposition')
        raw_repr=r['raw']
        require(isinstance(raw_repr,str) and len(raw_repr)<=65536,'invalid raw observation representation')
        if raw_repr in {'inf','-inf','nan'}: raw=float(raw_repr)
        else: raw=ast.literal_eval(raw_repr)
        has_value=not (raw is None or str(raw).strip() in plan.get('missing',['']))
        value=None
        if not has_value: status='missing'
        else:
            try:value=float(raw)
            except (ValueError,TypeError,OverflowError):status='invalid'
            else:
                if not math.isfinite(value): status='nonfinite'
                elif not plan.get('min',-math.inf)<=value<=plan.get('max',math.inf): status='out_of_range'
                else: status='keep'
        require(r['status']==status,'row disposition does not match its original value')
        if status=='keep':keep[(r['group'],r['sample'])].append((r['row'],value))
    policy=plan.get('replicates','reject')
    require(policy in ('mean','reject'),'invalid replicate policy')
    require({g for g,_ in keep}==set(groups),'empty retained group')
    require(policy=='mean' or all(len(v)==1 for v in keep.values()),'unapproved replicate aggregation')
    return unit,{k:([i for i,_ in v],statistics.mean(x for _,x in v)) for k,v in keep.items()}

def readback(out):
    marks=json.loads((out/'marks.json').read_text(encoding='utf8'))
    units=json.loads((out/'units.json').read_text(encoding='utf8'))
    trace=json.loads((out/'audit.json').read_text(encoding='utf8'))
    plan=json.loads((out/'plan.json').read_text(encoding='utf8'))
    svg=ET.parse(out/'figure.svg').getroot()
    node_ids=keyed((e for e in svg.iter() if e.get('id')),lambda e:e.get('id'),'SVG ID')
    un=keyed(units,lambda u:(u['group'],u['sample']),'analysis unit')
    audit=keyed(trace,lambda r:r['row'],'source row')
    unit,derived=derive_units(trace,plan)
    require(set(un)==set(derived),'retained group/sample mapping differs from source trace')
    for key,(rows,value) in derived.items():
        u=un[key]
        require(u['unit']==unit and u['rows']==rows and d(u['value'])==d(value),'sample mean, rows or unit not derived from source trace')
    measure=plan.get('label',plan['value'])+' ('+unit+')'
    require(marks['measure']==measure,'stored measure does not match case unit')
    def check_text(key,name,want):
        node=node_ids.get(key)
        require(node is not None and node.tag==NS+name and node.text==want,'visible '+key+' differs from case measure')
    title='按样本比较 '+measure
    require(svg.findtext(NS+'title')==title,'SVG title differs from case measure')
    check_text('audit-title','text',title)
    registered=[row for u in units for row in u['rows']]
    require(Counter(registered)==Counter({row:1 for row,r in audit.items() if r['status']=='keep'}),
            'source-row mapping incomplete or duplicated')
    for (group,sample),u in un.items():
        require(bool(u['rows']) and all(audit[r]['group']==group and audit[r]['sample']==sample for r in u['rows']),
                'source row group/sample mismatch')
    ma=keyed(marks['marks'],lambda m:(m['group'],m['sample']),'point for analysis unit')
    require(set(ma)==set(un),'missing or extra analysis unit in marks')
    point_ids=keyed(ma.values(),lambda m:m['id'],'point ID')
    circles=keyed(svg.findall(NS+'circle'),lambda e:e.get('id'),'SVG circle')
    require(set(circles)==set(point_ids),'different SVG circle and mark identities')
    scale=marks['scale']
    require(scale==plan.get('scale','linear') and scale in ('linear','log10'),'scale mismatch')
    check_text('audit-measure','text',measure+(' · log₁₀' if scale=='log10' else ' · 线性轴'))
    definition='样本最小值至最大值' if scale=='log10' else '均值 ± 1 个样本标准差，单一样本不画线'
    caption=f'{measure}。{scale} 轴。每个圆点表示一个组内样本，同横坐标点垂直错开。菱形为算术均值，线段为{definition}。不表示置信区间。'
    layout=plan.get('layout','wide')
    compact=layout=='single85'
    require(layout in ('wide','single85') and marks['layout']==layout,'layout mismatch')
    if compact:
        check_text('audit-symbols','text','圆点：分析单位　菱形：算术均值')
        check_text('audit-spread','text','线段：'+definition)
        require(all(d(t.get('font-size'))>=15 for t in svg.findall(NS+'text')),'undersized text')
    offset=marks['tick_offset']
    if offset:
        require(compact and scale=='linear' and plan.get('allow_offset') is True and Decimal(offset).is_finite(),'unauthorised offset')
        note='原值 = '+offset+' + 刻度值（'+unit+'）'
        check_text('audit-offset','text',note)
        caption+=note+'。'
    else: require('audit-offset' not in node_ids,'unexpected offset')
    require((out/'caption.txt').read_text(encoding='utf8').strip()==caption,'caption unit, scale or dispersion label differs from the case')
    trans=(lambda value:d(math.log10(value))) if scale=='log10' else d
    with localcontext() as ctx:
        ctx.prec=70
        lo,hi=map(d,marks['transformed_limits'])
        left,right=map(d,marks['pixel_limits'])
        require(lo<hi and left<right,'unordered axis endpoints')
        axis=node_ids.get('audit-axis')
        require(axis is not None and axis.tag==NS+'line','missing axis line')
        require(abs(d(axis.get('x1'))-left)<=PX_TOL and abs(d(axis.get('x2'))-right)<=PX_TOL,'axis pixel endpoints disagree with SVG')
        span,pxspan=hi-lo,right-left
        label_tol=span*TICK_PX_TOL/pxspan
        value_tol=span*PX_TOL/pxspan
        def inverse(x):
            return lo+(x-left)*span/pxspan
        labels=marks['tick_labels']
        require(len(labels)==len(marks['ticks']) and len(labels)>=2 and len(set(labels))==len(labels),'invalid ticks')
        require(len(labels)<=4 if compact else len(labels)==6,'unexpected tick count')
        if offset: require(min(abs(lo),abs(hi))>=10000*span,'offset on non-narrow axis')
        for i,(lab,tick) in enumerate(zip(labels,marks['ticks'])):
            line=node_ids.get(f'audit-tick-{i}')
            txt=node_ids.get(f'audit-label-{i}')
            require(line is not None and txt is not None and line.tag==NS+'line' and txt.tag==NS+'text' and txt.text==lab,'SVG tick label mismatch')
            x=d(line.get('x1'))
            slot=left+(pxspan*i)/(len(labels)-1)
            require(abs(x-slot)<=PX_TOL and abs(x-d(line.get('x2')))<=PX_TOL and abs(x-d(txt.get('x')))<=PX_TOL,'SVG tick displaced')
            expected=inverse(x)
            require(abs(trans(float(tick))-expected)<=label_tol and abs((Decimal(lab)+Decimal(offset) if offset else trans(float(lab)))-expected)<=label_tol,'SVG tick disagrees with recorded data axis')
        for key,u in un.items():
            m=ma[key]
            require(d(m['value'])==d(u['value']) and m['rows']==u['rows'] and m['unit']==unit,'mark value, unit or source rows diverge')
            c=circles[m['id']]
            expected_title=u['group']+' / '+u['sample']+' / '+str(u['value'])
            require(c.findtext(NS+'title')==expected_title,'circle title disagrees with analysis unit')
            x,y=d(c.get('cx')),d(c.get('cy'))
            require(abs(x-d(m['x']))<=PX_TOL and abs(y-d(m['y']))<=PX_TOL,'SVG point diverges from mark coordinates')
            require(abs(inverse(x)-trans(float(u['value'])))<=value_tol,'inverse position disagrees with analysis unit')
        def match(raw,want,label):
            require(abs(d(raw)-d(want))<=PX_TOL,'wrong '+label)
        def project(value):
            return float(left+(trans(value)-lo)*pxspan/span)
        def named(key,kind):
            node=node_ids.get(key)
            require(node is not None and node.tag==NS+kind,'missing or wrong '+key)
            return node
        y=89
        expected_ids=set()
        summary=json.loads((out/'summary.json').read_text(encoding='utf8'))
        require(len(summary)==len(plan['groups']),'wrong number of persisted summaries')
        for i,g in enumerate(plan['groups']):
            check_text(f'audit-group-{i}','text',g)
            subset=sorted((u for (group,_),u in un.items() if group==g),key=lambda u:(u['value'],u['sample']))
            check_text(f'audit-n-{i}','text','n = '+str(len(subset)))
            lanes=[]
            for u in subset:
                point=circles[ma[(g,u['sample'])]['id']]
                xx=float(point.get('cx'))
                lane=next((j for j,last in enumerate(lanes) if xx-last>=11),len(lanes))
                if lane==len(lanes): lanes.append(xx)
                else: lanes[lane]=xx
                match(point.get('cy'),y+14+lane*12,'point y lane')
            base=y+len(lanes)*12+26
            values=[u['value'] for u in subset]
            mu=statistics.mean(values)
            sd=statistics.stdev(values) if len(values)>1 else None
            spread=[min(values),max(values)] if scale=='log10' else [mu-sd,mu+sd] if sd is not None else None
            require(summary[i]==dict(group=g,n=len(values),mean=mu,sd=sd,segment=spread),'persisted summary does not match derived data')
            mid=f'mean-{i}'
            expected_ids.add(mid)
            vertices=[v.split(',') for v in named(mid,'polygon').get('points','').split()]
            require(len(vertices)==4 and all(len(v)==2 for v in vertices),'invalid summary diamond vertices')
            x=project(mu)
            for j,(point,(xx,yy)) in enumerate(zip(vertices,[(x-7,base),(x,base-7),(x+7,base),(x,base+7)])):
                match(point[0],xx,f'{mid} vertex {j} x')
                match(point[1],yy,f'{mid} vertex {j} y')
            if spread is not None:
                a,b=map(project,spread)
                for sid,coords in zip((f'span-{i}',f'cap-{i}-0',f'cap-{i}-1'),[(a,base,b,base),(a,base-5,a,base+5),(b,base-5,b,base+5)]):
                    expected_ids.add(sid)
                    seg=named(sid,'line')
                    for attr,want in zip(('x1','y1','x2','y2'),coords):match(seg.get(attr),want,sid+' '+attr)
            y=base+34
        require({i for i in node_ids if i.startswith(('mean-','span-','cap-'))}==expected_ids
                and len(svg.findall(NS+'polygon'))==len(plan['groups']),'wrong emitted summary elements')
        match(axis.get('y1'),y,'axis y')
        match(axis.get('y2'),y,'axis y')
        if compact:
            h=y+82+(25 if offset else 0)
            require(svg.get('viewBox')==f'0 0 432 {h}' and svg.get('width')=='85mm' and
                    svg.get('height')==f'{85*h/432:.6f}mm','invalid compact physical extent or aspect')
            if offset:
                match(node_ids['audit-offset'].get('x'),216,'offset x')
                match(node_ids['audit-offset'].get('y'),y+84,'offset y')
        return dict(status='pass', point_count=len(circles),axis_tick_count=len(labels),
                    summary_count=len(summary),unit=unit,method='persisted trace derivation and independent SVG inverse with layout checks',
                    pixel_tolerance=float(PX_TOL),visual_render_checked=False)
