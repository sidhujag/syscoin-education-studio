// Native fictional Team department labels only. No complete app, contact,
// roster/account query, authority change or operational handlers.
const withReaderClientLeft=require("./support/reader_client_left.cjs");
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core"),read=f=>fs.readFileSync(path.resolve(__dirname,"../portal",f),"utf8"),app=read("app.js"),ui=read("ui.js"),css=read("style.css");
function extract(src,name){const m=new RegExp("^function "+name+"\\(","m").exec(src),a=m?.index,b=src.indexOf("\n}",a);assert.ok(a>=0&&b>a,name);return src.slice(a,b+2);}
const names=["teamDirectoryFocus","restoreTeamDirectoryFocus"];
const presentation=["memberFocus","memberControl","restoreMemberFocus","directoryFocusVisible",...names,
 "directoryReaderControl","directoryReadingMarker","restoreDirectoryReading","watchDirectoryReaders"].map(n=>extract(app,n)).join("\n");
const reader=extract(ui.replace("export function watchReaderScroll","function watchReaderScroll"),"watchReaderScroll"),placement=withReaderClientLeft(ui,extract(ui.replace("export function elementPlacement","function elementPlacement"),"elementPlacement"));
const slice=(src,start,end)=>{const a=src.indexOf(start),b=src.indexOf(end,a);assert.ok(a>=0&&b>a,[start,end]);return src.slice(a,b);};
// Keep real parking and marker lifetimes in the inert fixed-breakpoint layout.
const directoryState=slice(app,"let directoryReaders;","// A parked viewer reading a different card"),breakpoint=app.match(/^const narrowRoster=matchMedia\([^\n]+;$/m)?.[0];
assert.ok(breakpoint);
const filterState=slice(app,"let filterBreakpoint=","narrowRoster.addEventListener(\"change\"");
const code='const $=id=>document.getElementById(id),view="team",tools={workContactFocus:()=>null,restoreWorkContact:()=>{window.forbidden++}},owner=()=>mode!=="viewer",hasRail=()=>mode==="owner rail";let mode,filter="temporary",onlyWorking=false,rosterMode="hierarchy";'+[reader,placement,presentation,directoryState,breakpoint,filterState].join("\n")+`
return {
 setup(role){mode=role;${names[0]}();},
 refresh(rebuild){const viewerFocus=${names[0]}(),active=memberFocus();rebuild();if(viewerFocus)${names[1]}(viewerFocus);else restoreMemberFocus(active);},
 clearFilter(){filter="";}
};
`;
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,1180])for(const kind of ["owner","owner rail","viewer"])for(const mode of ["removed visible filter","surviving moved filter","removed clipped filter","compound wheel return","repeat same focus","repeat then refocus","newer refocus","untrusted wheel","hidden clear","newer search",...(width===320?["horizontal wheel return"]:[]),...(kind==="owner rail"?["newer rail"]:[])])test("Team inert department reader "+width+" "+kind+" "+mode,async t=>{
 const p=await browser.newPage({viewport:{width,height:460},offline:true,serviceWorkers:"block"}),errors=[];p.on("pageerror",error=>errors.push(error.message));t.after(async()=>{try{assert.deepEqual(errors,[],"no detached reader event errors");}finally{await p.close();}});const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'\nbody{display:block;overflow:auto}#directory{max-width:940px;margin:16px auto}#earlier{height:550px}#later{height:1100px}</style></head><body><div id="earlier"><button id="rail-control" hidden>Fictional Chats</button></div><section id="directory" class="panel"><h2>Team directory</h2><input id="find" type="search" placeholder="Search members"><div id="filters" class="segments" role="group" aria-label="Departments"></div><p id="department-purpose" hidden></p><div class="row directory-results"><p id="directory-count" role="status">Fictional department</p><button class="quiet" id="directory-clear" type="button">Clear search and filters</button></div><div id="people"></div></section><div id="later"></div><dialog id="detail"></dialog></body></html>');
 await p.evaluate(({code,kind})=>{
   window.forbidden=0;window.fixture=new Function(code)();document.getElementById("directory").hidden=true;fixture.setup(kind);document.getElementById("directory").hidden=false;document.getElementById("rail-control").hidden=kind!=="owner rail";
   window.departments=["",...Array.from({length:40},(_,i)=>"Fictional department "+i+" long label"),"temporary",...Array.from({length:4},(_,i)=>"Fictional later "+i+" long label")];
   window.draw=()=>{const box=document.getElementById("filters");box.replaceChildren(...departments.map(group=>{const b=document.createElement("button");b.type="button";b.dataset.group=group;b.setAttribute("aria-pressed",String(group==="temporary"));b.textContent=group==="temporary"?"Temporary":group||"Everyone";return b;}));};draw();
 },{code,kind});
 const target=p.locator('#filters [data-group="temporary"]'),everyone=p.locator('#filters [data-group=""]'),clear=p.locator("#directory-clear"),find=p.locator("#find");
 const state=()=>p.evaluate(()=>{const panel=document.getElementById("filters"),b=panel.getBoundingClientRect(),rect=e=>{const r=e?.getBoundingClientRect();return r?{top:r.top,bottom:r.bottom,left:r.left,right:r.right,full:r.width>0&&r.height>0&&r.top>=0&&r.bottom<=innerHeight&&r.left>=Math.max(0,e.closest("#filters")?b.left:0)&&r.right<=Math.min(innerWidth,e.closest("#filters")?b.right:innerWidth)}:null};return {x:panel.scrollLeft,y:scrollY,active:document.activeElement.id||document.activeElement.dataset.group||document.activeElement.tagName,target:rect(panel.querySelector('[data-group="temporary"]')),everyone:rect(panel.firstElementChild),find:rect(document.getElementById("find")),clear:rect(document.getElementById("directory-clear"))};});
 if(mode==="hidden clear"){await clear.focus();await clear.evaluate(e=>e.scrollIntoView({block:"center"}));}
 else if(mode==="newer rail"){await target.focus();await p.locator("#rail-control").focus();}
 else if(mode==="newer search"){await target.focus();await find.fill("Fictional");await find.focus();await find.evaluate(e=>e.setSelectionRange(1,5));}
 else {
   await target.focus();await target.evaluate(e=>e.scrollIntoView({block:"center",inline:"center",behavior:"instant"}));
   if(["compound wheel return","horizontal wheel return","repeat same focus","repeat then refocus","newer refocus"].includes(mode)){
     const box=await target.boundingBox(),initial=await state(),dx=Math.min(48,initial.x),dy=36;
     if(dx){await p.mouse.move(box.x+box.width/2,box.y+box.height/2);await p.mouse.wheel(-dx,0);
       await p.waitForFunction(({x,dx})=>Math.abs(document.getElementById("filters").scrollLeft-(x-dx))<=1,{...initial,dx},{timeout:3000});}
     if(mode!=="horizontal wheel return"){await p.mouse.move(width/2,80);await p.mouse.wheel(0,dy);await p.waitForFunction(({y,dy})=>Math.abs(scrollY-(y+dy))<=1,{...initial,dy},{timeout:3000});
       await p.mouse.wheel(0,-dy);await p.waitForFunction(({y})=>Math.abs(scrollY-y)<=1,initial,{timeout:3000});}
     if(dx){await p.mouse.move(box.x+box.width/2,box.y+box.height/2);await p.mouse.wheel(dx,0);
       await p.waitForFunction(({x})=>Math.abs(document.getElementById("filters").scrollLeft-x)<=1,initial,{timeout:3000});}
     await p.waitForTimeout(80);
     const returned=await state();assert.deepEqual([returned.x,returned.y],[initial.x,initial.y]);
     if(mode.startsWith("repeat")){
       await p.evaluate(()=>fixture.refresh(()=>{departments.push("New fictional tail");draw();}));
       const current=await state();assert.ok(current.active==="temporary"&&current.target.full,JSON.stringify(current));
       assert.deepEqual([current.x,current.y],[returned.x,returned.y]);
     }
     if(mode==="newer refocus"||mode==="repeat then refocus"){await find.focus();await target.evaluate(e=>{e.scrollIntoView({block:"center",inline:"center",behavior:"instant"});e.focus({preventScroll:true});});}
   }else if(mode==="untrusted wheel"){await target.evaluate(e=>e.dispatchEvent(new WheelEvent("wheel",{deltaY:50,deltaX:50,bubbles:true})));}
   else if(mode==="removed clipped filter"){const box=await target.boundingBox(),initial=await state();await p.mouse.move(box.x+box.width/2,box.y+box.height/2);
     if(initial.x){await p.mouse.wheel(-Math.min(495,initial.x),0);await p.waitForFunction(x=>document.getElementById("filters").scrollLeft<x,initial.x);}
     else{await p.mouse.wheel(0,300);await p.waitForFunction(y=>scrollY>=y+299,initial.y);}
     await p.waitForTimeout(80);
   }
 }
 const prior=await state();
 if(mode==="hidden clear")assert.ok(prior.clear.full&&prior.active==="directory-clear",JSON.stringify(prior));
 else if(mode==="newer search")assert.equal(prior.active,"find");
 else if(mode==="newer rail")assert.equal(prior.active,"rail-control");
 else assert.ok(prior.active==="temporary"&&(mode==="removed clipped filter"?!prior.target.full:prior.target.full&&!prior.everyone.full),JSON.stringify(prior));
 await p.evaluate(()=>{window.reveals=[];const old=Element.prototype.scrollIntoView;Element.prototype.scrollIntoView=function(...args){reveals.push(this.id||this.dataset.group||this.tagName);return old.apply(this,args)}});
 await p.evaluate(mode=>fixture.refresh(()=>{
   if(mode==="surviving moved filter")departments.splice(1,0,...Array.from({length:innerWidth===320?8:24},(_,i)=>"New fictional label "+i+" long department"));
   else{departments=departments.filter(g=>g!=="temporary");fixture.clearFilter();document.getElementById("directory-clear").hidden=true;}
   draw();
 }),mode);
 const after=await state(),reveals=await p.evaluate(()=>reveals);console.log("TEAM",JSON.stringify({width,kind,mode,prior,after,reveals}));
 if(mode==="hidden clear")assert.ok(after.active==="find"&&after.find.full,JSON.stringify(after));
 else if(mode==="newer rail"){assert.equal(after.active,"rail-control");assert.deepEqual(reveals,[]);}
 else if(mode==="newer search"){assert.equal(after.active,"find");assert.deepEqual(await find.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd]),["Fictional",1,5]);assert.deepEqual(reveals,[]);}
 else if(mode==="surviving moved filter")assert.ok(after.active==="temporary"&&after.target.full,JSON.stringify(after));
 else{
   assert.ok(await everyone.evaluate(el=>el===document.activeElement));if(["removed visible filter","newer refocus","repeat then refocus","untrusted wheel"].includes(mode))assert.ok(after.everyone.full,JSON.stringify(after));
   else{assert.deepEqual(reveals,[]);assert.ok(!after.everyone.full);if(mode.endsWith("wheel return")||mode==="repeat same focus")assert.deepEqual([after.x,after.y],[prior.x,prior.y]);}
 }
 assert.equal(await p.evaluate(()=>forbidden),0);assert.deepEqual(requests,[]);
});
