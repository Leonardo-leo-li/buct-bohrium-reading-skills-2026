"""Inspect, transfer and compare simple native decks; preserve source bytes for figures and workbooks."""
import io, sys, re, hashlib, json
from pathlib import Path
from copy import deepcopy
from zipfile import ZipFile
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from fit import load, save, box, theme, slots, layouts, sha, require

def digest(blob): return hashlib.sha256(blob).hexdigest()
def notes(sl): return sl.notes_slide.notes_text_frame.text if sl.has_notes_slide else ""

from inspect_slide import collisions
from pptx.oxml.ns import qn

def emphasis(obj):
    out=[]
    for i,p in enumerate(obj.text_frame.paragraphs):
        for j,r in enumerate(p.runs):
            prop=r._r.find(qn("a:rPr"))
            attrs={k:v for k,v in prop.attrib.items() if k in ('b','i','u','baseline','strike','cap')} if prop is not None else {}
            if attrs: out.append([i,j,r.text,attrs])
    return out

def copy_text(before,after):
    require(not before.text_frame._txBody.xpath(".//a:fld"),"dynamic field: use native editor")
    dest=after.text_frame
    dest.clear()
    for i,p in enumerate(before.text_frame.paragraphs):
        target=dest.add_paragraph() if i else dest.paragraphs[0]
        target.level=p.level
        for node in p._p:
            if node.tag==qn("a:br"):
                target.add_line_break()
            elif node.tag==qn("a:r"):
                r=target.add_run()
                r.text=node.findtext(qn("a:t")) or ""
                pr=node.find(qn("a:rPr"))
                if pr is not None:
                    for attr in ("b","i","u","baseline","strike","cap"):
                        if attr in pr.attrib:r._r.get_or_add_rPr().set(attr,pr.get(attr))
    require(before.text==after.text and emphasis(before)==emphasis(after),"text or emphasis changed")

def content(s):
    if s.has_chart:
        c=s.chart; book=c.part.chart_workbook.xlsx_part
        return dict(kind="chart",type=str(c.chart_type),series=[(z.name,list(z.values)) for z in c.series],
                    labels=[q.label for q in c.plots[0].categories],workbook=digest(book.blob) if book else None,
                    chart_xml=digest(c.part.blob))
    if s.has_table: return dict(kind="table",rows=[[cell.text for cell in r.cells] for r in s.table.rows],emphasis=[[emphasis(c) for c in r.cells] for r in s.table.rows])
    if s.shape_type==MSO_SHAPE_TYPE.PICTURE: return dict(kind="figure",image=digest(s.image.blob))
    if s.has_text_frame: return dict(kind="text",text=s.text,emphasis=emphasis(s),levels=[p.level for p in s.text_frame.paragraphs])
    return dict(kind="other",type=str(s.shape_type),xml=digest(s._element.xml.encode()))

def inventory(file):
    prs=Presentation(file); result=[]
    for i,sl in enumerate(prs.slides,1):
        objects=[]; mapping={}
        for s in sl.shapes:
            try: item=content(s)
            except Exception as e: item=dict(kind="unsupported",reason=str(e),type=str(s.shape_type))
            idx=s.placeholder_format.idx if s.is_placeholder else None
            objects.append(dict(id=s.shape_id,name=s.name,box_pt=box(s),source_slot=idx,content=item))
            if idx is not None and (item["kind"]!="text" or item["text"]): mapping[str(idx)]=s.shape_id
        for obj in objects:
            if obj['source_slot'] is None:
                idx=next(x for x in range(1,len(objects)+2) if str(x) not in mapping)
                mapping[str(idx)]=obj['id']
        result.append(dict(slide=i,layout=layouts(prs).index(sl.slide_layout),slots=mapping,notes=notes(sl),objects=objects))
    return result

def scan(source,plan):
    save(plan,inventory(source))

def compare(source,new,report):
    before=inventory(source); after=inventory(new); loss=[]
    for i in range(max(len(before),len(after))):
        if i>=min(len(before),len(after)):
            loss.append([i+1,'missing slide' if i>=len(after) else 'extra slide'])
            continue
        a,b=before[i],after[i]
        if a["notes"]!=b["notes"]: loss.append([i+1,'notes changed'])
        remaining=list(b["objects"])
        for obj in a['objects']:
            spec=obj['content']
            if spec.get("kind")=="text" and not spec["text"] and obj["source_slot"] is not None: continue
            hit=next((x for x in remaining if x['content']==spec),None)
            if hit is None: loss.append([i+1,'missing or changed',obj['id'],obj['name']])
            else: remaining.remove(hit)
        for x in remaining: loss.append([i+1,'added or changed',x['id'],x['name']])
    save(report,dict(before=before,after=after,loss=loss,source=sha(source),deck=sha(new)))
    print("pages",len(after),"differences",loss)
    if loss: sys.exit(2)

def transfer_chart(sl,s,rect):
    c=s.chart; rels=list(c.part.rels.values())
    require(len(rels)==1 and rels[0].rId=='rId1' and not rels[0].is_external and
            rels[0].reltype.endswith('/package') and c.part.chart_workbook.xlsx_part is not None,
            "chart needs a single embedded workbook")
    data=c.part.chart_workbook.xlsx_part.blob
    with ZipFile(io.BytesIO(data)) as z:
        require(not any('vbaproject' in n.lower() or 'externallinks' in n.lower() for n in z.namelist()),"linked or macro workbook")
    seed=CategoryChartData(); seed.categories=['x']; seed.add_series('x',[1])
    sh=sl.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED,*rect,seed)
    part=sh.chart.part
    require(part.chart_workbook.xlsx_part is not None and 'rId1' in part.rels,"embedded workbook binding")
    part.chart_workbook.xlsx_part.blob=data
    part._element=deepcopy(c.part._element)
    return sh

def build(template,source,plan,out):
    dest=Path(out); require(not dest.exists(),"choose new directory")
    prs=Presentation(template); old=Presentation(source); maps=load(plan)
    require(maps and len(maps)==len(old.slides) and not len(prs.slides),"match page count and supply zero-slide target")
    history=[]; ls=layouts(prs)
    for i,(src,m) in enumerate(zip(old.slides,maps),1):
        print("slide",i)
        require(0<=m["layout"]<len(ls),"layout")
        sl=prs.slides.add_slide(ls[m["layout"]]); used=[]; objects=[]
        shapes={s.shape_id:s for s in src.shapes if not (s.is_placeholder and s.has_text_frame and not s.text)}
        require(sorted(shapes)==sorted(m["slots"].values()),"map each source shape ID exactly once")
        for idx,ident in m["slots"].items():
            require(str(int(idx))==idx and int(idx) in [v.placeholder_format.idx for v in sl.placeholders],
                    f"slide {i}: missing target slot {idx}, inspect fit.py slots or select another layout")
            s=shapes[ident]; t=sl.placeholders[int(idx)]
            x,y,w,h=rect=(t.left,t.top,t.width,t.height)
            require(0<=x<x+w<=prs.slide_width+100 and 0<=y<y+h<=prs.slide_height+100,"target outside canvas")
            spec=content(s); k=spec['kind']; slot=box(t)
            require(s.rotation==0 and 'hlinkClick' not in s._element.xml,"rotation or link")
            if k=='text':
                require(s.is_placeholder or s.shape_type==MSO_SHAPE_TYPE.TEXT_BOX,"custom geometry")
                copy_text(s,t)
                spec=s.text
            else:
                t._element.getparent().remove(t._element)
                if k=='figure':
                    require(not any([s.crop_top,s.crop_bottom,s.crop_left,s.crop_right]),"cropped figure")
                    iw,ih=s.image.size; scale=min(w/iw,h/ih); iw,ih=int(iw*scale),int(ih*scale)
                    t=sl.shapes.add_picture(io.BytesIO(s.image.blob),x+(w-iw)//2,y+(h-ih)//2,iw,ih)
                elif k=='table':
                    rows=spec['rows']; t=sl.shapes.add_table(len(rows),len(rows[0]),*rect)
                    for a,row in enumerate(rows):
                        for b,value in enumerate(row):
                            c=s.table.cell(a,b)
                            require(not(c.is_merge_origin or c.is_spanned),"merged cell")
                            copy_text(c,t.table.cell(a,b))
                elif k=='chart':
                    t=transfer_chart(sl,s,rect)
                    spec['points']=[[str(v),""] for v in spec["labels"]]; spec['unit']=''
                    if s.chart.plots[0].has_data_labels and len(s.chart.series)==1:
                        fmt=s.chart.plots[0].data_labels.number_format or ""
                        match=re.fullmatch(r'0(?:[.](0+))?(?:"([^"]*)")?',fmt)
                        if match:
                            spec["unit"]=match[2] or ""
                            for pair,v in zip(spec['points'],s.chart.series[0].values): pair[1]=format(v,f".{len(match[1] or '')}f")
                else: raise ValueError(f"unsupported shape {ident}")
            t.name=f"S{i}-{idx}-{k}"; used.append(t.shape_id)
            objects.append(dict(slot=idx,slot_pt=slot,source_id=ident,id=t.shape_id,name=t.name,kind=k,box_pt=box(t),content=spec))
        for t in list(sl.shapes):
            if t.shape_id not in used: t._element.getparent().remove(t._element)
        collisions(objects)
        sl.notes_slide.notes_text_frame.text=notes(src)
        history.append(dict(slide=i,layout=str(sl.slide_layout.part.partname),master=str(sl.slide_layout.slide_master.part.partname),
                            locator=m.get('locator'),notes=notes(src),objects=objects))
    dest.mkdir(parents=True); deck=dest/'talk.pptx'; prs.save(deck)
    require(theme(template).items()<=theme(deck).items(),"theme altered")
    for sl,e in zip(Presentation(deck).slides,history,strict=True):
        require(str(sl.slide_layout.part.partname)==e['layout'],"layout changed")
    save(dest/'evidence.json',dict(slides=history,size_pt=[prs.slide_width/12700,prs.slide_height/12700],
        theme_sha256=theme(template),version=dict(source=sha(source),template=sha(template),plan=sha(plan),deck=sha(deck),tool=sha(__file__))))
    compare(source,deck,dest/'changes.json')
if __name__=="__main__":
    {"scan":scan,"build":build,"compare":compare}[sys.argv[1]](*sys.argv[2:])
