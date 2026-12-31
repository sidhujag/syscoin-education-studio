// The real Apps UI with a curated directory. All transport is intercepted locally.
const {before,after,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
const origin="https://manage.example.invalid";
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());
const button=(p,name)=>p.getByRole("button",{name,exact:true});
const select=p=>p.locator(".ap-row").filter({hasText:"Release checks"});
const review=async p=>{await button(p,"Manage").click();await select(p).click();};

async function mount(t,width=390,height=844,{guest=false,manage=true,clock=false,shortConfirmation=false}={}){
  const p=await browser.newPage({viewport:{width,height},hasTouch:width<600,offline:true,serviceWorkers:"block"});
  p.setDefaultTimeout(3500);
  const now=Math.floor(Date.now()/1000),calls=[],errors=[],receipts=new Map();
  if(clock)await p.clock.install({time:new Date(now*1000)});
  const user={role:guest?"participant":"owner",channels:guest,conversations:true,apps:true,
    email:"person@example.invalid",expires_at:now+3600,fresh_until:now+(shortConfirmation?60:3600)};
  const channel={id:3,title:"Releases",latest:1,revision:1,updated_at:now};
  const members=[{id:"coordinator",rank:"coordinator",name:"Aster",role:"Coordinator",sector:"studio"}];
  const item={id:"build",name:"Release checks",provider:"Harbor",description:"Check a build before shipping.",
    installed:false,permissions:{invoke:true,present:false,subscribe:true}};
  const fx={p,user,item,manage,calls,receipts,changes:()=>calls.filter(c=>c.action==="install_change")};
  const stamp=()=>fx.preview||"approved-"+receipts.size;
  function apps(data){
    const {action,app,installed,preview,request_id}=data;
    switch(action){
    case "catalog":return {items:item.installed&&!fx.privateOff?[{...item,enabled:false,revision:"r2"}]:[],
      pins:[],next:null,discover:true,...fx.manage?{manage:true}:{}};
    case "discover":return {items:[],next:null};
    case "managed":return {items:[item,{...item,id:"calendar",name:"Release calendar",installed:true}]};
    case "install_preview":
      assert.deepEqual(data,{action,app:item.id,installed:!item.installed});
      return {item,installed,affected:3,preview:stamp()};
    case "install_change":
      assert.deepEqual(data,{action,app:item.id,installed,preview,request_id});
      assert.match(request_id,/^[a-zA-Z0-9_-]{16,80}$/);
      if(!receipts.has(request_id)){
        assert.equal(preview,stamp());
        assert.equal(installed,!item.installed);
        item.installed=installed;
        receipts.set(request_id,{app,installed,request_id,updated:now});
      }
      return {receipt:receipts.get(request_id)};
    default:throw Error("Unexpected app request "+action);
    }
  }
  p.on("pageerror",e=>errors.push(e.message));
  t.after(async()=>{await p.close();assert.deepEqual(errors,[]);});
  await p.route("**/*",async route=>{
    try{
      const req=route.request(),url=new URL(req.url());
      assert.equal(url.origin,origin);
      if(url.pathname!=="/api/studio"){
        assert.match(url.pathname,/^\/(?:[\w-]+\.(js|css|svg)|(?:p01|team)\.png)?$/);
        return await route.fulfill({path:path.join(__dirname,"../portal",url.pathname==="/"?"index.html":url.pathname)});
      }
      const op=url.searchParams.get("op");
      assert.equal(req.method(),op==="apps"?"POST":"GET");
      if(op==="apps"){
        const data=req.postDataJSON();
        calls.push(data);
        if(fx.hook&&await fx.hook(data,route,apps))return;
        return await route.fulfill({json:apps(data)});
      }
      const json={session:user,snapshot:{now,members,version:1,usage:{calls:0,budget:0},enabled:false,
        projects:[],activity:[],cases:[],app_revision:fx.revision||1},conversations:{channels:[channel]},
        "channel-list":{id:"human-"+"7".repeat(32),name:"Janet Li",channels:[channel],members,tasks:[]},
        "channel-read":{thread:"group:3",group:{...channel,members:["coordinator"]},names:{},items:[]}}[op];
      assert.ok(json,op);
      await route.fulfill({json});
    }catch(e){errors.push(e.message);await route.abort().catch(()=>{});}
  });
  await p.goto(origin+"/",{waitUntil:"domcontentloaded"});
  if(guest)await button(p,"Workspace").click();
  await p.locator(".apps-directory").click();
  await p.locator(".ap-search").waitFor();
  return fx;
}
async function check(p,w,tag){
  assert.deepEqual(await p.evaluate(()=>[document.documentElement,...document.querySelectorAll(
    ".apps-host[open],.ap-panel,.ap-scroll,.ap-content,.ap-bar,.ap-panel button")]
    .filter(el=>el.clientWidth&&el.scrollWidth>el.clientWidth+1).map(el=>el.className)),[]);
  const visible=await p.locator(".ap-manage,.ap-bar button").evaluateAll(rows=>rows.every(b=>{
    const r=b.getBoundingClientRect();
    return r.width>=44&&r.height>=44&&r.top>=0&&r.bottom<=innerHeight+1&&
      b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  }));
  assert.ok(visible);
  if(process.env.STUDIO_TEST_SHOTS)await p.screenshot({path:path.join(process.env.STUDIO_TEST_SHOTS,"manage-"+w+"-"+tag+".png")});
}

for(const [w,h] of [[320,568],[390,844],[568,320],[880,760],[1320,856]]){
  test("Manage shared apps, keep personal consent separate at "+w,async t=>{
    const {p,changes,receipts}=await mount(t,w,h);
    await button(p,"Manage").waitFor();
    await check(p,w,"directory");
    await button(p,"Manage").click();
    await select(p).waitFor();
    await check(p,w,"list");
    await select(p).click();
    await p.getByText("3 accounts affected").waitFor();
    assert.equal(changes().length,0);
    await check(p,w,"preview");
    await button(p,"Install for workspace").click();
    await button(p,"Open app").waitFor();
    await check(p,w,"saved");
    await button(p,"Open app").click();
    await button(p,"Enable app").waitFor();
    await p.keyboard.press("Escape");
    await select(p).click();
    await button(p,"Remove from workspace").click();
    await p.getByText("Removal confirmed.").waitFor();
    assert.equal(await button(p,"Open app").count(),0);
    assert.deepEqual(changes().map(r=>r.installed),[true,false]);
    assert.equal(receipts.size,2);
    await p.keyboard.press("Escape");
    await button(p,"Manage").waitFor();
    assert.equal(await select(p).count(),0);
  });
}

test("No Manage for an unconfigured owner or a participant even if flagged",async t=>{
  for(const options of [{manage:false},{guest:true}]){
    const {p,calls}=await mount(t,390,844,options);
    await p.locator(".ap-search select[data-find=true]").waitFor();
    assert.equal(await button(p,"Manage").count(),0);
    assert.ok(calls.every(c=>c.action==="catalog"));
  }
});

test("Recover a lost install by exact request ID after removal elsewhere",async t=>{
  const fx=await mount(t);
  const {p,item,changes,receipts}=fx;
  await review(p);
  const failed=p.waitForEvent("requestfailed");
  fx.hook=async(data,route,apply)=>{
    if(data.action!=="install_change")return;
    fx.hook=null;apply(data);
    await route.abort();return true;
  };
  await button(p,"Install for workspace").click();
  await failed;
  await button(p,"Retry same install").waitFor();
  item.installed=false;
  await button(p,"Close Apps").click();
  await p.locator(".apps-directory").click();
  await review(p);
  assert.equal(changes().length,1);
  await button(p,"Retry same install").click();
  await p.getByText(/installation has since changed/).waitFor();
  assert.equal(item.installed,false);
  assert.equal(receipts.size,1);
  assert.deepEqual(changes()[1],changes()[0]);
  assert.equal(await button(p,"Open app").count(),0);
});

test("Stale preview and stale change both require review without reversing the requested action",async t=>{
  for(const fail of ["install_preview","install_change"]){
    const fx=await mount(t);
    const {p,item,changes}=fx;
    fx.hook=async(data,route)=>{
      if(data.action!==fail)return;
      fx.hook=null;item.installed=true;
      await route.fulfill({status:409,json:{error:"Refresh."}});return true;
    };
    await review(p);
    if(fail==="install_change")await button(p,"Install for workspace").click();
    await button(p,"Review shared apps").click();
    await select(p).click();
    await button(p,"Remove from workspace").waitFor();
    assert.equal(changes().length,fail==="install_preview"?0:1);
    assert.ok(changes().every(d=>d.installed));
    assert.equal(item.installed,true);
  }
});

test("Confirm sign-in offers a first-party link and retries only the same request",async t=>{
  const fx=await mount(t,320,568);
  fx.privateOff=true;
  fx.hook=async(data,route)=>{
    if(data.action!=="install_change")return;
    fx.hook=null;
    await route.fulfill({status:428,json:{error:"Confirm your sign-in."}});return true;
  };
  const {p,changes}=fx;
  await review(p);
  await button(p,"Install for workspace").click();
  assert.equal(await p.getByRole("link",{name:"Confirm with Google"}).getAttribute("href"),"/signin.html?confirm=1");
  await check(p,320,"confirm");
  await button(p,"Retry same install").click();
  await p.getByText("Install confirmed.").waitFor();
  assert.equal(await button(p,"Open app").count(),0);
  assert.equal(changes().length,2);
  assert.deepEqual(changes()[0],changes()[1]);
});

test("Slow change survives Back without a second submit, unexpected catalog removal hides Manage",async t=>{
  const fx=await mount(t,390);
  const {p,changes}=fx;
  let release;
  const gate=new Promise(resolve=>release=resolve);
  fx.hook=async data=>{if(data.action==="install_change")await gate;};
  await review(p);
  await button(p,"Install for workspace").dblclick();
  await p.keyboard.press("Escape");
  await select(p).click();
  assert.equal(await button(p,"Saving…").isDisabled(),true);
  assert.equal(changes().length,1);
  fx.manage=false;release();
  await p.getByText("Install confirmed.").waitFor();
  await p.keyboard.press("Escape");
  await select(p).waitFor();
  assert.equal(await button(p,"Manage").count(),0);
  assert.equal(changes().length,1);
});

test("Preview delay cannot overwrite Back or change the active search and keyboard focus",async t=>{
  const fx=await mount(t,390);
  const {p,changes}=fx;
  const search=p.getByLabel("Find in Studio",{exact:true});
  await search.fill("Release");await search.press("Enter");
  let release,entered;
  const ready=new Promise(resolve=>entered=resolve);
  const gate=new Promise(resolve=>release=resolve);
  fx.hook=async data=>{if(data.action==="install_preview"){entered();await gate;}};
  await review(p);
  await ready;
  await p.keyboard.press("Escape");
  await select(p).waitFor();
  const delivered=p.waitForResponse(r=>r.request().postDataJSON()?.action==="install_preview");
  release();await delivered;
  assert.equal(await button(p,"Install for workspace").count(),0);
  assert.equal(await select(p).evaluate(el=>el===document.activeElement),true);
  await p.keyboard.press("Escape");
  await button(p,"Manage").waitFor();
  assert.equal(await search.inputValue(),"Release");
  assert.equal(changes().length,0);
});

test("Owner session expiry retires the control and private preview",async t=>{
  const fx=await mount(t,320,568);
  const {p,changes}=fx;
  await p.route(origin+"/signin.html",r=>r.fulfill({contentType:"text/html",body:"Signed out"}));
  fx.hook=async(data,route)=>{
    if(data.action!=="install_change")return;
    await route.fulfill({status:401,json:{error:"Sign in."}});return true;
  };
  await review(p);
  await button(p,"Install for workspace").click();
  await p.getByText("Signed out").waitFor();
  assert.equal(await p.locator(".apps-host,.apps-directory,.ap-manage").count(),0);
  assert.equal(changes().length,1);
  assert.equal(fx.receipts.size,0);
});

test("A returned preview for another app is never actionable",async t=>{
  const fx=await mount(t,320,568);
  fx.hook=async(data,route,apply)=>{
    if(data.action!=="install_preview")return;
    const result=apply(data);
    await route.fulfill({json:{...result,item:{...result.item,id:"calendar"}}});return true;
  };
  await review(fx.p);
  await button(fx.p,"Review shared apps").waitFor();
  assert.equal(await button(fx.p,"Install for workspace").count(),0);
  assert.equal(fx.changes().length,0);
});

for(const width of [390,1280]){
  test("A refreshed install or removal never swaps the reviewed audience at "+width,async t=>{
    const fx=await mount(t,width,844,{clock:true});
    const {p,changes}=fx;
    await button(p,"Manage").click();
    for(const [i,label] of ["Install for workspace","Remove from workspace"].entries()){
      await select(p).click();
      const confirm=button(p,label);
      await confirm.focus();
      // An unrelated refresh can retain focus on the same decision.
      fx.revision=2+i*2;
      const prior=p.waitForResponse(r=>r.request().postDataJSON()?.action==="install_preview");
      await p.clock.fastForward(6000);await prior;
      await confirm.waitFor();
      await p.waitForFunction(()=>document.activeElement?.dataset.returnKey==="confirm-install");

      // Replace an eligible account without changing the displayed total.
      fx.preview="new-audience-"+i;
      fx.revision++;
      await p.clock.fastForward(6000);
      const reviewAgain=button(p,"Review shared apps");
      await reviewAgain.waitFor();
      assert.equal(await confirm.count(),0);
      await p.keyboard.press("Enter");
      assert.equal(changes().length,i);
      await reviewAgain.click();
      await select(p).click();
      await confirm.click();
      await p.getByText(i?"Removal confirmed.":"Install confirmed.").waitFor();
      assert.equal(changes().length,i+1);
      assert.equal(changes()[i].preview,fx.preview);
    }
  });
}


// A delayed definitive refusal from an expired owner confirmation must
// not require signing in again when the mounted workspace already accepted
// a newer deadline. The operation route is intercepted and never applied.
for(const width of [320,1180])for(const installed of [false,true])for(const renewed of [true,false])
test("Manage · delayed prior confirmation refusal "+width+" "+installed+" "+renewed,async t=>{
  const fx=await mount(t,width,650,{clock:true,shortConfirmation:true});
  const {p,user,item,changes,receipts}=fx,original=user.fresh_until;
  item.installed=installed;
  const deadline=await p.evaluate(()=>Date.now());
  await p.clock.pauseAt(deadline+1000);
  const started=Promise.withResolvers(),release=Promise.withResolvers();
  fx.hook=async(data,route)=>{
    if(data.action!=="install_change")return;
    started.resolve(data);await release.promise;
    await route.fulfill({status:428,json:{error:"Fictional expired owner confirmation."}});
    return true;
  };
  t.after(()=>release.resolve());
  await review(p);
  const action=button(p,installed?"Remove from workspace":"Install for workspace");
  await action.press("Enter");const request=await started.promise;
  assert.equal(request.installed,!installed);assert.equal(request.app,item.id);
  assert.ok((await p.evaluate(()=>Date.now()))<original*1000);
  await p.clock.setSystemTime(original*1000+50);
  const settle=async stamp=>{
    const previous=await p.textContent("#sync");
    const session=p.waitForResponse(async r=>r.url().endsWith("op=session")&&r.status()===200&&
      (await r.json()).fresh_until===stamp);
    await p.clock.fastForward(5100);await session;
    await p.waitForFunction(previous=>document.getElementById("sync").textContent!==previous&&
      document.getElementById("sync").textContent.startsWith("Updated "),previous);
    await p.clock.runFor(100);
  };
  await settle(original);
  if(renewed){user.fresh_until=original+300;await settle(user.fresh_until);}
  const response=p.waitForResponse(r=>r.url().endsWith("op=apps")&&r.status()===428);
  release.resolve();await response;
  const retry=button(p,installed?"Retry same removal":"Retry same install");
  await retry.waitFor();assert.ok(await retry.isEnabled());
  const panel=p.locator(".ap-panel"),link=panel.getByRole("link",{name:"Confirm with Google"});
  const observed=await panel.evaluate(e=>({copy:e.querySelector(".ap-bar").textContent,
    links:e.querySelectorAll('a[href="/signin.html?confirm=1"]').length,
    global:document.getElementById("workspace-notice").textContent,
    focused:document.activeElement.textContent}));
  console.log("MANAGE_RENEWED_REFUSAL",JSON.stringify({width,installed,renewed,observed}));
  assert.equal(item.installed,installed);assert.equal(receipts.size,0);
  assert.deepEqual(changes(),[request]);
  if(renewed){
    assert.equal(await link.count(),0);
    assert.match(observed.copy,/earlier .*not confirmed/i);
    assert.match(observed.copy,/sign-in is current/i);
    assert.doesNotMatch(observed.global,/Confirm with Google/);
  }else assert.equal(await link.getAttribute("href"),"/signin.html?confirm=1");
  assert.equal(observed.focused,await retry.textContent());
  // An explicit close and return must never replay or change the pending
  // request. The same refusal remains truthful in the reopened review.
  await button(p,"Close Apps").click();await p.locator(".apps-directory").click();await review(p);
  await retry.waitFor();assert.ok(await retry.isEnabled());
  assert.equal(await link.count(),renewed?0:1);
  assert.deepEqual(changes(),[request]);assert.equal(receipts.size,0);
});
