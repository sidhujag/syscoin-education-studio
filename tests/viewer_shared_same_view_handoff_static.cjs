// Detached actual ordinary viewer Shared Activity and projects/cases display.
// Same-view peer-list selection, actual focus handoff and explicit inert synchronous-clear model. No actual action,
// member detail, network, app startup or private read.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test,before,after}=require("node:test"),{chromium}=require("playwright-core");
const read=n=>fs.readFileSync(path.resolve(__dirname,"../portal",n),"utf8"),app=read("app.js"),html=read("index.html"),css=read("style.css")+"\n"+read("portraits.css");
const take=(s,x,y)=>{const a=s.indexOf(x),b=s.indexOf(y,a+x.length);assert.ok(a>=0&&b>a,x);return s.slice(a,b)};
const rowsCode=take(app,"function sharedRowMember(key,p){","function sharedRows(")+
 (app.includes("function readingPassageGuard(")?take(app,"function readingPassageGuard(","function drawBriefing("):"");
const focusHelpers=take(app,"function sharedViewerVisible(","function sharingLauncher(")+take(app,"function sharedReaderFocus(","function renderWorkingCount(");
const contact=take(app,"const rosterContact=","const coordinatorId=");
const elapsed=take(app,"function elapsed(t){","function avatar(p){");
const avatar=take(app,"function avatar(p){","function lastActivity(");
const paintPortrait=take(read("portraits.js"),"export function paintPortrait(","// Describe the portraits").replace("export ","");
const shared=html.slice(html.indexOf('<div class="columns" id="shared-activity">'),html.indexOf('</section>\n<section id="settings"'));
assert.ok(shared.includes('id="timeline"')&&shared.includes('id="jobs"'));
const url=s=>"data:text/javascript;base64,"+Buffer.from(s).toString("base64");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,height,scale,dir,forcedColors] of [[320,760,1,"ltr","active"],[1180,760,1,"rtl","none"]])for(const backward of [false,true])for(const mode of ["native move","model move","model replace","model changed age","equal projection","model external","model newer timeline","model newer external"])test("Viewer Shared other-list passage handoff "+[width,dir,backward?"backward":"forward",mode].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},hasTouch:true,forcedColors,colorScheme:"dark",reducedMotion:"reduce",offline:true,serviceWorkers:"block"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><div id="workspace"><section id="activity">'+shared+'</section></div></main></html>');
 const expected=await p.evaluate(async({rowsCode,contact,elapsed,avatar,paintPortrait,focusHelpers,uiURL,portraitURL,dir,scale})=>{
  const ui=await import(uiURL),portrait=await import(portraitURL);
  const members=[{id:"ana",name:"Ana Cruz",role:"Reader",sector:"studio"},{id:"kai",name:"Kai Lee",role:"Coordinator",sector:"studio"}],now=1800000000;
  // Existing lawful snapshot shapes: positive current activity ids with
  // known members, projects and cases have separate numeric ids, explicit
  // unassigned lead, actual accepted in_review/checking states.
  const activity=[{id:122,member_id:"kai",kind:"progress",at:now-59},{id:121,member_id:"ana",kind:"work",at:now-3599}];
  const projects=[{id:5,lead_id:"kai",title:dir==="rtl"?"Design review":"مراجعة التصميم",status:"in_review",updated_at:now-120}];
  const cases=[{id:5,lead_id:"ana",title:dir==="rtl"?"Shared evidence":"أدلة مشتركة",status:"checking",updated_at:now-86399}];
  window.actions=[];const forbidden=()=>{actions.push("callback");throw Error("No action allowed")};
  const controller=Function("ui","portrait","members","activity","projects","cases","now","forbidden",`
   const {node,setMemberName,memberIdentity,avatarInitials,avatarHue,memberDisambiguators}=ui,{portraitStyle}=portrait;
   const $=id=>document.getElementById(id),roster=new Map(members.map(p=>[p.id,p])),rosterLabels=memberDisambiguators(members),state={now},inspect=forbidden;
   const labels={progress:"Reported progress",work:"Added work"};
   ${contact}
   ${elapsed}
   ${avatar}
   ${paintPortrait}
   ${rowsCode}
   const view="activity",owner=()=>false;
   ${focusHelpers}
   const events=activity.map(e=>["event:"+e.id,roster.get(e.member_id),labels[e.kind],e.at]);
   const jobs=()=>[...projects.map(j=>["project",j]),...cases.map(j=>["case",j])].sort((a,b)=>b[1].updated_at-a[1].updated_at).map(([kind,j])=>[kind+":"+j.id,roster.get(j.lead_id),j.title+" · "+j.status.replaceAll("_"," "),j.updated_at]);
   function draw(){viewerSharedRows("timeline",events,"Shared updates will appear here as the team works.");viewerSharedRows("jobs",jobs(),"No shared projects or cases yet.");}
   draw();return {reorder(mode){
    const anchor=sharedReaderFocus(null);
    if(mode==="model replace")cases[0].status="checked";
    else if(mode!=="equal projection")cases[0].updated_at=state.now-1;
    if(mode==="model changed age")state.now+=2;
    const sharedSettle=typeof settleSharedReading==="function",repairs=sharedSettle?new Map():[];
    const timeline=viewerSharedRows("timeline",events,"Empty",repairs);
    const changed=viewerSharedRows("jobs",jobs(),"No shared projects or cases yet.",repairs);
    if(sharedSettle)settleSharedReading(repairs);
    if(anchor&&(timeline||changed))restoreSharedReaderFocus(anchor);
    repairs.forEach(repair=>repair?.());return {anchor:!!anchor,reveal:anchor?.reveal,changed,timeline};
   },expected(){return [...events,...jobs()].map(([key,p,title,at])=>({key,title,member:sharedRowMember(key,p),age:elapsed(at),button:!!p}));}};
  `)(ui,portrait,members,activity,projects,cases,now,forbidden);
  window.controller=controller;const outside=document.createElement("p");outside.id="outside-reading";outside.textContent="Separate fictional reading passage";document.body.append(outside);const detail=document.createElement("dialog");detail.id="detail";document.body.append(detail);window.saved=[...document.querySelectorAll("[data-shared-row]")].map(e=>({row:e,age:e.lastElementChild.firstChild}));
  const all=[...document.querySelectorAll("#workspace,#workspace *")].filter(e=>e instanceof HTMLElement),sizes=all.map(e=>parseFloat(getComputedStyle(e).fontSize));if(scale!==1)all.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  window.wheelEvidence=[];document.addEventListener("click",e=>{actions.push(e.target.tagName);e.preventDefault();e.stopImmediatePropagation();},true);
  document.addEventListener("wheel",e=>wheelEvidence.push({type:"wheel",trusted:e.isTrusted,delta:e.deltaY,target:e.target.tagName}),{passive:true,capture:true});document.addEventListener("scroll",e=>wheelEvidence.push({type:"scroll",trusted:e.isTrusted,y:scrollY}),{passive:true,capture:true});
  return controller.expected();
 },{rowsCode,contact,elapsed,avatar,paintPortrait,focusHelpers,uiURL:url(read("ui.js")),portraitURL:url(read("portrait-image.js")),dir,scale});
 const snapshot=()=>p.evaluate(()=>[...document.querySelectorAll("[data-shared-row]")].map(e=>({key:e.dataset.sharedRow,title:e.querySelector(".copy strong").textContent,member:e.querySelector(".copy small").textContent,age:e.lastElementChild.textContent,button:e.matches("button")})));
 assert.deepEqual(await snapshot(),expected);assert.deepEqual(expected.map(x=>x.key),["event:122","event:121","project:5","case:5"]);assert.deepEqual(expected.map(x=>x.age),["Just now","59m ago","2m ago","23h ago"]);
 const target=p.locator('[data-shared-row="case:5"]'),previous=p.locator('[data-shared-row="project:5"]');
 await previous.focus();await p.keyboard.press("Tab");assert.ok(await target.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 const prior=await p.evaluate(({mode,backward})=>{
  const timeline=document.querySelector("#timeline"),first=timeline.querySelector('[data-shared-row="event:122"]'),second=timeline.querySelector('[data-shared-row="event:121"]'),jobs=document.querySelector("#jobs"),project=jobs.querySelector('[data-shared-row="project:5"]'),caseRow=jobs.querySelector('[data-shared-row="case:5"]');
  const title=first.querySelector("strong").firstChild,newer=second.querySelector("strong").firstChild,age=first.lastElementChild.firstChild,outside=document.querySelector("#outside-reading").firstChild;
  const n=mode==="model external"?outside:mode==="model changed age"?age:title,a=mode==="model changed age"?0:2,b=mode==="model changed age"?n.length:9,s=document.getSelection();
  if(backward)s.setBaseAndExtent(n,b,n,a);else s.setBaseAndExtent(n,a,n,b);
  window.heldPeer={project,caseRow,first,second,title,newer,age,outside,n,a,b,anchor:s.anchorNode,focus:s.focusNode,ao:s.anchorOffset,fo:s.focusOffset,copy:s.toString(),active:document.activeElement};
  const r=s.getRangeAt(0),glyph=new Range();glyph.setStart(n,a);glyph.setEnd(n,a+1);const g=glyph.getBoundingClientRect(),hit=n.parentElement.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2));
  return {copy:s.toString(),range:r.toString(),direction:s.direction,exact:s.anchorNode===n&&s.focusNode===n&&s.anchorOffset===(backward?b:a)&&s.focusOffset===(backward?a:b),collapsed:s.isCollapsed,focus:document.activeElement===caseRow,hit,order:[...jobs.children].map(e=>e.dataset.sharedRow),age:age.data};
 },{mode,backward});
 assert.ok(prior.exact&&prior.focus&&!prior.collapsed&&prior.copy&&prior.copy===prior.range,JSON.stringify(prior));assert.deepEqual(prior.order,["project:5","case:5"]);if(mode==="model changed age")assert.equal(prior.copy,"Just now");
 const after=await p.evaluate(mode=>{
  const h=heldPeer,s=document.getSelection(),timeline=document.querySelector("#timeline");
  let modeled=0,nativeBefore=null;
  // The actual browser focus event owns this explicit model. No event is
  // synthesized, no clear happens before the native focused row moves.
  if(mode.startsWith("model"))document.addEventListener("focusin",e=>{
   if(e.target.dataset.sharedRow!=="case:5")return;
   modeled++;nativeBefore={copy:s.toString(),collapsed:s.isCollapsed,focusKey:e.target.dataset.sharedRow};
   s.removeAllRanges();
   if(mode==="model newer timeline")s.setBaseAndExtent(h.newer,1,h.newer,8);
   if(mode==="model newer external")s.setBaseAndExtent(h.outside,2,h.outside,9);
  },{once:true});
  const nativeGetSelection=document.getSelection;let selectionReads=0,result;
  document.getSelection=function(){selectionReads++;return nativeGetSelection.call(this);};
  try{result=controller.reorder(mode);}finally{document.getSelection=nativeGetSelection;}
  const jobs=document.querySelector("#jobs"),current=[...jobs.children],focus=document.activeElement;
  return {result,modeled,nativeBefore,selectionReads,focusKey:focus.dataset.sharedRow||null,focusSame:focus===h.caseRow,
   sameTimeline:timeline.children[0]===h.first&&timeline.children[1]===h.second,sameTitle:h.first.querySelector("strong").firstChild===h.title,sameAge:h.first.lastElementChild.firstChild===h.age,age:h.age.data,
   sameJobs:current.includes(h.caseRow)&&current.includes(h.project),replaced:!h.caseRow.isConnected&&current.some(e=>e.dataset.sharedRow==="case:5"),order:current.map(e=>e.dataset.sharedRow),
   copy:s.toString(),collapsed:s.isCollapsed,rangeCount:s.rangeCount,direction:s.direction,exact:s.anchorNode===h.anchor&&s.focusNode===h.focus&&s.anchorOffset===h.ao&&s.focusOffset===h.fo,
   newerTimeline:s.anchorNode===h.newer&&s.focusNode===h.newer&&s.anchorOffset===1&&s.focusOffset===8&&s.toString()===h.newer.data.slice(1,8),newerExternal:s.anchorNode===h.outside&&s.focusNode===h.outside&&s.anchorOffset===2&&s.focusOffset===9&&s.toString()===h.outside.data.slice(2,9),expected:controller.expected()};
 },mode);
 console.log("PASS646_PEER_SELECTION",JSON.stringify({width,dir,backward,mode,prior,after}));
 assert.ok(after.result.anchor&&after.focusKey==="case:5"&&after.sameTimeline&&after.sameTitle&&after.sameAge,JSON.stringify(after));
 assert.equal(after.result.changed,mode!=="equal projection");assert.equal(after.result.timeline,mode==="model changed age");
 assert.deepEqual(after.order,["equal projection","model replace"].includes(mode)?["project:5","case:5"]:["case:5","project:5"]);
 if(mode==="model replace")assert.ok(after.replaced&&!after.focusSame);else assert.ok(after.sameJobs&&after.focusSame);
 assert.deepEqual(await snapshot(),after.expected);assert.deepEqual(requests,[]);assert.deepEqual(await p.evaluate(()=>actions),[]);
 if(mode.startsWith("model"))assert.equal(after.modeled,1,"Explicit synchronous clear must run on actual native focus handoff");else assert.equal(after.modeled,0);
 if(mode==="equal projection")assert.equal(after.selectionReads,0,"No equal-poll selection sampling");
 if(mode==="model changed age"){assert.equal(after.age,"1m ago");assert.ok(after.collapsed&&!after.copy,"Changed actual age contribution must retire");}
 else if(mode==="model external")assert.ok(after.collapsed&&!after.copy,"Outside selection is not globally restored by local Work guard");
 else if(mode==="model newer timeline")assert.ok(after.newerTimeline&&!after.collapsed,"Newer Timeline selection wins");
 else if(mode==="model newer external")assert.ok(after.newerExternal&&!after.collapsed,"Newer outside selection wins");
 else assert.ok(after.exact&&!after.collapsed&&after.copy===prior.copy&&after.direction===prior.direction,"Exact unchanged Timeline Text passage and direction retained or restored");
});
