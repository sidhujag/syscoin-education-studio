// Inert literal modal heading/Close artwork, no application or submitted form.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),read=n=>fs.readFileSync(path.join(portal,n),"utf8");
const css=read("style.css"),markup=read("index.html").match(/<dialog id="group-picker"[\s\S]*?<\/dialog>/)[0];
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";
let browser;before(async()=>browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,height,scale] of [[320,180,3],[568,300,3],[320,340,2],[320,340,1],[1180,480,1]])
for(const dir of ["ltr","rtl"])for(const coarse of [false,true])
test("Native group heading Close foreground "+[width,height,scale,dir,coarse].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},hasTouch:coarse,offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
 await p.evaluate(scale=>{const d=document.querySelector("dialog"),nodes=[d,...d.querySelectorAll("*")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
   if(scale!==1)nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");d.showModal();},scale);
 const close=p.locator("#group-close");assert.equal(await close.getAttribute("aria-label"),"Close channel settings");
 assert.equal(await p.locator("#group-picker").getAttribute("aria-labelledby"),"group-title");assert.equal(await p.locator("#group-title").textContent(),"New channel");
 assert.ok(await close.evaluate(e=>e===document.activeElement));
 await p.keyboard.press("Tab");assert.equal(await p.evaluate(()=>document.activeElement.id),"group-name");
 await p.keyboard.press("Shift+Tab");assert.ok(await close.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 await close.evaluate(e=>e.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"}));
 const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));await settle();
 const geometry=()=>p.evaluate(()=>{const e=document.querySelector("#group-close"),r=e.getBoundingClientRect(),d=e.closest("dialog"),b=d.getBoundingClientRect(),h=d.querySelector("h2"),H=h.getBoundingClientRect(),q=new Range();q.selectNodeContents(h);
   const lines=[...q.getClientRects()].filter(x=>x.width&&x.height).map(x=>x.toJSON()),cx=r.x+r.width/2,cy=r.y+r.height/2,hit=(x,y)=>document.elementFromPoint(x,y)===e;
   const fit=(x,B)=>x.left>=B.left-.5&&x.right<=B.right+.5&&x.top>=B.top-.5&&x.bottom<=B.bottom+.5;
   return {r:r.toJSON(),dialog:b.toJSON(),heading:H.toJSON(),following:d.querySelector("#group-name").getBoundingClientRect().toJSON(),lines,scroll:d.scrollTop,overflow:d.scrollWidth-d.clientWidth,
     full:fit(r,b)&&fit(r,{left:0,right:innerWidth,top:0,bottom:innerHeight}),focus:e===document.activeElement&&e.matches(":focus-visible"),outline:getComputedStyle(e).outlineStyle,line:parseFloat(getComputedStyle(e).lineHeight),
     center:hit(cx,cy),nominal:[[-21,0],[21,0],[0,-21],[0,21]].every(([dx,dy])=>hit(cx+dx,cy+dy)),
     overlap:lines.some(g=>Math.min(g.right,r.right)>Math.max(g.left,r.left)+.5&&Math.min(g.bottom,r.bottom)>Math.max(g.top,r.top)+.5),coarse:matchMedia("(any-pointer:coarse)").matches};});
 const glyphGeometry=()=>close.evaluate(e=>{const q=new Range();q.selectNodeContents(e.firstElementChild?.firstChild||e.firstChild);const r=q.getBoundingClientRect(),s=getComputedStyle(e);return {x:r.x,y:r.y,w:r.width,h:r.height,column:parseFloat(s.gridTemplateColumns),row:parseFloat(s.gridTemplateRows)};});
 const headingFits=g=>g.lines.length>0&&g.lines.every(line=>line.width>0&&line.height>0&&
   line.left>=Math.max(g.heading.left,g.dialog.left)-.5&&line.right<=Math.min(g.heading.right,g.dialog.right)+.5);
 const initial=await geometry(),glyph=await glyphGeometry();assert.equal(initial.coarse,coarse);
 assert.ok(headingFits(initial),JSON.stringify(initial));
 assert.ok(initial.full&&initial.focus&&initial.outline!=="none"&&initial.center&&!initial.overlap&&initial.overflow<=1,JSON.stringify(initial));
 const side=Math.max(coarse?44:38,.625*initial.line);assert.equal(initial.r.width,side);assert.equal(initial.r.height,side);if(coarse)assert.ok(initial.nominal,JSON.stringify(initial));
 async function artwork(g){
   const original=await close.evaluate(e=>e.style.cssText);
   // Isolate the foreground from the separately checked native focus outline,
   // without changing outline geometry, focus, scrolling, or the heading.
   await close.evaluate(e=>e.style.setProperty("outline-color","transparent","important"));await settle();
   const shot=()=>p.screenshot({animations:"disabled",scale:"css"});
   const painted=await shot();await close.evaluate(e=>e.style.setProperty("-webkit-text-fill-color","transparent","important"));await settle();const blank=await shot();
   await close.evaluate((e,s)=>e.style.cssText=s,original);await settle();assert.deepEqual(await geometry(),g);
   return p.evaluate(async ([a,b,g])=>{
     const decode=async s=>{const im=new Image();im.src=s;await im.decode();const c=document.createElement("canvas");c.width=im.naturalWidth;c.height=im.naturalHeight;const x=c.getContext("2d");x.drawImage(im,0,0);return {w:c.width,h:c.height,data:x.getImageData(0,0,c.width,c.height).data};};
     const [a0,b0]=await Promise.all([decode(a),decode(b)]);if(a0.w!==b0.w||a0.h!==b0.h)return {sameSize:false};
     const delta=i=>Math.max(...[0,1,2].map(j=>Math.abs(a0.data[i+j]-b0.data[i+j])));let peak=0;for(let i=0;i<a0.data.length;i+=4)peak=Math.max(peak,delta(i));
     let out=0,notHit=0,headingOverlap=0;const points=[];const inside=(x,y,r)=>x>=r.left&&x<=r.right&&y>=r.top&&y<=r.bottom;
     for(let i=0;i<a0.data.length;i+=4){if(!peak||delta(i)<peak/4)continue;const x=i/4%a0.w+.5,y=Math.floor(i/4/a0.w)+.5;points.push([x,y]);
       if(!inside(x,y,g.r))out++;if(document.elementFromPoint(x,y)!==document.querySelector("#group-close"))notHit++;if(g.lines.some(r=>inside(x,y,r)))headingOverlap++;}
     return {sameSize:true,peak,points,out,notHit,headingOverlap};
   },[... [painted,blank].map(b=>"data:image/png;base64,"+b.toString("base64")),g]);
 }
 const ink=await artwork(initial);assert.ok(ink.sameSize&&ink.peak>=100&&ink.points.length>0&&!ink.out&&!ink.notHit&&!ink.headingOverlap,JSON.stringify({...ink,points:ink.points.length}));
 // The local aperture never changes the heading line layout, following control,
 // or viewport. At ordinary text it preserves exact glyph pixels; at 2× the
 // same complete glyph may move toward the center instead of being offset.
 const prior=await p.addStyleTag({content:"#group-close{min-width:0;min-height:0;grid-template:none}"});await settle();const previous=await geometry(),oldGlyph=await glyphGeometry();
 if(scale<3)assert.deepEqual(previous,initial);
 else{
   // At 3× only, the complete close glyph needs 45px in native WebKit.
   // Reserve exactly that without losing any heading line or moving the
   // next control, scroll or dialog. An authored-LTR plaintext title in
   // an RTL row necessarily moves with the enlarged leading Close button.
   const delta=initial.r.width-previous.r.width;
   assert.equal(previous.heading.width-initial.heading.width,delta);
   assert.equal(initial.heading.left-previous.heading.left,dir==="rtl"?delta:0);
   assert.equal(previous.heading.right-initial.heading.right,dir==="ltr"?delta:0);
   const relative=g=>g.lines.map(({x,left,right,...rect})=>({...rect,x:x-g.heading.left,left:left-g.heading.left,right:right-g.heading.left}));
   assert.deepEqual(relative(previous),relative(initial));assert.equal(previous.heading.height,initial.heading.height);
   assert.ok(headingFits(previous),JSON.stringify(previous));
   assert.deepEqual(previous.following,initial.following);assert.deepEqual(previous.dialog,initial.dialog);assert.equal(previous.scroll,initial.scroll);
   assert.ok(previous.focus&&previous.center&&!previous.overlap&&initial.r.width-previous.r.width<=7);
 }
 const old=await artwork(previous);
 const center=points=>{const xs=points.map(v=>v[0]),ys=points.map(v=>v[1]);return [(Math.min(...xs)+Math.max(...xs))/2,(Math.min(...ys)+Math.max(...ys))/2];};
 if(scale===1)assert.deepEqual(ink.points,old.points);
 if(scale===2){
   // The prior anonymous grid item can exceed the 38px fine button along
   // either axis. Its real intrinsic track determines the exact correction,
   // including the lateral shift when a font's multiplication sign is wide.
   const near=(a,b)=>assert.ok(Math.abs(a-b)<=1/64,JSON.stringify({a,b}));
   const dx=glyph.x-oldGlyph.x,dy=glyph.y-oldGlyph.y;
   near(glyph.column,initial.r.width);near(glyph.row,initial.r.height);
   near(glyph.w,oldGlyph.w);near(glyph.h,oldGlyph.h);
   near(dx,(dir==="rtl"?1:-1)*(oldGlyph.column-glyph.column)/2);
   near(dy,(glyph.row-oldGlyph.row)/2);
   near(glyph.x+glyph.w/2,initial.r.x+initial.r.width/2);
   const a=center(ink.points),b=center(old.points),cx=initial.r.x+initial.r.width/2,cy=initial.r.y+initial.r.height/2;
   assert.ok(Math.hypot(a[0]-cx,a[1]-cy)<=Math.hypot(b[0]-cx,b[1]-cy)+.6);
   // Paint the previous glyph at the same physical Range origin. Keep its
   // old grid tracks and all other geometry. A wrapper makes only the old
   // text movable; explicit intrinsic width preserves the old anonymous
   // item's column even when the glyph advance is wider than the button.
   await close.evaluate(e=>{
     const span=document.createElement("span");span.textContent=e.textContent;
     span.style.cssText="min-width:max-content;position:relative;pointer-events:none";
     e.replaceChildren(span);
   });
   try{
     const wrapped=await glyphGeometry();
     near(wrapped.x,oldGlyph.x);near(wrapped.y,oldGlyph.y);near(wrapped.w,oldGlyph.w);near(wrapped.h,oldGlyph.h);
     near(wrapped.column,oldGlyph.column);near(wrapped.row,oldGlyph.row);
     await close.evaluate((e,[dx,dy])=>{e.firstElementChild.style.left=dx+"px";e.firstElementChild.style.top=dy+"px"},[dx,dy]);
     await settle();const aligned=await glyphGeometry();
     near(aligned.x,glyph.x);near(aligned.y,glyph.y);near(aligned.w,glyph.w);near(aligned.h,glyph.h);
     assert.deepEqual(await geometry(),previous);
     const reference=await artwork(previous);
     // This moved prior glyph is an ink-only reference, not a product hit target.
     // Actual initial and restored controls retain strict hit and focus checks.
     assert.ok(reference.sameSize&&reference.peak>=100&&reference.points.length>0&&!reference.out&&!reference.headingOverlap);
     assert.deepEqual(reference.points,ink.points,"same-phase complete native prior glyph");
   }finally{await close.evaluate(e=>e.replaceChildren(e.textContent));}
 }
 await prior.evaluate(e=>e.remove());await settle();assert.deepEqual(await geometry(),initial);
 if(scale===3){
   // Independently move real heading glyphs outside the dialog. The new
   // relative comparison must not excuse actual horizontal clipping.
   const heading=p.locator("#group-title"),style=await heading.evaluate(e=>e.style.cssText);
   await heading.evaluate(e=>e.style.setProperty("transform","translateX(-200px)","important"));
   try{await settle();const clipped=await geometry();assert.ok(clipped.lines.some(line=>line.left<clipped.dialog.left));assert.equal(headingFits(clipped),false);}
   finally{await heading.evaluate((e,original)=>e.style.cssText=original,style);await settle();}
   assert.deepEqual(await geometry(),initial);
 }
 const restored=await artwork(initial);assert.deepEqual(restored,ink);assert.deepEqual(requests,[]);
});
