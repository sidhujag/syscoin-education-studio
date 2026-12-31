// Detached fictional linked-discussion preview only. No app, task, message
// records, network, link activation or action.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const {rasterChange}=require("./support/static_raster.cjs");
const portal=path.resolve(__dirname,"../portal"),read=n=>fs.readFileSync(path.join(portal,n),"utf8");
const css=read("style.css"),ui=read("ui.js"),work=read("worklog.js");
const node=ui.match(/export function node\(tag, cls, value\) \{[\s\S]*?\n}/)[0].replace("export ","");
const marker='    for(const {m,id,title,author,amended} of discussions){';
const loop=work.indexOf(marker),start=work.indexOf('      const by=node("div","task-byline");',loop),end=work.indexOf("      row.append(go);",start);
assert.ok(loop>=0&&start>loop&&end>start);
const actual=work.slice(start,end),oldBody='go.append(by,node("span","task-sample",author+" · "+m.body));';
const newBody='const sample=node("span","task-sample");\n      sample.append(author+" · ",node("bdi","",String(m.body)));\n      go.append(by,sample);';
const prior=actual.replace(newBody,oldBody);
assert.notEqual(actual,prior,"The original single-run control must stay independent");
assert.match(actual,/task-sample/);assert.match(actual,/go\.append\(by,/);
assert.match(actual,/node\("small","task-source-id",mark\)/);
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function pageFor(t,width=480){
 const p=await browser.newPage({viewport:{width,height:360},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});t.after(()=>assert.deepEqual(requests,[]));
 return p;
}
async function render(p,dir,author,body,reference=false,marked=true){
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><section class="task-page"><div class="task-source"><button type="button" class="task-conversation"></button></div></section></main></html>');
 await p.evaluate(({node,code,author,body,marked})=>{
  const go=document.querySelector(".task-conversation");
  const render=Function("go","author","m","id","title","amended","marks","now",node+'\nconst timestamp=()=>node("time","","Just now");\n'+code);
  render(go,author,{body},"example:17","Fictional discussion",marked?"Amended · historical discussion":"",new Map(marked?[["example:17","Message #17"]]:[]),0);
 },{node,code:reference?prior:actual,author,body,marked});
 const raw=author+" · "+body,sample=p.locator(".task-sample");
 assert.equal(await sample.textContent(),raw);
 assert.equal(await p.locator(".task-source-id").count(),marked?1:0);
 if(marked)assert.equal(await p.locator(".task-source-id").textContent(),"Message #17");
 const name=("Fictional discussion Just now "+(marked?"Amended · historical discussion Message #17 ":"")+raw).replace(/\s+/g," ").trim();
 assert.equal(await p.getByRole("button",{name,exact:true}).count(),1,"Exact full accessible name, even in a clipped visual preview");
 return sample;
}
async function position(p,author,body){
 return p.locator(".task-sample").evaluate((s,{author,body})=>{
  const bdi=s.querySelector("bdi"),n=bdi?bdi.firstChild:s.firstChild,offset=bdi?0:author.length+3;
  const range=(a,b)=>{const q=new Range();q.setStart(n,offset+a);q.setEnd(n,offset+b);return q.getBoundingClientRect().toJSON();};
  const punct=range(body.length-1,body.length),letters=[];
  for(let i=0;i<body.length-1;i++)if(!/\s/u.test(body[i]))letters.push(range(i,i+1));
  const center=r=>r.left+r.width/2,min=Math.min(...letters.map(center)),max=Math.max(...letters.map(center));
  return {punct,side:center(punct)<min?"left":center(punct)>max?"right":"middle",sameLine:letters.every(r=>Math.abs(r.top-punct.top)<.5),punctHit:s.contains(document.elementFromPoint(center(punct),punct.y+punct.height/2)),bodyDir:bdi?getComputedStyle(bdi).direction:null};
 },{author,body});
}
const shot=p=>p.screenshot({scale:"css",animations:"disabled",caret:"hide"});
async function visiblePunctuation(p,region){
 const sample=p.locator(".task-sample"),a=await shot(p);
 await sample.evaluate(e=>e.style.visibility="hidden");
 try{
  // The center of this narrow rectangle excludes adjacent glyph metrics
  // that overlap WebKit's punctuation Range by one pixel.
  const inset=region.width>3?1:0;
  const ink=await rasterChange(p,a,await shot(p),{left:region.left+inset,right:region.right-inset,top:region.top,bottom:region.bottom});
  assert.ok(ink.sameSize&&!ink.alphaChanged&&ink.insideChanged>0&&ink.insideMaxRGB>32,JSON.stringify({region,ink}));
 }finally{await sample.evaluate(e=>e.style.removeProperty("visibility"));}
}
for(const dir of ["ltr","rtl"])
test("Linked discussion body direction "+dir,async t=>{
 const p=await pageFor(t);
 for(const [author,body,expected] of [["Alex","هل انتهينا!","left"],["Alex","האם זה מוכן?","left"],["Alex","هل انتهينا؟","left"],["ميرا","Is this ready?","right"],["Alex","Is this ready?","right"]]){
  await render(p,dir,author,body,true);const old=await position(p,author,body);
  assert.ok(old.sameLine&&old.punctHit,JSON.stringify(old));
  if(dir==="ltr"&&(/!$/.test(body)||body.startsWith("האם")))assert.equal(old.side,"right","Original mixed prefix reverses RTL terminal ASCII punctuation");
  if(dir==="rtl"&&body==="Is this ready?")assert.equal(old.side,"left","Original outer paragraph reverses LTR terminal punctuation");
  const sample=await render(p,dir,author,body),now=await position(p,author,body);
  assert.ok(now.sameLine&&now.punctHit,JSON.stringify(now));
  assert.equal(now.side,expected,JSON.stringify({dir,author,body,old,now}));
  assert.equal(await sample.locator("bdi").textContent(),body);
  assert.equal(now.bodyDir,expected==="left"?"rtl":"ltr");
  await visiblePunctuation(p,now.punct);
 }
});
const geometry=p=>p.locator(".task-sample").evaluate(s=>{
 const r=s.getBoundingClientRect(),b=s.closest("button").getBoundingClientRect(),style=getComputedStyle(s);
 return {raw:s.textContent,sample:[r.x,r.y,r.width,r.height],button:[b.x,b.y,b.width,b.height],client:s.clientHeight,scroll:s.scrollHeight,clamp:style.webkitLineClamp,overflow:style.overflow,doc:document.documentElement.scrollWidth};
});
// Compare each visible character to the original unsplit preview. Chromium
// can place a shaped run one layout unit to the left or right of that text.
const preview=sample=>sample.evaluate(el=>{
 const walk=document.createTreeWalker(el,NodeFilter.SHOW_TEXT),range=new Range();
 const box=el.getBoundingClientRect(),lines=[],visible=[],edges=[];
 for(let text=walk.nextNode();text;text=walk.nextNode())for(let i=0;i<text.length;i++){
   range.setStart(text,i);range.setEnd(text,i+1);
   const r=range.getBoundingClientRect();
   lines.push(r.top);
   if(!r.width||!r.height||r.top>=box.bottom)continue;
   const hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
   visible.push([lines.length-1,text.data[i],r.bottom,el.contains(hit)]);
   edges.push(r.left,r.right);
 }
 return {lines,visible,edges,box:box.toJSON()};
});
test("Linked discussion ordinary and clamped preview preserve geometry and paint",async t=>{
 const p=await pageFor(t,320),author="Alex";
 for(const body of ["Is this ready?", "A short update: check the label (v2.1).","An exact long fictional discussion with ordinary wrapping. ".repeat(9)]){
  const legacy=await render(p,"ltr",author,body,true),old=await geometry(p),before=await preview(legacy),original=await shot(p);
  // Independent, explicitly LTR paint reference for the same two text runs.
  await legacy.evaluate((sample,length)=>{
    const run=document.createElement("span");run.dir="ltr";
    run.append(sample.firstChild.splitText(length));sample.append(run);
  },author.length+3);
  const image=await shot(p);
  const current=await render(p,"ltr",author,body),now=await geometry(p);
  assert.deepEqual(now,old);
  const after=await preview(current),paint=await shot(p);
  assert.deepEqual(after.lines,before.lines);
  assert.ok(before.visible.length>0&&before.visible.every(row=>row[3]));
  assert.deepEqual(after.visible,before.visible);
  const delta=await rasterChange(p,image,paint);
  assert.ok(delta.sameSize&&!delta.alphaChanged&&delta.maxRGB<=2,JSON.stringify(delta));
  const raw=await rasterChange(p,original,paint,before.box);
  assert.ok(raw.sameSize&&!raw.alphaChanged&&raw.outsideMaxRGB===0,JSON.stringify(raw));
  // Identical pixels already prove identical glyph positions. WebKit can
  // report different caret rectangles at a run boundary even in that case.
  if(raw.changed)for(const [i,x] of after.edges.entries()){
    assert.ok(Math.abs(x-before.edges[i])<=1/64,`Edge ${i} moved from ${before.edges[i]} to ${x}`);
  }
  assert.equal(now.clamp,"3");assert.equal(now.overflow,"hidden");
  if(body.length>120)assert.ok(now.scroll>now.client+1,JSON.stringify(now));
 }
 const rtl="هل انتهينا! هذه رسالة طويلة للقراءة. ".repeat(12);
 await render(p,"ltr",author,rtl);const g=await geometry(p);
 assert.equal(g.raw,author+" · "+rtl);assert.equal(g.clamp,"3");assert.ok(g.scroll>g.client+1&&g.doc===320,JSON.stringify(g));
});

test("Unmarked preview neither adds source reference nor duplicates author",async t=>{
 const p=await pageFor(t);
 await render(p,"ltr","Alex","هل انتهينا!",false,false);
 assert.equal(await p.locator(".task-sample bdi").count(),1);
 assert.equal((await p.locator(".task-conversation").textContent()).match(/Alex/g).length,1);
});
