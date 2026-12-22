"""Read-only evidence for two stacked dark-on-light lines on plain white PNGs."""
from pathlib import Path
import argparse, json, sys
from review import fingerprint, inspect, read_plan, require


def audit(sheet,artwork,readback,pairs,gap,original=None):
    from PIL import Image
    import numpy as np
    before={p:fingerprint(p.read_bytes()) for p in [sheet,artwork,readback,original] if p}
    cfg=read_plan(sheet)
    report=inspect(sheet,artwork,readback,original if 'locked' in cfg else None)
    w,h=cfg['size']
    require(type(w)==type(h)==int and w*h<=20000000,'integer size, at most 20 MP')
    require(type(gap)==int and gap>=0,'nonnegative minimum gap')
    rows={r['id']:r for r in report['labels']}
    ids=[key for pair in pairs for key in pair]
    require(pairs and len(ids)==len(set(ids)) and set(ids)<=set(rows),'supply distinct approved row IDs')
    def pixels(path):
        with Image.open(path) as im:
            require(im.format=='PNG' and im.mode=='RGB' and im.size==(w,h) and im.n_frames==1 and
                    im.getexif().get(274,1)==1 and path.read_bytes()[24]==8 and
                    not {'transparency','icc_profile'}.intersection(im.info),'requires opaque 8-bit RGB PNG without profile or rotation')
            return np.asarray(im)
    after=pixels(artwork)
    outside=np.ones((h,w),dtype=bool)
    notes=[]
    evidence={}
    for key in ids:
        row=rows[key]
        box=row['box']
        require(all(type(v)==int for v in box),'integer boxes required')
        l,t,r,b=box
        outside[t:b,l:r]=False
        # Count only dark cores. This cannot recover clipped parts or faint antialiasing.
        zone=after[t:b,l:r]
        dark=(zone.max(axis=2)<=128)
        xx=np.flatnonzero(dark.any(axis=0))
        yy=np.flatnonzero(dark.any(axis=1))
        rim=np.concatenate((zone[0],zone[-1],zone[:,0],zone[:,-1]))
        if rim.min()<220: notes.append(dict(id=key,problem='unclear_border_or_clipped_text'))
        if not len(xx):
            notes.append(dict(id=key,problem='no_dark_core'))
            continue
        x0,x1=l+int(xx[0]),l+int(xx[-1])+1
        y0,y1=t+int(yy[0]),t+int(yy[-1])+1
        evidence[key]=dict(ink_box=[x0,y0,x1,y1],ink_pixels=int(dark.sum()),
                           margin=[x0-l,y0-t,r-x1,b-y1],height=y1-y0)
        for hit in row['observed']:
            x,y=hit['anchor']
            if not (x0<=x<x1 and y0<=y<y1):
                notes.append(dict(id=key,problem='reported_center_outside_dark_extent'))
    details=[]
    for top,bottom in pairs:
        a,b=rows[top]['box'],rows[bottom]['box']
        require(a[3]<=b[1] and min(a[2],b[2])>max(a[0],b[0]),'need top then bottom with horizontal overlap')
        if top in evidence and bottom in evidence:
            x,y,z,u=evidence[top]['ink_box']
            l,t,r,b=evidence[bottom]['ink_box']
            details.append(dict(top=top,bottom=bottom,gap_px=t-u,center_dx_px=(l+r-x-z)/2))
            if t-u<gap: notes.append(dict(pair=[top,bottom],problem='insufficient_gap',needed_px=gap-(t-u)))
            if max(x,l)>=min(z,r): notes.append(dict(pair=[top,bottom],problem='text_columns_disjoint'))
    diff=None
    if original:
        source=pixels(original)
        changed=peak=total=0
        for start in range(0,h,128):
            sl=slice(start,start+128)
            delta=np.max(np.abs(after[sl].astype(np.int16)-source[sl]),axis=2)
            total+=int(np.count_nonzero(delta))
            delta=delta[outside[sl]]
            changed+=int(np.count_nonzero(delta))
            if delta.size: peak=max(peak,int(delta.max()))
        diff=dict(original_sha256=before[original],pixels=int(outside.sum()),changed=changed,
                  max_channel_difference=peak,changed_inside=total-changed)
        if changed: notes.append(dict(problem='changes_outside_designated_rows'))
    require(all(fingerprint(p.read_bytes())==v for p,v in before.items()),'input changed during audit')
    report['stacked']=dict(ink=evidence,pairs=details,outside=diff,review=notes,
                           limits='Only dark cores on plain white. Not OCR, type size, legibility or a scientific change test.')
    if notes and report['status']=='RECORDS_MATCH': report['status']='REVIEW'
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for f in ['sheet','artwork','readback']: parser.add_argument(f,type=Path)
    parser.add_argument('--pair',nargs=2,action='append',required=True)
    parser.add_argument('--gap',type=int,default=0)
    parser.add_argument('--original',type=Path)
    args=parser.parse_args()
    try:
        report=audit(args.sheet,args.artwork,args.readback,args.pair,args.gap,args.original)
        print(json.dumps(report,ensure_ascii=False,indent=2))
        sys.exit({'RECORDS_MATCH':0,'MISMATCH':1,'REVIEW':2}[report['status']])
    except (OSError,ImportError,TypeError,ValueError,KeyError,OverflowError,AttributeError,SyntaxError) as e:
        print(json.dumps(dict(status='UNVERIFIED',error=str(e)),ensure_ascii=False))
        sys.exit(2)
