// Inert fictional Apps marks in the exact display-only row, identity and
// card-header shapes. No application, catalog, provider, request or launch.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const {rasterChange}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal"),read=n=>fs.readFileSync(path.join(portal,n),"utf8"),css=["style.css","apps.css"].map(read).join("\n"),ui=read("ui.js"),apps=read("apps.js");
assert.match(apps,/const logo=name=>node\("span","ap-mark",displayMark\(name\.trim\(\)\|\|"A"\)\);/);
assert.match(apps,/if\(name\)b\.append\(logo\(name\)\)/);assert.match(apps,/div\("identity",logo\(/);assert.match(apps,/div\("card-head",logo\(/);
const helpers=ui.slice(ui.indexOf("const displaySegmenter="),ui.indexOf("export function avatarInitials")).replaceAll("export ","")+"\n"+ui.match(/export const visibleName=[\s\S]*?;\n/)[0].replace("export ","");
const mark=new Function(helpers+"\nreturn displayMark")(),names=["Writing","ßample","文章","ملاحظات","👩‍💻 Example","International encyclopedia"],giant=Array(10).fill("😀").join("\u200d")+" Example",kinds=["row","identity","card"];
assert.deepEqual(names.map(mark),["W","SS","文","م","👩‍💻","I"]);
function shape(kind,name){const m='<span class="ap-mark">'+mark(name)+'</span>',copy='<span class="ap-copy"><strong>'+(name===giant?"Example title":name)+'</strong><small>Fictional label</small></span>';
 if(kind==="row")return '<button type="button" class="ap-btn ap-row">'+m+copy+'<svg viewBox="0 0 24 24" class="ap-forward"><path d="m9 5 7 7-7 7"/></svg></button>';
 if(kind==="identity")return '<div class="ap-identity">'+m+copy+'</div>';
 return '<div class="ap-card"><div class="ap-card-head">'+m+copy+'<span class="ap-snapshot">Snapshot</span></div></div>';}
let browser;const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";before(async()=>browser=await (useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function pageFor(t,width){const p=await browser.newPage({viewport:{width,height:1800},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});t.after(()=>assert.deepEqual(requests,[]));return p;}
async function render(p,dir,scale,body){await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="ap-panel" style="height:100dvh"><div></div><div></div><div class="ap-scroll"><div class="ap-content">'+body+'</div></div><div></div></main></html>');
 await p.evaluate(scale=>{const es=[...document.querySelectorAll("main,main *")],sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));if(scale!==1)es.forEach((e,i)=>e.style.fontSize=sizes[i]*scale+"px");},scale);}
// Native clipped-layer compositing can round a few antialias levels after
// a paint toggle. Prove the actual restored foreground again against the
// same hidden image rather than demanding irrelevant bitmap round-trip noise.
const painted=c=>c.sameSize&&!c.alphaChanged&&c.insideChanged>20&&c.insideMaxRGB>32&&c.outsideMaxRGB<32;
const geometry=p=>p.locator(".ap-mark").evaluateAll(es=>es.map(e=>{const r=e.getBoundingClientRect(),c=e.nextElementSibling.getBoundingClientRect(),q=new Range();q.selectNodeContents(e);const lines=[...q.getClientRects()].filter(g=>g.width&&g.height),title=e.nextElementSibling.querySelector("strong");q.selectNodeContents(title);const titleBox=title.getBoundingClientRect(),titleLines=[...q.getClientRects()].filter(g=>g.width&&g.height);return {mark:e.textContent,title:title.textContent,titleBox:titleBox.toJSON(),titleLines:titleLines.map(g=>g.toJSON()),box:r.toJSON(),copy:c.toJSON(),lines:lines.map(x=>x.toJSON()),scroll:e.scrollWidth,client:e.clientWidth,overflow:document.documentElement.scrollWidth};}));
for(const [width,scale] of [[240,1],[240,3],[280,1],[280,3],[320,1],[320,2],[320,3],[768,1],[768,2],[768,3]])for(const dir of ["ltr","rtl"])test("Apps logo mark aperture "+[width,scale,dir].join(" "),async t=>{
 const p=await pageFor(t,width);const row=n=>'<div class="ap-list">'+shape("row",n)+'</div>';
 const generic='<button type="button" class="ap-btn ap-row"><span class="ap-copy"><strong>Fictional generic label without an app mark</strong></span></button>';
 await render(p,dir,scale,'<div class="ap-list">'+names.map(n=>shape("row",n)).join("")+generic+'</div>'+["identity","card"].map(k=>names.map(n=>shape(k,n)).join("")).join(""));
 assert.equal(await p.locator(".ap-row:not(:has(>.ap-mark)) .ap-copy strong").evaluate(e=>getComputedStyle(e).webkitLineClamp),"2");
 const actual=await geometry(p);assert.deepEqual(actual.map(r=>r.mark),kinds.flatMap(()=>names.map(mark)));assert.deepEqual(actual.map(r=>r.title),kinds.flatMap(()=>names));
 for(const r of actual){assert.ok(Math.abs(r.box.width-r.box.height)<=.6&&r.copy.width>0&&r.overflow<=width+1,JSON.stringify(r));
   assert.ok(r.lines.length&&r.lines.every(g=>g.left>=r.box.left-.6&&g.right<=r.box.right+.6&&g.top>=r.box.top-2&&g.bottom<=r.box.bottom+2),JSON.stringify(r));
   assert.ok(r.titleLines.length&&r.titleLines.every(g=>g.left>=r.titleBox.left-.6&&g.right<=r.titleBox.right+.6&&g.top>=r.titleBox.top-2&&g.bottom<=r.titleBox.bottom+2&&!((Math.min(g.right,r.box.right)>Math.max(g.left,r.box.left)+.5)&&(Math.min(g.bottom,r.box.bottom)>Math.max(g.top,r.box.top)+.5))),JSON.stringify(r));}
 if(scale===1&&(width===320||width===768)){const shot=()=>p.screenshot({animations:"disabled",scale:"css"}),before=await shot();
   // Reverse only the new sizing/containment; ordinary authored marks and
   // their adjacent text must retain their previous geometry and visible ink.
   const old=await p.addStyleTag({content:".ap-mark{width:38px;height:38px;min-width:0;max-width:none;aspect-ratio:auto;white-space:normal;overflow:visible}.ap-identity .ap-mark{width:44px;height:44px}.ap-card-head .ap-mark{width:30px;height:30px}"});
   assert.deepEqual(await geometry(p),actual);const change=await rasterChange(p,before,await shot());
   // Native WebKit's clipped layer composition differs by at most one RGB
   // level on ordinary antialias pixels. No changed alpha or visible ink.
   assert.ok(change.sameSize&&!change.alphaChanged&&change.maxRGB<=1,JSON.stringify(change));
   await old.evaluate(e=>e.remove());assert.deepEqual(await geometry(p),actual);const restored=await rasterChange(p,before,await shot());assert.ok(restored.sameSize&&!restored.alphaChanged&&restored.maxRGB<=1,JSON.stringify(restored));
 }
 if(width===320&&scale===3){
   // Real foreground-only raster for common wide marks in each actual shape.
   for(const kind of kinds)for(const name of names.slice(0,3)){
     await render(p,dir,scale,kind==="row"?row(name):shape(kind,name));const glyph=p.locator(".ap-mark"),g=(await geometry(p))[0];
     const clip={x:0,y:Math.max(0,Math.floor(g.box.top-64)),width,height:Math.ceil(g.box.bottom+64)-Math.max(0,Math.floor(g.box.top-64))};
     const region={left:Math.floor(g.box.left),right:Math.ceil(g.box.right),top:Math.floor(g.box.top)-clip.y,bottom:Math.ceil(g.box.bottom)-clip.y};
     const shot=async()=>{await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));return p.screenshot({clip,animations:"disabled",scale:"css"});},before=await shot();await glyph.evaluate(e=>e.style.setProperty("-webkit-text-fill-color","transparent","important"));
     const hidden=await shot();await glyph.evaluate(e=>e.style.removeProperty("-webkit-text-fill-color"));
     const ink=await rasterChange(p,before,hidden,region);assert.ok(painted(ink),JSON.stringify({kind,name,ink}));
     assert.deepEqual((await geometry(p))[0],g);const restored=await rasterChange(p,await shot(),hidden,region);assert.ok(painted(restored),JSON.stringify({kind,name,restored}));
   }
   // The old two-line cap lost the final e when the enlarged mark took
   // its required width. The actual padded scroll reader must paint it.
   for(const name of ["👩‍💻 Example","International encyclopedia"]){
     await render(p,dir,scale,row(name));const title=p.locator(".ap-row .ap-copy strong");await title.scrollIntoViewIfNeeded();
     const g=await title.evaluate(e=>{const n=e.firstChild,q=new Range();q.setStart(n,n.length-1);q.setEnd(n,n.length);const r=q.getBoundingClientRect(),b=e.getBoundingClientRect();return {rect:r.toJSON(),box:b.toJSON(),hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
     assert.ok(g.rect.width>0&&g.rect.height>0&&g.rect.bottom<=g.box.bottom+2&&g.hit,JSON.stringify(g));
     const clip={x:Math.floor(g.rect.left),y:Math.floor(g.rect.top),width:Math.ceil(g.rect.right)-Math.floor(g.rect.left),height:Math.ceil(g.rect.bottom)-Math.floor(g.rect.top)};
     const shot=()=>p.screenshot({clip,animations:"disabled",scale:"css"}),before=await shot();await title.evaluate(e=>e.style.setProperty("-webkit-text-fill-color","transparent","important"));
     const invisible=await shot();await title.evaluate(e=>e.style.removeProperty("-webkit-text-fill-color"));const ink=await rasterChange(p,before,invisible);
     assert.ok(ink.sameSize&&ink.changed>10&&ink.maxRGB>32,JSON.stringify({name,ink}));const restored=await rasterChange(p,await shot(),invisible);assert.ok(restored.sameSize&&restored.changed>10&&restored.maxRGB>32,JSON.stringify({name,restored}));
   }
   // A valid, exceptionally wide single grapheme still has its exact mark
   // text; only its decorative paint is clipped within its own aperture.
   for(const kind of kinds){await render(p,dir,scale,kind==="row"?row(giant):shape(kind,giant));const glyph=p.locator(".ap-mark"),g=(await geometry(p))[0];
     assert.equal(g.mark,mark(giant));assert.equal(g.title,"Example title");assert.ok(g.titleLines.length&&g.titleLines.every(r=>r.left>=g.titleBox.left-.6&&r.right<=g.titleBox.right+.6&&r.top>=g.titleBox.top-2&&r.bottom<=g.titleBox.bottom+2));assert.ok(g.scroll>g.client&&g.copy.width>=80&&g.overflow<=width+1&&g.box.width<=width*.45+1,JSON.stringify(g));
     const clip={x:0,y:Math.max(0,Math.floor(g.box.top-64)),width,height:Math.ceil(g.box.bottom+64)-Math.max(0,Math.floor(g.box.top-64))};
     const region={left:Math.floor(g.box.left),right:Math.ceil(g.box.right),top:Math.floor(g.box.top)-clip.y,bottom:Math.ceil(g.box.bottom)-clip.y};
     const shot=async()=>{await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));return p.screenshot({clip,animations:"disabled",scale:"css"});};
     // Hide only foreground ink; the colored mark background is not evidence of a visible glyph.
     const foreground=async()=>{const before=await shot(),prior=await glyph.evaluate(e=>{const style=e.style.cssText;e.style.setProperty("-webkit-text-fill-color","transparent","important");return style;});
       try{return {before,hidden:await shot()};}finally{await glyph.evaluate((e,style)=>e.style.cssText=style,prior);}};
     const {before,hidden}=await foreground(),change=await rasterChange(p,before,hidden,region);assert.ok(painted(change),JSON.stringify({kind,change}));assert.deepEqual((await geometry(p))[0],g);const restored=await rasterChange(p,await shot(),hidden,region);assert.ok(painted(restored),JSON.stringify({kind,restored}));
     // A background-only mark with still-present exact text must fail the same paint oracle.
     const prior=await glyph.evaluate(e=>{const style=e.style.cssText;e.style.setProperty("-webkit-text-fill-color","transparent","important");return style;});
     try{assert.deepEqual((await geometry(p))[0],g);const blank=await foreground(),absent=await rasterChange(p,blank.before,blank.hidden,region);assert.ok(!painted(absent),JSON.stringify({kind,absent}));}
     finally{await glyph.evaluate((e,style)=>e.style.cssText=style,prior);}
     assert.deepEqual((await geometry(p))[0],g);const recovered=await rasterChange(p,await shot(),hidden,region);assert.ok(painted(recovered),JSON.stringify({kind,recovered}));
   }
 }
});
