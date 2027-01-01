// The shipped owner and participant portals. No provider, messages or network.
const {after,before,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
const {headers}=require("../vercel.json");
const site="https://forms.example.invalid";
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
const button=(p,name)=>p.getByRole("button",{name,exact:true});
const shot=(p,name)=>process.env.STUDIO_TEST_SHOTS&&
  p.screenshot({path:path.join(process.env.STUDIO_TEST_SHOTS,"form-"+name+".png")});

async function mount(t,role="owner",width=390,access="on",clock=true){
  const owner=role==="owner",p=await browser.newPage({viewport:{width,height:840},
    hasTouch:width<600,offline:true,serviceWorkers:"block"});
  p.setDefaultTimeout(3500);
  const now=Math.floor(Date.now()/1000),errors=[],seen=[],state={},results=new Map();
  if(clock)await p.clock.install({time:new Date(now*1000)});
  p.on("pageerror",e=>{
    // Playwright's serviceWorkers:"block" injects a navigator.serviceWorker
    // read on every frame, even where the browser's sandbox forbids it.
    if(state.html&&state.frames&&!state.noPolicy&&[
      "Failed to read the 'serviceWorker' property from 'Navigator': Service worker is disabled because the context is sandboxed and lacks the 'allow-same-origin' flag.",
      "Service Worker is disabled because the context is sandboxed and lacks the 'allow-same-origin' flag"
    ].includes(e.message))return;
    errors.push(e.message);
  });
  t.after(async()=>{await p.close();assert.deepEqual(errors,[]);});
  const user={role,apps:true,email:role+"@example.invalid",expires_at:now+3600,channels:!owner,conversations:true};
  const human={id:"human-"+"7".repeat(32),name:"Janet Li"};
  const members=[{id:"coordinator",rank:"coordinator",name:"Aster",role:"Coordinator",sector:"studio"},
    {id:"eng",name:"Sam",role:"Engineer",sector:"engineering",manager_id:"coordinator"}];
  const room={id:8,title:"Infrastructure",latest:39,revision:7,updated_at:now,app_revision:1};
  const app={id:"lab",revision:"r1",name:"Build status",provider:"Test Lab",enabled:access==="on",
    permissions:{invoke:access!=="none",present:true,subscribe:true}};
  const tool={name:"check",version:"a".repeat(64),title:"Check a build",present:true,
    inputSchema:{type:"object",required:["build","stage"],properties:{
      build:{type:"string",title:"Build",minLength:2},stage:{type:"string",enum:["Test","Release"]}}}};
  const destination={thread:owner?"owner:eng":"group:8",root:0};
  const card={event:39,app:app.id,name:app.name,revision:app.revision,provider:app.provider,tool:tool.name,
    version:tool.version,destination,stamp:"s1",author:"Sam",audience:owner?"Private with Sam":"#Infrastructure · 3 people",
    mode:"form",summary:"Form · check",updated:now,can_fill:app.enabled,can_enable:access==="off"};
  const items=Array.from({length:39},(_,i)=>({id:i+1,created_at:now-45+i,member_id:"eng",body:"Checking build "+(i+1)}));
  Object.assign(items.at(-1),{body:"Shared an app form.",app_card:card});
  const log=action=>seen.filter(b=>b.action===action);
  function application(b){
    switch(b.action){
    case "catalog":return {items:[app],pins:[],next:null};
    case "tools":return {items:[tool],next:null};
    case "describe":return b.form_ref?{app,item:{...tool,form_ref:b.form_ref}}:{item:tool};
    case "view":return {app:app.id,revision:app.revision,tool:tool.name,version:tool.version,
      html:state.html,...(b.source?{summary:results.get(b.source).summary,data:results.get(b.source).data}:{})};
    case "view_check":return {current:app.enabled};
    case "shared":return {items:items.at(-1).app_card?[card]:[],next:null};
    case "preview":return {title:card.summary,audience:card.audience,form:true,stamp:"fresh",choices:[],post_id:"post1"};
    case "share":return {item:card};
    case "preferences":
      app.enabled=b.enabled;Object.assign(card,{stamp:"after",can_fill:true,can_enable:false});
      return {item:app};
    case "call":{
      const item={request_id:b.request_id,state:"succeeded",summary:"Build "+b.arguments.build+" passed.",
        present:true,app:b.app,revision:b.revision,tool:b.tool,version:b.version,data:{days:7},updated:now};
      if(state.html)Object.assign(item,{provider_view:true,provider_stamp:"a".repeat(32)});
      if(state.outcome)Object.assign(item,{state:state.outcome,summary:undefined,data:undefined});
      results.set(b.request_id,item);return {item};
    }
    case "receipt":return {item:results.get(b.request_id)};
    case "respond":return {event:b.event,submitted:true};
    default:throw Error("Unexpected action "+b.action);
    }
  }
  await p.route("**/*",async route=>{
    try{
      const req=route.request(),u=new URL(req.url());
      assert.equal(u.origin,site);
      if(u.pathname!=="/api/studio"){
        assert.match(u.pathname,/^\/(?:[\w-]+\.(js|css|svg)|(?:p01|team)\.png|app-sandbox\.html)?$/);
        if(u.pathname==="/app-sandbox.html")state.frames=(state.frames||0)+1;
        return await route.fulfill({path:path.join(__dirname,"../portal",u.pathname==="/"?"index.html":u.pathname),
          headers:Object.fromEntries(headers.filter(r=>new RegExp("^"+r.source+"$").test(u.pathname)&&
              !(state.noPolicy&&r.source==="/app-sandbox.html"))
            .flatMap(r=>r.headers.map(h=>[h.key,h.value])))});
      }
      const op=u.searchParams.get("op"),member=u.searchParams.get("member"),root=Number(u.searchParams.get("root"));
      if(req.method()==="POST")assert.equal(op,"apps");
      let json;
      switch(op){
      case "session":json=user;break;
      case "snapshot":json={now,members,version:1,usage:{calls:0,budget:1},enabled:false,projects:[],activity:[],cases:[],
        app_revision:room.app_revision};break;
      case "conversations":json={channels:[room]};break;
      case "messages":json={member,items:member==="eng"?items:[]};break;
      case "channel-list":json={...human,channels:[room],members,tasks:[]};break;
      case "channel-read":case "conversation":
        json={thread:"group:8",group:{...room,members:["eng"],people:[human]},names:{[human.id]:human.name},
          ...(root?{root:items.find(row=>row.id===root),items:[]}: {items})};break;
      case "apps":{
        const body=req.postDataJSON();seen.push(body);
        if(state.wait===body.action)await state.gate;
        if(body.form_ref&&(!card.can_fill||card.stamp!==body.form_ref.stamp))
          return await route.fulfill({status:410,json:{error:"This form changed. Reopen it from the chat."}});
        if(state.fail===body.action)return await route.fulfill({status:state.status||503,json:{error:"Unavailable"}});
        if(body.action==="view_check"&&!app.enabled)
          return await route.fulfill({status:409,json:{error:"Check access."}});
        json=application(body);
        if(state.conflictAfter===body.action)return await route.fulfill({status:409,json:{error:"Check the original receipt."}});
        if(state.drop===body.action){state.drop=null;return await route.abort();}
        break;
      }
      default:throw Error("Unexpected request "+op);
      }
      await route.fulfill({json});
    }catch(e){errors.push(e.message);await route.abort().catch(()=>{});}
  });
  await p.goto(site,{waitUntil:"domcontentloaded"});
  if(owner)await p.locator('#branches [data-member="eng"]').click();
  const row=p.locator((owner?"#messages":".ph-main .ph-feed")+' [data-message="39"] .ap-card');
  await row.waitFor();
  const poll=async()=>{
    const tick=p.waitForResponse(r=>r.url().includes(owner?"op=snapshot":"op=channel-list"),{timeout:12000});
    if(clock)await p.clock.fastForward(6100);
    await tick;
  };
  return {p,app,tool,card,state,row,log,items,room,poll};
}
for(const role of ["owner","participant"])for(const width of [320,390,1320]){
  test(role+" fills the exact operation privately at "+width,async t=>{
    const {p,app,tool,card,row,log,poll}=await mount(t,role,width);
    await poll();
    assert.deepEqual(log("describe"),[]);assert.deepEqual(log("call"),[]);
    assert.match(await row.innerText(),/Test Lab · lab/);
    await shot(p,role+"-"+width);
    await button(row,"Fill privately").click();
    const input=row.locator("input"),run=button(row,"Run privately");
    await input.fill("7");await run.click();assert.deepEqual(log("call"),[]);
    await input.fill("735");await run.click();assert.deepEqual(log("call"),[]);
    await row.locator("select").selectOption({label:"Test"});
    await input.focus();await input.evaluate(el=>el.setSelectionRange(2,2));
    await poll();
    assert.deepEqual(await input.evaluate(el=>[el===document.activeElement,el.selectionStart,el.value]),[true,2,"735"]);
    assert.equal(await row.evaluate(n=>n.scrollWidth<=n.clientWidth+1),true);
    await shot(p,"edit-"+role+"-"+width);
    await run.click();
    await p.getByText("Only you in Studio",{exact:true}).waitFor();
    const form_ref={event:39,destination:card.destination,stamp:card.stamp};
    assert.deepEqual(log("describe"),[{action:"describe",app:app.id,revision:app.revision,tool:tool.name,version:tool.version,form_ref}]);
    assert.deepEqual(log("shared"),[{action:"shared",destination:card.destination,events:[39]}]);
    assert.deepEqual(log("call")[0].form_ref,form_ref);
    assert.equal(log("call").length,1);
    assert.deepEqual(log("call")[0].arguments,{build:"735",stage:"Test"});
    assert.equal(log("call")[0].version,tool.version);
    assert.equal(log("share").length,0);
    assert.equal(log("preview").length,0);
  });
}

async function edit(row){
  await button(row,"Fill privately").click();
  await row.locator("input").first().fill("735");await row.locator("select").selectOption({label:"Test"});
}
async function pick(p,owner){
  await p.locator((owner?"#send":".ph-main")+" .apps-add").click();
  await p.locator(".apps-result").first().click();
  await p.locator(".ap-panel .ap-form").waitFor();
}
for(const role of ["owner","participant"]){
  test(role+" shares only a blank form, reviews audience and retries the same share",async t=>{
    const {p,card,log,state,tool}=await mount(t,role,role==="owner"?1320:320);
    await pick(p,role==="owner");
    await p.locator(".ap-panel .ap-field input").fill("Private draft");
    await button(p,"Share blank form…").click();
    const send=button(p,"Share form");
    await send.waitFor();
    const base={app:card.app,revision:card.revision,destination:card.destination,source:"form:"+tool.version+":"+tool.name};
    assert.deepEqual(log("preview"),[{action:"preview",...base}]);
    assert.equal(log("share").length,0);assert.equal(log("receipt").length,0);assert.equal(log("call").length,0);
    assert.ok((await p.locator(".ap-panel").innerText()).includes(card.audience));
    assert.doesNotMatch(await p.locator(".ap-panel").innerText(),/Private draft/);
    await shot(p,"review-"+role);
    state.drop="share";
    await send.click();
    await button(p,"Retry same share").click();
    await p.getByText("Shared in chat",{exact:true}).waitFor();
    assert.deepEqual(log("share"),Array(2).fill({action:"share",...base,mode:"form",stamp:"fresh",request_id:"post1"}));
    assert.deepEqual(log("receipt"),[]);assert.deepEqual(log("call"),[]);
    await button(p,"Back").click();
    assert.equal(await p.locator(".ap-panel .ap-field input").inputValue(),"Private draft");
    assert.equal(log("share").length,2);
  });
  test(role+" lost private reply uses one receipt with no automatic send",async t=>{
    const {p,row,log,state,poll}=await mount(t,role);
    await edit(row);state.drop="call";
    await row.locator("input").press("Enter");
    await button(p,"Check receipt").waitFor();
    await poll();
    assert.equal(log("receipt").length,0);
    await button(p,"Check receipt").click();
    await p.getByText("Only you in Studio",{exact:true}).waitFor();
    assert.equal(log("receipt")[0].request_id,log("call")[0].request_id);
    await button(p,"Back").click();await p.locator(".ap-panel .ap-form").waitFor();
    assert.equal(log("call").length,1);assert.equal(log("share").length,0);
  });
  test(role+" must enable for themselves and reopen the exact post",async t=>{
    const {p,row,log}=await mount(t,role,390,"off");
    assert.equal(await button(row,"Fill privately").count(),0);
    await button(row,"Open").click();await button(p,"Review app access").click();
    const enable=button(p,"Enable app");
    await enable.waitFor();assert.deepEqual(log("preferences"),[]);assert.deepEqual(log("describe"),[]);
    await enable.click();await button(p,"Back to form").click();
    const open=button(p,"Open private form");
    await open.waitFor();
    assert.equal(log("preferences")[0].from_event,39);
    assert.deepEqual(log("describe"),[]);
    await open.click();await p.locator(".ap-panel .ap-field input").fill("713");
    assert.equal(log("describe").length,1);assert.deepEqual(log("call"),[]);
  });
}
for(const [role,access] of [["owner","on"],["participant","none"]])
test("Blank invitation · Open shows the complete public title for "+role,async t=>{
  const {p,row,card,room,poll,log}=await mount(t,role,320,access);
  const draft=p.locator(role==="owner"?"#draft":".ph-main textarea");
  await draft.fill("Please check this later.");
  card.summary="Review the operating system compatibility checks, architecture support and outstanding release tasks for the current mobile build before publishing to the internal preview channel";
  room.app_revision++;await poll();
  const preview=row.getByText(card.summary,{exact:true}),open=button(row,"Open");
  await preview.waitFor();await open.focus();
  const measure=el=>({width:el.clientWidth,contentWidth:el.scrollWidth,height:el.clientHeight,contentHeight:el.scrollHeight});
  const compact=await preview.evaluate(measure);
  assert.ok(compact.contentHeight>compact.height,JSON.stringify(compact));
  await shot(p,"invitation-preview-"+role);
  await p.keyboard.press("Enter");
  const title=p.locator(".ap-panel").getByText(card.summary,{exact:true});
  await title.waitFor();await shot(p,"invitation-open-"+role);
  const detail=await title.evaluate(measure);
  assert.ok(detail.contentHeight<=detail.height+1&&detail.contentWidth<=detail.width+1,JSON.stringify(detail));
  if(access==="on")await button(p,"Open private form").waitFor();
  else assert.equal(await button(p,"Open private form").count(),0);
  await p.keyboard.press("Escape");await p.locator(".apps-host").waitFor({state:"hidden"});
  assert.ok(await open.evaluate(el=>el===document.activeElement));
  assert.equal(await draft.inputValue(),"Please check this later.");
  for(const action of ["describe","view","call","preferences","share","respond"])assert.deepEqual(log(action),[]);
});
test("A changed invitation refuses old input at submission",async t=>{
  const {p,row,card,tool,log}=await mount(t);
  Object.assign(tool,{provider_view:true,provider_stamp:"b".repeat(32)});
  await edit(row);card.stamp="changed";
  await button(row,"Run privately").click();await p.getByText(/This form changed/).waitFor();
  assert.equal(await button(p,"Run privately").isDisabled(),true);
  assert.equal(await button(p,"Open interactive view").count(),0);
  assert.equal(log("call").length,0);
  assert.deepEqual(log("view"),[]);
  assert.equal(log("describe").length,1);
});
for(const stage of ["shared","call"]){
  test("The inline form shows one specific progress indicator while waiting for "+stage,async t=>{
    const {p,row,state,log}=await mount(t,"participant",320);
    await edit(row);
    let release;
    state.wait=stage;state.gate=new Promise(ok=>{release=ok;});t.after(release);
    const pending=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action===stage);
    await button(row,"Run privately").click();await pending;
    await p.clock.fastForward(2200);
    const progress=p.locator(".ap-panel .still-loading");
    assert.deepEqual(await progress.allTextContents(),[stage==="shared"?
      "Still checking this form…":"Still waiting. You can check My results."]);
    release();await p.getByText("Only you in Studio",{exact:true}).waitFor();
    assert.equal(log("call").length,1);
  });
}
test("A temporary form check failure keeps the draft ready for an explicit retry",async t=>{
  const {p,row,state,log}=await mount(t,"participant",320);
  await edit(row);state.fail="shared";
  await button(row,"Run privately").click();
  await p.getByText(/Check your connection/).waitFor();
  assert.equal(await p.locator(".ap-panel .ap-form input").inputValue(),"735");
  assert.deepEqual(log("call"),[]);
  state.fail=null;
  await button(p,"Run privately").click();
  await p.getByText("Only you in Studio",{exact:true}).waitFor();
  assert.equal(log("call").length,1);
  assert.deepEqual(log("call")[0].arguments,{build:"735",stage:"Test"});
});
test("A conversation closed at the form check blocks both actions",async t=>{
  const {p,row,state,tool,log}=await mount(t,"participant",390);
  Object.assign(tool,{provider_view:true,provider_stamp:"b".repeat(32)});
  await edit(row);state.fail="shared";state.status=409;
  await button(row,"Run privately").click();
  await p.getByText("Unavailable",{exact:true}).waitFor();
  const form=p.locator(".ap-panel .ap-form");
  assert.equal(await button(p,"Run privately").isDisabled(),true);
  assert.equal(await button(p,"Open interactive view").count(),0);
  await form.locator("input").press("Enter");
  assert.equal(log("shared").length,1);
  assert.deepEqual(log("view"),[]);assert.deepEqual(log("call"),[]);
});
test("A conflict after sending the request still checks the original receipt",async t=>{
  const {p,row,state,log}=await mount(t);
  await edit(row);state.conflictAfter="call";
  await button(row,"Run privately").click();
  await p.locator(".ap-answer").waitFor();
  assert.equal(log("call").length,1);
  assert.equal(log("receipt")[0].request_id,log("call")[0].request_id);
});
test("A form withdrawn during submission releases the request and keeps the private draft out of chat",async t=>{
  const {p,row,card,state,log}=await mount(t,"participant",390);
  await edit(row);
  let release;
  state.wait="call";state.gate=new Promise(ok=>{release=ok;});
  const pending=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action==="call");
  await button(row,"Run privately").click();await pending;
  delete card.can_fill;release();
  await p.getByText(/This form changed/).waitFor();
  assert.equal(await button(p,"Run privately").isDisabled(),true);
  assert.equal(log("call").length,1);
  assert.deepEqual(log("receipt"),[]);assert.deepEqual(log("share"),[]);
  await button(p,"Close Apps").click();
  assert.doesNotMatch(await row.innerText(),/735/);
});
test("The publisher reviews the exact server supplied caption before sharing",async t=>{
  const {p,tool,log}=await mount(t,"owner",1320);
  tool.form_source="form:label:"+"d".repeat(64)+":"+JSON.stringify([tool.version,tool.name,"Build status"]);
  await pick(p,true);
  await button(p,"Share blank form…").click();await button(p,"Share form").click();
  await p.getByText("Shared in chat",{exact:true}).waitFor();
  assert.equal(log("preview")[0].source,tool.form_source);
  assert.equal(log("share")[0].source,tool.form_source);
  assert.deepEqual(log("call"),[]);
});
test("A stale post cannot open the schema and the new summary offers no action",async t=>{
  const {p,row,room,poll,log,card}=await mount(t);
  delete card.can_fill;
  await button(row,"Fill privately").click();
  await row.getByText(/This form changed/).waitFor();
  room.app_revision++;await poll();
  await button(row,"Fill privately").waitFor({state:"hidden"});
  await button(row,"Open").click();await p.locator(".ap-panel .ap-summary").waitFor();
  assert.doesNotMatch(await p.locator(".ap-panel").innerText(),/Open private form|Review app access/);
  assert.equal(log("describe").length,1);
  assert.equal(log("describe")[0].form_ref.event,39);
  assert.deepEqual(log("call"),[]);
});
test("Schema delay never steals the composer or submits a draft",async t=>{
  const {p,row,state,log}=await mount(t);
  let release;
  state.wait="describe";state.gate=new Promise(ok=>{release=ok;});
  const describe=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action==="describe");
  await button(row,"Fill privately").click();await describe;
  const draft=p.locator("#draft");await draft.fill("Do deploy.");await draft.evaluate(el=>el.setSelectionRange(2,2));
  release();await row.locator("input").waitFor();
  await p.keyboard.type(" not");assert.equal(await draft.inputValue(),"Do not deploy.");
  assert.deepEqual(log("call"),[]);
});
for(const [role,width,kind] of [["owner",1320,"large"],["participant",320,"large"],
  ["owner",320,"unsupported"],["participant",1320,"pending"]]){
  test("Delayed "+kind+" form preserves "+role+" typing and opens only on request",async t=>{
    const {p,row,state,log,tool}=await mount(t,role,width);
    if(kind==="large")for(const key of ["os","date","release"])tool.inputSchema.properties[key]={type:"string"};
    if(kind==="unsupported")tool.inputSchema.properties.build={type:"object"};
    if(kind==="pending"){
      await edit(row);state.drop="call";await button(row,"Run privately").click();
      await button(p,"Check receipt").waitFor();
      await button(p,"Close Apps").click();
    }
    let release;
    state.wait="describe";state.gate=new Promise(ok=>{release=ok;});t.after(release);
    const read=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action==="describe");
    const fill=button(row,"Fill privately");
    await fill.click();await read;
    await fill.evaluate(b=>b.click()); // Another activation during the same check
    await p.clock.fastForward(2100);await row.getByText(/Still checking/).waitFor();
    const draft=p.locator(role==="owner"?"#draft":".ph-main textarea");
    await draft.fill("Do deploy.");await draft.evaluate(el=>el.setSelectionRange(2,2));
    release();
    const again=button(row,"Open private form");
    await again.waitFor();
    await p.keyboard.type(" not");
    assert.deepEqual(await draft.evaluate(el=>[el===document.activeElement,el.value,el.selectionStart]),
      [true,"Do not deploy.",6]);
    assert.equal(log("describe").length,kind==="pending"?2:1);
    await again.click();
    if(kind==="pending")await button(p,"Check receipt").waitFor();
    else if(kind==="unsupported")await p.locator(".ap-panel").getByText(/can’t display yet/).waitFor();
    else await p.locator(".ap-panel .ap-field input").first().waitFor();
    assert.equal(log("call").length,kind==="pending"?1:0);
    assert.deepEqual(log("receipt"),[]);
    assert.deepEqual(log("share"),[]);
  });
}
test("A large form uses the same exact operation directly in the panel",async t=>{
  const {p,row,log,tool}=await mount(t,"participant",320);
  for(const key of ["os","date","release"])tool.inputSchema.properties[key]={type:"string"};
  await button(row,"Fill privately").click();await p.locator(".ap-panel .ap-field input").first().waitFor();
  assert.equal(await row.locator("input").count(),0);
  assert.equal(log("describe").length,1);assert.equal(log("tools").length,0);
  assert.equal(log("call").length,0);
});
for(const width of [320,1180])test("Exact enum · selected wide value is readable in the closed form at "+width,async t=>{
  const {p,row,log,tool}=await mount(t,"owner",width);
  const labels=["9007199254740992","9007199254740993"];
  tool.inputSchema.properties.build={type:"integer",title:"Build",enum:[JSON.rawJSON(labels[0]),JSON.rawJSON(labels[1]),7],default:JSON.rawJSON(labels[0])};
  await button(row,"Fill privately").click();
  const select=p.getByLabel("Build",{exact:true}),field=select.locator("xpath=.."),mirror=field.locator(".ap-exact-choice");
  await select.waitFor();
  const enlarge=()=>field.evaluate(el=>{const ns=[el,...el.querySelectorAll("*")],sizes=ns.map(n=>parseFloat(getComputedStyle(n).fontSize));ns.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*2+"px","important"));});
  await enlarge();
  const readable=async label=>{
    assert.equal(await select.locator(":checked").textContent(),label);
    assert.equal(await mirror.count(),1,"The complete current exact selection needs a wrapped visible label.");
    await mirror.waitFor();assert.equal(await mirror.textContent(),"Selected exact value: "+label);
    assert.equal(await mirror.getAttribute("aria-hidden"),"true");
    await mirror.scrollIntoViewIfNeeded();
    const geometry=await mirror.evaluate(el=>{
      const b=el.getBoundingClientRect(),r=new Range(),n=el.firstChild;let count=0,hit=0;
      for(let i=0;i<n.length;i++){if(!n.data[i].trim())continue;r.setStart(n,i);r.setEnd(n,i+1);const g=r.getBoundingClientRect();count++;
        if(g.width>0&&g.height>0&&g.left>=b.left-.6&&g.right<=b.right+.6&&g.top>=b.top-.6&&g.bottom<=b.bottom+.6&&el.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)))hit++;}
      return {count,hit,root:document.documentElement.scrollWidth};
    });
    assert.ok(geometry.count>16&&geometry.hit===geometry.count&&geometry.root<=width,JSON.stringify(geometry));
  };
  await readable(labels[0]);
  await select.selectOption({label:labels[1]});await readable(labels[1]);
  await select.selectOption({label:"7"});await mirror.waitFor({state:"hidden"});assert.equal(await mirror.textContent(),"");
  await select.selectOption("");await mirror.waitFor({state:"hidden"});assert.equal(await mirror.textContent(),"");
  await select.selectOption({label:labels[1]});await readable(labels[1]);
  await button(row,"Hide form").click();await select.waitFor({state:"detached"});
  await button(row,"Fill privately").click();await select.waitFor();await enlarge();await readable(labels[1]);
  assert.equal(await p.locator(".ap-exact-choice:not([hidden])").count(),1);
  assert.deepEqual(log("call"),[]);
});

test("A required manual choice and an exact wide integer stay intact on the wire",async t=>{
  const {p,row,log,tool}=await mount(t);
  tool.inputSchema.properties.build={type:"integer",enum:[JSON.rawJSON("9007199254740992"),JSON.rawJSON("9007199254740993")]};
  const sent=[];
  p.on("request",r=>{if(r.url().endsWith("?op=apps")&&r.postDataJSON().action==="call")sent.push(r.postData());});
  await button(row,"Fill privately").click();
  await row.locator("select").last().selectOption({label:"Test"});await button(row,"Run privately").click();
  assert.deepEqual(log("call"),[]);
  await row.locator("select").first().selectOption({label:"9007199254740993"});await button(row,"Run privately").click();
  await p.getByText("Only you in Studio",{exact:true}).waitFor();
  assert.equal(sent.length,1);assert.match(sent[0],/"build":9007199254740993\b/);
});
for(const [kind,invalid,valid,expected] of [["integer","735.00000000000001","7.3500e2",735],
  ["number","0.30000000000000001","0.3000",0.3]]){
  test("Free "+kind+" entry refuses a rounded value and accepts equivalent notation",async t=>{
    const {row,log,tool}=await mount(t);
    tool.inputSchema.properties.build={type:kind};
    await button(row,"Fill privately").click();
    await row.locator("select").last().selectOption({label:"Test"});
    const input=row.locator("input");
    await input.fill(invalid);await button(row,"Run privately").click();
    assert.equal(await input.evaluate(el=>el.validity.customError),true);
    assert.deepEqual(log("call"),[]);
    await input.fill(valid);await button(row,"Run privately").click();
    await row.page().getByText("Only you in Studio",{exact:true}).waitFor();
    assert.deepEqual(log("call").map(x=>x.arguments.build),[expected]);
  });
}
test("Chat and app drafts stay separate and return to the right event and caret",async t=>{
  const {p,row,log}=await mount(t,"owner",1320);
  await p.locator("#draft").fill("Leave this unsent");
  await edit(row);
  assert.equal(await p.locator("#draft").inputValue(),"Leave this unsent");
  await p.locator("#draft").fill("");
  const input=row.locator("input");
  await input.focus();await input.evaluate(el=>el.setSelectionRange(1,2));
  await p.locator('#chat-rail [data-thread="dm:coordinator"]').click();
  await row.waitFor({state:"hidden"});
  await pick(p,true);
  assert.equal(await p.locator(".ap-panel input").first().inputValue(),"");
  await button(p,"Close Apps").click();
  await p.locator('#chat-rail [data-thread="dm:eng"]').click();
  await button(row,"Fill privately").click();await input.waitFor();
  assert.deepEqual(await input.evaluate(el=>[el.value,el.selectionStart,el.selectionEnd]),["735",1,2]);
  assert.equal(await p.locator("#draft").inputValue(),"");
  await button(row,"Open").click();
  await button(p,"Open private form").click();
  assert.equal(await p.locator(".ap-panel .ap-field input").inputValue(),"735");
  assert.equal(await input.count(),0);
  assert.equal(log("call").length,0);
});
test("A changed operation version and a changed grant cannot silently run",async t=>{
  const {p,row,tool,log}=await mount(t);
  tool.version="b".repeat(64);
  await button(row,"Fill privately").click();
  await row.getByText(/no longer available/).waitFor();
  assert.equal(await row.locator("input").count(),0);
  tool.present=false;
  await pick(p,true);
  assert.equal(await button(p,"Share blank form…").count(),0);
  assert.equal(log("call").length,0);
});
test("Leaving before final confirmation cannot run on a later page",async t=>{
  const {p,row,state,log}=await mount(t,"owner",1320);
  await edit(row);
  let release;
  state.wait="shared";state.gate=new Promise(ok=>{release=ok;});
  const gate=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action==="shared");
  await button(row,"Run privately").click();await gate;
  await button(p,"Close Apps").click();
  release();await p.clock.fastForward(6500);
  await button(row,"Fill privately").click();await row.locator("input").waitFor();
  assert.equal(await row.locator("input").inputValue(),"735");
  assert.deepEqual(log("call"),[]);
});
test("An active private call reserves the same operation until its receipt",async t=>{
  const {p,row,state,log}=await mount(t,"participant",1320);
  await edit(row);
  let release;
  state.wait="call";state.gate=new Promise(ok=>{release=ok;});
  const call=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action==="call");
  await button(row,"Run privately").click();await call;await button(p,"Close Apps").click();
  await button(row,"Fill privately").click();
  await button(p,"Check receipt").waitFor();
  assert.equal(await button(p,"Run privately").isDisabled(),true);
  release();
  await p.getByText(/Request finished/).waitFor();
  await button(p,"Check receipt").click();
  await p.getByText("Only you in Studio",{exact:true}).waitFor();
  assert.equal(log("call").length,1);
  assert.equal(log("receipt")[0].request_id,log("call")[0].request_id);
});

test("Shared lists an invitation and opens the pinned private operation without a present grant",async t=>{
  const {p,app,log,card}=await mount(t,"participant");
  app.permissions.present=false;
  await p.locator(".ph-main .apps-add").click();await p.locator(".apps-shared").click();
  const entry=p.locator(".ap-row").first();await entry.waitFor();
  assert.match(await entry.innerText(),/Build status · Form/);
  await entry.click();
  const open=button(p,"Open private form");
  await open.waitFor();assert.deepEqual(log("describe"),[]);
  await open.click();await p.locator(".ap-panel input").first().waitFor();
  assert.equal(log("describe")[0].version,card.version);
  assert.equal(log("tools").length,0);assert.equal(await button(p,"Share blank form…").count(),0);
  assert.equal(log("call").length,0);
});
test("The discussion root stays in the blank review without sending the thread draft",async t=>{
  const {p,log,card}=await mount(t,"owner",1320);
  card.destination={thread:"group:8",root:0};
  await p.locator('#chat-rail [data-thread="group:8"]').click();
  const row=p.locator('#messages [data-message="38"]');
  await row.locator(".message-more").click();
  await row.getByRole("menuitem",{name:"Reply in thread",exact:true}).click();
  await p.locator("#discussion-draft").fill("Leave this out");
  await p.locator(".discussion-compose .apps-add").click();
  await p.locator(".apps-result").first().click();
  await button(p,"Share blank form…").click();await button(p,"Share form").waitFor();
  assert.deepEqual(log("preview")[0].destination,{thread:"group:8",root:38});
  assert.doesNotMatch(JSON.stringify(log("preview")),/Leave this out/);
  await button(p,"Close Apps").click();
  assert.equal(await p.locator("#discussion-draft").inputValue(),"Leave this out");
  assert.deepEqual(log("share"),[]);assert.deepEqual(log("call"),[]);
});

// A tiny MCP Apps peer, served through the shipped relay and actual CSP.
// No scripts run when a message, a form or a result appears in the timeline.
const viewFixture=`<!doctype html>
<input id="build" value="735"><button disabled id="ask">Check</button><output></output>
<script>
 const send=body=>parent.postMessage({jsonrpc:"2.0",...body},"*");
 const ask=document.querySelector("#ask"),output=document.querySelector("output");
 let lastField;
 document.addEventListener("focusin",e=>lastField=e.target.matches("input")?e.target:null);
 addEventListener("focus",()=>{if(document.activeElement===document.body)lastField?.focus({preventScroll:true});});
 let schema;
 addEventListener("message",e=>{
   const msg=e.data,body=msg.params;
   if(msg.id===1){
     schema=msg.result.hostContext.toolInfo?.tool;
     send({method:"ui/notifications/initialized"});
   }else if(msg.method==="ui/notifications/tool-input"){
     output.textContent=JSON.stringify(body.arguments);
     ask.disabled=!schema;
   }else if(msg.method==="ui/notifications/tool-result"){
     output.textContent+=" "+body.content[0].text;
   }else if(msg.id===2){
     output.textContent=msg.error?.code===-32000?"Cancelled":msg.error?
       msg.error.code+" "+msg.error.message:(msg.result.isError?"Failed: ":"")+msg.result.content[0].text;
     // A view may move focus to its own result to announce the outcome.
     output.tabIndex=-1;
     output.focus();
   }else if(msg.id===3)output.textContent=String(msg.error?.code);
 });
 ask.onclick=()=>send({id:2,method:"tools/call",params:{name:schema.name,
   arguments:{build:document.querySelector("#build").value,stage:"Test"}}});
 send({id:1,method:"ui/initialize",params:{protocolVersion:"2026-01-26",
   appInfo:{name:"Independent viewer",version:"1"},appCapabilities:{}}});
</script>`;
async function interactive(t,role="owner",width=1320,shared=false){
  // Browser-wide clock control cannot run inside every sandboxed frame.
  // Exercise interactive views on the real host poll and response events.
  const self=await mount(t,role,width,"on",false);
  const {p,tool,state,log}=self;
  state.html=viewFixture;
  Object.assign(tool,{provider_view:true,provider_stamp:"b".repeat(32)});
  if(shared){
    await button(self.row,"Open").click();
    await button(p,"Open private form").click();
  }else await pick(p,role==="owner");
  const open=button(p,"Open interactive view");
  await open.waitFor();
  assert.deepEqual(log("view"),[]);
  assert.equal(state.frames,undefined);
  const frame=p.frameLocator(".ap-view-frame").frameLocator("iframe");
  const start=async()=>{await open.click();await frame.locator("#ask:enabled").waitFor();};
  return {...self,frame,start,open};
}
for(const [role,width] of [["owner",1320],["participant",320]]){
  test(role+" provider form and receipt use one exact approved operation",async t=>{
    const {p,log,frame,tool,state,open,start}=await interactive(t,role,width);
    await start();
    assert.deepEqual(p.frames().map(f=>f.url()),[site+"/",site+"/app-sandbox.html","about:srcdoc"]);
    for(const f of p.frames().slice(1))assert.equal(await f.evaluate(()=>window.origin),"null");
    await frame.locator("#ask").click();
    const review=p.locator(".ap-view-review");
    await review.waitFor();assert.match(await review.innerText(),/735/);
    assert.deepEqual(log("call"),[]);
    await button(p,"Go back").click();
    await frame.getByText("Cancelled").waitFor();
    await frame.locator("input").fill("748");
    await frame.locator("#ask").click();
    await button(p,"Run privately").click();
    await frame.getByText("Build 748 passed.").waitFor();
    const [request]=log("call");
    assert.equal(request.version,tool.version);
    assert.equal(request.provider_stamp,tool.provider_stamp);
    assert.deepEqual(request.arguments,{build:"748",stage:"Test"});
    await button(p,"Open private result").click();
    await open.waitFor();
    assert.equal(state.frames,1);
    await open.click();
    await frame.getByText("{} Build 748 passed.").waitFor();
    assert.equal(await frame.locator("#ask").isEnabled(),false);
    assert.equal(log("view")[1].source,request.request_id);
    assert.equal(log("view")[1].provider_stamp,"a".repeat(32));
    await button(p,"Back").click();
    await p.locator(".ap-answer").waitFor();
    assert.equal(p.frames().length,1);
    assert.equal(log("call").length,1);assert.deepEqual(log("share"),[]);
  });
  for(const action of ["selection","Tab","blur","immediate blur","outer frame","click away"])test(role+" Parcel planner across docks after "+action,async t=>{
    const {p,tool,state,log}=await mount(t,role,width,"on",false);
    state.html=require("node:fs").readFileSync(path.join(__dirname,"../ops/apps/parcel-planner/view.html"),"utf8");
    const names=["length_cm","width_cm","height_cm","weight_g"];
    Object.assign(tool,{name:"compare_parcels",title:"Compare parcel weights",provider_view:true,provider_stamp:"b".repeat(32),
      inputSchema:{type:"object",required:names,properties:Object.fromEntries(names.map(n=>[n,{type:"integer",minimum:1,maximum:n==="weight_g"?100000:200}]))}});
    await pick(p,role==="owner");await button(p,"Open interactive view").click();
    const frame=p.frameLocator(".ap-view-frame").frameLocator("iframe"),field=n=>frame.locator('[name="'+n+'"]');
    await frame.locator("#steps:enabled").waitFor();
    for(const [name,n] of Object.entries({length_cm:40,width_cm:30,height_cm:20}))await field(name).fill(String(n));
    await frame.locator("#next").click();
    const weight=field("weight_g");
    await weight.fill("2500");
    const outer=action==="outer frame";
    if(outer)assert.ok(await weight.evaluate(i=>document.hasFocus()&&document.activeElement===i));
    await button(p,"Expand app").click();await button(p,"Return to panel").click();
    if(outer){
      // Re-enter only the host frame. Expand left the provider without a field.
      assert.ok(await p.locator(".ap-view-frame").evaluate(e=>{
        e.focus({preventScroll:true});return document.activeElement===e;
      }));
      assert.ok(await weight.evaluate(()=>!document.hasFocus()&&document.activeElement===document.body));
    }else{
      await weight.click();await weight.evaluate(i=>i.setSelectionRange(0,2,"backward"));
    }
    if(action==="Tab"||action==="click away")await p.keyboard.press("Tab");
    if(action==="click away"){
      assert.equal(await weight.evaluate(()=>document.activeElement.id),"back");
      await frame.locator("#dimensions").click();
    }
    if(action==="blur")await weight.evaluate(i=>i.blur());
    const check=async()=>{
      const state=await weight.evaluate(async i=>{
        await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
        const active=document.activeElement;
        return [document.hasFocus(),active.name||active.id||active.tagName,i.value,i.selectionStart,i.selectionEnd,i.selectionDirection];
      });
      assert.deepEqual(state.slice(0,3),[true,action==="Tab"?"back":action==="selection"?"weight_g":"BODY","2500"]);
      if(action==="selection")assert.deepEqual(state.slice(3),[0,2,"backward"]);
    };
    if(!outer&&action!=="immediate blur"&&action!=="click away")await check();
    for(const w of [width===320?1320:390,width]){
      // No wait for paint between leaving the field and changing docks.
      if(action==="immediate blur"){
        const cleared=await weight.evaluate(i=>{
          i.focus();i.blur();
          return document.hasFocus()&&document.activeElement===document.body;
        });
        assert.equal(cleared,true);
      }
      await p.setViewportSize({width:w,height:w===width?840:710});
      await p.locator(w<600?".apps-host:modal":".apps-host[open]:not(:modal)").waitFor();
      await check();
    }
    if(action==="selection"){
      await p.keyboard.type("36");assert.equal(await weight.inputValue(),"3600");
    }
    assert.equal(state.frames,1);assert.equal(log("view").length,1);
    for(const key of ["call","share","receipt","respond","preview"])assert.deepEqual(log(key),[]);
  });
  test(role+" provider view can retain its own focused input through expand, restore and changing docks",async t=>{
    const {p,state,frame,log,start}=await interactive(t,role,width);
    await start();
    await frame.locator("input").fill("926");
    await button(p,"Expand app").click();
    await button(p,"Return to panel").click();
    await frame.locator("input").focus();
    await frame.locator("input").selectText();
    await p.setViewportSize({width:width===320?1320:390,height:710});
    await p.locator(width===320?".apps-host[open]:not(:modal)":".apps-host:modal").waitFor();
    await p.keyboard.type("735");
    assert.equal(await frame.locator("input").inputValue(),"735");
    await p.setViewportSize({width,height:844});
    await p.locator(width!==320?".apps-host[open]:not(:modal)":".apps-host:modal").waitFor();
    await p.keyboard.type("9");
    assert.equal(await frame.locator("input").inputValue(),"7359");
    assert.equal(state.frames,1);
    assert.equal(log("view").length,1);assert.deepEqual(log("call"),[]);
  });
}
for(const role of ["owner","participant"]){
  test(role+" can tab past the last provider control and return to Studio",async t=>{
    const {p,state,frame,log,start,open}=await interactive(t,role,role==="owner"?1320:320);
    await start();
    const end=frame.locator("#ask");
    await end.focus();
    await p.keyboard.press("Tab");
    const exit=button(p,"Leave interactive view");
    const box=await recheckGeometry(exit);
    assert.ok(box.focus&&box.focusVisible&&box.full&&box.hit,JSON.stringify(box));
    await p.keyboard.press("Enter");
    await open.waitFor();
    assert.equal(await p.locator(".ap-view-frame").count(),0);
    assert.equal(state.frames,1);assert.equal(log("view").length,1);
    assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);
  });
  test(role+" returns to an editable provider window before restoring a keyboard selection",async t=>{
    const {p,state,frame,log,start}=await interactive(t,role,1320);
    await start();
    const field=frame.locator("#build");
    await field.fill("748");
    await field.evaluate(el=>el.setSelectionRange(1,2,"backward"));
    const draft=p.locator(role==="owner"?"#draft":".ph-main textarea");
    await draft.fill("Keep this private.");
    await frame.locator("html[hidden][inert]").waitFor({state:"attached"});
    await field.evaluate(el=>{
      el.entered=[];
      window.addEventListener("focus",()=>{
        const root=document.documentElement;
        el.entered.push([root.hidden,root.inert]);
      });
    });
    await button(p,"Return to app").press("Enter");
    // Start editing as soon as the app appears. No waiting for field
    // focus, repair click, extra keystroke or delay.
    await p.frameLocator(".ap-view-frame").locator("iframe").waitFor({state:"visible"});
    assert.deepEqual(await field.evaluate(el=>[el.entered,el.selectionStart,el.selectionEnd,el.selectionDirection]),
      [[[false,false]],1,2,"backward"]);
    await p.keyboard.type("9");
    assert.equal(await field.inputValue(),"798");
    assert.equal(await draft.inputValue(),"Keep this private.");
    assert.equal(state.frames,1);assert.equal(log("view").length,1);
    assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);
  });
  test(role+" can switch between chat and an app that focuses its first field",async t=>{
    const {p,log,state,frame,open}=await interactive(t,role,1320);
    state.html=state.html.replace("ask.disabled=!schema;","ask.disabled=!schema;document.querySelector('input').focus();");
    let release;
    state.wait="view";state.gate=new Promise(ok=>{release=ok;});t.after(release);
    const request=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action==="view");
    await open.click();await request;
    const draft=p.locator(role==="owner"?"#draft":".ph-main textarea");
    await draft.fill("Do deploy.");await draft.evaluate(el=>el.setSelectionRange(2,2));
    release();await frame.locator("#ask:enabled").waitFor({state:"attached"});
    await p.keyboard.type(" not");assert.equal(await draft.inputValue(),"Do not deploy.");
    const resume=button(p,"Return to app");
    await resume.click();assert.equal(await frame.locator("input").inputValue(),"735");
    await frame.locator("input").fill("748");
    await draft.focus();await draft.evaluate(el=>el.setSelectionRange(7,13));
    await frame.locator("input").evaluate(el=>el.focus());
    await p.keyboard.type("publish");
    assert.equal(await draft.inputValue(),"Do not publish.");
    await resume.press("Enter");
    assert.equal(await frame.locator("input").inputValue(),"748");
    // Returning must re-enable real editing without remounting the form.
    await frame.locator("input").click();await p.keyboard.press("Home");
    await p.keyboard.type("9");
    assert.equal(await frame.locator("input").inputValue(),"9748");
    assert.equal(await draft.inputValue(),"Do not publish.");
    assert.equal(state.frames,1);assert.equal(log("view").length,1);
    assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);
  });
  test(role+" returns from chat and clicks a different app field without focus recovery",async t=>{
    const {p,log,state,frame,open}=await interactive(t,role,1320);
    state.html=state.html.replace("ask.disabled=!schema;","ask.disabled=!schema;document.querySelector('input').focus();");
    // Remove the fixture's own window-focus restoration. The new target
    // has never held focus and must receive the user's first real click.
    state.html=state.html.replace('<button disabled id="ask">','<p><input id="other" value="261"></p><button disabled id="ask">')
      .replace(/ let lastField;[\s\S]*? let schema;/,`
        const other=document.querySelector("#other");
        other.received=[];
        for(const type of ["pointerdown","click","keydown","input"])
          other.addEventListener(type,e=>{if(e.isTrusted)other.received.push(e.key||type);});
        let schema;`);
    assert.ok(!state.html.includes("lastField")&&state.html.includes("other.received"));
    let release;
    state.wait="view";state.gate=new Promise(ok=>{release=ok;});t.after(release);
    const request=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action==="view");
    await open.click();await request;
    const draft=p.locator(role==="owner"?"#draft":".ph-main textarea");
    await draft.fill("Do deploy.");await draft.evaluate(el=>el.setSelectionRange(2,2));
    release();await frame.locator("#ask:enabled").waitFor({state:"attached"});
    await p.keyboard.type(" not");assert.equal(await draft.inputValue(),"Do not deploy.");
    const resume=button(p,"Return to app");
    await resume.click();assert.equal(await frame.locator("#build").inputValue(),"735");
    await frame.locator("#build").fill("748");
    await draft.focus();await draft.evaluate(el=>el.setSelectionRange(7,13));
    await frame.locator("#build").evaluate(el=>el.focus());
    await p.keyboard.type("publish");
    assert.equal(await draft.inputValue(),"Do not publish.");
    await resume.press("Enter");
    assert.equal(await frame.locator("#build").inputValue(),"748");
    // Returning must re-enable real editing without remounting the form.
    const field=frame.locator("#other");
    await field.click();await p.keyboard.press("Home");
    await p.keyboard.type("9");
    const result=await field.evaluate(e=>({events:e.received,focused:e===document.activeElement&&document.hasFocus(),value:e.value}));
    assert.deepEqual(result,{events:["pointerdown","click","Home","9","input"],focused:true,value:"9261"});
    assert.equal(await frame.locator("#build").inputValue(),"748");
    assert.equal(await draft.inputValue(),"Do not publish.");
    assert.equal(state.frames,1);assert.equal(log("view").length,1);
    assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);
  });
}

async function visibility(p,hidden){
  await p.evaluate(hidden=>{
    Object.defineProperty(document,"hidden",{configurable:true,get:()=>hidden});
    document.dispatchEvent(new Event("visibilitychange"));
  },hidden);
}
for(const [role,width] of [["owner",1320],["participant",320]]){
  test(role+" rechecks a paused interactive form without another view or automatic call",async t=>{
    const {p,state,frame,log,start,room,poll}=await interactive(t,role,width,true);
    await start();
    await frame.locator("input").fill("854");
    await frame.locator("#ask").click();
    state.fail="shared";
    await button(p,"Run privately").click();
    const retry=button(p,"Try again");
    await retry.waitFor();
    assert.equal(await p.locator(".ap-view-review").isVisible(),false);
    assert.equal(await p.locator(".ap-view-frame").isVisible(),false);
    assert.equal(await frame.locator("input").inputValue(),"854");
    await shot(p,"paused-"+role);
    state.fail="view_check";
    await retry.click();
    await p.getByText(/Couldn’t check access/).waitFor();
    state.fail=null;
    room.app_revision++;
    await poll();
    await retry.waitFor();
    assert.deepEqual(log("call"),[]);
    await retry.press("Enter");
    await button(p,"Run privately").waitFor();
    assert.match(await p.locator(".ap-view-review").innerText(),/854/);
    assert.deepEqual(log("call"),[]);
    await button(p,"Go back").click();
    await frame.getByText("Cancelled").waitFor();
    assert.equal(await frame.locator("input").inputValue(),"854");
    await frame.locator("#ask").click();
    await button(p,"Run privately").click();
    await button(p,"Open private result").waitFor();
    assert.deepEqual(log("call").map(r=>r.arguments),[{build:"854",stage:"Test"}]);
    assert.equal(log("view").length,1);
    assert.ok(log("view_check").every(r=>r.form_ref.stamp==="s1"));
  });
  test(role+" clears private inputs if a paused form has changed",async t=>{
    const {p,frame,log,start,card,state,room,poll}=await interactive(t,role,width,true);
    await start();await frame.locator("input").fill("958");
    state.fail="view_check";room.app_revision++;
    await poll();await button(p,"Try again").waitFor();
    assert.equal(await p.locator(".ap-view-frame").isVisible(),false);
    state.fail=null;
    if(role==="owner")card.can_fill=false;
    else card.stamp="replacement";
    await button(p,"Try again").click();
    await p.getByText(/Access changed/).waitFor();
    assert.equal(p.frames().length,1);
    assert.equal(await button(p,"Run privately").count(),0);
    assert.deepEqual(log("call"),[]);
  });
  test(role+" keeps the receipt unavailable after Back until a provider request settles",async t=>{
    const {p,frame,log,start,state}=await interactive(t,role,width,true);
    await start();await frame.locator("#ask").click();
    let settle;
    state.wait=state.fail="call";state.status=410;
    state.gate=new Promise(ok=>{settle=ok;});t.after(settle);
    const pending=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON()?.action==="call");
    await button(p,"Run privately").click();await pending;
    await visibility(p,true);await visibility(p,false);
    const receipt=button(p,"Check receipt");
    await receipt.waitFor();assert.ok(await receipt.isDisabled());
    await button(p,"Back to Studio").click();
    await button(p,"Run privately").waitFor();
    assert.ok(await receipt.isDisabled());
    assert.ok(await button(p,"Run privately").isDisabled());
    settle();
    await p.getByText(/earlier request was declined/i).waitFor();
    assert.equal(await receipt.count(),0);
    assert.equal(log("call").length,1);assert.deepEqual(log("receipt"),[]);
  });
  for(const stage of ["catalog","describe"]){
    test(role+" retains provider settlement while Back waits for "+stage,async t=>{
      const {p,frame,log,start,state}=await interactive(t,role,width,true);
      await start();await frame.locator("#ask").click();
      const operation=name=>r=>r.url().endsWith("?op=apps")&&r.postDataJSON()?.action===name;
      const hold=name=>{
        state.wait=name;
        let release;
        state.gate=new Promise(ok=>{release=ok;});t.after(release);
        return release;
      };
      const finish=hold("call"),sending=p.waitForRequest(operation("call"));
      await button(p,"Run privately").click();
      const call=await sending;
      await visibility(p,true);await visibility(p,false);
      const receipt=button(p,"Check receipt");
      await receipt.waitFor();assert.ok(await receipt.isDisabled());
      const resume=hold(stage),reading=p.waitForRequest(operation(stage));
      await button(p,"Back to Studio").click();await reading;
      const refused=role==="participant";
      if(refused){state.fail="call";state.status=410;}
      const done=p.waitForEvent("requestfinished",r=>r===call);
      finish();await done;
      await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
      resume();
      if(refused){
        await p.getByText(/earlier request was declined/i).waitFor();
        assert.ok(await button(p,"Run privately").isDisabled());
        assert.equal(await button(p,"Open interactive view").count(),0);
        assert.equal(await receipt.count(),0);
        assert.deepEqual(log("receipt"),[]);
      }else{
        await receipt.click();await p.locator(".ap-answer").waitFor();
        assert.deepEqual(log("receipt").map(r=>r.request_id),[call.postDataJSON().request_id]);
      }
      assert.equal(log("call").length,1);
    });
  }
  for(const verifyFirst of [false,true]){
    test(role+" keeps a refused request out of receipts after a tab switch, check first="+verifyFirst,async t=>{
      const {p,frame,log,start,state}=await interactive(t,role,width,true);
      const operation=name=>r=>r.url().endsWith("?op=apps")&&r.postDataJSON()?.action===name;
      await start();await frame.locator("#ask").click();
      let settle,check;
      state.wait=state.fail="call";state.status=verifyFirst?410:400;
      state.gate=new Promise(ok=>{settle=ok;});t.after(settle);
      // The provider creates its review asynchronously. Start the request
      // timer only once the deliberately clicked approval control exists.
      const approve=button(p,"Run privately");await approve.waitFor({state:"visible"});
      assert.ok(await approve.isEnabled());
      const [request]=await Promise.all([p.waitForRequest(operation("call")),approve.click()]);
      await visibility(p,true);
      state.wait="view_check";state.gate=new Promise(ok=>{check=ok;});t.after(check);
      const checking=p.waitForRequest(operation("view_check"));
      await visibility(p,false);await checking;
      const receipt=button(p,"Check receipt");
      if(verifyFirst){
        check();await receipt.waitFor();
        assert.ok(await receipt.isDisabled());
        await p.getByText(/Still waiting/).waitFor();
      }
      const finished=p.waitForEvent("requestfinished",r=>r===request);
      settle();await finished;
      if(!verifyFirst)check();
      await p.getByText(/Request declined/).waitFor();
      assert.equal(await receipt.count(),0);
      assert.equal(log("call").length,1);assert.equal(log("view").length,1);
      assert.deepEqual(log("receipt"),[]);
      assert.deepEqual(log("share"),[]);
      await button(p,"Back to Studio").click();
      assert.equal(await p.locator(".ap-view-frame").count(),0);
    });
  }
  for(const lost of [false,true]){
    test(role+" points to the exact private receipt after returning to a hidden tab, loss="+lost,async t=>{
      const {p,frame,log,start,state}=await interactive(t,role,width,true);
      await start();await frame.locator("#ask").click();
      let release;
      state.wait="call";state.gate=new Promise(ok=>{release=ok;});t.after(release);
      if(lost)state.drop="call";
      const outgoing=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action==="call");
      await button(p,"Run privately").click();
      const call=await outgoing;
      const settled=p.waitForEvent(lost?"requestfailed":"requestfinished",r=>r===call);
      await visibility(p,true);
      release();await settled;
      assert.equal(await p.locator(".ap-view-frame").count(),0);
      if(lost)state.fail="view_check";
      await visibility(p,false);
      if(lost){
        await button(p,"Try again").waitFor();
        assert.deepEqual(log("receipt"),[]);
        state.fail=null;await button(p,"Try again").click();
      }
      await button(p,"Check receipt").waitFor();
      assert.equal(await button(p,"Open again").count(),0);
      assert.equal(log("view_check").at(-1).form_ref.stamp,"s1");
      assert.deepEqual(log("receipt"),[]);
      await shot(p,"return-"+role);
      await button(p,"Check receipt").click();await p.locator(".ap-answer").waitFor();
      assert.deepEqual(log("receipt").map(r=>r.request_id),[call.postDataJSON().request_id]);
      assert.equal(log("view").length,1);
      assert.equal(log("call").length,1);
    });
  }
}
test("A provider request with a lost response opens the right receipt",async t=>{
  const {p,log,frame,state,start}=await interactive(t,"participant",390);
  state.drop="call";
  await start();await frame.locator("#ask").click();
  await button(p,"Run privately").press("Enter");
  await frame.getByText(/-32001 .*unconfirmed/).waitFor({state:"attached"});
  assert.ok(await p.locator(".ap-view-slot").evaluate(el=>el.inert&&getComputedStyle(el).display==="none"));
  assert.equal(await p.getByText("No confirmation yet").isVisible(),true);
  assert.equal(await button(p,"Return to app").count(),0);
  assert.ok(await button(p,"Check receipt").evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Enter");
  await p.locator(".ap-answer").waitFor();
  assert.equal(log("call").length,1);assert.equal(log("receipt")[0].request_id,log("call")[0].request_id);
  assert.equal(state.frames,1);
});
test("A delayed private receipt keeps a newer chat edit focused",async t=>{
  const {p,log,frame,state,start}=await interactive(t);
  await start();await frame.locator("#ask").click();
  let release;
  state.wait="call";state.drop="call";state.gate=new Promise(ok=>{release=ok;});t.after(release);
  // The provider frame opens its review asynchronously. Start the existing
  // request deadline only after the native approval control is ready.
  const approve=button(p,"Run privately");await approve.waitFor({state:"visible"});
  assert.ok(await approve.isEnabled());
  await Promise.all([
    p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action==="call"),
    approve.press("Enter")
  ]);
  const draft=p.locator("#draft");
  await draft.fill("Do deploy.");await draft.evaluate(el=>el.setSelectionRange(2,2));
  release();await button(p,"Check receipt").waitFor();
  await frame.getByText(/-32001 .*unconfirmed/).waitFor({state:"attached"});
  await p.keyboard.type(" not");assert.equal(await draft.inputValue(),"Do not deploy.");
  assert.equal(log("call").length,1);assert.deepEqual(log("receipt"),[]);
});
for(const [role,outcome] of [["owner","saved"],["participant","saved"],["participant","lost"],["owner","refused"]]){
  test(role+" editing during a "+outcome+" reply keeps the selection and the next keystrokes",async t=>{
    const {p,log,frame,state,start}=await interactive(t,role,1320);
    await start();await frame.locator("input").fill("836");await frame.locator("#ask").click();
    let release;
    state.wait="call";state.gate=new Promise(ok=>{release=ok;});t.after(release);
    if(outcome==="lost")state.drop="call";
    if(outcome==="refused"){state.fail="call";state.status=400;}
    const pending=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action==="call");
    await button(p,"Run privately").press("Enter");await pending;
    const draft=p.locator(role==="owner"?"#draft":".ph-main textarea");
    await draft.fill("Keep note private.");await draft.evaluate(el=>el.setSelectionRange(5,9));
    release();
    const expected=outcome==="lost"?/-32001 .*unconfirmed/:outcome==="refused"?/^-32003/:/Build 836 passed/;
    await frame.getByText(expected).waitFor({state:"attached"});
    await p.locator(".ap-view-summary").waitFor();
    assert.deepEqual(await draft.evaluate(el=>[el===document.activeElement,el.selectionStart,el.selectionEnd]),[true,5,9]);
    await p.keyboard.type("text");
    assert.deepEqual(await draft.evaluate(el=>[el.value,el.selectionStart,el.selectionEnd]),["Keep text private.",9,9]);
    if(outcome==="lost"){
      assert.equal(await button(p,"Return to app").count(),0);
      await button(p,"Check receipt").click();await p.locator(".ap-answer").waitFor();
      assert.equal(log("receipt")[0].request_id,log("call")[0].request_id);
    }else{
      await button(p,"Return to app").click();
      await frame.getByText(expected).waitFor();
      assert.equal(await frame.locator("input").inputValue(),"836");
      assert.deepEqual(log("receipt"),[]);
    }
    assert.equal(state.frames,1);assert.equal(log("call").length,1);
    assert.equal(await draft.inputValue(),"Keep text private.");
  });
}
for(const [stateName,text] of [["failed","Failed: The operation failed."],
  ["withheld","-32002 This result is unavailable. Check the private receipt in Studio."],
  ["rejected","-32003 Studio declined this request. Check the form."],
  ["unconfirmed","-32001 The outcome is unconfirmed. Check the private receipt in Studio."]]){
  test("The provider sees the correct "+stateName+" outcome after approval",async t=>{
    const {p,log,frame,state,start}=await interactive(t);
    if(stateName==="rejected"){state.fail="call";state.status=400;}
    else state.outcome=stateName;
    await start();await frame.locator("#ask").click();await button(p,"Run privately").click();
    const active=stateName==="rejected";
    await frame.getByText(text,{exact:true}).waitFor({state:active?"visible":"attached"});
    assert.deepEqual(await p.locator(".ap-view-slot").evaluate(el=>
      [!el.inert,getComputedStyle(el).display!=="none"]),[active,active]);
    assert.equal(await button(p,"Check receipt").count(),stateName==="rejected"?0:1);
    assert.equal(log("call").length,1);
    assert.deepEqual(log("receipt"),[]);
    assert.deepEqual(log("share"),[]);
  });
}
test("A numeric schema the provider cannot display points back to the exact form",async t=>{
  const {p,tool,state,log}=await mount(t);
  state.html=viewFixture;
  Object.assign(tool,{provider_view:true,provider_stamp:"b".repeat(32)});
  tool.inputSchema.properties.build={type:"integer",enum:[JSON.rawJSON("9007199254740992"),JSON.rawJSON("9007199254740993")]};
  await pick(p,true);
  const build=p.getByLabel("Build",{exact:true});
  await build.selectOption({label:"9007199254740993"});
  await button(p,"Open interactive view").click();
  await p.getByText(/standard Studio form to keep the exact values/).waitFor();
  assert.equal(state.frames,undefined);
  assert.equal(await button(p,"Open again").count(),0);
  await button(p,"Back to Studio").click();
  assert.equal(await build.locator(":checked").innerText(),"9007199254740993");
  assert.deepEqual(log("call"),[]);
});
test("A provider view cannot call another tool or supply an inexact integer",async t=>{
  const {p,frame,log,start}=await interactive(t);
  await start();
  for(const [name,n,code] of [["different",1,-32601],["check",Number.MAX_SAFE_INTEGER+1,-32602]]){
    await frame.locator("input").evaluate((_,{name,n})=>{
      parent.postMessage({jsonrpc:"2.0",id:3,method:"tools/call",params:{name,arguments:{build:n}}},"*");
    },{name,n});
    await frame.getByText(String(code)).waitFor();
  }
  assert.equal(await p.locator(".ap-view-review").count(),0);
  assert.deepEqual(log("call"),[]);
});
test("Confirmed withdrawal retires an open provider review without submission",async t=>{
  const {p,app,frame,room,log,poll,start}=await interactive(t);
  await start();await frame.locator("#ask").click();await p.locator(".ap-view-review").waitFor();
  app.enabled=false;room.app_revision++;
  await poll();await button(p,"Back to Studio").waitFor();
  assert.equal(p.frames().length,1);
  assert.equal(await button(p,"Run privately").count(),0);
  assert.equal(log("view_check").length,1);assert.deepEqual(log("call"),[]);
});
test("A delayed provider response cannot reopen a closed form",async t=>{
  const {p,open,state,log}=await interactive(t);
  let release;
  state.wait="view";state.gate=new Promise(ok=>{release=ok;});
  const reply=p.waitForResponse(r=>r.url().endsWith("?op=apps")&&r.request().postDataJSON().action==="view");
  await open.click();await button(p,"Close Apps").click();release();await reply;
  await pick(p,true);await open.waitFor();
  assert.equal(state.frames,undefined);assert.equal(log("view").length,1);
  assert.deepEqual(log("call"),[]);
});
test("A missing sandbox policy cannot receive a provider document",async t=>{
  const {p,state,open,log}=await interactive(t);
  state.noPolicy=true;
  await open.click();
  await p.locator(".ap-view-frame").waitFor({state:"attached"});
  await button(p,"Back to Studio").click({timeout:15000});await open.waitFor();
  assert.equal(state.frames,1);assert.equal(p.frames().length,1);
  assert.deepEqual(log("call"),[]);
});

const recheckGeometry=target=>target.evaluate(el=>{
 const r=el.getBoundingClientRect(),a=document.activeElement,host=el.closest(".apps-host"),
  area=el.closest(".ap-scroll,.ap-bar")?.getBoundingClientRect(),dialog=host.getBoundingClientRect();
 const top=Math.max(0,dialog.top,area?.top??0),bottom=Math.min(innerHeight,dialog.bottom,area?.bottom??innerHeight);
 const left=Math.max(0,dialog.left,area?.left??0),right=Math.min(innerWidth,dialog.right,area?.right??innerWidth);
 return {active:a.tagName+":"+a.textContent.slice(0,48),focus:a===el,focusVisible:el.matches(":focus-visible"),
   top:r.top,bottom:r.bottom,areaTop:top,areaBottom:bottom,full:r.top>=top&&r.bottom<=bottom&&r.left>=left&&r.right<=right,
   hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),
   visibleHit:Math.min(r.bottom,bottom)>Math.max(r.top,top)&&el.contains(document.elementFromPoint(r.x+r.width/2,(Math.max(r.top,top)+Math.min(r.bottom,bottom))/2)),disabled:!!el.disabled,
   appScroll:host.querySelector(".ap-scroll").scrollTop,barScroll:host.querySelector(".ap-bar").scrollTop};
});
for(const role of ["owner","participant"])for(const width of [320,1180])for(const failure of [true,false])test("Independent interactive access retry · "+role+" "+width+" "+(failure?"failed":"restored"),async t=>{
 const {p,state,frame,log,start}=await interactive(t,role,width,true);
 await start();await p.setViewportSize({width,height:340});
 await frame.locator("input").fill("854");await frame.locator("#ask").click();
 state.fail="shared";await button(p,"Run privately").press("Enter");
 const retry=button(p,"Try again"),message=p.locator(".ap-recheck [role=status]");
 await retry.waitFor();await message.filter({hasText:"Couldn’t check access"}).waitFor();
 await retry.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
 const before=await recheckGeometry(retry);assert.ok(before.focus&&before.full&&before.hit,JSON.stringify(before));
 let release;state.wait="view_check";state.fail=failure?"view_check":null;state.gate=new Promise(ok=>{release=ok;});t.after(release);
 const count=log("view_check").length,request=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON()?.action==="view_check");
 await p.keyboard.press("Enter");await request;
 await message.filter({hasText:"Checking access"}).waitFor();const pending=await recheckGeometry(message);
 release();
 if(failure){await message.filter({hasText:"Couldn’t check access"}).waitFor();await retry.waitFor();await p.waitForFunction(()=>!Array.from(document.querySelectorAll(".ap-bar button")).find(b=>b.textContent==="Try again").disabled);}
 else await p.locator(".ap-view-review:visible").waitFor();
 const target=failure?retry:p.locator(".ap-view-review strong").first(),after=await recheckGeometry(target);
 console.log("APP-RECHECK",JSON.stringify({role,width,failure,before,pending,after}));
 assert.equal(await frame.locator("input").inputValue(),"854");assert.equal(state.frames,1);assert.equal(log("view").length,1);
 assert.equal(log("view_check").length,count+1);assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);assert.deepEqual(log("share"),[]);
 assert.ok(pending.focus&&pending.full&&pending.hit,JSON.stringify(pending));
 assert.ok(after.focus&&after.full&&after.hit&&!after.disabled,JSON.stringify(after));
});

async function enlargeApp(p){
 await p.evaluate(()=>{
  const sheet=[...document.styleSheets].find(s=>s.href?.endsWith("/apps.css"));
  const reviewTitle=document.querySelector(".ap-panel .ap-view-review .ap-title");
  const titleSize=reviewTitle?parseFloat(getComputedStyle(reviewTitle).fontSize):16;
  // The actual computed sizes are doubled, including when compact rules
  // changed them. Future paused elements use the same native style values.
  const selectors=[
   [".ap-panel .ap-btn",14],[".ap-panel .ap-top h2",17],[".ap-panel .ap-view-identity .ap-title",13],
   [".ap-panel .ap-view-identity .ap-hint",13],[".ap-panel .ap-view-review .ap-title",titleSize],
   [".ap-panel .ap-view-review .ap-hint",13],[".ap-panel .ap-view-fields dt",13],[".ap-panel .ap-view-fields dd",15],
   [".ap-panel .ap-view-summary .ap-title",titleSize],[".ap-panel .ap-view-summary p",15],[".ap-panel .ap-view-banner",14]
  ];
  const sizes=selectors.map(([selector,fallback])=>{
   const element=document.querySelector(selector);return [selector,element?parseFloat(getComputedStyle(element).fontSize):fallback];
  });
  for(const [selector,size] of sizes)sheet.insertRule(selector+"{font-size:"+size*2+"px!important}",sheet.cssRules.length);
 });
}
for(const [width,height] of [[320,240],[320,340],[568,300]])test("Independent interactive enlarged pause · initial launcher "+width+"×"+height,async t=>{
 const {p,state,frame,log,start}=await interactive(t,"participant",width===568?390:width,true);
 await start();await p.setViewportSize({width,height});await frame.locator("input").fill("854");await frame.locator("#ask").click();
 await enlargeApp(p);const run=button(p,"Run privately"),retry=button(p,"Try again");
 await run.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});const before=await recheckGeometry(run);
 state.fail="shared";await p.keyboard.press("Enter");await retry.waitFor();
 const after=await recheckGeometry(retry);console.log("APP-ENLARGED-INITIAL",JSON.stringify({width,height,before,after}));
 if(process.env.STUDIO_TEST_SHOTS)await shot(p,"independent-enlarged-"+width+"x"+height);
 assert.equal(await frame.locator("input").inputValue(),"854");assert.equal(log("view").length,1);assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);assert.deepEqual(log("share"),[]);
 assert.ok(before.focus&&before.hit&&before.full,JSON.stringify(before));
 assert.ok(after.focus&&after.hit&&after.full,JSON.stringify(after));
});

async function pausedApp(t,role,width,height,large=false){
 const f=await interactive(t,role,width===568?390:width,true),{p,state,frame,log,start}=f;
 await start();await p.setViewportSize({width,height});await frame.locator("input").fill("854");await frame.locator("#ask").click();
 if(large)await enlargeApp(p);
 const run=button(p,"Run privately");await run.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
 const before=await recheckGeometry(run);assert.ok(before.focus&&before.full&&before.hit,JSON.stringify(before));
 state.fail="shared";await p.keyboard.press("Enter");
 const retry=button(p,"Try again"),message=p.locator(".ap-recheck [role=status]");
 await retry.waitFor();await message.filter({hasText:"Couldn’t check access"}).waitFor();
 return {...f,retry,message};
}
for(const [width,height] of [[320,240],[320,340],[568,300]])for(const failure of [true,false])test("Independent interactive enlarged access retry · "+width+"×"+height+" "+(failure?"failed":"restored"),async t=>{
 const {p,state,frame,log,retry,message}=await pausedApp(t,"participant",width,height,true);
 const initial=await recheckGeometry(retry);assert.ok(initial.focus&&initial.full&&initial.hit,JSON.stringify(initial));
 // Real reverse/forward Tab reaches both footer actions even in the smallest
 // enlarged panel, and native wheel reads all the long paused message.
 await p.keyboard.press("Shift+Tab");const back=await recheckGeometry(button(p,"Back to Studio"));
 assert.ok(back.focus&&back.full&&back.hit,JSON.stringify(back));
 await p.keyboard.press("Tab");const again=await recheckGeometry(retry);assert.ok(again.focus&&again.full&&again.hit,JSON.stringify(again));
 if(height===240){
  await message.evaluate(el=>el.scrollIntoView({block:"start",behavior:"instant"}));
  const word=last=>message.evaluate((el,last)=>{
   const n=el.firstChild,len=n.textContent.length,range=document.createRange();range.setStart(n,last?len-7:0);range.setEnd(n,last?len:7);
   const r=range.getBoundingClientRect(),area=el.closest(".ap-scroll").getBoundingClientRect();
   return r.top>=area.top&&r.bottom<=area.bottom&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  },last);
  assert.ok(await word(false),"First error word is readable");
  const pane=p.locator(".apps-host .ap-scroll"),r=await pane.boundingBox();await p.mouse.move(r.x+r.width/2,r.y+r.height/2);await p.mouse.wheel(0,3000);
  await p.waitForFunction(()=>{const el=document.querySelector(".apps-host .ap-scroll");return Math.abs(el.scrollTop-(el.scrollHeight-el.clientHeight))<=1;});
  assert.ok(await word(true),"Last error word is readable");assert.ok(await retry.evaluate(el=>el===document.activeElement));
 }
 let release;state.wait="view_check";state.fail=failure?"view_check":null;state.gate=new Promise(ok=>{release=ok;});t.after(release);
 const count=log("view_check").length,request=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON()?.action==="view_check");
 await p.keyboard.press("Enter");await request;await message.filter({hasText:"Checking access"}).waitFor();
 const pending=await recheckGeometry(message);release();
 if(failure){await message.filter({hasText:"Couldn’t check access"}).waitFor();await p.waitForFunction(()=>!Array.from(document.querySelectorAll(".ap-bar button")).find(b=>b.textContent==="Try again").disabled);}
 else await p.locator(".ap-view-review:visible").waitFor();
 const target=failure?retry:p.locator(".ap-view-review strong").first(),after=await recheckGeometry(target);
 console.log("APP-ENLARGED-RETRY",JSON.stringify({width,height,failure,pending,after}));
 assert.equal(log("view_check").length,count+1);assert.equal(await frame.locator("input").inputValue(),"854");
 assert.equal(state.frames,1);assert.equal(log("view").length,1);assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);assert.deepEqual(log("share"),[]);
 const readable=m=>m.focus&&(m.full&&m.hit||m.bottom-m.top>m.areaBottom-m.areaTop&&Math.min(m.bottom,m.areaBottom)-Math.max(m.top,m.areaTop)>20&&m.visibleHit);
 assert.ok(readable(pending),JSON.stringify(pending));
 if(failure)assert.ok(after.focus&&after.full&&after.hit,JSON.stringify(after));
 else{
  const readableTitle=await target.evaluate(el=>{
   const range=document.createRange();range.selectNodeContents(el);const lines=[...range.getClientRects()],area=el.closest(".ap-scroll").getBoundingClientRect();
   return lines.length>0&&lines.every(r=>r.top>=area.top&&r.bottom<=area.bottom&&r.left>=area.left&&r.right<=area.right&&
     el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));
  });
  assert.ok(after.focus&&after.full&&readableTitle,JSON.stringify(after));
 }
 if(process.env.STUDIO_TEST_SHOTS)await shot(p,"independent-enlarged-retry-"+width+"x"+height+"-"+failure);
 if(!failure){
  await p.keyboard.press("Tab");const edit=await recheckGeometry(button(p,"Go back"));assert.ok(edit.focus&&edit.full&&edit.hit,JSON.stringify(edit));
  await p.keyboard.press("Tab");const run=await recheckGeometry(button(p,"Run privately"));assert.ok(run.focus&&run.full&&run.hit,JSON.stringify(run));
  await p.keyboard.press("Shift+Tab");assert.ok(await button(p,"Go back").evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Enter");await frame.getByText("Cancelled",{exact:true}).waitFor();assert.equal(await frame.locator("input").inputValue(),"854");
  assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);
 }
});

for(const [role,width] of [["owner",320],["participant",1180]])test("Independent interactive access retry · definite withdrawal "+role+" "+width,async t=>{
 const {p,state,card,log,retry,message}=await pausedApp(t,role,width,340);
 let release;state.wait="view_check";state.fail=null;state.gate=new Promise(ok=>{release=ok;});t.after(release);
 const count=log("view_check").length,request=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON()?.action==="view_check");
 await retry.focus();await p.keyboard.press("Enter");await request;
 card.can_fill=false;release();
 await p.getByText(/Access changed/).waitFor();const back=await recheckGeometry(button(p,"Back to Studio"));
 console.log("APP-RECHECK-WITHDRAWN",JSON.stringify({role,width,back}));
 assert.equal(p.frames().length,1);assert.equal(await button(p,"Run privately").count(),0);
 assert.equal(log("view_check").length,count+1);assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);assert.deepEqual(log("share"),[]);
 assert.ok(back.focus&&back.full&&back.hit,JSON.stringify(back));
});

for(const role of ["owner","participant"])for(const failure of [true,false])test("Independent interactive access retry guard · newer chat draft "+role+" "+failure,async t=>{
 const {p,state,frame,log,retry,message}=await pausedApp(t,role,1320,760);
 let release;state.wait="view_check";state.fail=failure?"view_check":null;state.gate=new Promise(ok=>{release=ok;});t.after(release);
 const count=log("view_check").length,request=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON()?.action==="view_check");
 await retry.focus();await p.keyboard.press("Enter");await request;
 assert.ok(await message.evaluate(el=>el===document.activeElement));
 const draft=p.locator(role==="owner"?"#draft":".ph-main textarea");await draft.fill("Keep this draft.");await draft.evaluate(el=>el.setSelectionRange(5,9));
 release();
 if(failure)await message.filter({hasText:"Couldn’t check access"}).waitFor();
 else await p.locator(".ap-view-review:visible").waitFor();
 assert.deepEqual(await draft.evaluate(el=>[el===document.activeElement,el.value,el.selectionStart,el.selectionEnd]),[true,"Keep this draft.",5,9]);
 await p.keyboard.type("that");assert.equal(await draft.inputValue(),"Keep that draft.");
 assert.equal(await frame.locator("input").inputValue(),"854");assert.equal(log("view_check").length,count+1);
 assert.equal(state.frames,1);assert.equal(log("view").length,1);assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);assert.deepEqual(log("share"),[]);
});

for(const failure of [true,false])test("Independent interactive access retry guard · deliberately refocused status "+failure,async t=>{
 const {p,state,frame,log,retry,message}=await pausedApp(t,"participant",320,340);
 let release;state.wait="view_check";state.fail=failure?"view_check":null;state.gate=new Promise(ok=>{release=ok;});t.after(release);
 const request=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON()?.action==="view_check");
 await retry.focus();await p.keyboard.press("Enter");await request;assert.ok(await message.evaluate(el=>el===document.activeElement));
 await button(p,"Back to Studio").focus();await message.focus();assert.ok(await message.evaluate(el=>el===document.activeElement));
 release();
 if(failure){await message.filter({hasText:"Couldn’t check access"}).waitFor();assert.ok(await message.evaluate(el=>el===document.activeElement));}
 else{
  await p.locator(".ap-view-review:visible").waitFor();
  const title=await recheckGeometry(p.locator(".ap-view-review strong").first());
  console.log("APP-RECHECK-REFOCUS",JSON.stringify(title));assert.ok(title.focus&&title.full&&title.hit,JSON.stringify(title));
 }
 assert.equal(await frame.locator("input").inputValue(),"854");assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);assert.deepEqual(log("share"),[]);
});
for(const role of ["owner","participant"])test("Independent interactive access retry guard · close while pending "+role,async t=>{
 const {p,state,log,retry,message}=await pausedApp(t,role,1320,760);
 let release;state.wait="view_check";state.fail=null;state.gate=new Promise(ok=>{release=ok;});t.after(release);
 const request=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON()?.action==="view_check");
 await retry.focus();await p.keyboard.press("Enter");await request;assert.ok(await message.evaluate(el=>el===document.activeElement));
 const draft=p.locator(role==="owner"?"#draft":".ph-main textarea");await draft.fill("Draft remains.");
 await button(p,"Close Apps").click();await p.locator(".apps-host").waitFor({state:"hidden"});release();
 assert.equal(await draft.inputValue(),"Draft remains.");assert.equal(await p.locator(".apps-host:visible").count(),0);
 assert.equal(p.frames().length,1);assert.equal(log("view").length,1);assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);assert.deepEqual(log("share"),[]);
});

for(const role of ["owner","participant"])test("Independent interactive access retry guard · passive frame retains input "+role,async t=>{
 const {p,state,frame,log,start,room,poll}=await interactive(t,role,1320,true);
 await start();await frame.locator("input").fill("958");await frame.locator("input").focus();
 state.fail="view_check";room.app_revision++;await poll();
 const retry=button(p,"Try again"),message=p.locator(".ap-recheck [role=status]");await retry.waitFor();
 const before=await recheckGeometry(retry);assert.ok(before.focus&&before.full&&before.hit,JSON.stringify(before));
 let release;state.wait="view_check";state.fail=null;state.gate=new Promise(ok=>{release=ok;});t.after(release);
 const request=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON()?.action==="view_check");
 await p.keyboard.press("Enter");await request;assert.ok(await message.evaluate(el=>el===document.activeElement));
 release();await frame.locator("input").waitFor();await p.locator(".ap-view-frame:visible").waitFor();
 assert.equal(await frame.locator("input").inputValue(),"958");
 assert.ok(await p.locator(".ap-view-frame").evaluate(el=>el===document.activeElement));
 assert.equal(state.frames,1);assert.equal(log("view").length,1);assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);assert.deepEqual(log("share"),[]);
});

for(const role of ["owner","participant"])test("Independent interactive access retry guard · withdrawn with newer chat edit "+role,async t=>{
 const {p,state,card,log,retry,message}=await pausedApp(t,role,1320,760);
 let release;state.wait="view_check";state.fail=null;state.gate=new Promise(ok=>{release=ok;});t.after(release);
 const request=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON()?.action==="view_check");
 await retry.focus();await p.keyboard.press("Enter");await request;
 assert.ok(await message.evaluate(el=>el===document.activeElement));
 const draft=p.locator(role==="owner"?"#draft":".ph-main textarea");await draft.fill("Keep this draft.");await draft.evaluate(el=>el.setSelectionRange(5,9));
 card.can_fill=false;release();await p.getByText(/Access changed/).waitFor();
 assert.equal(p.frames().length,1);assert.equal(await button(p,"Run privately").count(),0);
 assert.deepEqual(await draft.evaluate(el=>[el===document.activeElement,el.value,el.selectionStart,el.selectionEnd]),[true,"Keep this draft.",5,9]);
 await p.keyboard.type("that");assert.equal(await draft.inputValue(),"Keep that draft.");
 assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);assert.deepEqual(log("share"),[]);
});

test("Independent interactive access retry guard · enlarged pending deliberate pane and footer scroll",async t=>{
 const {p,state,frame,log,retry,message}=await pausedApp(t,"participant",320,240,true);
 let release;state.wait="view_check";state.fail="view_check";state.gate=new Promise(ok=>{release=ok;});t.after(release);
 const request=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON()?.action==="view_check");
 await p.keyboard.press("Enter");await request;const pending=await recheckGeometry(message);
 assert.ok(pending.focus&&pending.full&&pending.hit,JSON.stringify(pending));
 for(const selector of [".ap-scroll",".ap-bar"]){
  const box=p.locator(".apps-host "+selector),r=await box.boundingBox();await p.mouse.move(r.x+r.width/2,r.y+r.height/2);await p.mouse.wheel(0,-4000);
  await p.waitForFunction(selector=>document.querySelector(".apps-host "+selector).scrollTop===0,selector);
 }
 const reading=await recheckGeometry(message);assert.ok(reading.focus&&reading.appScroll===0&&reading.barScroll===0,JSON.stringify(reading));
 assert.ok(reading.appScroll!==pending.appScroll||reading.barScroll!==pending.barScroll);
 release();await message.filter({hasText:"Couldn’t check access"}).waitFor();await p.waitForFunction(()=>!Array.from(document.querySelectorAll(".ap-bar button")).find(b=>b.textContent==="Try again").disabled);
 const after=await recheckGeometry(retry);assert.ok(after.focus&&!after.full&&after.appScroll===0&&after.barScroll===0,JSON.stringify(after));
 assert.equal(await frame.locator("input").inputValue(),"854");assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);assert.deepEqual(log("share"),[]);
});

test("Independent interactive access retry guard · enlarged initial pending access respects deliberate footer reading",async t=>{
 const {p,state,frame,log,start}=await interactive(t,"participant",320,true);
 await start();await p.setViewportSize({width:320,height:240});await frame.locator("input").fill("854");await frame.locator("#ask").click();await enlargeApp(p);
 const run=button(p,"Run privately"),banner=p.locator(".ap-view-banner"),retry=button(p,"Try again");
 await run.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
 const before=await recheckGeometry(run);assert.ok(before.focus&&before.full&&before.hit,JSON.stringify(before));
 let release;state.wait=state.fail="shared";state.gate=new Promise(ok=>{release=ok;});t.after(release);
 const request=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON()?.action==="shared");
 await p.keyboard.press("Enter");await request;const pending=await recheckGeometry(banner);
 assert.ok(pending.focus&&pending.full&&pending.hit,JSON.stringify(pending));
 const box=p.locator(".apps-host .ap-bar"),r=await box.boundingBox();await p.mouse.move(r.x+r.width/2,r.y+r.height/2);await p.mouse.wheel(0,-4000);
 await p.waitForFunction(()=>document.querySelector(".apps-host .ap-bar").scrollTop===0);
 const reading=await recheckGeometry(banner);assert.ok(reading.focus&&!reading.full&&reading.barScroll===0,JSON.stringify(reading));
 release();await retry.waitFor();const after=await recheckGeometry(retry);assert.ok(after.focus&&!after.full&&after.barScroll===0,JSON.stringify(after));
 assert.equal(await frame.locator("input").inputValue(),"854");assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);assert.deepEqual(log("share"),[]);
});

for(const failure of [true,false])test("Independent interactive access retry guard · slow enlarged access feedback "+failure,async t=>{
 const {p,state,frame,log,retry,message}=await pausedApp(t,"participant",320,240,true);
 let release;state.wait="view_check";state.fail=failure?"view_check":null;state.gate=new Promise(ok=>{release=ok;});t.after(release);
 const request=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON()?.action==="view_check");
 await p.keyboard.press("Enter");await request;assert.ok(await message.evaluate(el=>el===document.activeElement));
 await message.filter({hasText:"Still checking access. Nothing will be sent."}).waitFor();
 const slow=await recheckGeometry(message);assert.ok(slow.focus&&slow.visibleHit,JSON.stringify(slow));
 release();
 if(failure){
  await message.filter({hasText:"Couldn’t check access"}).waitFor();await p.waitForFunction(()=>!Array.from(document.querySelectorAll(".ap-bar button")).find(b=>b.textContent==="Try again").disabled);
  const after=await recheckGeometry(retry);assert.ok(after.focus&&after.full&&after.hit,JSON.stringify(after));
 }else{
  const title=p.locator(".ap-view-review strong").first();await title.waitFor();
  const after=await recheckGeometry(title);assert.ok(after.focus&&after.full,JSON.stringify(after));
 }
 assert.equal(await frame.locator("input").inputValue(),"854");assert.deepEqual(log("call"),[]);assert.deepEqual(log("receipt"),[]);assert.deepEqual(log("share"),[]);
});
for(const role of ["owner","participant"])for(const width of [320,1180])test("Native signed card separates duplicate authored actions in "+role+" chat at "+width,async t=>{
 const {p,card,row,log,poll,room}=await mount(t,role,width);
 const inputSchema={type:"object",properties:{},required:[],additionalProperties:false};
 Object.assign(card,{app:"",mode:"interactive",revision:"fixed",name:"Release choice",summary:"Choose a release target.",data:{staging:"Ready",production:"Ready"},receiver:"eng",sent:false,
   actions:[{id:"staging",label:"Approve",inputSchema},{id:"production",label:"Approve",inputSchema},{id:"cancel",label:"Cancel review",inputSchema}],can_respond:true,stamp:"interactive-s1"});
 room.app_revision++;await poll();const selected=button(row,"Approve · production");await selected.waitFor();
 assert.ok(await button(row,"Approve · staging").isVisible());assert.ok(await button(row,"Cancel review").isVisible());
 await selected.focus();await p.keyboard.press("Enter");await row.locator(".ap-form .ap-title").waitFor();
 assert.equal(await row.locator(".ap-form .ap-title").textContent(),"Approve · production");assert.deepEqual(log("respond"),[]);
 await button(row,"Send privately").press("Enter");await row.getByText("Sent privately.",{exact:true}).waitFor();
 const [sent]=log("respond");assert.equal(log("respond").length,1);assert.equal(sent.button,"production");assert.equal(sent.event,39);assert.equal(sent.stamp,"interactive-s1");
 assert.deepEqual(sent.values,{});assert.deepEqual(log("call"),[]);assert.deepEqual(log("describe"),[]);
});

for(const role of ["owner","participant"])for(const width of [320,1180])test("Native signed card preserves authored graphemes in duplicate actions in "+role+" chat at "+width,async t=>{
 const {p,card,row,log,poll,room}=await mount(t,role,width);
 const inputSchema={type:"object",properties:{},required:[],additionalProperties:false};
 Object.assign(card,{app:"",mode:"interactive",revision:"fixed",name:"Release choice",summary:"Choose a release target.",data:{staging:"Ready",production:"Ready"},receiver:"eng",sent:false,
   actions:[{id:"staging",label:"👩‍💻 ✈️ Café دليلُ الإصدار",inputSchema},{id:"production",label:"👩‍💻 ✈️ Café دليلُ الإصدار",inputSchema},{id:"cancel",label:"Cancel review",inputSchema}],can_respond:true,stamp:"interactive-s1"});
 room.app_revision++;await poll();await row.locator(".ap-choice").first().waitFor();assert.deepEqual(await row.locator(".ap-choice").allTextContents(),["👩‍💻 ✈️ Café دليلُ الإصدار · staging","👩‍💻 ✈️ Café دليلُ الإصدار · production","Cancel review"]);const selected=button(row,"👩‍💻 ✈️ Café دليلُ الإصدار · production");await selected.waitFor();
 assert.ok(await button(row,"👩‍💻 ✈️ Café دليلُ الإصدار · staging").isVisible());assert.ok(await button(row,"Cancel review").isVisible());
 await selected.focus();await p.keyboard.press("Enter");await row.locator(".ap-form .ap-title").waitFor();
 assert.equal(await row.locator(".ap-form .ap-title").textContent(),"👩‍💻 ✈️ Café دليلُ الإصدار · production");assert.deepEqual(log("respond"),[]);
 await button(row,"Send privately").press("Enter");await row.getByText("Sent privately.",{exact:true}).waitFor();
 const [sent]=log("respond");assert.equal(log("respond").length,1);assert.equal(sent.button,"production");assert.equal(sent.event,39);assert.equal(sent.stamp,"interactive-s1");
 assert.deepEqual(sent.values,{});assert.deepEqual(log("call"),[]);assert.deepEqual(log("describe"),[]);
});

for(const role of ["owner","participant"])for(const width of [320,1180])for(const target of ["second action","editor field","same exact action","changed stamp","newer chat focus","deliberate reader scroll"])test("Independent interactive expiry preserves current card reading focus "+role+" "+width+" "+target,async t=>{
 const {p,card,row,log,poll,room}=await mount(t,role,width);
 const action=(id,label)=>({id,label,inputSchema:{type:"object",additionalProperties:false,properties:{note:{type:"string",title:"Your note"}},required:["note"]}});
 Object.assign(card,{app:"",mode:"interactive",revision:"fixed",name:"Review decision",summary:"Read the current options.",data:{status:"ready"},receiver:"eng",sent:false,
   actions:[action("suggest","Suggest a check"),action("revise","Request a revision")],can_respond:true,stamp:"interactive-s1"});room.app_revision++;await poll();
 const second=button(row,"Request a revision");await second.waitFor();
 await button(row,"Suggest a check").focus();await p.keyboard.press("Tab");
 assert.ok(await second.evaluate(el=>el===document.activeElement));
 if(target==="editor field"){await p.keyboard.press("Enter");await row.getByLabel("Your note",{exact:true}).fill("An unsent suggestion");}
 const prior=target==="editor field"?row.getByLabel("Your note",{exact:true}):second;
 assert.ok(await prior.evaluate(el=>el===document.activeElement));
 const geometry=el=>{const r=el.getBoundingClientRect(),pane=el.closest("#messages,.ph-feed"),b=pane?.getBoundingClientRect(),top=Math.max(0,b?.top??0),bottom=Math.min(innerHeight,b?.bottom??innerHeight);return {focus:document.activeElement===el,full:r.top>=top-.5&&r.bottom<=bottom+.5,hit:el.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2)),scroll:pane?.scrollTop};};
 const feed=p.locator(role==="owner"?"#messages":".ph-main .ph-feed"),draft=p.locator(role==="owner"?"#draft":".ph-main .ph-compose textarea");
 let deliberately;
 if(target==="newer chat focus"){await draft.fill("A newer private chat draft");await draft.focus();}
 if(target==="deliberate reader scroll"){
   const box=await feed.boundingBox(),priorY=await feed.evaluate(el=>el.scrollTop);
   await p.mouse.move(box.x+box.width/2,box.y+box.height/2);await p.mouse.wheel(0,-3000);
   await p.waitForFunction(({selector,y})=>document.querySelector(selector).scrollTop<y-100,{selector:role==="owner"?"#messages":".ph-main .ph-feed",y:priorY});
   deliberately=await prior.evaluate(geometry);assert.ok(deliberately.focus&&!deliberately.full,JSON.stringify(deliberately));
 }
 const before=await prior.evaluate(geometry);
 // Real projections keep the original event/checksum; expiry retires actions,
 // a different audience changes the authorization stamp, and another signed
 // response can set sent while the same exact action stays available.
 if(target==="same exact action")card.sent=true;
 else if(target==="changed stamp")card.stamp="interactive-s2";
 else {card.can_respond=false;card.actions=[];}
 room.app_revision++;await poll();
 if(target==="same exact action")await row.getByText("You already sent a response.", {exact:true}).waitFor();
 else if(target==="changed stamp")await p.waitForFunction(()=>document.querySelector('[data-message="39"] .apps-inline').dataset.appStamp==="interactive-s2");
 else {await row.getByText("Read-only",{exact:true}).waitFor();assert.equal(await second.count(),0);assert.equal(await row.getByLabel("Your note",{exact:true}).count(),0);}
 if(target==="newer chat focus")assert.deepEqual(await draft.evaluate(el=>[el===document.activeElement,el.value]),[true,"A newer private chat draft"]);
 else {
   const current=target==="same exact action"?second:button(row,"Open"),after=await current.evaluate(geometry);
   assert.ok(after.focus,JSON.stringify({before,after}));
   if(deliberately)assert.ok(Math.abs(after.scroll-deliberately.scroll)<=2&&!after.full,JSON.stringify({deliberately,after}));
   else if(before.full)assert.ok(after.full&&after.hit,JSON.stringify({before,after}));
 }
 assert.equal(log("respond").length,0);assert.equal(log("call").length,0);
});

for(const [role,width,rootRequired] of [["owner",320,true],["participant",1180,false]])test("Draft-03 shared form honors property-required booleans for "+role,async t=>{
  const {p,row,log,tool}=await mount(t,role,width);
  tool.inputSchema={$schema:"http://json-schema.org/draft-03/schema",type:"object",required:rootRequired,additionalProperties:false,
    properties:{build:{type:"string",title:"Build",minLength:1,required:true},
      stage:{type:"string",title:"Stage",enum:["Test","Release"],required:false}}};
  await button(row,"Fill privately").click();
  const build=row.getByLabel("Build",{exact:true}),stage=row.getByLabel("Stage",{exact:true});
  await build.waitFor();
  assert.equal(await build.evaluate(el=>el.required),true);
  assert.equal(await stage.evaluate(el=>el.required),false);
  await button(row,"Run privately").click();
  assert.deepEqual(log("call"),[]);
  await build.fill("735");
  await button(row,"Run privately").click();
  await p.getByText("Only you in Studio",{exact:true}).waitFor();
  assert.equal(log("call").length,1);
  assert.deepEqual(log("call")[0].arguments,{build:"735"});
  assert.equal(log("call")[0].form_ref.event,39);
});

for(const [role,width] of [["owner",320],["participant",1180]])for(const root of [true,false])test("Draft-03 extends stays unsupported in shared form · "+(root?"root":"field")+" for "+role,async t=>{
  const {p,row,log,tool}=await mount(t,role,width);
  const schema={$schema:"http://json-schema.org/draft-03/schema",type:"object",required:true,
    properties:{stage:{type:"string",title:"Stage",enum:["Test","Release"],required:false}}};
  if(root)schema.extends={type:"object",properties:{build:{type:"string",minLength:1,required:true}}};
  else schema.properties.build={type:"string",title:"Build",required:true,extends:[{enum:["735"]}]};
  tool.inputSchema=schema;
  const toggle=button(row,"Fill privately");await toggle.focus();await toggle.press("Enter");
  await p.locator(".ap-form").waitFor();
  assert.equal(await button(p,"Run privately").count(),0,"shared unresolved inherited inputs must not appear runnable");
  await p.getByText(/can’t display yet/).waitFor();
  assert.equal(await p.getByLabel("Stage",{exact:true}).count(),0);
  assert.deepEqual(log("call"),[]);
});

for(const [role,width] of [["owner",320],["participant",1180]])for(const shape of ["root allOf","root ref","root anyOf","root oneOf","root nested ref","root dynamic ref","root conditional","root dependent schema","root dependent required","root legacy dependency","draft03 dependency","root negation","root dynamic count","root property names","root overlapping patterns","root enum","root const","draft03 enum","draft03 patterns","field allOf","field ref","field nested allOf","field nested ref","field nested dynamic ref","field recursive ref"])test("Modern composed shared form stays explicitly unsupported · "+role+" "+shape,async t=>{
 const {p,row,log,tool}=await mount(t,role,width);
 const schema={type:"object",properties:{stage:{type:"string",title:"Stage",enum:["Test","Release"]}}};
 const build={type:"string",title:"Build",minLength:1},required={type:"object",properties:{build},required:["build"]};
 if(shape==="root allOf")schema.allOf=[required];
 else if(shape==="root ref"){schema.$defs={build:required};schema.$ref="#/$defs/build";}
   else if(shape==="root anyOf"||shape==="root oneOf")schema[shape.split(" ")[1]]=[required,{type:"object",properties:{commit:{type:"string"}},required:["commit"]}];
   else if(shape==="root nested ref"){schema.$defs={build:required};schema.anyOf=[{oneOf:[{$ref:"#/$defs/build"}]}];}
   else if(shape==="root dynamic ref"){schema.$schema="https://json-schema.org/draft/2020-12/schema";schema.$defs={build:{$dynamicAnchor:"build",...required}};schema.$dynamicRef="#build";}
   else if(shape==="root conditional"){schema.if={properties:{stage:{const:"Test"}},required:["stage"]};schema.then=required;}
   else if(shape==="root dependent schema")schema.dependentSchemas={stage:required};
   else if(shape==="root dependent required")schema.dependentRequired={stage:["build"]};
   else if(shape==="root legacy dependency"){schema.$schema="http://json-schema.org/draft-07/schema#";schema.dependencies={stage:required};}
   else if(shape==="draft03 dependency"){schema.$schema="http://json-schema.org/draft-03/schema";schema.dependencies={stage:{type:"object",properties:{build:{...build,required:true}}}};}
   else if(shape==="root negation")schema.not={not:{required:["build"]}};
   else if(shape==="root dynamic count"){schema.properties={};schema.minProperties=1;schema.patternProperties={"^sku_[0-9]+$":{type:"integer"}};schema.additionalProperties=false;}
   else if(shape==="root property names"){schema.minProperties=1;schema.propertyNames={pattern:"^build$"};}
   else if(shape==="root overlapping patterns"){schema.minProperties=1;schema.patternProperties={"^stage$":{type:"integer"},"^build$":build};}
   else if(shape==="root enum")schema.enum=[{build:"735"}];
   else if(shape==="root const")schema.const={build:"735"};
   else if(shape==="draft03 enum"){schema.$schema="http://json-schema.org/draft-03/schema";schema.enum=[{build:"735"}];}
   else if(shape==="draft03 patterns"){schema.$schema="http://json-schema.org/draft-03/schema";schema.patternProperties={"^stage$":{enum:["Other"]}};}
 else{schema.required=["build"];schema.properties.build={type:"string",title:"Build"};
   if(shape==="field allOf")schema.properties.build.allOf=[{enum:["735"]}];
   else if(shape==="field nested allOf")schema.properties.build.anyOf=[{allOf:[{enum:["735"]}]},{allOf:[{enum:["736"]}]}];
   else if(shape==="field nested ref"){schema.$defs={build:{enum:["735"]}};schema.properties.build.oneOf=[{type:"null"},{$ref:"#/$defs/build"}];}
     else if(shape==="field nested dynamic ref"){schema.$schema="https://json-schema.org/draft/2020-12/schema";schema.$defs={build:{$dynamicAnchor:"build",enum:["735"]}};schema.properties.build.oneOf=[{type:"null"},{$dynamicRef:"#build"}];}
     else if(shape==="field recursive ref"){schema.$schema="https://json-schema.org/draft/2019-09/schema";schema.$recursiveAnchor=true;schema.properties.build.anyOf=[{type:"string",enum:["735"]},{$recursiveRef:"#"}];}
   else{schema.$defs={build:{enum:["735"]}};schema.properties.build.$ref="#/$defs/build";}}
 tool.inputSchema=schema;
 await button(row,"Fill privately").press("Enter");await p.locator(".ap-form").waitFor();
 assert.equal(await button(p,"Run privately").count(),0);await p.getByText(/can’t display yet/).waitFor();
 assert.equal(await p.getByLabel("Build",{exact:true}).count(),0);
 assert.equal(await p.getByLabel("Stage",{exact:true}).count(),0);assert.deepEqual(log("call"),[]);
});

for(const width of [320,1320])test("Owner chat · agent card chart fills the reading column at "+width,async t=>{
  const {p,room,row,card,poll,log}=await mount(t,"owner",width);
  const values=[12,16,9,15,18,14,19];
  Object.assign(card,{app:"",mode:"interactive",revision:"fixed",name:"Build latency",summary:"Seven checks.",
    data:{latency_ms:values},receiver:"eng",sent:false,actions:[],can_respond:false,stamp:"interactive-s1"});
  room.app_revision++;await poll();
  const plot=row.locator(".ap-plot");
  await plot.waitFor();
  assert.deepEqual(await row.getByRole("list",{name:"7 values in order"}).getByRole("listitem").allTextContents(),values.map(String));
  assert.equal(await plot.getAttribute("aria-hidden"),"true");
  for(const forcedColors of ["none","active"]){
    await p.emulateMedia({forcedColors});
    const box=await plot.boundingBox(),chart=await plot.locator("svg").boundingBox();
    assert.ok(chart.width>=box.width*.7&&chart.height>=72&&chart.x+chart.width<=box.x+box.width+1,JSON.stringify({chart,box}));
  }
  assert.equal(log("view").length,0);assert.equal(log("call").length,0);
});

for(const role of ["owner","participant"])for(const width of [320,1180])test("Native signed response field identity "+role+" "+width,async t=>{
 const {p,card,row,log,poll,room}=await mount(t,role,width);
 const properties={start_location:{type:"string",title:"Location"},end_location:{type:"string",title:"Location"},
   fallback_location:{type:"string",title:"Location · start_location"},contact_person:{type:"string"}};
 const inputSchema={type:"object",properties,required:Object.keys(properties),additionalProperties:false};
 Object.assign(card,{app:"",mode:"interactive",revision:"fixed",name:"Journey review",summary:"Provide the locations.",data:{status:"Ready"},receiver:"eng",sent:false,
   actions:[{id:"route",label:"Describe journey",inputSchema}],can_respond:true,stamp:"interactive-s1"});
 room.app_revision++;await poll();const action=button(row,"Describe journey");await action.waitFor();await action.focus();await p.keyboard.press("Enter");
 const form=row.locator(".ap-form"),fields=form.locator(".ap-field");await fields.first().waitFor();
 const expected=["Location · start_location","Location · end_location","Location · start_location · fallback_location","Contact person"];
 const actual=await fields.evaluateAll(rows=>rows.map(el=>{const input=el.querySelector("input");return {title:el.textContent,name:input.ariaLabel,key:input.dataset.returnKey}}));
 console.log("RESPONSE_FIELD_IDENTITY",JSON.stringify({role,width,actual}));
 assert.deepEqual(actual,expected.map((title,i)=>({title:title+"Can be blank",name:title,key:"field:"+Object.keys(properties)[i]})));
 for(const [i,title] of expected.entries()){
   const field=form.getByRole("textbox",{name:title,exact:true});assert.equal(await field.count(),1);
   await field.focus();assert.ok(await field.evaluate(e=>e===document.activeElement));await field.fill("fictional input "+i);
   if(i<expected.length-1){await p.keyboard.press("Tab");assert.ok(await form.getByRole("textbox",{name:expected[i+1],exact:true}).evaluate(e=>e===document.activeElement));}
   if(i<3){
     const marker=fields.nth(i).locator("bdi").last();assert.equal(await marker.textContent(),Object.keys(properties)[i]);assert.equal(await marker.getAttribute("dir"),"ltr");
     await marker.scrollIntoViewIfNeeded();assert.ok(await marker.evaluate(e=>{const range=new Range,n=e.firstChild;for(let i=0;i<n.length;i++){range.setStart(n,i);range.setEnd(n,i+1);const r=range.getBoundingClientRect();if(!(r.width>0&&r.height>0&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))))return false;}return true;}));
   }else assert.equal(await fields.nth(i).locator("bdi").count(),0);
 }
 assert.deepEqual(await form.locator("input").evaluateAll(els=>els.map(e=>[e.dataset.returnKey,e.value])),Object.keys(properties).map((key,i)=>["field:"+key,"fictional input "+i]));
 assert.deepEqual(log("respond"),[]);assert.deepEqual(log("call"),[]);assert.deepEqual(log("describe"),[]);
});

// The omitted-field notice and editable label must not appear to describe
// the same key. Mount the real form, but never submit or share.
for(const role of ["owner","participant"])for(const width of [320,1180])
test("App fields · distinguish omitted optional captions "+role+" "+width,async t=>{
 const {p,tool,log}=await mount(t,role,width);
 tool.inputSchema={type:"object",properties:{
   kept:{type:"string",title:"Result"},
   omitted:{type:"array",title:"Result",items:{type:"string"}},
   blank_omitted:{type:"object",title:"\u2800",properties:{}},
   ordinary:{type:"string",title:"Ordinary"},
   unrelated:{type:"array",title:"Unrelated optional",items:{type:"string"}}
 },required:["kept"],additionalProperties:false};
 await pick(p,role==="owner");
 const form=p.locator(".ap-panel .ap-form"),fields=form.locator(".ap-field");
 const edited=form.getByRole("textbox",{name:"Result · kept",exact:true});
 assert.equal(await edited.count(),1,"The editable Result must have its exact key");
 assert.equal(await form.getByRole("textbox",{name:"Ordinary",exact:true}).count(),1);
 assert.equal(await fields.count(),2);
 const omitted=form.getByText("Result · omitted is optional and will be omitted.",{exact:true});
 const blank=form.getByText("blank_omitted is optional and will be omitted.",{exact:true});
 const unrelated=form.getByText("Unrelated optional is optional and will be omitted.",{exact:true});
 for(const notice of [omitted,blank,unrelated])assert.ok(await notice.isVisible());
 for(const [notice,key] of [[omitted,"omitted"],[blank,"blank_omitted"]]){
  const marker=notice.locator("bdi").last();assert.equal(await marker.textContent(),key);
  assert.equal(await marker.getAttribute("dir"),"ltr");
  await marker.scrollIntoViewIfNeeded();
  assert.ok(await marker.evaluate(e=>{const range=new Range,n=e.firstChild;for(let i=0;i<n.length;i++){range.setStart(n,i);range.setEnd(n,i+1);const r=range.getBoundingClientRect();if(!(r.width>0&&r.height>0&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))))return false;}return true;}));
 }
 assert.equal(await unrelated.locator("bdi").count(),0);
 await edited.fill("Fictional local draft");assert.equal(await edited.inputValue(),"Fictional local draft");
 assert.deepEqual(await fields.locator("input").evaluateAll(els=>els.map(e=>[e.dataset.returnKey,e.value])),
   [["field:kept","Fictional local draft"],["field:ordinary",""]]);
 assert.equal(await fields.nth(0).locator("bdi").last().textContent(),"kept");
 assert.equal(await fields.nth(1).locator("bdi").count(),0);
 assert.deepEqual(log("call"),[]);assert.deepEqual(log("share"),[]);assert.deepEqual(log("respond"),[]);
});

// Actual iframe handshake; the host reviews but never dispatches the mock
// operation. Distinct valid schema keys can render as the same caption.
for(const [role,width] of [["owner",1180],["participant",320]])test("Provider view review · exact visible argument keys "+role+" "+width,async t=>{
 const self=await mount(t,role,width,"on",false),{p,tool,state,log}=self;
 const args={"":"First fictional value","\u2800":"Second fictional value",ordinary:"Ordinary fictional value"};
 tool.inputSchema={type:"object",properties:{"":{type:"string",title:"Location"},"\u2800":{type:"string",title:"Location"},ordinary:{type:"string"}},required:Object.keys(args)};
 Object.assign(tool,{provider_view:true,provider_stamp:"b".repeat(32)});
 state.html=viewFixture.replace('arguments:{build:document.querySelector("#build").value,stage:"Test"}','arguments:'+JSON.stringify(args));
 await pick(p,role==="owner");
 const open=button(p,"Open interactive view"),frame=p.frameLocator(".ap-view-frame").frameLocator("iframe");
 await open.click();await frame.locator("#ask:enabled").waitFor();await frame.locator("#ask").click();
 const review=p.locator(".ap-view-review"),fields=review.locator(".ap-view-fields");
 await fields.waitFor();const actual=await fields.evaluate(async el=>{
   const {visibleName}=await import("/ui.js");
   return [...el.querySelectorAll("dt")].map(term=>({label:visibleName(term.textContent),key:term.querySelector("code")?.textContent??null,value:term.nextElementSibling.textContent}));
 });
 console.log("PROVIDER_REVIEW_EXACT_KEYS",JSON.stringify({role,width,actual,ax:await fields.ariaSnapshot()}));
 assert.deepEqual(actual,[{label:'Location""',key:'""',value:'"First fictional value"'},{label:'Location"\\u{2800}"',key:'"\\u{2800}"',value:'"Second fictional value"'},{label:"ordinary",key:null,value:'"Ordinary fictional value"'}]);
 assert.deepEqual(log("call"),[]);await button(p,"Go back").click();await frame.getByText("Cancelled").waitFor();
 assert.deepEqual(log("call"),[]);assert.deepEqual(log("share"),[]);
});

// The actual iframe review shares the same key presentation as the host form,
// without changing the provider's raw argument map or approving dispatch.
for(const [role,width] of [["owner",1180],["participant",320]])test("Provider view review · readable exact key collisions "+role+" "+width,async t=>{
 const self=await mount(t,role,width,"on",false),{p,tool,state,log}=self;
 const literal='"\\u{2800}"',keys=["欄位.值","normal.path","two words","two  words","\u2800",literal];
 const names=["欄位.值","normal.path",'"two\\u{20}words"','"two\\u{20}\\u{20}words"','"\\u{2800}"',JSON.stringify(literal)];
 const args=Object.fromEntries(keys.map((key,i)=>[key,"Fictional value "+i]));
 tool.inputSchema={type:"object",properties:Object.fromEntries(keys.map(key=>[key,{type:"string",title:"Value"}])),required:keys};
 Object.assign(tool,{provider_view:true,provider_stamp:"b".repeat(32)});
 state.html=viewFixture.replace('arguments:{build:document.querySelector("#build").value,stage:"Test"}','arguments:'+JSON.stringify(args));
 await pick(p,role==="owner");
 const open=button(p,"Open interactive view"),frame=p.frameLocator(".ap-view-frame").frameLocator("iframe");
 await open.click();await frame.locator("#ask:enabled").waitFor();await frame.locator("#ask").click();
 const fields=p.locator(".ap-view-review .ap-view-fields");await fields.waitFor();
 const actual=await fields.evaluate(el=>[...el.querySelectorAll("dt")].map(term=>[
   term.querySelector("code")?.textContent??null,term.nextElementSibling.textContent]));
 assert.deepEqual(actual,names.map((name,i)=>[name,JSON.stringify("Fictional value "+i)]));
 assert.deepEqual(log("call"),[]);await button(p,"Go back").click();await frame.getByText("Cancelled").waitFor();
 assert.deepEqual(log("call"),[]);assert.deepEqual(log("share"),[]);
});

// Returning before a hidden provider request settles keeps the already
// mounted receipt and its exact exit control. A refusal retires that request
// by the existing explicit refusal path, never an unrelated newer focus.
for(const [role,width] of [["owner",1320],["participant",320]])for(const outcome of ["accepted","lost","refused"])for(const focus of ["Back","newer Close"])
test("Hidden provider receipt settlement preserves "+focus+" "+role+" "+outcome,async t=>{
 const {p,frame,log,start,state}=await interactive(t,role,width,true);
 await start();await frame.locator("#ask").click();
 let release;
 state.wait="call";state.gate=new Promise(ok=>{release=ok;});t.after(release);
 if(outcome==="lost")state.drop="call";
 if(outcome==="refused"){state.fail="call";state.status=400;}
 const approve=button(p,"Run privately");await approve.waitFor();assert.ok(await approve.isEnabled());
 const [call]=await Promise.all([p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON()?.action==="call"),approve.click()]);
 const original=call.postDataJSON();
 await visibility(p,true);await visibility(p,false);
 const receipt=button(p,"Check receipt"),back=button(p,"Back to Studio"),close=button(p,"Close Apps");
 await receipt.waitFor();assert.ok(await receipt.isDisabled());
 const backNode=await back.elementHandle(),checkNode=await receipt.elementHandle();
 const target=focus==="Back"?back:close,targetNode=await target.elementHandle();
 await target.focus();assert.ok(await targetNode.evaluate(el=>el===document.activeElement));
 assert.deepEqual(log("receipt"),[]);assert.deepEqual(log("share"),[]);
 const settled=p.waitForEvent(outcome==="lost"?"requestfailed":"requestfinished",r=>r===call);
 release();await settled;
 if(outcome==="refused"){
   await p.getByText(/Request declined/).waitFor();
   assert.equal(await receipt.count(),0);
   if(focus==="Back")assert.ok(await back.evaluate(el=>el===document.activeElement));
   else assert.deepEqual(await targetNode.evaluate(el=>[el.isConnected,el===document.activeElement]),[true,true]);
 }else{
   await p.getByText("Check the receipt to see whether this request finished. This won’t run it again.",{exact:true}).waitFor();
   await p.waitForSelector("[data-provider-receipt]:not(:disabled)");
   assert.deepEqual(await targetNode.evaluate(el=>[el.isConnected,el===document.activeElement]),[true,true]);
   if(focus==="Back"){
     assert.ok(await backNode.evaluate(el=>el.isConnected));
     assert.ok(await checkNode.evaluate(el=>el.isConnected&&!el.disabled));
   }
 }
 assert.equal(log("call").length,1);assert.equal(log("view").length,1);
 assert.deepEqual(log("receipt"),[]);assert.deepEqual(log("share"),[]);
 if(outcome!=="refused"){
   await receipt.click();await p.locator(".ap-answer").waitFor();
   assert.deepEqual(log("receipt").map(r=>r.request_id),[original.request_id]);
   assert.equal(log("call").length,1);assert.equal(log("view").length,1);assert.deepEqual(log("share"),[]);
 }
});
