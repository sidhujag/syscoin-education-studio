// Detached exact workspace-stat labels, fictional counts and native accent paint.
// No application, current records, queries, actions or requests.
const {before,after,test}=require('node:test');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium,webkit}=require('playwright-core');
const root=path.resolve(__dirname,'../portal'),read=name=>fs.readFileSync(path.join(root,name),'utf8');
const css=read('style.css'),index=read('index.html');
const stats=index.match(/<div class="stats">[\s\S]*?<div><span id="working-label">Working now<\/span><strong id="working">–<\/strong><\/div>\s*<\/div>/)[0];
const W=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const [width,scale,panel,counts] of [[1180,1,'team',false],[751,1,'team',true],[750,1,'overview',false],[560,1,'activity',true],[320,3,'team',false],[480,2,'activity',false],[320,1,'overview',true]])for(const dir of ['ltr','rtl'])
test('Workspace stats accent '+[width,scale,panel,counts?'counts':'dash',dir].join(' '),async t=>{
 const p=await browser.newPage({viewport:{width,height:640},deviceScaleFactor:1,offline:true,serviceWorkers:'block',reducedMotion:'reduce'});
 t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
 const intro='<div class="intro"><div><div class="tag">Connecting</div><div class="row workspace-heading"><h1 id="heading">The team</h1></div></div>'+stats+'</div>';
 const shell='<main class="shell"><div id="workspace">'+intro+'<section id="team"'+(panel==='team'?'':' hidden')+'></section><section id="activity"'+(panel==='activity'?'':' hidden')+'></section></div></main>';
 await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+shell+'</html>');
 await p.evaluate(({scale,counts})=>{
   if(counts){document.querySelector('#members').textContent='12';document.querySelector('#working').textContent='3';}
   const nodes=[...document.querySelectorAll('.stats,.stats *')],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
   nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px');
 },{scale,counts});
 const g=await p.evaluate(dir=>{
   const box=e=>e.getBoundingClientRect().toJSON(),stats=document.querySelector('.stats'),area=box(stats);
   const inside=(a,b)=>a.left>=b.left-.6&&a.right<=b.right+.6;
   const overlap=(a,b)=>Math.min(a.right,b.right)>Math.max(a.left,b.left)+.6&&Math.min(a.bottom,b.bottom)>Math.max(a.top,b.top)+.6;
   const groups=[...stats.children].map(e=>{
     const b=box(e),s=getComputedStyle(e),rows=[...e.children].map(child=>{
       const n=child.firstChild,rect=box(child),letters=[],lines=new Map();
       for(let i=0;i<n.length;i++){
         const r=new Range();r.setStart(n,i);r.setEnd(n,i+1);const g=r.getBoundingClientRect().toJSON(),line=Math.round(g.top*4)/4;
         lines.set(line,(lines.get(line)||'')+n.data[i]);
         if(!/\s/.test(n.data[i]))letters.push(g);
       }
       return {text:child.textContent,rect,letters,inside:letters.every(g=>g.width>0&&g.height>0&&inside(g,rect)&&inside(g,area)),lines:[...lines.values()].map(s=>s.trim()).filter(Boolean)};
     });
     const inset=Math.min(...rows.map(r=>dir==='ltr'?r.rect.left-b.left:b.right-r.rect.right));
     return {box:b,left:s.borderLeftWidth,right:s.borderRightWidth,padLeft:s.paddingLeft,padRight:s.paddingRight,inset,rows};
   });
   const rows=groups.flatMap(x=>x.rows);
   return {area,groups,separate:rows.every((r,i)=>r.letters.every(g=>rows.slice(i+1).every(other=>other.letters.every(x=>!overlap(g,x))))),doc:document.documentElement.scrollWidth,viewport:innerWidth,hair:getComputedStyle(document.documentElement).getPropertyValue('--hair').trim()};
 },dir);
 const shot=await p.screenshot({animations:'disabled',scale:'css'});
 const pixels=await p.evaluate(async({bytes,g,dir})=>{
   const im=new Image();im.src='data:image/png;base64,'+btoa(bytes.map(b=>String.fromCharCode(b)).join(''));await im.decode();
   const c=document.createElement('canvas');c.width=im.naturalWidth;c.height=im.naturalHeight;const ctx=c.getContext('2d');ctx.drawImage(im,0,0);
   return g.groups.map(group=>{
     const b=group.box,start=dir==='ltr'?b.left:b.right,end=dir==='ltr'?b.right:b.left;
     const y=Math.floor(b.top+b.height/2),length=Math.min(21,Math.floor(b.height)-4),top=y-Math.floor(length/2);
     const sample=edge=>Array.from({length:9},(_,i)=>Math.floor(edge)-4+i).filter(x=>x>=0&&x<c.width).map(x=>{
       const a=ctx.getImageData(x,top,1,length).data;
       return {x,line:Array.from({length},(_,i)=>a[i*4]===44&&a[i*4+1]===68&&a[i*4+2]===60).filter(Boolean).length};
     });
     return {start,end,length,startPixels:sample(start),endPixels:sample(end)};
   });
 },{bytes:[...shot],g,dir});
 console.log('STAT_DIRECTION',JSON.stringify({width,scale,panel,counts,dir,g,pixels}));
 const rows=g.groups.flatMap(x=>x.rows);
 assert.deepEqual(rows.map(r=>r.text),['Members',counts?'12':'–','Working now',counts?'3':'–']);
 assert.ok(rows.every(r=>r.letters.length&&r.inside)&&g.separate&&g.doc<=g.viewport+1,JSON.stringify(g));
 assert.deepEqual(rows[0].lines,['Members']);assert.ok(rows[2].lines.every(l=>['Working now','Working','now'].includes(l)));
 assert.equal(g.hair,'#2c443c');
 const pad=width<=560&&panel!=='overview'?8:width<=750?10:Math.max(16,Math.min(width*.016,26));
 for(let i=0;i<g.groups.length;i++){
   const q=g.groups[i],v=pixels[i],line=(a,x)=>a.filter(z=>z.line===v.length&&Math.abs(z.x-x)<=1.5);
   assert.ok(v.length>=12&&line(v.startPixels,v.start).length>=1&&!line(v.endPixels,v.end).length,'actual painted accent belongs beside logical text start: '+JSON.stringify(v));
   assert.deepEqual([q.left,q.right],dir==='ltr'?['1px','0px']:['0px','1px']);
   assert.ok(Math.abs(parseFloat(dir==='ltr'?q.padLeft:q.padRight)-pad)<.1&&parseFloat(dir==='ltr'?q.padRight:q.padLeft)===0,JSON.stringify(q));
   assert.ok(Math.abs(q.inset-pad-1)<.6,'actual child allocation respects logical inset '+JSON.stringify(q));
 }
 assert.deepEqual(requests,[]);
});
