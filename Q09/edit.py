"""Guard one-run text edits with a slide id, shape id and exact preimage."""
from deck import Deck,need,load,run,clean,P,A,output_file
from zipfile import ZipFile
from collections import Counter
import unicodedata

def hidden(page,sp=None):
    # Only explicit OOXML flags; not a proof of visibility or unobscured rendering.
    if sp is None:
        raw=page.get("show","true")
        return {"false":True,"0":True,"true":False,"1":False}.get(raw)
    nv=sp.find("./"+P+"nvSpPr/"+P+"cNvPr")
    if nv is None:return None
    raw=nv.get("hidden","false")
    return {"false":False,"0":False,"true":True,"1":True}.get(raw)


def shape(page,sid):
    tree=page.find("./"+P+"cSld/"+P+"spTree")
    need(tree is not None,"missing slide shapes")
    sid=str(sid)
    need(sum(p.get("id")==sid for p in tree.iter(P+"cNvPr"))==1,
         "shape id missing or ambiguous across slide")
    matches=[s for s in tree.findall(P+"sp")
             if s.find("./"+P+"nvSpPr/"+P+"cNvPr") is not None
             and s.find("./"+P+"nvSpPr/"+P+"cNvPr").get("id")==sid]
    need(len(matches)==1,"shape missing, grouped or ambiguous")
    return matches[0]

def checked(sp,expect):
    need(len(list(sp.iter(A+"p")))==1 and not list(sp.iter(A+"br")),"multiline target requires paragraph-level edit")
    need(not list(sp.iter(A+"hlinkClick")),"preserve linked text with a link-aware editor")
    ts=list(sp.iter(A+"t"))
    need(len(ts)==1 and ts[0].text==expect,"single-run original or replacement mismatch")
    need(sp.find(".//"+A+"fld") is None,"fields require manual edit")
    return ts[0]

def _screen_cells(text):
    # Conservative preflight for ordinary Latin/CJK strings; not rendered width.
    need(not any(unicodedata.category(c)[0] in {"C","M"} or unicodedata.category(c) in {"Zl","Zp"} for c in text),
         "complex text requires renderer-assisted editing")
    return sum(2 if unicodedata.east_asian_width(c) in {"F","W","A"} else 1 for c in text)

def preflight_replacement(old,new):
    need(len(new)<=len(old) and _screen_cells(new)<=_screen_cells(old),
         "replacement grows without measured fit; use renderer-assisted editing")
    # Even a shorter word can be wider in proportional fonts: render separately.

def plan(source,jobs):
    idx={}
    need(jobs,"empty edit request")
    for j in jobs:
        k=(str(j["slide_id"]),str(j["shape_id"]))
        need(k[0] in source.ids and k not in idx,"slide id or duplicate edit")
        need(j["old"]!=j["new"] and j["new"].strip() and not any(s in j["new"] for s in "\n\t\r"),"one different line required")
        need(j["new"]==j["new"].strip(),"replacement has leading or trailing whitespace")
        preflight_replacement(j["old"],j["new"])
        page=source.xml(source.pages[source.ids.index(k[0])])
        chosen=shape(page,k[1])
        need(hidden(page) is False and hidden(page,chosen) is False,
             "hidden slide or shape, or unknown visibility flag; use native workflow")
        checked(chosen,j["old"])
        idx[k]=j
    return idx

def patch(src,edits,out):
    from lxml import etree as ET
    changed={}
    for (sid,shapeid),job in edits.items():
        name=src.pages[src.ids.index(sid)]
        if name not in changed:
            changed[name]=ET.fromstring(src.z.read(name),parser=ET.XMLParser(resolve_entities=False,no_network=True))
        checked(shape(changed[name],shapeid),job["old"]).text=job["new"]
    with output_file(out) as fh,ZipFile(fh,"w",compression=8) as z:
        for part in src.z.namelist():
            if part in changed:
                data=ET.tostring(changed[part],encoding="UTF-8",xml_declaration=True,standalone=True)
            else:data=src.z.read(part)
            z.writestr(part,data)

def verify(src,d,edits):
    need(src.ids==d.ids and src.size==d.size and src.pages==d.pages,"page identity or geometry changed")
    changed={src.pages[src.ids.index(sid)] for sid,_ in edits}
    need(set(src.z.namelist())==set(d.z.namelist()),"part set changed")
    for part in set(src.z.namelist())-changed:
        need(src.z.read(part)==d.z.read(part),"protected part changed: "+part)
    for sid,part in zip(d.ids,d.pages):
        if part not in changed:continue
        current=d.xml(part)
        for (s,shapeid),job in edits.items():
            if s==sid:checked(shape(current,shapeid),job["new"]).text=job["old"]
        need(src.fingerprint(part)==d.fingerprint(part,current),"other content changed in "+part)
    return {"edits":len(edits),"changed_pages":len(changed),"preserved_parts":len(src.z.namelist())-len(changed)}

def preview(sp):
    out=[]
    for p in sp.iter(A+"p"):
        parts=[""]
        for n in p.iter():
            if n.tag==A+"br":parts.append("")
            elif n.tag==A+"t":parts[-1]+=n.text or ""
        out.append("\n".join(clean(s) for s in parts))
    return out


def list_item(page,sp,counts):
    # Display keeps real break positions; only old_exact is an editable preimage.
    nv=sp.find("./"+P+"nvSpPr/"+P+"cNvPr")
    sid=nv.get("id") if nv is not None else None
    item={"shape_id":sid,"explicit_shape_hidden":hidden(page,sp),
          "paragraphs":preview(sp),"old_exact":None}
    if hidden(page) is not False or hidden(page,sp) is not False or sid is None or counts[sid]!=1:
        return item
    t=sp.find(".//"+A+"t")
    if t is not None and t.text is not None:
        try:
            text=checked(sp,t.text).text
            _screen_cells(text)
        except ValueError:
            return item
        item["old_exact"]=text
    return item

def main(mode,pptx,plan_path=None,out=None):
    with Deck(pptx) as src:
        need(not any(s.startswith("_xmlsignatures/") for s in src.z.namelist()),"signed files unsupported")
        if mode=="list":
            rows=[]
            for i,(sid,part) in enumerate(zip(src.ids,src.pages),1):
                page=src.xml(part)
                tree=page.find("./"+P+"cSld/"+P+"spTree")
                counts=Counter(n.get("id") for n in tree.iter(P+"cNvPr")) if tree is not None else Counter()
                items=[list_item(page,sp,counts) for sp in tree.findall(P+"sp")] if tree is not None else []
                rows.append({"index":i,"slide_id":sid,"explicit_slide_hidden":hidden(page),"items":items})
            return rows
        need(mode in ("edit","audit"),"list input.pptx | edit|audit input.pptx plan.json output.pptx")
        edits=plan(src,load(plan_path))
        if mode=="edit":patch(src,edits,out)
        with Deck(out) as d:return verify(src,d,edits)
if __name__=="__main__":run(main)
