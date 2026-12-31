// Detached actual succession confirmation handlers and markup.
// Every native dialog is dismissed; no invitation, code, network or mutation is issued.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium,webkit}=require("playwright-core");
const read=n=>fs.readFileSync(path.join(__dirname,"../portal",n),"utf8");
const source=read("hosting.js"),html=read("index.html");
function slice(s,start,end){const a=s.indexOf(start),b=s.indexOf(end,a);assert.ok(a>=0&&b>a,start);return s.slice(a,b);}
const handlers=slice(source,"const canSucceed=()=>",'$("coordinator-revoke").onclick=');
const caption=slice(source,'$("succession-invite").textContent=','text("succession-status"');
const markup=slice(html,'<details id="succession" hidden>','</details>')+'</details>';
assert.ok(handlers.includes('request("assembly",{action:"succession_invite",batch:team.batch,founder_revision:team.founder_revision})'));
assert.ok(handlers.includes('request("assembly",{action:"succession_revoke",batch:team.batch,founder_revision:team.founder_revision})'));
const browserType=process.env.STUDIO_STATIC_WEBKIT==="1"?webkit:chromium;
let browser;
before(async()=>browser=await browserType.launch(browserType===webkit?{}:{executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
const consequences=" When they accept, the old agent is retired. Identities, private history and permissions will not transfer.";
const expectations={
 initial:"Pause shared work and invite a new coordinator?"+consequences,
 replacement:"Replace the pending successor invitation? The previous code will stop working. Shared work stays paused."+consequences,
 revocation:"Revoke the successor invitation? Shared work stays paused until you reopen it."
};
for(const width of [320,1180])for(const mode of ["initial","replacement","revocation"])test("Detached succession confirmation · "+mode+" · "+width,async t=>{
  const page=await browser.newPage({viewport:{width,height:440},offline:true,serviceWorkers:"block"});
  const requests=[];await page.route("**/*",r=>{requests.push(r.request().url());return r.abort()});
  t.after(async()=>{await page.close();assert.deepEqual(requests,[])});
  await page.setContent(markup);
  await page.evaluate(({caption,handlers,mode})=>{
    window.actions=[];window.hides=0;
    const mount=new Function("mode",
      'const $=id=>document.getElementById(id),recent=()=>true,settings=()=>({}),founder=()=>false,inFlight=false;'+
      'const team={independent:true,batch:"fixture-batch",founder_revision:7,succession_pending:mode!=="initial"};'+
      'const request=(op,body)=>actions.push({op,body}),hideInvitation=()=>hides++;'+caption+handlers+
      '$("succession").hidden=false;$("succession").open=true;'+
      '$("succession-invite").disabled=!canSucceed();'+
      '$("succession-revoke").disabled=!canSucceed()||!team.succession_pending;');
    mount(mode);
  },{caption,handlers,mode});
  const button=page.locator(mode==="revocation"?"#succession-revoke":"#succession-invite");
  assert.equal(await button.textContent(),mode==="initial"?"Invite a successor":
    mode==="replacement"?"Replace pending successor code":"Revoke successor invitation");
  const event=page.waitForEvent("dialog"),pressed=button.press("Enter");
  const dialog=await event;assert.equal(dialog.type(),"confirm");const message=dialog.message();await dialog.dismiss();await pressed;
  const result={width,mode,message,actions:await page.evaluate(()=>actions),hides:await page.evaluate(()=>hides)};
  console.log("SUCCESSION_CONFIRMATION "+JSON.stringify(result));
  assert.deepEqual(result.actions,[]);assert.equal(result.hides,0);
  assert.equal(result.message,expectations[mode]);
});
