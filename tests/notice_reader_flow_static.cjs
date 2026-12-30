// Native detached notice reading/focus only. No application or dismissal.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8");
const css=read("style.css"),source=read("app.js"),ui=read("ui.js"),markup=read("index.html").match(/<div id="alert" role="status">.*?<\/div><\/div>/)?.[0];
const helper=source.match(/function revealNoticeFocus\((?:event)?\)\{[\s\S]*?window.addEventListener\("resize",revealNoticeFocus\);/)?.[0];
const reader=ui.match(/export function watchReaderScroll\([\s\S]*?\n}/)?.[0]?.replace(/^export /,"");
const build=source.match(/const row=node\("div","delivery-notice"\),dismiss=node\("button","quiet dismiss-notice","Dismiss"\);/)?.[0];
const copy=source.match(/row\.append\(node\("span","",message\),dismiss\);/)?.[0];
assert.ok(markup&&helper&&reader&&build&&copy,"actual neutral notice markup, constructor and focus observer");
const prior=helper.replace(/  const dismiss=panel\.querySelector\("\.dismiss-notice"\);[\s\S]*?  if\(panel.contains\(retry\)/,'  if(panel.contains(retry)').replace(/  \/\/ A capped sticky reader[\s\S]*?  if\(!button\|\|!dismiss\)return;/,'  if(!button||!panel.querySelector(".delivery-notice"))return;').replace(/let noticeFrame=null;\nconst noticeSize=new ResizeObserver\(\(\)=>\{[\s\S]*?\n\}\);/, 'const noticeSize=new ResizeObserver(revealNoticeFocus);');
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const message="A fictional example could not be displayed. Try again.";
async function testPage(t){
 const p=await browser.newPage({offline:true,serviceWorkers:"block",reducedMotion:"reduce"}),errors=[];
 p.on("pageerror",error=>errors.push({kind:"pageerror",message:error.message}));
 await p.exposeBinding("_noticeTestWindowError",(_source,error)=>errors.push({kind:"window",...error}));
 t.after(async()=>{try{await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));assert.deepEqual(errors,[],"no real window/ResizeObserver errors");}finally{await p.close()}});
 return p;
}
const settle=p=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
async function mount(p,width,height,dir,scale,old=false,noReveal=false,staticReference=false){
 await p.setViewportSize({width,height});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+(staticReference?'\n#alert:has(.delivery-notice){position:static;max-height:none;overflow:visible}':'')+'</style><main class="shell"><button id="before">Before</button><button id="logout" hidden>Sign out</button>'+markup+'<div id="workspace"><button id="after">Continue</button><p>'+("Fictional text. ".repeat(80))+'</p></div></main></html>',{waitUntil:"domcontentloaded"});
 await p.addScriptTag({content:'window._noticeTestPhase="mount";window.addEventListener("error",event=>window._noticeTestWindowError({message:event.message,phase:window._noticeTestPhase}));'});
 // Only the actual neutral row and focus helper, never the delivery action.
 const script=old?prior:noReveal?helper.replace("if(flow||parked){","if(flow||parked||window._testSuppressReveal){").replace("if(flow&&changed&&!parked&&panel.contains(button))","if(flow&&changed&&!parked&&!window._testSuppressReveal&&panel.contains(button))").replace("if(flow&&!parked&&panel.contains(button)&&(changed||event?.type===\"focusin\"))","if(flow&&!parked&&!window._testSuppressReveal&&panel.contains(button)&&(changed||event?.type===\"focusin\"))").replace("if(flow&&!motion&&panel.contains(button))","if(flow&&!motion&&!window._testSuppressReveal&&panel.contains(button))"):helper;
 await p.addScriptTag({content:'(()=>{const $=id=>document.getElementById(id);let signOutReader;'+reader+'\nconst node=(tag,cls,text)=>{const el=document.createElement(tag);if(cls)el.className=cls;if(text!=null)el.textContent=text;return el};$("workspace-notice").textContent="";const message='+JSON.stringify(message)+';'+build+copy+'$("alert").append(row);'+script+'})();'});
 await p.evaluate(scale=>{const es=[...document.querySelectorAll("main,main *")],sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");scrollTo(0,0)},scale);
 await settle(p);assert.equal(await p.evaluate(()=>document.activeElement.tagName),"BODY");
 await p.keyboard.press("Tab");assert.equal(await p.evaluate(()=>document.activeElement.id),"before");
 await p.keyboard.press("Tab");await settle(p);
}
async function geometry(p){
 return p.locator(".dismiss-notice:focus").evaluate(e=>{
   const a=document.querySelector("#alert"),b=a.getBoundingClientRect(),d=e.getBoundingClientRect(),r=new Range();r.selectNodeContents(e);const x=r.getBoundingClientRect(),rect=q=>[q.x,q.y,q.width,q.height];
   const s=getComputedStyle(e),ring=parseFloat(s.outlineWidth)+parseFloat(s.outlineOffset),f=e===document.activeElement&&e.matches(":focus-visible");
   return {button:rect(d),alert:rect(b),glyph:rect(x),focus:f,hit:document.elementFromPoint(d.x+d.width/2,d.y+d.height/2)===e,scroll:a.scrollTop,pageScroll:scrollY,clientHeight:a.clientHeight,
     full:d.top>=Math.max(0,b.top)-.5&&d.bottom<=Math.min(innerHeight,b.bottom)+.5,
     ring:s.outlineStyle!=="none"&&d.top>=ring-.5&&d.bottom+ring<=innerHeight+.5,
     workTop:document.querySelector("#workspace").getBoundingClientRect().top,flow:a.classList.contains("delivery-flow"),position:getComputedStyle(a).position,overflow:document.documentElement.scrollWidth-innerWidth};
 });
}
async function paint(p,g){
 const e=p.locator(".dismiss-notice:focus"),shot=()=>p.screenshot({scale:"css",animations:"disabled"}),shown=await shot();let blank;
 try{await e.evaluate(x=>x.style.setProperty("-webkit-text-fill-color","transparent","important"));await settle(p);blank=await shot()}
 finally{await e.evaluate(x=>x.style.removeProperty("-webkit-text-fill-color"));await settle(p)}
 return p.evaluate(async({urls,box})=>{
   const decode=async s=>{const im=new Image();im.src=s;await im.decode();const c=document.createElement("canvas");c.width=im.width;c.height=im.height;const ctx=c.getContext("2d");ctx.drawImage(im,0,0);return {w:c.width,d:ctx.getImageData(0,0,c.width,c.height).data}};
   const [a,b]=await Promise.all(urls.map(decode)),points=[];let outside=0;
   for(let i=0;i<a.d.length;i+=4)if(Math.max(...[0,1,2].map(j=>Math.abs(a.d[i+j]-b.d[i+j])))>=32){
     const x=i/4%a.w,y=Math.floor(i/4/a.w);points.push([x-Math.floor(box[0]),y-Math.floor(box[1])]);
     if(x+.5<box[0]||x+.5>=box[0]+box[2]||y+.5<box[1]||y+.5>=box[1]+box[3])outside++;
   }
   return {points,outside};
 },{urls:[shown,blank].map(b=>"data:image/png;base64,"+b.toString("base64")),box:g.button});
}
async function following(p){
 await p.keyboard.press("Tab");await settle(p);
 return p.locator("#after").evaluate(e=>{const r=e.getBoundingClientRect();return {focus:e===document.activeElement,hit:document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===e,full:r.top>=-.5&&r.bottom<=innerHeight+.5,box:[r.x,r.y,r.width,r.height]}});
}
async function wheelPark(p,initial){
 await p.mouse.move(284,59);await p.mouse.wheel(0,300);
 await p.waitForFunction(old=>scrollY>=old+295,initial.pageScroll);
 // Wait on actual native scroll stability before a newer viewport change.
 const parked=await p.evaluate(()=>new Promise(resolve=>{
    let y=scrollY,frames=0;
    function frame(){if(scrollY===y)frames++;else{y=scrollY;frames=0}if(frames>=8)resolve({y,focus:document.activeElement.classList.contains("dismiss-notice")});else requestAnimationFrame(frame)}
    requestAnimationFrame(frame);
 }));
 assert.ok(parked.focus&&parked.y>=initial.pageScroll+295);
 await p.setViewportSize({width:568,height:119});await settle(p);
 const resized=await p.evaluate(()=>({y:scrollY,focus:document.activeElement.classList.contains("dismiss-notice"),flow:document.getElementById("alert").classList.contains("delivery-flow")}));
 assert.deepEqual(resized,{...parked,flow:true},"newer deliberate reader scroll stays parked on resize");
}
for(const dir of ["ltr","rtl"])for(const scale of [2,3])
test("Native enlarged notice flow exposes full focused glyph "+dir+" "+scale,async t=>{
 const p=await testPage(t);const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await mount(p,568,118,dir,scale);const g=await geometry(p),ink=await paint(p,g);
 assert.ok(g.focus&&g.hit&&g.full&&g.ring&&g.flow&&g.position==="static"&&!g.overflow,JSON.stringify(g));
 assert.ok(ink.points.length>0&&!ink.outside);
 if(scale===3)await wheelPark(p,g);
 const next=await following(p);assert.ok(next.focus&&next.hit&&next.full,JSON.stringify(next));
 // Keep the original default native sticky reference as a diagnostic.
 // LCD fringe rasterization may differ between sticky/layered and static
 // flow even with the same font and fractional glyph phase.
 await mount(p,568,480,dir,scale);const sticky=await geometry(p),stickyInk=await paint(p,sticky);
 assert.ok(sticky.focus&&sticky.hit&&sticky.full&&!sticky.flow&&!stickyInk.outside&&stickyInk.points.length>0);
 assert.deepEqual(g.button.slice(2),sticky.button.slice(2));
 const actualSet=new Set(ink.points.map(point=>point.join(","))),stickySet=new Set(stickyInk.points.map(point=>point.join(",")));
 console.log("Native sticky reference "+JSON.stringify({dir,scale,actual:ink.points.length,sticky:stickyInk.points.length,
   onlyActual:[...actualSet].filter(point=>!stickySet.has(point)).length,
   onlySticky:[...stickySet].filter(point=>!actualSet.has(point)).length}));
 // An independent taller aperture supplies the full natural glyph. Match
 // the actual short reader's static rendering context and physical origin,
 // not its pixels. All actual short-view native focus, hit, positive ink,
 // and lifecycle checks above remain unchanged.
 await mount(p,568,480,dir,scale,false,false,true);const tall=await geometry(p);
 assert.ok(tall.focus&&tall.hit&&tall.full&&!tall.flow&&tall.position==="static");
 await p.evaluate(dy=>scrollTo(0,scrollY+dy),tall.button[1]-g.button[1]);await settle(p);
 const reference=await geometry(p),expected=await paint(p,reference);
 assert.ok(reference.focus&&reference.hit&&reference.full&&!reference.flow&&reference.position==="static"&&!expected.outside&&expected.points.length>0);
 assert.deepEqual(g.button,reference.button,"same physical button origin and rectangle");
 assert.deepEqual(g.glyph,reference.glyph,"same physical native glyph origin and metrics");
 assert.deepEqual(ink,expected,"complete same-origin native Dismiss pixels");
 assert.deepEqual(requests,[]);
});
for(const [width,height,scale] of [[568,118,1],[320,340,3],[768,640,2]])for(const dir of ["ltr","rtl"])
test("Ordinary fitting notice keeps prior sticky geometry "+[width,height,scale,dir].join(" "),async t=>{
 const p=await testPage(t);
 await mount(p,width,height,dir,scale);const g=await geometry(p),ink=await paint(p,g),next=await following(p);
 await mount(p,width,height,dir,scale,true);const old=await geometry(p),oldInk=await paint(p,old),oldNext=await following(p);
 assert.ok(!g.flow&&g.position==="sticky"&&g.focus&&g.hit&&!g.overflow&&ink.points.length>0);
 assert.deepEqual(g,old);assert.deepEqual(ink,oldInk);assert.deepEqual(next,oldNext);
});

// Crossing the mode boundary is distinct from resizing while already in
// flow. Compare deliberate reader parking to the same native reflow with
// no automatic reveal, and retain automatic reveal on ordinary rotation.
async function stableScroll(p,local=false){
 return p.evaluate(local=>new Promise(resolve=>{
   const position=()=>local?document.querySelector("#alert").scrollTop:scrollY;
   let y=position(),frames=0;
   function frame(){if(position()===y)frames++;else{y=position();frames=0}if(frames>=8)resolve(y);else requestAnimationFrame(frame)}
   requestAnimationFrame(frame);
 }),local);
}
async function park(p,startHeight,local,localDelta=60){
 const initial=await geometry(p);
 if(local){
   await p.mouse.move(284,Math.max(0,Math.min(startHeight-1,initial.alert[1]+initial.alert[3]/2)));
   await p.mouse.wheel(0,-localDelta);
   await p.waitForFunction(([old,delta])=>document.querySelector("#alert").scrollTop<=old-delta+20,[initial.scroll,localDelta]);
 }else{
   await p.mouse.move(284,startHeight===480?450:59);await p.mouse.wheel(0,startHeight===480?600:300);
   await p.waitForFunction(([old,delta])=>scrollY>=old+delta-5,[initial.pageScroll,startHeight===480?600:300]);
 }
 await stableScroll(p,local);const parked=await geometry(p);assert.ok(parked.focus);
}
async function instrumentReveal(p,suppress=false){
 await p.evaluate(suppress=>{
   window._testSuppressReveal=suppress;window._testWrites={focus:0,panel:0,page:0};
   const reveal=Element.prototype.scrollIntoView,by=window.scrollBy,top=Object.getOwnPropertyDescriptor(Element.prototype,"scrollTop");
   Element.prototype.scrollIntoView=function(...args){window._testWrites.focus++;return reveal.apply(this,args)};
   window.scrollBy=function(...args){window._testWrites.page++;return by.apply(this,args)};
   Object.defineProperty(Element.prototype,"scrollTop",{...top,set(value){if(this.id==="alert")window._testWrites.panel++;return top.set.call(this,value)}});
 },suppress);
}
const noWrites={focus:0,panel:0,page:0};
async function cross(p,startHeight,dir,parked=false,local=false,noReveal=false){
 await mount(p,568,startHeight,dir,3,false,noReveal);if(parked)await park(p,startHeight,local);
 const before=await geometry(p);
 await instrumentReveal(p,noReveal);
 await p.setViewportSize({width:568,height:startHeight===480?118:480});await settle(p);await stableScroll(p);
 const after=await geometry(p),calls=await p.evaluate(()=>window._testWrites);
 return {before,after,calls};
}
for(const startHeight of [480,118])test("Notice ordinary rotation preserves focused control "+startHeight,async t=>{
 const p=await testPage(t);
 const {after:g}=await cross(p,startHeight,"ltr");assert.equal(g.flow,startHeight===480);
 assert.ok(g.focus&&g.hit&&g.full&&g.ring&&!g.overflow,JSON.stringify(g));
 const next=await following(p);assert.ok(next.focus&&next.hit&&next.full);
});
for(const [startHeight,dir,local] of [[480,"ltr",false],[118,"ltr",false],[480,"rtl",true]])test("Notice deliberate scroll ownership across rotation "+[startHeight,dir,local].join(" "),async t=>{
 const p=await testPage(t);
 const q=await testPage(t);
 const actual=await cross(p,startHeight,dir,true,local);
 const reference=await cross(q,startHeight,dir,true,local,true);
 assert.equal(actual.after.flow,startHeight===480);assert.ok(actual.after.focus&&!actual.after.overflow);
 assert.deepEqual(actual.calls,noWrites,"no scripted focus or direct reader scroll after a newer actual reader gesture");
 assert.deepEqual(reference.calls,noWrites);
 assert.deepEqual(actual.before,reference.before,"paired same initial parked native position");
 assert.deepEqual(actual.after,reference.after,"same native reflow as no scripted reveal after newer deliberate scroll");
 const next=await following(p);assert.ok(next.focus&&next.hit&&next.full,JSON.stringify(next));
 await p.keyboard.press("Shift+Tab");await settle(p);
 const current=await geometry(p);assert.ok(current.focus&&current.hit&&current.full,JSON.stringify(current));
});

async function liveScale(p,scale){
 await p.evaluate(scale=>{
   window._noticeTestPhase=scale>1?"live-enlarge":"live-shrink";
   const nodes=[...document.querySelectorAll("main,main *")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
   nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
 },scale);
 await p.waitForFunction(flow=>document.getElementById("alert").classList.contains("delivery-flow")===flow,scale>1);
 await settle(p);await stableScroll(p);
}
for(const dir of ["ltr","rtl"])test("Native live text-only enlargement observes current notice control "+dir,async t=>{
 const p=await testPage(t);
 await mount(p,568,118,dir,1);const ordinary=await geometry(p);assert.ok(ordinary.focus&&!ordinary.flow);
 // Same viewport; the capped outer alert and empty workspace label do not
 // resize, so only the actual current Dismiss size can awaken the observer.
 await liveScale(p,3);const enlarged=await geometry(p),ink=await paint(p,enlarged);
 assert.ok(enlarged.focus&&enlarged.full&&enlarged.ring&&enlarged.hit&&enlarged.flow&&!enlarged.overflow&&ink.points.length>0&&!ink.outside,JSON.stringify(enlarged));
 await liveScale(p,1/3);const shrunk=await geometry(p);assert.ok(shrunk.focus&&shrunk.full&&shrunk.hit&&!shrunk.flow,JSON.stringify(shrunk));
 // Neutral detached DOM replacement, no notice action. Its predecessor must
 // no longer drive mode; the surviving control is observed independently.
 await p.evaluate(()=>{const row=document.querySelector(".delivery-notice"),next=row.cloneNode(true);row.replaceWith(next)});
 await settle(p);await p.locator("#before").focus();await p.keyboard.press("Tab");await settle(p);
 await liveScale(p,3);const replaced=await geometry(p);assert.ok(replaced.flow&&replaced.full&&replaced.ring&&replaced.focus&&replaced.hit,JSON.stringify(replaced));
 assert.deepEqual(await paint(p,replaced),ink);
});
test("Native live enlargement does not steal newer deliberate page scroll",async t=>{
 const p=await testPage(t);
 const q=await testPage(t);
 async function run(page,suppress){
   await mount(page,568,118,"rtl",1,false,suppress);
   const initial=await geometry(page);await page.mouse.move(284,20);await page.mouse.wheel(0,300);
   await page.waitForFunction(old=>scrollY>=old+295,initial.pageScroll);await stableScroll(page);
   const parked=await geometry(page);assert.ok(parked.focus);
   await instrumentReveal(page,suppress);
   await liveScale(page,3);const changed=await geometry(page),calls=await page.evaluate(()=>window._testWrites);
   return {parked,changed,calls};
 }
 const current=await run(p,false),reference=await run(q,true);
 assert.ok(current.changed.focus&&current.changed.flow&&!current.changed.overflow);
 assert.deepEqual(current.calls,noWrites);assert.deepEqual(reference.calls,noWrites);
 assert.deepEqual(current,reference,"live enlargement follows equal native reflow after deliberate park");
 const next=await following(p);assert.ok(next.focus&&next.full&&next.hit,JSON.stringify(next));
});

test("Chained notice mode changes preserve parked local reader through subsequent observers",async t=>{
 const p=await testPage(t);
 const q=await testPage(t);
 async function run(page,suppress){
   await mount(page,568,480,"ltr",3,false,suppress);
   await page.evaluate(()=>{const first=document.querySelector(".delivery-notice"),second=first.cloneNode(true);second.querySelector("span").textContent="Fictional sample, another reading line. ".repeat(18);first.after(second)});
   await settle(page);await page.keyboard.press("Tab");await settle(page);
   assert.ok(await page.locator(".delivery-notice").nth(1).locator("button").evaluate(e=>e===document.activeElement));
   await park(page,480,true,180);
   const parked=await geometry(page);await instrumentReveal(page,suppress);
   await page.setViewportSize({width:568,height:118});await settle(page);await stableScroll(page);
   const flow=await geometry(page);
   await page.setViewportSize({width:568,height:480});await settle(page);await stableScroll(page);await settle(page);
   const sticky=await geometry(page);await page.setViewportSize({width:568,height:481});await settle(page);await stableScroll(page);
   const later=await geometry(page),calls=await page.evaluate(()=>window._testWrites);
   return {parked,flow,sticky,later,calls};
 }
 const actual=await run(p,false),reference=await run(q,true);
 assert.ok(actual.flow.flow&&!actual.sticky.flow&&actual.sticky.focus);
 assert.deepEqual(actual.calls,noWrites);assert.deepEqual(reference.calls,noWrites);
 assert.deepEqual(actual,reference,"local reader remains parked through both mode changes and subsequent observer deliveries");
 const next=await following(p);assert.ok(next.focus&&next.full&&next.hit);
 await p.keyboard.press("Shift+Tab");await settle(p);
 const focused=await geometry(p);assert.ok(focused.focus&&focused.full&&focused.hit);
});
test("Flow notice fresh adjacent focus handoff is visible after inert row removal",async t=>{
 const p=await testPage(t);
 await mount(p,568,118,"rtl",3);
 const first=await geometry(p);assert.ok(first.flow&&first.focus&&first.full);
 await p.evaluate(()=>{
   const row=document.querySelector(".delivery-notice"),next=row.cloneNode(true);
   next.querySelector("span").textContent="Fictional sample, another reading line. ".repeat(16);
   row.after(next);
 });
 await settle(p);
 // The same neutral DOM/focus handoff used by the actual constructor,
 // without invoking its application action or making any requests.
 await p.evaluate(()=>{const row=document.querySelector(".delivery-notice"),next=row.nextElementSibling;row.remove();next.querySelector(".dismiss-notice").focus({preventScroll:true})});
 await settle(p);await stableScroll(p);
 const g=await geometry(p),ink=await paint(p,g);
 assert.ok(g.flow&&g.focus&&g.full&&g.ring&&g.hit&&!g.overflow,JSON.stringify(g));
 assert.ok(ink.points.length>0&&!ink.outside);
 const next=await following(p);assert.ok(next.focus&&next.full&&next.hit);
});

for(const dir of ["ltr","rtl"])test("Long adjacent notice keeps deliberate page reader through later sticky observers "+dir,async t=>{
 const p=await testPage(t);
 const q=await testPage(t);
 async function run(page,suppress){
   await mount(page,568,118,dir,3,false,suppress);
   await page.evaluate(()=>{
     const first=document.querySelector(".delivery-notice"),second=first.cloneNode(true);
     second.querySelector("span").textContent="Fictional sample, another reading line. ".repeat(18);first.after(second);
   });
   await settle(page);await page.keyboard.press("Tab");await settle(page);
   assert.ok(await page.locator(".delivery-notice").nth(1).locator("button").evaluate(e=>e===document.activeElement));
   await park(page,118,false);const parked=await geometry(page);await instrumentReveal(page,suppress);
   await page.setViewportSize({width:568,height:480});await settle(page);await stableScroll(page);
   const sticky=await geometry(page);
   await page.setViewportSize({width:568,height:481});await settle(page);await stableScroll(page);await settle(page);
   const later=await geometry(page),calls=await page.evaluate(()=>window._testWrites);
   return {parked,sticky,later,calls};
 }
 const actual=await run(p,false),reference=await run(q,true);
 assert.ok(actual.parked.flow&&!actual.sticky.flow&&!actual.later.flow&&actual.later.focus);
 assert.deepEqual(actual.calls,noWrites,"later observers must not write a parked long notice scrollTop");
 assert.deepEqual(reference.calls,noWrites);assert.deepEqual(actual,reference);
 const next=await following(p);assert.ok(next.focus&&next.full&&next.hit);
 await p.keyboard.press("Shift+Tab");await settle(p);
 const focused=await geometry(p);assert.ok(focused.focus&&focused.full&&focused.hit);
});

for(const dir of ["ltr","rtl"])test("Long flow notice keeps unparked focus through narrower layout "+dir,async t=>{
 const p=await testPage(t);
 await mount(p,568,118,dir,3);
 await p.evaluate(()=>{const first=document.querySelector(".delivery-notice"),second=first.cloneNode(true);second.querySelector("span").textContent="Fictional sample, another reading line. ".repeat(18);first.after(second)});
 await settle(p);await p.keyboard.press("Tab");await settle(p);
 const before=await geometry(p);assert.ok(before.flow&&before.focus&&before.full&&before.hit);
 await p.setViewportSize({width:320,height:118});await settle(p);await stableScroll(p);
 const after=await geometry(p);assert.ok(after.flow&&after.focus&&after.full&&after.ring&&after.hit&&!after.overflow,JSON.stringify(after));
});
test("Long flow notice preserves newer page reader during narrower layout",async t=>{
 const p=await testPage(t);
 const q=await testPage(t);
 async function run(page,suppress){
   await mount(page,568,118,"rtl",3,false,suppress);
   await page.evaluate(()=>{const first=document.querySelector(".delivery-notice"),second=first.cloneNode(true);second.querySelector("span").textContent="Fictional sample, another reading line. ".repeat(18);first.after(second)});
   await settle(page);await page.keyboard.press("Tab");await settle(page);await park(page,118,false);
   const before=await geometry(page);await instrumentReveal(page,suppress);
   await page.setViewportSize({width:320,height:118});await settle(page);await stableScroll(page);
   return {before,after:await geometry(page),calls:await page.evaluate(()=>window._testWrites)};
 }
 const actual=await run(p,false),reference=await run(q,true);
 assert.ok(actual.after.flow&&actual.after.focus&&!actual.after.overflow);
 assert.deepEqual(actual.calls,noWrites);assert.deepEqual(reference.calls,noWrites);assert.deepEqual(actual,reference);
 const next=await following(p);assert.ok(next.focus&&next.full&&next.hit);
});
