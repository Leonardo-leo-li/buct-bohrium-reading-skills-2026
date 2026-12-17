"""One rectangular, style-neutral data table in a real layout placeholder."""
from deck import P,A,R,need,clean
import re

def one(node,path):
    found=node.findall(path)
    need(len(found)==1,"missing or ambiguous "+path.split("}")[-1])
    return found[0]

def frame(node):
    tree=one(node,"./"+P+"cSld/"+P+"spTree")
    frames=tree.findall(P+"graphicFrame")
    need(len(frames)<=1 and len(frames)==len(list(node.iter(P+"graphicFrame"))),
         "multiple or nested objects: choose native editing")
    if frames:
        tree.remove(frames[0])  # temporary XML tree only
        return frames[0]

def rect(tr):
    need(not tr.attrib,"rotated or transformed frame")
    off=one(tr,A+"off")
    ext=one(tr,A+"ext")
    box=tuple(map(int,(off.get("x"),off.get("y"),ext.get("cx"),ext.get("cy"))))
    need(min(box[:2])>=0 and min(box[2:])>0,"invalid table box")
    return box

def plain_cell(p):
    # Preserve locale/proofing metadata and run boundaries; never strip local styling.
    def metadata(e):
        need(not len(e) and not (e.text or "").strip() and
             set(e.attrib)<={"lang","altLang","dirty","smtClean","err","noProof"},
             "rich cell or embedded content")
        return dict(e.attrib)
    runs=[];end=None
    need(not p.attrib,"complex cell paragraph")
    for r in p:
        need(end is None,"unexpected content after cell paragraph end")
        if r.tag==A+"endParaRPr":
            end=metadata(r)
            continue
        need(r.tag==A+"r" and not r.attrib and
             [n.tag for n in r] in ([A+"t"],[A+"rPr",A+"t"]) and
             not r[-1].attrib and not len(r[-1]),"rich cell or embedded content")
        runs.append((r[-1].text or "",metadata(r[0]) if len(r)>1 else None))
    return "".join(s for s,_ in runs),runs,end

def unpack(f):
    need(len(f)==3 and set(ch.tag for ch in f)=={P+"nvGraphicFramePr",P+"xfrm",A+"graphic"}
         and not any(a.startswith(R) for x in f.iter() for a in x.attrib),"linked or complex frame")
    ident=one(f,"./"+P+"nvGraphicFramePr/"+P+"cNvPr")
    need(ident.get("hidden","0") in ("0","false") and not any(ident.get(k) for k in ("descr","title")),
         "hidden table or source alt text needs native review")
    box=rect(one(f,P+"xfrm"))
    data=one(f,"./"+A+"graphic/"+A+"graphicData")
    need(data.get("uri")=="http://schemas.openxmlformats.org/drawingml/2006/table" and len(data)==1,"not a native table")
    tbl=one(data,A+"tbl")
    props=one(tbl,A+"tblPr")
    style=one(props,A+"tableStyleId").text
    need(re.fullmatch(r"\{[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}",style or ""),"invalid table style reference")
    grid=one(tbl,A+"tblGrid")
    need(all(c.tag==A+"gridCol" and not len(c) for c in grid) and
         all(c.tag in {A+"tblPr",A+"tblGrid",A+"tr"} for c in tbl),"table extension or extra content")
    need(all(not len(x) for x in props) and
         len(list(f.iter(A+"t")))==len(tbl.findall("./"+A+"tr/"+A+"tc/"+A+"txBody/"+A+"p/"+A+"r/"+A+"t")),
         "unexpected table text")
    need(len(props)==1 and set(props.attrib)<={"firstRow","bandRow"}
         and props.get("firstRow") in ("1","true") and props.get("bandRow","0") in ("1","true","0","false"),
         "unsupported table layout or no header")
    widths=[int(c.get("w")) for c in one(tbl,A+"tblGrid").findall(A+"gridCol")]
    rows=tbl.findall(A+"tr")
    heights=[int(row.get("h")) for row in rows]
    need(len(widths)>=1 and len(rows)>=2 and min(widths+heights)>0
         and (sum(widths),sum(heights))==box[2:],"table grid/frame mismatch")
    cells=[];meta={}
    for row in rows:
        need(all(c.tag==A+"tc" for c in row),"non-cell row data")
        line=[]
        for cell in row.findall(A+"tc"):
            need(not cell.attrib and len(cell)==2,"merged or complex cell")
            pr=one(cell,A+"tcPr")
            body=one(cell,A+"txBody")
            need(not pr.attrib and not len(pr) and len(body)==3,"local cell override")
            for k in ("bodyPr","lstStyle"):
                obj=one(body,A+k)
                need(not obj.attrib and not len(obj),"cell style or layout override")
            p=one(body,A+"p")
            text,runs,end=plain_cell(p)
            if end is not None or any(pr is not None for _,pr in runs):
                meta[f"{len(cells)+1},{len(line)+1}"]=(runs,end)
            need(text==clean(text) and not re.search(r"_x[0-9a-fA-F]{4}_",text),"cell has significant whitespace or escape")
            line.append(text)
        need(len(line)==len(widths),"irregular row")
        cells.append(line)
    need(all(cells[0]) and len(set(cells[0]))==len(widths),"unnamed or duplicate headers")
    return int(ident.get("id")),box,widths,heights,cells,style,dict(props.attrib),meta

def style_id(template):
    part=template.target("ppt/presentation.xml","tableStyles")
    sid=template.xml(part).get("def","")
    need(re.fullmatch(r"\{[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}",sid),"unknown default table style")
    return sid,template.fingerprint(part)

def scale(xs,total):
    edges=[0]
    acc=0;den=sum(xs)
    for x in xs:
        acc+=x
        edges.append(acc*total//den)
    out=[b-a for a,b in zip(edges,edges[1:])]
    need(min(out)>0,"table grid cannot fit")
    return out

def plan(f,desc,template,layout_shapes,occupied,boxes,geometry):
    if f is None and desc is None:return None
    need(f is not None and isinstance(desc,dict) and set(desc)=={"shape_id","slot"} and
         all(type(v) is int for v in desc.values()),"declare exactly one table by shape_id and target slot")
    number,old,cols,rows,values,_,flags,meta=unpack(f)
    idx=str(desc["slot"])
    need(number==desc["shape_id"] and idx not in occupied and idx in layout_shapes,"table ID or target conflict")
    sp=layout_shapes[idx]
    ph=one(sp,"./"+P+"nvSpPr/"+P+"nvPr/"+P+"ph")
    kind=ph.get("type","obj" if idx!="0" else None)
    need(kind in ("obj","tbl") and ph.get("orient","horz")=="horz","need a table or horizontal content slot")
    x,y,w,cap=geometry(sp,idx,kind)
    h=min(cap,(old[3]*w)//old[2])
    need(h>0 and all(x+w<=a or a+c<=x or y+h<=b or b+d<=y for a,b,c,d in boxes.values()),
         "table overlaps text slot; use another layout")
    sid,fp=style_id(template)
    return dict(source=number,slot=idx,ph=dict(ph.attrib),box=(x,y,w,h),cols=scale(cols,w),rows=scale(rows,h),
                values=values,style=sid,style_fingerprint=fp,flags=flags,cell_metadata=meta)

def protect(t,layout,master,occupied,geometry):
    """Reserve template objects by box, not by guessed visibility or text content."""
    if not t:return
    x,y,w,h=t["box"]
    for name,part in (("layout",layout),("master",master)):
        tree=one(part,"./"+P+"cSld/"+P+"spTree")
        for obj in tree:
            if obj.tag in (P+"nvGrpSpPr",P+"grpSpPr"):continue
            ph=obj.find("./"+P+"nvSpPr/"+P+"nvPr/"+P+"ph")
            if ph is not None:
                idx=str(int(ph.get("idx","0")))
                kind=ph.get("type","obj")
                # Master title/body boxes are inheritance prototypes, not fixed logos.
                if name=="master" and kind in {"title","body","ctrTitle","subTitle","obj"}:continue
                if name=="layout" and (idx in occupied or idx==t["slot"]):continue
                box=geometry(obj,idx,kind)
            elif obj.tag in (P+"sp",P+"pic",P+"graphicFrame"):
                path=P+"xfrm" if obj.tag==P+"graphicFrame" else P+"spPr/"+A+"xfrm"
                box=rect(one(obj,path))
            else:
                raise ValueError(name+" complex decoration: review table clearance in native editor")
            a,b,c,d=box
            need(x+w<=a or a+c<=x or y+h<=b or b+d<=y,
                 "table overlaps protected "+name+" object or unused slot; choose another layout")

def place(page,t):
    if t is None:return
    from pptx.oxml.shapes.graphfrm import CT_GraphicalObjectFrame
    from pptx.shapes.graphfrm import GraphicFrame
    holder=page.placeholders[int(t["slot"])]
    f=CT_GraphicalObjectFrame.new_table_graphicFrame(holder.shape_id,holder.name,len(t["rows"]),len(t["cols"]),*t["box"])
    holder._replace_placeholder_with(f)
    table=GraphicFrame(f,page.shapes).table
    props=f.find(".//"+A+"tblPr")
    props.attrib.clear();props.attrib.update(t["flags"])
    props.find(A+"tableStyleId").text=t["style"]
    for c,w in enumerate(t["cols"]):table.columns[c].width=w
    for i,h in enumerate(t["rows"]):
        table.rows[i].height=h
        for j,value in enumerate(t["values"][i]):
            key=f"{i+1},{j+1}"
            cell=table.cell(i,j)
            if key not in t["cell_metadata"]:
                if value:cell.text=value
                continue
            runs,end=t["cell_metadata"][key]
            para=cell.text_frame.paragraphs[0]
            for text,attr in runs:
                r=para.add_run();r.text=text
                if attr is not None:r._r.get_or_add_rPr().attrib.update(attr)
            if end is not None:para._p.get_or_add_endParaRPr().attrib.update(end)

def verify(out,tree,t):
    f=frame(tree)
    if t is None:
        need(f is None,"unexpected graphic frame")
        return
    need(f is not None,"missing editable table")
    _,box,w,h,value,style,flags,meta=unpack(f)
    ph=one(f,"./"+P+"nvGraphicFramePr/"+P+"nvPr/"+P+"ph")
    need(ph.attrib==t["ph"] and not any(str(int(v.get("idx","0")))==t["slot"] for v in tree.iter(P+"ph")),
         "broken or duplicate table binding")
    need((box,w,h,value,style,flags,meta)==tuple(t[k] for k in ("box","cols","rows","values","style","flags","cell_metadata")),
         "native table geometry, styles or cells differ")
    need(style_id(out)==(style,t["style_fingerprint"]),"template table styles changed")

