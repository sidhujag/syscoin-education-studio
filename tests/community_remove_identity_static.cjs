// Detached actual community member action; all native dialogs are cancelled.
// No contribution service, authorization, request, or destructive action is mounted.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=n=>fs.readFileSync(path.join(__dirname,"../portal",n),"utf8");
const source=read("community.js"),ui=read("ui.js");
function slice(s,start,end){const a=s.indexOf(start),b=s.indexOf(end,a);assert.ok(a>=0&&b>a,start);return s.slice(a,b);}
const renderer=slice(source,"function member(p,m,owner,now,forms){","function draw({owner");
const labels=slice(source,"const labels=","const fieldChecks");
// Run the production consent prefix, stopping at the first possible state/write step.
const consent=slice(source,'async function update(payload,passive=false,question="",replaying=false){','    const call=++seq;')+'    updates.push(payload);\n  }';
const memberAction=slice(source,"function memberAction(","const draftFields=");
const helpers=slice(ui,"export function node(","export function pathIcon(").replaceAll("export function","function");
assert.ok(renderer.includes('update({...values,action,member:m.id,revision:m.revision},false,question)'));
assert.ok(renderer.includes('memberAction(remove,p,m,owner?"revoke":"withdraw")'));
const browserType=process.env.STUDIO_STATIC_WEBKIT==="1"?webkit:chromium;
let browser;
before(async()=>browser=await browserType.launch(browserType===webkit?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
for(const width of [320,1180])for(const role of ["owner-active","owner-invited","viewer-active"])test("Community exact removal identity · "+role+" · "+width,async t=>{
  const page=await browser.newPage({viewport:{width,height:440},offline:true,serviceWorkers:"block"});
  const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort();});
  t.after(async()=>{await page.close();assert.deepEqual(requests,[])});
  await page.setContent('<main id="rows"></main>');
  const members=[{id:101,project:"alpha",credit:"Reader"},{id:102,project:"alpha",credit:"Reader"},{id:103,project:"beta",credit:"Reader"}];
  const expected=members.map(m=>({target:"Contributor #"+m.id+" · Project "+m.project+" · Project with same label",button:role==="owner-active"?"Remove participant":role==="owner-invited"?"Remove invitation":"Withdraw"}));
  await page.evaluate(({renderer,labels,memberAction,helpers,consent,members,role})=>{
    // Real node/button helpers and real member renderer; no network path.
    // Empty fictional posts and an inert viewer participation body keep the
    // fixture isolated to the final contributor action.
    const mount=new Function("members","role",helpers+labels+memberAction+
      'const projectActions=new WeakMap(),draftFields=()=>false,participation=()=>{};'+
      'window.updates=[];const account={role:role==="viewer-active"?"viewer":"owner"},busy=false,unconfirmed=new Map();'+consent+renderer+
      'for(const m of members){const p={id:m.project,label:"Project with same label"};'+
      'const owner=role!=="viewer-active",state=role==="owner-invited"?"invited":"active";'+
      'const box=member(p,{...m,state,revision:7,posts:[]},owner,0,new Map());'+
      'document.querySelector("#rows").append(box);}')
    mount(members,role);
  },{renderer,labels,memberAction,helpers,consent,members,role});
  const actual=[];
  for(const control of await page.locator("#rows button").all()){
    const attrs=await control.evaluate(e=>({name:e.textContent,description:e.getAttribute("aria-description")}));
    const dialog=page.waitForEvent("dialog");
    const pressed=control.press("Enter");
    const d=await dialog;assert.equal(d.type(),"confirm");
    const message=d.message();await d.dismiss();await pressed;
    actual.push({...attrs,message});
  }
  console.log("COMMUNITY_REMOVE_IDENTITY "+JSON.stringify({width,role,actual}));
  assert.equal(actual.length,members.length);
  assert.deepEqual(await page.evaluate(()=>updates),[]);
  assert.deepEqual(actual.map(v=>v.name),expected.map(v=>v.button));
  assert.deepEqual(actual.map(v=>v.description),expected.map(v=>v.target));
  assert.equal(new Set(actual.map(v=>v.message)).size,members.length);
  actual.forEach((v,i)=>{
    assert.ok(v.message.startsWith(expected[i].button+" — "+expected[i].target+"?"),v.message);
    assert.match(v.message,/participation, posts, credit and outcomes/);
  });
});
