// Fictional static article prose only. No app, actual records, requests or operations.
const {before,after,test}=require('node:test');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require('playwright-core');
const {rasterChange,restoredRaster}=require('./support/static_raster.cjs');
const css=['style','apps'].map(f=>fs.readFileSync(path.resolve(__dirname,'../portal',f+'.css'),'utf8')).join('\n');
const portal=path.resolve(__dirname,"../portal");
const apps=fs.readFileSync(path.join(portal,"apps.js"),"utf8"),ui=fs.readFileSync(path.join(portal,"ui.js"),"utf8");
const nodeSource=ui.match(/export function node\(tag, cls, value\) \{[\s\S]*?\n\}/)[0].replace("export ","");
const paragraphSource=apps.match(/^  function articleParagraph\(value\)\{[\s\S]*?^  \}/m)[0];
// UTF-16 offsets refer to authored text, not wrapper boxes. A boundary
// belongs to the following node for start, preceding node for end.
function authoredRange(root,start,end){
  const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);
  let offset=0,first=null,last=null;
  for(let n;(n=walker.nextNode());){
    const limit=offset+n.length;
    if(!first&&start>=offset&&start<limit)first={node:n,offset:start-offset};
    if(!last&&end>offset&&end<=limit)last={node:n,offset:end-offset};
    offset=limit;
  }
  if(!first||!last||start>=end)throw Error("Invalid authored text range "+start+":"+end);
  const range=new Range();range.setStart(first.node,first.offset);range.setEnd(last.node,last.offset);return range;
}
const rangeSource=authoredRange.toString();
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,1180])for(const scale of [1,2])for(const variant of ['article','excerpt'])
for(const sample of [{text:'Hello 42!',rtl:false},{text:'שלום 42!',rtl:true},{text:'مرحبا 42!',rtl:true}])
test(`Static ${variant} paragraphs ${width}px ${scale}x ${sample.text}`,async t=>{
  const page=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:'block'});t.after(()=>page.close());
  const requests=[];await page.route('**/*',r=>{requests.push(r.request().url());return r.abort();});
  const content=variant==='article'?'<article class="ap-article"><h4>Fictional reading</h4><p id="prose"></p></article>':'<ol class="ap-records ap-articles"><li><h4>Fictional reading</h4><p id="prose"></p></li></ol>';
  await page.setContent('<!doctype html><html lang="en" dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'\nbody{margin:8px}</style><main class="ap-panel">'+content+'</main>');
  const result=await page.evaluate(({sample,scale,rangeSource,nodeSource,paragraphSource})=>{
    const rangeAt=new Function("return ("+rangeSource+")")();
    const render=new Function(nodeSource+"\n"+paragraphSource+"\nreturn articleParagraph")();
    const lines=['English sample.',sample.text,'Again!'],source=lines.join('\n');
    const p=render(source);p.id='prose';document.getElementById('prose').replaceWith(p);
    if(scale===2)p.style.fontSize=parseFloat(getComputedStyle(p).fontSize)*2+'px';
    // WebKit may prepend a zero-width caret from the preceding line to
    // a one-glyph Range at a bidi paragraph boundary. It has no glyph ink.
    function glyphBox(range){
      const pieces=[...range.getClientRects()].filter(r=>r.width>0&&r.height>0);
      if(pieces.length!==1)throw new Error("Expected one positive glyph rectangle, got "+pieces.length);
      return pieces[0];
    }
    function measure(e,start,end){const first=glyphBox(rangeAt(e,start,start+1)),last=glyphBox(rangeAt(e,end-1,end)),box=e.getBoundingClientRect();return {order:Math.sign(last.left+last.right-first.left-first.right),top:first.top,sameLine:Math.min(first.bottom,last.bottom)>Math.max(first.top,last.top)+.5,contained:[first,last].every(x=>x.left>=box.left-.5&&x.right<=box.right+.5)};}
    const results=[];let offset=0;
    for(let i=0;i<lines.length;i++){const line=lines[i],actual=measure(p,offset,offset+line.length),control=p.cloneNode(false);control.removeAttribute('id');control.dir=i===1&&sample.rtl?'rtl':'ltr';control.style.unicodeBidi='normal';control.textContent=line;p.after(control);const expected=measure(control,0,line.length);control.remove();results.push({actual,expected});offset+=line.length+1;}
    let collapsed=null;
    if(scale===1&&innerWidth===320&&sample.rtl){
      // Removing authored newlines must still fail the positive-rect
      // line-separation oracle. Keep all other text and styles unchanged.
      const control=render(lines.join(' '));p.after(control);
      let start=0;collapsed=lines.map(line=>{const actual=measure(control,start,start+line.length);start+=line.length+1;return actual.top;});
      control.remove();
    }
    const selection=getSelection(),full=rangeAt(p,0,source.length),part=rangeAt(p,1,source.length-1);
    selection.removeAllRanges();selection.addRange(full);const copied=selection.toString();selection.removeAllRanges();
    selection.setBaseAndExtent(part.endContainer,part.endOffset,part.startContainer,part.startOffset);
    const selected=selection.toString(),backward=selection.anchorNode===part.endContainer&&selection.anchorOffset===part.endOffset&&
      selection.focusNode===part.startContainer&&selection.focusOffset===part.startOffset;selection.removeAllRanges();
    return {text:p.textContent,whiteSpace:getComputedStyle(p).whiteSpace,results,collapsed,copied,selected,backward};
  },{sample,scale,rangeSource,nodeSource,paragraphSource});
  assert.equal(result.text,['English sample.',sample.text,'Again!'].join('\n'));assert.equal(result.whiteSpace,'pre-wrap');assert.equal(result.copied,result.text);assert.equal(result.selected,result.text.slice(1,-1));assert.ok(result.backward);
  for(const [i,{actual,expected}] of result.results.entries()){
    assert.ok(actual.sameLine&&expected.sameLine&&actual.contained&&expected.contained);
    if(i)assert.ok(actual.top>result.results[i-1].actual.top,'authored newline survives');
    assert.equal(expected.order,i===1&&sample.rtl?-1:1,'explicit native direction control');
    assert.equal(actual.order,expected.order,'non-mirrored terminal punctuation follows each authored paragraph');
  }
  if(result.collapsed)assert.ok(result.collapsed.some((top,i)=>i>0&&top<=result.collapsed[i-1]),'collapsed newline negative control');
  // The direction and Range checks do not prove glyphs are painted.
  // Suppress just the ink, retaining the paragraph's geometry and background.
  const prose=page.locator('#prose');
  const witness=await prose.evaluate((e,rangeSource)=>{
    const rangeAt=new Function('return ('+rangeSource+')')();
    const box=e.getBoundingClientRect(),lines=e.textContent.split('\n');
    const clip={x:Math.floor(box.left),y:Math.floor(box.top),
      width:Math.ceil(box.right)-Math.floor(box.left),height:Math.ceil(box.bottom)-Math.floor(box.top)};
    let offset=0;
    const regions=lines.map(line=>{
      const r=rangeAt(e,offset,offset+line.length);offset+=line.length+1;
      const pieces=[...r.getClientRects()].filter(q=>q.width>0&&q.height>0);
      if(!pieces.length)throw new Error("Expected painted line geometry");
      const g={left:Math.min(...pieces.map(q=>q.left)),right:Math.max(...pieces.map(q=>q.right)),
        top:Math.min(...pieces.map(q=>q.top)),bottom:Math.max(...pieces.map(q=>q.bottom))};
      return {left:Math.max(0,Math.floor(g.left)-clip.x),right:Math.min(clip.width,Math.ceil(g.right)-clip.x),
        top:Math.max(0,Math.floor(g.top)-clip.y),bottom:Math.min(clip.height,Math.ceil(g.bottom)-clip.y)};
    });
    return {clip,regions};
  },rangeSource);
  const shot=()=>page.screenshot({clip:witness.clip,animations:'disabled',scale:'css'});
  const painted=await shot();
  await prose.evaluate(e=>{e.style.setProperty('color','transparent','important');e.style.setProperty('text-shadow','none','important');});
  const unpainted=await shot();
  await prose.evaluate(e=>{e.style.removeProperty('color');e.style.removeProperty('text-shadow');});
  for(const region of witness.regions){
    assert.ok(region.right>region.left&&region.bottom>region.top,JSON.stringify(region));
    const change=await rasterChange(page,unpainted,painted,region);
    assert.ok(change.sameSize&&!change.alphaChanged&&change.insideChanged>3&&change.insideMaxRGB>32,
      'Authored line has visible ink: '+JSON.stringify({region,change}));
  }
  restoredRaster(await rasterChange(page,painted,await shot()));
  assert.deepEqual(requests,[]);
});
