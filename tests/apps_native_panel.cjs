// Exercise generic built-in apps without a provider, network or real account.
const {after,before,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
const site="https://native.example.invalid";
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());

async function mount(t,width=390,height=844,guest=false,timezoneId){
  const p=await browser.newPage({viewport:{width,height},hasTouch:width<600,offline:true,serviceWorkers:"block",timezoneId});
  p.setDefaultTimeout(3000);
  const errors=[];
  p.on("pageerror",e=>errors.push(e.message));
  t.after(async()=>{await p.close();assert.deepEqual(errors,[]);});
  await p.route("**/*",r=>{
    const url=new URL(r.request().url());
    if(url.origin===site&&url.pathname==="/")return r.fulfill({contentType:"text/html",body:
      '<!doctype html><meta charset="utf-8"><link rel=stylesheet href="/style.css"><link rel=stylesheet href="/participants.css">'+
      '<link rel=stylesheet href="/apps.css"><style>.apps-host{width:min(100%,420px);height:100dvh;margin:auto}'+
      '@media(max-width:600px){.apps-host{width:100%}}</style><div id="'+(guest?"participant-home":"detail")+
      '"><div class="apps-host" hidden></div></div>'});
    if(url.origin===site&&/^\/(style.css|participants.css|apps.css|apps.js|ui.js)$/.test(url.pathname))
      return r.fulfill({path:path.join(__dirname,"../portal",url.pathname)});
    errors.push(url.href);return r.abort();
  });
  await p.goto(site);
  await p.evaluate(async()=>{
    const {createApps}=await import("/apps.js"),root=document.querySelector(".apps-host");
    const app={id:"studio.example",revision:"v1",name:"Inventory",provider:"Studio",native:true,
      enabled:true,pinned:false,subscribed:false,permissions:{invoke:true,present:false,subscribe:true},
      description:"Find equipment and request a reservation."};
    const read={name:"availability",title:"Check availability",description:"View today’s equipment list.",
      effect:"read",version:"1",fresh:false,inputSchema:{type:"object",properties:{}}};
    const change={name:"reserve",title:"Reserve equipment",description:"Request a booking that your team can see.",
      effect:"change",version:"2",fresh:true,inputSchema:{type:"object",required:["item"],properties:{
        item:{type:"string",title:"Item"},extra:{type:"integer",title:"Extra hours",minimum:0,default:0},
        priority:{type:"boolean",title:"Priority",default:false},notes:{type:"string",title:"Notes"}}}};
    const ctx={epoch:1,destination:{thread:"group:2",root:77},label:"Studio"};
    const receipts=new Map(),fx=window.fx={app,ctx,read,change,tools:[read,change],calls:[],stamp:"a",receipts};
    const api=d=>{
      const {action,request_id}=d;
      if(action==="catalog")return {items:[app],pins:[],following:app.subscribed};
      if(action==="preferences"){
        for(const k of ["enabled","pinned","subscribed"])if(k in d)app[k]=d[k];
        if(d.subscribed)fx.seen=fx.stamp;
        if(!app.enabled)app.pinned=app.subscribed=false;
        return {item:app};
      }
      if(action==="tools")return {items:fx.tools};
      const tool=fx.tools.find(o=>o.name===d.tool);
      if(action==="describe")return {item:tool};
      if(action==="call"){
        const receipt={app:app.id,revision:app.revision,request_id,native:true,present:false,
          effect:tool.effect,version:tool.version,tool:d.tool,updated:1800000000,state:"succeeded",
          summary:tool.effect==="change"?"Reservation requested.":"Request processed."};
        receipts.set(request_id,receipt);
        return {item:{...receipt,data:{item:"Private detail",available:3}},view_stamp:app.view_stamp};
      }
      if(action==="receipt")return {item:receipts.get(request_id)};
      if(action==="results")return {items:[...receipts.values()]};
      if(action==="updates")return {items:[],following:app.subscribed};
      if(action==="changes")return {items:fx.seen===fx.stamp?[]:[
        {app:app.id,name:app.name,revision:app.revision,stamp:fx.stamp}]};
      if(action==="acknowledge"){
        if(d.stamp!==fx.stamp)throw Object.assign(Error("Newer update."),{status:409});
        fx.seen=d.stamp;return {ok:true};
      }
      throw Error("Unexpected "+action);
    };
    fx.people=[
      {id:"aster-001",name:"Aster Venn",role:"Coordinator",sector:"studio"},
      {id:"member-002",name:"Sam Rivera",role:"Engineer",sector:"engineering"},
      {id:"member-003",name:"Sam Rivera",role:"Researcher",sector:"developers"}];
    fx.panel=createApps({root,owner:!!document.getElementById("detail"),
      members:()=>fx.people?new Map(fx.people.map(person=>[person.id,person])):null,
      origin:()=>structuredClone(ctx),current:o=>o.epoch===ctx.epoch,
      show:()=>{root.hidden=false;},hide:()=>{root.hidden=true;},
      api:async d=>{
        fx.calls.push(structuredClone(d));
        const result=structuredClone(await (fx.hook?.(d)??api(d)));
        if(d.action===fx.lost){fx.lost=null;throw Error("Lost response");}
        return result;
      }});
    fx.open=()=>fx.panel.open(structuredClone(app));
  });
  return p;
}
const button=(p,name)=>p.getByRole("button",{name,exact:true});
const click=(p,name)=>button(p,name).click();
const calls=(p,action)=>p.evaluate(a=>fx.calls.filter(d=>d.action===a),action);
const text=(p,name)=>p.getByText(name,{exact:true});
async function prepare(p){
  await p.evaluate(()=>fx.open());
  await text(p,"Reserve equipment").click();
  await p.getByLabel("Item",{exact:true}).fill("Microscope");
}
async function check(p,tag){
  assert.deepEqual(await p.evaluate(()=>[document.documentElement,...document.querySelectorAll(
    ".ap-scroll,.ap-content,.ap-bar,.ap-values,.ap-actions,.ap-btn")].
    filter(el=>el.clientWidth&&el.scrollWidth>el.clientWidth+1).map(el=>el.className||el.tagName)),[]);
  assert.ok(await p.locator(".ap-bar button:visible").evaluateAll(buttons=>buttons.every(b=>{
    const {x,y,width,height}=b.getBoundingClientRect();
    return height>=44&&y>=0&&y+height<=innerHeight&&b.contains(document.elementFromPoint(x+width/2,y+height/2));
  })));
  if(process.env.STUDIO_TEST_SHOTS)await p.screenshot({path:path.join(process.env.STUDIO_TEST_SHOTS,tag+".png")});
}

for(const [width,height] of [[320,568],[390,844],[568,320],[1320,856]]){
  test("Review is distinct from sending and retains typed values at "+width,async t=>{
    const p=await mount(t,width,height);
    await p.evaluate(()=>fx.open());await text(p,"Reserve equipment").waitFor();
    assert.deepEqual(await p.locator(".ap-effect").allTextContents(),["Private view","Change · Recent sign-in"]);
    await check(p,"native-profile-"+width);
    await text(p,"Reserve equipment").click();
    const input=p.getByLabel("Item",{exact:true});
    await input.fill("Microscope");
    await check(p,"native-edit-"+width);
    const box=await button(p,"Review change").boundingBox();
    await input.press("Enter");await button(p,"Confirm change").waitFor();
    await p.keyboard.press("Enter");
    assert.deepEqual(await p.locator(".ap-review dd").allTextContents(),["Microscope","0","No"]);
    assert.match(await p.innerText(".ap-content"),/your team can see/);
    assert.ok(box.x+box.width<(await button(p,"Confirm change").boundingBox()).x);
    await check(p,"native-review-"+width);
    await click(p,"Edit inputs");assert.equal(await input.inputValue(),"Microscope");
    await input.fill("Portable microscope");
    await click(p,"Review change");await text(p,"Portable microscope").waitFor();
    assert.deepEqual(await calls(p,"call"),[]);
    await click(p,"Confirm change");await text(p,"Request received").waitFor();
    assert.deepEqual((await calls(p,"call")).map(d=>d.arguments),[{item:"Portable microscope",extra:0,priority:false}]);
    assert.match(await p.innerText(".ap-content"),/Check the app for current progress/);
    assert.equal(await button(p,"Share…").count(),0);await check(p,"native-submitted-"+width);
    await click(p,"Back");assert.equal(await input.inputValue(),"Portable microscope");
    assert.equal(await button(p,"Confirm change").count(),0);
  });
}

test("A participant sees a private view once and a status-only receipt later",async t=>{
  const p=await mount(t,320,568,true);
  await p.evaluate(()=>{fx.tools=[fx.read];fx.open();});
  await click(p,"View privately");await text(p,"Private detail").waitFor();
  await check(p,"native-private-320");
  assert.deepEqual((await calls(p,"call"))[0].arguments,{});
  await p.evaluate(()=>fx.panel.refresh());await text(p,"Private receipt").waitFor();
  assert.equal(await text(p,"Private detail").count(),0);
  await click(p,"Open fresh view");await click(p,"My receipts");
  await text(p,"Request processed.").click();
  await text(p,"Private receipt").waitFor();await check(p,"native-receipt-320");
  assert.equal(await p.locator(".ap-json").count(),0);
  assert.equal(await button(p,"Share…").count(),0);
  await click(p,"Open app");await button(p,"View privately").waitFor();
  assert.equal((await calls(p,"call")).length,1);
});

for(const change of [false,true])test("Lost "+(change?"change":"read")+" checks the original receipt only",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{fx.lost="call";});
  if(change){await prepare(p);await click(p,"Review change");await click(p,"Confirm change");}
  else{
    await p.evaluate(()=>fx.open());await text(p,"Check availability").click();
    await click(p,"View privately");
  }
  await text(p,"Unconfirmed").waitFor();await click(p,"Back");
  await button(p,"Check receipt").waitFor();
  assert.ok(await button(p,change?"Review change":"View privately").isDisabled());
  assert.equal(await button(p,"Start a new request").count(),0);
  await p.evaluate(()=>fx.panel.close());
  await p.evaluate(()=>fx.open());await text(p,change?"Reserve equipment":"Check availability").click();
  await click(p,"Check receipt");await text(p,change?"Request received":"Private receipt").waitFor();
  assert.equal(await text(p,"Private detail").count(),0);
  assert.equal((await calls(p,"call")).length,1);
  assert.deepEqual((await calls(p,"receipt")).map(r=>r.request_id),(await calls(p,"call")).map(r=>r.request_id));
});

for(const status of [403,409,428])test("Rejected change "+status+" returns to the exact editable draft",async t=>{
  const p=await mount(t,320,568);await prepare(p);await click(p,"Review change");
  await p.evaluate(status=>{
    fx.hook=d=>{if(d.action==="call")throw Object.assign(Error("Check the current terms."),{status});};
  },status);
  await click(p,"Confirm change");
  await p.getByText(status===428?/sign-in in Settings/:/Check the current terms/).waitFor();
  assert.ok(await button(p,"Confirm change").isDisabled());
  await check(p,"native-rejection-"+status);
  await click(p,"Edit inputs");
  const input=p.getByLabel("Item",{exact:true});
  assert.equal(await input.inputValue(),"Microscope");assert.ok(await input.isEditable());
  assert.equal((await calls(p,"call")).length,1);assert.deepEqual(await calls(p,"receipt"),[]);
});

test("A delayed permission change cannot restore private details or submit twice",async t=>{
  const p=await mount(t);await prepare(p);await click(p,"Review change");
  await p.evaluate(()=>{
    fx.hook=d=>d.action==="call"?new Promise(done=>fx.finish=()=>done({item:{
      state:"succeeded",effect:"change",tool:d.tool,summary:"Private response",data:{name:"Hidden text"}}})):null;
  });
  await button(p,"Confirm change").evaluate(el=>{el.click();el.click();});
  await button(p,"Submitting…").waitFor();
  await p.evaluate(()=>{fx.app.permissions.invoke=false;return fx.panel.refresh();});
  await p.getByText(/no longer available to you/).waitFor();
  await p.evaluate(()=>fx.finish());
  assert.doesNotMatch(await p.innerText(".ap-panel"),/Hidden text|Microscope|Request received/);
  assert.equal((await calls(p,"call")).length,1);
});

test("The effects advertised at intake must still match at confirmation",async t=>{
  const p=await mount(t);await prepare(p);
  await p.evaluate(()=>{fx.change.fresh=false;});
  await click(p,"Review change");await p.getByText(/operation changed/).waitFor();
  assert.equal(await button(p,"Confirm change").count(),0);assert.deepEqual(await calls(p,"call"),[]);
});

test("A no-input change always needs a separate confirmation",async t=>{
  const p=await mount(t,568,320);
  await p.evaluate(()=>{fx.change.inputSchema=fx.read.inputSchema;fx.tools=[fx.change];fx.open();});
  await click(p,"Review change");await text(p,"This action takes no inputs.").waitFor();
  await click(p,"Go back");assert.deepEqual(await calls(p,"call"),[]);
  await click(p,"Review change");await click(p,"Confirm change");await text(p,"Request received").waitFor();
  assert.deepEqual((await calls(p,"call")).map(d=>d.arguments),[{}]);
});

test("Private notices start on follow and acknowledge only the explicitly opened stamp",async t=>{
  const p=await mount(t,390,844);
  await p.evaluate(()=>fx.panel.open());await click(p,"Updates");await text(p,"No shared updates yet.").waitFor();
  assert.deepEqual(await calls(p,"changes"),[]);
  await click(p,"Browse");await text(p,"Inventory").click();
  await text(p,"Access & updates").click();await click(p,"Follow updates");await button(p,"Unfollow updates").waitFor();
  await check(p,"native-settings-390");
  await click(p,"Back");await click(p,"Updates");await text(p,"You’re up to date.").waitFor();
  await p.evaluate(()=>{fx.stamp="b";});await click(p,"Refresh");
  await p.locator(".ap-notices .ap-row").waitFor();
  await check(p,"native-updates-390");assert.deepEqual(await calls(p,"acknowledge"),[]);
  await p.evaluate(()=>{fx.stamp="c";});await p.locator(".ap-notices .ap-row").click();
  await p.getByText(/may still be listed/).waitFor();assert.equal(await p.evaluate(()=>fx.seen),"a");
  await click(p,"Back");await p.locator(".ap-notices .ap-row").click();
  await text(p,"Check availability").waitFor();
  assert.deepEqual(await calls(p,"acknowledge"),["b","c"].map(stamp=>({action:"acknowledge",app:"studio.example",revision:"v1",stamp})));
  await text(p,"Access & updates").click();await click(p,"Unfollow updates");await button(p,"Follow updates").waitFor();
  const reads=(await calls(p,"changes")).length;
  await click(p,"Back");await text(p,"No shared updates yet.").waitFor();
  assert.equal((await calls(p,"changes")).length,reads);
  assert.deepEqual(await calls(p,"call"),[]);
});

test("A replaced installation cannot mark a notification seen or open its operations",async t=>{
  const p=await mount(t,320,568,true);
  await p.evaluate(()=>{fx.app.subscribed=true;fx.panel.open();});
  await click(p,"Updates");const entry=p.locator(".ap-notices .ap-row");await entry.waitFor();
  await p.evaluate(()=>{fx.app.revision="v2";});await entry.click();
  await p.getByText(/update is no longer available/).waitFor();
  assert.deepEqual(await calls(p,"acknowledge"),[]);assert.deepEqual(await calls(p,"tools"),[]);
});

test("Turning off the surface stays separate from revocation and existing work",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{fx.app.permissions.subscribe=false;fx.open();});
  await text(p,"Access & updates").click();
  assert.match(await p.innerText(".ap-settings"),/revoke access or stop work/);
  assert.doesNotMatch(await p.innerText(".ap-settings"),/Follow updates|Mute/);
  await click(p,"Turn off for me");await button(p,"Enable app").waitFor();
  assert.deepEqual(await calls(p,"preferences"),[{action:"preferences",app:"studio.example",revision:"v1",enabled:false}]);
  assert.deepEqual(await calls(p,"call"),[]);assert.deepEqual(await calls(p,"changes"),[]);
});

test("An app can explain what turning it off will stop and what must be set up again",async t=>{
  const p=await mount(t,320,568);
  const warning="Turning this off ends the import. Reconnect to approve a new one.";
  await p.evaluate(value=>{fx.app.off_notice=value;fx.open();},warning);
  await text(p,"Access & updates").click();
  assert.match(await p.innerText(".ap-settings"),/ends the import/);
  assert.doesNotMatch(await p.innerText(".ap-settings"),/work continue/);
  await click(p,"Turn off for me");await button(p,"Enable app").waitFor();
  assert.match(await p.innerText(".ap-box"),/approve a new one/);
  assert.deepEqual(await calls(p,"call"),[]);
});

test("Scope of a consequential disable is visible and cancellation is a no-op",async t=>{
  const p=await mount(t,320,568);
  await p.evaluate(()=>{
    Object.assign(fx.app,{off_label:"Turn off all accounts",off_notice:"Every account will need new approval."});
    fx.open();
  });
  await text(p,"Access & updates").click();
  assert.equal(await button(p,"Turn off for me").count(),0);
  await click(p,"Turn off all accounts");
  await text(p,"Every account will need new approval.").waitFor();
  await button(p,"Confirm turn off").waitFor();await check(p,"native-disable-review");
  await click(p,"Keep on");assert.deepEqual(await calls(p,"preferences"),[]);
  await click(p,"Turn off all accounts");await click(p,"Confirm turn off");
  await button(p,"Enable app").waitFor();
  assert.deepEqual(await calls(p,"preferences"),[{action:"preferences",app:"studio.example",revision:"v1",enabled:false}]);
});

test("Explicit confirmation cannot advance to review with No",async t=>{
  const p=await mount(t,390,660);
  await p.evaluate(()=>{
    const inputs=fx.change.inputSchema;
    inputs.properties.confirm={type:"boolean",title:"Approve this reservation"};
    inputs.required.push("confirm");
  });
  await prepare(p);
  const confirm=p.getByLabel("Approve this reservation",{exact:true});
  await confirm.selectOption({label:"No"});await click(p,"Review change");
  assert.match(await confirm.evaluate(el=>el.validationMessage),/Choose Yes/);
  assert.equal(await button(p,"Confirm change").count(),0);
  assert.deepEqual(await calls(p,"call"),[]);
  await confirm.selectOption({label:"Yes"});await click(p,"Review change");
  await click(p,"Confirm change");await text(p,"Request received").waitFor();
  const [request]=await calls(p,"call");assert.equal(request.arguments.confirm,true);
  assert.equal(request.arguments.priority,false);
});

test("Receipts in the same minute have the same visible suffix in list and detail",async t=>{
  const p=await mount(t,320,568);
  await p.evaluate(()=>{
    for(const suffix of ["12bcd987","88def102"]){
      const request_id="c".repeat(24)+suffix;
      fx.receipts.set(request_id,{app:fx.app.id,revision:fx.app.revision,request_id,native:true,
        present:false,effect:"read",tool:fx.read.name,updated:1800000000,state:"succeeded",
        summary:"Request processed."});
    }
    fx.open();
  });
  await click(p,"My receipts");
  const rows=p.locator(".ap-row");
  await rows.nth(1).waitFor();await check(p,"native-distinct-320");
  assert.match(await rows.first().innerText(),/#12bcd987/);
  assert.match(await rows.last().innerText(),/#88def102/);
  await rows.last().click();await text(p,"Private receipt").waitFor();
  assert.match(await p.innerText(".ap-panel"),/#88def102/);
  assert.doesNotMatch(await p.innerText(".ap-panel"),/#12bcd987/);
});

test("A native boolean reads as Yes or No and leaves literal text untouched",async t=>{
  const p=await mount(t);await prepare(p);
  const priority=p.getByLabel("Priority",{exact:true});
  assert.equal(await priority.locator("option:checked").textContent(),"No");
  await priority.selectOption({label:"Yes"});
  await p.getByLabel("Notes",{exact:true}).fill("false");
  await click(p,"Review change");await button(p,"Confirm change").waitFor();
  assert.deepEqual(await p.locator(".ap-review dd").allTextContents(),["Microscope","0","Yes","false"]);
  await click(p,"Confirm change");
  assert.deepEqual((await calls(p,"call"))[0].arguments,{item:"Microscope",extra:0,priority:true,notes:"false"});
});

// The first request is dropped before the synthetic handler receives it.
async function interrupted(t,change=true){
  const p=await mount(t,320,568,!change);
  await p.evaluate(()=>{
    fx.absent=d=>({item:{app:d.app,revision:d.revision,request_id:d.request_id,
      state:"not_recorded",native:true,present:false}});
    fx.hook=d=>{
      if(d.action==="call"&&!fx.original){fx.original=structuredClone(d);throw Error("Connection lost");}
      if(d.action==="receipt"&&!fx.receipts.has(d.request_id))return fx.absent(d);
    };
  });
  if(change){
    await prepare(p);await click(p,"Review change");await click(p,"Confirm change");
  }else{
    await p.evaluate(()=>fx.open());await text(p,"Check availability").click();await click(p,"View privately");
  }
  await text(p,"Unconfirmed").waitFor();
  assert.equal(await p.evaluate(()=>fx.receipts.size),0);
  assert.equal(await button(p,"Review again").count(),0);
  return p;
}

for(const change of [false,true])test("Only explicit review resends the missing "+(change?"change":"read")+" with its original ID",async t=>{
  const p=await interrupted(t,change);
  await click(p,"Check receipt");await button(p,"Review again").waitFor();
  await check(p,change?"missing-change":"missing-read");
  await click(p,"Back");await button(p,"Check receipt").waitFor();
  await p.evaluate(()=>{fx.panel.close();fx.open();});
  await text(p,change?"Reserve equipment":"Check availability").click();
  await button(p,"Check receipt").waitFor();
  assert.ok(await button(p,change?"Review change":"View privately").isDisabled());
  if(change){
    assert.ok(await p.getByLabel("Item",{exact:true}).isDisabled());
    await p.evaluate(()=>{fx.change.inputSchema.properties.extra.default=4;});
  }
  await click(p,"Check receipt");
  const box=await button(p,"Review again").boundingBox();await click(p,"Review again");
  const action=button(p,change?"Confirm change":"View privately");
  await action.waitFor();await p.keyboard.press("Enter");
  assert.ok(box.x+box.width<(await action.boundingBox()).x);
  assert.deepEqual(await p.locator(".ap-review dd").allTextContents(),change?["Microscope","0","No"]:[]);
  assert.equal((await calls(p,"call")).length,1);
  await check(p,change?"retry-change":"retry-read");
  await action.evaluate(b=>{b.click();b.click();});
  await text(p,"Private detail").waitFor();
  const [first]=await calls(p,"call");
  assert.deepEqual(await calls(p,"call"),[first,first]);
  assert.deepEqual((await calls(p,"receipt")).map(d=>d.request_id),Array(3).fill(first.request_id));
  assert.equal(await p.evaluate(()=>fx.receipts.size),1);
  assert.deepEqual(await p.evaluate(()=>[localStorage.length,sessionStorage.length,location.search,location.hash]),[0,0,"",""]);
});

test("Late commitment while reviewing shows the status without sending again",async t=>{
  const p=await interrupted(t);await click(p,"Check receipt");await click(p,"Review again");
  await p.evaluate(()=>{
    const {app,revision,request_id,tool,version}=fx.original;
    fx.receipts.set(request_id,{app,revision,request_id,tool,version,effect:"change",state:"succeeded",
      summary:"Reservation requested.",native:true,present:false});
  });
  await click(p,"Confirm change");await text(p,"Request received").waitFor();
  assert.equal(await text(p,"Private detail").count(),0);
  assert.equal((await calls(p,"call")).length,1);assert.equal((await calls(p,"receipt")).length,2);
  await click(p,"Back");assert.ok(await button(p,"Review change").isEnabled());
});

test("An unavailable receipt keeps its reference and retry only checks its status",async t=>{
  const p=await interrupted(t),[submitted]=await calls(p,"call");
  const reference="#"+submitted.request_id.slice(-8);
  await p.evaluate(()=>{
    fx.hook=d=>{
      if(d.action!=="receipt")return;
      if(!fx.failedCheck){fx.failedCheck=true;throw Object.assign(Error(),{status:503});}
      const record=fx.absent(d);
      record.item.state="withheld";
      return record;
    };
  });
  await click(p,"Check receipt");await text(p,"Receipt "+reference).waitFor();
  assert.match(await p.innerText(".ap-panel"),/won’t submit another request/);
  await check(p,"receipt-unavailable");
  await click(p,"Try again");await text(p,"Withheld").waitFor();
  assert.ok((await p.innerText(".ap-panel")).includes(reference));
  assert.deepEqual((await calls(p,"receipt")).map(d=>d.request_id),Array(2).fill(submitted.request_id));
  assert.equal((await calls(p,"call")).length,1);
});

for(const issue of ["revision","ID","409","403","unknown"])test("A missing receipt cannot be assumed on "+issue,async t=>{
  const p=await interrupted(t);
  await p.evaluate(issue=>{
    fx.hook=d=>{
      if(d.action!=="receipt")return;
      if(Number(issue))throw Object.assign(Error("Check access."),{status:Number(issue)});
      const result=fx.absent(d);
      if(issue==="revision")result.item.revision="v2";
      if(issue==="ID")result.item.request_id="elsewhere";
      if(issue==="unknown")result.item.state="unconfirmed";
      return result;
    };
  },issue);
  await click(p,"Check receipt");
  await p.getByText(/Check access|Couldn’t verify this receipt|Unconfirmed/).first().waitFor();
  assert.equal(await button(p,"Review again").count(),0);
  await click(p,"Back");await button(p,"Check receipt").waitFor();
  assert.ok(await button(p,"Review change").isDisabled());assert.equal((await calls(p,"call")).length,1);
});

test("A delayed final check cannot send from a closed screen",async t=>{
  const p=await interrupted(t);await click(p,"Check receipt");await click(p,"Review again");
  await p.evaluate(()=>{fx.hook=d=>d.action==="receipt"?new Promise(done=>fx.end=()=>done(fx.absent(d))):null;});
  await click(p,"Confirm change");await p.waitForFunction(()=>!!fx.end);
  await p.evaluate(()=>{fx.panel.close();fx.open();});
  await text(p,"Reserve equipment").click();await button(p,"Check receipt").waitFor();
  await p.evaluate(()=>fx.end());await p.getByText(/last request is unconfirmed/).waitFor();
  assert.equal((await calls(p,"call")).length,1);assert.ok(await button(p,"Review change").isDisabled());
});

test("A second rejected delivery stays held and cannot replace the original ID",async t=>{
  const p=await interrupted(t);await click(p,"Check receipt");await click(p,"Review again");
  await p.evaluate(()=>{
    fx.hook=d=>{
      if(d.action==="call")throw Object.assign(Error("Different request."),{status:409});
      if(d.action==="receipt")return fx.absent(d);
    };
  });
  await click(p,"Confirm change");await text(p,"Unconfirmed").waitFor();await click(p,"Back");
  await button(p,"Check receipt").waitFor();assert.ok(await button(p,"Review change").isDisabled());
  const [first]=await calls(p,"call");assert.deepEqual(await calls(p,"call"),[first,first]);
});

test("A changed operation or a cleared session cannot use an old review",async t=>{
  const p=await interrupted(t);await click(p,"Check receipt");await button(p,"Review again").waitFor();
  await p.evaluate(()=>{fx.change.version="new";});
  await click(p,"Review again");await button(p,"Try again").waitFor();
  assert.equal(await button(p,"Confirm change").count(),0);
  await p.evaluate(()=>{fx.panel.clear();fx.ctx.epoch++;fx.change.version="2";fx.open();});
  await text(p,"Reserve equipment").click();
  assert.equal(await p.getByLabel("Item",{exact:true}).inputValue(),"");
  assert.equal(await button(p,"Review again").count(),0);
  assert.equal((await calls(p,"call")).length,1);
});

async function missingRequest(t,erased=false){
  const p=await interrupted(t);
  await click(p,"Check receipt");await button(p,"Review again").waitFor();
  if(erased){
    await click(p,"Back");await button(p,"Check receipt").waitFor();
    await click(p,"Back");await text(p,"Access & updates").click();
    await click(p,"Turn off for me");await click(p,"Enable app");
    await text(p,"Reserve equipment").click();await button(p,"Check receipt").waitFor();
    assert.equal(await p.getByLabel("Item",{exact:true}).inputValue(),"");
    await click(p,"Check receipt");await text(p,"No receipt yet").waitFor();
    assert.equal(await button(p,"Review again").count(),0);
  }
  await p.evaluate(()=>{
    fx.cancel=d=>({...fx.absent(d).item,tool:"",version:"",state:"cancelled",
      updated:1800000000,summary:"Cancelled before processing"});
    const prior=fx.hook;
    fx.hook=d=>{
      if(d.action!=="cancel_pending")return prior(d);
      const item=fx.receipts.get(d.request_id)||fx.cancel(d);
      fx.receipts.set(d.request_id,item);
      return {item};
    };
  });
  return p;
}

for(const erased of [true,false])test("Cancel only this missing request with "+(erased?"cleared":"retained")+" inputs",async t=>{
  const p=await missingRequest(t,erased);
  const cancel=button(p,"Cancel pending request");await cancel.waitFor();
  await check(p,erased?"pending-cleared":"pending-retained");
  assert.equal((await calls(p,"cancel_pending")).length,0);
  await cancel.evaluate(b=>{b.click();b.click();});
  await text(p,"Cancelled before processing").waitFor();await check(p,"pending-done");
  const {app,revision,request_id}=await p.evaluate(()=>fx.original);
  assert.deepEqual(await calls(p,"cancel_pending"),[{action:"cancel_pending",app,revision,request_id}]);
  await click(p,"Return to form");const field=p.getByLabel("Item",{exact:true});await field.waitFor();
  assert.ok(await field.isEditable());assert.equal(await field.inputValue(),erased?"":"Microscope");
  await click(p,"Back");await click(p,"My receipts");await text(p,"Cancelled before processing").click();
  await click(p,"Back to receipts");await text(p,"Cancelled before processing").waitFor();
  assert.equal(await cancel.count(),0);assert.equal((await calls(p,"call")).length,1);
});

test("A late commit wins over cancellation and is shown as a receipt",async t=>{
  const p=await missingRequest(t,true);
  await p.evaluate(()=>{
    const {app,revision,request_id,tool,version}=fx.original;
    fx.receipts.set(request_id,{app,revision,request_id,tool,version,effect:"change",state:"succeeded",
      summary:"Reservation requested.",native:true,present:false});
  });
  await click(p,"Cancel pending request");await text(p,"Request received").waitFor();
  assert.equal(await text(p,"Cancelled before processing").count(),0);
  await click(p,"Back");await button(p,"Review change").waitFor();
  assert.ok(await button(p,"Review change").isEnabled());assert.equal((await calls(p,"call")).length,1);
});

test("Leaving a pending cancellation holds the form until its own receipt arrives",async t=>{
  const p=await missingRequest(t,true);
  await p.evaluate(()=>{
    const prior=fx.hook;
    fx.hook=d=>d.action==="cancel_pending"?new Promise(done=>fx.finish=()=>done(prior(d))):prior(d);
  });
  await click(p,"Cancel pending request");await text(p,"Cancelling…").waitFor();
  await click(p,"Back");await button(p,"Check receipt").waitFor();
  assert.ok(await button(p,"Review change").isDisabled());
  await p.evaluate(()=>fx.finish());await p.getByText(/Request finished/).waitFor();
  assert.ok(await button(p,"Review change").isEnabled());
  await click(p,"Check receipt");await text(p,"Cancelled before processing").waitFor();
  assert.equal((await calls(p,"call")).length,1);
});

for(const issue of ["lost","ID","403","409"])test("Cancellation stays unconfirmed on "+issue,async t=>{
  const p=await missingRequest(t,true);
  await p.evaluate(issue=>{
    if(issue==="lost"){fx.lost="cancel_pending";return;}
    const prior=fx.hook;
    fx.hook=d=>{
      if(d.action!=="cancel_pending")return prior(d);
      if(issue==="ID")return {item:{...fx.cancel(d),request_id:"wrong"}};
      throw Object.assign(Error("Check current access."),{status:Number(issue)});
    };
  },issue);
  await click(p,"Cancel pending request");await button(p,"Check receipt").waitFor();
  assert.equal(await text(p,"Cancelled before processing").count(),0);
  await click(p,"Back");await button(p,"Check receipt").waitFor();
  assert.ok(await button(p,"Review change").isDisabled());
  if(issue==="lost"){
    await click(p,"Check receipt");await click(p,"Return to form");await button(p,"Review change").waitFor();
    assert.ok(await button(p,"Review change").isEnabled());
  }
  assert.equal((await calls(p,"call")).length,1);assert.equal((await calls(p,"cancel_pending")).length,1);
});

test("A missing private read can be cancelled without loading a new view",async t=>{
  const p=await interrupted(t,false);
  await p.evaluate(()=>{
    const prior=fx.hook;
    fx.hook=d=>d.action==="cancel_pending"?{item:{...fx.absent(d).item,state:"cancelled"}}:prior(d);
  });
  await click(p,"Check receipt");await click(p,"Cancel pending request");await click(p,"Return to form");
  await button(p,"View privately").waitFor();assert.ok(await button(p,"View privately").isEnabled());
  assert.equal((await calls(p,"call")).length,1);assert.equal((await calls(p,"cancel_pending")).length,1);
});

test("A late cancellation cannot interrupt another operation or release it",async t=>{
  const p=await missingRequest(t,true);
  await p.evaluate(()=>{
    const prior=fx.hook;
    fx.hook=d=>{
      if(d.action==="cancel_pending")return new Promise(done=>fx.finish=()=>done(prior(d)));
      if(d.action==="call")throw Error("Connection lost");
      return prior(d);
    };
  });
  await click(p,"Cancel pending request");await text(p,"Cancelling…").waitFor();
  await click(p,"Back");await click(p,"Back");await text(p,"Check availability").click();
  await click(p,"View privately");await text(p,"Unconfirmed").waitFor();
  await p.evaluate(()=>fx.finish());await click(p,"Back");await button(p,"Check receipt").waitFor();
  assert.ok(await button(p,"View privately").isDisabled());
  await click(p,"Back");await text(p,"Reserve equipment").click();await button(p,"Review change").waitFor();
  assert.ok(await button(p,"Review change").isEnabled());
  assert.equal((await calls(p,"call")).length,2);assert.equal((await calls(p,"cancel_pending")).length,1);
});

async function records(t,width=390,height=844,minimum=null){
  const p=await mount(t,width,height);
  await p.evaluate(minimum=>{
    const {app,change,read}=fx;
    if(minimum!==null)change.inputSchema.minProperties=minimum;
    const pick=k=>({name:k.name,title:k.title,version:k.version,effect:k.effect,fresh:k.fresh});
    const token="x".repeat(60);
    fx.entries=[{item:token,name:"Studio A",expires:1900000000},
                {item:"y".repeat(60),name:"Studio B",expires:1900000001}];
    const actions=fx.entries.map(({item,name},i)=>({tool:pick(change),row:i,group:"items",
      label:"Reserve",target:name+" · Morning",arguments:{item}}));
    // Some operations name their selection field differently on the result.
    fx.entries[0].read_selection="a".repeat(64);
    actions.push({tool:pick(read),row:0,group:"items",label:"Details",target:"Studio A",
      arguments:{selection:fx.entries[0].read_selection}});
    read.inputSchema.properties.selection={type:"string"};
    read.inputSchema.properties.cursor={type:"integer"};
    actions.push({tool:pick(read),label:"Next page",target:"More studios",arguments:{cursor:2}});
    fx.hook=d=>{
      if(d.action!=="call"||d.tool!==read.name||d.arguments.cursor)return;
      const result={app:app.id,revision:app.revision,request_id:d.request_id,native:true,present:false,
        effect:read.effect,version:read.version,tool:d.tool,updated:1800000000,state:"succeeded"};
      fx.receipts.set(d.request_id,result);
      return {item:{...result,data:{items:fx.entries},summary:"Available rooms",actions,timestamps:["expires"]}};
    };
    fx.open();
  },minimum);
  await text(p,"Check availability").click();await click(p,"View privately");
  await button(p,"Reserve · Studio B · Morning").waitFor();
  return p;
}

for(const [width,height] of [[320,568],[390,844],[568,320],[880,810],[1320,810]]){
  test("Choose the exact target, fill only missing fields and review before requesting at "+width,async t=>{
    const p=await records(t,width,height);
    const card=p.locator(".ap-result");
    assert.doesNotMatch(await card.innerText(),/1900000000|xxxxxx|a{64}|yyyyyy/);
    await check(p,"choice-list-"+width);
    await text(p,"View JSON").click();await p.locator(".ap-json pre").waitFor();
    assert.match(await card.innerText(),/1900000000/);
    assert.match(await card.innerText(),/a{64}/);
    await click(p,"Reserve · Studio B · Morning");
    await text(p,"Studio B · Morning").waitFor();
    assert.equal(await p.getByLabel("Item",{exact:true}).count(),0);
    await p.getByLabel("Notes",{exact:true}).fill("Please keep the room quiet");
    await check(p,"choice-form-"+width);
    await text(p,"Selected fields").click();
    await click(p,"Review change");await button(p,"Confirm change").waitFor();
    assert.doesNotMatch(await p.locator(".ap-box").innerText(),/yyyyyy/);
    assert.match(await p.locator(".ap-box").innerText(),/Studio B/);
    await check(p,"choice-review-"+width);
    await click(p,"Edit inputs");await p.locator("details[open] pre").waitFor();
    assert.equal(await p.getByLabel("Notes",{exact:true}).inputValue(),"Please keep the room quiet");
    await click(p,"Review change");await button(p,"Confirm change").waitFor();
    assert.equal((await calls(p,"call")).length,1);
    await click(p,"Confirm change");await text(p,"Request received").first().waitFor();
    assert.deepEqual((await calls(p,"call")).map(v=>v.arguments),[{},
      {item:"y".repeat(60),extra:0,priority:false,notes:"Please keep the room quiet"}]);
    assert.equal((await calls(p,"share")).length,0);
  });
}

for(const width of [320,1180])for(const minimum of [4,5])test("Named form minimum property count includes each exact preset once at "+width+" minimum="+minimum,async t=>{
 const p=await records(t,width,760,minimum);
 await click(p,"Reserve · Studio B · Morning");await p.locator(".ap-form").waitFor();
 assert.equal(await p.getByLabel("Item",{exact:true}).count(),0);
 if(minimum===5){
   assert.equal(await button(p,"Review change").count(),0);await p.getByText(/can’t display yet/).waitFor();
   assert.equal((await calls(p,"call")).length,1);return;
 }
 await p.getByLabel("Notes",{exact:true}).fill("Keep quiet");await click(p,"Review change");await button(p,"Confirm change").waitFor();
 assert.equal((await calls(p,"call")).length,1);await click(p,"Confirm change");await text(p,"Request received").first().waitFor();
 assert.deepEqual((await calls(p,"call")).map(v=>v.arguments),[{}, {item:"y".repeat(60),extra:0,priority:false,notes:"Keep quiet"}]);
});

test("A deliberate Next reads once, including on a double click. Repaint and Back do not repeat it",async t=>{
  const p=await records(t);
  await button(p,"Next page · More studios").evaluate(b=>{b.click();b.click();});
  await text(p,"Private detail").waitFor();
  assert.deepEqual((await calls(p,"call")).map(v=>v.arguments),[{},{cursor:2}]);
  await click(p,"Back");await button(p,"View privately").waitFor();
  await p.evaluate(()=>fx.panel.refresh());
  assert.equal((await calls(p,"call")).length,2);
});

test("A stale choice cannot open the new form or cause a change",async t=>{
  const p=await records(t);
  await p.evaluate(()=>fx.change.version="3");
  await click(p,"Reserve · Studio A · Morning");
  await button(p,"Try again").waitFor();
  assert.equal(await button(p,"Review change").count(),0);
  assert.equal((await calls(p,"call")).length,1);
});

for(const review of [false,true])test("Re-enabling cannot keep a selected target in "+(review?"review":"a draft"),async t=>{
  const p=await records(t);
  await click(p,"Reserve · Studio B · Morning");
  await p.getByLabel("Notes",{exact:true}).fill("Quiet room");
  if(review)await click(p,"Review change");
  await p.evaluate(()=>{fx.app.subscribed=true;return fx.panel.refresh("follow");});
  assert.match(await p.locator(".ap-content").innerText(),/Studio B/);
  await p.evaluate(()=>{fx.app.view_stamp="fresh grant";return fx.panel.refresh("off and on");});
  await text(p,"Private receipt").waitFor();
  assert.doesNotMatch(await p.innerText(".ap-panel"),/Quiet room|Studio B|Confirm change/);
  await click(p,"Back");await button(p,"View privately").waitFor();
  assert.equal((await calls(p,"call")).length,1);
});

for(const change of ["menu","off and on","settle while off"])for(const lost of [false,true])
test("A changed grant retains the submitted receipt · "+change+" · "+(lost?"lost":"late")+" reply",async t=>{
  const p=await records(t);
  await click(p,"Reserve · Studio B · Morning");
  await click(p,"Review change");
  await p.evaluate(lost=>{
    fx.hook=d=>{
      if(d.action!=="call")return;
      const r={app:d.app,revision:d.revision,request_id:d.request_id,native:true,present:false,
        effect:"change",version:d.version,tool:d.tool,updated:1800000000,state:"succeeded",summary:"Reserve a studio"};
      fx.receipts.set(d.request_id,r);
      return new Promise((resolve,reject)=>fx.release=()=>lost?reject(Error("Lost reply")):
        resolve({item:{...r,data:{item:"Former private detail"}},view_stamp:"previous"}));
    };
  },lost);
  await click(p,"Confirm change");await p.waitForFunction(()=>!!fx.release);
  if(change!=="menu"){
    await p.evaluate(()=>{fx.app.enabled=false;return fx.panel.refresh("off");});
    await p.getByText(/no longer available to you/).waitFor();
    if(change==="settle while off")await p.evaluate(()=>fx.release());
    assert.doesNotMatch(await p.innerText(".ap-panel"),/Studio B|Confirm change|Former private detail|Request received/);
    assert.deepEqual(await calls(p,"receipt"),[]);
  }
  await p.evaluate(()=>{fx.app.enabled=true;fx.app.view_stamp="expanded";fx.app.pinned=true;return fx.panel.refresh("pin");});
  await button(p,"Unpin app").waitFor();
  assert.doesNotMatch(await p.innerText(".ap-panel"),/Studio B|Confirm change/);
  if(change!=="settle while off")await p.evaluate(()=>fx.release());
  await text(p,"Submitted “Reserve a studio”").waitFor();
  const [read,write]=await calls(p,"call");
  assert.notEqual(read.request_id,write.request_id);
  assert.deepEqual((await calls(p,"receipt")).map(d=>d.request_id),[write.request_id]);
  assert.doesNotMatch(await p.innerText(".ap-panel"),/Studio B|Former private detail/);
  await click(p,"Back");await text(p,"Private receipt").waitFor();
  assert.deepEqual((await calls(p,"call")).map(d=>d.tool),["availability","reserve"]);
});

for(const lossFirst of [false,true])
test("A failed access check points to receipts "+(lossFirst?"after":"before")+" the change loses its reply",async t=>{
  const p=await records(t,320,568);
  await click(p,"Reserve · Studio B · Morning");await click(p,"Review change");
  await p.evaluate(()=>{
    fx.hook=d=>{
      if(d.action==="catalog")return new Promise((_,reject)=>fx.fail=()=>reject(Object.assign(Error("Unavailable"),{status:503})));
      if(d.action==="call")return new Promise((_,reject)=>fx.lose=()=>reject(Error("Lost reply")));
    };
  });
  await click(p,"Confirm change");await p.waitForFunction(()=>!!fx.lose);
  await p.evaluate(()=>{fx.check=fx.panel.refresh("changed");});
  await p.waitForFunction(()=>!!fx.fail);
  if(lossFirst){
    await p.evaluate(()=>fx.lose());
    await button(p,"Check receipt").waitFor();
  }
  await p.evaluate(()=>{fx.fail();return fx.check;});
  if(!lossFirst)await p.evaluate(()=>fx.lose());
  await button(p,"Browse apps").waitFor();
  assert.match(await p.innerText(".ap-panel"),/My receipts.*before trying it again/);
  assert.doesNotMatch(await p.innerText(".ap-panel"),/Studio B|Confirm change/);
  assert.deepEqual((await calls(p,"call")).map(d=>d.tool),["availability","reserve"]);
});

for(const first of ["denial","inventory"])test("A confirmed refusal survives the next refresh · "+first+" first",async t=>{
  const p=await records(t,320,568);
  await click(p,"Reserve · Studio B · Morning");await click(p,"Review change");
  await p.evaluate(()=>{
    fx.hook=d=>{
      if(d.action==="call")return new Promise((_,reject)=>fx.deny=()=>reject(Object.assign(Error("Selection expired."),{status:409})));
      if(d.action==="catalog")return new Promise(resolve=>fx.release=()=>{
        fx.hook=null;
        fx.app.view_stamp="updated";
        resolve({items:[fx.app]});
      });
    };
  });
  await click(p,"Confirm change");await p.waitForFunction(()=>!!fx.deny);
  await p.evaluate(()=>{fx.check=fx.panel.refresh("inventory");});await p.waitForFunction(()=>!!fx.release);
  if(first==="inventory")await p.evaluate(()=>{fx.release();return fx.check;});
  await p.evaluate(()=>fx.deny());
  await text(p,"Selection expired.").waitFor();
  if(first==="denial")await p.evaluate(()=>{fx.release();return fx.check;});
  await p.evaluate(()=>{fx.app.pinned=true;return fx.panel.refresh("pin");});
  await text(p,"Selection expired.").waitFor();
  assert.doesNotMatch(await p.innerText(".ap-panel"),/Confirm change|Studio B|Private receipt|may still arrive/);
  assert.deepEqual(await calls(p,"receipt"),[]);
  await click(p,"Back");await text(p,"Private receipt").waitFor();
  assert.deepEqual((await calls(p,"call")).map(d=>d.tool),["availability","reserve"]);
});

for(const timing of ["pending","failed"])for(const changed of [false,true])
test("Back rechecks a "+timing+" access read with "+(changed?"a renewed":"the same")+" grant",async t=>{
  const p=await records(t,390,660);
  await click(p,"Reserve · Studio B · Morning");await p.getByLabel("Notes",{exact:true}).fill("Hold until Friday");
  await click(p,"Review change");await button(p,"Confirm change").waitFor();
  await p.evaluate(changed=>{
    fx.hook=d=>{
      if(d.action==="catalog"){
        if(changed)fx.app.view_stamp="renewed";
        return new Promise((resolve,reject)=>{
          if(!fx.refused)fx.refused=()=>reject(Object.assign(Error("Unavailable"),{status:503}));
          else fx.recheck=()=>resolve({items:[fx.app]});
        });
      }
    };
    fx.access=fx.panel.refresh("external");
  },changed);
  await p.waitForFunction(()=>!!fx.refused);
  if(timing==="failed"){
    await p.evaluate(()=>{fx.refused();return fx.access;});
    await button(p,"Browse apps").waitFor();
  }
  await p.evaluate(()=>{
    fx.seen=false;
    new MutationObserver(()=>{if(document.querySelector(".ap-target,.ap-review"))fx.seen=true;})
      .observe(document.querySelector(".ap-panel"),{childList:true,subtree:true});
  });
  await click(p,"Back");
  await p.waitForFunction(()=>!!fx.recheck||fx.seen);
  assert.ok(!await p.evaluate(()=>fx.seen));
  if(timing==="pending")await p.evaluate(()=>{fx.refused();return fx.access;});
  await p.evaluate(()=>fx.recheck());
  if(changed){
    await text(p,"Private receipt").waitFor();
    assert.equal(await p.evaluate(()=>fx.seen),false);
    assert.doesNotMatch(await p.innerText(".ap-panel"),/Studio B|Hold until Friday/);
  }else{
    await button(p,"Review change").waitFor();
    assert.equal(await p.getByLabel("Notes",{exact:true}).inputValue(),"Hold until Friday");
  }
  assert.deepEqual((await calls(p,"call")).map(d=>d.tool),["availability"]);
});

for(const same of [false,true])test("An earlier refusal belongs to its own form · "+(same?"original":"different")+" selection",async t=>{
  const p=await records(t);
  await click(p,"Reserve · Studio B · Morning");await click(p,"Review change");
  await p.evaluate(()=>{
    const previous=fx.hook;
    fx.hook=d=>d.action==="call"&&d.tool==="reserve"&&!fx.deny?
      new Promise((_,reject)=>fx.deny=()=>reject(Object.assign(Error("That room is full."),{status:409}))):previous(d);
  });
  await click(p,"Confirm change");await p.waitForFunction(()=>!!fx.deny);
  if(same)await click(p,"Back");
  else{
    await p.evaluate(()=>{fx.app.view_stamp="updated";return fx.panel.refresh("inventory");});
    await text(p,"Submitting…").waitFor();await click(p,"Back");
    await click(p,"Open fresh view");await click(p,"View privately");await click(p,"Reserve · Studio A · Morning");
  }
  const review=button(p,"Review change");await review.waitFor();
  assert.ok(await review.isDisabled());
  await p.evaluate(()=>fx.deny());
  await p.getByText(same?/That room is full/:/earlier request was declined/).waitFor();
  assert.ok(await review.isEnabled());
  if(!same)assert.doesNotMatch(await p.innerText(".ap-panel"),/That room is full|Studio B/);
  assert.equal((await calls(p,"call")).filter(d=>d.tool==="reserve").length,1);
  await click(p,"Review change");await button(p,"Confirm change").waitFor();
  assert.match(await p.innerText(".ap-panel"),same?/Studio B/:/Studio A/);
});

for(const changed of [false,true])for(const shortcut of [false,true])
test((shortcut?"Next page":"A late form description")+" waits for "+(changed?"renewed":"unchanged")+" access",async t=>{
  const p=await records(t,320,568);
  if(!shortcut){
    await click(p,"Reserve · Studio B · Morning");await p.getByLabel("Notes",{exact:true}).fill("Hold until Friday");
    await click(p,"Review change");await button(p,"Confirm change").waitFor();
  }
  await p.evaluate(()=>{
    fx.hook=d=>{
      if(d.action==="describe")return new Promise(resolve=>fx.schema=()=>resolve({item:fx.tools.find(o=>o.name===d.tool)}));
      if(d.action==="catalog")return new Promise(resolve=>fx.confirm=()=>resolve({items:[fx.app]}));
    };
  });
  await click(p,shortcut?"Next page · More studios":"Back");await p.waitForFunction(()=>!!fx.schema);
  await p.evaluate(async changed=>{
    if(changed)fx.app.view_stamp="new";
    fx.seen=false;
    new MutationObserver(()=>{
      if(document.querySelector(".ap-target,.ap-review,.ap-form [name]"))fx.seen=true;
    }).observe(document.querySelector(".ap-panel"),{childList:true,subtree:true});
    fx.waiting=fx.panel.refresh("pending");
    fx.schema();
    await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve())));
  },changed);
  assert.equal(await p.evaluate(()=>fx.seen),false);
  assert.equal((await calls(p,"call")).length,1);
  await p.evaluate(()=>{fx.confirm();return fx.waiting;});
  if(changed){
    await text(p,"Private receipt").waitFor();
    assert.equal(await p.evaluate(()=>fx.seen),false);
    assert.doesNotMatch(await p.innerText(".ap-panel"),/Studio B|Hold until Friday/);
  }else if(shortcut){
    await text(p,"Private detail").waitFor();
  }else{
    await button(p,"Review change").waitFor();
    assert.equal(await p.getByLabel("Notes",{exact:true}).inputValue(),"Hold until Friday");
  }
  assert.deepEqual((await calls(p,"call")).map(d=>d.arguments),shortcut&&!changed?[{},{cursor:2}]:[{}]);
  assert.equal((await calls(p,"catalog")).length,1);
});

for(const path of ["reopen","switch","replace"])test("A pending check stays in the original app view · "+path,async t=>{
  const p=await records(t,390,690);
  await p.evaluate(()=>{
    fx.hook=d=>{
      if(d.action==="catalog"&&d.query===fx.app.id&&!fx.release)
        return new Promise((_,reject)=>fx.release=()=>reject(Object.assign(Error("Closed view"),{status:403})));
      if(d.action==="tools")return {items:[fx.read]};
      if(d.action==="describe"&&!fx.schema)
        return new Promise(resolve=>fx.schema=()=>resolve({item:fx.read}));
    };
  });
  await click(p,"Next page · More studios");await p.waitForFunction(()=>!!fx.schema);
  await p.evaluate(()=>{fx.old=fx.panel.refresh("old");fx.schema();});
  if(path!=="replace")await click(p,"Close Apps");
  await p.evaluate(same=>{
    const item=structuredClone(fx.app);
    if(!same)Object.assign(item,{id:"studio.lockers",name:"Lockers"});
    fx.panel.open(item);
  },path==="reopen");
  const query=p.getByLabel("Cursor",{exact:true});
  await query.fill("25");await query.focus();
  await p.evaluate(()=>{fx.release();return fx.old;});
  assert.equal(await query.inputValue(),"25");
  assert.ok(await query.evaluate(el=>el===document.activeElement));
  assert.doesNotMatch(await p.innerText(".ap-panel"),/Closed view/);
  assert.deepEqual((await calls(p,"call")).map(d=>d.arguments),[{}]);
  assert.equal((await calls(p,"catalog")).length,1);
});

test("The application cannot silently switch from a private read to a change",async t=>{
  const p=await records(t);
  await p.evaluate(()=>fx.read.effect="change");
  await click(p,"Next page · More studios");
  await p.getByText(/This operation changed/).waitFor();
  assert.equal((await calls(p,"call")).length,1);
});

for(const [width,guest] of [[320,false],[1180,true]])
test("Local shared updates · exact Unicode suffix at "+width,async t=>{
  const p=await mount(t,width,660,guest),prefix=String.fromCodePoint(0x20000).repeat(80);
  await p.evaluate(prefix=>{
    fx.hook=d=>{
      if(d.action==="updates")return {items:["X","Y"].map((letter,i)=>({
        event:i+1,summary:prefix+letter,name:"Planning",mode:"snapshot",author:"Finn",audience:"Studio"
      })),more:false};
    };
    fx.panel.open();
  },prefix);
  await click(p,"Updates");
  const filter=p.getByLabel("Filter shared updates");
  await text(p,prefix+"Y").waitFor();
  const before=await p.evaluate(()=>fx.calls);
  for(const letter of ["X","Y","Z"]){
    await filter.focus();await filter.selectText();await p.keyboard.insertText(prefix+letter);
    assert.equal(await filter.inputValue(),prefix+letter);
    for(const suffix of ["X","Y"])assert.equal(await text(p,prefix+suffix).isVisible(),suffix===letter);
  }
  await text(p,"No matching updates on this page.").waitFor();
  await filter.fill("");await text(p,prefix+"X").waitFor();await text(p,prefix+"Y").waitFor();
  assert.deepEqual(await p.evaluate(()=>fx.calls),before);
});

test("Typing during an updates read filters that page while private changes are still pending",async t=>{
  const p=await mount(t,390,660);
  await p.evaluate(()=>{
    fx.app.subscribed=true;
    const card=(event,summary)=>({event,summary,name:"Planning",mode:"snapshot",author:"Finn",audience:"Studio"});
    fx.hook=d=>{
      if(d.action==="changes")return new Promise(r=>fx.finish=()=>r({items:[
        {app:fx.app.id,name:fx.app.name,revision:fx.app.revision,stamp:fx.stamp}]}));
      if(d.action==="updates")return new Promise(r=>fx.page=()=>r(d.after?
        {items:[card(3,"Warehouse repairs")],more:false}:
        {items:[card(1,"Prepare the estimate"),card(2,"Review the release")],following:true,more:true,after:2}));
    };
    fx.panel.open();
  });
  await click(p,"Updates");
  const filter=p.getByLabel("Filter shared updates");
  await filter.fill("release");
  await p.evaluate(()=>fx.page());
  await text(p,"Checking for changes…").waitFor();
  const hit=text(p,"Review the release");
  await hit.waitFor();await filter.press("ArrowDown");
  assert.ok(await hit.evaluate(el=>document.activeElement.contains(el)));
  await p.evaluate(()=>fx.finish());
  const notice=p.locator(".ap-notices .ap-row");
  await notice.waitFor();assert.ok(await hit.isVisible());
  assert.equal(await text(p,"Prepare the estimate").isVisible(),false);
  await click(p,"Show more");await filter.fill("repair");
  await p.evaluate(()=>fx.page());await text(p,"Warehouse repairs").waitFor();
  assert.equal(await hit.isVisible(),false);
  assert.ok(await notice.isVisible());
  await filter.fill("");
  assert.equal(await p.locator(".ap-list .ap-row:visible").count(),3);
  assert.deepEqual(await calls(p,"updates"),[{action:"updates",after:0},{action:"updates",after:2}]);
  assert.deepEqual(await calls(p,"changes"),[{action:"changes"}]);
  assert.deepEqual(await calls(p,"acknowledge"),[]);
  await check(p,"updates-early");
});

test("A filter edit keeps a failed update page recoverable",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{
    fx.hook=d=>{if(d.action==="updates")throw Object.assign(Error(),{status:503});};
    fx.panel.open();
  });
  await click(p,"Updates");await button(p,"Try again").waitFor();
  const filter=p.getByLabel("Filter shared updates");
  await filter.fill("trial");
  await p.evaluate(()=>{fx.hook=undefined;});
  await click(p,"Try again");
  await text(p,"No matching updates on this page.").waitFor();
  await filter.fill("");await text(p,"No shared updates yet.").waitFor();
  assert.equal((await calls(p,"updates")).length,2);
});

for(const width of [320,390]){
  test("Two taps cannot revoke worker inboxes and a refusal stays readable at "+width,async t=>{
    const p=await mount(t,width,568);
    const label="Turn off all worker inboxes";
    await p.evaluate(label=>{
      Object.assign(fx.app,{off_label:label,
        off_notice:"This ends every independent worker’s inbox approval. Future use needs new approval."});
      fx.hook=d=>{if(d.action==="preferences")throw Object.assign(Error(),{status:503});};
      fx.open();
    },label);
    await text(p,"Access & updates").click();
    const off=button(p,label);
    await off.scrollIntoViewIfNeeded();
    const {x,y,height,width:w}=await off.boundingBox();
    for(let i=0;i<2;i++)await p.touchscreen.tap(x+w*.85,y+height/2);
    assert.equal((await calls(p,"preferences")).length,0);
    if(await off.isVisible())await off.click();
    await click(p,"Confirm turn off");
    const status=p.locator(".ap-turnoff [role=status]");
    await status.waitFor();
    const error=await status.boundingBox();
    assert.ok(error.width>=200&&error.height<160,JSON.stringify(error));
    assert.ok(error.y+error.height<=568,JSON.stringify(error));
    for(const target of ["Confirm turn off","Keep on"]){
      const box=await button(p,target).boundingBox();
      assert.ok(box.y>=0&&box.y+box.height/2<568,JSON.stringify(box));
    }
    await check(p,"disable-refusal-"+width);
    await p.evaluate(()=>{fx.hook=null;});
    await click(p,"Confirm turn off");await button(p,"Enable app").waitFor();
    const copy=await p.innerText(".ap-box");
    assert.doesNotMatch(copy,/This ends every/);
    assert.match(copy,/fresh approval/);
    assert.deepEqual((await calls(p,"preferences")).map(d=>d.enabled),[false,false]);
    await click(p,"Enable app");await text(p,"Access & updates").waitFor();
    assert.equal((await calls(p,"call")).length,0);
  });
}

test("A vote refresh keeps the filter input and ignores a superseded private read",async t=>{
  const p=await mount(t,390,660);
  await p.evaluate(()=>{
    fx.pending=[];
    fx.hook=d=>{
      if(d.action==="changes")return new Promise(r=>fx.pending.push(r));
      if(d.action==="updates")return {items:[{event:3,summary:"East entrance",name:"Doors",
        mode:"snapshot",author:"Sam",audience:"Studio"}],following:true};
    };
    fx.panel.open();
  });
  await click(p,"Updates");
  const input=p.getByLabel("Filter shared updates");
  await input.fill("ea");
  await p.waitForFunction(()=>fx.pending.length===1);
  await p.evaluate(()=>{fx.original=document.activeElement;fx.panel.refresh();});
  await p.waitForFunction(()=>fx.pending.length===2);
  await p.keyboard.type("st");
  assert.equal(await input.inputValue(),"east");
  assert.ok(await input.evaluate(el=>el===fx.original&&el===document.activeElement&&el.selectionStart===4));
  await p.evaluate(()=>fx.pending[1]({items:[]}));
  await text(p,"You’re up to date.").waitFor();
  await p.evaluate(()=>fx.pending[0]({items:[{app:fx.app.id,name:"Old queue",stamp:"outdated"}]}));
  assert.equal(await p.locator(".ap-notices .ap-row").count(),0);
  assert.ok(await text(p,"East entrance").isVisible());
  assert.deepEqual(await calls(p,"acknowledge"),[]);
  assert.equal((await calls(p,"changes")).length,2);
});

test("A committed preference with a lost response recovers by reading once, with no poll",async t=>{
  const p=await mount(t,390,690);
  await p.evaluate(()=>{
    Object.assign(fx.app,{off_label:"Turn off all accounts",off_notice:"Every account needs new approval."});
    fx.lost="preferences";
    fx.open();
  });
  await text(p,"Access & updates").click();
  await click(p,"Turn off all accounts");await click(p,"Confirm turn off");
  await button(p,"Enable app").waitFor();
  assert.match(await p.innerText(".ap-identity"),/Off for you/);
  assert.equal(await button(p,"Keep on").count(),0);
  assert.equal((await calls(p,"catalog")).length,1);
  assert.deepEqual((await calls(p,"preferences")).map(d=>d.enabled),[false]);
  assert.deepEqual(await calls(p,"call"),[]);
});

test("A delayed settings poll keeps only a private view from that same revision",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{
    fx.tools=[fx.read];
    fx.hook=d=>{
      if(d.action!=="call")return;
      const receipt={app:d.app,revision:d.revision,request_id:d.request_id,native:true,present:false,
        tool:d.tool,version:d.version,state:"succeeded",effect:"read",summary:"Found"};
      fx.receipts.set(d.request_id,receipt);
      return {item:{...receipt,data:{item:"Current inventory"}},app_revision:"fresh"};
    };
    fx.open();
  });
  await click(p,"View privately");await text(p,"Current inventory").waitFor();
  await p.evaluate(()=>fx.panel.refresh("fresh"));
  assert.ok(await text(p,"Current inventory").isVisible());
  assert.equal((await calls(p,"receipt")).length,0);
  await p.evaluate(()=>fx.panel.refresh("disabled"));
  await text(p,"Private receipt").waitFor();
  assert.equal(await text(p,"Current inventory").count(),0);
  assert.equal((await calls(p,"call")).length,1);
});

for(const lost of [false,true])test("The read after a pin survives its late "+(lost?"failure":"confirmation"),async t=>{
  const p=await mount(t,320,432);
  await p.evaluate(lost=>{
    fx.app.view_stamp="same";
    fx.hook=d=>{
      if(d.action!=="preferences")return;
      fx.app.pinned=true;
      const item=structuredClone(fx.app);
      return new Promise((resolve,reject)=>fx.release=()=>lost?reject(Error()):resolve({item}));
    };
    fx.open();
  },lost);
  await click(p,"Pin app");await p.waitForFunction(()=>!!fx.release);
  assert.ok(await p.locator(".ap-heading").evaluate(h=>h.clientWidth>=65));
  await text(p,"Check availability").click();await click(p,"View privately");
  await text(p,"Private detail").waitFor();
  await p.evaluate(()=>fx.release());await button(p,"Unpin app").waitFor();
  assert.ok(await text(p,"Private detail").isVisible());
  await p.evaluate(()=>{fx.app.pinned=false;return fx.panel.refresh("unpin");});
  await button(p,"Pin app").waitFor();
  assert.ok(await text(p,"Private detail").isVisible());
  assert.equal((await calls(p,"receipt")).length,0);
  await p.evaluate(()=>{fx.app.view_stamp="new grant";return fx.panel.refresh("reactivation");});
  await text(p,"Private receipt").waitFor();
  assert.equal(await text(p,"Private detail").count(),0);
  assert.equal((await calls(p,"call")).length,1);
  assert.equal((await calls(p,"preferences")).length,1);
});

test("A failed turn-off remains visible after a delayed Follow confirmation",async t=>{
  const p=await mount(t,320,432);
  await p.evaluate(()=>{
    Object.assign(fx.app,{off_label:"Turn off all accounts",off_notice:"This ends access for everyone."});
    fx.hook=d=>{
      if(d.action!=="preferences")return;
      if(!d.subscribed)throw Error("Not sent");
      fx.app.subscribed=true;
      return new Promise(resolve=>fx.release=()=>resolve({item:fx.app}));
    };
    fx.open();
  });
  await text(p,"Access & updates").click();await click(p,"Follow updates");
  await p.waitForFunction(()=>!!fx.release);
  await click(p,"Turn off all accounts");await click(p,"Confirm turn off");
  const error=p.getByText(/Couldn’t load/);
  await error.waitFor();await p.evaluate(()=>fx.release());
  await text(p,"Following new changes privately.").waitFor();
  await p.evaluate(()=>fx.panel.refresh("follow"));
  await button(p,"Unfollow updates").waitFor();
  assert.ok(await error.evaluate(el=>{
    const r=el.getBoundingClientRect(),box=el.closest(".ap-scroll").getBoundingClientRect();
    return r.top>=box.top&&r.bottom<=box.bottom+1;
  }));
  assert.equal((await calls(p,"preferences")).length,2);
  assert.ok(await button(p,"Confirm turn off").isEnabled());
});

for(const order of ["pin","renewal","older first","newer first","renewal last"])
test("A private answer waits for the current access check · "+order,async t=>{
  const p=await mount(t);
  const revoke=order.startsWith("renewal"),overlap=order.includes(" ");
  await p.evaluate(()=>{
    fx.app.view_stamp="original";
    fx.tools=[fx.read];
    fx.waiting=[];
    fx.hook=d=>{
      if(d.action==="call"){
        const r={app:d.app,revision:d.revision,request_id:d.request_id,native:true,present:false,
          tool:d.tool,version:d.version,state:"succeeded",effect:"read",summary:"Found"};
        fx.receipts.set(d.request_id,r);
        return new Promise(resolve=>fx.complete=()=>resolve({
          item:{...r,data:{name:"Private inventory"}},view_stamp:"original"}));
      }
      if(d.action==="catalog"){
        const item=structuredClone(fx.app);
        return new Promise(resolve=>fx.waiting.push(()=>resolve({items:[item]})));
      }
    };
    fx.open();
  });
  await click(p,"View privately");await p.waitForFunction(()=>!!fx.complete);
  await p.evaluate(revoke=>{
    fx.app.pinned=true;
    if(revoke)fx.app.view_stamp="new grant";
    fx.checking=fx.panel.refresh("changed");
    fx.complete();
  },revoke&&!overlap);
  await p.waitForFunction(()=>fx.waiting.length===1);
  assert.equal(await text(p,"Private inventory").count(),0);
  if(overlap){
    await p.evaluate(revoke=>{
      fx.app.subscribed=true;
      if(revoke)fx.app.view_stamp="new grant";
      fx.newest=fx.panel.refresh("follow");
    },revoke);
    if(order!=="newer first"){
      await p.evaluate(()=>{fx.waiting[0]();return fx.checking;});
      assert.equal((await calls(p,"receipt")).length,0);
      assert.equal(await text(p,"Private inventory").count(),0);
    }
    await p.evaluate(()=>{fx.waiting[1]();return fx.newest;});
  }else await p.evaluate(()=>{fx.waiting[0]();return fx.checking;});
  await button(p,"Unpin app").waitFor();
  if(revoke){
    await button(p,"View privately").waitFor();
    assert.equal(await text(p,"Private inventory").count(),0);
  }else await text(p,"Private inventory").waitFor();
  assert.equal((await calls(p,"call")).length,1);
  assert.equal((await calls(p,"catalog")).length,overlap?2:1);
  assert.equal((await calls(p,"receipt")).length,0);
});

test("A returning preference revision updates the pin without replaying a private request",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{
    Object.assign(fx.app,{pinned:true,view_stamp:"stable"});
    fx.tools=[fx.read];
    fx.hook=d=>d.action==="call"?{item:{state:"succeeded",native:true,effect:"read",
      data:{name:"Current inventory"}},app_revision:"pinned",view_stamp:"stable"}:null;
    fx.open();
  });
  await click(p,"View privately");await text(p,"Current inventory").waitFor();
  for(const pinned of [false,true]){
    await p.evaluate(value=>{fx.app.pinned=value;return fx.panel.refresh(value?"pinned":"off",true);},pinned);
    assert.equal(await p.locator(".ap-pin").getAttribute("data-panel-control"),pinned?"unpin":"pin");
    assert.ok(await text(p,"Current inventory").isVisible());
  }
  assert.equal((await calls(p,"catalog")).length,2);
  assert.equal((await calls(p,"call")).length,1);
  assert.equal((await calls(p,"receipt")).length,0);
});

for(const lost of [false,true])test("Receipts reflect a late "+(lost?"Follow with no response":"Pin")+" on Back",async t=>{
  const p=await mount(t,320,432);
  await p.evaluate(lost=>{
    fx.hook=d=>{
      if(d.action!=="preferences")return;
      fx.app[lost?"subscribed":"pinned"]=true;
      return new Promise((resolve,reject)=>fx.release=()=>lost?reject(Error()):resolve({item:fx.app}));
    };
    fx.open();
  },lost);
  if(lost)await text(p,"Access & updates").click();
  await click(p,lost?"Follow updates":"Pin app");await p.waitForFunction(()=>!!fx.release);
  await click(p,"My receipts");
  const search=p.getByLabel("Search my receipts");
  await search.fill("delivery");
  await search.evaluate(el=>{window.original=el;el.setSelectionRange(2,5);fx.release();});
  await p.waitForFunction(()=>fx.calls.some(d=>d.action==="catalog"&&d.query));
  await p.evaluate(()=>fx.panel.refresh("latest"));
  assert.ok(await search.evaluate(el=>el===original&&el===document.activeElement&&el.selectionStart===2&&el.selectionEnd===5));
  if(!lost)await button(p,"Unpin app").waitFor();
  await click(p,"Back");
  if(lost)await text(p,"Access & updates").click();
  await button(p,lost?"Unfollow updates":"Unpin app").waitFor();
  assert.equal((await calls(p,"preferences")).length,1);
});

test("A failed pin readback retires the pending status",async t=>{
  const p=await mount(t,320,432);
  await p.evaluate(()=>{
    fx.open();
    fx.hook=d=>{if(["preferences","catalog"].includes(d.action))throw Error("Offline");};
  });
  await click(p,"Pin app");await button(p,"Browse apps").waitFor();
  assert.equal(await p.locator(".ap-top [role=status]").count(),0);
  assert.equal((await calls(p,"preferences")).length,1);
});

for(const second of ["poll","Follow"])for(const newest of [false,true])
test("Lost Pin and "+second+" settle together when the "+(newest?"last":"first")+" read returns first",async t=>{
  const p=await mount(t,320,432);
  await p.evaluate(()=>{
    fx.waiting=[];
    fx.hook=d=>{
      if(d.action==="preferences"){
        fx.app[d.pinned?"pinned":"subscribed"]=true;
        throw Error("Lost reply");
      }
      if(d.action==="catalog"){
        const item=structuredClone(fx.app);
        return new Promise(resolve=>fx.waiting.push(()=>resolve({items:[item]})));
      }
    };
    fx.open();
  });
  if(second==="Follow")await text(p,"Access & updates").click();
  await click(p,"Pin app");await p.waitForFunction(()=>fx.waiting.length===1);
  if(second==="Follow")await click(p,"Follow updates");
  else await p.evaluate(()=>{fx.panel.refresh("poll");});
  await p.waitForFunction(()=>fx.waiting.length===2);
  await p.evaluate(index=>fx.waiting[index](),Number(newest));
  if(!newest){
    assert.ok(await p.locator(".ap-pin").isDisabled());
    assert.ok(await p.locator(".ap-top").getByText(/Checking the current setting/).isVisible());
    await p.evaluate(()=>fx.waiting[1]());
  }
  await button(p,"Unpin app").waitFor();
  assert.ok(await p.locator(".ap-pin").isEnabled());
  if(second==="Follow")assert.ok(await button(p,"Unfollow updates").isEnabled());
  if(newest)await p.evaluate(()=>fx.waiting[0]());
  assert.doesNotMatch(await p.innerText(".ap-panel"),/Checking the current setting|Couldn’t load/);
  assert.equal((await calls(p,"preferences")).length,second==="Follow"?2:1);
  assert.equal((await calls(p,"catalog")).length,2);
});

test("Back during a receipt lookup keeps the same app's pending preferences",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>fx.open());await click(p,"My receipts");
  await p.evaluate(()=>{
    fx.hook=d=>d.action==="catalog"?new Promise(resolve=>fx.release=()=>resolve({items:[fx.app]})):null;
    Object.assign(fx.app,{pinned:true,subscribed:true});
    fx.checking=fx.panel.refresh("other tab");
  });
  await click(p,"Back");await text(p,"Access & updates").click();
  await p.evaluate(()=>{fx.release();return fx.checking;});
  assert.equal(await p.locator(".ap-pin").getAttribute("data-panel-control"),"unpin");
  assert.equal(await p.locator(".ap-follow").innerText(),"Unfollow updates");
  assert.equal((await calls(p,"catalog")).length,1);
});

test("A newer change from another tab wins over the older pin response",async t=>{
  const p=await mount(t,320,432);
  await p.evaluate(()=>{
    fx.hook=d=>{
      if(d.action!=="preferences")return;
      fx.app.pinned=true;
      const item=structuredClone(fx.app);
      return new Promise(resolve=>fx.release=()=>resolve({item}));
    };
    fx.open();
  });
  await click(p,"Pin app");await p.waitForFunction(()=>!!fx.release);
  await p.evaluate(async()=>{
    await fx.panel.refresh("first tab");
    fx.app.pinned=false;
    await fx.panel.refresh("other tab");
    fx.release();
  });
  await p.getByText(/setting changed again/).waitFor();
  assert.equal(await button(p,"Pin app").getAttribute("data-panel-control"),"pin");
  assert.equal((await calls(p,"preferences")).length,1);
  assert.equal((await calls(p,"call")).length,0);
});

test("A committed Follow with a lost response shows the confirmed preference",async t=>{
  const p=await mount(t,320,432);
  await p.evaluate(()=>{fx.lost="preferences";fx.open();});
  await text(p,"Access & updates").click();
  const follow=button(p,"Follow updates");await follow.focus();await p.keyboard.press("Enter");
  const unfollow=button(p,"Unfollow updates");await unfollow.waitFor();
  const receipt=p.locator(".ap-settings [role=status]");await receipt.waitFor();
  assert.equal(await receipt.count(),1);
  assert.equal(await receipt.textContent(),"Following new changes privately.");
  assert.ok(await receipt.isVisible());
  assert.ok(await unfollow.isEnabled()&&await unfollow.evaluate(el=>el===document.activeElement));
  assert.deepEqual(await calls(p,"preferences"),[{action:"preferences",app:"studio.example",revision:"v1",subscribed:true}]);
  assert.deepEqual(await calls(p,"catalog"),[{action:"catalog",query:"studio.example"}]);
});

test("A late pin response cannot leave an inbox enabled after a lost disable response",async t=>{
  const p=await mount(t,390,690);
  await p.evaluate(()=>{
    Object.assign(fx.app,{off_label:"Turn off all accounts",off_notice:"Every account needs new approval."});
    fx.hook=d=>{
      if(d.action==="preferences"&&d.pinned){
        const item={...fx.app,pinned:true};
        return new Promise(r=>fx.pin=()=>r({item}));
      }
      if(d.action==="preferences"&&d.enabled===false){
        fx.app.enabled=false;
        throw Error("Connection lost");
      }
      if(d.action==="catalog"&&d.query&&!fx.check)
        return new Promise(r=>fx.check=()=>r({items:[fx.app],pins:[]}));
    };
    fx.open();
  });
  await text(p,"Access & updates").click();await click(p,"Pin app");
  await click(p,"Turn off all accounts");await click(p,"Confirm turn off");
  const status=text(p,"Checking the current setting…");
  await status.waitFor();
  assert.ok(await status.evaluate(el=>el.getBoundingClientRect().bottom<=innerHeight));
  await p.evaluate(()=>fx.pin());await button(p,"Unpin app").waitFor();
  await p.evaluate(()=>fx.check());await button(p,"Enable app").waitFor();
  assert.match(await p.innerText(".ap-identity"),/Off for you/);
  assert.equal(await button(p,"Keep on").count(),0);
  assert.equal((await calls(p,"preferences")).length,2);
});

for(const [width,height] of [[320,340],[1180,340]])for(const kind of ["first retry","more"])for(const mode of ["failure then recovery","newer focus"])test("Pass28 Updates keyboard "+kind+" "+mode+" at "+width,async t=>{
 const p=await mount(t,width,height);await p.evaluate(kind=>{
   fx.phase=kind==="first retry"?"initial failure":"initial";
   const card=(event,summary)=>({event,summary,name:"Planning",mode:"snapshot",author:"Finn",audience:"Studio"});
   const first={items:[card(1,"Earlier release"),card(2,"Unrelated notes")],following:false,more:true,after:2};
   const last={items:[card(3,"Current release"),card(4,"Unrelated update")],following:false,more:false};
   fx.hook=d=>{
     if(d.action!=="updates")return;
     if(fx.phase==="initial failure")throw Object.assign(Error("Synthetic unavailable"),{status:503});
     if(fx.phase==="pending")return new Promise((resolve,reject)=>{fx.finish=success=>success?resolve(last):reject(Object.assign(Error("Synthetic unavailable"),{status:503}));});
     if(fx.phase==="recovered")return last;
     return first;
   };
   fx.panel.open();
 },kind);
 await click(p,"Updates");
 const filter=p.getByLabel("Filter shared updates"),retry=button(p,"Try again"),more=button(p,"Show more"),control=kind==="first retry"?retry:more;
 await control.waitFor();await filter.fill("release");await control.evaluate(el=>{el.scrollIntoView({block:"nearest",behavior:"instant"});el.focus({preventScroll:true});});
 const geometry=target=>target.evaluate(el=>{const r=el.getBoundingClientRect(),pane=el.closest(".ap-scroll")?.getBoundingClientRect();return {focus:el===document.activeElement,active:document.activeElement.id||document.activeElement.className||document.activeElement.tagName,top:r.top,bottom:r.bottom,h:innerHeight,within:!pane||r.top>=pane.top-.5&&r.bottom<=pane.bottom+.5,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
 const before=await geometry(control);assert.ok(before.focus&&before.hit&&before.within,JSON.stringify(before));
 await p.evaluate(()=>fx.phase="pending");await p.keyboard.press("Enter");await p.waitForFunction(()=>typeof fx.finish==="function");
 const status=p.locator(".ap-content > [role=status]").filter({hasText:/Loading|Still loading/});await status.waitFor();const pending=await geometry(status);
 if(mode==="newer focus"){await filter.focus();await p.keyboard.type(" current");}
 await p.evaluate(success=>{fx.phase="recovered";fx.finish(success);},mode==="newer focus");
 if(mode==="newer focus")await p.getByText("No matching updates on this page.",{exact:true}).waitFor();else await retry.waitFor();
 const failed=await geometry(mode==="newer focus"?filter:retry);console.log("UPDATES_KEYBOARD",JSON.stringify({width,kind,mode,before,pending,failed}));
 assert.ok(pending.focus&&pending.hit&&pending.within,JSON.stringify(pending));assert.ok(failed.focus&&failed.hit&&failed.within,JSON.stringify(failed));
 if(mode==="failure then recovery"){
   await p.keyboard.press("Enter");const target=p.locator(".ap-list .ap-row").filter({hasText:"Current release"});await target.waitFor();
   const recovered=await geometry(target);assert.ok(recovered.focus&&recovered.hit&&recovered.within,JSON.stringify(recovered));
   assert.equal(await filter.inputValue(),"release");assert.ok(await p.getByText("Unrelated update",{exact:true}).isHidden());
 }else assert.equal(await filter.inputValue(),"release current");
 assert.deepEqual((await calls(p,"updates")).map(d=>d.after??0),[0,kind==="more"?2:0,...(mode==="failure then recovery"?[kind==="more"?2:0]:[])]);
 assert.deepEqual(await calls(p,"call"),[]);assert.deepEqual(await calls(p,"changes"),[]);assert.deepEqual(await calls(p,"acknowledge"),[]);
});

for(const width of [320,1180])for(const mode of ["continuation","terminal","newer focus"])
test("Updates keyboard · filtered page "+mode+" at "+width,async t=>{
  const p=await mount(t,width,340);
  await p.evaluate(terminal=>{
    const card=(event,summary)=>({event,summary,name:"Planning",mode:"snapshot",author:"Finn",audience:"Studio"});
    fx.hook=d=>{
      if(d.action!=="updates")return;
      if(!d.after)return {items:[card(1,"Earlier release"),card(2,"Unrelated notes")],following:false,more:true,after:2};
      if(d.after===2)return new Promise(resolve=>fx.finish=()=>resolve({
        items:[card(3,"Warehouse inventory")],following:false,more:!terminal,after:3
      }));
      if(d.after===3)return {items:[card(4,"Current release")],following:false,more:false};
      throw Error("Unexpected page");
    };fx.panel.open();
  },mode==="terminal");
  await click(p,"Updates");
  const filter=p.getByLabel("Filter shared updates"),more=button(p,"Show more");
  await more.waitFor();await filter.fill("release");
  assert.deepEqual(await p.locator(".ap-list .ap-row:visible strong").allTextContents(),["Earlier release"]);
  await more.evaluate(el=>{el.scrollIntoView({block:"nearest",behavior:"instant"});el.focus({preventScroll:true});});
  const visible=target=>target.evaluate(el=>{
    const r=el.getBoundingClientRect(),pane=el.closest(".ap-scroll").getBoundingClientRect();
    return {focused:el===document.activeElement,active:document.activeElement.className||document.activeElement.tagName,
      within:r.top>=pane.top-.5&&r.bottom<=pane.bottom+.5,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
  });
  const assertFocus=async target=>{const state=await visible(target);assert.ok(state.focused&&state.within&&state.hit,JSON.stringify(state));};
  await assertFocus(more);await p.keyboard.press("Enter");
  await p.waitForFunction(()=>typeof fx.finish==="function");
  const parked=p.locator(".ap-content > [role=status]").filter({hasText:/Loading|Still loading/});
  await parked.waitFor();await assertFocus(parked);
  const refresh=button(p,"Refresh");
  if(mode==="newer focus")await refresh.focus();
  await p.evaluate(()=>fx.finish());
  await p.waitForFunction(()=>document.querySelector(".ap-list").children.length===3&&!document.querySelector(".ap-more").disabled);
  assert.ok(await text(p,"Warehouse inventory").isHidden());
  assert.deepEqual(await p.locator(".ap-list .ap-row:visible strong").allTextContents(),["Earlier release"]);
  assert.equal(await filter.inputValue(),"release");
  if(mode==="terminal"){
    assert.ok(await more.isHidden());await assertFocus(filter);
  }else if(mode==="newer focus"){
    assert.ok(await more.isVisible());await assertFocus(refresh);
  }else{
    assert.ok(await more.isVisible());await assertFocus(more);
    // No extra Tab or pointer move: the next real keyboard press reads
    // precisely the next raw page and reaches its first visible match.
    await p.keyboard.press("Enter");
    const row=p.locator(".ap-list .ap-row").filter({hasText:"Current release"});
    await row.waitFor();await assertFocus(row);assert.ok(await more.isHidden());
  }
  assert.deepEqual((await calls(p,"updates")).map(d=>d.after),[0,2,...(mode==="continuation"?[3]:[])]);
  assert.ok((await p.evaluate(()=>fx.calls)).every(d=>["catalog","updates"].includes(d.action)));
});

// An outward wheel at the end can keep moving for several frames after
// the results arrive, even if the first frame had perfect focus placement.
async function updateMotionGeometry(el,frames=0){
 const target=frames?el:null,pane=frames?el.closest(".ap-scroll"):el;
 const sample=()=>{
   const a=target||document.activeElement,r=a.getBoundingClientRect(),b=pane.getBoundingClientRect();
   const hit=a.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
   const oversized=r.height>b.bottom-b.top;
   const title=a.querySelector(".ap-copy strong");
   let titleFirstHit=false;
   if(oversized&&title){
     const range=new Range();range.selectNodeContents(title);
     const first=[...range.getClientRects()].find(g=>g.width>0&&g.height>0);
     if(first)titleFirstHit=first.top>=b.top&&first.bottom<=b.bottom&&first.left>=b.left&&first.right<=b.right&&
       title.contains(document.elementFromPoint(first.x+first.width/2,first.y+first.height/2));
   }
   const focused=a===document.activeElement;
   return {y:pane.scrollTop,max:pane.scrollHeight-pane.clientHeight,active:a.className,role:a.getAttribute("role"),text:a.textContent.slice(0,80),
     top:r.top,bottom:r.bottom,paneTop:b.top,paneBottom:b.bottom,hit,focused,oversized,titleFirstHit,
     visible:focused&&hit&&(oversized?titleFirstHit:r.top>=b.top&&r.bottom<=b.bottom)};
 };
 if(!frames)return sample();
 for(let i=0;i<frames;i++){
   await new Promise(requestAnimationFrame);
   const geometry=sample();
   if(!geometry.visible)return {frame:i,...geometry};
 }
 return null;
}
async function settledUpdateVisible(current){
 const bad=await current.evaluate(updateMotionGeometry,16);
 assert.equal(bad,null,JSON.stringify(bad));
}

for(const [width,height] of [[320,340],[1180,340]])for(const mode of ["clipped","wheel","native return keys","boundary wheel"])test("Pass28 Updates keyboard reader motion "+mode+" at "+width,async t=>{
 const p=await mount(t,width,height);await p.evaluate(()=>{
   const card=(event,summary)=>({event,summary,name:"Planning",mode:"snapshot",author:"Finn",audience:"Studio"});
   fx.phase="failure";
   fx.hook=d=>{if(d.action!=="updates")return;
     if(!d.after)return {items:Array.from({length:12},(_,i)=>card(i+1,"Earlier release "+i)),following:false,more:true,after:12};
     if(fx.phase==="failure")throw Object.assign(Error("Synthetic unavailable"),{status:503});
     return new Promise(resolve=>fx.finish=()=>resolve({items:[card(20,"Current exact release "+("review the documentation and progress ".repeat(5))),card(21,"Another release"),card(22,"Later release")],following:false,more:false}));
   };fx.panel.open();
 });
 await click(p,"Updates");
 await p.evaluate(()=>{const sheet=[...document.styleSheets].find(s=>s.href?.endsWith("/apps.css"));
   for(const [q,size] of [[".ap-row .ap-copy strong",30],[".ap-row .ap-copy small",24]])sheet.insertRule(q+"{font-size:"+size+"px!important}",sheet.cssRules.length);
 });
 await button(p,"Show more").press("Enter");const retry=button(p,"Try again");await retry.waitFor();
 const filter=p.getByLabel("Filter shared updates"),pane=p.locator(".ap-scroll");await filter.fill("release");await retry.focus();
 await retry.evaluate(el=>el.scrollIntoView({block:"end",behavior:"instant"}));await pane.evaluate(el=>el.scrollTop=el.scrollHeight);
 const geometry=()=>pane.evaluate(updateMotionGeometry);
 if(mode==="clipped")await pane.evaluate(el=>el.scrollTop=0);
 const before=await geometry();assert.ok(before.active.includes("ap-btn")&&(mode==="clipped"?before.top>=before.paneBottom:before.hit&&before.y>50),JSON.stringify(before));
 await p.evaluate(()=>fx.phase="pending");await p.keyboard.press("Enter");await p.waitForFunction(()=>typeof fx.finish==="function");
 const pending=await geometry();assert.equal(pending.role,"status");
 if(mode==="boundary wheel"||mode==="native return keys")assert.equal(pending.y,pending.max,JSON.stringify(pending));
 if(mode==="wheel"||mode==="boundary wheel"){
   const box=await pane.boundingBox();await p.mouse.move(box.x+box.width/2,box.y+box.height/2);await p.mouse.wheel(0,mode==="wheel"?-10000:10000);
   if(mode==="wheel")await p.waitForFunction(()=>document.querySelector(".ap-scroll").scrollTop===0);
 }else if(mode==="native return keys"){
   // Unmodified Home/End use the native reader on both platforms. The
   // endpoint can become visible before the smooth gesture finishes.
   const settle=async()=>assert.ok(await pane.evaluate(async el=>{
     let last=el.scrollTop,stable=0;
     for(let i=0;i<90&&stable<4;i++){await new Promise(requestAnimationFrame);const y=el.scrollTop;stable=y===last?stable+1:0;last=y;}
     return stable===4;
   }),"Native vertical scroll settles");
   await p.keyboard.press("Home");await p.waitForFunction(()=>document.querySelector(".ap-scroll").scrollTop===0);await settle();
   await p.keyboard.press("End");await p.waitForFunction(()=>{const el=document.querySelector(".ap-scroll");return Math.abs(el.scrollTop-el.scrollHeight+el.clientHeight)<=1.5;});await settle();
 }
 await p.waitForTimeout(150);const chosen=await geometry();
 if(mode==="clipped"||mode==="wheel")assert.equal(chosen.y,0);else assert.equal(chosen.y,pending.y,JSON.stringify({pending,chosen}));
 await pane.evaluate(el=>{window.updateFocusScroll={reveals:[],writes:[],restores:[]};const native=Element.prototype.scrollIntoView;Element.prototype.scrollIntoView=function(...args){if(el.contains(this)&&this.matches(".ap-row,.ap-btn,.ap-search input"))updateFocusScroll.reveals.push(this.className);return native.apply(this,args);};const position=Object.getOwnPropertyDescriptor(Element.prototype,"scrollTop");Object.defineProperty(el,"scrollTop",{configurable:true,get(){return position.get.call(this);},set(value){const before=position.get.call(this);updateFocusScroll.writes.push(value);const result=position.set.call(this,value);updateFocusScroll.restores.push({before,value,after:position.get.call(this),max:this.scrollHeight-this.clientHeight});return result;}});});
 await p.evaluate(()=>fx.finish());const current=p.locator(".ap-list .ap-row").filter({hasText:"Current exact release"});await current.waitFor();
 const after=await geometry(),motion=await p.evaluate(()=>updateFocusScroll);console.log("UPDATES_MOTION",JSON.stringify({width,mode,before,pending,chosen,after,motion}));
 assert.ok(await current.evaluate(el=>el===document.activeElement));
 if(mode==="boundary wheel"){
   assert.ok(after.visible,JSON.stringify(after));
   assert.equal(motion.reveals.length,1);
   await settledUpdateVisible(current);
 }else{
   assert.equal(after.y,Math.min(chosen.y,after.max),JSON.stringify({chosen,after}));
   assert.deepEqual(motion.reveals,[]);
   if(mode==="native return keys"){
     // Native focus or content replacement may itself shift the viewport.
     // Permit only a real correction to the reader’s chosen clamped offset.
     const target=Math.min(chosen.y,after.max);
     assert.ok(motion.writes.length<=1,JSON.stringify(motion));
     assert.equal(motion.restores.length,motion.writes.length);
     for(const restore of motion.restores){
       assert.notEqual(restore.before,target);assert.equal(restore.value,target);
       assert.equal(restore.after,target);assert.equal(restore.max,after.max);
     }
     if(motion.writes.length)assert.deepEqual(motion.writes,[target]);
   }else assert.deepEqual(motion.writes,[]);
 }
 assert.equal(await filter.inputValue(),"release");
 assert.deepEqual((await calls(p,"updates")).map(d=>d.after??0),[0,12,12]);assert.deepEqual(await calls(p,"changes"),[]);assert.deepEqual(await calls(p,"call"),[]);assert.deepEqual(await calls(p,"acknowledge"),[]);
});


for(const [width,height,nextWidth,nextHeight,mode="stationary",offset=0] of [[1180,340,1180,500],
 [1180,340,1180,500,"stationary",32],[1152,352,1152,520,"stationary",44],
 [1096,361,640,318,"stationary",29],
 ...["raw before","wheel after","newer focus"].map(mode=>[1180,340,1180,500,mode,32]),
 ...[320,1180].flatMap(width=>["stationary","resize return","wheel before","wheel after","boundary after","raw before","raw after","raw after return","wheel after return","newer focus"].map(mode=>[width,340,568,300,mode]))])
test("Pass28 Updates keyboard rotation "+mode+(offset?" from above the end":"")+" at "+width+"x"+height+"→"+nextWidth+"x"+nextHeight,async t=>{
 const p=await mount(t,width,height);await p.evaluate(()=>{
   const card=(event,summary)=>({event,summary,name:"Planning",mode:"snapshot",author:"Finn",audience:"Studio"});
   fx.phase="failure";
   fx.hook=d=>{if(d.action!=="updates")return;
     if(!d.after)return {items:Array.from({length:12},(_,i)=>card(i+1,"Earlier release "+i)),following:false,more:true,after:12};
     if(fx.phase==="failure")throw Object.assign(Error("Synthetic unavailable"),{status:503});
     return new Promise(resolve=>fx.finish=()=>resolve({items:[card(20,"Current exact release "+("review the documentation and progress ".repeat(5))),card(21,"Another release"),card(22,"Later release")],following:false,more:false}));
   };fx.panel.open();
 });
 await click(p,"Updates");
 await p.evaluate(()=>{const sheet=[...document.styleSheets].find(s=>s.href?.endsWith("/apps.css"));
   for(const [q,size] of [[".ap-row .ap-copy strong",30],[".ap-row .ap-copy small",24]])sheet.insertRule(q+"{font-size:"+size+"px!important}",sheet.cssRules.length);
 });
 await button(p,"Show more").press("Enter");const retry=button(p,"Try again");await retry.waitFor();
 const filter=p.getByLabel("Filter shared updates"),pane=p.locator(".ap-scroll");await filter.fill("release");await retry.focus();
 await retry.evaluate(el=>el.scrollIntoView({block:"end",behavior:"instant"}));await pane.evaluate(el=>el.scrollTop=el.scrollHeight);
 const geometry=()=>pane.evaluate(updateMotionGeometry);
 if(offset){
   const box=await pane.boundingBox();
   await p.mouse.move(box.x+box.width/2,box.y+box.height/2);
   await p.mouse.wheel(0,-offset);
   await p.waitForFunction(()=>{const el=document.querySelector(".ap-scroll");return el.scrollTop<el.scrollHeight-el.clientHeight-5;});
   await settledUpdateVisible(retry);
 }
 const before=await geometry();assert.ok(before.active.includes("ap-btn")&&before.hit&&before.top>=before.paneTop&&before.bottom<=before.paneBottom,JSON.stringify(before));
 await p.evaluate(()=>fx.phase="pending");await p.keyboard.press("Enter");await p.waitForFunction(()=>typeof fx.finish==="function");
 const pending=await geometry();assert.equal(pending.role,"status");
 const wheel=async(delta,move)=>{const from=await geometry(),box=await pane.boundingBox();await p.mouse.move(box.x+box.width/2,box.y+box.height/2);
   await p.mouse.wheel(0,delta);if(move)await p.waitForFunction(y=>document.querySelector(".ap-scroll").scrollTop<y,from.y);await p.waitForTimeout(150);};
 if(mode==="wheel before")await wheel(-120,true);
 if(mode==="raw before"){await pane.evaluate(el=>el.scrollTop-=120);await p.waitForTimeout(150);assert.ok((await geometry()).y<pending.y);}
 await p.setViewportSize({width:nextWidth,height:nextHeight});await p.waitForTimeout(150);
 const rotated=await geometry();assert.equal(rotated.role,"status");
 if(mode==="wheel after")await wheel(-120,true);
 if(mode==="boundary after"){assert.equal(rotated.y,rotated.max);await wheel(10000,false);assert.equal((await geometry()).y,rotated.y);}
 if(mode==="raw after")await pane.evaluate(el=>el.scrollTop-=120);
 if(["resize return","raw after return","wheel after return"].includes(mode)){
   await p.setViewportSize({width,height});await p.waitForTimeout(150);
   if(mode==="raw after return"){
     const returned=await geometry();await pane.evaluate(el=>el.scrollTop-=120);
     await p.waitForTimeout(150);assert.ok((await geometry()).y<returned.y);
   }
   if(mode==="wheel after return")await wheel(-120,true);
 }
 if(mode==="newer focus"){await filter.focus();await p.keyboard.type(" current");}
 const chosen=await geometry();
 await pane.evaluate(el=>{window.updateRotationReveals=[];const native=Element.prototype.scrollIntoView;Element.prototype.scrollIntoView=function(...args){if(el.contains(this)&&this.matches(".ap-row,.ap-btn,.ap-search input"))updateRotationReveals.push(this.className);return native.apply(this,args);};});
 await p.evaluate(()=>fx.finish());const current=p.locator(".ap-list .ap-row").filter({hasText:"Current exact release"});
 if(mode==="newer focus")await p.getByText("No matching updates on this page.",{exact:true}).waitFor();else await current.waitFor();
 const after=await geometry(),reveals=await p.evaluate(()=>updateRotationReveals);console.log("UPDATES_RETRY_ROTATION",JSON.stringify({width,nextWidth,mode,before,pending,rotated,chosen,after,reveals}));
 if(mode==="newer focus"){
   assert.ok(await filter.evaluate(el=>el===document.activeElement));assert.deepEqual(reveals,[]);
 }else{
   assert.ok(await current.evaluate(el=>el===document.activeElement));
   if(["stationary","resize return","boundary after"].includes(mode)){
     assert.ok(after.visible,JSON.stringify(after));
     if(offset||mode==="boundary after")await settledUpdateVisible(current);
   }else{
     assert.equal(after.y,Math.min(chosen.y,after.max),JSON.stringify({chosen,after}));assert.deepEqual(reveals,[]);
   }
 }
 assert.equal(await filter.inputValue(),mode==="newer focus"?"release current":"release");
 assert.deepEqual((await calls(p,"updates")).map(d=>d.after??0),[0,12,12]);assert.deepEqual(await calls(p,"changes"),[]);assert.deepEqual(await calls(p,"call"),[]);assert.deepEqual(await calls(p,"acknowledge"),[]);
});

test("The updates filter applies to each refreshed page before a retry",async t=>{
  const p=await mount(t,320,568);
  await p.evaluate(()=>{
    const card=(event,summary)=>({event,summary,name:"Doors",mode:"snapshot",author:"Sam",audience:"Studio"});
    fx.hook=d=>{
      if(d.action!=="updates")return;
      if(!d.after)return {items:[card(1,"East entrance")],more:true,after:1};
      if(fx.delay)return new Promise((_,reject)=>fx.fail=()=>reject(Error("Offline")));
      return {items:[card(2,"West entrance")],more:false};
    };
    fx.panel.open();
  });
  await click(p,"Updates");await click(p,"Show more");await text(p,"West entrance").waitFor();
  const input=p.getByLabel("Filter shared updates");
  await input.fill("west");
  await p.evaluate(()=>{fx.delay=true;fx.panel.refresh();});
  await p.waitForFunction(()=>fx.fail!==undefined);
  assert.equal(await text(p,"East entrance").isVisible(),false);
  await p.evaluate(()=>{fx.delay=false;fx.fail();});
  await button(p,"Try again").waitFor();
  assert.equal(await text(p,"East entrance").isVisible(),false);
  await click(p,"Try again");await text(p,"West entrance").waitFor();
  assert.equal(await input.inputValue(),"west");
  assert.equal(await text(p,"East entrance").isVisible(),false);
});

async function publications(t,width,duplicate=false){
  const p=await mount(t,width,width===320?568:844);
  await p.evaluate(duplicate=>{
    if(innerWidth>=880)document.querySelector(".apps-host").style.width="880px";
    const {app,read}=fx;
    read.inputSchema.properties.ref={type:"string"};
    const key="article:"+"c".repeat(32);
    fx.items=["Care of the lenses",duplicate?"Care of the lenses":"Calibrating the scale"].map((title,i)=>({
      key:key+i,kind:"guide",title,summary:"Use the correct procedure before the next inspection.",
      byline:"Equipment room",scope:"Reviewers only",timestamp:1900000000,
      source:"https://manual.example.invalid/"+"long".repeat(26)+i,status:i?"contested":"reference",copies:0
    }));
    fx.hook=d=>{
      if(d.action!=="call"||d.tool!==read.name||d.arguments.ref)return;
      const record={app:app.id,revision:app.revision,request_id:d.request_id,native:true,present:false,
        effect:read.effect,version:read.version,tool:d.tool,updated:1800000000,state:"succeeded"};
      const actions=fx.items.map(({key,title},i)=>({tool:{name:read.name,title:read.title,version:read.version,
        effect:read.effect,fresh:false},label:"Read article",target:title+" · "+key,arguments:{ref:key},row:i,group:"items"}));
      return {item:{...record,data:{items:fx.items},summary:"Two inspection guides",actions,timestamps:["timestamp"]}};
    };
    fx.open();
  },duplicate);
  await text(p,"Check availability").click();await click(p,"View privately");
  await p.locator(".ap-records").waitFor();
  return p;
}

for(const width of [320,390,880,1320])test("Titled results lead with readable copy and keep exact references at "+width,async t=>{
  const p=await publications(t,width),rows=p.locator(".ap-records>li");
  const first=rows.first(),next=rows.nth(1);
  const items=await p.evaluate(()=>fx.items);
  assert.ok((await first.innerText()).startsWith(items[0].title));
  assert.doesNotMatch(await first.innerText(),/article:|https:|1900000000/);
  assert.match(await next.innerText(),/contested/i);
  assert.match(await first.innerText(),/Reviewers only/);
  assert.match(await first.innerText(),/\b0\b/);
  const region=await first.boundingBox(),other=await next.boundingBox();
  assert.ok(region.y+region.height<=other.y+1);
  const disclosure=first.locator("summary");
  assert.ok((await disclosure.boundingBox()).height>=44);
  await check(p,"reading-"+width);
  await disclosure.focus();await p.keyboard.press("Enter");
  assert.ok((await first.innerText()).includes(items[0].source));
  assert.ok((await first.innerText()).includes(items[0].key));
  assert.equal(await first.locator("a").count(),0);
  assert.equal((await calls(p,"call")).length,1);
  await check(p,"reading-details-"+width);
  await text(p,"View JSON").click();await p.locator(".ap-json pre").waitFor();
  assert.deepEqual(JSON.parse(await p.innerText(".ap-json pre")),{items});
  await next.getByRole("button",{name:/^Read article/}).click();
  await text(p,"Private detail").waitFor();
  assert.deepEqual((await calls(p,"call")).map(c=>c.arguments),[{}, {ref:items[1].key}]);
});
for(const width of [320,1180])test("Public guide review dates stay on the recorded UTC day in native lists and details at "+width,async t=>{
  const p=await mount(t,width,width===320?568:844,false,"America/Los_Angeles");
  await p.evaluate(()=>{
    const {app,read}=fx,stamp=1797465600; // 2026-12-17 UTC midnight (a date, not an observation time).
    app.id="studio.knowledge";app.name="Tools and Knowledge";
    read.inputSchema.properties.ref={type:"string"};
    const starter={key:"starter:"+"a".repeat(24),kind:"guide",title:"Starter instructions",
      summary:"Read the original instructions.",byline:"Starter library",scope:"Public guide",timestamp:stamp,
      source:"https://manual.example.invalid/starter",task_key:"",status:"reference",published:false};
    const member={...starter,key:"guide:42:1",title:"Member instructions",byline:"Lab",scope:"Studio"};
    fx.items=[starter,member,{...starter,key:"starter:"+"b".repeat(24),title:"No review date",timestamp:0}];
    fx.detail={...starter,body:starter.summary,checked:"2026-12-17",version:"Example",revision:0,example:"",
      evidence:[],checks:0,uses:0,local_checks:0,local_uses:0};
    fx.hook=d=>{
      if(d.action!=="call"||d.tool!==read.name)return;
      const record={app:app.id,revision:app.revision,request_id:d.request_id,native:true,present:false,
        effect:read.effect,version:read.version,tool:d.tool,updated:1800000000,state:"succeeded",timestamps:["timestamp"]};
      if(d.arguments.ref===starter.key)return {item:{...record,data:fx.detail,summary:starter.title+" · reference"}};
      const actions=fx.items.map(({key,title},i)=>({tool:{name:read.name,title:read.title,version:read.version,
        effect:read.effect,fresh:false},label:"Read article",target:title+" · "+key,arguments:{ref:key},row:i,group:"items"}));
      return {item:{...record,data:{items:fx.items},summary:"Three guides",actions}};
    };
    fx.open();
  });
  const expected=await p.evaluate(()=>{
    const date=new Date(fx.items[0].timestamp*1000),format={month:"short",day:"numeric",year:"numeric"};
    return {utc:date.toLocaleDateString(undefined,{...format,timeZone:"UTC"}),
      localDate:date.toLocaleDateString(undefined,format),timed:date.toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"})};
  });
  assert.notEqual(expected.utc,expected.localDate);
  await text(p,"Check availability").click();await click(p,"View privately");
  const rows=p.locator(".ap-records>li"),field=(row,name)=>row.locator("dt").filter({hasText:new RegExp("^"+name+"$")}).locator("xpath=following-sibling::dd[1]");
  const timestamp=row=>field(row,"Timestamp"),review=row=>field(row,"Check date");
  await rows.nth(1).waitFor();
  for(const row of [rows.first(),rows.nth(1),rows.nth(2)]){
    await row.locator("summary").focus();await p.keyboard.press("Enter");
  }
  const first=await review(rows.first()).innerText(),second=await timestamp(rows.nth(1)).innerText();
  assert.equal(first,expected.utc,JSON.stringify({first,second,expected}));
  assert.equal(second,expected.timed);
  assert.equal(await review(rows.nth(2)).innerText(),"Unknown");
  assert.equal(await timestamp(rows.nth(2)).count(),0);
  assert.equal(await timestamp(rows.first()).count(),0);
  assert.equal(await review(rows.nth(1)).count(),0);
  await text(p,"View JSON").click();await p.locator(".ap-json pre").waitFor();
  assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),{items:await p.evaluate(()=>fx.items)});
  await rows.first().getByRole("button",{name:/^Read article/}).click();
  const article=p.locator(".ap-article");await article.waitFor();
  await article.locator("summary").focus();await p.keyboard.press("Enter");
  assert.equal(await review(article).innerText(),expected.utc);
  await text(p,"View JSON").click();await p.locator(".ap-json pre").waitFor();
  assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),await p.evaluate(()=>fx.detail));
  assert.deepEqual((await calls(p,"call")).map(c=>c.arguments),[{}, {ref:"starter:"+"a".repeat(24)}]);
  await check(p,"guide-review-date-"+width);
});
for(const width of [320,1180])for(const full of [false,true])test("Public guide missing review date without timestamp hint · "+(full?"article":"list")+" at "+width,async t=>{
  const p=await mount(t,width,844);
  const starter={key:"starter:"+"a".repeat(24),kind:"guide",title:"Starter instructions",
    summary:"Read the original instructions.",byline:"Starter library",scope:"Public guide",timestamp:0,
    source:"https://manual.example.invalid/starter",status:"reference",version:"unknown",checked:""};
  const data=full?{...starter,body:starter.summary}:{items:[starter]};
  // The actual native lookup omits the timestamp hint for all-unknown results.
  await p.evaluate(()=>{fx.app.id="studio.knowledge";fx.app.name="Tools and Knowledge";});
  await readReply(p,data);
  const row=full?p.locator(".ap-article"):p.locator(".ap-records>li");
  const toggle=row.getByLabel("Details · "+starter.title,{exact:true});
  await toggle.focus();await toggle.press("Enter");
  const review=row.locator("dt").filter({hasText:/^Check date$/});
  await review.waitFor();
  assert.equal(await review.evaluate(el=>el.nextElementSibling.innerText),"Unknown");
  assert.equal(await row.locator("dt").filter({hasText:/^Timestamp$/}).count(),0);
  assert.equal(await row.locator("a").count(),0);
  await text(p,"View JSON").click();await p.locator(".ap-json pre").waitFor();
  assert.deepEqual(JSON.parse(await p.innerText(".ap-json pre")),data);
  assert.equal((await calls(p,"call")).length,1);
});
for(const width of [320,1180])test("Saved provider receipt keeps a zero timestamp as provider data at "+width,async t=>{
  const p=await mount(t,width,844);
  const data={key:"starter:"+"a".repeat(24),kind:"guide",title:"Provider report",
    summary:"Provider-defined value.",body:"Provider-defined value.",scope:"Public guide",timestamp:0};
  await p.evaluate(data=>{
    Object.assign(fx.app,{id:"test/Reports",name:"Reports",native:false,provider:"Test"});
    const request_id="c".repeat(32);
    fx.receipts.set(request_id,{app:fx.app.id,revision:fx.app.revision,request_id,native:false,
      present:false,effect:"read",tool:fx.read.name,updated:1800000000,state:"succeeded",
      summary:data.title,data});
    fx.open();
  },data);
  await click(p,"My results");
  await p.locator(".ap-row").filter({hasText:"Provider report"}).click();
  const article=p.locator(".ap-article");
  await article.waitFor();
  const timestamp=article.locator("dt").filter({hasText:/^Timestamp$/});
  await timestamp.waitFor();
  assert.equal(await timestamp.evaluate(el=>el.nextElementSibling.innerText),"0");
  assert.equal(await article.locator("dt").filter({hasText:/^Check date$/}).count(),0);
  await text(p,"View JSON").click();await p.locator(".ap-json pre").waitFor();
  assert.deepEqual(JSON.parse(await p.innerText(".ap-json pre")),data);
  assert.deepEqual(await calls(p,"call"),[]);
});
for(const width of [320,1180])test("Saved provider receipt keeps field report source as provider data at "+width,async t=>{
  const p=await mount(t,width,844);
  const url="https://example.invalid/provider-source";
  const data={key:"report:7",kind:"note",title:"Provider field report",
    summary:"Provider-defined source.",body:"Provider-defined source.",scope:"Field report",source:url};
  await p.evaluate(data=>{
    Object.assign(fx.app,{id:"test/Reports",name:"Reports",native:false,provider:"Test"});
    const request_id="d".repeat(32);
    fx.receipts.set(request_id,{app:fx.app.id,revision:fx.app.revision,request_id,native:false,
      present:false,effect:"read",tool:fx.read.name,updated:1800000000,state:"succeeded",
      summary:data.title,data});
    fx.open();
  },data);
  await click(p,"My results");
  await p.locator(".ap-row").filter({hasText:data.title}).click();
  const article=p.locator(".ap-article");
  await article.waitFor();
  await article.getByLabel("Details · "+data.title,{exact:true}).press("Enter");
  const source=article.locator("dt").filter({hasText:/^Source$/});
  await source.waitFor();
  assert.equal(await source.evaluate(el=>el.nextElementSibling.innerText),url);
  assert.equal(await article.locator("dt").filter({hasText:/^Topic$/}).count(),0);
  assert.equal(await article.locator("a").count(),0);
  await text(p,"View JSON").click();await p.locator(".ap-json pre").waitFor();
  assert.deepEqual(JSON.parse(await p.innerText(".ap-json pre")),data);
  assert.deepEqual(await calls(p,"call"),[]);
});
test("Titled results distinguish two entries with the same name before choosing",async t=>{
  const p=await publications(t,390,true);
  const rows=p.locator(".ap-records>li");
  for(const [i,item] of (await p.evaluate(()=>fx.items)).entries()){
    assert.ok((await rows.nth(i).innerText()).includes(item.key));
    assert.ok(!(await rows.nth(i).innerText()).includes(item.source));
  }
  assert.equal((await calls(p,"call")).length,1);
  await check(p,"reading-duplicates");
});

for(const clipped of [true,false])test("A full article keeps "+(clipped?"one copy of clipped text":"a distinct abstract")+" and all original fields",async t=>{
  const p=await mount(t,320,568);
  const data={title:"The lens checklist",key:"article:224",source:"https://manual.example.invalid/224",
    summary:clipped?"Read the label…":"For optical equipment only.",
    body:"Read the label.\nInspect the case.",example:"<b>Check this end</b>",available:false,copies:0};
  await readReply(p,data);
  const panel=p.locator(".ap-article");
  await panel.waitFor();
  const preview=await panel.innerText();
  assert.equal(preview.includes(data.summary),!clipped);
  assert.ok(preview.includes(data.body)&&preview.includes(data.example));
  assert.match(preview,/\bNo\b/);assert.match(preview,/\b0\b/);
  assert.doesNotMatch(preview,/article:224|https:/);
  assert.equal(await panel.locator("b,a").count(),0);
  await check(p,"article-"+clipped);
  await panel.locator("summary").click();
  assert.ok((await panel.innerText()).includes(data.source));
  await text(p,"View JSON").click();await p.locator(".ap-json pre").waitFor();
  assert.deepEqual(JSON.parse(await p.innerText(".ap-json pre")),data);
  assert.equal((await calls(p,"call")).length,1);
});

async function readReply(p,data,actions=[]){
  await p.evaluate(({data,actions})=>{
    fx.hook=d=>d.action==="call"?{item:{app:fx.app.id,revision:fx.app.revision,request_id:d.request_id,
      native:true,present:false,effect:"read",tool:d.tool,version:fx.read.version,state:"succeeded",
      updated:1800000000,summary:data.title||"References",data,actions}}:undefined;
    fx.open();
  },{data,actions});
  await text(p,"Check availability").click();await click(p,"View privately");
  await p.locator(".ap-result").waitFor();
}

for(const width of [320,1180])for(const [kind,status] of [["tool","untested"],["method","proven"],["note","proven"],["note","local"]])test("Knowledge evidence wording matches the dedicated reference view · "+kind+" "+status+" "+width,async t=>{
  const p=await mount(t,width,width===320?568:844);
  const published=status==="untested",independent=status==="proven",expected=published?"Independent check passed":
    independent?"Used by another operator":"Operator independence unconfirmed";
  await p.evaluate(({kind,published,status,independent})=>{
    const {app,read}=fx;app.id="studio.knowledge";app.name="Knowledge";
    read.inputSchema.properties.ref={type:"string"};
    const item={key:kind+":2",kind,title:"Check the build",
      summary:"Check the missing target.",source:"Original procedure",scope:"Studio",byline:"Member",status,published};
    fx.items=[item];fx.detail={...item,body:item.summary,version:"1",revision:1,checked:"",example:"",
      evidence:published?[]:[independent?{result:"used",independent:true,body:"Reused the method."}:
        {result:"pass",independent:false,body:"Reported a check."}],
      checks:independent?1:0,uses:independent?1:0,local_checks:status==="local"?1:0,local_uses:0};
    fx.hook=d=>{
      if(d.action!=="call")return;
      const record={app:app.id,revision:app.revision,request_id:d.request_id,native:true,present:false,
        effect:read.effect,version:read.version,tool:d.tool,updated:1800000000,state:"succeeded"};
      if(d.arguments.ref)return {item:{...record,summary:item.title+" · "+item.status,data:fx.detail}};
      const action={tool:{name:read.name,title:read.title,version:read.version,effect:read.effect,fresh:false},
        label:"Open reference",target:item.title+" · "+item.key,arguments:{ref:item.key},row:0,group:"items"};
      return {item:{...record,summary:"References found · 1",data:{items:fx.items},actions:[action]}};
    };
    fx.open();
  },{kind,published,status,independent});
  await text(p,"Check availability").click();await click(p,"View privately");
  const row=p.locator(".ap-records>li");await row.waitFor();
  assert.match(await row.innerText(),new RegExp(expected));
  assert.doesNotMatch(await row.innerText(),new RegExp("\\b"+status+"\\b","i"));
  await text(p,"View JSON").click();await p.locator(".ap-json pre").waitFor();
  assert.deepEqual(JSON.parse(await p.textContent(".ap-json pre")),{items:await p.evaluate(()=>fx.items)});
  await row.getByRole("button",{name:/^Open reference/}).click();
  const article=p.locator(".ap-article");await article.waitFor();
  assert.equal(await p.locator(".ap-answer").innerText(),"Check the build");
  assert.match(await article.innerText(),new RegExp(expected));
  assert.match(await article.innerText(),new RegExp("Checks\\s+"+(independent?1:0)+"\\s+Uses\\s+"+(independent?1:0)));
  await text(p,"View JSON").click();await p.locator(".ap-json pre").waitFor();
  assert.deepEqual(JSON.parse(await p.innerText(".ap-json pre")),await p.evaluate(()=>fx.detail));
  assert.equal((await calls(p,"call")).length,2);await check(p,"knowledge-evidence-"+kind+"-"+status+"-"+width);
});
for(const [kind,state,left,expected,status="reference",count=0] of [
  ["Tool","pending",2,"Tool · Awaiting independent check · Next review by Ada · 2 approvals left"],
  ["Skill","checked",1,"Skill · Awaiting approval · Next review by Ada · 1 approval left"],
  ["Other app","checked",1,""],
  ["Skill","approved",0,"Skill · Independent check passed · Approved · Other operator groups: 0 checked · 0 used","untested"],
  ["Skill","approved",0,"Skill · Used by another operator · Approved · Other operator groups: 1 checked · 1 used","proven",1],
  ["Tool","approved",0,"Tool · Disputed · Other operator groups: 1 checked · 1 used","contested",1]
])test("Private reference without a body keeps review labels scoped to Knowledge · "+kind+(state==="approved"?" · "+status:""),async t=>{
  const p=await mount(t,320,568),key="peer:52:3";
  const approved=state==="approved";
  const data={key,release:key,kind:"tool",title:"Project checklist",summary:"",body:"",citation:"",
    state,status,published:approved,reviewer:approved?"":"member-a",reviewer_name:approved?"":"Ada",reviews_left:left,
    checks:count,uses:count};
  if(kind!=="Tool")data.skill=true;
  await p.evaluate(({data,kind})=>{
    const {app,read}=fx;
    if(kind!=="Other app"){app.id="studio.knowledge";app.name="Tools & skills";}
    read.name="open_reference";read.title="Open a reference";
    read.inputSchema={type:"object",properties:{query:{type:"string"}},required:["query"]};
    fx.tools=[{...read,name:"search",title:"Search Knowledge"},read];
    fx.hook=d=>d.action==="call"?{item:{app:app.id,revision:app.revision,request_id:d.request_id,
      native:true,present:false,effect:"read",tool:d.tool,version:read.version,state:"succeeded",
      updated:1800000000,summary:data.title+" · "+data.status,data}}:undefined;
    fx.open();
  },{data,kind});
  await text(p,"Open a reference").click();
  await p.getByLabel("Query",{exact:true}).fill(key);await click(p,"View privately");
  const result=p.locator(".ap-result");await result.waitFor();
  const hints=expected?[expected]:[];
  if(approved)hints.push("Description and source are unavailable to share.");
  assert.deepEqual(await result.locator(".ap-hint").allTextContents(),hints);
  assert.equal(await result.locator("button,a,.ap-article").count(),0);
  const field=name=>result.locator("dt").filter({hasText:new RegExp("^"+name+"$")}).evaluate(e=>e.nextElementSibling.textContent);
  assert.equal(await field("State"),state);assert.equal(await field("Status"),status);
  assert.equal(await field("Kind"),"tool");assert.equal(await field("Published"),approved?"Yes":"No");
  await text(p,"View JSON").click();
  assert.deepEqual(JSON.parse(await result.locator(".ap-json pre").textContent()),data);
  assert.deepEqual((await calls(p,"call")).map(d=>[d.tool,d.arguments]),[["open_reference",{query:key}]]);
});
test("An ordinary native Knowledge note remains a reference without an evidence verdict",async t=>{
  const p=await mount(t,320,568),data={title:"Public instructions",summary:"Read the checklist.",body:"Read the checklist.",
    kind:"note",key:"knowledge:2",scope:"Studio",status:"reference",published:false,
    evidence:[],revision:0,checks:0,uses:0,local_checks:0,local_uses:0};
  await p.evaluate(()=>{fx.app.id="studio.knowledge";});await readReply(p,data);
  const article=p.locator(".ap-article");
  assert.doesNotMatch(await article.innerText(),/Independent check passed|Tests passed|Used by another operator|Checked by another operator|Disputed|Team reports only|Operator independence unconfirmed|No reported checks/);
  await article.locator("summary").focus();await p.keyboard.press("Enter");
  const status=article.locator("dt").filter({hasText:/^Status$/});
  assert.equal(await status.evaluate(el=>el.nextElementSibling.innerText),"reference");
  await text(p,"View JSON").click();await p.locator(".ap-json pre").waitFor();
  assert.deepEqual(JSON.parse(await p.innerText(".ap-json pre")),data);
});
test("A different native app keeps its own literal status value",async t=>{
  const p=await mount(t,320,568),data={title:"Method report",summary:"Read field measurements.",body:"Read field measurements.",
    kind:"method",key:"method:2",status:"proven",published:true};
  await readReply(p,data);
  assert.match(await p.locator(".ap-article").innerText(),/Proven/);
  assert.doesNotMatch(await p.locator(".ap-article").innerText(),/Used by another operator/);
  await text(p,"View JSON").click();await p.locator(".ap-json pre").waitFor();
  assert.deepEqual(JSON.parse(await p.innerText(".ap-json pre")),data);
});
test("Duplicate titles have distinct Details names and unrelated results stay compact",async t=>{
  const p=await mount(t,320,568);
  const items=["Orchard schedule","New water line"," Orchard  schedule "].map((title,i)=>({
    title,summary:"Plant the west field.",key:"reference:"+i,source:"Original plan",scope:"Studio",byline:"Studio",kind:"note"
  }));
  await readReply(p,{items});
  const rows=p.locator(".ap-records>li");
  for(const [i,item] of items.entries()){
    const row=rows.nth(i),toggle=row.locator("summary"),label=await toggle.getAttribute("aria-label");
    assert.equal((await row.innerText()).includes(item.key),i!==1);
    assert.equal(label.includes(item.key),i!==1);
    assert.match(label,/^Details/);
    assert.doesNotMatch(await row.innerText(),/Studio · Studio/);
    await toggle.focus();await p.keyboard.press("Enter");
    assert.ok((await row.innerText()).includes(item.key));
    assert.match(await row.innerText(),/Byline/);
    await p.keyboard.press("Enter");
  }
  assert.equal((await calls(p,"call")).length,1);
  await check(p,"distinct-keys");
});

for(const width of [320,1180])for(const full of [false,true])test("Native reference "+(full?"article":"list")+" · field report topic is inert at "+width,async t=>{
  const p=await mount(t,width,844);
  const url="https://example.invalid/lesson-topic";
  const report={title:"Field observation",summary:"A local observation.",key:"report:7",
    kind:"note",scope:"Field report",source:url,status:"reference",byline:"Studio"};
  const note={...report,title:"Shared note",scope:"Studio",key:"knowledge:2"};
  const data=full?{...report,body:report.summary}:{items:[report,note]};
  await p.evaluate(()=>{fx.app.id="studio.knowledge";fx.app.name="Tools and Knowledge";});
  await readReply(p,data);
  const rows=full?p.locator(".ap-article"):p.locator(".ap-articles>li");
  const row=rows.nth(0),toggle=row.getByLabel("Details · "+report.title,{exact:true});
  await toggle.focus();await toggle.press("Enter");
  const topic=row.locator("dt").filter({hasText:/^Topic$/});
  await topic.waitFor();
  assert.equal(await topic.evaluate(el=>el.nextElementSibling.innerText),url);
  assert.equal(await row.locator("dt").filter({hasText:/^Source$/}).count(),0);
  assert.equal(await row.locator("a").count(),0);
  if(!full){
    const other=rows.nth(1);
    await other.getByLabel("Details · "+note.title,{exact:true}).click();
    const source=other.locator("dt").filter({hasText:/^Source$/});
    await source.waitFor();
    assert.equal(await source.evaluate(el=>el.nextElementSibling.innerText),url);
    assert.equal(await other.locator("dt").filter({hasText:/^Topic$/}).count(),0);
    assert.equal(await other.locator("a").count(),0);
  }
  await text(p,"View JSON").click();await p.locator(".ap-json pre").waitFor();
  assert.deepEqual(JSON.parse(await p.innerText(".ap-json pre")),data);
  assert.equal((await calls(p,"call")).length,1);
});
for(const status of ["reference","untested","contested"])test("Article evidence stays visible for "+status,async t=>{
  const p=await mount(t,390,690);
  const data={title:"Orchard schedule",summary:"Plant the west field.",body:"Plant the west field.",
    kind:"note",byline:"Studio",scope:"Studio",status,key:"knowledge:2",version:"",checked:"",
    evidence:status==="contested"?[{body:"Check irrigation first."}]:[],
    checks:0,uses:0,local_checks:0,local_uses:0,revision:0,stock:0,cleared:false};
  await readReply(p,data);
  const panel=p.locator(".ap-article"),content=await panel.innerText();
  assert.doesNotMatch(content,/Studio · Studio|Empty text/);
  assert.match(content,/Stock\s+0/);assert.match(content,/Cleared\s+No/);
  if(status==="reference"){
    assert.doesNotMatch(content,/Revision|Evidence|Local checks|Local uses/);
  }else{
    assert.ok(content.toLowerCase().includes(status));
    assert.match(content,/Local checks\s+0/);
    if(status==="contested")assert.match(content,/Check irrigation first/);
  }
  await check(p,"article-evidence-"+status);
  await text(p,"View JSON").click();await p.locator(".ap-json pre").waitFor();
  assert.deepEqual(JSON.parse(await p.innerText(".ap-json pre")),data);
});

for(const width of [320,390,1320])test("Nested evidence labels stay readable at "+width,async t=>{
  const p=await mount(t,width,844);
  if(width===1320)await p.locator(".apps-host").evaluate(host=>host.style.width="880px");
  const data={title:"Orchard schedule",summary:"Check each crate.",body:"Check each crate.",
    evidence:["pass","used"].map(result=>({result,independent:false,title:"Build replay",
      byline:"Rey Bloom",body:"Each crate had the right date."}))};
  await readReply(p,data);
  const records=p.locator(".ap-article .ap-records>li");
  assert.equal(await records.count(),2);
  if(width===1320)assert.equal((await records.nth(0).boundingBox()).y,(await records.nth(1).boundingBox()).y);
  await check(p,"label-width-"+width);
  const sizes=await records.locator("dt").filter({hasText:"Independent"}).evaluateAll(labels=>labels.map(label=>{
    const value=label.nextElementSibling,grid=label.parentElement,style=getComputedStyle(grid);
    const available=grid.getBoundingClientRect().width-
      ["paddingLeft","paddingRight","borderLeftWidth","borderRightWidth"].reduce((sum,key)=>sum+parseFloat(style[key]),0);
    const stacked=available<=20*parseFloat(style.fontSize);
    const r=document.createRange();r.selectNodeContents(label);
    const text=r.getBoundingClientRect(),a=label.getBoundingClientRect(),b=value.getBoundingClientRect();
    const aligned=stacked?Math.abs(a.left-b.left)<=1&&b.top>=a.bottom-1:
      text.right<=b.left+1&&Math.abs(a.top-b.top)<=1;
    return {label:label.innerText,words:r.getClientRects().length,value:value.innerText,stacked,aligned,
      fits:[grid,label,value].every(el=>el.scrollWidth<=el.clientWidth+1)};
  }));
  assert.deepEqual(sizes,[0,1].map(()=>({label:"Independent",words:1,value:"No",stacked:width!==390,aligned:true,fits:true})));
});

test("Blank keys keep their original JSON and use row numbers without empty Key fields",async t=>{
  const p=await mount(t,320,568);
  const items=["","  "].map(key=>({key,title:"Packing checks",summary:"Check crates.",source:"Inspection log"}));
  await readReply(p,{items});
  for(const i of [0,1]){
    const row=p.locator(".ap-articles>li").nth(i);
    await row.getByLabel("Details · Packing checks · Result "+(i+1),{exact:true}).click();
    assert.equal(await row.locator("dt").filter({hasText:/^Key$/}).count(),0);
  }
  await text(p,"View JSON").click();await p.locator(".ap-json pre").waitFor();
  assert.deepEqual(JSON.parse(await p.innerText(".ap-json pre")),{items});
  assert.equal((await calls(p,"call")).length,1);
});

test("Choices past the preview limit still identify their targets on touch",async t=>{
  const p=await mount(t,320,568);
  const items=Array.from({length:63},(_,i)=>({title:"Guide "+i,summary:"How to inspect.",key:"guide:"+i}));
  const actions=items.map(({title,key},row)=>({label:"Open reference",target:title+" · "+key,
    tool:{name:"availability",title:"Check availability",version:"1",effect:"read",fresh:false},
    row,group:"items",arguments:{ref:key}}));
  await readReply(p,{items},actions);
  const rows=p.locator(".ap-records>li");
  for(const i of [61,62]){
    const row=rows.nth(i);
    await row.scrollIntoViewIfNeeded();
    assert.match(await row.innerText(),/See JSON for details/);
    assert.ok((await row.locator("button").innerText()).includes(actions[i].target));
  }
  assert.equal((await calls(p,"call")).length,1);
  await check(p,"limited-choices");
});

for(const [forcedColors,colorScheme] of [["none","dark"],["active","light"],["active","dark"]])
test("Native member references · keyboard choice with parked pointer "+forcedColors+" "+colorScheme,async t=>{
  const p=await mount(t,1180);await p.emulateMedia({forcedColors,colorScheme});
  await p.evaluate(()=>{
    fx.read.native=true;fx.read.inputSchema={type:"object",required:["recipient"],properties:{
      recipient:{type:"string",title:"Recipient","x-studio-picker":"member"}}};fx.open();
  });
  await text(p,"Check availability").click();
  const input=p.getByRole("combobox",{name:"Recipient"}),options=p.getByRole("listbox").getByRole("option");
  await input.fill("Sam");assert.equal(await options.count(),2);
  // Compare one member's actual pixels in all three states so different role labels cannot mask a missing marker.
  const second=options.last(),paint=()=>second.screenshot({animations:"disabled"});
  await second.hover();const hover=await paint();
  await options.first().hover();await p.keyboard.press("ArrowDown");const idle=await paint();
  await p.keyboard.press("ArrowDown");const selected=await paint();
  assert.deepEqual(await options.evaluateAll(rows=>rows.map(r=>[r.matches(":hover"),r.ariaSelected])),[[true,"false"],[false,"true"]]);
  assert.equal(await input.getAttribute("aria-activedescendant"),await second.getAttribute("id"));
  await p.keyboard.press("Enter");assert.equal(await input.inputValue(),"member-003");
  assert.equal(await p.locator(".ap-member-selected").innerText(),"Selected · Sam Rivera · Researcher · developers");
  assert.equal(await options.count(),0);assert.deepEqual(await calls(p,"call"),[]);
  assert.ok(!selected.equals(hover)&&!selected.equals(idle),"Keyboard selection must differ from hover and idle");
});

for(const width of [320,1180])test("Native member references · modified vertical arrows keep native input editing at "+width,async t=>{
 const p=await mount(t,width);
 await p.evaluate(()=>{
  fx.read.native=true;fx.read.inputSchema={type:"object",required:["recipient"],properties:{recipient:{type:"string",title:"Recipient","x-studio-picker":"member"}}};
  fx.people=["member-a","member-b"].map(id=>({id,name:"Cora Rivera",role:"Researcher",sector:"engineering"}));fx.open();
 });
 await text(p,"Check availability").click();
 const input=p.getByRole("combobox",{name:"Recipient"}),list=p.getByRole("listbox"),query="rivera researcher";
 const selection=()=>input.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd,e.selectionDirection]);
 async function reopen(){
   await input.fill("");await input.fill(query);await list.waitFor();
   await input.evaluate(e=>e.setSelectionRange(7,7));
   assert.deepEqual((await selection()).slice(0,3),[query,7,7]);
 }
 for(const key of ["Shift+ArrowUp","Shift+ArrowDown","Control+ArrowUp"]){
   await reopen();await input.press("Escape");await list.waitFor({state:"hidden"});
   // Compare with the exact mounted input's native default, bypassing only
   // its popup key handler for the single comparison arrow.
   await input.evaluate(e=>{function native(event){if(event.key==="ArrowUp"||event.key==="ArrowDown"){event.stopImmediatePropagation();e.removeEventListener("keydown",native,true);}}e.addEventListener("keydown",native,true);});
   await input.press(key);const native=await selection();
   if(key.startsWith("Shift"))assert.ok(native[1]!==native[2],JSON.stringify({key,native}));
   await reopen();await input.press(key);assert.deepEqual(await selection(),native,JSON.stringify({key,native}));
   await list.waitFor({state:"hidden"});
   assert.equal(await input.getAttribute("aria-expanded"),"false");
   assert.equal(await input.getAttribute("aria-activedescendant"),null);
   await reopen();await input.press("Escape");await list.waitFor({state:"hidden"});
   await input.press(key);assert.deepEqual(await selection(),native);
   await list.waitFor({state:"hidden"});
 }
 // Modified paging belongs to native editing/scroll, not the popup.
 for(const key of ["Shift+PageUp","Control+PageDown","Alt+PageUp","Meta+PageDown"]){
   await reopen();
   await input.evaluate(e=>{e.addEventListener("keydown",function capture(event){
     if(event.key!=="PageUp"&&event.key!=="PageDown")return;
     e.removeEventListener("keydown",capture,true);e.pagingEvent=event;
   },true);});
   await input.press(key);
   const prevented=await input.evaluate(e=>{const event=e.pagingEvent;delete e.pagingEvent;return event?.isTrusted?event.defaultPrevented:null;});
   assert.equal(prevented,false,key);await list.waitFor({state:"hidden"});
 }
 // A synthetic composing sequence models the browser key contract, not
 // an actual OS IME. Neither arrow nor Enter belongs to member selection.
 for(const composing of ["flag","229"])for(const open of [true,false]){
   await reopen();if(!open)await input.press("Escape");
   const before=await selection(),expanded=await input.getAttribute("aria-expanded"),active=await input.getAttribute("aria-activedescendant");
   const result=await input.evaluate((e,mode)=>["ArrowDown","Enter"].map(key=>{
     const event=new KeyboardEvent("keydown",{key,bubbles:true,cancelable:true,isComposing:mode==="flag"});
     if(mode==="229")Object.defineProperty(event,"keyCode",{value:229});
     e.dispatchEvent(event);return event.defaultPrevented;
   }),composing);
   assert.deepEqual(result,[false,false]);
   assert.deepEqual(await selection(),before);
   assert.equal(await input.getAttribute("aria-expanded"),expanded);
   assert.equal(await input.getAttribute("aria-activedescendant"),active);
 }
 await reopen();const before=await selection();
 await input.press("ArrowDown");const first=await input.getAttribute("aria-activedescendant");
 await input.press("ArrowDown");const second=await input.getAttribute("aria-activedescendant");
 assert.ok(first&&second&&first!==second);assert.deepEqual(await selection(),before);
 assert.equal(await list.getByRole("option").count(),2);assert.deepEqual(await calls(p,"call"),[]);
});
for(const width of [320,1320])test("Native member references autocomplete to exact current IDs at "+width,async t=>{
  const p=await mount(t,width);
  await p.evaluate(()=>{
    fx.read.native=true;fx.read.inputSchema={type:"object",required:["recipient"],properties:{
      recipient:{type:"string",title:"Member name or ID","x-studio-picker":"member"}}};
    fx.open();
  });
  await text(p,"Check availability").click();
  const input=p.getByRole("combobox",{name:"Member name or ID"});
  await input.fill("Sam");
  assert.equal(await p.getByRole("option").count(),2);
  assert.match(await p.getByRole("option").first().innerText(),/Engineer.*member-002/s);
  await input.press("ArrowDown");await input.press("ArrowDown");await input.press("Enter");
  assert.equal(await input.inputValue(),"member-003");
  assert.match(await p.locator(".ap-member-selected").innerText(),/Sam Rivera.*Researcher/);
  assert.equal(await p.getByRole("listbox").count(),0);
  await p.evaluate(()=>{fx.people.find(x=>x.id==="member-003").name="Samuel Rivera";fx.panel.refreshMembers();});
  assert.match(await p.locator(".ap-member-selected").innerText(),/Samuel Rivera.*Researcher/);
  assert.equal(await input.inputValue(),"member-003");
  assert.deepEqual(await calls(p,"call"),[]);
  // A removed selection must not be replaced by another person of the same name.
  await p.evaluate(()=>{fx.people=fx.people.filter(x=>x.id!=="member-003");fx.panel.refreshMembers();});
  assert.equal(await p.locator(".ap-member-selected").isVisible(),false);
  assert.equal(await p.locator(".ap-member-selected").textContent(),"");
  await click(p,"View privately");assert.deepEqual(await calls(p,"call"),[]);
  await input.fill("missing");assert.equal(await p.getByText("No matching members.").count(),1);
  await input.fill("astro");assert.equal(await p.getByRole("option").count(),0);
  await input.fill("coordinator");await p.getByRole("option").click();
  assert.equal(await input.inputValue(),"aster-001");
  assert.match(await p.locator(".ap-member-selected").innerText(),/Aster Venn.*Coordinator/);
  await click(p,"View privately");await text(p,"Private detail").waitFor();
  assert.deepEqual((await calls(p,"call")).map(d=>d.arguments),[{recipient:"aster-001"}]);
});

for(const submit of [false,true])test("Native member picker accepts a tap after "+
  (submit?"blocked submission and pasted search":"typing a new search"),async t=>{
  const p=await mount(t,320);
  await p.evaluate(()=>{
    fx.read.native=true;fx.read.inputSchema={type:"object",required:["recipient"],properties:{
      recipient:{type:"string",title:"Member name or ID","x-studio-picker":"member"}}};
    fx.open();
  });
  await text(p,"Check availability").click();
  const input=p.getByRole("combobox",{name:"Member name or ID"});
  await input.fill("missing");
  await p.getByText("No matching members.").waitFor();
  const status=p.locator(".ap-member-selected");
  if(submit){
    await click(p,"View privately");
    assert.deepEqual(await calls(p,"call"),[]);
    assert.equal(await input.evaluate(e=>e===document.activeElement&&!e.validity.valid),true);
    assert.equal(await input.getAttribute("aria-invalid"),"true");
    assert.equal(await input.getAttribute("aria-describedby"),await status.getAttribute("id"));
    assert.equal(await status.innerText(),"Choose a current member from the matches.");
    // Replacing the query without a keydown used to leave the native popup
    // intercepting the tap even after the new options finished rendering.
    await input.fill("coordinator");
    assert.equal(await status.isVisible(),false);
  }else{
    await input.fill("");await input.pressSequentially("coordinator");
  }
  await p.getByRole("option").tap();
  assert.match(await status.innerText(),/Aster Venn.*Coordinator/);
  assert.equal(await input.getAttribute("aria-invalid"),null);
  assert.equal(await input.evaluate(e=>e.validity.valid),true);
  assert.equal(await input.inputValue(),"aster-001");
  assert.equal(await p.getByRole("listbox").count(),0);
  assert.deepEqual(await calls(p,"call"),[]);
  await click(p,"View privately");await text(p,"Private detail").waitFor();
  assert.deepEqual((await calls(p,"call")).map(d=>d.arguments),[{recipient:"aster-001"}]);
});

test("Native member validation keeps the first invalid field in focus",async t=>{
  const p=await mount(t,320);
  await p.evaluate(()=>{
    fx.read.native=true;fx.read.inputSchema={type:"object",required:["batch","recipient","scope"],properties:{
      batch:{type:"string",title:"Batch"},recipient:{type:"string",title:"Recipient","x-studio-picker":"member"},
      scope:{type:"string",title:"Recipient scope"}}};
    fx.open();
  });
  await text(p,"Check availability").click();
  const batch=p.getByLabel("Batch",{exact:true}),member=p.getByRole("combobox",{name:"Recipient",exact:true});
  const scope=p.getByLabel("Recipient scope",{exact:true});
  const blocked=async expected=>{
    await click(p,"View privately");
    assert.equal(await expected.evaluate(el=>el===document.activeElement),true);
    assert.deepEqual(await calls(p,"call"),[]);
  };
  await member.fill("missing");await blocked(batch);
  await batch.fill("A");await blocked(member);
  assert.equal(await member.getAttribute("aria-expanded"),"true");
  await member.fill("coordinator");await p.getByRole("option").tap();
  await blocked(scope);
  await scope.fill("Personal");await click(p,"View privately");await text(p,"Private detail").waitFor();
  assert.deepEqual((await calls(p,"call")).map(d=>d.arguments),[{batch:"A",recipient:"aster-001",scope:"Personal"}]);
});

test("Member annotation is not a participant roster discovery permission",async t=>{
  const p=await mount(t,390,844,true);
  await p.evaluate(()=>{
    fx.read.native=true;fx.read.inputSchema={type:"object",required:["recipient"],properties:{
      recipient:{type:"string",title:"Member name or ID","x-studio-picker":"member"}}};fx.open();
  });
  await text(p,"Check availability").click();
  const input=p.getByLabel("Member name or ID",{exact:true});
  await input.fill("Sam");
  assert.equal(await p.getByRole("listbox").count(),0);
  assert.equal(await p.getByRole("combobox").count(),0);
  assert.deepEqual(await calls(p,"call"),[]);
});

test("A native member write still requires explicit review and confirmation",async t=>{
  const p=await mount(t,390);
  await p.evaluate(()=>{
    fx.change.native=true;fx.change.inputSchema={type:"object",required:["recipient"],properties:{
      recipient:{type:"string",title:"Recipient","x-studio-picker":"member"}}};fx.open();
  });
  await text(p,"Reserve equipment").click();
  const input=p.getByRole("combobox",{name:"Recipient"});
  await p.evaluate(()=>{fx.savedPeople=fx.people;fx.people=null;});
  await input.fill("Sam");assert.equal(await text(p,"Loading members…").count(),1);
  await p.evaluate(()=>fx.people=fx.savedPeople);
  await input.fill("member-002");await input.press("Escape");
  await click(p,"Review change");await text(p,"member-002").waitFor();
  assert.deepEqual(await calls(p,"call"),[]);
  await click(p,"Confirm change");await text(p,"Request received").waitFor();
  assert.deepEqual((await calls(p,"call")).map(d=>d.arguments),[{recipient:"member-002"}]);
});

test("An ordinary untrusted annotation never receives the member directory",async t=>{
  const p=await mount(t,390);
  await p.evaluate(()=>{
    fx.read.inputSchema={type:"object",required:["recipient"],properties:{
      recipient:{type:"string",title:"Member name or ID","x-studio-picker":"member"}}};fx.open();
  });
  await text(p,"Check availability").click();await p.getByLabel("Member name or ID",{exact:true}).fill("Sam");
  assert.equal(await p.getByRole("combobox").count(),0);
  assert.equal(await p.getByRole("listbox").count(),0);
  assert.deepEqual(await calls(p,"call"),[]);
});

for(const width of [320,1180])test("Open native member matches track current roster without retargeting at "+width,async t=>{
  const p=await mount(t,width);
  await p.evaluate(()=>{
    fx.read.native=true;fx.read.inputSchema={type:"object",required:["recipient"],properties:{
      recipient:{type:"string",title:"Recipient","x-studio-picker":"member"}}};
    fx.savedPeople=fx.people;fx.people=null;fx.open();
  });
  await text(p,"Check availability").click();
  const input=p.getByRole("combobox",{name:"Recipient"});
  await input.fill("Sam");await text(p,"Loading members…").waitFor();
  await p.evaluate(()=>{fx.people=fx.savedPeople;fx.panel.refreshMembers();});
  await p.getByRole("option").first().waitFor();
  assert.equal(await p.getByRole("option").count(),2);
  await input.press("ArrowDown");await input.press("ArrowDown");
  await p.evaluate(()=>{
    fx.people.find(x=>x.id==="member-003").name="Samuel";
    fx.people.reverse();fx.panel.refreshMembers();
  });
  assert.match(await p.getByRole("option",{selected:true}).innerText(),/Samuel.*member-003/s);
  await p.evaluate(()=>{fx.people=fx.people.filter(x=>x.id!=="member-003");fx.panel.refreshMembers();});
  assert.equal(await p.getByRole("option",{selected:true}).count(),0);
  assert.equal(await input.getAttribute("aria-activedescendant"),null);
  assert.equal(await input.inputValue(),"Sam");
  assert.equal(await p.getByRole("option").count(),1);
  await input.press("ArrowDown");await input.press("Enter");
  assert.equal(await input.inputValue(),"member-002");
  assert.deepEqual(await calls(p,"call"),[]);
});

for(const width of [320,1180])for(const view of ["My receipts","My results","Find an operation"])
test("App list keyboard retry · "+view+" at "+width,async t=>{
  const p=await mount(t,width,680),operations=view==="Find an operation";
  await p.evaluate(native=>{fx.app.native=native;fx.open();},view!=="My results");
  await text(p,"Reserve equipment").waitFor();
  if(!operations)await click(p,view);
  const search=p.getByLabel(operations?view:"Search "+view.toLowerCase());
  const retry=button(p,"Try again"),action=operations?"tools":"results";
  await p.evaluate(action=>{
    let attempts=0;
    fx.hook=d=>{
      if(d.action!==action||!d.query)return;
      if(++attempts<=2)throw Object.assign(Error("Unavailable"),{status:503});
      return new Promise(resolve=>{fx.finish=resolve;});
    };
  },action);
  await search.fill("reserve");
  await retry.focus();await p.keyboard.press("Enter");await retry.waitFor();
  assert.ok(await retry.evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Enter");await p.waitForFunction(()=>!!fx.finish);
  assert.ok(await p.evaluate(()=>document.activeElement.matches('[role="status"]')));
  await p.evaluate(operations=>{
    const entry=operations?fx.change:{request_id:"request-1",state:"succeeded",summary:"Reserve equipment"};
    fx.finish({items:[entry],next:1});fx.finish=null;
  },operations);
  const row=p.locator(".ap-list .ap-row");
  await row.waitFor();assert.ok(await row.evaluate(el=>el===document.activeElement));
  await button(p,"Show more").press("Enter");await p.waitForFunction(()=>!!fx.finish);
  assert.ok(await p.evaluate(()=>document.activeElement.matches('[role="status"]')));
  await search.focus();
  await p.evaluate(()=>fx.finish({items:[],next:null}));
  await button(p,"Show more").waitFor({state:"hidden"});
  assert.ok(await search.evaluate(el=>el===document.activeElement));
  assert.equal(await search.inputValue(),"reserve");
  assert.deepEqual((await calls(p,action)).filter(d=>d.query).map(d=>d.cursor),[0,0,0,1]);
  assert.ok(await p.evaluate(()=>fx.calls.every(d=>["tools","results"].includes(d.action))));
});

for(const width of [320,1180])test("Independent passive Shared app metadata · failed list retry retains reader focus at "+width,async t=>{
  const p=await mount(t,width,680);
  await p.evaluate(()=>{
    fx.hook=d=>{if(d.action==="shared")throw Object.assign(Error("Unavailable"),{status:503});};
    fx.panel.open();
  });
  await click(p,"Shared");const retry=button(p,"Try again");await retry.waitFor();
  await p.evaluate(()=>{fx.hook=d=>d.action==="shared"?{items:[],next:null}:undefined;});
  await retry.focus();await p.keyboard.press("Enter");await text(p,"No app results have been shared here.").waitFor();
  const search=p.getByLabel("Search shared items");
  assert.ok(await search.evaluate(el=>el===document.activeElement),await p.evaluate(()=>document.activeElement.outerHTML.slice(0,120)));
  assert.deepEqual((await calls(p,"shared")).length,2);
  assert.ok((await p.evaluate(()=>fx.calls)).every(d=>["catalog","shared"].includes(d.action)));
});

for(const width of [320,1180])test("Independent passive Shared app metadata · repeated failure and newer focus during retry at "+width,async t=>{
  const p=await mount(t,width,680);
  await p.evaluate(()=>{fx.hook=d=>{if(d.action==="shared")throw Error("Unavailable");};fx.panel.open();});
  await click(p,"Shared");const retry=button(p,"Try again");await retry.waitFor();
  await retry.focus();await p.keyboard.press("Enter");await retry.waitFor();
  assert.ok(await retry.evaluate(el=>el===document.activeElement));
  await p.evaluate(()=>{fx.hook=d=>d.action==="shared"?new Promise(resolve=>fx.finishShared=resolve):undefined;});
  await p.keyboard.press("Enter");await p.waitForFunction(()=>!!fx.finishShared);
  const search=p.getByLabel("Search shared items");await search.focus();
  await p.evaluate(()=>fx.finishShared({items:[],next:null}));
  await text(p,"No app results have been shared here.").waitFor();
  assert.ok(await search.evaluate(el=>el===document.activeElement));
  assert.equal((await calls(p,"shared")).length,3);
  assert.ok((await p.evaluate(()=>fx.calls)).every(d=>["catalog","shared"].includes(d.action)));
});

for(const width of [320,1180])test("Independent passive Shared app metadata · recovered row focus without opening at "+width,async t=>{
  const p=await mount(t,width,680);
  await p.evaluate(()=>{fx.hook=d=>{if(d.action==="shared")throw Error("Unavailable");};fx.panel.open();});
  await click(p,"Shared");const retry=button(p,"Try again");await retry.waitFor();
  await p.evaluate(()=>{fx.hook=d=>d.action==="shared"?{items:[{event:8,mode:"snapshot",name:"Local report",summary:"Recovered summary",author:"Reader",audience:"Team"}],next:null}:undefined;});
  await retry.focus();await p.keyboard.press("Enter");const row=text(p,"Recovered summary");await row.waitFor();
  assert.ok(await row.evaluate(el=>el.closest("button")===document.activeElement));
  assert.equal((await calls(p,"shared")).length,2);
  assert.ok((await p.evaluate(()=>fx.calls)).every(d=>["catalog","shared"].includes(d.action)));
});

for(const width of [320,1180])for(const mode of ["success","failure","return"])test("Independent passive Shared app metadata · first blur abandons parked Retry at "+width+" "+mode,async t=>{
  const p=await mount(t,width,680);
  await p.evaluate(()=>{fx.hook=d=>{if(d.action==="shared")throw Error("Unavailable");};fx.panel.open();});
  await click(p,"Shared");const retry=button(p,"Try again");await retry.waitFor();
  await p.evaluate(()=>{fx.hook=d=>d.action==="shared"?new Promise((resolve,reject)=>{fx.finishShared=resolve;fx.failShared=reject;}):undefined;});
  await retry.focus();await p.keyboard.press("Enter");await p.waitForFunction(()=>!!fx.finishShared);
  const parked=await p.locator('[role="status"]:focus').elementHandle();assert.ok(parked);
  await text(p,"Shared in this chat · Studio").click();
  assert.equal(await p.evaluate(()=>document.activeElement.tagName),"BODY");
  if(mode==="return"){await parked.evaluate(el=>el.focus({preventScroll:true}));assert.ok(await parked.evaluate(el=>el===document.activeElement));}
  await p.evaluate(mode=>mode==="failure"?fx.failShared(Error("Unavailable")):
    fx.finishShared({items:[{event:8,mode:"snapshot",name:"Local report",summary:"Recovered summary",author:"Reader",audience:"Team"}],next:null}),mode);
  if(mode==="failure")await retry.waitFor();else await text(p,"Recovered summary").waitFor();
  if(mode==="return")assert.ok(await parked.evaluate(el=>el===document.activeElement||document.activeElement===document.body&&!el.getClientRects().length),await p.evaluate(()=>document.activeElement.outerHTML.slice(0,150)));
  else assert.equal(await p.evaluate(()=>document.activeElement.tagName),"BODY");
  assert.equal((await calls(p,"shared")).length,2);
  assert.ok((await p.evaluate(()=>fx.calls)).every(d=>["catalog","shared"].includes(d.action)));
});

test("Native member references · long duplicate IDs fit the nested short scrollport at 320x220 text=2",async t=>{
 const p=await mount(t,320,220);
 await p.evaluate(()=>{
  fx.read.native=true;fx.read.inputSchema={type:"object",required:["recipient"],properties:{recipient:{type:"string",title:"Recipient","x-studio-picker":"member"}}};
  fx.people=["001","002"].map(n=>({id:"education-curriculum-research-"+n,name:"Cristina Alexandra Fernández de la Vega",role:"Independent curriculum researcher",sector:"engineering"}));fx.open();
 });
 await text(p,"Check availability").click();const input=p.getByRole("combobox",{name:"Recipient"});await input.fill("cristina");
 const list=p.getByRole("listbox"),options=list.getByRole("option");
 await list.waitFor();assert.equal(await options.count(),2);
 await p.locator(".ap-form").evaluate(el=>{
  const nodes=[el,...el.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
  nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*2+"px","important"));
 });
 const geometry=()=>options.evaluateAll(els=>els.map(el=>{
  const r=el.getBoundingClientRect(),list=el.parentElement,b=list.getBoundingClientRect(),pane=el.closest(".ap-scroll").getBoundingClientRect();
  const content=el.lastElementChild.firstChild,range=document.createRange();range.setStart(content,content.length-3);range.setEnd(content,content.length);const g=range.getBoundingClientRect();
  return {id:el.dataset.member,rowBottom:r.bottom,textBottom:el.lastElementChild.getBoundingClientRect().bottom,glyphTop:g.top,glyphBottom:g.bottom,
   listTop:b.top,listBottom:b.bottom,paneTop:pane.top,paneBottom:pane.bottom,scroll:list.scrollTop,max:list.scrollHeight-list.clientHeight,
   hit:el.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))};
 }));
 const readable=r=>r.hit&&r.glyphTop>=Math.max(0,r.listTop,r.paneTop)&&r.glyphBottom<=Math.min(220,r.listBottom,r.paneBottom);
 await input.press("ArrowDown");assert.equal(await options.first().getAttribute("aria-selected"),"true");
 for(let i=0;i<8&&!readable((await geometry())[0]);i++)await input.press("PageDown");
 const first=await geometry();assert.ok(readable(first[0])&&first[0].textBottom<=first[0].rowBottom,JSON.stringify(first));
 for(let i=0;i<8&&(await geometry())[0].scroll>6;i++)await input.press("PageUp");
 const earlier=(await geometry())[0];assert.ok(earlier.scroll<=6&&!readable(earlier),JSON.stringify(earlier));
 const b=await list.boundingBox(),delta=Math.ceil(earlier.glyphBottom-Math.min(220,earlier.listBottom,earlier.paneBottom)+3);
 await p.mouse.move(b.x+b.width/2,b.y+b.height/2);await p.mouse.wheel(0,delta);
 await p.waitForFunction(y=>document.querySelector(".ap-member-options").scrollTop>y,earlier.scroll);
 for(let i=0;i<20&&!readable((await geometry())[0]);i++)await p.waitForTimeout(25);
 const wheeled=(await geometry())[0];assert.ok(readable(wheeled),JSON.stringify(wheeled));
 assert.equal(await options.first().getAttribute("aria-selected"),"true");
 await input.press("ArrowDown");assert.equal(await options.last().getAttribute("aria-selected"),"true");
 for(let i=0;i<8&&!readable((await geometry())[1]);i++)await input.press("PageDown");
 const second=await geometry();assert.ok(readable(second[1])&&second[1].textBottom<=second[1].rowBottom,JSON.stringify(second));
 await input.press("Enter");await list.waitFor({state:"hidden"});assert.equal(await input.inputValue(),"education-curriculum-research-002");
 assert.ok(await input.evaluate(async e=>e===document.activeElement&&(await import("/ui.js")).elementPlacement(e).full));
 assert.deepEqual(await calls(p,"call"),[]);
});

for(const width of [320,1180])test("App pin has an unambiguous dynamic action name at "+width,async t=>{
 const p=await mount(t,width);
 await p.evaluate(()=>fx.open());
 const check=async pinned=>{
  const name=pinned?"Unpin app":"Pin app",control=button(p,name);
  await control.waitFor();
  assert.equal(await control.getAttribute("aria-pressed"),null,"A changing action label is not a pressed toggle");
  assert.doesNotMatch(await control.ariaSnapshot(),/\[pressed(?:=[^\]]+)?\]/);
  assert.equal(await control.getAttribute("data-panel-control"),pinned?"unpin":"pin");
  assert.equal(await control.getAttribute("title"),name);
  return control;
 };
 let pin=await check(false);await pin.press("Enter");
 pin=await check(true);await pin.press("Space");
 await check(false);
 assert.deepEqual((await calls(p,"preferences")).map(r=>r.pinned),[true,false]);
 assert.deepEqual(await calls(p,"call"),[]);
});

for(const width of [320,1180])for(const mode of ["collision","ordinary"])
test("Native operation review again retains selected exact identity · "+width+" "+mode,async t=>{
  const p=await mount(t,width,760);
  await p.evaluate(mode=>{
    const first={...fx.change,name:"reserve_a"},second={...fx.change,name:"reserve_b"};
    fx.tools=mode==="collision"?[first,second,fx.read]:[second,fx.read];
    fx.hook=d=>{
      // Drop the original request at the local fixture boundary. Never
      // dispatch to a handler, retain a receipt, or accept a replay.
      if(d.action==="call"){
        if(fx.original)throw Error("Unexpected second request");
        fx.original=structuredClone(d);
        throw Error("Connection lost");
      }
      if(d.action==="receipt")return {item:{app:d.app,revision:d.revision,request_id:d.request_id,
        state:"not_recorded",native:true,present:false}};
    };
    fx.open();
  },mode);
  const panel=p.locator(".apps-host"),mark=panel.locator("form .ap-operation-key");
  const target=panel.getByRole("button",{name:"Change · Recent sign-in Reserve equipment Request a booking that your team can see."+(mode==="collision"?" reserve_b":""),exact:true});
  await target.press("Enter");
  await p.getByLabel("Item",{exact:true}).fill("Fictional item");
  const identity=async()=>({mark:await mark.count()?await mark.textContent():null,visible:await mark.count()?await mark.isVisible():false,
    ax:await panel.locator("form").ariaSnapshot()});
  const opened=await identity();
  await click(p,"Review change");await button(p,"Confirm change").waitFor();
  const review=await identity();
  const args=await p.locator(".ap-review dd").allTextContents();
  await click(p,"Confirm change");
  await text(p,"Unconfirmed").waitFor();await click(p,"Check receipt");
  await button(p,"Review again").press("Enter");await button(p,"Confirm change").waitFor();
  const recovery=await identity();
  console.log("REVIEW_OPERATION_IDENTITY",JSON.stringify({width,mode,opened,review,recovery,args}));
  const expected=mode==="collision"?"reserve_b":null;
  assert.deepEqual([opened.mark,review.mark,recovery.mark],[expected,expected,expected]);
  for(const r of [opened,review,recovery]){
    assert.equal(r.visible,Boolean(expected));
    if(expected)assert.ok(r.ax.includes(expected));
    else assert.ok(!r.ax.includes("reserve_b"));
  }
  assert.deepEqual(await p.locator(".ap-review dd").allTextContents(),args);
  const requests=await calls(p,"call");assert.equal(requests.length,1);
  assert.equal(requests[0].tool,"reserve_b");assert.equal(requests[0].version,"2");
  assert.deepEqual(requests[0].arguments,{item:"Fictional item",extra:0,priority:false});
  assert.deepEqual((await calls(p,"receipt")).map(r=>r.request_id),[requests[0].request_id]);
  assert.deepEqual((await calls(p,"describe")).map(r=>r.tool),Array(3).fill("reserve_b"));
  assert.equal(await p.evaluate(()=>fx.receipts.size),0);
  assert.equal((await calls(p,"preferences")).length,0);
  assert.equal((await calls(p,"cancel_pending")).length,0);
});

for(const width of [320,1180])test("Native member references · selected duplicate display identity "+width,async t=>{
 const p=await mount(t,width,640);
 // Current member IDs are member- plus 32 hex digits. Both names are
 // independently valid in the roster: Braille blank is printable and is
 // not Python whitespace, whereas the UI deliberately treats it as blank.
 const ids=["member-"+"a".repeat(31)+"1","member-"+"a".repeat(31)+"2"];
 await p.evaluate(ids=>{
   fx.read.native=true;fx.read.inputSchema={type:"object",required:["recipient"],properties:{
     recipient:{type:"string",title:"Recipient","x-studio-picker":"member"}}};
   fx.people=ids.map((id,i)=>({id,name:i?"Cora⠀Rivera":"Cora Rivera",role:"Researcher",sector:"engineering"}));fx.open();
 },ids);
 await text(p,"Check availability").click();
 if(width===320)await p.addStyleTag({content:".ap-member-selected,.ap-field input{font-size:39px!important}"});
 const input=p.getByRole("combobox",{name:"Recipient"}),status=p.locator(".ap-member-selected"),observed=[];
 for(const [i,id] of ids.entries()){
   await input.fill("Cora");const list=p.getByRole("listbox");await list.waitFor();
   assert.equal(await list.getByRole("option").count(),2);
   for(let j=0;j<=i;j++)await input.press("ArrowDown");
   await input.press("Enter");assert.equal(await input.inputValue(),id);
   await list.waitFor({state:"hidden"});
   const summary=await status.innerText();
   const geometry=await input.evaluate(el=>{
     const style=getComputedStyle(el),canvas=document.createElement("canvas"),ctx=canvas.getContext("2d");
     ctx.font=style.font;return {field:el.clientWidth,text:ctx.measureText(el.value).width};
   });
   const wrap=await status.evaluate(e=>{
     const r=e.getBoundingClientRect(),text=e.firstChild,range=document.createRange();range.selectNodeContents(text);
     return {all:[...range.getClientRects()].every(x=>x.left>=r.left-1&&x.right<=r.right+1),width:e.clientWidth,scroll:e.scrollWidth};
   });
   const relation=await input.evaluate(el=>document.getElementById(el.getAttribute("aria-describedby"))?.textContent);
   const statusSnapshot=await status.ariaSnapshot(),engine=p.context().browser().browserType().name();
   let native;
   // Chromium can inspect the computed native accessible description via
   // CDP; WebKit exposes the actual visible status and its exact relation.
   if(engine==="chromium"){
     const cdp=await p.context().newCDPSession(p);const {root}=await cdp.send("DOM.getDocument");
     const {nodeId}=await cdp.send("DOM.querySelector",{nodeId:root.nodeId,selector:'input[role="combobox"]'});
     const {nodes}=await cdp.send("Accessibility.getPartialAXTree",{nodeId,fetchRelatives:false});
     native=nodes[0].description?.value;await cdp.detach();
   }else assert.equal(engine,"webkit");
   observed.push({id,summary,geometry,wrap,native,relation,statusSnapshot,engine});
 }
 console.log("SELECTED_MEMBER_DESTINATION",JSON.stringify({width,observed}));
 assert.deepEqual(await calls(p,"call"),[]);
 for(const row of observed){
   assert.ok(row.summary.includes(row.id)&&row.relation===row.summary&&row.statusSnapshot.includes(row.id));
   if(row.engine==="chromium")assert.ok(row.native?.includes(row.id));
   assert.ok(row.wrap.all&&row.wrap.scroll<=row.wrap.width+1);
   if(width===320)assert.ok(row.geometry.text>row.geometry.field);
 }
 // The same exact selection loses an unnecessary marker when the duplicate
 // is retired, without changing value or issuing an operation.
 await p.evaluate(id=>{fx.people=fx.people.filter(person=>person.id===id);fx.panel.refreshMembers();},ids[1]);
 assert.equal(await input.inputValue(),ids[1]);assert.equal((await status.innerText()).includes(ids[1]),false);
 assert.deepEqual(await calls(p,"call"),[]);
});

// An explicit denial of the next Shared page retires the same chat's
// previous projection even before a separate conversation refresh.
for(const width of [320,1180])for(const denial of [401,403,503])for(const parked of ["row","search","pager"])
test("Shared chat page read denial retires only unauthorized projection "+width+" "+denial+" "+parked,async t=>{
 const p=await mount(t,width,640,true);
 await p.evaluate(()=>{
   const card=(event,summary)=>({event,mode:"snapshot",name:"Fictional results",summary,author:"Private author",audience:"Private audience"});
   fx.hook=d=>{
     if(d.action!=="shared")return;
     if(!d.cursor)return {items:[card(94,"Private page one")],next:94};
     if(d.cursor===94)return {items:[card(93,"Private page two")],next:93};
     if(d.cursor===93)return new Promise((resolve,reject)=>fx.denyPage=reject);
     throw Error("Unexpected cursor");
   };
   fx.panel.shared();
 });
 const host=p.locator(".ap-panel"),one=host.locator('.ap-row[data-return-key="94"]'),two=host.locator('.ap-row[data-return-key="93"]'),more=button(p,"Show more"),search=p.getByLabel("Search shared items");
 await one.waitFor();await more.click();await two.waitFor();
 const previous=await one.elementHandle(),older=await two.elementHandle();
 // Start from the real focused pager and keep the older conversation
 // authorization projection unchanged until the independent read returns.
 await more.focus();await more.press("Enter");await p.waitForFunction(()=>!!fx.denyPage);
 if(parked==="row")await two.focus();
 if(parked==="search"){await search.focus();await search.evaluate(e=>e.setSelectionRange(0,0));}
 const focused=parked==="row"?two:parked==="search"?search:host.locator("[role=status][tabindex='-1']");
 assert.ok(await focused.evaluate(e=>document.activeElement===e));
 await p.evaluate(status=>fx.denyPage(Object.assign(Error("Fictional read unavailable"),{status})),denial);
 const retry=button(p,"Try again");await retry.waitFor();
 const retire=denial!==503;
 assert.equal(await host.locator(".ap-row").count(),retire?0:2);
 assert.equal(await previous.evaluate(e=>e.isConnected),!retire);
 assert.equal(await older.evaluate(e=>e.isConnected),!retire);
 assert.equal(await more.isVisible(),!retire);
 if(retire)assert.doesNotMatch(await host.innerText(),/Private page|Private author|Private audience/);
 if(parked==="search")assert.ok(await search.evaluate(e=>document.activeElement===e&&e.selectionStart===0&&e.selectionEnd===0));
 else if(parked==="pager"||retire)assert.ok(await retry.evaluate(e=>document.activeElement===e));
 else assert.ok(await two.evaluate(e=>document.activeElement===e));
 await p.evaluate(retire=>{
   fx.hook=d=>{
     if(d.action!=="shared")return;
     if(d.cursor!==(retire?0:93))throw Error("Wrong recovery cursor");
     return {items:[{event:95,mode:"snapshot",name:"Fictional recovery",summary:"Current authorized",author:"Current author",audience:"Current audience"}],next:null};
   };
 },retire);
 await retry.focus();await retry.press("Enter");
 const fresh=host.locator('.ap-row[data-return-key="95"]');await fresh.waitFor();
 assert.equal(await host.locator(".ap-row").count(),retire?1:3);
 assert.deepEqual((await calls(p,"shared")).map(d=>[d.cursor,d.destination]),[0,94,93,retire?0:93].map(c=>[c,{thread:"group:2",root:77}]));
 assert.ok((await p.evaluate(()=>fx.calls)).every(d=>d.action==="shared"));
});

for(const width of [320,1180])test("Private native saved receipt still describes status-only current view "+width,async t=>{
 const p=await mount(t,width,640),id="a".repeat(32);
 await p.evaluate(id=>{fx.receipts.set(id,{app:fx.app.id,revision:fx.app.revision,request_id:id,native:true,present:false,effect:"read",tool:fx.read.name,version:fx.read.version,updated:1800000000,state:"succeeded",summary:"Request processed."});fx.open();},id);
 await click(p,"My receipts");const selected=p.locator('.ap-row[data-return-key="'+id+'"]');await selected.press("Enter");await p.getByText("Private receipt",{exact:true}).waitFor();
 const visible=await p.innerText(".ap-panel");assert.match(visible,/This receipt contains status only. Open a fresh view for current details./);assert.doesNotMatch(visible,/Saved result/);
 await click(p,"Back");await selected.waitFor();assert.deepEqual((await calls(p,"receipt")).map(d=>d.request_id),[id]);assert.deepEqual(await calls(p,"call"),[]);
});

for(const width of [320,1180])test("Native Knowledge blank board title preserves evidence and exact selection "+width,async t=>{
 const p=await mount(t,width,760);
 await p.evaluate(()=>{
   const {app,read}=fx;app.id="studio.knowledge";app.name="Knowledge";
   const open={...read,name:"open_reference",title:"Open a reference",version:"3",
     inputSchema:{type:"object",properties:{query:{type:"string"}},required:["query"]}};
   read.name="search";read.title="Search Knowledge";fx.tools=[read,open];
   const item={kind:"method",key:"method:111",title:"\u2800\n\u200b",summary:"Check release notes.",byline:"Sam Ray",
     scope:"Studio",timestamp:1800000000,source:"Docs",task_key:"peer:1",status:"checked",published:false};
   fx.page={items:[{...item,kind:"note",key:"note:112",title:"Note"},item],total:2,before:"",disputed:0};
   fx.detail={...item,body:item.summary,version:"1",revision:1,checked:"",example:"",evidence:[],
     checks:2,uses:0,local_checks:0,local_uses:0,author:"sam",citation:"method:111 · \u2800 \u200b · Revision 1"};
   fx.hook=d=>{
     if(d.action!=="call")return;
     const record={app:app.id,revision:app.revision,request_id:d.request_id,native:true,present:false,effect:"read",
       version:d.version,tool:d.tool,updated:1800000000,state:"succeeded",timestamps:["timestamp"]};
     if(d.tool===open.name)return {item:{...record,summary:item.title+" · "+item.status,data:fx.detail}};
     const actions=fx.page.items.map(({key,title},row)=>({tool:{name:open.name,title:open.title,version:open.version,effect:"read",fresh:false},
       label:"Open reference",target:title.replace(/\s+/g," ")+" · "+key,arguments:{query:key},row,group:"items"}));
     return {item:{...record,summary:"References found · 2",data:fx.page,actions}};
   };
   fx.open();
 });
 await text(p,"Search Knowledge").click();await click(p,"View privately");
 const rows=p.locator(".ap-records>li");await rows.first().waitFor();
 assert.deepEqual(await rows.locator("h4").allTextContents(),["Note","Note"]);
 for(const [i,key] of ["note:112","method:111"].entries()){
   assert.match(await rows.nth(i).innerText(),/Checked by another operator/);
   assert.equal(await rows.nth(i).locator("summary").getAttribute("aria-label"),"Details · Note · "+key);
 }
 await text(p,"View JSON").click();assert.deepEqual(JSON.parse(await p.locator(".ap-json pre").innerText()),await p.evaluate(()=>fx.page));
 await rows.nth(1).getByRole("button",{name:/^Open reference/}).click();await p.locator(".ap-article").waitFor();
 assert.equal(await p.locator(".ap-answer").textContent(),"Note");
 assert.match(await p.locator(".ap-article").innerText(),/Checked by another operator/);
 await text(p,"View JSON").click();assert.deepEqual(JSON.parse(await p.locator(".ap-json pre").innerText()),await p.evaluate(()=>fx.detail));
 assert.deepEqual((await calls(p,"call")).map(d=>[d.tool,d.arguments]),[["search",{}],["open_reference",{query:"method:111"}]]);
});

for(const width of [360,1180])for(const id of ["updates","shared","directory","search","manage","planner"])
test("Back returns to the configured app even when a panel control has its ID "+width+" "+id,async t=>{
  const p=await mount(t,width,760);
  await p.evaluate(id=>{
    const app={...fx.app,id,native:false,provider:"Workshop",name:"Project planner"};
    fx.items=[app];
    fx.hook=d=>d.action==="catalog"?{items:fx.items,next:null,pins:[],discover:true,manage:true}:null;
    fx.panel.open();
  },id);
  const row=p.locator(".ap-list>.ap-row").filter({hasText:"Project planner"});
  await row.waitFor();
  assert.deepEqual(await p.locator(".ap-segment").allTextContents(),["Browse","Shared","Updates"]);
  await p.locator(".ap-manage").waitFor();
  await p.locator(".ap-search input").waitFor();
  await row.click();
  await p.locator(".ap-operation-row").first().waitFor();
  await click(p,"Back");await row.waitFor();
  assert.ok(await row.evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Enter");
  await p.locator(".ap-operation-row").first().waitFor();
  assert.deepEqual((await calls(p,"tools")).map(d=>d.app),[id,id]);
  await p.evaluate(()=>{fx.items=[{...fx.items[0],id:"archive",name:"Archive"}];});
  await click(p,"Back");await text(p,"Archive").waitFor();
  assert.ok(await p.locator(".ap-heading").evaluate(el=>el===document.activeElement));
  assert.ok(await p.evaluate(()=>fx.calls.every(d=>["catalog","tools"].includes(d.action))));
});
