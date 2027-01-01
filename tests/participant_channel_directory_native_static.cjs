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
for(const [width,height] of [[360,640],[820,640],[1180,760]])test("Detached native current channel directory filtering · "+width,async t=>{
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
 const search=p.getByRole("searchbox",{name:"Search workspace: channels, members and tasks"});
 await p.keyboard.press("Tab");a.ok(await search.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 const initial=await p.evaluate(()=>({order:channelRows().map(e=>e.dataset.anchor),current:channelRows().filter(e=>e.getAttribute("aria-current")==="page").map(e=>e.dataset.anchor)}));
 a.deepEqual(initial.order,["channel:1",...Array.from({length:39},(_,i)=>"channel:"+(40-i))]);a.deepEqual(initial.current,["channel:1"]);
 const sample=()=>p.evaluate(()=>{
   const rows=channelRows(),built=created.filter(e=>e.matches('button.ph-nav[data-anchor^="channel:"]')),field=document.activeElement;
   const snapshot={order:rows.map(e=>e.dataset.anchor),retained:rows.every(e=>saved.get(e.dataset.anchor)===e),
    constructed:built.length,descendants:built.reduce((n,e)=>n+1+e.querySelectorAll("*").length,0),connectedBuilt:built.filter(e=>e.isConnected).length,
    current:rows.filter(e=>e.getAttribute("aria-current")==="page").map(e=>e.dataset.anchor),focus:field.matches('input[type="search"]'),caret:[field.selectionStart,field.selectionEnd],status:document.querySelector(".ph-directory-status").textContent};
   created.length=0;return snapshot;
 });
 let first,second,equal;
 try{
   await search.press("Control+a");await p.keyboard.insertText("pro");first=await sample();
   const projects=Array.from({length:38},(_,i)=>"channel:"+(40-i));
   a.deepEqual(first.order,projects);a.ok(first.retained&&first.focus);a.deepEqual(first.caret,[3,3]);a.deepEqual(first.current,[]);a.equal(first.status,"39 matches.");a.equal(first.connectedBuilt,0);
   await p.keyboard.insertText("j");second=await sample();
   a.deepEqual(second.order,projects);a.ok(second.retained&&second.focus);a.deepEqual(second.caret,[4,4]);a.equal(second.status,"38 matches.");a.equal(second.connectedBuilt,0);
   await p.keyboard.insertText("e");equal=await sample();
   a.deepEqual(equal.order,projects);a.ok(equal.retained&&equal.focus);a.deepEqual(equal.caret,[5,5]);a.equal(equal.status,"38 matches.");a.equal(equal.connectedBuilt,0);
   // Return to the same exact current marker without opening a row. A
   // fictional accepted title change and collision refresh only metadata.
   await search.press("Control+a");await p.keyboard.insertText("e");
   const current=p.locator('.ph-list [data-anchor="channel:1"]'),handle=await current.elementHandle();
   a.equal(await current.getAttribute("aria-current"),"page");
   await p.evaluate(()=>{saved=new Map(channelRows().map(e=>[e.dataset.anchor,e]));created.length=0;});
   await p.evaluate(()=>{const g=directoryFixture.overview.channels.find(c=>c.id===3);g.title="Project three";g.revision++;directoryFixture.draw();});
   const changed=await p.evaluate(()=>{const a=document.querySelector('[data-anchor="channel:3"]'),field=document.activeElement;return {text:a.textContent,changed:a!==saved.get("channel:3"),others:channelRows().filter(e=>e!==a).every(e=>saved.get(e.dataset.anchor)===e),focus:field.matches('input[type="search"]'),caret:[field.selectionStart,field.selectionEnd]};});
   a.match(changed.text,/Project three/);a.ok(changed.changed&&changed.others&&changed.focus);a.deepEqual(changed.caret,[1,1]);
   await p.evaluate(()=>{const g=directoryFixture.overview.channels.find(c=>c.id===4);g.title=directoryFixture.overview.channels.find(c=>c.id===3).title;g.revision++;directoryFixture.draw();});
   const collision=await p.evaluate(()=>{const a=document.querySelector('[data-anchor="channel:3"]'),b=document.querySelector('[data-anchor="channel:4"]'),field=document.activeElement;return {texts:[a.textContent,b.textContent],others:channelRows().filter(e=>e!==a&&e!==b).every(e=>saved.get(e.dataset.anchor)===e),focus:field.matches('input[type="search"]'),caret:[field.selectionStart,field.selectionEnd]};});
   a.match(collision.texts[0],/Channel #3/);a.match(collision.texts[1],/Channel #4/);a.ok(collision.others&&collision.focus);a.deepEqual(collision.caret,[1,1]);
   a.ok(await handle.evaluate(e=>e.isConnected&&e.getAttribute("aria-current")==="page"));
   a.equal(await p.evaluate(()=>actions),0);
   console.log("PASS614_DETACHED_NATIVE",JSON.stringify({width,first,second,equal,changed,collision}));
 }finally{await p.evaluate(()=>{restoreCreate();directoryFixture.close();});}
 a.deepEqual([first.constructed,first.descendants,second.constructed,second.descendants,equal.constructed],[0,0,0,0,0]);
});
