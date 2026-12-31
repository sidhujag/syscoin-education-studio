// Inert Stage companion and the exact text-reader attachment. No call,
// canvas painting, media decode, remote requests or actions.
const assert=require("node:assert/strict"),{test,before,after}=require("node:test"),fs=require("node:fs"),path=require("node:path"),{chromium,webkit}=require("playwright-core");
const read=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8"),source=read("stage.js");
assert.ok(source.includes('const player=element("div","stage-player"),caption=element("article","stage-text")'));
assert.ok(read("call-media.js").includes('stageHost.id="call-presentation"'));
const css=["style.css","call-media.css","stage.css"].map(read).join("\n");
const installed=source.includes("function textReader(container,caption,name,signal)");
let wiring;
if(installed){
 const helper=source.slice(source.indexOf("function textReader("),source.indexOf("export function createStage("));
 const binding=source.slice(source.indexOf("    const size=new ResizeObserver(entries=>{"),source.indexOf("    function draw(){"));
 assert.ok(binding.includes("size.observe(caption)")&&source.includes("const fitReader=textReader(container,caption,name,changes.signal)")&&source.includes("release=()=>{changes.abort();size.disconnect();clearInterval(timer);};"));
 // Run the exact neutral reader and its observer binding. Renderer/reveal
 // are inert counters, so no graphics path is ever invoked or tested.
 wiring=helper+'\nreturn function(container,caption,canvas,name){const changes=new AbortController();const fitReader=textReader(container,caption,name,changes.signal);let painted=false;const calls={invalidate:0,reveal:0,draw:0};const invalidate=()=>calls.invalidate++,reveal=()=>calls.reveal++,draw=()=>calls.draw++;'+binding+'\nfitReader();return {calls,release(){changes.abort();size.disconnect();}};}';
}
let browser;before(async()=>{browser=await(process.env.STUDIO_STATIC_WEBKIT==="1"?webkit:chromium).launch(process.env.STUDIO_STATIC_WEBKIT==="1"?{}:{executablePath:process.env.CHROME_PATH});});after(()=>browser?.close());
const long='<small>Fictional project notes</small><strong>Review the evidence</strong><p>Compare the classroom reading notes and keep the examples visible.</p><ol class="flow"><li>Review the first result</li><li>Read the final conclusion</li><li class="current">Review findings</li></ol>';
const short='<small>Notes</small><strong>Result</strong><p>Read first.</p>';
async function mount(t,width,height,scale,dir,text){
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"}),requests=[];
 await p.route("**/*",route=>{requests.push(route.request().url());return route.abort()});
 t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><body><button id="before">Before reader</button><div id="call-media" style="height:180px;width:'+width+'px"><div id="call-visual"><div id="call-presentation" class="studio-stage"><div class="stage-player"><canvas width="1280" height="720" role="img" aria-label="Fictional example"></canvas><article class="stage-text">'+text+'</article></div></div></div></div><button id="after">After reader</button></body></html>');
 if(scale!==1)await p.evaluate(scale=>{const stage=document.querySelector(".studio-stage"),els=[stage,...stage.querySelectorAll("*")],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");},scale);
 if(wiring)await p.evaluate(wiring=>{const container=document.querySelector(".studio-stage"),caption=container.querySelector("article"),canvas=container.querySelector("canvas");window.readerFixture=new Function(wiring)()(container,caption,canvas,"Fictional reader");},wiring);
 const stage=p.locator("#call-presentation"),sample=()=>stage.evaluate(e=>{const style=getComputedStyle(e);return {active:document.activeElement.id,scroll:e.scrollTop,max:e.scrollHeight-e.clientHeight,height:e.clientHeight,caption:getComputedStyle(e.querySelector("article")).display,canvas:getComputedStyle(e.querySelector("canvas")).display,role:e.getAttribute("role"),label:e.getAttribute("aria-label"),tab:e.getAttribute("tabindex"),doc:scrollY,focus:e.matches(":focus-visible"),outline:[style.outlineStyle,parseFloat(style.outlineWidth),parseFloat(style.outlineOffset)]};});
 return {p,stage,sample};
}
for(const [width,height,scale,dir,overflow] of [[320,300,2,"ltr",true],[568,180,3,"rtl",true],[320,760,1,"ltr",false]])
test("Stage caption native keyboard scroll "+[width,height,scale,dir].join(" "),async t=>{
 const {p,sample}=await mount(t,width,height,scale,dir,overflow?long:short);
 const before=await sample();assert.notEqual(before.caption,"none");assert.equal(before.canvas,"none");assert.equal(before.max>0,overflow,JSON.stringify(before));
 await p.locator("#before").focus();await p.keyboard.press("Tab");const tabbed=await sample();
 if(overflow){
   // Wait for the actual native End movement to settle before reversing.
   // A sampled near-bottom coordinate can precede a final scroll animation.
   await p.evaluate(()=>{const e=document.querySelector("#call-presentation");window.stageEndSettled=false;e.addEventListener("scrollend",event=>{
     if(event.isTrusted&&e.scrollTop>=e.scrollHeight-e.clientHeight-1)stageEndSettled=true;
   });});
   await p.keyboard.press("End");
   if(tabbed.active==="call-presentation"){
     await p.waitForFunction(()=>{const e=document.querySelector("#call-presentation");return stageEndSettled&&e.scrollTop>=e.scrollHeight-e.clientHeight-1;});
     const lower=await sample();
     await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
     const settled=await sample();
     assert.equal(settled.scroll,lower.scroll);assert.ok(settled.scroll>=settled.max-1&&settled.active==="call-presentation"&&settled.doc===before.doc,JSON.stringify({lower,settled}));
   }
   const end=await sample();
   console.log("STAGE_KEYBOARD_READER",JSON.stringify({width,height,scale,dir,before,tabbed,end}));
   assert.ok(tabbed.active==="call-presentation"&&tabbed.focus&&end.scroll>0&&end.scroll>=end.max-1,JSON.stringify({tabbed,end}));
   assert.deepEqual([tabbed.role,tabbed.label,tabbed.tab,tabbed.outline],["region","Fictional reader’s presentation","0",["solid",2,-2]]);
   await p.evaluate(()=>{const e=document.querySelector("#call-presentation");window.stageHomeSettled=false;e.addEventListener("scrollend",event=>{
     if(event.isTrusted&&e.scrollTop===0)stageHomeSettled=true;
   });});
   await p.keyboard.press("Home");
   await p.waitForFunction(()=>document.querySelector("#call-presentation").scrollTop===0&&stageHomeSettled);
   const top=await sample(),heading=await p.locator("#call-presentation").evaluate(e=>{
     const r=e.getBoundingClientRect(),first=e.querySelector("article").firstElementChild,b=first.getBoundingClientRect();
     return {full:b.top>=r.top&&b.bottom<=r.bottom&&b.left>=r.left&&b.right<=r.right,hit:first.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2))};
   });
   assert.ok(top.active==="call-presentation"&&top.scroll===0&&top.doc===before.doc&&heading.full&&heading.hit,JSON.stringify({top,heading}));
   await p.keyboard.press("Tab");assert.equal(await p.evaluate(()=>document.activeElement.id),"after");
 }else{assert.deepEqual([tabbed.active,tabbed.role,tabbed.label,tabbed.tab],["after",null,null,null]);}
});
for(const dir of ["ltr","rtl"])
test("Stage caption keyboard eligibility follows content and retires on blur "+dir,async t=>{
 const {p,stage,sample}=await mount(t,320,760,1,dir,short);
 const initial=await sample();assert.equal(initial.max,0);assert.deepEqual([initial.role,initial.label,initial.tab],[null,null,null]);
 await stage.locator("article").evaluate((e,text)=>e.innerHTML=text,long.repeat(3));
 await p.waitForFunction(()=>document.querySelector("#call-presentation").getAttribute("tabindex")==="0");
 await p.locator("#before").focus();await p.keyboard.press("Tab");assert.equal((await sample()).active,"call-presentation");
 await p.keyboard.press("End");await p.waitForFunction(()=>{const e=document.querySelector("#call-presentation");return e.scrollTop>=e.scrollHeight-e.clientHeight-1});
 // Wait for initial geometry callbacks; changing only overflowing caption
 // content must not call the existing renderer/reveal or invalidate path.
 await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const prior=await p.evaluate(()=>({...readerFixture.calls}));
 await stage.locator("article").evaluate(e=>{const line=document.createElement("p");line.textContent="One more fictional paragraph.";e.append(line);});
 await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 assert.deepEqual(await p.evaluate(()=>readerFixture.calls),prior);
 await stage.locator("article").evaluate((e,text)=>e.innerHTML=text,short);
 await p.waitForFunction(()=>document.querySelector("#call-presentation").getAttribute("tabindex")==="-1");
 const fit=await sample();assert.equal(fit.max,0);assert.deepEqual([fit.active,fit.role,fit.tab],["call-presentation","region","-1"]);
 await p.keyboard.press("Tab");await p.waitForFunction(()=>!document.querySelector("#call-presentation").hasAttribute("tabindex"));
 const retired=await sample();assert.deepEqual([retired.active,retired.role,retired.label,retired.tab],["after",null,null,null]);
 await stage.locator("article").evaluate((e,text)=>e.innerHTML=text,long.repeat(3));
 await p.waitForFunction(()=>document.querySelector("#call-presentation").getAttribute("tabindex")==="0");
 // Exact release abort clears every attribute and the queued fit lifetime.
 await p.evaluate(()=>{readerFixture.release();document.querySelector("#call-presentation").hidden=true;});
 await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const hidden=await sample();assert.deepEqual([hidden.role,hidden.label,hidden.tab],[null,null,null]);
});
test("Stage canvas companion does not add a text-reader stop",async t=>{
 const {sample}=await mount(t,700,760,1,"ltr",long);
 const state=await sample();assert.equal(state.caption,"none");assert.notEqual(state.canvas,"none");assert.deepEqual([state.role,state.label,state.tab],[null,null,null]);
});
test("Stage caption resize keeps the current keyboard visit without adding a canvas stop",async t=>{
 const {p,stage,sample}=await mount(t,320,300,2,"ltr",long);
 await p.locator("#before").focus();await p.keyboard.press("Tab");assert.equal((await sample()).active,"call-presentation");
 await p.setViewportSize({width:1180,height:760});
 await stage.evaluate(e=>{e.closest("#call-media").style.width="700px";for(const node of [e,...e.querySelectorAll("*")])node.style.removeProperty("font-size");});
 await p.waitForFunction(()=>{const e=document.querySelector("#call-presentation");return getComputedStyle(e.querySelector("canvas")).display!=="none"&&e.getAttribute("tabindex")==="-1";});
 assert.equal((await sample()).active,"call-presentation");
 await p.keyboard.press("Tab");
 await p.waitForFunction(()=>!document.querySelector("#call-presentation").hasAttribute("tabindex"));
 const canvas=await sample();assert.deepEqual([canvas.active,canvas.caption,canvas.role,canvas.label,canvas.tab],["after","none",null,null,null]);
 await p.setViewportSize({width:320,height:300});
 await stage.evaluate(e=>{e.closest("#call-media").style.width="320px";const els=[e,...e.querySelectorAll("*")],sizes=els.map(node=>parseFloat(getComputedStyle(node).fontSize));els.forEach((node,i)=>node.style.fontSize=sizes[i]*2+"px");});
 await p.waitForFunction(()=>document.querySelector("#call-presentation").getAttribute("tabindex")==="0");
 await p.locator("#before").focus();await p.keyboard.press("Tab");assert.equal((await sample()).active,"call-presentation");
 await p.keyboard.press("Tab");assert.equal((await sample()).active,"after");
});
