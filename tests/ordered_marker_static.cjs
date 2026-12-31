// Offline fictional numeric list and native marker paint only. No app or data.
const {before,after,test}=require('node:test');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright-core');
const css=['style','apps'].map(f=>fs.readFileSync(path.join(__dirname,'../portal',f+'.css'),'utf8')).join('\n');
const values=Array.from({length:64},(_,i)=>String(i%10));
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const dir of ['ltr','rtl'])for(const scale of [1,2,4])for(const panelWidth of [320,568])test(`Native ordered marker ${dir} ${scale}x ${panelWidth}px`,async t=>{
  // The inset reader proves that the clipping edge is the reader, not the viewport.
  const inset=40,width=panelWidth+2*inset,height=scale===4?300:220;
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:'block'});t.after(()=>p.close());
  const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
  await p.emulateMedia({reducedMotion:'reduce'});
  await p.setContent(`<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}</style><body><div id="panel" dir="${dir}" class="ap-panel" style="height:100dvh;width:${panelWidth}px;margin-left:${inset}px"><header class="ap-top"><h2>Fictional numeric reading</h2></header><div class="ap-tabs"></div><section id="reader" class="ap-scroll"><div class="ap-content"><div class="ap-result" id="result"><p class="ap-answer">Fictional values in order</p><ol class="ap-items" id="ordered">${values.map((v,i)=>`<li${i===63?' id="last"':''}>${v}</li>`).join('')}</ol><ul class="ap-items" id="bullets"><li>Fictional bullet</li></ul><ul class="ap-records" id="records"><li>Fictional record</li></ul></div></div></section><div class="ap-bar"></div></div></body></html>`);
  if(scale!==1)await p.evaluate(scale=>{const nodes=[document.querySelector('#panel'),...document.querySelectorAll('#panel *')],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));nodes.forEach((n,i)=>n.style.setProperty('font-size',sizes[i]*scale+'px','important'));},scale);
  const list=p.locator('#ordered'),item=p.locator('#last');
  async function mask(reference){
    await list.evaluate((e,r)=>{if(r)e.style.paddingInlineStart='120px';else e.style.removeProperty('padding-inline-start');},reference);
    await item.evaluate(e=>e.scrollIntoView({block:'center',behavior:'instant'}));await p.waitForTimeout(60);
    const g=await item.evaluate(e=>{const r=e.getBoundingClientRect(),reader=e.closest('#reader'),b=reader.getBoundingClientRect();return {rect:r.toJSON(),font:parseFloat(getComputedStyle(e,'::marker').fontSize),left:b.left+reader.clientLeft,right:b.left+reader.clientLeft+reader.clientWidth,top:b.top+reader.clientTop,bottom:b.top+reader.clientTop+reader.clientHeight};});
    const stable=await item.boundingBox();assert.deepEqual(stable,{x:g.rect.x,y:g.rect.y,width:g.rect.width,height:g.rect.height});
    assert.ok(g.rect.top>=g.top-.5&&g.rect.bottom<=g.bottom+.5,'entire sampled row is visible vertically');
    const on=await p.screenshot({animations:'disabled',caret:'hide',scale:'css'});
    await item.evaluate(e=>e.style.listStyleType='none');await p.waitForTimeout(60);assert.deepEqual(await item.boundingBox(),stable);
    const off=await p.screenshot({animations:'disabled',caret:'hide',scale:'css'});await item.evaluate(e=>e.style.removeProperty('list-style-type'));
    // Outside markers live outside the li rect. Use the actual viewport raster,
    // subtract identical no-marker DOM, and align ink to the item text edge.
    const pixels=await p.evaluate(async({on,off,g,dir})=>{
      const decode=async bytes=>{const b=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:'image/png'})),c=new OffscreenCanvas(b.width,b.height),x=c.getContext('2d');x.drawImage(b,0,0);return {w:b.width,h:b.height,data:x.getImageData(0,0,b.width,b.height).data};};
      const a=await decode(on),b=await decode(off),r=g.rect,edge=dir==='rtl'?r.right:r.left,reach=3*g.font,l=dir==='rtl'?Math.floor(edge):Math.floor(edge-reach),h=dir==='rtl'?Math.ceil(edge+reach):Math.floor(edge),ink=[];let min=a.w,max=-1;
      for(let y=Math.max(0,Math.floor(r.top),Math.ceil(g.top));y<Math.min(a.h,Math.ceil(r.bottom),Math.floor(g.bottom));y++)for(let x=Math.max(0,l,Math.ceil(g.left));x<Math.min(a.w,h,Math.floor(g.right));x++){
        const i=(y*a.w+x)*4;if(a.data[i]===b.data[i]&&a.data[i+1]===b.data[i+1]&&a.data[i+2]===b.data[i+2])continue;min=Math.min(min,x);max=Math.max(max,x);ink.push([x-edge,y-r.top,a.data[i],a.data[i+1],a.data[i+2],b.data[i],b.data[i+1],b.data[i+2]]);
      }return {ink,min,max};
    },{on:[...on],off:[...off],g,dir});return {...g,...pixels};
  }
  const actual=await mask(false),ref=await mask(true);
  assert.ok(ref.ink.length>0&&ref.min>ref.left&&ref.max<ref.right-1,'full-padding native reference ink fits inside the reader clip');
  assert.equal(actual.font,ref.font);assert.equal(actual.rect.height,ref.rect.height);
  assert.equal(actual.ink.length,ref.ink.length,`marker 64 lost ${ref.ink.length-actual.ink.length} ink pixels`);
  assert.equal(actual.max-actual.min,ref.max-ref.min,'native marker width matches the full reference');
  const inkHeight=ink=>Math.max(...ink.map(p=>p[1]))-Math.min(...ink.map(p=>p[1]));
  assert.equal(inkHeight(actual.ink),inkHeight(ref.ink),'native marker height matches the full reference');
  assert.ok(actual.min>=actual.left&&actual.max<actual.right,'marker lies inside reader clip');
  await list.evaluate(e=>e.style.removeProperty('padding-inline-start'));
  const state=await p.evaluate(()=>({values:[...document.querySelectorAll('#ordered li')].map(e=>e.textContent),overflow:[...document.querySelectorAll('#panel,#reader,#result,#ordered')].map(e=>e.scrollWidth-e.clientWidth),bulletFont:parseFloat(getComputedStyle(document.querySelector('#bullets')).fontSize),controls:['#bullets','#records'].map(s=>{const c=getComputedStyle(document.querySelector(s));return [c.paddingLeft,c.paddingRight];})}));
  assert.deepEqual(state.values,values);assert.ok(state.overflow.every(n=>n<=1));
  const gutter=Math.max(16,state.bulletFont)+'px';
  assert.deepEqual(state.controls,[dir==='rtl'?['0px',gutter]:[gutter,'0px'],['0px','0px']],'unordered marker gutter follows logical start and record spacing is unchanged');assert.deepEqual(requests,[]);
});
