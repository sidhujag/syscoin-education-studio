// Detached fictional quote presentation in transcript and draft strips only.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const css=fs.readFileSync(path.join(__dirname,"../portal/style.css"),"utf8");
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,1180])for(const scale of [1,2])for(const dir of ["ltr","rtl"])
test("Quote labels and stripe follow reading start "+[width,scale,dir].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height:640},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 const quote='<span class="quoted"><strong>عنوان</strong><span>نص مقتبس</span></span>';
 await p.setContent('<!doctype html><html dir="'+dir+'"><style>'+css+'\nbody{margin:16px}</style><main><button type="button" class="quote">'+quote+'</button><div id="quote" class="quote">'+quote+'<button type="button" class="icon" aria-label="Cancel reply">×</button></div></main></html>');
 if(scale===2)await p.evaluate(()=>{const nodes=[...document.querySelectorAll(".quote,.quote *")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*2+"px");});
 for(const selector of ["button.quote .quoted","#quote .quoted"]){
  const el=p.locator(selector),measure=()=>el.evaluate(e=>{const s=getComputedStyle(e),r=e.getBoundingClientRect(),rtl=s.direction==="rtl";return {text:e.textContent,rect:r.toJSON(),start:parseFloat(s.borderInlineStartWidth),end:parseFloat(s.borderInlineEndWidth),pad:parseFloat(s.paddingInlineStart),padEnd:parseFloat(s.paddingInlineEnd),full:r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight,rows:[...e.children].map(x=>{const b=x.getBoundingClientRect(),range=new Range();range.selectNodeContents(x);const g=range.getBoundingClientRect();return {box:b.toJSON(),glyph:g.toJSON(),text:x.textContent,startGap:rtl?b.right-g.right:g.left-b.left,hit:x.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))};})};});
  const baseline=await measure();assert.ok(baseline.full&&baseline.start===2&&baseline.end===0&&baseline.pad===9&&baseline.padEnd===0,JSON.stringify(baseline));
  assert.ok(baseline.rows.every(row=>Math.abs(row.startGap)<=1&&row.hit&&row.glyph.width>0),JSON.stringify(baseline));assert.deepEqual(baseline.rows.map(row=>row.text),["عنوان","نص مقتبس"]);
  // Crop a physical stripe pixel away from the rounded parent corners.
  const r=baseline.rect,clip={x:dir==="rtl"?Math.floor(r.right)-2:Math.ceil(r.left),y:Math.ceil(r.top+(r.height-8)/2),width:1,height:6};
  const shot=()=>p.screenshot({clip,scale:"css",animations:"disabled"}),painted=await shot();
  await el.evaluate((e,pad)=>{e.style.setProperty("border-inline-start-style","none","important");e.style.setProperty("padding-inline-start",pad+"px","important");},baseline.pad+baseline.start);
  assert.deepEqual(await measure(),{...baseline,start:0,pad:baseline.pad+baseline.start});
  const ink=await rasterChange(p,await shot(),painted);assert.ok(ink.sameSize&&ink.changed>3&&ink.maxRGB>2,JSON.stringify(ink));
  await el.evaluate(e=>{e.style.removeProperty("border-inline-start-style");e.style.removeProperty("padding-inline-start");});
  assert.deepEqual(await measure(),baseline);restoredRaster(await rasterChange(p,painted,await shot()));
 }
 assert.deepEqual(requests,[]);
});
