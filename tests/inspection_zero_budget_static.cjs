// Actual read-only member inspection projection, authored profile and fictional grants.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict"),{before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),html=fs.readFileSync(path.join(portal,"index.html"),"utf8").replace('<script type="module" src="/app.js"></script>',""),origin="https://inspection.example.invalid";
let browser;before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));after(()=>browser?.close());
for(const width of [320,1180])test("Inspection retains explicit zero grant ceilings "+width,async t=>{
 const p=await browser.newPage({viewport:{width,height:760},offline:true,reducedMotion:"reduce",serviceWorkers:"block"});t.after(()=>p.close());const unexpected=[];
 await p.route("**/*",r=>{const u=new URL(r.request().url());if(u.origin===origin&&u.pathname==="/")return r.fulfill({contentType:"text/html",body:html});if(u.origin===origin&&/^\/(?:style\.css|participants\.css|knowledge\.css|portraits\.css|call-media\.css|stage\.css|team-board\.css|syscoin\.svg|oversight\.js|learning\.js|ui\.js)$/.test(u.pathname))return r.fulfill({path:path.join(portal,u.pathname)});unexpected.push(u.href);return r.abort();});
 await p.goto(origin);await p.evaluate(async()=>{
  const {memberInspection}=await import("/oversight.js"),d=document.querySelector("#detail");d.dataset.side="profile";d.querySelector("#chat-side").hidden=false;d.querySelector("#person-more").hidden=false;d.querySelector("#person").textContent="Fictional reader";d.querySelector("#side-title").textContent="Profile";d.showModal();
  window.calls=[];const props={action:"service_read",status:"active",calls_left:5,expires_at:1800000000},values=[[0,0],[0,1500000],[1000000,0],[2000000,5000000],[null,null]];
  const permissions=values.map(([max_micros,remaining_micros],i)=>({...props,id:i+1,max_micros,remaining_micros,...(i===2?{status:"budget_limit"}:{})}));
  const inspection=memberInspection(async(op,body,q)=>{calls.push([op,body,q]);return {member:"fictional",as_of:1799999990,model:{recent:[]},permissions,usage:[],attention:[],decisions:[],tools:[]};},()=>"fictional");
  inspection.show("fictional");d.querySelector("#member-inspection").open=true;
 });
 const group=p.locator("#inspection-report details").filter({hasText:"Studio operation grants"});await group.locator("summary").waitFor();await group.locator("summary").press("Enter");
 const lines=await group.locator("p small").allTextContents();assert.equal(lines.length,5);
 const expected=["$0.00 left, up to $0.00 per call","$1.50 left, up to $0.00 per call","$0.00 left, up to $1.00 per call","$5.00 left, up to $2.00 per call"];
 for(let i=0;i<expected.length;i++)assert.ok(lines[i].includes(expected[i]),JSON.stringify(lines));
 assert.ok(lines[0].includes("Granted")&&lines[2].includes("Budget limited")&&!lines[4].includes("per call"),JSON.stringify(lines));
 assert.deepEqual(await p.evaluate(()=>calls),[["member-inspection",null,"&member=fictional"]]);assert.deepEqual(unexpected,[]);
});
