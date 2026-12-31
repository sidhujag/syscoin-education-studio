// Offline fictional report/reader only. Extract pure presentation and focus helpers;
// never import the operational Work module or any app/decision action.
const {before,after,test}=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {chromium}=require("playwright-core"),folder=path.resolve(__dirname,"../portal"),read=f=>fs.readFileSync(path.join(folder,f),"utf8"),ui=read("ui.js"),work=read("work.js"),css=read("style.css");
function extract(src,name){const re=new RegExp("^(?:export )?function "+name+"\\(","m"),m=re.exec(src),a=m?.index,b=src.indexOf("\n}",a);assert.ok(a>=0&&b>a,name);return src.slice(a,b+2).replace("export function","function");}
const helpers=["node","waitTime","watchReaderScroll","selectedChildRange"].map(n=>extract(ui,n)).join("\n")+"\nconst $=id=>document.getElementById(id);";
const group=work.slice(work.indexOf("const initiativeActions="),work.indexOf("function initiative(item,")).replaceAll("export function","function");
const present=work.slice(work.indexOf("const waitHistoryProjection="),work.indexOf("function workStatus(")).replace("export function","function");
const code=helpers+"\n"+group+"\n"+["visibleWorkRead","focusWorkRead"].map(n=>extract(work,n)).join("\n")+"\n"+present+"\nreturn decisionWait;";
let browser;before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH})});after(()=>browser?.close());
for(const width of [320,1180])for(const mode of ["stationary","wheel","wheel return","offscreen","newer","refocus","explicit reset","stable","changed","empty object"])test("Owner report passive retirement "+width+" "+mode,async t=>{
 const p=await browser.newPage({viewport:{width,height:340},offline:true,serviceWorkers:"block"});t.after(()=>p.close());
 const requests=[];await p.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
 await p.setContent('<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>'+css+'\nbody{display:block;overflow:auto}#report-shell{margin:0 auto;max-width:720px}#initiatives-title{margin:0 0 16px;line-height:32px}#owner-wait{margin:0 0 16px}#initiatives{min-height:1200px}#earlier-space{height:750px}</style></head><body><div id="earlier-space"></div><section id="report-shell" class="panel"><h2 id="initiatives-title">Work updates</h2><details class="trace" id="owner-wait" hidden></details><div id="initiatives"><h3>Fictional local work</h3><button type="button" id="newer">Read another section</button><p>Fictional row, no actions.</p></div></section></body></html>');
 await p.evaluate(code=>{window.calls=0;window.report=new Function(code)();window.info={open:1,oldest_at:100,answered_30d:1,mean_seconds_30d:60,history:[{id:9,status:"answered",route:"direct",title:"Fictional public reference",lead_id:"sample",wait_seconds:60,answered_at:100}]};window.read=(item=info)=>{calls++;report(item,160,()=>"Fictional label")};read();},code);
 const summary=p.locator("#owner-wait summary"),heading=p.locator("#initiatives-title"),newer=p.locator("#newer");
 const place=()=>p.evaluate(()=>{const bounds=id=>{const e=document.querySelector(id),r=e?.getBoundingClientRect();return r?[r.top,r.bottom]:null;};return {y:scrollY,summary:bounds("#owner-wait summary"),heading:bounds("#initiatives-title"),active:document.activeElement.id||document.activeElement.tagName,limit:document.scrollingElement.scrollHeight-innerHeight};});
 await summary.focus();await summary.evaluate((el,y)=>scrollBy({top:el.getBoundingClientRect().top-y,behavior:"instant"}),mode==="wheel"?125:25);
 let before=await place();assert.ok(before.summary[0]>=0&&before.summary[1]<=340,JSON.stringify(before));
 if(mode==="wheel"||mode==="wheel return"||mode==="offscreen"){
   const delta=mode==="wheel"?100:mode==="offscreen"?100:-80;
   await p.mouse.move(width/2,170);await p.mouse.wheel(0,delta);
   await p.waitForFunction(y=>Math.abs(scrollY-y)<=1,before.y+delta);await p.waitForTimeout(80);
   if(mode==="wheel return"){
      await p.mouse.wheel(0,-delta);await p.waitForFunction(y=>Math.abs(scrollY-y)<=1,before.y);await p.waitForTimeout(80);
   }
   assert.ok(await summary.evaluate(e=>e===document.activeElement));
 }else if(mode==="newer"||mode==="refocus"){
   if(mode==="refocus"){
     await p.mouse.move(width/2,170);await p.mouse.wheel(0,-80);
     await p.waitForFunction(y=>Math.abs(scrollY-y)<=1,before.y-80);await p.waitForTimeout(80);
   }
   await newer.click();assert.ok(await newer.evaluate(e=>e===document.activeElement));
   if(mode==="refocus"){await summary.click();assert.ok(await summary.evaluate(e=>e===document.activeElement));await summary.evaluate(el=>scrollBy({top:el.getBoundingClientRect().top-25,behavior:"instant"}));}
 }
 const chosen=await place();
 if(["stationary","wheel","wheel return","refocus","empty object"].includes(mode)){
   assert.ok(chosen.summary[0]>=0&&chosen.summary[1]<=340&&chosen.heading[0]<0,JSON.stringify(chosen));
 }
 await p.evaluate(()=>{window.reveals=[];const old=Element.prototype.scrollIntoView;Element.prototype.scrollIntoView=function(...args){reveals.push(this.id||this.tagName);return old.apply(this,args)}});
 if(mode==="explicit reset")await p.evaluate(()=>report(null));
 else if(mode==="stable"||mode==="changed"){
   await summary.press("Enter");const row=p.locator("#owner-wait small").filter({hasText:"Fictional public reference"});const original=await row.elementHandle(),oldSummary=await summary.elementHandle();
   await row.evaluate(el=>{const r=document.createRange();r.selectNodeContents(el);getSelection().removeAllRanges();getSelection().addRange(r);});
   const text=await p.evaluate(()=>getSelection().toString());
   await p.evaluate(mode=>read(mode==="changed"?{...info,history:[{...info.history[0],title:"Changed public reference"}]}:info),mode);
   assert.ok(await oldSummary.evaluate(el=>el.isConnected&&el===document.activeElement));
   assert.equal(await original.evaluate(el=>el.isConnected),mode==="stable");
   if(mode==="stable")assert.equal(await p.evaluate(()=>getSelection().toString()),text);
   else assert.match(await p.locator("#owner-wait").innerText(),/Changed public reference/);
   assert.equal(await p.evaluate(()=>calls),2);
   assert.deepEqual(requests,[]);return;
 }
 else await p.evaluate(mode=>read(mode==="empty object"?{...info,open:0,history:[]}:null),mode);
 const after=await place(),reveals=await p.evaluate(()=>reveals);
 console.log("PASSIVE",JSON.stringify({width,mode,before,chosen,after,reveals}));
 assert.ok(await p.locator("#owner-wait").isHidden());assert.equal(await p.locator("#owner-wait").textContent(),"");
 if(mode==="newer")assert.ok(await newer.evaluate(e=>e===document.activeElement));
 else if(mode==="explicit reset")assert.equal(after.active,"BODY");
 else{
   assert.equal(after.active,"initiatives-title");
   if(["stationary","refocus","empty object"].includes(mode)){
     assert.ok(after.heading[0]>=-1&&after.heading[1]<=341,JSON.stringify({after,reveals}));
     assert.deepEqual(reveals,["initiatives-title"]);
   }else{
     assert.deepEqual(reveals,[]);
     // Removal above the reading point may trigger native layout anchoring;
     // do not force any additional old-action reveal or move focus to BODY.
     assert.ok(Math.abs(after.y-chosen.y)<=Math.max(1,Math.abs(chosen.summary[1]-chosen.summary[0])+16),JSON.stringify({after,chosen}));
   }
 }
 assert.equal(await p.evaluate(()=>calls),mode==="explicit reset"?1:2);assert.deepEqual(requests,[]);
});
