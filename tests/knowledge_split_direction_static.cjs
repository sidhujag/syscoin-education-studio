// Native geometry of the literal Knowledge split shell with inert fictional
// content. No app, actual records, source requests, or control activation.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {before,after,test}=require('node:test'),{chromium,webkit}=require('playwright-core');
const portal=path.resolve(__dirname,'../portal'),read=name=>fs.readFileSync(path.join(portal,name),'utf8');
const markup=read('index.html').match(/<dialog id="knowledge"[\s\S]*?<\/dialog>/)[0];
const css=read('style.css')+'\n'+read('knowledge.css');
const W=process.env.STUDIO_STATIC_WEBKIT==='1';
let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,700,900,1180])for(const dir of ['ltr','rtl'])for(const selected of (width<900?[true,false]:[true]))test('Knowledge split '+width+' '+dir+' '+(selected?'selected':'browse'),async t=>{
  const p=await browser.newPage({viewport:{width,height:560},deviceScaleFactor:1,offline:true,serviceWorkers:'block',reducedMotion:'reduce'});
  t.after(()=>p.close());const requests=[];
  await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
  await p.evaluate(selected=>{
    const d=document.querySelector('#knowledge');
    d.classList.toggle('kb-selected',selected);
    d.querySelector('#knowledge-list').innerHTML='<article class="kb-entry"><button type="button" class="kb-card"><strong>Fictional reading</strong><span class="kb-summary">An invented note.</span></button></article>';
    d.querySelector('#knowledge-detail').innerHTML='<h3>Fictional title</h3><p class="kb-text">An invented paragraph.</p>';
    d.showModal();document.activeElement?.blur();
  },selected);
  const m=await p.evaluate(()=>{
    const box=e=>e.getBoundingClientRect().toJSON();
    const d=document.querySelector('#knowledge'),body=d.querySelector('.kb-body'),list=d.querySelector('.kb-browser'),detail=d.querySelector('#knowledge-detail'),s=getComputedStyle(list);
    return {dialog:box(d),body:box(body),list:box(list),detail:box(detail),listDisplay:s.display,detailDisplay:getComputedStyle(detail).display,left:s.borderLeftWidth,right:s.borderRightWidth,line:getComputedStyle(d).getPropertyValue('--line').trim(),listContent:[list.clientWidth,list.clientHeight,list.scrollWidth,list.scrollHeight],detailContent:[detail.clientWidth,detail.clientHeight,detail.scrollWidth,detail.scrollHeight]};
  });
  let pixels=null;
  if(selected&&width>=900){
    const shot=await p.screenshot({animations:'disabled',scale:'css'});
    pixels=await p.evaluate(async({bytes,m,dir})=>{
      const im=new Image();im.src='data:image/png;base64,'+btoa(bytes.map(b=>String.fromCharCode(b)).join(''));await im.decode();
      const c=document.createElement('canvas');c.width=im.naturalWidth;c.height=im.naturalHeight;
      const ctx=c.getContext('2d');ctx.drawImage(im,0,0);
      const list=m.list,detail=m.detail;
      const inner=dir==='ltr'?list.right:list.left,outer=dir==='ltr'?list.left:list.right;
      const y=Math.floor(list.y+list.height*.7);
      const pipe=x=>Array.from({length:9},(_,i)=>Math.floor(x)-4+i).map(x=>{
        const data=ctx.getImageData(x,y-10,1,21).data;
        const mid=Array.from(data.slice(40,43));
        const line=Array.from({length:21},(_,i)=>data[i*4]===41&&data[i*4+1]===54&&data[i*4+2]===50).filter(Boolean).length;
        return {x,mid,line};
      });
      return {inner,outer,y,innerPixels:pipe(inner),outerPixels:pipe(outer)};
    },{bytes:[...shot],m,dir});
  }
  console.log('SEAM',JSON.stringify({width,dir,selected,m,pixels}));
  assert.deepEqual(requests,[]);
  if(width<900){
    assert.equal(selected?m.listDisplay:m.detailDisplay,'none');
    const visible=selected?m.detail:m.list;
    assert.ok(Math.abs(visible.left-m.body.left)<.1&&Math.abs(visible.right-m.body.right)<.1);
    if(!selected)assert.deepEqual([m.left,m.right],['0px','0px']);
    return;
  }
  assert.equal(m.listDisplay,'flex');assert.equal(m.detailDisplay,'block');
  assert.ok(Math.abs((dir==='ltr'?m.list.right-m.detail.left:m.list.left-m.detail.right))<.1,'pane adjacency');
  assert.ok(Math.abs(m.list.width/m.body.width-.41)<.002,'unchanged pane ratio');
  assert.equal(m.line,'#293632');
  const seam=pixels.innerPixels.filter(x=>x.line===21&&Math.abs(x.x-pixels.inner)<=1.5);
  const edge=pixels.outerPixels.filter(x=>x.line===21&&Math.abs(x.x-pixels.outer)<=1.5);
  assert.ok(seam.length>=1&&!edge.length,'painted separator on adjacent inner edge, not outer: '+JSON.stringify(pixels));
  assert.deepEqual([m.left,m.right],dir==='ltr'?['0px','1px']:['1px','0px']);
});
