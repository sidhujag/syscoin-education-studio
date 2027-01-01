// Detached exact public History group row display under native viewport resizing.
// No app bootstrap, actual conversations, activation or requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test,before,after}=require("node:test"),{chromium}=require("playwright-core");
const read=n=>fs.readFileSync(path.join(__dirname,"../portal",n),"utf8"),app=read("app.js"),css=read("style.css");
const ui="data:text/javascript;base64,"+Buffer.from(read("ui.js")).toString("base64"),markup=read("index.html").match(/<dialog id="chat-history"[\s\S]*?<\/dialog>/)[0];
const start=app.indexOf('    const btn=node("div","lineitem"),copy=node("span","copy");',app.indexOf("const rows=presented.map")),end=app.indexOf("    const privateTitle=",start);
assert.ok(start>=0&&end>start);const construction=app.slice(start,end),elapsedSource=app.match(/function elapsed\(t\)\{[\s\S]*?\n\}/)[0];
const landingStart=app.indexOf('watchFreshTabLanding($("chat-history")'),landingEnd=app.indexOf("// An intervening focus move",landingStart),resizeStart=app.indexOf("function watchHistoryResize(dialog){",landingStart),landing=app.slice(landingStart,resizeStart>=0&&resizeStart<landingEnd?resizeStart:landingEnd);
assert.ok(landing.includes("title.scrollIntoView")&&landing.includes("elementPlacement(target)")&&!landing.includes("watchHistoryResize("));
const hook=app.match(/function watchHistoryResize\(dialog\)\{[\s\S]*?\n\}/)?.[0]||"";
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [dir,scale,forcedColors,order,park=false,interrupt=""] of [["rtl",3,"active",[[1180,760],[320,340],[820,460]]],["ltr",3,"active",[[320,340],[1180,760],[240,400]]],["rtl",2,"none",[[390,400],[1180,640],[390,400]]],["ltr",1,"none",[[1180,760],[390,400],[1180,760]]],["rtl",2,"active",[[820,460],[568,300],[820,460]]],["ltr",1,"active",[[390,760],[320,340],[1180,760]]],["rtl",2,"active",[[820,460],[568,300]],true],["ltr",3,"active",[[1180,760],[390,400]],true],["rtl",2,"active",[[1180,640],[390,400]],false,"newer focus"],["ltr",1,"none",[[390,760],[320,340]],false,"external"],["ltr",3,"active",[[320,340],[1180,760],[240,400]],false,"oversized wheel"],["ltr",3,"active",[[320,340],[1180,760]],false,"newer focus"]])test("History immutable current row native resize "+[dir,scale,forcedColors,JSON.stringify(order),park?"parked":"owned",interrupt].join(" "),async t=>{
 const [width,height]=order[0],p=await browser.newPage({viewport:{width,height},hasTouch:true,forcedColors,colorScheme:dir==="rtl"?"dark":"light",reducedMotion:"reduce",offline:true,serviceWorkers:"block"});t.after(()=>p.close());
 const errors=[];p.on("pageerror",error=>errors.push(error.message));
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
 const expected=await p.evaluate(async({construction,elapsedSource,landing,hook,ui,dir,scale})=>{
  const {node,authoredDisplayName,channelTitle,channelDisambiguators,watchFreshTabLanding,elementPlacement,ownedReader}=await import(ui),d=document.querySelector("#chat-history"),list=document.querySelector("#conversations"),$=id=>document.getElementById(id);
  const historyRowMarks=new WeakMap(),make=Function("node","row","title","elapsed","historyRowMarks","identity","authoredDisplayName","channelTitle",construction+"\nreturn btn;");
  // Existing History archived-channel row contract: group:99, authored title,
  // preview, archived:true, created_at; all three fictional rows are distinct.
  const rows=[{thread:"group:98",title:"Recent notes",preview:"Read the notes.",created_at:1799999400},{thread:"group:99",title:dir==="rtl"?"Archived planning":"التخطيط المؤرشف",preview:dir==="rtl"?"Old meeting":"اجتماع سابق",archived:true,created_at:1799999200},{thread:"group:100",title:"Earlier room",preview:"Read the brief.",created_at:1799990000}];
  const elapsed=Function("state",elapsedSource+"\nreturn elapsed")({now:1800000000});
  const channelRows=rows.map(row=>({id:row.thread.slice(6),title:row.title})),marks=channelDisambiguators(channelRows);
  for(const row of rows){const id=row.thread.slice(6),mark=marks.get(id),b=make(node,row,channelTitle(row.title,id,"# ",mark),elapsed,historyRowMarks,mark,authoredDisplayName,channelTitle);b.setAttribute("role","button");b.tabIndex=0;list.append(b);}
  // Product's exact pure focus-only oversized title landing handler.
  Function("$","watchFreshTabLanding","elementPlacement",landing)($,watchFreshTabLanding,elementPlacement);
  if(hook)Function("ownedReader","elementPlacement","dialog",hook+"\nwatchHistoryResize(dialog);")(ownedReader,elementPlacement,d);
  const outside=node("button","","Outside reader");outside.id="outside";outside.type="button";document.body.prepend(outside);
  // Exact ordinary Team launch with an existing rail and no active detail:
  // openHistory sets Back to Team and hides New channel; draw reveals count.
  $("history-close").textContent="Back to Team";$("new-group").hidden=true;
  $("archived-filter").hidden=false;$("archived-filter").textContent="Archived (1)";
  window.actions=[];window.events=[];window.focusLog=[];document.addEventListener("click",e=>{actions.push(e.target.tagName);e.preventDefault()},true);
  document.addEventListener("focusin",e=>focusLog.push(e.target.dataset.thread||e.target.id||e.target.tagName),true);
  window.addEventListener("resize",e=>events.push({type:"resize",trusted:e.isTrusted,width:innerWidth,height:innerHeight}));
  d.addEventListener("wheel",e=>events.push({type:"wheel",trusted:e.isTrusted,delta:e.deltaY,target:e.target.tagName}),{passive:true,capture:true});d.addEventListener("scroll",e=>events.push({type:"scroll",trusted:e.isTrusted,y:d.scrollTop}),{passive:true,capture:true});
  d.showModal();const all=[d,...d.querySelectorAll("*")],sizes=all.map(e=>parseFloat(getComputedStyle(e).fontSize));if(scale!==1)all.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  window.focusRow=list.children[1];
  return {thread:rows[1].thread,title:channelTitle(rows[1].title,rows[1].thread.slice(6),"# ",marks.get(rows[1].thread.slice(6))),preview:rows[1].preview,state:"Archived",age:elapsed(rows[1].created_at)};
 },{construction,elapsedSource,landing,hook,ui,dir,scale});
 const rows=p.locator("#conversations>.lineitem"),target=rows.nth(1);await rows.nth(0).focus();await p.keyboard.press("Tab");assert.ok(await target.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 const sample=()=>target.evaluate(e=>{
  const d=e.closest("dialog"),r=e.getBoundingClientRect(),dr=d.getBoundingClientRect(),clip={left:Math.max(0,dr.left+d.clientLeft),right:Math.min(innerWidth,dr.left+d.clientLeft+d.clientWidth),top:Math.max(0,dr.top+d.clientTop),bottom:Math.min(innerHeight,dr.top+d.clientTop+d.clientHeight)};
  const fields=[e.querySelector(".copy>strong"),e.querySelector(".copy>small"),e.querySelector(".chat-state"),e.lastElementChild],glyphs=[];
  for(const [index,el] of fields.entries()){const w=document.createTreeWalker(el,NodeFilter.SHOW_TEXT),range=new Range();for(let n=w.nextNode();n;n=w.nextNode())for(const m of n.data.matchAll(/\S/gu)){range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);const fragments=[...range.getClientRects()].filter(g=>g.width>0&&g.height>0).map(g=>({rect:g.toJSON(),full:g.left>=clip.left-.5&&g.right<=clip.right+.5&&g.top>=clip.top-.5&&g.bottom<=clip.bottom+.5,hit:el.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))}));glyphs.push({index,char:m[0],fragments});}}
  const s=getComputedStyle(e);return {rect:r.toJSON(),clip,glyphs,focus:e===document.activeElement&&e.matches(":focus-visible"),same:e===focusRow,outline:[s.outlineStyle,s.outlineWidth,s.outlineOffset],scroll:d.scrollTop,max:d.scrollHeight-d.clientHeight,horizontal:[document.documentElement.scrollWidth-innerWidth,d.scrollWidth-d.clientWidth],thread:e.dataset.thread,labels:fields.map(el=>el.textContent),layout:s.display};
 });
 let parkEvidence=null,priorVisit=null;
 for(const [i,[w,h]] of order.entries()){
  if(i&&(interrupt==="newer focus"||interrupt==="external")){
   await p.evaluate(()=>events.length=0);
   if(interrupt==="newer focus"){
    await Promise.all([p.setViewportSize({width:w,height:h}),p.keyboard.press("Tab")]);
    await p.waitForTimeout(100);
    const newer=await rows.nth(2).evaluate(e=>({same:e===document.activeElement,keyboard:e.matches(":focus-visible"),thread:e.dataset.thread}));
    assert.deepEqual(newer,{same:true,keyboard:true,thread:"group:100"});
   }else{
    await p.evaluate(()=>{document.querySelector("#chat-history").close();document.querySelector("#outside").focus();});
    const before=await p.locator("#chat-history").evaluate(e=>e.scrollTop);
    await p.setViewportSize({width:w,height:h});await p.waitForTimeout(100);
    assert.ok(await p.locator("#outside").evaluate(e=>e===document.activeElement));
    assert.ok(await p.locator("#chat-history").evaluate(e=>!e.open));
    console.log("PASS623_EXTERNAL",JSON.stringify({before,after:await p.locator("#chat-history").evaluate(e=>e.scrollTop)}));
   }
   console.log("PASS623_INTERRUPT",JSON.stringify({interrupt,focus:await p.evaluate(()=>document.activeElement.dataset.thread||document.activeElement.id),events:await p.evaluate(()=>events.slice())}));
   break;
  }
  if(i){await p.evaluate(()=>events.length=0);await p.setViewportSize({width:w,height:h});await p.waitForFunction(()=>events.some(e=>e.type==="resize"));await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));}
  const initial=await sample(),resize=await p.evaluate(()=>events.filter(e=>e.type==="resize"));
  if(i)assert.ok(resize.some(e=>e.trusted&&e.width===w&&e.height===h));
  assert.ok(initial.focus&&initial.same&&initial.horizontal.every(v=>v<=1)&&parseFloat(initial.outline[1])>=2);
  assert.equal(initial.thread,expected.thread);assert.deepEqual(initial.labels,[expected.title,expected.preview,expected.state,expected.age]);assert.ok(initial.glyphs.every(g=>g.fragments.length>0));
  const paint=await p.screenshot({scale:"css",animations:"disabled"}),prior=await target.evaluate(e=>{const s=e.style.cssText;e.style.setProperty("outline","none","important");return s});let bare;
  try{bare=await p.screenshot({scale:"css",animations:"disabled"});assert.deepEqual(await target.evaluate(e=>e.getBoundingClientRect().toJSON()),initial.rect);}finally{await target.evaluate((e,s)=>e.style.cssText=s,prior);}
  const raster=await p.evaluate(async({paint,bare,initial})=>{
   const decode=async bytes=>{const im=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"})),c=new OffscreenCanvas(im.width,im.height),ctx=c.getContext("2d");ctx.drawImage(im,0,0);im.close();return ctx.getImageData(0,0,c.width,c.height);};const f=await decode(paint),b=await decode(bare),px=(im,x,y)=>Array.from(im.data.slice((y*im.width+x)*4,(y*im.width+x)*4+3)),lum=a=>a.map(v=>v/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4).reduce((t,v,i)=>t+v*[.2126,.7152,.0722][i],0),ratio=(a,b)=>(Math.max(lum(a),lum(b))+.05)/(Math.min(lum(a),lum(b))+.05),delta=(a,b)=>Math.max(...a.map((v,i)=>Math.abs(v-b[i])));
   const r=initial.rect,c=initial.clip,ring={top:0,bottom:0,left:0,right:0};let glyphPaintChanges=0;
   for(let y=Math.max(0,Math.ceil(c.top-.5),Math.ceil(r.top-6-.5));y<Math.min(f.height,Math.ceil(c.bottom-.5),Math.ceil(r.bottom+6-.5));y++)for(let x=Math.max(0,Math.ceil(c.left-.5),Math.ceil(r.left-6-.5));x<Math.min(f.width,Math.ceil(c.right-.5),Math.ceil(r.right+6-.5));x++){
    const a=px(f,x,y),q=px(b,x,y);if(ratio(a,q)<3||delta(a,q)<40)continue;
    if(initial.glyphs.some(g=>g.fragments.some(f=>x+.5>=f.rect.left&&x+.5<f.rect.right&&y+.5>=f.rect.top&&y+.5<f.rect.bottom)))glyphPaintChanges++;
    if(x+.5>=r.left+r.width*.25&&x+.5<r.right-r.width*.25){if(Math.abs(y+.5-r.top)<6)ring.top++;if(Math.abs(y+.5-r.bottom)<6)ring.bottom++;}
    if(y+.5>=r.top+6&&y+.5<r.bottom-6){if(Math.abs(x+.5-r.left)<6)ring.left++;if(Math.abs(x+.5-r.right)<6)ring.right++;}
   }return{ring,glyphPaintChanges};
  },{paint:[...paint],bare:[...bare],initial});
  const seen=new Set(),record=s=>{assert.ok(s.focus&&s.same&&s.horizontal.every(v=>v<=1));s.glyphs.forEach((g,j)=>{if(g.fragments.length&&g.fragments.every(f=>f.full&&f.hit))seen.add(j);});};record(initial);const natural=seen.size,steps=[];let current=initial;
  for(let k=0;k<current.glyphs.length*2&&seen.size<current.glyphs.length;k++){
   const index=current.glyphs.findIndex((_,i)=>!seen.has(i)),g=current.glyphs[index].fragments[0]?.rect;if(!g)break;const delta=Math.round(g.top+g.height/2-(current.clip.top+current.clip.bottom)/2);if(!delta)break;
   const points=await p.evaluate(()=>{const d=document.querySelector("#chat-history"),r=d.getBoundingClientRect(),left=Math.max(0,r.left+d.clientLeft),right=Math.min(innerWidth,r.left+d.clientLeft+d.clientWidth),top=Math.max(0,r.top+d.clientTop),bottom=Math.min(innerHeight,r.top+d.clientTop+d.clientHeight);return [Math.ceil(left+4),Math.floor(right-4)].map(x=>{const y=Math.round((top+bottom)/2),hit=document.elementFromPoint(x,y);return{x,y,hit:!!hit&&d.contains(hit)&&!hit.closest("button,[role=button]"),element:hit?.tagName};}).filter(p=>p.hit);});
   let next=current;const attempts=[];for(const point of points){await p.evaluate(()=>events.length=0);await p.mouse.move(point.x,point.y);await p.mouse.wheel(0,delta);try{await p.waitForFunction(from=>Math.abs(document.querySelector("#chat-history").scrollTop-from)>=1,current.scroll,{timeout:1500});}catch{}await p.evaluate(async()=>{const d=document.querySelector("#chat-history");let last=d.scrollTop,stable=0;for(let i=0;i<30&&stable<3;i++){await new Promise(requestAnimationFrame);stable=d.scrollTop===last?stable+1:0;last=d.scrollTop;}});next=await sample();record(next);attempts.push({point,delta,from:current.scroll,to:next.scroll,events:await p.evaluate(()=>events.slice())});if(next.scroll!==current.scroll)break;}steps.push({index,covered:seen.size,attempts});if(next.scroll===current.scroll)break;current=next;
  }
  const final=await sample();console.log("PASS623_HISTORY_RESIZE",JSON.stringify({dir,scale,forcedColors,i,w,h,park,parkEvidence,priorVisit,resize,initial,natural,raster,covered:seen.size,total:initial.glyphs.length,steps,final:{focus:final.focus,same:final.same,scroll:final.scroll}}));
  assert.equal(seen.size,initial.glyphs.length,"Every retained row title/preview/status/age glyph is reachable after resize");assert.ok(final.focus&&final.same);
  if(i&&park){assert.equal(initial.scroll,Math.min(parkEvidence.to,initial.max),"Deliberate parked offset must stay parked at new viewport");}
  if(interrupt==="oversized wheel"&&i===1)assert.ok(initial.rect.top>=initial.clip.top-.5&&initial.rect.bottom<=initial.clip.bottom+.5&&natural===initial.glyphs.length,"Expansion naturally makes canceled oversized visit whole");
  if(interrupt==="oversized wheel"&&i===2)assert.equal(initial.scroll,Math.min(priorVisit.scroll,initial.max),"Canceled initially oversized visit must not reacquire resize reveal");
  if(i&&!park&&interrupt!=="oversized wheel"&&priorVisit?.whole&&priorVisit.steps===0&&(w<priorVisit.width||h<priorVisit.height)){
   const fit=initial.rect.height<=initial.clip.bottom-initial.clip.top;
   if(fit){
    assert.ok(initial.rect.top>=initial.clip.top-.5&&initial.rect.bottom<=initial.clip.bottom+.5&&natural===initial.glyphs.length&&Object.values(raster.ring).some(n=>n>0),"Previously whole focused History row must be naturally visible after fitting shrink");
   }else{
    const first=initial.glyphs.find(g=>g.index===0);
    assert.ok(first?.fragments.length&&first.fragments.every(f=>f.full&&f.hit)&&Object.values(raster.ring).some(n=>n>0),"Previously whole oversized row must retain a readable first title after shrink");
   }
  }
  priorVisit={width:w,height:h,natural,total:initial.glyphs.length,steps:steps.length,whole:final.rect.top>=final.clip.top-.5&&final.rect.bottom<=final.clip.bottom+.5,scroll:final.scroll};
  if((park||interrupt==="oversized wheel")&&i===0){
   if(park)assert.ok(final.rect.top>=final.clip.top-.5&&final.rect.bottom<=final.clip.bottom+.5);
   else assert.ok(final.rect.height>final.clip.bottom-final.clip.top,"Initially oversized waiting visit");
   const point=await p.evaluate(()=>{const d=document.querySelector("#chat-history"),r=d.getBoundingClientRect();return [Math.ceil(r.left+d.clientLeft+4),Math.floor(r.left+d.clientLeft+d.clientWidth-4)].map(x=>{const y=Math.round((Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2),hit=document.elementFromPoint(x,y);return{x,y,hit:!!hit&&d.contains(hit)&&!hit.closest("button,[role=button]")};}).find(p=>p.hit);});
   assert.ok(point);await p.evaluate(()=>events.length=0);await p.mouse.move(point.x,point.y);await p.mouse.wheel(0,park?-1500:60);
   await p.waitForFunction(from=>Math.abs(document.querySelector("#chat-history").scrollTop-from)>=1,final.scroll);
   await p.evaluate(async()=>{const d=document.querySelector("#chat-history");let last=d.scrollTop,stable=0;for(let i=0;i<30&&stable<3;i++){await new Promise(requestAnimationFrame);stable=d.scrollTop===last?stable+1:0;last=d.scrollTop;}});
   const parked=await sample();parkEvidence={from:final.scroll,to:parked.scroll,rect:parked.rect,clip:parked.clip,events:await p.evaluate(()=>events.slice())};
   assert.ok(parked.focus&&parked.same&&(parked.rect.top<parked.clip.top||parked.rect.bottom>parked.clip.bottom)&&parkEvidence.events.some(e=>e.type==="wheel"&&e.trusted));
  }
 }
 assert.deepEqual(errors,[]);assert.deepEqual(requests,[]);assert.deepEqual(await p.evaluate(()=>actions),[]);assert.equal(await p.evaluate(()=>focusLog.filter(x=>x==="group:99").length),1);
});
