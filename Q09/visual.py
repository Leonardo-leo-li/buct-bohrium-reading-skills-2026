"""Fresh paired export for trusted local PPTX only. Bare PDFs are diagnostic, not evidence of origin."""
from pathlib import Path
import json, math, sys, os, subprocess, tempfile, shutil, hashlib, re
from deck import Deck, A, P, need, load, sha
from edit import shape, hidden, plain_runs, plan, verify, prescreen_package

def bounds(sp):
    xf=sp.find(P+'spPr/'+A+'xfrm')
    need(xf is not None and all(xf.get(k,"0") in ("0","false") for k in ("rot","flipH","flipV")),
         "need explicit unrotated and unflipped shape geometry")
    pos,ext=xf.find(A+'off'),xf.find(A+'ext')
    x,y,w,h=[int(n.get(k))/12700 for n,k in [(pos,"x"),(pos,"y"),(ext,"cx"),(ext,"cy")]]
    need(w>0 and h>0, "empty text rectangle")
    return x,y,x+w,y+h

def in_box(page,rect,expected):
    # Exact one-line copy, including sibling runs. Allow 0.5 pt for PDF export rounding.
    hits=[]
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines",[]):
            x,y,r,b=line["bbox"]
            if min(r,rect[2])<=max(x,rect[0]) or min(b,rect[3])<=max(y,rect[1]):continue
            if x<rect[0]-.5 or y<rect[1]-.5 or r>rect[2]+.5 or b>rect[3]+.5:return False
            hits.append("".join(s["text"] for s in line["spans"]))
    return hits==[expected]

def paired(original,plan_path,revised,before,after):
    import pymupdf as pdf
    from PIL import Image, ImageChops
    paths={"original":original,"plan":plan_path,"revised":revised,"baseline_pdf":before,"revision_pdf":after}
    report={"sha256":{k:sha(Path(v).read_bytes()) for k,v in paths.items()},"pages":[],
            "scope":"paired exports only; verify export origin, source facts, visibility and typography separately",
            "dpi":144, "manual_review":[],
            "visual_limits":{"font_identity_and_glyph_coverage":"NOT_CHECKED",
                             "in_box_non_target_overlap_and_occlusion":"NOT_CHECKED",
                             "slideshow_and_cross_software":"NOT_CHECKED"}}
    flags=report["manual_review"]
    with Deck(original) as src, Deck(revised) as out, pdf.open(before) as a, pdf.open(after) as b:
        need(a.is_pdf and b.is_pdf and len(a)==len(b)==len(src.ids),"PDF/page count mismatch")
        need(not any(s.startswith("_xmlsignatures/") for s in src.z.namelist()),"signed files unsupported")
        jobs=plan(src,load(plan_path))
        report["structure"]=verify(src,out,jobs)
        w,h=[x/12700 for x in src.size]
        need(0<w and 0<h and math.ceil(2*w+1)*math.ceil(2*h+1)<=16000000,"page exceeds raster budget")
        def raster(page):
            need(not page.rotation and abs(page.rect.width-w)<.5 and abs(page.rect.height-h)<.5,"PDF orientation or dimensions mismatch")
            pix=page.get_pixmap(matrix=pdf.Matrix(2,2),colorspace=pdf.csRGB,alpha=False)
            return Image.frombytes("RGB",(pix.width,pix.height),pix.samples)
        for p,(sid,name) in enumerate(zip(src.ids,src.pages)):
            xml=src.xml(name)
            need(hidden(xml) is False, "hidden or ambiguous page: check export order manually")
            old,new=a[p],b[p]
            im1,im2=raster(old),raster(new)
            fonts=[sorted({row[3] for row in page.get_fonts()}) for page in (old,new)]
            need(im1.size==im2.size, "different page raster sizes")
            r,g,blue=ImageChops.difference(im1,im2).split()
            diff=ImageChops.lighter(ImageChops.lighter(r,g),blue).point([0]+[255]*255)
            row={"page":p+1,"pdf_fonts":fonts,"slide_id":sid,"edits":[],"changed_px":diff.histogram()[255]}
            report["pages"].append(row)
            boxes=[]
            for (s,i),job in jobs.items():
                if s!=sid: continue
                need(all(isinstance(job.get(k),str) and job[k].strip() for k in ("source","why")), "need source locator and reason")
                sp=shape(xml,i)
                rect=bounds(sp)
                l,t,right,bottom=rect
                need(l>=0 and t>=0 and right<=w and bottom<=h, "target partly outside page")
                box=(math.floor(l*2),math.floor(t*2),math.ceil(right*2),math.ceil(bottom*2))
                need(not any(min(box[2],u[2])>max(box[0],u[0]) and min(box[3],u[3])>max(box[1],u[1]) for u in boxes), "overlapping edit boxes")
                boxes.append(box)
                px=diff.crop(box).histogram()[255]
                diff.paste(0,box)
                oldline="".join(n.text for n in plain_runs(sp))
                newline="".join(n.text for n in plain_runs(shape(out.xml(name),i)))
                located=[in_box(page,rect,value) for page,value in ((old,oldline),(new,newline))]
                row["edits"].append({"shape":i, "run_index":job.get("run_index",0), "before":oldline,"after":newline,
                                     "source":job["source"],"why":job["why"],"points":rect,"inside_px":px,"text_fit":located})
                if not px:flags.append(f"{p+1}/{i}: no visible delta")
                if not all(located):flags.append(f"{p+1}/{i}: cannot confirm exact one-line text within box")
            row["outside_px"]=diff.histogram()[255]
            if row["outside_px"]:flags.append(f"{p+1}: changed pixels outside authorized boxes")
    return report


# Snapshots are kept in the private working directory, never in the output package.
NAMES={"original":"before.pptx","plan":"plan.json","revised":"after.pptx",
       "baseline_pdf":"exports/before.pdf","revision_pdf":"exports/after.pdf"}

def digest(path):
    need(path.is_file() and not path.is_symlink(),"expected a regular file: "+path.name)
    need(path.stat().st_size > 0,"empty file: "+path.name)
    obj=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1<<20),b""):obj.update(chunk)
    return obj.hexdigest()

def hashes(paths):
    return {k:digest(p) for k,p in paths.items()}

def tools():
    return hashes({n:Path(__file__).resolve().with_name(n) for n in ("visual.py","edit.py","deck.py")})

def prescreen(d):
    prescreen_package(d)
    for part in d.pages:need(hidden(d.xml(part)) is False,"hidden or ambiguous page")

def fresh(original,plan_path,revised,folder):
    # Do not accept any PDF argument here. Exact frozen inputs, no shared export folder.
    src=dict(original=original,plan=plan_path,revised=revised)
    need(original.suffix.lower()==revised.suffix.lower()==".pptx" and not original.samefile(revised),
         "expected two distinct .pptx files")
    pre=hashes(src)
    code=tools()
    folder.mkdir(mode=0o700)
    folder=folder.resolve()
    paths={k:folder/n for k,n in NAMES.items()}
    for k,p in src.items():
        shutil.copyfile(p,paths[k])
        need(digest(paths[k])==pre[k],"input changed at snapshot")
    with Deck(paths["original"]) as a, Deck(paths["revised"]) as b:
        prescreen(a);prescreen(b)
        jobs=plan(a,load(paths["plan"]))
        verify(a,b,jobs)
        need(all(isinstance(j.get(k),str) and j[k].strip() for j in jobs.values()
                 for k in ("source","why")),"source and reason required")
    expected={paths[k] for k in ("baseline_pdf","revision_pdf")}
    exports=folder/"exports";exports.mkdir()
    with tempfile.TemporaryDirectory(dir=folder) as td:
        profile=Path(td)/"profile"
        env=dict(os.environ,HOME=td,XDG_CACHE_HOME=str(Path(td)/"cache"))
        base=["soffice","-env:UserInstallation="+profile.as_uri(),"--headless"]
        ver=subprocess.run(base+["--version"],capture_output=True,timeout=15,env=env)
        version=ver.stdout.decode("utf8","replace").strip()
        need(ver.returncode==0 and version,"renderer version unavailable")
        action=["--convert-to","pdf","--outdir",str(exports),str(paths["original"]),str(paths["revised"])]
        q=subprocess.run(base+action,capture_output=True,timeout=100,env=env)
        need(not q.returncode and b"Error:" not in q.stderr+q.stdout and set(exports.iterdir())==expected,
             "fresh PDF exports failed or missing")
        command=["soffice","-env:UserInstallation=<isolated-profile>","--headless"]+[a.replace(str(folder),"<run>") for a in action]
    stamp=hashes(paths)
    need(all(stamp[k]==pre[k] for k in src),"source snapshot changed during export")
    report=paired(*(paths[k] for k in NAMES))
    need(stamp==report["sha256"]==hashes(paths) and hashes(src)==pre and code==tools(),
         "PPTX, plan, PDF or tools changed during render audit")
    report.update(scope="fresh local rendering; check science, fonts, occlusion, in-box changes and slideshow separately",
                  renderer=version,command=command,tools=code)
    status="REVIEW" if report["manual_review"] else "BOUND_RENDER_OK"
    record={"schema":"q09-fresh-render-1","status":status,"audit":report}
    with (folder/"binding.json").open("x",encoding="utf-8") as f:
        json.dump(record,f,ensure_ascii=False,indent=2)
    return record, int(status=="REVIEW")

def unique_record_keys(pairs):
    result={}
    for k,v in pairs:
        need(k not in result,"duplicate JSON field in unsigned record")
        result[k]=v
    return result

def bad_constant(_):
    raise ValueError("non-finite value in unsigned record")

def claimed_hashes(value,fields):
    need(isinstance(value,dict) and set(value)==set(fields) and all(
         isinstance(x,str) and re.fullmatch(r"[a-f0-9]{64}",x) for x in value.values()),
         "invalid digest fields in unsigned record")
    return value

def check(original,plan_path,revised,folder,before,after):
    # Check bytes against an unsigned claim. Do not authenticate origin or grant approval.
    import pymupdf as pdf
    receipt=folder/"binding.json"
    need(receipt.is_file() and not receipt.is_symlink() and 0<receipt.stat().st_size<=16*2**20,
         "expected a nonempty, regular binding.json of at most 16 MiB")
    with receipt.open("rb") as f:
        buf=f.read((16<<20)+1)
    need(0<len(buf)<=16*2**20,"invalid unsigned record length")
    record=json.loads(buf.decode("utf-8"),object_pairs_hook=unique_record_keys,parse_constant=bad_constant)
    need(isinstance(record,dict) and record.get("schema")=="q09-fresh-render-1"
         and record.get("status")=="BOUND_RENDER_OK" and isinstance(record.get("audit"),dict),
         "invalid or non-qualifying claim in unsigned record")
    data=record["audit"]
    need(data.get("manual_review")==[] and isinstance(data.get("renderer"),str)
         and bool(data["renderer"].strip()) and data.get("dpi")==144
         and isinstance(data.get("pages"),list) and bool(data["pages"]),
         "missing or inconsistent fields in unsigned record")
    offered=dict(original=original,plan=plan_path,revised=revised,baseline_pdf=before,revision_pdf=after)
    sealed={k:folder/n for k,n in NAMES.items()}
    script_hashes=tools()
    expected=claimed_hashes(data.get("sha256"),NAMES)
    need(claimed_hashes(data.get("tools"),script_hashes)==script_hashes and expected==hashes(offered)==hashes(sealed),
         "supplied files or tools do not match the unsigned claims")
    need(not original.samefile(revised) and not before.samefile(after),
         "expected distinct before and after files")
    with Deck(original) as a, Deck(revised) as b, pdf.open(before) as x, pdf.open(after) as y:
        prescreen(a);prescreen(b)
        need(bool(plan(a,load(plan_path))) and a.ids==b.ids and len(a.ids)>0
             and x.is_pdf and y.is_pdf and not x.is_repaired and not y.is_repaired
             and not x.needs_pass and not y.needs_pass and len(x)==len(y)==len(a.ids)
             and len(data["pages"])==len(a.ids),"unsupported or malformed PPTX, plan or preview")
    key=sha(buf)
    need(expected==hashes(offered)==hashes(sealed) and key==digest(receipt),
         "unsigned record or compared files changed during digest check")
    return {"status":"UNSIGNED_DIGESTS_MATCH","binding_sha256":key,
            "approval":False,"render_verified":False,"source_authenticated":False,"fresh_required":True,
            "scope":"digest consistency only; no proof of renderer execution or PDF origin; run fresh for approval"},2

if __name__=="__main__":
    try:
        args=sys.argv[1:]
        if len(args)==5 and args[0]=="fresh":
            result,rc=fresh(*map(Path,args[1:]))
        elif len(args)==7 and args[0]=="check":
            result,rc=check(*map(Path,args[1:]))
        elif len(args)==5 and args[0] not in ("fresh","check"):
            report=paired(*args)
            flagged=bool(report["manual_review"])
            result={"status":"REVIEW" if flagged else "UNBOUND_PDFS","bound":False,"audit":report}
            rc=1 if flagged else 2
        else: raise ValueError("fresh ORIGINAL PLAN REVISED NEW_DIR | check ORIGINAL PLAN REVISED RUN_DIR BEFORE_PDF AFTER_PDF")
        print(json.dumps(result,indent=2))
        sys.exit(rc)
    except Exception as e:
        print(json.dumps({"status":"UNVERIFIED","reason":str(e),"type":type(e).__name__}))
        sys.exit(2)
