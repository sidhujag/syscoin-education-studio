// Actual Work detail reader native text selection, no live requests.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),path=require("node:path");
const {chromium}=require("playwright-core");
const site="https://work-description.invalid",root=path.join(__dirname,"../portal");let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function mount(t,width,caseTask=false){
 const p=await browser.newPage({viewport:{width,height:640},offline:true,serviceWorkers:"block"}),errors=[],external=[];
 p.on("pageerror",e=>errors.push(e.message));t.after(async()=>{await p.close();assert.deepEqual(errors,[]);assert.deepEqual(external,[]);});
 await p.route("**/*",route=>{const u=new URL(route.request().url());
  if(u.origin===site&&u.pathname==="/")return route.fulfill({contentType:"text/html",body:'<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><link rel=stylesheet href="/style.css"><p id="outside">Outside independent reader text remains available.</p><div id="directory-work"></div>'});
  if(u.origin===site&&/^\/[a-z0-9-]+\.(js|css)$/i.test(u.pathname))return route.fulfill({path:root+u.pathname});
  external.push(u.href);return route.abort();
 });
 await p.goto(site+"/");
 await p.evaluate(async caseTask=>{
  const {taskBrowser}=await import("/worklog.js"),now=1800000000,key=caseTask?"case:1":"peer:1";
  const card={key,title:"Current exact task",state:caseTask?"unanswered":"working",...(caseTask?{}:{work_state:"working",work_assignees:["sam"]}),
   closed:false,historical:false,updated:now-100,stamp:"initial",assignees:["sam"],creator:caseTask?"owner":"sam",supervisor:"",audience:"team"};
  const progress={next_action:"Review requirements.",wake_reason:"New evidence.",evidence_outstanding:"Current findings.",blockers:"",intervention:{when:"",requested:false}};
  const fx=window.fx={card,now,summary:caseTask?"Check the current criteria.\nRead the exact next action.":"Study the current project requirements and record the findings.",
   expected:caseTask?"":"Provide the verified answer with independently readable evidence.",
   events:caseTask?[{id:1,actor:"owner",at:now-100,kind:"create",body:"Created case."}]:[{id:10,actor:"sam",at:now-100,kind:"update",body:"Earlier progress."}],
   commitments:caseTask?[]:[{member:"sam",name:"Sam",state:"working",body:"Earlier progress.",at:now-100,output:null,progress,progress_source:{id:10,at:now-100}}],
   current:caseTask?{next_action:"Read the exact next action.",update:"Created case."}:{reporter:"sam",reported_at:now-100,event:10,next_action:progress.next_action,update:"Earlier progress."},
   reads:[],writes:[]};
  fx.advance=mode=>{
   fx.card.updated=fx.now-1;fx.card.stamp="fresh";
   if(caseTask){
    fx.summary="The revised acceptance criteria.\nRead the amended next action.";
    fx.current={next_action:"Read the amended next action.",update:"Updated plan."};
    fx.events.unshift({id:2,actor:"owner",at:fx.now-1,kind:"plan",body:"Updated plan."});
   }else{
    const at=fx.now-1,body="New progress on the same task.",next={...progress,next_action:"Record current findings."};
    fx.events.unshift({id:11,actor:"sam",at,kind:"update",body});
    fx.commitments[0]={...fx.commitments[0],at,body,progress:next,progress_source:{id:11,at}};
    fx.current={reporter:"sam",reported_at:at,event:11,next_action:next.next_action,update:body};
   }
   if(mode==="removed current")fx.removed=true;
  };
  const api=async(op,body,query)=>{
   if(op!=="worklog"||body){fx.writes.push({op,body});throw Error("Unexpected operation");}
   const q=Object.fromEntries(new URLSearchParams(query));fx.reads.push(q);
   if(fx.hold)await new Promise(resolve=>fx.release=resolve);
   if(fx.removed)throw Object.assign(Error("The task is no longer available to this account."),{status:409});
   if(q.item!==key)throw Error("Unexpected exact task");
   return {card:structuredClone(fx.card),names:{sam:"Sam",owner:"Owner"},now:fx.now,links:{items:[],before:null},outputs:[],events:structuredClone(fx.events),commitments:structuredClone(fx.commitments),
    summary:fx.summary,expected:fx.expected,current:structuredClone(fx.current)};
  };
  fx.browser=taskBrowser({root:document.querySelector("#directory-work"),api,name:id=>id==="sam"?"Sam":id,
   openChat:()=>{throw Error("Unexpected chat");},current:()=>true,changed:()=>{throw Error("Unexpected change");}});
  await fx.browser.show("",key);
 },caseTask);
 await p.locator(".task-page > .task-copy").first().waitFor();return p;
}
async function select(p,locator,backward=false){
 await locator.scrollIntoViewIfNeeded();
 const points=await locator.evaluate((e,backward)=>{
  const n=e.firstChild,r=document.createRange();
  const at=i=>{r.setStart(n,i);r.collapse(true);const g=r.getBoundingClientRect();return {x:g.x,y:g.y+g.height/2};};
  window.selectionGesture=[];
  for(const type of ["mousedown","mouseup"])document.addEventListener(type,ev=>selectionGesture.push({type,trusted:ev.isTrusted}),{once:true,capture:true});
  return {start:at(backward?15:2),end:at(backward?2:15),length:n.length};
 },backward);
 await p.mouse.move(points.start.x,points.start.y);await p.mouse.down();
 await p.mouse.move(points.end.x,points.end.y,{steps:8});await p.mouse.up();
 const before=await locator.evaluate(e=>{
  const s=document.getSelection(),n=e.firstChild;
  window.beforeAnchor=s.anchorNode;window.beforeFocus=s.focusNode;
  return {text:s.toString(),anchor:s.anchorOffset,focus:s.focusOffset,inside:s.anchorNode===n&&s.focusNode===n,gesture:selectionGesture};
 });
 assert.ok(before.text.length>5&&before.text.length<points.length&&before.inside,JSON.stringify({points,before}));
 assert.ok(backward?before.anchor>before.focus:before.anchor<before.focus,JSON.stringify({points,before}));
 assert.deepEqual(before.gesture,[{type:"mousedown",trusted:true},{type:"mouseup",trusted:true}]);
 return before;
}
for(const width of [320,1180])for(const mode of ["summary forward","summary backward","expected forward","expected backward","newer expected","outside newer","changed case","removed current"])
test("Work task description native selection "+width+" "+mode,async t=>{
 const p=await mount(t,width,mode==="changed case"),summary=p.locator(".task-page > .task-copy").first(),expected=p.locator(".task-page > .task-copy").nth(1);
 let before=await select(p,mode.startsWith("expected")?expected:summary,mode.includes("backward"));
 const update=mode=>fx.advance(mode);
 if(mode==="newer expected"||mode==="outside newer"){
  await p.evaluate(()=>{fx.hold=true;fx.pending=fx.browser.refresh(null,true);});
  await p.waitForFunction(()=>!!fx.release);
  before=await select(p,mode==="newer expected"?expected:p.locator("#outside"),true);
  await p.evaluate(update,mode);await p.evaluate(async()=>{fx.hold=false;fx.release();await fx.pending;});
 }else{await p.evaluate(update,mode);await p.evaluate(()=>fx.browser.refresh(null,true));}
 const after=await p.evaluate(()=>{
  const s=document.getSelection();return {text:s.toString(),anchor:s.anchorOffset,focus:s.focusOffset,
   sameAnchor:s.anchorNode===window.beforeAnchor,sameFocus:s.focusNode===window.beforeFocus,
   connected:window.beforeAnchor.isConnected&&window.beforeFocus.isConnected};
 });
 console.log("WORK_DESCRIPTION_SELECTION",JSON.stringify({width,mode,before,after}));
 const keep=!["changed case","removed current"].includes(mode);
 if(keep){assert.equal(after.text,before.text);assert.equal(after.anchor,before.anchor);assert.equal(after.focus,before.focus);assert.ok(after.sameAnchor&&after.sameFocus&&after.connected);}
 else{assert.equal(after.text,"");assert.ok(!after.sameAnchor&&!after.sameFocus&&!after.connected);}
 assert.deepEqual(await p.evaluate(()=>fx.writes),[]);
});

for(const width of [320,1180])for(const mode of ["summary","expected"])
test("Work task description trusted double-click selection "+width+" "+mode,async t=>{
 const p=await mount(t,width),target=p.locator(".task-page > .task-copy").nth(mode==="summary"?0:1);
 await target.scrollIntoViewIfNeeded();
 const point=await target.evaluate(e=>{
  const n=e.firstChild,r=document.createRange();r.setStart(n,7);r.setEnd(n,8);const g=r.getBoundingClientRect(),x=g.x+g.width/2,y=g.y+g.height/2;
  window.selectionClicks=[];e.addEventListener("dblclick",ev=>selectionClicks.push(ev.isTrusted),{once:true});
  return {x,y,hit:e.contains(document.elementFromPoint(x,y)),width:g.width,height:g.height};
 });
 assert.ok(point.hit&&point.width>0&&point.height>0,JSON.stringify(point));
 await p.mouse.dblclick(point.x,point.y);
 const before=await target.evaluate(e=>{const s=document.getSelection();window.beforeAnchor=s.anchorNode;window.beforeFocus=s.focusNode;
  return {text:s.toString(),anchor:s.anchorOffset,focus:s.focusOffset,inside:e.contains(s.anchorNode)&&e.contains(s.focusNode),trusted:selectionClicks};});
 console.log("WORK_TRUSTED_SELECTION_BEFORE",JSON.stringify({width,mode,point,before}));
 assert.ok(before.text.length>0&&before.inside&&before.anchor!==before.focus);assert.deepEqual(before.trusted,[true]);
 await p.evaluate(async()=>{fx.advance("progress");await fx.browser.refresh(null,true);});
 const after=await p.evaluate(()=>{const s=document.getSelection();return {text:s.toString(),anchor:s.anchorOffset,focus:s.focusOffset,
  sameAnchor:s.anchorNode===beforeAnchor,sameFocus:s.focusNode===beforeFocus,connected:beforeAnchor.isConnected&&beforeFocus.isConnected};});
 console.log("WORK_TRUSTED_SELECTION_AFTER",JSON.stringify({width,mode,after}));
 assert.equal(after.text,before.text);assert.equal(after.anchor,before.anchor);assert.equal(after.focus,before.focus);
 assert.ok(after.sameAnchor&&after.sameFocus&&after.connected);assert.deepEqual(await p.evaluate(()=>fx.writes),[]);
});
