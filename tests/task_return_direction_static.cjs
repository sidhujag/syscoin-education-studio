// Isolated literal compact Task exit, no app, task data, navigation or actions.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {before,after,test}=require('node:test'),{chromium,webkit}=require('playwright-core');
const portal=path.resolve(__dirname,'../portal'),read=name=>fs.readFileSync(path.join(portal,name),'utf8');
const source=read('index.html'),head=source.slice(source.indexOf('<div class="chat-head">'),source.indexOf('<div id="chat-body">'));
const css=read('style.css'),W=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const [width,height,task,compact] of [[320,240,true,true],[1180,180,true,true],[1180,760,true,false],[320,240,false,false]])for(const dir of ['ltr','rtl'])test('Task return direction '+[width,height,dir,task].join(' '),async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:'block',reducedMotion:'reduce'});
  t.after(()=>p.close());const requests=[];
  await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
  const shell='<dialog id="detail"'+(task?' data-team-task':'')+'>'+head+'<div id="chat-body"><section id="chat"><div id="messages">Fictional note.</div></section></div></dialog>';
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+' #close[data-suppress] b::before{visibility:hidden!important}</style>'+shell+'</html>');
  await p.evaluate(task=>{
    const el=id=>document.getElementById(id),d=el('detail'),b=el('close'),label=task?'Back to task':'Back to Team';
    el('person').textContent='Reader';
    el('sector').textContent='Fictional';
    el('rail-toggle').hidden=false;
    el('open-work').hidden=false;
    b.title=b.ariaLabel=label;b.firstElementChild.textContent=label;
    d.showModal();document.activeElement?.blur();
  },task);
  const close=p.locator('#close');
  await close.focus();
  const get=()=>close.evaluate(e=>{
    const q=e.querySelector('b'),r=e.getBoundingClientRect(),p=getComputedStyle(q,'::before'),b=q.getBoundingClientRect(),s=getComputedStyle(q);
    return {button:r.toJSON(),label:q.textContent,accessible:e.ariaLabel,title:e.title,b:b.toJSON(),text:getComputedStyle(e.firstElementChild).display,svg:getComputedStyle(e.querySelector('svg')).display,
      show:s.display,transform:p.transform,content:p.content,focus:e===document.activeElement&&e.matches(':focus-visible'),hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),full:r.left>=-.5&&r.right<=innerWidth+.5&&r.top>=-.5&&r.bottom<=innerHeight+.5};
  });
  const g=await get();let ink=null;
  assert.equal(g.accessible,task?'Back to task':'Back to Team');assert.equal(g.title,g.accessible);
  assert.ok(g.hit&&g.full&&g.focus,JSON.stringify(g));
  assert.equal(g.show!=='none',compact,JSON.stringify(g));
  if(compact){
    assert.ok(g.button.width>=44&&g.button.height>=44,JSON.stringify(g));
    assert.equal(g.label,'Task');assert.equal(g.text,'none');assert.equal(g.svg,'none');assert.equal(g.content,'""');
    const shot=()=>close.screenshot({animations:'disabled',scale:'css'});
    const on=await shot();await close.evaluate(e=>e.setAttribute('data-suppress',''));
    let off;try{off=await shot();assert.deepEqual(await get(),g)}finally{await close.evaluate(e=>e.removeAttribute('data-suppress'))}
    const restored=await shot();
    ink=await p.evaluate(async ({on,off,restored})=>{
      async function decode(bytes){
        const im=new Image();im.src='data:image/png;base64,'+btoa(bytes.map(b=>String.fromCharCode(b)).join(''));await im.decode();
        const c=document.createElement('canvas');c.width=im.naturalWidth;c.height=im.naturalHeight;
        const ctx=c.getContext('2d');ctx.drawImage(im,0,0);return {w:c.width,h:c.height,data:ctx.getImageData(0,0,c.width,c.height).data};
      }
      const [a,b,r]=await Promise.all([on,off,restored].map(decode));
      const delta=(u,v,i)=>Math.max(...[0,1,2].map(k=>Math.abs(u.data[i+k]-v.data[i+k])));
      const pixels=[];let restoreDelta=0,restoreCount=0;
      for(let i=0;i<a.data.length;i+=4){
        const d=delta(a,b,i),v=delta(a,r,i);
        if(d>20)pixels.push([i/4%a.w,Math.floor(i/4/a.w)]);
        if(v){restoreDelta=Math.max(restoreDelta,v);restoreCount++}
      }
      const xs=pixels.map(x=>x[0]),ys=pixels.map(x=>x[1]),top=Math.min(...ys),bottom=Math.max(...ys),mid=(top+bottom)/2;
      const mean=rows=>rows.reduce((n,x)=>n+x[0],0)/rows.length;
      const middle=mean(pixels.filter(x=>Math.abs(x[1]-mid)<=1)),tips=mean(pixels.filter(x=>x[1]===top||x[1]===bottom));
      return {count:pixels.length,w:Math.max(...xs)-Math.min(...xs)+1,h:bottom-top+1,apex:middle-tips,rows:Array.from({length:bottom-top+1},(_,i)=>pixels.filter(x=>x[1]===top+i).map(x=>x[0]-Math.min(...xs))),restoreDelta,restoreCount};
    },{on:[...on],off:[...off],restored:[...restored]});
    console.log('TASK_RETURN',JSON.stringify({width,height,task,dir,g,ink}));
    assert.ok(ink.count>=8&&ink.w>=3&&ink.h>=3&&ink.restoreDelta<=2&&ink.restoreCount<=3,JSON.stringify(ink));
    assert.ok(dir==='ltr'?ink.apex<-.5:ink.apex>.5,'native chevron points to logical back side '+JSON.stringify(ink));
  }else{
    console.log('TASK_RETURN',JSON.stringify({width,height,task,dir,g,ink}));
    if(task){assert.equal(g.text,'block');assert.equal(g.svg,'none');}
    else assert.notEqual(g.svg,'none');
  }
  assert.deepEqual(requests,[]);
});
