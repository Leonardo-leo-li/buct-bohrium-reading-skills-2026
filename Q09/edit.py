"""Guard a single run within plain one-paragraph shapes with a slide id, shape id and exact preimage."""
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

def plain_runs(sp):
    need(len(list(sp.iter(A+"p")))==1 and not list(sp.iter(A+"br")), "multiline target requires paragraph-level edit")
    need(not any(n.tag in (A+"hlinkClick",A+"hlinkMouseOver",A+"hlinkHover") for n in sp.iter()), "linked text requires native editing")
    p=sp.find("./"+P+"txBody/"+A+"p")
    need(p is not None and all(n.tag in (A+"pPr", A+"r", A+"endParaRPr") for n in p), "fields/complex content require native editing")
    nodes=[]
    for r in p.findall(A+"r"):
        need([n.tag for n in r] in ([A+"t"],[A+"rPr",A+"t"]) and not len(r[-1]) and r[-1].text, "complex or empty run")
        _screen_cells(r[-1].text)
        nodes.append(r[-1])
    need(nodes and nodes==list(sp.iter(A+"t")), "unexpected text outside runs")
    return nodes

def checked(sp,job,after=False):
    nodes=plain_runs(sp)
    if len(nodes)==1:
        need("run_index" not in job and "runs_before" not in job, "single run requires old/new only")
        i=0
        values=[job["old"]]
    else:
        values=job.get("runs_before")
        i=job.get("run_index")
        need(type(i) is int and 0<=i<len(nodes) and isinstance(values,list) and len(values)==len(nodes)
             and values[i]==job["old"], "select one run by zero-based run_index and complete runs_before")
        need(job["old"]==job["old"].strip(), "preserve boundary spaces via native editing")
        values=values.copy()
    if after:values[i]=job["new"]
    need([n.text for n in nodes]==values, "exact run context mismatch")
    return nodes[i]

def _screen_cells(text):
    # Conservative preflight for ordinary Latin/CJK strings; not rendered width.
    need(not any(unicodedata.category(c)[0] in {"C","M"} or unicodedata.category(c) in {"Zl","Zp"} for c in text),
         "complex text requires renderer-assisted editing")
    return sum(2 if unicodedata.east_asian_width(c) in {"F","W","A"} else 1 for c in text)

def preflight_replacement(old,new):
    need(len(new)<=len(old) and _screen_cells(new)<=_screen_cells(old),
         "replacement grows without measured fit; use renderer-assisted editing")
    # Even a shorter word can be wider in proportional fonts: render separately.

# Deliberately narrow local shortcut. Unknown relationship/content types
# go to native review; a familiar filename is not an admission signal.
REL_OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
REL_PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships/"
REL_TAG = "{" + REL_PACKAGE.rstrip("/") + "}"
CTYPE_TAG = "{http://schemas.openxmlformats.org/package/2006/content-types}"
PML = "application/vnd.openxmlformats-officedocument.presentationml."
DOC = "application/vnd.openxmlformats-officedocument."
PKG = "application/vnd.openxmlformats-package."
EDIT_REL_TYPES = {
    REL_OFFICE + name for name in (
        "officeDocument", "slide", "slideLayout", "slideMaster", "notesSlide",
        "notesMaster", "handoutMaster", "theme", "themeOverride", "presProps",
        "viewProps", "tableStyles", "printerSettings", "extended-properties",
        "custom-properties", "image", "comments", "commentAuthors", "tags",
    )
} | {REL_PACKAGE + "metadata/" + name for name in ("core-properties", "thumbnail")}
EDIT_CONTENT_TYPES = {
    PML + name.lower() + "+xml" for name in (
        "presentation.main", "slide", "slideLayout", "slideMaster", "notesSlide",
        "notesMaster", "handoutMaster", "presProps", "viewProps", "tableStyles",
        "comments", "commentAuthors", "tags",
    )
} | {
    PML + "printersettings", DOC + "theme+xml", DOC + "themeoverride+xml",
    DOC + "extended-properties+xml", DOC + "custom-properties+xml",
    PKG + "core-properties+xml", PKG + "relationships+xml",
    "application/xml", "text/xml", "image/png", "image/jpeg", "image/gif",
    "image/bmp", "image/tiff",
}
OBJECT_NODES = {P + name for name in ("oleObj", "control", "controls", "contentPart")}

def prescreen_package(d):
    # Reject obvious object parts, then inspect declarations and presentation
    # markup too. This is a workflow guard, not a sandbox for untrusted input.
    for n in d.z.namelist():
        name=n.lower()
        if name.endswith("/"):
            continue
        need(not any(s in name for s in ("vbaproject","activex/","embeddings/","_xmlsignatures/")),
             "active, embedded or signed content: use the native review route")
        if name.endswith(".rels"):
            root=d.xml(n)
            need(root.tag==REL_TAG+"Relationships","unrecognized relationships metadata; use native review")
            for rel in root:
                need(rel.get("TargetMode","Internal")=="Internal" and ":" not in rel.get("Target","")
                     and not rel.get("Target","").startswith(("//","\\")),
                     "external relationship: use the native review route")
                need(rel.tag==REL_TAG+"Relationship" and rel.get("Type") in EDIT_REL_TYPES,
                     "unsupported relationship type; use the native review route")
    root=d.xml("[Content_Types].xml")
    need(root.tag==CTYPE_TAG+"Types","unrecognized content type metadata; use native review")
    for ct in root:
        val=ct.get("ContentType","").lower()
        need("macroenabled" not in val and "vba" not in val,"macro-capable document unsupported")
        need(ct.tag in {CTYPE_TAG+"Default",CTYPE_TAG+"Override"} and val in EDIT_CONTENT_TYPES,
             "unsupported content type; use the native review route")
    for n in d.z.namelist():
        if n.lower().startswith("ppt/") and n.lower().endswith(".xml"):
            need(not any(e.tag in OBJECT_NODES for e in d.xml(n).iter()),
                 "embedded OLE, control or content object markup; use the native review route")


def editable_page(d,part):
    # The XML tree comparison does not retain comments/PIs; fail closed on
    # these edited pages rather than accepting a change we cannot account for.
    from xml.parsers import expat
    page=d.xml(part)
    parser=expat.ParserCreate()
    def unsupported(*_):
        raise ValueError("XML comment or processing instruction on edited page; use native review")
    parser.CommentHandler=parser.ProcessingInstructionHandler=unsupported
    parser.Parse(d.z.read(part),True)
    return page

def plan(source,jobs):
    idx={}
    need(jobs,"empty edit request")
    for j in jobs:
        k=(str(j["slide_id"]),str(j["shape_id"]))
        need(k[0] in source.ids and k not in idx,"slide id or duplicate edit")
        need(j["old"]!=j["new"] and j["new"].strip() and not any(s in j["new"] for s in "\n\t\r"),"one different line required")
        need(j["new"]==j["new"].strip(),"replacement has leading or trailing whitespace")
        preflight_replacement(j["old"],j["new"])
        page=editable_page(source,source.pages[source.ids.index(k[0])])
        chosen=shape(page,k[1])
        need(hidden(page) is False and hidden(page,chosen) is False,
             "hidden slide or shape, or unknown visibility flag; use native workflow")
        checked(chosen,j)
        idx[k]=j
    return idx

def patch(src,edits,out):
    from lxml import etree as ET
    changed={}
    for (sid,shapeid),job in edits.items():
        name=src.pages[src.ids.index(sid)]
        if name not in changed:
            changed[name]=ET.fromstring(src.z.read(name),parser=ET.XMLParser(resolve_entities=False,no_network=True))
        checked(shape(changed[name],shapeid),job).text=job["new"]
    with output_file(out) as fh,ZipFile(fh,"w",compression=8) as z:
        for part in src.z.namelist():
            if part in changed:
                data=ET.tostring(changed[part],encoding="UTF-8",xml_declaration=True,standalone=True)
            else:data=src.z.read(part)
            z.writestr(part,data)

def verify(src,d,edits):
    prescreen_package(src);prescreen_package(d)
    need(src.ids==d.ids and src.size==d.size and src.pages==d.pages,"page identity or geometry changed")
    changed={src.pages[src.ids.index(sid)] for sid,_ in edits}
    need(set(src.z.namelist())==set(d.z.namelist()),"part set changed")
    for part in set(src.z.namelist())-changed:
        need(src.z.read(part)==d.z.read(part),"protected part changed: "+part)
    for sid,part in zip(d.ids,d.pages):
        if part not in changed:continue
        current=editable_page(d,part)
        for (s,shapeid),job in edits.items():
            if s==sid:checked(shape(current,shapeid),job,after=True).text=job["old"]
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
    # Display keeps real break positions; exact runs keep spaces that preview omits.
    nv=sp.find("./"+P+"nvSpPr/"+P+"cNvPr")
    sid=nv.get("id") if nv is not None else None
    item={"shape_id":sid,"explicit_shape_hidden":hidden(page,sp),
          "paragraphs":preview(sp),"old_exact":None}
    if hidden(page) is not False or hidden(page,sp) is not False or sid is None or counts[sid]!=1:
        return item
    try: texts=[n.text for n in plain_runs(sp)]
    except ValueError:return item
    if len(texts)==1:item["old_exact"]=texts[0]
    else:item["runs_before"]=texts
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
        prescreen_package(src)
        edits=plan(src,load(plan_path))
        if mode=="edit":patch(src,edits,out)
        with Deck(out) as d:return verify(src,d,edits)
if __name__=="__main__":run(main)
