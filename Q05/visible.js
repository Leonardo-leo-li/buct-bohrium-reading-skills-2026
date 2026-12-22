'use strict';
// Read-only paired rendering for approved static geometry, at two scales.
const fs=require('node:fs'), path=require('node:path'), sharp=require('sharp');
const {spawnSync}=require('node:child_process'), {createHash}=require('node:crypto');
const digest=b=>createHash('sha256').update(b).digest('hex');
function need(value,why){if(!value)throw Error(why)}
function samples(folder,file,elements){
 const p=path.join(folder,file);
 need(!fs.lstatSync(p).isSymbolicLink() && fs.statSync(p).isFile(),'require regular file');
 const bytes=fs.readFileSync(p);
 const proc=spawnSync(process.env.PYTHON||'python',['-B','-X','utf8',path.join(__dirname,'samples.py')],{
    input:JSON.stringify({svg:bytes.toString('base64'),elements}),encoding:'utf8',timeout:30000,maxBuffer:48000000});
 need(proc.status===0,'probe '+file+' '+String(proc.stderr).trim().split('\n').pop());
 return {sha256:digest(bytes),original:bytes,xml:JSON.parse(proc.stdout).map(x=>Buffer.from(x,'base64'))};
}
async function render(buf,k){
 const {data,info}=await sharp(buf,{density:72*k,limitInputPixels:16000000}).ensureAlpha().raw().toBuffer({resolveWithObject:true});
 need(info.channels===4,'RGB only');
 for(let i=3;i<data.length;i+=4)need(data[i]===255,'require opaque canvas');
 return {w:info.width,h:info.height,data};
}
async function diff(full,part,k){
 const a=full.data,other=await render(part,k),b=other.data;
 need(other.w===full.w&&other.h===full.h,'image size changed');
 const v=new Uint8Array(a.length/4);
 for(let i=0;i<a.length;i+=4)
  v[i/4]=Math.max(Math.abs(a[i]-b[i]),Math.abs(a[i+1]-b[i+1]),Math.abs(a[i+2]-b[i+2]));
 return v;
}
function compare(r,a,w,k){
 let base=0,seen=0,both=0,ref=0,retained=0,common=0,biggest=0,box=null;
 const loss=new Uint8Array(r.length);
 for(let i=0;i<r.length;i++){
  if(r[i])base++; if(a[i])seen++; if(r[i]&&a[i])both++;
  ref+=r[i];retained+=Math.min(r[i],a[i]);common+=a[i];
  if(r[i]>=48&&a[i]*4<r[i]*3)loss[i]=1;
 }
 for(let i=0;i<loss.length;i++){
  if(!loss[i])continue;
  const stack=[i];loss[i]=0;
  let n=0,x0=w,y0=loss.length,x1=0,y1=0;
  while(stack.length){
   const p=stack.pop(),x=p%w,y=Math.floor(p/w);
   n++; x0=Math.min(x,x0);y0=Math.min(y,y0);x1=Math.max(x,x1);y1=Math.max(y,y1);
   for(const q of [x?p-1:-1,x<w-1?p+1:-1,p-w,p+w]){
    if(loss[q]){loss[q]=0;stack.push(q)}
   }
  }
  if(n>biggest){biggest=n;box=[x0,y0,x1+1,y1+1].map(x=>x/k)}
 }
 const ratio=base?seen/base:null,overlap=base?both/base:null,contrast=ref?retained/ref:null;
 const issues=[];
 if(!base)issues.push('reference not visible');
 else if(!seen)issues.push('not visible');
 else{
  if(overlap<.98||both/seen<.98)issues.push('check occupied area or placement');
  if(contrast<.98)issues.push('check contrast loss');
  if(biggest>=4*k*k)issues.push('check local obstruction');
 }
 return {referencePixels:base,visiblePixels:seen,ratio,overlap,contrast,largestLoss:biggest/(k*k),inspectBox:box,issues};
}
function fieldDiff(before,after,k){
 let changed=0,x0=before.w,y0=before.h,x1=0,y1=0,peak=0;
 for(let i=0;i<before.data.length;i+=4){
  const delta=Math.max(...[0,1,2].map(c=>Math.abs(before.data[i+c]-after.data[i+c])));
  if(!delta)continue;
  peak=Math.max(delta,peak);changed++;
  const x=i/4%before.w,y=Math.floor(i/4/before.w);
  x0=Math.min(x,x0);y0=Math.min(y,y0);x1=Math.max(x,x1);y1=Math.max(y,y1);
 }
 return {scale:k,changed,peak,box:changed?[x0,y0,x1+1,y1+1].map(x=>x/k):null};
}
async function run(map,approved,candidate,pin){
 need(path.resolve(approved)!==path.resolve(candidate),'use separate approved reference');
 const raw=fs.readFileSync(map),rows=JSON.parse(raw.toString('utf8').replace(/^\uFEFF/,''));
 need(Array.isArray(rows)&&rows.length,'expected nonempty asset map');
 const verifier=spawnSync(process.env.PYTHON||'python',['-B','-X','utf8',path.join(__dirname,'samples.py'),'map'],{input:raw,encoding:'utf8',timeout:10000});
 need(verifier.status===0,'check map format and duplicate JSON keys');
 const pinFile=path.join(approved,'asset_map.json');
 const local=fs.existsSync(pinFile)?digest(fs.readFileSync(pinFile)):null;
 if(pin&&local)need(pin===local,'conflicting approved map hashes');
 const locked=pin||local;
 if(locked)need(digest(raw)===locked,'map differs from approved inventory');
 const groups=new Map(),reports=[];
 for(const row of rows){
  need(/^[\w-]+\.svg$/.test(row.file)&&typeof row.id==='string'&&row.id&&row.role&&row.shape,'require file/id/role/shape');
  need(['panel','stage','id','role','shape'].every(k=>typeof row[k]==='string'&&row[k].trim())&&row.panel+'.svg'===row.file,'check panel/stage/id/role/shape');
  if(!groups.has(row.file))groups.set(row.file,[]);
  groups.get(row.file).push(row);
 }
 for(const [file,items] of groups){
  const b=samples(approved,file,items),a=samples(candidate,file,items);
  const checks=[],canvas=[];
  const [f,g]=[approved,candidate].map(dir=>fs.statSync(path.join(dir,file),{bigint:true}));
  need(f.dev!==g.dev||f.ino!==g.ino,'same underlying reference file');
  for(const k of [1,2]){
   const before=await render(b.original,k),after=await render(a.original,k);
   need(before.w===after.w&&before.h===after.h,'different canvas');
   canvas.push(fieldDiff(before,after,k));
   for(const [original,set] of [[before,b],[after,a]]){
    const base=await render(set.xml[0],k);
    need(base.w===original.w&&base.h===original.h&&original.data.equals(base.data),'normalization changed image');
   }
   for(const [i,{id,role,stage}] of items.entries()){
    const r=await diff(before,b.xml[i+1],k),v=await diff(after,a.xml[i+1],k);
    checks.push({id,role,stage,scale:k,...compare(r,v,before.w,k)});
   }
  }
  reports.push({file,reference:b.sha256,candidate:a.sha256,canvas,checks});
 }
 const alerts=reports.flatMap(p=>p.checks.filter(v=>v.issues.length).map(v=>({file:p.file,...v})));
 const drift=reports.filter(p=>p.canvas.some(c=>c.changed)).map(p=>p.file);
 const extra=fs.readdirSync(candidate).filter(s=>/\.svg$/i.test(s)&&!groups.has(s)).sort();
 return {unlisted:extra,status:alerts.length||drift.length||!locked||extra.length?'REVIEW':'NO_ALERT',inventoryPinned:Boolean(locked),
         scope:'Registered geometry plus full raster against approved final appearance. Verify wording, scientific meaning and unlisted files separately.',
         changedCanvases:drift,map:digest(raw),renderer:sharp.versions.rsvg,alerts,reports};
}
if(require.main===module){
 run(...process.argv.slice(2)).then(obj=>{console.log(JSON.stringify(obj)); if(obj.status!=='NO_ALERT')process.exitCode=2})
 .catch(err=>{console.error(String(err));process.exitCode=1})
}
module.exports={run};
