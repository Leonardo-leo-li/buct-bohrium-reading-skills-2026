from pathlib import Path
from xml.etree import ElementTree as ET
import argparse, json, hashlib, re, sys, copy

NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", NS)

def require(v, note):
    if not v:
        raise ValueError(note)

def unique(pairs):
    d = {}
    for k, v in pairs:
        require(k not in d, "Duplicate JSON key: " + k)
        d[k] = v
    return d

def read_plan(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)

def svg(raw):
    require(len(raw) <= 8_000_000, "Inspect large artwork separately")
    s = raw.decode("utf-8-sig")
    require(not re.search(r"<!DOCTYPE|<!ENTITY|<\?xml-stylesheet", s, re.I), "DTD or CSS")
    root = ET.fromstring(s)
    require(root.tag == "{%s}svg" % NS, "SVG namespace")
    byid = {}
    for e in root.iter():
        require(e.tag.startswith("{%s}" % NS), "Unsupported namespace")
        kind = e.tag.split("}")[-1]
        require(kind in "svg g rect circle ellipse polygon polyline line path text tspan defs marker title desc linearGradient radialGradient stop clipPath".split(), "Inspect unsupported element: " + kind)
        for k, v in e.attrib.items():
            a = k.split("}")[-1].lower()
            require(a not in ("style", "href", "src", "base") and not a.startswith("on"), "Indirect attribute " + a)
            if re.search(r"url\s*\(", v, re.I):
                require(re.fullmatch(r"url\(#[\w:.-]+\)", v), "External reference")
        if "id" in e.attrib:
            key = e.get("id")
            require(key and key not in byid, "Duplicate or empty id")
            byid[key] = e
    for e in root.iter():
        for v in e.attrib.values():
            m = re.fullmatch(r"url\(#([\w:.-]+)\)", v)
            if m:
                require(m[1] in byid, "Unresolved reference")
    return root, byid

def fingerprint(raw):
    return hashlib.sha256(raw).hexdigest()

def same(a, b):
    return (a.tag == b.tag and a.attrib == b.attrib and a.text == b.text and
            a.tail == b.tail and len(a) == len(b) and all(same(x,y) for x,y in zip(a,b)))

def dump(root):
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)

def js(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


import math, unicodedata

def num(v):
    val = float(v)
    require(math.isfinite(val), "Nonfinite coordinate")
    return val

def color_hex(paint):
    v=("black" if paint is None else paint.strip().lower())
    named={"white":"ffffff","black":"000000","red":"ff0000","green":"008000","blue":"0000ff","gray":"808080","grey":"808080","navy":"000080","maroon":"800000","olive":"808000","purple":"800080","teal":"008080","yellow":"ffff00","silver":"c0c0c0","orange":"ffa500"}
    if v in named:return named[v]
    if v=="initial":return "000000"
    rgb=re.fullmatch(r"rgb\(([^()]*)\)",v)
    if rgb:
        parts=rgb[1].split(",") if "," in rgb[1] else rgb[1].split()
        if len(parts)!=3 or len({p.strip().endswith("%") for p in parts})!=1:return None
        channels=[]
        for part in parts:
            # Only exact, opaque, in-range 8-bit values. Do not round or clamp.
            m=re.fullmatch(r"\+?([0-9]{1,6})(?:\.0+)?(%)?",part.strip())
            if not m:return None
            n=int(m[1])
            if m[2]:
                if n>100 or (n*255)%100:return None
                n=n*255//100
            if n>255:return None
            channels.append(n)
        return bytes(channels).hex()
    if re.fullmatch(r"#[0-9a-f]{3}",v):return "".join(c+c for c in v[1:])
    return v[1:] if re.fullmatch(r"#[0-9a-f]{6}",v) else None


def plate_length(value,axis,origin):
    # A CSS px within SVG is a user unit. Keep percentages to plain viewBox axes.
    m=re.fullmatch(r"([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:e[+-]?[0-9]+)?)(px|%)?",
                   value.strip().lower())
    require(m,"Unresolved background geometry: render and inspect separately")
    n=num(m[1])
    if m[2]=="%":
        require(origin==0,"Offset percentage background: render and inspect separately")
        n=axis*(n/100)
    require(math.isfinite(n),"Invalid background length: render and inspect separately")
    return n

def flat_background(root,vx,vy,vw,vh):
    ignore={"{%s}%s"%(NS,t) for t in ("title","desc","defs")}
    children=[e for e in root if e.tag not in ignore]
    if not children or children[0].tag != "{%s}rect"%NS:return None
    bg=children[0]
    if any(k in bg.attrib for k in ("transform","mask","clip-path","filter")):return None
    if bg.get("display","inline").strip().lower() not in {"inline","block"}:return None
    if bg.get("visibility","visible").strip().lower()!="visible":return None
    # A same-color outline and zero corner radii still describe a solid plate.
    if any(not re.fullmatch(r"[+-]?(?:0+(?:\.0*)?|\.0+)(?:e[+-]?[0-9]+)?(?:%|px|pt|pc|mm|cm|in|q|em|ex|rem)?",
                            bg.get(k,"0").strip().lower()) for k in ("rx","ry")):return None
    if not all(re.fullmatch(r"1(?:[.]0+)?|100(?:[.]0+)?%",bg.get(a,"1").strip()) for a in ("opacity","fill-opacity")):return None
    # Restrict inference to a rectangular plate followed by plain text/grouping only.
    if any(e.tag.split("}")[-1] not in {"g","text","tspan","title","desc"} for p in children[1:] for e in p.iter()):return None
    x,y,w,h=[plate_length(bg.get(k,default),axis,origin)
             for k,default,axis,origin in (("x","0",vw,vx),("y","0",vh,vy),
                                           ("width","",vw,vx),("height","",vh,vy))]
    if x<=vx and y<=vy and w>0 and h>0 and x+w>=vx+vw and y+h>=vy+vh:
        # Fill is inherited. An unstyled SVG canvas is transparent, but an unstyled rect is black.
        paint=bg.get("fill","inherit").strip().lower()
        if paint in {"inherit","unset"}:paint=root.get("fill","black").strip().lower()
        if paint in {"inherit","unset"}:paint="black"
        if paint=="none":return None
        flat=color_hex(paint)
        require(flat is not None,"Unresolved full background paint: render and inspect separately")
        stroke=bg.get("stroke","none").strip().lower()
        if stroke!="none" and color_hex(stroke)!=flat:return None
        return flat
    return None


def build(path):
    cfg = read_plan(path)
    src = (path.parent/cfg["file"]).resolve()
    require(src.suffix.lower() == ".svg" and path.parent.resolve() in src.parents, "Keep SVG below plan")
    raw = src.read_bytes()
    root, ids = svg(raw)
    original = copy.deepcopy(root)
    version = cfg["version"]
    require(isinstance(version, str) and version.strip() and cfg["targets"], "No confirmed version or targets")
    vx, vy, vw, vh = [num(s) for s in re.split(r"[,\s]+",root.get("viewBox","").strip())]
    require(vw > 0 and vh > 0, "viewBox")
    flat=flat_background(root,vx,vy,vw,vh)
    parents = {child:e for e in root.iter() for child in e}
    protected_list = cfg.get("protected_ids", [])
    require(isinstance(protected_list, list) and
            all(isinstance(k, str) and k.strip() for k in protected_list),
            "protected_ids must be a list of nonempty SVG IDs")
    protected = set(protected_list)
    require(protected.issubset(ids), "Missing protected object")
    log, seen, boxes, centers = [], set(), [], {}
    for item in cfg["targets"]:
        key = item["id"]
        require(key not in seen, "Repeated id")
        seen.add(key)
        el = ids[key]
        require(el.tag == "{%s}text"%NS and not len(el) and el.text == item["was"], "Wrong source label: "+key)
        e = el
        effective_fill = None
        while True:
            require(e.get("id") not in protected, "Protected object: " + key)
            if "fill" in e.attrib and effective_fill is None:
                value=e.get("fill").strip().lower()
                if value not in {"inherit","unset"}:effective_fill=value
            require(re.fullmatch(r"1(?:[.]0+)?|100(?:[.]0+)?%", e.get("fill-opacity","1").strip()),
                    "Cannot prove visible label: non-opaque fill")
            require(not any(k in e.attrib for k in ("transform","rotate","dx","dy","textLength","clip-path","writing-mode","dominant-baseline","visibility","display","opacity","letter-spacing","word-spacing","direction")), "Inspect transformed or special layout separately")
            require(not any(a in e.attrib for a in ("baseline-shift","alignment-baseline","font-stretch","font-size-adjust","mask","filter","vector-effect","font-variant","font-weight","font-style","stroke-width")) and e.get("stroke","none").strip().lower()=="none","Inspect baseline, glyph effects or stroke separately")
            if e is root:
                break
            e = parents[e]
            require(e is root or e.tag == "{%s}g"%NS, "Nonvisible or nested container")
        # Deliberately reject unverified paint, e.g. transparent/currentColor/alpha colors.
        foreground=color_hex(effective_fill)
        require(foreground is not None,"Cannot prove visible label: render and inspect unsupported fill")
        require(flat is None or foreground!=flat,
                "Label fill equals a known opaque flat background: "+key)
        final = item["approved"][version]
        value, family = final["text"], final["font"]
        require(final["source"].strip() and value.strip() and family.strip() and not any(ord(c)<32 for c in value+family), "Unapproved label or font")
        require(value.strip()==value and "  " not in value and
                all(not unicodedata.category(c).startswith("C") and unicodedata.category(c) not in {"Zl","Zp"}
                    for c in value), "Whitespace, controls or line separators need manual review")
        x,y,size = map(num,[el.get("x"),el.get("y"),el.get("font-size")])
        left, top, right, bottom = map(num,item["safe_box"])
        require(size>0 and vx <= left < right <= vx+vw and vy <= top < bottom <= vy+vh, "Bad safe box")
        for a,b,c,d in boxes:
            require(right<=a or bottom<=b or left>=c or top>=d, "Overlapping reserved boxes")
        boxes.append((left,top,right,bottom))
        anchor = el.get("text-anchor")
        require(anchor in ("middle","start","end"), "Explicit anchor needed")
        # Upper screening estimate, not a glyph or clipping guarantee.
        width = sum(0 if unicodedata.combining(c) else (1.05 if unicodedata.east_asian_width(c) in "WFA" or c in "WMwm@" else .8) for c in value) * size
        start = x - width * {"start":0,"middle":.5,"end":1}[anchor]
        require(start>=left and start+width<=right and y-size>=top and y+size*.33<=bottom, "Estimated label overflow: "+key)
        centers[key]=(start+width/2,y-.33*size,size,start,y-size,start+width,y+size*.33)
        prior = el.get("font-family")
        el.text = value
        el.set("font-family",family)
        log.append(dict(id=key,before=item["was"],after=value,prior_font=prior,font=family,source=final["source"],width_estimate=round(width,2),safe_box=item["safe_box"]))
    pairs=[]
    for pair in cfg.get("pairs",[]):
        # User-specified common panel and distance, in SVG viewBox units.
        pair_ids = pair["ids"]
        require(isinstance(pair_ids,list) and len(pair_ids)==2 and
                all(isinstance(k,str) for k in pair_ids), "Expected two bilingual IDs in a list")
        p,q=pair_ids
        require(p!=q and p in centers and q in centers,"Missing bilingual counterpart")
        l,t,r,b=map(num,pair["panel"])
        require(vx<=l<r<=vx+vw and vy<=t<b<=vy+vh,"Invalid panel")
        for key in (p,q):
            x,y,_,x0,y0,x1,y1=centers[key]
            pad=num(pair.get("inset",0))
            require(pad>=0,"Invalid panel inset")
            require(l+pad<=x0<=x1<=r-pad and t+pad<=y0<=y1<=b-pad,
                    "Bilingual pair crosses panel")
        distance=math.dist(centers[p][:2],centers[q][:2])
        require(distance<=num(pair["max_distance"]),"Bilingual pair too far apart")
        pairs.append(dict(ids=[p,q],distance=distance,panel=[l,t,r,b],inset=pad,estimated_bounds={i:list(centers[i][3:]) for i in (p,q)}))
    raw_out = dump(root)
    checked, index = svg(raw_out)
    for entry in log:
        el = index[entry["id"]]
        require(el.text==entry["after"] and el.get("font-family")==entry["font"], "Readback")
        el.text = entry["before"]
        if entry["prior_font"] is None:
            del el.attrib["font-family"]
        else:
            el.set("font-family",entry["prior_font"])
    require(same(original,checked), "Non-target content changed")
    return {"corrected.svg":raw_out, "audit.json":js(dict(version=version, labels=log, pairs=pairs, protected_ids=sorted(protected),
            source_sha256=fingerprint(raw), svg_sha256=fingerprint(raw_out),
            flat_background_hex=flat,
            scope="Exact XML and estimated bounds only; null background means unverified. Render to check contrast, glyphs, masks, overlap and model output."))}

def main():
    p = argparse.ArgumentParser()
    p.add_argument("plan", type=Path)
    p.add_argument("out", type=Path)
    a = p.parse_args()
    outputs = build(a.plan)
    a.out.mkdir(parents=True, exist_ok=False)
    for name, raw in outputs.items():
        with (a.out / name).open("xb") as f:
            f.write(raw)
    print("Wrote", len(outputs), "files. Review rendering and model evidence separately.")

if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as exc:
        sys.exit("STOP: " + str(exc))
