// Literal app header icon states only; no app, preferences or activation.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path"),{chromium}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal"),css=["style","participants","apps"].map(f=>fs.readFileSync(path.join(portal,f+".css"),"utf8")).join("\n");
const source=fs.readFileSync(path.join(portal,"apps.js"),"utf8"),pinPath=source.match(/\bpin:"([^"]+)"/)[1];
assert.ok(source.includes('pin.title=pin.ariaLabel=app.pinned?"Unpin app":"Pin app"'));
assert.ok(source.includes('pin.dataset.panelControl=app.pinned?"unpin":"pin"'));
const icon=d=>'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+d+'"/></svg>';
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,1180])for(const scale of [1,2])for(const context of ["panel","participant"])for(const [forcedColors,colorScheme] of [["none","dark"],["active","light"],["active","dark"]])
test(`App pinned icon native paint ${width} ${scale}x ${context} ${forcedColors} ${colorScheme}`,async t=>{
 const p=await browser.newPage({viewport:{width,height:480},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});await p.emulateMedia({forcedColors,colorScheme});
 const panel='<section class="ap-panel"><div class="ap-top"><button id="before" type="button" class="ap-btn ap-icon" aria-label="Back">'+icon("M15 5l-7 7 7 7")+'</button><h2>Fictional app</h2><button id="pin" type="button" class="ap-btn ap-icon ap-pin" data-panel-control="pin" aria-label="Pin app" title="Pin app">'+icon(pinPath)+'</button><button id="after" type="button" class="ap-btn ap-icon ap-size" aria-label="Expand">'+icon("M4 10V4h6m4 0h6v6M4 14v6h6m4 0h6v-6")+'</button></div></section>';
 await p.setContent('<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'#pin{transition:none!important}</style><main class="shell">'+(context==="participant"?'<div id="participant-home">'+panel+'</div>':panel)+'</main></html>');
 await p.evaluate(scale=>{
  const nodes=[...document.querySelectorAll(".ap-panel,.ap-panel *")].filter(e=>e instanceof HTMLElement),sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
  nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");window.activations=[];document.addEventListener("click",e=>{activations.push(e.target.id);e.preventDefault()});
 },scale);
 await p.mouse.move(width-1,479);await p.evaluate(()=>document.activeElement.blur());
 const pin=p.locator("#pin"),measure=()=>pin.evaluate(e=>{
  const path=e.querySelector("path"),svg=e.querySelector("svg"),s=getComputedStyle(e),paint=getComputedStyle(path),r=e.getBoundingClientRect(),q=svg.getBoundingClientRect();
  const box=b=>[b.x,b.y,b.width,b.height];
  return {box:box(r),icon:box(q),path:path.getAttribute("d"),fill:paint.fill,stroke:paint.stroke,fg:s.color,bg:s.backgroundColor,
   label:e.getAttribute("aria-label"),title:e.title,pressed:e.getAttribute("aria-pressed"),state:e.dataset.panelControl,
   focus:e===document.activeElement&&e.matches(":focus-visible"),outline:s.outlineStyle,outlineWidth:parseFloat(s.outlineWidth),
   forced:matchMedia("(forced-colors:active)").matches,hit:r.top>=0&&r.bottom<=innerHeight&&r.left>=0&&r.right<=innerWidth&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
 });
 const setState=state=>pin.evaluate((e,state)=>{e.dataset.panelControl=state;e.title=e.ariaLabel=state==="unpin"?"Unpin app":"Pin app";},state);
 const tabPin=async()=>{await p.locator("#before").focus();await p.keyboard.press("Tab");assert.ok(await pin.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));};
 const leavePin=async()=>{await p.keyboard.press("Tab");assert.ok(await p.locator("#after").evaluate(e=>e===document.activeElement));await p.evaluate(()=>document.activeElement.blur());};
 // Compare unfocused rasters after the same native focus round trip.
 // The participant's forced-dark compositing can otherwise round glyph
 // anti-aliasing by one channel value after its first focus cycle.
 const initial=await measure();await tabPin();await leavePin();
 const idle=await measure(),idleImage=await pin.screenshot({animations:"disabled"});assert.deepEqual(idle,initial);
 await setState("unpin");
 const selected=await measure(),selectedImage=await pin.screenshot({animations:"disabled"}),change=await rasterChange(p,idleImage,selectedImage);
 console.log("APP_PIN_PAINT",JSON.stringify({width,scale,context,forcedColors,colorScheme,idle,selected,change}));
 assert.deepEqual(selected.box,idle.box);assert.deepEqual(selected.icon,idle.icon);assert.equal(selected.path,idle.path);
 assert.ok(idle.hit&&selected.hit&&!idle.focus&&!selected.focus&&idle.box[2]===44&&idle.box[3]===44);
 assert.equal(idle.forced,forcedColors==="active");assert.equal(idle.pressed,null);assert.equal(selected.pressed,null);
 assert.deepEqual([idle.label,idle.title,idle.state,selected.label,selected.title,selected.state],["Pin app","Pin app","pin","Unpin app","Unpin app","unpin"]);
 assert.ok(change.sameSize&&change.changed>3&&change.maxRGB>2,"Pinned icon must have different native paint: "+JSON.stringify(change));
 if(forcedColors==="active"){
   assert.equal(idle.fill,"none");assert.notEqual(selected.fill,"none");
   // Isolate the shape marker from the theme and from keyboard focus.
   await pin.evaluate(e=>e.querySelector("svg").style.setProperty("fill","none","important"));
   const bare=await pin.screenshot({animations:"disabled"});
   await pin.evaluate(e=>e.querySelector("svg").style.removeProperty("fill"));
   const marker=await rasterChange(p,bare,selectedImage);
   console.log("APP_PIN_MARKER",JSON.stringify({width,scale,context,forcedColors,colorScheme,marker}));
   assert.ok(marker.sameSize&&marker.changed>3&&marker.maxRGB>2,JSON.stringify(marker));
 }else{assert.notEqual(idle.bg,selected.bg);assert.equal(idle.fill,selected.fill);}
 await tabPin();
 const focused=await measure();assert.ok(focused.focus&&focused.outline==="solid"&&focused.outlineWidth>=2);assert.deepEqual(focused.box,selected.box);assert.equal(focused.fill,selected.fill);
 const ring=await p.screenshot({animations:"disabled"});
 await pin.evaluate(e=>e.style.setProperty("outline-style","none","important"));
 const noRing=await p.screenshot({animations:"disabled"});
 await pin.evaluate(e=>e.style.removeProperty("outline-style"));
 const focusPaint=await rasterChange(p,noRing,ring);assert.ok(focusPaint.sameSize&&focusPaint.changed>3&&focusPaint.maxRGB>2,JSON.stringify(focusPaint));
 await leavePin();assert.equal((await measure()).fill,selected.fill);
 await setState("pin");
 const restored=await measure();assert.deepEqual(restored,idle);
 const region={left:idle.icon[0]-idle.box[0],right:idle.icon[0]-idle.box[0]+idle.icon[2],top:idle.icon[1]-idle.box[1],bottom:idle.icon[1]-idle.box[1]+idle.icon[3]};
 const restoredPaint=await rasterChange(p,idleImage,await pin.screenshot({animations:"disabled"}),region);
 // The original unfilled participant icon already has eight RGB1
 // compositor-rounding pixels outside its glyph box after this round trip
 // in forced dark. Require exact icon restoration, not an alpha or shape tolerance.
 if(context==="participant"&&forcedColors==="active"&&colorScheme==="dark")
   assert.ok(restoredPaint.sameSize&&!restoredPaint.alphaChanged&&restoredPaint.insideMaxRGB===0&&restoredPaint.outsideMaxRGB<=1&&restoredPaint.changed<=8,JSON.stringify(restoredPaint));
 else restoredRaster(restoredPaint);
 console.log("APP_PIN_RESTORED",JSON.stringify({width,scale,context,forcedColors,colorScheme,restoredPaint,focusPaint}));
 assert.deepEqual(requests,[]);assert.deepEqual(await p.evaluate(()=>activations),[]);
});
