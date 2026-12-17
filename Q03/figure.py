"""Horizontal dot plot with collision lanes, direct labels and back-references."""
import math, statistics as st
from xml.etree import ElementTree as ET
from source import dump, sample_sd
from inverse_audit import text_span
from unicodedata import east_asian_width


def width(s):
    return sum(1 if east_asian_width(c) in ('Na','H','N') else 2 for c in s)


def fit(text,available,preferred,minimum=15):
    for size in range(preferred,minimum-1,-1):
        if text_span(text,size)<=available: return size
    raise ValueError('use a concise verified label, unit or wider layout; never clip')


def compact_ticks(lo,hi,left,right,transform,xpos,allow_offset):
    # Keep coordinates and raw ticks in source units. Shorten only the annotation.
    from decimal import Decimal, localcontext
    span=hi-lo
    offset=''
    if allow_offset and transform=='linear' and min(abs(lo),abs(hi))/span>=1e4:
        # A shared round reference, not an independent reference per group.
        quantum=Decimal(1).scaleb(math.ceil(math.log10(span)))
        ref=Decimal(str(lo+span/2)).quantize(quantum)
        offset=format(ref,'f')
        if '.' in offset: offset=offset.rstrip('0').rstrip('.')
        if len(offset)>19: offset=str(ref.normalize())
    for count in (4,3,2):
        per=(right-left)/(count-1)
        ticks=[lo+span*(i/(count-1)) for i in range(count)]
        if transform=='log10':
            try: ticks=[10**v for v in ticks]
            except OverflowError as exc: raise ValueError('rescale log axis for representable ticks') from exc
            if not all(math.isfinite(v) and v>0 for v in ticks): raise ValueError('rescale log axis for representable ticks')
        with localcontext() as ctx:
            ctx.prec=70
            if offset:
                floor,ceil=Decimal.from_float(lo),Decimal.from_float(hi)
                step=(ceil-floor)/(count-1)
                expected=[floor+step*i for i in range(count)]
                reference=Decimal(offset)
                limit=(ceil-floor)*Decimal('0.099')/Decimal(right-left)
                if any(abs(Decimal.from_float(t)-v)>=limit for t,v in zip(ticks,expected)):
                    continue
                deltas=[v-reference for v in expected]
            for digits in range(2,18):
                labels=[format(t,f'.{digits}g') for t in (deltas if offset else ticks)]
                if len(set(labels))!=count: continue
                if offset:
                    labels=[format(v.normalize(),'g') if (v:=Decimal(lab)) else '0' for lab in labels]
                    if any(abs(Decimal(lab)+reference-v)>=limit for lab,v in zip(labels,expected)):
                        continue
                elif not all(abs(xpos(float(v))-(left+per*j))<.099 for j,v in enumerate(labels)):
                    continue
                # Leave an explicit gap between labels and at both canvas edges.
                if 10*max(map(len,labels))<=min(per-12,2*(432-right-6),2*(left-6)):
                    return ticks,labels,offset
    raise ValueError('adapt labels or unit to target width; only allow_offset on permitted narrow linear axes')


def choose_marks(plan,compact,groups,units,xpos,offset):
    """Largest permitted dots fitting an explicit single-column height budget."""
    if 'max_height_mm' not in plan: return 4.5,11,12
    from decimal import Decimal
    limit=plan['max_height_mm']
    if not compact or type(limit) not in (Decimal,int) or not 0<limit<=1000:
        raise ValueError('max_height_mm requires single85 and a positive number up to 1000 mm')
    tracks=[sorted(xpos(u['value']) for u in units if u['group']==g) for g in groups]
    for radius,dx,dy in ((4.5,11,12),(3,8,8),(2,5.5,6),(1.5,4,4)):
        h=171+(25 if offset else 0)
        for points in tracks:
            # Greedy lanes need exactly the peak occupancy over windows of width dx.
            k=peak=0
            for j,x in enumerate(points):
                while x-points[k]>=dx: k+=1
                peak=max(peak,j-k+1)
            h+=60+max(12,peak*dy)
        if Decimal(f'{85*h/432:.6f}')<=limit: return radius,dx,dy
    raise ValueError('height limit: facet or use disclosed density; never drop points or shrink labels')


def chart(out,p,units):
    from inverse_audit import distinct_groups
    group_names=p['groups']
    distinct_groups(group_names)
    transform=p.get('scale','linear')
    if transform not in ('linear','log10'): raise ValueError('scale must be linear or log10')
    if transform=='log10' and min(u['value'] for u in units)<=0:
        raise ValueError('nonpositive datum on a log axis')
    xform=math.log10 if transform=='log10' else float
    marks=[]
    left=max(170,30+max(width(g) for g in group_names)*10,32+max(text_span(g,17) for g in group_names))
    right=left+790
    layout=p.get('layout','wide')
    if layout not in ('wide','single85') or type(p.get('allow_offset',False)) is not bool:
        raise ValueError('layout: wide or single85; allow_offset must be boolean')
    compact=layout=='single85'
    if compact:
        left=max(94,26+max(width(g) for g in group_names)*10)
        if left>164: raise ValueError('use a concise verified group label or a wider layout')
        left=max(left,20+max(text_span(g,17) for g in group_names))
        if left>198: raise ValueError('use a concise verified group label or a wider layout')
        right=372
    groups=[]
    vals=[]
    for g in group_names:
        us=[u for u in units if u['group']==g]
        xs=[u['value'] for u in us]
        mu=st.mean(xs)
        sd=sample_sd(xs) if len(xs)>1 else None
        # On a log axis use the observed range, never clip a nonpositive SD endpoint.
        segment=(min(xs),max(xs)) if transform=='log10' else ((mu-sd,mu+sd) if sd is not None else None)
        groups.append(dict(group=g,n=len(xs),mean=mu,sd=sd,segment=segment))
        vals+=xs+list(segment or ())
    lo,hi=map(xform,(min(vals),max(vals)))
    pad=(hi-lo)*.075 if hi!=lo else max(abs(lo)*.05,.5)
    lo,hi=lo-pad,hi+pad
    if not math.isfinite(hi-lo) or lo>=hi: raise ValueError('rescale numeric range')
    def xpos(v): return left+(xform(v)-lo)/(hi-lo)*(right-left)
    svg=ET.Element('svg',xmlns='http://www.w3.org/2000/svg',font_family='Arial, sans-serif')
    def add(name,**attrs): return ET.SubElement(svg,name,{k.replace('_','-'):str(v) for k,v in attrs.items()})
    def label(x,y,t,size=16,color='#193753',anchor='start',**kw):
        add('text',x=x,y=y,fill=color,font_size=size,text_anchor=anchor,**kw).text=t
    def line(x1,y1,x2,y2,c='#ccdae2',w=1,**kw):
        add('line',x1=x1,x2=x2,y1=y1,y2=y2,stroke=c,stroke_width=w,**kw)
    svg.attrib['font-family']=svg.attrib.pop('font_family')
    measure=p.get('label',p['value'])+' ('+p['unit']+')'
    if width(measure)>75: raise ValueError('use a concise label and unit')
    title='按样本比较 '+measure
    definition='样本最小值至最大值' if transform=='log10' else '均值 ± 1 个样本标准差，单一样本不画线'
    ET.SubElement(svg,'title').text=title
    if compact:
        if width(measure)>29: raise ValueError('use a shorter verified label or a wider layout')
        label(14,25,title,fit(title,408,19),font_weight='bold',id='audit-title')
        label(14,52,'圆点：分析单位　菱形：算术均值',16,id='audit-symbols')
        label(14,75,'线段：'+definition,15,id='audit-spread')
    else:
        label(22,35,title,fit(title,right+36,21),font_weight='bold',id='audit-title')
        label(22,64,'圆点代表一个分析单位，菱形代表算术均值。横线代表'+definition+'。',15,id='audit-spread')
    offset=''
    if compact:
        ticks,labels,offset=compact_ticks(lo,hi,left,right,transform,xpos,p.get('allow_offset',False))
    radius,dx,dy=choose_marks(p,compact,group_names,units,xpos,offset)
    y=89
    summary_baselines=[]
    for i,r in enumerate(groups):
        g=r['group']
        us=sorted((u for u in units if u['group']==g),key=lambda u:(u['value'],u['sample']))
        lanes=[]
        for u in us:
            x=xpos(u['value'])
            j=next((j for j,v in enumerate(lanes) if x-v>=dx),len(lanes))
            if j==len(lanes): lanes.append(x)
            else: lanes[j]=x
            cy=y+14+j*dy
            id_='point-'+str(len(marks)+1)
            point=add('circle',id=id_,cx=x,cy=cy,r=radius,fill='#1a6397')
            ET.SubElement(point,'title').text=g+' / '+u['sample']+' / '+str(u['value'])
            marks.append(dict(id=id_,x=x,y=cy,**u))
        base=y+max(12,dy*len(lanes))+26
        summary_baselines.append(base)
        label(12 if compact else 22,y+19,g,17,font_weight='bold',id=f'audit-group-{i}')
        label(12 if compact else 22,y+41,'n = '+str(r['n']),16 if compact else 14,'#406078',id=f'audit-n-{i}')
        x=xpos(r['mean'])
        if r['segment'] is not None:
            a,b=map(xpos,r['segment'])
            line(a,base,b,base,'#993818',2.5,id='span-'+str(i))
            for j,xx in enumerate([a,b]): line(xx,base-5,xx,base+5,'#993818',2,id=f'cap-{i}-{j}')
        add('polygon',points=f'{x-7},{base} {x},{base-7} {x+7},{base} {x},{base+7}',fill='#993818',id='mean-'+str(i))
        y=base+20
        line(22,y,right,y)
        y+=14
    line(left,y,right,y,'#193753',1.5,id='audit-axis')
    if not compact:
        ticks=[lo+(hi-lo)*k/5 for k in range(6)]
        if transform=='log10':
            try:
                ticks=[10**t for t in ticks]
            except OverflowError as exc:
                raise ValueError('rescale log axis for representable tick values') from exc
            if any(not math.isfinite(t) or t<=0 for t in ticks):
                raise ValueError('rescale log axis for representable tick values')
        for digits in range(6,18):
            labels=[format(t,f'.{digits}g') for t in ticks]
            if len(set(labels))==6 and all(abs(xpos(float(v))-(left+(right-left)*j/5))<.1 for j,v in enumerate(labels)):
                break
        else:
            raise ValueError('rescale for distinct, accurate axis labels')
        if max(map(width,labels))>17: raise ValueError('rescale for readable tick labels')
    for k,t in enumerate(labels):
        x=left+(right-left)*k/(len(labels)-1)
        line(x,y,x,y+6,'#193753',id=f'audit-tick-{k}')
        label(x,y+26,t,16 if compact else 14,anchor='middle',id=f'audit-label-{k}')
    axis_text=measure+(' · log₁₀' if transform=='log10' else ' · 线性轴')
    label(216 if compact else (left+right)/2,y+59,axis_text,fit(axis_text,404 if compact else 922,16),anchor='middle',id='audit-measure')
    offset_note=''
    if offset:
        offset_note='原值 = '+offset+' + 刻度值（'+p['unit']+'）'
        if width(offset_note)>47: raise ValueError('offset note too long for target width')
        label(216,y+84,offset_note,fit(offset_note,404,16),anchor='middle',font_weight='bold',id='audit-offset')
    w,h=(432 if compact else right+80),y+82+(25 if offset else 0)
    svg.attrib.update(width='85mm' if compact else str(w),height=f'{85*h/w:.6f}mm' if compact else str(h),viewBox=f'0 0 {w} {h}')
    ET.ElementTree(svg).write(out/'figure.svg',encoding='utf-8',xml_declaration=True)
    doc=ET.parse(out/'figure.svg').getroot()
    ns='{http://www.w3.org/2000/svg}'
    circles=doc.findall(ns+'circle')
    points={e.get('id'):e for e in circles}
    if len(circles)!=len(points) or set(points)!={m['id'] for m in marks}:
        raise ArithmeticError('missing, extra, or duplicate point ID')
    for m in marks:
        node=points[m['id']]
        expected_title=m['group']+' / '+m['sample']+' / '+str(m['value'])
        if node.findtext(ns+'title')!=expected_title:
            raise ArithmeticError('point evidence mismatch: '+m['id'])
        for attr,expected in (('cx',xpos(m['value'])),('cy',m['y'])):
            observed=float(node.attrib[attr])
            if not math.isfinite(observed) or not math.isclose(observed,expected,rel_tol=0,abs_tol=1e-6):
                raise ArithmeticError('point coordinate round-trip failed: '+m['id']+' '+attr)
    def check_summary_coord(raw, expected, label):
        actual=float(raw)
        if not math.isfinite(actual) or not math.isclose(actual,expected,rel_tol=0,abs_tol=1e-6):
            raise ArithmeticError('summary coordinate round-trip failed: '+label)
    for i,(row,base) in enumerate(zip(groups,summary_baselines)):
        mid=f'mean-{i}'
        dots=doc.findall(f".//{ns}polygon[@id='{mid}']")
        if len(dots)!=1: raise ArithmeticError('missing or duplicate '+mid)
        vertices=[v.split(',') for v in dots[0].attrib['points'].split()]
        if len(vertices)!=4 or any(len(v)!=2 for v in vertices):
            raise ArithmeticError('invalid diamond '+mid)
        x=xpos(row['mean'])
        for (gx,gy),(wx,wy) in zip(vertices,[(x-7,base),(x,base-7),(x+7,base),(x,base+7)]):
            check_summary_coord(gx,wx,mid+' x')
            check_summary_coord(gy,wy,mid+' y')
        expected_segments=[]
        if row['segment'] is not None:
            a,b=map(xpos,row['segment'])
            expected_segments=[(a,base,b,base),(a,base-5,a,base+5),(b,base-5,b,base+5)]
        for j,sid in enumerate((f'span-{i}',f'cap-{i}-0',f'cap-{i}-1')):
            lines=doc.findall(f".//{ns}line[@id='{sid}']")
            if len(lines)!=int(bool(expected_segments)):
                raise ArithmeticError('missing, duplicate or unexpected '+sid)
            if lines:
                for attr,want in zip(('x1','y1','x2','y2'),expected_segments[j]):
                    check_summary_coord(lines[0].attrib[attr],want,sid+' '+attr)
    if len(points)!=len(units): raise ValueError('lost points')
    dump(out/'marks.json',dict(marks=marks,scale=transform,transformed_limits=[lo,hi],pixel_limits=[left,right],ticks=ticks,tick_labels=labels,measure=measure,layout=layout,tick_offset=offset))
    dump(out/'summary.json',groups)
    caption=f'{measure}。{transform} 轴。每个圆点表示一个组内样本，圆点纵向仅为避让，不表示数值。菱形为算术均值，线段为{definition}。不表示置信区间。'
    if offset: caption+=offset_note+'。'
    (out/'caption.txt').write_text(caption+'\n',encoding='utf8')
    return groups,caption
