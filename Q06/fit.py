"""Read-only, horizontal, left-to-right label preflight. One trusted font face per run."""
import bisect, hashlib, io, json, struct, sys, unicodedata
from pathlib import Path
from PIL import ImageFont

def check(ok, why):
    if not ok: raise ValueError(why)

def unique(pairs):
    d=dict(pairs)
    check(len(d)==len(pairs),'duplicate JSON key')
    return d

def glyphs(raw,index,points):
    # Unicode SFNT cmap 12 or 4. Restrict to ordinary trusted desktop fonts.
    u=lambda i:struct.unpack_from('>H',raw,i)[0]
    v=lambda i:struct.unpack_from('>I',raw,i)[0]
    group=raw[:4]==b'ttcf'
    check(index<(v(8) if group else 1),'invalid face index')
    off=v(12+4*index) if group else 0
    check(raw[off:off+4] in (b'\0\1\0\0',b'OTTO'),'expected TrueType/OpenType')
    tables={raw[j:j+4]:v(j+8) for j in range(off+12,off+12+16*u(off+4),16)}
    base=tables[b'cmap']; limit=u(tables[b'maxp']+4)
    entries={(u(j),u(j+2)):base+v(j+4) for j in range(base+4,base+4+8*u(base+2),8)}
    for key in ((3,10),(0,6),(0,4),(3,1),(0,3)):
        if key not in entries: continue
        m=entries[key]
        if u(m)==12:
            ends=[v(j+4) for j in range(m+16,m+16+12*v(m+12),12)]
            def gid(c,i):
                p=m+16+12*i
                return v(p+8)+c-v(p) if c>=v(p) else 0
        elif u(m)==4:
            n=u(m+6)//2
            ends=[u(m+14+2*i) for i in range(n)]
            def gid(c,i):
                s=m+16+2*n+2*i
                if c<u(s): return 0
                p=s+4*n
                g=u(p+u(p)+2*(c-u(s))) if u(p) else c
                return (g+u(s+2*n))%65536 if g else 0
        else: raise ValueError('unsupported Unicode cmap')
        return {c for c in points if (i:=bisect.bisect_left(ends,c))<len(ends) and 0<gid(c,i)<limit}
    raise ValueError('no suitable Unicode cmap')

def fit(path):
    p=json.loads(path.read_text(encoding='utf-8-sig'),object_pairs_hook=unique)
    check(isinstance(p,dict) and set(p)<=set('font index px min_px pad gap align groups'.split()),'plan fields')
    hi,lo,pad,gap,index=p['px'],p['min_px'],p.get('pad',1),p.get('gap',2),p.get('index',0)
    check(all(type(k)==int for k in (hi,lo,pad,gap,index)) and 1<=lo<=hi<=512 and min(pad,index)>=0 and gap>0,'sizes or gap')
    align=p.get('align','center')
    anchor={'left':'ls','center':'ms','right':'rs'}[align]
    groups=p['groups']; boxes={}; chars=set()
    check(isinstance(groups,list) and 1<=len(groups)<=100,'groups')
    for g in groups:
        check(isinstance(g,dict) and set(g)<=set('id box rows breaks baselines'.split()),'group fields')
        k,rows,box=g['id'],g['rows'],g['box']
        check(isinstance(k,str) and k.strip() and k not in boxes,'group id')
        l,t,r,b=box
        check(isinstance(box,list) and all(type(i)==int for i in box) and 0<=l<r and 0<=t<b,'bad box '+k)
        check(all(r<=x or l>=z or b<=y or t>=h for x,y,z,h in boxes.values()),'overlap '+k)
        boxes[k]=box
        check(isinstance(rows,list) and len(rows) in (1,2),'supply one or two approved lines')
        for s in rows:
            check(isinstance(s,str) and s.strip() and len(s)<=512,'empty or long text')
            check(all(unicodedata.category(c)[0] not in 'CM' and unicodedata.category(c) not in ('Zl','Zp') and unicodedata.bidirectional(c) not in ('R','AL','AN') for c in s),'inspect controls, combining marks or RTL separately')
            chars.update(map(ord,s))
        cuts=g.get('breaks',[])
        check(isinstance(cuts,list) and len(cuts)<=24 and all(len(rows)==1 and type(i)==int and 0<i<len(rows[0]) and rows[0][:i].strip() and rows[0][i:].strip() for i in cuts),'bad approved break '+k)
        if 'baselines' in g:
            a=g['baselines']
            check(not cuts and isinstance(a,list) and len(a)==len(rows) and all(type(i)==int and t<=i<b for i in a),'bad fixed baseline '+k)
    raw=(path.parent/p['font']).read_bytes()
    missing=chars-glyphs(raw,index,chars)
    check(not missing,'missing glyphs '+','.join('U+%04X'%c for c in sorted(missing)))
    def place(g,f):
        l,t,r,b=g['box']
        x={'left':l+pad,'center':(l+r)//2,'right':r-pad}[align]
        s=g['rows'][0]
        for cut in [None]+g.get('breaks',[]):
            lines=g['rows'] if cut is None else [s[:cut],s[cut:]]
            rects=[f.getbbox(line,anchor=anchor) for line in lines]
            if not all(l+pad<=x+a<x+c<=r-pad and u<v for a,u,c,v in rects): continue
            y=t+pad+(b-t-2*pad-sum(v-u for a,u,c,v in rects)-gap*(len(lines)-1))//2
            out=[]
            for j,(a,u,c,v) in enumerate(rects):
                baseline=g['baselines'][j] if 'baselines' in g else y-u
                if not t+pad<=baseline+u<baseline+v<=b-pad or not t<=baseline<b:break
                if j and (baseline<=out[-1]['xy'][1] or baseline+u<y):break
                out.append(dict(text=lines[j],xy=[x,baseline],bbox=[x+a,baseline+u,x+c,baseline+v]))
                y=baseline+v+gap
            if len(out)==len(lines):
                return dict(id=g['id'],rows=g['rows'],cut=cut,lines=out,
                            gap_px=out[1]['bbox'][1]-out[0]['bbox'][3] if len(out)==2 else None)
    for size in range(hi,lo-1,-1):
        f=ImageFont.truetype(io.BytesIO(raw),size,index=index)
        layouts=[place(g,f) for g in groups]
        if all(layouts):
            return dict(status='MEASURED_ONLY',face=f.getname(),index=index,font_sha256=hashlib.sha256(raw).hexdigest(),
                        px=size,anchor=anchor,layouts=layouts,scope='Check actual rendering and approved strings before use.')
    raise ValueError('no common fit at permitted sizes; inspect boxes, baselines and approved breaks')

if __name__=='__main__':
    try:
        check(len(sys.argv)==2,'usage: python fit.py plan.json')
        print(json.dumps(fit(Path(sys.argv[1])),ensure_ascii=False,indent=2))
    except (ValueError,TypeError,KeyError,OSError,IndexError,struct.error) as err:
        print(json.dumps(dict(status='REVIEW',reason=str(err)),ensure_ascii=False))
        sys.exit(2)
