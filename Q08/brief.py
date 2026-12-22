"""Address PDF lines, then bind spoken claims to the actual template."""
from pathlib import Path
from itertools import permutations
import sys,json,re
from seminar import get_slots,need,load,digest,assemble
from native_talk import make,verify
from anchors import table_rows, caption_ref

def index(pdf):
    import fitz
    sha=digest(pdf)
    out={}
    with fitz.open(pdf) as doc:
        for page in doc:
            n=0
            for block in page.get_text('dict',flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)['blocks']:
                for line in block.get('lines',[]):
                    text=''.join(x['text'] for x in line['spans']).strip()
                    if not text:continue
                    n+=1
                    key=f'{page.number+1}.{n}'
                    out[key]=dict(file=pdf.name,sha256=sha,page=page.number+1,box=list(line['bbox']),direction=list(line['dir']),
                                  quote=text,loc=f'{pdf.name} p.{page.number+1} L{n}',cells={'text':{'value':text}})
            for n,image in enumerate(page.get_image_info(),1):
                key=f'{page.number+1}.F{n}'
                box=list(image['bbox'])
                out[key]=dict(file=pdf.name,sha256=sha,page=page.number+1,box=box,
                              quote='[image] '+str([round(x) for x in box]),loc=pdf.name+' image '+key,cells={})
    need(out,'no PDF text; inspect scans and transcribe with verification')
    return out

def layout(info,cover,chart):
    W,H=info['size_emu']
    choices=[]
    chart={'image':'pic','table':'tbl'}.get(chart,chart)
    names=['title','body']+(['exhibit'] if chart else [])
    for path,v in info['layouts'].items():
        for ids in permutations(v['slots'],len(names)):
            slots=[v['slots'][k] for k in ids]
            a,b,*c=[z['kind'] for z in slots]
            if a not in ('ctrTitle','title') or b not in ('body','subTitle','obj'): continue
            if c and c[0] not in ('obj',chart):continue
            boxes=[z['box'] for z in slots]
            if not all(0<=x<x+w<=W and 0<=y<y+h<=H for x,y,w,h in boxes):continue
            if any(x<u+l and u<x+w and y<v0+m and v0<y+h for (x,y,w,h),(u,v0,l,m) in permutations(boxes,2)):continue
            score=((a=='ctrTitle')==cover,(b=='subTitle')==cover,min(w*h for _,_,w,h in boxes[1:]),-boxes[1][0])
            choices.append((score,path,ids))
    need(choices,'no compatible real layout; adapt manually')
    _,p,ids=max(choices)
    return dict(layout=p,slots=dict(zip(names,ids)))

def develop(pdf,t,reg,script):
    info=get_slots(t)
    old=load(reg)
    need(old['paper']==digest(pdf) and old['template']==info['sha256'],'inputs changed since scan')
    refs=index(pdf)
    need(old['index']==refs,'different PDF extraction; rescan and review')
    plan=load(script)
    slides=plan['slides']
    need(len(slides)==plan['count'],'page count mismatch')
    weights=[max(1,len(s[3].split())+len(re.findall(r'[一-鿿]',s[3]))) for s in slides]
    total=sum(weights)
    used=0
    result=[]
    for i,row in enumerate(slides):
        role,title,body,note,keys,*extra=row
        need(len(extra)<=1,'one exhibit per page')
        e=extra[0] if extra else {}
        ids=keys.split()
        def addr(key):
            need(key in refs,'unknown source '+key)
            if key not in ids:ids.append(key)
            return [key,'text']
        if 'points' in e:
            import unicodedata
            def normalize(text):
                return ' '.join(unicodedata.normalize('NFKC',text.replace('´','\u0301')).split())
            data=[]
            column=[]
            row_ids=set()
            for label,key,*rowref in e['points']:
                data.append([label,addr(key)])
                need(len(rowref)==1,'supply the source row header for each point')
                r=rowref[0]
                addr(r)
                a,b=refs[key],refs[r]
                name,heading=normalize(label),normalize(b['quote'])
                need(name and (heading==name or heading.startswith(name+' ')),'category mismatch: '+r)
                need(r not in row_ids and r!=key,'duplicate or invalid row reference')
                row_ids.add(r)
                dx,dy=a['direction']
                def grid(s):
                    x,y,w,h=s['box']
                    return ((x+w)*dx+(y+h)*dy)/2,((y+h)*dx-(x+w)*dy)/2
                ax,ay=grid(a)
                bx,by=grid(b)
                need(a['page']==b['page'] and a['direction']==b['direction'] and abs(ay-by)<=2 and ax>bx,
                     'row heading and observation misaligned: '+key)
                column.append((a['page'],tuple(a['direction']),ax))
            need(data and len({pair[1][0] for pair in data})==len(data),'missing or reused observation')
            need(len({x[:2] for x in column})==1 and max(x[2] for x in column)-min(x[2] for x in column)<=8,'verify column and page')
            v=refs[data[0][1][0]]['quote'].rstrip('%')
            places=len(v.partition('.')[2])
            fmt='0'+('.'+'0'*places if places else '')+('%' if e['unit']=='%' else '')
            e=dict(type='chart',data=data,format=fmt,name=e['name'],unit=e['unit'])
        elif 'figure' in e or 'region' in e:
            from native_talk import panel_bytes,sha
            cap=e['caption']
            if 'region' in e:
                import fitz, math
                need('figure' not in e and cap in refs and '.F' not in cap,'supply one caption and one region')
                clip=e['region']
                need(len(clip)==4 and all(type(v) in (int,float) and math.isfinite(v) for v in clip),'expected x0,y0,x1,y1')
                page=refs[cap]['page']
                with fitz.open(pdf) as doc:
                    pg=doc[page-1]
                    b=fitz.Rect(clip)
                    need(not pg.rotation and b.width>=24 and b.height>=24 and pg.rect.contains(b),'review region against source page')
                    need((b & fitz.Rect(refs[cap]['box'])).get_area()==0,'separate figure and caption')
                    need(any((b & fitz.Rect(o['bbox'])).get_area()>0 for o in pg.get_image_info())
                         or any(b.intersects(d['rect']) for d in pg.get_drawings()),'no graphical evidence in region')
                k=str(page)+'.Fregion'+str(i+1)
                refs[k]=dict(file=pdf.name,sha256=old['paper'],page=page,box=clip,quote='[reviewed page region]',
                             loc=pdf.name+' p.'+str(page)+' clip '+str(clip),cells={})
            else:k=e['figure']
            addr(k)
            addr(cap)
            rec=refs[k]
            need('.F' in k and '.F' not in cap and rec['page']==refs[cap]['page'],'figure and caption must share a PDF page')
            caption_ref(rec,refs[cap],refs[cap]['quote'],title+' '+body)
            rec.update(panel=e['alt'],asset=pdf.name,pdf_box=rec['box'])
            rec['asset_sha256']=sha(panel_bytes(pdf,rec))
            e=dict(type='image',source=k)
        elif 'rows' in e:
            e=dict(type='table',rows=table_rows(e,ids,refs,addr,'。'.join([title,body,note])))
        else:need(not e,'expected points or rows')
        evidence=' '.join(refs[key]['quote'] for key in ids if '.F' not in key)
        nums=lambda s:set(re.findall(r'[−+-]?\d+(?:\.\d+)?%?',s))
        need(not nums(' '.join((title,body,note)))-nums(evidence),'check unsupported numbers on page '+str(i+1))
        end=round(plan['seconds']*sum(weights[:i+1])/total)
        kind={'result':'observation','limit':'interpretation'}.get(role,role)
        s=dict(key='s'+str(i+1),roles=[role],kind=kind,title=title,body=body,note=note,
               refs=ids,seconds=end-used,citation=plan['cite']+' · p.'+', '.join(dict.fromkeys(k.split('.')[0] for k in ids)),
               title_pt=34 if i==0 else 30,body_pt=22,**layout(info,i==0,e.get('type')))
        if e:s['exhibit']=e
        used=end
        result.append(s)
    plan.update(slides=result,template_sha256=info['sha256'],
                question=next(s['title'] for s in result if 'question' in s['roles']),
                contribution=next(s['title'] for s in result if 'result' in s['roles']))
    return assemble(plan,refs,script,reg,t)

def run():
    op,*files=sys.argv[1:]
    if op=='blank':
        from pptx import Presentation
        stock=Presentation()
        # Discard only unused printer settings from python-pptx's bundled template.
        for rel in list(stock.part.rels.values()):
            if rel.reltype.endswith('/printerSettings'):stock.part.drop_rel(rel.rId)
        with open(files[0],'xb') as f:stock.save(f)
        return
    pdf,t,reg,*rest=map(Path,files)
    if op=='scan':
        refs=index(pdf)
        info=get_slots(t)
        with reg.open('x',encoding='utf8') as f:json.dump(dict(paper=digest(pdf),template=info['sha256'],index=refs),f,ensure_ascii=False)
        print('Template sample slides:',info['examples'])
        for k,v in refs.items():print(k,v['quote'])
        return
    need(op in ('build','check'),'scan | build | check')
    script,out,*render=rest
    talk=develop(pdf,t,reg,script)
    if op=='build':
        out.mkdir(parents=True,exist_ok=False)
        make(talk,t,pdf.parent,out)
    audit=verify(talk,t,pdf.parent,out,render[0] if render else None)
    if op=='check' and render:
        schedule=[]
        elapsed=0
        for i,(s,record) in enumerate(zip(talk['slides'],audit['pages'],strict=True),1):
            source=s['sources']
            evidence=[dict(id=key,page=source[key]['page'],file=source[key]['file'],location=source[key]['loc'])
                      for key in s['refs']]
            expected=s.get('exhibit',{})
            typ=expected.get('type','text')
            if typ=='image':
                item=source[expected['source']]
                baseline=dict(panel=expected['panel'],crop_pt=item['pdf_box'],sha256=item['asset_sha256'])
            elif typ in ('chart','table'):
                baseline=dict(values=expected['values'],references=expected.get('data',expected.get('rows')))
            else:
                baseline=dict(text=s['body'])
            schedule.append(dict(page=i,role=s['roles'],title=s['title'],attribution=s['kind'],source=evidence,
                start_s=elapsed,end_s=elapsed+s['seconds'],min_read_s=s['reading_floor_s'],
                citation=s['citation'],kind=typ,expected=baseline,
                layout=s['layout'],issues=record['missing_pdf_text']+record.get('panel_check',{}).get('issues',[]),
                status='review' if i in audit['review_pages'] else 'inspect visually'))
            elapsed+=s['seconds']
        audit['acceptance']=schedule
        audit['review_note']='From the source-linked plan. Check population, uncertainty, units, negation, figure identity and visual quality by hand.'
    print(json.dumps(audit,ensure_ascii=False))
    if audit.get('review_pages'):sys.exit(2)

if __name__=='__main__':
    try:run()
    except Exception as e:
        sys.exit(type(e).__name__+': '+str(e))
