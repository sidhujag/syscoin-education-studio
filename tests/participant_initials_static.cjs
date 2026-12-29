// Offline neutral static participant rows. No app, membership or requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const css=["style","participants","portraits"].map(n=>fs.readFileSync(path.resolve(__dirname,"../portal/"+n+".css"),"utf8")).join("\n");
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH,args:["--no-sandbox"]});});
after(async()=>{await browser?.close();});
for(const width of [280,320,390,1180])for(const scale of [1,2,3])test(`Fallback initials at ${width}px ${scale}x`,async t=>{
 const p=await browser.newPage({viewport:{width,height:640},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 for(const direction of ["ltr","rtl"])for(const forcedColors of ["none","active"]){
  await p.emulateMedia({forcedColors});
  await p.setContent('<!doctype html><html dir="'+direction+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'\n#participant-home{--ph-top:0px}</style><main class="shell"><section id="participant-home"><div class="ph-space"><aside class="ph-sidebar"><div class="ph-list"><div class="ph-member"><span class="post-face ph-face">MW</span><strong>Maple Woods</strong><small>Reader</small></div><div class="ph-member"><span class="post-face ph-face">AM</span><strong>Amber Moss</strong><small>Reader</small></div><div class="ph-member"><span class="post-face ph-face" data-portrait="fictional" style="--portrait:#54786a">AB</span><strong>Alex Bell</strong><small>Reader</small></div></div></aside><div class="ph-main"></div></div></section></main></html>');
  const result=await p.evaluate(scale=>{
   document.querySelector(".ph-main").hidden=matchMedia("(max-width:750px)").matches;const nodes=[...document.querySelectorAll(".ph-member *")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
   nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
   return [...document.querySelectorAll(".ph-face")].map(e=>{const r=e.getBoundingClientRect(),range=new Range();range.selectNodeContents(e);const glyphs=[...range.getClientRects()];
    return {photo:e.hasAttribute("data-portrait"),w:r.width,h:r.height,text:e.textContent,rects:glyphs.length,positive:glyphs.every(g=>g.width>0&&g.height>0),contained:glyphs.every(g=>g.left>=r.left-.5&&g.right<=r.right+.5&&g.top>=r.top-.5&&g.bottom<=r.bottom+.5),rowOverflow:e.parentElement.scrollWidth-e.parentElement.clientWidth};});
  },scale);
  for(const e of result.filter(e=>!e.photo)){
   assert.equal(e.rects,1,JSON.stringify(e));assert.ok(e.positive&&e.contained,JSON.stringify(e));
   assert.ok(Math.abs(e.w-e.h)<.5);if(scale===1)assert.equal(e.w,26);
  }
  assert.ok(result.every(e=>e.rowOverflow<=1),JSON.stringify(result));
  const photo=result.find(e=>e.photo);assert.equal(photo.w,26);assert.equal(photo.h,26);
 }
 assert.deepEqual(requests,[]);
});
