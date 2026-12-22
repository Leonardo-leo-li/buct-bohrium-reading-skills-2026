"""Track a displayed panel or row to a concrete PDF location."""
import re,unicodedata

def require(test,message):
    if not test:raise ValueError(message)

def normalize(s):
    return ' '.join(unicodedata.normalize('NFKC',s.replace('´','\u0301')).split())

def table_rows(e,ids,refs,addr,statements):
    rows=e['rows']
    require(rows and all(isinstance(row,list) and len(row)==len(rows[0]) for row in rows),'rectangular table with header')
    def bounds(ref):
        dx,dy=ref['direction']
        x,y,r,b=ref['box']
        along=[i*dx+j*dy for i in (x,r) for j in (y,b)]
        return min(along),max(along),((y+b)*dx-(x+r)*dy)/2
    signatures={}
    def value(v):
        return normalize(refs[v[1:]]['quote'] if v.startswith('@') else v)
    cited=[v[1:] for v in rows[0][1:] if v.startswith('@')]
    require(len(set(cited))==len(cited),'reused table heading')
    for k in cited:addr(k)
    for row in rows[1:]:
        require(len(row)>=2,'table needs a row label and evidence')
        label=normalize(row[0])
        require(label,'check row label')
        direct=row[0].startswith('@')
        if direct:
            require(row[0][1:] in refs,'unknown table heading')
            addr(row[0][1:])
        cell_ids=[v[1:] for v in row[1:] if v.startswith('@')]
        require(len(cell_ids)==len(set(cell_ids)),'repeated table value address')
        for col,v in enumerate(row[1:],1):
            if not v.startswith('@'):continue
            k=v[1:]
            addr(k)
            field=refs[k]
            require('direction' in field,'reference a printed value')
            left,right,level=bounds(field)
            key_sig=(field['page'],tuple(field['direction']))
            ref=signatures.setdefault(col,[key_sig,left,right])
            require(ref[0]==key_sig,'split tables need native review')
            ref[1]=max(ref[1],left);ref[2]=min(ref[2],right)
            require(ref[1]<=ref[2]+2,'table column changed at '+k)
            h=rows[0][col]
            if h.startswith('@'):
                header=refs[h[1:]]
                require((header['page'],tuple(header.get('direction',[])))==key_sig,'table column header mismatch')
                lo,hi,height=bounds(header)
                require(height<level-2 and min(right,hi)>=max(left,lo)-2,'wrong column for '+k)
            dx,dy=field['direction']
            def center(cell):
                a,b,c,d=cell['box']
                return ((a+c)*dx+(b+d)*dy)/2,((b+d)*dx-(a+c)*dy)/2
            x,y=center(field)
            found=[]
            for key in dict.fromkeys(ids):
                r=refs[key]
                if r['page']!=field['page'] or r.get('direction')!=field['direction']:continue
                heading=normalize(r['quote'])
                if direct:
                    if key!=row[0][1:]:continue
                elif heading!=label and not heading.startswith(label+' '):continue
                u,w=center(r)
                if u<x and abs(w-y)<=2:found.append(key)
            require(len(found)==1,'confirm row label for '+k+' (cite its header on this slide)')
    # Cross-check explicit literal statements, even when the wrong number is
    # elsewhere among the valid source lines. Do not interpret implicit comparisons.
    numeric=r'[+−-]?\d+(?:\.\d+)?%?'
    for sentence in re.split(r'[\n。！？;；]|(?<!\d)\.\s+|(?<=\d)\.(?!\d)',normalize(statements)):
        active=[r for r in rows[1:] if re.search(r'(?<![A-Za-z0-9])'+re.escape(value(r[0]))+r'(?:s)?(?![A-Za-z0-9])',sentence,re.I)]
        if len(active)!=1:continue
        for h,v in zip(rows[0][1:],active[0][1:]):
            wanted=value(v)
            if not re.fullmatch(numeric,wanted):continue
            pattern=r'(?<![A-Za-z0-9])'+re.escape(value(h))+r'(?:\s+is\s+|\s*(?:为|是|[=:：])\s*)('+numeric+r')(?![\d%])'
            for seen in re.findall(pattern,sentence,re.I):
                require(seen==wanted,'literal statement differs from selected cell '+v)
    return [[addr(v[1:]) if v.startswith('@') else v for v in r] for r in rows]

def caption_ref(figure,cap,printed,claim):
    pattern=r'(?i)(?:\bfig(?:ure)?[.﹒]?|图)\s*([Ss]?\d+[a-zA-Z]?)(?!\w)'
    ref=re.match(pattern,normalize(printed))
    labels=[s.lower() for s in re.findall(pattern,normalize(claim))]
    if labels:
        require(ref and ref[1].lower() in labels,'caption number and displayed figure disagree')
    require(figure['page']==cap['page'],'different source pages')
    # A caption adjacent to another panel on this page is not conclusive.
    # Refuse obvious distant cross-panel assignments in the short interface.
    x,y,r,b=figure['box'];i,j,k,l=cap['box']
    gap=max(0,y-l,j-b)
    require(min(r,k)>max(x,i) and gap<max(72,.25*(b-y)),
            'confirm panel and caption manually (different column or distant caption)')
