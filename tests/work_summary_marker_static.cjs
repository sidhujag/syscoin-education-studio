// Detached native work-summary marker; literal headings, no app or records.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const {rasterChange,restoredRaster}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal"),css=fs.readFileSync(path.join(portal,"style.css"),"utf8"),index=fs.readFileSync(path.join(portal,"index.html"),"utf8");
assert.match(index,/<details class="learn learn-item" id="task-directory" data-work-tool hidden>\s*<summary>Tasks<\/summary>/);
assert.match(index,/<details class="learn learn-item" id="experiments" data-work-tool hidden>\s*<summary>Experiments &amp; results<\/summary>/);
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [240,280,320,390,520])for(const scale of [1,3])for(const dir of ["ltr","rtl"])for(const open of [false,true])
test("Native work summary marker "+[width,scale,dir,open?"open":"closed"].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
 const requests=[],errors=[];p.on("pageerror",e=>errors.push(e.message));await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 t.after(async()=>{await p.close();assert.deepEqual(requests,[]);assert.deepEqual(errors,[])});
 async function read(id,text){
  await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+' summary[data-suppress]::marker{color:transparent!important}</style><main class="shell"><div id="workspace"><section id="activity"><section class="panel" id="work-tools"><details class="learn learn-item" id="'+id+'" data-work-tool '+(open?'open':'')+'><summary>'+text+'</summary><p>Fictional reading.</p></details></section></section></div></main></html>');
  await p.evaluate(scale=>{const e=document.querySelector("summary");e.style.fontSize=parseFloat(getComputedStyle(e).fontSize)*scale+"px"},scale);
  const q=p.locator("summary"),geometry=()=>q.evaluate(e=>{
   const r=e.getBoundingClientRect().toJSON(),n=e.firstChild,range=new Range(),glyphs=[];
   for(let i=0;i<n.length;i++){if(/\s/.test(n.data[i]))continue;range.setStart(n,i);range.setEnd(n,i+1);const g=range.getBoundingClientRect();
    const inView=g.top>=0&&g.bottom<=innerHeight;
    glyphs.push({rect:g.toJSON(),inside:g.width>0&&g.height>0&&g.left>=Math.max(0,r.left)-.75&&g.right<=Math.min(innerWidth,r.right)+.75,
      hit:!inView||e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))});
   }
   return {rect:r,glyphs,line:parseFloat(getComputedStyle(e).lineHeight),doc:document.documentElement.scrollWidth,viewport:innerWidth};
  });
  const before=await geometry(),ax=await p.locator("details").ariaSnapshot();
  assert.ok(before.glyphs.length&&before.glyphs.every(g=>g.inside&&g.hit)&&before.doc<=before.viewport+1,JSON.stringify(before));
  assert.equal(ax.includes("Fictional reading"),open);
  const clip={x:0,y:Math.max(0,Math.floor(before.rect.top)-2),width,height:Math.ceil(before.line+10)};
  const shot=()=>p.screenshot({clip,scale:"css",animations:"disabled",caret:"hide"});
  const on=await shot();await q.evaluate(e=>e.setAttribute("data-suppress",""));
  let off;try{off=await shot();assert.deepEqual(await geometry(),before);}
  finally{await q.evaluate(e=>e.removeAttribute("data-suppress"));}
  const ink=await p.evaluate(async({on,off})=>{
   async function decode(bytes){
    const im=new Image();im.src="data:image/png;base64,"+btoa(bytes.map(x=>String.fromCharCode(x)).join(""));await im.decode();const c=document.createElement("canvas");c.width=im.naturalWidth;c.height=im.naturalHeight;const x=c.getContext("2d");x.drawImage(im,0,0);return {w:c.width,h:c.height,data:x.getImageData(0,0,c.width,c.height).data};
   }
   const [a,b]=await Promise.all([decode(on),decode(off)]);if(a.w!==b.w||a.h!==b.h)throw Error("Marker suppression changed raster size");
   let n=0,left=Infinity,right=-1,top=Infinity,bottom=-1;
   for(let i=0;i<a.data.length;i+=4)if(Math.max(...[0,1,2].map(k=>Math.abs(a.data[i+k]-b.data[i+k])))>20){
    const x=i/4%a.w,y=Math.floor(i/4/a.w);n++;left=Math.min(left,x);right=Math.max(right,x);top=Math.min(top,y);bottom=Math.max(bottom,y);
   }
   return {n,left,right,top,bottom,width:right-left+1,height:bottom-top+1};
  },{on:[...on],off:[...off]});
  restoredRaster(await rasterChange(p,on,await shot()));
  const markerHit=ink.n>0&&await p.evaluate(({x,y})=>document.querySelector("summary").contains(document.elementFromPoint(x,y)),{x:(ink.left+ink.right)/2,y:clip.y+(ink.top+ink.bottom)/2});
  // Focus without activating the disclosure. The marker and keyboard outline
  // are separate native cues; the reading state must stay unchanged.
  await p.keyboard.press("Tab");
  const focus=await q.evaluate(e=>({focused:e===document.activeElement,visible:e.matches(":focus-visible"),outline:getComputedStyle(e).outlineStyle,width:parseFloat(getComputedStyle(e).outlineWidth),open:e.parentElement.open}));
  assert.ok(focus.focused&&focus.visible&&focus.outline!=="none"&&focus.width>=2&&focus.open===open,JSON.stringify(focus));
  if(width===320&&scale===3&&dir==="rtl"){
    const focused=await shot();const change=await rasterChange(p,on,focused);
    assert.ok(change.sameSize&&change.changed>20&&change.maxRGB>32,"keyboard focus paints separately from marker "+JSON.stringify(change));
  }
  return {ink,markerHit,first:before.glyphs[0].rect.top-before.rect.top,line:before.line};
 }
 const short=await read("task-directory","Tasks"),long=await read("experiments","Experiments &amp; results");
 console.log("WORK_SUMMARY_MARKER",JSON.stringify({width,scale,dir,open,short,long}));
 for(const x of [short,long])assert.ok(x.markerHit&&x.ink.n>=12&&x.ink.left>=1&&x.ink.right<width-1,"Native marker is painted and reachable away from the viewport edge "+JSON.stringify(x));
 // Native hint metrics are allowed small subpixel differences, not a clipped
 // line. Compare each long title against an independently painted short one
 // in the same actual source layout, font size, direction and expansion state.
 assert.ok(long.ink.n>=short.ink.n*.9&&long.ink.width>=short.ink.width-2&&long.ink.height>=short.ink.height-2,JSON.stringify({short,long}));
 if(dir==="rtl")assert.ok(long.first<long.line-1,"RTL marker must not occupy an otherwise empty first line "+JSON.stringify(long));
});
