// Detached, fictional channel rows and roster labels. Native paint, reading
// geometry, keyboard focus and scrolling; no app, connection or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const {rasterChange}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal"),read=n=>fs.readFileSync(path.join(portal,n),"utf8");
const css=[read("style.css"),read("portraits.css")].join("\n"),nav=read("chat-nav.js");
assert.match(nav,/const name=node\("span","rail-name",channelName\)/);
assert.match(nav,/copy\.append\(name,identity\);b\.append\(copy\)/);
const unread=nav.match(/  function updateUnread\(b,row,person,detail\)\{[\s\S]*?\n  \}/)?.[0];
assert.ok(unread,"actual unread badge projection");
assert.match(unread,/if\(unread\)\{\s*if\(badge\)statusText\(badge,String\(count\)\);\s*else b\.append\(node\("span","count",count\)\);\s*\}else badge\?\.remove\(\);/);
assert.match(nav,/updateUnread\(b,row,person,detail\);\s*b\.onclick=/);
const rail=read("index.html").match(/<aside id="chat-rail"[\s\S]*?<\/aside>/)[0]
 .replace('aria-label="Chats" hidden','aria-label="Chats"').replace(/(<img) src="[^"]+"/g,"$1");
const icon='<svg width="19" height="19" aria-hidden="true" viewBox="0 0 24 24"><path d="M10 3 6 21M18 3l-4 18M3 9h18M2 15h18"/></svg>';
const channel=(id,label,count,current=false)=>'<button type="button" id="'+id+'" class="rail-link"'+(current?' aria-current="true"':'')+(count?' aria-label="'+label+', '+count+' unread"':'')+'>'+icon+'<span class="rail-name" dir="auto">'+label+'</span>'+(count?'<span class="count">'+count+'</span>':'')+'</button>';
const contact='<button id="contact" type="button" class="rail-link" aria-label="Maya, Guide, 99+ unread"><span class="rail-face" aria-hidden="true">M</span><span class="rail-contact-name"><span class="rail-name">Maya</span><small class="rail-contact-detail">Guide</small></span><span class="count">99+</span></button>';
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const targetIDs=["design","arabic","contact","plain"];
async function render(t,width,dir,scale,forced,touch){
 const p=await browser.newPage({viewport:{width,height:640},offline:true,serviceWorkers:"block",reducedMotion:"reduce",forcedColors:forced?"active":"none",hasTouch:touch});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});t.after(()=>assert.deepEqual(requests,[]));
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="detail" class="'+(width<860?'rail-only':'with-rail')+'">'+rail+'<div class="chat-head"></div><div id="chat-body"></div></dialog></html>');
 await p.evaluate(({scale,channels,contact})=>{
  document.querySelector("dialog").showModal();document.activeElement?.blur();
  document.getElementById("rail-channels").innerHTML=channels;
  document.getElementById("rail-dms").innerHTML=contact;
  const elements=[...document.querySelectorAll("#chat-rail,#chat-rail *")].filter(e=>e instanceof HTMLElement),sizes=elements.map(e=>parseFloat(getComputedStyle(e).fontSize));
  if(scale!==1)elements.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
 },{scale,channels:channel("design","Design","99+",true)+channel("arabic","تصميم","25")+channel("plain","UX",""),contact});
 return p;
}
const geometry=p=>p.evaluate(ids=>{
 const box=e=>e.getBoundingClientRect().toJSON(),lines=e=>{const q=new Range();q.selectNodeContents(e);return [...q.getClientRects()].filter(r=>r.width&&r.height).map(r=>r.toJSON());};
 const relative=(r,b)=>({left:r.left-b.left,right:r.right-b.left,top:r.top-b.top,bottom:r.bottom-b.top,width:r.width,height:r.height});
 return ids.map(id=>{const b=document.getElementById(id),br=box(b),n=b.querySelector(".rail-name"),c=b.querySelector(".count"),d=b.querySelector(".rail-contact-detail"),m=b.firstElementChild,fields=[n,d,c].filter(Boolean);
  return{id,display:getComputedStyle(b).display,wrap:getComputedStyle(b).flexWrap,row:{width:br.width,height:br.height},mark:relative(box(m),br),fields:fields.map(e=>({text:e.textContent,box:relative(box(e),br),lines:lines(e).map(r=>relative(r,br))})),selected:b.getAttribute("aria-current"),marker:getComputedStyle(b,"::before").borderInlineStartWidth,dir:getComputedStyle(b).direction};
 });
},targetIDs);
const within=(r,b)=>r.left>=b.left-.6&&r.right<=b.right+.6&&r.top>=b.top-.6&&r.bottom<=b.bottom+.6;
const disjoint=(a,b)=>Math.min(a.right,b.right)<=Math.max(a.left,b.left)+.5||Math.min(a.bottom,b.bottom)<=Math.max(a.top,b.top)+.5;
async function reachable(p,id){
 return p.evaluate(id=>{
  const b=document.getElementById(id),rail=document.getElementById("chat-rail"),scroller=document.getElementById("rail-scroll"),dialog=document.querySelector("dialog");
  const fields=[...b.querySelectorAll(".rail-name,.rail-contact-detail,.count")];let total=0,complete=0,hit=0;
  for(const field of fields){const n=field.firstChild;for(let i=0;i<n.length;i++){
   if(/\s/.test(n.data[i]))continue;
   const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);
   // Reveal each actual glyph in both independently scrolling ancestors.
   // This is geometric exposure, not the trusted wheel test below.
   scroller.scrollTop+=q.getBoundingClientRect().top+q.getBoundingClientRect().height/2-scroller.getBoundingClientRect().top-scroller.clientHeight/2;
   rail.scrollTop+=q.getBoundingClientRect().top+q.getBoundingClientRect().height/2-rail.getBoundingClientRect().top-rail.clientHeight/2;
   const z=q.getBoundingClientRect(),f=field.getBoundingClientRect(),r=b.getBoundingClientRect(),s=scroller.getBoundingClientRect(),a=rail.getBoundingClientRect(),d=dialog.getBoundingClientRect();
   const clip={left:Math.max(0,f.left,r.left,s.left,a.left,d.left),right:Math.min(innerWidth,f.right,r.right,s.right,a.right,d.right),
     top:Math.max(0,f.top,r.top,s.top,a.top,d.top),bottom:Math.min(innerHeight,f.bottom,r.bottom,s.bottom,a.bottom,d.bottom)};
   total++;complete+=Number(z.width>0&&z.height>0&&z.left>=clip.left-.6&&z.right<=clip.right+.6&&z.top>=clip.top-.6&&z.bottom<=clip.bottom+.6);
   hit+=Number(b.contains(document.elementFromPoint(z.left+z.width/2,z.top+z.height/2)));
  }}
  return {id,total,complete,hit,docWidth:document.documentElement.scrollWidth,railWidth:rail.clientWidth,railScroll:rail.scrollWidth};
 },id);
}
for(const [width,scale,forced,touch] of [[860,1,false,false],[960,1,false,false],[1180,1,false,false],[320,1,false,true],[320,2,false,true],[860,2,false,false],[860,3,false,false],[960,2,false,false],[960,3,false,false],[1180,3,false,false],[320,3,false,true],[860,3,true,false]])for(const dir of ["ltr","rtl"])
test("Unread rail name "+[width,scale,forced?"forced":"normal",dir].join(" "),async t=>{
 const p=await render(t,width,dir,scale,forced,touch),actual=await geometry(p);
 const stacked=width>=860&&scale>=2||width===320&&scale===3;
 // Ordinary-sized rows and the unbadged control retain the prior flex shape.
 for(const r of actual){
  const badged=r.id!=="plain";
  for(const field of r.fields){
   assert.ok(field.lines.length&&field.lines.every(g=>within(g,field.box)),JSON.stringify(r));
   assert.ok(field.lines.every(g=>disjoint(g,r.mark)),JSON.stringify(r));
  }
  if(badged){
   const count=r.fields.at(-1);
   assert.ok(r.fields.slice(0,-1).every(f=>f.lines.every(g=>disjoint(g,count.box))),JSON.stringify(r));
   assert.ok(disjoint(r.mark,count.box),JSON.stringify(r));
  }
  assert.equal(r.display,"flex",JSON.stringify(r));
  if(stacked&&badged)assert.ok(r.wrap==="wrap"&&r.fields[0].box.bottom<=r.mark.top+.6,JSON.stringify(r));
 }
 if(forced){
  assert.equal(await p.evaluate(()=>matchMedia("(forced-colors:active)").matches),true);
  const selected=actual[0];assert.equal(selected.selected,"true");assert.equal(selected.marker,"3px");
  assert.ok(dir==="ltr"?selected.fields[0].box.left>=9:selected.fields[0].box.right<=selected.row.width-9,JSON.stringify(selected));
 }
 // Native Tab traversal must find every visible row as a distinct target.
 await p.locator("#rail-home").focus();const found=new Set();
 for(let i=0;i<24&&found.size<targetIDs.length;i++){
  await p.keyboard.press("Tab");
  const active=await p.evaluate(()=>({id:document.activeElement.id,focus:document.activeElement.matches(":focus-visible"),outline:getComputedStyle(document.activeElement).outlineStyle}));
  if(targetIDs.includes(active.id)){assert.ok(active.focus&&active.outline!=="none",JSON.stringify(active));found.add(active.id);}
 }
 assert.equal(found.size,targetIDs.length,[...found].join(","));
 for(const id of targetIDs){const r=await reachable(p,id);assert.ok(r.total>0&&r.complete===r.total&&r.hit===r.total&&r.docWidth<=width&&r.railScroll<=r.railWidth+1,JSON.stringify(r));}
 if(forced){
  // Native system palette can erase authored fills. Isolate the selected
  // marker itself, not the row fill or the separate keyboard outline.
  const row=p.locator("#design");await row.evaluate(e=>e.scrollIntoView({block:"start"}));
  const shot=()=>row.screenshot({animations:"disabled",scale:"css"}),before=await shot();
  const hide=await p.addStyleTag({content:"#design::before{forced-color-adjust:none;border-inline-start-color:transparent!important}"});
  const hidden=await shot(),width=actual[0].row.width;
  // A fractional native screenshot origin can shift the integer raster by one pixel.
  const region={left:dir==="ltr"?3:width-8,right:dir==="ltr"?8:width-3,top:0,bottom:actual[0].row.height};
  const change=await rasterChange(p,before,hidden,region);
  assert.ok(change.sameSize&&!change.alphaChanged&&change.insideChanged>20&&change.insideMaxRGB>32&&change.outsideMaxRGB<32,JSON.stringify(change));
  await hide.evaluate(e=>e.remove());
 }
 if(width===860&&scale===3&&!forced){
  // Trusted wheel on the actual inner scroll pane moves toward a later row.
  await p.locator("#rail-scroll").evaluate(e=>e.scrollTop=0);
  const scroll=p.locator("#rail-scroll");
  await scroll.evaluate(e=>{e.dataset.wheel="0";e.addEventListener("wheel",w=>{if(w.isTrusted&&w.deltaY>0)e.dataset.wheel="1";},{once:true,passive:true});});
  await scroll.hover();await p.mouse.wheel(0,160);
  await p.waitForFunction(()=>{const e=document.getElementById("rail-scroll");return e.dataset.wheel==="1"&&e.scrollTop>30;});
  // Re-expose the channel name and prove the actual paint of its full label,
  // then the count independently. Suppressing only text cannot count its fill.
  for(const selector of ["#design .rail-name","#design .count"]){
   const label=p.locator(selector);
   await label.evaluate(e=>e.scrollIntoView({block:"center"}));
   const shot=()=>label.screenshot({animations:"disabled",scale:"css"}),before=await shot();
   await label.evaluate(e=>e.style.setProperty("-webkit-text-fill-color","transparent","important"));
   const hidden=await shot(),change=await rasterChange(p,before,hidden);
   assert.ok(change.sameSize&&!change.alphaChanged&&change.changed>20&&change.maxRGB>32,JSON.stringify(change));
   await label.evaluate(e=>e.style.removeProperty("-webkit-text-fill-color"));
   const restored=await rasterChange(p,hidden,await shot());
   assert.ok(restored.sameSize&&!restored.alphaChanged&&restored.changed>20&&restored.maxRGB>32,JSON.stringify(restored));
  }
 }
});

for(const dir of ["ltr","rtl"])test("Channel name stays readable when the count clears and returns "+dir,async t=>{
 const p=await render(t,960,dir,3,false,false),row=p.locator("#design");
 const count=await row.locator(".count").elementHandle(),label=await row.getAttribute("aria-label");
 await row.focus();await p.keyboard.press("Tab");await p.keyboard.press("Shift+Tab");
 for(const width of [860,1180,960]){
  await p.setViewportSize({width,height:640});
  for(const unread of [false,true]){
   await row.evaluate((e,{count,label,unread})=>{
    if(unread){e.append(count);e.setAttribute("aria-label",label);}
    else{count.remove();e.removeAttribute("aria-label");}
   },{count,label,unread});
   assert.ok(await row.evaluate(e=>e.matches(":focus-visible")&&e.getAttribute("aria-current")==="true"));
   assert.equal(await row.locator(".count").count(),Number(unread));
   assert.equal(await row.locator(".rail-name").textContent(),"Design");
   const r=await reachable(p,"design");
   assert.ok(r.total>0&&r.complete===r.total&&r.hit===r.total&&r.docWidth<=width&&r.railScroll<=r.railWidth+1,JSON.stringify(r));
  }
 }
});
