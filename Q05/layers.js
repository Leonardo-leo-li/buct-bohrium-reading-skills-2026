/* Proof sheets for approved raster diagrams. No inference or model calls.
 * Render the SVG, then independently compare each pixel to its designated source.
 * The trusted plan and original model returns must stay separate from the proof. */
'use strict';
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const {spawnSync}=require('node:child_process');
const sharp=require('sharp');
const read=p=>fs.readFileSync(p);
const sha=b=>crypto.createHash('sha256').update(b).digest('hex');
function need(ok,msg){if(!ok)throw new Error(msg)}
const json=x=>Buffer.from(JSON.stringify(x,null,2)+'\n');
const inside=([l,t,r,b],x,y)=>x>=l&&x<r&&y>=t&&y<b;
const holds=(r,[x,y,a,b])=>inside(r,x,y)&&inside(r,a-1,b-1);
const apart=([x,y,r,b],[i,j,p,q])=>r<=i||x>=p||b<=j||y>=q;
function measure(plan,candidate,base,peek=false){
  const args=['-B','-X','utf8',path.join(__dirname,'raster.py')];
  if(peek)args.push('--observe');
  args.push(path.resolve(plan),path.resolve(candidate),path.resolve(base));
  const res=spawnSync(process.env.PYTHON||'python',args,{shell:false,encoding:'utf8',maxBuffer:4*1024*1024});
  need(!res.error&&[0,2].includes(res.status),String(res.error||res.stderr||'measurement failed').slice(-700));
  return JSON.parse(res.stdout);
}
function extent(boxes){
  const col=n=>boxes.map(b=>b[n]);
  return [Math.min(...col(0)),Math.min(...col(1)),Math.max(...col(2)),Math.max(...col(3))];
}
function describe(parts){
  const ordered=parts.map(p=>p.box).sort((a,b)=>a[0]-b[0]);
  return {sizes:ordered.map(([l,t,r,b])=>[r-l,b-t]),gaps:ordered.slice(1).map((b,i)=>b[0]-ordered[i][2])};
}
function place(cfg,source,model,recipe){
  const {editable,size:[width,height]}=cfg;
  for(const [i,b]of editable.entries())need(editable.slice(0,i).every(a=>apart(a,b)),'overlapping authorised windows');
  if(!recipe.length)return editable.map((b,i)=>({id:'window-'+i,asset:'returned',src:b,dst:b}));
  need(recipe.length===3,'specify ROLE FROM_ZONE TO_ZONE together');
  const [role,from,to]=recipe;
  need(from!==to&&Object.hasOwn(cfg.zones,from)&&Object.hasOwn(cfg.zones,to),'invalid stages');
  const select=(sheet,zone)=>sheet.roles.filter(x=>x.role===role&&x.zone===zone).sort((a,b)=>a.box[0]-b.box[0]);
  const marks=select(source,from),target=select(model,to),previous=select(source,to);
  const n=marks.length;
  need(n>0&&n<=32&&n===target.length&&n===cfg.zones[to].counts[role]&&n===cfg.zones[from].counts[role],'quantity or role conflict');
  for(const row of [marks,target]){
    need(Math.max(...row.map(m=>m.box[1]))<Math.min(...row.map(m=>m.box[3])),'expected a horizontal row');
  }
  const boxes=marks.map(m=>m.box),[l,t,r,b]=extent(boxes);
  const [u,v,p,q]=extent(target.map(m=>m.box));
  const dx=Math.round((u+p-l-r)/2),dy=Math.round((v+q-t-b)/2);
  const border=8;
  const region=[l-border,t-border,r+border,b+border];
  const shift=([x,y,a,z])=>[x+dx,y+dy,a+dx,z+dy];
  const dest=shift(region);
  need(holds(cfg.zones[from].box,region)&&holds(cfg.zones[to].box,dest)&&holds([0,0,width,height],region),'insufficient room for reference patch');
  need(editable.some(win=>holds(win,dest))&&editable.every(win=>apart(win,region)),'reference or destination intersects forbidden region');
  need(previous.every(m=>holds(dest,m.box))&&target.every(m=>holds(dest,m.box)),'template misses old or proposed objects');
  for(const m of source.roles){
    if(!marks.includes(m))need(apart(m.box,region),'unrelated source object');
    if(!previous.includes(m))need(apart(m.box,dest),'would obscure another object');
  }
  const cuts=[l-border];
  for(let i=1;i<n;i++){
    const a=boxes[i-1][2],z=boxes[i][0];
    need(z-a>=4,'not a separated horizontal row');
    cuts.push(Math.floor((a+z)/2));
  }
  cuts.push(r+border);
  return marks.map((m,i)=>{
    const src=[cuts[i],region[1],cuts[i+1],region[3]];
    return {id:'copy-'+i,asset:'approved',src,dst:shift(src),role,from,to,sourceMark:m.box,targetMark:shift(m.box)};
  });
}
function documentSVG(w,h,imgs,layers){
  const attrs=' width="'+w+'" height="'+h+'"';
  const ids=[...new Set(['approved',...layers.map(m=>m.asset)])];
  const out=['<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'+attrs+' viewBox="0 0 '+w+' '+h+'">',
    '<desc>Windowed raster references. Only placement layers are editable.</desc>','<defs>'];
  for(const k of ids)out.push('<image id="'+k+'"'+attrs+' xlink:href="data:image/png;base64,'+imgs[k].toString('base64')+'"/>');
  for(const m of layers){
    const [x,y,r,b]=m.dst;
    out.push('<clipPath id="clip-'+m.id+'" clipPathUnits="userSpaceOnUse"><rect x="'+x+'" y="'+y+'" width="'+(r-x)+'" height="'+(b-y)+'"/></clipPath>');
  }
  out.push('</defs>','<use id="protected-background" xlink:href="#approved"/>');
  for(const m of layers)out.push('<g id="'+m.id+'" clip-path="url(#clip-'+m.id+')"><use xlink:href="#'+m.asset+'" x="'+(m.dst[0]-m.src[0])+'" y="'+(m.dst[1]-m.src[1])+'"/></g>');
  out.push('</svg>');
  return Buffer.from(out.join('\n'));
}
async function raw(png,w,h){
  const {data,info}=await sharp(png).ensureAlpha().raw().toBuffer({resolveWithObject:true});
  need(info.width===w&&info.height===h&&info.channels===4,'unexpected renderer size');
  return data;
}
async function compare(cfg,imgs,layers,png){
  const [w,h]=cfg.size;
  const [a,b,c]=await Promise.all([imgs.approved,imgs.returned,png].map(p=>raw(p,w,h)));
  let outside=0,insideCount=0,drift=0,incorrect=0;
  const changed=layers.map(()=>0),count=layers.map(()=>0);
  const idx=new Uint16Array(w*h);
  for(const [i,m]of layers.entries()){
    const [x,y,r,s]=m.dst;
    for(let j=y;j<s;j++)idx.fill(i+1,j*w+x,j*w+r);
  }
  const permitted=new Uint8Array(w*h);
  for(const [x,y,r,s] of cfg.editable)for(let j=y;j<s;j++)permitted.fill(1,j*w+x,j*w+r);
  for(let k=0;k<w*h;k++){
    const off=k*4,num=idx[k]-1,base=a.readUInt32BE(off),seen=c.readUInt32BE(off);
    let expected=base;
    if(num>=0){
      const m=layers[num],ref=m.asset==='approved'?a:b;
      const src=off+4*(m.src[0]-m.dst[0]+w*(m.src[1]-m.dst[1]));
      expected=ref.readUInt32BE(src);count[num]++;
      if(seen!==base)changed[num]++;
    }
    if(expected!==seen)incorrect++;
    if(!permitted[k]){
      if(base!==seen)outside++;
      if(base!==b.readUInt32BE(off))drift++;
    }else if(base!==seen)insideCount++;
  }
  need(!outside&&!incorrect&&insideCount>0&&changed.every(n=>n>0),'render differs from declared sources, has drift or an empty edit');
  return {rawOutside:drift,finalOutside:outside,finalInside:insideCount,incorrect,changed,count};
}
async function main(){
  const [cmd,plan,approved,returned,out,...recipe]=process.argv.slice(2);
  need(out&&['build','check'].includes(cmd),'node layers.js build|check PLAN BASE.png MODEL.png DIR [ROLE FROM_ZONE TO_ZONE]');
  const paths=[plan,approved,returned];
  const original=paths.map(f=>read(f)),hashes=original.map(sha);
  const cfg=JSON.parse(original[0].toString('utf8').replace(/^\uFEFF/,''));
  need(hashes[1]!==hashes[2],'identical model and source');
  const model=measure(plan,returned,approved);
  need(model.issues.every(v=>v[0]==='protected_pixels_changed'),'fix missing roles, counts or visible edits before using windows');
  const source=measure(plan,approved,approved,true);
  const layers=place(cfg,source,model,recipe);
  if(!recipe.length){
    for(const item of [...source.roles,...model.roles])for(const m of layers){
      need(apart(item.box,m.dst)||holds(m.dst,item.box),'window cuts across a detected object');
    }
  }
  const imgs={approved:original[1],returned:original[2]};
  const svg=documentSVG(...cfg.size,imgs,layers);
  const result=await sharp(svg,{density:72,unlimited:false}).png().toBuffer();
  const pixels=await compare(cfg,imgs,layers,result);
  need(pixels.rawOutside===model.protected.changed,'raw drift measurements disagree');
  const files={'layers.svg':svg,'preview.png':result,'plan.json':json(cfg),'model-check.json':json(model)};
  if(cmd==='build')fs.mkdirSync(out);
  function publish(name,data){
    const dst=path.join(out,name);
    if(cmd==='build')fs.writeFileSync(dst,data,{flag:'wx'});
    need(read(dst).equals(data),'output changed: '+name);
  }
  for(const [name,data] of Object.entries(files))publish(name,data);
  const final=measure(plan,path.join(out,'preview.png'),approved);
  need(!final.issues.length&&final.protected.changed_inside===pixels.finalInside,'preview failed count or protection checks');
  const inventory=final.roles.map(({zone,role,box},i)=>{
    const hits=layers.filter(m=>!apart(m.dst,box));
    need(hits.length===0||(hits.length===1&&holds(hits[0].dst,box)),'object crosses a window edge');
    const layer=hits[0],asset=layer?layer.asset:'approved';
    const delta=layer?[layer.src[0]-layer.dst[0],layer.src[1]-layer.dst[1]]:[0,0];
    const src=box.map((n,j)=>n+delta[j%2]);
    const ref=asset==='approved'?source:model;
    const match=ref.roles.find(m=>m.role===role&&m.box.every((n,j)=>n===src[j]));
    need(match,'cannot map rendered marker back to one source');
    return {id:'mark-'+(i+1),zone,role,box,sourceBox:src,sourceZone:match.zone,asset,
            layer:layer?layer.id:'protected-background',colour:cfg.colours[role]};
  });
  let geometry;
  if(recipe.length){
    const [role,from,to]=recipe;
    const rows=(doc,zone)=>doc.roles.filter(x=>x.role===role&&x.zone===zone);
    geometry={source:describe(rows(source,from)),returned:describe(rows(model,to)),final:describe(rows(final,to))};
    need(JSON.stringify(geometry.source)===JSON.stringify(geometry.final),'sizes or gaps differ after rendering');
    for(const m of layers)need(rows(final,to).some(v=>JSON.stringify(v.box)===JSON.stringify(m.targetMark)),'translated box mismatch');
  }
  need(paths.every((f,i)=>sha(read(f))===hashes[i]),'input changed during run');
  const record={mode:recipe.length?'reference-transfer':'model-windows',status:'CHECKS_ONLY',
    input:{plan:hashes[0],approved:hashes[1],returned:hashes[2]},recipe,layers,inventory,pixels,geometry,
    files:Object.fromEntries(Object.entries(files).map(([k,v])=>[k,sha(v)])),rawStatus:model.status,
    final,renderer:{sharp:sharp.versions.sharp,librsvg:sharp.versions.rsvg},
    limits:'Raster layers only. Review source identity, blank margins, text, connectors, scientific meaning, permission and model logs.'};
  publish('map.json',json(record));
  console.log(JSON.stringify({mode:record.mode,rawStatus:model.status,status:record.status,pixels,geometry}));
}
main().catch(e=>{console.error('STOP: '+e.message);process.exitCode=1});
