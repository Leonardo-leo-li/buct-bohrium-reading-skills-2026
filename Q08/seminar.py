"""Paper -> talk. Generate only from verified excerpts and real layout slots."""
from pathlib import Path
import hashlib, re, math, json, sys, unicodedata
from decimal import Decimal
from lxml import etree as X
from deck import Deck, load, need, clean
from proof import digest, catalog, rect, shapes, PLH, index
from paper import phrase

def local(base,name):
    p=(base/name).resolve()
    need(base.resolve() in p.parents and p.is_file(),'missing or nonlocal source: '+str(name))
    return p

def xml(data):
    return X.fromstring(data,X.XMLParser(resolve_entities=False,no_network=True,load_dtd=False))

def pdf_page(file,i,register,item):
    import pdfplumber
    with pdfplumber.open(file) as doc:
        need(type(i)==int and 1<=i<=len(doc.pages),'invalid PDF page')
        page=doc.pages[i-1]
        raw=page.extract_text() or ''
        for alias,spec in register.get('cells',{}).items():
            box=spec['box']
            need(len(box)==4 and all(type(v) in (int,float) and math.isfinite(v) for v in box),
                 'PDF cell requires a box in page points')
            val=clean(page.within_bbox(tuple(box)).extract_text() or '')
            need(val and val==spec['value'] and phrase(val,clean(raw)),
                 alias+' PDF area does not support the registered value')
            item['cells'][alias]=dict(box=box,value=val)
        return raw

def sources(file):
    refs=load(file)
    seen={}
    result={}
    for key,r in refs.items():
        f=local(file.parent,r['file'])
        h=seen.setdefault(f,digest(f)) if f not in seen else seen[f]
        if 'sha256' in r:
            need(h==r['sha256'],key+' changed file')
        where=r.get('loc','')
        q=clean(r['quote'])
        need(key.strip() and clean(where) and q,key+' needs locator and excerpt')
        item=dict(file=r['file'],sha256=h,loc=where,quote=q,cells={})
        if f.suffix.lower()=='.xml':
            doc=xml(f.read_bytes())
            found=doc.xpath('//*[@id=$target]',target=r['id'])
            need(len(found)==1,key+' expected a unique XML id')
            el=found[0]
            raw=''.join(el.itertext())
            item['id']=r['id']
            if r.get('cells'):
                rows=el.xpath('.//*[local-name()="tbody"]/*[local-name()="tr"]')
                for alias,(i,j) in r['cells'].items():
                    need(type(i)==type(j)==int and 1<=i<=len(rows) and 1<=j<=len(rows[i-1]),key+' bad cell')
                    val=clean(''.join(rows[i-1][j-1].itertext()))
                    need(val,key+' empty cell')
                    item['cells'][alias]=dict(row=i,col=j,value=val)
        elif f.suffix.lower()=='.pdf':
            item['page']=r['page']
            raw=pdf_page(f,r['page'],r,item)
        else:
            need(not r.get('cells'),'use PDF or XML for cells')
            need(f.suffix.lower() in ('.txt','.md'),key+' unsupported text source')
            raw=f.read_text(encoding='utf-8-sig')
        need(phrase(q,clean(raw)),key+' excerpt is absent or truncates a numeric expression')
        if 'asset' in r:
            img=local(file.parent,r['asset'])
            need(digest(img)==r['asset_sha256'],key+' image changed')
            item.update(asset=r['asset'],asset_sha256=r['asset_sha256'],panel=r['panel'])
            need(clean(r['panel']),key+' needs a panel label')
        result[key]=item
    return result

def get_slots(file):
    options={}
    with Deck(file) as d:
        for path,(_,master,theme) in catalog(d).items():
            parent=d.xml(master)
            layout=d.xml(path)
            slots={}
            for shape in shapes(layout):
                ph=shape.find(PLH)
                if ph is None:continue
                typ=ph.get('type','obj')
                if typ not in ('body','title','ctrTitle','obj','subTitle','pic','chart','tbl'):continue
                idx=index(ph)
                box=rect(shape)
                if not box:
                    role='title' if typ in ('title','ctrTitle') else 'body'
                    match=[s for s in shapes(parent) if s.find(PLH) is not None and s.find(PLH).get('type')==role]
                    if len(match)==1:box=rect(match[0])
                if box:
                    need(idx not in slots,path+' duplicate slot')
                    slots[idx]=dict(kind=typ,box=box)
            options[path]=dict(name=layout.find('{*}cSld').get('name'),slots=slots,
                               master=master,theme=theme)
        return dict(sha256=digest(file),size_emu=d.size,examples=len(d.pages),layouts=options)

def cell(token,refs,allowed):
    if isinstance(token,str):return token
    need(isinstance(token,list) and len(token)==2,'source token must be [reference, cell]')
    key,alias=token
    need(key in allowed,'unlisted table source '+key)
    return refs[key]['cells'][alias]['value']

def resolve(s,refs,base):
    ids=s['refs']
    need(isinstance(ids,list) and ids and len(set(ids))==len(ids) and set(ids)<=set(refs),
         s['key']+' invalid or duplicate citations')
    need(s['kind'] in ('observation','interpretation','synthesis','question','method'),s['key']+' unsupported attribution')
    if s['kind']=='synthesis':need(len(ids)>1,s['key']+' synthesis needs multiple locations')
    for k in ('title','body','note','citation'):
        need(clean(s[k]),s['key']+' empty '+k)
    need(clean(s['note']) not in [clean(s['title']),clean(s['body'])],s['key']+' notes repeat the slide')
    s['sources']={k:refs[k] for k in ids}
    exhibit=s.get('exhibit')
    if not exhibit:return
    e=exhibit
    if e['type']=='image':
        key=e['source']
        need(key in ids and refs[key].get('asset_sha256'),s['key']+' unbound image')
        e.update(asset=refs[key]['asset'],panel=refs[key]['panel'])
        return
    if e['type']=='table':
        rows=e['rows']
        need(rows and 2<=len(rows)<=12 and 2<=len(rows[0])<=7 and all(len(z)==len(rows[0]) for z in rows),'unsupported table size')
        for row in rows[1:]:
            for val in row:
                need(not isinstance(val,str) or not re.search(r'\d',val),'data cells with digits must use a source address')
        e['values']=[[cell(tok,refs,ids) for tok in row] for row in rows]
        return
    need(e['type']=='chart' and e['unit'] and e['name'] and 2<=len(e['data'])<=12,'use chart, table or image with explicit units')
    labels=[a for a,b in e['data']]
    need(len(set(labels))==len(labels) and all(clean(a) for a in labels),'duplicate or empty chart labels')
    data=[]
    for name,token in e['data']:
        need(not isinstance(token,str),'chart point must reference source cell')
        v=cell(token,refs,ids)
        pct=e['unit']=='%'
        need(bool(re.fullmatch(r'[+−-]?[0-9]+(?:[.][0-9]+)?'+('%' if pct else ''),v)),
             'cell is not a single observation in the requested units; retain uncertainty in a table')
        number=Decimal(v.rstrip('%').replace('−','-'))
        if pct: number/=100
        need(math.isfinite(float(number)) and Decimal(str(float(number)))==number,'loss of numeric precision')
        data.append([name,float(number),v])
    fmt=e['format']
    need(re.fullmatch(r'0(?:[.]0{1,6})?'+('%' if e['unit']=='%' else ''),fmt),'explicit display precision required')
    places=fmt.count('0')-1
    for _,n,v in data:
        need(format(Decimal(str(n)),'.'+str(places)+('%' if e['unit']=='%' else 'f'))==v.replace('−','-').lstrip('+'),
             'chart display would change source precision')
    e['values']=data

def choose(plan):
    items=plan['slides']
    need(isinstance(items,list) and items and len({s['key'] for s in items})==len(items),'page keys')
    need(type(plan['count'])==type(plan['seconds'])==int and plan['count']>0 and plan['seconds']>0,'page/time limits')
    audience=plan['audience']
    need(clean(audience) and clean(plan['question']) and clean(plan['contribution']),'state audience, question and contribution')
    mandatory=[s for s in items if not s.get('optional',False)]
    need({'question','method','result','limit'}<=set(k for s in mandatory for k in s['roles']),
         'protect the research question, method, main finding and constraints')
    for s in items:
        need(isinstance(s['roles'],list) and s['roles'] and isinstance(s['key'],str) and clean(s['key']),'page roles and key required')
        need(type(s['seconds'])==int and s['seconds']>0,'positive whole seconds per page')
        need(type(s.get('priority',1))==int and s.get('priority',1)>0,'positive integer priority')
    def cost(a): return sum(s['seconds'] for s in a)
    spare=plan['seconds']-cost(mandatory)
    slots=plan['count']-len(mandatory)
    need(spare>=0 and slots>=0,'required slides exceed the budget; combine background, keep result and limiting conditions')
    # Pick support slides within BOTH hard constraints, preserving narrative order.
    dp={(0,0):(0,())}
    for s in items:
        if s in mandatory or audience not in s.get('for',[audience]):continue
        for (n,sec),(score,chosen) in list(dp.items()):
            k=(n+1,sec+s['seconds'])
            if k[0]>slots or k[1]>spare:continue
            val=(score+s.get('priority',1),chosen+(s['key'],))
            if k not in dp or val[0]>dp[k][0]:dp[k]=val
    valid=[(score,-t,chosen) for (n,t),(score,chosen) in dp.items() if not plan.get('exact',True) or n==slots]
    need(valid,'cannot meet exact page count within time; revise the plan')
    picked=max(valid)[2]
    final=[s for s in items if s in mandatory or s['key'] in picked]
    omitted={s['key']:('audience' if audience not in s.get('for',[audience]) else 'priority/time/page limit')
             for s in items if s not in final}
    return final,omitted,cost(final)

def design(planfile,srcfile,template):
    plan=load(planfile)
    refs=sources(srcfile)
    return assemble(plan,refs,planfile,srcfile,template)

def assemble(plan,refs,planfile,srcfile,template):
    template_info=get_slots(template)
    need(template_info['sha256']==plan['template_sha256'],'wrong template version')
    chosen,omitted,seconds=choose(plan)
    for s in chosen:
        resolve(s,refs,srcfile.parent)
        layout=template_info['layouts'][s['layout']]
        assigned=s['slots']
        need(all(type(n)==int for n in assigned.values()),'placeholder indices must be integers')
        roles={'title','body'}|({'exhibit'} if s.get('exhibit') else set())
        need(set(assigned)==roles and len(set(assigned.values()))==len(roles),'assign each slot once')
        bounds={}
        for role,idx in assigned.items():
            slot=layout['slots'][idx]
            supported={'title':['title','ctrTitle'],'body':['obj','body','subTitle']}
            typ=s.get('exhibit',{}).get('type')
            supported['exhibit']=['obj',{'image':'pic','chart':'chart','table':'tbl'}.get(typ)]
            need(slot['kind'] in supported[role],s['key']+' incompatible slot for '+role)
            x,y,w,h=slot['box']
            need(x>=0 and y>=0 and w>0 and h>0 and x+w<=template_info['size_emu'][0] and y+h<=template_info['size_emu'][1],
                 s['key']+' out-of-frame slot')
            for l,t,r,b in bounds.values():
                need(min(r,x+w)<=max(l,x) or min(b,y+h)<=max(t,y),s['key']+' overlapping slots')
            bounds[role]=(x,y,x+w,y+h)
        s['geometry']=bounds
        hint=clean(s['note'])
        chars=len(re.findall(r'[\u3400-\u9fff]',hint))
        words=len(re.findall(r'[a-zA-Z0-9]+',hint))
        s['reading_floor_s']=math.ceil(chars/4+words/2)
        s['rehearse']=s['reading_floor_s']>s['seconds']
    return dict(audience=plan['audience'],question=plan['question'],contribution=plan['contribution'],
                seconds=seconds,budget_s=plan['seconds'],omitted=omitted,slides=chosen,
                template_sha256=template_info['sha256'],source_register_sha256=digest(srcfile),
                plan_sha256=digest(planfile),semantic_review_required=True,
                template_mode=plan.get('template_mode','empty'),font=plan.get('font','Arial'))

def cli():
    op,*args=sys.argv[1:]
    files=list(map(Path,args))
    if op=='inspect':
        info=get_slots(files[0])
        print(json.dumps(info,ensure_ascii=False,indent=2))
        return
    p,r,t=files[:3]
    talk=design(p,r,t)
    if op=='plan':
        print(json.dumps(talk,ensure_ascii=False,indent=2))
        return
    from native_talk import make,verify
    out=files[3]
    if op=='build':
        out.mkdir(parents=True,exist_ok=False)
        make(talk,t,r.parent,out)
    else:
        need(op=='check','inspect TEMPLATE | plan PLAN SOURCES TEMPLATE | build PLAN SOURCES TEMPLATE NEW_DIR | check PLAN SOURCES TEMPLATE DIR [PDF]')
    audit=verify(talk,t,r.parent,out,files[4] if len(files)>4 else None)
    print(json.dumps(audit,ensure_ascii=False))
    if audit.get('review_pages'):sys.exit(2)
if __name__=='__main__':
    try:cli()
    except Exception as exc:
        print(json.dumps(dict(ok=False,reason=str(exc),error=type(exc).__name__),ensure_ascii=False),file=sys.stderr)
        sys.exit(1)
