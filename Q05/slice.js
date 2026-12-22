'use strict';
// Only for approved boundaries on isolated transparent PNGs. Never guess a grid.
const fs=require('node:fs'),path=require('node:path'),sharp=require('sharp');
const hash=b=>require('node:crypto').createHash('sha256').update(b).digest('hex');
function need(v,m){if(!v)throw Error(m)}
async function run(file,plan,output){
 const raw=fs.readFileSync(file),im=sharp(raw),meta=await im.metadata();
 need(meta.format==='png'&&meta.hasAlpha&&!meta.hasProfile&&!meta.orientation&&(!meta.pages||meta.pages===1)&&meta.depth==='uchar'&&meta.space==='srgb','need a plain single transparent PNG');
 const layout=JSON.parse(fs.readFileSync(plan,'utf8').replace(/^\uFEFF/,'')),{width:w,height:h}=meta;
 need(Array.isArray(layout)&&layout.length>0&&layout.length<=60,'array of [id,x,y,width,height]');
 const records=[],results=[];
 for(const row of layout){
  need(Array.isArray(row)&&row.length===5,'box');
  const [id,x,y,a,b]=row;
  need(typeof id==='string'&&/^[A-Za-z][\w-]{0,50}$/.test(id)&&!records.some(r=>r.id.toLowerCase()===id.toLowerCase()),'name');
  need([x,y,a,b].every(Number.isInteger)&&a>8&&b>8&&x>=0&&y>=0&&x+a<=w&&y+b<=h,'outside sheet');
  for(let {box:[l,t,c,d]} of records)need(x+a<=l||l+c<=x||y+b<=t||t+d<=y,'overlapping crops');
  const tile=im.clone().extract({left:x,top:y,width:a,height:b});
  const px=await tile.clone().raw().toBuffer();
  let border=0,solid=0;
  for(let j=0;j<b;j++)for(let i=0;i<a;i++){
   const alpha=px[4*(j*a+i)+3];
   if(alpha>127)solid++;
   if(Math.min(i,j,a-1-i,b-1-j)<2)border=Math.max(border,alpha);
  }
  need(solid>0&&border<16,id+' empty or material crosses cut; inspect at full size');
  const data=await tile.png().toBuffer();
  need((await sharp(data).raw().toBuffer()).equals(px),'crop readback');
  records.push({id,box:[x,y,a,b],file:id+'.png',sha256:hash(data),borderMaxAlpha:border,solid});
  results.push(data);
 }
 fs.mkdirSync(output);
 for(const [i,r] of records.entries())fs.writeFileSync(path.join(output,r.file),results[i],{flag:'wx'});
 const inventory={source:path.basename(file),sha256:hash(raw),size:[w,h],records};
 fs.writeFileSync(path.join(output,'cuts.json'),JSON.stringify(inventory,null,2),{flag:'wx'});
 console.log(JSON.stringify(inventory));
}
run(...process.argv.slice(2)).catch(e=>{console.error(e.message);process.exitCode=1})
