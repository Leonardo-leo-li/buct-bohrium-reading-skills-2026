"""Build an evidence-first draft or audit a finished deck. Numbers stay verbatim."""
from deck import Deck,need,load,run,clean,lines,output_file
from pathlib import Path
import re

_SECTIONS=frozenset(("研究问题","研究方法","研究结果","研究局限","讨论","下一步",
                     "Research question","Methods","Results","Limitations","Discussion","Next steps"))
_EDITORIAL=frozenset(("切换到下一页。","回到原文核对。","Next slide.","Refer to the source."))
def phrase(value,source):
    if not value:return False
    before=r"(?<![A-Za-z0-9_])" if not value[0].isnumeric() else r"(?<![A-Za-z0-9_.,+−-])"
    after=r"(?![A-Za-z0-9_])" if not value[-1].isnumeric() else r"(?![A-Za-z0-9_%‰]|[.,]\d)"
    return bool(re.search(before+re.escape(value)+after,source))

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

def main(mode,plan,source,pptx):
    slides=read_plan(plan,source)
    need(mode in ("build","audit"),"build|audit plan.json sources.json file.pptx")
    if mode=="build": build(slides,pptx)
    result=[]
    with Deck(pptx) as d:
        need(len(d.pages)==len(slides),"slide count")
        for i,(page,s) in enumerate(zip(d.pages,slides),1):
            visible=[v for v in lines(d.xml(page)) if v]
            for key in ("title","point","limit","loc"):
                expected=parts(s[key])
                need(expected and any(visible[j:j+len(expected)]==expected for j in range(len(visible))),f"page {i} missing exact paragraph {key}")
            planned=[p for k in ("title","point","limit","loc") for p in parts(s[k])]
            bound=reference(s["loc"],location=True)
            extras=[]
            for v in visible:
                if v in planned: planned.remove(v)
                elif not (bound and reference(v)==bound): extras.append(v)
            need(not extras,f"page {i} unregistered visible text: {extras!r}; bind every claim to its source")
            need(parts(s["note"])==parts(d.notes(page)),f"page {i} missing or unregistered speaker notes")
            result.append(dict(page=i,location=s["loc"],excerpt=s["point"],seconds=s["seconds"]))
    return result
if __name__=="__main__":run(main)
