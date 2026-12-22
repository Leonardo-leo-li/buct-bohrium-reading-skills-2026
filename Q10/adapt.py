"""Map plain source placeholders into an actual target layout and check inheritance."""
from deck import Deck,need,load,run,lines,P,A,R,clean,output_file
import re,native,editable

def available(d):
    for m in d.main.find(P+"sldMasterIdLst"):
        master=d.rels("ppt/presentation.xml")[m.get(R+"id")][1]
        for n in d.xml(master).find(P+"sldLayoutIdLst"):
            yield d.rels(master)[n.get(R+"id")][1]

SAFE_TEXT_METADATA={"lang","altLang","dirty","smtClean","err","noProof"}

def text_metadata(node,context):
    if node is None:return None
    need(not (set(node.attrib)-SAFE_TEXT_METADATA) and not len(node) and not (node.text or "").strip(),
         context+": explicit text styling needs style-preserving migration")
    return dict(node.attrib)

def plain_paragraphs(sp,context):
    # No entire source pPr/rPr copy: unknown properties can override the target
    # font and color. Preserve only declared margins and language/proofing.
    bodies=sp.findall(P+"txBody")
    if not bodies:return []
    need(len(bodies)==1 and not bodies[0].attrib,context+": invalid text body")
    children=list(bodies[0])
    need([n.tag for n in children[:2]]==[A+"bodyPr",A+"lstStyle"] and
         all(not n.attrib and not len(n) for n in children[:2]),
         context+": local text frame or list style needs native editing")
    paras=[]
    for i,para in enumerate(children[2:],1):
        at=f"{context}, paragraph {i}"
        need(para.tag==A+"p" and not para.attrib and not (para.text or "").strip(),at+": unsupported paragraph")
        body=list(para)
        props=body.pop(0) if body and body[0].tag==A+"pPr" else None
        end=body.pop() if body and body[-1].tag==A+"endParaRPr" else None
        margin={};default=None;level=None
        if props is not None:
            need(not (set(props.attrib)-{"lvl","marL","marR","indent"}),at+": other local paragraph settings")
            need(not (props.text or "").strip() and [n.tag for n in props] in ([],[A+"defRPr"]),
                 at+": list, tabs, duplicate defaults or explicit spacing need native editing")
            level=props.get("lvl")
            need(level in (None,"0"),at+": nested paragraph needs native editing")
            default=text_metadata(props.find(A+"defRPr"),at)
            for k in ("marL","marR","indent"):
                if k in props.attrib:
                    n=int(props.get(k))
                    need((-51206400 if k=="indent" else 0)<=n<=51206400,at+": "+k+" out of range")
                    margin[k]=str(n)
        runs=[]
        for r in body:
            need(r.tag==A+"r" and not r.attrib and not (r.text or "").strip() and
                 [n.tag for n in r] in ([A+"t"],[A+"rPr",A+"t"]) and not len(r[-1]) and not r[-1].attrib,
                 at+": rich run, nested text or special formatting needs native editing")
            runs.append((r[-1].text or "",text_metadata(r.find(A+"rPr"),at)))
        raw="".join(s for s,_ in runs)
        need(raw==clean(raw) and not re.search(r"_x[0-9a-fA-F]{4}_",raw),
             at+": significant spaces, Unicode normalization or escape need exact-text migration")
        paras.append(dict(text=raw,runs=runs,properties=props is not None,level=level,
                          margin=margin,default=default,end=text_metadata(end,at)))
    texts=[row["text"] for row in paras]
    need(all(texts) or len(paras)<=1,context+": intentional blank paragraphs need preservation")
    if len(paras)==1 and not texts[0] and not (
            paras[0]["properties"] or paras[0]["end"] is not None or paras[0]["runs"]):
        return []
    return paras

def plain_lines(paras):return [p["text"] for p in paras if p["text"]]

def write_paragraphs(tf,paras):
    tf.clear()
    for i,entry in enumerate(paras):
        p=tf.add_paragraph() if i else tf.paragraphs[0]
        q=p._p
        if entry["properties"]:
            pr=q.get_or_add_pPr()
            if entry["level"] is not None:pr.set("lvl",entry["level"])
            for k,v in entry["margin"].items():pr.set(k,v)
            if entry["default"] is not None:pr.get_or_add_defRPr().attrib.update(entry["default"])
        for value,attr in entry["runs"]:
            r=p.add_run();r.text=value
            if attr is not None:r._r.get_or_add_rPr().attrib.update(attr)
        if entry["end"] is not None:q.get_or_add_endParaRPr().attrib.update(entry["end"])

def check_plain_notes(deck,page):
    part=deck.target(page,"notesSlide",True)
    if not part:return []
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
        paras=plain_paragraphs(bodies[0],page+" notes")
        need(not any(p["margin"] for p in paras),page+": indented notes need native editing")
        return paras
    return []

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
        paras=plain_paragraphs(sp,"placeholder "+idx)
        need(not paras or plain_lines(paras),"empty placeholder with explicit metadata needs native review")
        result[idx]=paras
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

def target_box(shape,size,idx,kind,master):
    xfrm=shape.find("./"+P+"spPr/"+A+"xfrm")
    scope="layout"
    if xfrm is None:
        # Plain text placeholders inherit this effective geometry by type;
        # do not assume the layout and master use the same idx.
        base_kind={"title":"title","ctrTitle":"title","body":"body","obj":"body","subTitle":"body",
                   "dt":"dt","ftr":"ftr","sldNum":"sldNum","hdr":"hdr"}.get(kind)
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
    return (x,y,w,h)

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

def slide_theme(node):
    need(not any(True for _ in node.iter(P+"bg")), "slide background override needs native review")
    overrides=node.findall(P+"clrMapOvr")
    need(len(overrides)<=1 and all(not o.attrib and len(o)==1 and o[0].tag==A+"masterClrMapping"
         and not len(o[0]) and not o[0].attrib for o in overrides),
         "slide color mapping is not inherited")

def check_output(node,layout):
    visible(node)
    slide_theme(node)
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
        props=sp.findall(P+"spPr")
        need(len(props)==1 and not props[0].attrib and not len(props[0]) and sp.find(P+"style") is None,
             "local placeholder paint/style override")

def mapping(src,template,rows,pages=None):
    pages=src.pages if pages is None else pages
    layouts=list(available(template))
    need(len(pages)==len(rows)>0,"one mapping per original page")
    data=[]
    for page,row in zip(pages,rows):
        need(isinstance(row,dict) and not set(row)-{"map","layout","locator","chart","table"}, "unknown mapping field")
        node=src.xml(page)
        notes=check_plain_notes(src,page)
        need(not re.search(r"左上|左下|右上|右下|左图|右图|上图|下图|(?:top|bottom|upper|lower)[ -](?:left|right)",src.notes(page),re.I),"directional notes need visual review")
        need(not any(any(int(v)!=0 for v in box.attrib.values()) for box in node.iter(A+"srcRect")),"cropped image requires manual review")
        visible(node)
        slide_theme(node)
        need(all(t in {"notesSlide","slideLayout","chart"} for t,_,_ in src.rels(page).values()),"special page relationship")
        ids=[int(n.get("id")) for n in node.iter(P+"cNvPr")]
        need(len(ids)==len(set(ids)),"duplicate shape id")
        all_slots=[slot_index(ph) for ph in node.iter(P+"ph")]
        need(len(set(all_slots))==len(all_slots),"duplicate source placeholder index")
        chart_src=editable.extract(src,page,node)
        f=native.frame(node)
        if f is not None:
            original=list(f.iter(P+"ph"))
            need(len(original)<=1 and all(ph.get("type","obj") in ("obj","tbl") for ph in original),
                 "ambiguous table role")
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
        boxes={}
        def geometry(sp,idx,kind):return target_box(sp,template.size,idx,kind,master_xml)
        visible(layout_xml);visible(master_xml)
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
            boxes[j]=geometry(layout_text[j],j,outgoing)
            width=boxes[j][2]
            width,defaults=usable_width(layout_text[j],width,outgoing,master_xml,j)
            for num,paragraph in enumerate(expected[j],1):
                values=paragraph["margin"]
                left,right,indent=(int(values.get(k,defaults.get(k,0))) for k in ("marL","marR","indent"))
                need(left>=0 and right>=0 and left+indent>=0
                     and left+right+max(indent,0)<width,
                     f"{page} placeholder {key}, paragraph {num}: margin does not fit target text area after insets")
        tab=native.plan(f,row.get("table"),template,layout_text,expected,boxes,geometry)
        chart=editable.plan(chart_src,row.get("chart"),layout_text,
                            set(expected)|({tab["slot"]} if tab else set()),
                            dict(boxes,**({tab["slot"]:tab["box"]} if tab else {})),geometry)
        used=set(expected)|{o["slot"] for o in (chart,tab) if o}
        for obj in (chart,tab):native.protect(obj,layout_xml,master_xml,used,geometry)
        for idx,b in boxes.items():
            x,y,w,h=b
            need(all(x+w<=a or a+c<=x or y+h<=b1 or b1+d<=y
                     for j,(a,b1,c,d) in boxes.items() if j!=idx),"overlapping text slots")
            native.protect({"slot":idx,"box":b},layout_xml,master_xml,used,geometry)
        locator=row.get("locator")
        need(locator is None or isinstance(locator,str) and locator.strip(),"empty locator")
        data.append((i,layout,expected,notes,tab,boxes,page,locator,chart))
    return data

def build(template,data,out,src=None):
    from pptx import Presentation
    p=Presentation(template)
    need(len(p.slides)==0,"prepare a zero-slide target retaining all masters")
    layouts=[lay for m in p.slide_masters for lay in m.slide_layouts]
    for i,_,expected,notes,tab,_,_,_,chart in data:
        page=p.slides.add_slide(layouts[i])
        for idx,paras in expected.items():write_paragraphs(page.placeholders[int(idx)].text_frame,paras)
        native.place(page,tab)
        editable.place(page,chart,src)
        if notes:write_paragraphs(page.notes_slide.notes_text_frame,notes)
    with output_file(out) as fh:p.save(fh)

def main(mode,template,pptx=None,map_path=None,out=None):
    with Deck(template) as t:
        if mode=="list":
            return [{"layout":i,"part":part,"slots":[(slot_index(n),n.get("type"),effective_kind(n.get("type"),slot_index(n))) for n in t.xml(part).iter(P+"ph")]} for i,part in enumerate(available(t))]
        need(mode in ("build","audit"),"list target.pptx | build|audit target.pptx input.pptx mapping.json output.pptx")
        with Deck(pptx) as src:
            data=mapping(src,t,load(map_path))
            if mode=="build":build(template,data,out,src)
        with Deck(out) as d:
            need(d.size==t.size and len(d.pages)==len(data),"size or page count")
            report=[];seen=set()
            for i,(part,(_,layout,expected,notes,tab,boxes,src_page,locator,chart)) in enumerate(zip(d.pages,data),1):
                master=t.target(layout,"slideMaster")
                needed=[t.fingerprint(n) for n in (layout,master,t.target(master,"theme"))]
                need(d.chain(part)==needed,f"page {i} layout/master/theme drift")
                tree=d.xml(part)
                ids=[int(n.get("id")) for n in tree.iter(P+"cNvPr")]
                need(len(ids)==len(set(ids)),"duplicate output shape ID")
                need(all(k in {"notesSlide","slideLayout","chart"} for k,_,_ in d.rels(part).values()),"unexpected slide link")
                editable.verify(d,part,tree,chart,seen)
                native.verify(d,tree,tab)
                check_output(tree,t.xml(layout))
                body,automatic=slots(tree)
                got_notes=check_plain_notes(d,part)
                current={k:plain_lines(v) for k,v in body.items() if v}
                note_text="\n".join(plain_lines(notes))
                need(current=={k:plain_lines(v) for k,v in expected.items()} and
                     "\n".join(plain_lines(got_notes))==note_text,f"page {i} content loss")
                for key,wanted in expected.items():
                    need(body[key]==wanted,f"page {i}, placeholder {key}: explicit margins, runs or text metadata changed")
                need(got_notes==notes,f"page {i}: notes runs or text metadata changed")
                report.append(dict(slide=i,source_slide=src_page,locator_unverified=locator,
                                    layout=layout,occupied=list(current),automatic_placeholders=automatic,
                                    slots=current,boxes_emu=boxes,notes=note_text,table=tab,chart=chart))
            return report
if __name__=="__main__":run(main)
