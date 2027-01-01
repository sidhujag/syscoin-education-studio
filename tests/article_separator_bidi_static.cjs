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
 // Use the actual reading card and scroller. Compare old and new at the
 // same physical location, not as differently positioned sibling paragraphs.
 await page.setContent('<!doctype html><html dir="'+direction+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="ap-panel" style="height:760px"><div class="ap-scroll" style="grid-row:3"><div class="ap-content"><div class="ap-result"><article class="ap-article"><h4>Fictional title</h4><p id="prose"></p></article></div></div></div></main></html>');
 const source=lines.join(separator),field=page.locator('#prose');
 const install=async candidate=>field.evaluate(async(e,{source,candidate,scale,nodeSource,paraSource})=>{
  const base=parseFloat(getComputedStyle(e).fontSize)/(e.style.fontSize?scale:1);
  const p=candidate?new Function(nodeSource+'\n'+paraSource+'\nreturn articleParagraph')()(source):document.createElement('p');
  if(!candidate)p.textContent=source;p.id='prose';p.style.fontSize=base*scale+'px';e.replaceWith(p);
  await document.fonts.ready;await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
 },{source,candidate,scale,nodeSource,paraSource});
 const measure=()=>field.evaluate((e,lines)=>{
  const node=e.firstChild.nodeType===Node.TEXT_NODE?e.firstChild:e.firstChild.firstChild,b=e.getBoundingClientRect(),card=e.closest('.ap-result').getBoundingClientRect(),sc=e.closest('.ap-scroll');
  function glyph(i){const r=new Range();r.setStart(node,i);r.setEnd(node,i+1);const rects=[...r.getClientRects()].filter(q=>q.width>0&&q.height>0);if(rects.length!==1)throw Error('Expected one positive glyph rect');return rects[0]}
  const boxes=[],all=[];let offset=0;
  for(const line of lines){const marks=[];for(let i=0;i<line.length;i++)if(!/\s/.test(line[i])){const g=glyph(offset+i);const hit=e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)),contained=g.left>=card.left-.5&&g.right<=card.right+.5&&g.top>=card.top-.5&&g.bottom<=card.bottom+.5;const paragraphContained=g.left>=b.left-.5&&g.right<=b.right+.5&&g.top>=b.top-.5&&g.bottom<=b.bottom+.5;const mark={index:offset+i,rect:g.toJSON(),hit,contained,paragraphContained};marks.push(mark);all.push(mark);}offset+=line.length+1;
   const first=marks[0].rect,last=marks.at(-1).rect;boxes.push({order:Math.sign(last.left+last.right-first.left-first.right),top:first.top-b.top,sameLine:Math.min(first.bottom,last.bottom)>Math.max(first.top,last.top)+.5,region:{left:Math.floor(Math.min(...marks.map(g=>g.rect.left))),right:Math.ceil(Math.max(...marks.map(g=>g.rect.right))),top:Math.floor(Math.min(...marks.map(g=>g.rect.top))),bottom:Math.ceil(Math.max(...marks.map(g=>g.rect.bottom)))}});}
  // Do not demand a single line at narrow widths: require the same native
  // wrap membership and within-line visual order as the old paragraph.
  const rows=[];for(const mark of [...all].sort((a,b)=>a.rect.top-b.rect.top||a.rect.left-b.rect.left||a.index-b.index)){let row=rows.at(-1);if(!row||Math.abs(row.top-mark.rect.top)>.5){row={top:mark.rect.top,marks:[]};rows.push(row)}row.marks.push(mark)}
  const wrap=rows.map(row=>row.marks.sort((a,b)=>a.rect.left-b.rect.left||a.index-b.index).map(g=>g.index));
  const range=new Range();range.selectNodeContents(e);const selection=getSelection();selection.removeAllRanges();selection.addRange(range);const copied=selection.toString();selection.removeAllRanges();
  return {boxes,all,wrap,text:e.textContent,copied,rect:b.toJSON(),card:card.toJSON(),children:e.children.length,scroll:[scrollX,scrollY,sc.scrollLeft,sc.scrollTop],dimensions:[innerWidth,innerHeight,document.documentElement.scrollWidth,document.documentElement.scrollHeight,sc.scrollWidth,sc.scrollHeight]};
 },lines);
 const shot=()=>page.screenshot({animations:'disabled',scale:'css',caret:'hide'});
 async function markState(candidate){
  await install(candidate);const state=await measure(),on=await shot();
  await field.evaluate(e=>{e.style.setProperty('color','transparent','important');e.style.setProperty('text-shadow','none','important')});const offState=await measure(),off=await shot();
  await field.evaluate(e=>{e.style.removeProperty('color');e.style.removeProperty('text-shadow')});assert.deepEqual(await measure(),state,'restoration preserves exact geometry and scroll');
  assert.deepEqual(offState,state,'transparent text preserves exact geometry, dimensions and scroll');
  const exterior=await rasterChange(page,on,off,state.card);
  assert.ok(exterior.sameSize&&!exterior.alphaChanged&&exterior.insideChanged>0&&exterior.insideMaxRGB>24,JSON.stringify(exterior));
  assert.equal(exterior.outsideMaxRGB,0,'no text ink outside actual reading card');
  for(const box of state.boxes){const ink=await rasterChange(page,on,off,box.region);assert.ok(ink.insideChanged>0&&ink.insideMaxRGB>24,'literal segment has actual painted ink');}
  restoredRaster(await rasterChange(page,on,await shot()));
  return state;
 }
 const control=await markState(false),candidate=await markState(true);
 assert.equal(control.text,source);assert.equal(candidate.text,source);assert.equal(control.copied,source);assert.equal(candidate.copied,source);assert.equal(candidate.children,1,'Unicode separators remain in one literal text span');
 assert.deepEqual(candidate.rect,control.rect,'same physical paragraph rectangle');assert.deepEqual(candidate.card,control.card,'same physical reading card rectangle');
 assert.deepEqual(candidate.scroll,control.scroll,'same scroll position');
 for(const state of [control,candidate])assert.ok(state.all.every(g=>g.hit&&g.contained&&g.paragraphContained),'all genuine glyphs hit inside paragraph and actual reading card');
 assert.deepEqual(candidate.wrap,control.wrap,'native glyph reading order and wrap parity');
 for(const [i,e] of candidate.boxes.entries()){const old=control.boxes[i];assert.equal(e.sameLine,old.sameLine,'native wrap retained');assert.equal(e.order,old.order,'native terminal punctuation order matches original paragraph')}
 assert.equal(Math.sign(candidate.boxes[1].top-candidate.boxes[0].top),Math.sign(control.boxes[1].top-control.boxes[0].top),'native separator line placement preserved');
});
