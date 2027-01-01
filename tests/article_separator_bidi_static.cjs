// Fictional authored text, detached static markup only.
const {before,after,test}=require('node:test');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright-core');
const {rasterChange,restoredRaster}=require('./support/static_raster.cjs');
const portal=path.resolve(__dirname,'../portal');
const css=['style','apps'].map(f=>fs.readFileSync(path.join(portal,f+'.css'),'utf8')).join('\n');
const apps=fs.readFileSync(path.join(portal,'apps.js'),'utf8'),ui=fs.readFileSync(path.join(portal,'ui.js'),'utf8');
const nodeSource=ui.match(/export function node\(tag, cls, value\) \{[\s\S]*?\n\}/)[0].replace('export ','');
const paraSource=apps.match(/^  function articleParagraph\(value\)\{[\s\S]*?^  \}/m)[0];
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const [width,scale] of [[240,3],[320,2],[1180,1]])for(const direction of ['ltr','rtl'])for(const separator of ['\u2029','\u2028'])for(const lines of [['A!', 'שלום 2!'],['مرحبا 2!','A!']])
test(`Static separator ${separator.codePointAt(0).toString(16)} ${width}px ${scale}× ${direction} ${lines.join(' ')}`, async t=>{
 const page=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:'block'});t.after(()=>page.close());
 await page.route('**/*',r=>r.abort());
 await page.setContent('<!doctype html><html dir="'+direction+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'\nbody{margin:8px}</style><main class="ap-panel"><article class="ap-article"><p id="control"></p><p id="candidate"></p></article></main>');
 const result=await page.evaluate(({lines,separator,scale,nodeSource,paraSource})=>{
   const source=lines.join(separator),render=new Function(nodeSource+'\n'+paraSource+'\nreturn articleParagraph')();
   const p=render(source),control=document.querySelector('#control');p.id='candidate';document.querySelector('#candidate').replaceWith(p);
   control.textContent=source;for(const e of [control,p])e.style.fontSize=parseFloat(getComputedStyle(e).fontSize)*scale+'px';
   function measure(e){
     const node=e.firstChild.nodeType===Node.TEXT_NODE?e.firstChild:e.firstChild.firstChild,b=e.getBoundingClientRect();
     function glyph(i){const r=new Range();r.setStart(node,i);r.setEnd(node,i+1);const rects=[...r.getClientRects()].filter(q=>q.width>0&&q.height>0);if(rects.length!==1)throw Error('Expected one positive glyph rect');return rects[0]}
     let offset=0;const boxes=lines.map(line=>{const first=glyph(offset),last=glyph(offset+line.length-1),all=[];for(let i=0;i<line.length;i++)if(!/\s/.test(line[i]))all.push(glyph(offset+i));offset+=line.length+1;return {order:Math.sign(last.left+last.right-first.left-first.right),top:first.top-b.top,sameLine:Math.min(first.bottom,last.bottom)>Math.max(first.top,last.top)+.5,contained:all.every(g=>g.left>=b.left-.5&&g.right<=b.right+.5&&g.top>=b.top-.5&&g.bottom<=b.bottom+.5),region:{left:Math.floor(Math.min(...all.map(g=>g.left))),right:Math.ceil(Math.max(...all.map(g=>g.right))),top:Math.floor(Math.min(...all.map(g=>g.top))),bottom:Math.ceil(Math.max(...all.map(g=>g.bottom)))}}});
     const range=new Range();range.selectNodeContents(e);const selection=getSelection();selection.removeAllRanges();selection.addRange(range);const copied=selection.toString();selection.removeAllRanges();return {boxes,text:e.textContent,copied,rect:b.toJSON(),children:e.children.length};
   }
   return {source,control:measure(control),candidate:measure(p)};
 },{lines,separator,scale,nodeSource,paraSource});
 assert.equal(result.control.text,result.source);assert.equal(result.candidate.text,result.source);assert.equal(result.control.copied,result.source);assert.equal(result.candidate.copied,result.source);assert.equal(result.candidate.children,1,'Unicode separators remain in one literal text span');
 for(const [i,e] of result.candidate.boxes.entries()){
   const old=result.control.boxes[i];
   assert.ok(old.sameLine&&e.sameLine&&old.contained&&e.contained,'same-line genuine glyphs remain contained');
   assert.equal(e.order,old.order,'native terminal punctuation order matches original paragraph');
 }
 assert.equal(Math.sign(result.candidate.boxes[1].top-result.candidate.boxes[0].top),Math.sign(result.control.boxes[1].top-result.control.boxes[0].top),'native separator line placement preserved');
 const candidate=page.locator('#candidate'),b=result.candidate.rect;
 const clip={x:Math.max(0,Math.floor(b.left)-4),y:Math.max(0,Math.floor(b.top)-4),width:Math.min(width,Math.ceil(b.right)+4)-Math.max(0,Math.floor(b.left)-4),height:Math.min(760,Math.ceil(b.bottom)+4)-Math.max(0,Math.floor(b.top)-4)};
 const shot=()=>page.screenshot({clip,animations:'disabled',scale:'css'});const on=await shot();
 await candidate.evaluate(e=>{e.style.setProperty('color','transparent','important');e.style.setProperty('text-shadow','none','important')});
 const off=await shot();await candidate.evaluate(e=>{e.style.removeProperty('color');e.style.removeProperty('text-shadow')});
 for(const region of result.candidate.boxes.map(e=>e.region)){const paint=await rasterChange(page,on,off,{left:region.left-clip.x,right:region.right-clip.x,top:region.top-clip.y,bottom:region.bottom-clip.y});assert.ok(paint.insideChanged>0,'glyph region has actual painted ink');}
 const outer=await rasterChange(page,on,off,{left:Math.floor(b.left)-clip.x,right:Math.ceil(b.right)-clip.x,top:Math.floor(b.top)-clip.y,bottom:Math.ceil(b.bottom)-clip.y});
 assert.equal(outer.outsideMaxRGB,0,'no text ink outside paragraph');
 restoredRaster(await rasterChange(page,on,await shot()));
});
