// Detached real department filter/selected-count markup and label projection.
// Fictional labels only; no application runtime, roster, routes or activation.
const fs=require("node:fs"),path=require("node:path"),crypto=require("node:crypto"),a=require("node:assert/strict"),{before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=file=>fs.readFileSync(path.join(__dirname,"../portal",file),"utf8"),ui=read("ui.js"),app=read("app.js"),index=read("index.html");
const slice=(s,x,y)=>{const i=s.indexOf(x),j=s.indexOf(y,i);a.ok(i>=0&&j>i,x);return s.slice(i,j);};
const literal=(s,re)=>{const m=s.match(re);a.ok(m,String(re));return m[0];};
const definitions=[
 slice(ui,"export const visibleName=","// Reserve complete rendered labels"),
 slice(ui,"export function identitySuffixes(","// Equivalence is not"),
 literal(ui,/^export const authoredDisplayName=.*$/m),ui.match(/^export const departmentKeyMark=.*$/m)?.[0]||"",
 literal(ui,/^export const departmentName=.*$/m),literal(ui,/^export const line=.*$/m),
 slice(ui,"export function node(","// Presentation only:")
].join("\n").replace(/\bexport /g,"");
const inputs=slice(app,"  const occupied=new Set(state.members.map(p=>p.sector));","  const hint=");
const labelStart=app.includes("  const blankLabels=new Map()")?"  const blankLabels=new Map()":app.includes("  const displayGroup=group=>")?"  const displayGroup=group=>":"  const baseLabel=group=>";
const block=slice(app,labelStart,"  // A new status should not close a department chooser");
const makeHost=slice(app,"  let host=filters;","\n}\n// A native Tab may stop on a sliver");
const noAction=(s,x)=>{a.ok(s.includes(x));return s.replace(x,"");};
const scope=literal(app,/^  const scope=teamEnabled&&filter\?[^\n]+;/m),total=literal(app,/^  const total=\(filtered\?people\.length[^\n]+;/m),count=literal(app,/^  const count=\(scope\?scope\+[^\n]+;/m);
const populate=definitions+`\nreturn ({members,planned,chosen,teamEnabled})=>{
 const state={members:members.map(sector=>({sector}))},plannedDepartments=()=>planned.map(name=>({name})),narrowRoster=matchMedia("(max-width:959px)"),$=id=>document.getElementById(id);let filter=chosen;
 ${inputs}
 const filters=$("filters");${literal(app,/^  filters\.hidden=teamEnabled&&groups\.length===1;/m)}
 ${noAction(block,"    b.onclick=()=>selectDepartment(group);")}
 ${noAction(makeHost,"      host.onchange=()=>selectDepartment(host.value);")}
 const filtered=!!filter,people=state.members.filter(p=>!filter||p.sector===filter),unavailable=false,activity="";
 ${scope}${total}${count}
 $("directory-count").textContent=count;$("directory-clear").hidden=!filtered;
 return {menu,scope,count,filter,rows:controls.map(control=>({key:menu?control.value:control.dataset.group,label:control.textContent})),selected:menu?host.value:controls.find(b=>b.getAttribute("aria-pressed")==="true")?.dataset.group};
};`;
const toolbar=literal(index,/<div class="row roster-toolbar">[\s\S]+?<\/div><\/div>/);
const filtersMarkup=literal(index,/<div id="roster-query">[\s\S]+?<p id="department-purpose"[^>]*><\/p>/);
const resultsMarkup=literal(index,/<div class="row directory-results">[^\n]+<\/div>/);
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function screen(t,w,h,scale,dir){
 const page=await browser.newPage({viewport:{width:w,height:h},offline:!W,serviceWorkers:"block",reducedMotion:"reduce"}),requests=[],errors=[];
 await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});page.on("pageerror",e=>errors.push(e.message));
 t.after(async()=>{await page.close();a.deepEqual(requests,[]);a.deepEqual(errors,[]);});
 await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+read("style.css")+'</style><main class="shell"><div id="directory" class="team-operating">'+toolbar+filtersMarkup+resultsMarkup+'</div></main></html>');
 await page.evaluate(scale=>{if(scale===1)return;const sheet=document.styleSheets[0];for(const [s,n] of [["#directory #filters button",13],["#directory #filters select",16],["#directory .directory-results p",13],["#directory .directory-results button",14],["#directory #find",16]])sheet.insertRule(s+"{font-size:"+(n*scale)+"px!important}",sheet.cssRules.length);},scale);
 return page;
}
const draw=(page,members,planned,chosen)=>page.evaluate(({populate,members,planned,chosen})=>Function(populate)()({members,planned,chosen,teamEnabled:true}),{populate,members,planned,chosen});
async function measure(page,loc,prefix=null){
 return loc.evaluate((e,prefix)=>{
  const range=new Range();if(prefix!=null){range.setStart(e.firstChild,0);range.setEnd(e.firstChild,prefix.length);}else range.selectNodeContents(e);
  const rects=[...range.getClientRects()].filter(r=>r.width>0&&r.height>0).map(r=>r.toJSON()),box=e.getBoundingClientRect().toJSON(),shell=e.closest(".shell").getBoundingClientRect().toJSON();
  const full=rects.length>0&&rects.every(r=>r.left>=Math.max(0,shell.left,box.left)-.5&&r.right<=Math.min(innerWidth,shell.right,box.right)+.5&&r.top>=box.top-.5&&r.bottom<=box.bottom+.5);
  const hit=rects.length>0&&rects.every(r=>r.top>=0&&r.bottom<=innerHeight&&e.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2)));
  const reachable=rects.every(r=>r.top+scrollY>=0&&r.bottom+scrollY<=document.documentElement.scrollHeight+.5);
  return {rects,box,shell,full,hit,reachable,docWidth:document.documentElement.scrollWidth,docHeight:document.documentElement.scrollHeight,focus:e===document.activeElement,text:e.textContent};
 },prefix);
}
async function ink(page,loc,prefix){
 await loc.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));const shape=await measure(page,loc,prefix),v=page.viewportSize();
 const bounds=shape.rects;if(!bounds.length)return {...shape,ink:0};const x=Math.max(0,Math.floor(Math.min(...bounds.map(r=>r.left)))),y=Math.max(0,Math.floor(Math.min(...bounds.map(r=>r.top))));
 const clip={x,y,width:Math.min(v.width,Math.ceil(Math.max(...bounds.map(r=>r.right))))-x,height:Math.min(v.height,Math.ceil(Math.max(...bounds.map(r=>r.bottom))))-y};if(!(clip.width>0&&clip.height>0))return {...shape,ink:0};
 const old=await loc.getAttribute("style"),shot=()=>page.screenshot({clip,scale:"css",animations:"disabled",caret:"hide"});let A,B;
 try{A=await shot();await loc.evaluate(e=>e.style.setProperty("-webkit-text-fill-color","transparent","important"));a.deepEqual(await measure(page,loc,prefix),shape);B=await shot();}finally{await loc.evaluate((e,old)=>old==null?e.removeAttribute("style"):e.setAttribute("style",old),old);}
 const pixels=await page.evaluate(async bytes=>{
  async function decode(data){const blob=new Blob([new Uint8Array(data)],{type:"image/png"});let img;try{img=await createImageBitmap(blob);}catch{img=new Image();img.src="data:image/png;base64,"+btoa(data.map(b=>String.fromCharCode(b)).join(""));await img.decode();}const c=document.createElement("canvas");c.width=img.width;c.height=img.height;const ctx=c.getContext("2d");ctx.drawImage(img,0,0);img.close?.();return ctx.getImageData(0,0,c.width,c.height).data;}
  const [u,v]=await Promise.all(bytes.map(decode));if(u.length!==v.length)throw Error("Unequal pixel bounds");let n=0;for(let i=0;i<u.length;i+=4)if(Math.max(Math.abs(u[i]-v[i]),Math.abs(u[i+1]-v[i+1]),Math.abs(u[i+2]-v[i+2]))>16)n++;return n;
 },[[...A],[...B]]);a.deepEqual(await measure(page,loc,prefix),shape);return {...shape,ink:pixels};
}
const brief=q=>({text:q.text,width:q.box.width,height:q.box.height,lines:q.rects.length,full:q.full,hit:q.hit,reachable:q.reachable,docWidth:q.docWidth,docHeight:q.docHeight,ink:q.ink});
const raw=["\u115f","\u1160","\u115f\u1160","\u115f\u2800"],marks=[String.raw`Department · <"\u{115f}">`,String.raw`Department · <"\u{1160}">`,String.raw`Department · <"\u{115f}\u{1160}">`,String.raw`Department · <"\u{115f}\u{2800}">`];
async function short(page,key){
 const r=await draw(page,["studio",key,"Research"],[],key);a.equal(r.selected,key);
 const heading=page.locator("#directory-count"),scope=await ink(page,heading,r.scope),control=r.menu?page.locator("#filters select"):page.locator('#filters button[aria-pressed="true"]');
 a.equal(await heading.textContent(),r.count);a.equal(await control.evaluate((e,menu)=>menu?e.value:e.dataset.group,r.menu),key);
 if(r.menu)a.equal(await page.getByRole("option",{name:r.scope,exact:true}).count(),1);else a.equal(await page.getByRole("button",{name:r.scope,exact:true}).count(),1);
 await control.focus();a.ok(await control.evaluate(e=>e===document.activeElement));await page.keyboard.press("Tab");await page.keyboard.press("Shift+Tab");a.ok(await control.evaluate(e=>e===document.activeElement));
 const button=r.menu?null:await ink(page,control,null);return {r,scope,button};
}
for(const [w,h,scale,dir] of [[320,640,1,"ltr"],[320,640,2,"ltr"],[320,640,2,"rtl"],[1180,820,1,"rtl"],[1180,820,2,"ltr"]]){
 test("Department filter native exact blank public labels "+[w,h,scale,dir].join(" "),async t=>{
  const p=await screen(t,w,h,scale,dir),results=[];
  for(const [i,key] of raw.entries()){
   const r=await short(p,key);results.push({r,expected:marks[i]});console.log("DEPARTMENT_BLANK_NATIVE",JSON.stringify({w,h,scale,dir,key,scope:r.r.scope,heading:brief(r.scope),button:r.button&&brief(r.button)}));
  }
  for(const {r,expected} of results){a.equal(r.r.scope,expected);a.ok(r.scope.full&&r.scope.hit&&r.scope.reachable&&r.scope.ink>0,JSON.stringify(brief(r.scope)));if(r.button)a.ok(r.button.full&&r.button.hit&&r.button.ink>0,JSON.stringify(brief(r.button)));}
 });
 test("Department filter native ordinary captions and exact keys "+[w,h,scale,dir].join(" "),async t=>{
  const p=await screen(t,w,h,scale,dir),r=await short(p,"Café");console.log("DEPARTMENT_ORDINARY_NATIVE",JSON.stringify({w,h,scale,dir,scope:r.r.scope,heading:brief(r.scope),button:r.button&&brief(r.button)}));
  a.equal(r.r.scope,"Café");a.ok(r.scope.full&&r.scope.hit&&r.scope.ink>0);if(r.button)a.ok(r.button.full&&r.button.hit&&r.button.ink>0);
 });
 test("Department filter native distinct blank options and long selected caption "+[w,h,scale,dir].join(" "),async t=>{
  const p=await screen(t,w,h,scale,dir),members=["studio",...raw,"Department · U+115F",String.raw`A\u{115f}B`],mixed=await draw(p,members,[],raw[1]);
  a.ok(mixed.menu);a.deepEqual(mixed.rows.map(x=>x.key),["",...members]);a.equal(mixed.selected,raw[1]);
  const exact=await p.locator("#filters option").evaluateAll(es=>es.map(e=>[e.value,e.textContent]));
  console.log("DEPARTMENT_MIXED_NATIVE",JSON.stringify({w,h,scale,dir,exact}));
  const keys=["\u115f".repeat(60),"\u115f".repeat(59)+"\u1160"],longs=[];
  for(const [i,key] of keys.entries()){
   const long=await draw(p,["studio",...keys,"Research"],[],key),expected="Department <"+(i+1)+">";
   a.ok(long.menu);a.equal(long.selected,key);a.equal(await p.locator("#filters select").inputValue(),key);
   const q=await measure(p,p.locator("#directory-count"),long.scope),select=p.locator("#filters select");
   // Same actual native closed-control and initial viewport, distinct exact keys.
   await p.evaluate(()=>{document.activeElement?.blur();scrollTo(0,0);});
   const digest=bytes=>crypto.createHash("sha256").update(bytes).digest("hex");
   const initial=digest(await p.screenshot({animations:"disabled",caret:"hide"})),control=digest(await select.screenshot({animations:"disabled",caret:"hide"}));
   longs.push({long,expected,q,initial,control});
   console.log("DEPARTMENT_LONG_NATIVE",JSON.stringify({w,h,scale,dir,i,scope:long.scope,heading:brief(q),initial,control}));
  }
  console.log("DEPARTMENT_LONG_PAIR_NATIVE",JSON.stringify({w,h,scale,dir,initialEqual:longs[0].initial===longs[1].initial,closedControlEqual:longs[0].control===longs[1].control}));
  a.deepEqual(exact,[["","All departments"],["studio","Coordination"],...raw.map((k,i)=>[k,marks[i]]),["Department · U+115F","Department · U+115F"],[String.raw`A\u{115f}B`,String.raw`A\u{115f}B`]]);
  for(const {long,expected,q} of longs){a.equal(long.scope,expected);a.ok(q.full&&q.hit&&q.reachable&&q.docWidth<=w+.5,JSON.stringify(brief(q)));}
  a.notEqual(longs[0].control,longs[1].control,"The closed native picker visibly distinguishes the two long exact keys");
  const [first,second]=keys,earlier="\u115f".repeat(3);
  const reordered=await draw(p,["studio",second,first,raw[0]],[],second);a.equal(reordered.selected,second);a.equal(reordered.scope,"Department <2>");
  const added=await draw(p,["studio",second,first,raw[0]],[earlier],second);a.equal(added.selected,second);a.equal(added.scope,"Department <3>");
  const removed=await draw(p,["studio",second,raw[0]],[earlier],second);a.equal(removed.selected,second);a.equal(removed.scope,"Department <2>");
  const retired=await draw(p,["studio",first,raw[0]],[earlier],second);a.equal(retired.selected,"");a.equal(retired.scope,"");
 });
}
