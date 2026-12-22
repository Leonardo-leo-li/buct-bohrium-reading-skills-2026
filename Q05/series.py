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
    def nonfinite(value):
        raise ValueError("Not a JSON number: "+value)
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique, parse_constant=nonfinite)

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
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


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

TRANSFORM_MESSAGE = "Collapsed or unsupported transform: render and inspect separately"
IDENTITY = (1., 0., 0., 1., 0., 0.)

def compose(left, right):
    a,b,c,d,e,f = left
    A,B,C,D,E,F = right
    result = (a*A+c*B,b*A+d*B,a*C+c*D,b*C+d*D,a*E+c*F+e,b*E+d*F+f)
    a,b,c,d,_,_ = result
    det = a*d-b*c
    require(all(map(math.isfinite,result)) and math.isfinite(det) and det!=0, TRANSFORM_MESSAGE)
    return result

def check_transform(el, inherited):
    raw=el.get("transform","none").strip()
    if raw=="none":return inherited
    message=TRANSFORM_MESSAGE
    allowed={"translate":(1,2),"scale":(1,2),"rotate":(1,3),"matrix":(6,)}
    pattern=r"(translate|scale|rotate|matrix)\s*\(([^()]*)\)"
    require(re.fullmatch(pattern+r"(?:(?:\s*,\s*|\s+)"+pattern+r")*",raw),message)
    for kind,values in re.findall(pattern,raw):
        args=re.split(r"\s*,\s*|\s+",values.strip())
        require(len(args) in allowed[kind] and all(re.fullmatch(
            r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?",x) for x in args),message)
        a=list(map(float,args))
        require(all(map(math.isfinite,a)),message)
        if kind=="translate":
            local = (1.,0.,0.,1.,a[0],a[1] if len(a)==2 else 0.)
        elif kind=="scale":
            local = (a[0],0.,0.,a[-1],0.,0.)
        elif kind=="rotate":
            angle = math.radians(a[0] % 360.)
            c,s = math.cos(angle),math.sin(angle)
            x,y = a[1:] if len(a)==3 else (0.,0.)
            local = (c,s,-s,c,(1.-c)*x+s*y,(1.-c)*y-s*x)
        else:
            local = a
        compose(IDENTITY, local)  # Do not let prior rounding mask a singular local transform.
        inherited = compose(inherited, local)
    return inherited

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

def check_visible(el, parents, root, tag, protected):
    ancestor = el
    chain = []
    while True:
        require(ancestor.get("id") not in protected, "Protected object: " + tag)
        require(all(re.fullmatch(r"1(?:\.0+)?|100(?:\.0+)?%",ancestor.get(a,"1").strip())
                    for a in ("opacity","fill-opacity","stroke-opacity")), "Inspect non-opaque object separately")
        require(ancestor.get("display","").strip().lower()!="none"
                and ancestor.get("visibility","").strip().lower() not in {"hidden","collapse"},
                "Hidden target or ancestor: "+tag)
        require(all(ancestor.get(k,"none").strip().lower()=="none" for k in ("clip-path","mask","filter")),
                "Inspect clipped, masked or filtered target separately: "+tag)
        chain.append(ancestor)
        if ancestor is root:
            break
        ancestor = parents[ancestor]
        require(ancestor is root or ancestor.tag == "{%s}g"%NS, "Do not recolor definitions or nested SVGs")
    transform = IDENTITY
    for ancestor in reversed(chain):
        transform = check_transform(ancestor, transform)


def text(value):
    return isinstance(value,str) and bool(value.strip())

SHAPES = {"circle","rect","ellipse","polygon","polyline","path","line"}
STROKE_DEFAULTS = {"stroke-width":"1","stroke-dasharray":"none",
                   "stroke-linejoin":"miter","stroke-linecap":"butt"}

def validate_role(key, role):
    require(text(key) and text(role.get("asset")), "Missing asset or role: "+key)
    if "glyphs" not in role:
        require(role.get("shape") in SHAPES, "Missing asset or shape: "+key)
        return
    glyphs=role["glyphs"]
    require("shape" not in role and isinstance(glyphs,dict) and glyphs,
            "Choose shape or named glyphs: "+key)
    for name,spec in glyphs.items():
        require(text(name) and isinstance(spec,dict) and spec.get("shape") in SHAPES and
                set(spec) <= {"shape","property","style"}, "Invalid glyph shape or fields: "+key)
        attr=spec.get("property")
        require(attr in ("fill","stroke") and not (attr=="fill" and spec["shape"]=="line"),
                "Invalid glyph property: "+key)
        if "style" in spec:
            style=spec["style"]
            require(attr=="stroke" and isinstance(style,dict) and style and
                    set(style)<=set(STROKE_DEFAULTS) and all(text(v) for v in style.values()),
                    "Use supported stroke style fields: "+key)
            for prop,allowed in {"stroke-linecap":{"butt","round","square"},
                                 "stroke-linejoin":{"miter","round","bevel"}}.items():
                require(prop not in style or style[prop] in allowed, "Unsupported stroke style: "+prop)

def check_glyph(row,role,attr):
    if "glyphs" not in role:
        require("glyph" not in row,"No named glyphs for role: "+row["role"])
        return role
    name=row.get("glyph")
    require(text(name) and name in role["glyphs"],"Unknown or missing glyph: "+row["role"])
    spec=role["glyphs"][name]
    require(spec["property"]==attr,"Glyph property mismatch: "+name)
    return spec

def stroke_value(node,parents,prop):
    while node is not None:
        value=node.get(prop,"inherit").strip()
        if value not in {"inherit","unset"}:
            return value
        node=parents.get(node)
    return STROKE_DEFAULTS[prop]

def check_index(panel, roles, style, tree, ids, trail, mapping):
    # Reconcile a second, task-derived inventory with actual emitted nodes.
    # This checks declarations, not the truth or completeness of the inventory.
    rows = panel.get("inventory")
    require(isinstance(rows,list) and rows, "A nonempty inventory is required on every panel")
    parents = {child:parent for parent in tree.iter() for child in parent}
    targets = {(p["id"],p["property"]):p["role"] for p in trail}
    seen = set()
    for row in rows:
        require(isinstance(row,dict) and text(row.get("stage")), "Missing stage")
        key = row["role"]
        role = roles[key]
        attr = row.get("property","fill")
        marks, legends, captions = row["marks"],row["legends"],row["captions"]
        require(attr in ("fill","stroke") and isinstance(marks,list) and isinstance(legends,list)
                and isinstance(captions,dict), "Expected mark and legend ID lists, caption object")
        require(type(row["count"]) is int and len(marks)==row["count"]>0, "Stage mark count mismatch")
        glyph=check_glyph(row,role,attr)
        for pos,tag in enumerate(marks+legends):
            require(text(tag) and tag not in seen, "Missing or repeated inventory ID")
            seen.add(tag)
            require(targets.pop((tag,attr),None)==key, "Unpaired mark or legend: "+tag)
            node=ids[tag]
            require(node.tag=="{%s}%s"%(NS,glyph["shape"]) and node.get(attr)==role["color"],
                    "Shape or paint mismatch: "+tag)
            if "glyphs" in role:
                for prop,expect in glyph.get("style",{}).items():
                    actual=stroke_value(node,parents,prop)
                    require(actual==expect, f"{panel['id']}/{tag} {prop}: expected {expect}, saw {actual}")
            if mapping is not None:
                mapping.append(dict(panel=panel["id"],file=panel["id"]+".svg",stage=row["stage"],
                                    id=tag,kind="mark" if pos<len(marks) else "legend",
                                    role=key,asset=role["asset"],glyph=row.get("glyph"),
                                    shape=glyph["shape"],property=attr,color=role["color"],
                                    checked_style=glyph.get("style",{}) if "glyphs" in role else {}))
        for tag,literal in captions.items():
            require(text(tag) and tag not in seen and text(literal), "Missing or repeated caption ID or text")
            seen.add(tag)
            node=ids[tag]
            check_visible(node,parents,tree,tag,set())
            require(node.tag=="{%s}text"%NS and not len(node) and node.text==literal, "Caption mismatch: "+tag)
            require(style and all(node.get(k)==v for k,v in style.items()), "Caption font mismatch: "+tag)
    require(not targets, "Target absent from inventory")
    return dict(id=panel["id"],file=panel["id"]+".svg",protected_ids=panel.get("protected_ids",[]),
                inventory=rows,targets=[dict(id=p["id"],property=p["property"],role=p["role"],was=p["after"])
                                        for p in trail])

def inventory_style(cfg,roles):
    for key,role in roles.items():
        validate_role(key,role)
    style=cfg.get("caption_style",{})
    require(isinstance(style,dict) and (not style or
            (set(style)=={"font-family","font-size"} and all(map(text,style.values())))),
            "Use explicit caption font-family and font-size")
    return style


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
    require(all(isinstance(p,dict) for p in panels), "Expected panel objects")
    mapping=[] if any("glyphs" in role for role in roles.values()) else None
    indexed = mapping is not None or "caption_style" in cfg or any("inventory" in p for p in panels)
    if indexed:
        reuse=dict(roles=roles,caption_style=inventory_style(cfg,roles),panels=[])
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
        require(isinstance(panel["targets"],list) and panel["targets"], "Missing target list")
        trail = []
        touched = set()
        for item in panel["targets"]:
            require(isinstance(item,dict) and isinstance(item.get("was"),str), "Target needs a string was")
            tag, attr, role = item["id"], item["property"], item["role"]
            require((tag,attr) not in touched, "Repeated target")
            touched.add((tag,attr))
            el = ids[tag]
            require(el.tag.split("}")[-1] in "rect circle ellipse polygon polyline line path text".split(), "Select leaves")
            require(attr in ("stroke","fill") and all(
                ch.tag in {"{%s}title"%NS,"{%s}desc"%NS} and not len(ch) for ch in el),
                "Unsupported property or subtree")
            check_visible(el, parents, root, tag, protected)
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
        if indexed:
            reuse["panels"].append(check_index(panel,roles,reuse["caption_style"],test,lookup,trail,mapping))
        for patch in trail:
            e = lookup[patch["id"]]
            require(e.get(patch["property"]) == patch["after"], "Readback")
            e.set(patch["property"], patch["before"])
        require(same(original, test), "Other drawing content changed")
        output[name + ".svg"] = result
        log.append(dict(panel=name, source_sha256=fingerprint(raw), svg_sha256=fingerprint(result), protected_ids=sorted(protected), changes=trail))
    if indexed:
        output["reuse.json"]=js(reuse)
        if mapping is not None:
            output["asset_map.json"]=js(mapping)
    output["audit.json"] = js({"panels":log, "render_required":True,
            "mode":"INVENTORY_CHECKED" if indexed else "TARGETS_ONLY",
            "scope":"Structural draft only. Render each target and legend at output size; check visible changes, occlusion, role truth and model use before delivery."})
    return output

def verify(outputs, directory):
    # Reproduce the same locked plan from the original input. Never repair the supplied files.
    hashes={}
    for name,expected in outputs.items():
        p=directory/name
        require(p.is_file() and not p.is_symlink(), "Missing or linked draft file: "+name)
        actual=p.read_bytes()
        require(actual==expected, "Draft drift: "+name)
        hashes[name]=fingerprint(actual)
    return dict(mode="EXACT_DRAFT_REPLAY",files=hashes,render_required=True,
                scope="Only the listed draft files. Use the trusted original plan and source assets.")

def main():
    p = argparse.ArgumentParser()
    p.add_argument("plan", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--verify", action="store_true", help="compare an existing draft to an exact replay without writing")
    a = p.parse_args()
    outputs = build(a.plan)
    if a.verify:
        print(json.dumps(verify(outputs,a.out),sort_keys=True))
        return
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
