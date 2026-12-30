// Detached actual notice presentation and keyboard handoff; no application requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8");
const css=read("style.css"),source=read("app.js"),ui=read("ui.js");
const notice=source.match(/function updateNotices\(\)\{[\s\S]*?\n}\nlet signOutReader;/)?.[0];
const helper=source.match(/function revealNoticeFocus\(\)\{[\s\S]*?window.addEventListener\("resize",revealNoticeFocus\);/)?.[0];
const delivery=source.match(/function deliveryNotice\(message\)\{[\s\S]*?\n}/)?.[0];
const reader=ui.match(/export function watchReaderScroll\([\s\S]*?\n}/)?.[0]?.replace(/^export /,"");
const node=ui.match(/export function node\(tag, cls, value\) \{[\s\S]*?\n}/)?.[0]?.replace(/^export /,"");
assert.ok(notice&&helper&&delivery&&reader&&node,"exact actual neutral notice presentation and focus");
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const settle=p=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
const script='(()=>{const $=id=>document.getElementById(id),text=(id,value)=>{$(id).textContent=value};'+node+'\n'+reader+'\n'+notice+'\n'+helper+'\n'+delivery+'\nwindow._testNotice={notice,clearOfflineNotice,deliveryNotice};})();';
async function mount(t,dir,suppress=false){
 const p=await browser.newPage({viewport:{width:320,height:432},offline:true,serviceWorkers:"block",reducedMotion:"reduce"}),errors=[],requests=[];
 p.on("pageerror",e=>errors.push(e.message));await p.exposeBinding("_testWindowError",(_source,msg)=>errors.push(msg));
 t.after(async()=>{try{await settle(p);assert.deepEqual(errors,[]);assert.deepEqual(requests,[])}finally{await p.close()}});
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><button id="before">Before</button><button id="logout" hidden>Sign out</button><div id="alert" role="status"><div id="workspace-notice"></div></div><div id="workspace"><button id="after">Continue</button><p>'+("Fictional text. ".repeat(100))+'</p></div></main></html>',{waitUntil:"domcontentloaded"});
 const actual=suppress?script.replace("if(flow||parked){","if(flow||parked||window._testSuppressReveal){").replace("if(flow&&!motion&&panel.contains(button))","if(flow&&!motion&&!window._testSuppressReveal&&panel.contains(button))").replace("if(sticky&&!noticeReaderParked&&document.activeElement===focused)","if(sticky&&!noticeReaderParked&&!window._testSuppressReveal&&document.activeElement===focused)"):script;
 await p.addScriptTag({content:'window.addEventListener("error",e=>window._testWindowError(e.message));'+actual+'window._testGeometry='+geometry.toString()+';'});
 await p.evaluate(()=>{const {deliveryNotice}=window._testNotice;deliveryNotice("First fictional sample note could not be displayed. Try again.");deliveryNotice("Second fictional sample note could not be displayed. Try again.");deliveryNotice("Third fictional example with a long descriptive label could not be displayed. Try again.");scrollTo(0,0)});
 await settle(p);
 await p.keyboard.press("Tab");assert.equal(await p.evaluate(()=>document.activeElement.id),"before");await p.keyboard.press("Tab");await p.keyboard.press("Tab");
 assert.ok(await p.locator(".dismiss-notice").nth(1).evaluate(e=>e===document.activeElement));
 await p.keyboard.press("Enter");assert.equal(await p.locator(".dismiss-notice").count(),2);
 return p;
}
function geometry(){
 const a=document.querySelector("#alert"),b=document.activeElement,r=b.getBoundingClientRect(),row=b.closest(".delivery-notice")?.getBoundingClientRect(),panel=a.getBoundingClientRect(),x=r.x+r.width/2;
 return {focus:b.matches(".dismiss-notice"),text:b.closest(".delivery-notice")?.innerText,button:[r.top,r.bottom],row:row&&[row.top,row.bottom],panel:[panel.top,panel.bottom],
  full:row&&row.top>=panel.top&&row.bottom<=panel.bottom&&r.top>=panel.top+5&&r.bottom<=panel.bottom-5&&[r.top+2,r.bottom-2].every(y=>document.elementFromPoint(x,y)===b),
  scroll:a.scrollTop,page:scrollY,workTop:document.querySelector("#workspace").getBoundingClientRect().top};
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
 assert.deepEqual(actual.writes,{panel:0,page:0,reveal:0},"no immediate or deferred authored scroll after actual newer reading");
 assert.deepEqual(reference.writes,{panel:0,page:0,reveal:0});
 assert.deepEqual(actual,reference,"same native reader reflow as explicitly suppressed reveal");
 // New explicit keyboard focus transfers ownership and is immediately visible.
 await p.keyboard.press("Shift+Tab");const first=await p.evaluate(geometry);assert.ok(first.focus&&first.full,JSON.stringify(first));
 await p.keyboard.press("Tab");const next=await p.evaluate(geometry);assert.ok(next.focus&&next.full,JSON.stringify(next));
});
