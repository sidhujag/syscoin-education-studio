// Actual detached Chromium directory subtree; no application startup,
// conversation read, external requests, navigation, or stored action invoked.
const {test,before,after}=require("node:test"),a=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core");
const read=name=>fs.readFileSync(path.join(__dirname,"../portal",name),"utf8"),source=read("participants.js");
const take=(s,x,y)=>{const i=s.indexOf(x),j=s.indexOf(y,i+x.length);a.ok(i>=0&&j>i,x);return s.slice(i,j)};
const defs=[
 take(source,"function button(cls,label,click,glyph){","function control("),
 take(source,"function face(name,id,portrait){","function status()"),
 take(source,"function updateRows(feed,rows){","// One signed-in participant."),
 take(source,"  function memberLabels(","  const workerNames="),
 take(source,"  function memberButton(person,names=directoryNames){","  function taskPager("),
 take(source,"  function directory(){","  input.oninput="),
 source.match(/^  input\.oninput=.*;$/m)[0],
 take(read("portraits.js"),"export function paintPortrait(","// Describe the portraits").replace("export ",""),
].join("\n");
const url=s=>"data:text/javascript;base64,"+Buffer.from(s).toString("base64");
const css=read("style.css")+"\n"+read("participants.css");
let browser;before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});after(()=>browser?.close());
async function setup(t,width,height){
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"}),requests=[],errors=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});p.on("pageerror",e=>errors.push(e.message));
 t.after(async()=>{await p.close();a.deepEqual(requests,[]);a.deepEqual(errors,[]);});
 await p.setContent('<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1"><style>'+css+'</style><main class="shell"><section id="participant-home"><div class="ph-space"><aside class="ph-sidebar" aria-label="Workspace"><div class="ph-identity"></div><label class="ph-search"><input type="search" placeholder="Search workspace" aria-label="Search workspace: channels, members and tasks"></label><div class="sr ph-directory-status" role="status" aria-atomic="true"></div><div class="ph-list"></div></aside></div></section></main>');
 await p.evaluate(async({defs,uiURL,portraitURL})=>{
   const ui=await import(uiURL),portrait=await import(portraitURL);
   const input=document.querySelector("input"),list=document.querySelector(".ph-list"),directoryStatus=document.querySelector(".ph-directory-status"),main={id:1,type:"chat"};
   // Existing participants.cjs ordinary fixture 40 positive exact channel IDs,
   // two original members, producer latest/id descending. Empty task page
   // keeps this focused on channel/member navigation only.
   const channels=[{id:1,title:"Release planning",latest:42,revision:2,updated_at:1800000042},{id:2,title:"Design",latest:0,revision:7,updated_at:0},...Array.from({length:38},(_,i)=>({id:i+3,title:"Project "+(i+3),revision:1,latest:0}))];
   channels.sort((a,b)=>b.latest-a.latest||b.id-a.id);
   const overview={name:"Marie Weber",id:"human-"+"1".repeat(32),members:[{id:"ana",name:"Ana Cruz",role:"Product engineer"},{id:"kai",name:"Kai Lee",role:"Coordinator"}],channels,tasks:[]};
   window.actions=0;
   const forbidden=()=>{window.actions++;throw Error("No action permitted in detached directory");};
   const build=Function("ui","portrait","overview","main","input","list","directoryStatus","forbidden",`
      const {channelPrefix,channelDisambiguators,memberMatcher,memberDiscoveryText,trimUnicodeWhitespace,memberDisplayName,setMemberName,avatarInitials,avatarHue,node,button:baseButton,line,statusText,identitySuffixes,authoredDisplayName,taskLabel:taskState,watchReaderScroll,elementPlacement,fullyInReader:fullyVisible,readerBounds:visibleBounds}=ui;
      const {portraitStyle}=portrait;let channelLabels=new Map(),directoryVersion,directoryNames=new Map(),directoryNameFields,taskMarks=new Map();const pages=[],owner={id:"owner",name:"Owner"};
      const directoryMemberMarks=new WeakMap(),directoryChannelMarks=new WeakMap(),directoryTaskMarks=new WeakMap(),noListedMembers="No listed members";
      const workerNames=task=>task.workers.map(id=>directoryNames.get(id)?.label),choose=forbidden,chat=forbidden,inspect=forbidden,info=forbidden,icon=forbidden;
      // Profile header and task paging are intentionally outside this
      // isolated directory fixture; the actual row reconciliation is intact.
      function myProfile(){}
      ${defs}
      const directoryReader=watchDirectoryReader(list);
      return {draw(){refreshDirectoryNames();channelLabels=channelDisambiguators(overview.channels);directory();},close(){directoryReader.close();}};
   `);
   const controller=build(ui,portrait,overview,main,input,list,directoryStatus,forbidden);
   window.directoryFixture={draw:controller.draw,close:controller.close,overview,main};
   input.value="e";controller.draw();
   window.channelRows=()=>[...list.querySelectorAll('[data-anchor^="channel:"]')];
   window.saved=new Map(channelRows().map(e=>[e.dataset.anchor,e]));window.created=[];
   const original=document.createElement;window.restoreCreate=()=>document.createElement=original;
   document.createElement=function(tag,...args){const e=original.call(this,tag,...args);created.push(e);return e;};
 },{defs,uiURL:url(read("ui.js")),portraitURL:url(read("portrait-image.js"))});
 return p;
}

// Actual browser Range (programmatic exact endpoints; no claim of a trusted
// pointer selection), with trusted keyboard focus on the existing current
// ordinary channel control. No activation, clipboard or conversation read.
for(const [width,height] of [[360,640],[1180,760]])for(const backward of [false,true])
for(const mode of ["changed interior","removed interior","collision","unaffected sibling"])test(
 "Detached ordinary channel passage · "+[width,backward?"backward":"forward",mode].join(" "),async t=>{
 const p=await setup(t,width,height),search=p.getByRole("searchbox",{name:"Search workspace: channels, members and tasks"});
 await p.keyboard.press("Tab");a.ok(await search.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 await p.keyboard.press("Tab");const current=p.locator('.ph-list [data-anchor="channel:1"]');
 a.ok(await current.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 const before=await p.evaluate(backward=>{
   const row=id=>document.querySelector('[data-anchor="channel:'+id+'"]'),start=row(40).lastElementChild.firstChild,end=row(38).lastElementChild.firstChild;
   const selection=getSelection();selection.removeAllRanges();
   if(backward)selection.setBaseAndExtent(end,end.length,start,0);else selection.setBaseAndExtent(start,0,end,end.length);
   const prior={start,end,anchor:selection.anchorNode,focus:selection.focusNode,a:selection.anchorOffset,f:selection.focusOffset,copy:selection.toString(),held:document.activeElement,middle:row(39)};
   window.passagePrior=prior;
   const r=selection.getRangeAt(0);
   return {copy:prior.copy,rangeCount:selection.rangeCount,collapsed:selection.isCollapsed,ordered:r.startContainer===start&&r.startOffset===0&&r.endContainer===end&&r.endOffset===end.length,
     direction:backward?selection.anchorNode===end&&selection.focusNode===start:selection.anchorNode===start&&selection.focusNode===end,
     focus:prior.held===row(1),keyboard:prior.held.matches(":focus-visible"),current:row(1).getAttribute("aria-current"),endpoints:prior.start.isConnected&&prior.end.isConnected};
 },backward);
 a.equal(before.rangeCount,1);a.ok(!before.collapsed&&before.ordered&&before.direction&&before.focus&&before.keyboard&&before.endpoints);a.equal(before.current,"page");
 a.match(before.copy,/Project 40/);a.match(before.copy,/Project 39/);a.match(before.copy,/Project 38/);
 const inspect=()=>p.evaluate(()=>{
   const prior=passagePrior,s=getSelection(),row=id=>document.querySelector('[data-anchor="channel:'+id+'"]'),middle=row(39);
   return {copy:s.toString(),rangeCount:s.rangeCount,collapsed:s.isCollapsed,
      exact:s.anchorNode===prior.anchor&&s.focusNode===prior.focus&&s.anchorOffset===prior.a&&s.focusOffset===prior.f,
      endpoints:prior.start.isConnected&&prior.end.isConnected,oldMiddle:prior.middle.isConnected,
      middle:middle?.textContent??null,focus:document.activeElement===prior.held,keyboard:prior.held.matches(":focus-visible"),current:prior.held.getAttribute("aria-current"),actions};
 });
 let after,again;
 try{
  await p.evaluate(mode=>{
   const {overview,draw}=directoryFixture;
   if(mode==="removed interior")overview.channels=overview.channels.filter(g=>g.id!==39);
   else if(mode==="collision"){const row=overview.channels.find(g=>g.id===39);row.title=overview.channels.find(g=>g.id===40).title;row.revision++;}
   else {const row=overview.channels.find(g=>g.id===(mode==="changed interior"?39:4));row.title=mode==="changed interior"?"Project revised middle":"Project revised sibling";row.revision++;}
   // No actual mutation request: this is only an accepted, source-shaped
   // replacement of fictional display metadata in the detached renderer.
   draw();
  },mode);
  after=await inspect();await p.evaluate(()=>directoryFixture.draw());again=await inspect();
  a.ok(after.focus&&after.keyboard&&again.focus&&again.keyboard);a.equal(after.current,"page");a.equal(again.current,"page");
  a.equal(after.actions,0);a.equal(again.actions,0);
  if(mode==="changed interior"){a.equal(after.oldMiddle,false);a.ok(after.endpoints);a.match(after.middle,/Project revised middle/);}
  if(mode==="removed interior"){a.equal(after.oldMiddle,false);a.ok(after.endpoints);a.equal(after.middle,null);}
  if(mode==="collision"){a.equal(after.oldMiddle,false);a.equal(after.endpoints,false);a.match(after.middle,/Channel #39/);}
  if(mode==="unaffected sibling"){a.equal(after.oldMiddle,true);a.ok(after.endpoints);a.equal(after.middle,"#Project 39");}
  console.log("PASS621_CHANNEL_PASSAGE",JSON.stringify({width,backward,mode,before,after,again}));
 }finally{await p.evaluate(()=>{restoreCreate();directoryFixture.close();});}
 if(mode==="unaffected sibling"){
   for(const value of [after,again]){a.equal(value.copy,before.copy);a.ok(value.exact&&!value.collapsed&&value.rangeCount===1);}
 }else{
   // An invalid selected passage must not expose new or missing material
   // as if it were still the user's original copied selection.
   a.equal(after.copy,"");a.equal(again.copy,"");
 }
});

// Additional exact local ownership and zero-contribution boundary controls.
// All accepted changes are fictional display metadata; no row is activated.
for(const [width,height] of [[360,640],[1180,760]])for(const backward of [false,true])
for(const mode of ["zero start rename","zero end rename","zero start removal","zero end removal","same-row changed","same-row unaffected","external","new interior","crossed interior"])test(
 "Detached channel passage edge · "+[width,backward?"backward":"forward",mode].join(" "),async t=>{
 const p=await setup(t,width,height),search=p.getByRole("searchbox",{name:"Search workspace: channels, members and tasks"});
 if(mode==="new interior"||mode==="crossed interior")await p.evaluate(()=>{
   const {overview,draw}=directoryFixture;
   for(const [id,latest] of [[40,30],[39,20],[38,10]])overview.channels.find(g=>g.id===id).latest=latest;
   overview.channels.sort((a,b)=>b.latest-a.latest||b.id-a.id);draw();
 });
 if(mode==="external")await p.evaluate(()=>{
   const el=document.createElement("p");el.id="outside-channel-passage";el.textContent="Fictional unrelated external reader";document.querySelector("main").append(el);
 });
 await p.keyboard.press("Tab");a.ok(await search.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 await p.keyboard.press("Tab");const current=p.locator('.ph-list [data-anchor="channel:1"]');
 a.ok(await current.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 const before=await p.evaluate(({backward,mode})=>{
   const row=id=>document.querySelector('[data-anchor="channel:'+id+'"]');
   let start=row(40).lastElementChild.firstChild,end=row(38).lastElementChild.firstChild,from=0,to=end.length;
   if(mode.startsWith("zero start"))from=start.length;
   if(mode.startsWith("zero end")){end=row(38).firstElementChild.firstChild;to=0;}
   if(mode.startsWith("same-row")){start=end=row(39).lastElementChild.firstChild;to=end.length;}
   if(mode==="external"){start=end=document.getElementById("outside-channel-passage").firstChild;to=end.length;}
   const selection=getSelection();selection.removeAllRanges();
   if(backward)selection.setBaseAndExtent(end,to,start,from);else selection.setBaseAndExtent(start,from,end,to);
   const range=selection.getRangeAt(0),pieces=(r)=>{
     const walker=document.createTreeWalker(mode==="external"?document.getElementById("outside-channel-passage"):document.querySelector(".ph-list"),NodeFilter.SHOW_TEXT),parts=[];
     for(let n=walker.nextNode();n;n=walker.nextNode())if(r.intersectsNode(n)){
       const a=n===r.startContainer?r.startOffset:0,b=n===r.endContainer?r.endOffset:n.length;
       if(b>a)parts.push([n,a,b,n.data.slice(a,b)]);
     }
     return parts;
   };
   const prior={start,end,from,to,anchor:selection.anchorNode,focus:selection.focusNode,a:selection.anchorOffset,f:selection.focusOffset,copy:selection.toString(),held:document.activeElement,parts:pieces(range),pieces};
   window.edgePrior=prior;
   return {copy:prior.copy,positive:prior.parts.map(p=>p[3]).join("|"),ordered:range.startContainer===start&&range.startOffset===from&&range.endContainer===end&&range.endOffset===to,direction:backward?selection.anchorNode===end&&selection.anchorOffset===to:selection.anchorNode===start&&selection.anchorOffset===from,
     focus:prior.held===row(1),keyboard:prior.held.matches(":focus-visible"),current:prior.held.getAttribute("aria-current"),collapsed:selection.isCollapsed};
 },{backward,mode});
 a.ok(before.copy&&!before.collapsed&&before.ordered&&before.direction&&before.focus&&before.keyboard);
 a.equal(before.current,"page");
 if(mode.startsWith("zero start")){a.doesNotMatch(before.positive,/Project 40/);a.match(before.positive,/Project 39/);}
 else if(mode.startsWith("zero end")){a.doesNotMatch(before.positive,/Project 38/);a.match(before.positive,/Project 39/);}
 else if(mode.startsWith("same-row"))a.equal(before.positive,"Project 39");
 else if(mode==="external")a.equal(before.positive,"Fictional unrelated external reader");
 const inspect=()=>p.evaluate(()=>{
   const prior=edgePrior,s=getSelection(),r=s.rangeCount===1?s.getRangeAt(0):null,parts=r?prior.pieces(r):[];
   const sameParts=parts.length===prior.parts.length&&parts.every((p,i)=>p.every((value,j)=>value===prior.parts[i][j]));
   return {copy:s.toString(),sameParts,positive:parts.map(p=>p[3]).join("|"),rangeCount:s.rangeCount,collapsed:s.isCollapsed,
      exact:s.anchorNode===prior.anchor&&s.focusNode===prior.focus&&s.anchorOffset===prior.a&&s.focusOffset===prior.f,
      direction:!!r&&(s.anchorNode===r.endContainer&&s.anchorOffset===r.endOffset),focus:document.activeElement===prior.held,keyboard:prior.held.matches(":focus-visible"),current:prior.held.getAttribute("aria-current"),actions,
      startConnected:prior.start.isConnected,endConnected:prior.end.isConnected};
 });
 let after,again;
 try{
  await p.evaluate(mode=>{
   const {overview,draw}=directoryFixture,find=id=>overview.channels.find(c=>c.id===id);
   if(mode==="zero start removal"||mode==="zero end removal")overview.channels=overview.channels.filter(g=>g.id!==(mode==="zero start removal"?40:38));
   else if(mode==="new interior"||mode==="crossed interior"){find(mode==="new interior"?37:39).latest=mode==="new interior"?25:35;overview.channels.sort((a,b)=>b.latest-a.latest||b.id-a.id);}
   else{
     const id=mode==="zero start rename"?40:mode==="zero end rename"?38:mode==="same-row changed"?39:4;
     const g=find(id);g.title="Project revised "+id;g.revision++;
   }
   draw();
  },mode);
  after=await inspect();await p.evaluate(()=>directoryFixture.draw());again=await inspect();
  for(const v of [after,again]){a.ok(v.focus&&v.keyboard);a.equal(v.current,"page");a.equal(v.actions,0);}
  if(mode.startsWith("zero start"))a.equal(after.startConnected,false);
  if(mode.startsWith("zero end"))a.equal(after.endConnected,false);
  console.log("PASS621_CHANNEL_EDGE",JSON.stringify({width,backward,mode,before,after,again}));
 }finally{await p.evaluate(()=>{restoreCreate();directoryFixture.close();});}
 if(mode==="same-row changed"||mode==="new interior"||mode==="crossed interior"){
  a.equal(after.copy,"");a.equal(again.copy,"");
 }else{
  for(const v of [after,again]){a.equal(v.copy,before.copy);a.ok(v.sameParts&&!v.collapsed&&v.rangeCount===1);a.equal(v.direction,backward);}
  if(mode==="external"||mode==="same-row unaffected")a.ok(after.exact&&again.exact);
 }
});
