// Detached literal activity shortcut; no portal JS, data, or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal");
const css=["style.css","team-board.css"].map(f=>fs.readFileSync(path.join(portal,f),"utf8")).join("\n");
let browser;const nativeChromium=process.env.STUDIO_STATIC_WEBKIT!=="1";
before(async()=>{browser=await (nativeChromium?chromium:webkit).launch(nativeChromium?{executablePath:process.env.CHROME_PATH}:{});});
after(()=>browser?.close());
for(const width of [320,1180])for(const scale of [1,2])for(const dir of ["ltr","rtl"])
for(const forcedColors of nativeChromium?["none","active"]:["none"])
test(`Activity shortcut chevron ${width} ${scale}x ${dir} ${forcedColors}`,async t=>{
  const page=await browser.newPage({viewport:{width,height:480},offline:true,serviceWorkers:"block",reducedMotion:"reduce",forcedColors});t.after(()=>page.close());
  const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  const oracle=`
    .team-operating #team-working[data-reference]::after{border:0!important;border-top:1.5px solid!important}
    .team-operating #team-working[data-reference=ltr]::after{border-right:1.5px solid!important;transform:rotate(45deg)!important}
    .team-operating #team-working[data-reference=rtl]::after{border-left:1.5px solid!important;transform:rotate(-45deg)!important}
    .team-operating #team-working[data-no-arrow]::after{visibility:hidden!important}`;
  await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+oracle+'</style><body class="team-overview"><main class="shell"><section id="team"><section id="workspace"><div id="directory" class="team-operating"><div id="team-summary"><button type="button" id="team-working" aria-controls="people"><span class="team-faces"></span><span class="team-activity">Example reading</span></button></div><div id="people"></div></div></section></section></main></body></html>');
  const row=page.locator("#team-working");
  await row.evaluate((e,scale)=>{const items=[e,...e.querySelectorAll("*")],sizes=items.map(el=>parseFloat(getComputedStyle(el).fontSize));items.forEach((el,i)=>el.style.setProperty("font-size",sizes[i]*scale+"px","important"))},scale);
  const geometry=()=>row.evaluate(e=>{const r=e.getBoundingClientRect(),s=e.querySelector(".team-activity"),b=s.getBoundingClientRect(),range=new Range();range.selectNodeContents(s);
    const glyphs=[...range.getClientRects()].filter(q=>q.width&&q.height);
    return {row:[r.x,r.y,r.width,r.height],label:[b.x,b.y,b.width,b.height],glyphs:glyphs.map(q=>[q.x,q.y,q.width,q.height]),text:s.textContent,dir:getComputedStyle(e).direction,hit:glyphs.length>0&&glyphs.every(q=>e.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2))),forced:matchMedia("(forced-colors:active)").matches,focus:document.activeElement===e&&e.matches(":focus-visible")};});
  await page.mouse.move(width-1,479);
  const original=await geometry();assert.equal(original.dir,dir);assert.equal(original.forced,forcedColors==="active");assert.equal(original.text,"Example reading");assert.ok(original.hit,JSON.stringify(original));
  const shot=()=>row.screenshot({animations:"disabled",caret:"hide",scale:"css"}),first=await shot();
  // An explicit physical-border reference checks the glyph itself. Removing
  // only its paint, not its layout box, prevents invisible false passes.
  await row.evaluate((e,dir)=>e.dataset.reference=dir,dir);const expected=await shot();await row.evaluate(e=>delete e.dataset.reference);
  restoredRaster(await rasterChange(page,first,expected));
  await row.evaluate(e=>e.dataset.noArrow="");const blank=await shot();await row.evaluate(e=>delete e.dataset.noArrow);
  const ink=await rasterChange(page,first,blank);assert.ok(ink.sameSize&&!ink.alphaChanged&&ink.changed>=8&&ink.maxRGB>=32,JSON.stringify(ink));
  restoredRaster(await rasterChange(page,first,await shot()));assert.deepEqual(await geometry(),original);
  await page.keyboard.press("Tab");assert.ok((await geometry()).focus);assert.deepEqual(requests,[]);
});
