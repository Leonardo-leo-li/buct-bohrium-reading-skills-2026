"""Build an evidence-first draft or audit a finished deck. Numbers stay verbatim."""
from deck import Deck,need,load,run,clean,lines,output_file
from pathlib import Path
import re

_SECTIONS=frozenset(("研究问题","研究方法","研究结果","研究局限","讨论","下一步",
                     "Research question","Methods","Results","Limitations","Discussion","Next steps"))
_EDITORIAL=frozenset(("切换到下一页。","回到原文核对。","Next slide.","Refer to the source."))
_UNIT_ATOM=r"[A-Za-zµμΩ°ℓ]+"
_UNIT_POWER=r"(?:[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+|\^\s*(?:[+−-]?\d+|\([+−-]?\d+\)))"
_UNIT_CONNECT=r"[/·⋅∙]\s*(?:[A-Za-zµμΩ°ℓ%]|\d)"
_POWERED_FACTOR=re.compile(_UNIT_ATOM+r"\s*"+_UNIT_POWER)
_COMPOUND=re.compile(_UNIT_ATOM+r"\s*"+_UNIT_CONNECT+r"|"+_UNIT_ATOM+r"\s+"+_UNIT_ATOM+r"\s*"+_UNIT_POWER)

# Numeric pieces on either side of a range, time, ratio or asymmetric
# expression are not interchangeable with a reported standalone value.
# Require numeric content around the join: prose dashes and colons stay valid.
_NUMBER_JOIN=r"[+＋\-−－﹣‐‑‒–—―~～∼〜:：∶]"
_NUMBER_SIGN=r"[+＋\-−－﹣]?"
_SCALAR_START=r"(?:\d|[.,．，]\d)"
_INITIAL_SCALAR=re.compile(_NUMBER_SIGN+r"\s*"+_SCALAR_START)
_RIGHT_CONSTITUENT=re.compile(_NUMBER_JOIN+r"\s*"+_INITIAL_SCALAR.pattern)
_LEFT_CONSTITUENT=re.compile(r"\d\s*"+_NUMBER_JOIN+r"\s*"+_NUMBER_SIGN+r"$")


# Asymmetric uncertainty contains a central value and two explicitly signed
# offsets. Protect the whole source span, not just the nearest punctuation:
# spaces and parentheses cannot turn an offset into independent evidence.
_ASYM_POS=r"[+＋]"
_ASYM_NEG=r"[\-−－﹣]"
_ASYM_MAG=r"(?:\d+(?:[.,．，]\d+)?|[.,．，]\d+)(?:[eE][+＋\-−－﹣]?\d+)?"
_ASYM_SLASH=r"\s*[/／⁄∕]\s*"
_ASYM_OFFSETS=(r"(?:"+_ASYM_POS+r"\s*"+_ASYM_MAG+_ASYM_SLASH+_ASYM_NEG+r"\s*"+_ASYM_MAG
               +r"|"+_ASYM_NEG+r"\s*"+_ASYM_MAG+_ASYM_SLASH+_ASYM_POS+r"\s*"+_ASYM_MAG+r")")
_ASYM_EXPR=re.compile(r"(?<![A-Za-z0-9_])(?<![0-9.,．，][0-9.,．，])"+_NUMBER_SIGN+_ASYM_MAG+r"\s*"
                      +r"(?:"+_ASYM_OFFSETS+r"|\(\s*"+_ASYM_OFFSETS+r"\s*\)"
                      +r"|（\s*"+_ASYM_OFFSETS+r"\s*）)(?![0-9]|[.,．，][0-9])")

def phrase(value,source):
    if not value:return False
    before=r"(?<![A-Za-z0-9_])" if not value[0].isnumeric() else r"(?:(?<![A-Za-z0-9_.,．，+−-])|(?<=[A-Za-z\u3400-\u9fff][,，]))"
    after=r"(?![A-Za-z0-9_])" if not value[-1].isnumeric() else r"(?![A-Za-z0-9_%‰]|[.,]\d)"
    numeric=any(c.isnumeric() for c in value)
    starts_scalar=_INITIAL_SCALAR.match(value) is not None
    asymmetric=tuple(match.span() for match in _ASYM_EXPR.finditer(source)) if numeric else ()
    for m in re.finditer(before+re.escape(value)+after,source):
        if numeric:
            if any(m.start()<end and start<m.end() and
                   (m.start()>start or m.end()<end) for start,end in asymmetric):continue
            prefix=source[max(0,m.start()-24):m.start()]
            left=prefix.rstrip()
            tail=source[m.end():m.end()+96]
            right=tail.lstrip()
            if value[-1].isnumeric() and _RIGHT_CONSTITUENT.match(right):continue
            if starts_scalar and _LEFT_CONSTITUENT.search(left):continue
            if starts_scalar and value[0] in "+＋-−－﹣" and prefix and prefix[-1].isdecimal():continue
            if value[0].isnumeric() and left.endswith(tuple("+−-±∓＋－–—<>＜＞≤≥≈~×*/÷^")):continue
            if value[-1].isnumeric() and re.match(r"[%％‰‱±∓]|[×xX*]\s*10|(?:[eE]\s*[+−-]?\s*\d)",right):continue
            # Source and value have been whitespace-normalized. Do not extract one
            # component of a magnitude such as 1 021 234.5 (also NBSP/thin spaces).
            if value[0].isdecimal() and re.search(r"\d +$",source[max(0,m.start()-24):m.start()]) and re.match(r"\d{3}(?!\d)",value):continue
            if value[-1].isdecimal() and re.match(r" +\d{3}(?!\d)",tail):continue
            # Keep explicit denominator and exponent syntax, even in units with
            # whitespace: mg/100 mL, mg kg⁻¹, mg kg^(-1). Never infer an absent unit.
            if re.match(r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻₀-₉₊₋^]",right) or re.match(_UNIT_CONNECT,right):continue
            if tail.startswith(" ") and (_POWERED_FACTOR.match(right) or value[-1].isdecimal() and _COMPOUND.match(right)):continue
        return True
    return False

def parts(value):
    return [clean(x) for x in value.splitlines() if clean(x)]

def read_plan(path,source):
    plan,raw=load(path),load(source)
    slides=plan["slides"]
    need(slides and len(slides)==plan["count"],"page budget")
    need(all(type(s["seconds"]) is int and s["seconds"]>0 for s in slides),"invalid duration")
    need(sum(s["seconds"] for s in slides)<=plan["seconds"],"time budget")
    for i,s in enumerate(slides,1):
        loc=s["loc"]
        need(loc in raw and len(parts(loc))==1,f"slide {i} unknown or multiline source")
        bindings=s.get("field_sources",{})
        need(isinstance(bindings,dict) and set(bindings)<={"title","limit","note"},f"slide {i} unsupported field sources")
        for key in ("title","point","limit","note"):
            chunks=parts(s[key])
            need(chunks,f"slide {i} empty {key}")
            ref=bindings.get(key,loc)
            need(ref in raw,f"slide {i} unknown source for {key}")
            src=clean(raw[ref])
            allowed=_SECTIONS if key=="title" else _EDITORIAL if key=="note" else ()
            for chunk in chunks:
                need(chunk in allowed or phrase(chunk,src),f"slide {i} unbound {key}: {chunk}")
        for f in s.get("facts",[]):
            need(phrase(clean(f),clean(raw[loc])),f"slide {i} evidence mismatch: {f}")
    return slides

def build(slides,out):
    from pptx import Presentation
    from pptx.util import Inches,Pt
    from pptx.dml.color import RGBColor
    p=Presentation()
    p.slide_width,p.slide_height=Inches(40/3),Inches(7.5)
    for i,item in enumerate(slides,1):
        pg=p.slides.add_slide(p.slide_layouts[6])
        def put(k,y,h,size,color,bold=False):
            box=pg.shapes.add_textbox(Inches(.9),Inches(y),Inches(11.5),Inches(h))
            box.name=k
            tf=box.text_frame
            tf.auto_size=None
            tf.word_wrap=True
            tf.text=item[k]
            for para in tf.paragraphs:
                para.font.size=Pt(size)
                para.font.bold=bold
                para.font.color.rgb=RGBColor.from_string(color)
        put("title",.56,1.31,32,"123256",True)
        put("point",2.06,2.35,24,"125894")
        put("limit",4.64,1.15,18,"3A4D63")
        put("loc",6.3,.78,13,"44576B")
        pg.notes_slide.notes_text_frame.text=item["note"]
    with output_file(out) as fh:p.save(fh)

_REF=r"(fig(?:ure)?\.?|tab(?:le)?\.?|图|表)\s*([0-9]+[a-z]?)"
def reference(text,location=False):
    page=r"(?:(?:p(?:age)?\.?\s*[0-9]+|第\s*[0-9]+\s*页)\s*[,，:：-]?\s*)?"
    m=re.fullmatch((page if location else "")+_REF+r"[.。]?",clean(text),re.I|re.ASCII)
    if m:
        return ('figure' if m[1].lower().startswith(('fig','图')) else 'table',m[2].lower())

def page_lines(d,page,s,i):
    """Bind known slots to native text. This is not a rendering check."""
    from deck import P
    slide=d.xml(page)
    need(slide.get("show","1") in {"1","true"},f"page {i} hidden or unknown slide visibility")
    tree=slide.find(P+"cSld/"+P+"spTree")
    need(tree is not None,f"page {i} missing shape tree")
    roles={"title","point","limit","loc"}
    mapping=s.get("field_shapes",{})
    need(isinstance(mapping,dict) and set(mapping)<=roles,f"page {i} invalid field_shapes")
    wanted={str(v):k for k,v in mapping.items()}
    need(len(wanted)==len(mapping),f"page {i} duplicate field_shapes")
    slots={}; ids=set(); layout=None
    for node in tree.iter():
        meta=node.find("./*/"+P+"cNvPr")
        if meta is None: continue
        if meta.get("hidden","0") not in {"0","false"}:
            need(not any(lines(node)),f"page {i} hidden text or group; inspect manually")
            continue
        if node.tag!=P+"sp":continue
        sid=meta.get("id")
        need(sid and sid not in ids,f"page {i} missing or duplicate shape id")
        ids.add(sid)
        name=meta.get("name","").strip().lower()
        keys={name} if name in roles else set()
        if sid in wanted:keys.add(wanted[sid])
        ph=node.find(P+"nvSpPr/"+P+"nvPr/"+P+"ph")
        if ph is not None:
            if layout is None:layout=d.xml(d.target(page,"slideLayout"))
            idx=ph.get("idx","0")
            matches=[v for v in layout.iter(P+"ph") if v.get("idx","0")==idx]
            need(len(matches)<=1,f"page {i} ambiguous layout placeholder {idx}")
            inherited=matches[0].get("type","obj") if matches else None
            typ=ph.get("type") or inherited
            if typ in {"title","ctrTitle"}:
                need(inherited in {"title","ctrTitle"},f"page {i} title conflicts with layout {idx}")
                keys.add("title")
            else:
                need(inherited not in {"title","ctrTitle"} and "title" not in keys,
                     f"page {i} non-title or conflicting placeholder {idx}")
        if not keys:continue
        need(len(keys)==1,f"page {i} conflicting roles on shape {sid}")
        role=keys.pop()
        need(role not in slots and (role not in mapping or str(mapping[role])==sid),
             f"page {i} ambiguous or conflicting {role} shape")
        body=node.find(P+"txBody")
        value=[] if body is None else [v for v in lines(body) if v]
        need(value==parts(s[role]),f"page {i} missing planned paragraph in {role} shape {sid}")
        slots[role]=sid
    need(set(mapping)<=set(slots) and "title" in slots,
         f"page {i} unresolved title or field_shapes; verify native slots manually")
    d.slide_graphics(page,slide)
    return [v for v in lines(tree) if v]

def main(mode,plan,source,pptx):
    slides=read_plan(plan,source)
    need(mode in ("build","audit"),"build|audit plan.json sources.json file.pptx")
    if mode=="build": build(slides,pptx)
    result=[]
    with Deck(pptx) as d:
        need(len(d.pages)==len(slides),"slide count")
        for i,(page,s) in enumerate(zip(d.pages,slides),1):
            visible=page_lines(d,page,s,i)
            for key in ("title","point","limit","loc"):
                expected=parts(s[key])
                need(expected and any(visible[j:j+len(expected)]==expected for j in range(len(visible))),f"page {i} missing exact paragraph {key}")
            planned=[p for k in ("title","point","limit","loc") for p in parts(s[k])]
            bound=reference(s["loc"],location=True)
            extras=[]
            for v in visible:
                if v in planned: planned.remove(v)
                elif not (bound and reference(v)==bound): extras.append(v)
            # Identical phrases in two planned fields still require two occurrences.
            need(not planned,f"page {i} missing planned paragraph occurrence: {planned!r}")
            need(not extras,f"page {i} unregistered visible text: {extras!r}; bind every claim to its source")
            need(parts(s["note"])==parts(d.notes(page)),f"page {i} missing or unregistered speaker notes")
            result.append(dict(page=i,location=s["loc"],excerpt=s["point"],seconds=s["seconds"]))
    return result
if __name__=="__main__":run(main)
