"""One literal data correction in a native category chart, with exact reconstruction audit."""
import re, posixpath as pp
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile
from lxml import etree as E
from deck import Deck, need, R, P, A, output_file, sha
from edit import hidden, shape, REL_OFFICE, EDIT_REL_TYPES, EDIT_CONTENT_TYPES, OBJECT_NODES

def load(path):
    import json
    def unique(pairs):
        need(len(set(k for k,_ in pairs))==len(pairs),'duplicate plan field')
        return dict(pairs)
    from pathlib import Path
    return json.loads(Path(path).read_text('utf-8-sig'),object_pairs_hook=unique)
C='{http://schemas.openxmlformats.org/drawingml/2006/chart}'
X='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
CT='[Content_Types].xml'
CHART='application/vnd.openxmlformats-officedocument.drawingml.chart+xml'
XLSX='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
def xml(b):
    need(len(b)<16*2**20 and not re.search(br'<!DOCTYPE|<!ENTITY|\x00',b,re.I),'unsupported XML')
    return E.fromstring(b,parser=E.XMLParser(resolve_entities=False,no_network=True))
def enc(root):
    return E.tostring(root,encoding='UTF-8',xml_declaration=True,standalone=True)
def one(seq,why):
    a=list(seq)
    need(len(a)==1,'missing or ambiguous '+why)
    return a[0]
def number(val):
    need(isinstance(val,str) and len(val)<=40 and re.fullmatch(r'-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d{1,3})?',val,re.ASCII),'use a finite raw decimal string')
    v=Decimal(val)
    need(-300<=v.adjusted()<=300,'outside safe numeric range')
    return v
def relfile(name):
    return pp.join(pp.dirname(name),'_rels',pp.basename(name)+'.rels')
def zipbook(parts):
    out=BytesIO()
    with ZipFile(out,'w',8) as z:
        for n,b in parts.items():
            # Stable inner ZIP for a second independent CLI invocation.
            from zipfile import ZipInfo
            z.writestr(ZipInfo(n),b)
    return out.getvalue()
def relcheck(node):
    t=node.get('Target','')
    need(node.get('TargetMode','Internal')=='Internal' and t and not re.search(r'[\\%?#:]|^//',t),'external or noncanonical link')
def reverse(d):
    incoming={}
    for n in d.z.namelist():
        low=n.lower()
        need(not any(w in low for w in ('vbaproject','activex/','_xmlsignatures/','oleobject')),'active or signed deck')
        if 'embeddings/' in low:need(low.endswith('.xlsx'),'non-XLSX embedding')
        if n.endswith('.rels'):
            parent=pp.dirname(pp.dirname(n))
            for r in d.xml(n):
                relcheck(r)
                typ=r.get('Type')
                need(typ in EDIT_REL_TYPES or typ in {REL_OFFICE+'package',REL_OFFICE+'chart'},'unrecognized relation')
                dst=pp.normpath(pp.join(parent,r.get('Target'))).lstrip('/')
                if typ==REL_OFFICE+'package':need(n.startswith('ppt/charts/') and dst.endswith('.xlsx'),'non-chart package')
                incoming.setdefault(dst,[]).append((n,r.get('Id')))
        if n.startswith('ppt/') and n.endswith('.xml'):
            need(not any(k.tag in OBJECT_NODES for k in d.xml(n).iter()),'unsupported embedded object')
    for i in d.xml(CT):
        need(i.get('ContentType','').lower() in EDIT_CONTENT_TYPES|{CHART,XLSX},'unknown file type')
    return incoming
def workbook(b):
    with ZipFile(BytesIO(b)) as z:
        ns=z.namelist()
        need(len(ns)==len(set(ns))<300 and sum(i.file_size for i in z.infolist())<32*2**20,'large/duplicate workbook')
        parts={n:z.read(n) for n in ns}
    for n,raw in parts.items():
        need(re.fullmatch(r'\[Content_Types\]\.xml|_rels/\.rels|docProps/(?:app|core|custom)\.xml|xl/(?:_rels/workbook\.xml\.rels|worksheets/sheet\d+\.xml|workbook\.xml|sharedStrings\.xml|styles\.xml|theme/theme\d+\.xml)',n),'complex workbook part: '+n)
        root=xml(raw)
        if n.endswith('.rels'):
            for r in root:relcheck(r)
        # Some writers emit one empty workbookProtection element even with no password or flags.
        locks=list(root.iter(X+'workbookProtection'))
        if locks:
            flag=one(locks,'workbook protection declaration')
            need(n=='xl/workbook.xml' and flag.getparent() is root and root.tag==X+'workbook'
                 and not flag.attrib and not len(flag) and not (flag.text or '').strip(),
                 'workbook protection requires native review')
        need(not any(k.tag in {X+'f',X+'definedName',X+'mergeCell',X+'sheetProtection',X+'externalReferences'} for k in root.iter()),'formula, merge, protection or external workbook')
    sheet=one(xml(parts['xl/workbook.xml']).iter(X+'sheet'),'worksheet')
    need(sheet.get('state','visible')=='visible','hidden worksheet')
    target=one((r.get('Target') for r in xml(parts['xl/_rels/workbook.xml.rels']) if r.get('Id')==sheet.get(R+'id') and r.get('Type')==REL_OFFICE+'worksheet'),'worksheet relation')
    name=pp.normpath(pp.join('xl',target)).lstrip('/')
    need(name.startswith('xl/worksheets/'),'invalid sheet target')
    s=xml(parts[name])
    strings=[]
    if 'xl/sharedStrings.xml' in parts:
        strings=[''.join(t.text or '' for t in v.iter(X+'t')) for v in xml(parts['xl/sharedStrings.xml']).findall(X+'si')]
    cells={}
    for cell in s.iter(X+'c'):
        addr=cell.get('r')
        need(addr and addr not in cells,'ambiguous cell')
        cells[addr]=cell
    def read(addr,numeric):
        c=cells[addr]
        kind=c.get('t','n')
        if kind=='inlineStr' and not numeric:return ''.join(t.text or '' for t in c.iter(X+'t'))
        v=one(c.findall(X+'v'),'cell value '+addr)
        if numeric:
            need(kind=='n','expected numeric worksheet data')
            return v
        need(kind=='s' and v.text.isdigit(),'expected text cell')
        return strings[int(v.text)]
    return sheet.get('name'),read,parts,name,s

def bind(d,path,precision_fix=None):
    root=xml(d.z.read(path))
    rid=one(root.iter(C+'externalData'),'embedded reference').get(R+'id')
    rel=d.rels(path)
    need(len(rel)==1 and rel[rid][0]=='package','chart has additional dependencies')
    book=rel[rid][1]
    need(book.endswith('.xlsx'),'expected .xlsx')
    sheet,read,parts,name,s=workbook(d.z.read(book))
    for n in ('errBars','trendline','dLbl','extLst','pivotSource','numLit','strLit'):
        need(next(root.iter(C+n),None) is None,'review complex chart: '+n)
    need(not any(t.tag.endswith('Chart') and t.tag not in (C+'barChart',C+'lineChart',C+'pieChart',C+'areaChart') for t in root.iter() if isinstance(t.tag,str)),'need simple category chart')
    formulas=[]
    def values(node,numeric):
        ref=one(node.findall(C+('numRef' if numeric else 'strRef')),'data reference')
        f=one(ref.findall(C+'f'),'range')
        formulas.append(f)
        m=re.fullmatch(r"(.+)!\$?([A-Z]{1,3})\$?([1-9]\d*)(?::\$?([A-Z]{1,3})\$?([1-9]\d*))?",f.text)
        need(m and m[1] in (sheet,"'"+sheet.replace("'","''")+"'") and m[4] in (None,m[2]),'need vertical literal range on one sheet')
        first=int(m[3]);count=int(m[5] or first)-first+1
        cache=one(ref.findall(C+('numCache' if numeric else 'strCache')),'cache')
        pts=cache.findall(C+'pt')
        need(0<count==len(pts)==int(cache.find(C+'ptCount').get('val'))<=5000,'incomplete range/cache')
        out=[]
        for i,pt in enumerate(pts):
            need(int(pt.get('idx'))==i,'point order or gap')
            addr=m[2]+str(first+i)
            v=one(pt.findall(C+'v'),'cached point')
            actual=read(addr,numeric)
            if numeric:
                cache_num=number(v.text);book_num=number(actual.text)
                if precision_fix is not None and addr==precision_fix['cell']:
                    need((v.text,actual.text)==(precision_fix['old'],precision_fix['old_workbook'])
                         and cache_num!=book_num,'expected cache and workbook values differ from plan')
                else:
                    need(cache_num==book_num,'stale chart cache at '+addr+': cache='+v.text+', workbook='+actual.text)
            else:
                need(v.text==actual,'stale chart cache at '+addr)
            out.append((addr,v,actual))
        return out
    points={}
    for ser in root.iter(C+'ser'):
        label=one(values(ser.find(C+'tx'),False),'series title')[2]
        cats=values(ser.find(C+'cat'),False)
        vals=values(ser.find(C+'val'),True)
        need(len(cats)==len(vals),'category and point count')
        for cat,(addr,v,cell) in zip(cats,vals):
            need(addr not in points,'shared data cell within chart')
            points[addr]=(label,cat[2],v,cell)
    need(points and set(formulas)==set(root.iter(C+'f')),'other formulas or missing data')
    return root,book,parts,name,s,points
def frame(page,sid):
    sid=str(sid)
    tree=page.find(P+'cSld/'+P+'spTree')
    one((i for i in tree.iter(P+'cNvPr') if i.get('id')==sid),'shape id')
    selected=one((f for f in tree.findall(P+'graphicFrame') if f.find(P+'nvGraphicFramePr/'+P+'cNvPr').get('id')==sid),'top-level frame')
    need(selected.find(P+'nvGraphicFramePr/'+P+'cNvPr').get('hidden','0') in ('0','false'),'hidden frame')
    return selected
def linknodes(d,page,part,back,j):
    notes=d.target(part,'notesSlide',True)
    body=xml(d.z.read(notes)) if notes else None
    seen=set()
    touched=False
    old,new=j['old'],j['new']
    pattern=r'(?<![\d.,+\-])'+re.escape(old)+r'(?!\d|[.,]\d)'
    for link in j['links']:
        typ=link['kind']
        need(set(link)==({'kind','shape_id','row','col'} if typ=='table' else {'kind','shape_id','text'}),'unknown or missing linked object fields')
        sid=link['shape_id']
        if typ=='table':
            table=one(frame(page,sid).iter(A+'tbl'),'table')
            r,c=link['row'],link['col']
            need(type(r)==type(c)==int and min(r,c)>=0,'zero-based table coordinates')
            cell=table.findall(A+'tr')[r].findall(A+'tc')[c]
            need(not any(cell.get(k) for k in ['rowSpan','gridSpan','hMerge','vMerge']),'merged cell')
            expected=old
            sp=cell
        else:
            need(typ in ('notes','text'),'unknown link kind')
            if typ=='notes':
                need(notes and len(back[notes])==1 and d.target(notes,'slide')==part,'missing or shared notes')
                touched=True
            owner=body if typ=='notes' else page
            sp=shape(owner,sid)
            need(hidden(owner,sp) is False,'hidden annotation')
            if typ=='notes':need(sp.find(".//"+P+"ph[@type='body']") is not None,'not speaker notes body')
            expected=link['text']
        node=one((t for t in sp.iter(A+'t') if t.text==expected),'exact linked text')
        need(node not in seen and node.getparent().tag==A+'r' and not any(k.tag in (A+'hlinkClick',A+'hlinkMouseOver') for k in node.getparent().iter()),'duplicate or linked run')
        if typ=='table':one(sp.iter(A+'t'),'isolated cell')
        changed,n=re.subn(pattern,new,node.text)
        need(n==1,'linked run must contain exactly one matching number')
        node.text=changed
        seen.add(node)
    # Equivalent decimal spellings in the target text need human review if not explicitly linked.
    def matches(t):
        for val in re.findall(r'(?<![\d.])[+-]?\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?(?!\d)',t):
            if Decimal(val)==number(old):return True
        return False
    for owner in [page,body]:
        if owner is None:continue
        for para in owner.iter(A+'p'):
            content=''.join(t.text or '' for t in para.iter(A+'t'))
            need(not matches(content),'possible old value in unapproved text, table or notes; reconcile scope before editing')
    return {notes:enc(body)} if touched else {}

def select(d,part,page,sid):
    chart=one(frame(page,sid).iter(C+'chart'),'native chart')
    rid=chart.get(R+'id')
    need(sum(v==rid for k in page.iter() for a,v in k.attrib.items() if a.startswith(R))==1,'same-slide shared chart id')
    kind,path,_=d.rels(part)[rid]
    need(kind=='chart' and path.startswith('ppt/charts/'),'not an internal chart')
    return rid,path
def candidates(d,page,part):
    items=[]
    name=d.target(part,'notesSlide',True)
    for kind,tree in [('text',page),('notes',d.xml(name) if name else None)]:
        if tree is None:continue
        root=tree.find(P+'cSld/'+P+'spTree')
        for sp in root.findall(P+'sp'):
            if kind=='notes' and sp.find(".//"+P+"ph[@type='body']") is None:continue
            fid=sp.find(P+'nvSpPr/'+P+'cNvPr').get('id')
            for t in sp.iter(A+'t'):
                if t.text:items.append(dict(kind=kind,shape_id=fid,text=t.text))
    for g in page.findall(P+'cSld/'+P+'spTree/'+P+'graphicFrame'):
        fid=g.find(P+'nvGraphicFramePr/'+P+'cNvPr').get('id')
        for tbl in g.iter(A+'tbl'):
            for i,r in enumerate(tbl.findall(A+'tr')):
                for c,v in enumerate(r.findall(A+'tc')):
                    items.append(dict(kind='table',shape_id=fid,row=i,col=c,display=''.join(t.text or '' for t in v.iter(A+'t'))))
    return items

def inventory(d):
    back=reverse(d)
    rows=[]
    for sid,part in zip(d.ids,d.pages):
        page=d.xml(part)
        for f in page.iter(P+'graphicFrame'):
            if next(f.iter(C+'chart'),None) is None:continue
            fid=f.find(P+'nvGraphicFramePr/'+P+'cNvPr').get('id')
            info=dict(slide_id=sid,shape_id=fid,hidden_slide=hidden(page))
            try:
                _,path=select(d,part,page,fid)
                _,book,_,_,_,points=bind(d,path)
                info.update(chart=path,workbook=book,references=back[path],workbook_references=back[book],
                            cells=[dict(cell=a,series=label,category=cat,value=v.text) for a,(label,cat,v,_) in points.items()],
                            possible_links=candidates(d,page,part))
            except Exception as ex:info.update(review=str(ex))
            rows.append(info)
    return rows
def build(d,j):
    back=reverse(d)
    fields={'slide_id','shape_id','series','category','cell','old','new','source','why','links'}
    fix='old_workbook' in j
    need(set(j)==(fields|{'old_workbook'} if fix else fields) and isinstance(j['links'],list),'expected one complete correction and explicit links')
    need(all(isinstance(j[k],str) and j[k].strip() for k in ('source','why','series','category','cell')),'source, reason and labels required')
    old,new=number(j['old']),number(j['new'])
    if fix:
        # Only repair a single, explicitly identified worksheet value to the exact
        # unmodified chart literal confirmed against the source. No fuzzy matches.
        need(j['old']==j['new'] and number(j['old_workbook'])!=old and not j['links'],
             'workbook repair requires unchanged verified chart value and no linked edits')
    need((fix or old!=new) and len(new.normalize().as_tuple().digits)<=15 and Decimal(str(float(new)))==new,'no change or unsupported precision')
    sid=str(j['slide_id'])
    part=d.pages[d.ids.index(sid)]
    page=xml(d.z.read(part))
    need(hidden(page) is False,'hidden slide')
    rid,path=select(d,part,page,j['shape_id'])
    root,book,parts,name,s,points=bind(d,path,j if fix else None)
    label,cat,v,cell=points[j['cell']]
    need((label,cat,number(v.text))==(j['series'],j['category'],old),'series, category or previous value mismatch')
    need(not any(re.search(r'(?<![0-9.])'+re.escape(j['old'])+r'(?![0-9.])',i.text or '') for i in root.iter(A+'t')),'static chart annotation requires native review')
    edits=linknodes(d,page,part,back,j)
    if any(k['kind']!='notes' for k in j['links']):edits[part]=enc(page)
    # Fork only relationships that would otherwise propagate changes to another consumer.
    fork=len(back[path])>1
    split=fork or len(back[book])>1
    types=xml(d.z.read(CT))
    def fresh(old,stem,ext):
        base=pp.dirname(old)
        existing={n.lower() for n in d.z.namelist()}
        for i in range(1,10001):
            n=pp.join(base,stem+str(i)+ext)
            if not ({n.lower(),relfile(n).lower()} & existing):break
        else:raise ValueError('part limits')
        specific=[c for c in types if c.get('PartName')=='/'+old]
        if specific:
            from copy import deepcopy
            node=deepcopy(one(specific,'part type'))
            node.set('PartName','/'+n)
            types.append(node)
        else:one((c for c in types if c.get('Extension')==ext[1:] and c.get('ContentType')==XLSX),'xlsx default')
        return n
    cp=fresh(path,'chart','.xml') if fork else path
    bp=fresh(book,'Microsoft_Excel_Sheet','.xlsx') if split else book
    if split:
        rel=xml(d.z.read(relfile(path)))
        one(rel,'chart relation').set('Target',pp.relpath(bp,pp.dirname(cp)))
        edits[relfile(cp)]=enc(rel)
        edits[CT]=enc(types)
    if fork:
        rel=xml(d.z.read(relfile(part)))
        one((r for r in rel if r.get('Id')==rid),'slide relation').set('Target',pp.relpath(cp,pp.dirname(part)))
        edits[relfile(part)]=enc(rel)
    v.text=cell.text=j['new']
    parts[name]=enc(s)
    edits[bp]=zipbook(parts)
    if not fix or fork:edits[cp]=d.z.read(path) if fix else enc(root)
    report=dict(correction=j,chart_before=path,chart_after=cp,chart_refs=back[path],workbook_before=book,
                workbook_after=bp,book_refs=back[book],points_checked=len(points),authorized_parts=sorted(edits),
                preserved_parts=len(set(d.z.namelist())-set(edits)),remaining_review='Inspect other references, units, rounding, labels, notes and actual paired renders.')
    return edits,report
def verify(d,out,j,edits,report):
    names=set(d.z.namelist())
    need(names|set(edits)==set(out.z.namelist()),'unexpected or missing part')
    for n in out.z.namelist():
        expected=edits[n] if n in edits else d.z.read(n)
        need(out.z.read(n)==expected,'unauthorized or incorrect part: '+n)
    part=out.pages[out.ids.index(str(j['slide_id']))]
    _,path=select(out,part,out.xml(part),j['shape_id'])
    _,book,_,_,_,points=bind(out,path)
    label,cat,v,cell=points[j['cell']]
    need(path==report['chart_after'] and book==report['workbook_after'] and
         (label,cat,v.text,cell.text)==(j['series'],j['category'],j['new'],j['new']),'readback failed')
    report['readback']={'cache':v.text,'workbook':cell.text}
    return report
def main(mode,path,plan=None,out=None):
    with Deck(path) as d:
        if mode=='list':
            need(plan is None and out is None,'list SOURCE only')
            return inventory(d)
        need(mode in ('edit','audit'),'list SOURCE | edit|audit SOURCE PLAN RESULT')
        j=load(plan)
        edits,report=build(d,j)
        if mode=='edit':
            b=BytesIO()
            with ZipFile(b,'w',8) as z:
                for n in d.z.namelist():
                    z.writestr(n,edits[n] if n in edits else d.z.read(n))
                for n in sorted(set(edits)-set(d.z.namelist())):z.writestr(n,edits[n])
            with Deck(b) as trial:verify(d,trial,j,edits,report)
            with output_file(out) as dest:dest.write(b.getvalue())
        with Deck(out) as result:verify(d,result,j,edits,report)
        from pathlib import Path
        report['sha256']={k:sha(Path(p).read_bytes()) for k,p in [('original',path),('plan',plan),('revised',out)]}
        return report
if __name__=='__main__':
    import sys, json
    try:
        result=main(*sys.argv[1:])
        print(json.dumps(dict(ok=True,audit=result,render_checked=False,
          next='Review all bindings before edit.' if sys.argv[1]=='list' else 'Reopen and export both decks in the same application. Compare with chart_diff.py and inspect manually.'),indent=2))
    except Exception as ex:
        print(json.dumps(dict(ok=False,reason=str(ex),type=type(ex).__name__)))
        sys.exit(1)
