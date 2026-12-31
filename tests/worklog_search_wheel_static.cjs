// Detached native search-focus regression, fictional reader and inert delayed result only.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{chromium,webkit}=require("playwright-core"),{before,after,test}=require("node:test");
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";
const src=fs.readFileSync(path.join(__dirname,"../portal/worklog.js"),"utf8");
const ui=fs.readFileSync(path.join(__dirname,"../portal/ui.js"),"utf8");
const index=fs.readFileSync(path.join(__dirname,"../portal/index.html"),"utf8"),style=fs.readFileSync(path.join(__dirname,"../portal/style.css"),"utf8");
const team=index.match(/<dialog id="team-task"[\s\S]*?<\/dialog>/)[0], embedded=index.match(/<details class="learn learn-item" id="task-directory"[\s\S]*?<\/details>/)[0].replace(" hidden>"," open>");
function section(start,end){
 const i=src.indexOf(start),j=src.indexOf(end,i+1);
 assert.ok(i>=0&&j>i,"Missing Work search source between "+start+" and "+end);
 return src.slice(i,j);
}
const formSource=[
 section('  const searchBar=node("form","task-search")',"  searchBar.onsubmit="),
 section("  const currentSearch=","  // Keep the one list search field"),
 section("  function readingBounds(","  function readingFocus("),
 section("  function revealControl(","  // A visual reading position")
].join("\n");
let browser;
before(async()=>{browser=useWebKit?await webkit.launch():await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(async()=>{await browser?.close();});
async function evidence(location,mode){
const p=await browser.newPage({viewport:{width:320,height:180},offline:true,serviceWorkers:"block",reducedMotion:"reduce"}),requests=[],errors=[];
p.on("pageerror",e=>errors.push(e.message));await p.route("**/*",route=>{requests.push(route.request().url());return route.abort()});
try{
 await p.setContent('<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+style+'</style>'+(location==="team"?team:'<main><section class="panel" id="work-tools"><div class="row"><h2>Tasks &amp; updates</h2></div>'+embedded+'</section></main>'));
 await p.evaluate(async ({location,ui,formSource})=>{
  // Use the same UI module as Work, including its reader geometry dependencies.
  const url=URL.createObjectURL(new Blob([ui],{type:"text/javascript"}));
  const {node,searchResultFocus,readerBounds,fullyInReader,trimUnicodeWhitespace}=await import(url);
  URL.revokeObjectURL(url);
  const embedded=location==="embedded",root=document.querySelector(embedded?"#directory-work":"#team-task-work"),dialog=root.closest("dialog");
  if(dialog)dialog.showModal();
  const scroller=embedded?document.scrollingElement:root,current=()=>root.isConnected&&(!dialog||dialog.open);
  const request={},page={search:"fiction"},linking=false;
  let busy=true,parkedStatus;
  const code=formSource+"\nroot.append(searchBar); searchBar.onsubmit=e=>{e.preventDefault();window.submits++}; window.finish=search=>{page.search=search;busy=false;const b=node('div','task-page');b.innerHTML='<div class=task-nav><strong>All tasks</strong><button type=button class=task-action>Refresh</button></div><div class=task-cards><button type=button class=task-card><div class=task-byline><span>Task #1</span></div><strong>Fictional example title</strong><div class=task-byline><span class=task-state>Example</span><span class=task-team>Example reader</span></div></button></div>';for(const child of [...root.children])if(child!==searchBar)child.remove();root.append(b);resultFocus.loaded(request)}; taskQuery";
  window.submits=0;
  const field=eval(code);
  root.append(node("p","task-caption","Still loading…"));
  const nodes=[...document.querySelectorAll("body *")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
  nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*3+"px","important"));
  field.value="fiction";field.focus();field.setSelectionRange(3,3);
  const port=scroller, target=embedded?document:dialog;
  port.scrollTop=0;if(dialog)dialog.scrollTop=0;
  window.events=[];
  const scrollTarget=embedded?document:port;
  const gate=window.wheelGate={supported:"onscrollend" in scrollTarget,wheel:null,ended:null,edge:null};
  target.addEventListener("wheel",e=>{
    events.push(e.isTrusted);
    if(e.isTrusted){gate.wheel=e.timeStamp;gate.ended=null;gate.edge=null;}
  },{capture:true,passive:true});
  // Observe the fresh native end at the saturated reader edge. A nested
  // dialog can scroll too, so retain both physical offsets in the sample.
  const key=()=>{const s=sample();return [s.top,s.outer,s.limit].join(":");};
  scrollTarget.addEventListener("scrollend",e=>{
    if(e.isTrusted&&e.target===scrollTarget&&gate.wheel!==null&&e.timeStamp>=gate.wheel&&sample().top>=sample().limit-1)
      gate.ended=key();
  },{passive:true});
  dialog?.addEventListener("scrollend",e=>{
    if(e.isTrusted&&e.target===dialog&&gate.ended!==null&&e.timeStamp>=gate.wheel&&sample().top>=sample().limit-1)
      gate.ended=key();
  },{passive:true});
  window.sample=()=>{const r=(embedded?root:port).getBoundingClientRect();return{focus:document.activeElement===field?"field":document.activeElement?.classList.contains("task-card")?"result":"other",top:port.scrollTop,limit:port.scrollHeight-port.clientHeight,outer:dialog?.scrollTop||0,x:Math.min(innerWidth-8,Math.max(8,(r.left+r.right)/2)),y:Math.max(8,Math.min(innerHeight-8,r.bottom-8)),value:field.value,caret:[field.selectionStart,field.selectionEnd],events:[...events],submits}};
 },{location,ui,formSource});
 if(mode!=="baseline")await p.keyboard.press("ArrowDown");
 const start=await p.evaluate(()=>sample());
  if(["baseline","wheel","renew"].includes(mode)){
  await p.mouse.move(start.x,start.y);await p.mouse.wheel(0,1000);
  await p.waitForFunction(()=>{
    const s=sample(),now=performance.now(),gate=wheelGate,key=[s.top,s.outer,s.limit].join(":");
    // Old engines without scrollend: wait for stable rendered frames,
    // restarting the interval whenever either physical offset changes.
    if(gate.edge?.key!==key)gate.edge={key,since:now};
    return gate.wheel!==null&&s.top>=s.limit-1&&s.limit>0&&
      (gate.supported?gate.ended===key:now-gate.edge.since>=120);
  },{},{timeout:5000});
 }else if(mode==="synthetic")await p.evaluate(()=>document.querySelector(".task-caption").dispatchEvent(new WheelEvent("wheel",{bubbles:true,deltaY:1000})));
 const pending=await p.evaluate(()=>({...sample(),settled:wheelGate.supported?"scrollend":"stable frames",endKey:wheelGate.ended}));
 assert.equal(pending.focus,"field");assert.equal(pending.value,"fiction");assert.deepEqual(pending.caret,[3,3]);
 if(["baseline","wheel","renew"].includes(mode)){assert.ok(pending.top>start.top);assert.ok(pending.top>=pending.limit-1);assert.deepEqual(pending.events,[true]);}
 if(mode==="synthetic")assert.deepEqual(pending.events,[false]);
 if(mode==="renew")await p.keyboard.press("ArrowDown");
 await p.evaluate(search=>finish(search),mode==="changed"?"another request":"fiction");await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const end=await p.evaluate(()=>sample());
 console.log(JSON.stringify({location,mode,start,pending,end}));
 assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);assert.equal(end.submits,0);assert.equal(end.value,"fiction");assert.deepEqual(end.caret,[3,3]);return {pending,end};
 }finally{await p.close();}
}
for(const location of ["embedded","team"]){
 test("trusted wheel supersedes delayed Down in "+location,async()=>{const baseline=await evidence(location,"baseline"),wheel=await evidence(location,"wheel");assert.equal(baseline.end.focus,"field");assert.equal(wheel.end.focus,"field");assert.deepEqual([wheel.pending.top,wheel.pending.outer],[baseline.pending.top,baseline.pending.outer]);assert.deepEqual([wheel.end.top,wheel.end.outer],[baseline.end.top,baseline.end.outer]);});
 test("results for a different search cannot take focus in "+location,async()=>assert.equal((await evidence(location,"changed")).end.focus,"field"));
 for(const mode of ["normal","synthetic","renew"])test("current explicit Down still follows result in "+location+" "+mode,async()=>assert.equal((await evidence(location,mode)).end.focus,"result"));
}

