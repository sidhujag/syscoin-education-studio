// Literal passive Apps search form geometry and native artwork only.
// No app action, query execution, category change, submit or network.
const fs=require("node:fs"),path=require("node:path"),a=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const {rasterChange}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal"),r=n=>fs.readFileSync(path.join(portal,n),"utf8"),css=r("apps.css"),source=r("apps.js");
for(const literal of ['search.append(icon("search"),input)','search.append(filter);filters(filter,input)','search:"M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0zm-2 5 6 6"'])a.ok(source.includes(literal),literal);
const original=css.replace(".ap-search svg{position:absolute;inset-inline-start:11px;",".ap-search svg{position:absolute;left:11px;")
 .replace(".ap-panel .ap-search input[type=search]{padding-inline-start:36px;",".ap-panel .ap-search input[type=search]{padding-left:36px;");
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const matrix=[];
for(const width of [320,390,568,1180])for(const scale of [1,2,3])for(const dir of ["ltr","rtl"])matrix.push([width,scale,dir,"find"]);
for(const width of [320,1180])for(const dir of ["ltr","rtl"])for(const mode of ["apps","operations"])matrix.push([width,1,dir,mode]);
for(const [width,scale,dir,mode] of matrix)test("Apps search logical magnifier "+[width,scale+"x",dir,mode].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block",reducedMotion:"reduce"}),requests=[];
 await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});t.after(async()=>{await p.close();a.deepEqual(requests,[])});
 const select=mode==="operations"?"":'<select data-find="'+(mode==="find")+'" aria-label="Category"><option>All</option><option>People</option></select>';
 const label=mode==="find"?"Find in Studio":mode==="apps"?"Search apps":"Find an operation";
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+r("style.css")+'</style><style id="theme">'+original+'</style><style>'+r("apps-shell.css")+'</style>'+
  '<div class="ap-panel" style="width:100%;height:640px"><div class="ap-scroll"><main class="ap-content"><form class="ap-search"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0zm-2 5 6 6"/></svg><input type="search" aria-label="'+label+'" placeholder="'+label+'">'+select+'</form></main></div></div></html>');
 await p.evaluate(scale=>{
  const panel=document.querySelector(".ap-panel"),nodes=[panel,...panel.querySelectorAll("*")].filter(n=>n instanceof HTMLElement),sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
  if(scale!==1)nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  window.activations=0;for(const type of ["click","change","submit"])document.addEventListener(type,e=>{window.activations++;e.preventDefault();e.stopImmediatePropagation();},{capture:true});
 },scale);
 const input=p.locator(".ap-search input"),filter=p.locator(".ap-search select"),icon=p.locator(".ap-search svg");
 const geometry=()=>p.evaluate(()=>{
  const form=document.querySelector(".ap-search"),i=form.querySelector("input"),s=form.querySelector("select"),g=form.querySelector("svg"),
   box=e=>e?.getBoundingClientRect().toJSON()||null,r=box(i),sr=box(s),gr=box(g),hit=e=>{const b=e.getBoundingClientRect();return e.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));};
  const within=(a,b)=>a.left>=b.left-.5&&a.right<=b.right+.5&&a.top>=b.top-.5&&a.bottom<=b.bottom+.5;
  const overlap=(a,b)=>b&&Math.max(0,Math.min(a.right,b.right)-Math.max(a.left,b.left))*Math.max(0,Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top));
  const style=getComputedStyle(i),inset=getComputedStyle(g).insetInlineStart,rtl=getComputedStyle(form).direction==="rtl";
  return {form:box(form),input:r,select:sr,icon:gr,within:within(gr,r),overlap:overlap(gr,sr)||0,
   native:[hit(i),s?hit(s):true],padding:[style.paddingInlineStart,style.paddingInlineEnd,style.paddingLeft,style.paddingRight],inset,
   logicalDistance:rtl?r.right-gr.right:gr.left-r.left,layout:getComputedStyle(form).display,
   sideBySide:!!s&&Math.min(r.bottom,sr.bottom)>Math.max(r.top,sr.top),
   spill:document.querySelector(".ap-scroll").scrollWidth-document.querySelector(".ap-scroll").clientWidth};
 });
 const initialForm=(await geometry()).form,clip={x:Math.floor(initialForm.left),y:Math.floor(initialForm.top)};
 clip.width=Math.ceil(initialForm.right)-clip.x;clip.height=Math.ceil(initialForm.bottom)-clip.y;
 const shot=()=>p.screenshot({clip,scale:"css",animations:"disabled",caret:"hide"});
 const region=r=>({left:Math.floor(r.left)-clip.x,right:Math.ceil(r.right)-clip.x,top:Math.floor(r.top)-clip.y,bottom:Math.ceil(r.bottom)-clip.y});
 // Real native masks can restore the same form with antialias rounding
 // (observed RGB delta 1, or 4 at two pixels; exact unchanged geometry).
 // Require no alpha change or stronger pixel difference, while positive
 // icon and native value ink below must exceed that bound substantially.
 const parity=change=>a.ok(change.sameSize&&!change.alphaChanged&&change.maxRGB<=4,JSON.stringify(change));
 async function paint(g){
  const shown=await shot();const initial=await icon.getAttribute("style");let blank;
  try{await icon.evaluate(e=>e.style.setProperty("visibility","hidden","important"));a.deepEqual(await geometry(),g);blank=await shot();}
  finally{await icon.evaluate((e,initial)=>initial===null?e.removeAttribute("style"):e.setAttribute("style",initial),initial);}
  a.deepEqual(await geometry(),g);
  const inputPaint=await rasterChange(p,shown,blank,region(g.input)),selectPaint=g.select?await rasterChange(p,shown,blank,region(g.select)):null;
  parity(await rasterChange(p,shown,await shot()));
  a.ok(inputPaint.maxRGB>16,"Actual positive search artwork ink");
  return {shown,inputInk:inputPaint.insideChanged,selectInk:selectPaint?.insideChanged||0,total:inputPaint.changed,inputStrong:inputPaint.insideMaxRGB,selectStrong:selectPaint?.insideMaxRGB||0,outside:inputPaint.outsideMaxRGB};
 }
 const old=await geometry(),before=await paint(old);
 await p.evaluate(s=>document.querySelector("#theme").textContent=s,css);
 const next=await geometry(),after=await paint(next);
 console.log("AP_SEARCH_ICON",JSON.stringify({width,scale,dir,mode,old,next,before:{inputInk:before.inputInk,selectInk:before.selectInk,total:before.total},after:{inputInk:after.inputInk,selectInk:after.selectInk,total:after.total}}));
 a.ok(next.within&&next.overlap===0&&next.icon.width>0&&next.icon.height>0&&next.native.every(Boolean)&&next.spill<=1,JSON.stringify(next));
 a.ok(after.inputStrong>16&&after.selectStrong<=4&&after.outside<=4,JSON.stringify({inputStrong:after.inputStrong,selectStrong:after.selectStrong,outside:after.outside}));
 a.deepEqual([next.form,next.input,next.select,next.native,next.layout,next.spill],[old.form,old.input,old.select,old.native,old.layout,old.spill]);
 a.equal(next.padding[0],"36px");a.equal(next.padding[1],"11px");a.equal(next.logicalDistance,11);
 if(dir==="ltr"){a.deepEqual(next,old);parity(await rasterChange(p,before.shown,after.shown));}
 if(dir==="rtl"&&old.sideBySide&&scale===1){a.ok(!old.within&&old.overlap>0&&before.selectStrong>16,JSON.stringify({old,before:{selectInk:before.selectInk}}));}
 // A real long native field value may scroll internally, but neither its
 // visible text nor the native clear affordance may intrude on the icon.
 const value=dir==="rtl"?"مراجعة نتائج المشروع الحالية":"Review current project results";
 await input.evaluate((e,value)=>e.value=value,value);await input.focus();
 await input.evaluate(e=>e.setSelectionRange(0,0));a.ok(await input.evaluate(e=>e===document.activeElement));
 const withValue=await shot();await input.evaluate(e=>e.style.color="transparent");const withoutText=await shot();
 await input.evaluate(e=>e.style.removeProperty("color"));
 const textPaint=await rasterChange(p,withValue,withoutText,region(next.icon));
 a.ok(textPaint.insideMaxRGB<=4,JSON.stringify(textPaint));a.ok(textPaint.maxRGB>16,"Native field has actual text ink");
 if(mode!=="operations"){
   await p.keyboard.press("Tab");a.ok(await filter.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
   await p.keyboard.press("Shift+Tab");a.ok(await input.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 }
 a.equal(await input.inputValue(),value);a.equal(await p.evaluate(()=>window.activations),0);
});
