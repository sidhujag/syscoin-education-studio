// Source-shaped ordinary detached Profile current attribution and review read-only display. Inert fictional captions, no callbacks or requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{test,before,after}=require("node:test");
const {chromium}=require("playwright-core");
const css=["style.css","participants.css","knowledge.css","portraits.css","call-media.css","stage.css","team-board.css"].map(n=>fs.readFileSync(path.join(__dirname,"../portal",n),"utf8")).join("\n");
const html=fs.readFileSync(path.join(__dirname,"../portal/index.html"),"utf8");
const markup=html.match(/<dialog id="detail"[^>]*>[\s\S]*?<\/dialog>/)[0].replace(/\s(?:src|poster)="[^"]*"/g,"");
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());

for(const [width,height,scale,dir,scheme,forcedColors] of [[390,760,1,"ltr","light","none"],[390,760,1,"ltr","dark","none"],[1180,800,1,"ltr","light","none"],[1180,800,1,"ltr","dark","none"],[320,760,2,"rtl","light","active"],[320,760,2,"rtl","dark","active"]])for(const mode of ["review","retry"])test("Pass595 detached Profile attribution clarity "+[width,height,scale,dir,scheme,forcedColors,mode].join(" "),async t=>{
 const page=await browser.newPage({viewport:{width,height},colorScheme:scheme,forcedColors,reducedMotion:"reduce",offline:true,serviceWorkers:"block"});t.after(()=>page.close());
 const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await page.setContent("<!doctype html><html dir='"+dir+"'><meta name='viewport' content='width=device-width,initial-scale=1'><head><style>"+css+"</style></head><body>"+markup+"</body></html>");
 await page.evaluate(({scale,mode})=>{
  // Exact source-shaped current Profile, no app JS or actual data.
  const $=id=>document.getElementById(id),d=$("detail");d.classList.add("maximized");d.dataset.side="profile";
  $("person").textContent="Fictional Reader";$("sector").textContent="Independent teammate";$("profile-name").textContent="Fictional Reader";$("profile-toggle").setAttribute("aria-expanded","true");$("description").textContent="Fictional profile";
  for(const id of ["chat-side","person-more","chat","profile-work","profile-methods","profile-standing"])$(id).hidden=false;
  const assignment=$("profile-assignment"),marker=document.createElement("span"),key=document.createElement("bdi");marker.dataset.assignmentMarker="";key.textContent="peer:31";marker.append(key);
  assignment.append("Assigned · Just now · ",marker," ","Read notes");$("profile-work").textContent="View assigned task";
  const standing=$("profile-standing"),heading=document.createElement("h3");heading.textContent="Reviews and credit";heading.tabIndex=-1;standing.append(heading);
  if(mode==="review"){
   const joined=document.createElement("div"),detail=document.createElement("small"),jt=document.createElement("time");jt.textContent="3d ago";jt.dateTime=new Date(1799740800*1000).toISOString();jt.title=new Date(1799740800*1000).toLocaleString();jt.dataset.taskTime="1799740800";detail.append("Joined · ",jt);joined.append(detail);standing.append(joined);
   const approved=document.createElement("div"),count=document.createElement("small");count.textContent="1 approved";approved.append(count);standing.append(approved);
   const review=document.createElement("button");review.type="button";review.className="task-action";review.dataset.key="peer:32";review.title="Open task · Map review";const reviewed=document.createElement("bdi"),exact=document.createElement("bdi"),time=document.createElement("time");reviewed.textContent="Map review";exact.textContent="peer:32";time.textContent="1m ago";time.dateTime=new Date(1799999940*1000).toISOString();time.title=new Date(1799999940*1000).toLocaleString();time.dataset.taskTime="1799999940";review.append(reviewed,document.createElement("br"),exact," · Approved by Jo · ",time);standing.append(review);
  }else{
   // The refusal contains only the authored heading and direct retry,
   // never a stale review or its count.
   const retry=document.createElement("button");retry.type="button";retry.className="task-action";retry.dataset.standingRetry="";retry.textContent="Retry reviews";standing.append(retry);
  }
  $("draft").value="Fictional unrelated draft";window.activations=[];document.addEventListener("click",e=>{activations.push(e.target.tagName);e.preventDefault()},true);d.showModal();
  if(scale!==1){const els=[...document.querySelectorAll("#detail,#detail *")].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>{e.style.setProperty("font-size",sizes[i]*scale+"px","important");e.style.setProperty("line-height","1.5","important");e.style.setProperty("letter-spacing",".12em","important");e.style.setProperty("word-spacing",".16em","important");});}
 },{scale,mode});
 await page.mouse.move(0,0);
 const selectors=["#profile-work","#profile-methods",mode==="review"?"#profile-standing > button[data-key]":"#profile-standing > button[data-standing-retry]"];
 await page.locator(selectors[1]).focus();await page.keyboard.press("Shift+Tab");
 const paintFailures=[];
 const traversal=[...selectors,...selectors.slice(0,-1).reverse()];
 for(const [i,selector] of traversal.entries()){
  if(i)await page.keyboard.press(i<selectors.length?"Tab":"Shift+Tab");
  const target=page.locator(selector);assert.ok(await target.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
  await page.waitForTimeout(100);
  // At enlarged text a native Tab may land the tall row at the document
  // edge. A deliberate wheel repositions the ordinary reader, never changes focus.
  const landing=await target.boundingBox(),pane=await page.locator("#person-more").boundingBox();
  const aperture=await target.evaluate(e=>{let clip={top:0,left:0,right:innerWidth,bottom:innerHeight};for(let p=e.parentElement;p;p=p.parentElement){const b=p.getBoundingClientRect(),c=getComputedStyle(p),x=b.left+p.clientLeft,y=b.top+p.clientTop;if(c.overflowX!=="visible"){clip.left=Math.max(clip.left,x);clip.right=Math.min(clip.right,x+p.clientWidth);}if(c.overflowY!=="visible"){clip.top=Math.max(clip.top,y);clip.bottom=Math.min(clip.bottom,y+p.clientHeight);}}return clip;});
  console.log("PASS595_NATURAL_LANDING",JSON.stringify({width,scale,selector,landing,aperture}));
  if(landing.y<aperture.top+6||landing.y+landing.height>aperture.bottom-6){
   const p=await page.locator("#person-more").evaluate(el=>({top:el.scrollTop,max:el.scrollHeight-el.clientHeight}));
   const delta=Math.round(landing.y+landing.height/2-(aperture.top+aperture.bottom)/2),wanted=Math.min(p.max,Math.max(0,p.top+delta));
   if(wanted!==p.top){
    await page.mouse.move(Math.round((aperture.left+aperture.right)/2),Math.round((aperture.top+aperture.bottom)/2));
    await page.mouse.wheel(0,wanted-p.top);await page.waitForFunction(y=>Math.abs(document.getElementById("person-more").scrollTop-y)<=1,wanted,{timeout:3000});
    assert.ok(await target.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));await page.mouse.move(0,0);
   }
  }
  const state=await target.evaluate(e=>{
   const root=e.closest("#person-more"),r=e.getBoundingClientRect(),style=getComputedStyle(e);
   const rgb=v=>(v.match(/[\d.]+/g)||[]).map(Number),lum=x=>x.slice(0,3).map(n=>n/255).map(n=>n<=.04045?n/12.92:((n+.055)/1.055)**2.4).reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0),ratio=(a,b)=>(Math.max(lum(a),lum(b))+.05)/(Math.min(lum(a),lum(b))+.05);
   function bg(el){const layers=[];for(let n=el;n;n=n.parentElement){const c=rgb(getComputedStyle(n).backgroundColor);if(c.length<3)continue;layers.push(c);if((c[3]??1)===1)break;}let b=[255,255,255];for(const c of layers.reverse()){const a=c[3]??1;b=b.map((v,i)=>Math.round(c[i]*a+v*(1-a)));}return b;}
   const labels=[...root.querySelectorAll("#profile-name,#description,#profile-assignment,#profile-work,#profile-methods,#profile-standing>h3,#profile-standing>div,#profile-standing>button")].map(label=>{
    const own=e.contains(label),q=new Range(),w=document.createTreeWalker(label,NodeFilter.SHOW_TEXT),glyphs=[];
    const clip={top:0,left:0,right:innerWidth,bottom:innerHeight};for(let p=label.parentElement;p;p=p.parentElement){const b=p.getBoundingClientRect(),c=getComputedStyle(p),x=b.left+p.clientLeft,y=b.top+p.clientTop;if(c.overflowX!=="visible"){clip.left=Math.max(clip.left,x);clip.right=Math.min(clip.right,x+p.clientWidth);}if(c.overflowY!=="visible"){clip.top=Math.max(clip.top,y);clip.bottom=Math.min(clip.bottom,y+p.clientHeight);}}
    for(let n=w.nextNode();n;n=w.nextNode())for(const m of n.data.matchAll(/\S/gu)){
     q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);
     const fragments=[...q.getClientRects()].filter(g=>g.width>0&&g.height>0).map(g=>({rect:g.toJSON(),hit:g.left>=clip.left-.5&&g.right<=clip.right+.5&&g.top>=clip.top-.5&&g.bottom<=clip.bottom+.5&&label.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))}));
     glyphs.push({char:m[0],fragments,contrast:ratio(rgb(getComputedStyle(n.parentElement).color),bg(n.parentElement))});
    }
    return {own,text:label.textContent,bg:bg(label),glyphs};
   });
   return {rect:r.toJSON(),style:[style.outlineStyle,style.outlineWidth,style.outlineOffset],horizontal:[document.documentElement.scrollWidth-innerWidth,root.scrollWidth-root.clientWidth,document.getElementById("detail").scrollWidth-document.getElementById("detail").clientWidth],labels};
  });
  assert.ok(state.style[0]!=="none"&&parseFloat(state.style[1])>=2);
  if(selector.includes("data-standing-retry"))assert.equal(state.style[2],"3px","direct Retry retains the existing generic indicator");
  if(selector.includes("#profile-standing"))assert.equal(await target.evaluate(e=>e.className),"task-action");
  assert.ok(state.horizontal.every(x=>x<=1),JSON.stringify(state.horizontal));
  const own=state.labels.filter(l=>l.own);assert.ok(own.length&&own.every(l=>l.glyphs.every(g=>g.fragments.length&&g.fragments.every(f=>f.hit))),JSON.stringify(own));
  const paint=await page.screenshot({scale:"css",animations:"disabled"}),prior=await target.evaluate(e=>{const s=e.style.cssText;e.style.setProperty("outline","none","important");return s});
  let bare;try{
   bare=await page.screenshot({scale:"css",animations:"disabled"});
   assert.deepEqual(await target.evaluate(e=>e.getBoundingClientRect().toJSON()),state.rect);
   assert.ok(await target.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
  }finally{await target.evaluate((e,v)=>e.style.cssText=v,prior);}
  const ink=await page.evaluate(async ({paint,bare,state})=>{
   const decode=async bytes=>{const im=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"})),canvas=new OffscreenCanvas(im.width,im.height),ctx=canvas.getContext("2d");ctx.drawImage(im,0,0);im.close();return ctx.getImageData(0,0,canvas.width,canvas.height);};
   const f=await decode(paint),b=await decode(bare),pix=(im,x,y)=>Array.from(im.data.slice((y*im.width+x)*4,(y*im.width+x)*4+3)),lum=x=>x.map(v=>v/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4).reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0),ratio=(x,y)=>(Math.max(lum(x),lum(y))+.05)/(Math.min(lum(x),lum(y))+.05),delta=(x,y)=>Math.max(...x.map((v,i)=>Math.abs(v-y[i])));
   const labels=state.labels.map(l=>({text:l.text,own:l.own,glyphs:l.glyphs.map(g=>{
    let original=0,replaced=0;const seen=new Set();
    for(const fragment of g.fragments.filter(x=>x.hit)){const r=fragment.rect;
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
  console.log("PASS595_PROFILE_RASTER "+JSON.stringify({width,height,scale,dir,scheme,forcedColors,mode,selector,state,ink}));
  assert.ok(Object.values(ink.ring).every(n=>n>0),JSON.stringify(ink.ring));
  const lostOwn=ink.labels.filter(l=>l.own&&l.glyphs.some(g=>g.original<=0));
  const overlap=ink.labels.filter(l=>l.glyphs.some(g=>g.replaced>0));
  if(lostOwn.length||overlap.length)paintFailures.push({selector,lostOwn,overlap});
  assert.ok(state.labels.filter(l=>l.own).every(l=>l.glyphs.every(g=>g.contrast>=4.5)),JSON.stringify(state.labels.filter(l=>l.own)));
 }
 assert.deepEqual(requests,[]);assert.equal(await page.locator("#draft").inputValue(),"Fictional unrelated draft");assert.deepEqual(await page.evaluate(()=>activations),[]);assert.deepEqual(paintFailures,[]);
});
