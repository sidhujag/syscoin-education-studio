// Actual detached Inbox panel, synthetic heads, no API or notification operations.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core"),read=f=>fs.readFileSync(path.resolve(__dirname,"../portal",f),"utf8");
const ui=read("ui.js"),src=read("inbox.js"),css=read("style.css"),dialog=read("index.html").match(/<dialog id="chat-inbox"[\s\S]*?<\/dialog>/)[0];
const fixture=ui.replace(/\bexport /g,"")+"\n"+src.replace(/^import .*\n/m,"").replace(/\bexport /g,"")+"\nwindow.panel=inboxPanel({api:()=>{throw Error('Unexpected API')},owner:()=>true,name:()=>\"Fictional reader\",open:()=>{throw Error('Unexpected activation')},reading:()=>null,canSwitch:()=>true,refresh:()=>{},version:()=>0});";
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,height,outer,y] of [[320,180,20,1052],[320,240,0,1020],[320,340,0,1052],[1180,340,0,1052]])for(const mode of ["stationary","newer wheel"])test("Inbox reconnect retains a surviving exact marker "+width+"x"+height+" "+mode,async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><button id="open-inbox">Inbox</button><small id="work-count"></small><small id="inbox-count"></small><span id="rail-stale"></span><span id="rail-priority"></span><span id="rail-summary"></span><div id="messages"></div>'+dialog);
 await p.addScriptTag({content:fixture});
 await p.evaluate(({outer,y})=>{
   const list=document.querySelector("#inbox-items"),d=list.closest("dialog"),close=document.querySelector("#inbox-close");
   const latest=Array.from({length:48},(_,i)=>({thread:"group:"+(i+1),id:150-i,title:"Fictional review "+(i+1),sender:"eng",count:1,kind:"mention"}));
   panel.update({latest,unread:latest.length});d.showModal();close.focus({preventScroll:true});panel.stale(true);d.scrollTop=outer;list.scrollTop=y;
   window.geometry=()=>{
     const b=list.getBoundingClientRect(),r=d.getBoundingClientRect(),clip={top:Math.max(0,b.top+list.clientTop,r.top+d.clientTop),bottom:Math.min(innerHeight,b.bottom-list.clientTop,r.bottom-d.clientTop),left:Math.max(0,b.left+list.clientLeft,r.left+d.clientLeft),right:Math.min(innerWidth,b.left+list.clientLeft+list.clientWidth,r.left+d.clientLeft+d.clientWidth)};
     const rows=[...list.querySelectorAll("[data-thread]")].map(e=>{
       const a=e.getBoundingClientRect(),top=Math.max(clip.top,a.top),bottom=Math.min(clip.bottom,a.bottom),left=Math.max(clip.left,a.left),right=Math.min(clip.right,a.right);
       return {id:e.dataset.thread,top:a.top,bottom:a.bottom,hit:top<bottom&&left<right&&e.contains(document.elementFromPoint((left+right)/2,(top+bottom)/2))};
     }).filter(r=>r.hit);
     return {clip,scroll:list.scrollTop,outer:d.scrollTop,active:document.activeElement.id,rows};
   };
 },{outer,y});
 const geometry=()=>p.evaluate(()=>geometry());
 const setStale=async value=>{
   const chosen=await geometry();assert.ok(chosen.rows.length&&chosen.scroll>0,JSON.stringify(chosen));
   await p.evaluate(value=>panel.stale(value),value);await p.waitForTimeout(80);
   const actual=await geometry(),survivors=chosen.rows.filter(r=>r.bottom>actual.clip.top&&r.top<actual.clip.bottom);
   assert.equal(actual.active,"inbox-close");assert.equal(actual.outer,chosen.outer);
   assert.ok(survivors.length&&survivors.some(r=>actual.rows.some(a=>a.id===r.id&&Math.abs(a.top-r.top)<=1)),JSON.stringify({value,chosen,actual}));
 };
 if(mode==="stationary"){await setStale(false);await setStale(true);}
 else for(const delta of [500,260,350]){
   const chosen=await geometry();
   const expected=await p.evaluate(({y,delta})=>{
     const list=document.querySelector("#inbox-items"),end=Math.min(list.scrollHeight-list.clientHeight,y+delta);
     const guard=new AbortController();let wheel=false;window.reconnectWheelEnded=false;
     list.addEventListener("wheel",e=>{if(e.isTrusted&&Math.sign(e.deltaY)===Math.sign(delta))wheel=true;},{capture:true,passive:true,signal:guard.signal});
     list.addEventListener("scrollend",e=>{
       if(e.isTrusted&&wheel&&Math.abs(list.scrollTop-end)<=1){window.reconnectWheelEnded=true;guard.abort();}
     },{signal:guard.signal});
     return end;
   },{y:chosen.scroll,delta});
   assert.ok(expected>chosen.scroll,"The fixture must have room for a newer wheel movement");
   await p.mouse.move((chosen.clip.left+chosen.clip.right)/2,(chosen.clip.top+chosen.clip.bottom)/2);
   await p.mouse.wheel(0,delta);
   // The native wheel may still be moving after a fixed delay, especially in WebKit.
   await p.waitForFunction(()=>window.reconnectWheelEnded);
   await setStale(false);await setStale(true);
 }
 assert.deepEqual(requests,[]);
});
