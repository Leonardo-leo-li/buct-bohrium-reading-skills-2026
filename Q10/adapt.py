"""Map plain source placeholders into an actual target layout and check inheritance."""
from deck import Deck,need,load,run,lines,P,A,R,clean,output_file
import re

def available(d):
    for m in d.main.find(P+"sldMasterIdLst"):
        master=d.rels("ppt/presentation.xml")[m.get(R+"id")][1]
        for n in d.xml(master).find(P+"sldLayoutIdLst"):
            yield d.rels(master)[n.get(R+"id")][1]

def exact_plain_lines(sp):
    # A normalized string comparison cannot verify a nested list or significant spaces.
    paras=[]
    for p in sp.iter(A+"p"):
        for props in (p.find(A+"pPr"),):
            if props is None:continue
            need(int(props.get("lvl","0"))==0,"nested paragraph needs formatting-preserving migration")
            need(not any(props.find(A+name) is not None for name in ("buChar","buAutoNum","buBlip","buNone")),
                 "explicit bullet style needs formatting-preserving migration")
        safe_run_metadata={"lang","altLang","dirty","smtClean","err","noProof"}
        for name in ("rPr","defRPr"):
            for style in p.iter(A+name):
                need(not (set(style.attrib)-safe_run_metadata) and not len(style),
                     "explicit text styling needs style-preserving migration")
        raw="".join(t.text or "" for t in p.iter(A+"t"))
        need(raw==clean(raw),"significant spaces or Unicode normalization need exact-text migration")
        paras.append(raw)
    need(not any(paras) or all(paras),"intentional blank paragraphs need preservation")
    return [t for t in paras if t]

def paragraph_margins(sp, context):
    """Presence matters: explicit zero can override a master setting."""
    style=sp.find("./"+P+"txBody/"+A+"lstStyle")
    need(style is None or not len(style), f"{context}: local list style needs native editing")
    result=[]
    for i,para in enumerate(sp.iter(A+"p"),1):
        name=f"{context}, paragraph {i}"
        props=para.findall(A+"pPr")
        need(len(props)<=1,f"{name}: duplicate paragraph properties")
        values={}
        if props:
            pr=props[0]
            need(not (set(pr.attrib)-{"lvl","marL","marR","indent"}),f"{name}: other local paragraph settings")
            need(not any(k.tag!=A+"defRPr" for k in pr),f"{name}: list, tabs or explicit spacing needs native editing")
            for k in ("marL","marR","indent"):
                if k in pr.attrib:
                    n=int(pr.get(k))
                    need((-51206400 if k=="indent" else 0)<=n<=51206400,f"{name}: {k} out of range")
                    values[k]=str(n)
        result.append(values)
    return result

def offsets(node,context):
    result={}
    for sp in node.findall("./"+P+"cSld/"+P+"spTree/"+P+"sp"):
        ph=sp.find("./"+P+"nvSpPr/"+P+"nvPr/"+P+"ph")
        if ph is None or ph.get("type") in {"dt","sldNum","ftr"}:continue
        if not any(lines(sp)):continue
        idx=slot_index(ph)
        result[idx]=paragraph_margins(sp,f"{context}, placeholder {idx}")
    return result

def check_plain_notes(deck,page):
    part=deck.target(page,"notesSlide",True)
    if not part:return
    node=deck.xml(part)
    need(all(s.get("hidden","0") in ("0","false") for s in node.iter(P+"cNvPr")),
         page+": hidden notes object needs native review")
    tree=node.find("./"+P+"cSld/"+P+"spTree")
    need(tree is not None and all(x.tag in {P+"nvGrpSpPr",P+"grpSpPr",P+"sp"} for x in tree),
         page+": grouped or graphic notes content needs native editing")
    need(all(k in {"notesMaster","slide"} for k,_,_ in deck.rels(part).values())
         and not any(k.startswith(R) for e in node.iter() for k in e.attrib),
         page+": linked notes content needs native editing")
    shapes=tree.findall(P+"sp")
    need(len(shapes)==len(list(node.iter(P+"sp"))),page+": nested notes shapes need native editing")
    bodies=[]
    for sp in shapes:
        ph=sp.findall("./"+P+"nvSpPr/"+P+"nvPr/"+P+"ph")
        need(len(ph)==1,page+": extra notes shape needs native editing")
        kind=ph[0].get("type")
        if kind=="body":
            bodies.append(sp)
            continue
        # A notes-page number or timestamp can be regenerated. Free text cannot.
        fields=list(sp.iter(A+"fld"))
        auto={t for field in fields for t in field.iter(A+"t")}
        need(kind in {"sldImg","sldNum","dt","hdr","ftr"} and
             all((kind=="sldNum" and f.get("type")=="slidenum") or
                 (kind=="dt" and re.fullmatch(r"datetime(?:[1-9]|1[0-3])?",f.get("type",""))) for f in fields) and
             all(t in auto or not t.text for t in sp.iter(A+"t")),
             page+": non-automatic notes content needs native editing")
    need(len(bodies)<=1,"ambiguous speaker note placeholders")
    if bodies:
        need(bodies[0].find(".//"+A+"fld") is None and bodies[0].find(".//"+A+"br") is None,
             "special speaker note fields or manual breaks")
        exact_plain_lines(bodies[0])
        need(not any(paragraph_margins(bodies[0],page+" notes")),page+": indented notes need native editing")

def slots(node):
    result={}
    automatic=[]
    for sp in node.find("./"+P+"cSld/"+P+"spTree"):
        if sp.tag in (P+"nvGrpSpPr",P+"grpSpPr"):continue
        need(sp.tag==P+"sp","graphic/group not handled by the text adapter")
        ph=sp.find("./"+P+"nvSpPr/"+P+"nvPr/"+P+"ph")
        need(ph is not None,"non-placeholder content requires explicit handling")
        idx=str(int(ph.get("idx","0")))
        kind=ph.get("type")
        if kind in {"dt","sldNum"}:
            fields=list(sp.iter(A+"fld"))
            value=[t for t in lines(sp) if t]
            field_only=bool(fields) and not any((r.text or "").strip()
                for run in sp.iter(A+"r") for r in run.iter(A+"t"))
            typed=field_only and all((f.get("type","")=="slidenum" if kind=="sldNum" else
                                       f.get("type","").startswith("datetime")) for f in fields)
            need(typed or not value and not fields,"review non-automatic date or slide number manually")
            automatic.append(dict(idx=idx,role=kind,render_checked=False))
            continue
        if kind=="ftr":
            need(not any(lines(sp)) and sp.find(".//"+A+"fld") is None,
                 "review nonempty business footer manually; do not discard")
            automatic.append(dict(idx=idx,role=kind,render_checked=False))
            continue
        need(idx not in result,"duplicate placeholder")
        need(sp.find(".//"+A+"fld") is None and sp.find(".//"+A+"br") is None,"special field or manual break")
        need(not any(k.startswith(R) for n in sp.iter() for k in n.attrib),"link or media present")
        result[idx]=exact_plain_lines(sp)
    return result,automatic

def slot_index(ph):
    value=int(ph.get("idx","0"))
    need(0<=value<0xffffffff,"invalid placeholder index")
    return str(value)

def effective_kind(raw,idx):
    if raw is not None:return raw
    # CT_Placeholder's type default is obj. The adapter only relies on it
    # for a proven unique, non-title slot. It never guesses title/subtitle.
    return "obj" if int(idx)>0 else None

def verify_target_geometry(shape,size,idx,kind,master):
    xfrm=shape.find("./"+P+"spPr/"+A+"xfrm")
    scope="layout"
    if xfrm is None:
        # Plain text placeholders inherit this effective geometry by type;
        # do not assume the layout and master use the same idx.
        base_kind={"title":"title","ctrTitle":"title","body":"body","obj":"body","subTitle":"body"}.get(kind)
        candidates=[sp for sp in master.findall("./"+P+"cSld/"+P+"spTree/"+P+"sp")
            if any(ph.get("type")==base_kind for ph in sp.findall("./"+P+"nvSpPr/"+P+"nvPr/"+P+"ph"))] if base_kind else []
        need(len(candidates)==1,f"unresolved or ambiguous master geometry at idx {idx}; verify with the renderer")
        xfrm=candidates[0].find("./"+P+"spPr/"+A+"xfrm")
        need(xfrm is not None,f"missing inherited master transform at idx {idx}; verify with the renderer")
        scope="master-inherited"
    off=xfrm.find(A+"off")
    ext=xfrm.find(A+"ext")
    need(off is not None and ext is not None and all(k in off.attrib for k in ("x","y"))
         and all(k in ext.attrib for k in ("cx","cy")),f"partial {scope} target geometry at idx {idx}")
    x,y=(int(off.get(k)) for k in ("x","y"))
    w,h=(int(ext.get(k)) for k in ("cx","cy"))
    need(0<=x and 0<=y and w>0 and h>0 and x+w<=size[0] and y+h<=size[1],
         f"zero-size or out-of-canvas {scope} text box at idx {idx}; repair template copy or choose an appropriate layout")
    need(int(xfrm.get("rot","0"))==0 and all(xfrm.get(k,"0") in ("0","false") for k in ("flipH","flipV")),
         f"rotated or flipped target text at idx {idx} needs manual visual review")
    return w

def usable_width(shape,w,kind,master,idx):
    # A paragraph is laid out inside the text frame, not across the entire shape.
    # Local settings override inherited master values on a per-attribute basis.
    def body(node):return node.find("./"+P+"txBody/"+A+"bodyPr")
    base="title" if kind in {"title","ctrTitle"} else "body"
    refs=[sp for sp in master.findall("./"+P+"cSld/"+P+"spTree/"+P+"sp")
          if any(ph.get("type")==base for ph in sp.findall("./"+P+"nvSpPr/"+P+"nvPr/"+P+"ph"))]
    need(len(refs)<=1,f"ambiguous master text settings at idx {idx}")
    opts={}
    for element in refs+[shape]:
        pr=body(element)
        if pr is not None:opts.update(pr.attrib)
    need(int(opts.get("numCol","1"))==1 and opts.get("vert","horz")=="horz"
         and int(opts.get("rot","0"))==0,f"multi-column, vertical or rotated text at idx {idx} needs native review")
    l,r=(int(opts.get(k,"91440")) for k in ("lIns","rIns"))
    need(l>=0 and r>=0 and l+r<w,f"unsupported or empty text area at idx {idx}")
    # Unspecified paragraph attributes inherit independently; explicit 0 is not missing.
    defaults={}
    style=master.find("./"+P+"txStyles/"+P+base+"Style")
    for st in [style]+[sp.find("./"+P+"txBody/"+A+"lstStyle") for sp in refs+[shape]]:
        if st is None:continue
        for key in ("defPPr","lvl1pPr"):
            elem=st.find(A+key)
            if elem is not None:defaults.update(elem.attrib)
    return w-l-r,defaults

def visible(node):
    need(node.get("show","1") in ("1","true") and node.get("showMasterSp","1") in ("1","true"),"hidden slide or master")
    need(all(s.get("hidden","0") in ("0","false") for s in node.iter(P+"cNvPr")),"hidden object needs review")
    need(node.find(P+"timing") is None and node.find(P+"transition") is None,"animated slide")

def check_output(node,layout):
    visible(node)
    target={slot_index(ph):ph for ph in layout.iter(P+"ph")}
    seen=set()
    for ph in node.iter(P+"ph"):
        idx=slot_index(ph)
        need(idx not in seen and idx in target,"unbound or duplicate output placeholder")
        seen.add(idx)
        for key,default in (("type","obj"),("orient","horz"),("sz","full")):
            need(ph.get(key,default)==target[idx].get(key,default),f"output placeholder {idx}: {key} mismatch")
    for pr in node.iter(A+"bodyPr"):
        need(not pr.attrib and not len(pr),"local text frame override")
    for sp in node.iter(P+"sp"):
        need(sp.find("./"+P+"spPr/"+A+"xfrm") is None,"local geometry override")

def mapping(src,template,rows):
    layouts=list(available(template))
    need(len(src.pages)==len(rows)>0,"one mapping per original page")
    data=[]
    for page,row in zip(src.pages,rows):
        node=src.xml(page)
        check_plain_notes(src,page)
        need(not re.search(r"左上|左下|右上|右下|左图|右图|上图|下图|(?:top|bottom|upper|lower)[ -](?:left|right)",src.notes(page),re.I),"directional notes need visual review")
        need(not any(any(int(v)!=0 for v in box.attrib.values()) for box in node.iter(A+"srcRect")),"cropped image requires manual review")
        visible(node)
        need(all(t in {"notesSlide","slideLayout"} for t,_,_ in src.rels(page).values()),"special page relationship")
        old={k:v for k,v in slots(node)[0].items() if v}
        need(old and set(old)==set(row["map"]),"unmapped or absent source text")
        i=row["layout"]
        need(type(i) is int and 0<=i<len(layouts),"layout index")
        layout=layouts[i]
        target_by_idx={}
        layout_xml=template.xml(layout)
        master_xml=template.xml(template.target(layout,"slideMaster"))
        layout_text={slot_index(ph):sp for sp in layout_xml.findall("./"+P+"cSld/"+P+"spTree/"+P+"sp")
            for ph in sp.findall("./"+P+"nvSpPr/"+P+"nvPr/"+P+"ph")}
        for ph in layout_xml.iter(P+"ph"):
            idx=slot_index(ph)
            need(idx not in target_by_idx,"duplicate target index")
            target_by_idx[idx]=ph.get("type")
        sources={}
        for ph in node.iter(P+"ph"):
            idx=slot_index(ph)
            need(idx not in sources,"duplicate source placeholder index")
            sources[idx]=ph.get("type")
        seen={slot_index(v) for v in node.iter(P+"ph")}
        need(set(old)<=seen,"source slot missing declaration")
        expected={}
        source_offsets=offsets(node,page)
        mapped_offsets={}
        for key,val in row["map"].items():
            need(type(val) is int and 0<=val<0xffffffff,"target slot must be a nonnegative integer")
            skey=str(val)
            need(skey not in expected and skey in target_by_idx and skey in layout_text,"target text slot conflict, missing or unsupported")
            expected[skey]=old[key]
        roles={"title":"title","ctrTitle":"title","subTitle":"subtitle","body":"body","obj":"body"}
        src_layouts=[v for t,v,_ in src.rels(page).values() if t=="slideLayout"]
        need(len(src_layouts)==1,"ambiguous source layout")
        src_layout={}
        for ph in src.xml(src_layouts[0]).iter(P+"ph"):
            idx=slot_index(ph)
            need(idx not in src_layout,"duplicate source layout index")
            src_layout[idx]=ph.get("type")
        for key,val in row["map"].items():
            j=str(val)
            incoming=sources.get(key)
            need(key in src_layout,f"source has no corresponding layout placeholder at idx {key}")
            inherited=effective_kind(src_layout[key],key)
            outgoing=effective_kind(target_by_idx[j],j)
            need(inherited is not None,f"source idx {key} has no verified title role")
            need(outgoing is not None,f"target idx {j} has no verified title role")
            # Placeholder on a slide inherits the layout's same idx. A
            # conflicting explicit role cannot silently override that role.
            role=roles.get(incoming if incoming is not None else inherited)
            need(role and role==roles.get(inherited),f"source and its layout disagree at idx {key}")
            need(role==roles.get(outgoing),"semantic placeholder mismatch")
            width=verify_target_geometry(layout_text[j],template.size,j,outgoing,master_xml)
            width,defaults=usable_width(layout_text[j],width,outgoing,master_xml,j)
            mapped_offsets[j]=source_offsets[key]
            for num,values in enumerate(mapped_offsets[j],1):
                left,right,indent=(int(values.get(k,defaults.get(k,0))) for k in ("marL","marR","indent"))
                need(left>=0 and right>=0 and ("indent" not in values or left+indent>=0)
                     and left+right+max(indent,0)<width,
                     f"{page} placeholder {key}, paragraph {num}: margin does not fit target text area after insets")
        data.append((i,layout,expected,src.notes(page),mapped_offsets))
    return data

def build(template,data,out):
    from pptx import Presentation
    p=Presentation(template)
    need(len(p.slides)==0,"prepare a zero-slide target retaining all masters")
    layouts=[lay for m in p.slide_masters for lay in m.slide_layouts]
    for i,_,expected,notes,margins in data:
        page=p.slides.add_slide(layouts[i])
        for idx,paras in expected.items():
            shape=page.placeholders[int(idx)]
            shape.text="\n".join(paras)
            segments=shape.text_frame.paragraphs
            need(len(segments)==len(margins[idx]), "paragraph count changed")
            for para,settings in zip(segments,margins[idx]):
                if settings:
                    props=para._p.get_or_add_pPr()
                    for k,v in settings.items():props.set(k,v)
        if notes:page.notes_slide.notes_text_frame.text=notes
    with output_file(out) as fh:p.save(fh)

def main(mode,template,pptx=None,map_path=None,out=None):
    with Deck(template) as t:
        if mode=="list":
            return [{"layout":i,"part":part,"slots":[(slot_index(n),n.get("type"),effective_kind(n.get("type"),slot_index(n))) for n in t.xml(part).iter(P+"ph")]} for i,part in enumerate(available(t))]
        need(mode in ("build","audit"),"list target.pptx | build|audit target.pptx input.pptx mapping.json output.pptx")
        with Deck(pptx) as src:data=mapping(src,t,load(map_path))
        if mode=="build":build(template,data,out)
        with Deck(out) as d:
            need(d.size==t.size and len(d.pages)==len(data),"size or page count")
            report=[]
            for i,(part,(_,layout,expected,notes,margins)) in enumerate(zip(d.pages,data),1):
                master=t.target(layout,"slideMaster")
                needed=[t.fingerprint(n) for n in (layout,master,t.target(master,"theme"))]
                need(d.chain(part)==needed,f"page {i} layout/master/theme drift")
                tree=d.xml(part)
                check_output(tree,t.xml(layout))
                body,automatic=slots(tree)
                check_plain_notes(d,part)
                current={k:v for k,v in body.items() if v}
                need(current==expected and d.notes(part)==notes,f"page {i} content loss")
                observed=offsets(tree,part)
                for key,wanted in margins.items():
                    got=observed.get(key,[])
                    need(len(got)==len(wanted),f"page {i}, placeholder {key}: paragraph count")
                    for n,(a,b) in enumerate(zip(wanted,got),1):
                        need(a==b,f"page {i}, placeholder {key}, paragraph {n}: explicit margins {a} became {b}")
                report.append({"slide":i,"layout":layout,"occupied":list(current),"automatic_placeholders":automatic})
            return report
if __name__=="__main__":run(main)
