// Exact detached picker markup, local fictional draft handlers only. No
// mounted application, membership request, save callback or real records.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{before,after,test}=require("node:test");
const {chromium,webkit}=require("playwright-core");
const source=name=>fs.readFileSync(path.resolve(__dirname,"../portal",name),"utf8"),groups=source("groups.js");
const markup=source("index.html").match(/<dialog id="group-picker"[\s\S]*?<\/dialog>/)[0];
const local=groups.slice(groups.indexOf("function boundedName("),groups.indexOf("export function groups("))+
 groups.slice(groups.indexOf('  const dialog=$("group-picker")'),groups.indexOf("  function namedPeople()"))+
 groups.slice(groups.indexOf("  function count()"),groups.indexOf('  $("new-group").onclick='));
assert.ok(local.includes("function open(current,section)")&&local.includes("function setMode(value)")&&!local.includes("await api("));
const pureUi="data:text/javascript;base64,"+Buffer.from(source("ui.js")).toString("base64");
let browser;
before(async()=>{browser=process.env.STUDIO_STATIC_WEBKIT==="1"?await webkit.launch():await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(async()=>browser?.close());
async function setup(p){
 await p.setContent('<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+source("style.css")+'</style>'+markup);
 await p.evaluate(async({local,pureUi})=>{
  const ui=await import(pureUi),people=[
   {id:"add-lead",name:"Example Lead",role:"Reader",sector:"Example"},
   {id:"add-report",name:"Example Report",role:"Reader",sector:"Example",manager_id:"add-lead"},
   {id:"remove-lead",name:"Fiction Lead",role:"Reader",sector:"Fiction"},
   {id:"remove-report",name:"Fiction Report",role:"Reader",sector:"Fiction",manager_id:"remove-lead"}
  ],fiction={id:1,revision:1,title:"Detached draft",members:["remove-lead","remove-report"]};
  const allowed=()=>true,state=()=>({version:1,members:people});
  const names=["$","node","text","setMemberName","memberRole","projectMemberLabels","identitySuffixes","line","channelTitle","memberMatcher","trimUnicodeWhitespace","validateEmailLength"];
  const factory=Function(...names,"allowed","state","openPeople",local+
   '\nreturn {open,close,draft(){return {mode,search:search.value,caret:[search.selectionStart,search.selectionEnd],selected:[...selected],expanded:[...expanded],total:$("group-total").textContent,saveDisabled:$("group-save").disabled,active:$("group-"+mode)?.getAttribute("aria-pressed"),rows:[...$("group-people").querySelectorAll("[data-member]")].map(row=>({id:row.dataset.member,checks:[...row.querySelectorAll("input")].map(box=>[box.checked,box.disabled])}))}}}');
  window.fixture=factory(...names.map(k=>ui[k]),allowed,state,()=>{throw Error("unexpected editor");});
  window.reopen=()=>fixture.open(fiction);
  window.submits=0;
  document.addEventListener("submit",e=>{e.preventDefault();submits++;},true);
  reopen();
 },{local,pureUi});
}
async function makeDraft(p,mode){
 const id=mode==="add"?"add-lead":"remove-lead",word=mode==="add"?"Example":"Fiction";
 const input=p.locator("#group-find");
 await input.fill(word);
 const row=p.locator('[data-member="'+id+'"]');
 await row.locator("input").nth(1).check();
 await input.evaluate(e=>e.setSelectionRange(1,3));
 const before=await p.evaluate(()=>fixture.draft());
 assert.equal(before.mode,mode);assert.equal(before.search,word);
 assert.deepEqual(before.selected,[id]);assert.deepEqual(before.expanded,[id]);assert.equal(before.total,"2 people");
 assert.equal(before.active,"true");assert.equal(before.saveDisabled,false);
 assert.ok(before.rows.some(r=>r.id===id&&r.checks.every(([checked])=>checked)));
 await row.evaluate(r=>window.priorRow=r);
 return before;
}
for(const mode of ["add","remove"])for(const activation of ["keyboard","pointer"]){
 test("already pressed "+mode+" preserves local draft on "+activation,async()=>{
  const p=await browser.newPage({viewport:{width:390,height:640},offline:true,serviceWorkers:"block"}),requests=[],errors=[];
  p.on("pageerror",e=>errors.push(e.message));await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  try{
   await setup(p);
   const control=p.locator("#group-"+mode);
   if(mode==="remove")await control.press("Enter");
   const before=await makeDraft(p,mode);
   if(activation==="keyboard")await control.press("Enter");else await control.click();
   const actual=await p.evaluate(()=>fixture.draft());
   assert.deepEqual(actual,before);
   assert.deepEqual(await p.evaluate(()=>[submits,priorRow.isConnected]),[0,true]);
   const next=mode==="add"?"remove":"add";
   await p.locator("#group-"+next).press("Enter");
   const switched=await p.evaluate(()=>fixture.draft());
   assert.equal(switched.mode,next);assert.equal(switched.search,"");assert.deepEqual(switched.selected,[]);assert.deepEqual(switched.expanded,[]);assert.equal(switched.total,"0 people");assert.equal(switched.saveDisabled,true);
   await makeDraft(p,next);
   await p.locator("#group-close").press("Enter");
   await p.evaluate(()=>reopen());
   const reopened=await p.evaluate(()=>fixture.draft());
   assert.equal(reopened.mode,"add");assert.equal(reopened.search,"");assert.deepEqual(reopened.selected,[]);assert.deepEqual(reopened.expanded,[]);assert.equal(reopened.total,"0 people");assert.equal(reopened.saveDisabled,true);
   assert.deepEqual(await p.evaluate(()=>submits),0);assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);
  }finally{await p.close();}
 });
}
