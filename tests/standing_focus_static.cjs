// Actual conversation-tools profile projection, authored portal markup, fictional read-only data.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),html=fs.readFileSync(path.join(portal,"index.html"),"utf8").replace('<script type="module" src="/app.js"></script>',""),origin="https://standing.example.invalid";
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const [width,height] of [[320,260],[320,320],[320,360],[1180,260]])for(const driver of ["tab","pointer"])for(const moved of [false,true,...(width===320&&height<=320&&driver==="tab"?["up","down","refocus"]:[])])
test("Profile standing real input "+[width,height,driver,moved].join(" "),async t=>{
 const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",reducedMotion:"reduce"});t.after(()=>p.close());const unexpected=[];
 await p.route("**/*",r=>{const u=new URL(r.request().url());if(u.origin===origin&&u.pathname==="/")return r.fulfill({contentType:"text/html",body:html});if(u.origin===origin&&/^\/(?:style\.css|participants\.css|knowledge\.css|portraits\.css|call-media\.css|stage\.css|team-board\.css|syscoin\.svg|worklog\.js|ui\.js|thread-files\.js|chat\.js|message-edits\.js|media\.js|document-reader\.js|pdf-reader\.js|chat-size\.js|portraits\.js|portrait-image\.js)$/.test(u.pathname))return r.fulfill({path:path.join(portal,u.pathname)});unexpected.push(u.href);return r.abort();});
 await p.goto(origin);await p.evaluate(async extra=>{const {conversationTools}=await import("/worklog.js"),d=document.querySelector("#detail"),review={key:"peer:31",title:"Fictional review",outcome:"approved",at:1800000000-80,reviewer:"coordinator"};window.standingWork={approved:1,latest:review,contributions:3,checked:2,used:1,...(extra?{adopters:2,contested:1}:{})};window.calls=[];document.querySelector("#person").textContent="Fictional reader";document.querySelector("#reports").textContent="Fictional activity statement. ".repeat(90);const no=()=>{};window.tools=conversationTools({api:async(op,body,q)=>{calls.push([op,body,q]);if(op!=="member-standing")throw Error("Unexpected fixture operation");return {member:"eng",as_of:1800000000,work:standingWork};},name:id=>id==="coordinator"?"Coordinator":"Fictional reader",thread:()=>"dm:eng",session:()=>({standing:true,expires_at:Date.now()/1000+3600}),openChat:no,changed:no,resize:no,clearInspection:no,version:()=>1,busy:()=>false,ready:()=>true,renderPost:no,edits:()=>{},focusMessage:no,seen:no,validate:()=>true,assignment:()=>null,workContact:null});d.showModal();tools.begin();tools.profile();},(width===1180&&moved===true)||typeof moved==="string");
 const panel=p.locator("#profile-standing"),task=panel.locator("button"),heading=panel.locator("h3"),profile=p.locator("#person-more");await task.waitFor();
 const geometry=loc=>loc.evaluate(async el=>{
  const {elementPlacement}=await import("/ui.js"),a=elementPlacement(el),r=a.rect,b=a.clip,pane=el.closest("#person-more");
  return {focus:el===document.activeElement,visible:a.visible,full:a.full,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),y:pane.scrollTop,top:r.top,bottom:r.bottom,clip:[b.top,b.bottom]};
 });
 if(driver==="tab"){
   await heading.focus();
   await p.keyboard.press("Tab");
 }else{
   await task.scrollIntoViewIfNeeded();
   const r=await task.boundingBox();
   await p.mouse.move(r.x+r.width/2,r.y+r.height/2);
   await p.mouse.down();
 }
 await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 if(typeof moved==="string"){
  const start=await geometry(task);
  assert.ok(start.focus&&start.visible&&start.hit&&!start.full,JSON.stringify(start));
  await profile.evaluate(el=>{window.standingWheel=[];window.standingWheelEnd=false;el.addEventListener("wheel",e=>standingWheel.push([e.isTrusted,e.deltaY]),{once:true});el.addEventListener("scrollend",e=>{standingWheelEnd=e.isTrusted;},{once:true});});
  const r=await profile.boundingBox();await p.mouse.move(r.x+r.width/2,r.y+r.height/2);await p.mouse.wheel(0,moved==="up"?-12:12);
  await p.waitForFunction(y=>standingWheelEnd&&standingWheel.length===1&&document.querySelector("#person-more").scrollTop!==y,start.y);
  await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  const parked=await geometry(task),wheel=await p.evaluate(()=>standingWheel);
  assert.deepEqual(wheel,[[true,moved==="up"?-12:12]]);assert.ok(parked.focus&&parked.visible&&parked.hit&&!parked.full,JSON.stringify({start,parked}));
  assert.equal(Math.sign(parked.y-start.y),moved==="up"?-1:1);
  if(moved==="refocus"){await heading.focus();await p.keyboard.press("Tab");await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));}
 }
 if(moved===true)await profile.evaluate(async el=>{
   const {elementPlacement}=await import("/ui.js");
   const a=elementPlacement(el.querySelector("#profile-standing button[data-key]"));
   el.scrollTop+=Math.max(120,Math.ceil(a.rect.bottom-a.clip.top)+1);
 });
 const before=await geometry(task),prior=await geometry(heading);
 assert.ok(before.focus,JSON.stringify({before,prior}));if(moved!==true)assert.ok(before.visible&&before.hit,JSON.stringify({before,prior}));else assert.ok(!before.visible,JSON.stringify({before,prior}));
 await p.evaluate(()=>{standingWork={approved:0,contributions:3,checked:2,used:1,...(standingWork.adopters?{adopters:2,contested:1}:{})};tools.update(true,true);});await task.waitFor({state:"detached"});
 const after=await geometry(heading);
 if(driver==="pointer")await p.mouse.up();
 assert.ok(after.focus,JSON.stringify(after));if(moved===true||moved==="up"||moved==="down")assert.equal(after.y,before.y,JSON.stringify({before,after}));else assert.ok(after.full&&after.hit,JSON.stringify(after));
 const calls=await p.evaluate(()=>window.calls);assert.equal(calls.length,2);assert.ok(calls.every(([op,body,q])=>op==="member-standing"&&body===null&&q.includes("member=eng")));assert.deepEqual(unexpected,[]);
});
