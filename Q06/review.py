"""Check one rendition against an independently transcribed approval sheet."""
from pathlib import Path
from collections import defaultdict
from difflib import SequenceMatcher
from xml.etree import ElementTree as ET
import argparse, json, math, sys, unicodedata
from labels import require, read_plan, svg, fingerprint, NS


def text(s):
    require(isinstance(s,str) and s.strip() and len(s)<=1000,'expected a nonempty short string')
    require(not any(unicodedata.category(c).startswith('C') for c in s),'control or hidden character: inspect manually')
    return s


def numbers(v,n):
    require(isinstance(v,list) and len(v)==n and all(type(x) in (int,float) and math.isfinite(x) for x in v),'coordinates must be finite numbers')
    return v


def delta(want,seen):
    def codes(s):
        return ['U+%04X'%ord(c) for c in s]
    return [dict(kind=op,expected_span=[i,j],observed_span=[a,b],
                 expected=want[i:j],observed=seen[a:b],codes_expected=codes(want[i:j]),
                 codes_observed=codes(seen[a:b]))
            for op,i,j,a,b in SequenceMatcher(None,want,seen,autojunk=False).get_opcodes() if op!='equal']


def from_svg(raw,size):
    root,ids=svg(raw)
    bounds=list(map(float,root.get('viewBox','').replace(',',' ').split()))
    require(bounds==[0,0,*size],'SVG must use an unshifted matching viewBox')
    parent={c:p for p in root.iter() for c in p}
    result=[]
    for el in root.iter('{%s}text'%NS):
        require(len(el)==0 and el.get('id') in ids,'use simple single-line SVG text with unique IDs')
        current=el
        while True:
            require(not set(current.attrib).intersection({'transform','rotate','dx','dy','display','visibility','clip-path','filter','mask','opacity','baseline-shift','writing-mode'}),'inspect special SVG layout in actual render')
            if current is root:break
            current=parent[current]
            require(current is root or current.tag=='{%s}g'%NS,'unsupported text ancestor')
        result.append(dict(anchor=[float(el.get(k)) for k in ('x','y')],text=el.text,id=el.get('id')))
    return result


def locked_check(original,candidate,cfg,size):
    from PIL import Image
    import numpy as np
    require(set(cfg)=={'original_sha256','regions'} and fingerprint(original.read_bytes())==cfg['original_sha256'],'wrong protected reference')
    zones=cfg['regions']
    require(isinstance(zones,list) and 0<len(zones)<=100,'locked regions')
    w,h=size
    require(w*h<=20000000,'use smaller files or independent native inspection')
    def load(p):
        with Image.open(p) as im:
            require(im.format=='PNG' and im.size==(w,h) and im.n_frames==1 and im.mode in ('RGB','RGBA') and im.getexif().get(274,1)==1,'same size, non-rotated RGB(A) PNG required')
            require('transparency' not in im.info and 'icc_profile' not in im.info,'check colour and transparency separately')
            require(p.read_bytes()[24]==8,'requires 8-bit PNG')
            return np.asarray(im)
    old=load(original)
    new=load(candidate)
    require(old.shape==new.shape,'different colour modes')
    reports=[]
    for i,region in enumerate(zones):
        l,t,r,b=numbers(region,4)
        require(all(type(v) is int for v in region) and 0<=l<r<=w and 0<=t<b<=h,'bad protected region')
        for x,y,z,u in zones[:i]:
            require(x>=r or z<=l or y>=b or u<=t,'overlapping protected regions')
        changed=peak=0
        for j in range(t,b,128):
            end=min(j+128,b)
            diff=np.max(np.abs(old[j:end,l:r].astype(np.int16)-new[j:end,l:r]),axis=2)
            changed+=int(np.count_nonzero(diff))
            peak=max(peak,int(diff.max()))
        reports.append(dict(region=region,pixels=(b-t)*(r-l),changed=changed,peak=peak))
    return reports


def inspect(book,artwork,observations=None,original=None):
    before={f:fingerprint(f.read_bytes()) for f in [book,artwork,observations,original] if f}
    cfg=read_plan(book)
    require(isinstance(cfg,dict) and ('locked' not in cfg or isinstance(cfg['locked'],dict)),'locked must be an object')
    locked=cfg.pop('locked',None) if isinstance(cfg,dict) else None
    require((original is not None)==(locked is not None) and (original is None or observations is not None and isinstance(locked,dict)),'supply locked and --original together for PNG')
    require(isinstance(cfg,dict) and set(cfg)=={'size','version','rows'},'approval sheet fields')
    version=text(cfg['version'])
    w,h=numbers(cfg['size'],2)
    require(0<w and 0<h,'canvas dimensions')
    rows=cfg['rows']
    require(isinstance(rows,list) and 1<=len(rows)<=500,'one to 500 nonempty rows')
    targets={}
    for r in rows:
        require(isinstance(r,dict) and set(r)=={'id','box','text','source'},'row fields')
        key=text(r['id']);text(r['source']);text(r['text'])
        require(key not in targets,'repeated approval ID '+key)
        l,t,b,d=numbers(r['box'],4)
        require(0<=l<b<=w and 0<=t<d<=h,'out of canvas')
        for prior in targets.values():
            x,y,z,u=prior['box']
            require(l>=z or b<=x or t>=u or d<=y,'ambiguous anchor zones')
        targets[key]=r
    issues=[];pending=[];hits=defaultdict(list)
    if observations:
        from PIL import Image
        with Image.open(artwork) as im:
            require(im.format=='PNG' and im.size==(w,h) and im.n_frames==1 and im.getexif().get(274,1)==1,'expected matching unrotated single PNG')
            im.load()
        rec=read_plan(observations)
        require(isinstance(rec,dict) and set(rec)=={'version','sha256','observed','complete'},'readback fields')
        require(rec['sha256']==before[artwork],'readback belongs to a different file')
        require(rec['version']==version,'readback version differs')
        require(type(rec['complete']) is bool,'review completion must be Boolean')
        if not rec['complete']:pending.append('incomplete visual review')
        entries=rec['observed']
        require(isinstance(entries,list) and len(entries)<=1000,'observed rows')
        for r in entries:
            require(isinstance(r,dict) and set(r)=={'anchor','text','certain'} and type(r['certain']) is bool,'observation fields')
    else:
        entries=from_svg(artwork.read_bytes(),[w,h])
    for i,entry in enumerate(entries):
        x,y=numbers(entry['anchor'],2)
        value=text(entry['text'])
        name=next((k for k,r in targets.items() if r['box'][0]<=x<r['box'][2] and r['box'][1]<=y<r['box'][3]),None)
        if name is None:
            issues.append(dict(problem='unlisted_position',row=i,anchor=[x,y],observed=value))
            continue
        hits[name].append(i)
        if not entry.get('certain',True):pending.append(dict(id=name,row=i,problem='uncertain transcription'))
        if not observations and entry['id']!=name:
            issues.append(dict(id=name,row=i,problem='wrong_object',actual=entry['id']))
        want=targets[name]['text']
        if value!=want:
            issues.append(dict(id=name,row=i,problem='wrong_text',changes=delta(want,value)))
    evidence=[]
    for k,r in targets.items():
        ids=hits[k]
        if len(ids)!=1:issues.append(dict(id=k,problem='duplicate' if ids else 'missing',rows=ids))
        evidence.append(dict(id=k,source=r['source'],expected=r['text'],box=r['box'],observed=[entries[i] for i in ids]))
    comparison=locked_check(original,artwork,locked,[w,h]) if original else None
    literal='MISMATCH' if issues else 'REVIEW' if pending else 'RECORDS_MATCH'
    if comparison and any(v['changed']>0 for v in comparison):issues.append(dict(problem='protected_pixels_changed'))
    require(all(fingerprint(f.read_bytes())==v for f,v in before.items()),'input changed during audit')
    return dict(status='MISMATCH' if issues else 'REVIEW' if pending else 'RECORDS_MATCH',
                text_status=literal,locked_pixels=comparison,original_sha256=before.get(original),
                version=version,mode='manual_png_transcription' if observations else 'svg_text_nodes',
                sheet_sha256=before[book],artwork_sha256=before[artwork],
                observations_sha256=before.get(observations),labels=evidence,issues=issues,pending=pending,
                scope='Checks records and anchor assignment. Not OCR, font, visibility, completeness of approval sheet, unlisted pixels or model verification.')


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('sheet',type=Path)
    p.add_argument('artwork',type=Path)
    p.add_argument('observations',type=Path,nargs='?')
    p.add_argument('--original',type=Path)
    a=p.parse_args()
    try:
        info=inspect(a.sheet,a.artwork,a.observations,a.original)
        print(json.dumps(info,ensure_ascii=False,indent=2))
        sys.exit({'RECORDS_MATCH':0,'MISMATCH':1,'REVIEW':2}[info['status']])
    except (ValueError,TypeError,OverflowError,KeyError,ET.ParseError,OSError,ImportError,SyntaxError) as e:
        print(json.dumps(dict(status='UNVERIFIED',error=str(e)),ensure_ascii=False))
        sys.exit(2)
