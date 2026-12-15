// Full owner shell with intercepted local assets and synthetic responses only.
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
const origin="http://localhost:39879";
const resource="/api/private/organization";
const question={id:53,member_id:"sam",name:"Sam",created_at:1800000000,kind:"question",
  title:"Which example?",body:"Short or long?",with_aster:false,can_delegate:true};
const event={id:42,member_id:"sam",title:"First sketch",created_at:1799999900,body:"Use the short one.",action:"resolve"};
const button=(p,name)=>p.getByRole("button",{name,exact:true});
const toggle=p=>p.getByRole("switch",{name:"Let Aster handle routine questions"});
const draft=p=>p.getByRole("textbox",{name:"Reply to Sam"});
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(async()=>browser?.close());

async function app(t,initial={},width=1024) {
  const p=await browser.newPage({viewport:{width,height:780},isMobile:width<500,hasTouch:width<500,
    serviceWorkers:"block"});
  p.setDefaultTimeout(3500);
  const data={members:[{id:"coordinator",name:"Aster Venn"},{id:"sam",name:"Sam"}],
    config:{version:3,enabled:false,epoch:2},now:1800000100,provider:"codex",metrics:{decisions:1},
    usage:{calls:0,input_tokens:0,output_tokens:0},activity:[],decisions:[{...question}],
    delegation:{enabled:true,waiting:0,history:[]},...initial};
  const errors=[],sent=[],network={signed:true};
  p.on("pageerror",e=>errors.push(e.message));
  t.after(async()=>{await p.close();assert.deepEqual(errors,[]);});
  await p.route("**/*",async route=>{
    const r=route.request(),u=new URL(r.url());
    if (u.origin===origin && r.method()==="GET") {
      if (u.pathname==="/api/private/owner/session") return route.fulfill({json:{authenticated:network.signed}});
      if (u.pathname===resource) return network.offline?route.abort():route.fulfill({json:data});
      const file=u.pathname==="/organization/"?"organization.html":u.pathname.slice(1);
      if (/^(?:(?:organization|org-[a-z-]+|attention)\.(?:css|html|js)|syscoin-mark\.svg)$/.test(file))
        return route.fulfill({path:path.resolve(__dirname,"../web",file)});
    }
    if (u.origin===origin && r.method()==="POST") {
      if (u.pathname==="/api/private/owner/logout") {
        network.signed=false;
        return route.fulfill({json:{ok:true}});
      }
      if (u.pathname===resource) {
        const command=r.postDataJSON();
        sent.push(command);
        if (network.receive) return network.receive(route,command);
        if (command.action==="delegate_decisions") {
          data.delegation.enabled=command.enabled;
          data.config.version++;
        } else if (command.action==="delegate_decision") {
          data.decisions.find(i=>i.id===command.event_id).with_aster=true;
          data.delegation.waiting++;
          data.metrics.decisions--;
        } else if (command.action==="resolve") {
          data.decisions=data.decisions.filter(i=>i.id!==command.event_id);
        }
        return route.fulfill({json:{ok:true,event_id:command.event_id,version:data.config.version}});
      }
    }
    errors.push(r.method()+" "+r.url());
    return route.abort();
  });
  const refresh=async(action=()=>button(p,"Refresh").click())=>{
    const response=p.waitForResponse(r=>r.url()===origin+resource && r.request().method()==="GET");
    await action();
    await (await response).finished();
    await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
  };
  await refresh(()=>p.goto(origin+"/organization/?view=decisions"));
  return {p,data,network,sent,refresh};
}

test("An older owner view keeps manual replies and dismissals without delegation controls",async t=>{
  const {p,sent,refresh}=await app(t,{delegation:undefined,decisions:[question,{...question,id:54,member_id:"gone"}]});
  assert.equal(await toggle(p).count(),0);
  assert.ok(await p.locator("#decision-scope").isVisible());
  assert.equal(await button(p,"Ask Aster").count(),0);
  await draft(p).fill("Short.");
  await refresh(()=>button(p,"Send decision").click());
  await refresh(()=>button(p,"Dismiss").click());
  assert.deepEqual(sent.map(({event_id,body})=>[event_id,body]),[[53,"Short."],[54,""]]);
  assert.match(await p.locator("#questions").innerText(),/Nothing needs/);
});

test("Versioned delegation confirms a lost response and never reuses it on a later toggle",async t=>{
  const {p,data,network,sent,refresh}=await app(t,{delegation:{enabled:false,waiting:0,history:[]}});
  assert.match(await p.locator("#delegation-policy").innerText(),/regular turns.*existing budget.*merges, spending, publishing or live changes/);
  assert.match(await p.locator("#delegation-policy").innerText(),/accept eligible briefs for private use.*existing reviews/);
  assert.equal(await button(p,"Ask Aster").count(),0);
  await toggle(p).evaluate(el=>el.click());
  assert.deepEqual(sent,[]);
  network.receive=route=>{
    data.delegation.enabled=true;
    data.config.version++;
    return route.abort();
  };
  await refresh(()=>toggle(p).click());
  assert.equal(await toggle(p).getAttribute("aria-checked"),"true");
  assert.equal(await p.locator("#delegation-feedback").innerText(),"");
  network.receive=null;
  await refresh(()=>toggle(p).click());
  await refresh(()=>toggle(p).click());
  assert.deepEqual(sent.map(({action,enabled,version})=>[action,enabled,version]),[
    ["delegate_decisions",true,3],["delegate_decisions",false,4],["delegate_decisions",true,5]]);
  assert.equal(new Set(sent.map(r=>r.request_id)).size,3);
});

test("Interrupted delegation retries the same request and a held key cannot reverse another tab",async t=>{
  const {p,data,network,sent,refresh}=await app(t);
  network.receive=route=>route.abort();
  await refresh(()=>toggle(p).click());
  assert.match(await p.locator("#delegation-feedback").innerText(),/interrupted/);
  assert.equal(await toggle(p).getAttribute("aria-checked"),"true");
  network.receive=null;
  await refresh(()=>toggle(p).click());
  assert.deepEqual(sent[0],sent[1]);
  await toggle(p).focus();
  await p.keyboard.down("Space");
  data.delegation.enabled=true;
  data.config.version++;
  await refresh(()=>p.evaluate(()=>document.dispatchEvent(new Event("visibilitychange"))));
  await p.keyboard.up("Space");
  assert.equal(sent.length,2);
  assert.equal(await toggle(p).getAttribute("aria-checked"),"true");
});

test("Aster gets only the question ID. Escalation and owner override keep the draft intact",async t=>{
  const {p,data,sent,refresh}=await app(t);
  const reply="Unfinished private reply";
  await draft(p).fill(reply);
  await refresh(()=>button(p,"Ask Aster").click());
  assert.deepEqual(sent,[{action:"delegate_decision",event_id:53,version:3,request_id:sent[0].request_id}]);
  assert.equal(await draft(p).inputValue(),reply);
  assert.ok(await button(p,"Dismiss").isEnabled());
  assert.ok(await button(p,"Send decision").isEnabled());
  assert.equal(await button(p,"Ask Aster").count(),0);
  assert.ok(await p.locator("#badge").isHidden());
  assert.match(await p.locator("#delegation-count").innerText(),/1 with Aster/);
  assert.equal(await p.locator("#questions .decision-owner").innerText(),"With Aster");
  data.decisions=[{...question,with_aster:false,escalation:"You decide whether to merge."}];
  data.metrics.decisions=1;
  data.delegation.waiting=0;
  await refresh();
  assert.match(await p.locator("#questions").innerText(),/You decide whether to merge/);
  assert.equal(await button(p,"Ask Aster").count(),0);
  assert.equal(await draft(p).inputValue(),reply);
  assert.equal(await p.locator("#badge").innerText(),"1");
  await refresh(()=>button(p,"Send decision").click());
  assert.equal(sent[1].body,reply);
  assert.equal(sent[1].event_id,53);
});

for (const choice of ["Send decision","Dismiss"]) test("Owner can "+choice+" while Aster is considering the question",async t=>{
  const {p,sent,refresh}=await app(t,{decisions:[{...question,with_aster:true}]});
  if (choice==="Send decision") await draft(p).fill("Use the long version.");
  await refresh(()=>button(p,choice).click());
  assert.deepEqual(sent,[{action:"resolve",event_id:53,body:choice==="Dismiss"?"":"Use the long version.",
    version:3,request_id:sent[0].request_id}]);
});

test("A handled question leaves a copyable draft, never a stale send or dismissal",async t=>{
  const {p,data,sent,refresh}=await app(t);
  await draft(p).fill("Keep my draft");
  data.decisions=[];
  await refresh();
  assert.equal(await draft(p).inputValue(),"Keep my draft");
  assert.equal(await draft(p).isEditable(),false);
  for (const label of ["Send decision","Dismiss","Ask Aster"]) assert.equal(await button(p,label).count(),0);
  await button(p,"Discard draft").click();
  assert.equal(await draft(p).count(),0);
  assert.deepEqual(sent,[]);
});

test("A delayed queue update holds a second handoff and still allows the owner to reply",async t=>{
  const {p,network,data,sent,refresh}=await app(t);
  await draft(p).fill("Keep this here");
  network.receive=route=>route.fulfill({json:{ok:true,event_id:53}});
  await refresh(()=>button(p,"Ask Aster").click());
  assert.ok(await button(p,"Ask Aster").isDisabled());
  assert.ok(await button(p,"Send decision").isEnabled());
  assert.ok(await button(p,"Dismiss").isEnabled());
  data.decisions[0].with_aster=true;
  await refresh();
  assert.equal(await button(p,"Ask Aster").count(),0);
  assert.equal(await draft(p).inputValue(),"Keep this here");
  assert.equal(sent.length,1);
});

test("Aster answering during an owner send preserves the conflicted reply for copying",async t=>{
  const {p,network,data,sent,refresh}=await app(t,{decisions:[{...question,with_aster:true}]});
  await draft(p).fill("Reply that raced Aster");
  network.receive=route=>{
    data.decisions=[];
    data.delegation.history=[event];
    return route.fulfill({status:409,json:{error:"This item has already been handled."}});
  };
  await refresh(()=>button(p,"Send decision").click());
  assert.equal(await draft(p).inputValue(),"Reply that raced Aster");
  assert.equal(await draft(p).isEditable(),false);
  assert.match(await p.locator("#questions").innerText(),/already been handled/);
  assert.equal(await button(p,"Send decision").count(),0);
  assert.equal(sent.length,1);
});

test("An interrupted refresh pauses owner actions without erasing draft text",async t=>{
  const {p,network,sent,refresh}=await app(t);
  await draft(p).fill("After reconnect");
  network.offline=true;
  await button(p,"Refresh").click();
  await p.locator("#notice[data-offline]").waitFor();
  assert.ok(await toggle(p).isDisabled());
  assert.ok(await button(p,"Send decision").isDisabled());
  assert.ok(await button(p,"Ask Aster").isDisabled());
  network.offline=false;
  await refresh();
  assert.ok(await toggle(p).isEnabled());
  assert.equal(await draft(p).inputValue(),"After reconnect");
  assert.ok(await button(p,"Send decision").isEnabled());
  assert.deepEqual(sent,[]);
});

test("A changed question cannot inherit a draft and a retired member can only be dismissed",async t=>{
  const {p,data,refresh,sent}=await app(t);
  await draft(p).fill("Private note for Sam");
  data.decisions=[{...question,member_id:"former",name:"Former",title:"Another question",can_delegate:false}];
  await refresh();
  assert.equal(await draft(p).inputValue(),"Private note for Sam");
  assert.equal(await draft(p).isEditable(),false);
  assert.equal(await button(p,"Send decision").count(),0);
  assert.equal(await button(p,"Ask Aster").count(),0);
  await refresh(()=>button(p,"Dismiss").click());
  assert.equal(sent[0].body,"");
  assert.equal(await draft(p).inputValue(),"Private note for Sam");
});

test("Mobile shows protected questions and Aster’s private history, all cleared on lock",async t=>{
  const {p,data,refresh,sent}=await app(t,{decisions:[{...question,can_delegate:false}],
    delegation:{enabled:true,waiting:0,history:[event,{...event,id:43,action:"escalate",body:"<i>Private</i> "+"x".repeat(240)}]}},320);
  assert.equal(await button(p,"Ask Aster").count(),0);
  await p.locator("#decision-history summary").click();
  const history=p.locator("#decision-records");
  assert.match(await history.innerText(),/Answered · Sam/);
  assert.match(await history.innerText(),/Escalated · Sam/);
  assert.equal(await history.locator("i").count(),0);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  data.delegation.history=[{...event,body:"Revised choice"}];
  await refresh();
  assert.match(await history.innerText(),/Revised choice/);
  await draft(p).fill("Not sent");
  await button(p,"Lock").click();
  await p.locator("#gate").waitFor();
  assert.equal(await history.textContent(),"");
  assert.equal(await p.locator("#questions").textContent(),"");
  assert.deepEqual(sent,[]);
});
