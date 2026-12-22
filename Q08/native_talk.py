"""Build a compact, editable presentation on real template slots. No Office execution."""
from pathlib import Path
from decimal import Decimal
from zipfile import ZipFile, ZIP_DEFLATED
from io import BytesIO
import posixpath as pp, json, re, unicodedata, math, sys
from lxml import etree as X
from deck import Deck, need, clean, sha
from proof import digest
from seminar import xml,local,get_slots

ns=dict(p='http://schemas.openxmlformats.org/presentationml/2006/main',
        a='http://schemas.openxmlformats.org/drawingml/2006/main',
        c='http://schemas.openxmlformats.org/drawingml/2006/chart',
        r='http://schemas.openxmlformats.org/officeDocument/2006/relationships',
        rel='http://schemas.openxmlformats.org/package/2006/relationships',
        ct='http://schemas.openxmlformats.org/package/2006/content-types')
def tag(q):
    k,x=q.split(':')
    return '{'+ns[k]+'}'+x
def add(root,q,**attrs):
    return X.SubElement(root,tag(q),{tag(k) if ':' in k else k:str(v) for k,v in attrs.items()})
def start(q):
    return X.Element(tag(q),nsmap={k:ns[k] for k in ('p','a','r','c')})
def save(el): return X.tostring(el,encoding='UTF-8',xml_declaration=True,standalone=True)
def relname(file):return pp.join(pp.dirname(file),'_rels',pp.basename(file)+'.rels')
def relations(seq):
    r=X.Element(tag('rel:Relationships'),nsmap={None:ns['rel']})
    for rid,kind,dest in seq:
        add(r,'rel:Relationship',Id=rid,Type=ns['r']+'/'+kind,Target=dest)
    return save(r)

def base(kind):
    r=start('p:'+kind)
    sp=add(add(r,'p:cSld'),'p:spTree')
    group=add(sp,'p:nvGrpSpPr')
    add(group,'p:cNvPr',id=1,name='')
    add(group,'p:cNvGrpSpPr')
    add(group,'p:nvPr')
    add(sp,'p:grpSpPr')
    add(add(r,'p:clrMapOvr'),'a:masterClrMapping')
    return r,sp

def node(sp,name,id_,kind,idx):
    elt=add(sp,'p:'+kind)
    suffix={'sp':'Sp','graphicFrame':'GraphicFrame','pic':'Pic'}[kind]
    nv=add(elt,'p:nv'+suffix+'Pr')
    add(nv,'p:cNvPr',id=id_,name=name)
    add(nv,'p:cNv'+suffix+'Pr')
    attr=dict(idx=idx)
    if name=='Notes':attr['type']='body'
    elif name=='Slide image':attr['type']='sldImg'
    elif kind=='sp':attr['type']=name.split('_')[0]
    add(add(nv,'p:nvPr'),'p:ph',**attr)
    return elt

def textbody(owner,key,lines,size=None,center=False,table=False):
    body=add(owner,('a:' if table else 'p:')+'txBody')
    prop=add(body,'a:bodyPr')
    if size and not table:
        prop.set('anchor','ctr')
        prop.set('wrap','square')
        add(prop,'a:noAutofit')
    add(body,'a:lstStyle')
    for text in lines:
        par=add(body,'a:p')
        attrs={'marL':0,'indent':0}
        if center:attrs['algn']='ctr'
        if table and key=='value':attrs['algn']='r'
        style=add(par,'a:pPr',**attrs)
        if key in ('body','obj') and size:
            add(add(style,'a:spcAft'),'a:spcPts',val=1000)
        add(style,'a:buNone')
        run=add(par,'a:r')
        attr={}
        if size:attr.update(sz=int(size*100))
        if key=='header':attr.update(b=1)
        add(run,'a:rPr',**attr)
        add(run,'a:t').text=text
    return body

def frame(parent,box):
    x,y,r,b=box
    add(parent,'a:off',x=x,y=y)
    add(parent,'a:ext',cx=r-x,cy=b-y)
def table(data,mat,box):
    t=add(data,'a:tbl')
    pr=add(t,'a:tblPr',firstRow=1,bandRow=1)
    add(pr,'a:tableStyleId').text='{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}'
    grid=add(t,'a:tblGrid')
    x,y,r,b=box
    for _ in mat[0]:add(grid,'a:gridCol',w=(r-x)//len(mat[0]))
    need((b-y)//len(mat)>30*12700 and (r-x)//len(mat[0])>65*12700,
         'table too dense for placeholder; select the comparison and its uncertainty')
    for i,row in enumerate(mat):
        line=add(t,'a:tr',h=(b-y)//len(mat))
        for j,val in enumerate(row):
            cell=add(line,'a:tc')
            textbody(cell,'header' if not i else ('label' if not j else 'value'),[val],17,table=True)
            add(cell,'a:tcPr',anchor='ctr')

def chart(e,s,font):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb=Workbook()
    sheet=wb.active
    sheet.title='Evidence'
    values=e['values']
    title=e['name']+' ('+e['unit']+')'
    table=[['Category',title]]+[[label,n] for label,n,_ in values]+[[],['Source',s['citation']]]
    for row in table:sheet.append(row)
    for row in sheet:
        for c in row:
            if type(c.value)==str:c.data_type='s'
            c.font=Font(name=font,size=12,bold=c.row==1)
            if c.column==2 and 2<=c.row<=len(values)+1:c.number_format=e['format']
    sheet.column_dimensions['A'].width=25
    sheet.column_dimensions['B'].width=48
    out=BytesIO()
    wb.save(out)
    # Excel and chart caches must store the identical decimal, even if
    # openpyxl chose a longer spelling of the same binary float.
    part='xl/worksheets/sheet1.xml'
    edited=BytesIO()
    with ZipFile(out) as src, ZipFile(edited,'w',ZIP_DEFLATED) as dst:
        sheetxml=xml(src.read(part))
        for i,(_,v,_) in enumerate(values,2):
            sheetxml.find('.//{*}c[@r="B%d"]/{*}v'%i).text=str(v)
        for f in src.namelist():
            dst.writestr(f,save(sheetxml) if f==part else src.read(f))
    out=edited
    root=start('c:chartSpace')
    add(root,'c:lang',val='en-US')
    ch=add(root,'c:chart')
    tx=add(add(add(ch,'c:title'),'c:tx'),'c:rich')
    add(tx,'a:bodyPr')
    add(tx,'a:lstStyle')
    r=add(add(tx,'a:p'),'a:r')
    add(r,'a:rPr',sz=1600,b=1)
    add(r,'a:t').text=title
    add(ch.find('c:title',ns),'c:overlay',val=0)
    plot=add(ch,'c:plotArea')
    bar=add(plot,'c:barChart')
    add(bar,'c:barDir',val='col')
    add(bar,'c:grouping',val='clustered')
    ser=add(bar,'c:ser')
    add(ser,'c:idx',val=0)
    add(ser,'c:order',val=0)
    def series(field,fmt,ran,vals):
        ref=add(add(ser,'c:'+field),'c:'+fmt+'Ref')
        add(ref,'c:f').text='Evidence!'+ran
        cache=add(ref,'c:'+fmt+'Cache')
        if fmt=='num':add(cache,'c:formatCode').text=e['format']
        add(cache,'c:ptCount',val=len(vals))
        for i,v in enumerate(vals):add(add(cache,'c:pt',idx=i),'c:v').text=str(v)
    series('tx','str','$B$1',[title])
    add(add(add(ser,'c:spPr'),'a:solidFill'),'a:schemeClr',val='accent1')
    series('cat','str','$A$2:$A$'+str(len(values)+1),[v[0] for v in values])
    series('val','num','$B$2:$B$'+str(len(values)+1),[v[1] for v in values])
    labels=add(bar,'c:dLbls')
    add(labels,'c:numFmt',formatCode=e['format'],sourceLinked=0)
    add(labels,'c:dLblPos',val='outEnd')
    for k in ['showLegendKey','showVal','showCatName','showSerName']:add(labels,'c:'+k,val=int(k=='showVal'))
    add(bar,'c:gapWidth',val=75)
    for i in (10,20):add(bar,'c:axId',val=i)
    for key,i,pos in [('catAx',10,'b'),('valAx',20,'l')]:
        a=add(plot,'c:'+key)
        add(a,'c:axId',val=i)
        scale=add(a,'c:scaling')
        add(scale,'c:orientation',val='minMax')
        if i==20 and min(v[1] for v in values)>=0:
            if e['unit']=='%' and max(v[1] for v in values)<=1:add(scale,'c:max',val=1)
            add(scale,'c:min',val=0)
        add(a,'c:delete',val=0)
        add(a,'c:axPos',val=pos)
        if i==20:
            # Avoid a gridline crossing a label near the top of the scale.
            add(a,'c:numFmt',formatCode='0%' if e['unit']=='%' else 'General',sourceLinked=0)
        add(a,'c:tickLblPos',val='low')
        add(a,'c:crossAx',val=30-i)
        add(a,'c:crosses',val='autoZero')
        if i==20:add(a,'c:crossBetween',val='between')
    add(ch,'c:plotVisOnly',val=1)
    tx=add(root,'c:txPr')
    add(tx,'a:bodyPr')
    add(tx,'a:lstStyle')
    add(add(add(add(tx,'a:p'),'a:pPr'),'a:defRPr',sz=1400),'a:latin',typeface=font)
    add(add(root,'c:externalData',**{'r:id':'rId1'}),'c:autoUpdate',val=0)
    return save(root),out.getvalue()

def panel_bytes(path,rec):
    import fitz
    with fitz.open(path) as paper:
        box=fitz.Rect(rec['pdf_box'])
        page=paper[rec['page']-1]
        need(not page.rotation and page.rect.contains(box) and box.width*box.height<2500000,'review image clipping manually')
        return page.get_pixmap(clip=box,matrix=fitz.Matrix(3,3),annots=False).tobytes('png')

def artwork(tree,s,i,package,ct,rels,folder,font):
    e=s['exhibit']
    box=s['geometry']['exhibit']
    x,y,r,b=box
    typ=e['type']
    idx=s['slots']['exhibit']
    if typ=='image':
        from PIL import Image
        path=local(folder,e['asset'])
        rec=s['sources'][e['source']]
        img=panel_bytes(path,rec) if 'pdf_box' in rec else path.read_bytes()
        with Image.open(BytesIO(img)) as im:
            need(im.format in ('PNG','JPEG'),'lossless PNG or JPEG required')
            ext='png' if im.format=='PNG' else 'jpeg'
            w,h=im.size
            im.verify()
        fac=min((r-x)/w,(b-y)/h)
        left=(x+r-int(w*fac))//2
        top=(y+b-int(h*fac))//2
        framebox=(left,top,left+int(w*fac),top+int(h*fac))
        file='ppt/media/seminar'+str(i)+'.'+ext
        ct(file,'image/'+ext)
        package[file]=img
        rels.append(('rId3','image',pp.relpath(file,'ppt/slides')))
        ph=node(tree,'Evidence',4,'pic',idx)
        ph.find('.//p:cNvPr',ns).set('descr',e['panel'])
        fill=add(ph,'p:blipFill')
        add(fill,'a:blip',**{'r:embed':'rId3'})
        add(add(fill,'a:stretch'),'a:fillRect')
        prop=add(ph,'p:spPr')
        frame(add(prop,'a:xfrm'),framebox)
        add(add(prop,'a:prstGeom',prst='rect'),'a:avLst')
        return
    ph=node(tree,'Evidence',4,'graphicFrame',idx)
    if typ=='table':
        h=min(b-y,len(e['values'])*54*12700)
        top=(y+b-h)//2
        box=(x,top,r,top+h)
    frame(add(ph,'p:xfrm'),box)
    data=add(add(ph,'a:graphic'),'a:graphicData',uri=ns['c'] if typ=='chart' else ns['a'].rsplit('/',1)[0]+'/table')
    if typ=='table':
        table(data,e['values'],box)
        return
    dest='ppt/charts/seminar%d.xml'%i
    book='ppt/embeddings/seminar%d.xlsx'%i
    ct(dest,'application/vnd.openxmlformats-officedocument.drawingml.chart+xml')
    ct(book,'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    package[dest],package[book]=chart(e,s,font)
    package[relname(dest)]=relations([('rId1','package',pp.relpath(book,'ppt/charts'))])
    rels.append(('rId3','chart',pp.relpath(dest,'ppt/slides')))
    add(data,'c:chart',**{'r:id':'rId3'})

def make(talk,template,folder,out):
    slots=get_slots(template)
    with ZipFile(template) as z:
        files={f:z.read(f) for f in z.namelist()}
    need(not any(f.endswith('.bin') for f in files),'use a macro-free template')
    ctroot=xml(files['[Content_Types].xml'])
    def ct(path,typ):
        add(ctroot,'ct:Override',PartName='/'+path,ContentType=typ)
    doc='ppt/presentation.xml'
    main=xml(files[doc])
    rel=xml(files[relname(doc)])
    old=main.find('p:sldIdLst',ns)
    if old is not None:
        need(not len(old) or talk['template_mode']=='layout_library','template contains slides; explicitly authorize sample replacement')
        need(not main.xpath('//*[local-name()="sectionLst" or local-name()="custShowLst"]'),'requires custom section handling')
        main.remove(old)
    for child in list(rel):
        if child.get('Type').endswith('/slide'):rel.remove(child)
    def link(key,kind,path):
        need(not any(z.get('Id')==key for z in rel),'duplicate relationship')
        add(rel,'rel:Relationship',Id=key,Type=ns['r']+'/'+kind,Target=path)
    notes=next((z.get('Target') for z in rel if z.get('Type').endswith('/notesMaster')),None)
    if not notes:
        notes='notesMasters/notesMaster1.xml'
        m,tree=base('notesMaster')
        m.remove(m.find('p:clrMapOvr',ns))
        add(m,'p:clrMap',bg1='lt1',tx1='dk1',bg2='lt2',tx2='dk2',hlink='hlink',folHlink='folHlink',
            **{'accent'+str(i):'accent'+str(i) for i in range(1,7)})
        for k,name,box in [(2,'Slide image',(540000,540000,6300000,4400000)),(3,'Notes',(540000,4700000,6300000,8600000))]:
            q=node(tree,name,k,'sp',k-2)
            frame(add(add(q,'p:spPr'),'a:xfrm'),box)
        path='ppt/'+notes
        ct(path,'application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml')
        files[path]=save(m)
        theme=slots['layouts'][talk['slides'][0]['layout']]['theme']
        # PowerPoint requires a dedicated theme part for a newly created notes master.
        clone='ppt/theme/seminarNotesTheme.xml'
        need(clone not in files,'duplicate notes theme')
        ct(clone,'application/vnd.openxmlformats-officedocument.theme+xml')
        files[clone]=files[theme]
        if relname(theme) in files:files[relname(clone)]=files[relname(theme)]
        files[relname(path)]=relations([('rId1','theme',pp.relpath(clone,pp.dirname(path)))])
        link('rSeminarNotes','notesMaster',notes)
        idx=main.index(main.find('p:sldMasterIdLst',ns))+1
        lst=X.Element(tag('p:notesMasterIdLst'))
        main.insert(idx,lst)
        add(lst,'p:notesMasterId',**{'r:id':'rSeminarNotes'})
    seq=X.Element(tag('p:sldIdLst'))
    main.insert(main.index(main.find('p:sldSz',ns)),seq)
    for i,s in enumerate(talk['slides'],1):
        layout=s['layout']
        info=slots['layouts'][layout]
        path='ppt/slides/seminar%d.xml'%i
        note='ppt/notesSlides/seminar%d.xml'%i
        need(path not in files and note not in files,'use original template')
        ct(path,'application/vnd.openxmlformats-officedocument.presentationml.slide+xml')
        ct(note,'application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml')
        rid='rSeminar'+str(i)
        link(rid,'slide',pp.relpath(path,'ppt'))
        add(seq,'p:sldId',id=255+i,**{'r:id':rid})
        sl,tree=base('sld')
        ties=[('rId1','slideLayout',pp.relpath(layout,'ppt/slides')),('rId2','notesSlide',pp.relpath(note,'ppt/slides'))]
        for j,key in enumerate(('title','body'),2):
            idx=s['slots'][key]
            kind=info['slots'][idx]['kind']
            item=node(tree,kind+'_'+key,j,'sp',idx)
            add(item,'p:spPr')
            size=s.get(key+'_pt')
            if size is not None:need(type(size)==int and 16<=size<=54,'invalid text point size')
            textbody(item,kind,s[key].splitlines(),size,kind in ('ctrTitle','subTitle'))
        if 'exhibit' in s:artwork(tree,s,i,files,ct,ties,folder,talk['font'])
        files[path]=save(sl)
        files[relname(path)]=relations(ties)
        nn,st=base('notes')
        add(node(st,'Slide image',2,'sp',0),'p:spPr')
        body=node(st,'Notes',3,'sp',1)
        add(body,'p:spPr')
        textbody(body,'Notes',note_lines(s))
        files[note]=save(nn)
        files[relname(note)]=relations([('rId1','slide',pp.relpath(path,'ppt/notesSlides')),
            ('rId2','notesMaster',pp.relpath(pp.normpath(pp.join('ppt',notes)).lstrip('/'),'ppt/notesSlides'))])
    files[doc]=save(main)
    files[relname(doc)]=save(rel)
    # Discard unused sample slide trees, their private notes, images and media.
    # Keep only parts reachable from the package root; never follow external targets.
    keep=set()
    def reach(path):
        if path in keep:return
        keep.add(path)
        rn=relname(path)
        if rn not in files:return
        keep.add(rn)
        for child in xml(files[rn]):
            need(child.get('TargetMode')!='External','remove external template links first')
            if path=='' and child.get('Type').endswith('/thumbnail'):continue
            nxt=pp.normpath(pp.join(pp.dirname(path),child.get('Target'))).lstrip('/')
            need(nxt in files,'cannot resolve template part '+nxt)
            reach(nxt)
    top=xml(files['_rels/.rels'])
    for entry in list(top):
        if entry.get('Type').endswith('/thumbnail'):top.remove(entry)
    files['_rels/.rels']=save(top)
    reach('')
    for z in list(ctroot):
        if z.get('PartName') and z.get('PartName').lstrip('/') not in keep:ctroot.remove(z)
    with ZipFile(out/'talk.pptx','x',ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml',save(ctroot))
        for name in sorted(keep-{''}):z.writestr(name,files[name])
    (out/'map.json').write_text(json.dumps(talk,ensure_ascii=False,indent=2),encoding='utf8')

def note_lines(s):
    return [*s['note'].splitlines(),'','',s['citation']]+[s['sources'][a]['loc'] for a in s['refs']]
def verify(talk,template,folder,out,pdf=None):
    from deck import load
    path=out/'talk.pptx'
    need(json.loads(json.dumps(talk,ensure_ascii=False))==load(out/'map.json'),'source mapping or registered plan changed')
    rows=[]
    pdfstatus=[]
    panels={}
    with Deck(path) as d, Deck(template) as t:
        need(d.size==t.size and len(d.pages)==len(talk['slides']),'wrong canvas or page count')
        for i,(p,s) in enumerate(zip(d.pages,talk['slides']),1):
            layout=s['layout']
            need(d.target(p,'slideLayout')==layout,'layout changed')
            chain=[layout,t.target(layout,'slideMaster')]
            chain.append(t.target(chain[-1],'theme'))
            for part in chain:need(d.fingerprint(part)==t.fingerprint(part),'template part changed')
            raw=xml(d.z.read(p))
            need(raw.get('show','1') in ('1','true'),'hidden slide')
            shapes=raw.find('p:cSld/p:spTree',ns)[2:]
            need(len(shapes)==len(s['slots']),'unregistered objects')
            expected={}
            for role,o in zip(['title','body','exhibit'],shapes):
                ph=o.find('.//p:ph',ns)
                meta=o.find('./*/p:cNvPr',ns)
                need(meta is not None and meta.get('hidden','0') in ('0','false'),'hidden shape')
                need(ph is not None and int(ph.get('idx','0'))==s['slots'][role],'wrong placeholder')
                if role!='exhibit':
                    value='\n'.join(o.xpath('.//a:t/text()',namespaces=ns))
                    need(value==s[role],s['key']+' text mismatch: '+role)
                    expected[role]=value.splitlines()
                    need(o.find('p:spPr/a:xfrm',ns) is None,'text moved from its layout')
                    continue
                e=s['exhibit']
                typ=e['type']
                if typ=='table':
                    table=[[clean(''.join(c.xpath('.//a:t/text()',namespaces=ns))) for c in row] for row in o.findall('.//a:tr',ns)]
                    need(table==e['values'],'wrong table data')
                    need(o.find('.//a:graphicData',ns).get('uri')==ns['a'].rsplit('/',1)[0]+'/table','invalid table URI')
                    expected[role]=[v for line in table for v in line]
                elif typ=='chart':
                    from openpyxl import load_workbook
                    chart=d.target(p,'chart')
                    cx=xml(d.z.read(chart))
                    need(len(cx.findall('.//c:ser',ns))==1 and cx.find('.//c:barChart',ns) is not None,'wrong chart')
                    need(cx.find('.//c:dLbls/c:numFmt',ns).get('formatCode')==e['format'],'display precision')
                    labels=cx.xpath('.//c:cat//c:pt/c:v/text()',namespaces=ns)
                    vals=list(map(float,cx.xpath('.//c:val//c:pt/c:v/text()',namespaces=ns)))
                    head=e['name']+' ('+e['unit']+')'
                    n=len(e['values'])
                    need(cx.xpath('.//c:f/text()',namespaces=ns)==['Evidence!$B$1','Evidence!$A$2:$A$'+str(n+1),'Evidence!$B$2:$B$'+str(n+1)],'wrong chart formulas')
                    need(cx.xpath('.//c:title//a:t/text()',namespaces=ns)==[head],'chart title')
                    need(labels==[x[0] for x in e['values']] and vals==[x[1] for x in e['values']],'cached chart mismatch')
                    data=d.z.read(d.target(chart,'package'))
                    with ZipFile(BytesIO(data)) as content:
                        cells=xml(content.read('xl/worksheets/sheet1.xml'))
                        stored=[Decimal(cells.find('.//{*}c[@r="B%d"]/{*}v'%i).text) for i in range(2,n+2)]
                    plotted=list(map(Decimal,cx.xpath('.//c:val//c:pt/c:v/text()',namespaces=ns)))
                    need(stored==plotted==[Decimal(str(v)) for v in vals],'decimal mismatch in workbook/cache')
                    book=load_workbook(BytesIO(data),read_only=True)
                    try:
                        sheet=book['Evidence']
                        needed=[('Category',head)]+list(zip(labels,vals))+[(None,None),('Source',s['citation'])]
                        need(list(sheet.values)==needed,'chart and editable workbook disagree')
                    finally:
                        book.close()
                    expected[role]=labels+[v[2] for v in e['values']]+[head]
                else:
                    target=d.target(p,'image')
                    need(sha(d.z.read(target))==s['sources'][e['source']]['asset_sha256'],'wrong panel')
                    need(o.find('.//a:srcRect',ns) is None,'figure cropped')
                x,y,r,b=s['geometry']['exhibit']
                tr=o.find('.//p:xfrm',ns) if typ!='image' else o.find('.//a:xfrm',ns)
                off,ext=tr.find('a:off',ns),tr.find('a:ext',ns)
                dx,dy=int(off.get('x')),int(off.get('y'))
                w,h=int(ext.get('cx')),int(ext.get('cy'))
                if typ=='image' and pdf:
                    from visible import inspect
                    panels[i]=inspect(i,d.z.read(target),(dx,dy,w,h),d.size,pdf)
                need(dx>=x and dy>=y and dx+w<=r and dy+h<=b and w>0 and h>0,'exhibit outside target')
            nm=d.target(d.target(p,'notesSlide'),'notesMaster')
            need(d.target(nm,'theme')!=chain[-1],'notes and slide master cannot share theme part')
            need(d.notes(p).splitlines()==[clean(v) for v in note_lines(s) if clean(v)],'speaker notes or source mismatch')
            rec=dict(page=i,key=s['key'],layout=layout,kind=s.get('exhibit',{}).get('type','text'),
                     seconds=s['seconds'],rehearse=s['rehearse'])
            rows.append(rec)
            pdfstatus.append(expected)
    info=dict(deck_sha256=digest(path),seconds=talk['seconds'],pages=rows,structure_match=True,
              pdf_text_checked=False,visual_review_required=True,semantics_checked=False)
    if pdf:
        import pdfplumber
        def norm(v):
            return re.sub(r'\s+','',unicodedata.normalize('NFKC',v).replace('−','-'))
        with pdfplumber.open(pdf) as doc:
            need(len(doc.pages)==len(rows),'PDF page count')
            for page,expected,rec in zip(doc.pages,pdfstatus,rows):
                # Compare each column in its own physical box. Interleaved reading
                # order across a table and adjacent prose can hide real damage.
                missing=[]
                geo=talk['slides'][rec['page']-1]['geometry']
                for role,parts in expected.items():
                    x,y,r,b=geo[role]
                    sx,sy=page.width/d.size[0],page.height/d.size[1]
                    if role=='exhibit' and rec['kind']=='table':
                        mat=talk['slides'][rec['page']-1]['exhibit']['values']
                        cell_h=min((b-y)/len(mat),54*12700)
                        cell_w=(r-x)/len(mat[0])
                        top=(b+y-len(mat)*cell_h)/2
                        for ii,line in enumerate(mat):
                            for jj,val in enumerate(line):
                                px,py=x+cell_w*jj,top+cell_h*ii
                                cell=page.crop((px*sx,py*sy,(px+cell_w)*sx,(py+cell_h)*sy),strict=False)
                                if norm(val)!=norm(cell.extract_text(x_tolerance=2,y_tolerance=2) or ''):
                                    missing.append(f'row {ii+1} col {jj+1}: {val}')
                        continue
                    area=page.crop((x*sx,y*sy,r*sx,b*sy),strict=False)
                    text=norm(area.extract_text(x_tolerance=2,y_tolerance=2) or '')
                    missing.extend(v for v in parts if norm(v) not in text)
                rec['missing_pdf_text']=missing
                rec['pdf_image_count']=len(page.images)
                if rec['page'] in panels:rec['panel_check']=panels[rec['page']]
                rec['fonts']=sorted({ch['fontname'].split('+')[-1] for ch in page.chars})
                rec['pdf_image_missing']=rec['kind']=='image' and not page.images
        info.update(pdf_sha256=digest(pdf),pdf_text_checked=True,
                    review_pages=[v['page'] for v in rows if v['missing_pdf_text'] or v['pdf_image_missing'] or v.get('panel_check',{}).get('issues') or v['rehearse']])
    return info
