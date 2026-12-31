// Detached fictional public app names. Never mount Apps, read a catalog,
// launch a provider, activate a result, or use an actual app or account.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {spawnSync}=require("node:child_process"),{test,before,after}=require("node:test"),{chromium,webkit}=require("playwright-core");
const root=path.join(__dirname,".."),read=f=>fs.readFileSync(path.join(root,f),"utf8");
const css=read("portal/style.css")+"\n"+read("portal/apps-shell.css"),shell=read("portal/apps-shell.js"),ui=read("portal/ui.js");
assert.match(shell,/const title=authoredDisplayName\(app.name\)\|\|String\(app.id\);\s*const mark=node\("span","apps-letter",displayMark\(title\)\);\s*mark.ariaHidden="true";\s*row.append\(mark,node\("strong","",title\),node\("small","",appSource\(app\)\)\)/);
const markSource=ui.slice(ui.indexOf("const displaySegmenter="),ui.indexOf("export function avatarInitials")),nameSource=ui.slice(ui.indexOf("export const visibleName="),ui.indexOf("// Reserve complete rendered labels"));
const displayMark=new Function((markSource+nameSource).replace(/^export /gm,"")+"\nreturn displayMark;")();
const ordinary=["Writing","文章","ملاحظات","Café","🐱 Notes","ß Notes"];
const special=[...Array.from([2,4,6,8,12,16,24,32],n=>["hangul-"+n,"\u1100".repeat(n)+" Notes"]),
 ...Array.from([2,4,6,8,12,16],n=>["indic-"+n,"क्".repeat(n)+" Notes"])];
const names=[...ordinary.map((name,i)=>["ordinary-"+i,name]),...special];
const python=`import ast,json,sys
from pathlib import Path
tree=ast.parse(Path(sys.argv[1]).read_text())
matches=[n.test for n in ast.walk(tree) if isinstance(n,ast.If) and "value.isprintable()" in ast.unparse(n.test) and "len(value)" in ast.unparse(n.test) and "128" in ast.unparse(n.test)]
assert len(matches)==1, [ast.unparse(n) for n in matches]
code=compile(ast.Expression(matches[0]),"<public profile text predicate>","eval")
titles=json.load(sys.stdin)
print(json.dumps([not eval(code,{"key":"name","value":v}) for v in titles]))`;
const legal=spawnSync(process.env.PYTHON||"python3",["-c",python,path.join(root,"studio/org_apps.py")],
 {input:JSON.stringify(names.map(([,name])=>name)),encoding:"utf8"});
assert.equal(legal.status,0,legal.stderr);assert.ok(JSON.parse(legal.stdout).every(Boolean),"Every fictional public title passes exact printable nonblank <=128 rule");
assert.ok(special.every(([,name])=>[...displayMark(name)].length>1),"Exercise actual multi-codepoint first-grapheme mark");
const engine=process.env.STUDIO_STATIC_WEBKIT==="1"?webkit:chromium;let browser;
before(async()=>{browser=await engine.launch(engine===chromium?{executablePath:process.env.CHROME_PATH}:{})});
after(()=>browser?.close());
for(const [width,height] of [[320,340],[568,300],[1180,760]])for(const scale of [1,2,3])for(const dir of ["ltr","rtl"])
test("Chooser bounded legal mark · "+width+" "+scale+" "+dir,async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce",hasTouch:true});
 t.after(()=>p.close());const requests=[];p.on("pageerror",e=>assert.fail(e.message));await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!doctype html><html lang="en" dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><dialog class="apps-chooser"><div class="apps-search-row"><input type="search" aria-label="Find an app"></div><div class="apps-found"></div><button type="button" class="apps-browse">Browse apps</button></dialog>');
 const actual=await p.evaluate(async({scale,rows})=>{
  const menu=document.querySelector("dialog"),list=menu.querySelector(".apps-found");
  menu.showModal();menu.style.left="8px";menu.style.top="8px";
  const es=[...menu.querySelectorAll("*"),menu],sizes=es.map(e=>parseFloat(getComputedStyle(e).fontSize));
  es.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  let activations=0;document.addEventListener("click",e=>{activations++;e.preventDefault()});
  const results=[];
  function mount([id,titleText,markText]){
   const row=document.createElement("button"),mark=document.createElement("span"),title=document.createElement("strong"),source=document.createElement("small");
   row.type="button";row.className="apps-result";mark.className="apps-letter";mark.ariaHidden="true";mark.textContent=markText;
   title.textContent=titleText;source.textContent="Fictional provider";row.title=titleText+" · Fictional provider";row.append(mark,title,source);list.replaceChildren(row);
   // Scale exact authored CSS font for dynamic rows, not inherited values again.
   const dynamic=[row,mark,title,source],fonts=dynamic.map(e=>parseFloat(getComputedStyle(e).fontSize));
   dynamic.forEach((e,i)=>e.style.setProperty("font-size",fonts[i]*scale+"px","important"));
   return {row,mark,title,source};
  }
  window.mountChooserRow=id=>mount(rows.find(row=>row[0]===id));
  for(const [id,titleText,markText] of rows){
   const {row,mark,title,source}=mount([id,titleText,markText]);
   await document.fonts.ready;row.focus({preventScroll:true});
   menu.scrollTop=list.scrollTop=0;menu.scrollLeft=list.scrollLeft=0;
   const rect=e=>e.getBoundingClientRect(),horizontal=(a,b)=>a.left>=b.left-.6&&a.right<=b.right+.6;
   const target=e=>{const b=rect(e),range=new Range();range.selectNodeContents(e);const ink=[...range.getClientRects()].filter(r=>r.width>0&&r.height>0);
     return {width:b.width,height:b.height,scroll:e.scrollWidth,client:e.clientWidth,rects:ink.map(r=>[r.x,r.y,r.width,r.height]),
       inside:ink.length>0&&ink.every(r=>horizontal(r,b)&&horizontal(r,rect(row))&&horizontal(r,rect(list))&&horizontal(r,rect(menu))),
       full:ink.length>0&&b.width>1&&e.scrollWidth<=e.clientWidth+1&&ink.every(r=>horizontal(r,b)&&horizontal(r,rect(row))&&horizontal(r,rect(list))&&horizontal(r,rect(menu)))}};
   const a=target(title),b=target(source),markBox=rect(mark),rowBox=rect(row);
   const first=new Range(),part=[...new Intl.Segmenter(undefined,{granularity:"grapheme"}).segment(titleText)][0].segment;
   first.setStart(title.firstChild,0);first.setEnd(title.firstChild,part.length);
   const firstWidth=Math.max(0,...[...first.getClientRects()].map(r=>r.width));
   const hit=e=>{
    e.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
    const r=rect(e),outer=rect(menu),inner=rect(list),left=Math.max(0,r.left,outer.left,inner.left),right=Math.min(innerWidth,r.right,outer.right,inner.right);
    const top=Math.max(0,r.top,outer.top,inner.top),bottom=Math.min(innerHeight,r.bottom,outer.bottom,inner.bottom);
    // Native hit testing inside a button may return its button
    // ancestor instead of the noninteractive text child.
    return right>left&&bottom>top&&row.contains(document.elementFromPoint((left+right)/2,(top+bottom)/2));
   };
   const titleHit=hit(title),providerHit=hit(source);
   const focus=row===document.activeElement,raw=[title.textContent,source.textContent,mark.textContent,row.title];
   results.push({id,mark:markText,width:rowBox.width,markWidth:markBox.width,markHeight:markBox.height,title:a,provider:b,
     focus,raw,firstWidth,titleHit,providerHit,hidden:mark.ariaHidden,rowHorizontal:row.scrollWidth<=row.clientWidth+1,listHorizontal:list.scrollWidth<=list.clientWidth+1,menuHorizontal:menu.scrollWidth<=menu.clientWidth+1});
  }
  return {rows:results,activations};
 },{scale,rows:names.map(([id,name])=>[id,name,displayMark(name)])});
 assert.equal(actual.activations,0);assert.deepEqual(requests,[]);
 assert.deepEqual(actual.rows.map(r=>r.raw),names.map(([,name])=>[name,"Fictional provider",displayMark(name),name+" · Fictional provider"]));
 assert.ok(actual.rows.every(r=>r.focus&&r.hidden==="true"));
 const summarize=r=>({id:r.id,width:r.width,markW:r.markWidth,markH:r.markHeight,titleW:r.title.width,providerW:r.provider.width,
  firstWidth:r.firstWidth,titleHit:r.titleHit,providerHit:r.providerHit,titleFull:r.title.full,providerFull:r.provider.full,rowHorizontal:r.rowHorizontal,listHorizontal:r.listHorizontal,menuHorizontal:r.menuHorizontal,
  titleWidths:r.title.rects.map(rect=>rect[2]),providerWidths:r.provider.rects.map(rect=>rect[2])});
 console.log("CHOOSER_LEGAL_MARK",JSON.stringify({engine:engine.name(),width,scale,dir,rows:actual.rows.map(summarize)}));
 const capacity=actual.rows[0].title.width,ordinaryMark=actual.rows[0].markWidth;
 const pass=r=>r.title.full&&r.provider.full&&r.titleHit&&r.providerHit&&r.rowHorizontal&&r.listHorizontal&&r.menuHorizontal;
 const fitting=actual.rows.slice(ordinary.length).filter(r=>r.firstWidth<=capacity-.6);
 const extreme=actual.rows.slice(ordinary.length).filter(r=>r.firstWidth>capacity-.6);
 // A naturally fitting name must have the same readable title/provider
 // column as an ordinary name; a genuinely overwide single grapheme
 // cannot be proved wholly visible in this aperture. Even then the
 // decorative mark cannot retire the provider or create a horizontal list.
 assert.ok(fitting.length&&extreme.length,JSON.stringify({capacity,fitting:fitting.length,extreme:extreme.length}));
 // Exercise actual keyboard entry and AX in a fitting wide mark and an
 // intrinsically overwide one. Never activate a result.
 for(const choice of [fitting.at(-1),extreme.at(-1)]){
  await p.evaluate(id=>{window.mountChooserRow(id);document.querySelector("input").focus();},choice.id);
  await p.keyboard.press("Tab");
  const row=p.locator(".apps-result");
  assert.ok(await row.evaluate(el=>el===document.activeElement&&el.matches(":focus-visible")),"Native Tab reached exact unchanged result");
  const ax=await row.ariaSnapshot(),name=names.find(([id])=>id===choice.id)[1];
  assert.ok(ax.includes(name)&&ax.includes("Fictional provider"),ax);
 }
 assert.ok(actual.rows.slice(0,ordinary.length).every(pass),JSON.stringify(actual.rows.slice(0,ordinary.length).map(summarize)));
 assert.ok(fitting.every(pass),JSON.stringify(fitting.map(summarize)));
 assert.ok(actual.rows.slice(ordinary.length).every(r=>r.markWidth<=ordinaryMark+.6&&r.title.width>=capacity-.6&&
  r.provider.full&&r.providerHit&&r.rowHorizontal&&r.listHorizontal&&r.menuHorizontal),JSON.stringify(actual.rows.map(summarize)));
 assert.deepEqual(requests,[]);
});
