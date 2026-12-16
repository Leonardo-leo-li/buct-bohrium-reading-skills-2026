from pathlib import Path
from xml.etree import ElementTree as ET
import argparse, json, hashlib, re, sys, copy, math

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


def check_stroke_width(el, parents):
    # A missing width uses the default. CSS "initial" varies between renderers.
    while el is not None:
        width = el.get("stroke-width", "inherit").strip().lower()
        require(width != "initial","Ambiguous initial stroke width: render and inspect separately")
        if width not in {"inherit", "unset"}:
            m = re.fullmatch(r"(\+?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:e[+-]?[0-9]+)?)(?:%|px|pt|pc|mm|cm|in|q|em|ex|rem)?", width)
            require(m and math.isfinite(float(m[1])) and float(m[1]) > 0,
                    "Inspect invisible or unresolved stroke width separately")
            return
        el = parents.get(el)

def check_transform(el):
    raw=el.get("transform","none").strip()
    if raw=="none":return
    message="Collapsed or unsupported transform: render and inspect separately"
    allowed={"translate":(1,2),"scale":(1,2),"rotate":(1,3),"matrix":(6,)}
    pattern=r"(translate|scale|rotate|matrix)\s*\(([^()]*)\)"
    require(re.fullmatch(pattern+r"(?:(?:\s*,\s*|\s+)"+pattern+r")*",raw),message)
    for kind,values in re.findall(pattern,raw):
        args=re.split(r"\s*,\s*|\s+",values.strip())
        require(len(args) in allowed[kind] and all(re.fullmatch(
            r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?",x) for x in args),message)
        a=list(map(float,args))
        require(all(map(math.isfinite,a)),message)
        if kind=="scale":require(all(a),message)
        if kind=="matrix":
            determinant=a[0]*a[3]-a[1]*a[2]
            require(math.isfinite(determinant) and determinant!=0,message)

def check_dashes(el,parents):
    while el is not None:
        dash=el.get("stroke-dasharray","inherit").strip().lower()
        if dash=="none":return
        if dash not in {"inherit","unset"}:
            lengths=[]
            message="Invisible or unresolved stroke dash pattern: render and inspect separately"
            for value in re.split(r"\s*,\s*|\s+",dash):
                m=re.fullmatch(r"(\+?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:e[+-]?[0-9]+)?)(?:%|px|pt|pc|mm|cm|in|q|em|ex|rem)?",value)
                require(m and math.isfinite(float(m[1])),message)
                lengths.append(float(m[1]))
            # Odd lists repeat twice before on/off slots are assigned.
            if len(lengths)%2:lengths*=2
            require(any(lengths[::2]),message)
            return
        el=parents.get(el)

def build(path):
    cfg = read_plan(path)
    require(isinstance(cfg, dict), "Plan must be a JSON object")
    roles, panels = cfg.get("roles"), cfg.get("panels")
    require(isinstance(roles, dict) and roles, "roles must be a nonempty JSON object")
    require(isinstance(panels, list) and panels, "panels must be a nonempty JSON array")
    for key, role in roles.items():
        require(isinstance(role, dict), f"role definition must be a JSON object: {key!r}")
        require(key and all(isinstance(role.get(k), str) and role[k].strip()
                            for k in ("meaning","source")), f"Unresolved role: {key!r}")
        color = role.get("color")
        require(isinstance(color, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", color), "Use explicit sRGB hex")
    # A cue name in a plan does not establish that the mark and legend carry it.
    # Shared-color roles need an independent manual rendering audit, not this RGB-only helper.
    for k,r in roles.items():
        twins = [z for z in roles.values() if z["color"].lower() == r["color"].lower()]
        require(len(twins) == 1, "Ambiguous color: "+k+"; verify actual secondary marks and legend outside the RGB-only helper")
    output = {"roles.json": js(roles)}
    log = []
    names = set()
    for panel in panels:
        name = panel["id"]
        require(re.fullmatch(r"[A-Za-z0-9_-]{1,60}",name) and name.lower() not in names, "Panel id")
        names.add(name.lower())
        src = (path.parent/panel["file"]).resolve()
        require(src.suffix.lower() == ".svg" and path.parent.resolve() in src.parents, "Keep SVGs below plan")
        raw = src.read_bytes()
        root, ids = svg(raw)
        original = copy.deepcopy(root)
        parents = {c:p for p in root.iter() for c in p}
        protected_ids = panel.get("protected_ids", [])
        require(isinstance(protected_ids, list) and all(isinstance(k, str) and k for k in protected_ids),
                "protected_ids must be an array of nonempty SVG IDs")
        protected = set(protected_ids)
        require(protected.issubset(ids), "Missing protected object")
        require(panel["targets"], "Missing targets")
        trail = []
        touched = set()
        for item in panel["targets"]:
            tag, attr, role = item["id"], item["property"], item["role"]
            require((tag,attr) not in touched, "Repeated target")
            touched.add((tag,attr))
            el = ids[tag]
            require(el.tag.split("}")[-1] in "rect circle ellipse polygon polyline line path text".split(), "Select leaves")
            require(attr in ("stroke","fill") and all(
                ch.tag in {"{%s}title"%NS,"{%s}desc"%NS} and not len(ch) for ch in el),
                "Unsupported property or subtree")
            ancestor = el
            while True:
                require(ancestor.get("id") not in protected, "Protected object: " + tag)
                require(all(re.fullmatch(r"1(?:\.0+)?|100(?:\.0+)?%",ancestor.get(a,"1").strip())
                            for a in ("opacity","fill-opacity","stroke-opacity")), "Inspect non-opaque object separately")
                require(ancestor.get("display","").strip().lower()!="none"
                        and ancestor.get("visibility","").strip().lower() not in {"hidden","collapse"},
                        "Hidden target or ancestor: "+tag)
                require(all(ancestor.get(k,"none").strip().lower()=="none" for k in ("clip-path","mask","filter")),
                        "Inspect clipped, masked or filtered target separately: "+tag)
                check_transform(ancestor)
                if ancestor is root:
                    break
                ancestor = parents[ancestor]
                require(ancestor is root or ancestor.tag == "{%s}g"%NS, "Do not recolor definitions or nested SVGs")
            require(not (attr=="fill" and el.tag == "{%s}line"%NS), "Line requires stroke")
            if attr == "stroke":
                check_stroke_width(el, parents)
                check_dashes(el, parents)
            prev = el.get(attr)
            require(prev and re.fullmatch(r"#[A-Fa-f0-9]{6}",prev) and prev.lower() == item["was"].lower(), "Color mismatch or protected scale")
            new = roles[role]["color"]
            el.set(attr, new)
            trail.append(dict(id=tag, property=attr, role=role, before=prev, after=new))
        result = dump(root)
        test, lookup = svg(result)
        for patch in trail:
            e = lookup[patch["id"]]
            require(e.get(patch["property"]) == patch["after"], "Readback")
            e.set(patch["property"], patch["before"])
        require(same(original, test), "Other drawing content changed")
        output[name + ".svg"] = result
        log.append(dict(panel=name, source_sha256=fingerprint(raw), svg_sha256=fingerprint(result), protected_ids=sorted(protected), changes=trail))
    output["audit.json"] = js({"panels":log, "render_required":True,
            "scope":"Structural draft only. Render each target and legend at output size; check visible changes, occlusion, role truth and model use before delivery."})
    return output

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
    print("Wrote", len(outputs), "draft files. Rendering and model evidence required before delivery.")

if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as exc:
        # Keep the CLI diagnostic on one line without changing ordinary text.
        separators = "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"
        detail = str(exc).translate({ord(c): repr(c)[1:-1] for c in separators})
        sys.exit("STOP: " + detail)
