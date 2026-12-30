// Detached fictional caption and flow-marker paint only; no app, media or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const css=["style","stage"].map(f=>fs.readFileSync(path.join(__dirname,"../portal",f+".css"),"utf8")).join("\n");
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,520])for(const scale of [1,2])for(const dir of ["ltr","rtl"])
for(const [forcedColors,colorScheme] of [["none","dark"],["active","light"],["active","dark"]])
test("Stage caption and flow accents follow logical reading start "+[width,scale,dir,forcedColors,colorScheme].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height:640},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.emulateMedia({forcedColors,colorScheme,reducedMotion:"reduce"});
 await p.setContent('<!doctype html><html dir="'+dir+'"><style>'+css+'\nbody{margin:8px}</style><section class="studio-stage"><div class="stage-player"><article class="stage-text"><small>عنوان تعليمي · Fictional caption</small><strong>Example</strong><p>Passive educational text.</p><ol class="flow"><li>مرحلة أولى</li><li>مرحلة ثانية</li></ol></article></div></section></html>');
 if(scale===2)await p.evaluate(()=>{const nodes=[...document.querySelectorAll(".stage-text,.stage-text *")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*2+"px");});
 for(const [selector,padding] of [[".stage-text small",7],[".stage-text .flow li:first-child",8]]){
  const el=p.locator(selector),measure=()=>el.evaluate(e=>{const s=getComputedStyle(e),r=e.getBoundingClientRect(),range=new Range();range.selectNodeContents(e);return {text:e.textContent,rect:r.toJSON(),glyphs:[...range.getClientRects()].map(g=>g.toJSON()),start:parseFloat(s.borderInlineStartWidth),end:parseFloat(s.borderInlineEndWidth),pad:parseFloat(s.paddingInlineStart),padEnd:parseFloat(s.paddingInlineEnd),full:r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight};});
  const before=await measure();assert.ok(before.full&&before.start===3&&before.end===0&&before.pad===padding,JSON.stringify(before));assert.equal(before.padEnd,padding===7?0:padding);
  // Sample only the physical start stripe away from rounded corners.
  const r=before.rect,clip={x:dir==="rtl"?Math.floor(r.right)-3:Math.ceil(r.left),
    y:Math.ceil(r.top+(r.height-8)/2),width:2,height:6};
  const shot=()=>p.screenshot({clip,scale:"css",animations:"disabled"}),painted=await shot();
  // Forced colors can override transparent border colors. Suppress only the
  // border stroke and compensate its width in padding, preserving glyph layout.
  await el.evaluate((e,padding)=>{e.style.setProperty("border-inline-start-style","none","important");e.style.setProperty("padding-inline-start",padding+"px","important");},before.pad+before.start);
  assert.deepEqual(await measure(),{...before,start:0,pad:before.pad+before.start});
  const hidden=await shot(),ink=await rasterChange(p,hidden,painted);
  assert.ok(ink.sameSize&&ink.changed>3&&ink.maxRGB>2,JSON.stringify(ink));
  await el.evaluate(e=>{e.style.removeProperty("border-inline-start-style");e.style.removeProperty("padding-inline-start");});assert.deepEqual(await measure(),before);
  restoredRaster(await rasterChange(p,painted,await shot()));
 }
 assert.deepEqual(requests,[]);
});
