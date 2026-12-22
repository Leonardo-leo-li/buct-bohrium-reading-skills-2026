"""Horizontal dot plot with collision lanes, direct labels and back-references."""
import math
from xml.etree import ElementTree as ET
from source import dump,exact_unit,finite_display
from fractions import Fraction
from unicodedata import east_asian_width


def width(s):
    return sum(1 if east_asian_width(c) in ('Na','H','N') else 2 for c in s)


def chart(out,p,units,empty_reasons,profiles):
    group_names=p['groups']
    transform=p.get('scale','linear')
    if transform not in ('linear','log10'): raise ValueError('scale must be linear or log10')
    if transform=='log10' and min(exact_unit(u) for u in units)<=0:
        raise ValueError('nonpositive datum on a log axis')
    xform=math.log10 if transform=='log10' else Fraction
    marks=[]
    left=max(170,30+max(width(g) for g in group_names)*10)
    right=left+790
    groups=[]
    exact_summary=[]
    vals=[]
    if group_names!=[d['group'] for d in profiles]:
        raise ValueError('statistics groups do not match the plan')
    for g,d in zip(group_names,profiles):
        us=[u for u in units if u['group']==g]
        xs=[exact_unit(u) for u in us]
        if d['n']!=len(xs):
            raise ValueError('distribution sample count mismatch')
        if not xs:
            groups.append(dict(group=g,n=0,mean=None,mean_exact=None,sd=None,
                               segment=None,status=empty_reasons[g]))
            exact_summary.append((None,None))
            continue
        mu=Fraction(d['mean_exact'])
        sd=Fraction(d['sd_ratio']) if d['sd_ratio'] is not None else None
        # On a log axis use the observed range, never clip a nonpositive SD endpoint.
        segment=(min(xs),max(xs)) if transform=='log10' else ((mu-sd,mu+sd) if sd is not None else None)
        groups.append(dict(group=g,n=len(xs),mean=finite_display(mu),mean_exact=str(mu),
                           sd=finite_display(sd) if sd is not None else None,
                           segment=[finite_display(v) for v in segment] if segment is not None else None))
        exact_summary.append((mu,segment))
        vals+=xs+list(segment or ())
    lo,hi=map(xform,(min(vals),max(vals)))
    if transform=='linear':
        pad=(hi-lo)*Fraction(3,40) if hi!=lo else max(abs(lo)/20,Fraction(1,2))
    else:
        pad=(hi-lo)*.075 if hi!=lo else max(abs(lo)*.05,.5)
    lo,hi=lo-pad,hi+pad
    if lo>=hi or (transform=='log10' and not math.isfinite(hi-lo)):
        raise ValueError('rescale numeric range')
    def xpos(v): return left+float((xform(v)-lo)/(hi-lo))*(right-left)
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
    label(22,35,title,21,font_weight='bold')
    label(22,64,'圆点代表一个分析单位，菱形代表算术均值。横线代表'+definition+'。',15)
    y=89
    summary_baselines=[]
    for i,r in enumerate(groups):
        g=r['group']
        us=sorted((u for u in units if u['group']==g),key=lambda u:(exact_unit(u),u['sample']))
        lanes=[]
        for u in us:
            x=xpos(exact_unit(u))
            j=next((j for j,v in enumerate(lanes) if x-v>=11),len(lanes))
            if j==len(lanes): lanes.append(x)
            else: lanes[j]=x
            cy=y+14+j*12
            id_='point-'+str(len(marks)+1)
            point=add('circle',id=id_,cx=x,cy=cy,r=4.5,fill='#1a6397')
            ET.SubElement(point,'title').text=g+' / '+u['sample']+' / '+str(exact_unit(u))
            marks.append(dict(id=id_,x=x,y=cy,**u))
        base=y+12*len(lanes)+26
        summary_baselines.append(base)
        label(22,y+19,g,17,font_weight='bold')
        label(22,y+41,'n = '+str(r['n']),14,'#406078')
        mu,segment=exact_summary[i]
        if mu is None:
            reason={'no_source_rows':'无源记录','all_rows_excluded':'原始记录均被排除'}[r['status']]
            label(left,y+28,reason+'；无均值或区间。',15,'#406078',id=f'group-empty-{i}')
        if segment is not None:
            a,b=map(xpos,segment)
            line(a,base,b,base,'#993818',2.5,id='span-'+str(i))
            for j,xx in enumerate([a,b]): line(xx,base-5,xx,base+5,'#993818',2,id=f'cap-{i}-{j}')
        if mu is not None:
            x=xpos(mu)
            add('polygon',points=f'{x-7},{base} {x},{base-7} {x+7},{base} {x},{base+7}',fill='#993818',id='mean-'+str(i))
        y=base+20
        line(22,y,right,y)
        y+=14
    line(left,y,right,y,'#193753',1.5)
    ticks=[lo+(hi-lo)*k/5 for k in range(6)]
    if transform=='log10':
        try:
            ticks=[10**t for t in ticks]
        except OverflowError as exc:
            raise ValueError('rescale log axis for representable tick values') from exc
        if any(not math.isfinite(t) or t<=0 for t in ticks):
            raise ValueError('rescale log axis for representable tick values')
    def tick_text(values, offset=0):
        # A finite range may need an explicit labeled offset to separate adjacent ticks.
        for digits in range(6,18):
            labels=[format(float(v),f'.{digits}g') for v in values]
            if max(map(width,labels))>17 or len(set(labels))!=6:
                continue
            read=Fraction if transform=='linear' else float
            if all(abs(xpos(read(v)+offset)-(left+(right-left)*j/5))<.1 for j,v in enumerate(labels)):
                return labels
        return None
    offset=Fraction(0)
    offset_text=''
    try:
        labels=tick_text(ticks)
        if labels is None and transform=='linear':
            from decimal import Decimal,localcontext
            spread=finite_display(hi-lo)
            step=Fraction(10)**math.floor(math.log10(spread))
            offset=step*((lo+hi)//(2*step))
            if offset:
                with localcontext() as ctx:
                    ctx.prec=max(len(str(abs(offset.numerator))),len(str(offset.denominator)))+20
                    offset_name=str(Decimal(offset.numerator)/Decimal(offset.denominator))
                if width(offset_name)>42:
                    raise ValueError('rescale numeric offset for readable labels')
                offset_text='轴标签为原值减 '+offset_name+'；加回该数得到原单位。'
                labels=tick_text([t-offset for t in ticks],offset)
    except OverflowError as exc:
        raise ValueError('rescale numeric range for representable ticks') from exc
    if labels is None:
        raise ValueError('rescale for distinct, accurate axis labels')
    for k,t in enumerate(labels):
        x=left+(right-left)*k/5
        line(x,y,x,y+6,'#193753')
        label(x,y+26,t,14,anchor='middle')
    label((left+right)/2,y+59,measure+(' · log₁₀' if transform=='log10' else ' · 线性轴'),16,anchor='middle')
    if offset_text: label((left+right)/2,y+83,offset_text,14,anchor='middle')
    w,h=right+80,y+82+(24 if offset_text else 0)
    svg.attrib.update(width=str(w),height=str(h),viewBox=f'0 0 {w} {h}')
    ET.ElementTree(svg).write(out/'figure.svg',encoding='utf-8',xml_declaration=True)
    doc=ET.parse(out/'figure.svg').getroot()
    ns='{http://www.w3.org/2000/svg}'
    circles=doc.findall(ns+'circle')
    points={e.get('id'):e for e in circles}
    if len(circles)!=len(points) or set(points)!={m['id'] for m in marks}:
        raise ArithmeticError('missing, extra, or duplicate point ID')
    for m in marks:
        node=points[m['id']]
        expected_title=m['group']+' / '+m['sample']+' / '+str(exact_unit(m))
        if node.findtext(ns+'title')!=expected_title:
            raise ArithmeticError('point evidence mismatch: '+m['id'])
        for attr,expected in (('cx',xpos(exact_unit(m))),('cy',m['y'])):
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
        mu,segment=exact_summary[i]
        notices=doc.findall(f".//{ns}text[@id='group-empty-{i}']")
        if len(dots)!=int(mu is not None) or len(notices)!=int(mu is None):
            raise ArithmeticError('missing, duplicate or unexpected group glyph: '+mid)
        if mu is not None:
            vertices=[v.split(',') for v in dots[0].attrib['points'].split()]
            if len(vertices)!=4 or any(len(v)!=2 for v in vertices):
                raise ArithmeticError('invalid diamond '+mid)
            x=xpos(mu)
            for (gx,gy),(wx,wy) in zip(vertices,[(x-7,base),(x,base-7),(x+7,base),(x,base+7)]):
                check_summary_coord(gx,wx,mid+' x')
                check_summary_coord(gy,wy,mid+' y')
        expected_segments=[]
        if segment is not None:
            a,b=map(xpos,segment)
            expected_segments=[(a,base,b,base),(a,base-5,a,base+5),(b,base-5,b,base+5)]
        for j,sid in enumerate((f'span-{i}',f'cap-{i}-0',f'cap-{i}-1')):
            lines=doc.findall(f".//{ns}line[@id='{sid}']")
            if len(lines)!=int(bool(expected_segments)):
                raise ArithmeticError('missing, duplicate or unexpected '+sid)
            if lines:
                for attr,want in zip(('x1','y1','x2','y2'),expected_segments[j]):
                    check_summary_coord(lines[0].attrib[attr],want,sid+' '+attr)
    if len(points)!=len(units): raise ValueError('lost points')
    dump(out/'marks.json',dict(marks=marks,scale=transform,
                               transformed_limits=[finite_display(lo),finite_display(hi)],
                               transformed_limits_exact=[str(lo),str(hi)],
                               pixel_limits=[left,right],ticks=[finite_display(t) for t in ticks],
                               tick_labels=labels,axis_offset_exact=str(offset),measure=measure))
    dump(out/'summary.json',groups)
    caption=f'{measure}。{transform} 轴。每个圆点表示一个组内样本，同横坐标点垂直错开。菱形为算术均值，线段为{definition}。不表示置信区间。'
    if empty_reasons:
        caption+='无有效样本的组只标 n = 0 及原因，不绘制统计量。'
    caption+=offset_text
    (out/'caption.txt').write_text(caption+'\n',encoding='utf8')
    return groups,caption
