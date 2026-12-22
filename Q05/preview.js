'use strict';
// Regenerate the exact approved plan in memory; only render the validated bytes.
const fs=require('node:fs'),path=require('node:path'),sharp=require('sharp');
const {spawnSync}=require('node:child_process'),{createHash}=require('node:crypto');
const digest=b=>createHash('sha256').update(b).digest('hex');
function need(x,msg){if(!x)throw Error(msg)}
async function preview(plan,draft,output){
 const verify=spawnSync(process.env.PYTHON||'python',['-B','-X','utf8',path.join(__dirname,'series.py'),'--verify',plan,draft],{encoding:'utf8',timeout:60000});
 need(verify.status===0,'replay stopped; '+String(verify.stderr).slice(-280));
 const receipt=JSON.parse(verify.stdout), listed=Object.keys(receipt.files).filter(k=>k.endsWith('.svg')).sort();
 need(listed.length&&listed.every(k=>/^[A-Za-z0-9_-]+\.svg$/.test(k)),'check panel list');
 const actual=fs.readdirSync(draft).filter(n=>/\.svg$/i.test(n)).sort();
 need(JSON.stringify(actual)===JSON.stringify(listed),'missing or extra SVG in draft');
 const assets=[];
 need(!fs.existsSync(output),'choose fresh preview directory');
 fs.mkdirSync(output);
 for(const file of listed){
  const bytes=fs.readFileSync(path.join(draft,file));
  need(digest(bytes)===receipt.files[file],'stale draft: '+file);
  const renders=[];
  for(const scale of [1,2]){
   const {data,info}=await sharp(bytes,{density:72*scale,limitInputPixels:16000000}).png().toBuffer({resolveWithObject:true});
   const png=file.slice(0,-4)+'@'+scale+'x.png';
   const dest=path.join(output,png);
   fs.writeFileSync(dest,data,{flag:'wx'});
   const copy=fs.readFileSync(dest);
   const reread=await sharp(copy).metadata();
   need(copy.equals(data)&&reread.width===info.width&&reread.height===info.height,'PNG readback');
   renders.push({file:png,width:info.width,height:info.height,scale,sha256:digest(copy)});
  }
  assets.push({file,sha256:receipt.files[file],renders});
 }
 const report={assets,files:receipt.files,renderer:sharp.versions.rsvg,node:process.version,
   status:'PREVIEWS_ONLY',review:'Verify against the authorized source, model return and approved visual reference.'};
 fs.writeFileSync(path.join(output,'preview.json'),JSON.stringify(report,null,2),{flag:'wx'});
 console.log(report.status,assets.length,'panels',2*assets.length,'PNG');
}
preview(...process.argv.slice(2)).catch(e=>{console.error(String(e));process.exitCode=1});
