#!/usr/bin/env python3
"""Optional offline evidence for simple single-run SVGs. Never certifies model use or all requirements."""
from __future__ import annotations
import argparse
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
from xml.etree import ElementTree as ET

from labels import color_hex

IMPORT_ERROR = None
try:
    from PIL import Image, ImageChops, ImageDraw, ImageStat, __version__ as pillow_version
    from fontTools.ttLib import TTFont
except ImportError as e:
    IMPORT_ERROR = str(e)
DEADLINE = None

NS = '{http://www.w3.org/2000/svg}'
TAG_OK = {'svg','g','rect','circle','ellipse','polygon','polyline','line','path','text','defs','linearGradient','radialGradient','stop','title','desc'}
PIXELS, GLYPHS, DELTA = (4_000_000, 40, 24)

def require(ok, text):
    if not ok:
        raise ValueError(text)

def pairs(data):
    output = {}
    for k,v in data:
        require(k not in output, f'duplicate JSON key {k!r}')
        output[k] = v
    return output

def read_svg(p):
    raw = p.read_bytes()
    require(len(raw) <= 1_000_000, 'SVG too large for this audit')
    s = raw.decode('utf-8-sig')
    s = re.sub(r'^<\?xml [^?]*\?>', '', s, count=1)
    require(not re.search(r'<!DOCTYPE|<!ENTITY|<\?',s,re.I), 'external reference or processing instruction')
    root = ET.fromstring(s)
    require(root.tag == NS+'svg', 'root must be SVG')
    ids, parents = {},{}
    elements = list(root.iter())
    require(len(elements) <= 5000, 'SVG too complex for this audit')
    require(sum(e.tag == NS+'svg' for e in elements) == 1, 'nested SVG requires a manual review')
    for el in elements:
        require(el.tag in {NS + tag for tag in TAG_OK}, 'unsupported SVG element')
        require(el.tag != NS+'text' or not len(el), 'nested text content requires manual layout audit')
        for k,v in el.attrib.items():
            an = k.split('}')[-1].lower()
            require('}' not in k and an not in {'style','href','src','mask','filter','clip-path','base','overflow','class','mix-blend-mode','isolation','enable-background','shape-inside','shape-subtract','shape-padding'} and not an.startswith('on'), f'unsupported SVG attribute: {an}')
            if re.search(r'url\s*\(',v,re.I):
                require(bool(re.fullmatch(r'url\(#[\w:.-]+\)', v)), 'external paint resource')
        for child in el:
            parents[child] = el
        if 'id' in el.attrib:
            name = el.get('id')
            require(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]*',name) and name not in ids, 'empty, unsupported, or repeated SVG ID')
            ids[name] = el
    for el in elements:
        for attr,v in el.attrib.items():
            ref = re.fullmatch(r'url\(#([\w:.-]+)\)',v)
            require(not ref or (attr in {'fill','stroke'} and ref[1] in ids
                    and ids[ref[1]].tag in {NS+'linearGradient',NS+'radialGradient'}),
                    'only resolved internal gradients for fill/stroke are supported')
    return root,ids,parents,raw

def viewport(root):
    dims = []
    for key in ('width','height'):
        val = root.get(key,'')
        require(bool(re.fullmatch(r'[1-9]\d{0,3}(?:px)?',val)), 'use explicit integer-pixel width and height')
        dims.append(int(val.removesuffix('px')))
    view = list(map(float,re.split(r'[,\s]+',root.get('viewBox','').strip())))
    require(len(view)==4 and all(map(math.isfinite,view)) and view[2:] == dims, 'viewBox scale or letterboxing requires a separate audit')
    require(view[:2] == [0.0, 0.0], 'nonzero viewBox origin requires manual coordinate review')
    return dims,view[:2]

def structural_signature(el, editable):
    attrs = dict(el.attrib)
    text = el.text
    if el.get('id') in editable:
        require(el.tag == NS+'text' and not len(el), 'only editable single-run SVG text is supported')
        attrs.pop('font-family',None)
        text = None
    return (el.tag,attrs,text,(el.tail or '').strip(),[structural_signature(ch,editable) for ch in el])

def safe_box(b,origin,dims,scale):
    require(isinstance(b,list) and len(b)==4 and all(type(v) in (float,int) and math.isfinite(v) for v in b),'invalid safe_box')
    l,t,r,d=b
    x,y=origin
    w,h=dims
    require(x<=l<r<=x+w and y<=t<d<=y+h,'safe_box is not in the original viewport')
    return (math.floor((l-x)*scale), math.floor((t-y)*scale), math.ceil((r-x)*scale), math.ceil((d-y)*scale))

def run(argv, env):
    remaining = 30 if DEADLINE is None else min(30, DEADLINE-time.monotonic())
    if remaining <= 0:
        raise ValueError('offline SVG audit time budget exhausted')
    try:
        p = subprocess.run(argv,env=env,capture_output=True,check=False,text=True,timeout=remaining)
    except subprocess.TimeoutExpired as e:
        raise ValueError(f'{Path(argv[0]).name}: offline SVG audit time budget exhausted') from e
    if p.returncode:
        raise ValueError(f'{Path(argv[0]).name} failed ({p.returncode}); rerender or inspect manually')
    return p.stdout.strip()

def query_page_bounds(svg, editable_ids, env):
    # Inkscape returns visual bounds for the untrimmed document in px.
    wanted = set(editable_ids)
    result = {}
    for row in run(['inkscape', str(svg), '--query-all'], env).splitlines():
        parts = row.split(',')
        if parts[0] not in wanted:
            continue
        require(len(parts) == 5 and parts[0] not in result, 'renderer returned ambiguous target bounds')
        x, y, w, h = map(float, parts[1:])
        require(all(map(math.isfinite, (x,y,w,h))) and w > 0 and h > 0, 'renderer target bounds invalid')
        result[parts[0]] = [x,y,x+w,y+h]
    require(set(result) == wanted, 'renderer could not determine all unclipped target bounds')
    return result

GEOMETRY = {NS+x for x in ('rect','circle','ellipse','polygon','polyline','line','path')}
METADATA = {NS+x for x in ('title','desc','defs','linearGradient','radialGradient','stop')}

def literal_rect(el, dims=None):
    if el is None or el.tag != NS+'rect':
        return None
    coords = []
    for k, fallback in (('x','0'),('y','0'),('width',''),('height','')):
        raw = el.get(k,fallback)
        # Only the exact viewport endpoints. No nested SVGs, offset viewBox or letterboxing.
        if dims and k in ('x','y') and re.fullmatch(r'0(?:\.0+)?%',raw):
            coords.append(0); continue
        if dims and k in ('width','height') and re.fullmatch(r'100(?:\.0+)?%',raw):
            coords.append(dims[0 if k=='width' else 1]); continue
        if not re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:px)?', raw):
            return None
        coords.append(float(raw.removesuffix('px')))
    if not all(map(math.isfinite, coords)) or min(coords[2:]) <= 0:
        return None
    x,y,w,h=coords
    return (x,y,x+w,y+h)

def opaque_plain_rect(el):
    raw = el.get('fill','')
    fill = raw.lower()
    # Legacy comma RGB is rendered consistently on our local Inkscape.
    # Do not treat newer space syntax, mixed units, alpha or lossy rounding as
    # interchangeable here. color_hex applies the same exact channel arithmetic
    # as the structural audit; the SVG and all its paint values are never altered.
    channel = r'[0-9]{1,3}(?:\.0+)?%?'
    rgb = re.fullmatch(r'rgb\([ \t]*'+channel+r'(?:[ \t]*,[ \t]*'+channel+r'){2}[ \t]*\)',raw)
    solid = (fill in {'black','white'} or bool(re.fullmatch(r'#[0-9a-f]{3}(?:[0-9a-f]{3})?',fill))
             or rgb is not None and color_hex(raw) is not None)
    return (set(el.attrib) <= {'id','x','y','width','height','fill','stroke','opacity','fill-opacity'}
            and all(ch.tag in {NS+'title',NS+'desc'} for ch in el)
            and el.get('stroke','none')=='none'
            and all(re.fullmatch(r'1(?:\.0+)?|100(?:\.0+)?%',el.get(k,'1'))
                    for k in ('opacity','fill-opacity'))
            and solid)

def graphic_layer(root, protected, dims, targets, bounds, dest):
    # Keep parent styles, transforms, geometry, order and paint servers.
    # This relies on the narrow parser excluding CSS, cross-object references
    # through use, clipping, filters, masks, blends and text flow.
    clone=copy.deepcopy(root)
    draws=[e for e in clone if e.tag not in METADATA]
    first=draws[0] if draws else None
    backdrop=None
    if literal_rect(first,dims)==(0,0,*dims):
        require(set(clone.attrib)<={'id','width','height','viewBox','version'} and opaque_plain_rect(first),
                'ambiguous full-page backdrop: verify its role and contrast manually')
        backdrop=first
    # A local opaque rectangular plate within a particular authorized box
    # could belong to the label. Its role needs independent confirmation.
    for t in targets:
        label=t['id']
        at=next((i for i,e in enumerate(draws) if e.get('id')==label),0)
        l,u,r,b=t['box']
        tl,tu,tr,tb=bounds[label]
        for el in draws[:at]:
            if el is backdrop or el.get('id') in protected:
                continue
            box=literal_rect(el)
            if box and opaque_plain_rect(el) and l<=box[0]<=tl and u<=box[1]<=tu and tr<=box[2]<=r and tb<=box[3]<=b:
                raise ValueError(f'{label}: possible local label backdrop, check its permitted role manually')
    parents={child:el for el in clone.iter() for child in el}
    for el in list(clone.iter(NS+'text')):
        parents[el].remove(el)
    if backdrop is not None:
        clone.remove(backdrop)
    def draw_count(el):
        return (el.tag in GEOMETRY)+sum(draw_count(ch) for ch in el if ch.tag not in METADATA)
    ET.register_namespace('',NS[1:-1])
    ET.ElementTree(clone).write(dest,encoding='utf-8',xml_declaration=True)
    backdrop_id = None if backdrop is None else backdrop.get('id')
    return {'eligible_geometry_nodes':draw_count(clone),
            'excluded_opaque_canvas':None if backdrop is None else (backdrop_id or '(anonymous first page rectangle)'),
            'canvas_protected':backdrop_id in protected,
            'canvas_protected_id':backdrop_id if backdrop_id in protected else None,
            'graphic_alpha_threshold':1,
            'scope':'retained visible geometry, retaining declared and undeclared leaves except a proven opaque first-page canvas'}

def font_check(el, parent, requested, env):
    require(isinstance(requested,str) and 0<len(requested)<=120 and re.fullmatch(r'[\w -]+',requested), 'exact single font family required')
    require(el.get('font-family') == requested, 'SVG target does not declare the approved font')
    part=el
    while part is not None:
        for k in ('font-style','font-weight','font-stretch','font-feature-settings','font-variant','font-kerning','textLength','baseline-shift','writing-mode'):
            require(k not in part.attrib, f'{k} requires case-specific visual review')
        part = parent.get(part)
    p,idx,names=run(['fc-match','-f','%{file}\t%{index}\t%{family}',requested],env).split('\t')
    require(requested.casefold() in [x.strip().casefold() for x in names.split(',')], 'approved exact font not installed, fallback rejected')
    with TTFont(p,fontNumber=int(idx)) as f:
        cm = f.getBestCmap()
        require(bool(cm),'font has no Unicode cmap')
        missing = sorted({ord(c) for c in el.text or '' if not c.isspace() and (ord(c) not in cm or cm[ord(c)]=='.notdef')})
    require(not missing, 'approved font lacks: '+ ', '.join(f'U+{k:04X}' for k in missing))
    return {'family':requested,'selected_file':Path(p).name,'face_index':int(idx),
            'font_sha256':hashlib.sha256(Path(p).read_bytes()).hexdigest()}

def simple_ink(el, parents):
    # One disappearing sign can be missed by whole-label coverage. Never approve
    # gradient lettering, stroke-dependent glyphs, or partial opacity this way.
    fill=None
    while el is not None:
        require(el.get('stroke','none').strip()=='none' and
                all(re.fullmatch(r'1(?:\.0+)?|100(?:\.0+)?%',el.get(k,'1').strip())
                    for k in ('opacity','fill-opacity')), 'non-opaque or outlined text: inspect every character')
        raw=el.get('fill','inherit').strip()
        if fill is None and raw not in ('inherit','unset'):
            fill=raw
        el=parents.get(el)
    require(color_hex(fill) is not None, 'only solid label paint can be screened automatically')

def luminance(rgb):
    # sRGB relative luminance, W3C. The 3:1 screen below is local, not a grading rule.
    def linear(x):
        v=x/255
        return v/12.92 if v<=0.04045 else ((v+0.055)/1.055)**2.4
    return sum(w*linear(x) for w,x in zip((0.2126,0.7152,0.0722),rgb))

def flat_rgb(rgb, mask):
    bounds=ImageStat.Stat(rgb, mask).extrema
    if len(bounds)==3 and all(lo==hi and lo is not None for lo,hi in bounds):
        return tuple(lo for lo,hi in bounds)
    return None

def screen_visibility(glyph, ink, after, no, surface):
    # Crop only for measuring appearance. Neither the art nor the original
    # RGBA preservation checks are flattened. A missing surface is not white.
    box=glyph.getbbox()
    if not box:
        return 0,None,None
    g=glyph.crop(box); current=after.crop(box); behind=no.crop(box)
    if ImageChops.multiply(g,ImageChops.invert(behind.getchannel('A'))).getbbox():
        if not surface:
            return None,None,'transparent backdrop has no approved review_surface'
        paper=Image.new('RGBA',behind.size,surface)
        current=Image.alpha_composite(paper,current)
        behind=Image.alpha_composite(paper,behind)
    bg=behind.convert('RGB')
    delta=union(ImageChops.difference(current.convert('RGB'),bg))
    vis=count(ImageChops.multiply(g,binary(delta,DELTA)))
    back=flat_rgb(bg,g)
    if back is None or ink is None:
        return vis,None,'confirm actual foreground/background and individual symbols manually'
    dark,light=sorted(map(luminance,(back,ink)))
    ratio=(light+.05)/(dark+.05)
    return vis,ratio,('local contrast below 3:1; inspect readability' if ratio<3 else None)

def union(im):
    band,*more = im.split()
    for b in more:
        band=ImageChops.lighter(band,b)
    return band

def binary(im, threshold):
    return im.point([0]*threshold + [255]*(256-threshold))

def count(mask):
    return mask.histogram()[255]

def rectmask(dims, b):
    im=Image.new('L',dims)
    l,t,r,d=b
    if r>l and d>t:
        ImageDraw.Draw(im).rectangle((l,t,r-1,d-1),fill=255)
    return im

def export(svg_path, dims, tag, work, env, elem_id=None):
    png=work / (tag+'.png')
    args=['inkscape',str(svg_path),'--export-area-page','--export-background-opacity=0',
          f'--export-width={dims[0]}',f'--export-height={dims[1]}',f'--export-filename={png}']
    if elem_id:
        args.extend([f'--export-id={elem_id}','--export-id-only'])
    run(args,env)
    with Image.open(png) as f:
        require(f.size==tuple(dims),'renderer changed page dimensions')
        return f.convert('RGBA')

def audit(source, candidate, plan_path, evidence=None):
    a,ai,_,raw_a=read_svg(source)
    b,bi,bp,raw_b=read_svg(candidate)
    require(raw_a!=raw_b,'control and candidate SVG bytes identical')
    dims,origin=viewport(a)
    require((dims,origin)==viewport(b),'scale and page differ')
    plan=json.loads(plan_path.read_text(encoding='utf-8'),object_pairs_hook=pairs,parse_constant=lambda v:float(v))
    require(isinstance(plan,dict) and set(plan)-{'review_surface'}=={'targets','protected_graphics','scales'},
            'expected targets, protected_graphics, scales and optional review_surface')
    surface=plan.get('review_surface')
    require('review_surface' not in plan or isinstance(surface,str) and re.fullmatch(r'#[0-9a-fA-F]{6}',surface),
            'review_surface requires one approved opaque #RRGGBB color')
    targets=plan['targets']
    require(isinstance(targets,list) and 0<len(targets)<=12,'test one to twelve targets')
    names=[t['id'] for t in targets]
    require(len(names)==len(set(names)) and all(n in ai and n in bi for n in names),'target IDs not unique or absent')
    require(structural_signature(a,set(names))==structural_signature(b,set(names)),'non-target structure or target geometry changed')
    neighbors=[]
    for text in b.iter(NS+'text'):
        require(text.get('id') in bi,'each existing label needs a stable ID for independent overlap checks')
        if text.get('id') not in names:
            neighbors.append(text.get('id'))
    declared=plan['protected_graphics']
    require(isinstance(declared,list) and all(isinstance(k,str) and k in bi and bi[k].tag in GEOMETRY for k in declared),
            'protected_graphics must be an array of individual graphic IDs')
    protected=neighbors+declared
    require(len(protected)<=32 and len(protected)==len(set(protected)), 'repeated or too many individually checked elements')
    scales=plan['scales']
    require(isinstance(scales,list) and len(scales)==len(set(scales)) and 1 in scales and all(type(x)==int and x in (1,2,3) and dims[0]*dims[1]*x*x<=PIXELS for x in scales),'scales must contain 1 and may contain 2 or 3; per-render pixel budget applies')
    summary={'status':'PASS','input_sha256':hashlib.sha256(raw_a).hexdigest(),'output_sha256':hashlib.sha256(raw_b).hexdigest(),
             'plan_sha256':hashlib.sha256(plan_path.read_bytes()).hexdigest(),'candidate_label_count':len(names),
             'scope':'actual SVG raster and font cmap on this renderer, no model claim, no visual OCR, no hidden benchmark, no automatic fix',
             'sampling':{'alpha_mask_threshold':GLYPHS,'visible_channel_delta':DELTA,'inside_min_fraction':0.85,'unchanged_outside':'exact RGBA at declared resolutions'},'protected_ids':protected,'fonts':{},'resolutions':[],'failures':[]}
    summary['review_surface']=surface
    summary['manual_review']=[]
    if evidence:
        evidence.mkdir(parents=False,exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='q06-renders-') as td:
        work=Path(td)
        env=os.environ.copy()
        env.update(INKSCAPE_PROFILE_DIR=str(work/'inkscape'), XDG_CACHE_HOME=str(work/'cache'))
        summary['versions']={'inkscape':run(['inkscape','--version'],env),'pillow':pillow_version}
        for t in targets:
            key=t['id']; approved=t['text']; e=bi[key]
            require(set(t) == {'id','text','font','box'}, 'each target requires id, text, font, box')
            require(isinstance(approved,str) and bool(approved.strip()) and not any(unicodedata.category(c)[0]=='C' for c in approved), 'invalid approved string')
            require(approved==approved.strip() and '  ' not in approved and
                    all(unicodedata.category(c) not in {'Zl','Zp'} for c in approved),
                    'possible collapsed spacing or multiple lines: inspect manually')
            simple_ink(e,bp)
            require(e.text==approved,f'{key}: candidate text differs from approved Unicode')
            summary['fonts'][key]=font_check(e,bp,t['font'],env)
            no=work/(key+'-absent.svg')
            temp=ET.fromstring(raw_b)
            temp_par={d:u for u in temp.iter() for d in u}
            node=next(c for c in temp.iter() if c.get('id')==key)
            temp_par[node].remove(node)
            ET.register_namespace('',NS[1:-1])
            ET.ElementTree(temp).write(no,encoding='utf-8',xml_declaration=True)
        summary['unclipped_target_bounds_px'] = query_page_bounds(candidate, names, env)
        for t in targets:
            n = t['id']
            left, top, right, bottom = summary['unclipped_target_bounds_px'][n]
            l, u, r, d = t['box']
            safe_box(t['box'],origin,dims,1)
            if not (0 < left < right < dims[0] and 0 < top < bottom < dims[1]):
                summary['failures'].append(f'{n}: unclipped target touches or exceeds the page')
            elif not (l <= left < right <= r and u <= top < bottom <= d):
                summary['failures'].append(f'{n}: unclipped target exceeds the authorized box')
        if summary['failures']:
            summary['status'] = 'FAIL'
            return summary
        graphic_only=work/'retained-graphics.svg'
        summary['graphics_coverage']=graphic_layer(b,set(declared),dims,targets,
                                                     summary['unclipped_target_bounds_px'],graphic_only)
        # The canvas stays in the actual render and in the structural signature.
        # Its intended backdrop overlap is not a collision with the label.
        solid_canvas = summary['graphics_coverage']['canvas_protected_id']
        for s in scales:
            d=(dims[0]*s,dims[1]*s); rr={'scale':s,'dimensions':list(d),'targets':{}}
            graphic_mask=binary(export(graphic_only,d,f'all-graphics-{s}',work,env).getchannel('A'),1)
            before=export(source,d,f'base-{s}',work,env)
            after=export(candidate,d,f'all-{s}',work,env)
            diff=binary(union(ImageChops.difference(before,after)),1)
            allowed=Image.new('L',d)
            for t in targets:
                allowed=ImageChops.lighter(allowed,rectmask(d,safe_box(t['box'],origin,dims,s)))
            outside=ImageChops.multiply(diff,ImageChops.invert(allowed))
            rr['changed_pixels_outside']=count(outside)
            if rr['changed_pixels_outside']:
                summary['failures'].append(f'{s}x outside authorized regions changed')
            masks={}; inks={}
            for n in [*names,*protected]:
                if n == solid_canvas:
                    continue
                rgba=export(candidate,d,f'{n}-{s}',work,env,n)
                mask=rgba.getchannel('A')
                if n in names:
                    peak=mask.getextrema()[1]
                    inks[n]=flat_rgb(rgba.convert('RGB'),binary(mask,peak)) if peak>=128 else None
                masks[n]=binary(mask,GLYPHS)
            for t in targets:
                n=t['id']; glyph=masks[n]; region=rectmask(d,safe_box(t['box'],origin,dims,s))
                m=count(glyph)
                outside_n=count(ImageChops.multiply(glyph,ImageChops.invert(region)))
                no=export(work/(n+'-absent.svg'),d,f'{n}-no-{s}',work,env)
                vis,ratio,manual=screen_visibility(glyph,inks[n],after,no,surface)
                if manual:
                    summary['manual_review'].append(f'{s}x {n}: '+manual)
                intruders={k:count(ImageChops.multiply(region,masks[k])) for k in neighbors}
                intruders={k:v for k,v in intruders.items() if v}
                collisions={other:count(ImageChops.multiply(glyph,othermask)) for other,othermask in masks.items() if other!=n}
                collisions={k:v for k,v in collisions.items() if v}
                graphic_overlap=count(ImageChops.multiply(glyph,graphic_mask))
                bb = glyph.getbbox()
                reaches_page = bool(bb and (bb[0]==0 or bb[1]==0 or bb[2]==d[0] or bb[3]==d[1]))
                rr['targets'][n]={'glyph_pixels':m,'bounding_pixels':list(bb or []),'glyph_pixels_outside':outside_n,'visible_in_context':vis,'collisions':collisions,'graphic_overlap_pixels':graphic_overlap}
                rr['targets'][n].update(contrast_ratio=ratio,existing_label_pixels_in_box=intruders)
                if intruders:
                    summary['failures'].append(f'{s}x {n}: reserved box contains another label: '+','.join(intruders))
                if reaches_page:
                    summary['failures'].append(f'{s}x {n}: glyph reaches a raster page edge')
                if m==0 or outside_n or (vis is not None and vis < 0.85*m):
                    summary['failures'].append(f'{s}x {n}: missing, out of box, or not visibly distinct')
                if collisions:
                    summary['failures'].append(f'{s}x {n}: intersects '+','.join(collisions))
                if graphic_overlap:
                    summary['failures'].append(f'{s}x {n}: intersects retained graphics (declared or undeclared)')
            summary['resolutions'].append(rr)
            if evidence:
                before.save(evidence / f'original-{s}x.png')
                after.save(evidence / f'candidate-{s}x.png')
    if summary['failures']:
        summary['status']='FAIL'
    elif summary['manual_review']:
        summary['status']='UNVERIFIED'
        summary['reason']='; '.join(summary['manual_review'])
    return summary

def main():
    global DEADLINE
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path); p.add_argument('candidate',type=Path); p.add_argument('plan',type=Path)
    p.add_argument('--evidence-dir',type=Path)
    p.add_argument('--max-seconds',type=int,default=90,
                   help='process budget for this optional audit; 5–120 seconds')
    a=p.parse_args()
    try:
        require(5 <= a.max_seconds <= 120, 'offline SVG audit budget must be 5–120 seconds')
        require(IMPORT_ERROR is None, 'offline SVG audit dependency unavailable: '+str(IMPORT_ERROR))
        missing = [tool for tool in ('inkscape','fc-match') if not shutil.which(tool)]
        require(not missing, 'offline SVG audit tools unavailable: '+', '.join(missing))
        DEADLINE = time.monotonic()+a.max_seconds
        s=audit(a.source.resolve(),a.candidate.resolve(),a.plan.resolve(),a.evidence_dir)
        print(json.dumps(s,ensure_ascii=False,indent=2))
        return {'PASS':0,'FAIL':1,'UNVERIFIED':2}[s['status']]
    except (OSError,ValueError,ET.ParseError,subprocess.TimeoutExpired,KeyError,TypeError) as e:
        print(json.dumps({'status':'UNVERIFIED','reason':str(e)},ensure_ascii=False))
        return 2
if __name__=='__main__':
    raise SystemExit(main())
