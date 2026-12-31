// Literal Inbox cleanup disclosure presentation only. No app scripts,
// checkboxes, action handlers, records, activation or external requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const root=path.resolve(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(root,name),"utf8");
const css=read("style.css"),html=read("index.html").match(/<dialog id="chat-inbox"[\s\S]*?<\/dialog>/)[0],source=read("inbox.js");
for(const label of ['node("summary","","Quiet channels ("+rows.length+")")','node("summary","","Empty archives ("+total+")")','section.append(archives)','section.append(quietGroups(quiet,execute))'])assert.ok(source.includes(label),label);
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const needle="\n /* Reserve a pixel for fractional native summary hit edges. */\n #cleanup-results>details>summary{min-height:45px;align-content:center}";
const old=css.replace(needle,"");
const matrix=[];
for(const [w,h] of [[320,480],[568,340],[1180,640]])for(const dir of ["ltr","rtl"])for(const touch of [false,true])for(const scale of [1,2])matrix.push([w,h,dir,touch,scale]);
for(const [width,height,dir,touch,scale] of matrix)test("Inbox nested disclosure native touch "+[width,height,dir,touch?"coarse":"fine",scale+"x"].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",hasTouch:touch,reducedMotion:"reduce"}),requests=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 t.after(async()=>{await p.close();assert.deepEqual(requests,[])});
 const opened=dir==="rtl",details=(id,label,description)=>'<details id="'+id+'"'+(opened?' open':'')+'><summary>'+label+'</summary><p>'+description+'</p></details>';
 const content=html.replace('<details id="organize">','<details id="organize" open>').replace('<div id="cleanup-results"></div>','<div id="cleanup-results">'+
   details("empty-archives","Empty archives (2)","Archived conversations available for review.")+
   details("quiet-channels","Quiet channels (3)","Quiet conversations available for review.")+'</div>');
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style id="theme">'+css+'</style>'+content+'</html>');
 await p.evaluate(scale=>{
   const d=document.querySelector("#chat-inbox"),nodes=[d,...d.querySelectorAll("*")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
   if(scale!==1)nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
   d.showModal();window.activations=0;document.addEventListener("click",e=>{window.activations++;e.preventDefault();e.stopImmediatePropagation()},{capture:true});
 },scale);
 assert.equal(await p.evaluate(()=>matchMedia("(any-pointer:coarse)").matches),touch);
 const ids=["organize","empty-archives","quiet-channels"];
 async function measure(){
  const results={};
  for(const id of ids){
   const summary=p.locator("#"+id+">summary");await summary.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
   results[id]=await summary.evaluate(e=>{
    const d=e.closest("dialog"),b=d.getBoundingClientRect(),r=e.getBoundingClientRect(),clip={left:b.left+d.clientLeft,right:b.left+d.clientLeft+d.clientWidth,top:b.top+d.clientTop,bottom:b.top+d.clientTop+d.clientHeight};
    const hit=(x,y)=>e.contains(document.elementFromPoint(x,y)),x=r.x+r.width/2,y=r.y+r.height/2;
    let first=null,last=null,run=0;
    for(let yy=Math.ceil(clip.top-.5)+.5;yy<clip.bottom;yy+=1){
     if(hit(x,yy)){if(first===null)first=yy;last=yy;run++;}else if(first!==null)break;
    }
    const n=e.firstChild,range=new Range();let count=0,glyphs=0;
    for(const m of n.data.matchAll(/\S/gu)){
     range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);
     const boxes=[...range.getClientRects()].filter(q=>q.width>0&&q.height>0);count++;
     if(boxes.length===1){const q=boxes[0];if(q.left>=Math.max(r.left,clip.left)-.6&&q.right<=Math.min(r.right,clip.right)+.6&&q.top>=Math.max(r.top,clip.top)-.6&&q.bottom<=Math.min(r.bottom,clip.bottom)+.6&&hit(q.x+q.width/2,q.y+q.height/2))glyphs++;}
    }
    const style=getComputedStyle(e);
    return {text:e.textContent,open:e.parentElement.open,display:style.display,marker:style.listStyleType,w:r.width,h:r.height,
      relative:[r.x-b.x,r.y-b.y+d.scrollTop],run,first,last,full:r.left>=clip.left-.6&&r.right<=clip.right+.6&&r.top>=clip.top-.6&&r.bottom<=clip.bottom+.6,
      edges:[[r.left+1.5,y],[r.right-1.5,y],[x,r.top+1.5],[x,r.bottom-1.5]].every(([x,y])=>hit(x,y)),count,glyphs,overflow:d.scrollWidth-d.clientWidth};
   });
  }return results;
 }
 async function focusOrder(){
  await p.locator("#inbox-notify").focus();
  for(const id of ids){await p.keyboard.press("Tab");assert.ok(await p.locator("#"+id+">summary").evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")&&getComputedStyle(e).outlineStyle!=="none"),id);}
  for(const id of ids.slice(0,-1).reverse()){await p.keyboard.press("Shift+Tab");assert.ok(await p.locator("#"+id+">summary").evaluate(e=>e===document.activeElement),id);}
  await p.keyboard.press("Shift+Tab");assert.ok(await p.locator("#inbox-notify").evaluate(e=>e===document.activeElement));
 }
 // Equal candidate and reconstructed parent on fine pointer. Actual hit
 // run at physical pixel centers (not merely declared minimum height).
 await p.evaluate(s=>document.querySelector("#theme").textContent=s,old);
 const a=await measure();await focusOrder();
 await p.evaluate(s=>document.querySelector("#theme").textContent=s,css);
 const b=await measure();await focusOrder();
 console.log("INBOX_NESTED_TOUCH",JSON.stringify({width,height,dir,touch,scale,a,b}));
 for(const id of ids){
  assert.deepEqual([b[id].text,b[id].open,b[id].display,b[id].marker],[a[id].text,a[id].open,a[id].display,a[id].marker]);
  assert.ok(b[id].full&&b[id].edges&&b[id].count>0&&b[id].glyphs===b[id].count&&b[id].overflow<=1,JSON.stringify(b[id]));
  if(touch)assert.ok(b[id].h>=44&&b[id].run>=44,JSON.stringify(b[id]));
  else assert.deepEqual(b[id],a[id]);
  if(touch&&scale===1&&id!=="organize")assert.ok(a[id].h<44&&a[id].run<44,JSON.stringify(a[id]));
 }
 assert.equal(await p.evaluate(()=>window.activations),0);
 assert.equal(await p.locator("#organize").evaluate(e=>e.open),true);
});
