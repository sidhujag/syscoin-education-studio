// Full Studio shell, synthetic profiles, intercepted requests only.
const {test, before, after} = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright-core");
const origin = "http://localhost:39879";
const peoplePath = "/api/private/organization/people";
let browser;
before(async () => { browser = await chromium.launch({executablePath:process.env.CHROME_PATH}); });
after(async () => { await browser?.close(); });

function member(id, name, role="RPC engineer") {
  const coordinator = id==="coordinator";
  return {id, name, role, parent_id:coordinator ? null : "coordinator",
    rank:coordinator ? "coordinator" : "staff", sector:coordinator ? "studio" : "engineering",
    region:"Global", pending:0, attention:0, last_at:null, working:false};
}

async function app(t, width=1200) {
  const mobile=width<600;
  const p=await browser.newPage({serviceWorkers:"block", viewport:{width,height:810}, hasTouch:mobile, isMobile:mobile});
  p.setDefaultTimeout(3000);
  const data={members:[member("coordinator","Aster Vale","Studio coordinator"),
    member("lin","Ari Lin"), member("accent","Zoë Mercer"), member("plain","Zoe Mercer"),
    member("mentor","Ada O’Neil","Community mentor"), member("li","Ari Li")],
    now:1800000000, config:{enabled:false, version:1}, provider:"codex", metrics:{decisions:0},
    usage:{calls:0,input_tokens:0,output_tokens:0}, activity:[], decisions:[], charter:[]};
  const errors=[], queries=[];
  let accept, signed=true;
  p.on("pageerror",error=>errors.push(error.message));
  t.after(async()=>{ await p.close(); assert.deepEqual(errors,[]); });
  await p.route("**/*",route=>{
    const r=route.request(), u=new URL(r.url()), pathname=u.pathname;
    if (u.origin===origin && r.method()==="GET") {
      if (pathname==="/api/private/owner/session") return route.fulfill({json:{authenticated:signed}});
      if (pathname==="/api/private/organization") return route.fulfill({json:data});
      if (pathname==="/api/private/organization/events") return route.fulfill({json:{items:data.activity}});
      if (pathname==="/api/private/organization/member") {
        const person=data.members.find(m=>m.id===u.searchParams.get("id"));
        return route.fulfill({json:{member:{...person,focus:"Example",turns:0},events:[],notes:[]}});
      }
      if (pathname==="/api/private/organization/projects") return route.fulfill({json:{items:[],total:0}});
      if (pathname===peoplePath && accept) {
        queries.push(u.searchParams.get("q"));
        const resolve=accept;
        accept=null;
        resolve(route);
        return;
      }
      const file=pathname==="/organization/" ? "organization.html" : pathname.slice(1);
      if (/^(?:(?:organization|org-[a-z-]+|attention)\.(?:css|html|js)|syscoin-mark\.svg)$/.test(file)) {
        return route.fulfill({path:path.resolve(__dirname,"../web",file)});
      }
    }
    errors.push(r.method()+" "+u.href);
    return route.abort();
  });
  await p.goto(origin+"/organization/");
  await p.locator(".si-name").waitFor();
  const find=p.locator("#find"), results=p.locator("#matches [data-person]"), describe=p.locator(".describe");
  const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
  const submit=async(action=()=>find.press("Enter"))=>{
    const queued=new Promise(resolve=>{ accept=resolve; });
    const started=p.waitForRequest(r=>new URL(r.url()).pathname===peoplePath);
    await action(); await started;
    const route=await queued;
    return async(json,status=200)=>{
      if (status===401) signed=false;
      await route.fulfill({status,json});
      const response=await route.request().response();
      if (response) await response.finished();
      await settle();
    };
  };
  const refresh=async()=>{
    const loaded=p.waitForResponse(r=>r.url().includes("/organization/member?"));
    await p.evaluate(()=>document.dispatchEvent(new Event("visibilitychange")));
    await loaded; await settle();
  };
  const selected=()=>p.locator(".st-picked .st-pick").getAttribute("data-member");
  return {p,find,results,describe,queries,data,submit,refresh,selected};
}

function suggestions(id="mentor",reason="Enjoys teaching patient troubleshooting.") {
  return {items:[{id,reason}],search:{mode:"hybrid",used:true,indexed:6,total:6}};
}

test("The team header counts parallel work and distinguishes a standup while stopped",async t=>{
  const {p,data,refresh}=await app(t,390);
  data.config.enabled=true;
  data.active_turns=data.members.slice(0,4).map((m,i)=>{
    m.working=true;
    return {member_id:m.id,status:"working",lane:i ? "work" : "voice"};
  });
  data.active=data.active_turns[0];
  await refresh();
  const label=()=>p.locator("#running").innerText();
  assert.equal(await label(),"3 working · Aster Vale is answering in standup");
  assert.equal(await p.locator(".st-now button").count(),4);
  data.active_turns.at(-1).status="preparing";
  data.members[3].working=false;
  await refresh();
  assert.equal(await label(),"2 working · 1 preparing · Aster Vale is answering in standup");
  assert.equal(await p.locator(".st-now button").count(),3);
  data.config.enabled=false;
  data.active_turns.splice(1);
  await refresh();
  assert.equal(await label(),"Background work stopped · Aster Vale is answering in standup");
  assert.equal(await p.locator(".st-now button").count(),1);
  data.active_turns=[];
  await refresh();
  assert.equal(await p.locator(".st-live,.st-now button").count(),0);
});

test("Activity identifies an interrupted member before expansion after the banner clears",async t=>{
  const {p,data,refresh}=await app(t,390);
  data.config.enabled=true;
  data.config.issue="Ari Lin · Turn rejected. Check the work description field (maximum 4500 characters).";
  await refresh();
  assert.match(await p.locator("#issue").innerText(),/Ari Lin .*work description/);
  data.config.issue="";
  data.activity=[{id:2,kind:"interruption",name:"Ari Lin",member_id:"lin",created_at:data.now,
    title:"Turn needs another look",body:"Turn rejected. Check the work description field."},
    {id:1,kind:"progress",name:"Ari Li",member_id:"li",created_at:data.now,title:"Read the brief",body:"Checked."}];
  await refresh();
  assert.ok(await p.locator("#issue").isHidden());
  await p.locator('[data-view="activity"]').click();
  const summaries=p.locator("#log summary");
  await summaries.first().waitFor();
  assert.deepEqual(await summaries.allTextContents(),["Ari Lin · Turn needs another look","Read the brief"]);
  assert.equal(await p.locator("#log details[open]").count(),0);
  await summaries.first().click();
  assert.match(await p.locator("#log details[open] p").innerText(),/work description/);
});

test("A failed refresh clears live highlights even when navigating to a cached profile",async t=>{
  const {p,data,refresh}=await app(t);
  data.config.enabled=true;
  data.active_turns=[{member_id:"lin",status:"working",lane:"work"}];
  data.members[1].working=true;
  await refresh();
  assert.ok(await p.locator(".st-live").count()>0);
  await p.route("**/api/private/organization",r=>r.fulfill({status:503,json:{error:"Offline"}}),{times:1});
  await p.evaluate(()=>document.dispatchEvent(new Event("visibilitychange")));
  await p.getByText("Connection interrupted",{exact:true}).waitFor();
  assert.equal(await p.locator(".st-live,.st-flow").count(),0);
  await p.locator('.st-pick[data-member="lin"]').click();
  assert.equal(await p.locator("#running").innerText(),"Connection interrupted");
  assert.equal(await p.locator(".st-live,.st-flow").count(),0);
  await refresh();
  assert.ok(await p.locator(".st-live").count()>0);
});

test("Enter requires a unique full name, preserving literal spelling and accent priority",async t=>{
  const {p,find,selected,queries}=await app(t);
  for (const text of ["Ari","Ari L","RPC engineer","Unknown","Zoè Mercer","Ada O"]) {
    await find.fill(text); await find.press("Enter");
    assert.equal(await selected(),"coordinator",text);
  }
  await find.fill("Zoe Mercer"); await find.press("Enter");
  assert.equal(await selected(),"plain");
  await find.fill("  ZOË   MERCER "); await find.press("Enter");
  assert.equal(await selected(),"accent");
  await find.fill("Ada O'Neil"); await find.press("Enter");
  assert.equal(await selected(),"mentor");
  await find.fill("Ari Li"); await find.press("Enter");
  assert.equal(await selected(),"li");
  await find.fill("Ari"); await find.press("ArrowDown"); await p.keyboard.press("Enter");
  assert.equal(await selected(),"lin");
  assert.deepEqual(queries,[]);
});

test("Enter cannot adopt a refreshed replacement, stale value, cleared result or IME composition",async t=>{
  const {find,p,data,refresh,selected,results}=await app(t);
  await find.fill("Ari Li"); await find.press("ArrowDown");
  data.members[data.members.length-1]=member("new","Ari Li");
  await refresh();
  assert.equal(await results.first().getAttribute("data-person"),"new");
  await find.press("Enter");
  assert.equal(await selected(),"coordinator");
  await find.fill("Ari Lin");
  await find.dispatchEvent("keydown",{key:"Enter",isComposing:true});
  await find.evaluate(input=>{ input.value="nothing"; });
  await find.press("Enter");
  assert.equal(await selected(),"coordinator");
  await find.fill("Ari Lin"); await find.press("Escape"); await find.press("Enter");
  await find.fill("Ari Li"); await find.clear(); await find.press("Enter");
  assert.equal(await selected(),"coordinator");
  assert.ok(await p.locator("#matches").isHidden());
});

test("Typing across 6,000 profiles stays local and an exact name beats the display limit",async t=>{
  const {data,find,queries,refresh,results,selected}=await app(t);
  const coordinator=data.members[0], manager={...data.members[1],rank:"manager"};
  data.members=[coordinator,manager];
  for (let i=0; i<5997; i++) {
    data.members.push({...member("p"+i,"Tess Rowan "+i),rank:i<500 ? "manager" : "staff",
      parent_id:i<10 ? manager.id : "p"+Math.floor((i-10)/12)});
  }
  data.members.push({...member("last","Tess Rowan"),parent_id:"p499"});
  await refresh();
  await find.pressSequentially("Tess Rowan");
  assert.equal(await results.count(),12);
  assert.equal(await results.first().getAttribute("data-person"),"last");
  await find.press("Enter");
  assert.equal(await selected(),"last");
  assert.deepEqual(queries,[]);
});

test("Descriptions require an explicit request and suggestions an explicit selection",async t=>{
  const {p,find,results,describe,queries,submit,selected}=await app(t);
  const text="Teaching RPC errors & C++";
  await find.pressSequentially(text);
  await find.press("Enter");
  assert.deepEqual(queries,[]);
  const answer=await submit(()=>describe.click());
  assert.deepEqual(queries,[text]);
  const why='<img src="blocked"> Explains RPC errors to new developers.';
  const payload=suggestions("mentor",why);
  payload.items.push({id:"unknown",reason:"Retired"},{id:"mentor",reason:"Duplicate"},{id:"lin",reason:"Builds tools"});
  await answer(payload);
  assert.equal(await results.count(),2);
  assert.equal(await p.locator("#matches img").count(),0);
  assert.equal(await results.first().locator(".find-reason").textContent(),why);
  await find.press("Enter");
  assert.equal(await selected(),"coordinator");
  assert.equal(queries.length,1);
  await find.press("ArrowDown"); await p.keyboard.press("ArrowDown");
  assert.ok(await results.last().evaluate(el=>document.activeElement===el));
  await p.keyboard.press("ArrowUp"); await p.keyboard.press("Enter");
  assert.equal(await selected(),"mentor");
  assert.equal(await find.inputValue(),"");
  assert.equal(await describe.textContent(),"By description");
});

test("Old replies cannot overwrite a repeated description, a cleared search or a navigation",async t=>{
  const {p,find,results,describe,submit,selected}=await app(t);
  await describe.click();
  await find.fill("mentors"); const first=await submit();
  await find.fill("research"); const second=await submit();
  await find.fill("mentors"); const third=await submit();
  await third(suggestions("mentor","Current result"));
  await second(suggestions("lin","Outdated")); await first(suggestions("li","Earlier answer"));
  assert.equal(await results.first().getAttribute("data-person"),"mentor");
  await find.fill("charts"); const cleared=await submit();
  await find.clear();
  await cleared(suggestions());
  assert.ok(await p.locator("#matches").isHidden());
  assert.equal(await results.count(),0);
  await describe.click(); await find.fill("writers"); const leaving=await submit();
  await p.locator('[data-view="decisions"]').click();
  await p.goBack();
  await leaving(suggestions("li"));
  assert.ok(await p.locator("#matches").isHidden());
  assert.equal(await find.inputValue(),"");
  assert.equal(await selected(),"coordinator");
});

test("Profile reasons survive polling, removed members disappear and expired sessions clear search",async t=>{
  const {p,data,find,describe,results,queries,submit,refresh}=await app(t);
  await describe.click(); await find.fill("a teacher");
  const answer=await submit();
  await answer({items:suggestions().items,search:{mode:"building",indexed:2,total:6,used:false}});
  assert.match(await p.innerText("#matches"),/2 of 6/);
  await find.press("ArrowDown");
  const original=await results.elementHandle();
  await refresh();
  assert.ok(await original.evaluate(el=>el===document.activeElement));
  data.members=data.members.filter(m=>m.id!=="mentor");
  await refresh();
  assert.equal(await results.count(),0);
  assert.equal(queries.length,1);
  await find.fill("another teacher"); const expired=await submit();
  await expired({error:"Session expired"},401);
  await p.locator("#inside").waitFor({state:"hidden"});
  assert.equal(await find.inputValue(),"");
  assert.equal(await p.textContent("#matches"),"");
  assert.equal(await describe.textContent(),"By description");
});

test("Phone users can describe a colleague, return to names, recover and tap a suggestion",async t=>{
  const {p,find,describe,queries,submit,results,selected}=await app(t,320);
  await describe.tap();
  assert.ok(await find.evaluate(el=>el===document.activeElement));
  assert.match(await p.innerText("#matches"),/skills, interests or personality/);
  await p.getByRole("button",{name:"Back to name search"}).tap();
  assert.equal(await describe.textContent(),"By description");
  await describe.tap(); await find.fill("x".repeat(241));
  await find.press("Enter");
  assert.match(await p.innerText("#matches"),/240/);
  assert.deepEqual(queries,[]);
  await find.fill("patient mentor");
  const failed=await submit(()=>describe.tap());
  await failed({error:"Unavailable"},503);
  assert.match(await p.innerText("#matches"),/Try again/);
  const retry=await submit(()=>describe.tap());
  await retry({items:suggestions().items,search:{mode:"index",indexed:6,total:6,used:false}});
  assert.match(await p.innerText("#matches"),/Profile matches/);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth &&
    [...document.querySelectorAll(".finder button")].every(el=>el.getBoundingClientRect().height>=44)));
  await results.first().tap();
  assert.equal(await selected(),"mentor");
  assert.deepEqual(queries,["patient mentor","patient mentor"]);
});
