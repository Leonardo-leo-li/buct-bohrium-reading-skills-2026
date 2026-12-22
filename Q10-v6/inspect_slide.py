"""Measure a placed picture in both the PDF resource and the painted page."""
import fitz, hashlib

def signature(pix):
    import numpy as np
    if not pix.colorspace or pix.alpha or pix.width<32 or pix.height<32:
        raise ValueError("requires opaque picture at least 32 px each way")
    if pix.colorspace.name!="DeviceRGB":pix=fitz.Pixmap(fitz.csRGB,pix)
    a=np.frombuffer(pix.samples_mv,dtype=np.uint8).reshape(pix.height,pix.width,3)
    # Spatial means in normalized coordinates. Only read decoded samples.
    n=24
    xs=np.rint(np.linspace(0,pix.width,n+1)).astype(int)
    ys=np.rint(np.linspace(0,pix.height,n+1)).astype(int)
    yy=np.add.reduceat(a,ys[:-1],axis=0,dtype=np.float64)
    grid=np.add.reduceat(yy,xs[:-1],axis=1)
    grid/=np.diff(ys)[:,None,None]*np.diff(xs)[None,:,None]
    return grid

def distance(a,b):
    import numpy as np
    def center(x):return x-x.mean(axis=(0,1))
    norm=lambda x:float(np.sqrt(np.mean(x*x)))
    aa,bb=center(a),center(b)
    ca,cb=norm(aa),norm(bb)
    if min(ca,cb)<2:raise ValueError("insufficient contrast for picture check")
    return dict(rms=round(norm(a-b),4),relative=round(norm(a-b)/max(ca,cb),5),
                correlation=round(float(np.mean(aa*bb))/(ca*cb),5))

def picture(obj,shape,pg,rect,images):
    record=dict(object=obj['name'],box_pdf=list(rect),status='review')
    try:
        hits=[im for im in images if (fitz.Rect(im['bbox'])&rect).get_area()>.90*
              max(rect.get_area(),fitz.Rect(im['bbox']).get_area())]
        if len(hits)!=1:raise ValueError('ambiguous or missing image bounds')
        item=hits[0]
        ref=item.get('xref',0)
        if ref<=0:raise ValueError("unresolved PDF image")
        record.update(xref=ref,bbox=list(item['bbox']))
        if any(r[0]==ref and r[1] for r in pg.get_images()):raise ValueError("masked PDF image")
        blob=shape.image.blob
        record["pptx_image_sha256"]=hashlib.sha256(blob).hexdigest()
        target=signature(fitz.Pixmap(blob))
        embedded=signature(fitz.Pixmap(pg.parent,ref))
        painted=signature(pg.get_pixmap(matrix=fitz.Matrix(2,2),clip=rect,alpha=False))
        record['resource']=distance(target,embedded)
        record['visible']=distance(target,painted)
        for source in ('resource','visible'):
            d=record[source]
            if d['relative']>.25 or d['correlation']<.97 or d['rms']>10:
                raise ValueError('review picture content: '+source)
        record['status']='consistent'
    except Exception as e:
        record['reason']=str(e)
    return record

def collisions(objects):
    for i,o in enumerate(objects):
        x,y,w,h=o['box_pt']
        for prev in objects[:i]:
            a,b,c,d=prev['box_pt']
            if min(x+w,a+c)-max(x,a)>1 and min(y+h,b+d)-max(y,b)>1:
                raise ValueError('overlapping objects '+o['name']+' and '+prev['name']+'; choose separate slots')

def occlusion(page):
    """Conservative check for an opaque rectangle painted over a text run."""
    blocks=[d for d in page.get_drawings() if d.get('fill') is not None and
            (d.get('fill_opacity') or 0)>=.98 and len(d['items'])==1 and d['items'][0][0]=='re']
    hits=[]
    for t in page.get_texttrace():
        box=fitz.Rect(t['bbox'])
        if box.is_empty or not any(c[0]>32 for c in t['chars']):continue
        for d in blocks:
            if d['seqno']>t['seqno'] and (box&d['rect']).get_area()>=.95*box.get_area():
                hits.append(dict(span=t['seqno'],overlay=d['seqno'],box=list(box)))
                break
    return hits
