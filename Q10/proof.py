"""Fresh, local Impress export and text-region checks for trusted presentations."""
from deck import Deck,P,A,R,clean,need,run,sha
from adapt import main as audit, target_box
import editable
from pathlib import Path
import os, re, shutil, subprocess, tempfile

def inventory(pptx):
    with Deck(pptx) as d:
        return [dict(page=k,source_part=p,notes=d.notes(p),shapes=[
            dict(shape_id=int(sp.get("id")),name=sp.get("name"),
                 placeholder_idx=ph.get("idx","0") if ph is not None else None,
                 native_chart=obj.find(".//"+editable.C+"chart") is not None,
                 native_table=obj.find(".//"+A+"tbl") is not None)
            for obj in d.xml(p).find("./"+P+"cSld/"+P+"spTree")
            if obj.tag in (P+"sp",P+"graphicFrame")
            for sp in [obj.find(".//"+P+"cNvPr")] for ph in [obj.find(".//"+P+"ph")]])
            for k,p in enumerate(d.pages,1)]

def targets(row):
    for idx,box in row["boxes_emu"].items():
        yield "slot:"+idx,box," ".join(row["slots"][idx])
    if row.get("chart"):
        yield "chart",row["chart"]["box"],None
    t=row["table"]
    if t:
        x0,y,_,_=t["box"]
        for r,h in enumerate(t["rows"]):
            x=x0
            for c,w in enumerate(t["cols"]):
                yield f"table:{r+1},{c+1}",(x,y,w,h),t["values"][r][c]
                x+=w
            y+=h

def fixed_regions(template,row):
    """Bind only visible, standalone text from the selected template chain."""
    layout=row["layout"]
    master=template.target(layout,"slideMaster")
    occupied={name:box for name,box,_ in targets(row)}
    results=[]
    for kind,part in (("layout",layout),("master",master)):
        root=template.xml(part)
        tree=root.find("./"+P+"cSld/"+P+"spTree")
        ids=[p.get("id","") for p in tree.iter(P+"cNvPr")]
        need(all(re.fullmatch(r"[0-9]{1,10}",v) and int(v)<=0xffffffff for v in ids)
             and len(ids)==len({int(v) for v in ids}),
             kind+" template shape IDs are ambiguous; visual review required")
        for shape in tree:
            if not any((t.text or "").strip() for t in shape.iter(A+"t")):continue
            if shape.tag==P+"sp" and shape.find("./"+P+"nvSpPr/"+P+"nvPr/"+P+"ph") is not None:
                # Prompt text and dynamic placeholders are not a whitelist. If
                # exported, they still have to match an already bound region.
                continue
            detail=kind+" template text requires native visual review"
            need(shape.tag==P+"sp" and not any(x.tag in {A+"fld",A+"br",A+"prstTxWarp"} or
                 any(a.startswith(R) for a in x.attrib) for x in shape.iter()),detail)
            ident=shape.find("./"+P+"nvSpPr/"+P+"cNvPr")
            need(ident is not None and ident.get("hidden","0") in ("0","false") and
                 ident.get("id","").isdigit(),detail)
            shape_id=int(ident.get("id"))
            name=f"fixed:{kind}:{shape_id}"
            need(shape.find("./"+P+"spPr/"+A+"xfrm") is not None,detail+" (missing geometry)")
            body=shape.find(P+"txBody")
            need(body is not None,detail)
            props=body.find(A+"bodyPr")
            need(props is not None and props.get("vert","horz")=="horz" and
                 props.get("rot","0")=="0" and props.get("numCol","1")=="1",detail)
            paragraphs=[]
            consumed=0
            for p in body.findall(A+"p"):
                texts=p.findall("./"+A+"r/"+A+"t")
                raw="".join(t.text or "" for t in texts)
                need(clean(raw)==re.sub(r" +"," ",raw) and not re.search(r"_x[0-9A-Fa-f]{4}_",raw),detail)
                if raw:paragraphs.append(clean(raw))
                consumed+=len(texts)
            need(bool(paragraphs) and consumed==len(list(shape.iter(A+"t"))),detail)
            x,y,w,h=target_box(shape,template.size,str(shape_id),None,root)
            need(all(x+w<=a or a+c<=x or y+h<=b or b+d<=y for a,b,c,d in occupied.values()),
                 detail+" (overlap with content or another fixed region)")
            occupied[name]=(x,y,w,h)
            results.append((name,(x,y,w,h)," ".join(paragraphs),part,shape_id))
    return results

def _cjk(c):
    return ("\u3040"<=c<="\u30ff" or "\u3400"<=c<="\u9fff" or
            "\uf900"<=c<="\ufaff" or "\U00020000"<=c<="\U000323af" or
            "\uac00"<=c<="\ud7af")

def _pdf_text_matches(want,got):
    if want==got:return True
    # The audited OOXML retains the authored text. Permit one PDF extraction
    # separator only at an originally unspaced CJK/ASCII alphanumeric join.
    # No changes inside numbers, Latin units, punctuation or authored spaces.
    def latin(c):return c.isascii() and c.isalnum()
    pattern=[]
    for i,c in enumerate(want):
        if i:
            a=want[i-1]
            if (_cjk(a) and latin(c)) or (latin(a) and _cjk(c)):
                pattern.append(" ?")
        pattern.append(re.escape(c))
    return bool(re.fullmatch("".join(pattern),got))

def painted_table(page, table, protected, which):
    """Bind the visible opaque cell-fill grid in a fresh LibreOffice PDF."""
    from fitz import Rect
    from math import isfinite
    tol = 0.65
    x0, y0, _, _ = (v / 12700 for v in table["box"])
    edges = [x0]
    for w in table["cols"]:
        edges.append(edges[-1] + w / 12700)
    cols = [[] for _ in table["cols"]]
    for d in page.get_drawings():
        if d.get("type") not in ("f", "fs") or d.get("fill_opacity") != 1:
            continue
        r = Rect(d["rect"])
        if r.is_empty or not all(isfinite(v) for v in r):
            continue
        # An axis-aligned filled rectangle only, never a path's loose envelope.
        item = d["items"]
        rectangle = (len(item) == 1 and item[0][0] == "re")
        if not rectangle and len(item) == 4 and all(i[0] == "l" for i in item):
            expect = {(round(x, 3), round(y, 3)) for x in (r.x0, r.x1) for y in (r.y0, r.y1)}
            rectangle = all(item[j][-1] == item[(j+1)%4][1] for j in range(4)) and {
                (round(pt.x, 3), round(pt.y, 3)) for _, a, b in item for pt in (a,b)} == expect
            rectangle = rectangle and all(a.x == b.x or a.y == b.y for _,a,b in item)
        if not rectangle:
            continue
        for i, (left,right) in enumerate(zip(edges, edges[1:])):
            if abs(r.x0-left) <= tol and abs(r.x1-right) <= tol:
                cols[i].append((r.y0,r.y1,r.x0,r.x1))
    starts, ends, lefts, rights = [], [], [], []
    y = y0
    for _ in table["rows"]:
        slices = []
        for fits in cols:
            at = [cell for cell in fits if abs(cell[0]-y) <= tol]
            need(len(at)==1, "page "+which+": rendered table grid is missing or ambiguous; inspect PDF")
            slices.append(at[0])
        upper, lower, left, right = list(zip(*slices))
        need(max(upper)-min(upper)<=tol and max(lower)-min(lower)<=tol and min(lower)>y+tol,
             "page "+which+": rendered table rows are inconsistent; inspect PDF")
        starts.append(min(upper));ends.append(max(lower));y=max(lower)
        lefts.append(min(left));rights.append(max(right))
    # Reject any aligned extension of the grid beyond the expected row count.
    need(not any(abs(cell[0]-y)<=tol for fits in cols for cell in fits),
         "page "+which+": extra aligned fill at rendered table edge; inspect PDF")
    rect = Rect(min(lefts),min(starts),max(rights),max(ends))
    need((page.rect+(-tol,-tol,tol,tol)).contains(rect),
         "page "+which+": rendered table leaves canvas")
    for key, box in protected:
        intersection=rect & box
        need(intersection.is_empty or min(intersection.width,intersection.height)<=0.1,
             "page "+which+": rendered table overlaps "+key)
    return dict(bounds_pt=[round(v,3) for v in rect],rows=len(starts),method="OPAQUE_CELL_FILL_GRID")

def check(page,row,size,fixed=()):
    from fitz import Rect, TEXT_ACCURATE_BBOXES
    which=str(row["slide"])
    need(page.rotation==0 and abs(page.rect.width-size[0]/12700)<=0.5 and
         abs(page.rect.height-size[1]/12700)<=0.5,"page "+which+": rotation or canvas mismatch")
    regions={}
    for name,(x,y,w,h),expected in list(targets(row))+[obj[:3] for obj in fixed]:
        rect=Rect(x/12700,y/12700,(x+w)/12700,(y+h)/12700)
        regions[name]=(rect,expected,[])
    table_geometry=(painted_table(page,row["table"],[(k,v[0]) for k,v in regions.items() if not k.startswith("table:")],which)
                    if row["table"] else None)
    observed={}
    fonts=set()
    line_id=0
    for block in page.get_text("dict",flags=TEXT_ACCURATE_BBOXES)["blocks"]:
        for line in block.get("lines",[]):
            line_id+=1
            previous=None
            for span in line["spans"]:
                text=span["text"]
                if not text.strip():continue
                r=Rect(span["bbox"])
                need(not r.is_empty and page.rect.contains(r),"page "+which+": text leaves canvas")
                found=[k for k,(box,_,_) in regions.items() if (box+(-1,-1,1,1)).contains(r)]
                need(len(found)==1,"page "+which+": missing or ambiguous text region near "+str(tuple(round(x,2) for x in r)))
                name=found[0]
                item=observed.setdefault(name,dict(min_pt=None,fonts=set()))
                item["fonts"].add(span["font"])
                pt=round(span["size"],2)
                if item["min_pt"] is None or pt<item["min_pt"]:
                    item.update(min_pt=pt,example=text.strip()[:80],
                                bbox_pt=[round(v,2) for v in r])
                fonts.add((span["font"],round(span["size"],2)))
                parts=regions[name][-1]
                # Adjacent spans on one line may split a word or even a single number.
                if parts and parts[-1][0]==line_id:
                    # A CJK run and Latin run can use different fonts. PowerPoint
                    # sometimes positions the next run with a physical word gap.
                    a,b=parts[-1][1][-1],text[0]
                    join=(_cjk(a) and b.isascii() and b.isalnum()) or (_cjk(b) and a.isascii() and a.isalnum())
                    if previous and previous[0]==name and join and tuple(line["dir"])==(1.,0.):
                        gap=(r.x0-previous[1])/max(previous[2],span["size"],0.01)
                        if .16<=gap<=.45:parts[-1][1]+=" "
                    parts[-1][1]+=text
                else:parts.append([line_id,text])
                previous=(name,r.x1,span["size"])
    chart_labels=None
    for name,(_,want,parts) in regions.items():
        if name=="chart":
            from collections import Counter
            series=row["chart"]["series"]
            # Look only inside the chart. Identical labels elsewhere cannot conceal loss.
            required=series[0]["categories"]+[series_row["name"] for series_row in series]
            seen=[clean(t) for _,t in parts]
            missing=Counter(required)-Counter(seen)
            need(not missing,"page "+which+" chart: inspect missing or wrapped labels "+repr(list(missing)))
            chart_labels=dict(categories=len(series[0]["categories"]),legend=len(series),
                              unverified="axis, data marks, number formats, visibility")
            continue
        # Never concatenate across word boundaries. A physical line break
        # contributes one separator. Ambiguous word wraps need visual review.
        def spaced(s):return re.sub(r"[ \u00a0]+"," ",s.strip(" \u00a0"))
        got=spaced(" ".join(text for _,text in parts))
        allowed={want}
        if name.startswith("slot:"):
            paras=row["slots"][name.split(":")[1]]
            allowed.add(" ".join("• "+s for s in paras))
        need(any(_pdf_text_matches(w,got) for w in allowed),"page "+which+" "+name+": exported text differs or wrap needs review")
    report=dict(page=row["slide"],regions=len(regions),observed_pdf_fonts_pt=sorted(fonts),
                locator_unverified=row["locator_unverified"],pdf_text_regions_match=True)
    for item in observed.values():item["fonts"]=sorted(item["fonts"])
    report["region_type_sizes"]=observed
    if chart_labels:report["chart_label_check"]=chart_labels
    if table_geometry:
        report["rendered_table"]=table_geometry
    if fixed:
        report["template_fixed_regions"]=[dict(region=k,template_part=part,shape_id=i)
                                           for k,_,_,part,i in fixed]
    return report

def digest(path):
    need(path.is_file() and not path.is_symlink(),"expected regular file: "+path.name)
    return sha(path.read_bytes())

def hashes(paths):
    return {k:digest(path) for k,path in paths.items()}

def prescreen(d):
    verified=set()
    for part in d.pages:
        info=editable.extract(d,part,d.xml(part))
        if info:
            need(info["xlsx_path"] not in verified,"shared chart workbook")
            verified.add(info["xlsx_path"])
    # Conservative guard, not a sandbox. Only render trusted local content.
    for n in d.z.namelist():
        name=n.lower()
        need(not any(s in name for s in ("vbaproject","activex/","_xmlsignatures/")) and
             ("embeddings/" not in name or n in verified),
             "active, embedded or signed content: use native review")
        if name.endswith(".rels"):
            for rel in d.xml(n):
                target=rel.get("Target","")
                need(rel.get("TargetMode","Internal")=="Internal" and ":" not in target
                     and not target.startswith(("//","\\")),"external relationship: use native review")
    for ct in d.xml("[Content_Types].xml"):
        val=ct.get("ContentType","").lower()
        need("macroenabled" not in val and "vba" not in val,"macro-capable document unsupported")

def check_all(doc,pages,size,fixed):
    # Check every page, even when another member of the same layout fails.
    need(len(doc)==len(pages)==len(fixed)>0,"incomplete page or template list")
    checks=[]
    groups={}
    failed=[]
    for p,row,extra in zip(doc,pages,fixed):
        groups.setdefault(row["layout"],[]).append(row["slide"])
        try:
            checks.append(check(p,row,size,extra))
        except ValueError as ex:
            failed.append(dict(slide=row["slide"],layout=row["layout"],reason=str(ex)))
    for failure in failed:failure["review_same_layout"]=groups[failure["layout"]]
    if failed:
        import json
        raise ValueError(json.dumps(failed,ensure_ascii=False))
    return checks

def render(template,src,plan,out,folder):
    import fitz, sys
    tool_paths={name+".py":Path(sys.modules[name].__file__) for name in ("adapt","deck","native","editable")}
    tool_paths["proof.py"]=Path(__file__)
    tool_stamp=hashes(tool_paths)
    inputs=dict(template=template,source=src,plan=plan,pptx=out)
    need(all(p.suffix.lower()==".pptx" for p in (template,src,out)),"expected .pptx files")
    pre=hashes(inputs)
    folder.mkdir(mode=0o700)
    folder=folder.resolve()
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        td=Path(tmp)
        files={k:td/(k+(".json" if k=="plan" else ".pptx")) for k in inputs}
        for k,p in inputs.items():shutil.copyfile(p,files[k])
        need(hashes(files)==pre,"inputs changed at snapshot")
        pages=audit("audit",files["template"],files["source"],files["plan"],files["pptx"])
        need(bool(pages),"no slides")
        with Deck(files["pptx"]) as d:
            prescreen(d)
            size=d.size
        with Deck(files["template"]) as d:
            fixed=[fixed_regions(d,row) for row in pages]
        exports=td/"exports";exports.mkdir()
        env=dict(os.environ,HOME=tmp,XDG_CACHE_HOME=str(td/"cache"))
        cmd=["soffice","-env:UserInstallation="+(td/"profile").as_uri(),"--headless"]
        v=subprocess.run(cmd+["--version"],capture_output=True,timeout=15,env=env)
        version=v.stdout.decode("utf8","replace").strip()
        need(not v.returncode and "LibreOffice" in version,"LibreOffice version unavailable")
        task=["--convert-to","pdf:impress_pdf_Export","--outdir",str(exports),str(files["pptx"])]
        q=subprocess.run(cmd+task,capture_output=True,timeout=100,env=env)
        pdf=exports/"pptx.pdf"
        need(not q.returncode and b"Error:" not in q.stderr+q.stdout and set(exports.iterdir())=={pdf},
             "fresh PDF export failed or missing")
        stamp=dict(pre,pdf=digest(pdf))
        with fitz.open(pdf) as doc:
            need(doc.is_pdf and not doc.needs_pass and len(doc)==len(pages),"PDF or page count")
            checks=check_all(doc,pages,size,fixed)
        need(hashes(dict(files,pdf=pdf))==stamp and hashes(inputs)==pre,
             "input, snapshot or PDF changed during audit")
        need(hashes(tool_paths)==tool_stamp,"tool source changed during audit")
        dest=folder/"adapted.pdf"
        with pdf.open("rb") as f,dest.open("xb") as g:shutil.copyfileobj(f,g)
    need(hashes(dict(inputs,pdf=dest))==stamp,"deliverable changed: repeat in a new folder")
    return dict(pages=checks,versions_sha256=stamp,
                provenance=dict(status="FRESH_EXPORT",exporter="LibreOffice Impress",version=version,
                                source_pptx_sha256=stamp["pptx"],pdf_sha256=stamp["pdf"],
                                tool_sha256=tool_stamp),
                manual_review_required="Check actual visual overlap (including tables expanded by the renderer), contrast, font substitution, speaker notes and paper references.")

def inspect_copy(template,src,plan,out,pdf,limits):
    """Triage a manually exported file. It cannot prove render provenance."""
    import fitz, json, math
    paths=dict(template=template,source=src,plan=plan,pptx=out,pdf=pdf,limits=limits)
    before=hashes(paths)
    def unique(items):
        need(len(dict(items))==len(items),"duplicate minimum")
        return dict(items)
    rules=json.loads(limits.read_text(encoding="utf-8-sig"),object_pairs_hook=unique)
    need(isinstance(rules,dict) and all(k in {"chart","slot","table","fixed"}
         and type(v) in (float,int) and 0<v<=1000 and math.isfinite(v)
         for k,v in rules.items()),"specify minimum point sizes by region type")
    pages=audit("audit",template,src,plan,out)
    with Deck(out) as d:
        prescreen(d)
        size=d.size
    with Deck(template) as t:
        fixed=[fixed_regions(t,row) for row in pages]
    with fitz.open(pdf) as doc:
        need(doc.is_pdf and not doc.needs_pass,"unreadable PDF")
        checks=check_all(doc,pages,size,fixed)
    issues=[]
    for row,checkrow in zip(pages,checks):
        for region,item in checkrow["region_type_sizes"].items():
            rule=region.split(":")[0]
            if rule in rules and item["min_pt"]<rules[rule]:
                issues.append(dict(page=row["slide"],region=region,minimum=rules[rule],
                  observed=item,review_same_layout=[r["slide"] for r in pages if r["layout"]==row["layout"]]))
    need(before==hashes(paths),"input changed during inspection")
    return dict(provenance="SUPPLIED_PDF_UNBOUND",versions_sha256=before,pages=checks,
                minimum_pt=rules,review=issues,render_checked=False,
                warning="Text checks only. Re-export from the final PPTX to establish provenance. Confirm all charts and visible objects.")

def main(*args):
    if len(args)==7 and args[0]=="inspect-copy":return inspect_copy(*map(Path,args[1:]))
    if len(args)==1:return inventory(args[0])
    if len(args)==5:raise ValueError("Unbound PDF: run render with a new directory instead")
    need(len(args)==6 and args[0]=="render","INPUT.pptx | render TEMPLATE SOURCE PLAN ADAPTED NEW_DIRECTORY")
    return render(*map(Path,args[1:]))
if __name__=="__main__":run(main)
