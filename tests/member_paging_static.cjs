// Detached fictional member picker; exact shared source and form CSS.
// No actual roster read, choice activation, or submitted form.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),read=n=>fs.readFileSync(path.join(portal,n),"utf8"),css=read("style.css")+"\n"+read("apps.css");
const ui="data:text/javascript;base64,"+Buffer.from(read("ui.js")).toString("base64");
const people=[{id:"fictional-member-0123456789abcdef0123456789abcdef",name:"Fictional Alexandra Montgomery Reader Example Name",role:"Senior Research Coordinator",sector:"engineering"}];
assert.ok(people[0].name.length<=60);
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";
let browser;before(async()=>browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
// WebKit cannot navigate the intercepted synthetic document in offline
// mode. Every request is still intercepted; no real network is permitted.
const pageOptions=viewport=>({viewport,offline:!useWebKit,serviceWorkers:"block",reducedMotion:"reduce"});
const layouts=[...[118,180,240].flatMap(height=>["ltr","rtl"].map(dir=>[320,height,3,dir])),[320,640,1,"ltr"]];
for(const [width,height,scale,dir] of layouts)test("Detached member paging "+[width,height,scale,dir].join(" "),{timeout:120000},async t=>{
 const p=await browser.newPage(pageOptions({width,height}));t.after(()=>p.close());
 const requests=[],errors=[],url="https://example.invalid/member-paging-fixture";p.on("pageerror",e=>errors.push(e.message));
 await p.route("**/*",r=>r.request().url()===url?r.fulfill({contentType:"text/html",body:'<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section class="learn"><details class="learn-item" open><summary><strong>Fictional fields</strong></summary><form><fieldset><label>Member<input id="query" type="text"></label></fieldset></form></details></section></main></html>'}):(requests.push(r.request().url()),r.abort()));
 await p.goto(url);
 await p.evaluate(async({ui,people})=>{
  const {memberLookup,elementPlacement}=await import(ui),roster=new Map(people.map(p=>[p.id,Object.freeze(p)])),input=document.querySelector("#query");
  const {selected,list}=memberLookup(input,()=>roster);input.closest("fieldset").append(selected,list);
  window.measurePlacement=elementPlacement;window.fixtureSubmitted=0;document.querySelector("form").onsubmit=e=>{e.preventDefault();window.fixtureSubmitted++;};
 },{ui,people});
 const input=p.locator("#query");await input.focus();
 await input.fill("\ufeffFictional");
 assert.equal(await p.getByRole("option").count(),0);
 await input.fill("Fictional\u0085Alexandra");
 assert.deepEqual(await p.getByRole("option").evaluateAll(rows=>rows.map(row=>row.dataset.member)),[people[0].id]);
 assert.equal(await input.evaluate(el=>el.validity.valid),false);
 await input.fill("Fictional");
 const popup=p.getByRole("listbox");await popup.waitFor();
 await p.evaluate(scale=>{
  const root=document.querySelector(".learn"),nodes=[root,...root.querySelectorAll("*")].filter(e=>e instanceof HTMLElement);
  const sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
 },scale);
 const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));await settle();
 await p.keyboard.press("ArrowDown");await settle();
 const measure=()=>p.evaluate(()=>{
  const input=document.querySelector("#query"),list=document.querySelector(".ap-member-options"),opt=document.getElementById(input.getAttribute("aria-activedescendant"));
  if(!opt)throw Error("No active option");
  const b=list.getBoundingClientRect(),r=opt.getBoundingClientRect(),c=window.measurePlacement(list).clip;
  const port={left:Math.max(c.left,b.left+list.clientLeft),right:Math.min(c.right,b.left+list.clientLeft+list.clientWidth),
   top:Math.max(c.top,b.top+list.clientTop),bottom:Math.min(c.bottom,b.top+list.clientTop+list.clientHeight)};
  const lines=[];
  for(const [childIndex,child] of [...opt.children].entries()){
   const range=new Range(),text=child.firstChild;
   const segments=new Intl.Segmenter(undefined,{granularity:"grapheme"}).segment(text.data);
   for(const {segment,index} of segments){
    if(!/\S/u.test(segment))continue;
    range.setStart(text,index);range.setEnd(text,index+segment.length);const g=range.getBoundingClientRect();
    let row=lines.find(line=>line.child===childIndex&&Math.abs(line.top-g.top)<.5);
    if(!row){row={child:childIndex,line:lines.filter(l=>l.child===childIndex).length,top:g.top,bottom:g.bottom,glyphs:[]};lines.push(row);}
    row.bottom=Math.max(row.bottom,g.bottom);
    row.glyphs.push({segment,full:g.width>0&&g.height>0&&g.top>=port.top-.5&&g.bottom<=port.bottom+.5&&g.left>=port.left-.5&&g.right<=port.right+.5,
      hit:g.width>0&&g.height>0&&opt.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))});
   }
  }
  return {scroll:list.scrollTop,outer:scrollY,listHeight:list.clientHeight,rowHeight:r.height,limit:list.scrollHeight-list.clientHeight,optionTop:list.scrollTop+r.top-b.top-list.clientTop,port,focus:document.activeElement===input,
   active:opt.dataset.member,value:input.value,caret:[input.selectionStart,input.selectionEnd],
   lines:lines.map(line=>({id:line.child+":"+line.line,text:line.glyphs.map(g=>g.segment).join(""),height:line.bottom-line.top,
    y:line.top-b.top-list.clientTop+list.scrollTop,full:line.glyphs.every(g=>g.full&&g.hit)}))};
 });
 const first=await measure(),samples=[];
 const sample=async dir=>{const m=await measure();assert.ok(m.focus&&m.active===people[0].id&&m.value==="Fictional");assert.deepEqual(m.caret,first.caret);samples.push({dir,...m});return m;};
 async function move(key,dir){
  let previous=await sample(dir),stable=false;for(let i=0;i<16;i++){
   await p.keyboard.press(key);await settle();const next=await sample(dir);
   if(next.scroll===previous.scroll&&next.outer===previous.outer&&i>0){stable=true;break;}previous=next;
  }
  assert.ok(stable,key+" must reach its actual stable edge");
  if(previous.rowHeight>previous.listHeight){
   const edge=key==="PageDown"?Math.min(previous.limit,previous.optionTop+previous.rowHeight-previous.listHeight):Math.max(0,previous.optionTop);
   assert.ok(Math.abs(previous.scroll-edge)<=.5,JSON.stringify({key,actual:previous.scroll,edge,optionTop:previous.optionTop,rowHeight:previous.rowHeight,listHeight:previous.listHeight}));
  }
 }
 await move("PageUp","start");await move("PageDown","down");await move("PageUp","up");
 const result={width,height,scale,dir,first:{rowHeight:first.rowHeight,listHeight:first.listHeight,port:first.port,lines:first.lines},directions:[]};
 for(const dir of ["down","up"]){
  const list=samples.filter(s=>s.dir===dir),seen=new Set(list.flatMap(s=>s.lines.filter(l=>l.full).map(l=>l.id)));
  const maxHeight=Math.max(...list.map(s=>s.port.bottom-s.port.top));const eligible=first.lines.filter(l=>l.height<=maxHeight+.5);
  result.directions.push({dir,positions:list.map(s=>[s.scroll,s.outer]),maxHeight,eligible:eligible.map(l=>l.id+":"+l.text),missing:eligible.filter(l=>!seen.has(l.id)).map(l=>l.id+":"+l.text)});
 }
 if(scale===3){
  assert.ok(first.rowHeight>first.listHeight,"Enlarged fixture must exercise actual oversized option");
  assert.ok(first.lines.length>8,"Enlarged fixture must wrap both name and detail");
 }
 for(const direction of result.directions){
  assert.equal(direction.eligible.length,first.lines.length,"All fixture lines must fit in some actual viewport");
  assert.deepEqual(direction.missing,[],JSON.stringify(result));
 }
 if(scale===1)assert.ok(first.rowHeight<=first.listHeight,"Ordinary fixture must fit");

 // No Enter selection or actual form activation; Escape only closes popup.
 await p.keyboard.press("Escape");assert.equal(await input.getAttribute("aria-expanded"),"false");assert.equal(await input.inputValue(),"Fictional");await settle();assert.equal(await p.evaluate(()=>window.fixtureSubmitted),0);assert.deepEqual(errors,[]);assert.deepEqual(requests,[]);
});


test("Ordinary member list pages retain the default fixed step without or with a highlighted option",async t=>{
 const p=await browser.newPage(pageOptions({width:320,height:640}));t.after(()=>p.close());
 const requests=[],errors=[],url="https://example.invalid/member-paging-fixture";p.on("pageerror",e=>errors.push(e.message));
 await p.route("**/*",r=>r.request().url()===url?r.fulfill({contentType:"text/html",body:'<!doctype html><html><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section class="learn"><details class="learn-item" open><summary><strong>Fictional fields</strong></summary><form><fieldset><label>Member<input id="query" type="text"></label></fieldset></form></details></section></main></html>'}):(requests.push(r.request().url()),r.abort()));
 await p.goto(url);
 await p.evaluate(async ui=>{
  const {memberLookup}=await import(ui),input=document.querySelector("#query"),roster=new Map(Array.from({length:8},(_,i)=>["example-"+i,{id:"example-"+i,name:"Reader "+(i+1),role:"Reader",sector:"studio"}]));
  const {selected,list}=memberLookup(input,()=>roster);input.closest("fieldset").append(selected,list);window.fixtureSubmitted=0;document.querySelector("form").onsubmit=e=>{e.preventDefault();window.fixtureSubmitted++;};
 },ui);
 const input=p.locator("#query");await input.focus();await input.fill("Reader");
 const measure=()=>p.evaluate(()=>{
  const input=document.querySelector("#query"),list=document.querySelector(".ap-member-options"),option=document.getElementById(input.getAttribute("aria-activedescendant"));
  return {scroll:list.scrollTop,height:list.clientHeight,limit:list.scrollHeight-list.clientHeight,option:option?.getBoundingClientRect().height??0,
   active:input.getAttribute("aria-activedescendant"),focus:document.activeElement===input,value:input.value,caret:[input.selectionStart,input.selectionEnd]};
 });
 const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const initial=await measure();assert.equal(initial.active,null);assert.ok(initial.limit>0&&initial.scroll===0);
 for(const highlighted of [false,true]){
  if(highlighted){await p.keyboard.press("ArrowDown");await settle();}
  const a=await measure();assert.ok(a.focus&&a.option<=a.height);assert.equal(!!a.active,highlighted);
  await p.keyboard.press("PageDown");await settle();const b=await measure();
  const step=Math.max(1,Math.floor(a.height*.8));
  assert.equal(b.scroll,Math.min(a.limit,a.scroll+step));assert.equal(b.active,a.active);
  await p.keyboard.press("PageUp");await settle();const c=await measure();
  assert.equal(c.scroll,Math.max(0,b.scroll-step));assert.equal(c.active,a.active);
  for(const state of [a,b,c]){assert.ok(state.focus);assert.equal(state.value,initial.value);assert.deepEqual(state.caret,initial.caret);}
 }
 await p.keyboard.press("Escape");assert.equal(await input.getAttribute("aria-expanded"),"false");await settle();assert.equal(await p.evaluate(()=>window.fixtureSubmitted),0);assert.deepEqual(errors,[]);assert.deepEqual(requests,[]);
});
