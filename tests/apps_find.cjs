// Real Apps shell, local routes and synthetic authorized projections only.
const {before,after,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
const origin="https://find.invalid";
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());

async function mount(t,width=390,height=844,guest=false,controlledClock=false,timeout=3000){
  const p=await browser.newPage({viewport:{width,height},hasTouch:width<600,offline:true,serviceWorkers:"block"});
  p.setDefaultTimeout(timeout);
  const calls=[],errors=[],now=Math.floor(Date.now()/1000);
  if(controlledClock)await p.clock.install({time:new Date(now*1000)});
  const members=[{id:"coordinator",rank:"coordinator",name:"Aster",role:"Coordinator",sector:"studio"},
    {id:"sam",name:"Sam Ray",role:"Engineering",sector:"engineering",manager_id:"coordinator"}];
  const app={id:"north",name:"Release calendar",description:"Choose a release date.",revision:"r1",provider:"Harbor",
    enabled:true,pinned:false,subscribed:false,permissions:{invoke:true,present:false,subscribe:false}};
  const tool={name:"Read:Dates",title:"Read dates",version:"v1",inputSchema:{type:"object",
    properties:{project:{type:"string",title:"Project"}}}};
  const hit={app:app.id,name:app.name,provider:app.provider,revision:app.revision,enabled:true,native:false};
  const rows=[{id:"sam",kind:"person",title:"Sam Ray",description:"Engineering"},
    {id:"method:2",kind:"method",title:"Verify release files",description:"Compare the release inventory.",status:"contested"},
    {id:"report:7",kind:"solution",title:"The first release",description:"What the team learned."},
    {id:"guide:5:2",kind:"guide",title:"Starting a release",description:"Prepare a checklist."},
    {id:"knowledge:4",kind:"note",title:"Release timing",description:"The review runs every week."},
    {id:"tool:1",kind:"tool",title:"Release helper",description:"Check a build.",status:"checked"}]
    .map(row=>row.kind==="person"?{...row,evidence:guest?[]:[{reference:"tool:1",title:"Release helper",status:"checked",checks:2,uses:1,version:3}]}:
      {...row,reference:row.id,author:["method","tool"].includes(row.kind)?"sam":"lin",byline:["method","tool"].includes(row.kind)?"Sam Ray":"Lin",source:"Team handbook",
        ...(row.kind==="tool"?{checks:2,uses:1,version:3}:{})});
  if(guest)rows.splice(1);
  rows.push({...hit,id:app.id,kind:"app",title:app.name,description:app.description},
    {...hit,id:"opaque-ID",kind:"operation",operation:tool.name,title:tool.name,description:"Find a release date."});
  const state={rows,app,tool,members,...(controlledClock?{appRevision:1}:{})};
  const channel={id:3,title:"Releases",latest:2,revision:1,updated_at:now};
  const history=[{id:2,member_id:"sam",created_at:now,body:"Do not ship today."}];
  async function respond(op,u,data){
    switch(op){
    case "session":return {role:guest?"participant":"owner",channels:guest,conversations:true,apps:true,
      email:"person@example.invalid",expires_at:now+3600};
    case "snapshot":if(state.snapshotHook)await state.snapshotHook();return {now,members,version:1,usage:{calls:0,budget:1},enabled:false,projects:[],activity:[],cases:[],
      ...(state.appRevision==null?{}:{app_revision:state.appRevision})};
    case "messages":return {member:u.get("member"),items:history};
    case "conversations":return {channels:[channel]};
    case "channel-list":return {id:"human-"+"7".repeat(32),name:"Janet Li",channels:[channel],members,tasks:[]};
    case "channel-read":return {thread:"group:3",group:{...channel,members:["sam"]},names:{},items:history};
    case "knowledge":{
      assert.ok(!guest);
      const key=u.get("item")||u.get("search");
      calls.push({action:"knowledge",key});
      if(state.knowledgeRead)await state.knowledgeRead(key);
      const row=rows.find(r=>r.reference===key);
      if(!row)return {item:null};
      const item={...row,key,kind:row.kind==="solution"?"note":row.kind,body:"Current text for "+key,
        scope:"Studio",summary:row.description,evidence:[],status:row.status||"reference",checks:0,uses:0,
        ...state.knowledgeDetails?.[key]};
      return u.has("item")?{item}:{items:[item]};
    }
    case "apps":
      calls.push(data);
      if(state.hook){const result=await state.hook(data);if(result)return result;}
      if(data.action==="catalog")return {items:[app],next:null,pins:[],discover:true};
      if(data.action==="discover"){
        const q=data.query;
        assert.ok((q.trim()||data.author)&&[...q].length<=160);
        return {items:rows.filter(r=>(!data.kinds||data.kinds.includes(r.kind))&&
          (!data.author||r.author===data.author)&&(!q&&data.author||r.id===q||q==="release")),next:null,truncated:false};
      }
      if(data.action==="tools")return {items:[{...tool,name:"wrong"},tool],next:null};
      if(data.action==="resolve"){
        const hit=rows.find(r=>r.kind==="operation"&&r.id===data.reference&&r.app===data.app&&r.operation===data.tool);
        return hit?{app:{...app,native:hit.native},item:tool}:{};
      }
      if(data.action==="describe")return {item:tool};
    }
    throw Error("Unexpected request "+op+" "+JSON.stringify(data));
  }
  p.on("pageerror",e=>errors.push(e.message));
  t.after(async()=>{await p.close();assert.deepEqual(errors,[]);});
  await p.route("**/*",async route=>{
    try{
      const req=route.request(),url=new URL(req.url());
      assert.equal(url.origin,origin);
      if(url.pathname!=="/api/studio"){
        assert.match(url.pathname,/^\/(?:[\w-]+\.(js|css|svg)|(?:p01|team)\.png)?$/);
        return await route.fulfill({path:path.join(__dirname,"../portal",url.pathname==="/"?"index.html":url.pathname)});
      }
      const op=url.searchParams.get("op");
      assert.equal(req.method(),op==="apps"?"POST":"GET");
      const json=await respond(op,url.searchParams,req.postDataJSON());
      await route.fulfill(json.syntheticReadFailure?{status:503,json:{error:"Synthetic read unavailable."}}:
        json.syntheticChangedRead?{status:409,json:{error:"Synthetic results changed."}}:{json});
    }catch(e){errors.push(e.message);await route.abort().catch(()=>{});}
  });
  await p.goto(origin,{waitUntil:"domcontentloaded"});
  await p.locator(".apps-nav").waitFor({state:"attached"});
  const panel=p.locator(".apps-host"),button=name=>panel.getByRole("button",{name,exact:true});
  const search=panel.getByLabel("Find in Studio");
  async function find(query="release"){
    await search.fill(query);await search.press("Enter");
  }
  const pick=title=>panel.locator(".ap-row").filter({has:p.locator("strong").filter({hasText:new RegExp("^"+title.replace(/[.*+?^$\{\}()|\[\]\\]/g,"\\$&")+"$")})});
  const directory=()=>p.locator(".apps-directory").click();
  const shot=async label=>{
    const bounds=await panel.evaluate(el=>[el,...el.querySelectorAll(".ap-content,.ap-search,input,select,.ap-row,.ap-reading")].
      filter(n=>n.clientWidth&&n.scrollWidth>n.clientWidth+1).map(n=>n.className));
    assert.deepEqual(bounds,[]);
    if(process.env.STUDIO_TEST_SHOTS)await p.screenshot({path:path.join(process.env.STUDIO_TEST_SHOTS,
      "find-"+width+"-"+label+".png")});
  };
  return {p,panel,search,find,pick,button,rows,calls,state,directory,shot};
}

for(const pending of ["warming","partial"]){
  test("Cold meaning search offers one deliberate refresh without losing the question "+pending,async t=>{
    const {p,panel,directory,find,pick,button,search,calls,state,shot}=await mount(t,320,568);
    let first=true;
    state.hook=data=>{
      if(data.action==="discover"&&first){
        first=false;return {items:[],next:null,[pending]:true};
      }
    };
    await directory();await find();await button("Search again").waitFor();
    assert.doesNotMatch(await panel.innerText(),/No matches/);
    await shot(pending);
    await button("Search again").click();await pick("Sam Ray").waitFor();
    assert.equal(await search.inputValue(),"release");
    assert.equal(await search.evaluate(el=>el===document.activeElement),true);
    assert.equal(await button("Search again").count(),0);
    assert.deepEqual(calls.filter(d=>d.action==="discover").map(d=>d.query),["release","release"]);
    assert.equal(calls.some(d=>d.action==="call"),false);
  });
}

for(const width of [320,1180])test("Find · tools and skills share a filter and older writing stays a note at "+width,async t=>{
  const {panel,directory,find,pick,button,rows,calls,state}=await mount(t,width);
  const tool=rows.find(row=>row.id==="tool:1"),legacy=rows.find(row=>row.kind==="method");
  Object.assign(tool,{skill:true,status:"untested",checks:0,uses:0});
  state.knowledgeDetails={"tool:1":{published:true,status:"untested",skill:true}};
  await directory();const filter=panel.getByLabel("Filter results");
  assert.equal(await filter.locator('option[value="methods"]').count(),0);
  await filter.selectOption({label:"Tools & skills"});await find();
  const row=pick(tool.title);await row.waitFor();
  assert.match(await row.innerText(),/Skill/);
  assert.equal(await pick(legacy.title).count(),0);
  await row.click();await panel.getByText("Current text for tool:1").waitFor();
  assert.match(await panel.locator(".ap-kind").innerText(),/Skill.*Independent check passed/);
  await button("Back").click();await row.waitFor();
  await filter.selectOption("knowledge");await pick(legacy.title).waitFor();
  assert.match(await pick(legacy.title).innerText(),/Note/);
  assert.equal(await row.count(),0);
  assert.ok(calls.every(d=>["catalog","knowledge","discover"].includes(d.action)));
});

for(const width of [320,1180])test("Find · current tools and skills retain exact release and usage at "+width,async t=>{
  const {panel,directory,find,pick,button,rows,calls,state,shot}=await mount(t,width);
  const peer=rows.find(row=>row.id==="tool:1");
  Object.assign(peer,{skill:true,status:"untested",state:"approved",release:"peer:1:3",checks:0,uses:0});
  const cases=[["tool:2","Project formatter",false,"Tool","peer:2:3"],
    ["tool:4","Monthly totals",true,"Skill","peer:4:3"]];
  state.knowledgeDetails={"tool:1":{published:true,status:"contested",checks:1}};
  for(const [id,title,skill,,release] of cases){
    rows.push({...peer,id,reference:id,release,title,skill,status:"proven",checks:3,uses:2});
    state.knowledgeDetails[id]={published:true,checks:5,uses:3};
  }
  await directory();await panel.getByLabel("Filter results").selectOption({label:"Tools & skills"});await find();
  const row=pick(peer.title);await row.waitFor();
  assert.match(await row.innerText(),/Skill.*Independent check passed/);
  assert.match(await row.innerText(),/Other operator groups: 0 checked · 0 used/);
  await shot("current-releases");
  await row.click();await panel.getByText("Current text for tool:1").waitFor();
  assert.match(await panel.locator(".ap-kind").innerText(),/Skill.*Disputed/);
  assert.match(await panel.innerText(),/peer:1:3 · Other operator groups: 1 checked · 0 used/);
  for(const [id,title,,kind,release] of cases){
    await button("Back").click();
    const current=pick(title);await current.waitFor();
    const check=async box=>{
      assert.match(await box.locator(".ap-kind").innerText(),new RegExp(kind+" · Used by another operator"));
      assert.doesNotMatch(await box.innerText(),/No reported checks|runs|adopters|other users/);
    };
    await check(current);
    assert.match(await current.innerText(),/Revision 3 · Approved · Other operator groups: 3 checked · 2 used/);
    await current.click();await panel.getByText("Current text for "+id).waitFor();
    await check(panel);
    assert.ok((await panel.innerText()).includes(release+" · Approved · Other operator groups: 5 checked · 3 used"));
    await shot("current-"+kind);
  }
  assert.deepEqual(calls.filter(d=>d.action==="knowledge").map(d=>d.key),["tool:1",...cases.map(row=>row[0])]);
  assert.ok(calls.every(d=>["catalog","knowledge","discover"].includes(d.action)));
});

for(const width of [320,1180])test("Find · exact published tool detail distinguishes review and later evidence at "+width,async t=>{
  const {panel,directory,find,pick,button,rows,calls,state}=await mount(t,width);
  const tool=rows.find(row=>row.id==="tool:1");
  Object.assign(tool,{status:"untested",checks:0,uses:0});
  assert.equal("published" in tool,false);
  // The search card has only report evidence; the exact reference carries
  // the release flag separately. Never infer it from the title or counters.
  state.knowledgeDetails={"tool:1":{published:true,status:"untested"}};
  await directory();await find();
  const row=pick(tool.title);
  await row.waitFor();
  assert.match(await row.innerText(),/No reported checks/);
  assert.doesNotMatch(await row.innerText(),/Independent check passed|Tests passed/);
  await row.click();
  await panel.getByText("Current text for tool:1").waitFor();
  assert.match(await panel.locator(".ap-kind").innerText(),/Independent check passed/);
  assert.doesNotMatch(await panel.locator(".ap-kind").innerText(),/No reported checks/);
  await button("Back").click();await row.waitFor();
  assert.match(await row.innerText(),/No reported checks/);
  state.knowledgeDetails["tool:1"]={published:true,status:"checked",checks:1,uses:0};
  await row.click();await panel.getByText("Current text for tool:1").waitFor();
  assert.match(await panel.locator(".ap-kind").innerText(),/Checked by another operator/);
  assert.doesNotMatch(await panel.locator(".ap-kind").innerText(),/Independent check passed|Tests passed/);
  await button("Back").click();await row.waitFor();
  state.knowledgeDetails["tool:1"]={published:false,status:"untested",checks:0,uses:0};
  await row.click();await panel.getByText("Current text for tool:1").waitFor();
  assert.match(await panel.locator(".ap-kind").innerText(),/No reported checks/);
  assert.deepEqual(calls.filter(d=>d.action==="knowledge").map(d=>d.key),["tool:1","tool:1","tool:1"]);
  assert.equal(calls.some(d=>["describe","resolve","tools","call"].includes(d.action)),false);
});
for(const width of [320,1180])test("Find · field reports are distinct unverified agent observations at "+width,async t=>{
  const {panel,directory,find,pick,button,calls}=await mount(t,width);
  await directory();
  const filter=panel.getByLabel("Filter results"),options=await filter.locator("option").allTextContents();
  assert.ok(options.includes("Field reports")&&!options.includes("Lessons"),JSON.stringify(options));
  await filter.selectOption({label:"Field reports"});
  await panel.getByText("Type a word or name to search field reports.",{exact:true}).waitFor();
  await find();const report=pick("The first release");await report.waitFor();
  assert.match(await report.innerText(),/Field report · Unverified/);
  assert.equal(await panel.locator(".ap-row").count(),1);
  assert.deepEqual(calls.at(-1),{action:"discover",query:"release",cursor:0,kinds:["solution"]});
  await report.click();await panel.getByText("Current text for report:7").waitFor();
  assert.match(await panel.locator(".ap-kind").innerText(),/Field report · Unverified/);
  await button("Back").click();await report.waitFor();
  assert.ok(await report.evaluate(e=>e===document.activeElement));assert.equal(await filter.inputValue(),"reports");
  assert.deepEqual(calls.filter(d=>d.action==="knowledge").map(d=>d.key),["report:7"]);
  assert.ok(calls.every(d=>["catalog","discover","knowledge"].includes(d.action)));
});
for(const width of [320,1180])test("Find · field report topic is unverified text, guide source stays distinct at "+width,async t=>{
  const {panel,directory,find,pick,button,rows,calls}=await mount(t,width);
  const url="https://example.invalid/lesson-topic";
  rows.find(row=>row.id==="report:7").source=url;
  rows.find(row=>row.id==="guide:5:2").source=url;
  await directory();await find();
  await pick("The first release").click();
  await panel.getByText("Topic · "+url,{exact:true}).waitFor();
  assert.match(await panel.innerText(),/Unverified/);
  assert.equal(await panel.locator("a").count(),0);
  await button("Back").click();
  await pick("Starting a release").click();
  await panel.getByText(url,{exact:true}).waitFor();
  assert.equal(await panel.getByText("Topic · "+url,{exact:true}).count(),0);
  assert.deepEqual(calls.filter(d=>d.action==="knowledge").map(d=>d.key),["report:7","guide:5:2"]);
  assert.equal(calls.some(d=>["describe","resolve","tools","call"].includes(d.action)),false);
});
for(const [w,h] of [[320,568],[390,844],[568,320],[880,760],[1320,856]]){
  test("One Find outside chat, all source types and exact Back at "+w,async t=>{
    const {p,panel,directory,find,pick,button,search,calls,shot}=await mount(t,w,h);
    await directory();await find();await pick("Sam Ray").waitFor();
    assert.equal(await panel.locator(".ap-row").count(),8);
    assert.deepEqual(calls.filter(d=>d.action==="discover"),[{action:"discover",query:"release",cursor:0}]);
    assert.match(await pick("Verify release files").innerText(),/Disputed/);
    assert.match(await pick("The first release").innerText(),/Unverified/);
    assert.equal(await p.locator("#detail").isVisible(),false);
    await shot("results");
    const hit=pick("The first release");
    await hit.evaluate(b=>b.scrollIntoView({block:"center"}));
    const top=(await hit.boundingBox()).y;
    await hit.click();
    await panel.getByText("Current text for report:7").waitFor();await shot("lesson");
    await button("Back").click();await hit.waitFor();
    assert.equal(await search.inputValue(),"release");
    assert.ok(await hit.evaluate(b=>document.activeElement===b));
    assert.ok(Math.abs((await hit.boundingBox()).y-top)<2);
    await pick("Verify release files").click();
    await panel.getByText("Current text for method:2").waitFor();
    await button("Open in Knowledge").click();
    await p.locator("#knowledge-detail").getByText("Current text for method:2").waitFor();
    assert.equal(calls.filter(d=>["describe","resolve","tools","call"].includes(d.action)).length,0);
  });
}

for(const width of [320,1180])test("Find · Team and profile reuse the same authorized published capability list at "+width,async t=>{
  const {p,panel,find,pick,button,calls}=await mount(t,width);
  const entry=p.locator("#nav .apps-directory");
  assert.equal(await p.locator(".apps-directory").count(),1);
  assert.equal(await p.locator("#team-find").count(),0);
  assert.equal(await entry.innerText(),"Find & apps");
  const bounds=await entry.boundingBox(),nav=await p.locator("#nav").boundingBox();
  assert.ok(bounds.x>=nav.x-1&&bounds.x+bounds.width<=nav.x+nav.width+1,JSON.stringify({bounds,nav}));
  await entry.focus();await entry.press("Enter");
  assert.ok(await panel.getByLabel("Find in Studio",{exact:true}).evaluate(el=>el===document.activeElement));
  await find();await pick("Sam Ray").click();
  await panel.getByText("Verified shared work").waitFor();
  assert.match(await pick("Release helper").innerText(),/Other operator groups: 2 checked · 1 used/);
  await pick("Release helper").click();
  await panel.getByText("Current text for tool:1").waitFor();
  await button("Back").click();await button("Published references").click();
  await pick("Verify release files").waitFor();
  assert.equal(await panel.locator(".ap-row").count(),2);
  assert.ok(await pick("Release helper").isVisible());
  assert.deepEqual(calls.filter(d=>d.author).at(-1),
    {action:"discover",query:"",cursor:0,author:"sam",kinds:["method","tool","note"]});
  await button("Back").click();await button("Open profile").click();
  await p.locator("#profile-methods").waitFor();
  await p.fill("#draft","Not for discovery.");
  await p.click("#profile-methods");await pick("Release helper").waitFor();
  assert.equal(await panel.locator(".ap-row").count(),2);
  await button("Close Apps").click();
  assert.equal(await p.inputValue("#draft"),"Not for discovery.");
  assert.doesNotMatch(JSON.stringify(calls),/Not for discovery/);
  assert.ok(!calls.some(d=>["call","describe","resolve"].includes(d.action)));
});

test("External metadata stays local until explicit choice and exact schema",async t=>{
  const {directory,find,pick,panel,calls,button}=await mount(t);
  await directory();await find();await pick("Read:Dates").click();
  await button("Open operation").waitFor();
  assert.deepEqual(calls.at(-1),{action:"discover",query:"opaque-ID",cursor:0,kinds:["operation"]});
  assert.ok(calls.every(d=>["catalog","discover"].includes(d.action)));
  const before=calls.length;
  await button("Open operation").click();
  await panel.getByLabel("Project").fill("Kit");
  assert.deepEqual(calls.slice(before),[{action:"resolve",app:"north",revision:"r1",tool:"Read:Dates",reference:"opaque-ID"}]);
  await button("Back").click();await pick("Read:Dates").click();await button("Open operation").click();
  assert.equal(await panel.getByLabel("Project").inputValue(),"Kit");
  assert.equal(calls.filter(d=>d.action==="call").length,0);
});

for(const width of [320,1180])test("Find · one-step Message checks the exact current person and keeps details available at "+width,async t=>{
  const {p,panel,directory,find,pick,button,calls,state}=await mount(t,width,856);
  await directory();await find();await pick("Sam Ray").waitFor();
  const direct=button("Message Sam Ray");
  assert.ok(await direct.isVisible());
  await panel.getByLabel("Find in Studio",{exact:true}).press("ArrowDown");
  assert.ok(await pick("Sam Ray").evaluate(el=>el===document.activeElement));
  await pick("Sam Ray").click();await panel.getByText("Verified shared work").waitFor();
  await button("Back").click();await direct.waitFor();
  state.hook=d=>d.action==="discover"&&d.query==="sam"?{items:[],next:null}:null;
  await direct.click();await panel.getByText(/changed or is no longer available/).waitFor();
  assert.ok(!await p.isVisible("#detail"));
  state.hook=null;await direct.click();await p.waitForSelector("#messages article");
  assert.equal(await p.innerText("#person"),"Sam Ray");
  assert.ok(await p.locator("#draft").evaluate(el=>el===document.activeElement));
  assert.ok(await p.isHidden("#person-more"));
  assert.deepEqual(calls.filter(d=>d.action==="discover"&&d.query==="sam").at(-1),{action:"discover",query:"sam",kinds:["person"],cursor:0});
  assert.ok(calls.every(d=>["catalog","discover"].includes(d.action)));
});

for(const width of [320,1180])test("Find · a pointer Message follows the chosen person unless focus moves at "+width,async t=>{
  const {p,panel,button,search,directory,find,state,calls}=await mount(t,width,640);
  const reads=[];
  p.on("request",r=>{
    const q=new URL(r.url()).searchParams;
    if(q.get("op")==="messages")reads.push(q.get("member"));
  });
  await directory();await find();
  const direct=button("Message Sam Ray"),activate=()=>width===320?direct.tap():direct.click();
  const exact=d=>d.action==="discover"&&d.query==="sam";
  let release;
  const pending=new Promise(resolve=>release=resolve);
  state.hook=d=>exact(d)?pending:null;
  try{
    await activate();
    await panel.getByRole("status").filter({hasText:/opening/i}).waitFor();
    await search.click();
  }finally{release();}
  await p.waitForFunction(()=>!document.querySelector('[data-contact="sam"]')?.disabled);
  assert.ok(await search.evaluate(el=>el===document.activeElement));
  assert.deepEqual(reads,[]);
  // Activate from the search field without focusing the button by script.
  state.hook=null;await activate();await p.waitForSelector("#messages article");
  assert.deepEqual(reads,["sam"]);
  assert.equal(await p.innerText("#person"),"Sam Ray");
  assert.ok(await p.locator("#draft").evaluate(el=>el===document.activeElement));
  assert.ok(!await panel.isVisible());
  assert.equal(calls.filter(exact).length,2);
  assert.ok(calls.every(d=>["catalog","discover"].includes(d.action)));
});

for(const [width,failure] of [[320,false],[1180,false],[1180,true]])test("Find · pressing Message again during a lookup at "+width+(failure?" with a failure before release":""),async t=>{
  const {p,panel,button,directory,find,state,calls}=await mount(t,width,640);
  const reads=[];
  p.on("request",r=>{
    const q=new URL(r.url()).searchParams;
    if(q.get("op")==="messages")reads.push(q.get("member"));
  });
  await directory();await find();
  const direct=button("Message Sam Ray"),exact=d=>d.action==="discover"&&d.query==="sam";
  const point=await direct.evaluate(el=>{
    const r=el.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2];
  });
  // Repeat at the same coordinates even while the native button is disabled.
  const press=()=>width===320?p.touchscreen.tap(...point):p.mouse.click(...point);
  let release;
  const pending=new Promise(resolve=>release=resolve);
  state.hook=d=>exact(d)?pending:null;
  try{
    await press();
    const status=panel.getByRole("status").filter({hasText:/opening/i});await status.waitFor();
    assert.ok(await direct.isDisabled());
    if(failure){
      await p.mouse.down();release({syntheticReadFailure:true});
      await panel.getByText(/Couldn’t load this right now/).waitFor();
      await p.mouse.up();
      assert.ok(await direct.evaluate(el=>!el.disabled&&el===document.activeElement));
    }else{
      await press();
      assert.ok(await status.evaluate(el=>el===document.activeElement));
    }
    assert.deepEqual(reads,[]);
  }finally{release();}
  if(failure){state.hook=null;await p.keyboard.press("Space");}
  await p.waitForSelector("#messages article");
  assert.equal(calls.filter(exact).length,failure?2:1);
  assert.deepEqual(reads,["sam"]);
  assert.ok(await p.locator("#draft").evaluate(el=>el===document.activeElement));
  assert.ok(!await panel.isVisible());
});

test("A person opens the owner profile without sending, and respects a newer draft",async t=>{
  const {p,directory,find,pick,button,calls}=await mount(t,1320,856);
  await directory();await find();await pick("Sam Ray").click();
  await button("Open profile").click();
  await p.locator('#detail[data-side="profile"] #person-more').waitFor();
  await p.locator("#side-close").click();
  const draft=p.locator("#draft");
  await draft.fill("Not ready yet.");
  await p.locator("#send .apps-add").click();await p.locator(".apps-browse").click();
  await find();await pick("Sam Ray").click();
  await draft.fill("Not ready before Monday.");
  await button("Close Apps").click();
  assert.equal(await draft.inputValue(),"Not ready before Monday.");
  assert.doesNotMatch(JSON.stringify(calls),/Monday|Not ready/);
});

test("A channel member can review a role without a contact or owner access",async t=>{
  const {p,panel,directory,find,pick,button,calls}=await mount(t,1320,856,true);
  await directory();await find();await pick("Sam Ray").click();
  await panel.getByText("Engineering").waitFor();
  assert.equal(await button("Open profile").count(),0);
  await button("Back").click();await panel.getByLabel("Filter results").waitFor();
  assert.equal(await button("Message Sam Ray").count(),0);
  assert.equal(await panel.locator("option[value=knowledge]").count(),0);
  assert.equal(calls.filter(d=>d.action==="knowledge").length,0);
  assert.equal(await p.locator(".apps-nav").count(),1);
});

test("Expired sources cannot open cached roles, reports or operations",async t=>{
  const {panel,find,pick,button,directory,rows,calls}=await mount(t);
  await directory();await find();
  for(const title of ["The first release","Sam Ray","Read:Dates"]){
    await pick(title).waitFor();
    rows.splice(rows.findIndex(r=>r.title===title),1);
    await pick(title).click();
    await panel.getByText(/changed or is no longer available/).waitFor();
    assert.doesNotMatch(await panel.innerText(),/Engineering|Current text|The first release|Read:Dates/);
    await button("Back").click();
  }
  assert.ok(!calls.some(d=>d.action==="tools"));
});

test("New input wins over a delayed query, an opaque cursor and a ranking reset",async t=>{
  const {panel,find,pick,button,directory,rows,calls,state,search}=await mount(t);
  let ready,resume,reset=true;
  const held=new Promise(r=>ready=r),cursor=2**52+12;
  const page={items:rows.slice(0,1),next:cursor,truncated:true};
  state.hook=data=>{
    if(data.query==="slow")return new Promise(done=>{resume=done;ready();});
    if(data.query!=="release"||data.kinds)return;
    if(!data.cursor)return page;
    return reset?{restart:"Order changed",items:[],next:null}:
      {items:rows.slice(1,2),next:null,truncated:false};
  };
  await directory();await find("slow");await held;await find();
  await button("Show more").waitFor();resume({items:rows.slice(3),next:null});
  await button("Show more").click();
  await button("Start from the first page").waitFor();
  assert.equal(await panel.locator(".ap-row").count(),0);
  reset=false;await button("Start from the first page").click();
  await button("Show more").click();
  await pick("Verify release files").waitFor();
  assert.deepEqual(calls.filter(d=>d.query==="release").map(d=>d.cursor),[0,cursor,0,cursor]);
  assert.equal(await panel.locator(".ap-row").count(),2);
  assert.equal(await search.inputValue(),"release");
  await panel.getByLabel("Filter results").selectOption("reports");
  await pick("The first release").waitFor();
  assert.deepEqual(calls.at(-1),{action:"discover",query:"release",cursor:0,kinds:["solution"]});
  await pick("The first release").click();await button("Back").click();
  await pick("The first release").waitFor();
  assert.equal(await panel.getByLabel("Filter results").inputValue(),"reports");
});

for(const width of [320,1180])for(const outcome of ["success","failure","newer focus"])
test("Find ranking restart · held first page keeps "+outcome+" keyboard context at "+width,async t=>{
  const {p,panel,directory,find,pick,button,search,rows,calls,state}=await mount(t,width,width===320?640:420);
  const cursor=2**52+12,nextCursor=cursor+4096,page={items:rows.slice(0,1),next:cursor,truncated:true},
    changed={items:rows.slice(1,2),next:nextCursor,truncated:true};
  const held=Promise.withResolvers(),started=Promise.withResolvers(),requested=[];
  let restarting=false,settled=false;
  t.after(()=>held.resolve(page));
  state.hook=data=>{
    if(data.action!=="discover"||data.query!=="release"||data.kinds)return;
    requested.push(data.cursor);
    if(data.cursor===cursor||data.cursor===nextCursor){restarting=true;return {restart:"Order changed",items:[],next:null};}
    if(!restarting)return page;
    if(settled)return changed;
    started.resolve();return held.promise;
  };
  await directory();await find();await button("Show more").press("Enter");
  const restart=button("Start from the first page");await restart.waitFor();
  assert.equal(await panel.locator(".ap-row").count(),0);
  assert.ok(await restart.evaluate(el=>el===document.activeElement));
  await p.evaluate(()=>{
    window.findRestartEnter=null;
    document.addEventListener("keydown",e=>{
      if(e.key==="Enter")window.findRestartEnter={trusted:e.isTrusted,key:e.key};
    },{once:true,capture:true});
  });
  const focus=()=>p.evaluate(()=>{
    const e=document.activeElement,r=e.getBoundingClientRect();
    return {tag:e.tagName,role:e.getAttribute("role"),text:e.textContent?.slice(0,100),inside:!!e.closest(".apps-host"),visible:r.width>0&&r.height>0};
  });
  await p.keyboard.press("Enter");await started.promise;
  assert.deepEqual(await p.evaluate(()=>window.findRestartEnter),{trusted:true,key:"Enter"});
  const during=await focus();
  if(outcome==="newer focus"){await search.focus();await search.evaluate(el=>el.setSelectionRange(2,5));}
  settled=true;held.resolve(outcome==="failure"?{syntheticReadFailure:true}:changed);
  const target=outcome==="failure"?button("Try again"):pick(rows[1].title);
  await target.waitFor();
  // Let the read finish before checking the ownership of its final control.
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const after=await focus();
  const owned=await (outcome==="newer focus"?search:target).evaluate(el=>el===document.activeElement);
  if(outcome==="newer focus")assert.deepEqual(await search.evaluate(el=>[el.selectionStart,el.selectionEnd]),[2,5]);
  console.log("FIND_RANKING_RESTART",JSON.stringify({width,outcome,during,after,owned,requested}));
  assert.equal(await search.inputValue(),"release");
  assert.equal(await panel.getByLabel("Filter results").inputValue(),"all");
  assert.deepEqual(requested,[0,cursor,0]);
  assert.ok(calls.every(d=>["catalog","discover"].includes(d.action)));
  assert.ok(during.role==="status"&&during.inside&&during.visible&&/Loading|Still loading/.test(during.text),JSON.stringify(during));
  assert.ok(owned&&after.inside&&after.visible,JSON.stringify(after));
  if(outcome==="failure"){
    await p.keyboard.press("Enter");await pick(rows[1].title).waitFor();
    assert.ok(await pick(rows[1].title).evaluate(el=>el===document.activeElement));
    assert.deepEqual(requested,[0,cursor,0,0]);
    assert.ok(calls.every(d=>["catalog","discover"].includes(d.action)));
  }
  if(outcome==="success"){
    // The new ranking gives a different continuation. That order may also
    // change before Show more; restart again rather than combining rankings.
    await button("Show more").press("Enter");await restart.waitFor();
    assert.ok(await restart.evaluate(el=>el===document.activeElement));
    await p.keyboard.press("Enter");await pick(rows[1].title).waitFor();
    assert.ok(await pick(rows[1].title).evaluate(el=>el===document.activeElement));
    assert.deepEqual(requested,[0,cursor,0,nextCursor,0]);
    assert.ok(calls.every(d=>["catalog","discover"].includes(d.action)));
  }
});

for(const height of [180,240])test("Find ranking restart · loading text stays visible through retry at 320x"+height,async t=>{
  const {p,directory,find,pick,button,rows,state,calls}=await mount(t,320,height,false,true);
  const held=Promise.withResolvers(),started=Promise.withResolvers(),cursor=2**45+135;
  let attempts=0;
  state.hook=data=>{
    if(data.action!=="discover"||data.query!=="release")return;
    if(data.cursor===cursor)return {restart:"Order changed",items:[],next:null};
    if(++attempts===1)return {items:rows.slice(0,1),next:cursor};
    if(attempts===2){started.resolve();return held.promise;}
    return {items:rows.slice(1,2),next:null};
  };
  t.after(()=>held.resolve({items:[],next:null}));
  await directory();await find();await button("Show more").press("Enter");
  const restart=button("Start from the first page");await restart.waitFor();
  assert.ok(await restart.evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Enter");await started.promise;
  const check=async text=>{
    const reading=await p.evaluate(()=>{
      const el=document.activeElement,range=document.createRange();
      range.selectNodeContents(el);
      const r=range.getBoundingClientRect(),x=(r.left+r.right)/2;
      const visible=y=>el.contains(document.elementFromPoint(x,y));
      return {role:el.getAttribute("role"),text:el.textContent,top:r.top,bottom:r.bottom,
        first:visible(r.top+1),last:visible(r.bottom-1)};
    });
    assert.equal(reading.role,"status");assert.match(reading.text,text);
    assert.ok(reading.first&&reading.last,JSON.stringify(reading));
  };
  await check(/Loading/);await p.clock.fastForward(2300);await check(/Still loading/);
  held.resolve({syntheticReadFailure:true});
  const retry=button("Try again");await retry.waitFor();
  assert.ok(await retry.evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Enter");const result=pick(rows[1].title);await result.waitFor();
  assert.ok(await result.evaluate(el=>el===document.activeElement));
  assert.deepEqual(calls.filter(d=>d.action==="discover"&&d.query==="release").map(d=>d.cursor),[0,cursor,0,0]);
  assert.ok(calls.every(d=>["catalog","discover"].includes(d.action)));
});

for(const width of [320,1180])test("Find search · modified vertical arrows preserve native editing at "+width,async t=>{
  const {p,panel,directory,pick,search,rows,calls,state}=await mount(t,width,width===320?640:420);
  let results=false;
  state.hook=data=>data.action==="discover"&&data.query==="release"?
    {items:results?rows:[],next:null}:null;
  await directory();await search.fill("release");await panel.getByText("No matches. Try a different search.",{exact:true}).waitFor();
  const keys=["Shift+ArrowDown","Control+ArrowDown","Alt+ArrowDown","Meta+ArrowDown"];
  await p.evaluate(()=>document.addEventListener("keydown",e=>{
    if(e.key==="ArrowDown")window.findArrow=e;
  },true));
  const selection=()=>search.evaluate(e=>({value:e.value,start:e.selectionStart,end:e.selectionEnd,
    direction:e.selectionDirection,focused:e===document.activeElement}));
  const press=async key=>{
    await search.focus();await search.evaluate(e=>e.setSelectionRange(2,2));
    const before=await selection();await p.keyboard.press(key);
    const after=await selection(),event=await p.evaluate(()=>({trusted:findArrow.isTrusted,prevented:findArrow.defaultPrevented}));
    return {before,after,event};
  };
  const native=[];
  for(const key of keys)native.push(await press(key));
  results=true;await search.press("Enter");await pick(rows[0].title).waitFor();
  const actual=[];
  for(const key of keys)actual.push(await press(key));
  const synthetic=[];
  for(const mode of ["composing","legacy","prevented"]){
    await search.focus();synthetic.push(await search.evaluate((el,mode)=>{
      el.setSelectionRange(2,2);
      const e=new KeyboardEvent("keydown",{key:"ArrowDown",bubbles:true,cancelable:true,
        isComposing:mode==="composing",keyCode:mode==="legacy"?229:40});
      if(mode==="prevented")e.preventDefault();
      el.dispatchEvent(e);
      return {mode,keyCode:e.keyCode,composing:e.isComposing,prevented:e.defaultPrevented,trusted:e.isTrusted,
        focused:el===document.activeElement,selection:[el.selectionStart,el.selectionEnd]};
    },mode));
  }
  console.log("FIND_NATIVE_ARROWS",JSON.stringify({width,keys,native,actual,synthetic}));
  assert.equal(await search.inputValue(),"release");
  assert.deepEqual(calls.filter(d=>d.action==="discover").map(d=>[d.query,d.cursor]),[["release",0],["release",0]]);
  assert.ok(calls.every(d=>["catalog","discover"].includes(d.action)));
  assert.ok(native.every(r=>r.after.focused&&r.event.trusted&&!r.event.prevented),JSON.stringify(native));
  assert.deepEqual(actual,native);
  assert.deepEqual(synthetic,[
    {mode:"composing",keyCode:40,composing:true,prevented:false,trusted:false,focused:true,selection:[2,2]},
    {mode:"legacy",keyCode:229,composing:false,prevented:false,trusted:false,focused:true,selection:[2,2]},
    {mode:"prevented",keyCode:40,composing:false,prevented:true,trusted:false,focused:true,selection:[2,2]}
  ]);
  assert.equal(await panel.locator(".ap-row").count(),rows.length);
  const down=await press("ArrowDown");
  assert.ok(down.event.trusted&&down.event.prevented);assert.ok(await pick(rows[0].title).evaluate(el=>el===document.activeElement));
  assert.equal(down.after.value,"release");
  assert.ok(calls.every(d=>["catalog","discover"].includes(d.action)));
});

test("Empty categories and overlong input send no universal request",async t=>{
  const {panel,find,pick,directory,calls,search}=await mount(t);
  await directory();await panel.getByLabel("Filter results").selectOption({label:"Tools & skills"});
  await panel.getByText(/Type a word or name/).waitFor();
  await find("x".repeat(161));
  await panel.getByText(/160 characters/).waitFor();
  assert.equal((await search.inputValue()).length,161);
  assert.equal(calls.filter(d=>d.action==="discover").length,0);
  await find();await pick("Release helper").waitFor();
  assert.equal(await pick("Verify release files").count(),0);
  await search.press("ArrowDown");
  assert.ok(await pick("Release helper").evaluate(el=>el===document.activeElement));
  await panel.getByLabel("Filter results").selectOption("pinned");
  await pick("Release calendar").waitFor();
  assert.deepEqual(calls.at(-1),{action:"catalog",filter:"pinned",query:"release",cursor:0});
});

for(const change of ["revision","version","name","scope"])test("Operation blocked after change in "+change,async t=>{
  const {panel,directory,find,pick,button,rows,state,calls}=await mount(t);
  const hit=rows.at(-1);
  hit.version="v1";hit.native=true;
  await directory();await find();await pick("Read:Dates").waitFor();
  // Native Open is now explicit on the result. Change the state after
  // the exact discovery read, at the same resolver boundary as before.
  state.hook=d=>{
    if(d.action!=="resolve")return null;
    if(change==="revision")state.app.revision="r2";
    if(change==="version")state.tool.version="v2";
    if(change==="name")state.tool.name="read:dates";
    if(change==="scope")rows.pop();
    return null;
  };
  await pick("Read:Dates").click();
  await panel.getByText(/changed or is no longer available/).waitFor();
  assert.deepEqual(calls.at(-1),{action:"resolve",app:"north",revision:"r1",tool:"Read:Dates",reference:"opaque-ID",version:"v1"});
  assert.equal(calls.filter(d=>["describe","call"].includes(d.action)).length,0);
  if(["revision","scope"].includes(change))assert.equal(calls.filter(d=>d.action==="tools").length,0);
});


for(const width of [320,1180])test("Pass17 passive app catalog · empty personal filters name their scope at "+width,async t=>{
  const {p,panel,search,find,pick,state,calls,directory}=await mount(t,width);
  const {app}=state;
  app.enabled=false;
  state.hook=data=>data.action==="catalog"?{items:data.filter==="all"?[app]:[],next:null,pins:[],discover:true}:null;
  await directory();await pick(app.name).waitFor();
  const filter=panel.getByLabel("Filter results");
  const notice=panel.locator(".ap-content [role=status]").first();
  for(const [value,copy] of [["pinned","No pinned apps."],["subscribed","No subscribed apps."],["enabled","No enabled apps."]]){
    await filter.selectOption(value);
    await p.waitForFunction(()=>document.querySelector(".apps-host .ap-content [role=status]")?.textContent.startsWith("No "));
    assert.equal(await notice.innerText(),copy);
    assert.equal(await pick(app.name).count(),0);
    assert.equal((await filter.inputValue()),value);
  }
  await find("nonmatching");
  await panel.getByText("No matches. Try a different search.",{exact:true}).waitFor();
  assert.equal(calls.filter(d=>d.action==="catalog").at(-1).query,"nonmatching");
  await find("   ");
  await p.waitForFunction(()=>document.querySelector(".apps-host .ap-content [role=status]")?.textContent.startsWith("No "));
  assert.equal(await notice.innerText(),"No enabled apps.");
  assert.equal(await search.inputValue(),"   ");
  assert.equal(calls.filter(d=>d.action==="catalog").at(-1).query,"");
  await filter.selectOption("all");await pick(app.name).waitFor();
  assert.equal(await search.inputValue(),"   ");
  assert.ok(!calls.some(d=>["call","resolve","describe","tools","preferences"].includes(d.action)));
});

for(const width of [320,1180])test("Pass17 passive app labels · available catalog and Find disclose off & enabled state at "+width,async t=>{
  const {p,panel,find,pick,state,calls,directory,button}=await mount(t,width);
  const {app}=state;
  const off={...app,id:"south",name:"Release reference",enabled:false};
  const unknown={...app,id:"west",name:"Release glossary"};delete unknown.enabled;
  state.rows.push(...[off,unknown].map(a=>({...a,app:a.id,kind:"app",title:a.name,native:false})));
  state.hook=data=>data.action==="catalog"?{items:[app,off,unknown],next:null,pins:[],discover:true}:null;
  await directory();await pick(off.name).waitFor();
  assert.match(await pick(off.name).innerText(),/Off for you/);
  assert.match(await pick(app.name).innerText(),/Enabled for you/);
  assert.match(await pick(unknown.name).innerText(),/Enabled state unknown/);
  await find();await pick(off.name).waitFor();
  assert.match(await pick(off.name).innerText(),/Off for you/);
  assert.match(await pick(app.name).innerText(),/Enabled for you/);
  assert.match(await pick(unknown.name).innerText(),/Enabled state unknown/);
  assert.doesNotMatch(await pick(unknown.name).innerText(),/Off for you/);
  await pick(off.name).click();
  await panel.getByRole("heading",{name:off.name,exact:true}).waitFor();
  assert.match(await panel.locator(".ap-kind").innerText(),/Off for you/);
  assert.equal(await button("Open app").count(),1);
  await button("Back").click();await pick(app.name).waitFor();
  await pick(app.name).click();
  await panel.getByRole("heading",{name:app.name,exact:true}).waitFor();
  assert.match(await panel.locator(".ap-kind").innerText(),/Enabled for you/);
  await button("Back").click();await pick(unknown.name).waitFor();
  await pick(unknown.name).click();
  await panel.getByRole("heading",{name:unknown.name,exact:true}).waitFor();
  assert.match(await panel.locator(".ap-kind").innerText(),/Enabled state unknown/);
  assert.ok(!calls.some(d=>["call","resolve","describe","tools","preferences"].includes(d.action)));
});

test("Recent Find selection affects only the next authorized picker order",async t=>{
  const {p,directory,find,pick,state,button,calls}=await mount(t);
  const alternate={...state.app,id:"east",name:"Other app"};
  let visible=true;
  state.hook=d=>d.action==="catalog"&&!d.query?{items:visible?[alternate,state.app]:[alternate],
    next:null,pins:[],discover:true}:null;
  await directory();await find();await pick("Read:Dates").click();await button("Open operation").click();
  await p.locator(".ap-form").waitFor();await button("Close Apps").click();
  await p.locator('#branches [data-member="sam"]').click();
  const plus=p.locator("#send .apps-add"),first=p.locator(".apps-result strong").first();
  await plus.click();await first.waitFor();assert.equal(await first.innerText(),state.app.name);
  await p.keyboard.press("Escape");visible=false;await plus.click();await first.waitFor();
  assert.deepEqual(await p.locator(".apps-result strong").allTextContents(),[alternate.name]);
  assert.equal(calls.filter(d=>d.action==="resolve").length,1);
  assert.equal(calls.filter(d=>d.action==="tools").length,0);
});

test("No installed apps still offers Find. A revoked role cannot open a profile",async t=>{
  const {p,panel,directory,find,pick,button,state}=await mount(t,1320,856);
  state.hook=d=>d.action==="catalog"?{items:[],next:null,discover:true}:null;
  await directory();await panel.getByText(/Find people/).waitFor();await find();
  await pick("Sam Ray").click();await button("Open profile").waitFor();
  let begin,resolve;
  const held=new Promise(r=>begin=r);
  state.hook=d=>d.action==="discover"?new Promise(r=>{resolve=r;begin();}):null;
  await button("Open profile").click();await held;
  resolve({items:[],next:null,truncated:false});
  await panel.getByText(/changed or is no longer available/).waitFor();
  assert.equal(await p.locator("#detail").isVisible(),false);
});

test("A late direct Find Message check cannot interrupt typing in the current chat",async t=>{
  const {p,panel,rows,find,pick,button,state}=await mount(t,1320,856);
  rows.push({kind:"person",id:"coordinator",title:"Aster",description:"Coordinator"});
  await p.locator('#branches [data-member="sam"]').click();
  await p.locator("#send .apps-add").click();await p.locator(".apps-browse").click();
  await find();await pick("Aster").waitFor();
  let begin,resolve;
  const held=new Promise(r=>begin=r);
  state.hook=d=>d.action==="discover"&&d.query==="coordinator"?new Promise(r=>{resolve=r;begin();}):null;
  await button("Message Aster").click();await held;
  const draft=p.locator("#draft");await draft.fill("Limit to 15");
  resolve({items:[rows.at(-1)],next:null,truncated:false});
  await p.waitForFunction(()=>!document.querySelector('[aria-label="Message Aster"]')?.disabled);
  await p.keyboard.type("00.");assert.equal(await draft.inputValue(),"Limit to 1500.");
  assert.equal(await p.locator("#person").innerText(),"Sam Ray");
  assert.ok(await panel.isVisible());
});

test("A late owner profile check cannot interrupt typing; an explicit revisit preserves the current draft",async t=>{
  const {p,panel,rows,find,pick,button,state,calls}=await mount(t,1320,856);
  rows.push({kind:"person",id:"coordinator",title:"Aster",description:"Coordinator"});
  await p.locator('#branches [data-member="sam"]').click();
  await p.locator("#send .apps-add").click();await p.locator(".apps-browse").click();
  await find();await pick("Aster").click();await button("Open profile").waitFor();
  let begin,resolve;
  const held=new Promise(r=>begin=r);
  state.hook=d=>d.action==="discover"?new Promise(r=>{resolve=r;begin();}):null;
  await button("Open profile").click();await held;
  const draft=p.locator("#draft");
  await draft.fill("Limit to 15");
  resolve({items:[rows.at(-1)],next:null,truncated:false});
  await p.waitForFunction(()=>!document.querySelector(".ap-bar button")?.disabled);
  await p.keyboard.type("00.");assert.equal(await draft.inputValue(),"Limit to 1500.");
  assert.equal(await p.locator("#person").innerText(),"Sam Ray");
  assert.ok(await panel.isVisible());
  state.hook=null;
  await button("Open profile").click();
  await p.locator("#person:has-text('Aster')").waitFor();
  assert.equal(await draft.inputValue(),"");
  await p.locator("#close").click();
  await button("Open profile").waitFor();
  await button("Close Apps").click();
  await p.locator('#branches [data-member="sam"]').click();
  await p.waitForFunction(()=>document.querySelector("#draft").value==="Limit to 1500.");
  assert.equal(await p.locator("#person").innerText(),"Sam Ray");
  assert.doesNotMatch(JSON.stringify(calls),/Limit to 1500/);
  assert.ok(!calls.some(d=>["call","share","vote"].includes(d.action)));
});

test("Same provider and operation keep the installation visible before and after Open",async t=>{
  const {p,panel,find,pick,button,directory,state,rows,calls,shot}=await mount(t,320,568);
  const first=rows.find(row=>row.kind==="operation");
  const second={...first,id:"south:dates",app:"south"};
  rows.push(second);
  let finish;
  state.hook=d=>{
    if(d.action==="resolve")return new Promise(resolve=>{
      finish=()=>resolve({app:{...state.app,id:"south",native:false},item:state.tool});
    });
  };
  await directory();await find();
  const results=pick("Read:Dates");
  await results.nth(1).waitFor();
  assert.match(await results.first().innerText(),/Harbor · north/);
  assert.match(await results.last().innerText(),/Harbor · south/);
  await results.last().click();await button("Open operation").waitFor();
  assert.match(await panel.innerText(),/Harbor · south/);
  assert.equal(calls.filter(c=>c.action==="resolve").length,0);
  await shot("same-provider");
  await button("Open operation").click();
  const status=panel.getByText("Still opening. No operation has run.");
  await status.waitFor({timeout:4500});
  assert.ok(await status.evaluate(el=>document.activeElement.contains(el)&&document.activeElement!==document.body));
  assert.equal(await panel.locator('[role="status"] [role="status"]').count(),0);
  finish();
  await panel.getByLabel("Project").waitFor();
  assert.match(await panel.innerText(),/Harbor · south/);
  assert.equal(calls.filter(c=>c.action==="call").length,0);
  assert.deepEqual(calls.filter(c=>c.action==="resolve").map(c=>c.app),["south"]);
  await shot("same-provider-form");
});
for(const width of [320,1180])test("Field report paging · failed read keeps cursor and keyboard retry at "+width,async t=>{
  const {p,panel,directory,find,pick,button,search,calls,state,rows}=await mount(t,width);
  const lesson=rows.find(r=>r.kind==="solution"),extra={...lesson,id:"report:8",reference:"report:8",title:"A second lesson"};
  state.hook=data=>data.action==="discover"&&data.kinds?.[0]==="solution"?
    (data.cursor?{items:[extra],next:null}:{items:[lesson],next:7}):null;
  let fail=true,attempts=0;
  await p.route("**/api/studio?op=apps",route=>{
    const data=route.request().postDataJSON();
    if(data.action==="discover"&&data.kinds?.[0]==="solution"&&data.cursor){
      attempts++;if(fail)return route.fulfill({status:503,json:{error:"Synthetic unavailable"}});
    }
    return route.fallback();
  });
  await directory();await panel.getByLabel("Filter results").selectOption("reports");await find();await pick(lesson.title).waitFor();
  const more=button("Show more");await more.waitFor();await more.focus();await p.keyboard.press("Enter");
  const retry=button("Try again");await retry.waitFor();
  assert.ok(await retry.evaluate(el=>el===document.activeElement));assert.equal(await pick(lesson.title).count(),1);
  fail=false;await p.keyboard.press("Enter");await pick(extra.title).waitFor();
  assert.ok(await pick(extra.title).evaluate(el=>el===document.activeElement));assert.equal(attempts,2);
  assert.equal(await search.inputValue(),"release");assert.ok(calls.every(r=>["catalog","discover"].includes(r.action)));
});

for(const width of [320,1180])for(const move of [false,true])test("Field report paging · retry of a rebuilt two-page list keeps focus through delayed second read at "+width+" move="+move,async t=>{
  const {p,panel,directory,find,pick,button,search,calls,state,rows}=await mount(t,width,844,false,true);
  const lesson=rows.find(r=>r.kind==="solution"),extra={...lesson,id:"report:8",reference:"report:8",title:"A second lesson"};
  const started=Promise.withResolvers(),pending=Promise.withResolvers();
  let phase="initial",pages=[],attempted=[];
  state.hook=data=>{
    if(data.action!=="discover"||data.kinds?.[0]!=="solution")return;
    pages.push(data.cursor);
    if(!data.cursor)return {items:[lesson],next:7};
    if(phase==="retry"){started.resolve();return pending.promise;}
    return {items:[extra],next:null};
  };
  await p.route("**/api/studio?op=apps",route=>{
    const data=route.request().postDataJSON();
    if(phase!=="initial"&&data.action==="discover"&&data.kinds?.[0]==="solution")attempted.push([phase,data.cursor]);
    if(phase==="failure"&&data.action==="discover"&&data.kinds?.[0]==="solution"&&data.cursor)
      return route.fulfill({status:503,json:{error:"Synthetic unavailable"}});
    return route.fallback();
  });
  await directory();await panel.getByLabel("Filter results").selectOption("reports");await find();
  await pick(lesson.title).waitFor();await button("Show more").click();await pick(extra.title).waitFor();
  await search.focus();phase="failure";state.appRevision++;
  await p.clock.fastForward(6500);
  const retry=button("Try again");await retry.waitFor();assert.equal(await pick(lesson.title).count(),1);
  assert.ok(await search.evaluate(el=>el===document.activeElement));
  phase="retry";await retry.focus();await p.keyboard.press("Enter");await started.promise;
  const active=await p.evaluate(()=>({tag:document.activeElement.tagName,role:document.activeElement.getAttribute("role"),text:document.activeElement.textContent?.slice(0,100),visible:document.activeElement.getClientRects().length>0}));
  assert.ok(active.role==="status"&&active.visible&&/Loading|Still loading/.test(active.text),"intermediate page dropped the owned loading focus: "+JSON.stringify(active));
  if(move)await search.focus();
  pending.resolve({items:[extra],next:null});await pick(extra.title).waitFor();
  assert.ok(await (move?search:pick(lesson.title)).evaluate(el=>el===document.activeElement));
  assert.equal(await panel.locator(".ap-row").count(),2);assert.equal(await search.inputValue(),"release");
  assert.equal(await panel.getByLabel("Filter results").inputValue(),"reports");
  assert.deepEqual(pages.slice(-3),[0,0,7]);
  assert.deepEqual(attempted,[["failure",0],["failure",7],["retry",0],["retry",7]]);
  assert.ok(calls.every(r=>["catalog","discover"].includes(r.action)));
});

for(const width of [320,1180])test("Independent passive Find error retry retains keyboard context at "+width,async t=>{
 const {p,panel,directory,find,pick,button,search,calls,state}=await mount(t,width);
 let failed=true;state.hook=data=>data.action==="discover"&&failed?{syntheticReadFailure:true}:null;
 await directory();await find();const retry=button("Try again");await retry.waitFor();
 await retry.focus();assert.ok(await retry.evaluate(e=>e===document.activeElement));
 failed=false;await retry.press("Enter");await pick("Verify release files").waitFor();
 const after=await p.evaluate(()=>({tag:document.activeElement.tagName,cls:document.activeElement.className,inside:!!document.activeElement.closest('.apps-host'),visible:document.activeElement.getClientRects().length>0}));
 assert.ok(after.tag!=="BODY"&&after.inside&&after.visible,JSON.stringify(after));
 assert.equal(await search.inputValue(),"release");assert.deepEqual(calls.filter(d=>d.action==="discover").map(d=>d.query),["release","release"]);
 assert.ok(!calls.some(d=>["call","resolve","describe","tools"].includes(d.action)));
});
for(const width of [320,1180])test("Independent passive Find retry preserves newer search focus during a pending read at "+width,async t=>{
 const {p,directory,find,pick,button,search,calls,state}=await mount(t,width);
 let phase="failed",started=Promise.withResolvers(),held=Promise.withResolvers();
 state.hook=data=>data.action==="discover"?(phase==="failed"?{syntheticReadFailure:true}:phase==="pending"?(started.resolve(),held.promise):null):null;
 await directory();await find();const retry=button("Try again");await retry.waitFor();
 phase="pending";
 try{
   await retry.press("Enter");await started.promise;
   await search.focus();phase="ready";await search.fill("new query");await search.press("Enter");
   await p.getByText("No matches. Try a different search.").waitFor();
   held.resolve({items:state.rows,next:null,truncated:false});
   await p.waitForFunction(()=>document.querySelector('.ap-search input').value==="new query");
   assert.ok(await search.evaluate(e=>e===document.activeElement));assert.equal(await pick("Verify release files").count(),0);
   assert.deepEqual(calls.filter(d=>d.action==="discover").map(d=>d.query),["release","release","new query"]);
 }finally{held.resolve({items:[],next:null});}
 assert.ok(!calls.some(d=>["call","resolve","describe","tools"].includes(d.action)));
});
for(const width of [320,1180])test("Independent passive Find repeated failure restores current Retry then recovers at "+width,async t=>{
 const {p,directory,find,pick,button,search,calls,state}=await mount(t,width);
 let count=0;state.hook=data=>data.action==="discover"&&++count<3?{syntheticReadFailure:true}:null;
 await directory();await find();const retry=button("Try again");await retry.waitFor();await retry.press("Enter");
 await retry.waitFor();assert.ok(await retry.evaluate(e=>e===document.activeElement));
 await p.keyboard.press("Enter");await pick("Verify release files").waitFor();
 assert.ok(await p.locator('.apps-host .ap-list button:focus').count());
 assert.equal(await search.inputValue(),"release");assert.equal(count,3);
 assert.ok(!calls.some(d=>["call","resolve","describe","tools"].includes(d.action)));
});
for(const width of [320,1180])test("Independent passive Find appended Retry preserves deliberately offscreen scroll at "+width,async t=>{
 const {p,directory,find,pick,button,calls,state}=await mount(t,width,340);
 let failed=true;
 const many=Array.from({length:12},(_,i)=>({...state.rows[1],id:"method:"+(100+i),title:"Earlier reference "+i,description:"Read-only release summary ".repeat(10)}));
 state.hook=data=>data.action==="discover"?(!data.cursor?{items:many,next:1}:failed?{syntheticReadFailure:true}:{items:[state.rows[1]],next:null}):null;
 await directory();await find();await button("Show more").press("Enter");const retry=button("Try again");await retry.waitFor();await retry.focus();
 const before=await retry.evaluate(e=>{const pane=e.closest('.ap-scroll');pane.scrollTop=0;const r=e.getBoundingClientRect(),b=pane.getBoundingClientRect();return {y:pane.scrollTop,top:r.top,bottom:b.bottom,focused:e===document.activeElement};});
 assert.ok(before.focused&&before.top>=before.bottom,JSON.stringify(before));failed=false;await p.keyboard.press("Enter");await pick("Verify release files").waitFor();
 const after=await p.evaluate(()=>({y:document.querySelector('.apps-host .ap-scroll').scrollTop,focus:document.activeElement.className}));
 assert.ok(after.y===before.y&&after.focus.includes('ap-row'),JSON.stringify({before,after}));
 assert.ok(!calls.some(d=>["call","resolve","describe","tools"].includes(d.action)));
});
for(const width of [320,1180])test("Independent passive Find delayed appended Retry respects a newer wheel scroll at "+width,async t=>{
 const {p,directory,find,pick,button,calls,state}=await mount(t,width,340);
 let phase="failed",started=Promise.withResolvers(),held=Promise.withResolvers();
 const many=Array.from({length:12},(_,i)=>({...state.rows[1],id:"method:"+(100+i),title:"Earlier reference "+i,description:"Read-only release summary ".repeat(10)}));
 state.hook=data=>data.action==="discover"?(!data.cursor?{items:many,next:1}:phase==="failed"?{syntheticReadFailure:true}:(started.resolve(),held.promise)):null;
 await directory();await find();await button("Show more").press("Enter");const retry=button("Try again");await retry.waitFor();
 await retry.focus();await retry.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
 const before=await retry.evaluate(e=>{const pane=e.closest('.ap-scroll'),r=e.getBoundingClientRect(),b=pane.getBoundingClientRect();return {y:pane.scrollTop,top:r.top,bottom:r.bottom,paneTop:b.top,paneBottom:b.bottom};});
 assert.ok(before.y>50&&before.top>=before.paneTop&&before.bottom<=before.paneBottom,JSON.stringify(before));phase="pending";
 try{
   await p.keyboard.press("Enter");await started.promise;
   const pane=p.locator('.apps-host .ap-scroll');const box=await pane.boundingBox();await p.mouse.move(box.x+box.width/2,box.y+box.height/2);await p.mouse.wheel(0,-10000);
   await p.waitForFunction(()=>document.querySelector('.apps-host .ap-scroll').scrollTop===0);
   held.resolve({items:[state.rows[1]],next:null});await pick("Verify release files").waitFor();
   const after=await p.evaluate(()=>({y:document.querySelector('.apps-host .ap-scroll').scrollTop,focus:document.activeElement.className}));
   assert.ok(after.y===0&&after.focus.includes('ap-row'),JSON.stringify(after));
 }finally{held.resolve({items:[],next:null});}
 assert.ok(!calls.some(d=>["call","resolve","describe","tools"].includes(d.action)));
});

for(const [width,height,scale] of [[320,340,1],[320,340,2],[568,320,1],[568,320,2],[1180,340,1],[1180,340,2],[320,240,2],[568,220,2]])test("Pass42 passive Find guides · distinguish exact published source title endings at "+width+"x"+height+" text="+scale,async t=>{
  const {p,panel,directory,find,pick,rows,calls}=await mount(t,width,height);
  const titles=["Reading public educational references in English","Reading public educational references in Spanish"];
  rows.splice(0,rows.length,...titles.map((title,i)=>({id:"guide:"+(41+i)+":1",reference:"guide:"+(41+i)+":1",kind:"guide",title,
    description:"Introductory educational notes.",source:"Public guide",author:"lin",byline:"Lin",status:"reference"})),
    {id:"guide:43:1",reference:"guide:43:1",kind:"guide",title:"Reference checklist",description:"Ordinary reading notes.",source:"Public guide",author:"lin",byline:"Lin",status:"reference"},
    {id:"knowledge:44",reference:"knowledge:44",kind:"note",title:"Ordinary reference note",description:"Ordinary reading notes.",source:"Public reference",author:"lin",byline:"Lin",status:"reference"});
  await directory();await find("release");for(const title of [...titles,"Reference checklist","Ordinary reference note"])await pick(title).waitFor();
  const list=panel.locator(".ap-list");
  if(scale===2)await list.evaluate(box=>{const nodes=[box,...box.querySelectorAll("*")],sizes=nodes.map(el=>[el,parseFloat(getComputedStyle(el).fontSize)]);for(const [el,size] of sizes)if(Number.isFinite(size))el.style.setProperty("font-size",size*2+"px","important");});
  const results=[];
  for(const title of [...titles,"Reference checklist","Ordinary reference note"]){
    const row=pick(title),name=row.locator("strong");await row.focus();
    const seen=await name.evaluate(el=>{
      const row=el.closest("button"),body=row.closest(".ap-scroll"),text=el.firstChild,word=el.textContent.split(" ").at(-1),range=document.createRange();
      range.setStart(text,text.length-word.length);range.setEnd(text,text.length);
      const pieces=()=>[...range.getClientRects()].filter(r=>r.width&&r.height),rect=el.getBoundingClientRect();
      const preRects=pieces().map(r=>({left:r.left-rect.left,right:r.right-rect.left,top:r.top-rect.top,bottom:r.bottom-rect.top}));
      const complete=pieces().length>0&&pieces().every(r=>r.top>=rect.top-.5&&r.bottom<=rect.bottom+.5&&r.left>=rect.left-.5&&r.right<=rect.right+.5);
      for(let i=0;i<pieces().length;i++){
        const r=pieces()[i],b=body.getBoundingClientRect(),top=b.top+body.clientTop,bottom=top+body.clientHeight;
        const delta=r.top<top?Math.floor(r.top-top):r.bottom>bottom?Math.ceil(r.bottom-bottom):0;
        if(delta)body.scrollBy({top:delta,behavior:"instant"});
      }
      const bounds=body.getBoundingClientRect(),top=Math.max(0,bounds.top+body.clientTop),bottom=Math.min(innerHeight,bounds.top+body.clientTop+body.clientHeight);
      return {title:el.textContent,complete,visible:pieces().every(r=>r.top>=top-.5&&r.bottom<=bottom+.5&&row.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))),
        focused:row===document.activeElement,horizontal:body.scrollWidth<=body.clientWidth&&document.documentElement.scrollWidth<=innerWidth,clamp:getComputedStyle(el).webkitLineClamp,
        titleHeight:rect.height,lineHeight:parseFloat(getComputedStyle(el).lineHeight),titleWidth:rect.width,copyWidth:el.parentElement.getBoundingClientRect().width,copyFont:parseFloat(getComputedStyle(el.parentElement).fontSize),preRects};
    });
    assert.equal(seen.title,title);assert.equal(await row.locator(".ap-copy small").evaluate(el=>getComputedStyle(el).webkitLineClamp),"3");results.push(seen);
  }
  if(process.env.STUDIO_PASS42_GEOMETRY)console.log("PASS42 GUIDE "+JSON.stringify({width,height,scale,results}));
  // Current exact published references keep their full authored titles,
  // including ordinary notes; only the descriptions keep their compact cap.
  assert.ok(results.slice(0,2).every(row=>row.complete&&row.visible&&row.focused&&row.horizontal),JSON.stringify(results));
  for(const row of results)assert.equal(row.clamp,"none",JSON.stringify(row));
  for(const short of results.slice(2))assert.ok(short.titleHeight<=2*short.lineHeight&&short.visible&&short.focused&&short.horizontal&&short.preRects.length>0&&
    short.preRects.every(r=>r.bottom<=short.titleHeight+.5&&r.left>=0&&r.right<=short.titleWidth+.5),JSON.stringify(short));
  assert.ok(calls.every(row=>["catalog","discover"].includes(row.action)),JSON.stringify(calls));assert.equal(calls.filter(row=>row.action==="discover").length,1);
});

for(const [width,height,scale] of [[320,340,1],[320,340,2],[568,320,1],[568,320,2],[1180,340,1],[1180,340,2],
  [320,240,2],[568,220,2]])test("Find field reports · distinguish exact source title endings at "+width+"x"+height+" text="+scale,async t=>{
  const {p,panel,directory,find,pick,rows,calls}=await mount(t,width,height);
  const titles=["Reading public educational references in English","Reading public educational references in Spanish"];
  rows.splice(0,rows.length,...titles.map((title,i)=>({id:"report:"+(20+i),reference:"report:"+(20+i),kind:"solution",title,
    description:"Introductory educational notes.",source:"Public educational topic",author:"lin",byline:"Lin",status:"reference"})),
    {id:"guide:21:1",reference:"guide:21:1",kind:"guide",title:"Reference checklist",description:"Ordinary reading notes.",source:"Public guide",author:"lin",byline:"Lin",status:"reference"},
    {id:"knowledge:21",reference:"knowledge:21",kind:"note",title:"Ordinary reference note",description:"Ordinary reading notes.",source:"Public reference",author:"lin",byline:"Lin",status:"reference"});
  await directory();await find("release");
  await pick(titles[0]).waitFor();await pick(titles[1]).waitFor();await pick("Reference checklist").waitFor();await pick("Ordinary reference note").waitFor();
  const list=panel.locator(".ap-list");
  if(scale===2)await list.evaluate(box=>{
    const nodes=[box,...box.querySelectorAll("*")],sizes=nodes.map(el=>[el,parseFloat(getComputedStyle(el).fontSize)]);
    for(const [el,size] of sizes)if(Number.isFinite(size))el.style.setProperty("font-size",size*2+"px","important");
  });
  // A short Guide still fits within its previous two-line visual budget.
  // Exact authored guide and ordinary note titles are no longer capped.
  const short=await pick("Reference checklist").locator("strong").evaluate(el=>({
    clamp:getComputedStyle(el).webkitLineClamp,height:el.getBoundingClientRect().height,line:parseFloat(getComputedStyle(el).lineHeight),
    constrained:el.parentElement.getBoundingClientRect().width<=16*parseFloat(getComputedStyle(el.parentElement).fontSize)
  }));
  assert.equal(short.clamp,"none");assert.ok(short.height<=2*short.line,JSON.stringify(short));
  for(const title of [...titles,"Ordinary reference note"]){
    const row=pick(title),name=row.locator("strong");await row.focus();
    const seen=await name.evaluate(el=>{
      const row=el.closest("button"),body=row.closest(".ap-scroll"),text=el.firstChild,word=el.textContent.split(" ").at(-1),
        range=document.createRange();range.setStart(text,text.length-word.length);range.setEnd(text,text.length);
      const pieces=()=>[...range.getClientRects()].filter(r=>r.width&&r.height);
      const rect=el.getBoundingClientRect();
      const complete=pieces().length>0&&pieces().every(r=>r.top>=rect.top-.5&&r.bottom<=rect.bottom+.5&&r.left>=rect.left-.5&&r.right<=rect.right+.5);
      for(let i=0;i<pieces().length;i++){
        const r=pieces()[i],b=body.getBoundingClientRect(),top=b.top+body.clientTop,bottom=top+body.clientHeight;
        const delta=r.top<top?Math.floor(r.top-top):r.bottom>bottom?Math.ceil(r.bottom-bottom):0;
        if(delta)body.scrollBy({top:delta,behavior:"instant"});
      }
      const bounds=body.getBoundingClientRect(),top=Math.max(0,bounds.top+body.clientTop),bottom=Math.min(innerHeight,bounds.top+body.clientTop+body.clientHeight);
      return {title:el.textContent,complete,visible:pieces().every(r=>r.top>=top-.5&&r.bottom<=bottom+.5&&row.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))),
        focused:row===document.activeElement,horizontal:body.scrollWidth<=body.clientWidth&&document.documentElement.scrollWidth<=innerWidth,
        short:rect.height<=2*parseFloat(getComputedStyle(el).lineHeight)&&pieces().length>0&&pieces().every(r=>r.bottom<=el.getBoundingClientRect().bottom+.5&&r.left>=rect.left-.5&&r.right<=rect.right+.5)};
    });
    assert.equal(seen.title,title);
    assert.ok((title==="Ordinary reference note"?seen.short:seen.complete)&&seen.visible&&seen.focused&&seen.horizontal,JSON.stringify(seen));
    assert.equal(await name.evaluate(el=>getComputedStyle(el).webkitLineClamp),"none");
    assert.equal(await row.locator(".ap-copy small").evaluate(el=>getComputedStyle(el).webkitLineClamp),"3");
  }
  assert.ok(calls.every(row=>["catalog","discover"].includes(row.action)),JSON.stringify(calls));
  assert.equal(calls.filter(row=>row.action==="discover").length,1);
});

for(const width of [320,1180])test("Find · contact a current contribution author and keep past contributors readable at "+width,async t=>{
  const {p,panel,directory,find,pick,button,calls,rows,shot}=await mount(t,width,width===320?640:800);
  rows.push({id:"former",kind:"person",title:"Former public contributor",description:"Published contributor",
    evidence:[{reference:"tool:former",title:"Older verified method",status:"checked",checks:2,uses:1,version:1}]});
  await directory();await find();
  await pick("Former public contributor").waitFor();
  assert.equal(await button("Message Former public contributor").count(),0);
  await shot("former-current");
  await pick("Former public contributor").press("Enter");
  await panel.getByText("This published contributor is not currently in the Team.",{exact:true}).waitFor();
  assert.equal(await button("Open profile").count(),0);
  assert.ok(await button("Published references").isVisible());
  await button("Back").click();
  for(const [title,key] of [["The first release","report:7"],["Starting a release","guide:5:2"]]){
    rows.find(row=>row.id===key).author="sam";
    await pick(title).press("Enter");await panel.getByText("Current text for "+key).waitFor();
    assert.equal(await button("Message Sam Ray").count(),0);
    await button("Back").click();
  }
  await pick("Release helper").press("Enter");
  await panel.getByText("Current text for tool:1").waitFor();
  const contact=button("Message Sam Ray");
  assert.ok(await contact.isVisible());
  assert.ok((await contact.boundingBox()).height>=44);
  await shot("published-contact");
  assert.ok(await button("Open in Knowledge").isVisible());
  // Recheck the selected source and the exact current person, not a name.
  const source=rows.find(row=>row.id==="tool:1"),before=calls.length;
  source.author="coordinator";
  await contact.press("Enter");
  await panel.getByText("This result changed or is no longer available.",{exact:true}).waitFor();
  assert.deepEqual(calls.slice(before),[{action:"knowledge",key:"tool:1"}]);
  assert.ok(!await p.isVisible("#detail"));
  source.author="sam";
  const start=calls.length;
  await contact.press("Enter");await p.waitForSelector("#messages article");
  assert.equal(await p.innerText("#person"),"Sam Ray");
  assert.deepEqual(calls.slice(start).filter(x=>["knowledge","discover"].includes(x.action)),[
    {action:"knowledge",key:"tool:1"},{action:"discover",query:"sam",kinds:["person"],cursor:0}]);
  assert.ok(!calls.some(c=>["call","share","vote","respond","describe","resolve"].includes(c.action)));
});

for(const width of [320,1180])test("Find · author contact preserves another exact chat draft and refuses stale identity at "+width,async t=>{
  const {p,panel,find,pick,button,calls,rows,state}=await mount(t,width,width===320?760:856);
  await p.locator('#root [data-member="coordinator"]').click();
  const draft=p.locator("#draft");await draft.fill("Keep this private coordinator draft.");
  await p.locator("#send .apps-add").click();await p.locator(".apps-browse").click();
  await find();await pick("Release helper").press("Enter");await panel.getByText("Current text for tool:1").waitFor();
  const contact=button("Message Sam Ray");
  const person=rows.find(r=>r.id==="sam"),oldName=person.title;
  person.title="Renamed current record";
  await contact.press("Enter");await panel.getByText("This result changed or is no longer available.",{exact:true}).waitFor();
  assert.equal(await p.innerText("#person"),"Aster");assert.equal(await draft.inputValue(),"Keep this private coordinator draft.");
  person.title=oldName;
  await contact.press("Enter");await p.locator("#person:has-text('Sam Ray')").waitFor();
  assert.equal(await draft.inputValue(),"");
  await p.locator("#close").click();
  await panel.getByText("Current text for tool:1").waitFor();
  await button("Close Apps").click();
  await p.locator('#root [data-member="coordinator"]').click();
  await p.waitForFunction(()=>document.querySelector("#draft").value==="Keep this private coordinator draft.");
  assert.doesNotMatch(JSON.stringify(calls),/private coordinator draft/);
  assert.ok(!calls.some(c=>["call","share","vote","respond","describe","resolve"].includes(c.action)));
});

for(const width of [320,1180])test("Find · passive roster withdrawal removes only the stale contact action at "+width,async t=>{
  const {p,panel,directory,find,pick,button,calls,state}=await mount(t,width,width===320?640:800,false,true);
  await directory();await find();await pick("Release helper").press("Enter");
  await panel.getByText("Current text for tool:1").waitFor();
  const contact=button("Message Sam Ray");await contact.focus();
  const before=calls.filter(c=>c.action==="knowledge"||c.action==="discover").length;
  state.members.splice(state.members.findIndex(m=>m.id==="sam"),1);
  await p.clock.fastForward(16000);
  await panel.getByText("This contact changed. Refresh results.",{exact:true}).waitFor();
  assert.ok(!await contact.isVisible());
  assert.ok(await panel.getByText("This contact changed. Refresh results.",{exact:true}).evaluate(el=>el===document.activeElement));
  assert.ok(await button("Open in Knowledge").isVisible());
  assert.equal(calls.filter(c=>c.action==="knowledge"||c.action==="discover").length,before);
  assert.ok(!await p.isVisible("#detail"));
  assert.ok(!calls.some(c=>["call","share","vote","respond","describe","resolve"].includes(c.action)));
});

for(const [width,height] of [[320,340],[568,300],[320,240]])test("Find · enlarged short author contact keeps owned pending and error readable at "+width+"x"+height,async t=>{
  const {p,panel,directory,find,pick,button,state,calls}=await mount(t,width,height);
  await p.addStyleTag({content:".ap-panel .ap-hint{font-size:26px!important}.ap-panel .ap-reading{font-size:30px!important}.ap-panel .ap-btn{font-size:28px!important}"});
  await directory();await find();await pick("Release helper").press("Enter");
  await panel.getByText("Current text for tool:1").waitFor();
  const contact=button("Message Sam Ray"),pane=panel.locator(".ap-scroll");
  await contact.focus();await contact.evaluate(e=>{const b=e.closest(".ap-scroll");b.scrollTop+=e.getBoundingClientRect().bottom-b.getBoundingClientRect().bottom+2;});
  const placement=el=>el.evaluate(async e=>(await import("/ui.js")).elementPlacement(e));
  assert.ok((await placement(contact)).full);
  let begin,resolve;
  const held=new Promise(r=>begin=r);
  state.hook=d=>d.action==="discover"&&d.query==="sam"?new Promise(r=>{resolve=r;begin();}):null;
  try{
    await contact.press("Enter");await held;
    const info=panel.getByRole("status").filter({hasText:"Opening…"});
    await info.waitFor();
    assert.ok((await placement(info)).full,JSON.stringify(await placement(info)));
    resolve({syntheticReadFailure:true});
    const error=panel.getByText("Couldn’t load this right now. Check your connection and try again.",{exact:true});
    await error.waitFor();
    const geo=await error.evaluate(e=>{const b=e.closest(".ap-scroll").getBoundingClientRect(),r=e.getBoundingClientRect();return {height:r.height,available:b.height,visible:Math.min(b.bottom,r.bottom)-Math.max(b.top,r.top)};});
    assert.ok(geo.visible>=Math.min(geo.height,geo.available)-1,JSON.stringify(geo));
  }finally{resolve?.({syntheticReadFailure:true});}
  assert.equal(calls.filter(d=>d.action==="discover"&&d.query==="sam").length,1);
  assert.ok(await contact.isEnabled());
  assert.ok(!await p.isVisible("#detail"));
});

for(const [width,height] of [[320,240],[568,300],[1180,340]])test("Find · enlarged reading actions share reachable space at "+width+"x"+height,async t=>{
  const {p,panel,directory,find,pick,button,calls}=await mount(t,width,height);
  await p.addStyleTag({content:".ap-panel .ap-reading{font-size:30px!important}.ap-panel .ap-btn{font-size:28px!important;font-family:monospace!important;letter-spacing:.12em!important}"});
  await directory();await find();await pick("Release helper").press("Enter");
  await panel.getByText("Current text for tool:1").waitFor();
  const contact=button("Message Sam Ray"),open=button("Open in Knowledge");
  const placement=el=>el.evaluate(async e=>(await import("/ui.js")).elementPlacement(e));
  await contact.focus();
  await contact.evaluate(e=>{const b=e.closest(".ap-scroll");b.scrollTop+=e.getBoundingClientRect().bottom-b.getBoundingClientRect().bottom+2;});
  const geometry=await contact.evaluate(e=>{
    const pane=e.closest(".ap-scroll"),bar=e.closest(".ap-panel").querySelector(".ap-bar");
    const range=document.createRange();range.selectNodeContents(e);
    return {wrapped:range.getClientRects().length>1,flow:bar.parentElement===pane,
      contact:e.getBoundingClientRect().height,pane:pane.clientHeight,footer:bar.clientHeight};
  });
  assert.ok((await placement(contact)).full,JSON.stringify(geometry));
  if(width===320)assert.ok(geometry.wrapped&&geometry.flow,JSON.stringify(geometry));
  else assert.ok(!geometry.flow,JSON.stringify(geometry));
  const before=calls.length;
  await p.keyboard.press("Tab");
  assert.ok(await open.evaluate(e=>e===document.activeElement));
  assert.ok((await placement(open)).full,JSON.stringify(await placement(open)));
  await p.keyboard.press("Shift+Tab");
  assert.ok(await contact.evaluate(e=>e===document.activeElement));
  assert.ok((await placement(contact)).full,JSON.stringify(await placement(contact)));
  assert.equal(calls.length,before);
  assert.ok(!await p.isVisible("#detail"));
});

test("Find · enlarged reading footer without an author fits at 320x180",async t=>{
  const {p,panel,directory,find,pick,button,calls}=await mount(t,320,180);
  await p.addStyleTag({content:".ap-panel .ap-reading{font-size:30px!important}.ap-panel .ap-btn{font-size:28px!important;font-family:monospace!important;letter-spacing:.12em!important}"});
  await directory();await find();await pick("Starting a release").press("Enter");
  await panel.getByText("Current text for guide:5:2").waitFor();
  const open=button("Open in Knowledge"),before=calls.length;
  const reader=panel.getByRole("region",{name:"Starting a release",exact:true}),close=button("Close Apps");
  await close.focus();assert.ok(await close.evaluate(e=>e===document.activeElement));
  // The overflowing guide is a keyboard stop from both Close and the footer.
  for(const key of ["Tab","Shift+Tab"]){
    await p.keyboard.press(key);
    const pane=await reader.evaluate(e=>{
      const r=e.getBoundingClientRect();
      return {focused:e===document.activeElement,tab:e.getAttribute("tabindex"),height:e.clientHeight,scroll:e.scrollHeight,
        hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
    });
    console.log("FIND_READING_READER",JSON.stringify({key,...pane}));
    assert.ok(pane.focused&&pane.tab==="0"&&pane.height>0&&pane.scroll>pane.height&&pane.hit,JSON.stringify(pane));
    await p.keyboard.press("Tab");
    assert.ok(await open.evaluate(e=>e===document.activeElement));
    const geometry=await open.evaluate(async e=>{
      const {elementPlacement}=await import("/ui.js"),bar=e.closest(".ap-bar"),pane=e.closest(".ap-scroll");
      return {full:elementPlacement(e)?.full,flow:!!pane&&bar.parentElement===pane,height:e.getBoundingClientRect().height,footer:bar.clientHeight};
    });
    console.log("FIND_READING_FOOTER",JSON.stringify(geometry));
    assert.ok(geometry.full&&geometry.flow,JSON.stringify(geometry));
  }
  assert.equal(calls.length,before);
});

for(const mode of ["contact","footer","scroll","newer","latched"])test("Find · enlarged reading actions preserve reader on rotation "+mode,async t=>{
  const latched=mode==="latched";
  const {p,panel,directory,find,pick,button,calls}=await mount(t,latched?320:1180,latched?240:340);
  await p.addStyleTag({content:".ap-panel .ap-reading{font-size:30px!important;"+(mode==="scroll"?"min-height:400px":"")+"}.ap-panel .ap-btn{font-size:28px!important;font-family:monospace!important;letter-spacing:.12em!important}"});
  await directory();await find();await pick("Release helper").press("Enter");
  await panel.getByText("Current text for tool:1").waitFor();
  const contact=button("Message Sam Ray"),open=button("Open in Knowledge"),pane=panel.locator(".ap-scroll");
  const sample=()=>panel.evaluate(async p=>{
    const {elementPlacement}=await import("/ui.js"),b=p.querySelector(".ap-scroll"),bar=p.querySelector(".ap-bar"),focus=document.activeElement;
    return {active:focus.textContent.trim()||focus.getAttribute("aria-label"),full:elementPlacement(focus)?.full,flow:bar.parentElement===b,scroll:b.scrollTop,
      height:focus.getBoundingClientRect().height,top:focus.getBoundingClientRect().top,bottom:focus.getBoundingClientRect().bottom};
  });
  await contact.focus();await contact.evaluate(e=>e.scrollIntoView({block:"nearest",behavior:"instant"}));
  const first=await sample();assert.ok(first.full,JSON.stringify(first));
  if(mode==="footer")await p.keyboard.press("Tab");
  if(mode==="newer")await button("Back").focus();
  if(mode==="scroll"){
    assert.ok(first.scroll>0);
    const b=await pane.boundingBox();await p.mouse.move(b.x+b.width/2,b.y+b.height/2);await p.mouse.wheel(0,-10000);
    await p.waitForFunction(()=>document.querySelector(".ap-scroll").scrollTop===0);
    await p.waitForTimeout(100);
  }
  const before=await sample(),requests=calls.length;
  await p.setViewportSize(latched?{width:1180,height:340}:{width:320,height:240});
  await p.waitForTimeout(160);const rotated=await sample();
  if(mode==="footer")await p.keyboard.press("Shift+Tab");
  else if(mode==="contact"||latched)await p.keyboard.press("Tab");
  await p.waitForTimeout(160);const next=await sample();
  console.log("FIND_READING_ROTATE",JSON.stringify({mode,first,before,rotated,next}));
  if(mode==="footer")assert.ok(rotated.full&&next.active==="Message Sam Ray"&&next.full&&next.flow,JSON.stringify(next));
  else if(mode==="newer")assert.ok(await button("Back").evaluate(e=>e===document.activeElement));
  else if(mode==="scroll")assert.ok(next.active==="Message Sam Ray"&&!next.full&&next.scroll===0,JSON.stringify(next));
  else assert.ok(rotated.full&&next.active==="Open in Knowledge"&&next.full&&next.flow,JSON.stringify({rotated,next}));
  assert.equal(calls.length,requests);assert.ok(!await p.isVisible("#detail"));
});

for(const width of [320,1180])for(const move of ["scroll","focus"])test("Find · late author contact error honors deliberate "+move+" at "+width,async t=>{
  const {p,panel,directory,find,pick,button,state,calls}=await mount(t,width,340);
  await p.addStyleTag({content:".ap-panel .ap-reading{font-size:30px!important;min-height:400px}"});
  await directory();await find();await pick("Release helper").press("Enter");
  await panel.getByText("Current text for tool:1").waitFor();
  const contact=button("Message Sam Ray"),pane=panel.locator(".ap-scroll");
  await contact.focus();await contact.evaluate(e=>e.scrollIntoView({block:"center",behavior:"instant"}));
  let begin,resolve;
  const held=new Promise(r=>begin=r);
  state.hook=d=>d.action==="discover"&&d.query==="sam"?new Promise(r=>{resolve=r;begin();}):null;
  try{
    await contact.press("Enter");await held;
    if(move==="scroll"){
      const b=await pane.boundingBox();
      await p.mouse.move(b.x+b.width/2,b.y+b.height/2);await p.mouse.wheel(0,-10000);
      await p.waitForFunction(()=>document.querySelector(".ap-scroll").scrollTop===0);
    }else await button("Back").focus();
    const before=await pane.evaluate(e=>e.scrollTop);
    resolve({syntheticReadFailure:true});
    const error=panel.getByText("Couldn’t load this right now. Check your connection and try again.",{exact:true});
    await error.waitFor();
    assert.equal(await pane.evaluate(e=>e.scrollTop),before);
    if(move==="focus")assert.ok(await button("Back").evaluate(e=>e===document.activeElement));
    else assert.ok(await error.evaluate(e=>e===document.activeElement));
  }finally{resolve?.({syntheticReadFailure:true});}
  assert.equal(calls.filter(d=>d.action==="discover"&&d.query==="sam").length,1);
  assert.ok(!await p.isVisible("#detail"));
});

for(const width of [320,1180])test("Find passive author references · note-only author and empty category labels at "+width,async t=>{
  const {p,panel,directory,find,pick,button,rows,calls}=await mount(t,width);
  const person=rows.find(row=>row.kind==="person");
  person.evidence=[];
  for(const row of rows)if(row.kind==="method"||row.kind==="tool")row.author="lin";
  rows.find(row=>row.kind==="note").author="sam";
  await directory();await find();await pick("Sam Ray").click();
  await panel.getByText("Sam Ray",{exact:true}).waitFor();
  assert.equal(await button("Published references").count(),1);
  assert.equal(await p.locator("#profile-methods").textContent(),"Published references");
  await button("Published references").click();await pick("Release timing").waitFor();
  assert.equal(await panel.getByLabel("Search published references",{exact:true}).count(),1);
  assert.equal(await panel.locator(".ap-row").count(),1);
  assert.match(await pick("Release timing").innerText(),/Note/);
  const filter=panel.getByLabel("Filter results");
  await filter.selectOption("knowledge");await pick("Release timing").waitFor();
  await filter.selectOption("tools");
  await panel.getByText("No published references found.",{exact:true}).waitFor();
  assert.equal(await panel.locator(".ap-row").count(),0);
  assert.deepEqual(calls.filter(d=>d.author).map(d=>d.kinds),[["method","tool","note"],["method","note"],["tool"]]);
  assert.ok(calls.every(d=>["catalog","discover"].includes(d.action)));
});

for(const height of [340,240])for(const mode of ["owned","offscreen","newer"])test("Independent passive roster status · enlarged short reader "+mode+" at 320x"+height,async t=>{
  const width=320;
  const {p,panel,directory,find,pick,button,calls,state}=await mount(t,width,height,false,true);
  await p.addStyleTag({content:".ap-panel .ap-hint{font-size:26px!important}.ap-panel .ap-reading{font-size:30px!important}.ap-panel .ap-btn{font-size:28px!important}"});
  // Supply ordinary reading paragraphs in the offscreen scenario. Its
  // contact must actually be below the pane at scrollTop zero, even when
  // the native browser fits the short default reference in one viewport.
  if(mode==="offscreen")state.knowledgeDetails={"tool:1":{body:[
    "Current text for tool:1",
    "Read the release checklist and compare the written examples with the reference inventory.",
    "Record the observed difference in your own notes. Keep the earlier reference beside the new explanation.",
    "Review the examples in order, then use the summary to check your understanding."
  ].join("\n\n")}};
  await directory();await find();await pick("Release helper").press("Enter");
  await panel.getByText("Current text for tool:1").waitFor();
  const contact=button("Message Sam Ray"),pane=panel.locator(".ap-scroll");
  await contact.focus();await contact.evaluate(e=>{
    const b=e.closest(".ap-scroll");
    b.scrollTop+=e.getBoundingClientRect().bottom-b.getBoundingClientRect().bottom+2;
  });
  const placement=el=>el.evaluate(async e=>(await import("/ui.js")).elementPlacement(e));
  const old=await placement(contact);
  assert.ok(old.full&&await contact.evaluate(e=>e===document.activeElement),JSON.stringify(old));
  if(mode==="offscreen"){
    await pane.evaluate(e=>e.scrollTop=0);
    const offscreen=await placement(contact);
    assert.ok(!offscreen.full&&!offscreen.visible&&await contact.evaluate(e=>e===document.activeElement),JSON.stringify(offscreen));
  }else if(mode==="newer"){
    await button("Back").focus();
    assert.ok(await button("Back").evaluate(e=>e===document.activeElement));
  }
  const scroll=await pane.evaluate(e=>e.scrollTop);
  const prior=calls.filter(c=>c.action==="knowledge"||c.action==="discover").length;
  state.members.splice(state.members.findIndex(m=>m.id==="sam"),1);
  await p.clock.fastForward(16000);
  const status=panel.getByText("This contact changed. Refresh results.",{exact:true});
  await status.waitFor();
  assert.ok(!await contact.isVisible());
  const result=await status.evaluate(el=>{
    const pane=el.closest(".ap-scroll"),b=pane.getBoundingClientRect(),r=el.getBoundingClientRect(),top=b.top+pane.clientTop,bottom=top+pane.clientHeight;
    const range=document.createRange();const text=el.firstChild;range.setStart(text,text.length-1);range.setEnd(text,text.length);
    const glyph=range.getBoundingClientRect();
    return {focus:el===document.activeElement,scroll:pane.scrollTop,top:r.top,bottom:r.bottom,paneTop:top,paneBottom:bottom,
      lastGlyph:{top:glyph.top,bottom:glyph.bottom,hit:el.contains(document.elementFromPoint(glyph.x+glyph.width/2,glyph.y+glyph.height/2))}};
  });
  if(mode==="owned"){
    assert.ok(result.focus&&result.bottom<=result.paneBottom&&result.lastGlyph.bottom<=result.paneBottom&&result.lastGlyph.hit,JSON.stringify({old,scroll,result}));
  }else{
    assert.ok(mode==="offscreen"?result.focus:await button("Back").evaluate(e=>e===document.activeElement));
    assert.ok(Math.abs(result.scroll-scroll)<=1,JSON.stringify({old,scroll,result}));
  }
  assert.equal(calls.filter(c=>c.action==="knowledge"||c.action==="discover").length,prior);
  assert.ok(!await p.isVisible("#detail"));
  assert.ok(calls.every(c=>["catalog","knowledge","discover"].includes(c.action)),JSON.stringify(calls));
});

for(const [width,height] of [[320,340],[320,240],[1180,300]])for(const mode of ["owned","reader scroll","clipped","newer focus",...(width===320?["small wheel","refocus","untrusted","ctrl-end","ctrl-end boundary","meta-end"]:[])])test("Independent passive contact withdrawal at "+width+"x"+height+" "+mode,async t=>{
 const {p,panel,directory,find,pick,button,state,calls}=await mount(t,width,height,false,true);
 await p.addStyleTag({content:".ap-panel .ap-hint{font-size:26px!important}.ap-panel .ap-reading{font-size:30px!important;min-height:360px}.ap-panel .ap-btn{font-size:28px!important}"});
 await directory();await find();await pick("Release helper").press("Enter");
 await panel.getByText("Current text for tool:1").waitFor();
 const contact=button("Message Sam Ray"),pane=panel.locator(".ap-scroll");
 const small=["small wheel","refocus","untrusted"].includes(mode);
 await contact.focus();await contact.evaluate((e,gap)=>{const b=e.closest(".ap-scroll");b.scrollTop+=e.getBoundingClientRect().bottom-b.getBoundingClientRect().bottom+gap;},small?10:2);
 await p.waitForTimeout(100);
 const placement=el=>el.evaluate(async e=>(await import("/ui.js")).elementPlacement(e));
 assert.ok((await placement(contact)).full,JSON.stringify(await placement(contact)));
 if(mode==="reader scroll"||mode==="clipped"){
   const scroll=await pane.evaluate(e=>e.scrollTop),b=await pane.boundingBox();
   await p.mouse.move(b.x+b.width/2,b.y+b.height/2);await p.mouse.wheel(0,mode==="clipped"?-24:-10000);
   await p.waitForFunction(scroll=>document.querySelector(".ap-scroll").scrollTop<scroll,scroll);
   await p.waitForTimeout(350);const reader=await placement(contact);
   assert.equal(reader.full,false);
   assert.equal(reader.visible,mode==="clipped");
 }
 const newer=button("Open in Knowledge");
 if(small){
   const from=await pane.evaluate(e=>e.scrollTop),b=await pane.boundingBox();
   if(mode==="untrusted")await pane.evaluate(e=>{e.dispatchEvent(new WheelEvent("wheel",{deltaY:-8,bubbles:true}));e.scrollTop-=8;});
   else{await p.mouse.move(b.x+b.width/2,b.y+b.height/2);await p.mouse.wheel(0,-8);}
   await p.waitForFunction(from=>document.querySelector(".ap-scroll").scrollTop<from,from);
   await p.waitForTimeout(350);
   assert.ok((await placement(contact)).full,JSON.stringify(await placement(contact)));
   if(mode==="refocus"){await newer.evaluate(e=>e.focus({preventScroll:true}));await contact.evaluate(e=>e.focus({preventScroll:true}));}
 }
 let keyMotion=false;
 if(["ctrl-end","ctrl-end boundary","meta-end"].includes(mode)){
   if(mode==="ctrl-end boundary"){await pane.evaluate(e=>e.scrollTop=e.scrollHeight);await p.waitForTimeout(100);}
   const start=await pane.evaluate(e=>e.scrollTop);
   await p.keyboard.press(mode==="meta-end"?"Meta+End":"Control+End");
   await p.waitForTimeout(350);
   const end=await pane.evaluate(e=>e.scrollTop);
   assert.ok((await placement(contact)).full,JSON.stringify(await placement(contact)));
   keyMotion=end!==start;
   if(mode==="ctrl-end"&&process.platform==="linux")assert.ok(keyMotion,"Native Linux Control+End must actually move the pane");
   if(mode==="ctrl-end boundary")assert.equal(keyMotion,false,"A boundary key does not move the pane");
   if(process.env.STUDIO_TEST_GEOMETRY)console.log("PASSIVE_KEY",JSON.stringify({width,height,mode,start,end,keyMotion}));
 }
 if(mode==="newer focus")await newer.focus();
 const oldScroll=await pane.evaluate(e=>e.scrollTop);
 const before=calls.filter(c=>["knowledge","discover"].includes(c.action)).length;
 state.members.splice(state.members.findIndex(m=>m.id==="sam"),1);await p.clock.fastForward(16000);
 const notice=panel.getByText("This contact changed. Refresh results.",{exact:true});
 await notice.waitFor();assert.ok(!await contact.isVisible());assert.equal(calls.filter(c=>["knowledge","discover"].includes(c.action)).length,before);
 const geo=await notice.evaluate(e=>{const b=e.closest(".ap-scroll").getBoundingClientRect(),r=e.getBoundingClientRect(),range=document.createRange();range.setStart(e.firstChild,e.firstChild.length-1);range.setEnd(e.firstChild,e.firstChild.length);const last=range.getBoundingClientRect();return {height:r.height,available:b.height,visible:Math.min(b.bottom,r.bottom)-Math.max(b.top,r.top),last:last.bottom,bottom:b.bottom,hit:e.contains(document.elementFromPoint((last.left+last.right)/2,(last.top+last.bottom)/2)),focus:e===document.activeElement};});
 if(process.env.STUDIO_TEST_GEOMETRY)console.log("PASSIVE_CONTACT",JSON.stringify({width,height,mode,geo,oldScroll,newScroll:await pane.evaluate(e=>e.scrollTop)}));
 if(["owned","refocus","untrusted","ctrl-end boundary"].includes(mode)||["ctrl-end","meta-end"].includes(mode)&&!keyMotion){assert.ok(geo.focus&&geo.hit&&geo.visible>=Math.min(geo.height,geo.available)-1,JSON.stringify(geo));}
 if(["reader scroll","clipped","small wheel"].includes(mode)||keyMotion){assert.ok(geo.focus);assert.equal(await pane.evaluate(e=>e.scrollTop),oldScroll);}
 if(mode==="newer focus")assert.ok(await newer.evaluate(e=>e===document.activeElement));
 assert.ok(!await p.isVisible("#detail"));assert.ok(!calls.some(c=>["call","share","vote","respond","describe","resolve"].includes(c.action)));
});

for(const width of [320,1180])for(const kind of ["app","operation"])test("Native Find · one explicit Open returns to the same result "+kind+" at "+width,async t=>{
  const {p,panel,directory,find,pick,state,rows,calls,button,search,shot}=await mount(t,width,856);
  state.app.native=true;
  state.tool.effect="read";
  for(const r of rows.filter(x=>["app","operation"].includes(x.kind))){r.native=true;if(r.kind==="operation")r.version="v1";}
  await directory();await find();
  const title=kind==="app"?state.app.name:state.tool.name,target=pick(title);
  await target.waitFor();
  assert.match(await target.innerText(),new RegExp("Open "+kind));
  assert.ok(!calls.some(d=>["resolve","describe","tools","call"].includes(d.action)));
  await target.focus();await target.press("Enter");
  if(kind==="app")await panel.getByLabel("Find an operation").waitFor();
  else await panel.getByLabel("Project").waitFor();
  assert.match(await panel.innerText(),new RegExp(state.app.name));
  assert.ok(!calls.some(d=>d.action==="call"));
  assert.equal(calls.filter(d=>d.action==="resolve").length,kind==="operation"?1:0);
  await shot("native-"+kind);
  await button("Back").click();await target.waitFor();
  assert.equal(await search.inputValue(),"release");
  assert.ok(await target.evaluate(e=>document.activeElement===e));
});

for(const width of [320,1180])for(const mode of ["native changes","withdrawn","delayed Back"])test("Native Find · exact Open respects current authority and Back "+mode+" at "+width,async t=>{
  const {p,panel,directory,find,pick,state,rows,calls,button,search}=await mount(t,width,568);
  const hit=rows.find(r=>r.kind==="operation");hit.native=true;hit.version="v1";
  state.app.native=true;
  await directory();await find();const target=pick(hit.title);await target.waitFor();
  if(mode==="native changes")hit.native=false;
  if(mode==="withdrawn")rows.splice(rows.indexOf(hit),1);
  let settle;
  if(mode==="delayed Back")state.hook=d=>d.action==="resolve"?new Promise(resolve=>{
    settle=()=>resolve({app:state.app,item:state.tool});
  }):null;
  await target.focus();await target.press("Enter");
  if(mode==="delayed Back"){
    await p.waitForFunction(()=>document.querySelector(".apps-host .ap-heading")?.textContent==="Read:Dates");
    for(let i=0;!settle&&i<40;i++)await p.waitForTimeout(25);
    assert.ok(settle);
    await button("Back").click();await target.waitFor();
    await search.fill("new question");await search.focus();
    settle();await p.waitForTimeout(150);
    assert.equal(await search.inputValue(),"new question");
    assert.ok(await search.evaluate(e=>document.activeElement===e));
    assert.equal(calls.filter(d=>d.action==="resolve").length,1);
  }else{
    await panel.getByText(/changed or is no longer available/).waitFor();
    assert.equal(calls.filter(d=>d.action==="resolve").length,0);
    await button("Back to results").click();await search.waitFor();
    assert.equal(await search.inputValue(),"release");
  }
  assert.equal(await panel.getByLabel("Project").count(),0);
  assert.ok(!calls.some(d=>["call","describe","tools"].includes(d.action)));
});
for(const width of [320,1180])for(const mode of ["native app Close","native operation Close","native operation Back","native operation expand","native ordinary","native pointer","native retry Close","remote operation Close","remote ordinary status","remote deliberate status","native copy"])test("Native Open ownership · "+mode+" at "+width,async t=>{
 const {p,panel,directory,find,pick,state,rows,calls,button,search}=await mount(t,width,340);
 const operation=rows.find(r=>r.kind==="operation"),app=rows.find(r=>r.kind==="app"),remote=mode.startsWith("remote"),isApp=mode==="native app Close";
 state.app.native=operation.native=app.native=!remote;
 state.tool.effect="read";operation.version="v1";
 await directory();await find();
 const target=pick(isApp?app.title:operation.title);await target.waitFor();
 let entered,release,fail=mode==="native retry Close";
 const started=new Promise(resolve=>entered=resolve);
 state.hook=d=>{
  if(isApp?d.action==="catalog"&&d.query===app.id:d.action==="resolve"){
   if(fail){fail=false;return {syntheticReadFailure:true};}
   return new Promise(resolve=>{
    release=()=>resolve(["remote ordinary status","remote deliberate status"].includes(mode)?{syntheticReadFailure:true}:isApp?{items:[state.app],next:null,pins:[],discover:true}:{app:state.app,item:state.tool});
    entered();
   });
  }
  return null;
 };
 t.after(()=>release?.());
 if(mode==="native pointer"){if(width===320)await target.tap();else await target.click();}
 else await target.press("Enter");
 if(remote)await button("Open operation").press("Enter");
 if(mode==="native retry Close"){const retry=button("Try again");await retry.waitFor();await retry.press("Enter");}
 await started;
 const pendingActive=await p.evaluate(()=>({label:document.activeElement.getAttribute("aria-label")||document.activeElement.textContent,tag:document.activeElement.tagName}));
 const status=panel.locator(".ap-bar [role=status]");
 let expected;
 if(mode.endsWith("Close")){expected=button("Close Apps");await expected.focus();}
 else if(mode.endsWith("Back")){expected=button("Back");await expected.focus();}
 else if(mode.endsWith("expand")){await button("Expand app").press("Enter");expected=button("Return to panel");await expected.focus();}
 else if(mode==="remote deliberate status"){
  assert.ok(await status.evaluate(el=>el===document.activeElement));
  await button("Close Apps").focus();await status.focus();expected=status;
 }else if(mode==="remote ordinary status"){assert.ok(await status.evaluate(el=>el===document.activeElement));expected=status;
 }else if(mode==="native copy"){
  // A reader can deliberately leave the heading without choosing another action.
  await panel.locator(".ap-content .ap-hint").first().click();
  assert.ok(await panel.evaluate(el=>el===document.activeElement));
 }else expected=panel.locator(".ap-heading");
 if(expected)assert.ok(await expected.evaluate(el=>el===document.activeElement));
 release();
 if(["remote ordinary status","remote deliberate status"].includes(mode)){await status.getByText(/Couldn’t load this right now/).waitFor();if(mode==="remote ordinary status")expected=button("Open operation");}
 else if(isApp)await panel.getByLabel("Find an operation").waitFor();
 else await panel.getByLabel("Project").waitFor();
 const actual=await p.evaluate(()=>({label:document.activeElement.getAttribute("aria-label")||document.activeElement.textContent,tag:document.activeElement.tagName}));
 if(mode==="native copy")assert.ok(await panel.evaluate(el=>el===document.activeElement),JSON.stringify(actual));
 else assert.ok(await expected.evaluate(el=>el===document.activeElement),JSON.stringify({mode,pendingActive,actual}));
 if(mode.endsWith("Close")||mode.endsWith("Back")||mode.endsWith("expand")){
  const geometry=await expected.evaluate(el=>{const r=el.getBoundingClientRect(),b=el.closest(".apps-host").getBoundingClientRect();return {
   width:r.width,height:r.height,full:r.left>=Math.max(0,b.left)-.5&&r.right<=Math.min(innerWidth,b.right)+.5&&r.top>=Math.max(0,b.top)-.5&&r.bottom<=Math.min(innerHeight,b.bottom)+.5,
   hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
  assert.ok(geometry.width>=44&&geometry.height>=44&&geometry.full&&geometry.hit,JSON.stringify(geometry));
 }
 assert.deepEqual(calls.filter(d=>["call","preferences","share","vote","respond","describe"].includes(d.action)),[]);
 assert.equal(calls.filter(d=>isApp?d.action==="catalog"&&d.query===app.id:d.action==="resolve").length,mode==="native retry Close"?2:1);
 if(mode.endsWith("Close")){await p.keyboard.press("Enter");await panel.waitFor({state:"hidden"});}
 else if(mode.endsWith("Back")){await p.keyboard.press("Enter");await target.waitFor();assert.equal(await search.inputValue(),"release");assert.ok(await target.evaluate(el=>el===document.activeElement));}
 else if(mode.endsWith("expand")){assert.ok(await panel.evaluate(el=>el.classList.contains("apps-expanded")));await p.keyboard.press("Enter");await button("Expand app").waitFor();}
});

test("Native Open ownership · newer exact docked chat draft is not followed",async t=>{
 const {p,panel,find,pick,state,rows,calls}=await mount(t,1320,856);
 const operation=rows.find(r=>r.kind==="operation");operation.native=state.app.native=true;operation.version="v1";state.tool.effect="read";
 await p.locator('#branches [data-member="sam"]').click();await p.locator("#send .apps-add").click();await p.locator(".apps-browse").click();
 await find();const target=pick(operation.title);await target.waitFor();
 let release,entered;const held=new Promise(r=>entered=r);
 state.hook=d=>d.action==="resolve"?new Promise(r=>{release=()=>r({app:state.app,item:state.tool});entered();}):null;t.after(()=>release?.());
 await target.press("Enter");await held;
 const draft=p.locator("#draft");await draft.fill("Keep the newer private message.");await draft.focus();
 release();await panel.getByLabel("Project").waitFor();assert.ok(await draft.evaluate(el=>el===document.activeElement));
 await p.keyboard.type(" Still here.");assert.equal(await draft.inputValue(),"Keep the newer private message. Still here.");
 assert.equal(calls.filter(d=>d.action==="resolve").length,1);assert.ok(!calls.some(d=>["call","describe","preferences"].includes(d.action)));
});

for(const width of [320,1180])for(const cancel of ["Close Apps","Back"])test("Native Open ownership · late resolver cannot revisit a deliberate "+cancel+" at "+width,async t=>{
 const {p,panel,directory,find,pick,state,rows,calls,button,search}=await mount(t,width,340);
 const operation=rows.find(r=>r.kind==="operation");operation.native=state.app.native=true;operation.version="v1";state.tool.effect="read";
 await directory();await find();const target=pick(operation.title);await target.waitFor();
 let release,entered;const started=new Promise(r=>entered=r);
 state.hook=d=>d.action==="resolve"?new Promise(r=>{release=()=>r({app:state.app,item:state.tool});entered();}):null;
 t.after(()=>release?.());
 await target.press("Enter");await started;await button(cancel).press("Enter");
 if(cancel==="Back"){await target.waitFor();await search.fill("A newer search");await search.focus();}
 else await panel.waitFor({state:"hidden"});
 const settled=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON().action==="resolve");
 release();await settled;await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
 if(cancel==="Back"){assert.equal(await search.inputValue(),"A newer search");assert.ok(await search.evaluate(el=>el===document.activeElement));}
 else assert.ok(await panel.isHidden());
 assert.equal(await panel.getByLabel("Project").count(),0);assert.equal(calls.filter(d=>d.action==="resolve").length,1);
 assert.ok(!calls.some(d=>["call","describe","preferences"].includes(d.action)));
});

for(const width of [320,1180])for(const mode of ["Close","Back","Expand","owned title","copy","denied","remote Close","remote status"])test("Native Open passive authorization · "+mode+" at "+width,async t=>{
 const {p,panel,directory,find,pick,state,rows,calls,button,search}=await mount(t,width,340,false,true);
 const op=rows.find(r=>r.kind==="operation"),remote=mode.startsWith("remote");
 op.native=state.app.native=!remote;op.version="v1";state.tool.effect="read";
 await directory();await find();const target=pick(op.title);await target.waitFor();
 const releases=[];state.hook=d=>d.action==="resolve"?new Promise(resolve=>releases.push(()=>resolve({app:state.app,item:state.tool}))):null;
 t.after(()=>releases.forEach(resolve=>resolve()));
 await target.press("Enter");if(remote)await button("Open operation").press("Enter");
 for(let i=0;releases.length<1&&i<40;i++)await p.waitForTimeout(25);assert.equal(releases.length,1);
 const title=panel.locator(".ap-heading"),status=panel.locator(".ap-bar [role=status]");
 let expected=button("Close Apps");
 if(mode==="Back")expected=button("Back");
 if(mode==="Expand"){await button("Expand app").press("Enter");expected=button("Return to panel");}
 if(mode==="owned title")expected=title;
 if(mode==="copy"){await panel.locator(".ap-content .ap-hint").first().click();expected=panel;}
 else if(mode==="remote status"){assert.ok(await status.evaluate(el=>el===document.activeElement));await button("Close Apps").focus();await status.focus();expected=status;}
 else await expected.focus();
 assert.ok(await expected.evaluate(el=>el===document.activeElement));
 const oldOpen=remote?await button("Open operation").elementHandle():null;
 if(mode==="denied")op.version="v2";
 state.appRevision++;await p.clock.fastForward(16000);
 if(mode==="denied")await button("Back to results").waitFor();
 else if(remote){
  await p.waitForFunction(el=>!el.isConnected,oldOpen);
  await p.waitForFunction(()=>[...document.querySelectorAll(".ap-bar button")].some(b=>b.textContent==="Open operation"&&!b.disabled));
 }
 else {for(let i=0;releases.length<2&&i<40;i++)await p.waitForTimeout(25);assert.equal(releases.length,2);}
 if(mode==="remote status")expected=title; // the retired loading status no longer has a current action
 assert.ok(await expected.evaluate(el=>el===document.activeElement));
 const oldDone=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON().action==="resolve");
 releases[0]();await oldDone;await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
 assert.equal(await panel.getByLabel("Project").count(),0,"An older authorized result cannot beat the required current authorization");
 assert.ok(await expected.evaluate(el=>el===document.activeElement));
 if(remote||mode==="denied"){
  assert.equal(calls.filter(d=>d.action==="resolve").length,1);
  if(mode==="denied")assert.ok(await button("Back to results").isVisible());else assert.ok(await button("Open operation").isVisible());
 }else{
  releases[1]();await panel.getByLabel("Project").waitFor();
  assert.ok(await expected.evaluate(el=>el===document.activeElement));
  assert.deepEqual(calls.filter(d=>d.action==="resolve"),[
   {action:"resolve",app:"north",revision:"r1",tool:"Read:Dates",reference:"opaque-ID",version:"v1"},
   {action:"resolve",app:"north",revision:"r1",tool:"Read:Dates",reference:"opaque-ID",version:"v1"}
  ]);
 }
 assert.ok(!calls.some(d=>["call","describe","preferences"].includes(d.action)));
 if(mode==="Back"){await p.keyboard.press("Enter");await target.waitFor();assert.equal(await search.inputValue(),"release");}
});

test("Native Open passive authorization · exact newer docked chat draft remains focused",async t=>{
 const {p,panel,find,pick,state,rows,calls}=await mount(t,1320,856,false,true);
 const op=rows.find(r=>r.kind==="operation");op.native=state.app.native=true;op.version="v1";state.tool.effect="read";
 await p.locator('#branches [data-member="sam"]').click();await p.locator("#send .apps-add").click();await p.locator(".apps-browse").click();
 await find();const target=pick(op.title);await target.waitFor();
 const releases=[];state.hook=d=>d.action==="resolve"?new Promise(resolve=>releases.push(()=>resolve({app:state.app,item:state.tool}))):null;
 t.after(()=>releases.forEach(resolve=>resolve()));
 await target.press("Enter");for(let i=0;releases.length<1&&i<40;i++)await p.waitForTimeout(25);assert.equal(releases.length,1);
 const draft=p.locator("#draft");await draft.fill("The newer private chat draft.");await draft.focus();
 state.appRevision++;await p.clock.fastForward(16000);
 for(let i=0;releases.length<2&&i<40;i++)await p.waitForTimeout(25);assert.equal(releases.length,2);
 assert.ok(await draft.evaluate(el=>el===document.activeElement));
 const settled=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON().action==="resolve");
 releases[0]();await settled;await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
 assert.equal(await panel.getByLabel("Project").count(),0);
 releases[1]();await panel.getByLabel("Project").waitFor();
 assert.ok(await draft.evaluate(el=>el===document.activeElement));await p.keyboard.type(" Still here.");
 assert.equal(await draft.inputValue(),"The newer private chat draft. Still here.");
 assert.equal(calls.filter(d=>d.action==="resolve").length,2);assert.ok(!calls.some(d=>["call","describe","preferences"].includes(d.action)));
});

for(const [width,scale] of [
  [320,1],[390,1],[568,1],[1180,1],[320,2],[390,2],[480,2],[520,2],[540,2],[568,2],[1180,2]
])test("Pass36 passive Find · full native category label at "+width+" text="+scale,async t=>{
 const {p,panel,directory,calls,search}=await mount(t,width,340);
 await directory();
 const filter=panel.getByLabel("Filter results");await filter.waitFor();
 await filter.selectOption("knowledge");
 await panel.getByText("Type a word or name to search knowledge.",{exact:true}).waitFor();
 await panel.locator(".ap-search").evaluate((el,scale)=>{
   const nodes=[el,...el.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
   nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*scale+"px","important"));
 },scale);
 await filter.focus();
 const info=await filter.evaluate(el=>{
   const rect=e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height};};
   const canvas=document.createElement("canvas"),ctx=canvas.getContext("2d");
   function measure(e,s){
     const style=getComputedStyle(e);ctx.font=[style.fontStyle,style.fontWeight,style.fontSize,style.fontFamily].join(" ");
     return ctx.measureText(s).width;
   }
   const style=getComputedStyle(el),options=[...el.options].map(o=>({text:o.text,width:measure(el,o.text)}));
   const input=el.parentElement.querySelector("input"),inputStyle=getComputedStyle(input),icon=el.parentElement.querySelector("svg");
   const r=el.getBoundingClientRect();
   return {selected:el.selectedOptions[0].text,value:el.value,font:style.fontSize,select:rect(el),input:rect(input),icon:rect(icon),
     layout:getComputedStyle(el.parentElement).display,options,
     available:el.clientWidth-parseFloat(style.paddingLeft)-parseFloat(style.paddingRight),
     placeholderAvailable:input.clientWidth-parseFloat(inputStyle.paddingLeft)-parseFloat(inputStyle.paddingRight),
     placeholderWidth:measure(input,input.placeholder),focused:el===document.activeElement,
     hit:el.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2)),visible:r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight,
     rootWidth:document.documentElement.scrollWidth};
 });
 if(process.env.STUDIO_PASS36_GEOMETRY)console.log("PASS36 FILTER "+JSON.stringify({width,scale,info}));
 if(process.env.STUDIO_PASS36_CAPTURE&&scale===2)await p.screenshot({path:"/tmp/studio-pass36-find-filter-"+width+"-fixed-text2.png"});
 assert.equal(info.selected,"Knowledge");assert.equal(info.value,"knowledge");
 // Native selects expose their selected text through the control, rather
 // than DOM Range geometry. Measure the actual font and reserve a full
 // indicator-width for the browser's drop-down arrow.
 assert.ok(info.options.every(o=>o.width+20<=info.available),JSON.stringify(info));
 assert.ok(info.focused&&info.hit&&info.visible&&info.select.h>=44&&info.rootWidth===width);
 assert.ok(info.icon.y>=info.input.y&&info.icon.y+info.icon.h<=info.input.y+info.input.h,"Search icon remains within the search field");
 // The same native menu uses a closed-select typeahead on desktop
 // macOS and adjacent-arrow selection on Linux. Both must commit a real
 // trusted change while the focused control stays in place.
 assert.equal(await filter.evaluate(el=>el.options[el.selectedIndex+1]?.value),"reports");
 await filter.evaluate(el=>{
   window.nativeFindChoice=null;
   el.addEventListener("change",e=>{
     window.nativeFindChoice={value:el.value,trusted:e.isTrusted,focused:el===document.activeElement};
   },{capture:true,once:true});
 });
 if(process.platform==="darwin")await p.keyboard.type("f");
 else await p.keyboard.press("ArrowDown");
 await panel.getByText("Type a word or name to search field reports.",{exact:true}).waitFor();
 assert.deepEqual(await p.evaluate(()=>window.nativeFindChoice),{value:"reports",trusted:true,focused:true});
 assert.equal(await filter.inputValue(),"reports");
 assert.ok(await filter.evaluate(el=>el===document.activeElement));
 assert.equal(await search.inputValue(),"");
 assert.ok(calls.every(c=>c.action==="catalog"),"Only existing synthetic catalog reads; never an operation or contact action");
});

for(const width of [320,1180])for(const scale of [1,2])test("Pass43 passive field report detail · each paragraph keeps its own direction at "+width+" text="+scale,async t=>{
  const {p,panel,directory,find,pick,button,state,calls}=await mount(t,width,340);
  const body="English 123.\nעברית 12 פשוטה.\n  https://x.test";
  const example="Example 45.\nעברית פשוטה.\n  Keep the spaces.";
  state.knowledgeDetails={"report:7":{body,example,source:"Public educational topic"}};
  await directory();await find();await pick("The first release").press("Enter");
  const reading=panel.locator(".ap-content .ap-reading");
  await reading.first().waitFor();assert.equal(await reading.count(),2);
  if(scale===2)await reading.evaluateAll(nodes=>{
    for(const el of nodes)el.style.setProperty("font-size",parseFloat(getComputedStyle(el).fontSize)*2+"px","important");
  });
  for(const [i,expected] of [body,example].entries()){
    const measured=await reading.nth(i).evaluate(el=>{
      const text=el.firstChild,lines=text.data.split("\n"),offset=lines[0].length+1;
      const x=i=>{const r=document.createRange();r.setStart(text,i);r.setEnd(text,i+1);return r.getBoundingClientRect().x;};
      const end=offset+lines[1].length-1;
      const digit=lines[1].indexOf("12"),url=text.data.indexOf("https://");
      const urlLtr=url<0||x(url)<x(text.data.length-1);
      return {value:text.data,first:x(0),firstStop:x(lines[0].length-1),last:x(end-1),stop:x(end),
        digits:digit<0||x(offset+digit)<x(offset+digit+1),urlLtr,whitespace:getComputedStyle(el).whiteSpace,
        horizontal:el.scrollWidth<=el.clientWidth+1};
    });
    assert.equal(measured.value,expected);
    assert.equal(measured.whitespace,"pre-wrap");
    assert.ok(measured.first<measured.firstStop&&measured.stop<measured.last&&measured.digits&&measured.urlLtr&&measured.horizontal,JSON.stringify(measured));
  }
  assert.equal(await panel.locator("a").count(),0);
  assert.equal(await button("Back").count(),1);
  assert.equal(await panel.getByText("Topic · Public educational topic",{exact:true}).count(),1);
  assert.deepEqual(calls.filter(d=>d.action==="knowledge"),[{action:"knowledge",key:"report:7"}]);
  assert.ok(calls.every(d=>["catalog","discover","knowledge"].includes(d.action)),JSON.stringify(calls));
});

async function failedNativeOpen(t,width,kind,failure,docked=false){
 const f=await mount(t,width,340,false,true),{p,panel,directory,find,pick,state,rows,calls,button}=f;
 const op=rows.find(r=>r.kind==="operation"),app=rows.find(r=>r.kind==="app"),isApp=kind==="app";
 op.native=app.native=state.app.native=true;op.version="v1";state.tool.effect="read";
 if(docked){
  await p.setViewportSize({width,height:856});await p.locator('#branches [data-member="sam"]').click();
  await p.locator("#send .apps-add").click();await p.locator(".apps-browse").click();
 }else await directory();
 await find();const row=pick(isApp?app.title:op.title);await row.waitFor();
 const reads=()=>({
  exact:calls.filter(d=>d.action==="discover"&&d.query===(isApp?app.id:op.id)).length,
  opened:calls.filter(d=>isApp?d.action==="catalog"&&d.query===app.id:d.action==="resolve").length
 });
 if(failure==="definite"){
  if(isApp)state.app.native=false;else op.version="v2";
 }else{
  let first=true;state.hook=d=>first&&(isApp?d.action==="catalog"&&d.query===app.id:d.action==="resolve")?
   (first=false,{syntheticReadFailure:true}):null;
 }
 await row.press("Enter");const next=button(failure==="definite"?"Back to results":"Try again");await next.waitFor();
 assert.equal(await panel.getByLabel("Project").count(),0);
 assert.equal(calls.filter(d=>d.action==="tools").length,0);
 assert.deepEqual(reads(),{exact:1,opened:failure==="definite"&&!isApp?0:1});
 const restore=()=>{op.version=state.tool.version="v1";state.app.native=true;state.hook=null;};
 const passive=async()=>{
  const prior=calls.filter(d=>d.action==="catalog"&&!d.query).length;
  const tick=p.waitForResponse(r=>r.url().includes("op=snapshot"));
  state.appRevision++;await p.clock.fastForward(16000);await tick;
  // Unrelated catalog maintenance proves a genuine current revision was
  // observed. No exact discovery, lookup or resolver should be repeated.
  for(let i=0;i<40&&calls.filter(d=>d.action==="catalog"&&!d.query).length<=prior;i++)await p.waitForTimeout(25);
  assert.ok(calls.filter(d=>d.action==="catalog"&&!d.query).length>prior);
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
 };
 return {...f,op,app,isApp,row,next,reads,restore,passive,opened:()=>isApp?panel.getByLabel("Find an operation"):panel.getByLabel("Project")};
}

for(const width of [320,1180])for(const kind of ["app","operation"])for(const failure of ["definite","temporary"])test("Native Open terminal failure · passive revision keeps "+kind+" "+failure+" and explicit recovery at "+width,async t=>{
 const {p,panel,row,next,reads,restore,passive,opened,calls,search,button}=await failedNativeOpen(t,width,kind,failure);
 await next.focus();const prior=reads(),old=await next.elementHandle();
 restore();await passive();
 assert.deepEqual(reads(),prior);
 assert.ok(await old.evaluate(el=>el.isConnected&&el===document.activeElement));
 assert.equal(await opened().count(),0);
 assert.ok(!calls.some(d=>["tools","describe","call","preferences","share","vote","respond"].includes(d.action)));
 if(failure==="definite"){
  await p.keyboard.press("Enter");await row.waitFor();assert.equal(await search.inputValue(),"release");
  assert.ok(await row.evaluate(el=>el===document.activeElement));assert.deepEqual(reads(),prior);
  await p.keyboard.press("Enter");
 }else await p.keyboard.press("Enter");
 await opened().waitFor();assert.deepEqual(reads(),{exact:prior.exact+1,opened:prior.opened+1});
 assert.ok(!calls.some(d=>["describe","call","preferences","share","vote","respond"].includes(d.action)));
 await button("Back").press("Enter");await row.waitFor();assert.equal(await search.inputValue(),"release");
});

for(const width of [320,1180])for(const failure of ["definite","temporary"])test("Native Open terminal failure · explicit error survives visibility return "+failure+" at "+width,async t=>{
 const {p,panel,next,reads,restore,opened,calls}=await failedNativeOpen(t,width,"operation",failure);
 await next.focus();const prior=reads();restore();
 await p.evaluate(()=>{Object.defineProperty(document,"hidden",{get:()=>window.syntheticHidden,configurable:true});window.syntheticHidden=true;document.dispatchEvent(new Event("visibilitychange"));});
 await next.waitFor({state:"detached"});
 await p.evaluate(()=>{window.syntheticHidden=false;document.dispatchEvent(new Event("visibilitychange"));});
 await next.waitFor();await p.waitForFunction(()=>document.activeElement?.dataset.returnKey?.startsWith("native-open-"));
 assert.ok(await next.evaluate(el=>el===document.activeElement));assert.deepEqual(reads(),prior);
 assert.equal(await opened().count(),0);assert.ok(!calls.some(d=>["describe","call","tools","preferences"].includes(d.action)));
});

for(const width of [320,1180])test("Native Open terminal failure · explicit Retry refuses changed operation and stale retry at "+width,async t=>{
 const {p,panel,state,op,next,reads,restore,passive,button,row,calls}=await failedNativeOpen(t,width,"operation","temporary");
 await next.focus();const old=await next.elementHandle(),prior=reads();
 restore();op.version=state.tool.version="v2";await passive();assert.deepEqual(reads(),prior);
 await p.keyboard.press("Enter");const back=button("Back to results");await back.waitFor();
 assert.deepEqual(reads(),{exact:prior.exact+1,opened:prior.opened});
 await old.evaluate(el=>el.click());assert.deepEqual(reads(),{exact:prior.exact+1,opened:prior.opened});
 await back.press("Enter");await row.waitFor();assert.equal(calls.filter(d=>d.action==="resolve").length,prior.opened);
 await row.press("Enter");await panel.getByLabel("Project").waitFor();
 assert.equal(calls.filter(d=>d.action==="resolve").at(-1).version,"v2");
 assert.equal(calls.filter(d=>d.action==="resolve").length,prior.opened+1);
 assert.ok(!calls.some(d=>["call","describe","preferences"].includes(d.action)));
});

test("Native Open terminal failure · passive revision preserves newer exact docked chat draft",async t=>{
 const {p,next,reads,restore,passive,opened,calls}=await failedNativeOpen(t,1320,"operation","temporary",true);
 const draft=p.locator("#draft"),prior=reads();await draft.fill("A newer private message.");await draft.focus();
 restore();await passive();assert.deepEqual(reads(),prior);assert.ok(await next.isVisible());assert.equal(await opened().count(),0);
 assert.ok(await draft.evaluate(el=>el===document.activeElement));await p.keyboard.type(" Still here.");assert.equal(await draft.inputValue(),"A newer private message. Still here.");
 assert.ok(!calls.some(d=>["call","describe","preferences"].includes(d.action)));
});

for(const [width,height,scale] of [[320,220,2],[320,240,2],[320,260,2],[320,261,2],[320,220,1],[568,220,2],[1180,340,2]])test("Find lesson · keyboard reads the body and whole Knowledge action at "+width+"x"+height+" text="+scale,async t=>{
  const {p,panel,directory,find,pick,button,state,calls}=await mount(t,width,height);
  const body="Read the source and compare its public evidence.\n".repeat(8)+"Checkpoint.";
  state.knowledgeDetails={"report:7":{body}};
  await directory();await find();const row=pick("The first release");await row.waitFor();await row.focus();await p.keyboard.press("Enter");
  const reading=panel.locator(".ap-reading"),pane=panel.locator(".ap-scroll"),open=button("Open in Knowledge");
  await reading.waitFor();
  if(scale===2)await panel.evaluate(forceWrap=>{
    const selectors=[".ap-panel",".ap-panel .ap-heading",".ap-panel .ap-title",".ap-panel .ap-kind",".ap-panel .ap-reading",".ap-panel .ap-btn.ap-primary"];
    const sizes=selectors.map(s=>[s,parseFloat(getComputedStyle(document.querySelector(s)).fontSize)]);
    const sheet=[...document.styleSheets].find(s=>s.href?.endsWith("/apps.css"));
    for(const [s,size] of sizes)sheet.insertRule(s+"{font-size:"+2*size+"px!important}",sheet.cssRules.length);
    // System font metrics vary by platform; force the compact enlarged action
    // to genuinely wrap rather than relying on its default font near the boundary.
    if(forceWrap)sheet.insertRule(".ap-panel .ap-btn.ap-primary{font-family:monospace!important;letter-spacing:.12em!important}",sheet.cssRules.length);
  },width===320);
  for(let i=0;i<10&&!await pane.evaluate(el=>el===document.activeElement);i++)await p.keyboard.press("Tab");
  assert.ok(await pane.evaluate(el=>el===document.activeElement&&el.scrollHeight>el.clientHeight));
  assert.equal(await pane.getAttribute("tabindex"),"0","The scrolling reference is explicitly keyboard reachable.");
  const settleScroll=async()=>assert.ok(await pane.evaluate(async el=>{
    let last=el.scrollTop,stable=0;
    for(let i=0;i<90&&stable<4;i++){await new Promise(requestAnimationFrame);const y=el.scrollTop;stable=y===last?stable+1:0;last=y;}
    return stable===4;
  }),"Native scroll settles");
  await p.keyboard.press("End");
  await p.waitForFunction(()=>{const el=document.querySelector(".apps-host .ap-scroll");return el.scrollTop>0&&Math.abs(el.scrollHeight-el.clientHeight-el.scrollTop)<=1;});
  // Reaching the end tolerance can precede completion of native smooth scroll.
  // Finish that gesture before measuring or sending an opposite ArrowUp.
  await settleScroll();
  const lineState=()=>reading.evaluate(el=>{
    const text=el.firstChild,r=document.createRange();r.setStart(text,text.length-"Checkpoint.".length);r.setEnd(text,text.length);
    const pane=el.closest(".ap-scroll"),b=pane.getBoundingClientRect(),top=b.top+pane.clientTop,bottom=top+pane.clientHeight;
    const lines=[...r.getClientRects()].map(g=>({top:g.top,bottom:g.bottom,hit:el.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))}));
    return {top,bottom,scroll:pane.scrollTop,lines,visible:lines.length>0&&lines.every(g=>g.top>=top-.5&&g.bottom<=bottom+.5&&g.hit)};
  });
  const atEnd=await lineState();let checkpoint=atEnd;
  for(let i=0;i<4&&!checkpoint.visible;i++){
    // End reaches the topic after the last paragraph at the shortest viewport.
    // Native ArrowUp increments differ by engine; the complete line, not a
    // browser-specific displacement, is the strict reading oracle.
    await p.keyboard.press("ArrowUp");
    await p.waitForFunction(y=>document.querySelector(".apps-host .ap-scroll").scrollTop<y,checkpoint.scroll);
    await settleScroll();
    checkpoint=await lineState();
  }
  assert.ok(checkpoint.visible,"The reading pane retains a reachable final line: "+JSON.stringify({atEnd,checkpoint}));
  await p.keyboard.press("Tab");
  const geometry=await open.evaluate(el=>{
    const bar=el.closest(".ap-bar"),b=bar.getBoundingClientRect(),top=b.top+bar.clientTop,bottom=Math.min(innerHeight,top+bar.clientHeight);
    const range=document.createRange();range.selectNodeContents(el);
    const lines=[...range.getClientRects()].map(r=>({top:r.top,bottom:r.bottom,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))}));
    return {focus:el===document.activeElement,keyboard:el.matches(":focus-visible"),top,bottom,lines,overflow:bar.scrollWidth-bar.clientWidth};
  });
  assert.ok(geometry.focus&&geometry.keyboard&&geometry.overflow<=1&&geometry.lines.length&&geometry.lines.every(g=>g.hit&&g.top>=geometry.top-.5&&g.bottom<=geometry.bottom+.5),JSON.stringify(geometry));
  if(width===320&&scale===2)assert.ok(geometry.lines.length>1,"Exercise the wrapped label");
  await p.keyboard.press("Enter");await p.locator("#knowledge-detail").getByText("The first release",{exact:true}).waitFor();
  assert.deepEqual(calls.filter(c=>c.action==="knowledge").map(c=>c.key),["report:7","report:7","report:7"]);
  assert.ok(calls.every(c=>["catalog","discover","knowledge"].includes(c.action)));
});

for(const width of [320,1180])for(const mode of ["role","same role","variation"])test("Find current people · exact collision label and direct contact at "+width+" "+mode,async t=>{
  const sameRole=mode!=="role",secondName="Sam Ray"+(mode==="variation"?"\ufe0f":"");
  const {p,panel,directory,find,button,state,rows,calls}=await mount(t,width,640,false,true);
  const first=state.members.find(m=>m.id==="sam"),hit=rows.find(r=>r.id==="sam");
  await directory();await find();const old=button("Message Sam Ray"),oldNode=await old.elementHandle();assert.ok(await old.isVisible());
  const second={...first,id:"sam-2",name:secondName,...(sameRole?{}:{role:"Reviewer"})};
  state.members.push(second);rows.push({...hit,id:second.id,title:secondName,evidence:[],description:second.role});
  const prior=calls.length;await p.clock.fastForward(16000);
  const label1=sameRole?"Sam Ray · sam":"Sam Ray · Engineering · engineering";
  const suffix=sameRole?" · sam-2":" · Reviewer · engineering",label2=secondName+suffix;
  const direct1=button("Message "+label1),direct2=button("Message "+label2);
  await direct1.waitFor();assert.ok(await direct1.evaluate((el,original)=>el===original,oldNode));
  assert.equal(calls.length,prior,"Passive roster label change requires no new discovery read");
  await find();await direct2.waitFor();assert.ok(await direct1.isVisible());
  // Keep the authored name for contact checks, including the unsupported
  // variation selector that can hide a letter in the rendered label.
  for(const [label,visible,id] of [[label1,label1,"sam"],[label2,"Sam Ray"+suffix,second.id]]){
    const labels=await panel.locator(".ap-row[data-return-key]").evaluateAll((rows,id)=>rows
      .filter(r=>r.dataset.returnKey===JSON.stringify(["person",id])).map(r=>{
        const name=r.querySelector("strong"),action=r.parentElement.querySelector("button[data-contact]");
        return {visible:name.innerText,title:name.title,id:action.dataset.contact,aria:action.ariaLabel};
      }),id);
    assert.deepEqual(labels,[{visible,title:visible===label?"":label,id,aria:"Message "+label}]);
  }
  await direct2.focus();await p.keyboard.press("Enter");await p.waitForSelector("#messages article");
  assert.equal(await p.innerText("#person"),"Sam Ray");
  assert.equal(await p.getAttribute("#person","title"),mode==="variation"?secondName:null);
  assert.equal(await p.innerText("#chat-member-key"),second.id);
  assert.deepEqual(calls.filter(d=>d.action==="discover"&&d.query==="sam-2").at(-1),{action:"discover",query:"sam-2",kinds:["person"],cursor:0});
  assert.ok(await p.locator("#draft").evaluate(el=>el===document.activeElement));
  assert.ok(calls.every(d=>["catalog","discover"].includes(d.action)));
});

for(const width of [320,1180])test("Find current people · enlarged long identity remains readable and exact at "+width,async t=>{
 const {p,panel,directory,find,button,state,rows,calls,shot}=await mount(t,width,340,false,true);
 const name="Cristina Alexandra Fernández de la Vega",first=state.members.find(m=>m.id==="sam"),hit=rows.find(r=>r.id==="sam");
 Object.assign(first,{name,id:"education-curriculum-research-001",role:"Independent curriculum researcher"});Object.assign(hit,{id:first.id,title:name,description:first.role});
 const second={...first,id:"education-curriculum-research-002"};state.members.push(second);rows.push({...hit,id:second.id,evidence:[]});
 await p.clock.fastForward(16000);await p.click("#team-people");await p.waitForSelector('#people [data-member="'+second.id+'"]');
 await directory();await find();const label=name+" · "+second.id,row=panel.locator(".ap-person-result").filter({hasText:second.id});await row.waitFor();
 await panel.evaluate(el=>{const nodes=[el,...el.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*2+"px","important"));});
 await shot("long-person");const title=row.locator("strong");assert.equal(await title.textContent(),label);
 const rangeState=()=>title.evaluate(el=>{const text=el.firstChild,r=document.createRange();r.setStart(text,text.length-3);r.setEnd(text,text.length);const g=r.getBoundingClientRect(),pane=el.closest(".ap-scroll"),b=pane.getBoundingClientRect();return {top:g.top,bottom:g.bottom,clipTop:b.top+pane.clientTop,clipBottom:b.top+pane.clientTop+pane.clientHeight,hit:el.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)),y:pane.scrollTop};});
 const open=button("Message "+label);await open.focus();
 for(let i=0;i<12;i++){
   const g=await rangeState();if(g.hit&&g.top>=g.clipTop-.5&&g.bottom<=g.clipBottom+.5)break;
   const bounds=await panel.locator(".ap-scroll").boundingBox();await p.mouse.move(bounds.x+bounds.width/2,bounds.y+bounds.height/2);await p.mouse.wheel(0,g.bottom>g.clipBottom?55:-55);await p.waitForTimeout(130);
 }
 const g=await rangeState();assert.ok(g.hit&&g.top>=g.clipTop-.5&&g.bottom<=g.clipBottom+.5,JSON.stringify(g));
 assert.ok(await open.evaluate(el=>el===document.activeElement));await p.keyboard.press("Enter");await p.waitForSelector("#messages article");
 assert.equal(await p.innerText("#person"),name);assert.ok(calls.some(d=>d.action==="discover"&&d.query===second.id));
 assert.ok(calls.every(d=>["catalog","discover"].includes(d.action)));
});

for(const width of [320,1180])for(const mode of ["stationary","wheel","wheel before","wheel return","raw","clipped","newer","blur refocus"])test("Find current people · focused contact reader after passive collision at "+width+" "+mode,async t=>{
 const {p,panel,directory,find,button,state,rows,calls}=await mount(t,width,340,false,true);
 const first=state.members.find(m=>m.id==="sam"),hit=rows.find(r=>r.id==="sam");first.id=hit.id="education-curriculum-research-001";
 await p.clock.fastForward(16000);await p.click("#team-people");await p.waitForSelector('#people [data-member="'+first.id+'"]');await directory();await find();
 const direct=button("Message Sam Ray"),pane=panel.locator(".ap-scroll");await direct.waitFor();
 await panel.evaluate(el=>{const nodes=[el,...el.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*2+"px","important"));});
 const placement=()=>direct.evaluate(el=>{const r=el.getBoundingClientRect(),pane=el.closest(".ap-scroll"),b=pane.getBoundingClientRect();return {top:r.top,bottom:r.bottom,clipTop:b.top+pane.clientTop,clipBottom:b.top+pane.clientTop+pane.clientHeight,focused:el===document.activeElement,y:pane.scrollTop};});
 const handle=await direct.elementHandle();await handle.evaluate(el=>{const pane=el.closest(".ap-scroll"),b=pane.getBoundingClientRect();pane.scrollTop+=Math.ceil(el.getBoundingClientRect().bottom-b.top-pane.clientTop-pane.clientHeight);el.focus({preventScroll:true});});
 if(mode==="clipped")await pane.evaluate(el=>el.scrollTop+=220);
 const before=await placement();const full=before.top>=before.clipTop-.5&&before.bottom<=before.clipBottom+.5;
 assert.ok(before.focused&&(mode==="clipped"?!full:full),JSON.stringify(before));
 const waiting=Promise.withResolvers(),release=Promise.withResolvers();t.after(()=>release.resolve());state.snapshotHook=()=>{waiting.resolve();return release.promise;};
 const prior=calls.length;
 const poll=async()=>{await p.clock.fastForward(16000);await waiting.promise;};
 if(mode!=="wheel before")await poll();
 if(mode.startsWith("wheel")){
   const bounds=await pane.boundingBox();await p.mouse.move(bounds.x+bounds.width/2,bounds.y+bounds.height/2);await p.mouse.wheel(0,12);
   await p.waitForFunction(y=>document.querySelector(".apps-host .ap-scroll").scrollTop>y,before.y);await p.waitForTimeout(180);
   if(mode.endsWith("return")){const y=await pane.evaluate(el=>el.scrollTop);await p.mouse.wheel(0,before.y-y);await p.waitForFunction(y=>document.querySelector(".apps-host .ap-scroll").scrollTop===y,before.y);await p.waitForTimeout(180);}
 }
 if(mode==="wheel before")await poll();
 if(mode==="raw")await pane.evaluate(el=>el.scrollTop+=12);
 if(mode==="newer"||mode==="blur refocus"){
   await panel.getByLabel("Find in Studio").focus();if(mode==="blur refocus")await handle.evaluate(el=>el.focus({preventScroll:true}));
 }
 const readerMarker=()=>pane.evaluate(el=>{const b=el.getBoundingClientRect(),top=b.top+el.clientTop,bottom=top+el.clientHeight;
   const rows=[...el.querySelectorAll(".ap-row:not(.ap-person-result>.ap-row)")];
   const row=rows.find(r=>{const q=r.getBoundingClientRect();return q.top>=top-.5&&q.top<bottom;})||rows.find(r=>{const q=r.getBoundingClientRect();return q.bottom>top&&q.top<bottom;});
   return row&&{key:row.dataset.returnKey,offset:row.getBoundingClientRect().top-top};});
 const chosen=await placement(),marker=await readerMarker();state.members.push({...first,id:"education-curriculum-research-002"});state.snapshotHook=null;release.resolve();await button("Message Sam Ray · "+first.id).waitFor();
 const after=await handle.evaluate(el=>{const r=el.getBoundingClientRect(),pane=el.closest(".ap-scroll"),b=pane.getBoundingClientRect();return {top:r.top,bottom:r.bottom,clipTop:b.top+pane.clientTop,clipBottom:b.top+pane.clientTop+pane.clientHeight,focused:el===document.activeElement,y:pane.scrollTop};});
 console.log("FIND_PASSIVE_COLLISION",JSON.stringify({width,mode,before,chosen,after}));
 if(mode==="stationary")assert.ok(after.focused&&after.top>=after.clipTop-.5&&after.bottom<=after.clipBottom+.5,JSON.stringify({before,after}));
 else if(mode==="clipped"){
   // Native scroll anchoring may move the raw coordinate when the changed
   // row lies above the reader. Preserve the actual retained reading row.
   const settled=await readerMarker();assert.ok(marker&&settled&&settled.key===marker.key&&Math.abs(settled.offset-marker.offset)<=1,JSON.stringify({marker,settled,before,chosen,after}));
   assert.ok(after.focused&&after.top<after.clipTop);
 }else{assert.equal(after.y,chosen.y,JSON.stringify({before,chosen,after}));if(mode==="newer")assert.ok(await panel.getByLabel("Find in Studio").evaluate(el=>el===document.activeElement));else assert.ok(after.focused);}
 assert.equal(calls.length,prior);
});

for(const width of [320,1180])for(const mode of ["id suffix","role suffix","header suffix","full suffix","nested suffix"])test("Current Find composed member labels reserve authored suffix "+mode+" "+width,async t=>{
 const {p,panel,directory,find,button,state,rows,calls}=await mount(t,width,640,false,true);
 const first=state.members.find(m=>m.id==="sam"),hit=rows.find(r=>r.id==="sam");
 const second={...first,id:"sam-2",name:"Sam Ray\ufe0f",...(["id suffix","full suffix","nested suffix"].includes(mode)?{}:{role:"Reviewer"})};
 const third={...first,id:"sam-3",name:mode==="role suffix"?"Sam Ray · Engineering · engineering":mode==="full suffix"?"Sam Ray · Engineering · engineering · sam":"Sam Ray · sam"};
 state.members.push(second,third);
 rows.push({...hit,id:second.id,title:second.name,description:second.role,evidence:[]},{...hit,id:third.id,title:third.name,description:third.role,evidence:[]});
 const ids=[first.id,second.id,third.id];
 if(mode==="nested suffix"){const fourth={...first,id:"sam-4",name:"Sam Ray · sam · sam-3"};state.members.push(fourth);rows.push({...hit,id:fourth.id,title:fourth.name,evidence:[]});ids.push(fourth.id);}
 await p.clock.fastForward(16000);await directory();await find();
 await p.waitForFunction(ids=>[...document.querySelectorAll(".ap-row[data-return-key]")].filter(e=>ids.includes(JSON.parse(e.dataset.returnKey)[1])).length===ids.length,ids);
 const results=panel.locator(".ap-row[data-return-key]"),values=await results.evaluateAll((els,ids)=>els.filter(e=>ids.includes(JSON.parse(e.dataset.returnKey)[1])).map(e=>({id:JSON.parse(e.dataset.returnKey)[1],title:e.querySelector("strong").textContent,action:e.parentElement.querySelector("button[data-contact]")?.ariaLabel})),ids);
 console.log("COMPOSED_MEMBER_FIND",JSON.stringify({width,mode,values}));
 const key=s=>s.replace(/\p{Default_Ignorable_Code_Point}/gu,"").normalize("NFC").toLowerCase();
 assert.equal(values.length,ids.length);assert.equal(new Set(values.map(v=>key(v.title))).size,ids.length,JSON.stringify(values));assert.equal(new Set(values.map(v=>key(v.action))).size,ids.length);
 if(["role suffix","header suffix"].includes(mode))assert.equal(values.find(v=>v.id===first.id).title,"Sam Ray · Engineering · engineering");
 if(mode==="nested suffix")assert.ok(values.find(v=>v.id==="sam-4").title.endsWith("sam-4"));
 const selected=values.find(v=>v.id===third.id);assert.ok(selected.title.includes(third.name));assert.ok(selected.title.endsWith(third.id),JSON.stringify(values));
 const direct=button(selected.action);await direct.focus();await p.keyboard.press("Enter");await p.waitForSelector("#messages article");
 assert.equal(await p.textContent("#person"),third.name);assert.equal(await p.textContent("#chat-member-key"),third.id);
 assert.deepEqual(calls.filter(d=>d.action==="discover"&&d.query===third.id).at(-1),{action:"discover",query:third.id,kinds:["person"],cursor:0});
});

for(const focus of ["footer","reader"])test("Find reference reader · focus only overflow and clear on Back and resize · "+focus,async t=>{
  const {p,panel,directory,find,pick,button,state,calls}=await mount(t,1180,760);
  const text="Verify the source before continuing.\n".repeat(4)+"Checkpoint.";
  state.knowledgeDetails={"report:7":{body:text}};
  await directory();await find();const row=pick("The first release");await row.waitFor();await row.focus();await p.keyboard.press("Enter");
  const reading=panel.locator(".ap-reading"),pane=panel.locator(".ap-scroll"),open=button("Open in Knowledge");
  await reading.waitFor();
  const geometry=()=>pane.evaluate(el=>({tab:el.getAttribute("tabindex"),role:el.getAttribute("role"),label:el.getAttribute("aria-label"),client:el.clientHeight,scroll:el.scrollHeight,y:el.scrollTop,focus:document.activeElement===el}));
  const wide=await geometry();assert.ok(wide.client>=wide.scroll&&!wide.tab,JSON.stringify(wide));
  assert.equal(wide.role,"region");assert.equal(wide.label,"The first release");
  await p.setViewportSize({width:320,height:220});
  await p.waitForFunction(()=>{const el=document.querySelector(".apps-host .ap-scroll");return el.clientHeight>0&&el.scrollHeight>el.clientHeight});
  await p.waitForFunction(()=>document.querySelector(".apps-host .ap-scroll").getAttribute("tabindex")==="0");
  // From the stable heading/header sequence, a real Tab can reach the reader.
  await panel.getByRole("button",{name:"Close Apps",exact:true}).focus();
  await p.keyboard.press("Tab");assert.ok((await geometry()).focus,JSON.stringify(await geometry()));
  await p.keyboard.press("End");
  await p.waitForFunction(()=>{const e=document.querySelector(".apps-host .ap-scroll");return e.scrollTop>0&&Math.abs(e.scrollHeight-e.clientHeight-e.scrollTop)<=1});
  if(focus==="footer"){
    await p.keyboard.press("Tab");assert.ok(await open.evaluate(el=>el===document.activeElement));
  }
  const narrow=await geometry();assert.equal(narrow.focus,focus==="reader");
  // Relayout a reference whose reader no longer overflows, without stealing focus.
  await p.setViewportSize({width:1180,height:760});
  await p.waitForFunction(focus=>{const e=document.querySelector(".apps-host .ap-scroll");return e.clientHeight>=e.scrollHeight&&e.getAttribute("tabindex")===(focus==="reader"?"-1":null)},focus);
  const grown=await geometry();
  if(focus==="reader"){
    assert.ok(grown.focus,JSON.stringify(grown));
    await p.keyboard.press("Tab");assert.equal(await pane.getAttribute("tabindex"),null);
  }
  assert.ok(await open.evaluate(el=>el===document.activeElement));
  await button("Back").press("Enter");await row.waitFor();
  const reset=await geometry();assert.equal(reset.tab,null);assert.equal(reset.role,null);assert.equal(reset.label,null);
  assert.equal(await searchValue(), "release");
  async function searchValue(){return panel.getByLabel("Find in Studio").inputValue();}
  console.log("REFERENCE_READER_LIFECYCLE",JSON.stringify({wide,narrow,grown,reset}));
  assert.deepEqual(calls.filter(c=>c.action==="knowledge").map(c=>c.key),["report:7"]);
  assert.ok(calls.every(c=>["catalog","discover","knowledge"].includes(c.action)));
});

for(const destination of ["reader","footer","draft"])test("Agent2 Find exact reference lifecycle · modal and dock retain the current "+destination,async t=>{
  const {resizeViewport}=require("./support/draft_reader.cjs");
  const {p,panel,find,pick,button,state,calls}=await mount(t,320,220);
  state.knowledgeDetails={"report:7":{body:"Verify the source and compare its evidence.\n".repeat(5)+"Current report checkpoint."}};
  await p.locator('#branches [data-member="sam"]').click();await p.locator("#messages article").waitFor();
  const draft=p.locator("#draft");await draft.fill("Keep this private draft.");
  await p.locator("#send .apps-add").click();await p.locator(".apps-browse").click();
  await find();const row=pick("The first release");await row.waitFor();await row.focus();await p.keyboard.press("Enter");
  const pane=panel.locator(".ap-scroll"),read=panel.locator(".ap-reading"),close=button("Close Apps"),open=button("Open in Knowledge");
  await read.waitFor();const sample=()=>pane.evaluate(el=>({tab:el.getAttribute("tabindex"),role:el.getAttribute("role"),label:el.getAttribute("aria-label"),
    client:el.clientHeight,scroll:el.scrollHeight,y:el.scrollTop,focus:document.activeElement===el,modal:el.closest(".apps-host").matches(":modal"),active:document.activeElement.textContent.trim().slice(0,90)}));
  await p.waitForFunction(()=>document.querySelector(".ap-scroll").tabIndex===0);await close.focus();await p.keyboard.press("Tab");
  const narrow=await sample();assert.ok(narrow.focus&&narrow.modal&&narrow.tab==="0",JSON.stringify(narrow));
  await resizeViewport(p,1320,760);await p.waitForFunction(()=>{const el=document.querySelector(".ap-scroll");return el.clientHeight>0&&el.scrollHeight<=el.clientHeight&&!el.closest(".apps-host").matches(":modal");});
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const grown=await sample();console.log("AGENT2_REFERENCE_DOCK_GROW",JSON.stringify({narrow,grown}));
  assert.ok(grown.focus&&grown.tab==="-1"&&!grown.modal,"Current reader survives modal-to-dock fit: "+JSON.stringify(grown));
  if(destination==="draft"){
    await draft.click();await p.keyboard.press("End");await p.keyboard.type(" Still here.");
    const newer=await draft.evaluate(el=>({focus:el===document.activeElement,value:el.value,selection:[el.selectionStart,el.selectionEnd]}));
    assert.ok(newer.focus);assert.equal(newer.value,"Keep this private draft. Still here.");
    assert.equal((await sample()).tab,null);
    const count=calls.length;await resizeViewport(p,1180,760);
    await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    assert.deepEqual(await draft.evaluate(el=>({focus:el===document.activeElement,value:el.value,selection:[el.selectionStart,el.selectionEnd]})),newer);
    assert.equal((await sample()).tab,null);assert.equal(calls.length,count);
    await close.click();assert.equal(await draft.inputValue(),newer.value);
    assert.deepEqual(calls.filter(c=>c.action==="knowledge").map(c=>c.key),["report:7"]);
    assert.ok(calls.every(c=>["catalog","discover","knowledge"].includes(c.action)));
    const closed=await sample();assert.equal(closed.tab,null);assert.equal(closed.role,null);assert.equal(closed.label,null);
    return;
  }
  if(destination==="footer"){
    await p.keyboard.press("Tab");assert.ok(await open.evaluate(el=>el===document.activeElement));
    assert.equal((await sample()).tab,null);
  }
  await resizeViewport(p,320,220);await p.waitForFunction(()=>{const el=document.querySelector(".ap-scroll");return el.clientHeight>0&&el.scrollHeight>el.clientHeight&&el.tabIndex===0&&el.closest(".apps-host").matches(":modal");});
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const shrunk=await sample();console.log("AGENT2_REFERENCE_DOCK_SHRINK",JSON.stringify({grown,shrunk}));
  assert.ok(shrunk.modal&&shrunk.tab==="0","Current reader becomes reachable on dock-to-modal overflow: "+JSON.stringify(shrunk));
  if(destination==="reader"){
    assert.ok(shrunk.focus,"Current reader survives dock-to-modal overflow: "+JSON.stringify(shrunk));
    await p.keyboard.press("Tab");
  }
  assert.ok(await open.evaluate(el=>el===document.activeElement));await p.keyboard.press("Enter");
  await p.locator("#knowledge-detail").getByText("The first release",{exact:true}).waitFor();
  assert.equal(await draft.inputValue(),"Keep this private draft.");assert.deepEqual(calls.filter(c=>c.action==="knowledge").map(c=>c.key),["report:7","report:7","report:7"]);
  assert.ok(calls.every(c=>["catalog","discover","knowledge"].includes(c.action)));const closed=await sample();assert.equal(closed.tab,null);assert.equal(closed.role,null);assert.equal(closed.label,null);
});

for(const [width,height] of [[320,640],[568,320],[1180,800],[320,240],[568,240]])for(const mode of ["direct","source"])test("Independent Find contact returns exact route "+width+" "+mode,async t=>{
 const {p,panel,directory,find,pick,button,calls}=await mount(t,width,height);
 await directory();await find();const query=panel.getByLabel("Find in Studio");
 await pick("Release helper").waitFor();
 if(mode==="source"){await pick("Release helper").press("Enter");await panel.getByText("Current text for tool:1").waitFor();}
 const contact=button("Message Sam Ray");await contact.waitFor();await contact.focus();
 const before=await contact.evaluate(e=>({focus:e===document.activeElement,top:e.getBoundingClientRect().top,scroll:e.closest(".ap-scroll").scrollTop}));
 const routed=p.waitForResponse(r=>{const u=new URL(r.url());return u.searchParams.get("op")==="messages"&&u.searchParams.get("member")==="sam";});
 await p.keyboard.press("Enter");await routed;await p.waitForSelector("#messages article");assert.equal(await p.textContent("#person"),"Sam Ray");
 assert.ok(await p.locator("#draft").evaluate(e=>e===document.activeElement));await p.fill("#draft","Check your release helper.");
 const start=calls.length;
 await p.locator("#close").press("Enter");await p.waitForSelector("#detail:not([open])",{state:"attached"});
 await panel.waitFor();await contact.waitFor();
 const after=await contact.evaluate(e=>({focus:e===document.activeElement,top:e.getBoundingClientRect().top,scroll:e.closest(".ap-scroll").scrollTop,hit:e.contains(document.elementFromPoint(e.getBoundingClientRect().x+e.getBoundingClientRect().width/2,e.getBoundingClientRect().y+e.getBoundingClientRect().height/2))}));
 console.log("FIND_RETURN",JSON.stringify({width,height,mode,before,after,calls:calls.slice(start)}));
 assert.ok(after.focus&&after.hit&&Math.abs(after.top-before.top)<=1,JSON.stringify({before,after}));
 if(mode==="source"){await panel.getByText("Current text for tool:1").waitFor();assert.ok(calls.slice(start).some(c=>c.action==="knowledge"&&c.key==="tool:1"));await button("Back").press("Enter");}
 assert.equal(await query.inputValue(),"release");await pick("Release helper").waitFor();
 if(mode==="source")await p.waitForFunction(el=>el===document.activeElement,await pick("Release helper").elementHandle());
 assert.ok(calls.every(c=>["catalog","discover","knowledge"].includes(c.action)));
});

for(const mode of ["resize","reorder","source","scrolled"])test("Find return · keyboard contact after "+mode,async t=>{
 const {resizeViewport}=require("./support/draft_reader.cjs");
 const {p,panel,directory,find,pick,button,rows,calls}=await mount(t,1180,mode==="resize"||mode==="source"?800:430);
 await directory();await find();await pick("Release helper").waitFor();
 const contact=button("Message Sam Ray"),pane=panel.locator(".ap-scroll");
 if(mode==="source"){
   await pick("Release helper").press("Enter");await panel.getByText("Current text for tool:1").waitFor();
   await contact.focus();
 }else{await pick("Sam Ray").focus();await p.keyboard.press("Tab");}
 const sample=()=>contact.evaluate(async el=>{
   const {elementPlacement}=await import("/ui.js");
   await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
   const {rect,full}=elementPlacement(el);
   return {focus:el===document.activeElement,full,hit:el.contains(document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2)),
     scroll:el.closest(".ap-scroll").scrollTop};
 });
 const start=await sample();assert.ok(start.focus&&start.full&&start.hit,JSON.stringify(start));
 if(mode==="scrolled")await pane.evaluate(el=>el.scrollTop=el.scrollHeight);
 const before=await sample();assert.ok(before.focus);assert.equal(before.full,mode!=="scrolled");
 await p.keyboard.press("Enter");await p.waitForSelector("#messages article");
 if(mode==="resize"||mode==="source")await resizeViewport(p,320,240);
 if(mode==="reorder")rows.push(rows.shift());
 await p.locator("#close").press("Enter");await panel.waitFor();await contact.waitFor();
 const after=await sample();
 console.log("FIND_RETURN_RELAYOUT",JSON.stringify({mode,before,after}));
 assert.ok(after.focus);
 if(mode==="scrolled"){assert.equal(after.scroll,before.scroll);assert.ok(!after.full&&!after.hit);}
 else assert.ok(after.full&&after.hit,JSON.stringify(after));
 assert.ok(calls.every(c=>["catalog","discover","knowledge"].includes(c.action)));
});

for(const [width,next] of [[320,"Tab"],[1180,"wheel"]])
test("Find return · parked focus survives late reveal then yields to "+next+" at "+width,async t=>{
 const {p,panel,directory,find,pick,button,calls}=await mount(t,width,430);
 await directory();await find();await pick("Release helper").waitFor();
 const contact=button("Message Sam Ray"),pane=panel.locator(".ap-scroll");
 const wheel=async dy=>{
   const box=await pane.boundingBox();
   await p.mouse.move(box.x+box.width/2,box.y+box.height/2);await p.mouse.wheel(0,dy);
   await p.waitForFunction(down=>{
     const el=document.querySelector(".apps-host .ap-scroll");
     return el.scrollTop===(down?el.scrollHeight-el.clientHeight:0);
   },dy>0);
 };
 const sample=()=>contact.evaluate(async el=>{
   const {elementPlacement}=await import("/ui.js");
   await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
   return {focus:el===document.activeElement,visible:elementPlacement(el).visible,scroll:el.closest(".ap-scroll").scrollTop};
 });
 await pick("Sam Ray").focus();await p.keyboard.press("Tab");
 assert.ok(await contact.evaluate(el=>el===document.activeElement));
 await wheel(10000);
 const before=await sample();assert.ok(before.focus&&!before.visible&&before.scroll>0,JSON.stringify(before));
 await p.keyboard.press("Enter");await p.waitForSelector("#messages article");
 // Exercise a late native reveal deterministically. Real focus and keyboard
 // activation still navigate to the contact and back.
 await p.evaluate(()=>{
   document.addEventListener("focusin",function reveal({target}){
     if(!target.matches(".ap-scroll [data-contact]"))return;
     document.removeEventListener("focusin",reveal,true);
     requestAnimationFrame(()=>{
       target.scrollIntoView({block:"nearest",behavior:"instant"});
       window.returnReveal=target.closest(".ap-scroll").scrollTop;
     });
   },true);
 });
 await p.locator("#close").press("Enter");await contact.waitFor();
 await p.waitForFunction(()=>window.returnReveal!==undefined);
 assert.ok(await p.evaluate(()=>window.returnReveal)<before.scroll);
 assert.deepEqual(await sample(),before);
 if(next==="Tab"){
   await p.keyboard.press("Tab");
   assert.ok(await pick("Verify release files").evaluate(el=>el===document.activeElement));
 }else{
   await wheel(-10000);
   const after=await sample();assert.ok(after.focus&&after.scroll===0,JSON.stringify(after));
 }
 assert.ok(calls.every(c=>["catalog","discover","knowledge"].includes(c.action)));
});

for(const route of ["Back","open"])test("Find return · current publication heading on "+route,async t=>{
 const {p,panel,directory,find,pick,button,rows,state,calls}=await mount(t,1180,800,false,true);
 await directory();await find();await pick("Sam Ray").press("Enter");await button("Published references").press("Enter");
 const heading=panel.locator("h2.ap-heading");
 await pick("Release helper").waitFor();assert.equal(await heading.innerText(),"Published by Sam Ray");
 if(route==="Back"){
   await pick("Release helper").press("Enter");await panel.getByText("Current text for tool:1").waitFor();
   await button("Message Sam Ray").press("Enter");await p.waitForSelector("#messages article");
 }
 const tick=async()=>{
   const snapshot=p.waitForResponse(r=>new URL(r.url()).searchParams.get("op")==="snapshot");
   await p.clock.fastForward(16000);await(await snapshot).finished();await p.clock.fastForward(100);
 };
 const person=state.members.find(m=>m.id==="sam");
 state.members.push({...person,id:"other"});
 person.name=rows.find(r=>r.id==="sam").title="Alex Tan";
 for(const row of rows)if(row.author==="sam")row.byline=person.name;
 await tick();
 if(route==="Back"){
   await p.locator("#close").press("Enter");await panel.getByText("Current text for tool:1").waitFor();
   await button("Back").press("Enter");await pick("Release helper").waitFor();
   assert.match(await pick("Release helper").innerText(),/Alex Tan/);
 }
 assert.equal(await heading.innerText(),"Published by Alex Tan");assert.equal(await heading.getAttribute("title"),"Published by Alex Tan");
 // A different person now has the old name. Never relabel or redirect
 // the historical publications to that person when the author leaves.
 state.members.splice(state.members.indexOf(person),1);await tick();
 assert.equal(await heading.innerText(),"Published references");
 await panel.getByLabel("Filter results").selectOption("knowledge");await pick("Verify release files").waitFor();
 const reads=calls.filter(c=>c.author);
 assert.equal(reads.at(-1).author,"sam");assert.ok(reads.every(c=>c.author==="sam"));
 assert.ok(calls.every(c=>["catalog","discover","knowledge"].includes(c.action)));
});

for(const width of [320,1180])for(const mode of ["withdrawn source","withdrawn peer","newer opening"])test("Independent Find restored contact respects current authority and newer view "+width+" "+mode,async t=>{
 const {p,panel,directory,find,pick,button,calls,state,rows}=await mount(t,width,640,false,true);
 await directory();await find();await pick("Release helper").waitFor();
 if(mode==="withdrawn source"){await pick("Release helper").press("Enter");await panel.getByText("Current text for tool:1").waitFor();}
 const direct=button("Message Sam Ray");
 await direct.press("Enter");await p.waitForSelector("#messages article");
 if(mode==="withdrawn source")rows.splice(rows.findIndex(r=>r.id==="tool:1"),1);
 if(mode==="withdrawn peer"){
   rows.splice(rows.findIndex(r=>r.id==="sam"),1);state.members.splice(state.members.findIndex(m=>m.id==="sam"),1);
   const response=p.waitForResponse(r=>new URL(r.url()).searchParams.get("op")==="snapshot");
   await p.clock.fastForward(16000);await(await response).finished();await p.clock.fastForward(100);
 }
 if(mode==="newer opening"){
   await p.locator("#send .apps-add").click();await p.locator(".apps-browse").click();
   await find("sam");await pick("Sam Ray").waitFor();
   await button("Close Apps").press("Enter");await panel.waitFor({state:"hidden"});
 }
 const start=calls.length;
 await p.locator("#close").press("Enter");await p.waitForSelector("#detail:not([open])",{state:"attached"});
 if(mode==="newer opening"){assert.ok(await panel.isHidden());assert.deepEqual(calls.slice(start),[]);return;}
 await panel.waitFor();
 if(mode==="withdrawn source"){
   await panel.getByText("This result changed or is no longer available.",{exact:true}).waitFor();
   assert.equal(await panel.getByText("Current text for tool:1").count(),0);assert.equal(await direct.count(),0);
   assert.ok(calls.slice(start).some(c=>c.action==="knowledge"&&c.key==="tool:1"));
 }else{
   await pick("Release helper").waitFor();assert.equal(await direct.count(),0);
   assert.equal(await panel.getByLabel("Find in Studio").inputValue(),"release");
   assert.ok(calls.slice(start).some(c=>c.action==="discover"&&c.query==="release"));
 }
 assert.ok(calls.every(c=>["catalog","discover","knowledge"].includes(c.action)));
});

// Explicit Home/Team is a different destination from Back to the Find
// source. The current conversation may still park its plain private draft.
for(const width of [320,1180])for(const mode of ["direct","source"])test("Independent Find contact explicit Team departure "+width+" "+mode,async t=>{
 const {p,panel,directory,find,pick,button,calls}=await mount(t,width,640,false,true);
 await directory();await find();await pick("Release helper").waitFor();
 if(mode==="source"){await pick("Release helper").press("Enter");await panel.getByText("Current text for tool:1").waitFor();}
 await button("Message Sam Ray").press("Enter");await p.waitForSelector("#messages article");
 assert.equal(await p.textContent("#person"),"Sam Ray");
 const draft=p.locator("#draft");await draft.fill("Keep my private draft.");
 const home=p.locator("#rail-home");
 if(width===320)await p.locator("#rail-toggle").tap();
 await home.waitFor();
 const target=await home.evaluate(e=>{const r=e.getBoundingClientRect();return {hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),left:r.left,right:r.right,top:r.top,bottom:r.bottom}});
 assert.ok(target.hit,JSON.stringify(target));
 const start=calls.length;
 if(width===320)await p.touchscreen.tap((target.left+target.right)/2,(target.top+target.bottom)/2);
 else{await home.focus();await p.keyboard.press("Enter");}
 await p.waitForSelector("#detail:not([open])",{state:"attached"});await p.clock.fastForward(100);
 assert.equal(await p.evaluate(()=>location.hash),"#team");
 const team=p.locator('[data-view="team"]');
 const outcome={closed:await panel.isHidden(),focused:await team.evaluate(el=>el===document.activeElement),calls:calls.slice(start)};
 console.log("FIND_EXPLICIT_TEAM",JSON.stringify({width,mode,...outcome}));
 assert.deepEqual(outcome,{closed:true,focused:true,calls:[]});
 // The explicit destination does not discard the private plain chat draft.
 await p.locator('#branches [data-member="sam"]').click();await p.waitForSelector("#messages article");
 await p.waitForFunction(()=>document.querySelector("#draft").value==="Keep my private draft.");
 assert.ok(calls.every(c=>["catalog","discover","knowledge"].includes(c.action)));
});

for(const [width,height] of [[390,844],[1180,820]])test("Find submit · Enter joins the same pending first page at "+width,async t=>{
 const {p,panel,directory,search,pick,state,calls}=await mount(t,width,height,false,false,15000);
 const first=Promise.withResolvers(),duplicate=Promise.withResolvers(),arrived=Promise.withResolvers();
 let observed=0;
 t.after(()=>{first.resolve();duplicate.resolve();});
 state.hook=async data=>{
   if(data.action!=="discover"||data.query!=="release")return;
   observed++;if(observed===1){arrived.resolve();await first.promise;}else await duplicate.promise;
 };
 await directory();await pick("Release calendar").waitFor();
 await search.fill("release");await arrived.promise;
 await search.press("Enter");
 // The first current reply is already in flight when the explicit search
 // key is pressed. It should still be able to populate this exact search.
 try{
   const firstResponse=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON()?.action==="discover");
   first.resolve();await (await firstResponse).finished();
   if(observed===1)await pick("Sam Ray").waitFor({timeout:2500});
   const during={observed,visible:await pick("Sam Ray").isVisible(),text:await panel.innerText(),focus:await search.evaluate(e=>e===document.activeElement)};
   console.log("FIND_PENDING_SUBMIT",JSON.stringify({width,during,calls:calls.filter(d=>d.action==="discover")}));
   assert.equal(during.observed,1,"Enter must not redeliver the identical already-pending query");
   assert.ok(during.visible&&during.focus,"The first matching reply should populate the current search without waiting for duplicate");
 }finally{duplicate.resolve();}
 // A subsequent deliberate Enter after completion is a fresh read.
 await search.press("Enter");await pick("Sam Ray").waitFor();
 assert.deepEqual(calls.filter(d=>d.action==="discover").map(d=>[d.query,d.cursor]),[["release",0],["release",0]]);
});

for(const width of [390,1180])test("Find submit · Enter before debounce cancels the timer at "+width,async t=>{
 const {p,directory,search,pick,calls}=await mount(t,width,760,false,true,15000);
 await directory();await pick("Release calendar").waitFor();await search.focus();
 await search.evaluate(input=>{
   window.findSubmitEvents=[];
   input.addEventListener("input",e=>window.findSubmitEvents.push(["input",e.isTrusted,Date.now()]));
   input.form.addEventListener("submit",e=>window.findSubmitEvents.push(["submit",e.isTrusted,Date.now()]));
 });
 // Hold the page clock so native input and Enter really precede the debounce.
 await p.clock.pauseAt(new Date(await p.evaluate(()=>Date.now())+1000));
 await p.keyboard.insertText("release");await p.keyboard.press("Enter");
 await pick("Sam Ray").waitFor();
 await p.clock.runFor(350);
 const events=await p.evaluate(()=>window.findSubmitEvents);
 assert.deepEqual(events.map(e=>e.slice(0,2)),[["input",true],["submit",true]]);
 assert.ok(events[1][2]-events[0][2]<250,JSON.stringify(events));
 assert.deepEqual(calls.filter(d=>d.action==="discover"),[{action:"discover",query:"release",cursor:0}]);
});

for(const width of [390,1180])for(const mode of ["query","filter"])
test("Find submit · changed "+mode+" supersedes a pending page at "+width,async t=>{
 const {p,panel,directory,search,pick,state,calls}=await mount(t,width,760,false,false,15000);
 const held=Promise.withResolvers(),started=Promise.withResolvers(),nextPage=Promise.withResolvers();
 t.after(()=>{held.resolve();nextPage.resolve();});
 state.hook=async data=>{
   if(data.action==="discover"&&data.query==="release"&&!data.kinds){started.resolve();await held.promise;}
   if(data.action==="discover"&&data.query==="method:2")await nextPage.promise;
 };
 await directory();await pick("Release calendar").waitFor();
 await search.fill("release");await started.promise;
 const title=mode==="query"?"Verify release files":"The first release",row=pick(title);
 try{
   if(mode==="query"){await search.fill("method:2");await search.press("Enter");nextPage.resolve();}
   else await panel.getByLabel("Filter results").selectOption("reports");
   await row.waitFor();await row.focus();const same=await row.elementHandle();
   const old=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON()?.action==="discover"&&
     r.request().postDataJSON().query==="release"&&!r.request().postDataJSON().kinds);
   held.resolve();await (await old).finished();
   await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
   assert.ok(await same.evaluate(e=>e.isConnected&&e===document.activeElement));
   assert.equal(await panel.locator(".ap-row").count(),1);
   assert.deepEqual(calls.filter(d=>d.action==="discover"),[
     {action:"discover",query:"release",cursor:0},
     mode==="query"?{action:"discover",query:"method:2",cursor:0}:{action:"discover",query:"release",cursor:0,kinds:["solution"]}
   ]);
 }finally{held.resolve();nextPage.resolve();}
});

for(const width of [390,1180])test("Find submit · failed query can be deliberately submitted again at "+width,async t=>{
 const {p,directory,search,pick,button,calls,state}=await mount(t,width,760,false,false,15000);
 let failing=true;
 state.hook=data=>data.action==="discover"&&failing?{syntheticReadFailure:true}:null;
 await directory();await search.fill("release");
 await button("Try again").waitFor();
 failing=false;await search.focus();await search.press("Enter");await pick("Sam Ray").waitFor();
 assert.deepEqual(calls.filter(d=>d.action==="discover").map(d=>d.query),["release","release"]);
 assert.ok(await search.evaluate(e=>e===document.activeElement));
});

test("Find submit · Enter retires pending continuation rather than joining it",async t=>{
 const {p,panel,directory,search,pick,button,rows,calls,state}=await mount(t,390,844,false,false,15000);
 const held=Promise.withResolvers(),started=Promise.withResolvers();
 t.after(()=>held.resolve({items:[],next:null}));
 state.hook=data=>{
   if(data.action!=="discover"||data.query!=="release")return;
   if(data.cursor===1){started.resolve();return held.promise;}
   return {items:[rows[0]],next:1};
 };
 await directory();await search.fill("release");await search.press("Enter");await pick("Sam Ray").waitFor();
 await button("Show more").press("Enter");await started.promise;
 try{
   await search.focus();await search.press("Enter");
   const row=pick("Sam Ray");await row.waitFor();const same=await row.elementHandle();
   const old=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON()?.action==="discover"&&r.request().postDataJSON().cursor===1);
   held.resolve({items:[rows[1]],next:null});await (await old).finished();
   await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
   assert.ok(await same.evaluate(e=>e.isConnected));
   assert.ok(await search.evaluate(e=>e===document.activeElement));
   assert.equal(await pick("Verify release files").count(),0);
   assert.equal(await panel.locator(".ap-row").count(),1);
   assert.deepEqual(calls.filter(d=>d.action==="discover").map(d=>d.cursor),[0,1,0]);
 }finally{held.resolve({items:[],next:null});}
});

test("Find submit · a closed search cannot claim a new directory visit",async t=>{
 const {p,panel,directory,search,pick,button,state,calls}=await mount(t,390,844,false,false,15000);
 const held=Promise.withResolvers(),started=Promise.withResolvers(),nextPage=Promise.withResolvers();
 t.after(()=>{held.resolve();nextPage.resolve();});
 state.hook=async data=>{
   if(data.action==="discover"&&data.query==="release"){started.resolve();await held.promise;}
   if(data.action==="discover"&&data.query==="method:2")await nextPage.promise;
 };
 await directory();await pick("Release calendar").waitFor();await search.fill("release");await started.promise;
 try{
   await button("Close Apps").press("Enter");await panel.waitFor({state:"hidden"});
   await directory();await pick("Release calendar").waitFor();
   await search.fill("method:2");await search.press("Enter");nextPage.resolve();
   const row=pick("Verify release files");await row.waitFor();await row.focus();const same=await row.elementHandle();
   const old=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON()?.action==="discover"&&r.request().postDataJSON().query==="release");
   held.resolve();await (await old).finished();
   await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
   assert.ok(await same.evaluate(e=>e.isConnected&&e===document.activeElement));
   assert.equal(await panel.locator(".ap-row").count(),1);
   assert.deepEqual(calls.filter(d=>d.action==="discover").map(d=>d.query),["release","method:2"]);
 }finally{held.resolve();nextPage.resolve();}
});

for(const [width,height] of [[320,760],[1180,820]])test("Find submit · Enter joins a parked first-page Retry at "+width,async t=>{
 const {p,panel,directory,search,pick,button,state,calls}=await mount(t,width,height,false,false,15000);
 const retry=Promise.withResolvers(),duplicate=Promise.withResolvers(),started=Promise.withResolvers();
 let observed=0;
 t.after(()=>{retry.resolve();duplicate.resolve();});
 state.hook=async data=>{
   if(data.action!=="discover"||data.query!=="release")return;
   observed++;
   if(observed===1)return {syntheticReadFailure:true};
   if(observed===2){started.resolve();await retry.promise;}
   else await duplicate.promise;
 };
 await directory();await pick("Release calendar").waitFor();
 await search.fill("release");
 const again=button("Try again");await again.waitFor();
 try{
   await again.press("Enter");await started.promise;
   assert.ok(await panel.getByRole("status").filter({hasText:"Loading…"}).evaluate(e=>e===document.activeElement),"Retry owns the actual pending reader");
   // Leave the parked reader deliberately using native reverse traversal,
   // without changing the query or resetting the retry's source identity.
   for(let n=0;n<5&&!await search.evaluate(e=>e===document.activeElement);n++)await p.keyboard.press("Shift+Tab");
   assert.ok(await search.evaluate(e=>e===document.activeElement));
   await p.keyboard.press("Home");await p.keyboard.press("ArrowRight");
   const caret=await search.evaluate(e=>[e.selectionStart,e.selectionEnd]);
   assert.deepEqual(caret,[1,1]);assert.equal(await search.inputValue(),"release");
   await p.keyboard.press("Enter");
   const response=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON()?.action==="discover");
   retry.resolve();await (await response).finished();
   if(observed===2)await pick("Sam Ray").waitFor({timeout:2500});
   const actual={observed,visible:await pick("Sam Ray").isVisible(),
     focus:await search.evaluate(e=>e===document.activeElement),
     caret:await search.evaluate(e=>[e.selectionStart,e.selectionEnd])};
   console.log("FIND_PARKED_RETRY_SUBMIT",JSON.stringify({width,...actual}));
   assert.deepEqual(actual,{observed:2,visible:true,focus:true,caret});
   assert.deepEqual(calls.filter(d=>d.action==="discover"),[
     {action:"discover",query:"release",cursor:0},{action:"discover",query:"release",cursor:0}
   ]);
 }finally{retry.resolve();duplicate.resolve();}
});

for(const width of [320,1180])for(const mode of ["evidence","published","newer focus","changed version","removed"])
test("Find contributor · Back restores exact launcher "+mode+" at "+width,async t=>{
 const {p,panel,directory,find,pick,button,rows,calls,state}=await mount(t,width,760,false,false,15000);
 const person=rows.find(r=>r.id==="sam");
 person.evidence=[...person.evidence,{reference:"method:2",title:"Verify release files",status:"checked",checks:1,uses:0,version:1}];
 await directory();await find();await pick("Sam Ray").press("Enter");
 await panel.getByText("Verified shared work",{exact:true}).waitFor();
 const published=mode==="published",launcher=published?button("Published references"):pick("Verify release files");
 await launcher.press("Enter");
 if(published)await pick("Release helper").waitFor();
 else await panel.getByText("Current text for method:2",{exact:true}).waitFor();
 const held=Promise.withResolvers(),started=Promise.withResolvers(),duplicate=Promise.withResolvers();
 t.after(()=>{held.resolve();duplicate.resolve();});
 let returned=0;
 state.hook=async data=>{
   if(data.action==="discover"&&data.query==="sam"&&data.kinds?.includes("person")){
     returned++;
     if(returned===1){started.resolve();await held.promise;}
     else await duplicate.promise;
   }
 };
 const close=button("Close Apps"),heading=panel.locator(".ap-heading");
 try{
   await button("Back").press("Enter");await started.promise;
   if(mode==="newer focus"){await close.focus();assert.ok(await close.evaluate(e=>e===document.activeElement));}
   if(mode==="changed version")person.evidence[1]={...person.evidence[1],version:2};
   if(mode==="removed")person.evidence.pop();
   held.resolve();
   await panel.getByText("Verified shared work",{exact:true}).waitFor();
   await button("Published references").waitFor();
   if(mode!=="removed")await pick("Verify release files").waitFor();
   await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
   const expected=mode==="newer focus"?close:mode==="changed version"||mode==="removed"?heading:launcher;
   const actual=await p.evaluate(()=>({text:document.activeElement.textContent,key:document.activeElement.dataset.returnKey??null,
     cls:document.activeElement.className}));
   console.log("FIND_CONTRIBUTOR_RETURN",JSON.stringify({width,mode,actual,returned}));
   assert.ok(await expected.evaluate(e=>e===document.activeElement),JSON.stringify({width,mode,actual}));
   if(mode==="removed")assert.equal(await pick("Verify release files").count(),0);
   assert.equal(returned,1);
   assert.ok(calls.every(d=>["catalog","discover","knowledge"].includes(d.action)));
 }finally{held.resolve();duplicate.resolve();}
});

for(const width of [320,1180])for(const mode of ["stationary","newer focus"])
test("Find contributor · Back from Find everything "+mode+" at "+width,async t=>{
 const {p,panel,directory,find,pick,button,calls,state}=await mount(t,width,760,false,false,15000);
 await directory();await find();await pick("Sam Ray").press("Enter");
 await button("Published references").press("Enter");
 await pick("Release helper").waitFor();
 const everything=button("Find everything");
 await everything.press("Enter");
 const search=panel.getByLabel("Find in Studio",{exact:true});
 await search.waitFor();assert.ok(await search.evaluate(e=>e===document.activeElement));
 await pick("Release calendar").waitFor();
 const held=Promise.withResolvers(),started=Promise.withResolvers(),duplicate=Promise.withResolvers();
 t.after(()=>{held.resolve();duplicate.resolve();});
 let returned=0;
 state.hook=async data=>{
   if(data.action==="discover"&&data.author==="sam"){
     returned++;
     if(returned===1){started.resolve();await held.promise;}
     else await duplicate.promise;
   }
 };
 const close=button("Close Apps");
 try{
   await button("Back").press("Enter");await started.promise;
   if(mode==="newer focus"){await close.focus();assert.ok(await close.evaluate(e=>e===document.activeElement));}
   held.resolve();await pick("Release helper").waitFor();await everything.waitFor();
   await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
   const actual=await p.evaluate(()=>({text:document.activeElement.textContent,key:document.activeElement.dataset.returnKey??null,
     cls:document.activeElement.className}));
   console.log("FIND_EVERYTHING_RETURN",JSON.stringify({width,mode,actual,returned}));
   assert.ok(await (mode==="newer focus"?close:everything).evaluate(e=>e===document.activeElement),JSON.stringify({width,mode,actual}));
   assert.equal(returned,1);
   assert.deepEqual(calls.filter(d=>d.author).at(-1),{action:"discover",query:"",cursor:0,author:"sam",kinds:["method","tool","note"]});
   assert.ok(calls.every(d=>["catalog","discover","knowledge"].includes(d.action)));
 }finally{held.resolve();duplicate.resolve();}
});

for(const launcherKind of ["evidence","published"])for(const mode of ["stationary","newer focus"])
test("Find contributor · formerly visible launcher restores after narrow resize "+launcherKind+" "+mode,async t=>{
 const {resizeViewport}=require("./support/draft_reader.cjs");
 const {p,panel,directory,find,pick,button,rows,calls,state}=await mount(t,1180,760,false,false,15000);
 const person=rows.find(r=>r.id==="sam");
 person.evidence=[...person.evidence,{reference:"method:2",title:"Verify release files",status:"checked",checks:1,uses:0,version:1}];
 await directory();await find();await pick("Sam Ray").press("Enter");
 await panel.getByText("Verified shared work",{exact:true}).waitFor();
 const published=launcherKind==="published",key=published?"published-references":JSON.stringify(["evidence","method:2",1]);
 const launcher=published?button("Published references"):pick("Verify release files");
 const placement=locator=>locator.evaluate(async el=>{
   const {elementPlacement}=await import("/ui.js"),{rect,full}=elementPlacement(el);
   return {focused:el===document.activeElement,full,hit:el.contains(document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2)),
     scroll:el.closest(".ap-scroll").scrollTop,rect:[rect.top,rect.bottom]};
 });
 await launcher.focus();const before=await placement(launcher);
 assert.ok(before.focused&&before.full&&before.hit,JSON.stringify(before));
 await launcher.press("Enter");
 if(published)await pick("Release helper").waitFor();else await panel.getByText("Current text for method:2",{exact:true}).waitFor();
 await resizeViewport(p,320,240);
 const held=Promise.withResolvers(),started=Promise.withResolvers(),duplicate=Promise.withResolvers();
 t.after(()=>{held.resolve();duplicate.resolve();});
 let returned=0;
 state.hook=async data=>{
   if(data.action==="discover"&&data.query==="sam"&&data.kinds?.includes("person")){
     returned++;
     if(returned===1){started.resolve();await held.promise;}
     else await duplicate.promise;
   }
 };
 // Observe the freshly rendered current result before the return handoff
 // scrolls it into view. Never change the pane or focus from this observer.
 await p.evaluate(async key=>{
   const {elementPlacement}=await import("/ui.js"),host=document.querySelector(".apps-host");
   window.contributorReturnClipped=null;
   const observer=new MutationObserver(()=>{
     const el=[...host.querySelectorAll("[data-return-key]")].find(x=>x.dataset.returnKey===key);
     if(!el||!el.getClientRects().length)return;
     const {rect,full}=elementPlacement(el);
     window.contributorReturnClipped={full,hit:el.contains(document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2)),
       scroll:el.closest(".ap-scroll").scrollTop,rect:[rect.top,rect.bottom]};
     observer.disconnect();
   });
   observer.observe(host,{childList:true,subtree:true});
 },key);
 const close=button("Close Apps");
 try{
   await button("Back").press("Enter");await started.promise;
   if(mode==="newer focus"){await close.focus();assert.ok(await close.evaluate(e=>e===document.activeElement));}
   held.resolve();await launcher.waitFor();
   await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
   const clipped=await p.evaluate(()=>window.contributorReturnClipped),after=await placement(launcher);
   console.log("FIND_CONTRIBUTOR_RESIZE_RETURN",JSON.stringify({launcherKind,mode,before,clipped,after,returned}));
   assert.ok(clipped&&!clipped.full,"Freshly rendered target must actually need a reveal: "+JSON.stringify(clipped));
   if(mode==="stationary")assert.ok(after.focused&&after.full&&after.hit,JSON.stringify(after));
   else assert.ok(await close.evaluate(e=>e===document.activeElement));
   assert.equal(returned,1);
   assert.ok(calls.every(d=>["catalog","discover","knowledge"].includes(d.action)));
 }finally{held.resolve();duplicate.resolve();}
});

for(const width of [320,1180])for(const mode of ["parked","stationary","newer"])test("Find field · resize respects current reader "+width+" "+mode,async t=>{
 const {wheelReader}=require("./support/draft_reader.cjs");
 const {p,panel,directory,find,pick,search,calls}=await mount(t,width,430,false,false,15000);
 const sample=()=>search.evaluate(async el=>{
   const {elementPlacement}=await import("/ui.js");
   await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
   const reader=el.closest(".ap-scroll"),rect=elementPlacement(el),active=document.activeElement,current=elementPlacement(active);
   return {focus:el===active,visible:rect.visible,full:rect.full,hit:el.contains(document.elementFromPoint(rect.rect.x+rect.rect.width/2,rect.rect.y+rect.rect.height/2)),scroll:reader.scrollTop,max:reader.scrollHeight-reader.clientHeight,aperture:reader.clientHeight,
     active:active===el?"search":active.closest(".ap-row")?.textContent,currentFull:current?.full,
     currentHit:active.contains(document.elementFromPoint(current.rect.x+current.rect.width/2,current.rect.y+current.rect.height/2)),
     value:el.value,selection:[el.selectionStart,el.selectionEnd,el.selectionDirection]};
 });
 await directory();await find();await pick("Release helper").waitFor();
 await search.focus();await search.evaluate(el=>el.setSelectionRange(1,4,"backward"));
 const start=await sample();assert.ok(start.focus&&start.full&&start.hit,JSON.stringify(start));
 if(mode!=="stationary"){
   const pane=panel.locator(".ap-scroll");await wheelReader(p,pane,10000);
   const parked=await sample();assert.ok(parked.focus&&!parked.visible&&parked.scroll>0,JSON.stringify(parked));
 }
 const newer=mode==="newer"?panel.locator(".ap-row").last():null;
 if(newer){await newer.focus();assert.ok(await newer.evaluate(el=>el===document.activeElement));}
 const pane=panel.locator(".ap-scroll");
 const landmark=mode==="parked"?await panel.locator(".ap-row").nth(await panel.locator(".ap-row").evaluateAll(rows=>{
   const pane=rows[0].closest(".ap-scroll").getBoundingClientRect(),middle=pane.top+pane.height/2;
   const distances=rows.map(e=>{const r=e.getBoundingClientRect();return r.bottom<=pane.top||r.top>=pane.bottom?Infinity:Math.max(0,r.top-middle,middle-r.bottom);});
   return distances.indexOf(Math.min(...distances));
 })).elementHandle():null;
 const mark=async()=>landmark?.evaluate(async e=>{
   const {elementPlacement}=await import("/ui.js"),r=elementPlacement(e);
   const y=(Math.max(r.rect.top,r.clip.top)+Math.min(r.rect.bottom,r.clip.bottom))/2;
   const x=(Math.max(r.rect.left,r.clip.left)+Math.min(r.rect.right,r.clip.right))/2;
   const pane=e.closest(".ap-scroll"),offset=r.rect.top-pane.getBoundingClientRect().top;
   return {connected:e.isConnected,visible:r.visible,hit:e.contains(document.elementFromPoint(x,y)),text:e.textContent,
     offset,contentOffset:offset+pane.scrollTop};
 });
 const before=await sample(),beforeMark=await mark(),count=calls.length;
 assert.ok(before.value==="release"&&before.currentFull=== (mode!=="parked"),JSON.stringify(before));
 if(landmark)assert.ok(beforeMark.connected&&beforeMark.visible&&beforeMark.hit,JSON.stringify(beforeMark));
 if(mode==="parked")assert.ok(before.focus&&!before.visible&&before.scroll>0,JSON.stringify(before));
 await p.setViewportSize({width,height:410});
 const after=await sample(),afterMark=await mark();
 console.log("FIND_FIELD_RESIZE",JSON.stringify({width,mode,before,after,beforeMark,afterMark}));
 assert.equal(after.active,before.active);assert.equal(after.focus,before.focus);
 assert.equal(after.value,before.value);assert.deepEqual(after.selection,before.selection);assert.equal(calls.length,count);
 if(mode==="parked"){
   // Native layout anchoring may retain the raw scroll offset (WebKit)
   // or compensate for the exact content's fractional reflow (Chromium).
   // Both keep this same visible, hittable reader landmark; neither may
   // scroll back to the offscreen input. Bound the measured layout change
   // by the actual aperture change, independent of the scroll offset.
   const layoutDelta=afterMark.contentOffset-beforeMark.contentOffset;
   const apertureDelta=Math.abs(after.aperture-before.aperture);
   const clamp=y=>Math.max(0,Math.min(after.max,y));
   const raw=clamp(before.scroll),anchored=clamp(before.scroll+layoutDelta);
   assert.ok(Math.abs(layoutDelta)<=apertureDelta+1,JSON.stringify({before,after,beforeMark,afterMark}));
   assert.ok(!after.visible&&after.scroll>=Math.min(raw,anchored)-1&&after.scroll<=Math.max(raw,anchored)+1,
      JSON.stringify({before,after,raw,anchored}));
   assert.ok(afterMark.connected&&afterMark.visible&&afterMark.hit&&afterMark.text===beforeMark.text&&
      Math.abs(afterMark.offset-beforeMark.offset)<=Math.abs(layoutDelta)+Math.abs(raw-before.scroll)+1,
      JSON.stringify({beforeMark,afterMark,layoutDelta}));
   // A new edit, rather than resizing or passive reading, resumes editing.
   await p.keyboard.insertText("X");
   const editing=await sample();assert.ok(editing.focus&&editing.full&&editing.hit&&editing.value==="rXase",JSON.stringify(editing));
 }
 else assert.ok(after.currentFull&&after.currentHit,JSON.stringify(after));
 if(newer)assert.ok(await newer.evaluate(el=>el===document.activeElement));
 assert.ok(calls.every(c=>["catalog","discover","knowledge"].includes(c.action)));
});

for(const [width,scale] of [[320,2],[568,2],[1180,1]])test("Find tools and skills retain visible exact title endings "+width+" "+scale+"×",async t=>{
 const {p,panel,directory,find,pick,rows,calls}=await mount(t,width,760);
 const {rasterChange}=require("./support/static_raster.cjs");
 const titles=["Review workspace release validation and verification for staging","Review workspace release validation and verification for production"];
 // Same exact metadata and different authored title suffixes; no tool opened.
 const existing=rows.find(r=>r.kind==="tool");
 rows.splice(0,rows.length,...titles.map((title,i)=>({...existing,id:"tool:"+(20+i),reference:"tool:"+(20+i),title,
   description:"Read-only fictional release review",skill:true,version:1,checks:0,uses:0})),
   {...existing,id:"tool:22",reference:"tool:22",title:"Release checklist",description:"Read-only fictional release review",skill:true});
 await directory();await panel.getByLabel("Filter results").selectOption({label:"Tools & skills"});await find("release");
 for(const title of [...titles,"Release checklist"])await pick(title).waitFor();
 if(scale===2)await panel.locator(".ap-list").evaluate(box=>{const nodes=[box,...box.querySelectorAll("*")],sizes=nodes.map(el=>[el,parseFloat(getComputedStyle(el).fontSize)]);for(const [el,size] of sizes)if(Number.isFinite(size))el.style.setProperty("font-size",size*2+"px","important");});
 const measured=[];
 for(const title of titles){
   const row=pick(title),name=row.locator("strong");await row.focus();await name.scrollIntoViewIfNeeded();
   const info=await name.evaluate(el=>{
     const row=el.closest("button"),body=row.closest(".ap-scroll"),n=el.firstChild,word=el.textContent.split(" ").at(-1),r=el.getBoundingClientRect(),clip=body.getBoundingClientRect();
     const glyphs=[];for(let i=n.length-word.length;i<n.length;i++){
       const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);const b=q.getBoundingClientRect();
       glyphs.push({c:n.data[i],left:b.left-r.left,right:b.right-r.left,top:b.top-r.top,bottom:b.bottom-r.top,w:b.width,h:b.height,
         full:b.width>0&&b.height>0&&b.left>=r.left-.5&&b.right<=r.right+.5&&b.top>=Math.max(r.top,clip.top)-.5&&b.bottom<=Math.min(r.bottom,clip.bottom)+.5&&row.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2))});
     }
     return {text:el.textContent,clamp:getComputedStyle(el).webkitLineClamp,copyWidth:el.parentElement.clientWidth,copyFont:parseFloat(getComputedStyle(el.parentElement).fontSize),height:r.height,line:parseFloat(getComputedStyle(el).lineHeight),glyphs,focus:row===document.activeElement,overflow:body.scrollWidth>body.clientWidth};
   });
   const image=await name.screenshot({animations:"disabled",caret:"hide",scale:"css"});
   const saved=await name.getAttribute("style");await name.evaluate(e=>e.style.setProperty("color","transparent","important"));
   const blank=await name.screenshot({animations:"disabled",caret:"hide",scale:"css"});
   await name.evaluate((e,s)=>s===null?e.removeAttribute("style"):e.setAttribute("style",s),saved);
   const ink=[];
   for(const g of info.glyphs){
     const d=await rasterChange(p,image,blank,{left:Math.floor(g.left),right:Math.ceil(g.right),top:Math.floor(g.top),bottom:Math.ceil(g.bottom)});
     ink.push({c:g.c,changed:d.insideChanged,max:d.insideMaxRGB});
   }
   measured.push({title,info,ink,image});
   assert.ok((await row.locator(".ap-copy small").evaluateAll(nodes=>nodes.map(el=>getComputedStyle(el).webkitLineClamp))).every(n=>n==="3"));
 }
 const oldVisual=await rasterChange(p,measured[0].image,measured[1].image);
 console.log("FIND_TOOL_TITLE_INK",JSON.stringify({width,scale,oldVisual,rows:measured.map(({image,...m})=>m)}));
 for(const m of measured){
   assert.ok(m.info.focus&&!m.info.overflow);
   assert.ok(m.info.glyphs.every(g=>g.full)&&m.ink.every(g=>g.changed>0&&g.max>2),"Complete actual suffix glyph ink: "+JSON.stringify(m.info));
 }
 const ordinary=await pick("Release checklist").locator("strong").evaluate(e=>({height:e.getBoundingClientRect().height,line:parseFloat(getComputedStyle(e).lineHeight)}));
 assert.ok(ordinary.height<=2*ordinary.line+.5);
 assert.ok(calls.every(c=>["catalog","discover"].includes(c.action)));assert.equal(calls.filter(c=>c.action==="discover").length,1);
});

// Detached local Studio routes with synthetic reader records; never invoke an app.
for(const [width,height,scale] of [[320,180,2],[568,118,2],[568,180,2],[320,240,2],[1180,340,1]])for(const dir of ["ltr","rtl"])
test("Author references explicit search aperture "+[width,height,scale,dir].join(" "),async t=>{
 const {p,panel,directory,find,pick,button,calls}=await mount(t,width,760,false,false,15000);
 await directory();await find();await pick("Sam Ray").press("Enter");
 await panel.getByText("Verified shared work").waitFor();await button("Open profile").press("Enter");
 const launch=p.locator("#profile-methods");await launch.waitFor();
 await p.evaluate(({dir,scale})=>{
  document.documentElement.dir=dir;
  const sheet=[...document.styleSheets].find(s=>s.href?.endsWith("/apps.css"));
  sheet.insertRule(".ap-panel .ap-btn{font-size:"+(14*scale)+"px!important}",sheet.cssRules.length);
  sheet.insertRule(".ap-panel .ap-top h2{font-size:"+(17*scale)+"px!important}",sheet.cssRules.length);
  sheet.insertRule(".ap-panel .ap-search input{font-size:"+(16*scale)+"px!important}",sheet.cssRules.length);
  sheet.insertRule(".ap-panel .ap-search select{font-size:"+(14*scale)+"px!important}",sheet.cssRules.length);
 },{dir,scale});
 await p.setViewportSize({width,height});
 await launch.scrollIntoViewIfNeeded();await launch.press("Enter");
 const input=panel.getByLabel("Search published references",{exact:true});await input.waitFor();
 const sample=()=>input.evaluate(async e=>{
  const {elementPlacement}=await import("/ui.js"),a=elementPlacement(e),r=a.rect,body=e.closest(".ap-scroll");
  return {focus:e===document.activeElement,full:a.full,visible:a.visible,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),rect:r.toJSON(),clip:a.clip,scroll:body.scrollTop,aperture:body.clientHeight,max:body.scrollHeight-body.clientHeight};
 });
 const immediate=await sample();await pick("Release helper").waitFor();await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const settled=await sample();console.log("AUTHOR_SEARCH_APERTURE",JSON.stringify({width,height,scale,dir,immediate,settled}));
 assert.ok(immediate.focus&&immediate.full&&immediate.hit&&settled.focus&&settled.full&&settled.hit,JSON.stringify({immediate,settled}));
 assert.ok(settled.aperture>=settled.rect.height,JSON.stringify(settled));
 if(height>=240)assert.deepEqual([immediate.scroll,settled.scroll],[0,0]);
 else assert.ok(immediate.scroll>0&&settled.scroll===immediate.scroll,JSON.stringify({immediate,settled}));
 assert.equal(await input.inputValue(),"");
 assert.ok(calls.every(d=>["catalog","discover","knowledge"].includes(d.action)),JSON.stringify(calls));
 assert.deepEqual(calls.filter(d=>d.author).at(-1),{action:"discover",query:"",cursor:0,author:"sam",kinds:["method","tool","note"]});
});

// A genuinely newer result reader can still be on an already-loaded page
// when an append invalidates that page. It needs a current neutral recovery
// action, without reclaiming newer persistent search/Close or retrying itself.
for(const width of [320,1180])for(const mode of ["restart result","definite result","restart search","restart close","append result","temporary result"])
test("Find append invalidation · newer current reader "+width+" "+mode,async t=>{
 const {p,panel,directory,find,pick,button,search,rows,calls,state}=await mount(t,width,640,false,false,15000);
 const held=Promise.withResolvers(),started=Promise.withResolvers(),cursor=2**52+12;
 t.after(()=>held.resolve({items:[],next:null}));
 state.hook=data=>{
   if(data.action!=="discover"||data.query!=="release")return;
   if(data.cursor===cursor){started.resolve();return held.promise;}
   return {items:rows.slice(1,3),next:cursor,truncated:true};
 };
 await directory();await find();
 const old=pick(rows[2].title),more=button("Show more");await old.waitFor();await more.waitFor();
 await more.press("Enter");await started.promise;
 const status=panel.getByRole("status").filter({hasText:/Loading/});await status.waitFor();
 assert.ok(await status.evaluate(e=>e===document.activeElement));
 // Native Shift+Tab from the parked notice returns to the last old
 // result, without activating it or issuing another discover read.
 await p.keyboard.press("Shift+Tab");
 assert.ok(await old.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 const prior=await old.elementHandle();
 const stateOf=locator=>locator.evaluate(async e=>{
   const {elementPlacement}=await import("/ui.js"),place=elementPlacement(e),r=e.getBoundingClientRect();
   return {focus:e===document.activeElement,keyboard:e.matches(":focus-visible"),visible:place?.full,
     hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),scroll:e.closest(".ap-scroll")?.scrollTop??null};
 });
 const before=await stateOf(old);assert.ok(before.focus&&before.keyboard&&before.visible&&before.hit,JSON.stringify(before));
 const close=button("Close Apps");
 if(mode==="restart search"){await search.focus();await search.evaluate(e=>e.setSelectionRange(2,5,"backward"));}
 if(mode==="restart close")await close.focus();
 held.resolve(mode.startsWith("restart")?{restart:"Search order changed. Start again from the first page.",items:[],next:null}:
   mode==="definite result"?{syntheticChangedRead:true}:mode==="temporary result"?{syntheticReadFailure:true}:{items:rows.slice(3,4),next:null});
 const target=mode.startsWith("restart")?button("Start from the first page"):
   mode==="append result"?pick(rows[3].title):button("Try again");
 await target.waitFor();
 const owner=mode==="restart search"?search:mode==="restart close"?close:
   mode==="append result"||mode==="temporary result"?old:target;
 const after=await stateOf(owner),connected=await prior.evaluate(e=>e.isConnected);
 console.log("FIND_APPEND_RETIRING_READER",JSON.stringify({width,mode,before,after,connected}));
 assert.ok(after.focus&&after.visible&&after.hit,JSON.stringify(after));
 if(mode.startsWith("restart")||mode==="definite result"){assert.equal(connected,false);assert.equal(await panel.locator(".ap-row").count(),0);}
 else assert.ok(connected);
 if(mode==="restart search")assert.deepEqual(await search.evaluate(e=>[e.selectionStart,e.selectionEnd,e.selectionDirection]),[2,5,"backward"]);
 assert.equal(await search.inputValue(),"release");
 assert.deepEqual(calls.filter(d=>d.action==="discover").map(d=>d.cursor),[0,cursor]);
 assert.ok(calls.every(d=>["catalog","discover"].includes(d.action)));
});

// An unrelated app catalog revision rechecks the settled public reference.
// Current header navigation and the newer external chat draft are not that
// source read; neither should surrender its exact focus to the heading.
for(const width of [320,1180])for(const mode of ["Back","Close Apps","Expand app","retired","newer during read"])
test("Find settled reference passive revision · "+width+" "+mode,async t=>{
 const {p,panel,directory,find,pick,button,state,rows,calls}=await mount(t,width,640,false,true,15000);
 await directory();await find();
 const result=pick("Release timing"),reading=panel.getByText("Current text for knowledge:4",{exact:true});
 await result.press("Enter");await reading.waitFor();
 const heading=panel.locator(".ap-heading"),initial=button(["retired","newer during read"].includes(mode)?"Back":mode);
 // Native Tab or Shift+Tab from the focused heading visits the exact
 // current header action without activating Back, Close or Expand.
 assert.ok(await heading.evaluate(e=>e===document.activeElement));
 if(["Back","retired","newer during read"].includes(mode))await p.keyboard.press("Shift+Tab");
 else for(let i=0;i<3&&!await initial.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Tab");
 const geometry=loc=>loc.evaluate(async e=>{
   const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),r=e.getBoundingClientRect();
   return {focus:e===document.activeElement,keyboard:e.matches(":focus-visible"),full:g?.full,
     hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),key:e.dataset.panelControl??null};
 });
 const prior=await geometry(initial);assert.ok(prior.focus&&prior.keyboard&&prior.full&&prior.hit,JSON.stringify(prior));
 const old=await initial.elementHandle(),held=Promise.withResolvers(),started=Promise.withResolvers();
 t.after(()=>held.resolve());state.knowledgeRead=key=>{if(key==="knowledge:4"){started.resolve();return held.promise;}};
 const count=calls.filter(c=>c.action==="knowledge").length;
 state.appRevision++;const tick=p.clock.fastForward(16000);await started.promise;
 const during=await geometry(initial);
 let owner=initial;
 if(mode==="newer during read"){owner=button("Close Apps");await owner.focus();assert.ok((await geometry(owner)).focus);}
 if(mode==="retired")rows.splice(rows.findIndex(row=>row.reference==="knowledge:4"),1);
 held.resolve();await tick;
 if(mode==="retired"){await panel.getByText(/changed or is no longer available/).waitFor();assert.equal(await reading.count(),0);}
 else await reading.waitFor();
 await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
 const after=await geometry(owner),retired=await old.evaluate(e=>!e.isConnected);
 console.log("FIND_SETTLED_REFERENCE_HEADER",JSON.stringify({width,mode,prior,during,after,retired}));
 assert.ok(retired&&during.focus&&during.keyboard&&during.full&&during.hit&&after.focus&&after.full&&after.hit,JSON.stringify({prior,during,after,retired}));
 assert.equal(calls.filter(c=>c.action==="knowledge").length,count+1);
 assert.ok(calls.every(c=>["catalog","discover","knowledge"].includes(c.action)));
});

test("Find settled reference passive revision · newer docked draft remains focused",async t=>{
 const {p,panel,find,pick,state,calls}=await mount(t,1320,856,false,true,15000);
 await p.locator('#branches [data-member="sam"]').click();await p.locator("#send .apps-add").click();await p.locator(".apps-browse").click();
 await find();await pick("Release timing").press("Enter");
 const reading=panel.getByText("Current text for knowledge:4",{exact:true});await reading.waitFor();
 const draft=p.locator("#draft");await draft.fill("Keep this exact fictional draft.");await draft.focus();
 await draft.evaluate(e=>e.setSelectionRange(2,8,"backward"));
 const stateOf=()=>draft.evaluate(e=>({focus:e===document.activeElement,value:e.value,start:e.selectionStart,end:e.selectionEnd,direction:e.selectionDirection}));
 const before=await stateOf();assert.ok(before.focus);
 const held=Promise.withResolvers(),started=Promise.withResolvers();t.after(()=>held.resolve());
 state.knowledgeRead=key=>{if(key==="knowledge:4"){started.resolve();return held.promise;}};
 const count=calls.filter(c=>c.action==="knowledge").length;
 state.appRevision++;const tick=p.clock.fastForward(16000);await started.promise;
 const during=await stateOf();held.resolve();await tick;await reading.waitFor();
 await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
 const after=await stateOf();console.log("FIND_SETTLED_REFERENCE_DRAFT",JSON.stringify({before,during,after}));
 assert.deepEqual(during,before);assert.deepEqual(after,before);
 assert.equal(calls.filter(c=>c.action==="knowledge").length,count+1);assert.ok(calls.every(c=>["catalog","discover","knowledge"].includes(c.action)));
});

// Exact literal search queries against fictional published reference labels.
// Never open or invoke the returned references.
function unicodeReferenceRows(query,guest=false){
 const make=(id,title)=>guest?{id,app:id,kind:"app",title,name:title,provider:"Synthetic",revision:"r1",enabled:true,native:false}:
  {id:"note:"+id,kind:"note",title,description:"Fictional "+id,author:"sam"};
 const ordinary=make("ordinary","Review"),marked=make("marked","\ufeffReview");
 return query==="\ufeff"?[marked]:query==="\ufeffReview"?[marked,ordinary]:[ordinary,marked];
}
for(const [width,guest] of [[320,false],[1180,true]])test("Find exact Python whitespace and FEFF query · "+width,async t=>{
 const {p,panel,search,directory,calls,state}=await mount(t,width,760,guest,false,12000);
 state.hook=d=>d.action==="discover"?{items:unicodeReferenceRows(d.query,guest),next:null}:null;
 await directory();await search.waitFor();
 for(const [raw,query] of [["\ufeffReview","\ufeffReview"],["Review","Review"],["\u0085Review\u0085","Review"],["\ufeff","\ufeff"]]){
  const before=calls.filter(d=>d.action==="discover").length;
  await search.fill(raw);await search.press("Enter");
  await p.waitForFunction(n=>document.querySelectorAll(".ap-panel .ap-row strong").length===n,unicodeReferenceRows(query,guest).length);
  assert.equal(await search.inputValue(),raw);assert.ok(await search.evaluate(e=>e===document.activeElement));
  assert.deepEqual(await panel.locator(".ap-row strong").allTextContents(),unicodeReferenceRows(query,guest).map(r=>r.title));
  assert.deepEqual(calls.filter(d=>d.action==="discover").slice(before).map(d=>d.query),[query]);
 }
 const before=calls.filter(d=>d.action==="discover").length;
 await search.fill("\u0085");await search.press("Enter");await panel.getByText("Release calendar",{exact:true}).waitFor();
 assert.equal(await search.inputValue(),"\u0085");assert.equal(calls.filter(d=>d.action==="discover").length,before);
 assert.equal(calls.filter(d=>d.action==="catalog").at(-1).query,"");
 assert.ok(calls.every(d=>["catalog","discover"].includes(d.action)),JSON.stringify(calls));
});
test("Published reference author search retains exact FEFF and blank NEL query",async t=>{
 const {p,panel,directory,find,pick,button,calls,state}=await mount(t,1180,760,false,false,12000);
 await directory();await find();await pick("Sam Ray").press("Enter");
 await panel.getByText("Verified shared work").waitFor();await button("Open profile").press("Enter");
 const launch=p.locator("#profile-methods");await launch.waitFor();
 state.hook=d=>d.action==="discover"&&d.author?{items:unicodeReferenceRows(d.query),next:null}:null;
 await launch.press("Enter");const search=panel.getByLabel("Search published references",{exact:true});await search.waitFor();
 await p.waitForFunction(()=>document.querySelectorAll(".ap-panel .ap-row strong").length===2);
 for(const [raw,query] of [["\ufeffReview","\ufeffReview"],["\u0085",""]]){
  await search.fill(raw);await search.press("Enter");await p.waitForFunction(()=>document.querySelectorAll(".ap-panel .ap-row strong").length===2);
  assert.equal(await search.inputValue(),raw);
  assert.deepEqual(await panel.locator(".ap-row strong").allTextContents(),unicodeReferenceRows(query).map(r=>r.title));
 }
 assert.deepEqual(calls.filter(d=>d.author).map(d=>[d.author,d.query,d.kinds]),
  ["","\ufeffReview",""].map(query=>["sam",query,["method","tool","note"]]));
 assert.ok(calls.every(d=>["catalog","discover","knowledge"].includes(d.action)),JSON.stringify(calls));
});

for(const width of [320,1180])for(const [mode,raw,expected,action] of [
 ["leading FEFF","\ufeffrelease","\ufeffrelease","discover"],
 ["trailing FEFF","release\ufeff","release\ufeff","discover"],
 ["FEFF alone","\ufeff","\ufeff","discover"],
 ["NEL edges","\u0085release\u0085","release","discover"],
 ["NEL alone","\u0085","","catalog"],
 ["ordinary spaces"," release ","release","discover"]
])test("Apps search exact Python edge normalization "+width+" "+mode,async t=>{
 const {p,panel,directory,search,pick,state,calls}=await mount(t,width,640,false,true);
 state.hook=data=>{
  if(data.action==="discover")return {items:state.rows.slice(0,1),next:null,truncated:false};
  if(data.action==="catalog")return {items:[state.app],next:null,pins:[],discover:true};
 };
 await directory();await pick(state.app.name).waitFor();
 const n=calls.length;await search.focus();await p.keyboard.insertText(raw);
 assert.equal(await search.inputValue(),raw);await p.clock.fastForward(260);
 await p.waitForFunction(()=>document.querySelector(".apps-host .ap-row"));
 const observed=calls.slice(n);
 console.log("APPS_EDGE",JSON.stringify({width,mode,raw,observed}));
 assert.deepEqual(observed.map(d=>[d.action,d.query]),[[action,expected]]);
 assert.equal(await search.inputValue(),raw);
 assert.ok(calls.every(d=>["catalog","discover"].includes(d.action)));
});

for(const width of [320,1180])for(const [mode,raw,error] of [
 ["raw VT","\x0brelease","Use plain text for search."],
 ["raw FF","release\x0c","Use plain text for search."],
 ["raw limit"," "+"R".repeat(160),"Use up to 160 characters."]
])test("Apps search raw validation before normalization "+width+" "+mode,async t=>{
 const {p,panel,directory,search,pick,state,calls}=await mount(t,width,640,false,true);
 state.hook=d=>d.action==="discover"?{items:state.rows.slice(0,1),next:null,truncated:false}:null;
 await directory();await pick(state.app.name).waitFor();
 const n=calls.length;await search.focus();await p.keyboard.insertText(raw);
 assert.equal(await search.inputValue(),raw);await p.clock.fastForward(260);
 const status=panel.getByText(error,{exact:true});
 console.log("APPS_RAW_VALIDATION",JSON.stringify({width,mode,raw,calls:calls.slice(n),status:await status.count()}));
 assert.equal(await status.count(),1);assert.equal(calls.length,n);
 assert.equal(await panel.locator(".ap-row").count(),0);assert.ok(await search.evaluate(e=>e===document.activeElement));
 await search.selectText();await p.keyboard.insertText(" release ");await p.clock.fastForward(260);
 await pick(state.rows[0].title).waitFor();assert.deepEqual(calls.slice(n).map(d=>[d.action,d.query]),[["discover","release"]]);
});

for(const width of [320,1180])for(const mode of ["same kind","different kind","authored suffix","unique ordinary"])
test("Find person precise evidence row identity "+width+" "+mode,async t=>{
 const {p,panel,directory,find,pick,button,calls,state}=await mount(t,width,720,false,false,12000);
 const ids=mode==="authored suffix"?["tool:1","tool:9","method:2"]:["tool:1",mode==="different kind"?"method:2":"tool:9"],title="Identical published evidence";
 const titles=ids.map((id,i)=>mode==="unique ordinary"?"Distinct public evidence "+i:mode==="authored suffix"&&i===2?"Reference tool:1 "+title:title);
 for(const [index,id] of ids.entries()){
  let row=state.rows.find(r=>r.id===id);
  if(!row){row={...state.rows.find(r=>r.id==="tool:1"),id,reference:id};state.rows.push(row);}
  Object.assign(row,{title:titles[index],status:"checked",checks:2,uses:0,version:"3",author:"sam",byline:"Sam Ray",
   description:"Exact public evidence "+index});
 }
 state.knowledgeDetails=Object.fromEntries(ids.map((id,i)=>[id,{published:true,status:"checked",checks:2,uses:0,version:"3",revision:3,
  body:"Current distinct public evidence "+i, ...(id.startsWith("tool:")?{release:"peer:"+id.split(":")[1]+":3",state:"approved"}:{})}]));
 state.rows.find(r=>r.id==="sam").evidence=ids.map((reference,i)=>({reference,title:titles[i],status:"checked",checks:2,uses:0,version:"3"}));
 await directory();await find();await pick("Sam Ray").press("Enter");await panel.getByText("Verified shared work",{exact:true}).waitFor();
 const rows=panel.locator(".ap-row");await rows.nth(ids.length-1).waitFor();
 assert.deepEqual(await rows.evaluateAll(els=>els.map(e=>JSON.parse(e.dataset.returnKey))),ids.map(id=>["evidence",id,"3"]));
 const labels=await rows.allInnerTexts(),snapshots=[];
 for(let i=0;i<ids.length;i++)snapshots.push(await rows.nth(i).ariaSnapshot());
 if(mode==="unique ordinary")assert.equal(await rows.locator("bdi.ap-kind").count(),0);
 else{
  await p.evaluate(scale=>{
   const root=document.querySelector(".ap-panel"),els=[root,...root.querySelectorAll("*")].filter(e=>e instanceof HTMLElement);
   const sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  },width===320?2:3);
  for(let i=0;i<ids.length;i++){
   const marker=rows.nth(i).locator("bdi.ap-kind");await marker.scrollIntoViewIfNeeded();
   const placement=await marker.evaluate(async e=>{
    const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),r=document.createRange();r.selectNodeContents(e);
    const pieces=[...r.getClientRects()].filter(p=>p.width>0&&p.height>0);
    return {pieces:pieces.length,inside:pieces.every(p=>p.left>=g.clip.left-1&&p.right<=g.clip.right+1&&p.top>=g.clip.top-1&&p.bottom<=g.clip.bottom+1),hit:pieces.every(p=>e.closest("button").contains(document.elementFromPoint(p.x+p.width/2,p.y+p.height/2)))};
   });assert.ok(placement.pieces>0&&placement.inside&&placement.hit,JSON.stringify(placement));
  }
 }
 for(let i=0;i<ids.length;i++){
  await rows.nth(i).focus();await p.keyboard.press("Enter");await panel.getByText("Current distinct public evidence "+i,{exact:true}).waitFor();
  await button("Back").click();await panel.getByText("Verified shared work",{exact:true}).waitFor();await rows.nth(ids.length-1).waitFor();
 }
 const reads=calls.filter(d=>d.action==="knowledge").map(d=>d.key);
 console.log("FIND_PERSON_EVIDENCE",JSON.stringify({width,mode,labels,snapshots,reads}));
 assert.deepEqual(reads,ids);assert.equal(new Set(labels).size,ids.length);assert.equal(new Set(snapshots).size,ids.length);
 if(mode!=="unique ordinary")assert.ok(ids.every((id,i)=>labels[i].includes(id)&&snapshots[i].includes(id)));
 else assert.ok(ids.every((id,i)=>!labels[i].includes(id)&&!snapshots[i].includes(id)));
 assert.ok(calls.every(d=>["catalog","discover","knowledge"].includes(d.action)));
});

for(const [width,scale] of [[320,1],[320,2],[1180,2]])for(const dir of ["ltr","rtl"])
test("Find person exact evidence title tail "+width+" "+scale+"x "+dir,async t=>{
 const {p,panel,directory,find,pick,calls,state}=await mount(t,width,720,false,false,12000);
 const ids=["tool:1","tool:9","tool:12"],prefix="Release verification and repeatable inventory comparison for the regional engineering team ";
 const titles=[prefix+"A",prefix+"B","Short evidence"];
 assert.ok(titles.every(s=>[...s].length<=100));
 for(const [i,id] of ids.entries()){
  let row=state.rows.find(r=>r.id===id);
  if(!row){row={...state.rows.find(r=>r.id==="tool:1"),id,reference:id};state.rows.push(row);}
  Object.assign(row,{title:titles[i],status:"checked",checks:2,uses:0,version:"3",author:"sam",byline:"Sam Ray",description:"Fictional verified evidence "+i});
 }
 state.rows.find(r=>r.id==="sam").evidence=ids.map((reference,i)=>({reference,title:titles[i],status:"checked",checks:2,uses:0,version:"3"}));
 await directory();await find();await pick("Sam Ray").press("Enter");
 await panel.getByText("Verified shared work",{exact:true}).waitFor();
 const rows=panel.locator(".ap-row");await rows.nth(2).waitFor();
 await p.evaluate(({dir,scale})=>{
  document.documentElement.dir=dir;
  const root=document.querySelector(".ap-panel"),els=[root,...root.querySelectorAll("*")].filter(e=>e instanceof HTMLElement);
  const sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
 },{dir,scale});
 assert.deepEqual(await rows.evaluateAll(els=>els.map(e=>JSON.parse(e.dataset.returnKey))),ids.map(id=>["evidence",id,"3"]));
 assert.equal(await rows.locator("bdi.ap-kind").count(),0);
 const observed=[];
 for(let i=0;i<ids.length;i++){
  const strong=rows.nth(i).locator(".ap-copy strong");
  const g=await strong.evaluate(async el=>{
   const port=el.closest(".ap-scroll"),r=new Range(),last=el.lastChild;
   r.setStart(last,last.length-1);r.setEnd(last,last.length);
   const b=r.getBoundingClientRect(),pr=port.getBoundingClientRect();
   port.scrollTop+=b.top+b.height/2-(pr.top+pr.bottom)/2;
   await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
   const q=r.getBoundingClientRect(),s=el.getBoundingClientRect(),c=port.getBoundingClientRect(),hit=document.elementFromPoint(q.x+q.width/2,q.y+q.height/2);
   return {title:el.textContent,tail:last.textContent.slice(-1),glyph:[q.x,q.y,q.width,q.height],clip:[s.left,s.top,s.right,s.bottom],
    port:[c.left,c.top,c.right,c.bottom],clamp:getComputedStyle(el).webkitLineClamp,dir:getComputedStyle(el.closest("button")).direction,
    positive:q.width>0&&q.height>0&&q.left>=Math.max(s.left,c.left)-1&&q.right<=Math.min(s.right,c.right)+1&&q.top+q.height/2>=Math.max(s.top,c.top)&&q.top+q.height/2<=Math.min(s.bottom,c.bottom),
    hit:el.contains(hit),spill:Math.max(0,port.scrollWidth-port.clientWidth)};
  });
  observed.push({...g,ax:await rows.nth(i).ariaSnapshot()});
 }
 console.log("FIND_EVIDENCE_TAIL",JSON.stringify({width,scale,dir,observed}));
 assert.deepEqual(observed.map(x=>x.title),titles);
 assert.ok(observed.every((x,i)=>x.ax.includes(titles[i])&&x.dir===dir&&x.spill<=1));
 assert.ok(observed[2].positive&&observed[2].hit,"short title readable");
 assert.ok(observed.every(x=>x.positive&&x.hit),"every exact title tail is visible and hit-testable when scrolled into the reader");
 assert.ok(calls.every(d=>["catalog","discover"].includes(d.action)),"no evidence activation or write");
});
for(const width of [320,1180])test("Find public reference exact collision-only list identity "+width,async t=>{
 const {p,panel,directory,find,state,calls}=await mount(t,width,760);
 const sample=state.rows.find(r=>r.kind==="method");
 const caption="Fictional matching reference",description="Fictional matching reference summary";
 const refs=[71,72,73].map((id,i)=>({...sample,id:"method:"+id,reference:"method:"+id,title:i===2?"Fictional distinct reference":caption,
   description,status:"reference",byline:"Sam Ray"}));
 state.rows.splice(0,state.rows.length,...refs);
 await directory();await panel.getByLabel("Filter results").selectOption({label:"Knowledge"});await find("release");
 const rows=panel.locator(".ap-row");await rows.nth(2).waitFor();
 const observed=[];
 for(let i=0;i<refs.length;i++){
   const row=rows.nth(i);await row.scrollIntoViewIfNeeded();
   const marker=await row.evaluate(e=>{
     const m=e.querySelector(".ap-find-reference");if(!m)return null;
     const n=m.firstChild,q=document.createRange(),glyphs=[];
     for(let i=0;i<n.length;i++){if(/\s/.test(n.data[i]))continue;q.setStart(n,i);q.setEnd(n,i+1);
       for(const r of q.getClientRects())if(r.width&&r.height)glyphs.push(e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));}
     return {text:m.textContent,count:glyphs.length,all:glyphs.every(Boolean)};
   });
   observed.push({text:await row.innerText(),ax:(await row.ariaSnapshot()).split("\n")[0],exact:await row.getAttribute("data-return-key"),marker});
 }
 console.log("FIND_PUBLIC_REFERENCE_COLLISION",JSON.stringify({width,observed,calls}));
 const [a,b,c]=observed,clean=x=>x.text.replace(/\n?Reference method:\d+\n?/u,"");
 assert.equal(clean(a),clean(b));assert.notEqual(clean(a),clean(c));
 assert.deepEqual(observed.map(x=>JSON.parse(x.exact)),refs.map(x=>[x.kind,x.id]));
 assert.deepEqual([a,b].map(x=>x.marker?.text),["Reference method:71","Reference method:72"]);
 assert.ok([a,b].every(x=>x.marker?.count>=17&&x.marker.all&&x.ax.includes(x.marker.text)));
 assert.notEqual(a.ax,b.ax);assert.equal(c.marker,null);
 assert.ok(calls.every(c=>["catalog","discover"].includes(c.action)));
});

for(const width of [320,1180])test("Find local identical public details retain already visible exact reference "+width,async t=>{
 const {p,panel,directory,find,state,calls,button}=await mount(t,width,760);
 const sample=state.rows.find(r=>r.kind==="method"),same="Fictional matching reference";
 const refs=[101,102,103].map((n,i)=>({...sample,id:"method:"+n,reference:"method:"+n,
   title:i===2?"Fictional distinct reference":same,description:"Same summary",status:"reference",byline:"Sam Ray"}));
 state.rows.splice(0,state.rows.length,...refs);
 state.knowledgeDetails=Object.fromEntries(refs.map(r=>[r.id,{body:"Same complete fictional reference body."}]));
 await directory();await panel.getByLabel("Filter results").selectOption("knowledge");await find("release");
 const rows=panel.locator(".ap-row");await rows.nth(2).waitFor();
 const observed=[];
 for(const [i,ref] of refs.entries()){
   const row=rows.nth(i);await row.scrollIntoViewIfNeeded();
   const marker=await row.locator(".ap-find-reference").allTextContents();
   assert.deepEqual(marker,i<2?["Reference "+ref.id]:[]);
   await row.press("Enter");
   await panel.getByRole("heading",{name:ref.title,exact:true}).waitFor();
   const detail=panel.locator(".ap-content"),prior=detail.locator(".ap-match-reference");
   const data=await detail.evaluate(el=>{
     const marker=el.querySelector(".ap-match-reference"),glyphs=[];
     if(marker){const n=marker.firstChild,r=new Range();
       for(let i=0;i<n.length;i++){if(/\s/.test(n.data[i]))continue;r.setStart(n,i);r.setEnd(n,i+1);
         for(const b of r.getClientRects())if(b.width&&b.height)glyphs.push(marker.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)));}
     }
     return {text:el.innerText,marker:marker?.textContent??null,glyphs:glyphs.length,hit:glyphs.every(Boolean)};
   });
   observed.push({...data,ax:await detail.ariaSnapshot()});
   await button("Back").press("Enter");await rows.nth(i).waitFor();
   assert.equal(await rows.nth(i).getAttribute("data-return-key"),JSON.stringify([ref.kind,ref.id]));
   assert.ok(await rows.nth(i).evaluate(el=>el===document.activeElement));
 }
 console.log("FIND_DETAIL_REFERENCE",JSON.stringify({width,observed,calls}));
 const [a,b,c]=observed;
 // Without a detail marker, the complete painted/accessible text of two
 // independent records is identical even though the list distinguished them.
 if(!a.marker&&!b.marker){assert.equal(a.text,b.text);assert.equal(a.ax,b.ax);}
 assert.deepEqual(observed.map(x=>x.marker),["Reference method:101","Reference method:102",null]);
 assert.ok([a,b].every(x=>x.glyphs>=17&&x.hit&&x.ax.includes(x.marker)));
 assert.notEqual(a.text,b.text);assert.notEqual(a.ax,b.ax);assert.equal(c.marker,null);
 assert.deepEqual(calls.filter(c=>c.action==="knowledge").map(c=>c.key),refs.map(r=>r.id));
 assert.ok(calls.every(c=>["catalog","discover","knowledge"].includes(c.action)));
});

for(const width of [320,1180])test("Find public references keep full exact titles and stable summary identity "+width,async t=>{
 const {p,panel,directory,find,state,calls}=await mount(t,width,760);
 const sample=state.rows.find(r=>r.kind==="method");
 const summary="Fictional shared observation and follow-up notes. ".repeat(9);
 const title=("Fictional current source identity and careful review context. ".repeat(4)).slice(0,224);
 const variants=[
   ["Same summary target",summary+"Alpha"],["Same summary target",summary+"Beta"],
   [title+"Alpha","Same source notes"],[title+"Beta","Same source notes"],
   ["Distinct short East","Unique East"],["Distinct short West","Unique West"]
 ];
 const refs=variants.map(([title,description],i)=>({...sample,id:"method:"+(81+i),reference:"method:"+(81+i),
   title,description,status:"reference",byline:"Sam Ray"}));
 state.rows.splice(0,state.rows.length,...refs);
 await directory();await panel.getByLabel("Filter results").selectOption({label:"Knowledge"});await find("release");
 const rows=panel.locator(".ap-row");await rows.nth(5).waitFor();
 const observed=[];
 for(let i=0;i<refs.length;i++){
   const row=rows.nth(i),field=row.locator(i<2?".ap-copy small":".ap-copy strong").first();
   await row.scrollIntoViewIfNeeded();await field.scrollIntoViewIfNeeded();
   const metric=await field.evaluate(el=>{
     const t=el.firstChild,r=document.createRange(),box=el.getBoundingClientRect();
     r.setStart(t,t.length-4);r.setEnd(t,t.length);
     const tail=[...r.getClientRects()].map(q=>({top:q.top,bottom:q.bottom,
       hit:q.width>0&&q.height>0&&q.top>=box.top&&q.bottom<=box.bottom&&el.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2))}));
     return {clip:el.scrollHeight>el.clientHeight+1,tail,text:el.textContent};
   });
   const marker=await row.locator(".ap-find-reference").allTextContents();
   const markerHit=marker.length&&await row.locator(".ap-find-reference").evaluate(e=>{
     const n=e.firstChild,r=document.createRange(),hits=[];
     for(let i=0;i<n.length;i++){if(/\s/.test(n.data[i]))continue;r.setStart(n,i);r.setEnd(n,i+1);
       for(const q of r.getClientRects())if(q.width&&q.height)hits.push(e.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2)));}
     return hits.length>0&&hits.every(Boolean);
   });
   const ax=(await row.ariaSnapshot()).split("\n")[0];
   observed.push({metric,marker,markerHit,ax,exact:await row.getAttribute("data-return-key")});
 }
 console.log("FIND_STABLE_REFERENCE",JSON.stringify({width,observed,calls}));
 assert.ok(observed.slice(0,2).every(x=>x.metric.clip&&!x.metric.tail.some(r=>r.hit)));
 assert.ok(observed.slice(2,4).every(x=>!x.metric.clip&&x.metric.tail.every(r=>r.hit)),"distinct long titles fully readable");
 assert.deepEqual(observed.map(x=>JSON.parse(x.exact)),refs.map(x=>[x.kind,x.id]));
 assert.deepEqual(observed.map(x=>x.marker),refs.map((x,i)=>i<2?["Reference "+x.id]:[]));
 assert.ok(observed.slice(0,2).every(x=>x.markerHit&&x.ax.includes(x.marker[0])));
 assert.ok(calls.every(c=>["catalog","discover"].includes(c.action)));
});

test("Find same-title reference identity remains stable through resize and enlarged type",async t=>{
 const {p,panel,directory,find,state,calls}=await mount(t,1180,760);
 const sample=state.rows.find(r=>r.kind==="method"),summary="Shared local review notes and verified observations. ".repeat(2)+"Current review. ";
 const refs=[["Same title",summary+"Alpha"],["Same title",summary+"Beta"],
   ["Distinct East","Unique East"],["Distinct West","Unique West"]].map(([title,description],i)=>({...sample,
     id:"method:"+(91+i),reference:"method:"+(91+i),title,description,status:"reference",byline:"Sam Ray"}));
 state.rows.splice(0,state.rows.length,...refs);
 await directory();await panel.getByLabel("Filter results").selectOption({label:"Knowledge"});await find("release");
 const rows=panel.locator(".ap-row"),markers=panel.locator(".ap-find-reference");await rows.nth(3).waitFor();
 const clipped=()=>rows.evaluateAll(els=>els.map(row=>{const el=row.querySelector(".ap-copy small");return el.scrollHeight>el.clientHeight+1;}));
 const expectMarks=async()=>assert.deepEqual(await markers.allTextContents(),["Reference method:91","Reference method:92"]);
 const search=panel.getByRole("searchbox");await search.focus();
 const original=await rows.nth(0).elementHandle();
 assert.deepEqual(await clipped(),[false,false,false,false]);await expectMarks();
 const marker=await markers.first().elementHandle();
 await p.setViewportSize({width:320,height:760});
 await p.waitForFunction(()=>[...document.querySelectorAll(".ap-row .ap-copy small")].slice(0,2).every(el=>el.scrollHeight>el.clientHeight+1));
 await expectMarks();
 await p.setViewportSize({width:1180,height:760});
 await p.waitForFunction(()=>[...document.querySelectorAll(".ap-row .ap-copy small")].slice(0,2).every(el=>el.scrollHeight<=el.clientHeight+1));
 assert.deepEqual(await clipped(),[false,false,false,false]);await expectMarks();
 await rows.evaluateAll(els=>els.forEach(row=>{const el=row.querySelector(".ap-copy small");el.style.fontSize=parseFloat(getComputedStyle(el).fontSize)*3+"px";}));
 await p.waitForFunction(()=>[...document.querySelectorAll(".ap-row .ap-copy small")].slice(0,2).every(el=>el.scrollHeight>el.clientHeight+1));
 await expectMarks();
 assert.deepEqual(await clipped(),[true,true,false,false]);
 assert.ok(await original.evaluate(el=>el.isConnected));
 assert.ok(await marker.evaluate(el=>el.isConnected&&el===document.querySelector(".ap-find-reference")));
 assert.ok(await search.evaluate(el=>el===document.activeElement));
 assert.ok(calls.every(c=>["catalog","discover"].includes(c.action)));
});

for(const width of [320,1180])test("Find references whose ordinary differing glyph is hidden by summary clamp "+width,async t=>{
 const {p,panel,directory,find,state,calls}=await mount(t,width,760);
 const sample=state.rows.find(r=>r.kind==="method"),pairs=[
   ["Review each example with the class, record the reason for the answer, and invite readers to explain the main idea. Use option A before the final discussion, then share feedback.", "Review each example with the class, record the reason for the answer, and invite readers to explain the main idea. Use option B before the final discussion, then share feedback."],
   ["Review the illustrated examples and write a short explanation of each. Discuss the observations with the class and record a question before comparing the answers from group A.", "Review the illustrated examples and write a short explanation of each. Discuss the observations with the class and record a question before comparing the answers from group B."],
   ["Ask each student to explain the reasoning in the written example, then discuss their observations and suggestions before recording the final response prepared by group A.", "Ask each student to explain the reasoning in the written example, then discuss their observations and suggestions before recording the final response prepared by group B."],
   ["Use a short demonstration to introduce the topic. Invite the students to describe their observations, share ideas, and compare the results before presenting the work from group A.", "Use a short demonstration to introduce the topic. Invite the students to describe their observations, share ideas, and compare the results before presenting the work from group B."],
   ["Read the introduction and discuss its main argument. Compare the examples with your own observations, record a short explanation, and review the written response from group A.", "Read the introduction and discuss its main argument. Compare the examples with your own observations, record a short explanation, and review the written response from group B."]
 ],initial=pairs[0][0];
 const refs=[["Same reference",initial],["Same reference",initial],
   ["Distinct short reference","Visible different summary"]].map(([title,description],i)=>({...sample,id:"method:"+(121+i),
     reference:"method:"+(121+i),title,description,status:"reference",byline:"Sam Ray"}));
 state.rows.splice(0,state.rows.length,...refs);
 await directory();await panel.getByLabel("Filter results").selectOption("knowledge");await find("release");
 const rows=panel.locator(".ap-row");await rows.nth(2).waitFor();const observed=[];
 // Ordinary published method descriptions: the producer projects these pairs
 // verbatim within its 180-codepoint limit. Find the actual native summary
 // clamp witness in the same mounted box before reloading the exact cards.
 const probe=rows.nth(0).locator(".ap-copy small").first();
 await probe.scrollIntoViewIfNeeded();
 // The server's published preview is at most 180 normalized codepoints.
 // Use ordinary meaningful A/B alternatives, not synthetic word mutations.
 const capture=async variants=>{
   const paints=[];
   for(const variant of variants){
     await probe.evaluate((el,text)=>el.textContent=text,variant);
     paints.push(await probe.screenshot({animations:"disabled"}));
   }
   return paints;
 };
 let witness;
 for(const variants of pairs){
   const offset=[...variants[0]].findIndex((c,i)=>c!==variants[1][i]);
   const metric=await probe.evaluate((el,[text,offset])=>{el.textContent=text;const r=new Range();r.setStart(el.firstChild,offset);r.setEnd(el.firstChild,offset+1);const q=r.getBoundingClientRect(),box=el.getBoundingClientRect();return {clipped:el.scrollHeight>el.clientHeight+1,positive:q.width>0&&q.height>0,hidden:q.top>=box.bottom-.5};},[variants[0],offset]);
   if(!metric.clipped||!metric.positive||!metric.hidden)continue;
   const paints=await capture(variants);
   if(paints[0].equals(paints[1])){witness={offset,variants};break;}
 }
 assert.ok(witness,"native summary clamp must conceal an ordinary published A/B difference");
 assert.ok(witness.variants.every(v=>v.length<=180&&v.trim()===v));
 // The two supplied glyphs really differ when the clamp is removed.
 const clamp=await probe.evaluate(el=>[el.style.getPropertyValue("-webkit-line-clamp"),el.style.getPropertyPriority("-webkit-line-clamp")]);
 try{await probe.evaluate(el=>el.style.setProperty("-webkit-line-clamp","none","important"));
   const visible=await capture(witness.variants);assert.ok(!visible[0].equals(visible[1]),"unclipped A/B glyphs must differ");}
 finally{await probe.evaluate((el,[value,priority])=>{if(value)el.style.setProperty("-webkit-line-clamp",value,priority);else el.style.removeProperty("-webkit-line-clamp");},clamp);}
 for(let i=0;i<2;i++)refs[i].description=witness.variants[i];
 await find("method:121");await rows.nth(0).waitFor();
 await find("release");await rows.nth(2).waitFor();
 for(const [i,ref] of refs.entries()){
   const row=rows.nth(i),field=row.locator(".ap-copy small").first();
   await row.scrollIntoViewIfNeeded();await field.scrollIntoViewIfNeeded();
   const metric=await field.evaluate((el,offset)=>{
     const n=el.firstChild,r=new Range(),box=el.getBoundingClientRect();
     if(n.length<=offset)return {clipped:false};
     r.setStart(n,offset);r.setEnd(n,offset+1);const q=r.getBoundingClientRect();
     return {clipped:el.scrollHeight>el.clientHeight+1,differingGlyph:n.data[offset],
       rect:[q.left,q.right,q.top,q.bottom],box:[box.left,box.right,box.top,box.bottom],
       hidden:q.height>0&&q.top>=box.bottom-.5};
   },witness.offset);
   const pixels=await field.screenshot({animations:"disabled"});
   const mark=await row.locator(".ap-find-reference").allTextContents();
   const glyph=mark.length&&await row.locator(".ap-find-reference").evaluate(e=>{
     const n=e.firstChild,r=new Range(),hits=[];
     for(let i=0;i<n.length;i++){if(/\s/.test(n.data[i]))continue;r.setStart(n,i);r.setEnd(n,i+1);
       for(const q of r.getClientRects())if(q.width&&q.height)hits.push(e.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2)));}
     return hits.length>=17&&hits.every(Boolean);
   });
   observed.push({metric,mark,glyph,pixels,ax:(await row.ariaSnapshot()).split("\n")[0],exact:await row.getAttribute("data-return-key")});
 }
 console.log("FIND_ORDINARY_SUMMARY_CLAMP",JSON.stringify({width,observed:observed.map(({pixels,...x})=>x)}));
 const [a,b,c]=observed;
 assert.ok([a,b].every(x=>x.metric.clipped&&x.metric.rect[1]>x.metric.rect[0]&&x.metric.rect[3]>x.metric.rect[2]&&x.metric.hidden),"different glyph has positive native Range beneath summary clamp");
 assert.deepEqual([a.metric.differingGlyph,b.metric.differingGlyph],["A","B"]);
 // The strict same-box raster comparison above avoids unrelated row-position subpixel differences.
 assert.deepEqual(observed.map(x=>x.mark),[["Reference method:121"],["Reference method:122"],[]]);
 assert.ok([a,b].every(x=>x.glyph&&x.ax.includes(x.mark[0])));assert.equal(c.mark.length,0);
 assert.deepEqual(observed.map(x=>JSON.parse(x.exact)),refs.map(r=>[r.kind,r.id]));
 assert.ok(calls.every(c=>["catalog","discover"].includes(c.action)));
});

for(const [width,scale] of [[320,3],[1180,1]])for(const kind of ["tool","method"])test("Find public reference stable identity despite optional count preview "+[width,scale,kind].join(" "),async t=>{
 const {p,panel,directory,find,state,calls}=await mount(t,width,760);
 const sample=state.rows.find(r=>r.kind===kind);
 const refs=[71,72,73,74].map((id,i)=>({...sample,id:kind+":"+id,reference:kind+":"+id,
   title:i===2?"Distinct reference":"Same reference",description:"Same local reference summary.",status:"proven",byline:i===3?"Pat Example":"Sam Ray",version:"1",checks:4,uses:1+i,
   ...(kind==="tool"?{release:"peer:"+id+":1",state:"approved"}:{})}));
 state.rows.splice(0,state.rows.length,...refs);
 await directory();await panel.getByLabel("Filter results").selectOption({label:kind==="tool"?"Tools & skills":"Knowledge"});await find("release");
 const rows=panel.locator(".ap-row");await rows.nth(3).waitFor();
 if(scale!==1) await rows.evaluateAll((es,scale)=>{for(const row of es){const all=[row,...row.querySelectorAll("*")],fonts=all.map(e=>parseFloat(getComputedStyle(e).fontSize));all.forEach((e,i)=>e.style.setProperty("font-size",fonts[i]*scale+"px","important"));}},scale);
 const observed=[];
 for(let i=0;i<2;i++){
   const row=rows.nth(i),field=row.locator(".ap-copy small").last();
   await row.scrollIntoViewIfNeeded();await field.scrollIntoViewIfNeeded();
   const metric=await field.evaluate(el=>{
     const text=el.textContent,n=el.firstChild,offset=text.indexOf(" used")-1,r=new Range(),b=el.getBoundingClientRect();
     r.setStart(n,offset);r.setEnd(n,offset+1);const q=r.getBoundingClientRect(),x=q.x+q.width/2,y=q.y+q.height/2;
     return {text,digit:n.data[offset],range:q.toJSON(),box:b.toJSON(),scroll:el.scrollHeight,client:el.clientHeight,clamp:getComputedStyle(el).webkitLineClamp,hit:q.width>0&&q.height>0&&el.contains(document.elementFromPoint(x,y)),inside:q.top>=b.top-.5&&q.bottom<=b.bottom+.5};
   });
   const pixels=await field.screenshot({animations:"disabled"});
   const marker=row.locator(".ap-find-reference"),mark=await marker.allTextContents();
   if(mark.length)await marker.scrollIntoViewIfNeeded();
   const glyph=mark.length&&await marker.evaluate(el=>{
     const n=el.firstChild,r=new Range(),hits=[];
     for(let i=0;i<n.length;i++){if(/\s/u.test(n.data[i]))continue;r.setStart(n,i);r.setEnd(n,i+1);
       for(const q of r.getClientRects())if(q.width&&q.height)hits.push(el.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2)));}
     return hits.length>=15&&hits.every(Boolean);
   });
   observed.push({metric,pixels,mark,glyph,ax:(await row.ariaSnapshot()).split("\n")[0]});
 }
 const [a,b]=observed,identical=a.pixels.equals(b.pixels);
 console.log("COUNT_VISIBILITY",JSON.stringify({width,scale,kind,identical,observed:observed.map(({pixels,...x})=>x)}));
 assert.deepEqual(observed.map(x=>x.metric.digit),["1","2"]);
 if(width===320){
   assert.ok(identical,"distinct used counts render identical preview pixels");
   assert.ok([a,b].every(x=>!x.metric.inside&&!x.metric.hit),"differing digit hidden below preview clamp");
 }
 assert.deepEqual([a,b].map(x=>x.mark),refs.slice(0,2).map(x=>["Reference "+x.id]));
 assert.ok([a,b].every(x=>x.glyph&&x.ax.includes(x.mark[0])));
 assert.deepEqual(await rows.nth(2).locator(".ap-find-reference").allTextContents(),[]);
 assert.deepEqual(await rows.nth(3).locator(".ap-find-reference").allTextContents(),[]);
 assert.ok(calls.every(c=>["catalog","discover"].includes(c.action)));
});

for(const width of [320,1180])test("Find equal references retain exact identity through a mismatched read and reordered return "+width,async t=>{
 const {panel,directory,find,state,calls,button}=await mount(t,width,760);
 const sample=state.rows.find(r=>r.kind==="method");
 const refs=[87,88].map((n,i)=>({...sample,id:"method:"+n,reference:"method:"+n,status:"proven",
   title:"Release checklist",description:"Compare release files.",source:"Build instructions",version:"1",checks:3,uses:i+1}));
 state.rows.splice(0,state.rows.length,...refs);
 const [first,second]=refs,marker="Reference "+second.id;
 state.knowledgeDetails={[second.id]:{key:first.id,body:"Mismatched response"}};
 await directory();await panel.getByLabel("Filter results").selectOption("knowledge");await find();
 const rows=panel.locator(".ap-row");await rows.nth(1).waitFor();
 const counts=rows.locator(".ap-copy small:last-of-type");
 const clipped=await counts.evaluateAll(els=>els.map(e=>{
   // Constrain just the usage preview to exercise its real line clamp.
   Object.assign(e.style,{fontSize:"24px",maxInlineSize:"5em"});
   const digit=e.textContent.lastIndexOf(" used")-1,r=new Range();
   r.setStart(e.firstChild,digit);r.setEnd(e.firstChild,digit+1);
   return e.scrollHeight>e.clientHeight+1&&r.getBoundingClientRect().top>=e.getBoundingClientRect().bottom;
 }));
 assert.deepEqual(clipped,[true,true]);
 assert.deepEqual(await rows.locator(".ap-find-reference").allTextContents(),refs.map(r=>"Reference "+r.id));
 const selection=rows.nth(1);
 assert.ok((await selection.ariaSnapshot()).split("\n")[0].includes(marker));
 await selection.press("Enter");
 const retry=button("Try again");await retry.waitFor();
 assert.equal(await panel.locator(".ap-match-reference,.ap-reading").count(),0);
 assert.doesNotMatch(await panel.innerText(),/Mismatched response/);
 state.knowledgeDetails[second.id]={body:second.description};
 await retry.press("Enter");
 const reader=panel.getByRole("region",{name:second.title+" · "+marker,exact:true});
 await reader.getByText(second.description,{exact:true}).waitFor();
 assert.equal(await reader.locator(".ap-match-reference").innerText(),marker);
 state.rows.reverse();
 await button("Back").press("Enter");await rows.nth(1).waitFor();
 assert.equal(await rows.first().getAttribute("data-return-key"),JSON.stringify([second.kind,second.id]));
 assert.ok(await rows.first().evaluate(e=>e===document.activeElement));
 assert.deepEqual(calls.filter(c=>c.action==="knowledge").map(c=>c.key),[second.id,second.id]);
 assert.ok(calls.every(c=>["catalog","discover","knowledge"].includes(c.action)));
});

// Owner discovery returns only six fields per evidence entry. The separate
// Knowledge read identifies the selected source and, for tools, its release.
function ownerEvidenceSample(){
 const common={author:"sam",byline:"Sam Ray",source:"Build instructions",version:"1",checks:3,uses:1,status:"proven"};
 const method=id=>({...common,id,reference:id,kind:"method",title:"Check release",description:"Verify installed release."});
 const skill={...common,id:"tool:10",reference:"tool:10",kind:"tool",title:"Review release",description:"Compare package names.",
   skill:true,release:"peer:10:1",state:"approved"};
 const first=method("method:111"),second=method("method:112");
 const evidence=({reference,title,status,checks,uses,version})=>({reference,title,status,checks,uses,version});
 const person={kind:"person",id:"sam",title:"Sam Ray",description:"Engineering",
   evidence:[skill,second,first].map(evidence)};
 return {person,first,second,skill};
}

for(const width of [320,1180])test("Find verified shared work keeps a matching reference on retry and Back "+width,async t=>{
 const {panel,directory,find,pick,button,calls,state}=await mount(t,width,760);
 const {person,first,second,skill}=ownerEvidenceSample(),refs=[first,second,skill];
 state.rows.splice(0,state.rows.length,person,...refs);
 const detail=r=>({body:r.description,checks:r.checks,uses:r.uses,revision:1,published:!!r.release});
 state.knowledgeDetails=Object.fromEntries(refs.map(r=>[r.id,detail(r)]));
 state.knowledgeDetails[first.id]={key:second.id,body:"Different reference"};
 await directory();await panel.getByLabel("Filter results").selectOption("people");await find();
 await pick(person.title).press("Enter");
 for(const ref of refs){
   const key=JSON.stringify(["evidence",ref.id,ref.version]);
   const selected=panel.locator(`.ap-row[data-return-key='${key}']`);
   await selected.waitFor();
   const marks=ref===skill?[]:["Reference "+ref.id];
   assert.deepEqual(await selected.locator("bdi.ap-kind").allTextContents(),marks);
   await selected.press("Enter");
   if(ref===first){
     const retry=button("Try again");await retry.waitFor();
     assert.equal(await panel.locator(".ap-match-reference,.ap-reading").count(),0);
     assert.doesNotMatch(await panel.innerText(),/Different reference/);
     state.knowledgeDetails[first.id]=detail(first);
     await retry.press("Enter");
   }
   const region=panel.locator(".ap-scroll[role=region]");
   await region.getByText(ref.description,{exact:true}).waitFor();
   const marker=region.locator(".ap-match-reference");
   const actual=await marker.allTextContents(),label=await region.getAttribute("aria-label");
   if(actual.length)await marker.scrollIntoViewIfNeeded();
   const painted=actual.length?await marker.evaluate(el=>{
     const n=el.firstChild,r=new Range(),hits=[];
     for(let i=0;i<n.length;i++){
       if(/\s/u.test(n.data[i]))continue;r.setStart(n,i);r.setEnd(n,i+1);
       for(const box of r.getClientRects())if(box.width&&box.height)
         hits.push(el.contains(document.elementFromPoint(box.x+box.width/2,box.y+box.height/2)));
     }
     return hits.length>=17&&hits.every(Boolean);
   }):false;
   console.log("EVIDENCE_REFERENCE",JSON.stringify({width,key,expected:marks,actual,label,painted}));
   assert.deepEqual(actual,marks);
   assert.equal(label,[ref.title,...marks].join(" · "));
   if(marks.length)assert.ok(painted&&(await region.ariaSnapshot()).includes(marks[0]));
   if(ref===skill)await region.getByText("Skill · Used by another operator · Sam Ray",{exact:true}).waitFor();
   person.evidence.reverse();
   await button("Back").press("Enter");await selected.waitFor();
   assert.ok(await selected.evaluate(el=>document.activeElement===el));
 }
 assert.deepEqual(calls.filter(d=>d.action==="knowledge").map(d=>d.key),[first.id,first.id,second.id,skill.id]);
 assert.ok(calls.every(d=>["catalog","discover","knowledge"].includes(d.action)));
});

for(const width of [320,1180])for(const mode of ["nonempty","empty","error","warming"])
test("Pass290 Find explicit query native live completion "+width+" "+mode,async t=>{
 const {p,panel,directory,find,pick,button,search,calls,state}=await mount(t,width,340);
 const old=Promise.withResolvers(),oldEntered=Promise.withResolvers(),current=Promise.withResolvers(),currentEntered=Promise.withResolvers();
 state.hook=data=>{
  if(data.action!=="discover")return null;
  if(data.query==="old"){oldEntered.resolve();return old.promise;}
  if(data.query==="current"){currentEntered.resolve();return current.promise;}
 };
 t.after(()=>{old.resolve({syntheticReadFailure:true});current.resolve({items:[],next:null});});
 await directory();await find("old");await oldEntered.promise;
 const selector=".apps-host .ap-hint[role=status]";
 const sample=async()=>{
  const cdp=await p.context().newCDPSession(p),{root:doc}=await cdp.send("DOM.getDocument");
  const {nodeIds}=await cdp.send("DOM.querySelectorAll",{nodeId:doc.nodeId,selector});
  const rows=await p.locator(selector).evaluateAll(els=>els.map(e=>({text:e.innerText,visible:e.getClientRects().length>0})));
  for(let i=0;i<nodeIds.length;i++){
   const {nodes}=await cdp.send("Accessibility.getPartialAXTree",{nodeId:nodeIds[i],fetchRelatives:true});
   rows[i].native={ignored:nodes[0].ignored,role:nodes[0].role?.value,live:nodes[0].properties?.find(v=>v.name==="live")?.value?.value,
     text:nodes.filter(n=>n.role?.value==="StaticText").map(n=>n.name?.value)};
  }
  await cdp.detach();return rows;
 };
 const a=await sample();
 await find("current");await currentEntered.promise;const b=await sample();
 const item=state.rows[1];
 current.resolve(mode==="error"?{syntheticReadFailure:true}:mode==="empty"?{items:[],next:null}:
  {items:[item],next:null,...(mode==="warming"?{warming:true}:{})});
 if(mode==="error")await button("Try again").waitFor();
 else if(mode==="empty")await panel.getByText("No matches. Try a different search.").waitFor();
 else {await pick(item.title).waitFor();if(mode==="warming")await button("Search again").waitFor();}
 const c=await sample(),visible=await panel.locator(".ap-row").count();
 await search.evaluate(e=>e.setSelectionRange(1,4,"backward"));
 old.resolve({syntheticReadFailure:true});await p.waitForTimeout(120);
 const d=await sample();
 console.log("PASS290_FIND_NATIVE",JSON.stringify({width,mode,a,b,c,d,visible,focus:await search.evaluate(e=>[e===document.activeElement,e.selectionStart,e.selectionEnd,e.selectionDirection])}));
 assert.ok(a.length===1&&b.length===1&&c.length===1&&d.length===1);
 assert.match(a[0].text,/Loading/);assert.match(b[0].text,/Loading/);
 assert.deepEqual(c,d);assert.ok([a,b].flat().every(x=>x.native.role==="status"&&x.native.live==="polite"));
 assert.deepEqual(await search.evaluate(e=>[e===document.activeElement,e.selectionStart,e.selectionEnd,e.selectionDirection]),[true,1,4,"backward"]);
 assert.equal(visible,["nonempty","warming"].includes(mode)?1:0);
 if(mode==="nonempty")assert.match(c[0].text,/1 matching result|1 result/,"accepted nonempty explicit search must announce its page-local result count");
 else assert.match(c[0].text,mode==="empty"?/No matches/:mode==="warming"?/Text results only/:/Couldn.t|Try again/);
 assert.ok([c,d].flat().every(x=>x.native.role==="status"&&x.native.live==="polite"));
 assert.ok(calls.every(r=>["catalog","discover"].includes(r.action)));
});

for(const width of [320,1180])for(const mode of ["joined","departed","ambient"])
test("Pass290 Find completion ownership and clear/pager "+width+" "+mode,async t=>{
 const {p,panel,directory,find,pick,button,search,calls,state}=await mount(t,width,760);
 const first=Promise.withResolvers(),entered=Promise.withResolvers();
 const one=state.rows[1],two=state.rows[2];
 t.after(()=>first.resolve({items:[],next:null}));
 state.hook=data=>{
   if(data.action!=="discover"||data.query!=="current")return;
   if(data.cursor)return {items:[two],next:null};
   entered.resolve();return first.promise;
 };
 await directory();await pick("Release calendar").waitFor();
 await search.fill("current");await entered.promise;
 if(mode!=="ambient")await search.press("Enter");
 if(mode==="departed"){await panel.getByLabel("Filter results").focus();await search.focus();}
 first.resolve({items:[one],next:1});await pick(one.title).waitFor();
 const status=panel.locator(".ap-hint[role=status]");
 if(mode==="joined"){
   assert.equal(await status.textContent(),"1 matching result on this page.");
   assert.ok(await status.evaluate(e=>e.classList.contains("sr")&&e.clientWidth===1&&e.clientHeight===1));
 }else {
   assert.equal(await status.textContent(),"");assert.ok(!await status.evaluate(e=>e.classList.contains("sr")));
 }
 assert.equal(calls.filter(d=>d.action==="discover").length,1);
 assert.ok(await search.evaluate(e=>e===document.activeElement));
 await button("Show more").press("Enter");await pick(two.title).waitFor();
 assert.equal(await panel.locator(".ap-row").count(),2);
 assert.equal(await status.textContent(),"");
 assert.ok(!await status.evaluate(e=>e.classList.contains("sr")));
 await search.fill("");await pick("Release calendar").waitFor();
 assert.equal(await status.textContent(),"");assert.ok(!await status.evaluate(e=>e.classList.contains("sr")));
 assert.deepEqual(calls.filter(d=>d.action==="discover").map(d=>d.cursor),[0,1]);
});

for(const width of [320,1180])test("Pass290 Find same-query passive refresh does not reannounce "+width,async t=>{
 const {p,panel,directory,find,pick,search,state,calls}=await mount(t,width,760,false,true);
 const held=Promise.withResolvers(),entered=Promise.withResolvers(),item=state.rows[1],other=state.rows[2];
 let reads=0;
 t.after(()=>held.resolve({items:[],next:null}));
 state.hook=data=>{
   if(data.action!=="discover"||data.query!=="current")return;
   if(++reads===1)return {items:[item],next:null};
   entered.resolve();return held.promise;
 };
 await directory();await pick("Release calendar").waitFor();await find("current");await pick(item.title).waitFor();
 const status=panel.locator(".ap-hint[role=status]");
 assert.equal(await status.textContent(),"1 matching result on this page.");
 await search.evaluate(e=>e.setSelectionRange(1,4,"backward"));
 state.appRevision++;const tick=p.clock.fastForward(16000);await entered.promise;
 assert.match(await status.textContent(),/Loading/);assert.ok(!await status.evaluate(e=>e.classList.contains("sr")));
 held.resolve({items:[item,other],next:null});await tick;await pick(other.title).waitFor();
 assert.equal(await status.textContent(),"");assert.ok(!await status.evaluate(e=>e.classList.contains("sr")));
 assert.deepEqual(await search.evaluate(e=>[e===document.activeElement,e.selectionStart,e.selectionEnd,e.selectionDirection]),[true,1,4,"backward"]);
 assert.equal(calls.filter(d=>d.action==="discover").length,2);
});
for(const [width,height] of [[360,640],[820,640],[1180,760]])for(const mode of ["earlier","later"])
test("Pass358d catalog native trusted cross-caption selection survives accepted sibling description "+[width,height,mode].join(" "),async t=>{
 const {p,panel,directory,state,calls}=await mount(t,width,height,false,true,6000);
 const items=[0,1,2].map(i=>({...state.app,id:"fictional-"+i,name:"Fictional planner "+i,provider:"Local reference",description:"Fictional local description "+i}));
 state.hook=d=>d.action==="catalog"?{items,next:null,pins:[],discover:true}:null;await directory();const rows=panel.locator(".ap-row"),current=rows.nth(1),caption=current.locator(".ap-catalog-source");await rows.nth(2).waitFor();
 await rows.first().focus();await p.keyboard.press("Tab");assert.ok(await current.evaluate(e=>e===document.activeElement));
 const points=await caption.evaluate(e=>{const n=e.firstChild,q=new Range();q.setStart(n,0);q.setEnd(n,5);const r=q.getBoundingClientRect();window.pass358clicks=0;window.pass358pointer=[];document.addEventListener("click",ev=>{if(ev.target.closest(".ap-row")){pass358clicks++;ev.preventDefault();ev.stopImmediatePropagation();}},true);for(const type of ["pointerdown","pointerup"])document.addEventListener(type,ev=>pass358pointer.push({type,trusted:ev.isTrusted,pointer:ev.pointerType}),true);return {left:Math.max(0,e.closest(".ap-row").getBoundingClientRect().left-7),right:r.right-.1,y:r.y+r.height/2,hit:e.contains(document.elementFromPoint(r.left+r.width/2,r.y+r.height/2))};});
 assert.ok(points.hit);await p.mouse.move(points.right,points.y);await p.mouse.down();await p.mouse.move(points.left,points.y,{steps:10});await p.mouse.up();
 const sample=()=>current.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),a=elementPlacement(e),r=a.rect,s=getSelection();return {text:s.toString(),owns:e.contains(s.anchorNode)&&e.contains(s.focusNode),anchor:s.anchorOffset,offset:s.focusOffset,focus:e===document.activeElement,full:a.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),clicks:pass358clicks,pointer:pass358pointer};});
 const before=await sample();assert.ok(before.owns&&before.focus&&before.full&&before.hit&&before.clicks===0,JSON.stringify(before));assert.match(before.text,/Fictional planner 1\s+Local$/);assert.deepEqual(before.pointer,[{type:"pointerdown",trusted:true,pointer:"mouse"},{type:"pointerup",trusted:true,pointer:"mouse"}]);
 const exact=await current.elementHandle();await p.evaluate(()=>{window.pass358reads=[];for(const type of ["keydown","pointerdown","touchmove","wheel","focusin"])document.addEventListener(type,e=>{if(e.isTrusted)pass358reads.push({type,key:e.key||""});},true);});
 const ix=mode==="earlier"?0:2;items[ix].description="Updated fictional local description for "+ix;
 const count=calls.filter(d=>d.action==="catalog").length;state.appRevision++;await p.clock.fastForward(16000);await rows.nth(ix).getByText(items[ix].description,{exact:true}).waitFor();
 const after=await sample(),input=await p.evaluate(()=>pass358reads);console.log("PASS358_TRUSTED_SELECTION_REFRESH",JSON.stringify({width,height,mode,before,after,input,retained:await exact.evaluate(e=>e.isConnected),calls}));
 assert.ok(input.every(x=>x.type==="focusin"),JSON.stringify(input));assert.deepEqual(after,before);assert.ok(calls.every(d=>d.action==="catalog"));assert.equal(calls.filter(d=>d.action==="catalog").length,count+2);
});


for(const width of [360,1180])for(const mode of ["changed","removed","duplicate","newer focus","newer selection"])
test("Pass358g catalog passive selection does not restore changed or abandoned local range "+width+" "+mode,async t=>{
 const {p,panel,directory,search,state,calls}=await mount(t,width,760,false,true,6000);
 let items=[0,1,2].map(i=>({...state.app,id:"fictional-"+i,name:"Fictional planner "+i,provider:"Local reference",description:"Fictional local description "+i}));
 const entered=Promise.withResolvers(),held=Promise.withResolvers();let wait=false;t.after(()=>held.resolve({items,next:null,pins:[],discover:true}));
 state.hook=d=>{if(d.action!=="catalog")return null;if(wait&&d.filter==="all"){entered.resolve();return held.promise;}return {items,next:null,pins:[],discover:true};};
 await directory();const rows=panel.locator(".ap-row"),current=rows.nth(1),caption=current.locator(".ap-catalog-source");await rows.nth(2).waitFor();await rows.first().focus();await p.keyboard.press("Tab");
 const points=await caption.evaluate(e=>{const n=e.firstChild,q=new Range();q.setStart(n,0);q.setEnd(n,5);const r=q.getBoundingClientRect();window.pass358clicks=0;document.addEventListener("click",ev=>{if(ev.target.closest(".ap-row")){pass358clicks++;ev.preventDefault();ev.stopImmediatePropagation();}},true);return {left:Math.max(0,e.closest(".ap-row").getBoundingClientRect().left-7),right:r.right-.1,y:r.y+r.height/2};});
 await p.mouse.move(points.right,points.y);await p.mouse.down();await p.mouse.move(points.left,points.y,{steps:10});await p.mouse.up();
 const before=await current.evaluate(e=>{const s=getSelection();return {text:s.toString(),owns:e.contains(s.anchorNode)&&e.contains(s.focusNode),focus:e===document.activeElement,clicks:pass358clicks};});assert.ok(before.owns&&before.focus&&before.clicks===0,JSON.stringify(before));assert.match(before.text,/Fictional planner 1\s+Local$/);
 if(mode==="changed")items[1].description="Changed current exact visible description";
 if(mode==="removed")items=items.filter(e=>e.id!=="fictional-1");
 if(mode==="duplicate")items.push({...items[1],description:"Duplicate displayed identity in malformed response"});
 if(mode.startsWith("newer")){items[2].description="New later fictional description";wait=true;}
 let bookmark=null;const count=calls.filter(d=>d.action==="catalog").length;state.appRevision++;const tick=p.clock.fastForward(16000);
 if(mode.startsWith("newer")){
   await entered.promise;
   if(mode==="newer focus"){
     const heading=panel.locator(".ap-heading");assert.ok(await heading.evaluate(e=>e===document.activeElement));
     for(let i=0;i<12&&!await search.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Tab");
     assert.ok(await search.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
   }else{
     const heading=panel.locator(".ap-heading"),range=await heading.evaluate(e=>{const n=e.firstChild,q=new Range();q.setStart(n,0);q.setEnd(n,4);const r=q.getBoundingClientRect();return {left:r.left+.1,right:r.right-.1,y:r.y+r.height/2};});
     await p.mouse.move(range.left,range.y);await p.mouse.down();await p.mouse.move(range.right,range.y,{steps:10});await p.mouse.up();
     bookmark=await heading.evaluate(e=>{const s=getSelection();return {text:s.toString(),owns:e.contains(s.anchorNode)&&e.contains(s.focusNode),a:s.anchorOffset,f:s.focusOffset};});assert.ok(bookmark.owns&&bookmark.text.length>0,JSON.stringify(bookmark));
   }
   wait=false;held.resolve({items,next:null,pins:[],discover:true});
 }
 await tick;
 if(mode==="removed")await panel.locator('.ap-row').filter({hasText:"Fictional planner 1"}).waitFor({state:"detached"});
 else if(mode==="duplicate")await rows.nth(3).waitFor();
 else await panel.getByText(mode==="changed"?items[1].description:items[2].description,{exact:true}).waitFor();
 const after=await p.evaluate(()=>({text:getSelection().toString(),collapsed:getSelection().isCollapsed,clicks:pass358clicks,focus:document.activeElement?.className||""}));
 if(mode==="newer selection"){
   const next=await panel.locator(".ap-heading").evaluate(e=>{const s=getSelection();return {text:s.toString(),owns:e.contains(s.anchorNode)&&e.contains(s.focusNode),a:s.anchorOffset,f:s.focusOffset};});assert.deepEqual(next,bookmark);
 }else{assert.equal(after.text,"");assert.ok(after.collapsed);}
 if(mode==="newer focus")assert.ok(await search.evaluate(e=>e===document.activeElement));
 assert.equal(after.clicks,0);assert.ok(calls.every(d=>d.action==="catalog"));assert.equal(calls.filter(d=>d.action==="catalog").length,count+2);
 console.log("PASS358_NEGATIVE_SELECTION",JSON.stringify({width,mode,before,bookmark,after}));
});

for(const width of [360,1180])for(const stable of [false,true])test("Pass358h held catalog native drag newer movement supersedes passive selection "+width+(stable?" stable heading":""),async t=>{
 const {p,panel,directory,state,calls}=await mount(t,width,760,false,true,6000);
 const items=[0,1,2].map(i=>({...state.app,id:"fictional-"+i,name:"Fictional planner "+i,provider:"Local reference",description:"Fictional local description "+i}));
 const entered=Promise.withResolvers(),held=Promise.withResolvers();let wait=false;t.after(()=>held.resolve({items,next:null,pins:[],discover:true}));
 state.hook=d=>{if(d.action!=="catalog")return null;if(wait&&d.filter==="all"){entered.resolve();return held.promise;}return {items,next:null,pins:[],discover:true};};
 await directory();const rows=panel.locator(".ap-row"),current=rows.nth(1),caption=current.locator(".ap-catalog-source");await rows.nth(2).waitFor();
 await rows.first().focus();await p.keyboard.press("Tab");
 const points=await caption.evaluate(e=>{const n=e.firstChild,q=new Range();q.setStart(n,0);q.setEnd(n,5);const r=q.getBoundingClientRect();window.pass358clicks=0;document.addEventListener("click",ev=>{if(ev.target.closest(".ap-row")){pass358clicks++;ev.preventDefault();ev.stopImmediatePropagation();}},true);return {left:Math.max(0,e.closest(".ap-row").getBoundingClientRect().left-7),right:r.right-.1,y:r.y+r.height/2};});
 await p.mouse.move(points.right,points.y);await p.mouse.down();await p.mouse.move(points.left,points.y,{steps:10});
 const before=await current.evaluate(e=>{const s=getSelection();return {text:s.toString(),owns:e.contains(s.anchorNode)&&e.contains(s.focusNode),focus:e===document.activeElement,clicks:pass358clicks};});assert.ok(before.owns&&before.focus&&before.clicks===0,JSON.stringify(before));assert.match(before.text,/Fictional planner 1\s+Local$/);
 items[2].description="Updated fictional later sibling";wait=true;state.appRevision++;const tick=p.clock.fastForward(16000);await entered.promise;
 const beforeMove=await p.evaluate(()=>({text:getSelection().toString(),collapsed:getSelection().isCollapsed,focus:document.activeElement.className}));assert.ok(beforeMove.collapsed);assert.equal(beforeMove.text,"");
 await p.evaluate(()=>{window.pass358held=[];for(const type of ["pointermove","pointerup"])document.addEventListener(type,e=>{if(e.isTrusted)pass358held.push({type,buttons:e.buttons,x:e.clientX,y:e.clientY});},true);});
 await p.mouse.move(points.left,Math.max(5,points.y-120),{steps:8});await p.mouse.up();
 const newer=await p.evaluate(()=>{
   const s=getSelection(),loading=document.querySelector(".ap-content > [role=status]");
   const range=s.rangeCount?s.getRangeAt(0):null;
   // Retire only a selected transient text node actually replaced by the accepted page.
   window.pass358LoadingNode=loading?.firstChild?.firstChild;
   const loadingRange=!!range&&!s.isCollapsed&&!!pass358LoadingNode&&
     pass358LoadingNode.nodeType===Node.TEXT_NODE&&range.intersectsNode(pass358LoadingNode)&&
     s.toString().trim()===pass358LoadingNode.textContent.trim()&&/^Loading…$/.test(pass358LoadingNode.textContent);
   return {text:s.toString(),collapsed:s.isCollapsed,focus:document.activeElement.className,events:pass358held,clicks:pass358clicks,loadingRange};
 });
 assert.ok(newer.events.some(e=>e.type==="pointermove"&&e.buttons===1));assert.ok(newer.events.some(e=>e.type==="pointerup"&&e.buttons===0));assert.equal(newer.clicks,0);
 let stableBefore;
 if(stable){
   const heading=panel.locator(".ap-heading");
   const range=await heading.evaluate(e=>{
     const text=e.firstChild,q=new Range();q.setStart(text,0);q.setEnd(text,4);const r=q.getBoundingClientRect();
     window.pass358Heading=e;window.pass358HeadingText=text;
     return {left:r.left+.1,right:r.right-.1,y:r.y+r.height/2};
   });
   await p.mouse.move(range.left,range.y);await p.mouse.down();await p.mouse.move(range.right,range.y,{steps:10});await p.mouse.up();
   stableBefore=await heading.evaluate(e=>{const s=getSelection();return {text:s.toString(),owns:e.contains(s.anchorNode)&&e.contains(s.focusNode),focus:e===document.activeElement,a:s.anchorOffset,f:s.focusOffset};});
   assert.ok(stableBefore.text==="Find"&&stableBefore.owns&&stableBefore.focus,JSON.stringify(stableBefore));
 }
 wait=false;held.resolve({items,next:null,pins:[],discover:true});await tick;await rows.nth(2).getByText(items[2].description,{exact:true}).waitFor();
 const after=await p.evaluate(()=>({text:getSelection().toString(),collapsed:getSelection().isCollapsed,focus:document.activeElement.className,clicks:pass358clicks,loadingRetired:!!pass358LoadingNode&&!pass358LoadingNode.isConnected}));
 console.log("PASS358_HELD_NEWER",JSON.stringify({width,before,beforeMove,newer,after,calls}));
 assert.equal(after.clicks,0);
 assert.notEqual(after.text,before.text,"Never resurrect the earlier held selection after newer trusted movement");
 if(stable){
   const stableAfter=await panel.locator(".ap-heading").evaluate(e=>{const s=getSelection();return {same:e===pass358Heading&&e.firstChild===pass358HeadingText,state:{text:s.toString(),owns:e.contains(s.anchorNode)&&e.contains(s.focusNode),focus:e===document.activeElement,a:s.anchorOffset,f:s.focusOffset}};});
   assert.deepEqual(stableAfter,{same:true,state:stableBefore});
 }else if(newer.loadingRange){
   assert.ok(after.loadingRetired,"The exact selected transient text node must actually retire");
   assert.deepEqual([after.text,after.collapsed],["",true]);
 }else{
   assert.equal(after.text,newer.text);assert.equal(after.collapsed,newer.collapsed);
 }
 assert.ok(calls.every(d=>d.action==="catalog"));
});

for(const width of [360,1180])for(const mode of ["sibling","changed","newer focus","newer header selection"])
test("Catalog ordinary native no row selection control "+width+" "+mode,async t=>{
 const {p,panel,directory,search,state,calls}=await mount(t,width,760,false,true,6000);
 const items=[0,1,2].map(i=>({...state.app,id:"fictional-"+i,name:"Fictional planner "+i,provider:"Local reference",description:"Fictional local description "+i}));
 const entered=Promise.withResolvers(),held=Promise.withResolvers();let wait=false;
 t.after(()=>held.resolve({items,next:null,pins:[],discover:true}));
 state.hook=d=>{if(d.action!=="catalog")return null;if(wait&&d.filter==="all"){entered.resolve();return held.promise;}return {items,next:null,pins:[],discover:true};};
 await directory();const rows=panel.locator(".ap-row"),current=rows.nth(1);
 await rows.nth(2).waitFor();await rows.first().focus();await p.keyboard.press("Tab");
 await p.evaluate(()=>{window.catalogControlClicks=0;document.addEventListener("click",e=>{if(e.target.closest(".ap-row")){catalogControlClicks++;e.preventDefault();e.stopImmediatePropagation();}},true);});
 const rowState=()=>current.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),a=elementPlacement(e),r=a.rect,s=getSelection();return {
   focus:e===document.activeElement,focusVisible:e.matches(":focus-visible"),full:a.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),
   text:s.toString(),collapsed:s.isCollapsed,clicks:catalogControlClicks,title:e.querySelector("strong").textContent
 };});
 const before=await rowState();
 assert.deepEqual(before,{focus:true,focusVisible:true,full:true,hit:true,text:"",collapsed:true,clicks:0,title:"Fictional planner 1"});
 const count=calls.filter(d=>d.action==="catalog").length;
 const ix=mode==="changed"?1:2;
 items[ix].description="Accepted new fictional description "+ix;
 if(mode.startsWith("newer"))wait=true;
 state.appRevision++;const tick=p.clock.fastForward(16000);
 let bookmark=null;
 const heading=panel.locator(".ap-heading");
 const headerState=()=>heading.evaluate(e=>{const s=getSelection();return {text:s.toString(),owns:e.contains(s.anchorNode)&&e.contains(s.focusNode),a:s.anchorOffset,f:s.focusOffset};});
 if(wait){
   await entered.promise;
   assert.ok(await heading.evaluate(e=>e===document.activeElement));
   if(mode==="newer focus"){
     for(let i=0;i<12&&!await search.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Tab");
     assert.ok(await search.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
   }else{
     const range=await heading.evaluate(e=>{
       const n=e.firstChild,q=new Range();q.setStart(n,0);q.setEnd(n,4);const r=q.getBoundingClientRect();
       window.catalogHeaderPointer=[];for(const type of ["pointerdown","pointerup"])document.addEventListener(type,ev=>catalogHeaderPointer.push({type,trusted:ev.isTrusted,pointer:ev.pointerType}),true);
       return {left:r.left+.1,right:r.right-.1,y:r.y+r.height/2};
     });
     await p.mouse.move(range.left,range.y);await p.mouse.down();await p.mouse.move(range.right,range.y,{steps:10});await p.mouse.up();
     bookmark=await headerState();
     assert.ok(bookmark.owns&&bookmark.text.length>0,JSON.stringify(bookmark));
     assert.ok(await heading.evaluate(e=>{
       window.catalogHeadingNode=e;window.catalogHeadingText=e.firstChild;
       return e===document.activeElement;
     }));
     assert.deepEqual(await p.evaluate(()=>catalogHeaderPointer),[{type:"pointerdown",trusted:true,pointer:"mouse"},{type:"pointerup",trusted:true,pointer:"mouse"}]);
   }
   wait=false;held.resolve({items,next:null,pins:[],discover:true});
 }
 await tick;await rows.nth(ix).getByText(items[ix].description,{exact:true}).waitFor();
 let after;
 if(mode==="newer focus"){
   after=await search.evaluate(e=>({focus:e===document.activeElement,focusVisible:e.matches(":focus-visible"),text:getSelection().toString(),collapsed:getSelection().isCollapsed,clicks:catalogControlClicks}));
   assert.deepEqual(after,{focus:true,focusVisible:true,text:"",collapsed:true,clicks:0});
 }else if(mode==="newer header selection"){
   after=await headerState();
   const identity=await heading.evaluate(e=>({sameHeading:e===catalogHeadingNode,sameText:e.firstChild===catalogHeadingText,focus:e===document.activeElement}));
   console.log("CATALOG_HEADER_CURRENT_NATIVE",JSON.stringify({width,bookmark,after,identity}));
   assert.deepEqual(after,bookmark);
   assert.deepEqual(identity,{sameHeading:true,sameText:true,focus:true});
   assert.equal(await p.evaluate(()=>catalogControlClicks),0);
 }else{
   after=await rowState();assert.deepEqual(after,before);
 }
 assert.ok(calls.every(d=>d.action==="catalog"));
 assert.equal(calls.filter(d=>d.action==="catalog").length,count+2);
 console.log("CATALOG_ORDINARY_NATIVE_CONTROL",JSON.stringify({width,mode,before,bookmark,after,calls}));
});

for(const width of [360,1180])for(const id of ["updates","search"])
test("Catalog selection belongs to an app even when its ID names a panel control "+width+" "+id,async t=>{
  const {p,panel,directory,pick,button,state,calls}=await mount(t,width,760,false,true,6000);
  const app={...state.app,id,name:"Project planner"};
  const extra={...state.app,id:"library",name:"Project library"};
  const items=[app];
  state.hook=d=>d.action==="catalog"?{items,next:null,pins:[],discover:true}:null;
  await directory();
  const current=pick(app.name);
  await current.focus();
  const before=await current.evaluate(row=>{
    const text=row.querySelector("strong").firstChild,s=getSelection();
    s.setBaseAndExtent(text,text.length,text,8);
    return s.toString();
  });
  assert.equal(before,"planner");
  items.push(extra);state.appRevision++;
  await p.clock.fastForward(16000);
  await pick(extra.name).waitFor();
  assert.deepEqual(await current.evaluate(row=>{
    const s=getSelection();return [document.activeElement===row,row.contains(s.anchorNode),row.contains(s.focusNode),s.toString()];
  }),[true,true,true,before]);
  await p.keyboard.press("Enter");
  await panel.locator(".ap-operation-row").first().waitFor();
  assert.deepEqual(calls.filter(d=>d.action==="tools").map(d=>[d.app,d.revision]),[[app.id,app.revision]]);
  await button("Back").click();
  await current.waitFor();
  assert.ok(await current.evaluate(row=>document.activeElement===row));
  assert.ok(calls.every(d=>["catalog","tools"].includes(d.action)));
});

for(const width of [360,1180])for(const mode of ["row","header","Back"])
test("An overlapping catalog refresh keeps the current reader "+width+" "+mode,async t=>{
  const {p,panel,directory,pick,button,state,calls}=await mount(t,width,760,false,true,6000);
  const app={...state.app,id:"east",name:"Project planner"};
  const sibling={...state.app,id:"west",name:"Reading list"};
  const data=()=>({items:[app,{...sibling}],next:null,pins:[],discover:true});
  const entered=Promise.withResolvers(),held=Promise.withResolvers();
  t.after(()=>held.resolve(data()));
  let wait=false;
  state.hook=d=>{
    if(d.action!=="catalog")return null;
    if(wait&&d.filter==="all"){wait=false;entered.resolve();return held.promise;}
    return data();
  };
  await directory();
  const row=pick(app.name),heading=panel.locator(".ap-heading");
  await row.focus();
  const select=el=>{
    const text=(el.querySelector("strong")||el).firstChild;
    getSelection().setBaseAndExtent(text,4,text,0);
  };
  if(mode==="Back"){await row.click();await panel.locator(".ap-operation-row").first().waitFor();}
  else await row.evaluate(select);
  wait=true;
  const old=data();
  if(mode==="Back")await button("Back").click();
  else{state.appRevision++;await p.clock.fastForward(16000);}
  await entered.promise;
  assert.ok(await heading.evaluate(el=>el===document.activeElement));
  if(mode==="header")await heading.evaluate(select);
  sibling.name="Reading list revised";state.appRevision++;
  await p.clock.fastForward(16000);
  await pick(sibling.name).waitFor();
  const active=mode==="header"?heading:row;
  const inspect=el=>{
    const s=getSelection();
    return [document.activeElement===el,s.toString(),s.isCollapsed||el.contains(s.anchorNode)&&el.contains(s.focusNode)&&s.anchorOffset===4&&s.focusOffset===0];
  };
  const expected=[true,mode==="header"?"Find":mode==="row"?"Proj":"",true];
  assert.deepEqual(await active.evaluate(inspect),expected);
  const stale=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON().filter==="all");
  held.resolve(old);await stale;
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
  assert.deepEqual(await active.evaluate(inspect),expected);
  await pick(sibling.name).waitFor();
  assert.equal(calls.filter(d=>d.action==="catalog"&&d.filter==="all").length,3);
  assert.ok(calls.every(d=>d.action==="catalog"||mode==="Back"&&d.action==="tools"));
});

for(const width of [360,1180])for(const end of ["caption","title","outside"])
test("Catalog text drag keeps Find open until keyboard activation "+width+" "+end,async t=>{
  const {p,panel,directory,pick,state,calls}=await mount(t,width,760,false,true,6000);
  const app={...state.app,id:"east",name:"Studio planner east",provider:"Local reference"};
  const other={...state.app,id:"west",name:"Reading list"};
  state.hook=d=>d.action==="catalog"?{items:[other,app],next:null,pins:[],discover:true}:null;
  await directory();
  const row=pick(app.name);
  await pick(other.name).focus();await p.keyboard.press("Tab");
  const points=await row.evaluate((el,end)=>{
    const bounds=(selector,n)=>{
      const text=el.querySelector(selector).firstChild,r=new Range();
      r.setStart(text,0);r.setEnd(text,n);
      return r.getBoundingClientRect();
    };
    const start=bounds(".ap-catalog-source",5),finish=end==="title"?bounds("strong",1):start;
    const x=end==="outside"?Math.max(0,el.getBoundingClientRect().left-7):finish.left+.1,y=finish.y+finish.height/2;
    return {from:[start.right-.1,start.y+start.height/2],to:[x,y],inside:el.contains(document.elementFromPoint(x,y)),
      focused:document.activeElement===el};
  },end);
  assert.ok(points.focused);assert.equal(points.inside,end!=="outside");
  const inspect=el=>{
    const s=getSelection();
    return [document.activeElement===el,el.contains(s.anchorNode)&&el.contains(s.focusNode),s.toString(),s.anchorOffset,s.focusOffset];
  };
  await p.mouse.move(...points.from);await p.mouse.down();
  await p.mouse.move(...points.to,{steps:10});
  const selected=await row.evaluate(inspect);
  await p.mouse.up();
  assert.ok(selected[0]&&selected[1]);assert.match(selected[2],end==="title"?/Studio planner east\s*Local$/:/Local$/);
  assert.deepEqual(await row.evaluate(inspect),selected);
  const old=await row.elementHandle();
  other.name="Reading list revised";state.appRevision++;await p.clock.fastForward(16000);
  await pick(other.name).waitFor();
  assert.deepEqual(await row.evaluate(inspect),selected);
  assert.equal(await old.evaluate(el=>{if(el.isConnected)return false;el.click();return true;}),true);
  assert.deepEqual(await row.evaluate(inspect),selected);
  assert.ok(calls.every(d=>d.action==="catalog"));
  await p.keyboard.press(end==="caption"?"Space":"Enter");
  await panel.locator(".ap-operation-row").first().waitFor();
  assert.deepEqual(calls.filter(d=>d.action==="tools").map(d=>[d.app,d.revision]),[[app.id,app.revision]]);
});

test("Catalog click with unrelated selected text opens once and can retry a failed read",async t=>{
  const {panel,directory,pick,button,state,calls}=await mount(t);
  let fail=true;
  state.hook=d=>d.action==="tools"&&fail?{syntheticReadFailure:true}:null;
  await directory();
  const row=pick(state.app.name);await row.waitFor();
  await panel.locator(".ap-heading").evaluate(el=>getSelection().selectAllChildren(el));
  await row.click();await button("Try again").waitFor();
  const reads=()=>calls.filter(d=>d.action==="tools").map(d=>[d.app,d.revision]);
  const exact=[state.app.id,state.app.revision];
  assert.deepEqual(reads(),[exact]);
  fail=false;await button("Try again").click();
  await panel.locator(".ap-operation-row").first().waitFor();
  assert.deepEqual(reads(),[exact,exact]);
  await button("Back").click();
  assert.ok(await row.evaluate(el=>el===document.activeElement));
});

for(const width of [320,1180])for(const origin of ["workspace","chat"])for(const close of ["close","back then close"])
test("Find Knowledge handoff · exact current reader round trip "+width+" "+origin+" "+close,async t=>{
 const {p,panel,directory,find,pick,button,search,calls,state}=await mount(t,width,width===320?760:856,false,false,10000);
 const draft=p.locator("#draft"),text="Keep this private fictional draft.";
 if(origin==="chat"){
   await p.locator('#root [data-member="coordinator"]').click();
   await draft.fill(text);await p.locator("#send .apps-add").click();await p.locator(".apps-browse").click();
 }else await directory();
 await panel.getByLabel("Filter results").selectOption({label:"Tools & skills"});
 await find();const hit=pick("Release helper");await hit.waitFor();await hit.scrollIntoViewIfNeeded();
 await hit.press("Enter");await panel.getByText("Current text for tool:1",{exact:true}).waitFor();
 const open=button("Open in Knowledge");await open.press("Enter");
 const knowledge=p.locator("#knowledge");await p.locator("#knowledge-detail").getByText("Current text for tool:1",{exact:true}).waitFor();
 if(close==="back then close"){await p.locator("#knowledge-back").press("Enter");await p.locator("#knowledge-detail").waitFor({state:"hidden"});}
 const start=calls.length;
 await p.locator("#knowledge-close").press("Enter");await knowledge.waitFor({state:"hidden"});
 await panel.getByText("Current text for tool:1",{exact:true}).waitFor();
 assert.deepEqual(calls.slice(start),[{action:"knowledge",key:"tool:1"}]);
 assert.ok(await open.evaluate(e=>e===document.activeElement));
 await button("Back").press("Enter");await hit.waitFor();
 assert.equal(await search.inputValue(),"release");
 assert.equal(await panel.getByLabel("Filter results").inputValue(),"tools");
 assert.ok(await hit.evaluate(e=>e===document.activeElement));
 if(origin==="chat")assert.equal(await draft.inputValue(),text);
 assert.ok(calls.every(x=>["catalog","discover","knowledge"].includes(x.action)));
});

for(const width of [320,1180])test("Find Knowledge handoff · explicit citation moves to current composer "+width,async t=>{
 const {p,panel,find,pick,button,calls,state}=await mount(t,width,width===320?760:856,false,false,10000);
 const draft=p.locator("#draft"),text="Keep the current fictional draft.";
 await p.locator('#root [data-member="coordinator"]').click();await draft.fill(text);
 await p.locator("#send .apps-add").click();await p.locator(".apps-browse").click();await find();
 await pick("Release helper").press("Enter");await panel.getByText("Current text for tool:1",{exact:true}).waitFor();
 await button("Open in Knowledge").press("Enter");
 await p.locator("#knowledge-detail").getByText("Current text for tool:1",{exact:true}).waitFor();
 await p.locator("#knowledge-detail").getByRole("button",{name:"Cite in draft",exact:true}).press("Enter");
 await p.locator("#knowledge").waitFor({state:"hidden"});await panel.waitFor({state:"hidden"});
 const value=await draft.inputValue();
 assert.ok(value.startsWith(text+"\n")&&value.includes("tool:1")&&value.includes("Release helper"));
 assert.ok(await draft.evaluate(e=>e===document.activeElement));
 assert.ok(calls.every(x=>["catalog","discover","knowledge"].includes(x.action)));
});

for(const width of [320,1180])test("Find Knowledge handoff · current withdrawal on return "+width,async t=>{
 const {p,panel,directory,find,pick,button,rows,calls}=await mount(t,width,760,false,false,10000);
 await directory();await find();await pick("Release helper").press("Enter");
 await panel.getByText("Current text for tool:1",{exact:true}).waitFor();
 await button("Open in Knowledge").press("Enter");
 await p.locator("#knowledge-detail").getByText("Current text for tool:1",{exact:true}).waitFor();
 rows.splice(rows.findIndex(r=>r.id==="tool:1"),1);
 const start=calls.length;
 await p.locator("#knowledge-close").press("Enter");
 await panel.getByText("This result changed or is no longer available.",{exact:true}).waitFor();
 assert.equal(await button("Open in Knowledge").count(),0);
 assert.equal(await panel.getByText("Current text for tool:1",{exact:true}).count(),0);
 assert.deepEqual(calls.slice(start),[{action:"knowledge",key:"tool:1"}]);
});
test("Find Knowledge handoff · newer chat navigation retires return",async t=>{
 const {p,panel,directory,find,pick,button,search,calls}=await mount(t,1180,856,false,false,10000);
 await p.locator('#root [data-member="coordinator"]').click();
 await p.locator("#send .apps-add").click();await p.locator(".apps-browse").click();await find();
 await pick("Release helper").press("Enter");await panel.getByText("Current text for tool:1",{exact:true}).waitFor();
 await button("Open in Knowledge").press("Enter");
 await p.locator("#knowledge-detail").getByText("Current text for tool:1",{exact:true}).waitFor();
 assert.ok(await p.locator("#knowledge").evaluate(el=>!el.matches(":modal")));
 const start=calls.length;
 await p.locator("#close").press("Enter");
 await p.locator("#detail").waitFor({state:"hidden"});await p.locator("#knowledge").waitFor({state:"hidden"});
 await panel.waitFor({state:"hidden"});
 assert.ok(!calls.slice(start).some(x=>x.action==="knowledge"||x.action==="discover"));
 await directory();await search.waitFor();assert.equal(await search.inputValue(),"");
 await find("sam");await pick("Sam Ray").waitFor();
 assert.equal(await pick("Release helper").count(),0);
 assert.ok(!calls.slice(start).some(x=>x.action==="knowledge"||x.action==="discover"&&x.query!=="sam"));
});


test("Find Knowledge handoff · newer exact reference replaces already docked return",async t=>{
 const {p,panel,pick,button,find,search,calls}=await mount(t,1180,856,false,false,10000);
 const draft=p.locator("#draft"),text="Keep this private fictional draft.";
 await p.locator('#root [data-member="coordinator"]').click();await draft.fill(text);
 const browse=async()=>{await p.locator("#send .apps-add").click();await p.locator(".apps-browse").click();await find();};
 await browse();await pick("Release helper").press("Enter");
 await panel.getByText("Current text for tool:1",{exact:true}).waitFor();
 await button("Open in Knowledge").press("Enter");
 const knowledge=p.locator("#knowledge");
 await p.locator("#knowledge-detail").getByText("Current text for tool:1",{exact:true}).waitFor();
 assert.ok(await knowledge.evaluate(el=>el.open&&!el.matches(":modal")));
 await panel.waitFor({state:"hidden"});
 await browse();await pick("Release timing").press("Enter");
 await panel.getByText("Current text for knowledge:4",{exact:true}).waitFor();
 assert.ok(await knowledge.evaluate(el=>el.open&&!el.matches(":modal")));
 await button("Open in Knowledge").press("Enter");
 await p.locator("#knowledge-detail").getByText("Current text for knowledge:4",{exact:true}).waitFor();
 assert.ok(await knowledge.evaluate(el=>el.open&&!el.matches(":modal")));
 await panel.waitFor({state:"hidden"});
 const start=calls.length;
 await p.locator("#knowledge-close").press("Enter");await knowledge.waitFor({state:"hidden"});
 await panel.getByText("Current text for knowledge:4",{exact:true}).waitFor();
 assert.deepEqual(calls.slice(start),[{action:"knowledge",key:"knowledge:4"}]);
 assert.ok(await button("Open in Knowledge").evaluate(el=>el===document.activeElement));
 await button("Back").press("Enter");await pick("Release timing").waitFor();
 assert.equal(await search.inputValue(),"release");assert.ok(await pick("Release timing").evaluate(el=>el===document.activeElement));
 assert.equal(await draft.inputValue(),text);
 assert.ok(calls.every(x=>["catalog","discover","knowledge"].includes(x.action)));
});
