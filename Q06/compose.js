'use strict';
// Transfer whole model-rendered lines, without resampling, to approved white label blocks.
// For an explicit mixed-editing job ONLY. Never interpret this script as OCR or authorization.
const fs=require('node:fs'),p=require('node:path'),sharp=require('sharp');
const hash=b=>require('node:crypto').createHash('sha256').update(b).digest('hex');
const read=f=>fs.readFileSync(f),json=x=>Buffer.from(JSON.stringify(x,null,2)+'\n');
function need(v,msg){if(!v)throw Error(msg)}
function same(a,b){return JSON.stringify(a)===JSON.stringify(b)}
function strict(file){
 const run=require('node:child_process').spawnSync(process.env.PYTHON||'python',['-B','-X','utf8','-c',
  'import sys,json;from pathlib import Path;sys.path.insert(0,sys.argv[1]);from labels import read_plan;print(json.dumps(read_plan(Path(sys.argv[2])),allow_nan=False))',
  __dirname,file],{timeout:15000,encoding:'utf8'});
 need(run.status===0,'check Python and JSON keys: '+p.basename(file));
 return JSON.parse(run.stdout);
}
function fields(obj,s){need(obj&&typeof obj==='object'&&!Array.isArray(obj)&&same(Object.keys(obj).sort(),s.split(' ').sort()),'fields: '+s)}
const valid=s=>typeof s==='string'&&s.trim()&&s.length<1001&&!/[\p{C}]/u.test(s);
const within=([x,y],[l,t,r,b])=>x>=l&&x<r&&y>=t&&y<b;
const apart=([l,t,r,b],[x,y,u,v])=>l>=u||t>=v||r<=x||b<=y;
const inside=([l,t,r,b],[x,y,u,v],n=0)=>l>=x+n&&r<=u-n&&t>=y+n&&b<=v-n;
const shift=([l,t,r,b],x,y)=>[l+x,t+y,r+x,b+y];
const expand=([l,t,r,b],n)=>[l-n,t-n,r+n,b+n];
async function run(cmd,sheet,source,model,observations,layout,dir,...extra){
 need(['make','verify'].includes(cmd)&&dir&&!extra.length,'make|verify approved.json source.png returned.png observed.json placement.json DIRECTORY');
 const inputs=[sheet,source,model,observations,layout],sig=inputs.map(f=>hash(read(f)));
 const a=strict(sheet),o=strict(observations),c=strict(layout);
 fields(a,'size version rows');fields(o,'version complete observed sha256');fields(c,'original_sha256 permission groups');
 need(valid(a.version)&&a.version===o.version&&o.complete===true&&o.sha256===sig[2]&&c.original_sha256===sig[1]&&sig[1]!==sig[2],'check approval, version, provenance and independent readback');
 need(c.permission==='allow-model-lines-on-white'&&Array.isArray(c.groups)&&c.groups.length>0,'mixed editing must be authorized');
 need(Array.isArray(a.size)&&a.size.length===2&&a.size.every(n=>Number.isSafeInteger(n)&&n>0),'pixel dimensions');
 const [W,H]=a.size;need(W*H<=16000000,'use external inspection for large files');
 const canvas=[0,0,W,H];
 async function load(data){
  const im=sharp(data),m=await im.metadata();
  need(m.format==='png'&&m.width===W&&m.height===H&&m.channels===3&&m.depth==='uchar'&&!m.hasAlpha&&!m.hasProfile&&!m.orientation&&m.space==='srgb'&&(!m.pages||m.pages===1)&&!data.includes(Buffer.from('acTL')),'need same-size single plain 8-bit RGB PNG');
  return im.raw().toBuffer();
 }
 const src=await load(read(source)),returned=await load(read(model)),result=Buffer.from(src),mask=Buffer.alloc(W*H);
 const ixy=(x,y)=>3*(W*y+x);
 function box(b){need(Array.isArray(b)&&b.length===4&&b.every(Number.isSafeInteger)&&inside(b,canvas)&&b[2]-b[0]>=8&&b[3]-b[1]>=8,'check integer rectangle');return b}
 function scan(im,[l,t,r,b],label){
  let x0=W,y0=H,x1=0,y1=0,core=0;
  for(let y=t;y<b;y++)for(let x=l;x<r;x++){
   const i=ixy(x,y),lo=Math.min(im[i],im[i+1],im[i+2]),hi=Math.max(im[i],im[i+1],im[i+2]);
   need(hi-lo<=20,label+' contains color');
   if(Math.min(x-l,y-t,r-1-x,b-1-y)<2)need(lo>=245,label+' cut or nonwhite edge');
   if(hi<=128)core++;
   if(lo<=240){x0=Math.min(x0,x);y0=Math.min(y0,y);x1=Math.max(x1,x+1);y1=Math.max(y1,y+1)}
  }
  need(core>=4,label+' no dark type');
  return [x0,y0,x1,y1];
 }
 // A white edge can fall between the numeric part and its unit. Reject nearby
 // dark marks outside registered boxes. Do not grow any permitted target.
 function neighbours(image,area,registered,what){
  const [l,t,r,b]=area,limit=Math.max(48,Math.min(320,2*(b-t)));
  for(const dir of [-1,1])for(let d=0;d<limit;d++){
   const x=dir<0?l-1-d:r+d;
   if(x<0||x>=W||registered.some(q=>q!==area&&q[0]<=x&&x<q[2]&&q[1]<=t&&q[3]>=b))break;
   let dark=false,color=false;
   for(let y=t;y<b;y++){
    const i=ixy(x,y),lo=Math.min(image[i],image[i+1],image[i+2]),hi=Math.max(image[i],image[i+1],image[i+2]);
    if(hi-lo>28)color=true;
    if(hi<=180&&hi-lo<=20&&!registered.some(q=>within([x,y],q)))dark=true;
   }
   need(!dark,what+' nearby ink: check whole line, punctuation and units');
   if(color)break;
  }
 }
 function transfer(from,to,rect,dx,dy,write){
  let [l,t,r,b]=rect;
  for(let y=t;y<b;y++){
   const row=from.subarray(ixy(l,y),ixy(r,y)),start=ixy(l+dx,y+dy);
   if(write)row.copy(to,start);
   else need(row.equals(to.subarray(start,start+row.length)),'changed line pixels');
  }
 }
 const registered=new Map(),seen=new Set(),groups=[],lines=[],cuts=[];
 need(Array.isArray(a.rows)&&a.rows.length>0&&a.rows.length<=300&&Array.isArray(o.observed)&&o.observed.length===a.rows.length,'one readback per approved line');
 for(let row of a.rows){
  fields(row,'id text box source');
  need([row.id,row.text,row.source].every(valid)&&!registered.has(row.id),'missing or repeated row');
  box(row.box);registered.set(row.id,row);
 }
 for(let hit of o.observed){
  fields(hit,'text certain anchor');
  need(hit.certain===true&&valid(hit.text)&&Array.isArray(hit.anchor)&&hit.anchor.length===2&&hit.anchor.every(Number.isFinite),'uncertain or invalid readback');
 }
 const matched=new Set();
 for(let g of c.groups){
  fields(g,'ids box take align gap');
  const bounds=box(g.box),[l,t,r,b]=bounds;
  need(groups.every(q=>apart(q.box,bounds))&&['center','left','keep'].includes(g.align)&&Number.isSafeInteger(g.gap)&&g.gap>=0,'group overlap or alignment');
  need(Array.isArray(g.ids)&&g.ids.length>0&&Array.isArray(g.take)&&g.ids.length===g.take.length,'one donor box per row');
  const prior=scan(src,bounds,'source');
  // Preserve blank surroundings beyond the old and new line areas.
  const rim=[];
  for(let y=t;y<b;y++){
   mask.fill(1,y*W+l,y*W+r);
   for(const x of [l,r-1])rim.push(...src.subarray(ixy(x,y),ixy(x,y)+3));
  }
  for(let x=l;x<r;x++)for(const y of [t,b-1])rim.push(...src.subarray(ixy(x,y),ixy(x,y)+3));
  need(rim.every(x=>x>=248),'not plain white');
  const paper=rim.sort((a,b)=>a-b)[Math.floor(rim.length/2)];
  const [a0,b0,a1,b1]=expand(prior,2);
  for(let y=b0;y<b1;y++)result.fill(paper,ixy(a0,y),ixy(a1,y));
  let previous=null,oldDonor=null,prevRow=null;
  for(let j=0;j<g.ids.length;j++){
   const id=g.ids[j],row=registered.get(id),take=box(g.take[j]);
   need(row&&!seen.has(id)&&inside(row.box,bounds)&&(!prevRow||prevRow[3]<=row.box[1]),'check approved rows and line order');
   need(cuts.every(q=>apart(take,q))&&(!oldDonor||oldDonor[3]<=take[1]),'donor boxes repeated or out of order');
   need(!apart(take,row.box),'unrelated donor position');
   cuts.push(take);seen.add(id);oldDonor=take;prevRow=row.box;
   const ink=scan(returned,take,id),piece=expand(ink,2);
   need(inside(piece,take),'donor padding needed');
   const hits=o.observed.filter(v=>within(v.anchor,take));
   need(hits.length===1&&!matched.has(hits[0])&&hits[0].text===row.text&&within(hits[0].anchor,ink),id+' text or position mismatch');
   matched.add(hits[0]);
   const [x,y,u,v]=row.box;
   const dx=g.align==='keep'?0:g.align==='left'?x+5-ink[0]:Math.round((x+u-ink[0]-ink[2])/2);
   const dy=g.align==='keep'?0:Math.round((y+v-ink[1]-ink[3])/2);
   const target=shift(piece,dx,dy),dest=shift(ink,dx,dy);
   need(inside(target,row.box,1)&&inside(target,bounds,2),'line will not fit; do not shrink or crop');
   const clearance=previous?dest[1]-previous[3]:null;
   need(!previous||clearance>=g.gap,'line spacing below requirement');
   transfer(returned,result,piece,dx,dy,true);
   previous=dest;
   lines.push({id,approved:row.text,source:row.source,observed:hits[0].text,anchor:hits[0].anchor,ink,piece,dx,dy,dest,clearance});
  }
  let different=false;
  for(let y=t;y<b;y++)if(!src.subarray(ixy(l,y),ixy(r,y)).equals(result.subarray(ixy(l,y),ixy(r,y))))different=true;
  need(different,'unchanged block; do not include protected content');
  groups.push({box:bounds,prior,paper,ids:g.ids,align:g.align});
 }
 need(seen.size===registered.size&&matched.size===o.observed.length,'unassigned lines');
 const regions=groups.map(g=>g.box);
 for(let group of regions)neighbours(src,group,regions,'source');
 for(let rect of cuts)neighbours(returned,rect,cuts,'model');
 const png=await sharp(result,{raw:{width:W,height:H,channels:3}}).png().toBuffer();
 const decoded=await load(png);need(decoded.equals(result),'encoding drift');
 for(let line of lines)transfer(returned,decoded,line.piece,line.dx,line.dy,false);
 const stats={outside:0,rawOutside:0,rawInside:0,finalOutside:0,finalInside:0,rawPeakOutside:0};
 for(let k=0;k<mask.length;k++){
  const i=3*k;
  function dist(im){return Math.max(Math.abs(src[i]-im[i]),Math.abs(src[i+1]-im[i+1]),Math.abs(src[i+2]-im[i+2]))}
  const raw=dist(returned),end=dist(decoded);
  if(!mask[k]){stats.outside++;stats.rawPeakOutside=Math.max(stats.rawPeakOutside,raw)}
  if(raw)stats[mask[k]?'rawInside':'rawOutside']++;
  if(end)stats[mask[k]?'finalInside':'finalOutside']++;
 }
 need(!stats.finalOutside&&stats.finalInside>0&&inputs.every((f,i)=>hash(read(f))===sig[i]),'input changed or pixel leakage');
 const rec={version:a.version,status:'REVIEW_RENDER',scope:'Only approved windows. Inspect actual wording, relation, borders and remaining labels before delivery. Not OCR.',inputs:sig,groups,lines,stats,sha256:hash(png)};
 if(cmd==='make')fs.mkdirSync(dir);
 for(let [name,bytes] of [['figure.png',png],['evidence.json',json(rec)]]){
  let dst=p.join(dir,name);
  if(cmd==='make')fs.writeFileSync(dst,bytes,{flag:'wx'});
  need(read(dst).equals(bytes),'file differs '+name);
 }
 console.log(cmd,rec.status,stats,lines.map(z=>[z.id,z.dx,z.dy,z.clearance]));
}
run(...process.argv.slice(2)).catch(e=>{console.error('STOP:',e.message);process.exitCode=1});
