// Inert native SVG contrast only. Fictional fixed coordinates and text;
// no app, chart computation, actual data, media, actions, or requests.
const {before,after,test}=require("node:test");
const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const css=["style","apps"].map(name=>fs.readFileSync(path.resolve(__dirname,"../portal/"+name+".css"),"utf8")).join("\n");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const containers={
  panel:'<section class="ap-panel">',
  participant:'<section id="participant-home"><article class="ap-card">',
  owner:'<section class="apps-inline"><article class="ap-card">'
};
const documentFor=host=>'<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+ containers[host] +'<div class="ap-result"><div class="ap-series"><div class="ap-plot" aria-hidden="true"><div class="ap-range"><span>98</span><span>12</span></div><svg viewBox="0 0 300 100" preserveAspectRatio="none"><polyline stroke="currentColor" vector-effect="non-scaling-stroke" points="4,50 150,50 296,50" stroke-width="2"/><path stroke="currentColor" vector-effect="non-scaling-stroke" d="M296,50h0.01" stroke-width="6"/></svg></div><ol role="list" aria-label="3 values in order"><li>12</li><li>55</li><li>98</li></ol></div></div>'+(host==="panel"?'':'</article>')+'</section>';
const cases=[["none","dark"],["active","light"],["active","dark"]];
for(const host of Object.keys(containers))for(const width of [320,1180])for(const scale of [1,2])for(const [forced,scheme] of cases)test("Passive plot contrast "+host+" "+width+" "+scale+"× "+forced+" "+scheme,async t=>{
  const p=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
  const requests=[];await p.route("**/*",route=>{requests.push(route.request().url());return route.abort();});
  await p.emulateMedia({forcedColors:forced,colorScheme:scheme,reducedMotion:"reduce"});
  await p.setContent(documentFor(host));
  await p.evaluate(scale=>{
    window.clicks=0;document.addEventListener("click",()=>clicks++);
    const nodes=[...document.querySelectorAll(".ap-range span,.ap-series li")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
    nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  },scale);
  const svg=p.locator(".ap-plot svg");
  assert.deepEqual(await svg.evaluate(e=>[!!e.closest(".ap-panel"),!!e.closest("#participant-home")]),[host==="panel",host==="participant"]);
  const source=await svg.evaluate(e=>({color:getComputedStyle(e).color,stroke:getComputedStyle(e.querySelector("polyline")).stroke,marker:getComputedStyle(e.querySelector("path")).stroke,width:e.getBoundingClientRect().width,height:e.getBoundingClientRect().height}));
  assert.ok(source.width>0&&source.height>0);
  // A chat card is narrower than the viewport on desktop. The chart
  // should use all the room remaining beside its scale.
  const plot=await svg.evaluate(e=>{
    const row=e.closest(".ap-plot");
    return {width:row.getBoundingClientRect().width,scale:row.querySelector(".ap-range").getBoundingClientRect().width,
      gap:parseFloat(getComputedStyle(row).columnGap)};
  });
  assert.ok(source.width>=plot.width/2&&source.height>=72&&
    Math.abs(source.width+plot.scale+plot.gap-plot.width)<1,JSON.stringify({plot,source}));
  assert.equal(source.stroke,source.color);assert.equal(source.marker,source.color);
  if(forced==="none")assert.equal(source.color,"rgb(146, 234, 192)","ordinary accent unchanged");
  const raster=await svg.screenshot({animations:"disabled",scale:"css"});
  // Decode only the screenshot of this inert SVG in the browser. Sample the
  // actual raster (not only computed styles) against its visible background.
  const pixels=await p.evaluate(async png=>{
    const b=await createImageBitmap(new Blob([new Uint8Array(png)],{type:"image/png"}));
    const c=new OffscreenCanvas(b.width,b.height),ctx=c.getContext("2d");ctx.drawImage(b,0,0);
    const {width:w,height:h}=c,data=ctx.getImageData(0,0,w,h).data;
    const at=(x,y)=>Array.from(data.slice((y*w+x)*4,(y*w+x)*4+3));
    const luminance=rgb=>rgb.map(v=>v/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4).reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0);
    const bg=at(Math.floor(w/2),Math.floor(h/4)),base=luminance(bg);
    const contrast=rgb=>{const l=luminance(rgb);return (Math.max(l,base)+.05)/(Math.min(l,base)+.05);};
    const sample=(x,r,offLine=false)=>{let best=1;for(let dx=-r;dx<=r;dx++)for(let dy=-4;dy<=4;dy++){
      if(offLine&&Math.abs(dy)<2)continue;
      const px=Math.min(w-1,Math.max(0,x+dx)),py=Math.min(h-1,Math.max(0,Math.floor(h/2)+dy));
      best=Math.max(best,contrast(at(px,py)));
    }return best;};
    return {line:[.2,.35,.5,.65,.8].map(f=>sample(Math.floor(w*f),1)),point:sample(Math.floor(w*296/300),3,true)};
  },[...raster]);
  assert.ok(pixels.line.every(v=>v>=3)&&pixels.point>=3,JSON.stringify({forced,scheme,source,pixels}));
  // The endpoint witness is independent of the underlying 2px line.
  const marker=svg.locator("path");
  await marker.evaluate(e=>e.style.display="none");
  const hidden=await rasterChange(p,raster,await svg.screenshot({animations:"disabled",scale:"css"}));
  assert.ok(hidden.sameSize&&hidden.changed>3&&hidden.maxRGB>2,JSON.stringify(hidden));
  await marker.evaluate(e=>e.style.removeProperty("display"));
  restoredRaster(await rasterChange(p,raster,await svg.screenshot({animations:"disabled",scale:"css"})));
  const labels=p.locator(".ap-range span");assert.deepEqual(await labels.allTextContents(),["98","12"]);
  for(const [i,label] of (await labels.all()).entries()){
    await label.scrollIntoViewIfNeeded();
    const shot=()=>label.screenshot({animations:"disabled",scale:"css"});
    const painted=c=>c.sameSize&&!c.alphaChanged&&c.changed>3&&c.maxRGB>32;
    const ink=async()=>{
      const before=await shot(),prior=await label.evaluate(e=>{const old=e.style.cssText;e.style.setProperty("opacity","0","important");return old;});
      try{return await rasterChange(p,before,await shot());}
      finally{await label.evaluate((e,old)=>e.style.cssText=old,prior);}
    };
    const before=await shot(),change=await ink();assert.ok(painted(change),JSON.stringify({i,change}));
    restoredRaster(await rasterChange(p,before,await shot()));
    if(host==="panel"&&width===320&&scale===1&&forced==="none"&&i===0){
      await label.evaluate(e=>e.style.setProperty("opacity","0","important"));
      const absent=await ink();assert.ok(!painted(absent),"Invisible scale label must fail paint oracle");restoredRaster(absent);
      await label.evaluate(e=>e.style.removeProperty("opacity"));restoredRaster(await rasterChange(p,before,await shot()));
    }
  }
  assert.deepEqual(await p.locator(".ap-series li").allTextContents(),["12","55","98"]);
  assert.ok((await p.locator(".ap-series ol").ariaSnapshot()).includes("3 values in order"));
  assert.equal(await p.evaluate(()=>clicks),0);assert.deepEqual(requests,[]);
});
