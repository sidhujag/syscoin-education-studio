// Detached actual public participant member-button label with fictional inputs.
// No roster records, portrait sources, callbacks, app runtime, or activation.
const fs=require("node:fs"),path=require("node:path"),a=require("node:assert/strict"),{before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=f=>fs.readFileSync(path.join(__dirname,"../portal",f),"utf8"),src=read("participants.js"),ui=read("ui.js");
const slice=(s,x,y)=>{const i=s.indexOf(x),j=s.indexOf(y,i);a.ok(i>=0&&j>i,x);return s.slice(i,j);};
const members=slice(src,"  function memberLabels(","  // The default directory labels");
const wrapper=slice(src,"function button(","function control(");
const actual=slice(src,"  function memberButton(","  function taskTitle(");
const handler='event=>inspect(info("person",person.id),event)';a.ok(actual.includes(handler));
const inert=actual.replace(handler,"null");
const definitions=[
 slice(ui,"export const visibleName=","// Reserve complete rendered labels"),
 slice(ui,"export function identitySuffixes(","// Equivalence is not"),
 slice(ui,"export const memberDisplayName=","// Keep one label per item"),
 slice(ui,"export function node(","export function pathIcon(" ).replace("export function button(","export function baseButton("),
 ui.match(/^export const line=.*$/m)[0]
].join("\n").replace(/\bexport /g,"");
// memberLabels closes over fictional inputs in the same lexical scope as the actual memberButton.
const populate=definitions+"\n"+wrapper+`\nreturn people=>{const owner={id:"owner",name:"Owner"},overview={members:people};${members}const directoryNames=memberLabels();${inert}
 return people.map(person=>memberButton(person,directoryNames));};`;
const W=process.env.STUDIO_STATIC_WEBKIT==="1";let browser;
before(async()=>browser=await(W?webkit:chromium).launch(W?{}:{executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
async function screen(t,width,height,scale,dir,people){
 const page=await browser.newPage({viewport:{width,height},offline:!W,serviceWorkers:"block",reducedMotion:"reduce"}),requests=[],errors=[];
 await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});page.on("pageerror",e=>errors.push(e.message));
 t.after(async()=>{await page.close();a.deepEqual(requests,[]);a.deepEqual(errors,[]);});
 await page.setContent('<!doctype html><html dir="'+dir+'"><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+read("style.css")+'\n'+read("participants.css")+'</style><main class="shell"><section id="participant-home"><div class="ph-space"><aside class="ph-sidebar" aria-label="Workspace"><div class="ph-list"></div></aside><section class="ph-main" hidden></section><section class="ph-side" hidden></section></div></section></main></html>');
 await page.evaluate(({populate,people,scale})=>{
  const face=()=>{const n=document.createElement("span");n.className="post-face ph-face";n.textContent="R";n.ariaHidden="true";return n;};
  const rows=Function("face",populate)(face)(people),list=document.querySelector(".ph-list");list.append(...rows);
  if(scale!==1){const sheet=document.styleSheets[0];
   for(const [selector,size] of [["#participant-home .ph-text strong",15],["#participant-home .ph-text small",12],["#participant-home .ph-list .ph-face",10]])sheet.insertRule(selector+"{font-size:"+(size*scale)+"px!important}",sheet.cssRules.length);
  }
 },{populate,people,scale});return page;
}
async function samples(page,people){
 const rows=page.locator(".ph-list button.ph-member");a.equal(await rows.count(),people.length);const out=[];
 for(let i=0;i<people.length;i++){
  const row=rows.nth(i),person=people[i],name=row.locator(".ph-text>strong"),expected=person.name;
  await row.focus();a.ok(await row.evaluate(e=>document.activeElement===e));
  if(i+1<people.length){await page.keyboard.press("Tab");a.ok(await rows.nth(i+1).evaluate(e=>document.activeElement===e));await page.keyboard.press("Shift+Tab");a.ok(await row.evaluate(e=>document.activeElement===e));}
  const raw=await name.textContent(),label=await row.getAttribute("aria-label"),description=await row.getAttribute("aria-description");
  a.equal(raw,expected);a.equal(await row.getAttribute("data-anchor"),"member:"+person.id);a.equal(description,person.role);
  a.equal(await page.getByRole("button",{name:label,exact:true}).count(),1,"Distinct native accessible button name");
  const m=await name.evaluate(e=>{
   const txt=e.firstChild,rect=e.getBoundingClientRect(),button=e.closest("button").getBoundingClientRect(),list=e.closest(".ph-list").getBoundingClientRect(),range=new Range(),glyphs=[];
   for(let i=0;i<txt.length;i++){
    range.setStart(txt,i);range.setEnd(txt,i+1);const b=range.getBoundingClientRect();
    const full=b.width>0&&b.height>0&&b.left>=Math.max(rect.left,button.left,list.left,0)-.5&&b.right<=Math.min(rect.right,button.right,list.right,innerWidth)+.5&&b.top>=Math.max(rect.top,button.top,list.top,0)-.5&&b.bottom<=Math.min(rect.bottom,button.bottom,list.bottom,innerHeight)+.5;
    glyphs.push({char:txt.data[i],x:b.x-rect.x,y:b.y-rect.y,w:b.width,h:b.height,full,hit:e.contains(document.elementFromPoint((b.left+b.right)/2,(b.top+b.bottom)/2))});
   }
   const last=glyphs.at(-1),preceding=glyphs.at(-2),sameLine=Math.abs(last.y-preceding.y)<.5;
   return {dir:getComputedStyle(e).direction,bidi:getComputedStyle(e).unicodeBidi,declared:e.dir,raw:e.textContent,glyphs,order:sameLine?Math.sign((last.x+last.w/2)-(preceding.x+preceding.w/2)):0,row:{w:button.width,h:button.height},name:{w:rect.width,h:rect.height},focused:document.activeElement===e.closest("button")};
  });
  out.push({label,description,...m});
 }
 return out;
}
const layouts=[[320,640,1,"ltr"],[320,640,2,"ltr"],[320,640,2,"rtl"],[1180,820,1,"rtl"],[1180,820,2,"ltr"]];
function person(id,name){return {id,name,role:"Fictional reader"};}
for(const [width,height,scale,dir] of layouts){
 test("Participant directory authored names retain terminal punctuation in "+[width,height,scale,dir].join(" "),async t=>{
  const inputs=dir==="ltr"?[person("one","ليلى!"),person("two","נועה!"),person("three","ليلى!"),person("four","ليلى?")]:[person("one","Alex!"),person("two","Café!"),person("three","Alex!"),person("four","Maya?")];
  const p=await screen(t,width,height,scale,dir,inputs),r=await samples(p,inputs);console.log("PARTICIPANT_NAME_BIDI",JSON.stringify({width,height,scale,dir,r}));
  for(const q of r){a.ok(q.focused&&q.glyphs.every(g=>g.full&&g.hit),JSON.stringify(q));a.equal(q.order,dir==="ltr"?-1:1,JSON.stringify(q));}
  a.equal(r[0].label,inputs[0].name+" · one");a.equal(r[2].label,inputs[2].name+" · three");a.equal(r[1].label,inputs[1].name);a.equal(r[3].label,inputs[3].name);
 });
 test("Ordinary participant directory reading direction and name remain exact "+[width,height,scale,dir].join(" "),async t=>{
  const inputs=dir==="ltr"?[person("one","Alex!"),person("two","Café!")]:[person("one","ليلى!"),person("two","נועה!")];
  const p=await screen(t,width,height,scale,dir,inputs),r=await samples(p,inputs);console.log("PARTICIPANT_NAME_ORDINARY",JSON.stringify({width,height,scale,dir,r}));
  for(const [i,q] of r.entries()){a.ok(q.focused&&q.glyphs.every(g=>g.full&&g.hit),JSON.stringify(q));a.equal(q.order,dir==="ltr"?1:-1,JSON.stringify(q));a.equal(q.label,inputs[i].name);}
 });
}
