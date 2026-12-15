// Local page with synthetic snapshots and receipts. No service, model or GitHub access.
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(async()=>browser?.close());

const repo={name:"owner/wallet",base:"a".repeat(40),target:"main",can_submit:true,registration:"r01"};
const local={name:"owner/service",base:"b".repeat(40),target:"stable",can_submit:false};
const row={id:7,revision:3,status:"unanswered",lead_id:"engineering",lead_name:"Sam",
  title:"Trailing zero missing",next_action:"Check formatting",criteria:"Show all eight places",
  due_at:1800000000,call_budget:8,remaining_calls:6,threads:[],history:[],coding:null};
const patch={id:12,case_id:7,revision:3,repo:repo.name,base:repo.base,head:"d".repeat(40),
  branch:"studio/format",status:"ready",engineer:"Sam",summary:"Keep precision",detail:"Local tests passed",
  patch:"- before\n+ "+("A".repeat(300)),calls:3,max_calls:5,updated_at:1800000000,
  drafts:[{channel:"X",text:"<i>Local draft</i>"}],submit_pr:false,current:true,request_id:"earlier"};
const btn=(p,name)=>p.getByRole("button",{name,exact:true});
const field=(p,name)=>p.locator("dialog [name="+name+"]");
const values=p=>p.evaluate(()=>sent);
const open=p=>p.locator(".oc-card>summary").first().click();
const change=(p,updates)=>p.evaluate(value=>show(value),updates);
async function fits(p) {
  assert.deepEqual(await p.evaluate(()=>[document.documentElement,...document.querySelectorAll("dialog[open],.oc-card")]
    .filter(n=>n.scrollWidth>n.clientWidth+1).map(n=>n.tagName)),[]);
}
async function app(t,options={},width=1100) {
  const p=await browser.newPage({viewport:{width,height:710},isMobile:width<500,hasTouch:width<500,
    offline:true,serviceWorkers:"block"});
  p.setDefaultTimeout(3000);
  const errors=[];
  p.on("pageerror",e=>errors.push(e.message));
  await p.route("**/*",route=>{errors.push(route.request().url());return route.abort();});
  t.after(async()=>{await p.close();assert.deepEqual(errors,[]);});
  await p.setContent('<meta name="viewport" content="width=device-width,initial-scale=1"><main class="shell"><div id="studio-overview"></div></main>');
  const asset=f=>path.join(__dirname,"../web",f);
  for (const file of ["organization.css","org-studio.css","org-cases.css"]) await p.addStyleTag({path:asset(file)});
  await p.addScriptTag({path:asset("org-cases.js")});
  await p.evaluate(board=>{
    window.sent=[];
    window.view=StudioCases.mount(document.querySelector("#studio-overview"),{async act(payload,options){
      sent.push(payload);
      options.onRequestId("exact-receipt",()=>window.cleared=true);
      if (window.drop) throw Error("Lost response");
      if (window.result) return window.result;
      if (window.wait) await new Promise(resolve=>{window.resume=resolve;});
      const revision=payload.action==="review_code"?payload.revision+1:payload.revision || 1;
      return {case_id:payload.case_id || 8,revision,job_id:payload.job_id || 13};
    }});
    window.show=updates=>view.update({cases:structuredClone(Object.assign(board,updates))});
    show({});
  },{cases:[row],leads:[],repositories:[repo],coding_enabled:true,...options});
  return p;
}

test("One setup hint covers every case and stopped teams cannot launch jobs",async t=>{
  const p=await app(t,{cases:[row,{...row,id:8}],repositories:[]},320);
  await p.locator(".oc-setup summary").click();
  assert.equal(await p.locator(".oc-setup code").innerText(),
    "python3 -m studio.org_coding register --repo /path/to/checkout --name owner/repo");
  assert.match(await p.locator(".oc-setup").innerText(),/pinned to its current commit.*--allow-pr --target main/);
  assert.equal(await btn(p,"Assign issue").count(),0);
  await fits(p);
  await change(p,{repositories:[repo],coding_enabled:false});
  await open(p);
  assert.equal(await btn(p,"Assign issue").isDisabled(),true);
  assert.equal(await btn(p,"Code this issue").isDisabled(),true);
  await change(p,{coding_enabled:true});
  assert.ok(await btn(p,"Code this issue").isEnabled());
  assert.deepEqual(await values(p),[]);
});

for (const width of [320,1100]) test("Assigning issue text creates a local job only after approval at "+width,async t=>{
  const p=await app(t,{cases:[]},width);
  await btn(p,"Assign issue").click();
  assert.match(await p.locator("dialog").innerText(),/issue and selected source code to Codex/);
  assert.equal(await field(p,"submit_pr").isChecked(),false);
  assert.equal(await field(p,"description").getAttribute("maxlength"),"4000");
  const start=btn(p,"Start coding");
  await field(p,"approved").check();
  await start.click();
  const description="Amount loses the last digit.\nPreserve eight places.";
  await field(p,"description").fill(description);
  assert.equal(await field(p,"approved").isChecked(),false);
  await start.click();
  await field(p,"approved").check();
  await field(p,"approved").press("Enter");
  await start.evaluate(node=>node.click());
  await fits(p);
  assert.deepEqual(await values(p),[]);
  await start.click();
  assert.deepEqual(await values(p),[{action:"code_issue",description,repo:repo.name,base:repo.base,
    registration:repo.registration,approved:true,submit_pr:false}]);
  assert.match(await p.locator(".oc-notice").innerText(),/Case #8.*Job #13/);
});

test("The owner reviews a specific repository and public PR separately from the case plan",async t=>{
  const p=await app(t,{repositories:[repo,local],cases:[{...row,draft:"Draft only",coding:{...patch,status:"failed"}}]},320);
  await open(p);
  assert.equal(await btn(p,"Verify public reply").count(),0);
  await btn(p,"Code this issue").click();
  const pr=field(p,"submit_pr"), approval=field(p,"approved"), select=field(p,"repo");
  assert.equal(await select.inputValue(),"");
  await select.selectOption(repo.name);
  await pr.check(); await approval.check();
  await select.selectOption(local.name);
  assert.ok(await pr.isDisabled());
  assert.equal(await pr.isChecked(),false);
  assert.equal(await approval.isChecked(),false);
  await select.selectOption(repo.name);
  await approval.check();
  await pr.check();
  assert.equal(await approval.isChecked(),false);
  assert.match(await p.locator("dialog").innerText(),/owner\/wallet → main.*No merge/);
  await approval.check();
  await fits(p);
  await btn(p,"Start coding").click();
  assert.deepEqual(await values(p),[{action:"code_issue",case_id:7,revision:3,previous_job_id:12,
    repo:repo.name,base:repo.base,registration:"r01",description:"",approved:true,submit_pr:true}]);
});

for (const [reason,update] of Object.entries({
  stop:{coding_enabled:false},base:{repositories:[{...repo,base:local.base}]},
  target:{repositories:[{...repo,target:"different"}]},permission:{repositories:[{...repo,can_submit:false}]},
  registration:{repositories:[{...repo,registration:"r02"}]},decision:{cases:[{...row,decision:"Which version?"}]},
  revision:{cases:[{...row,revision:4}]},job:{cases:[{...row,coding:patch}]}
})) test("An intervening "+reason+" change preserves instructions and blocks an old approval",async t=>{
  const p=await app(t);
  await open(p);
  await btn(p,"Code this issue").click();
  await field(p,"description").fill("Keep my note");
  await field(p,"submit_pr").check();
  await field(p,"approved").check();
  await change(p,update);
  assert.equal(await field(p,"description").inputValue(),"Keep my note");
  assert.equal(await field(p,"approved").isChecked(),false);
  assert.ok(await btn(p,"Start coding").isDisabled());
  assert.deepEqual(await values(p),[]);
});

test("Interrupted coding recovers only the exact case receipt without launching again",async t=>{
  const p=await app(t);
  await open(p);
  await btn(p,"Code this issue").click();
  await field(p,"approved").check();
  await p.evaluate(()=>window.drop=true);
  await btn(p,"Start coding").click();
  assert.ok(await btn(p,"Retry same request").isVisible());
  assert.equal((await values(p))[0].previous_job_id,0);
  await change(p,{cases:[row,{...row,id:9,coding:{...patch,case_id:9,request_id:"exact-receipt"}}]});
  assert.ok(await btn(p,"Retry same request").isVisible());
  await change(p,{cases:[{...row,coding:{...patch,status:"queued",request_id:"exact-receipt"}}]});
  assert.ok(await p.locator("dialog").isHidden());
  assert.ok(await p.evaluate(()=>window.cleared));
  assert.equal((await values(p)).length,1);
});

test("A different job on the same case does not satisfy View case",async t=>{
  const p=await app(t);
  await open(p);
  await btn(p,"Code this issue").click();
  await field(p,"approved").check();
  await btn(p,"Start coding").click();
  await change(p,{cases:[{...row,coding:patch}]});
  assert.equal(await btn(p,"View case").count(),0);
  await change(p,{cases:[{...row,coding:{...patch,id:13,request_id:"exact-receipt"}}]});
  await btn(p,"View case").click();
  assert.match(await p.locator(".oc-coding").innerText(),/Job #13/);
});

test("A mismatched POST receipt never unlocks a second assignment",async t=>{
  const p=await app(t);
  await open(p);
  await btn(p,"Code this issue").click();
  await field(p,"approved").check();
  await p.evaluate(()=>window.result={case_id:8,revision:3,job_id:13});
  await btn(p,"Start coding").click();
  assert.ok(await btn(p,"Start coding").isDisabled());
  assert.match(await p.locator("dialog [role=alert]").innerText(),/confirm the coding receipt/);
  assert.equal(await btn(p,"Retry same request").count(),0);
  assert.equal((await values(p)).length,1);
});

test("A repeated submission stays bound to the approved issue while a slow response arrives",async t=>{
  const p=await app(t,{cases:[]});
  await btn(p,"Assign issue").click();
  await field(p,"description").fill("Restore the last zero.");
  await field(p,"approved").check();
  await p.evaluate(()=>window.drop=true);
  await btn(p,"Start coding").click();
  assert.ok(await field(p,"description").isDisabled());
  await p.evaluate(()=>{window.drop=false;window.wait=true;});
  await btn(p,"Retry same request").click();
  assert.ok(await btn(p,"Retry same request").isDisabled());
  const commands=await values(p);
  assert.equal(commands.length,2);
  assert.deepEqual(commands[0],commands[1]);
  await change(p,{cases:[{...row,coding:{...patch,request_id:"exact-receipt"}}]});
  assert.ok(await p.locator("dialog").isHidden());
  await p.evaluate(()=>window.resume());
  assert.match(await p.locator(".oc-notice").innerText(),/Case #7.*Job #12/);
});

test("Pending decisions and retired leads require a new plan before coding",async t=>{
  const p=await app(t,{cases:[{...row,decision:"Which target?"}]});
  await open(p);
  assert.equal(await btn(p,"Code this issue").count(),0);
  await change(p,{cases:[{...row,needs_assignment:true}]});
  assert.equal(await btn(p,"Code this issue").count(),0);
  await change(p,{cases:[row],repositories:[{...repo,registration:""}]});
  await btn(p,"Code this issue").click();
  assert.ok(await field(p,"submit_pr").isDisabled());
  assert.deepEqual(await values(p),[]);
});

for (const status of ["ready","uncertain"]) test("The owner can submit the exact "+status+" job without a new coding run",async t=>{
  const p=await app(t,{cases:[{...row,coding:{...patch,status}}]},320);
  await open(p);
  await p.locator(".oc-patch summary").click();
  await p.locator(".oc-copies summary").click();
  assert.equal(await p.locator(".oc-patch pre").textContent(),patch.patch);
  assert.equal(await p.locator(".oc-copies p").innerText(),patch.drafts[0].text);
  await fits(p);
  const action=status==="ready"?"Open pull request":"Check and retry PR";
  await btn(p,action).click();
  const submit=btn(p.locator("dialog"),action);
  assert.ok((await p.locator("dialog").innerText()).includes(patch.head));
  await submit.click();
  assert.deepEqual(await values(p),[]);
  await field(p,"approved").check();
  await submit.click();
  assert.deepEqual(await values(p),[{action:"retry_pr",case_id:7,revision:3,job_id:12,head:patch.head,approved:true}]);
});

test("Cancellation targets a working job, never one already submitting",async t=>{
  const p=await app(t,{cases:[{...row,coding:{...patch,status:"working"}}],coding_enabled:false});
  await open(p);
  await btn(p,"Cancel coding").click();
  await change(p,{cases:[{...row,coding:{...patch,status:"submitting"}}]});
  assert.ok(await btn(p,"Cancel job").isDisabled());
  await btn(p,"Keep working").click();
  assert.equal(await btn(p,"Cancel coding").count(),0);
  await change(p,{cases:[{...row,coding:{...patch,id:14,status:"testing"}}]});
  await btn(p,"Cancel coding").click();
  await btn(p,"Cancel job").click();
  assert.deepEqual(await values(p),[{action:"cancel_coding",case_id:7,revision:3,job_id:14}]);
});

test("Changed commits stop PR submission and private drafts clear on departure",async t=>{
  const p=await app(t,{cases:[{...row,coding:patch}]});
  await open(p);
  await btn(p,"Open pull request").click();
  await field(p,"approved").check();
  await change(p,{cases:[{...row,coding:{...patch,head:"f".repeat(40)}}]});
  assert.ok(await btn(p.locator("dialog"),"Open pull request").isDisabled());
  await p.evaluate(()=>view.hide());
  assert.equal(await p.locator("dialog[open]").count(),0);
  const pr_url="https://github.com/owner/wallet/pull/7";
  await change(p,{cases:[{...row,coding:{...patch,status:"opened",pr_url}}]});
  assert.equal(await p.locator(".oc-coding a").getAttribute("href"),pr_url);
  assert.equal(await btn(p,"Open pull request").count(),0);
  assert.deepEqual(await values(p),[]);
});

for (const runner of ["python","native"]) test("Private issue, "+runner+" checks and detached files can be reviewed on mobile",async t=>{
  const artifacts="/private/tmp/synthetic/"+("f".repeat(120))+"/2";
  const description="Title\n\nExample <em>literal text</em>\n"+"X".repeat(3900);
  const job={...patch,runner,description,artifacts};
  const engineering={current:true,id:20,case_revision:3,head:job.head,base:job.base,phase:"tested",
    at:1800000000,full:"passed",patch_review:"pending"};
  const p=await app(t,{cases:[{...row,coding:job,engineering}]},320);
  await p.evaluate(()=>Object.defineProperty(navigator,"clipboard",{value:{
    writeText:async text=>{if (window.failCopy) throw Error();window.copied=text;}
  }}));
  await open(p);
  assert.match(await p.locator(".oc-info").innerText(),/3 of 5 Codex calls/);
  assert.doesNotMatch(await p.locator(".oc-info").innerText(),/est\./);
  const suite=runner==="native"?"Registered native suite":"Python unittest discovery";
  assert.ok((await p.locator(".oc-coding").innerText()).includes(suite+" · Human review pending"));
  await p.locator(".oc-engineering summary").click();
  assert.ok((await p.locator(".oc-engineering").innerText()).includes(suite));
  assert.equal(await p.locator(".oc-issue p").textContent(),"");
  await p.locator(".oc-issue summary").click();
  await p.locator(".oc-issue p").filter({hasText:"literal text"}).waitFor();
  assert.equal(await p.locator(".oc-issue p").textContent(),description);
  assert.equal(await p.locator(".oc-issue em").count(),0);
  await p.locator(".oc-patch summary").click();
  assert.match(await p.locator(".oc-patch").innerText(),/Proposed PR branch/);
  assert.match(await p.locator(".oc-files").innerText(),/detached checkout, change.patch and logs/);
  await btn(p,"Copy path").click();
  assert.equal(await p.evaluate(()=>window.copied),artifacts);
  await p.evaluate(()=>window.failCopy=true);
  await btn(p,"Copy path").click();
  await p.getByText(/copy it manually/).waitFor();
  await fits(p);
  await change(p,{cases:[{...row,coding:{...job,id:13,artifacts:""}}]});
  assert.equal(await p.locator(".oc-issue p").textContent(),"");
  assert.equal(await p.locator(".oc-files").count(),0);
  assert.deepEqual(await values(p),[]);
});

test("Changing either PR option or description revokes local native approval",async t=>{
  const p=await app(t,{repositories:[{...repo,runner:"native"}]});
  await open(p); await btn(p,"Code this issue").click();
  const approve=field(p,"approved");
  await approve.check();
  await field(p,"submit_pr").check();
  assert.equal(await approve.isChecked(),false);
  await approve.check();
  await field(p,"submit_pr").uncheck();
  assert.equal(await approve.isChecked(),false);
  await approve.check();
  await field(p,"description").fill("Exercise the native checks.");
  assert.equal(await approve.isChecked(),false);
  await approve.check();
  await btn(p,"Start coding").click();
  const [payload]=await values(p);
  assert.equal(payload.registration,repo.registration);
  assert.equal(payload.submit_pr,false);
});

for (const status of ["ready","opened"]) test("Accepting "+status+" work completes a private case locally while stopped",async t=>{
  const job={...patch,status,submit_pr:status==="opened",pr_url:status==="opened"?"https://github.com/owner/wallet/pull/7":""};
  const p=await app(t,{cases:[{...row,coding:job}],coding_enabled:false},320);
  await open(p);
  assert.equal(await btn(p,"Request changes").count(),status==="ready"?1:0);
  await btn(p,"Accept work").click();
  assert.match(await p.locator("dialog").innerText(),/Nothing will be published or merged/);
  if (status==="ready") assert.match(await p.locator("dialog").innerText(),/before completing the case/);
  await btn(p,"Mark complete").click();
  assert.deepEqual(await values(p),[]);
  await field(p,"approved").check();
  await fits(p);
  await btn(p,"Mark complete").click();
  assert.deepEqual(await values(p),[{action:"review_code",decision:"accept",case_id:7,revision:3,head:job.head,
    job_id:job.id,approved:true,note:""}]);
  await change(p,{cases:[{...row,revision:4,status:"answered",answered_at:1800000000,
    coding:{...job,revision:4,status:"accepted",request_id:"exact-receipt",reviewed_at:1800000000,
      detail:"Accepted locally by owner."}}]});
  await btn(p,"View case").click();
  assert.match(await p.locator(".oc-due").innerText(),/Completed/);
  assert.doesNotMatch(await p.locator(".oc-card").innerText(),/Human review pending|Answered|Verify public reply/);
  assert.equal(await btn(p,"Open pull request").count(),0);
  assert.equal(await btn(p,"Code this issue").count(),0);
});

test("Request changes records feedback once. Reassignment is separate and includes prior review",async t=>{
  const p=await app(t,{cases:[{...row,coding:patch}]});
  await open(p);
  await btn(p,"Request changes").click();
  const save=btn(p,"Save request");
  assert.equal(await field(p,"note").getAttribute("maxlength"),"800");
  await field(p,"approved").check();
  await save.click();
  assert.deepEqual(await values(p),[]);
  const note="Please keep zeros.\nTry the integer case.";
  await field(p,"note").fill(note);
  assert.equal(await field(p,"approved").isChecked(),false);
  await field(p,"approved").check();
  await p.evaluate(()=>window.drop=true);
  await save.click();
  const updated={...row,status:"reopened",revision:4,coding:{...patch,revision:4,status:"revision_requested",
    review_note:note,reviewed_at:1800000000,request_id:"exact-receipt"}};
  await change(p,{cases:[{...updated,coding:{...updated.coding,head:repo.base}}]});
  assert.ok(await p.locator("dialog").isVisible());
  await change(p,{cases:[updated]});
  assert.ok(await p.locator("dialog").isHidden());
  assert.equal(await p.evaluate(()=>window.cleared),true);
  assert.match(await p.locator(".oc-coding").innerText(),/Owner review · /);
  assert.equal(await p.locator(".oc-coding p").filter({hasText:"Please keep zeros"}).textContent(),note);
  await btn(p,"Code this issue").click();
  assert.match(await p.locator("dialog").innerText(),/original issue and requested changes/);
  assert.deepEqual(await values(p),[{action:"review_code",decision:"revise",case_id:7,revision:3,
    job_id:patch.id,head:patch.head,approved:true,note}]);
});

for (const width of [320,1100]) test("Previous review stays private and separate until the next tested commit at "+width,async t=>{
  const previous={id:patch.id,head:patch.head,patch:patch.patch,drafts:patch.drafts,
    review_note:"Please keep zeros.\nTry the <em>integer</em> case."};
  const job={...patch,id:13,head:"",patch:"",drafts:[],status:"working",previous};
  const p=await app(t,{cases:[{...row,coding:job}]},width);
  await open(p);
  const panel=p.locator(".oc-previous");
  const summary=panel.locator("summary");
  assert.match(await p.locator(".oc-coding>strong").innerText(),/Job #13/);
  assert.equal(await summary.innerText(),"Previous review · Job #12 · private");
  assert.equal(await panel.locator("p,pre").count(),0);
  await summary.click();
  await panel.locator("pre").waitFor();
  assert.equal(await panel.locator("code").textContent(),"Previous commit "+previous.head);
  assert.equal(await panel.locator("pre").textContent(),previous.patch);
  assert.deepEqual(await panel.locator("p").allTextContents(),[previous.review_note,previous.drafts[0].text]);
  assert.equal(await panel.locator("button,a,input,em,i").count(),0);
  assert.equal(await p.locator(".oc-patch pre,.oc-copies").count(),0);
  assert.equal(await btn(p,"Accept work").count(),0);
  assert.equal(await btn(p,"Open pull request").count(),0);
  await fits(p);
  await change(p,{cases:[{...row,coding:{...job,status:"testing"}}]});
  await panel.locator("pre").waitFor();
  await p.evaluate(()=>view.hide());
  await panel.locator("pre").waitFor({state:"detached"});
  assert.equal(await panel.locator("p").count(),0);
  await summary.click();
  await panel.locator("pre").waitFor();
  await change(p,{cases:[{...row,coding:{...patch,id:13,head:"e".repeat(40),patch:"+ revised",previous}}]});
  assert.equal(await panel.count(),0);
  await p.locator(".oc-patch summary").click();
  assert.equal(await p.locator(".oc-patch pre").textContent(),"+ revised");
  assert.ok(await btn(p,"Accept work").isVisible());
  assert.deepEqual(await values(p),[]);
});

test("A changed commit disables local acceptance and public threads keep separate review",async t=>{
  const p=await app(t,{cases:[{...row,coding:patch}]});
  await open(p);
  await btn(p,"Accept work").click();
  await field(p,"approved").check();
  await change(p,{cases:[{...row,coding:{...patch,head:local.base}}]});
  assert.ok(await btn(p,"Mark complete").isDisabled());
  await btn(p,"Cancel").click();
  await change(p,{cases:[{...row,coding:patch,threads:[{status:"unanswered",url:"https://github.com/owner/wallet/issues/7"}]}]});
  assert.equal(await btn(p,"Accept work").count(),0);
  assert.equal(await btn(p,"Request changes").count(),0);
  assert.deepEqual(await values(p),[]);
});

test("A cancelled retry can remain uncertain. Even stale uncertainty blocks another run",async t=>{
  const job={...patch,status:"queued",submit_pr:true};
  const p=await app(t,{cases:[{...row,coding:job}]});
  await open(p);
  await btn(p,"Cancel coding").click();
  assert.match(await p.locator("dialog").innerText(),/Check GitHub separately/);
  await btn(p,"Cancel job").click();
  await change(p,{cases:[{...row,coding:{...job,status:"uncertain",current:false}}]});
  assert.equal(await btn(p,"Code this issue").count(),0);
  assert.equal(await btn(p,"Check and retry PR").count(),0);
  assert.match(await p.locator(".oc-info").innerText(),/Check pull request/);
  for (const status of ["ready","opened"]) for (const current of [false,true]) {
    await change(p,{cases:[{...row,coding:{...patch,status,current}}]});
    assert.equal(await btn(p,"Code this issue").count(),current?0:1);
  }
  for (const status of ["opened","accepted"]) {
    await change(p,{cases:[{...row,coding:{...patch,status,current:false,pr_url:"https://github.com/owner/wallet/pull/7"}}]});
    assert.equal(await btn(p,"Code this issue").count(),0);
    assert.ok(await p.locator(".oc-coding a").isVisible());
  }
  assert.equal((await values(p)).length,1);
});

test("Rescheduling preserves current evidence and the next review uses the new case revision",async t=>{
  const p=await app(t,{cases:[{...row,coding:patch}]});
  await open(p);
  await p.locator(".oc-patch summary").click();
  await change(p,{cases:[{...row,revision:4,due_at:row.due_at+3600,coding:{...patch,revision:4}}]});
  assert.ok(await p.locator(".oc-patch pre").isVisible());
  assert.equal(await btn(p,"Code this issue").count(),0);
  await btn(p,"Accept work").click();
  await field(p,"approved").check();
  await btn(p,"Mark complete").click();
  assert.equal((await values(p))[0].revision,4);
});
