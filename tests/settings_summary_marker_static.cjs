// Native disclosure marker, preset open/closed, fictional label only.
// No actual settings, app data, navigation, activation or requests.
const {before,after,test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium,webkit}=require('playwright-core');
const css=fs.readFileSync(path.join(__dirname,'../portal/style.css'),'utf8'),rule='#settings>details.panel>summary:dir(rtl)::marker{font-size:min(1em,calc(var(--inset) * 1.5))}',old=css.replace('@media(max-width:470px){'+rule+'}','');
const W=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function sample(p,theme,w,scale,dir,open,ref){
 await p.setViewportSize({width:ref?w+180:w,height:480});
 // Keep the exact panel width and computed marker size in the wider
 // viewport so clipping can be separated from a change in native shape.
 const extra=ref?'summary::marker{font-size:'+ref.markerFont+'!important}':'';
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+theme+'\n'+extra+'</style><main class="shell" '+(ref?'style="width:'+ref.mainWidth+'px;max-width:none;padding-top:'+ref.mainPadding+';margin-left:'+ref.mainLeft+'px;margin-right:auto"':'')+'><section id="settings"><details class="panel" '+(open?'open':'')+' '+(ref?'style="--inset:'+ref.inset+'px"':'')+'><summary>Reference</summary><p>Fictional note</p></details></section></main><style id="mask"></style>');
 const g=await p.evaluate(async scale=>{
  const e=document.querySelector('summary'),r=x=>x.getBoundingClientRect(),s=getComputedStyle(e);
  e.style.fontSize=parseFloat(s.fontSize)*scale+'px';await document.fonts.ready;e.focus({preventScroll:true});await new Promise(ok=>requestAnimationFrame(ok));
  const box=r(e),glyphs=[];for(const m of e.textContent.matchAll(/\S/gu)){const q=new Range();q.setStart(e.firstChild,m.index);q.setEnd(e.firstChild,m.index+m[0].length);const x=q.getBoundingClientRect();glyphs.push({x:x.toJSON(),full:x.left>=box.left-.5&&x.right<=box.right+.5&&x.top>=box.top-.5&&x.bottom<=box.bottom+.5,hit:e.contains(document.elementFromPoint(x.x+x.width/2,x.y+x.height/2))});}
  return {box:box.toJSON(),mainWidth:r(document.querySelector('main')).width,mainPadding:getComputedStyle(document.querySelector('main')).paddingTop,mainLeft:r(document.querySelector('main')).left,inset:parseFloat(getComputedStyle(e).paddingLeft),markerFont:getComputedStyle(e,'::marker').fontSize,markerPosition:getComputedStyle(e).listStylePosition,font:getComputedStyle(e).fontSize,focus:e===document.activeElement&&e.matches(':focus-visible'),open:e.parentElement.open,glyphs,doc:document.documentElement.scrollWidth-innerWidth,text:e.textContent};
 },scale);
 const a=await p.screenshot({scale:'css'});await p.locator('#mask').evaluate(e=>e.textContent='summary::marker{color:transparent!important}');const b=await p.screenshot({scale:'css'});
 const mask=await p.evaluate(async({images,box})=>{
  async function decode(data){const im=new Image();im.src='data:image/png;base64,'+data;await im.decode();const c=document.createElement('canvas');c.width=im.width;c.height=im.height;const ctx=c.getContext('2d');ctx.drawImage(im,0,0);return ctx.getImageData(0,0,c.width,c.height);}
  const [a,b]=await Promise.all(images.map(decode));let n=0,out=0,x0=Infinity,y0=Infinity;const points=[];
  for(let y=0;y<a.height;y++)for(let x=0;x<a.width;x++){const i=4*(y*a.width+x);if(Math.max(...[0,1,2].map(k=>Math.abs(a.data[i+k]-b.data[i+k])))<=32)continue;n++;x0=Math.min(x0,x);y0=Math.min(y0,y);points.push([x,y]);if(x<Math.floor(box.left)||x>=Math.ceil(box.right)||y<Math.floor(box.top)||y>=Math.ceil(box.bottom))out++;}
  return {n,out,shape:points.map(([x,y])=>[x-x0,y-y0])};
 },{images:[a,b].map(x=>x.toString('base64')),box:g.box});
 return {g,mask};
}
const cases=[];for(const w of [320,390,640])for(const scale of [1,3])for(const dir of ['ltr','rtl'])for(const open of [false,true])cases.push([w,scale,dir,open]);for(const w of [420,470,471])for(const open of [false,true])cases.push([w,3,'rtl',open]);for(const [w,scale,dir,open] of cases)test('Native disclosure marker contained '+[w,scale,dir,open].join(' '),async t=>{
 const p=await browser.newPage({offline:true,serviceWorkers:'block',reducedMotion:'reduce'});t.after(()=>p.close());const requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});
 const result=await sample(p,css,w,scale,dir,open),ref=await sample(p,css,w,scale,dir,open,result.g);
 assert.equal(result.g.text,'Reference');assert.equal(result.g.open,open);assert.ok(result.g.focus&&result.g.doc<=1&&result.g.glyphs.every(x=>x.full&&x.hit));
 assert.equal(result.g.markerPosition,ref.g.markerPosition);assert.equal(result.g.markerFont,ref.g.markerFont);assert.ok(result.mask.n>0,'native marker visible');assert.equal(result.mask.out,0,'marker inside summary');// A fractional raster origin can move edge antialiasing by a pixel.
 const extent=m=>[1+Math.max(...m.shape.map(x=>x[0])),1+Math.max(...m.shape.map(x=>x[1]))];
 assert.ok(Math.abs(result.mask.n-ref.mask.n)<=Math.max(4,ref.mask.n*.04),'full native marker paint');
 assert.ok(extent(result.mask).every((n,i)=>Math.abs(n-extent(ref.mask)[i])<=1),'full native marker extent');
 if(scale===1||dir==='ltr'||w>470){const base=await sample(p,old,w,scale,dir,open);assert.deepEqual(result,base,'ordinary or unaffected layout unchanged');}
 assert.deepEqual(requests,[]);
});
