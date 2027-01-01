// Inert fictional status label; no app, asynchronous work, requests or handlers.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const css=fs.readFileSync(path.resolve(__dirname,"../portal/style.css"),"utf8");
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
for(const width of [320,1180])for(const scale of [1,3])
for(const [forcedColors,colorScheme,reducedMotion] of [
  ["active","light","no-preference"],["active","dark","no-preference"],
  ["active","light","reduce"],["active","dark","reduce"],
  ["none","dark","no-preference"],["none","dark","reduce"]
])test(`Fictional loading cue ${width} ${scale}x ${forcedColors} ${colorScheme} ${reducedMotion}`,async t=>{
  const p=await browser.newPage({viewport:{width,height:400},offline:true,serviceWorkers:"block"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.emulateMedia({forcedColors,colorScheme,reducedMotion});
  await p.setContent('<!doctype html><html lang="en" dir="ltr"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+' .still-loading[data-hide-ring]::before{visibility:hidden!important}.still-loading[data-mute-ring]::before{opacity:0!important} </style><p class="still-loading" style="display:inline-block;margin:20px">Reading</p></html>');
  const label=p.locator(".still-loading");
  const info=await label.evaluate((e,scale)=>{
    e.style.fontSize=parseFloat(getComputedStyle(e).fontSize)*scale+"px";
    const s=getComputedStyle(e,"::before"),r=e.getBoundingClientRect(),text=new Range();
    text.selectNodeContents(e);
    const tr=text.getBoundingClientRect(),animations=document.getAnimations().filter(a=>a.animationName==="reading");
    for(const a of animations){a.pause();a.currentTime=0;}
    return {text:e.textContent,animation:s.animationName,animations:animations.length,
      colors:[s.borderTopColor,s.borderRightColor,s.borderBottomColor,s.borderLeftColor],
      ringWidth:parseFloat(s.width),textLeft:tr.left-r.left,box:r.toJSON()};
  },scale);
  assert.equal(info.text,"Reading");
  assert.ok(info.box.x>=0&&info.box.right<=width&&info.ringWidth>0&&info.textLeft>=info.ringWidth);
  const target=forcedColors==="active"&&reducedMotion==="no-preference";
  assert.equal(info.animations,reducedMotion==="reduce"?0:1);
  const shot=()=>label.screenshot({animations:"allow",scale:"css",caret:"hide"});
  const first=await shot();
  await p.evaluate(()=>{for(const a of document.getAnimations())if(a.animationName==="reading")a.currentTime=450;});
  const second=await shot();
  const diff=await rasterChange(p,first,second,{left:0,top:0,right:Math.ceil(info.textLeft),bottom:Math.ceil(info.box.height)});
  assert.ok(diff.sameSize&&diff.outsideMaxRGB<=2,JSON.stringify(diff));
  if(target)assert.ok(diff.insideChanged>info.ringWidth&&diff.insideMaxRGB>=64,JSON.stringify(diff));
  if(target){
    // The document's color scheme and the system palette can differ from
    // the emulated preference. Sample the same system colors independently.
    const [canvasText,canvas]=await p.evaluate(()=>{
      const sample=document.createElement("span");
      sample.style.cssText="position:fixed;visibility:hidden;forced-color-adjust:none;color:CanvasText;background:Canvas";
      document.body.append(sample);
      const {color,backgroundColor}=getComputedStyle(sample);
      sample.remove();
      return [color,backgroundColor];
    });
    assert.notEqual(canvasText,canvas);
    assert.deepEqual(info.colors,[canvasText,canvasText,"rgba(0, 0, 0, 0)","rgba(0, 0, 0, 0)"]);
  }
  if(reducedMotion==="reduce")assert.ok(diff.changed<=3&&diff.maxRGB<=2,JSON.stringify(diff));
  const region={left:0,top:0,right:Math.ceil(info.textLeft),bottom:Math.ceil(info.box.height)};
  const painted=c=>c.sameSize&&!c.alphaChanged&&c.insideChanged>3&&c.insideMaxRGB>=32&&c.outsideMaxRGB<=2;
  await label.evaluate(e=>e.dataset.hideRing="");const hidden=await shot();
  const ring=await rasterChange(p,second,hidden,region);
  assert.ok(painted(ring),"Visible loading ring: "+JSON.stringify(ring));
  await label.evaluate(e=>delete e.dataset.hideRing);restoredRaster(await rasterChange(p,second,await shot()));
  if(width===320&&scale===1&&forcedColors==="none"&&reducedMotion==="reduce"){
    await label.evaluate(e=>e.dataset.muteRing="");const invisible=await shot();
    await label.evaluate(e=>e.dataset.hideRing="");const absent=await rasterChange(p,invisible,await shot(),region);
    assert.ok(!painted(absent),"An invisible ring must fail the paint oracle");restoredRaster(absent);
    await label.evaluate(e=>{delete e.dataset.hideRing;delete e.dataset.muteRing;});restoredRaster(await rasterChange(p,second,await shot()));
  }
  assert.equal(await label.innerText(),"Reading");assert.deepEqual(requests,[]);
});

for(const dir of ["ltr","rtl"])for(const scale of [1,3])
test(`Fictional loading cue inline gap ${dir} ${scale}x`,async t=>{
  const p=await browser.newPage({viewport:{width:320,height:400},offline:true,serviceWorkers:"block"});
  t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await p.emulateMedia({reducedMotion:"reduce"});
  await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><p class="still-loading" style="display:inline-block;margin:20px">Reading</p></html>');
  const margins=await p.locator(".still-loading").evaluate((e,scale)=>{
    e.style.fontSize=parseFloat(getComputedStyle(e).fontSize)*scale+"px";
    const s=getComputedStyle(e,"::before");
    return {direction:s.direction,font:parseFloat(s.fontSize),left:parseFloat(s.marginLeft),right:parseFloat(s.marginRight)};
  },scale);
  assert.equal(margins.direction,dir);
  const [inside,outside]=dir==="rtl"?[margins.left,margins.right]:[margins.right,margins.left];
  assert.ok(Math.abs(inside-.48*margins.font)<.1&&outside===0,JSON.stringify(margins));
  assert.deepEqual(requests,[]);
});
