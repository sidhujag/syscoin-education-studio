// Synthetic owner desk snapshots only. No service, real account, or model.
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");

let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(async()=>browser?.close());
const origin="http://localhost:39371";
const button=(p,name)=>p.getByRole("button",{name,exact:true});
const log=p=>p.evaluate(()=>f.sent);
async function desk(t,width=960) {
  const p=await browser.newPage({viewport:{width,height:920},serviceWorkers:"block"});
  p.setDefaultTimeout(2500);
  const errors=[];
  p.on("pageerror",e=>errors.push(e.message));
  t.after(async()=>{await p.close();assert.deepEqual(errors,[]);});
  await p.route("**/*",route=>{
    const u=new URL(route.request().url());
    if (u.origin===origin && route.request().method()==="GET") {
      if (u.pathname==="/") return route.fulfill({contentType:"text/html; charset=utf-8",body:
        '<!doctype html><meta name="viewport" content="width=device-width"><link rel="stylesheet" href="/organization.css">'+
        '<link rel="stylesheet" href="/org-studio.css"><link rel="stylesheet" href="/org-weekly.css">'+
        '<script src="/org-weekly.js"></script><script src="/org-studio.js"></script><main class="shell" id="studio-overview"></main>'});
      if (["/organization.css","/org-weekly.css","/org-studio.css","/org-weekly.js","/org-studio.js"].includes(u.pathname))
        return route.fulfill({path:path.join(__dirname,"../web",u.pathname)});
    }
    errors.push(u.href);
    return route.abort();
  });
  await p.goto(origin);
  await p.evaluate(()=>{
    const f=window.f={sent:[]};
    f.exp={id:91,case_id:7,status:"running",goal:"successful_quickstarts",target:5,start:1800000000,end:1800604800};
    f.report={from_at:1799697600,to_at:1800302400,experiment:null,
      unanswered:9,repeat_questions:0,response_seconds:5409,responses:12,
      topics:[{topic:"Pali",count:4},{topic:"Quickstart",count:2}],
      unresolved_deliveries:3,uncertain_replies:2,flagged_media:1,
      note:"Counts cannot be attributed to an author or an experiment.",
      accounts:[{platform:"x",source:"Owner import",account:17,from:"2026-11-01",to:"2026-11-07",
        metrics:{returning_readers:{total:3,delta:null},followers:{total:80,delta:-3}}},
        {platform:"x",source:"Postmill",account:17,from:"2026-11-08",to:"2026-11-14",
        metrics:{returning_readers:{total:9,delta:2}}}]};
    f.cases=[{id:7,revision:4,status:"reopened",title:"Help newcomers run their first node",lead_name:"Mika Soren"},
       {id:8,revision:2,status:"answered",title:"Closed case"}];
    f.view=StudioWeekly.mount({act:async(payload,elem)=>{
      if (!(elem instanceof HTMLButtonElement)) throw Error("Missing button");
      f.sent.push(payload);
      if (f.hold) await new Promise(done=>{f.resume=done;});
      if (f.fail) throw Error("Check this case first.");
      const status=payload.decision==="review" ? "reviewed" : payload.decision==="cancel" ? "cancelled" : "running";
      return {ok:true,case_id:payload.case_id,experiment_id:f.badReceipt?92:91,status};
    }});
    document.querySelector("main").append(f.view.root);
    f.paint=()=>f.view.update({signals:{weekly:f.report},cases:{cases:f.cases}});
    f.paint();
  });
  await p.locator(".swk-toggle").click();
  return p;
}

const suggestion={priority:"Quickstart",next_action:"Test a shorter setup guide.",
  why:"Setup accounts for four unanswered questions.",
  measure:"Count successful quickstarts in seven days.",
  evidence:["Setup questions rose from two to four.","Verified replies fell from 14 to 12."]};

test("A weekly suggestion explains one action and links to the existing form without assigning it",async t=>{
  const p=await desk(t,1180),card=p.locator(".swk-adoption");
  assert.ok(await card.isHidden());
  await p.evaluate(a=>{f.report.adoption=a;f.paint();},suggestion);
  assert.match(await card.innerText(),/Next experiment · Quickstart/);
  for (const text of [suggestion.next_action,suggestion.why]) assert.ok(await card.getByText(text).isVisible());
  assert.ok(await card.getByText(suggestion.measure).isHidden());
  await card.getByText("Measurement and evidence").click();
  assert.ok(await card.getByText(suggestion.measure).isVisible());
  assert.deepEqual(await card.locator("li").allTextContents(),suggestion.evidence);
  const source=p.getByLabel("Open case");
  await button(p,"Go to experiment form").click();
  assert.ok(await source.evaluate(el=>el===document.activeElement));
  assert.equal(await source.inputValue(),"");
  await source.selectOption("7/4");
  await p.getByLabel("Measure").selectOption("successful_quickstarts");
  await p.getByLabel("Target").fill("5");
  await p.evaluate(()=>{f.report.adoption.why="Five questions now concern setup.";f.paint();});
  assert.ok(await card.getByText("Five questions now concern setup.").isVisible());
  assert.ok(await card.getByText(suggestion.measure).isVisible());
  assert.deepEqual(await log(p),[]);
  await button(p,"Assign experiment").click();
  assert.deepEqual(await log(p),[{action:"assign_experiment",case_id:7,revision:4,goal:"successful_quickstarts",target:5}]);
  await p.evaluate(()=>{f.report.experiment=f.exp;f.paint();});
  assert.ok(await button(p,"Go to experiment form").isHidden());
  assert.ok(await p.locator("progress").isVisible());
});

test("Phone suggestions handle no comparisons, respect closed cases and clear on lock",async t=>{
  const p=await desk(t,320),card=p.locator(".swk-adoption");
  await p.evaluate(a=>{f.report.adoption={...a,evidence:[]};f.cases=[];f.paint();},suggestion);
  await card.getByText("How to measure it").click();
  assert.ok(await card.getByText(suggestion.measure).isVisible());
  assert.ok(await card.locator("ul").isHidden());
  assert.ok(await button(p,"Go to experiment form").isHidden());
  await p.evaluate(()=>{
    f.report.adoption.evidence=["<img src=x>","a".repeat(130),"More replies","No prior week"];
    f.paint();
  });
  assert.equal(await card.locator("li").count(),4);
  assert.equal(await card.locator("li").first().innerText(),"<img src=x>");
  assert.equal(await p.locator("img").count(),0);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await p.evaluate(()=>{delete f.report.adoption;f.paint();});
  assert.ok(await card.isHidden());
  assert.doesNotMatch(await card.textContent(),/shorter setup|More replies/);
  await p.evaluate(a=>{f.report.adoption=a;f.paint();},suggestion);
  assert.ok(await card.getByText(suggestion.measure).isHidden());
  await p.evaluate(()=>f.view.hide());
  assert.doesNotMatch(await card.textContent(),/shorter setup|successful quickstarts|Quickstart|Verified replies/);
  assert.deepEqual(await log(p),[]);
});

test("Completed accounts stay separate, unknowns stay unknown, and the panel fits on phones",async t=>{
  const p=await desk(t,320);
  await p.getByText("Audience by account",{exact:true}).click();
  assert.equal(await p.locator(".swk-account").count(),2);
  const text=await p.locator("main").innerText();
  assert.match(text,/1h 30m 9s/);
  assert.match(text,/No comparison/);
  assert.match(text,/Owner import/);
  assert.match(text,/Postmill/);
  assert.match(text,/-3/);
  assert.match(text,/\+2/);
  await p.evaluate(()=>{
    Object.assign(f.report,{unanswered:null,repeat_questions:null,response_seconds:null,topics:null});
    f.cases[0].title="<img src=x>"+"a".repeat(100);
    f.paint();
  });
  assert.equal(await p.locator(".swk-evidence dd").filter({hasText:"Unavailable"}).count(),3);
  assert.equal(await p.locator("img").count(),0);
  for (const width of [320,390,760,1080]){
    await p.setViewportSize({width,height:920});
    assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true,String(width));
  }
  assert.deepEqual(await log(p),[]);
});

test("Ordinary polling preserves the plan, while a new revision requires reselecting the open case",async t=>{
  const p=await desk(t);
  const source=p.getByLabel("Open case"),target=p.getByLabel("Target");
  assert.equal(await source.locator("option").count(),2);
  await source.selectOption({index:1});
  await p.getByLabel("Measure").selectOption("repeat_questions");
  await target.fill("0");
  await p.evaluate(()=>{f.report.to_at++;f.report.responses++;f.paint();});
  assert.equal(await target.inputValue(),"0");
  assert.equal(await source.inputValue(),"7/4");
  await p.evaluate(()=>{f.cases[0].revision++;f.paint();});
  await button(p,"Assign experiment").click();
  assert.deepEqual(await log(p),[]);
  await source.selectOption({index:1});
  await target.fill("9.1");
  await button(p,"Assign experiment").click();
  assert.deepEqual(await log(p),[]);
  await target.fill("0");
  await target.press("Enter");
  assert.deepEqual(await log(p),[]);
  await button(p,"Assign experiment").click();
  assert.deepEqual(await log(p),[{action:"assign_experiment",case_id:7,revision:5,goal:"repeat_questions",target:0}]);
  assert.ok(await button(p,"Assign experiment").isDisabled());
});

test("An active experiment cannot be reviewed early, and cancelling discards the result",async t=>{
  const p=await desk(t);
  await p.evaluate(()=>{f.report.experiment=f.exp; f.paint();});
  assert.equal(await button(p,"Save review").count(),0);
  assert.equal(await button(p,"Assign experiment").count(),0);
  assert.equal(await p.locator("progress").evaluate(el=>el.position),0.5);
  p.once("dialog",d=>d.dismiss());
  await button(p,"Cancel experiment").click();
  assert.deepEqual(await log(p),[]);
  p.once("dialog",d=>d.accept());
  await button(p,"Cancel experiment").click();
  assert.deepEqual(await log(p),[{action:"review_experiment",experiment_id:91,case_id:7,decision:"cancel"}]);
});

for (const count of ["","0","8"]) test("Review keeps the owner count "+(count || "unreported")+" distinct",async t=>{
  const p=await desk(t);
  await p.evaluate(()=>{f.report.experiment={...f.exp,status:"due"};f.hold=true;f.paint();});
  const result=p.getByLabel("Successful quickstarts (optional)");
  await result.fill(count);
  await button(p,"Save review").click();
  assert.ok(await result.isDisabled());
  const expected={action:"review_experiment",case_id:7,experiment_id:91,decision:"review"};
  if (count) expected.successful_quickstarts=Number(count);
  assert.deepEqual(await log(p),[expected]);
  await p.evaluate(()=>{
    f.report.experiment={...f.exp,status:"reviewed",responses:37,successful_quickstarts:0,
      accounts:[{platform:"x",source:"Owner import",account:9,ends_on:"2026-11-12",returning_readers:43}]};
    f.paint();
    f.resume();
  });
  await p.getByText("Results saved at review").click();
  const saved=await p.locator(".swk-controls details").innerText();
  assert.match(saved,/37/);
  assert.match(saved,/43/);
  assert.equal(await p.locator(".swk-notice").textContent(),"");
  assert.equal(await button(p,"Save review").count(),0);
});

test("A declined command retains the entered count, and hiding clears sensitive fields",async t=>{
  const p=await desk(t);
  await p.evaluate(()=>{f.fail=true;f.report.experiment={...f.exp,status:"due"};f.paint();});
  await p.getByLabel("Successful quickstarts (optional)").fill("7");
  await button(p,"Save review").click();
  await p.getByText("Check this case first.").waitFor();
  assert.equal(await p.locator("input").inputValue(),"7");
  await p.evaluate(()=>f.view.hide());
  assert.ok(await p.locator(".swk-weekly").isHidden());
  assert.equal(await p.locator(".swk-weekly input").count(),0);
  await p.evaluate(()=>{f.paint();f.view.update({signals:{}});});
  assert.ok(await p.locator(".swk-weekly").isHidden());
  await p.evaluate(()=>f.view.destroy());
  assert.equal(await p.locator("main > *").count(),0);
});

test("A receipt for a different experiment cannot confirm an owner's review",async t=>{
  const p=await desk(t);
  await p.evaluate(()=>{f.badReceipt=true;f.report.experiment={...f.exp,status:"due"};f.paint();});
  await p.getByLabel("Successful quickstarts (optional)").fill("4");
  await button(p,"Save review").click();
  await p.getByText(/Couldn’t confirm the change/).waitFor();
  assert.equal(await p.locator("input").inputValue(),"4");
  assert.equal((await log(p)).length,1);
});

test("Aster's desk mounts and clears the report and a seven-day plan without a live service",async t=>{
  const p=await desk(t,390);
  await p.evaluate(()=>{
    f.view.destroy();
    const state={config:{enabled:false},members:[{id:"coordinator",name:"Aster Venn"}]};
    const board={cases:{cases:f.cases},signals:{weekly:f.report},items:[],counts:{},heads:{},at:f.report.to_at};
    f.view=AsterDesk.mount(document.querySelector("main"),{
      request:async path=>{
        if (path!=="/organization/studio") throw Error("Unexpected request");
        return structuredClone(board);
      },
      act:async payload=>{
        f.sent.push(payload);
        f.report.experiment={...f.exp,goal:payload.goal,target:payload.target};
        f.view.update(state);
        return {case_id:7,experiment_id:91,status:"running"};
      }
    });
    f.view.update(state);
  });
  await p.locator(".swk-toggle").click();
  await p.getByLabel("Open case").selectOption({index:1});
  await p.getByLabel("Measure").selectOption("response_seconds");
  await p.getByLabel("Target").fill("90");
  await button(p,"Assign experiment").click();
  await p.locator(".swk-badge").filter({hasText:"In progress"}).waitFor();
  assert.deepEqual(await log(p),[{action:"assign_experiment",case_id:7,revision:4,goal:"response_seconds",target:90}]);
  assert.equal(await p.locator(".swk-notice").innerText(),"");
  await p.evaluate(()=>f.view.hide());
  assert.ok(await p.locator(".swk-weekly").isHidden());
  assert.doesNotMatch(await p.locator(".swk-weekly").textContent(),/Owner import|Postmill|Pali|Help newcomers|In progress/);
  await p.evaluate(()=>f.view.destroy());
  assert.equal(await p.locator("main > *").count(),0);
});

test("An older review stays separate from the live week and unknown counts remain unavailable",async t=>{
  const p=await desk(t,320);
  await p.evaluate(()=>{
    f.cases=[];
    Object.assign(f.report,{experiment:{...f.exp,status:"reviewed",goal:"returning_readers",accounts:[],
      repeat_questions:8},flagged_media:null,unresolved_deliveries:2});
    f.paint();
  });
  await p.getByText("Results saved at review").click();
  const text=await p.locator(".swk-controls details").innerText();
  assert.match(text,/Returning readers\s+Unavailable/);
  assert.match(text,/Repeat questions\s+8/);
  assert.match(await p.locator(".swk-evidence").innerText(),/Known unresolved deliveries/);
  assert.ok(await button(p,"Assign experiment").isDisabled());
  assert.deepEqual(await log(p),[]);
});
