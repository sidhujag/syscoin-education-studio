// Detached fictional authored tally labels; no records, access, app or actions.
const {before,after,test}=require('node:test');
const {chromium,webkit}=require('playwright-core');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),{rasterChange,restoredRaster}=require('./support/static_raster.cjs');
const css=['style','knowledge'].map(f=>fs.readFileSync(path.join(__dirname,'../portal',f+'.css'),'utf8')).join('\n');
const W=process.env.STUDIO_STATIC_WEBKIT==='1';let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const samples=[
 {text:'123 checked · 456 used',dir:'ltr'},
 {text:'1 check · 2 reuses',dir:'ltr'},
 {text:'123 בדיקות · 456 שימושים',dir:'rtl'},
 {text:'123 فحص · 456 استخدام',dir:'rtl'}
];
for(const [width,scale] of [[240,3],[320,3],[520,2],[1180,1]])for(const outer of ['ltr','rtl'])for(const inline of [false,true])
test('Static tally '+[width,scale,outer,inline?'inline':'detail'].join(' '),async t=>{
 const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:'block',reducedMotion:'reduce'});t.after(()=>p.close());await p.route('**/*',r=>r.abort());
 await p.setContent('<!doctype html><html dir="'+outer+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><div id="knowledge" open class="kb-selected" style="position:static;display:block;width:100%;height:auto;overflow:visible"><section id="knowledge-detail"><div class="'+(inline?'kb-inline':'kb-evidence')+'"><div class="kb-tally"><span>Fictional sample</span><strong id="sample"></strong></div></div></section></div>');
 await p.evaluate(scale=>{const els=[...document.querySelectorAll('#knowledge,#knowledge *')],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+'px')},scale);
 for(const sample of samples){
  const result=await p.evaluate(sample=>{const e=document.querySelector('#sample');e.textContent=sample.text;
   function measure(e){const n=e.firstChild,b=e.getBoundingClientRect(),glyphs=[];for(const m of n.data.matchAll(/\S/gu)){const r=new Range();r.setStart(n,m.index);r.setEnd(n,m.index+m[0].length);const positive=[...r.getClientRects()].filter(q=>q.width>0&&q.height>0);if(positive.length!==1)throw Error('Expected one positive glyph rectangle');const g=positive[0];glyphs.push({i:m.index,x:g.x-b.left,y:g.y-b.top,w:g.width,h:g.height,contained:g.left>=b.left-.5&&g.right<=b.right+.5&&g.top>=b.top-.5&&g.bottom<=b.bottom+.5,hit:e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))});}
    const r=new Range();r.selectNodeContents(e);const s=getSelection();s.removeAllRanges();s.addRange(r);const copied=s.toString();s.removeAllRanges();const order=glyphs.slice().sort((a,b)=>Math.abs(a.y-b.y)>1?a.y-b.y:a.x-b.x).map(g=>g.i);return {order,glyphs,copy:copied,box:b.toJSON()};}
   const actual=measure(e);e.style.direction=sample.dir;e.style.unicodeBidi='normal';const reference=measure(e);e.style.removeProperty('direction');e.style.removeProperty('unicode-bidi');return {actual,reference,overflow:document.documentElement.scrollWidth-innerWidth};
  },sample);
  assert.equal(result.actual.copy,sample.text);assert.equal(result.reference.copy,sample.text);assert.deepEqual(result.actual.order,result.reference.order,'literal embedded language order equals explicit native direction');
  assert.ok(result.actual.glyphs.every(g=>g.contained&&g.hit),JSON.stringify(result));assert.ok(result.reference.glyphs.every(g=>g.contained&&g.hit),JSON.stringify(result));assert.equal(result.overflow,0);
  const label=p.locator('#sample'),b=result.actual.box,clip={x:Math.floor(b.left),y:Math.floor(b.top),width:Math.ceil(b.right)-Math.floor(b.left),height:Math.ceil(b.bottom)-Math.floor(b.top)};
  const shot=()=>p.screenshot({clip,scale:'css',animations:'disabled',caret:'hide'});const on=await shot();await label.evaluate(e=>e.style.setProperty('color','transparent','important'));const off=await shot();await label.evaluate(e=>e.style.removeProperty('color'));
  // Verify actual painted ink for each positive character rectangle, not
  // just a global label color or a direction sign.
  const counts=await p.evaluate(async({a,b,regions})=>{
   async function decode(s){const im=new Image();im.src='data:image/png;base64,'+s;await im.decode();const c=document.createElement('canvas');c.width=im.width;c.height=im.height;const ctx=c.getContext('2d');ctx.drawImage(im,0,0);return {w:c.width,h:c.height,d:ctx.getImageData(0,0,c.width,c.height).data}}
   const [x,y]=await Promise.all([decode(a),decode(b)]);if(x.w!==y.w||x.h!==y.h)throw Error('raster dimensions changed');
   return regions.map(r=>{let count=0;for(let py=Math.max(0,r.top);py<Math.min(x.h,r.bottom);py++)for(let px=Math.max(0,r.left);px<Math.min(x.w,r.right);px++){const i=(py*x.w+px)*4;if(Math.max(...[0,1,2].map(c=>Math.abs(x.d[i+c]-y.d[i+c])))>2)count++;}return count});
  },{a:on.toString('base64'),b:off.toString('base64'),regions:result.actual.glyphs.map(glyph=>({left:Math.floor(b.left+glyph.x)-clip.x,right:Math.ceil(b.left+glyph.x+glyph.w)-clip.x,top:Math.floor(b.top+glyph.y)-clip.y,bottom:Math.ceil(b.top+glyph.y+glyph.h)-clip.y}))});
  assert.ok(counts.every(n=>n>0),'each literal nonspace glyph has actual ink');
  restoredRaster(await rasterChange(p,on,await shot()));
 }
});
