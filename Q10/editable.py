"""Transfer one editable categorical chart and its private embedded workbook, never a screenshot."""
from deck import P,A,R,need,sha
from native import one,rect
from zipfile import ZipFile
from io import BytesIO
from xml.etree import ElementTree as ET
from decimal import Decimal
import re

C="{http://schemas.openxmlformats.org/drawingml/2006/chart}"
S="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
URI=C[1:-1]
BOOK="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

def packet(blob):
    """Read a bounded, single-sheet, macro-free values-only workbook."""
    with ZipFile(BytesIO(blob)) as z:
        parts=z.namelist()
        need(len(parts)==len(set(parts))<80 and sum(p.file_size for p in z.infolist())<16*2**20,
             "embedded workbook size, count or duplicate member")
        parsed={}
        for name in parts:
            need(re.fullmatch(r"(?:\[Content_Types\]\.xml|_rels/\.rels|docProps/(?:app|core)\.xml|xl/(?:_rels/workbook\.xml\.rels|workbook\.xml|worksheets/sheet1\.xml|sharedStrings\.xml|styles\.xml|theme/theme1\.xml))",name),
                 "unexpected workbook part; copy manually in native software")
            data=z.read(name)
            need(not re.search(br"<!DOCTYPE|<!ENTITY|\x00",data,re.I),"unsupported workbook XML")
            parsed[name]=ET.fromstring(data)
            if name.endswith(".rels"):
                for rel in parsed[name]:
                    path=rel.get("Target","")
                    need(rel.get("TargetMode","Internal")=="Internal" and ":" not in path
                         and ".." not in path and "\\" not in path and not path.startswith("//"),
                         "external workbook reference")
        types=parsed["[Content_Types].xml"]
        need(not any(re.search("macro|vba|activex",p.get("ContentType",""),re.I) for p in types),
             "macro-capable spreadsheet")
        book=parsed["xl/workbook.xml"]
        sheet=one(book,"./"+S+"sheets/"+S+"sheet")
        need(sheet.get("state","visible")=="visible" and not list(book.iter(S+"definedName")),
             "hidden sheet or named range")
        rels=parsed["xl/_rels/workbook.xml.rels"]
        need([r.get("Target","").lstrip("/") for r in rels if r.get("Id")==sheet.get(R+"id")
              and r.get("Type","").endswith("/worksheet")] in (["worksheets/sheet1.xml"],["xl/worksheets/sheet1.xml"]),
             "workbook sheet relationship")
        strings=[]
        if "xl/sharedStrings.xml" in parsed:
            strings=["".join(n.text or "" for n in s.iter(S+"t")) for s in parsed["xl/sharedStrings.xml"]]
        ws=parsed["xl/worksheets/sheet1.xml"]
        need(not any(n.tag in {S+"f",S+"hyperlink",S+"mergeCell"} or n.get("hidden") in {"1","true"} for n in ws.iter()),
             "workbook formula, hyperlink, hidden data or merged cell")
        cells={}
        for c in ws.iter(S+"c"):
            k=c.get("r");kind=c.get("t","n")
            need(k not in cells and kind in ("n","s","inlineStr"),"duplicate or unsupported workbook cell")
            if kind=="inlineStr":
                value="".join(x.text or "" for x in c.iter(S+"t"))
            else:
                val=c.findtext(S+"v")
                if val is None:continue
                if kind=="s":
                    need(val.isdigit() and int(val)<len(strings),"unknown workbook shared string")
                    value=strings[int(val)]
                else:
                    need(len(val)<80,"oversized numeric literal")
                    value=Decimal(val)
                    need(value.is_finite(),"nonfinite workbook value")
            cells[k]=value
        return sheet.get("name"),cells

def series_data(root,blob):
    sheet,cells=packet(blob)
    used=set()
    def reference(parent,kind):
        ref=one(parent,C+kind+"Ref")
        text=one(ref,C+"f").text or ""
        match=re.fullmatch(r"(?:'((?:[^']|'')+)'|([^'!]+))!\$([A-Z]{1,3})\$([1-9]\d*)(?::\$([A-Z]{1,3})\$([1-9]\d*))?",text)
        need(match and (match[1] or match[2]).replace("''","'")==sheet,"chart formula outside embedded sheet")
        col,first=match[3],int(match[4]);last=int(match[6] or match[4])
        need(match[5] in (None,col) and first<=last<first+5000,"chart needs one contiguous column")
        cache=one(ref,C+kind+"Cache")
        pts=cache.findall(C+"pt")
        need(len(pts)==int(one(cache,C+"ptCount").get("val"))==last-first+1,"sparse chart cache")
        values=[]
        for i,p in enumerate(pts):
            label=col+str(first+i)
            value=one(p,C+"v").text or ""
            expect=Decimal(value) if kind=="num" else value
            need(int(p.get("idx"))==i and label in cells and cells[label]==expect,
                 "chart cache differs from workbook at "+label)
            used.add(label)
            values.append(value)
        return values
    area=one(root,"./"+C+"chart/"+C+"plotArea")
    plots=[e for e in area if e.tag.endswith("Chart")]
    need(len(plots)==1 and plots[0].tag in (C+"barChart",C+"lineChart"),"use native editor for non-categorical chart")
    need(not any(e.tag in {C+"extLst",C+"dPt",C+"trendline",C+"errBars",C+"numLit",C+"strLit",C+"userShapes"} for e in root.iter()),
         "rich or auxiliary chart data require native review")
    rows=[]
    for s in plots[0].findall(C+"ser"):
        label=reference(one(s,C+"tx"),"str")
        categories=reference(one(s,C+"cat"),"str")
        values=reference(one(s,C+"val"),"num")
        need(len(label)==1 and label[0].strip() and len(categories)==len(values) and all(k.strip() for k in categories)
             and (not rows or rows[0]["categories"]==categories),"series name or category mismatch")
        rows.append(dict(name=label[0],categories=categories,values=values))
    need(rows and len({s["name"] for s in rows})==len(rows),"missing or ambiguous series")
    need(used==set(cells),"extra workbook data outside chart ranges; review before copying")
    return rows

def extract(deck,page,node):
    """Detach only verified chart frames from a temporary parsed tree."""
    tree=one(node,"./"+P+"cSld/"+P+"spTree")
    frames=[f for f in tree.findall(P+"graphicFrame") if f.find(".//"+C+"chart") is not None]
    rel=deck.rels(page)
    links=[r for r in rel if rel[r][0]=="chart"]
    need(len(frames)==len(links)<=1,"multiple, nested or orphan charts require native editing")
    if not frames:return None
    f=frames[0]
    data=one(f,"./"+A+"graphic/"+A+"graphicData")
    ident=one(f,"./"+P+"nvGraphicFramePr/"+P+"cNvPr")
    need(len(data)==1 and data.get("uri")==URI and one(data,C+"chart").get(R+"id")==links[0]
         and not len(ident) and len([k for n in f.iter() for k in n.attrib if k.startswith(R)])==1,
         "unexpected chart frame metadata")
    chart=rel[links[0]][1]
    need(chart and chart.startswith("ppt/charts/"),"external chart")
    root=deck.xml(chart)
    er=one(root,C+"externalData")
    links=deck.rels(chart)
    need(list(links)==["rId1"] and er.get(R+"id")=="rId1" and links["rId1"][0]=="package"
         and len([k for n in root.iter() for k in n.attrib if k.startswith(R)])==1,
         "chart needs one private rId1 workbook and no other dependencies")
    book=links["rId1"][1]
    need(book and book.startswith("ppt/embeddings/") and book.lower().endswith(".xlsx"),"missing local XLSX")
    payload=deck.z.read(book)
    rows=series_data(root,payload)
    ph=list(f.iter(P+"ph"))
    need(len(ph)<=1 and all(p.get("type","obj") in ("obj","chart") for p in ph),"chart placeholder mismatch")
    tree.remove(f)
    return dict(source=int(ident.get("id")),box=rect(one(f,P+"xfrm")),ph=dict(ph[0].attrib) if ph else None,
                chart_path=chart,xlsx_path=book,chart_digest=sha(deck.z.read(chart)),xlsx_digest=sha(payload),
                series=rows,alt={n:ident.get(n) for n in ("descr","title") if n in ident.attrib})

def plan(info,desc,shapes,occupied,boxes,geo):
    if info is None and desc is None:return None
    need(info and isinstance(desc,dict) and set(desc)=={"shape_id","slot"} and
         all(type(v) is int for v in desc.values()) and info["source"]==desc["shape_id"],"declare source chart id and slot")
    i=str(desc["slot"])
    need(i in shapes and i not in occupied,"chart slot conflict")
    ph=one(shapes[i],"./"+P+"nvSpPr/"+P+"nvPr/"+P+"ph")
    kind=ph.get("type","obj" if i!="0" else None)
    need(kind in {"obj","chart"} and ph.get("orient","horz")=="horz","use horizontal chart or content slot")
    x,y,cw,ch=geo(shapes[i],i,kind)
    w,h=info["box"][2:]
    if cw*h<=ch*w:w,h=cw,cw*h//w
    else:w,h=ch*w//h,ch
    x+=(cw-w)//2;y+=(ch-h)//2
    need(w>=180*12700 and h>=115*12700 and all(x+w<=a or a+c<=x or y+h<=b or b+d<=y for a,b,c,d in boxes.values()),
         "chart overlaps content or needs a larger slot")
    return dict(info,slot=i,ph=dict(ph.attrib),box=(x,y,w,h))

def place(page,info,src):
    if not info:return
    from pptx.opc.constants import CONTENT_TYPE as CT,RELATIONSHIP_TYPE as RT
    from pptx.opc.package import Part
    from pptx.oxml.shapes.graphfrm import CT_GraphicalObjectFrame
    package=page.part.package
    chart=Part(package.next_partname("/ppt/charts/chart%d.xml"),CT.DML_CHART,package,src.z.read(info["chart_path"]))
    book=Part(package.next_partname("/ppt/embeddings/Worksheet%d.xlsx"),BOOK,package,src.z.read(info["xlsx_path"]))
    need(chart.relate_to(book,RT.PACKAGE)=="rId1","workbook link")
    rid=page.part.relate_to(chart,RT.CHART)
    holder=page.placeholders[int(info["slot"])]
    f=CT_GraphicalObjectFrame.new_chart_graphicFrame(holder.shape_id,holder.name,rid,*info["box"])
    one(f,"./"+P+"nvGraphicFramePr/"+P+"cNvPr").attrib.update(info["alt"])
    holder._replace_placeholder_with(f)

def verify(deck,page,node,expected,seen):
    got=extract(deck,page,node)
    need(bool(got)==bool(expected),"missing or unexpected chart")
    if not got:return
    for k in ("chart_path","xlsx_path"):
        need(got[k] not in seen,"duplicated chart or shared workbook in output")
        seen.add(got[k])
    need(all(got[k]==expected[k] for k in ("box","ph","series","chart_digest","xlsx_digest","alt")),
         "chart, workbook, alternative text, geometry or binding drift")
    need(not any(str(int(v.get("idx","0")))==expected["slot"] for v in node.iter(P+"ph")),"duplicate chart slot")
