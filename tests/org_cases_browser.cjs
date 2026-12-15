// Offline browser exercises. No server, credentials, provider or public request.
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
const issue="https://github.com/syscoin/syscoin/issues/42";
const proof="https://github.com/syscoin/syscoin/releases/tag/v1";
const reply=issue+"#issuecomment-327";
const draft="Try the revised command.\nCheck the release notes for details.";
const leads=[{id:"engineering",name:"Mika Soren",role:"Engineering lead"},
             {id:"support",name:"Lee Olsen",role:"Support"}];
const due=1800000010;
function row(change={}) {
  return {id:3,title:"Quickstart fails on a clean install",lead_id:"engineering",lead_name:"Mika Soren",
    due_at:due,revision:4,next_action:"Confirm the example",criteria:"A clean install works",
    status:"unanswered",decision:"",evidence:"",draft:"",call_budget:8,remaining_calls:5,
    threads:[{url:issue,status:"unanswered",reply_url:""}],overdue:false,
    history:[{revision:4,operation:"plan",note:"Check both guides",at:due-400,request_id:"receipt3"}],...change};
}
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(async()=>{await browser?.close();});
async function pageFor(t,cases=[row()],width=1280) {
  const p=await browser.newPage({viewport:{width,height:830},timezoneId:"America/New_York",
    isMobile:width<=500,hasTouch:width<=500,serviceWorkers:"block",offline:true});
  t.after(async()=>p.close());
  p.setDefaultTimeout(3000);
  await p.route("**/*",r=>r.abort());
  await p.setContent('<meta name="viewport" content="width=device-width, initial-scale=1"><main class="shell"><div id="studio-overview"></div></main>');
  const asset=name=>path.join(__dirname,"../web",name);
  for (const sheet of ["organization.css","org-studio.css","org-cases.css"])
    await p.addStyleTag({path:asset(sheet)});
  await p.addScriptTag({path:asset("org-cases.js")});
  await p.evaluate(({cases,leads})=>{
    window.sent=[];
    window.show=items=>window.view.update({cases:{cases:items,leads}});
    window.view=StudioCases.mount(document.querySelector("#studio-overview"),{
      async act(payload,options) {
        options?.onRequestId?.("command-42",()=>window.cleared=true);
        sent.push(payload);
        if (window.interrupt) throw new Error("Reply interrupted");
        if (window.hold) await new Promise(resolve=>{window.done=resolve;});
        return {case_id:payload.case_id || 7, revision:(payload.revision || 0)+1};
      }
    });
    window.show(cases);
  },{cases,leads});
  return p;
}
const btn=(p,name)=>p.getByRole("button",{name,exact:true});
const field=(p,name)=>p.locator("[name="+name+"]");
const values=p=>p.evaluate(()=>window.sent);
const open=async p=>p.locator(".oc-card>summary").first().click();
const op=async(p,name)=>p.locator(".oc-card[open] [data-operation="+name+"]").click();
const noOverflow=async p=>assert.deepEqual(await p.evaluate(()=>[document.documentElement,...document.querySelectorAll("dialog[open]")]
  .filter(e=>e.scrollWidth>e.clientWidth+1).map(e=>e.tagName)),[]);

test("Create requires approval and an explicit click, with local wall time and planning estimate",async t=>{
  const p=await pageFor(t,[],320);
  await btn(p,"New case").click();
  await field(p,"title").fill("Recheck the guide");
  await field(p,"url").fill(issue);
  await field(p,"lead_id").selectOption("engineering");
  await field(p,"due_at").fill("2027-01-20T15:30");
  await field(p,"criteria").fill("Run the command");
  await field(p,"next_action").fill("Check the instructions");
  await field(p,"call_budget").fill("12");
  await noOverflow(p);
  await btn(p,"Add case").click();
  await field(p,"approved").check();
  await field(p,"title").press("Enter");
  assert.deepEqual(await values(p),[]);
  await btn(p,"Add case").click();
  assert.deepEqual(await values(p),[{action:"case_create",title:"Recheck the guide",lead_id:"engineering",
    next_action:"Check the instructions",criteria:"Run the command",call_budget:12,due_at:Date.parse("2027-01-20T20:30Z")/1000,
    url:issue,approved:true}]);
  assert.match(await p.locator(".oc-notice").textContent(),/#7.*revision 1/);
});

test("Owner decisions lead the queue, older unanswered work remains searchable and receipts survive updates",async t=>{
  const rows=Array.from({length:16},(_,i)=>row({id:i+1,title:"Question "+(i+1),due_at:due+i,
    decision:i===14?"Release this week?":"",overdue:i===0}));
  rows.push(row({id:22,status:"answered",answered_at:due}));
  const p=await pageFor(t,rows);
  assert.equal(await p.locator(".oc-card").first().getAttribute("data-case-id"),"15");
  await btn(p,"Overdue 1").click();
  assert.equal(await p.locator(".oc-card").count(),1);
  await btn(p,"Recently answered 1").click();
  assert.equal(await p.locator(".oc-card").getAttribute("data-case-id"),"22");
  await btn(p,"Open 16").click();
  await p.getByRole("searchbox").fill("Question 16");
  await open(p);
  await p.locator(".oc-history>summary").click();
  await p.evaluate(items=>show(items),rows.slice(1));
  assert.equal(await p.locator(".oc-history small").isVisible(),true);
  assert.match(await p.locator(".oc-history").textContent(),/receipt3/);
});

test("A local draft stays private and carries its supporting link",async t=>{
  const p=await pageFor(t);
  await open(p);
  assert.equal(await btn(p,"Verify public reply").count(),0);
  await op(p,"draft");
  await field(p,"draft").fill(draft);
  await field(p,"evidence").fill(proof);
  await btn(p,"Save draft").click();
  assert.deepEqual(await values(p),[{action:"case_update",case_id:3,revision:4,operation:"draft",draft,evidence:proof}]);
});

test("Verification requires an exact manual match and explicit approval for the selected thread",async t=>{
  const second="https://github.com/syscoin/syscoin/issues/77";
  const p=await pageFor(t,[row({draft,citation:proof,status:"drafted",threads:[
    {url:issue,status:"unanswered"},{url:second,status:"unanswered"}]})],390);
  await open(p);
  await op(p,"verify");
  assert.equal(await field(p,"observed").inputValue(),"");
  await field(p,"url").selectOption(issue);
  await field(p,"reply_url").fill(reply);
  await field(p,"observed").fill(draft+"!");
  await btn(p,"Record verified reply").click();
  assert.match(await p.locator("dialog [role=alert]").textContent(),/differs/);
  await field(p,"observed").fill(draft);
  await btn(p,"Record verified reply").click();
  await noOverflow(p);
  assert.deepEqual(await values(p),[]);
  await field(p,"approved").check();
  await btn(p,"Record verified reply").click();
  assert.deepEqual(await values(p),[{action:"case_update",case_id:3,revision:4,operation:"verify",
    url:issue,reply_url:reply,observed:draft,approved:true}]);
});

test("A newer case stops a stale edit while preserving typed text",async t=>{
  const p=await pageFor(t);
  await open(p);
  await op(p,"plan");
  await field(p,"criteria").fill("Keep my draft");
  await p.evaluate(r=>show([r]),row({revision:5,criteria:"Changed in another tab"}));
  assert.equal(await field(p,"criteria").inputValue(),"Keep my draft");
  assert.equal(await btn(p,"Save").isDisabled(),true);
  assert.match(await p.locator("dialog [role=alert]").innerText(),/case changed/);
  await btn(p,"Cancel").click();
  await op(p,"plan");
  assert.equal(await field(p,"criteria").inputValue(),"Changed in another tab");
  await field(p,"remaining_calls").fill("4");
  await btn(p,"Save").click();
  assert.deepEqual(await values(p),[{action:"case_update",case_id:3,revision:5,operation:"plan",remaining_calls:4}]);
});

test("Recovering a lost receipt retries the same version and prevents overlapping submissions",async t=>{
  const p=await pageFor(t);
  await open(p);
  await op(p,"uncertain");
  await field(p,"note").fill("Check the reply first");
  await p.evaluate(()=>window.interrupt=true);
  await btn(p,"Save").click();
  assert.match(await p.locator("dialog [role=alert]").innerText(),/interrupted/);
  await p.evaluate(()=>{window.interrupt=false; window.hold=true;});
  await btn(p,"Retry same request").click();
  assert.equal(await btn(p,"Retry same request").isDisabled(),true);
  const [a,b]=await values(p);
  assert.deepEqual(a,b);
  assert.equal(a.operation,"uncertain");
  await p.evaluate(()=>{view.destroy();window.done();});
  assert.equal(await p.locator(".oc-board,dialog").count(),0);
});

test("A narrow layout keeps long issue links and pasted text inside the card",async t=>{
  const p=await pageFor(t,[row({title:"N".repeat(120),decision:"Check "+("L".repeat(460)),draft,
    threads:[{url:issue+"#issuecomment-"+("1".repeat(310)),status:"uncertain"}],
    criteria:"<script>never()</script>",evidence:"javascript:void(0)"})],320);
  await open(p);
  await noOverflow(p);
  assert.equal(await p.locator(".oc-board script, a[href^='javascript:']").count(),0);
  await op(p,"resolve");
  await noOverflow(p);
  await field(p,"note").fill("Review first");
  await btn(p.locator("dialog"),"Record decision").click();
  assert.equal((await values(p))[0].operation,"resolve");
});

test("A saved engineering review distinguishes local checks from CI, release and deployment",async t=>{
  const engineering={id:22,head:"a".repeat(40),base:"f".repeat(40),at:due,case_revision:4,current:true,
    phase:"tested",patch_review:"approved",reproduction:"passed",build:"passed",repeat:"passed",focused:"passed",
    observed_at:{ci:due-86400,review:due-7200},
    full:"failed",ci:"pending",draft_pr:"draft",review:"changes_requested",merge:"unknown",release:"unknown",deployment:"unknown"};
  const p=await pageFor(t,[row({engineering})],320);
  await open(p);
  await p.locator(".oc-engineering summary").click();
  const box=p.locator(".oc-engineering");
  assert.match(await box.textContent(),/Local checks.*Full suitefailed.*Owner observations.*CIpending.*Release inclusionunknown.*Deploymentunknown/);
  assert.ok((await box.textContent()).includes(engineering.head));
  assert.match(await box.innerText(),/Receipt updated/);
  assert.deepEqual(await box.locator("time").evaluateAll(times=>times.map(el=>el.dateTime)),
    [due-86400,due-7200].map(t=>new Date(t*1000).toISOString()));
  await noOverflow(p);
  await p.evaluate(r=>show([r]),row({engineering:{...engineering,current:false}}));
  assert.match(await box.innerText(),/Review required/);
  assert.doesNotMatch(await box.innerText(),/passed|approved/);
  assert.deepEqual(await values(p),[]);
});

test("Linked comments survive a lead change and awaiting a decision blocks verification",async t=>{
  const comment=issue+"#issuecomment-100";
  const p=await pageFor(t,[row({draft,decision:"Should support follow up?",needs_assignment:true,
    threads:[{url:issue,status:"unanswered",sources:[{url:issue,kind:"question"},{url:comment,kind:"question"}]}]})]);
  await p.getByRole("searchbox").fill("issuecomment-100");
  await open(p);
  assert.equal(await p.locator(".oc-threads a").count(),2);
  assert.equal(await p.locator(".oc-threads a").last().getAttribute("href"),comment);
  assert.match(await p.locator(".oc-card>summary").innerText(),/Lead retired/);
  assert.equal(await btn(p,"Verify public reply").count(),0);
  await op(p,"plan");
  assert.equal(await p.getByText(/clears the draft and citation/).isVisible(),true);
  await field(p,"lead_id").selectOption("support");
  await btn(p,"Save").click();
  assert.deepEqual(await values(p),[{action:"case_update",case_id:3,revision:4,operation:"plan",lead_id:"support"}]);
});

test("Owner can link a public question, wait for a release and reopen just the selected discussion",async t=>{
  const second="https://x.com/example/status/321";
  const p=await pageFor(t);
  await open(p);
  await op(p,"link");
  await field(p,"url").fill(second);
  await field(p,"approved").check();
  await btn(p.locator("dialog"),"Link thread").click();
  await p.evaluate(r=>show([r]),row({revision:5}));
  await op(p,"wait");
  await field(p,"note").fill("Check the next tag");
  await btn(p,"Save").click();
  await p.evaluate(r=>show([r]),row({status:"answered",revision:7,answered_at:due,threads:[
    {url:issue,status:"answered",reply_url:reply},{url:second,status:"answered",reply_url:"https://x.com/example/status/567"}]}));
  await btn(p,"Recently answered 1").click();
  await open(p);
  await op(p,"reopen");
  await field(p,"url").selectOption(second);
  await field(p,"note").fill("Follow-up question");
  await btn(p,"Reopen case").click();
  const base={action:"case_update",case_id:3};
  assert.deepEqual(await values(p),[{...base,operation:"link",revision:4,url:second,approved:true},
    {...base,operation:"wait",revision:5,note:"Check the next tag"},
    {...base,operation:"reopen",revision:7,url:second,note:"Follow-up question"}]);
});

test("An exact receipt in a refresh recovers an interrupted action without another request",async t=>{
  const p=await pageFor(t,[row(),row({id:30,title:"Other question"})]);
  await open(p);
  await p.locator('.oc-card[data-case-id="30"]>summary').click();
  await p.locator('.oc-card[open][data-case-id="3"] [data-operation=evidence]').click();
  await p.evaluate(()=>window.interrupt=true);
  await field(p,"note").fill("Confirmed command");
  await field(p,"evidence").fill(proof);
  await btn(p,"Save").click();
  const updated=row({revision:5,evidence:proof,history:[{operation:"evidence",revision:5,at:due,request_id:"different"}]});
  await p.evaluate(r=>show([r]),updated);
  assert.equal(await btn(p,"Retry same request").isVisible(),true);
  updated.history[0].request_id="command-42";
  await p.evaluate(r=>show([r]),updated);
  assert.equal(await p.locator("dialog").isVisible(),false);
  assert.equal(await p.evaluate(()=>window.cleared),true);
  assert.equal((await values(p)).length,1);
  await btn(p,"View case").click();
  assert.equal(await p.locator(".oc-card").count(),1);
  assert.equal(await p.locator(".oc-card").getAttribute("data-case-id"),"3");
});

test("An existing public discussion keeps its plan and a saved receipt opens the matching case",async t=>{
  const p=await pageFor(t,[row({id:7}),row({id:70,title:"Another issue"})]);
  await btn(p,"New case").click();
  await field(p,"title").fill("Issue already known");
  await field(p,"url").fill(issue);
  await field(p,"lead_id").selectOption("support");
  await field(p,"due_at").fill("2027-01-20T15:30");
  await field(p,"criteria").fill("Repeat command");
  await field(p,"next_action").fill("Check instructions");
  await field(p,"approved").check();
  await btn(p,"Add case").click();
  assert.match(await p.locator(".oc-notice").textContent(),/existing plan was kept/);
  await btn(p,"View case").click();
  assert.equal(await p.locator(".oc-card").count(),1);
  assert.match(await p.locator(".oc-info").textContent(),/Mika Soren/);
});

test("Desk mounts the case board from its own response and closes private dialogs on departure",async t=>{
  const p=await pageFor(t,[],390);
  await p.addScriptTag({path:path.join(__dirname,"../web/org-studio.js")});
  await p.evaluate(({item,leads})=>{
    view.destroy();
    const sample={at:1800000000,signals:{},items:[],counts:{},heads:{},cases:{cases:[item],leads}};
    const host=document.querySelector("#studio-overview");
    window.desk=AsterDesk.mount(host,{request:async()=>sample,act:async payload=>sent.push(payload)});
    window.info={members:leads,config:{version:1,enabled:false}};
    desk.update(info);
  },{item:row(),leads});
  await open(p);
  await op(p,"draft");
  await field(p,"draft").fill("Temporary private text");
  await p.evaluate(()=>desk.hide());
  assert.equal(await p.locator("dialog[open]").count(),0);
  assert.equal(await field(p,"draft").count(),0);
  await p.evaluate(()=>desk.update(info));
  await p.evaluate(()=>desk.destroy());
  assert.equal(await p.locator(".oc-board").count(),0);
  assert.deepEqual(await values(p),[]);
});

test("An inactive lead blocks a pending handoff and synthetic clicks never submit",async t=>{
  const p=await pageFor(t);
  await open(p);
  await op(p,"plan");
  await field(p,"lead_id").selectOption("support");
  await btn(p,"Save").evaluate(node=>node.click());
  assert.deepEqual(await values(p),[]);
  await p.evaluate(({cases,leads})=>view.update({cases,leads}),{cases:[row()],leads:leads.slice(0,1)});
  assert.match(await p.locator("dialog [role=alert]").innerText(),/no longer active/);
  assert.equal(await btn(p,"Save").isDisabled(),true);
});

test("Changing a public link revokes the check and new engineering evidence blocks a stale reply",async t=>{
  const old=row({status:"drafted",draft,engineering:{id:1,phase:"tested",current:true,at:due}});
  const p=await pageFor(t,[old]);
  await open(p);
  await op(p,"verify");
  await field(p,"reply_url").fill(reply);
  await field(p,"observed").fill(draft);
  await field(p,"approved").check();
  await field(p,"reply_url").fill(issue+"#issuecomment-920");
  assert.equal(await field(p,"approved").isChecked(),false);
  await field(p,"approved").check();
  await p.evaluate(r=>show([r]),{...old,engineering:{...old.engineering,id:2,current:false}});
  assert.equal(await btn(p,"Record verified reply").isDisabled(),true);
  assert.match(await p.locator("dialog [role=alert]").innerText(),/Engineering evidence changed/);
  assert.deepEqual(await values(p),[]);
});
