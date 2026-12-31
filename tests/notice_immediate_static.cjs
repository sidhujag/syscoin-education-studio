// Detached actual notice presentation and keyboard handoff; no application requests.
const withReaderClientLeft=require("./support/reader_client_left.cjs");
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8");
const css=read("style.css"),source=read("app.js"),ui=read("ui.js");
const notice=source.match(/function updateNotices\(\)\{[\s\S]*?\n}\nlet signOutReader;/)?.[0];
const helper=source.match(/function revealNoticeFocus\(\)\{[\s\S]*?window.addEventListener\("resize",revealNoticeFocus\);/)?.[0];
const delivery=source.match(/function deliveryNotice\(message\)\{[\s\S]*?\n}/)?.[0];
const reader=ui.match(/export function watchReaderScroll\([\s\S]*?\n}/)?.[0]?.replace(/^export /,"");
const placement=withReaderClientLeft(ui,ui.match(/export function elementPlacement\(target\)\{[\s\S]*?\n}/)?.[0]?.replace(/^export /,""));
const node=ui.match(/export function node\(tag, cls, value\) \{[\s\S]*?\n}/)?.[0]?.replace(/^export /,"");
assert.ok(notice&&helper&&delivery&&reader&&node&&placement,"exact actual neutral notice presentation and focus");
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const settle=p=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
const script='(()=>{const $=id=>document.getElementById(id),text=(id,value)=>{$(id).textContent=value};'+node+'\n'+reader+'\n'+placement+'\n'+notice+'\n'+helper+'\n'+delivery+'\nwindow._testNotice={notice,clearOfflineNotice,deliveryNotice};})();';
async function mount(t,dir,suppress=false,enlarged=false){
 const p=await browser.newPage({viewport:enlarged?{width:568,height:480}:{width:320,height:432},offline:true,serviceWorkers:"block",reducedMotion:"reduce"}),errors=[],requests=[];
 p.on("pageerror",e=>errors.push(e.message));await p.exposeBinding("_testWindowError",(_source,msg)=>errors.push(msg));
 t.after(async()=>{try{await settle(p);assert.deepEqual(errors,[]);assert.deepEqual(requests,[])}finally{await p.close()}});
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><button id="before">Before</button><button id="logout" hidden>Sign out</button><div id="alert" role="status"><div id="workspace-notice"></div></div><div id="workspace"><button id="after">Continue</button><p>'+("Fictional text. ".repeat(100))+'</p></div></main></html>',{waitUntil:"domcontentloaded"});
 const actual=suppress?script.replace("if(flow||parked){","if(flow||parked||window._testSuppressReveal){").replace("if(flow&&!motion&&panel.contains(button))","if(flow&&!motion&&!window._testSuppressReveal&&panel.contains(button))").replace("if(sticky&&!noticeReaderParked&&document.activeElement===focused)","if(sticky&&!noticeReaderParked&&!window._testSuppressReveal&&document.activeElement===focused)").replace("if(row&&document.activeElement===focused&&panel.contains(row))","if(!window._testSuppressReveal&&row&&document.activeElement===focused&&panel.contains(row))"):script;
 await p.addScriptTag({content:'window.addEventListener("error",e=>window._testWindowError(e.message));'+actual+'window._testGeometry='+geometry.toString()+';'});
 await p.evaluate(()=>{const {deliveryNotice}=window._testNotice;deliveryNotice("First fictional sample note could not be displayed. Try again.");deliveryNotice("Second fictional sample note could not be displayed. Try again.");deliveryNotice("Third fictional example with a long descriptive label could not be displayed. Try again.");scrollTo(0,0)});
 if(enlarged)await p.evaluate(()=>{const es=[...document.querySelectorAll("#alert,#alert *")],sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.fontSize=sizes[i]*3+"px")});
 await settle(p);
 await p.keyboard.press("Tab");assert.equal(await p.evaluate(()=>document.activeElement.id),"before");await p.keyboard.press("Tab");await p.keyboard.press("Tab");
 assert.ok(await p.locator(".dismiss-notice").nth(1).evaluate(e=>e===document.activeElement));
 await p.keyboard.press("Enter");assert.equal(await p.locator(".dismiss-notice").count(),2);
 return p;
}
function geometry(){
 const a=document.querySelector("#alert"),b=document.activeElement,r=b.getBoundingClientRect(),row=b.closest(".delivery-notice")?.getBoundingClientRect(),panel=a.getBoundingClientRect(),x=r.x+r.width/2;
 return {focus:b.matches(".dismiss-notice"),text:b.closest(".delivery-notice")?.innerText,button:[r.top,r.bottom],row:row&&[row.top,row.bottom],rows:[...a.querySelectorAll(".delivery-notice")].map(e=>{const box=e.getBoundingClientRect();return [box.top,box.bottom]}),panel:[panel.top,panel.bottom],clip:[Math.max(panel.top+a.clientTop,0),Math.min(panel.top+a.clientTop+a.clientHeight,innerHeight)],
  full:row&&row.top>=panel.top&&row.bottom<=panel.bottom&&r.top>=panel.top+5&&r.bottom<=panel.bottom-5&&[r.top+2,r.bottom-2].every(y=>document.elementFromPoint(x,y)===b),
  hit:[r.top+2,r.bottom-2].every(y=>document.elementFromPoint(x,y)===b),flow:a.classList.contains("delivery-flow"),max:a.scrollHeight-a.clientHeight,scroll:a.scrollTop,page:scrollY,workTop:document.querySelector("#workspace").getBoundingClientRect().top};
}
async function change(p,offline){
 return p.evaluate(offline=>{if(offline){document.querySelector("#alert").dataset.offline="true";window._testNotice.notice("Connection interrupted. The last update may be stale. Reconnecting…")}else window._testNotice.clearOfflineNotice();return window._testGeometry()},offline);
}
for(const dir of ["ltr","rtl"])test("Immediate native notice text mutation after keyboard handoff "+dir,async t=>{
 const p=await mount(t,dir);const initial=await p.evaluate(geometry);assert.ok(initial.full&&initial.text.includes("Third"),JSON.stringify(initial));
 const immediate=await change(p,true);await settle(p);const later=await p.evaluate(geometry);
 const cleared=await change(p,false);await settle(p);const after=await p.evaluate(geometry);
 console.log("NOTICE_IMMEDIATE "+JSON.stringify({dir,initial,immediate,later,cleared,after}));
 assert.ok(immediate.full&&immediate.focus,JSON.stringify(immediate));assert.ok(cleared.full&&cleared.focus,JSON.stringify(cleared));
 assert.ok(later.full&&after.full);
});

async function stable(p){
 await p.evaluate(()=>new Promise(resolve=>{let last,frames=0;const panel=document.querySelector("#alert");
   function frame(){const sample=[panel.scrollTop,scrollY].join(":");frames=sample===last?frames+1:0;last=sample;if(frames>=8)resolve();else requestAnimationFrame(frame)}requestAnimationFrame(frame)}));
}
async function parkThenChange(p,suppress=false){
 await change(p,true);await settle(p);
 const before=await p.evaluate(geometry);assert.ok(before.full&&before.scroll>=40);
 await p.mouse.move(160,(before.panel[0]+before.panel[1])/2);await p.mouse.wheel(0,-60);
 await p.waitForFunction(old=>document.querySelector("#alert").scrollTop<=old-40,before.scroll);await stable(p);
 const parked=await p.evaluate(geometry);assert.ok(parked.focus&&!parked.full);
 await p.evaluate(suppress=>{
   window._testSuppressReveal=suppress;window._testWrites={panel:0,page:0,reveal:0};
   const scroll=Object.getOwnPropertyDescriptor(Element.prototype,"scrollTop"),by=window.scrollBy,to=window.scrollTo,reveal=Element.prototype.scrollIntoView;
   Object.defineProperty(Element.prototype,"scrollTop",{...scroll,set(v){if(this.id==="alert")window._testWrites.panel++;return scroll.set.call(this,v)}});
   window.scrollBy=function(...args){window._testWrites.page++;return by.apply(this,args)};
   window.scrollTo=function(...args){window._testWrites.page++;return to.apply(this,args)};
   Element.prototype.scrollIntoView=function(...args){window._testWrites.reveal++;return reveal.apply(this,args)};
 },suppress);
 const immediate=await p.evaluate(()=>{window._testNotice.notice("Fictional connection warning. ".repeat(12));return window._testGeometry()});
 await settle(p);await stable(p);await settle(p);
 const later=await p.evaluate(geometry);
 // A second changed warning must not clear the same retained reader
 // lifetime simply because the first native reflow changed its offsets.
 const repeated=await p.evaluate(()=>{window._testNotice.notice("A later fictional connection warning. ".repeat(8));return window._testGeometry()});
 await settle(p);await stable(p);await settle(p);
 return {parked,immediate,later,repeated,afterRepeat:await p.evaluate(geometry),writes:await p.evaluate(()=>window._testWrites)};
}
for(const dir of ["ltr","rtl"])test("Newer sticky local reader stays parked during synchronous notice update "+dir,async t=>{
 const p=await mount(t,dir),q=await mount(t,dir,true);
 const actual=await parkThenChange(p),reference=await parkThenChange(q,true);
 assert.ok(actual.immediate.focus&&actual.later.focus&&actual.repeated.focus&&actual.afterRepeat.focus&&!actual.afterRepeat.full);
 assert.equal(actual.writes.page,0);assert.equal(actual.writes.reveal,0);
 assert.ok(actual.writes.panel<=2,"at most one reader-anchor correction per actual copy mutation, never a later reveal");
 assert.deepEqual(reference.writes,{panel:0,page:0,reveal:0});
 assertAnchor(actual.parked,actual.immediate);assertAnchor(actual.parked,actual.later);
 assertAnchor(actual.later,actual.repeated);assertAnchor(actual.later,actual.afterRepeat);
 // New explicit keyboard focus transfers ownership and is immediately visible.
 await p.keyboard.press("Shift+Tab");const first=await p.evaluate(geometry);assert.ok(first.focus&&first.full,JSON.stringify(first));
 await p.keyboard.press("Tab");const next=await p.evaluate(geometry);assert.ok(next.focus&&next.full,JSON.stringify(next));
});

// The actual scroll offset may clamp when the notice shrinks. Preserve the
// independently measured surviving row position exactly within those bounds.
function assertAnchor(prior,next,writes){
 const shown=prior.rows.map(([top,bottom])=>Math.max(0,Math.min(bottom,prior.clip[1])-Math.max(top,prior.clip[0])));
 const focused=prior.rows.findIndex(([top,bottom])=>top===prior.row[0]&&bottom===prior.row[1]);
 const adequate=Math.min(prior.button[1]-prior.button[0],prior.clip[1]-prior.clip[0]);
 const i=focused>=0&&shown[focused]>=adequate?focused:shown.indexOf(Math.max(...shown));
 assert.ok(i>=0&&shown[i]>0,"at least one surviving delivery actually visible before change");
 const offset=prior.rows[i][0]-prior.panel[0],after=next.rows[i][0]-next.panel[0];
 const requested=next.scroll+after-offset,expected=Math.max(0,Math.min(next.max,requested));
 assert.ok(Math.abs(next.scroll-expected)<=1,JSON.stringify({prior,next,offset,after,expected}));
 assert.equal(next.page,prior.page);assert.equal(next.text,prior.text);assert.ok(next.focus);
 if(writes?.length){assert.equal(writes[0][0],"panel");assert.ok(Math.abs(writes[0][2]-requested)<=1,JSON.stringify({writes,requested}));}
 return expected;
}
async function recovery(p,initialOffline,suppress,edge){
 if(initialOffline)await change(p,true);
 await settle(p);await stable(p);const before=await p.evaluate(geometry);assert.ok(before.focus&&before.hit&&before.scroll>=180,JSON.stringify(before));
 const target=edge==="warning"?0:edge==="bound"?Math.round(before.scroll+before.rows[0][0]-before.panel[1]+60):before.scroll-180;
 await p.mouse.move(284,(before.panel[0]+before.panel[1])/2);await p.mouse.wheel(0,target-before.scroll);
 await p.waitForFunction(old=>document.querySelector("#alert").scrollTop<old-100,before.scroll);await stable(p);
 const parked=await p.evaluate(geometry);assert.ok(parked.focus&&!parked.hit,JSON.stringify(parked));
 await p.evaluate(suppress=>{window._testSuppressReveal=suppress;window._testWrites=[];const scroll=Object.getOwnPropertyDescriptor(Element.prototype,"scrollTop"),by=window.scrollBy,to=window.scrollTo,reveal=Element.prototype.scrollIntoView;
 Object.defineProperty(Element.prototype,"scrollTop",{...scroll,set(v){if(this.id==="alert")window._testWrites.push(["panel",scroll.get.call(this),v]);return scroll.set.call(this,v)}});
 window.scrollBy=function(...args){window._testWrites.push(["pageBy",...args]);return by.apply(this,args)};
 window.scrollTo=function(...args){window._testWrites.push(["pageTo",...args]);return to.apply(this,args)};
 Element.prototype.scrollIntoView=function(...args){window._testWrites.push(["reveal",...args]);return reveal.apply(this,args)};},suppress);
 const phases=[];for(const offline of [true,true,false]){const immediate=await change(p,offline);await settle(p);await stable(p);await settle(p);phases.push({immediate,settled:await p.evaluate(geometry),writes:await p.evaluate(()=>window._testWrites.splice(0))})}
 return {before,parked,phases};
}
for(const dir of ["ltr","rtl"])for(const initialOffline of [false,true])test("Enlarged parked sticky reader preserves native warning insertion and recovery "+dir+" "+initialOffline,async t=>{
 const p=await mount(t,dir,false,true),q=await mount(t,dir,true,true);const actual=await recovery(p,initialOffline,false),reference=await recovery(q,initialOffline,true);
 console.log("STICKY_RECOVERY "+JSON.stringify({dir,initialOffline,actual,reference}));
 let prior=actual.parked;for(const phase of actual.phases){assertAnchor(prior,phase.immediate,phase.writes);assertAnchor(prior,phase.settled);assert.ok(phase.writes.length<=1&&phase.writes.every(w=>w[0]==="panel"),JSON.stringify(phase));prior=phase.settled;}
 for(const phase of reference.phases)assert.deepEqual(phase.writes,[]);
 assert.ok(!actual.phases.at(-1).settled.hit,"recovery must not reveal deliberately offscreen focus");
 await p.keyboard.press("Shift+Tab");assert.ok((await p.evaluate(geometry)).hit);await p.keyboard.press("Tab");assert.ok((await p.evaluate(geometry)).hit);
});

for(const dir of ["ltr","rtl"])for(const edge of ["bound","warning"])test("Sticky recovery respects a clamped delivery anchor or warning-only reading "+dir+" "+edge,async t=>{
 const p=await mount(t,dir,false,true),q=await mount(t,dir,true,true);const actual=await recovery(p,true,false,edge),reference=await recovery(q,true,true,edge);
 console.log("STICKY_BOUND "+JSON.stringify({dir,edge,actual,reference}));
 const prior=actual.parked,clear=actual.phases.at(-1);assert.ok(actual.phases.slice(0,2).every(phase=>phase.writes.length===0));
 assert.ok(clear.writes.length<=1&&clear.writes.every(w=>w[0]==="panel"));
 if(edge==="bound"){
  assertAnchor(prior,clear.immediate,clear.writes);assertAnchor(prior,clear.settled);assert.equal(clear.settled.scroll,0,"shrunk scrollport clamps anchor at start");
 }else{
  assert.ok(prior.rows.every(([top,bottom])=>bottom<=prior.clip[0]||top>=prior.clip[1]),JSON.stringify(prior));
  assert.deepEqual(clear.writes,[],"no visible delivery means no fabricated anchor");assert.deepEqual(actual,reference);
 }
 assert.equal(clear.settled.page,prior.page);assert.ok(clear.settled.focus);
});

// A genuine reader gesture can precede a deferred observer even before any
// connection warning. Neither a same-mode reflow nor its next frame owns it.
for(const dir of ["ltr","rtl"])for(const resize of [false,true])test("New sticky wheel owns focus before warning and same-mode observers "+dir+" "+resize,async t=>{
 const p=await mount(t,dir,false,true);
 if(resize){await settle(p);await stable(p);}
 const before=await p.evaluate(geometry);assert.ok(before.focus&&before.hit&&!before.flow&&before.scroll>=180,JSON.stringify(before));
 await p.evaluate(()=>{window._motion={wheel:[],scroll:[],writes:[]};const panel=document.querySelector("#alert"),scroll=Object.getOwnPropertyDescriptor(Element.prototype,"scrollTop");
  Object.defineProperty(Element.prototype,"scrollTop",{...scroll,set(v){if(this===panel)window._motion.writes.push([scroll.get.call(this),v]);return scroll.set.call(this,v)}});
  panel.addEventListener("wheel",e=>window._motion.wheel.push({trusted:e.isTrusted,delta:e.deltaY}),{passive:true});
  panel.addEventListener("scroll",e=>window._motion.scroll.push({trusted:e.isTrusted,y:panel.scrollTop}),{passive:true});
 });
 await p.mouse.move(284,(before.panel[0]+before.panel[1])/2);await p.mouse.wheel(0,-180);
 await p.waitForFunction(old=>window._motion.scroll.some(e=>e.trusted&&e.y<old-100),before.scroll);
 await stable(p);const parked=await p.evaluate(geometry);
 const motion=await p.evaluate(()=>window._motion);assert.ok(motion.wheel.some(e=>e.trusted&&e.delta<0)&&motion.scroll.some(e=>e.trusted&&e.y<before.scroll-100),JSON.stringify(motion));
 if(resize)await p.setViewportSize({width:568,height:482});
 await settle(p);await stable(p);await settle(p);const after=await p.evaluate(geometry),final=await p.evaluate(()=>window._motion);
 console.log("STICKY_MOTION "+JSON.stringify({dir,resize,before,parked,after,motion,final}));
 assert.ok(parked.focus&&!parked.hit&&!parked.flow&&parked.scroll<before.scroll-100,JSON.stringify({parked,motion}));
 assert.ok(after.focus&&!after.hit&&!after.flow&&after.text===parked.text,JSON.stringify(after));
 assert.equal(after.scroll,parked.scroll);assert.equal(after.page,parked.page);assert.deepEqual(final.writes,[],"no authored reveal after confirmed wheel");
 await p.keyboard.press("Shift+Tab");assert.ok((await p.evaluate(geometry)).hit);await p.keyboard.press("Tab");assert.ok((await p.evaluate(geometry)).hit);
});
