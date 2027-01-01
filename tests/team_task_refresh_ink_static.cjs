// Source-shaped ordinary detached Team task list read-only display. Inert fictional captions, no callbacks or requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test,before,after}=require("node:test");
const {chromium}=require("playwright-core");
const css=["style.css","participants.css","knowledge.css","portraits.css","call-media.css","stage.css","team-board.css"].map(n=>fs.readFileSync(path.join(__dirname,"../portal",n),"utf8")).join("\n");
const html=fs.readFileSync(path.join(__dirname,"../portal/index.html"),"utf8");
const markup=html.match(/<dialog id="team-task"[\s\S]*?<\/dialog>/)[0];
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const rows=[["Task","2m ago","Map notes","Accepted","Jo"],["Task","3m ago","Read brief","Completed","Lee"]];
for(const [width,height,scale,dir,scheme,forcedColors] of [[390,760,1,"ltr","light","none"],[390,760,1,"ltr","dark","none"],[1180,800,1,"ltr","light","none"],[1180,800,1,"ltr","dark","none"],[320,760,2,"rtl","light","active"],[320,760,2,"rtl","dark","active"]])test("Pass592 detached Team task card clarity "+[width,height,scale,dir,scheme,forcedColors].join(" "),async t=>{
 const page=await browser.newPage({viewport:{width,height},colorScheme:scheme,forcedColors,reducedMotion:"reduce",offline:true,serviceWorkers:"block"});t.after(()=>page.close());
 const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await page.setContent("<!doctype html><html dir='"+dir+"'><meta name='viewport' content='width=device-width,initial-scale=1'><head><style>"+css+"</style></head><body>"+markup+"</body></html>");
 await page.evaluate(({rows,scale})=>{
  document.getElementById("team-task").showModal();
  const work=document.getElementById("team-task-work");
  work.innerHTML='<form class="task-search"><input type="search" aria-label="Search tasks by title or ID" placeholder="Title or ID" autocomplete="off"><button class="task-action" type="submit">Search</button><span class="sr" role="status"></span></form><div class="task-page"><div class="task-nav"><strong>All tasks</strong><button class="task-refresh" data-work-control="refresh" type="button">Refresh</button></div><div class="task-cards"></div><div class="task-nav"><button data-work-control="path:older:fictional" type="button">Earlier tasks</button></div></div>';
  for(const [i,[kind,age,title,state,person]] of rows.entries()){
   const card=document.createElement("button");card.className="task-card";card.type="button";card.dataset.key="peer:"+(i+1);
   const head=document.createElement("div");head.className="task-byline";const k=document.createElement("span");k.textContent=kind;const time=document.createElement("time");time.textContent=age;time.title="Fictional date";head.append(k,time);
   const name=document.createElement("strong");name.textContent=title;const sub=document.createElement("div");sub.className="task-byline";const badge=document.createElement("span");badge.className="task-state"+(i?" closed":"");badge.textContent=state;const team=document.createElement("span");team.className="task-team";team.textContent=person;sub.append(badge,team);card.append(head,name,sub);work.querySelector(".task-cards").append(card);
  }
  if(scale!==1){const els=[...document.querySelectorAll("#team-task,#team-task *")].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>{e.style.setProperty("font-size",sizes[i]*scale+"px","important");e.style.setProperty("line-height","1.5","important");e.style.setProperty("letter-spacing",".12em","important");e.style.setProperty("word-spacing",".16em","important");});}
 },{rows,scale});
 await page.mouse.move(0,0);
 const selectors=[".task-refresh",".task-card:nth-child(1)",".task-card:nth-child(2)","[data-work-control^=\"path:older:\"]"];
 await page.locator(selectors[1]).focus();await page.keyboard.press("Shift+Tab");
 const paintFailures=[];
 const traversal=[...selectors,...selectors.slice(0,-1).reverse()];
 for(const [i,selector] of traversal.entries()){
  if(i)await page.keyboard.press(i<selectors.length?"Tab":"Shift+Tab");
  const target=page.locator(selector);assert.ok(await target.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
  await page.waitForTimeout(100);
  // At enlarged text a native Tab may land the tall row at the document
  // edge. A deliberate wheel repositions the ordinary reader, never changes focus.
  const landing=await target.boundingBox(),pane=await page.locator("#team-task-work").boundingBox();
  if(scale>1&&(landing.y<pane.y+8||landing.y+landing.height>pane.y+pane.height-8)){
   await page.mouse.move(Math.round(pane.x+pane.width-7),Math.round(pane.y+pane.height/2));
   await page.mouse.wheel(0,Math.round(landing.y+landing.height/2-(pane.y+pane.height/2)));
   await page.waitForTimeout(180);assert.ok(await target.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
   await page.mouse.move(0,0);
  }
  const state=await target.evaluate(e=>{
   const root=e.closest("#team-task"),r=e.getBoundingClientRect(),style=getComputedStyle(e);
   const rgb=v=>(v.match(/[\d.]+/g)||[]).map(Number),lum=x=>x.slice(0,3).map(n=>n/255).map(n=>n<=.04045?n/12.92:((n+.055)/1.055)**2.4).reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0),ratio=(a,b)=>(Math.max(lum(a),lum(b))+.05)/(Math.min(lum(a),lum(b))+.05);
   function bg(el){const layers=[];for(let n=el;n;n=n.parentElement){const c=rgb(getComputedStyle(n).backgroundColor);if(c.length<3)continue;layers.push(c);if((c[3]??1)===1)break;}let b=[255,255,255];for(const c of layers.reverse()){const a=c[3]??1;b=b.map((v,i)=>Math.round(c[i]*a+v*(1-a)));}return b;}
   const labels=[...root.querySelectorAll("#team-task-close,.task-search button,.task-nav strong,.task-refresh,.task-card strong,.task-card .task-byline span,.task-card time,[data-work-control^=\"path:older:\"]")].map(label=>{
    const own=e.contains(label),q=new Range(),w=document.createTreeWalker(label,NodeFilter.SHOW_TEXT),glyphs=[];
    for(let n=w.nextNode();n;n=w.nextNode())for(const m of n.data.matchAll(/\S/gu)){
     q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);
     const fragments=[...q.getClientRects()].filter(g=>g.width>0&&g.height>0).map(g=>({rect:g.toJSON(),hit:label.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))}));
     glyphs.push({char:m[0],fragments,contrast:ratio(rgb(getComputedStyle(n.parentElement).color),bg(n.parentElement))});
    }
    return {own,text:label.textContent,bg:bg(label),glyphs};
   });
   return {rect:r.toJSON(),style:[style.outlineStyle,style.outlineWidth,style.outlineOffset],horizontal:[document.documentElement.scrollWidth-innerWidth,root.scrollWidth-root.clientWidth],labels};
  });
  assert.ok(state.style[0]!=="none"&&parseFloat(state.style[1])>=2);
  assert.ok(state.horizontal.every(x=>x<=1),JSON.stringify(state.horizontal));
  const own=state.labels.filter(l=>l.own);if(selector.includes(".task-card")||selector===".task-refresh"||selector==="[data-work-control^=\"path:older:\"]")assert.ok(own.length&&own.every(l=>l.glyphs.every(g=>g.fragments.length&&g.fragments.every(f=>f.hit))),JSON.stringify(own));
  const paint=await page.screenshot({scale:"css",animations:"disabled"}),prior=await target.evaluate(e=>{const s=e.style.cssText;e.style.setProperty("outline","none","important");return s});
  let bare;try{bare=await page.screenshot({scale:"css",animations:"disabled"});}finally{await target.evaluate((e,v)=>e.style.cssText=v,prior);}
  const ink=await page.evaluate(async ({paint,bare,state})=>{
   const decode=async bytes=>{const im=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"})),canvas=new OffscreenCanvas(im.width,im.height),ctx=canvas.getContext("2d");ctx.drawImage(im,0,0);im.close();return ctx.getImageData(0,0,canvas.width,canvas.height);};
   const f=await decode(paint),b=await decode(bare),pix=(im,x,y)=>Array.from(im.data.slice((y*im.width+x)*4,(y*im.width+x)*4+3)),lum=x=>x.map(v=>v/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4).reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0),ratio=(x,y)=>(Math.max(lum(x),lum(y))+.05)/(Math.min(lum(x),lum(y))+.05),delta=(x,y)=>Math.max(...x.map((v,i)=>Math.abs(v-y[i])));
   const labels=state.labels.map(l=>({text:l.text,own:l.own,glyphs:l.glyphs.map(g=>{
    let original=0,replaced=0;const seen=new Set();
    for(const fragment of g.fragments.filter(x=>x.hit)){const r=fragment.rect;
     // Include every half-open glyph fragment pixel center, including
     // fractional edge pixels; exclude centers outside the viewport.
     for(let y=Math.max(0,Math.ceil(r.top-.5));y<Math.min(f.height,Math.ceil(r.bottom-.5));y++)for(let x=Math.max(0,Math.ceil(r.left-.5));x<Math.min(f.width,Math.ceil(r.right-.5));x++){
      const pos=y*f.width+x;if(seen.has(pos))continue;seen.add(pos);
      const q=pix(b,x,y),p=pix(f,x,y);if(ratio(q,l.bg)>=3){original++;if(delta(q,p)>40)replaced++;}
     }
    }return {char:g.char,original,replaced};
   })}));
   const ring={top:0,bottom:0,left:0,right:0},r=state.rect;
   for(let y=Math.max(0,Math.floor(r.top-6));y<Math.min(f.height,Math.ceil(r.bottom+6));y++)for(let x=Math.max(0,Math.floor(r.left-6));x<Math.min(f.width,Math.ceil(r.right+6));x++){
    const q=pix(b,x,y),p=pix(f,x,y);if(ratio(q,p)<3||delta(q,p)<40)continue;
    if(x>=r.left+r.width*.25&&x<r.right-r.width*.25){if(Math.abs(y-r.top)<6)ring.top++;if(Math.abs(y-r.bottom)<6)ring.bottom++;}
    if(y>=r.top+r.height*.25&&y<r.bottom-r.height*.25){if(Math.abs(x-r.left)<6)ring.left++;if(Math.abs(x-r.right)<6)ring.right++;}
   }
   return {labels,ring};
  },{paint:[...paint],bare:[...bare],state});
  console.log("PASS592_TASK_RASTER "+JSON.stringify({width,height,scale,dir,scheme,forcedColors,selector,state,ink}));
  assert.ok(Object.values(ink.ring).every(n=>n>0),JSON.stringify(ink.ring));
  const lostOwn=ink.labels.filter(l=>l.own&&l.glyphs.some(g=>g.original<=0));
  const overlap=ink.labels.filter(l=>l.glyphs.some(g=>g.replaced>0));
  if(lostOwn.length||overlap.length)paintFailures.push({selector,lostOwn,overlap});
  assert.ok(state.labels.filter(l=>l.own).every(l=>l.glyphs.every(g=>g.contrast>=4.5)),JSON.stringify(state.labels.filter(l=>l.own)));
 }
 assert.deepEqual(requests,[]);
 assert.deepEqual(paintFailures,[]);
});
