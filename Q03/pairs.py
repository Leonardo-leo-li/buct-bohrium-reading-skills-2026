"""A linear scatter plot of one measured pair per sample. No jitter or fit."""
from collections import Counter,defaultdict
from contextlib import closing
from fractions import Fraction as F
from decimal import Decimal,InvalidOperation
from pathlib import Path
import json,math,sys,tempfile,unicodedata
from xml.etree import ElementTree as E
from source import (get_db,inventory,project,key,exact_value,numeric_missing,
                    is_missing,dump,read_plan,sha)
from inverse_audit import text_span

LEFT,RIGHT,TOP,BOTTOM=79,395,66,348
STYLES=[('circle','#166086'),('diamond','#9e3d16'),('square','#145545')]
def need(ok,reason):
    if not ok:raise ValueError(reason)

def axisrule(a):
    fields={'column','label','unit'}
    need(isinstance(a,dict) and fields<=set(a)<=fields|{'missing','min','max','unit_col'},'axis fields')
    for k in fields|({'unit_col'}&a.keys()):
        s=a[k]
        need(isinstance(s,str) and s and s.strip()==s and
             not any(unicodedata.category(c).startswith('C') for c in s),'ambiguous column or label')
    label=a['label']+' ('+a['unit']+')'
    need(text_span(label,16)<275,'long axis label: use a verified short name')
    codes=a.get('missing',[''])
    need(isinstance(codes,list) and all(isinstance(c,str) for c in codes),'missing codes')
    lo,hi=a.get('min'),a.get('max')
    need(all(type(a[k]) in (int,Decimal) for k in ('min','max') if k in a),'numeric limits')
    if lo is not None and hi is not None:need(lo<=hi,'reversed bounds')
    missing=(set(codes),*numeric_missing(codes))
    def classify(value,unit):
        if 'unit_col' in a:
            if unit is None or isinstance(unit,str) and not unit.strip():return None,'missing_unit'
            need(unit==a['unit'],'conflicting unit for '+a['column'])
        if is_missing(value,*missing):return None,'missing'
        try:v=exact_value(value)
        except (ValueError,TypeError,InvalidOperation,OverflowError):return None,'invalid'
        if v is None:return None,'nonfinite'
        def bound(b):
            return F(float(b)) if type(value) is float and type(b) is Decimal else F(b)
        if (lo is not None and v<bound(lo)) or (hi is not None and v>bound(hi)):return None,'out_of_range'
        return v,'ok'
    return label,classify

def ingest(path,p):
    need(set(p)=={'table','row','sample','x','y'},'expected table, row, sample and axes x, y')
    need(all(isinstance(p[k],str) and p[k].strip() for k in ['table','row','sample']),'table and keys')
    (xl,xc),(yl,yc)=map(axisrule,[p['x'],p['y']])
    x,y=p['x'],p['y']
    fields=[p['row'],p['sample'],x['column'],y['column']]
    need(xl!=yl and len(set(fields[2:]))==2 and not set(fields[:2])&set(fields[2:]),'distinct measures and keys')
    for a in (x,y):
        if 'unit_col' in a:
            need(a['unit_col'] not in fields[:4],'unit column overlaps identity or measure')
            fields.append(a['unit_col'])
    if len(fields)==6 and fields[4]==fields[5]:need(x['unit']==y['unit'],'shared unit column mismatch')
    with closing(get_db(path)) as db:
        sql,rows=project(db,inventory(db),p['table'],fields)
    need(1<=len(rows)<=10000,'use another view for empty tables or over 10000 samples')
    storage={};seen=set();samples=set();pairs=defaultdict(list);audit=[]
    for row,sample,xv,yv,*units in rows:
        rid=key(row,storage,'row');sid=key(sample,storage,'sample')
        need(rid not in seen,'duplicate row');seen.add(rid)
        need(sid not in samples,'repeated sample: define a paired reduction before plotting')
        samples.add(sid)
        xu=units.pop(0) if 'unit_col' in x else None
        yu=units.pop(0) if 'unit_col' in y else None
        a,xs=xc(xv,xu); b,ys=yc(yv,yu)
        record=dict(row=row,sample=sample,x=repr(xv),y=repr(yv),x_unit_raw=repr(xu),y_unit_raw=repr(yu),
                    x_status=xs,y_status=ys,point_id=None)
        if a is not None and b is not None:pairs[a,b].append(record)
        audit.append(record)
    need(pairs,'no complete pairs')
    return dict(query=sql,storage=storage,labels=[xl,yl]),pairs,audit

def scale(values,first,last):
    low,high=min(values),max(values);span=high-low
    need(span>0,'constant axis: inspect as a distribution')
    need(F(1,10**12)<=span<=10**12 and max(abs(low),abs(high))<=10**12,'rescale the axis')
    power=F(10)**math.floor(math.log10(float(span/4)))
    pad=span/20
    low-=pad;high+=pad
    def project_value(v):return round(float(first+(v-low)*(last-first)/(high-low)),5)
    for factor in (1,2,F(5,2),5,10,20):
        step=factor*power
        indexes=range(math.ceil(low/step), math.floor(high/step)+1)
        if not 2<=len(indexes)<=5:continue
        ticks=[]
        for i in indexes:
            v=i*step
            word=str(Decimal(v.numerator).scaleb(0)/Decimal(v.denominator))
            if text_span(word,15)>46:break
            ticks.append((project_value(v),word))
        if len(ticks)==len(indexes):return project_value,ticks
    raise ValueError('rescale with an explicitly stated unit: no legible ticks')

def geometry(shape,x,y,r):
    if shape=='circle':return 'circle',dict(cx=str(x),cy=str(y),r=str(r))
    if shape=='square':return 'rect',dict(x=str(x-r),y=str(y-r),width=str(2*r),height=str(2*r))
    return 'polygon',dict(points=' '.join(f'{x+i},{y+j}' for i,j in [(0,-r),(r,0),(0,r),(-r,0)]))

def make(out,meta,pairs,audit):
    xp,xt=scale([v[0] for v in pairs],LEFT,RIGHT)
    yp,yt=scale([v[1] for v in pairs],BOTTOM,TOP)
    counts=Counter(map(len,pairs.values()))
    need(len(counts)<=3,'more than three occupancy classes: use another view')
    style=dict(zip(sorted(counts),STYLES))
    root=E.Element('svg',{'xmlns':'http://www.w3.org/2000/svg','width':'85mm','height':'85mm',
                          'viewBox':'0 0 425 425','font-family':'Arial, sans-serif','fill':'#192c3a'})
    def put(tag,**attrs):return E.SubElement(root,tag,{k.replace('_','-'):str(v) for k,v in attrs.items()})
    def text(x,y,s,anchor='middle',size=15,**extra):
        el=put('text',x=x,y=y,font_size=size,text_anchor=anchor,**extra);el.text=s
    put('rect',width=425,height=425,fill='#ffffff')
    n=sum(len(r) for r in pairs.values())
    text(213,20,f'n = {n}  |  {len(pairs)} locations  |  {len(audit)-n} omitted')
    for i,(k,(shape,color)) in enumerate(style.items()):
        x=212+(i-(len(style)-1)/2)*133
        tag,attrs=geometry(shape,x-34,42,4)
        put(tag,**attrs,fill=color)
        text(x+10,47,'n = '+str(k))
    for axis,ticks in [('x',xt),('y',yt)]:
        for pos,word in ticks:
            a,b,c,d=(pos,TOP,pos,BOTTOM) if axis=='x' else (LEFT,pos,RIGHT,pos)
            put('line',x1=a,y1=b,x2=c,y2=d,stroke='#d7e0e6',stroke_width=1)
            if axis=='x':text(pos,371,word,data_axis=axis)
            else:text(LEFT-9,pos+5,word,'end',data_axis=axis)
    put('path',d=f'M {LEFT},{TOP} V {BOTTOM} H {RIGHT}',fill='none',stroke='#192c3a',stroke_width=1.5)
    text((LEFT+RIGHT)/2,405,meta['labels'][0],size=16)
    text(17,207,meta['labels'][1],size=16,transform='rotate(-90 17 207)')
    points=[]
    for i,((u,v),rows) in enumerate(sorted(pairs.items()),1):
        name='p'+str(i)
        for row in rows:row['point_id']=name
        points.append(dict(id=name,x_exact=str(u),y_exact=str(v),cx=xp(u),cy=yp(v),
                           n=len(rows),rows=[r['row'] for r in rows]))
    # Never move samples to hide collisions. Use a common size for all classes.
    need(len(points)<=2000,'too many locations for this panel')
    def fits(r):
        active=[]
        for p in points:
            active=[a for a in active if p['cx']-a['cx']<2*r+1.2]
            if any(abs(a['cy']-p['cy'])<2*r+1.2 for a in active):return False
            active.append(p)
        return True
    radius=next((r for r in (4,3,2.5,2,1.5) if fits(r)),None)
    need(radius is not None,'overlap: use a larger view, facets or explicit binning')
    for p in points:
        shape,color=style[p['n']]
        p.update(shape=shape,color=color)
        tag,attrs=geometry(shape,p['cx'],p['cy'],radius)
        obj=put(tag,id=p['id'],fill=color,data_count=p['n'],**attrs)
        E.SubElement(obj,'title').text=p['id']+' (n = '+str(p['n'])+')'
    E.ElementTree(root).write(out/'figure.svg',encoding='utf-8',xml_declaration=True)
    caption=(meta['labels'][1]+' vs '+meta['labels'][0]+'. '
        +f'{n} complete samples at {len(points)} coordinate pairs. {len(audit)-n} of {len(audit)} records omitted. '
        +'Linear scales. Each symbol represents all samples at the same stored pair. '
        +', '.join(f'{style[k][0]} = {k} per location ({counts[k]} locations)' for k in sorted(counts))+'. '
        +'No jitter, imputation, error bars, fitted trend or hypothesis test. '
        +'Omission may bias the pattern. Descriptive only.')
    (out/'caption.txt').write_text(caption+'\n',encoding='utf8')
    dump(out/'marks.json',dict(radius=radius,points=points))
    dump(out/'audit.json',audit)
    dump(out/'source.json',meta)

def readback(out):
    svg=E.parse(out/'figure.svg').getroot()
    marks=json.loads((out/'marks.json').read_text(encoding='utf8'))
    rows=json.loads((out/'audit.json').read_text(encoding='utf8'))
    obs={r['row']:r for r in rows if r['x_status']==r['y_status']=='ok'}
    def calibration(axis):
        ticks=[(F(o.get(axis))-(5 if axis=='y' else 0),F(o.text)) for o in svg if o.get('data-axis')==axis]
        a,b=ticks[0];c,d=ticks[-1]
        need(len(ticks)>=2 and d>b and ((a<c)==(axis=='x')),'inverted ticks')
        def residual(x,v):return abs(float(x-a-(v-b)*(c-a)/(d-b)))
        need(all(residual(x,v)<.001 for x,v in ticks),'off-scale ticks')
        return residual
    rx,ry=map(calibration,'xy')
    nodes=[o for o in svg if o.get('id')]
    need(len(nodes)==len(marks['points']),'point count changed')
    used=set();worst=0
    for o,p in zip(nodes,marks['points']):
        need(o.get('id')==p['id'] and int(o.get('data-count'))==p['n']==len(p['rows']),'bad point key or count')
        tag,attrs=geometry(p['shape'],p['cx'],p['cy'],marks['radius'])
        need(o.tag.split('}')[-1]==tag and o.get('fill')==p['color'] and
             all(o.get(k)==v for k,v in attrs.items()),'point geometry changed')
        if tag=='circle':cx,cy=map(F,(o.get('cx'),o.get('cy')))
        elif tag=='rect':
            cx=F(o.get('x'))+F(o.get('width'))/2; cy=F(o.get('y'))+F(o.get('height'))/2
        else:
            vs=[list(map(F,s.split(','))) for s in o.get('points').split()]
            cx=sum(v[0] for v in vs)/4;cy=sum(v[1] for v in vs)/4
        worst=max(worst,rx(cx,F(p['x_exact'])),ry(cy,F(p['y_exact'])))
        for rid in p['rows']:
            need(rid not in used and obs[rid]['point_id']==p['id'],'row reused or mislabeled')
            used.add(rid)
    need(set(obs)==used and worst<.001,'sample membership or coordinate mismatch')
    return dict(rows=len(rows),kept=len(used),omitted=len(rows)-len(used),locations=len(nodes),
                occupancy=dict(Counter(p['n'] for p in marks['points'])),max_svg_error=worst,
                x_status=dict(Counter(r['x_status'] for r in rows)),y_status=dict(Counter(r['y_status'] for r in rows)),
                visual_render_checked=False)

def snapshot(path):
    path=path.resolve()
    for ext in ('-wal','-journal'):
        f=Path(str(path)+ext)
        need(not f.exists() or not f.stat().st_size,'supply a closed SQLite snapshot')
    return sha(path)

def build(db,cfg,out):
    need(not out.exists() and not out.is_symlink(),'choose a fresh directory')
    before=snapshot(db),sha(cfg)
    p=read_plan(cfg)
    meta,pairs,audit=ingest(db,p)
    meta.update(db_sha256=before[0],plan_sha256=before[1])
    out.mkdir()
    (out/'plan.json').write_bytes(cfg.read_bytes())
    make(out,meta,pairs,audit)
    quality=readback(out)
    dump(out/'quality.json',quality)
    code=Path(__file__).parent
    need(before==(snapshot(db),sha(cfg)) and sha(out/'plan.json')==before[1],'inputs changed')
    dump(out/'manifest.json',dict(files=files(out),code={f:sha(code/f) for f in ('pairs.py','source.py','inverse_audit.py')}))
    return quality

def files(folder):
    need(folder.is_dir() and not folder.is_symlink(),'result directory')
    parts=sorted(folder.iterdir())
    need(all(p.is_file() and not p.is_symlink() for p in parts),'non-file in output')
    return {p.name:sha(p) for p in parts}

def inspect_png(out,preview):
    # This is a read-only comparison of marks, not an assertion of export provenance.
    from PIL import Image
    from math import hypot,pi
    before=sha(preview)
    with Image.open(preview) as img:
        w,h=img.size
        need(img.format=='PNG' and w==h and 1004<=w<=4000 and getattr(img,'n_frames',1)==1,
             'expected 85 mm square single-frame PNG, between 1004 and 4000 pixels')
        dpi=img.info.get('dpi')
        if dpi:need(all(abs(d*85/25.4-w)<1.25 for d in dpi),'PNG density and dimensions disagree')
        rgba=img.convert('RGBA')
        need(rgba.getchannel('A').getextrema()==(255,255),'render on opaque white')
        image=rgba.convert('RGB')
    marks=json.loads((out/'marks.json').read_text(encoding='utf8'))
    colors={tuple(bytes.fromhex(p['color'][1:])) for p in marks['points']}
    pix=image.load()
    edge=[(j,i) for i in (0,1,w-2,w-1) for j in range(w)]
    need(all(pix[x,y]==pix[y,x]==(255,255,255) for x,y in edge),'inspect ink at page edge')
    mask={(x,y) for y in range(math.ceil(h*60/425),h) for x in range(w) if pix[x,y] in colors}
    worst=0
    for p in marks['points']:
        a,b=p['cx']*w/425,p['cy']*h/425
        start=math.floor(a),math.floor(b)
        expected=tuple(bytes.fromhex(p['color'][1:]))
        need(start in mask and pix[start]==expected,'missing or merged mark '+p['id'])
        mask.remove(start)
        stack=[start];sx=sy=count=0
        while stack:
            x,y=stack.pop()
            need(pix[x,y]==expected,'touching ink classes '+p['id'])
            count+=1;sx+=x+.5;sy+=y+.5
            for n in [(x-1,y),(x+1,y),(x,y-1),(x,y+1)]:
                if n in mask:
                    stack.append(n);mask.remove(n)
        area={'circle':pi,'square':4,'diamond':2}[p['shape']]*(marks['radius']*w/425)**2
        need(area*.4<count<area*1.15,'check rendered point area '+p['id'])
        worst=max(worst,hypot(sx/count-a,sy/count-b))
    need(not mask and worst<1,'unexpected ink or misplaced point')
    need(before==sha(preview),'preview changed during inspection')
    return dict(status='MARKS_ONLY',png_sha256=before,svg_sha256=sha(out/'figure.svg'),
                dpi_at_85_mm=w*25.4/85,metadata_dpi=dpi,location_count=len(marks['points']),
                max_centroid_error_px=worst,full_visual_review=False,
                unverified='export binding, glyph shape, axis text, legend, font, semantic correctness')

def main(args):
    png=args[:1]==['--png']
    verify=png or args[:1]==['--verify']
    need(len(args)==(5 if png else 4 if verify else 3),'pairs.py [--verify] DATA.sqlite PLAN.json DIR | --png DATA.sqlite PLAN.json DIR PREVIEW.png')
    db,cfg,out=map(Path,args[1:4] if verify else args)
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as t:
        fresh=Path(t)/'fresh'
        stats=build(db,cfg,fresh)
        if verify:
            need(files(out)==files(fresh),'source replay mismatch')
            if png:
                result=inspect_png(out,Path(args[-1]))
                need(files(out)==files(fresh),'result changed during inspection')
                print(json.dumps(result,ensure_ascii=False))
            else:print('REPLAY_MATCH',stats)
        else:
            need(not out.exists() and not out.is_symlink(),'choose a fresh directory')
            fresh.rename(out)
            print('BUILT',stats)
if __name__=='__main__':main(sys.argv[1:])
