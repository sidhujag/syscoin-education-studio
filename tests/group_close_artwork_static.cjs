// Inert literal modal heading/Close artwork, no application or submitted form.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),read=n=>fs.readFileSync(path.join(portal,n),"utf8");
const css=read("style.css"),markup=read("index.html").match(/<dialog id="group-picker"[\s\S]*?<\/dialog>/)[0];
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,height,scale] of [[320,180,3],[568,300,3],[320,340,2],[320,340,1],[1180,480,1]])
for(const dir of ["ltr","rtl"])for(const coarse of [false,true])
test("Native group heading Close foreground "+[width,height,scale,dir,coarse].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},hasTouch:coarse,offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style>'+markup+'</html>');
 await p.evaluate(scale=>{const d=document.querySelector("dialog"),nodes=[d,...d.querySelectorAll("*")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));
   if(scale!==1)nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");d.showModal();},scale);
 const close=p.locator("#group-close");assert.equal(await close.getAttribute("aria-label"),"Close channel settings");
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
 const initial=await geometry();assert.equal(initial.coarse,coarse);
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
 // The local aperture never moves the heading glyphs, following control,
 // or viewport. At ordinary text it preserves exact glyph pixels; at 2× the
 // same complete glyph may move toward the center instead of being offset.
 const prior=await p.addStyleTag({content:"#group-close{min-width:0;min-height:0;grid-template:none}"});await settle();const previous=await geometry();
 if(scale<3)assert.deepEqual(previous,initial);
 else{
   // At 3× only, the complete close glyph needs 45px in native WebKit.
   // Reserve exactly that without losing even one actual heading text line
   // or moving the next focusable control, scroll, dialog, or title glyphs.
   assert.deepEqual(previous.lines,initial.lines);assert.equal(previous.heading.height,initial.heading.height);
   assert.deepEqual(previous.following,initial.following);assert.deepEqual(previous.dialog,initial.dialog);assert.equal(previous.scroll,initial.scroll);
   assert.ok(previous.focus&&previous.center&&!previous.overlap&&initial.r.width-previous.r.width<=7);
 }
 const old=await artwork(previous);
 const normalize=points=>{const xs=points.map(v=>v[0]),ys=points.map(v=>v[1]),left=Math.min(...xs),top=Math.min(...ys);return {shape:points.map(([x,y])=>[x-left,y-top]),center:[(left+Math.max(...xs))/2,(top+Math.max(...ys))/2]};};
 if(scale===1)assert.deepEqual(ink.points,old.points);
 if(scale===2){const a=normalize(ink.points),b=normalize(old.points),cx=initial.r.x+initial.r.width/2,cy=initial.r.y+initial.r.height/2;
   assert.deepEqual(a.shape,b.shape);
   // Correct only the anonymous old grid line's vertical overhang: 2px
   // on a 44px coarse button or 5px on a 38px fine button at 48px text.
   const limit=Math.max(0,(initial.line-initial.r.height)/2);
   assert.ok(Math.abs(a.center[0]-b.center[0])<=.5&&Math.abs(a.center[1]-b.center[1])<=limit+.5);
   assert.ok(Math.hypot(a.center[0]-cx,a.center[1]-cy)<=Math.hypot(b.center[0]-cx,b.center[1]-cy)+.6);}
 await prior.evaluate(e=>e.remove());await settle();assert.deepEqual(await geometry(),initial);
 const restored=await artwork(initial);assert.deepEqual(restored.points,ink.points);assert.deepEqual(requests,[]);
});
