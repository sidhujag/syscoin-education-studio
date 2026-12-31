// Offline fictional public directory. Only passive native scroll and focus;
// no actual people, messages, permissions, app operation or network.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test,before,after}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=n=>fs.readFileSync(path.join(__dirname,"../portal",n),"utf8"),css=["style.css","participants.css"].map(read).join("\n"),source=read("participants.js");
for(const exact of ['const sidebar=node("aside","ph-sidebar"),identity=node("div","ph-identity")','const list=node("div","ph-list"),base=node("div","ph-main"),side=node("div","ph-side")','const directoryStatus=node("div","sr ph-directory-status")','directoryStatus.setAttribute("role","status");directoryStatus.setAttribute("aria-atomic","true")','sidebar.setAttribute("aria-label","Workspace");sidebar.append(identity,filter,directoryStatus,list)','space.append(sidebar,base,side)'])assert.ok(source.includes(exact),exact);
const fit=source.match(/^  const fit=\(\)=>\{[\s\S]*?^  \};/m)?.[0];assert.ok(fit,"exact passive viewport fit");
const engine=process.env.STUDIO_STATIC_WEBKIT==="1"?webkit:chromium;let browser;
before(async()=>browser=await engine.launch(engine===chromium?{executablePath:process.env.CHROME_PATH,ignoreDefaultArgs:["--hide-scrollbars"]}:{}));
after(()=>browser?.close());
for(const width of [390,1180])for(const dir of ["ltr","rtl"])for(const forced of ["none","active"])
test("Public directory native scrollbar contrast "+width+" "+dir+" "+forced,async t=>{
 const p=await browser.newPage({viewport:{width,height:640},offline:true,reducedMotion:"reduce",serviceWorkers:"block",forcedColors:forced,colorScheme:"dark"});
 t.after(()=>p.close());const requests=[],errors=[];p.on("pageerror",e=>errors.push(e.message));await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><header><div class="mast shell"><nav id="nav">Workspace</nav></div></header><main class="shell"><section id="participant-home"><div class="ph-space"><aside class="ph-sidebar" aria-label="Workspace"><div class="ph-identity"><span class="ph-text"><strong>Public directory</strong></span></div><label class="ph-search"><input type="search" aria-label="Find a person"></label><div class="sr ph-directory-status" role="status" aria-atomic="true"></div><div class="ph-list"></div></aside><div class="ph-main" hidden></div><div class="ph-side" hidden></div></div></section></main></html>');
 await p.evaluate(fit=>{
  const root=document.querySelector("#participant-home"),header=document.querySelector("body > header");Function("root","header",fit+";fit();")(root,header);
  const list=document.querySelector(".ph-list");for(let i=0;i<60;i++){const b=document.createElement("button");b.type="button";b.className="ph-member";b.textContent="Fictional reader "+String(i+1).padStart(2,"0");list.append(b);}
  window.clicks=[];window.wheels=0;window.wheelEnded=false;document.addEventListener("click",e=>{clicks.push(e.target.textContent);e.preventDefault()},true);
  list.addEventListener("wheel",e=>{if(e.isTrusted)wheels++},{passive:true});
  list.addEventListener("scrollend",e=>{if(e.isTrusted&&e.target===list&&wheels>0)wheelEnded=true;},{passive:true});
 },fit);
 const pane=p.locator(".ph-list"),first=p.locator(".ph-member").first();
 const state=()=>pane.evaluate(e=>{
  const s=getComputedStyle(e),a=e.getBoundingClientRect(),parent=getComputedStyle(e.parentElement),border=parseFloat(s.borderLeftWidth)+parseFloat(s.borderRightWidth);
  return {rect:a.toJSON(),clientWidth:e.clientWidth,clientLeft:e.clientLeft,offsetWidth:e.offsetWidth,gutter:e.offsetWidth-e.clientWidth-border,clientHeight:e.clientHeight,scrollHeight:e.scrollHeight,scrollTop:e.scrollTop,
   color:s.scrollbarColor,background:s.backgroundColor,parent:parent.backgroundColor,width:s.scrollbarWidth,direction:s.direction,forced:matchMedia("(forced-colors:active)").matches};
 });
 await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const before=await state();assert.ok(before.scrollHeight>before.clientHeight&&before.clientHeight>60&&before.rect.width>100&&before.rect.top>=0&&before.rect.bottom<=640+.6,JSON.stringify(before));
 // Capture the whole viewport; no locator screenshot or forced CSS scrollbar.
 // Edge bands stay in actual horizontal padding, not inside any row label.
 const shot=()=>p.screenshot({scale:"css",animations:"disabled",caret:"hide"});
 const ready=await shot();
 const x=before.rect.x+before.rect.width/2,y=before.rect.top+before.rect.height/2;
 await p.mouse.move(x,y);await p.mouse.wheel(0,Math.min(480,before.scrollHeight-before.clientHeight));
 await p.waitForFunction(()=>{const q=document.querySelector(".ph-list");return q.scrollTop>150&&wheels>0&&wheelEnded},undefined,{timeout:5000});
 const moved=await state(),afterScroll=await shot();
 assert.ok(moved.scrollTop>before.scrollTop);assert.deepEqual({...moved,scrollTop:before.scrollTop},before,"settled wheel movement preserves all other directory geometry and palette");
 // Compare actual colored raster coordinates in both edge bands. Only
 // pixels in the scrollbar stripe can move with the native thumb; text
 // remains within the production 13px padding plus row padding.
 const paint=await p.evaluate(async({before,ready,afterScroll})=>{
  const decode=async bytes=>{const image=new Image();image.src="data:image/png;base64,"+btoa(bytes.map(x=>String.fromCharCode(x)).join(""));await image.decode();const c=new OffscreenCanvas(image.naturalWidth,image.naturalHeight),ctx=c.getContext("2d");ctx.drawImage(image,0,0);return {w:c.width,h:c.height,data:ctx.getImageData(0,0,c.width,c.height).data};};
  const [a,b]=await Promise.all([decode(ready),decode(afterScroll)]);
  const rect=before.rect,left=Math.max(0,Math.ceil(rect.left)),right=Math.min(a.w,Math.floor(rect.right)),top=Math.max(0,Math.ceil(rect.top)+1),bottom=Math.min(a.h,Math.floor(rect.bottom)-1),band=Math.min(12,Math.max(5,Math.ceil(before.gutter)||10));
  const key=(img,x,y)=>{const p=(y*img.w+x)*4;return [...img.data.slice(p,p+3)].join(",");};
  const parse=s=>(s.match(/rgba?\(([^)]*)\)/)||[])[1]?.split(/[ ,/]+/).slice(0,3).join(",")||null;
  const track=parse(before.parent),thumb=parse(before.color),result=[];
  const count=(m,v)=>m.set(v,(m.get(v)||0)+1),topColors=m=>[...m].sort((a,b)=>b[1]-a[1]).slice(0,12);
  for(const [edge,x0,x1] of [["left",left,Math.min(right,left+band)],["right",Math.max(left,right-band),right]]){
    const prior=new Map(),next=new Map(),changes=new Map();let changed=0,thumbEnter=0,thumbLeave=0,matchedTrack=0;
    for(let y=top;y<bottom;y++)for(let x=x0;x<x1;x++){
      const u=key(a,x,y),v=key(b,x,y);count(prior,u);count(next,v);
      if(u===track||v===track)matchedTrack++;
      if(u!==v){changed++;count(changes,u+"->"+v);if(v===thumb&&u!==thumb)thumbEnter++;if(u===thumb&&v!==thumb)thumbLeave++;}
    }
    result.push({edge,band,prior:topColors(prior),next:topColors(next),changes:topColors(changes),changed,thumbEnter,thumbLeave,matchedTrack});
  }
  return {track,thumb,edges:result};
 },{before,ready:[...ready],afterScroll:[...afterScroll]});
 // A real keyboard route remains possible after deliberate scrolling.
 await first.focus();await p.keyboard.press("Tab");
 const focus=await p.locator(".ph-member").nth(1).evaluate(e=>{const r=e.getBoundingClientRect();return {focused:e===document.activeElement,keyboard:e.matches(":focus-visible"),hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
 assert.ok(focus.focused&&focus.keyboard&&focus.hit,JSON.stringify(focus));assert.ok(await p.evaluate(()=>wheels>0&&wheelEnded));assert.deepEqual(await p.evaluate(()=>clicks),[]);assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);
 const observed=paint.edges.find(edge=>edge.thumbEnter>0&&edge.thumbLeave>0&&edge.matchedTrack>0);
 const contrast=(a,b)=>{const lum=v=>v.split(",").map(n=>Number(n)/255).map(n=>n<=.04045?n/12.92:((n+.055)/1.055)**2.4).reduce((s,n,i)=>s+n*[.2126,.7152,.0722][i],0);const x=lum(a),y=lum(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05);};
 const ratio=observed?contrast(paint.thumb,paint.track):null;
 console.log("DIRECTORY_SCROLLBAR_NATIVE",JSON.stringify({engine:engine.name(),width,dir,forced,before,moved,paint,focus,ratio,visibleCustomThumb:!!observed}));
 // For an exposed native scrollbar, the measured thumb and track must
 // be the actual moving raster colors. An overlay not captured by the
 // engine is only scroll/focus/computed-style coverage, never paint.
 if(forced==="none"){
   assert.equal(paint.thumb,"102,132,120","the public directory uses the existing higher-contrast muted grip ink");
   assert.equal(paint.track,"13,21,19");
   if(engine===chromium||before.gutter>0||observed){
     assert.ok(observed&&ratio>=3,JSON.stringify({ratio,paint}));
   }else assert.equal(engine,webkit,"an unpainted custom overlay is not contrast evidence");
 }else{
   assert.ok(before.forced&&!before.color.includes("102, 132, 120"),"forced colors retain the browser's prior palette");
   if(engine===chromium){
     assert.equal(before.color,"auto");
     const native=paint.edges.find(edge=>edge.changed>0&&edge.prior.length>=2);
     assert.ok(native&&contrast(native.prior[0][0],native.prior[1][0])>=3,JSON.stringify(paint));
   }
 }
});
