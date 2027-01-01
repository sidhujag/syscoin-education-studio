// Neutral detached card marker only: no application, actual state, or activation.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {before,after,test}=require('node:test'),{chromium,webkit}=require('playwright-core');
const css=['style','apps'].map(n=>fs.readFileSync(path.join(__dirname,'../portal',n+'.css'),'utf8')).join('\n');
let browser;const W=process.env.STUDIO_STATIC_WEBKIT==='1';
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [240,480])for(const scale of [1,2,3])for(const dir of ['ltr','rtl'])
test('Detached marker spacing '+[width,scale,dir].join(' '),async t=>{
 const p=await browser.newPage({viewport:{width,height:300},offline:true,serviceWorkers:'block',reducedMotion:'reduce'}),requests=[];
 await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
 await p.setContent('<!doctype html><html dir="'+dir+'"><style>'+css+' .ap-live[data-hide]::before{visibility:hidden}</style><div class="ap-card" style="max-width:100%"><div class="ap-card-head"><span class="ap-mark">F</span><div class="ap-copy"><strong>Fictional sample</strong><small>Example label</small></div><span class="ap-live">Live poll</span></div></div></html>');
 await p.evaluate(scale=>{const es=[...document.querySelectorAll('.ap-card,.ap-card *')],sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px');document.querySelector('.ap-live').scrollIntoView({block:'center',behavior:'instant'});},scale);
 const label=p.locator('.ap-live'),state=()=>label.evaluate(e=>{const q=new Range();q.selectNodeContents(e);return{box:e.getBoundingClientRect().toJSON(),text:q.getBoundingClientRect().toJSON(),raw:e.textContent,scroll:scrollY}}),initial=await state(),shot=()=>p.screenshot({scale:'css',animations:'disabled'});
 const on=await shot();await label.evaluate(e=>e.setAttribute('data-hide',''));let dotOff,blank;
 try{dotOff=await shot();await label.evaluate(e=>e.style.color='transparent');blank=await shot();assert.deepEqual(await state(),initial)}finally{await label.evaluate(e=>{e.style.color='';e.removeAttribute('data-hide')})}
 assert.deepEqual(await state(),initial);assert.equal(initial.raw,'Live poll');
 const paint=await p.evaluate(async({on,dotOff,blank})=>{
   const decode=async bytes=>{const im=new Image();im.src='data:image/png;base64,'+btoa(bytes.map(x=>String.fromCharCode(x)).join(''));await im.decode();const c=document.createElement('canvas');c.width=im.naturalWidth;c.height=im.naturalHeight;const ctx=c.getContext('2d');ctx.drawImage(im,0,0);return{w:c.width,h:c.height,data:ctx.getImageData(0,0,c.width,c.height).data}};
   const [a,b,c]=await Promise.all([on,dotOff,blank].map(decode));
   const diff=(a,b)=>{const pixels=[];for(let i=0;i<a.data.length;i+=4)if(Math.max(...[0,1,2].map(k=>Math.abs(a.data[i+k]-b.data[i+k])))>20)pixels.push([i/4%a.w,Math.floor(i/4/a.w)]);const xs=pixels.map(x=>x[0]),ys=pixels.map(x=>x[1]);return{count:pixels.length,left:Math.min(...xs),right:Math.max(...xs)+1,top:Math.min(...ys),bottom:Math.max(...ys)+1}};
   return{dot:diff(a,b),ink:diff(b,c)};
 },{on:[...on],dotOff:[...dotOff],blank:[...blank]});
 const {dot,ink}=paint,rtl=dir==='rtl',gap=rtl?dot.left-initial.text.right:initial.text.left-dot.right,paintGap=rtl?dot.left-ink.right:ink.left-dot.right;
 assert.ok(dot.count>=20&&ink.count>=30,JSON.stringify(paint));
 for(const bounds of [dot,ink])assert.ok(bounds.left>=initial.box.left-1&&bounds.right<=initial.box.right+1&&bounds.top>=initial.box.top-1&&bounds.bottom<=initial.box.bottom+1,JSON.stringify({bounds,initial}));
 assert.ok(gap>=5&&gap<=7,JSON.stringify({gap,paintGap,paint,initial}));assert.ok(paintGap>=4,JSON.stringify({gap,paintGap,paint,initial}));
 console.log('LIVE_MARKER_SPACING',JSON.stringify({width,scale,dir,gap,paintGap,dotPixels:dot.count,textPixels:ink.count}));
});
