// Inert fictional Work page, actual pagination/read rendering functions.
// No mounted app, records, contacts, requests, or task/decision actions.
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(portal,name),"utf8");
const ui=read("ui.js"),work=read("work.js"),app=read("app.js"),css=read("style.css");
function extract(src,name){
  const match=new RegExp("^(?:export )?function "+name+"\\(","m").exec(src);
  assert.ok(match,name);const end=src.indexOf("\n}",match.index);assert.ok(end>match.index,name);
  return src.slice(match.index,end+2).replace(/^export /,"");
}
const common=["node","showProgress","watchReaderScroll"].map(n=>extract(ui,n)).join("\n");
const helpers=["visibleWorkRead","focusWorkRead"].map(n=>extract(work,n)).join("\n");
const group=work.slice(work.indexOf("const initiativeActions=new WeakMap()"),work.indexOf("function initiative(item,")).replaceAll("export function","function");
const begin=app.indexOf('$("project-back").onclick='),end=app.indexOf("function changePage(next){",begin);
assert.ok(begin>=0&&end>begin,"actual project pager handlers");
const handlers=app.slice(begin,end);
const pagingState=app.match(/^const projectPagePending=.*;$/m)?.[0],retryState=app.match(/^let workRetryOwner=null;$/m)?.[0];
assert.ok(pagingState&&retryState,"actual pending and retry ownership state");
const paging=[pagingState,retryState,...["titleProjectPage","loadProjectPage","clearProjectRevealFocus","clearWorkRetryOwner","drawBriefing","changeProjectPage"].map(n=>extract(app,n))].join("\n");
const display=ui.match(/^export (const memberDisplayName=.*)$/m)[1];
const caption=app.match(/^function memberCaption\(.*$/m)[0];
const code=[common,display,caption,group,helpers].join("\n")+`
const $=id=>document.getElementById(id),text=(id,value)=>$(id).textContent=value;
const never=()=>{throw Error("No external or task action is allowed in a static fixture.");};
let projectPage=1,maxWork=6,version=0,projectRevealFocus,briefing=null,workProjection,returningWork;
let refreshes=0,view="activity",chatPage=1;
const refresh=()=>refreshes++,historyOpen=()=>false,head="fictional",
  coordinatorId=()=>head,roster=new Map([[head,{name:"Fictional reader"}]]),
  memberName=()=> "Fictional reader",elapsed=()=> "Just now",research={draw(){}},
  reconcileWorkContacts=()=>{},refreshWorkTimes=()=>{},decisionWait=()=>{},state={now:1700000000},openDecision=never,api=never;
function drawWork(items){
  watchWorkReader();
  $("initiatives").replaceChildren(...(items.length?items.map(item=>{
    const card=node("article","initiative",item.title);return card;
  }):[node("p","empty","Team initiatives will appear here.")]));
}
`+paging+"\n"+handlers+`
function payload(n,more=false){return {items:Array.from({length:n},(_,i)=>({id:i+1,category:"Project",title:"Fictional project "+(i+1),lead_id:head})),more_projects:more};}
return {
  start(page,n=6,more=true){projectPage=page;maxWork=6;briefing=null;drawBriefing(payload(n,more));},
  read(n,more=false){drawBriefing(payload(n,more));},
  state(){return {projectPage,refreshes,revealProjects:!!projectRevealFocus,maxWork,briefing:!!briefing};}
};
`;
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
async function fixture(t,width,pageNumber=2){
  const page=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:"block"});
  t.after(()=>page.close());const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  await page.setContent('<!DOCTYPE html><html><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'\nbody{display:block;overflow:auto}#earlier{height:650px}#later{height:1400px}#panel{max-width:720px;margin:0 auto}#initiatives .initiative{min-height:92px}</style><div id="workspace-notice" hidden></div><div id="earlier"></div><section id="panel" class="panel"><h2 id="initiatives-title">Work updates</h2><button class="quiet" id="project-back" hidden>Previous page</button><details class="trace" id="owner-wait" hidden></details><div id="work-attention" hidden><span id="work-attention-count"></span></div><div id="initiatives"></div><button class="quiet" id="show-more">Show more</button></section><div id="later"><button id="newer" type="button">Read another section</button></div></html>');
  await page.evaluate(({code,pageNumber})=>{window.fixture=new Function(code)();fixture.start(pageNumber);},{code,pageNumber});
  const sample=()=>page.evaluate(()=>{
    const bounds=id=>{const r=document.getElementById(id).getBoundingClientRect();return {top:r.top,bottom:r.bottom,full:r.height>0&&r.top>=0&&r.bottom<=innerHeight};};
    return {...fixture.state(),y:scrollY,active:document.activeElement.id||document.activeElement.tagName,
      heading:bounds("initiatives-title"),back:bounds("project-back"),more:bounds("show-more"),
      newer:bounds("newer"),title:document.getElementById("initiatives-title").textContent};
  });
  async function position(id){
    const target=page.locator("#"+id);
    await target.focus();await target.evaluate(el=>scrollBy({top:el.getBoundingClientRect().top-130,behavior:"instant"}));
    const before=await sample();assert.equal(before.active,id);assert.ok(before[id==="show-more"?"more":"back"].full,JSON.stringify(before));
    return before;
  }
  async function instrument(){
    await page.evaluate(()=>{window.reveals=[];window.revealClips=[];const native=Element.prototype.scrollIntoView;
      Element.prototype.scrollIntoView=function(...args){
        const r=this.getBoundingClientRect();
        revealClips.push({full:r.width>0&&r.height>0&&r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight});
        reveals.push({id:this.id,block:args[0]?.block});return native.apply(this,args);
      };});
  }
  async function wheel(delta){
    const before=(await sample()).y;await page.mouse.move(width/2,170);await page.mouse.wheel(0,delta);
    await page.waitForFunction(y=>Math.abs(scrollY-y)<=1,before+delta);await page.waitForTimeout(80);
  }
  return {page,sample,position,instrument,wheel,requests};
}
for(const width of [320,1180])for(const id of ["project-back","show-more"])for(const mode of ["stationary","wheel return","newer focus","newer while pending"])test("Passive empty Work page fallback "+width+" "+id+" "+mode,async t=>{
  const {page:p,sample,position,instrument,wheel,requests}=await fixture(t,width);
  const before=await position(id);
  if(mode==="wheel return"){await wheel(35);await wheel(-35);assert.equal((await sample()).y,before.y);}
  if(mode==="newer focus"){
    for(let i=0;i<(id==="project-back"?2:1);i++)await p.keyboard.press("Tab");
    assert.equal((await sample()).active,"newer");
  }
  const chosen=await sample();await instrument();
  await p.evaluate(()=>fixture.read(0,false));
  const pending=await sample();
  if(mode==="newer while pending"){await p.keyboard.press("Tab");assert.equal((await sample()).active,"newer");}
  await p.evaluate(()=>fixture.read(4,false));
  const after=await sample(),reveals=await p.evaluate(()=>reveals);
  console.log("PAGE_FALLBACK",JSON.stringify({width,id,mode,before,chosen,pending,after,reveals}));
  assert.equal(pending.projectPage,1);assert.equal(pending.refreshes,1);
  assert.equal(pending.active,mode==="newer focus"?"newer":"initiatives-title",JSON.stringify({before,chosen,pending}));
  assert.ok(!pending.revealProjects,"Automatic fallback does not arm explicit page reveal");
  assert.equal(after.projectPage,1);assert.equal(after.title,"Work updates");
  assert.equal(after.active,mode.startsWith("newer")?"newer":"initiatives-title");
  if(mode==="stationary")assert.ok(after.heading.full,JSON.stringify(after));
  if(mode==="wheel return"||mode==="newer focus")assert.deepEqual(reveals,[]);
  else assert.ok(reveals.length<=1&&reveals.every(r=>r.id==="initiatives-title"&&r.block==="nearest"),JSON.stringify(reveals));
  assert.deepEqual(requests,[]);
});
for(const width of [320,1180])for(const mode of ["ordinary retirement","wheel return","newer focus","still more"])test("Passive Work pager ordinary redraw "+width+" "+mode,async t=>{
  const {page:p,sample,position,instrument,wheel,requests}=await fixture(t,width);
  const before=await position("show-more");
  if(mode==="wheel return"){await wheel(35);await wheel(-35);assert.equal((await sample()).y,before.y);}
  if(mode==="newer focus"){await p.keyboard.press("Tab");assert.equal((await sample()).active,"newer");}
  await instrument();await p.evaluate(mode=>fixture.read(mode==="still more"?7:4,mode==="still more"),mode);
  const after=await sample(),reveals=await p.evaluate(()=>reveals);
  assert.equal(after.refreshes,0);assert.equal(after.projectPage,2);
  assert.equal(after.active,mode==="newer focus"?"newer":mode==="still more"?"show-more":"initiatives-title",JSON.stringify(after));
  if(mode==="ordinary retirement")assert.ok(after.heading.full);
  else assert.deepEqual(reveals,[]);
  assert.deepEqual(requests,[]);
});
for(const width of [320,1180])for(const mode of ["previous","next","explicit empty"])test("Explicit inert Work page navigation "+width+" "+mode,async t=>{
  const {page:p,sample,position,instrument,requests}=await fixture(t,width,mode==="explicit empty"?1:2);
  await position(mode==="previous"?"project-back":"show-more");await instrument();
  await p.keyboard.press("Enter");let pending=await sample();
  // Current keyboard paging may reveal the exact retiring pager's neutral
  // heading before the read. Only a clipped heading can require that handoff.
  const handoff=await p.evaluate(()=>({reveals:[...reveals],clips:[...revealClips]}));
  assert.equal(pending.active,"initiatives-title");
  assert.ok(handoff.reveals.length<=1&&handoff.reveals.every((r,i)=>
    r.id==="initiatives-title"&&r.block==="nearest"&&!handoff.clips[i].full),JSON.stringify(handoff));
  assert.equal(pending.refreshes,1);assert.ok(pending.revealProjects);
  assert.equal(pending.projectPage,mode==="previous"?1:mode==="next"?3:2);
  if(mode==="explicit empty"){
    await p.evaluate(()=>fixture.read(0,false));pending=await sample();
    assert.equal(pending.projectPage,1);assert.equal(pending.refreshes,2);assert.ok(pending.revealProjects);
  }
  await p.evaluate(()=>fixture.read(4,false));
  const after=await sample(),reveals=await p.evaluate(()=>reveals);
  assert.equal(after.projectPage,mode==="next"?3:1);assert.equal(after.revealProjects,false);
  assert.deepEqual(reveals,[...handoff.reveals,{id:"initiatives-title",block:"start"}]);
  assert.ok(after.heading.full,JSON.stringify(after));assert.deepEqual(requests,[]);
});
