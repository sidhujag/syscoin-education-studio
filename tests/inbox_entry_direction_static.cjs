// Detached literal Inbox summary row; fictional display labels only.
// No Inbox read, application, data or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal"),css=fs.readFileSync(path.join(portal,"style.css"),"utf8"),source=fs.readFileSync(path.join(portal,"chat-nav.js"),"utf8");
assert.ok(source.includes('const b=node("button","inbox-entry"),copy=node("span","copy");'));
assert.ok(source.includes('copy.append(setMemberName(node("strong"),title),node("small","",memberDisplayName(info)))'));
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,1180])for(const scale of [1,2])for(const dir of ["ltr","rtl"])for(const forcedColors of ["none","active"])
test(`Inbox summary direction ${width} ${scale}x ${dir} ${forcedColors}`,async t=>{
  const p=await browser.newPage({viewport:{width,height:480},offline:true,serviceWorkers:"block",reducedMotion:"reduce",forcedColors});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  const reference=`.inbox-entry[data-reference=ltr]{text-align:left!important}.inbox-entry[data-reference=rtl]{text-align:right!important}
    .inbox-entry[data-reference=ltr]::after{transform:rotate(45deg)!important;margin-left:0!important;margin-right:4px!important}
    .inbox-entry[data-reference=rtl]::after{transform:rotate(-135deg)!important;margin-left:4px!important;margin-right:0!important}
    .inbox-entry[data-no-arrow]::after{visibility:hidden!important}`;
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+reference+'</style><section id="rail-start"><div id="rail-summary"><button type="button" class="inbox-entry"><span class="rail-face" aria-hidden="true">FR</span><span class="copy"><strong>Fictional reader</strong><small>Fictional update</small></span></button></div></section></html>');
  await p.evaluate(scale=>{const row=document.querySelector(".inbox-entry"),els=[row,...row.querySelectorAll("*")],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((el,i)=>el.style.setProperty("font-size",sizes[i]*scale+"px","important"));},scale);
  const row=p.locator(".inbox-entry"),geometry=()=>row.evaluate(e=>{
    const box=e.getBoundingClientRect(),copy=e.querySelector(".copy").getBoundingClientRect(),face=e.querySelector(".rail-face").getBoundingClientRect(),s=getComputedStyle(e),arrow=getComputedStyle(e,"::after");
    const r=b=>[b.left-box.left,b.top-box.top,b.width,b.height];
    const labels=[...e.querySelectorAll(".copy>*")].map(label=>{const range=new Range();range.selectNodeContents(label);const er=label.getBoundingClientRect(),rects=[...range.getClientRects()].filter(q=>q.width>0&&q.height>0);return {text:label.textContent,box:r(er),rects:rects.map(r),start:rects.map(q=>s.direction==="rtl"?er.right-q.right:q.left-er.left),hit:rects.every(q=>label.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2)))};});
    return {box:r(box),copy:r(copy),face:r(face),labels,direction:s.direction,align:s.textAlign,margin:[arrow.marginLeft,arrow.marginRight],transform:arrow.transform,forced:matchMedia("(forced-colors:active)").matches,focus:document.activeElement===e&&e.matches(":focus-visible")};
  });
  await p.mouse.move(width-1,479);const original=await geometry();
  assert.equal(original.direction,dir);assert.equal(original.forced,forcedColors==="active");
  assert.deepEqual(original.labels.map(l=>l.text),["Fictional reader","Fictional update"]);
  assert.ok(original.labels.every(l=>l.rects.length&&l.hit&&l.start.every(s=>Math.abs(s)<=1)),JSON.stringify(original));
  assert.deepEqual(original.margin,dir==="rtl"?["4px","0px"]:["0px","4px"]);
  assert.ok(dir==="rtl"?original.face[0]>=original.copy[0]+original.copy[2]:original.face[0]+original.face[2]<=original.copy[0],JSON.stringify(original));
  const shot=()=>row.screenshot({animations:"disabled",caret:"hide",scale:"css"}),before=await shot();
  // A reference with explicit physical alignment/spacing/angle verifies the
  // native mirrored glyph, not merely the computed transform. Keep the
  // arrow box in flow when testing its paint, even in forced colors.
  await row.evaluate((el,dir)=>el.dataset.reference=dir,dir);const expected=await shot();await row.evaluate(el=>delete el.dataset.reference);
  restoredRaster(await rasterChange(p,before,expected));
  await row.evaluate(el=>el.dataset.noArrow="");const blank=await shot();await row.evaluate(el=>delete el.dataset.noArrow);
  const ink=await rasterChange(p,before,blank);assert.ok(ink.sameSize&&!ink.alphaChanged&&ink.changed>=8&&ink.maxRGB>=32,JSON.stringify({width,scale,dir,forcedColors,ink}));
  restoredRaster(await rasterChange(p,before,await shot()));assert.deepEqual(await geometry(),original);
  await p.keyboard.press("Tab");const focused=await geometry();assert.ok(focused.focus);assert.equal(await row.getAttribute("type"),"button");
  assert.deepEqual(requests,[]);
});
