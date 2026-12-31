// Detached native shortcut hint wrapping; fictional controls, no app or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const {rasterChange}=require("./support/static_raster.cjs");
const css=fs.readFileSync(path.resolve(__dirname,"../portal/style.css"),"utf8");
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [860,1180])for(const height of [501,640])for(const scale of [1,3])for(const dir of ["ltr","rtl"])
test("Native rail shortcut hint "+[width,height,scale,dir].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
 const requests=[],errors=[];p.on("pageerror",e=>errors.push(e.message));await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 t.after(async()=>{await p.close();assert.deepEqual(requests,[]);assert.deepEqual(errors,[])});
 const labels=[["rail-inbox","Inbox"],["rail-tasks","All tasks"],["rail-knowledge","Knowledge"],["rail-history","History"]];
 const markup=labels.map(([id,label])=>'<button id="'+id+'" type="button"><svg width="17" height="17" aria-hidden="true" viewBox="0 0 24 24"><path d="M3 4h18v16H3z"/></svg><span>'+label+'</span>'+(id==="rail-knowledge"?'<kbd aria-hidden="true">Ctrl K</kbd>':'')+'</button>').join("");
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog id="detail" class="board-only with-rail"><aside id="chat-rail"><div id="rail-shortcuts">'+markup+'</div></aside></dialog></html>');
 await p.evaluate(scale=>{document.querySelector("dialog").showModal();const nodes=[...document.querySelectorAll("#rail-shortcuts *")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));nodes.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");},scale);
 // Keyboard visits are passive: never activate any button.
 await p.keyboard.press("Tab");await p.keyboard.press("Tab");
 const label=p.locator("#rail-knowledge kbd"),button=p.locator("#rail-knowledge");
 const geometry=()=>p.evaluate(()=>{
  const rail=document.querySelector("#chat-rail"),rr=rail.getBoundingClientRect(),rows=[];
  for(const n of document.querySelectorAll("#rail-shortcuts button span,#rail-knowledge kbd")){
   const t=n.firstChild,range=new Range(),b=n.parentElement.getBoundingClientRect(),glyphs=[];
   for(let i=0;i<t.length;i++){if(/\s/u.test(t.data[i]))continue;range.setStart(t,i);range.setEnd(t,i+1);const g=range.getBoundingClientRect();
    glyphs.push({rect:g.toJSON(),hit:g.width>0&&g.height>0&&g.left>=Math.max(rr.left,b.left)-1&&g.right<=Math.min(rr.right,b.right)+1&&n.parentElement.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))});
   }
   rows.push({text:t.data,parent:b.toJSON(),box:n.getBoundingClientRect().toJSON(),glyphs});
  }
  return {rows,spill:rail.scrollWidth-rail.clientWidth,documentSpill:document.documentElement.scrollWidth-innerWidth,focus:document.activeElement===document.querySelector("#rail-knowledge")&&document.activeElement.matches(":focus-visible")};
 });
 const original=await geometry(),hint=original.rows.find(r=>r.text==="Ctrl K"),ax=(await button.ariaSnapshot()).split("\n")[0];
 assert.ok(original.focus,JSON.stringify(original));
 assert.ok(ax.includes('button "Knowledge"')&&!ax.includes("Ctrl K"),ax);
 assert.equal(hint.glyphs.length,5);
 const grid=await p.locator("#rail-shortcuts").boundingBox(),x=Math.floor(grid.x),y=Math.floor(grid.y),clip={x,y,width:Math.ceil(grid.x+grid.width)-x,height:Math.ceil(grid.y+grid.height)-y};
 const shot=()=>p.screenshot({clip,scale:"css",animations:"disabled",caret:"hide"}),on=await shot();
 const prior=await label.evaluate(e=>{const old=e.style.cssText;e.style.visibility="hidden";return old;});
 let off;try{off=await shot();}finally{await label.evaluate((e,prior)=>e.style.cssText=prior,prior);}
 assert.deepEqual(await geometry(),original);
 const restored=await rasterChange(p,on,await shot());
 // A handful of native antialias rounding pixels can differ after restore,
 // unlike a glyph which changes hundreds of pixels at high contrast.
 assert.ok(restored.sameSize&&!restored.alphaChanged&&restored.changed<=3&&restored.maxRGB<=6,JSON.stringify(restored));
 const b=hint.parent,region={left:Math.floor(b.left)-x-1,right:Math.ceil(b.right)-x+1,top:Math.floor(b.top)-y-1,bottom:Math.ceil(b.bottom)-y+1};
 const ink=await rasterChange(p,on,off,region);
 console.log("RAIL_KNOWLEDGE_HINT",JSON.stringify({width,height,scale,dir,ink,hint,focus:original.focus,spill:original.spill}));
 assert.ok(ink.sameSize&&!ink.alphaChanged&&ink.insideChanged>20&&ink.insideMaxRGB>32&&ink.outsideMaxRGB<=2,JSON.stringify(ink));
 assert.ok(original.rows.every(r=>r.glyphs.length&&r.glyphs.every(g=>g.hit))&&original.spill===0&&original.documentSpill===0,JSON.stringify(original));
});
