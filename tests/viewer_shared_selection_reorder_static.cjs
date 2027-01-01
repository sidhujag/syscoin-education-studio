// Detached actual ordinary viewer Shared Activity and projects/cases display.
// Fictional accepted current rows only, pure timestamp/order refresh, no actual action,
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
for(const [width,height,scale,dir,forcedColors] of [[320,760,1,"ltr","active"],[1180,760,1,"rtl","none"]])for(const backward of [false,true])for(const mode of ["moved title","cross-row changed order","unmoved title","equal projection","changed status caption","external passage","newer external passage"])test("Viewer Shared selected passage reorder "+[width,dir,backward?"backward":"forward",mode].join(" "),async t=>{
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
   draw();return {tick(){state.now+=2;draw();},reorder(mode){const anchor=sharedReaderFocus(null);if(mode==="changed status caption")cases[0].status="checked";else if(mode!=="equal projection")cases[0].updated_at=state.now-1;const sharedSettle=typeof settleSharedReading==="function",repairs=sharedSettle?new Map():[];const changed=viewerSharedRows("jobs",jobs(),"No shared projects or cases yet.",repairs);if(sharedSettle)settleSharedReading(repairs);if(anchor&&changed)restoreSharedReaderFocus(anchor);repairs.forEach(repair=>repair?.());return {anchor:!!anchor,reveal:anchor?.reveal,changed};},expected(){return [...events,...jobs()].map(([key,p,title,at])=>({key,title,member:sharedRowMember(key,p),age:elapsed(at),button:!!p}));}};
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
   const jobs=document.querySelector("#jobs"),project=jobs.querySelector('[data-shared-row="project:5"]'),caseRow=jobs.querySelector('[data-shared-row="case:5"]');
   const projectText=project.querySelector("strong").firstChild,caseText=caseRow.querySelector("strong").firstChild;
   const external=mode==="external passage",changed=mode==="changed status caption",localCase=["moved title","equal projection","newer external passage","changed status caption"].includes(mode);
   const outside=document.querySelector("#outside-reading").firstChild;
   const start=external?outside:localCase?caseText:projectText,end=external?outside:mode==="unmoved title"?projectText:caseText;
   const a=changed?caseText.data.lastIndexOf("checking"):2,b=changed?caseText.length:mode==="cross-row changed order"?Math.min(7,end.length):Math.min(9,end.length),s=document.getSelection();
   if(backward)s.setBaseAndExtent(end,b,start,a);else s.setBaseAndExtent(start,a,end,b);
   const r=s.getRangeAt(0),positive=[],walker=document.createTreeWalker(external?document.querySelector("#outside-reading"):jobs,NodeFilter.SHOW_TEXT);
   for(let n=walker.nextNode();n;n=walker.nextNode())if(r.intersectsNode(n)){const x=r.startContainer===n?r.startOffset:0,y=r.endContainer===n?r.endOffset:n.length;if(y>x)positive.push([n.parentElement.closest("[data-shared-row]")?.dataset.sharedRow||"outside",n.data.slice(x,y)])}
   const first=new Range();first.setStart(start,a);first.setEnd(start,a+1);const g=first.getBoundingClientRect(),hit=start.parentElement.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2));
   window.heldSelection={outside,project,caseRow,projectText,caseText,start,end,a,b,anchor:s.anchorNode,focus:s.focusNode,ao:s.anchorOffset,fo:s.focusOffset,copy:s.toString(),active:document.activeElement};
   return {copy:s.toString(),range:r.toString(),positive,exact:s.anchorNode===(backward?end:start)&&s.focusNode===(backward?start:end)&&s.anchorOffset===(backward?b:a)&&s.focusOffset===(backward?a:b),hit,focus:document.activeElement===caseRow,collapsed:s.isCollapsed,order:[...jobs.children].map(e=>e.dataset.sharedRow),direction:s.direction};
 },{mode,backward});
 assert.ok(prior.exact&&prior.focus&&!prior.collapsed&&prior.copy&&prior.positive.length,JSON.stringify(prior));
 // No need for every cross-row glyph to fit all at once, but native copy must
 // be exact before the passive timestamp change and row order is current.
 assert.deepEqual(prior.order,["project:5","case:5"]);
 assert.deepEqual([...new Set(prior.positive.map(x=>x[0]))],mode==="cross-row changed order"?["project:5","case:5"]:[mode==="external passage"?"outside":mode==="unmoved title"?"project:5":"case:5"]);
 if(mode==="changed status caption")assert.equal(prior.copy,"checking");
 const after=await p.evaluate(mode=>{
  const h=heldSelection;
  let injected=false;
  if(mode==="newer external passage"){
   document.addEventListener("focusin",e=>{
    if(e.target===h.caseRow){const s=document.getSelection();s.setBaseAndExtent(h.outside,2,h.outside,9);injected=true;}
   },{once:true});
  }
  const nativeGetSelection=document.getSelection;let selectionReads=0,result;
  document.getSelection=function(){selectionReads++;return nativeGetSelection.call(this);};
  try{result=controller.reorder(mode);}finally{document.getSelection=nativeGetSelection;}
  const jobs=document.querySelector("#jobs"),s=document.getSelection(),current=[...jobs.children];
  const describe=n=>({row:n?.parentElement?.closest("[data-shared-row]")?.dataset.sharedRow||null,text:n?.nodeType===Node.TEXT_NODE?n.data:null,node:n?.nodeName||null});
  return {result,selectionReads,focus:document.activeElement===h.active,focusKey:document.activeElement.dataset.sharedRow||null,injected,newerExact:s.anchorNode===h.outside&&s.focusNode===h.outside&&s.anchorOffset===2&&s.focusOffset===9&&s.toString()===h.outside.data.slice(2,9),order:current.map(e=>e.dataset.sharedRow),sameRows:current.includes(h.caseRow)&&current.includes(h.project),sameText:h.caseRow.querySelector("strong").firstChild===h.caseText&&h.project.querySelector("strong").firstChild===h.projectText,replaced:!h.caseRow.isConnected&&current.some(r=>r.dataset.sharedRow==="case:5"&&r!==h.caseRow),copy:s.toString(),collapsed:s.isCollapsed,rangeCount:s.rangeCount,direction:s.direction,anchor:describe(s.anchorNode),focusNode:describe(s.focusNode),anchorOffset:s.anchorOffset,focusOffset:s.focusOffset,exact:s.anchorNode===h.anchor&&s.focusNode===h.focus&&s.anchorOffset===h.ao&&s.focusOffset===h.fo,expected:controller.expected()};
 },mode);
 console.log("PASS646_SHARED_SELECTION",JSON.stringify({width,dir,backward,mode,prior,after}));
 assert.ok(after.result.anchor);
 if(mode==="changed status caption")assert.ok(after.result.changed&&after.replaced&&after.focusKey==="case:5"&&!after.sameRows,JSON.stringify(after));
 else assert.ok(after.focus&&after.sameRows&&after.sameText,JSON.stringify(after));
 assert.equal(after.result.changed,mode!=="equal projection");if(mode==="equal projection")assert.equal(after.selectionReads,0,"Equal display must not sample native selection");
 assert.deepEqual(after.order,["equal projection","changed status caption"].includes(mode)?["project:5","case:5"]:["case:5","project:5"]);assert.deepEqual(await snapshot(),after.expected);
 assert.deepEqual(requests,[]);assert.deepEqual(await p.evaluate(()=>actions),[]);
 if(["cross-row changed order","changed status caption"].includes(mode))assert.ok(after.collapsed&&!after.copy,"Changed copied passage must clear rather than retain/reverse it");
 else if(mode==="newer external passage")assert.ok(after.injected&&after.newerExact&&!after.collapsed,"Current newer external selection survives actual focus handoff");
 else assert.ok(after.exact&&!after.collapsed&&after.copy===prior.copy&&after.direction===prior.direction,"Unchanged exact title Text endpoints and direction must remain selected");
});
