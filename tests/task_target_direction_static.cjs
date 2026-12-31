// Detached fictional highlighted task context and ordinary adjacent article.
// No application, actual task/post records, navigation, actions or requests.
const {before,after,test}=require('node:test'),fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium,webkit}=require('playwright-core');
const portal=path.resolve(__dirname,'../portal'),read=name=>fs.readFileSync(path.join(portal,name),'utf8');
const css=read('style.css'),source=read('worklog.js'),W=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
assert.ok(source.includes('node("article","task-update")')&&source.includes('post.classList.toggle("task-target",'),'literal passive task context producer');
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const article=(selected)=>'<article class="task-update'+(selected?' task-target':'')+'"><small>12:00</small><p class="task-copy">'+(selected?'Fictional context note.':'Another fictional note.')+'</p></article>';
for(const [width,height,scale] of [[320,240,1],[1180,760,1],[320,320,2],[568,240,2]])for(const team of [false,true])for(const dir of ['ltr','rtl'])
test('Task context logical highlight '+[width,height,scale,team?'team':'ordinary',dir].join(' '),async t=>{
 const p=await browser.newPage({viewport:{width,height},deviceScaleFactor:1,offline:true,serviceWorkers:'block',reducedMotion:'reduce'});
 t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
 const shell=team?'<dialog id="team-task"><div id="team-task-work"><section class="task-page">'+article(true)+'<div class="task-context">'+article(false)+'</div></section></div></dialog>':'<main class="shell"><div id="directory-work"><section class="task-page"><div class="task-context">'+article(true)+article(false)+'</div></section></div></main>';
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+shell+'</html>');
 await p.evaluate(({team,scale})=>{
   if(team){document.querySelector('#team-task').showModal();document.activeElement?.blur();}
   const nodes=[...document.querySelectorAll('.task-update,.task-update *')],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px');
 },{team,scale});
 const g=await p.evaluate(dir=>{
   const rect=e=>e.getBoundingClientRect().toJSON(),nodes=[...document.querySelectorAll('.task-update')],rows=nodes.map(e=>{
     const s=getComputedStyle(e),r=rect(e),children=[...e.children].map(c=>{
       const n=c.firstChild,b=rect(c),letters=[],lines=new Map();
       for(let i=0;i<n.length;i++){const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);const x=q.getBoundingClientRect().toJSON(),y=Math.round(x.top*4)/4;lines.set(y,(lines.get(y)||'')+n.data[i]);if(!/\s/.test(n.data[i]))letters.push(x);}
       return {text:c.textContent,rect:b,letters,lines:[...lines.values()].map(x=>x.trim()).filter(Boolean),inside:letters.every(x=>x.width>0&&x.height>0&&x.left>=b.left-.6&&x.right<=b.right+.6)};
     });
     const inset=Math.min(...children.map(c=>dir==='ltr'?c.rect.left-r.left:r.right-c.rect.right));
     return {target:e.classList.contains('task-target'),rect:r,left:s.borderLeftWidth,right:s.borderRightWidth,radii:[s.borderTopLeftRadius,s.borderTopRightRadius,s.borderBottomRightRadius,s.borderBottomLeftRadius],padding:[s.paddingLeft,s.paddingRight],background:s.backgroundColor,children,inset};
   });
   return {rows,doc:document.documentElement.scrollWidth,viewport:innerWidth,height:innerHeight,mint:getComputedStyle(document.documentElement).getPropertyValue('--mint').trim()};
 },dir);
 const shot=await p.screenshot({animations:'disabled',scale:'css'});
 const ink=await p.evaluate(async({bytes,g,dir})=>{
   const im=new Image();im.src='data:image/png;base64,'+btoa(bytes.map(b=>String.fromCharCode(b)).join(''));await im.decode();
   const c=document.createElement('canvas');c.width=im.naturalWidth;c.height=im.naturalHeight;const ctx=c.getContext('2d');ctx.drawImage(im,0,0);
   const b=g.rows[0].rect,start=dir==='ltr'?b.left:b.right,end=dir==='ltr'?b.right:b.left,y=Math.floor(b.top+b.height/2);
   const color=(x,y)=>Array.from(ctx.getImageData(x,y,1,1).data.slice(0,3));
   const mint=x=>x[0]===165&&x[1]===237&&x[2]===199;
   const sample=edge=>Array.from({length:13},(_,i)=>Math.floor(edge)-6+i).filter(x=>x>=0&&x<c.width).map(x=>({x,line:Array.from({length:21},(_,i)=>mint(color(x,y-10+i))).filter(Boolean).length}));
   const inward=(edge,sign)=>Math.floor(edge+sign*1.5);
   const sx=inward(start,dir==='ltr'?1:-1),ex=inward(end,dir==='ltr'?-1:1),top=Math.floor(b.top+2),bottom=Math.ceil(b.bottom-2)-1;
   return {start,end,y,startPixels:sample(start),endPixels:sample(end),corners:{sx,ex,top,bottom,startTop:color(sx,top),startBottom:color(sx,bottom),endTop:color(ex,top),endBottom:color(ex,bottom)}};
 },{bytes:[...shot],g,dir});
 console.log('TASK_TARGET',JSON.stringify({width,height,scale,team,dir,g,ink}));
 const [selected,other]=g.rows;
 assert.deepEqual(requests,[]);assert.ok(g.doc<=g.viewport+1);
 assert.deepEqual(selected.children.map(x=>x.text),['12:00','Fictional context note.']);
 assert.deepEqual(other.children.map(x=>x.text),['12:00','Another fictional note.']);
 assert.ok(g.rows.every(x=>x.children.every(c=>c.inside&&c.letters.length>0)),JSON.stringify(g));
 assert.ok(selected.rect.left>=-.5&&selected.rect.right<=width+.5&&selected.rect.top>=0&&selected.rect.bottom<=height,JSON.stringify(selected.rect));
 assert.equal(selected.background,'rgb(32, 61, 50)');assert.equal(g.mint,'#a5edc7');
 assert.deepEqual(other.radii,['0px','0px','0px','0px']);assert.deepEqual([other.left,other.right],['0px','0px']);
 const line=(a,x)=>a.filter(q=>q.line===21&&Math.abs(q.x-x)<=3.5);
 assert.ok(line(ink.startPixels,ink.start).length===3&&!line(ink.endPixels,ink.end).length,'painted 3px highlight stripe at logical start '+JSON.stringify(ink));
 assert.deepEqual([selected.left,selected.right],dir==='ltr'?['3px','0px']:['0px','3px']);
 assert.deepEqual(selected.radii,dir==='ltr'?['0px','8px','8px','0px']:['8px','0px','0px','8px']);
 const pad=team?16:10;assert.deepEqual(selected.padding,[pad+'px',pad+'px']);assert.ok(Math.abs(selected.inset-pad-3)<.6,'text inset inside stripe '+JSON.stringify(selected));
 assert.deepEqual(ink.corners.startTop,[165,237,199]);assert.deepEqual(ink.corners.startBottom,[165,237,199]);
 for(const corner of [ink.corners.endTop,ink.corners.endBottom]){assert.notDeepEqual(corner,[32,61,50]);assert.notDeepEqual(corner,[165,237,199]);}
});
