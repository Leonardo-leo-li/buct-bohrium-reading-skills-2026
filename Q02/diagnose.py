"""Source-hash-bound distributions and Q-Q diagnostics; stdlib only."""
from fractions import Fraction as Q
from pathlib import Path
from statistics import NormalDist
from xml.etree import ElementTree as ET
from math import ceil, sqrt
import json, sys
from run import exact_unit
from source import read_json, sha
from handoff import need

SVG='http://www.w3.org/2000/svg'
ET.register_namespace('',SVG)

def observations(run):
    files=read_json(run/'manifest.json')['files']
    def signed(name):
        p=run/name
        need(files.get(name)==sha(p),'run manifest mismatch: '+name)
        return read_json(p)
    plan=signed('plan.json')
    uv=signed('units.json')
    need('groups' in plan,'use residual diagnostics for association, not group Q-Q')
    groups=plan['groups']
    values={g:{} for g in groups}
    need(len(values)==len(groups),'duplicate plan group')
    for u in uv:
        g,s=u['group'],u['sample']
        need(g in values and s not in values[g],'unknown group or duplicate analytic unit')
        values[g][s]=exact_unit(u)
    if 'claims.json' in files:
        results=signed('claims.json')
        if plan['design']=='paired':
            a,b=groups
            keep=sorted(values[a].keys()&values[b].keys())
            need(results['claims'][0]['n']==[len(keep)]*2,'paired n mismatch')
            v={b+' minus '+a:[values[b][k]-values[a][k] for k in keep]}
            mode='complete-pair differences'
        else:
            v={g:list(values[g].values()) for g in groups}
            need(all(len(v[g])==results['available'][g]['n'] for g in groups),'independent n mismatch')
            mode='independent groups'
    elif 'contrast.json' in files:
        r=signed('contrast.json')
        need(r['design']==plan['design'],'design mismatch')
        if r['design']=='paired':
            a,b=groups
            keep=values[a].keys()&values[b].keys()
            need(len(keep)==r['analysed'][a]['n']==r['analysed'][b]['n'],'complete-pair count mismatch')
            v={b+' minus '+a:[values[b][k]-values[a][k] for k in keep]}
            mode='complete-pair differences'
        else:
            v={g:list(values[g].values()) for g in groups}
            need(all(len(v[g])==r['analysed'][g]['n'] for g in groups),'group count mismatch')
            mode='independent groups'
    else:
        r=signed('groups.json')
        v={g:list(values[g].values()) for g in groups}
        need(all(len(v[g])==r['groups'][g]['n'] for g in groups),'group count mismatch')
        mode='independent groups'
    return plan['unit'],mode,v,files

def compute(v):
    vals=[x for seq in v.values() for x in seq]
    need(vals, 'no analysis values; no plots may be inferred')
    lo,hi=min(vals),max(vals)
    k=max(2,min(20,ceil(sqrt(len(vals))))) if hi>lo else 1
    limits=[lo+(hi-lo)*i/k for i in range(k+1)]
    out={}
    for g,seq in v.items():
        hist=[0]*k
        for x in seq:
            hist[min(k-1,int(k*(x-lo)/(hi-lo))) if hi>lo else 0]+=1
        n=len(seq)
        qq=[]
        if n>=3 and min(seq)!=max(seq):
            for i,obs in enumerate(sorted(seq),1):
                qq.append([NormalDist().inv_cdf((i-0.375)/(n+0.25)),str(obs)])
        out[g]=dict(n=n,counts=hist,qq=qq,
                    status=('No observations in this group; no Q-Q points' if n == 0 else
                            'visual diagnosis only' if qq else 'Q-Q not useful: n<3 or constant'))
    return limits,out

def valid_display(label, domain):
    need(isinstance(label,str),'expected text for chart '+domain)
    for ch in label:
        c=ord(ch)
        need(c in (9,10,13) or 0x20<=c<=0xd7ff or 0xe000<=c<=0xfffd or 0x10000<=c<=0x10ffff,
             'chart '+domain+' contains an invalid XML 1.0 character (U+'+format(c,'04X')+')')


def figure(unit,mode,limits,stats):
    # Validate the original label, including text kept only in the SVG title.
    valid_display(unit,'unit')
    for g in stats:
        valid_display(g,'group label')
    w,h=900,76+250*len(stats)
    root=ET.Element('{'+SVG+'}svg',dict(viewBox=f'0 0 {w} {h}',width=str(w),height=str(h)))
    def el(tag, **a):return ET.SubElement(root,'{'+SVG+'}'+tag,{k.replace('_','-'):str(v) for k,v in a.items()})
    def label(x,y,content,sz=13):
        el('text',x=x,y=y,fill='#183153',font_size=sz,font_family='DejaVu Sans').text=content
    def ln(x1,y1,x2,y2):
        el('line',x1=x1,y1=y1,x2=x2,y2=y2,stroke='#526980')
    def short(s,limit=64):return s if len(s)<=limit else s[:limit-1]+'…'
    def num(x):return format(float(x),'.7g')
    el('rect',x=0,y=0,width=w,height=h,fill='#ffffff')
    label(34,31,'Distribution check: '+mode,20)
    label(34,54,'Readout unit: '+short(unit)+' | SVG is a diagnostic, not a test or final conclusion.')
    maxcount=max(max(r['counts']) for r in stats.values())
    for i,(g,r) in enumerate(stats.items()):
        y=76+250*i
        title=el('title');title.text=g
        label(34,y+16,short(g)+'  n='+str(r['n']),16)
        label(34,y+42,'Frequency (shared bins and y scale)')
        label(504,y+42,'Normal Q-Q (order vs theoretical normal)')
        y0=y+189;y1=y+61
        for xa,xb in [(45,415),(515,863)]:
            ln(xa,y0,xb,y0);ln(xa,y0,xa,y1)
        for frac in (0,1):
            yp=y0-(y0-y1)*frac
            label(12,yp+4,str(maxcount*frac),11)
        n=len(r['counts'])
        dx=370/n
        for b,c in enumerate(r['counts']):
            if c:
                ht=(y0-y1)*c/maxcount
                rect=el('rect',x=45+b*dx+1,y=y0-ht,width=dx-2,height=ht,fill='#2463a5')
                ET.SubElement(rect,'{'+SVG+'}title').text=f'Bin {b+1}: {c}'
        left,right=num(limits[0]),num(limits[-1])
        axis=(left+' to '+right) if left!=right or limits[0]==limits[-1] else 'Distinct endpoints round alike; see exact bins in JSON'
        label(45,y0+22,axis,11)
        qq=r['qq']
        if qq:
            xs=[t for t,x in qq]
            vals=[Q(x) for t,x in qq]
            lo,hi=min(vals),max(vals)
            for t,x in zip(xs,vals):
                xp=522+333*(t-xs[0])/(xs[-1]-xs[0])
                yp=y0-3-(y0-y1-5)*float((x-lo)/(hi-lo))
                el('circle',cx=f'{xp:.3f}',cy=f'{yp:.3f}',r=2.4,fill='#be4b37')
            low,high=num(lo),num(hi)
            shown=low+' to '+high if low!=high else 'Distinct endpoints round alike; see exact Q-Q values in JSON'
            label(520,y0+22,'Theoretical z | observed '+shown,11)
        else:
            label(523,y0-77,r['status'],12)
    svg=ET.tostring(root,encoding='utf-8',xml_declaration=True)
    try:
        parsed=ET.fromstring(svg)
    except ET.ParseError as exc:
        raise ValueError('generated SVG cannot be read; no diagnostic written') from exc
    need(parsed.tag=='{'+SVG+'}svg','generated document is not SVG')
    return svg

def main():
    if len(sys.argv)!=3: raise SystemExit('python -B diagnose.py COMPLETED_RUN NEW_DIAGNOSTIC_DIR')
    run,out=map(Path,sys.argv[1:])
    need(not out.exists(),'choose a new diagnostic directory')
    unit,mode,v,f=observations(run)
    limits,stats=compute(v)
    payload=dict(unit=unit,mode=mode,boundaries_exact=list(map(str,limits)),
                 closure='left-closed; last bin right-closed',groups=stats,
                 analysis_hashes={k:f[k] for k in ('units.json','plan.json','claims.json' if 'claims.json' in f else 'contrast.json' if 'contrast.json' in f else 'groups.json')},
                 claim_limit='Q-Q is a visual diagnostic, not an automated method gate')
    svg_bytes=figure(unit,mode,limits,stats)
    json_text=json.dumps(payload,ensure_ascii=False,indent=2,allow_nan=False)+'\n'
    json_bytes=json_text.encode('utf-8')
    out.mkdir()
    (out/'distribution.json').write_bytes(json_bytes)
    (out/'distribution.svg').write_bytes(svg_bytes)

if __name__=='__main__':
    try:
        main()
    except (ValueError, OSError) as exc:
        print(json.dumps({'status':'NOT_GENERATED','reason':str(exc)},ensure_ascii=True),file=sys.stderr)
        raise SystemExit(2)
