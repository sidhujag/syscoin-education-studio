// Offline Chromium. Every request, including the Google script, is answered in memory.
const {after,before,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
const {headers}=require("../vercel.json");

const origin="https://studio.example.invalid";
const now=1800000000;
const key="sk-synthetic-data-only-0001";
const gis = `window.google={accounts:{id:{
  initialize(options){this.options=options;},
  renderButton(node){
    const button=document.createElement("button");
    button.textContent="Sign in with test account";
    button.onclick=()=>this.options.callback({credential:"simulated-credential"});
    node.append(button);
  }
}}};`
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH,
  args:["--use-fake-device-for-media-stream"]});});
after(()=>browser?.close());

async function portal(t,{role="owner",width=1150}={}){
  const p=await browser.newPage({viewport:{width,height:760},isMobile:width<500,hasTouch:width<500,
    offline:true,serviceWorkers:"block"});
  p.setDefaultTimeout(4000);
  await p.clock.install({time:new Date(now*1000)});
  const errors=[],reads=[],posts=[],scripts=[];
  const user={email:role+"@example.invalid",role,fresh_until:now+300,expires_at:now+3600};
  const config={model:"test-model",enabled:false,authorized:false,active:0,version:7,goal:"",budget:0,workers:2,failures:0,
    worker_online:true,last_seen:now-10,
    key:{configured:true,hint:"…0001",revision:3,updated_at:now-600}};
  const roster=[
    {id:"coordinator",sector:"studio",name:"Aster",role:"Coordinator",working:false},
    {id:"eng",sector:"engineering",name:"Sam",manager_id:"coordinator",role:"Lead",working:true},
    {id:"dev-1",sector:"engineering",name:"Alex Reed",manager_id:"eng",role:"Developer",working:false}
  ];
  const handlers={
    nonce:()=>({nonce:"test-challenge",client_id:"fake-client-id"}),
    login:()=>user, logout:()=>({ok:true}), session:()=>user, settings:()=>config,
    snapshot:()=>({now,enabled:config.enabled,version:config.version,usage:{calls:2,budget:config.budget},
      members:roster,activity:[{member_id:"dev-1",kind:"work",at:now-60}],
      cases:[{lead_id:"eng",title:"Case #5",status:"in_review",updated_at:now-55}],projects:[]}),
    messages:member=>({member,items:[{member_id:member,body:"Private note for "+member,created_at:now}]}),
    "reveal-key":()=>({value:key})
  };
  p.on("pageerror",e=>errors.push(e.message));
  p.on("console",m=>{if(m.text().includes(key)||m.text().includes("Content Security Policy"))errors.push(m.text());});
  t.after(async()=>{await p.close();assert.deepEqual(errors,[]);});
  await p.route("**/*",async route=>{
    const req=route.request(),url=new URL(req.url());
    try{
      if(url.href==="https://accounts.google.com/gsi/client"){
        scripts.push(url.href);
        return route.fulfill({contentType:"application/javascript",body:gis});
      }
      assert.equal(url.origin,origin);
      if(url.pathname!=="/api/studio"){
        assert.match(url.pathname,/^\/(index\.html|signin\.html|app\.js|chat\.js|inbox\.js|media\.js|groups\.js|ui\.js|access\.js|work\.js|storyboard\.js|voice\.js|resources\.js|engineering\.js|signin\.js|style\.css|syscoin\.svg)?$/);
        const rules=headers.filter(rule=>new RegExp("^"+rule.source+"$").test(url.pathname));
        return route.fulfill({path:path.join(__dirname,"../portal",url.pathname==="/"?"index.html":url.pathname),
          headers:Object.fromEntries(rules.flatMap(rule=>rule.headers.map(h=>[h.key,h.value])))});
      }
      const op=url.searchParams.get("op"),member=url.searchParams.get("member");
      const read=["inbox","session","snapshot","messages","conversation","briefing","settings","engineering","resources"].includes(op)
        ||(op==="cleanup"&&req.method()==="GET");
      const expected=["messages","conversation"].includes(op)?["op","member"]:["op"];
      if(["messages","conversation","engineering"].includes(op)&&url.searchParams.has("before")) {
        expected.push("before");assert.match(url.searchParams.get("before"),/^[1-9][0-9]{0,17}$/);
      }else if(op==="engineering"&&url.searchParams.has("job")){
        expected.push("job");assert.match(url.searchParams.get("job"),/^[1-9][0-9]{0,17}$/);
      }
      if(op==="briefing"){
        if(url.searchParams.has("item"))expected.push("item");
        if(url.searchParams.has("kind"))expected.push("kind");
        if(url.searchParams.has("page"))expected.push("page");
        if(url.searchParams.has("project_page"))expected.push("project_page");
      }
      assert.deepEqual([...url.searchParams.keys()],expected);
      assert.equal(req.method(),read?"GET":"POST");
      assert.equal(req.headers()["x-studio-request"],"1");
      const body=read?null:req.postDataJSON();
      if(read)reads.push(op);
      else{
        assert.equal(req.headers().origin,origin);
        assert.equal(req.headers()["content-type"],"application/json");
        posts.push({op,body});
      }
      assert.ok(Object.hasOwn(handlers,op),"Unexpected op "+op);
      const reply=await handlers[op](read?member:body,url.searchParams.get("before"),url.searchParams.get("job"),url.searchParams);
      if(reply==="drop")return route.abort();
      return route.fulfill({json:reply.error?{error:reply.error,code:reply.code}:reply,status:reply.error?reply.status:200});
    }catch(e){errors.push(e.message);return route.abort();}
  });
  async function open(page="/"){
    await p.goto(origin+page);
    await p.locator(page.startsWith("/signin")?"#google button":page==="/#settings"&&role==="owner"?"#model:not(:empty)":"#workspace").waitFor();
  }
  return {p,open,user,config,handlers,reads,posts,scripts};
}

async function inboxFixture(t,width){
  const page=await portal(t,{width}),{user,handlers}=page,snapshot=handlers.snapshot;
  user.briefing=true;
  handlers.briefing=()=>({items:[],threads:[],retired:[]});
  handlers.snapshot=()=>({...snapshot(),inbox:handlers.inbox()});
  return page;
}

async function decisionFixture(t,width){
  const page=await inboxFixture(t,width),{p,handlers}=page;
  const item={category:"Decision",id:13,revision:18,lead_id:"eng",status:"needs_decision",
    title:"Release decision",question:"Can we release the build?",recommendation:"Keep it internal.",
    updated_at:now,work_id:22,work_version:3};
  const items=[item],detail={...item,work:{title:"Build",body:"Reproduction steps"}};
  const receipt={ok:true,version:7,event_id:30,question_id:item.id,member_id:item.lead_id};
  handlers.inbox=()=>items.length?{unread:1,latest:[{thread:"decision:13",id:18,kind:"decision",sender:"eng",
      title:item.title,count:1}]}:{unread:0,latest:[]};
  handlers.briefing=(_member,_before,_job,q)=>q.get("item")==="decision:13"?detail:{items,threads:[],retired:[]};
  return {...page,items,detail,receipt,dialog:p.getByRole("dialog",{name:"Owner decision"})};
}

for(const width of [320,1180])test("Owner decision stays in Inbox and Work until answered at "+width,async t=>{
  const {p,open,handlers,posts,items,receipt,dialog}=await decisionFixture(t,width);
  handlers.decision=()=>{if(posts.length===1)return "drop";items.pop();return receipt;};
  await open("/#activity");
  await p.click("#open-inbox");
  await p.locator("#inbox-items button").click();
  await dialog.locator("textarea").waitFor();
  assert.match(await dialog.innerText(),/Sam.*Decision #13/);
  assert.match(await dialog.innerText(),/Can we release the build\?/);
  assert.match(await dialog.innerText(),/Keep it internal/);
  assert.match(await dialog.innerText(),/Work #22 · Revision 3/);
  assert.equal(await dialog.evaluate(e=>e.scrollWidth-e.clientWidth),0);
  await dialog.getByRole("button",{name:"Later"}).click();
  assert.equal(await p.textContent("#inbox-count"),"1");
  assert.deepEqual(posts,[]);
  await p.locator("#initiatives").getByRole("button",{name:"Answer"}).click();
  const send=dialog.getByRole("button",{name:"Send decision"});
  await dialog.locator("textarea").fill("  ");
  assert.ok(await send.isDisabled());
  await dialog.locator("textarea").fill("Hold for the next build.");
  await send.click();
  await dialog.getByText(/No confirmation/).waitFor();
  assert.equal(await dialog.locator("textarea").inputValue(),"Hold for the next build.");
  await send.click();
  await dialog.waitFor({state:"detached"});
  await p.locator("#initiatives article").waitFor({state:"detached"});
  assert.equal(posts.length,2);
  assert.deepEqual(posts[0],posts[1]);
  assert.match(posts[0].body.request_id,/^[a-f0-9-]{36}$/);
  assert.deepEqual(posts[0],{op:"decision",body:{request_id:posts[0].body.request_id,version:7,event_id:13,
    revision:18,member_id:"eng",work_id:22,work_version:3,body:"Hold for the next build."}});
});

for(const width of [320,1180])test("A lost committed decision retries the identical request only on demand at "+width,async t=>{
  const {p,open,handlers,posts,config,items,receipt,dialog}=await decisionFixture(t,width);
  const saved=new Map();
  handlers.decision=body=>{
    if(!saved.has(body.request_id)){
      assert.equal(items.pop().id,body.event_id);
      saved.set(body.request_id,receipt);
      config.version++;
      return "drop";
    }
    if(posts.length===2)return {status:503,error:"Temporary failure"};
    return saved.get(body.request_id);
  };
  await open("/#activity");
  await p.click("#open-inbox");await p.click("#inbox-items button");
  await dialog.locator("textarea").fill("Hold this version.");
  await dialog.getByRole("button",{name:"Send decision"}).click();
  const unknown=dialog.getByText(/Answer unconfirmed.*Check Sam.*private chat/);
  await unknown.waitFor();
  assert.equal(await dialog.locator("textarea").count(),0);
  assert.doesNotMatch(await dialog.innerText(),/Keep it internal|Hold this version/);
  await p.locator("#initiatives article").waitFor({state:"detached"});
  assert.equal(await p.textContent("#inbox-count"),"");
  assert.equal(await p.textContent("#work-count"),"");
  await p.clock.fastForward(32000);
  assert.equal(posts.length,1);
  const retry=dialog.getByRole("button",{name:"Retry same answer"});
  await retry.click();await unknown.waitFor();
  assert.equal(posts.length,2);
  assert.doesNotMatch(await p.textContent("#alert"),/Decision sent/);
  await retry.click();await dialog.waitFor({state:"detached"});
  assert.match(await p.textContent("#alert"),/Decision sent to Sam/);
  assert.deepEqual(posts,[posts[0],posts[0],posts[0]]);
  assert.equal(saved.size,1);
});

for(const width of [320,390])test("Mobile decision receipt stays in view and preserves the next draft at "+width,async t=>{
  const {p,open,handlers,posts,items,receipt,dialog}=await decisionFixture(t,width);
  const sibling={...items[0],id:14,revision:19,lead_id:"dev-1",question:"Publish the comparison?",
    work_id:0,work_version:0};
  items.unshift(sibling);
  const briefing=handlers.briefing;
  handlers.briefing=(...args)=>args[3].get("item")==="decision:14"?sibling:briefing(...args);
  handlers.inbox=()=>({unread:items.length+1,latest:[
    ...items.map(i=>({thread:"decision:"+i.id,id:i.revision,kind:"decision",sender:i.lead_id,title:i.title,count:1})),
    {thread:"dm:eng",id:17,kind:"dm",sender:"eng",count:1}]});
  handlers.decision=()=>{if(posts.length===1){items.pop();return "drop";}return receipt;};
  await open("/#activity");
  await p.locator("#open-inbox").tap();
  await p.locator('#inbox-items [data-thread="decision:13"]').tap();
  const input=dialog.locator("textarea");
  await input.fill("Hold this version.");
  await dialog.getByRole("button",{name:"Send decision"}).tap();
  const retry=dialog.getByRole("button",{name:"Retry same answer"});
  await retry.waitFor();
  if(width===390){
    const current=handlers.briefing;
    handlers.briefing=()=>({status:503,error:"Unavailable"});
    await p.clock.fastForward(6000);
    await p.locator("#alert").getByText(/Connection interrupted/).waitFor();
    handlers.briefing=current;
  }
  await retry.tap();
  await dialog.waitFor({state:"detached"});
  await p.clock.fastForward(6000);
  const status=p.locator("#alert");
  assert.equal(await status.getAttribute("role"),"status");
  assert.match(await status.innerText(),/Decision sent to Sam/);
  const box=await status.boundingBox();
  assert.ok(box.y>=-1&&box.y+box.height<=p.viewportSize().height,JSON.stringify(box));
  assert.equal(await p.textContent("#inbox-count"),"2");
  await p.locator('#initiatives [data-key="Decision-14"]').getByRole("button",{name:"Answer"}).tap();
  await input.fill("Still drafting.");
  await p.clock.fastForward(16000);
  assert.equal(await input.inputValue(),"Still drafting.");
  assert.ok(await input.evaluate(el=>el===document.activeElement));
  assert.deepEqual(posts,[posts[0],posts[0]]);
});

test("A decision withdrawn during submission hides its source and a refused replay stays closed",async t=>{
  const {p,open,handlers,posts,items,dialog}=await decisionFixture(t,390);
  let release;
  const delayed=new Promise(done=>{release=done;});
  handlers.decision=()=>posts.length===1?delayed:{status:409,error:"Decision withdrawn."};
  await open("/#activity");
  await p.locator("#initiatives").getByRole("button",{name:"Answer"}).click();
  await dialog.locator("textarea").fill("Hold.");
  await dialog.getByRole("button",{name:"Send decision"}).click();
  items.pop();
  await p.clock.fastForward(16000);
  await dialog.locator("textarea").waitFor({state:"detached"});
  assert.doesNotMatch(await dialog.innerText(),/Keep it internal/);
  assert.equal(posts.length,1);
  release("drop");
  await dialog.getByRole("button",{name:"Retry same answer"}).click();
  await dialog.getByText(/no longer current/).waitFor();
  assert.ok(await dialog.getByRole("button",{name:"Send decision"}).isDisabled());
  assert.doesNotMatch(await p.textContent("#alert"),/Decision sent/);
  assert.deepEqual(posts,[posts[0],posts[0]]);
});

test("A decision is confirmed only for the exact question, recipient and new answer event",async t=>{
  const {p,open,handlers,posts,items,receipt,dialog}=await decisionFixture(t,390);
  const faults=[{member_id:"dev-1"},{question_id:14},{ok:false},{event_id:0},{event_id:18},
    {event_id:"30"},{event_id:undefined},{version:8},{request_id:"other"}];
  handlers.decision=()=>{
    if(faults.length)return {...receipt,...faults.shift()};
    items.pop();return receipt;
  };
  await open("/#activity");
  await p.locator("#initiatives").getByRole("button",{name:"Answer"}).click();
  await dialog.locator("textarea").fill("Hold.");
  const send=dialog.getByRole("button",{name:"Send decision"});
  const count=faults.length;
  for(let i=0;i<count;i++){
    await send.click();await dialog.getByText(/No confirmation/).waitFor();
    assert.doesNotMatch(await p.textContent("#alert"),/Decision sent/);
    assert.equal(await dialog.locator("textarea").inputValue(),"Hold.");
    assert.equal(posts.length,i+1);
  }
  await send.click();await dialog.waitFor({state:"detached"});
  assert.match(await p.textContent("#alert"),/Decision sent to Sam/);
  assert.deepEqual(posts,Array(count+1).fill(posts[0]));
});

test("Decision details stay bound to the Inbox recipient and Work revision",async t=>{
  const {p,open,posts,items,detail,dialog}=await decisionFixture(t,390);
  await open("/#activity");
  const stale=dialog.getByText(/no longer current/);
  const later=dialog.getByRole("button",{name:"Later"});
  detail.lead_id="dev-1";
  await p.click("#open-inbox");await p.click("#inbox-items button");await stale.waitFor();
  assert.equal(await dialog.locator("textarea").count(),0);
  await later.click();
  detail.lead_id="eng";detail.work_version++;
  const answer=p.locator("#initiatives").getByRole("button",{name:"Answer"});
  await answer.click();await stale.waitFor();
  assert.doesNotMatch(await dialog.innerText(),/Keep it internal/);
  await later.click();
  detail.work_version--;
  await answer.click();await dialog.locator("textarea").fill("Hold.");
  items[0].work_version++;
  await p.clock.fastForward(16000);await stale.waitFor();
  assert.equal(await dialog.locator("textarea").count(),0);
  assert.deepEqual(posts,[]);
});

test("A withdrawn decision closes its source and cannot be submitted",async t=>{
  const {p,open,handlers,posts}=await inboxFixture(t,390);
  const item={category:"Decision",id:5,revision:6,lead_id:"eng",status:"needs_decision",title:"Review",question:"Release?",
              recommendation:"Private recommendation",updated_at:now,work_id:0,work_version:0};
  let visible=true;
  handlers.inbox=()=>visible?{unread:1,latest:[{thread:"decision:5",id:6,kind:"decision",sender:"eng",
      title:item.title,count:1}]}:{unread:0,latest:[]};
  handlers.briefing=(_member,_before,_job,q)=>q.get("item")==="decision:5"?
    item:{items:visible?[item]:[],threads:[],retired:[]};
  await open("/#activity");
  await p.click("#open-inbox");await p.click("#inbox-items button");
  const dialog=p.getByRole("dialog",{name:"Owner decision"});
  await dialog.locator("textarea").fill("Hold.");
  visible=false;await p.clock.fastForward(16000);
  await dialog.getByText(/no longer current/).waitFor();
  assert.doesNotMatch(await dialog.innerText(),/Private recommendation/);
  assert.ok(await dialog.getByRole("button",{name:"Send decision"}).isDisabled());
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Identify same-subject messages and restore batches at "+width,async t=>{
  const {p,open,handlers,posts}=await inboxFixture(t,width);
  handlers.inbox=()=>({unread:0,latest:[]});
  const recipients=["eng","dev-1"];
  handlers.cleanup=data=>data?{}:({digest:"reviewed",items:recipients.map((peer,n)=>({
    thread:"pair:coordinator:"+peer,title:"Account choices",key:"message:"+(21+n),
    posts:[{actor:"coordinator",id:21+n,body:"Please ask your reports."}]
  })),deleted:recipients.map((peer,n)=>({sender:"coordinator",recipient:peer,first_message:11+n,
    rooms:0,posts:1,id:"batch-"+n}))});
  await open("/#activity");await p.click("#open-inbox");await p.click("#organize>summary");
  const section=p.locator("#cleanup-results");
  const choose=section.getByRole("checkbox",{name:/Aster → Alex Reed.*#22/});
  await choose.check();
  await section.getByRole("button",{name:"Move 1 to Trash"}).click();
  await p.waitForFunction(()=>document.querySelector("#cleanup-results input:not(:disabled)")!==null);
  assert.equal(await section.evaluate(e=>e.scrollWidth-e.clientWidth),0);
  await section.getByRole("button",{name:/Restore 1 message.*Aster → Sam.*#11/}).click();
  await p.waitForFunction(()=>document.querySelector("#cleanup-results input:not(:disabled)")!==null);
  assert.deepEqual(posts,[{op:"cleanup",body:{digest:"reviewed",selected:["message:22"]}},
                          {op:"cleanup",body:{restore:"batch-0"}}]);
});

test("Inbox opens a buried mention before reading it and preserves counts beyond 64 threads",async t=>{
  const {p,open,handlers,posts}=await inboxFixture(t,320);
  const latest=Array.from({length:64},(_,i)=>({thread:"group:"+(i+1),id:100-i,title:"Group "+(i+1),
    sender:"eng",count:1,kind:"mention"}));
  handlers.inbox=()=>({unread:67,latest});
  handlers.conversation=(thread,before)=>({thread,group:{id:1,title:"Group 1",revision:1,members:["eng","dev-1"]},
    before:before?null:106,items:[{id:before?100:145,member_id:"eng",body:before?"@owner verify":"Other post",created_at:now}]});
  handlers.seen=body=>body;
  // Observe the receipt before another refresh can repair a short count.
  await p.clock.pauseAt(new Date((now+10)*1000));
  await open("/#activity");await p.tap("#open-inbox");
  assert.equal(await p.locator("#inbox-items button").count(),64);
  assert.equal(await p.locator("#chat-inbox").evaluate(e=>e.scrollWidth-e.clientWidth),0);
  await p.locator("#inbox-items button").first().press("Enter");
  await p.waitForSelector('#open-inbox[aria-label="Inbox, 66 unread"]',{state:"attached"});
  assert.match(await p.innerText("#messages article:focus"),/@owner verify/);
  assert.deepEqual(posts,[{op:"seen",body:{thread:"group:1",through:100}}]);
});

for(const lost of [false,true])test("Inbox alerts require opt-in and keep a newer DM after a "+(lost?"lost":"late")+" read receipt",async t=>{
  const {p,open,handlers,posts}=await inboxFixture(t,1180);
  await p.addInitScript(()=>{
    window.notices=[];window.requests=0;
    window.Notification=class{
      static permission="default";
      static async requestPermission(){window.requests++;return this.permission="granted";}
      constructor(title,options){this.title=title;this.options=options;notices.push(this);}
      close(){this.closed=true;this.onclose?.();}
    };
    let hidden=false;
    Object.defineProperty(document,"hidden",{get:()=>hidden});
    document.hasFocus=()=>!hidden;
    window.hideTab=value=>{hidden=value;document.dispatchEvent(new Event("visibilitychange"));};
  });
  let id=0,release;
  const pending=new Promise(resolve=>{release=resolve;});
  const thread="dm:coordinator";
  handlers.inbox=()=>id?{unread:1,latest:[{id,thread,kind:"dm",sender:"coordinator",count:1}]}:{unread:0,latest:[]};
  handlers.messages=member=>({member,items:[{id,member_id:member,body:"Private content "+id,created_at:now}]});
  handlers.seen=body=>body.through===1?pending:body;
  await open("/#activity");await p.click("#open-inbox");
  assert.equal(await p.evaluate(()=>requests),0);
  await p.click("#inbox-notify");await p.click("#inbox-close");
  assert.equal(await p.evaluate(()=>requests),1);
  await p.evaluate(()=>hideTab(true));id=1;
  await p.clock.fastForward(16000);await p.waitForFunction(()=>notices.length===1);
  assert.doesNotMatch(await p.evaluate(()=>JSON.stringify(notices)),/Private content/);
  await p.evaluate(()=>{hideTab(false);notices[0].onclick();});
  await p.waitForSelector('#messages [data-message="1"]');
  await p.evaluate(()=>hideTab(true));id=2;
  await p.clock.fastForward(16000);await p.waitForFunction(()=>notices.length===2);
  const prior=p.waitForEvent(lost?"requestfailed":"requestfinished",r=>r.url().includes("op=seen"));
  release(lost?"drop":{through:1});await prior;
  const poll=p.waitForResponse(r=>r.url().includes("op=inbox"));
  await p.clock.fastForward(16000);await poll;
  assert.equal(await p.evaluate(()=>notices.length===2&&!notices[1].closed),true);
  assert.equal(await p.getAttribute("#open-inbox","aria-label"),"Inbox, 1 unread");
  await p.evaluate(()=>hideTab(false));
  await p.waitForSelector('#open-inbox[aria-label="Inbox"]',{state:"attached"});
  assert.equal(await p.evaluate(()=>notices[1].closed),true);
  assert.deepEqual(posts,[1,2].map(through=>({op:"seen",body:{thread,through}})));
});

test("Sign-in waits for the account choice, sends the nonce to GIS, handles denial and allows retry",async t=>{
  const {p,open,posts,scripts,handlers,user}=await portal(t,{width:390});
  handlers.login=()=>({status:403,error:"Denied"});
  await open("/signin.html");
  assert.deepEqual(posts,[{op:"nonce",body:{}}]);
  assert.deepEqual(await p.evaluate(()=>{
    const {nonce,client_id,auto_select}=google.accounts.id.options;return {nonce,client_id,auto_select};
  }),{nonce:"test-challenge",client_id:"fake-client-id",auto_select:false});
  await p.click("#google button");
  await p.waitForSelector("#retry");
  assert.match(await p.textContent("#feedback"),/not authorized/i);
  handlers.login=()=>user;
  await p.click("#retry");
  await p.click("#google button");
  await p.waitForSelector("#workspace");
  assert.equal(await p.textContent("#account"),user.email+" · owner");
  assert.deepEqual(posts.map(m=>m.op),["nonce","login","nonce","login"]);
  assert.deepEqual(posts[3].body,{credential:"simulated-credential"});
  assert.equal(scripts.length,2);
  await p.click("#logout");
  await p.waitForSelector("#google button");
  assert.deepEqual(posts.slice(4),[{op:"logout",body:{}},{op:"nonce",body:{}}]);
});

test("Viewer can browse and search at phone width, with no private fetch, Google script or write",async t=>{
  const {p,open,reads,posts,scripts}=await portal(t,{role:"viewer",width:390});
  await open("/#settings");
  assert.equal(await p.isVisible("#prefs"),false);
  assert.equal(await p.isVisible("#settings"),false);
  assert.equal(await p.isVisible("#heartbeat"),false);
  assert.equal(await p.textContent("#members"),"3");
  assert.equal(await p.textContent("#working"),"1");
  await p.click('[data-group="engineering"]');
  await p.fill("#find","developer");
  assert.equal(await p.locator("#people button").count(),1);
  await p.click("#people button");
  assert.equal(await p.textContent("#person"),"Alex Reed");
  assert.equal(await p.isVisible("#chat"),false);
  await p.click("#close");
  await p.click('[data-view="activity"]');
  await p.click("#jobs button");
  assert.equal(await p.textContent("#person"),"Sam");
  await p.click("#reports button");
  assert.equal(await p.textContent("#person"),"Alex Reed");
  assert.equal(await p.isVisible("#chat"),false);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.deepEqual([...new Set(reads)].sort(),["session","snapshot"]);
  assert.deepEqual([...posts,...scripts],[]);
});

test("Saving a key starts nothing. Start requires a positive chosen budget and explicit consent. Stop sends one new receipt",async t=>{
  const {p,open,config,handlers,posts}=await portal(t,{width:390});
  config.key={configured:false,revision:0};
  handlers["save-key"]=()=>config.key={configured:true,hint:"…0001",revision:1,updated_at:now};
  handlers.control=body=>{
    config.enabled=config.authorized=body.action==="start";
    config.version++;
    if(config.enabled){config.budget=body.budget;config.goal=body.goal;}
    return {ok:true};
  };
  await open("/#settings");
  assert.equal(await p.isDisabled("#go"),true);
  assert.equal(await p.inputValue("#limit"),"");
  assert.equal(await p.isChecked("#confirm"),false);
  await p.fill("#newkey",key);
  await p.press("#newkey","Enter");
  assert.equal(await p.inputValue("#newkey"),key);
  assert.deepEqual(posts,[]);
  await p.click("#save");
  await p.waitForSelector("#go:enabled");
  assert.equal(await p.inputValue("#newkey"),"");
  await p.fill("#goal","Review docs");
  for(const input of ["","0","10001"]){
    await p.fill("#limit",input);
    await p.check("#confirm");
    await p.click("#go");
    assert.equal(await p.locator("#limit").evaluate(el=>el.validity.valid),false);
  }
  await p.fill("#limit","17");
  assert.equal(await p.isChecked("#confirm"),false);
  await p.click("#go");
  assert.deepEqual(posts,[{op:"save-key",body:{value:key,revision:0}}]);
  await p.check("#confirm");
  await p.click("#go");
  await p.waitForSelector("#stop:enabled");
  assert.equal(await p.isDisabled("#newkey"),true);
  assert.equal(await p.textContent("#running"),"Enabled");
  await p.click("#stop");
  await p.waitForSelector("#go:enabled");
  assert.equal(await p.isChecked("#confirm"),false);
  const start=posts[1].body.request_id,stop=posts[2].body.request_id;
  for(const id of [start,stop])assert.match(id,/^[a-f0-9-]{36}$/);
  assert.notEqual(start,stop);
  assert.deepEqual(posts.slice(1),[
    {op:"control",body:{version:7,request_id:start,action:"start",confirm_spend:true,goal:"Review docs",budget:17,model:"test-model",key_revision:1}},
    {op:"control",body:{version:8,request_id:stop,action:"stop"}}
  ]);
});

test("No first heartbeat blocks paid Start and leaves key management available in owner Settings",async t=>{
  const {p,open,config,reads,posts}=await portal(t,{width:390});
  config.worker_online=false;
  config.last_seen=null;
  await open();
  assert.equal(reads.includes("settings"),false);
  await p.click("#prefs");
  await p.waitForSelector("#worker-warning");
  assert.match(await p.textContent("#heartbeat"),/offline.*no heartbeat yet/i);
  assert.match(await p.textContent("#worker-warning"),/Vercel daemon.*Neon/);
  assert.equal(await p.isDisabled("#go"),true);
  assert.equal(await p.isDisabled("#confirm"),true);
  for(const selector of ["#save","#remove","#newkey","#show"])assert.equal(await p.isEnabled(selector),true);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await p.click('[data-view="activity"]');
  await p.waitForSelector("#activity");
  assert.equal(await p.isVisible("#heartbeat"),false);
  assert.equal(await p.isVisible("#worker-warning"),false);
  assert.deepEqual(posts,[]);
});

test("Heartbeat loss clears approval, keeps the draft and never starts work on recovery",async t=>{
  const {p,open,config,posts}=await portal(t);
  await open("/#settings");
  assert.match(await p.textContent("#heartbeat"),/online.*just now/i);
  await p.fill("#goal","Check the docs");
  await p.fill("#limit","4");
  await p.check("#confirm");
  config.worker_online=false;
  config.last_seen=now-300;
  await p.clock.fastForward(5100);
  await p.waitForSelector("#worker-warning");
  assert.match(await p.textContent("#heartbeat"),/5m ago/);
  assert.equal(await p.isDisabled("#go"),true);
  config.worker_online=true;
  config.last_seen=now;
  await p.clock.fastForward(5100);
  await p.waitForSelector("#go:enabled");
  assert.equal(await p.isVisible("#worker-warning"),false);
  assert.equal(await p.isChecked("#confirm"),false);
  assert.equal(await p.inputValue("#goal"),"Check the docs");
  assert.equal(await p.inputValue("#limit"),"4");
  await p.click("#go");
  assert.deepEqual(posts,[]);
});

test("A failed settings refresh clears the last heartbeat and approval until a fresh check",async t=>{
  const {p,open,config,handlers,posts}=await portal(t);
  await open("/#settings");
  await p.fill("#goal","Review documentation");
  await p.fill("#limit","4");
  await p.check("#confirm");
  handlers.settings=()=>({status:503,error:"Unavailable"});
  await p.clock.fastForward(5100);
  await p.waitForSelector("#alert");
  assert.equal(await p.isVisible("#heartbeat"),false);
  assert.equal(await p.isDisabled("#go"),true);
  handlers.settings=()=>config;
  await p.clock.fastForward(5100);
  await p.waitForSelector("#heartbeat");
  assert.equal(await p.isChecked("#confirm"),false);
  assert.equal(await p.inputValue("#goal"),"Review documentation");
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Held checks show the affected model and usage before Resume at "+width,async t=>{
  const {p,open,config,posts}=await portal(t,{width});
  config.enabled=config.authorized=true;
  config.held_turns=[
    {turn_id:2,member_id:"coordinator",name:"Aster",
     detail:"Private check was rate limited. anthropic:claude-sonnet-5-5 · Token usage unknown."},
    {turn_id:7,member_id:"eng",name:"Sam",
     detail:"Final reply · openai:test-model · Interrupted. Reported 27 input and 13 output tokens."}];
  await open("/#settings");
  const held=p.locator("#held-turns");
  await held.locator("small").first().waitFor();
  assert.deepEqual(await held.locator("small").allTextContents(),config.held_turns.map(item=>item.detail));
  assert.equal(await held.evaluate(e=>e.scrollWidth-e.clientWidth),0);
  p.once("dialog",d=>d.dismiss());
  await held.getByRole("button",{name:"Resume member"}).first().click();
  assert.deepEqual(posts,[]);
});

test("A held turn waits for explicit confirmation and resumes only that attempt",async t=>{
  const {p,open,config,handlers,posts}=await portal(t,{width:320});
  config.enabled=config.authorized=true;
  config.held_turns=[{turn_id:17,member_id:"coordinator",name:"Aster"}];
  handlers.control=()=>{config.held_turns=[];return {ok:true};};
  await open("/#settings");
  const resume=p.getByRole("button",{name:"Resume member"});
  await resume.waitFor();
  assert.match(await p.textContent("#held-turns"),/paid call.*Aster.*#17/);
  p.once("dialog",d=>d.dismiss());
  await resume.click();
  assert.deepEqual(posts,[]);
  p.once("dialog",d=>d.accept());
  await resume.click();
  await p.waitForSelector("#held-turns",{state:"hidden"});
  assert.equal(posts.length,1);
  assert.deepEqual(posts[0],{op:"control",body:{action:"resume_turn",turn_id:17,
    confirm_spend:true,version:7,request_id:posts[0].body.request_id}});
  assert.match(posts[0].body.request_id,/^[a-f0-9-]{36}$/);
});

test("A lost Resume only clears the warning once that specific hold is gone",async t=>{
  const {p,open,config,handlers,posts}=await portal(t,{width:320});
  config.enabled=config.authorized=true;
  config.held_turns=[{turn_id:17,member_id:"coordinator",name:"Aster"}];
  handlers.control=()=>"drop";
  await open("/#settings");
  handlers.settings=()=>"drop";
  p.on("dialog",d=>d.accept());
  await p.getByRole("button",{name:"Resume member"}).click();
  await p.waitForSelector("#alert:has-text('Connection interrupted')");
  handlers.settings=()=>config;
  await p.clock.fastForward(5500);
  await p.waitForSelector("#held-turns button:enabled");
  assert.match(await p.textContent("#alert"),/No confirmation/);
  config.held_turns=[{turn_id:18,member_id:"coordinator",name:"Aster"}];
  await p.clock.fastForward(5500);
  await p.waitForSelector("#held-turns:has-text('#18')");
  assert.match(await p.textContent("#alert"),/Turn #17 is no longer on hold/);
  assert.equal(posts.length,1);
});

test("An offline worker can be stopped even after owner freshness expires",async t=>{
  const {p,open,user,config,handlers,posts}=await portal(t);
  config.enabled=config.authorized=true;
  config.worker_online=false;
  config.last_seen=now-7200;
  user.fresh_until=now-1;
  handlers.control=()=>{config.enabled=false;config.version++;return {ok:true};};
  await open("/#settings");
  assert.match(await p.textContent("#heartbeat"),/offline.*2h ago/i);
  assert.match(await p.textContent("#worker-warning"),/stop work/i);
  await p.click("#stop");
  await p.waitForSelector("#start");
  assert.equal(await p.isDisabled("#go"),true);
  assert.deepEqual(posts.map(m=>[m.op,m.body.action]),[["control","stop"]]);
});

test("Owner sees the rolling cap and can still stop. Capacity returning does not submit a new Start",async t=>{
  const {p,open,config,handlers,posts}=await portal(t);
  config.enabled=config.authorized=true;
  config.budget=2;
  await open("/#settings");
  assert.equal(await p.textContent("#budget"),"2 / 2");
  assert.match(await p.textContent("#status"),/limit reached.*24-hour/i);
  assert.equal(await p.isEnabled("#stop"),true);
  const current=handlers.snapshot;
  handlers.snapshot=()=>({...current(),usage:{calls:1,budget:2}});
  await p.clock.fastForward(5100);
  await p.waitForSelector("#budget:has-text('1 / 2')");
  assert.doesNotMatch(await p.textContent("#status"),/limit reached/i);
  assert.deepEqual(posts,[]);
});

test("The same account losing its owner role clears private settings",async t=>{
  const {p,open,user,posts}=await portal(t);
  await open("/#settings");
  await p.click("#show");
  await p.waitForSelector("#secret");
  user.role="viewer";
  await p.clock.fastForward(5100);
  await p.waitForSelector("#account:has-text('· viewer')");
  assert.equal(await p.textContent("#secret"),"");
  assert.equal(await p.isVisible("#prefs"),false);
  assert.equal(await p.isVisible("#settings"),false);
  assert.equal(await p.isVisible("#heartbeat"),false);
  assert.deepEqual(posts,[{op:"reveal-key",body:{}}]);
});

test("Key reveal clears the value after 15 seconds and immediately on navigation",async t=>{
  const {p,open,posts}=await portal(t);
  await open("/#settings");
  assert.equal(await p.isVisible("#reauth"),false);
  assert.equal(await p.textContent("#secret"),"");
  await p.click("#show");
  await p.waitForSelector("#secret");
  assert.equal(await p.textContent("#secret"),key);
  await p.clock.fastForward(13000);
  assert.equal(await p.isVisible("#secret"),true);
  await p.clock.fastForward(2100);
  assert.equal(await p.textContent("#secret"),"");
  assert.equal(await p.isVisible("#secret"),false);
  await p.click("#show");
  await p.waitForSelector("#secret");
  await p.click('[data-view="team"]');
  await p.waitForSelector("#team");
  assert.equal(await p.textContent("#secret"),"");
  assert.deepEqual(posts,[{op:"reveal-key",body:{}},{op:"reveal-key",body:{}}]);
});

test("Expired approval returns through Google confirmation to Settings without replaying the action",async t=>{
  const {p,user,handlers,posts,open}=await portal(t);
  handlers.login=()=>{user.fresh_until=now+300;return user;};
  handlers["reveal-key"]=()=>({error:"Sign in again.",status:428});
  await open("/#settings");
  assert.equal(await p.isVisible("#reauth"),false);
  user.fresh_until=now-1;
  await p.click("#show");
  await p.waitForSelector("#reauth");
  assert.match(await p.textContent("#alert"),/confirm.*Google/i);
  assert.equal(await p.textContent("#secret"),"");
  await p.click("#reauth a");
  await p.click("#google button");
  await p.waitForSelector("#model:not(:empty)");
  assert.equal(await p.isVisible("#reauth"),false);
  assert.deepEqual(posts.map(m=>m.op),["reveal-key","nonce","login"]);
});

test("Expired approval still permits stopping a running team",async t=>{
  const {p,user,config,handlers,posts,open}=await portal(t);
  user.fresh_until=now-1;
  config.enabled=config.authorized=true;
  config.active=1;
  handlers.control=()=>{config.enabled=false;config.version++;return {ok:true};};
  await open("/#settings");
  await p.waitForSelector("#reauth");
  assert.equal(await p.isDisabled("#show"),true);
  await p.click("#stop");
  await p.waitForSelector("#start");
  assert.equal(await p.isDisabled("#save"),true);
  assert.equal(await p.isDisabled("#go"),true);
  assert.deepEqual(posts.map(m=>m.body.action),["stop"]);
});

test("A changed provider key revision clears spend confirmation before starting",async t=>{
  const {p,open,config,posts}=await portal(t);
  await open("/#settings");
  await p.fill("#goal","Test goal");
  await p.fill("#limit","20");
  await p.check("#confirm");
  config.key={...config.key,revision:4,hint:"…0002"};
  await p.clock.fastForward(5100);
  await p.waitForSelector("#keyhint:has-text('0002')");
  assert.equal(await p.isChecked("#confirm"),false);
  assert.deepEqual(posts,[]);
});

test("Changing the goal or limit cancels consent. Enter on either input cannot start paid work",async t=>{
  const {p,open,handlers,posts}=await portal(t);
  handlers.control=()=>({ok:true});
  await open("/#settings");
  await p.fill("#goal","Test goal");
  await p.fill("#limit","20");
  await p.check("#confirm");
  await p.press("#confirm","Enter");
  await p.press("#limit","Enter");
  await p.fill("#limit","35");
  assert.equal(await p.isChecked("#confirm"),false);
  await p.check("#confirm");
  await p.fill("#goal","Changed goal");
  assert.equal(await p.isChecked("#confirm"),false);
  await p.click('[data-view="team"]');
  await p.waitForSelector("#team");
  assert.deepEqual(posts,[]);
});

test("An unconfirmed Start is never replayed by polling. A deliberate retry retains the request ID",async t=>{
  const {p,open,handlers,posts,config}=await portal(t);
  handlers.control=()=>"drop";
  await open("/#settings");
  await p.fill("#goal","Test goal");
  await p.fill("#limit","8");
  await p.check("#confirm");
  await p.click("#go");
  await p.waitForSelector("#alert");
  await p.waitForSelector("#go:enabled");
  assert.match(await p.textContent("#alert"),/no confirmation/i);
  await p.clock.fastForward(5100);
  assert.equal(posts.length,1);
  handlers.control=()=>{config.enabled=config.authorized=true;config.version++;return {ok:true};};
  await p.click("#go");
  await p.waitForSelector("#stop");
  assert.deepEqual(posts,[posts[0],posts[0]]);
});

async function routed(t,options={}){
  const client=await portal(t,options);
  const {config,handlers}=client;
  config.workers=8;
  config.capacity={limit:2,effective:2,retry_at:0,reason:""};
  config.routes={openai:config.key};
  for(const team of ["engineering","marketing","developers","community"]){
    config.routes[team]={configured:false,revision:config.key.revision};
  }
  handlers["save-key"]=({slot="openai",value})=>{
    for(const meta of Object.values(config.routes))meta.revision++;
    return Object.assign(config.routes[slot],{configured:!!value,hint:value?"…"+value.slice(-4):"",updated_at:now});
  };
  return client;
}

test("Settings distinguish one saved key from eight simultaneous turns and separate review from release",async t=>{
  const {p,open,posts}=await routed(t,{width:320});
  await open("/#settings");
  assert.match(await p.textContent("#model"),/1 key saved/);
  assert.match(await p.textContent("#turns"),/up to 8 simultaneous turns.*0 active/i);
  assert.match(await p.textContent("#inheritance"),/Default.*Aster.*Key for.*Save key.*share one call budget/i);
  assert.match(await p.textContent("#settings"),/Key changes reset permissions for managed sessions and Studio fixes/i);
  assert.match(await p.textContent(".scope"),/Hosted.*organization.*OpenAI.*Vercel Sandbox.*Google Meet.*voice host.*team server.*Review.*tested patch.*GitHub and production unchanged/is);
  assert.deepEqual(await p.locator("#slot option").evaluateAll(nodes=>nodes.map(n=>n.value)),
    ["openai","engineering","marketing","developers","community"]);
  assert.equal(await p.inputValue("#concurrency"),"2");
  assert.equal(await p.inputValue("#limit"),"");
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.deepEqual(posts,[]);
});

test("Email and calendar have independent receipts even with the worker online",async t=>{
  const {p,config,open}=await portal(t,{width:320});
  config.mail={linked:5,attention:0,recent:4};
  config.calendar={state:"unknown",seen:null};
  await open("/#settings");
  assert.match(await p.textContent("#heartbeat"),/Worker online/);
  assert.match(await p.textContent("#mail-health"),/5 linked.*4 checked.*paused/);
  assert.match(await p.textContent("#calendar-health"),/No calendar check/);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
});
test("Team overrides add, reveal, replace, and remove only the selected key at the global revision",async t=>{
  const {p,open,posts}=await routed(t);
  const teamKey=key+"2020",replacement=key+"3030";
  await open("/#settings");
  await p.selectOption("#slot","engineering");
  assert.match(await p.textContent("#keyhint"),/uses the default/i);
  assert.equal(await p.isVisible("#show"),false);
  assert.equal(await p.isVisible("#remove"),false);
  await p.fill("#newkey",teamKey);
  await p.click("#save");
  await p.waitForSelector("#keyhint:has-text('2020')");
  assert.match(await p.textContent("#model"),/2 keys saved/);
  await p.click("#show");
  await p.waitForSelector("#secret");
  await p.fill("#newkey",replacement);
  p.once("dialog",d=>d.accept());
  await p.click("#save");
  await p.waitForSelector("#keyhint:has-text('3030')");
  assert.equal(await p.textContent("#secret"),"");
  p.once("dialog",d=>d.accept());
  await p.click("#remove");
  await p.waitForSelector("#keyhint:has-text('default')");
  assert.match(await p.textContent("#model"),/1 key saved/);
  assert.equal(await p.isVisible("#remove"),false);
  await p.selectOption("#slot","openai");
  await p.click("#show");
  await p.waitForSelector("#secret");
  assert.deepEqual(posts,[
    {op:"save-key",body:{slot:"engineering",value:teamKey,revision:3}},
    {op:"reveal-key",body:{slot:"engineering",revision:4}},
    {op:"save-key",body:{slot:"engineering",value:replacement,revision:4}},
    {op:"save-key",body:{slot:"engineering",value:null,revision:5}},
    {op:"reveal-key",body:{revision:6}}
  ]);
});

test("A team key cannot replace the required default. Default writes retain their original shape",async t=>{
  const {p,open,posts,config}=await routed(t);
  config.key.configured=false;
  config.routes.marketing={configured:true,revision:3,hint:"…1000",updated_at:now};
  await open("/#settings");
  await p.selectOption("#slot","marketing");
  assert.equal(await p.isDisabled("#go"),true);
  assert.match(await p.textContent("#status"),/default.*key/i);
  await p.selectOption("#slot","openai");
  await p.fill("#newkey",key);
  await p.click("#save");
  await p.waitForSelector("#go:enabled");
  p.once("dialog",d=>d.accept());
  await p.click("#remove");
  await p.waitForSelector("#keyhint:has-text('No default')");
  assert.equal(await p.isDisabled("#go"),true);
  assert.deepEqual(posts,[
    {op:"save-key",body:{value:key,revision:3}},{op:"save-key",body:{value:null,revision:4}}
  ]);
});

test("Switching teams confirms discarding the current input. Saving freezes the destination until refresh",async t=>{
  const {p,open,handlers,posts}=await routed(t);
  const ack=Promise.withResolvers(),save=handlers["save-key"];
  handlers["save-key"]=async body=>{await ack.promise;return save(body);};
  await open("/#settings");
  await p.selectOption("#slot","developers");
  await p.fill("#newkey",key+"1111");
  p.once("dialog",d=>d.dismiss());
  await p.selectOption("#slot","marketing");
  assert.equal(await p.inputValue("#slot"),"developers");
  assert.equal(await p.inputValue("#newkey"),key+"1111");
  p.once("dialog",d=>d.accept());
  await p.selectOption("#slot","community");
  assert.equal(await p.inputValue("#newkey"),"");
  await p.fill("#newkey",key+"2222");
  await p.click("#save");
  assert.equal(await p.isDisabled("#slot"),true);
  assert.equal(await p.isDisabled("#newkey"),true);
  ack.resolve();
  await p.waitForSelector("#keyhint:has-text('2222')");
  assert.equal(await p.isEnabled("#slot"),true);
  assert.deepEqual(posts,[{op:"save-key",body:{slot:"community",value:key+"2222",revision:3}}]);
});

test("Switching away and back before reveal completes keeps the old result hidden",async t=>{
  const {p,open,handlers,posts}=await routed(t);
  const ack=Promise.withResolvers();
  handlers["reveal-key"]=()=>ack.promise;
  await open("/#settings");
  const response=p.waitForResponse(r=>r.url().includes("op=reveal-key"));
  await p.click("#show");
  await p.selectOption("#slot","marketing");
  await p.selectOption("#slot","openai");
  ack.resolve({value:key});
  await (await response).finished();
  await p.clock.fastForward(100);
  assert.equal(await p.textContent("#secret"),"");
  assert.deepEqual(posts,[{op:"reveal-key",body:{revision:3}}]);
});

test("A key rotation during reveal keeps the obsolete response hidden",async t=>{
  const {p,open,handlers,posts}=await routed(t);
  const ack=Promise.withResolvers();
  handlers["reveal-key"]=()=>ack.promise;
  await open("/#settings");
  const response=p.waitForResponse(r=>r.url().includes("op=reveal-key"));
  await p.click("#show");
  handlers["save-key"]({slot:"engineering",value:key+"5555"});
  await p.clock.fastForward(5100);
  await p.waitForSelector("#model:has-text('2 keys saved')");
  ack.resolve({value:key});
  await (await response).finished();
  await p.clock.fastForward(100);
  assert.equal(await p.textContent("#secret"),"");
  assert.deepEqual(posts,[{op:"reveal-key",body:{revision:3}}]);
});

test("Another team's key edit cancels spend approval and requires review before saving a preserved entry",async t=>{
  const {p,open,handlers,posts}=await routed(t);
  await open("/#settings");
  await p.selectOption("#slot","developers");
  await p.fill("#newkey",key+"7777");
  await p.fill("#limit","99");
  await p.fill("#goal","Review the changelog");
  await p.selectOption("#concurrency","5");
  await p.check("#confirm");
  handlers["save-key"]({slot:"marketing",value:key+"9000"});
  await p.clock.fastForward(5100);
  await p.waitForSelector("#model:has-text('2 keys saved')");
  assert.equal(await p.inputValue("#slot"),"developers");
  assert.equal(await p.inputValue("#newkey"),key+"7777");
  assert.equal(await p.inputValue("#limit"),"99");
  assert.equal(await p.inputValue("#goal"),"Review the changelog");
  assert.equal(await p.inputValue("#concurrency"),"5");
  assert.equal(await p.isChecked("#confirm"),false);
  p.once("dialog",d=>d.dismiss());
  await p.click("#save");
  assert.deepEqual(posts,[]);
  p.once("dialog",d=>d.accept());
  await p.click("#save");
  await p.waitForSelector("#keyhint:has-text('7777')");
  assert.deepEqual(posts,[{op:"save-key",body:{slot:"developers",revision:4,value:key+"7777"}}]);
});

test("A 409 never resubmits a team edit automatically, and switching to the previous version of the API drops the team draft",async t=>{
  const {p,open,config,handlers,posts}=await routed(t);
  handlers["save-key"]=()=>({status:409,error:"Settings changed."});
  await open("/#settings");
  await p.selectOption("#slot","engineering");
  await p.fill("#newkey",key+"1234");
  await p.click("#save");
  await p.waitForSelector("#save:enabled");
  assert.equal(await p.inputValue("#newkey"),key+"1234");
  delete config.routes;delete config.capacity;
  await p.clock.fastForward(5100);
  await p.waitForSelector("#routes",{state:"hidden"});
  assert.equal(await p.inputValue("#newkey"),"");
  assert.equal(await p.isVisible("#concurrency"),false);
  assert.deepEqual(posts,[{op:"save-key",body:{value:key+"1234",slot:"engineering",revision:3}}]);
});

test("The selected simultaneous turn count is part of paid consent and Start, never Stop",async t=>{
  const {p,open,posts,config,handlers}=await routed(t);
  handlers.control=body=>{
    config.enabled=config.authorized=body.action==="start";
    config.version++;
    if(config.enabled){
      config.capacity={limit:body.concurrency,effective:body.concurrency,reason:"",retry_at:0};
      config.active=2;
    }else config.active=0;
    return {ok:true};
  };
  await open("/#settings");
  assert.deepEqual(await p.locator("#concurrency option").allTextContents(),["1","2","3","4","5","6","7","8"]);
  await p.fill("#limit","40");
  await p.fill("#goal","Check release notes");
  await p.check("#confirm");
  await p.selectOption("#concurrency","6");
  assert.equal(await p.isChecked("#confirm"),false);
  await p.click("#go");
  assert.deepEqual(posts,[]);
  await p.check("#confirm");
  await p.click("#go");
  await p.waitForSelector("#stop:enabled");
  assert.match(await p.textContent("#turns"),/2 active/);
  assert.match(await p.textContent("#capacity"),/cap 6.*limit 6/i);
  assert.equal(await p.isDisabled("#save"),true);
  await p.click("#stop");
  await p.waitForSelector("#go:enabled");
  assert.deepEqual(posts.map(m=>m.op),["control","control"]);
  assert.deepEqual(posts[0].body,{action:"start",request_id:posts[0].body.request_id,version:7,model:"test-model",
    key_revision:3,confirm_spend:true,goal:"Check release notes",budget:40,concurrency:6});
  assert.deepEqual(posts[1].body,{action:"stop",version:8,request_id:posts[1].body.request_id});
});

test("A lower server ceiling clamps the next grant and clears approval without discarding the owner's goal",async t=>{
  const {p,open,config,posts}=await routed(t);
  await open("/#settings");
  await p.fill("#goal","Research docs");
  await p.fill("#limit","5");
  await p.selectOption("#concurrency","8");
  await p.check("#confirm");
  config.workers=1;config.capacity.limit=config.capacity.effective=1;
  await p.clock.fastForward(5100);
  await p.waitForSelector("#turns:has-text('Up to 1')");
  assert.deepEqual(await p.locator("#concurrency option").allTextContents(),["1"]);
  assert.equal(await p.inputValue("#concurrency"),"1");
  assert.equal(await p.isChecked("#confirm"),false);
  assert.equal(await p.inputValue("#goal"),"Research docs");
  assert.deepEqual(posts,[]);
});

test("A shared cooldown remains visible across Start, cap recovery and return to full speed",async t=>{
  const {p,open,config,handlers,posts}=await routed(t,{width:390});
  config.capacity={limit:2,effective:0,retry_at:now+600,reason:"Provider asked Studio to wait."};
  handlers.control=body=>{
    config.enabled=config.authorized=true;
    config.version++;config.budget=body.budget;
    return {ok:true};
  };
  await open("/#settings");
  assert.match(await p.textContent("#recovery"),/all teams.*retry after.*Starting now keeps.*Provider asked/i);
  await p.fill("#goal","Review the docs");
  await p.fill("#limit","22");
  await p.check("#confirm");
  await p.click("#go");
  await p.waitForSelector("#stop:enabled");
  assert.equal(posts[0].body.concurrency,2);
  assert.match(await p.textContent("#recovery"),/all teams.*retry after/i);
  config.capacity={limit:2,effective:1,retry_at:0,reason:"Recovering."};
  await p.clock.fastForward(5100);
  await p.waitForSelector("#recovery:has-text('Recovering')");
  assert.match(await p.textContent("#capacity"),/cap 1.*limit 2/i);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  config.capacity={limit:2,effective:2,retry_at:0,reason:""};
  await p.clock.fastForward(5100);
  await p.waitForSelector("#recovery",{state:"hidden"});
  assert.equal(posts.length,1);
});

test("Session expiry clears the workspace and returns to sign-in without choosing an account",async t=>{
  const {p,open,posts,handlers}=await portal(t);
  await open("/");
  handlers.session=()=>({status:401,error:"Sign in again"});
  await p.clock.fastForward(5100);
  await p.waitForSelector("#google button");
  assert.equal(await p.locator("#workspace").count(),0);
  assert.deepEqual(posts,[{op:"nonce",body:{}}]);
});

test("Owner to viewer account change clears a private conversation and unsent text on refresh",async t=>{
  const {p,open,user,posts}=await portal(t);
  await open();
  await p.click("#root button");
  await p.waitForSelector("#messages article");
  await p.fill("#draft","Private draft");
  user.email="viewer@example.invalid";user.role="viewer";
  await p.clock.fastForward(3700);
  await p.waitForSelector("#account:has-text('viewer@example.invalid')");
  assert.equal(await p.isVisible("#prefs"),false);
  assert.equal(await p.inputValue("#draft"),"");
  assert.equal(await p.textContent("#messages"),"");
  assert.equal(await p.isVisible("#detail"),false);
  assert.deepEqual(posts,[]);
});

test("Older private history preserves the draft and resets the cursor for another member",async t=>{
  const {p,open,handlers,posts}=await portal(t,{width:390});
  handlers.messages=(member,before)=>({member,before:before?null:42,
    reports:[{title:"Fresh report for "+member,created_at:now}],
    items:[{member_id:member,body:(before?"Before "+before:"Latest")+" from "+member,created_at:now}]});
  await open();
  await p.locator('[data-member="eng"]').first().click();
  await p.waitForSelector("#messages article");
  await p.fill("#draft","Question");
  await p.click("#older");
  await p.waitForSelector("#messages :text('Before 42 from eng')");
  await p.clock.fastForward(3600);
  await p.click("#profile-toggle");
  await p.waitForSelector("#recent :text('Fresh report for eng')");
  assert.equal(await p.inputValue("#draft"),"Question");
  await p.click("#latest");
  await p.waitForSelector("#messages :text('Latest from eng')");
  await p.fill("#draft","");
  await p.click("#older");
  await p.waitForSelector("#latest");
  await p.click("#reports button");
  await p.waitForSelector("#messages :text('Latest from dev-1')");
  assert.deepEqual(posts,[]);
});

test("A late send receipt preserves newer draft text and sends only to the selected person",async t=>{
  const {p,open,handlers,posts}=await portal(t);
  const receipt=Promise.withResolvers();
  handlers.message=()=>receipt.promise;
  await open();
  await p.click("#branches button");
  await p.waitForSelector("#messages article");
  assert.match(await p.textContent("#messages"),/Private note for eng/);
  await p.fill("#draft","First note");
  await p.click("#post");
  await p.fill("#draft","Next note");
  receipt.resolve({ok:true});
  await p.waitForSelector("#receipt:not(:empty)");
  assert.equal(await p.inputValue("#draft"),"Next note");
  assert.equal(posts.length,1);
  assert.match(posts[0].body.request_id,/^[a-f0-9-]{36}$/);
  assert.deepEqual(posts[0],{op:"message",body:{member_id:"eng",body:"First note",version:7,request_id:posts[0].body.request_id}});
});

test("A delayed failure stays with the original conversation after changing members",async t=>{
  const {p,open,handlers,posts}=await portal(t);
  const receipt=Promise.withResolvers();
  handlers.message=()=>receipt.promise;
  await open();
  await p.click("#branches button");
  await p.waitForSelector("#messages article");
  await p.fill("#draft","Question for Sam");
  await p.click("#post");
  await p.fill("#draft","");
  await p.click("#profile-toggle");
  await p.click("#reports button");
  await p.waitForSelector("#messages :text('Private note for dev-1')");
  await p.fill("#draft","Question for Alex");
  receipt.resolve({status:409,error:"Refresh and try again."});
  await p.waitForSelector("#post:enabled");
  assert.equal(await p.textContent("#receipt"),"");
  assert.equal(await p.inputValue("#draft"),"Question for Alex");
  assert.equal(posts.length,1);
  assert.equal(posts[0].body.member_id,"eng");
  await p.fill("#draft","");
  await p.click("#close");
  assert.match(await p.textContent("#alert"),/message to Sam/);
});

test("Lost message confirmation keeps the draft, never retries automatically and reuses the same receipt when retried",async t=>{
  const {p,open,handlers,posts}=await portal(t);
  handlers.message=()=>"drop";
  await open();
  await p.click("#root button");
  await p.waitForSelector("#messages article");
  await p.fill("#draft","A status update");
  await p.click("#post");
  await p.waitForSelector("#receipt:not(:empty)");
  assert.equal(await p.inputValue("#draft"),"A status update");
  await p.clock.fastForward(4000);
  assert.equal(posts.length,1);
  handlers.message=()=>({ok:true});
  await p.click("#post");
  await p.waitForFunction(()=>document.querySelector("#draft").value==="");
  assert.deepEqual(posts,[posts[0],posts[0]]);
});

async function engineering(t,options={}){
  const client=await routed(t,options);
  const {user,config,handlers}=client;
  user.engineering_enabled=true;
  config.enabled=config.authorized=true;config.budget=20;
  const repo={name:"demo/docs",base:"a".repeat(40),registration:"pin-id"};
  const job={id:12,case_id:4,revision:3,repo:repo.name,base:repo.base,registration:repo.registration,head:"b".repeat(40),
    status:"ready",current:true,title:"Format the amount",engineer:"Sam",detail:"Ready for review.",calls:2,sandbox_starts:5,
    cancellable:false,reviewable:true,reassignable:false};
  const extra={description:"Original issue",summary:"Keep all places",patch:"- before\n+ <b>after</b>\n",review_note:"",
    receipt:{id:23,head:job.head,base:job.base,phase:"tested",current:true,patch_review:"pending",
      reproduction:"passed",build:"passed",repeat:"passed",focused:"passed",full:"passed"}};
  const data={repositories:[repo],version:7,model:"test-model",key_revision:3,enabled:true,online:true,
    remaining:18,max_calls:5,ready:true,reason:"",jobs:[job],before:null};
  const requests=[];
  handlers.engineering=(_,before,id)=>{
    requests.push({before,id});
    if(id)return {...data,jobs:[{...job,...extra}]};
    return data;
  };
  handlers.assignment=()=>({ok:true,case_id:4,job_id:12,revision:3,version:7});
  return {...client,repo,job,extra,data,requests};
}

test("Viewer cannot open the engineering tab or trigger any engineering request",async t=>{
  const {p,open,requests,posts}=await engineering(t,{role:"viewer",width:320});
  await open("/#engineering");
  assert.equal(await p.isVisible("#team"),true);
  assert.equal(await p.isVisible("#engineering-tab"),false);
  assert.equal(await p.isVisible("#engineering"),false);
  assert.deepEqual([...requests,...posts],[]);
});

test("Review opens with work first and keeps repository instructions optional on mobile",async t=>{
  const {p,open,user,data}=await engineering(t,{width:390});
  await open("/#engineering");
  const job=await p.waitForSelector("#job-list button");
  assert.match(await job.textContent(),/Ready for review/);
  assert.ok((await job.boundingBox()).y<(await p.locator("#issue").boundingBox()).y);
  user.engineering_enabled=false;
  Object.assign(data,{jobs:[],repositories:[],ready:false});
  await p.clock.fastForward(5500);
  await p.waitForSelector("#review-empty:visible");
  assert.equal(await p.isVisible("#setup code"),false);
  await p.click("#setup summary");
  assert.equal(await p.isVisible("#setup code"),true);
});

test("Unconfigured owners get setup steps. A previously queued job can be cancelled without a new grant",async t=>{
  const {p,open,user,data,job,extra,posts}=await engineering(t);
  user.engineering_enabled=false;user.fresh_until=now-10;
  Object.assign(data,{ready:false,repositories:[],reason:"No approved repositories."});
  Object.assign(job,{status:"queued",current:false,cancellable:true,reviewable:false,historical:true,
    title:"Repository registration changed",detail:"Restore the approved commit in CLOUD_REPOSITORIES and restart the worker.",
    repo:"",head:"",registration:"",base:"",engineer:"",calls:1,sandbox_starts:1});
  for(const field of Object.keys(extra))delete extra[field];
  await open("/#engineering");
  assert.match(await p.textContent("#setup"),/CLOUD_REPOSITORIES.*OIDC/s);
  assert.equal(await p.isVisible("#assignment"),false);
  assert.equal(await p.textContent("#job-list strong"),"#12 · Repository registration changed");
  assert.equal(await p.textContent("#job-list small"),"queued");
  await p.click("#job-list button");
  await p.waitForSelector("#cancel-job:enabled");
  assert.match(await p.textContent("#job-content"),/Restore the approved commit/);
  assert.match(await p.textContent("#job-content"),/1 API call · 1 sandbox attempt/);
  assert.doesNotMatch(await p.textContent("#job-content"),/Base |Patch|undefined/);
  p.once("dialog",d=>d.dismiss());
  await p.click("#cancel-job");
  assert.deepEqual(posts,[]);
  p.once("dialog",d=>d.accept());
  await p.click("#cancel-job");
  await p.waitForSelector("#alert");
  assert.deepEqual(posts,[{op:"assignment",body:{request_id:posts[0].body.request_id,version:7,
    action:"cancel_coding",case_id:4,revision:3,job_id:12}}]);
});

test("The owner approves the selected pin, source sharing, API calls and paid Sandbox once per issue",async t=>{
  const {p,open,repo,requests,posts}=await engineering(t,{width:320});
  await open();
  assert.deepEqual(requests,[]);
  await p.click("#engineering-tab");
  await p.selectOption("#repository",repo.registration);
  assert.match(await p.textContent("#pin"),new RegExp(repo.base));
  assert.match(await p.textContent("#cost"),/5 calls.*10.*Vercel/i);
  assert.match(await p.textContent("#assignment"),/OpenAI.*Vercel Sandbox/i);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await p.fill("#issue","Broken format");
  await p.check("#share");
  await p.press("#share","Enter");
  await p.fill("#issue","Preserve zeros");
  assert.equal(await p.isChecked("#share"),false);
  await p.click("#assign");
  assert.deepEqual(posts,[]);
  await p.check("#share");
  const poll=p.waitForResponse(r=>r.url().endsWith("op=engineering"));
  await p.clock.fastForward(5100);await (await poll).finished();
  assert.equal(await p.isChecked("#share"),true);
  await p.click("#assign");
  await p.waitForSelector("#alert");
  assert.match(posts[0].body.request_id,/^[a-f0-9-]{36}$/);
  assert.deepEqual(posts,[{op:"assignment",body:{request_id:posts[0].body.request_id,version:7,action:"code_issue",
    repo:repo.name,base:repo.base,registration:repo.registration,model:"test-model",key_revision:3,
    description:"Preserve zeros",approved:true,confirm_source:true,confirm_sandbox:true,background:true}}]);
  assert.equal(await p.isChecked("#share"),false);
  assert.equal(await p.inputValue("#issue"),"");
  assert.ok(requests.every(r=>r.id===null));
});

test("A rotated key, replaced repository pin or unavailable worker invalidates the pending approval",async t=>{
  const {p,open,data,repo,posts}=await engineering(t);
  await open("/#engineering");
  await p.selectOption("#repository",repo.registration);
  await p.fill("#issue","Preserve this draft");
  await p.check("#share");
  data.key_revision++;
  await p.clock.fastForward(5100);
  await p.waitForSelector("#share:not(:checked)");
  await p.check("#share");
  repo.base="c".repeat(40);repo.registration="next-pin";
  await p.clock.fastForward(5100);
  await p.waitForSelector("#alert");
  assert.equal(await p.inputValue("#repository"),"");
  assert.equal(await p.isChecked("#share"),false);
  assert.equal(await p.inputValue("#issue"),"Preserve this draft");
  await p.selectOption("#repository","next-pin");
  data.online=data.ready=false;data.reason="Wait for the worker.";
  await p.clock.fastForward(5100);
  await p.waitForSelector("#engineering-status:has-text('Wait for the worker')");
  assert.equal(await p.isDisabled("#assign"),true);
  assert.deepEqual(posts,[]);
});

for(const enabled of [true,false])test("Previous Studio patch can close without approval, engineering="+enabled,async t=>{
  const {p,open,job,extra,posts,user}=await engineering(t,{width:390});
  user.engineering_enabled=enabled;
  Object.assign(job,{current:false,historical:true,dismissible:true,reviewable:false});
  extra.receipt.current=false;
  await open("/#engineering");
  assert.match(await p.textContent("#job-list small"),/ready · previous deployment/);
  await p.click("#job-list button");
  await p.waitForSelector("#dismiss-job:enabled");
  assert.equal(await p.textContent("#job pre"),extra.patch);
  assert.equal(await p.locator("#accept,#revise").count(),0);
  p.once("dialog",d=>d.accept());
  await p.click("#dismiss-job");
  await p.waitForSelector("#alert:has-text('Closed without approval')");
  assert.deepEqual(posts,[{op:"assignment",body:{request_id:posts[0].body.request_id,version:7,
    action:"close_improvement",case_id:4,revision:3,job_id:12,head:job.head,approved:true}}]);
});

test("Patch and checks load only when opened. Download matches exact source and acceptance binds the reviewed head",async t=>{
  const {p,open,job,extra,requests,posts}=await engineering(t,{width:390});
  extra.drafts=[{channel:"X",text:"A private draft <b>for review</b>."}];
  await open("/#engineering");
  assert.deepEqual(requests,[{before:null,id:null}]);
  assert.equal(await p.locator("#job pre").count(),0);
  await p.click("#job-list button");
  await p.waitForSelector("#accept:enabled");
  assert.deepEqual(requests.at(-1),{before:null,id:"12"});
  assert.equal(await p.textContent("#job pre"),extra.patch);
  assert.equal(await p.locator("#job pre b").count(),0);
  assert.match(await p.textContent("#job-content"),/Engineering drafts · private/);
  assert.match(await p.textContent("#job-content"),/A private draft <b>for review/);
  assert.equal(await p.locator("#job-content b").count(),0);
  assert.match(await p.textContent("#job-content"),/Sam · 2 API calls · 5 sandbox attempts/);
  assert.match(await p.textContent("#job-content"),/reproduction.*passed.*full.*passed/s);
  const download=p.waitForEvent("download");
  await p.click("#download");
  const file=await download;
  assert.equal(await require("node:fs/promises").readFile(await file.path(),"utf8"),extra.patch);
  assert.deepEqual(posts,[]);
  await p.fill("#review-note","Reviewed tests");
  p.once("dialog",d=>d.accept());
  await p.click("#accept");
  await p.waitForSelector("#alert");
  assert.deepEqual(posts,[{op:"assignment",body:{request_id:posts[0].body.request_id,version:7,action:"review_code",
    case_id:4,revision:3,job_id:12,head:job.head,decision:"accept",approved:true,note:"Reviewed tests"}}]);
});

test("Revision requests require a note and a separate explicit assignment to run again",async t=>{
  const {p,open,job,handlers,posts}=await engineering(t);
  handlers.assignment=body=>{
    if(body.action==="review_code")Object.assign(job,{status:"revision_requested",reviewable:false,reassignable:true,revision:4});
    return {job_id:12};
  };
  await open("/#engineering");
  await p.click("#job-list button");
  await p.click("#revise");
  assert.deepEqual(posts,[]);
  await p.fill("#review-note","Keep the examples.");
  p.once("dialog",d=>d.accept());
  await p.click("#revise");
  await p.waitForSelector("#job-list :has-text('revision requested')");
  assert.equal(posts[0].body.decision,"revise");
  await p.click("#job-list button");
  await p.click("#reassign");
  assert.equal(await p.isChecked("#share"),false);
  assert.equal(await p.isDisabled("#repository"),true);
  assert.equal(posts.length,1);
  await p.click("#reset-issue");
  assert.equal(await p.isDisabled("#repository"),false);
  await p.click("#job-list button");
  await p.click("#reassign");
  await p.check("#share");
  await p.click("#assign");
  await p.waitForSelector("#assignment-title:has-text('Assign an issue')");
  assert.equal(posts.length,2);
  assert.deepEqual(posts[1].body,{request_id:posts[1].body.request_id,version:7,action:"code_issue",
    case_id:4,revision:4,previous_job_id:12,repo:job.repo,base:job.base,registration:job.registration,
    model:"test-model",key_revision:3,description:"",approved:true,confirm_source:true,confirm_sandbox:true,background:true});
});

test("A new head on refresh disarms the open review and keeps its note. An old receipt cannot approve the new head",async t=>{
  const {p,open,job,posts}=await engineering(t);
  await open("/#engineering");
  await p.click("#job-list button");
  await p.fill("#review-note","Please keep");
  job.head="9".repeat(40);
  await p.clock.fastForward(5100);
  await p.waitForSelector("#accept:disabled");
  assert.match(await p.textContent("#job-alert"),/changed/i);
  assert.equal(await p.inputValue("#review-note"),"Please keep");
  await p.click("#close-job");
  await p.click("#job-list button");
  await p.waitForSelector("#download");
  assert.equal(await p.isVisible("#accept"),false);
  assert.deepEqual(posts,[]);
});

test("A reviewed receipt does not offer a second decision even if the card still says ready",async t=>{
  const {p,open,extra,posts}=await engineering(t);
  extra.receipt.patch_review="approved";
  await open("/#engineering");
  await p.click("#job-list button");
  await p.waitForSelector("#download");
  assert.equal(await p.isVisible("#accept"),false);
  assert.equal(await p.isVisible("#revise"),false);
  assert.deepEqual(posts,[]);
});

test("A late job detail cannot overwrite a different patch or its review",async t=>{
  const {p,open,data,job,extra,handlers,posts}=await engineering(t);
  const slow=Promise.withResolvers();
  const second={...job,id:18,case_id:9,title:"Other job"};
  data.jobs.push(second);
  handlers.engineering=(_,before,id)=>id==="12"?slow.promise:
    id==="18"?{...data,jobs:[{...second,...extra,patch:"second patch"}]}:data;
  await open("/#engineering");
  const response=p.waitForResponse(r=>r.url().includes("&job=12"));
  await p.locator("#job-list button").first().click();
  await p.click("#close-job");
  await p.locator("#job-list button").last().click();
  await p.fill("#review-note","Review for the other job");
  slow.resolve({...data,jobs:[{...job,...extra}]});
  await (await response).finished();
  await p.clock.fastForward(100);
  assert.match(await p.textContent("#job-title"),/Other job/);
  assert.equal(await p.textContent("#job pre"),"second patch");
  assert.equal(await p.inputValue("#review-note"),"Review for the other job");
  assert.deepEqual(posts,[]);
});

test("Paging the list never preloads patches and retains an unsent issue",async t=>{
  const {p,open,data,job,repo,handlers,requests,posts}=await engineering(t);
  data.before=12;
  const read=handlers.engineering;
  handlers.engineering=(_,before,id)=>{
    const result=read(_,before,id);
    return before?{...result,jobs:[{...job,id:8}],before:null}:result;
  };
  await open("/#engineering");
  await p.selectOption("#repository",repo.registration);
  await p.fill("#issue","Keep me");
  await p.click("#older-jobs");
  await p.waitForSelector("#job-list :has-text('#8')");
  await p.click("#latest-jobs");
  await p.waitForSelector("#job-list :has-text('#12')");
  assert.deepEqual(requests.map(r=>r.before),[null,"12",null]);
  assert.ok(requests.every(r=>!r.id));
  assert.equal(await p.inputValue("#issue"),"Keep me");
  assert.deepEqual(posts,[]);
});

test("Lost assignment confirmation preserves the issue and exact retry ID without automatic resubmission",async t=>{
  const {p,open,handlers,repo,posts}=await engineering(t);
  handlers.assignment=()=>"drop";
  await open("/#engineering");
  await p.selectOption("#repository",repo.registration);
  await p.fill("#issue","Preserve this request");
  await p.check("#share");
  await p.click("#assign");
  await p.waitForSelector("#alert");
  await p.waitForSelector("#assign:enabled");
  assert.equal(await p.inputValue("#issue"),"Preserve this request");
  assert.equal(posts.length,1);
  handlers.assignment=()=>({job_id:14});
  await p.click("#assign");
  await p.waitForSelector("#alert:has-text('#14')");
  assert.deepEqual(posts,[posts[0],posts[0]]);
});

async function resourcesPage(t,options={}){
  const scope=await portal(t,options);
  const {handlers,p,open,reads}=scope;
  const info={revision:0,configured:false}, token="sr_"+"w".repeat(43), code="cloudTest-"+"K".repeat(20);
  const inventory={servers:{sequencer:{...info},explorer:{...info},faucet:{...info}},
    providers:{clore:{...info},runpod:{...info},agentmail:{...info},botsinbox:{...info}}};
  handlers.resources=()=>inventory;
  handlers.resource=({slot,revision,action,value})=>{
    const row=inventory.servers[slot]||inventory.providers[slot];
    if(revision!==row.revision)return {status:409,error:"Refresh before trying again."};
    if(action==="check")return {...inventory,check:{status:"ok",count:3,more:false}};
    if(action==="reveal")return {...inventory,value:code};
    if(action==="save")assert.equal(value,code);
    row.configured=action==="save"||action==="pair";
    row.hint=row.configured?"••••KKKK":"";
    row.revision++;
    return action==="pair"?{...inventory,token}:inventory;
  };
  await open("/#settings");
  assert.ok(!reads.includes("resources"));
  await p.click("#resources summary");await p.waitForSelector("#resource-body");
  return {...scope,inventory,token,code};
}

test("Compute receipts preserve complete numeric output and label reuse without another run",async t=>{
  const {p,inventory,posts}=await resourcesPage(t,{width:320});
  const output="["+Array(64).fill("1.2345678901234567e-12").join(",")+"]";
  const item={device:"cpu",state:"completed",execution_id:1,finished:now-3600,seed:0,
    purpose:"Compare two batches",output,artifact_sha256:"a".repeat(64)};
  inventory.compute={jobs:[{...item,id:2,reused:true},{...item,id:1}]};
  await p.click("#resource-refresh");
  await p.click("#compute-receipts>summary");
  await p.click('#compute-results [data-job="2"]>summary');
  assert.match(await p.textContent('#compute-results [data-job="2"]>summary'),/reused #1/);
  assert.equal(await p.textContent('#compute-results [data-job="2"]>code'),output);
  assert.match(await p.textContent('#compute-results [data-job="2"]>p'),/Seed 0/);
  await p.click('#compute-results [data-job="2"] details summary');
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(posts,[]);
  await p.click('[data-view="team"]');
  await p.waitForSelector("#team");
  assert.equal(await p.textContent("#compute-results"),"");
});

test("Compute details distinguish a near miss and retain large input integers",async t=>{
  const {p,inventory,posts}=await resourcesPage(t,{width:320});
  const item={device:"cpu",state:"completed",finished:now-1,artifact_sha256:"b".repeat(64)};
  inventory.compute={jobs:[
    {...item,id:2,purpose:"Compare",benchmark:"lookup-v1",inputs:[2],target:2,value:1.999999,outcome:"negative"},
    {...item,id:1,purpose:"Numbers",inputs:["9007199254740993","-9007199254740993",0.125]}]};
  await p.click("#resource-refresh");
  await p.click("#compute-receipts>summary");
  await p.click('#compute-results [data-job="2"]>summary');
  assert.match(await p.textContent('#compute-results [data-job="2"]'),/negative · 1\.999999× speedup · target 2×/);
  await p.click('#compute-results [data-job="1"]>summary');
  await p.click('#compute-results [data-job="1"] details summary');
  const details=await p.textContent('#compute-results [data-job="1"] details code');
  assert.deepEqual(JSON.parse(details).inputs,inventory.compute.jobs[1].inputs);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(posts,[]);
});

test("Pairing is scoped, shows once, expires and displays only current capacity",async t=>{
  const {p,inventory,posts,token}=await resourcesPage(t,{width:360});
  await p.selectOption("#server","faucet");
  await p.click("#pair");await p.waitForSelector("#pairing");
  assert.equal(await p.textContent("#enrollment"),token);
  assert.match(await p.textContent("#reporter"),/--slot faucet --origin https:\/\/studio.example.invalid/);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.deepEqual(posts,[{op:"resource",body:{action:"pair",slot:"faucet",revision:0}}]);
  await p.clock.fastForward(61000);
  assert.equal(await p.textContent("#enrollment"),"");
  Object.assign(inventory.servers.faucet,{last_seen:now,online:true,
    metrics:{cores:4,disk_free_mib:49152,ram_available_mib:6970,load100:11}});
  await p.click("#resource-refresh");await p.waitForSelector("#server-state:has-text('48.0 GiB')");
  assert.match(await p.textContent("#server-state"),/4 CPUs/);
  await p.selectOption("#server","explorer");
  assert.equal(await p.isVisible("#revoke"),false);
  await p.selectOption("#server","faucet");
  p.once("dialog",dialog=>dialog.accept());
  await p.click("#revoke");await p.waitForSelector("#server-state:has-text('Unpaired')");
  assert.equal(posts[1].body.revision,1);
});

test("Compute provider changes keep typed keys scoped, mask after saving and clear on navigation",async t=>{
  const {p,posts,code}=await resourcesPage(t);
  await p.selectOption("#provider","clore");
  await p.fill("#compute-key",code);
  assert.ok(await p.isDisabled("#provider"));
  await p.click("#compute-save");await p.waitForSelector("#compute-show");
  assert.equal(await p.inputValue("#compute-key"),"");
  assert.equal(await p.textContent("#compute-secret"),"");
  await p.click("#compute-check");await p.waitForSelector("#resource-status:has-text('3 orders')");
  await p.click("#compute-show");await p.waitForSelector("#compute-secret");
  assert.equal(await p.textContent("#compute-secret"),code);
  await p.clock.fastForward(16000);
  assert.equal(await p.textContent("#compute-secret"),"");
  await p.click("#compute-show");await p.waitForSelector("#compute-secret");
  await p.click('[data-view="team"]');await p.waitForSelector("#team");
  assert.equal(await p.textContent("#compute-secret"),"");
  assert.deepEqual(posts.map(r=>r.body.slot),["clore","clore","clore","clore"]);
  assert.deepEqual(posts.map(r=>r.body.revision),[0,1,1,1]);
});

test("Lost pairing confirmations do not retry. Late reveals never reach a different view",async t=>{
  const {p,posts,handlers,inventory,code}=await resourcesPage(t);
  handlers.resource=()=>"drop";
  await p.click("#pair");await p.waitForSelector("#resource-status:has-text('Refresh')");
  assert.equal(posts.length,1);
  inventory.providers.runpod.configured=true;
  await p.click("#resource-refresh");await p.waitForSelector("#compute-show");
  let release;
  const started=new Promise(resolve=>{handlers.resource=()=>new Promise(r=>{release=r;resolve();});});
  await p.click("#compute-show");await started;
  const ack=p.waitForResponse(r=>r.url().endsWith("op=resource"));
  await p.click('[data-view="activity"]');await p.waitForSelector("#activity");
  release({...inventory,value:code});await ack;
  await p.click('[data-view="settings"]');await p.waitForSelector("#settings");
  assert.equal(posts.length,2);
  assert.equal(await p.textContent("#compute-secret"),"");
  assert.equal(await p.isVisible("#resource-body"),false);
});


test("Work gives an initiative and a private follow-up without sending on click",async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width:390});
  user.briefing=true;
  handlers.briefing=()=>({items:[{id:17,category:"Project",lead_id:"eng",title:"Shorten wallet setup",status:"active",updated_at:now}],
    threads:[{thread:"pair:dev-1:eng",preview:"First run",created_at:now}],retired:[]});
  handlers.conversation=thread=>({thread,group:{},items:[{member_id:"dev-1",body:"First run",created_at:now}]});
  await open("/#activity");
  await p.waitForSelector("#initiatives:has-text('Shorten wallet setup')");
  assert.equal(await p.isVisible("#shared-activity"),false);
  await p.getByText("Ask Aster",{exact:true}).click();
  assert.equal(await p.textContent("#person"),"Aster");
  assert.match(await p.inputValue("#draft"),/project #17/);
  assert.equal(posts.length,0);
  await p.fill("#draft","");await p.click("#close");
  await p.click("#conversations button");
  await p.waitForSelector("#messages:has-text('First run')");
  assert.match(await p.textContent("#messages"),/Alex Reed/);
  assert.equal(await p.isVisible("#send"),false);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
});

for(const width of [320,1180])test("Paused chat replies show who needs review without another send at "+width,async t=>{
  const {p,user,open,handlers,posts,config}=await portal(t,{width});
  config.enabled=config.authorized=user.briefing=true;
  let pauses=["coordinator"];
  handlers.messages=member=>({member,items:[],reply_holds:pauses.filter(id=>id===member)});
  handlers.briefing=()=>({items:[],threads:[{thread:"group:4",title:"Launch",preview:"Notes",created_at:now}],retired:[]});
  handlers.conversation=thread=>({thread,group:{id:4,revision:1,members:["eng","coordinator"],
    status:{waiting:["coordinator","eng"],reason:"",can_archive:false}},
    items:[],reply_holds:pauses});
  handlers["group-message"]=()=>({event_id:5,responders:["eng","coordinator"]});
  await open();await p.click("#ask-aster");
  await p.waitForSelector("#reply-hold:has-text('Aster')");
  assert.match(await p.innerText("#reply-hold"),/paused.*Settings.*Remote work/);
  await p.fill("#draft","Keep this question");
  pauses=[];await p.clock.fastForward(4000);
  await p.waitForSelector("#reply-hold",{state:"hidden"});
  assert.equal(await p.inputValue("#draft"),"Keep this question");
  assert.equal(posts.length,0);
  await p.fill("#draft","");await p.click("#close");await p.click("#team-threads");
  await p.click("#conversations button");
  await p.fill("#draft","@Sam @Aster What is ready?");
  pauses=["coordinator"];await p.click("#post");
  await p.waitForSelector("#reply-hold:has-text('Aster')");
  await p.waitForFunction(()=>document.querySelector("#receipt").textContent==="Waiting for Sam.");
  assert.equal(await p.textContent("#group-status"),"Waiting for Sam.");
  assert.equal(await p.evaluate(()=>document.querySelector("#chat").scrollWidth<=document.querySelector("#chat").clientWidth),true);
  pauses=["coordinator","eng"];await p.clock.fastForward(4000);
  await p.waitForSelector("#reply-hold:has-text('Sam')");
  assert.equal(await p.innerText("#receipt"),"");
  assert.equal(await p.textContent("#group-status"),"");
  await p.click("#close");await p.click('[data-view="team"]');
  await p.click('[data-member="dev-1"]');await p.waitForSelector("#detail[open]");
  assert.equal(await p.isVisible("#reply-hold"),false);
  assert.deepEqual(posts.map(r=>r.op),["group-message"]);
});

test("Changed group members cannot receive an older draft without a new confirmation",async t=>{
  const {p,user,open,handlers,posts}=await portal(t);
  user.briefing=true;
  let revision=2;
  handlers.briefing=()=>({items:[],threads:[{thread:"group:4",title:"Launch",preview:"Notes",created_at:now}],retired:[]});
  handlers.conversation=thread=>({thread,group:{id:4,revision,members:revision===2?["eng"]:["eng","dev-1"]},items:[]});
  handlers["group-message"]=()=>({id:6});
  await open("/#activity");await p.click("#conversations button");await p.fill("#draft","Proposal");
  revision=3;
  await p.clock.fastForward(4000);
  await p.waitForSelector("#audience");
  assert.equal(await p.isDisabled("#post"),true);
  await p.press("#draft","Enter");assert.equal(posts.length,0);
  p.once("dialog",dialog=>dialog.accept());await p.click("#audience");await p.click("#post");
  await p.waitForSelector("#receipt:has-text('Saved')");
  assert.deepEqual(posts,[{op:"group-message",body:{group_id:4,revision:3,body:"Proposal",version:7,request_id:posts[0].body.request_id}}]);
});

test("Clore rental delegation is separate from saving keys and can be revoked",async t=>{
  const {p,posts,handlers,inventory}=await resourcesPage(t,{width:390});
  inventory.compute={enabled:false,revision:1,leases:[],issue:""};
  inventory.providers.clore={configured:true,revision:3,hint:"••••test"};
  handlers.compute=payload=>({...inventory.compute,enabled:payload.action==="allow",revision:payload.revision+1,
    currency:"usd",budget:payload.budget});
  await p.click("#resource-refresh");await p.selectOption("#provider","clore");
  await p.waitForSelector("#rent-start");assert.ok(await p.isDisabled("#rent-start"));
  await p.check("#rent-ok");await p.fill("#compute-budget","5");
  assert.ok(await p.isDisabled("#rent-start"));
  await p.check("#rent-ok");await p.click("#rent-start");await p.waitForSelector("#rent-off");
  assert.deepEqual(posts[0],{op:"compute",body:{action:"allow",revision:1,key_revision:3,confirm_spend:true,currency:"usd",budget:"5"}});
  await p.click("#rent-off");await p.waitForSelector("#rent-start");
  assert.deepEqual(posts[1],{op:"compute",body:{action:"disable",revision:2}});
});


test("Managed work needs one explicit allowance decision with the current provider key",async t=>{
  const {p,config,handlers,posts,open}=await portal(t,{width:360});
  config.sessions={revision:0,daily:0,active:0,reserved:0};
  config.usage={inputs:1000,outputs:300,measured:960,cached:480,unknown:0};
  handlers.sessions=body=>{
    config.sessions={...config.sessions,daily:body.daily,revision:body.revision+1};
    return config.sessions;
  };
  await open("/#settings");await p.click("#managed summary");
  assert.match(await p.textContent("#measured-usage"),/480 cached.*50%/);
  assert.match(await p.textContent("#managed-status"),/Chat and voice memory work without/);
  assert.equal(await p.locator("#managed-form [type=checkbox]").count(),0);
  await p.fill("#managed-budget","5.75");
  await p.keyboard.press("Enter");
  p.once("dialog",dialog=>dialog.dismiss());
  await p.click("#managed-enable");
  assert.equal(posts.length,0);
  config.key.revision=4;
  await p.clock.fastForward(6000);
  await p.waitForFunction(()=>document.querySelector("#managed-enable").textContent.includes("$5.75"));
  let prompt;
  p.once("dialog",dialog=>{prompt=dialog.message();return dialog.accept();});
  await p.click("#managed-enable");await p.waitForSelector("#managed-disable");
  assert.match(prompt,/\$5\.75 per rolling 24 hours/);
  assert.deepEqual(posts[0],{op:"sessions",body:{model:config.model,key_revision:4,revision:0,
    daily:575,confirm_spend:true}});
  await p.click("#managed-disable");
  await p.waitForSelector("#managed-enable");
  assert.deepEqual(posts[1],{op:"sessions",body:{daily:0,revision:1}});
  assert.equal(posts.length,2);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
});

test("Completed task headlines distinguish review outcomes from execution",async t=>{
  const {p,user,handlers,open}=await portal(t,{width:390});
  user.briefing=true;
  handlers.briefing=()=>({threads:[],retired:[],items:["pending","pending","met","uncertain","unscored"].map((status,i)=>({
    id:i+1,title:"Review task "+i,category:"Task",lead_id:"dev-1",status:"completed",updated_at:now,
    quality:{status},assessment:{status:i===1?"needs_revision":"pass"}
  }))});
  await open("/#activity");
  await p.waitForSelector("#initiatives summary");
  assert.deepEqual(await p.locator("#initiatives .initiative > small:first-child").allTextContents(),
    ["Review pending","Check found gaps","Verified","Inconclusive","Unscored"]);
});

test("Member outcomes remain open on refresh, private details never enter a prefilled chat",async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width:390});
  user.briefing=true;
  let title="Design review";
  handlers.briefing=()=>({items:[{id:1,title,lead_id:"dev-1",category:"Task",answer:"Review data",
    session:"sess_test",turn_count:3,helper_count:2,spent:null,status:"completed",updated_at:now}],threads:[],retired:[]});
  await open("/#activity");
  await p.waitForSelector("#initiatives summary");
  assert.equal(await p.isVisible("#initiatives .answer"),false);
  await p.click("#initiatives summary");
  assert.match(await p.textContent("#initiatives details"),/2 helpers.*Cost unconfirmed/);
  title="Review complete";
  await p.clock.fastForward(5500);
  await p.waitForSelector("#initiatives:has-text('Review complete')");
  assert.equal(await p.isVisible("#initiatives .answer"),true);
  await p.click("#initiatives button:has-text('Ask lead')");
  assert.match(await p.inputValue("#draft"),/task #1/);
  assert.doesNotMatch(await p.inputValue("#draft"),/sess_test|Review data/);
  assert.equal(posts.length,0);
});


for(const width of [320,1180])test("Meet controls keep Leave apart from Join after a privacy request at "+width,async t=>{
  const {p,user,handlers,posts,open}=await portal(t,{width});
  user.voice=true;
  let meet={reference:"initial",state:"ready",actions:["leave","join"]};
  handlers.messages=member=>({member,items:[],meet});
  handlers.voice=()=>({meet:meet={reference:"held",state:"staying out",actions:["join"]}});
  await open();
  await p.click('[data-member="coordinator"]');
  await p.waitForSelector("#meet-leave");
  const {x,y,width:w,height:h}=await p.locator("#meet-leave").boundingBox();
  await p.mouse.click(x+w/2,y+h/2);
  await p.waitForSelector('#meet-return:text-is("Join")');
  assert.equal(await p.evaluate(([x,y])=>document.elementFromPoint(x,y)?.id,[x+w/2,y+h/2])==="meet-return",false);
  await p.mouse.click(x+w/2,y+h/2);
  assert.deepEqual(posts.map(x=>x.body.intent),["leave"]);
});
for(const width of [320,1180])test("Meet controls are scoped to the member, preserve drafts and never retry at "+width,async t=>{
  const {p,user,handlers,posts,open}=await portal(t,{width});
  user.voice=true;
  let meet={reference:"original",state:"connected",actions:["leave","rejoin"]};
  handlers.messages=member=>({member,items:[],meet:member==="coordinator"?meet:null});
  handlers.voice=body=>{
    assert.equal(body.action,"meet");assert.equal(body.member,"coordinator");
    assert.equal(body.reference,meet.reference);
    if(body.intent==="leave"){
      meet={reference:"private",state:"staying out",actions:["join"]};
      return "drop";
    }
    if(body.intent==="join")return {meet:meet={reference:"new",state:"connected",actions:["leave","rejoin"]}};
    return {meet:meet={reference:"reconnecting",state:"return",actions:["leave"]}};
  };
  await open();
  await p.click('[data-member="coordinator"]');
  await p.waitForSelector("#meet-leave");
  assert.ok(await p.isDisabled("#call"));
  assert.equal(await p.innerText("#meet-return"),"Rejoin");
  assert.equal(await p.evaluate(()=>document.querySelector("#meet-bar").scrollWidth<=document.querySelector("#meet-bar").clientWidth),true);
  await p.fill("#draft","Keep this draft");
  await p.click("#meet-leave");
  await p.waitForSelector('#meet-return:text-is("Join")');
  assert.ok(await p.isHidden("#meet-leave"));
  assert.ok(await p.isEnabled("#call"));
  assert.equal(posts.length,1);
  await p.click("#meet-return");
  await p.waitForSelector('#meet-return:text-is("Rejoin")');
  await p.click("#meet-return");
  await p.waitForSelector('#meet-status:text("rejoining")');
  assert.ok(await p.isHidden("#meet-return"));
  assert.equal(await p.inputValue("#draft"),"Keep this draft");
  assert.deepEqual(posts.map(x=>x.body.intent),["leave","join","rejoin"]);
  await p.fill("#draft","");
  await p.click("#close");
  await p.click('[data-member="eng"]');
  await p.waitForSelector("#draft");
  assert.ok(await p.isHidden("#meet-bar"));
});

async function liveCall(t,width=390,pending=false){
  const fixture=await portal(t,{width});
  const {p,handlers,user,open}=fixture;
  user.voice=true;
  const dialogs=[];
  p.on("dialog",d=>{dialogs.push(d.message());return d.dismiss();});
  t.after(()=>assert.deepEqual(dialogs,[]));
  await p.addInitScript(paused=>{
    window.audioTrace={stops:0,sent:[],peers:0};
    const track={enabled:true,stop(){audioTrace.stops++;}};
    const mic={getTracks:()=>[track],getAudioTracks:()=>[track]};
    Object.defineProperty(navigator,"mediaDevices",{value:{
      getUserMedia:()=>paused?new Promise(resolve=>{window.allowMic=()=>resolve(mic);}):Promise.resolve(mic)
    }});
    const channel={readyState:"open",send(data){audioTrace.sent.push(JSON.parse(data));}};
    window.emitLive=data=>channel.onmessage({data:JSON.stringify(data)});
    window.RTCPeerConnection=class {
      constructor(){audioTrace.peers++;}
      addTrack(){}
      createDataChannel(label){audioTrace.channel=label;return channel;}
      async createOffer(){return {type:"offer",sdp:"v=0\r\nm=audio 9"};}
      async setLocalDescription(d){this.localDescription=d;}
      async setRemoteDescription(d){audioTrace.answer=d;emitLive({type:"session.started"});}
      close(){audioTrace.closed=true;}
    };
  },pending);
  handlers.voice=body=>{
    if(body.action==="start")return {sdp:"v=0\r\nm=audio 88",expires:now+1800};
    if(body.action==="end")return {ended:true};
    const {lines,tools}=JSON.parse(body.payload);
    return {saved:lines.length,events:tools.length?[{type:"response.item.create",item:{call_id:tools[0].call_id}},
      {type:"response.create"}]:[]};
  };
  await open();
  await p.click('[data-member="coordinator"]');
  assert.match(await p.getAttribute("#call","title"),/Paid OpenAI Live.*transcript/);
  assert.equal(await p.evaluate(()=>audioTrace.peers),0);
  await p.click("#call");
  return fixture;
}

for(const width of [320,1180])test("One click starts a call and a chat receipt refreshes the thread without losing a draft at "+width,async t=>{
  const {p,handlers,posts}=await liveCall(t,width);
  await p.waitForSelector("#mute");
  assert.equal(posts.filter(x=>x.op==="voice"&&x.body.action==="start").length,1);
  await p.fill("#draft","Still writing");
  let sends=0;
  handlers.voice=body=>{
    if(body.action!=="update")return {};
    const {tools}=JSON.parse(body.payload);
    if(!tools.length)return {events:[]};
    sends++;
    assert.equal(tools[0].name,"send_studio_message");
    handlers.messages=member=>({member,items:[{id:19,member_id:member,body:"From this call",created_at:now}]});
    return {message_id:19,events:[]};
  };
  await p.evaluate(()=>{
    for(let i=0;i<2;i++)emitLive({type:"response.event",event:{type:"response.output_item.done",
      item:{type:"function_call",call_id:"c_owner",name:"send_studio_message",arguments:'{"body":"From this call"}'}}});
  });
  await p.waitForSelector("#messages :text('From this call')");
  assert.equal(sends,1);
  assert.equal(await p.inputValue("#draft"),"Still writing");
  assert.equal(await p.locator("#hangup").isVisible(),true);
});

for(const width of [390,1240])test("Private calls can cross the five-minute settings check and redial at "+width,async t=>{
  const {p,posts}=await liveCall(t,width);
  await p.waitForSelector("#mute");
  await p.clock.fastForward(305000);
  await p.click("#hangup");
  await p.evaluate(()=>emitLive({type:"session.closed",usage:{seconds:305}}));
  await p.waitForSelector("#call");
  await p.click("#call");
  await p.waitForSelector("#mute");
  const starts=posts.filter(x=>x.op==="voice"&&x.body.action==="start");
  assert.equal(starts.length,2);
  assert.notEqual(starts[0].body.ticket,starts[1].body.ticket);
  assert.ok(starts.every(x=>x.body.confirm===true));
  assert.equal(posts.some(x=>["login","logout"].includes(x.op)),false);
  await p.click("#hangup");
  await p.evaluate(()=>emitLive({type:"session.closed",usage:{seconds:1}}));
});

for(const width of [320,390,1180])test("Voice sources leave the composer usable and redial waits for closure at "+width,async t=>{
  const {p,handlers,posts}=await liveCall(t,width);
  await p.waitForSelector("#mute");
  const voice=handlers.voice;
  let release;
  handlers.voice=data=>data.action==="end"?new Promise(resolve=>{release=()=>resolve({ended:true});}):voice(data);
  await p.fill("#draft","Question for after the call");
  await p.evaluate(()=>{
    const annotations=Array.from({length:24},(_,i)=>({type:"url_citation",url:"https://guide.example/"+i,title:"A".repeat(65)}));
    emitLive({type:"response.event",event:{type:"response.output_item.done",
      item:{type:"message",role:"assistant",content:[{type:"output_text",annotations}]}}});
  });
  assert.equal(await p.locator("#call-sources a").count(),24);
  const hit=()=>p.locator("#post").evaluate(button=>{
    const r=button.getBoundingClientRect();
    return button.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  });
  assert.ok(await hit());
  await p.click("#hangup");
  assert.ok(await hit());
  assert.ok(await p.isDisabled("#call"));
  await p.evaluate(()=>emitLive({type:"session.closed",usage:{seconds:4}}));
  await p.waitForTimeout(80);
  assert.ok(await p.isDisabled("#call"));
  release();
  await p.waitForSelector("#call:enabled");
  assert.deepEqual(posts.filter(x=>x.op==="voice"&&x.body.action!=="update").map(x=>x.body.action),["start","end"]);
  assert.equal(await p.inputValue("#draft"),"Question for after the call");
});

for(const width of [320,390,1180])test("Renewing a call guards drafts and returns to that chat without dialing at "+width,async t=>{
  const {p,open,user,posts}=await portal(t,{width});
  user.voice=true;user.expires_at=now+60;
  await open();await p.locator('[data-member="eng"]').first().click();
  await p.fill("#draft","Pending review.");
  await p.click("#call");
  p.once("dialog",d=>d.dismiss());
  await p.click("#call-renew");
  assert.equal(await p.inputValue("#draft"),"Pending review.");
  assert.deepEqual(posts,[]);
  p.once("dialog",d=>d.accept());
  await p.click("#call-renew");
  await p.waitForSelector("#google button");
  assert.equal(new URL(p.url()).hash,"#member=eng");
  user.expires_at=now+28800;
  await p.click("#google button");
  await p.waitForSelector('#detail[open] #call[aria-label="Call Sam"]');
  assert.equal(await p.inputValue("#draft"),"");
  assert.equal(new URL(p.url()).hash,"#team");
  assert.deepEqual(posts.map(m=>m.op),["nonce","login"]);
});

test("Private voice offers renewal before the owner session runs out",async t=>{
  const {p,open,user,posts}=await portal(t);
  user.voice=true;user.expires_at=now+60;
  await open();await p.click("#ask-aster");
  await p.click("#call");
  assert.ok(await p.isVisible("#call-renew"));
  assert.match(await p.textContent("#call-status"),/session is ending/);
  assert.deepEqual(posts,[]);
});

for(const width of [390,1240])test("Voice keeps both speakers across interruption and sends one result at "+width,async t=>{
  const {p,posts}=await liveCall(t,width);
  await p.waitForSelector("#mute");
  await p.click("#mute");
  assert.equal(await p.textContent("#mute"),"Unmute");
  await p.evaluate(()=>{
    const annotations=[{type:"url_citation",url:"https://guide.example/voice",title:"Speech guide"},
      {type:"url_citation",url:"javascript:void(0)",title:"Not a source"}];
    for(let i=0;i<2;i++)emitLive({type:"response.event",event:{type:"response.output_item.done",
      item:{type:"message",role:"assistant",content:[{type:"output_text",annotations}]}}});
    for(const [side,text,id,at] of [["input","Can we",1,10],["output","Sure.",2,15],["input"," start later?",3,30]]){
      emitLive({type:"session."+side+"_transcript.delta",event_id:"e"+id,delta:text,start_ms:at,end_ms:at+7});
    }
    for(let i=0;i<2;i++)emitLive({type:"response.event",event:{type:"response.output_item.done",
      item:{type:"function_call",call_id:"c_1",name:"search_studio",arguments:'{"query":"start"}'}}});
  });
  await p.waitForFunction(()=>audioTrace.sent.length===2);
  assert.equal(await p.locator("#call-sources a").count(),1);
  assert.equal(await p.locator("#call-sources a").getAttribute("href"),"https://guide.example/voice");
  await p.click("#hangup");
  await p.waitForFunction(()=>audioTrace.closed);
  const state=await p.evaluate(()=>audioTrace);
  assert.equal(state.channel,"oai-events");
  assert.equal(state.peers,1);
  assert.equal(state.stops,1);
  assert.equal(state.sent.at(-1).type,"session.close");
  assert.equal(state.answer.type,"answer");
  const posted=posts.filter(m=>m.op==="voice").map(m=>m.body);
  assert.equal(posted[0].member,"coordinator");
  assert.equal(new Set(posted.map(x=>x.ticket)).size,1);
  const batch=posted.find(m=>m.action==="update");
  assert.deepEqual(JSON.parse(batch.payload).lines.map(l=>[l.role,l.text]),
    [["user","Can we"],["assistant","Sure."],["user"," start later?"]]);
  assert.equal(JSON.parse(batch.payload).tools.length,1);
  assert.equal(await p.locator("#messages").getByText("Can we start later?").count(),0);
});

test("Live confirms ordered private context before the cursor advances, even across a rejected update",async t=>{
  const {p,handlers}=await liveCall(t);
  await p.waitForSelector("#mute");
  const observed=[];
  const original=handlers.voice;
  handlers.voice=body=>{
    if(body.action!=="update")return original(body);
    const {through}=JSON.parse(body.payload);
    observed.push(through);
    return through===12?{events:[]}:{through:12,events:["first","second"].map(content=>
      ({type:"session.thinking.append",delegation_id:null,content}))};
  };
  const update=async id=>p.evaluate(id=>emitLive({type:"response.event",
    event:{type:"response.completed",response:{id}}}),id);
  const ack=async id=>p.evaluate(client_event_id=>emitLive({type:"session.thinking.appended",client_event_id}),id);
  await update("r1");
  await p.waitForFunction(()=>audioTrace.sent.length===1);
  const first=await p.evaluate(()=>audioTrace.sent[0]);
  assert.equal(first.content,"first");
  assert.ok(first.event_id);
  await ack("unrelated_ack");
  await update("r2");
  await observedUntil(()=>observed.length===2);
  assert.equal(await p.evaluate(()=>audioTrace.sent.length),1);
  await p.evaluate(client_event_id=>emitLive({type:"error",error:{type:"invalid_request_error",client_event_id}}),first.event_id);
  assert.match(await p.textContent("#call-status"),/saved in chat/);
  await update("r3");
  await p.waitForFunction(()=>audioTrace.sent.length===2);
  const retry=await p.evaluate(()=>audioTrace.sent[1]);
  assert.equal(retry.content,"first");
  assert.notEqual(retry.event_id,first.event_id);
  await ack(first.event_id);
  assert.match(await p.textContent("#call-status"),/saved in chat/);
  await ack(retry.event_id);
  assert.match(await p.textContent("#call-status"),/On the call/);
  const last=await p.evaluate(()=>audioTrace.sent[2]);
  assert.equal(last.content,"second");
  await update("r4");
  await observedUntil(()=>observed.length===4);
  await ack(last.event_id);
  await update("r5");
  await observedUntil(()=>observed.length===5);
  assert.deepEqual(observed,[undefined,undefined,undefined,undefined,12]);
  assert.equal(await p.evaluate(()=>audioTrace.sent.length),3);
  await p.click("#hangup");
  async function observedUntil(ready){
    for(let i=0;i<100&&!ready();i++)await new Promise(r=>setTimeout(r,10));
    assert.ok(ready());
  }
});

test("The transcript is split at a DM acknowledgement even when speech alone would batch",async t=>{
  const {p,handlers}=await liveCall(t);
  await p.waitForSelector("#mute");
  const lines=[],original=handlers.voice;
  handlers.voice=body=>{
    if(body.action!=="update")return original(body);
    const req=JSON.parse(body.payload);
    for(const item of req.lines)lines.push([item.text,req.through]);
    return req.through===11?{events:[]}:{through:11,events:[{type:"session.thinking.append",content:"A DM."}]};
  };
  await p.evaluate(()=>emitLive({type:"response.event",event:{type:"response.completed",response:{id:"r1"}}}));
  await p.waitForFunction(()=>audioTrace.sent.length===1);
  await p.evaluate(()=>{
    const say=(delta,start_ms)=>emitLive({type:"session.input_transcript.delta",event_id:"s-"+start_ms,
       delta,start_ms,end_ms:start_ms+90});
    say("Earlier",810);
    emitLive({type:"session.thinking.appended",client_event_id:audioTrace.sent[0].event_id});
    say("Later",940);
    emitLive({type:"response.event",event:{type:"response.completed",response:{id:"r2"}}});
  });
  for(let i=0;i<100&&lines.length<2;i++)await new Promise(r=>setTimeout(r,10));
  assert.deepEqual(lines,[["Earlier",undefined],["Later",11]]);
  await p.click("#hangup");
});

test("Closing the member before microphone consent cannot make a paid call",async t=>{
  const {p,posts}=await liveCall(t,390,true);
  await p.waitForFunction(()=>window.allowMic!==undefined);
  await p.click("#close");
  await p.waitForSelector("#detail",{state:"hidden"});
  await p.evaluate(()=>window.allowMic());
  await p.waitForFunction(()=>audioTrace.stops===1);
  assert.equal(posts.length,0);
});


test("Native WebRTC exchanges audio and Live data events with an offline peer",async t=>{
  const {p,user,handlers,open,posts}=await portal(t);
  // Chrome only advertises mDNS candidates without a permission grant. This
  // ephemeral browser uses synthetic hardware and a reserved test origin.
  await p.context().grantPermissions(["microphone"],{origin});
  // Simulated offline mode drops even the local RTP packets. No STUN or
  // TURN services are configured and every HTTP request stays intercepted.
  await p.context().setOffline(false);
  user.voice=true;
  await p.addInitScript(()=>{
    const OriginalAudio=window.Audio;
    window.Audio=class extends OriginalAudio{
      constructor(){super();this.muted=true;}
    };
    const Peer=window.RTCPeerConnection;
    window.RTCPeerConnection=class extends Peer {
      constructor(){super({iceServers:[]});window.caller=this;}
    };
    const tone=async frequency=>{
      const context=window.wave??=new AudioContext();
      await context.resume();
      const dest=context.createMediaStreamDestination(),source=context.createOscillator();
      source.frequency.value=frequency;
      source.connect(dest);source.start();
      return dest.stream;
    };
    Object.defineProperty(navigator,"mediaDevices",{value:{getUserMedia:async()=>{
      window.synthetic=await tone(440);return synthetic;
    }}});
    window.answer=async sdp=>{
      const peer=window.responder=new Peer({iceServers:[]});
      peer.ondatachannel=e=>{
        const channel=window.remote=e.channel;
        const begin=()=>{
          channel.send(JSON.stringify({type:"session.started"}));
          channel.send(JSON.stringify({type:"session.output_transcript.delta",delta:"Listo.",
              event_id:"part1",start_ms:30,end_ms:450}));
          channel.send(JSON.stringify({type:"session.usage.updated",usage:{seconds:2}}));
          channel.send(JSON.stringify({type:"response.event",event:{type:"response.completed",
            response:{id:"resp1",usage:{input_tokens:40,output_tokens:7,input_tokens_details:{cached_tokens:5}}}}}));
        };
        if(channel.readyState==="open")begin();
        else channel.onopen=begin;
      };
      await peer.setRemoteDescription({type:"offer",sdp});
      const stream=await tone(770);
      peer.addTrack(stream.getAudioTracks()[0],stream);
      const ready=new Promise(resolve=>{peer.onicegatheringstatechange=()=>{
        if(peer.iceGatheringState==="complete")resolve();
      };});
      await peer.setLocalDescription(await peer.createAnswer());
      if(peer.iceGatheringState!=="complete")await ready;
      return peer.localDescription.sdp;
    };
  });
  handlers.voice=async body=>{
    if(body.action==="start"){
      assert.match(body.sdp,/m=audio /);
      assert.doesNotMatch(body.sdp,/m=video /);
      return {sdp:await p.evaluate(sdp=>window.answer(sdp),body.sdp),expires:now+1800};
    }
    if(body.action==="end")return {ended:true};
    return {events:[]};
  };
  await open();
  await p.click('[data-member="coordinator"]');
  await p.click("#call");
  await p.waitForSelector("#mute",{timeout:8000});
  await p.waitForFunction(async()=>{
    for(const pc of [window.caller,window.responder]){
      const stats=[...(await pc.getStats()).values()];
      if(!stats.some(m=>m.type==="inbound-rtp"&&m.kind==="audio"&&m.packetsReceived>3&&m.totalAudioEnergy>0))
        return false;
    }
    return true;
  });
  assert.equal(await p.evaluate(()=>remote.label),"oai-events");
  await p.click("#hangup");
  await p.waitForFunction(()=>synthetic.getAudioTracks()[0].readyState==="ended");
  await p.evaluate(()=>{responder.close();return wave.close();});
  const batches=posts.filter(m=>m.op==="voice"&&m.body.action==="update").map(m=>JSON.parse(m.body.payload));
  assert.equal(batches.flatMap(b=>b.lines)[0].text,"Listo.");
  assert.deepEqual(batches.flatMap(b=>b.responses),[{id:"resp1",inputs:40,outputs:7,cached:5}]);
  assert.equal(batches[0].seconds,2);
});


test("Steering in a private chat is explicit, bound to the original task and recoverable",async t=>{
  const {p,handlers,config,posts,open}=await portal(t,{width:390});
  config.enabled=true;
  let task={id:27,title:"Compare the release instructions"},delivered=false;
  handlers.messages=member=>({member,task,items:delivered?[{id:44,member_id:"owner",created_at:now,
    body:"Focus on Linux"}]:[],directions:delivered?{"44":{task:27,status:"accepted"}}:{}});
  handlers.message=()=>({ok:true});
  handlers.steer=()=>{delivered=true;return {ok:true,delivery:"queued"};};
  await open();
  await p.click("#root button");
  await p.waitForSelector("#steer");
  await p.fill("#draft","Can we chat?");
  await p.click("#post");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.equal(posts[0].op,"message");
  assert.equal("task_id" in posts[0].body,false);
  await p.click("#steer");
  await p.fill("#draft","Focus on Linux");
  await p.click("#post");
  await p.waitForFunction(()=>document.querySelector("#messages").textContent.includes("Received by session"));
  assert.equal(posts[1].op,"steer");
  assert.equal(posts[1].body.task_id,27);
  assert.equal(posts[1].body.member_id,"coordinator");
  await p.fill("#draft","Old task notes");
  task={id:28,title:"Another check"};
  await p.clock.fastForward(16000);
  await p.waitForFunction(()=>document.querySelector("#post").disabled);
  assert.match(await p.textContent("#target-task"),/27 ended/);
  assert.equal(await p.inputValue("#draft"),"Old task notes");
  assert.equal(posts.length,2);
  await p.click("#steer");
  assert.equal(await p.textContent("#post"),"Send");
  assert.equal(await p.inputValue("#draft"),"Old task notes");
});


test("The private phone button mutes immediately and accepts only final events on hang-up",async t=>{
  const {p,posts}=await liveCall(t,390);
  await p.waitForSelector("#mute");
  assert.equal(await p.locator("#call svg").count(),1);
  await p.evaluate(()=>emitLive({type:"session.usage.updated",usage:{seconds:8}}));
  await p.click("#hangup");
  assert.equal(await p.evaluate(()=>audioTrace.stops),1);
  assert.equal(!!await p.evaluate(()=>audioTrace.closed),false);
  await p.evaluate(()=>{
    emitLive({type:"response.event",event:{type:"response.output_item.done",
      item:{type:"function_call",call_id:"after",name:"search_studio",arguments:"{}"}}});
    emitLive({type:"session.input_transcript.delta",event_id:"final",delta:"Lo confirmo.",start_ms:360,end_ms:725});
    emitLive({type:"session.closed",usage:{seconds:13}});
  });
  await p.waitForFunction(()=>audioTrace.closed);
  await p.waitForResponse(r=>r.url().includes("op=voice")&&r.request().postDataJSON().action==="end",
    {timeout:600}).catch(()=>{});
  const commands=posts.filter(r=>r.op==="voice").map(r=>r.body);
  assert.deepEqual(commands.map(r=>r.action),["start","update","end"]);
  const last=JSON.parse(commands[1].payload);
  assert.equal(last.lines[0].text,"Lo confirmo.");
  assert.deepEqual(last.tools,[]);
  assert.equal(last.seconds,13);
  assert.equal(commands[2].confirmed,true);
});

test("A recoverable Live command error keeps the call and unconfirmed final duration distinct",async t=>{
  const {p,posts}=await liveCall(t);
  await p.waitForSelector("#mute");
  await p.evaluate(()=>emitLive({type:"error",error:{type:"invalid_request_error",code:"responses_validation_failed"}}));
  assert.equal(await p.isVisible("#hangup"),true);
  assert.match(await p.textContent("#call-status"),/update failed/);
  await p.evaluate(()=>emitLive({type:"session.usage.updated",usage:{seconds:8}}));
  await p.click("#hangup");
  await p.clock.fastForward(2000);
  await p.waitForFunction(()=>audioTrace.closed);
  await p.waitForResponse(r=>r.url().includes("op=voice")&&r.request().postDataJSON().action==="end",
    {timeout:600}).catch(()=>{});
  const commands=posts.filter(r=>r.op==="voice").map(r=>r.body);
  assert.equal(JSON.parse(commands.at(-2).payload).seconds,8);
  assert.equal(commands.at(-1).confirmed,false);
  assert.match(await p.textContent("#call-status"),/unconfirmed/);
});


test("Remote work reuses the existing conversation with Aster without starting work",async t=>{
  const {p,open,posts}=await portal(t,{width:390});
  await open("/#settings");
  await p.click("#remote-chat");
  assert.ok(await p.isVisible("#detail"));
  assert.match(await p.innerText("#detail"),/Aster/);
  await p.fill("#draft","What did the team learn?");
  assert.equal(await p.inputValue("#draft"),"What did the team learn?");
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.deepEqual(posts,[]);
});

test("Optional continuous fixes bind the deployment and can be withdrawn without enabling the workers",async t=>{
  const {p,open,posts,config,handlers}=await portal(t,{width:390});
  const base="7".repeat(40),registration="f".repeat(32);
  config.maintenance={ready:true,base,registration,requested:false,enabled:false,revision:0};
  handlers.maintenance=data=>{
    config.maintenance={...config.maintenance,enabled:data.enabled,requested:data.enabled,revision:data.revision+1};
    return config.maintenance;
  };
  await open("/#settings");
  await p.click("#maintenance summary");
  const dialogs=[];
  p.on("dialog",d=>{ dialogs.push(d.message());return dialogs.length===1?d.dismiss():d.accept(); });
  await p.click("#maintenance-enable");
  assert.equal(posts.length,0);
  assert.match(dialogs[0],/7777777777.*five test-model.*ten.*background processing.*six core/);
  await p.click("#maintenance-enable");
  await p.waitForSelector("#maintenance-disable");
  assert.deepEqual(posts[0],{op:"maintenance",body:{enabled:true,revision:0,approved:true,
    registration,base,model:"test-model",key_revision:3,background:true}});
  await p.click("#maintenance-disable");
  await p.waitForSelector("#maintenance-enable");
  assert.deepEqual(posts[1],{op:"maintenance",body:{enabled:false,revision:1}});
  assert.equal(posts.length,2);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
});

test("An unverified private build does not expose an active ongoing grant",async t=>{
  const {p,open,config}=await portal(t);
  config.maintenance={ready:false,base:"",registration:"",requested:true,enabled:false,revision:4};
  await open("/#settings");
  await p.click("#maintenance summary");
  assert.equal(await p.isDisabled("#maintenance-enable"),true);
  assert.ok(await p.isVisible("#maintenance-disable"));
  assert.match(await p.textContent("#maintenance-state"),/Review required/);
});


test("A provider key enables member inbox requests without showing rental controls",async t=>{
  const {p,code}=await resourcesPage(t,{width:390});
  for (const slot of ["agentmail","botsinbox"]){
    await p.selectOption("#provider",slot);
    assert.equal(await p.textContent("#compute-save"),"Save and enable inboxes");
    assert.equal(await p.isVisible("#rent"),false);
    await p.fill("#compute-key",code);
    await p.click("#compute-save");
    await p.waitForSelector("#compute-check");
    assert.equal(await p.inputValue("#compute-key"),"");
    assert.equal(await p.textContent("#compute-secret"),"");
    await p.click("#compute-check");
    await p.waitForSelector("#resource-status:has-text('3 inboxes')");
  }
});
test("A dedicated mail connection stays scoped across service switches and refresh",async t=>{
  const {p,inventory,posts,handlers,code}=await resourcesPage(t,{width:320});
  assert.equal(await p.isVisible("#mail-member"),false);
  await p.selectOption("#provider","botsinbox");
  assert.equal(await p.inputValue("#mail-member"),"");
  await p.selectOption("#mail-member","dev-1");
  const slot="botsinbox:dev-1";
  const original=handlers.resource;
  handlers.resource=data=>{
    assert.equal(data.slot,slot);
    inventory.providers[slot]??={revision:0,configured:false};
    return original(data);
  };
  await p.fill("#compute-key",code);
  assert.equal(await p.isDisabled("#mail-member"),true);
  await p.click("#compute-save");
  await p.waitForSelector("#compute-check");
  assert.equal(await p.inputValue("#mail-member"),"dev-1");
  assert.equal(posts[0].body.slot,slot);
  assert.equal(posts[0].body.revision,0);
  await p.selectOption("#mail-member","eng");
  assert.equal(await p.isVisible("#compute-show"),false);
  await p.selectOption("#provider","agentmail");
  assert.equal(await p.inputValue("#mail-member"),"");
  await p.selectOption("#provider","botsinbox");
  assert.equal(await p.isVisible("#compute-show"),false);
  await p.selectOption("#mail-member","dev-1");
  await p.click("#compute-check");
  await p.waitForSelector("#resource-status:has-text('3 inboxes')");
  assert.doesNotMatch(await p.textContent("#resource-status"), / · Saved/);
  assert.equal(posts[1].body.revision,1);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
});
test("Mail scope stays personal if a member leaves before a key is entered",async t=>{
  const {p,posts,handlers}=await resourcesPage(t,{width:320});
  await p.selectOption("#provider","agentmail");
  await p.selectOption("#mail-member","dev-1");
  const before=handlers.snapshot();
  handlers.snapshot=()=>({...before,version:8,members:before.members.filter(m=>m.id!=="dev-1")});
  await p.clock.fastForward(5100);
  await p.waitForSelector("#provider-help:has-text('left')");
  await p.click("#resource-refresh");
  await p.waitForFunction(()=>document.querySelector("#mail-member").selectedOptions[0].text.includes("Former member"));
  assert.equal(await p.inputValue("#mail-member"),"dev-1");
  assert.ok(await p.isDisabled("#compute-key"));
  assert.ok(await p.isDisabled("#compute-save"));
  assert.equal(posts.length,0);
  await p.selectOption("#mail-member","eng");
  assert.ok(await p.isEnabled("#compute-key"));
});
test("Mail check clears its success on an automatic refresh after revocation",async t=>{
  const {p,inventory,handlers}=await resourcesPage(t,{width:320});
  const slot="botsinbox:dev-1";
  inventory.servers.sequencer.configured=true;
  inventory.providers[slot]={configured:true,revision:1,hint:"saved"};
  handlers.resource=()=>({...inventory,check:{status:"ok",count:1,more:false}});
  await p.selectOption("#server","sequencer");
  await p.click("#resource-refresh");
  await p.waitForSelector("#resource-refresh:enabled");
  await p.selectOption("#provider","botsinbox");
  await p.selectOption("#mail-member","dev-1");
  await p.click("#compute-check");
  await p.waitForSelector("#resource-status:has-text('1 inbox')");
  assert.match(await p.textContent("#resource-status"),/Developer connected · 1 inbox$/);
  inventory.providers[slot]={configured:false,revision:2};
  await p.clock.fastForward(31000);
  await p.waitForSelector("#provider-state:has-text('No key saved')");
  assert.equal(await p.textContent("#resource-status"),"");
});
test("Reconnect uses only selected BotsInbox metadata and never uploads an unrelated file",async t=>{
  const {p,code,posts,handlers}=await resourcesPage(t,{width:390});
  const original=handlers.resource;
  handlers.resource=data=>({...original(data),reconnected:JSON.parse(data.reconnect).length});
  const row={member_id:"eng",name:"Sam",account_id:"one",address:"sam@botsinbox.com"};
  const file=rows=>p.setInputFiles("#inbox-file",{name:"links.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(rows))});
  assert.equal(await p.isVisible("#inbox-file"),false);
  await p.selectOption("#provider","botsinbox");
  await file([row]);
  await p.selectOption("#provider","agentmail");
  assert.equal(await p.inputValue("#inbox-file"),"");
  await p.selectOption("#provider","botsinbox");
  await file([{...row,other:"unrelated"}]);
  await p.fill("#compute-key",code);await p.click("#compute-save");
  await p.waitForSelector("#resource-status:has-text('Choose a Studio reconnect file')");
  assert.equal(posts.length,0);
  await file([row]);
  assert.equal(await p.textContent("#compute-save"),"Verify and reconnect");
  await p.click("#compute-save");
  await p.waitForSelector("#resource-status:has-text('Reconnected 1 inbox.')");
  assert.equal(await p.inputValue("#inbox-file"),"");
  assert.equal(await p.inputValue("#compute-key"),"");
  assert.equal(posts.length,1);
});
test("A local token file can only reconnect a selected set of existing inboxes",async t=>{
  const {p,posts,handlers,code:key}=await resourcesPage(t,{width:320});
  const original=handlers.resource;
  handlers.resource=data=>({...original(data),reconnected:JSON.parse(data.reconnect).length});
  const rows=[{member_id:"eng",name:"Sam",account_id:"one",address:"sam@botsinbox.com"}];
  const choose=(selector,name,text)=>p.setInputFiles(selector,{name,mimeType:"text/plain",buffer:Buffer.from(text)});
  await p.selectOption("#provider","botsinbox");
  assert.equal(await p.isVisible("#inbox-token"),false);
  await choose("#inbox-file","links.json",JSON.stringify(rows));
  await choose("#inbox-token","notes.txt",key);
  await p.click("#compute-save");
  await p.waitForSelector("#resource-status:has-text('.token file')");
  assert.equal(posts.length,0);
  await choose("#inbox-token","synthetic.token",key+"\n");
  assert.equal(await p.isDisabled("#compute-key"),true);
  await p.click("#compute-save");
  await p.waitForSelector("#resource-status:has-text('Reconnected 1 inbox.')");
  assert.equal(posts.length,1);
  for(const id of ["inbox-token","inbox-file","compute-key"])assert.equal(await p.inputValue("#"+id),"");
  assert.equal((await p.textContent("body")).includes(key),false);
});
test("Lost reconnect receipt checks the saved scope without resending or granting provisioning",async t=>{
  const {p,posts,handlers,code}=await resourcesPage(t,{width:320});
  const original=handlers.resource;
  handlers.resource=data=>{
    original(data).providers.botsinbox.existing_only=true;
    return "drop";
  };
  const choose=(selector,name,text)=>p.setInputFiles(selector,{name,mimeType:"text/plain",buffer:Buffer.from(text)});
  await p.selectOption("#provider","botsinbox");
  await choose("#inbox-file","links.json",JSON.stringify([{member_id:"eng",name:"Sam",account_id:"one",address:"sam@botsinbox.com"}]));
  await choose("#inbox-token","demo.token",code);
  await p.click("#compute-save");
  await p.waitForSelector("#resource-status:has-text('No confirmation')");
  await p.click("#resource-refresh");
  await p.waitForSelector("#resource-status:has-text('Check the linked addresses')");
  for(const id of ["inbox-token","inbox-file","compute-key"])assert.equal(await p.inputValue("#"+id),"");
  assert.equal(await p.isDisabled("#compute-save"),true);
  assert.match(await p.textContent("#provider-state"),/Existing inboxes only/);
  assert.equal(posts.length,1);
});
test("A retirement while opening a reconnect file cancels cleanly",async t=>{
  const {p,posts,handlers,code}=await resourcesPage(t,{width:320});
  await p.selectOption("#provider","botsinbox");
  await p.selectOption("#mail-member","dev-1");
  const row={member_id:"dev-1",name:"Alex Reed",account_id:"one",address:"alex@botsinbox.com"};
  await p.setInputFiles("#inbox-file",{name:"links.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify([row]))});
  await p.setInputFiles("#inbox-token",{name:"demo.token",mimeType:"text/plain",buffer:Buffer.from(code)});
  await p.evaluate(()=>{
    const read=File.prototype.text;
    File.prototype.text=async function(){
      if(this.name==="demo.token")await new Promise(resolve=>window.completeRead=resolve);
      return read.call(this);
    };
  });
  await p.click("#compute-save");
  await p.waitForFunction(()=>!!window.completeRead);
  const before=handlers.snapshot();
  handlers.snapshot=()=>({...before,version:8,members:before.members.filter(m=>m.id!=="dev-1")});
  await p.clock.fastForward(5100);
  await p.waitForSelector("#provider-help:has-text('left')");
  await p.evaluate(()=>window.completeRead());
  await p.waitForSelector("#resource-status:has-text('Nothing was sent')");
  assert.equal(posts.length,0);
  assert.equal(await p.inputValue("#inbox-token"),"");
});
test("A member's invite address appears in their private chat only",async t=>{
  const {p,handlers,open,posts}=await portal(t,{width:390});
  handlers.messages=member=>({member,email:member+"@example.invalid",items:[]});
  await open();
  await p.click("#root button");
  await p.click("#profile-toggle");
  await p.waitForSelector("#recent .member-email");
  assert.equal(await p.textContent("#recent .member-email"),"coordinator@example.invalid");
  assert.equal(await p.inputValue("#draft"),"");
  await p.keyboard.press("Escape");
  await p.waitForSelector("#recent .member-email",{state:"detached"});
  assert.equal(posts.length,0);
});

for(const width of [320,1170])test("Stopped DMs get one reply without a worker and preserve the next draft at "+width,async t=>{
  const {p,open,user,handlers,config,posts}=await portal(t,{width});
  user.direct_model=config.model;config.worker_online=false;user.fresh_until=now-1;
  let finish,items=[],direct;
  handlers.messages=member=>({member,items,direct});
  handlers.message=body=>{
    items.push({id:12,member_id:"owner",body:body.body,created_at:now});
    direct={id:12,state:"saved"};
    return {event_id:12,version:7};
  };
  handlers.reply=async()=>{
    direct.state="pending";
    await new Promise(resolve=>{finish=resolve;});
    items.push({id:13,member_id:"eng",body:"Tuesday works.",created_at:now});
    direct=null;
    return {id:12,state:"answered",report:13};
  };
  await open();await p.click("#branches button");
  await p.waitForSelector("#direct-mode");
  assert.equal(await p.isChecked("#direct-now"),true);
  assert.match(await p.textContent("#direct-mode label"),/1 API call/);
  await p.fill("#draft","Which day?");
  await p.press("#draft","Enter");
  await p.waitForSelector("#messages article");
  assert.equal(await p.isDisabled("#post"),true);
  await p.fill("#draft","Next question");
  await p.press("#draft","Enter");
  await p.clock.fastForward(3600);
  assert.equal(posts.length,2);
  assert.equal(posts[0].op,"message");
  assert.equal(posts[0].body.direct,true);
  assert.deepEqual(posts[1],{op:"reply",body:{member_id:"eng",event_id:12,
    version:7,model:config.model,confirm_spend:true}});
  finish();
  await p.waitForSelector("#messages article:has-text('Tuesday works.')");
  assert.equal(await p.inputValue("#draft"),"Next question");
  assert.equal(await p.isEnabled("#post"),true);
  assert.equal(await p.isVisible("#direct-ask"),false);
  assert.ok(await p.evaluate(()=>document.querySelector("#detail").scrollWidth<=innerWidth));
  assert.equal(posts.length,2);
});

test("A saved private DM offers a reply after five minutes and a lost receipt never replays",async t=>{
  const {p,open,user,config,handlers,posts}=await portal(t);
  user.direct_model=config.model;user.fresh_until=now-1;
  const direct={id:3,state:"saved"},items=[{id:3,member_id:"owner",body:"Any updates?",created_at:now}];
  handlers.messages=member=>({member,items,direct});
  handlers.reply=()=>{
    direct.state="unconfirmed";
    return "drop";
  };
  await open();await p.click("#ask-aster");
  await p.waitForSelector("#direct-ask");
  assert.equal(posts.length,0);
  await p.click("#direct-ask");
  await p.waitForFunction(()=>document.querySelector("#receipt").textContent.includes("No automatic retry"));
  await p.clock.fastForward(4200);
  assert.equal(await p.isVisible("#direct-ask"),false);
  await open();await p.click("#ask-aster");
  await p.waitForFunction(()=>document.querySelector("#receipt").textContent.includes("may have been billed"));
  assert.deepEqual(posts.map(i=>i.op),["reply"]);
});

for(const result of ["pending","drop"])test("An unconfirmed one-off receipt replaces "+result+" without replay",async t=>{
  const {p,open,user,config,handlers,posts}=await portal(t);
  user.direct_model=config.model;
  const direct={id:3,state:"saved"},items=[{id:3,member_id:"owner",body:"Any updates?",created_at:now}];
  handlers.messages=member=>({member,items,direct});
  handlers.reply=()=>{direct.state="pending";return result==="drop"?"drop":{state:"pending"};};
  await open();await p.click("#ask-aster");
  await p.click("#direct-ask");
  await p.waitForFunction(()=>/Reply in progress|Checking/.test(document.querySelector("#receipt").textContent));
  await p.fill("#draft","Next thought");
  direct.state="unconfirmed";
  await p.clock.fastForward(6500);
  await p.waitForFunction(()=>document.querySelector("#receipt").textContent.includes("may have been billed"));
  assert.equal(await p.inputValue("#draft"),"Next thought");
  assert.deepEqual(posts.map(i=>i.op),["reply"]);
});

test("Explicit queue, an existing draft on Stop, and running DMs stay ordinary messages",async t=>{
  const {p,open,user,config,handlers,posts}=await portal(t);
  user.direct_model=config.model;
  handlers.message=()=>({event_id:4});
  await open();await p.click("#ask-aster");
  await p.uncheck("#direct-now");await p.fill("#draft","Save this");await p.click("#post");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  config.enabled=true;config.version++;
  await p.clock.fastForward(4000);await p.waitForSelector("#direct-mode",{state:"hidden"});
  await p.fill("#draft","Normal work");await p.click("#post");
  await p.waitForFunction(()=>!document.querySelector("#draft").value);
  await p.fill("#draft","Keep this queued");
  config.enabled=false;config.version++;
  await p.clock.fastForward(4200);await p.waitForSelector("#direct-mode");
  assert.equal(await p.isChecked("#direct-now"),false);
  await p.click("#post");await p.waitForFunction(()=>!document.querySelector("#draft").value);
  assert.deepEqual(posts.map(r=>[r.op,r.body.direct]),Array(3).fill(["message",undefined]));
});

test("An in-flight answer stays in its own chat when the owner switches members",async t=>{
  const {p,open,user,config,handlers,posts}=await portal(t);
  user.direct_model=config.model;
  let release;
  handlers.message=()=>({event_id:5});
  handlers.reply=()=>new Promise(resolve=>{release=()=>resolve({state:"unconfirmed",notice:"Prior chat"});});
  await open();await p.click("#ask-aster");await p.fill("#draft","What happened?");
  const sent=p.waitForRequest(r=>r.url().includes("op=reply"));
  await p.click("#post");await sent;await p.click("#close");await p.click("#branches button");
  await p.fill("#draft","Question for Sam");
  release();
  await p.clock.fastForward(4000);await p.waitForSelector("#messages article:has-text('note for eng')");
  assert.equal(await p.inputValue("#draft"),"Question for Sam");
  assert.equal(await p.textContent("#receipt"),"");
  assert.deepEqual(posts.map(i=>i.op),["message","reply"]);
});

for(const width of [320,1170])test("Chat suggestions are cached, editable, and never send themselves at "+width,async t=>{
  const {p,open,handlers,posts}=await portal(t,{width});
  const items=[{id:4,member_id:"eng",body:"One release check remains.",created_at:now}];
  const offer="Who will run that check, and what still needs to pass before the release?";
  let requests=0;
  handlers.messages=member=>{
    requests++;
    return {member,items,follow_up:items.length===1?offer:""};
  };
  handlers.message=body=>{
    items.push({id:5,member_id:"owner",body:body.body,created_at:now});
    return {event_id:5};
  };
  await open();await p.click("#branches button");await p.waitForSelector("#follow-up");
  const draft=p.locator("#draft"),button=p.locator("#follow-up");
  assert.equal(await button.textContent(),offer);
  assert.equal(await button.evaluate(b=>b.scrollHeight<=b.clientHeight),true);
  const initial=requests;
  await draft.click();
  assert.equal(await draft.inputValue(),"");
  await draft.fill("My question");
  assert.equal(await button.isVisible(),false);
  await draft.fill("");
  assert.equal(await button.isVisible(),true);
  await draft.press("Tab");
  assert.equal(await draft.inputValue(),offer);
  await draft.fill("");
  assert.equal(await button.isVisible(),true);
  assert.equal(requests,initial);
  await button.click();
  assert.equal(await draft.inputValue(),offer);
  assert.equal(await draft.evaluate(el=>document.activeElement===el),true);
  await draft.fill("What still needs to pass?");
  await p.clock.fastForward(3600);
  assert.equal(await draft.inputValue(),"What still needs to pass?");
  assert.equal(posts.length,0);
  await draft.press("Enter");await p.waitForSelector('#messages [data-message="5"]');
  assert.equal(posts.length,1);
  assert.equal(posts[0].body.body,"What still needs to pass?");
  assert.equal(await button.isVisible(),false);
});

for(const width of [320,1170])test("Compact chat, scoped activity, links, emoji and exact replies at "+width,async t=>{
  const {p,open,handlers,posts}=await portal(t,{width});
  const messages=[{id:3,member_id:"eng",body:"See https://syscoin.org/docs/quick-start. <test>",created_at:now-20}];
  const snapshot=handlers.snapshot;
  let phase={label:"Coding"};
  handlers.snapshot=()=>{
    const s=snapshot();s.members.find(m=>m.id==="eng").live=[phase];return s;
  };
  handlers.messages=member=>({member,items:messages});
  handlers.message=body=>{
    messages.push({id:4,member_id:"owner",body:body.body,reply:messages[0],created_at:now});
    return {event_id:4};
  };
  await open();await p.click("#branches button");
  await p.waitForSelector("#messages article");
  assert.equal(await p.textContent("#sector"),"Coding");
  assert.equal(await p.isVisible("#typing"),false);
  assert.equal(await p.getAttribute("#messages .link-card","href"),"https://syscoin.org/docs/quick-start");
  assert.equal(await p.locator("#messages test").count(),0);
  assert.ok((await p.locator("#draft").boundingBox()).height<=44);
  phase={label:"Reading messages",threads:["dm:eng"]};
  await p.clock.fastForward(3600);await p.waitForSelector("#typing");
  assert.match(await p.textContent("#typing"),/Sam is reading messages/);
  await p.click("#messages .reply-action");
  await p.fill("#draft","OK !");
  await p.locator("#draft").evaluate(el=>el.setSelectionRange(3,3));
  await p.click("#emoji");await p.click("#emoji-tray :text('👍')");
  assert.equal(await p.inputValue("#draft"),"OK 👍!");
  await p.locator("#draft").evaluate(el=>el.setSelectionRange(el.value.length,el.value.length));
  await p.locator("#draft").press("Shift+Enter");
  assert.ok((await p.locator("#draft").boundingBox()).height>=55);
  await p.keyboard.type("Thanks");
  assert.equal(posts.length,0);
  await p.locator("#draft").press("Enter");
  await p.waitForSelector("#messages .mine .quote");
  assert.equal(await p.inputValue("#draft"),"");
  assert.deepEqual(posts,[{op:"message",body:{request_id:posts[0].body.request_id,member_id:"eng",version:7,reply_to:3,body:"OK 👍!\nThanks"}}]);
  assert.equal(await p.isVisible("#quote"),false);
  assert.equal(await p.locator("#detail").evaluate(el=>el.scrollWidth<=el.clientWidth),true);
});

test("Create with reports, edit membership, read an exchange and message either participant",async t=>{
  const {p,open,handlers,user,posts}=await portal(t,{width:390});
  user.briefing=true;
  const next={id:4,title:"Wallet project",revision:1,members:["eng","dev-1"]};
  const discussion={thread:"group:4",title:next.title,preview:"Ready",created_at:now};
  handlers.briefing=()=>({threads:[{thread:"pair:dev-1:eng",preview:"Ready",created_at:now},discussion],items:[],retired:[]});
  handlers.conversation=thread=>thread==="group:4"?{thread,group:next,items:[]}:
    {thread,group:{},items:[{id:11,member_id:"dev-1",body:"Is this ready?",created_at:now-3},
        {id:12,member_id:"eng",body:"Yes",created_at:now,reply:{member_id:"dev-1",id:11,body:"Is this ready?"}}]};
  handlers.group=b=>{
    if(b.action==="remove_group"){next.revision++;next.members=["eng"];}
    if(b.action==="add_group"){next.revision++;next.members=["eng","coordinator"];}
    return {group_id:4};
  };
  await open("/#activity");await p.click("#new-group");await p.fill("#group-name",next.title);
  await p.check('input[aria-label="Include Sam’s team"]');
  assert.match(await p.textContent("#group-total"),/2 people/);
  await p.click("#group-save");await p.waitForSelector("#manage-group");
  assert.deepEqual(posts[0].body.teams,["eng"]);
  assert.equal(await p.textContent("#person"),next.title);
  await p.click("#manage-group");await p.click("#group-remove");await p.check('input[aria-label="Alex Reed"]');
  await p.click("#group-save");await p.waitForSelector("#sector:has-text('1 member')");
  await p.click("#manage-group");await p.fill("#group-find","Aster");
  await p.check('input[aria-label="Aster"]');await p.click("#group-save");
  await p.waitForSelector("#sector:has-text('2 members')");await p.click("#close");
  assert.deepEqual(posts.map(r=>r.body.action),["create_group","remove_group","add_group"]);
  assert.deepEqual(posts.slice(1).map(r=>r.body.revision),[1,2]);
  await p.click('[data-kind="pair"]');await p.click("#conversations button");
  await p.waitForSelector("#messages .quote");
  assert.equal(await p.isVisible("#send"),false);
  assert.equal(await p.locator("#messages .reply-action").count(),0);
  await p.click("#reports :text('Message Alex')");
  await p.waitForSelector("#person:has-text('Alex Reed')");
  assert.equal(await p.isVisible("#send"),true);
  assert.equal(posts.length,3);
});

async function pasteMedia(p,video=false){
  await p.evaluate(async video=>{
    const canvas=document.createElement("canvas");canvas.width=160;canvas.height=90;
    const ctx=canvas.getContext("2d");ctx.fillStyle="#043";ctx.fillRect(0,0,160,90);
    let file;
    if(video){
      const stream=canvas.captureStream(20),rec=new MediaRecorder(stream,{mimeType:"video/webm"});
      const clips=[];rec.ondataavailable=e=>clips.push(e.data);
      const ended=new Promise(resolve=>rec.onstop=resolve);
      rec.start();
      for(let i=0;i<12;i++){
        ctx.fillStyle=i%2?"#fd7":"#3af";ctx.fillRect(i*10,0,10,90);
        await new Promise(resolve=>setTimeout(resolve,45));
      }
      rec.stop();await ended;stream.getTracks().forEach(t=>t.stop());
      file=new File(clips,"sample.webm",{type:"video/webm"});
    }else file=new File([await new Promise(r=>canvas.toBlob(r))],"paste.png",{type:"image/png"});
    const dt=new DataTransfer();dt.items.add(file);
    const draft=document.getElementById("draft");
    draft.dispatchEvent(video?new DragEvent("drop",{dataTransfer:dt,bubbles:true,cancelable:true}):
        new ClipboardEvent("paste",{clipboardData:dt,bubbles:true,cancelable:true}));
  },video);
}

for(const video of [false,true])test("Media in chat · "+(video?"drop video":"paste photo")+" · lost reply, reopen and playback",async t=>{
  const {p,open,handlers,posts}=await portal(t,{width:390});
  const uploads=new Map(),rows=[];
  handlers.messages=member=>({member,items:rows});
  handlers.upload=req=>{uploads.set(req.id,req);return {ok:true};};
  handlers.media=req=>({data:uploads.get(req.id)[req.part===-1?"preview":"data"]});
  handlers.message=req=>{
    if(!rows.length){
      const {id,mime,size}=uploads.get(req.media[0]);
      rows.push({id:15,member_id:"owner",body:req.body,created_at:now,media:[{id,mime,size}]});
      return "drop";
    }
    return {event_id:15};
  };
  await open();await p.click("#branches button");
  await pasteMedia(p,video);await p.waitForSelector(".thumb img[src]");
  assert.equal(posts.length,0);
  await p.click("#post");await p.waitForSelector("#receipt:has-text('confirmation')");
  assert.equal(await p.locator("#attachments .thumb").count(),1);
  await p.click("#post");await p.waitForSelector("#receipt:has-text('Saved')");
  const sends=posts.filter(r=>r.op==="message");
  assert.equal(sends.length,2);
  assert.deepEqual(sends[0],sends[1]);
  assert.equal(posts.filter(r=>r.op==="upload").length,1);
  assert.equal(await p.isVisible("#attachments"),false);
  await p.click("#close");await p.click("#branches button");
  await p.waitForSelector(".preview img[src]");
  await p.click(".preview");
  if(video){
    await p.waitForSelector(".frames video");
    await p.waitForFunction(()=>document.querySelector(".frames video").readyState>=2);
    await p.evaluate(()=>{window.playback=document.querySelector(".frames video");});
    rows.push({id:16,member_id:"eng",body:"I see the clip.",created_at:now+1});
    await p.clock.fastForward(4000);await p.waitForSelector("#messages :text('I see the clip.')");
    assert.equal(await p.evaluate(()=>document.querySelector(".frames video")===window.playback),true);
  }else{
    await p.waitForSelector("#photo-view[open]");
    await p.waitForFunction(()=>document.querySelector("#photo-full").naturalWidth===160);
    await p.click("#photo-close");
  }
  await p.click("#close");
  assert.equal(await p.locator("#messages img,#messages video,#attachments img,#photo-full[src]").count(),0);
});

test("A changed whole-team selection has to be opened and checked again",async t=>{
  const {p,open,handlers,user,posts}=await portal(t,{width:390});
  user.briefing=true;
  handlers.briefing=()=>({items:[],threads:[],retired:[]});
  handlers.group=()=>({error:"Changed",status:409});
  await open("/#activity");await p.click("#new-group");await p.fill("#group-name","Design");
  await p.check('input[aria-label="Include Sam’s team"]');
  await p.click("#group-save");
  await p.waitForSelector("#group-notice:has-text('reopen')");
  assert.equal(await p.isDisabled("#group-save"),true);
  await p.locator("#group-form").evaluate(f=>f.requestSubmit(document.querySelector("#group-save")));
  assert.equal(posts.length,1);
  await p.click("#group-close");await p.click("#new-group");
  assert.equal(await p.isEnabled("#group-name"),true);
  assert.equal(await p.locator("#group-people input:checked").count(),0);
});

for(const width of [320,1180])test("Older projects and older chats page independently at "+width,async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width});
  user.briefing=true;
  const project=id=>({id,category:"Project",title:"Exercise "+id,lead_id:"eng",
    status:"active",updated_at:now,revision:id});
  let withdrawn=false;
  handlers.briefing=(_,before,job,q)=>{
    if(q.has("item")){
      assert.equal(q.get("item"),"project:1");
      return {...project(1),body:"Original release instructions.",manager_id:"eng"};
    }
    const chat=+(q.get("page")||1),page=+(q.get("project_page")||chat);
    return {retired:[],more_threads:chat===1,more_projects:page===1&&!withdrawn,
      threads:[{thread:"dm:eng",preview:"Conversation "+chat,created_at:now}],
      items:page===1?Array.from({length:60},(_,i)=>project(61-i)):withdrawn?[]:[project(1)]};
  };
  await open("/#activity");
  await p.click("#chat-more");
  await p.waitForSelector("#conversations :text-is('Conversation 2')");
  await p.waitForSelector("#initiatives :text-is('Exercise 61')");
  for(let i=0;i<6;i++)await p.click("#show-more:has-text('Show more')");
  assert.equal(await p.locator("#initiatives article").count(),60);
  await p.click("#show-more:has-text('More projects')");
  await p.click("#initiatives details summary");
  await p.waitForSelector("#initiatives :text-is('Original release instructions.')");
  assert.equal(await p.locator("#initiatives article").count(),1);
  assert.ok((await p.textContent("#conversations")).includes("Conversation 2"));
  await p.click("#chat-back");
  await p.waitForSelector("#conversations :text-is('Conversation 1')");
  assert.ok((await p.textContent("#initiatives")).includes("Original release instructions."));
  await p.click("#project-back");
  await p.waitForSelector("#initiatives :text-is('Exercise 61')");
  for(let i=0;i<7;i++)await p.click("#show-more");
  await p.waitForSelector("#initiatives :text-is('Exercise 1')");
  withdrawn=true;
  await p.clock.fastForward(20000);
  await p.waitForSelector("#initiatives :text-is('Exercise 61')");
  assert.equal(await p.isVisible("#project-back"),false);
  assert.deepEqual(posts,[]);
});

test("All chats discovers older pages, pairs, empty groups and restored replies",async t=>{
  const {p,open,handlers,user}=await portal(t,{width:320});
  user.briefing=true;
  const group={id:7,title:"Discussion",revision:2,members:[]};
  const groupRow={thread:"group:7",title:group.title,preview:"See the link",created_at:now};
  handlers.briefing=(_,before,job,params)=>({
    items:[],retired:[],more_threads:!params.has("kind")&&!params.has("page"),
    threads:params.get("page")==="2"?[groupRow]:params.get("kind")==="pair"?
      [{thread:"pair:dev-1:eng",preview:"Prepare the example",created_at:now}]:
      [{thread:"dm:eng",preview:"Launch",created_at:now}]
  });
  handlers.conversation=thread=>({thread,group,items:[{id:50,member_id:"owner",created_at:now,
    body:"Read “https://example.org/wiki/Concept_(name)” and (https://example.org/extra)."}]});
  await open();await p.click("#team-threads");await p.click("#chat-more");
  await p.click("#conversations button:has-text('Discussion')");
  await p.waitForSelector("#messages .citation");
  assert.deepEqual(await p.locator("#messages .citation").evaluateAll(links=>links.map(a=>a.href)),
     ["https://example.org/wiki/Concept_(name)","https://example.org/extra"]);
  assert.equal(await p.locator("#messages .reply-action").count(),0);
  group.members=["eng"];group.revision++;
  await p.clock.fastForward(4000);await p.waitForSelector("#messages .reply-action");
  assert.equal(await p.textContent("#sector"),"1 member");
  await p.click("#close");await p.click('[data-kind="pair"]');
  await p.waitForSelector("#conversations :text('Prepare the example')");
});

test("An expired upload restarts once, deletion keeps the original message",async t=>{
  const {p,open,handlers,posts}=await portal(t,{width:390});
  const rows=[];let file,first=true;
  handlers.messages=member=>({member,items:rows});
  handlers.upload=req=>{file=req;return {ok:true};};
  handlers.media=()=>({data:file.preview});
  handlers.message=req=>{
    if(first){first=false;return {error:"Upload expired",code:"expired",status:400};}
    rows.push({id:8,member_id:"owner",body:req.body,created_at:now,media:[{id:file.id,mime:file.mime,size:file.size}]});
    return {event_id:8};
  };
  handlers["remove-media"]=()=>{delete rows[0].media;return {ok:true};};
  await open();await p.click("#branches button");await p.fill("#draft","Keep this caption.");
  await pasteMedia(p);await p.waitForSelector(".thumb img[src]");
  await p.click("#post");await p.waitForSelector(".delete-file");
  const sent=posts.filter(p=>p.op==="message");
  assert.equal(sent.length,2);assert.deepEqual(sent[0].body,sent[1].body);
  assert.equal(posts.filter(p=>p.op==="upload").length,2);
  await p.hover(".chat-file");
  p.once("dialog",d=>d.dismiss());await p.click(".delete-file");
  assert.equal(posts.filter(p=>p.op==="remove-media").length,0);
  p.once("dialog",d=>d.accept());await p.click(".delete-file");
  await p.waitForSelector(".chat-file",{state:"detached"});
  assert.deepEqual(posts.filter(p=>p.op==="remove-media").map(p=>p.body),[{id:file.id,event_id:8,confirm:true}]);
  assert.equal(await p.textContent("#messages .answer"),"Keep this caption.");
});

for(const width of [320,1180])test("SSH enrollment verifies before sharing a key and clears it at "+width,async t=>{
  const {p,posts,handlers,inventory}=await resourcesPage(t,{width});
  const slot="server-abcabcabcabcabca";
  const upload=()=>p.setInputFiles("#ssh-key",{name:"fixture.prv",mimeType:"text/plain",buffer:Buffer.from("dummy-file-content")});
  handlers.resource=body=>{
    if(body.action==="identify")return {fingerprint:"SHA256:mock",host_key:"public-fixture"};
    if(body.action==="revoke")delete inventory.servers[slot];
    else inventory.servers[slot]={...inventory.servers[slot],configured:true,online:true,mode:"ssh",
       host:"192.0.2.9",username:"studio",label:body.label,revision:body.revision+1,
       jobs:body.jobs,unit:body.unit,available:body.jobs,last_seen:now};
    return {...inventory,selected:slot};
  };
  await p.selectOption("#server","new");await p.fill("#ssh-label","Testnet RPC");
  await p.fill("#ssh-host","192.0.2.9");await p.fill("#ssh-user","studio");
  await p.fill("#ssh-unit","rpc.service");await upload();
  await p.fill("#ssh-phrase","dummy-passphrase");
  assert.ok(await p.isDisabled("#provider"));
  p.once("dialog",d=>d.dismiss());
  await p.click("#ssh-save");
  await p.waitForSelector("#resource-status:has-text('No login saved')");
  assert.equal(posts.length,1);
  assert.deepEqual(Object.keys(posts[0].body).sort(),["action","host","revision","slot"]);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  p.once("dialog",d=>{assert.match(d.message(),/SHA256:mock/);d.accept();});
  await p.click("#ssh-save");await p.waitForSelector("#server-state:has-text('CPU available')");
  assert.equal(posts[2].body.key,"dummy-file-content");
  assert.equal(await p.inputValue("#server"),slot);
  assert.equal(await p.inputValue("#ssh-key"),"");
  assert.equal(await p.inputValue("#ssh-phrase"),"");
  await p.click("#ssh-open");await p.uncheck("#ssh-jobs");await p.click("#ssh-save");
  await p.waitForSelector("#server-state:has-text('Monitor only')");
  assert.deepEqual(posts[3].body,{slot,revision:1,action:"update",label:"Testnet RPC",unit:"rpc.service",jobs:false});
  p.once("dialog",d=>d.accept());await p.click("#ssh-remove");
  await p.waitForSelector("#resource-status:has-text('disconnected')");
  assert.equal(await p.locator('#server option[value="'+slot+'"]').count(),0);
  await p.selectOption("#server","new");await upload();await p.fill("#ssh-phrase","dummy");
  await p.click("#resources summary");
  assert.equal(await p.inputValue("#ssh-key"),"");
  assert.equal(await p.inputValue("#ssh-phrase"),"");
});

test("Runpod grants are scoped to prepaid compute and separate from Clore",async t=>{
  const {p,posts,handlers,inventory}=await resourcesPage(t,{width:390});
  inventory.compute={enabled:true,runpod:false,revision:3,leases:[],issue:""};
  inventory.providers.runpod={configured:true,revision:2,hint:"…test"};
  handlers.compute=payload=>({...inventory.compute,runpod:payload.action==="allow",revision:payload.revision+1,
                               runpod_limit:payload.budget});
  await p.click("#resource-refresh");await p.waitForSelector("#rent-start");
  assert.equal(await p.isVisible("#currency"),false);
  assert.ok(await p.isDisabled("#rent-start"));
  await p.fill("#compute-budget","3");await p.check("#rent-ok");await p.click("#rent-start");
  await p.waitForSelector("#rent-off");
  assert.deepEqual(posts[0].body,{action:"allow",provider:"runpod",revision:3,key_revision:2,
    currency:"usd",budget:"3",confirm_spend:true});
  await p.click("#rent-off");await p.waitForSelector("#rent-start");
  assert.deepEqual(posts[1].body,{provider:"runpod",revision:4,action:"disable"});
  await p.selectOption("#provider","clore");
  assert.equal(await p.inputValue("#compute-budget"),"");
});

for(const width of [320,1180]){
  test("Hosted browser prompts use the task and clear sign-in values at "+width,async t=>{
    const {p,user,handlers,open,posts}=await portal(t,{width});
    user.briefing=true;
    let prompt={origin:"https://docs.example.invalid",ticket:"a".repeat(64),kind:"browser_origin_access",
      stage:"pending",reason:"Check the current release."};
    const card=()=>({id:4,title:"Check release",lead_id:"dev-1",category:"Task",browser:prompt,
      status:"running",updated_at:now});
    handlers.briefing=()=>({items:[card()],threads:[],retired:[]});
    handlers.browser=()=>{
      prompt=prompt.kind==="browser_origin_access"?{origin:"https://docs.example.invalid",
        ticket:"b".repeat(64),kind:"browser_authentication",stage:"pending",
        fields:{email:{kind:"email",label:"Enter email",required:true},code:{kind:"code",label:"Confirm code",required:true}},
        options:{mail:{label:"Email code",fields:["email"]},auth:{label:"Verification",fields:["code"]}}}:null;
      return {accepted:true};
    };
    await open("/#activity");
    const button=text=>p.getByRole("button",{name:text,exact:true});
    await button("Review website").click();
    assert.match(await p.textContent(".site-request"),/Alex Reed.*docs\.example\.invalid/);
    await button("Later").click();
    assert.equal(posts.length,0);
    await button("Review website").click();await button("Allow site").click();
    await button("Review sign-in").click();
    assert.deepEqual(posts,[{op:"browser",body:{job:4,ticket:"a".repeat(64),decision:"approve"}}]);
    await p.selectOption(".site-request select","mail");
    await p.fill(".site-request input","test@example.invalid");
    await p.selectOption(".site-request select","auth");
    assert.equal(await p.inputValue(".site-request input"),"");
    await p.fill(".site-request input","only-to-provider");
    await p.clock.fastForward(5400);
    assert.equal(await p.inputValue(".site-request input"),"only-to-provider");
    assert.equal(await p.evaluate(()=>document.querySelector(".site-request").scrollWidth<=document.querySelector(".site-request").clientWidth),true);
    await button("Sign in").click();
    await p.waitForSelector(".site-request",{state:"detached"});
    await p.waitForSelector("#initiatives button:has-text('Review sign-in')",{state:"detached"});
    assert.deepEqual(posts[1],{op:"browser",body:{job:4,ticket:"b".repeat(64),decision:"submit",
      method:"auth",fields:{code:"only-to-provider"}}});
    assert.equal(posts.length,2);
    assert.ok(!(await p.content()).includes("only-to-provider"));
  });
}

for(const width of [320,390,1180])test("Briefs load on demand and keep questions editable at "+width,async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width});
  user.briefing=true;
  const project={id:7,category:"Project",lead_id:"eng",title:"Test checkout",status:"active",updated_at:now};
  const item={...project,category:"Case",status:"unanswered"};
  let asked=[],pass=0;
  handlers.briefing=(_a,_b,_c,params)=>{
    const ref=params.get("item");
    if(!ref)return {items:[project,item],threads:[],retired:[],tick:++pass};
    asked.push(ref);
    if(ref==="project:7")return {...project,body:"Brief only",latest:"A newer note",blocker:"Pending example",
      manager_id:"coordinator",work:{id:11,title:"Receipt",body:"Matched twice."}};
    return {...item,criteria:"Two independent checks",next_action:"Check the number."};
  };
  await open("/#activity");
  await p.waitForSelector(".initiative");
  assert.deepEqual(asked,[]);
  const a=p.locator(".initiative").first(),b=p.locator(".initiative").last();
  await a.getByText("Details · Project #7").click();
  await a.getByText("A newer note").waitFor();
  await a.getByText("Matched twice.").waitFor();
  await b.getByText("Details · Case #7").click();
  await b.getByText("Two independent checks").waitFor();
  await p.clock.runFor(11000);
  assert.equal(await a.getByText("Pending example").isVisible(),true);
  assert.deepEqual(asked,["project:7","case:7"]);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await b.getByText("Ask lead").click();
  const draft=await p.inputValue("#draft");
  assert.match(draft,/case #7/);assert.doesNotMatch(draft,/Two independent/);
  await p.fill("#draft","What evidence do we still need?");
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Open project drops withdrawn fields without a new revision at "+width,async t=>{
  const {p,user,handlers,open,posts}=await portal(t,{width});
  user.briefing=true;
  const card={id:7,category:"Project",lead_id:"eng",title:"Documentation",status:"active",updated_at:now,revision:9};
  let loads=0;
  handlers.briefing=(_,before,job,query)=>{
    if(!query.has("item"))return {items:[card],threads:[],retired:[]};
    loads++;
    return {...card,manager_id:"coordinator",body:card.held_fields?"":"Obsolete observation",
      latest:card.held_fields?.includes("latest")?"":"Independent milestone",blocker:"Still waiting on layout."};
  };
  await open("/#activity");
  const project=p.locator(".initiative").first();
  await project.getByText("Details · Project #7").click();
  await project.getByText("Obsolete observation").waitFor();
  card.held_fields=["body"];
  await p.clock.runFor(11000);
  await project.getByText("Independent milestone").waitFor();
  await project.getByText(/evidence changed/).waitFor();
  assert.equal(await project.getByText("Obsolete observation").count(),0);
  card.held_fields=["body","latest"];
  await p.clock.runFor(11000);
  await project.getByText("Still waiting on layout.").waitFor();
  assert.equal(await project.getByText("Independent milestone").count(),0);
  assert.equal(await project.locator("details[open]").count(),1);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  assert.equal(loads,3);
  assert.deepEqual(posts,[]);
});

for(const width of [320,1180])test("Stale and archived filters preserve the chat and the draft at "+width,async t=>{
  const {p,open,handlers,posts,config}=await inboxFixture(t,width);
  let archived=true;
  handlers.inbox=()=>({unread:0,latest:[]});
  handlers.briefing=(_a,_b,_c,params)=>({items:[],retired:[],archived_groups:+archived,stale_groups:1,
    threads:(!archived||params.has("kind"))?[{thread:"group:8",title:"Team checks",preview:"Updates?",stale:true,archived}]:[]});
  handlers.conversation=thread=>({thread,group:{id:8,revision:1,members:["dev-1","eng"],
    changes:[{created_at:now,after_event:4,actor:"eng",action:"checked",members:["dev-1"]}],
    status:{archived,stale:true,waiting:["dev-1"],reason:"No reply yet.",checkpoint:"shown"}},
    items:[{id:4,member_id:"eng",created_at:now-5000,body:"Updates?"}]});
  handlers.group=body=>{archived=false;return {version:config.version,archived:false};};
  await open("/#activity");
  await p.click("#archived-filter");
  await p.waitForSelector("#conversations .stale");
  assert.equal(await p.locator("#conversations .stale").evaluate(b=>b.clientWidth<b.parentElement.clientWidth),true);
  await p.click("#stale-filter");
  await p.locator("#conversations button").click();
  await p.getByText("Sam asked Alex Reed for an update").waitFor();
  assert.match(await p.textContent("#sector"),/Stale.*Archived/);
  assert.equal(await p.locator("#sector").evaluate(b=>b.scrollWidth<=b.clientWidth),true);
  if(!await p.isVisible("#group-status"))await p.click("#profile-toggle");
  await p.getByText(/Waiting for Alex Reed/).waitFor();
  await p.fill("#draft","What is blocked?");
  await p.getByText("Restore group",{exact:true}).click();
  await p.getByText("Archive group",{exact:true}).waitFor();
  assert.equal(await p.inputValue("#draft"),"What is blocked?");
  assert.equal(posts.length,1);
  assert.equal(posts[0].body.checkpoint,"shown");
  assert.equal(posts[0].body.action,"restore_group");
  assert.equal(await p.evaluate(()=>document.querySelector("#detail").scrollWidth<=innerWidth),true);
});

test("A new reply clears obsolete group confirmations",async t=>{
  const {p,open,handlers,config}=await inboxFixture(t,320);
  let archived=false;
  handlers.inbox=()=>({unread:0,latest:[]});
  handlers.briefing=()=>({items:[],retired:[],threads:[{thread:"group:6",title:"Team"}]});
  handlers.conversation=thread=>({thread,group:{id:6,revision:1,members:["dev-1","eng"],
    status:{archived,checkpoint:"shown"}},items:[]});
  handlers.group=()=>{archived=true;return {version:config.version,archived:true};};
  await open("/#activity");
  await p.locator("#conversations button").click();
  await p.waitForSelector("#manage-group");
  if(!await p.isVisible("#group-status"))await p.click("#profile-toggle");
  await p.getByText("Archive group",{exact:true}).click();
  await p.getByText("Restore group",{exact:true}).waitFor();
  assert.match(await p.textContent("#receipt"),/Archived/);
  archived=false;await p.clock.fastForward(4000);
  await p.getByText("Archive group",{exact:true}).waitFor();
  assert.equal(await p.textContent("#receipt"),"");
});

test("Restoring the last group on an older page returns to the groups that remain",async t=>{
  const {p,open,handlers,config}=await inboxFixture(t,320);
  let archived=true;
  handlers.inbox=()=>({unread:0,latest:[]});
  handlers.briefing=(_a,_b,_c,q)=>({items:[],retired:[],archived_groups:archived?129:128,
    more_threads:archived&&!q.has("page"),threads:q.has("page")?
      (archived?[{thread:"group:8",title:"Older room",archived}]:[]):
      [{thread:"group:9",title:"Recent room",archived:true}]});
  handlers.conversation=thread=>({thread,group:{id:8,revision:1,members:["dev-1","eng"],
    status:{archived,checkpoint:"shown"}},items:[]});
  handlers.group=()=>{archived=false;return {version:config.version,archived:false};};
  await open("/#activity");
  await p.click("#archived-filter");
  await p.click("#chat-more");
  await p.locator("#conversations button:has-text('Older room')").click();
  await p.waitForSelector("#manage-group");
  if(!await p.isVisible("#group-status"))await p.click("#profile-toggle");
  await p.getByText("Restore group",{exact:true}).click();
  await p.getByText("Archive group",{exact:true}).waitFor();
  await p.click("#close");
  await p.locator("#conversations button:has-text('Recent room')").waitFor();
  assert.equal(await p.isVisible("#chat-back"),false);
});

for(const width of [320,1180])test("Quiet group selection is independent of Trash at "+width,async t=>{
  const {p,open,handlers,posts}=await inboxFixture(t,width);
  let archived=0;
  handlers.inbox=()=>({unread:0,latest:[]});
  handlers.cleanup=()=>({items:[],deleted:[],quiet:archived?[]:Array.from({length:40},(_,i)=>({
    title:"Same title",group_id:i+1,sender:i?"dev-1":"eng",preview:"Same opening",key:"k"+i}))});
  handlers.group=body=>({archived:archived=body.selected.length});
  await open("/#activity");
  await p.click("#open-inbox");await p.click("#organize>summary");
  await p.getByText("Quiet groups (40)").click();
  assert.equal(await p.getByRole("checkbox",{name:/Group #1 · Sam/}).count(),1);
  assert.equal(await p.getByRole("checkbox",{name:/Group #2 · Alex Reed/}).count(),1);
  await p.getByText("Select all quiet groups").click();
  await p.getByRole("button",{name:"Archive 40 groups"}).click();
  await p.getByText("Archived 40 groups.").waitFor();
  assert.equal(posts.length,1);
  assert.equal(posts[0].op,"group");
  assert.equal(posts[0].body.action,"archive_quiet");
  assert.equal(posts[0].body.selected.length,40);
  assert.equal(await p.evaluate(()=>document.querySelector("#chat-inbox").scrollWidth<=innerWidth),true);
});

for(const width of [320,1180]){
  test("Meet outage locks admission and expires Leave until a current observation "+width,async t=>{
    const {p,user,handlers,posts,open}=await portal(t,{width});
    user.voice=true;
    await p.clock.pauseAt(new Date((now+1)*1000));
    let meet={reference:"old",state:"connected",actions:["leave","rejoin"],ends:now+18};
    const read=handlers.messages=member=>({member,items:[],meet});
    await open();await p.click('[data-member="coordinator"]');
    await p.waitForSelector('#meet-status:has-text("connected")');
    await p.fill("#draft","Keep this private.");
    handlers.messages=()=>({status:503,error:"Unavailable"});
    await p.clock.fastForward(6000);
    await p.waitForSelector('#detail #meet-status:has-text("unconfirmed")');
    assert.equal(await p.isEnabled("#meet-leave"),true);
    assert.equal(await p.isDisabled("#meet-return"),true);
    await p.clock.fastForward(76000);
    await p.waitForSelector("#meet-leave:disabled");
    assert.equal(await p.isDisabled("#call"),true);
    assert.doesNotMatch(await p.innerText("#meet-status"),/connected|left|staying out/i);
    await p.waitForSelector('#alert:has-text("interrupted")');
    meet={...meet,reference:"new",ends:now+360};handlers.messages=read;
    await p.clock.fastForward(5000);
    await p.waitForSelector('#meet-return:enabled');
    assert.equal(await p.innerText("#meet-status"),"Meet · connected");
    meet=null;
    await p.clock.fastForward(5000);
    await p.waitForSelector("#call:enabled");
    assert.ok(await p.isHidden("#meet-bar"));
    assert.equal(await p.inputValue("#draft"),"Keep this private.");
    assert.deepEqual(posts,[]);
  });
  test("Meet keeps a missing Leave receipt visible without carrying the command forward "+width,async t=>{
    const {p,user,handlers,posts,open}=await portal(t,{width});
    user.voice=true;
    let meet={reference:"first",state:"connected",actions:["leave","rejoin"],ends:now+300};
    handlers.messages=member=>({member,items:[],meet});
    handlers.voice=()=>{meet=null;return "drop";};
    await open();await p.click('[data-member="coordinator"]');await p.click("#meet-leave");
    await p.waitForSelector('#detail #meet-warning:has-text("Leave unconfirmed")');
    assert.ok(await p.isHidden("#meet-bar"));
    meet={reference:"different",state:"staying out",actions:["join"],ends:now+600};
    await p.clock.fastForward(5000);
    await p.waitForSelector('#meet-return:text-is("Join")');
    assert.ok(await p.isVisible("#meet-warning"));
    assert.ok(await p.locator("#meet-dismiss").evaluate(button=>{
      const text=document.createRange();
      text.selectNodeContents(button);
      return text.getClientRects().length===1 && button.scrollWidth<=button.clientWidth+1;
    }));
    await p.click("#meet-dismiss");
    assert.ok(await p.isHidden("#meet-warning"));
    assert.deepEqual(posts.map(r=>r.body),[{action:"meet",intent:"leave",member:"coordinator",reference:"first"}]);
  });
  test("A retired member loses Meet and composer actions without losing a private draft "+width,async t=>{
    const {p,user,handlers,config,posts,open}=await portal(t,{width});
    user.voice=true;user.direct_model=config.model;
    handlers.messages=member=>({member,items:[],meet:{reference:"current",state:"staying out",actions:["join"],ends:now+120}});
    await open();await p.click('[data-member="dev-1"]');await p.waitForSelector("#meet-return:enabled");
    await p.fill("#draft","For Alex alone.");
    const snapshot=handlers.snapshot();
    handlers.snapshot=()=>({...snapshot,members:snapshot.members.map(m=>m.id==="dev-1"?{...m,id:"replacement"}:m)});
    await p.clock.fastForward(5100);
    await p.waitForSelector("#former-note");
    await p.clock.fastForward(5100);
    assert.ok(await p.isHidden("#meet-return")&&await p.isHidden("#call")&&await p.isHidden("#direct-mode"));
    assert.ok(await p.isDisabled("#post")&&await p.isVisible("#draft")&&!await p.isEditable("#draft"));
    await p.press("#draft","Enter");
    assert.equal(await p.inputValue("#draft"),"For Alex alone.");
    assert.deepEqual(posts,[]);
    p.once("dialog",d=>d.accept());await p.click("#close");await p.click('[data-member="replacement"]');
    await p.waitForSelector("#meet-return:enabled");
    assert.ok(await p.isEditable("#draft"));assert.equal(await p.inputValue("#draft"),"");
  });
}

test("Mail selector follows hires without server polling or disturbing a scoped draft",async t=>{
  const {p,handlers,reads,posts,code}=await resourcesPage(t,{width:320});
  await p.selectOption("#provider","botsinbox");await p.selectOption("#mail-member","eng");
  const snapshot=handlers.snapshot();
  const resources=reads.filter(x=>x==="resources").length;
  await p.evaluate(()=>window.checkedOption=document.querySelector("#mail-member").selectedOptions[0]);
  await p.clock.fastForward(5100);
  await p.waitForTimeout(75);
  assert.equal(await p.evaluate(()=>window.checkedOption===document.querySelector("#mail-member").selectedOptions[0]),true);
  await p.fill("#compute-key",code);
  handlers.snapshot=()=>({...snapshot,members:[...snapshot.members,{...snapshot.members[2],name:"Rita",id:"new-hire"}]});
  await p.clock.fastForward(5100);
  await p.waitForSelector('#mail-member option[value="new-hire"]',{state:"attached"});
  assert.equal(await p.inputValue("#mail-member"),"eng");
  assert.equal(await p.inputValue("#compute-key"),code);assert.ok(await p.isDisabled("#mail-member"));
  await p.fill("#compute-key","");await p.selectOption("#mail-member","new-hire");
  assert.equal(await p.inputValue("#mail-member"),"new-hire");
  assert.equal(reads.filter(x=>x==="resources").length,resources);assert.deepEqual(posts,[]);
});

async function storyboardPage(t,width){
  const page=await portal(t,{width}),{user,handlers}=page;
  user.briefing=true;
  const media={project_id:3,work_id:19,author:"eng",pin:"d".repeat(64),review_id:0,
    languages:["en"],issues:[],review:"pending"};
  const card={id:3,category:"Project",lead_id:"eng",title:"Drawing the route",status:"active",updated_at:now};
  handlers.briefing=(_a,_b,_c,params)=>params.get("item")
    ?{...card,manager_id:"coordinator",work:{id:19,version:1,title:"Map",body:"Two steps",kind:"storyboard",
      media,story:{language:"en",rights:"original",frames:[{scene:"studio",caption:"Start"}]},
      sources:[{title:"Source",url:"https://syscoin.org"}]}}
    :{items:[{...card,media_revision:[media.pin,media.review_id]}],threads:[],retired:[]};
  return {...page,media};
}

for(const width of [320,1170]){
  test("Storyboard renewal guards drafts and returns to Work without approving at "+width,async t=>{
    const {p,open,user,handlers,posts,media}=await storyboardPage(t,width);
    user.fresh_until=now-1;
    handlers.storyboard=body=>{
      assert.equal(body.action,"approve");
      if(user.fresh_until<now)return {status:428,error:"Sign in again."};
      return {...media,review_id:1,review:"owner"};
    };
    handlers.login=()=>{user.fresh_until=now+300;return user;};
    await open("/#settings");await p.fill("#goal","Unsent project direction");
    await p.click("[data-view=activity]");await p.click(".initiative summary");
    p.once("dialog",d=>d.accept());await p.getByText("Review rights and claims").click();
    const renew=p.locator(".storyboard").getByRole("link",{name:"Confirm with Google"});
    await renew.waitFor();
    assert.equal(await p.locator('a[href*="confirm=1"]:visible').count(),1);
    let warning;
    p.once("dialog",d=>{warning=d.message();return d.dismiss();});await renew.click();
    assert.match(warning,/unsaved edits/);assert.equal(await p.inputValue("#goal"),"Unsent project direction");
    assert.equal(p.url(),origin+"/#activity");assert.equal(posts.length,1);
    p.once("dialog",d=>d.accept());await renew.click();
    await p.waitForSelector("#google button");assert.equal(p.url(),origin+"/signin.html?confirm=1#activity");
    await p.click("#google button");await p.waitForSelector("#activity .initiative");
    assert.equal(p.url(),origin+"/#activity");
    await p.click(".initiative summary");await p.getByText(/Awaiting review/).waitFor();
    assert.deepEqual(posts.map(r=>r.op),["storyboard","nonce","login"]);
    p.once("dialog",d=>d.accept());await p.getByText("Review rights and claims").click();
    await p.getByText(/Owner reviewed/).waitFor();assert.equal(posts.length,4);
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  });

  test("Storyboard export expires on navigation even if Work is reopened at "+width,async t=>{
    const {p,open,posts,handlers,media}=await storyboardPage(t,width);
    const files=[];
    p.on("download",file=>files.push(file.suggestedFilename()));
    let started;
    const packet={language:"en",pin:media.pin,vtt:"WEBVTT\n"};
    handlers.storyboard=body=>{
      assert.equal(body.action,"export");
      return posts.length>2?packet:new Promise(resolve=>started(()=>resolve(packet)));
    };
    await open("/#activity");await p.click(".initiative summary");
    await p.getByLabel("Download format").selectOption("vtt");
    const save=p.locator(".storyboard").getByRole("button",{name:"Download"});
    for(const back of [false,true]){
      const request=new Promise(resolve=>{started=resolve;});
      await save.click();const release=await request;
      await p.click("[data-view=team]");await p.waitForSelector("#team");
      if(back){await p.click("[data-view=activity]");await save.waitFor();}
      release();
      await p.waitForFunction(()=>!document.querySelector(".storyboard .primary").disabled);
      if(!back){await p.click("[data-view=activity]");await save.waitFor();}
      assert.equal(await p.locator(".storyboard [role=status]").textContent(),"");
      assert.deepEqual(files,[]);
    }
    const ready=p.waitForEvent("download");await save.click();await ready;
    assert.deepEqual(files,["lesson-19-v1-dddddddddd-en.vtt"]);assert.equal(posts.length,3);
  });
}

test("Storyboard keeps a completed review after the owner navigates away",async t=>{
  const {p,open,posts,handlers,media}=await storyboardPage(t,390);
  let started;
  const request=new Promise(resolve=>{started=resolve;});
  handlers.storyboard=body=>new Promise(resolve=>{
    assert.equal(body.action,"hold");started(()=>resolve({...media,review_id:1,review:"held"}));
  });
  await open("/#activity");await p.click(".initiative summary");
  p.once("dialog",d=>d.accept());await p.getByText("Hold for correction").click();
  const finish=await request;
  await p.click("[data-view=team]");await p.waitForSelector("#team");
  finish();await p.getByText("Clear hold").waitFor({state:"attached"});
  await p.click("[data-view=activity]");await p.getByText(/On hold · original/).waitFor();
  assert.equal(posts.length,1);
});

for(const width of [320,1180])test("Storyboard captions, review, revising and stale approvals at "+width,async t=>{
  const {p,open,user,handlers,posts}=await portal(t,{width});
  user.briefing=true;
  const m={project_id:7,work_id:11,author:"eng",pin:"b".repeat(64),review_id:0,
    languages:["en","es"],issues:[],review:"pending"};
  const card={id:7,category:"Project",lead_id:"eng",title:"Field notes",status:"active",updated_at:now};
  let held=false;
  handlers.briefing=(_a,_b,_c,params)=>params.get("item")
    ?{...card,manager_id:"coordinator",work:{id:11,version:2,title:"Lesson",body:"Two steps",kind:"storyboard",
      media:{...m,supersedes:9},story:{language:"en",rights:"original",subtitles:{es:["Primero <i>","Después"]},
      frames:[{scene:"studio",caption:"First"},{scene:"outdoors",caption:"Second"}]},
      sources:[{title:"Evidence",url:"https://syscoin.org"}]}}
    :{items:[{...card,media_revision:[m.pin,m.review_id]}],threads:[],retired:[]};
  handlers.storyboard=body=>{
    assert.equal(body.pin,m.pin);assert.equal(body.work_id,11);assert.equal(body.project_id,7);
    assert.equal(body.review_id,m.review_id);
    if(held)return {status:409,error:"Held"};
    if(body.action==="approve"){
      assert.equal(body.rights,true);assert.equal(body.claims,true);
      m.review_id++;m.review="owner";return m;
    }
    assert.equal(body.action,"export");assert.equal(body.language,"es");
    return {svg:'<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"><rect width="640" height="360"/></svg>',
      language:"es",pin:m.pin,duration_ms:8000};
  };
  await open("/#activity");
  await p.click(".initiative summary");
  await p.getByText("First",{exact:true}).waitFor();
  assert.deepEqual(posts,[]);
  await p.getByLabel("Caption language").selectOption("es");
  await p.getByText("Primero <i>").waitFor();
  assert.equal(await p.locator(".storyboard i").count(),0);
  assert.equal(await p.locator(".storyboard .citation").getAttribute("href"),"https://syscoin.org/");
  await p.getByRole("button",{name:"Preview",exact:true}).click();
  await p.locator(".storyboard img").waitFor();
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await p.getByText("Stop preview",{exact:true}).click();
  p.once("dialog",d=>d.dismiss());
  await p.getByText("Review rights and claims").click();
  assert.equal(posts.length,1);
  p.once("dialog",d=>d.accept());
  await p.getByText("Review rights and claims").click();
  await p.getByText(/Owner reviewed/).waitFor();
  await p.clock.runFor(11000);
  await p.getByText("Ask for revision").click();
  assert.match(await p.inputValue("#draft"),/Work #11.*Project #7/);
  assert.equal(posts.length,2);
  await p.fill("#draft","");
  await p.reload();
  await p.click(".initiative summary");
  held=true;
  await p.getByRole("button",{name:"Download",exact:true}).click();
  await p.getByText(/preview expired/).waitFor();
  assert.equal(await p.locator(".storyboard .citation").count(),0);
});

function silence(){
  // 0.2 s at 8 kHz. No audio device, sample assets or real speech.
  const raw=Buffer.alloc(44+3200);
  raw.write("RIFF");raw.writeUInt32LE(raw.length-8,4);raw.write("WAVEfmt ",8);
  raw.writeUInt32LE(16,16);raw.writeUInt16LE(1,20);raw.writeUInt16LE(1,22);
  raw.writeUInt32LE(8000,24);raw.writeUInt32LE(16000,28);raw.writeUInt16LE(2,32);
  raw.writeUInt16LE(16,34);raw.write("data",36);raw.writeUInt32LE(3200,40);
  return {name:"quiet.wav",mimeType:"audio/wav",buffer:raw};
}

for(const [width,video] of [[320,false],[390,true],[1180,false]])test("Native recording opt-in, timeline and reset at "+width,async t=>{
  const {p,open,user,handlers,posts}=await portal(t,{width});
  user.direct_model="gpt-6.3-astra";
  const files=new Map(),rows=[];
  handlers.messages=member=>({member,items:rows});
  handlers.upload=entry=>{files.set(entry.id,entry);return {ok:true};};
  handlers.media=entry=>({data:files.get(entry.id)[entry.part===-1?"preview":"data"]});
  handlers.message=entry=>{
    const {id,mime,size}=files.get(entry.media[0]);
    const info=video?{state:"sampled",duration:0.5,has_audio:true,samples:[{frames:[.05,.3],count:2,audio_start:null}],
      gaps:1,cleanup:"expiry_requested"}:{state:"audio_sent"};
    rows.push({id:8,body:entry.body,member_id:"owner",created_at:now,
      media:[{id,mime,size,analysis:[{...info,actor:"eng"}]}]});
    return {event_id:8};
  };
  await open();await p.click("#branches button");
  if(await p.isVisible("#direct-mode"))await p.uncheck("#direct-now");
  if(video)await pasteMedia(p,true);
  else await p.setInputFiles("#files",silence());
  const toggle=p.locator(".analyze input");
  await toggle.waitFor();assert.equal(await toggle.isChecked(),false);
  p.once("dialog",d=>d.dismiss());await toggle.click();
  assert.equal(await toggle.isChecked(),false);
  let warning;
  p.once("dialog",d=>{warning=d.message();return d.accept();});
  await toggle.click();assert.equal(await toggle.isChecked(),true);
  assert.match(warning,/token costs/);
  if(video)assert.match(warning,/1-hour file expiry/);
  await p.fill("#draft","Where is the marker?");
  await p.click("#post");
  await p.locator(".analysis summary").click();
  assert.equal(posts.filter(x=>x.op==="message").length,1);
  const request=posts.find(x=>x.op==="message").body;
  assert.equal(request.analyze,user.direct_model);
  assert.ok(!request.direct);
  assert.equal(request.media.length,1);
  if(video){
    assert.match(await p.textContent(".analysis summary"),/check deletion/);
    await p.getByText(/0.5s · audio track/).waitFor();
    await p.getByText(/Frames at 0.05s, 0.3s/).waitFor();
    await p.getByText(/No audio confirmed/).waitFor();
    await p.getByText(/Deletion unconfirmed/).waitFor();
  }else{
    assert.equal(files.get(request.media[0]).preview,"");
    assert.equal(posts.filter(x=>x.op==="media").length,0);
    await p.getByText(/Audio sent inline/).waitFor();
    await p.click(".preview.audio-file");
    await p.waitForSelector(".chat-file audio");
    await p.waitForFunction(()=>document.querySelector(".chat-file audio")?.readyState>0);
    assert.equal(posts.filter(x=>x.op==="media").length,1);
  }
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await p.setInputFiles("#files",silence());
  assert.equal(await toggle.isChecked(),false);
});

test("Recording stays private unless the owner chooses the original on this exact message",async t=>{
  const {p,open,handlers,posts,user}=await portal(t);
  user.direct_model="gpt-6.3-astra";
  handlers.message=()=>({event_id:6});handlers.upload=()=>({ok:true});
  await open();await p.click("#branches button");
  if(await p.isVisible("#direct-mode"))await p.uncheck("#direct-now");
  await p.setInputFiles("#files",silence());
  p.once("dialog",d=>d.accept());await p.click(".analyze input");
  await p.setInputFiles("#files",silence());
  assert.equal(await p.locator(".analyze").count(),0);
  await p.locator(".thumb .remove").last().click();
  assert.equal(await p.isChecked(".analyze input"),false);
  await p.click("#post");
  await p.waitForSelector("#attachments",{state:"hidden"});
  assert.ok(!Object.hasOwn(posts.find(x=>x.op==="message").body,"analyze"));
});

test("Native recording consent expires when the group audience changes",async t=>{
  const {p,user,open,handlers,posts}=await portal(t,{width:390});
  user.briefing=true;
  user.direct_model="gpt-6.3-astra";
  let revision=2;
  handlers.briefing=()=>({items:[],threads:[{thread:"group:4",title:"Launch",preview:"Notes",created_at:now}],retired:[]});
  handlers.conversation=thread=>({thread,group:{id:4,revision,members:revision===2?["eng"]:["eng","dev-1"]},items:[]});
  handlers.upload=()=>({ok:true});handlers["group-message"]=()=>({id:6});
  await open("/#activity");await p.click("#conversations button");await p.fill("#draft","Listen here.");
  await p.setInputFiles("#files",silence());
  p.once("dialog",d=>d.accept());await p.click(".analyze input");
  assert.equal(await p.isChecked(".analyze input"),true);
  revision=3;await p.clock.fastForward(4000);await p.waitForSelector("#audience");
  assert.equal(await p.isDisabled("#post"),true);
  p.once("dialog",d=>d.accept());await p.click("#audience");
  assert.equal(await p.isChecked(".analyze input"),false);
  assert.match(await p.textContent("#receipt"),/analysis reset/);
  await p.click("#post");await p.waitForSelector("#receipt:has-text('Saved')");
  const request=posts.find(x=>x.op==="group-message");
  assert.equal(request.body.revision,3);
  assert.equal(request.body.analyze,undefined);
});

for(const width of [320,1180])test("Team session caps keep zero and shared balances distinct at "+width,async t=>{
  const {p,config,handlers,posts,open}=await portal(t,{width});
  config.sessions={revision:4,daily:0,reserved:0,active:0,team_caps:{},teams:{}};
  handlers.sessions=body=>{
    config.sessions={revision:body.revision+1,daily:body.daily,active:0,reserved:175,
      team_caps:body.team_caps||{},teams:{
        engineering:{reserved:175,remaining:body.daily?75:0,models:{
          "test-model":{reported:0,unknown:1,inputs:135,outputs:0,usage_unknown:1}}},
        marketing:{reserved:0,remaining:0,models:{}},
        studio:{reserved:0,remaining:body.daily?400:0,models:{}}}};
    return config.sessions;
  };
  await open("/#settings");await p.click("#managed > summary");
  await p.fill("#managed-budget","5.75");await p.click("#managed-cap-summary");
  assert.equal(await p.locator("#managed-fields input").count(),5);
  for(const value of ["5.76","-1","2.345","1e2"," "]){
    await p.fill("#managed-cap-engineering",value);
    assert.ok(await p.isDisabled("#managed-enable"));
    assert.ok(await p.isVisible("#managed-cap-error"));
  }
  await p.fill("#managed-cap-engineering","2.5");
  await p.fill("#managed-cap-marketing","0");
  assert.equal(posts.length,0);
  await p.click("#managed-cap-summary");
  assert.match(await p.textContent("#managed-cap-summary"),/2/);
  let prompt;
  p.once("dialog",dialog=>{prompt=dialog.message();return dialog.accept();});
  await p.click("#managed-enable");
  await p.waitForSelector("#managed-disable");
  assert.match(prompt,/Engineering · \$2\.50\nMarketing · \$0\.00/);
  assert.deepEqual(posts[0],{op:"sessions",body:{model:config.model,key_revision:3,revision:4,
    daily:575,team_caps:{engineering:250,marketing:0},confirm_spend:true}});
  await p.click("#managed-breakdown summary");
  const lines=await p.textContent("#managed-totals");
  assert.match(lines,/Engineering.*\$2.50 limit.*\$1.75 reserved.*\$0.75 available/);
  assert.match(lines,/test-model.*\$0.00 reported.*1 unconfirmed.*135 input tokens.*0 output tokens/);
  assert.match(lines,/Marketing.*\$0.00 limit/);
  assert.match(lines,/Studio.*Shared.*\$4.00 available/);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await p.click("#managed-disable");await p.waitForSelector("#managed-enable");
  assert.deepEqual(posts[1],{op:"sessions",body:{revision:5,daily:0}});
  assert.equal(await p.inputValue("#managed-budget"),"");
  assert.equal(await p.inputValue("#managed-cap-marketing"),"0.00");
  assert.match(await p.textContent("#managed-totals"),/\$1.75 reserved/);
  assert.equal(posts.length,2);
});

function extraModels(){
  return {revision:"a".repeat(64),active:[],choices:[
    {id:"openai:test-plus",provider:"openai",model:"test-plus",sectors:["engineering"],
     actors:[],efforts:["low","medium","high","xhigh"],member:true},
    {id:"lab:private-check",provider:"lab",model:"private-check",sectors:[],
     actors:["dev-1"],efforts:["low","medium"],member:false}
  ]};
}

test("Extra model options separate proposals from current grants",async()=>{
  const {modelOptions}=await import("../portal/access.js");
  const spec=extraModels(), config={enabled:true,authorized:true,inference_routes:spec};
  assert.deepEqual(modelOptions({}),[]);
  assert.deepEqual(modelOptions(config),[]);
  spec.active=["removed:archive",spec.choices[1].id];
  assert.deepEqual(modelOptions(config),[spec.choices[1]]);
  assert.deepEqual(modelOptions({...config,authorized:false}),[]);
  assert.deepEqual(modelOptions({...config,enabled:false}),spec.choices);
  assert.deepEqual(modelOptions({...config,inference_routes:{...spec,revision:""}}),[]);
  assert.deepEqual(modelOptions({...config,inference_routes:{...spec,choices:[]}}),[]);
});

for(const width of [320,390,1180])test("Extra models require opt-in and stop clears the grant at "+width,async t=>{
  const {p,open,config,posts,handlers}=await routed(t,{width});
  const spec=config.inference_routes=extraModels();
  config.staffing=false;
  handlers.control=body=>{
    config.enabled=config.authorized=body.action==="start";
    config.version++;
    spec.active=body.inference_routes?.routes||[];
    return {ok:true};
  };
  await open("/#settings");
  assert.equal(await p.isVisible("#model-choices"),false);
  await p.click("#model-options summary");
  const panel=p.locator("#model-options");
  const check=panel.getByRole("checkbox",{name:/lab.*private-check.*Alex Reed.*Private checks only/});
  const plus=panel.getByRole("checkbox",{name:/OpenAI.*test-plus.*Engineering.*reviewed upgrades/});
  assert.equal(await panel.locator(":checked").count(),0);
  assert.equal(await plus.isVisible(),true);
  assert.equal(await panel.evaluate(e=>e.scrollWidth<=e.clientWidth),true);
  await p.fill("#goal","Review notes");
  await p.fill("#limit","25");
  await p.check("#confirm");
  await check.check();
  assert.equal(await p.isChecked("#confirm"),false);
  assert.equal(await p.textContent("#model-state"),"1 selected");
  await p.check("#confirm");
  await plus.check();
  await plus.uncheck();
  assert.equal(await p.isChecked("#confirm"),false);
  await p.click("#go");
  assert.deepEqual(posts,[]);
  await p.check("#confirm");
  const poll=p.waitForResponse(r=>r.url().includes("op=settings"));
  await p.clock.fastForward(5100);await (await poll).finished();
  assert.equal(await check.isChecked(),true);
  assert.equal(await p.isChecked("#confirm"),true);
  await p.click("#go");
  await p.waitForSelector("#stop:enabled");
  assert.equal(await p.textContent("#model-state"),"1 active");
  assert.equal(await panel.locator("input").count(),0);
  assert.match(await panel.textContent(),/private-check/);
  assert.doesNotMatch(await panel.textContent(),/test-plus/);
  assert.deepEqual(posts,[{op:"control",body:{action:"start",request_id:posts[0].body.request_id,
    version:7,model:"test-model",key_revision:3,confirm_spend:true,goal:"Review notes",budget:25,
    staffing:false,concurrency:2,inference_routes:{revision:spec.revision,routes:["lab:private-check"]}}}]);
  await p.click("#stop");
  await p.waitForSelector("#go:enabled");
  assert.equal(await panel.locator("input").count(),2);
  assert.equal(await panel.locator(":checked").count(),0);
  assert.equal(await p.isChecked("#confirm"),false);
  assert.deepEqual(posts[1],{op:"control",body:{action:"stop",request_id:posts[1].body.request_id,version:8}});
  await p.fill("#goal","Review notes");
  await p.fill("#limit","25");
  await p.check("#confirm");
  await p.click("#go");
  await p.waitForSelector("#stop:enabled");
  assert.equal(await panel.isVisible(),false);
  assert.equal(posts.length,3);
  assert.equal("inference_routes" in posts[2].body,false);
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
});

test("Extra models are absent by default and a changed catalog clears both draft choices and consent",async t=>{
  const {p,open,config,posts,handlers}=await routed(t,{width:390});
  await open("/#settings");
  assert.equal(await p.isVisible("#model-options"),false);
  await p.fill("#goal","Keep this direction");
  await p.fill("#limit","9");
  await p.check("#confirm");
  const spec=config.inference_routes=extraModels();
  await p.clock.fastForward(5100);
  await p.click("#model-options summary");
  assert.equal(await p.isChecked("#confirm"),false);
  const choices=p.locator("#model-choices input");
  await choices.first().check();
  await choices.last().check();
  await p.check("#confirm");
  handlers.control=()=>{
    spec.revision="b".repeat(64);
    return {status:409,error:"Review the updated model choices."};
  };
  await p.click("#go");
  await p.waitForSelector("#go:enabled");
  assert.equal(posts.length,1);
  assert.deepEqual(posts[0].body.inference_routes,{revision:"a".repeat(64),routes:spec.choices.map(r=>r.id)});
  assert.equal(await p.isChecked("#confirm"),false);
  assert.equal(await p.locator("#model-choices :checked").count(),0);
  assert.equal(await p.inputValue("#limit"),"9");
  assert.equal(await p.inputValue("#goal"),"Keep this direction");
  await choices.last().check();
  await p.check("#confirm");
  handlers["save-key"]({slot:"engineering",value:key+"1111"});
  await p.clock.fastForward(5100);
  await p.waitForSelector("#model:has-text('2 keys saved')");
  assert.equal(await p.isChecked("#confirm"),false);
  assert.equal(await p.locator("#model-choices :checked").count(),0);
  await choices.first().check();
  await p.check("#confirm");
  delete config.inference_routes;
  await p.clock.fastForward(5100);
  await p.waitForSelector("#model-options",{state:"hidden"});
  assert.equal(await p.isChecked("#confirm"),false);
  assert.equal(await choices.count(),0);
  assert.equal(posts.length,1);
});

test("Extra models survive a lost Start acknowledgement but cannot repeat a request by polling",async t=>{
  const {p,open,config,posts,handlers}=await portal(t);
  const spec=config.inference_routes=extraModels();
  handlers.control=()=>"drop";
  await open("/#settings");
  await p.click("#model-options summary");
  await p.fill("#goal","Check pricing");
  await p.fill("#limit","20");
  await p.check("#model-choices input:first-child[value='openai:test-plus']");
  await p.check("#confirm");
  await p.click("#go");
  await p.waitForSelector("#alert");
  await p.waitForSelector("#go:enabled");
  await p.clock.fastForward(5100);
  assert.equal(posts.length,1);
  assert.equal(await p.textContent("#model-state"),"1 selected");
  handlers.control=body=>{
    config.enabled=config.authorized=true;
    config.version++;
    spec.active=body.inference_routes.routes;
    return {ok:true};
  };
  await p.click("#go");
  await p.waitForSelector("#stop:enabled");
  assert.deepEqual(posts,[posts[0],posts[0]]);
  assert.equal(await p.textContent("#model-state"),"1 active");
});

for(const matches of [true,false])test("Lost Start checks the actual grant, matching = "+matches,async t=>{
  const {p,open,config,posts,handlers}=await portal(t);
  const spec=config.inference_routes=extraModels();
  handlers.control=body=>{
    Object.assign(config,{enabled:true,authorized:true,version:body.version+1,goal:body.goal,budget:body.budget});
    spec.active=[spec.choices[matches?0:1].id];
    return "drop";
  };
  await open("/#settings");
  await p.click("#model-options summary");
  await p.fill("#goal","Check pricing");
  await p.fill("#limit","20");
  await p.check("#model-choices input[value='openai:test-plus']");
  await p.check("#confirm");
  await p.click("#go");
  await p.waitForSelector("#stop:enabled");
  assert.match(await p.textContent("#alert"),matches?/enabled with the settings you selected/:/different settings/);
  await p.clock.fastForward(11000);
  assert.equal(posts.length,1);
  assert.equal(await p.inputValue("#goal"),"Check pricing");
});

test("Extra model drafts expire on stale settings or authentication and never appear for viewers",async t=>{
  const {p,open,config,user,posts,handlers}=await portal(t);
  config.inference_routes=extraModels();
  await open("/#settings");
  await p.click("#model-options summary");
  const choices=p.locator("#model-choices input");
  await choices.first().check();
  await p.check("#confirm");
  handlers.settings=()=>"drop";
  await p.clock.fastForward(5100);
  await p.waitForSelector("#model-options",{state:"hidden"});
  assert.equal(await p.isChecked("#confirm"),false);
  assert.equal(await p.isDisabled("#go"),true);
  handlers.settings=()=>config;
  await p.clock.fastForward(5100);
  await p.click("#model-options summary");
  assert.equal(await p.locator("#model-choices :checked").count(),0);
  await choices.last().check();
  await p.check("#confirm");
  user.fresh_until=now;
  await p.clock.fastForward(5100);
  await p.waitForSelector("#reauth");
  assert.equal(await choices.last().isDisabled(),true);
  assert.equal(await choices.last().isChecked(),false);
  assert.equal(await p.isChecked("#confirm"),false);
  assert.deepEqual(posts,[]);
  const viewer=await portal(t,{role:"viewer"});
  viewer.config.inference_routes=extraModels();
  await viewer.open("/#settings");
  assert.equal(await viewer.p.isVisible("#model-options"),false);
  assert.equal(viewer.reads.includes("settings"),false);
});

for(const width of [320,1180])test("Storyboard hold clearance and reassigned correction at "+width,async t=>{
  const {p,open,user,handlers,posts}=await portal(t,{width});
  user.briefing=true;
  const m={project_id:5,work_id:9,author:"eng",pin:"e".repeat(64),review_id:3,
    languages:["en"],issues:[],review:"owner"};
  const card={id:5,category:"Project",lead_id:"dev-1",title:"Installation",status:"active",updated_at:now};
  handlers.briefing=(_a,_b,_c,params)=>params.get("item")
    ?{...card,manager_id:"coordinator",work:{id:9,version:1,title:"Lesson",body:"First steps",kind:"storyboard",
      media:{...m},story:{language:"en",rights:"original",frames:[{scene:"studio",caption:"Setup"},
        {scene:"outdoors",caption:"Check"}]},sources:[{title:"Guide",url:"https://syscoin.org"}]}}
    :{items:[{...card,media_revision:[m.pin,m.review_id]}],threads:[],retired:[]};
  handlers.storyboard=body=>{
    assert.deepEqual(body,{project_id:5,work_id:9,pin:m.pin,review_id:m.review_id,
      action:m.review==="owner"?"hold":"release"});
    m.review_id++;m.review=body.action==="hold"?"held":"pending";
    return m;
  };
  await open("/#activity");
  await p.click(".initiative summary");
  let question;
  p.once("dialog",d=>{question=d.message();return d.accept();});
  await p.getByText("Hold for correction").click();
  await p.getByText(/On hold · original/).waitFor();
  assert.match(question,/Work #9 in every project/);
  assert.equal(await p.getByText("Review rights and claims").count(),0);
  p.once("dialog",d=>d.dismiss());
  await p.getByText("Clear hold").click();
  assert.equal(posts.length,1);
  p.once("dialog",d=>{question=d.message();return d.accept();});
  await p.getByText("Clear hold").click();
  await p.getByText(/Awaiting review · original/).waitFor();
  assert.match(question,/Each project will need a new review/);
  await p.getByText("Review rights and claims").waitFor();
  await p.getByText("Ask for revision").click();
  assert.equal(await p.textContent("#person"),"Alex Reed");
  assert.match(await p.inputValue("#draft"),/your own.*Work #9.*Project #5.*citations/);
  assert.deepEqual(posts.map(row=>row.body.action),["hold","release"]);
});

for(const width of [320,1180])test("Saved allowance survives team Stop and exposes uncertain cost at "+width,async t=>{
  const {p,config,handlers,user,open,posts}=await portal(t,{width});
  config.sessions={revision:8,daily:500,reserved:210,active:0,teams:{
    studio:{reserved:210,remaining:290,reported:null,unknown:1,models:{"example":{unknown:1}}}
  }};
  handlers.sessions=body=>{
    config.sessions={...config.sessions,revision:9,daily:body.daily};
    return config.sessions;
  };
  await open("/#settings");
  const panel=p.locator("#managed");
  assert.equal(await panel.getAttribute("open"),null);
  assert.equal(await p.textContent("#managed-state"),"Allowance saved");
  assert.match(await p.innerText("#managed-status"),/\$5\.00 per rolling 24 hours.*Team stopped/);
  assert.match(await p.innerText("#managed-reserve"),/\$2\.10 reserved · 1 unconfirmed cost/);
  assert.ok(await p.isVisible("#managed-disable"));
  assert.ok(await p.isHidden("#managed-form"));
  config.enabled=true;config.authorized=true;config.version++;
  await p.clock.fastForward(6000);
  await p.getByText(/Members decide when to request/).waitFor();
  config.sessions.model="old-model";config.version++;
  await p.clock.fastForward(6000);
  await p.getByText(/Model changed.*Stop managed sessions.*new model/).waitFor();
  assert.ok(await p.isEnabled("#managed-disable"));
  config.sessions.model=config.model;config.version++;
  assert.equal(posts.length,0);
  config.sessions.reserved=575;
  config.sessions.teams.studio.reserved=575;
  await p.clock.fastForward(6000);
  await p.getByText(/Above allowance/).waitFor();
  assert.match(await p.innerText("#managed-status"),/fully reserved/);
  config.enabled=false;config.authorized=false;config.version++;
  config.worker_online=false;user.fresh_until=now-1;
  await p.clock.fastForward(6000);
  await p.getByText(/Team stopped. Applies on the next start/).waitFor();
  assert.equal(posts.length,0);
  assert.ok(await p.isEnabled("#managed-disable"));
  await p.click("#managed-disable");
  await p.locator("#managed-state").getByText("Off",{exact:true}).waitFor();
  assert.deepEqual(posts,[{op:"sessions",body:{daily:0,revision:8}}]);
  assert.match(await p.innerText("#managed-reserve"),/\$5\.75 reserved · 1 unconfirmed cost/);
  assert.equal(await panel.getAttribute("open"),null);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
});

test("A different team cap does not confirm a lost allowance update",async t=>{
  const {p,config,open,handlers,posts}=await portal(t,{width:320});
  config.sessions={revision:3,daily:0,reserved:0,active:0,teams:{}};
  handlers.sessions=body=>{
    Object.assign(config.sessions,{revision:4,daily:body.daily,team_caps:{marketing:1}});
    return "drop";
  };
  await open("/#settings");await p.click("#managed-details");
  await p.fill("#managed-budget","3");await p.click("#managed-cap-summary");
  await p.fill("#managed-cap-marketing","0");
  p.once("dialog",d=>d.accept());await p.click("#managed-enable");
  await p.waitForSelector("#managed-disable");
  assert.equal(posts[0].body.team_caps.marketing,0);
  assert.match(await p.innerText("#alert"),/session allowance changed/);
});

test("Managed allowance keeps fresh owner, key and heartbeat gates without per-task prompts",async t=>{
  const {p,config,user,open,handlers,posts}=await portal(t,{width:390});
  config.sessions={revision:0,daily:0,reserved:0,active:0,teams:{}};
  user.fresh_until=now-1;
  await open("/#settings");await p.click("#managed-details");
  await p.fill("#managed-budget","25");
  assert.ok(await p.isDisabled("#managed-enable"));
  assert.match(await p.innerText("#managed-status"),/Confirm with Google/);
  user.fresh_until=now+300;config.worker_online=false;
  await p.clock.fastForward(6000);
  await p.getByText(/Connect the worker to enable sessions/).waitFor();
  assert.ok(await p.isDisabled("#managed-enable"));
  config.worker_online=true;config.key.configured=false;
  await p.clock.fastForward(6000);
  await p.getByText(/Save a default key to enable sessions/).waitFor();
  assert.ok(await p.isDisabled("#managed-enable"));
  config.key.configured=true;
  await p.clock.fastForward(6000);
  await p.waitForFunction(()=>!document.querySelector("#managed-enable").disabled);
  for(const value of ["0","0.00","0.001","-5","1e3","100000.01",""]){
    await p.fill("#managed-budget",value);
    assert.ok(await p.isDisabled("#managed-enable"));
  }
  assert.match(await p.innerText("#managed"),/Browser access and sign-ins need separate approval in Work/);
  assert.equal(posts.length,0);
  handlers.sessions=data=>{
    config.sessions={...config.sessions,daily:data.daily,revision:1};
    return "drop";
  };
  await p.fill("#managed-budget","0.01");
  let prompts=0;
  p.on("dialog",dialog=>{prompts++;return dialog.accept();});
  await p.click("#managed-enable");
  await p.locator("#managed-disable").waitFor();
  await p.clock.fastForward(12000);
  assert.equal(prompts,1);
  assert.deepEqual(posts,[{op:"sessions",body:{daily:1,confirm_spend:true,key_revision:3,revision:0,model:config.model}}]);
  assert.equal(await p.textContent("#managed-state"),"Allowance saved");
  assert.match(await p.textContent("#alert"),/saved session allowance matches/);
  assert.ok(await p.isHidden("#managed-form"));
});

test("Managed allowance keeps failed approvals off and respects exhausted team limits",async t=>{
  const {p,config,handlers,posts,open}=await portal(t,{width:320});
  config.sessions={revision:1,daily:0,reserved:0,teams:{}};
  handlers.sessions=()=>{
    config.sessions.revision=2;
    return {status:409,error:"Review the current provider settings."};
  };
  await open("/#settings");await p.click("#managed-details");
  await p.fill("#managed-budget","12.00");
  p.once("dialog",dialog=>dialog.accept());
  await p.click("#managed-enable");
  await p.getByText("Review the current provider settings.").waitFor();
  await p.clock.fastForward(6000);
  assert.equal(await p.textContent("#managed-state"),"Off");
  assert.ok(await p.isHidden("#managed-disable"));
  assert.equal(posts.length,1);
  config.enabled=true;config.authorized=true;config.version++;
  const teams=Object.fromEntries(["studio","engineering","community","marketing","developers"]
    .map(team=>[team,{remaining:0,reserved:0,models:{}}]));
  config.sessions={revision:3,daily:1200,reserved:0,teams};
  await p.clock.fastForward(6000);
  await p.getByText(/No team has spending room/).waitFor();
  assert.equal(posts.length,1);
  assert.ok(await p.isVisible("#managed-disable"));
});
