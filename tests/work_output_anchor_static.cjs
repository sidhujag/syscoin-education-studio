// Actual taskBrowser module, authored Work pane, fictional read-only submissions.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),html=fs.readFileSync(path.join(portal,"index.html"),"utf8").replace('<script type="module" src="/app.js"></script>',""),origin="https://work-anchor.example.invalid";
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,1180])for(const mode of ["unchanged first","removed first","revised first","duplicate first","no survivor"])
test("Work visible submission anchor "+width+" "+mode,async t=>{
 const p=await browser.newPage({viewport:{width,height:460},offline:true,reducedMotion:"reduce",serviceWorkers:"block"});t.after(()=>p.close());const unexpected=[];
 await p.route("**/*",r=>{const u=new URL(r.request().url());if(u.origin===origin&&u.pathname==="/")return r.fulfill({contentType:"text/html",body:html});if(u.origin===origin&&/^\/(?:style\.css|participants\.css|knowledge\.css|portraits\.css|call-media\.css|stage\.css|team-board\.css|syscoin\.svg|worklog\.js|ui\.js|thread-files\.js|chat\.js|message-edits\.js|media\.js|document-reader\.js|pdf-reader\.js|chat-size\.js|portraits\.js|portrait-image\.js)$/.test(u.pathname))return r.fulfill({path:path.join(portal,u.pathname)});unexpected.push(u.href);return r.abort();});
 await p.goto(origin);await p.evaluate(async()=>{
  const {taskBrowser}=await import("/worklog.js");for(const id of ["workspace","activity","work-tools","task-directory"])document.getElementById(id).hidden=false;document.getElementById("task-directory").open=true;document.getElementById("team").hidden=true;document.getElementById("alert").hidden=true;
  const root=document.querySelector("#directory-work");window.outs=[{id:61,title:"Source",name:"Sam",version:1,body:"First submission",source:"https://example.invalid/evidence",checks:0,uses:0}];
  for(let i=0;i<10;i++)outs.push({id:62+i,title:"Evidence "+i,name:"Sam",version:1,body:"Fictional reading ".repeat(8),checks:0,uses:0});
  window.calls=[];const card={key:"peer:1",title:"Fictional task",state:"working",assignees:[],updated:1800000000};
  window.tools=taskBrowser({root,api:async(op,body,q)=>{calls.push([op,body,q]);return {card,names:{},now:1800000000,links:{items:[],before:0},events:[],outputs:outs};},name:id=>id||"",openChat:()=>{throw Error("Unexpected action")},current:()=>true,changed:()=>{throw Error("Unexpected change")}});
  await tools.show("","peer:1");
 });
 const rows=p.locator("#directory-work .task-update"),source=rows.first().getByRole("link");assert.equal(await rows.count(),11);
 const first=rows.filter({has:p.getByText("Evidence 2",{exact:true})}),next=rows.filter({has:p.getByText("Evidence 3",{exact:true})});
 await source.focus();await first.evaluate(el=>scrollBy({top:el.getBoundingClientRect().top+20,behavior:"instant"}));
 const geometry=loc=>loc.evaluate(el=>{const r=el.getBoundingClientRect(),a=document.activeElement.getBoundingClientRect(),x=r.left+r.width/2,y=(Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2;return {top:r.top,bottom:r.bottom,scroll:scrollY,sourceBottom:a.bottom,focus:document.activeElement.matches('a.citation[href="https://example.invalid/evidence"]'),hit:el.contains(document.elementFromPoint(x,y))};});
 const beforeFirst=await geometry(first),beforeNext=await geometry(next);assert.ok(beforeFirst.top<0&&beforeFirst.bottom>0&&beforeFirst.hit&&beforeNext.top>=0&&beforeNext.bottom<=460&&beforeNext.hit&&beforeNext.sourceBottom<0&&beforeNext.focus,JSON.stringify({beforeFirst,beforeNext}));
 await p.evaluate(async mode=>{
  if(mode==="removed first")outs.splice(3,1);else if(mode==="revised first")outs[3].version++;else if(mode==="duplicate first")outs.splice(3,0,{...outs[3]});
  else if(mode==="no survivor")outs.splice(3,4);
  outs.unshift({id:99,title:"New earlier material",name:"Sam",version:1,body:"New earlier material ".repeat(80),checks:0,uses:0});await tools.refresh(null,true);
 },mode);
 if(mode==="no survivor"){assert.equal(await next.count(),0);assert.equal(await p.evaluate(()=>scrollY),beforeNext.scroll);assert.ok(await p.evaluate(()=>document.activeElement.matches('a.citation[href="https://example.invalid/evidence"]')));}
 else{const target=mode==="unchanged first"?first:next,prior=mode==="unchanged first"?beforeFirst:beforeNext;const after=await geometry(target);assert.ok(after.focus&&after.sourceBottom<0&&after.hit&&Math.abs(after.top-prior.top)<=1,JSON.stringify({prior,after}));}
 assert.deepEqual(await p.evaluate(()=>calls),[["worklog",null,"&item=peer%3A1"],["worklog",null,"&item=peer%3A1"]]);assert.deepEqual(unexpected,[]);
});
