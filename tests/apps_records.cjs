// Exercise results through the public panel, with all requests handled in memory.
const {after,before,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
const site="https://results.example.invalid";

async function mount(t,width,result,{height=width===320?568:846,inline=false}={}){
  const p=await browser.newPage({viewport:{width,height},hasTouch:width<600,offline:true,serviceWorkers:"block"});
  p.setDefaultTimeout(3000);
  const errors=[];
  p.on("pageerror",e=>errors.push(e.message));
  t.after(async()=>{await p.close();assert.deepEqual(errors,[]);});
  await p.route("**/*",r=>{
    const url=new URL(r.request().url());
    if(url.origin===site&&url.pathname==="/")return r.fulfill({contentType:"text/html",body:
      '<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="style.css"><link rel="stylesheet" href="apps.css">'+
      '<style>#reading{margin:0 16px 0 60px}#reading:empty{display:none}.apps-host{width:100%;height:100dvh;margin:auto}</style>'+
      '<div id="reading"></div><div class="apps-host" hidden></div>'});
    if(url.origin===site&&/^\/(style.css|apps.css|apps.js|ui.js)$/.test(url.pathname))
      return r.fulfill({path:path.join(__dirname,"../portal",url.pathname)});
    errors.push(url.href);return r.abort();
  });
  await p.goto(site);
  await p.evaluate(async({result,inline})=>{
    const {createApps}=await import("/apps.js"),root=document.querySelector(".apps-host");
    const app={id:"test",revision:"r",name:"Reports",provider:"Lab",enabled:true,permissions:{invoke:true,present:true}};
    const tool={name:"report",title:"Read",version:"v",inputSchema:{type:"object",properties:{}}};
    const destination={thread:"group:1",root:0};
    const record={app:app.id,revision:app.revision,state:"succeeded",present:true,updated:1800000000,...result};
    const card={...record,destination,mode:"snapshot",author:"Ava",name:app.name,provider:app.provider,audience:"Team",event:18};
    window.actions=[];
    const panel=createApps({root,origin:()=>({destination}),show:()=>{root.hidden=false;},hide:()=>{root.hidden=true;},
      api:async({action})=>{
        actions.push(action);
        if(action==="tools")return {items:[tool]};
        if(action==="describe")return {item:tool};
        if(action==="call"||action==="receipt")return {item:record};
        if(action==="preview")return {title:record.summary,audience:"Team",stamp:"1",choices:[]};
        if(action==="shared")return {items:[card]};
        if(action==="catalog")return {items:[app]};
        throw Error("Unexpected "+action);
      }});
    if(inline)panel.card(document.querySelector("#reading"),card);
    else panel.open(app);
  },{result,inline});
  if(!inline){
    await p.getByRole("button",{name:"Run privately"}).click();
    await p.locator(".ap-answer").waitFor();
  }
  return p;
}
async function check(p,tag){
  assert.deepEqual(await p.evaluate(()=>[document.documentElement,...document.querySelectorAll(
    ".ap-content,.ap-values,dt,dd,li,.ap-json,.ap-json pre,.ap-card,.ap-open")].
    filter(el=>el.clientWidth&&el.scrollWidth>el.clientWidth+1).map(el=>el.className||el.tagName)),[]);
  if(process.env.STUDIO_TEST_SHOTS)await p.screenshot({path:path.join(process.env.STUDIO_TEST_SHOTS,tag+".png")});
}
const sample={summary:"Two observations",data:{entries:[
  {reading:0,confirmed:false,annotation:null},{reading:4.1,confirmed:true,annotation:"Good"}
],metadata:{source:"Field notes",changes:["A","B"]}}};

for(const width of [320,390,880,1320]){
  test("Plain answer, typed records and full local JSON at "+width,async t=>{
    const p=await mount(t,width,sample);
    assert.equal(await p.innerText(".ap-answer"),sample.summary);
    assert.deepEqual(await p.locator(".ap-records>li dd").allInnerTexts(),["0","No","Not provided","4.1","Yes","Good"]);
    assert.equal(await p.locator(".ap-json pre:visible").count(),0);
    await check(p,"records-"+width);
    await p.locator(".ap-json summary").click();
    assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),sample.data);
    await check(p,"records-json-"+width);
    assert.deepEqual(await p.evaluate(()=>actions),["tools","describe","call"]);
  });
}
test("The inline Open action stays on one line with a long date and opens a saved record",async t=>{
  const p=await mount(t,320,sample,{inline:true});
  const open=p.locator(".ap-open");
  await p.locator(".ap-foot small").evaluate(el=>{el.textContent="Wednesday, September 23, 2026, 11:59 PM";});
  assert.ok(await open.evaluate(el=>{
    const text=document.createRange();text.selectNodeContents(el);
    return text.getClientRects().length===1&&el.offsetHeight>=44;
  }));
  await check(p,"records-inline-320");
  assert.equal(await p.locator(".ap-values").count(),0);
  await open.click();await p.locator(".ap-records").waitFor();
  assert.equal(await p.innerText(".ap-answer"),sample.summary);
  assert.equal(await p.evaluate(()=>actions.includes("call")),false);
});
test("Nested records and raw data stay inert, even in the sharing preview",async t=>{
  const label="<img src=/unwanted>",text="</pre><a href='/unwanted'>"+"z".repeat(200);
  const data={[label]:{child:[{"field":text,"count":0},null,false,["",{},[]]]}};
  const p=await mount(t,320,{summary:"Mixed",data});
  await p.getByRole("button",{name:"Share…"}).click();
  await p.getByRole("button",{name:"Share snapshot"}).waitFor();
  await p.locator(".ap-json summary").click();
  assert.deepEqual(JSON.parse(await p.innerText(".ap-json pre")),data);
  assert.equal(await p.locator(".ap-result img,.ap-result a").count(),0);
  await check(p,"records-preview-320");
  assert.equal(await p.evaluate(()=>actions.includes("share")),false);
});
test("Large replies have a bounded preview and retain the complete data",async t=>{
  const data={points:Array.from({length:400},(_,i)=>[i,false])};
  const p=await mount(t,390,{summary:"Samples",data});
  assert.ok(await p.locator(".ap-result *").count()<50);
  await p.locator(".ap-json summary").click();
  assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),data);
});
test("A summary alone needs no record or extra controls",async t=>{
  const p=await mount(t,320,{summary:"Done"});
  assert.equal(await p.innerText(".ap-result"),"Done");
  assert.equal(await p.locator(".ap-json,.ap-values").count(),0);
});
