// node --test tests/org_projects_browser.cjs with playwright-core and optional CHROME_PATH.
// All browser requests are intercepted. The owner callbacks below use disposable fixtures.
const {test, before, after} = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright-core");
const origin = "http://localhost:39529";
let browser;

before(async () => { browser = await chromium.launch({headless:true, executablePath:process.env.CHROME_PATH}); });
after(async () => browser?.close());

async function fixture(t, {width=1030, viewport=1200, selected="writer"} = {}) {
  const page = await browser.newPage({viewport:{width:viewport,height:760}, isMobile:viewport < 600, serviceWorkers:"block"});
  page.setDefaultTimeout(4000);
  const errors = [];
  page.on("pageerror", error=>errors.push(error.message));
  t.after(async () => { await page.close(); assert.deepEqual(errors,[]); });
  const files = ["/org-projects.js","/organization.css","/org-projects.css"];
  await page.context().route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.href===origin+"/organization/") return route.fulfill({contentType:"text/html", body:
      '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">' +
      '<link rel="stylesheet" href="/organization.css"><link rel="stylesheet" href="/org-projects.css">' +
      '<script src="/org-projects.js"></script><main id="host" style="width:'+width+'px;margin:10px auto"></main>'});
    if (url.origin===origin && files.includes(url.pathname)) return route.fulfill({path:path.join(__dirname,"../web",url.pathname)});
    errors.push("Unexpected request "+url.href);
    return route.abort();
  });
  await page.goto(origin+"/organization/");
  await page.evaluate(async id=>{
    const members = [
      ["coordinator",null,"coordinator","Mel Vale"],
      ["press","coordinator","manager","Indra Silk"],
      ["desk","press","manager","Nova Rose"],
      ["writer","desk","staff","Max North"],
      ["other","coordinator","manager","Kai Linn"],
      ["reader","other","staff","Fern Cliff"],
      ["empty","coordinator","manager","Hale Wood"],
    ].map(([id,parent_id,rank,name])=>({id,parent_id,rank,name,role:"Editorial",region:"Global",sector:"community"}));
    const time = 1800000000;
    const work = {work_id:84, work_title:"Reader notes", work_version:3, work_ok:false};
    const updates = [
      {body:"Need permission to quote the workshop.", status:"blocked", ...work},
      {body:"Added an example.", work_id:81, work_version:2, work_ok:true, work_title:"Reader notes"},
      {kind:"reassign", member_id:"studio", name:"Studio", body:"Nova took over this project."},
      {body:"Requested workshop notes."},
      {body:"Choose a story from the workshop.",kind:"create"},
    ].map((update,i)=>({id:50-i,kind:"update",status:"active",member_id:"writer",name:"Max North",
      created_at:time-i*5000-300,...update}));
    const rows = [
      {id:1,title:"Workshop stories",status:"blocked",blocker:"Waiting for a quote release.",
       body:"Choose a story from the workshop.",proposer_id:"alum",proposer_name:"Retired writer",
       update_count:5, updates, ...work},
      {id:2,title:"A reader’s guide to town halls",status:"active"},
      {id:3,title:"Index previous workshops",status:"done"},
      {id:4,title:"Neighborhood photo walk",status:"proposed"},
      {id:5,title:"Student grants",status:"paused",manager_id:"press",manager_name:"Indra Silk",lead_id:"desk",lead_name:"Nova Rose"},
      {id:6,title:"Town centre",status:"active",manager_id:"other",manager_name:"Kai Linn",lead_id:"reader",lead_name:"Fern Cliff"},
    ].map(row=>({body:"Ask students what they need.",manager_id:"desk",manager_name:"Nova Rose",lead_id:"writer",
      lead_name:"Max North",proposer_id:"writer",proposer_name:"Max North",created_at:time-80000,updated_at:time-300,
      updates:[],...row}));
    const f = window.fixture = {members, rows, time, reads:[], queries:[], writes:[], selections:[], work:[]};
    const options = {
      request:async route=>{
        if (!route.startsWith("/organization/projects?manager_id=")) throw Error("Unexpected path");
        const query = Object.fromEntries(new URLSearchParams(route.split("?")[1]));
        f.queries.push(query);
        const {manager_id:manager,project_id,status,before}=query;
        f.reads.push(manager);
        const branch = new Set([manager]);
        for (const m of f.members) if (branch.has(m.parent_id)) branch.add(m.id);
        const team = structuredClone(f.rows).map((p,i)=>({activity_id:10000-i,...p})).filter(p=>
          (branch.has(p.manager_id)||p.lead_id===manager) && (!project_id || p.id===Number(project_id)));
        const counts={active:0,blocked:0,proposed:0,paused:0,done:0};
        for (const p of team) counts[p.status]++;
        const visible = team.filter(p=>!status || status==="all" || status===p.status).sort((a,b)=>b.activity_id-a.activity_id);
        const page = visible.filter(p=>project_id || !before || p.activity_id<Number(before));
        const items = page.slice(0,30);
        for (const p of items) {
          p.update_count=p.updates.length;
          const updates = p.updates.filter(u=>!project_id || !before || u.id<Number(before));
          p.updates=updates.slice(0,12);
          p.next_update_before=updates.length>12 ? p.updates.at(-1).id : null;
        }
        if (f.delayRead) { f.delayRead=false; await new Promise(resolve=>f.releaseRead=resolve); }
        if (f.failRead) throw Error("Simulated failure");
        return {items,counts,total:f.total || visible.length,next_before:page.length>30 ? items.at(-1).activity_id : null};
      },
      act:async payload=>{
        f.writes.push(payload);
        if (f.delayWrite) {f.delayWrite=false; await new Promise(resolve=>f.releaseWrite=resolve);}
        if (f.failWrite) throw Error("Check the latest version.");
        return {ok:true};
      },
      select:id=>f.selections.push(id),
      openWork:id=>f.work.push(id)
    };
    f.mount = ()=>{ f.view = StudioProjects.mount(document.getElementById("host"),options); };
    f.update = (id="desk")=>f.view.update(f.members,id,f.time);
    f.mount();
    await f.update(id);
  }, selected);
  return {
    page,
    row:id=>page.locator('[data-project-id="'+id+'"]'),
    state:key=>page.evaluate(k=>window.fixture[k],key),
    set:values=>page.evaluate(data=>{Object.assign(window.fixture,data);},values),
    update:id=>page.evaluate(id=>window.fixture.update(id),id),
    guarded:()=>page.evaluate(()=>!window.dispatchEvent(new Event("beforeunload",{cancelable:true}))),
    async fits() {
      assert.ok(await page.evaluate(()=>{
        const root=document.getElementById("host");
        return root.scrollWidth <= root.clientWidth && document.documentElement.scrollWidth <= innerWidth;
      }));
    },
    async shot(name) {
      if (process.env.ORG_PROJECT_SHOTS) await page.screenshot({path:path.join(process.env.ORG_PROJECT_SHOTS,name+".png"),fullPage:true});
    }
  };
}
const button = (root,name) => root.getByRole("button",{name,exact:true});
async function compose(row, text) {
  await row.locator("summary").click();
  await button(row,"Give direction").click();
  await row.locator("textarea").fill(text);
}

for (const [viewport,width] of [[1200,1030],[320,300],[1200,300]]) {
  test("Compact projects and expandable evidence at "+width+"px in "+viewport+"px viewport",async t=>{
    const app = await fixture(t,{width,viewport});
    const {page,row} = app;
    assert.deepEqual(await app.state("reads"),["desk"]);
    assert.deepEqual(await page.locator(".sp-summary:visible .sp-title").allTextContents(),
      ["Workshop stories","A reader’s guide to town halls"]);
    assert.equal(await row(1).locator(".sp-reason").innerText(),"Waiting for a quote release.");
    await app.fits();
    await app.shot("summary-"+width+"-"+viewport);
    await row(1).locator("summary").press("Enter");
    await row(1).getByText("Proposed by Retired writer").waitFor();
    assert.equal(await row(1).getByText("Latest 3 of 5 updates").count(),1);
    assert.equal(await row(1).locator(".sp-update:visible").count(),3);
    assert.equal(await row(1).getByText("Check failed").count(),1);
    assert.equal(await row(1).getByText("Check passed").count(),1);
    await button(row(1),"Reader notes · v2 ↗").click();
    await button(row(1),"Reader notes · v3 ↗").click();
    assert.deepEqual(await app.state("work"),[81,84]);
    await button(row(1),"Max North").first().click();
    assert.deepEqual(await app.state("selections"),["writer"]);
    await app.fits();
    await app.shot("details-"+width+"-"+viewport);
    await button(row(1),"Show 2 earlier updates").click();
    await page.evaluate(()=>{window.fixture.rows[0].body="Expanded brief.";});
    await app.update("writer");
    assert.equal(await row(1).locator(".sp-update:visible").count(),5);
    await button(row(1),"Show latest three").click();
    await button(page,"Show 3 more").click();
    assert.equal(await page.locator(".sp-summary:visible").count(),5);
    await button(page,"Show fewer").click();
    assert.equal(await page.locator(".sp-summary:visible").count(),2);
    await app.fits();
  });
}

test("A branch includes child managers’ projects and work led for a parent. Directions go to their owners.",async t=>{
  const app = await fixture(t,{selected:"coordinator"});
  const {page,row} = app;
  assert.deepEqual(await app.state("reads"),["coordinator"]);
  await compose(row(1),"  Check the release first.   ");
  await row(1).getByText("Internal direction to Nova Rose").waitFor();
  await button(row(1),"Queue direction").click();
  await row(1).getByText("Direction queued for Nova Rose.").waitFor();
  await app.update("writer");
  await button(page,"Show 3 more").click();
  await compose(row(5),"Send this to the grants lead.");
  await row(5).getByText("Internal direction to Indra Silk").waitFor();
  await button(row(5),"Queue direction").click();
  await row(5).getByText("Direction queued for Indra Silk.").waitFor();
  assert.deepEqual(await app.state("writes"),[
    {action:"message",member_id:"desk",body:"Project #1\nCheck the release first."},
    {action:"message",member_id:"press",body:"Project #5\nSend this to the grants lead."}
  ]);
  assert.equal(await app.guarded(),false);
});

test("A failed background refresh preserves the editor and blocks sending until retry succeeds",async t=>{
  const app = await fixture(t);
  const {page,row} = app;
  await compose(row(1),"Safe to quote?");
  assert.equal(await app.guarded(),true);
  const area = row(1).locator("textarea");
  await area.evaluate(a=>a.setSelectionRange(3,5));
  await page.evaluate(()=>{
    const f=window.fixture;
    f.rows[0].status="done"; f.rows[0].blocker=""; f.rows[0].body="Brief changed";
    f.time+=200;
  });
  await app.update();
  assert.equal(await area.evaluate(a=>a===document.activeElement),true);
  assert.deepEqual(await area.evaluate(a=>[a.selectionStart,a.selectionEnd]),[3,5]);
  assert.equal(await area.inputValue(),"Safe to quote?");
  assert.equal(await row(1).locator(".sp-badge").innerText(),"Done");
  await app.set({failRead:true});
  await app.update();
  await page.getByText(/Couldn’t refresh/).waitFor();
  assert.equal(await button(row(1),"Queue direction").isDisabled(),true);
  assert.equal(await area.inputValue(),"Safe to quote?");
  await app.set({failRead:false});
  await button(page,"Retry").click();
  await page.getByText(/Couldn’t refresh/).waitFor({state:"hidden"});
  assert.equal(await button(row(1),"Queue direction").isEnabled(),true);
  await app.set({failWrite:true});
  await button(row(1),"Queue direction").click();
  await page.getByText("Check the latest version.").waitFor();
  assert.equal(await area.inputValue(),"Safe to quote?");
  await app.set({failWrite:false});
  await button(row(1),"Queue direction").click();
  await page.getByText("Direction queued for Nova Rose.").waitFor();
  assert.equal(await area.inputValue(),"");
  assert.equal(await app.guarded(),false);
});

test("An out-of-date response cannot repopulate a different team, and an empty shelf stays small",async t=>{
  const app = await fixture(t);
  const {page,row} = app;
  await app.set({delayRead:true});
  await page.evaluate(()=>{window.fixture.old=window.fixture.update("press");});
  await app.update("reader");
  await page.evaluate(async()=>{window.fixture.releaseRead(); await window.fixture.old;});
  assert.equal(await row(1).count(),0);
  assert.equal(await row(6).isVisible(),true);
  await app.update("empty");
  assert.equal(await page.locator("#host").innerText(),"Hale Wood’s team has no projects yet.");
  assert.deepEqual(await app.state("reads"),["desk","press","other","empty"]);
  await app.update("retired");
  assert.equal(await page.locator("#host").innerText(),"");
  await app.set({failRead:true});
  await app.update("desk");
  await app.set({failRead:false});
  await button(page,"Retry").click();
  await row(1).waitFor();
});

test("Duplicate submissions are ignored while pending, even if the project reopens in a different view",async t=>{
  const app = await fixture(t);
  const {page,row} = app;
  await compose(row(1),"One direction");
  await app.set({delayWrite:true});
  await button(row(1),"Queue direction").click();
  await row(1).locator("form").evaluate(form=>form.requestSubmit());
  assert.equal(await row(1).locator("textarea").isDisabled(),true);
  assert.equal(await app.guarded(),true);
  await app.update("reader");
  await page.getByText("Queueing for Nova Rose").waitFor();
  await app.update("press");
  await row(1).locator("summary").click();
  assert.equal(await row(1).locator("textarea").inputValue(),"One direction");
  assert.equal(await button(row(1),"Queue direction").isDisabled(),true);
  await page.evaluate(()=>window.fixture.releaseWrite());
  await page.getByText("Direction queued for Nova Rose.").waitFor();
  assert.equal((await app.state("writes")).length,1);
  assert.equal(await app.guarded(),false);
});

test("A manager replacement cannot inherit a draft, even when an earlier response arrives late",async t=>{
  const app = await fixture(t,{selected:"press"});
  const {page,row} = app;
  await compose(row(1),"For Nova only.");
  await app.set({delayRead:true});
  await page.evaluate(async()=>{
    const f = window.fixture;
    const old = f.update("press");
    f.members=f.members.filter(m=>m.id!=="desk");
    f.members.find(m=>m.id==="writer").parent_id="press";
    for (const p of f.rows.filter(p=>p.manager_id==="desk")) {
      p.manager_id="press"; p.manager_name="Indra Silk";
    }
    await f.update("press");
    f.releaseRead(); await old;
  });
  await page.getByText("Unsent direction for Nova Rose").click();
  assert.equal(await page.locator(".sp-saved textarea").inputValue(),"For Nova only.");
  assert.equal(await button(page,"Open team").count(),0);
  assert.equal(await page.locator(".sp-saved textarea").evaluate(a=>a.readOnly),true);
  await row(1).locator("summary").click();
  await button(row(1),"Give direction").click();
  assert.equal(await row(1).locator("textarea").inputValue(),"");
  assert.equal(await button(row(1),"Queue direction").isDisabled(),true);
  await row(1).getByText("Internal direction to Indra Silk").waitFor();
  assert.equal(await app.guarded(),true);
  assert.deepEqual(await app.state("writes"),[]);
  page.once("dialog",d=>d.accept());
  await button(page,"Discard draft").click();
  assert.equal(await app.guarded(),false);
});

test("Switching branches preserves unsent directions, and locking clears even delayed responses",async t=>{
  const app = await fixture(t);
  const {page,row} = app;
  await compose(row(1),"A draft for Nova.");
  await app.update("other");
  await page.getByText("Unsent direction for Nova Rose").click();
  await button(page,"Open team").click();
  assert.deepEqual(await app.state("selections"),["desk"]);
  await app.update("writer");
  await row(1).locator("summary").click();
  assert.equal(await row(1).locator("textarea").inputValue(),"A draft for Nova.");
  await app.set({delayWrite:true,delayRead:true});
  await button(row(1),"Queue direction").click();
  await page.evaluate(async()=>{
    const f=window.fixture;
    const reading = f.update();
    f.view.destroy();
    f.releaseRead(); f.releaseWrite(); await reading;
  });
  assert.equal(await page.locator("#host").innerHTML(),"");
  assert.equal(await app.guarded(),false);
  assert.equal(await page.evaluate(()=>sessionStorage.length+localStorage.length),0);
  await page.evaluate(()=>window.fixture.mount());
  await app.update();
  await row(1).locator("summary").click();
  assert.equal(await row(1).locator("textarea").inputValue(),"");
  assert.equal(await page.locator(".sp-notice").allTextContents().then(all=>all.join("")),"");
});

test("An older attachment is still accessible outside recent updates. Long content stays inert and fits.",async t=>{
  const app = await fixture(t,{width:300,viewport:320});
  const {page,row} = app;
  await page.evaluate(()=>{
    const f=window.fixture;
    f.total=41;
    Object.assign(f.rows[0],{
      title:"<img onerror=alert(1)> "+"x".repeat(100), body:"<script>alert(1)</script> "+"y".repeat(1180),
      work_id:32, work_title:"Attachment "+"A".repeat(120), work_version:1, work_ok:null,
      blocker:"b".repeat(1000)
    });
    f.rows[0].updates[0].body="<frame src=bad>";
    f.members.find(m=>m.id==="desk").name="N".repeat(80);
  });
  await app.update();
  await page.locator(".sp-count").getByText("41").waitFor();
  assert.match(await row(1).locator(".sp-title").textContent(),/<img/);
  await app.fits();
  await compose(row(1),"A".repeat(1400));
  await row(1).getByText(/<frame/).waitFor();
  assert.equal(await page.locator("#host img, #host script, #host frame").count(),0);
  await row(1).getByRole("button",{name:/Attachment/}).click();
  assert.deepEqual(await app.state("work"),[32]);
  await app.fits();
  await button(row(1),"Queue direction").click();
  const [message] = await app.state("writes");
  assert.equal(message.body.length,1200);
  assert.equal(message.body,"Project #1\n"+"A".repeat(1200-"Project #1\n".length));
});

test("A full board keeps recent blockers first and preserves a draft that falls outside the latest 30 projects",async t=>{
  const app = await fixture(t,{width:300,viewport:320});
  const {page,row} = app;
  await page.evaluate(async()=>{
    const f=window.fixture;
    f.total=41;
    f.rows=Array.from({length:30},(_,i)=>({
      ...f.rows[1],id:i+1,title:"Project "+(i+1),updated_at:f.time-i*300,
      manager_id:"desk",lead_id:"desk",lead_name:"Nova Rose",
      status:i===28||i===29?"blocked":"active",blocker:i>=28?"Share the final reading list.":""
    }));
    await f.update();
  });
  await page.locator(".sp-count").getByText("41").waitFor();
  assert.deepEqual(await page.locator(".sp-summary:visible .sp-title").allTextContents(),["Project 29","Project 30"]);
  await button(page,"Show 28 more").click();
  assert.equal(await page.locator(".sp-summary:visible").count(),30);
  await compose(row(21),"Prepare the follow-up.");
  await row(21).getByText("Manager & lead · Nova Rose").waitFor();
  await button(page,"Show fewer").click();
  assert.equal(await row(21).locator("textarea").isVisible(),true);
  assert.equal(await page.locator(".sp-summary:visible").count(),3);
  await page.evaluate(async()=>{
    const f=window.fixture;
    f.removed=f.rows.splice(20,1)[0];
    f.rows.push({...f.rows[0],title:"Newer project",id:31});
    await f.update();
  });
  await page.getByText("Unsent direction for Nova Rose").click();
  assert.equal(await page.locator(".sp-saved textarea").inputValue(),"Prepare the follow-up.");
  assert.equal(await app.guarded(),true);
  await page.evaluate(async()=>{
    const f=window.fixture;
    f.rows[29]=f.removed; await f.update();
  });
  assert.equal(await page.locator(".sp-saved").count(),0);
  await row(21).locator("summary").click();
  assert.equal(await row(21).locator("textarea").inputValue(),"Prepare the follow-up.");
  assert.deepEqual(await app.state("writes"),[]);
  await app.fits();
});

async function manyProjects(page) {
  await page.evaluate(async()=>{
    const f=window.fixture;
    f.rows=Array.from({length:65},(_,i)=>({
      ...f.rows[1], id:i+1, activity_id:6000-3*i, title:"Report "+(i+1),updated_at:f.time-300*i,
      status:i===54?"blocked":i===59?"proposed":i<32?"active":"done",
      blocker:i===54?"Waiting for permission.":""
    }));
    await f.update();
  });
}

for (const [width,viewport] of [[300,320],[1030,1200]]) {
  test("Reach all 65 projects and filter across pages at "+width+"px",async t=>{
    const app = await fixture(t,{width,viewport});
    const {page,row}=app;
    const filter = page.getByRole("combobox",{name:"Filter projects by status"});
    const older = button(page,"Older").first();
    await manyProjects(page);
    await app.shot("signals-"+width);
    await button(page,"1 blocked").click();
    await row(55).waitFor();
    assert.equal(await filter.inputValue(),"blocked");
    await button(page,"Summary").click();
    await row(1).waitFor();
    await button(page,"Browse all").click();
    assert.equal(await page.locator(".sp-count").innerText(),"65");
    await app.fits();
    await app.shot("browse-"+width);
    const seen = new Set();
    for (const n of [1,2,3]) {
      if (n>1) await older.click();
      await page.getByText("Page "+n,{exact:true}).first().waitFor();
      for (const id of await page.locator(".sp-project:visible").evaluateAll(rows=>rows.map(r=>Number(r.dataset.projectId)))) {
        assert.ok(!seen.has(id));
        seen.add(id);
      }
      await app.fits();
    }
    assert.equal(seen.size,65);
    assert.equal(await older.isDisabled(),true);
    const queries = await app.state("queries");
    assert.deepEqual(queries.slice(-2),[{manager_id:"desk",before:"5913"},{manager_id:"desk",before:"5823"}]);
    await button(page,"Newer").first().click();
    await row(55).waitFor();
    await app.update("writer");
    await row(55).waitFor();
    assert.equal((await app.state("queries")).at(-1).before,"5913");
    await older.click();
    await button(page,"Latest").first().click();
    await row(1).waitFor();
    await filter.selectOption("blocked");
    await row(55).waitFor();
    assert.equal(await page.locator(".sp-count").innerText(),"1");
    assert.equal(await row(55).locator(".sp-reason").innerText(),"Waiting for permission.");
    assert.deepEqual((await app.state("queries")).at(-1),{manager_id:"desk",status:"blocked"});
    await app.shot("filtered-"+width);
    await filter.selectOption("active");
    await older.click();
    await row(32).waitFor();
    assert.equal(await page.locator(".sp-project:visible").count(),2);
    assert.deepEqual((await app.state("queries")).at(-1),{manager_id:"desk",status:"active",before:"5913"});
    await filter.selectOption("paused");
    await page.getByText("No projects match this status.").waitFor();
    await filter.selectOption("proposed");
    await row(60).waitFor();
    await button(page,"Summary").click();
    await row(1).waitFor();
    assert.equal(await page.locator(".sp-project:visible").count(),2);
    await app.fits();
  });
}

async function manyUpdates(page) {
  await page.evaluate(async()=>{
    const f=window.fixture, p=f.rows[0];
    p.status="active"; p.blocker=""; p.updated_at=f.time; p.work_ok=true;
    p.updates=Array.from({length:29},(_,i)=>({
      id:500-4*i,member_id:"desk",name:"Nova Rose",body:"Update "+(29-i),created_at:f.time-i*100,
      status:i===1?"done":"active",reopened:i===0,
      ...(i===1 ? {reviewed_work_id:84,reviewed_work_version:3} : {}),
      ...(i===26 ? {work_id:22,work_title:"First draft",work_version:1,work_ok:false} : {})
    }));
    await f.update();
  });
}

test("All 29 updates, including a review, reopening and an old version, stay reachable after a new report",async t=>{
  const app = await fixture(t,{width:300,viewport:320});
  const {page,row}=app;
  await manyUpdates(page);
  assert.equal(await row(1).locator(".sp-reason").innerText(),"Reopened");
  await row(1).locator("summary").click();
  await row(1).locator(".sp-update").first().getByText("Reopened").waitFor();
  await button(row(1),"Reviewed work #84 · v3 ↗").click();
  await button(row(1),"Show 9 earlier updates").click();
  await button(row(1),"Load earlier updates").click();
  assert.equal(await row(1).locator(".sp-update").count(),24);
  assert.deepEqual((await app.state("queries")).at(-1),{manager_id:"desk",project_id:"1",before:"456"});
  await page.evaluate(async()=>{
    const f=window.fixture, p=f.rows[0];
    p.updates.unshift({...p.updates[0],id:510,reopened:false,body:"Update 30"});
    p.status="blocked"; p.blocker="An answer is due.";
    await f.update();
  });
  assert.equal(await row(1).locator(".sp-update").count(),25);
  assert.equal(await row(1).locator(".sp-badge").innerText(),"Blocked");
  await button(row(1),"Load earlier updates").click();
  assert.deepEqual((await app.state("queries")).at(-1),{manager_id:"desk",project_id:"1",before:"408"});
  assert.deepEqual(await row(1).locator(".sp-update .sp-body").allTextContents(),
    Array.from({length:30},(_,i)=>"Update "+(30-i)));
  await button(row(1),"First draft · v1 ↗").click();
  assert.deepEqual(await app.state("work"),[84,22]);
  assert.equal(await button(row(1),"Load earlier updates").count(),0);
  await button(row(1),"Show latest three").click();
  assert.equal(await row(1).locator(".sp-update").count(),3);
  await app.fits();
});

test("Failed and delayed browsing leave the current project and unsent direction usable",async t=>{
  const app = await fixture(t);
  const {page,row}=app;
  await manyProjects(page);
  await button(page,"Browse all").click();
  await compose(row(1),"Pending direction");
  await app.set({failRead:true});
  await button(page,"Older").last().click();
  await page.getByText(/Couldn’t load that project page/).waitFor();
  assert.equal(await row(1).locator("textarea").inputValue(),"Pending direction");
  await app.set({failRead:false,delayRead:true});
  await button(page,"Retry").click();
  assert.equal(await button(page,"Older").first().isDisabled(),true);
  await app.update("writer");
  await page.evaluate(()=>window.fixture.releaseRead());
  await row(55).waitFor();
  assert.equal(await page.getByText(/Couldn’t load that project page/).count(),0);
  await page.getByText("Unsent direction for Nova Rose").click();
  await button(page,"Newer").first().click();
  await row(1).locator("summary").click();
  assert.equal(await row(1).locator("textarea").inputValue(),"Pending direction");
  await app.set({delayRead:true});
  await button(page,"Older").first().click();
  await app.update("empty");
  await page.evaluate(()=>window.fixture.releaseRead());
  assert.equal(await row(55).count(),0);
  await page.getByText("Hale Wood’s team has no projects yet.").waitFor();
});

test("Timeline retry appends the right page only once and stale history cannot cross teams",async t=>{
  const app = await fixture(t);
  const {page,row}=app;
  await manyUpdates(page);
  await row(1).locator("summary").click();
  await button(row(1),"Show 9 earlier updates").click();
  await app.set({failRead:true});
  await button(row(1),"Load earlier updates").click();
  await row(1).getByText("Couldn’t load earlier updates.").waitFor();
  await app.set({failRead:false,delayRead:true});
  await button(row(1),"Retry earlier updates").click();
  assert.equal(await button(row(1),"Loading updates…").isDisabled(),true);
  await app.update();
  await page.evaluate(()=>window.fixture.releaseRead());
  assert.equal(await row(1).locator(".sp-update").count(),24);
  assert.equal(await row(1).getByText("Couldn’t load earlier updates.").count(),0);
  await app.set({delayRead:true});
  await button(row(1),"Load earlier updates").click();
  await app.update("other");
  await page.evaluate(()=>window.fixture.releaseRead());
  assert.equal(await row(1).count(),0);
  assert.equal(await row(6).isVisible(),true);
  assert.equal(await page.locator(".sp-update").count(),0);
});
