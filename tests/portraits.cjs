// The shipped portal with synthetic local replies. Do not start a server.
const {before,after,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
const {headers}=require("../vercel.json");
const site="https://portraits.example.invalid";
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());

async function fixture(t,{role="owner",width=390,height=740,setup=false,managed=false,selfOnly=false,synthetic="Janet Li"}={}){
  const p=await browser.newPage({viewport:{width,height},offline:true,serviceWorkers:"block",
    isMobile:width<500,hasTouch:width<500});
  const now=Math.floor(Date.now()/1000),errors=[],writes=[],reads=[],state={};
  await p.clock.install({time:new Date(now*1000)});
  p.setDefaultTimeout(3500);
  p.on("pageerror",e=>errors.push(e.message));
  p.on("console",message=>{if(message.text().includes("Content Security Policy"))errors.push(message.text());});
  t.after(async()=>{await p.close();assert.deepEqual(errors,[]);});
  const user={role,email:role+"@example.invalid",expires_at:now+3600,fresh_until:now+300,
    channels:role==="participant",conversations:true};
  const owner={id:"owner",portrait:""};
  const agent={id:"coordinator",rank:"coordinator",portrait:"p01",name:"Aster Venn",role:"Coordinator",sector:"studio",independent:true};
  if(managed){agent.portrait="";agent.appearance_managed=true;}
  const other={id:"lab",portrait:"p16",name:"River Jay",role:"Researcher",sector:"studio",manager_id:"coordinator"};
  const guest={id:"human-"+"4".repeat(32),name:synthetic,portrait:""};
  const room={id:8,title:"Design",latest:3,revision:7,updated_at:now};
  const items=[owner,agent,guest].map(({id},i)=>({member_id:id,id:i+1,created_at:now+i,body:"Note "+i}));
  const members=setup?[]:[agent,other];
  const snapshot=()=>({now,members,owner_portrait:owner.portrait,founder_pending:setup,version:1,
    usage:{calls:0,budget:1},enabled:false,projects:[],activity:[],cases:[]});
  await p.route("**/*",async route=>{
    try{
      const request=route.request(),url=new URL(request.url());
      assert.equal(url.origin,site);
      if(url.pathname!=="/api/studio"){
        assert.match(url.pathname,/^\/(?:[\w-]+\.(?:js|css|svg)|p01\.png|team\.png)?$/);
        if(selfOnly&&request.resourceType()==="image")
          return await route.fulfill({contentType:"image/svg+xml",body:'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>'});
        return await route.fulfill({path:path.join(__dirname,"../portal",url.pathname==="/"?"index.html":url.pathname),
          headers:Object.fromEntries(headers.filter(r=>new RegExp("^"+r.source+"$").test(url.pathname))
            .flatMap(r=>r.headers.map(h=>[h.key,h.value])))});
      }
      const op=url.searchParams.get("op");
      if(request.method()==="POST"){
        assert.equal(op,"portrait");
        const body=request.postDataJSON();writes.push(body);
        if(selfOnly)assert.equal(body.member_id,role==="participant"?guest.id:owner.id);
        if(state.wait)await state.wait;
        const target=(role==="participant"?[guest]:[owner,...members]).find(a=>a.id===body.member_id);
        assert.ok(target);
        if(state.failure==="conflict")target.portrait="p13";
        if(target.portrait!==body.previous)return await route.fulfill({status:409,json:{error:"Refresh first."}});
        if(state.failure!=="before")target.portrait=body.portrait;
        if(state.failure)return await route.abort();
        return await route.fulfill({json:{member_id:target.id,portrait:target.portrait}});
      }
      reads.push(op);
      if(op==="snapshot"&&state.snapshot_wait){state.snapshot_started?.();await state.snapshot_wait;}
      const data={
        session:user,snapshot:snapshot(),settings:{independent:true,version:1,founder_pending:setup,budget:0,key:null},
        messages:{member:"coordinator",items:items.slice(0,2)},conversations:{channels:[room]},
        "channel-list":{...guest,members,channels:[room],owner_portrait:owner.portrait,tasks:[]},
        "channel-read":{thread:"group:8",group:{...room,members:["coordinator"],people:[guest]},items}
      };
      assert.ok(Object.hasOwn(data,op),"Unexpected read "+op);
      await route.fulfill({json:data[op]});
    }catch(error){errors.push(error.message);await route.abort().catch(()=>{});}
  });
  await p.goto(site);
  const shot=async name=>{
    if(process.env.STUDIO_TEST_SHOTS)await p.screenshot({path:path.join(process.env.STUDIO_TEST_SHOTS,"portrait-"+name+"-"+width+".png")});
  };
  return {p,agent,other,members,guest,owner,room,state,writes,reads,shot};
}

const openProfile=async p=>{
  await p.locator("#root .avatar[data-portrait=p01]").click();
  await p.fill("#draft","Keep my notes.");
  await p.click("#profile-toggle");
  await p.click(".portrait-profile button");
};
const radio=(p,id)=>p.locator('.portrait-picker input[value="'+id+'"]');
const commit=p=>p.getByRole("button",{name:"Save portrait",exact:true});
const fits=p=>p.evaluate(()=>[document.documentElement,...document.querySelectorAll(
  ".portrait-picker,.portrait-options,.portrait-grid,#portraits,.portrait-profile,.ph-identity")].every(el=>el.scrollWidth<=el.clientWidth+1));

for(const [width,height,scale,synthetic,dir] of [[320,180,2,"Will Woods","ltr"],[320,240,2,"محمد مالك","rtl"],[568,220,3,"文 山","ltr"],[1180,760,1,"Sam Lee","ltr"]])
test("Portraits · keyboard choice stays visible when the preview resizes at "+width+"×"+height,async t=>{
  const {p,writes}=await fixture(t,{role:"participant",width,height,synthetic});
  await p.waitForSelector('.ph-main [data-message="2"] [data-portrait=p01]');
  if(width<=750)await p.click(".ph-main button.ph-mobile");
  await p.evaluate(({dir,scale})=>{
    document.documentElement.dir=dir;
    const sheet=Array.from(document.styleSheets).find(s=>s.href?.endsWith("/portraits.css"));
    sheet.insertRule("dialog.portrait-picker .portrait-preview{font-size:"+23*scale+"px!important}",sheet.cssRules.length);
  },{dir,scale});
  const opener=p.locator(".portrait-self"),dialog=p.locator(".portrait-picker");
  await opener.press("Enter");await dialog.waitFor();
  for(const [key,value] of [["ArrowUp","p16"],["ArrowUp","p15"],["ArrowDown","p16"],["ArrowDown",""]]){
    await p.keyboard.press(key);
    const state=await dialog.evaluate(async el=>{
      await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
      const radio=el.querySelector("input:checked"),target=radio.value?radio.nextElementSibling:radio;
      const r=target.getBoundingClientRect(),hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
      return {value:radio.value,preview:el.querySelector(".portrait-preview").dataset.portrait||"",
        focused:document.activeElement===radio,visible:radio.closest("label").contains(hit)};
    });
    assert.deepEqual(state,{value,preview:value,focused:true,visible:true});
  }
  await p.keyboard.press("Tab");
  assert.ok(await dialog.getByRole("button",{name:"Cancel"}).evaluate(el=>document.activeElement===el));
  await p.keyboard.press("Escape");await dialog.waitFor({state:"hidden"});
  assert.ok(await opener.evaluate(el=>document.activeElement===el));
  assert.deepEqual(writes,[]);
});

for(const width of [320,390,1320])test("Portraits · choose an agent, keep draft and refresh every face at "+width,async t=>{
  const {p,writes,shot}=await fixture(t,{width});
  await p.click("#team-people");
  await p.waitForSelector("#people .avatar[data-portrait=p16]");
  await shot("roster");
  await p.click("#team-hierarchy");
  await openProfile(p);
  assert.ok(await radio(p,"p01").evaluate(el=>el===document.activeElement));
  assert.ok(await commit(p).isDisabled());
  await p.keyboard.press("ArrowRight");
  assert.ok(await radio(p,"p02").isChecked());
  assert.ok(await fits(p));
  await shot("editor");
  await p.keyboard.press("Escape");
  assert.deepEqual(writes,[]);
  assert.ok(await p.locator(".portrait-profile button").evaluate(el=>el===document.activeElement));
  await p.click(".portrait-profile button");
  await radio(p,"p16").click();
  assert.match(await p.innerText(".portrait-note"),/Also used by River Jay/);
  await commit(p).click();
  await p.waitForSelector('.portrait-profile [data-portrait=p16]');
  await shot("profile");
  for(const selector of ["#root .avatar","#messages [data-author=coordinator]","#chat-avatar"]){
    assert.equal(await p.getAttribute(selector,"data-portrait"),"p16");
  }
  assert.equal(await p.inputValue("#draft"),"Keep my notes.");
  assert.deepEqual(writes,[{member_id:"coordinator",portrait:"p16",previous:"p01"}]);
});

for(const failure of ["before","after","conflict"])test("Portraits · "+failure+" is read back without a repeat save",async t=>{
  const {p,state,writes}=await fixture(t);
  const held=Promise.withResolvers();
  state.failure=failure;state.wait=held.promise;
  await openProfile(p);await radio(p,"p06").click();
  await commit(p).click();
  await p.locator(".portrait-note").filter({hasText:"Saving"}).waitFor();
  assert.ok(await commit(p).isDisabled());
  await p.keyboard.press("Enter");
  held.resolve();
  if(failure==="after"){
    await p.waitForSelector(".portrait-profile [data-portrait=p06]");
  }else if(failure==="before"){
    await p.locator(".portrait-note").filter({hasText:"unconfirmed"}).waitFor();
    assert.ok(await radio(p,"p06").isChecked());assert.equal(writes.length,1);
    state.failure=null;
    await commit(p).click();
    await p.waitForSelector(".portrait-profile [data-portrait=p06]");
  }else{
    await p.locator(".portrait-note").filter({hasText:"changed"}).waitFor();
    assert.ok(await commit(p).isDisabled());
    await p.keyboard.press("Escape");
    await p.waitForSelector(".portrait-profile [data-portrait=p13]");
  }
  assert.equal(writes.length,failure==="before"?2:1);
  assert.equal(await p.inputValue("#draft"),"Keep my notes.");
});

test("Portraits · owner setup is optional, then Settings restores initials",async t=>{
  const {p,writes,shot}=await fixture(t,{width:320,setup:true});
  await p.waitForSelector("#welcome .portrait-setup button");
  await shot("setup");
  await p.locator("#welcome .portrait-setup button").click();
  assert.deepEqual(writes,[]);
  await radio(p,"p05").tap();
  await commit(p).tap();
  await p.locator("#welcome .portrait-setup").waitFor({state:"hidden"});
  await p.click("#prefs");await p.click("#portraits summary");
  await p.waitForSelector("#portraits [data-portrait=p05]");
  await p.locator("#portraits button").scrollIntoViewIfNeeded();
  assert.ok(await fits(p));await shot("settings");
  await p.click("#portraits button");
  await radio(p,"").tap();await commit(p).tap();
  await p.waitForSelector("#portraits [data-portrait]",{state:"detached"});
  assert.deepEqual(writes,[{member_id:"owner",portrait:"p05",previous:""},{member_id:"owner",portrait:"",previous:"p05"}]);
});

for(const width of [320,1320])test("Portraits · guest edits only self and sees channel identities at "+width,async t=>{
  const {p,writes,guest,shot}=await fixture(t,{role:"participant",width});
  await p.waitForSelector('.ph-main [data-message="2"] [data-portrait=p01]');
  await p.fill(".ph-main textarea","My open draft");
  if(width<500)await p.click(".ph-main button.ph-mobile");
  assert.equal(await p.locator(".portrait-self .ph-face").textContent(),"JL");
  await p.click(".portrait-self");await radio(p,"p09").click();await commit(p).click();
  await p.waitForSelector(".portrait-self .ph-face[data-portrait=p09]");
  assert.ok(await p.locator(".portrait-self").evaluate(el=>el===document.activeElement));
  assert.ok(await fits(p));await shot("guest");
  if(width<500)await p.click(".ph-identity button.ph-mobile");
  await p.waitForSelector('.ph-main [data-message="3"] [data-portrait=p09]');
  assert.equal(await p.inputValue(".ph-main textarea"),"My open draft");
  assert.deepEqual(writes,[{member_id:guest.id,previous:"",portrait:"p09"}]);
  await p.click('.ph-main [data-message="2"] .ph-author');
  await p.waitForSelector(".ph-side .ph-face[data-portrait=p01]");
  assert.equal(await p.locator(".ph-side .portrait-self").count(),0);
});

test("Portraits · changing from Settings on a short phone targets the selected profile",async t=>{
  const {p,writes,shot}=await fixture(t,{width:320,height:420});
  await p.click("#prefs");await p.click("#portraits summary");
  await p.selectOption("#portraits select","lab");
  await p.click("#portraits button");
  await radio(p,"p08").tap();
  const bounds=await commit(p).boundingBox();
  assert.ok(bounds.y>=0&&bounds.y+bounds.height<=420);
  assert.ok(await fits(p));await shot("short");
  await commit(p).tap();
  await p.waitForSelector("#portraits [data-portrait=p08]");
  assert.equal(await p.inputValue("#portraits select"),"lab");
  assert.deepEqual(writes,[{member_id:"lab",portrait:"p08",previous:"p16"}]);
});

test("Portraits · a new snapshot while choosing a portrait keeps the draft and rejects a stale submission",async t=>{
  const {p,writes,agent}=await fixture(t);
  await openProfile(p);
  await radio(p,"p03").click();
  agent.portrait="p04";
  await p.clock.fastForward(5100);
  await p.waitForSelector("#chat-avatar[data-portrait=p04]",{state:"attached"});
  await commit(p).click();
  await p.locator(".portrait-note").filter({hasText:"changed"}).waitFor();
  await p.keyboard.press("Escape");
  assert.equal(await p.inputValue("#draft"),"Keep my notes.");
  assert.deepEqual(writes,[]);
});

test("Portraits · a viewer can see the assigned agent without an edit action",async t=>{
  const {p,writes}=await fixture(t,{role:"viewer"});
  await p.click("#root button");
  await p.waitForSelector(".portrait-profile [data-portrait=p01]");
  assert.ok(await p.isHidden(".portrait-profile button"));
  assert.ok(await p.isHidden("#portraits"));
  assert.deepEqual(writes,[]);
});

test("Portraits · a managed pending agent has no stock portrait editor",async t=>{
  const {p,writes}=await fixture(t,{managed:true});
  await p.click("#root button");
  await p.click("#profile-toggle");
  await p.locator(".portrait-profile").filter({hasText:"Awaiting reviewed appearance"}).waitFor();
  assert.ok(await p.isHidden(".portrait-profile button"));
  assert.deepEqual(writes,[]);
});

for(const width of [320,1180])for(const mode of ["removed","managed","same","moved","clipped","offscreen"])test("Portraits · current Settings edit identity after passive "+mode+" at "+width,async t=>{
  const {p,owner,other,members,state,writes,reads}=await fixture(t,{width,height:340});
  owner.portrait="p05";
  await p.click("#prefs");await p.click("#portraits summary");
  const select=p.locator("#portraits select"),edit=p.locator("#portraits .portrait-row button"),summary=p.locator("#portraits summary");
  await select.selectOption("lab");
  await select.focus();await p.keyboard.press("Tab");
  const bounds=el=>{const r=el.getBoundingClientRect();return {focus:el===document.activeElement,visible:el.matches(":focus-visible"),top:r.top,bottom:r.bottom,y:scrollY,
    hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};};
  await edit.evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
  const before=await edit.evaluate(bounds);
  assert.ok(before.focus&&before.visible&&before.top>=0&&before.bottom<=340&&before.hit,JSON.stringify(before));
  assert.equal(await select.inputValue(),"lab");
  let deliberate;
  if(mode==="offscreen"||mode==="clipped"){
    await edit.evaluate((el,mode)=>mode==="offscreen"?scrollTo({top:0,behavior:"instant"}):
      scrollBy({top:el.getBoundingClientRect().top-(innerHeight-6),behavior:"instant"}),mode);
    deliberate=await edit.evaluate(bounds);
    assert.ok(deliberate.focus&&(mode==="offscreen"?deliberate.top>=340:deliberate.top<340&&deliberate.bottom>340));
  }
  const priorReads=reads.length;
  if(mode==="moved"){
    const pending=Promise.withResolvers(),started=Promise.withResolvers();
    t.after(()=>pending.resolve());state.snapshot_wait=pending.promise;state.snapshot_started=started.resolve;
    const timing=p.clock.fastForward(5200);await started.promise;
    await summary.focus();members.splice(members.indexOf(other),1);
    pending.resolve();await timing;
  }else{
    if(mode==="managed"){other.appearance_managed=true;other.appearance_status="Agent-managed appearance";}
    else if(mode==="same")other.name="River J. Updated";
    else members.splice(members.indexOf(other),1);
    await p.clock.fastForward(5200);
  }
  if(mode==="managed")await edit.waitFor({state:"hidden"});
  else if(mode==="same")await p.waitForFunction(()=>document.querySelector("#portraits select option[value=lab]").textContent.includes("Updated"));
  else await p.waitForFunction(()=>document.querySelector("#portraits select").value==="owner");
  const target=mode==="same"?edit:mode==="moved"?summary:select,after=await target.evaluate(bounds);
  assert.deepEqual(writes,[]);
  assert.ok(reads.slice(priorReads).every(op=>["session","snapshot","settings"].includes(op)));
  assert.ok(after.focus&&after.visible,JSON.stringify(after));
  if(deliberate){
    assert.ok(Math.abs(after.y-deliberate.y)<=1,JSON.stringify({deliberate,after}));
    if(mode==="offscreen")assert.ok(after.top>=340);
  }
  else assert.ok(after.top>=0&&after.bottom<=340&&after.hit,JSON.stringify(after));
  assert.equal(await p.locator(".portrait-picker").count(),0);
  assert.ok(await fits(p));
});


for(const width of [320,1180])for(const role of ["owner","participant"])for(const mode of ["success","before","after","conflict","newer"])test("Portraits · held self save retains modal status and current action "+role+" "+mode+" at "+width,async t=>{
  const {p,state,writes,reads,owner,guest}=await fixture(t,{role,width,height:mode==="newer"&&width===1180?300:340,selfOnly:true});
  const held=Promise.withResolvers(),checking=Promise.withResolvers(),readStarted=Promise.withResolvers();
  t.after(()=>{held.resolve();checking.resolve();});
  if(role==="owner"){
    await p.click("#prefs");await p.click("#portraits summary");
  }else{
    await p.waitForSelector('.ph-main [data-message="2"]');
    await p.fill(".ph-main textarea","My open draft");
    if(width<500)await p.click(".ph-main button.ph-mobile");
  }
  const launcher=role==="owner"?p.locator("#portraits button"):p.locator(".portrait-self");
  await launcher.click();
  if(["after","conflict","newer"].includes(mode))await p.evaluate(()=>{
    const elements=[...document.querySelectorAll(".portrait-picker h2,.portrait-picker small,.portrait-picker button,.portrait-picker label")];
    const sizes=elements.map(el=>parseFloat(getComputedStyle(el).fontSize));
    elements.forEach((el,i)=>el.style.fontSize=(sizes[i]*2)+"px");
  });
  const modal=p.locator(".portrait-picker"),note=modal.locator(".portrait-note"),cancel=modal.getByRole("button",{name:"Cancel",exact:true});
  assert.ok(await radio(p,"").evaluate(el=>el===document.activeElement));
  await p.keyboard.press("ArrowRight");
  assert.ok(await radio(p,"p01").isChecked());
  await p.keyboard.press("Tab");await p.keyboard.press("Tab");
  assert.ok(await commit(p).evaluate(el=>el===document.activeElement));
  const priorReads=reads.length;
  state.failure=mode==="success"?null:mode==="newer"?"before":mode;state.wait=held.promise;
  if(width===320&&mode==="success")await commit(p).tap();else await p.keyboard.press("Enter");
  await note.filter({hasText:"Saving"}).waitFor();
  const active=()=>p.evaluate(()=>document.activeElement===document.querySelector(".portrait-note"));
  const statusBounds=()=>note.evaluate(el=>{const r=el.getBoundingClientRect(),d=el.closest("dialog").getBoundingClientRect();return {top:r.top,bottom:r.bottom,clipTop:Math.max(0,d.top),clipBottom:Math.min(innerHeight,d.bottom)};});
  const pending=await statusBounds();
  assert.ok(await active(),"The current modal status owns disabled Save focus");
  assert.ok(pending.top>=pending.clipTop&&pending.bottom<=pending.clipBottom,JSON.stringify(pending));
  assert.equal(await note.getAttribute("tabindex"),"0");
  assert.ok(await commit(p).isDisabled()&&await cancel.isDisabled());
  assert.ok(await modal.locator(".portrait-options").evaluate(el=>el.inert));
  await p.keyboard.press("Escape");await p.keyboard.press("Enter");assert.ok(await modal.isVisible());
  const tabTrace=[];
  for(let i=0;i<6;i++){
    await p.keyboard.press("Tab");
    tabTrace.push(await p.evaluate(()=>[document.activeElement.tagName,document.activeElement.className]));
    if(await active())break;
  }
  assert.ok(await active(),JSON.stringify(tabTrace));
  if(mode==="newer"){
    // At enlarged text the native scrollable dialog is also a Tab stop.
    // A reader who moves there while waiting owns that later focus.
    for(let i=0;i<4&&!await modal.evaluate(el=>el===document.activeElement);i++)await p.keyboard.press("Tab");
    assert.ok(await modal.evaluate(el=>el===document.activeElement&&el.scrollHeight>el.clientHeight));
    await p.keyboard.press("Home");
    await p.waitForFunction(()=>document.querySelector(".portrait-picker").scrollTop===0);
  }
  assert.deepEqual(writes,[{member_id:role==="owner"?owner.id:guest.id,portrait:"p01",previous:""}]);
  if(mode!=="success"&&role==="owner"){
    state.snapshot_wait=checking.promise;state.snapshot_started=readStarted.resolve;
  }
  held.resolve();
  if(mode!=="success"&&role==="owner"){
    await note.filter({hasText:"Checking saved portrait"}).waitFor();await readStarted.promise;
    assert.ok(mode==="newer"?await modal.evaluate(el=>el===document.activeElement):await active());assert.ok(await commit(p).isDisabled()&&await cancel.isDisabled());
    checking.resolve();
  }
  if(mode==="success"||mode==="after"){
    await modal.waitFor({state:"detached"});
    assert.ok(await launcher.evaluate(el=>el===document.activeElement));
    assert.equal(await (role==="owner"?p.locator("#portraits [data-portrait]"):p.locator(".portrait-self [data-portrait]")).getAttribute("data-portrait"),"p01");
  }else{
    await note.filter({hasText:["before","newer"].includes(mode)?"unconfirmed":"changed"}).waitFor();
    assert.equal(await note.getAttribute("tabindex"),null);
    if(mode==="newer")assert.ok(await modal.evaluate(el=>el===document.activeElement&&el.scrollTop===0));
    else assert.ok(await (mode==="before"?commit(p):modal.getByRole("button",{name:"Close",exact:true})).evaluate(el=>el===document.activeElement));
    assert.ok(await radio(p,"p01").isChecked());
    assert.equal(await commit(p).isDisabled(),mode==="conflict");
    await p.keyboard.press("Escape");await modal.waitFor({state:"detached"});
    assert.ok(await launcher.evaluate(el=>el===document.activeElement));
  }
  if(role==="participant")assert.equal(await p.inputValue(".ph-main textarea"),"My open draft");
  assert.equal(writes.length,1);
  assert.ok(reads.slice(priorReads).every(op=>role==="owner"?["session","snapshot","settings"].includes(op):["channel-list","channel-read","session"].includes(op)));
});

// Short native modal with real keyboard and wheel input. The owner and
// participant use the same self-only picker and its exact synthetic receipt.
async function heldSelfReader(t,width,role,{mode="before",height=300,scale=2}={}){
  const f=await fixture(t,{role,width,height,selfOnly:true}),{p,state}=f;
  if(role==="owner"){await p.click("#prefs");await p.click("#portraits summary");}
  else{
    await p.waitForSelector('.ph-main [data-message="2"]');
    await p.fill(".ph-main textarea","My open draft");
    if(width<500)await p.click(".ph-main button.ph-mobile");
  }
  await (role==="owner"?p.locator("#portraits button"):p.locator(".portrait-self")).click();
  await p.evaluate(scale=>{
    const elements=[...document.querySelectorAll(".portrait-picker h2,.portrait-picker small,.portrait-picker button,.portrait-picker label")];
    const sizes=elements.map(el=>parseFloat(getComputedStyle(el).fontSize));
    elements.forEach((el,i)=>el.style.fontSize=(sizes[i]*scale)+"px");
  },scale);
  const modal=p.locator(".portrait-picker"),note=modal.locator(".portrait-note"),held=Promise.withResolvers();
  t.after(()=>held.resolve());
  await p.keyboard.press("ArrowRight");assert.ok(await radio(p,"p01").isChecked());
  await p.keyboard.press("Tab");await p.keyboard.press("Tab");
  assert.ok(await commit(p).evaluate(el=>el===document.activeElement));
  state.failure=mode;state.wait=held.promise;
  return {...f,modal,note,held};
}

const selfReader=async p=>p.evaluate(()=>{
  const dialog=document.querySelector(".portrait-picker"),rect=dialog.getBoundingClientRect();
  const top=Math.max(0,rect.top),bottom=Math.min(innerHeight,rect.bottom);
  const bounds=el=>{const r=el.getBoundingClientRect();return {top:r.top,bottom:r.bottom,visible:r.top>=top-.5&&r.bottom<=bottom+.5};};
  return {tag:document.activeElement.tagName,focused:document.hasFocus(),scroll:dialog.scrollTop,
    clip:{top,bottom},note:bounds(dialog.querySelector(".portrait-note")),save:bounds(dialog.querySelector(".primary"))};
});

// Wheel the visible dialog itself, not the inner option scroller. After
// resizing, native hit testing may move the footer or clip the old point.
async function wheelSelfEndpoint(p,modal,direction){
  const atEnd=()=>modal.evaluate((el,sign)=>sign<0?el.scrollTop===0:el.scrollHeight-el.clientHeight-el.scrollTop<2,direction);
  for(let attempt=0;attempt<3&&(attempt===0||!await atEnd());attempt++){
    const point=await modal.evaluate(el=>{
      const r=el.getBoundingClientRect(),left=Math.max(0,r.left),right=Math.min(innerWidth,r.right),
        top=Math.max(0,r.top),bottom=Math.min(innerHeight,r.bottom);
      for(const x of [left+5,right-5,(left+right)/2])
        for(const y of [bottom-5,top+5,(top+bottom)/2]){
          const hit=document.elementFromPoint(x,y);
          if(hit&&el.contains(hit)&&!hit.closest(".portrait-options"))return {x,y};
        }
      return null;
    });
    assert.ok(point,"A visible wheel target on the modal itself");
    await p.mouse.move(point.x,point.y);await p.mouse.wheel(0,direction*3000);
    try{await p.waitForFunction(sign=>{const d=document.querySelector(".portrait-picker");
      return sign<0?d.scrollTop===0:d.scrollHeight-d.clientHeight-d.scrollTop<2;},direction,{timeout:750});}
    catch(error){if(error.name!=="TimeoutError")throw error;}
  }
  assert.ok(await atEnd(),"Native wheel reached the modal endpoint");
}

for(const width of [320,1180])for(const role of ["owner","participant"])for(const mode of ["before","conflict"])test("Portraits · self save respects native focus leaving the document "+role+" "+mode+" "+width,async t=>{
  const {p,modal,note,held,writes}=await heldSelfReader(t,width,role,{mode});
  await p.keyboard.press("Enter");await note.filter({hasText:"Saving"}).waitFor();
  // A genuinely scrollable native dialog offers a separate tab stop.
  for(let i=0;i<6&&!await modal.evaluate(el=>document.activeElement===el);i++)await p.keyboard.press("Tab");
  assert.ok(await modal.evaluate(el=>document.activeElement===el&&el.scrollHeight>el.clientHeight));
  await p.keyboard.press("Home");await p.waitForFunction(()=>document.querySelector(".portrait-picker").scrollTop===0);
  // Some native traversals revisit the current status before leaving the
  // document. Walk real focus until the browser itself owns it, keeping
  // the deliberate reading position rather than assuming one tab step.
  let away=await selfReader(p);
  for(let i=0;i<6&&away.focused;i++){
    await p.keyboard.press("Shift+Tab");away=await selfReader(p);
    if(away.focused){
      assert.ok(await modal.evaluate(el=>el===document.activeElement||el.querySelector(".portrait-note")===document.activeElement));
      if(away.scroll!==0){await wheelSelfEndpoint(p,modal,-1);away=await selfReader(p);}
    }
  }
  assert.equal(away.tag,"BODY");assert.equal(away.focused,false);assert.equal(away.scroll,0);
  held.resolve();await note.filter({hasText:mode==="before"?"unconfirmed":"changed"}).waitFor();
  const after=await selfReader(p);
  assert.deepEqual([after.tag,after.focused,after.scroll],["BODY",false,0],JSON.stringify({away,after}));
  assert.equal(writes.length,1);
  if(role==="participant")assert.equal(await p.inputValue(".ph-main textarea"),"My open draft");
});

for(const width of [320,1180])for(const role of ["owner","participant"])test("Portraits · self save hands off visible focus to a visible status "+role+" "+width,async t=>{
  const {p,modal,note,held,writes,state}=await heldSelfReader(t,width,role,{height:width===320?300:230,scale:width===320?2:3});
  if(width===320)await p.setViewportSize({width,height:180});
  await wheelSelfEndpoint(p,modal,1);
  const before=await selfReader(p);assert.ok(before.save.visible&&!before.note.visible,JSON.stringify(before));
  assert.equal(before.tag,"BUTTON");
  await p.keyboard.press("Enter");await note.filter({hasText:"Saving"}).waitFor();
  const pending=await selfReader(p);
  assert.ok(await note.evaluate(el=>el===document.activeElement));
  assert.ok(pending.note.visible,JSON.stringify({before,pending}));
  const checking=Promise.withResolvers(),readStarted=Promise.withResolvers();
  t.after(()=>checking.resolve());
  if(role==="owner"){state.snapshot_wait=checking.promise;state.snapshot_started=readStarted.resolve;}
  held.resolve();
  if(role==="owner"){
    await note.filter({hasText:"Checking saved portrait"}).waitFor();await readStarted.promise;
    const readback=await selfReader(p);
    assert.ok(await note.evaluate(el=>el===document.activeElement));
    assert.ok(readback.note.visible,JSON.stringify({pending,readback}));
    checking.resolve();
  }
  await note.filter({hasText:"unconfirmed"}).waitFor();
  assert.equal(writes.length,1);
});

for(const width of [320,1180])for(const role of ["owner","participant"])test("Portraits · self save preserves a reader wheel move while status stays focused "+role+" "+width,async t=>{
  const {p,modal,note,held,writes}=await heldSelfReader(t,width,role);
  await p.keyboard.press("Enter");await note.filter({hasText:"Saving"}).waitFor();
  const pending=await selfReader(p);assert.ok(pending.note.visible&&pending.scroll>0,JSON.stringify(pending));
  await wheelSelfEndpoint(p,modal,-1);
  assert.ok(await note.evaluate(el=>el===document.activeElement));
  held.resolve();await note.filter({hasText:"unconfirmed"}).waitFor();
  const after=await selfReader(p);
  assert.ok(await commit(p).evaluate(el=>el===document.activeElement));
  assert.equal(after.scroll,0,JSON.stringify({pending,after}));
  assert.equal(writes.length,1);
});
