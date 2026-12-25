// Offline fictional Work list and passive pager state only. No app activation,
// contacts, actual task/decision operations or network.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core"),read=f=>fs.readFileSync(path.resolve(__dirname,"../portal",f),"utf8"),ui=read("ui.js"),work=read("work.js"),app=read("app.js"),css=read("style.css");
function extract(src,name){const m=new RegExp("^(?:export )?function "+name+"\\(","m").exec(src),a=m?.index,b=src.indexOf("\n}",a);assert.ok(a>=0&&b>a,name);return src.slice(a,b+2).replace("export function","function");}
const common=extract(ui,"watchReaderScroll")+"\nconst $=id=>document.getElementById(id),text=(id,label)=>{$(id).textContent=label};";
const group=work.slice(work.indexOf("const initiativeActions="),work.indexOf("function initiative(item,")).replaceAll("export function","function");
const helpers=["visibleWorkRead","focusWorkRead"].map(n=>extract(work,n)).join("\n");
const controls=app.slice(app.indexOf('    $("project-back").hidden=projectPage===1;'),app.indexOf("    if(revealProjects){"));
assert.ok(controls.includes('$("show-more").hidden=maxWork>=cards.length&&!next.more_projects;'));
const capture=app.match(/    const moreHandoff=prior\?captureWorkMore\(\):null;/)?.[0]||"";
const code=common+"\n"+group+"\n"+helpers+`
let projectPage=1,maxWork=6;
watchWorkReader();
return (next,prior,draw)=>{
  ${capture}
  const cards=next.items;
  draw();
  ${controls}
};
`;
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,1180])for(const mode of ["stationary","wheel","wheel return","offscreen","newer","refocus","still more","explicit reset","empty"])test("Work Show more passive focus "+width+" "+mode,async t=>{
 const p=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:"block"});t.after(()=>p.close());const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
 await p.setContent('<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'\nbody{display:block;overflow:auto}#earlier{height:600px}#later{height:1200px}#panel{max-width:720px;margin:0 auto}#initiatives .initiative{min-height:92px}</style></head><body><div id="earlier"></div><section id="panel" class="panel"><h2 id="initiatives-title">Work updates</h2><button class="quiet" id="project-back" hidden>Previous page</button><details class="trace" id="owner-wait" hidden></details><div id="initiatives"></div><button class="quiet" id="show-more">Show more</button></section><div id="later"><button id="newer" type="button">Read another section</button></div></body></html>');
 await p.evaluate(code=>{window.forbidden=0;window.fixture=new Function(code)();window.draw=n=>{document.getElementById("initiatives").replaceChildren(...Array.from({length:n},(_,i)=>{const e=document.createElement("article");e.className="initiative";e.dataset.key="Project-"+(i+1);const s=document.createElement("strong");s.textContent="Fictional local project "+(i+1);e.append(s);return e;}));};draw(6);document.querySelector("#show-more").onclick=()=>forbidden++;},code);
 const more=p.locator("#show-more"),heading=p.locator("#initiatives-title"),newer=p.locator("#newer");
 const geometry=()=>p.evaluate(()=>{const bounds=e=>{const r=e.getBoundingClientRect();return {top:r.top,bottom:r.bottom,full:r.height>0&&r.top>=0&&r.bottom<=innerHeight};};return {y:scrollY,more:bounds(document.getElementById("show-more")),heading:bounds(document.getElementById("initiatives-title")),later:bounds(document.getElementById("newer")),active:document.activeElement.id||document.activeElement.tagName,limit:document.scrollingElement.scrollHeight-innerHeight};});
 await more.focus();await more.evaluate((el,y)=>scrollBy({top:el.getBoundingClientRect().top-y,behavior:"instant"}),mode==="wheel"?145:45);
 let before=await geometry();assert.ok(before.more.full&&before.active==="show-more"&&!before.heading.full,JSON.stringify(before));
 if(mode.startsWith("wheel")||mode==="offscreen"||mode==="refocus"){
   const delta=mode==="wheel"?100:mode==="offscreen"?110:-70;
   await p.mouse.move(width/2,170);await p.mouse.wheel(0,delta);await p.waitForFunction(y=>Math.abs(scrollY-y)<=1,before.y+delta);await p.waitForTimeout(80);
   if(mode==="wheel return"){await p.mouse.wheel(0,-delta);await p.waitForFunction(y=>Math.abs(scrollY-y)<=1,before.y);await p.waitForTimeout(80);}
   if(mode==="refocus"){await newer.focus({preventScroll:true});await more.focus({preventScroll:true});await more.evaluate(el=>scrollBy({top:el.getBoundingClientRect().top-45,behavior:"instant"}));}
 }else if(mode==="newer")await newer.focus({preventScroll:true});
 const chosen=await geometry();
 if(["stationary","wheel","wheel return","refocus","empty"].includes(mode))assert.ok(chosen.more.full,JSON.stringify(chosen));
 await p.evaluate(()=>{window.reveals=[];const old=Element.prototype.scrollIntoView;Element.prototype.scrollIntoView=function(...args){reveals.push(this.id||this.tagName);return old.apply(this,args)}});
 await p.evaluate(mode=>{
   const n=mode==="empty"?0:mode==="still more"?7:4;
   fixture({items:Array.from({length:n}),more_projects:mode==="still more"},mode!=="explicit reset",()=>draw(Math.min(n,6)));
 },mode);
 const after=await geometry(),reveals=await p.evaluate(()=>reveals);console.log("MORE",JSON.stringify({width,mode,before,chosen,after,reveals}));
 if(mode==="still more"){assert.equal(after.active,"show-more");assert.ok(await more.isVisible());assert.deepEqual(reveals,[]);}
 else {
   assert.ok(await more.isHidden());
   if(mode==="newer")assert.equal(after.active,"newer");
   else if(mode==="explicit reset")assert.equal(after.active,"BODY");
   else{
     assert.equal(after.active,"initiatives-title");
     if(["stationary","refocus","empty"].includes(mode)){assert.ok(after.heading.full);assert.deepEqual(reveals,["initiatives-title"]);}
     else{assert.deepEqual(reveals,[]);if(mode.startsWith("wheel"))assert.equal(after.y,chosen.y);else if(mode==="offscreen")assert.ok(Math.abs(after.y-chosen.y)<=1||Math.abs(after.y-chosen.y+chosen.limit-after.limit)<=1);}
   }
 }
 assert.equal(await p.evaluate(()=>forbidden),0);assert.deepEqual(requests,[]);
});
