"""Small read-only PPTX utilities. Does not launch Office or follow external links."""
import json, sys, re, hashlib, posixpath as pp, unicodedata
from zipfile import ZipFile
from pathlib import Path
from xml.etree import ElementTree as X

R="{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A="{http://schemas.openxmlformats.org/drawingml/2006/main}"
P="{http://schemas.openxmlformats.org/presentationml/2006/main}"
def sha(b): return hashlib.sha256(b).hexdigest()
def clean(s): return " ".join(unicodedata.normalize("NFC",s).split())
_BULLET={A+k for k in ("buNone","buAutoNum","buChar","buBlip")}
_SAFE_BULLET={"•","◦","▪","●"}
def check_numeric_prefix(value,pr,style):
    if not value or not (value[0].isnumeric() or value[0] in "+−±~.<>≤≥≈－＋-"):return
    level=pr.get("lvl","0") if pr is not None else "0"
    need(re.fullmatch(r"[0-8]",level),"unresolved numeric list level; inspect manually")
    candidates=[pr]
    if style is not None:
        local=style.findall(A+"lvl%dpPr"%(int(level)+1))
        default=style.findall(A+"defPPr")
        need(len(local)<=1 and len(default)<=1,"ambiguous local numeric list style; inspect manually")
        candidates.extend(local+default)
    for layer in candidates:
        if layer is None:continue
        glyphs=[x for x in layer if x.tag in _BULLET]
        need(len(glyphs)<=1,"ambiguous list prefix; inspect manually")
        if not glyphs:continue
        g=glyphs[0]
        need(g.tag==A+"buNone" or g.tag==A+"buChar" and g.get("char") in _SAFE_BULLET,
             "list prefix before a number; inspect manually")
        return

def paragraph(p,style=None):
    # Join ordinary formatting runs, but never silently join two digits across a manual break.
    value=clean("".join(" " if t.tag==A+"br" else (t.text or "")
                        for t in p.iter() if t.tag in (A+"t",A+"br")))
    if any(c.isnumeric() for c in value):
        need(p.find(A+"br") is None,"manual break in numeric paragraph; inspect manually")
        check_numeric_prefix(value,p.find(A+"pPr"),style)
    return value
def lines(node):
    styles={}
    for tx in node.iter(P+"txBody"):
        style=tx.find(A+"lstStyle")
        if style is not None:
            styles.update((p,style) for p in tx.findall(A+"p"))
    return [v for p in node.iter(A+"p") if (v:=paragraph(p,styles.get(p)))]
def load(path):
    def unique(items):
        result = {}
        for key, value in items:
            need(key not in result, f"duplicate JSON key: {key!r}")
            result[key] = value
        return result
    def invalid(value):
        raise ValueError(f"invalid JSON number: {value}")
    return json.loads(Path(path).read_text("utf-8-sig"), object_pairs_hook=unique,
                      parse_constant=invalid)
def need(cond,msg):
    if not cond: raise ValueError(msg)
def run(fn):
    if hasattr(sys.stdout,"reconfigure"):sys.stdout.reconfigure(encoding="utf-8")
    try:
        result=fn(*sys.argv[1:])
        print(json.dumps({"ok":True,"audit":result,"render_checked":False},ensure_ascii=False,indent=2))
    except Exception as e:
        print(json.dumps({"ok":False,"reason":str(e),"type":type(e).__name__},ensure_ascii=False))
        raise SystemExit(1)

_NOTE_DAY=r"(?:Mon(?:day)?|Tue(?:sday)?|Wed(?:nesday)?|Thu(?:rsday)?|Fri(?:day)?|Sat(?:urday)?|Sun(?:day)?)"
_NOTE_MONTH=(r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
             r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)")
_NOTE_TIME=r"(?:[0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?(?: ?(?:AM|PM))?)"
_NOTE_DATE=(
    r"(?:[0-9]{1,4}(?:[. /-][0-9]{1,4}){1,2}"
    r"|(?:[0-9]{2,4}年)?[0-9]{1,2}月[0-9]{1,2}日(?:[ （(]*(?:星期|周)[一二三四五六日天][ ）)]*)?"
    r"|(?:"+_NOTE_DAY+r"\.?,? )?(?:"+_NOTE_MONTH+r"\.? [0-9]{1,2}|[0-9]{1,2} "+_NOTE_MONTH+r"\.?),? [0-9]{2,4})"
)
_NOTE_DATE_CACHE=re.compile(r"(?:"+_NOTE_DATE+r"(?: (?:上午|下午)?"+_NOTE_TIME+r")?|"+_NOTE_TIME+r")",re.I)
# Additional documented Office formats are only valid for the corresponding field type.
_NOTE_ABBR_MONTH=r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
_NOTE_ADDITIONAL_DATES={
    "datetime5":r"(?:0?[1-9]|[12][0-9]|3[01])-"+_NOTE_ABBR_MONTH+r"-[0-9]{2}",
    "datetime6":_NOTE_MONTH+r" [0-9]{2}",
    "datetime7":_NOTE_ABBR_MONTH+r"-[0-9]{2}",
}
def note_date_cache(value,typ):
    extra=_NOTE_ADDITIONAL_DATES.get(typ)
    return len(value)<=48 and bool(_NOTE_DATE_CACHE.fullmatch(value) or extra and re.fullmatch(extra,value,re.I))

def notes_field(kind,body,allowed):
    # Only auto fields; never exempt a regular run or a free-form date/footer.
    fields=body.findall(A+"p/"+A+"fld")
    if len(fields)!=1:return
    field=fields[0]
    typ=field.get("type","").lower()
    t=field.find(A+"t")
    if t is None:return
    value=clean(t.text or "")
    if (kind=="sldNum" and typ=="slidenum" and re.fullmatch(r"[0-9]{1,9}|<#>|‹#›",value)
        or kind=="dt" and re.fullmatch(r"datetime(?:figureout|[1-9]|1[0-3])?",typ)
        and note_date_cache(value,typ)):
        allowed.add(t)

def flag(node,key,part):
    value=node.get(key,"0" if key=="hidden" else "1")
    need(value in {"0","false","1","true"},part+": unknown "+key)
    return value in {"1","true"}

_FILLS={A+k for k in ("noFill","solidFill","gradFill","blipFill","pattFill","grpFill")}

def visible_objects(tree,part):
    pending=list(tree)
    while pending:
        shape=pending.pop()
        meta=shape.find("./*/"+P+"cNvPr")
        if meta is not None and flag(meta,"hidden",part):continue
        if shape.tag in {P+"sp",P+"pic",P+"graphicFrame",P+"cxnSp",P+"grpSp"}:
            yield shape
            if shape.tag!=P+"grpSp":continue
        pending.extend(shape)

def notes_master(root,part,body_idx):
    tree=root.find(P+"cSld/"+P+"spTree")
    need(tree is not None,part+": missing notes master tree")
    allowed=set(); seen=set()
    for sp in tree.findall(P+"sp"):
        ph=sp.find(P+"nvSpPr/"+P+"nvPr/"+P+"ph")
        body=sp.find(P+"txBody")
        if ph is None or body is None:continue
        kind=ph.get("type")
        if kind not in {"body","dt","sldNum"}:continue
        need(kind not in seen,part+": duplicate notes master placeholder; inspect manually")
        seen.add(kind)
        if kind=="body" and body_idx is not None and ph.get("idx","0")==body_idx:
            # The local body contains the actual reviewed note; its master body is the template.
            allowed.update(body.findall(A+"p/"+A+"r/"+A+"t"))
        elif kind in {"dt","sldNum"}:
            notes_field(kind,body,allowed)
    need(all(t in allowed or not clean(t.text or "") for t in root.iter(A+"t")),
         part+": unregistered inherited notes text; inspect manually")

class Deck:
    def __init__(self,file):
        self.z=ZipFile(file)
        info=self.z.infolist()
        need(len(info)<10000 and len(set(self.z.namelist()))==len(info) and sum(i.file_size for i in info)<512*2**20,"package limit or duplicate member")
        main="ppt/presentation.xml"
        self.main=self.xml(main)
        size=self.main.find(P+"sldSz")
        self.size=tuple(int(size.get(k)) for k in ("cx","cy"))
        rel=self.rels(main)
        seq=self.main.find(P+"sldIdLst")
        self.pages=[rel[n.get(R+"id")][1] for n in seq] if seq is not None else []
        self.ids=[n.get('id') for n in seq] if seq is not None else []
        need(None not in self.pages and len(set(self.pages))==len(self.pages) and len(set(self.ids))==len(self.ids),"bad slide order")
    def xml(self,path):
        need(self.z.getinfo(path).file_size<16*2**20,"XML limit")
        b=self.z.read(path)
        need(not re.search(br"<!DOCTYPE|<!ENTITY|\x00",b,re.I),"unsupported XML")
        return X.fromstring(b)
    def rels(self,name):
        d=pp.dirname(name)
        rn=pp.join(d,"_rels",pp.basename(name)+".rels")
        out={}
        if rn not in self.z.namelist(): return out
        for r in self.xml(rn):
            kind=r.get("Type").rsplit("/",1)[-1]
            path=r.get("Target")
            if r.get("TargetMode")=="External": dest=None
            else: dest=pp.normpath(pp.join(d,path)).lstrip("/")
            need(r.get("Id") not in out, "duplicate relationship id")
            out[r.get("Id")]=(kind,dest,path)
        return out
    def target(self,name,kind,optional=False):
        matches=[dest for t,dest,_ in self.rels(name).values() if t==kind]
        if optional and not matches:return None
        need(len(matches)==1 and matches[0],f"{name}: missing or ambiguous {kind}")
        return matches[0]
    def composition(self,layers,notes=False):
        """Local page first. A hidden master-shape layer may still supply a background."""
        owner=layers[0][0]
        fmt=None
        def style(ref):
            nonlocal fmt
            raw=ref.get("idx","").strip()
            need(re.fullmatch(r"[0-9]+",raw),owner+": invalid fill index")
            idx=int(raw)
            if idx in (0,1000):return None
            if fmt is None:
                for part,_ in layers:
                    override=self.target(part,"themeOverride",True)
                    if override:
                        theme=self.xml(override)
                        need(theme.tag==A+"themeOverride",part+": invalid theme override")
                        fmt=theme.find(A+"fmtScheme")
                        if fmt is not None:break
                if fmt is None:
                    theme=self.xml(self.target(layers[-1][0],"theme"))
                    fmt=theme.find(A+"themeElements/"+A+"fmtScheme")
            need(fmt is not None,owner+": missing theme format scheme")
            lists=fmt.findall(A+("bgFillStyleLst" if idx>1000 else "fillStyleLst"))
            need(len(lists)==1,owner+": missing or ambiguous fill list")
            seq=lists[0]
            k=idx-1001 if idx>1000 else idx-1
            need(k<len(seq) and seq[k].tag in _FILLS,
                 owner+": unresolved theme fill "+raw)
            return seq[k]
        def guard(fill,part):
            if fill is None:return
            need(not any(o.tag in {A+"blipFill",P+"blipFill",A+"blip"} for o in fill.iter()),
                 part+": image fill; inspect manually")
        for part,node in layers:
            bg=node.find(P+"cSld/"+P+"bg")
            if bg is None:continue
            choices=[x for x in bg if x.tag in {P+"bgPr",P+"bgRef"}]
            need(len(choices)==1,part+": unresolved background")
            choice=choices[0]
            guard(style(choice) if choice.tag==P+"bgRef" else choice,part)
            break
        for j,(part,node) in enumerate(layers):
            if j and not flag(layers[j-1][1],"showMasterSp",layers[j-1][0]):break
            tree=node.find(P+"cSld/"+P+"spTree")
            need(tree is not None,part+": missing shape tree")
            for shape in visible_objects(tree,part):
                if shape.tag in {P+"pic",P+"graphicFrame"}:
                    need(not j and not notes,part+": inspect inherited or notes graphic manually")
                    continue  # Local slide illustrations require visual/source review.
                ph=shape.find(P+"nvSpPr/"+P+"nvPr/"+P+"ph")
                if j and not notes and ph is None and shape.tag==P+"sp":
                    tx=shape.find(P+"txBody")
                    need(tx is None or not any(clean(t.text or "") for t in tx.iter(A+"t")),
                         part+": unregistered inherited text; inspect manually")
                prop=shape.find(P+"grpSpPr" if shape.tag==P+"grpSp" else P+"spPr")
                guard(prop if shape.tag==P+"grpSp" else shape,part)
                if prop is not None and any(x.tag in _FILLS for x in prop):continue
                refs=shape.findall(P+"style/"+A+"fillRef")
                need(len(refs)<=1,part+": ambiguous shape fill")
                if refs:guard(style(refs[0]),part)
    def slide_graphics(self,page,slide):
        layers=[(page,slide)]
        for kind in ("slideLayout","slideMaster"):
            part=self.target(layers[-1][0],kind,True)
            if not part:break
            layers.append((part,self.xml(part)))
        self.composition(layers)
    def notes(self,name):
        n=self.target(name,"notesSlide",True)
        if not n: return ""
        root=self.xml(n)
        tree=root.find(P+"cSld/"+P+"spTree")
        need(tree is not None,n+": missing notes tree")
        allowed=set(); result=[]; seen=set(); body_idx=None
        for sp in tree.findall(P+"sp"):
            ph=sp.find(P+"nvSpPr/"+P+"nvPr/"+P+"ph")
            kind=ph.get("type") if ph is not None else None
            body=sp.find(P+"txBody")
            if body is None or kind not in {"body","sldNum","dt"}:continue
            need(kind not in seen,n+": duplicate notes placeholder; inspect manually")
            seen.add(kind)
            if kind=="body":
                body_idx=ph.get("idx","0")
                meta=sp.find(P+"nvSpPr/"+P+"cNvPr")
                need(meta is not None and meta.get("hidden","0") in {"0","false"},n+": hidden notes body")
                for para in body.findall(A+"p"):
                    runs=para.findall(A+"r/"+A+"t")
                    allowed.update(runs)
                    value=paragraph(para,body.find(A+"lstStyle"))
                    if value:result.append(value)
            else:
                notes_field(kind,body,allowed)
        need(all(t in allowed or not clean(t.text or "") for t in root.iter(A+"t")),
             n+": unregistered notes text; inspect manually")
        layers=[(n,root)]
        master=self.target(n,"notesMaster",True) or self.target("ppt/presentation.xml","notesMaster",True)
        if master:
            template=self.xml(master)
            notes_master(template,master,body_idx if result else None)
            layers.append((master,template))
        self.composition(layers,notes=True)
        return "\n".join(result)
    def refs(self,part,node):
        """Follow embedded assets, excluding implicit presentation links."""
        rel=self.rels(part)
        seen=set()
        def one(dest):
            if dest in seen:return "shared"
            seen.add(dest)
            need(len(seen)<1024,"too many dependencies")
            return (sha(self.z.read(dest)),[(key,t,one(p) if p else u) for key,(t,p,u) in sorted(self.rels(dest).items()) if t not in {"slide","slideLayout","slideMaster","notesSlide","notesMaster"}])
        links=[]
        for rid in sorted({v for n in node.iter() for k,v in n.attrib.items() if k.startswith(R)}):
            k,d,u=rel[rid]
            links.append((rid,k,one(d) if d and k not in {"slide","slideLayout","slideMaster"} else u))
        return links
    def fingerprint(self,part,node=None):
        if node is None: node=self.xml(part)
        buf=X.tostring(node)+json.dumps(self.refs(part,node),sort_keys=True).encode()
        return sha(buf)


    def __enter__(self): return self
    def __exit__(self,*exc): self.z.close()
    def chain(self,part):
        layout=self.target(part,"slideLayout")
        master=self.target(layout,"slideMaster")
        theme=self.target(master,"theme")
        return [self.fingerprint(x) for x in [layout,master,theme]]

def output_file(name):
    out=Path(name)
    need(out.suffix.lower()==".pptx","write a .pptx")
    return out.open("xb")
