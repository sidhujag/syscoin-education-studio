// Inert Stage companion presentation only. No controller, call, external
// media, app scripts or operations. Computed font enlargement is the
// repository's text-size simulation, not a claim about OS zoom settings.
const fs=require("node:fs"),path=require("node:path"),a=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const {rasterChange}=require("./support/static_raster.cjs");
const root=path.resolve(__dirname,"../portal"),r=n=>fs.readFileSync(path.join(root,n),"utf8"),css=r("stage.css");
for(const literal of ['const player=element("div","stage-player"),caption=element("article","stage-text")','canvas.width=1280;canvas.height=720','player.append(canvas,caption)'])a.ok(r("stage.js").includes(literal),literal);
const original=css.replace("/* Fixed canvas glyphs cannot follow enlarged text. Keep the readable HTML\n   caption until the canvas is wide enough for the current type size. */\n","")
 .replace("@container (width >= max(540px,36em))","@container (min-width:540px)").replace("@container (width < max(540px,36em))","@container (width<540px)");
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const text='<small>Project notes</small><strong>Review results</strong><p>Compare the evidence.</p><ol class="flow"><li class="current">Review findings</li></ol>';
function markup(width,dir,short=false,stageCSS=original){
 const stage='<div id="call-presentation" class="studio-stage" style="width:'+width+'px"><div class="stage-player"><canvas width="1280" height="720" role="img" aria-label="Project notes. Review results. Compare the evidence. Review findings."></canvas><article class="stage-text">'+text+'</article></div></div>';
 return '<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+r("style.css")+'</style><style>'+r("call-media.css")+'</style><style id="stage-css">'+stageCSS+'</style>'+
 (short?'<div id="call-media" style="height:180px;width:'+width+'px"><div id="call-visual">'+stage+'</div></div>':stage)+'</html>';
}
async function enlarge(p,scale,reset=false){
 await p.evaluate(({scale,reset})=>{
  const stage=document.querySelector(".studio-stage"),items=[stage,...stage.querySelectorAll("*")];
  if(reset)window.stageBaseSizes=null;
  const sizes=window.stageBaseSizes??=items.map(e=>parseFloat(getComputedStyle(e).fontSize));
  items.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");
  // Same neutral fixed-size bitmap drawing at every scale, no image load.
  const c=stage.querySelector("canvas"),ctx=c.getContext("2d");ctx.fillStyle="#142e27";ctx.fillRect(0,0,1280,720);
  ctx.textAlign="left";ctx.textBaseline="top";ctx.fillStyle="#82ebbe";ctx.font="600 28px system-ui,sans-serif";ctx.fillText("Project notes",84,48,906);
  ctx.fillStyle="#edf6f1";ctx.font="600 34px system-ui,sans-serif";ctx.fillText("Review results",54,145,1100);
  ctx.font="400 34px system-ui,sans-serif";ctx.fillText("Compare the evidence.",54,250,1100);
  ctx.font="400 30px system-ui,sans-serif";ctx.fillText("Review findings",54,400,1100);
 },{scale,reset});
}
function measure(p){
 return p.evaluate(()=>{
  const stage=document.querySelector(".studio-stage"),c=stage.querySelector("canvas"),h=stage.querySelector("article"),x=h.querySelector("p"),rect=e=>e.getBoundingClientRect().toJSON();
  return {font:parseFloat(getComputedStyle(stage).fontSize),width:stage.clientWidth,canvas:getComputedStyle(c).display!=="none",caption:getComputedStyle(h).display!=="none",
    canvasRect:rect(c),captionRect:rect(h),captionFont:parseFloat(getComputedStyle(x).fontSize),spill:stage.scrollWidth-stage.clientWidth};
 });
}
async function glyphs(p){
 return p.evaluate(()=>{
  const stage=document.querySelector(".studio-stage"),r=stage.getBoundingClientRect(),port=stage.closest("#call-visual"),pr=port?.getBoundingClientRect();
  const clip={left:Math.max(0,r.left,pr?.left??0),right:Math.min(innerWidth,r.right,pr?.right??innerWidth),top:Math.max(0,r.top,pr?.top??0),bottom:Math.min(innerHeight,r.bottom,pr?.bottom??innerHeight)};
  const out=[];for(const el of stage.querySelectorAll(".stage-text :is(small,strong,p,li)")){
   const n=el.firstChild,range=new Range();
   for(const m of n.data.matchAll(/\S/gu)){
    range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);const boxes=[...range.getClientRects()].filter(g=>g.width>0&&g.height>0),b=boxes[0];
    if(boxes.length!==1)throw Error("Missing positive glyph geometry");
    out.push({id:el.tagName+":"+m.index,c:m[0],left:b.left,right:b.right,top:b.top,bottom:b.bottom,
      full:b.left>=clip.left-.5&&b.right<=clip.right+.5&&b.top>=clip.top-.5&&b.bottom<=clip.bottom+.5,hit:el.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2))});
   }
  }return out;
 });
}
async function actualInk(p,rows){
 const caption=p.locator(".stage-text"),visible=rows.filter(g=>g.full&&g.hit);
 if(!visible.length)return [];
 const vp=p.viewportSize(),clip={x:Math.max(0,Math.floor(Math.min(...visible.map(g=>g.left)))),y:Math.max(0,Math.floor(Math.min(...visible.map(g=>g.top))))};
 clip.width=Math.min(vp.width,Math.ceil(Math.max(...visible.map(g=>g.right))))-clip.x;
 clip.height=Math.min(vp.height,Math.ceil(Math.max(...visible.map(g=>g.bottom))))-clip.y;
 const before=await p.screenshot({clip,scale:"css",animations:"disabled",caret:"hide"});
 const styles=await caption.evaluate(el=>[...el.querySelectorAll("small,strong,p,li")].map(n=>n.getAttribute("style")));
 const restore=()=>caption.evaluate((el,styles)=>[...el.querySelectorAll("small,strong,p,li")].forEach((n,i)=>styles[i]===null?n.removeAttribute("style"):n.setAttribute("style",styles[i])),styles);
 let blank;try{
  await caption.evaluate(el=>el.querySelectorAll("small,strong,p,li").forEach(n=>n.style.setProperty("color","transparent","important")));
  blank=await p.screenshot({clip,scale:"css",animations:"disabled",caret:"hide"});
 }finally{await restore();}
 a.deepEqual(await glyphs(p),rows,"Blank reference preserves exact glyph geometry");
 return p.evaluate(async([a,b,rows,clip])=>{
  const decode=async bytes=>{const blob=new Blob([new Uint8Array(bytes)],{type:"image/png"});let i;
   try{i=await createImageBitmap(blob);}catch{i=new Image();i.src="data:image/png;base64,"+btoa(bytes.map(b=>String.fromCharCode(b)).join(""));await i.decode();}
   const c=document.createElement("canvas");c.width=i.width;c.height=i.height;const x=c.getContext("2d");x.drawImage(i,0,0);i.close?.();return {width:c.width,height:c.height,d:x.getImageData(0,0,c.width,c.height).data};};
  const [x,y]=await Promise.all([decode(a),decode(b)]);return rows.filter(g=>g.full&&g.hit).map(g=>{
   let positive=0;for(let yy=Math.max(0,Math.floor(g.top-clip.y));yy<Math.min(x.height,Math.ceil(g.bottom-clip.y));yy++)for(let xx=Math.max(0,Math.floor(g.left-clip.x));xx<Math.min(x.width,Math.ceil(g.right-clip.x));xx++){
    const i=4*(yy*x.width+xx);if(Math.max(...[0,1,2].map(k=>Math.abs(x.d[i+k]-y.d[i+k])))>16)positive++;
   }return {id:g.id,positive};
  });
 },[[...before],[...blank],rows,clip]);
}
for(const width of [320,539,540,700,900,1080])for(const dir of ["ltr","rtl"])
test("Stage computed text size switches fixed canvas companion "+width+" "+dir,async t=>{
 const p=await browser.newPage({viewport:{width:1180,height:760},offline:true,serviceWorkers:"block",reducedMotion:"reduce"}),requests=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});t.after(async()=>{await p.close();a.deepEqual(requests,[])});
 const steps=[1,2,3,1],prior=[];let reference;
 await p.setContent(markup(width,dir,false,original));
 for(const [i,scale] of steps.entries()){
  await enlarge(p,scale,i===0);const old=await measure(p);
  a.equal(old.font,15*scale);a.equal(old.width,width);a.equal(old.canvas,width>=540);a.equal(old.caption,!old.canvas);
  let unchanged=null;
  if(old.canvas){
   const image=await p.locator("canvas").screenshot({scale:"css",animations:"disabled"});
   if(i===0)reference=image;
   else{unchanged=await rasterChange(p,reference,image);a.ok(unchanged.sameSize&&unchanged.changed===0,JSON.stringify(unchanged));}
  }
  prior.push({old,unchanged});
 }
 // Candidate CSS must exist before the same mounted text-size transition;
 // replacing an evaluated size query after font enlargement can retain
 // its original relative-unit cache until a relayout on some engines.
 await p.setContent(markup(width,dir,false,css));
 for(const [i,scale] of steps.entries()){
  await enlarge(p,scale,i===0);const {old,unchanged}=prior[i],next=await measure(p);
  a.equal(next.canvas,width>=Math.max(540,36*next.font));a.equal(next.caption,!next.canvas);a.ok(next.spill<=1);
  if(scale===1)a.deepEqual(next,old);
  let painted=0;
  if(next.caption){
   const rows=await glyphs(p);a.ok(rows.length>0&&rows.every(g=>g.full&&g.hit),JSON.stringify(rows));
   if(i!==3){const ink=await actualInk(p,rows);a.equal(ink.length,rows.length);a.ok(ink.every(g=>g.positive>0),JSON.stringify(ink));painted=ink.length;}
  }
  console.log("STAGE_TEXT_SCALE",JSON.stringify({width,dir,scale,old,next,unchanged,painted}));
 }
});
for(const dir of ["ltr","rtl"])test("Stage enlarged caption fully reachable in short presentation scrollport "+dir,async t=>{
 const p=await browser.newPage({viewport:{width:1180,height:300},offline:true,serviceWorkers:"block",reducedMotion:"reduce"}),requests=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});t.after(async()=>{await p.close();a.deepEqual(requests,[])});
 await p.setContent(markup(700,dir,true,css));await enlarge(p,1,true);await enlarge(p,3);
 const stage=p.locator("#call-presentation"),m=await measure(p);a.ok(m.caption&&!m.canvas&&m.spill<=1,JSON.stringify(m));
 const seen=new Set();let end;
 for(let i=0;i<12;i++){
  const rows=await glyphs(p);end=await actualInk(p,rows);for(const g of end)if(g.positive>0)seen.add(g.id);
  const s=await stage.evaluate(e=>({top:e.scrollTop,max:e.scrollHeight-e.clientHeight,h:e.clientHeight,r:e.getBoundingClientRect().toJSON()}));
  if(s.top>=s.max-.5)break;
  await stage.evaluate(e=>{window.stageWheel=false;window.stageEnd=false;e.addEventListener("wheel",ev=>{if(ev.isTrusted)window.stageWheel=true;},{once:true,passive:true});e.addEventListener("scrollend",()=>{if(window.stageWheel)window.stageEnd=true;},{once:true});});
  await p.mouse.move(s.r.x+s.r.width/2,s.r.y+s.h/2);await p.mouse.wheel(0,Math.min(32,s.max-s.top));await p.waitForFunction(()=>window.stageEnd&&window.stageWheel);
 }
 const rows=await glyphs(p);
 console.log("STAGE_SHORT_CAPTION",JSON.stringify({dir,seen:seen.size,total:rows.length,dimensions:await stage.evaluate(e=>[e.scrollTop,e.scrollHeight,e.clientHeight])}));
 a.equal(seen.size,rows.length);a.ok(await stage.evaluate(e=>e.scrollHeight>e.clientHeight));
});
