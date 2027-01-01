// Detached native caption paint over blank fictional media rectangles only.
// No source streams, application, network, playback, activation or data.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {before,after,test}=require('node:test'),{chromium,webkit}=require('playwright-core');
const read=n=>fs.readFileSync(path.join(__dirname,'../portal',n),'utf8'),style=read('style.css'),css=read('call-media.css');
const rule='/* A short presentation tile can be only 12px high. Keep its whole\n   ordinary caption inside the picture instead of clipping the label. */\n@container chat (max-width:540px) and (max-height:194px){\n  #detail:not(.keyboard) #call-visual:has(#call-presentation:not([hidden])) .call-preview::after{\n    bottom:0;left:0;padding:0;line-height:1\n  }\n}\n';
assert.equal(css.split(rule).length,2);const old=css.replace(rule,'');
const W=process.env.STUDIO_STATIC_WEBKIT==='1';let b;
before(async()=>b=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>b?.close());
const fixtures=[[240,118,1,'present'],[240,140,2,'present'],[240,180,3,'present'],[320,180,1,'present'],[390,190,3,'present'],[390,194,1,'present'],[390,195,1,'present'],[390,200,3,'present'],[390,240,2,'present'],[240,180,3,'pair'],[568,180,2,'present'],[1180,640,1,'present']];
for(const [width,height,scale,mode] of fixtures)for(const dir of ['ltr','rtl'])test('Blank preview caption '+[width,height,scale,mode,dir].join(' '),async t=>{
  const p=await b.newPage({viewport:{width,height},offline:true,serviceWorkers:'block'}),requests=[];await p.route('**/*',r=>{requests.push(r.request().url());return r.abort()});t.after(()=>p.close());
  const markup='<main id="detail" open><div id="chat-body"><div id="chat-main"><div id="call-bar" class="row live"><div id="call-media"><div id="call-visual"><div class="call-room"><canvas width="320" height="180"></canvas></div><div class="call-preview"><video width="320" height="180" muted></video></div><div id="call-presentation" '+(mode==='pair'?'hidden':'')+'><div style="height:100px">Fictional display</div></div></div></div></div></div></div></main>';
  async function show(theme,reference=false){
    await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+style+'\n'+theme+'\n#detail{position:relative;inset:auto;margin:0;width:100vw;height:100dvh;max-width:none;max-height:none;display:block;border:0;padding:0}#call-visual{background:#101b17}video{background:#111}'+(reference?'.call-preview video{height:40px!important;max-height:none!important;width:auto!important}':'')+'</style>'+markup+'<style id="mask"></style></html>');
    await p.evaluate(scale=>{const es=[...document.querySelectorAll('#detail,#detail *')],sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px');},scale);
    async function read(){return p.evaluate(()=>{const e=document.querySelector('.call-preview'),r=e.getBoundingClientRect(),s=getComputedStyle(e,'::after'),video=e.firstElementChild.getBoundingClientRect(),port=e.closest('#call-visual').getBoundingClientRect(),canvas=document.createElement('canvas').getContext('2d');canvas.font=s.font;const advances=[0,...['Y','Yo','You'].map(x=>canvas.measureText(x).width)],origin=r.x+parseFloat(s.left)+parseFloat(s.paddingLeft);
      return {r:r.toJSON(),video:video.toJSON(),port:port.toJSON(),scroll:[scrollX,scrollY,e.closest('#call-visual').scrollTop,e.closest('#call-bar').scrollTop],font:s.font,fontSize:s.fontSize,style:[s.bottom,s.left,s.padding,s.lineHeight,s.content],advances,origin};});}
    const g=await read(),A=await p.screenshot({animations:'disabled',caret:'hide',scale:'css'});await p.locator('#mask').evaluate(e=>e.textContent='.call-preview::after{color:transparent!important}');assert.deepEqual(await read(),g,'Pure text mask retains identical geometry, font and scroll');
    const B=await p.screenshot({animations:'disabled',caret:'hide',scale:'css'});
    const ink=await p.evaluate(async({A,B,g})=>{async function dec(s){const im=new Image();im.src='data:image/png;base64,'+s;await im.decode();const c=document.createElement('canvas');c.width=im.width;c.height=im.height;const x=c.getContext('2d');x.drawImage(im,0,0);return x.getImageData(0,0,c.width,c.height)}const a=await dec(A),b=await dec(B),counts=[0,0,0];let x0=Infinity,x1=-Infinity,y0=Infinity,y1=-Infinity,n=0,out=0;for(let y=0;y<a.height;y++)for(let x=0;x<a.width;x++){const i=(y*a.width+x)*4,d=Math.max(Math.abs(a.data[i]-b.data[i]),Math.abs(a.data[i+1]-b.data[i+1]),Math.abs(a.data[i+2]-b.data[i+2]));if(d<=32)continue;n++;x0=Math.min(x0,x);x1=Math.max(x1,x);y0=Math.min(y0,y);y1=Math.max(y1,y);if(x<Math.floor(g.r.left)||x>=Math.ceil(g.r.right)||y<Math.floor(g.r.top)||y>=Math.ceil(g.r.bottom))out++;const iGlyph=g.advances.slice(1).findIndex(edge=>x+.5<g.origin+edge);if(iGlyph>=0)counts[iGlyph]++;}
      return {n,out,counts,width:n?x1-x0+1:0,height:n?y1-y0+1:0};},{A:A.toString('base64'),B:B.toString('base64'),g});
    await p.locator('#mask').evaluate(e=>e.textContent='');assert.deepEqual(await read(),g);
    return {g,ink};
  }
  const base=await show(old),next=await show(css),ref=await show(old,true),target=width<=540&&height<=194&&mode==='present';
  console.log('CAPTION_INK',JSON.stringify({width,height,scale,mode,dir,target,base:base.ink,next:next.ink,ref:ref.ink,box:next.g.r,font:next.g.font}));
  for(const k of ['r','video','port','scroll'])assert.deepEqual(next.g[k],base.g[k],'Caption-only styling never changes blank frame or scroll');
  assert.equal(next.g.fontSize,base.g.fontSize);assert.equal(next.ink.out,0,'No caption ink beyond frame');
  assert.ok(ref.ink.counts.every(n=>n>0)&&ref.ink.width>10,'Adequate reference contains all three visible glyphs');
  assert.ok(next.ink.width>=ref.ink.width-1&&next.ink.height>=ref.ink.height-1&&next.ink.counts.every((n,i)=>n>=Math.max(1,Math.floor(ref.ink.counts[i]/2))),'All three visible caption glyphs retain their positive independent ink '+JSON.stringify({next:next.ink,ref:ref.ink}));
  if(target&&height<=185)assert.ok(base.ink.width<ref.ink.width-1||base.ink.counts.some(n=>n===0),'Known strict baseline clipping must be present');
  if(!target){assert.deepEqual(next.g.style,base.g.style);assert.deepEqual(next.ink,base.ink,'Ordinary caption raster unchanged');}
  assert.deepEqual(requests,[]);
});
