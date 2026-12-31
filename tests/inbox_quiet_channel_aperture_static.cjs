// Source-rendered fictional quiet channels and empty archives: detached review only; no
// archive or selection action, no live requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {test,before,after}=require("node:test"),{chromium,webkit}=require("playwright-core");
const portal=path.join(__dirname,"../portal"),read=n=>fs.readFileSync(path.join(portal,n),"utf8");
const css=read("style.css"),html=read("index.html").match(/<dialog id="chat-inbox"[\s\S]*?<\/dialog>/)[0],source=read("inbox.js");
const renderer=source.slice(source.indexOf("  function groupChecks("),source.indexOf("  async function review("));
for(const key of ['row.title','row.group_id','row.preview','list.id="quiet-list"','panel.dataset.cleanupKind="quiet"','panel.id="empty-archives"'])assert.ok(renderer.includes(key));
const ui="data:text/javascript;base64,"+Buffer.from(read("ui.js")).toString("base64");
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>{browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH});});
after(async()=>browser?.close());

for(const kind of ['Quiet channel','Empty archive'])
for(const [width,height,scale] of [[320,118,3],[568,118,3],[320,140,3],[320,118,2],[320,640,1],[1180,640,1]])
for(const dir of ["ltr","rtl"])test(kind+" target reader "+[width,height,scale,dir].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+html+'</html>');
 await p.evaluate(async({ui,renderer,scale,kind})=>{
  const {node,memberDisplayName}=await import(ui),{quietGroups,emptyArchives}=Function("node","memberDisplayName","name","version",renderer+";return {quietGroups,emptyArchives};")(node,memberDisplayName,id=>id,()=>{throw Error("unexpected write version")});
  const dialog=document.querySelector("#chat-inbox"),shell=dialog.querySelector("#organize"),results=shell.querySelector("#cleanup-results");
  const rows=[{key:"fictional-1",title:"Release checks",group_id:"83",sender:"Casey",preview:"Evidence ready."},{key:"fictional-2",title:"Incident review",group_id:"93",sender:"Riley",preview:"Report checked."}];
  const execute=()=>{throw Error("cleanup not allowed")};
  const panel=kind==="Quiet channel"?quietGroups(rows,execute):emptyArchives({rows,total:rows.length,stopped:true,digest:"fictional"},execute);
  panel.open=true;shell.open=true;results.append(panel);
  const els=[dialog,...dialog.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));
  els.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");dialog.showModal();
  window.gestures=[];window.activations=[];
  dialog.addEventListener("wheel",e=>gestures.push({trusted:e.isTrusted,delta:e.deltaY,list:e.target.closest("#cleanup-results>details>div")!==null}),{capture:true,passive:true});
  for(const type of ["click","submit","input","change"])dialog.addEventListener(type,e=>{activations.push(type);e.preventDefault();e.stopImmediatePropagation();},true);
  dialog.scrollTop=0;dialog.querySelector("#cleanup-results>details>div").scrollTop=0;
 },{ui,renderer,scale,kind});
 const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 await settle();
 const sample=()=>p.evaluate(()=>{
  const d=document.querySelector("#chat-inbox"),list=d.querySelector("#cleanup-results>details>div"),r=list.getBoundingClientRect(),b=d.getBoundingClientRect(),
   outer={left:Math.max(0,b.left+d.clientLeft),right:Math.min(innerWidth,b.left+d.clientLeft+d.clientWidth),top:Math.max(0,b.top+d.clientTop),bottom:Math.min(innerHeight,b.top+d.clientTop+d.clientHeight)},
   clip={left:Math.max(outer.left,r.left+list.clientLeft),right:Math.min(outer.right,r.left+list.clientLeft+list.clientWidth),
    top:Math.max(outer.top,r.top+list.clientTop),bottom:Math.min(outer.bottom,r.top+list.clientTop+list.clientHeight)};
  const stats=[...list.querySelectorAll("strong,small")].map(el=>{
   const n=el.firstChild,seen=[];let total=0,min=Infinity,max=0;
   for(const m of n.data.matchAll(/\S/gu)){
    const range=new Range();range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);const g=range.getBoundingClientRect();
    total++;min=Math.min(min,g.height);max=Math.max(max,g.height);
    if(g.width>0&&g.height>0&&g.top>=clip.top-.5&&g.bottom<=clip.bottom+.5&&g.left>=clip.left-.5&&g.right<=clip.right+.5&&
      el.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)))seen.push(m.index);
   }
   return {text:n.data,total,min,max,seen};
  });
  return {outer,clip,list:r.toJSON(),client:list.clientHeight,inner:list.scrollTop,innerMax:list.scrollHeight-list.clientHeight,
   outerTop:d.scrollTop,outerMax:d.scrollHeight-d.clientHeight,stats,spill:Math.max(d.scrollWidth-d.clientWidth,list.scrollWidth-list.clientWidth)};
 });
 const before=await sample(),seen=before.stats.map(s=>new Set(s.seen));
 // Native wheel over the dialog's unobscured inline padding places the list
 // in its physical viewport. No programmatic scroll is used during reading.
 const point=await p.locator("#chat-inbox").evaluate(e=>{
  const r=e.getBoundingClientRect(),left=r.left+e.clientLeft,right=left+e.clientWidth,y=r.top+e.clientTop+e.clientHeight/2;
  // The scrollbar and controls can cover one edge in either direction.
  for(const x of [left+3,right-3])if(document.elementFromPoint(x,y)===e)return {x,y};
 });
 assert.ok(point,"Dialog must have an exposed native wheel target");
 // Wheel delivery can precede its final scroll offset by several frames.
 const wheel=async(selector,x,y,delta,start,max)=>{
  const end=Math.min(max,Math.max(0,start+delta));
  await p.mouse.move(x,y);await p.mouse.wheel(0,delta);
  await p.waitForFunction(({selector,end})=>Math.abs(document.querySelector(selector).scrollTop-end)<=1,
    {selector,end},{timeout:2500});
  await settle();
 };
 const delta=Math.round((before.list.top+before.list.bottom-before.outer.top-before.outer.bottom)/2);
 if(delta){
  await wheel("#chat-inbox",point.x,point.y,delta,before.outerTop,before.outerMax);
  await p.waitForFunction(()=>gestures.length>=1);
 }
 let current=await sample(),exposed=current;
 current.stats.forEach((s,i)=>s.seen.forEach(j=>seen[i].add(j)));
 const targetFor=({index,done})=>{
  const el=document.querySelector("#cleanup-results>details>div").querySelectorAll("strong,small")[index],n=el.firstChild,next=[...n.data.matchAll(/\S/gu)].find(m=>!done.includes(m.index));
  const range=new Range();range.setStart(n,next.index);range.setEnd(n,next.index+next[0].length);const r=range.getBoundingClientRect();return r.y+r.height/2;
 };
 // Each unobserved line is moved by native wheel to its measured aperture
 // center. Skip an impossible taller glyph rather than count partial paint.
 for(let i=0;i<70;i++){
  const room=current.clip.bottom-current.clip.top;
  const index=seen.findIndex((s,j)=>s.size<current.stats[j].total&&current.stats[j].max<=room+.5);
  if(index<0||room<4)break;
  const x=(current.clip.left+current.clip.right)/2,y=(current.clip.top+current.clip.bottom)/2;
  const target=await p.evaluate(targetFor,{index,done:[...seen[index]]}),old=current.inner,move=Math.round(target-y);
  if(!move||move>0&&current.inner>=current.innerMax-1||move<0&&current.inner<=0)break;
  await wheel("#cleanup-results>details>div",x,y,move,old,current.innerMax);
  current=await sample();current.stats.forEach((s,j)=>s.seen.forEach(k=>seen[j].add(k)));
 }
 const counts=seen.map((s,i)=>({text:current.stats[i].text,total:current.stats[i].total,seen:s.size}));
 const checks=p.locator("#cleanup-results>details>div input");
 assert.deepEqual(await checks.evaluateAll(nodes=>nodes.map(e=>[e.value,e.checked,e.disabled])),[["fictional-1",false,false],["fictional-2",false,false]]);
 // Exact checkbox targets remain native keyboard reachable in both orders.
 await checks.nth(0).focus();
 const targetHit=l=>l.evaluate(e=>{const r=e.getBoundingClientRect();return e===document.activeElement&&e.matches(":focus-visible")&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));});
 const first=await targetHit(checks.nth(0));await p.keyboard.press("Tab");const second=await targetHit(checks.nth(1));await p.keyboard.press("Shift+Tab");const returned=await targetHit(checks.nth(0));
 console.log("QUIET_CHANNEL_APERTURE",JSON.stringify({kind,width,height,scale,dir,before,exposed,tail:current,counts,first,second,returned}));
 assert.ok(first&&second&&returned);
 assert.ok(counts.every(s=>s.total>0&&s.seen===s.total),JSON.stringify(counts));
 assert.ok(before.spill<=1&&current.spill<=1);
 const gesture=await p.evaluate(()=>({events:gestures,activations}));assert.ok(gesture.events.every(e=>e.trusted));assert.deepEqual(gesture.activations,[]);assert.deepEqual(requests,[]);
});
