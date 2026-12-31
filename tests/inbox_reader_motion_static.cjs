// Native fictional Inbox heads and passive presentation only: no full app,
// notification/seen APIs, contacts, message activation or network.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core"),read=f=>fs.readFileSync(path.resolve(__dirname,"../portal",f),"utf8"),ui=read("ui.js"),src=read("inbox.js"),css=read("style.css");
function extract(source,name){const m=new RegExp("^(?:export )?function "+name+"\\(","m").exec(source),a=m?.index,b=source.indexOf("\n}",a);assert.ok(a>=0&&b>a,name);return source.slice(a,b+2).replace("export function","function");}
const common=ui.replace(/\bexport /g,"")+"\n"+extract(src,"decisionLabel");
const start=src.indexOf("  function scrollBounds("),end=src.indexOf("  function seen()",start);assert.ok(start>=0&&end>start);
const presentation=src.slice(start,end).replace("button.onclick=()=>jump(row);","button.onclick=()=>window.forbidden++;");
const extra=src.match(/  const rowMotion=new WeakSet\(\),listReader=watchReaderScroll\([\s\S]*?\n\s*\}\);/)?.[0]||"";
const code=common+"\nconst dialog=$('chat-inbox'),list=$('inbox-items'),readingMarks=new WeakMap(),name=()=>\"Fictional reader\",unread=null;let current=[],offpage=0,rendered=\"\";"+extra+presentation+"\nreturn rows=>{current=rows;render(rows.length)};";
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,1180])for(const mode of ["stationary","wheel","wheel return","fresh focus","outside","clipped","clipped parked","retired","wheel repeat"])test("Inbox passive actual reader "+width+" "+mode,async t=>{
 const p=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:"block"});t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style></head><body><small id="work-count"></small><small id="team-count"></small><small id="inbox-count"></small><button id="open-inbox" type="button">Inbox</button><dialog id="chat-inbox" aria-labelledby="inbox-title"><div class="row"><h2 id="inbox-title">Inbox</h2><button id="inbox-close" class="icon" aria-label="Close inbox">×</button></div><small id="inbox-window" role="status" hidden></small><div id="inbox-items"></div><div class="row"><small id="inbox-hint" role="status" tabindex="-1"></small><button id="inbox-notify" type="button">Alerts</button></div><details id="organize"><summary>Clean up conversations</summary><div id="cleanup-results"></div></details></dialog></body></html>');
 await p.evaluate(code=>{window.forbidden=0;window.fixtureDraw=new Function(code)();window.rows=Array.from({length:24},(_,i)=>({thread:"group:"+(i+1),id:100-i,title:"Fictional review "+(i+1),sender:"fixture",count:1,kind:"mention"}));fixtureDraw(rows);document.getElementById("chat-inbox").showModal();},code);
 const list=p.locator("#inbox-items"),target=list.locator('[data-thread="group:6"]'),close=p.locator("#inbox-close");
 const geometry=()=>p.evaluate(()=>{const list=document.getElementById("inbox-items"),dialog=document.getElementById("chat-inbox"),b=list.getBoundingClientRect(),d=dialog.getBoundingClientRect(),top=Math.max(0,b.top+list.clientTop,d.top+dialog.clientTop),bottom=Math.min(innerHeight,b.bottom-list.clientTop,d.bottom-dialog.clientTop),r=list.querySelector('[data-thread="group:6"]')?.getBoundingClientRect();return {y:list.scrollTop,outer:dialog.scrollTop,top,bottom,active:document.activeElement.dataset.thread||document.activeElement.id,focus:r?[r.top,r.bottom]:null,full:r?.top>=top&&r?.bottom<=bottom,hit:!!r&&list.querySelector('[data-thread="group:6"]').contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),visible:[...list.querySelectorAll("button[data-thread]")].map(e=>({id:e.dataset.thread,t:e.getBoundingClientRect().top,b:e.getBoundingClientRect().bottom})).filter(r=>r.b>top&&r.t<bottom)};});
 await target.evaluate((el,clipped)=>{const list=el.closest("#inbox-items"),box=list.getBoundingClientRect(),r=el.getBoundingClientRect();list.scrollTop+=clipped?r.bottom-box.top-8:(r.top+r.bottom-box.top-box.bottom)/2;el.focus({preventScroll:true});},mode==="clipped");
 let before=await geometry();assert.ok(before.active==="group:6"&&(mode==="clipped"?!before.full:before.full),JSON.stringify(before));
 if(mode.startsWith("wheel")||mode==="fresh focus"){
   const box=await list.boundingBox(),delta=-12;await p.mouse.move(box.x+box.width/2,(before.top+before.bottom)/2);await p.mouse.wheel(0,delta);
   await p.waitForFunction(y=>Math.abs(document.getElementById("inbox-items").scrollTop-y)<=1,before.y+delta);await p.waitForTimeout(80);
   if(mode==="wheel return"){await p.mouse.wheel(0,-delta);await p.waitForFunction(y=>Math.abs(document.getElementById("inbox-items").scrollTop-y)<=1,before.y);await p.waitForTimeout(80);}
   if(mode==="fresh focus"){await close.focus({preventScroll:true});await target.focus({preventScroll:true});}
 }else if(mode==="clipped parked"){
   const box=await list.boundingBox(),delta=before.focus[1]-before.top-8;
   assert.ok(before.full&&delta>0,JSON.stringify(before));
   await list.evaluate(el=>{window.parkMotion={wheel:false,end:false};el.addEventListener("wheel",e=>{if(e.isTrusted)parkMotion.wheel=true;},{once:true});el.addEventListener("scrollend",e=>{if(e.isTrusted&&parkMotion.wheel)parkMotion.end=true;});});
   await p.mouse.move(box.x+box.width/2,(before.top+before.bottom)/2);await p.mouse.wheel(0,delta);
   await p.waitForFunction(y=>Math.abs(document.getElementById("inbox-items").scrollTop-y)<=1&&parkMotion.wheel&&parkMotion.end,before.y+delta);
 }else if(mode==="outside")await close.focus({preventScroll:true});
 const chosen=await geometry();if(mode.startsWith("clipped")){
   assert.ok(!chosen.full&&chosen.active==="group:6"&&Math.abs(chosen.focus[1]-chosen.top-8)<=1.5,JSON.stringify(chosen));
   assert.equal(chosen.outer,before.outer);
 }else assert.ok(chosen.full,JSON.stringify(chosen));
 const marker=chosen.visible.find(r=>r.id!=="group:6");assert.ok(marker,JSON.stringify(chosen));
 await p.evaluate(()=>{window.reveals=[];const old=Element.prototype.scrollIntoView;Element.prototype.scrollIntoView=function(...args){reveals.push(this.dataset.thread||this.id||this.tagName);return old.apply(this,args)}});
 await p.evaluate(mode=>{const row=rows.splice(5,1)[0];if(mode!=="retired")rows.splice(18,0,row);fixtureDraw(rows);},mode);
 const after=await geometry(),reveals=await p.evaluate(()=>reveals);
 const result={width,mode,before,chosen,after,marker,reveals};console.log("INBOX",JSON.stringify(result));
 if(mode==="retired")assert.equal(after.active,"inbox-close");
 else if(mode==="outside")assert.equal(after.active,"inbox-close");
 else assert.equal(after.active,"group:6");
 if(mode==="stationary"||mode==="fresh focus"||mode==="clipped"){assert.ok(after.full&&after.hit,JSON.stringify(result));assert.deepEqual(reveals,["group:6"]);}
 else if(mode.startsWith("wheel")||mode==="clipped parked"){
   assert.deepEqual(reveals,[]);const kept=after.visible.find(r=>r.id===marker.id);
   assert.ok(kept&&Math.abs(kept.t-marker.t)<=1.5,JSON.stringify(result));
   if(mode==="wheel repeat"){
     const selected=after.visible.find(r=>r.id!=="group:6");await p.evaluate(()=>{rows.unshift(rows.splice(18,1)[0]);fixtureDraw(rows)});
     const again=await geometry(),same=again.visible.find(r=>r.id===selected.id);
     assert.equal(again.active,"group:6");assert.deepEqual(await p.evaluate(()=>reveals),[]);
     assert.ok(same&&Math.abs(same.t-selected.t)<=1.5,JSON.stringify({selected,again}));
   }
 }
 if(mode.startsWith("clipped"))assert.equal(after.outer,chosen.outer);
 assert.equal(await p.evaluate(()=>forbidden),0);assert.deepEqual(requests,[]);
});
