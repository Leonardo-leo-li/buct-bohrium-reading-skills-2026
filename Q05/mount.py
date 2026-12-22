"""Compose authorized SVG slots. No bitmap editing. Use static trusted inputs only."""
from pathlib import Path
from collections import Counter
from series import NS,ET,svg,dump,require,js,read_plan,SHAPES,text,fingerprint,verify
import sys,math,re,base64,copy,argparse

XL='http://www.w3.org/1999/xlink'
ET.register_namespace('xlink',XL)
tag=lambda k:'{'+NS+'}'+k
kind=lambda e:e.tag.rsplit('}',1)[1]
def coords(x):
    require(isinstance(x,list) and len(x)==4 and all(type(n) in (int,float) and math.isfinite(n) for n in x) and min(x[2:])>0,'use x,y,width,height')
    return x
def view(el):
    return coords(list(map(float,re.split(r'[\s,]+',el.attrib['viewBox'].strip()))))
def get(root,name):
    require(text(name) and not Path(name).is_absolute(),'relative source')
    p=(root/name).resolve()
    require(root in p.parents and p.is_file() and p.stat().st_size<=8_000_000,'check input path or size')
    return p.read_bytes()
def check_id(key):
    require(isinstance(key,str) and re.fullmatch('[A-Za-z][A-Za-z_0-9-]{0,60}',key),'use short safe IDs')
def need_plain(e):
    for n in e.iter():
        require(kind(n) in SHAPES|{'g','title','desc'},'slot contains other content')
        require(all('url(' not in v.lower() and not any(s in v.lower() for s in ['inherit','currentcolor','var(']) for v in n.attrib.values()),'flatten inherited styles first')
def material(root,spec):
    src=spec['file']
    require(set(spec)<={'file','meaning','sha256'} and text(spec['meaning']),'asset source and meaning')
    data=get(root,src)
    h=fingerprint(data)
    require(spec.setdefault('sha256',h)==h,'changed master '+src)
    if src.lower().endswith('.svg'):
        el,_=svg(data)
        box=view(el)
        require(set(el.attrib)<={'viewBox','width','height','version','id','fill','stroke','stroke-width','stroke-linecap','stroke-linejoin','fill-rule'},'simple SVG master only')
        body=ET.Element(tag('g'),{k:v for k,v in el.attrib.items() if k not in ('viewBox','width','height','version','id')})
        body.extend(el)
        need_plain(body)
        require(any(kind(e) in SHAPES for e in body.iter()),'no master geometry')
        for e in body.iter():
            e.attrib.pop('id',None)
            require(not set(e.attrib).intersection({'display','visibility','mask','filter','clip-path','opacity','fill-opacity','stroke-opacity','overflow'}),'flatten hidden or translucent master first')
        # A bare g does not clip to the source viewBox. Preserve the original viewport.
        port=ET.Element(tag('svg'),dict(zip(('x','y','width','height'),map(str,box))))
        port.set('viewBox',' '.join(map(str,box)))
        port.set('overflow','hidden')
        port.append(body)
        return port,box,'native'
    require(src.lower().endswith('.png') and data[:8]==b'\x89PNG\r\n\x1a\n' and data[12:16]==b'IHDR' and data[-8:-4]==b'IEND' and b'acTL' not in data,'static PNG or simple SVG master only')
    w,h=[int.from_bytes(data[i:i+4],'big') for i in (16,20)]
    require(0<w*h<=16000000,'PNG bounds')
    return ET.Element(tag('image'),{'{'+XL+'}href':'data:image/png;base64,'+base64.b64encode(data).decode(),'width':str(w),'height':str(h)}),[0,0,w,h],'bitmap'
def font(style):
    require(set(style)=={'family','size','weight','fill'} and re.fullmatch(r'[\w \-]+',style['family']) and type(style['size']) in (float,int) and 1<=style['size']<=512 and type(style['weight'])==int and style['weight'] in range(100,1000,100) and re.fullmatch('#[0-9a-fA-F]{6}',style['fill']),'plain font family, numeric size and weight, #rrggbb')
    return {'font-family':style['family'],'font-size':str(style['size']),'font-weight':str(style['weight']),'fill':style['fill']}
def count(check,known,actual):
    require(isinstance(check,dict) and set(check)<=set(known) and all(type(i)==int and i>=0 for i in check.values()) and {k:v for k,v in check.items() if v}==dict(actual),'role count, including legend separately')
def clean_root(el):
    require(set(el.attrib)<={'width','height','id','viewBox','version','preserveAspectRatio','role','aria-label'},'use an unstyled static root')
    return view(el)
def compose(path):
    root=path.resolve().parent
    cfg=read_plan(path)
    require(set(cfg)=={'styles','roles','panels'} and cfg['panels'] and cfg['roles'],'need styles, roles and panels')
    sources={k:material(root,spec) for k,spec in cfg['roles'].items()}
    styles={k:font(s) for k,s in cfg['styles'].items()}
    files={};scenes={};seen=set()
    for name,p in cfg['panels'].items():
        check_id(name)
        require(name.lower() not in seen and not re.fullmatch('CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]',name,re.I),'nonunique or reserved name')
        seen.add(name.lower())
        require(set(p)<={'file','sha256','slots','labels','counts','legend','protect','edges','orientation'} and text(p['orientation']),'unexpected panel fields or missing orientation')
        raw=get(root,p['file'])
        require(p.setdefault('sha256',fingerprint(raw))==fingerprint(raw),'changed panel '+name)
        doc,ids=svg(raw);left,top,w,h=clean_root(doc)
        original=copy.deepcopy(doc)
        slots=p['slots'];labels=p['labels'];edges=p['edges'];protected=p['protect']
        require(isinstance(slots,dict) and slots and isinstance(labels,dict) and isinstance(edges,dict) and isinstance(protected,list),'slot, label, edge or protection list')
        topids={e.get('id'):e for e in doc if e.get('id')}
        keys=set(slots)|set(labels)
        require(not (set(slots)&set(labels)) and keys<=set(topids) and set(protected)<=set(ids) and not keys.intersection(protected) and set(edges)<=set(protected),'target missing, nested or protected; lock each arrow')
        require(p['orientation'] in ['left','right','up','down','mixed'],'supply a direction or mixed')
        boxes=[];main=Counter();leg=Counter();layers={}
        for k,s in slots.items():
            check_id(k)
            role,stage,box=s
            require(text(stage) and role in sources,'role and stage required')
            body,(u,v,a,b),mode=sources[role]
            x,y,dx,dy=coords(box)
            require(left<=x and top<=y and x+dx<=left+w and y+dy<=top+h,'outside canvas '+k)
            for i,j,r,t in boxes:require(x>=i+r or x+dx<=i or y>=j+t or y+dy<=j,'overlapping slots '+k)
            boxes.append(box)
            old=topids[k]
            need_plain(old)
            require(not any(e.get('id') in protected for e in old.iter()),'protected descendant')
            old_names={e.get('id') for e in old.iter() if e.get('id')}
            for el in doc.iter():
                require(not any(any('url(#'+ref+')' in val for ref in old_names) for val in el.attrib.values()),'linked slot')
            scale=min(dx/a,dy/b)
            tr='translate(%s %s) scale(%s)'%(x+(dx-a*scale)/2-u*scale,y+(dy-b*scale)/2-v*scale,scale)
            placed=ET.Element(tag('g'),{'id':k,'transform':tr})
            placed.tail=old.tail
            placed.append(copy.deepcopy(body))
            doc[list(doc).index(old)]=placed
            (leg if stage=='legend' else main)[role]+=1
            layers[k]=dict(role=role,stage=stage,box=box,kind=mode,**cfg['roles'][role])
        count(p['counts'],sources,main);count(p['legend'],sources,leg)
        for k,(s,old) in labels.items():
            check_id(k);el=topids[k]
            require(kind(el)=='text' and len(el)==0 and el.text==old and text(old) and s in styles,'wrong label text or style')
            require(set(el.attrib)<=set('id x y dx dy text-anchor font-family font-weight font-size fill dominant-baseline'.split()),'use simple text lines only')
            el.attrib.update(styles[s])
            layers[k]=dict(label=old,style=s)
        for k,(a,b) in edges.items():
            require(k in topids and kind(topids[k]) in SHAPES|{'g'},'protected arrow must be top level')
            require(a!=b and a in slots and b in slots and all(slots[i][1]!='legend' for i in [a,b]),'invalid edge endpoints')
            if p['orientation']!='mixed':
                i,sign={'left':(0,-1),'right':(0,1),'down':(1,1),'up':(1,-1)}[p['orientation']]
                delta=lambda box:box[i]+box[i+2]/2
                require(sign*(delta(slots[b][2])-delta(slots[a][2]))>0,'check direction for '+k)
        out=dump(doc)
        require(len(out)<=32_000_000,'split large panel')
        result=ET.fromstring(out)
        require(len(result)==len(original),'layer count')
        for old,new in zip(original,result):
            if old.get('id') not in keys:require(dump(old)==dump(new),'untouched layer changed')
        files[name+'.svg']=out
        scenes[name]=dict(source=p['file'],source_sha256=p['sha256'],svg_sha256=fingerprint(out),orientation=p['orientation'],edges=edges,counts=dict(main),legend=dict(leg),instances=layers)
    files['mapping.json']=js(scenes)
    files['reuse.json']=js(cfg)
    return files
def reuse(files,base,replaced):
    old=read_plan(base/'reuse.json')
    import json
    cur=json.loads(files['reuse.json'])
    require(cur['styles']==old['styles'] and all(cur['roles'].get(k)==s for k,s in old['roles'].items()),'changed shared master or typography')
    require(set(replaced)<=set(old['panels'])<=set(cur['panels']),'panel added to replacement list or missing')
    for name,p in old['panels'].items():
        if name not in replaced:
            f=name+'.svg'
            require(p==cur['panels'][name] and (base/f).read_bytes()==files[f],'unapproved panel change '+name)
def main():
    if sys.argv[1:2]==['--list']:
        for f in sys.argv[2:]:
            blob=Path(f).read_bytes()
            root,_=svg(blob)
            print(js({'file':Path(f).name,'sha256':fingerprint(blob),'viewBox':clean_root(root),
                      'objects':[[kind(e),e.get('id'),e.text if kind(e)=='text' else None,
                                  {k:e.get(k) for k in ('x','y','width','height','cx','cy','r','transform') if k in e.attrib}] for e in root]}).decode())
        return
    ap=argparse.ArgumentParser()
    ap.add_argument('plan',type=Path);ap.add_argument('out',type=Path)
    ap.add_argument('--verify',action='store_true');ap.add_argument('--base',type=Path)
    ap.add_argument('--replace',action='append',default=[])
    args=ap.parse_args()
    require(not args.replace or args.base,'--replace needs --base')
    files=compose(args.plan)
    if args.base:reuse(files,args.base,args.replace)
    if args.verify:
        import json
        require({p.name for p in args.out.iterdir() if p.suffix.lower()=='.svg'}=={n for n in files if n.endswith('.svg')},'unlisted or missing panel')
        print(json.dumps(verify(files,args.out)))
    else:
        args.out.mkdir(parents=True)
        for name,data in files.items():(args.out/name).write_bytes(data)
        print('COMPOSED',len(files)-2,'panels. Check rendered figures, endpoint meanings and label fit.')
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,TypeError,KeyError,ET.ParseError) as e:sys.exit('STOP: '+str(e))
