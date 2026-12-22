"""Diagnostic paired PDF comparison. PDFs must come from a real render of this exact pair."""
import math
from pathlib import Path
from deck import Deck, load, need, A, P, sha, run
from edit import hidden, shape
from chart import main as chart, frame

def regions(page,j):
    yield 'chart',frame(page,j['shape_id']).find(P+'xfrm')
    for link in j['links']:
        k=link['kind']
        if k=='notes':continue
        sid=link['shape_id']
        if k=='text':yield 'text',shape(page,sid).find(P+'spPr/'+A+'xfrm')
        else:
            obj=frame(page,sid)
            yield 'table',obj.find(P+'xfrm')

def compare(src,job,out,oldpdf,newpdf):
    import pymupdf as pdf
    from PIL import Image,ImageChops
    files=[src,job,out,oldpdf,newpdf]
    hashes=lambda:[sha(Path(p).read_bytes()) for p in files]
    stamp=hashes()
    j=load(job)
    result=chart('audit',src,job,out)
    rows=[]
    warnings=[]
    with Deck(src) as d, pdf.open(oldpdf) as a, pdf.open(newpdf) as b:
        need(a.is_pdf and b.is_pdf and len(a)==len(b)==len(d.ids),'paired PDF page count')
        w,h=[k/12700 for k in d.size]
        need(0<w and 0<h and math.ceil(2*w+1)*math.ceil(2*h+1)<=16000000,'raster budget')
        def raster(pg):
            need(not pg.rotation and abs(pg.rect.width-w)<.5 and abs(pg.rect.height-h)<.5,'PDF dimensions')
            px=pg.get_pixmap(matrix=pdf.Matrix(2,2),colorspace=pdf.csRGB,alpha=False)
            return Image.frombytes('RGB',(px.width,px.height),px.samples)
        for i,(sid,part) in enumerate(zip(d.ids,d.pages)):
            page=d.xml(part)
            need(hidden(page) is False,'check hidden pages manually')
            before,after=raster(a[i]),raster(b[i])
            need(before.size==after.size,'page size changed')
            r,g,blue=ImageChops.difference(before,after).split()
            delta=ImageChops.lighter(ImageChops.lighter(r,g),blue).point([0]+255*[255])
            row=dict(page=i+1,slide_id=sid,changed_px=delta.histogram()[255],regions=[])
            rows.append(row)
            if sid==str(j['slide_id']):
                known=[]
                for typ,xf in regions(page,j):
                    need(xf is not None and all(xf.get(a,'0') in ('0','false') for a in ('rot','flipV','flipH')),'need explicit unrotated geometry')
                    o,e=xf.find(A+'off'),xf.find(A+'ext')
                    x,y,u,v=[int(n.get(k))/6350 for n,k in ((o,'x'),(o,'y'),(e,'cx'),(e,'cy'))]
                    box=(math.floor(x),math.floor(y),math.ceil(x+u),math.ceil(y+v))
                    l,t,m,n=box
                    need(0<=l<m<=before.width and 0<=t<n<=before.height,'off-page edit')
                    if (typ,box) in known:continue
                    need(not any(min(m,c)>max(l,a) and min(n,d)>max(t,b) for _,(a,b,c,d) in known),'overlapping targets')
                    known.append((typ,box))
                    count=delta.crop(box).histogram()[255]
                    if not count:warnings.append(f'page {i+1}: no visible delta in {typ}')
                    row['regions'].append(dict(kind=typ,box=box,changed_px=count))
                    delta.paste(0,box)
            row['outside_px']=delta.histogram()[255]
            if row['outside_px']:warnings.append(f'page {i+1}: protected pixels changed')
    need(hashes()==stamp,'inputs changed')
    return dict(structure=result,pages=rows,dpi=144,status='REVIEW' if warnings else 'UNBOUND_PDFS',manual_review=warnings,
                hashes=dict(zip(('source','plan','output','before_pdf','after_pdf'),stamp)),
                limits='No proof of PDF origin. Inspect labels, rounding, protected cells within frames, fonts, layout and playback visually.')
if __name__=='__main__':
    import json,sys
    try:
        result=compare(*sys.argv[1:])
        print(json.dumps(result,ensure_ascii=True,indent=2))
        sys.exit(1 if result['manual_review'] else 2)
    except Exception as ex:
        print(json.dumps(dict(status='UNVERIFIED',reason=str(ex))))
        sys.exit(2)
