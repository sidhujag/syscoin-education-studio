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
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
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
        assert.match(url.pathname,/^\/(index\.html|signin\.html|app\.js|signin\.js|style\.css|syscoin\.svg)?$/);
        const rules=headers.filter(rule=>new RegExp("^"+rule.source+"$").test(url.pathname));
        return route.fulfill({path:path.join(__dirname,"../portal",url.pathname==="/"?"index.html":url.pathname),
          headers:Object.fromEntries(rules.flatMap(rule=>rule.headers.map(h=>[h.key,h.value])))});
      }
      const op=url.searchParams.get("op"),member=url.searchParams.get("member");
      const read=["session","snapshot","messages","settings"].includes(op);
      const expected=op==="messages"?["op","member"]:["op"];
      if(op==="messages"&&url.searchParams.has("before")) {
        expected.push("before");assert.match(url.searchParams.get("before"),/^[1-9][0-9]{0,17}$/);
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
      const reply=await handlers[op](read?member:body,url.searchParams.get("before"));
      if(reply==="drop")return route.abort();
      return route.fulfill({json:reply.error?{error:reply.error}:reply,status:reply.error?reply.status:200});
    }catch(e){errors.push(e.message);return route.abort();}
  });
  async function open(page="/"){
    await p.goto(origin+page);
    await p.locator(page.startsWith("/signin")?"#google button":page==="/#settings"&&role==="owner"?"#model:not(:empty)":"#workspace").waitFor();
  }
  return {p,open,user,config,handlers,reads,posts,scripts};
}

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
