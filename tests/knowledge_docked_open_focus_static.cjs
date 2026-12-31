// Mounted exact Knowledge module and local UI helpers with synthetic
// read-only list/detail results. Native key selection; no live access.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test,before,after}=require("node:test"),{chromium,webkit}=require("playwright-core");
const portal=path.join(__dirname,"../portal"),read=n=>fs.readFileSync(path.join(portal,n),"utf8");
const css=["style.css","knowledge.css","participants.css","call-media.css","apps.css","apps-shell.css","team-board.css","portraits.css","stage.css"].map(read).join("\n");
const html=read("index.html"),markup=id=>html.match(new RegExp('<dialog id="'+id+'"[\\s\\S]*?<\\/dialog>'))[0];
const data=s=>"data:text/javascript;base64,"+Buffer.from(s).toString("base64");
const ui=data(read("ui.js")),moduleURL=data(read("knowledge.js").replace('from "./ui.js"','from '+JSON.stringify(ui)));
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>{browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH});});
after(async()=>browser?.close());

for(const [width,height,paneH,sideW,scale,needsReveal] of [
 [980,250,200,396,3,true],[980,280,224,396,3,true],[980,250,200,374,3,false],[1180,640,510,396,1,false],[568,640,0,0,1,false]
])for(const dir of ["ltr","rtl"])test("Knowledge native initial selected reader "+[width,height,paneH,sideW,scale,dir].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
 t.after(()=>p.close());const requests=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html dir="'+dir+'"><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style></head><body><button type="button" id="open-knowledge">Knowledge</button>'+markup("knowledge")+markup("detail")+'</body></html>');
 await p.evaluate(async({paneH,sideW,moduleURL,ui})=>{
  const {knowledge}=await import(moduleURL),{elementPlacement}=await import(ui);
  const chat=document.querySelector("#detail"),box=document.querySelector("#knowledge"),detail=box.querySelector("#knowledge-detail");
  if(paneH){
   chat.dataset.side="knowledge";chat.classList.add("sized");chat.style.setProperty("--chat-height",paneH+"px");chat.style.setProperty("--chat-width","900px");chat.style.setProperty("--knowledge-width",sideW+"px");
   chat.querySelector("#chat-side").hidden=false;chat.querySelector("#person-more").hidden=true;chat.querySelector("#side-knowledge").hidden=false;
   chat.querySelector("#chat").hidden=false;chat.querySelector("#person").textContent="Casey";chat.showModal();
  }
  const item={key:"note:1",kind:"note",status:"reference",scope:"Shared note",title:"Reference notes",summary:"Fictional reading",body:"Compare the report.",citation:"",timestamp:0,byline:"Casey"};
  window.pending=[];window.reads=[];
  const api=(route,body,query,mode,signal)=>{
   if(route!=="knowledge"||body!==null)throw Error("Unrelated request");
   const params=new URLSearchParams(query);reads.push({route,item:params.get("item"),search:params.get("search")});
   if(params.has("item"))return new Promise((resolve,reject)=>pending.push({resolve,reject}));
   return Promise.resolve({items:[item],total:1,disputed:0,before:""});
  };
  window.settleRead=(i,fail=false)=>fail?pending[i].reject(Error("synthetic read failure")):pending[i].resolve({item});
  window.reader=knowledge({api,allowed:()=>true,thread:()=>"fictional",dock:()=>!!paneH,dismiss:()=>{}});
  window.reader.find();
  window.readerSample=()=>{
   const r=elementPlacement(detail),d=box.getBoundingClientRect(),focused=document.activeElement;
   return {focused:focused.id,focusVisible:focused.matches(":focus-visible"),selected:box.classList.contains("kb-selected"),
    outer:box.scrollTop,outerMax:box.scrollHeight-box.clientHeight,inner:detail.scrollTop,body:box.querySelector(".kb-body").clientHeight,
    dock:box.parentElement.id,rect:r?.rect.toJSON()||null,clip:r?.clip||null,visible:!!r?.visible,full:!!r?.full,
    viewport:{top:d.top,bottom:d.bottom},chatScroll:chat.scrollTop,reads:[...reads]};
  };
 },{paneH,sideW,moduleURL,ui});
 await p.waitForSelector('.kb-card[data-item="note:1"]');
 const sample=()=>p.evaluate(()=>readerSample());
 const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const search=p.locator("#knowledge-search");
 await p.evaluate(scale=>{
  const d=document.querySelector("#knowledge"),els=[d,...d.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));
  els.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
 },scale);
 await search.focus();await settle();const before=await sample();
 // Search Enter is the actual source shortcut to its first exact result.
 await search.press("Enter");await p.waitForFunction(()=>pending.length===1);await settle();
 const first=await sample();
 // A pending read may fail. Retry while the previous reader is visible.
 await p.evaluate(()=>settleRead(0,true));const retry=p.getByRole("button",{name:"Try again",exact:true});await retry.waitFor();
 await retry.focus();await settle();const retryBefore=await sample();await retry.press("Enter");
 await p.waitForFunction(()=>pending.length===2);await settle();const retryPending=await sample();
 // A newer user's native focus choice owns the reader while the retry
 // response is held and must remain where it is after resolution.
 const close=p.locator("#knowledge-close");await close.focus();await settle();const parked=await sample();
 await p.evaluate(()=>settleRead(1));await p.waitForSelector("#knowledge-detail h3");await settle();const loaded=await sample();
 console.log("KNOWLEDGE_DOCK_OPEN",JSON.stringify({width,height,paneH,sideW,scale,dir,needsReveal,before,first,retryBefore,retryPending,parked,loaded}));
 assert.ok(first.selected&&first.focused==="knowledge-detail"&&first.focusVisible&&first.visible&&first.full,JSON.stringify(first));
 if(needsReveal)assert.ok(first.outer>before.outer&&first.outer===first.outerMax,JSON.stringify({before,first}));
 // Selection can shrink the scrollable range. A fitting reader must keep
 // the original offset up to the new maximum, without any additional motion.
 else assert.equal(first.outer,Math.min(before.outer,first.outerMax));
 assert.equal(first.chatScroll,before.chatScroll);
 assert.equal(retryPending.focused,"knowledge-detail");assert.equal(retryPending.outer,retryBefore.outer);
 assert.equal(loaded.focused,"knowledge-close");assert.equal(loaded.outer,parked.outer);
 assert.deepEqual(loaded.reads,[{route:"knowledge",item:null,search:null},{route:"knowledge",item:"note:1",search:null},{route:"knowledge",item:"note:1",search:null}]);
 assert.deepEqual(requests,[]);
});
