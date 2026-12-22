"""Read-only checks for opaque flat-colour diagrams. Does not edit or save images."""
from collections import Counter
from pathlib import Path
import hashlib, json, re, sys
import numpy as np
from PIL import Image

def need(v,message):
    if not v:raise ValueError(message)
def unique(pairs):
    need(len(dict(pairs))==len(pairs),'duplicate JSON key')
    return dict(pairs)
def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def pixels(file,size):
    with Image.open(file) as im:
        need(im.format=='PNG' and im.mode in ('RGB','RGBA') and im.n_frames==1,'single RGB PNG required')
        # RGB decoders may silently reduce 16-bit channels to 8-bit.
        with file.open('rb') as stream:
            header=stream.read(26)
        need(header[12:16]==b'IHDR' and header[24:25]==bytes([8]) and header[25:26] in (bytes([2]),bytes([6])),
             'requires 8-bit RGB/RGBA PNG')
        need(list(im.size)==size and im.width*im.height<=20000000,'size or pixel limit')
        need(not im.info.get('icc_profile') and 'transparency' not in im.info,'check colour profile and transparency first')
        need(im.getexif().get(274,1)==1,'orientation must be normalized')
        a=np.asarray(im)
        need(a.shape[2]==3 or np.all(a[:,:,3]==255),'requires opaque background')
        return a[:,:,:3].astype(np.int16)
def components(mask):
    # One node per contiguous scanline run, joining overlapping runs in adjacent rows.
    parent=[]; runs=[]; prev=[]
    def root(k):
        while parent[k]!=k:
            parent[k]=parent[parent[k]]
            k=parent[k]
        return k
    for y,row in enumerate(mask):
        edges=np.flatnonzero(np.diff(np.r_[False,row,False])).tolist()
        here=[];j=0
        for x,r in zip(edges[::2],edges[1::2]):
            k=len(parent)
            need(k<100000,'too fragmented; inspect image')
            parent.append(k);runs.append((x,y,r));here.append((x,r,k))
            while j<len(prev) and prev[j][1]<=x:j+=1
            i=j
            while i<len(prev) and prev[i][0]<r:
                parent[root(prev[i][2])]=root(k)
                i+=1
        prev=here
    groups={}
    for k,(x,y,r) in enumerate(runs):
        rec=groups.setdefault(root(k),[x,y,r,y+1,0])
        rec[0]=min(x,rec[0]);rec[1]=min(y,rec[1])
        rec[2]=max(r,rec[2]);rec[3]=max(y+1,rec[3]);rec[4]+=r-x
    return sorted(groups.values())
def check(plan,candidate,base=None,observe=False):
    paths=[plan,candidate]+([base] if base else [])
    before=[digest(p) for p in paths]
    cfg=json.loads(plan.read_text(encoding="utf-8-sig"),object_pairs_hook=unique)
    need(isinstance(cfg,dict) and set(cfg)=={'size','colours','tolerance','min_area','zones','editable'},'plan fields')
    size=cfg['size'];tol=cfg['tolerance'];area=cfg['min_area']
    need(isinstance(size,list) and len(size)==2 and all(type(v)==int and v>0 for v in size),'size')
    w,h=size
    need(type(tol)==int and 0<=tol<=64 and type(area)==int and 0<area<=w*h,'thresholds')
    palette=cfg['colours'];zones=cfg['zones']
    need(isinstance(palette,dict) and 0<len(palette)<=16 and isinstance(zones,dict) and 0<len(zones)<=256,'roles and zones')
    def box(b):
        need(isinstance(b,list) and len(b)==4 and all(type(v)==int for v in b)
            and 0<=b[0]<b[2]<=w and 0<=b[1]<b[3]<=h,'invalid bounds')
        return b
    def disjoint(a,b):return a[0]>=b[2] or b[0]>=a[2] or a[1]>=b[3] or b[1]>=a[3]
    colours={}
    for role,value in palette.items():
        need(role.strip() and isinstance(value,str) and re.fullmatch('#[0-9a-fA-F]{6}',value),'colour')
        rgb=np.array(list(bytes.fromhex(value[1:])),dtype=np.int16)
        need(all(np.max(np.abs(rgb-other))>2*tol for other in colours.values()),'overlapping colour tolerances')
        colours[role]=rgb
    limits={}; expected=Counter()
    for tag,item in zones.items():
        need(tag.strip() and isinstance(item,dict) and set(item)=={'box','counts'},'zone fields')
        bounds=box(item['box'])
        need(all(disjoint(bounds,v) for v in limits.values()),'overlapping zones')
        limits[tag]=bounds
        counts=item['counts']
        need(isinstance(counts,dict) and set(counts)<=set(palette),'unknown role')
        for role,n in counts.items():
            need(type(n)==int and n>=0,'count')
            if n:expected[(tag,role)]=n
    allowed=cfg['editable']
    need(isinstance(allowed,list) and len(allowed)<=256 and bool(allowed)==bool(base),'supply original plus edit boxes together')
    data=pixels(candidate,size)
    issues=[];marks=[];observed=Counter();noise={}
    for role,rgb in colours.items():
        diff=np.max(np.abs(data-rgb),axis=2)
        tiny=0
        for x,y,r,d,n in components(diff<=tol):
            if n<area:
                tiny+=n;continue
            tag=next((key for key,(l,t,rt,b) in limits.items() if l<=x and t<=y and r<=rt and d<=b),None)
            if tag is None: issues.append(['unassigned',role,[x,y,r,d]])
            else:observed[(tag,role)]+=1
            marks.append(dict(role=role,zone=tag,box=[x,y,r,d],area=n,
                              fill=round(n/((r-x)*(d-y)),4)))
        noise[role]=tiny
    if observe:
        need(not issues,'ambiguous reference marks')
        return dict(status='OBSERVED_ONLY',roles=marks)
    for key in sorted(set(expected)|set(observed)):
        if expected[key]!=observed[key]:issues.append(['count',*key,expected[key],observed[key]])
    protected=None
    if base:
        different=np.max(np.abs(data-pixels(base,size)),axis=2)
        keep=np.ones((h,w),bool)
        for b in allowed:
            l,t,r,d=box(b);keep[t:d,l:r]=False
        need(keep.any(),'nothing protected')
        delta=different[keep]
        protected=dict(pixels=int(delta.size),changed=int(np.count_nonzero(delta)),
              maximum=int(delta.max()),changed_inside=int(np.count_nonzero(different[~keep])))
        # Use a separate protected map: the count tolerance never masks pixel drift.
        changed=(different!=0)&keep
        zones_changed={}
        for name,(l,t,r,b) in limits.items():
            roi=changed[t:b,l:r]
            zones_changed[name]=int(np.count_nonzero(roi))
        protected['changed_by_zone']=zones_changed
        protected['changed_outside_zones']=protected['changed']-sum(zones_changed.values())
        if protected['changed']:
            peak=np.argmax(np.where(keep,different,-1))
            protected['peak_xy']=[int(peak%w),int(peak//w)]
        if protected['changed']:issues.append(['protected_pixels_changed',protected['changed']])
        if not protected['changed_inside']:issues.append(['no_visible_edit'])
    need([digest(p) for p in paths]==before,'input changed while checking')
    return dict(status='REVIEW' if issues else 'CHECKS_ONLY',sha256=before,
                roles=marks,ignored_small_pixels=noise,protected=protected,issues=issues,
                still_check='Confirm shapes, arrows, labels, colour accuracy, styles and source identity manually.')
if __name__=='__main__':
    if sys.argv[1:2]==['--observe']:
        print(json.dumps(check(*map(Path,sys.argv[2:]),observe=True)))
        sys.exit(0)
    if len(sys.argv) not in (3,4):raise SystemExit('python raster.py PLAN CANDIDATE.png [ORIGINAL.png]')
    report=check(*map(Path,sys.argv[1:]))
    print(json.dumps(report,ensure_ascii=False,indent=2))
    if report['issues']:raise SystemExit(2)
