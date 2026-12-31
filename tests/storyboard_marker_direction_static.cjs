// Detached fictional transcript geometry and marker paint; no app, media, or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const css=fs.readFileSync(path.join(__dirname,"../portal/style.css"),"utf8");
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,1180])for(const scale of [1,2])for(const dir of ["ltr","rtl"])test("Storyboard logical marker gutter "+[width,scale,dir].join(" "),async t=>{
  const p=await browser.newPage({viewport:{width,height:640},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.setContent('<!doctype html><html dir="'+dir+'"><style>'+css+'</style><main style="margin:22px"><details open class="trace"><summary>Details</summary><div><section class="storyboard"><ol><li><small>Scene: introduction</small><p>Fictional caption for a local example.</p></li></ol></section></div></details></main></html>');
  const geometry=await p.evaluate(({scale,dir})=>{
    const root=document.documentElement,list=document.querySelector(".storyboard ol"),row=list.firstElementChild;
    const sizes=[root,...row.querySelectorAll("*")].map(e=>[e,parseFloat(getComputedStyle(e).fontSize)]);
    const marker=parseFloat(getComputedStyle(row,"::marker").fontSize),enlarge=document.createElement("style");
    for(const [el,size] of sizes)el.style.fontSize=size*scale+"px";
    enlarge.textContent=".storyboard li::marker{font-size:"+marker*scale+"px}";document.head.append(enlarge);
    const r=list.getBoundingClientRect(),l=row.getBoundingClientRect(),rtl=dir==="rtl";
    const start=rtl?r.right-l.right:l.left-r.left,end=rtl?l.left-r.left:r.right-l.right;
    const left=Math.ceil(rtl?l.right:r.left),right=Math.floor(rtl?r.right:l.left);
    return {markerType:getComputedStyle(row).listStyleType,markerContent:getComputedStyle(row,"::marker").content,start,end,expected:1.4*parseFloat(getComputedStyle(root).fontSize),
      full:r.left>=0&&r.right<=innerWidth&&document.documentElement.scrollWidth<=innerWidth+1,
      text:row.querySelector("p").textContent,clip:{x:left,y:Math.floor(l.top),width:right-left,height:Math.ceil(l.bottom)-Math.floor(l.top)}};
  },{scale,dir});
  assert.ok(geometry.full&&Math.abs(geometry.start-geometry.expected)<=1&&Math.abs(geometry.end)<=1,JSON.stringify(geometry));
  assert.equal(geometry.markerType,"decimal");assert.equal(geometry.markerContent,"normal");
  assert.equal(geometry.text,"Fictional caption for a local example.");
  const shot=()=>p.screenshot({clip:geometry.clip,scale:"css",animations:"disabled"});
  const painted=await shot();
  const hiddenStyle=await p.addStyleTag({content:".storyboard li::marker{color:transparent!important}"});
  const hidden=await shot();await hiddenStyle.evaluate(e=>e.remove());
  const ink=await rasterChange(p,hidden,painted);
  assert.ok(ink.sameSize&&ink.changed>3&&ink.maxRGB>=64,JSON.stringify(ink));
  restoredRaster(await rasterChange(p,painted,await shot()));
  assert.deepEqual(requests,[]);
});
