// Offline native controls only. Do not mount the app, activate a result,
// read data, or invoke an operation.
const {after,before,test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core");
const css=["style","knowledge"].map(name=>fs.readFileSync(path.join(__dirname,"../portal",name+".css"),"utf8")).join("\n");
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
const card=(id,title,current=false)=>`<article class="kb-entry"><button type="button" class="kb-card" id="${id}"${current?' aria-current="true"':''}><span class="kb-tags"><span class="kb-status reference">Reference</span><span class="kb-kind">Guide</span></span><strong>${title}</strong><span class="kb-summary">Static reading example.</span><small class="kb-meta">Public guide</small></button><div class="kb-row"></div><div class="kb-inline" role="status"></div></article>`;
const html=`<!doctype html><html lang="en"><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}
#knowledge[open]{position:relative;inset:auto;margin:8px auto}</style></head><body>
<dialog id="knowledge" open class="kb-selected" aria-labelledby="knowledge-title">
<div class="kb-top"><h2 id="knowledge-title">Knowledge</h2><button type="button" id="knowledge-close" aria-label="Close example">×</button></div>
<div class="kb-body"><div class="kb-browser"><div id="knowledge-results" role="region" aria-label="Static results"><div id="knowledge-list">
${card("current","Synthetic guide A · reading context",true)}${card("alternate","Synthetic guide B · reading context")}
</div></div></div><section id="knowledge-detail" aria-label="Static detail" tabindex="-1"><div class="kb-intro"><h3>Synthetic guide A</h3></div><p class="kb-text">Fictional educational reading text.</p></section></div>
</dialog></body></html>`;
const measure=loc=>loc.evaluate(e=>{
  const r=e.getBoundingClientRect(),range=new Range(),s=getComputedStyle(e);range.selectNodeContents(e);
  const glyphs=[...range.getClientRects()].filter(x=>x.width&&x.height).map(x=>x.toJSON());
  // Range rectangles alone are not intersected with nested scrollports.
  // An interior center hit can coexist with a clipped glyph edge.
  const v=window.visualViewport,clip={left:v?.offsetLeft??0,top:v?.offsetTop??0,
    right:(v?.offsetLeft??0)+(v?.width??innerWidth),bottom:(v?.offsetTop??0)+(v?.height??innerHeight)};
  for(let a=e.parentElement;a;a=a.parentElement){
    if(!a.getClientRects().length)continue;
    const cs=getComputedStyle(a),b=a.getBoundingClientRect();
    // These inert fixture clipping ancestors are untransformed boxes.
    if(cs.overflowX!=="visible"){
      clip.left=Math.max(clip.left,b.left+a.clientLeft);
      clip.right=Math.min(clip.right,b.left+a.clientLeft+a.clientWidth);
    }
    if(cs.overflowY!=="visible"){
      clip.top=Math.max(clip.top,b.top+a.clientTop);
      clip.bottom=Math.min(clip.bottom,b.top+a.clientTop+a.clientHeight);
    }
  }
  const centerHit=glyphs.length>0&&glyphs.every(x=>x.left>=0&&x.right<=innerWidth&&x.top>=0&&x.bottom<=innerHeight&&e.contains(document.elementFromPoint(x.left+x.width/2,x.top+x.height/2)));
  const fullyInClip=glyphs.every(x=>x.left>=clip.left-.5&&x.right<=clip.right+.5&&x.top>=clip.top-.5&&x.bottom<=clip.bottom+.5);
  return {rect:r.toJSON(),glyphs,clip,centerHit,text:e.textContent,weight:s.fontWeight,marker:s.textDecorationLine.includes("underline"),
    hit:centerHit&&fullyInClip};
});
const geometry=x=>({rect:x.rect,glyphs:x.glyphs,text:x.text,weight:x.weight});
// Isolated negative control: a nested clipping ancestor crops the top
// quarter of a fictional title although the old center-only test passes.
test("Knowledge title measurement rejects nested partial glyph clipping",async t=>{
  const p=await browser.newPage({viewport:{width:320,height:300},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",route=>{requests.push(route.request().url());return route.abort();});
  await p.setContent('<!doctype html><style>#outer{position:absolute;left:30px;top:40px;width:200px;height:100px;overflow:hidden}#clip{position:relative;margin-top:12px;width:180px;height:72px;overflow:hidden}#text{display:block;font:24px/1.4 sans-serif}</style><div id="outer"><div id="clip"><span id="text">Static title</span></div></div>');
  const title=p.locator("#text"),initial=await measure(title);
  assert.ok(initial.hit&&initial.centerHit,"unclipped positive control");
  await title.evaluate(e=>{
    const range=new Range();range.selectNodeContents(e);
    const glyph=range.getBoundingClientRect(),clip=e.parentElement.getBoundingClientRect();
    e.style.transform="translateY("+(clip.top-glyph.top-glyph.height/4)+"px)";
  });
  const cropped=await measure(title);
  assert.ok(cropped.glyphs.length===1&&cropped.glyphs[0].top<cropped.clip.top-1);
  assert.ok(cropped.glyphs[0].top+cropped.glyphs[0].height/2>cropped.clip.top);
  assert.ok(cropped.centerHit,"legacy viewport / center checks would pass");
  assert.equal(cropped.hit,false,"partially clipped title is not fully visible");
  await title.evaluate(e=>e.style.removeProperty("transform"));
  assert.ok((await measure(title)).hit,"restoring title restores full visibility");
  assert.deepEqual(requests,[]);
});
const reveal=loc=>loc.evaluate(e=>{
  const pane=e.closest("#knowledge-results,#knowledge-detail");if(!pane)return;
  const r=e.getBoundingClientRect(),b=pane.getBoundingClientRect(),s=getComputedStyle(pane);
  const top=b.top+parseFloat(s.borderTopWidth),bottom=b.bottom-parseFloat(s.borderBottomWidth);
  if(r.top<top)pane.scrollBy({top:Math.floor(r.top-top),behavior:"instant"});
  else if(r.bottom>bottom)pane.scrollBy({top:Math.ceil(r.bottom-bottom),behavior:"instant"});
});
const focused=loc=>loc.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")&&getComputedStyle(e).outlineStyle==="solid"&&parseFloat(getComputedStyle(e).outlineWidth)>=2);
for(const [width,height] of [[320,340],[390,760],[568,300],[1180,340],[1180,700]])
for(const scale of [1,2])for(const [forced,scheme] of [["none","dark"],["active","light"],["active","dark"]])
test("Knowledge passive current result "+width+"x"+height+" text="+scale+" "+forced+" "+scheme,async t=>{
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",route=>{requests.push(route.request().url());return route.abort();});
  await p.emulateMedia({forcedColors:forced,colorScheme:scheme,reducedMotion:"reduce"});
  await p.setContent(html);
  await p.evaluate(scale=>{
    window.fixtureClicks=0;document.addEventListener("click",()=>fixtureClicks++);
    if(scale===2){
      const nodes=[...document.querySelectorAll("#knowledge,#knowledge *")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
      nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*2+"px","important"));
    }
  },scale);
  const current=p.locator("#current"),alternate=p.locator("#alternate"),title=current.locator(":scope>strong"),other=alternate.locator(":scope>strong");
  const detail=await measure(p.locator("#knowledge-detail h3"));assert.ok(detail.hit&&!detail.marker);
  const browserVisible=await p.locator(".kb-browser").isVisible();
  if(width<=568){
    // The existing compact selected layout keeps the detail, not a hidden result focus.
    assert.equal(browserVisible,false);assert.equal(await current.isVisible(),false);
  }else{
    assert.equal(browserVisible,true);
    await reveal(title);
    const marked=await title.screenshot({animations:"disabled"});
    const before=await measure(title);assert.ok(before.hit);
    // Compare the same rendered title with only its underline suppressed.
    // No state or geometry should change; forced colors must visibly differ.
    await title.evaluate(e=>e.style.setProperty("text-decoration","none","important"));
    const neutral=await title.screenshot({animations:"disabled"}),unmarked=await measure(title);
    await title.evaluate(e=>e.style.removeProperty("text-decoration"));
    assert.deepEqual(geometry(before),geometry(unmarked));
    assert.equal(before.marker,forced==="active");assert.equal(unmarked.marker,false);
    if(forced==="active")assert.notDeepEqual(marked,neutral,"Current title must visibly differ from its unmarked rendering");
    else assert.deepEqual(marked,neutral);
    assert.equal((await measure(other)).marker,false);
    assert.equal(await current.getAttribute("aria-current"),"true");
    // Native focus is independent of the selection; never activate either result.
    await p.locator("#knowledge-close").focus();await p.keyboard.press("Tab");await reveal(title);
    assert.ok(await focused(current));assert.ok((await measure(title)).hit);
    const selectedFocus=await p.screenshot({animations:"disabled",caret:"hide"});
    await current.evaluate(e=>e.style.setProperty("outline","none","important"));
    const outlineOff=await p.screenshot({animations:"disabled",caret:"hide"});
    await current.evaluate(e=>e.style.removeProperty("outline"));
    assert.notDeepEqual(selectedFocus,outlineOff,"Visible keyboard outline is separate from title marker");
    assert.equal((await measure(title)).marker,forced==="active");
    await p.keyboard.press("Tab");await reveal(other);assert.ok(await focused(alternate));assert.ok((await measure(other)).hit);
    assert.equal((await measure(other)).marker,false);assert.equal((await measure(title)).marker,forced==="active");
    // Static failure/recovery display is deliberately not a real read or retry.
    const body=p.locator(".kb-text");await body.evaluate(e=>e.textContent="Could not open the fictional reading.");
    assert.equal((await measure(title)).marker,forced==="active");
    await body.evaluate(e=>e.textContent="Fictional educational reading text.");
    await current.evaluate(e=>e.removeAttribute("aria-current"));
    assert.equal((await measure(title)).marker,false);assert.ok(await focused(alternate));
  }
  assert.equal(await p.evaluate(()=>fixtureClicks),0);assert.deepEqual(requests,[]);
});
