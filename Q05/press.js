'use strict';
// For mount.py drafts only. Move each placed item to front temporarily, then hide it.
// Any visible discrepancy in the first view is a cue to inspect overlapping artwork.
const fs=require('node:fs'),p=require('node:path'),sharp=require('sharp');
const hash=b=>require('node:crypto').createHash('sha256').update(b).digest('hex');
function need(ok,m){if(!ok)throw Error(m)}
function py(script,args,input){
 const s=require('node:child_process').spawnSync(process.env.PYTHON||'python',['-B','-X','utf8',p.join(__dirname,script),...args],{input,timeout:90000,maxBuffer:64*1024*1024});
 need(s.status===0,'review inputs: '+String(s.stderr).slice(-300));
 return JSON.parse(s.stdout);
}
function diff(a,b,w){
 need(a.length===b.length,'dimensions');
 let count=0,x0=w,y0=Infinity,x1=-1,y1=-1;
 for(let i=0;i<a.length;i+=4){
  if(Math.max(Math.abs(a[i]-b[i]),Math.abs(a[i+1]-b[i+1]),Math.abs(a[i+2]-b[i+2]),Math.abs(a[i+3]-b[i+3]))<3)continue;
  const x=(i/4)%w,y=Math.floor((i/4)/w);count++;
  x0=Math.min(x0,x);x1=Math.max(x1,x);y0=Math.min(y0,y);y1=Math.max(y1,y);
 }
 return {count,box:count?[x0,y0,x1+1,y1+1]:null}
}
async function run(plan,draft,output,...args){
 const opt=args[0]==='--quick'?args.shift():undefined;
 if(args[0]==='--make'){
  args.shift();
  need(!args.includes('--verify')&&!args.includes('--list')&&!fs.existsSync(output)&&!fs.existsSync(draft),'new output and draft directories required');
  const task=require('node:child_process').spawnSync(process.env.PYTHON||'python',['-B','-X','utf8',p.join(__dirname,'mount.py'),plan,draft,...args],{timeout:90000});
  need(task.status===0,'compose stopped: '+String(task.stderr).slice(-300));
 }else need(!args.length,'use [--quick] [--make [--base old] [--replace name]]');

 need(!opt||opt==='--quick','optional --quick for previews only');
 const receipt=py('mount.py',['--verify',plan,draft]);
 function read(n){
  const b=fs.readFileSync(p.join(draft,n));
  need(receipt.files[n]===hash(b),'stale '+n);
  return b;
 }
 const map=JSON.parse(read('mapping.json'));
 const proof={renderer:sharp.versions.rsvg,panels:{},alerts:[],quick:!!opt};
 fs.mkdirSync(output);
 for(let [name,scene] of Object.entries(map)){
  const svg=read(name+'.svg');
  const [op,parts]=opt?['',[]]:py('fragments.py',[],svg);
  const reassemble=(k,front=false)=>Buffer.from(op+parts.filter(r=>r[0]!==k).map(r=>r[1]).join('')+(front?parts.find(r=>r[0]===k)[1]:'')+'</svg>');
  const renders=[];
  for(let scale of [1,2]){
   const img=b=>sharp(b,{density:72*scale,limitInputPixels:16000000}).ensureAlpha().toColourspace('srgb');
   const png=await img(svg).png().toBuffer(),dst=name+'@'+scale+'x.png';
   fs.writeFileSync(p.join(output,dst),png,{flag:'wx'});
   const {data:ref,info:{width:w,height:h,channels:c}}=await img(fs.readFileSync(p.join(output,dst))).raw().toBuffer({resolveWithObject:true});
   need(c===4&&ref.length===4*w*h,'render readback');
   const row={file:dst,width:w,height:h,sha256:hash(png),layers:{}};
   renders.push(row);
   if(opt||scale!==1)continue;
   need((await img(reassemble(false)).raw().toBuffer()).equals(ref),'isolation changed render');
   for(const id of [...Object.keys(scene.instances),...Object.keys(scene.edges)]){
    const visible=diff(ref,await img(reassemble(id)).raw().toBuffer(),w);
    const overlap=diff(ref,await img(reassemble(id,true)).raw().toBuffer(),w);
    const edge=visible.box&&visible.box.some((a,i)=>a===[0,0,w,h][i]);
    row.layers[id]={visible,overlap,edge};
    if(!visible.count||overlap.count||edge)proof.alerts.push([name,id,!visible.count?'no contrast':edge?'border':'overlap']);
   }
  }
  proof.panels[name]=renders;
 }
 proof.status=opt?'PREVIEW_ONLY':proof.alerts.length?'REVIEW':'CHECKS_ONLY';
 fs.writeFileSync(p.join(output,'proof.json'),JSON.stringify(proof,null,2),{flag:'wx'});
 console.log(proof.status,Object.keys(proof.panels).length,'panels',proof.alerts);
 if(proof.alerts.length)process.exitCode=2;
}
run(...process.argv.slice(2)).catch(e=>{console.error(e.message);process.exitCode=1});
