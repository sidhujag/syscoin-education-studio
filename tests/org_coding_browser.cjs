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
      if (window.conflict) throw Object.assign(Error(window.conflict),{status:409});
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

test("The optional Marketing brief is bound to PR approval and the selected repository",async t=>{
  const p=await app(t,{cases:[],repositories:[repo,local]},320);
  await btn(p,"Assign issue").click();
  const pr=field(p,"submit_pr"), marketing=field(p,"marketing"), approved=field(p,"approved");
  await field(p,"repo").selectOption(repo.name);
  await field(p,"description").fill("Keep the trailing zero.");
  assert.ok(await marketing.isHidden());
  await pr.check();
  assert.equal(await marketing.isChecked(),false);
  await approved.check();
  await marketing.check();
  assert.equal(await approved.isChecked(),false);
  const scope=await p.locator("dialog").innerText();
  assert.match(scope,/Optional.*Marketing drafts after PR confirmation.*release, adoption or design.*Skip routine fixes/);
  assert.match(scope,/Marketing chooses the angle and channels.*Aster reviews.*private use.*delegate review/);
  assert.match(scope,/Only you can approve publication.*organization turns.*No posts are published/);
  await pr.uncheck();
  assert.ok(await marketing.isHidden());
  await pr.check();
  assert.equal(await marketing.isChecked(),false);
  await marketing.check();
  await field(p,"repo").selectOption(local.name);
  assert.ok(await marketing.isHidden());
  assert.equal(await marketing.isChecked(),false);
  await field(p,"repo").selectOption(repo.name);
  await pr.check();
  await marketing.check();
  await approved.check();
  await fits(p);
  await btn(p,"Start coding").click();
  assert.deepEqual(await values(p),[{action:"code_issue",description:"Keep the trailing zero.",repo:repo.name,
    base:repo.base,registration:repo.registration,approved:true,submit_pr:true,marketing:true}]);
});

for (const pending of [false,true]) test("A PR retry "+(pending?"retains":"can add")+" a Marketing request",async t=>{
  const job={...patch,submit_pr:pending,status:pending?"uncertain":"ready",marketing_requested:pending};
  const p=await app(t,{cases:[{...row,coding:job}]},320);
  await open(p);
  const action=pending?"Check and retry PR":"Open pull request";
  await btn(p,action).click();
  const marketing=field(p,"marketing"), approved=field(p,"approved");
  assert.equal(await marketing.isChecked(),pending);
  assert.equal(await marketing.isDisabled(),pending);
  assert.doesNotMatch(await p.locator("dialog").innerText(),/No more Codex calls/);
  if (pending) {
    assert.match(await p.locator("dialog").innerText(),/Already requested/);
  } else {
    await approved.check();
    await marketing.check();
    assert.equal(await approved.isChecked(),false);
  }
  await approved.check();
  await fits(p);
  await btn(p.locator("dialog"),action).click();
  assert.deepEqual(await values(p),[{action:"retry_pr",case_id:7,revision:3,job_id:12,head:patch.head,
    approved:true,marketing:true}]);
});

const opened={...patch,status:"opened",submit_pr:true,pr_url:"https://github.com/owner/wallet/pull/7"};
const briefCommand={action:"brief_code",case_id:7,revision:3,job_id:12,head:patch.head,approved:true};
test("An interrupted PR retry cannot overwrite a newer Marketing choice",async t=>{
  const job={...patch,status:"uncertain",submit_pr:true,marketing_requested:false};
  const p=await app(t,{cases:[{...row,coding:job}]});
  await open(p);
  await btn(p,"Check and retry PR").click();
  await field(p,"marketing").check();
  await field(p,"approved").check();
  await p.evaluate(()=>window.drop=true);
  await btn(p.locator("dialog"),"Check and retry PR").click();
  const retry=btn(p,"Retry same request");
  assert.ok(await retry.isEnabled());
  assert.ok(await field(p,"marketing").isDisabled());
  await change(p,{cases:[{...row,coding:{...job,marketing_requested:true,request_id:"another-owner"}}]});
  assert.ok(await retry.isDisabled());
  assert.equal(await field(p,"approved").isChecked(),false);
  assert.equal((await values(p)).length,1);
});

test("A slow handoff without a project receipt waits for confirmation without another submission",async t=>{
  const p=await app(t,{cases:[{...row,coding:opened}]});
  await open(p);
  await btn(p,"Send to Marketing").click();
  await field(p,"approved").check();
  await p.evaluate(()=>window.wait=true);
  const submit=btn(p,"Create brief");
  await submit.click();
  assert.ok(await submit.isDisabled());
  await p.evaluate(()=>window.resume());
  await p.locator("dialog [role=alert]").filter({hasText:"confirm the coding receipt"}).waitFor();
  assert.ok(await submit.isDisabled());
  assert.doesNotMatch(await p.locator(".oc-notice").innerText(),/Aster brief/);
  await change(p,{cases:[{...row,coding:{...opened,request_id:"exact-receipt",marketing_project:31}}]});
  assert.ok(await p.locator("dialog").isHidden());
  assert.match(await p.locator(".oc-notice").innerText(),/Aster brief #31/);
  assert.deepEqual(await values(p),[briefCommand]);
});

for (const accepted of [false,true]) test("An "+(accepted?"accepted":"open")+" PR can be briefed once while stopped",async t=>{
  const job={...opened,status:accepted?"accepted":"opened",marketing_requested:!accepted};
  const item={...row,status:accepted?"answered":"unanswered",coding:job};
  const p=await app(t,{cases:[item],coding_enabled:false},320);
  if (accepted) await btn(p,"Recently completed 1").click();
  await open(p);
  const actions=p.locator(".oc-card[open] .oc-actions button[data-operation]");
  assert.ok(await actions.count()>1);
  assert.equal(await actions.last().getAttribute("data-operation"),"brief_code");
  assert.doesNotMatch(await actions.last().getAttribute("class") || "",/\bprimary\b/);
  if (!accepted) assert.match(await p.locator(".oc-coding").innerText(),/No brief yet.*Send to Marketing/);
  await btn(p,"Send to Marketing").click();
  const dialog=p.locator("dialog"), submit=btn(p,"Create brief");
  assert.equal(await dialog.locator("a").getAttribute("href"),job.pr_url);
  assert.ok((await dialog.innerText()).includes(job.head));
  assert.match(await dialog.innerText(),/organization turns.*No posts are published.*until you start it/);
  await submit.click();
  assert.deepEqual(await values(p),[]);
  await field(p,"approved").check();
  await fits(p);
  await p.evaluate(()=>window.result={case_id:7,revision:3,job_id:12,project_id:23});
  await submit.click();
  assert.deepEqual(await values(p),[briefCommand]);
  assert.match(await p.locator(".oc-notice").innerText(),/Aster brief #23/);
  assert.equal(await btn(p,"Send to Marketing").count(),0);
  await change(p,{cases:[{...item,updated_at:1800000001}]});
  assert.equal(await btn(p,"Send to Marketing").count(),0);
  const saved={...job,request_id:"exact-receipt",marketing_requested:true,marketing_project:23};
  await change(p,{cases:[{...item,coding:{...saved,marketing_phase:"owner"}}]});
  assert.match(await p.locator(".oc-coding").innerText(),/Aster brief #23.*Available for your review.*Open/);
  await change(p,{cases:[{...item,coding:{...saved,marketing_phase:"accepted"}}]});
  assert.match(await p.locator(".oc-coding").innerText(),/Aster brief #23.*History/);
  assert.ok(await btn(p,"View case").isVisible());
  await fits(p);
});

test("Lost Marketing acknowledgment recovers only the matching confirmed brief",async t=>{
  const p=await app(t,{cases:[{...row,coding:opened}]});
  await open(p);
  await btn(p,"Send to Marketing").click();
  await field(p,"approved").check();
  await p.evaluate(()=>window.drop=true);
  await btn(p,"Create brief").click();
  const saved={...opened,request_id:"exact-receipt",marketing_project:72,marketing_requested:true};
  for (const other of [{request_id:"elsewhere"},{head:local.base},{marketing_project:null},{id:55}]) {
    await change(p,{cases:[{...row,coding:{...saved,...other}}]});
    assert.ok(await p.locator("dialog").isVisible());
    assert.ok(await btn(p,"Retry same request").isDisabled());
  }
  await change(p,{cases:[{...row,coding:saved}]});
  assert.ok(await p.locator("dialog").isHidden());
  assert.equal(await p.evaluate(()=>window.cleared),true);
  assert.match(await p.locator(".oc-notice").innerText(),/Aster brief #72/);
  assert.deepEqual(await values(p),[briefCommand]);
});

test("Only the current confirmed PR can be sent, and a change cancels approval",async t=>{
  const p=await app(t);
  await open(p);
  for (const other of [{current:false},{pr_url:""},{status:"uncertain"},{marketing_project:12}]) {
    await change(p,{cases:[{...row,coding:{...opened,...other}}]});
    assert.equal(await btn(p,"Send to Marketing").count(),0);
  }
  for (const other of [{head:local.base},{pr_url:opened.pr_url+"5"},{marketing_project:12}]) {
    await change(p,{cases:[{...row,coding:opened}]});
    await btn(p,"Send to Marketing").click();
    await field(p,"approved").check();
    await change(p,{cases:[{...row,coding:{...opened,...other}}]});
    assert.equal(await field(p,"approved").isChecked(),false);
    assert.ok(await btn(p,"Create brief").isDisabled());
    await btn(p,"Cancel").click();
  }
  assert.deepEqual(await values(p),[]);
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

const improvement={enabled:false,revision:0,registration:"studio-1",base:"d".repeat(40),
  repo:"sidhujag/syscoin-education-studio",target:"main",
  active_job:null,submit_pr:false,can_submit:true,reason:"Ready when the organization runs.",
  opportunities:[{id:"layout",title:"Fix <i>layout</i>",count:3,latest_at:1800000000,criteria:"Fit a phone."}]};
const command={action:"improve_studio",revision:0,registration:improvement.registration,base:improvement.base,
  enabled:true,approved:true,submit_pr:false};
const enabled={...improvement,revision:1,enabled:true};
const fixes=p=>p.getByRole("button",{name:/^Studio fixes · /});
const permit=p=>field(p,"approved").check();
const enable=p=>btn(p,"Enable Studio fixes");

const signalWindow={total:9,counts:{queued:4,clarified:1,listening:3,direct_listen:1},
  handoff:{under_5s:1,under_15s:1,under_30s:1,over_30s:1,unknown:1},
  feedback:{delay:2,recovered:1}};
const signals=p=>p.locator("dialog .oc-voice");

test("Voice signals separate measured handoff from feedback and listening on a phone",async t=>{
  const voice={recent:signalWindow,previous:{total:0,counts:{},handoff:{},feedback:{}},
    week:{...signalWindow,total:11,counts:{...signalWindow.counts,expired:2}}};
  const p=await app(t,{improvement:{...improvement,voice}},320);
  await fixes(p).click();
  const panel=signals(p);
  assert.equal(await panel.evaluate(el=>el.open),false);
  await panel.locator("summary").click();
  const periods=panel.locator("div");
  assert.equal(await periods.count(),3);
  const latest=await periods.nth(0).innerText();
  assert.match(latest,/Latest 24 hours · 9 turns/);
  assert.match(latest,/Replies queued \(4\).*Clarifying questions queued \(1\).*Chose to listen \(3\)/);
  assert.match(latest,/Handoff timing · Under 5 s \(1\).*5 to under 15 s \(1\).*15 to under 30 s \(1\).*30 s or more \(1\).*Time unknown \(1\)/);
  assert.match(latest,/Feedback cues · Delay \(2\).*Recovery \(1\)/);
  assert.equal(await periods.nth(1).innerText(),"Previous 24 hours · 0 turns");
  assert.match(await periods.nth(2).innerText(),/Last 7 days · 11 turns[\s\S]*Expired \(2\)/);
  assert.match(await panel.innerText(),/processing to connector acceptance.*Playback time is unknown.*hints from words.*doesn’t infer vocal tone/);
  await fits(p);
  assert.deepEqual(await values(p),[]);
});

test("Voice details reject unrecognized labels, raw text and invalid totals without inventing values",async t=>{
  const voice={recent:{total:"private words",counts:{queued:"5",listening:-1,"Alex":3},
    handoff:{under_5s:1.5,unknown:2},feedback:{delay:true,lost_context:1,"<b>Alex</b>":4},
    name:"Alex",transcript:"private words"}};
  const p=await app(t,{improvement:{...enabled,voice}});
  await fixes(p).click();
  const panel=signals(p);
  await panel.locator("summary").click();
  const text=await panel.innerText();
  assert.match(text,/Latest 24 hours[\s\S]*Time unknown \(2\)[\s\S]*Lost context \(1\)/);
  assert.doesNotMatch(text,/Alex|private words|Replies queued|Previous 24|Last 7 days|Delay|0 turns|Under 5 s/);
  assert.deepEqual(await values(p),[]);
});

test("Empty voice signals disappear and live counts refresh without resetting unrelated approval",async t=>{
  const p=await app(t,{improvement});
  await fixes(p).click();
  const panel=signals(p);
  assert.ok(await panel.isHidden());
  await permit(p);
  const refresh=voice=>change(p,{improvement:{...improvement,voice}});
  await refresh({recent:{total:0,counts:{queued:0}},week:{feedback:{delay:0}}});
  assert.ok(await panel.isHidden());
  await refresh({recent:signalWindow});
  await panel.locator("summary").click();
  await refresh({recent:{total:1,counts:{delivery_failed:1},feedback:{missed_reply:1}}});
  assert.equal(await panel.evaluate(el=>el.open),true);
  assert.match(await panel.innerText(),/1 turn[\s\S]*Delivery failed \(1\)[\s\S]*Missed reply \(1\)/);
  assert.doesNotMatch(await panel.innerText(),/Replies queued|Handoff timing|Delay/);
  assert.ok(await field(p,"approved").isChecked());
  await refresh(null);
  assert.ok(await panel.isHidden());
  assert.equal(await panel.textContent(),"");
  await enable(p).click();
  assert.deepEqual(await values(p),[command]);
});

test("Studio fixes appear only for the registered checkout and start local even while stopped",async t=>{
  const p=await app(t,{improvement:null,coding_enabled:false},320);
  assert.equal(await fixes(p).count(),0);
  await change(p,{improvement:{...improvement,repo:"owner/other"}});
  assert.equal(await fixes(p).count(),0);
  await change(p,{improvement});
  assert.equal(await fixes(p).innerText(),"Studio fixes · Off");
  await fixes(p).click();
  const modal=p.locator("dialog");
  assert.match(await modal.innerText(),/one issue per 24 hours.*5 Codex calls.*isolated checkout.*No merge or deployment/);
  assert.match(await modal.innerText(),/sidhujag\/syscoin-education-studio/);
  assert.match(await modal.innerText(),/source code to Codex/);
  assert.ok((await modal.innerText()).includes(improvement.base));
  await modal.locator("summary").click();
  assert.ok((await modal.innerText()).includes("Fix <i>layout</i>"));
  await fits(p);
  assert.equal(await field(p,"submit_pr").isChecked(),false);
  await enable(p).click();
  await permit(p);
  await field(p,"approved").press("Enter");
  await enable(p).evaluate(n=>n.click());
  assert.deepEqual(await values(p),[]);
  await enable(p).click();
  assert.deepEqual(await values(p),[command]);
  assert.match(await modal.innerText(),/Waiting for refreshed/);
  await change(p,{improvement});
  assert.ok(await enable(p).isDisabled());
  await btn(p,"Close").click();
  assert.ok(await fixes(p).isDisabled());
  await change(p,{improvement:enabled});
  assert.equal(await fixes(p).innerText(),"Studio fixes · Local only");
  await fits(p);
});

test("Changing GitHub review requires fresh approval and disabling leaves the active job alone",async t=>{
  const p=await app(t,{improvement},320);
  await fixes(p).click();
  const pr=field(p,"submit_pr");
  for (const state of [true,false,true]) {
    await permit(p);
    await pr.setChecked(state);
    assert.equal(await field(p,"approved").isChecked(),false);
    await enable(p).click();
  }
  assert.deepEqual(await values(p),[]);
  assert.match(await p.locator("dialog").innerText(),/GitHub pull requests for human review/);
  await permit(p);
  await enable(p).click();
  await change(p,{improvement:{...enabled,submit_pr:true,active_job:8},coding_enabled:false});
  assert.equal(await fixes(p).innerText(),"Studio fixes · GitHub review");
  await fits(p);
  await fixes(p).click();
  assert.match(await p.locator("dialog").innerText(),/Active job #8[\s\S]*future assignments.*jobs can still finish/);
  await btn(p,"Disable Studio fixes").click();
  assert.deepEqual(await values(p),[{...command,submit_pr:true},{...command,enabled:false,revision:1}]);
  await change(p,{improvement:{...improvement,revision:2,active_job:8,can_submit:true}});
  await fixes(p).click();
  assert.equal(await field(p,"submit_pr").isChecked(),false);
  assert.equal(await field(p,"approved").isChecked(),false);
  await btn(p,"Cancel").click();
  await change(p,{improvement:enabled});
  assert.equal(await fixes(p).count(),0);
});

test("Local-only registrations cannot opt into GitHub and disabling remains available",async t=>{
  const p=await app(t,{improvement:{...improvement,can_submit:false}});
  await fixes(p).click();
  assert.equal(await field(p,"submit_pr").count(),0);
  await permit(p);
  await enable(p).click();
  await change(p,{improvement:{...enabled,can_submit:false}});
  await fixes(p).click();
  await btn(p,"Disable Studio fixes").click();
  assert.deepEqual(await values(p),[command,{...command,enabled:false,revision:1}]);
});

test("Studio fixes reject stale permission after a revision, repository or capability change",async t=>{
  const p=await app(t,{improvement});
  for (const settings of [{base:repo.base},{registration:"other"},{can_submit:false},{enabled:true},
    {submit_pr:true},{continuous:true},{target:"different"},{repo:"owner/other"},null,{revision:1}]) {
    await fixes(p).click();
    await field(p,"submit_pr").check();
    await permit(p);
    await change(p,{improvement:settings && {...improvement,...settings}});
    assert.equal(await field(p,"approved").isChecked(),false);
    assert.ok(await enable(p).isDisabled());
    await btn(p,"Cancel").click();
    if (!settings?.revision) await change(p,{improvement});
  }
  assert.deepEqual(await values(p),[]);
});

test("Continuous local fixes require separate approval and an exact cadence receipt",async t=>{
  const p=await app(t,{improvement:{...improvement,continuous:false,can_submit:false}},320);
  await fixes(p).click();
  const continuous=field(p,"continuous");
  assert.equal(await continuous.isChecked(),false);
  assert.equal(await field(p,"submit_pr").count(),0);
  for (const state of [true,false,true]) {
    await permit(p);
    await continuous.setChecked(state);
    assert.equal(await field(p,"approved").isChecked(),false);
    await enable(p).click();
  }
  assert.deepEqual(await values(p),[]);
  const text=await p.locator("dialog").innerText();
  assert.match(text,/independent fix.*awaits review.*5 Codex calls.*shared allowance/);
  assert.match(text,/recurring local fixes without the 24-hour limit/);
  assert.doesNotMatch(text,/one issue per 24 hours/);
  await fits(p);
  await p.evaluate(()=>window.drop=true);
  await permit(p);
  await enable(p).click();
  assert.ok(await continuous.isDisabled());
  await btn(p,"Retry same request").click();
  const request={...command,continuous:true};
  assert.deepEqual(await values(p),[request,request]);
  await change(p,{improvement:{...enabled,can_submit:false,continuous:false}});
  assert.equal(await p.evaluate(()=>window.cleared),undefined);
  assert.match(await p.locator("dialog .oc-alert").innerText(),/settings changed/);
  assert.ok(await btn(p,"Retry same request").isDisabled());
});

test("Changing an active cadence preserves the GitHub choice and never needs a disable cycle",async t=>{
  const current={...enabled,continuous:false,submit_pr:true,next_at:Math.floor(Date.now()/1000)+600};
  const p=await app(t,{improvement:current});
  await fixes(p).click();
  assert.match(await p.locator("dialog").innerText(),/24-hour limit ends/);
  const changeSettings=btn(p,"Change settings"), save=btn(p,"Save Studio settings");
  await changeSettings.click();
  assert.ok(await field(p,"submit_pr").isChecked());
  await permit(p);
  await save.click();
  assert.deepEqual(await values(p),[]);
  await field(p,"continuous").check();
  assert.equal(await field(p,"approved").isChecked(),false);
  await permit(p);
  await save.click();
  const next={...current,revision:2,continuous:true,next_at:0};
  await change(p,{improvement:next});
  assert.match(await fixes(p).innerText(),/GitHub review.*Continuous/);
  await fixes(p).click();
  assert.doesNotMatch(await p.locator("dialog").innerText(),/24-hour limit ends/);
  await changeSettings.click();
  assert.ok(await field(p,"continuous").isChecked());
  await field(p,"continuous").uncheck();
  await permit(p);
  await save.click();
  await change(p,{improvement:{...current,revision:3}});
  assert.equal(await fixes(p).innerText(),"Studio fixes · GitHub review");
  assert.deepEqual(await values(p),[{...command,revision:1,submit_pr:true,continuous:true},
    {...command,revision:2,submit_pr:true}]);
});

const localFix={case_id:7,id:12,status:"ready",head:patch.head,pr_url:"",current:true};
const openedFix={case_id:17,id:20,status:"opened",head:repo.base,
  pr_url:"https://github.com/"+improvement.repo+"/pull/62",current:true};
const fixRow=job=>({...row,id:job.case_id,title:"Fix "+job.id,coding:{...patch,...job,repo:improvement.repo}});
const reviews=p=>p.locator("dialog details").filter({hasText:"Awaiting review"});
test("Waiting reviews stay distinct from active work and link to the exact case on mobile",async t=>{
  const jobs=[localFix,openedFix];
  const state={...enabled,continuous:true,active_job:21,submit_pr:true,pending_reviews:jobs};
  const p=await app(t,{improvement:state,cases:jobs.map(fixRow)},320);
  await p.getByRole("searchbox").fill("Something else");
  assert.match(await fixes(p).innerText(),/2 to review/);
  await fixes(p).click();
  const list=reviews(p);
  await list.locator("summary").click();
  assert.match(await p.locator("dialog").innerText(),/Active job #21/);
  assert.match(await list.innerText(),/Job #12 · Local patch ready · dddddddddd/);
  assert.match(await list.innerText(),/Job #20 · Pull request open · aaaaaaaaaa/);
  const link=list.getByRole("link",{name:/GitHub PR #62/});
  assert.equal(await link.getAttribute("href"),openedFix.pr_url);
  assert.equal(await link.getAttribute("rel"),"noopener noreferrer");
  await fits(p);
  await change(p,{improvement:{...state,active_job:null,last_job:openedFix,pending_reviews:[openedFix]}});
  assert.equal(await list.evaluate(node=>node.open),true);
  assert.equal(await btn(p,"Case #7").count(),0);
  assert.doesNotMatch(await p.locator("dialog").innerText(),/Active job|Job #12/);
  await btn(p,"Case #17").click();
  assert.equal(await p.locator("dialog").isVisible(),false);
  assert.equal(await p.locator(".oc-card[open] .oc-coding").getAttribute("data-job-id"),"20");
  assert.ok(await p.locator(".oc-card[open]>summary").evaluate(n=>n===document.activeElement));
  assert.deepEqual(await values(p),[]);
});

test("Review links refresh even when fixes are off, without approving or switching a job",async t=>{
  const incoming={...openedFix,current:false,pr_url:"https://github.com/owner/other/pull/62"};
  const state={...improvement,pending_reviews:[incoming],continuous:false};
  const p=await app(t,{improvement:state,cases:[fixRow({...openedFix,id:23})]});
  await fixes(p).click();
  await reviews(p).locator("summary").click();
  assert.equal(await reviews(p).getByRole("link").count(),0);
  assert.ok(await btn(p,"Case #17").isDisabled());
  assert.match(await reviews(p).innerText(),/Out of date/);
  await permit(p);
  await change(p,{improvement:{...state,pending_reviews:[openedFix]},cases:[fixRow(openedFix)]});
  assert.ok(await btn(p,"Case #17").isEnabled());
  assert.equal(await reviews(p).getByRole("link").count(),1);
  await change(p,{improvement:{...state,pending_reviews:[]}});
  assert.equal(await reviews(p).count(),0);
  assert.ok(await field(p,"approved").isChecked());
  await change(p,{improvement:state});
  await change(p,{improvement:{...state,registration:"other"}});
  assert.equal(await reviews(p).count(),0);
  assert.equal(await field(p,"approved").isChecked(),false);
  assert.deepEqual(await values(p),[]);
});

test("A lost settings response retries the identical snapshot until the board confirms it",async t=>{
  const p=await app(t,{improvement});
  await fixes(p).click();
  await permit(p);
  await p.evaluate(()=>window.drop=true);
  await enable(p).click();
  assert.ok(await field(p,"submit_pr").isDisabled());
  await change(p,{improvement:{...improvement,reason:"Waiting for a signal."}});
  await btn(p,"Retry same request").click();
  assert.deepEqual(await values(p),[command,command]);
  await change(p,{improvement:enabled});
  assert.equal(await p.evaluate(()=>window.cleared),true);
  assert.equal(await p.locator("dialog").isVisible(),false);
  assert.equal(await fixes(p).innerText(),"Studio fixes · Local only");
});

test("A conflicting change never adopts an old response or allows blind resubmission",async t=>{
  const p=await app(t,{improvement});
  await fixes(p).click();
  await permit(p);
  await p.evaluate(()=>window.wait=true);
  await enable(p).click();
  await change(p,{improvement:{...enabled,submit_pr:true}});
  await p.evaluate(()=>window.resume());
  assert.ok(await enable(p).isDisabled());
  assert.equal(await p.evaluate(()=>window.cleared),undefined);
  await btn(p,"Close").click();
  await fixes(p).click();
  await p.evaluate(()=>window.conflict="Review the current Studio improvement permission first.");
  await btn(p,"Disable Studio fixes").click();
  assert.ok(await btn(p,"Disable Studio fixes").isDisabled());
  assert.match(await p.locator("dialog .oc-alert").innerText(),/current Studio improvement permission/);
  assert.equal(await btn(p,"Retry same request").count(),0);
  assert.deepEqual(await values(p),[command,{...command,enabled:false,revision:1}]);
});

test("Re-pinning can start a fresh revision sequence without inheriting an old approval or pending receipt",async t=>{
  const p=await app(t,{improvement:{...improvement,revision:12}});
  const newPin={...improvement,registration:"studio-2",base:repo.base};
  await fixes(p).click();
  await field(p,"submit_pr").check();
  await permit(p);
  await change(p,{improvement:newPin});
  assert.ok(await enable(p).isDisabled());
  await btn(p,"Cancel").click();
  await fixes(p).click();
  assert.equal(await field(p,"submit_pr").isChecked(),false);
  assert.equal(await field(p,"approved").isChecked(),false);
  await permit(p);
  await enable(p).click();
  await btn(p,"Close").click();
  await change(p,{improvement:{...newPin,registration:"studio-3"}});
  assert.ok(await fixes(p).isEnabled());
  assert.deepEqual(await values(p),[{...command,registration:"studio-2",base:repo.base}]);
});

test("A fresh matching board can finish a pending Studio request before the response arrives",async t=>{
  const p=await app(t,{improvement});
  await p.evaluate(()=>window.wait=true);
  await fixes(p).click();
  await permit(p);
  await enable(p).click();
  await change(p,{improvement:enabled});
  assert.equal(await fixes(p).innerText(),"Studio fixes · Local only");
  assert.equal(await p.evaluate(()=>window.cleared),true);
  await fixes(p).click();
  await p.evaluate(()=>window.resume());
  assert.ok(await btn(p,"Disable Studio fixes").isEnabled());
  assert.deepEqual(await values(p),[command]);
});

const failedFix={id:12,case_id:7,case_revision:3,status:"failed",head:"",current:false,closeable:true};
const closable={...enabled,active_job:12,last_job:failedFix};
const closeCommand={action:"close_improvement",case_id:7,job_id:12,revision:3,approved:true};
const closeOption=p=>btn(p,"Close without a fix");
const outdated={...openedFix,dismissible:true,current:false,case_revision:3};
const retirement={action:"close_improvement",approved:true,case_id:17,job_id:20,revision:3,head:outdated.head};
const queue={...enabled,active_job:21,last_job:{id:21,case_id:18,status:"working",current:true},
  pending_reviews:[localFix,outdated]};
const retireOption=p=>btn(p,"Retire review for case #17");
const retire=p=>btn(p,"Retire review");
async function openReviews(p) {
  await fixes(p).click();
  await reviews(p).locator("summary").click();
}
test("Retiring a stale PR is a separate explicit local decision for the exact reviewed head",async t=>{
  const p=await app(t,{improvement:queue,cases:queue.pending_reviews.map(fixRow)},320);
  await openReviews(p);
  assert.equal(await btn(p,"Retire review for case #7").count(),0);
  await retireOption(p).click();
  const modal=p.locator("dialog");
  assert.match(await modal.innerText(),/only retires.*Studio.*no approval.*no changes on GitHub/);
  assert.match(await modal.innerText(),/Case #17 · Job #20/);
  assert.ok((await modal.innerText()).includes(outdated.head));
  await fits(p);
  await retire(p).click();
  await permit(p);
  await field(p,"approved").press("Enter");
  await retire(p).evaluate(n=>n.click());
  await btn(p,"Cancel").click();
  assert.deepEqual(await values(p),[]);
  await openReviews(p);
  await retireOption(p).click();
  assert.equal(await field(p,"approved").isChecked(),false);
  await permit(p);
  await change(p,{improvement:{...queue,active_job:null,last_job:localFix}});
  assert.ok(await field(p,"approved").isChecked());
  await p.evaluate(()=>window.result={case_id:17,job_id:20,revision:4});
  await retire(p).click();
  assert.deepEqual(await values(p),[retirement]);
  assert.match(await p.locator(".oc-notice").innerText(),/Studio review retired.*No approval.*GitHub is unchanged/);
  assert.match(await fixes(p).innerText(),/1 to review/);
  await openReviews(p);
  assert.equal(await retireOption(p).count(),0);
  assert.ok(await btn(p,"Case #7").isEnabled());
});

test("Current, unauthorized, malformed and mismatched reviews cannot be retired",async t=>{
  const p=await app(t,{improvement:queue,cases:[fixRow(outdated)]});
  await openReviews(p);
  const refresh=job=>change(p,{improvement:{...queue,pending_reviews:[job]},cases:[fixRow(job)]});
  for (const variant of [{current:true},{current:undefined},{dismissible:false},{dismissible:1},
    {case_revision:0},{case_revision:"3"},{status:"working"},{head:""},{head:42},{head:"a".repeat(39)},
    {head:"a".repeat(41)},{head:"x".repeat(40)},{head:"a".repeat(40)+"\n"}]) {
    await refresh({...outdated,...variant});
    assert.equal(await retireOption(p).count(),0,JSON.stringify(variant));
  }
  await refresh(outdated);
  await change(p,{cases:[fixRow({...outdated,head:"e".repeat(40)})]});
  assert.equal(await retireOption(p).count(),0);
  assert.deepEqual(await values(p),[]);
});

test("Changing a stale review invalidates the owner confirmation even at the same grant revision",async t=>{
  const p=await app(t,{improvement:queue,cases:[fixRow(outdated)]});
  for (const variant of [{head:repo.base.slice(0,39)+"b"},{current:true},{dismissible:false},
      {id:23},{case_revision:4},{status:"ready"},{pr_url:outdated.pr_url+"1"},null]) {
    await openReviews(p);
    await retireOption(p).click();
    await permit(p);
    const next={...outdated,...variant};
    await change(p,{improvement:{...queue,pending_reviews:variant?[next]:[]},
      cases:[{...fixRow(next),revision:next.case_revision}]});
    assert.ok(await retire(p).isDisabled());
    assert.equal(await field(p,"approved").isChecked(),false);
    await btn(p,"Cancel").click();
    await change(p,{improvement:queue,cases:[fixRow(outdated)]});
  }
  assert.deepEqual(await values(p),[]);
});

test("Retiring a local SHA-256 review recovers only the matching closure and request after a lost response",async t=>{
  const job={...localFix,dismissible:true,current:false,case_revision:3,head:"f".repeat(64)};
  const state={...improvement,pending_reviews:[job]};
  const p=await app(t,{improvement:state,cases:[fixRow(job)]});
  await openReviews(p);
  await btn(p,"Retire review for case #7").click();
  await p.evaluate(()=>window.drop=true);
  await permit(p);
  await retire(p).click();
  await btn(p,"Retry same request").click();
  const action={...closeCommand,head:job.head};
  assert.deepEqual(await values(p),[action,action]);
  const closed=(request_id,head)=>change(p,{improvement:{...state,pending_reviews:[]},
    cases:[{...fixRow({...job,head}),revision:4,status:"answered",
      history:[{operation:"close_improvement",request_id,revision:4,at:1800000000}]}]});
  await closed("other",job.head);
  await closed("exact-receipt","c".repeat(64));
  assert.equal(await p.evaluate(()=>window.cleared),undefined);
  await closed("exact-receipt",job.head);
  assert.equal(await p.evaluate(()=>window.cleared),true);
  assert.match(await p.locator(".oc-notice").innerText(),/Studio review retired/);
});

test("Disabling and changing settings with the stale review expanded never request retirement",async t=>{
  const p=await app(t,{improvement:queue,cases:[fixRow(outdated)]});
  await openReviews(p);
  assert.ok(await retireOption(p).isVisible());
  await btn(p,"Change settings").click();
  await field(p,"continuous").check();
  await permit(p);
  await btn(p,"Save Studio settings").click();
  await change(p,{improvement:{...queue,continuous:true,revision:2}});
  await openReviews(p);
  assert.ok(await retireOption(p).isVisible());
  await btn(p,"Disable Studio fixes").click();
  assert.deepEqual(await values(p),[{...command,revision:1,continuous:true},{...command,enabled:false,revision:2}]);
});

test("Closing a failed Studio case is a separate explicit owner decision with no job or PR",async t=>{
  const p=await app(t,{improvement:closable,coding_enabled:false},320);
  await fixes(p).click();
  await closeOption(p).click();
  assert.match(await p.locator("dialog").innerText(),/won’t rerun tests, open a pull request/);
  await fits(p);
  await btn(p,"Close case").click();
  await permit(p);
  await field(p,"approved").press("Enter");
  assert.deepEqual(await values(p),[]);
  await p.evaluate(()=>window.result={case_id:7,job_id:12,revision:4});
  await btn(p,"Close case").click();
  assert.deepEqual(await values(p),[closeCommand]);
  assert.match(await p.locator(".oc-notice").innerText(),/closed without a fix/);
  await fixes(p).click();
  assert.match(await p.locator("dialog").innerText(),/Closed without a fix/);
  assert.equal(await closeOption(p).count(),0);
});

test("Only the current closeable Studio job can be closed, even at the same grant revision",async t=>{
  const p=await app(t,{improvement:closable});
  await fixes(p).click();
  await closeOption(p).click();
  await permit(p);
  await change(p,{improvement:{...closable,last_job:{...failedFix,case_revision:4}}});
  assert.ok(await btn(p,"Close case").isDisabled());
  assert.equal(await field(p,"approved").isChecked(),false);
  await btn(p,"Cancel").click();
  await fixes(p).click();
  await change(p,{improvement:{...closable,last_job:{...failedFix,closeable:false,status:"working",current:true}}});
  assert.match(await p.locator("dialog").innerText(),/Job #12 · Coding/);
  assert.equal(await closeOption(p).count(),0);
  await btn(p,"Cancel").click();
  await fixes(p).click();
  assert.match(await p.locator("dialog").innerText(),/Job #12 · Coding/);
  assert.equal(await closeOption(p).count(),0);
  assert.deepEqual(await values(p),[]);
});

test("A lost Studio close response recovers only the exact job and next case revision",async t=>{
  const p=await app(t,{improvement:closable});
  await fixes(p).click();
  await closeOption(p).click();
  await permit(p);
  await p.evaluate(()=>window.drop=true);
  await btn(p,"Close case").click();
  assert.ok(await btn(p,"Retry same request").isEnabled());
  const outcome={...failedFix,case_revision:4,owner_review:"closed",closeable:false};
  await change(p,{improvement:{...enabled,last_job:{...outcome,id:13}}});
  assert.equal(await p.evaluate(()=>window.cleared),undefined);
  await change(p,{improvement:{...enabled,last_job:outcome}});
  assert.equal(await p.evaluate(()=>window.cleared),true);
  assert.deepEqual(await values(p),[closeCommand]);
  await fixes(p).click();
  assert.match(await p.locator("dialog").innerText(),/Closed without a fix/);
  assert.equal(await closeOption(p).count(),0);
});
