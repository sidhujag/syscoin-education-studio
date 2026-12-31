// Mounted offline Learning reader with fictional report amounts and names.
// No real charges, service operations, editor submits or external requests.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {before,after,test}=require("node:test"),{chromium}=require("playwright-core");
const portal=path.resolve(__dirname,"../portal"),site="https://report.example.invalid";
let browser;
before(async()=>browser=await chromium.launch({executablePath:process.env.CHROME_PATH}));
after(()=>browser?.close());
async function fixture(t,count,width){
  const p=await browser.newPage({viewport:{width,height:760},offline:true,serviceWorkers:"block"});
  t.after(()=>p.close());
  const errors=[],blocked=[];
  p.on("pageerror",error=>errors.push(error.message));
  await p.route("**/*",route=>{
    const u=new URL(route.request().url());
    if(u.origin===site&&u.pathname==="/")return route.fulfill({contentType:"text/html",body:
      fs.readFileSync(path.join(portal,"index.html"),"utf8").replace('<script type="module" src="/app.js"></script>',"")});
    if(u.origin===site&&/^\/(learning|ui)\.js$|^\/[a-z-]+\.css$|^\/syscoin\.svg$/.test(u.pathname))
      return route.fulfill({path:path.join(portal,u.pathname)});
    blocked.push(u.href);return route.abort();
  });
  await p.goto(site+"/");
  await p.evaluate(count=>{
    const roster=Array.from({length:count},(_,i)=>({id:"fiction-"+i,name:"Example "+i,simulated:false,role:"Member"}));
    const line={attempts:3,outcomes:1,failed:0,pending:0,unknown:0,reported_micros:100000,
      charges:3,inputs:20,outputs:30,per_outcome_micros:100000};
    const costs=Object.fromEntries(["tasks","ordinary","helper"].map(key=>[key,{...line,attempts:count*3,
      outcomes:count,reported_micros:count*100000,members:roster.map(x=>({...line,member:x.id}))}]));
    window.board={now:1800000000,scope:"fictional-scope",studies:[],grants:[],actions:[],targets:[],roster,costs,outcomes:[],objectives:[]};
    window.reads=0;window.detailCreates=0;window.hold=false;
    const native=document.createElement;
    document.createElement=function(tag,...args){
      if(tag==="details")detailCreates++;
      return native.call(this,tag,...args);
    };
  },count);
  await p.evaluate(async()=>{
    const {learningPanel}=await import("/learning.js");
    window.panel=learningPanel({
      api:async(op,body)=>{
        if(op!=="learning"||body)throw Error("Unexpected operation");
        ++reads;if(hold)await new Promise(resolve=>window.release=resolve);
        return structuredClone({...board,now:board.now+reads});
      },
      expires:()=>Date.now()+120000,members:()=>new Map(board.roster.map(x=>[x.id,x])),owner:()=>true,
      ask:()=>{},reviewSharing:()=>{},sharingState:()=>null
    });
    panel.update("activity");document.getElementById("workspace").hidden=false;document.getElementById("team").hidden=true;document.getElementById("activity").hidden=false;document.getElementById("work-tools").hidden=false;document.getElementById("experiments").open=true;
  });
  const scope=p.locator("#experiments"),refresh=scope.getByRole("button",{name:"Refresh",exact:true});
  const cost=scope.getByText("Cost per outcome",{exact:true}).locator("xpath=../..");
  await cost.waitFor({timeout:8000});
  const update=async change=>{
    if(change)await p.evaluate(change);
    const seen=await p.evaluate(()=>reads);
    await refresh.evaluate(e=>e.click()); // real section read, no focus stealing
    await p.waitForFunction(n=>reads===n,seen+1,{timeout:8000});
    await p.waitForFunction(()=>!Array.from(document.querySelectorAll("#experiments button")).find(b=>b.textContent==="Refresh").disabled);
    await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  };
  t.after(()=>{assert.deepEqual(errors,[]);assert.deepEqual(blocked,[]);});
  return {p,scope,refresh,cost,update};
}
for(const count of [20,100,300])test("Unchanged cost report avoids detached rendering for "+count+" members",async t=>{
  const {p,cost,update}=await fixture(t,count,1180);
  const initial=await cost.evaluate(row=>{
    window.oldReport=row;row.open=true;
    const category=row.querySelector("details");category.open=true;
    const member=category.querySelector("details");member.open=true;
    const summary=member.querySelector("summary");summary.focus({preventScroll:true});
    window.memberFocus=summary;
    const word=member.querySelector("dt").firstChild,range=new Range();range.selectNodeContents(word);
    const selection=getSelection();selection.removeAllRanges();selection.addRange(range);
    return {count:row.querySelectorAll("details").length,markup:row.innerHTML,created:detailCreates,selected:selection.toString()};
  });
  assert.equal(initial.count,3+count*3);assert.ok(initial.selected.length);
  for(let i=0;i<3;i++)await update();
  const actual=await cost.evaluate(row=>({same:row===oldReport&&row.isConnected,markup:row.innerHTML,created:detailCreates,
    selection:getSelection().toString(),focus:document.activeElement===memberFocus,reads}));
  assert.equal(actual.created,initial.created,"Unchanged fresh reads must not construct detached report details");
  assert.deepEqual(actual,{same:true,markup:initial.markup,created:initial.created,selection:initial.selected,focus:true,reads:4},
    "Every unchanged fresh read must keep exact native report/selection/focus");
});
test("Cost report reuse invalidates changed inputs and keeps connected reader through adjacent changes",async t=>{
  const {p,scope,refresh,cost,update}=await fixture(t,20,320);
  const settle=async()=>{
    await p.waitForFunction(()=>!Array.from(document.querySelectorAll("#experiments button")).find(b=>b.textContent==="Refresh").disabled);
    await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  };
  const keep=()=>cost.evaluate(row=>{
    window.oldReport=row;row.open=true;
    const category=row.querySelector("details");category.open=true;
    const member=category.querySelector("details");member.open=true;
    const summary=member.querySelector("summary");summary.focus({preventScroll:true});
    window.memberFocus=summary;
    const word=member.querySelector("dt").firstChild,range=new Range();range.selectNodeContents(word);
    getSelection().removeAllRanges();getSelection().addRange(range);
    return {text:row.textContent,creates:detailCreates,selection:getSelection().toString()};
  });
  const current=()=>cost.evaluate(row=>({same:row===oldReport&&row.isConnected,oldConnected:oldReport.isConnected,
    text:row.textContent,creates:detailCreates,focused:memberFocus===document.activeElement,selection:getSelection().toString()}));
  let before=await keep();
  // Trusted Refresh starts a held read. A later reader can open and focus an
  // exact report member before completion, and remains attached afterward.
  await p.evaluate(()=>hold=true);
  await refresh.press("Enter");await p.waitForFunction(()=>typeof release==="function");
  before=await keep();await p.evaluate(()=>{hold=false;release();delete window.release;});await settle();
  assert.deepEqual(await current(),{same:true,oldConnected:true,text:before.text,creates:before.creates,
    focused:true,selection:before.selection});
  // Currency formatting is deliberately ASCII and local timezone-independent.
  // Real OS time zone and Intl locale changes must not change this report.
  const cdp=await p.context().newCDPSession(p);
  await cdp.send("Emulation.setTimezoneOverride",{timezoneId:"America/Los_Angeles"});
  await cdp.send("Emulation.setLocaleOverride",{locale:""});await cdp.send("Emulation.setLocaleOverride",{locale:"fr-FR"});
  assert.deepEqual(await p.evaluate(()=>{const x=Intl.DateTimeFormat().resolvedOptions();return [x.locale,x.timeZone];}),["fr-FR","America/Los_Angeles"]);
  await p.evaluate(()=>{document.documentElement.lang="fr";document.documentElement.dir="rtl";});
  await update();
  assert.deepEqual(await current(),{same:true,oldConnected:true,text:before.text,creates:before.creates,
    focused:true,selection:before.selection});
  // A scope change is a fresh input even if complete rendered text is equal.
  await update(()=>board.scope="different-fictional-scope");
  const scoped=await current();assert.ok(scoped.same&&scoped.creates>before.creates&&scoped.text===before.text);
  await update();assert.equal((await current()).creates,scoped.creates);
  // Changed adjacent outcome uses the existing detached draw and reconciler.
  // The old report must never be moved to that intermediate container.
  await p.evaluate(()=>{
    window.detachedReport=false;
    window.reportObserver=new MutationObserver(records=>{
      for(const r of records)for(const n of r.removedNodes)if(n===oldReport||n.contains?.(oldReport))detachedReport=true;
    });
    reportObserver.observe(document.getElementById("experiments"),{childList:true,subtree:true});
  });
  await update(()=>board.outcomes=[{title:"Fictional adjacent result",status:"verified",source:"receipt",detail:"Changed neighboring read"}]);
  await scope.getByText("Fictional adjacent result",{exact:true}).waitFor();
  const adjacent=await current();assert.ok(adjacent.same&&adjacent.focused&&adjacent.selection===before.selection);
  assert.equal(await p.evaluate(()=>{reportObserver.disconnect();return detachedReport;}),false);
  // A changed reported amount and a renamed member must rebuild the current
  // presentation, not preserve an obsolete row or its prior selection.
  await update(()=>{board.costs.tasks.reported_micros+=123456;board.costs.tasks.members[0].reported_micros=223456;});
  const changed=await current();assert.ok(!changed.oldConnected&&!changed.same&&changed.text.includes("$0.223456"));
  await keep();await update(()=>board.roster[0].name="Fictional replacement");
  const renamed=await current();assert.ok(!renamed.oldConnected&&!renamed.same&&renamed.text.includes("Fictional replacement (fiction-0)"));
  await keep();await update(()=>{window.savedCosts=board.costs;board.costs={};});
  assert.equal(await cost.count(),0);assert.equal(await p.evaluate(()=>oldReport.isConnected),false);
  await update(()=>board.costs=savedCosts);await cost.waitFor();assert.notEqual(await cost.evaluate(row=>row===oldReport),true);
});

for(const width of [320,1180])test("Learning reuses cost rows while neighboring study evidence changes at "+width,async t=>{
  const {p,scope,cost,update}=await fixture(t,20,width);
  const initial=await cost.evaluate(row=>{
    window.oldReport=row;
    const category=row.querySelector("details"),member=category.querySelector("details");
    row.open=category.open=member.open=true;
    window.memberFocus=member.querySelector("summary");
    memberFocus.focus({preventScroll:true});
    getSelection().selectAllChildren(member.querySelector("dt"));
    return {created:detailCreates,size:row.querySelectorAll("details").length,text:getSelection().toString()};
  });
  assert.ok(initial.text.length);
  await update(()=>board.studies=[{id:55,status:"stopped",title:"First comparison",subject:"Team",
    simulated:true,source:"owner",lead_id:"fiction-0",start:1,end:2,decision:"stop"}]);
  await scope.getByText("#55 · First comparison",{exact:true}).waitFor();
  await update(()=>board.studies[0].title="Revised comparison");
  await scope.getByText("#55 · Revised comparison",{exact:true}).waitFor();
  assert.equal(await scope.getByText("#55 · First comparison",{exact:true}).count(),0);
  const state=await cost.evaluate(row=>({same:row===oldReport&&row.isConnected,focus:document.activeElement===memberFocus,
    selected:getSelection().toString(),created:detailCreates}));
  assert.ok(state.same&&state.focus&&state.selected===initial.text,JSON.stringify(state));
  assert.ok(state.created-initial.created<initial.size,"Study updates must not rebuild the entire cost report");
  await update(()=>board.costs.tasks.members[0].reported_micros=223456);
  assert.equal(await p.evaluate(()=>oldReport.isConnected),false);
  assert.match(await cost.textContent(),/\$0\.223456/);
});

// Fictional read-only objective and invoice-reference presentation; never
// submit an editor. Count actual native report element construction.
async function objectiveFixture(p,count){
  await p.evaluate(count=>{
    board.objectives=Array.from({length:count},(_,i)=>({objective:"fictional-objective-"+i,current:i===0,
      attempts:i+1,failed:0,pending:0,charges:1,reported_micros:100000+i,unknown:0,held_micros:0,
      outcomes:1,per_outcome_micros:100000+i,inputs:10,outputs:20,seconds:0,missing_usage:0,kinds:{studies:1,ordinary:2}}));
    board.confirmed_usage=Array.from({length:20},(_,i)=>({usage_ref:"fictional-ref-"+i,cost_micros:100000,
      member:"fiction-"+i,started:1700000000+i,objective:"fictional-objective-"+i}));
    board.unpriced=[];board.unpriced_studies=[];
    window.reportCreates=0;
    const native=document.createElement;
    document.createElement=function(tag,...args){
      if(["details","summary","dl","dt","dd"].includes(tag))reportCreates++;
      return native.call(this,tag,...args);
    };
  },count);
}
async function keepObjective(row){
  return row.evaluate(e=>{
    window.oldObjective=e;e.open=true;
    const first=e.querySelector(":scope > details");first.open=true;
    const summary=first.querySelector("summary");summary.focus({preventScroll:true});window.objectiveFocus=summary;
    getSelection().selectAllChildren(first.querySelector("dd"));
    return {markup:e.innerHTML,created:reportCreates,details:detailCreates,selected:getSelection().toString()};
  });
}
const currentObjective=row=>row.evaluate(e=>({same:e===oldObjective&&e.isConnected,oldConnected:oldObjective.isConnected,
  markup:e.innerHTML,text:e.textContent,created:reportCreates,details:detailCreates,
  selected:getSelection().toString(),focus:document.activeElement===objectiveFocus,reads}));
for(const count of [20,100,300])test("Unchanged objective report avoids detached rendering for "+count+" objectives",async t=>{
  const {p,scope,update}=await fixture(t,20,1180);
  await objectiveFixture(p,count);await update();
  const row=scope.getByText("Cost by objective",{exact:true}).locator("xpath=../..");await row.waitFor();
  const initial=await keepObjective(row);assert.ok(initial.selected.length);
  assert.equal(await row.locator("details").count(),count+1);
  const oldReads=await p.evaluate(()=>reads);
  for(let i=0;i<3;i++)await update();
  const actual=await currentObjective(row);
  console.log("OBJECTIVE_NATIVE_ALLOCATIONS",JSON.stringify({count,created:actual.created-initial.created,details:actual.details-initial.details}));
  assert.equal(actual.created,initial.created,"Unchanged fresh reads must not construct detached objective report elements");
  assert.equal(actual.details,initial.details);
  assert.deepEqual({same:actual.same,markup:actual.markup,selected:actual.selected,focus:actual.focus,reads:actual.reads},
    {same:true,markup:initial.markup,selected:initial.selected,focus:true,reads:oldReads+3});
});
test("Objective reuse preserves reader and refreshes exact names, amounts, references and local dates",async t=>{
  const {p,scope,refresh,update}=await fixture(t,20,320);
  await objectiveFixture(p,20);await update();
  const row=scope.getByText("Cost by objective",{exact:true}).locator("xpath=../..");await row.waitFor();
  await p.evaluate(()=>hold=true);await refresh.press("Enter");await p.waitForFunction(()=>typeof release==="function");
  let before=await keepObjective(row);await p.evaluate(()=>{hold=false;release();delete window.release;});
  await p.waitForFunction(()=>!Array.from(document.querySelectorAll("#experiments button")).find(b=>b.textContent==="Refresh").disabled);
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  let actual=await currentObjective(row);
  assert.ok(actual.same&&actual.focus&&actual.selected===before.selected&&actual.created===before.created);
  await update(()=>board.outcomes=[{title:"Fictional neighboring result",status:"kept",source:"owner",detail:"Changed adjacent read"}]);
  actual=await currentObjective(row);assert.ok(actual.same&&actual.focus&&actual.selected===before.selected);
  await update(()=>board.scope="different-fictional-scope");actual=await currentObjective(row);
  assert.ok(actual.same&&actual.markup===before.markup&&actual.created>before.created);const scoped=actual.created;
  await update();assert.equal((await currentObjective(row)).created,scoped);
  const mutate=async(change,expected)=>{
    await keepObjective(row);await update(change);const after=await currentObjective(row);
    assert.ok(!after.same&&!after.oldConnected&&after.text.includes(expected),JSON.stringify({expected,found:after.text}));
  };
  await mutate(()=>{board.objectives[0].reported_micros=123456;board.objectives[0].per_outcome_micros=123456;},"$0.123456");
  await mutate(()=>board.confirmed_usage[0].usage_ref="new-fictional-ref","usage:new-fictional-ref");
  await mutate(()=>board.roster[0].name="Renamed example","Renamed example (fiction-0)");
  // Chromium alone exposes live locale/timezone override through CDP.
  // The pure projection test checks timezone invalidation independently.
  if(browser.browserType().name()==="chromium"){
    const cdp=await p.context().newCDPSession(p);
    await cdp.send("Emulation.setTimezoneOverride",{timezoneId:"UTC"});await cdp.send("Emulation.setLocaleOverride",{locale:""});
    await update();await keepObjective(row);
    await cdp.send("Emulation.setTimezoneOverride",{timezoneId:"Pacific/Honolulu"});
    await cdp.send("Emulation.setLocaleOverride",{locale:"fr-FR"});
    assert.deepEqual(await p.evaluate(()=>{const x=Intl.DateTimeFormat().resolvedOptions();return [x.locale,x.timeZone]}),["fr-FR","Pacific/Honolulu"]);
    const date=await p.evaluate(()=>new Date(board.confirmed_usage[0].started*1000).toLocaleString());
    await update();actual=await currentObjective(row);assert.ok(!actual.same&&!actual.oldConnected&&actual.text.includes(date));
  }
  before=await keepObjective(row);await update();actual=await currentObjective(row);
  assert.ok(actual.same&&actual.focus&&actual.selected===before.selected&&actual.created===before.created);
  await update(()=>{board.unpriced=[{usage_ref:"fictional-unpriced",member:"fiction-0",kind:"ordinary"}]});
  await scope.getByText("Record a missing price",{exact:true}).waitFor({state:"attached"});
  await update(()=>board.unpriced=[]);assert.equal(await scope.getByText("Record a missing price",{exact:true}).count(),0);
});
