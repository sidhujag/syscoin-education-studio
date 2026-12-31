// Detached fictional public app descriptors only. No app, catalog, request,
// account, provider activation, or operational workflow.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{spawnSync}=require("node:child_process");
const {test,before,after}=require("node:test"),{chromium,webkit}=require("playwright-core"),{rasterChange}=require("./support/static_raster.cjs");
const root=path.join(__dirname,".."),read=f=>fs.readFileSync(path.join(root,f),"utf8");
const css=read("portal/style.css")+"\n"+read("portal/apps-shell.css"),shell=read("portal/apps-shell.js"),ui=read("portal/ui.js"),apps=read("portal/apps.js");
const start=shell.indexOf("          row.dataset.app=String(app.id);"),end=shell.indexOf("          list.append(row);",start);
assert.ok(start>=0&&end>start,"exact current chooser presentation");
const presentation=shell.slice(start,end);
assert.match(presentation,/node\("strong","",[^\n]+\),node\("small","",appSource\(app\)\)/);
const source=apps.match(/^export const appSource=.*$/m)[0].replace("export ","");
const moduleUri="data:text/javascript;base64,"+Buffer.from(ui).toString("base64");
const titles=["\u2800","\u2800\u2800","\u115f","\u1160","Café","\u2800Café\u2800","회의","Ordinary Notes"];
const rows=titles.map((name,i)=>({name,id:"fictional-notes-"+(100+i),provider:"Fictional provider",native:false}));
const expected=rows.map((a,i)=>i<4?a.id:a.name);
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
for(const width of [320,1180])for(const dir of ["ltr","rtl"])
test("Chooser authored title · exact legal blank and visible controls "+width+" "+dir,async t=>{
 const p=await browser.newPage({viewport:{width,height:480},offline:true,serviceWorkers:"block",reducedMotion:"reduce",hasTouch:true});
 t.after(()=>p.close());const requests=[],errors=[];p.on("pageerror",e=>errors.push(e.message));await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog class="apps-chooser"><div class="apps-search-row"><input type="search" aria-label="Find an app"></div><div class="apps-found"></div><button type="button" class="apps-browse">Browse apps</button></dialog>');
 await p.evaluate(async({moduleUri,source,presentation,rows})=>{
  const {node,line,authoredDisplayName,displayMark,visibleName}=await import(moduleUri);
  const appSource=Function("line",source+";return appSource")(line);
  const build=Function("node","line","authoredDisplayName","displayMark","appSource","app","row",presentation);
  const menu=document.querySelector("dialog"),list=menu.querySelector(".apps-found");
  menu.showModal();menu.style.left="8px";menu.style.top="8px";
  window.rawTitles=[];window.activated=0;document.addEventListener("click",e=>{window.activated++;e.preventDefault()});
  window.mount=i=>{
   const app=rows[i],row=node("button","apps-result");row.type="button";
   build(node,line,authoredDisplayName,displayMark,appSource,app,row);list.replaceChildren(row);
   rawTitles.push(JSON.parse(JSON.stringify(app)));
   document.querySelector("input").focus();
  };
 },{moduleUri,source,presentation,rows});
 async function paint(target){
  const box=await target.boundingBox();if(!box||box.width<1||box.height<1)return {sameSize:true,changed:0,maxRGB:0};
  await target.scrollIntoViewIfNeeded();
  const shot=()=>target.screenshot({scale:"css",animations:"disabled"}),shown=await shot();
  const saved=await target.evaluate(el=>{const old=el.style.getPropertyValue("-webkit-text-fill-color"),priority=el.style.getPropertyPriority("-webkit-text-fill-color");
   el.style.setProperty("-webkit-text-fill-color","transparent","important");return {old,priority};});
  let blank;
  try{blank=await shot();}finally{await target.evaluate((el,{old,priority})=>old?el.style.setProperty("-webkit-text-fill-color",old,priority):el.style.removeProperty("-webkit-text-fill-color"),saved);}
  return rasterChange(p,shown,blank);
 }
 const actual=[];
 for(const [i,app] of rows.entries()){
  await p.evaluate(i=>mount(i),i);await p.keyboard.press("Tab");
  const row=p.locator(".apps-result"),title=row.locator(":scope>strong"),provider=row.locator(":scope>small");
  const state=await row.evaluate(el=>{
   const title=el.querySelector(":scope>strong"),provider=el.querySelector(":scope>small"),mark=el.querySelector(":scope>.apps-letter");
   const within=(a,b)=>a.left>=b.left-.6&&a.right<=b.right+.6;
   const fit=(e,hit=false)=>{const r=e.getBoundingClientRect(),q=new Range();q.selectNodeContents(e);
    const parts=[...q.getClientRects()].filter(v=>v.width>0&&v.height>0);
    return r.width>0&&e.scrollWidth<=e.clientWidth+1&&parts.length>0&&parts.every(v=>within(v,r)&&within(v,el.getBoundingClientRect())&&
      (!hit||el.contains(document.elementFromPoint(v.x+v.width/2,v.y+v.height/2))))};
   return {key:el.dataset.app,title:title.textContent,provider:provider.textContent,tooltip:el.title,mark:mark.textContent,markHidden:mark.ariaHidden,
    focus:el===document.activeElement&&el.matches(":focus-visible"),titleFit:fit(title),providerFit:fit(provider,true)};
  });
  const titleAX=await title.ariaSnapshot(),ax=await row.ariaSnapshot(),ink=await paint(title),providerInk=await paint(provider);
  actual.push({...state,titleAX,ax,ink,providerInk});
 }
 console.log("CHOOSER_PRIMARY_TITLE",JSON.stringify({engine:engine.name(),width,dir,actual}));
 assert.deepEqual(await p.evaluate(()=>rawTitles),rows);assert.equal(await p.evaluate(()=>activated),0);
 assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);
 assert.deepEqual(actual.map(x=>x.key),rows.map(x=>x.id));
 assert.deepEqual(actual.map(x=>x.provider),rows.map(x=>x.provider+" · "+x.id));
 assert.ok(actual.every(x=>x.focus&&x.markHidden==="true"&&x.titleFit&&x.providerFit));
 assert.deepEqual(actual.map(x=>x.title),expected);
 assert.deepEqual(actual.map(x=>x.tooltip),rows.map((x,i)=>expected[i]+" · "+x.provider+" · "+x.id));
 assert.deepEqual(actual.map(x=>x.mark),["F","F","F","F","C","C","회","O"]);
 for(const [i,x] of actual.entries()){
  assert.ok(x.titleAX.includes(i===5?"Café":expected[i]),x.titleAX);
  assert.ok(x.ax.includes(rows[i].provider)&&x.ax.includes(rows[i].id),x.ax);
  assert.ok(x.ink.sameSize&&x.ink.changed>3&&x.ink.maxRGB>=24,JSON.stringify(x));
  assert.ok(x.providerInk.sameSize&&x.providerInk.changed>3&&x.providerInk.maxRGB>=24,JSON.stringify(x));
 }
});
