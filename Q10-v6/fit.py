"""Bind a page plan to PDF sources, actual template slots and exported pages."""
import hashlib, io, json, re, sys, unicodedata, subprocess, tempfile
from zipfile import ZipFile
from pathlib import Path
import fitz
from rows import bind
from inspect_slide import picture, occlusion
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION
from pptx.util import Pt

def require(test,msg):
    if not test: raise ValueError(msg)
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def load(p): return json.loads(Path(p).read_text(encoding="utf-8-sig"))
def save(p,obj): Path(p).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding="utf8")
def clean(s): return re.sub(r"\s+","",unicodedata.normalize("NFKC",s))
def layouts(prs): return [l for m in prs.slide_masters for l in m.slide_layouts]
def box(s): return [round(x/12700,2) for x in (s.left,s.top,s.width,s.height)]
def slots(template):
    prs=Presentation(template)
    print("pages",len(prs.slides),"size_pt",prs.slide_width/12700,prs.slide_height/12700)
    for n,l in enumerate(layouts(prs)):
        print(n,l.name, l.slide_master.part.partname,[(s.placeholder_format.idx,s.placeholder_format.type.name,box(s))
              for s in l.placeholders if s.placeholder_format.type.name not in ("FOOTER","DATE","SLIDE_NUMBER")])

def chart(sl,rect,spec,pg):
    data=CategoryChartData()
    keys=[]; values=[]; refs=bind(pg,spec)
    for name,value in spec["points"]:
        require(re.fullmatch(r"-?\d+(?:\.\d+)?",value) and name not in keys,"use unique categories and literal decimal strings")
        keys.append(name); values.append(float(value))
    data.categories=keys
    precision={len(v.partition('.')[2]) for k,v in spec['points']}
    require(len(precision)==1,"mixed printed precision: use a table")
    places=precision.pop()
    fmt=("0"+("."+"0"*places if places else ""))+('"'+spec["unit"]+'"' if spec['unit'] else "")
    data.add_series(spec['series'],values,number_format=fmt)
    sh=sl.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED,*rect,data)
    c=sh.chart; c.has_legend=False; c.has_title=False
    v=c.value_axis
    if min(values)>=0: v.minimum_scale=0
    if spec["unit"]=="%" and min(values)>=0 and max(values)<=100: v.maximum_scale=100
    c.category_axis.tick_labels.font.size=Pt(14)
    v.tick_labels.font.size=Pt(13); v.tick_labels.number_format='General'
    plot=c.plots[0]; plot.has_data_labels=True; plot.gap_width=45; plot.vary_by_categories=False
    v.has_major_gridlines=False
    d=plot.data_labels; d.show_value=True; d.number_format=fmt; d.position=XL_LABEL_POSITION.INSIDE_END
    d.font.size=Pt(14)
    return sh,refs

def theme(path):
    with ZipFile(path) as z:
        return {n:hashlib.sha256(z.read(n)).hexdigest() for n in z.namelist() if re.fullmatch("ppt/theme/theme[0-9]+[.]xml",n)}

def build(template,paper,plan,out,mode=""):

    dest=Path(out); require(not dest.exists(),"choose new run directory")
    prs=Presentation(template); pdf=fitz.open(paper); src=load(plan)
    require(src,"empty plan")
    samples=len(prs.slides)
    if samples:
        require(mode=="--drop-samples","confirm removal of all sample slides or edit a copy natively")
        require(not re.search("sectionLst|custShowLst",prs._element.xml),"sections/custom shows: edit natively")
        ids=prs.slides._sldIdLst
        for node in list(ids):
            prs.part.drop_rel(node.rId); ids.remove(node)

    evidence=[]; ls=layouts(prs)
    for i,row in enumerate(src,1):
        print("slide",i)
        require(1<=row['page']<=len(pdf) and 0<=row['layout']<len(ls),"page/layout index")
        pg=pdf[row["page"]-1]; layout=ls[row["layout"]]
        require(clean(row['quote']) and clean(row['quote']) in clean(pg.get_text()),"source quote not found")
        sl=prs.slides.add_slide(layout); used=[]; objects=[]
        require(row["slots"] and all(str(int(k))==k for k in row["slots"]), "empty or invalid slots")
        for idx,spec in row['slots'].items():
            require(int(idx) in [v.placeholder_format.idx for v in sl.placeholders],
                    f"slide {i}: missing target slot {idx}, inspect slots or select another layout")
            s=sl.placeholders[int(idx)]
            rect=(s.left,s.top,s.width,s.height)
            x,y,w,h=rect
            require(0<=x<x+w<=prs.slide_width+100 and 0<=y<y+h<=prs.slide_height+100,"slot outside canvas")
            obj=dict(slot=idx,slot_pt=box(s))
            if isinstance(spec,str):
                s.text=spec; kind="text"
            else:
                kind=spec['kind']
                s._element.getparent().remove(s._element)
                if kind=='figure':
                    clip=fitz.Rect(spec['clip'])
                    require(pg.rect.contains(clip) and not clip.is_empty,"bad source crop")
                    im=pg.get_pixmap(clip=clip,dpi=200,alpha=False)
                    scale=min(w/im.width,h/im.height)
                    iw,ih=int(im.width*scale),int(im.height*scale)
                    s=sl.shapes.add_picture(io.BytesIO(im.tobytes('png')),x+(w-iw)//2,y+(h-ih)//2,iw,ih)
                    obj["pixels"]=[im.width,im.height]
                elif kind=='chart':
                    s,obj["source_rows_pt"]=chart(sl,rect,spec,pg)
                elif kind=='table':
                    rows=spec['rows']; n=len(rows[0])
                    require(n and all(len(r)==n for r in rows),"ragged table")
                    s=sl.shapes.add_table(len(rows),n,*rect)
                    for a,r in enumerate(rows):
                        for b,t in enumerate(r): s.table.cell(a,b).text=t
                else: raise ValueError(kind)
            s.name=f"S{i}-{idx}-{kind}"
            used.append(s.shape_id)
            objects.append(dict(obj,id=s.shape_id,name=s.name,kind=kind,box_pt=box(s),content=spec))
        for a,o in enumerate(objects):
            x,y,w,h=o["box_pt"]; r=fitz.Rect(x,y,x+w,y+h)
            for other in objects[:a]:
                x,y,w,h=other["box_pt"]
                inter=r & fitz.Rect(x,y,x+w,y+h)
                require(min(inter.width,inter.height)<1,"occupied slots overlap")
        for s in list(sl.shapes):
            if s.shape_id not in used: s._element.getparent().remove(s._element)
        note=f"{row['role']} | {row['claim']}\n{row['note']}\n{Path(paper).name} p.{row['page']} · {row['locator']}\n{row['quote']}"
        sl.notes_slide.notes_text_frame.text=note
        evidence.append(dict(slide=i,master=str(layout.slide_master.part.partname),layout=str(layout.part.partname),
                             plan=row,notes=note,objects=objects))
    dest.mkdir(parents=True); deck=dest/'talk.pptx'; prs.save(deck)
    check=Presentation(deck)
    for sl,e in zip(check.slides,evidence,strict=True):
        require(str(sl.slide_layout.part.partname)==e["layout"] and sl.notes_slide.notes_text_frame.text==e['notes'],"layout/notes")
        for obj in e['objects']:
            s=next(s for s in sl.shapes if s.name==obj["name"])
            spec=obj['content']
            if obj['kind']=='text': require(s.text==spec and s.is_placeholder,"text binding")
            if obj['kind']=='chart': require(list(s.chart.series[0].values)==[float(v) for k,v in spec["points"]],"data")
            if obj['kind']=='table': require([[c.text for c in r.cells] for r in s.table.rows]==spec["rows"],"cells")
    require(theme(template).items() <= theme(deck).items(),"theme XML changed")
    save(dest/"evidence.json",dict(theme_sha256=theme(template),removed_samples=samples,version={k:sha(f) for k,f in zip(["template","paper","plan","tool","deck"],[template,paper,plan,__file__,deck])},
         size_pt=[prs.slide_width/12700,prs.slide_height/12700],slides=evidence))

def verify(out,path):
    dest=Path(out); log=load(dest/"evidence.json"); pdf=fitz.open(path)
    require(sha(dest/"talk.pptx")==log["version"]["deck"],"changed deck")
    require(len(pdf)==len(log["slides"]),"page count")
    pages=[]; alerts=[]; deck=Presentation(dest/"talk.pptx")
    for pg,e in zip(pdf,log["slides"]):
        spans=[s for b in pg.get_text('dict',flags=0)['blocks'] for l in b.get('lines',[]) for s in l['spans'] if s['text'].strip()]
        fonts=sorted(set((s['font'],round(s['size'],1)) for s in spans))
        imgs=pg.get_image_info(xrefs=True)
        pictures=[]
        hidden=occlusion(pg)
        if hidden:alerts.append([e['slide'],'possible covered text',len(hidden)])
        shapes={shape.shape_id:shape for shape in deck.slides[pg.number].shapes}
        sx,sy=pg.rect.width/log["size_pt"][0],pg.rect.height/log["size_pt"][1]
        if abs(sx-sy)>.01: alerts.append([e['slide'],'aspect ratio'])
        for o in e['objects']:
            x,y,w,h=o['box_pt']; rect=fitz.Rect(x*sx,y*sy,(x+w)*sx,(y+h)*sy)
            area=rect+(-4,-4,4,4)
            got=clean(pg.get_text(clip=area))
            spec=o['content']; k=o['kind']
            if k=='figure':
                test=picture(o,shapes[o['id']],pg,rect,imgs)
                pictures.append(test)
                if test['status']!='consistent':alerts.append([o['name'],test['reason']])
                continue
            if k=='text':
                want=[]
                remainder=got
                for line in spec.splitlines():
                    if not clean(line):continue
                    _,found,remainder=remainder.partition(clean(line))
                    if not found:break
                else:continue
                alerts.append([o['name'],'compare text or split page',len(clean(spec)),len(got)])
            if k=='chart': want=[t for a,v in spec['points'] for t in (a,v+spec['unit'])]
            if k=='table': want=sum(spec['rows'],[])
            for s in want:
                if clean(s) not in got: alerts.append([o['name'],s])
        pg.get_pixmap(matrix=fitz.Matrix(1.35,1.35)).save(dest/f"page-{pg.number+1}.png")
        pages.append(dict(page=pg.number+1,fonts=fonts,images=len(imgs),pictures=pictures,possible_occlusion=hidden))
    save(dest/"render.json",dict(pdf_sha256=sha(path),deck_sha256=log['version']['deck'],pages=pages,alerts=alerts))
    print(len(pages),"pages",alerts)
    if alerts: sys.exit(2)

def render(out):
    dest=Path(out).resolve(); target=dest/"talk.pdf"
    require(not target.exists(),"choose a fresh run before rendering")
    with tempfile.TemporaryDirectory() as profile:
        proc=subprocess.run(["soffice","-env:UserInstallation="+Path(profile).as_uri(),
               "--headless","--convert-to","pdf","--outdir",str(dest),str(dest/"talk.pptx")],
               timeout=120,capture_output=True,text=True)
        save(dest/"export.json",dict(code=proc.returncode,stdout=proc.stdout,stderr=proc.stderr))
        require(proc.returncode==0 and target.is_file(),"export failed")
    verify(out,target)

if __name__=="__main__":
    {"slots":slots,"build":build,"verify":verify,"render":render}[sys.argv[1]](*sys.argv[2:])
