// Native Apps panel in a minimal shell. All requests are intercepted locally.
const {after,before,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
const site="https://panel.example.invalid";
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());

async function mount(t,width=390,height=844,{guest=false}={}){
  const page=await browser.newPage({viewport:{width,height},hasTouch:width<600,offline:true,serviceWorkers:"block"});
  page.setDefaultTimeout(3000);
  const errors=[];
  page.on("pageerror",e=>errors.push(e.message));
  t.after(async()=>{await page.close();assert.deepEqual(errors,[]);});
  await page.route("**/*",route=>{
    const url=new URL(route.request().url());
    if(url.origin===site&&url.pathname==="/")return route.fulfill({contentType:"text/html",body:
      '<!doctype html><meta charset="utf-8"><link rel=stylesheet href="/style.css"><link rel=stylesheet href="/participants.css">'+
      '<link rel=stylesheet href="/apps.css"><link rel=stylesheet href="/shell.css">'+
      '<div id="'+(guest?"participant-home":"detail")+'"><div id="chat"></div><div class="apps-host" hidden></div></div>'});
    if(url.origin===site&&url.pathname==="/shell.css")return route.fulfill({contentType:"text/css",body:
      '.apps-host{height:100dvh;width:min(100%,420px);margin:auto}.apps-host.full{width:100%}@media(max-width:600px){.apps-host{width:100%}}'+
      '#chat{max-width:520px;margin:auto;padding:10px}#chat:empty{display:none}'});
    if(url.origin===site&&/^\/(style.css|participants.css|apps.css|ui.js|apps.js)$/.test(url.pathname))
      return route.fulfill({path:path.join(__dirname,"../portal",url.pathname)});
    errors.push(url.href);return route.abort();
  });
  await page.goto(site+"/");
  await page.evaluate(async()=>{
    const {createApps}=await import("/apps.js");
    const root=document.querySelector(".apps-host");
    const app={id:"build",revision:"r1",name:"Build status",provider:"Workshop",description:"Find a build and inspect checks.",
      enabled:true,pinned:false,subscribed:false,permissions:{invoke:true,present:true,subscribe:true}};
    const tool={name:"build_status",title:"Check build status",description:"Inspect checks and available release windows.",
      version:"v1",present:true,inputSchema:{type:"object",required:["build"],properties:{
        build:{type:"string",title:"Build"},days:{type:"integer",enum:[7,30],title:"Days",default:7}}}};
    const destination={thread:"group:12",root:93};
    const ctx={epoch:1,destination,label:"Release thread"};
    const options=["Tuesday morning","Thursday afternoon","Next Monday"];
    const records=new Map(),writes=new Map();
    const f=window.fx={app,tool,ctx,records,writes,calls:[],shared:[],changed:[],pins:[],lost:"",state:"succeeded"};
    const base=data=>{
      const {action,request_id}=data;
      if(action==="catalog")return {items:[app],next:null,pins:app.pinned?[app]:[]};
      if(action==="preferences"){
        for(const k of ["enabled","pinned","subscribed"])if(k in data)app[k]=data[k];
        if(!app.enabled)app.pinned=app.subscribed=false;
        return {item:app};
      }
      if(action==="tools")return {items:[tool],next:null};
      if(action==="describe")return {item:tool};
      if(action==="call"){
        const {build,days}=data.arguments;
        const result={app:app.id,revision:app.revision,tool:data.tool,version:data.version,state:f.state,
          summary:"Build "+build+" passed over "+days+" days.",updated:1800000000,request_id,
          data:{build,days,release_windows:options},present:tool.present};
        records.set(request_id,result);
        return {item:result};
      }
      if(action==="receipt")return {item:records.get(request_id)};
      if(action==="results")return {items:[...records.values()],next:null};
      if(action==="preview")return {audience:"Release · Thread #93 · 6 members",stamp:"audience",choices:options,title:records.get(data.source).summary};
      if(action==="shared")return {items:f.shared,next:null};
      if(action==="updates")return {items:f.shared,after:12,more:false};
      if(writes.has(request_id))return {item:writes.get(request_id)};
      if(action==="share"){
        const {summary,data:result}=records.get(data.source);
        const card={event:8,app:app.id,revision:app.revision,name:app.name,provider:app.provider,author:"Alma",
          summary,mode:data.mode,data:result,updated:1800000000,destination,audience:"Release · Thread #93 · 6 members",stamp:"v0"};
        if(data.mode==="live")Object.assign(card,{choices:options,counts:[0,0,0],choice:null});
        f.shared.push(card);writes.set(request_id,card);return {item:card};
      }
      if(action==="vote"){
        const card=f.shared.find(c=>c.event===data.event);
        card.choice=data.choice;card.stamp+="1";card.counts=options.map((_,i)=>+(i===data.choice));
        writes.set(request_id,card);return {item:card};
      }
      throw Error("Unexpected action "+action);
    };
    const host={root,origin:()=>structuredClone(ctx),current:o=>ctx.epoch===o.epoch,
      show:full=>{root.hidden=false;root.classList.toggle("full",full);},
      hide:()=>{root.hidden=true;},pins:items=>f.pins=items,changed:c=>f.changed.push(c),
      api:async data=>{
        f.calls.push(structuredClone(data));
        const result=structuredClone(await (f.hook?.(data)??base(data)));
        if(data.action===f.lost){f.lost="";throw Error("Connection lost");}
        return result;
      }};
    f.panel=createApps(host);
    f.open=()=>f.panel.open(structuredClone(app));
  });
  return page;
}
const byName=(p,name)=>p.getByRole("button",{name,exact:true});
const click=(p,name)=>byName(p,name).click();
const calls=(p,action)=>p.evaluate(a=>fx.calls.filter(d=>d.action===a),action);
async function fill(p){
  await p.getByLabel("Build",{exact:true}).fill("735");
  await p.getByLabel("Days",{exact:true}).selectOption({label:"30"});
}
for(const dir of ["ltr","rtl"])test("Long selected label stays in the panel at 3x · "+dir,async t=>{
  const p=await mount(t,320,640);
  const regions=["Monthly reporting bundle · Northern region","Monthly reporting bundle · Southern region"];
  await p.evaluate(({dir,regions})=>{
    document.documentElement.dir=dir;
    fx.tool.inputSchema.properties.region={title:"Region",type:"string",enum:regions};
    fx.open();
  },{dir,regions});
  await fill(p);
  const select=p.getByLabel("Region",{exact:true});
  await select.selectOption("1");
  await p.evaluate(async()=>{
    const fields=[...document.querySelectorAll(".ap-field,.ap-field *")];
    const sizes=fields.map(e=>parseFloat(getComputedStyle(e).fontSize));
    fields.forEach((e,i)=>e.style.setProperty("font-size",3*sizes[i]+"px","important"));
    await document.fonts.ready;
    await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
  });
  const view=await select.evaluate(e=>{
    const reader=e.closest(".ap-scroll"),label=e.parentElement.querySelector(".ap-exact-choice");
    return {index:e.value,selected:label.innerText,overflow:reader.scrollWidth-reader.clientWidth,
      labelOverflow:label.scrollWidth-label.clientWidth};
  });
  assert.equal(view.index,"1");assert.ok(view.selected.includes(regions[1]));
  assert.ok(view.overflow<=1&&view.labelOverflow<=1,JSON.stringify(view));
});
async function inspect(p,tag){
  const clipping=await p.evaluate(()=>{
    const panel=document.querySelector(".ap-panel");
    return [panel,...panel.querySelectorAll(".ap-scroll,.ap-content,:is(button,[role=button]):not([hidden]),input,select")]
      .filter(el=>el.clientWidth&&el.scrollWidth>el.clientWidth+1).map(el=>el.className);
  });
  assert.deepEqual(clipping,[]);
  if(process.env.STUDIO_TEST_SHOTS)await p.screenshot({path:path.join(process.env.STUDIO_TEST_SHOTS,tag+".png")});
}

for(const [w,h] of [[320,568],[390,844],[568,320],[880,760],[1320,856]]){
  test("Private run, audience, sharing and live change at "+w,async t=>{
    const p=await mount(t,w,h,{guest:w===390||w===880});
    await p.evaluate(()=>fx.panel.open());
    await p.getByText("Build status",{exact:true}).waitFor();
    await inspect(p,"apps-browse-"+w);
    await p.locator(".ap-row").click();
    await fill(p);
    await inspect(p,"apps-input-"+w);
    await click(p,"Expand app");
    assert.equal(await p.getByLabel("Build",{exact:true}).inputValue(),"735");
    await click(p,"Return to panel");
    await click(p,"Run privately");
    await p.getByText("Only you in Studio").waitFor();
    await inspect(p,"apps-result-"+w);
    const [run]=await calls(p,"call");
    assert.match(run.request_id,/^[a-zA-Z0-9_-]{16,80}$/);
    assert.deepEqual(run,{action:"call",app:"build",revision:"r1",tool:"build_status",version:"v1",
      arguments:{build:"735",days:30},request_id:run.request_id});
    await click(p,"Share…");
    await p.getByText("Release · Thread #93 · 6 members",{exact:true}).waitFor();
    await click(p,"Live poll");
    await inspect(p,"apps-preview-"+w);
    assert.equal((await calls(p,"share")).length,0);
    await click(p,"Share live poll");
    await p.getByText("Shared in chat",{exact:true}).waitFor();
    assert.deepEqual((await calls(p,"share"))[0].destination,{thread:"group:12",root:93});
    await p.getByRole("button",{name:/Tuesday morning/}).click();
    await p.locator(".ap-choice[aria-pressed=true]").waitFor();
    await inspect(p,"apps-vote-"+w);
    assert.equal((await calls(p,"vote"))[0].choice,0);
    await p.getByRole("button",{name:/Tuesday morning/}).click();
    assert.equal((await calls(p,"vote"))[1].choice,null);
    assert.equal((await calls(p,"share")).length,1);
    assert.equal((await calls(p,"call")).length,1);
    assert.equal(await p.evaluate(()=>fx.shared.length),1);
  });
}

for(const [width,dir,choices,labels] of [
  [320,"ltr",["Approve now","Approve  now","Ordinary"],["Approve now · Option 1","Approve  now · Option 2","Ordinary"]],
  [1180,"rtl",["Café","Cafe\u0301","Café · Option 1"],["Café · Option 1","Cafe\u0301 · Option 2","Café · Option 1 · Option 3"]],
  [320,"rtl",["\u2800","Proceed","Option 1"],["Option 1","Proceed","Option 1 · Option 3"]]
])test("Live poll keeps coincident choice labels distinguishable at "+width+" "+dir,async t=>{
  const p=await mount(t,width,844,{guest:dir==="rtl"});
  await p.evaluate(({choices,dir})=>{
    document.documentElement.dir=dir;
    const slot=document.querySelector("#chat"),card={event:89,app:"build",revision:"r1",name:"Updates",
      provider:"Workshop",author:"Ari",mode:"live",summary:"Pick one",destination:fx.ctx.destination,
      audience:"Release · 6 members",stamp:"s1",updated:1800000000,choices,counts:choices.map(()=>0),choice:null};
    fx.shared=[card];fx.panel.card(slot,structuredClone(card));
    fx.hook=d=>d.action==="vote"?new Promise(done=>{
      fx.finish=()=>{
        const item={...fx.shared[0],choice:d.choice,stamp:d.stamp+"1",counts:choices.map((_,i)=>+(i===d.choice))};
        fx.shared=[item];done({item});
      };
    }):undefined;
  },{choices,dir});
  const chat=p.locator("#chat"),detail=p.locator(".apps-host"),source="Workshop · build";
  const control=(surface,label,n=0,selected=false)=>
    surface.getByRole("button",{name:label+" · "+n+" votes · "+(selected?"Withdraw vote":"Vote")+" · "+source+" · Message #89",exact:true});
  const assertLabels=async(surface,selected=null)=>{
    assert.deepEqual(await surface.locator(".ap-choice > span").allTextContents(),labels);
    for(const [i,label] of labels.entries())
      assert.equal(await control(surface,label,+(selected===i),selected===i).count(),1);
  };
  await assertLabels(chat);
  await click(p,"Open");
  await detail.locator(".ap-choice").first().waitFor();
  await assertLabels(detail);
  const second=control(detail,labels[1]);
  await second.focus();await p.keyboard.press("Enter");
  await chat.getByText("Saving vote…").waitFor();
  assert.deepEqual((await calls(p,"vote")).map(v=>[v.choice,v.stamp]),[[1,"s1"]]);
  await p.evaluate(()=>fx.finish());
  await control(detail,labels[1],1,true).waitFor();
  await assertLabels(chat,1);await assertLabels(detail,1);
  assert.deepEqual(await p.evaluate(()=>fx.shared[0].choices),choices);
  await control(detail,labels[1],1,true).click();
  await chat.getByText("Saving vote…").waitFor();
  assert.deepEqual((await calls(p,"vote")).map(v=>[v.choice,v.stamp]),[[1,"s1"],[null,"s11"]]);
  await p.evaluate(()=>fx.finish());await control(detail,labels[1]).waitFor();
  await assertLabels(chat);await assertLabels(detail);
  assert.equal((await calls(p,"call")).length,0);
});

test("Per-person preferences, following and unpinning stay separate from use",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{fx.app.enabled=false;fx.open();});
  await byName(p,"Enable app").waitFor();
  assert.equal((await calls(p,"tools")).length,0);
  await click(p,"Enable app");
  await fill(p);
  await click(p,"Pin app");
  await byName(p,"Unpin app").waitFor();
  assert.equal(await p.evaluate(()=>fx.pins[0].provider),"Workshop");
  await click(p,"Unpin app");
  await p.locator("summary").click();
  await click(p,"Follow updates");
  await byName(p,"Unfollow updates").waitFor();
  assert.equal(await p.getByLabel("Build",{exact:true}).inputValue(),"735");
  assert.deepEqual(await p.evaluate(()=>[fx.app.enabled,fx.app.pinned,fx.app.subscribed]),[true,false,true]);
  await click(p,"Disable app");
  await byName(p,"Enable app").waitFor();
  assert.deepEqual(await p.evaluate(()=>[fx.app.enabled,fx.app.pinned,fx.app.subscribed]),[false,false,false]);
  await click(p,"Enable app");
  await byName(p,"Run privately").waitFor();
  assert.equal(await p.getByLabel("Build",{exact:true}).inputValue(),"");
  assert.equal((await calls(p,"call")).length,0);
});

test("Optional fields omit unset values and keep false, zero and numeric enums typed",async t=>{
  const p=await mount(t,320);
  await p.evaluate(()=>{
    Object.assign(fx.tool.inputSchema.properties,{
      offset:{type:"integer",minimum:0},draft:{type:"boolean"},limit:{type:"integer"},
      owner:{anyOf:[{type:"string"},{type:"null"}]},advanced:{type:"object"}
    });
    fx.open();
  });
  await fill(p);
  await p.getByLabel("Offset",{exact:true}).fill("0");
  await p.getByLabel("Draft",{exact:true}).selectOption({label:"false"});
  await p.getByLabel("Owner",{exact:true}).fill("Ari");
  await click(p,"Run privately");
  const [run]=await calls(p,"call");
  assert.deepEqual(run.arguments,{build:"735",days:30,offset:0,draft:false,owner:"Ari"});
  await p.evaluate(()=>{fx.tool.inputSchema.required.push("advanced");fx.open();});
  await p.getByText(/can’t display yet/).waitFor();
  assert.equal(await byName(p,"Run privately").count(),0);
});

test("Lost provider reply checks its exact receipt, lost share and vote retry only the original IDs",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{fx.lost="call";fx.open();});
  await fill(p);
  await click(p,"Run privately");
  await p.getByText("Unconfirmed",{exact:true}).waitFor();
  await click(p,"Check receipt");
  await p.getByText("Only you in Studio",{exact:true}).waitFor();
  assert.equal((await calls(p,"receipt"))[0].request_id,(await calls(p,"call"))[0].request_id);
  await click(p,"Share…");
  await click(p,"Live poll");
  await p.evaluate(()=>{fx.lost="share";});
  await click(p,"Share live poll");
  await click(p,"Retry same share");
  await p.getByText("Shared in chat").waitFor();
  await p.evaluate(()=>{fx.lost="vote";});
  await p.getByRole("button",{name:/Thursday afternoon/}).click();
  await click(p,"Retry same vote");
  await p.locator(".ap-choice[aria-pressed=true]").waitFor();
  for(const action of ["vote","share"]){
    const rows=await calls(p,action);
    assert.equal(rows.length,2);
    assert.deepEqual(rows[0],rows[1]);
  }
  assert.deepEqual(await p.evaluate(()=>[fx.shared.length,fx.writes.size]),[1,2]);
  assert.equal((await calls(p,"call")).length,1);
});

test("Snapshot, update feed and shared history stay distinct from private changes",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>fx.open());
  await fill(p);
  await click(p,"Run privately");
  await click(p,"Share…");
  await click(p,"Share snapshot");
  await p.getByText("Shared in chat").waitFor();
  await click(p,"Open app privately");
  await p.getByLabel("Days",{exact:true}).selectOption({label:"7"});
  await click(p,"Run privately");
  await p.getByText("Build 735 passed over 7 days.").waitFor();
  await p.evaluate(()=>fx.panel.shared());
  await p.locator(".ap-row").getByText("Build 735 passed over 30 days.").waitFor();
  await click(p,"Updates");
  await p.locator(".ap-row").getByText("Build 735 passed over 30 days.").waitFor();
  await p.getByLabel("Filter shared updates").fill("unrelated");
  await p.getByText(/No matching updates/).waitFor();
  assert.deepEqual((await calls(p,"updates")),[{action:"updates",after:0}]);
  assert.equal((await calls(p,"call")).length,2);
  assert.equal((await calls(p,"share")).length,1);
  assert.equal((await calls(p,"vote")).length,0);
});

for(const mode of ["current","missing","newer focus"])
test("Back to a shared snapshot restores only its current private opener · "+mode,async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{
    fx.shared=[{event:8,app:fx.app.id,revision:fx.app.revision,name:fx.app.name,provider:fx.app.provider,
      author:"Alma",mode:"snapshot",summary:"Build passed",data:{checks:24},updated:1800000000,
      destination:fx.ctx.destination,audience:"Release thread",stamp:"v0"}];
    fx.panel.shared();
  });
  const open=byName(p,"Open app privately"),close=byName(p,"Close Apps");
  await p.locator('.ap-row[data-return-key="8"]').press("Enter");
  await open.press("Enter");await byName(p,"Run privately").waitFor();
  await p.evaluate(()=>{
    fx.hook=d=>d.action==="shared"?new Promise(resolve=>{fx.resume=items=>resolve({items});}):null;
  });
  await byName(p,"Back").press("Enter");await p.waitForFunction(()=>!!fx.resume);
  if(mode==="newer focus")await close.focus();
  await p.evaluate(missing=>fx.resume(missing?[]:fx.shared),mode==="missing");
  if(mode==="missing"){
    await p.getByText("This shared item is no longer available.",{exact:true}).waitFor();
    assert.equal(await open.count(),0);
  }else await open.waitFor();
  const target=mode==="missing"?p.locator(".ap-heading"):mode==="newer focus"?close:open;
  assert.ok(await target.evaluate(el=>el===document.activeElement));
  assert.deepEqual((await calls(p,"shared")).filter(d=>d.events).map(d=>d.events),[[8],[8]]);
  assert.deepEqual(await calls(p,"call"),[]);
});

test("Read-only fallback is text only, author and audience survive, no background action",async t=>{
  const p=await mount(t,320,568,{guest:true});
  await p.evaluate(()=>{
    const original={event:9,app:"build",name:"Longer installer name".repeat(3),provider:"Cross-tool workshop",author:"Sasha",
      mode:"live",summary:"<img src=bad onerror=alert(1)> Editorial note",destination:fx.ctx.destination,
      audience:"Release · 6 members",stamp:"read-only",updated:1800000000};
    fx.shared=[original];fx.panel.card(document.querySelector("#chat"),original);
  });
  const chat=p.locator("#chat");
  await chat.getByText(/Editorial note/).waitFor();
  assert.match(await chat.innerText(),/Sasha · Release · 6 members/);
  assert.equal(await chat.locator("img").count(),0);
  assert.equal(await p.evaluate(()=>fx.calls.length),0);
  await click(p,"Open");
  await p.locator(".ap-panel").getByText(/Editorial note/).waitFor();
  assert.equal(await byName(p,"Open app privately").count(),0);
  assert.equal(await p.locator(".ap-choice").count(),0);
  assert.deepEqual(await p.evaluate(()=>fx.calls.map(c=>c.action)),["shared"]);
});

test("A changed audience requires a new preview and a deliberate second share",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{fx.open();});
  await fill(p);
  await click(p,"Run privately");await click(p,"Share…");
  await p.evaluate(()=>{
    fx.hook=data=>{
      if(data.action==="share"&&data.stamp==="audience")
        throw Object.assign(Error("Audience changed."),{status:409});
      if(data.action==="preview")return {audience:"Release · 7 members",stamp:"updated",choices:[],title:fx.records.get(data.source).summary};
    };
  });
  await click(p,"Share snapshot");
  await click(p,"Check audience again");
  await p.getByText("Release · 7 members",{exact:true}).waitFor();
  assert.equal((await calls(p,"share")).length,1);
  assert.equal(await p.evaluate(()=>fx.shared.length),0);
  await click(p,"Share snapshot");
  await p.getByText("Shared in chat").waitFor();
  const [first,second]=await calls(p,"share");
  assert.equal(second.stamp,"updated");
  assert.notEqual(first.request_id,second.request_id);
});

test("Late directory responses, pagination and filters never replace newer choices",async t=>{
  const p=await mount(t,390);
  await p.evaluate(()=>{
    fx.hook=d=>{
      if(d.action!=="catalog")return;
      if(d.query==="slow")return new Promise(done=>fx.release=()=>done({items:[{...fx.app,name:"Old app"}],pins:[],next:null}));
      if(d.cursor===21)return {items:[{...fx.app,id:"other",provider:"Another provider"}],next:null,pins:[]};
      return {items:[fx.app],next:21,pins:[]};
    };
    fx.panel.open();
  });
  const search=p.getByLabel("Search apps");
  await search.fill("slow");await search.press("Enter");
  await p.waitForFunction(()=>fx.release!==undefined);
  await search.fill("matching");await search.press("Enter");
  await p.getByLabel("Filter apps").selectOption("enabled");
  await click(p,"Show more");await p.evaluate(()=>fx.release());
  assert.deepEqual(await p.locator(".ap-row strong").allTextContents(),["Build status","Build status"]);
  const more=(await calls(p,"catalog")).at(-1);
  assert.deepEqual([more.query,more.filter,more.cursor],["matching","enabled",21]);
  await p.locator(".ap-row").last().click();
  await p.getByText("Another provider",{exact:true}).waitFor();
  assert.equal((await calls(p,"describe"))[0].app,"other");
  await click(p,"Back");
  await p.locator(".ap-row").nth(1).waitFor();
  assert.equal(await search.inputValue(),"matching");
  assert.equal(await p.getByLabel("Filter apps").inputValue(),"enabled");
  assert.ok(await p.locator(".ap-row").nth(1).evaluate(row=>row===document.activeElement));
  assert.equal(await p.evaluate(()=>document.activeElement.dataset.returnKey),JSON.stringify(["catalog","other"]));
});

test("In-flight calls block double submits, context changes keep later edits and a new session clears drafts",async t=>{
  const p=await mount(t,390);
  await p.evaluate(()=>{
    fx.hook=d=>d.action==="call"?new Promise(done=>fx.release=()=>done({item:{state:"succeeded",summary:"Old answer"}})):null;
    fx.open();
  });
  await fill(p);
  await p.evaluate(()=>{
    const form=document.querySelector(".ap-form");form.requestSubmit();form.requestSubmit();
  });
  assert.equal((await calls(p,"call")).length,1);
  await p.evaluate(()=>{
    fx.panel.close();fx.ctx.epoch++;fx.ctx.destination.root=12;
    fx.tool.name="different";fx.open();
  });
  const input=p.getByLabel("Build",{exact:true});
  await input.fill("Newer value");
  await p.evaluate(()=>{fx.release();});
  assert.equal(await input.inputValue(),"Newer value");
  assert.equal(await p.getByText("Old answer").count(),0);
  await p.evaluate(()=>{fx.panel.clear();fx.ctx.epoch++;fx.open();});
  await byName(p,"Run privately").waitFor();
  assert.equal(await input.inputValue(),"");
});

test("Private result respects grant withdrawal and the receipt stays hidden during recheck",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{fx.tool.present=false;fx.open();});await fill(p);await click(p,"Run privately");
  await p.getByText(/^Build 735 passed/).waitFor();
  assert.equal(await byName(p,"Share…").count(),0);
  await p.evaluate(()=>{
    fx.hook=d=>d.action==="receipt"?new Promise(done=>fx.release=()=>done({item:{
      state:"withheld",summary:"Stale private payload",data:{secret:"hidden"}}})):null;
    fx.panel.refresh();
  });
  await p.waitForFunction(()=>!!fx.release);
  assert.equal(await p.getByText(/^Build 735 passed/).count(),0);
  await p.evaluate(()=>fx.release());
  await p.getByText("Withheld",{exact:true}).waitFor();
  await p.getByText("The result isn’t available. Check the original receipt before taking another action.",{exact:true}).waitFor();
  assert.doesNotMatch(await p.locator(".ap-panel").innerText(),/Stale private payload|hidden/);
  assert.equal((await calls(p,"call")).length,1);
});

test("A hidden view makes no new request and rechecks access before restoring the receipt",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{fx.open();});await fill(p);await click(p,"Run privately");
  await p.getByText(/^Build 735 passed/).waitFor();
  const previous=await p.evaluate(()=>fx.calls.length);
  await p.evaluate(()=>{
    Object.defineProperty(document,"hidden",{get:()=>fx.hidden,configurable:true});
    fx.hidden=true;document.dispatchEvent(new Event("visibilitychange"));
    fx.panel.refresh();
  });
  assert.equal(await p.evaluate(()=>fx.calls.length),previous);
  assert.equal(await p.getByText(/^Build 735 passed/).count(),0);
  await p.evaluate(()=>{
    fx.hook=d=>d.action==="receipt"?{item:{state:"withheld"}}:null;
    fx.hidden=false;document.dispatchEvent(new Event("visibilitychange"));
  });
  await p.getByText("Withheld",{exact:true}).waitFor();
  assert.equal((await calls(p,"call")).length,1);
});

test("Form caret and draft remain scoped across revalidation, pin changes, expansion and room switches",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>fx.open());
  const field=p.getByLabel("Build",{exact:true});
  await field.fill("Get the 735 log");
  await field.evaluate(el=>el.setSelectionRange(3,8,"backward"));
  await p.evaluate(()=>fx.panel.refresh());
  await byName(p,"Run privately").waitFor();
  const selection=()=>field.evaluate(el=>[el.value,el.selectionStart,el.selectionEnd,el.selectionDirection]);
  assert.deepEqual(await selection(),["Get the 735 log",3,8,"backward"]);
  await click(p,"Pin app");await click(p,"Expand app");
  await p.setViewportSize({width:880,height:530});
  await p.evaluate(()=>fx.panel.escape());
  assert.deepEqual(await selection(),["Get the 735 log",3,8,"backward"]);
  await p.evaluate(()=>{fx.panel.close();fx.ctx.destination.root=7;fx.open();});
  await byName(p,"Run privately").waitFor();
  assert.equal(await field.inputValue(),"");
  await p.evaluate(()=>{fx.panel.close();fx.ctx.destination.root=93;fx.open();});
  await byName(p,"Run privately").waitFor();
  assert.equal(await field.inputValue(),"Get the 735 log");
});

test("A detached batch of card mounts keeps every vote connected to the right event",async t=>{
  const p=await mount(t,390);
  await p.evaluate(()=>{
    const fragment=document.createDocumentFragment();
    for(const event of [17,21]){
      const original={event,app:"build",name:"Updates",provider:"Workshop",author:"Ari",
        mode:"live",summary:"Release plan "+event,destination:fx.ctx.destination,
        audience:"Release · 6 members",stamp:"v0",updated:1800000000,
        choices:["Tuesday morning","Thursday afternoon","Next Monday"],counts:[0,0,0],choice:null};
      fx.shared.push(original);
      const slot=document.createElement("div");fragment.append(slot);fx.panel.card(slot,original);
    }
    document.querySelector("#chat").append(fragment);
  });
  await p.locator(".ap-choice").first().click();
  await p.locator(".ap-choice[aria-pressed=true]").waitFor();
  assert.equal((await calls(p,"vote"))[0].event,17);
  assert.equal(await p.locator("[data-app-event='21'] [aria-pressed=true]").count(),0);
});

test("Disable in another tab clears an open form and rechecks without contacting the provider",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>fx.open());await fill(p);
  await p.evaluate(()=>{fx.app.enabled=false;fx.panel.refresh();});
  await byName(p,"Enable app").waitFor();
  assert.equal(await byName(p,"Run privately").count(),0);
  assert.equal((await calls(p,"describe")).length,1);
  assert.equal((await calls(p,"tools")).length,1);
  await click(p,"Enable app");
  await byName(p,"Run privately").waitFor();
  assert.equal(await p.getByLabel("Build",{exact:true}).inputValue(),"");
});

for(const [width,guest] of [[320,false],[1320,true]]){
  test("An app with one operation keeps its settings and private results at "+width,async t=>{
    const p=await mount(t,width,844,{guest});
    await p.evaluate(()=>fx.open());await fill(p);
    const access=p.getByText("Access & updates",{exact:true});
    await access.click();await byName(p,"Disable app").waitFor();
    await access.click();await click(p,"My results");
    await p.getByText("No private results yet.").waitFor();
    await click(p,"Back");await byName(p,"Run privately").waitFor();
    assert.equal(await p.getByLabel("Build",{exact:true}).inputValue(),"735");
    assert.equal(await byName(p,"My results").count(),1);
    assert.equal(await access.count(),1);
    assert.deepEqual(await calls(p,"call"),[]);assert.deepEqual(await calls(p,"preferences"),[]);
  });
}

test("A provider outage leaves local results and personal controls reachable",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{fx.hook=d=>{if(d.action==="tools")throw Object.assign(Error("offline"),{status:409});};fx.open();});
  await byName(p,"Try again").waitFor();
  await click(p,"My results");
  await p.getByText("No private results yet.").waitFor();
  await click(p,"Back");
  await p.locator("summary").click();
  await click(p,"Disable app");
  await byName(p,"Enable app").waitFor();
  assert.equal((await calls(p,"call")).length,0);
});

test("A late vote acknowledgement cannot revive a withdrawn full card",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{
    const slot=document.querySelector("#chat");
    const card={event:19,app:"build",name:"Updates",provider:"Workshop",author:"Ari",
      mode:"live",summary:"Release plan",destination:fx.ctx.destination,
      audience:"Release · 6 members",stamp:"enabled",updated:1800000000,
      choices:["Original restricted choice","Other"],counts:[0,0],choice:null};
    fx.hook=d=>d.action==="vote"?new Promise(done=>fx.release=()=>done({item:{...card,choice:0}})):null;
    fx.panel.card(slot,card);
    fx.revoke=()=>fx.panel.card(slot,{...card,stamp:"disabled",choices:undefined,counts:undefined});
  });
  await p.locator(".ap-choice").first().click();
  await p.evaluate(()=>{fx.revoke();fx.release();});
  await p.getByText("Only the shared summary is available.").waitFor();
  assert.equal(await p.locator(".ap-choice").count(),0);
  assert.doesNotMatch(await p.locator("#chat").innerText(),/restricted choice/);
});

test("Access turnover during a delayed Run uses only the original receipt",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{
    fx.hook=d=>{
      if(d.action==="call")throw Object.assign(Error("Access changed"),{status:409});
      if(d.action==="receipt")return {item:{state:"withheld",summary:"Restricted"}};
    };
    fx.open();
  });
  await fill(p);await click(p,"Run privately");
  await p.getByText("Withheld",{exact:true}).waitFor();
  assert.equal((await calls(p,"receipt"))[0].request_id,(await calls(p,"call"))[0].request_id);
  assert.equal((await calls(p,"call")).length,1);
  assert.doesNotMatch(await p.locator(".ap-panel").innerText(),/Restricted/);
});

test("Long instructions and unsafe integers block submission without truncating text",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{
    fx.tool.inputSchema.properties.build.maxLength=5;
    fx.tool.inputSchema.properties.count={type:"integer"};fx.open();
  });
  await p.getByLabel("Build",{exact:true}).fill("Ready, do not ship.");
  await click(p,"Run privately");
  assert.equal(await p.getByLabel("Build",{exact:true}).inputValue(),"Ready, do not ship.");
  await p.getByLabel("Build",{exact:true}).fill("735");
  await p.getByLabel("Count",{exact:true}).fill("9007199254740993");
  await click(p,"Run privately");
  assert.equal((await calls(p,"call")).length,0);
  await p.getByLabel("Count",{exact:true}).fill("0");await click(p,"Run privately");
  assert.equal((await calls(p,"call"))[0].arguments.count,0);
});

test("Unknown work stays on its own thread while another thread can proceed",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{fx.lost="call";fx.open();});
  await fill(p);await click(p,"Run privately");
  await click(p,"Back");await byName(p,"Check receipt").waitFor();
  assert.equal(await byName(p,"Run privately").isDisabled(),true);
  await p.evaluate(()=>{fx.panel.close();fx.ctx.destination.root=88;fx.open();});
  await byName(p,"Run privately").waitFor();
  assert.equal(await byName(p,"Run privately").isEnabled(),true);
  await p.getByLabel("Build",{exact:true}).fill("764");
  await click(p,"Run privately");
  assert.deepEqual((await calls(p,"call")).map(r=>r.arguments.build),["735","764"]);
  await p.evaluate(()=>{fx.panel.close();fx.ctx.destination.root=93;fx.open();});
  await click(p,"Check receipt");
  await p.getByText("Build 735 passed over 30 days.").waitFor();
  assert.equal((await calls(p,"call")).length,2);
});

test("Inline vote preserves keyboard focus and a delayed reply respects a newer edit",async t=>{
  const p=await mount(t,880);
  await p.evaluate(()=>{
    const slot=document.querySelector("#chat"),input=document.createElement("input");
    input.id="outside";slot.before(input);
    const card={event:11,app:"build",name:"Updates",provider:"Workshop",author:"Ari",
      mode:"live",summary:"Pick one",destination:fx.ctx.destination,audience:"Release · 6 members",
      stamp:"s0",updated:1800000000,choices:["First","Second"],counts:[0,0],choice:null};
    fx.hook=d=>d.action==="vote"?new Promise(done=>fx.release=()=>done({item:{
      ...card,choice:d.choice,stamp:d.request_id,counts:d.choice===0?[1,0]:[0,1]}})):null;
    fx.panel.card(slot,card);
  });
  await p.locator(".ap-choice").first().focus();await p.keyboard.press("Enter");
  await p.getByText(/Saving vote/).waitFor();
  await p.keyboard.press("Enter");
  assert.equal((await calls(p,"vote")).length,1);
  await p.evaluate(()=>fx.release());
  await p.locator(".ap-choice[aria-pressed=true]").waitFor();
  assert.equal(await p.evaluate(()=>document.activeElement.ariaPressed),"true");
  await p.keyboard.press("Tab");await p.keyboard.press("Space");
  await p.getByText(/Saving vote/).waitFor();
  await p.locator("#outside").fill("15");
  await p.evaluate(()=>fx.release());
  await p.keyboard.type("00");
  assert.equal(await p.locator("#outside").inputValue(),"1500");
  assert.equal((await calls(p,"vote")).length,2);
});

async function reviewedShare(t,width,height,dir,focusBeforeResize=false){
  const p=await mount(t,width,640);
  await p.evaluate(()=>fx.open());await fill(p);await click(p,"Run privately");
  const audience="Team archive "+"S".repeat(44)+" · Thread #93 · 6 members";
  await p.evaluate(audience=>{
    fx.hook=d=>d.action==="preview"?{stamp:"review",title:fx.records.get(d.source).summary,choices:[],audience}:undefined;
  },audience);
  await click(p,"Share…");
  const share=byName(p,"Share snapshot");
  await share.waitFor();
  if(focusBeforeResize){
    await share.focus();await p.keyboard.press("Shift+Tab");await p.keyboard.press("Tab");
  }
  await p.setViewportSize({width,height});
  await p.evaluate(dir=>{
    document.documentElement.dir=dir;
    const nodes=[...document.querySelectorAll(".ap-panel,.ap-panel *")];
    const sizes=nodes.map(node=>parseFloat(getComputedStyle(node).fontSize));
    nodes.forEach((node,i)=>node.style.setProperty("font-size",2*sizes[i]+"px","important"));
  },dir);
  const reader=p.locator(".ap-destination");
  assert.equal(await reader.textContent(),"To "+audience);
  return {p,share,reader};
}

for(const [width,height,dir] of [[320,180,"ltr"],[568,240,"rtl"]])
test("Reviewed audience and Share stay reachable at double text size "+dir,async t=>{
  const {p,share,reader}=await reviewedShare(t,width,height,dir);
  await share.focus();await p.keyboard.press("Shift+Tab");
  for(const key of ["Home","End"]){
    await p.keyboard.press(key);
    await p.waitForFunction(end=>{
      const el=document.querySelector(".ap-destination"),text=el.firstChild;
      const range=new Range(),i=end?text.length-1:0;
      range.setStart(text,i);range.setEnd(text,i+1);
      const r=range.getBoundingClientRect(),bar=el.closest(".ap-bar").getBoundingClientRect();
      return document.activeElement===el&&r.top>=bar.top-1&&r.bottom<=bar.bottom+1&&
        el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    },key==="End");
  }
  await p.keyboard.press("Tab");
  assert.ok(await share.evaluate(el=>{
    const r=el.getBoundingClientRect();
    return document.activeElement===el&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  }));
  await p.keyboard.press("Shift+Tab");
  assert.ok(await reader.evaluate(el=>document.activeElement===el));
  assert.equal((await calls(p,"share")).length,0);
});

for(const [width,height,dir] of [[320,180,"ltr"],[1180,260,"rtl"]])
test("Focused Share follows text reflow until the reader scrolls away "+dir,async t=>{
  const {p,share}=await reviewedShare(t,width,height,dir,true);
  const paint=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done()))));
  await paint();
  assert.ok(await share.evaluate(el=>{
    const r=el.getBoundingClientRect(),bar=el.closest(".ap-bar").getBoundingClientRect();
    return document.activeElement===el&&r.top>=bar.top-1&&r.bottom<=bar.bottom+1&&
      el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  }));
  const footer=p.locator(".ap-bar");
  assert.ok(await footer.evaluate(el=>el.scrollTop>0));
  await footer.evaluate(el=>el.scrollTop=0);
  await paint();
  await p.setViewportSize({width,height:height+2});
  await paint();
  assert.equal(await footer.evaluate(el=>el.scrollTop),0);
  assert.ok(await share.evaluate(el=>document.activeElement===el));
  assert.equal((await calls(p,"share")).length,0);
});

test("Reopening a lost share under a different audience never retries the old destination",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>fx.open());await fill(p);
  await click(p,"Run privately");await click(p,"Share…");
  await p.evaluate(()=>{fx.lost="share";});
  await click(p,"Share snapshot");await byName(p,"Retry same share").waitFor();
  await p.evaluate(()=>{
    fx.hook=d=>d.action==="preview"?{stamp:"new",title:fx.records.get(d.source).summary,
      choices:[],audience:"Release · 9 members"}:null;
    fx.panel.refresh();
  });
  await byName(p,"Review a separate post").waitFor();
  assert.equal(await byName(p,"Retry same share").isDisabled(),true);
  await click(p,"Review a separate post");
  await p.getByRole("heading",{name:"Release · 9 members",exact:true}).waitFor();
  assert.equal((await calls(p,"share")).length,1);
  await byName(p,"Share snapshot").waitFor();
  assert.equal((await calls(p,"call")).length,1);
});

test("No invoke or follow grant offers no runnable tools, preferences never confer access",async t=>{
  const p=await mount(t);
  await p.evaluate(()=>{
    Object.assign(fx.app,{enabled:false,permissions:{invoke:false,present:false,subscribe:false}});fx.open();
  });
  await p.getByText(/don’t have permission to run/).waitFor();
  await click(p,"Enable app");await p.locator("summary").click();
  assert.equal(await byName(p,"Follow updates").count(),0);
  assert.equal(await byName(p,"My results").count(),0);
  assert.equal(await byName(p,"Run privately").count(),0);
  assert.deepEqual(await p.evaluate(()=>fx.calls.map(d=>d.action)),["preferences","catalog"]);
});

for(const input of ["mouse","touch","keyboard"])
test("Returning from details keeps the directory filter, reading position and exact app focus"+
    (input==="mouse"?"":" · "+input),async t=>{
  const p=await mount(t,320,568);
  await p.evaluate(()=>{
    fx.hook=d=>d.action==="catalog"?{pins:[],next:null,items:Array.from({length:12},(_,i)=>({
      ...fx.app,id:"app"+i,provider:"Team "+i
    }))}:null;
    fx.panel.open();
  });
  await p.getByLabel("Filter apps").selectOption("enabled");
  const selected=p.locator(".ap-row").nth(8);
  const pos=await selected.evaluate(row=>{
    row.scrollIntoView({block:"center"});return row.getBoundingClientRect().top;
  });
  const activate=control=>input==="touch"?control.tap():input==="keyboard"?control.press("Enter"):control.click();
  await activate(selected);
  await p.getByText("Team 8",{exact:true}).waitFor();await activate(byName(p,"Back"));
  await selected.waitFor();
  assert.equal(await p.getByLabel("Filter apps").inputValue(),"enabled");
  assert.ok(await selected.evaluate(row=>row===document.activeElement));
  assert.equal(await p.evaluate(()=>document.activeElement.dataset.returnKey),JSON.stringify(["catalog","app8"]));
  assert.ok(Math.abs((await selected.boundingBox()).y-pos)<1);
  await click(p,"Updates");await click(p,"Browse");
  await selected.waitFor();
  assert.equal(await p.getByLabel("Filter apps").inputValue(),"enabled");
  assert.ok(Math.abs((await selected.boundingBox()).y-pos)<1);
});

test("Rapid repeated taps at the Share position only open review",async t=>{
  const p=await mount(t,320,568);
  await p.evaluate(()=>fx.open());await fill(p);
  await click(p,"Run privately");
  const rect=await byName(p,"Share…").boundingBox();
  const tap=()=>p.touchscreen.tap(rect.x+rect.width/2,rect.y+rect.height/2);
  await tap();await tap();
  assert.equal((await calls(p,"share")).length,0);
  await byName(p,"Share snapshot").waitFor();
});

async function delayedRun(t){
  const p=await mount(t,320,432);
  await p.evaluate(()=>{
    fx.hook=d=>d.action==="call"?new Promise((done,fail)=>{
      fx.finish=(status,result)=>{
        if(status!=null)fail(Object.assign(Error("Check the build number."),{status}));
        else done({item:result});
      };
    }):null;
    fx.open();
  });
  await fill(p);await click(p,"Run privately");
  await p.waitForFunction(()=>!!fx.finish);
  await click(p,"Close Apps");
  await p.evaluate(()=>fx.open());await byName(p,"Check receipt").waitFor();
  return p;
}
for(const status of [400,403])test("Reopened form corrects a delayed "+status+" without a receipt detour",async t=>{
  const p=await delayedRun(t),build=p.getByLabel("Build",{exact:true});
  await p.evaluate(code=>fx.finish(code),status);
  await p.getByText("Check the build number.",{exact:true}).waitFor();
  assert.equal(await byName(p,"Check receipt").count(),0);
  assert.equal(await build.inputValue(),"735");
  assert.ok(await byName(p,"Run privately").isEnabled());
  await p.evaluate(()=>fx.hook=null);
  await build.fill("736");await click(p,"Run privately");await byName(p,"Share…").waitFor();
  const rows=await calls(p,"call");
  assert.deepEqual(rows.map(r=>r.arguments),[{build:"735",days:30},{build:"736",days:30}]);
  assert.notEqual(rows[0].request_id,rows[1].request_id);
  assert.equal((await calls(p,"receipt")).length,0);
});

for(const status of [0,409,null])test("Reopened Run checks the original receipt after "+(status===0?"lost reply":status||"completion"),async t=>{
  const p=await delayedRun(t);
  await p.evaluate(code=>{
    const run=fx.calls.find(row=>row.action==="call");
    fx.records.set(run.request_id,{state:"withheld",summary:"Private answer"});
    fx.finish(code,{state:"succeeded",summary:"Previous answer"});
  },status);
  assert.doesNotMatch(await p.locator(".ap-panel").innerText(),/in progress|Previous answer/);
  assert.equal(await byName(p,"Start a new request").count(),status==null?0:1);
  assert.equal(await byName(p,"Run privately").isEnabled(),status==null);
  assert.equal((await calls(p,"receipt")).length,0);
  await click(p,"Check receipt");await p.getByText("Withheld",{exact:true}).waitFor();
  assert.doesNotMatch(await p.locator(".ap-panel").innerText(),/Previous answer|Private answer/);
  assert.deepEqual((await calls(p,"receipt")).map(r=>r.request_id),[(await calls(p,"call"))[0].request_id]);
  assert.equal((await calls(p,"call")).length,1);
});

for(const change of ["app","session"])test("An old denial leaves a newer "+change+" request alone",async t=>{
  const p=await delayedRun(t);
  await p.evaluate(change=>{
    fx.first=fx.finish;
    if(change==="app"){fx.panel.close();fx.app.id="other";}
    else {fx.panel.clear();fx.ctx.epoch++;}
    fx.open();
  },change);
  const input=p.getByLabel("Build",{exact:true});
  await input.fill("908");await click(p,"Run privately");
  await p.evaluate(()=>fx.first(400));
  assert.equal(await input.inputValue(),"908");
  assert.ok(await input.isDisabled());
  assert.doesNotMatch(await p.locator(".ap-panel").innerText(),/Check the build number/);
  await p.evaluate(()=>fx.finish(403));
  await p.getByText("Check the build number.",{exact:true}).waitFor();
  assert.ok(await input.isEnabled());assert.equal((await calls(p,"call")).length,2);
});

test("Refreshing a result preserves a reader partway down its enlarged footer",async t=>{
  const p=await mount(t,320,350);
  await p.evaluate(()=>fx.open());await fill(p);await click(p,"Run privately");
  const share=byName(p,"Share…");
  await share.waitFor();
  await p.addStyleTag({content:".ap-bar .ap-actions .ap-btn{min-height:320px!important}"});
  assert.ok(await share.evaluate(el=>el.getBoundingClientRect().height>=320));
  const paint=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done()))));
  await share.focus();await paint();
  const bar=p.locator(".ap-bar");
  const parked=await bar.evaluate(el=>{el.scrollTop=73;return el.scrollTop;});
  assert.ok(parked>0);await paint();
  const old=await share.elementHandle();
  await p.evaluate(()=>fx.panel.refresh());
  await p.waitForFunction(el=>!el.isConnected,old);
  await share.waitFor();await paint();
  assert.ok(await share.evaluate(el=>document.activeElement===el));
  assert.equal(await bar.evaluate(el=>el.scrollTop),parked);
  assert.equal((await calls(p,"call")).length,1);
  assert.equal((await calls(p,"share")).length,0);
});

test("Back from share preview restores focus to the anchored Share action",async t=>{
  const p=await mount(t,320,350);
  await p.evaluate(()=>fx.open());await fill(p);await click(p,"Run privately");
  await byName(p,"Share…").tap();await byName(p,"Share snapshot").waitFor();
  await p.setViewportSize({width:880,height:450});await click(p,"Back");
  await byName(p,"Share…").waitFor();
  assert.ok(await byName(p,"Share…").evaluate(b=>document.activeElement===b));
  assert.equal((await calls(p,"share")).length,0);
});

for(const outcome of ["interrupted","rejected","confirmed"])test("Reopened share settles in place when "+outcome,async t=>{
  const p=await mount(t,390);
  await p.evaluate(()=>{
    fx.hook=d=>d.action==="share"?new Promise((done,fail)=>fx.finish=outcome=>{
      if(outcome==="confirmed")done({item:{event:8}});
      else fail(Object.assign(Error("Audience changed."),{status:outcome==="rejected"?409:0}));
    }):null;
    fx.open();
  });
  await fill(p);await click(p,"Run privately");await click(p,"Share…");await click(p,"Share snapshot");
  await byName(p,"Sharing…").waitFor();await click(p,"Back");await click(p,"Share…");
  await byName(p,"Sharing…").waitFor();await p.evaluate(value=>{fx.hook=null;fx.finish(value);},outcome);
  if(outcome!=="interrupted"){
    if(outcome==="rejected")await byName(p,"Check audience again").waitFor();
    else await p.getByText("Shared with the original audience.",{exact:true}).waitFor();
    assert.equal((await calls(p,"share")).length,1);
    assert.equal(await byName(p,"Retry same share").count(),0);
    return;
  }
  await click(p,"Retry same share");await p.getByText("Shared in chat").waitFor();
  const [post]=await calls(p,"share");
  assert.deepEqual(await calls(p,"share"),[post,post]);
  assert.equal(await p.evaluate(()=>fx.shared.length),1);
});

test("Interrupted channel vote recovers after opening a thread without moving the draft caret",async t=>{
  const p=await mount(t,1320,780,{guest:true});
  await p.evaluate(()=>{
    const slot=document.querySelector("#chat"),input=document.createElement("input");
    input.id="reply";slot.after(input);
    const card={event:39,app:"build",name:"Updates",provider:"Lab",author:"Ari",choice:null,
      mode:"live",summary:"Release",destination:fx.ctx.destination,audience:"Release · 6 people",
      stamp:"s1",updated:1800000000,choices:["Monday","Thursday"],counts:[0,1]};
    fx.shared.push(card);fx.panel.card(slot,card);
    fx.hook=d=>d.action==="vote"?new Promise((_,fail)=>fx.fail=()=>fail(Error())):null;
  });
  await p.locator(".ap-choice").first().click();await p.getByText(/Saving vote/).waitFor();
  await p.evaluate(()=>fx.ctx.epoch++);await p.locator("#reply").fill("Please hold");
  await p.evaluate(()=>{fx.hook=null;fx.fail();});
  await p.keyboard.type(" until Friday");
  assert.equal(await p.locator("#reply").inputValue(),"Please hold until Friday");
  await click(p,"Retry same vote");await p.locator(".ap-choice[aria-pressed=true]").waitFor();
  const [vote]=await calls(p,"vote");assert.deepEqual(await calls(p,"vote"),[vote,vote]);
});

for(const touch of [false,true])test("Dropped focus returns to the failed action with "+(touch?"touch":"keys"),async t=>{
  const p=await mount(t,320,568);
  async function activate(name){
    const b=byName(p,name);
    if(touch)await b.tap();
    else await b.press("Enter");
  }
  async function focused(name){
    const b=byName(p,name);await b.waitFor();
    assert.ok(await b.evaluate(el=>{
      const r=el.getBoundingClientRect();
      return el===document.activeElement&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    }),name);
  }
  await p.evaluate(()=>{
    fx.hook=d=>{if(d.action==="call")throw Object.assign(Error("Review inputs."),{status:400});};
    fx.open();
  });
  await fill(p);await activate("Run privately");await focused("Run privately");
  await p.evaluate(()=>{fx.hook=null;fx.lost="call";});
  await activate("Run privately");await focused("Check receipt");
  await activate("Check receipt");await activate("Share…");await activate("Live poll");
  await p.evaluate(()=>fx.lost="share");
  await activate("Share live poll");await focused("Retry same share");
  assert.equal((await calls(p,"share")).length,1);
  await activate("Retry same share");await p.getByText("Shared in chat").waitFor();
  await p.evaluate(()=>fx.lost="vote");
  await p.locator(".ap-choice").first().click();await byName(p,"Retry same vote").waitFor();
  await p.evaluate(()=>fx.lost="vote");
  await activate("Retry same vote");await focused("Retry same vote");
  const [vote]=await calls(p,"vote");assert.deepEqual(await calls(p,"vote"),[vote,vote]);
});

for(const action of ["call","share"])test("Late "+action+" failure keeps typing in a newer draft",async t=>{
  const p=await mount(t,1320);
  await p.evaluate(action=>{
    const draft=document.createElement("input");draft.id="draft";document.querySelector("#chat").append(draft);
    fx.hook=d=>d.action===action?new Promise((_,fail)=>fx.fail=()=>fail(Object.assign(Error("Refused."),{
      status:action==="call"?400:0}))):null;
    fx.open();
  },action);
  await fill(p);await click(p,"Run privately");
  if(action==="share"){await click(p,"Share…");await click(p,"Share snapshot");}
  await p.waitForFunction(()=>!!fx.fail);await p.locator("#draft").fill("Limit 15");
  await p.evaluate(()=>fx.fail());await p.keyboard.type("00");
  assert.equal(await p.locator("#draft").inputValue(),"Limit 1500");
  assert.equal((await calls(p,action)).length,1);
});

for(const [w,h] of [[320,568],[390,320],[568,320],[1320,720]])test("Long review scrolls independently of the Share action "+w+"×"+h,async t=>{
  const p=await mount(t,w,h);
  await p.evaluate(()=>fx.open());await fill(p);await click(p,"Run privately");
  await p.evaluate(()=>{
    const record=[...fx.records.values()][0];
    record.data={...Object.fromEntries(Array.from({length:40},(_,i)=>["result_"+i,"Measured "+i])),final_marker:"End of result"};
    fx.panel.refresh();
  });
  await p.getByText("End of result").waitFor();
  await click(p,"Share…");await byName(p,"Share snapshot").waitFor();
  for(const end of [false,true]){
    const {ok,buttonHeight,below,reachable}=await p.evaluate(end=>{
      const scroll=document.querySelector(".ap-scroll");
      scroll.scrollTop=end?scroll.scrollHeight:0;
      const hit=document.querySelector(".ap-bar .ap-primary");
      const r=hit.getBoundingClientRect(),last=scroll.querySelector(".ap-values dd:last-child").getBoundingClientRect();
      const ok=[r.left+8,r.right-8,r.left+r.width/2].every(x=>[r.top+4,r.bottom-4].every(y=>document.elementFromPoint(x,y)===hit));
      return {ok,buttonHeight:r.height,below:innerHeight-r.bottom,
        reachable:end?last.bottom<=scroll.getBoundingClientRect().bottom&&last.top>=scroll.getBoundingClientRect().top:
          scroll.scrollHeight>scroll.clientHeight&&scroll.getBoundingClientRect().bottom<=r.top};
    },end);
    assert.ok(ok&&buttonHeight>=44&&below>=5&&reachable);
    await inspect(p,"apps-long-"+w+"-"+(end?"end":"start"));
  }
  assert.equal((await calls(p,"share")).length,0);
});

for(const w of [320,390,568])test("First input and Run visible before touching a short view at "+w,async t=>{
  const p=await mount(t,w,320);
  await p.evaluate(()=>fx.open());
  await byName(p,"Run privately").waitFor();
  await inspect(p,"apps-short-"+w);
  const before=await p.evaluate(()=>{
    const input=document.querySelector(".ap-form input").getBoundingClientRect();
    const run=document.querySelector(".ap-bar button").getBoundingClientRect();
    const body=document.querySelector(".ap-scroll").getBoundingClientRect();
    return [input.top,body.top,input.bottom,body.bottom,run.bottom];
  });
  assert.ok(before[0]>=before[1]&&before[2]<=before[3]&&before[4]<=320,before.join(" "));
});

test("An interrupted ranked page can restart with the same query and filter",async t=>{
  const p=await mount(t,320,568);
  await p.evaluate(()=>{
    fx.hook=({action,query,cursor})=>{
      if(action!=="catalog"||!query)return;
      if(cursor)return {items:[],next:null,restart:"Search order changed.",pins:[]};
      return {items:[fx.app],next:2**52+12,pins:[]};
    };
    fx.panel.open();
  });
  const search=p.getByLabel("Search apps"),filter=p.getByLabel("Filter apps");
  await filter.selectOption("enabled");
  await search.fill("release health");
  await click(p,"Show more");
  await click(p,"Start from the first page");
  await byName(p,"Show more").waitFor();
  assert.equal(await search.inputValue(),"release health");
  assert.equal(await filter.inputValue(),"enabled");
  assert.deepEqual((await calls(p,"catalog")).filter(d=>d.query).map(d=>d.cursor),[0,2**52+12,0]);
  assert.equal(await p.locator(".ap-row").count(),1);
});

for(const focus of ["json","retry","draft"])test("Refreshing a lost share preserves the latest "+focus+" focus",async t=>{
  const p=await mount(t,focus==="draft"?1320:320,568);
  await p.evaluate(()=>{
    const draft=document.createElement("input");draft.id="draft";document.querySelector("#chat").append(draft);
    fx.hook=d=>d.action==="share"?new Promise((_,fail)=>fx.fail=()=>fail(Error())):null;
    fx.open();
  });
  await fill(p);await click(p,"Run privately");await click(p,"Share…");await click(p,"Share snapshot");
  await p.waitForFunction(()=>!!fx.fail);
  const summary=p.locator(".ap-json summary"),retry=byName(p,"Retry same share");
  if(focus==="json")await summary.tap();
  if(focus==="draft")await p.locator("#draft").fill("Limit 15");
  await p.evaluate(()=>fx.fail());await retry.waitFor();
  await p.evaluate(()=>fx.panel.refresh());await retry.waitFor();
  if(focus==="draft"){
    await p.keyboard.type("00");assert.equal(await p.locator("#draft").inputValue(),"Limit 1500");
  }else assert.ok(await (focus==="json"?summary:retry).evaluate(el=>el===document.activeElement));
  assert.equal(await p.locator(".ap-json[open]").count(),focus==="json"?1:0);
  assert.equal((await calls(p,"share")).length,1);
  await p.evaluate(()=>{fx.hook=d=>d.action==="receipt"?{item:{state:"withheld"}}:null;fx.panel.refresh();});
  await p.getByText("This result is no longer available to share.").waitFor();
  assert.equal(await p.locator(".ap-json").count(),0);
  assert.equal(await retry.count(),0);
});

async function interruptedVote(t,withdraw=false){
  const p=await mount(t,390,844,{guest:true});
  await p.evaluate(withdraw=>{
    const slot=document.querySelector("#chat"),first={event:39,app:"build",revision:"r1",name:"Updates",
      provider:"Workshop",author:"Ari",mode:"live",summary:"Pick one",destination:fx.ctx.destination,
      audience:"Release · 6 people",stamp:"s1",updated:1800000000,choices:["Monday","Thursday"],
      counts:[+withdraw,1],choice:withdraw?0:null};
    fx.draw=patch=>{
      fx.shared=[{...first,...patch}];fx.panel.card(slot,structuredClone(fx.shared[0]));
    };
    fx.draw({});
    fx.hook=d=>d.action==="vote"?new Promise((done,fail)=>{
      fx.finish=outcome=>{
        if(outcome==="lost")return fail(Error());
        if(outcome==="denied")return fail(Object.assign(Error("Check access."),{status:409}));
        done({item:{...first,choice:d.choice,counts:[+(d.choice===0),1],stamp:"s2",...outcome}});
      };
    }):null;
  },withdraw);
  await click(p,"Open");
  await p.locator(".apps-host .ap-choice").first().click();
  await p.locator("#chat").getByText("Saving vote…").waitFor();
  await click(p,"Close Apps");
  return p;
}

for(const order of ["first","last"])test("Peer update "+order+" keeps exact vote retry across detail refresh",async t=>{
  const p=await interruptedVote(t),[original]=await calls(p,"vote");
  await p.evaluate(order=>{
    if(order==="first")fx.draw({counts:[0,2]});
    fx.finish("lost");
  },order);
  if(order==="last")await p.evaluate(()=>fx.draw({counts:[0,2]}));
  await byName(p,"Retry same vote").waitFor();
  assert.deepEqual(await p.locator("#chat .ap-choice strong").allTextContents(),["0","2"]);
  await click(p,"Open");
  const retry=p.locator(".apps-host").getByText("Retry same vote");
  await retry.waitFor();await p.evaluate(()=>fx.panel.refresh());await retry.click();
  assert.deepEqual(await calls(p,"vote"),[original,original]);
  await p.evaluate(()=>fx.finish({counts:[1,2]}));
  await p.locator("#chat .ap-choice[aria-pressed=true]").waitFor();
  assert.deepEqual(await p.locator(".ap-choice strong").allTextContents(),["1","2","1","2"]);
});

for(const withdraw of [false,true])test("A late "+(withdraw?"withdrawal":"vote")+" applies only the personal count change",async t=>{
  const p=await interruptedVote(t,withdraw);
  await p.evaluate(withdraw=>{fx.draw({counts:[+withdraw,3]});fx.finish({});},withdraw);
  const opts=p.locator("#chat .ap-choice");
  assert.deepEqual(await opts.locator("strong").allTextContents(),[withdraw?"0":"1","3"]);
  assert.equal(await opts.first().getAttribute("aria-pressed"),String(!withdraw));
  assert.equal(await opts.first().getAttribute("aria-disabled"),"false");
  assert.equal((await calls(p,"vote"))[0].choice,withdraw?null:0);
});

for(const outcome of ["success","denied","lost"])test("A newer poll stays current through "+outcome,async t=>{
  const p=await interruptedVote(t);
  await p.evaluate(outcome=>{
    fx.draw({stamp:"s3",choice:1,counts:[0,3]});fx.finish(outcome);
  },outcome);
  const opts=p.locator("#chat .ap-choice"),notice=p.locator("#chat [role=status]");
  assert.deepEqual(await opts.locator("strong").allTextContents(),["0","3"]);
  assert.equal(await opts.last().getAttribute("aria-pressed"),"true");
  assert.equal(await opts.first().getAttribute("aria-disabled"),"false");
  assert.doesNotMatch(await notice.textContent(),/Saving|Retry/);
  if(outcome==="lost")assert.match(await notice.textContent(),/Thursday/);
  assert.equal((await calls(p,"vote")).length,1);
  await opts.first().click();
  const [first,next]=await calls(p,"vote");
  assert.equal(next.stamp,"s3");assert.notEqual(next.request_id,first.request_id);
});

test("A detached retry cannot send after a new poll or a session change",async t=>{
  const p=await interruptedVote(t);
  await p.evaluate(()=>fx.finish("lost"));await byName(p,"Retry same vote").waitFor();
  await p.evaluate(()=>{
    const old=document.querySelector("#chat [role=status] button");
    fx.draw({stamp:"s2",audience:"Release · 7 people"});old.click();
  });
  assert.match(await p.locator("#chat [role=status]").textContent(),/No vote is selected/);
  assert.equal((await calls(p,"vote")).length,1);
  await p.locator("#chat .ap-choice").first().click();
  await p.evaluate(()=>{
    fx.panel.clear();fx.ctx.epoch++;fx.draw({stamp:"s9",choice:1,counts:[0,2]});fx.finish({});
  });
  assert.deepEqual(await p.locator("#chat .ap-choice strong").allTextContents(),["0","2"]);
  assert.equal(await p.locator("#chat .ap-choice").last().getAttribute("aria-pressed"),"true");
  assert.deepEqual(await p.evaluate(()=>fx.changed),[]);
});

test("A no-input result returns to the operation without proposing edits or a second call",async t=>{
  const p=await mount(t,320);
  await p.evaluate(()=>{
    fx.tool.inputSchema={type:"object",properties:{}};
    fx.open();
  });
  await click(p,"Run privately");
  await byName(p,"Back to operation").waitFor();
  assert.equal(await byName(p,"Change inputs").count(),0);
  await click(p,"Back to operation");
  await byName(p,"Run privately").waitFor();
  assert.deepEqual((await calls(p,"call")).map(c=>c.arguments),[{}]);
});

for(const guest of [false,true])test("Shared installation stays visible in chat, updates, voting and details for "+(guest?"participant":"owner"),async t=>{
  const p=await mount(t,guest?320:1180,568,{guest});
  await p.evaluate(()=>{
    const apps=["staging","production"].map(id=>({...fx.app,id}));
    fx.hook=d=>{
      if(d.action==="catalog")return {items:apps.filter(a=>!d.query||a.id===d.query),next:null,pins:[]};
      if(d.action==="shared"&&d.events)return {items:fx.shared.filter(c=>d.events.includes(c.event)),next:null};
    };
    for(const [index,app] of apps.entries()){
      const card={event:17+index,app:app.id,name:app.name,provider:app.provider,revision:app.revision,
        mode:"live",author:"Ari",audience:"Release · 6 members",destination:fx.ctx.destination,summary:"Build passed.",
        stamp:"v"+index,choices:["Tuesday","Thursday"],counts:[0,0],choice:null,updated:1800000000};
      const slot=document.createElement("div");
      fx.shared.push(card);document.querySelector("#chat").append(slot);fx.panel.card(slot,structuredClone(card));
    }
  });
  const inline=p.locator("#chat .ap-card");
  for(const [i,id] of ["staging","production"].entries()){
    const card=inline.nth(i);
    assert.match(await card.innerText(),new RegExp("Workshop · "+id));
    assert.equal(await card.locator(".ap-open").getAttribute("aria-description"),"Workshop · "+id+" · Message #"+(17+i));
    assert.match(await card.locator(".ap-choice").first().getAttribute("aria-label"),new RegExp(id));
    await card.locator(".ap-open").click();
    const full=p.locator(".ap-panel .ap-card");await full.waitFor();
    assert.match(await full.innerText(),new RegExp(id));
    assert.match(await full.ariaSnapshot(),new RegExp(id));
    assert.equal(await byName(p,"Open app privately").getAttribute("aria-description"),"Workshop · "+id);
    await click(p,"Close Apps");
  }
  await p.evaluate(()=>fx.panel.shared());
  for(const view of ["Shared","Updates"]){
    await click(p,view);
    const rows=p.locator(".ap-row");await rows.nth(1).waitFor();
    assert.match(await rows.nth(0).innerText(),/Workshop · staging/);
    assert.match(await rows.nth(1).innerText(),/Workshop · production/);
  }
  await p.getByLabel("Filter shared updates").fill("production");
  assert.equal(await p.locator(".ap-row:visible").count(),1);
  await click(p,"Close Apps");
  const choice=inline.nth(1).locator(".ap-choice").first();
  await choice.click();await p.locator("#chat .ap-choice[aria-pressed=true]").waitFor();
  assert.match(await choice.getAttribute("aria-label"),/production/);
  assert.deepEqual((await calls(p,"vote")).map(d=>d.event),[18]);
  assert.deepEqual(await calls(p,"call"),[]);
});

for(const changed of [false,true])test("Fresh panel checks a previous share before another post, changed audience "+changed,async t=>{
  const p=await mount(t,320,568,{guest:changed});
  await p.evaluate(changed=>{
    fx.hook=d=>d.action==="preview"?{stamp:"now",audience:"Release · 5 members",choices:["Tuesday","Friday"],
      title:fx.records.get(d.source).summary,post_id:"separate_post_001",previous:{mode:"live",
      ...(!changed&&{request_id:"original_post_001"})}}:null;
    fx.open();
  },changed);
  await fill(p);await click(p,"Run privately");await click(p,"Share…");
  await p.locator(".ap-confirmation button").waitFor();
  const check=byName(p,"Check previous share"),more=byName(p,"Review a separate post");
  assert.ok(await more.isVisible());assert.equal(await check.isEnabled(),!changed);
  assert.equal((await calls(p,"share")).length,0);
  if(!changed){
    await check.click();await p.getByText("Shared in chat").waitFor();
    const [original]=await calls(p,"share");
    assert.equal(original.request_id,"original_post_001");assert.equal(original.mode,"live");
    assert.equal(original.check_only,true);
    await click(p,"Back");await click(p,"Share…");
  }
  await more.click();await byName(p,"Share snapshot").waitFor();
  assert.equal((await calls(p,"share")).length,+!changed);
  await click(p,"Share snapshot");await p.getByText("Shared in chat").waitFor();
  const posts=await calls(p,"share");
  assert.equal(posts.length,changed?1:2);
  assert.equal(posts.at(-1).request_id,"separate_post_001");assert.equal(posts.at(-1).stamp,"now");
  assert.ok(!("check_only" in posts.at(-1)));
  assert.equal(await p.evaluate(()=>localStorage.length+sessionStorage.length),0);
});

for(const touch of [true,false])test("Short failed action keeps the receipt reachable by "+(touch?"touch":"keyboard"),async t=>{
  const p=await mount(t,320,252);
  await p.evaluate(()=>{
    // A failed call can complete while focus is still on the panel heading.
    fx.hook=d=>{if(d.action==="call"){document.querySelector(".ap-heading").focus();throw Error("offline");}};
    fx.open();
  });
  await fill(p);
  const run=byName(p,"Run privately");
  if(touch)await run.tap();else await run.press("Enter");
  const check=byName(p,"Check receipt");await check.waitFor();
  assert.ok(await check.evaluate(el=>{
    const r=el.getBoundingClientRect();
    return el===document.activeElement&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  }));
  assert.equal((await calls(p,"call")).length,1);
});

test("A late unconfirmed receipt does not move focus out of chat",async t=>{
  const p=await mount(t,1180);
  await p.evaluate(()=>{
    const draft=document.createElement("input");draft.id="draft";document.querySelector("#chat").append(draft);
    fx.hook=d=>d.action==="call"?new Promise((_,fail)=>fx.fail=()=>fail(Error("offline"))):null;
    fx.open();
  });
  await fill(p);await click(p,"Run privately");
  await p.waitForFunction(()=>!!fx.fail);await p.locator("#draft").fill("Keep");
  await p.evaluate(()=>fx.fail());await byName(p,"Check receipt").waitFor();
  await p.keyboard.type(" this");assert.equal(await p.locator("#draft").inputValue(),"Keep this");
});

for(const width of [320,1180])test("Interactive message privately submits exact form and recovers the lost receipt at "+width,async t=>{
  const p=await mount(t,width,760);
  await p.evaluate(()=>{
    const schema={type:"object",additionalProperties:false,required:["note","count"],
      properties:{note:{type:"string",title:"Your note",maxLength:80},
        count:{type:"integer",title:"Count",enum:[0,1]}}};
    const card={event:7,app:"",mode:"interactive",revision:"fixed-card",name:"Release discussion",
      summary:"Choose the next item.",data:{status:"ready",items:["Alpha","Beta"]},
      author:"Alma",receiver:"alma",actions:[{id:"choose",label:"Choose next",inputSchema:schema}],
      can_respond:true,audience:"Release · 3 members",stamp:"current-card",destination:fx.ctx.destination};
    fx.shared.push(card);
    const slot=document.createElement("div");document.querySelector("#chat").append(slot);
    fx.panel.card(slot,card);
    fx.hook=data=>{
      if(data.action!=="respond")return;
      if(!fx.writes.has(data.request_id))fx.writes.set(data.request_id,{event:card.event,submitted:true});
      return fx.writes.get(data.request_id);
    };
  });
  await p.getByText("Choose the next item.").waitFor();
  assert.deepEqual(await p.evaluate(()=>fx.calls),[]);
  await click(p,"Choose next");
  await p.getByText("Your answers go privately to Alma. Do not enter passwords or secrets.").waitFor();
  await p.getByLabel("Your note",{exact:true}).fill("A private response");
  await p.getByLabel("Count",{exact:true}).selectOption({label:"0"});
  assert.equal((await calls(p,"respond")).length,0);
  await p.evaluate(()=>fx.lost="respond");
  await click(p,"Send privately");
  await byName(p,"Retry same response").waitFor();
  await click(p,"Retry same response");
  await p.getByText("Sent privately.").waitFor();
  const sent=await calls(p,"respond");
  assert.equal(sent.length,2);
  assert.deepEqual(sent[0],sent[1]);
  assert.deepEqual(sent[0].values,{note:"A private response",count:0});
  assert.equal(await p.evaluate(()=>fx.writes.size),1);
  assert.equal((await calls(p,"call")).length,0);
  assert.equal((await calls(p,"describe")).length,0);
  assert.equal(await p.getByLabel("Your note",{exact:true}).count(),0);
  assert.equal(await p.getByText("A private response",{exact:true}).count(),0);
});

for(const width of [320,1180])for(const mode of ["same","equivalent","suffix collision","case distinct IDs"])test("Signed card actions distinguish only colliding authored labels at "+width+" "+mode,async t=>{
 const p=await mount(t,width,760,{guest:width===320});
 const selected=mode==="case distinct IDs"?"Staging":"production";
 const labels=mode==="equivalent"?["Approve  ","approve"]:["Approve","Approve"];
 const actions=[{id:"staging",label:labels[0]},{id:selected,label:labels[1]},
   {id:"cancel",label:"Cancel review"},...(mode==="suffix collision"?[{id:"future",label:"Approve · staging"}]:[])];
 await p.evaluate(actions=>{
   const schema={type:"object",properties:{},required:[],additionalProperties:false};
   const card={event:72,app:"",mode:"interactive",revision:"fixed",name:"Release choice",summary:"Choose a release target.",data:{staging:"Ready",production:"Ready"},author:"Ada",receiver:"ada",
     actions:actions.map(action=>({...action,inputSchema:schema})),can_respond:true,audience:"Release · 2 members",stamp:"s1",destination:fx.ctx.destination};
   fx.shared=[card];const slot=document.createElement("div");document.querySelector("#chat").append(slot);fx.panel.card(slot,card);
   fx.hook=data=>{if(data.action==="respond"){fx.writes.set(data.request_id,{event:card.event,submitted:true});return fx.writes.get(data.request_id);}};
 },actions);
 const choices=p.locator("#chat .ap-choice"),names=await choices.allTextContents();
 const normalized=name=>name.normalize("NFC").replace(/\s+/g," ").trim().toLowerCase();
 assert.equal(new Set(names.map(normalized)).size,actions.length,JSON.stringify(names));
 assert.ok(names[0].includes("staging")&&names[1].includes(selected),JSON.stringify(names));assert.equal(names[2],"Cancel review");
 const chosen=choices.nth(1);assert.equal(await p.getByRole("button",{name:names[1].replace(/\s+/g," ").trim(),exact:true}).count(),1);
 await chosen.focus();await p.keyboard.press("Enter");await p.getByText("Your answers go privately to Ada. Do not enter passwords or secrets.").waitFor();
 assert.equal(await p.locator(".ap-form .ap-title").textContent(),names[1]);
 assert.equal((await calls(p,"respond")).length,0);await click(p,"Send privately");await p.getByText("Sent privately.").waitFor();
 const sent=await calls(p,"respond");assert.equal(sent.length,1);assert.equal(sent[0].button,selected);assert.equal(sent[0].event,72);assert.equal(sent[0].stamp,"s1");
 assert.equal(await p.evaluate(()=>fx.writes.size),1);assert.equal((await calls(p,"call")).length,0);assert.equal((await calls(p,"describe")).length,0);
});

for(const [width,mode] of [[320,"max"],[1180,"max"],[320,"ignorable"],[1180,"ignorable"],[320,"bidi"],[1180,"bidi"],[320,"blank"],[1180,"blank"],[320,"blank suffix collision"],[320,"control suffix"],[1180,"control suffix"],[320,"control blank"],[1180,"control blank"],[320,"control whitespace"],[1180,"control whitespace"],[320,"ignorable separator"],[1180,"ignorable separator"]])test("Independent bounded signed-card labels · "+mode+" at "+width,async t=>{
 const p=await mount(t,width,760,{guest:width===320});
 const actions=mode==="max"?Array.from({length:8},(_,i)=>({id:"release-"+"x".repeat(91)+i,label:"Approve ".repeat(10)})):
   mode==="ignorable"||mode==="bidi"?[{id:"staging",label:"Approve"},{id:"production",label:"Approve"+(mode==="bidi"?"\u202e":"\u200b")}]:
   mode==="control suffix"?[{id:"staging",label:"Approve"},{id:"production",label:"Approve\u0080"}]:
   mode==="control blank"?[{id:"first",label:"\u0080"},{id:"second",label:"\u009f"},{id:"ordinary",label:"Cancel"}]:
   mode==="ignorable separator"?[{id:"staging",label:"Approve"},{id:"production",label:"App\ufeffrove"}]:
   mode==="control whitespace"?[{id:"staging",label:"Approve now"},{id:"production",label:"Approve\t\u0080now"},{id:"ordinary",label:"Review\tnext"}]:
   [{id:"first",label:"\u200b"},{id:"ordinary",label:"Cancel"},...(mode==="blank suffix collision"?[{id:"later",label:"first"}]:[])];
 await p.evaluate(actions=>{
   const schema={type:"object",properties:{},required:[],additionalProperties:false};
   const card={event:72,app:"",mode:"interactive",revision:"fixed",name:"Release choice",summary:"Choose a release target.",data:{status:"Ready"},author:"Ada",receiver:"ada",
     actions:actions.map(action=>({...action,inputSchema:schema})),can_respond:true,audience:"Release · 2 members",stamp:"s1",destination:fx.ctx.destination};
   fx.shared=[card];const slot=document.createElement("div");document.querySelector("#chat").append(slot);fx.panel.card(slot,card);
   fx.hook=data=>{if(data.action==="respond"){fx.writes.set(data.request_id,{event:card.event,submitted:true});return fx.writes.get(data.request_id);}};
 },actions);
 const choices=p.locator("#chat .ap-choice"),names=await choices.allTextContents();
 const normalize=name=>name.replace(/\p{Default_Ignorable_Code_Point}/gu,"").replace(/\s+/g," ").replace(/\p{Cc}/gu,"").normalize("NFC").replace(/\s+/g," ").trim().toLowerCase();
 assert.ok(names.every(name=>normalize(name))&&new Set(names.map(normalize)).size===actions.length,JSON.stringify(names));
 if(["ignorable","bidi","control suffix","ignorable separator"].includes(mode)){assert.deepEqual(names.map(normalize),["approve · staging","approve · production"]);assert.equal(names[1],actions[1].label+" · production");}
 if(mode==="control blank")assert.deepEqual(names,["first","second","Cancel"]);
 if(mode==="control whitespace"){assert.deepEqual(names.map(normalize),["approve now · staging","approve now · production","review next"]);assert.equal(names[1],actions[1].label+" · production");assert.equal(names[2],actions[2].label);}
 if(mode.startsWith("blank")){assert.ok(names[0].startsWith("first"));assert.equal(names[1],"Cancel");}
 const index=mode.startsWith("blank")||mode==="control blank"?0:mode==="control whitespace"?1:actions.length-1;
 const selected=choices.nth(index);
 if(mode==="max"){
   assert.ok(names.every((n,i)=>n.endsWith(actions[i].id)),JSON.stringify(names));
   await selected.focus();
   const layout=await selected.evaluate(el=>{const r=el.getBoundingClientRect(),range=document.createRange();range.selectNodeContents(el);return {width:r.width,rects:[...range.getClientRects()].map(g=>[g.left,g.right]),left:r.left,right:r.right,focused:el===document.activeElement};});
   assert.ok(layout.focused&&layout.rects.every(([l,r])=>l>=layout.left-.5&&r<=layout.right+.5),JSON.stringify(layout));
 }else await selected.focus();
 await p.keyboard.press("Enter");await p.getByText("Your answers go privately to Ada. Do not enter passwords or secrets.").waitFor();
 assert.equal(await p.locator(".ap-form .ap-title").textContent(),names[index]);
 assert.equal((await calls(p,"respond")).length,0);
 await click(p,"Send privately");await p.getByText("Sent privately.").waitFor();
 const sent=await calls(p,"respond");assert.equal(sent.length,1);assert.equal(sent[0].button,actions[index].id);assert.equal(sent[0].stamp,"s1");
});


for(const width of [320,1180])test("Interactive required blank strings follow the signed schema at "+width,async t=>{
  const p=await mount(t,width,844);
  await p.evaluate(()=>{
    const schema=(properties,required)=>({type:"object",additionalProperties:false,properties,required});
    const card={event:32,app:"",mode:"interactive",revision:"fixed",name:"Review card",
      summary:"Reply using the supplied form.",author:"Ada",data:{status:"ready"},receiver:"ada",sent:false,
      actions:[{id:"text",label:"Text reply",inputSchema:schema({
        blank:{type:"string",title:"Explicitly blank",minLength:0,maxLength:80},
        default_blank:{type:"string",title:"Blank by default"},
        note:{type:"string",title:"Required note",minLength:2},
        optional:{type:"string",title:"Optional note"}},["blank","default_blank","note"])},
      {id:"choice",label:"Choice reply",inputSchema:schema({value:{type:"string",title:"Choice",enum:["","Yes"]}},["value"])}],
      can_respond:true,audience:"Release · 2 members",stamp:"s1",destination:fx.ctx.destination};
    fx.shared=[card];
    const slot=document.createElement("div");document.querySelector("#chat").append(slot);
    fx.panel.card(slot,card);
    fx.hook=data=>{if(data.action==="respond")return {event:card.event,submitted:true};};
  });
  await click(p,"Text reply");
  const blank=p.getByLabel("Explicitly blank",{exact:true});
  const byDefault=p.getByLabel("Blank by default",{exact:true});
  const note=p.getByLabel("Required note",{exact:true});
  await click(p,"Send privately");
  assert.equal((await calls(p,"respond")).length,0);
  assert.equal(await blank.evaluate(el=>el.validity.valid),true);
  assert.equal(await byDefault.evaluate(el=>el.validity.valid),true);
  assert.equal(await note.evaluate(el=>el.validity.valueMissing),true);
  await note.fill("x");await click(p,"Send privately");
  assert.equal((await calls(p,"respond")).length,0);
  await note.fill("OK");await click(p,"Send privately");
  await p.getByText("Sent privately.").waitFor();
  assert.deepEqual((await calls(p,"respond"))[0].values,{blank:"",default_blank:"",note:"OK"});
  await click(p,"Choice reply");await click(p,"Send another privately");
  assert.equal((await calls(p,"respond")).length,1);
  await p.getByLabel("Choice",{exact:true}).selectOption({label:"Empty text"});
  await click(p,"Send another privately");await p.getByText("Sent privately.").waitFor();
  const sent=await calls(p,"respond");
  assert.equal(sent.length,2);assert.deepEqual(sent[1].values,{value:""});
});

test("Interactive full card preserves identical draft and drops changed or revoked form",async t=>{
  const p=await mount(t,390,844);
  await p.evaluate(()=>{
    const card={event:31,app:"",mode:"interactive",revision:"fixed",name:"Review card",
      summary:"Current request.",author:"Ada",data:{status:"ready"},receiver:"ada",sent:false,
      actions:[{id:"choose",label:"Choose next",inputSchema:{type:"object",additionalProperties:false,
        properties:{note:{type:"string",title:"Your note"}},required:["note"]}}],
      can_respond:true,audience:"Release · 2 members",stamp:"s1",destination:fx.ctx.destination};
    fx.shared=[card];
    const slot=document.createElement("div");document.querySelector("#chat").append(slot);
    fx.panel.card(slot,card);
  });
  await click(p,"Open");
  const panel=p.locator(".apps-host");
  await panel.getByRole("button",{name:"Choose next",exact:true}).click();
  const note=panel.getByLabel("Your note",{exact:true});
  await note.fill("Keep this draft");
  await p.evaluate(()=>fx.panel.refresh("unrelated-workspace-hint"));
  assert.equal(await note.inputValue(),"Keep this draft");
  assert.equal((await calls(p,"respond")).length,0);
  await p.evaluate(()=>{fx.shared[0].stamp="s2";fx.shared[0].can_respond=false;fx.shared[0].actions=[];return fx.panel.refresh("changed");});
  assert.equal(await note.count(),0);
  assert.equal(await panel.getByRole("button",{name:"Send privately",exact:true}).count(),0);
  await p.evaluate(()=>{fx.shared=[];return fx.panel.refresh("revoked");});
  await panel.getByText("This shared item is no longer available.").waitFor();
  assert.equal((await calls(p,"respond")).length,0);
});

test("Interactive shared search and private sent status after actual reload",async t=>{
  const p=await mount(t,390,844);
  const source={event:42,app:"",mode:"interactive",revision:"fixed",name:"Release card",
    summary:"Choose next step.",author:"Ada",receiver:"ada",data:{status:"ready"},sent:false,
    actions:[{id:"choose",label:"Choose next",inputSchema:{type:"object",additionalProperties:false,
      properties:{note:{type:"string",title:"Your note"}},required:["note"]}}],
    can_respond:true,audience:"Release · 2 members",stamp:"current",destination:{thread:"group:12",root:93}};
  await p.evaluate(card=>{
    fx.shared=[card];
    fx.hook=data=>{
      if(data.action!=="respond")return;
      fx.writes.set(data.request_id,{event:card.event,submitted:true});
      return fx.writes.get(data.request_id);
    };
    fx.panel.shared();
  },source);
  const row=p.locator(".apps-host .ap-row");
  await row.waitFor();
  assert.match(await row.textContent(),/Interactive/);
  assert.doesNotMatch(await row.textContent(),/Snapshot/);
  assert.equal(await row.locator(".ap-kind").count(),0);
  assert.equal(await row.locator("bdi").innerText(),"Message #42");
  await row.click();
  await click(p,"Choose next");
  await p.getByLabel("Your note",{exact:true}).fill("Lost private note");
  await p.evaluate(()=>fx.lost="respond");
  await click(p,"Send privately");
  await byName(p,"Retry same response").waitFor();
  const original=await calls(p,"respond");
  assert.equal(original.length,1);
  assert.equal(await p.evaluate(()=>fx.writes.size),1);
  // The server's private receipt says sent; the reloaded page receives only
  // that boolean and the public descriptor. No old private input is restored.
  await p.reload();
  await p.evaluate(async card=>{
    const {createApps}=await import("/apps.js"),root=document.querySelector(".apps-host");
    const ctx={epoch:1,destination:card.destination,label:"Release"};
    const f=window.fx={calls:[],writes:new Map()};
    const panel=createApps({root,origin:()=>ctx,current:o=>o.epoch===ctx.epoch,
      show:()=>root.hidden=false,hide:()=>root.hidden=true,
      api:async data=>{
        f.calls.push(structuredClone(data));
        if(data.action==="shared")return {items:[card]};
        if(data.action==="respond"){f.writes.set(data.request_id,{event:card.event,submitted:true});return f.writes.get(data.request_id);}
        throw Error("Unexpected action "+data.action);
      }});
    panel.shared();
  },{...source,sent:true});
  await p.locator(".apps-host .ap-row").click();
  await p.getByText("You already sent a response.").waitFor();
  assert.equal((await calls(p,"respond")).length,0);
  assert.equal(await p.getByText("Lost private note",{exact:true}).count(),0);
  await click(p,"Choose next");
  assert.equal(await p.getByLabel("Your note",{exact:true}).inputValue(),"");
  await p.getByLabel("Your note",{exact:true}).fill("A deliberate second answer");
  await click(p,"Send another privately");
  await p.getByText("Sent privately.").waitFor();
  const next=await calls(p,"respond");
  assert.equal(next.length,1);
  assert.notEqual(next[0].request_id,original[0].request_id);
  assert.deepEqual(next[0].values,{note:"A deliberate second answer"});
});

for(const width of [320,1180])test("Interactive form does not dispatch over the signed response byte bound at "+width,async t=>{
  const p=await mount(t,width,844);
  await p.evaluate(()=>{
    const card={event:55,app:"",mode:"interactive",revision:"fixed",name:"Review card",summary:"Please provide a note.",author:"Ada",
      data:{status:"ready"},receiver:"ada",actions:[{id:"choose",label:"Add note",inputSchema:{type:"object",additionalProperties:false,
        properties:{note:{type:"string",title:"Your note",maxLength:800},detail:{type:"string",title:"Detail"},
          extra:{type:"string",title:"Extra"}},required:["note","detail","extra"]}}],
      can_respond:true,audience:"Release · 2 members",stamp:"s1",destination:fx.ctx.destination};
    fx.shared=[card];const slot=document.createElement("div");document.querySelector("#chat").append(slot);fx.panel.card(slot,card);
    fx.hook=data=>{
      if(data.action!=="respond")return;
      const encoder=new TextEncoder();
      if(Object.values(data.values).some(v=>encoder.encode(v).length>800)||encoder.encode(JSON.stringify(data.values)).length>2000)
        throw Object.assign(Error("Choose a smaller answer."),{status:400});
      fx.writes.set(data.request_id,{event:card.event,submitted:true});return fx.writes.get(data.request_id);
    };
  });
  await click(p,"Add note");const note=p.getByLabel("Your note",{exact:true});
  const detail=p.getByLabel("Detail",{exact:true}),extra=p.getByLabel("Extra",{exact:true});
  const field="🌐".repeat(200);
  await note.fill("a".repeat(801));await detail.fill(field);await extra.fill(field);await click(p,"Send privately");
  assert.equal(await note.evaluate(el=>el.validationMessage),"Use at most 800 characters.");
  await note.fill("🌐".repeat(201));await click(p,"Send privately");
  assert.equal(await note.evaluate(el=>el.validationMessage),"Use at most 800 UTF-8 bytes.");
  await note.fill(field);await detail.fill("🌐".repeat(201));await click(p,"Send privately");
  assert.equal(await detail.evaluate(el=>el.validationMessage),"Use at most 800 UTF-8 bytes.");
  assert.equal((await calls(p,"respond")).length,0);
  // Individually valid fields still exceed the total signed UTF-8 bound.
  await detail.fill(field);await click(p,"Send privately");
  await p.getByText("Choose a smaller answer.",{exact:true}).waitFor();
  assert.equal((await calls(p,"respond")).length,0);
  for(const input of [note,detail,extra])assert.equal(await input.inputValue(),field);
  const corrected={note:field,detail:field,extra:"🌐".repeat(91)+"aa"};
  assert.equal(Buffer.byteLength(JSON.stringify(corrected),"utf8"),2000);
  await extra.fill(corrected.extra);await click(p,"Send privately");await p.getByText("Sent privately.").waitFor();
  assert.equal((await calls(p,"respond")).length,1);
  assert.deepEqual((await calls(p,"respond"))[0].values,corrected);
});


test("Read-only agent card displays data without response or provider operations",async t=>{
  const p=await mount(t,320,760);
  await p.evaluate(()=>{
    const card={event:62,app:"",mode:"interactive",revision:"fixed",name:"Team checkpoint",
      summary:"Current overview",author:"Ada",data:{columns:["Name","Status"],rows:[["Aster","Working"],["Kai","Idle"]]},
      receiver:"ada",sent:false,actions:[],can_respond:false,audience:"Release · 2 members",stamp:"s1",
      destination:fx.ctx.destination};
    fx.shared=[card];
    const slot=document.createElement("div");document.querySelector("#chat").append(slot);fx.panel.card(slot,card);
  });
  await p.getByText("Read-only",{exact:true}).waitFor();
  const table=p.getByRole("table",{name:"Data table"});await table.waitFor();
  assert.deepEqual(await table.getByRole("cell").allTextContents(),["Aster","Working","Kai","Idle"]);
  assert.equal(await p.locator("#chat .ap-choice,#chat .ap-inline,#chat [role=status]").count(),0);
  assert.deepEqual(await p.evaluate(()=>fx.calls),[]);
  await click(p,"Open");
  await p.locator(".apps-host").getByText("Read-only",{exact:true}).waitFor();
  assert.equal(await p.locator(".apps-host .ap-choice,.apps-host .ap-inline").count(),0);
  assert.equal((await calls(p,"respond")).length,0);
  assert.equal((await calls(p,"call")).length,0);
});

for(const [width,height,scale] of [[320,340,2],[568,300,2],[1180,844,1],[1180,340,2]])for(const guest of [false,true])test("Interactive card · one current edited response survives action choices at "+width+"x"+height+" text="+scale+" guest="+guest,async t=>{
 const p=await mount(t,width,height,{guest});
 await p.evaluate(guest=>{
   if(!guest){fx.ctx.destination={thread:"owner:ada",root:0};fx.ctx.label="Ada";}
   const reply=(id,label)=>({id,label,inputSchema:{type:"object",additionalProperties:false,
     properties:{note:{type:"string",title:"Your note"}},required:["note"]}});
   const card={event:72,app:"",mode:"interactive",revision:"fixed",name:"Release decision",
     summary:"Describe the next check.",author:"Ada",data:{status:"ready"},receiver:"ada",sent:false,
     actions:[reply("choose","Suggest a check"),reply("decline","Request a revision")],can_respond:true,
     audience:guest?"Release · 2 members":"Private to Ada",stamp:"s1",destination:fx.ctx.destination};
   fx.shared=[card];const slot=document.createElement("div");document.querySelector("#chat").append(slot);fx.panel.card(slot,card);
   fx.hook=d=>{if(d.action==="respond"){fx.writes.set(d.request_id,{event:card.event,submitted:true});return fx.writes.get(d.request_id);}};
 },guest);
 const first=byName(p,"Suggest a check"),second=byName(p,"Request a revision");
 await first.click();
 // Unedited alternatives can still switch directly.
 await second.click();await first.click();
 const note=p.getByLabel("Your note",{exact:true});await note.fill("Keep the existing timing evidence.");
 if(scale===2)await p.evaluate(()=>{
   const sizes=[...document.querySelectorAll("#chat .ap-card button,#chat .ap-card input,#chat .ap-card .ap-hint")].map(e=>[e,parseFloat(getComputedStyle(e).fontSize)]);
   for(const [e,size] of sizes)e.style.setProperty("font-size",size*2+"px","important");
 });
 const old=await note.elementHandle();await first.click();
 assert.equal(await note.inputValue(),"Keep the existing timing evidence.");
 assert.ok(await old.evaluate(e=>e.isConnected&&document.activeElement===e));
 await second.click();
 assert.equal(await note.inputValue(),"Keep the existing timing evidence.");
 const warning=p.getByText("Finish or cancel this response before choosing another.",{exact:true});
 await warning.waitFor();
 assert.ok(await old.evaluate(e=>e.isConnected));
 const cancel=byName(p,"Cancel");assert.ok(await cancel.evaluate(e=>document.activeElement===e));
 assert.equal((await calls(p,"respond")).length,0);
 assert.ok(await p.locator("#chat .ap-card").evaluate(e=>e.scrollWidth<=e.clientWidth+1));
 await cancel.press("Enter");assert.equal(await note.count(),0);
 await second.press("Enter");await note.fill("Use the other check.");
 assert.equal((await calls(p,"respond")).length,0);
 await click(p,"Send privately");await p.getByText("Sent privately.").waitFor();
 const sent=await calls(p,"respond");assert.equal(sent.length,1);
 assert.equal(sent[0].button,"decline");assert.equal(sent[0].event,72);assert.equal(sent[0].stamp,"s1");assert.deepEqual(sent[0].values,{note:"Use the other check."});
 assert.ok(sent[0].request_id);assert.equal(await p.evaluate(()=>fx.writes.size),1);
 assert.equal(await note.count(),0);
 assert.equal((await calls(p,"call")).length,0);
});


for(const [width,height,scale,dir] of [
  [320,340,1],[568,300,1],[1180,844,1],[320,340,2],[390,340,2],
  [568,300,2],[1180,340,2],[320,220,2],[568,220,2],
  [320,180,2,"rtl"],[568,180,2,"rtl"]
])for(const guest of [false,true])test("Pass32 local editor · warning and Cancel co-visible at "+width+"x"+height+" text="+scale+" guest="+guest+(dir?" "+dir:""),async t=>{
 const p=await mount(t,width,height,{guest});
 if(dir)await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 await p.evaluate(guest=>{
   if(!guest){fx.ctx.destination={thread:"owner:ada",root:0};fx.ctx.label="Ada";}
   const reply=(id,label)=>({id,label,inputSchema:{type:"object",additionalProperties:false,
     properties:{note:{type:"string",title:"Your note"}},required:["note"]}});
   const card={event:72,app:"",mode:"interactive",revision:"fixed",name:"Reading note",
     summary:"Describe the next reading check.",author:"Ada",data:{status:"ready"},receiver:"ada",sent:false,
     actions:[reply("choose","Suggest a check"),reply("decline","Request a revision")],can_respond:true,
     audience:guest?"Reading group":"Private note",stamp:"s1",destination:fx.ctx.destination};
   fx.shared=[card];const slot=document.createElement("div");document.querySelector("#chat").append(slot);fx.panel.card(slot,card);
   // Exercise only the local editor and cancellation. Any API use is a failure.
   fx.hook=()=>{throw Error("This local editor test must never invoke an API.");};
 },guest);
 const first=byName(p,"Suggest a check"),second=byName(p,"Request a revision");
 await first.click();await second.click();await first.click();
 const note=p.getByLabel("Your note",{exact:true});await note.fill("Keep the existing reading evidence.");
 if(scale===2)await p.evaluate(()=>{
   const sizes=[...document.querySelectorAll("#chat .ap-card button,#chat .ap-card input,#chat .ap-card .ap-hint")].map(e=>[e,parseFloat(getComputedStyle(e).fontSize)]);
   for(const [e,size] of sizes)e.style.setProperty("font-size",size*2+"px","important");
 });
 const old=await note.elementHandle();await note.evaluate(e=>e.setSelectionRange(4,12,"backward"));
 const selection=()=>old.evaluate(e=>[e.selectionStart,e.selectionEnd,e.selectionDirection]);
 await first.click();
 assert.equal(await note.inputValue(),"Keep the existing reading evidence.");
 assert.ok(await old.evaluate(e=>e.isConnected&&document.activeElement===e));
 assert.deepEqual(await selection(),[4,12,"backward"]);
 const cancel=byName(p,"Cancel");
 assert.equal(await cancel.evaluate(el=>getComputedStyle(el).scrollMarginBlockEnd),"0px");
 const geometry=el=>{
   const r=el.getBoundingClientRect();
   return {focus:el===document.activeElement,top:r.top,bottom:r.bottom,left:r.left,right:r.right,
     width:innerWidth,height:innerHeight,scroll:scrollY,
     hit:r.top<innerHeight&&r.bottom>0&&el.contains(document.elementFromPoint((r.left+r.right)/2,Math.max(0,Math.min(innerHeight-1,(r.top+r.bottom)/2))))};
 };
 const before={note:await note.evaluate(geometry),cancel:await cancel.evaluate(geometry)};
 if(guest)await second.press("Enter");else await second.click();
 assert.equal(await note.inputValue(),"Keep the existing reading evidence.");
 assert.ok(await old.evaluate(e=>e.isConnected));
 assert.deepEqual(await selection(),[4,12,"backward"]);
 const warning=p.getByText("Finish or cancel this response before choosing another.",{exact:true});await warning.waitFor();
 const control=await cancel.evaluate(geometry);
 const message=await warning.evaluate(el=>{
   const range=document.createRange();range.selectNodeContents(el);
   const b=el.getBoundingClientRect(),lines=[...range.getClientRects()].map(r=>({
     top:r.top,bottom:r.bottom,left:r.left,right:r.right,
     hit:el.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2))
   }));
   return {top:b.top,bottom:b.bottom,left:b.left,right:b.right,lines};
 });
 if(process.env.STUDIO_PASS32_GEOMETRY)console.log("PASS32 EDITOR "+JSON.stringify({width,height,scale,guest,before,control,message}));
 if(process.env.STUDIO_PASS32_CAPTURE&&scale===2)await p.screenshot({path:"/tmp/studio-pass32-editor-"+width+"-"+height+"-"+guest+"-fixed.png"});
 assert.ok(message.lines.length&&message.lines.every(r=>r.top>=0&&r.bottom<=height&&r.left>=0&&r.right<=width&&r.hit),
   "The whole competing-choice explanation must be readable alongside Cancel without extra scrolling: "+JSON.stringify(message));
 assert.ok(control.focus&&control.hit&&control.top>=0&&control.bottom<=height,"The actual Cancel control must be fully visible and focused: "+JSON.stringify(control));
 assert.ok(await cancel.evaluate(el=>{
   const r=document.createRange();r.selectNodeContents(el);
   return new Set([...r.getClientRects()].map(line=>line.top)).size===1;
 }),"The secondary action keeps its label on one line at enlarged text sizes.");
 assert.ok(await p.locator("#chat .ap-card").evaluate(e=>e.scrollWidth<=e.clientWidth+1));
 assert.deepEqual(await p.evaluate(()=>({calls:fx.calls,writes:fx.writes.size})),{calls:[],writes:0});
 await cancel.press("Enter");
 assert.equal(await note.count(),0);assert.equal(await old.evaluate(e=>e.isConnected),false);
 const returned=await first.evaluate(geometry);
 assert.ok(returned.focus&&returned.hit,"Cancel returns to the exact editor launcher");
 assert.equal(await warning.count(),0);
 await second.press("Enter");
 assert.ok(await note.evaluate(el=>el===document.activeElement));
 assert.equal(await note.inputValue(),"");
 assert.equal(await cancel.evaluate(el=>getComputedStyle(el).scrollMarginBlockEnd),"0px");
 await note.fill("A different local note.");
 await cancel.press("Enter");
 assert.equal(await note.count(),0);assert.ok(await second.evaluate(geometry).then(x=>x.focus&&x.hit));
 assert.deepEqual(await p.evaluate(()=>({calls:fx.calls,writes:fx.writes.size})),{calls:[],writes:0});
});
for(const width of [320,1180])test("Interactive card · changed or revoked inline action retires its edited editor at "+width,async t=>{
 const p=await mount(t,width,844);
 await p.evaluate(()=>{
   const card={event:73,app:"",mode:"interactive",revision:"fixed",name:"Release decision",
     summary:"Describe the next check.",author:"Ada",data:{status:"ready"},receiver:"ada",sent:false,
     actions:[{id:"choose",label:"Suggest a check",inputSchema:{type:"object",additionalProperties:false,
       properties:{note:{type:"string",title:"Your note"}},required:["note"]}}],can_respond:true,
     audience:"Release · 2 members",stamp:"s1",destination:fx.ctx.destination};
   fx.shared=[card];const slot=document.createElement("div");document.querySelector("#chat").append(slot);fx.panel.card(slot,card);fx.slot=slot;
 });
 await click(p,"Suggest a check");const note=p.getByLabel("Your note",{exact:true});await note.fill("Old draft");
 const old=await note.elementHandle();
 const submit=await byName(p,"Send privately").elementHandle();
 await p.evaluate(()=>{fx.shared[0].stamp="s2";fx.shared[0].can_respond=false;fx.shared[0].actions=[];fx.panel.card(fx.slot,fx.shared[0]);});
 assert.equal(await note.count(),0);assert.equal(await old.evaluate(e=>e.isConnected),false);
 await submit.evaluate(e=>e.click());
 assert.equal((await calls(p,"respond")).length,0);
 await p.evaluate(()=>{fx.shared=[];fx.panel.clear();});
 assert.equal(await p.locator("#chat .ap-card").count(),0);
});
for(const width of [320,1180])for(const guest of [false,true])for(const mode of ["same","changed","revoked","other audience","read-only","new session","closed"])test("Interactive card · hidden full editor reauthorizes exact local draft at "+width+" guest="+guest+" "+mode,async t=>{
 const p=await mount(t,width,760,{guest});
 await p.evaluate(guest=>{
   if(!guest){fx.ctx.destination={thread:"owner:ada",root:0};fx.ctx.label="Ada";}
   const card={event:31,app:"",mode:"interactive",revision:"fixed",name:"Review card",summary:"Current request.",author:"Ada",data:{status:"ready"},receiver:"ada",sent:false,
     actions:[{id:"choose",label:"Choose next",inputSchema:{type:"object",additionalProperties:false,properties:{note:{type:"string",title:"Your note"}},required:["note"]}}],
     can_respond:true,audience:guest?"Release · 2 members":"Private to Ada",stamp:"s1",destination:fx.ctx.destination};
   fx.original=structuredClone(card);fx.shared=[card];const slot=document.createElement("div");document.querySelector("#chat").append(slot);fx.slot=slot;fx.panel.card(slot,card);
   fx.hook=d=>{if(d.action==="respond"){fx.writes.set(d.request_id,{event:card.event,submitted:true});return fx.writes.get(d.request_id);}};
 },guest);
 await click(p,"Open");const panel=p.locator(".apps-host"),choose=panel.getByRole("button",{name:"Choose next",exact:true});await choose.click();
 const note=panel.getByLabel("Your note",{exact:true});const original="Keep the unfinished response";await note.fill(original);
 const prior=await note.elementHandle(),submit=await panel.getByRole("button",{name:"Send privately",exact:true}).elementHandle();
 const before=await p.evaluate(()=>fx.calls.length);
 await p.evaluate(()=>{Object.defineProperty(document,"hidden",{get:()=>fx.hidden,configurable:true});fx.hidden=true;document.dispatchEvent(new Event("visibilitychange"));fx.panel.refresh();});
 assert.equal(await note.count(),0);assert.equal(await prior.evaluate(e=>e.isConnected),false);assert.equal(await p.evaluate(()=>fx.calls.length),before);
 await submit.evaluate(e=>e.click());assert.equal((await calls(p,"respond")).length,0);
 if(mode==="new session"||mode==="closed"){
   await p.evaluate(mode=>{if(mode==="new session"){fx.panel.clear();fx.ctx.epoch++;}else fx.panel.close();fx.hidden=false;document.dispatchEvent(new Event("visibilitychange"));if(mode==="new session")fx.panel.card(fx.slot,fx.original);},mode);
   await click(p,"Open");await choose.click();assert.equal(await note.inputValue(),"");
 }else{
   await p.evaluate(mode=>{fx.hook=d=>{if(d.action==="shared")return new Promise(resolve=>fx.release=()=>resolve({items:fx.shared}));if(d.action==="respond"){fx.writes.set(d.request_id,{event:fx.original.event,submitted:true});return fx.writes.get(d.request_id);}};if(mode==="changed")fx.shared[0].stamp="s2";if(mode==="revoked")fx.shared=[];if(mode==="other audience")fx.shared[0].destination={thread:"group:99",root:0};if(mode==="read-only")fx.shared[0].can_respond=false;fx.hidden=false;document.dispatchEvent(new Event("visibilitychange"));},mode);
   await p.waitForFunction(()=>!!fx.release);assert.equal(await note.count(),0);assert.equal((await calls(p,"respond")).length,0);
   await p.evaluate(()=>fx.release());
   if(mode==="same"){
     await note.waitFor();assert.equal(await note.inputValue(),original);
     await choose.click();assert.equal(await note.inputValue(),original);
     assert.equal((await calls(p,"respond")).length,0);
     await panel.getByRole("button",{name:"Send privately",exact:true}).press("Enter");await panel.getByText("Sent privately.").waitFor();
     const sent=await calls(p,"respond");assert.equal(sent.length,1);assert.deepEqual(sent[0].values,{note:original});assert.equal(sent[0].stamp,"s1");assert.equal(sent[0].event,31);assert.equal(sent[0].button,"choose");assert.ok(sent[0].request_id);assert.equal(await p.evaluate(()=>fx.writes.size),1);
   }else{
     if(mode==="revoked"||mode==="other audience")await panel.getByText("This shared item is no longer available.").waitFor();else await choose.waitFor();
     assert.equal(await note.count(),0);assert.equal(await panel.getByRole("button",{name:"Send privately",exact:true}).count(),0);
     // Even a later identical-looking projection cannot resurrect a retired draft.
     await p.evaluate(()=>{fx.shared=[structuredClone(fx.original)];fx.hook=null;return fx.panel.refresh();});await choose.click();assert.equal(await note.inputValue(),"");
   }
 }
 if(mode!=="same")assert.equal((await calls(p,"respond")).length,0);
 assert.equal((await calls(p,"call")).length,0);assert.equal((await calls(p,"describe")).length,0);
});

for(const [width,rootRequired] of [[320,true],[1180,false]])test("Draft-03 standard form honors property-required booleans at "+width,async t=>{
  const p=await mount(t,width);
  await p.evaluate(rootRequired=>{
    fx.tool.inputSchema={$schema:"http://json-schema.org/draft-03/schema#",type:"object",required:rootRequired,additionalProperties:false,
      properties:{build:{type:"string",title:"Build",minLength:1,required:true},
        days:{type:"integer",title:"Days",enum:[7,30],required:false}}};
    fx.open();
  },rootRequired);
  const build=p.getByLabel("Build",{exact:true}),days=p.getByLabel("Days",{exact:true});
  await build.waitFor();
  assert.equal(await build.evaluate(el=>el.required),true);
  assert.equal(await days.evaluate(el=>el.required),false);
  assert.equal(await days.inputValue(),"");
  await click(p,"Run privately");
  assert.deepEqual(await calls(p,"call"),[]);
  assert.equal(await build.evaluate(el=>el.validity.valueMissing),true);
  await build.fill("735");await inspect(p,"draft03-private-"+width);
  await click(p,"Run privately");
  await p.getByText("Only you in Studio",{exact:true}).waitFor();
  assert.deepEqual((await calls(p,"call")).map(c=>c.arguments),[{build:"735"}]);
});

test("Draft-03 referenced required fields stay explicitly unsupported without a call",async t=>{
  const p=await mount(t,320);
  await p.evaluate(()=>{
    fx.tool.inputSchema={$schema:"http://json-schema.org/draft-03/schema#",type:"object",required:true,
      properties:{build:{$ref:"#/definitions/id",type:"string",required:false}},
      definitions:{id:{type:"integer",required:true}}};
    fx.open();
  });
  await p.getByText(/can’t display yet/).waitFor();
  assert.equal(await byName(p,"Run privately").count(),0);
  assert.equal(await p.getByLabel("Build",{exact:true}).count(),0);
  assert.deepEqual(await calls(p,"call"),[]);
});

for(const width of [320,1180])for(const root of [true,false])test("Draft-03 extends stays unsupported before private run · "+(root?"root":"field")+" at "+width,async t=>{
  const p=await mount(t,width);
  await p.evaluate(root=>{
    const schema={$schema:"http://json-schema.org/draft-03/schema#",type:"object",required:true,
      properties:{stage:{type:"string",title:"Stage",enum:["Test","Release"],required:false}}};
    if(root)schema.extends={type:"object",properties:{build:{type:"string",minLength:1,required:true}}};
    else schema.properties.build={type:"string",title:"Build",required:true,extends:[{enum:["735"]}]};
    fx.tool.inputSchema=schema;fx.open();
  },root);
  await p.locator(".ap-form").waitFor();
  assert.equal(await byName(p,"Run privately").count(),0,"unresolved inherited inputs must not appear runnable");
  await p.getByText(/can’t display yet/).waitFor();
  assert.equal(await p.getByLabel("Stage",{exact:true}).count(),0);
  assert.deepEqual(await calls(p,"call"),[]);
});

for(const width of [320,1180])for(const shape of ["root allOf","root ref","root anyOf","root oneOf","root nested ref","root dynamic ref","root conditional","root dependent schema","root dependent required","root legacy dependency","draft03 dependency","root negation","root dynamic count","root property names","root overlapping patterns","root enum","root const","draft03 enum","draft03 patterns","field allOf","field ref","field nested allOf","field nested ref","field nested dynamic ref","field recursive ref","optional composition"])test("Modern composed standard form · "+shape+" at "+width,async t=>{
 const p=await mount(t,width);
 await p.evaluate(shape=>{
   const schema={type:"object",properties:{stage:{type:"string",title:"Stage",enum:["Test","Release"]}}};
   const build={type:"string",title:"Build",minLength:1},required={type:"object",properties:{build},required:["build"]};
   if(shape==="root allOf")schema.allOf=[required];
   else if(shape==="root ref"){schema.$defs={build:required};schema.$ref="#/$defs/build";}
   else if(shape==="root anyOf"||shape==="root oneOf")schema[shape.split(" ")[1]]=[required,{type:"object",properties:{commit:{type:"string"}},required:["commit"]}];
   else if(shape==="root nested ref"){schema.$defs={build:required};schema.anyOf=[{oneOf:[{$ref:"#/$defs/build"}]}];}
   else if(shape==="root dynamic ref"){schema.$schema="https://json-schema.org/draft/2020-12/schema";schema.$defs={build:{$dynamicAnchor:"build",...required}};schema.$dynamicRef="#build";}
   else if(shape==="root conditional"){schema.if={properties:{stage:{const:"Test"}},required:["stage"]};schema.then=required;}
   else if(shape==="root dependent schema")schema.dependentSchemas={stage:required};
   else if(shape==="root dependent required")schema.dependentRequired={stage:["build"]};
   else if(shape==="root legacy dependency"){schema.$schema="http://json-schema.org/draft-07/schema#";schema.dependencies={stage:required};}
   else if(shape==="draft03 dependency"){schema.$schema="http://json-schema.org/draft-03/schema";schema.dependencies={stage:{type:"object",properties:{build:{...build,required:true}}}};}
   else if(shape==="root negation")schema.not={not:{required:["build"]}};
   else if(shape==="root dynamic count"){schema.properties={};schema.minProperties=1;schema.patternProperties={"^sku_[0-9]+$":{type:"integer"}};schema.additionalProperties=false;}
   else if(shape==="root property names"){schema.minProperties=1;schema.propertyNames={pattern:"^build$"};}
   else if(shape==="root overlapping patterns"){schema.minProperties=1;schema.patternProperties={"^stage$":{type:"integer"},"^build$":build};}
   else if(shape==="root enum")schema.enum=[{build:"735"}];
   else if(shape==="root const")schema.const={build:"735"};
   else if(shape==="draft03 enum"){schema.$schema="http://json-schema.org/draft-03/schema";schema.enum=[{build:"735"}];}
   else if(shape==="draft03 patterns"){schema.$schema="http://json-schema.org/draft-03/schema";schema.patternProperties={"^stage$":{enum:["Other"]}};}
   else if(shape==="optional composition"){
     schema.required=["build"];schema.minProperties=2;schema.properties.build=build;
     schema.properties.optional={type:"string",title:"Optional extra",anyOf:[{allOf:[{enum:["known"]}]},{type:"string",enum:["other"]}]};
     schema.properties.ready={type:["boolean","null"],title:"Ready"};
     schema.properties.owner={title:"Owner",anyOf:[{type:"string",enum:["Ada","Lin"]},{type:"null"}]};
   }else{schema.required=["build"];schema.properties.build={type:"string",title:"Build"};
     if(shape==="field allOf")schema.properties.build.allOf=[{enum:["735"]}];
     else if(shape==="field nested allOf")schema.properties.build.anyOf=[{allOf:[{enum:["735"]}]},{allOf:[{enum:["736"]}]}];
     else if(shape==="field nested ref"){schema.$defs={build:{enum:["735"]}};schema.properties.build.oneOf=[{type:"null"},{$ref:"#/$defs/build"}];}
     else if(shape==="field nested dynamic ref"){schema.$schema="https://json-schema.org/draft/2020-12/schema";schema.$defs={build:{$dynamicAnchor:"build",enum:["735"]}};schema.properties.build.oneOf=[{type:"null"},{$dynamicRef:"#build"}];}
     else if(shape==="field recursive ref"){schema.$schema="https://json-schema.org/draft/2019-09/schema";schema.$recursiveAnchor=true;schema.properties.build.anyOf=[{type:"string",enum:["735"]},{$recursiveRef:"#"}];}
     else{schema.$defs={build:{enum:["735"]}};schema.properties.build.$ref="#/$defs/build";}}
   fx.tool.inputSchema=schema;fx.open();
 },shape);
 await p.locator(".ap-form").waitFor();
 if(shape==="optional composition"){
   await p.getByText("Optional extra is optional and will be omitted.",{exact:true}).waitFor();
   const build=p.getByLabel("Build",{exact:true});await build.fill("735");
   assert.equal(await p.getByLabel("Optional extra",{exact:true}).count(),0);assert.equal(await p.getByLabel("Stage",{exact:true}).count(),1);
   await p.getByLabel("Ready",{exact:true}).selectOption({label:"true"});
   await p.getByLabel("Owner",{exact:true}).selectOption({label:"Ada"});
   await click(p,"Run privately");await p.getByText("Only you in Studio",{exact:true}).waitFor();
   assert.deepEqual((await calls(p,"call")).map(c=>c.arguments),[{build:"735",ready:true,owner:"Ada"}]);
 }else{
   assert.equal(await byName(p,"Run privately").count(),0);await p.getByText(/can’t display yet/).waitFor();
   assert.equal(await p.getByLabel("Build",{exact:true}).count(),0);assert.equal(await p.getByLabel("Stage",{exact:true}).count(),0);
   assert.deepEqual(await calls(p,"call"),[]);
 }
});

for(const width of [320,1180])for(const mode of ["same","reordered","rekeyed","ambiguous","withheld","closed","budget ambiguity","budget changed"])
test("Stored result Details reauthorization "+width+" "+mode,async t=>{
 const p=await mount(t,width,568);
 await p.evaluate(mode=>{fx.app.view_stamp="original";fx.records.set("fixture-result",{app:fx.app.id,revision:fx.app.revision,tool:fx.tool.name,version:fx.tool.version,request_id:"fixture-result",state:"succeeded",summary:"Fictional saved result",updated:1800000000,present:false,data:{entries:[{title:"Fictional reading",summary:"Synthetic note.",key:"fixture-key"},{title:"Other reading",summary:"Another note.",key:"other-key"}]}});if(mode==="budget ambiguity"){const entries=fx.records.get("fixture-result").data.entries;entries[0].values=Array(193).fill(0);entries[1].values=Array(193).fill(0);entries[1].key="fixture-key";}fx.open();},mode);
 await click(p,"My results");await p.locator(".ap-row").filter({hasText:"Fictional saved result"}).press("Enter");
 const summary=p.getByRole("button",{name:"Details · Fictional reading",exact:true}).or(p.locator('.ap-info summary[aria-label="Details · Fictional reading"]')).first();
 if(mode==="closed")await summary.focus();else await summary.press("Enter");
 assert.ok(await summary.evaluate((e,opened)=>e.parentElement.open===opened&&document.activeElement===e,mode!=="closed"));
 const original=await summary.elementHandle();
 await p.evaluate(mode=>{
  const r=fx.records.get("fixture-result");fx.app.view_stamp="renewed";
  if(mode==="budget changed"){r.data.entries[0].values=Array(193).fill(0);r.data.entries[1].values=Array(193).fill(0);r.data.entries[1].key="fixture-key";r.data.entries.reverse();}
  else if(mode==="reordered"||mode==="budget ambiguity")r.data.entries.reverse();
  else if(mode==="rekeyed")r.data.entries[0].key="new-key";
  else if(mode==="ambiguous")r.data.entries[1].key="fixture-key";
  else if(mode==="withheld")r.state="withheld";
  return fx.panel.refresh("changed grant");
 },mode);
 await p.waitForFunction(el=>!el.isConnected,original);
 if(mode==="withheld")await p.getByText("The result isn’t available. Check the original receipt before taking another action.",{exact:true}).waitFor();else if(mode==="budget ambiguity"||mode==="budget changed")await p.locator('.ap-info summary[aria-label="Details · Other reading"]').waitFor();else await summary.waitFor();
 assert.deepEqual((await calls(p,"receipt")).map(d=>d.request_id),["fixture-result","fixture-result"]);assert.deepEqual(await calls(p,"call"),[]);
 if(["same","reordered","closed"].includes(mode)){
  assert.ok(await summary.evaluate((e,opened)=>e.parentElement.open===opened&&document.activeElement===e,mode!=="closed"));
 }else{
  assert.equal(await p.locator(".ap-info[open]").count(),0);assert.ok(await p.locator(".ap-heading").evaluate(e=>document.activeElement===e));
 }
});

for(const width of [320,1180])for(const mode of ["renew","withdraw","move away","return to heading"])
test("Pending reader · overlapping checks "+width+" "+mode,async t=>{
 const p=await mount(t,width,568);
 await p.evaluate(()=>{
  fx.app.view_stamp="first";
  fx.records.set("fixture-result",{app:fx.app.id,revision:fx.app.revision,tool:fx.tool.name,version:fx.tool.version,
   request_id:"fixture-result",state:"succeeded",summary:"Saved result",updated:1800000000,present:false,
   data:{entries:[{title:"Reading",summary:"Current",key:"fixture-key"}]}});
  fx.open();
 });
 await click(p,"My results");await p.locator(".ap-row").filter({hasText:"Saved result"}).press("Enter");
 const summary=p.locator('.ap-info summary[aria-label="Details · Reading"]');
 await summary.press("Enter");
 assert.ok(await summary.evaluate(e=>e===document.activeElement&&e.parentElement.open));
 await p.evaluate(()=>{
  const previous=structuredClone(fx.records.get("fixture-result"));previous.data.entries[0].title="Stale reading";
  fx.hook=d=>d.action==="receipt"&&!fx.release?new Promise(resolve=>fx.release=()=>resolve({item:previous})):null;
  fx.app.view_stamp="second";fx.panel.refresh("second");
 });
 await p.waitForFunction(()=>!!fx.release&&document.activeElement.matches(".ap-heading"));
 assert.equal(await summary.count(),0);
 await p.evaluate(mode=>{
  if(mode==="withdraw")fx.records.get("fixture-result").state="withheld";
  if(mode==="move away"||mode==="return to heading"){
   const heading=document.activeElement,other=document.createElement("button");other.id="outside";
   document.body.appendChild(other);other.focus();
   if(mode==="return to heading")heading.focus();
  }
  fx.app.view_stamp="third";fx.panel.refresh("third");
 },mode);
 if(mode==="withdraw")await p.getByText("The result isn’t available. Check the original receipt before taking another action.",{exact:true}).waitFor();
 else await summary.waitFor();
 await p.evaluate(async()=>{fx.release();await new Promise(requestAnimationFrame);});
 assert.equal(await p.getByText("Stale reading").count(),0);
 assert.deepEqual((await calls(p,"receipt")).map(d=>d.request_id),Array(3).fill("fixture-result"));
 assert.deepEqual(await calls(p,"call"),[]);
 if(mode==="renew"){
  assert.ok(await summary.evaluate(e=>e===document.activeElement&&e.parentElement.open));
  await summary.press("Enter");assert.equal(await p.locator(".ap-info[open]").count(),0);
 }else{
  assert.equal(await p.locator(".ap-info[open]").count(),0);
  assert.ok(await p.locator(mode==="move away"?"#outside":".ap-heading").evaluate(e=>e===document.activeElement));
 }
});

for(const [width,height,scale,dir] of [[320,180,3,"ltr"],[320,180,3,"rtl"],[320,240,3,"ltr"],[320,261,3,"ltr"],[320,261,3,"rtl"],[320,320,3,"ltr"],[320,320,3,"rtl"],[568,180,3,"rtl"],[320,180,2,"ltr"],[1180,760,1,"ltr"]])test("Apps directory tabs short reader aperture "+[width,height,scale,dir].join(" "),async t=>{
 const p=await mount(t,width,height);await p.evaluate(()=>fx.panel.open());const host=p.locator(".apps-host");await host.locator(".ap-segments").waitFor();await host.getByText("Build status",{exact:true}).waitFor();
 await p.evaluate(({scale,dir})=>{document.documentElement.dir=dir;const d=document.querySelector(".apps-host"),els=[d,...d.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));},{scale,dir});
 const search=host.locator(".ap-search input");assert.equal(await search.count(),1);
 const names=["Browse","Shared","Updates"],seen=[];await host.getByRole("button",{name:names[0],exact:true}).focus();
 for(let i=0;i<names.length;i++){
  if(i)await p.keyboard.press("Tab");const tab=host.getByRole("button",{name:names[i],exact:true});
  const measure=await tab.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),p=elementPlacement(e),r=new Range();r.selectNodeContents(e);const glyphs=[...r.getClientRects()].filter(b=>b.width>0&&b.height>0);return {text:e.textContent,focus:e===document.activeElement,full:p?.full,rect:e.getBoundingClientRect().toJSON(),clip:p?.clip,navScroll:e.parentElement.scrollLeft,navMax:e.parentElement.scrollWidth-e.parentElement.clientWidth,glyphs:glyphs.length,hit:glyphs.every(b=>e.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)))};});
  seen.push(measure);assert.ok(measure.focus&&measure.full&&measure.glyphs>0&&measure.hit,JSON.stringify({width,height,scale,dir,seen}));
 }
 for(let i=0;i<8&&!await search.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Tab");
 assert.ok(await search.evaluate(e=>e===document.activeElement));await p.keyboard.type("B");await search.evaluate(e=>{if(e.value!=="B")throw Error("Native typing should reach visible search");});
 const state=await search.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),p=elementPlacement(e),r=e.getBoundingClientRect(),s=getComputedStyle(e),body=document.querySelector(".ap-scroll"),tabs=document.querySelector(".ap-tabs"),head=document.querySelector(".ap-top");const clip=p.clip;return {focus:e===document.activeElement,full:p.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),height:r.height,lineHeight:parseFloat(s.lineHeight),inside:Math.min(r.bottom,clip.bottom)-Math.max(r.top,clip.top),body:body.getBoundingClientRect().toJSON(),head:head.getBoundingClientRect().height,tabs:tabs.getBoundingClientRect().height,clip,rect:r.toJSON()};});
 console.log("APPS_TAB_APERTURE",JSON.stringify({width,height,scale,dir,state}));assert.ok(state.focus&&state.full&&state.hit&&state.inside+.5>=state.lineHeight,JSON.stringify({state,seen}));assert.equal((await calls(p,"invoke")).length,0);
});

for(const mode of ["search","tab","offscreen reader"])test("Apps directory short tabs preserve single reader on resize "+mode,async t=>{
 const p=await mount(t,320,600);await p.evaluate(()=>{fx.hook=data=>data.action==="catalog"?{items:Array.from({length:12},(_,i)=>({...fx.app,id:"fixture-"+i,name:"Build status "+i})),next:null,pins:[]}:undefined;fx.panel.open();});
 const host=p.locator(".apps-host");await host.getByText("Build status 0",{exact:true}).waitFor();
 await p.evaluate(()=>{const d=document.querySelector(".apps-host"),els=[d,...d.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*3+"px","important"));});
 const target=mode==="tab"?host.getByRole("button",{name:"Shared",exact:true}):host.locator(".ap-search input");await target.focus();if(mode==="search")await p.keyboard.type("B");
 const geometry=()=>target.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),b=document.querySelector(".ap-scroll");return {focus:e===document.activeElement,full:g?.full,scroll:b.scrollTop,value:e.value,caret:e.selectionStart,text:e.textContent};});
 if(mode==="offscreen reader"){const box=await host.locator(".ap-scroll").boundingBox();await p.mouse.move(box.x+box.width/2,box.y+box.height-15);await p.mouse.wheel(0,540);await p.waitForFunction(()=>document.querySelector(".ap-scroll").scrollTop>200);}
 const before=await geometry();assert.ok(before.focus&&(mode==="offscreen reader"?!before.full:before.full),JSON.stringify(before));const original=await target.elementHandle();
 await p.setViewportSize({width:320,height:180});await host.locator(".ap-scroll>.ap-tabs").waitFor({state:"attached"});
 const narrow=await geometry();assert.ok(await original.evaluate(el=>el.isConnected));console.log("APPS_RESIZE_READER",JSON.stringify({mode,before,narrow}));
 assert.ok(narrow.focus&&(mode==="offscreen reader"?!narrow.full:narrow.full),JSON.stringify(narrow));if(mode==="search")assert.equal(narrow.caret,before.caret);
 await p.setViewportSize({width:320,height:600});await host.locator(".ap-panel>.ap-tabs").waitFor({state:"attached"});
 const wide=await geometry();assert.ok(await original.evaluate(el=>el.isConnected));assert.ok(wide.focus&&(mode==="offscreen reader"?!wide.full:wide.full),JSON.stringify(wide));if(mode==="offscreen reader")assert.ok(Math.abs(wide.scroll-before.scroll)<=1,JSON.stringify({before,narrow,wide}));assert.equal((await calls(p,"call")).length,0);
});

for(const dir of ["ltr","rtl"])test("Apps directory already-short tabs width-only resize "+dir,async t=>{
 const p=await mount(t,568,180);await p.evaluate(()=>fx.panel.open());const host=p.locator(".apps-host");await host.getByText("Build status",{exact:true}).waitFor();
 await p.evaluate(dir=>{document.documentElement.dir=dir;const d=document.querySelector(".apps-host"),els=[d,...d.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*3+"px","important"));},dir);
 await host.locator(".ap-scroll>.ap-tabs").waitFor({state:"attached"});const tab=host.getByRole("button",{name:"Updates",exact:true});await tab.focus();
 const measure=()=>tab.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),p=elementPlacement(e),r=e.getBoundingClientRect(),nav=e.parentElement,box=nav.getBoundingClientRect();return {focus:e===document.activeElement,full:p?.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),rect:r.toJSON(),clip:p?.clip,nav:box.toJSON(),left:nav.scrollLeft,max:nav.scrollWidth-nav.clientWidth,body:e.closest(".ap-scroll").scrollTop};});
 const before=await measure();assert.ok(before.focus&&before.full&&before.hit,JSON.stringify(before));await p.setViewportSize({width:320,height:180});await p.waitForTimeout(200);
 const after=await measure();console.log("SHORT_WIDTH_ONLY",JSON.stringify({dir,before,after}));assert.ok(after.focus&&after.full&&after.hit,JSON.stringify({before,after}));assert.deepEqual(await calls(p,"call"),[]);
});

for(const mode of ["stationary","deliberate offscreen"])test("Apps directory horizontal tab reader refresh "+mode,async t=>{
 const p=await mount(t,320,180);await p.evaluate(()=>fx.panel.open());const host=p.locator(".apps-host");await host.getByText("Build status",{exact:true}).waitFor();
 // Keep the same enlarged typography when the directory recreates its tabs.
 await p.evaluate(()=>{const style=document.createElement("style"),selectors=[".ap-panel",".ap-heading",".ap-segment",".ap-search input"];style.textContent=selectors.map(sel=>sel+"{font-size:"+parseFloat(getComputedStyle(document.querySelector(sel)).fontSize)*3+"px!important}").join("\n");document.head.append(style);});
 const target=host.getByRole("button",{name:"Updates",exact:true});await target.focus();const old=await target.elementHandle();
 const measure=()=>target.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),nav=e.parentElement;return{focus:e===document.activeElement,full:g?.full,scroll:nav.scrollLeft,max:nav.scrollWidth-nav.clientWidth};});
 if(mode==="deliberate offscreen"){const nav=await host.locator(".ap-segments").boundingBox();await p.mouse.move(nav.x+nav.width/2,nav.y+nav.height/2);await p.mouse.wheel(-800,0);await p.waitForFunction(()=>document.querySelector(".ap-segments").scrollLeft<=1);}
 const before=await measure();assert.ok(before.focus&&(mode==="stationary"?before.full:!before.full),JSON.stringify(before));
 await p.evaluate(()=>fx.panel.refresh());await p.waitForFunction(e=>!e.isConnected,old);await target.waitFor();await p.waitForFunction(()=>document.activeElement?.textContent==="Updates");
 const after=await measure();console.log("APPS_TAB_REFRESH",JSON.stringify({mode,before,after}));assert.ok(after.focus&&(mode==="stationary"?after.full:!after.full),JSON.stringify(after));assert.ok(Math.abs(after.scroll-before.scroll)<=1,JSON.stringify({before,after}));assert.deepEqual(await calls(p,"call"),[]);
});

for(const dir of ["ltr","rtl"])test("Apps directory first tab switch retains selected marker "+dir,async t=>{
 const p=await mount(t,320,180);await p.evaluate(()=>fx.panel.open());const host=p.locator(".apps-host");await host.getByText("Build status",{exact:true}).waitFor();
 await p.evaluate(dir=>{document.documentElement.dir=dir;const style=document.createElement("style"),selectors=[".ap-panel",".ap-heading",".ap-segment",".ap-search input"];style.textContent=selectors.map(sel=>sel+"{font-size:"+parseFloat(getComputedStyle(document.querySelector(sel)).fontSize)*3+"px!important}").join("\n");document.head.append(style);},dir);
 const tab=host.getByRole("button",{name:"Updates",exact:true});await tab.focus();const prior=await tab.evaluate(e=>e.parentElement.scrollLeft);assert.ok(Math.abs(prior)>10);await tab.press("Enter");
 await p.waitForSelector('.ap-segment[aria-pressed="true"]:text-is("Updates")');await host.getByText("No shared updates yet.",{exact:true}).waitFor();
 const after=await tab.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),nav=e.parentElement,r=e.getBoundingClientRect();return {full:g?.full,selected:e.getAttribute("aria-pressed"),scroll:nav.scrollLeft,previous:nav.scrollWidth-nav.clientWidth,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
 console.log("APPS_FIRST_TAB",JSON.stringify({dir,prior,after}));assert.equal(after.selected,"true");assert.ok(after.full&&after.hit&&Math.abs(after.scroll-prior)<=1,JSON.stringify(after));assert.deepEqual(await calls(p,"call"),[]);
});

for(const dir of ["ltr","rtl"])test("Apps directory tab round trip keeps selected marker visible "+dir,async t=>{
 const p=await mount(t,320,180);await p.evaluate(()=>fx.panel.open());const host=p.locator(".apps-host");await host.getByText("Build status",{exact:true}).waitFor();
 await p.evaluate(dir=>{document.documentElement.dir=dir;const style=document.createElement("style"),selectors=[".ap-panel",".ap-heading",".ap-segment",".ap-search input"];style.textContent=selectors.map(sel=>sel+"{font-size:"+parseFloat(getComputedStyle(document.querySelector(sel)).fontSize)*3+"px!important}").join("\n");document.head.append(style);},dir);
 const updates=host.getByRole("button",{name:"Updates",exact:true}),browse=host.getByRole("button",{name:"Browse",exact:true});await updates.focus();await updates.press("Enter");await p.waitForSelector('.ap-segment[aria-pressed="true"]:text-is("Updates")');
 await browse.focus();await browse.press("Enter");await p.waitForSelector('.ap-segment[aria-pressed="true"]:text-is("Browse")');await host.getByText("Build status",{exact:true}).waitFor();
 const result=await browse.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),r=e.getBoundingClientRect();return {full:g?.full,selected:e.getAttribute("aria-pressed"),hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),scroll:e.parentElement.scrollLeft};});
 console.log("APPS_ROUND_TRIP",JSON.stringify({dir,result}));assert.ok(result.full&&result.hit&&result.selected==="true",JSON.stringify(result));assert.deepEqual(await calls(p,"call"),[]);
});

for(const width of [320,568])for(const dir of ["ltr","rtl"])test("Apps directory tab returns after settled height transition "+width+" "+dir,async t=>{
 const p=await mount(t,width,600);await p.evaluate(()=>fx.panel.open());const host=p.locator(".apps-host");await host.getByText("Build status",{exact:true}).waitFor();
 await p.evaluate(dir=>{document.documentElement.dir=dir;const style=document.createElement("style"),selectors=[".ap-panel",".ap-heading",".ap-segment",".ap-search input"];style.textContent=selectors.map(sel=>sel+"{font-size:"+parseFloat(getComputedStyle(document.querySelector(sel)).fontSize)*3+"px!important}").join("\n");document.head.append(style);},dir);
 const tab=name=>host.getByRole("button",{name,exact:true}),measure=name=>tab(name).evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),r=e.getBoundingClientRect(),nav=e.parentElement,body=document.querySelector(".ap-scroll"),tabs=document.querySelector(".ap-tabs");return {full:g?.full,selected:e.getAttribute("aria-pressed"),hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),focus:document.activeElement.textContent.slice(0,70),rect:r.toJSON(),clip:g?.clip,body:body.scrollTop,h:body.clientHeight,nav:nav.scrollLeft,max:nav.scrollWidth-nav.clientWidth,inside:tabs.parentElement===body};});
 await p.waitForTimeout(300);await tab("Updates").focus();const before=await measure("Updates");await tab("Updates").press("Enter");await p.waitForSelector('.ap-segment[aria-pressed="true"]:text-is("Updates")');await p.waitForTimeout(150);await p.setViewportSize({width,height:180});await p.waitForTimeout(300);const updated=await measure("Updates");
 await tab("Browse").focus();const second=await measure("Browse");await tab("Browse").press("Enter");await p.waitForSelector('.ap-segment[aria-pressed="true"]:text-is("Browse")');await host.getByText("Build status",{exact:true}).waitFor();const immediate=await measure("Browse");await p.waitForTimeout(400);const after=await measure("Browse");
 assert.ok(before.body===0&&!before.inside&&updated.inside,JSON.stringify({before,updated}));assert.ok(after.body===0&&after.full&&after.hit&&after.selected==="true",JSON.stringify(after));assert.deepEqual(await calls(p,"call"),[]);
});

for(const dir of ["ltr","rtl"])for(const action of ["keyboard","pointer","reader motion"])test("Apps directory unsettled selected marker "+dir+" "+action,async t=>{
 const p=await mount(t,568,180);await p.evaluate(()=>fx.panel.open());const host=p.locator(".apps-host");await host.getByText("Build status",{exact:true}).waitFor();await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 const tab=name=>host.getByRole("button",{name,exact:true}),measure=name=>tab(name).evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),r=e.getBoundingClientRect(),nav=e.parentElement,body=document.querySelector(".ap-scroll"),tabs=document.querySelector(".ap-tabs");return {full:g?.full,selected:e.getAttribute("aria-pressed"),hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),focus:document.activeElement.textContent.slice(0,70),rect:r.toJSON(),clip:g?.clip,body:body.scrollTop,h:body.clientHeight,nav:nav.scrollLeft,max:nav.scrollWidth-nav.clientWidth,inside:tabs.parentElement===body};});
 await tab("Updates").focus();
 await tab("Updates").evaluate((e,action)=>{const enlarge=event=>{if(!event.isTrusted)return;const style=document.createElement("style"),selectors=[".ap-panel",".ap-heading",".ap-segment",".ap-search input"];style.textContent=selectors.map(sel=>sel+"{font-size:"+parseFloat(getComputedStyle(document.querySelector(sel)).fontSize)*3+"px!important}").join("\n");document.head.append(style);};e.addEventListener(action==="pointer"?"click":"keydown",enlarge,{once:true});},action);
 const before=await measure("Updates");
 if(action==="pointer")await tab("Updates").click();else await p.keyboard.press("Enter");
 await p.waitForSelector('.ap-segment[aria-pressed="true"]:text-is("Updates")');
 const updated=await measure("Updates");
 await p.evaluate(()=>{fx.hook=d=>d.action==="catalog"?new Promise(resolve=>fx.releaseCatalog=()=>resolve({items:[fx.app],next:null,pins:[]})):undefined;});
 if(action==="pointer")await tab("Browse").click();else{
   for(let i=0;i<7&&!await tab("Browse").evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Tab");
   assert.ok(await tab("Browse").evaluate(e=>e===document.activeElement));await p.keyboard.press("Enter");
 }
 await p.waitForFunction(()=>!!fx.releaseCatalog);await p.waitForSelector('.ap-segment[aria-pressed="true"]:text-is("Browse")');
 await p.waitForTimeout(200);const pending=await measure("Browse");let moved;
 if(action==="reader motion"){
   const body=host.locator(".ap-scroll"),b=await body.boundingBox();await p.mouse.move(b.x+b.width/2,b.y+b.height-8);await p.mouse.wheel(0,500);await p.waitForFunction(()=>document.querySelector(".ap-scroll").scrollTop>12);await p.waitForTimeout(120);moved=await measure("Browse");
 }
 await p.evaluate(()=>fx.releaseCatalog());await host.getByText("Build status",{exact:true}).waitFor();await p.waitForTimeout(400);const after=await measure("Browse");
 assert.ok(!before.inside&&updated.inside,JSON.stringify({before,updated}));
 if(action==="reader motion")assert.ok(Math.abs(after.body-moved.body)<=1&&!after.full,JSON.stringify({moved,after}));else assert.ok(after.full&&after.hit&&after.selected==="true",JSON.stringify(after));assert.deepEqual(await calls(p,"call"),[]);
});

for(const dir of ["ltr","rtl"])for(const delta of [43,108])test("Apps directory settled catalog reader "+dir+" "+delta,async t=>{
 const p=await mount(t,568,180);await p.evaluate(()=>fx.panel.open());const host=p.locator(".apps-host");await host.getByText("Build status",{exact:true}).waitFor();
 await p.evaluate(dir=>{document.documentElement.dir=dir;const style=document.createElement("style"),selectors=[".ap-panel",".ap-heading",".ap-segment",".ap-search input"];style.textContent=selectors.map(sel=>sel+"{font-size:"+parseFloat(getComputedStyle(document.querySelector(sel)).fontSize)*3+"px!important}").join("\n");document.head.append(style);},dir);
 const tab=name=>host.getByRole("button",{name,exact:true}),body=host.locator(".ap-scroll");
 await tab("Updates").focus();await p.keyboard.press("Enter");await p.waitForSelector('.ap-segment[aria-pressed="true"]:text-is("Updates")');
 await p.evaluate(()=>{fx.hook=d=>d.action==="catalog"?new Promise(resolve=>fx.releaseCatalog=()=>resolve({items:[fx.app],next:null,pins:[]})):undefined;});
 for(let i=0;i<7&&!await tab("Browse").evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Tab");
 assert.ok(await tab("Browse").evaluate(e=>e===document.activeElement));await p.keyboard.press("Enter");
 await p.waitForFunction(()=>!!fx.releaseCatalog);await p.waitForSelector('.ap-segment[aria-pressed="true"]:text-is("Browse")');await host.getByText("Still loading results…",{exact:true}).waitFor();
 const measure=()=>body.evaluate(e=>({scroll:e.scrollTop,max:e.scrollHeight-e.clientHeight,active:document.activeElement.textContent.slice(0,50),inside:document.querySelector(".ap-tabs").parentElement===e}));
 const initial=await measure();assert.ok(initial.inside&&initial.max>=delta,JSON.stringify(initial));
 await body.evaluate(e=>{window.ended=false;e.addEventListener("scrollend",()=>window.ended=true,{once:true});});
 const b=await body.boundingBox();await p.mouse.move(b.x+b.width/2,b.y+b.height-8);await p.mouse.wheel(0,delta);await p.waitForFunction(()=>window.ended);const settled=await measure();
 await p.waitForTimeout(250);assert.deepEqual(await measure(),settled);assert.equal(settled.scroll,delta);
 await p.evaluate(()=>fx.releaseCatalog());await host.getByText("Build status",{exact:true}).waitFor();await p.waitForTimeout(650);const final=await measure();
 console.log("R3_SETTLED",JSON.stringify({dir,delta,initial,settled,final}));assert.ok(final.max>=settled.scroll);assert.equal(final.scroll,settled.scroll);assert.deepEqual(await calls(p,"call"),[]);
});

for(const dir of ["ltr","rtl"])test("Apps directory first native Tab search before typing "+dir,async t=>{
 const p=await mount(t,320,180);await p.evaluate(()=>fx.panel.open());const host=p.locator(".apps-host");await host.getByText("Build status",{exact:true}).waitFor();
 await p.evaluate(dir=>{document.documentElement.dir=dir;const style=document.createElement("style"),selectors=[".ap-panel",".ap-heading",".ap-segment",".ap-search input"];style.textContent=selectors.map(sel=>sel+"{font-size:"+parseFloat(getComputedStyle(document.querySelector(sel)).fontSize)*3+"px!important}").join("\n");document.head.append(style);},dir);
 const search=host.locator(".ap-search input"),tab=host.getByRole("button",{name:"Updates",exact:true});
 await tab.focus();assert.ok(await tab.evaluate(e=>document.activeElement===e));await p.keyboard.press("Tab");assert.ok(await search.evaluate(e=>e===document.activeElement));
 const measure=()=>search.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),r=e.getBoundingClientRect();return {full:g.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),focus:e===document.activeElement,height:r.height,visible:Math.max(0,Math.min(r.bottom,g.clip.bottom)-Math.max(r.top,g.clip.top)),scroll:e.closest(".ap-scroll").scrollTop,rect:r.toJSON(),clip:g.clip};});
 const immediate=await measure();await p.waitForTimeout(650);const settled=await measure();console.log("R3_SEARCH",JSON.stringify({dir,immediate,settled}));assert.ok(settled.focus&&settled.full&&settled.hit,JSON.stringify(settled));assert.deepEqual(await calls(p,"call"),[]);
});

for(const dir of ["ltr","rtl"])test("Apps directory held Tab permits newer wheel "+dir,async t=>{
 const p=await mount(t,320,180);await p.evaluate(()=>fx.panel.open());const host=p.locator(".apps-host");await host.getByText("Build status",{exact:true}).waitFor();
 await p.evaluate(dir=>{document.documentElement.dir=dir;const style=document.createElement("style"),selectors=[".ap-panel",".ap-heading",".ap-segment",".ap-search input"];style.textContent=selectors.map(sel=>sel+"{font-size:"+parseFloat(getComputedStyle(document.querySelector(sel)).fontSize)*3+"px!important}").join("\n");document.head.append(style);},dir);
 const search=host.locator(".ap-search input"),tab=host.getByRole("button",{name:"Updates",exact:true}),body=host.locator(".ap-scroll");
 await tab.focus();assert.ok(await tab.evaluate(e=>document.activeElement===e));await p.keyboard.down("Tab");assert.ok(await search.evaluate(e=>e===document.activeElement));
 const measure=()=>search.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),b=e.closest(".ap-scroll");return {focus:e===document.activeElement,full:g.full,scroll:b.scrollTop,max:b.scrollHeight-b.clientHeight};});
 const before=await measure();await body.evaluate(e=>{window.ended=false;e.addEventListener("scrollend",()=>window.ended=true,{once:true});});const b=await body.boundingBox();await p.mouse.move(b.x+b.width/2,b.y+b.height-8);await p.mouse.wheel(0,150);await p.waitForFunction(()=>window.ended);
 const moved=await measure();assert.ok(moved.focus&&!moved.full&&moved.scroll>before.scroll,JSON.stringify({before,moved}));
 await p.keyboard.up("Tab");await p.waitForTimeout(650);const after=await measure();console.log("R4_HELD_TAB",JSON.stringify({dir,before,moved,after}));assert.deepEqual(after,moved);assert.deepEqual(await calls(p,"call"),[]);
});

for(const dir of ["ltr","rtl"])for(const mode of ["immediate typing","reader wheel","newer focus"])test("Apps directory typed search reader "+dir+" "+mode,async t=>{
 const p=await mount(t,320,180);await p.evaluate(()=>fx.panel.open());const host=p.locator(".apps-host");await host.getByText("Build status",{exact:true}).waitFor();
 await p.evaluate(dir=>{document.documentElement.dir=dir;const d=document.querySelector(".apps-host"),els=[d,...d.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*3+"px","important"));},dir);
 const tab=name=>host.getByRole("button",{name,exact:true}),search=host.locator(".ap-search input"),body=host.locator(".ap-scroll");
 if(mode!=="immediate typing")await p.evaluate(()=>{fx.hook=d=>d.action==="catalog"&&d.query==="B"?new Promise(resolve=>fx.releaseTypedCatalog=()=>resolve({items:[fx.app],next:null,pins:[]})):undefined;});
 await tab("Browse").focus();
 for(const name of ["Shared","Updates"]){await p.keyboard.press("Tab");assert.ok(await tab(name).evaluate(e=>e===document.activeElement));}
 await p.keyboard.press("Tab");assert.ok(await search.evaluate(e=>e===document.activeElement));
 // Type immediately, without a layout-settling wait or refocusing input.
 await p.keyboard.type("B");assert.equal(await search.inputValue(),"B");
 const measure=()=>search.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),r=e.getBoundingClientRect(),b=e.closest(".ap-scroll");return {focus:e===document.activeElement,active:document.activeElement.tagName,text:e.value,caret:e.selectionStart,full:g.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),height:r.height,visible:Math.max(0,Math.min(r.bottom,g.clip.bottom)-Math.max(r.top,g.clip.top)),scroll:b.scrollTop,max:b.scrollHeight-b.clientHeight,rect:r.toJSON(),clip:g.clip};});
 const immediate=await measure();let chosen,newer;
 if(mode!=="immediate typing"){
  await p.waitForFunction(()=>!!fx.releaseTypedCatalog);
  if(mode==="reader wheel"){
   const parked=await measure();assert.ok(parked.focus&&parked.scroll>20,JSON.stringify(parked));
   await body.evaluate(e=>{window.ended=false;e.addEventListener("scrollend",()=>window.ended=true,{once:true});});
   const b=await body.boundingBox();await p.mouse.move(b.x+b.width/2,b.y+b.height-8);await p.mouse.wheel(0,-parked.scroll);await p.waitForFunction(()=>window.ended);
   chosen=await measure();assert.ok(chosen.focus&&!chosen.full&&chosen.scroll<parked.scroll-20,JSON.stringify({parked,chosen}));
  }else{
   await p.keyboard.press("Tab");chosen=await measure();assert.ok(!chosen.focus&&chosen.active==="SELECT",JSON.stringify(chosen));newer=await p.evaluateHandle(()=>document.activeElement);
  }
  await p.evaluate(()=>fx.releaseTypedCatalog());
 }
 await host.getByText("Build status",{exact:true}).waitFor();await p.waitForTimeout(650);const final=await measure();
 console.log("R5_TYPED_DIRECTORY",JSON.stringify({dir,mode,immediate,chosen,final}));assert.equal(final.text,"B");assert.equal(final.caret,1);
 if(mode==="immediate typing")assert.ok(final.focus&&final.full&&final.hit,JSON.stringify(final));
 else if(mode==="reader wheel")assert.ok(final.focus&&!final.full&&Math.abs(final.scroll-chosen.scroll)<=1,JSON.stringify({chosen,final}));
 else {assert.ok(!final.focus&&await newer.evaluate(el=>el.isConnected&&el===document.activeElement)&&Math.abs(final.scroll-chosen.scroll)<=1,JSON.stringify({chosen,final}));await newer.dispose();}
 assert.equal((await calls(p,"catalog")).filter(d=>d.query==="B").length,1);assert.deepEqual(await calls(p,"call"),[]);
});

for(const width of [320,1180])for(const mode of ["same page","later page"])
test("App operation picker distinguishes coincident exact tools · "+width+" "+mode,async t=>{
 const p=await mount(t,width,760);
 await p.evaluate(mode=>{
   const first={...fx.tool,name:"status_a",title:"Check current status",description:"Read the current result.",
     inputSchema:{type:"object",properties:{scope:{type:"string",title:"Scope for A"}}}};
   const second={...first,name:"status_b",inputSchema:{type:"object",properties:{scope:{type:"string",title:"Scope for B"}}}};
   const ordinary={...first,name:"ordinary",title:"Ordinary view",description:"Read a separate result."};
   const tools=[first,second,ordinary];
   fx.hook=data=>{
     if(data.action==="tools")return mode==="later page"?
       (data.cursor?{items:[second],next:null}:{items:[first,ordinary],next:1}):{items:tools,next:null};
     if(data.action==="describe")return {item:tools.find(tool=>tool.name===data.tool&&tool.version===data.version)};
   };
   fx.open();
 },mode);
 const panel=p.locator(".apps-host"),rows=panel.locator(".ap-list .ap-row"),ordinary=panel.getByRole("button",{name:"Ordinary view Read a separate result.",exact:true});
 await ordinary.waitFor();const same=await ordinary.elementHandle(),oldText=await ordinary.innerText(),oldAX=await ordinary.ariaSnapshot();
 if(mode==="later page"){
   const first=panel.getByRole("button",{name:"Check current status Read the current result.",exact:true});
   await first.waitFor();assert.equal(await first.locator(".ap-operation-key").count(),0);
   await byName(p,"Show more").press("Enter");
 }
 await p.waitForFunction(()=>document.querySelectorAll(".ap-list .ap-row").length===3);
 const marks=await rows.evaluateAll(els=>els.map(el=>({text:el.innerText,mark:el.querySelector(".ap-operation-key")?.textContent??null})));
 const axis=await Promise.all((await rows.all()).map(row=>row.ariaSnapshot()));
 console.log("APP_OPERATION_IDENTITY",JSON.stringify({width,mode,marks,axis}));
 assert.equal(await panel.getByRole("button",{name:"Check current status Read the current result. status_a",exact:true}).count(),1);
 const second=panel.getByRole("button",{name:"Check current status Read the current result. status_b",exact:true});
 assert.equal(await second.count(),1);
 assert.deepEqual(marks.map(m=>m.mark).filter(Boolean).sort(),["status_a","status_b"]);
 assert.equal(await ordinary.innerText(),oldText);assert.equal(await ordinary.ariaSnapshot(),oldAX);
 assert.ok(await same.evaluate(el=>el.isConnected));
 await second.focus();
 const visible=await second.locator(".ap-operation-key").evaluate(async el=>{
   const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect();
   return {full:elementPlacement(el)?.full,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
 });
 assert.deepEqual(visible,{full:true,hit:true});
 await p.keyboard.press("Enter");await p.getByLabel("Scope for B",{exact:true}).waitFor();
 assert.deepEqual((await calls(p,"describe")).map(d=>[d.tool,d.version]),[["status_b","v1"]]);
 assert.equal((await calls(p,"call")).length,0);
 assert.equal((await calls(p,"preferences")).length,0);
});

for(const width of [320,1180])test("App operation picker reserves generated names and resets search marks · "+width,async t=>{
 const p=await mount(t,width,760);
 await p.evaluate(()=>{
   const first={...fx.tool,name:"status_a",title:"Check current status",description:"Read the current result."};
   const second={...first,name:"status_b"};
   // This authored description already looks like the first generated label.
   const reserved={...first,name:"reserved",description:"Read the current result. status_a"};
   const ordinary={...first,name:"ordinary",title:"Ordinary view",description:"Read a separate result."};
   const tools=[first,second,reserved,ordinary];
   fx.hook=data=>data.action==="tools"?{items:data.query==="status_a"?[first]:tools,next:null}:undefined;
   fx.open();
 });
 const panel=p.locator(".apps-host"),rows=panel.locator(".ap-list .ap-row"),search=panel.getByLabel("Find an operation");
 const ordinary=panel.getByRole("button",{name:"Ordinary view Read a separate result.",exact:true});
 const assertProjection=async()=>{
   await p.waitForFunction(()=>document.querySelectorAll(".ap-list .ap-row").length===4);
   for(const name of ["Check current status Read the current result. status_a",
     "Check current status Read the current result. status_b",
     "Check current status Read the current result. status_a reserved",
     "Ordinary view Read a separate result."])
     assert.equal(await panel.getByRole("button",{name,exact:true}).count(),1,name);
   assert.equal(await ordinary.locator(".ap-operation-key").count(),0);
   assert.deepEqual((await rows.locator(".ap-operation-key").allTextContents()).sort(),["reserved","status_a","status_b"]);
 };
 await ordinary.waitFor();await assertProjection();
 const normal={text:await ordinary.innerText(),ax:await ordinary.ariaSnapshot(),
   dimensions:await ordinary.evaluate(el=>{const r=el.getBoundingClientRect();return [r.width,r.height];})};
 await search.fill("status_a");await search.press("Enter");
 const only=panel.getByRole("button",{name:"Check current status Read the current result.",exact:true});
 await only.waitFor();assert.equal(await rows.count(),1);assert.equal(await only.locator(".ap-operation-key").count(),0);
 assert.ok(await search.evaluate(el=>el===document.activeElement));
 await search.fill("");await search.press("Enter");await ordinary.waitFor();await assertProjection();
 const reset={text:await ordinary.innerText(),ax:await ordinary.ariaSnapshot(),
   dimensions:await ordinary.evaluate(el=>{const r=el.getBoundingClientRect();return [r.width,r.height];})};
 console.log("APP_OPERATION_IDENTITY_RESET",JSON.stringify({width,normal,reset}));
 assert.deepEqual(reset,normal);assert.ok(await search.evaluate(el=>el===document.activeElement));
 assert.equal((await calls(p,"describe")).length,0);assert.equal((await calls(p,"call")).length,0);
});

for(const scale of [2,3])test("App operation picker exact enlarged RTL marker is fully readable · 320 "+scale+"x",async t=>{
 const p=await mount(t,320,760);
 const names=["status_for_current_linked_workspace_record_a","status_for_current_linked_workspace_record_b"];
 await p.evaluate(names=>{
   document.documentElement.dir="rtl";
   const tools=names.map(name=>({...fx.tool,name,title:"Check current status",description:"Read the current result."}));
   fx.hook=data=>data.action==="tools"?{items:tools,next:null}:undefined;
   fx.open();
 },names);
 const panel=p.locator(".apps-host"),row=panel.locator(".ap-row").filter({hasText:names[1]}),marker=row.locator(".ap-operation-key");
 await marker.waitFor();
 await panel.evaluate((el,scale)=>{
   const nodes=[el,...el.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
   nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*scale+"px","important"));
 },scale);
 await row.focus();
 const actual=await marker.evaluate(async el=>{
   const {elementPlacement}=await import("/ui.js"),row=el.closest(".ap-row"),port=el.closest(".ap-scroll");
   const n=el.firstChild,range=new Range(),rects=()=>[...range.getClientRects()].filter(r=>r.width>0&&r.height>0);
   let total=0,positive=0,full=0,hit=0;
   for(let i=0;i<n.length;i++){
     if(/\s/.test(n.data[i]))continue;
     total++;range.setStart(n,i);range.setEnd(n,i+1);
     let parts=rects();if(parts.length!==1)continue;positive++;
     let g=parts[0],placement=elementPlacement(el);
     port.scrollTop+=g.top+g.height/2-(placement.clip.top+placement.clip.bottom)/2;
     parts=rects();if(parts.length!==1)continue;
     g=parts[0];placement=elementPlacement(el);
     const owner=el.getBoundingClientRect(),clip=placement.clip;
     full+=Number(g.left>=Math.max(clip.left,owner.left)-.5&&g.right<=Math.min(clip.right,owner.right)+.5&&
       g.top>=Math.max(clip.top,owner.top)-.5&&g.bottom<=Math.min(clip.bottom,owner.bottom)+.5);
     hit+=Number(el.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)));
   }
   return {total,positive,full,hit,focused:row===document.activeElement,text:el.textContent,
     rowWidth:row.clientWidth,rowScroll:row.scrollWidth,portWidth:port.clientWidth,portScroll:port.scrollWidth,
     root:document.documentElement.scrollWidth,viewport:innerWidth};
 });
 console.log("APP_OPERATION_IDENTITY_RTL",JSON.stringify({scale,actual}));
 assert.equal(actual.text,names[1]);assert.equal(actual.total,names[1].length);
 assert.ok(actual.positive===actual.total&&actual.full===actual.total&&actual.hit===actual.total&&actual.focused&&
   actual.rowScroll<=actual.rowWidth+1&&actual.portScroll<=actual.portWidth+1&&actual.root<=actual.viewport,JSON.stringify(actual));
 assert.equal(await panel.getByRole("button",{name:"Check current status Read the current result. "+names[1],exact:true}).count(),1);
 assert.equal((await calls(p,"describe")).length,0);assert.equal((await calls(p,"call")).length,0);
});

const audience="#Fictional monthly reporting coordination channel — North · Thread #93 · 6 members";
for(const width of [320,1180])for(const mode of ["same","changed","stamp","newer","newer-pending"])test("Reviewed destination actual passive read "+width+" "+mode,async t=>{
 const p=await mount(t,width,640);await p.evaluate(a=>{
 fx.hook=d=>d.action==="preview"?{audience:a,stamp:"audience",choices:[],title:fx.records.get(d.source).summary}:null;
 fx.open();
 },audience);
 await fill(p);await click(p,"Run privately");await click(p,"Share…");await byName(p,"Share snapshot").waitFor();
 await p.addStyleTag({content:".ap-destination{font-size:39px!important}"});
 const dst=p.getByRole("region",{name:"Reviewed destination"});await dst.waitFor();
 const old=await dst.elementHandle(),oldShare=await byName(p,"Share snapshot").elementHandle();
 await byName(p,"Back").focus();
 for(let i=0;i<30&&!(await dst.evaluate(e=>document.activeElement===e));i++)await p.keyboard.press("Tab");
 const sample=()=>p.evaluate(()=>{const e=document.querySelector(".ap-destination"),b=document.querySelector(".ap-scroll"),f=document.activeElement;return {focus:f===e?"destination":f.getAttribute("aria-label")||f.className||f.tagName,keyboard:e.matches(":focus-visible"),scroll:e.scrollTop,max:e.scrollHeight-e.clientHeight,outer:b.scrollTop,audience:e.textContent};});
 let prior=await sample();assert.equal(prior.focus,"destination");assert.ok(prior.keyboard&&prior.max>0,JSON.stringify(prior));
 await p.keyboard.press("End");await p.waitForFunction(()=>{const e=document.querySelector(".ap-destination");return Math.abs(e.scrollTop-(e.scrollHeight-e.clientHeight))<=1;});
 const before=await sample();
 if(mode==="newer")await byName(p,"Expand app").focus();
 await p.evaluate(({a,mode})=>{
   const preview=d=>({audience:mode==="changed"?a+" (revised)":a,stamp:mode==="changed"||mode==="stamp"?"new":"audience",choices:[],title:fx.records.get(d.source).summary});
   fx.hook=d=>d.action==="preview"?(mode==="newer-pending"?new Promise(resolve=>fx.finishPreview=()=>resolve(preview(d))):preview(d)):null;
   return fx.panel.refresh("fresh-workspace-revision");
 },{a:audience,mode});
 if(mode==="newer-pending"){
   await p.waitForFunction(()=>typeof fx.finishPreview==="function");await byName(p,"Expand app").focus();
   await p.evaluate(()=>fx.finishPreview());
 }
 await p.waitForFunction(e=>!e.isConnected,old);await dst.waitFor();
 await p.evaluate(()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok))));
 const after=await sample();console.log("DESTINATION_WITNESS",JSON.stringify({width,mode,before,after}));
 assert.equal(await oldShare.evaluate(e=>e.isConnected),false);assert.ok(await byName(p,"Share snapshot").isEnabled());
 assert.equal((await calls(p,"share")).length,0);assert.equal((await calls(p,"call")).length,1);assert.equal((await calls(p,"preview")).length,2);
 if(mode==="same"){assert.equal(after.focus,"destination");assert.ok(Math.abs(after.scroll-before.scroll)<=1,JSON.stringify({before,after}));assert.equal(after.outer,before.outer);}
 if(mode==="changed"){assert.equal(after.focus,"ap-heading");assert.equal(after.scroll,0);assert.ok(after.audience.endsWith("revised)"));}
 if(mode==="stamp"){assert.equal(after.focus,"ap-heading");assert.equal(after.scroll,0);assert.equal(after.audience,"To "+audience);}
 if(mode.startsWith("newer"))assert.equal(after.focus,"Expand app");
});

// A transient read failure remains a safe exit screen. After a new exact
// catalog read succeeds, that screen must explain the current recovery;
// it must never reopen the app or restore old controls by itself.
for(const width of [320,1180])for(const mode of ["stationary","newer","repeated-failure","definite"])
test("Apps overview recovery · actual accepted lookup "+width+" "+mode,async t=>{
 const p=await mount(t,width,640);
 await p.evaluate(()=>{
   fx.app.view_stamp="fixture-view";
   fx.hook=d=>d.action==="tools"?{items:[fx.tool,{...fx.tool,name:"build_checks",title:"Inspect other checks"}],next:null}:null;
   fx.open();
 });
 await byName(p,"Check build status Inspect checks and available release windows.").waitFor();
 const overview=await p.locator(".ap-description").elementHandle(),beforeCalls=await calls(p,"tools");
 assert.equal(beforeCalls.length,1);
 await p.evaluate(mode=>{
   fx.hook=d=>{if(d.action==="catalog")throw Object.assign(Error(mode==="definite"?"This app is unavailable.":"Fictional transient failure"),{status:mode==="definite"?403:503});};
   return fx.panel.refresh("temporary-failure");
 },mode);
 const browse=byName(p,"Browse apps"),notice=p.locator(".ap-content [role=status]");
 await browse.waitFor();const oldBrowse=await browse.elementHandle(),oldNotice=await notice.elementHandle();
 const failureText=mode==="definite"?"This app is unavailable.":"Couldn’t load this right now. Check your connection and try again.";
 assert.equal(await notice.textContent(),failureText);assert.equal(await overview.evaluate(e=>e.isConnected),false);
 await browse.focus();await p.keyboard.press("Shift+Tab");await p.keyboard.press("Tab");
 assert.ok(await browse.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 if(mode==="newer")await byName(p,"Expand app").focus();
 const before=await p.evaluate(()=>document.activeElement.getAttribute("aria-label")||document.activeElement.textContent);
 const readsBefore=(await calls(p,"catalog")).length;
 await p.evaluate(mode=>{
   fx.hook=mode==="repeated-failure"?d=>{if(d.action==="catalog")throw Object.assign(Error("Still unavailable"),{status:503});}:null;
   return fx.panel.refresh("second-current-read");
 },mode);
 assert.equal((await calls(p,"catalog")).length,readsBefore+1);
 const actual=await p.evaluate(()=>({text:document.querySelector(".ap-content [role=status]")?.textContent,
   focus:document.activeElement.getAttribute("aria-label")||document.activeElement.textContent,body:document.querySelector(".ap-content")?.innerText}));
 console.log("APP_OVERVIEW_RECOVERY",JSON.stringify({width,mode,before,actual}));
 const success=mode==="stationary"||mode==="newer";
 assert.equal(actual.text,success?"App lookup is available again. Browse apps to reopen it.":failureText);
 assert.equal(await overview.evaluate(e=>e.isConnected),false);
 assert.equal(await p.locator(".ap-description").count(),0);
 if(mode!=="repeated-failure"){
   assert.ok(await oldBrowse.evaluate(e=>e.isConnected));assert.ok(await oldNotice.evaluate(e=>e.isConnected));
   assert.equal(actual.focus,before);
 }
 if(mode==="newer")assert.equal(actual.focus,"Expand app");
 assert.ok(await browse.evaluate(async e=>{
   const {elementPlacement}=await import("/ui.js"),r=e.getBoundingClientRect();
   return elementPlacement(e)?.full&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
 }));
 if(mode==="stationary"){
   // Another successful check must not churn the settled status, and a
   // later outage must still be represented truthfully on this exit view.
   const settled=await notice.elementHandle();
   await p.evaluate(()=>fx.panel.refresh("still-current"));
   assert.ok(await settled.evaluate(e=>e.isConnected));
   assert.equal(await notice.textContent(),"App lookup is available again. Browse apps to reopen it.");
   await p.evaluate(()=>{
     fx.hook=d=>{if(d.action==="catalog")throw Object.assign(Error("Next outage"),{status:503});};
     return fx.panel.refresh("another-failure");
   });
   assert.equal(await notice.textContent(),failureText);
   await p.evaluate(()=>{fx.hook=null;return fx.panel.refresh("another-recovery");});
   assert.equal(await notice.textContent(),"App lookup is available again. Browse apps to reopen it.");
   assert.equal((await calls(p,"catalog")).length,readsBefore+4);
 }
 assert.equal((await calls(p,"tools")).length,1);
 for(const op of ["call","describe","preferences","share","vote","acknowledge"])assert.deepEqual(await calls(p,op),[]);
});

for(const [width,mode,dir,scale] of [[320,"same page","ltr",1],[1180,"later page","ltr",1],[320,"later page","rtl",2],[1180,"same page","rtl",2]])
test("App operation picker retains selected exact identity in opened form · "+width+" "+mode+" "+dir+" "+scale+"x",async t=>{
 const p=await mount(t,width,760);
 await p.evaluate(({mode,dir})=>{
   document.documentElement.dir=dir;
   const first={...fx.tool,name:"status_a",title:"Check current status",description:"Read the current result.",
     inputSchema:{type:"object",properties:{scope:{type:"string",title:"Scope"}}}};
   const second={...first,name:"status_b"},ordinary={...first,name:"ordinary",title:"Ordinary view",description:"Read a separate result."};
   const tools=[first,second,ordinary];
   fx.hook=data=>{
     if(data.action==="tools"){
       if(data.query==="status_a")return {items:[first],next:null};
       return mode==="later page"?(data.cursor?{items:[second],next:null}:{items:[first,ordinary],next:1}):{items:tools,next:null};
     }
     if(data.action==="describe")return {item:tools.find(tool=>tool.name===data.tool&&tool.version===data.version)};
   };
   fx.open();
 },{mode,dir});
 const panel=p.locator(".apps-host"),rows=panel.locator(".ap-list .ap-row"),form=panel.locator(".ap-form"),search=panel.getByLabel("Find an operation");
 const ordinary=panel.getByRole("button",{name:"Ordinary view Read a separate result.",exact:true});
 await ordinary.waitFor();
 if(mode==="later page")await byName(p,"Show more").press("Enter");
 await p.waitForFunction(()=>document.querySelectorAll(".ap-list .ap-row").length===3);
 const keyRow=key=>panel.getByRole("button",{name:"Check current status Read the current result. "+key,exact:true});
 const records=[];
 for(const key of ["status_a","status_b"]){
   const row=keyRow(key);await row.waitFor();await row.focus();await p.keyboard.press("Enter");
   await panel.getByLabel("Scope",{exact:true}).waitFor();await form.waitFor();
   if(scale===2)await form.evaluate((el,scale)=>{const nodes=[el,...el.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*scale+"px","important"));},scale);
   const mark=form.locator(".ap-operation-key");
   let glyphs=null;
   if(await mark.count()){
     await mark.scrollIntoViewIfNeeded();
     glyphs=await mark.evaluate(async el=>{
       const {elementPlacement}=await import("/ui.js"),clip=elementPlacement(el)?.clip,n=el.firstChild,range=new Range(),out=[];
       for(let i=0;i<n.length;i++){
         range.setStart(n,i);range.setEnd(n,i+1);const r=range.getBoundingClientRect();
         out.push({c:n.data[i],positive:r.width>0&&r.height>0,full:r.left>=clip.left-.5&&r.right<=clip.right+.5&&r.top>=clip.top-.5&&r.bottom<=clip.bottom+.5,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))});
       }
       return out;
     });
   }
   records.push({key,text:await form.innerText(),ax:await form.ariaSnapshot(),marker:await mark.count()?await mark.textContent():null,glyphs});
   const field=panel.getByLabel("Scope",{exact:true});await field.focus();await field.scrollIntoViewIfNeeded();assert.ok(await field.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),r=e.getBoundingClientRect();return e===document.activeElement&&elementPlacement(e)?.full&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}));
   await byName(p,"Back").press("Enter");await row.waitFor();
   assert.ok(await row.evaluate(e=>e===document.activeElement));
 }
 console.log("OPENED_OPERATION_IDENTITY",JSON.stringify({width,mode,dir,scale,records}));
 assert.deepEqual(records.map(r=>r.marker),["status_a","status_b"]);
 for(const r of records){assert.ok(r.ax.includes(r.key)&&r.glyphs?.length===r.key.length&&r.glyphs.every(g=>g.positive&&g.full&&g.hit),JSON.stringify(r));}
 for(const row of [ordinary]){
   await row.press("Enter");await panel.getByLabel("Scope",{exact:true}).waitFor();assert.equal(await form.locator(".ap-operation-key").count(),0);
   await byName(p,"Back").press("Enter");await row.waitFor();assert.ok(await row.evaluate(e=>e===document.activeElement));
 }
 await search.fill("status_a");await search.press("Enter");
 const only=panel.getByRole("button",{name:"Check current status Read the current result.",exact:true});await only.waitFor();assert.equal(await rows.count(),1);
 await only.press("Enter");await panel.getByLabel("Scope",{exact:true}).waitFor();assert.equal(await form.locator(".ap-operation-key").count(),0);
 assert.deepEqual((await calls(p,"describe")).map(d=>d.tool),["status_a","status_b","ordinary","status_a"]);
 assert.equal((await calls(p,"call")).length,0);assert.equal((await calls(p,"preferences")).length,0);
});

for(const width of [320,1180])for(const view of ["Shared","Updates"])
test("Apps shared exact event identities "+width+" "+view,async t=>{
 const p=await mount(t,width,640,{guest:width===320});
 await p.evaluate(()=>{
  fx.shared=[41,42].map((event,i)=>({event,app:fx.app.id,name:fx.app.name,provider:fx.app.provider,revision:fx.app.revision,
   tool:fx.tool.name,mode:"live",author:"Ari",audience:"Release · 6 members",destination:fx.ctx.destination,
   summary:"Release ready.",stamp:"stamp"+event,choices:["Tuesday","Thursday"],counts:[i,0],choice:null,updated:1800000000,
   data:{build:i?"Build B has distinct evidence":"Build A has distinct evidence",release_windows:["Tuesday","Thursday"]}}));
  fx.hook=d=>{
   if(d.action==="shared")return {items:d.events?fx.shared.filter(c=>d.events.includes(c.event)):fx.shared.slice().reverse(),next:null};
   if(d.action==="updates")return {items:fx.shared,after:52,more:false};
  };
  fx.panel.shared();
 });
 await click(p,view);const host=p.locator(".ap-panel"),rows=host.locator(".ap-row");
 await rows.nth(1).waitFor();
 const ids=[41,42],labels={},snapshots={};
 for(const id of ids){
  const row=host.locator('.ap-row[data-return-key="'+id+'"]');
  labels[id]=await row.innerText();snapshots[id]=await row.ariaSnapshot();
 }
 const exact=[];
 for(const id of ids){
  const row=host.locator('.ap-row[data-return-key="'+id+'"]');await row.focus();await p.keyboard.press("Enter");
  const card=host.locator('[data-app-event="'+id+'"]');await card.waitFor();
  await card.getByText(id===41?"Build A has distinct evidence":"Build B has distinct evidence",{exact:true}).waitFor();
  exact.push((await calls(p,"shared")).filter(d=>d.events).at(-1).events);
  await click(p,"Back");await host.locator('.ap-row[data-return-key="'+id+'"]').waitFor();
 }
 console.log("APPS_SHARED_EVENT",JSON.stringify({width,view,labels,snapshots,exact}));
 assert.deepEqual(exact,[[41],[42]]);
 assert.notEqual(labels[41],labels[42]);assert.notEqual(snapshots[41],snapshots[42]);
 assert.ok(labels[41].includes("Message #41")&&labels[42].includes("Message #42"));
 assert.ok(snapshots[41].includes("Message #41")&&snapshots[42].includes("Message #42"));
 assert.ok((await p.evaluate(()=>fx.calls)).every(d=>["catalog","shared","updates"].includes(d.action)));
 assert.deepEqual(await p.evaluate(()=>[fx.writes.size,fx.shared.length]),[0,2]);
});

for(const width of [320,1180])for(const view of ["Shared","Updates"])
test("Apps shared event identity stable through exact pagination "+width+" "+view,async t=>{
 const p=await mount(t,width,640,{guest:width===320});
 await p.evaluate(()=>{
  fx.shared=Array.from({length:13},(_,i)=>({event:41+i,app:fx.app.id,name:fx.app.name,provider:fx.app.provider,revision:fx.app.revision,
   tool:fx.tool.name,mode:"live",author:"Ari",audience:"Release · 6 members",destination:fx.ctx.destination,
   summary:i===0||i===12?"Release ready.":"Earlier result "+i,stamp:"stamp"+i,choices:["Tuesday","Thursday"],
   counts:[0,0],choice:null,updated:1800000000,data:{build:"Build "+i,release_windows:["Tuesday","Thursday"]}}));
  fx.hook=d=>{
   if(d.action==="shared"){
    if(d.events)return {items:fx.shared.filter(c=>d.events.includes(c.event)),next:null};
    const items=fx.shared.slice().reverse().filter(c=>!d.cursor||c.event<d.cursor);
    return {items:items.slice(0,12),next:items.length>12?items[11].event:null};
   }
   if(d.action==="updates"){
    const offset=d.after?d.after-100:0,items=fx.shared.slice(offset,offset+12);
    return {items,after:100+offset+items.length,more:offset+items.length<fx.shared.length};
   }
  };
  fx.panel.shared();
 });
 await click(p,view);const host=p.locator(".ap-panel"),first=view==="Shared"?53:41,last=view==="Shared"?41:53;
 const row=host.locator('.ap-row[data-return-key="'+first+'"]'),tail=host.locator('.ap-row[data-return-key="'+last+'"]');
 await row.waitFor();const retained=await row.elementHandle(),base=await row.innerText(),snapshot=await row.ariaSnapshot();
 await click(p,"Show more");await tail.waitFor();
 assert.equal(await host.locator(".ap-row").count(),13);
 assert.ok(await retained.evaluate(e=>e.isConnected&&e===Array.from(document.querySelectorAll(".ap-panel .ap-row")).find(row=>row.dataset.returnKey===e.dataset.returnKey)));
 assert.equal(await row.innerText(),base);assert.equal(await row.ariaSnapshot(),snapshot);await retained.dispose();
 const other=await tail.innerText();
 // Check the actual marker at enlarged text, where the authored summary can clamp.
 await p.evaluate(scale=>{
  const panel=document.querySelector(".ap-panel"),els=[panel,...panel.querySelectorAll("*")].filter(e=>e instanceof HTMLElement);
  const sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
 },width===320?2:3);
 const marker=row.locator("bdi").filter({hasText:"Message #"+first});
 assert.equal(await marker.count(),1);
 {
  await marker.scrollIntoViewIfNeeded();
  const geometry=await marker.evaluate(async e=>{
   const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),range=document.createRange();range.selectNodeContents(e);
   const rs=[...range.getClientRects()].filter(r=>r.width>0&&r.height>0);
   const inside=rs.every(r=>r.left>=g.clip.left-1&&r.right<=g.clip.right+1&&r.top>=g.clip.top-1&&r.bottom<=g.clip.bottom+1);
   const hit=rs.every(r=>e.closest("button").contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));
   return {pieces:rs.length,inside,hit};
  });
  assert.ok(geometry.pieces>0&&geometry.inside&&geometry.hit,JSON.stringify(geometry));
 }
 assert.ok(base.includes("Message #"+first)&&other.includes("Message #"+last));
 assert.notEqual(base,other);
 if(view==="Updates"){const prior=(await p.evaluate(()=>fx.calls)).length;await host.getByLabel("Filter shared updates").fill("Release ready.");assert.equal(await host.locator(".ap-row:visible").count(),2);assert.equal((await p.evaluate(()=>fx.calls)).length,prior);}
 assert.ok((await p.evaluate(()=>fx.calls)).every(d=>["catalog","shared","updates"].includes(d.action)));
});

// Equal content and metadata can still belong to different shared messages.
// Open only already saved fictional snapshots; no app invocation or vote.
for(const width of [320,1180])for(const view of ["Shared","Updates"])
test("Pass81 exact shared detail visible identity "+width+" "+view,async t=>{
 const p=await mount(t,width,640,{guest:width===320});
 await p.evaluate(()=>{
   fx.shared=[41,42].map(event=>({event,app:fx.app.id,name:fx.app.name,provider:fx.app.provider,revision:fx.app.revision,
    tool:fx.tool.name,mode:"snapshot",author:"Ari",audience:"Release · 6 members",destination:fx.ctx.destination,
    summary:"Release ready.",stamp:"stamp"+event,updated:1800000000,data:{build:"Same fictional evidence",review:"Same result"}}));
   fx.hook=d=>{
     if(d.action==="shared")return {items:d.events?fx.shared.filter(c=>d.events.includes(c.event)):fx.shared.slice().reverse(),next:null};
     if(d.action==="updates")return {items:fx.shared,after:52,more:false};
   };
   fx.panel.shared();
 });
 await click(p,view);const host=p.locator(".ap-panel"),rows=host.locator(".ap-row");await rows.nth(1).waitFor();
 const exact=[],details=[];
 for(const id of [41,42]){
   const row=host.locator('.ap-row[data-return-key="'+id+'"]');
   await row.focus();assert.ok(await row.evaluate(e=>e===document.activeElement));await p.keyboard.press("Enter");
   const card=host.locator('[data-app-event="'+id+'"]');await card.waitFor();await card.getByText("Same fictional evidence",{exact:true}).waitFor();
   const content=host.locator(".ap-content"),raw=await content.innerText(),ax=await content.ariaSnapshot();
   const marker=content.locator("bdi").filter({hasText:new RegExp("^Message #"+id+"$")});
   let visible=null;
   if(await marker.count()===1){
     await marker.scrollIntoViewIfNeeded();
     visible=await marker.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),n=e.firstChild,{rect:r,clip}=elementPlacement(e),glyphs=[];
       for(const m of n.data.matchAll(/\S/gu)){const q=new Range();q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);const g=q.getBoundingClientRect();glyphs.push({c:m[0],rect:g.toJSON(),positive:g.width>0&&g.height>0,full:g.top>=clip.top-.5&&g.bottom<=clip.bottom+.5&&g.left>=clip.left-.5&&g.right<=clip.right+.5,inlineBoxFull:g.left>=r.left-.5&&g.right<=r.right+.5,hit:e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))});}
       return {text:e.textContent,dir:e.dir,rect:r.toJSON(),clip,overflow:[getComputedStyle(e).overflowX,getComputedStyle(e).overflowY],glyphs};});
   }
   details.push({id,raw,ax,visible});exact.push((await calls(p,"shared")).filter(d=>d.events).at(-1).events);
   await byName(p,"Back").press("Enter");await row.waitFor();
   assert.ok(await row.evaluate(e=>e===document.activeElement),"Back restores the exact original shared row");
 }
 console.log("PASS81_SHARED_DETAIL",JSON.stringify({width,view,details,exact}));
 assert.deepEqual(exact,[[41],[42]]);
 assert.notEqual(details[0].raw,details[1].raw,"distinct exact shared message remains visibly distinguishable after opening");
 assert.notEqual(details[0].ax,details[1].ax,"distinct exact shared message remains accessible after opening");
 for(const d of details)assert.ok(d.raw.includes("Message #"+d.id)&&d.ax.includes("Message #"+d.id)&&d.visible?.dir==="ltr"&&d.visible.glyphs.length>0&&d.visible.glyphs.every(g=>g.positive&&g.full&&g.hit),JSON.stringify(d));
 assert.ok((await p.evaluate(()=>fx.calls)).every(d=>["catalog","shared","updates"].includes(d.action)));
 assert.deepEqual(await p.evaluate(()=>[fx.writes.size,fx.shared.length]),[0,2]);
});
// Read-only saved-result Share review, never invoke or confirm.
for(const [width,height,scale,blank=false] of [[320,118,1],[320,118,3],[568,118,2],[320,180,3],[568,240,2],[640,640,1],[320,118,3,true]])for(const dir of ["ltr","rtl"])
test("Pass79 share review short body "+[width,height,scale,dir,blank?"blank":"saved"].join(" "),async t=>{
 const p=await mount(t,width,640),summary=blank?"Fictional blank form":"Fictional saved review",last=blank?"Only the blank form is shared. People with access can fill it privately. Your inputs and results stay out of the chat.":"Last marker omega";
 await p.evaluate(({summary,last,blank})=>{
   fx.records.set("fixture-review",{app:fx.app.id,revision:fx.app.revision,tool:fx.tool.name,version:fx.tool.version,
     request_id:"fixture-review",state:"succeeded",summary,updated:1800000000,present:true,
     data:{first:"Reference observation",review:"Compare the exact recorded output before sharing.",terminal_note:last}});
   fx.hook=d=>d.action==="preview"?{audience:"Fictional review channel · Thread #93 · 6 members",stamp:"audience",choices:[],title:summary,...(blank?{form:true}:{})}:null;
   fx.open();
 },{summary,last,blank});
 if(blank)await byName(p,"Share blank form…").press("Enter");
 else{await click(p,"My results");await p.locator(".ap-row").filter({hasText:summary}).press("Enter");await byName(p,"Share…").press("Enter");}
 await byName(p,blank?"Share form":"Share snapshot").waitFor();
 const pane=p.locator(".ap-scroll"),title=blank?pane.getByText(summary,{exact:true}):pane.locator(".ap-answer"),end=pane.getByText(last,{exact:true});
 await title.waitFor({state:"attached"});await end.waitFor({state:"attached"});
 await p.evaluate(({scale,dir})=>{document.documentElement.dir=dir;const ns=[...document.querySelectorAll(".ap-panel,.ap-panel *")].filter(e=>e instanceof HTMLElement),sizes=ns.map(e=>parseFloat(getComputedStyle(e).fontSize));if(scale!==1)ns.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));},{scale,dir});
 await p.setViewportSize({width,height});await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const sample=()=>p.evaluate(()=>{const body=document.querySelector(".ap-scroll"),bar=document.querySelector(".ap-bar"),top=document.querySelector(".ap-top"),panel=document.querySelector(".ap-panel"),r=body.getBoundingClientRect(),g=e=>e.getBoundingClientRect().toJSON();return {body:g(body),panel:g(panel),top:g(top),bar:g(bar),aperture:body.clientHeight,max:body.scrollHeight-body.clientHeight,scroll:body.scrollTop,bodyHit:r.height>0&&body.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),overflow:body.scrollWidth-body.clientWidth,outer:document.documentElement.scrollWidth-innerWidth,barInBody:bar.parentElement===body,panelScroll:panel.scrollTop,panelMax:panel.scrollHeight-panel.clientHeight};});
 const initial=await sample(),glyphs=async (locator,which=".ap-scroll")=>locator.evaluate((e,which)=>{
   const body=e.closest(which),b=body.getBoundingClientRect(),r=e.getBoundingClientRect(),n=[...e.childNodes].find(x=>x.nodeType===3&&x.data.trim()),out=[];
   if(!n)return {text:e.textContent,box:r.toJSON(),glyphs:out};
   const footer=e.closest(".ap-bar"),fb=footer?.getBoundingClientRect();
   const top=Math.max(0,b.top+body.clientTop,fb?fb.top+footer.clientTop:0),bottom=Math.min(innerHeight,b.top+body.clientTop+body.clientHeight,fb?fb.top+footer.clientTop+footer.clientHeight:innerHeight),left=Math.max(0,b.left+body.clientLeft),right=Math.min(innerWidth,b.left+body.clientLeft+body.clientWidth);
   for(const m of n.data.matchAll(/\S/gu)){const q=new Range();q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);const g=q.getBoundingClientRect();out.push({id:m.index,c:m[0],x:g.x,y:g.y,w:g.width,h:g.height,full:g.width>0&&g.height>0&&g.top>=top-.5&&g.bottom<=bottom+.5&&g.left>=left-.5&&g.right<=right+.5,hit:e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2))});}return {text:e.textContent,box:r.toJSON(),glyphs:out};
 },which);
 if(initial.panelMax>0){
  const panel=p.locator(".ap-panel");
  const delta=Math.min(initial.panelMax,Math.round(initial.body.top-initial.panel.top));
  if(delta>0){
    await panel.evaluate(e=>{window.outerReviewWheel=false;window.outerReviewEnd=false;e.addEventListener("wheel",ev=>{if(ev.isTrusted)window.outerReviewWheel=true},{once:true,passive:true});e.addEventListener("scrollend",()=>{if(window.outerReviewWheel)window.outerReviewEnd=true},{once:true});});
    await p.mouse.move(initial.top.x+initial.top.width/2,initial.top.y+initial.top.height/2);await p.mouse.wheel(0,delta);
    await p.waitForFunction(()=>window.outerReviewWheel&&window.outerReviewEnd,undefined,{timeout:2000});
  }
 }
 const exposed=await sample(),readings=[];
 async function readTarget(target,port,which){
     const wanted=new Set(),painted=new Set();let nativeWheels=0;
     const first=await glyphs(target,which);for(const g of first.glyphs)wanted.add(g.id);
     for(const id of wanted){
       let geo=await glyphs(target,which),g=geo.glyphs.find(x=>x.id===id);
       if(!g.full||!g.hit){
         const s=await port.evaluate(e=>{const b=e.getBoundingClientRect(),top=Math.max(0,b.top+e.clientTop),bottom=Math.min(innerHeight,b.top+e.clientTop+e.clientHeight),x=b.x+b.width/2,y=(top+bottom)/2;return {x,y,hit:top<bottom&&e.contains(document.elementFromPoint(x,y)),scroll:e.scrollTop,max:e.scrollHeight-e.clientHeight};});
         const delta=Math.round(g.y+g.h/2-s.y),desired=Math.max(0,Math.min(s.max,s.scroll+delta));
         if(Math.abs(desired-s.scroll)>1&&s.hit){
           await port.evaluate(e=>{window.shareReviewWheel=false;window.shareReviewEnd=false;e.addEventListener("wheel",ev=>{if(ev.isTrusted)window.shareReviewWheel=true},{once:true,passive:true});e.addEventListener("scrollend",()=>{if(window.shareReviewWheel)window.shareReviewEnd=true},{once:true});});
           await p.mouse.move(s.x,s.y);await p.mouse.wheel(0,desired-s.scroll);
           await p.waitForFunction(()=>window.shareReviewWheel&&window.shareReviewEnd,undefined,{timeout:2000});nativeWheels++;
         }
         geo=await glyphs(target,which);g=geo.glyphs.find(x=>x.id===id);
       }
       if(!g.full||!g.hit||painted.has(id))continue;
       const visible=geo.glyphs.filter(x=>x.full&&x.hit);
       const clip={x:Math.max(0,Math.floor(Math.min(...visible.map(x=>x.x)))),y:Math.max(0,Math.floor(Math.min(...visible.map(x=>x.y))))};
       clip.width=Math.min(width,Math.ceil(Math.max(...visible.map(x=>x.x+x.w))))-clip.x;clip.height=Math.min(height,Math.ceil(Math.max(...visible.map(x=>x.y+x.h))))-clip.y;
       const before=await p.screenshot({clip,animations:"disabled",caret:"hide",scale:"css"}),saved=await target.getAttribute("style");
       await target.evaluate(e=>e.style.setProperty("color","transparent","important"));let blank;
       try{blank=await p.screenshot({clip,animations:"disabled",caret:"hide",scale:"css"})}finally{await target.evaluate((e,s)=>s===null?e.removeAttribute("style"):e.setAttribute("style",s),saved);}
       assert.deepEqual(await glyphs(target,which),geo);
       const ink=await p.evaluate(async({bytes,clip,visible})=>{
         const decode=async bytes=>{const im=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"}));const c=document.createElement("canvas");c.width=im.width;c.height=im.height;const ctx=c.getContext("2d");ctx.drawImage(im,0,0);return {w:c.width,h:c.height,d:ctx.getImageData(0,0,c.width,c.height).data};};
         const [a,b]=await Promise.all(bytes.map(decode));return visible.filter(g=>{for(let y=Math.max(0,Math.floor(g.y-clip.y));y<Math.min(a.h,Math.ceil(g.y+g.h-clip.y));y++)for(let x=Math.max(0,Math.floor(g.x-clip.x));x<Math.min(a.w,Math.ceil(g.x+g.w-clip.x));x++){const i=4*(y*a.w+x);if(Math.max(...[0,1,2].map(j=>Math.abs(a.d[i+j]-b.d[i+j])))>16)return true;}return false;}).map(g=>g.id);
       },{bytes:[[...before],[...blank]],clip,visible});for(const id of ink)painted.add(id);
     }
     return {text:first.text,total:wanted.size,ink:painted.size,nativeWheels,first,last:await glyphs(target,which)};
 }
 if(exposed.bodyHit&&exposed.aperture>0)for(const target of [title,end])readings.push(await readTarget(target,pane,".ap-scroll"));
 else readings.push(await glyphs(title),await glyphs(end));
 const destination=p.getByRole("region",{name:"Reviewed destination"}),share=byName(p,blank?"Share form":"Share snapshot"),close=byName(p,"Close Apps"),back=byName(p,"Back");
 const control=el=>el.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),x=elementPlacement(e),r=e.getBoundingClientRect();return {text:e.textContent,focus:e===document.activeElement,keyboard:e.matches(":focus-visible"),full:x?.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),rect:r.toJSON(),clip:x?.clip};});
 const controls=[];await back.focus();for(let i=0;i<12;i++){
   await p.keyboard.press("Tab");
   for(const [key,l] of [["close",close],["destination",destination],["share",share]])if(await l.evaluate(e=>e===document.activeElement)&&!controls.some(x=>x.key===key))controls.push({key,...await control(l)});
   if(controls.length===3)break;
 }
 const footerReadings=[];
 const bar=p.locator(".ap-bar");
 assert.ok(await share.evaluate(e=>e===document.activeElement));footerReadings.push(await readTarget(share,bar,".ap-bar"));
 await p.keyboard.press("Shift+Tab");assert.ok(await destination.evaluate(e=>e===document.activeElement));footerReadings.push(await readTarget(destination,destination,".ap-destination"));
 const reversed=[];for(let i=0;i<12;i++){if(await close.evaluate(e=>e===document.activeElement)){reversed.push(await control(close));break;}await p.keyboard.press("Shift+Tab");}
 console.log("PASS79_SHARE_SHORT",JSON.stringify({width,height,scale,dir,blank,initial,exposed,readings,controls,footerReadings,reversed,after:await sample()}));
 assert.ok(readings.every(x=>x.total>0&&x.ink===x.total)&&footerReadings.every(x=>x.total>0&&x.ink===x.total),JSON.stringify({readings,footerReadings}));
 assert.ok(controls.length===3&&controls.every(c=>c.focus&&c.keyboard&&c.hit&&(c.full||c.rect.height>c.clip.bottom-c.clip.top)));
 assert.ok(reversed.length===1&&reversed[0].full&&reversed[0].hit);

 assert.ok(await title.count()===1&&await end.count()===1);
 assert.deepEqual(await calls(p,"call"),[]);assert.deepEqual(await calls(p,"share"),[]);assert.deepEqual(await calls(p,"preferences"),[]);
 assert.equal((await calls(p,"preview")).length,1);
});

for(const dir of ["ltr","rtl"])for(const mode of ["same","changed","newer","newer pending"])test("Pass79 pressured reviewed destination reauthorization "+dir+" "+mode,async t=>{
 const p=await mount(t,320,640),summary="Fictional saved review",audience="Fictional monthly coordination channel · Thread #93 · 6 members";
 await p.evaluate(({summary,audience})=>{fx.records.set("fixture-review",{app:fx.app.id,revision:fx.app.revision,tool:fx.tool.name,version:fx.tool.version,request_id:"fixture-review",state:"succeeded",summary,updated:1800000000,present:true,data:{marker:"Last marker omega"}});fx.hook=d=>d.action==="preview"?{audience,stamp:"same",choices:[],title:summary}:null;fx.open();},{summary,audience});
 await click(p,"My results");await p.locator(".ap-row").filter({hasText:summary}).press("Enter");await byName(p,"Share…").press("Enter");await byName(p,"Share snapshot").waitFor();
 await p.addStyleTag({content:".ap-panel{font-size:45px!important}.ap-top h2{font-size:51px!important}.ap-panel .ap-btn{font-size:42px!important}.ap-destination{font-size:39px!important}.ap-result .ap-answer{font-size:51px!important}.ap-values{font-size:42px!important}.ap-title{font-size:48px!important}.ap-hint{font-size:39px!important}"});
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);await p.setViewportSize({width:320,height:118});
 const destination=p.getByRole("region",{name:"Reviewed destination"}),back=byName(p,"Back"),close=byName(p,"Close Apps");
 await back.focus();for(let i=0;i<12&&!(await destination.evaluate(e=>e===document.activeElement));i++)await p.keyboard.press("Tab");
 const sample=()=>p.evaluate(async()=>{const e=document.querySelector(".ap-destination"),f=document.querySelector(".ap-panel"),b=document.querySelector(".ap-bar"),body=document.querySelector(".ap-scroll"),active=document.activeElement;
  const {elementPlacement}=await import("/ui.js"),g=e&&elementPlacement(e),r=e?.getBoundingClientRect();return {outer:f.scrollTop,outerMax:f.scrollHeight-f.clientHeight,body:body.scrollTop,footer:b.scrollTop,destination:e?.scrollTop,focus:active===e?"destination":active.getAttribute("aria-label")||active.className,activeFull:elementPlacement(active)?.full,activeHit:(()=>{const a=active.getBoundingClientRect();return active.contains(document.elementFromPoint(a.x+a.width/2,a.y+a.height/2))})(),full:g?.full,hit:!!r&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
 const before=await sample();assert.ok(before.focus==="destination"&&before.full&&before.hit&&before.outer>0,JSON.stringify(before));
 await p.keyboard.press("End");await p.waitForFunction(()=>{const e=document.querySelector(".ap-destination");return e.scrollTop>0&&Math.abs(e.scrollTop-(e.scrollHeight-e.clientHeight))<=1;});
 const parked=await sample();
 if(mode==="newer"){await close.focus();assert.ok(await close.evaluate(e=>e===document.activeElement));}
 const old=await destination.elementHandle();
 await p.evaluate(({summary,audience,mode})=>{const result={audience:mode==="changed"?audience+" (revised)":audience,stamp:mode==="changed"?"changed":"same",choices:[],title:summary};fx.hook=d=>d.action==="preview"?(mode==="newer pending"?new Promise(resolve=>fx.finishPreview=()=>resolve(result)):result):null;if(mode==="newer pending"){fx.panel.refresh("fresh-workspace-revision");return;}return fx.panel.refresh("fresh-workspace-revision");},{summary,audience,mode});
 if(mode==="newer pending"){await p.waitForFunction(()=>typeof fx.finishPreview==="function");await close.focus();assert.ok(await close.evaluate(e=>e===document.activeElement));await p.evaluate(()=>fx.finishPreview());}
 await p.waitForFunction(e=>!e.isConnected,old);await destination.waitFor();await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const after=await sample();console.log("PRESSURED_DESTINATION",JSON.stringify({dir,mode,before,parked,after}));
 if(mode==="same")assert.ok(after.focus==="destination"&&after.full&&after.hit&&Math.abs(after.outer-parked.outer)<=1&&Math.abs(after.destination-parked.destination)<=1,JSON.stringify({parked,after}));
 if(mode==="changed")assert.ok(after.focus==="ap-heading"&&after.activeFull&&after.activeHit,JSON.stringify(after));
 if(mode.startsWith("newer"))assert.ok(after.focus==="Close Apps"&&after.activeFull&&after.activeHit,JSON.stringify(after));
 assert.deepEqual(await calls(p,"call"),[]);assert.deepEqual(await calls(p,"share"),[]);
});

// Choose an actual reachable reader line using the current engine's layout.
// A fixed outer/body offset can bisect every enlarged glyph in a short
// aperture. Every setup scroll below must be a completed native wheel.
async function parkPreviewHeader(p,control,heading=false){
 const panel=p.locator(".ap-panel"),body=p.locator(".ap-scroll");
 if(!heading){await control.focus();await p.keyboard.press("Shift+Tab");await p.keyboard.press("Tab");}
 assert.ok(await control.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 const owner=heading?"ap-heading":"Close Apps";
 const sample=()=>p.evaluate(async()=>{
   const frame=document.querySelector(".ap-panel"),pane=document.querySelector(".ap-scroll"),active=document.activeElement,{elementPlacement}=await import("/ui.js"),g=elementPlacement(active),markers=[],potential=[];
   const clip=e=>{const r=e.getBoundingClientRect();return {top:r.top+e.clientTop,bottom:r.top+e.clientTop+e.clientHeight,left:r.left+e.clientLeft,right:r.left+e.clientLeft+e.clientWidth};};
   const pr=clip(pane),fr=clip(frame),c={top:Math.max(0,pr.top,fr.top),bottom:Math.min(innerHeight,pr.bottom,fr.bottom),left:Math.max(0,pr.left,fr.left),right:Math.min(innerWidth,pr.right,fr.right)};
   const walker=document.createTreeWalker(pane,NodeFilter.SHOW_TEXT);let n;
   while(n=walker.nextNode()){
     const parent=n.parentElement;if(!parent||!parent.getClientRects().length)continue;
     for(const m of n.data.matchAll(/\S/gu)){
       const q=new Range();q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);
       const r=q.getBoundingClientRect();if(!(r.width>0&&r.height>0))continue;
       const marker={text:n.data,id:m.index,top:r.top};
       if(r.height<=c.bottom-c.top&&r.left>=c.left&&r.right<=c.right){
         potential.push({...marker,center:r.top+r.height/2,height:r.height});
         if(r.top>=c.top&&r.bottom<=c.bottom&&parent.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))markers.push(marker);
       }
     }
   }
   return {outer:frame.scrollTop,outerMax:frame.scrollHeight-frame.clientHeight,body:pane.scrollTop,bodyMax:pane.scrollHeight-pane.clientHeight,focus:active.getAttribute("aria-label")||active.className,full:g?.full,clip:c,bodyTop:pr.top,frameTop:Math.max(0,fr.top),markers,potential};
 });
 const wheel=async(port,surface,delta)=>{
   const point=await surface.evaluate(e=>{
     const r=e.getBoundingClientRect(),l=Math.max(0,r.left),rr=Math.min(innerWidth,r.right),t=Math.max(0,r.top),b=Math.min(innerHeight,r.bottom);
     for(const dy of [.5,.25,.75])for(const dx of [.5,.25,.75]){
       const x=l+(rr-l)*dx,y=t+(b-t)*dy;
       if(rr>l&&b>t&&e.contains(document.elementFromPoint(x,y)))return {x,y};
     }
     return null;
   });
   assert.ok(point,"Wheel must hit the actual exposed header or body");
   const token=await port.evaluate(e=>{
     const state={start:e.scrollTop,wheels:[],scrolls:[],ends:[]},sample=ev=>({trusted:ev.isTrusted,y:e.scrollTop,wheels:state.wheels.length,stamp:ev.timeStamp});
     const onWheel=ev=>{if(ev.isTrusted)state.wheels.push({...sample(ev),delta:ev.deltaY});};
     const onScroll=ev=>{if(ev.target===e)state.scrolls.push(sample(ev));};
     const onEnd=ev=>{if(ev.target===e)state.ends.push(sample(ev));};
     e.addEventListener("wheel",onWheel,{passive:true});e.addEventListener("scroll",onScroll,{passive:true});e.addEventListener("scrollend",onEnd,{passive:true});
     window.previewParkWheel={state,e,clear:()=>{e.removeEventListener("wheel",onWheel);e.removeEventListener("scroll",onScroll);e.removeEventListener("scrollend",onEnd);}};
     return state.start;
   });
   try{
     await p.mouse.move(point.x,point.y);await p.mouse.wheel(0,delta);
     await p.waitForFunction(({start,delta})=>{
       const {state:s,e}=window.previewParkWheel,end=s.ends.at(-1),scroll=s.scrolls.at(-1);
       return s.wheels.length===1&&s.wheels[0].delta===delta&&end?.trusted&&end.wheels===1&&end.y===e.scrollTop&&end.y!==start&&scroll?.trusted&&scroll.y===end.y&&scroll.stamp<=end.stamp;
     },{start:token,delta},{timeout:4000});
   }finally{await port.evaluate(()=>window.previewParkWheel.clear());}
 };
 const initial=await sample();
 assert.equal(initial.focus,owner);assert.ok(initial.full);
 // Bring the actual reader top into the outer frame; keep the native
 // header focus unchanged. Do not infer a fixed row height or scroll offset.
 const outerDelta=Math.max(1,Math.min(initial.outerMax-initial.outer,Math.ceil(initial.bodyTop-initial.frameTop)));
 await wheel(panel,control,outerDelta);
 let parked=await sample();
 assert.ok(parked.outer>initial.outer&&parked.focus===owner&&!parked.full&&parked.clip.bottom>parked.clip.top,JSON.stringify(parked));
 // Select a legal positive native body movement aiming at the center of
 // an actual glyph. Try at most a few different lines if the engine's
 // wheel rounding means the first one lands near an aperture boundary.
 for(let attempt=0;attempt<5&&(parked.body===initial.body||!parked.markers.length);attempt++){
   const center=(parked.clip.top+parked.clip.bottom)/2;
   const candidates=parked.potential.map(g=>({g,delta:Math.round(g.center-center)}))
     .filter(({delta})=>Math.abs(delta)>1&&parked.body+delta>0&&parked.body+delta<parked.bodyMax-1)
     .sort((a,b)=>Math.abs(a.delta-120)-Math.abs(b.delta-120));
   assert.ok(candidates.length,JSON.stringify(parked));
   await wheel(body,body,candidates[0].delta);parked=await sample();
 }
 assert.ok(parked.outer>0&&parked.body>initial.body&&parked.focus===owner&&!parked.full&&parked.markers.length,JSON.stringify(parked));
 // Keep the sampled exact geometry in the existing assertions, without
 // carrying setup-only potential glyphs or unrelated dimensions into them.
 const current=async()=>{const {outer,body,focus,full,markers}=await sample();return {outer,body,focus,full,markers};};
 return {sample:current,before:await current()};
}
for(const dir of ["ltr","rtl"])for(const mode of ["same","changed","newer"])for(const heading of [false,true])test("Pass79 deliberate outer preview parking "+dir+" "+mode+(heading?" initial heading":""),async t=>{
 const p=await mount(t,320,640),summary="Fictional saved review",audience="Fictional monthly coordination channel · Thread #93 · 6 members";
 await p.evaluate(({summary,audience})=>{fx.records.set("fixture-review",{app:fx.app.id,revision:fx.app.revision,tool:fx.tool.name,version:fx.tool.version,request_id:"fixture-review",state:"succeeded",summary,updated:1800000000,present:true,data:{marker:"Last marker omega"}});fx.hook=d=>d.action==="preview"?{audience,stamp:"same",choices:[],title:summary}:null;fx.open();},{summary,audience});
 await click(p,"My results");await p.locator(".ap-row").filter({hasText:summary}).press("Enter");await byName(p,"Share…").press("Enter");await byName(p,"Share snapshot").waitFor();
 await p.addStyleTag({content:".ap-panel{font-size:45px!important}.ap-top h2{font-size:51px!important}.ap-panel .ap-btn{font-size:42px!important}.ap-destination{font-size:39px!important}.ap-result .ap-answer{font-size:51px!important}.ap-values{font-size:42px!important}.ap-title{font-size:48px!important}.ap-hint{font-size:39px!important}"});
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);await p.setViewportSize({width:320,height:118});
 const owner=heading?"ap-heading":"Close Apps",control=heading?p.locator(".ap-heading"):byName(p,"Close Apps"),{sample,before}=await parkPreviewHeader(p,control,heading);
 await p.evaluate(({summary,audience,mode})=>{const result={audience:mode==="changed"?audience+" (revised)":audience,stamp:mode==="changed"?"changed":"same",choices:[],title:summary};fx.hook=d=>d.action==="preview"?(mode==="newer"?new Promise(resolve=>fx.finishPreview=()=>resolve(result)):result):null;if(mode==="newer"){fx.panel.refresh("fresh-workspace-revision");return;}return fx.panel.refresh("fresh-workspace-revision");},{summary,audience,mode});
 if(mode==="newer"){await p.waitForFunction(()=>typeof fx.finishPreview==="function");await byName(p,"Back").focus();assert.ok(await byName(p,"Back").evaluate(e=>e===document.activeElement));await p.evaluate(()=>fx.finishPreview());}
 await p.getByRole("region",{name:"Reviewed destination"}).waitFor();await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const after=await sample(),marker=before.markers[0],matched=after.markers.find(m=>m.id===marker.id&&m.text===marker.text);
 console.log("PARKED_HEADER_PREVIEW",JSON.stringify({dir,mode,before,after,marker,matched}));
 if(mode==="same")assert.ok(after.focus===owner&&matched&&Math.abs(matched.top-marker.top)<=1&&after.outer===before.outer&&after.body===before.body,JSON.stringify({before,after,marker,matched}));
 else assert.ok(after.focus===(mode==="newer"?"Back":owner)&&after.full&&after.outer===0,JSON.stringify({before,after}));
 assert.deepEqual(await calls(p,"call"),[]);assert.deepEqual(await calls(p,"share"),[]);
});
for(const dir of ["ltr","rtl"])for(const mode of ["same","changed","newer"])for(const heading of [false,true])test("Pass81 overlapping preview parked header "+dir+" "+mode+(heading?" initial heading":""),async t=>{
 const p=await mount(t,320,640),summary="Fictional saved review",audience="Fictional monthly coordination channel · Thread #93 · 6 members";
 await p.evaluate(({summary,audience})=>{fx.records.set("fixture-review",{app:fx.app.id,revision:fx.app.revision,tool:fx.tool.name,version:fx.tool.version,request_id:"fixture-review",state:"succeeded",summary,updated:1800000000,present:true,data:{marker:"Last marker omega"}});fx.hook=d=>d.action==="preview"?{audience,stamp:"same",choices:[],title:summary}:null;fx.open();},{summary,audience});
 await click(p,"My results");await p.locator(".ap-row").filter({hasText:summary}).press("Enter");await byName(p,"Share…").press("Enter");await byName(p,"Share snapshot").waitFor();
 await p.addStyleTag({content:".ap-panel{font-size:45px!important}.ap-top h2{font-size:51px!important}.ap-panel .ap-btn{font-size:42px!important}.ap-destination{font-size:39px!important}.ap-result .ap-answer{font-size:51px!important}.ap-values{font-size:42px!important}.ap-title{font-size:48px!important}.ap-hint{font-size:39px!important}"});
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);await p.setViewportSize({width:320,height:118});
 const owner=heading?"ap-heading":"Close Apps",control=heading?p.locator(".ap-heading"):byName(p,"Close Apps"),{sample,before}=await parkPreviewHeader(p,control,heading);
 await p.evaluate(({summary,audience,mode})=>{
   fx.pendingPreviews=[];fx.hook=d=>d.action==="preview"?new Promise(resolve=>fx.pendingPreviews.push(resolve)):null;
   fx.overlapResult={audience,stamp:"same",choices:[],title:summary};
   fx.overlapLatest={...fx.overlapResult,audience:mode==="changed"?audience+" (revised)":audience,stamp:mode==="changed"?"changed":"same"};
   fx.panel.refresh("overlap-first");
 },{summary,audience,mode});
 await p.waitForFunction(()=>fx.pendingPreviews.length===1);
 await p.evaluate(()=>{fx.panel.refresh("overlap-second");});
 await p.waitForFunction(()=>fx.pendingPreviews.length===2);
 if(mode==="newer"){await byName(p,"Back").focus();assert.ok(await byName(p,"Back").evaluate(e=>e===document.activeElement));}
 await p.evaluate(()=>fx.pendingPreviews[1](fx.overlapLatest));
 const dst=p.getByRole("region",{name:"Reviewed destination"});await dst.waitFor();await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const after=await sample(),marker=before.markers[0],matched=after.markers.find(m=>m.id===marker.id&&m.text===marker.text);
 const currentAudience=await dst.textContent();
 await p.evaluate(()=>fx.pendingPreviews[0](fx.overlapResult));await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const settled=await sample();
 console.log("OVERLAP_PARKED_HEADER_PREVIEW",JSON.stringify({dir,mode,before,after,marker,matched,settled,currentAudience}));
 assert.deepEqual(settled,after,"late obsolete read cannot move current geometry");
 assert.equal(await dst.textContent(),currentAudience);
 if(mode==="same")assert.ok(after.focus===owner&&matched&&Math.abs(matched.top-marker.top)<=1&&after.outer===before.outer&&after.body===before.body,JSON.stringify({before,after,marker,matched}));
 else assert.ok(after.focus===(mode==="newer"?"Back":owner)&&after.full&&after.outer===0,JSON.stringify({before,after}));
 if(mode==="changed")assert.ok(currentAudience.endsWith("(revised)"));
 assert.equal((await calls(p,"preview")).length,3);
 assert.deepEqual(await calls(p,"call"),[]);assert.deepEqual(await calls(p,"share"),[]);
});

for(const width of [320,1180])for(const mode of ["same page","later page","authored suffix"])test("App operation picker distinguishes clipped provider descriptions "+width+" "+mode,async t=>{
 const p=await mount(t,width,760);
 p.setDefaultTimeout(12000);
 const prefix="Review the currently available information about this project and its supporting records. ".repeat(4);
 await p.evaluate(({prefix,mode})=>{
   const first={...fx.tool,name:"status_north",title:"Check current status",description:prefix+"Northern region only.",
     inputSchema:{type:"object",properties:{scope:{type:"string",title:"Scope"}}}};
   const second={...first,name:"status_south",description:prefix+"Southern region only."};
   const ordinary={...first,name:"ordinary",title:"Ordinary view",description:"Read a separate result."};
   const spoof={...first,name:"authored_spoof",title:"Check current status status_north",description:"Read a third independent result."};
   const tools=mode==="authored suffix"?[first,second,ordinary,spoof]:[first,second,ordinary];
   fx.hook=data=>{
     if(data.action==="tools")return mode==="later page"?(data.cursor?{items:[second],next:null}:{items:[first,ordinary],next:1}):{items:tools,next:null};
     if(data.action==="describe")return {item:tools.find(tool=>tool.name===data.tool&&tool.version===data.version)};
   };
   fx.open();
 },{prefix,mode});
 const panel=p.locator(".apps-host"),list=panel.locator(".ap-list"),rows=list.locator(".ap-row");
 await list.locator('[data-return-key="ordinary"]').waitFor();
 if(mode==="later page"){
   const original=await list.locator('[data-return-key="status_north"]').elementHandle();
   await byName(p,"Show more").press("Enter");await list.locator('[data-return-key="status_south"]').waitFor();
   assert.ok(await original.evaluate(e=>e.isConnected));
 }
 const scale=width===320?2:3;
 await list.evaluate((el,scale)=>{const nodes=[el,...el.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*scale+"px","important"));},scale);
 const records=[];
 for(const [i,key] of ["status_north","status_south"].entries()){
   const row=list.locator('[data-return-key="'+key+'"]');await row.scrollIntoViewIfNeeded();
   const marker=row.locator(".ap-operation-key");if(await marker.count())await marker.scrollIntoViewIfNeeded();
   const current=await row.evaluate((el,i)=>{
     const desc=el.querySelector(".ap-copy small"),n=desc.firstChild,clip=desc.getBoundingClientRect(),
       visible=[],suffix=[];
     for(const m of n.data.matchAll(/\S+/gu)){
       const r=new Range();r.setStart(n,m.index);r.setEnd(n,m.index+m[0].length);
       const boxes=[...r.getClientRects()],paint=boxes.some(b=>b.width>0&&b.height>0&&b.top<clip.bottom&&b.bottom>clip.top&&b.left<clip.right&&b.right>clip.left&&desc.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)));
       if(paint)visible.push(m[0]);
       if(m.index>=n.data.indexOf(i===0?"Northern":"Southern"))suffix.push({word:m[0],paint});
     }
     const mark=el.querySelector(".ap-operation-key"),markerHit=mark&&(()=>{const n=mark.firstChild,r=mark.getBoundingClientRect(),glyphs=[];for(const m of n.data.matchAll(/\S/gu)){const q=new Range();q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);const b=q.getBoundingClientRect();glyphs.push(b.width>0&&b.height>0&&b.left>=r.left-.5&&b.right<=r.right+.5&&b.top>=r.top-.5&&b.bottom<=r.bottom+.5&&mark.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)));}return glyphs.length>0&&glyphs.every(Boolean);})();
     return {title:el.querySelector(".ap-copy strong").textContent,visible,suffix,marker:mark?.textContent||null,markerHit,description:n.data};
   },i);
   await row.focus();await p.keyboard.press("Enter");await panel.getByLabel("Scope",{exact:true}).waitFor();
   current.readerMarker=await panel.locator(".ap-form .ap-operation-key").count()?await panel.locator(".ap-form .ap-operation-key").textContent():null;
   current.ax=await panel.locator(".ap-form").ariaSnapshot();
   await byName(p,"Back").press("Enter");await row.waitFor();assert.ok(await row.evaluate(e=>e===document.activeElement));
   await list.evaluate((el,scale)=>{const nodes=[el,...el.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*scale+"px","important"));},scale);
   records.push(current);
 }
 console.log("APP_CLIPPED_OPERATION_IDENTITY",JSON.stringify({width,mode,records,reads:(await calls(p,"describe")).map(d=>d.tool)}));
 assert.equal(records[0].title,records[1].title);
 assert.deepEqual(records[0].visible,records[1].visible);
 assert.ok(records.every(r=>r.visible.length>0&&r.suffix.length>0&&r.suffix.every(word=>!word.paint)));
 assert.deepEqual((await calls(p,"describe")).map(d=>d.tool),["status_north","status_south"]);
 assert.deepEqual(records.map(r=>r.marker),["status_north","status_south"]);
 assert.ok(records.every(r=>r.markerHit&&r.readerMarker===r.marker&&r.ax.includes(r.marker)));
 assert.equal(await list.locator('[data-return-key="ordinary"] .ap-operation-key').count(),0);
 if(mode==="authored suffix"){
   const row=list.locator('[data-return-key="authored_spoof"]');assert.equal(await row.locator(".ap-operation-key").textContent(),"authored_spoof");
   await row.press("Enter");await panel.getByLabel("Scope",{exact:true}).waitFor();
   assert.equal(await panel.locator(".ap-form .ap-operation-key").textContent(),"authored_spoof");
   assert.deepEqual((await calls(p,"describe")).map(d=>d.tool),["status_north","status_south","authored_spoof"]);
 }
 for(const a of ["call","preferences","share","vote","acknowledge"])assert.deepEqual(await calls(p,a),[]);
});


// A temporarily unavailable read is not a different signed question.
// Hide all fields and actions until the exact current projection is read.
for(const width of [320,1180])for(const mode of ["same","changed","revoked","read-only","definite","new session"])
test("Interactive card · temporary access read preserves only exact unsent draft "+width+" "+mode,async t=>{
 const p=await mount(t,width,760);
 await p.evaluate(()=>{
   fx.ctx.destination={thread:"owner:ada",root:0};fx.ctx.label="Ada";
   const card={event:31,app:"",mode:"interactive",revision:"fixed",name:"Fictional review",summary:"Current question.",author:"Ada",
     data:{status:"ready"},receiver:"ada",sent:false,
     actions:[{id:"choose",label:"Choose next",inputSchema:{type:"object",additionalProperties:false,
       properties:{note:{type:"string",title:"Your note"}},required:["note"]}}],
     can_respond:true,audience:"Private to Ada",stamp:"s1",destination:fx.ctx.destination};
   fx.original=structuredClone(card);fx.shared=[card];const slot=document.createElement("div");
   document.querySelector("#chat").append(slot);fx.slot=slot;fx.panel.card(slot,card);
 });
 await click(p,"Open");
 const panel=p.locator(".apps-host"),choose=panel.getByRole("button",{name:"Choose next",exact:true}),
   note=panel.getByLabel("Your note",{exact:true}),send=panel.getByRole("button",{name:"Send privately",exact:true});
 await choose.click();const value="Keep this exact unfinished answer";await note.fill(value);
 const old=await note.elementHandle(),before=(await calls(p,"shared")).length;
 assert.ok(await p.evaluate(()=>fx.panel.hasDraft()));
 await p.evaluate(mode=>{
   fx.hook=d=>{if(d.action==="shared")throw Object.assign(Error("Synthetic read unavailable"),{status:mode==="definite"?403:503});};
   return fx.panel.refresh("first current check");
 },mode);
 const retry=panel.getByRole("button",{name:"Try again",exact:true});await retry.waitFor();
 assert.equal(await note.count(),0);assert.equal(await send.count(),0);
 assert.equal(await old.evaluate(e=>e.isConnected),false);
 assert.equal((await calls(p,"respond")).length,0);
 const retained=await p.evaluate(()=>fx.panel.hasDraft());
 const expectRetained=mode!=="definite";
 console.log("INTERACTIVE_TRANSIENT_DRAFT",JSON.stringify({width,mode,retained,hidden:true}));
 assert.equal((await calls(p,"shared")).length,before+1);
 if(mode==="new session"){
   await p.evaluate(()=>{fx.panel.clear();fx.ctx.epoch++;fx.hook=null;fx.panel.card(fx.slot,fx.original);});
   await click(p,"Open");await choose.click();assert.equal(await note.inputValue(),"");
 }else{
   await p.evaluate(mode=>{
     if(mode==="changed")fx.shared[0].stamp="s2";
     if(mode==="revoked")fx.shared=[];
     if(mode==="read-only")fx.shared[0].can_respond=false;
     fx.hook=d=>{if(d.action==="shared")return new Promise(resolve=>fx.releaseRead=()=>resolve({items:fx.shared}));};
   },mode);
   await retry.press("Enter");await p.waitForFunction(()=>!!fx.releaseRead);
   assert.equal(await note.count(),0);assert.equal(await send.count(),0);
   await p.evaluate(()=>fx.releaseRead());
   if(mode==="same"){
     await choose.waitFor();assert.equal(await note.count(),1,"The exact accepted retry must restore the visible unfinished editor");
     assert.equal(await note.inputValue(),value);
     assert.ok(await p.evaluate(()=>fx.panel.hasDraft()));
   }else if(mode==="revoked"){
     await panel.getByText("This shared item is no longer available.").waitFor();
     assert.equal(await note.count(),0);assert.equal(await p.evaluate(()=>fx.panel.hasDraft()),false);
   }else if(mode==="read-only"){
     await choose.waitFor();assert.equal(await note.count(),0);
     assert.equal(await p.evaluate(()=>fx.panel.hasDraft()),false);
   }else{
     await choose.waitFor();assert.equal(await note.count(),0);
     await choose.click();assert.equal(await note.inputValue(),"");
   }
   if(mode!=="same"){
     // Even a later identical-looking author projection must not restore
     // a draft that a current changed/refused/nonresponding read retired.
     await p.evaluate(()=>{fx.shared=[structuredClone(fx.original)];fx.hook=null;return fx.panel.refresh("later projection");});
     await choose.waitFor();await choose.click();assert.equal(await note.inputValue(),"");
   }
 }
 assert.equal(retained,expectRetained,"The invisible local draft is not current display data");
 for(const action of ["respond","call","describe","vote","share"])
   assert.deepEqual(await calls(p,action),[]);
});

// Disable commits before the response reaches this view. A fresh catalog can
// observe its disabled state, then explicitly enable the same installation.
// The old acknowledgment must not erase a new local draft in another visit.
for(const width of [320,1180])for(const mode of ["settled","held","none","failed","revision","revision first"])
test("App preferences · delayed disable acknowledgment and current draft "+width+" "+mode,async t=>{
 const p=await mount(t,width,650),renewed=["settled","held","revision","revision first"].includes(mode),changedRevision=mode.startsWith("revision");
 await p.evaluate(mode=>{
   fx.app.preference_stamp="same-reviewed-binding";
   const pending=Promise.withResolvers(),started=Promise.withResolvers(),finished=Promise.withResolvers();
   const enable=Promise.withResolvers(),enabling=Promise.withResolvers(),enabled=Promise.withResolvers();
   fx.disable={pending,started,finished,enable,enabling,enabled};
   let enables=0;
   fx.hook=data=>{
     if(data.action!=="preferences")return;
     if(data.enabled===false){
       Object.assign(fx.app,{enabled:false,pinned:false,subscribed:false});
       const snapshot=structuredClone(fx.app);started.resolve();
       return pending.promise.then(()=>{finished.resolve();return {item:snapshot};});
     }
     if(data.enabled===true){
       enables++;
       if(mode==="failed"&&enables===1)throw Object.assign(Error("Review the current setting."),{status:409});
       fx.app.enabled=true;
       if(mode==="held"){
         const snapshot=structuredClone(fx.app);enabling.resolve();
         return enable.promise.then(()=>{enabled.resolve();return {item:snapshot};});
       }
       return {item:structuredClone(fx.app)};
     }
   };
   fx.panel.open();
 },mode);
 const host=p.locator(".apps-host"),open=async()=>{await host.locator(".ap-row").filter({hasText:"Build status"}).click();};
 await host.getByText("Build status",{exact:true}).waitFor();await open();
 const build=p.getByLabel("Build",{exact:true});await build.fill("old local draft");
 await host.locator("summary").click();await byName(p,"Disable app").press("Enter");
 await p.evaluate(()=>fx.disable.started.promise);
 if(changedRevision)await p.evaluate(()=>Object.assign(fx.app,{revision:"r2",preference_stamp:"new-reviewed-binding",enabled:false}));
 await click(p,"Back");await host.getByText("Build status",{exact:true}).waitFor();
 if(renewed||mode==="failed"){
   await open();await byName(p,"Enable app").waitFor();
   await byName(p,"Enable app").press("Enter");
   if(mode==="held"){
     await p.evaluate(()=>fx.disable.enabling.promise);
     // The later Enable's commit is independently visible to this fresh
     // catalog even before its own acknowledgment. Reopen that exact app.
     await click(p,"Back");await host.getByText("Build status",{exact:true}).waitFor();
     await open();
   }
   if(mode==="failed"){
     await p.getByText("Review the current setting.").waitFor();
     assert.ok(await byName(p,"Enable app").isEnabled());
     await click(p,"Back");await host.getByText("Build status",{exact:true}).waitFor();
   }else{
     await byName(p,"Run privately").waitFor();
     const before=await build.inputValue();
     if(mode!=="revision first")await build.fill("new authorized local draft");
     await click(p,"Back");await host.getByText("Build status",{exact:true}).waitFor();
     await p.evaluate(before=>fx.beforeNew=before,before);
   }
 }
 const beforeReads=(await calls(p,"catalog")).length;
 await p.evaluate(()=>fx.disable.pending.resolve());await p.evaluate(()=>fx.disable.finished.promise);
 await p.waitForFunction(n=>fx.calls.filter(x=>x.action==="catalog").length>n,beforeReads);
 // The current directory remains open and the late receipt is settled.
 assert.equal(await host.locator(".ap-search").count(),1);
 await open();
 if(!renewed){await byName(p,"Enable app").waitFor();await byName(p,"Enable app").press("Enter");await byName(p,"Run privately").waitFor();}
 if(mode==="revision first"){
   assert.equal(await build.inputValue(),"");
   await build.fill("new authorized local draft");
   await click(p,"Back");await host.getByText("Build status",{exact:true}).waitFor();await open();
 }
 const observed={before:await p.evaluate(()=>fx.beforeNew),value:await build.inputValue(),enabled:await p.evaluate(()=>fx.app.enabled),preferences:await calls(p,"preferences")};
 console.log("PREFERENCE_LATE_DISABLE",JSON.stringify({width,mode,observed}));
 assert.deepEqual(observed.preferences.map(x=>[x.enabled,x.app,x.revision,x.preference_stamp]),
   changedRevision?[[false,"build","r1","same-reviewed-binding"],[true,"build","r2","new-reviewed-binding"]]:
   [false,...(mode==="failed"?[true,true]:[true])].map(enabled=>[enabled,"build","r1","same-reviewed-binding"]));
 assert.ok(observed.enabled);assert.equal(observed.value,renewed?"new authorized local draft":"");
 if(renewed)assert.equal(observed.before,"");
 if(mode==="held"){
   // Release the newer receipt last. It too may only check, not replay or
   // overwrite the currently reopened form.
   const before=(await calls(p,"catalog")).length;
   await p.evaluate(()=>fx.disable.enable.resolve());await p.evaluate(()=>fx.disable.enabled.promise);
   await p.waitForFunction(n=>fx.calls.filter(x=>x.action==="catalog").length>n,before);
   await byName(p,"Run privately").waitFor();
   assert.equal(await build.inputValue(),"new authorized local draft");
 }
 assert.equal((await calls(p,"call")).length,0);
});

for(const [width,view,mode] of [[320,"inline","success"],[1180,"full","success"],[320,"full","lost"],[1180,"inline","lost"],[320,"inline","newer"],[1180,"full","newer"],[1180,"inline","withdraw"]])
test("Poll exact Retry keyboard reader · "+width+" "+view+" "+mode,async t=>{
 const p=await mount(t,width,640);
 await p.evaluate(mode=>{
   const slot=document.querySelector("#chat"),input=document.createElement("input");input.id="newer-draft";slot.after(input);
   const card={event:39,app:"build",name:"Updates",provider:"Lab",author:"Ari",choice:mode==="withdraw"?1:null,mode:"live",summary:"Fictional release",
     destination:fx.ctx.destination,audience:"Release · 6 people",stamp:"s1",updated:1800000000,choices:["Monday","Thursday"],counts:[0,1]};
   fx.shared.push(card);fx.panel.card(slot,card);
   fx.hook=d=>d.action==="vote"?Promise.reject(Error("Fictional delivery unconfirmed")):null;
 },mode);
 if(view==="full"){await click(p,"Open");await p.locator(".apps-host .ap-choice").first().waitFor();}
 const pane=p.locator(view==="full"?".apps-host":"#chat"),choices=pane.locator(".ap-choice");
 await choices.nth(1).focus();await p.keyboard.press("Enter");
 const retry=pane.getByRole("button",{name:"Retry same vote",exact:true});await retry.waitFor();
 await p.evaluate(()=>{
   fx.hook=d=>d.action==="vote"?new Promise((done,fail)=>{fx.finish=outcome=>{
     if(outcome==="lost")fail(Error("Fictional retry unconfirmed"));
     else done({item:{...fx.shared[0],choice:d.choice,counts:[0,d.choice===null?0:2],stamp:"s2",updated:1800000001}});
   };}):null;
 });
 await retry.focus();await retry.scrollIntoViewIfNeeded();await p.keyboard.press("Enter");await p.waitForFunction(()=>typeof fx.finish==="function");
 const status=pane.locator("[role=status]").filter({hasText:"Saving vote…"});await status.waitFor();
 const pending=await status.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),r=e.getBoundingClientRect();
   return {active:e===document.activeElement,label:document.activeElement.textContent?.slice(0,80),full:elementPlacement(e)?.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
 let newer;
 if(mode==="newer"){
   newer=p.locator("#newer-draft");
   // Model a separate visible composer, independent of the minimal shell's
   // document flow when both the inline and full poll change height.
   await newer.evaluate(e=>{e.style.cssText="position:fixed;left:8px;bottom:8px;width:180px;z-index:100";});
   await newer.fill("Fictional newer input");await newer.evaluate(e=>e.setSelectionRange(3,9,"backward"));
 }
 await p.evaluate(outcome=>fx.finish(outcome),mode);
 const target=mode==="lost"?retry:mode==="newer"?newer:choices.nth(1);
 if(mode==="lost")await retry.waitFor();else await choices.nth(1).waitFor();
 if(mode!=="lost")await p.waitForFunction(({selector,pressed})=>document.querySelector(selector)?.querySelectorAll(".ap-choice")[1]?.ariaPressed===pressed,
   {selector:view==="full"?".apps-host":"#chat",pressed:String(mode!=="withdraw")});
 const after=await target.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),r=e.getBoundingClientRect();
   return {active:e===document.activeElement,label:document.activeElement.textContent?.slice(0,80),full:elementPlacement(e)?.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};});
 console.log("VOTE_RETRY_READER",JSON.stringify({width,view,mode,pending,after}));
 assert.ok(pending.active&&pending.full&&pending.hit);
 assert.ok(after.active&&after.full&&after.hit);
 if(mode==="newer")assert.deepEqual(await newer.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd,e.selectionDirection]),["Fictional newer input",3,9,"backward"]);
 const attempts=await calls(p,"vote");assert.equal(attempts.length,2);assert.deepEqual(attempts[0],attempts[1]);assert.equal(attempts[0].choice,mode==="withdraw"?null:1);
});

for(const width of [320,1180])for(const required of [true,false])
test("Provider operation form · untitled empty key "+(required?"required ":"optional ")+width,async t=>{
 const p=await mount(t,width,640);
 await p.evaluate(required=>{
   fx.tool.inputSchema={type:"object",properties:{"":{type:"string"}},required:required?[""]:[]};
   fx.open();
 },required);
 await byName(p,"Run privately").waitFor();
 const row=p.locator(".ap-form .ap-field"),field=row.getByRole("textbox",{name:'""',exact:true});
 assert.equal(await field.count(),1);
 assert.equal(await row.locator("bdi").textContent(),'""');
 if(!required)assert.ok(await row.getByText("Optional",{exact:true}).isVisible());
 await field.fill("Fictional value");
 await byName(p,"Run privately").press("Enter");
 await p.getByText("Only you in Studio").waitFor();
 assert.deepEqual((await calls(p,"call")).map(d=>d.arguments),[{"":"Fictional value"}]);
 assert.deepEqual(await calls(p,"share"),[]);
});

// Provider schema titles are presentation, not their distinct argument keys.
for(const width of [320,1180])test("Provider operation form · exact duplicate field identity "+width,async t=>{
  const p=await mount(t,width,640);
  await p.evaluate(()=>{
    const properties={source_location:{type:"string",title:"Location"},destination_location:{type:"string",title:"Location"},
      fallback_location:{type:"string",title:"Location · source_location"},ordinary:{type:"string",title:"Ordinary"},
      blank:{type:"string",title:"\u2800"},"":{type:"string",title:"Blank key"},
      "\u2800":{type:"string",title:"Blank key"}};
    fx.tool.inputSchema={type:"object",properties,required:Object.keys(properties)};
    fx.open();
  });
  const fields=p.locator(".ap-form .ap-field");await fields.nth(6).waitFor();
  const actual=await fields.evaluateAll(rows=>rows.map(row=>{const input=row.querySelector("input");return {title:row.firstChild.textContent,whole:row.textContent,name:input.ariaLabel,key:input.dataset.returnKey};}));
  console.log("PROVIDER_OPERATION_FIELD_NAMES",JSON.stringify({width,actual}));
  const expected=["Location · source_location","Location · destination_location","Location · source_location · fallback_location","Ordinary","blank",'Blank key · ""','Blank key · "\\u{2800}"'];
  assert.deepEqual(actual.map(x=>x.name),expected);
  for(const [i,title] of expected.entries()){
    const field=p.getByRole("textbox",{name:title,exact:true});assert.equal(await field.count(),1);
    await field.focus();assert.ok(await field.evaluate(e=>e===document.activeElement));await field.fill("Fictional input "+i);
    if(i<expected.length-1){await p.keyboard.press("Tab");assert.ok(await p.getByRole("textbox",{name:expected[i+1],exact:true}).evaluate(e=>e===document.activeElement));}
    const marker=fields.nth(i).locator("bdi").last();
    if(i!==3){assert.ok(await marker.isVisible());assert.equal(await marker.getAttribute("dir"),"ltr");}
    else assert.equal(await marker.count(),0);
  }
  assert.deepEqual(await fields.evaluateAll(rows=>rows.map(row=>row.querySelector("input").value)),expected.map((_,i)=>"Fictional input "+i));
  assert.deepEqual(await calls(p,"call"),[]);
});

// Final blank-form review preserves the exact key that distinguished the
// selected operation. The two server-authorized titles may be identical.
for(const width of [320,1180])for(const similar of [false,true])
test("Share blank form · exact selected operation identity "+width+(similar?" similar keys":""),async t=>{
 const p=await mount(t,width,680);
 const keys=similar?["same","same\u2800","ordinary"]:["status_a","status_b","ordinary"];
 const marks=keys.map((key,i)=>i===2?null:similar?key+" · Option "+(i+1):key);
 await p.evaluate(keys=>{
   const make=(name,title,token)=>{
     const version=token.repeat(64);
     return {...fx.tool,name,title,version,description:"Fictional review",inputSchema:{type:"object",properties:{scope:{type:"string",title:"Scope"}}},
       form_source:"form:label:"+token.repeat(64)+":"+JSON.stringify([version,name,title])};
   };
   const tools=[make(keys[0],"Check current status","a"),make(keys[1],"Check current status","b"),make("ordinary","Ordinary view","c")];
   fx.hook=d=>{
     if(d.action==="tools")return {items:tools,next:null};
     if(d.action==="describe")return {item:tools.find(x=>x.name===d.tool&&x.version===d.version)};
     if(d.action==="preview"){
       const item=tools.find(x=>x.form_source===d.source);
       if(!item)throw Error("Wrong fictional source");
       return {form:true,title:item.title,audience:"Fictional release · Thread #93",stamp:"stamp-"+item.name,choices:[]};
     }
   };
   fx.open();
 },keys);
 const pane=p.locator(".ap-scroll"),form=p.locator(".ap-form"),records=[];
 for(const [i,key] of keys.entries()){
   const title=key==="ordinary"?"Ordinary view":"Check current status";
   const name=title+" Fictional review"+(marks[i]?" "+marks[i]:"");
   const row=p.getByRole("button",{name,exact:true});await row.waitFor();await row.focus();await p.keyboard.press("Enter");
   await p.getByLabel("Scope",{exact:true}).waitFor();
   assert.equal(await form.locator(".ap-operation-key").count(),key==="ordinary"?0:1);
   if(marks[i])assert.equal(await form.locator(".ap-operation-key").textContent(),marks[i]);
   await p.getByLabel("Scope",{exact:true}).fill("Fictional draft "+key);
   await byName(p,"Share blank form…").press("Enter");await byName(p,"Share form").waitFor();
   const marker=pane.locator(".ap-operation-key");
   const actual=await marker.count()?await marker.textContent():null;
   records.push({key,title:await pane.getByText(title,{exact:true}).textContent(),marker:actual,ax:await pane.ariaSnapshot()});
   await byName(p,"Back").press("Enter");await p.getByLabel("Scope",{exact:true}).waitFor();
   assert.equal(await p.getByLabel("Scope",{exact:true}).inputValue(),"Fictional draft "+key);
   await byName(p,"Back").press("Enter");await row.waitFor();assert.ok(await row.evaluate(e=>e===document.activeElement));
 }
 console.log("BLANK_FORM_EXACT_SELECTION",JSON.stringify({width,records}));
 assert.deepEqual(records.map(x=>x.marker),marks);
 assert.ok(records.slice(0,2).every(x=>x.ax.includes(x.marker)));
 const previews=await calls(p,"preview");
 assert.deepEqual(previews.map(d=>JSON.parse(d.source.slice(d.source.indexOf(":[")+1))[1]),keys);
 assert.ok(previews.every(d=>d.destination.thread==="group:12"&&d.destination.root===93));
 assert.deepEqual(await calls(p,"share"),[]);assert.deepEqual(await calls(p,"call"),[]);
});

// The displayed field identity can be a literal key or an escaped collision
// marker. The submitted property keys must always remain the exact raw keys.
for(const width of [320,1180])test("Provider operation form · readable exact key collisions "+width,async t=>{
 const p=await mount(t,width,640);
 const literal='"\\u{2800}"',keys=["欄位.值","normal.path","two words","two  words","\u2800",literal];
 const names=["欄位.值","normal.path",'"two\\u{20}words"','"two\\u{20}\\u{20}words"','"\\u{2800}"',JSON.stringify(literal)];
 await p.evaluate(keys=>{
   const properties=Object.fromEntries(keys.map(key=>[key,{type:"string",title:"Value"}]));
   fx.tool.inputSchema={type:"object",properties,required:keys};fx.open();
 },keys);
 const fields=p.locator(".ap-form .ap-field");await fields.nth(keys.length-1).waitFor();
 for(const [i,key] of keys.entries()){
   const field=p.getByRole("textbox",{name:"Value · "+names[i],exact:true});
   assert.equal(await field.count(),1);
   assert.equal(await fields.nth(i).locator("bdi").last().textContent(),names[i]);
   assert.equal(await field.getAttribute("data-return-key"),"field:"+key);
   await field.focus();assert.ok(await field.evaluate(e=>e===document.activeElement));
   await field.fill("Fictional input "+i);
 }
 await byName(p,"Run privately").press("Enter");
 await p.getByText("Only you in Studio").waitFor();
 assert.deepEqual((await calls(p,"call")).map(d=>d.arguments),
   [Object.fromEntries(keys.map((key,i)=>[key,"Fictional input "+i]))]);
 assert.deepEqual(await calls(p,"share"),[]);
});

// Two separately confirmed, otherwise identical polls remain independently
// identifiable in the inline reader, including their actionable vote names.
for(const [width,dir] of [[320,"rtl"],[1180,"ltr"]])test("Inline live polls preserve exact message identity "+width+" "+dir,async t=>{
 const p=await mount(t,width,844,{guest:dir==="rtl"});
 await p.evaluate(dir=>{
   document.documentElement.dir=dir;
   const cards=[89,90].map(event=>({event,app:"build",revision:"r1",name:"Updates",
     provider:"Workshop",author:"Ari",mode:"live",summary:"Pick one",destination:fx.ctx.destination,
     audience:"Release · 6 members",stamp:"s"+event,updated:1800000000,choices:["Approve","Wait"],counts:[0,0],choice:null}));
   fx.shared=cards;
   const slots=cards.map(card=>{const slot=document.createElement("div");document.querySelector("#chat").append(slot);
     fx.panel.card(slot,structuredClone(card));return slot;});
   fx.pollNodes=slots.map(slot=>slot.querySelector(".ap-choice"));
   fx.hook=d=>d.action==="vote"?new Promise(done=>{
     fx.finish=()=>{
       const item={...fx.shared.find(c=>c.event===d.event),choice:d.choice,stamp:d.stamp+"1",counts:[1,0]};
       fx.shared=fx.shared.map(c=>c.event===item.event?item:c);done({item});
     };
   }):undefined;
 },dir);
 const chat=p.locator("#chat"),source="Workshop · build";
 const group=event=>chat.getByRole("group",{name:"Updates · "+source+" · Shared by Ari · Release · 6 members · Message #"+event,exact:true});
 const vote=(event,n=0,selected=false)=>group(event).getByRole("button",{name:"Approve · "+n+" votes · "+(selected?"Withdraw vote":"Vote")+" · "+source+" · Message #"+event,exact:true});
 for(const event of [89,90]){
   assert.equal(await group(event).count(),1);
   const marker=group(event).getByText("Message #"+event,{exact:true});
   assert.ok(await marker.isVisible());assert.equal(await marker.getAttribute("dir"),"ltr");
   assert.equal(await vote(event).count(),1);
   const open=group(event).getByRole("button",{name:"Open",exact:true});
   assert.equal(await open.getAttribute("aria-description"),source+" · Message #"+event);
 }
 await vote(90).focus();await p.keyboard.press("Enter");
 await group(90).getByText("Saving vote…").waitFor();
 assert.deepEqual((await calls(p,"vote")).map(({event,stamp,choice})=>({event,stamp,choice})),
   [{event:90,stamp:"s90",choice:0}]);
 assert.equal(await vote(89).getAttribute("aria-disabled"),"false");
 assert.equal(await vote(89).getAttribute("aria-pressed"),"false");
 assert.equal(await group(89).getByText("Saving vote…").count(),0);
 await p.evaluate(()=>fx.finish());await vote(90,1,true).waitFor();
 assert.equal(await vote(89).count(),1);
 assert.equal(await vote(89).getAttribute("aria-pressed"),"false");
 assert.ok(await vote(90,1,true).evaluate(el=>el===document.activeElement));
 assert.deepEqual(await p.evaluate(()=>fx.shared.map(c=>[c.event,c.stamp,c.choice,c.counts])),[[89,"s89",null,[0,0]],[90,"s901",0,[1,0]]]);
 assert.deepEqual(await p.evaluate(()=>fx.pollNodes.map((el,i)=>el===document.querySelectorAll("#chat .ap-card")[i].querySelector(".ap-choice"))),[true,true]);
 assert.equal((await calls(p,"vote")).length,1);
 assert.deepEqual(await calls(p,"call"),[]);assert.deepEqual(await calls(p,"share"),[]);
});


// Independent private runs may finish with the same tool, summary and minute.
// Retain the exact chosen receipt while using compact unique references.
for(const width of [320,1180])test("Private results · selected receipt stays visible after a lost read and during retry "+width,async t=>{
 const p=await mount(t,width,680);
 const ids=["11111111-1111-4111-8111-111111111111","22222222-2222-4222-8222-222211111111"];
 await p.evaluate(keys=>{
   for(const [i,key] of keys.entries())fx.records.set(key,{app:fx.app.id,revision:fx.app.revision,tool:fx.tool.name,
     version:fx.tool.version,request_id:key,state:"succeeded",summary:"Saved result",updated:1800000000,
     present:true,data:{observation:"Saved detail "+i}});
   fx.lost="receipt";fx.open();
 },ids);
 await click(p,"My results");
 const selected=p.locator('.ap-row[data-return-key="'+ids[1]+'"]'),label="Receipt #"+ids[1];
 await selected.press("Enter");
 const detail=p.locator(".ap-scroll"),retry=byName(p,"Try again");
 await retry.waitFor();
 const marker=detail.locator(".ap-receipt-key");
 assert.deepEqual(await marker.allTextContents(),[label]);
 assert.equal(await detail.getByText(/Saved detail/).count(),0);
 await p.evaluate(()=>{
   fx.hook=d=>d.action==="receipt"?new Promise(resolve=>{
     fx.resume=()=>resolve({item:fx.records.get(d.request_id)});
   }):null;
 });
 await retry.press("Enter");await p.waitForFunction(()=>!!fx.resume);
 assert.deepEqual(await marker.allTextContents(),[label]);
 await p.evaluate(()=>fx.resume());
 await detail.getByText("Saved detail 1",{exact:true}).waitFor();
 assert.deepEqual(await marker.allTextContents(),[label]);
 await byName(p,"Back").press("Enter");await selected.waitFor();
 assert.ok(await selected.evaluate(el=>el===document.activeElement));
 assert.deepEqual((await calls(p,"receipt")).map(d=>d.request_id),[ids[1],ids[1]]);
 assert.deepEqual(await calls(p,"call"),[]);
});

for(const width of [320,1180])test("Private results · exact matching receipt identities "+width,async t=>{
 const p=await mount(t,width,680),ids=["11111111-1111-4111-8111-111111111111","22222222-2222-4222-8222-222211111111","33333333-3333-4333-8333-333333333333","44444444-4444-4444-8444-444444444444"];
 await p.evaluate(ids=>{
   for(const [i,key] of ids.entries())fx.records.set(key,{app:fx.app.id,revision:fx.app.revision,tool:fx.tool.name,version:fx.tool.version,
     request_id:key,state:"succeeded",summary:i===3?"Fictional unique result":"Fictional same result",updated:1800000000,present:true,data:{observation:"Fictional result "+i}});
   fx.hook=d=>d.action==="results"?{items:d.cursor?[fx.records.get(ids[1]),fx.records.get(ids[2])]:[fx.records.get(ids[0]),fx.records.get(ids[3])],next:d.cursor?null:1}:null;
   fx.open();
 },ids);
 await click(p,"My results");const resultRows=p.locator(".ap-list .ap-row");
 await resultRows.nth(1).waitFor();await byName(p,"Show more").press("Enter");await resultRows.nth(3).waitFor();
 // Even a distinct full title may clip. Every entry in this group
 // has the same visible tool and minute.
 const expected=["Receipt #"+ids[0],"Receipt #"+ids[3].slice(-8),"Receipt #"+ids[1],"Receipt #"+ids[2].slice(-8)];
 const order=[ids[0],ids[3],ids[1],ids[2]];
 const observed=await resultRows.evaluateAll(rows=>rows.map(e=>({key:e.dataset.returnKey,text:e.textContent,mark:e.querySelector(".ap-receipt-key")?.textContent??null})));
 console.log("PRIVATE_RESULT_RECEIPT_IDENTITIES",JSON.stringify({width,observed}));
 assert.deepEqual(observed.map(x=>x.key),order);assert.deepEqual(observed.map(x=>x.mark),expected);
 for(const [i,key] of order.entries()){
   const row=p.locator('.ap-row[data-return-key="'+key+'"]');await row.focus();
   if(expected[i]){
     const mark=row.locator(".ap-receipt-key");assert.ok((await row.ariaSnapshot()).includes(expected[i]));
     await mark.scrollIntoViewIfNeeded();assert.ok(await mark.evaluate(el=>{
       const n=el.firstChild,q=new Range();for(let j=0;j<n.length;j++){
         if(/\s/.test(n.data[j]))continue;q.setStart(n,j);q.setEnd(n,j+1);const r=q.getBoundingClientRect();
         if(!r.width||!r.height||!el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)))return false;
       }return true;
     }));
   }
   await row.press("Enter");const detail=p.locator(".ap-scroll");await detail.getByText("Fictional result "+ids.indexOf(key),{exact:true}).waitFor();
   const mark=detail.locator(".ap-receipt-key");
   assert.equal(await mark.count()?await mark.textContent():null,expected[i]);
   await byName(p,"Back").press("Enter");await row.waitFor();assert.ok(await row.evaluate(e=>e===document.activeElement));
 }
 assert.deepEqual((await calls(p,"receipt")).map(r=>r.request_id),order);assert.deepEqual(await calls(p,"call"),[]);
});

// A later page may add a collision around the row the reader has already
// focused. Do not replace that row; Back resolves its exact current key.
for(const width of [320,1180])test("Private results · late matching sibling preserves exact reader "+width,async t=>{
 const p=await mount(t,width,680),ids=["11111111-1111-4111-8111-111111111111","22222222-2222-4222-8222-222211111111","33333333-3333-4333-8333-333333333333"];
 await p.evaluate(ids=>{
   for(const [i,key] of ids.entries())fx.records.set(key,{app:fx.app.id,revision:fx.app.revision,tool:fx.tool.name,version:fx.tool.version,
     request_id:key,state:"succeeded",summary:i===2?"Fictional other result":"Fictional same result",updated:i===2?1799999880:1800000000,present:true,data:{observation:"Fictional result "+i}});
   fx.retireSibling=false;
   fx.hook=d=>{
     if(d.action!=="results")return null;
     if(fx.retireSibling)return {items:[fx.records.get(ids[2]),fx.records.get(ids[0])],next:null};
     if(!d.cursor)return {items:[fx.records.get(ids[0]),fx.records.get(ids[2])],next:1};
     return new Promise(done=>{fx.releaseSibling=()=>done({items:[fx.records.get(ids[1])],next:null});});
   };
   fx.open();
 },ids);
 await click(p,"My results");
 const selected=p.locator('.ap-row[data-return-key="'+ids[0]+'"]'),marker=selected.locator(".ap-receipt-key");
 await selected.waitFor();assert.equal(await marker.count(),0);
 const original=await selected.elementHandle();
 await byName(p,"Show more").press("Enter");await p.waitForFunction(()=>typeof fx.releaseSibling==="function");
 await selected.focus();assert.ok(await original.evaluate(el=>el===document.activeElement));
 await p.evaluate(()=>fx.releaseSibling());await marker.waitFor();
 assert.equal(await marker.textContent(),"Receipt #"+ids[0]);
 assert.deepEqual(await original.evaluate(el=>[el.isConnected,el===document.activeElement]),[true,true]);
 assert.ok(await selected.evaluate(el=>{
   const r=el.getBoundingClientRect();return r.width>0&&r.height>0&&el.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2));
 }));
 assert.deepEqual(await calls(p,"receipt"),[]);
 await selected.press("Enter");const detail=p.locator(".ap-scroll");
 await detail.getByText("Fictional result 0",{exact:true}).waitFor();
 assert.equal(await detail.locator(".ap-receipt-key").textContent(),"Receipt #"+ids[0]);
 await p.evaluate(()=>fx.retireSibling=true);
 await byName(p,"Back").press("Enter");await selected.waitFor();
 await p.waitForFunction(key=>document.activeElement?.dataset.returnKey===key,ids[0]);
 assert.equal(await marker.count(),0);assert.equal(await p.locator('.ap-row[data-return-key="'+ids[1]+'"]').count(),0);
 assert.deepEqual((await calls(p,"receipt")).map(r=>r.request_id),[ids[0]]);
 assert.deepEqual(await calls(p,"call"),[]);assert.deepEqual(await calls(p,"share"),[]);
});

for(const [width,dir,scale] of [[320,"ltr",1],[1180,"rtl",1],[320,"rtl",2]])test("Private results · distinguish clipped summaries across pages "+width+" "+dir+" "+scale,async t=>{
 const p=await mount(t,width,780);
 const ids=await p.evaluate(({dir,scale})=>{
   document.documentElement.dir=dir;
   if(scale>1){
     const style=document.createElement("style");
     style.textContent=".ap-row .ap-copy :is(strong,small,.ap-receipt-key){font-size:"+15*scale+"px!important}";
     document.head.append(style);
   }
   const keys=Array.from({length:7},(_,i)=>String(i+1).repeat(8)+"-1111-4111-8111-"+String(i+1).repeat(12));
   keys[6]=keys[6].slice(0,-8)+keys[0].slice(-8);
   const prefix="Shared fictional prefix ".repeat(60);
   for(const [i,key] of keys.entries()){
     const twin=i===0||i===6;
     fx.records.set(key,{app:fx.app.id,revision:fx.app.revision,tool:fx.tool.name,version:fx.tool.version,
       request_id:key,state:"succeeded",summary:twin?prefix+(i?"second tail":"first tail"):"Other update "+i,
       updated:1800000000+(twin?0:i*120),present:true,data:{observation:"Saved update "+i}});
   }
   fx.hook=d=>d.action==="results"?{items:(d.cursor?keys.slice(6):keys.slice(0,6)).map(k=>fx.records.get(k)),next:d.cursor?null:21}:null;
   fx.open();return keys;
 },{dir,scale});
 await click(p,"My results");
 const rows=p.locator(".ap-list .ap-row");
 await rows.nth(5).waitFor();
 assert.equal(await rows.locator(".ap-receipt-key").count(),0);
 await byName(p,"Show more").press("Enter");await rows.nth(6).waitFor();
 const info=await rows.evaluateAll(els=>els.map(e=>{
   const title=e.querySelector("strong"),bounds=title.getBoundingClientRect(),tail=new Range();
   tail.setStart(title.firstChild,title.textContent.length-1);tail.setEnd(title.firstChild,title.textContent.length);
   const end=tail.getBoundingClientRect(),style=getComputedStyle(title);
   return {key:e.dataset.returnKey,title:title.textContent,clamped:style.webkitLineClamp==="2"&&
     bounds.height<=2*parseFloat(style.lineHeight)+1&&(!end.width||!end.height||end.bottom>bounds.bottom+1),
     marker:e.querySelector(".ap-receipt-key")?.textContent??null,fits:e.scrollWidth<=e.clientWidth+1};
 }));
 assert.deepEqual(info.map(x=>x.key),ids);
 assert.notEqual(info[0].title,info[6].title);
 assert.ok(info[0].clamped&&info[6].clamped,JSON.stringify(info));
 assert.deepEqual(info.map(x=>x.marker),ids.map((key,i)=>i===0||i===6?"Receipt #"+key:null));
 assert.ok(info.every(x=>x.fits));
 for(const i of [6,0]){
   const row=rows.nth(i),mark=row.locator(".ap-receipt-key");
   await row.focus();await mark.scrollIntoViewIfNeeded();
   assert.ok((await row.ariaSnapshot()).includes(info[i].marker));
   assert.ok(await mark.evaluate(el=>{
     const range=new Range();range.selectNodeContents(el);
     const parts=[...range.getClientRects()];return parts.length>0&&parts.every(r=>r.width&&r.height&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));
   }));
   await row.press("Enter");
   await p.locator(".ap-scroll").getByText("Saved update "+i,{exact:true}).waitFor();
   assert.equal(await p.locator(".ap-scroll .ap-receipt-key").textContent(),info[i].marker);
   await byName(p,"Back").press("Enter");await rows.nth(6).waitFor();
   assert.ok(await row.evaluate((el,id)=>el.dataset.returnKey===id&&el===document.activeElement,ids[i]));
 }
 assert.deepEqual((await calls(p,"receipt")).map(r=>r.request_id),[ids[6],ids[0]]);
 assert.deepEqual(await calls(p,"call"),[]);
});
for(const width of [320,1180])for(const status of [403,409,503])
test("Private history append · retire current access refusal, retain transient retry "+width+" "+status,async t=>{
  const p=await mount(t,width,680);
  const ids=await p.evaluate(status=>{
    const keys=Array.from({length:7},(_,i)=>"fixture-private-result-"+String(27-i).padStart(8,"0"));
    for(const [i,key] of keys.entries())fx.records.set(key,{app:fx.app.id,revision:fx.app.revision,
      tool:fx.tool.name,version:fx.tool.version,request_id:key,state:"succeeded",
      summary:"Fictional private history "+i,updated:1800000000-i,present:true,data:{observation:"Fictional record "+i}});
    fx.refused=true;
    fx.hook=d=>{
      if(d.action!=="results")return null;
      const items=(d.cursor===21?keys.slice(6):keys.slice(0,6)).map(key=>fx.records.get(key));
      if(d.cursor===21&&fx.refused)return new Promise((resolve,reject)=>{
        fx.releaseDenied=()=>reject(Object.assign(Error(status===503?"Service unavailable. Refresh to verify the saved state.":status===403?"Check your membership and app access.":"The workspace changed. Refresh before trying again."),{status}));
      });
      return {items,next:d.cursor===21?null:21};
    };
    fx.open();return keys;
  },status);
  await click(p,"My results");
  const rows=p.locator(".ap-list .ap-row"),chosen=p.locator('.ap-row[data-return-key="'+ids[2]+'"]');
  await rows.nth(5).waitFor();
  assert.deepEqual(await rows.evaluateAll(e=>e.map(x=>x.dataset.returnKey)),ids.slice(0,6));
  const prior=await chosen.elementHandle();
  await byName(p,"Show more").press("Enter");await p.waitForFunction(()=>!!fx.releaseDenied);
  await chosen.focus();assert.ok(await prior.evaluate(e=>e===document.activeElement));
  await p.evaluate(()=>fx.releaseDenied());
  const retry=byName(p,"Try again");await retry.waitFor();
  const retired=status!==503;
  const observed=await rows.evaluateAll(e=>e.map(x=>x.dataset.returnKey));
  console.log("PRIVATE_HISTORY_AUTHORITY",JSON.stringify({width,status,observed,active:await p.evaluate(()=>document.activeElement?.textContent)}));
  assert.deepEqual(observed,retired?[]:ids.slice(0,6));
  if(retired){
    assert.ok(await retry.evaluate(e=>e===document.activeElement));
    assert.equal(await prior.evaluate(e=>e.isConnected),false);
    assert.equal(await p.getByText(/Fictional private history/).count(),0);
  }else assert.deepEqual(await prior.evaluate(e=>[e.isConnected,e===document.activeElement]),[true,true]);
  await p.evaluate(()=>fx.refused=false);
  await retry.press("Enter");
  await rows.nth(retired?5:6).waitFor();
  assert.deepEqual(await rows.evaluateAll(e=>e.map(x=>x.dataset.returnKey)),retired?ids.slice(0,6):ids);
  assert.deepEqual((await calls(p,"results")).map(d=>d.cursor),[0,21,retired?0:21]);
  for(const action of ["receipt","call","share","vote","preferences"])assert.deepEqual(await calls(p,action),[]);
});

for(const [width,scale] of [[320,1],[320,2],[1180,2]])for(const dir of ["ltr","rtl"])
test("Installed App exact operation title tail "+width+" "+scale+"x "+dir,async t=>{
 const p=await mount(t,width,760);p.setDefaultTimeout(12000);
 const prefix="Release verification and repeatable inventory comparison for the regional engineering team ".repeat(2);
 const keys=["status_north","status_south","ordinary"],titles=[prefix+"A",prefix+"B","Short operation"],description="Read an exact regional result.";
 assert.ok(titles.every(s=>[...s].length<=200));
 await p.evaluate(({keys,titles,description,dir})=>{
   document.documentElement.dir=dir;
   const tools=keys.map((name,i)=>({name,title:titles[i],description,version:String(i+1).repeat(64),
     inputSchema:{type:"object",properties:{scope:{type:"string",title:"Scope"}}}}));
   fx.hook=data=>{
      if(data.action==="tools")return {items:tools,next:null};
      if(data.action==="describe")return {item:tools.find(tool=>tool.name===data.tool&&tool.version===data.version)};
   };
   fx.open();
 },{keys,titles,description,dir});
 const panel=p.locator(".apps-host"),list=panel.locator(".ap-list"),rows=list.locator(".ap-row");
 await list.locator('[data-return-key="ordinary"]').waitFor();
 assert.deepEqual(await rows.evaluateAll(els=>els.map(e=>e.dataset.returnKey)),keys);
 assert.equal(await rows.locator(".ap-operation-key").count(),0);
 const enlarge=()=>list.evaluate((el,scale)=>{
   const nodes=[el,...el.querySelectorAll("*")],sizes=nodes.map(n=>parseFloat(getComputedStyle(n).fontSize));
   nodes.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*scale+"px","important"));
 },scale);
 const observed=[];
 for(let i=0;i<keys.length;i++){
   await enlarge();
   const row=list.locator('[data-return-key="'+keys[i]+'"]'),strong=row.locator(".ap-copy strong");
   const target=await strong.evaluate(async el=>{
    await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
    const port=el.closest(".ap-scroll"),r=new Range(),last=el.lastChild;
    r.setStart(last,last.length-1);r.setEnd(last,last.length);
    const b=r.getBoundingClientRect(),pr=port.getBoundingClientRect();
    const from=port.scrollTop,to=Math.max(0,Math.min(port.scrollHeight-port.clientHeight,from+b.top+b.height/2-(pr.top+pr.bottom)/2));
    return {from,to,x:(pr.left+pr.right)/2,y:(pr.top+pr.bottom)/2};
   });
   // Back restores the exact previously focused row. A genuine reader wheel
   // gesture releases its owned reading position; a direct scrollTop write
   // is not a new reader gesture. Keep the same glyph and hit-test oracle.
   if(Math.abs(target.to-target.from)>1){
    await p.mouse.move(target.x,target.y);
    await p.mouse.wheel(0,Math.round(target.to-target.from));
    await p.waitForFunction(({key,to})=>{
      const row=Array.from(document.querySelectorAll(".ap-list .ap-row")).find(el=>el.dataset.returnKey===key);
      return row&&Math.abs(row.closest(".ap-scroll").scrollTop-to)<=2;
    },{key:keys[i],to:target.to});
   }
   if(i)assert.ok(await list.locator('[data-return-key="'+keys[i-1]+'"]').evaluate(e=>document.activeElement===e));
   const g=await strong.evaluate(async el=>{
    const port=el.closest(".ap-scroll"),r=new Range(),last=el.lastChild;
    r.setStart(last,last.length-1);r.setEnd(last,last.length);
    await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
    const q=r.getBoundingClientRect(),s=el.getBoundingClientRect(),c=port.getBoundingClientRect(),hit=document.elementFromPoint(q.x+q.width/2,q.y+q.height/2);
    return {title:el.textContent,tail:last.textContent.slice(-1),glyph:[q.x,q.y,q.width,q.height],clip:[s.left,s.top,s.right,s.bottom],
     port:[c.left,c.top,c.right,c.bottom],clamp:getComputedStyle(el).webkitLineClamp,dir:getComputedStyle(el.closest("button")).direction,
     positive:q.width>0&&q.height>0&&q.left>=Math.max(s.left,c.left)-1&&q.right<=Math.min(s.right,c.right)+1&&q.top+q.height/2>=Math.max(s.top,c.top)&&q.top+q.height/2<=Math.min(s.bottom,c.bottom),
     hit:el.contains(hit),spill:Math.max(0,port.scrollWidth-port.clientWidth)};
   });
   observed.push({...g,ax:await row.ariaSnapshot()});
   await row.focus();await p.keyboard.press("Enter");await panel.getByLabel("Scope",{exact:true}).waitFor();
   await byName(p,"Back").press("Enter");await row.waitFor();
   assert.ok(await row.evaluate(e=>document.activeElement===e));
 }
 const described=(await calls(p,"describe")).map(d=>[d.tool,d.version]);
 console.log("INSTALLED_OPERATION_TAIL",JSON.stringify({width,scale,dir,observed,described}));
 assert.deepEqual(described,keys.map((key,i)=>[key,String(i+1).repeat(64)]));
 for(const op of ["call","preferences","share","vote","acknowledge"])assert.deepEqual(await calls(p,op),[]);
 assert.deepEqual(observed.map(x=>x.title),titles);
 assert.ok(observed.every((x,i)=>x.ax.includes(titles[i])&&x.dir===dir&&x.spill<=1));
 assert.ok(observed[2].positive&&observed[2].hit,"short title readable");
 assert.ok(observed.every(x=>x.positive&&x.hit),"every operation's exact title tail remains readable in the existing scroller");
});

for(const [width,dir] of [[320,"rtl"],[1180,"ltr"]])test("Inline passive snapshots · exact visible message identity "+width+" "+dir,async t=>{
 const p=await mount(t,width,844,{guest:width===320});
 await p.evaluate(dir=>{
   document.documentElement.dir=dir;
   const cards=[89,90].map(event=>({event,app:"build",revision:"r1",name:"Updates",provider:"Workshop",author:"Ari",
     mode:"snapshot",summary:"Same fictional snapshot.",destination:fx.ctx.destination,audience:"Release · 6 members",
     stamp:"s"+event,updated:1800000000,data:{observation:"Same fictional saved evidence."}}));
   fx.shared=cards;
   for(const card of cards){
     const slot=document.createElement("div");document.querySelector("#chat").append(slot);fx.panel.card(slot,structuredClone(card));
   }
   fx.hook=d=>d.action==="shared"?{items:cards.filter(c=>d.events.includes(c.event)),next:null}:undefined;
 },dir);
 const chat=p.locator("#chat"),host=p.locator(".ap-panel"),source="Workshop · build",observed=[];
 for(const event of [89,90]){
   const slot=chat.locator('[data-app-event="'+event+'"]'),group=slot.getByRole("group"),open=group.getByRole("button",{name:"Open",exact:true});
   await open.waitFor();const marker=group.locator("bdi").filter({hasText:new RegExp("^Message #"+event+"$")});
   let geometry=null;
   if(await marker.count()===1){
     await marker.scrollIntoViewIfNeeded();geometry=await marker.evaluate(async e=>{
       const {elementPlacement}=await import("/ui.js"),{clip}=elementPlacement(e),n=e.firstChild;
       const items=[...n.data.matchAll(/\S/gu)].map(m=>{const range=new Range();range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);const r=range.getBoundingClientRect();return r.width>0&&r.height>0&&r.left>=clip.left-.5&&r.right<=clip.right+.5&&r.top>=clip.top-.5&&r.bottom<=clip.bottom+.5&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));});
       return {text:e.textContent,dir:e.dir,items};
     });
   }
   const groupName=await group.getAttribute("aria-label"),ax=(await group.ariaSnapshot()).split("\n")[0],description=await open.getAttribute("aria-description");
   const rendered=await group.innerText();
   observed.push({event,groupName,ax,description,geometry,rendered});
   await open.focus();await p.keyboard.press("Enter");
   const detail=host.locator('[data-app-event="'+event+'"]');await detail.waitFor();await detail.getByText("Same fictional saved evidence.",{exact:true}).waitFor();
   assert.ok(await host.getByText("Message #"+event,{exact:true}).isVisible(), "Existing opened detail identifies this exact message");
   await byName(p,"Close Apps").press("Enter");await host.waitFor({state:"hidden"});
   assert.ok(await open.isVisible());
 }
 console.log("INLINE_SNAPSHOT_EXACT_IDENTITY",JSON.stringify({width,dir,observed}));
 const reads=await calls(p,"shared");assert.deepEqual(reads.map(r=>r.events),[[89],[90]]);
 const actions=await p.evaluate(()=>fx.calls.map(d=>d.action));
 assert.ok(actions.every(action=>["shared","catalog"].includes(action)),JSON.stringify(actions));
 assert.deepEqual(await p.evaluate(()=>[fx.writes.size,fx.shared.length]),[0,2]);
 assert.ok(observed.every(r=>r.groupName==="Updates · "+source+" · Shared by Ari · Release · 6 members · Message #"+r.event&&r.ax.includes(r.groupName)&&r.description===source+" · Message #"+r.event&&r.geometry?.dir==="ltr"&&r.geometry.items.length>0&&r.geometry.items.every(Boolean)),JSON.stringify(observed));
 assert.notEqual(observed[0].rendered,observed[1].rendered);
});

for(const width of [320,1180])test("Private saved result visible provenance and exact passive return "+width,async t=>{
 const p=await mount(t,width,640),ids=["11111111-1111-4111-8111-111111111111","22222222-2222-4222-8222-222211111111"];
 await p.evaluate(keys=>{
  for(const [i,key] of keys.entries())fx.records.set(key,{app:fx.app.id,revision:fx.app.revision,tool:fx.tool.name,version:fx.tool.version,request_id:key,state:"succeeded",summary:"Current reading",updated:1800000000,present:false,data:{observation:"Recorded reading "+i}});
  fx.open();
 },ids);
 await click(p,"My results");const selected=p.locator('.ap-row[data-return-key="'+ids[1]+'"]');await selected.waitFor();await selected.press("Enter");
 const detail=p.locator(".ap-scroll");await detail.getByText("Recorded reading 1",{exact:true}).waitFor();
 const caption=detail.locator(".ap-private"),marker=detail.locator(".ap-receipt-key");await caption.scrollIntoViewIfNeeded();
 const state=await caption.evaluate(e=>{const n=[...e.childNodes].find(n=>n.nodeType===Node.TEXT_NODE&&n.data.trim()),r=new Range(),glyph=[];for(const m of n.data.matchAll(/\S/gu)){r.setStart(n,m.index);r.setEnd(n,m.index+m[0].length);const q=r.getBoundingClientRect();glyph.push(q.width>0&&q.height>0&&e.contains(document.elementFromPoint(q.x+q.width/2,q.y+q.height/2)));}return {text:e.innerText,glyphs:glyph.every(Boolean),count:glyph.length};});
 const visible=await detail.innerText(),ax=await caption.ariaSnapshot(),identity=await marker.textContent();
 console.log("PRIVATE_SAVED_RESULT_PROVENANCE",JSON.stringify({width,state,ax,identity,visible}));
 assert.equal(identity,"Receipt #"+ids[1]);assert.match(visible,/Workshop/);assert.match(visible,/Recorded reading 1/);assert.doesNotMatch(visible,/Recorded reading 0/);
 assert.ok(state.glyphs&&state.count>0);assert.ok(ax.includes(state.text));
 await byName(p,"Back").press("Enter");await selected.waitFor();assert.ok(await selected.evaluate(e=>e===document.activeElement));
 assert.deepEqual((await calls(p,"receipt")).map(d=>d.request_id),[ids[1]]);assert.deepEqual(await calls(p,"call"),[]);
 assert.equal(state.text,"Saved result · Only you in Studio");
});

for(const [width,height,scale,dir] of [[320,420,2,"rtl"],[568,240,2,"ltr"]])
test("Pass171 saved results local keyboard reopen lost read retry Back and Close "+width,async t=>{
 const p=await mount(t,width,height),ids=["11111111-1111-4111-8111-111111111111","22222222-2222-4222-8222-222211111111"];
 await p.evaluate(({ids,dir,scale})=>{
   document.documentElement.dir=dir;
   for(const [i,key] of ids.entries())fx.records.set(key,{app:fx.app.id,revision:fx.app.revision,tool:fx.tool.name,
    version:fx.tool.version,request_id:key,state:"succeeded",summary:"Saved result",updated:1800000000,present:true,data:{observation:"Saved detail "+i}});
   fx.lost="receipt";
   const outside=document.createElement("button");outside.textContent="Open saved app";outside.id="pass171-launch";
   outside.onclick=()=>fx.panel.open(structuredClone(fx.app),outside);document.querySelector(".apps-host").before(outside);
   document.styleSheets[0].insertRule(".ap-panel,.ap-panel *{font-size:"+(14*scale)+"px!important}",document.styleSheets[0].cssRules.length);
 },{ids,dir,scale});
 const launch=byName(p,"Open saved app");await launch.press("Enter");const results=byName(p,"My results");await results.waitFor();
 const records=[];
 async function sample(el,label){const s=await el.evaluate(async(e,label)=>{const {rect:r,clip}= (await import("/ui.js")).elementPlacement(e);const title=e.querySelector(".ap-copy strong"),range=new Range();if(title)range.selectNodeContents(title);const first=title&&range.getClientRects()[0];return {label,oversized:r.height>clip.bottom-clip.top+1,titleFirst:first&&{rect:first.toJSON(),full:first.top>=clip.top-1&&first.bottom<=clip.bottom+1&&first.left>=clip.left-1&&first.right<=clip.right+1,hit:e.contains(document.elementFromPoint((first.left+first.right)/2,(first.top+first.bottom)/2))},focus:e===document.activeElement&&e.matches(":focus-visible"),full:r.left>=clip.left-1&&r.right<=clip.right+1&&r.top>=clip.top-1&&r.bottom<=clip.bottom+1,hit:e.contains(document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2)),rect:r.toJSON(),clip};},label);records.push(s);assert.ok(s.focus&&s.hit&&(s.full||s.oversized&&s.titleFirst?.full&&s.titleFirst?.hit),JSON.stringify(s));}
 await results.focus();await p.keyboard.press("Enter");const row=p.locator('.ap-row[data-return-key="'+ids[1]+'"]');await row.waitFor();
 await row.focus();await p.keyboard.press("Shift+Tab");await p.keyboard.press("Tab");await sample(row,"Exact saved result row");
 await p.keyboard.press("Enter");const retry=byName(p,"Try again"),marker=p.locator(".ap-scroll .ap-receipt-key");await retry.waitFor();
 assert.equal(await marker.textContent(),"Receipt #"+ids[1]);assert.equal(await p.getByText(/Saved detail/).count(),0);
 for(let i=0;i<12&&!await retry.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Tab");await p.waitForTimeout(120);await sample(retry,"Retry");
 await p.evaluate(()=>{fx.hook=d=>d.action==="receipt"?new Promise(resolve=>{fx.resume=()=>resolve({item:fx.records.get(d.request_id)});}):null;});
 await p.keyboard.press("Enter");await p.waitForFunction(()=>!!fx.resume);assert.equal(await marker.textContent(),"Receipt #"+ids[1]);assert.equal(await p.getByText(/Saved detail/).count(),0);
 await p.evaluate(()=>{const resume=fx.resume;fx.hook=null;resume();});await p.getByText("Saved detail 1",{exact:true}).waitFor();
 assert.equal(await marker.textContent(),"Receipt #"+ids[1]);
 const back=byName(p,"Back");await back.focus();await sample(back,"Back");await p.keyboard.press("Enter");await row.waitFor();await sample(row,"Return exact saved row");
 await p.keyboard.press("Enter");await p.getByText("Saved detail 1",{exact:true}).waitFor();assert.equal(await marker.textContent(),"Receipt #"+ids[1]);assert.equal(await p.getByText("Saved detail 0",{exact:true}).count(),0);
 const close=byName(p,"Close Apps");await close.focus();await sample(close,"Close Apps");await p.keyboard.press("Enter");await p.locator(".apps-host").waitFor({state:"hidden"});assert.ok(await launch.isVisible());assert.ok(await p.evaluate(()=>!document.activeElement.closest(".apps-host")));
 console.log("PASS171_APP_HISTORY",JSON.stringify({width,height,scale,dir,records,actions:await p.evaluate(()=>fx.calls.map(d=>d.action))}));
 assert.deepEqual((await calls(p,"receipt")).map(d=>d.request_id),[ids[1],ids[1],ids[1]]);
 assert.ok(await p.evaluate(()=>fx.calls.every(d=>["catalog","tools","describe","results","receipt"].includes(d.action))&&fx.writes.size===0));
});

test("Oversized saved result keeps a deliberate wheel during Tab",async t=>{
  const p=await mount(t,320,240);
  await p.evaluate(()=>{
    document.styleSheets[0].insertRule(".ap-panel,.ap-panel *{font-size:28px!important}",document.styleSheets[0].cssRules.length);
    for(let i=1;i<=5;i++){
      const id=i+"1111111-1111-4111-8111-111111111111";
      fx.records.set(id,{app:fx.app.id,revision:fx.app.revision,request_id:id,state:"succeeded",
        tool:fx.tool.name,version:fx.tool.version,summary:"Stored build status",updated:1800000000});
    }
    fx.open();
  });
  await byName(p,"My results").press("Enter");
  const pane=p.locator(".ap-scroll"),rows=pane.locator(".ap-row"),row=rows.nth(1);
  await rows.first().focus();await p.keyboard.press("Tab");
  assert.ok(await row.evaluate(async e=>{
    const {clip}=(await import("/ui.js")).elementPlacement(e),title=e.querySelector(".ap-copy strong");
    const range=new Range();range.selectNodeContents(title);
    const line=range.getClientRects()[0],text=document.createTreeWalker(title,NodeFilter.SHOW_TEXT).nextNode();
    range.setStart(text,0);range.setEnd(text,1);
    return e===document.activeElement&&e.matches(":focus-visible")&&[line,range.getBoundingClientRect()].every(r=>
      r.width>0&&r.height>0&&r.top>=clip.top-.5&&r.bottom<=clip.bottom+.5&&r.left>=clip.left-.5&&r.right<=clip.right+.5&&
      title.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));
  }));
  await p.keyboard.press("Shift+Tab");await p.keyboard.down("Tab");
  assert.ok(await row.evaluate(e=>e===document.activeElement&&e.offsetHeight>e.closest(".ap-scroll").clientHeight));
  const box=await pane.boundingBox();await p.mouse.move(box.x+box.width/2,box.y+box.height/2);
  const start=await pane.evaluate(e=>{
    e.addEventListener("wheel",()=>e.addEventListener("scrollend",()=>fx.ended=true,{once:true}),{once:true,passive:true});
    return e.scrollTop;
  });
  await p.mouse.wheel(0,220);await p.waitForFunction(()=>fx.ended);
  const moved=await pane.evaluate(e=>e.scrollTop);assert.ok(moved>start);
  await p.keyboard.up("Tab");
  assert.ok(await row.evaluate((e,y)=>e===document.activeElement&&e.closest(".ap-scroll").scrollTop===y,moved));
  assert.deepEqual(await calls(p,"receipt"),[]);assert.deepEqual(await calls(p,"call"),[]);
});

for(const mode of ["ordinary","parked wheel","newer focus","rotation"])
test("Apps oversized saved result fresh held Tab ownership · "+mode,async t=>{
 const p=await mount(t,568,240),ids=["11111111-1111-4111-8111-111111111111","22222222-2222-4222-8222-222211111111"];
 await p.evaluate(ids=>{
   for(const [i,key] of ids.entries())fx.records.set(key,{app:fx.app.id,revision:fx.app.revision,tool:fx.tool.name,
     version:fx.tool.version,request_id:key,state:"succeeded",summary:"Saved result",updated:1800000000,present:true,data:{observation:"Saved detail "+i}});
   fx.open();document.styleSheets[0].insertRule(".ap-panel,.ap-panel *{font-size:28px!important}",document.styleSheets[0].cssRules.length);
 },ids);
 await byName(p,"My results").press("Enter");
 const row=p.locator('.ap-row[data-return-key="'+ids[1]+'"]'),body=p.locator(".ap-scroll");
 await row.waitFor();await row.focus();await p.keyboard.press("Shift+Tab");
 await p.keyboard.down("Tab");
 t.after(()=>p.keyboard.up("Tab").catch(()=>{}));
 await p.waitForFunction(id=>document.activeElement?.dataset.returnKey===id,ids[1]);
 const sample=()=>row.evaluate(async e=>{
   const pane=e.closest(".ap-scroll"),{rect,clip}= (await import("/ui.js")).elementPlacement(e),title=e.querySelector(".ap-copy strong"),range=new Range();
   range.selectNodeContents(title);const first=[...range.getClientRects()].find(r=>r.width>0&&r.height>0);
   return {scroll:pane.scrollTop,focus:e===document.activeElement,active:document.activeElement.tagName,
     oversized:rect.height>clip.bottom-clip.top,titleFull:!!first&&first.top>=clip.top-.5&&first.bottom<=clip.bottom+.5,
     hit:!!first&&e.contains(document.elementFromPoint(first.x+first.width/2,first.y+first.height/2)),rect:rect.toJSON(),clip};
 });
 const initial=await sample();assert.ok(initial.focus&&initial.oversized,JSON.stringify(initial));
 const readCount=(await p.evaluate(()=>fx.calls.length));
 if(mode==="parked wheel"){
   await p.waitForFunction(()=>document.querySelector(".ap-scroll").scrollTop>20);
   await body.evaluate(pane=>{window.savedTabMotion=[];for(const type of ["wheel","scrollend"])
     pane.addEventListener(type,e=>savedTabMotion.push({type,trusted:e.isTrusted,y:pane.scrollTop}));});
   const point=await body.evaluate(e=>{const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2};});
   await p.mouse.move(point.x,point.y);await p.mouse.wheel(0,-5000);
   await p.waitForFunction(()=>{const pane=document.querySelector(".ap-scroll"),motion=window.savedTabMotion||[];
     return pane.scrollTop===0&&motion.some(x=>x.type==="wheel"&&x.trusted)&&motion.some(x=>x.type==="scrollend"&&x.trusted&&x.y===0);});
 }else if(mode==="newer focus"){
   await p.getByRole("searchbox",{name:"Search my results"}).click();
 }else if(mode==="rotation"){
   await p.setViewportSize({width:568,height:280});await p.waitForFunction(()=>innerHeight===280);await p.waitForTimeout(100);
 }
 const parked=await sample();
 await p.keyboard.up("Tab");await p.waitForTimeout(120);
 const after=await sample(),motion=await p.evaluate(()=>window.savedTabMotion||[]);
 console.log("APPS_FRESH_TAB_OWNERSHIP",JSON.stringify({mode,initial,parked,after,motion}));
 if(mode==="ordinary")assert.ok(after.focus&&after.titleFull&&after.hit,JSON.stringify(after));
 else if(mode==="newer focus"){assert.equal(after.active,"INPUT");assert.equal(after.scroll,parked.scroll);}
 else {assert.ok(after.focus);assert.equal(after.scroll,parked.scroll);}
 if(mode==="parked wheel")assert.ok(parked.scroll===0&&!parked.titleFull&&motion.some(x=>x.type==="wheel"&&x.trusted)&&motion.some(x=>x.type==="scrollend"&&x.trusted&&x.y===0));
 assert.equal(await p.evaluate(()=>fx.calls.length),readCount);
 assert.deepEqual(await calls(p,"receipt"),[]);assert.deepEqual(await calls(p,"call"),[]);assert.equal(await p.evaluate(()=>fx.writes.size),0);
});

for(const width of [320,1180])test("Provider operation required blank values preserve advertised schema · "+width,async t=>{
 const p=await mount(t,width,640);
 await p.evaluate(()=>{
   fx.tool.inputSchema={type:"object",additionalProperties:false,properties:{
     blank:{type:"string",title:"Explicit blank",minLength:0,maxLength:80},
     ordinary:{type:"string",title:"Blank by default"},
     note:{type:"string",title:"Required note",minLength:2},optional:{type:"string",title:"Optional note"}
   },required:["blank","ordinary","note"]};fx.open();
 });
 const blank=p.getByLabel("Explicit blank",{exact:true}),ordinary=p.getByLabel("Blank by default",{exact:true}),note=p.getByLabel("Required note",{exact:true});
 for(const field of [blank,ordinary])await field.locator("..").getByText("Blank sends empty text",{exact:true}).waitFor();
 const run=byName(p,"Run privately");await run.waitFor();
 await run.press("Enter");assert.deepEqual(await calls(p,"call"),[]);
 await note.fill("x");await run.press("Enter");assert.deepEqual(await calls(p,"call"),[]);
 await note.fill("OK");
 const valid=await p.locator(".ap-form").evaluate(form=>Array.from(form.querySelectorAll("input")).map(e=>({name:e.ariaLabel,required:e.required,valid:e.validity.valid,value:e.value})));
 console.log("PROVIDER_EMPTY_REQUIRED",JSON.stringify({width,valid}));
 assert.deepEqual(valid,[{name:"Explicit blank",required:false,valid:true,value:""},{name:"Blank by default",required:false,valid:true,value:""},{name:"Required note",required:true,valid:true,value:"OK"},{name:"Optional note",required:false,valid:true,value:""}]);
 await run.press("Enter");
 await p.getByText("Only you in Studio").waitFor();
 assert.deepEqual((await calls(p,"call")).map(d=>d.arguments),[{blank:"",ordinary:"",note:"OK"}]);assert.deepEqual(await calls(p,"share"),[]);
});

for(const width of [320,1180])test("Provider operation blank text rejected by pattern can be corrected · "+width,async t=>{
 const p=await mount(t,width,640);
 await p.evaluate(()=>{
   fx.tool.inputSchema={type:"object",additionalProperties:false,properties:{
     build:{type:"string",title:"Build",pattern:"^.+$"},days:{type:"integer",title:"Days"}
   },required:["build"]};
   // Schema rejection returns a failed receipt without a summary or data.
   fx.hook=d=>{
     if(d.action!=="call")return;
     const {app,revision,tool,version,request_id,arguments:args}=d;
     const valid=typeof args.build==="string"&&new RegExp(fx.tool.inputSchema.properties.build.pattern).test(args.build);
     const item={app,revision,tool,version,request_id,state:valid?"succeeded":"failed",updated:1800000000+fx.records.size};
     if(valid)Object.assign(item,{summary:"Build "+args.build+" passed.",data:null,present:true});
     fx.records.set(request_id,item);return {item};
   };
   fx.open();
 });
 const build=p.getByLabel("Build",{exact:true}),days=p.getByLabel("Days",{exact:true}),run=byName(p,"Run privately");
 const hint=build.locator("..").getByText("Blank sends empty text",{exact:true});
 await hint.waitFor();assert.ok(await build.evaluate(e=>!e.required&&e.validity.valid));
 await days.fill("14");await run.press("Enter");
 await p.getByText("Failed",{exact:true}).waitFor();
 await p.getByText("The app couldn’t finish this request. Go back to check your inputs.",{exact:true}).waitFor();
 assert.equal(await build.count(),0);assert.equal(await byName(p,"Check receipt").count(),0);
 assert.deepEqual((await calls(p,"call")).map(d=>d.arguments),[{build:"",days:14}]);
 await byName(p,"Back").press("Enter");await hint.waitFor();
 assert.ok(await build.isEditable()&&await days.isEditable()&&await run.isEnabled());
 assert.equal(await build.inputValue(),"");assert.equal(await days.inputValue(),"14");
 await build.fill("735");await run.press("Enter");
 await p.getByText("Build 735 passed.",{exact:true}).waitFor();
 await p.getByText("Only you in Studio",{exact:true}).waitFor();
 const attempts=await calls(p,"call");
 assert.deepEqual(attempts.map(d=>d.arguments),[{build:"",days:14},{build:"735",days:14}]);
 assert.ok(attempts.every(d=>d.request_id));assert.notEqual(attempts[0].request_id,attempts[1].request_id);
 assert.deepEqual(await calls(p,"receipt"),[]);assert.deepEqual(await calls(p,"share"),[]);
});

for(const width of [320,1180])for(const mode of ["required null","optional null","optional omission","required false","restricted enum"])test("Provider nullable boolean · "+mode+" at "+width,async t=>{
 const p=await mount(t,width);
 await p.evaluate(mode=>{
   Object.assign(fx.tool.inputSchema.properties,{ready:{title:"Ready",type:["boolean","null"],...(mode==="restricted enum"?{enum:[true,false]}:{})}});
   if(mode.startsWith("required"))fx.tool.inputSchema.required.push("ready");
   fx.open();
 },mode);
 await fill(p);
 const field=p.getByRole("combobox",{name:"Ready",exact:true});await field.waitFor();
 const labels=await field.locator("option").allTextContents();
 console.log("NULLABLE_CHOICES",JSON.stringify({width,mode,labels,initial:await field.inputValue()}));
 assert.equal(await field.inputValue(),"");
 if(mode==="restricted enum")assert.deepEqual(labels,["Use default","true","false"]);
 else if(mode.endsWith("null")){
   assert.equal(labels.filter(s=>s==="null").length,1,"Explicit valid null is a distinct choice, not omitted input");
   await field.selectOption({label:"null"});
 }else if(mode==="required false")await field.selectOption({label:"false"});
 if(mode==="required null"||mode==="required false")assert.ok(await field.evaluate(el=>el.validity.valid));
 await click(p,"Run privately");await p.getByText("Only you in Studio",{exact:true}).waitFor();
 const args=(await calls(p,"call")).map(d=>d.arguments);
 assert.deepEqual(args,[{build:"735",days:30,...(mode.endsWith("null")?{ready:null}:mode==="required false"?{ready:false}:{})}]);
});
