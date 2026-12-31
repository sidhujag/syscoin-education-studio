// Only detached fictional chooser markup and its display-mark helper.
// No app/catalog, identity, actual provider, launch or activation.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const {rasterChange}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal"),css=["style.css","apps-shell.css"].map(p=>fs.readFileSync(path.join(portal,p),"utf8")).join("\n");
const shell=fs.readFileSync(path.join(portal,"apps-shell.js"),"utf8"),ui=fs.readFileSync(path.join(portal,"ui.js"),"utf8");
assert.match(shell,/const title=authoredDisplayName\(app.name\)\|\|String\(app.id\);\s*const mark=node\("span","apps-letter",displayMark\(title\)\);\s*mark.ariaHidden="true";\s*row.append\(mark,node\("strong","",title\),node\("small","",appSource\(app\)\)\)/);
const markSource=ui.slice(ui.indexOf("const displaySegmenter="),ui.indexOf("export function avatarInitials")),nameSource=ui.slice(ui.indexOf("export const visibleName="),ui.indexOf("// Reserve complete rendered labels"));
const displayMark=new Function((markSource+nameSource).replace(/^export /gm,"")+"\nreturn displayMark;")();
const names=["Writing","文章","ملاحظات"],marks=names.map(displayMark);
assert.deepEqual(marks,["W","文","م"]);
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,height] of [[320,340],[568,300],[1180,760]])for(const scale of [1,2,3])for(const forcedColors of ["none","active"])test("Chooser generated mark · "+[width,scale,forcedColors].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},forcedColors,offline:true,serviceWorkers:"block",reducedMotion:"reduce",hasTouch:true});
 t.after(()=>p.close());const traffic=[];await p.route("**/*",r=>{traffic.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog class="apps-chooser"><div class="apps-search-row"><input type="search" aria-label="Find an app"></div><div class="apps-found"></div><button type="button" class="apps-browse">Browse apps</button></dialog></html>');
 const ordinary=await p.evaluate(({scale,names,marks})=>{
  const menu=document.querySelector("dialog"),list=menu.querySelector(".apps-found");
  for(const [i,name] of names.entries()){const row=document.createElement("button"),mark=document.createElement("span"),title=document.createElement("strong"),source=document.createElement("small");row.type="button";row.className="apps-result";mark.className="apps-letter";mark.ariaHidden="true";mark.textContent=marks[i];title.textContent=name;source.textContent="Fictional provider";row.title=name+" · Fictional provider";row.append(mark,title,source);list.append(row);}
  menu.showModal();menu.style.left="8px";menu.style.top="8px";
  const es=[...menu.querySelectorAll("*")],sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  document.addEventListener("click",e=>{window.activated=true;e.preventDefault();});
  if(scale!==1)return null;
  const labels=[...list.querySelectorAll(".apps-letter")],layout=()=>[...list.querySelectorAll(".apps-result,.apps-result>*")].map(e=>{const {x,y,width,height}=e.getBoundingClientRect();return [x,y,width,height]});
  const current=layout(),saved=labels.map(e=>e.style.cssText);for(const e of labels){e.style.width="34px";e.style.height="34px";e.style.minWidth="0";e.style.aspectRatio="auto";}
  const previous=layout();labels.forEach((e,i)=>e.style.cssText=saved[i]);return {current,previous};
 },{scale,names,marks});
 if(ordinary)assert.deepEqual(ordinary.current,ordinary.previous);
 const results=[];let index=0;
 for(const mark of await p.locator(".apps-letter").all()){
  await mark.evaluate(e=>e.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"}));
  const data=await mark.evaluate(e=>{
   const box=e.getBoundingClientRect(),row=e.parentElement,title=e.nextElementSibling,source=title.nextElementSibling,menu=e.closest("dialog"),list=e.closest(".apps-found");
   const rect=r=>[r.left,r.top,r.width,r.height],within=(a,b)=>a.left>=b.left-.5&&a.right<=b.right+.5&&a.top>=b.top-.5&&a.bottom<=b.bottom+.5;
   const glyphs=el=>{const q=new Range();q.selectNodeContents(el);return [...q.getClientRects()].filter(r=>r.width>0&&r.height>0);};
   const ink=glyphs(e),viewport={left:0,top:0,right:innerWidth,bottom:innerHeight};
   const own=ink.length>0&&ink.every(r=>within(r,box)&&within(r,viewport)&&row.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));
   // The ordinary provider font's Range is one pixel above its 16.8px
   // line box on native Chrome. Keep the horizontal/paint checks separate.
   const copy=[title,source].every(el=>{const b=el.getBoundingClientRect();return glyphs(el).every(r=>r.left>=b.left-.5&&r.right<=b.right+.5&&r.top>=b.top-1.1&&r.bottom<=b.bottom+1.1)&&el.scrollWidth<=el.clientWidth+1;});
   return {text:e.textContent,box:rect(box),glyphs:ink.map(rect),own,copy,hidden:e.getAttribute("aria-hidden"),square:Math.abs(box.width-box.height)<.5,viewport:within(box,viewport),horiz:menu.scrollWidth<=menu.clientWidth+1&&list.scrollWidth<=list.clientWidth+1};
  });
  const raster=scale>1||index===0;
  if(raster){
   const [x,y,w,h]=data.box,all=[data.box,...data.glyphs];
   // Clip screenshots to the mark and its actual potential overhang.
   // The unrelated forced-color input caret can repaint across frames.
   const left=Math.max(0,Math.floor(Math.min(...all.map(r=>r[0])))-6),top=Math.max(0,Math.floor(Math.min(...all.map(r=>r[1])))-6);
   const right=Math.min(width,Math.ceil(Math.max(...all.map(r=>r[0]+r[2])))+6),bottom=Math.min(height,Math.ceil(Math.max(...all.map(r=>r[1]+r[3])))+6);
   const clip={x:left,y:top,width:right-left,height:bottom-top};
   const region={left:Math.floor(x)-left,right:Math.ceil(x+w)-left,top:Math.floor(y)-top,bottom:Math.ceil(y+h)-top};
   const shot=()=>p.screenshot({clip,animations:"disabled",caret:"hide",scale:"css"});
   const original=await shot();
   // Removing only overflow clipping must not reveal pixels outside a mark.
   await mark.evaluate(e=>e.style.overflow="visible");const revealed=await shot();await mark.evaluate(e=>e.style.removeProperty("overflow"));
   data.reveal=await rasterChange(p,original,revealed,region);
   // Positive native ink, not a blank square or bounding-box-only assertion.
   await mark.evaluate(e=>e.textContent="");const blank=await shot();
   const blankBox=await mark.evaluate(e=>{const r=e.getBoundingClientRect();return [r.left,r.top,r.width,r.height];});
   await mark.evaluate((e,text)=>e.textContent=text,data.text);data.blank=await rasterChange(p,original,blank,region);
   assert.deepEqual(blankBox,data.box);
  }
  results.push(data);index++;
 }
 console.log("CHOOSER_MARK_GEOMETRY",JSON.stringify({width,height,scale,forcedColors,results}));
 assert.deepEqual(results.map(r=>r.text),marks);
 for(const r of results){
  assert.ok(r.own&&r.copy&&r.square&&r.viewport&&r.horiz&&r.hidden==="true",JSON.stringify(r));
  if(scale===1)assert.deepEqual(r.box.slice(2),[34,34]);
  if(r.reveal){assert.ok(r.reveal.sameSize&&!r.reveal.alphaChanged&&r.reveal.outsideMaxRGB<=2,JSON.stringify(r));assert.ok(r.blank.sameSize&&r.blank.insideMaxRGB>20,JSON.stringify(r));}
 }
 await p.getByRole("searchbox",{name:"Find an app"}).focus();await p.keyboard.press("Tab");
 const first=p.getByRole("button",{name:"Writing Fictional provider",exact:true});assert.ok(await first.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 assert.equal(await p.evaluate(()=>!!window.activated),false);assert.deepEqual(traffic,[]);
});
