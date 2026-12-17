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
def lines(node):
    return [clean("".join(t.text or "" for t in p.iter(A+"t"))) for p in node.iter(A+"p")]
def load(path):
    def unique(pairs):
        d=dict(pairs)
        if len(d)!=len(pairs):raise ValueError("duplicate mapping key")
        return d
    return json.loads(Path(path).read_text("utf-8-sig"),object_pairs_hook=unique)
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
    def notes(self,name):
        n=self.target(name,"notesSlide",True)
        if not n: return ""
        return "\n".join(t for node in self.xml(n).iter(P+"sp")
            if node.find(".//"+P+"ph[@type='body']") is not None for t in lines(node) if t)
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
