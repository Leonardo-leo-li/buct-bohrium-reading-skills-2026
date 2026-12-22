"""Read back persisted sources and reverse their SVG axis without the plotter."""
from collections import Counter,defaultdict
import ast,statistics
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
import json, math
from xml.etree import ElementTree as ET

NS='{http://www.w3.org/2000/svg}'
PX_TOL=Decimal('0.000001')
TICK_PX_TOL=Decimal('0.1')

def text_span(text,size):
    """Conservative advance estimate in SVG units, not a substitute for rendering."""
    if not text or text!=' '.join(text.split()):
        raise ValueError('resolve ambiguous display whitespace before plotting')
    def em(c):
        if c in 'W@' or not c.isascii(): return 1.06
        if c in 'Mm%': return .92
        if c in 'wGOQ': return .82
        if c in " ijlI!.,:;()-/[]|": return .40
        if c.isupper() or c=='&': return .76
        if c.isdigit(): return .58
        return .65
    return math.ceil(size*sum(map(em,text)))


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

def review_decimal(text):
    "Interpret plain decimal independently of the upstream regex and float parser."
    token=text.strip().lower()
    if len(token)>128:
        raise ValueError('numeric token too long')
    body=token[1:] if token[:1] in ('+','-') else token
    if body in ('nan','inf','infinity'):
        return None
    mantissa, exp_marker, exponent=body.partition('e')
    if exp_marker:
        if exponent[:1] in ('+','-'):
            exponent=exponent[1:]
        if not exponent or not set(exponent)<=set('0123456789'):
            raise ValueError('non-ASCII exponent')
    digit_text=mantissa.replace('.','')
    if not digit_text or mantissa.count('.')>1 or not set(digit_text)<=set('0123456789'):
        raise ValueError('non-ASCII decimal')
    number=Decimal(token)
    if number!=0 and abs(number.as_tuple().exponent)>400:
        raise ValueError('unsupported decimal scale')
    return number


def numeric_codes(codes):
    "Return independently parsed exact decimals, with no float conversion."
    result=[]
    for item in codes:
        try:
            number=review_decimal(item)
        except (ValueError,InvalidOperation):
            continue
        if number is not None:
            result.append(number)
    return result


def row_classification(raw,codes,parsed_codes,plan):
    kind=type(raw)
    if raw is None or (kind is str and raw.strip() in codes):
        return 'missing',None
    try:
        if kind is int:
            value=Decimal(raw)
            if value in parsed_codes:
                return 'missing',None
        elif kind is float:
            if not math.isfinite(raw):
                return 'nonfinite',None
            value=Decimal.from_float(raw)
            if any(num==value or num==Decimal(repr(raw)) for num in parsed_codes):
                return 'missing',None
        elif kind is str:
            value=review_decimal(raw)
            if value is None:
                return 'nonfinite',None
        else:
            return 'invalid',None
    except (ValueError,InvalidOperation):
        return 'invalid',None
    for name in ('min','max'):
        if name not in plan:
            continue
        bound=plan[name]
        threshold=(Decimal.from_float(float(bound)) if kind is float and type(bound) in (float,Decimal)
                   else Decimal(str(bound)))
        if (name=='min' and value<threshold) or (name=='max' and value>threshold):
            return 'out_of_range',None
    return 'keep',value


def read_artifact(path, exact_decimal=False):
    def pairs(items):
        obj=dict(items)
        require(len(obj)==len(items),'duplicate JSON artifact key')
        return obj
    def constant(_):
        require(False,'nonstandard JSON artifact constant')
    def finite_float(token):
        approx=float(token)
        require(math.isfinite(approx) and (approx!=0 or Decimal(token)==0),
                'JSON artifact number outside binary64 range')
        return Decimal(token) if exact_decimal else approx
    return json.loads(path.read_text(encoding='utf8'),object_pairs_hook=pairs,
                      parse_constant=constant,parse_float=finite_float)


def checked_sd(values):
    """Recompute with exact raw moments, independent of the writer."""
    xs=[Fraction(x) for x in values]
    n=len(xs)
    var=(n*sum(x*x for x in xs)-sum(xs)**2)/(n*(n-1))
    with localcontext() as ctx:
        ctx.prec=90
        return float((Decimal(var.numerator)/Decimal(var.denominator)).sqrt())


def verify_source_identities(db,plan,trace=None,meta=None):
    """Independent SQL storage-class check; never import source or the plotter."""
    def quote(name):
        return '"'+name.replace('"','""')+'"'
    def project(table,columns):
        sql='SELECT '+', '.join(x for c in map(quote,columns) for x in (c,'typeof('+c+')'))
        for row in db.execute(sql+' FROM '+quote(table)):
            yield list(zip(row[1::2],row[0::2]))
    def collect(kind_value,types,name):
        kind,value=kind_value
        require(kind in ('integer','text') and (kind=='integer' or value.strip()),
                'invalid SQLite identity '+name)
        types[name].add(kind)
        require(len(types[name])==1,'mixed SQLite identity storage for '+name)
        return kind_value
    storage=defaultdict(set)
    lookup=plan.get('lookup')
    dim={}
    if lookup is not None:
        for pk,g in project(lookup['table'],[lookup['key'],plan['group']]):
            pk=collect(pk,storage,'dimension_pk')
            require(pk not in dim,'duplicate dimension identity')
            dim[pk]=collect(g,storage,'group')
    link_col=plan['group'] if lookup is None else lookup['fk']
    identifiers={}
    used=set()
    for rid,sid,link in project(plan['table'],[plan['row'],plan['sample'],link_col]):
        rk=collect(rid,storage,'row')
        sk=collect(sid,storage,'sample')
        require(rk not in identifiers,'duplicate observation identity')
        if lookup is None:
            gk=collect(link,storage,'group')
            foreign=None
        else:
            foreign=collect(link,storage,'lookup_key')
            require(not storage['dimension_pk'] or storage['dimension_pk']==storage['lookup_key'],
                    'SQLite identity storage mismatch between dimension_pk and lookup_key')
            require(foreign in dim,'unmatched foreign key in source projection')
            gk=dim[foreign]
            used.add(foreign)
        identifiers[rk]=(sk,gk,foreign)
    materialized={}
    for rid,(sid,g,fk) in identifiers.items():
        names={'row':rid,'sample':sid,'group':g}
        if fk is not None: names['lookup_key']=fk
        types={k:v[0].upper() for k,v in names.items()}
        token={k:str(v[1]) for k,v in names.items()}
        require(token['row'] not in materialized,'SQLite row identity display collision')
        materialized[token['row']]=(token['sample'],token['group'],token.get('lookup_key'),types)
    domains={k:next(iter(v)).upper() for k,v in storage.items() if v}
    if trace is not None:
        recorded=keyed(trace,lambda row:row['row'],'source row')
        require(set(recorded)==set(materialized),'audit identity coverage does not match SQLite')
        for row,(subject,group,fk,kinds) in materialized.items():
            r=recorded[row]
            require((r['sample'],r['group'],r['lookup_key'],r['key_storage'])==(subject,group,fk,kinds),
                    'audit identity or storage mismatch against SQLite')
    if meta is not None:
        require(meta['key_storage']==domains and meta['dimension_rows']==len(dim) and
                meta['matched_keys']==len(used) and meta['records']==len(identifiers),
                'stored SQLite key domain or coverage differs from source projection')
    return domains


def verify_saved_identities(trace,plan,meta):
    """Recheck persisted key domain evidence before reconstructing sample groups."""
    has_lookup=plan.get('lookup') is not None
    fields={'row','sample','group'}|({'lookup_key'} if has_lookup else set())
    domains={}
    foreign_groups={}
    for r in trace:
        types=r.get('key_storage')
        require(isinstance(types,dict) and set(types)==fields,'missing or unexpected stored identity types')
        for col in fields:
            value,kind=r[col],types[col]
            require(type(value) is str and bool(value.strip()) and kind in ('INTEGER','TEXT'),
                    'invalid persisted SQLite identity '+col)
            if kind=='INTEGER':
                require(len(value)<=20 and value.lstrip('-').isdigit(),'invalid persisted INTEGER identity '+col)
                number=int(value)
                require(str(number)==value and -(2**63)<=number<2**63,'noncanonical persisted INTEGER identity '+col)
            require(domains.setdefault(col,kind)==kind,'mixed persisted SQLite identity storage for '+col)
        if has_lookup:
            fk,g=r['lookup_key'],r['group']
            require(foreign_groups.setdefault(fk,g)==g,'foreign key maps to multiple groups in trace')
        else:
            require(r['lookup_key'] is None,'no-lookup source carries a foreign key')
    if has_lookup: domains['dimension_pk']=domains['lookup_key']
    require(meta['key_storage']==domains,'persisted identity domains differ from source record')
    require(type(meta['records']) is int and meta['records']==len(trace) and
            type(meta['matched_keys']) is int and meta['matched_keys']==len(foreign_groups) and
            type(meta['dimension_rows']) is int and meta['dimension_rows']>=len(foreign_groups) and
            (has_lookup or meta['dimension_rows']==0),'persisted key coverage differs')


def derive_units(trace,plan):
    unit=plan.get('unit')
    require(isinstance(unit,str) and bool(unit) and unit==unit.strip(),'missing or ambiguous declared unit')
    require(all(type(plan[k]) in (int,float,Decimal) and (type(plan[k]) is int or math.isfinite(plan[k])) for k in ('min','max') if k in plan) and plan.get('min',-math.inf)<=plan.get('max',math.inf),'invalid numeric bounds')
    row_units='unit_col' in plan
    groups=plan['groups']
    require(isinstance(groups,list) and all(isinstance(g,str) and g for g in groups)
            and len(set(groups))==len(groups),'invalid ordered group list')
    require(set(groups)=={r['group'] for r in trace},'trace group set mismatch')
    codes=plan.get('missing',[''])
    require(isinstance(codes,list) and all(type(c) is str for c in codes),'invalid missing codes')
    parsed_codes=numeric_codes(codes)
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
        status,value=row_classification(raw,codes,parsed_codes,plan)
        require(r['status']==status,'row disposition does not match its original value')
        if status=='keep':
            coordinate_basis=Decimal(repr(raw)) if type(raw) is float else value
            keep[(r['group'],r['sample'])].append((r['row'],value,coordinate_basis))
    policy=plan.get('replicates','reject')
    require(policy in ('mean','reject'),'invalid replicate policy')
    require({g for g,_ in keep}==set(groups),'empty retained group')
    require(policy=='mean' or all(len(v)==1 for v in keep.values()),'unapproved replicate aggregation')
    verified={}
    raw_at_pixel=defaultdict(set)
    per_group=defaultdict(list)
    def average(values):
        return sum(values,Fraction(0))/len(values)
    for k, entries in keep.items():
        exact=average([Fraction(*x.as_integer_ratio()) for _,x,_ in entries])
        coordinate_basis=average([Fraction(*d.as_integer_ratio()) for _,_,d in entries])
        try:
            display=float(exact)
        except OverflowError as exc:
            raise ArithmeticError('persisted SVG inverse audit: source unit outside plotting resolution') from exc
        require(math.isfinite(display) and (display!=0 or exact==0),'source unit outside plotting resolution')
        raw_at_pixel[display].add((exact,coordinate_basis))
        per_group[k[0]].append((exact,coordinate_basis,display))
        verified[k]=([i for i,_,_ in entries],display)
    def resolved(bins):
        for values in bins.values():
            columns=tuple(map(set,zip(*values)))
            if min(map(len,columns))>1:
                return False
        return True
    require(resolved(raw_at_pixel),'rescale: distinct sample values collapse at plotting precision')
    means_by_numeric_coordinate=defaultdict(set)
    for entries in per_group.values():
        group_exact=average([x for x,_,_ in entries])
        group_intended=average([d for _,d,_ in entries])
        plotted=[x for _,_,x in entries]
        group_shown=float(average([Fraction.from_float(x) for x in plotted]))
        means_by_numeric_coordinate[group_shown].add((group_exact,group_intended))
        if max(plotted)>min(plotted):
            try:
                sd=checked_sd(plotted)
            except (OverflowError,AssertionError) as exc:
                raise ArithmeticError('persisted SVG inverse audit: rescale: nonzero deviation falls outside plotting precision') from exc
            require(math.isfinite(sd) and sd>0,
                    'rescale: nonzero deviation falls outside plotting precision')
            if plan.get('scale','linear')=='linear':
                require(group_shown-sd<group_shown<group_shown+sd,
                        'rescale: nonzero deviation collapses in linear display')
    require(resolved(means_by_numeric_coordinate),
            'rescale: distinct group means collapse at plotting precision')
    return unit,verified

def distinct_groups(groups):
    # Preserve original IDs; do not silently merge indistinguishable labels.
    import unicodedata as ud
    keys=[]
    for name in groups:
        plain=''.join(c for c in name if ud.category(c)!='Cf' and not 0xfe00<=ord(c)<=0xfe0f)
        keys.append(ud.normalize('NFC',plain).strip())
    require(all(keys) and len(set(keys))==len(groups),
            'ambiguous display labels; resolve from the dictionary, do not merge samples')


def readback(out):
    marks=read_artifact(out/'marks.json')
    units=read_artifact(out/'units.json')
    trace=read_artifact(out/'audit.json')
    plan=read_artifact(out/'plan.json',exact_decimal=True)
    require(isinstance(plan,dict),'plan must be a JSON object')
    distinct_groups(plan['groups'])
    svg=ET.parse(out/'figure.svg').getroot()
    # This auditor accepts only the plotter's flat SVG, not externally styled variants.
    for el in svg.iter():
        require(el.tag in {NS+k for k in ('svg','title','circle','line','polygon','text')}
                and not set(el.attrib).intersection(('transform','style','display','visibility','opacity','filter','mask','clip-path','fill-opacity','stroke-opacity','dx','dy','rotate','textLength','letter-spacing')),
                'unverified SVG element, positioning or visibility override')
    node_ids=keyed((e for e in svg.iter() if e.get('id')),lambda e:e.get('id'),'SVG ID')
    un=keyed(units,lambda u:(u['group'],u['sample']),'analysis unit')
    audit=keyed(trace,lambda r:r['row'],'source row')
    verify_saved_identities(trace,plan,read_artifact(out/'source.json'))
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
    caption=f'{measure}。{scale} 轴。每个圆点表示一个组内样本，圆点纵向仅为避让，不表示数值。菱形为算术均值，线段为{definition}。不表示置信区间。'
    layout=plan.get('layout','wide')
    compact=layout=='single85'
    require(layout in ('wide','single85') and marks['layout']==layout,'layout mismatch')
    r,dx,dy=4.5,11,12
    if 'max_height_mm' in plan:
        cap=plan['max_height_mm']
        require(compact and type(cap) in (int,Decimal) and 0<cap<=1000 and svg.get('height','').endswith('mm') and
                Decimal(svg.get('height')[:-2])<=cap,'single-column height bound violated')
        r=d(next(iter(circles.values())).get('r'))
        profiles={4.5:(11,12),3:(8,8),2:(5.5,6),1.5:(4,4)}
        require(r in profiles,'unknown marker size')
        dx,dy=profiles[r]
    for c in circles.values():
        require(d(c.get('r'))==r and c.get('fill')=='#1a6397','missing or altered point ink')
    for c in svg.findall(NS+'polygon'):
        require(c.get('fill')=='#993818','missing or altered mean ink')
    ids={'audit-title','audit-measure','audit-spread'}
    if compact: ids.add('audit-symbols')
    if marks.get('tick_offset'): ids.add('audit-offset')
    ids.update(f'audit-label-{i}' for i in range(len(marks['ticks'])))
    for i in range(len(plan['groups'])): ids.update((f'audit-group-{i}',f'audit-n-{i}'))
    require({e.get('id') for e in svg.findall(NS+'text')}==ids,'extra or missing text')
    for t in svg.findall(NS+'text'):
        ink='#406078' if t.get('id').startswith('audit-n-') else '#193753'
        require(t.get('fill')==ink and not len(t),'wrong label ink or nested content')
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
            baseline=d(axis.get('y1'))
            require(d(line.get('y1'))==baseline and d(line.get('y2'))==baseline+6
                    and d(txt.get('y'))==baseline+26 and txt.get('text-anchor')=='middle','tick or label on wrong baseline')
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
        canvas=432 if compact else float(right)+80
        def position(key,x,y,fontsize,anchor='start',bound=None):
            node=named(key,'text')
            match(node.get('x'),x,key+' x')
            match(node.get('y'),y,key+' y')
            size=int(node.get('font-size'))
            require(size in fontsize and node.get('text-anchor')==anchor,'unexpected type or alignment: '+key)
            span=text_span(node.text,size)
            margin=min(x,canvas-x)*2 if anchor=='middle' else canvas-x
            require(span+6<=margin and (bound is None or x+span+6<=bound),'insufficient label clearance: '+key)
        position('audit-title',14 if compact else 22,25 if compact else 35,range(15,20 if compact else 22))
        if compact:
            for key,yy,size in [('audit-symbols',52,16),('audit-spread',75,15)]:
                note=named(key,'text')
                match(note.get('x'),14,key+' x')
                match(note.get('y'),yy,key+' y')
                require(note.get('text-anchor')=='start' and int(note.get('font-size'))==size,'unexpected legend styling')
        else:
            check_text('audit-spread','text','圆点代表一个分析单位，菱形代表算术均值。横线代表'+definition+'。')
            position('audit-spread',22,64,[15])
        previous=0
        for i,lab in enumerate(labels):
            location=float(left+pxspan*i/(len(labels)-1))
            size=16 if compact else 14
            position(f'audit-label-{i}',location,int(baseline)+26,[size],'middle')
            radius=text_span(lab,size)/2
            require(location-radius>=previous+4,'crowded tick labels')
            previous=location+radius
        y=89
        expected_ids=set()
        dividers=iter([e for e in svg.findall(NS+'line') if e.get('id') is None])
        summary=read_artifact(out/'summary.json')
        require(len(summary)==len(plan['groups']),'wrong number of persisted summaries')
        for i,g in enumerate(plan['groups']):
            check_text(f'audit-group-{i}','text',g)
            subset=sorted((u for (group,_),u in un.items() if group==g),key=lambda u:(u['value'],u['sample']))
            check_text(f'audit-n-{i}','text','n = '+str(len(subset)))
            position(f'audit-group-{i}',12 if compact else 22,y+19,[17],bound=float(left))
            position(f'audit-n-{i}',12 if compact else 22,y+41,[16 if compact else 14],bound=float(left))
            lanes=[]
            for u in subset:
                point=circles[ma[(g,u['sample'])]['id']]
                xx=float(point.get('cx'))
                lane=next((j for j,last in enumerate(lanes) if xx-last>=dx),len(lanes))
                if lane==len(lanes): lanes.append(xx)
                else: lanes[lane]=xx
                match(point.get('cy'),y+14+lane*dy,'point y lane')
            base=y+max(12,len(lanes)*dy)+26
            values=[u['value'] for u in subset]
            mu=statistics.mean(values)
            sd=checked_sd(values) if len(values)>1 else None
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
            rule=next(dividers,None)
            require(rule is not None and rule.get('stroke')=='#ccdae2' and d(rule.get('stroke-width'))==1,
                    'missing or changed divider')
            for attr,want in zip(('x1','y1','x2','y2'),(22,base+20,right,base+20)):
                match(rule.get(attr),want,'divider '+attr)
            y=base+34
        require(next(dividers,None) is None,'unregistered divider')
        guides={f'audit-tick-{i}' for i in range(len(labels))}|{'audit-axis'}
        strokes=guides|{k for k in expected_ids if not k.startswith('mean-')}
        require({e.get('id') for e in svg.findall(NS+'line') if e.get('id') is not None}==strokes,'unexpected line')
        for key in strokes:
            node=named(key,'line')
            ink='#193753' if key in guides else '#993818'
            weight=(1.5 if key=='audit-axis' else 1) if key in guides else (2.5 if key.startswith('span-') else 2)
            require(node.get('stroke')==ink and d(node.get('stroke-width'))==weight,'altered stroke: '+key)
        require({i for i in node_ids if i.startswith(('mean-','span-','cap-'))}==expected_ids
                and len(svg.findall(NS+'polygon'))==len(plan['groups']),'wrong emitted summary elements')
        match(axis.get('y1'),y,'axis y')
        match(axis.get('y2'),y,'axis y')
        position('audit-measure',216 if compact else float((left+right)/2),y+59,[15,16],'middle')
        if not compact:
            require(svg.get('viewBox')==f'0 0 {int(canvas)} {y+82}' and svg.get('width')==str(int(canvas)) and svg.get('height')==str(y+82),'invalid wide extent or aspect')
        if compact:
            h=y+82+(25 if offset else 0)
            require(svg.get('viewBox')==f'0 0 432 {h}' and svg.get('width')=='85mm' and
                    svg.get('height')==f'{85*h/432:.6f}mm','invalid compact physical extent or aspect')
            if offset:
                position('audit-offset',216,y+84,[15,16],'middle')
        return dict(status='pass', point_count=len(circles),axis_tick_count=len(labels),
                    summary_count=len(summary),unit=unit,method='persisted trace derivation and independent SVG inverse with layout checks',
                    pixel_tolerance=float(PX_TOL),visual_render_checked=False)
