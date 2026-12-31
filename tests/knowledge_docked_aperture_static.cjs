// Exact Knowledge and chat markup, detached; no live requests or commands.
const {test,before,after}=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const {chromium,webkit}=require("playwright-core");
const portal=path.join(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(portal,name),"utf8");
const css=["style.css","knowledge.css","participants.css","call-media.css","apps.css","apps-shell.css","team-board.css","portraits.css","stage.css"].map(read).join("\n");
const html=read("index.html"),markup=id=>html.match(new RegExp('<dialog id="'+id+'"[\\s\\S]*?<\\/dialog>'))[0];
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>{browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH});});
after(async()=>browser?.close());

const modes=[
 [980,250,200,396,3,true],[1180,250,200,396,3,true],[980,280,224,396,3,true],
 [980,250,200,374,3,false],[980,250,200,396,1,false],[1180,640,510,396,3,false],
 [568,118,0,0,3,true],[568,640,0,0,1,false]
];
for(const [width,height,paneH,sideW,scale,needsOuter] of modes)for(const dir of ["ltr","rtl"])
test("Knowledge dock physical reader "+[width,height,paneH,sideW,scale,dir].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
 t.after(()=>p.close());const requests=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html dir="'+dir+'"><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style></head><body>'+markup("knowledge")+(paneH?markup("detail"):"")+'</body></html>');
 await p.evaluate(({paneH,sideW,scale})=>{
  const box=document.querySelector("#knowledge"),q=s=>box.querySelector(s);
  if(paneH){
   const detail=document.querySelector("#detail");detail.dataset.side="knowledge";detail.classList.add("sized");
   detail.style.setProperty("--chat-height",paneH+"px");detail.style.setProperty("--chat-width","900px");detail.style.setProperty("--knowledge-width",sideW+"px");
   detail.querySelector("#chat-side").hidden=false;detail.querySelector("#person-more").hidden=true;detail.querySelector("#side-knowledge").hidden=false;
   detail.querySelector("#chat").hidden=false;detail.querySelector("#person").textContent="Casey";detail.showModal();
   detail.querySelector("#side-knowledge").append(box);
  }
  box.classList.add("kb-selected");q("#knowledge-back").hidden=false;
  q("#knowledge-detail").innerHTML='<div class="kb-intro"><h3>Reference notes</h3><small class="kb-meta">Fictional author · Revision 3</small></div><p class="kb-text">Compare the report.</p>';
  q("#knowledge-list").innerHTML='<article class="kb-entry"><button type="button" class="kb-card" aria-current="true"><span class="kb-tags"><span class="kb-status">Reference</span></span><strong>Reference notes</strong><span class="kb-summary">Compare the report.</span></button></article>';
  for(const title of ["All","Tools & skills","Notes","Guides"]){const btn=document.createElement("button");btn.type="button";btn.textContent=title;q("#knowledge-filters").append(btn);}
  paneH?box.show():box.showModal();
  const els=[box,...box.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));
  els.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
  window.gestures=[];window.activations=[];
  for(const type of ["click","submit","input","change"])box.addEventListener(type,e=>{activations.push(type);e.preventDefault();});
  box.addEventListener("wheel",e=>gestures.push({trusted:e.isTrusted,delta:e.deltaY,pane:e.target.closest("#knowledge-detail")?"detail":e.target.closest(".kb-top")?"header":"other"}),{capture:true,passive:true});
  box.scrollTop=0;q("#knowledge-detail").scrollTop=0;
 },{paneH,sideW,scale});
 const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 await settle();
 const sample=()=>p.evaluate(()=>{
  const d=document.querySelector("#knowledge"),e=d.querySelector("#knowledge-detail"),head=d.querySelector(".kb-top"),b=e.getBoundingClientRect(),dr=d.getBoundingClientRect();
  const clip={top:Math.max(0,b.top,dr.top+d.clientTop),bottom:Math.min(innerHeight,b.bottom,dr.top+d.clientTop+d.clientHeight),
   left:Math.max(0,b.left,dr.left+d.clientLeft),right:Math.min(innerWidth,b.right,dr.left+d.clientLeft+d.clientWidth)};
  const stats=[];
  for(const el of e.querySelectorAll("h3,.kb-text")){
   const n=el.firstChild,seen=[];let min=Infinity,max=0,total=0;
   for(const m of n.data.matchAll(/\S/gu)){
    const range=new Range();range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);const r=range.getBoundingClientRect();
    total++;min=Math.min(min,r.height);max=Math.max(max,r.height);
    if(r.width>0&&r.height>0&&r.top>=clip.top-.5&&r.bottom<=clip.bottom+.5&&r.left>=clip.left-.5&&r.right<=clip.right+.5&&
      el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))seen.push(m.index);
   }
   stats.push({text:n.data,total,min,max,seen});
  }
  return {header:head.getBoundingClientRect().toJSON(),clip,stats,outer:d.scrollTop,outerMax:d.scrollHeight-d.clientHeight,
   inner:e.scrollTop,innerMax:e.scrollHeight-e.clientHeight,client:e.clientHeight,body:d.querySelector(".kb-body").clientHeight,
   overflow:Math.max(d.scrollWidth-d.clientWidth,e.scrollWidth-e.clientWidth),y:getComputedStyle(d).overflowY};
 });
 const first=await sample(),seen=first.stats.map(s=>new Set(s.seen));let current=first,outerGesture=null;
 assert.deepEqual(first.stats.map(s=>s.total),[14,17]);
 assert.ok(first.stats.every(s=>s.min>0)&&first.outer<=1);
 if(needsOuter){
  const cursor=await p.locator("#knowledge-refresh").evaluate(el=>{const r=el.getBoundingClientRect(),d=el.closest("#knowledge"),b=d.getBoundingClientRect(),x=r.x+r.width/2,y=Math.max(b.top+1,Math.min(b.bottom-1,r.y+r.height/2));return {x,y,hit:el.contains(document.elementFromPoint(x,y))};});
  assert.ok(cursor.hit,JSON.stringify(cursor));
  await p.mouse.move(cursor.x,cursor.y);await p.mouse.wheel(0,600);await p.waitForFunction(()=>gestures.length>=1);
  outerGesture=await p.evaluate(()=>gestures[0]);assert.ok(outerGesture.trusted&&outerGesture.delta===600);
  if(first.y==="auto"&&first.outerMax>1)await p.waitForFunction(()=>{const d=document.querySelector("#knowledge");return d.scrollTop>=d.scrollHeight-d.clientHeight-1;},{},{timeout:2500});
  await settle();current=await sample();
  current.stats.forEach((s,i)=>s.seen.forEach(j=>seen[i].add(j)));
 }else assert.ok(first.outerMax<=1,JSON.stringify(first));
 const exposed=current;
 for(let i=0;i<35&&seen.some((v,j)=>v.size<current.stats[j].total);i++){
  const room=current.clip.bottom-current.clip.top;if(room<4)break;
  const index=seen.findIndex((v,j)=>v.size<current.stats[j].total),x=(current.clip.left+current.clip.right)/2,y=(current.clip.top+current.clip.bottom)/2;
  const target=await p.evaluate(({index,seen})=>{
   const n=document.querySelector("#knowledge-detail").querySelectorAll("h3,.kb-text")[index].firstChild,next=[...n.data.matchAll(/\S/gu)].find(m=>!seen.includes(m.index)),range=new Range();range.setStart(n,next.index);range.setEnd(n,next.index+next[0].length);const r=range.getBoundingClientRect();return r.y+r.height/2;
  },{index,seen:[...seen[index]]});
  const old=current.inner,delta=room<current.stats[index].max?24:Math.round(target-y);
  if(!delta||delta>0&&current.inner>=current.innerMax-1||delta<0&&current.inner<=0)break;
  await p.mouse.move(x,y);await p.mouse.wheel(0,delta);
  try{await p.waitForFunction(old=>Math.abs(document.querySelector("#knowledge-detail").scrollTop-old)>.5,old,{timeout:1500});}catch{break;}
  await settle();current=await sample();current.stats.forEach((s,j)=>s.seen.forEach(k=>seen[j].add(k)));
 }
 const counts=seen.map((s,i)=>({total:current.stats[i].total,seen:s.size}));
 console.log("KNOWLEDGE_DOCK_APERTURE",JSON.stringify({width,height,paneH,sideW,scale,dir,needsOuter,first,exposed,tail:current,counts,outerGesture}));
 assert.ok(first.overflow<=1&&current.overflow<=1);
 if(needsOuter)assert.ok(exposed.outer>0&&exposed.outer>=exposed.outerMax-1&&current.outer===exposed.outer);
 assert.deepEqual(counts,[{total:14,seen:14},{total:17,seen:17}]);
 // Native forward/reverse Tab recovers the exact commands after reading.
 const back=p.locator("#knowledge-back"),refresh=p.locator("#knowledge-refresh"),close=p.locator("#knowledge-close");
 await back.focus();await p.keyboard.press("Tab");
 const hit=l=>l.evaluate(e=>{const r=e.getBoundingClientRect(),d=e.closest("#knowledge"),b=d.getBoundingClientRect();return e===document.activeElement&&e.matches(":focus-visible")&&r.width>0&&r.height>0&&r.top>=Math.max(0,b.top)-.5&&r.bottom<=Math.min(innerHeight,b.bottom)+.5&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));});
 assert.ok(await hit(refresh));await p.keyboard.press("Tab");assert.ok(await hit(close));await p.keyboard.press("Shift+Tab");assert.ok(await hit(refresh));await p.keyboard.press("Shift+Tab");assert.ok(await hit(back));
 const gesture=await p.evaluate(()=>({events:gestures,activations}));
 assert.deepEqual(gesture.activations,[]);assert.deepEqual(requests,[]);assert.ok(gesture.events.every(e=>e.trusted));
});

// The same physical dock floor must leave the native search field and its
// filter controls readable when no selected reference is displayed.
for(const [scale,needsOuter] of [[3,true],[1,false]])for(const dir of ["ltr","rtl"])
test("Knowledge dock Browse field "+scale+" "+dir,async t=>{
 const p=await browser.newPage({viewport:{width:980,height:250},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
 t.after(()=>p.close());const requests=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html dir="'+dir+'"><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style></head><body><button hidden id="open-knowledge"></button>'+markup("knowledge")+markup("detail")+'</body></html>');
 await p.evaluate(async ({ui,source})=>{
  const chat=document.querySelector("#detail");
  chat.dataset.side="knowledge";chat.classList.add("sized");chat.style.setProperty("--chat-height","200px");chat.style.setProperty("--chat-width","900px");chat.style.setProperty("--knowledge-width","396px");
  chat.querySelector("#chat-side").hidden=false;chat.querySelector("#person-more").hidden=true;chat.querySelector("#side-knowledge").hidden=false;
  chat.querySelector("#chat").hidden=false;chat.querySelector("#person").textContent="Casey";chat.showModal();
  // Native Tab can clip Search on the way back from a filter. Run the actual
  // local handlers and controls, with a single in-memory read and no transport.
  const moduleURL=text=>URL.createObjectURL(new Blob([text],{type:"text/javascript"}));
  const helpers=moduleURL(ui),reader=moduleURL(source.replace('"./ui.js"',JSON.stringify(helpers)));
  const {knowledge}=await import(reader);
  URL.revokeObjectURL(reader);URL.revokeObjectURL(helpers);
  window.reads=[];
  const item={key:"note:7",kind:"note",title:"Reference notes",byline:"Reader",timestamp:1800000000,summary:"Compare the report.",scope:"Studio",revision:1,evidence:[]};
  knowledge({allowed:()=>true,thread:()=>1,dock:()=>true,api:async(op,body)=>{
   reads.push([op,body]);return {items:[item],total:1,before:"",disputed:0};
  }}).find();
 },{ui:read("ui.js"),source:read("knowledge.js")});
 await p.locator("#knowledge-list .kb-card").waitFor({state:"attached"});
 await p.evaluate(scale=>{
  const box=document.querySelector("#knowledge"),q=s=>box.querySelector(s);
  box.querySelector("#knowledge-refresh").focus({preventScroll:true});
  const els=[box,...box.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));
  els.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
  window.gestures=[];window.activations=[];
  box.addEventListener("wheel",e=>gestures.push({trusted:e.isTrusted,delta:e.deltaY}),{capture:true,passive:true});
  for(const type of ["click","submit","input","change"])box.addEventListener(type,e=>{activations.push(type);e.preventDefault();});
  box.scrollTop=0;q(".kb-browser").scrollTop=0;
 },scale);
 const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 await settle();
 const sample=()=>p.evaluate(()=>{
  const box=document.querySelector("#knowledge"),browser=box.querySelector(".kb-browser"),field=box.querySelector("#knowledge-search"),filter=box.querySelector("#knowledge-filters button"),r=field.getBoundingClientRect(),f=filter.getBoundingClientRect(),b=box.getBoundingClientRect(),n=browser.getBoundingClientRect();
  const top=Math.max(0,b.top+box.clientTop,n.top+browser.clientTop),bottom=Math.min(innerHeight,b.top+box.clientTop+box.clientHeight,n.top+browser.clientTop+browser.clientHeight);
  const left=Math.max(0,b.left+box.clientLeft,n.left+browser.clientLeft),right=Math.min(innerWidth,b.left+box.clientLeft+box.clientWidth,n.left+browser.clientLeft+browser.clientWidth);
  const full=(e,x)=>x.top>=top-.5&&x.bottom<=bottom+.5&&x.left>=left-.5&&x.right<=right+.5&&e.contains(document.elementFromPoint(x.x+x.width/2,x.y+x.height/2));
  return {body:browser.clientHeight,field:r.height,outer:box.scrollTop,outerMax:box.scrollHeight-box.clientHeight,inner:browser.scrollTop,innerMax:browser.scrollHeight-browser.clientHeight,clip:{top,bottom,left,right},
   fullField:full(field,r),fullFilter:full(filter,f),activeField:document.activeElement===field&&field.matches(":focus-visible"),activeFilter:document.activeElement===filter&&filter.matches(":focus-visible"),y:getComputedStyle(box).overflowY};
 });
 const first=await sample();
 if(needsOuter){
  const point=await p.locator("#knowledge-refresh").evaluate(e=>{const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
  assert.ok(point.hit);await p.mouse.move(point.x,point.y);await p.mouse.wheel(0,500);await p.waitForFunction(()=>gestures.length>=1);
  if(first.y==="auto"&&first.outerMax>1)await p.waitForFunction(()=>{const e=document.querySelector("#knowledge");return e.scrollTop>=e.scrollHeight-e.clientHeight-1;},{},{timeout:2500});
 }
 await settle();const exposed=await sample();
 // Native Tab from Close into Search, then into its first filter.
 await p.locator("#knowledge-close").focus();await p.keyboard.press("Tab");await settle();
 const searching=await sample();await p.keyboard.press("Tab");await settle();const filtering=await sample();
 console.log("KNOWLEDGE_DOCK_BROWSE",JSON.stringify({scale,dir,first,exposed,searching,filtering}));
 if(needsOuter)assert.ok(exposed.outer>0&&exposed.outer>=exposed.outerMax-1);
 else assert.ok(first.outerMax<=1&&first.outer===0);
 assert.ok(searching.fullField&&searching.activeField,JSON.stringify(searching));
 assert.ok(filtering.fullFilter&&filtering.activeFilter,JSON.stringify(filtering));
 await p.keyboard.press("Shift+Tab");await settle();const returned=await sample();
 assert.ok(returned.fullField&&returned.activeField,JSON.stringify(returned));
 const gesture=await p.evaluate(()=>({events:gestures,activations}));
 assert.deepEqual(await p.evaluate(()=>reads),[["knowledge",null]]);
 assert.deepEqual(gesture.activations,[]);assert.deepEqual(requests,[]);assert.ok(gesture.events.every(e=>e.trusted));
});
