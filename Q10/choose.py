"""Propose layout bindings for a confirmed page order and allowed layout set.
All geometry is in EMU internally. Capacity estimates rank, never certify, a fit.
"""
from itertools import product
from pathlib import Path
import json, math, unicodedata
from deck import Deck, A, P, run, load, need
import adapt, native, editable

ROLE={"title":"title","ctrTitle":"title","subTitle":"subtitle","body":"body","obj":"body"}
def roles(root):
    result={}
    for ph in root.iter(P+"ph"):
        idx=adapt.slot_index(ph)
        need(idx not in result,"duplicate placeholder index")
        result[idx]=adapt.effective_kind(ph.get("type"),idx)
    return result

def content(src,part):
    node=src.xml(part)
    chart=editable.extract(src,part,node)
    f=native.frame(node)
    table=native.unpack(f) if f is not None else None
    layout=roles(src.xml(src.target(part,"slideLayout")))
    texts={k:ROLE[layout[k]] for k,v in adapt.slots(node)[0].items() if v and layout.get(k) in ROLE}
    objects=[]
    if chart:objects.append(("chart",chart["source"],chart["box"]))
    if table:objects.append(("table",table[0],table[1]))
    return texts,objects

def font_pt(sp,master,kind):
    # A rough metric only. Keep the template untouched.
    style="titleStyle" if ROLE.get(kind)=="title" else "bodyStyle"
    pts=32 if style=="titleStyle" else 22
    for parent in [master.find("./"+P+"txStyles/"+P+style),sp.find("./"+P+"txBody/"+A+"lstStyle")]:
        if parent is not None:
            for level in ["defPPr","lvl1pPr"]:
                prop=parent.find("./"+A+level+"/"+A+"defRPr")
                if prop is not None and prop.get("sz"):
                    pts=int(prop.get("sz"))/100
    need(pts>=1,"undersized text")
    return pts

def units(t):
    return sum(1.0 if unicodedata.east_asian_width(c) in "WF" else .3 if c in "ilI ,.:'" else .58 for c in t)

def costs(template,data,objects):
    i,part,texts,_,tab,boxes,_,_,chart=data
    layout=template.xml(part)
    master=template.xml(template.target(part,"slideMaster"))
    shape={adapt.slot_index(ph):s for s in layout.findall("./"+P+"cSld/"+P+"spTree/"+P+"sp")
           for ph in s.findall("./"+P+"nvSpPr/"+P+"nvPr/"+P+"ph")}
    kinds=roles(layout)
    widths={};crowd=[];omitted=0
    score=0.
    for idx,values in texts.items():
        w,h=boxes[idx][2:]
        kind=kinds[idx]
        net,default=adapt.usable_width(shape[idx],w,kind,master,idx)
        pts=font_pt(shape[idx],master,kind)
        height=0
        minimum_width=net/12700
        for v in values:
            mar=sum(int(v["margin"].get(k,default.get(k,"0"))) for k in ["marL","marR"])+max(0,int(v["margin"].get("indent",default.get("indent","0"))))
            inner=(net-mar)/12700
            minimum_width=min(minimum_width,inner)
            need(inner>0,"no net text width")
            height+=max(1,math.ceil(units(v["text"])*pts/inner))*pts*1.2
        widths[idx]=[round(minimum_width,2),round(h/12700,2)]
        pressure=(height+7.2)/(h/12700)
        if pressure>1:crowd.append("slot:"+idx)
        score+=(3 if ROLE[kind]=="title" else 1)*min(2,pressure)
    used=set(texts)
    if tab:
        used.add(tab["slot"])
        ratio=max((units(t)*18+14.4)/(col/12700) for row in tab["values"] for t,col in zip(row,tab["cols"]))
        if ratio>1 or min(tab["rows"])/12700<23:crowd.append("table")
        score+=ratio+23/(min(tab["rows"])/12700)
    if chart:
        used.add(chart["slot"])
        score+=180/(chart["box"][2]/12700)+115/(chart["box"][3]/12700)
    if len(objects)==2:
        # Do not reverse reading order when side-by-side objects migrate.
        def order(a,b):
            x,y,w,h=a
            s,t,r,q=b
            if x+w<=s:return -1
            if s+r<=x:return 1
            if y+h<=t:return -1
            if t+q<=y:return 1
            return 0
        before=order(objects[0][2],objects[1][2])
        after=order(chart["box"],tab["box"])
        need(before and before==after,"review original/target object order")
    omitted=sum(k not in used and v not in ("dt","ftr","sldNum","hdr") for k,v in kinds.items())
    return dict(score=round(score+2*omitted+20*len(crowd),4),unused=omitted,
                net_width_frame_height_pt=widths,inspect_first=crowd)

def options(src,part,t,allowed,locator):
    texts,objects=content(src,part)
    layouts=list(adapt.available(t))
    need(isinstance(allowed,list) and allowed and all(type(i) is int and 0<=i<len(layouts) for i in allowed)
         and len(set(allowed))==len(allowed),"supply distinct permitted layout numbers")
    feasible=[]
    failed=[]
    need(len(texts)==len(set(texts.values())),"two source text slots with the same role need an explicit map")
    for idx in allowed:
        try:
            target=roles(t.xml(layouts[idx]))
            choices=[[int(k) for k,v in target.items() if ROLE.get(v)==role] for role in texts.values()]
            choices+=[[int(k) for k,v in target.items() if v in ("obj","chart" if name=="chart" else "tbl")]
                      for name,_,_ in objects]
            need(all(choices) and len(choices)<=len(set().union(*map(set,choices))),"insufficient role-compatible slots")
            need(math.prod(map(len,choices))<=128,"ambiguous layout search; specify a manual mapping")
            errors=set()
            found=False
            for slots in product(*choices):
                if len(slots)!=len(set(slots)):continue
                row=dict(layout=idx,map=dict(zip(texts,slots)),locator=locator)
                for (kind,shape_id,_),slot in zip(objects,slots[len(texts):]):
                    row[kind]=dict(shape_id=shape_id,slot=slot)
                try:
                    data=adapt.mapping(src,t,[row],[part])[0]
                    result=costs(t,data,objects)
                    feasible.append(dict(binding=row,**result)); found=True
                except ValueError as e:
                    errors.add(str(e))
            if not found:failed.append(dict(layout=idx,reasons=sorted(errors) or ["slot collision"]))
        except ValueError as e:
            failed.append(dict(layout=idx,reasons=[str(e)]))
    feasible.sort(key=lambda o:o["score"])
    return dict(source=part,ranked=feasible,rejected=failed)

def prepare(template,dest):
    """Create a separate layout-only deck from an approved, plain sample template."""
    from pptx import Presentation
    from io import BytesIO
    from deck import R, output_file, sha
    from proof import prescreen
    def lineage(d):
        result=[]
        for layout in adapt.available(d):
            master=d.target(layout,"slideMaster")
            theme=d.target(master,"theme")
            result.append([d.fingerprint(z) for z in (layout,master,theme)])
        need(result,"no target layouts")
        return d.size,result
    with Deck(template) as inp:
        need(inp.pages,"target already has zero pages, use it directly")
        # Slide-specific presentation options must not outlive their slides.
        banned={"custShowLst","custShow","sectionLst","section","sldRange","sldRg","showPr","sldSyncPr"}
        need(not any(n.tag.rsplit("}",1)[-1] in banned for n in inp.main.iter()),"custom show or sections require a native template")
        if "ppt/presProps.xml" in inp.z.namelist():
            need(not any(n.tag.rsplit("}",1)[-1] in banned for n in inp.xml("ppt/presProps.xml").iter()),
                 "review presentation show options")
        before=lineage(inp)
        n=len(inp.pages)
        for part in inp.z.namelist():
            low=part.lower()
            need(not any(a in low for a in ("vbaproject","activex/","_xmlsignatures/","customxml/","comments/")),
                 "unsupported active, signed or annotated template")
            if part.endswith(".rels"):
                need(all(r.get("TargetMode","Internal")=="Internal" for r in inp.xml(part)),
                     "review external template relationships")
    p=Presentation(template)
    ids=p.slides._sldIdLst
    for i in list(ids):
        ids.remove(i)
        p.part.drop_rel(i.get(R+"id"))
    for rid,rel in list(p.part.package._rels.items()):
        if rel.reltype.endswith("/thumbnail"):
            # A thumbnail from an example slide can expose dropped material.
            p.part.package._rels.pop(rid)
    mem=BytesIO()
    p.save(mem)
    mem.seek(0)
    with Deck(mem) as d:
        need(not d.pages and not any(z.startswith(("ppt/slides/","ppt/notesSlides/","docProps/thumbnail."))
             for z in d.z.namelist()),"template contains surviving slide parts or preview")
        prescreen(d)
        need(lineage(d)==before,"template size or layout chain changed")
    with output_file(dest) as f:f.write(mem.getvalue())
    return dict(sample_pages_removed=n,layouts_retained=len(before[1]),
                output_sha256=sha(mem.getvalue()),review="Check metadata, fixed content and removed examples separately.")

def main(template,source,brief,folder=None):
    if template=="prepare" and folder is None:
        return prepare(source,brief)
    need(folder is not None,"prepare TEMPLATE OUT | TEMPLATE SOURCE BRIEF NEW_FOLDER")
    plan=load(brief)
    folder=Path(folder)
    report=[]
    groups={}
    with Deck(template) as t,Deck(source) as s:
        need(isinstance(plan,list) and len(plan)==len(s.pages)>0,"supply one brief per page")
        for i,(part,row) in enumerate(zip(s.pages,plan),1):
            try:
                need(isinstance(row,dict) and set(row)=={"layouts","locator"} and isinstance(row["locator"],str)
                     and row["locator"].strip(),"supply allowed layouts and material locator")
                choice=options(s,part,t,row["layouts"],row["locator"])
            except (KeyError,ValueError) as e:
                choice=dict(source=part,ranked=[],rejected=[dict(reasons=[str(e)])])
            choice["slide"]=i
            report.append(choice)
            if choice["ranked"]:
                best=choice["ranked"][0]["binding"]
                groups.setdefault(str(best["layout"]),[]).append(i)
    blocked=[c["slide"] for c in report if not c["ranked"]]
    folder.mkdir()
    def dump(name,v):
        (folder/name).write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding="utf8")
    dump("choices.json",dict(pages=report,blocked=blocked,same_layout=groups,
                             warning="Heuristic fit only. Confirm actual layout, order, content and PDF."))
    need(not blocked,"review pages "+str(blocked)+" in choices.json before building")
    dump("mapping.json",[c["ranked"][0]["binding"] for c in report])
    return dict(same_layout=groups,inspect_first=[c["slide"] for c in report if c["ranked"][0]["inspect_first"]],
                mapping="mapping.json",decisions="choices.json")
if __name__=="__main__":run(main)
