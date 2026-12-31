// Inert production preview status shape. No actual media, app scripts,
// preview activation, requests, or image sources.
const fs=require("node:fs"),path=require("node:path"),a=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const root=path.resolve(__dirname,"../portal"),r=n=>fs.readFileSync(path.join(root,n),"utf8"),css=r("participants.css");
for(const literal of ['showProgress(frame,"Loading preview…","Still loading preview…")','frame=node("div","ph-frame")','frame.setAttribute("aria-live","polite")','box.append(strip,frame,note)'])a.ok(r("participants.js").includes(literal),literal);
a.ok(r("ui.js").includes('status.className="still-loading";status.textContent=slow'));
const original=css.replace("/* While loading, the preview ratio reserves space and the text can add height. */\n#participant-home .ph-visuals:has(>.ph-frame>[role=status]){container-type:inline-size}\n#participant-home .ph-frame:has(>[role=status]){overflow:visible;aspect-ratio:auto;min-height:calc(min(100cqi,300px) / 1.5)}\n","");
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
function dom(dir,side,text,slow){
 const frame='<div class="ph-frame" aria-live="polite" id="loading"><span role="status"'+(slow?' class="still-loading"':'')+'>'+text+'</span></div>';
 const post=(f)=>'<article class="ph-post"><span class="post-face ph-face" aria-hidden="true">MW</span><div class="ph-message"><div class="ph-meta"><strong class="ph-author">Fictional reader</strong></div><p class="ph-body">Fictional preview.</p><div class="ph-visuals"><div class="ph-strip"><button class="ph-preview" aria-expanded="true" type="button">Image preview</button></div>'+f+'<small role="status"></small></div></div></article>';
 return '<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+r("style.css")+'</style><style id="theme">'+original+'</style><style>'+r("portraits.css")+'</style><main class="shell"><div id="participant-home"><div class="ph-space">'+(side?'<aside class="ph-sidebar">Fictional directory</aside><section class="ph-main"></section>':'')+'<section class="'+(side?"ph-side":"ph-main")+'"><section class="ph-panel ph-chat"><div class="ph-head"><div class="ph-heading"><h2>Fictional chat</h2></div></div><div class="ph-feed" tabindex="0">'+post(frame)+post('<div class="ph-frame" id="healthy"><img alt="" width="8" height="8"></div>')+'</div></section></section></div></div></main></html>';
}
async function geometry(frame){
 return frame.evaluate(e=>{
  const status=e.firstElementChild,n=status.firstChild,b=e.getBoundingClientRect(),v=status.getBoundingClientRect(),feed=e.closest(".ph-feed").getBoundingClientRect(),range=new Range(),glyphs=[];
  for(const m of n.data.matchAll(/\S/gu)){
   range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);
   const boxes=[...range.getClientRects()].filter(q=>q.width>0&&q.height>0),g=boxes[0];
   if(boxes.length!==1)throw Error("Invalid positive glyph range");
   glyphs.push({c:m[0],x:g.x,y:g.y,w:g.width,h:g.height,full:g.left>=b.left+.4&&g.right<=b.right-.4&&g.top>=b.top+.4&&g.bottom<=b.bottom-.4,
    hit:e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))});
  }
  return {box:b.toJSON(),span:v.toJSON(),feed:feed.toJSON(),glyphs};
 });
}
const shape=g=>({box:g.box,span:g.span,feed:g.feed,glyphs:g.glyphs.map(({hit,full,...x})=>x)});
async function ink(page,frame){
 await frame.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
 const before=await geometry(frame),{glyphs:g,feed}=before,viewport=page.viewportSize();
 a.ok(g.every(q=>q.w>0&&q.h>0&&q.x>=Math.max(0,feed.left)&&q.x+q.w<=Math.min(viewport.width,feed.right)+.5&&q.y>=Math.max(0,feed.top)&&q.y+q.h<=Math.min(viewport.height,feed.bottom)+.5),"Reference glyphs must lie inside the actual feed aperture");
 const clip={x:Math.max(0,Math.floor(Math.min(...g.map(q=>q.x)))-2),y:Math.max(0,Math.floor(Math.min(...g.map(q=>q.y)))-2)};
 clip.width=Math.min(viewport.width,Math.ceil(Math.max(...g.map(q=>q.x+q.w)))+2)-clip.x;
 clip.height=Math.min(viewport.height,Math.ceil(Math.max(...g.map(q=>q.y+q.h)))+2)-clip.y;
 const style=await frame.evaluate(e=>[e.getAttribute("style"),e.firstElementChild.getAttribute("style")]);
 const restore=()=>frame.evaluate((e,style)=>[e,e.firstElementChild].forEach((n,i)=>style[i]===null?n.removeAttribute("style"):n.setAttribute("style",style[i])),style);
 const hide=()=>frame.evaluate(e=>e.firstElementChild.style.setProperty("color","transparent","important"));
 const shot=()=>page.screenshot({clip,scale:"css",animations:"disabled",caret:"hide"});
 let A,B,R,Q;
 try{
  A=await shot();await hide();B=await shot();await restore();
  // Allow only the clip to change. Preserve the measured physical box and
  // label line geometry even if overflow would otherwise alter auto minima.
  await frame.evaluate((e,h)=>{e.style.setProperty("height",h+"px","important");e.style.setProperty("min-height","0","important");e.style.setProperty("overflow","visible","important");},before.box.height);
  a.deepEqual(shape(await geometry(frame)),shape(before),"Reference must preserve exact glyph and frame positions");
  R=await shot();await hide();Q=await shot();
 }finally{await restore();}
 a.deepEqual(await geometry(frame),before,"Exact geometry restoration");
 const pixels=await page.evaluate(async([bytes,gs,c])=>{
  const decode=async data=>{
   const blob=new Blob([new Uint8Array(data)],{type:"image/png"});let i;
   try{i=await createImageBitmap(blob);}catch{i=new Image();i.src="data:image/png;base64,"+btoa(data.map(b=>String.fromCharCode(b)).join(""));await i.decode();}
   const canvas=document.createElement("canvas");canvas.width=i.width;canvas.height=i.height;const x=canvas.getContext("2d");x.drawImage(i,0,0);i.close?.();
   return {w:canvas.width,h:canvas.height,d:x.getImageData(0,0,canvas.width,canvas.height).data};
  };
  const [a,b,r,q]=await Promise.all(bytes.map(decode));const delta=(u,v,i)=>Math.max(...[0,1,2].map(k=>Math.abs(u.d[i+k]-v.d[i+k])));
  return gs.map(g=>{
   let expected=0,missing=0;
   for(let y=Math.max(0,Math.floor(g.y-c.y)-1);y<Math.min(a.h,Math.ceil(g.y-c.y+g.h)+1);y++)for(let x=Math.max(0,Math.floor(g.x-c.x)-1);x<Math.min(a.w,Math.ceil(g.x-c.x+g.w)+1);x++){
    const i=4*(y*a.w+x);if(delta(r,q,i)>16){expected++;if(delta(a,b,i)<=2)missing++;}
   }
   return {c:g.c,expected,missing};
  });
 },[[A,B,R,Q].map(b=>[...b]),g,clip]);
 a.ok(pixels.every(q=>q.expected>0),"Each literal nonspace glyph has actual reference ink");
 return {geometry:before,pixels,missing:pixels.reduce((n,q)=>n+q.missing,0),full:g.every(q=>q.full&&q.hit)};
}
for(const [width,height,side,scale,slow] of [[320,640,false,1,true],[320,640,false,2,true],[320,640,false,3,true],[320,640,false,3,false],[390,640,false,3,true],[1180,640,true,3,true]])
for(const dir of ["ltr","rtl"])test("Participant preview pending native glyph "+[width,height,dir,scale+"x",slow?"slow":"initial"].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"}),requests=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});t.after(async()=>{await p.close();a.deepEqual(requests,[])});
 await p.setContent(dom(dir,side,slow?"Still loading preview…":"Loading preview…",slow));
 const frame=p.locator("#loading"),healthy=p.locator("#healthy");
 await frame.evaluate((e,scale)=>e.style.fontSize=parseFloat(getComputedStyle(e).fontSize)*scale+"px",scale);
 const dimensions=l=>l.evaluate(e=>[e.getBoundingClientRect().width,e.getBoundingClientRect().height]);
 const image=await dimensions(healthy),old=await ink(p,frame);
 await p.evaluate(s=>document.querySelector("#theme").textContent=s,css);const next=await ink(p,frame);
 console.log("PARTICIPANT_PREVIEW_STATUS_INK",JSON.stringify({width,height,dir,scale,slow,old:{w:old.geometry.box.width,h:old.geometry.box.height,missing:old.missing,full:old.full,pixels:old.pixels},next:{w:next.geometry.box.width,h:next.geometry.box.height,missing:next.missing,full:next.full,pixels:next.pixels},healthy:image}));
 a.ok(next.full&&next.missing===0,JSON.stringify(next));
 a.equal(next.geometry.box.width,old.geometry.box.width);
 a.deepEqual(await dimensions(healthy),image);a.ok(Math.abs(image[0]/image[1]-1.5)<.01);
 if(width===320&&scale===3&&slow){a.ok(old.missing>0,"Actual clipped strong ink on exact former status");a.ok(next.geometry.box.height>old.geometry.box.height);}
 else if(old.full&&old.missing===0)a.equal(next.geometry.box.height,old.geometry.box.height);
});
