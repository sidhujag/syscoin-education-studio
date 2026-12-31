// Detached Tasks list heading and read-only Refresh label. No roster, task,
// filter, read, activation or application runtime is mounted.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const {assertTextInkRegions}=require("./support/static_text_ink.cjs");
const portal=path.resolve(__dirname,"../portal"),css=fs.readFileSync(path.join(portal,"style.css"),"utf8");
const source=fs.readFileSync(path.join(portal,"worklog.js"),"utf8"),markup=fs.readFileSync(path.join(portal,"index.html"),"utf8");
assert.match(source,/const row=node\("div","task-nav"\);\s*if\(page.parent[\s\S]*?if\(caption\)row.append\(node\("strong","",caption\)\);\s*row.append\(action\("Refresh"/);
assert.match(source,/heading\(box,selection\?"Choose a task":page.filter\?"Tasks with "\+display\(data.names,page.filter\):"All tasks"\)/);
assert.match(markup,/<details class="learn learn-item" id="task-directory" data-work-tool hidden>\s*<summary>Tasks<\/summary>\s*<div id="directory-work"><\/div>/);
const cases=[];
for(const [width,height,scale,coarse] of [[320,340,1,true],[320,340,2,true],[320,340,3,true],[390,340,2,true],[390,340,3,true],[568,300,1,true],[568,300,3,true],[1180,760,1,false]])for(const caption of ["All tasks","Tasks with Alexandra"])cases.push({width,height,scale,coarse,caption});
cases.push({width:320,height:340,scale:3,coarse:true,caption:"Tasks with Alexandriamariaveronicasalvador",long:true});
// A long heading can exceed the reader aperture. Measure each real wrapped
// word fragment in the viewport, not an offscreen whole-element screenshot.
async function assertWordInk(p,label){
 const fragments=await label.evaluate(e=>{
  const n=e.firstChild,q=new Range();
  return [...n.data.matchAll(/\S+/gu)].flatMap(m=>{q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);return [...q.getClientRects()].filter(r=>r.width&&r.height).map((_,part)=>({start:m.index,end:m.index+m[0].length,part}));});
 });
 assert.ok(fragments.length>0);
 for(const fragment of fragments){
  await label.evaluate((e,f)=>{const n=e.firstChild,q=new Range();q.setStart(n,f.start);q.setEnd(n,f.end);const r=[...q.getClientRects()].filter(r=>r.width&&r.height)[f.part];scrollBy({top:r.top+r.height/2-innerHeight/2,behavior:"instant"});},fragment);
  const geometry=()=>label.evaluate((e,f)=>{
   const n=e.firstChild,q=new Range();q.setStart(n,f.start);q.setEnd(n,f.end);const r=[...q.getClientRects()].filter(r=>r.width&&r.height)[f.part],b=e.getBoundingClientRect();
   return {text:n.data,word:n.data.slice(f.start,f.end),box:b.toJSON(),fragment:r.toJSON(),scroll:[scrollX,scrollY],viewport:[innerWidth,innerHeight],
    full:r.left>=Math.max(0,b.left)-.6&&r.right<=Math.min(innerWidth,b.right)+.6&&r.top>=-.6&&r.bottom<=innerHeight+.6,
    hit:e.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))};
  },fragment);
  const original=await geometry(),r=original.fragment;assert.ok(original.full&&original.hit,JSON.stringify(original));
  const x=Math.ceil(r.left),y=Math.ceil(r.top),right=Math.floor(r.right),bottom=Math.floor(r.bottom),clip={x,y,width:right-x,height:bottom-y};
  assert.ok(clip.width>0&&clip.height>0&&x>=0&&y>=0&&right<=original.viewport[0]&&bottom<=original.viewport[1],JSON.stringify(original));
  const shot=()=>p.screenshot({clip,scale:"css",animations:"disabled"});
  await assertTextInkRegions(p,label,{geometry,original,shot,regions:[{left:0,top:0,right:clip.width,bottom:clip.height}],labelText:original.word});
 }
}
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const scenario of cases)for(const dir of ["ltr","rtl"])test("Tasks list heading · "+[scenario.width,scenario.scale,scenario.caption,dir].join(" "),async t=>{
 const {width,height,scale,coarse,caption,long}=scenario;
 const p=await browser.newPage({viewport:{width,height},hasTouch:coarse,isMobile:coarse,offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());const traffic=[];
 await p.route("**/*",r=>{traffic.push(r.request().url());return r.abort();});
 await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section id="activity"><section class="panel" id="work-tools"><details class="learn learn-item" id="task-directory" data-work-tool open><summary>Tasks</summary><div id="directory-work"><div class="task-page"><div class="task-nav"><strong></strong><button class="task-refresh" type="button">Refresh</button></div><p class="task-empty">No tasks on this page.</p></div></div></details></section></section></main></html>');
 const result=await p.evaluate(({caption,scale})=>{
  const row=document.querySelector(".task-nav"),heading=row.querySelector("strong"),refresh=row.querySelector("button");heading.textContent=caption;
  const es=[...document.querySelectorAll("html,body,main,main *")],sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));
  es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  const rect=e=>{const a=e.getBoundingClientRect(),b=row.getBoundingClientRect();return [a.x-b.x,a.y-b.y,a.width,a.height]};
  const geometry=()=>({row:rect(row),heading:rect(heading),refresh:rect(refresh),body:rect(document.querySelector(".task-empty"))});
  const measure=document.createElement("span"),s=getComputedStyle(heading);
  Object.assign(measure.style,{position:"fixed",visibility:"hidden",whiteSpace:"nowrap",fontFamily:s.fontFamily,fontSize:s.fontSize,fontWeight:s.fontWeight,letterSpacing:s.letterSpacing,wordSpacing:s.wordSpacing});document.body.append(measure);
  function words(){return [...heading.textContent.matchAll(/\S+/gu)].map(m=>{measure.textContent=m[0];const q=new Range();q.setStart(heading.firstChild,m.index);q.setEnd(heading.firstChild,m.index+m[0].length);const rs=[...q.getClientRects()].filter(r=>r.width>0&&r.height>0);return {word:m[0],natural:measure.getBoundingClientRect().width,lines:new Set(rs.map(r=>Math.round(r.top*4)/4)).size};});}
  const current={geometry:geometry(),words:words()},saved=heading.style.cssText;
  heading.style.flex="1";heading.style.overflowWrap="anywhere";
  const previous={geometry:geometry(),words:words()};heading.style.cssText=saved;measure.remove();
  let total=0,full=0,hit=0;
  for(const el of [heading,refresh]){const text=el.firstChild;for(let i=0;i<text.length;i++){
    if(/\s/u.test(text.data[i]))continue;const q=new Range();q.setStart(text,i);q.setEnd(text,i+1);let r=q.getBoundingClientRect();
    scrollBy({top:r.top+r.height/2-innerHeight/2,behavior:"instant"});r=q.getBoundingClientRect();const c=el.getBoundingClientRect();
    total++;full+=Number(r.width>0&&r.height>0&&r.left>=Math.max(0,c.left)-.6&&r.right<=Math.min(innerWidth,c.right)+.6&&r.top>=-.6&&r.bottom<=innerHeight+.6);
    hit+=Number(el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)));
  }}
  const a=current.geometry.heading,b=current.geometry.refresh,overlap=Math.min(a[0]+a[2],b[0]+b[2])>Math.max(a[0],b[0])+.6&&Math.min(a[1]+a[3],b[1]+b[3])>Math.max(a[1],b[1])+.6;
  document.addEventListener("click",e=>{window.activated=true;e.preventDefault();});
  return {current,previous,total,full,hit,overlap,doc:document.documentElement.scrollWidth};
 },{caption,scale});
 console.log("TASK_HEADING_LAYOUT",JSON.stringify({scenario,dir,result}));
 const broken=state=>state.words.filter(w=>w.natural<=state.geometry.row[2]+.5&&w.lines!==1);
 assert.ok(result.total===result.full&&result.total===result.hit&&!result.overlap&&result.doc<=width,JSON.stringify(result));
 assert.deepEqual(broken(result.current),[],JSON.stringify(result));
 if(!long&&!broken(result.previous).length)assert.deepEqual(result.current.geometry,result.previous.geometry);
 if(long)assert.ok(result.current.words.some(w=>w.natural>result.current.geometry.row[2]&&w.lines>1));
 assert.equal(await p.locator(".task-nav>strong").textContent(),caption);
 // Focal enlarged ordinary, landscape and overlong cases. Neither heading
 // geometry nor the Refresh target proves the other label's actual glyph ink.
 if(width===320&&scale===3&&(caption==="All tasks"||long)||width===568&&scale===3&&caption==="Tasks with Alexandra"){
  const reader=await p.evaluate(()=>[scrollX,scrollY]);
  try{await assertWordInk(p,p.locator(".task-nav>strong"));await assertWordInk(p,p.locator(".task-nav>button"));}
  finally{await p.evaluate(([x,y])=>scrollTo({left:x,top:y,behavior:"instant"}),reader);}
  assert.deepEqual(await p.evaluate(()=>[scrollX,scrollY]),reader);
 }

 const refresh=p.getByRole("button",{name:"Refresh",exact:true});assert.equal(await refresh.count(),1);
 await p.keyboard.press("Tab");assert.ok(await p.locator("#task-directory>summary").evaluate(e=>e===document.activeElement));await p.keyboard.press("Tab");
 assert.ok(await refresh.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 await refresh.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
 assert.ok(await refresh.evaluate((e,c)=>{const r=e.getBoundingClientRect();return (!c||r.width>=44&&r.height>=44)&&r.left>=-.6&&r.right<=innerWidth+.6&&r.top>=-.6&&r.bottom<=innerHeight+.6&&e.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));},coarse));
 assert.equal(await p.evaluate(()=>!!window.activated),false);assert.deepEqual(traffic,[]);
});
