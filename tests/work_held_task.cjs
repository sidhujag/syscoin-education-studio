// Actual shipped Work task browser in an intercepted local page.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),path=require("node:path");
const {chromium}=require("playwright-core");
const site="https://work-held.invalid",root=path.join(__dirname,"../portal");let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function mount(t,width,scope){
 const p=await browser.newPage({viewport:{width,height:640},offline:true,serviceWorkers:"block"}),errors=[],external=[];
 p.on("pageerror",e=>errors.push(e.message));t.after(async()=>{await p.close();assert.deepEqual(errors,[]);assert.deepEqual(external,[]);});
 await p.route("**/*",route=>{const u=new URL(route.request().url());
  if(u.origin===site&&u.pathname==="/")return route.fulfill({contentType:"text/html",body:'<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><link rel=stylesheet href="/style.css">'+(scope==='team'?'<dialog open><button id="team-task-list" hidden></button><button id="team-task-close"></button><div id="team-task-work"></div></dialog>':'<div id="directory-work"></div>')});
  if(u.origin===site&&/^\/[a-z0-9-]+\.(js|css)$/i.test(u.pathname))return route.fulfill({path:root+u.pathname});
  external.push(u.href);return route.abort();
 });
 await p.goto(site+"/");
 await p.evaluate(async scope=>{
  const {taskBrowser}=await import("/worklog.js"),now=1800000000;
  const card=(id,title)=>({key:"peer:"+id,title,state:"working",work_state:"working",closed:false,historical:false,updated:now-100-id,stamp:'initial'+id,
   assignees:["sam"],work_assignees:["sam"],creator:"sam",supervisor:"",audience:"team"});
  const cards=[card(1,"First current task"),card(2,"Second current task")];
  const fx=window.fx={cards,now,reads:[],writes:[]};
  const api=async(op,body,query)=>{
   if(op!=="worklog"||body){fx.writes.push({op,body});throw Error("Unexpected operation");}
   const q=Object.fromEntries(new URLSearchParams(query));fx.reads.push(q);
   const names={sam:"Sam"};
   if(q.item){const card=cards.find(c=>c.key===q.item);if(!card)throw Error("Missing exact task");
    return {card:structuredClone(card),names,now:fx.now,links:{items:[],before:null},outputs:[],events:[],commitments:[],summary:"Exact current task "+card.key,current:null};}
   return {items:structuredClone(cards),names,now:fx.now,member:q.member||"",search:q.search||"",before:null};
  };
  fx.browser=taskBrowser({root:document.querySelector(scope==="team"?"#team-task-work":"#directory-work"),api,name:id=>id==="sam"?"Sam":id,
   openChat:()=>{throw Error("Unexpected chat");},current:()=>true,changed:()=>{throw Error("Unexpected change");}});
  await fx.browser.show();
 },scope);
 await p.locator('.task-card[data-key="peer:1"]').waitFor();return p;
}
for(const width of [320,1180])for(const scope of ["embedded","team"])for(const mode of ["unchanged focal","search sibling","changed focal","removed focal","newer focus","clock only"])
test("Work held exact task activation "+width+" "+scope+" "+mode,async t=>{
 const p=await mount(t,width,scope),target=p.locator('.task-card[data-key="peer:1"]'),field=p.locator(".task-search input");
 if(mode==="search sibling"){await field.fill("task");await field.press("Enter");await p.waitForFunction(()=>fx.reads.some(q=>q.search==="task"));await target.waitFor();}
 const original=await target.elementHandle();await target.focus();assert.ok(await target.evaluate(el=>el===document.activeElement));
 await p.keyboard.down("Space");
 if(mode==="newer focus")await field.focus();
 await p.evaluate(async mode=>{
  if(mode==="changed focal"){fx.cards[0].work_state="blocked";fx.cards[0].updated=fx.now-1;fx.cards[0].stamp="changed1";}
  else if(mode==="removed focal")fx.cards.splice(0,1);
  else if(mode==="clock only")fx.now+=1;
  else{fx.cards[1].work_state="blocked";fx.cards[1].updated=fx.now-1;fx.cards[1].stamp="changed2";fx.cards.reverse();}
  await fx.browser.refresh(null,true);
 },mode);
 const before=await original.evaluate(e=>({attached:e.isConnected,focused:e===document.activeElement}));
 if(["unchanged focal","search sibling","newer focus"].includes(mode)){
  const sibling=p.locator('.task-card[data-key="peer:2"]');assert.equal(await sibling.locator(".task-state").innerText(),"Blocked");assert.equal(await p.locator(".task-card").first().getAttribute("data-key"),"peer:2");
 }
 await p.keyboard.up("Space");await p.waitForTimeout(150);
 const reads=await p.evaluate(()=>fx.reads),details=reads.filter(q=>q.item).map(q=>q.item);
 console.log("WORK_HELD_TASK",JSON.stringify({width,scope,mode,before,details,reads}));
 const shouldOpen=mode==="unchanged focal"||mode==="search sibling"||mode==="clock only";
 assert.deepEqual(details,shouldOpen?["peer:1"]:[]);
 if(shouldOpen)assert.ok(before.attached&&before.focused);
 else if(mode==="newer focus")assert.ok(await field.evaluate(e=>e===document.activeElement));
 else if(mode==="changed focal")assert.equal(await target.locator(".task-state").innerText(),"Blocked");
 else if(mode==="removed focal")assert.equal(await target.count(),0);
 assert.deepEqual(await p.evaluate(()=>fx.writes),[]);await original.dispose();
});
