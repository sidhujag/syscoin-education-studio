// Passive fictional app identity text only; no installation, access,
// confirmation, account, request, provider, activation or operational UI.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{spawnSync}=require("node:child_process");
const {test,before,after}=require("node:test"),{chromium,webkit}=require("playwright-core"),{rasterChange}=require("./support/static_raster.cjs");
const root=path.join(__dirname,".."),read=f=>fs.readFileSync(path.join(root,f),"utf8");
const apps=read("portal/apps.js"),ui=read("portal/ui.js"),css=["style.css","participants.css","apps.css","apps-shell.css"].map(n=>read("portal/"+n)).join("\n"),moduleUri="data:text/javascript;base64,"+Buffer.from(ui).toString("base64");
const parentMarkup='    main.append(div("identity",logo(item.name),div("copy",node("strong","",item.name),hint(line(item.provider,app)))));';
const correctedMarkup='    const title=authoredDisplayName(item.name)||String(app);\n    main.append(div("identity",logo(title),div("copy",node("strong","",title),hint(line(item.provider,app)))));';
const matches=[parentMarkup,correctedMarkup].filter(s=>apps.includes(s));
assert.equal(matches.length,1,"exact passive identity markup");
const presentation=matches[0];
const div=apps.match(/^const div=\(cls,\.\.\.children\)=>\{[\s\S]*?^\};/m)[0],hint=apps.match(/^const hint=.*$/m)[0],logo=apps.match(/^const logo=.*$/m)[0];
const titles=["\u2800","\u2800\u2800","\u115f","\u1160","Café","\u2800Café\u2800","회의","Ordinary Notes"];
const rows=titles.map((name,i)=>({name,id:"fictional-notes-"+(100+i),provider:"Fictional provider"}));
const expected=rows.map((item,i)=>i<4?item.id:item.name);
const python=`import ast,json,sys
from pathlib import Path
tree=ast.parse(Path(sys.argv[1]).read_text())
matches=[n.test for n in ast.walk(tree) if isinstance(n,ast.If) and "value.isprintable()" in ast.unparse(n.test) and "len(value)" in ast.unparse(n.test) and "128" in ast.unparse(n.test)]
assert len(matches)==1
predicate=compile(ast.Expression(matches[0]),"<public profile text predicate>","eval")
print(json.dumps([not eval(predicate,{"key":"name","value":name}) for name in json.load(sys.stdin)]))`;
const legal=spawnSync(process.env.PYTHON||"python3",["-c",python,path.join(root,"studio/org_apps.py")],{input:JSON.stringify(titles),encoding:"utf8"});
assert.equal(legal.status,0,legal.stderr);assert.ok(JSON.parse(legal.stdout).every(Boolean));
const engine=process.env.STUDIO_STATIC_WEBKIT==="1"?webkit:chromium;let browser;
before(async()=>{browser=await engine.launch(engine===chromium?{executablePath:process.env.CHROME_PATH}:{})});
after(()=>browser?.close());
for(const [width,height,scale] of [[320,640,2],[1180,640,1]])for(const dir of ["ltr","rtl"])
test("Passive app primary preview title · "+width+"×"+height+" "+scale+"× "+dir,async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());
 const requests=[],errors=[];p.on("pageerror",e=>errors.push(e.message));await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+' .ap-panel{height:100dvh}</style><section class="ap-panel"><div class="ap-top"><h2 class="ap-heading">Fictional preview</h2></div><div class="ap-tabs"></div><div class="ap-scroll"><div class="ap-content"></div></div><div class="ap-bar"></div></section>');
 await p.evaluate(async({moduleUri,presentation,div,hint,logo,rows,scale})=>{
  const {node,line,displayMark,authoredDisplayName}=await import(moduleUri);
  const render=Function("node","line","displayMark","authoredDisplayName","main","item","app",div+"\n"+hint+"\n"+logo+"\n"+presentation);
  const main=document.querySelector(".ap-content");
  window.raw=[];window.activations=0;document.addEventListener("click",e=>{activations++;e.preventDefault()},true);
  window.mount=i=>{
   const item=rows[i];main.replaceChildren();render(node,line,displayMark,authoredDisplayName,main,item,item.id);
   if(scale!==1){const els=[...main.querySelectorAll("*")],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));}
   raw.push(JSON.parse(JSON.stringify(item)));
  };
 },{moduleUri,presentation,div,hint,logo,rows,scale});
 const title=p.locator(".ap-identity strong"),provider=p.locator(".ap-identity .ap-hint"),identity=p.locator(".ap-identity");
 async function paint(target){
  const box=await target.boundingBox();assert.ok(box&&box.width>=1&&box.height>=1,"actual passive text box");
  const clip={x:Math.floor(box.x),y:Math.floor(box.y),width:Math.ceil(box.x+box.width)-Math.floor(box.x),height:Math.ceil(box.y+box.height)-Math.floor(box.y)};
  assert.ok(clip.x>=0&&clip.y>=0&&clip.x+clip.width<=width&&clip.y+clip.height<=height,JSON.stringify({box,clip}));
  const shot=()=>p.screenshot({clip,scale:"css",animations:"disabled"}),shown=await shot();
  const saved=await target.evaluate(el=>{const old=el.style.getPropertyValue("-webkit-text-fill-color"),priority=el.style.getPropertyPriority("-webkit-text-fill-color");el.style.setProperty("-webkit-text-fill-color","transparent","important");return {old,priority};});
  let blank;
  try{blank=await shot();}finally{await target.evaluate((el,{old,priority})=>old?el.style.setProperty("-webkit-text-fill-color",old,priority):el.style.removeProperty("-webkit-text-fill-color"),saved);}
  assert.deepEqual(await target.boundingBox(),box,"paint suppression preserves geometry");
  return rasterChange(p,shown,blank);
 }
 const actual=[];
 for(const [i,item] of rows.entries()){
  await p.evaluate(i=>mount(i),i);
  await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  const state=await identity.evaluate(el=>{
   const t=el.querySelector("strong"),p=el.querySelector(".ap-hint"),m=el.querySelector(".ap-mark"),rect=el.getBoundingClientRect(),port=el.closest(".ap-scroll");
   const fit=e=>{const r=e.getBoundingClientRect(),q=new Range();q.selectNodeContents(e);
    return r.width>0&&r.height>0&&e.scrollWidth<=e.clientWidth+1&&[...q.getClientRects()].every(v=>v.left>=r.left-.6&&v.right<=r.right+.6&&v.top>=rect.top-.6&&v.bottom<=rect.bottom+.6&&v.left>=0&&v.right<=innerWidth&&v.top>=0&&v.bottom<=innerHeight);};
   return {title:t.textContent,provider:p.textContent,mark:m.textContent,titleFit:fit(t),providerFit:fit(p),spill:Math.max(0,port.scrollWidth-port.clientWidth)};
  });
  const titleAX=await title.ariaSnapshot(),ax=await identity.ariaSnapshot(),ink=await paint(title),providerInk=await paint(provider);
  actual.push({...state,titleAX,ax,ink,providerInk});
 }
 console.log("PASSIVE_APP_PREVIEW_TITLE",JSON.stringify({engine:engine.name(),width,height,scale,dir,actual}));
 assert.deepEqual(await p.evaluate(()=>raw),rows);assert.equal(await p.evaluate(()=>activations),0);assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);
 assert.equal(await p.getByRole("button").count(),0,"no operational controls mounted");
 assert.deepEqual(actual.map(x=>x.provider),rows.map(x=>x.provider+" · "+x.id));
 assert.ok(actual.every((x,i)=>x.providerFit&&x.spill<=1&&x.ax.includes(rows[i].provider)&&x.ax.includes(rows[i].id)&&x.providerInk.sameSize&&x.providerInk.maxRGB>=24));
 assert.ok(actual.slice(4).every(x=>x.titleFit&&x.ink.sameSize&&x.ink.changed>3&&x.ink.maxRGB>=24),"positive ordinary/mixed ink controls");
 for(const [i,x] of actual.entries()){
  assert.equal(x.title,expected[i],"exact visible authored name or exact identity only when wholly blank");
  assert.ok(x.titleAX.includes(i===5?"Café":expected[i]),x.titleAX);
  assert.ok(x.titleFit&&x.ink.sameSize&&x.ink.changed>3&&x.ink.maxRGB>=24,JSON.stringify(x));
 }
 assert.deepEqual(actual.map(x=>x.mark),["F","F","F","F","C","C","회","O"]);
});
