"""Read-only page ledger for plain, native template slides. No rendering claim."""
import hashlib
import json
import sys
from pathlib import Path
from deck import A, P, R, Deck, need, flag, clean, load
from paper import main as audit, phrase, parts, _SECTIONS, _EDITORIAL

ROLES = ('title', 'point', 'limit', 'loc')
PLH = P+'nvSpPr/'+P+'nvPr/'+P+'ph'
ROOT = 'ppt/presentation.xml'


def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(262144), b''):
            h.update(block)
    return h.hexdigest()


def read(path):
    return load(path)


def linked(d, path, tag, kind):
    rel = d.rels(path)
    seq = d.xml(path).find(P+tag+'Lst')
    need(seq is not None, 'missing '+tag+' list')
    seen = set()
    for node in seq.findall(P+tag):
        name = node.get(R+'id')
        need(name in rel, 'unknown '+kind+' relationship')
        t, part, _ = rel[name]
        need(t == kind and part and part not in seen, 'missing or ambiguous '+kind)
        seen.add(part)
        yield part


def catalog(d):
    out = {}
    for master in linked(d, ROOT, 'sldMasterId', 'slideMaster'):
        need(d.xml(master).tag == P+'sldMaster', 'not a master')
        theme = d.target(master, 'theme')
        need(d.xml(theme).tag == A+'theme', 'not a theme')
        for layout in linked(d, master, 'sldLayoutId', 'slideLayout'):
            need(layout not in out and d.target(layout, 'slideMaster') == master,
                 'layout is not bound to one master')
            need(d.xml(layout).tag == P+'sldLayout', 'not a layout')
            out[layout] = (layout, master, theme)
    need(out, 'template has no registered layouts')
    return out


def shapes(xml):
    tree = xml.find(P+'cSld/'+P+'spTree')
    need(tree is not None, 'missing shape tree')
    return tree.findall(P+'sp')


def index(ph):
    n = int(ph.get('idx', '0'))
    need(n >= 0, 'negative placeholder index')
    return n


def id_of(sp):
    meta = sp.find(P+'nvSpPr/'+P+'cNvPr')
    need(meta is not None and meta.get('id'), 'shape missing id')
    return meta.get('id')


def inventory(file):
    with Deck(file) as d:
        return dict(sha256=digest(file), size_emu=d.size,
            layouts=[dict(part=l, name=d.xml(l).find(P+'cSld').get('name'),
                placeholders=[dict(idx=index(ph), kind=ph.get('type','obj'))
                              for sp in shapes(d.xml(l)) if (ph := sp.find(PLH)) is not None])
                     for l in catalog(d)],
            slides=[dict(page=i, layout=d.target(p,'slideLayout'),
                shapes=[dict(id=id_of(sp),name=sp.find(P+'nvSpPr/'+P+'cNvPr').get('name'),
                             idx=None if sp.find(PLH) is None else index(sp.find(PLH)))
                        for sp in shapes(d.xml(p))]) for i,p in enumerate(d.pages,1)])


def rect(sp):
    xf = sp.find(P+'spPr/'+A+'xfrm')
    if xf is None: return None
    need(int(xf.get('rot','0')) == 0 and all(xf.get(k,'0') in ('0','false') for k in ('flipH','flipV')),
         'rotated or flipped slot')
    off, ext = xf.find(A+'off'), xf.find(A+'ext')
    need(off is not None and ext is not None, 'partial slot transform')
    return tuple(int(node.get(k)) for node, k in ((off,'x'),(off,'y'),(ext,'cx'),(ext,'cy')))


def slot_rect(sp, idx, role, layout, master):
    local, ph = rect(sp), sp.find(PLH)
    if ph is None:
        need(idx is None and role != 'title', role+': expected native placeholder')
        return local
    need(type(idx) is int and idx == index(ph), role+': unexpected placeholder index')
    found = [x for x in shapes(layout) if x.find(PLH) is not None and index(x.find(PLH)) == idx]
    need(len(found)==1, role+': layout index does not resolve')
    parent = found[0]
    kind = parent.find(PLH).get('type','obj')
    need(ph.get('type',kind)==kind, role+': placeholder type changed')
    need(kind in (('title','ctrTitle') if role=='title' else ('body','obj','subTitle')),
         role+': incompatible template role')
    expected = rect(parent)
    if expected is None:
        mk = 'title' if kind in ('title','ctrTitle') else 'body'
        candidates = [x for x in shapes(master) if x.find(PLH) is not None and x.find(PLH).get('type')==mk]
        need(len(candidates)==1, role+': cannot resolve master geometry')
        expected = rect(candidates[0])
    need(local is None or local==expected, role+': local box moved from its template slot')
    return expected


def check_geometry(xml, plan, layout, master, size):
    mapping, indices = plan['field_shapes'], plan['template_idx']
    need(set(mapping)==set(ROLES) and isinstance(indices,dict) and
         'title' in indices and set(indices)<=set(ROLES) and
         all(type(n) is int and n>=0 for n in indices.values()) and
         len(set(indices.values()))==len(indices), 'declare unique field_shapes and native template_idx')
    sps = shapes(xml)
    byid = {id_of(s):s for s in sps}
    need(len(byid)==len(sps), 'duplicate shape id')
    phs = [index(x.find(PLH)) for x in xml.iter(P+'sp') if x.find(PLH) is not None]
    need(len(set(phs))==len(phs), 'duplicate slide placeholder index')
    slots = {}
    for role in ROLES:
        sid = str(mapping[role])
        need(sid in byid, role+': need ungrouped shape id')
        idx = indices.get(role)
        box = slot_rect(byid[sid], idx, role, layout, master)
        need(box is not None, role+': missing geometry')
        x,y,w,h = box
        need(x>=0 and y>=0 and w>0 and h>0 and x+w<=size[0] and y+h<=size[1], role+': box outside slide')
        slots[role] = dict(shape_id=sid, idx=idx, box_emu=box)
    return slots


def claims(s, raw):
    refs = s.get('field_sources',{})
    rows = []
    for field in ('title','point','limit','note'):
        labels = _SECTIONS if field=='title' else _EDITORIAL if field=='note' else ()
        where = refs.get(field,s['loc'])
        need(isinstance(where,str) and len(parts(where))==1, 'ambiguous source locator')
        for chunk in parts(s[field]):
            generic = chunk in labels and field not in refs
            if not generic:
                need(phrase(chunk,clean(raw[where])), 'unbound '+field)
            rows.append(dict(role=field, text=chunk, source=None if generic else where,
                             basis='editorial' if generic else 'verbatim'))
    facts=s.get('facts',[])
    need(isinstance(facts,list) and all(isinstance(v,str) and clean(v) and
         any(phrase(clean(v),line) for line in parts(s['point'])) for v in facts),
         'listed fact not present in the result text')
    return rows


def check(planfile, sourcefile, template, final):
    plan, raw = read(planfile), read(sourcefile)
    need(all(type(plan[k]) is int and plan[k]>0 for k in ('count','seconds')), 'invalid budget')
    need(all(isinstance(k,str) and isinstance(v,str) for k,v in raw.items()),'sources must contain text')
    need(plan['template_sha256']==digest(template),'wrong template digest')
    audit('audit',planfile,sourcefile,final)
    rows=[]
    with Deck(template) as old, Deck(final) as new:
        need(old.size==new.size and min(old.size)>0,'template dimensions changed')
        src, dst = catalog(old), catalog(new)
        need(list(linked(new,ROOT,'sldId','slide'))==new.pages,'invalid slide order')
        seen = {}
        for i,(p,s) in enumerate(zip(new.pages,plan['slides']),1):
            try:
                l = new.target(p,'slideLayout')
                need(l==s['template_layout'] and l in src and src[l]==dst.get(l),'wrong layout/master/theme binding')
                if l not in seen:
                    chain = src[l]
                    sig = [new.fingerprint(part) for part in chain]
                    need(sig==[old.fingerprint(part) for part in chain], 'layout/master/theme content changed')
                    for part in chain:
                        need(not new.target(part,'themeOverride',True) and not old.target(part,'themeOverride',True),
                             'theme override requires inspection')
                    seen[l] = sig
                xml = new.xml(p)
                need(xml.tag==P+'sld' and not new.target(p,'themeOverride',True) and
                     flag(xml,'showMasterSp',p) and xml.find(P+'cSld/'+P+'bg') is None and
                     xml.find(P+'clrMapOvr/'+A+'overrideClrMapping') is None,
                     'local master/background/colour override')
                slots = check_geometry(xml,s,new.xml(l),new.xml(src[l][1]),new.size)
                rows.append(dict(page=i,slide_id=new.ids[i-1],seconds=s['seconds'],location=s['loc'],
                                 layout=l, slots=slots, claims=claims(s,raw)))
            except (ValueError,KeyError,TypeError,AttributeError) as e:
                raise ValueError('page %d: %s'%(i,e))
    return dict(template_sha256=plan['template_sha256'], pptx_sha256=digest(final),
        sources_sha256=digest(sourcefile),plan_sha256=digest(planfile),layout_chain_fingerprints=seen,
        seconds=sum(r['seconds'] for r in rows),budget=plan['seconds'],pages=rows)


if __name__=='__main__':
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
    try:
        params = sys.argv[1:]
        if len(params)==2 and params[0]=='list':
            status,data='INVENTORY',inventory(params[1])
        elif len(params)==5 and params[0]=='check':
            status,data='STRUCTURE_ONLY',check(*params[1:])
        else:raise ValueError('list template.pptx | check plan.json sources.json template.pptx final.pptx')
        print(json.dumps(dict(status=status,render_checked=False,semantics_checked=False,
                              artwork_checked=False,data=data),ensure_ascii=False,indent=2))
    except Exception as exc:
        print(json.dumps(dict(status='REVIEW_REQUIRED',render_checked=False,reason=str(exc)),ensure_ascii=False))
        sys.exit(2)
