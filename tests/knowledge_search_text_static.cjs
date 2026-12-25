// Inert native glyph raster only. Fictional search text, no application,
// search requests, actual records, or activated controls.
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core");
const css=["style","knowledge"].map(f=>fs.readFileSync(path.join(__dirname,"../portal/"+f+".css"),"utf8")).join("\n");
const text="عَرَبِيّ";
const html=`<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}</style>
<dialog id="knowledge" aria-labelledby="knowledge-title">
<div class="kb-top"><h2 id="knowledge-title">Knowledge</h2><button type="button" id="knowledge-close">×</button></div>
<div class="kb-body"><div class="kb-browser"><div class="kb-query">
<label><svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
<input type="search" id="knowledge-search" maxlength="128" autocomplete="off" aria-label="Search knowledge" enterkeyhint="search" value="${text}"></label>
<div id="knowledge-filters" role="group" aria-label="Filter by type"><button type="button">All</button><button type="button">Guides</button></div></div>
<div id="knowledge-results" aria-label="Fictional results" role="region"><div id="knowledge-list"><article class="kb-entry"><button type="button" class="kb-card"><strong>Fictional guide</strong></button></article></div></div></div></div>
</dialog></html>`;
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const palettes=[["none","dark"],["active","light"],["active","dark"]];
for(const width of [320,568,1180])for(const scale of [1,2])for(const [forced,scheme] of palettes)
test(`Passive Knowledge search text ${width} ${scale}× ${forced} ${scheme}`,async t=>{
  const p=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:"block"});
  t.after(()=>p.close());
  const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.emulateMedia({forcedColors:forced,colorScheme:scheme,reducedMotion:"reduce"});
  await p.setContent(html);
  const g=await p.evaluate(scale=>{
    document.querySelector("dialog").showModal();
    window.activations=[];document.addEventListener("click",e=>{activations.push("click");e.preventDefault();});
    const e=document.querySelector("#knowledge-search");
    e.style.fontSize=parseFloat(getComputedStyle(e).fontSize)*scale+"px";
    const s=getComputedStyle(e),r=e.getBoundingClientRect(),results=document.querySelector("#knowledge-results");
    const c=document.createElement("canvas").getContext("2d");c.font=s.fontSize+" "+s.fontFamily;
    const m=c.measureText(e.value);
    return {width:r.width,height:r.height,top:r.top,bottom:r.bottom,ascent:m.actualBoundingBoxAscent,
      descent:m.actualBoundingBoxDescent,exact:e.value,resultsHeight:results.clientHeight,outline:getComputedStyle(e.parentElement).outlineStyle};
  },scale);
  const input=p.locator("#knowledge-search");
  assert.equal(g.exact,text);
  assert.ok(g.width>0&&g.top>=0&&g.bottom<=340&&g.resultsHeight>0,JSON.stringify(g));
  if(scale===1)assert.equal(g.height,40,"ordinary geometry unchanged");
  // Compare the rendered glyph ink against a deliberately taller version of
  // the same native input, not merely the declared CSS size or canvas metric.
  const raw=await input.screenshot({scale:"css"});
  await input.evaluate(e=>{e.style.height=Math.max(40,parseFloat(getComputedStyle(e).fontSize)*2.25)+"px";});
  const reference=await input.screenshot({scale:"css"});
  const raster=await p.evaluate(async ([a,b])=>{
    async function mask(bytes){
      const im=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"}));
      const c=new OffscreenCanvas(im.width,im.height),ctx=c.getContext("2d");
      ctx.drawImage(im,0,0);
      const data=ctx.getImageData(0,0,im.width,im.height).data;
      const sample=(Math.floor(im.width*.85)+Math.floor(im.height/2)*im.width)*4;
      const bg=[data[sample],data[sample+1],data[sample+2]],points=[];
      for(let y=0;y<im.height;y++)for(let x=0;x<Math.floor(im.width*.7);x++){
        const i=(y*im.width+x)*4;
        if(Math.max(...bg.map((v,j)=>Math.abs(v-data[i+j])))>65)points.push([x,y]);
      }
      if(!points.length)return {count:0,height:im.height,mask:[]};
      const minX=Math.min(...points.map(p=>p[0])),minY=Math.min(...points.map(p=>p[1])),maxY=Math.max(...points.map(p=>p[1]));
      return {minY,maxY,count:points.length,height:im.height,inkHeight:maxY-minY+1,mask:points.map(([x,y])=>(x-minX)+","+(y-minY))};
    }
    const one=await mask(a),two=await mask(b),m=new Set(two.mask),n=new Set(one.mask);
    const diff=[...m].filter(v=>!n.has(v)).length+[...n].filter(v=>!m.has(v)).length;
    delete one.mask;delete two.mask;return {one,two,diff};
  },[[...raw],[...reference]]);
  assert.ok(raster.one.count>0&&raster.two.count>0,JSON.stringify(raster));
  assert.equal(raster.one.inkHeight,raster.two.inkHeight,JSON.stringify({g,raster}));
  assert.ok(raster.diff<=Math.max(3,Math.ceil(raster.two.count*.01)),JSON.stringify({g,raster}));
  assert.ok(raster.one.minY>=2&&raster.one.maxY<=raster.one.height-3,JSON.stringify({g,raster}));
  assert.ok(raster.one.inkHeight>=g.ascent+g.descent-2,JSON.stringify({g,raster}));
  await input.evaluate(e=>e.style.removeProperty("height"));
  await input.focus();
  const focused=await input.evaluate(e=>({owned:document.activeElement===e,visible:e.matches(":focus-visible"),raw:e.value,outline:getComputedStyle(e.parentElement).outlineStyle}));
  assert.ok(focused.owned&&focused.visible&&focused.raw===text,JSON.stringify(focused));
  if(forced==="active")assert.equal(focused.outline,"solid");
  assert.deepEqual(requests,[]);assert.deepEqual(await p.evaluate(()=>activations),[]);
});
