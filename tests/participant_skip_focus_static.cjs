// Detached fictional participant reading pane. Exact CSS, focus-only
// shortcut measurement and DOM shape; no application, data or operations.
const withReaderClientLeft=require("./support/reader_client_left.cjs");
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const source=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8");
const css=["style.css","participants.css"].map(source).join("\n"),js=source("participants.js");
assert.match(js,/readerBounds as visibleBounds,fullyInReader as fullyVisible/);
const visibility=withReaderClientLeft(source("ui.js"),source("ui.js").match(/export function readerBounds\(pane\)\{[\s\S]*?\n\}\nexport function fullyInReader\(control,pane\)\{[\s\S]*?\n\}/)[0]
  .replaceAll("export function","function")+"\nconst visibleBounds=readerBounds,fullyVisible=fullyInReader;");
const watch=js.match(/fields\.set\(skip,\(\)=>\{[\s\S]*?\n      \}\);/)[0];
assert.ok(watch.includes("--ph-skip-height")&&watch.includes("fullyVisible(skip)"));
const rows=Array.from({length:5},()=>'<article class="ph-post"><div class="ph-message"><p>Fictional reading row</p></div></article>').join("");
const markup='<main id="participant-home"><div class="ph-space"><section class="ph-main"><section class="ph-panel ph-chat">'+
  '<div class="ph-head"><button class="ph-control ph-mobile" type="button" aria-label="Workspace">‹</button><div class="ph-heading"><h2>Example heading</h2><small>Example details</small></div></div>'+
  '<div class="ph-notice" role="status"></div><div class="ph-feed" tabindex="0" aria-label="Example messages"><div class="ph-shortcut"><button class="ph-skip" type="button">Skip to message box</button></div>'+rows+'</div>'+
  '<div class="ph-compose"><div class="ph-box"><button class="ph-control" type="button" aria-label="Example control">+</button><textarea aria-label="Example field" rows="1"></textarea><button class="ph-control" type="button" aria-label="Example next control">↑</button></div></div></section></section></div></main>';
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const height of [180,280])for(const scale of [1,2,3])for(const dir of ["ltr","rtl"])for(const coarse of [false,true])
test("Participant native shortcut stays readable "+[height,scale,dir,coarse?"coarse":"fine"].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width:320,height},hasTouch:coarse,offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
  await p.evaluate(({visibility,watch,scale})=>{
    const nodes=[...document.querySelectorAll("#participant-home *")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
    if(scale!==1)nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
    const skip=document.querySelector(".ph-skip"),shortcut=skip.parentElement,fields=new Map();
    eval(visibility+"\n"+watch);const update=fields.get(skip);
    new ResizeObserver(update).observe(skip);update();
  },{visibility,watch,scale});
  const sample=()=>p.evaluate(()=>{
    const skip=document.querySelector(".ph-skip"),feed=skip.closest(".ph-feed"),chat=skip.closest(".ph-chat"),S=skip.getBoundingClientRect(),F=feed.getBoundingClientRect(),C=chat.getBoundingClientRect(),range=new Range();
    range.selectNodeContents(skip);
    const lines=[...range.getClientRects()].filter(r=>r.width&&r.height).map(r=>({top:r.top,bottom:r.bottom,left:r.left,right:r.right,
      inside:r.top>=Math.max(0,F.top,C.top)-.5&&r.bottom<=Math.min(innerHeight,F.bottom,C.bottom)+.5&&r.left>=Math.max(0,F.left,C.left)-.5&&r.right<=Math.min(innerWidth,F.right,C.right)+.5,
      hit:skip.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))}));
    const style=getComputedStyle(skip);
    return {coarse:matchMedia("(any-pointer:coarse)").matches,focused:document.activeElement===skip,focusVisible:skip.matches(":focus-visible"),feedFocused:document.activeElement===feed,
      text:skip.textContent,lines,box:S.toJSON(),feed:F.toJSON(),clip:style.clipPath,pointer:style.pointerEvents,min:parseFloat(getComputedStyle(feed).minHeight),measured:parseFloat(feed.style.getPropertyValue("--ph-skip-height")),outline:style.outlineStyle};
  });
  const initial=await sample();assert.equal(initial.coarse,coarse);assert.equal(initial.pointer,"none");assert.notEqual(initial.clip,"none");assert.equal(initial.measured,Math.ceil(initial.box.height));
  // Starting on the ordinary reader is the only setup focus. The next
  // traversal is native Tab: the hidden shortcut must honestly receive it.
  await p.locator(".ph-feed").focus();assert.ok((await sample()).feedFocused);
  await p.keyboard.press("Tab");
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const focused=await sample();
  assert.ok(focused.focused&&focused.focusVisible&&focused.outline!=="none",JSON.stringify(focused));
  assert.equal(focused.text,"Skip to message box");
  assert.ok(focused.min>=focused.measured+2&&focused.feed.height>=focused.box.height+1,JSON.stringify(focused));
  assert.ok(focused.lines.length&&focused.lines.every(r=>r.inside&&r.hit),JSON.stringify(focused));
  if(scale===3)assert.ok(focused.lines.length>1,"enlarged caption actually wraps");
  // Native traversal leaves the transient aperture, restoring the ordinary
  // feed's minimum and hiding the shortcut. No button is activated.
  await p.keyboard.press("Tab");
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(resolve)));
  const after=await sample();
  assert.ok(!after.focused&&after.pointer==="none"&&after.clip!=="none",JSON.stringify(after));
  assert.equal(after.min,initial.min);
  assert.deepEqual(requests,[]);
});
