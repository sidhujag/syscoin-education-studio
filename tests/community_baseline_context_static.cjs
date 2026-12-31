// Detached native closed-select and adjacent selected-cohort context only.
// All projects, controls and values are fictional; no app or requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),read=name=>fs.readFileSync(path.join(portal,name),"utf8");
const source=read("community.js"),ui=read("ui.js"),css=read("style.css");
const node=ui.match(/export function node\(tag, cls, value\) \{[\s\S]*?\n}/)?.[0].replace(/^export /,"");
const visible=ui.match(/export const visibleName=[\s\S]*?;/)?.[0].replace(/^export /,"");
const line=ui.match(/^export const line=.*;$/m)?.[0].replace(/^export /,"");
const timestamp=ui.match(/^export const localTimestamp=.*;$/m)?.[0].replace(/^export const localTimestamp/,"const date");
const suffix=ui.slice(ui.indexOf("export function identitySuffixes("),ui.indexOf("// Equivalence is not a rendering transform")).replace(/^export /,"");
const validation=ui.slice(ui.indexOf("export const emailLengthError="),ui.indexOf("// Compare the entered digits")).replace(/^export /gm,"");
const trim=ui.slice(ui.indexOf("export function trimUnicodeWhitespace("),ui.indexOf("// Enter acts immediately.")).replace(/^export /,"");
const field=source.slice(source.indexOf("const fieldChecks=new WeakMap();"),source.indexOf("// Titles are authored"));
const projectLabels=source.slice(source.indexOf("function projectLabels("),source.indexOf("function section("));
const start=source.indexOf('      const baseline=field(f,"Earlier cohort","baseline",0,{},false);');
const end=source.indexOf('    }\n    field(f,"Approved viewer email"',start);
const creation=source.slice(start,end);
const restoreStart=source.indexOf('    for(const box of panel.querySelectorAll("[data-key]")){',source.indexOf("else panel.replaceChildren(...children);"));
const restoreEnd=source.indexOf("    restoreProjectReading(reading);",restoreStart);
const restore=source.slice(restoreStart,restoreEnd);
assert.ok(node&&visible&&line&&timestamp&&suffix&&validation.includes("function validateEmailLength(")&&trim.includes("function trimUnicodeWhitespace(")&&field.includes("const fieldChecks=new WeakMap();")&&projectLabels&&creation&&restore);
const useWebKit=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(useWebKit?webkit:chromium).launch(useWebKit?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
const ids=["ad04ae41865f4c9c83ad5c3b4bbc27f8","bf28612b3ffc42949ad35a4ab231df0c","ca3a7ecaec724f73973078465a5ba0ea"];
const now=2e6;
function projects(long){return ids.map((id,i)=>({id,label:i===2?"Orange":long?"W".repeat(80):"Blue",start:now-1210000,initial_end:now-605200,end:now-400}));}
async function pageFor(t,width,dir,list){
 const p=await browser.newPage({viewport:{width,height:640},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});
 const requests=[],errors=[];p.on("pageerror",e=>errors.push(e.message));await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 t.after(async()=>{await p.close();assert.deepEqual(requests,[]);assert.deepEqual(errors,[]);});
 await p.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'</style><main class="shell"><details id="community" class="panel learn" open><summary>Community projects</summary><div id="community-panel" class="initiative"></div></details></main></html>');
 // Execute the exact neutral control construction and exact draft-retention
 // loop, with fictional forms and no submit handler.
 const code=[node,visible,line,timestamp,suffix,validation,trim,field,projectLabels,`
 const panel=document.querySelector("#community-panel"),baselineContexts=new WeakMap(),now=2000000;
 function build(projects){
  const projectNames=projectLabels(projects),box=node("details","trace"),f=node("form","initiative");
  box.dataset.key="new";box.open=true;box.append(node("summary","","Start an opt-in project"),f);
  field(f,"Project or cohort name","label",80);field(f,"Invitation for this group","brief",600);
  ${creation}
  field(f,"Approved viewer email","email",254);box.append(f);return box;
 }
 window.fixtureDraw=(projects,retain=false)=>{
  const focused=document.activeElement,prior=panel.querySelector("[data-key]"),forms=new Map(prior&&retain?[["new",prior]]:[]);
  panel.replaceChildren(build(projects));
  const restoreFocus=target=>target?.focus({preventScroll:true});
  // This detached form has no project disclosure or parked scrolling field.
  const fieldReading=false,retainedReadingProject=null;
  let parkedField=null;
  ${restore}
 };
 window.fixtureDraw(${JSON.stringify(list)});
 `].join("\n");
 await p.addScriptTag({content:code});
 return p;
}
async function settled(p){await p.evaluate(()=>document.fonts.ready.then(()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok)))));}
async function contextState(p,expected,marked=expected!==ids[2]){
 const select=p.locator('select[name="baseline"]'),context=p.locator(".community-baseline-context");
 assert.equal(await select.inputValue(),expected);
 if(!expected){
  assert.equal(await context.count(),1);assert.ok(!await context.isVisible());
  assert.equal(await context.textContent(),"");assert.equal(await select.getAttribute("aria-describedby"),null);
  return;
 }
 const mark=marked?"Project "+expected:"",label=await select.evaluate(e=>e.selectedOptions[0].label);
 const description=marked?label.slice(0,-mark.length-3):label;
 assert.equal(await context.textContent(),"Selected cohort · "+(marked?mark+" · ":"")+description);
 assert.equal(await context.locator("bdi").first().textContent(),marked?mark:description);
 assert.equal(await context.locator("bdi").last().textContent(),description);
 assert.ok(await context.isVisible());
 assert.equal(await select.getAttribute("aria-describedby"),"community-baseline-context");
 const geometry=await context.evaluate((e,{id,marked})=>{
  const r=e.getBoundingClientRect(),n=e.querySelector("bdi").firstChild,range=new Range(),letters=[];
  const offset=marked?n.length-id.length:0;
  for(let i=offset;i<n.length;i++){
   if(/\s/.test(n.data[i]))continue;
   range.setStart(n,i);range.setEnd(n,i+1);const q=range.getBoundingClientRect();
   letters.push({x:q.x,y:q.y,w:q.width,h:q.height,hit:e.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2))});
  }
  return {r:r.toJSON(),letters,doc:document.documentElement.scrollWidth,viewport:innerWidth,scroll:e.scrollWidth,client:e.clientWidth};
 },{id:expected,marked});
 assert.ok(geometry.doc===geometry.viewport&&geometry.scroll===geometry.client,JSON.stringify(geometry));
 assert.ok(geometry.letters.every(q=>q.w>0&&q.h>0&&q.x>=geometry.r.left-.5&&q.x+q.w<=geometry.r.right+.5&&q.hit),JSON.stringify(geometry));
}
for(const [width,dir] of [[320,"ltr"],[320,"rtl"],[1180,"ltr"]])for(const long of [false,true])
test("Native selected exact cohort remains visible "+[width,dir,long].join(" "),async t=>{
 const list=projects(long),p=await pageFor(t,width,dir,list),select=p.locator('select[name="baseline"]'),context=p.locator(".community-baseline-context");
 const originalValues=await select.locator("option").evaluateAll(es=>es.map(e=>e.value));
 assert.deepEqual(originalValues,["",...ids]);await contextState(p,"");
 await select.focus();
 const shots=[],closed=[];
 for(const id of [ids[0],ids[1],ids[2],ids[0]]){
  await select.selectOption(id);await settled(p);await contextState(p,id);
  assert.ok(await select.evaluate(e=>e===document.activeElement));
  const label=await select.evaluate(e=>e.selectedOptions[0].label);
  if(id!==ids[2])assert.ok(label.includes(id));else assert.ok(label.startsWith("Orange"));
  closed.push(await select.screenshot({scale:"css",caret:"hide"}));
  if(id!==ids[2])shots.push(await context.screenshot({scale:"css",caret:"hide"}));
 }
 assert.ok(!closed[0].equals(closed[2]),"Ordinary closed-select change remains visibly different");
 assert.ok(closed[0].equals(closed[3]),"Returning to the same native select value restores its pixels");
 // A platform may still clip its native option suffix; the visible wrapping
 // context must distinguish the selections even on that platform.
 console.log("ClosedSelect",JSON.stringify({width,dir,long,identical:closed[0].equals(closed[1])}));
 assert.ok(!shots[0].equals(shots[1]),"Different exact selected markers must paint different pixels");
 assert.ok(shots[0].equals(shots[2]),"Returning to same selection restores exact visible pixels");
 // Restore the same exact value from a prior draft despite reversed ordering.
 await p.locator('input[name="label"]').fill("Fictional draft");await select.focus();
 await p.evaluate(list=>fixtureDraw(list,true),list.slice().reverse());
 await settled(p);await contextState(p,ids[0]);
 assert.equal(await p.locator('input[name="label"]').inputValue(),"Fictional draft");
 assert.deepEqual(await select.locator("option").evaluateAll(es=>es.map(e=>e.value)),["",...ids.slice().reverse()]);
 assert.ok(await select.evaluate(e=>e===document.activeElement));
 // Removing the selected cohort must preserve the draft and clear the old
 // selected marker. Reappearance never silently reselects a retired value.
 await p.evaluate(list=>fixtureDraw(list,true),list.filter(row=>row.id!==ids[0]));
 await settled(p);await contextState(p,"");
 assert.equal(await p.locator('input[name="label"]').inputValue(),"Fictional draft");
 assert.ok(!(await select.locator("option").evaluateAll(es=>es.map(e=>e.value))).includes(ids[0]));
 await p.evaluate(list=>fixtureDraw(list,true),list);await settled(p);await contextState(p,"");
});


for(const width of [320,1180])for(const dir of ["ltr","rtl"])
test("Native selected full distinct suffix remains visible "+[width,dir].join(" "),async t=>{
 const list=projects(true).map((row,i)=>i<2?{...row,label:"W".repeat(79)+(i?"Y":"X")}:row);
 const p=await pageFor(t,width,dir,list),select=p.locator('select[name="baseline"]'),context=p.locator(".community-baseline-context");
 assert.deepEqual(await select.locator("option").evaluateAll(es=>es.map(e=>e.value)),["",...ids]);
 await contextState(p,"");
 await select.focus();
 const shots=[],closed=[];
 for(const id of [ids[0],ids[1],ids[0]]){
  await select.selectOption(id);await settled(p);
  const label=await select.evaluate(e=>e.selectedOptions[0].label);
  assert.ok(label.startsWith(list.find(row=>row.id===id).label)&&!label.includes("Project "+id));
  // Native closed text may clip the one distinguishing suffix on either
  // width. The entire ordinary selected identity must still visibly wrap.
  closed.push(await select.screenshot({scale:"css",caret:"hide"}));
  await contextState(p,id,false);
  assert.ok(await select.evaluate(e=>e===document.activeElement));
  shots.push(await context.screenshot({scale:"css",caret:"hide"}));
 }
 console.log("ClosedDistinct",JSON.stringify({width,dir,identical:closed[0].equals(closed[1])}));
 assert.ok(!shots[0].equals(shots[1]),"The full wrapped distinct X/Y identity must paint differently");
 assert.ok(shots[0].equals(shots[2]));
 assert.ok(closed[0].equals(closed[2]));
 // Keep the current ordinary selection and draft after reorder; on
 // withdrawal and reappearance it must not silently select the old ID.
 await p.locator('input[name="label"]').fill("Fictional draft");await select.focus();
 await p.evaluate(list=>fixtureDraw(list,true),list.slice().reverse());await settled(p);await contextState(p,ids[0],false);
 assert.equal(await p.locator('input[name="label"]').inputValue(),"Fictional draft");
 assert.deepEqual(await select.locator("option").evaluateAll(es=>es.map(e=>e.value)),["",...ids.slice().reverse()]);
 assert.ok(await select.evaluate(e=>e===document.activeElement));
 await p.evaluate(list=>fixtureDraw(list,true),list.filter(row=>row.id!==ids[0]));await settled(p);await contextState(p,"");
 assert.equal(await p.locator('input[name="label"]').inputValue(),"Fictional draft");
 await p.evaluate(list=>fixtureDraw(list,true),list);await settled(p);await contextState(p,"");
 await select.selectOption(ids[1]);await settled(p);await contextState(p,ids[1],false);
 await select.selectOption("");await settled(p);await contextState(p,"");
 await p.evaluate(list=>fixtureDraw(list,true),list.map(row=>({...row,end:2000001})));await settled(p);
 await contextState(p,"");assert.ok(!await select.isVisible());
});
for(const [width,dir] of [[320,"ltr"],[320,"rtl"],[1180,"ltr"]])
test("Selected cohort distinguishes an authored marker prefix "+width+" "+dir,async t=>{
 const list=projects(false);
 list[2].label="Project "+ids[0]+" · "+list[0].label;
 const p=await pageFor(t,width,dir,list),select=p.locator('select[name="baseline"]'),context=p.locator(".community-baseline-context");
 const descriptions=[];
 await select.focus();
 for(const id of ids){
  await select.selectOption(id);await settled(p);
  descriptions.push(await context.textContent());
 }
 assert.equal(new Set(descriptions).size,ids.length,JSON.stringify(descriptions));
 await contextState(p,ids[2],true);
 await p.evaluate(list=>fixtureDraw(list,true),list.slice().reverse());await settled(p);
 await contextState(p,ids[2],true);
 assert.equal(await context.textContent(),descriptions[2]);
 await p.evaluate(list=>fixtureDraw(list,true),list.slice(1));await settled(p);
 await contextState(p,ids[2],false);
});
