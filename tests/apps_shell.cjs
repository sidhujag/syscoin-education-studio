// Run the shipped owner and participant portal against an intercepted session.
// No network, providers, models or real messages.
const {after,before,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
const {portalHeaders}=require("./support/portal_headers.cjs");
const origin="https://apps.example.invalid";
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());

const button=(page,name)=>page.getByRole("button",{name,exact:true});
const {nextAction,resizeViewport,scrollUp,pressEditingArrow}=require("./support/draft_reader.cjs");
async function chooseMessageAction(row,name){
  await row.locator(".message-more").click();
  await row.getByRole("menuitem",{name,exact:true}).click();
}
async function startParticipantThread(p,id,keyboard=false){
  const row=p.locator('.ph-main [data-message="'+id+'"]');
  const more=button(row,"More actions for message "+id);
  const reply=row.getByRole("menuitem",{name:"Reply to Sam · Message #"+id,exact:true});
  if(keyboard){
    await more.press("Enter");await p.keyboard.press("ArrowDown");
    assert.ok(await reply.evaluate(el=>el===document.activeElement));
    await p.keyboard.press("Enter");
  }else if(await p.evaluate(()=>navigator.maxTouchPoints)){
    await more.tap();await reply.tap();
  }else{
    await more.click();await reply.click();
  }
}
const shot=async(p,name)=>{
  if(process.env.STUDIO_TEST_SHOTS)
    await p.screenshot({path:path.join(process.env.STUDIO_TEST_SHOTS,name+".png")});
};
async function mount(t,{role="owner",width=1320,height=846,apps=true,previews=true,paged=false,styleGate,summary,builtinsOnly=false,team=false,channelTitles=["Infrastructure"],useClock=true,rasterScreenshot=false}={}){
  const p=await browser.newPage({viewport:{width,height},hasTouch:width<600,offline:true,serviceWorkers:"block"});
  p.setDefaultTimeout(3500);
  const errors=[],assets=[],requests=[],writes=[],now=Math.floor(Date.now()/1000);
  if(useClock)await p.clock.install({time:new Date(now*1000)});
  p.on("pageerror",e=>errors.push(e.message));
  p.on("console",m=>{if(m.text().includes("Content Security Policy"))errors.push(m.text());});
  t.after(async()=>{await p.close();assert.deepEqual(errors,[]);});
  const channels=channelTitles.map((title,i)=>({id:8+i,title,latest:39,revision:7,updated_at:now,app_revision:1}));
  const [channel]=channels;
  const human={id:"human-"+"7".repeat(32),name:"Janet Li"};
  const user={role,apps,email:role+"@example.invalid",expires_at:now+3600,channels:role!=="owner",conversations:true,...(team?{team_board:true}:{})};
  const members=[{id:"coordinator",rank:"coordinator",name:"Aster",role:"Coordinator",sector:"studio",independent:true},
    {id:"eng",name:"Sam",role:"Engineer",sector:"engineering",manager_id:"coordinator",independent:true}];
  const app={id:"lab",revision:"r1",name:"Build status",provider:"Test Lab",description:"Find a build and inspect checks.",
    enabled:true,pinned:false,subscribed:false,permissions:{invoke:true,present:true,subscribe:true}};
  const tool={name:"check",version:"v1",title:"Check a build",present:true,
    inputSchema:{type:"object",required:["build"],properties:{build:{type:"string",title:"Build"}}}};
  if(builtinsOnly){
    delete channel.app_revision;
    app.native=true;app.permissions.present=false;
    tool.present=false;tool.effect="read";
  }
  const destination={thread:role==="owner"?"owner:eng":"group:8",root:0};
  const card={event:39,app:app.id,name:app.name,revision:app.revision,provider:app.provider,
    tool:tool.name,destination,stamp:"s1",author:"Sam",audience:role==="owner"?"Private with Sam":"#Infrastructure · 3 people",
    mode:"live",summary:summary||"When should we release?",choices:["Monday","Thursday"],counts:[0,1],choice:null,updated:now};
  const history=Array.from({length:39},(_,i)=>({id:i+1,created_at:now-45+i,member_id:"eng",
    body:"The current release notes and discussion of the shipping checklist for run "+(i+1)}));
  history.at(-1).body="Shared an app result.";
  if(apps)history.at(-1).app_card=card;
  if(paged){
    history[7].body="Shared an app result.";
    history[7].app_card={...card,event:8,summary:"Earlier vote"};
  }
  const receipts=new Map(),state={people:[human]};
  async function application(body){
    requests.push(body);
    if(state.hook){const result=await state.hook(body);if(result)return result;}
    switch(body.action){
    case "catalog":return {items:[app],pins:app.pinned?[app]:[],next:null};
    case "preferences":
      if("pinned" in body)app.pinned=body.pinned;
      return {item:app};
    case "tools":return {items:[tool],next:null};
    case "describe":return {item:tool};
    case "call":{
      const item={request_id:body.request_id,state:"succeeded",summary:"Build "+body.arguments.build+" passed.",
        present:true,app:body.app,revision:body.revision,tool:body.tool,version:body.version,data:{days:7},updated:now};
      receipts.set(body.request_id,item);return {item};
    }
    case "receipt":return {item:receipts.get(body.request_id)};
    case "preview":return {title:receipts.get(body.source).summary,choices:[],stamp:"fresh",audience:"Visible to Sam"};
    case "shared":return {items:history.filter(m=>m.app_card&&(!body.events||body.events.includes(m.id))).map(m=>m.app_card),next:null};
    case "vote":card.choice=body.choice;card.counts=[1,1];channel.app_revision++;return {item:card};
    default:throw Error("Unexpected app action "+body.action);
    }
  }
  await p.route("**/*",async route=>{
    try{
      const req=route.request(),u=new URL(req.url());
      assert.equal(u.origin,origin);
      // WebKit routes locally created preview URLs through this handler.
      if(u.protocol==="blob:"&&req.resourceType()==="image")return route.continue();
      if(u.pathname!=="/api/studio"){
        assert.match(u.pathname,/^\/(?:[\w-]+\.(js|css|svg)|(?:p01|team)\.png)?$/);
        assets.push(u.pathname);
        if(styleGate&&u.pathname==="/apps-shell.css"){
          if(styleGate==="blocked")return await route.abort();
          await styleGate;
        }
        return await route.fulfill({path:path.join(__dirname,"../portal",u.pathname==="/"?"index.html":u.pathname),
          headers:portalHeaders(u.pathname,{engine:browser.browserType().name(),rasterScreenshot})});
      }
      const op=u.searchParams.get("op"),member=u.searchParams.get("member"),root=Number(u.searchParams.get("root"));
      assert.equal(req.headers()["x-studio-request"],"1");
      if(req.method()==="POST"&&op!=="apps")writes.push(op);
      let json;
      switch(op){
      case "session":json=user;break;
      case "snapshot":json={now,members,version:1,usage:{calls:0,budget:1},enabled:false,projects:[],activity:[],cases:[],
        app_revision:channel.app_revision};break;
      case "conversations":json={channels};break;
      case "team-board":assert.ok(team);json={now,day_start:+u.searchParams.get("start"),day_end:+u.searchParams.get("end"),names:{},decisions:{items:[],count:0,before:""},lanes:["ready","working","attention","review","done"].map(id=>({id,items:[],count:0,before:""}))};break;
      case "messages":json={member,items:history,media_previews:previews};break;
      case "channel-list":json={...human,channels,members,tasks:[]};break;
      case "channel-read":case "conversation":
        json={thread:"group:8",group:{...channel,members:["eng"],people:state.people},names:{[human.id]:human.name},
          ...(root?{root:history.find(m=>m.id===root),items:[]}:!paged?{items:history}:
            u.searchParams.has("before")?{items:history.slice(0,15)}:{items:history.slice(15),before:16})};
        break;
      case "apps":
        assert.equal(req.method(),"POST");assert.equal(req.headers().origin,origin);
        assert.equal(req.headers()["content-type"],"application/json");
        assert.equal(u.search,"?op=apps");
        json=await application(req.postDataJSON());break;
      default:throw Error("Unexpected portal request "+op);
      }
      await route.fulfill({json});
    }catch(e){errors.push(e.message);await route.abort().catch(()=>{});}
  });
  await p.goto(origin+(role==="viewer"?"/#channels":"/"),{waitUntil:"domcontentloaded"});
  await p.locator(role==="owner"?"#workspace":".ph-feed").waitFor();
  if(apps&&!styleGate)await p.locator(".apps-nav").waitFor({state:"attached"});
  const dm=async()=>{
    await p.locator('#branches [data-member="eng"]').click();
    await p.locator("#messages [data-message='39']").waitFor();
  };
  const pick=async(selector="#send")=>{
    await p.locator(selector+" .apps-add").click();
    await p.locator(".apps-result").first().click();
    await p.locator(".ap-form").waitFor();
  };
  const run=async()=>{
    await p.locator(".ap-form input").first().fill("735");
    await button(p,"Run privately").click();await p.getByText("Only you in Studio",{exact:true}).waitFor();
  };
  return {p,dm,pick,run,requests,writes,assets,app,card,state,channel,user,history,human,tool};
}
function fits(p){
  return p.evaluate(()=>[document.documentElement,...document.querySelectorAll(
    ".apps-host[open],.ap-panel,.ap-scroll,.ph-space,.ph-feed,#messages,#chat-body,.apps-chooser[open]")].
    filter(n=>n.clientWidth).map(n=>n.scrollWidth-n.clientWidth).every(n=>n<=1));
}

test("No Apps setting leaves chat, media and network alone",async t=>{
  const {p,dm,requests,assets}=await mount(t,{apps:false});
  await dm();assert.ok(await p.isVisible("#attach"));
  assert.equal(await p.locator(".apps-nav,.apps-add,.apps-host").count(),0);
  assert.equal(assets.some(path=>path.includes("apps")),false);assert.deepEqual(requests,[]);
});

async function choosePhoto(p,apps,bad=false){
  const launch=apps?"#send .apps-add":"#attach";
  const picker=p.waitForEvent("filechooser");
  await p.locator(launch).press("Enter");
  if(apps)await p.locator(".apps-file").press("Enter");
  const png=await p.evaluate(()=>document.createElement("canvas").toDataURL().split(",")[1]);
  await (await picker).setFiles({name:"sample.png",mimeType:"image/png",
    buffer:bad?Buffer.from("broken image"):Buffer.from(png,"base64")});
  await p.waitForSelector(bad?"#remove-failed":"#attachments img[src]");
}
for(const apps of [false,true])for(const kind of ["rotate","remove","failure","partial"])
test("Attachment keyboard · "+kind+" with Apps "+(apps?"on":"off"),async t=>{
  const {p,dm,writes}=await mount(t,{apps,width:320,height:180});await dm();
  const launch=apps?"#send .apps-add":"#attach";
  const draft="Send after review";await p.fill("#draft",draft);
  await choosePhoto(p,apps,kind==="failure");
  if(kind==="rotate"){
    await p.locator("#preview-access").press("Enter");await p.waitForSelector("#preview-details");
    await p.setViewportSize({width:390,height:670});await p.waitForSelector("#preview-scope");
    await p.keyboard.press("Escape");await p.locator("#preview-details").waitFor({state:"hidden"});
  }else{
    if(kind==="partial"){
      await choosePhoto(p,apps);
      await p.locator("#attachments img[src]").nth(1).waitFor();
    }
    await p.locator(kind==="failure"?"#remove-failed":".thumb .remove").first().focus();
    await p.keyboard.down("Enter");
    await p.waitForFunction(n=>document.querySelectorAll(".thumb").length===n&&document.querySelector("#failed-file").hidden,kind==="partial"?1:0);
  }
  await p.waitForSelector(launch+":focus");
  if(kind!=="rotate"){
    await p.keyboard.down("Enter");await p.keyboard.up("Enter");
    assert.equal(await p.isVisible(".apps-chooser"),false);
  }
  await nextAction(p);await p.waitForSelector("#draft:focus");
  assert.equal(await p.inputValue("#draft"),draft);assert.deepEqual(writes,[]);
});
for(const prior of ["attach","draft"])
test("Attachment keyboard · slow Apps load while focused on "+prior,async t=>{
  const ready=Promise.withResolvers();t.after(()=>ready.resolve());
  const {p,writes}=await mount(t,{width:320,height:480,styleGate:ready.promise});
  await p.locator('#branches [data-member="eng"]').click();
  await p.waitForSelector("#attach");await p.fill("#draft","Keep the caption");await p.focus("#"+prior);
  assert.equal(await p.evaluate(()=>document.activeElement.id),prior);
  ready.resolve();await p.waitForSelector("#send .apps-add");
  await p.waitForSelector(prior==="attach"?"#send .apps-add:focus":"#draft:focus");
  assert.equal(await p.inputValue("#draft"),"Keep the caption");assert.deepEqual(writes,[]);
});

for(const width of [320,568])for(const target of ["launcher","menu","draft"])
test("Attachment keyboard · failure after moving to "+target+" at "+width,async t=>{
  const {p,dm,writes}=await mount(t,{width,height:240});await dm();
  const launch=p.locator("#send .apps-add"),menu=p.locator(".apps-chooser");
  await p.fill("#draft","Keep the caption");
  // Transfer focus after staging, before the browser reports the decode failure.
  await p.locator("#files").evaluate((input,target)=>{
    input.addEventListener("change",()=>{
      if(target==="draft")return;
      const plus=input.form.querySelector(".apps-add");
      plus.focus();
      if(target==="menu")plus.click();
    },{once:true});
  },target);
  await p.setInputFiles("#files",{name:"late.png",mimeType:"image/png",buffer:Buffer.from("invalid")});
  await p.waitForSelector("#remove-failed");
  if(width===568){
    assert.ok(await launch.isVisible());
    await p.setViewportSize({width:320,height:240});
  }
  await launch.waitFor({state:"hidden"});
  if(target==="menu"){
    assert.ok(await menu.isVisible());await p.keyboard.press("Escape");
    await menu.waitFor({state:"hidden"});
  }
  await p.waitForSelector(target==="draft"?"#draft:focus":"#remove-failed:focus");
  assert.ok(await p.locator("#draft").evaluate(el=>el.clientWidth>=44),"Room for a caption");
  await p.locator("#remove-failed").press("Enter");await p.waitForSelector("#send .apps-add:focus");
  assert.equal(await p.inputValue("#draft"),"Keep the caption");assert.deepEqual(writes,[]);
});

async function enlargeComposerText(p,scale=2,scope="#detail"){
  await p.locator(scope+","+scope+" *").evaluateAll((els,scale)=>{
    const sizes=els.map(el=>parseFloat(getComputedStyle(el).fontSize));
    els.forEach((el,i)=>{el.style.fontSize=scale*sizes[i]+"px";el.style.fontFamily="monospace";});
  },scale);
}
async function touchTarget(p,selector){
  return p.locator(selector).evaluate(async el=>{
    await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
    const b=el.getBoundingClientRect(),x=b.x+b.width/2,y=b.y+b.height/2;
    const touch=(x,y)=>el.contains(document.elementFromPoint(x,y));
    return b.width>=44&&b.height>=44&&Array.from({length:44},(_,i)=>i-21.5).every(d=>touch(x,y+d)&&touch(x+d,y));
  });
}

test("Shared card · returning after rotation keeps a visible launcher in reach",async t=>{
  const {p,dm,requests,writes}=await mount(t,{width:390,height:410});await dm();
  await p.locator("#profile-toggle").press("Enter");await p.waitForSelector("#side-close");
  const open='#messages [data-message="39"] .ap-open',pane=p.locator("#messages");
  await p.setInputFiles("#files",{name:"empty.png",mimeType:"image/png",buffer:Buffer.alloc(0)});
  await p.waitForSelector(".file-rejection");
  await p.focus(open);assert.ok(await touchTarget(p,open+":focus"));
  const view=async()=>{
    await p.keyboard.press("Enter");await p.waitForSelector(".apps-host[open] .ap-card");
  };
  const close=async()=>{await p.keyboard.press("Escape");await p.waitForSelector(open+":focus");};
  await view();await p.setViewportSize({width:568,height:180});
  await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  await close();
  assert.ok(await touchTarget(p,open+":focus"));

  // A reader can scroll to an earlier post without changing focus.
  const b=await pane.boundingBox();
  await pane.evaluate(el=>{
    window.rotationWheel={trusted:false,end:false,start:el.scrollTop};
    el.addEventListener("wheel",e=>{if(e.isTrusted)rotationWheel.trusted=true;},{once:true,passive:true});
    el.addEventListener("scrollend",e=>{
      if(e.isTrusted&&e.target===el&&rotationWheel.trusted&&el.scrollTop!==rotationWheel.start)rotationWheel.end=true;
    },{passive:true});
  });
  await p.mouse.move(b.x+b.width/2,b.y+b.height/2);await p.mouse.wheel(0,-320);
  await p.waitForFunction(()=>rotationWheel.trusted&&rotationWheel.end);
  await p.waitForFunction(sel=>document.querySelector(sel).getBoundingClientRect().top>innerHeight,open);
  const top=await pane.evaluate(el=>el.scrollTop);
  await view();await close();
  assert.equal(await pane.evaluate(el=>el.scrollTop),top);
  assert.deepEqual(requests.filter(r=>r.action==="shared").map(r=>r.events),[[39],[39]]);
  assert.deepEqual(writes,[]);
});

for(const scale of [1,3])
test("Attachment keyboard · backward from Attach shows the focused action at "+scale+"×",async t=>{
  const {p,dm,writes,requests}=await mount(t,{width:320,height:610});await dm();
  await p.locator("#profile-toggle").press("Enter");await p.waitForSelector("#side-close");
  const draft=p.locator("#draft");await draft.fill("Road 26");await choosePhoto(p,true,true);
  if(scale>1)await enlargeComposerText(p,scale,"#send");
  await p.setInputFiles("#files",{name:"notes.md",mimeType:"text/plain",buffer:Buffer.from("note")});
  await p.waitForSelector(".file-rejection");await draft.focus();
  await draft.evaluate(el=>el.setSelectionRange(5,7,"backward"));
  await p.setViewportSize({width:320,height:240});await p.tap("#emoji");await p.waitForSelector("#emoji-tray");
  await p.setViewportSize({width:320,height:180});
  assert.ok(await touchTarget(p,"#remove-failed"));
  const r=await p.locator("#remove-failed").boundingBox();
  await p.touchscreen.tap(r.x+r.width/2,r.y+r.height/2);
  await p.waitForSelector("#send .apps-add:focus");

  await nextAction(p,true);
  const open="#messages .ap-open:focus-visible";
  assert.ok(await touchTarget(p,open));
  assert.equal(requests.some(r=>r.action==="shared"),false);
  if(scale===1)await p.keyboard.press("Enter");
  else{
    const b=await p.locator(open).boundingBox();
    await p.touchscreen.tap(b.x+b.width/2,b.y+b.height/2);
  }
  await p.waitForSelector(".apps-host[open]");await p.keyboard.press("Escape");
  assert.ok(await touchTarget(p,open));
  await nextAction(p);assert.ok(await touchTarget(p,"#send .apps-add:focus"));
  await nextAction(p);assert.ok(await touchTarget(p,"#draft:focus"));
  await p.keyboard.type("5");assert.equal(await draft.inputValue(),"Road 5");
  assert.deepEqual(writes,[]);assert.equal(requests.some(r=>["vote","call"].includes(r.action)),false);

  // Traverse the Profile even on hosts where buttons are in the default Tab order.
  await p.focus("#profile-methods");await nextAction(p);
  const summary="#member-inspection > summary:focus-visible";
  assert.ok(await touchTarget(p,summary));
  await enlargeComposerText(p,1.5,"#member-inspection");
  assert.ok(await touchTarget(p,summary));
});

for(const apps of [false,true])
test("Attachment keyboard · doubled text and mixed photos with Apps "+(apps?"on":"off"),async t=>{
  const {p,dm,writes}=await mount(t,{apps,width:320,height:670});await dm();
  await p.locator("#profile-toggle").press("Enter");await p.waitForSelector("#side-close");
  await p.fill("#draft","Check photo");
  await choosePhoto(p,apps);await choosePhoto(p,apps,true);
  await enlargeComposerText(p);
  for(const height of [670,541,240,180]){
    await p.setViewportSize({width:320,height});await p.keyboard.insertText(".");
    for(const selector of [".thumb .remove","#remove-failed","#post","#draft","#preview-access"])
      assert.ok(await touchTarget(p,selector),selector+" at "+height);
    assert.ok(await p.locator("#draft").evaluate(el=>el.clientWidth>=4*parseFloat(getComputedStyle(el).fontSize)),
      "Keep at least four em for the caption at "+height);
  }
  await p.locator("#remove-failed").tap();await p.waitForSelector("#failed-file",{state:"hidden"});
  assert.ok(await touchTarget(p,apps?"#send .apps-add":"#attach"));
  assert.equal(await p.inputValue("#draft"),"Check photo....");assert.deepEqual(writes,[]);
});

for(const scale of [1,3])
test("Attachment keyboard · a short profile keeps mixed photo controls clear of Close at "+scale+"×",async t=>{
  const {p,dm,writes}=await mount(t,{apps:false,width:320,height:610});await dm();
  await p.locator("#profile-toggle").press("Enter");await p.waitForSelector("#side-close");
  await choosePhoto(p,false);await choosePhoto(p,false,true);
  if(scale>1)await enlargeComposerText(p,scale,"#send");
  const draft=p.locator("#draft"),remove=p.locator("#remove-failed");
  await p.setViewportSize({width:320,height:180});
  await remove.focus();await nextAction(p);await p.keyboard.type("Check");
  assert.ok(await touchTarget(p,"#draft:focus"));
  assert.ok(await touchTarget(p,"#remove-failed"));
  // A tap on a clipped center can land on the profile instead.
  const r=await remove.boundingBox();
  await p.touchscreen.tap(r.x+r.width/2,r.y+r.height/2);
  await remove.waitFor({state:"hidden"});assert.equal(await p.locator("#attachments img").count(),1);
  await p.setViewportSize({width:320,height:240});await p.focus("#side-close");
  assert.ok(await touchTarget(p,"#side-close:focus"));
  const close=await p.locator("#side-close").boundingBox();
  await p.touchscreen.tap(close.x+close.width-7,close.y+close.height/2);
  await p.waitForSelector("#chat-side",{state:"hidden"});
  assert.equal(await draft.inputValue(),"Check");assert.deepEqual(writes,[]);
});

test("Owner draft reader · typing during a page scroll keeps the edited line visible",async t=>{
  const {p,dm,writes}=await mount(t,{width:320,height:240});await dm();
  const draft=p.locator("#draft");
  const text=Array.from({length:20},(_,i)=>String(i)).join("\n");
  await draft.fill(text);await p.keyboard.type(".");
  await p.keyboard.press("PageUp");await p.keyboard.type("K");
  // Page Up can move the caret or scroll the textarea, depending on the platform.
  const result=await draft.evaluate(async el=>{
    let last=el.scrollTop,stable=0;
    for(let i=0;i<120&&stable<8;i++){
      await new Promise(done=>requestAnimationFrame(done));
      stable=last===el.scrollTop?stable+1:0;last=el.scrollTop;
    }
    const style=getComputedStyle(el),line=parseFloat(style.lineHeight);
    const row=el.value.slice(0,el.selectionStart).split("\n").length-1;
    const y=parseFloat(style.paddingTop)+(row+.5)*line-el.scrollTop;
    return {active:document.activeElement===el,stable,caret:el.selectionStart,
      text:el.value,visible:y>=0&&y<=el.clientHeight,scrollable:el.clientHeight<el.scrollHeight};
  });
  assert.ok(result.active&&result.scrollable&&result.stable===8&&result.visible);
  assert.equal(result.caret,result.text.indexOf("K")+1);
  assert.equal(result.text.replace("K",""),text+".");assert.deepEqual(writes,[]);
});

test("Attachment keyboard · a page key does not scroll the active caption out of view",async t=>{
  const {p,dm,writes}=await mount(t,{width:320,height:610});await dm();
  await p.locator("#profile-toggle").press("Enter");await p.waitForSelector("#side-close");
  const draft=p.locator("#draft");
  await draft.fill("C");await choosePhoto(p,true);await choosePhoto(p,true,true);
  await enlargeComposerText(p,3);
  await p.setInputFiles("#files",{name:"notes.md",mimeType:"text/plain",buffer:Buffer.from("notes")});
  await p.waitForSelector(".file-rejection");
  for(const height of [539,540,541])await p.setViewportSize({width:320,height});
  await p.locator("#remove-failed").focus();await nextAction(p);
  assert.ok(await draft.evaluate(el=>document.activeElement===el));
  await p.keyboard.press("PageUp");await p.keyboard.type("K");
  // Native scrolling can continue past the next character.
  assert.ok(await p.locator("#chat").evaluate(async el=>{
    let last=el.scrollTop,stable=0;
    for(let i=0;i<120&&stable<8;i++){
      await new Promise(done=>requestAnimationFrame(done));
      stable=last===el.scrollTop?stable+1:0;last=el.scrollTop;
    }
    return stable===8;
  }),"Chat scroll settled");
  for(const selector of ["#draft:focus","#remove-failed","#post"])assert.ok(await touchTarget(p,selector),selector);
  assert.match(await draft.inputValue(),/^(CK|KC)$/);assert.deepEqual(writes,[]);
});

for(const [width,height,dir,scale,empty,center] of [[320,180,"rtl",3,true],[340,239,"ltr",2.25,true],
  [480,900,"ltr",3,true,true],[320,650,"rtl",1,false]])
test("Attachment keyboard · clearing a failed photo leaves the caption editable at "+width+"×"+height,async t=>{
  const {p,dm,writes}=await mount(t,{width,height:Math.max(240,height)});await dm();
  await p.evaluate(dir=>document.documentElement.dir=dir,dir);
  const draft=p.locator("#draft");
  await draft.fill("Road 26");await enlargeComposerText(p,scale);
  await choosePhoto(p,true,true);
  if(empty){
    await p.setInputFiles("#files",{name:"empty.png",mimeType:"image/png",buffer:Buffer.alloc(0)});
    await p.waitForSelector(".file-rejection");
  }
  await p.setViewportSize({width,height});await draft.focus();
  const readable=()=>draft.evaluate(el=>{
    const s=getComputedStyle(el),ctx=document.createElement("canvas").getContext("2d");
    ctx.font=s.fontSize+" "+s.fontFamily;
    const space=el.clientWidth-parseFloat(s.paddingLeft)-parseFloat(s.paddingRight);
    return space>=2*ctx.measureText("M").width;
  });
  assert.ok(await touchTarget(p,"#remove-failed"));assert.ok(await readable());
  const r=await p.locator("#remove-failed").boundingBox();
  const x=center?r.width/2:dir==="rtl"?r.width-4:4;
  const tap=()=>p.touchscreen.tap(Math.floor(r.x+x),Math.floor(r.y+(center?r.height/2:4)));
  await tap();await p.waitForSelector("#remove-failed",{state:"hidden"});await tap();
  assert.equal(await p.isVisible(".apps-chooser[open],.apps-host[open]"),false);
  await draft.focus();await p.keyboard.type("!");
  assert.equal(await draft.inputValue(),"Road 26!");assert.ok(await readable());
  await choosePhoto(p,true);assert.equal(await p.isVisible(".file-rejection"),false);
  assert.equal(await draft.inputValue(),"Road 26!");assert.deepEqual(writes,[]);
});

for(const scope of ["#send .composer-bar",":is(#failed-file,#draft)"])
test("Attachment keyboard · a locally enlarged caption stays readable through failed photo removal at "+scope,async t=>{
  const {p,dm,writes}=await mount(t,{width:320,height:610});await dm();
  await choosePhoto(p,true);await choosePhoto(p,true,true);
  await enlargeComposerText(p,3,scope);
  await p.setInputFiles("#files",{name:"notes.txt",mimeType:"text/plain",buffer:Buffer.from("notes")});
  await p.waitForSelector(".file-rejection");await p.setViewportSize({width:320,height:180});
  const draft=p.locator("#draft");
  const typeCaption=async text=>{
    await p.keyboard.insertText(text);
    assert.equal(await draft.inputValue(),text);
    assert.ok(await draft.evaluate(el=>{
      const s=getComputedStyle(el),ctx=document.createElement("canvas").getContext("2d");
      ctx.font=s.fontSize+" "+s.fontFamily;
      return el.clientWidth-parseFloat(s.paddingLeft)-parseFloat(s.paddingRight)>=ctx.measureText(el.value).width;
    }),"Room for the typed caption");
    assert.ok(await touchTarget(p,"#draft:focus"));
  };
  await p.locator("#remove-failed").focus();await nextAction(p);await typeCaption("田");
  await p.locator("#remove-failed").press("Enter");await draft.selectText();await typeCaption("26");
  assert.equal(await p.locator("#attachments img").count(),1);assert.deepEqual(writes,[]);
});

for(const [apps,good,dir,inset,refusal=true,scale=3,center=false] of [
  [true,false,"ltr",4],[false,true,"rtl",4],[false,false,"ltr",2],
  [true,false,"ltr",2,false],[false,false,"rtl",2,false],[true,false,"ltr",2,false,2,true]
])
test("Attachment keyboard · repeating Remove "+(refusal?"beside a refusal":"on a lone failure at "+scale+"×")+
  " preserves the caption with Apps "+(apps?"on":"off")+" at "+inset+"px",async t=>{
  const {p,dm,writes}=await mount(t,{apps,width:320,height:610});await dm();
  await p.evaluate(dir=>document.documentElement.dir=dir,dir);
  await p.locator("#profile-toggle").press("Enter");await p.waitForSelector("#side-close");
  const draft=p.locator("#draft");await draft.fill("Road 26");
  if(good)await choosePhoto(p,apps);
  await choosePhoto(p,apps,true);await enlargeComposerText(p,scale,"#send");
  if(refusal){
    await p.setInputFiles("#files",{name:"notes.md",mimeType:"text/plain",buffer:Buffer.from("note")});
    await p.waitForSelector(".file-rejection");
  }
  await draft.focus();
  await draft.evaluate(el=>el.setSelectionRange(5,7,"backward"));
  await p.setViewportSize({width:320,height:240});
  await p.tap("#emoji");await p.waitForSelector("#emoji-tray");
  await p.setViewportSize({width:320,height:180});
  assert.ok(await touchTarget(p,"#remove-failed"));
  const r=await p.locator("#remove-failed").boundingBox();
  const x=center?r.width/2:dir==="ltr"?4:r.width-4;
  const tap=()=>p.touchscreen.tap(r.x+x,r.y+inset);
  const person=await p.locator("#person").innerText();
  let opened=0;p.on("filechooser",()=>opened++);
  await tap();await p.waitForSelector("#remove-failed",{state:"hidden"});
  await tap();
  assert.equal(await p.locator("#person").innerText(),person);
  assert.equal(await draft.inputValue(),"Road 26");
  assert.ok(await p.isVisible(apps?"#send .apps-add:focus":"#attach:focus"));
  await nextAction(p);assert.ok(await touchTarget(p,"#draft:focus"));
  assert.deepEqual(await draft.evaluate(el=>[el.selectionStart,el.selectionEnd,el.selectionDirection]),[5,7,"backward"]);
  assert.equal(opened,0);
  await p.keyboard.type("5");assert.equal(await draft.inputValue(),"Road 5");
  assert.equal(await p.locator("#attachments img[src]").count(),good?1:0);
  assert.deepEqual(writes,[]);
});

for(const [width,scale,dir] of [[500,2,"ltr"],[452,2.25,"rtl"]])
test("Attachment keyboard · repeating inline Remove keeps the selected caption at "+width+" "+dir,async t=>{
  const {p,dm,writes}=await mount(t,{width:320,height:610});await dm();
  await p.evaluate(dir=>document.documentElement.dir=dir,dir);
  await p.locator("#profile-toggle").press("Enter");await p.waitForSelector("#side-close");
  const draft=p.locator("#draft");
  await draft.fill("Road 26");await choosePhoto(p,true,true);await enlargeComposerText(p,scale,"#send");
  await draft.focus();await draft.evaluate(el=>el.setSelectionRange(5,7,"backward"));
  await resizeViewport(p,width,205);await p.clock.runFor(200);
  const launch="#send .apps-add",remove="#remove-failed";
  for(const sel of [launch,remove,"#draft","#post"])assert.ok(await touchTarget(p,sel),sel);
  const r=await p.locator(remove).boundingBox(),tap=()=>p.touchscreen.tap(r.x+r.width/2,r.y+4);
  await tap();await p.waitForSelector(remove,{state:"hidden"});await p.clock.runFor(145);
  const field=await draft.boundingBox();
  assert.ok(dir==="ltr"?field.x>=r.x+r.width:field.x+field.width<=r.x);
  await tap();await p.clock.runFor(100);
  for(const sel of [launch+":focus","#draft","#emoji","#post"])assert.ok(await touchTarget(p,sel),sel);
  // Opening a split pane after removal must leave room to return to the draft.
  await resizeViewport(p,501,240);await p.clock.runFor(200);
  for(const sel of [launch+":focus","#draft","#emoji","#post"])assert.ok(await touchTarget(p,sel),sel);
  await nextAction(p);assert.ok(await touchTarget(p,"#draft:focus"));
  assert.deepEqual(await draft.evaluate(el=>[el.selectionStart,el.selectionEnd,el.selectionDirection]),[5,7,"backward"]);
  await p.keyboard.type("!");assert.equal(await draft.inputValue(),"Road !");
  assert.deepEqual(writes,[]);
});

for(const [width,apps,photos=0,corner] of [[320,true],[320,false],[340,true],[320,true,1],[501,true,2,true]])
test("Attachment keyboard · repeating Remove "+(corner?"in RTL":"after scrolling to it")+" at "+width+" with Apps "+(apps?"on":"off")+(photos?" beside a photo":""),async t=>{
  const {p,dm,writes}=await mount(t,{apps,width:320,height:610});await dm();
  if(corner)await p.evaluate(()=>document.documentElement.dir="rtl");
  await p.locator("#profile-toggle").press("Enter");await p.waitForSelector("#side-close");
  const draft=p.locator("#draft"),launch=apps?"#send .apps-add":"#attach";
  await draft.fill("Road 26");
  for(let i=0;i<photos;i++)await choosePhoto(p,apps);
  await choosePhoto(p,apps,true);await enlargeComposerText(p,2,"#send");
  await draft.focus();await draft.evaluate(el=>el.setSelectionRange(5,7,"backward"));
  await p.setViewportSize({width,height:180});await p.clock.runFor(200);
  if(!corner){
    const pane=p.locator("#chat");
    await p.waitForFunction(()=>document.getElementById("chat").scrollTop>0);
    const box=await pane.boundingBox();
    await p.mouse.move(box.x+box.width/2,box.y+box.height/3);await p.mouse.wheel(0,-120);
    await p.waitForFunction(()=>document.getElementById("chat").scrollTop===0);
  }
  assert.ok(await touchTarget(p,"#remove-failed"));
  const r=await p.locator("#remove-failed").boundingBox();
  const x=corner?2:r.width/2,y=photos?r.height-(corner?2:4):r.height/2;
  const tap=()=>p.touchscreen.tap(r.x+x,r.y+y);
  let opened=0;p.on("filechooser",()=>opened++);
  await tap();await p.waitForSelector("#remove-failed",{state:"hidden"});await p.clock.runFor(70);
  await tap();await p.clock.runFor(120);
  assert.equal(opened,0);assert.equal(await p.locator(".apps-chooser[open]").count(),0);
  assert.equal(await p.locator("#preview-details[open]").count(),0);
  assert.ok(await touchTarget(p,launch+":focus"));
  if(photos)for(const sel of ["#preview-access","#emoji","#post","#draft"])
    assert.ok(await touchTarget(p,sel),sel);
  await nextAction(p);assert.ok(await touchTarget(p,"#draft:focus"));
  await p.keyboard.type("5");assert.equal(await draft.inputValue(),"Road 5");
  assert.deepEqual(writes,[]);
});

test("Attachment keyboard · zooming after a refusal leaves the draft and reason clear of Apps",async t=>{
  const {p,dm,writes}=await mount(t,{width:320,height:240});await dm();
  await p.fill("#draft","Road 26");await choosePhoto(p,true,true);
  await p.setInputFiles("#files",{name:"empty.png",mimeType:"image/png",buffer:Buffer.alloc(0)});
  const reason=p.locator(".file-rejection");await reason.waitFor();
  await p.setViewportSize({width:318,height:180});await p.focus("#draft");
  await enlargeComposerText(p,3);
  assert.ok(await touchTarget(p,"#draft"));
  await p.setViewportSize({width:480,height:900});
  assert.ok(await touchTarget(p,"#send .apps-add"));
  assert.ok(await reason.evaluate(el=>{
    const r=el.getBoundingClientRect(),plus=document.querySelector("#send .apps-add").getBoundingClientRect();
    return el.contains(document.elementFromPoint(plus.x+plus.width/2,r.y+r.height/2));
  }));
  assert.equal(await p.inputValue("#draft"),"Road 26");assert.deepEqual(writes,[]);
});

for(const route of ["draft","quote","photo","preview"])
test("Attachment keyboard · a quoted reply keeps the focused "+route+" reachable on resize",async t=>{
  const {p,dm,writes}=await mount(t,{width:390,height:696});await dm();
  await chooseMessageAction(p.locator('#messages [data-message="38"]'),"Quote in chat");
  await p.locator("#profile-toggle").press("Enter");await p.waitForSelector("#side-close");
  const photo=route==="photo"||route==="preview",caption=photo?"Check these photos.":"";
  if(photo){await p.fill("#draft",caption);await choosePhoto(p,true);}
  await resizeViewport(p,390,355);
  const target={draft:"#draft",quote:"#quote button",photo:".thumb .remove",preview:"#preview-access"}[route];
  if(route==="preview"){
    await p.locator(target).tap();await p.waitForSelector("#preview-details");
  }else await p.locator(target).focus();
  await resizeViewport(p,320,180);
  if(route==="preview")await p.keyboard.press("Escape");
  await p.waitForSelector(target+":focus");assert.ok(await touchTarget(p,target));
  assert.ok(await p.isVisible("#quote"));assert.equal(await p.inputValue("#draft"),caption);
  assert.equal(await p.locator(".thumb img[src]").count(),Number(photo));assert.deepEqual(writes,[]);
});

for(const close of ["Escape","outside","panel","file picker"])
test("Attachment keyboard · shrinking an open Apps chooser returns to a reachable launcher via "+close,async t=>{
  const {p,dm,writes}=await mount(t,{width:320,height:240});await dm();
  await p.fill("#draft","Keep this private.");await choosePhoto(p,true);
  if(close==="Escape")await enlargeComposerText(p);
  const launch="#send .apps-add";
  await p.locator(launch).tap();await p.waitForSelector(".apps-chooser[open]");
  if(close==="panel"){
    await p.locator(".apps-result").first().click();await p.waitForSelector(".apps-host .ap-form");
  }
  await p.setViewportSize({width:320,height:180});
  if(close==="file picker"){
    const file=p.waitForEvent("filechooser");
    await p.locator(".apps-file").tap();await (await file).setFiles([]);
  }else if(close==="outside")await p.touchscreen.tap(2,4);
  else await p.keyboard.press("Escape");
  await p.waitForSelector(launch+":focus");assert.ok(await touchTarget(p,launch));
  await nextAction(p);await p.waitForSelector("#draft:focus");
  assert.ok(await touchTarget(p,"#draft"));
  assert.equal(await p.inputValue("#draft"),"Keep this private.");
  assert.equal(await p.locator(".thumb img[src]").count(),1);assert.deepEqual(writes,[]);
});

for(const role of ["owner","participant"])for(const close of ["Escape","outside"])for(const status of [200,503])
test("Apps chooser · return to "+role+" after shrinking via "+close+" with pending "+status,async t=>{
  const {p,dm,writes,requests,app}=await mount(t,{role,width:320,height:240});
  const owner=role==="owner";if(owner)await dm();
  const target=(owner?"#send":".ph-main")+" .apps-add",launcher=p.locator(target);
  const draft=p.locator(owner?"#draft":".ph-main textarea"),menu=p.locator(".apps-chooser"),search=menu.getByRole("searchbox");
  await draft.fill("Bring the revised field guide.");
  if(owner)await choosePhoto(p,true);
  const photo=owner&&await p.getAttribute("#attachments img","src");
  const started=Promise.withResolvers(),release=Promise.withResolvers(),done=Promise.withResolvers();
  t.after(()=>release.resolve());
  await p.route("**/api/studio?op=apps",async route=>{
    const data=route.request().postDataJSON();
    if(data.action!=="catalog"||data.query!=="Guide")return route.fallback();
    started.resolve();await release.promise;
    await route.fulfill({status,json:status===503?{error:"Unavailable."}:{items:[{...app,id:"old-guide"}],pins:[],next:null}});
    done.resolve();
  });
  await launcher.tap();await menu.locator(".apps-result").first().waitFor();
  await search.fill("Guide");await p.clock.fastForward(185);await started.promise;
  await p.setViewportSize({width:320,height:180});
  if(close==="outside")await p.touchscreen.tap(2,4);
  else{
    await p.keyboard.press("Escape");
    // Some browsers consume the first Escape to clear a native search.
    if(await menu.isVisible()){assert.equal(await search.inputValue(),"");await p.keyboard.press("Escape");}
  }
  await menu.waitFor({state:"hidden"});
  assert.ok(await launcher.evaluate(el=>el===document.activeElement));
  assert.ok(await touchTarget(p,target));assert.equal(await launcher.getAttribute("aria-expanded"),"false");
  const selection=()=>draft.evaluate(el=>[el.value,el.selectionStart,el.selectionEnd,el.selectionDirection,el===document.activeElement]);
  assert.equal(await draft.inputValue(),"Bring the revised field guide.");
  await draft.focus();await draft.evaluate(el=>el.setSelectionRange(6,12,"backward"));
  const chosen=await selection();assert.ok(chosen.at(-1));
  release.resolve();await done.promise;
  await p.clock.fastForward(300);await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  assert.deepEqual(await selection(),chosen);assert.equal(await menu.isVisible(),false);
  await launcher.tap();await menu.locator(".apps-result").first().waitFor();
  assert.equal(await search.inputValue(),"");assert.equal(await menu.locator('[data-app="old-guide"]').count(),0);
  await p.keyboard.press("Escape");await menu.waitFor({state:"hidden"});
  if(owner)assert.equal(await p.getAttribute("#attachments img","src"),photo);
  assert.deepEqual(writes,[]);assert.ok(!requests.some(r=>["tools","call","vote","share"].includes(r.action)));
});
const {readMiddle}=require("./support/draft_reader.cjs");
for(const destination of ["direct message","channel","thread"])
test("Owner draft reader · keep a passage in a "+destination+" through rotation and refresh",async t=>{
  const {p,dm,writes}=await mount(t,{width:390,height:680});
  await dm();
  if(destination!=="direct message"){
    if(!await p.isVisible('#chat-rail [data-thread="group:8"]'))await p.locator("#rail-toggle").click();
    await p.locator('#chat-rail [data-thread="group:8"]').click();
    const row=p.locator('#messages [data-message="38"]');
    await row.waitFor();
    if(destination==="thread"){
      await chooseMessageAction(row,"Reply in thread");
      await p.locator(".discussion-list .discussion-root").waitFor();
    }
  }
  const draft=p.locator(destination==="thread"?"#discussion-draft":"#draft");
  const text=Array.from({length:32},(_,i)=>`Day ${i+1}. Take the next left at the bridge.`).join("\n");
  const settle=()=>p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  await draft.click();await p.keyboard.insertText(text);await settle();
  const check=await readMiddle(draft);
  if(destination==="direct message")await p.locator("#emoji").click();
  await p.setViewportSize({width:320,height:240});await settle();
  if(destination==="direct message"){
    await p.keyboard.press("Escape");await p.locator("#emoji-tray").waitFor({state:"hidden"});await settle();
  }
  await check();
  const read=p.waitForResponse(r=>r.url().includes(destination==="direct message"?"op=messages":"op=conversation&"));
  await p.clock.fastForward(6500);await read;await settle();await check();
  assert.ok(await draft.evaluate(el=>document.activeElement===el&&el.selectionStart===el.value.length));
  await p.keyboard.insertText("!");await settle();
  assert.equal(await draft.inputValue(),text+"!");
  assert.ok(await draft.evaluate(el=>el.scrollHeight-el.clientHeight-el.scrollTop<=1));
  assert.deepEqual(writes,[]);
});

test("Owner draft reader · keep a passage only with its parked conversation",async t=>{
  const {p,dm,writes}=await mount(t,{width:1180,height:760});await dm();
  const draft=p.locator("#draft");
  const text=Array.from({length:24},(_,i)=>`Day ${i+1}. Please check the morning notes.`).join("\n");
  await draft.fill(text);
  const check=await readMiddle(draft);
  await p.locator('#chat-rail [data-thread="group:8"]').click();
  await p.waitForFunction(()=>document.querySelector("#draft").placeholder.includes("Infrastructure"));
  assert.equal(await draft.inputValue(),"");
  await draft.fill(text.replaceAll("Day","May"));
  await p.setViewportSize({width:320,height:240});
  await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  assert.ok(await draft.evaluate(el=>el.scrollHeight-el.clientHeight-el.scrollTop<=1));
  if(!await p.isVisible('#chat-rail [data-thread="dm:eng"]'))await p.locator("#rail-toggle").click();
  await p.locator('#chat-rail [data-thread="dm:eng"]').click();
  await p.waitForFunction(text=>document.querySelector("#draft").value===text,text);
  await check();
  assert.deepEqual(writes,[]);
});

for(const mode of ["near end","backward","middle","reading"])test("Apps chooser · keep a participant's place through rewrapping · "+mode,async t=>{
  const {p,writes}=await mount(t,{role:"participant",width:390,height:680});
  const draft=p.locator(".ph-main textarea");
  const settle=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  await draft.tap();
  const text="Take the footpath to the east entrance.\n".repeat(28)+"Meet at noon.";
  await p.keyboard.insertText(text);
  await p.keyboard.press("ArrowLeft");
  if(mode==="middle")for(let i=0;i<20;i++)await p.keyboard.press("ArrowUp");
  if(mode==="backward"||mode==="middle")await p.keyboard.press("Shift+ArrowLeft");
  await settle();
  const place=()=>draft.evaluate(e=>[e.selectionStart,e.selectionEnd,e.selectionDirection,document.activeElement===e]);
  const before=await place();assert.ok(before[3]);assert.ok(before[1]<text.length);
  if(mode==="middle")assert.ok(before[0]>0&&before[0]<text.length-100);
  if(mode==="reading"){await draft.evaluate(e=>e.scrollTop=0);await settle();}
  await p.setViewportSize({width:320,height:180});await settle();
  assert.deepEqual(await place(),before);assert.equal(await draft.inputValue(),text);
  if(mode==="reading")assert.equal(await draft.evaluate(e=>e.scrollTop),0);
  else if(mode==="middle"){
    // Measure the active line with a native control independent of the scroll helper.
    const visible=await draft.evaluate(e=>{
      const copy=e.cloneNode(),s=getComputedStyle(e);
      Object.assign(copy.style,{position:"fixed",visibility:"hidden",height:"1px",minHeight:"0",width:e.offsetWidth+"px"});
      e.after(copy);
      try{
        copy.value=e.value.slice(0,e.selectionStart)+"M";
        const y=copy.scrollHeight-parseFloat(s.paddingBottom)-parseFloat(s.lineHeight)/2;
        return y>=e.scrollTop&&y<=e.scrollTop+e.clientHeight;
      }finally{copy.remove();}
    });
    assert.ok(visible);
  }else assert.ok(await draft.evaluate(e=>e.scrollHeight-e.clientHeight-e.scrollTop<=1));
  assert.deepEqual(writes,[]);
});

for(const [width,height] of [[320,240],[568,205]])test("Apps chooser · retain participant caret and actions after rotation from "+width,async t=>{
  const {p,writes,requests}=await mount(t,{role:"participant",width,height});
  const draft=p.locator(".ph-main textarea");
  await p.evaluate(()=>scrollTo(0,document.documentElement.scrollHeight));
  await draft.tap();
  const lines=Array.from({length:62},(_,i)=>(i+1)+". Review the entrance near the water.").join("\n");
  const text=lines.slice(0,1130)+"\nEnd";
  await p.keyboard.insertText(text.slice(0,94));await p.keyboard.insertText(text.slice(94));
  assert.equal(await p.locator(".ph-main .ph-counter").innerText(),"66");
  assert.ok(await draft.evaluate(e=>e.selectionStart===e.value.length&&e.scrollHeight-e.scrollTop-e.clientHeight<=parseFloat(getComputedStyle(e).lineHeight)));
  await p.keyboard.press("Shift+ArrowLeft");
  const selection=()=>draft.evaluate(e=>[e.selectionStart,e.selectionEnd,e.selectionDirection,document.activeElement===e]);
  const before=await selection();
  await p.setViewportSize({width:320,height:180});
  assert.ok(await button(p.locator(".ph-main .ph-box"),"Mention an agent").isHidden());
  for(const target of [".apps-add","textarea",'[aria-label="Send message"]'])
    assert.ok(await touchTarget(p,".ph-main .ph-box "+target),target);
  assert.deepEqual(await selection(),before);assert.equal(await draft.inputValue(),text);
  assert.ok(await draft.evaluate(e=>e.scrollHeight-e.clientHeight-e.scrollTop<=1));
  await p.evaluate(()=>scrollTo(0,0));await p.waitForFunction(()=>scrollY===0);
  await p.setViewportSize({width:350,height:210});
  await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  assert.equal(await p.evaluate(()=>scrollY),0);
  assert.deepEqual(writes,[]);assert.ok(!requests.some(r=>["call","share","vote","tools"].includes(r.action)));
});

for(const method of ["typing","pasting"])
test("Apps chooser · participant actions stay in reach during "+method,async t=>{
  const {p,writes,requests}=await mount(t,{role:"participant",width:320,height:180});
  const target=".ph-main .apps-add",draft=p.locator(".ph-main textarea");
  await p.evaluate(()=>scrollTo(0,document.documentElement.scrollHeight));
  assert.ok(await touchTarget(p,target));
  await draft.tap();
  const text="Could you send me the two latest photos of the footbridge this week?";
  if(method==="typing")await p.keyboard.type(text,{delay:12});
  else await p.keyboard.insertText(text);
  assert.ok(await touchTarget(p,target));
  assert.ok(await draft.evaluate(el=>el===document.activeElement&&el.scrollHeight>el.clientHeight));
  for(const control of ["textarea",'[aria-label="Send message"]'])
    assert.ok(await touchTarget(p,".ph-main .ph-box "+control),control);
  await p.locator(target).tap();await p.locator(".apps-chooser").waitFor();
  assert.ok(await touchTarget(p,".apps-chooser .apps-mention"));
  await p.keyboard.press("Escape");await p.waitForSelector(target+":focus");
  assert.ok(await touchTarget(p,target));
  assert.equal(await draft.inputValue(),text);assert.deepEqual(writes,[]);
  assert.deepEqual(requests.filter(r=>["call","share","vote","tools"].includes(r.action)),[]);
});

for(const width of [320,1180])test("Participant mention editor · modified vertical arrows keep native editing at "+width,async t=>{
 const {p,writes,requests}=await mount(t,{role:"participant",width,height:680});
 const pane=p.locator(".ph-main"),draft=pane.locator("textarea"),menu=pane.locator(".ph-choices");
 const text="First line for review.\nSecond line for notes.\nPlease ask @";
 const selection=()=>draft.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd,e.selectionDirection]);
 async function reopen(){
   await draft.fill("");await draft.fill(text);await menu.waitFor();
   assert.deepEqual((await selection()).slice(0,3),[text,text.length,text.length]);
 }
 for(const key of ["Shift+ArrowUp","Control+ArrowUp"]){
   await reopen();await draft.press("Escape");await menu.waitFor({state:"hidden"});
   await pressEditingArrow(draft,key);const native=await selection();
   if(key==="Shift+ArrowUp")assert.ok(native[1]<text.length,JSON.stringify({key,native}));
   await reopen();await pressEditingArrow(draft,key);assert.deepEqual(await selection(),native,JSON.stringify({key,native}));
   await menu.waitFor({state:"hidden"});
 }
 await reopen();const before=await selection(),selected=await menu.locator(".ph-selected").textContent();
 await draft.press("ArrowDown");assert.deepEqual(await selection(),before);
 if(await menu.locator("button").count()>1)assert.notEqual(await menu.locator(".ph-selected").textContent(),selected);
 assert.deepEqual(writes,[]);assert.ok(!requests.some(r=>["call","share","vote"].includes(r.action)));
});
for(const [width,height,reply] of [[320,180,false],[390,640,true]])
test("Apps chooser · mention an agent at the participant caret in a "+(reply?"reply":"message"),async t=>{
  const {p,writes,requests}=await mount(t,{role:"participant",width,height});
  const main=p.locator(".ph-main"),pane=reply?p.locator(".ph-side"):main;
  if(reply){
    await main.locator("textarea").fill("Keep the channel draft.");
    await startParticipantThread(p,38);
  }
  const draft=pane.locator("textarea"),plus=pane.locator(".apps-add");
  const menu=p.getByRole("dialog",{name:"Add to chat",exact:true}),mention=button(menu,"Mention an agent");
  const selected=pane.locator(".ph-choices .ph-selected"),text="Please check.";
  const selection=()=>draft.evaluate(el=>[el.value,el.selectionStart,el.selectionEnd,el.selectionDirection]);
  await draft.fill(text);await draft.evaluate(el=>el.setSelectionRange(7,12,"backward"));
  const before=await selection();assert.deepEqual(before,[text,7,12,"backward"]);
  await button(pane,"Mentions and apps").waitFor();
  assert.equal(await plus.getAttribute("aria-haspopup"),"dialog");
  await plus.tap();await menu.waitFor();
  assert.equal(await plus.getAttribute("aria-expanded"),"true");
  await p.keyboard.press("Escape");await menu.waitFor({state:"hidden"});
  assert.equal(await plus.getAttribute("aria-expanded"),"false");
  assert.ok(await plus.evaluate(el=>el===document.activeElement));
  assert.deepEqual(await selection(),before);
  await nextAction(p);assert.ok(await draft.evaluate(el=>el===document.activeElement));
  await draft.evaluate(el=>el.setSelectionRange(7,7));
  if(reply){await plus.tap();await mention.tap();}
  else{
    await nextAction(p,true);assert.ok(await plus.evaluate(el=>el===document.activeElement));
    await p.keyboard.press("Enter");await menu.waitFor();await nextAction(p);
    assert.ok(await mention.evaluate(el=>el===document.activeElement));
    await p.keyboard.press("Enter");
  }
  await menu.waitFor({state:"hidden"});await selected.waitFor();
  assert.equal(await plus.getAttribute("aria-expanded"),"false");
  assert.ok(await draft.evaluate(el=>el===document.activeElement&&el.selectionStart===7&&el.selectionEnd===7));
  assert.equal(await draft.inputValue(),text);
  assert.equal(await selected.innerText(),"@Sam");
  await p.keyboard.press("Enter");assert.equal(await draft.inputValue(),"Please @Sam check.");
  await draft.fill("");await p.keyboard.type("@Sa");await selected.waitFor();
  assert.ok(await menu.isHidden());await p.keyboard.press("Escape");
  assert.equal(await draft.inputValue(),"@Sa");assert.ok(await selected.isHidden());
  if(reply)assert.equal(await main.locator("textarea").inputValue(),"Keep the channel draft.");
  assert.deepEqual(writes,[]);assert.ok(requests.every(r=>r.action==="catalog"));
});

test("Apps chooser · moving Mention between the composer and chooser keeps keyboard focus",async t=>{
  const {p,writes}=await mount(t,{role:"participant",width:751,height:640});
  const box=p.locator(".ph-main .ph-box"),draft=box.locator("textarea"),mention=button(box,"Mention an agent");
  const menu=p.locator(".apps-chooser"),search=menu.getByRole("searchbox");
  await draft.fill("Check the plans.");await mention.focus();
  await resizeViewport(p,750,640);
  await box.locator(".apps-add:focus").waitFor();await p.keyboard.press("Enter");
  await search.waitFor();await nextAction(p,true);
  assert.ok(await button(menu,"Mention an agent").evaluate(el=>el===document.activeElement));
  await resizeViewport(p,751,640);
  await menu.locator("input:focus").waitFor();assert.ok(await button(menu,"Mention an agent").isHidden());
  await p.keyboard.press("Escape");await menu.waitFor({state:"hidden"});
  await nextAction(p);assert.ok(await mention.evaluate(el=>el===document.activeElement));
  assert.equal(await draft.inputValue(),"Check the plans.");assert.deepEqual(writes,[]);
});

for(const focus of ["launcher","reading","draft","messages"])
test("Composer · late Apps withdrawal keeps participant focus · "+focus,async t=>{
  const ready=Promise.withResolvers();t.after(()=>ready.resolve());
  const {p,user,requests,writes}=await mount(t,{role:"participant",width:320,height:640,styleGate:ready.promise});
  const main=p.locator(".ph-main"),draft=main.locator("textarea"),feed=main.locator(".ph-feed");
  const mention=button(main,"Mention an agent"),plus=button(main,"Mentions and apps");
  const selection=()=>draft.evaluate(el=>[el.value,el.selectionStart,el.selectionEnd,el.selectionDirection,el.scrollTop,scrollY]);
  await draft.fill("Check the plans.");await draft.evaluate(el=>el.setSelectionRange(2,8,"backward"));
  await mention.focus();const direct=await mention.elementHandle(),before=await selection();
  assert.deepEqual(before.slice(0,4),["Check the plans.",2,8,"backward"]);
  assert.ok(await direct.evaluate(el=>el===document.activeElement));
  ready.resolve();await main.locator(".apps-add:focus").waitFor();
  assert.ok(await plus.isVisible());assert.deepEqual(await selection(),before);
  if(focus==="draft")await draft.focus();
  if(focus==="messages")await feed.focus();
  const top=focus==="launcher"?null:await feed.evaluate(el=>{el.scrollTop=Math.floor(el.scrollHeight/2);return el.scrollTop;});
  if(top!==null)assert.ok(top>0);
  user.apps=false;await p.clock.fastForward(6500);
  await main.locator(".apps-add").waitFor({state:"detached"});await mention.waitFor();
  const target=focus==="draft"?draft:focus==="messages"?feed:direct;
  assert.ok(await target.evaluate(el=>el===document.activeElement));
  assert.deepEqual(await selection(),before);
  if(top!==null)assert.equal(await feed.evaluate(el=>el.scrollTop),top);
  assert.deepEqual(writes,[]);assert.ok(requests.every(r=>["catalog","shared"].includes(r.action)));
});

for(const close of ["Escape","withdrawal"])
test("Apps chooser · a rotated participant reply reveals its return control after "+close,async t=>{
  const {p,user,requests,writes}=await mount(t,{role:"participant",width:390,height:640});
  const main=p.locator(".ph-main"),draft=p.locator(".ph-side textarea"),menu=p.locator(".apps-chooser");
  await main.locator("textarea").fill("Keep the channel draft.");
  await startParticipantThread(p,38);
  await draft.fill("Check these plans.");await draft.evaluate(el=>el.setSelectionRange(6,11,"backward"));
  const selection=()=>draft.evaluate(el=>[el.value,el.selectionStart,el.selectionEnd,el.selectionDirection]);
  const before=await selection();assert.deepEqual(before,["Check these plans.",6,11,"backward"]);
  const plus=p.locator(".ph-side .apps-add"),target=close==="Escape"?".ph-side .apps-add":".ph-side .ph-mention";
  const original=await p.locator(target).elementHandle();
  const withdraw=async()=>{
    user.apps=false;await p.clock.fastForward(6500);await plus.waitFor({state:"detached"});
  };
  await plus.tap();await menu.locator(".apps-result").first().waitFor();
  await resizeViewport(p,320,180);await nextAction(p);
  assert.ok(await touchTarget(p,".apps-chooser .apps-mention:focus"));
  if(close==="Escape")await p.keyboard.press("Escape");else await withdraw();
  await menu.waitFor({state:"hidden"});
  assert.ok(await touchTarget(p,target+":focus"));
  assert.ok(await original.evaluate(el=>el===document.activeElement));
  assert.deepEqual(await selection(),before);
  if(close==="Escape"){
    // A later withdrawal must respect a reader who already moved on.
    const feed=p.locator(".ph-side .ph-feed");
    await feed.focus();await p.evaluate(()=>scrollTo(0,0));await withdraw();
    assert.ok(await feed.evaluate(el=>el===document.activeElement&&scrollY===0));
  }
  assert.deepEqual(await selection(),before);
  assert.equal(await main.locator("textarea").inputValue(),"Keep the channel draft.");
  assert.deepEqual(writes,[]);assert.ok(requests.every(r=>r.action==="catalog"));
});

test("Composer · a phone without Apps keeps the direct mention action",async t=>{
  const {p,requests,writes}=await mount(t,{role:"participant",apps:false,width:320,height:640});
  const main=p.locator(".ph-main"),draft=main.locator("textarea");
  await draft.fill("Ask");assert.equal(await main.locator(".apps-add").count(),0);
  assert.ok(await touchTarget(p,'.ph-main .ph-box [aria-label="Mention an agent"]'));
  await button(main,"Mention an agent").tap();await main.getByRole("option",{name:"@Sam",exact:true}).tap();
  assert.equal(await draft.inputValue(),"Ask @Sam ");
  assert.deepEqual(requests,[]);assert.deepEqual(writes,[]);
});

test("Apps chooser · return from the open app to a participant in a shorter window",async t=>{
  const {p,writes}=await mount(t,{role:"participant",width:320,height:240});
  const target=".ph-main .apps-add",draft=p.locator(".ph-main textarea");
  await draft.fill("Still working on this.");
  await p.locator(target).tap();await p.locator(".apps-result").first().click();
  await p.waitForSelector(".apps-host .ap-form");await p.setViewportSize({width:320,height:180});
  await p.keyboard.press("Escape");await p.waitForSelector(target+":focus");
  assert.ok(await touchTarget(p,target));
  await nextAction(p);
  assert.ok(await draft.evaluate(el=>el===document.activeElement));
  assert.equal(await draft.inputValue(),"Still working on this.");assert.deepEqual(writes,[]);
});

for(const route of ["menu","launcher","draft","panel"])
test("Attachment keyboard · rotation into thread from "+route,async t=>{
  const {p,dm,writes}=await mount(t,{width:1180,height:410});
  await dm();await p.locator('#chat-rail [data-thread="group:8"]').click();
  const row=p.locator('#messages [data-message="38"]');
  await row.waitFor();await p.fill("#draft","Channel text");
  await chooseMessageAction(row,"Reply in thread");
  await p.waitForSelector(".discussion-list .discussion-root");await p.fill("#discussion-draft","Thread text");
  const trigger=p.locator("#send .apps-add");
  if(route==="launcher")await trigger.focus();
  else if(route==="draft")await p.focus("#draft");
  else{
    await trigger.press("Enter");await p.waitForSelector(".apps-chooser");
    if(route==="panel"){
      await p.locator(".apps-result").first().click();await p.waitForSelector(".apps-host .ap-form");
    }
  }
  await p.setViewportSize({width:320,height:240});await p.waitForSelector("#send",{state:"hidden"});
  if(route==="panel"||route==="menu"){
    await p.keyboard.press("Escape");await p.waitForSelector(route==="panel"?".apps-host":".apps-chooser",{state:"hidden"});
  }
  await p.waitForSelector(".discussion-list:focus");
  assert.equal(await p.inputValue("#discussion-draft"),"Thread text");
  assert.equal(await p.inputValue("#draft"),"Channel text");assert.deepEqual(writes,[]);
});

for(const doubled of [false,true])
test("Apps chooser · the selected result stays usable after rotation"+(doubled?" at twice the text size":""),async t=>{
  const {p,dm,state,app,writes,requests}=await mount(t,{width:385,height:571});await dm();
  const items=Array.from({length:9},(_,i)=>({...app,id:"row"+i,name:"Build status "+i}));
  state.hook=d=>d.action==="catalog"?{items,pins:[],next:null}:null;
  await p.locator("#send .apps-add").tap();await p.locator(".apps-result").first().waitFor();
  if(doubled)await p.locator(".apps-chooser,.apps-chooser *").evaluateAll(els=>{
    const sizes=els.map(el=>parseFloat(getComputedStyle(el).fontSize));
    els.forEach((el,i)=>{el.style.fontSize=2*sizes[i]+"px";el.style.fontFamily="monospace";});
  });
  await nextAction(p);await p.waitForSelector(".apps-chooser input:focus");await p.keyboard.press("ArrowDown");
  await nextAction(p);await nextAction(p);
  const selector='.apps-result[data-app="row2"]:focus';
  await p.waitForSelector(selector);
  await resizeViewport(p,320,180);
  assert.ok(await touchTarget(p,selector));
  const row=p.locator(selector);
  assert.ok(await row.evaluate(async el=>(await import("/ui.js")).elementPlacement(el)?.full));
  const {x,y,width,height}=await row.boundingBox();
  await p.touchscreen.tap(x+width/2,y+height/2);await p.waitForSelector(".apps-host .ap-form");
  assert.equal(requests.find(d=>d.action==="tools").app,"row2");assert.deepEqual(writes,[]);
});

const visibleResults=menu=>menu.evaluate(e=>[...e.querySelectorAll(".apps-result")].filter(row=>{
  const b=row.getBoundingClientRect();return row.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));
}).map(row=>row.dataset.app));

for(const [height,away,key] of [[571,false,"Enter"],[270,true,"Tab"],[571,true,"Enter"],[571,true,"Space"]])
test("Apps chooser · rotate after scrolling "+(away?"away to read":"over the selected row")+" then "+key,async t=>{
  const {p,dm,state,app,writes,requests}=await mount(t,{width:385,height});await dm();
  const items=Array.from({length:10},(_,i)=>({...app,id:"task"+i,name:"Review "+i,provider:"Team"}));
  state.hook=d=>d.action==="catalog"?{items,pins:[],next:null}:null;
  await p.locator("#send .apps-add").tap();await p.locator(".apps-result").first().waitFor();
  await p.locator(".apps-chooser input").press("ArrowDown");await nextAction(p);await nextAction(p);
  const selected='.apps-result[data-app="task2"]:focus',menu=p.locator(".apps-chooser");
  await p.waitForSelector(selected);
  await p.waitForFunction(async s=>(await import("/ui.js")).elementPlacement(document.querySelector(s))?.full,selected);
  await p.waitForTimeout(330);
  const r=await p.locator(selected).boundingBox();
  const offset=()=>menu.evaluate(e=>e.scrollTop+e.querySelector(".apps-found").scrollTop);
  const before=await offset();await p.mouse.move(r.x+25,r.y+r.height/2);await p.mouse.wheel(0,away?900:4);
  await p.waitForFunction(y=>{const m=document.querySelector(".apps-chooser");return m.scrollTop+m.querySelector(".apps-found").scrollTop>y;},before);
  await p.waitForTimeout(200);
  const hit=()=>p.locator(selected).evaluate(e=>{const b=e.getBoundingClientRect();return e.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));});
  assert.equal(await hit(),!away);
  const reading=await visibleResults(menu);
  await p.setViewportSize({width:320,height:180});await p.waitForTimeout(220);
  assert.equal(await hit(),!away);
  assert.ok((await visibleResults(menu)).some(id=>reading.includes(id)));
  if(key==="Tab"){
    await nextAction(p);
    await p.waitForSelector('.apps-result[data-app="task3"]:focus');
  }else if(away){
    await p.keyboard.down(key);await p.keyboard.down(key);await p.keyboard.up(key);
    assert.ok(await hit());assert.ok(!requests.some(d=>d.action==="tools"));
  }
  await p.waitForFunction(async()=>{const e=document.activeElement;return e.matches(".apps-result")&&(await import("/ui.js")).elementPlacement(e)?.full;});
  await p.keyboard.press(key==="Tab"?"Enter":key);await p.waitForSelector(".apps-host .ap-form");
  assert.deepEqual(requests.filter(d=>d.action==="tools").map(d=>d.app),[key==="Tab"?"task3":"task2"]);
  assert.deepEqual(writes,[]);
});

for(const [index,large] of [[6,true],[14,false]])
test("Apps chooser · reading an earlier result survives a return to the same narrow layout"+(large?" at double size":""),async t=>{
  const small={width:320,height:180};
  const {p,dm,state,app,requests,writes}=await mount(t,small);await dm();
  const items=Array.from({length:31},(_,i)=>({...app,id:"line"+String(i+1).padStart(2,"0"),name:"Log "+(i+1),provider:"Yard "+(i+1)}));
  state.hook=d=>d.action==="catalog"?{items,pins:[],next:null}:null;
  const menu=p.locator(".apps-chooser"),draft=p.locator("#draft");
  await draft.fill("Wait for my review.");await choosePhoto(p,true);
  const image=await p.getAttribute("#attachments img","src");
  await p.locator("#send .apps-add").tap();await menu.locator(".apps-result").last().waitFor();
  if(large)await p.locator(".apps-chooser,.apps-chooser *").evaluateAll(els=>{
    const sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));
    els.forEach((e,i)=>{e.style.fontSize=sizes[i]*2+"px";e.style.fontFamily="monospace";});
  });
  await menu.locator("input").press("ArrowDown");
  for(let i=0;i<index;i++)await nextAction(p);
  const selected=menu.locator(".apps-result:focus"),key=items[index].id;
  await p.waitForTimeout(320);
  assert.equal(await selected.getAttribute("data-app"),key);
  const b=await selected.boundingBox();await p.mouse.move(b.x+40,b.y+b.height/2);
  for(let i=0;i<3;i++){await p.mouse.wheel(0,-155);await p.waitForTimeout(120);}
  const reading=await visibleResults(menu);
  assert.ok(reading.length&&!reading.includes(key));
  for(const size of [{width:1210,height:810},small]){
    // WebKit may expose new dimensions before delivering the resize.
    // Wait for that event, then check the rows without polling for a match.
    await resizeViewport(p,size.width,size.height);
    const rows=await visibleResults(menu);
    assert.ok(rows.some(id=>reading.includes(id))&&!rows.includes(key));
    assert.equal(await selected.getAttribute("data-app"),key);
  }
  await p.keyboard.down("Enter");await p.keyboard.down("Enter");await p.keyboard.up("Enter");
  assert.ok((await visibleResults(menu)).includes(key));assert.ok(!requests.some(d=>d.action==="tools"));
  await p.keyboard.press("Enter");await p.waitForSelector(".apps-host .ap-form");
  assert.deepEqual(requests.filter(d=>d.action==="tools").map(d=>d.app),[key]);
  assert.equal(await draft.inputValue(),"Wait for my review.");assert.equal(await p.getAttribute("#attachments img","src"),image);
  assert.deepEqual(writes,[]);
});

for(const [height,to,away] of [[180,180,true],[650,180,true],[180,650,true],[560,180,false]])
test("Apps chooser · catalog refresh keeps "+(away?"the reading position":"the selection")+" at "+height+"→"+to,async t=>{
  const {p,dm,channel,app,state,requests,writes}=await mount(t,{width:height===180?320:390,height});await dm();
  const items=Array.from({length:31},(_,i)=>({...app,id:"item"+i,name:"Report "+i,provider:"Studio"}));
  const gate=Promise.withResolvers();t.after(()=>gate.resolve());
  let refresh=false;
  state.hook=async d=>{
    if(d.action!=="catalog")return null;
    if(refresh&&away)await gate.promise;
    return {items,pins:[],next:null};
  };
  const menu=p.locator(".apps-chooser"),draft=p.locator("#draft");
  await draft.fill("Check this first.");await p.locator("#send .apps-add").tap();
  await p.locator(".apps-result").first().waitFor();await menu.locator("input").press("ArrowDown");
  const index=away?4:1,key=items[index].id;
  for(let i=0;i<index;i++)await nextAction(p);
  await p.waitForTimeout(300);
  assert.ok((await visibleResults(menu)).includes(key));
  if(away){
    const b=await menu.locator(".apps-result:focus").boundingBox();
    await p.mouse.move(b.x+b.width/2,b.y+b.height/2);await p.mouse.wheel(0,470);
    await p.waitForFunction(()=>{const m=document.querySelector(".apps-chooser");return m.scrollTop+m.querySelector(".apps-found").scrollTop>360;});
    await p.waitForTimeout(180);
  }
  const seen=await visibleResults(menu);assert.equal(seen.includes(key),!away);
  if(to!==height)items.unshift(...items.splice(-5));
  refresh=true;channel.app_revision++;await p.clock.fastForward(6500);
  if(away){
    await menu.locator(".apps-found>small:focus").waitFor();
    assert.equal(await menu.locator(".apps-result").count(),0);await p.keyboard.press("Enter");
  }
  await p.setViewportSize({width:to===180?320:390,height:to});gate.resolve();
  await menu.locator('.apps-result[data-app="'+key+'"]:focus').waitFor();
  await p.waitForTimeout(250);
  assert.ok((await visibleResults(menu)).some(id=>away?seen.includes(id):id===key));
  if(away){
    channel.app_revision++;await p.clock.fastForward(6500);await p.waitForTimeout(200);
    const current=await visibleResults(menu);
    assert.ok(current.some(id=>seen.includes(id)));assert.ok(!current.includes(key));
    await p.keyboard.press("Enter");assert.ok((await visibleResults(menu)).includes(key));
  }
  assert.ok(!requests.some(d=>d.action==="tools"));await p.keyboard.press("Enter");
  await p.waitForSelector(".apps-host .ap-form");
  assert.deepEqual(requests.filter(d=>d.action==="tools").map(d=>d.app),[key]);
  assert.equal(await draft.inputValue(),"Check this first.");assert.deepEqual(writes,[]);
});

for(const [role,browse,top] of [
  ["owner",false],["participant",false],["owner",true],["owner",false,true],["participant",false,true]
])
test("Apps chooser · "+(top?"top":"bottom")+" edge of "+(browse?"Browse apps":"the first result")+" for "+role,async t=>{
  const {p,dm,state,app,requests,writes}=await mount(t,{role,width:320,height:240});
  if(role==="owner")await dm();
  const items=Array.from({length:19},(_,i)=>({...app,id:"tool-"+i,name:"Reports "+i,provider:"Studio"}));
  state.hook=d=>d.action==="catalog"?{items,pins:[],next:null}:null;
  const draft=p.locator(role==="owner"?"#draft":".ph-main textarea");
  await draft.fill("Check the forecast first.");
  await p.locator((role==="owner"?"#send":".ph-main")+" .apps-add").tap();
  const first=p.locator(".apps-result").first();
  await first.waitFor();
  const target=browse?p.locator(".apps-browse"):first;
  if(browse){
    await target.focus();
    await p.setViewportSize({width:568,height:200});
  }
  if(top){
    const search=p.locator(".apps-chooser input[type=search]");
    const r=await search.boundingBox();
    await p.touchscreen.tap(r.x+r.width/2,r.y+r.height-.25);
    assert.ok(await search.evaluate(e=>e===document.activeElement));
    assert.ok(!requests.some(r=>r.action==="tools"));
    await p.keyboard.press("ArrowDown");
  }
  const {x,y}=await target.evaluate(async(el,top)=>{
    await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
    const r=el.getBoundingClientRect();
    return {x:r.left+r.width/2,y:top?r.top+.125:r.top+Math.floor(r.height)-.5};
  },top);
  await p.touchscreen.tap(x,y);
  if(browse){
    await p.locator(".apps-host .ap-row").first().waitFor();
    assert.equal(await p.locator(".apps-host .ap-heading").innerText(),"Find & apps");
  }else await p.locator(".apps-host .ap-form").waitFor();
  assert.deepEqual(requests.filter(r=>r.action==="tools").map(r=>r.app),browse?[]:[items[0].id]);
  assert.deepEqual(writes,[]);
  assert.equal(await draft.inputValue(),"Check the forecast first.");
});

for(const height of [180,240])test("Apps chooser · open a participant catalog at the top at "+height,async t=>{
  const {p,state,app,writes}=await mount(t,{role:"participant",width:320,height});
  const items=Array.from({length:10},(_,i)=>({...app,id:"entry-"+i,name:"App "+(i+1)}));
  state.hook=d=>d.action==="catalog"?{items,pins:[],next:null}:null;
  const menu=p.locator(".apps-chooser"),draft=p.locator(".ph-main textarea");
  await draft.fill("Save this draft.");
  for(let i=0;i<2;i++){
    await p.locator(".ph-main .apps-add").tap();
    await menu.locator(".apps-result").first().waitFor();
    await p.clock.runFor(100);
    const top=await menu.evaluate(async el=>{
      const {elementPlacement}=await import("/ui.js");
      return {focus:document.activeElement.className||document.activeElement.tagName,
        search:elementPlacement(el.querySelector("input"))?.full,
        result:elementPlacement(el.querySelector(".apps-result"))?.full};
    });
    assert.deepEqual(top,{focus:"apps-chooser",search:true,result:true});
    await nextAction(p);assert.ok(await button(menu,"Mention an agent").evaluate(el=>el===document.activeElement));
    assert.ok(await touchTarget(p,".apps-chooser .apps-mention:focus"));
    await nextAction(p);await menu.locator("input:focus").waitFor();
    await menu.locator(".apps-shared").focus();
    await p.keyboard.press("Escape");await menu.waitFor({state:"hidden"});
    assert.equal(await draft.inputValue(),"Save this draft.");
  }
  assert.deepEqual(writes,[]);
});

for(const role of ["owner","participant"])for(const retry of [true,false])
test("Apps chooser · Search while results change for "+role+(retry?" after a failed refresh":""),async t=>{
  const {p,dm,app,state,requests,channel,writes}=await mount(t,{role,width:320,height:180});
  const owner=role==="owner";if(owner)await dm();
  const draft=p.locator(owner?"#draft":".ph-main textarea"),menu=p.locator(".apps-chooser");
  const search=menu.getByRole("searchbox"),rows=menu.locator(".apps-result");
  await draft.fill("Keep this for review.");
  if(owner)await choosePhoto(p,true);
  const image=owner&&await p.getAttribute("#attachments img","src");
  const items=Array.from({length:24},(_,i)=>({...app,id:"note"+i,name:"Notes "+(i+1)}));
  state.hook=d=>d.action==="catalog"?{items:items.filter(a=>a.name.startsWith(d.query||"")),pins:[],next:null}:null;
  await p.locator((owner?"#send":".ph-main")+" .apps-add").tap();await rows.last().waitFor();
  const samples=[];
  const check=async value=>{
    const point=await search.evaluate(async el=>{
      const {elementPlacement}=await import("/ui.js");
      const r=el.getBoundingClientRect(),hit=el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
      return {full:elementPlacement(el)?.full,hit,active:el===document.activeElement,value:el.value};
    });
    assert.equal(point.value,value);assert.ok(point.active);samples.push(point);
  };
  if(retry){
    await search.press("ArrowDown");for(let i=0;i<4;i++)await nextAction(p);
    const row=rows.nth(4);assert.ok(await row.evaluate(e=>e===document.activeElement));
    const b=await row.boundingBox();await p.mouse.move(b.x+b.width/2,b.y+b.height/2);await p.mouse.wheel(0,470);
    await p.waitForFunction(()=>document.querySelector(".apps-chooser").scrollTop>400);
    const gate=Promise.withResolvers();t.after(()=>gate.resolve());
    let failOnce=true;
    await p.route("**/api/studio?op=apps",async route=>{
      if(!failOnce||route.request().postDataJSON().action!=="catalog")return route.fallback();
      failOnce=false;
      await gate.promise;await route.fulfill({status:503,json:{error:"Unavailable."}});
    });
    channel.app_revision++;await p.clock.fastForward(6500);
    await menu.locator(".apps-found>small:focus").waitFor();
    gate.resolve();await menu.getByRole("button",{name:/Try again/}).waitFor();await check("");
  }else{
    await search.focus();
  }
  const start=requests.length;
  for(const [text,query] of [["Notes","Notes"],[" 1","Notes 1"]]){
    await p.keyboard.type(text);await check(query);await p.clock.fastForward(160);
    await menu.locator('[data-app="note10"]').waitFor();
    await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
    await check(query);
  }
  assert.ok(samples.every(p=>p.full&&p.hit),JSON.stringify(samples));
  assert.deepEqual(requests.slice(start).filter(d=>d.action==="catalog").map(d=>d.query),["Notes","Notes 1"]);
  await p.keyboard.press("ArrowDown");
  await menu.locator('[data-app="note0"]:focus').waitFor();
  await p.keyboard.press("Enter");await p.locator(".ap-form").waitFor();
  assert.deepEqual(requests.filter(d=>d.action==="tools").map(d=>d.app),["note0"]);
  assert.equal(await draft.inputValue(),"Keep this for review.");
  if(owner)assert.equal(await p.getAttribute("#attachments img","src"),image);
  assert.deepEqual(writes,[]);
});

test("Apps chooser · ArrowDown from search leaves the first result in view",async t=>{
  const {p,dm,state,app,writes,requests}=await mount(t,{width:390,height:650});await dm();
  const items=Array.from({length:12},(_,i)=>({...app,id:"entry"+i,name:"Report "+i,provider:"Team"}));
  state.hook=d=>d.action==="catalog"?{items,pins:[],next:null}:null;
  await p.locator("#send .apps-add").tap();await p.locator(".apps-result").first().waitFor();
  await p.locator(".apps-chooser input").press("ArrowDown");
  const first=p.locator('.apps-result[data-app="entry0"]:focus');await first.waitFor();
  // Wait out the browser's native key scroll, which starts after focus moves.
  await p.waitForTimeout(450);
  assert.ok(await first.evaluate(async el=>(await import("/ui.js")).elementPlacement(el)?.full));
  await p.keyboard.press("Enter");await p.waitForSelector(".apps-host .ap-form");
  assert.deepEqual(requests.filter(d=>d.action==="tools").map(d=>d.app),["entry0"]);
  assert.deepEqual(writes,[]);
});

for(const [index,refresh,end] of [[1,false,false],[2,true,false],[2,false,true],[2,true,true]])
test("Apps chooser · scrolling to "+(end?"footer":"search")+" before rotation"+(refresh?" and refresh":""),async t=>{
  const {p,dm,state,app,channel,writes,requests}=await mount(t,{width:393,height:270});await dm();
  const items=Array.from({length:10},(_,i)=>({...app,id:"list"+i,name:"Review "+i,provider:"Team "+i}));
  state.hook=d=>d.action==="catalog"?{items,pins:[],next:null}:null;
  await p.fill("#draft","Keep this draft.");await p.locator("#send .apps-add").tap();
  const menu=p.locator(".apps-chooser"),search=menu.locator("input");
  await menu.locator(".apps-result").first().waitFor();
  await menu.locator(".apps-result strong,.apps-result small").evaluateAll(els=>{
    for(const e of els)e.style.font=(e.tagName==="STRONG"?"30":"24")+"px/1.3 monospace";
  });
  await search.press("ArrowDown");
  for(let i=0;i<index;i++)await nextAction(p);
  const row=menu.locator('.apps-result[data-app="list'+index+'"]:focus');
  await row.waitFor();await p.waitForTimeout(400);assert.ok(await menu.evaluate(e=>e.scrollTop>0));
  const b=await menu.boundingBox();await p.mouse.move(b.x+30,b.y+b.height/2);await p.mouse.wheel(0,end?1600:-1600);
  const atEdge=end=>{
    const m=document.querySelector(".apps-chooser");
    return end?m.scrollHeight-m.clientHeight-m.scrollTop<1:m.scrollTop<=0;
  };
  await p.waitForFunction(atEdge,end);
  await p.waitForTimeout(140);assert.ok(!(await visibleResults(menu)).includes(items[index].id));
  if(refresh){channel.app_revision++;await p.clock.fastForward(6500);}
  await p.setViewportSize({width:320,height:180});await p.waitForTimeout(300);await row.waitFor();
  assert.ok(await p.evaluate(atEdge,end));
  const controls=menu.locator(end?".apps-browse,.apps-shared":".apps-file,input");
  assert.equal(await controls.count(),2);
  assert.ok(await controls.evaluateAll(els=>els.every(e=>{
    const r=e.getBoundingClientRect();
    return Array.from({length:44},(_,i)=>e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2-21.5+i))).every(Boolean);
  })));
  await nextAction(p);await menu.locator('.apps-result[data-app="list'+(index+1)+'"]:focus').waitFor();
  await p.keyboard.press("Enter");await p.waitForSelector(".apps-host .ap-form");
  assert.deepEqual(requests.filter(d=>d.action==="tools").map(d=>d.app),[items[index+1].id]);
  assert.deepEqual(writes,[]);assert.equal(await p.inputValue("#draft"),"Keep this draft.");
});

for(const width of [320,1180])test("Member tool picker · composing Escape leaves the app open at "+width,async t=>{
  const {p,dm,state,pick,requests}=await mount(t,{width,builtinsOnly:true});
  const tool={name:"check",version:"v1",title:"Check a build",native:true,effect:"read",present:false,inputSchema:{type:"object",required:["recipient"],properties:{recipient:{type:"string",title:"Recipient","x-studio-picker":"member"}}}};
  state.hook=d=>d.action==="describe"?{item:tool}:d.action==="tools"?{items:[tool],next:null}:null;
  await dm();await pick();
  if(width>=600)await button(p,"Expand app").click();
  const input=p.getByRole("combobox",{name:"Recipient"}),list=p.getByRole("listbox");
  await input.fill("Sam");await list.waitFor();await input.press("Escape");await list.waitFor({state:"hidden"});
  const panel=p.locator(".apps-host[open]");assert.ok(await panel.isVisible());
  const expanded=()=>panel.evaluate(e=>e.classList.contains("apps-expanded"));
  assert.equal(await expanded(),width>=600);
  for(const mode of ["flag","229"]){
    const prevented=await input.evaluate((e,mode)=>{const event=new KeyboardEvent("keydown",{key:"Escape",bubbles:true,cancelable:true,isComposing:mode==="flag"});if(mode==="229")Object.defineProperty(event,"keyCode",{value:229});e.dispatchEvent(event);return event.defaultPrevented;},mode);
    // The enclosing chat deliberately cancels native dialog Escape during
    // composition; it must not navigate the Apps panel or alter the field.
    assert.ok(await input.isVisible(),JSON.stringify({mode,prevented}));assert.equal(await input.inputValue(),"Sam");
    assert.equal(await expanded(),width>=600,mode);
  }
  await input.press("Escape");
  if(width>=600)await p.waitForSelector(".apps-host[open]:not(.apps-expanded)");
  else await p.locator(".ap-form").waitFor({state:"hidden"});
  assert.equal(requests.some(d=>d.action==="call"),false);
});

// Test real JSON on both sides of the browser boundary. Parsing either body
// as a JS number in the harness would hide a request for the wrong build.
for(const [first,second] of [["9007199254740992","9007199254740993"],
                            ["939126185500000000","939126185500000001"],
                            ["-9223372036854775807","-9223372036854775808"]]){
  test("Build selection and saved output keep the full ID "+second,async t=>{
    const {p,dm,state,pick,requests}=await mount(t,{width:320});
    const large=JSON.rawJSON(second),both=[JSON.rawJSON(first),large],sent=[];
    p.on("request",req=>{
      if(req.url().endsWith("?op=apps")&&req.postDataJSON().action==="call")sent.push(req.postData());
    });
    let result;
    state.hook=d=>{
      if(d.action==="describe")return {item:{name:"check",version:"v1",present:true,
        inputSchema:{type:"object",required:["build","compare"],properties:{
          build:{type:"integer",title:"Build",enum:both,default:large},
          compare:{type:"integer",const:JSON.rawJSON(first)},baseline:{type:"integer",default:large}}}}};
      if(d.action==="call"){
        result={request_id:d.request_id,state:"succeeded",summary:"Build failed.",present:true,
          app:d.app,revision:d.revision,tool:d.tool,version:d.version,updated:1800000000,
          data:{build:large,recent:both,text:second}};
        return {item:result};
      }
      if(d.action==="receipt")return {item:result};
      if(d.action==="preview")return {title:result.summary,choices:[],stamp:"ok",audience:"Sam"};
    };
    await dm();await pick();
    const field=p.getByLabel("Build",{exact:true});
    assert.deepEqual(await field.locator("option").allTextContents(),["Choose…",first,second]);
    assert.equal(await field.inputValue(),"1");
    assert.equal(await p.getByLabel("Baseline",{exact:true}).inputValue(),second);
    await field.selectOption({index:1});await field.selectOption({index:2});
    await button(p,"Run privately").click();await p.locator(".ap-answer").waitFor();
    assert.equal(sent.length,1);
    assert.ok(sent[0].includes('"arguments":{"build":'+second+',"compare":'+first+',"baseline":'+second+'}'));
    for(const preview of [false,true]){
      if(preview)await button(p,"Share…").click();
      await p.getByText("View JSON",{exact:true}).click();
      assert.equal(await p.locator(".ap-json pre").textContent(),JSON.stringify(result.data,null,2));
      assert.equal(await p.locator(".ap-values dd").first().textContent(),second);
    }
    assert.equal(requests.filter(d=>d.action==="call").length,1);
    assert.equal(requests.some(d=>d.action==="share"),false);
    assert.equal(await fits(p),true);
  });
}

test("If a client cannot keep full digits an optional enum cannot silently pick a different build",async t=>{
  const {p,dm,state,pick,requests}=await mount(t);
  await p.evaluate(()=>{JSON.rawJSON=undefined;});
  state.hook=d=>d.action==="describe"?{item:{name:"check",version:"v1",present:true,
    inputSchema:{type:"object",properties:{build:{type:"number",enum:[
      JSON.rawJSON("9007199254740992"),JSON.rawJSON("9007199254740993")]}}}}}:null;
  await dm();await pick();
  assert.match(await p.locator(".ap-form").innerText(),/exact/i);
  assert.equal(await button(p,"Run privately").count(),0);
  assert.equal(requests.some(d=>d.action==="call"),false);
});

for(const [limitation,name] of [
  ["no raw JSON","Older browsers keep a text receipt but cannot show or share rounded result IDs"],
  ["no raw recognition","A parser without raw value recognition cannot show or share rounded result IDs"],
  ["no original token","A parser without source tokens cannot show or share rounded result IDs"]
])test(name,async t=>{
  const {p,dm,state,pick,run,requests}=await mount(t);
  await p.evaluate(limitation=>{
    if(limitation==="no raw JSON")JSON.rawJSON=undefined;
    else if(limitation==="no raw recognition")JSON.isRawJSON=undefined;
    else{
      const parse=JSON.parse;
      JSON.parse=(text,revive)=>parse(text,revive?(key,value)=>revive(key,value):undefined);
    }
  },limitation);
  let item;
  state.hook=d=>{
    if(d.action==="call"){
      item={app:d.app,revision:d.revision,tool:d.tool,request_id:d.request_id,
        state:"succeeded",present:true,summary:"Build failed.",data:{latest:[JSON.rawJSON("9007199254740993")]}};
      return {item};
    }
    if(d.action==="receipt")return {item};
  };
  await dm();await pick();await run();
  await p.getByText("Build failed.",{exact:true}).waitFor();
  const message=await p.locator(".ap-result").innerText();
  assert.match(message,/exact digits/);
  assert.doesNotMatch(message,/9007199254740992/);
  assert.equal(await p.locator(".ap-json").count(),0);
  assert.equal(await button(p,"Share…").count(),0);
  assert.equal(requests.filter(d=>d.action==="call").length,1);
});

for(const [role,width] of [["owner",320],["participant",1180],["viewer",320]])
test("Apps inputs · declining exit keeps a closed form for "+role,async t=>{
  const {p,pick,requests,writes}=await mount(t,{role,width});
  const field=p.locator(".apps-host").getByLabel("Build",{exact:true}),warnings=[];
  async function open(){
    if(role==="owner"){
      await button(p,"Find & apps").click();await p.locator(".ap-row").first().click();
    }else await pick(".ph-main");
    await field.waitFor();
  }
  let approve=false;
  p.on("dialog",d=>{warnings.push(d.message());return approve?d.accept():d.dismiss();});
  await p.route("**/api/studio?op=logout",route=>{
    writes.push("logout");return route.fulfill({status:503,json:{error:"Sign-out unavailable"}});
  });
  await open();await field.fill("Keep this private");await button(p,"Close Apps").press("Enter");
  await p.locator("header .brand").press("Enter");await p.locator("#logout").press("Enter");
  assert.equal(warnings.length,2);assert.match(warnings[0],/reload Studio/);assert.match(warnings[1],/sign out/);
  if(role==="viewer"){
    const warning=p.waitForEvent("dialog");await p.locator('#nav [data-view="team"]').press("Enter");await warning;
    assert.match(warnings[2],/leave this section/);await p.waitForURL("**/#channels");
  }
  await open();assert.equal(await field.inputValue(),"Keep this private");
  await button(p,"Close Apps").press("Enter");assert.deepEqual(writes,[]);
  assert.doesNotMatch(JSON.stringify(requests),/Keep this private/);
  const before=warnings.length;approve=true;await p.locator("#logout").press("Enter");
  await p.getByText("Sign-out unconfirmed",{exact:true}).waitFor();
  assert.equal(warnings.length,before+1);assert.equal(warnings.at(-1),warnings[1]);
  assert.equal(await p.locator(".apps-host").count(),0);assert.deepEqual(writes,["logout"]);
});

async function presetTool(t,width=1180){
  const {p,tool,state,requests,writes}=await mount(t,{width}),warnings=[];
  tool.inputSchema.required=[];
  tool.inputSchema.properties.build.default="Monday";
  const field=p.locator(".apps-host").getByLabel("Build",{exact:true});
  p.on("dialog",d=>{warnings.push(d.message());return d.dismiss();});
  await p.route("**/api/studio?op=logout",route=>{
    writes.push("logout");return route.fulfill({status:503,json:{error:"Sign-out unavailable"}});
  });
  async function open(){
    await button(p,"Find & apps").click();await p.locator(".ap-row").first().click();
    await field.waitFor();
  }
  async function exit(warn){
    await button(p,"Close Apps").press("Enter");
    const before=warnings.length;
    await p.locator("#logout").press("Enter");
    if(warn){
      assert.equal(warnings.length,before+1);assert.match(warnings.at(-1),/sign out/);
      assert.deepEqual(writes,[]);
    }else{
      await p.getByText("Sign-out unconfirmed",{exact:true}).waitFor();
      assert.equal(warnings.length,before);assert.deepEqual(writes,["logout"]);
    }
  }
  await open();assert.equal(await field.inputValue(),"Monday");
  return {p,field,open,exit,state,requests};
}

for(const mode of ["untouched","cleared","restored"])
test("Apps inputs · signing out with an optional preset "+mode,async t=>{
  const {field,open,exit,requests}=await presetTool(t,mode==="cleared"?320:1180);
  if(mode!=="untouched")await field.fill("");
  if(mode==="restored")await field.fill("Monday");
  await exit(mode==="cleared");
  if(mode==="cleared"){
    await open();assert.equal(await field.inputValue(),"");
    await field.fill("Monday");await exit(false);
  }
  assert.deepEqual(requests.filter(r=>r.action==="call"),[]);
});

test("Apps inputs · a default-only request protects its exact receipt until recovery",async t=>{
  const {p,field,open,exit,state,requests}=await presetTool(t);
  state.hook=body=>{
    if(body.action==="call")return {item:{state:"unconfirmed"}};
    if(body.action==="receipt")return {item:{state:"succeeded",summary:"Build checked.",request_id:body.request_id}};
  };
  await button(p,"Run privately").press("Enter");await button(p,"Check receipt").waitFor();
  await exit(true);await open();assert.equal(await field.inputValue(),"Monday");
  await button(p,"Check receipt").press("Enter");await p.getByText("Build checked.",{exact:true}).waitFor();
  await exit(false);
  const actions=requests.filter(r=>["call","receipt"].includes(r.action));
  assert.deepEqual(actions.map(r=>r.action),["call","receipt"]);
  assert.deepEqual(actions[0].arguments,{build:"Monday"});
  assert.ok(actions[0].request_id);assert.equal(actions[0].request_id,actions[1].request_id);
});

for(const clear of [false,true])
test("Apps inputs · definite refusal with an optional preset "+(clear?"cleared":"unchanged"),async t=>{
  const {p,field,open,exit}=await presetTool(t),sent=[];
  await p.route("**/api/studio?op=apps",route=>{
    const data=route.request().postDataJSON();
    if(data.action!=="call")return route.fallback();
    sent.push(data.arguments);return route.fulfill({status:422,json:{error:"Check this build."}});
  });
  if(clear)await field.fill("");
  await button(p,"Run privately").press("Enter");await p.getByText("Check this build.",{exact:true}).waitFor();
  await exit(clear);
  if(clear){await open();assert.equal(await field.inputValue(),"");assert.ok(await button(p,"Run privately").isEnabled());}
  assert.deepEqual(sent,[clear?{}:{build:"Monday"}]);
});

for(const [status,pending] of [[403,false],[503,false],["withheld",false],[503,true]])
test("Saved receipt · late Unpin respects "+status+(pending?" during Retry":" before Retry"),async t=>{
  const {p,app,tool,card,state,writes,dm}=await mount(t);
  app.pinned=true;
  for(const key of ["choice","choices","counts"])delete card[key];
  Object.assign(card,{mode:"snapshot",summary:"Posted checks",data:{checks:24}});
  const id="11111111-1111-4111-8111-111111111111";
  const item={app:app.id,revision:app.revision,tool:tool.name,version:tool.version,request_id:id,
    state:"succeeded",summary:"Build checked",updated:1800000000,present:true,data:{observation:"Build 1"}};
  const save=Promise.withResolvers(),answer=Promise.withResolvers(),reads=[],saves=[];
  t.after(()=>{save.resolve();answer.resolve();});
  state.hook=d=>d.action==="results"?{items:[item],next:null}:null;
  await p.route("**/api/studio?op=apps",async route=>{
    const d=route.request().postDataJSON();
    if(d.action==="preferences"){
      saves.push(d);await save.promise;app.pinned=d.pinned;
      return route.fulfill({json:{item:app}});
    }
    if(d.action!=="receipt")return route.fallback();
    if(reads.push(d.request_id)===1)return route.fulfill(status==="withheld"?
      {json:{item:{...item,state:"withheld",present:false,data:null}}}:{status,json:{error:"Unavailable"}});
    await answer.promise;return route.fulfill({json:{item}});
  });
  const panel=p.locator(".apps-host[open]"),retry=button(panel,status==="withheld"?"Check receipt":"Try again");
  await dm();await p.locator("#send .apps-add").press("Enter");
  await p.locator(".apps-chooser .apps-result").first().waitFor();
  await p.locator(".apps-chooser .apps-shared").press("Enter");
  await panel.locator('.ap-row[data-return-key="'+card.event+'"]').press("Enter");
  await button(panel,"Open app privately").press("Enter");
  await button(panel,"Unpin app").press("Enter");
  await panel.locator(".ap-top .ap-setting-status").filter({hasText:/Saving/}).waitFor();
  await button(panel,"My results").press("Enter");
  await panel.locator('.ap-row[data-return-key="'+id+'"]').press("Enter");
  await retry.waitFor();assert.deepEqual(reads,[id]);
  if(pending){
    const next=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action==="receipt");
    await retry.press("Enter");await next;
  }
  const reader=pending?button(panel,"Back"):retry;
  await reader.focus();const original=await reader.elementHandle();
  save.resolve();await button(panel,"Pin app").waitFor();
  assert.ok(await original.evaluate(e=>e.isConnected&&e===document.activeElement));
  assert.deepEqual(reads,pending?[id,id]:[id]);
  if(!pending)await p.keyboard.press("Enter");
  answer.resolve();await panel.getByText("Build 1",{exact:true}).waitFor();
  assert.deepEqual(reads,[id,id]);assert.equal(saves.length,1);assert.deepEqual(writes,[]);
});

test("Apps inputs · a recovered receipt releases only its own exit warning",async t=>{
  const {p,state,requests,writes}=await mount(t),warnings=[];
  const open=async()=>{
    await button(p,"Find & apps").click();await p.locator(".ap-row").first().click();
    await p.locator(".ap-form input").first().waitFor();
  };
  state.hook=body=>{
    if(body.action==="call")return {item:{state:"unconfirmed"}};
    if(body.action==="receipt")return {item:{state:"succeeded",summary:"Build checked.",request_id:body.request_id}};
  };
  p.on("dialog",d=>{warnings.push(d.message());return d.dismiss();});
  await open();await p.locator(".ap-form input").first().fill("735");
  await button(p,"Run privately").click();await button(p,"Check receipt").waitFor();
  await button(p,"Close Apps").click();await p.locator("#logout").press("Enter");
  assert.equal(warnings.length,1);assert.match(warnings[0],/sign out/);assert.deepEqual(writes,[]);
  await open();await button(p,"Check receipt").click();await p.getByText("Build checked.",{exact:true}).waitFor();
  await button(p,"Close Apps").click();
  const loaded=p.waitForEvent("domcontentloaded");await p.locator("header .brand").press("Enter");await loaded;
  assert.equal(warnings.length,1);assert.deepEqual(writes,[]);
  const actions=requests.filter(r=>["call","receipt"].includes(r.action));
  assert.deepEqual(actions.map(r=>r.action),["call","receipt"]);assert.equal(actions[0].request_id,actions[1].request_id);
});

test("Saved result retry returns to the pin or chat that opened it",async t=>{
  const {p,app,tool,card,state,requests,writes,dm}=await mount(t);
  app.pinned=true;
  for(const key of ["choice","choices","counts"])delete card[key];
  Object.assign(card,{mode:"snapshot",summary:"Posted checks",data:{checks:24}});
  const items=["11111111-1111-4111-8111-111111111111","22222222-2222-4222-8222-222211111111"].map((id,i)=>({
    app:app.id,revision:app.revision,tool:tool.name,version:tool.version,request_id:id,state:"succeeded",
    summary:"Build checked",updated:1800000000,present:true,data:{observation:"Build "+i}
  }));
  const id=items[1].request_id,reads=[];
  state.hook=d=>d.action==="results"?{items,next:null}:
    d.action==="receipt"?{item:items.find(item=>item.request_id===d.request_id)}:
    d.action==="preview"?{title:items[1].summary,choices:[],stamp:"fresh",audience:card.audience}:null;
  let lose;
  await p.route("**/api/studio?op=apps",route=>{
    const d=route.request().postDataJSON();
    if(d.action==="receipt"){
      reads.push(d.request_id);
      if(lose){
        lose=false;
        return route.fulfill({status:503,json:{error:"Unavailable"}});
      }
    }
    return route.fallback();
  });

  const panel=p.locator(".apps-host[open]"),find=button(p,"Find & apps");
  const back=button(panel,"Back"),close=button(panel,"Close Apps"),results=button(panel,"My results");
  const open=button(panel,"Open app privately"),share=button(panel,"Share…");
  const focused=el=>el.evaluate(e=>e===document.activeElement);
  const expectFocus=el=>el.and(p.locator(":focus")).waitFor();
  const saved=panel.locator('.ap-row[data-return-key="'+id+'"]');
  const post=panel.locator('.ap-row[data-return-key="'+card.event+'"]');
  await find.press("Enter");await panel.locator(".ap-row").first().waitFor();await close.press("Enter");
  for(const shared of [false,true]){
    const launcher=p.locator(shared?"#send .apps-add":'#nav .apps-pin[data-app="lab"]');
    if(shared){
      await dm();await launcher.press("Enter");await p.locator(".apps-chooser .apps-result").first().waitFor();
      await p.locator(".apps-chooser .apps-shared").press("Enter");await post.press("Enter");
      await open.press("Enter");
    }else{
      await find.focus();await nextAction(p);assert.ok(await focused(launcher));await p.keyboard.press("Enter");
    }
    await results.press("Enter");
    lose=true;reads.length=0;await saved.press("Enter");
    const retry=button(panel,"Try again");
    await retry.waitFor();
    assert.equal(await panel.locator(".ap-receipt-key").textContent(),"Receipt #"+id);
    await back.focus();
    for(let i=0;i<12&&!await focused(retry);i++)await nextAction(p);
    assert.ok(await retry.evaluate(async e=>e===document.activeElement&&e.matches(":focus-visible")&&
      (await import("/ui.js")).elementPlacement(e)?.full));
    assert.deepEqual(reads,[id]);
    await p.keyboard.press("Enter");await panel.getByText("Build 1",{exact:true}).waitFor();
    assert.deepEqual(reads,[id,id]);
    assert.equal(await panel.locator(".ap-private").innerText(),"Saved result · Only you in Studio");
    assert.equal(await share.count(),shared?1:0);
    if(shared){
      await share.press("Enter");await button(panel,"Share snapshot").waitFor();
      await back.press("Enter");await expectFocus(share);
      assert.deepEqual(reads,[id,id,id,id]);
      assert.equal(await panel.locator(".ap-private").innerText(),"Saved result · Only you in Studio");
    }
    await back.press("Enter");await expectFocus(saved);
    await back.press("Enter");await expectFocus(results);
    if(shared){
      await resizeViewport(p,820,640);
      await back.press("Enter");await expectFocus(open);
      assert.ok(await open.evaluate(async el=>el.matches(":focus-visible")&&(await import("/ui.js")).elementPlacement(el)?.full));
      assert.equal(await button(panel,"Unpin app").count(),1);
      assert.equal(await panel.getByText("Build 1",{exact:true}).count(),0);
      // The next return must respect a newer keyboard choice while the post loads.
      await p.keyboard.press("Enter");await results.waitFor();
      const reply=Promise.withResolvers();t.after(()=>reply.resolve({items:[]}));
      state.hook=d=>d.action==="shared"&&d.events?reply.promise:null;
      await back.press("Enter");await panel.locator(".ap-heading:focus").waitFor();
      await close.focus();reply.resolve({items:[card]});await open.waitFor();await expectFocus(close);

      // A changed post can now offer only access review. Never move focus to that new command.
      await open.press("Enter");await results.waitFor();
      state.hook=d=>d.action==="shared"&&d.events?{items:[{...card,data:null,can_enable:true}]}:null;
      await back.press("Enter");await button(panel,"Review app access").waitFor();
      assert.equal(await open.count(),0);await panel.locator(".ap-heading:focus").waitFor();
      await back.press("Enter");await expectFocus(post);
    }
    await close.press("Enter");await panel.waitFor({state:"hidden"});await expectFocus(launcher);
  }
  assert.deepEqual(requests.filter(d=>d.action==="preview").map(d=>[d.source,d.destination]),[[id,card.destination]]);
  assert.ok(requests.every(d=>["catalog","tools","describe","shared","results","receipt","preview"].includes(d.action)));
  assert.deepEqual(writes,[]);
});

test("Directory has no implied destination and only explicit pins add a shortcut",async t=>{
  const {p,dm,run,writes,requests}=await mount(t);
  await shot(p,"owner-directory-entry");
  await button(p,"Find & apps").click();await p.locator(".ap-row").first().click();
  await button(p,"Pin app").click();await p.locator("#nav .apps-pin").waitFor({state:"attached"});
  await run();assert.equal(await button(p,"Share…").count(),0);
  await button(p,"Close Apps").click();await dm();
  assert.equal(await p.locator(".apps-nav").count(),1);
  await p.locator("#chat-rail .apps-pin").click();await p.locator(".ap-form").waitFor();
  await button(p,"Unpin app").click();await p.locator(".apps-pin").waitFor({state:"detached"});
  assert.equal(requests.filter(r=>r.action==="call").length,1);
  assert.deepEqual(writes,[]);
});

test("A catalog refresh preserves the focused pin by app ID, then falls back on removal",async t=>{
  const {p,app,channel,state}=await mount(t);
  const second={...app,id:"second",name:"Second app",pinned:true};
  app.pinned=true;
  let items=[app,second];
  state.hook=d=>d.action==="catalog"?{items,pins:items,next:null}:null;
  await button(p,"Find & apps").click();await p.locator(".ap-row").first().waitFor();
  await button(p,"Close Apps").click();
  const pin=p.locator('#nav .apps-pin[data-app="lab"]');
  await pin.focus();
  const poll=async()=>{
    const res=p.waitForResponse(r=>r.url().includes("op=snapshot"));
    channel.app_revision++;
    await p.clock.fastForward(6500);await res;
  };
  items=[second,{...app,name:"Build details"}];
  await poll();
  await p.waitForFunction(()=>document.querySelector('#nav .apps-pin[data-app="lab"]')?.textContent==="Build details");
  assert.equal(await pin.evaluate(el=>document.activeElement===el),true);
  assert.equal(await p.locator("#nav .apps-pin").first().getAttribute("data-app"),"second");
  items=[second];
  await poll();await pin.waitFor({state:"detached"});
  assert.equal(await button(p,"Find & apps").evaluate(el=>document.activeElement===el),true);
});

for(const [offscreen,dir,input] of [[false,"ltr","focus"],[true,"ltr","focus"],[false,"ltr","tab"],[true,"ltr","tab"],[false,"rtl","tab"],[true,"rtl","tab"]])test("Narrow pin refresh preserves focus visibility or intentional scroll · "+(offscreen?"offscreen":"visible")+(input==="focus"?"":" · "+dir+" "+input),async t=>{
  const {p,app,channel,state}=await mount(t,{width:320,height:640});
  if(dir==="rtl")await p.evaluate(()=>document.documentElement.dir="rtl");
  app.pinned=true;
  const others=Array.from({length:9},(_,i)=>({...app,id:"pin-"+i,name:"Another app "+i}));
  let items=[app,...others];
  state.hook=d=>d.action==="catalog"?{items,pins:items,next:null}:null;
  await button(p,"Find & apps").click();await p.locator(".ap-row").first().waitFor();
  await button(p,"Close Apps").click();
  const nav=p.locator("#nav"),pin=p.locator('#nav .apps-pin[data-app="lab"]');
  const inNav=el=>{
    const box=el.getBoundingClientRect(),clip=el.closest("#nav").getBoundingClientRect();
    return box.left>=clip.left-.5&&box.right<=clip.right+.5;
  };
  if(input==="tab"){await button(p,"Find & apps").focus();await nextAction(p);assert.ok(await pin.evaluate(el=>el===document.activeElement));}else await pin.focus();
  assert.ok(await pin.evaluate(inNav));
  const poll=async()=>{
    const res=p.waitForResponse(r=>r.url().includes("op=snapshot"));
    channel.app_revision++;
    await p.clock.fastForward(6500);await res;
  };
  let priorScroll;
  if(offscreen){
    await nav.evaluate(el=>{el.scrollLeft=getComputedStyle(el).direction==="rtl"?-el.scrollWidth:el.scrollWidth;});
    priorScroll=await nav.evaluate(el=>el.scrollLeft);
    assert.ok(!await pin.evaluate(inNav));
    items=[app,...others.slice().reverse()];
  }else items=[...others,app];
  const first=items[0].id;
  // Ensure the reorder is actually applied, including when the first stays.
  const second=items[1].id;
  await poll();
  await p.waitForFunction(([first,second])=>{
    const pins=document.querySelectorAll("#nav .apps-pin");
    return pins[0]?.dataset.app===first&&pins[1]?.dataset.app===second;
  },[first,second]);
  assert.ok(await pin.evaluate(el=>document.activeElement===el));
  if(offscreen){
    assert.equal(await nav.evaluate(el=>el.scrollLeft),priorScroll);
    assert.ok(!await pin.evaluate(inNav));
  }else assert.ok(await pin.evaluate(inNav),"focused pin is clipped after reorder");
  items=items.filter(item=>item.id!==app.id);
  await poll();await pin.waitFor({state:"detached"});
  const directory=button(p,"Find & apps");
  assert.ok(await directory.evaluate(el=>document.activeElement===el));
  if(offscreen){
    // Deleting an item may clamp the native scroll range; do not jump to
    // the directory where the user was deliberately not looking.
    assert.ok(Math.abs(await nav.evaluate(el=>el.scrollLeft))>0);
    assert.ok(!await directory.evaluate(inNav));
  }else assert.ok(await directory.evaluate(inNav),"fallback is clipped after removal");
});

for(const reverse of [false,true])
test("Narrow pin navigation reveals a clipped shortcut on "+(reverse?"Shift+Tab":"Tab"),async t=>{
  const {p,app,state}=await mount(t,{width:320,height:640});
  const items=Array.from({length:8},(_,i)=>({...app,id:"pin-"+i,name:"Build "+i,pinned:true}));
  state.hook=d=>d.action==="catalog"?{items,pins:items,next:null}:null;
  await button(p,"Find & apps").click();await p.locator(".ap-row").first().waitFor();
  await button(p,"Close Apps").click();
  const pins=p.locator("#nav .apps-pin"),target=pins.nth(3);
  await pins.nth(reverse?4:2).focus();
  // Place only the far edge outside the row, independently of font metrics.
  const clipped=await target.evaluate((el,reverse)=>{
    const nav=el.closest("#nav"),clip=nav.getBoundingClientRect(),box=el.getBoundingClientRect();
    nav.scrollLeft+=reverse?box.left-clip.left+12:box.right-clip.right-12;
    const r=el.getBoundingClientRect();
    return r.left<clip.right&&r.right>clip.left&&(reverse?r.left<clip.left:r.right>clip.right);
  },reverse);
  assert.ok(clipped);
  await nextAction(p,reverse);
  assert.ok(await target.evaluate(el=>{
    const box=el.getBoundingClientRect(),clip=el.closest("#nav").getBoundingClientRect();
    return el===document.activeElement&&box.left>=clip.left-.5&&box.right<=clip.right+.5;
  }));
});

for(const dir of ["ltr","rtl"])test("Narrow pin · a partial pointer press stays on its original target · "+dir,async t=>{
 const {p,app,state,requests,writes}=await mount(t,{width:320,height:640});
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 app.pinned=true;const items=[app,...Array.from({length:9},(_,i)=>({...app,id:"pin-"+i,name:"Another app "+i}))];
 state.hook=d=>d.action==="catalog"?{items,pins:items,next:null}:null;
 await button(p,"Find & apps").click();await p.locator(".ap-row").first().waitFor();await button(p,"Close Apps").click();
 const pin=p.locator('#nav .apps-pin[data-app="lab"]');await button(p,"Find & apps").focus();
 const point=await pin.evaluate((el,dir)=>{
  const nav=el.closest("#nav"),box=el.getBoundingClientRect(),clip=nav.getBoundingClientRect();
  nav.scrollLeft+=dir==="ltr"?box.right-clip.left-20:box.left-clip.right+20;
  const r=el.getBoundingClientRect(),l=Math.max(r.left,clip.left),right=Math.min(r.right,clip.right);
  const x=(l+right)/2,y=r.y+r.height/2;
  return {x,y,exposed:right-l,hit:el.contains(document.elementFromPoint(x,y)),scroll:nav.scrollLeft,active:el===document.activeElement};
 },dir);
 assert.ok(!point.active&&point.hit&&point.exposed>10&&point.exposed<30,JSON.stringify(point));
 await p.mouse.move(point.x,point.y);await p.mouse.down();
 const held=await pin.evaluate((el,pt)=>({scroll:el.closest("#nav").scrollLeft,hit:el.contains(document.elementFromPoint(pt.x,pt.y)),active:el===document.activeElement}),point);
 assert.equal(held.scroll,point.scroll);assert.ok(held.hit);
 await p.mouse.up();await p.locator(".apps-host[open]").waitFor();await p.locator(".apps-host .ap-form").waitFor();
 assert.deepEqual(requests.filter(r=>r.action==="tools").map(r=>[r.app,r.revision]),[[app.id,app.revision]]);
 assert.ok(!requests.some(r=>["call","vote","respond"].includes(r.action)));assert.deepEqual(writes,[]);
});

test("An unrelated catalog refresh does not realign a deliberately clipped focused pin",async t=>{
  const {p,app,channel,state}=await mount(t,{width:320,height:640});
  app.pinned=true;
  const others=Array.from({length:9},(_,i)=>({...app,id:"pin-"+i,name:"Another app "+i}));
  let items=[app,...others];
  state.hook=d=>d.action==="catalog"?{items,pins:items,next:null}:null;
  await button(p,"Find & apps").click();await p.locator(".ap-row").first().waitFor();
  await button(p,"Close Apps").click();
  const pin=p.locator('#nav .apps-pin[data-app="lab"]'),nav=p.locator("#nav");
  await pin.focus();
  const initial=await pin.evaluate(el=>{
    const nav=el.closest("#nav"),box=el.getBoundingClientRect(),clip=nav.getBoundingClientRect();
    nav.scrollLeft+=box.right-clip.left-20;
    const clipped=el.getBoundingClientRect();
    return {scroll:nav.scrollLeft,left:clipped.left,right:clipped.right,edge:clip.left};
  });
  assert.ok(initial.left<initial.edge&&initial.right>initial.edge,JSON.stringify(initial));
  items=[app,...others.slice(0,-1),{...others.at(-1),provider:"Updated provider"}];
  const res=p.waitForResponse(r=>r.url().includes("op=snapshot"));
  channel.app_revision++;
  await p.clock.fastForward(6500);await res;
  await p.waitForFunction(()=>document.querySelector('#nav .apps-pin[data-app="pin-8"]')?.title.includes("Updated provider"));
  assert.ok(await pin.evaluate(el=>document.activeElement===el));
  assert.equal(await nav.evaluate(el=>el.scrollLeft),initial.scroll);
});

for(const dir of ["ltr","rtl"])
test("Agent2 Apps pin · Team keeps a partial reader scroll when a duplicate name disappears · "+dir,async t=>{
  const {p,app,channel,state,requests,writes}=await mount(t,{width:480,height:640,team:true});
  await p.locator(".team-overview").waitFor();
  await p.evaluate(dir=>document.documentElement.dir=dir,dir);
  const items=Array.from({length:9},(_,i)=>({...app,id:"pin-"+i,name:"Build status "+i,pinned:true}));
  items.at(-1).name=items[1].name;
  state.hook=data=>data.action==="catalog"?{items,pins:items.filter(item=>item.pinned),next:null}:null;
  await button(p,"Find & apps").click();await p.locator(".ap-row").first().waitFor();await button(p,"Close Apps").click();
  const row=p.locator("#nav .apps-nav"),pins=row.locator(".apps-pin");
  await pins.nth(5).focus();await nextAction(p);
  const pin=await pins.nth(6).elementHandle();
  const sample=target=>target.evaluate(async el=>{
    const {elementPlacement}=await import("/ui.js"),port=el.parentElement;
    let stable=0,last=port.scrollLeft;
    for(let i=0;i<120&&stable<8;i++){
      await new Promise(requestAnimationFrame);
      stable=last===port.scrollLeft?stable+1:0;last=port.scrollLeft;
    }
    const {rect,clip,full,visible}=elementPlacement(el);
    return {focused:el===document.activeElement&&el.matches(":focus-visible"),full,visible,raw:last,stable,
      delta:getComputedStyle(port).direction==="rtl"?rect.right-clip.left-rect.width/4:rect.left-clip.right+rect.width/4};
  });
  const before=await sample(pin);
  assert.ok(before.focused&&before.full&&before.stable===8);
  const box=await row.boundingBox();
  await p.mouse.move(box.x+box.width/2,box.y+box.height/2);await p.mouse.wheel(Math.round(before.delta),0);
  await p.waitForFunction(raw=>document.querySelector("#nav .apps-nav").scrollLeft!==raw,before.raw);
  const clipped=await sample(pin);
  assert.ok(clipped.focused&&clipped.visible&&!clipped.full&&clipped.stable===8,JSON.stringify(clipped));
  // Unpinning a later twin in another session shortens an earlier label.
  assert.notEqual(await pins.nth(1).textContent(),items[1].name);
  items.at(-1).pinned=false;
  const response=p.waitForResponse(r=>r.url().includes("op=snapshot"));
  channel.app_revision++;await p.clock.fastForward(6500);await response;
  await pins.nth(8).waitFor({state:"detached"});
  assert.equal(await pins.nth(1).textContent(),items[1].name);
  const after=await sample(pin);
  assert.ok(after.focused&&after.stable===8);assert.equal(after.raw,clipped.raw);
  await nextAction(p);
  const next=await sample(pins.nth(7));
  assert.ok(next.focused&&next.full&&next.stable===8,JSON.stringify(next));
  assert.ok(requests.every(r=>r.action==="catalog"));assert.deepEqual(writes,[]);
});

for(const dir of ["ltr","rtl"])
test("Agent2 Apps pin · Team keeps the last keyboard shortcut visible after narrowing · "+dir,async t=>{
  const {p,app,state,requests,writes}=await mount(t,{width:480,height:640,team:true});
  await p.locator(".team-overview").waitFor();
  await p.evaluate(dir=>document.documentElement.dir=dir,dir);
  const items=Array.from({length:8},(_,i)=>({...app,id:"pin-"+i,name:"Build status "+i,pinned:true}));
  state.hook=d=>d.action==="catalog"?{items,pins:items,next:null}:null;
  await button(p,"Find & apps").click();await p.locator(".ap-row").first().waitFor();await button(p,"Close Apps").click();
  const pins=p.locator("#nav .apps-nav .apps-pin"),last=await pins.last().elementHandle();
  await pins.nth(6).focus();await nextAction(p);
  const sample=()=>last.evaluate(async el=>{
    const {elementPlacement}=await import("/ui.js"),{full,rect,clip}=elementPlacement(el);
    return {focused:document.activeElement===el&&el.matches(":focus-visible"),full,
      rect:[rect.left,rect.right],clip:[clip.left,clip.right],raw:el.parentElement.scrollLeft};
  });
  const before=await sample();assert.ok(before.focused&&before.full,JSON.stringify(before));
  await resizeViewport(p,320,640);
  const after=await sample();assert.ok(after.focused&&after.full,JSON.stringify(after));
  assert.ok(requests.every(r=>r.action==="catalog"));assert.deepEqual(writes,[]);
});

test("An app picker stays inside a short panned visual viewport",async t=>{
  const {p,dm}=await mount(t,{width:390,height:844});
  await dm();await p.locator("#send .apps-add").click();
  await p.locator(".apps-result").first().waitFor();
  await p.evaluate(()=>{
    const trigger=document.querySelector("#send .apps-add");
    // Reproduce the launcher at the top edge when the software keyboard
    // pans the visual viewport; there is no space above the launcher.
    trigger.getBoundingClientRect=()=>({top:112,bottom:156,left:16,right:60,width:44,height:44});
    Object.defineProperties(visualViewport,{height:{configurable:true,value:260},offsetTop:{configurable:true,value:108}});
    visualViewport.dispatchEvent(new Event("resize"));
  });
  const menu=await p.locator(".apps-chooser").boundingBox();
  assert.ok(menu&&menu.y>=116&&menu.y+menu.height<=360.5,JSON.stringify(menu));
  const search=await p.getByLabel("Find an app").boundingBox();
  assert.ok(search&&search.y>=116&&search.y+search.height<=360.5,JSON.stringify(search));
});

for(const viewport of [
  {width:390,height:110,offsetTop:190,offsetLeft:0,scale:1},
  {width:184,height:132,offsetTop:190,offsetLeft:96,scale:2}
])test("Focused picker search stays inside the panned viewport at "+viewport.width+"×"+viewport.height,async t=>{
  const {p,dm,writes}=await mount(t,{width:390,height:844});
  await dm();await p.locator("#send .apps-add").click();
  await p.locator(".apps-result").first().waitFor();
  const search=p.getByLabel("Find an app"),menu=p.locator(".apps-chooser");
  await search.focus();
  await p.evaluate(viewport=>{
    const trigger=document.querySelector("#send .apps-add");
    trigger.getBoundingClientRect=()=>({top:225,bottom:269,left:viewport.offsetLeft+16,right:viewport.offsetLeft+60,width:44,height:44});
    for(const [key,value] of Object.entries(viewport))Object.defineProperty(visualViewport,key,{configurable:true,value});
    visualViewport.dispatchEvent(new Event("resize"));
  },viewport);
  const bounds=await search.evaluate(el=>{
    const r=el.getBoundingClientRect(),parent=el.closest("dialog"),m=parent.getBoundingClientRect();
    const top=m.top+parent.clientTop,bottom=top+parent.clientHeight;
    return {focused:el===document.activeElement,top:r.top,bottom:r.bottom,menuTop:top,menuBottom:bottom,scroll:parent.scrollTop};
  });
  assert.ok(bounds.focused&&bounds.top>=bounds.menuTop-1&&bounds.bottom<=bounds.menuBottom+1,JSON.stringify(bounds));
  await p.evaluate(()=>{
    document.activeElement.blur();
    const chooser=document.querySelector(".apps-chooser");
    chooser.scrollTop=0;
    visualViewport.dispatchEvent(new Event("scroll"));
  });
  assert.equal(await menu.evaluate(el=>el.scrollTop),0);
  assert.equal(await search.evaluate(el=>document.activeElement===el),false);
  assert.deepEqual(writes,[]);
});

test("A first saved preference in a different session refreshes the open app once",async t=>{
  const {p,requests,channel,app}=await mount(t,{builtinsOnly:true});
  await button(p,"Find & apps").click();await p.locator(".ap-row").first().click();
  await p.locator(".ap-form").waitFor();
  const poll=async()=>{
    const res=p.waitForResponse(r=>r.url().includes("op=snapshot"));
    await p.clock.fastForward(6500);await res;
  };
  const before=requests.length;
  await poll();assert.equal(requests.length,before);
  app.enabled=false;channel.app_revision="first";
  await poll();await button(p,"Enable app").waitFor();
  const updated=requests.length;
  await poll();assert.equal(requests.length,updated);
  assert.ok(requests.slice(before).every(d=>d.action==="catalog"));
});

test("Same-name pins and long installation names are legible before opening a provider",async t=>{
  const {p,dm,state,app,requests}=await mount(t,{width:320,height:640});
  const same=id=>({...app,id,name:"Release calendar",provider:"Dev Forge",pinned:true});
  let items=["qa","prod"].map(same);
  state.hook=d=>d.action==="catalog"?{items,pins:items,next:null}:null;
  await button(p,"Find & apps").click();await p.locator(".ap-row").first().waitFor();
  await button(p,"Close Apps").click();
  const pins=p.locator("#nav .apps-pin span");
  await pins.nth(1).waitFor();
  assert.deepEqual(await pins.allInnerTexts(),["Release calendar · qa","Release calendar · prod"]);
  const fitsText=el=>el.scrollWidth<=el.clientWidth+1&&el.scrollHeight<=el.clientHeight+1;
  for(const pin of await pins.all())assert.ok(await pin.evaluate(fitsText));
  items=["east-sandbox","east-production"].map(s=>same("release-tracker-north-america-"+s));
  await dm();await p.locator("#send .apps-add").click();
  const picker=p.locator(".apps-chooser .apps-result small");
  await picker.nth(1).waitFor();
  for(const label of await picker.all())assert.ok(await label.evaluate(fitsText));
  assert.deepEqual(await picker.allTextContents(),items.map(a=>a.provider+" · "+a.id));
  assert.ok(await fits(p));
  assert.ok(requests.every(d=>d.action==="catalog"));
});

for(const width of [390,1320])test("A suffix belongs in the visible pin before opening a provider at "+width,async t=>{
  const {p,dm,app,state,requests}=await mount(t,{width,height:745});
  const items=["Sandbox","Production"].map(id=>({...app,id,name:"Release calendar · "+id,pinned:true}));
  state.hook=d=>d.action==="catalog"?{items,pins:items,next:null}:null;
  await button(p,"Find & apps").click();await p.locator(".ap-row").first().waitFor();
  await button(p,"Close Apps").click();
  if(width>1000)await dm();
  const labels=p.locator((width>1000?"#chat-rail":"#nav")+" .apps-pin span");
  await labels.nth(1).waitFor();
  assert.deepEqual(await labels.allInnerTexts(),items.map(a=>a.name));
  for(const label of await labels.all()){
    await label.scrollIntoViewIfNeeded();
    assert.ok(await label.evaluate(el=>el.scrollWidth<=el.clientWidth+1&&el.scrollHeight<=el.clientHeight+1));
  }
  assert.ok(requests.every(d=>d.action==="catalog"));
  assert.ok(await fits(p));
});

for(const role of ["owner","participant"])for(const mode of ["partial","warming","move focus"])
test("Apps chooser · Search again keeps the query reachable for "+role+" after "+mode,async t=>{
  const {p,dm,writes,requests,app,state}=await mount(t,{role,width:320,height:180});
  const owner=role==="owner";if(owner)await dm();
  const draft=p.locator(owner?"#draft":".ph-main textarea"),menu=p.locator(".apps-chooser");
  await draft.fill("Keep these notes.");if(owner)await choosePhoto(p,true);
  const photo=owner&&await p.getAttribute("#attachments img","src");
  const started=Promise.withResolvers(),release=Promise.withResolvers();
  t.after(()=>release.resolve());
  let attempts=0;
  state.hook=async data=>{
    if(data.action!=="catalog"||!data.query)return;
    const items=[{...app,id:"notebook",name:"Notebook"}],page={items,pins:[],next:null};
    if(!attempts++)return mode==="warming"?{...page,items:[],warming:true}:{...page,partial:true};
    started.resolve();await release.promise;return page;
  };
  await p.locator((owner?"#send":".ph-main")+" .apps-add").tap();
  const search=menu.getByRole("searchbox"),again=button(p,"Search again");
  await menu.locator(".apps-result").first().waitFor();await search.fill("Notebook");await p.clock.fastForward(185);
  await again.waitFor();await p.keyboard.press("ArrowDown");
  if(mode!=="warming")await nextAction(p);
  assert.ok(await again.evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Enter");await started.promise;
  const visible=async()=>{
    assert.ok(await search.evaluate(el=>el===document.activeElement));assert.equal(await search.inputValue(),"Notebook");
    assert.ok(await touchTarget(p,".apps-chooser input"));
  };
  await visible();
  if(mode==="move focus")await nextAction(p);
  release.resolve();await menu.locator('[data-app="notebook"]').waitFor();await p.waitForTimeout(380);
  if(mode==="move focus")assert.ok(await menu.locator(".apps-browse").evaluate(el=>el===document.activeElement));
  else{
    await visible();await p.keyboard.press("ArrowDown");await p.keyboard.press("Enter");
    await p.locator(".apps-host .ap-form").waitFor();
  }
  assert.deepEqual(requests.filter(r=>r.action==="catalog"&&r.query).map(r=>r.query),["Notebook","Notebook"]);
  assert.deepEqual(requests.filter(r=>r.action==="tools").map(r=>r.app),mode==="move focus"?[]:["notebook"]);
  assert.equal(await draft.inputValue(),"Keep these notes.");if(owner)assert.equal(await p.getAttribute("#attachments img","src"),photo);
  assert.deepEqual(writes,[]);assert.ok(!requests.some(r=>["call","share","vote"].includes(r.action)));
});

for(const [role,width] of [["owner",320],["participant",1180]])
test("Apps chooser · exact Unicode query and recovery for "+role,async t=>{
  const {p,dm,writes,requests,app,state}=await mount(t,{role,width,height:640});
  const owner=role==="owner";if(owner)await dm();
  const draft=p.locator(owner?"#draft":".ph-main textarea"),menu=p.locator(".apps-chooser");
  await draft.fill("Keep this draft.");
  await p.locator((owner?"#send":".ph-main")+" .apps-add").click();
  await menu.locator(".apps-result").first().waitFor();
  const search=menu.getByRole("searchbox"),rows=menu.locator(".apps-result");
  const prefix=String.fromCodePoint(0x20000).repeat(80),north=prefix+"X",south=prefix+"Y";
  const choices=[{...app,id:"north",name:"North build",description:north},
                 {...app,id:"south",name:"South build",description:south}];
  const queries=[];
  state.hook=d=>{
    if(d.action!=="catalog")return;
    queries.push(d.query);
    return {items:choices.filter(a=>a.description.includes(d.query)),pins:[],next:null};
  };
  const type=async raw=>{
    await search.focus();await search.selectText();await p.keyboard.insertText(raw);
    await p.clock.fastForward(160);
    assert.equal(await search.inputValue(),raw);
  };
  await type(north);await rows.first().waitFor();
  assert.deepEqual(await rows.locator("strong").allTextContents(),["North build"]);
  const before=requests.length;
  await type(prefix.repeat(2)+"Z");
  await menu.getByText("Use up to 160 characters.",{exact:true}).waitFor();
  await search.press("ArrowDown");
  assert.ok(await search.evaluate(el=>el===document.activeElement));
  assert.equal(await rows.count(),0);assert.equal(requests.length,before);
  await type(prefix.repeat(2));await menu.getByText("No matching apps.",{exact:true}).waitFor();
  await type(south);await rows.first().waitFor();
  assert.deepEqual(await rows.locator("strong").allTextContents(),["South build"]);
  assert.deepEqual(queries,[north,prefix.repeat(2),south]);
  await search.press("ArrowDown");assert.ok(await rows.evaluate(el=>el===document.activeElement));
  assert.equal(await draft.inputValue(),"Keep this draft.");assert.deepEqual(writes,[]);
});

for(const role of ["owner","participant"])
test("Apps chooser · retry a typed search after 503 for "+role,async t=>{
  const {p,dm,writes,requests,app}=await mount(t,{role,width:320,height:180});
  const owner=role==="owner";if(owner)await dm();
  const draft=p.locator(owner?"#draft":".ph-main textarea"),menu=p.locator(".apps-chooser");
  await draft.fill("Keep this draft.");if(owner)await choosePhoto(p,true);
  const photo=owner&&await p.getAttribute("#attachments img","src");
  await p.locator((owner?"#send":".ph-main")+" .apps-add").tap();
  await menu.locator(".apps-result").first().waitFor();
  const search=menu.getByRole("searchbox"),query="  Field guide  ",queries=[];
  const release=Promise.withResolvers();t.after(()=>release.resolve());
  await p.route("**/api/studio?op=apps",async route=>{
    const data=route.request().postDataJSON();
    if(data.action!=="catalog")return route.fallback();
    queries.push(data.query);
    if(queries.length===1)return route.fulfill({status:503,json:{error:"Unavailable."}});
    await release.promise;
    const guide={...app,id:"guide",name:"Field guide"};
    await route.fulfill({json:{items:[data.query===query.trim()?guide:app],pins:[],next:null}});
  });
  await search.fill(query);await p.clock.fastForward(185);
  const retry=menu.getByRole("button",{name:/Try again/});
  await retry.waitFor();await p.keyboard.press("ArrowDown");
  assert.ok(await retry.evaluate(el=>el===document.activeElement));
  const prior=await retry.elementHandle();
  await shot(p,"chooser-failed-"+role);
  if(owner)await p.keyboard.press("Enter");else await retry.tap();
  await menu.getByText("Looking for apps…").waitFor();
  await shot(p,"chooser-retrying-"+role);
  assert.equal(await search.inputValue(),query);
  assert.ok(await search.evaluate(el=>el===document.activeElement));
  assert.ok(await touchTarget(p,".apps-chooser input"));
  if(!owner)await nextAction(p);
  await prior.evaluate(el=>el.click()); // A second activation of the retired retry must be inert.
  release.resolve();await menu.locator('[data-app="guide"]').waitFor();
  assert.ok(await (owner?search:menu.locator(".apps-browse")).evaluate(el=>el===document.activeElement));
  assert.equal(await search.inputValue(),query);
  await shot(p,"chooser-recovered-"+role);
  await search.press("ArrowDown");await p.keyboard.press("Enter");await p.locator(".ap-form").waitFor();
  assert.deepEqual(queries,[query.trim(),query.trim()]);
  assert.deepEqual(requests.filter(r=>r.action==="tools").map(r=>r.app),["guide"]);
  assert.equal(await draft.inputValue(),"Keep this draft.");if(owner)assert.equal(await p.getAttribute("#attachments img","src"),photo);
  assert.deepEqual(writes,[]);assert.ok(!requests.some(r=>["call","share","vote"].includes(r.action)));
});

test("A cold picker keeps the query for a deliberate second search",async t=>{
  const {p,dm,state,requests}=await mount(t,{width:320,height:568});
  let cold=true;
  state.hook=d=>{
    if(d.action==="catalog"&&d.query&&cold){
      cold=false;
      return {items:[],pins:[],next:null,warming:true};
    }
  };
  await dm();await p.locator("#send .apps-add").click();
  const input=p.getByLabel("Find an app");
  await input.fill("unusual description");
  await button(p,"Search again").waitFor();
  assert.equal(await p.getByText("No matching apps.").count(),0);
  await input.press("ArrowDown");await p.keyboard.press("Enter");
  await p.locator(".apps-result").waitFor();
  assert.ok(await input.evaluate(el=>el===document.activeElement));
  assert.equal(await input.inputValue(),"unusual description");
  assert.ok(requests.every(d=>d.action==="catalog"));
  assert.deepEqual(requests.filter(d=>d.query).map(d=>d.query),["unusual description","unusual description"]);
  assert.ok(await fits(p));
});

for(const width of [320,390,880,1320]){
  test("Composer, quote, attachment and reading position survive private work at "+width,async t=>{
    const {p,dm,run,writes,requests}=await mount(t,{width});await dm();
    const draft=p.locator("#draft");
    await chooseMessageAction(p.locator('#messages [data-message="38"]'),"Quote in chat");
    await p.locator("#send .apps-add").click();
    const choose=p.waitForEvent("filechooser");
    await p.locator(".apps-file").click();
    await (await choose).setFiles({name:"secret.png",mimeType:"image/png",
      buffer:Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==","base64")});
    await p.locator(".thumb").first().waitFor();
    await draft.fill("Do not deploy this build.");await draft.evaluate(d=>d.setSelectionRange(3,6,"backward"));
    const saved=await p.locator("#messages").evaluate(el=>{
      const row=el.querySelector('[data-message="20"]');
      el.scrollTop+=row.getBoundingClientRect().top-el.getBoundingClientRect().top-8;
      return row.getBoundingClientRect().top-el.getBoundingClientRect().top;
    });
    await p.locator("#send .apps-add").click();await p.locator(".apps-result").waitFor();
    await shot(p,"owner-picker-"+width);await p.locator(".apps-result").click();await p.locator(".ap-form").waitFor();
    assert.equal(await p.locator(".apps-host").evaluate(el=>el.matches(":modal")),width<1000);
    await shot(p,"owner-docked-"+width);assert.ok(await fits(p));
    await button(p,"Expand app").click();await p.keyboard.press("Escape");await run();
    await button(p,"Share…").click();await button(p,"Share snapshot").waitFor();
    assert.deepEqual(requests.find(r=>r.action==="preview").destination,{thread:"owner:eng",root:0});
    assert.deepEqual(requests.find(r=>r.action==="call").arguments,{build:"735"});
    assert.doesNotMatch(JSON.stringify(requests),/secret|deploy|checklist/);
    await button(p,"Close Apps").click();
    assert.deepEqual(await draft.evaluate(d=>[d.value,d.selectionStart,d.selectionEnd,d.selectionDirection]),
      ["Do not deploy this build.",3,6,"backward"]);
    assert.ok(await p.isVisible("#quote")&&await p.isVisible(".thumb"));
    const y=await p.locator("#messages").evaluate(el=>
      el.querySelector('[data-message="20"]').getBoundingClientRect().top-el.getBoundingClientRect().top);
    assert.ok(Math.abs(y-saved)<2,[saved,y]);assert.deepEqual(writes,[]);
  });
}

for(const width of [320,1180])for(const index of [0,1])for(const mode of ["pointer","Space"])
test("Live poll · pending "+mode+" cannot activate choice "+index+" after acknowledgement at "+width,async t=>{
  const {p,card,state,requests,writes}=await mount(t,{role:"participant",width,height:640});
  let finish,first=true;
  state.hook=data=>{
    if(data.action!=="vote"||!first)return null;
    first=false;
    return new Promise(resolve=>finish=()=>{
      card.choice=data.choice;card.stamp="s2";card.counts=[1,1];card.updated++;
      resolve({item:structuredClone(card)});
    });
  };
  await p.locator('.ph-main [data-message="39"] .ap-open').click();
  const reader=p.locator(".apps-host"),options=reader.locator(".ap-choice"),choice=options.nth(index);
  await options.first().click();await reader.getByText("Saving vote…",{exact:true}).waitFor();
  assert.equal(await choice.getAttribute("aria-disabled"),"true");
  await choice.scrollIntoViewIfNeeded();
  const held=await choice.elementHandle(),r=await choice.boundingBox(),point=[r.x+r.width/2,r.y+r.height/2];
  const hit=()=>choice.evaluate((el,[x,y])=>el.contains(document.elementFromPoint(x,y)),point);
  assert.ok(await hit(),"Press begins on the visible pending choice");
  if(mode==="pointer"){
    await p.mouse.move(...point);await p.mouse.down();
  }else{
    await choice.focus();await p.keyboard.down("Space");
  }
  assert.equal(requests.filter(d=>d.action==="vote").length,1);
  finish();
  await p.waitForFunction(()=>{const b=document.querySelector(".apps-host .ap-choice");
    return b.ariaPressed==="true"&&b.ariaDisabled==="false";
  });
  assert.ok(await choice.evaluate((el,prior)=>el===prior,held),"Acknowledgement keeps the same button");
  assert.ok(await hit(),"Release stays on the original choice");
  if(mode==="pointer")await p.mouse.up();else await p.keyboard.up("Space");
  await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  const votes=()=>requests.filter(d=>d.action==="vote");
  assert.equal(votes().length,1,"A pending press cannot authorize another vote");
  assert.equal(await options.first().getAttribute("aria-pressed"),"true");
  // A fresh click and a separate Space press still perform their exact actions.
  await choice.click();
  await p.waitForFunction(index=>document.querySelectorAll(".apps-host .ap-choice")[index].ariaPressed===String(index===1),index);
  assert.equal(votes().length,2);assert.equal(votes()[1].choice,index===0?null:1);
  assert.equal(votes()[1].stamp,"s2");assert.equal(votes()[1].event,39);
  await choice.press("Space");
  await p.waitForFunction(index=>document.querySelectorAll(".apps-host .ap-choice")[index].ariaPressed===String(index===0),index);
  assert.equal(votes().length,3);assert.equal(votes()[2].choice,index===0?0:null);
  assert.equal(new Set(votes().map(d=>d.request_id)).size,3);
  assert.deepEqual(writes,[]);
  assert.ok(!requests.some(d=>["call","share","respond","preferences"].includes(d.action)));
});

for(const [role,width] of [["participant",320],["participant",390],["viewer",880],["participant",1320]]){
  test("Authorized "+role+" app card, vote, thread and private draft at "+width,async t=>{
    const {p,pick,run,writes,requests}=await mount(t,{role,width});
    const main=p.locator(".ph-main");
    await main.locator(".ap-card").waitFor();await shot(p,"human-card-"+width);
    assert.equal(await main.locator(".ph-heading small").innerText(),"3 members · Studio channel");
    assert.equal(requests.filter(r=>r.action==="shared").length,0);
    await main.locator(".ap-open").click();await p.locator(".apps-host .ap-card").waitFor();
    await button(p,"Close Apps").click();await main.locator(".ap-choice").first().click();
    await main.locator('.ap-choice[aria-pressed="true"]').waitFor();
    assert.equal(requests.filter(r=>r.action==="vote").length,1);
    await main.locator(".ph-compose textarea").fill("An unsent idea.");
    await startParticipantThread(p,38);
    const draft=p.locator(".ph-side textarea");await draft.fill("Thread draft");
    await pick(".ph-side");await run();await button(p,"Share…").click();await button(p,"Share snapshot").waitFor();
    assert.deepEqual(requests.find(r=>r.action==="preview").destination,{thread:"group:8",root:38});
    await button(p,"Close Apps").click();assert.equal(await draft.inputValue(),"Thread draft");
    await p.locator(".ph-side .ph-head button").first().click();
    assert.equal(await main.locator("textarea").inputValue(),"An unsent idea.");
    assert.deepEqual(writes,[]);assert.ok(await fits(p));
  });
}

for(const dir of ["ltr","rtl"])test("Guest mast · brand, sign out and directory survive enlarged type and recovery "+dir,async t=>{
  const {p,human,writes}=await mount(t,{role:"participant",apps:false,width:1180,height:760});
  const brand=p.locator("header .brand"),logout=button(p,"Sign out");
  const sidebar=p.locator(".ph-sidebar"),name=sidebar.locator(".ph-identity strong"),first=sidebar.locator(".ph-nav").first();
  assert.equal(await brand.textContent(),"Syscoin Studio");
  assert.equal(await name.textContent(),human.name);
  const check=async()=>{
    await brand.focus();await nextAction(p);
    const state=await p.evaluate(()=>{
      const brand=document.querySelector("header .brand"),logout=document.querySelector("#logout");
      // Include the anonymous Syscoin text and nested Studio text, even when they escape the flex item.
      const pieces=el=>{
        const walk=document.createTreeWalker(el,NodeFilter.SHOW_TEXT),range=new Range(),boxes=[];
        for(let n;n=walk.nextNode();)if(n.data.trim()){
          range.selectNodeContents(n);
          boxes.push(...[...range.getClientRects()].filter(r=>r.width&&r.height));
        }
        return boxes;
      };
      const a=pieces(brand),b=pieces(logout),link=brand.getBoundingClientRect(),button=logout.getBoundingClientRect();
      const readable=(el,boxes)=>boxes.length&&boxes.every(r=>r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight&&
        el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));
      const apart=(r,s)=>r.right<=s.left||s.right<=r.left||r.bottom<=s.top||s.bottom<=r.top;
      return {brand:a.map(r=>r.toJSON()),logout:b.map(r=>r.toJSON()),height:document.querySelector("header").offsetHeight,
        focus:logout===document.activeElement,visible:readable(brand,a)&&readable(logout,b),
        separate:[link,...a].every(r=>[button,...b].every(s=>apart(r,s))),
        fits:document.documentElement.scrollWidth<=innerWidth};
    });
    assert.ok(state.focus&&state.visible&&state.separate&&state.fits,JSON.stringify(state));
    const reachable=el=>{
      const r=el.getBoundingClientRect();
      return r.width&&r.height&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    };
    await name.scrollIntoViewIfNeeded();assert.ok(await name.evaluate(reachable));
    await sidebar.getByRole("searchbox").focus();await nextAction(p);
    assert.ok(await first.evaluate(el=>el===document.activeElement)&&await first.evaluate(reachable));
    return state.height;
  };
  const ordinary=await check();
  await resizeViewport(p,1041,280);
  if(dir==="rtl")await p.emulateMedia({forcedColors:"active"});
  await p.evaluate(dir=>{
    document.documentElement.dir=dir;
    for(const el of document.querySelectorAll("header .brand,#logout")){
      el.style.fontSize=3*parseFloat(getComputedStyle(el).fontSize)+"px";
      el.style.fontFamily=dir==="rtl"?"monospace":"system-ui";
    }
  },dir);
  await check();
  await p.evaluate(()=>{
    document.documentElement.removeAttribute("dir");
    for(const el of document.querySelectorAll("header .brand,#logout"))el.style.fontFamily=el.style.fontSize="";
  });
  await p.emulateMedia({forcedColors:"none"});await resizeViewport(p,1180,760);
  assert.equal(await check(),ordinary);assert.deepEqual(writes,[]);
});

test("A participant can review personal access from a summary and go back to the snapshot",async t=>{
  const {p,requests,state,card,app,writes}=await mount(t,{role:"participant",width:320,height:690});
  app.enabled=false;
  for(const key of ["choices","choice","counts"])delete card[key];
  Object.assign(card,{mode:"snapshot",summary:"Build 735 passed.",can_enable:true});
  const draft=p.locator(".ph-main textarea");
  await draft.fill("I’ll check.");
  state.hook=body=>{
    if(body.action==="preferences"){
      assert.equal(body.enabled,true);
      assert.equal(body.from_event,card.event);
      app.enabled=true;
      delete card.can_enable;
      card.data={checks:24};card.stamp="s2";
      return {item:app};
    }
  };
  const before=requests.length;
  await p.locator(".ph-main .ap-open").click();
  await button(p,"Review app access").waitFor();
  await shot(p,"guest-summary-access-320");
  assert.deepEqual(requests.slice(before).map(d=>d.action),["shared"]);
  await button(p,"Review app access").click();
  await button(p,"Enable app").waitFor();
  assert.equal(requests.some(d=>["preferences","call","tools"].includes(d.action)),false);
  await button(p,"Enable app").click();
  await p.getByText(/Enabled for you/).waitFor();
  await shot(p,"guest-return-320");
  await button(p,"Back to snapshot").click();
  await p.locator(".apps-host").getByText("24",{exact:true}).waitFor();
  await shot(p,"guest-enabled-320");
  assert.equal(await button(p,"Review app access").count(),0);
  assert.equal(requests.filter(d=>d.action==="preferences").length,1);
  assert.equal(requests.some(d=>["tools","describe","call","share","vote"].includes(d.action)),false);
  assert.equal(await fits(p),true);
  await button(p,"Close Apps").click();
  assert.equal(await draft.inputValue(),"I’ll check.");
  assert.deepEqual(writes,[]);
});

for(const outcome of ["success","access changed","enabled elsewhere"])test("A lost Enable request waits for a manual retry and checks the current choice: "+outcome,async t=>{
  const {p,app,card,requests}=await mount(t,{role:"participant",width:320,height:568});
  app.enabled=false;
  const {counts,choices,choice}=card;
  for(const key of ["choices","choice","counts"])delete card[key];
  card.can_enable=true;
  await p.locator(".ph-main .ap-open").click();
  await button(p,"Review app access").click();
  const saves=[];
  let finish;
  const retry=new Promise(resolve=>{finish=resolve;});
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action!=="preferences")return route.fallback();
    saves.push(body);
    if(saves.length===1)return route.abort();
    await retry;
    if(outcome==="access changed")return route.fulfill({status:409,
      json:{error:"Reopen this conversation to check the message and audience."}});
    app.enabled=true;
    delete card.can_enable;
    Object.assign(card,{counts,choices,choice,data:{times:choices},stamp:"s2"});
    if(outcome==="enabled elsewhere")return route.fulfill({status:409,
      json:{error:"The workspace changed. Refresh before trying again."}});
    await route.fulfill({json:{item:app}});
  });
  await button(p,"Enable app").click();
  const notice=p.getByRole("status").filter({hasText:"This app is still off. Try again."});
  await notice.waitFor();
  await shot(p,"guest-enable-retry-320");
  assert.equal(saves.length,1);
  assert.equal(await fits(p),true);
  await button(p,"Enable app").click();
  try{
    await p.getByRole("status").filter({hasText:/saving/i}).waitFor();
    assert.equal(await notice.count(),0);
    assert.equal(await button(p,"Enable app").isDisabled(),true);
  }finally{finish();}
  if(outcome==="access changed"){
    await p.getByText("Reopen this conversation to check the message and audience.",{exact:true}).waitFor();
    assert.equal(app.enabled,false);
    await button(p,"Back to post").waitFor();
    await shot(p,"guest-enable-declined-320");
  }else{
    await button(p,"Back to poll").waitFor();
    const panel=p.locator(".apps-host");
    assert.match(await panel.innerText(),/Enabled for you/);
    assert.doesNotMatch(await panel.innerText(),/Off for you|Refresh before trying again/);
    if(outcome==="enabled elsewhere")await shot(p,"guest-enabled-elsewhere-320");
  }
  assert.equal(await button(p,"Enable app").count(),0);
  assert.equal(await notice.count(),0);
  assert.deepEqual(saves.map(body=>body.from_event),[card.event,card.event]);
  assert.equal(requests.some(d=>!["catalog","shared"].includes(d.action)),false);
});

test("Reviewing access to a live poll recovers a lost enable response without contacting the provider",async t=>{
  const {p,card,app,requests}=await mount(t,{role:"participant",width:390});
  app.enabled=false;
  const {counts,choices,choice}=card;
  for(const key of ["choices","choice","counts"])delete card[key];
  card.can_enable=true;
  await p.locator(".ph-main .ap-open").click();
  await button(p,"Review app access").click();
  await button(p,"Enable app").waitFor();
  const saves=[];
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action!=="preferences")return route.fallback();
    saves.push(body);app.enabled=true;delete card.can_enable;
    Object.assign(card,{counts,choices,choice,data:{times:choices},stamp:"s2"});
    return route.abort();
  });
  await button(p,"Enable app").click();
  await button(p,"Back to poll").click();
  await p.locator(".apps-host .ap-choice").first().waitFor();
  assert.equal(saves.length,1);
  assert.equal(saves[0].from_event,card.event);
  assert.equal(requests.some(d=>!["catalog","shared"].includes(d.action)),false);
});

for(const change of ["previous revision","different operation","removed post"]){
  test("Reviewing access to a "+change+" cannot prompt to enable its replacement",async t=>{
    const {p,requests,card,app}=await mount(t,{role:"participant"});
    app.enabled=false;
    for(const key of ["choices","choice","counts"])delete card[key];
    Object.assign(card,{mode:"snapshot",can_enable:true});
    await p.locator(".ph-main .ap-open").click();
    await button(p,"Review app access").waitFor();
    if(change==="previous revision")app.revision="r2";
    if(change==="different operation")delete card.can_enable;
    if(change==="removed post")card.event++;
    await button(p,"Review app access").click();
    await p.getByText("Access to this shared result has changed.",{exact:true}).waitFor();
    assert.equal(await button(p,"Enable app").count(),0);
    assert.equal(requests.some(d=>["preferences","tools","call"].includes(d.action)),false);
  });
}

for(const role of ["owner","participant"]){
  test("A late app access lookup leaves the "+role+" draft and caret alone",async t=>{
    const {p,dm,card,app,requests}=await mount(t,{role,width:1320});
    if(role==="owner")await dm();
    app.enabled=false;
    for(const key of ["choices","choice","counts"])delete card[key];
    Object.assign(card,{mode:"snapshot",can_enable:true});
    const area=role==="owner"?"#messages":".ph-main";
    const draft=p.locator(role==="owner"?"#draft":".ph-main textarea");
    await draft.fill("Do deploy.");
    let release;
    const wait=new Promise(done=>{release=done;});
    t.after(release);
    await p.route("**/api/studio?op=apps",async route=>{
      const body=route.request().postDataJSON();
      if(body.action==="catalog"&&body.query===app.id)await wait;
      return route.fallback();
    });
    await p.locator(area+" .ap-open").last().click();
    await button(p,"Review app access").click();
    await p.clock.fastForward(2300);
    await p.getByText("Still loading…",{exact:true}).waitFor();
    await draft.focus();await draft.evaluate(el=>el.setSelectionRange(2,2));
    await p.keyboard.type(" n");release();
    await button(p,"Enable app").waitFor();
    await p.keyboard.type("ot");
    assert.equal(await draft.inputValue(),"Do not deploy.");
    assert.equal(await draft.evaluate(el=>el===document.activeElement&&el.selectionStart),6);
    assert.equal(requests.some(d=>!["catalog","shared"].includes(d.action)),false);
  });
}

test("A human author label stays on one line in a narrow channel",async t=>{
  const {p,human,history}=await mount(t,{width:320,height:690});
  human.name="Sam Miller";
  history.at(-1).app_card.audience="#Infrastructure · 3 people";
  history.at(-1).app_card.destination={thread:"group:8",root:0};
  Object.assign(history.at(-2),{member_id:human.id,subject:"Human participant: "+human.name});
  await p.locator("#show-chats").tap();await p.locator('#chat-rail [data-thread="group:8"]').tap();
  const label=p.locator('#messages [data-message="38"] .message-head small');
  await label.waitFor();
  await shot(p,"human-name-320");
  assert.equal(await label.evaluate(el=>{
    const range=document.createRange();range.selectNodeContents(el);
    return range.getClientRects().length;
  }),1);
  assert.equal(await fits(p),true);
});

for(const role of ["owner","participant"])
test("Shared apps · one channel prefix with an exact destination in "+role+" chat and thread",async t=>{
  const owner=role==="owner";
  const {p,dm,requests,writes}=await mount(t,{role,width:owner?1180:320,channelTitles:["#Launch","Launch"]});
  if(owner){
    await dm();
    const room=p.locator('#chat-rail [data-thread="group:8"]');
    if(!await room.isVisible())await p.locator("#rail-toggle").click();
    await room.click();
  }
  const main=p.locator(owner?"#send":".ph-main");
  await main.locator("textarea").waitFor();
  assert.equal(await main.locator("textarea").getAttribute("placeholder"),"Message #Launch");
  for(const root of [0,38]){
    if(root){
      if(owner)await chooseMessageAction(p.locator('#messages [data-message="38"]'),"Reply in thread");
      else await startParticipantThread(p,38);
    }
    const pane=root?p.locator(owner?".discussion-compose":".ph-side"):main;
    await pane.locator("textarea:enabled").waitFor();
    await pane.locator(".apps-add").click();await p.locator(".apps-shared").click();
    const title=(root?"Thread in ":"")+"#Launch · Channel #8";
    await p.locator(".apps-host").getByText("Shared in this chat · "+title,{exact:true}).waitFor();
    await p.locator(".apps-host .ap-row").first().waitFor();
    assert.deepEqual(requests.filter(r=>r.action==="shared").at(-1).destination,{thread:"group:8",root});
    await button(p,"Close Apps").click();
  }
  assert.deepEqual(writes,[]);
});

test("An independent text-only DM keeps Apps separate from media and owner controls",async t=>{
  const {p,dm,writes,requests}=await mount(t,{previews:false});
  await dm();await p.locator("#send .apps-add").click();
  assert.equal(await p.locator(".apps-file").count(),0);
  assert.equal(await p.getAttribute("#draft","readonly"),null);
  await p.locator(".apps-shared").click();
  await p.locator(".apps-host .ap-row").first().waitFor();
  assert.deepEqual(requests.find(r=>r.action==="shared").destination,{thread:"owner:eng",root:0});
  assert.deepEqual(writes,[]);
});

for(const width of [320,1180])for(const place of ["root","reply"])
test("Thread cards · first read and private retry from the "+place+" at "+width,async t=>{
  const {p,dm,history,card,channel,human,requests,writes,state}=await mount(t,{width});
  signedPrivateCard(card,history);
  const inReply=place==="reply",root=inReply?38:39;
  card.destination={thread:"group:8",root:inReply?root:0};
  card.audience="#Infrastructure · 3 people";
  const first=history[root-1],items=inReply?[history.at(-1)]:[];
  if(inReply){
    first.discussion=items[0].discussion={root,count:1,latest:card.event,participants:["eng"],
      member_id:first.member_id,body:first.body,updated_at:items[0].created_at};
    items[0].reply={id:root,member_id:first.member_id,body:first.body};
  }
  await p.route("**/api/studio?op=conversation**",route=>{
    const q=new URL(route.request().url()).searchParams;
    if(!q.has("root"))return route.fallback();
    assert.equal(q.get("root"),String(root));
    return route.fulfill({json:{thread:"group:8",group:{...channel,members:["eng"],people:[human]},
      names:{[human.id]:human.name},root:first,items}});
  });
  const responses=()=>requests.filter(b=>b.action==="respond");
  state.hook=body=>body.action!=="respond"?undefined:responses().length===1?
    {error:"lost-receipt"}:{event:card.event,submitted:true};
  await dm();
  const channelLink=p.locator('#chat-rail [data-thread="group:8"]');
  if(!await channelLink.isVisible())await p.locator("#rail-toggle").click();
  await channelLink.click();
  const post=p.locator('#messages [data-message="'+root+'"]');
  if(inReply)await post.locator(".thread-summary").click();
  else await chooseMessageAction(post,"Reply in thread");
  const row=p.locator('.discussion-list [data-message="'+card.event+'"]');
  const choice=button(row,"Choose build");
  await choice.waitFor();
  if(width===320)await choice.tap();else await choice.press("Enter");
  const field=row.getByLabel("Build",{exact:true});
  assert.equal(await field.count(),1);await field.selectOption({label:"B"});
  const warnings=[];
  p.once("dialog",d=>{warnings.push(d.message());return d.dismiss();});
  await p.locator("#side-close").press("Enter");assert.equal(warnings.length,1);
  assert.equal(await field.evaluate(el=>el.selectedOptions[0].label),"B");
  assert.equal(responses().length,0);
  await button(row,"Send privately").click();
  await button(row,"Retry same response").press("Enter");
  await row.getByText("Sent privately.",{exact:true}).waitFor();
  const sent=responses();assert.equal(sent.length,2);assert.deepEqual(sent[0],sent[1]);
  assert.equal(sent[0].event,card.event);assert.equal(sent[0].stamp,card.stamp);
  assert.deepEqual(sent[0].values,{build:"B"});assert.deepEqual(writes,[]);
});

for(const newer of [false,true])
test("Thread cards · widening the reader "+(newer?"keeps a newer scroll":"restores the earlier reply")+" while a response is pending",async t=>{
  const {p,dm,history,card,channel,human,requests,writes,state}=await mount(t,{width:1180,height:760});
  signedPrivateCard(card,history);
  const root=history.at(-2),items=history.map((post,i)=>({...post,id:40+i}));
  delete history.at(-1).app_card;
  card.event=channel.latest=items.at(-1).id;
  card.destination={thread:"group:8",root:root.id};card.audience="#Infrastructure · 3 people";
  root.discussion={root:root.id,count:items.length,latest:card.event,participants:["eng"],updated_at:root.created_at,body:root.body,member_id:root.member_id};
  await p.route("**/api/studio?op=conversation**",route=>{
    if(!new URL(route.request().url()).searchParams.has("root"))return route.fallback();
    return route.fulfill({json:{thread:"group:8",group:{...channel,members:["eng"],people:[human]},
      names:{[human.id]:human.name},root,items}});
  });
  const receipt=Promise.withResolvers();
  state.hook=b=>b.action==="respond"?receipt.promise:undefined;
  t.after(()=>receipt.resolve({event:card.event,submitted:true}));
  await dm();await p.locator('#chat-rail [data-thread="group:8"]').click();
  await p.locator('#messages [data-message="'+root.id+'"] .thread-summary').click();
  const pane=p.locator(".discussion-list"),row=pane.locator('[data-message="'+card.event+'"]');
  await button(row,"Choose build").press("Enter");
  await row.getByLabel("Build",{exact:true}).selectOption({label:"B"});
  await button(row,"Send privately").press("Enter");
  const pending=row.getByText("Sending privately…",{exact:true});
  await pending.waitFor();
  const position=()=>pane.evaluate(box=>new Promise(resolve=>{
    const observer=new ResizeObserver(()=>{
      observer.disconnect();
      const edge=box.getBoundingClientRect().top;
      const first=[...box.children].find(r=>r.dataset.message&&r.getBoundingClientRect().bottom>edge);
      resolve({id:first.dataset.message,offset:first.getBoundingClientRect().top-edge,
        top:box.scrollTop,max:box.scrollHeight-box.clientHeight});
    });
    observer.observe(box);
  }));
  await position();
  await pane.evaluate(el=>el.scrollTop=el.scrollHeight-el.clientHeight-500);
  const before=await position();
  assert.ok(before.id!==String(card.event)&&before.top>0);
  await resizeViewport(p,930,640);
  const narrow=await position();
  assert.equal(narrow.id,before.id);
  // Scroll in the wider layout, before resize observers have run. The
  // previous offset no longer fits and the pending status is visible again.
  if(newer)await pane.evaluate(box=>{
    addEventListener("resize",()=>{
      const max=box.scrollHeight-box.clientHeight;
      box.scrollTop=max-84;
      box.dataset.chosen=String(box.scrollTop);
    },{once:true});
  });
  await resizeViewport(p,1180,760);
  const back=await position();
  assert.ok(narrow.top>back.max);
  if(newer){
    const chosen=Number(await pane.getAttribute("data-chosen"));
    assert.ok(Math.abs(chosen-(back.max-84))<=1);
    assert.ok(Math.abs(back.top-chosen)<=1,JSON.stringify({before,narrow,back,chosen}));
  }else{
    assert.equal(back.id,before.id);assert.ok(Math.abs(back.offset-before.offset)<=1);
  }
  assert.ok(await pending.evaluate(el=>el===document.activeElement));
  receipt.resolve({event:card.event,submitted:true});
  await row.getByText("Sent privately.",{exact:true}).waitFor();
  assert.equal((await position()).id,back.id);
  assert.equal(requests.filter(b=>b.action==="respond").length,1);
  assert.deepEqual(writes,[]);
});

test("Owner thread has a separate Apps destination and returns to the original thread",async t=>{
  const {p,dm,pick,run,requests,writes}=await mount(t);
  await dm();await p.locator('#chat-rail [data-thread="group:8"]').click();
  const row=p.locator('#messages [data-message="38"]');
  await chooseMessageAction(row,"Reply in thread");
  await p.locator(".discussion-list .discussion-root").waitFor();
  await p.locator("#discussion-draft").fill("Keep this thread draft");
  await pick(".discussion-compose");
  assert.ok(await p.locator(".apps-host").evaluate(el=>el.matches(":modal")));
  await run();await button(p,"Share…").click();await button(p,"Share snapshot").waitFor();
  assert.deepEqual(requests.find(r=>r.action==="preview").destination,{thread:"group:8",root:38});
  await button(p,"Close Apps").click();
  assert.equal(await p.inputValue("#discussion-draft"),"Keep this thread draft");
  assert.ok(await p.isVisible("#side-discussion"));assert.deepEqual(writes,[]);
});

for(const width of [320,1320])
test("Apps modal · reverse Tab cannot reach the chat behind the app at "+width,async t=>{
  const {p,dm,writes,requests}=await mount(t,{width});await dm();
  const draft=p.locator("#draft"),panel=p.locator(".apps-host");
  await draft.fill("Still drafting");await p.locator("#send .apps-add").press("Enter");
  await p.locator(".apps-result").first().press("Enter");
  await panel.locator(".ap-form input").first().fill("48");
  if(width===1320)await button(p,"Expand app").press("Enter");
  await p.waitForSelector(".apps-host:modal");
  for(let i=0;i<12;i++){
    await nextAction(p,true);
    const state=await panel.evaluate(root=>{
      const el=document.activeElement;
      return {inside:root.contains(el),departed:el===document.body&&!document.hasFocus(),name:el.ariaLabel||el.id||el.tagName};
    });
    if(state.departed){await nextAction(p);break;}
    assert.ok(state.inside,"Modal focus moved behind Apps to "+state.name);
  }
  assert.ok(await panel.evaluate(el=>el.contains(document.activeElement)));
  await button(p,"Back").press("Enter");await panel.waitFor({state:"hidden"});
  assert.ok(await touchTarget(p,"#send .apps-add:focus"));
  assert.equal(await draft.inputValue(),"Still drafting");assert.deepEqual(writes,[]);
  assert.ok(requests.every(r=>["catalog","tools","describe"].includes(r.action)));
});

for(const role of ["owner","participant"])
test("Apps dock · a newer chooser keeps its turn through resize for "+role,async t=>{
  const {p,dm,writes,requests}=await mount(t,{role});const owner=role==="owner";
  if(owner)await dm();
  const launch=p.locator((owner?"#send":".ph-main")+" .apps-add"),draft=p.locator(owner?"#draft":".ph-main textarea");
  const menu=p.locator(".apps-chooser"),field=p.locator(".apps-host .ap-form input").first();
  await draft.fill("Not sent");await launch.press("Enter");await menu.locator(".apps-result").first().press("Enter");
  await field.fill("735");await launch.press("Enter");
  const search=menu.locator("input");await search.fill("Build");await menu.locator(".apps-result").first().waitFor();
  await search.press("ArrowDown");await p.waitForSelector(".apps-result:focus");
  for(const width of owner?[390]:[390,1180]){
    await resizeViewport(p,width,580);
    assert.ok(await menu.evaluate(el=>el.contains(document.activeElement)));
    assert.ok(await touchTarget(p,".apps-result:focus"));
    await nextAction(p,true);assert.ok(await search.evaluate(el=>el===document.activeElement));
    await p.keyboard.press("ArrowDown");assert.ok(await touchTarget(p,".apps-result:focus"));
  }
  assert.equal(await search.inputValue(),"Build");
  await p.keyboard.press("Escape");await menu.waitFor({state:"hidden"});
  await p.waitForSelector(owner?".apps-host:modal":".apps-host[open]:not(:modal)");
  assert.equal(await field.inputValue(),"735");
  if(!owner)assert.ok(await launch.evaluate(el=>el===document.activeElement));
  await button(p,"Close Apps").press("Enter");
  assert.ok(await launch.evaluate(el=>el===document.activeElement));
  assert.equal(await draft.inputValue(),"Not sent");assert.deepEqual(writes,[]);
  assert.ok(requests.every(r=>["catalog","tools","describe"].includes(r.action)));
});

for(const role of ["owner","participant"])
test("A docked app leaves the "+role+" draft selection active on Escape",async t=>{
  const {p,dm,pick,writes,requests}=await mount(t,{role});
  const owner=role==="owner";if(owner)await dm();
  const draft=p.locator(owner?"#draft":".ph-main textarea");
  await draft.fill("Use red");await pick(owner?"#send":".ph-main");
  await p.waitForSelector(".apps-host[open]:not(:modal)");
  await draft.click();await p.keyboard.press("End");
  for(let i=0;i<3;i++)await p.keyboard.press("Shift+ArrowLeft");
  const selection=()=>draft.evaluate(el=>[el===document.activeElement,el.selectionStart,el.selectionEnd,el.selectionDirection]);
  assert.deepEqual(await selection(),[true,4,7,"backward"]);
  await p.keyboard.press("Escape");
  assert.deepEqual(await selection(),[true,4,7,"backward"]);
  await p.keyboard.type("blue");assert.equal(await draft.inputValue(),"Use blue");
  assert.ok(await p.isHidden(".apps-host"));assert.deepEqual(writes,[]);
  assert.ok(!requests.some(r=>["call","vote","share"].includes(r.action)));
});

test("A docked panel yields to newer typing, Escape leaves the quote and caret alone",async t=>{
  const {p,dm,pick,writes,state}=await mount(t);
  await dm();
  await chooseMessageAction(p.locator('#messages [data-message="38"]'),"Quote in chat");
  const draft=p.locator("#draft");await draft.fill("Do deploy.");
  await pick();await draft.focus();await draft.evaluate(el=>el.setSelectionRange(2,2));
  await p.keyboard.press("Escape");await p.keyboard.type(" not");
  assert.equal(await draft.inputValue(),"Do not deploy.");
  assert.ok(await p.isHidden(".apps-host")&&await p.isVisible("#quote"));
  let finish,started;
  const inFlight=new Promise(r=>{started=r;});
  state.hook=data=>data.action==="describe"&&new Promise(r=>{finish=r;started();});
  await p.locator("#send .apps-add").click();await p.locator(".apps-result").click();
  await inFlight;
  await draft.focus();await draft.evaluate(el=>el.setSelectionRange(el.value.length,el.value.length));
  await draft.pressSequentially(" Wait");
  assert.ok(finish);finish(null);await p.locator(".ap-form").waitFor();
  await p.keyboard.type(" for me.");
  assert.equal(await draft.inputValue(),"Do not deploy. Wait for me.");assert.deepEqual(writes,[]);
});

for(const role of ["owner","participant"]){
  test("Same app stamp needs no Apps requests, changes and withdrawal update "+role+" in place",async t=>{
    const {p,dm,card,channel,history,requests}=await mount(t,{role});
    if(role==="owner")await dm();
    const row=p.locator((role==="owner"?"#messages":".ph-main .ph-feed")+' [data-message="39"]');
    await row.locator(".ap-card").waitFor();
    await row.evaluate(el=>{window.savedPost=el;});
    const loaded=requests.length;
    const poll=p.waitForResponse(r=>r.url().includes(role==="owner"?"op=snapshot":"op=channel-list"));
    await p.clock.fastForward(6000);await poll;
    assert.equal(requests.length,loaded);
    card.counts=[4,3];channel.app_revision++;
    await p.clock.fastForward(6000);
    await row.locator(".ap-choice strong").filter({hasText:/^4$/}).waitFor();
    assert.ok(await row.evaluate(el=>window.savedPost===el));
    await row.locator(".ap-open").click();await p.locator(".apps-host .ap-card").waitFor();
    delete history.at(-1).app_card;channel.app_revision++;
    await p.clock.fastForward(6500);
    await p.getByText("This shared item is no longer available.").waitFor();
    await button(p,"Close Apps").click();
    assert.equal(await row.locator(".ap-card").count(),0);
    assert.match(await row.textContent(),/Shared an app result/);
  });
}

test("Older participant cards are rechecked on a policy change, even outside the newest page",async t=>{
  const {p,history,channel,requests}=await mount(t,{role:"participant",paged:true});
  await button(p,"Earlier messages").click();
  const row=p.locator('.ph-main [data-message="8"]');
  await row.locator(".ap-card").waitFor();
  assert.equal(requests.filter(r=>r.action==="shared").length,0);
  delete history[7].app_card;channel.app_revision++;
  await p.clock.fastForward(6000);
  await row.getByText("Shared an app result.",{exact:true}).waitFor();
  assert.deepEqual(requests.filter(r=>r.action==="shared").map(r=>r.events),[[8]]);
});

for(const opened of [false,true])for(const recovery of ["same snapshot","channel refresh","app revision","empty"])
test("Paged participant · shared batch 503 then "+recovery+(opened?" after opening Apps":" in chat"),async t=>{
  const {p,history,channel,requests,writes}=await mount(t,{role:"participant",paged:true,width:1180,height:760});
  const post=history[7],card=post.app_card,main=p.locator(".ph-main"),panel=p.locator(".apps-host");
  signedPrivateCard(card,[post]);card.audience="#Infrastructure · 3 people";
  const row=main.locator('[data-message="8"]'),draft=main.locator(".ph-compose textarea");
  await button(p,"Earlier messages").click();await button(row,"Choose build").waitFor();
  await draft.fill("Separate channel draft");
  if(opened){
    await button(row,"Open").click();await button(panel,"Choose build").waitFor();
    await button(p,"Close Apps").click();
  }

  // Fail only the retained-page batch. Apps detail reads omit the cursor.
  const batch=b=>b.action==="shared"&&b.events?.includes(8)&&"cursor" in b;
  let down=true,failures=0;
  await p.route("**/api/studio?op=apps",route=>{
    if(!down||!batch(route.request().postDataJSON()))return route.fallback();
    failures++;return route.fulfill({status:503,json:{error:"Unavailable"}});
  });
  const refresh=async marker=>{
    history[37].body=marker;
    if(down||recovery!=="same snapshot")channel.updated_at++;
    await p.clock.fastForward(6100);
    await main.locator('[data-message="38"]').getByText(marker,{exact:true}).waitFor();
    assert.equal(await draft.inputValue(),"Separate channel draft");
  };
  channel.app_revision++;await refresh("Page refreshed during outage.");
  assert.equal(failures,1);assert.equal(await row.locator(".ap-card").count(),0);

  down=false;
  if(recovery==="empty")delete post.app_card;
  if(recovery==="app revision"){channel.app_revision++;card.actions[0].label="Review revised build";}
  await refresh("Page refreshed after recovery.");
  assert.deepEqual(requests.filter(batch).map(b=>b.events),[[8]]);
  if(recovery==="empty"){
    await row.getByText(post.body,{exact:true}).waitFor();
    assert.equal(await row.locator(".ap-card").count(),0);
    assert.equal(await button(row,"Open").count(),0);
  }else{
    const label=card.actions[0].label;
    await button(row,label).waitFor();await button(row,"Open").click();
    await button(panel,label).click();await panel.getByLabel("Build",{exact:true}).waitFor();
    await button(p,"Close Apps").click();
  }
  assert.equal(await draft.inputValue(),"Separate channel draft");assert.deepEqual(writes,[]);
  assert.ok(requests.every(b=>["catalog","shared"].includes(b.action)));
});

test("Withdrawn feature closes loaded work and leaves chat plus the original media control usable",async t=>{
  const {p,dm,pick,user,history,writes}=await mount(t);
  await dm();await p.locator("#draft").fill("Still here");
  await pick();user.apps=false;delete history.at(-1).app_card;
  await p.clock.fastForward(5000);
  await p.locator(".apps-host").waitFor({state:"detached"});
  assert.ok(await p.isVisible("#attach"));
  assert.equal(await p.locator(".apps-nav,.apps-add,.ap-card").count(),0);
  assert.equal(await p.inputValue("#draft"),"Still here");assert.deepEqual(writes,[]);
});

test("Landscape picker, visible choice, full-screen panel and chat return",async t=>{
  const {p,dm,writes}=await mount(t,{width:568,height:320});
  await dm();await p.locator("#send .apps-add").click();
  await p.locator(".apps-result").waitFor();await shot(p,"landscape-picker");
  await p.locator(".apps-result").click();await p.locator(".ap-form").waitFor();
  await shot(p,"landscape-panel");assert.ok(await fits(p));
  await p.keyboard.press("Escape");assert.ok(await p.isVisible("#draft"));
  assert.deepEqual(writes,[]);
});

test("A current, archived and threaded room all count the owner and keep meaningful subjects",async t=>{
  const {p,dm,history,channel,human,card,writes}=await mount(t);
  await dm();card.destination={thread:"group:8",root:0};card.author=human.name;
  card.audience="Infrastructure · 3 members";
  Object.assign(history.at(-1),{member_id:human.id,subject:"Human participant: "+human.name});
  Object.assign(history.at(-2),{member_id:human.id,subject:"Deployment plan"});
  Object.assign(history.at(-3),{member_id:"eng",subject:"Human participant: Sam"});
  channel.status={archived:true,stale:true};
  await p.locator('#chat-rail [data-thread="group:8"]').click();
  const row=p.locator('#messages [data-message="39"]');
  await row.locator(".message-more").waitFor();
  assert.match(await p.innerText("#sector"),/^3 members · Stale · Archived$/);
  assert.equal(await row.locator(".message-head small").innerText(),"Human");
  assert.doesNotMatch(await row.innerText(),/Human participant:/);
  assert.match(await p.innerText('#messages [data-message="38"]'),/Deployment plan/);
  assert.match(await p.innerText('#messages [data-message="37"]'),/Human participant: Sam/);
  await shot(p,"owner-room");
  await chooseMessageAction(row,"Reply in thread");
  const root=p.locator(".discussion-list .discussion-root");
  assert.equal(await root.locator(".message-head small:not(.discussion-identity)").innerText(),"Human");
  assert.equal(await root.locator(".message-head .discussion-identity").innerText(),"Message #39");
  assert.doesNotMatch(await root.innerText(),/Human participant:/);
  assert.deepEqual(writes,[]);
});

test("Archived discussion preserves a former participant's name, time and exact root",async t=>{
  const {p,dm,history,channel,human,state,writes}=await mount(t);
  await dm();
  // Archive retires the invitation and projected app card. Owner history still resolves the author.
  delete state.people;
  channel.status={archived:true,restore_required:true,checkpoint:"shown"};
  const post=history.at(-1);
  delete post.app_card;
  Object.assign(post,{kind:"group",member_id:human.id,subject:"Human participant: "+human.name});
  await p.locator('#chat-rail [data-thread="group:8"]').click();
  const row=p.locator('#messages [data-message="39"]');
  await row.locator(".message-more").waitFor();
  assert.equal(await p.innerText("#sector"),"2 members · Archived");
  await chooseMessageAction(row,"Reply in thread");
  const root=p.locator('.discussion-list .discussion-root[data-message="39"]');
  const byline=root.locator(".message-byline");
  assert.equal(await byline.locator("strong").innerText(),human.name);
  assert.equal(await byline.locator("time").getAttribute("datetime"),new Date(post.created_at*1000).toISOString());
  assert.equal(await byline.locator("small:not(.discussion-identity)").innerText(),"Human");
  assert.equal(await byline.locator(".discussion-identity").innerText(),"Message #39");
  assert.equal(await root.locator(".ap-card").count(),0);
  assert.equal(await root.locator(".bubble").innerText(),post.body);
  assert.deepEqual(writes,[]);
});

test("The first projected card waits for its style and can be opened immediately",async t=>{
  let release;
  const styleGate=new Promise(resolve=>{release=resolve;});
  const {p,writes,requests}=await mount(t,{styleGate});
  const page=p.waitForResponse(r=>r.url().includes("op=messages"));
  await p.locator('#branches [data-member="eng"]').click();await page;
  assert.equal(await p.locator("#messages .ap-card").count(),0);
  assert.doesNotMatch(await p.innerText("#messages"),/Shared an app result/);
  release();
  await p.locator("#messages .ap-open").click();
  await p.locator(".apps-host .ap-card").waitFor();
  assert.equal(requests.filter(r=>r.action==="shared").length,1);
  assert.deepEqual(writes,[]);
});

for(const role of ["owner","participant"]){
  test("Missing optional assets leave only current, plain "+role+" summaries",async t=>{
    const summary="Build passed. <button>Run</button> https://qa.example.invalid";
    const {p,dm,channel,history,requests,writes}=await mount(t,{role,styleGate:"blocked",summary,paged:true});
    const participant=role==="participant";
    if(participant)await button(p,"Earlier messages").click();else await dm();
    const list=participant?".ph-main":"#messages";
    const last=p.locator(list+' [data-message="39"]');
    await last.getByText(summary,{exact:true}).waitFor();
    assert.equal(await last.locator(".apps-inline,.ap-card,a,p button").count(),0);
    assert.equal(await p.locator(".apps-nav,.apps-add").count(),0);
    const old=p.locator(list+' [data-message="8"]');
    await old.getByText("Earlier vote",{exact:true}).waitFor();
    delete history[7].app_card;delete history.at(-1).app_card;channel.app_revision++;
    await p.clock.fastForward(6000);
    await last.getByText("Shared an app result.",{exact:true}).waitFor();
    await old.getByText("Shared an app result.",{exact:true}).waitFor();
    assert.doesNotMatch(await p.innerText(list),/Build passed|Earlier vote/);
    assert.deepEqual(requests,[]);assert.deepEqual(writes,[]);
  });
}

for(const width of [320,390,1180])test("Composer · align app and mention icons across draft and recipient review at "+width,async t=>{
  const {p,channel,requests,writes}=await mount(t,{role:"participant",width,height:640});
  const box=p.locator(".ph-main .ph-box"),draft=box.locator("textarea");
  const compact=width<=750,add=button(box,compact?"Mentions and apps":"Use an app");
  const mention=button(box,"Mention an agent"),send=button(box,"Send message");
  const aligned=async()=>{
    const icons=[];
    if(compact)assert.ok(await mention.isHidden());
    for(const control of compact?[add]:[add,mention]){
      const geometry=await control.evaluate(el=>{
        const rect=el.getBoundingClientRect(),path=el.querySelector("svg path")?.getBoundingClientRect();
        return {w:rect.width,h:rect.height,center:rect.y+rect.height/2,
          x:path&&path.x+path.width/2,y:path&&path.y+path.height/2,left:rect.x};
      });
      if(width<500)assert.ok(geometry.w>=44&&geometry.h>=44,JSON.stringify(geometry));
      assert.ok(Math.abs(geometry.x-geometry.left-geometry.w/2)<.5&&Math.abs(geometry.y-geometry.center)<.5,JSON.stringify(geometry));
      icons.push(geometry.y);
    }
    if(!compact)assert.ok(Math.abs(icons[0]-icons[1])<.5,JSON.stringify(icons));
  };
  await add.waitFor();await aligned();
  const text="Notes after the exhibit before opening";
  await draft.fill(text);await aligned();
  channel.revision++;await p.clock.fastForward(6000);
  const confirm=button(p,"Confirm recipients");
  if(compact){
    const review=button(p,"Review");await review.waitFor();
    const bar=p.locator(".ph-main .ph-compose .ph-notice");
    assert.equal((await bar.boundingBox()).height,44);
    assert.equal(await confirm.count(),0);assert.ok(await send.isDisabled());
    assert.ok((await draft.boundingBox()).width>=width-146);
    await review.tap();
  }
  await confirm.waitFor();await aligned();
  assert.ok(await send.isDisabled());
  assert.match(await p.locator(".ph-main .ph-prompt").innerText(),compact?/^Who can see this/:/^Channel members changed\./);
  await confirm.click();await aligned();
  assert.ok(await send.isEnabled());assert.equal(await draft.inputValue(),text);
  assert.deepEqual(requests,[{action:"catalog"}]);assert.deepEqual(writes,[]);
});

test("A participant membership change retires a late form without sending the draft",async t=>{
  const {p,state,channel,requests,writes}=await mount(t,{role:"participant",width:390});
  let start,release;
  const requested=new Promise(resolve=>{start=resolve;});
  state.hook=data=>data.action==="describe"&&new Promise(r=>{start();release=r;});
  const draft=p.locator(".ph-main textarea");await draft.fill("Please check with me first.");
  await p.locator(".ph-main .apps-add").click();await p.locator(".apps-result").click();
  await requested;channel.revision++;channel.app_revision++;await p.clock.fastForward(6000);
  await button(p,"Review").click();
  await button(p,"Confirm recipients").waitFor();
  const answer=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON().action==="describe");
  release(null);await answer;await p.clock.fastForward(250);
  assert.equal(await draft.inputValue(),"Please check with me first.");
  assert.ok(await p.isHidden(".apps-host")&&await button(p,"Send message").isDisabled());
  assert.equal(requests.some(r=>r.action==="call"||r.action==="share"),false);assert.deepEqual(writes,[]);
});

test("A participant's mention menu dismisses before the docked app",async t=>{
  const {p,pick,writes}=await mount(t,{role:"participant"});
  await pick(".ph-main");
  const draft=p.locator(".ph-main textarea");await draft.focus();await p.keyboard.type("@Sa");
  await p.locator(".ph-choices .ph-selected").waitFor();
  await p.keyboard.press("Escape");
  assert.ok(await p.isHidden(".ph-choices")&&await p.isVisible(".apps-host"));
  await p.keyboard.press("Escape");
  assert.ok(await p.isHidden(".apps-host"));
  assert.equal(await draft.inputValue(),"@Sa");assert.deepEqual(writes,[]);
});

test("A late chooser search cannot replace a newer result, even with long labels",async t=>{
  const {p,dm,state,app,writes}=await mount(t,{width:320});
  await dm();
  let begin,release;
  const started=new Promise(r=>{begin=r;});
  state.hook=data=>{
    if(data.action!=="catalog")return;
    if(data.query==="previous")return new Promise(r=>{begin();release=r;});
    return {items:[{...app,name:"A new result "+"B".repeat(95),provider:"Organization "+"M".repeat(150)}],next:null};
  };
  await p.locator("#send .apps-add").click();
  const search=p.locator(".apps-chooser input[type=search]");
  await search.fill("previous");await p.clock.fastForward(140);await started;
  await search.fill("new");await p.clock.fastForward(140);
  await p.locator(".apps-result").filter({hasText:"A new result"}).waitFor();
  const response=p.waitForResponse(r=>r.url().includes("op=apps"));
  release({items:[app],next:null});await response;
  await p.clock.fastForward(200);
  assert.match(await p.innerText(".apps-result"),/^A new result/m);assert.ok(await fits(p));
  await shot(p,"chooser-long-320");
  await search.press("ArrowDown");await p.keyboard.press("Enter");
  await p.locator(".ap-form").waitFor();assert.deepEqual(writes,[]);
});

for(const role of ["owner","participant"])for(const width of [320,1320])for(const mode of ["same","removed","newer","clipped","failure","refocus","blur","query","superseded","dismiss","resize","pending wheel","pending wheel return","native Tab","native Shift+Tab"])test("Pass53 chooser passive exact keyboard "+role+" "+width+" "+mode,async t=>{
 const {p,dm,state,app,requests,writes,channel}=await mount(t,{role,width,height:mode.startsWith("pending wheel")?240:380});if(role==="owner")await dm();
 const items=[app,...Array.from({length:7},(_,i)=>({...app,id:"fixture-"+i,name:"App "+(i+1)}))];let gate;
 const hold=()=>{const started=Promise.withResolvers(),response=Promise.withResolvers();gate={started,response};return gate;};
 state.hook=d=>{
   if(d.action!=="catalog")return null;
   if(gate){const next=gate;gate=null;next.started.resolve(d);return next.response.promise;}
   return {items:d.query?[{...app,name:"New query result"}]:items,pins:[],next:null};
 };
 if(mode==="failure")await p.route("**/api/studio?op=apps",async route=>{
   const d=route.request().postDataJSON();if(!gate||d.action!=="catalog")return route.fallback();
   const next=gate;gate=null;requests.push(d);next.started.resolve(d);await next.response.promise;await route.fulfill({status:503,json:{error:"Synthetic catalog unavailable"}});
 });
 const selector=role==="owner"?"#send":".ph-main";const draft=p.locator(role==="owner"?"#draft":".ph-main textarea");await draft.fill("Unsent synthetic draft");
 await p.locator(selector+" .apps-add").press("Enter");const chooser=p.locator(".apps-chooser"),search=chooser.getByRole("searchbox"),list=chooser.locator(".apps-found"),rows=list.locator(".apps-result");await rows.nth(1).waitFor();
 await search.press("ArrowDown");await nextAction(p);assert.ok(await rows.nth(1).evaluate(el=>document.activeElement===el));await rows.nth(1).scrollIntoViewIfNeeded();
 const measure=()=>chooser.evaluate(e=>{const list=e.querySelector(".apps-found"),focus=document.activeElement,r=focus.getBoundingClientRect(),l=list?.getBoundingClientRect();return {focus:focus.id||focus.className||focus.tagName,activeText:focus.textContent?.slice(0,80),name:focus.querySelector("strong")?.textContent,query:e.querySelector("input")?.value,listY:list?.scrollTop,max:list?list.scrollHeight-list.clientHeight:0,menuY:e.scrollTop,menuMax:e.scrollHeight-e.clientHeight,open:e.open,full:!!l&&r.top>=Math.max(0,l.top)-1&&r.bottom<=Math.min(innerHeight,l.bottom)+1};});
 if(mode==="clipped"){
   const point=await list.evaluate(el=>{
     const r=el.getBoundingClientRect(),menu=el.closest("dialog").getBoundingClientRect();
     const left=Math.max(0,r.left,menu.left),right=Math.min(innerWidth,r.right,menu.right);
     const top=Math.max(0,r.top,menu.top),bottom=Math.min(innerHeight,r.bottom,menu.bottom);
     const x=(left+right)/2,y=(top+bottom)/2;
     if(!(right>left&&bottom>top&&el.contains(document.elementFromPoint(x,y))))return null;
     window.chooserNativeWheel=false;
     el.addEventListener("wheel",e=>{if(e.isTrusted)window.chooserNativeWheel=true;},{passive:true});
     return {x,y};
   });
   assert.ok(point,"The native wheel must hit the visible results scrollport");
   const session=browser.browserType().name()==="chromium"?await p.context().newCDPSession(p):null;
   const deadline=performance.now()+900;
   if(session){
     // A paced native mouse gesture avoids losing discrete events in Chromium.
     try{await session.send("Input.synthesizeScrollGesture",{...point,yDistance:-1000,speed:6000,gestureSourceType:"mouse"});}
     finally{await session.detach();}
   }else{
     await p.mouse.move(point.x,point.y);await p.mouse.wheel(0,1000);
   }
   const remaining=deadline-performance.now();
   assert.ok(remaining>0,"The native gesture must finish within the original settling window");
   await p.waitForFunction(()=>{const el=document.querySelector(".apps-found");return window.chooserNativeWheel&&el.scrollTop===el.scrollHeight-el.clientHeight;},null,{timeout:remaining});
 }

 const before=await measure();assert.equal(before.name,items[1].name);if(mode==="clipped")assert.ok(!before.full&&before.listY===before.max&&before.max>0,JSON.stringify(before));else assert.ok(before.full,JSON.stringify(before));
 const n=requests.filter(d=>d.action==="catalog").length,first=hold();channel.app_revision++;await p.clock.fastForward(6500);assert.deepEqual(await first.started.promise,{action:"catalog",query:""});const pending=await measure();assert.equal(await rows.count(),0);
 if(mode==="newer"||mode==="refocus"||mode==="blur"){
   await nextAction(p);assert.match((await measure()).focus,/apps-browse/);
   if(mode==="refocus"){await list.locator("small").click();assert.equal((await measure()).focus,"SMALL");}
   if(mode==="blur")await p.evaluate(()=>document.activeElement.blur());
 }
 if(mode==="query"){
   await search.fill("new query");await p.clock.fastForward(140);await rows.getByText("New query result",{exact:true}).waitFor();await search.evaluate(e=>e.setSelectionRange(2,5));
 }
 let second;
 if(mode==="superseded"){
   second=hold();channel.app_revision++;await p.clock.fastForward(6500);assert.deepEqual(await second.started.promise,{action:"catalog",query:""});assert.equal((await measure()).focus,"SMALL");
 }
 if(mode==="dismiss"){await p.keyboard.press("Escape");await chooser.waitFor({state:"hidden"});}
 if(mode.startsWith("native")){
   const trace=[];for(let i=0;i<12;i++){
     await p.keyboard.press(mode.slice(7));
     const sample=await chooser.evaluate(menu=>{
       const el=document.activeElement;
       return {active:el.id||el.className||el.tagName,hasFocus:document.hasFocus(),inside:menu.contains(el)};
     });
     trace.push(sample);
     if(!sample.hasFocus&&sample.active==="BODY")break;
     assert.ok(sample.inside,"Keyboard focus left the open chooser for "+sample.active);
   }
   console.log("CHOOSER_NATIVE_DEPARTURE",JSON.stringify({role,width,mode,trace}));assert.ok(trace.some(s=>!s.hasFocus&&s.active==="BODY"));
 }
 if(mode==="resize"){await p.setViewportSize({width:width===320?1320:320,height:340});await p.clock.fastForward(50);await p.waitForTimeout(80);}
 if(mode.startsWith("pending wheel")){
   const prior=await measure();assert.ok(prior.menuMax>2,JSON.stringify(prior));
   const point=()=>chooser.evaluate(e=>{
     const m=e.getBoundingClientRect(),top=Math.max(0,m.top+e.clientTop),bottom=Math.min(innerHeight,m.top+e.clientTop+e.clientHeight);
     for(const child of e.querySelectorAll("input,.apps-browse,.apps-shared")){
       const r=child.getBoundingClientRect(),x=r.x+r.width/2,y=(Math.max(top,r.top)+Math.min(bottom,r.bottom))/2;
       if(Math.min(bottom,r.bottom)>Math.max(top,r.top)+2&&child.contains(document.elementFromPoint(x,y)))return {x,y};
     }
   });
   const wheel=async(delta,target)=>{const q=await point();assert.ok(q);await p.mouse.move(q.x,q.y);await p.mouse.wheel(0,delta);for(let i=0;i<30;i++){await p.waitForTimeout(30);if(Math.abs((await measure()).menuY-target)<=1)break;}await p.waitForTimeout(50);};
   const target=prior.menuY===0?prior.menuMax:0;await wheel(target?1000:-1000,target);
   const away=await measure();assert.ok(Math.abs(away.menuY-prior.menuY)>2,JSON.stringify({prior,away}));
   if(mode.endsWith("return")){await wheel(prior.menuY-away.menuY,prior.menuY);assert.ok(Math.abs((await measure()).menuY-prior.menuY)<=1);}
 }
 const moved=await measure(),response=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON().action==="catalog");
 const result=mode==="removed"?items.filter(x=>x.id!==items[1].id):[items[2],{...items[1],name:"Renamed exact app"},items[0],...items.slice(3)];first.response.resolve({items:result,pins:[],next:null});await response;
 if(mode==="superseded"){
   await p.waitForTimeout(50);assert.equal(await rows.count(),0);assert.equal((await measure()).focus,"SMALL");
   const latest=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON().action==="catalog");second.response.resolve({items:result,pins:[],next:null});await latest;
 }
 if(mode==="failure")await chooser.getByRole("button",{name:"Couldn’t load apps. Try again"}).waitFor();else if(mode!=="dismiss")await rows.first().waitFor();
 const after=await measure();console.log("CHOOSER_FOCUS",JSON.stringify({role,width,mode,before,pending,moved,after,catalog:requests.filter(d=>d.action==="catalog").slice(n)}));
 assert.equal(requests.filter(d=>d.action==="catalog").length,n+(["superseded","query"].includes(mode)?2:1));assert.ok(requests.every(d=>["catalog","shared"].includes(d.action)));assert.deepEqual(writes,[]);assert.equal(await draft.inputValue(),"Unsent synthetic draft");
 assert.equal(pending.focus,"SMALL");assert.match(pending.activeText,/looking for apps/i);
 if(mode==="dismiss"){assert.ok(!after.open);assert.equal(after.focus,moved.focus);}
 else assert.ok(after.open);
 if(["same","superseded","clipped","resize","pending wheel","pending wheel return"].includes(mode))assert.equal(after.name,"Renamed exact app");
 if(["same","superseded","resize"].includes(mode))assert.ok(after.full,JSON.stringify(after));
 if(mode==="clipped")assert.equal(after.listY,before.listY);
 if(mode.startsWith("pending wheel"))assert.equal(after.menuY,moved.menuY);
 if(["removed","failure","refocus","query"].includes(mode))assert.equal(after.focus,"INPUT");
 if(mode==="newer")assert.match(after.focus,/apps-browse/);
 if(mode==="blur")assert.equal(after.focus,"BODY");
 if(mode.startsWith("native"))assert.deepEqual(await p.evaluate(()=>[document.activeElement.tagName,document.hasFocus()]),["BODY",false]);
 if(role==="owner"&&mode==="native Shift+Tab"){
   // Dismissing the nested dialog must make the original chat usable again.
   await p.keyboard.press("Escape");await chooser.waitFor({state:"hidden"});
   const sends=[];
   await p.route("**/api/studio?op=message",async route=>{
     sends.push(route.request().postDataJSON().body);
     await route.fulfill({status:503,json:{error:"Synthetic offline refusal"}});
   });
   const receipt=p.waitForResponse(r=>r.url().includes("op=message")&&r.request().method()==="POST");
   await p.locator("#post").focus();await p.keyboard.press("Enter");await receipt;
   assert.deepEqual(sends,["Unsent synthetic draft"]);assert.deepEqual(writes,[]);
 }
 if(mode==="query")assert.deepEqual(await search.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd]),["new query",2,5]);
});

test("A phone keyboard and a return to desktop keep the app form and chat draft intact",async t=>{
  const {p,dm,pick,writes}=await mount(t);
  await dm();await p.locator("#draft").fill("Save as a draft");await pick();
  const input=p.locator(".ap-form input").first();
  await input.fill("7719");await input.evaluate(el=>el.setSelectionRange(1,3));
  await p.setViewportSize({width:390,height:844});
  await p.locator(".apps-host:modal").waitFor();
  await p.evaluate(()=>{
    Object.defineProperties(visualViewport,{height:{configurable:true,value:384},offsetTop:{configurable:true,value:36}});
    visualViewport.dispatchEvent(new Event("resize"));
  });
  const run=await button(p,"Run privately").boundingBox();
  assert.ok(run&&run.y>=36&&run.y+run.height<=420,JSON.stringify(run));
  const visible=()=>input.evaluate(field=>{
    const box=field.getBoundingClientRect(),area=field.closest(".ap-scroll").getBoundingClientRect();
    return box.top>=area.top&&box.bottom<=area.bottom&&document.activeElement===field;
  });
  assert.ok(await visible());
  await shot(p,"keyboard-height");
  await p.evaluate(()=>{delete visualViewport.height;delete visualViewport.offsetTop;});
  await p.setViewportSize({width:568,height:320});
  await p.waitForFunction(()=>document.querySelector(".apps-host").clientHeight===320);
  await p.clock.fastForward(100);
  assert.ok(await visible());
  await shot(p,"keyboard-landscape");
  await p.setViewportSize({width:1320,height:846});await p.locator("#detail>.apps-host[open]").waitFor();
  assert.deepEqual(await input.evaluate(el=>[el.value,el.selectionStart,el.selectionEnd]),["7719",1,3]);
  await button(p,"Close Apps").click();
  assert.equal(await p.inputValue("#draft"),"Save as a draft");
  assert.deepEqual(writes,[]);
});

for(const close of [false,true])test("A detail vote interrupted after opening a thread recovers inline, close first "+close,async t=>{
  const {p,writes}=await mount(t,{role:"participant",width:1320});
  let start,release;
  const ready=new Promise(r=>start=r),waiting=new Promise(r=>release=r),attempts=[];
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action!=="vote")return route.fallback();
    attempts.push(body);
    if(attempts.length>1)return route.fallback();
    start();await waiting;await route.abort();
  });
  const channel=p.locator(".ph-main");
  await channel.locator(".ap-open").click();
  await p.locator(".apps-host .ap-choice").first().click();await ready;
  if(close)await button(p,"Close Apps").click();
  await startParticipantThread(p,38);
  const draft=p.locator(".ph-side textarea");
  await draft.fill("Please");
  const lost=p.waitForEvent("requestfailed",r=>r.url().includes("op=apps"));
  release();await lost;
  const retry=channel.getByText("Retry same vote");
  await retry.waitFor({state:"attached"});
  await p.keyboard.type(" hold");assert.equal(await draft.inputValue(),"Please hold");
  await p.locator(".ph-side .ph-head button").first().click();
  await retry.click();await channel.locator('.ap-choice[aria-pressed="true"]').waitFor();
  assert.equal(attempts.length,2);assert.deepEqual(attempts[0],attempts[1]);
  assert.deepEqual(writes,[]);
});

for(const role of ["owner","participant"])for(const removed of [false,true])
test("Late app loading observes the first "+(removed?"withdrawal":"tally")+" in an open "+role+" card",async t=>{
  let release;
  const styleGate=new Promise(done=>{release=done;});
  const {p,history,channel,card,requests,writes}=await mount(t,{role,styleGate});
  if(role==="owner"){
    const read=p.waitForResponse(r=>r.url().includes("op=messages"));
    await p.locator('#branches [data-member="eng"]').click();await read;
  }
  const main=p.locator(role==="owner"?"#messages":".ph-main"),detail=p.locator(".apps-host");
  release();
  await main.locator(".ap-open").click();
  await detail.locator(".ap-card").waitFor();
  assert.equal(requests.filter(r=>r.action==="shared").length,1);
  if(removed)delete history.at(-1).app_card;
  else card.counts=[3,2];
  channel.app_revision++;
  await p.clock.fastForward(6000);
  if(removed){
    await detail.getByText("This shared item is no longer available.").waitFor();
    await main.locator(".ap-card").waitFor({state:"detached"});
    assert.equal(await p.locator(".ap-choice").count(),0);
  }else for(const panel of [main,detail]){
    await panel.locator(".ap-choice strong").filter({hasText:/^3$/}).waitFor();
    assert.deepEqual(await panel.locator(".ap-choice strong").allTextContents(),["3","2"]);
  }
  assert.equal(requests.filter(r=>r.action==="shared").length,2);
  assert.deepEqual(writes,[]);
});

for(const [width,loss] of [[320,"first save"],[390,"none"],[1320,"catalog"]]){
  test("A removed app grant offers Back to post after 409 at "+width,async t=>{
    const {p,app,card,requests,writes}=await mount(t,{role:"participant",width,height:width<600?480:680});
    app.enabled=false;
    for(const key of ["choices","choice","counts"])delete card[key];
    card.can_enable=true;
    const panel=p.locator(".apps-host");
    const draft=p.locator(".ph-main textarea");await draft.fill("Keep this draft");
    const press=b=>width<600?b.tap():b.click();
    await press(p.locator(".ph-main .ap-open"));
    await press(button(p,"Review app access"));
    await button(p,"Enable app").waitFor();
    const refusal="Reopen this conversation to check the message and audience.";
    const saves=[];
    let reads=0;
    await p.route("**/api/studio?op=apps",async route=>{
      const body=route.request().postDataJSON();
      if(body.action==="preferences"){
        saves.push(body);
        if(loss==="first save"&&saves.length===1)return route.abort();
        delete card.can_enable;
        return route.fulfill({status:409,json:{error:refusal}});
      }
      if(body.action==="catalog"&&!card.can_enable&&body.query===app.id){
        if(++reads===1&&loss==="catalog")return route.fulfill({status:503,json:{error:"Offline"}});
        return route.fulfill({json:{items:[],pins:[],next:null}});
      }
      return route.fallback();
    });
    await press(button(p,"Enable app"));
    if(loss==="first save"){
      await panel.getByText("This app is still off. Try again.",{exact:true}).waitFor();
      assert.equal(saves.length,1);
      await press(button(p,"Enable app"));
    }
    if(loss==="catalog"){
      await button(p,"Try again").waitFor();
      assert.equal(await button(p,"Back to post").count(),0);
      await press(button(p,"Try again"));
    }
    const back=button(p,"Back to post");
    await back.waitFor();
    assert.deepEqual(await panel.getByRole("status").allInnerTexts(),[refusal]);
    assert.doesNotMatch(await panel.innerText(),/Try again|Enable app|Off for you|Enabled for you/i);
    assert.equal(await fits(p),true);
    assert.ok(await back.evaluate(b=>{
      const r=b.getBoundingClientRect();
      return b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    }));
    await press(back);
    await panel.locator(".ap-card").waitFor();
    assert.doesNotMatch(await panel.innerText(),/Review app access|Open app privately|Monday|Thursday/);
    assert.equal(reads,loss==="catalog"?2:1);
    assert.deepEqual(saves,Array(loss==="first save"?2:1).fill({
      action:"preferences",app:app.id,revision:app.revision,enabled:true,from_event:card.event}));
    assert.ok(requests.every(r=>["catalog","shared"].includes(r.action)));
    await press(button(p,"Close Apps"));
    assert.equal(await draft.inputValue(),"Keep this draft");
    assert.deepEqual(writes,[]);
  });
}

for(const mode of ["visible","reading earlier posts","newer draft focus"])
test("Private response · empty Apps read retires the inline editor · "+mode,async t=>{
  const {p,dm,card,history,state,requests,writes}=await mount(t,{width:1180,height:760});
  signedPrivateCard(card,history);delete card.actions[0].inputSchema.properties.build.enum;
  await dm();
  const messages=p.locator("#messages"),row=messages.locator('[data-message="39"]'),draft=p.locator("#draft");
  const field=row.getByLabel("Build",{exact:true}),text="Separate chat draft",fallback=history.at(-1).body;
  await draft.fill(text);await button(row,"Choose build").click();await field.fill("Private answer");
  const held=Promise.withResolvers();t.after(()=>held.resolve({items:[],next:null}));
  state.hook=b=>b.action==="shared"?held.promise:undefined;
  const read=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action==="shared");
  await button(row,"Open").click();await read;await p.locator(".apps-host[open]:not(:modal)").waitFor();
  const visible=async el=>{
    const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect();
    return el===document.activeElement&&elementPlacement(el)?.full&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  };
  await field.click();assert.ok(await field.evaluate(visible));
  if(mode==="reading earlier posts"){
    await messages.hover();await p.mouse.wheel(0,-10000);
    await p.waitForFunction(()=>document.querySelector("#messages").scrollTop===0);
    assert.ok(await field.evaluate(el=>el===document.activeElement&&el.getBoundingClientRect().top>=el.closest("#messages").getBoundingClientRect().bottom));
  }else if(mode==="newer draft focus"){
    await draft.focus();await draft.evaluate(el=>el.setSelectionRange(2,8,"backward"));
  }
  held.resolve({items:[],next:null});
  await p.locator(".apps-host").getByText("This shared item is no longer available.",{exact:true}).waitFor();
  await row.getByText(fallback,{exact:true}).waitFor({state:"attached"});
  assert.equal(await row.locator(".ap-card,input").count(),0);
  if(mode==="newer draft focus"){
    assert.deepEqual(await draft.evaluate(el=>[el===document.activeElement,el.selectionStart,el.selectionEnd,el.selectionDirection]),[true,2,8,"backward"]);
  }else{
    assert.ok(await row.evaluate((el,text)=>el.contains(document.activeElement)&&document.activeElement.textContent.includes(text),fallback));
    if(mode==="visible")assert.ok(await p.locator(":focus").evaluate(visible));
    else assert.equal(await messages.evaluate(el=>el.scrollTop),0);
  }
  assert.equal(await draft.inputValue(),text);assert.deepEqual(writes,[]);
  assert.ok(requests.every(b=>["catalog","shared"].includes(b.action)));
});

function signedPrivateCard(card,history){
  Object.assign(card,{app:"",mode:"interactive",revision:"immutable-card",stamp:"signed-private-card",
    name:"Choose build",summary:"Which build should I review?",author:"Sam",receiver:"eng",
    data:{columns:["Build","State"],rows:[["A","Ready"],["B","Waiting"]]},
    choices:undefined,counts:undefined,choice:undefined,can_respond:true,audience:"Private · Owner and Sam",
    actions:[{id:"choose",label:"Choose build",inputSchema:{type:"object",properties:{
      build:{type:"string",title:"Build",enum:["A","B"]}},required:["build"],additionalProperties:false}}]});
  history.at(-1).body="Shared an interactive message.";
}
for(const [role,width,other] of [["owner",1180,false],["owner",320,true],["participant",1180,false],["participant",390,true]])
test("Private response · exit with an inline answer and "+(other?"a chat draft":"no chat draft")+" · "+role+" "+width,async t=>{
  const {p,dm,card,history,channel,writes,requests}=await mount(t,{role,width});
  const owner=role==="owner",row=p.locator((owner?"#messages":".ph-main .ph-feed")+' [data-message="39"]');
  const draft=p.locator(owner?"#draft":".ph-main textarea"),answer=row.getByLabel("Build",{exact:true});
  if(!owner)await row.locator(".ap-card").waitFor();
  signedPrivateCard(card,history);delete card.actions[0].inputSchema.properties.build.enum;
  if(owner)await dm();
  else{card.audience="#Infrastructure · 3 people";channel.app_revision++;await p.clock.fastForward(6100);}
  if(other)await draft.fill("Separate message");
  await button(row,"Choose build").press("Enter");await answer.fill("Review on Monday");
  const warnings=[];let discard=false;
  p.on("dialog",d=>{warnings.push(d.message());return discard?d.accept():d.dismiss();});
  await p.route("**/api/studio?op=logout",route=>{
    writes.push("logout");return route.fulfill({status:503,json:{error:"Sign-out unavailable"}});
  });
  async function exit(){
    if(owner)return p.keyboard.press("Escape");
    const logout=button(p,"Sign out"),back=button(p,"Back to workspace");
    if(!await logout.isVisible())await button(p,"Workspace").press("Enter");
    await logout.focus();assert.ok(await logout.evaluate(el=>el===document.activeElement));
    await p.keyboard.press("Enter");
    if(await back.isVisible())await back.press("Enter");
  }
  await Promise.all([p.waitForEvent("dialog"),exit()]);
  assert.equal(warnings.length,1);assert.match(warnings[0],owner?/private response/:/sign out/);
  assert.equal(await answer.inputValue(),"Review on Monday");
  assert.equal(await draft.inputValue(),other?"Separate message":"");assert.deepEqual(writes,[]);
  if(owner){
    discard=true;
    await p.locator("#close").press("Enter");await p.locator("#detail").waitFor({state:"hidden"});
    assert.equal(warnings.length,2);await dm();await button(row,"Choose build").press("Enter");
    assert.equal(await answer.inputValue(),"");assert.equal(await draft.inputValue(),other?"Separate message":"");
    await exit();await p.locator("#detail").waitFor({state:"hidden"});assert.equal(warnings.length,2);
  }else{
    await button(row,"Cancel").press("Enter");
    if(other){
      await exit();assert.equal(warnings.length,2);assert.deepEqual(writes,[]);
      await draft.fill("");
    }
    await exit();await p.getByText("Sign-out unconfirmed",{exact:true}).waitFor();
    assert.equal(warnings.length,other?2:1);assert.deepEqual(writes,["logout"]);
  }
  assert.ok(requests.every(r=>["catalog","shared"].includes(r.action)));
});

for(const width of [320,1180])test("Private response · exit protects each copy until canceled or sent at "+width,async t=>{
  const {p,dm,card,history,state,requests,writes}=await mount(t,{width});
  signedPrivateCard(card,history);await dm();
  const row=p.locator('#messages [data-message="39"]'),panel=p.locator(".apps-host"),warnings=[];
  const field=scope=>scope.getByLabel("Build",{exact:true});
  await button(row,"Choose build").press("Enter");await field(row).selectOption({label:"A"});
  await button(row,"Open").press("Enter");await button(panel,"Choose build").press("Enter");
  await field(panel).selectOption({label:"B"});
  p.on("dialog",d=>{warnings.push(d.message());return d.dismiss();});
  await button(panel,"Close Apps").press("Enter");
  assert.equal(warnings.length,1);assert.equal(await field(panel).evaluate(el=>el.selectedOptions[0].label),"B");
  state.hook=body=>body.action==="respond"?{event:card.event,submitted:true}:undefined;
  await button(panel,"Send privately").press("Enter");await panel.getByText("Sent privately.",{exact:true}).waitFor();
  await p.keyboard.press("Escape");await panel.waitFor({state:"hidden"});assert.equal(warnings.length,1);
  await p.locator("#close").press("Enter");assert.equal(warnings.length,2);
  assert.equal(await field(row).evaluate(el=>el.selectedOptions[0].label),"A");
  await button(row,"Cancel").press("Enter");await p.locator("#close").press("Enter");
  await p.locator("#detail").waitFor({state:"hidden"});assert.equal(warnings.length,2);
  assert.deepEqual(requests.filter(r=>r.action==="respond").map(r=>r.values),[{build:"B"}]);assert.deepEqual(writes,[]);
});

test("Private response · navigation protects the owner log before paging",async t=>{
  const {p,dm,card,history,requests,writes}=await mount(t,{width:1180,paged:true});
  signedPrivateCard(card,history);delete card.actions[0].inputSchema.properties.build.enum;
  card.destination={thread:"group:8",root:0};card.audience="#Infrastructure · 3 people";
  await dm();
  const channel=p.locator('#chat-rail [data-thread="group:8"]');
  if(!await channel.isVisible())await p.locator("#rail-toggle").click();
  await channel.click();
  const row=p.locator('#messages [data-message="39"]'),field=row.getByLabel("Build",{exact:true});
  const earlier=p.locator("#older"),latest=p.locator("#latest"),warnings=[];
  let accept=false;
  p.on("dialog",d=>{warnings.push(d.message());return accept?d.accept():d.dismiss();});
  await button(row,"Choose build").click();await field.fill("Monday");
  await earlier.click();
  assert.deepEqual(warnings,["Discard unsent private responses?"]);
  assert.equal(await field.inputValue(),"Monday");assert.equal(await latest.isVisible(),false);
  accept=true;await earlier.click();await p.locator('#messages [data-message="8"]').waitFor();
  await latest.click();await button(row,"Choose build").click();
  assert.equal(await field.inputValue(),"");
  await earlier.click();await p.locator('#messages [data-message="8"]').waitFor();
  assert.equal(warnings.length,2);
  assert.ok(requests.every(r=>["catalog","shared"].includes(r.action)));assert.deepEqual(writes,[]);
});

for(const [full,width] of [[false,320],[true,1180]])
test("Private response · cleared default · "+(full?"Apps":"inline")+" at "+width,async t=>{
  const {p,dm,card,history,state,requests,writes}=await mount(t,{width});
  signedPrivateCard(card,history);
  card.actions[0].inputSchema.properties.build={type:"string",title:"Build",default:"Monday"};
  await dm();
  const row=p.locator('#messages [data-message="39"]'),scope=full?p.locator(".apps-host"):row;
  const field=scope.getByLabel("Build",{exact:true}),warnings=[];
  const close=()=>full?button(scope,"Close Apps").press("Enter"):p.locator("#close").press("Enter");
  p.on("dialog",d=>{warnings.push(d.message());return d.dismiss();});
  if(full)await button(row,"Open").press("Enter");
  await button(scope,"Choose build").press("Enter");assert.equal(await field.inputValue(),"Monday");
  await field.fill("");await close();
  assert.equal(warnings.length,1);assert.equal(await field.inputValue(),"");
  if(full){
    state.hook=body=>body.action==="respond"?{event:card.event,submitted:true}:undefined;
    await button(scope,"Send privately").press("Enter");await scope.getByText("Sent privately.",{exact:true}).waitFor();
    assert.deepEqual(requests.filter(r=>r.action==="respond").map(r=>r.values),[{build:""}]);
  }else{
    await button(scope,"Cancel").press("Enter");
    await button(scope,"Choose build").press("Enter");assert.equal(await field.inputValue(),"Monday");
    assert.ok(requests.every(r=>["catalog","shared"].includes(r.action)));
  }
  await close();await (full?scope:p.locator("#detail")).waitFor({state:"hidden"});
  assert.equal(warnings.length,1);assert.deepEqual(writes,[]);
});

async function ownerPrivateThread(t,width,preset,{beforeChat,channelDraft="Channel draft"}={}){
  const data=await mount(t,{width,height:760}),{p,dm,history,channel,human,card}=data;
  signedPrivateCard(card,history);delete card.actions[0].inputSchema.properties.build.enum;
  if(preset!==undefined)card.actions[0].inputSchema.properties.build.default=preset;
  card.destination={thread:"group:8",root:0};card.audience="#Infrastructure · 3 people";
  const reads=[],warnings=[],posts=[],state={};
  p.on("dialog",d=>{warnings.push(d.message());return state.accept?d.accept():d.dismiss();});
  await p.route("**/api/studio?op=conversation**",route=>{
    const q=new URL(route.request().url()).searchParams;
    if(!q.has("root"))return route.fallback();
    const before=q.get("before");reads.push(before);
    if(state.fail){state.fail=false;return route.fulfill({status:503,json:{error:"Unavailable"}});}
    const root=history.at(-1),item={...history[16],id:before?40:41,body:before?"Earlier":"Latest",
      reply:{id:root.id,member_id:root.member_id,body:root.body}};
    return route.fulfill({json:{thread:"group:8",group:{...channel,members:["eng"],people:[human]},
      names:{[human.id]:human.name,...state.names},root,items:[item],before:before?null:41}});
  });
  await p.route("**/api/studio?op=group-message",route=>{
    posts.push(route.request().postDataJSON());return route.fulfill({json:{event_id:42}});
  });
  await beforeChat?.(data);
  await dm();
  const room=p.locator('#chat-rail [data-thread="group:8"]');
  if(!await room.isVisible())await p.locator("#rail-toggle").click();
  await room.click();if(channelDraft)await p.fill("#draft",channelDraft);
  const source=p.locator('#messages [data-message="39"]');
  await chooseMessageAction(source,"Reply in thread");
  const log=p.locator(".discussion-list"),row=log.locator('[data-message="39"]');
  const choice=button(row,"Choose build"),field=row.getByLabel("Build",{exact:true});
  await choice.waitFor();
  return {...data,source,state,reads,warnings,posts,log,field,choice,reply:p.locator("#discussion-draft")};
}

for(const [width,reload] of [[1180,false],[390,true]])
test("Private response · unchanged answer refusal · "+(reload?"thread reload":"byline redraw"),async t=>{
  const {p,log,state,choice,field,warnings,posts,writes}=await ownerPrivateThread(t,width);
  const root=log.locator('[data-message="39"]'),reason=root.getByText("Check this answer.",{exact:true});
  const attempts=[];
  await p.route("**/api/studio?op=apps",route=>{
    const data=route.request().postDataJSON();
    if(data.action!=="respond")return route.fallback();
    attempts.push(data);
    return attempts.length===1?route.fulfill({status:reload?400:422,json:{error:"Check this answer."}}):
      route.fulfill({json:{event:data.event,submitted:true}});
  });
  await choice.click();assert.equal(await field.inputValue(),"");
  if(reload){await field.fill("Friday");await field.fill("");}
  await button(root,"Send privately").press("Enter");await reason.waitFor();
  const prior=await root.elementHandle();
  if(reload)state.fail=true;
  else state.names={eng:"Sam Rivera"};
  await p.clock.fastForward(9000);
  await p.waitForFunction(el=>!el.isConnected,prior);
  if(reload)await button(log,"Reload thread").press("Enter");
  await reason.waitFor();assert.equal(await field.inputValue(),"");
  assert.equal(attempts.length,1);assert.deepEqual(attempts[0].values,{build:""});
  if(reload){
    await button(log,"Earlier replies").press("Enter");await log.locator('[data-message="40"]').waitFor();
    assert.equal(await field.count(),0);assert.equal(await reason.count(),0);
  }else{
    await field.fill("Tuesday");await button(root,"Send privately").press("Enter");
    await root.getByText("Sent privately.",{exact:true}).waitFor();
    assert.equal(attempts.length,2);assert.notEqual(attempts[0].request_id,attempts[1].request_id);
    assert.deepEqual(attempts[1].values,{build:"Tuesday"});assert.equal(await reason.count(),0);
  }
  assert.deepEqual(warnings,[]);assert.deepEqual(posts,[]);assert.deepEqual(writes,[]);
});

test("Private response · cleared default · thread retry and undo",async t=>{
  const {p,log,state,field,choice,reads,warnings,posts,requests,writes}=await ownerPrivateThread(t,390,"Monday");
  const earlier=button(log,"Earlier replies");
  await choice.click();assert.equal(await field.inputValue(),"Monday");await field.fill("");
  state.fail=true;await p.clock.fastForward(9000);
  await button(log,"Reload thread").press("Enter");await choice.waitFor();
  assert.equal(await field.inputValue(),"");assert.deepEqual(warnings,[]);
  const count=reads.length;await earlier.press("Enter");
  assert.equal(reads.length,count);assert.equal(await field.inputValue(),"");assert.equal(warnings.length,1);
  await field.fill("Monday");await earlier.press("Enter");await log.locator('[data-message="40"]').waitFor();
  assert.equal(warnings.length,1);assert.deepEqual(posts,[]);assert.deepEqual(writes,[]);
  assert.ok(requests.every(r=>["catalog","shared"].includes(r.action)));
});

for(const [width,mode] of [[390,"while offline"],[1180,"after reload"],[390,"retry from chat"]])
test("Private response · thread delayed refusal · "+mode,async t=>{
  // A narrow thread occupies the whole chat. Use the wide layout when
  // interacting with its sibling, and the target width for the thread.
  const {p,log,source,state,choice,field,warnings,posts,writes}=await ownerPrivateThread(t,1180,"Monday");
  const resize=width=>p.setViewportSize({width,height:760});
  const root=log.locator('[data-message="39"]'),other=source.getByLabel("Build",{exact:true});
  const attempts=[],started=Promise.withResolvers(),release=Promise.withResolvers(),retry=mode==="retry from chat";
  t.after(()=>release.resolve());
  await p.route("**/api/studio?op=apps",async route=>{
    const data=route.request().postDataJSON();
    if(data.action!=="respond")return route.fallback();
    attempts.push(data);
    if(attempts.length===1){started.resolve();await release.promise;}
    if(attempts.length===(retry?3:2))return route.fulfill({json:{event:data.event,submitted:true}});
    const status=retry&&attempts.length===1?503:mode==="while offline"?400:422;
    return route.fulfill({status,json:{error:"Check this answer."}});
  });
  await button(source,"Choose build").click();await other.fill("Independent answer");
  await resize(width);
  await choice.click();await field.fill("");
  await button(root,"Send privately").press("Enter");await started.promise;
  state.fail=true;await p.clock.fastForward(9000);
  const reload=button(log,"Reload thread");await reload.waitFor();assert.equal(await root.count(),0);
  if(mode!=="while offline"){
    await reload.press("Enter");await root.getByText("Sending privately…",{exact:true}).waitFor();
    assert.equal(await field.count(),0);
  }
  release.resolve();
  if(retry||mode==="while offline")await resize(1180);
  if(retry){
    await button(source,"Retry same response").press("Enter");
    assert.deepEqual(attempts[1],attempts[0]);
  }
  if(mode==="while offline"){
    await source.getByText(/other response was declined/).waitFor();
  }
  await resize(width);
  if(mode==="while offline")await reload.press("Enter");
  await field.waitFor();assert.equal(await field.inputValue(),"");
  await root.getByText("Check this answer.",{exact:true}).waitFor();
  assert.equal(await source.getByText("Check this answer.",{exact:true}).count(),0);
  assert.equal(await other.inputValue(),"Independent answer");assert.deepEqual(warnings,[]);
  await button(log,"Earlier replies").press("Enter");assert.equal(warnings.length,1);
  await field.fill("Tuesday");await button(root,"Send privately").press("Enter");
  await root.getByText("Sent privately.",{exact:true}).waitFor();
  assert.equal(attempts.length,retry?3:2);assert.deepEqual(attempts[0].values,{build:""});
  assert.deepEqual(attempts.at(-1).values,{build:"Tuesday"});
  assert.notEqual(attempts[0].request_id,attempts.at(-1).request_id);
  assert.equal(await other.inputValue(),"Independent answer");assert.deepEqual(posts,[]);assert.deepEqual(writes,[]);
});

for(const [hidden,redraw] of [[false,true],[true,true],[true,false]])
test("Private response · participant "+(redraw?"remount after "+(hidden?"hidden":"visible")+" refusal":
  "returns to an unchanged channel after a hidden refusal"),async t=>{
  const {p,card,history,channel,writes}=await mount(t,{role:"participant",width:390});
  const row=p.locator('.ph-main .ph-feed [data-message="39"]'),field=row.getByLabel("Build",{exact:true});
  await row.locator(".ap-card").waitFor();
  signedPrivateCard(card,history);delete card.actions[0].inputSchema.properties.build.enum;
  card.audience="#Infrastructure · 3 people";channel.app_revision++;await p.clock.fastForward(6100);
  const answer=Promise.withResolvers(),page=Promise.withResolvers(),attempts=[];
  t.after(()=>{answer.resolve();page.resolve();});
  await p.route("**/api/studio?op=apps",async route=>{
    const data=route.request().postDataJSON();
    if(data.action!=="respond")return route.fallback();
    attempts.push(data);await answer.promise;
    return route.fulfill({status:422,json:{error:"Check this answer."}});
  });
  await button(row,"Choose build").click();await field.fill("Monday");
  const prior=await row.elementHandle(),reads=[];
  p.on("request",r=>{if(r.url().includes("op=channel-read"))reads.push(r.url());});
  await button(row,"Send privately").press("Enter");
  const sending=row.getByText("Sending privately…",{exact:true});await sending.waitFor();
  if(redraw){
    await p.route("**/api/studio?op=channel-read**",async route=>{await page.promise;return route.fallback();});
    const started=p.waitForRequest(r=>r.url().includes("op=channel-read"));
    history.at(-1).discussion={root:39,count:1,latest:40,participants:["eng"],member_id:"eng",body:history.at(-1).body};
    channel.app_revision++;await p.clock.fastForward(6100);await started;
  }
  if(hidden)await p.evaluate(()=>{
    Object.defineProperty(document,"hidden",{configurable:true,value:true});
    document.dispatchEvent(new Event("visibilitychange"));
  });
  answer.resolve();await sending.waitFor({state:"detached"});
  if(redraw){page.resolve();await row.getByText("1 reply",{exact:true}).waitFor();}
  assert.equal(await prior.evaluate(n=>n.isConnected),!redraw);
  if(hidden){
    assert.equal(await field.count(),0);
    // No further channel change. A fresh read must still confirm this card.
    const read=p.waitForResponse(r=>r.url().includes("op=channel-read"));
    await p.evaluate(()=>{delete document.hidden;document.dispatchEvent(new Event("visibilitychange"));});
    await (await read).finished();
  }
  await field.waitFor();assert.equal(await field.inputValue(),"Monday");
  await row.getByText("Check this answer.",{exact:true}).waitFor();
  if(!redraw){await p.clock.fastForward(6100);assert.equal(reads.length,1);}
  assert.deepEqual(attempts.map(a=>a.values),[{build:"Monday"}]);assert.deepEqual(writes,[]);
});

for(const change of ["same","replaced"])
test("Private response · background refusal · "+change,async t=>{
  const {p,dm,card,history,writes}=await mount(t,{width:390});
  signedPrivateCard(card,history);delete card.actions[0].inputSchema.properties.build.enum;
  const row=p.locator('#messages [data-message="39"]'),field=row.getByLabel("Build",{exact:true});
  const release=Promise.withResolvers(),attempts=[];t.after(()=>release.resolve());
  await p.route("**/api/studio?op=apps",async route=>{
    const data=route.request().postDataJSON();
    if(data.action!=="respond")return route.fallback();
    attempts.push(data);await release.promise;
    return route.fulfill({status:422,json:{error:"Check this answer."}});
  });
  await dm();await button(row,"Choose build").click();await field.fill("Monday");
  await button(row,"Send privately").press("Enter");
  const sending=row.getByText("Sending privately…",{exact:true});await sending.waitFor();
  await p.evaluate(()=>{
    Object.defineProperty(document,"hidden",{configurable:true,value:true});
    document.dispatchEvent(new Event("visibilitychange"));
  });
  release.resolve();await sending.waitFor({state:"detached"});
  assert.equal(await field.count(),0);
  if(change==="replaced")card.stamp="replacement";
  const read=p.waitForResponse(r=>r.url().includes("op=messages"));
  await p.evaluate(()=>{delete document.hidden;document.dispatchEvent(new Event("visibilitychange"));});
  await (await read).finished();
  if(change==="same"){
    await field.waitFor();assert.equal(await field.inputValue(),"Monday");
    await row.getByText("Check this answer.",{exact:true}).waitFor();
  }else{
    await row.locator('[data-app-stamp="replacement"]').waitFor();
    assert.equal(await field.count(),0);
    await button(row,"Choose build").click();assert.equal(await field.inputValue(),"");
  }
  assert.deepEqual(attempts.map(a=>a.values),[{build:"Monday"}]);assert.deepEqual(writes,[]);
});

for(const [width,fail] of [[1180,false],[390,true]])test("Private response · thread page discard and recovery at "+width,async t=>{
  const {p,log,state,field,choice,reply,reads,warnings,posts,requests,writes}=await ownerPrivateThread(t,width);
  const earlier=button(log,"Earlier replies"),latest=button(log,"Back to latest");
  await choice.click();await field.fill("Monday");await reply.fill("Reply draft");
  state.fail=fail;await earlier.press("Enter");
  assert.deepEqual(reads,[null]);assert.equal(await field.inputValue(),"Monday");
  state.accept=true;await earlier.press("Enter");
  if(fail)await button(log,"Reload thread").press("Enter");
  await log.locator('[data-message="40"]').waitFor();
  await choice.click();assert.equal(await field.inputValue(),"");await field.fill("Tuesday");
  state.accept=false;await latest.press("Enter");
  assert.deepEqual(reads,fail?[null,"41","41"]:[null,"41"]);assert.equal(await field.inputValue(),"Tuesday");
  assert.equal(await reply.inputValue(),"Reply draft");assert.equal(await p.inputValue("#draft"),"Channel draft");
  // Saving plain text while reading an older page must not replace its editor.
  await p.locator("#discussion-send").press("Enter");
  await p.waitForFunction(()=>!document.querySelector("#discussion-draft").value);
  assert.equal(await field.inputValue(),"Tuesday");assert.ok(await latest.isVisible());
  assert.deepEqual(posts.map(r=>[r.reply_to,r.body]),[[39,"Reply draft"]]);
  state.accept=true;await latest.press("Enter");await log.locator('[data-message="41"]').waitFor();
  await choice.click();assert.equal(await field.inputValue(),"");
  assert.deepEqual(warnings,Array(4).fill("Discard unsent private responses?"));
  assert.ok(requests.every(r=>["catalog","shared"].includes(r.action)));assert.deepEqual(writes,[]);
});

async function visitWorkAndReturn({p,history}){
  await p.route("**/api/studio?op=worklog**",route=>{
    assert.equal(route.request().method(),"GET");
    return route.fulfill({json:{now:history.at(-1).created_at,member:"",items:[],before:0,names:{}}});
  });
  await p.locator("#workspace-work").click();
  await p.locator("#work-back").click();
  await p.locator("#workspace-work").waitFor();
  assert.equal(new URL(p.url()).hash,"#team");
}

for(const scope of ["thread","channel","reply","replaced","retry"])
test("Private response · browser Back beneath chat · "+scope,async t=>{
  const {p,source,field,reply,choice,log,reads,state,card,warnings,posts,requests,writes}=await ownerPrivateThread(
    t,1180,undefined,{beforeChat:visitWorkAndReturn,channelDraft:""});
  const target=scope==="reply"?reply:scope==="channel"?source.getByLabel("Build",{exact:true}):field;
  if(scope==="channel")await button(source,"Choose build").click();
  else if(scope!=="reply")await choice.click();
  const draft="Unsent "+scope;
  await target.fill(draft);
  const count=reads.length;
  if(scope==="replaced")card.stamp="new projection";
  if(scope==="retry")state.fail=true;
  await p.goBack();
  await p.waitForFunction(()=>!document.getElementById("work-back").hidden);
  if(scope==="retry"){
    const reload=button(log,"Reload thread");await reload.waitFor();
    assert.equal(await field.count(),0);
    await reload.press("Enter");
  }
  await log.locator('[data-message="41"]').waitFor();await choice.waitFor();
  assert.equal(new URL(p.url()).hash,"#activity");
  assert.ok(await p.locator("#detail").evaluate(el=>el.open));
  assert.ok(reads.length>count);
  if(scope==="replaced"){
    assert.equal(await field.count(),0);await choice.click();
    assert.equal(await field.inputValue(),"");
  }else assert.equal(await target.inputValue(),draft);
  assert.equal(await p.inputValue("#draft"),"");
  assert.deepEqual(warnings,[]);assert.deepEqual(posts,[]);assert.deepEqual(writes,[]);
  assert.ok(requests.every(r=>["catalog","shared"].includes(r.action)));
});

for(const change of ["unchanged","replaced","membership"])
test("Private response · thread passive read and retry · "+change,async t=>{
  const {p,log,state,field,choice,source,card,channel,warnings,posts,requests,writes}=await ownerPrivateThread(t,1180);
  await button(source,"Choose build").click();const other=source.getByLabel("Build",{exact:true});await other.fill("Channel only");
  await choice.click();await field.fill("Thread only");
  state.fail=true;await p.clock.fastForward(9000);
  const reload=button(log,"Reload thread");await reload.waitFor();assert.equal(await field.count(),0);
  assert.equal(await other.inputValue(),"Channel only");
  if(change==="membership"){
    channel.revision++;await p.clock.fastForward(9000);
  }else{
    if(change==="replaced")card.stamp="new projection";
    await reload.press("Enter");
  }
  await choice.waitFor();
  if(change==="unchanged"){
    assert.equal(await field.inputValue(),"Thread only");assert.equal(await other.inputValue(),"Channel only");
  }else{
    assert.equal(await field.count(),0);assert.equal(await other.count(),0);
    await choice.click();assert.equal(await field.inputValue(),"");
  }
  assert.deepEqual(warnings,[]);assert.deepEqual(posts,[]);assert.deepEqual(writes,[]);
  assert.ok(requests.every(r=>["catalog","shared"].includes(r.action)));
});

test("Private response · thread metadata and older participant rows keep separate answers",async t=>{
  const {p,card,history,channel,requests,writes}=await mount(t,{role:"participant",width:390,paged:true});
  const main=p.locator(".ph-main"),current=main.locator('[data-message="39"]'),old=main.locator('[data-message="8"]');
  await current.locator(".ap-card").waitFor();signedPrivateCard(card,history);
  card.audience="#Infrastructure · 3 people";history[7].app_card={...card,event:8,stamp:"another question"};
  channel.app_revision++;await p.clock.fastForward(6100);
  const field=row=>row.getByLabel("Build",{exact:true});
  const answer=row=>field(row).evaluate(el=>el.selectedOptions[0].label);
  await button(current,"Choose build").click();await field(current).selectOption({label:"A"});
  await button(main,"Earlier messages").click();
  await button(old,"Choose build").click();await field(old).selectOption({label:"B"});
  history.at(-1).discussion={root:39,count:1,latest:40,participants:["eng"],member_id:"eng",body:history.at(-1).body};
  channel.app_revision++;await p.clock.fastForward(6100);
  await current.getByText("1 reply",{exact:true}).waitFor();
  assert.equal(await answer(current),"A");assert.equal(await answer(old),"B");
  channel.revision++;await p.clock.fastForward(6100);
  await field(current).waitFor({state:"detached"});assert.equal(await field(old).count(),0);
  assert.ok(requests.every(r=>["catalog","shared"].includes(r.action)));assert.deepEqual(writes,[]);
});

async function privateReply(t,width){
  const data=await mount(t,{role:"participant",width,height:760});
  const {p,history,card,human,channel}=data,main=p.locator(".ph-main"),side=p.locator(".ph-side");
  await main.locator('[data-message="39"] .ap-card').waitFor();
  signedPrivateCard(card,history);delete card.actions[0].inputSchema.properties.build.enum;
  card.destination={thread:"group:8",root:38};card.audience="#Infrastructure · 3 people";
  const root=history[37],reply=history[38];
  root.discussion=reply.discussion={root:root.id,count:1,latest:reply.id,participants:["eng"],
    member_id:root.member_id,body:root.body,updated_at:reply.created_at};
  reply.reply={id:root.id,member_id:root.member_id,body:root.body};
  await p.route("**/api/studio?op=channel-read**",route=>{
    if(!new URL(route.request().url()).searchParams.has("root"))return route.fallback();
    return route.fulfill({json:{thread:"group:8",group:{...channel,members:["eng"],people:[human]},
      names:{[human.id]:human.name},root,items:[reply]}});
  });
  channel.app_revision++;await p.clock.fastForward(6100);
  await main.locator('[data-message="38"] .ph-reply').click();
  const row=side.locator('[data-message="39"]'),choice=button(row,"Choose build");
  await choice.waitFor();
  return {...data,main,side,row,choice,field:row.getByLabel("Build",{exact:true})};
}

for(const width of [390,1180])for(const transfer of [false,true])
test("Private response · navigation "+(transfer?"reviews a refused reply":"inspects the thread author")+" at "+width,async t=>{
  const {p,main,side,row,choice,field,writes,requests}=await privateReply(t,width);
  const reply=side.locator("textarea"),channel=main.locator("textarea"),sends=[],warnings=[];
  await p.route("**/api/studio?op=channel-post",route=>{
    sends.push(route.request().postDataJSON());
    return route.fulfill({status:409,json:{error:"Reply unavailable",code:"thread_unavailable"}});
  });
  const leave=transfer?button(side,"Review as channel post"):row.locator("button.ph-author");
  await reply.fill("Thread only");
  if(transfer){await button(side,"Send message").click();await leave.waitFor();}
  await choice.click();await field.fill("Monday");
  let accept=false;
  p.on("dialog",d=>{warnings.push(d.message());return accept?d.accept():d.dismiss();});
  await leave.click();await p.clock.fastForward(6100);
  assert.deepEqual(warnings,["Discard unsent private responses?"]);
  assert.equal(await field.inputValue(),"Monday");assert.equal(await reply.inputValue(),"Thread only");
  assert.equal(await channel.inputValue(),"");
  accept=true;await leave.click();await row.waitFor({state:"detached"});
  if(transfer){
    await side.waitFor({state:"hidden"});assert.equal(await channel.inputValue(),"Thread only");
  }else{
    await button(side,"Back").click();await choice.click();
    assert.equal(await field.inputValue(),"");assert.equal(await reply.inputValue(),"Thread only");
    await leave.click();await row.waitFor({state:"detached"});
  }
  assert.equal(warnings.length,2);assert.deepEqual(sends.map(r=>r.reply_to),transfer?[38]:[]);
  assert.ok(requests.every(r=>["catalog","shared"].includes(r.action)));assert.deepEqual(writes,[]);
});

test("Private response · changing the guest workspace protects only a current answer",async t=>{
  const {p,card,history,channel,requests,writes}=await mount(t,{role:"participant",width:1180});
  const main=p.locator(".ph-main"),row=main.locator('[data-message="39"]'),warnings=[];
  const field=row.getByLabel("Build",{exact:true}),tasks=p.locator('.ph-list [data-anchor="tasks"]');
  await row.locator(".ap-card").waitFor();signedPrivateCard(card,history);
  card.audience="#Infrastructure · 3 people";channel.app_revision++;await p.clock.fastForward(6100);
  await button(row,"Choose build").press("Enter");await field.selectOption({label:"A"});
  p.on("dialog",d=>{warnings.push(d.message());return d.dismiss();});
  await main.locator(".ph-head .ph-people").press("Enter");await button(p.locator(".ph-side"),"Back").press("Enter");
  assert.deepEqual(warnings,[]);
  await tasks.press("Enter");assert.equal(warnings.length,1);
  assert.equal(await field.evaluate(el=>el.selectedOptions[0].label),"A");
  card.can_respond=false;card.actions=[];channel.app_revision++;await p.clock.fastForward(6100);
  await field.waitFor({state:"detached"});await tasks.press("Enter");
  await main.locator(".ph-feed").waitFor({state:"detached"});assert.equal(warnings.length,1);
  assert.ok(requests.every(r=>["catalog","shared"].includes(r.action)));assert.deepEqual(writes,[]);
});

for(const [role,width,inline=false] of [["owner",1180],["owner",1180,true],["owner",320],["participant",390]])
test("Private response · a refusal "+(inline?"in chat":"in Apps")+" keeps both answers · "+role+" "+width,async t=>{
  const {p,dm,card,channel,history,requests,writes}=await mount(t,{role,width,height:width>500?760:640});
  const owner=role==="owner",row=p.locator((owner?"#messages":".ph-main .ph-feed")+' [data-message="39"]');
  const draft=p.locator(owner?"#draft":".ph-main textarea"),panel=p.locator(".apps-host");
  if(!owner)await row.locator(".ap-card").waitFor();
  signedPrivateCard(card,history);
  const answer=(id,label)=>({id,label,inputSchema:{type:"object",additionalProperties:false,
    properties:{note:{type:"string",title:"Your note"}},required:["note"]}});
  card.actions=[answer("read","Review now"),answer("defer","Read later")];
  if(owner)await dm();
  else{card.audience="#Infrastructure • 3 people";channel.app_revision++;await p.clock.fastForward(6100);}
  await row.getByRole("table").waitFor();
  await draft.fill("Separate chat draft");
  const note=where=>where.getByLabel("Your note",{exact:true}),open=button(row,"Open");
  await button(row,"Review now").click();await note(row).fill("Review on Monday");
  await open.click();await button(panel,"Read later").click();await note(panel).fill("Check on Friday");
  const held=Promise.withResolvers(),attempts=[],refusal="Please review this choice.";
  t.after(()=>held.resolve());
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action!=="respond")return route.fallback();
    attempts.push(body);await held.promise;
    return route.fulfill({status:422,json:{error:refusal}});
  });
  const sent=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action==="respond");
  const source=inline?row:panel,other=inline?panel:row;
  await button(source,"Send privately").press("Enter");await sent;
  await source.getByText("Sending privately…",{exact:true}).waitFor();
  assert.equal(await note(other).inputValue(),inline?"Check on Friday":"Review on Monday");
  assert.ok(await other.locator(".ap-inline .ap-primary").isDisabled());
  held.resolve();await source.getByText(refusal,{exact:true}).waitFor();
  assert.equal(await note(panel).inputValue(),"Check on Friday");
  if(inline)await note(panel).focus();
  const warnings=[];
  p.once("dialog",d=>{warnings.push(d.message());return d.accept();});
  await p.keyboard.press("Escape");await panel.waitFor({state:"hidden"});
  assert.deepEqual(warnings,["Discard unsent private responses?"]);
  assert.ok(await open.evaluate(el=>el===document.activeElement));
  assert.equal(await note(row).inputValue(),"Review on Monday");
  assert.ok(await note(row).isEditable());
  assert.equal(await draft.inputValue(),"Separate chat draft");
  assert.deepEqual(attempts.map(d=>[d.event,d.stamp,d.button,d.values]),
    [[card.event,card.stamp,inline?"read":"defer",{note:inline?"Review on Monday":"Check on Friday"}]]);
  assert.deepEqual(writes,[]);assert.ok(!requests.some(d=>["call","share","vote","respond"].includes(d.action)));
});

for(const width of [390,1180])test("Private response · returning from People keeps actions and Retry at "+width,async t=>{
  const {p,card,history,channel,state,requests,writes}=await mount(t,{role:"participant",width,height:720});
  const main=p.locator(".ph-main"),side=p.locator(".ph-side"),row=main.locator('[data-message="39"]');
  await row.locator(".ap-card").waitFor();
  signedPrivateCard(card,history);card.audience="#Infrastructure · 3 people";
  channel.app_revision++;await p.clock.fastForward(6100);
  const sent=()=>requests.filter(r=>r.action==="respond"),draft=main.locator("textarea");
  const visit=async()=>{
    await main.locator(".ph-head .ph-people").click();
    await button(side,"Back").click();await side.waitFor({state:"hidden"});
  };
  await draft.fill("Separate chat draft");await visit();
  await button(row,"Choose build").click();
  const field=row.getByLabel("Build",{exact:true});
  await field.selectOption({label:"B"});await visit();
  assert.equal(await field.evaluate(el=>el.selectedOptions[0]?.label),"B");
  assert.equal(sent().length,0);
  state.hook=b=>b.action!=="respond"?undefined:sent().length===1?{error:"Lost receipt"}:{event:card.event,submitted:true};
  await button(row,"Send privately").click();
  const retry=button(row,"Retry same response");await retry.waitFor();await visit();
  // A receipt for some prior answer does not settle this particular request.
  history.at(-2).body="Build verification completed.";
  card.sent=true;channel.app_revision++;await p.clock.fastForward(6500);
  await main.locator('[data-message="38"]').getByText(history.at(-2).body,{exact:true}).waitFor();
  assert.equal(sent().length,1);await retry.click();
  await row.getByText("Sent privately.",{exact:true}).waitFor();
  assert.equal(sent().length,2);assert.deepEqual(sent()[1],sent()[0]);
  assert.deepEqual(sent()[0].values,{build:"B"});
  assert.equal(await draft.inputValue(),"Separate chat draft");assert.deepEqual(writes,[]);
});

for(const [role,width] of [["owner",320],["owner",1180],["participant",390],["participant",1180]])
test("Private response · rate limited retry preserves original "+role+" "+width,async t=>{
 const {p,dm,card,history,channel,writes}=await mount(t,{role,width,height:720});
 if(role==="participant"){
   await p.locator('.ph-main [data-message="39"] .ap-card').waitFor();
   signedPrivateCard(card,history);card.audience="#Infrastructure · 3 people";
   channel.app_revision++;await p.clock.fastForward(6100);
 }else{signedPrivateCard(card,history);await dm();}
 const row=p.locator((role==="owner"?"#messages":".ph-main")+' [data-message="39"]');
 const choose=button(row,"Choose build"),field=row.getByLabel("Build",{exact:true}),retry=button(row,"Retry same response");
 const attempts=[],delivered=new Map();
 await p.route("**/api/studio?op=apps",async route=>{
   const body=route.request().postDataJSON();
   if(body.action!=="respond")return route.fallback();
   attempts.push(body);
   if(attempts.length===2)return route.fulfill({status:429,json:{error:"Too many requests. Try again later."}});
   if(!delivered.has(body.request_id))delivered.set(body.request_id,body);
   if(attempts.length===1)return route.abort("failed");
   return route.fulfill({json:{event:card.event,submitted:true}});
 });
 await choose.press("Enter");await field.selectOption({label:"B"});
 await button(row,"Send privately").press("Enter");await retry.waitFor();
 await retry.press("Enter");
 await row.getByText(/Try again later/i).waitFor();
 const kept=await retry.isVisible(),choiceDisabled=await choose.isDisabled();
 const notice=await row.locator(".ap-card>[role=status]").innerText();
 if(!kept){
   // The previous response committed, but a throttled retry did not look
   // it up. Old UI offers a new answer instead of this exact receipt.
   await choose.press("Enter");await field.selectOption({label:"A"});
   await button(row,"Send privately").press("Enter");await row.getByText("Sent privately.",{exact:true}).waitFor();
 }else{
   assert.ok(await retry.evaluate(el=>el===document.activeElement));
   await retry.press("Enter");await row.getByText("Sent privately.",{exact:true}).waitFor();
 }
 console.log("RATE_LIMITED_PRIVATE_RECEIPT",JSON.stringify({role,width,kept,choiceDisabled,notice,attempts,delivered:[...delivered.keys()]}));
 assert.ok(kept&&choiceDisabled);assert.match(notice,/Delivery unconfirmed.*Rate limited/i);
 assert.equal(attempts.length,3);assert.deepEqual(attempts[0],attempts[1]);assert.deepEqual(attempts[0],attempts[2]);
 assert.deepEqual(attempts[0].values,{build:"B"});assert.equal(delivered.size,1);
 assert.equal(await field.count(),0);assert.deepEqual(writes,[]);
});

for(const [width,code,visit] of [[390,400,false],[390,400,true],[390,422,false],[1180,422,true]])
test("Private response · refused retry keeps the answer for correction · "+code+(visit?" after People":"")+" at "+width,async t=>{
  const {p,card,history,channel,writes}=await mount(t,{role:"participant",width,height:width<600?720:760});
  const main=p.locator(".ph-main"),side=p.locator(".ph-side"),row=main.locator('.ph-feed [data-message="39"]');
  await row.locator(".ap-card").waitFor();signedPrivateCard(card,history);
  card.audience="#Infrastructure · 3 people";
  card.actions=[{id:"review",label:"Review timing",inputSchema:{type:"object",additionalProperties:false,
    properties:{note:{type:"string",title:"Your note"}},required:["note"]}}];
  channel.app_revision++;await p.clock.fastForward(6100);
  const draft=main.locator("textarea"),note=row.getByLabel("Your note",{exact:true});
  const send=button(row,"Send privately"),retry=button(row,"Retry same response"),attempts=[];
  const refusal=code===400?"Invalid Studio request. Check the fields and limits.":"Please review this timing.";
  const value=code===400?"Monday review for the examples chapter, line join1_example.":"Tuesday review";
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action!=="respond")return route.fallback();
    attempts.push(body);
    if(attempts.length===1)return route.abort("failed");
    if(attempts.length===2)return route.fulfill({status:code,json:{error:refusal}});
    return route.fulfill({json:{event:card.event,submitted:true}});
  });
  await draft.fill("Separate chat draft");await button(row,"Review timing").press("Enter");
  await note.fill(value);await send.press("Enter");await retry.waitFor();
  if(visit){
    await main.locator(".ph-head .ph-people").click();
    await button(side,"Back").click();await side.waitFor({state:"hidden"});
  }
  assert.equal(attempts.length,1);await retry.press("Enter");
  await row.getByText(refusal,{exact:true}).waitFor();
  assert.equal(attempts.length,2);assert.deepEqual(attempts[1],attempts[0]);
  assert.equal(await draft.inputValue(),"Separate chat draft");
  assert.equal(await note.inputValue(),value);assert.ok(await note.isEditable());
  const revised="Monday review revised";
  await note.fill(revised);await send.press("Enter");
  await row.getByText("Sent privately.",{exact:true}).waitFor();
  assert.deepEqual(attempts.map(b=>[b.event,b.stamp,b.button,b.values]),
    [value,value,revised].map(note=>[card.event,card.stamp,"review",{note}]));
  assert.notEqual(attempts[0].request_id,attempts[2].request_id);
  assert.equal(await draft.inputValue(),"Separate chat draft");assert.deepEqual(writes,[]);
});

for(const [change,retry=true] of [
  ["same"],["receipt"],["503"],["revoked"],["expired"],["stamp"],["question"],["revoked",false],["question",false]
])test("Private response · Apps reads "+change+" while chat is "+(retry?"retrying":"editing"),async t=>{
  const {p,dm,card,history,requests,writes}=await mount(t,{width:1180,height:760});
  signedPrivateCard(card,history);card.sent=false;delete card.actions[0].inputSchema.properties.build.enum;
  if(change==="expired")card.expires=Math.floor(await p.evaluate(()=>Date.now())/1000)+2;
  await dm();await p.fill("#draft","Separate chat draft");
  const row=p.locator('#messages [data-message="39"]'),panel=p.locator(".apps-host"),field=row.getByLabel("Build",{exact:true});
  const value="Review build A before release",stamp=card.stamp,attempts=[],held=Promise.withResolvers();
  const refusal="Invalid Studio request. Check the fields and limits.";
  t.after(()=>held.resolve());
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action==="shared"&&change==="503")return route.fulfill({status:503,json:{error:"Unavailable"}});
    if(body.action!=="respond")return route.fallback();
    if(attempts.push(body)===1)return route.abort("failed");
    await held.promise;return route.fulfill({status:400,json:{error:refusal}});
  });
  await button(row,"Choose build").click();await field.fill(value);
  if(retry){
    await button(row,"Send privately").click();
    const started=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action==="respond");
    await button(row,"Retry same response").click();await started;
  }
  // Only Apps gets the new projection. Chat has not polled again.
  if(change==="expired")await p.clock.fastForward(2500);
  if(change==="expired"||change==="revoked"){card.can_respond=false;card.actions=[];}
  if(change==="stamp")card.stamp="new-grant";
  if(change==="question")card.summary="Which build should I publish?";
  if(change==="receipt")card.sent=true;
  await button(row,"Open").click();
  await (change==="503"?button(panel,"Try again"):panel.locator(".ap-card")).waitFor();
  const retained=["same","receipt","503"].includes(change);
  const editor=row.locator(".ap-inline input,.ap-inline .ap-primary");
  if(!retained)assert.equal(await editor.count(),0);
  if(retry){
    const result=p.waitForResponse(r=>r.url().endsWith("?op=apps")&&r.request().postDataJSON().action==="respond");
    held.resolve();await (await result).finished();
    await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
    assert.deepEqual(attempts[1],attempts[0]);
    const first=attempts[0];
    assert.deepEqual([first.event,first.stamp,first.button,first.values],[card.event,stamp,"choose",{build:value}]);
    if(!retained)assert.equal(await editor.count(),0);
  }
  assert.equal(await panel.locator(".ap-inline input").count(),0);
  await p.keyboard.press("Escape");await panel.waitFor({state:"hidden"});
  if(retained){
    await row.getByText(refusal,{exact:true}).waitFor();
    assert.equal(await field.inputValue(),value);assert.ok(await field.isEditable());
    await field.fill("Review build B");assert.ok(await row.locator(".ap-inline .ap-primary").isEnabled());
  }else assert.equal(await editor.count(),0);
  assert.equal(attempts.length,retry?2:0);assert.equal(await p.inputValue("#draft"),"Separate chat draft");
  assert.deepEqual(writes,[]);assert.ok(!requests.some(b=>["respond","vote","call","share"].includes(b.action)));
});

for(const change of ["missing","stamp","receipt"])
test("Private response · chat reads "+change+" before Apps finishes checking",async t=>{
  const {p,dm,card,history,channel,writes}=await mount(t,{width:1180,height:760});
  signedPrivateCard(card,history);card.sent=false;await dm();
  const row=p.locator('#messages [data-message="39"]'),panel=p.locator(".apps-host");
  await button(row,"Open").click();await button(panel,"Choose build").click();
  const field=panel.getByLabel("Build",{exact:true});
  await field.selectOption({label:"B"});
  const check=Promise.withResolvers(),refusal=Promise.withResolvers(),attempts=[];
  const match=(r,action)=>r.url().includes("op=apps")&&r.postDataJSON()?.action===action;
  t.after(()=>{check.resolve();refusal.resolve();});
  await p.route("**/api/studio?op=apps",async route=>{
    const req=route.request();
    if(match(req,"shared"))await check.promise;
    if(!match(req,"respond"))return route.fallback();
    attempts.push(req.postDataJSON());await refusal.promise;
    return route.fulfill({status:422,json:{error:"Check this selection."}});
  });
  const sending=p.waitForRequest(r=>match(r,"respond"));
  await button(panel,"Send privately").click();await sending;
  if(change==="missing")delete history.at(-1).app_card;
  if(change==="stamp")card.stamp="replacement";
  if(change==="receipt")card.sent=true;
  history.at(-2).body="New chat update";
  const pending=p.waitForRequest(r=>match(r,"shared"));
  channel.app_revision++;await p.clock.fastForward(6600);await pending;
  await p.locator('#messages [data-message="38"]').getByText("New chat update",{exact:true}).waitFor();
  const refused=p.waitForResponse(r=>match(r.request(),"respond"));
  refusal.resolve();await (await refused).finished();
  await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  if(change==="receipt"){
    assert.equal(await field.evaluate(el=>el.selectedOptions[0].label),"B");
    assert.ok(await button(panel,"Send another privately").isEnabled());
  }else assert.equal(await field.count(),0);
  assert.equal(attempts.length,1);assert.deepEqual(writes,[]);
});

for(const [older,change] of [
  ["Apps","replacement"],["Apps","same stamp"],["Apps","withdrawal"],["Apps","empty"],["Apps","503"],["Apps","other page"],
  ["chat","replacement"],["chat","same stamp"],["chat","withdrawal"]
])test("Private response · delayed "+older+" read after "+change,async t=>{
  const {p,dm,card,history,channel,requests,writes}=await mount(t,{width:1180,height:760});
  signedPrivateCard(card,history);card.sent=false;delete card.actions[0].inputSchema.properties.build.enum;
  await dm();await p.fill("#draft","Separate chat draft");
  const row=p.locator('#messages [data-message="39"]'),panel=p.locator(".apps-host"),chat=older==="chat";
  const open=()=>button(row,"Open").click(),source=chat?panel:row;
  if(chat){await open();await button(panel,"Choose build").waitFor();}
  // Snapshot the old question before changing either source. A separate
  // gate prevents a later access check from masking a transient rollback.
  const old=structuredClone(card),page=structuredClone(history);
  page.at(-2).body="Earlier chat update";
  const first=Promise.withResolvers(),later=Promise.withResolvers();
  t.after(()=>{first.resolve();later.resolve();});
  const match=r=>chat?r.url().includes("op=messages"):r.url().endsWith("?op=apps")&&r.postDataJSON().action==="shared";
  let seen=false;const queued=[];
  await p.route(chat?"**/api/studio?op=messages*":"**/api/studio?op=apps",async route=>{
    if(!match(route.request()))return route.fallback();
    if(seen){queued.push(route.request());await later.promise;return route.fallback();}
    seen=true;await first.promise;
    if(change==="503")return route.fulfill({status:503,json:{error:"Unavailable"}});
    return route.fulfill({json:chat?{member:"eng",items:page,media_previews:true}:{items:change==="empty"?[]:[old],next:null}});
  });
  if(!chat){
    // Let the real Open become actionable before timing the shared read.
    await button(row,"Open").click({trial:true});
    assert.ok(!seen&&!requests.some(r=>r.action==="shared"));
  }
  const [request]=await Promise.all([p.waitForRequest(match),chat?p.clock.fastForward(6600):open()]);
  if(!chat)assert.deepEqual(request.postDataJSON().events,[card.event]);
  if(change==="other page")history.pop();
  else if(change==="withdrawal"){card.actions=[];card.can_respond=false;}
  else{
    if(change!=="same stamp")card.stamp="replacement-question";
    card.actions[0].label="Publish replacement";
  }
  if(chat)await open();
  else{
    history[37].body="Current chat update";
    if(change!=="other page")channel.app_revision++;
    await p.clock.fastForward(6600);
    await p.locator('#messages [data-message="38"]').getByText("Current chat update",{exact:true}).waitFor();
  }
  const field=source.getByLabel("Build",{exact:true}),answer="Keep the confirmed "+(chat?"Apps":"chat")+" answer";
  if(change==="withdrawal")await source.getByText("Read-only",{exact:true}).waitFor();
  else if(change!=="other page"){
    await button(source,"Publish replacement").click();await field.fill(answer);
  }
  const shared=r=>r.url().endsWith("?op=apps")&&r.request().postDataJSON().action==="shared";
  // Finish the old chat page’s passive recheck against the replacement.
  // Otherwise it can see the next server state and mask a cancelled Open.
  const recheck=chat&&change==="replacement"&&p.waitForResponse(shared);
  first.resolve();await (await request.response()).finished();
  await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  if(change==="other page"){
    // Omitting the entire post cannot withdraw a valid detail read.
    await button(panel,"Choose build").waitFor();
  }else{
    for(const scope of [row,panel])assert.equal(await button(scope,"Choose build").count(),0);
    if(chat)assert.equal(await (change==="withdrawal"?row.getByText("Read-only",{exact:true}):button(row,"Publish replacement")).count(),1);
    if(change==="withdrawal")assert.equal(await source.getByText("Read-only",{exact:true}).count(),1);
    else{
      assert.equal(await field.count(),1);assert.equal(await field.inputValue(),answer);
      assert.ok(await field.isEditable());assert.equal(await button(source,"Publish replacement").count(),1);
    }
  }
  later.resolve();
  for(const r of queued)await (await r.response()).finished();
  if(change==="replacement"){
    // A genuinely newer read may return to the original question.
    if(recheck){
      await (await recheck).finished();
      const warnings=[],reads=()=>requests.filter(r=>r.action==="shared"),before=reads().length;
      p.once("dialog",d=>{warnings.push(d.message());return d.dismiss();});
      await Promise.all([p.waitForEvent("dialog"),open()]);
      assert.deepEqual(warnings,["Discard unsent private responses?"]);
      assert.equal(await field.inputValue(),answer);assert.ok(await field.isEditable());
      assert.equal(reads().length,before);
      Object.assign(card,old);
      p.once("dialog",d=>{warnings.push(d.message());return d.accept();});
      await Promise.all([p.waitForResponse(shared),open()]);
      assert.deepEqual(warnings,Array(2).fill("Discard unsent private responses?"));
      assert.deepEqual(reads().slice(before).map(r=>r.events),[[39]]);
    }else{Object.assign(card,old);await open();}
    await button(panel,"Choose build").waitFor();await button(row,"Choose build").waitFor();
    assert.equal(await field.count(),0);
  }
  assert.equal(await p.inputValue("#draft"),"Separate chat draft");assert.deepEqual(writes,[]);
  assert.ok(!requests.some(r=>["respond","vote","call","share"].includes(r.action)));
});

for(const receipt of [false,true])
test("Private response · returning chat page matches the mounted Apps reader"+(receipt?" after a receipt":""),async t=>{
  const {p,dm,card,history,requests,writes}=await mount(t,{width:1180,height:760});
  signedPrivateCard(card,history);card.sent=false;delete card.actions[0].inputSchema.properties.build.enum;
  await dm();await p.fill("#draft","Separate chat draft");
  const row=p.locator('#messages [data-message="39"]'),panel=p.locator(".apps-host");
  await button(row,"Open").click();await button(panel,"Choose build").click();
  const field=panel.getByLabel("Build",{exact:true}),answer="Keep this private answer";
  await field.fill(answer);const original=await field.elementHandle();
  // The next page omits the entire post, leaving only Apps mounted.
  const post=history.pop();
  await p.clock.fastForward(6600);await row.waitFor({state:"detached"});
  assert.ok(await original.evaluate(el=>el.isConnected));
  history.push(post);card.sent=receipt;
  // On a visible refresh Studio requests chat first and then checks Apps.
  // Hold the returning page until the identical question is confirmed.
  const held=Promise.withResolvers();t.after(()=>held.resolve());
  await p.route("**/api/studio?op=messages*",async route=>{await held.promise;await route.fallback();});
  const chat=p.waitForRequest(r=>r.url().includes("op=messages"));
  const shared=p.waitForResponse(r=>r.url().endsWith("?op=apps")&&r.request().postDataJSON().action==="shared");
  await p.evaluate(()=>document.dispatchEvent(new Event("visibilitychange")));
  await chat;await (await shared).finished();
  const painted=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  await painted();assert.equal(await row.count(),0);
  if(receipt)await button(panel,"Send another privately").waitFor();
  held.resolve();await row.waitFor();await painted();
  assert.equal(await button(row,"Choose build").count(),1);
  assert.equal(await row.locator(".ap-inline input").count(),0);
  assert.ok(await original.evaluate(el=>el.isConnected));assert.equal(await field.inputValue(),answer);
  assert.deepEqual(requests.filter(b=>b.action==="shared").map(b=>b.events),[[39],[39]]);
  assert.equal(await p.inputValue("#draft"),"Separate chat draft");assert.deepEqual(writes,[]);
  assert.ok(!requests.some(b=>["respond","vote","call","share"].includes(b.action)));
});

for(const readback of [false,true])
test("Private response · retry keeps the other answer separate until an explicit second send"+(readback?" after refresh":""),async t=>{
  const {p,dm,card,history,requests,writes,state,channel}=await mount(t);
  signedPrivateCard(card,history);
  if(readback)card.sent=false;
  await dm();
  const row=p.locator('#messages [data-message="39"]'),panel=p.locator(".apps-host");
  const field=root=>root.getByLabel("Build",{exact:true});
  await button(row,"Choose build").click();await field(row).selectOption({label:"A"});
  await button(row,"Open").click();await button(panel,"Choose build").click();
  await field(panel).selectOption({label:"B"});
  const sent=()=>requests.filter(r=>r.action==="respond");
  let attempt=0;
  state.hook=body=>body.action!=="respond"?undefined:++attempt===1?{error:"Lost receipt"}:{event:card.event,submitted:true};
  await button(panel,"Send privately").click();
  const retry=button(panel,"Retry same response");await retry.waitFor();
  assert.equal(await field(row).evaluate(el=>el.selectedOptions[0]?.label),"A");
  assert.ok(await button(row,"Send privately").isDisabled());
  await retry.click();await panel.getByText("Sent privately.",{exact:true}).waitFor();
  if(readback){
    const shared=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON()?.action==="shared");
    history.at(-2).body="Build B is ready.";
    card.sent=true;channel.app_revision++;await p.clock.fastForward(6500);
    assert.equal((await (await shared).json()).items[0].sent,true);
    await p.locator('#messages [data-message="38"]').getByText(history.at(-2).body,{exact:true}).waitFor();
  }
  await p.keyboard.press("Escape");await panel.waitFor({state:"hidden"});
  assert.equal(await field(row).evaluate(el=>el.selectedOptions[0]?.label),"A");
  assert.equal(sent().length,2);assert.deepEqual(sent()[0],sent()[1]);
  assert.deepEqual(sent()[0].values,{build:"B"});
  await button(row,"Send another privately").press("Enter");
  await row.getByText("Sent privately.",{exact:true}).waitFor();
  assert.equal(sent().length,3);assert.notEqual(sent()[0].request_id,sent()[2].request_id);
  assert.deepEqual(sent()[2].values,{build:"A"});assert.deepEqual(writes,[]);
});

for(const refused of [false,true])for(const fresh of ["click","Enter"])
test("Private response · disabled press across "+(refused?"refusal":"success")+" then fresh "+fresh,async t=>{
  const {p,dm,card,history,writes}=await mount(t,{width:1320,height:846});
  signedPrivateCard(card,history);await dm();
  const row=p.locator('#messages [data-message="39"]'),panel=p.locator(".apps-host");
  const field=scope=>scope.getByLabel("Build",{exact:true});
  await button(row,"Choose build").click();await field(row).selectOption({label:"A"});
  await button(row,"Open").click();await button(panel,"Choose build").click();
  await field(panel).selectOption({label:"B"});
  const held=Promise.withResolvers(),attempts=[],reason="Please review this choice.";
  t.after(()=>held.resolve());
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action!=="respond")return route.fallback();
    if(attempts.push(body)===1){
      await held.promise;
      if(refused)return route.fulfill({status:422,json:{error:reason}});
    }
    return route.fulfill({json:{event:card.event,submitted:true}});
  });
  await button(panel,"Send privately").click();
  await panel.getByText("Sending privately…",{exact:true}).waitFor();
  const send=await button(row,"Send privately").elementHandle();
  assert.ok(await send.isDisabled());await send.scrollIntoViewIfNeeded();
  const r=await send.boundingBox(),point=[r.x+r.width/2,r.y+r.height/2];
  const hit=()=>send.evaluate((el,xy)=>el.isConnected&&el.contains(document.elementFromPoint(...xy)),point);
  assert.ok(await hit());await p.mouse.move(...point);await p.mouse.down();
  held.resolve();await panel.getByText(refused?reason:"Sent privately.",{exact:true}).waitFor();
  assert.ok(await send.isEnabled());assert.ok(await hit());await p.mouse.up();
  await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  assert.equal(attempts.length,1);assert.equal(await field(row).evaluate(el=>el.selectedOptions[0]?.label),"A");
  const next=button(row,refused?"Send privately":"Send another privately");
  if(fresh==="click")await next.click();else await next.press("Enter");
  await row.getByText("Sent privately.",{exact:true}).waitFor();
  assert.deepEqual(attempts.map(b=>[b.event,b.stamp,b.button,b.values]),
    ["B","A"].map(build=>[card.event,card.stamp,"choose",{build}]));
  assert.notEqual(attempts[0].request_id,attempts[1].request_id);assert.deepEqual(writes,[]);
});

for(const change of ["sent","revoked","stamp"])
test("Private response · only a receipt update preserves the unsent Apps answer · "+change,async t=>{
  const {p,dm,card,history,channel,requests,writes,state}=await mount(t,{width:1180,height:760});
  signedPrivateCard(card,history);card.sent=false;
  card.actions.push({...card.actions[0],id:"defer",label:"Review later"});await dm();
  const row=p.locator('#messages [data-message="39"]'),panel=p.locator(".apps-host");
  const field=root=>root.getByLabel("Build",{exact:true}),sent=()=>requests.filter(r=>r.action==="respond");
  await p.fill("#draft","Separate chat draft");
  await button(row,"Choose build").click();await field(row).selectOption({label:"A"});
  await button(row,"Open").click();await button(panel,"Review later").click();
  await field(panel).selectOption({label:"B"});
  state.hook=body=>body.action==="respond"?{event:card.event,submitted:true}:undefined;
  await button(row,"Send privately").click();await row.getByText("Sent privately.",{exact:true}).waitFor();
  assert.equal(await field(panel).evaluate(el=>el.selectedOptions[0]?.label),"B");

  card.sent=true;
  if(change==="revoked"){card.can_respond=false;card.actions=[];}
  if(change==="stamp")card.stamp="new-stamp";
  const check=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON()?.action==="shared");
  channel.app_revision++;await p.clock.fastForward(6600);
  const response=await check;await response.finished();
  assert.equal((await response.json()).items[0].sent,true);
  await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  assert.deepEqual(sent().map(r=>[r.button,r.values]),[["choose",{build:"A"}]]);
  assert.equal(await field(panel).count(),change==="sent"?1:0);
  if(change==="sent"){
    assert.equal(await field(panel).evaluate(el=>el.selectedOptions[0]?.label),"B");
    await button(panel,"Send another privately").click();
    await panel.getByText("Sent privately.",{exact:true}).waitFor();
    assert.equal(sent().length,2);assert.notEqual(sent()[0].request_id,sent()[1].request_id);
    assert.deepEqual([sent()[1].button,sent()[1].values],["defer",{build:"B"}]);
  }
  assert.equal(await p.inputValue("#draft"),"Separate chat draft");assert.deepEqual(writes,[]);
});

for(const field of [true,false])test("Private response · held Enter cannot submit from "+(field?"a text field":"Send privately"),async t=>{
  const {p,dm,card,history,requests,writes,state}=await mount(t);signedPrivateCard(card,history);
  const schema=card.actions[0].inputSchema;
  // Both forms are valid immediately, including the required string which may be blank.
  if(field)delete schema.properties.build.enum;
  else{schema.properties={};schema.required=[];}
  state.hook=body=>body.action==="respond"?{event:card.event,submitted:true}:undefined;
  const sent=()=>requests.filter(r=>r.action==="respond");
  await dm();
  const row=p.locator('#messages [data-message="39"]');
  const target=field?row.getByLabel("Build",{exact:true}):button(row,"Send privately");
  await button(row,"Choose build").focus();await p.keyboard.down("Enter");
  assert.ok(await target.evaluate(el=>el===document.activeElement));
  await p.keyboard.down("Enter");await p.keyboard.up("Enter");
  assert.deepEqual(sent(),[]);
  assert.equal(await target.and(p.locator(":focus")).count(),1);
  if(field)await p.keyboard.type("Build A");
  await p.keyboard.press("Enter");
  await row.getByText("Sent privately.",{exact:true}).waitFor();
  assert.deepEqual(sent().map(r=>[r.event,r.stamp,r.button,r.values]),[[39,"signed-private-card","choose",field?{build:"Build A"}:{}]]);
  assert.deepEqual(writes,[]);
});

for(const width of [320,1180])test("Chat reader · a newer scroll survives a shrinking message at "+width,async t=>{
  const {p,dm,card,history,requests,state}=await mount(t,{width});signedPrivateCard(card,history);
  const reply=Promise.withResolvers();
  state.hook=body=>body.action==="respond"?reply.promise:undefined;
  t.after(()=>reply.resolve({event:card.event,submitted:true}));
  await dm();
  const row=p.locator('#messages [data-message="39"]');
  await row.getByRole("button",{name:"Choose build",exact:true}).press("Enter");
  await row.getByLabel("Build",{exact:true}).selectOption({label:"B"});
  await row.getByRole("button",{name:"Send privately",exact:true}).press("Enter");
  const pending=row.getByText("Sending privately…",{exact:true});
  await pending.waitFor();
  // Reserve space below the receipt, as a form does before collapsing.
  // The reader scrolls to an earlier part of the same log in the
  // same turn as the collapse, before the resize observer can run.
  const settle=()=>row.evaluate(el=>new Promise(resolve=>{
    const observer=new ResizeObserver(()=>{observer.disconnect();resolve();});
    observer.observe(el);
  }));
  await pending.evaluate(el=>{
    const space=document.createElement("div");
    space.id="reserved-space";space.style.height="220px";el.after(space);
  });
  await settle();
  const pane=p.locator("#messages");
  await pane.evaluate(el=>el.scrollTop=el.scrollHeight-el.clientHeight-80);
  await settle();
  const before=await pending.evaluate(el=>{
    const box=document.getElementById("messages"),top=box.scrollTop;
    document.getElementById("reserved-space").remove();
    const limit=box.scrollHeight-box.clientHeight;
    box.scrollTop+=el.getBoundingClientRect().top-box.getBoundingClientRect().bottom+5;
    const r=el.getBoundingClientRect(),edge=box.getBoundingClientRect().bottom;
    const chosen=box.scrollTop;
    return {top,limit,chosen,clipped:r.top<edge&&r.bottom>edge,focused:el===document.activeElement};
  });
  assert.ok(before.top>before.limit&&before.limit>before.chosen&&before.clipped&&before.focused,JSON.stringify(before));
  await settle();
  assert.equal(await pane.evaluate(el=>el.scrollTop),before.chosen);
  reply.resolve({event:card.event,submitted:true});
  await row.getByText("Sent privately.",{exact:true}).waitFor();await settle();
  assert.equal(await pane.evaluate(el=>el.scrollTop),before.chosen);
  assert.equal(requests.filter(r=>r.action==="respond").length,1);
});

for(const width of [320,1180])test("Agent-authored private DM form uses the ordinary chat response and exact retry at "+width,async t=>{
  const {p,dm,card,history,requests,writes,state}=await mount(t,{width});signedPrivateCard(card,history);
  const delivered=new Map();let lost=true;
  state.hook=body=>{
    if(body.action!=="respond")return;
    if(!delivered.has(body.request_id))delivered.set(body.request_id,structuredClone(body));
    if(lost){lost=false;return {error:"lost-receipt"};}
    return {event:card.event,submitted:true};
  };
  await dm();
  const row=p.locator('#messages [data-message="39"]');
  await row.getByRole("table").waitFor();assert.match(await row.innerText(),/Private · Owner and Sam/);
  const choose=row.getByRole("button",{name:"Choose build",exact:true});
  await choose.press("Enter");const field=row.getByLabel("Build",{exact:true});
  assert.ok(await field.evaluate(el=>el===document.activeElement));await field.selectOption({label:"B"});
  assert.equal(requests.filter(r=>r.action==="respond").length,0);
  await row.getByRole("button",{name:"Send privately",exact:true}).press("Enter");
  const retry=row.getByRole("button",{name:"Retry same response",exact:true});await retry.waitFor();
  assert.ok(await retry.evaluate(el=>el===document.activeElement));await p.keyboard.press("Enter");
  const status=row.getByText("Sent privately.",{exact:true});await status.waitFor();
  assert.ok(await status.evaluate(el=>el===document.activeElement));
  const sent=requests.filter(r=>r.action==="respond");assert.equal(sent.length,2);assert.deepEqual(sent[0],sent[1]);
  assert.deepEqual(sent[0].values,{build:"B"});assert.equal(sent[0].event,39);assert.equal(sent[0].stamp,"signed-private-card");
  assert.equal(delivered.size,1);assert.equal(await row.getByLabel("Build",{exact:true}).count(),0);
  await choose.press("Enter");const cancel=row.getByRole("button",{name:"Cancel",exact:true});
  await cancel.press("Enter");assert.ok(await choose.evaluate(el=>el===document.activeElement));
  await choose.press("Enter");await field.selectOption({label:"A"});
  const started=Promise.withResolvers(),response=Promise.withResolvers();
  state.hook=body=>{if(body.action!=="respond")return;started.resolve();return response.promise;};
  await row.getByRole("button",{name:"Send another privately",exact:true}).press("Enter");await started.promise;
  const draft=p.locator("#draft");await draft.focus();await draft.fill("Keep this separate chat draft.");
  response.resolve({event:card.event,submitted:true});await row.getByText("Sent privately.",{exact:true}).waitFor();
  assert.ok(await draft.evaluate(el=>el===document.activeElement));assert.equal(await draft.inputValue(),"Keep this separate chat draft.");
  assert.equal(requests.filter(r=>r.action==="respond").length,3);
  assert.equal(requests.filter(r=>["call","describe","share","vote"].includes(r.action)).length,0);
  // A pending receipt still owns focus but does not own the reader's scroll.
  // Keep the same response and keyboard retry accessible without jumping back.
  await choose.press("Enter");await field.selectOption({label:"A"});
  const waiting=Promise.withResolvers(),receipt=Promise.withResolvers();
  state.hook=body=>{if(body.action!=="respond")return;waiting.resolve();return receipt.promise;};
  await row.getByRole("button",{name:"Send another privately",exact:true}).press("Enter");await waiting.promise;
  const pending=row.getByText("Sending privately…",{exact:true});
  await pending.waitFor();assert.ok(await pending.evaluate(el=>el===document.activeElement));
  const messages=p.locator("#messages");
  await messages.hover();
  const bottom=await messages.evaluate(el=>el.scrollTop);
  await messages.evaluate((el,start)=>{
    el.addEventListener("scrollend",()=>{
      if(el.scrollTop<start-300)window.privateReadSettled=true;
    });
  },bottom);
  await p.mouse.wheel(0,-500);
  await p.waitForFunction(bottom=>document.querySelector("#messages").scrollTop<bottom-300,bottom);
  await p.waitForFunction(()=>window.privateReadSettled);
  const readPosition=await messages.evaluate(el=>el.scrollTop);
  assert.ok(await pending.evaluate(el=>el.getBoundingClientRect().top>=document.querySelector("#messages").getBoundingClientRect().bottom));
  receipt.resolve({error:"lost-receipt"});await retry.waitFor();
  assert.ok(await retry.evaluate(el=>el===document.activeElement));
  assert.equal(await messages.evaluate(el=>el.scrollTop),readPosition);
  state.hook=body=>body.action==="respond"?{event:card.event,submitted:true}:undefined;
  await retry.press("Enter");await status.waitFor();
  const attempts=requests.filter(r=>r.action==="respond");
  assert.equal(attempts.length,5);assert.deepEqual(attempts[3],attempts[4]);
  // A sliver of pending status is not sufficient permission to jump either.
  await choose.press("Enter");await field.selectOption({label:"B"});
  const clipping=Promise.withResolvers(),confirmation=Promise.withResolvers();
  state.hook=body=>{if(body.action!=="respond")return;clipping.resolve();return confirmation.promise;};
  await row.getByRole("button",{name:"Send another privately",exact:true}).press("Enter");await clipping.promise;
  await pending.waitFor();
  const clippedPosition=await pending.evaluate(el=>{
    const box=document.querySelector("#messages");
    box.scrollTop+=el.getBoundingClientRect().top-box.getBoundingClientRect().bottom+5;
    const r=el.getBoundingClientRect(),edge=box.getBoundingClientRect().bottom;
    if(r.top>=edge||r.bottom<=edge||document.activeElement!==el)throw Error("Expected clipped focused status");
    return box.scrollTop;
  });
  confirmation.resolve({event:card.event,submitted:true});await status.waitFor();
  assert.ok(await status.evaluate(el=>el===document.activeElement));
  assert.equal(await messages.evaluate(el=>el.scrollTop),clippedPosition);
  assert.equal(requests.filter(r=>r.action==="respond").length,6);
  assert.deepEqual(writes,[]);
});

for(const panelSend of [false,true])
test("Private response · chat keeps the inline answer after a receipt from "+(panelSend?"Apps":"another session"),async t=>{
  const {p,dm,card,channel,history,requests,writes,state}=await mount(t,{width:1180,height:760});
  signedPrivateCard(card,history);card.sent=false;delete card.actions[0].inputSchema.properties.build.enum;
  state.hook=b=>b.action==="respond"?{event:card.event,submitted:true}:undefined;
  const sent=()=>requests.filter(b=>b.action==="respond");
  await dm();await p.fill("#draft","Separate chat draft");
  const row=p.locator('#messages [data-message="39"]'),panel=p.locator(".apps-host");
  const field=scope=>scope.getByLabel("Build",{exact:true}),inline=field(row);
  await button(row,"Choose build").click();await inline.fill("Alpha");
  await button(row,"Send privately").waitFor();
  if(panelSend){
    await button(row,"Open").click();await button(panel,"Choose build").click();
    await field(panel).fill("Beta");await button(panel,"Send privately").click();
    await panel.getByText("Sent privately.",{exact:true}).waitFor();
    await p.keyboard.press("Escape");await panel.waitFor({state:"hidden"});
    // The inline button already reflects the local receipt. A nearby post
    // marks when the chat has actually rendered the server's projection.
    history.at(-2).body="The build report is ready.";
  }
  await inline.evaluate(el=>{el.focus();el.setSelectionRange(1,4,"backward");});
  card.sent=true;channel.app_revision++;await p.clock.fastForward(6500);
  if(panelSend)await p.locator('#messages [data-message="38"]').getByText(history.at(-2).body,{exact:true}).waitFor();
  const again=button(row,"Send another privately");await again.waitFor();
  assert.deepEqual(await inline.evaluate(el=>[el.value,el===document.activeElement,el.selectionStart,el.selectionEnd,el.selectionDirection]),
    ["Alpha",true,1,4,"backward"]);
  assert.equal(sent().length,panelSend?1:0);
  await again.press("Enter");await row.getByText("Sent privately.",{exact:true}).waitFor();
  assert.deepEqual(sent().map(b=>b.values),panelSend?[{build:"Beta"},{build:"Alpha"}]:[{build:"Alpha"}]);
  assert.ok(sent().every(b=>b.event===card.event&&b.stamp===card.stamp&&b.button==="choose"));
  if(panelSend)assert.notEqual(sent()[0].request_id,sent()[1].request_id);
  assert.equal(await p.inputValue("#draft"),"Separate chat draft");assert.deepEqual(writes,[]);
});

for(const [width,height,scale,mode] of [[320,340,1,"wheel"],[1180,340,1,"wheel"],[320,340,2,"wheel"],[568,300,2,"wheel"],
  [320,340,1,"boundary"],[1180,340,1,"boundary"],[320,340,1,"pointer"],[320,340,2,"tap"],[1180,340,1,"newer"],
  [320,180,1,"tap"],[320,390,1,"shorter"],[320,340,1,"refocus"],[1180,340,1,"refocus"],[320,340,1,"key"]])test("Signed DM pending receipt · "+mode+" at "+width+"x"+height+" text="+scale,async t=>{
  const {p,dm,card,history,requests,writes,state}=await mount(t,{width,height});signedPrivateCard(card,history);await dm();
  const row=p.locator('#messages [data-message="39"]'),pane=p.locator("#messages"),draft=p.locator("#draft");
  await row.getByRole("table").waitFor();await draft.fill("Keep this separate draft.");
  if(scale===2)await row.evaluate(()=>{
    const sheet=[...document.styleSheets].find(s=>s.href?.endsWith("/apps.css"));
    for(const [s,size] of [[".ap-card",28],[".ap-card .ap-copy strong",28],[".ap-card .ap-copy small,.ap-card .ap-snapshot,.ap-card .ap-hint",24],
      [".ap-card .ap-btn",28],[".ap-card .ap-field",28],[".ap-card .ap-field :is(input,select)",32],[".ap-card [role=status]",26]])
      sheet.insertRule(s+"{font-size:"+size+"px!important}",sheet.cssRules.length);
  });
  const choose=row.getByRole("button",{name:"Choose build",exact:true}),field=row.getByLabel("Build",{exact:true}),
    send=row.getByRole("button",{name:"Send privately",exact:true}),notice=row.locator(".ap-card>[role=status]"),
    retry=row.getByRole("button",{name:"Retry same response",exact:true});
  const started=Promise.withResolvers(),completion=Promise.withResolvers();t.after(()=>completion.resolve({error:"Synthetic lost receipt"}));
  state.hook=body=>{if(body.action!=="respond")return;started.resolve();return completion.promise;};
  await choose.focus();await p.keyboard.press("Enter");await field.selectOption({label:"B"});
  if(mode==="pointer")await send.click();
  else if(mode==="tap")await send.tap();
  else{await nextAction(p);assert.ok(await send.evaluate(el=>el===document.activeElement));await p.keyboard.press("Enter");}
  await started.promise;await notice.getByText("Sending privately…",{exact:true}).waitFor();
  const geometry=target=>target.evaluate(el=>{
    const pane=document.querySelector("#messages"),pr=pane.getBoundingClientRect(),r=el.getBoundingClientRect(),
      top=Math.max(0,pr.top+pane.clientTop),bottom=Math.min(innerHeight,pr.top+pane.clientTop+pane.clientHeight);
    return {focus:el===document.activeElement,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),
      full:r.top>=top-.5&&r.bottom<=bottom+.5,y:pane.scrollTop,limit:pane.scrollHeight-pane.clientHeight,slack:bottom-r.bottom};
  });
  if(mode==="shorter")await resizeViewport(p,width,180);
  if(mode==="shorter"||mode==="tap")await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  const before=await geometry(notice);assert.ok(before.focus&&before.full&&before.hit,JSON.stringify(before));
  const moving=mode==="wheel"||mode==="key";
  if(moving||mode==="boundary"){
    await pane.evaluate((el,key)=>{window.receiptGesture=false;el.addEventListener(key?"keydown":"wheel",e=>receiptGesture=e.isTrusted,{once:true,capture:true});},mode==="key");
    // Hold through the first native scroll frame, as in cloud_portal.
    if(mode==="key")await scrollUp(p);
    else{
      // Keep the entire pending status in view, with only a small reading
      // margin. A later Retry is taller, but must not steal this viewport.
      const delta=mode==="boundary"?70:-Math.floor(before.slack-5);
      assert.ok(mode==="boundary"?Math.abs(before.y-before.limit)<=1:delta<=-8,JSON.stringify({before,delta}));
      await pane.hover();await p.mouse.wheel(0,delta);
    }
    await p.waitForFunction(()=>receiptGesture===true);
    if(moving)await p.waitForFunction(y=>document.querySelector("#messages").scrollTop<y-3,before.y);
    assert.ok(await pane.evaluate(async el=>{
      let last=el.scrollTop,stable=0;
      for(let i=0;i<90&&stable<4;i++){await new Promise(requestAnimationFrame);const y=el.scrollTop;stable=y===last?stable+1:0;last=y;}
      return stable===4;
    }),"Native reader scroll settles");
  }else if(mode==="newer"||mode==="refocus"){
    await draft.click();assert.ok(await draft.evaluate(el=>el===document.activeElement));
    if(mode==="refocus")await notice.click();
  }
  const chosen=await geometry(notice);
  if(moving)assert.ok(chosen.focus&&chosen.full&&chosen.hit&&chosen.y<before.y-3,JSON.stringify({before,chosen}));
  if(mode==="boundary")assert.equal(chosen.y,before.y);
  if(mode==="refocus")assert.ok(chosen.focus&&chosen.full&&chosen.hit,JSON.stringify(chosen));
  completion.resolve({error:"Synthetic lost receipt"});await retry.waitFor();
  const after=await geometry(retry);
  if(mode==="newer")assert.ok(await draft.evaluate(el=>el===document.activeElement));
  else if(mode==="refocus"){
    assert.ok(await notice.evaluate(el=>el===document.activeElement));
    await nextAction(p);assert.ok(await retry.evaluate(el=>el===document.activeElement));
  }else{
    assert.ok(after.focus,JSON.stringify(after));
    if(moving)assert.equal(after.y,chosen.y,JSON.stringify({before,chosen,after}));
    else assert.ok(after.full&&after.hit,JSON.stringify(after));
  }
  const responses=requests.filter(r=>r.action==="respond");assert.equal(responses.length,1);
  assert.deepEqual([responses[0].event,responses[0].stamp,responses[0].button,responses[0].values],[39,"signed-private-card","choose",{build:"B"}]);
  if(mode==="tap"){
    const second=Promise.withResolvers();t.after(()=>second.resolve({error:"Lost retry receipt"}));
    state.hook=body=>body.action==="respond"?second.promise:undefined;
    await retry.tap();await notice.getByText("Sending privately…",{exact:true}).waitFor();
    assert.ok(await notice.evaluate(el=>el===document.activeElement));
    second.resolve({error:"Lost retry receipt"});await retry.waitFor();
    const repeated=await geometry(retry);
    assert.ok(repeated.focus&&repeated.hit&&repeated.full,JSON.stringify(repeated));
    assert.deepEqual(requests.filter(r=>r.action==="respond"),[responses[0],responses[0]]);
  }
  assert.equal(await draft.inputValue(),"Keep this separate draft.");assert.deepEqual(writes,[]);
});

for(const [height,dir,early,large,change] of [[180,"ltr",false],[240,"rtl",true],[180,"rtl",false,true],
  [181,"ltr",false,true,"sent"],[340,"rtl",false,true,"resize"]])
test("Signed DM receipt · a second tap at Send stays on the receipt at "+height+" "+dir,async t=>{
  const {p,dm,card,history,requests,writes,state}=await mount(t,{width:320,height});signedPrivateCard(card,history);await dm();
  await p.evaluate(dir=>document.documentElement.dir=dir,dir);
  const row=p.locator('#messages [data-message="39"]'),draft=p.locator("#draft"),notice=row.locator(".ap-card>[role=status]"),
    send=row.getByRole("button",{name:"Send privately",exact:true}),retry=row.getByRole("button",{name:"Retry same response",exact:true});
  await row.getByRole("table").waitFor();await draft.fill("Keep this separate draft.");
  if(large)await row.evaluate(()=>{
    const sheet=[...document.styleSheets].find(s=>s.href?.endsWith("/apps.css"));
    sheet.insertRule(".ap-card .ap-btn{font-size:28px!important}",sheet.cssRules.length);
    sheet.insertRule(".ap-card [role=status]{font-size:26px!important}",sheet.cssRules.length);
  });
  await row.getByRole("button",{name:"Choose build",exact:true}).press("Enter");await row.getByLabel("Build",{exact:true}).selectOption({label:"B"});
  const first=Promise.withResolvers(),lost={error:"Synthetic lost receipt"};t.after(()=>first.resolve(lost));
  let attempts=0;state.hook=body=>body.action!=="respond"?undefined:++attempts===1?first.promise:{event:card.event,submitted:true};
  await send.scrollIntoViewIfNeeded();const button=await send.boundingBox();
  const x=button.x+(early?2:button.width/2),y=button.y+button.height/2;
  if(change==="sent")first.resolve({event:card.event,submitted:true});
  await p.touchscreen.tap(x,y);
  if(change==="sent")await notice.getByText("Sent privately.",{exact:true}).waitFor();
  else if(early){first.resolve(lost);await retry.waitFor();}
  else await notice.getByText("Sending privately…",{exact:true}).waitFor();
  await p.touchscreen.tap(x,y);
  assert.ok(await notice.evaluate(el=>el.contains(document.activeElement)));
  assert.equal(await p.locator(".apps-host").isVisible(),false);
  if(change==="resize")await resizeViewport(p,320,180);
  if(change)assert.ok(await notice.evaluate(async el=>{
    await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
    const {elementPlacement}=await import("/ui.js");
    return el===document.activeElement&&elementPlacement(el)?.full;
  }));
  if(change==="sent"){
    await row.getByRole("button",{name:"Open",exact:true}).tap();await p.locator(".apps-host").waitFor();
    await p.keyboard.press("Escape");await p.locator(".apps-host").waitFor({state:"hidden"});
    assert.equal(attempts,1);assert.equal(await draft.inputValue(),"Keep this separate draft.");assert.deepEqual(writes,[]);
    return;
  }
  first.resolve(lost);await retry.waitFor();
  const area=await retry.boundingBox();assert.ok(area.width>=44&&area.height>=44);
  assert.ok(area.x>=button.x+button.width||area.x+area.width<=button.x);
  assert.ok(await retry.evaluate(el=>{
    const r=el.getBoundingClientRect();return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  }));
  assert.equal(attempts,1);
  await retry.tap();await notice.getByText("Sent privately.",{exact:true}).waitFor();
  const sent=requests.filter(r=>r.action==="respond");assert.equal(sent.length,2);assert.deepEqual(sent[1],sent[0]);
  assert.equal(await draft.inputValue(),"Keep this separate draft.");assert.deepEqual(writes,[]);
});

for(const mode of ["inline resize","inline reader after resize","full resize","full modal resize","full reader resize","full newer resize","full refocus resize","retry resize","clipped origin"])test("Signed card owned receipt · "+mode,async t=>{
  const full=mode.startsWith("full "),retrying=mode==="retry resize",clipped=mode==="clipped origin";
  const readerBefore=mode==="full reader resize",newer=mode==="full newer resize",refocus=mode==="full refocus resize";
  const {p,dm,card,history,requests,writes,state}=await mount(t,{width:clipped?320:mode==="full modal resize"?568:1180,height:420});
  signedPrivateCard(card,history);if(full)card.data.rows=Array.from({length:10},(_,i)=>["Build "+(i+1),"Ready for review"]);
  await dm();const row=p.locator('#messages [data-message="39"]'),draft=p.locator("#draft");await row.getByRole("table").waitFor();
  await draft.fill("Keep this separate draft.");
  if(full)await row.getByRole("button",{name:"Open",exact:true}).press("Enter");
  const box=full?p.locator(".apps-host"):row,pane=full?box.locator(".ap-scroll"):p.locator("#messages");
  const choose=box.getByRole("button",{name:"Choose build",exact:true}),field=box.getByLabel("Build",{exact:true}),
    send=box.getByRole("button",{name:"Send privately",exact:true}),notice=box.locator(".ap-card>[role=status]"),
    retry=box.getByRole("button",{name:"Retry same response",exact:true});await choose.waitFor();
  if(mode==="inline resize")await row.evaluate(()=>{
    const sheet=[...document.styleSheets].find(s=>s.href?.endsWith("/apps.css"));
    for(const [s,size] of [[".ap-card",28],[".ap-card .ap-copy strong",28],[".ap-card .ap-copy small,.ap-card .ap-snapshot,.ap-card .ap-hint",24],
      [".ap-card .ap-btn",28],[".ap-card .ap-field",28],[".ap-card .ap-field :is(input,select)",32],[".ap-card [role=status]",26]])
      sheet.insertRule(s+"{font-size:"+size+"px!important}",sheet.cssRules.length);
  });
  const geometry=target=>target.evaluate(el=>{
    const pane=el.closest(".ap-scroll,#messages"),p=pane.getBoundingClientRect(),r=el.getBoundingClientRect(),
      top=Math.max(0,p.top+pane.clientTop),bottom=Math.min(innerHeight,p.top+pane.clientTop+pane.clientHeight);
    return {focus:el===document.activeElement,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),
      full:r.top>=top-.5&&r.bottom<=bottom+.5,y:pane.scrollTop,max:pane.scrollHeight-pane.clientHeight,top:r.top,bottom:r.bottom,paneTop:top,paneBottom:bottom};
  });
  await choose.focus();await p.keyboard.press("Enter");await field.selectOption({label:"B"});await nextAction(p);
  const origin=await geometry(send);assert.ok(origin.focus&&origin.full&&origin.hit,JSON.stringify(origin));
  await pane.evaluate(el=>{window.signedResizeTrace={reveals:[],wheel:[]};el.addEventListener("wheel",e=>{if(e.isTrusted)signedResizeTrace.wheel.push(e.deltaY);},{capture:true,passive:true});
    const original=Element.prototype.scrollIntoView;Element.prototype.scrollIntoView=function(...args){if(el.contains(this)&&this.closest(".ap-card"))signedResizeTrace.reveals.push(this.textContent);return original.apply(this,args);};});
  if(clipped){
    await pane.hover();await p.mouse.wheel(0,-Math.max(45,Math.ceil(origin.paneBottom-origin.bottom+15)));
    await p.waitForFunction(y=>document.querySelector("#messages").scrollTop<y-20,origin.y);await p.waitForTimeout(180);
    const chosen=await geometry(send);assert.ok(chosen.focus&&!chosen.full,JSON.stringify({origin,chosen}));
  }
  const started=Promise.withResolvers(),completion=Promise.withResolvers();t.after(()=>completion.resolve({error:"Synthetic lost receipt"}));
  let attempt=0;state.hook=body=>{if(body.action!=="respond")return;if(retrying&&!attempt++)return {error:"First receipt lost"};started.resolve();return completion.promise;};
  await p.keyboard.press("Enter");
  if(retrying){await retry.waitFor();assert.ok(await retry.evaluate(el=>el===document.activeElement));await p.keyboard.press("Enter");}
  await started.promise;await notice.getByText("Sending privately…",{exact:true}).waitFor();
  const parked=await geometry(notice);assert.ok(parked.focus,JSON.stringify(parked));
  const close=full?box.getByRole("button",{name:"Close Apps",exact:true}):null;
  if(clipped)assert.deepEqual(await p.evaluate(()=>signedResizeTrace.reveals),[]);
  else assert.ok(parked.full&&parked.hit,JSON.stringify(parked));
  if(readerBefore){
    await pane.hover();await p.mouse.wheel(0,-70);await p.waitForFunction(y=>document.querySelector(".apps-host .ap-scroll").scrollTop<y-30,parked.y);await p.waitForTimeout(180);
  }
  if(newer||refocus){
    for(let i=0;i<5&&!await close.evaluate(el=>el===document.activeElement);i++)await nextAction(p,true);
    assert.ok(await close.evaluate(el=>el===document.activeElement));
    if(refocus){await notice.click();assert.ok(await notice.evaluate(el=>el===document.activeElement));}
  }
  await p.evaluate(()=>signedResizeTrace.reveals.length=0);
  if(!clipped){
    await resizeViewport(p,320,340);
    await p.waitForTimeout(180);
  }
  const resized=await geometry(notice);
  if(newer)assert.ok(await close.evaluate(el=>el===document.activeElement));
  else if(readerBefore||refocus||clipped)assert.ok(resized.focus,JSON.stringify({parked,resized}));
  else assert.ok(resized.focus&&resized.full&&resized.hit,JSON.stringify({parked,resized}));
  if(readerBefore||newer||refocus||clipped)assert.deepEqual(await p.evaluate(()=>signedResizeTrace.reveals),[]);
  await p.evaluate(()=>signedResizeTrace.reveals.length=0);
  if(mode==="inline reader after resize"){
    await pane.hover();await p.mouse.wheel(0,-40);await p.waitForFunction(y=>document.querySelector("#messages").scrollTop<y-10,resized.y);await p.waitForTimeout(180);
  }
  const chosen=await geometry(notice);if(!newer)assert.ok(chosen.focus,JSON.stringify(chosen));
  completion.resolve(retrying?{event:card.event,submitted:true}:{error:"Synthetic lost receipt"});const target=retrying?box.getByText("Sent privately.",{exact:true}):retry;
  await target.waitFor();const after=await geometry(target),trace=await p.evaluate(()=>signedResizeTrace);console.log("SIGNED_CARD_OWNED_RESIZE",JSON.stringify({mode,origin,parked,resized,chosen,after,trace}));
  if(newer){assert.ok(await close.evaluate(el=>el===document.activeElement));assert.deepEqual(trace.reveals,[]);}
  else if(refocus){assert.ok(await notice.evaluate(el=>el===document.activeElement));assert.deepEqual(trace.reveals,[]);await nextAction(p);assert.ok(await retry.evaluate(el=>el===document.activeElement));}
  else{
    assert.ok(after.focus,JSON.stringify(after));
    if(mode==="inline reader after resize"||readerBefore||clipped){assert.deepEqual(trace.reveals,[]);assert.ok(Math.abs(after.y-Math.min(chosen.y,after.max))<=1,JSON.stringify({chosen,after}));}
    else assert.ok(after.full&&after.hit,JSON.stringify(after));
  }
  const responses=requests.filter(r=>r.action==="respond");assert.equal(responses.length,retrying?2:1);if(retrying)assert.deepEqual(responses[0],responses[1]);
  assert.deepEqual([responses[0].event,responses[0].stamp,responses[0].button,responses[0].values],[39,"signed-private-card","choose",{build:"B"}]);
  assert.equal(await draft.inputValue(),"Keep this separate draft.");assert.deepEqual(writes,[]);
});

for(const [role,width,to,mode] of [
  ["owner",320,568,"wheel"],["owner",1320,320,"wheel return"],["owner",1320,320,"stationary"],
  ["owner",320,568,"stationary"],["participant",320,568,"wheel"],["participant",1320,320,"wheel return"],
  ["participant",1320,320,"stationary"],["owner",320,568,"newer"],["owner",1320,320,"refocus"],
  ["participant",320,568,"shared"],["owner",320,568,"shared away"],["owner",320,568,"shared return"]
])test("Chooser pending reader rotation · "+role+" "+width+"→"+to+" "+mode,async t=>{
  const {p,dm,state,app,requests,writes,channel}=await mount(t,{role,width,height:240});if(role==="owner")await dm();
  const items=[app,...Array.from({length:7},(_,i)=>({...app,id:"rotation-fixture-"+i,name:"App "+(i+1)}))];let gate;
  state.hook=d=>{if(d.action!=="catalog")return null;if(gate){const next=gate;gate=null;next.started.resolve(d);return next.response.promise;}
    return {items,pins:[],next:null};};
  const selector=role==="owner"?"#send":".ph-main",draft=p.locator(role==="owner"?"#draft":".ph-main textarea");await draft.fill("Unsent synthetic draft");
  await p.locator(selector+" .apps-add").press("Enter");
  const chooser=p.locator(".apps-chooser"),search=chooser.getByRole("searchbox"),list=chooser.locator(".apps-found"),rows=list.locator(".apps-result");
  await rows.nth(1).waitFor();await search.press("ArrowDown");await nextAction(p);
  assert.ok(await rows.nth(1).evaluate(el=>el===document.activeElement));await rows.nth(1).scrollIntoViewIfNeeded();
  const measure=()=>chooser.evaluate(async e=>{
    const {elementPlacement}=await import("/ui.js"),l=e.querySelector(".apps-found"),f=document.activeElement,r=f.getBoundingClientRect(),place=elementPlacement(f);
    const hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2),m=e.getBoundingClientRect();
    return {name:f.querySelector("strong")?.textContent,focus:f.className||f.tagName,menuY:e.scrollTop,menuMax:e.scrollHeight-e.clientHeight,
      listY:l.scrollTop,listMax:l.scrollHeight-l.clientHeight,full:place?.full,hit:hit===f||f.contains(hit),rect:[r.top,r.bottom],clip:place?.clip,
      menu:[m.top+e.clientTop,m.top+e.clientTop+e.clientHeight],viewport:[innerWidth,innerHeight],setters:window.chooserRotationSetters||[],
      reveals:window.chooserRotationReveals||[],wheels:window.chooserRotationWheels||[]};
  });
  const initial=await measure();assert.equal(initial.name,items[1].name);assert.ok(initial.full&&initial.hit,JSON.stringify(initial));
  const n=requests.filter(d=>d.action==="catalog").length,held=gate={started:Promise.withResolvers(),response:Promise.withResolvers()};t.after(()=>held.response.resolve({items,pins:[],next:null}));
  channel.app_revision++;await p.clock.fastForward(6500);assert.deepEqual(await held.started.promise,{action:"catalog",query:""});
  const parked=await measure();assert.equal(parked.focus,"SMALL");assert.ok(parked.full&&parked.hit,JSON.stringify(parked));assert.equal(await rows.count(),0);
  await chooser.evaluate(e=>{window.chooserRotationWheels=[];e.addEventListener("wheel",event=>chooserRotationWheels.push(event.isTrusted),{capture:true,passive:true});});
  async function wheel(target){
    const point=await chooser.evaluate(e=>{
      const m=e.getBoundingClientRect(),top=Math.max(0,m.top+e.clientTop),bottom=Math.min(innerHeight,m.top+e.clientTop+e.clientHeight);
      for(const child of e.querySelectorAll("input,.apps-browse,.apps-shared")){
        const r=child.getBoundingClientRect(),x=r.x+r.width/2,y=(Math.max(top,r.top)+Math.min(bottom,r.bottom))/2;
        if(Math.min(bottom,r.bottom)>Math.max(top,r.top)+2&&child.contains(document.elementFromPoint(x,y)))return {x,y};
      }
    });assert.ok(point);const prior=await measure();await p.mouse.move(point.x,point.y);await p.mouse.wheel(0,target>prior.menuY?1000:-1000);
    await p.waitForFunction(y=>Math.abs(document.querySelector(".apps-chooser").scrollTop-y)<=1,target);await p.waitForTimeout(90);
  }
  if(mode.startsWith("wheel")){
    assert.ok(parked.menuMax>2,JSON.stringify(parked));
    if(mode==="wheel return"&&parked.menuY!==0)await wheel(0);
    if(mode==="wheel return"||parked.menuY===0){await wheel(parked.menuMax);assert.ok((await measure()).menuY>2);}
    await wheel(0);const reader=await measure();assert.equal(reader.menuY,0);
    assert.ok(reader.wheels.length>=(mode==="wheel return"?2:1)&&reader.wheels.every(Boolean));
  }
  if(mode==="newer"||mode==="refocus"||mode.startsWith("shared")){
    await nextAction(p);assert.match((await measure()).focus,/apps-browse/);
    if(mode.startsWith("shared")){
      await nextAction(p);assert.match((await measure()).focus,/apps-shared/);
      if(mode!=="shared")await wheel(0);
      if(mode==="shared return")await wheel(parked.menuMax);
    }
    if(mode==="refocus"){await list.locator("small").click();assert.equal((await measure()).focus,"SMALL");}
  }
  const chosen=await measure();
  await chooser.evaluate(e=>{
    const desc=Object.getOwnPropertyDescriptor(Element.prototype,"scrollTop");window.chooserRotationSetters=[];window.chooserRotationReveals=[];
    const reveal=Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView=function(...args){if(e.contains(this)&&this.matches(".apps-found>small,.apps-result"))chooserRotationReveals.push(this.className||this.tagName);return reveal.apply(this,args);};
    Object.defineProperty(e,"scrollTop",{configurable:true,get(){return desc.get.call(this);},set(value){
      chooserRotationSetters.push({from:desc.get.call(this),to:value,focus:document.activeElement.tagName});return desc.set.call(this,value);}});
  });
  await p.setViewportSize({width:to,height:200});await p.waitForFunction(w=>innerWidth===w&&innerHeight===200,to);await p.clock.fastForward(50);await p.waitForTimeout(100);
  const rotated=await measure();
  if(process.env.STUDIO_387_CAPTURE&&role==="owner")await p.screenshot({path:"/tmp/simplify-387-chooser-"+process.env.STUDIO_387_CAPTURE+"-"+width+"-"+mode.replaceAll(" ","-")+"-pending.png"});
  const response=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON().action==="catalog");
  held.response.resolve({items:[items[2],{...items[1],name:"Renamed exact app"},items[0],...items.slice(3)],pins:[],next:null});await response;await rows.first().waitFor();
  const after=await measure();if(process.env.STUDIO_387_CAPTURE&&role==="owner")await p.screenshot({path:"/tmp/simplify-387-chooser-"+process.env.STUDIO_387_CAPTURE+"-"+width+"-"+mode.replaceAll(" ","-")+"-after.png"});
  console.log("CHOOSER_PENDING_ROTATION",JSON.stringify({role,width,to,mode,initial,parked,chosen,rotated,after}));
  assert.equal(requests.filter(d=>d.action==="catalog").length,n+1);assert.ok(requests.every(d=>["catalog","shared"].includes(d.action)));assert.deepEqual(writes,[]);assert.equal(await draft.inputValue(),"Unsent synthetic draft");
  if(mode.startsWith("wheel")){
    assert.equal(after.name,"Renamed exact app");assert.equal(rotated.menuY,Math.min(chosen.menuY,rotated.menuMax));
    assert.deepEqual(rotated.setters,[]);assert.deepEqual(after.reveals,[]);
    assert.equal(after.menuY,Math.min(chosen.menuY,after.menuMax));assert.equal(after.listY,Math.min(initial.listY,after.listMax));
  }else if(mode==="stationary"){
    assert.ok(rotated.full&&rotated.hit,JSON.stringify(rotated));
    assert.equal(after.name,"Renamed exact app");assert.ok(after.full&&after.hit&&after.rect[0]>=after.menu[0]&&after.rect[1]<=after.menu[1],JSON.stringify(after));
  }else{
    assert.deepEqual(after.reveals,[]);
    if(mode==="refocus")assert.equal(after.focus,"INPUT");
    else{
      assert.equal(after.focus,mode==="newer"?"apps-browse":"apps-shared");
      if(mode==="shared away"){
        assert.equal(after.menuY,0);assert.equal(after.hit,false);
        await p.keyboard.press("Enter");await p.clock.runFor(100);
        const shown=await measure();
        assert.ok(shown.full&&shown.hit&&shown.focus===after.focus);
        assert.ok(await chooser.isVisible());assert.deepEqual(writes,[]);
      }else assert.ok(after.full&&after.hit,JSON.stringify(after));
    }
  }
});

for(const [width,missing] of [[320,false],[1180,false],[320,true]])test("A changed personal app grant requires a fresh deliberate enable at "+width+(missing?" without a witness":""),async t=>{
  const {p,app,requests,writes}=await mount(t,{width,height:640});
  app.enabled=false;if(!missing)app.preference_stamp="reviewed-grant-old";
  await button(p,"Find & apps").click();
  await p.locator(".apps-host .ap-row").first().click();
  await button(p,"Enable app").waitFor();
  const saves=[],refusal="App access changed. Refresh Apps before changing this setting.";
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action!=="preferences")return route.fallback();
    saves.push(body);
    if(saves.length===1){
      app.preference_stamp="reviewed-grant-current";
      return route.fulfill({status:409,json:{error:refusal}});
    }
    assert.equal(body.preference_stamp,app.preference_stamp);
    app.enabled=body.enabled??app.enabled;
    app.pinned=body.pinned??app.pinned;
    app.subscribed=body.subscribed??app.subscribed;
    return route.fulfill({json:{item:app}});
  });
  const readback=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().method()==="POST"&&
    r.request().postDataJSON()?.action==="catalog"&&r.request().postDataJSON()?.query===app.id);
  await button(p,"Enable app").click();
  await readback;
  await button(p,"Enable app").waitFor();
  await p.waitForFunction(()=>[...document.querySelectorAll(".apps-host button")].some(b=>b.textContent==="Enable app"&&!b.disabled));
  assert.equal(saves.length,1,"409 requires a fresh deliberate choice, not replay");
  assert.equal(saves[0].preference_stamp,missing?undefined:"reviewed-grant-old");
  assert.equal(app.enabled,false);
  assert.ok(!requests.some(d=>["call","tools","describe","share"].includes(d.action)));
  await button(p,"Enable app").click();
  await p.getByText("Enabled for you",{exact:false}).waitFor();
  assert.equal(saves.length,2);
  assert.equal(saves[1].preference_stamp,"reviewed-grant-current");
  assert.equal(app.enabled,true);
  assert.deepEqual(writes,[]);
  assert.ok(!requests.some(d=>["call","share","vote"].includes(d.action)));
});

const conflictCases=["owner","participant"].flatMap(role=>[320,1180].flatMap(width=>
  ["review","newer focus","close view","pending forward","pending reverse","pending wait"].map(mode=>[role,width,mode])));
conflictCases.push(["owner",320,"newer Back"],["participant",1180,"newer Back"],
  ["owner",1180,"newer Expand"],["participant",1180,"newer Expand"]);
for(const [role,width,mode] of conflictCases)
test("A changed app permission retains the exact conflict and newer choice · "+role+" "+width+" "+mode,async t=>{
  const {p,app,requests,writes}=await mount(t,{role,width,height:640});
  app.enabled=false;app.preference_stamp="reviewed-grant-old";
  const panel=p.locator(".apps-host"),enable=button(p,"Enable app"),close=button(p,"Close Apps"),
    refusal="App access changed. Refresh Apps before changing this setting.";
  const newer=mode==="newer Back"?button(p,"Back"):mode==="newer Expand"?button(p,"Expand app"):close;
  async function openApp(){
    const find=button(p,"Find & apps");
    if(role==="participant"&&width===320&&!await find.isVisible())await p.locator(".ph-main button.ph-mobile").press("Enter");
    await find.press("Enter");await panel.locator(".ap-row").first().press("Enter");await enable.waitFor();
  }
  await openApp();
  assert.match(await panel.innerText(),/You choose when to run privately and share permitted results/);
  const saves=[],held=Promise.withResolvers(),checking=Promise.withResolvers();
  t.after(()=>held.resolve());
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action==="catalog"&&body.query===app.id&&saves.length===1){checking.resolve();await held.promise;}
    if(body.action!=="preferences")return route.fallback();
    saves.push(body);
    if(saves.length===1){
      // The same external installation and current personal grant, but
      // a new grant witness after sharing permission was removed.
      app.preference_stamp="reviewed-grant-current";app.permissions={...app.permissions,present:false};
      return route.fulfill({status:409,json:{error:refusal}});
    }
    assert.equal(body.preference_stamp,app.preference_stamp);
    app.enabled=body.enabled;return route.fulfill({json:{item:app}});
  });
  const readback=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().method()==="POST"&&
    r.request().postDataJSON()?.action==="catalog"&&r.request().postDataJSON()?.query===app.id);
  await enable.focus();await p.keyboard.press("Enter");await checking.promise;
  await panel.getByRole("status").filter({hasText:refusal}).waitFor();
  assert.equal(saves.length,1);assert.equal(saves[0].preference_stamp,"reviewed-grant-old");
  const destination=()=>panel.evaluate(root=>{
    const el=document.activeElement;
    if(el===document.body&&!document.hasFocus())return "browser";
    if(!document.hasFocus()||!root.contains(el)||el.matches(":disabled")||!el.matches(":focus-visible"))return null;
    return el.dataset.panelControl||[root,...root.querySelectorAll(".ap-panel,.ap-top,.ap-tabs,.ap-scroll,.ap-content,.ap-bar")].find(node=>node===el)?.className;
  });
  let departure;
  if(mode.startsWith("pending")){
    const notice=panel.getByRole("status").filter({hasText:refusal});
    assert.ok(await notice.evaluate(el=>el===document.activeElement&&el.tabIndex===-1&&document.hasFocus()));
    if(mode!=="pending wait"){
      await p.keyboard.press(mode==="pending reverse"?"Shift+Tab":"Tab");
      departure=await destination();assert.ok(departure,"One native key must reach a panel control or leave the document");
    }
  }else if(mode!=="review"){
    // Move native keyboard focus during the held authorization read, not
    // by assigning focus to the intended newer control after settlement.
    // The header precedes the disabled control. Tab past the last
    // action can put keyboard focus in the browser's own toolbar.
    for(let i=0;i<12&&!await newer.evaluate(e=>e===document.activeElement);i++)await nextAction(p,true);
    assert.ok(await newer.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
    if(mode==="close view"){await p.keyboard.press("Enter");await panel.waitFor({state:"hidden"});}
  }
  held.resolve();await (await readback).finished();
  assert.equal(saves.length,1,"The rejected gesture must never be replayed");assert.equal(app.enabled,false);
  assert.ok(!requests.some(d=>["call","tools","describe","share","vote"].includes(d.action)));
  if(mode==="close view"){
    assert.ok(await panel.isHidden(),"Late readback must not reopen the departed app");
    await openApp();
    assert.equal(await panel.getByRole("status").filter({hasText:refusal}).count(),0,"A fresh opening must not inherit another view's refusal");
  }else{
    await panel.getByText(/You can run privately\. Sharing is unavailable\./).waitFor();
    await p.waitForFunction(()=>[...document.querySelectorAll(".apps-host button")].some(b=>b.textContent==="Enable app"&&!b.disabled));
    if(mode.startsWith("newer"))assert.ok(await newer.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")),"Keep the actual newer header focus across the refreshed app");
    if(departure)assert.equal(await destination(),departure,"The permission check must respect the newer focus");
    if(mode==="pending wait")assert.ok(await panel.locator(".ap-heading").evaluate(el=>el===document.activeElement));
    const status=panel.getByRole("status").filter({hasText:refusal});
    assert.equal(await status.count(),1,"Current changed permission must keep the explicit rejected-gesture reason");
    assert.ok(await status.isVisible());
  }
  assert.match(await panel.innerText(),/Off for you/);
  await enable.focus();await p.keyboard.press("Enter");await panel.getByText(/Enabled for you/).waitFor();
  assert.equal(saves.length,2);assert.equal(saves[1].preference_stamp,"reviewed-grant-current");
  assert.equal(await panel.getByRole("status").filter({hasText:refusal}).count(),0,"A later deliberate choice retires the old refusal");
  assert.deepEqual(writes,[]);assert.ok(!requests.some(d=>["call","share","vote"].includes(d.action)));
});


for(const role of ["owner","participant"])for(const width of [320,1180])for(const mode of ["wait","Back","Expand app","Close Apps","depart"])
for(const lost of [false,true])
test("Accepted app preference keeps actual newer focus · "+role+" "+width+" "+mode+(lost?" after response loss":""),async t=>{
 const {p,app,state,requests,writes}=await mount(t,{role,width,height:640});app.enabled=false;app.preference_stamp="accepted-grant-current";
 const panel=p.locator(".apps-host"),enable=button(p,"Enable app"),find=button(p,"Find & apps");
 if(role==="participant"&&width===320&&!await find.isVisible())await p.locator(".ph-main button.ph-mobile").press("Enter");
 await find.press("Enter");await panel.locator(".ap-row").first().press("Enter");await enable.waitFor();
 const held=Promise.withResolvers(),started=Promise.withResolvers();const saves=[];t.after(()=>held.resolve());
 const save=async d=>{
   saves.push(d);started.resolve();await held.promise;
   app.enabled=d.enabled;
   return {item:app};
 };
 const preference=req=>req.url().includes("op=apps")&&req.method()==="POST"&&req.postDataJSON()?.action==="preferences";
 const response=lost?p.waitForEvent("requestfailed",preference):p.waitForResponse(r=>preference(r.request()));
 const lookups=()=>requests.filter(d=>d.action==="catalog"&&d.query===app.id).length;
 const before=lookups();
 if(lost)await p.route("**/api/studio?op=apps",async route=>{
   if(!preference(route.request()))return route.fallback();
   await save(route.request().postDataJSON());
   await route.abort("failed");
 });
 else state.hook=d=>d.action==="preferences"?save(d):null;
 await enable.focus();await p.keyboard.press("Enter");await started.promise;
 const status=panel.getByRole("status").filter({hasText:"Saving"});await status.waitFor();
 assert.ok(await status.evaluate(e=>e===document.activeElement&&e.tabIndex===-1&&document.hasFocus()));
 assert.equal(saves.length,1);assert.equal(saves[0].app,app.id);assert.equal(saves[0].revision,app.revision);assert.equal(saves[0].preference_stamp,"accepted-grant-current");assert.equal(saves[0].enabled,true);
 let target;
 if(mode!=="wait"){
  target=button(p,mode==="depart"?"Close Apps":mode);
  for(let i=0;i<12&&!await target.evaluate(e=>e===document.activeElement);i++)await nextAction(p,mode!=="Back"&&mode!=="Expand app");
  assert.ok(await target.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
  if(mode==="depart"){await p.keyboard.press("Enter");await panel.waitFor({state:"hidden"});await p.evaluate(()=>window.__acceptedDeparture=document.activeElement);}
 }
 held.resolve();
 if(lost)await response;else await (await response).finished();
 if(mode==="depart"){
   await p.clock.fastForward(200);await p.waitForTimeout(120);
   assert.ok(await p.evaluate(()=>document.activeElement===window.__acceptedDeparture));assert.ok(await panel.isHidden());
 }else{
   await panel.getByText(/Enabled for you/).waitFor();
   if(lost)assert.equal(lookups()-before,1,"Read the current grant once after losing the response");
   if(mode==="wait")assert.ok(await panel.locator(".ap-heading").evaluate(e=>e===document.activeElement));
   else assert.ok(await target.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")),"Successful readback must keep the actual newer header focus");
 }
 assert.equal(saves.length,1);assert.equal(app.enabled,true);assert.deepEqual(writes,[]);assert.ok(!requests.some(d=>["call","share","vote","respond"].includes(d.action)));
});

for(const [role,width] of [["owner",320],["participant",1180]])for(const mode of ["current Pin","removed Pin","reversed Pin","newer Close"])
test("An enabled app conflict retains only the current newer control · "+role+" "+width+" "+mode,async t=>{
  const {p,app,requests,writes}=await mount(t,{role,width,height:640});
  app.enabled=true;app.preference_stamp="reviewed-grant-old";
  const panel=p.locator(".apps-host"),pin=button(p,"Pin app"),close=button(p,"Close Apps"),
    follow=button(p,"Follow updates"),refusal="App access changed. Refresh Apps before changing this setting.";
  await button(p,"Find & apps").press("Enter");await panel.locator(".ap-row").first().press("Enter");
  await panel.locator(".ap-settings summary").press("Enter");await follow.waitFor();
  await pin.waitFor();
  assert.ok(!app.pinned);
  assert.equal(await pin.getAttribute("data-panel-control"),"pin");
  assert.equal(await pin.getAttribute("title"),"Pin app");
  assert.equal(await pin.getAttribute("aria-pressed"),null);
  assert.equal(await button(p,"Unpin app").count(),0);
  const saves=[],held=Promise.withResolvers(),checking=Promise.withResolvers();
  t.after(()=>held.resolve());
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action==="catalog"&&body.query===app.id&&saves.length===1){checking.resolve();await held.promise;}
    if(body.action!=="preferences")return route.fallback();
    saves.push(body);
    if(saves.length===1){
      // A current grant was independently enabled, or its old enable
      // was retired. Neither permits replaying the former Follow choice.
      app.preference_stamp="reviewed-grant-current";app.permissions={...app.permissions,present:false};
      app.enabled=mode!=="removed Pin";app.pinned=mode==="reversed Pin";
      return route.fulfill({status:409,json:{error:refusal}});
    }
    assert.equal(body.preference_stamp,app.preference_stamp);
    app.pinned=body.pinned??app.pinned;return route.fulfill({json:{item:app}});
  });
  const readback=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().method()==="POST"&&
    r.request().postDataJSON()?.action==="catalog"&&r.request().postDataJSON()?.query===app.id);
  await follow.focus();await p.keyboard.press("Enter");await checking.promise;
  await panel.getByRole("status").filter({hasText:refusal}).waitFor();
  const newer=mode==="newer Close"?close:pin;
  for(let i=0;i<24&&!await newer.evaluate(e=>e===document.activeElement);i++)await nextAction(p);
  assert.ok(await newer.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")),"Genuine newer native header focus before readback");
  assert.deepEqual(saves,[{action:"preferences",app:app.id,revision:app.revision,subscribed:true,preference_stamp:"reviewed-grant-old"}]);
  const previousSettings=await panel.locator(".ap-settings").elementHandle();
  held.resolve();await (await readback).finished();
  if(mode==="removed Pin"||mode==="reversed Pin"){
    if(mode==="removed Pin")await button(p,"Enable app").waitFor();else await button(p,"Unpin app").waitFor();
    assert.equal(await pin.count(),0);
    assert.ok(await panel.locator(".ap-heading").evaluate(e=>e===document.activeElement));
    // A retired control must not become the opposite preference action.
    await p.keyboard.press("Enter");
  }else{
    // The original settings are already visible when the response finishes.
    // Wait for the new permission, then check focus without waiting for it.
    await panel.locator(".ap-settings").filter({hasText:"No sharing permission"}).waitFor();
    assert.ok(!await previousSettings.evaluate(el=>el.isConnected));
    assert.match(await panel.locator(".ap-settings").textContent(),/No sharing permission/);
    assert.ok(await newer.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")),"The valid newer native header control must retain focus");
  }
  const status=panel.getByRole("status").filter({hasText:refusal});
  assert.equal(await status.count(),1);assert.ok(await status.isVisible());
  assert.equal(saves.length,1,"No implicit retry or activation of the newer control");
  assert.equal(app.subscribed,false);
  if(mode==="current Pin"){
    await p.keyboard.press("Enter");await button(p,"Unpin app").waitFor();
    assert.deepEqual(saves[1],{action:"preferences",app:app.id,revision:app.revision,pinned:true,preference_stamp:"reviewed-grant-current"});
    assert.equal(saves.length,2);assert.equal(app.pinned,true);assert.equal(app.subscribed,false);
    assert.equal(await status.count(),0,"Fresh deliberate current Pin retires the conflict");
  }
  assert.deepEqual(writes,[]);assert.ok(!requests.some(d=>["call","share","vote"].includes(d.action)));
});

for(const result of ["saved","refused","access changed","lost reply"])
test("App preference · reading above a pending save survives "+result,async t=>{
  const {p,app,writes,requests}=await mount(t,{width:320,height:240});
  const panel=p.locator(".apps-host"),pane=panel.locator(".ap-scroll");
  app.enabled=true;app.preference_stamp="reviewed";
  await button(p,"Find & apps").press("Enter");await panel.locator(".ap-row").first().press("Enter");
  await panel.locator(".ap-settings summary").press("Enter");
  const follow=panel.locator(".ap-follow"),notice=panel.locator(".ap-follow + [role=status]");
  const pending=Promise.withResolvers(),save=Promise.withResolvers(),refresh=Promise.withResolvers();
  const saves=[];
  t.after(()=>{save.resolve();refresh.resolve();});
  await p.route("**/api/studio?op=apps",async route=>{
    const b=route.request().postDataJSON();
    if(b.action==="preferences"){
      saves.push(b);pending.resolve();await save.promise;
      if(result==="saved"){app.subscribed=true;return route.fulfill({json:{item:app}});}
      if(result==="lost reply"){app.subscribed=true;return route.abort("failed");}
      if(result==="refused")return route.fulfill({status:422,json:{error:"Try later."}});
      app.preference_stamp="new";app.permissions.present=false;
      return route.fulfill({status:409,json:{error:"App access changed."}});
    }
    if(saves.length&&b.action==="catalog"&&b.query===app.id)await refresh.promise;
    return route.fallback();
  });
  await follow.press("Enter");await pending.promise;
  await notice.filter({hasText:/Saving/}).waitFor();
  const paint=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  await paint();
  const inspect=()=>pane.evaluate(area=>{
    const b=area.getBoundingClientRect(),f=area.querySelector(".ap-follow");
    const r=f.getBoundingClientRect(),s=f.nextElementSibling.getBoundingClientRect();
    return {top:area.scrollTop,edge:r.top-b.bottom,height:r.height,hidden:s.top>=b.bottom};
  });
  const initial=await inspect(),box=await pane.boundingBox();
  await pane.evaluate(area=>area.addEventListener("scrollend",()=>window.saveScrollEnded=true,{once:true}));
  await p.mouse.move(box.x+20,box.y+box.height/2);
  await p.mouse.wheel(0,Math.round(initial.edge+12));
  await p.waitForFunction(()=>window.saveScrollEnded);await paint();
  const chosen=await inspect();
  assert.ok(chosen.top<initial.top&&chosen.hidden&&chosen.edge<0&&chosen.edge+chosen.height>0);
  save.resolve();
  if(result==="lost reply"){
    await notice.filter({hasText:"Checking the current setting…"}).waitFor();await paint();
    assert.equal((await inspect()).top,chosen.top);
    refresh.resolve();
  }
  const expected=result==="saved"||result==="lost reply"?"Following shared updates.":
    result==="refused"?"Try later.":"App access changed.";
  await notice.filter({hasText:expected}).waitFor();await paint();
  assert.equal((await inspect()).top,chosen.top);
  assert.ok(await notice.evaluate(el=>el===document.activeElement));
  refresh.resolve();
  if(result==="access changed")await panel.locator(".ap-settings").filter({hasText:"No sharing permission"}).waitFor();
  assert.deepEqual(saves.map(b=>b.preference_stamp),["reviewed"]);
  assert.deepEqual(writes,[]);assert.ok(!requests.some(b=>["call","share","vote"].includes(b.action)));
});

for(const role of ["owner","participant"])
for(const [width,height,large] of [[320,240],[1180,240],[360,600,true]])
for(const input of large?["change while pressed","reverse while pressed","Follow settles during press","Unfollow settles during press"]:
  ["Tab","click","held press","change while pressed"])
for(const result of input==="Follow settles during press"?["saved","lost reply","refused","lost before save"]:["saved","lost reply"])
test("App preference · same-grant Follow reversal · "+role+" "+width+" · "+result+
  (input==="Tab"?"":" · "+input)+(large?" at 2×":""),async t=>{
  const {p,dm,pick,app,channel,requests,writes,state}=await mount(t,{role,width,height});
  const pending=input.endsWith("settles during press");
  const missing=result==="lost before save",failed=missing||result==="refused";
  const refusal="You can’t follow this app until the provider restores access. Please try again later.";
  const initial=input==="held press"||input==="reverse while pressed"||input.startsWith("Unfollow");
  const label=on=>on?"Unfollow updates":"Follow updates";
  app.preference_stamp="reviewed";app.subscribed=initial;
  if(role==="owner")await dm();
  await pick(role==="owner"?"#send":".ph-main");
  const panel=p.locator(".apps-host"),pane=panel.locator(".ap-scroll"),follow=button(panel,label(initial));
  assert.equal(await panel.evaluate(el=>el.matches(":modal")),width<600);
  await panel.locator(".ap-settings summary").press("Enter");
  if(!large&&role==="participant")await enlargeComposerText(p,1.5,".apps-host .ap-settings");
  const saves=[],held=Promise.withResolvers(),before=requests.length;
  t.after(()=>held.resolve());
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action!=="preferences")return route.fallback();
    saves.push(body);await held.promise;
    if("enabled" in body)return route.fulfill({status:403,json:{error:"Disable refused."}});
    if(result==="refused")return route.fulfill({status:403,json:{error:refusal}});
    if(missing)return route.abort("failed");
    app.subscribed=body.subscribed;
    return result==="lost reply"?route.abort("failed"):route.fulfill({json:{item:app}});
  });
  await follow.press("Enter");
  const notice=panel.locator(".ap-follow + [role=status]:focus");
  await notice.filter({hasText:/Saving/}).waitFor();
  if(large){
    await enlargeComposerText(p,2,".apps-host .ap-settings");
    // A tall pane can start at the top. Read the enlarged notice first
    // so the wheel below really does scroll away from it on both engines.
    if(!pending)await notice.scrollIntoViewIfNeeded();
  }
  const paint=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  async function wheel(view,distance){
    await p.mouse.move(view.x+20,view.y+view.height/2);
    await pane.evaluate(el=>{
      window.settingsSettled=false;
      el.addEventListener("scrollend",()=>window.settingsSettled=true,{once:true});
    });
    await p.mouse.wheel(0,distance);
    await p.waitForFunction(()=>window.settingsSettled);await paint();
  }
  await paint();
  const status=on=>on?"Following shared updates.":"No longer following.";
  const lookups=()=>requests.slice(before).filter(d=>d.action==="catalog"&&d.query===app.id).length;
  async function settleFollow(){
    const live=panel.locator(".ap-follow + [role=status]");
    if(failed){
      await p.clock.fastForward(2200);
      await live.filter({hasText:"Still saving"}).waitFor();
    }
    held.resolve();
    await button(panel,label(failed?initial:!initial)).waitFor();
    if(failed){
      const detail=live.getByRole("region",{name:"Save error"}).filter({hasText:missing?/connection/:refusal});
      await detail.waitFor();
      assert.ok(await detail.evaluate(el=>el.tabIndex===0&&el.scrollHeight>el.clientHeight));
    }else await live.filter({hasText:status(!initial)}).waitFor();
    await paint();
    if(result==="lost reply"||missing)assert.ok(lookups()>0,"The lost reply required a matching read");
  }
  async function changeFollowing(on){
    const prior=lookups();
    app.subscribed=on;channel.app_revision++;await p.clock.fastForward(6500);
    await button(panel,label(on)).waitFor();await paint();
    assert.ok(lookups()>prior);
  }
  if(!pending){
    assert.ok(await pane.evaluate(el=>el.scrollTop>0));
    await wheel(await pane.boundingBox(),-1800);
    assert.equal(await pane.evaluate(el=>el.scrollTop),0);
    assert.ok(await notice.evaluate(el=>el.getBoundingClientRect().top>=el.closest(".ap-scroll").getBoundingClientRect().bottom));
    await settleFollow();
    assert.equal(await notice.count(),1);
    assert.equal(await pane.evaluate(el=>el.scrollTop),0);

    // Another session reverses the choice under the same grant. The reader
    // still needs a truthful status and stable controls in Settings.
    await changeFollowing(initial);
    const reading=await pane.evaluate(el=>[el.scrollTop,el.querySelector(".ap-follow + [role=status]:focus")?.textContent]);
    if(result==="lost reply"&&!large){
      await resizeViewport(p,width===320?1180:320,240);
      await paint();
      assert.equal(await panel.evaluate(el=>el.matches(":modal")),width!==320);
      assert.equal(await pane.evaluate(el=>el.scrollTop),0);
      assert.equal(await notice.count(),1);
    }
    assert.deepEqual(reading,[0,status(initial)]);
  }
  const disable=button(panel,"Disable app"),base={action:"preferences",app:app.id,revision:app.revision,preference_stamp:"reviewed"};
  const expected=[{...base,subscribed:!initial}];
  if(input==="Tab"){
    await nextAction(p);await paint();
    assert.equal(await panel.locator(".ap-follow + [role=status]").count(),0);
    assert.ok(await disable.evaluate(el=>el===document.activeElement&&el.matches(":focus-visible")));
  }else{
    // Scroll the button into view without moving focus. A locator click
    // could silently retarget a button that moved during the press.
    const view=await pane.boundingBox(),start=await disable.boundingBox();
    await wheel(view,Math.round(start.y+start.height/2-view.y-view.height/2));
    assert.ok(await pane.evaluate(el=>el.scrollTop>0));
    const hit=el=>{
      const b=el.getBoundingClientRect(),x=b.x+b.width/2,y=b.y+b.height/2;
      const port=el.closest(".ap-scroll").getBoundingClientRect();
      return {x,y,inside:el.contains(document.elementFromPoint(x,y)),
        full:b.top>=port.top&&b.bottom<=port.bottom&&b.left>=port.left&&b.right<=port.right};
    };
    assert.equal(await notice.count(),1);
    const point=await disable.evaluate(hit);assert.ok(point.inside);
    if(pending)assert.ok(point.full);
    // A refresh already in flight can finish even during a short press.
    let release,refreshed;
    if(input.endsWith("while pressed")){
      const started=Promise.withResolvers();
      release=Promise.withResolvers();t.after(()=>release.resolve());
      state.hook=async request=>{
        if(request.action==="catalog"&&request.query===app.id){
          started.resolve();await release.promise;
        }
      };
      refreshed=changeFollowing(!initial);
      await Promise.race([started.promise,refreshed]);
    }
    await p.mouse.move(point.x,point.y);
    if(input==="click")await p.mouse.click(point.x,point.y);
    else{
      await p.mouse.down();await paint();
      if(pending){
        // The original save finishes with the pointer already down on Disable.
        assert.deepEqual(await disable.evaluate(hit),point);
        await settleFollow();
        assert.deepEqual(saves,expected,"Disable must wait for pointerup");
      }else if(release){
        assert.deepEqual(await disable.evaluate(hit),point);
        const rowHeights=()=>panel.locator(".ap-follow, .ap-follow + [role=status]").evaluateAll(
          rows=>rows.map(el=>el.getBoundingClientRect().height));
        const heights=await rowHeights();
        release.resolve();await refreshed;
        assert.equal(await panel.locator(".ap-follow + [role=status]").textContent(),status(!initial));
        assert.deepEqual(await rowHeights(),heights);
      }
      const pressed=await disable.evaluate(hit);
      await p.mouse.up();
      assert.deepEqual(pressed,point);
    }
    await panel.getByText("Disable refused.",{exact:true}).waitFor();
    expected.push({...base,enabled:false});
  }
  assert.deepEqual(saves,expected);
  assert.deepEqual(writes,[]);assert.ok(requests.slice(before).every(d=>["catalog","shared"].includes(d.action)));
});

for(const [width,height,scale] of [[360,600,2],[360,240,2],[390,844,1]])
for(const result of ["saved","refused"])
test("App settings · Follow settles during Run privately press · "+width+"×"+height+" · "+result,async t=>{
  const {p,dm,pick,app,requests,writes}=await mount(t,{width,height});
  app.preference_stamp="reviewed";
  await dm();await pick();
  const panel=p.locator(".apps-host"),pane=panel.locator(".ap-scroll"),run=button(panel,"Run privately");
  await panel.locator(".ap-settings summary").press("Enter");
  await panel.locator(".ap-form input").first().fill("245");
  const saves=[],held=Promise.withResolvers(),refusal="You can’t follow this app until the provider restores access. Please try again later.";
  t.after(()=>held.resolve());
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action!=="preferences")return route.fallback();
    saves.push(body);await held.promise;
    if(result==="refused")return route.fulfill({status:403,json:{error:refusal}});
    app.subscribed=body.subscribed;
    return route.fulfill({json:{item:app}});
  });
  await button(panel,"Follow updates").press("Enter");
  await panel.locator(".ap-follow + [role=status]").filter({hasText:/Saving/}).waitFor();
  if(scale>1)await enlargeComposerText(p,scale,".apps-host .ap-settings");
  const paint=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  await paint();
  const box=await pane.boundingBox(),start=await run.boundingBox();
  const travel=Math.round(start.y+start.height/2-box.y-box.height/2);
  if(travel>0&&await pane.evaluate(el=>el.scrollTop+el.clientHeight<el.scrollHeight)){
    await p.mouse.move(box.x+22,box.y+box.height/2);
    await pane.evaluate(el=>el.addEventListener("scrollend",()=>window.runScrollDone=true,{once:true}));
    await p.mouse.wheel(0,travel+60);await p.waitForFunction(()=>window.runScrollDone);await paint();
  }
  // Release at the original coordinates, even if the message above the form grows.
  const point=await run.evaluate(el=>{
    const b=el.getBoundingClientRect(),view=document.querySelector(".apps-host .ap-scroll").getBoundingClientRect();
    const x=b.x+b.width/2,y=b.y+b.height/2;
    window.runPress=[];
    for(const type of ["pointerdown","pointerup"])document.addEventListener(type,event=>{
      window.runPress.push({type,at:[event.clientX,event.clientY],trusted:event.isTrusted,hit:el.contains(event.target)});
    },{capture:true,once:true});
    return {x,y,top:b.top,ready:!el.disabled&&el.contains(document.elementFromPoint(x,y))&&
      b.top>=view.top&&b.bottom<=view.bottom&&b.left>=view.left&&b.right<=view.right};
  });
  assert.ok(point.ready);
  const calls=()=>requests.filter(d=>d.action==="call").map(d=>[d.app,d.tool,d.arguments]);
  await p.mouse.move(point.x,point.y);await p.mouse.down();await paint();
  assert.equal(await run.evaluate(el=>el.getBoundingClientRect().top),point.top);
  held.resolve();
  if(result==="saved")await button(panel,"Unfollow updates").waitFor();
  else await panel.getByText(refusal,{exact:true}).waitFor();
  await paint();assert.deepEqual(calls(),[]);
  await p.mouse.up();
  const events=await p.evaluate(()=>window.runPress);
  assert.deepEqual(events.map(e=>[e.type,e.trusted,e.hit]),[["pointerdown",true,true],["pointerup",true,true]]);
  assert.deepEqual(events[0].at,events[1].at);
  await panel.locator(".ap-answer").waitFor();
  assert.deepEqual(saves,[{action:"preferences",app:app.id,revision:app.revision,preference_stamp:"reviewed",subscribed:true}]);
  assert.deepEqual(calls(),[[app.id,"check",{build:"245"}]]);
  assert.deepEqual(writes,[]);assert.ok(!requests.some(d=>["share","respond","vote"].includes(d.action)));
});

for(const [role,width,height] of [["owner",320,180],["participant",360,600]])
for(const mode of ["","reopened","reversed while away"])
test("App settings · read the whole refusal and retry · "+role+(mode?" · "+mode:""),async t=>{
  const {p,dm,pick,app,requests,writes,channel}=await mount(t,{role,width,height});
  const closed=mode==="reopened",away=mode==="reversed while away";
  app.preference_stamp="reviewed";
  if(role==="owner")await dm();
  await pick(role==="owner"?"#send":".ph-main");
  const panel=p.locator(".apps-host"),summary=panel.locator(".ap-settings summary");
  const follow=button(panel,"Follow updates"),notice=panel.locator(".ap-follow + [role=status]");
  const reason="You can’t follow this app until the provider restores access. Please try again later. Changes already saved won’t be lost.";
  const held=Promise.withResolvers(),saves=[];
  t.after(()=>held.resolve());
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action!=="preferences")return route.fallback();
    saves.push(body);
    if(saves.length===1){
      await held.promise;
      return route.fulfill({status:403,json:{error:reason}});
    }
    app.subscribed=body.subscribed;
    return route.fulfill({json:{item:app}});
  });
  await summary.press("Enter");await nextAction(p);
  assert.ok(await follow.evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Enter");await notice.filter({hasText:/Saving/}).waitFor();
  await enlargeComposerText(p,2,".apps-host .ap-settings");
  if(closed)await summary.press("Enter");
  held.resolve();
  const detail=notice.getByRole("region",{name:"Save error",includeHidden:true});
  await detail.waitFor({state:"attached"});
  if(closed){
    assert.equal(await detail.isVisible(),false);
    await summary.press("Enter");await nextAction(p);
  }
  await nextAction(p);
  assert.ok(await detail.evaluate(el=>el===document.activeElement));
  assert.equal(await detail.innerText(),reason);
  const paint=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  if(away){
    await paint();
    const box=await detail.boundingBox();
    await p.mouse.move(box.x+box.width/2,box.y+box.height/2);
    await p.mouse.wheel(0,await detail.evaluate(el=>el.scrollHeight-el.clientHeight+40));
  }else await p.keyboard.press("End");
  await p.waitForFunction(()=>{const el=document.activeElement;return el.scrollTop>0&&el.scrollTop+el.clientHeight>=el.scrollHeight-1;});
  assert.ok(await detail.evaluate(el=>{
    const r=document.createRange();r.selectNodeContents(el);
    const last=Array.from(r.getClientRects()).at(-1);
    const b=el.getBoundingClientRect(),port=el.closest(".ap-scroll").getBoundingClientRect();
    return last.top>=Math.max(b.top,port.top)&&last.bottom<=Math.min(b.bottom,port.bottom);
  }));
  if(away){
    // Keep keyboard focus in the refusal while reading above it in the outer pane.
    const pane=panel.locator(".ap-scroll"),box=await pane.boundingBox();
    assert.ok(await pane.evaluate(el=>el.scrollTop>0));
    await p.mouse.move(box.x+5,box.y+30);await p.mouse.wheel(0,-1800);
    await p.waitForFunction(()=>document.querySelector(".apps-host .ap-scroll").scrollTop===0);
    await paint();assert.ok(await detail.evaluate(el=>el===document.activeElement));
    app.subscribed=true;channel.app_revision++;await p.clock.fastForward(6500);
    await button(panel,"Unfollow updates").waitFor();await paint();
    assert.equal(await detail.count(),0);
    assert.equal(await notice.innerText(),"Following shared updates.");
    assert.ok(await notice.evaluate(el=>el===document.activeElement));
    assert.equal(await pane.evaluate(el=>el.scrollTop),0);
  }
  await nextAction(p);
  assert.ok(await button(panel,"Disable app").evaluate(el=>el===document.activeElement));
  if(away){
    await paint();
    assert.deepEqual(saves,[{action:"preferences",app:app.id,revision:app.revision,preference_stamp:"reviewed",subscribed:true}]);
    assert.deepEqual(writes,[]);assert.ok(!requests.some(d=>["call","share","respond","vote"].includes(d.action)));
    return;
  }
  await nextAction(p,true);await nextAction(p,true);
  assert.ok(await follow.evaluate(el=>el===document.activeElement));
  await p.keyboard.press("Enter");await button(panel,"Unfollow updates").waitFor();
  assert.equal(await detail.count(),0);
  assert.equal(saves.length,2);assert.deepEqual(saves[1],saves[0]);
  assert.deepEqual(writes,[]);assert.ok(!requests.some(d=>d.action==="call"));
});

for(const mode of ["touch","follow","scroll away","reason","reason scrolled away","failed read","failed read after Tab",
  "focus while tools pending","reason refocused while tools pending","wheel back to top while tools pending",
  "results while tools pending","long error while tools pending","enlarged error while tools pending"])
test("App permission refusal stays readable through a refresh · "+mode,async t=>{
  const wheelBack=mode==="wheel back to top while tools pending";
  const results=mode==="results while tools pending",enlarged=mode==="enlarged error while tools pending";
  const {p,app,requests,writes}=await mount(t,{width:320,height:wheelBack?160:results||enlarged?180:240});
  const reason=mode.startsWith("reason"),late=mode.endsWith("tools pending");
  const follow=mode==="follow"||reason||late;
  const failed=mode.startsWith("failed"),panel=p.locator(".apps-host");
  app.enabled=follow;app.preference_stamp="old";
  const long=mode==="long error while tools pending";
  const text="App access changed. Refresh Apps before changing this setting."+
    (long?" Review the current sharing permissions for this application.".repeat(12):"");
  const notice=panel.getByRole("status").filter({hasText:text}),close=button(panel,"Close Apps");
  const saves=[],held=Promise.withResolvers(),checking=Promise.withResolvers();
  const tools=Promise.withResolvers();
  t.after(()=>{held.resolve();tools.resolve();});
  await button(p,"Find & apps").press("Enter");await panel.locator(".ap-row").first().press("Enter");
  if(follow)await panel.locator(".ap-settings summary").press("Enter");
  const choice=button(panel,follow?"Follow updates":"Enable app");
  await p.route("**/api/studio?op=apps",async route=>{
    const b=route.request().postDataJSON();
    if(late&&b.action==="tools"&&saves.length)await tools.promise;
    if(b.action==="preferences"){
      saves.push(b);app.preference_stamp="current";app.permissions.present=false;
      return route.fulfill({status:409,json:{error:text}});
    }
    if(b.action==="catalog"&&b.query===app.id&&saves.length){
      checking.resolve();await held.promise;
      if(failed)return route.fulfill({status:503,json:{error:"Unavailable"}});
    }
    return route.fallback();
  });
  const readable=(element=notice)=>element.evaluate(e=>{
    const r=e.getBoundingClientRect(),pane=e.closest(".ap-scroll").getBoundingClientRect();
    return r.height>0&&r.top>=pane.top-0.5&&r.bottom<=pane.bottom+0.5&&
      e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  });
  if(mode==="touch")await choice.tap();else await choice.press("Enter");
  await checking.promise;await notice.waitFor();
  const pending=await readable();
  if(reason){
    await nextAction(p);
    assert.ok(await notice.getByRole("region",{name:"Save error"}).evaluate(el=>el===document.activeElement));
  }
  if(mode==="failed read after Tab"){
    for(let i=0;i<10&&!await close.evaluate(e=>e===document.activeElement);i++)await nextAction(p,true);
    assert.ok(await close.evaluate(e=>e===document.activeElement));
  }
  if(mode.endsWith("away")){
    const pane=await panel.locator(".ap-scroll").boundingBox();
    await p.mouse.move(pane.x+20,pane.y+pane.height/2);await p.mouse.wheel(0,-500);
    await p.waitForFunction(()=>document.querySelector(".apps-host .ap-scroll").scrollTop===0);
  }
  const pane=panel.locator(".ap-scroll");
  async function wheel(delta){
    const box=await pane.boundingBox();
    // Use the outer gutter, clear of the nested Save error region.
    await p.mouse.move(box.x+5,box.y+box.height/2);
    const before=await pane.evaluate(el=>{
      window.refusalScrollDone=false;
      el.addEventListener("scrollend",()=>window.refusalScrollDone=true,{once:true});
      return el.scrollTop;
    });
    await p.mouse.wheel(0,delta);
    await p.waitForFunction(y=>window.refusalScrollDone&&document.querySelector(".apps-host .ap-scroll").scrollTop!==y,before);
    return pane.evaluate(el=>el.scrollTop);
  }
  if(wheelBack){
    // Leave the old view partway up, with its refusal out of view.
    const prior=await pane.evaluate(el=>el.scrollTop);
    assert.ok(prior>0);
    assert.ok(await wheel(-Math.round(prior/2))>0);
    assert.ok(!await readable());
  }
  const loading=late&&p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON()?.action==="tools");
  held.resolve();
  if(late){
    // The refreshed app shows the refusal before it has finished loading the form.
    await loading;
    if(enlarged)await enlargeComposerText(p,2,".apps-host .ap-preference-refusal");
    const target=wheelBack?panel.locator(".ap-heading"):results?button(panel,"My results"):
      notice.getByRole("region",{name:"Save error"});
    const control=await target.elementHandle();
    const focused=()=>control.evaluate(el=>el===document.activeElement);
    const paint=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
    await paint();
    if(wheelBack){
      assert.ok(await focused());
      assert.ok(await pane.evaluate(el=>el.scrollTop===0&&el.scrollHeight>el.clientHeight));
      assert.ok(await wheel(500)>0);assert.ok(await focused());
      assert.equal(await wheel(-500),0);
    }else{
      for(let i=0;i<8&&!await focused();i++)await nextAction(p);
    }
    await paint();assert.ok(await focused());assert.ok(await readable(results?target:notice));
    tools.resolve();
    await panel.locator(".ap-form input").first().waitFor();await paint();
    assert.ok(await focused(),"Keep focus on the same control when the form arrives");
    if(wheelBack)assert.equal(await pane.evaluate(el=>el.scrollTop),0);
    assert.ok(await readable(results?target:notice),"Keep the reading position in view when the form arrives");
    if(long||enlarged){
      assert.ok(await control.evaluate(el=>el.scrollHeight>el.clientHeight));
      await p.keyboard.press("End");
      await p.waitForFunction(()=>{
        const el=document.activeElement;
        return el.scrollTop>0&&el.scrollTop+el.clientHeight>=el.scrollHeight-1;
      });
      assert.ok(await focused()&&await readable(target));
      await p.keyboard.press("End");await paint();
      assert.ok(await control.evaluate(el=>{
        const range=document.createRange();range.selectNodeContents(el);
        const last=Array.from(range.getClientRects()).at(-1);
        const b=el.getBoundingClientRect(),port=el.closest(".ap-scroll").getBoundingClientRect();
        return last.top>=Math.max(b.top,port.top)&&last.bottom<=Math.min(b.bottom,port.bottom);
      }),"End exposes the entire final line above the form actions");
    }
  }
  if(failed){
    await button(panel,"Browse apps").waitFor();
    const failure=panel.getByRole("status").filter({hasText:/Couldn’t load/});
    await failure.waitFor();
    assert.ok(await (mode==="failed read"?failure:close).evaluate(e=>e===document.activeElement));
    assert.equal(await choice.count(),0);
  }else if(follow)await panel.locator(".ap-settings").filter({hasText:"No sharing permission"}).waitFor();
  else await panel.getByText(/Sharing is unavailable/).waitFor();
  await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  assert.equal(await notice.count(),1);assert.ok(pending,"Show the refusal while checking");
  if(mode.endsWith("away"))assert.equal(await panel.locator(".ap-scroll").evaluate(e=>e.scrollTop),0);
  else if(!results)assert.ok(await readable(),"Keep the refusal visible after refreshing the controls");
  assert.deepEqual(saves.map(b=>b.preference_stamp),["old"]);
  assert.equal(app.enabled,follow);assert.equal(app.subscribed,false);
  assert.deepEqual(writes,[]);assert.ok(!requests.some(b=>["call","share","vote"].includes(b.action)));
});

const accessRefusal="Check your membership and app access.";
for(const [when,denial,height=118] of [["before"],["after"],
  ["before","Enable refused. Ask the app owner to restore access."],["after","Enable refused."],
  ...[118,132].flatMap(h=>[["before",accessRefusal,h],["after",accessRefusal,h]])])
test("App permission refusal · disabled app · Tab to Save error "+when+" rotation"+(denial?" · retry Enable":"")+
  (denial===accessRefusal?" · enlarged refusal at "+height:""),async t=>{
  const {p,app,requests,writes}=await mount(t,{width:320,height:240});
  app.preference_stamp="old";
  const panel=p.locator(".apps-host"),summary=panel.locator(".ap-settings summary"),enable=button(panel,"Enable app");
  const text="App access changed. Refresh Apps before changing this setting.";
  const region=panel.getByRole("region",{name:"Save error"});
  const saves=[],held=Promise.withResolvers();
  t.after(()=>held.resolve());
  await button(p,"Find & apps").press("Enter");await panel.locator(".ap-row").first().press("Enter");
  await summary.press("Enter");
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action==="catalog"&&body.query===app.id&&saves.length===1)await held.promise;
    if(body.action!=="preferences")return route.fallback();
    saves.push(body);
    if(saves.length===1){
      app.enabled=false;app.preference_stamp="current";app.permissions.present=false;
      return route.fulfill({status:409,json:{error:text}});
    }
    if(denial&&saves.length===2)return route.fulfill({status:403,json:{error:denial}});
    app.enabled=body.enabled;
    return route.fulfill({json:{item:app}});
  });
  await button(panel,"Follow updates").press("Enter");await region.waitFor();
  held.resolve();await enable.waitFor();
  assert.equal(await panel.locator(".ap-settings").count(),0);
  await enlargeComposerText(p,2,".apps-host .ap-preference-refusal");
  async function reach(){
    for(let i=0;i<10&&!await region.evaluate(el=>el===document.activeElement);i++)await nextAction(p);
    assert.ok(await region.evaluate(el=>el===document.activeElement));
  }
  if(when==="before")await reach();
  await resizeViewport(p,320,height);
  if(when==="after")await reach();
  assert.equal(await region.innerText(),text);
  // Wait for both scrollports to settle, including a repeated boundary key
  // that can scroll the outer pane without moving the inner text.
  async function edge(reader,end){
    const state=await reader.evaluate(async(el,end)=>{
      const pane=el.closest(".ap-scroll");
      let inner=el.scrollTop,outer=pane.scrollTop,stable=0;
      for(let i=0;i<120&&stable<6;i++){
        await new Promise(requestAnimationFrame);
        const limit=end?el.scrollHeight-el.clientHeight:0;
        stable=inner===el.scrollTop&&outer===pane.scrollTop&&Math.abs(inner-limit)<=1?stable+1:0;
        inner=el.scrollTop;outer=pane.scrollTop;
      }
      const range=document.createRange(),offset=end?el.textContent.length-1:0;
      range.setStart(el.firstChild,offset);range.setEnd(el.firstChild,offset+1);
      const g=range.getBoundingClientRect(),r=el.getBoundingClientRect(),b=pane.getBoundingClientRect();
      return {outer,stable,focus:el===document.activeElement,overflow:el.scrollHeight>el.clientHeight,
        hit:el.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)),
        full:g.top>=Math.max(r.top,b.top)-.5&&g.bottom<=Math.min(r.bottom,b.bottom)+.5&&
          g.left>=Math.max(r.left,b.left)-.5&&g.right<=Math.min(r.right,b.right)+.5};
    },end);
    assert.ok(state.stable===6&&state.focus&&state.overflow&&state.hit&&state.full,JSON.stringify({end,state}));
    return state.outer;
  }
  async function checkReader(reader){
    await edge(reader,false);
    for(const key of ["End","Home"]){
      await p.keyboard.press(key);const outer=await edge(reader,key==="End");
      await p.keyboard.press(key);assert.equal(await edge(reader,key==="End"),outer);
    }
  }
  await checkReader(region);
  const base={action:"preferences",app:app.id,revision:app.revision};
  const first={...base,preference_stamp:"old",subscribed:true};
  await nextAction(p,true);assert.ok(await enable.evaluate(el=>el===document.activeElement));
  assert.deepEqual(saves,[first]);
  const current={...base,preference_stamp:"current",enabled:true};
  await p.keyboard.press("Enter");
  if(denial){
    const error=panel.getByRole("status").filter({hasText:denial});
    const paint=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
    const inView=el=>{
      const r=el.getBoundingClientRect(),b=el.closest(".ap-scroll").getBoundingClientRect();
      return el===document.activeElement&&el.matches(":focus-visible")&&
        r.top>=b.top-.5&&r.bottom<=b.bottom+.5&&r.left>=b.left-.5&&r.right<=b.right+.5&&
        el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    };
    await error.waitFor();
    if(denial===accessRefusal){
      await enlargeComposerText(p,2,".apps-host .ap-setting-status");
      assert.equal(await error.innerText(),denial);
      await checkReader(error);
    }
    await paint();
    if(!await enable.evaluate(el=>el===document.activeElement)){
      assert.ok(await error.evaluate(inView),"Keep the focused refusal in view");
      await nextAction(p,true);await paint();
    }
    assert.ok(await enable.evaluate(inView),"Keep the focused retry in view");
    assert.deepEqual(saves,[first,current]);
    await p.keyboard.press("Enter");
  }
  await summary.waitFor();
  assert.deepEqual(saves,denial?[first,current,current]:[first,current]);
  assert.equal(app.subscribed,false);assert.deepEqual(writes,[]);
  assert.ok(!requests.some(b=>["call","share","respond","vote"].includes(b.action)));
});

for(const mode of ["rotate","scroll away","new control"])
test("App settings · pending access update preserves reading position · "+mode,async t=>{
  const {p,dm,pick,app,requests,writes,channel,state}=await mount(t,{width:320,height:180});
  app.preference_stamp="reviewed";
  await dm();await pick();
  const panel=p.locator(".apps-host"),pane=panel.locator(".ap-scroll"),heading=panel.locator(".ap-heading");
  const results=button(panel,"My results"),summary=panel.locator(".ap-settings summary");
  const paint=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  const active=target=>target.evaluate(el=>el===document.activeElement);
  await summary.focus();
  if(mode==="new control")await p.keyboard.press("Enter");
  await nextAction(p,mode!=="new control");await paint();
  assert.ok(await active(mode==="new control"?button(panel,"Follow updates"):results));
  if(mode==="scroll away"){
    const box=await pane.boundingBox();
    await pane.evaluate(el=>el.addEventListener("scrollend",()=>window.readingSettled=true,{once:true}));
    await p.mouse.move(box.x+7,box.y+box.height/2);await p.mouse.wheel(0,1200);
    await p.waitForFunction(()=>{
      const el=document.querySelector(".apps-host .ap-scroll");
      return window.readingSettled&&el.scrollTop>0&&el.scrollTop+el.clientHeight>=el.scrollHeight-1;
    });
  }
  const prior=await pane.evaluate(el=>el.scrollTop);
  const held=Promise.withResolvers(),loading=Promise.withResolvers();
  t.after(()=>held.resolve());
  state.hook=async b=>{if(b.action==="tools"){loading.resolve();await held.promise;}};
  app.preference_stamp="current";channel.app_revision++;await p.clock.fastForward(6500);
  await loading.promise;await paint();assert.ok(await active(heading));
  if(mode==="rotate")await resizeViewport(p,1180,180);
  if(mode==="new control"){
    for(let i=0;i<8&&!await active(results);i++)await nextAction(p);
    assert.ok(await active(results));
  }else assert.ok(await active(heading));
  held.resolve();await panel.locator(".ap-form input").first().waitFor();await paint();await paint();
  assert.ok(await active(results));
  if(mode==="scroll away")assert.equal(await pane.evaluate(el=>el.scrollTop),prior);
  else assert.ok(await results.evaluate(el=>{
    const b=el.getBoundingClientRect();
    return el.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));
  }));
  assert.deepEqual(writes,[]);
  assert.ok(!requests.some(b=>["call","share","vote","respond","preferences"].includes(b.action)));
});

for(const pinned of [false,true])for(const reply of ["confirmed","lost","refused"])
test("Shared snapshot · overlapping "+(pinned?"Unpin":"Pin")+" · "+reply,async t=>{
  const {p,app,card,history,state,dm,writes}=await mount(t,{width:320,height:740});
  Object.assign(app,{pinned,preference_stamp:"reviewed"});
  for(const key of ["choice","choices","counts"])delete card[key];
  Object.assign(card,{mode:"snapshot",summary:"Build passed.",data:{checks:24}});
  const earlier=history.at(-3);
  Object.assign(earlier,{body:history.at(-1).body,app_card:{...card,event:earlier.id,stamp:"earlier"}});
  const saves=[],save=Promise.withResolvers(),old=Promise.withResolvers();
  t.after(()=>{save.resolve();old.resolve();});
  await dm();await p.locator("#send .apps-add").press("Enter");
  await p.locator(".apps-chooser .apps-result").first().waitFor();
  await p.locator(".apps-chooser .apps-shared").press("Enter");
  const panel=p.locator(".apps-host"),row=id=>panel.locator('.ap-row[data-return-key="'+id+'"]');
  const command=on=>on?"Unpin app":"Pin app";
  await row(card.event).press("Enter");
  await p.route("**/api/studio?op=apps",async route=>{
    const d=route.request().postDataJSON();
    if(d.action!=="preferences")return route.fallback();
    saves.push(d);await save.promise;
    if(reply!=="refused")app.pinned=d.pinned;
    return route.fulfill(reply==="confirmed"?{json:{item:app}}:{status:503,json:{error:"Reply unavailable."}});
  });
  await button(panel,command(pinned)).press("Enter");
  await panel.locator(".ap-top .ap-setting-status").filter({hasText:/Saving/}).waitFor();
  await button(panel,"Back").click();await row(earlier.id).waitFor();

  // Capture the next post's first catalog before the save. Return it last.
  const page=structuredClone({items:[app],pins:pinned?[app]:[],next:null});
  state.hook=async d=>{
    if(d.action!=="catalog"||d.query!==app.id)return;
    state.hook=null;await old.promise;return page;
  };
  const catalog=r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action==="catalog";
  const start=p.waitForRequest(r=>catalog(r)&&r.postDataJSON().query===app.id);
  await row(earlier.id).press("Enter");await start;
  const expected=reply==="refused"?pinned:!pinned;
  const fresh=p.waitForResponse(r=>catalog(r.request()));save.resolve();
  assert.deepEqual((await (await fresh).json()).pins.map(item=>item.id),expected?[app.id]:[]);
  old.resolve();
  const pin=panel.locator(".ap-top .ap-pin:enabled");await pin.waitFor();
  assert.equal(await pin.getAttribute("aria-label"),command(expected));
  assert.equal(await panel.locator('[data-app-full="true"][data-app-event="'+earlier.id+'"]').count(),1);
  assert.deepEqual(saves,[{action:"preferences",app:app.id,revision:app.revision,preference_stamp:app.preference_stamp,pinned:!pinned}]);
  assert.deepEqual(writes,[]);
});

for(const [width,pinned] of [[320,false],[1180,true]])for(const saved of [true,false])
test("Shared snapshot · lost "+(pinned?"Unpin":"Pin")+" reply · "+(saved?"saved":"retry")+" · "+width,async t=>{
  const {p,app,card,dm,requests,writes}=await mount(t,{width,height:740});
  Object.assign(app,{pinned,preference_stamp:"reviewed"});
  for(const key of ["choice","choices","counts"])delete card[key];
  Object.assign(card,{mode:"snapshot",summary:"Build passed.",data:{checks:24}});
  await dm();await p.locator("#send .apps-add").press("Enter");
  await p.locator(".apps-chooser .apps-result").first().waitFor();
  await p.locator(".apps-chooser .apps-shared").press("Enter");
  const panel=p.locator(".apps-host"),note=panel.locator(".ap-top .ap-setting-status");
  await panel.locator('.ap-row[data-return-key="'+card.event+'"]').press("Enter");
  const saves=[],release=Promise.withResolvers();t.after(()=>release.resolve());
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action!=="preferences")return route.fallback();
    if(saves.push(body)===1){
      await release.promise;
      if(saved)app.pinned=body.pinned;
      return route.fulfill({status:503,json:{error:"Reply unavailable."}});
    }
    app.pinned=body.pinned;
    return route.fulfill({json:{item:app}});
  });
  const command=on=>on?"Unpin app":"Pin app";
  await button(panel,command(pinned)).press("Enter");await note.filter({hasText:/Saving/}).waitFor();
  const read=p.waitForResponse(r=>r.url().endsWith("?op=apps")&&r.request().postDataJSON().action==="catalog");
  release.resolve();await (await read).finished();
  // Check before a workspace revision can reopen the detail or move focus.
  const ready=panel.locator(".ap-top .ap-pin:enabled:focus");
  await ready.waitFor();assert.equal(saves.length,1);
  assert.equal(await ready.getAttribute("aria-label"),command(saved?!pinned:pinned));
  if(saved)assert.equal(await note.count(),0);
  else assert.match(await note.textContent(),/Couldn’t load/);
  await p.keyboard.press("Space");
  await button(panel,command(saved?pinned:!pinned)).and(ready).waitFor();
  assert.deepEqual(saves,[!pinned,saved?pinned:!pinned].map(value=>({
    action:"preferences",app:app.id,revision:app.revision,preference_stamp:app.preference_stamp,pinned:value
  })));
  assert.ok(requests.every(d=>d.action==="shared"||d.action==="catalog"));assert.deepEqual(writes,[]);
});

for(const [role,width] of [["owner",320],["participant",1180]])
for(const [field,action,after,result,key="Enter"] of [
  ["pinned","Pin app","Unpin app","saved"],
  ["subscribed","Follow updates","Unfollow updates","saved"],
  ["enabled","Enable app","Enable app","refused"],
  ["pinned","Pin app","Unpin app","lost reply"],
  ["subscribed","Follow updates","Unfollow updates","saved","Space"]
])
test("One app preference per key press · "+role+" "+action+" "+result+" "+key,async t=>{
  const {p,app,requests,writes}=await mount(t,{role,width,height:640});
  const refused=result==="refused",panel=p.locator(".apps-host");
  app.enabled=!refused;app.preference_stamp="reviewed";
  await button(p,"Find & apps").press("Enter");await panel.locator(".ap-row").first().press("Enter");
  if(field==="subscribed")await panel.locator(".ap-settings summary").press("Enter");
  const first=button(panel,action),next=button(panel,after).and(panel.locator("button:enabled:focus"));
  const saves=[],held=Promise.withResolvers(),started=Promise.withResolvers();
  t.after(()=>held.resolve());
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action!=="preferences")return route.fallback();
    const initial=saves.push(body)===1;
    if(initial){started.resolve();await held.promise;}
    if(initial&&refused)return route.fulfill({status:422,json:{error:"Try later."}});
    app[field]=body[field];
    if(initial&&result==="lost reply")return route.abort("failed");
    return route.fulfill({json:{item:app}});
  });
  await first.focus();await p.keyboard.down(key);
  // Space activates on release. Enter can repeat across the save and the
  // return of focus to the inverse action or to the refused original one.
  if(key==="Space"){
    await p.keyboard.down(key);assert.equal(saves.length,0);
    await p.keyboard.up(key);
  }
  await panel.locator('[role="status"]:focus').filter({hasText:/saving/i}).waitFor();
  await started.promise;
  if(key==="Enter")await p.keyboard.down(key);
  assert.equal(saves.length,1);assert.ok(await first.isDisabled());
  held.resolve();
  await next.waitFor();
  if(refused)await panel.getByRole("status").filter({hasText:"Try later."}).waitFor();
  if(key==="Enter"){await p.keyboard.down(key);await p.keyboard.up(key);}
  const retained=await next.isVisible();
  assert.equal(saves.length,1,"Holding the key must not issue a second preference");
  assert.ok(retained);assert.equal(app[field],!refused);
  await p.keyboard.press(key);
  await (refused?button(panel,"Pin app"):first).waitFor();
  const expected=value=>({action:"preferences",app:app.id,revision:app.revision,preference_stamp:"reviewed",[field]:value});
  assert.deepEqual(saves,[expected(true),expected(refused)]);assert.equal(app[field],refused);
  assert.deepEqual(writes,[]);assert.ok(!requests.some(d=>["call","share","respond","vote"].includes(d.action)));
});

for(const [pending,role,viewportWidth,viewportHeight,multiple=false,expanded=false] of [
  ["tools","participant",1180,640],["describe","participant",1180,640],
  ["tools","participant",1180,640,true],["tools","participant",1180,640,true,true],
  ["tools","participant",1180,360,true],["describe","owner",320,180],
  ["describe","participant",320,360],["describe","participant",568,300]
])
test("App settings · Follow stays under the pointer while loading "+pending+" · "+role+" "+viewportWidth+"×"+viewportHeight+
    (multiple?" three operations":"")+(expanded?" expanded":""),async t=>{
  const {p,app,state,requests,writes}=await mount(t,{role,width:viewportWidth,height:viewportHeight});
  const panel=p.locator(".apps-host"),follow=button(panel,"Follow updates");
  const held=Promise.withResolvers();t.after(()=>held.resolve());
  app.preference_stamp="reviewed";
  state.hook=async d=>{
    if(d.action===pending){
      await held.promise;
      if(multiple)return {items:["lint","compile","build"].map(name=>({name,title:name+" the build",version:"v1",present:true})),next:null};
    }
    if(d.action==="preferences"){app.subscribed=d.subscribed;return {item:app};}
  };
  const saves=()=>requests.filter(d=>d.action==="preferences");
  const loading=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action===pending);
  if(role==="participant"&&!await button(p,"Find & apps").isVisible())await p.locator(".ph-main button.ph-mobile").press("Enter");
  await button(p,"Find & apps").press("Enter");await panel.locator(".ap-row").first().press("Enter");
  await loading;
  if(expanded)await button(panel,"Expand app").press("Enter");
  await panel.locator(".ap-settings summary").press("Enter");await follow.focus();
  const settle=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  await follow.scrollIntoViewIfNeeded();await settle();
  const {x,y,width,height}=await follow.boundingBox(),point=[x+width/2,y+height/2];
  const hit=()=>follow.evaluate((el,[x,y])=>el.contains(document.elementFromPoint(x,y)),point);
  await p.mouse.move(...point);assert.ok(await hit());await p.mouse.down();
  held.resolve();
  await (multiple?panel.locator(".ap-list .ap-row").nth(2):panel.locator(".ap-form")).waitFor();
  await settle();
  assert.deepEqual(saves(),[]);assert.ok(await hit(),"Follow moved away from the held press");
  await p.mouse.up();await button(panel,"Unfollow updates").waitFor();
  assert.deepEqual(saves(),[{action:"preferences",app:app.id,revision:app.revision,
    preference_stamp:"reviewed",subscribed:true}]);
  await panel.locator(".ap-settings summary").press("Enter");
  if(!multiple)await button(panel.locator(".ap-panel > .ap-bar"),"Run privately").waitFor();
  assert.ok(await fits(p));
  assert.deepEqual(writes,[]);assert.ok(!requests.some(d=>["call","share","respond","vote"].includes(d.action)));
});

for(const [width,height] of [[568,180],[568,160],[460,180],[460,169]])
test("App settings · a late form footer keeps the closed summary in reach at "+width+"×"+height,async t=>{
  const {p,state,requests,writes}=await mount(t,{role:"owner",width,height});
  const panel=p.locator(".apps-host"),pane=panel.locator(".ap-scroll");
  const held=Promise.withResolvers();t.after(()=>held.resolve());
  state.hook=async d=>{if(d.action==="describe")await held.promise;};
  const pending=p.waitForRequest(r=>r.url().endsWith("?op=apps")&&r.postDataJSON().action==="describe");
  await button(p,"Find & apps").press("Enter");await panel.locator(".ap-row").first().press("Enter");
  await pending;
  const summary=await panel.locator(".ap-settings summary").elementHandle();
  for(let i=0;i<14&&!await summary.evaluate(el=>el===document.activeElement);i++)await nextAction(p);
  assert.ok(await summary.evaluate(el=>el===document.activeElement));
  const visible=()=>touchTarget(p,".apps-host .ap-settings:not([open]) summary:focus");
  assert.ok(await visible());
  const bottom=await summary.evaluate(el=>el.getBoundingClientRect().bottom);
  const edge=()=>pane.evaluate(el=>el.getBoundingClientRect().bottom);
  const before=await edge();
  held.resolve();await button(panel.locator(".ap-panel > .ap-bar"),"Run privately").waitFor();
  // WebKit can advance the fixture's frame clock before native layout.
  // Synchronize on pane measurement, never on the control's position.
  await pane.evaluate(el=>new Promise(done=>{
    const size=new ResizeObserver(()=>{size.disconnect();done();});
    size.observe(el);
  }));
  assert.ok(await visible());assert.ok(await summary.evaluate(el=>el===document.activeElement));
  const after=await edge();
  assert.ok(after<before&&after<bottom,"The new footer must cover the summary’s former position");
  // The label can wrap. Test the whole control, including the second line.
  assert.ok(await summary.evaluate(el=>{
    const b=el.getBoundingClientRect(),x=b.left+b.width/2;
    return Array.from({length:Math.floor(b.height)},(_,i)=>i+.5)
      .every(y=>el.contains(document.elementFromPoint(x,b.top+y)));
  }));
  assert.deepEqual(await p.evaluate(()=>[innerWidth,innerHeight]),[width,height]);
  assert.deepEqual(writes,[]);assert.ok(requests.every(d=>["catalog","tools","describe"].includes(d.action)));
});

for(const [role,width,height] of [["owner",568,153],["participant",568,118]])
test("App settings · a short panel keeps form actions in reading order · "+role+" "+width+"×"+height,async t=>{
  const {p,state,requests,writes}=await mount(t,{role,width,height});
  const panel=p.locator(".apps-host"),find=button(p,"Find & apps");
  const held=Promise.withResolvers(),ready=Promise.withResolvers();t.after(()=>held.resolve());
  state.hook=async d=>{if(d.action==="describe"){ready.resolve();await held.promise;}};
  if(role==="participant"&&!await find.isVisible())await p.locator(".ph-main button.ph-mobile").press("Enter");
  await find.press("Enter");await panel.locator(".ap-row").first().press("Enter");await ready.promise;
  async function tabTo(el){
    const focused=()=>el.evaluate(node=>node===document.activeElement);
    for(let i=0;i<14&&!await focused();i++)await nextAction(p);
    assert.ok(await focused());
  }
  const summary=await panel.locator(".ap-settings summary").elementHandle();
  const check=async()=>{
    assert.ok(await touchTarget(p,".apps-host .ap-settings:not([open]) summary:focus"));
    assert.ok(await summary.evaluate(el=>{
      const b=el.getBoundingClientRect(),x=b.left+b.width/2;
      return el===document.activeElement&&Array.from({length:Math.floor(b.height)},(_,i)=>i+.5)
        .every(y=>el.contains(document.elementFromPoint(x,b.top+y)));
    }));
  };
  const inline=button(panel.locator(".ap-scroll > .ap-bar"),"Run privately");
  await tabTo(summary);await check();held.resolve();await inline.waitFor();await check();
  await p.keyboard.press("Enter");await panel.locator(".ap-settings[open]").waitFor();
  await p.keyboard.press("Enter");await panel.locator(".ap-settings:not([open])").waitFor();await check();
  await resizeViewport(p,width,320);await button(panel.locator(".ap-panel > .ap-bar"),"Run privately").waitFor();
  await resizeViewport(p,width,height);await inline.waitFor();await check();
  const build=panel.locator(".ap-form input").first();
  await tabTo(build);await p.keyboard.type("908");
  const run=await inline.elementHandle();await tabTo(run);
  assert.ok(await touchTarget(p,".apps-host .ap-bar .ap-primary:focus"));
  await resizeViewport(p,width,320);
  assert.ok(await run.evaluate(el=>el===document.activeElement));
  assert.ok(requests.every(d=>["catalog","tools","describe"].includes(d.action)));
  await p.keyboard.press("Enter");await panel.locator(".ap-answer").waitFor();
  assert.deepEqual(requests.filter(d=>d.action==="call").map(d=>d.arguments),[{build:"908"}]);
  assert.deepEqual(writes,[]);
});

for(const role of ["owner","participant"])
test("App settings · reopening after close and withdrawal restores the small panel · "+role,async t=>{
  const {p,user,requests,writes}=await mount(t,{role,width:568,height:320});
  const panel=p.locator(".apps-host"),find=button(p,"Find & apps");
  const summary=panel.locator(".ap-settings summary");
  const inline=button(panel.locator(".ap-scroll > .ap-bar"),"Run privately");
  const pinned=button(panel.locator(".ap-panel > .ap-bar"),"Run privately");
  async function open(){
    if(role==="participant"&&!await find.isVisible())await p.locator(".ph-main button.ph-mobile").press("Enter");
    await find.press("Enter");await panel.locator(".ap-row").first().press("Enter");
    await pinned.waitFor();assert.equal(await panel.count(),1);
    for(let i=0;i<14&&!await summary.evaluate(el=>el===document.activeElement);i++)await nextAction(p);
    assert.ok(await touchTarget(p,".apps-host .ap-settings summary:focus"));
    await resizeViewport(p,568,153);await inline.waitFor();
    assert.ok(await touchTarget(p,".apps-host .ap-settings summary:focus"));
  }
  await open();
  await button(panel,"Close Apps").press("Enter");await panel.waitFor({state:"hidden"});
  await resizeViewport(p,568,320);await open();
  user.apps=false;await p.clock.fastForward(6500);await panel.waitFor({state:"detached"});
  await resizeViewport(p,568,320);user.apps=true;await p.clock.fastForward(6500);
  await panel.waitFor({state:"attached"});await open();
  await resizeViewport(p,568,320);await pinned.waitFor();
  await p.keyboard.press("Enter");await inline.waitFor();
  await p.keyboard.press("Enter");await pinned.waitFor();
  // Shrink while Space is held. Returning to a fractional input at the
  // exact fit boundary must neither run the operation nor clip an edge.
  const build=panel.locator(".ap-form input").first();
  await build.fill("908");
  for(let i=0;i<6&&!await pinned.evaluate(el=>el===document.activeElement);i++)await nextAction(p);
  assert.ok(await touchTarget(p,".apps-host .ap-bar .ap-primary:focus"));
  await p.keyboard.down("Space");await resizeViewport(p,568,156);
  assert.ok(await touchTarget(p,".apps-host .ap-bar .ap-primary:focus"));
  await nextAction(p,true);await p.keyboard.up("Space");
  await inline.waitFor();assert.ok(await touchTarget(p,".apps-host .ap-form input:focus"));
  assert.equal(await build.inputValue(),"908");
  assert.ok(await build.evaluate(el=>{
    const b=el.getBoundingClientRect(),x=b.x+b.width/2;
    return Array.from({length:Math.floor(b.height)},(_,i)=>i+.5)
      .every(y=>el.contains(document.elementFromPoint(x,b.y+y)));
  }));
  assert.ok(requests.every(d=>["catalog","tools","describe","shared"].includes(d.action)));
  assert.deepEqual(writes,[]);
});

for(const role of ["owner","participant"])
test("App settings · failed access refresh releases the form before reopening · "+role,async t=>{
  const {p,app,channel,requests,writes}=await mount(t,{role,width:568,height:156});
  const panel=p.locator(".apps-host"),find=button(p,"Find & apps"),run=button(panel,"Run privately");
  // Forward native observation unchanged and record explicit cleanup.
  const watching=await p.evaluateHandle(()=>{
    const active=new Set();
    for(const [api,selector] of [[ResizeObserver,".ap-panel"],[MutationObserver,".ap-settings"]]){
      const {observe,disconnect}=api.prototype;
      api.prototype.observe=function(el,...options){
        observe.call(this,el,...options);
        if(el.matches?.(selector))active.add(this);
      };
      api.prototype.disconnect=function(){disconnect.call(this);active.delete(this);};
    }
    return active;
  });
  const count=()=>watching.evaluate(active=>active.size);
  if(role==="participant"&&!await find.isVisible())await p.locator(".ph-main button.ph-mobile").press("Enter");
  await find.press("Enter");await panel.locator(".ap-row").first().press("Enter");
  await run.waitFor();assert.equal(await count(),2);
  const field=panel.locator(".ap-form input").first();await field.fill("173");
  let failed=false;
  await p.route("**/api/studio?op=apps",route=>{
    const d=route.request().postDataJSON();
    if(!failed&&d.action==="catalog"&&d.query===app.id){
      failed=true;return route.fulfill({status:503,json:{error:"Apps unavailable"}});
    }
    return route.fallback();
  });
  channel.app_revision++;await p.clock.fastForward(6500);
  const browse=button(panel,"Browse apps");await browse.waitFor();
  assert.ok(failed);assert.equal(await count(),0);assert.equal(await field.count(),0);
  await resizeViewport(p,568,180);assert.equal(await count(),0);
  await browse.press("Enter");await panel.locator(".ap-row").first().press("Enter");
  await run.waitFor();assert.equal(await count(),2);
  assert.ok(requests.every(d=>["catalog","tools","describe","shared"].includes(d.action)));
  await field.fill("321");await run.press("Enter");await panel.locator(".ap-answer").waitFor();
  assert.equal(await count(),0);
  assert.deepEqual(requests.filter(d=>d.action==="call").map(d=>d.arguments),[{build:"321"}]);
  assert.deepEqual(writes,[]);
});

test("App settings · Access & updates stays visible after keyboard collapse and rotation",async t=>{
  const {p,requests,writes}=await mount(t,{role:"participant",width:320,height:180});
  const panel=p.locator(".apps-host"),summary=panel.locator(".ap-settings summary");
  await p.locator(".ph-main button.ph-mobile").press("Enter");
  await button(p,"Find & apps").press("Enter");await panel.locator(".ap-row").first().press("Enter");
  await summary.press("Enter");
  const build=panel.locator(".ap-form input").first();
  await build.fill("908");
  for(let i=0;i<8&&!await summary.evaluate(el=>el===document.activeElement);i++)await nextAction(p,true);
  const visible=()=>touchTarget(p,".apps-host .ap-settings summary:focus");
  await p.keyboard.press("Enter");
  await panel.locator(".ap-settings:not([open])").waitFor();
  assert.ok(await visible());
  await resizeViewport(p,568,180);
  assert.ok(await visible());
  await p.keyboard.press("Enter");await panel.locator(".ap-settings[open]").waitFor();
  assert.equal(await build.inputValue(),"908");assert.deepEqual(writes,[]);
  assert.ok(!requests.some(d=>["preferences","call","share","respond","vote"].includes(d.action)));
});

for(const [role,width,height,w,h,mode] of [
  ["owner",390,640,568,300,"open"],["owner",390,640,568,300,"closed"],
  ["participant",320,640,568,180,"open"],["participant",320,640,568,180,"closed"],
  ["owner",320,640,320,180,"open"],["participant",568,300,320,180,"open"],
  ["owner",320,640,320,180,"read"],["participant",568,300,320,180,"read"]
])
test("App settings · Run privately after rotation · "+role+" "+width+"×"+height+" to "+w+"×"+h+" "+mode,async t=>{
  const {p,requests,writes}=await mount(t,{role,width,height});
  const panel=p.locator(".apps-host"),find=button(p,"Find & apps"),run=button(panel,"Run privately");
  if(role==="participant"&&!await find.isVisible())await p.locator(".ph-main button.ph-mobile").press("Enter");
  await find.press("Enter");await panel.locator(".ap-row").first().press("Enter");await run.waitFor();
  if(mode!=="closed")await panel.locator(".ap-settings summary").press("Enter");
  const build=panel.locator(".ap-form input").first(),original=await run.elementHandle();
  const focused=()=>original.evaluate(el=>el===document.activeElement);
  const visible=()=>touchTarget(p,".apps-host .ap-bar .ap-primary:focus");
  const calls=()=>requests.filter(d=>d.action==="call").map(d=>[d.app,d.tool,d.arguments]);
  await build.fill("908");
  for(let i=0;i<6&&!await focused();i++)await nextAction(p);
  assert.ok(await focused());assert.ok(await visible());
  const pane=panel.locator(".ap-scroll");
  if(mode==="read"){
    const box=await pane.boundingBox();assert.ok(await pane.evaluate(el=>el.scrollTop>0));
    await p.mouse.move(box.x+20,box.y+20);await p.mouse.wheel(0,-1000);
    await p.waitForFunction(()=>document.querySelector(".apps-host .ap-scroll").scrollTop===0);
    assert.ok(!await visible());
  }
  await resizeViewport(p,w,h);
  assert.ok(await focused());assert.equal(await build.inputValue(),"908");
  if(mode==="read"){
    assert.ok(!await visible());assert.equal(await pane.evaluate(el=>el.scrollTop),0);
    // Let a fresh keyboard move bring the action back into view.
    await nextAction(p,true);await nextAction(p);
  }
  assert.ok(await visible());assert.ok(await focused());assert.deepEqual(calls(),[]);
  await p.keyboard.press("Enter");await panel.locator(".ap-answer").waitFor();
  assert.deepEqual(calls(),[["lab","check",{build:"908"}]]);assert.deepEqual(writes,[]);
  assert.ok(!requests.some(d=>["preferences","share","respond","vote"].includes(d.action)));
});

for(const role of ["owner","participant"])for(const read of [false,true])
test("Apps dock · edit a selected value in a long form · "+role+(read?" after scrolling away":" while focused"),async t=>{
  const owner=role==="owner",cut=owner?999:1030,width=read?cut+1:cut;
  const {p,dm,state,requests,writes}=await mount(t,{role,width,height:240});
  if(owner)await dm();
  const notes=Object.fromEntries(Array.from({length:6},(_,i)=>["note"+i,{type:"string",title:"Prior note "+i}]));
  state.hook=d=>d.action==="describe"?{item:{name:d.tool,version:"v1",title:"Check a build",present:true,
    inputSchema:{type:"object",required:["build"],properties:{...notes,build:{type:"string",title:"Build"}}}}}:null;
  const draft=p.locator(owner?"#draft":".ph-main textarea"),panel=p.locator(".apps-host"),pane=panel.locator(".ap-scroll");
  const actions=()=>requests.filter(d=>["preferences","call","share","respond","vote"].includes(d.action));
  await draft.fill("Separate chat draft");
  await p.locator(owner?"#send .apps-add":".ph-main .apps-add").press("Enter");
  await p.locator(".apps-result").first().press("Enter");
  const field=await panel.getByRole("textbox",{name:"Build",exact:true}).elementHandle();
  async function tabTo(target){
    const focused=()=>target.evaluate(el=>el===document.activeElement);
    for(let i=0;i<16&&!await focused();i++)await nextAction(p);
    assert.ok(await focused());
  }
  async function check(away,edited=false){
    const view=await field.evaluate(async el=>{
      await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
      const b=el.getBoundingClientRect();
      return {active:el===document.activeElement,hit:el.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)),
        selection:[el.value,el.selectionStart,el.selectionEnd],direction:el.selectionDirection};
    });
    assert.ok(view.active);assert.equal(view.hit,!away);
    assert.deepEqual(view.selection,edited?["246",3,3]:["245",2,3]);
    if(!edited)assert.equal(view.direction,"backward");
    if(away)assert.equal(await pane.evaluate(el=>el.scrollTop),0);
  }
  await panel.locator(".ap-settings summary").press("Enter");await tabTo(field);
  await p.keyboard.type("245");await p.keyboard.press("Shift+ArrowLeft");await check(false);
  if(read){
    // The dock can begin above the viewport. Aim at the visible part of the reader.
    const {wheelReader}=require("./support/draft_reader.cjs");
    await wheelReader(p,pane,-1800);
    await p.waitForFunction(()=>document.querySelector(".apps-host .ap-scroll").scrollTop===0);
    await check(true);
  }
  for(const size of read?[cut,cut+1]:[cut+1]){
    await resizeViewport(p,size,240);await check(read);
    assert.equal(await panel.evaluate(el=>el.matches(":modal")),size===cut);
  }
  await p.keyboard.type("6");await check(false,true);
  await tabTo(button(panel,"Run privately"));assert.ok(await touchTarget(p,".apps-host .ap-bar .ap-primary:focus"));
  assert.deepEqual(actions(),[]);await p.keyboard.press("Enter");await panel.locator(".ap-answer").waitFor();
  assert.deepEqual(actions().map(d=>[d.action,d.app,d.tool,d.arguments]),[["call","lab","check",{build:"246"}]]);
  assert.equal(await draft.inputValue(),"Separate chat draft");assert.deepEqual(writes,[]);
});

for(const role of ["owner","participant"])for(const width of [880,1180])for(const read of [false,true])
test("Apps dock · Run privately across layout changes · "+role+" from "+width+(read?" reading":" focused"),async t=>{
  const {p,dm,requests,writes}=await mount(t,{role,width,height:350});
  const owner=role==="owner";if(owner)await dm();
  const draft=p.locator(owner?"#draft":".ph-main textarea"),panel=p.locator(".apps-host");
  await draft.fill("Keep this draft.");
  await p.locator(owner?"#send .apps-add":".ph-main .apps-add").press("Enter");
  await p.locator(".apps-result").first().press("Enter");
  const build=panel.locator(".ap-form input").first(),pane=panel.locator(".ap-scroll");
  const run=await button(panel,"Run privately").elementHandle();
  const focused=()=>run.evaluate(el=>el===document.activeElement);
  const actions=()=>requests.filter(d=>["preferences","call","share","respond","vote"].includes(d.action));
  const check=async (size,away)=>{
    assert.equal(await touchTarget(p,".apps-host .ap-bar .ap-primary:focus"),!away);
    assert.ok(await focused());assert.equal(await panel.evaluate(el=>el.matches(":modal")),size===880);
    if(away){
      assert.equal(await pane.evaluate(el=>el.scrollTop),0);
      assert.ok(await run.evaluate(el=>el.getBoundingClientRect().top>=el.closest(".ap-scroll").getBoundingClientRect().bottom));
    }
    assert.equal(await build.inputValue(),"245");assert.deepEqual(actions(),[]);
  };
  await panel.locator(".ap-settings summary").press("Enter");await build.fill("245");
  for(let i=0;i<6&&!await focused();i++)await nextAction(p);
  await check(width,false);
  if(read){
    const box=await pane.boundingBox();assert.ok(await pane.evaluate(el=>el.scrollTop>0));
    await p.mouse.move(box.x+box.width/3,box.y+38);await p.mouse.wheel(0,-1800);
    await p.waitForFunction(()=>document.querySelector(".apps-host .ap-scroll").scrollTop===0);
    await check(width,true);
  }
  for(const size of [width===880?1180:880,width]){
    await resizeViewport(p,size,350);await check(size,read);
  }
  if(read){await nextAction(p,true);await nextAction(p);await check(width,false);}
  await p.keyboard.press("Enter");await panel.locator(".ap-answer").waitFor();
  assert.deepEqual(actions().map(d=>[d.action,d.app,d.tool,d.arguments]),[["call","lab","check",{build:"245"}]]);
  assert.equal(await draft.inputValue(),"Keep this draft.");assert.deepEqual(writes,[]);
});

for(const [role,width,field,action,inverse] of [
  ["owner",320,"pinned","Pin app","Unpin app"],
  ["participant",1180,"subscribed","Follow updates","Unfollow updates"]
])for(const input of ["Space","mouse"])for(const change of ["unchanged","reversed","returned"])
test("App preference refresh during press · "+role+" "+input+" "+change,async t=>{
  const {p,app,channel,state,requests,writes}=await mount(t,{role,width,height:640});
  const panel=p.locator(".apps-host"),off=button(panel,action),on=button(panel,inverse);
  app.preference_stamp="reviewed";
  state.hook=d=>{if(d.action==="preferences"){app[field]=d[field];return {item:app};}};
  const saves=()=>requests.filter(d=>d.action==="preferences");
  const save=value=>({action:"preferences",app:app.id,revision:app.revision,preference_stamp:"reviewed",[field]:value});
  async function refresh(value){
    const read=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON()?.action==="catalog"&&
      r.request().postDataJSON().query===app.id);
    app[field]=value;channel.app_revision++;await p.clock.fastForward(6500);
    await (await read).finished();await (value?on:off).waitFor();
  }
  await button(p,"Find & apps").press("Enter");await panel.locator(".ap-row").first().press("Enter");
  if(field==="subscribed")await panel.locator(".ap-settings summary").press("Enter");
  await off.focus();
  if(input==="mouse"){
    const box=await off.boundingBox();
    await p.mouse.move(box.x+box.width/2,box.y+box.height/2);await p.mouse.down();
  }else await p.keyboard.down("Space");
  await refresh(change!=="unchanged");
  // The label can come back without restoring the authority of the old press.
  if(change==="returned")await refresh(false);
  assert.deepEqual(saves(),[]);
  if(input==="mouse")await p.mouse.up();else await p.keyboard.up("Space");
  if(change==="unchanged")await on.waitFor();
  await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  const expected=change==="unchanged"?[save(true)]:[];
  assert.deepEqual(saves(),expected,"Only an unchanged action may commit on release");
  const active=change!=="returned",current=active?on:off;
  assert.equal(app[field],active);
  if(input==="mouse")await current.click();else await current.press("Space");
  await (active?off:on).waitFor();
  assert.deepEqual(saves(),[...expected,save(!active)]);assert.equal(app[field],!active);
  assert.deepEqual(writes,[]);assert.ok(!requests.some(d=>["call","share","respond","vote"].includes(d.action)));
});

for(const [role,width] of [["owner",320],["participant",1180]])
for(const [field,action,after] of [
  ["enabled","Enable app","Pin app"],
  ["pinned","Pin app","Unpin app"],
  ["subscribed","Follow updates","Unfollow updates"]
])for(const renewed of [false,true])
test("App grant during Space · "+role+" "+action+(renewed?" · reissued":" · unchanged"),async t=>{
  const {p,app,channel,state,requests,writes}=await mount(t,{role,width,height:640});
  const panel=p.locator(".apps-host"),choice=button(panel,action);
  app.enabled=field!=="enabled";app.preference_stamp="original";
  state.hook=d=>{if(d.action==="preferences"){app[field]=d[field];return {item:app};}};
  const saves=()=>requests.filter(d=>d.action==="preferences");
  const frame=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  await button(p,"Find & apps").press("Enter");await panel.locator(".ap-row").first().press("Enter");
  if(field==="subscribed")await panel.locator(".ap-settings summary").press("Enter");
  await choice.focus();await p.keyboard.down("Space");
  const read=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON()?.action==="catalog"&&
    r.request().postDataJSON().query===app.id);
  // Reissue exactly the same permissions for the same installation.
  if(renewed)app.preference_stamp="renewed";
  channel.app_revision++;await p.clock.fastForward(6500);
  await (await read).finished();await frame();
  assert.deepEqual(saves(),[]);
  await p.keyboard.up("Space");await frame();
  if(renewed){
    assert.deepEqual(saves(),[],"The held key belongs to the previous grant");
    // A fresh press must work without reopening Settings or moving focus.
    assert.equal(await choice.and(panel.locator("button:focus")).count(),1);
    await p.keyboard.press("Space");
  }
  await button(panel,after).waitFor();
  assert.deepEqual(saves(),[{action:"preferences",app:app.id,revision:app.revision,
    preference_stamp:renewed?"renewed":"original",[field]:true}]);
  assert.equal(app[field],true);assert.deepEqual(writes,[]);
  assert.ok(!requests.some(d=>["call","share","respond","vote"].includes(d.action)));
});

for(const [role,width] of [["owner",320],["participant",1180]])for(const renewed of [false,true])
test("App enable after a dropped reply · held Enter · "+role+(renewed?" · reissued":" · unchanged"),async t=>{
  const {p,app,requests,writes}=await mount(t,{role,width,height:640});
  const panel=p.locator(".apps-host"),enable=button(panel,"Enable app");
  app.enabled=false;app.preference_stamp="original";
  await button(p,"Find & apps").press("Enter");await panel.locator(".ap-row").first().press("Enter");
  const saves=[],started=Promise.withResolvers(),release=Promise.withResolvers();
  t.after(()=>release.resolve());
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action!=="preferences")return route.fallback();
    if(saves.push(body)===1){
      started.resolve();await release.promise;
      if(renewed)app.preference_stamp="renewed";
      return route.abort("failed");
    }
    app.enabled=body.enabled;return route.fulfill({json:{item:app}});
  });
  await enable.focus();await p.keyboard.down("Enter");await started.promise;
  const read=p.waitForResponse(r=>r.url().includes("op=apps")&&r.request().postDataJSON()?.action==="catalog"&&
    r.request().postDataJSON().query===app.id);
  await p.keyboard.down("Enter");release.resolve();await (await read).finished();
  await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  await p.keyboard.down("Enter");await p.keyboard.up("Enter");
  const save=preference_stamp=>({action:"preferences",app:app.id,revision:app.revision,enabled:true,preference_stamp});
  assert.deepEqual(saves,[save("original")]);assert.equal(app.enabled,false);
  assert.equal(await enable.and(panel.locator("button:enabled:focus")).count(),1);
  await p.keyboard.press("Enter");await button(panel,"Pin app").waitFor();
  assert.deepEqual(saves,[save("original"),save(renewed?"renewed":"original")]);
  assert.equal(app.enabled,true);assert.deepEqual(writes,[]);
  assert.ok(!requests.some(d=>["call","share","respond","vote"].includes(d.action)));
});

for(const [width,height,dir,phase] of [
  [320,220,"rtl","pending"],[568,180,"ltr","pending"],[320,220,"rtl","lost"],
  [320,220,"ltr","saved"],[390,640,"ltr","edit"]
])test("Channel private response · repeat touch at Send · "+phase+" "+width+"×"+height+" "+dir,async t=>{
  const {p,card,channel,history,state,requests,writes}=await mount(t,{role:"participant",width,height});
  const row=p.locator('.ph-main .ph-feed [data-message="39"]'),draft=p.locator(".ph-main textarea");
  await row.locator(".ap-card").waitFor();signedPrivateCard(card,history);
  card.audience="#Infrastructure • 3 people";channel.app_revision++;await p.clock.fastForward(6100);
  await row.getByRole("table").waitFor();await draft.fill("Separate chat draft");
  await p.evaluate(dir=>{
    document.documentElement.dir=dir;
    const sheet=[...document.styleSheets].find(s=>s.href?.endsWith("/apps.css"));
    for(const [key,size] of [[".ap-btn",28],[".ap-field",28],["[role=status]",26]])
      sheet.insertRule(".ap-card "+key+"{font-size:"+size+"px!important}",sheet.cssRules.length);
  },dir);
  const send=button(row,"Send privately"),retry=button(row,"Retry same response"),notice=row.locator(".ap-card>[role=status]");
  const held=Promise.withResolvers(),lost={error:"Synthetic lost reply"},saved={event:card.event,submitted:true};
  t.after(()=>held.resolve(lost));
  const attempts=[],started=Promise.withResolvers();
  state.hook=d=>{if(d.action==="respond"){started.resolve();return attempts.push(d)===1?held.promise:saved;}};
  await button(row,"Choose build").tap();await row.getByLabel("Build",{exact:true}).selectOption({label:"B"});
  await send.scrollIntoViewIfNeeded();
  const box=await send.boundingBox(),tap=()=>p.touchscreen.tap(box.x+box.width/2,box.y+box.height/2);
  await tap();await started.promise;await notice.getByText("Sending privately…",{exact:true}).waitFor();
  if(phase==="lost"){held.resolve(lost);await retry.waitFor();}
  if(phase==="saved"){held.resolve(saved);await notice.getByText("Sent privately.",{exact:true}).waitFor();}
  const owned=await notice.evaluate(el=>el.contains(document.activeElement));
  await tap();
  assert.equal(await p.locator(".apps-host").isVisible(),false);
  assert.ok(owned);assert.equal(attempts.length,1);
  if(phase==="saved"){
    await button(row,"Open").tap();await p.locator(".apps-host").waitFor();
    await p.keyboard.press("Escape");await p.locator(".apps-host").waitFor({state:"hidden"});
  }else{
    if(phase==="edit")await draft.fill("Continuing the draft");
    held.resolve(lost);await retry.waitFor();
    if(phase==="edit")assert.ok(await draft.evaluate(el=>el===document.activeElement));
    await retry.tap();await notice.getByText("Sent privately.",{exact:true}).waitFor();
    assert.equal(attempts.length,2);assert.deepEqual(attempts[1],attempts[0]);
  }
  assert.equal(await draft.inputValue(),phase==="edit"?"Continuing the draft":"Separate chat draft");
  assert.deepEqual(writes,[]);assert.ok(!requests.some(d=>["call","share","vote"].includes(d.action)));
});

for(const [opened,change] of [[true,"replacement"],[false,"replacement"],[true,"empty"],[true,"closed"]])
test("Channel and discussion · later root read wins · "+change+(opened?" after closing Apps":" without Apps"),async t=>{
  const {p,history,channel,card,requests,writes}=await mount(t,{role:"participant",width:1320,height:846});
  const main=p.locator(".ph-main"),side=p.locator(".ph-side"),panel=p.locator(".apps-host");
  const row=main.locator('[data-message="39"]'),root=side.locator('[data-message="39"]');
  await row.locator(".ap-card").waitFor();signedPrivateCard(card,history);
  card.audience="#Infrastructure · 3 people";delete card.actions[0].inputSchema.properties.build.enum;
  channel.app_revision++;await p.clock.fastForward(6100);await button(row,"Choose build").waitFor();
  await startParticipantThread(p,39);await button(root,"Choose build").waitFor();
  if(opened){
    await button(row,"Open").click();await button(panel,"Choose build").waitFor();
    await button(p,"Close Apps").click();
  }
  const draft=side.locator(".ph-compose textarea");
  await draft.fill("Unsent discussion reply");

  // Both responses describe the same change. Let the later discussion
  // read finish first, then edit its answer before the main feed returns.
  const held=Promise.withResolvers(),reads=[];
  t.after(()=>held.resolve());
  await p.route("**/api/studio?op=channel-read*",async route=>{
    const id=new URL(route.request().url()).searchParams.get("root");
    reads.push(id);if(!id)await held.promise;
    return route.fallback();
  });
  const label="Review revised build",editing=change==="replacement";
  if(editing){card.stamp="replacement-question";card.actions[0].label=label;}
  else if(change==="empty")delete history.at(-1).app_card;
  else{card.can_respond=false;card.actions=[];}
  history[37].body="Main feed refreshed.";
  const current=scope=>editing?button(scope,label):
    scope.getByText(change==="empty"?history.at(-1).body:"Read-only",{exact:true});
  const visible=()=>Promise.all([row,root].map(async scope=>
    [await current(scope).count(),await button(scope,"Choose build").count()]));
  const field=root.getByLabel("Build",{exact:true});
  channel.app_revision++;await p.clock.fastForward(6100);await current(root).waitFor();
  const first=await visible();
  if(editing){await current(root).click();await field.fill("My revised answer");}
  held.resolve();
  await main.locator('[data-message="38"]').getByText(history[37].body,{exact:true}).waitFor();
  assert.deepEqual(reads,[null,"39"]);
  assert.deepEqual(await visible(),[[1,0],[1,0]],"after the main feed returns");
  assert.deepEqual(first,[[1,0],[1,0]],"while the main feed is pending");
  if(editing){assert.equal(await field.inputValue(),"My revised answer");assert.ok(await field.isEditable());}
  assert.equal(await draft.inputValue(),"Unsent discussion reply");assert.deepEqual(writes,[]);
  assert.ok(requests.every(b=>["catalog","shared"].includes(b.action)));
});
async function discussionReturnDesk(t,width){
  const data=await mount(t,{width,height:760}),{p,dm,history,channel,human,card}=data;
  signedPrivateCard(card,history);card.destination={thread:"group:8",root:0};card.audience="#Infrastructure · 3 people";
  const posts=[],state={};
  await p.route("**/api/studio?op=conversation**",route=>{
    const q=new URL(route.request().url()).searchParams;if(!q.has("root"))return route.fallback();
    const root=history.at(-1),item={...history[16],id:41,body:"Latest",reply:{id:root.id,member_id:root.member_id,body:root.body}};
    return route.fulfill({json:{thread:"group:8",group:{...channel,members:["eng"],people:[human]},
      names:{[human.id]:human.name,...state.names},root,items:[item],before:null}});
  });
  await p.route("**/api/studio?op=group-message",route=>{posts.push(route.request().postDataJSON());return route.fulfill({json:{event_id:42}});});
  await dm();const room=p.locator('#chat-rail [data-thread="group:8"]');
  if(!await room.isVisible())await p.locator("#rail-toggle").click();
  await room.click();await p.fill("#draft","Channel draft");
  await chooseMessageAction(p.locator('#messages [data-message="39"]'),"Reply in thread");
  const log=p.locator(".discussion-list");await button(log.locator('[data-message="39"]'),"Choose build").waitFor();
  return {...data,log,state,posts,reply:p.locator("#discussion-draft")};
}

for(const width of [390,1180])for(const repaint of [false,"row","card"])test('Agent2 owner discussion launcher return '+width+' repaint='+repaint,async t=>{
  const {p,log,state,posts,writes,requests,reply,card,channel}=await discussionReturnDesk(t,width);
  await reply.fill('Separate discussion draft');
  const row=log.locator('[data-message="39"]'),open=button(row,'Open'),old=await open.elementHandle();
  const slot=await row.locator('.apps-inline').elementHandle();
  await open.press('Enter');const panel=p.locator('.apps-host');await button(panel,'Choose build').waitFor();
  if(repaint){
    if(repaint==='row')state.names={eng:'Sam Rivera'};else{card.author='Sam Rivera';channel.app_revision++;}
    await p.clock.fastForward(9000);await p.waitForFunction(el=>!el.isConnected,old);await open.waitFor();
    assert.equal(await slot.evaluate(el=>el.isConnected),repaint==='card');
  }
  assert.ok(await panel.isVisible());await button(panel,'Close Apps').press('Enter');await panel.waitFor({state:'hidden'});
  const actual=await p.evaluate(()=>{const el=document.activeElement,r=el.getBoundingClientRect(),h=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);return {tag:el.tagName,id:el.id,text:el.textContent.slice(0,100),side:!!el.closest('#side-discussion'),full:r.width>0&&r.height>0&&r.top>=0&&r.bottom<=innerHeight&&r.left>=0&&r.right<=innerWidth,hit:h===el||el.contains(h)}});
  console.log('AGENT2_APPS_DISCUSSION_RETURN',JSON.stringify({width,repaint,actual}));
  assert.equal(await reply.inputValue(),'Separate discussion draft');assert.equal(await p.locator('#draft').inputValue(),'Channel draft');assert.deepEqual(posts,[]);assert.deepEqual(writes,[]);assert.ok(requests.every(r=>['catalog','shared'].includes(r.action)));
  assert.ok(actual.side&&actual.full&&actual.hit&&actual.tag==="BUTTON"&&actual.text==="Open",JSON.stringify(actual));
});
for(const width of [390,1180])for(const repaint of [false,"row","card"])test('Agent2 participant discussion launcher return '+width+' repaint='+repaint,async t=>{
  const {p,history,channel,human,card,requests,writes}=await mount(t,{role:'participant',width,height:760});
  const main=p.locator('.ph-main'),side=p.locator('.ph-side'),panel=p.locator('.apps-host');
  const row=main.locator('[data-message="39"]'),root=side.locator('[data-message="39"]');
  await row.locator('.ap-card').waitFor();signedPrivateCard(card,history);card.audience='#Infrastructure · 3 people';
  channel.app_revision++;await p.clock.fastForward(6100);await button(row,'Choose build').waitFor();
  await main.locator('textarea').fill('Keep the channel draft.');await startParticipantThread(p,39);
  const reply=side.locator('textarea');await reply.fill('Keep the discussion draft.');
  const open=button(root,'Open');await open.waitFor();const prior=await open.elementHandle(),slot=await root.locator('.apps-inline').elementHandle();
  await open.press('Enter');await button(panel,'Choose build').waitFor();
  if(repaint){
    if(repaint==='row'){human.name='Sam Rivera';history.at(-1).discussion={root:39,count:1,latest:40,participants:['eng'],member_id:'eng',body:history.at(-1).body};}
    else card.author='Sam Rivera';
    channel.app_revision++;await p.clock.fastForward(6100);await p.waitForFunction(el=>!el.isConnected,prior);await open.waitFor();
    assert.equal(await slot.evaluate(el=>el.isConnected),repaint==='card');
  }
  await button(panel,'Close Apps').press('Enter');await panel.waitFor({state:'hidden'});
  const state=await open.evaluate(el=>{const r=el.getBoundingClientRect(),h=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);return {owned:el===document.activeElement,full:r.width>0&&r.height>0&&r.top>=0&&r.bottom<=innerHeight&&r.left>=0&&r.right<=innerWidth,hit:h===el||el.contains(h),actual:document.activeElement.outerHTML.slice(0,180)}});
  console.log('AGENT2_PARTICIPANT_DISCUSSION_RETURN',JSON.stringify({width,repaint,state}));assert.ok(state.owned&&state.full&&state.hit,JSON.stringify(state));
  assert.equal(await reply.inputValue(),'Keep the discussion draft.');assert.equal(await main.locator('textarea').inputValue(),'Keep the channel draft.');assert.deepEqual(writes,[]);assert.ok(requests.every(r=>['catalog','shared'].includes(r.action)));
});

for(const [width,target] of [[1320,320],[320,1180]])for(const dir of ["ltr","rtl"])
test("Agent2 Apps pin · exact keyboard shortcut follows responsive navigation "+width+"→"+target+" "+dir,async t=>{
  const {p,app,state,requests,writes}=await mount(t,{width,height:640});
  await p.evaluate(value=>document.documentElement.dir=value,dir);
  const items=Array.from({length:9},(_,i)=>({...app,id:"pin-"+i,name:"Build status "+i,pinned:true}));
  state.hook=data=>data.action==="catalog"?{items,pins:items,next:null}:null;
  await button(p,"Find & apps").click();await p.locator(".ap-row").first().waitFor();await button(p,"Close Apps").click();
  const index=6,pin=p.locator('#nav .apps-pin[data-app="pin-'+index+'"]'),old=await pin.elementHandle();
  await p.locator('#nav .apps-pin[data-app="pin-'+(index-1)+'"]').focus();await nextAction(p);
  const sample=()=>pin.evaluate(async el=>{const {elementPlacement}=await import('/ui.js'),r=el.getBoundingClientRect(),placement=elementPlacement(el),nav=el.closest('#nav');return {
    focus:document.activeElement===el,focusVisible:el.matches(':focus-visible'),rect:[r.left,r.right,r.top,r.bottom],clip:placement?.clip,
    full:placement?.full,hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),scroll:nav.scrollLeft};});
  const before=await sample();assert.ok(before.focus&&before.focusVisible&&before.full&&before.hit,JSON.stringify(before));
  const count=requests.length;await resizeViewport(p,target,640);
  const after=await sample();console.log("AGENT2_APPS_PIN_ROTATE",JSON.stringify({width,target,dir,before,after}));
  assert.equal(requests.length,count);assert.ok(await old.evaluate(el=>el.isConnected&&el.dataset.app==="pin-6"));
  assert.ok(after.focus&&after.focusVisible&&after.full&&after.hit,"The same current keyboard shortcut must stay visible on resize: "+JSON.stringify(after));
  await p.keyboard.press("Enter");await p.locator(".apps-host[open] .ap-form").waitFor();
  assert.deepEqual(requests.slice(count).filter(r=>r.action==="tools").map(r=>[r.app,r.revision]),[["pin-6",app.revision]]);
  assert.ok(!requests.some(r=>["call","vote","respond","preferences"].includes(r.action)));assert.deepEqual(writes,[]);
  await button(p,"Close Apps").click();assert.ok(await pin.evaluate(el=>document.activeElement===el));
});

for(const [dir,mode] of [["ltr","wheel"],["rtl","wheel"],["ltr","newer focus"],["rtl","remove"],["ltr","reorder"],["rtl","reorder"]])
test("Agent2 Apps pin · responsive current reader ownership "+dir+" "+mode,async t=>{
  const {p,app,state,channel,requests,writes}=await mount(t,{width:1320,height:640});
  await p.evaluate(value=>document.documentElement.dir=value,dir);
  let items=Array.from({length:9},(_,i)=>({...app,id:"pin-"+i,name:"Build status "+i,pinned:true}));
  state.hook=data=>data.action==="catalog"?{items,pins:items,next:null}:null;
  await button(p,"Find & apps").click();await p.locator(".ap-row").first().waitFor();await button(p,"Close Apps").click();
  const mast=p.locator("#nav"),pin=mast.locator('.apps-pin[data-app="pin-6"]'),old=await pin.elementHandle();
  await mast.locator('.apps-pin[data-app="pin-5"]').focus();await nextAction(p);
  const sample=()=>pin.evaluate(async el=>{const {elementPlacement}=await import('/ui.js'),r=el.getBoundingClientRect(),place=elementPlacement(el);return {
    focus:document.activeElement===el,focusVisible:el.matches(':focus-visible'),rect:[r.left,r.right],clip:[place.clip.left,place.clip.right],full:place.full,
    hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),scroll:el.closest('#nav').scrollLeft};});
  const before=await sample();assert.ok(before.focus&&before.focusVisible&&before.full&&before.hit,JSON.stringify(before));
  const directory=button(p,"Find & apps"),logout=p.locator("#logout");let scrolled;
  if(mode==="wheel"){
    assert.notEqual(before.scroll,0);const bounds=await mast.boundingBox();
    await p.evaluate(()=>{window.pinWheel=[];document.getElementById('nav').addEventListener('wheel',e=>{if(e.isTrusted)pinWheel.push(e.deltaX);},{passive:true});});
    await p.mouse.move(bounds.x+bounds.width/2,bounds.y+bounds.height/2);await p.mouse.wheel(-before.scroll,0);
    await p.waitForFunction(()=>document.getElementById('nav').scrollLeft===0);await p.waitForFunction(()=>pinWheel.length>0);
    // Reaching an RTL edge can precede native compositor settlement. A
    // resize during that final scroll may preserve the old normalized
    // coordinate instead of the raw edge. Measure the settled reader here.
    assert.ok(await mast.evaluate(async el=>{
      let stable=0;
      for(let i=0;i<120&&stable<8;i++){
        await new Promise(requestAnimationFrame);
        stable=el.scrollLeft===0?stable+1:0;
      }
      return stable===8;
    }),"Actual wheel settles at the selected edge before resizing");
    scrolled=await sample();assert.ok(scrolled.focus&&!scrolled.hit&&!scrolled.full,JSON.stringify(scrolled));
  }else if(mode==="newer focus"){
    await logout.focus();assert.ok(await logout.evaluate(el=>el===document.activeElement));
  }else{
    const first=items.find(item=>item.id==="pin-6");
    items=items.filter(item=>item!==first);
    if(mode==="reorder")items.push({...first,name:"Updated build status"});
    const response=p.waitForResponse(r=>r.url().includes("op=snapshot"));channel.app_revision++;await p.clock.fastForward(6500);await response;
    if(mode==="remove"){
      await pin.waitFor({state:"detached"});assert.ok(await directory.evaluate(el=>el===document.activeElement));
    }else{
      await p.waitForFunction(()=>document.querySelector('#nav .apps-pin[data-app="pin-6"]')?.textContent==="Updated build status");
      assert.ok(await old.evaluate(el=>el.isConnected&&el===document.activeElement));assert.ok((await sample()).full);
    }
  }
  const count=requests.length;await resizeViewport(p,320,640);
  const after=mode==="remove"?null:await sample();console.log("AGENT2_APPS_PIN_OWNERSHIP",JSON.stringify({dir,mode,before,scrolled,after,active:await p.evaluate(()=>document.activeElement.outerHTML.slice(0,180))}));
  if(mode==="wheel"){
    assert.ok(after.focus&&!after.hit&&!after.full);assert.equal(after.scroll,0,"Deliberate horizontal reading must not jump back on resize: "+JSON.stringify({before,scrolled,after}));
  }else if(mode==="newer focus")assert.ok(await logout.evaluate(el=>el===document.activeElement));
  else if(mode==="remove")assert.ok(await directory.evaluate(el=>el===document.activeElement));
  else assert.ok(after.focus&&after.full&&after.hit);
  assert.equal(requests.length,count);assert.ok(requests.every(r=>r.action==="catalog"));assert.deepEqual(writes,[]);
});

test("Agent2 Apps pin · immediate RTL resize uses native reading position without revealing the pin",async t=>{
  const {p,app,state,requests,writes}=await mount(t,{width:1320,height:640});
  await p.evaluate(()=>document.documentElement.dir="rtl");
  const items=Array.from({length:9},(_,i)=>({...app,id:"pin-"+i,name:"Build status "+i,pinned:true}));
  state.hook=data=>data.action==="catalog"?{items,pins:items,next:null}:null;
  await button(p,"Find & apps").click();await p.locator(".ap-row").first().waitFor();await button(p,"Close Apps").click();
  const mast=p.locator("#nav"),pin=mast.locator('.apps-pin[data-app="pin-6"]'),old=await pin.elementHandle();
  await mast.locator('.apps-pin[data-app="pin-5"]').focus();await nextAction(p);
  const sample=()=>pin.evaluate(async el=>{const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect(),placement=elementPlacement(el),nav=el.closest("#nav");
    return {focus:document.activeElement===el,keyboard:el.matches(":focus-visible"),full:placement.full,
      hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),raw:nav.scrollLeft,limit:nav.scrollWidth-nav.clientWidth};});
  const before=await sample();assert.ok(before.focus&&before.keyboard&&before.full&&before.hit&&before.raw<0,JSON.stringify(before));
  const changed=Promise.withResolvers();let boundary;
  await p.exposeFunction("resizeAtPinEdge",async value=>{
    boundary=value;
    try{await p.setViewportSize({width:320,height:640});changed.resolve();}
    catch(error){changed.reject(error);}
  });
  await mast.evaluate(el=>{
    const pin=el.querySelector('[data-app="pin-6"]'),desc=Object.getOwnPropertyDescriptor(Element.prototype,"scrollLeft"),reveal=pin.scrollIntoView;
    window.pinEdgeSent=false;window.pinWheel=[];window.pinRevealWrites=[];window.pinViewportChanged=false;
    Object.defineProperty(el,"scrollLeft",{configurable:true,get(){return desc.get.call(this);},
      set(value){pinRevealWrites.push(["scrollLeft",value]);desc.set.call(this,value);}});
    pin.scrollIntoView=function(...args){pinRevealWrites.push(["scrollIntoView",args]);return reveal.apply(this,args);};
    el.addEventListener("wheel",e=>{if(e.isTrusted)pinWheel.push(e.deltaX);},{passive:true});
    // Take the real native edge event, not an artificial scroll position.
    // The compositor may still be settling when this resize reaches it.
    el.addEventListener("scroll",()=>{
      if(pinEdgeSent||el.scrollLeft!==0||!pinWheel.length)return;
      pinEdgeSent=true;const r=pin.getBoundingClientRect(),b=el.getBoundingClientRect();
      window.resizeAtPinEdge({raw:el.scrollLeft,limit:el.scrollWidth-el.clientWidth,focus:document.activeElement===pin,width:innerWidth,
        hidden:r.right<=b.left+el.clientLeft});
    },{passive:true});
    window.addEventListener("resize",()=>{if(innerWidth===320)pinViewportChanged=true;});
  });
  const count=requests.length,bounds=await mast.boundingBox();
  await p.mouse.move(bounds.x+bounds.width/2,bounds.y+bounds.height/2);await p.mouse.wheel(-before.raw,0);
  await p.waitForFunction(()=>window.pinEdgeSent);await changed.promise;await p.waitForFunction(()=>window.pinViewportChanged);
  assert.deepEqual(await p.evaluate(()=>pinWheel),[-before.raw]);
  assert.deepEqual(boundary,{raw:0,limit:before.limit,focus:true,width:1320,hidden:true});
  assert.ok(await mast.evaluate(async el=>{
    let last=el.scrollLeft,stable=0;
    for(let i=0;i<120&&stable<8;i++){
      await new Promise(requestAnimationFrame);const raw=el.scrollLeft;
      stable=raw===last?stable+1:0;last=raw;
    }
    return stable===8;
  }),"Native resized viewport settles");
  const after=await sample(),explicit=await p.evaluate(()=>pinRevealWrites);
  console.log("AGENT2_APPS_PIN_NATIVE_EDGE",JSON.stringify({before,boundary,after,explicit,
    requestDelta:requests.length-count,nonCatalog:requests.filter(r=>r.action!=="catalog").length,writes:writes.length}));
  assert.deepEqual(explicit,[],"No application reveal or scroll write may move a deliberately scrolled-away pin");
  assert.ok(after.focus&&after.keyboard&&!after.hit&&!after.full&&await old.evaluate(el=>el.isConnected&&el===document.activeElement),JSON.stringify(after));
  assert.equal(requests.length,count);assert.ok(requests.every(r=>r.action==="catalog"));assert.deepEqual(writes,[]);
  // A native in-flight RTL reflow can keep the exact raw edge or the old
  // normalized coordinate (within one CSS pixel of rounded native widths).
  // Neither can reveal the scrolled-away pin. Settled wheel tests stay exact.
  assert.ok(after.raw===0||Math.abs(after.raw+after.limit-boundary.limit)<=1,JSON.stringify({boundary,after}));
});

for(const dir of ["ltr","rtl"])for(const mode of ["stationary","wheel","canceled wheel"])
test("Agent2 Apps pin · Team nested "+dir+" "+mode+" owns nested scrollport",async t=>{
  const {p,app,state,requests,writes}=await mount(t,{width:480,height:640,team:true});
  await p.locator(".team-overview").waitFor();
  await p.evaluate(dir=>document.documentElement.dir=dir,dir);
  const items=Array.from({length:9},(_,i)=>({...app,id:"pin-"+i,name:"Build status "+i,pinned:true}));
  state.hook=data=>data.action==="catalog"?{items,pins:items,next:null}:null;
  await button(p,"Find & apps").click();await p.locator(".ap-row").first().waitFor();await button(p,"Close Apps").click();
  const mast=p.locator("#nav"),nested=mast.locator(".apps-nav"),pin=nested.locator('.apps-pin[data-app="pin-6"]'),old=await pin.elementHandle();
  await nested.locator('.apps-pin[data-app="pin-5"]').focus();await nextAction(p);
  const sample=()=>pin.evaluate(async el=>{
    const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect(),place=elementPlacement(el),inner=el.parentElement,outer=inner.parentElement;
    return {focus:document.activeElement===el,keyboard:el.matches(":focus-visible"),full:place?.full,
      hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),
      raw:inner.scrollLeft,limit:inner.scrollWidth-inner.clientWidth,outer:outer.scrollLeft,
      outerLimit:outer.scrollWidth-outer.clientWidth,overflow:getComputedStyle(inner).overflowX,
      rect:[r.left,r.right],clip:[place.clip.left,place.clip.right]};
  });
  const before=await sample();
  assert.ok(before.focus&&before.keyboard&&before.full&&before.hit&&before.raw!==0&&before.outer===0&&before.overflow==="auto",JSON.stringify(before));
  let scrolled;
  if(mode!=="stationary"){
    await nested.evaluate((el,cancel)=>{
      window.teamPinWheel=[];
      el.addEventListener("wheel",e=>{if(e.isTrusted)teamPinWheel.push(e.deltaX);if(cancel)e.preventDefault();},{passive:false});
    },mode==="canceled wheel");
    const bounds=await nested.boundingBox();
    await p.mouse.move(bounds.x+bounds.width/2,bounds.y+bounds.height/2);
    await p.mouse.wheel(-before.raw,0);
    await p.waitForFunction(()=>teamPinWheel.length>0);
    if(mode==="wheel")await p.waitForFunction(()=>document.querySelector("#nav .apps-nav").scrollLeft===0);
    const expect=mode==="wheel"?0:before.raw;
    assert.ok(await nested.evaluate(async(el,expect)=>{
      let stable=0;for(let i=0;i<120&&stable<8;i++){await new Promise(requestAnimationFrame);stable=el.scrollLeft===expect?stable+1:0;}return stable===8;
    },expect),"Trusted native horizontal motion has settled");
    assert.deepEqual(await p.evaluate(()=>teamPinWheel),[-before.raw]);
    scrolled=await sample();assert.ok(scrolled.focus&&scrolled.keyboard);
    assert.equal(scrolled.raw,expect);assert.equal(scrolled.outer,0);
    if(mode==="wheel")assert.ok(!scrolled.full&&!scrolled.hit,JSON.stringify(scrolled));
    else assert.ok(scrolled.full&&scrolled.hit,JSON.stringify(scrolled));
  }
  // Distinguish explicit application restoration from native reflow.
  await nested.evaluate(el=>{
    window.teamPinRevealWrites=[];
    for(const [label,port] of [["inner",el],["outer",el.parentElement]]){
      const desc=Object.getOwnPropertyDescriptor(Element.prototype,"scrollLeft");
      Object.defineProperty(port,"scrollLeft",{configurable:true,get(){return desc.get.call(this)},set(value){teamPinRevealWrites.push([label,value]);desc.set.call(this,value)}});
    }
    const pin=el.querySelector('[data-app="pin-6"]'),reveal=pin.scrollIntoView;
    pin.scrollIntoView=function(...args){teamPinRevealWrites.push(["reveal",args]);return reveal.apply(this,args);};
  });
  const count=requests.length;await resizeViewport(p,320,640);
  const after=await sample(),explicit=await p.evaluate(()=>teamPinRevealWrites);
  console.log("AGENT2_TEAM_PIN",JSON.stringify({dir,mode,before,scrolled,after,explicit,requestDelta:requests.length-count,writes:writes.length}));
  assert.ok(after.focus&&after.keyboard&&await old.evaluate(el=>el.isConnected&&el===document.activeElement));
  if(mode==="wheel"){
    assert.deepEqual(explicit,[],"A deliberate nested-reader scroll must not be overridden");
    assert.ok(!after.full&&!after.hit);assert.equal(after.raw,0);
  }else{
    assert.ok(after.full&&after.hit,"The owned exact shortcut must remain visible: "+JSON.stringify(after));
  }
  assert.equal(after.outer,0);assert.equal(requests.length,count);assert.ok(requests.every(r=>r.action==="catalog"));assert.deepEqual(writes,[]);
  if(mode==="stationary"){
    await p.keyboard.press("Enter");await p.locator(".apps-host[open] .ap-form").waitFor();
    assert.deepEqual(requests.slice(count).filter(r=>r.action==="tools").map(r=>[r.app,r.revision]),[["pin-6",app.revision]]);
    assert.ok(!requests.some(r=>["call","vote","respond","preferences"].includes(r.action)));assert.deepEqual(writes,[]);
    await button(p,"Close Apps").click();assert.ok(await pin.evaluate(el=>document.activeElement===el));
  }
});

for(const width of [320,1180])test("App pins exact identity survives authored suffix collision and rename at "+width,async t=>{
 const {p,app,channel,state,requests,writes}=await mount(t,{width,height:640});
 const items=[{...app,id:"pin-a",name:"Review",pinned:true},{...app,id:"pin-b",name:"Review",pinned:true},{...app,id:"pin-c",name:"Review · pin-a",pinned:true}];
 state.hook=d=>d.action==="catalog"?{items,pins:items,next:null}:null;
 await button(p,"Find & apps").click();await p.locator(".ap-row").first().waitFor();await button(p,"Close Apps").click();
 const pins=p.locator("#nav .apps-pin");await pins.nth(2).waitFor();assert.equal(await pins.count(),3);
 const target=p.locator('#nav .apps-pin[data-app="pin-c"]');await target.focus();const original=await target.elementHandle();
 const observed=await pins.evaluateAll(es=>es.map(e=>({id:e.dataset.app,text:e.innerText,title:e.title}))),names=await Promise.all((await pins.all()).map(e=>e.ariaSnapshot()));
 console.log("PINS_AUTHORED_COLLISION",JSON.stringify({width,observed,names}));
 assert.deepEqual(observed.map(x=>x.id),["pin-a","pin-b","pin-c"]);assert.deepEqual(observed.map(x=>x.text),["Review · pin-a","Review · pin-b","Review · pin-a · pin-c"]);assert.equal(new Set(names).size,3);
 items[1].name="Build";const response=p.waitForResponse(r=>r.url().includes("op=snapshot"));channel.app_revision++;await p.clock.fastForward(6500);await response;
 await pins.nth(0).getByText("Review",{exact:true}).waitFor();assert.equal(await target.textContent(),"Review · pin-a");
 assert.ok(await original.evaluate(async e=>e.isConnected&&e===document.activeElement&&(await import("/ui.js")).elementPlacement(e)?.full));
 assert.ok(!requests.some(r=>["call","vote","respond","tools"].includes(r.action)));assert.deepEqual(writes,[]);
});

for(const width of [320,1180])test("App pins distinct from directory launcher and its authored suffix at "+width,async t=>{
 const {p,app,channel,state,requests,writes}=await mount(t,{width,height:640});
 const directory=p.locator("#nav .apps-directory"),label=await directory.textContent(),launcher=await directory.elementHandle();
 const items=[{...app,id:"pin-a",name:label,pinned:true},{...app,id:"pin-b",name:label+" · pin-a",pinned:true}];
 state.hook=d=>d.action==="catalog"?{items,pins:items,next:null}:null;
 await directory.press("Enter");await p.locator(".ap-row").first().waitFor();await button(p,"Close Apps").click();
 const pin=p.locator('#nav .apps-pin[data-app="pin-a"]'),other=p.locator('#nav .apps-pin[data-app="pin-b"]');await other.waitFor();
 const original=await pin.elementHandle(),second=await other.elementHandle();await directory.focus();await nextAction(p);
 assert.ok(await pin.evaluate(async e=>e===document.activeElement&&e.matches(":focus-visible")&&(await import("/ui.js")).elementPlacement(e)?.full));
 const labels=()=>p.locator("#nav .apps-directory,#nav .apps-pin").evaluateAll(es=>es.map(e=>({id:e.dataset.app||null,text:e.textContent})));
 const collision=[{id:null,text:label},{id:"pin-a",text:label+" · pin-a"},{id:"pin-b",text:label+" · pin-a · pin-b"}];
 assert.deepEqual(await labels(),collision);
 const names=await Promise.all((await p.locator("#nav .apps-directory,#nav .apps-pin").all()).map(e=>e.ariaSnapshot()));assert.equal(new Set(names).size,3);
 const poll=async name=>{items[0].name=name;const response=p.waitForResponse(r=>r.url().includes("op=snapshot"));channel.app_revision++;await p.clock.fastForward(6500);await response;};
 const same=async()=>{assert.ok(await original.evaluate(async e=>e.isConnected&&e===document.activeElement&&(await import("/ui.js")).elementPlacement(e)?.full));assert.ok(await second.evaluate(e=>e.isConnected));assert.ok(await launcher.evaluate(e=>e.isConnected));};
 await poll("Fresh app");await pin.getByText("Fresh app",{exact:true}).waitFor();assert.deepEqual(await labels(),[{id:null,text:label},{id:"pin-a",text:"Fresh app"},{id:"pin-b",text:label+" · pin-a"}]);await same();
 await poll(label);await other.getByText(label+" · pin-a · pin-b",{exact:true}).waitFor();assert.deepEqual(await labels(),collision);await same();
 let count=requests.length;await pin.press("Enter");await p.locator(".apps-host[open] .ap-form").waitFor();
 assert.deepEqual(requests.slice(count).filter(r=>r.action==="tools").map(r=>[r.app,r.revision]),[["pin-a",app.revision]]);
 await button(p,"Close Apps").click();await same();count=requests.length;
 await directory.press("Enter");await p.locator(".apps-host[open] .ap-row").first().waitFor();
 assert.ok(!requests.slice(count).some(r=>r.action==="tools"));await button(p,"Close Apps").click();assert.ok(await launcher.evaluate(e=>e===document.activeElement));
 assert.ok(!requests.some(r=>["call","vote","respond","preferences"].includes(r.action)));assert.deepEqual(writes,[]);
});

for(const [width,height] of [[1180,180],[1180,300],[320,300]])for(const scale of [1,2,3])for(const dir of ["ltr","rtl"])test("Participant Apps · full directory launcher at "+[width,height,scale,dir].join(" "),async t=>{
 const {p,requests,writes}=await mount(t,{role:"participant",width,height});
 const find=p.locator("#participant-home .apps-directory");
 if(!await find.isVisible())await p.locator(".ph-main button.ph-mobile").press("Enter");
 await find.waitFor();
 await p.evaluate(({scale,dir})=>{document.documentElement.dir=dir;const root=document.querySelector("#participant-home"),nodes=[root,...root.querySelectorAll("*")],sizes=nodes.map(e=>parseFloat(getComputedStyle(e).fontSize));nodes.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));},{scale,dir});
 await find.scrollIntoViewIfNeeded();await find.focus();
 const result=await find.evaluate(async e=>{
   const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),r=e.getBoundingClientRect(),nav=e.parentElement,text=[...e.childNodes].find(n=>n.nodeType===Node.TEXT_NODE),range=document.createRange();range.selectNodeContents(text);
   const glyphs=[...range.getClientRects()].filter(v=>v.width>0&&v.height>0),clip=g?.clip;
   const inside=v=>v.left>=Math.max(r.left,clip.left)-.5&&v.right<=Math.min(r.right,clip.right)+.5&&v.top>=Math.max(r.top,clip.top)-.5&&v.bottom<=Math.min(r.bottom,clip.bottom)+.5&&e.contains(document.elementFromPoint(v.x+v.width/2,v.y+v.height/2));
   return {focused:e===document.activeElement,full:g?.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),glyphs:glyphs.length,visible:glyphs.filter(inside).length,rect:r.toJSON(),clip,nav:{client:nav.clientHeight,scroll:nav.scrollHeight,width:nav.clientWidth,wide:nav.scrollWidth,max:getComputedStyle(nav).maxHeight}};
 });
 console.log("PARTICIPANT_FIND_NAV",JSON.stringify({width,height,scale,dir,result}));
 assert.ok(result.focused&&result.full&&result.hit&&result.glyphs>0&&result.visible===result.glyphs,JSON.stringify(result));
 assert.equal(await find.getAttribute("title"),"Find people, shared knowledge, services and apps");
 assert.ok(requests.every(r=>r.action==="catalog"));assert.deepEqual(writes,[]);
});
for(const [role,height] of [["owner",180],["participant",240],["owner",640]])test("Agent3 compact exact app context · "+role+" "+height,async t=>{
 const {p,app,state,requests,writes}=await mount(t,{role,width:320,height});
 const ids=["release-tracker-north-america-east-sandbox","release-tracker-north-america-east-production"];
 const items=ids.map(id=>({...app,id,name:"Release calendar",provider:"Dev Forge",permissions:{...app.permissions,invoke:false}}));
 state.hook=d=>d.action==="catalog"?{items:d.query&&ids.includes(d.query)?items.filter(a=>a.id===d.query):items,pins:[],next:null}:null;
 const find=button(p,"Find & apps");if(role==="participant"&&!await find.isVisible())await p.locator(".ph-main button.ph-mobile").press("Enter");
 await find.press("Enter"); const panel=p.locator(".apps-host"),rows=panel.locator(".ap-row");await rows.nth(1).waitFor();
 await rows.nth(1).press("Enter");const identity=panel.locator(".ap-content>.ap-identity"),text=identity.locator(".ap-hint");await identity.waitFor({state:"attached"});
 assert.match(await text.innerText(),new RegExp(ids[1]));
 const initial=await identity.evaluate(el=>({display:getComputedStyle(el).display,content:el.innerText,width:el.scrollWidth,client:el.clientWidth}));
 assert.notEqual(initial.display,"none",JSON.stringify(initial));
 assert.ok(initial.width<=initial.client+1,JSON.stringify(initial));
 const reachable=await text.evaluate(el=>{
   const port=el.closest(".ap-scroll"),walker=document.createTreeWalker(el,NodeFilter.SHOW_TEXT);let n,total=0,reached=0;
   while(n=walker.nextNode())for(let i=0;i<n.length;i++){if(!/\S/.test(n.data[i]))continue;total++;const range=new Range();range.setStart(n,i);range.setEnd(n,i+1);let r=range.getBoundingClientRect(),b=port.getBoundingClientRect();port.scrollTop+=r.y+r.height/2-(b.y+port.clientTop+port.clientHeight/2);r=range.getBoundingClientRect();b=port.getBoundingClientRect();const x=r.x+r.width/2,y=r.y+r.height/2;const left=b.left+port.clientLeft,top=b.top+port.clientTop;if(r.width>0&&r.height>0&&r.left>=left-1&&r.right<=left+port.clientWidth+1&&r.top>=top-1&&r.bottom<=top+port.clientHeight+1&&x>=0&&x<innerWidth&&y>=0&&y<innerHeight&&el.contains(document.elementFromPoint(x,y)))reached++;}
   return{total,reached};
 });
 assert.ok(reachable.total>0&&reachable.reached===reachable.total,JSON.stringify(reachable));
 await panel.locator(".ap-settings summary").press("Enter");await panel.locator(".ap-settings[open]").waitFor();
 assert.ok(await identity.isVisible());assert.match(await text.innerText(),new RegExp(ids[1]));
 await button(panel,"Disable app").scrollIntoViewIfNeeded();assert.ok(await button(panel,"Disable app").isVisible());
 assert.ok(await fits(p)); assert.deepEqual(writes,[]);assert.ok(requests.every(d=>["catalog","shared"].includes(d.action)),JSON.stringify(requests));
});

for(const [width,mode] of [[320,"thread"],[390,"thread"],[320,"person"],[390,"person"],[1320,"thread"],[1320,"person"]])
test("Participant global Find closes to the visible current pane after rotation · "+width+" "+mode,async t=>{
 const {p,requests,writes}=await mount(t,{role:"participant",width:1320,height:760});p.setDefaultTimeout(10000);
 const main=p.locator(".ph-main"),side=p.locator(".ph-side"),draft=main.locator("textarea"),find=p.locator(".ph-sidebar .apps-directory");
 const text="Preserve this separate channel draft.";
 await draft.fill(text);await draft.evaluate(e=>e.setSelectionRange(2,12,"backward"));
 if(mode==="thread"){
  await startParticipantThread(p,38,true);
  await side.locator("textarea").waitFor();await side.locator("textarea").fill("Preserve thread reply.");
 }else{
  await main.locator('[data-message="38"] .ph-author').press("Enter");await side.locator(".ph-heading h2").waitFor();
 }
 await find.focus();await find.scrollIntoViewIfNeeded();
 const geometry=el=>el.evaluate(async e=>{const {elementPlacement}=await import("/ui.js"),g=elementPlacement(e),r=g?.rect;return {same:e===document.activeElement,full:!!g?.full,hit:!!r&&e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),visible:!!e.getClientRects().length};});
 const before=await geometry(find);assert.ok(before.same&&before.full&&before.hit,JSON.stringify(before));
 const exact=await find.elementHandle();
 await find.press("Enter");const panel=p.locator(".apps-host[open]"),close=button(panel,"Close Apps");
 await panel.locator(".ap-row").first().waitFor();assert.ok(await panel.evaluate(e=>e.matches(":modal")));
 if(width!==1320){await resizeViewport(p,width,640);await p.clock.runFor(160);assert.ok(await find.isHidden()&&await main.isHidden());}
 await close.press("Enter");await panel.waitFor({state:"hidden"});
 const target=width===1320?find:mode==="thread"?side.locator(".apps-add"):side.locator(".ph-heading h2");
 const after=await geometry(target);console.log("PARTICIPANT_FIND_CLOSE_ROTATED",JSON.stringify({width,mode,before,after,actual:await p.evaluate(()=>({id:document.activeElement.id,tag:document.activeElement.tagName,cls:document.activeElement.className}))}));
 assert.ok(after.same&&after.full&&after.hit,JSON.stringify(after));assert.ok(await exact.evaluate(e=>e.isConnected));
 assert.deepEqual(await draft.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd,e.selectionDirection]),[text,2,12,"backward"]);
 if(mode==="thread")assert.equal(await side.locator("textarea").inputValue(),"Preserve thread reply.");
 assert.ok(requests.every(r=>r.action==="catalog"));assert.deepEqual(writes,[]);
});

test("Participant docked Apps close respects a newer draft focus",async t=>{
 const {p,requests,writes}=await mount(t,{role:"participant",width:1320,height:760});p.setDefaultTimeout(10000);
 const main=p.locator(".ph-main"),draft=main.locator("textarea"),panel=p.locator(".apps-host[open]");
 await main.locator(".ap-open").press("Enter");await button(panel,"Close Apps").waitFor();
 assert.ok(await panel.evaluate(e=>!e.matches(":modal")));
 await draft.fill("Newer unsent reader draft.");await draft.evaluate(e=>e.setSelectionRange(1,8,"backward"));
 assert.ok(await draft.evaluate(e=>e===document.activeElement));await p.keyboard.press("Escape");
 await panel.waitFor({state:"hidden"});
 assert.ok(await draft.evaluate(e=>e===document.activeElement));
 assert.deepEqual(await draft.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd,e.selectionDirection]),["Newer unsent reader draft.",1,8,"backward"]);
 assert.ok(requests.every(r=>["catalog","shared"].includes(r.action)));assert.deepEqual(writes,[]);
});

for(const [width,height,scale,dir,mode,from] of [
 [320,180,3,"ltr","run"],[320,180,3,"rtl","run"],[568,153,3,"ltr","run"],[568,153,3,"rtl","run"],
 [320,180,2,"ltr","run"],[568,153,1,"rtl","run"],[320,180,3,"ltr","newer"],[568,153,2,"rtl","newer"],
 [320,180,3,"ltr","parked"],[320,180,3,"ltr","parked",1180],[1180,180,3,"ltr","parked",320],
])
test("App form · focused footer on shortening "+[width,height,scale,dir,mode].join(" ")+(from?" from "+from:""),async t=>{
 const {p,dm,requests,writes}=await mount(t,{role:"owner",width:from||width,height:760});
 const panel=p.locator(".apps-host");
 const draft=p.locator("#draft");
 if(from){
   // Cross the dock boundary first, then shorten the already moved panel.
   await dm();await draft.fill("Local draft");
   await p.locator("#send .apps-add").press("Enter");await p.locator(".apps-result").first().press("Enter");
 }else{
   await button(p,"Find & apps").press("Enter");
   await panel.locator(".ap-row").first().press("Enter");
 }
 const run=button(panel,"Run privately");await run.waitFor();
 const build=panel.locator(".ap-form input").first();await build.fill("908");
 await p.evaluate(({scale,dir})=>{
   document.documentElement.dir=dir;
   const els=[...document.querySelectorAll(".ap-panel,.ap-panel *")],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));
   els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
 },{scale,dir});
 const target=mode==="newer"?build:run;
 if(mode!=="newer"){
   await build.focus();
   for(let i=0;i<18&&!await target.evaluate(e=>e===document.activeElement);i++)await nextAction(p);
 }else await target.focus();
 assert.ok(await target.evaluate(e=>e===document.activeElement));
 const sample=async()=>target.evaluate(async e=>{
   const {elementPlacement}=await import("/ui.js");
   await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
   const p=elementPlacement(e),r=p.rect,bar=document.querySelector(".ap-bar"),pane=document.querySelector(".ap-scroll"),box=bar.getBoundingClientRect();
   const glyphs=[];
   const n=e.firstChild;
   if(n?.nodeType===3)for(const m of n.textContent.matchAll(/\S/gu)){
     const range=new Range();range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);
     const g=range.getBoundingClientRect();glyphs.push({full:g.width>0&&g.height>0&&g.top>=p.clip.top-.5&&g.bottom<=p.clip.bottom+.5&&g.left>=p.clip.left-.5&&g.right<=p.clip.right+.5,
       hit:e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)),top:g.top,bottom:g.bottom});
   }
   return {focus:e===document.activeElement,full:p.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),flow:bar.parentElement===pane,
     rect:r.toJSON(),bar:box.toJSON(),barScroll:bar.scrollTop,paneHeight:pane.clientHeight,paneScroll:pane.scrollTop,count:glyphs.length,glyphs:glyphs.filter(g=>g.full&&g.hit).length,details:glyphs,clip:p.clip,scrollHeight:e.scrollHeight,clientHeight:e.clientHeight};
 });
 const pane=panel.locator(".ap-scroll");
 if(mode==="parked"){
   const {wheelReader}=require("./support/draft_reader.cjs");
   assert.ok((await sample()).paneScroll>0);
   await wheelReader(p,pane,-10000);
 }
 const before=await sample(),count=requests.length;
 if(mode==="parked")assert.equal(before.paneScroll,0);
 assert.ok(before.focus&&before.full&&before.hit&&!before.flow,JSON.stringify(before));
 if(from){
   await resizeViewport(p,width,760);await p.clock.runFor(240);
   const moved=await sample();
   assert.ok(moved.focus);assert.equal(moved.paneScroll,0);
 }
 await resizeViewport(p,width,height);await p.clock.runFor(200);
 const after=await sample();
 if(from)assert.equal(await draft.inputValue(),"Local draft");
 console.log("APP_FORM_FOCUSED_FOOTER",JSON.stringify({width,height,scale,dir,mode,before,after}));
 assert.ok(after.focus,JSON.stringify(after));
 if(mode==="parked")assert.equal(after.paneScroll,before.paneScroll);
 else if(mode==="run"){
   assert.ok(after.count>0,JSON.stringify(after));
   if(after.glyphs!==after.count){
     // At extreme text size the button itself is taller than the pane.
     // It must be a normal reader item with the first line exposed; native
     // wheel scrolling to each remaining line must leave exact focus and
     // show every glyph, not just the button's compressed hit rectangle.
     assert.ok(after.flow&&after.glyphs>0,JSON.stringify(after));
     const {wheelReader}=require("./support/draft_reader.cjs");
     let measured=after,seen=measured.details.map(g=>g.full&&g.hit);
     for(let i=0;i<seen.length;i++)if(!seen[i]){
       const g=measured.details[i],delta=Math.round((g.top+g.bottom-measured.clip.top-measured.clip.bottom)/2);
       if(delta)await wheelReader(p,pane,delta);
       measured=await sample();assert.ok(measured.focus);
       seen=seen.map((prior,j)=>prior||measured.details[j].full&&measured.details[j].hit);
     }
     assert.ok(seen.every(Boolean),JSON.stringify({seen,measured}));
   }else assert.ok(after.hit,JSON.stringify(after));
 }else assert.ok(after.full&&after.hit,JSON.stringify(after));
 assert.equal(await build.inputValue(),"908");assert.equal(requests.length,count);
 assert.ok(requests.every(d=>["catalog","tools","describe"].includes(d.action)));assert.deepEqual(writes,[]);
});

for(const width of [320,568])for(const press of ["space","pointer","activate"])test("App form · held action during shortening "+width+" "+press,async t=>{
 const {p,requests,writes}=await mount(t,{role:"owner",width,height:760});
 const panel=p.locator(".apps-host");
 await button(p,"Find & apps").press("Enter");await panel.locator(".ap-row").first().press("Enter");
 const run=button(panel,"Run privately"),build=panel.locator(".ap-form input").first();await run.waitFor();await build.fill("908");
 await p.evaluate(()=>{
   const els=[...document.querySelectorAll(".ap-panel,.ap-panel *")],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));
   els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*3+"px","important"));
 });
 await build.focus();for(let i=0;i<18&&!await run.evaluate(e=>e===document.activeElement);i++)await nextAction(p);
 assert.ok(await run.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 const exact=await run.elementHandle(),count=requests.length;
 const events=()=>exact.evaluate(e=>window.footerPressEvents);
 await exact.evaluate(e=>{
   window.footerPressEvents=[];
   for(const type of ["keydown","keyup","pointerdown","pointerup","click"])e.addEventListener(type,event=>window.footerPressEvents.push([type,event.isTrusted,event.key||event.pointerType||"",event.detail]));
 });
 // Count native activation on the original control, without running the App.
 if(press==="activate")await exact.evaluate(el=>el.addEventListener("click",event=>{
   window.footerPressEvents.push(["click",event.isTrusted]);
   event.preventDefault();event.stopImmediatePropagation();
 },true));
 if(press!=="pointer")await p.keyboard.down(" ");
 else{
   const b=await exact.boundingBox();await p.mouse.move(b.x+b.width/2,b.y+b.height/2);await p.mouse.down();
 }
 const started=await events();assert.ok(started.some(e=>e[0]===(press==="pointer"?"pointerdown":"keydown")&&e[1]));
 await resizeViewport(p,width,width===320?180:153);await p.clock.runFor(200);
 const during=await exact.evaluate(e=>({connected:e.isConnected,focus:e===document.activeElement,active:e.matches(":active"),flow:e.closest(".ap-bar").parentElement.matches(".ap-scroll"),focusVisible:e.matches(":focus-visible")}));
 assert.ok(during.connected&&during.focus,JSON.stringify(during));
 if(press==="activate"){
   assert.ok(!(await events()).some(e=>e[0]==="click"));
   await p.keyboard.up(" ");await p.clock.runFor(220);
 }else if(press==="space"){
   // Deliberately move keyboard focus before releasing the held action.
   await build.focus();await p.keyboard.up(" ");assert.ok(await build.evaluate(e=>e===document.activeElement));
 }else{
   // Release outside the originally pressed action; do not click anything.
   const head=await panel.locator(".ap-top h2").boundingBox();
   await p.mouse.move(head.x+head.width/2,head.y+head.height/2);await p.mouse.up();
 }
 const final=await events();console.log("APP_FORM_HELD_FOOTER",JSON.stringify({width,press,started,during,final,requests:requests.slice(count)}));
 assert.deepEqual(final.filter(e=>e[0]==="click"),press==="activate"?[["click",true]]:[],JSON.stringify(final));
 assert.equal(requests.length,count);assert.equal(await build.inputValue(),"908");assert.ok(requests.every(d=>["catalog","tools","describe"].includes(d.action)));assert.deepEqual(writes,[]);
});

// A native horizontal reader move still owns the viewport even when the
// focused shortcut remains fully visible. Its retirement is not navigation.
for(const [width,dir,mode] of [
  ...[320,1320].flatMap(width=>["ltr","rtl"].map(dir=>[width,dir,"wheel"])),
  [320,"ltr","stationary"],[1320,"rtl","refocus"],[320,"rtl","newer"],[1320,"ltr","newer"]
])test("App pins · visible moved retirement "+width+" "+dir+" "+mode,async t=>{
 const {p,app,channel,state,requests,writes}=await mount(t,{width,height:640});
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 let items=Array.from({length:14},(_,i)=>({...app,id:"pin-"+i,name:"Build status "+i,pinned:true}));
 state.hook=d=>d.action==="catalog"?{items,pins:items,next:null}:null;
 const directory=button(p,"Find & apps");
 await directory.click();await p.locator(".ap-row").first().waitFor();await button(p,"Close Apps").click();
 const mast=p.locator("#nav"),pin=mast.locator('.apps-pin[data-app="pin-6"]'),previous=mast.locator('.apps-pin[data-app="pin-5"]'),outside=p.locator("#logout");
 await previous.focus();await nextAction(p);
 const measure=locator=>locator.evaluate(async el=>{const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect(),port=document.querySelector("#nav");
   return {focus:el===document.activeElement,keyboard:el.matches(":focus-visible"),full:elementPlacement(el)?.full,
   hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),scroll:port.scrollLeft,limit:port.scrollWidth-port.clientWidth};});
 const start=await measure(pin);assert.ok(start.focus&&start.keyboard&&start.full&&start.hit&&Math.abs(start.scroll)>20,JSON.stringify(start));
 if(mode!=="stationary"){
   const delta=dir==="rtl"?-20:20,target=start.scroll+delta,bounds=await mast.boundingBox();
   await p.evaluate(()=>{window.pinRetireWheel=[];window.pinRetireEnd=[];
     const port=document.querySelector("#nav");
     port.addEventListener("wheel",e=>pinRetireWheel.push([e.isTrusted,e.deltaX]),{once:true});
     port.addEventListener("scrollend",e=>pinRetireEnd.push([e.isTrusted,port.scrollLeft]),{once:true});
   });
   await p.mouse.move(bounds.x+bounds.width/2,bounds.y+bounds.height/2);await p.mouse.wheel(delta,0);
   await p.waitForFunction(target=>Math.abs(document.querySelector("#nav").scrollLeft-target)<=1&&pinRetireEnd.some(([trust,at])=>trust&&Math.abs(at-target)<=1),target);
   assert.deepEqual(await p.evaluate(()=>pinRetireWheel),[[true,delta]]);
   const moved=await measure(pin);assert.ok(moved.focus&&moved.keyboard&&moved.full&&moved.hit,JSON.stringify(moved));assert.equal(moved.scroll,target);
   if(mode==="refocus"){
     await p.keyboard.press("Shift+Tab");assert.ok(await previous.evaluate(el=>el===document.activeElement));
     await nextAction(p);
   }
 }
 const chosen=await measure(pin);assert.ok(chosen.focus&&chosen.keyboard&&chosen.full&&chosen.hit&&chosen.limit-Math.abs(chosen.scroll)>200,JSON.stringify(chosen));
 if(mode==="newer"){await outside.focus();assert.ok(await outside.evaluate(el=>el===document.activeElement));}
 const count=requests.length,response=p.waitForResponse(r=>r.url().includes("op=snapshot"));
 items=items.filter(x=>x.id!=="pin-6");channel.app_revision++;await p.clock.fastForward(6500);await response;
 await pin.waitFor({state:"detached"});
 const after=await measure(mode==="newer"?outside:directory);
 console.log("APP_PIN_VISIBLE_RETIREMENT",JSON.stringify({width,dir,mode,start,chosen,after}));
 assert.ok(after.focus,JSON.stringify(after));
 if(mode==="wheel")assert.equal(after.scroll,chosen.scroll);
 else if(mode==="stationary"||mode==="refocus")assert.ok(after.full&&after.hit,JSON.stringify(after));
 assert.ok(requests.slice(count).some(r=>r.action==="catalog"));assert.ok(requests.every(r=>r.action==="catalog"));assert.deepEqual(writes,[]);
});

// An accepted delayed catalog response may retire the owner header's
// Manage launcher. Keep only its exact current keyboard focus on a neutral
// header; the pending search's original focus does not override a newer one.
for(const width of [320,1180])for(const mode of ["removed","same","newer"])
test("Apps Manage header · delayed catalog focus retirement "+width+" "+mode,async t=>{
 const {p,app,state,requests,writes}=await mount(t,{width,height:640});
 const entered=Promise.withResolvers(),held=Promise.withResolvers();t.after(()=>held.resolve({items:[],pins:[],next:null,manage:false}));
 let gate=false;
 state.hook=data=>{
   if(data.action!=="catalog")return null;
   if(gate&&data.query==="Build"){gate=false;entered.resolve(data);return held.promise;}
   return {items:[app],pins:[],next:null,manage:true,discover:false};
 };
 await button(p,"Find & apps").click();
 const host=p.locator(".apps-host[open]"),manage=host.getByRole("button",{name:"Manage",exact:true}),
   search=host.getByRole("searchbox"),heading=host.locator(".ap-heading");
 await manage.waitFor();await host.locator(".ap-row").first().waitFor();
 const original=await manage.elementHandle(),title=await heading.elementHandle();
 gate=true;const count=requests.length;await search.fill("Build");await p.clock.fastForward(220);
 const query=await entered.promise;assert.equal(query.query,"Build");
 assert.ok(await search.evaluate(el=>el===document.activeElement));
 // Use actual reverse Tab navigation while the accepted response is held.
 for(let i=0;i<10&&!await manage.evaluate(el=>el===document.activeElement);i++)await p.keyboard.press("Shift+Tab");
 const measure=locator=>locator.evaluate(async el=>{const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect(),pane=el.closest(".apps-host").querySelector(".ap-scroll");return {
   focus:el===document.activeElement,keyboard:el.matches(":focus-visible"),full:elementPlacement(el)?.full,
   hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),scroll:pane.scrollTop};});
 const before=await measure(manage);assert.ok(before.focus&&before.keyboard&&before.full&&before.hit,JSON.stringify(before));
 if(mode==="newer"){
   for(let i=0;i<10&&!await search.evaluate(el=>el===document.activeElement);i++)await p.keyboard.press("Tab");
   assert.ok((await measure(search)).focus);
   await search.evaluate(el=>el.setSelectionRange(1,4,"backward"));
 }
 held.resolve({items:[{...app,name:"Build status updated"}],pins:[],next:null,manage:mode==="same",discover:false});
 await host.getByText("Build status updated",{exact:true}).waitFor();
 if(mode!=="same")await manage.waitFor({state:"detached"});
 const target=mode==="same"?manage:mode==="newer"?search:heading;
 const after=await measure(target);
 console.log("APPS_MANAGE_DELAYED_RETIRE",JSON.stringify({width,mode,before,after,active:await p.evaluate(()=>document.activeElement.className||document.activeElement.tagName)}));
 assert.ok(after.focus&&after.full&&after.hit,JSON.stringify(after));
 assert.ok(await title.evaluate(el=>el.isConnected));
 assert.equal(await original.evaluate(el=>el.isConnected),mode==="same");
 assert.equal(await search.inputValue(),"Build");
 if(mode==="newer")assert.deepEqual(await search.evaluate(el=>[el.selectionStart,el.selectionEnd,el.selectionDirection]),[1,4,"backward"]);
 assert.equal(requests.slice(count).filter(r=>r.action==="catalog"&&r.query==="Build").length,1);
 assert.ok(requests.every(r=>r.action==="catalog"));assert.deepEqual(writes,[]);
});

// A catalog-only directory still accepts the same Unicode code-point
// boundary as discovery. Do not truncate two otherwise different searches.
for(const width of [320,1180])test("Apps catalog-only · exact native Unicode search "+width,async t=>{
 const {p,app,state,requests,writes}=await mount(t,{width,height:640});
 const prefix=String.fromCodePoint(0x20000).repeat(80),north=prefix+"X",south=prefix+"Y";
 const rows=[{...app,id:"north",name:"North build",description:north},{...app,id:"south",name:"South build",description:south}];
 state.hook=data=>{
  if(data.action!=="catalog")return null;
  return {items:rows.filter(row=>!data.query||row.description.includes(data.query)),pins:[],next:null,discover:false};
 };
 await button(p,"Find & apps").click();
 const host=p.locator(".apps-host[open]"),search=host.getByRole("searchbox"),results=host.locator(".ap-row");
 await results.nth(1).waitFor();assert.equal(await search.getAttribute("placeholder"),"Search apps");
 await search.evaluate(el=>{window.catalogUnicodeInput=[];el.addEventListener("input",e=>catalogUnicodeInput.push({trusted:e.isTrusted,type:e.inputType}));});
 for(const [raw,label] of [[north,"North build"],[south,"South build"]]){
  await search.fill("");await search.focus();const n=requests.length;
  await p.keyboard.insertText(raw);const actual=await search.inputValue();
  await p.clock.fastForward(260);await p.waitForFunction(n=>document.querySelectorAll('.apps-host .ap-row').length>0,n);
  const query=requests.slice(n).filter(r=>r.action==="catalog"),names=await results.locator("strong").allTextContents();
  console.log("CATALOG_NATIVE_UNICODE",JSON.stringify({width,rawPoints:[...raw].length,rawUnits:raw.length,actualPoints:[...actual].length,actualUnits:actual.length,query:query.map(r=>r.query),names}));
  assert.equal(await p.evaluate(()=>catalogUnicodeInput.at(-1).trusted),true);
  assert.equal(actual,raw);assert.deepEqual(query.map(r=>r.query),[raw]);assert.deepEqual(names,[label]);
  await p.keyboard.press("ArrowDown");assert.ok(await results.first().evaluate(el=>el===document.activeElement||el.contains(document.activeElement)));
 }
 // The actual existing code-point guard must announce the rejected value
 // and leave it editable, not quietly issue a truncated search.
 const boundary=String.fromCodePoint(0x20000).repeat(160),over=boundary+"Z";
 await search.fill("");await search.focus();const n=requests.length;
 await p.keyboard.insertText(over);assert.equal(await search.inputValue(),over);
 await p.clock.fastForward(260);
 const error=host.getByText("Use up to 160 characters.",{exact:true});await error.waitFor();
 assert.equal(await error.getAttribute("role"),"status");assert.ok(await error.evaluate(async el=>{const {elementPlacement}=await import("/ui.js"),r=el.getBoundingClientRect();return elementPlacement(el)?.full&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}));
 assert.equal(await results.count(),0);assert.equal(requests.length,n);assert.ok(await search.evaluate(el=>el===document.activeElement));
 await p.keyboard.press("ArrowDown");assert.ok(await search.evaluate(el=>el===document.activeElement));
 await search.press("End");await search.press("Backspace");assert.equal(await search.inputValue(),boundary);
 await p.clock.fastForward(260);await host.getByText("No matches. Try a different search.",{exact:true}).waitFor();
 assert.deepEqual(requests.slice(n).map(r=>[r.action,r.query]),[["catalog",boundary]]);assert.equal(await error.count(),0);
 assert.ok(requests.every(r=>r.action==="catalog"));assert.deepEqual(writes,[]);
});

for(const [width,height] of [[320,240],[320,260],[568,180],[568,240]])for(const dir of ["ltr","rtl"])test("Pass56 App form · font-only focused footer "+[width,height,dir].join(" "),async t=>{
 const {wheelReader}=require("./support/draft_reader.cjs");
 // This is a native font/layout event, not a time-travel scenario.
 const {p,requests,writes}=await mount(t,{role:"owner",width,height,useClock:false});
 const panel=p.locator(".apps-host"),pane=panel.locator(".ap-scroll"),bar=panel.locator(".ap-bar");
 await button(p,"Find & apps").press("Enter");await panel.locator(".ap-row").first().press("Enter");
 const run=button(panel,"Run privately"),build=panel.locator(".ap-form input").first();await run.waitFor();await build.fill("908");
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 await build.focus();for(let i=0;i<18&&!await run.evaluate(e=>e===document.activeElement);i++)await nextAction(p);
 const exact=await run.elementHandle(),count=requests.length;
 const sample=()=>run.evaluate(async e=>{
   const {elementPlacement}=await import("/ui.js");await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
   const p=elementPlacement(e),r=p.rect,bar=document.querySelector(".ap-bar"),pane=document.querySelector(".ap-scroll"),frame=document.querySelector(".ap-panel"),main=pane.querySelector(".ap-content"),top=frame.querySelector(".ap-top"),tabs=frame.querySelector(".ap-tabs"),box=main.querySelector(".ap-settings");
   const room=frame.clientHeight-top.offsetHeight-tabs.offsetHeight-bar.offsetHeight,controls=main.querySelectorAll(".ap-settings summary,[role=status]>.ap-setting-copy,.ap-form :is(input,select,textarea,button)");
   const glyphs=[],n=e.firstChild;
   for(const m of n.textContent.matchAll(/\S/gu)){const q=new Range();q.setStart(n,m.index);q.setEnd(n,m.index+m[0].length);const g=q.getBoundingClientRect();
    glyphs.push({index:m.index,full:g.width>0&&g.height>0&&g.top>=p.clip.top-.5&&g.bottom<=p.clip.bottom+.5&&g.left>=p.clip.left-.5&&g.right<=p.clip.right+.5,hit:e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)),top:g.top,bottom:g.bottom});
   }
   return {focus:e===document.activeElement,keyboard:e.matches(":focus-visible"),full:p.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),flow:bar.parentElement===pane,
     desiredBody:box?.open||Array.from(controls).some(el=>Math.ceil(el.getBoundingClientRect().height)>=room),dimensions:[innerWidth,innerHeight,frame.clientWidth,frame.clientHeight],
     rect:r.toJSON(),barHeight:bar.clientHeight,barScroll:bar.scrollTop,barMax:bar.scrollHeight-bar.clientHeight,paneHeight:pane.clientHeight,paneScroll:pane.scrollTop,paneMax:pane.scrollHeight-pane.clientHeight,count:glyphs.length,glyphs:glyphs.filter(g=>g.full&&g.hit).length,details:glyphs,clip:p.clip,scrollHeight:e.scrollHeight,clientHeight:e.clientHeight};
 });
 const before=await sample();
 console.log("FONT_FOOTER_BEFORE",JSON.stringify({width,height,dir,before}));
 assert.ok(before.focus&&before.keyboard&&before.full&&before.hit&&!before.flow&&before.glyphs===before.count&&before.count>0,JSON.stringify(before));
 // Observe actual changed browser layout on the real native page clock.
 await p.evaluate(()=>{const frame=document.querySelector(".ap-panel"),bar=frame.querySelector(".ap-bar"),top=frame.querySelector(".ap-top"),main=frame.querySelector(".ap-content");
  const size=()=>[top.offsetHeight,bar.clientHeight,bar.scrollHeight,main.offsetHeight].join("/"),prior=size();
  window.fontFooterNativeResize=false;
  const observed=new ResizeObserver(()=>{if(size()!==prior){window.fontFooterNativeResize=true;observed.disconnect();}});
  for(const el of [top,main,bar])observed.observe(el);
  const els=[frame,...frame.querySelectorAll("*")],sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*3+"px","important"));
 });
 await p.waitForFunction(()=>window.fontFooterNativeResize===true,null,{timeout:1000});
 const initial=await sample();
 console.log("FONT_FOOTER_INITIAL",JSON.stringify({width,height,dir,initial}));
 assert.ok(initial.focus&&initial.keyboard&&await exact.evaluate(e=>e===document.activeElement));
 // The native observer confirms the reflow. Wait only for the expected
 // move of this exact keyboard action, within the original deadline.
 if(initial.desiredBody&&!initial.flow&&initial.glyphs<initial.count)
  await p.waitForFunction(e=>e.isConnected&&e===document.activeElement&&
   e.closest(".ap-bar")?.parentElement.matches(".ap-scroll"),exact,{timeout:1000});
 const after=await sample();
 console.log("FONT_FOOTER_AFTER",JSON.stringify({width,height,dir,before,after}));
 assert.deepEqual(after.dimensions,before.dimensions);
 assert.ok(after.focus&&after.keyboard&&await exact.evaluate(e=>e===document.activeElement));
 let seen=new Set(after.details.filter(g=>g.full&&g.hit).map(g=>g.index)),current=after;
 const reader=after.flow?pane:bar;
 // A pinned bar starts at its earliest possible scroll position. Sweep its
 // full native range: later text may appear, but clipped leading text must
 // not disappear for every position in a reachable control.
 if(!after.flow&&seen.size<after.count){
  assert.equal(after.barScroll,0);
  for(let i=0;i<12&&current.barScroll<current.barMax-.5;i++){
   const old=current.barScroll;await wheelReader(p,bar,Math.min(18,current.barMax-old));
   current=await sample();assert.ok(current.focus&&current.barScroll>old,JSON.stringify({old,current}));
   current.details.filter(g=>g.full&&g.hit).forEach(g=>seen.add(g.index));
  }
  assert.ok(current.barMax-current.barScroll<=1,JSON.stringify(current));
 }
 for(let i=0;after.flow&&i<after.details.length&&seen.size<after.count;i++){
  const g=current.details.find(g=>!seen.has(g.index));if(!g)break;
  const delta=Math.round((g.top+g.bottom-current.clip.top-current.clip.bottom)/2);
  if(!delta)break;
  const limit=current.flow?current.paneMax:current.barMax,pos=current.flow?current.paneScroll:current.barScroll;
  if(delta<=0&&pos<=0||delta>=0&&pos>=limit)break;
  await wheelReader(p,reader,delta);
  current=await sample();assert.ok(current.focus);current.details.filter(g=>g.full&&g.hit).forEach(g=>seen.add(g.index));
 }
 console.log("FONT_FOOTER_REACH",JSON.stringify({width,height,dir,after,current,seen:[...seen]}));
 // The existing input remains reachable via native reverse sequential focus.
 for(let i=0;i<18&&!await build.evaluate(e=>e===document.activeElement);i++)await nextAction(p,true);
 const frames=await build.evaluate(async e=>{
  const {elementPlacement}=await import("/ui.js");
  const read=()=>{const p=elementPlacement(e),r=p.rect;return {focus:e===document.activeElement,full:p.full,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),value:e.value};};
  const samples=[read()];
  // Check the same control through the browser's native focus scroll and
  // the reader's scheduled frame. Never force focus or scroll from the test.
  for(let n=0;n<2;n++){await new Promise(requestAnimationFrame);samples.push(read());}
  return samples;
 });
 console.log("FONT_FOOTER_NATIVE_RETURN",JSON.stringify({width,height,dir,frames}));
 assert.ok(frames.every(s=>s.focus&&s.value==="908"),JSON.stringify(frames));
 const input=frames.at(-1);
 console.log("FONT_FOOTER_BACK",JSON.stringify({width,height,dir,input}));
 assert.ok(input.focus&&input.full&&input.hit&&input.value==="908",JSON.stringify(input));
 assert.equal(requests.length,count);assert.deepEqual(writes,[]);
 assert.equal(seen.size,after.count,JSON.stringify({after,current,seen:[...seen]}));
});

for(const [role,width] of [["owner",320],["participant",1180]])
test("Apps chooser preserves exact FEFF and Python whitespace query · "+role,async t=>{
 const {p,dm,writes,requests,app,state}=await mount(t,{role,width,height:640});
 const owner=role==="owner";if(owner)await dm();
 const draft=p.locator(owner?"#draft":".ph-main textarea"),menu=p.locator(".apps-chooser");
 await draft.fill("Keep this fictional draft.");await p.locator((owner?"#send":".ph-main")+" .apps-add").click();
 await menu.locator(".apps-result").first().waitFor();
 const search=menu.getByRole("searchbox"),rows=menu.locator(".apps-result"),queries=[];
 const ordinary={...app,id:"ordinary",name:"Review"},marked={...app,id:"marked",name:"\ufeffReview"};
 const ranked=query=>query==="\ufeff"?[marked]:query==="\ufeffReview"?[marked,ordinary]:[ordinary,marked];
 state.hook=d=>{if(d.action!=="catalog")return;queries.push(d.query);return {items:ranked(d.query),pins:[],next:null};};
 for(const [raw,query] of [["\ufeffReview","\ufeffReview"],["Review","Review"],["\u0085Review\u0085","Review"],["\ufeff","\ufeff"],["\u0085",""]]){
  await search.focus();await search.selectText();await p.keyboard.insertText(raw);await p.clock.fastForward(160);
  await rows.first().waitFor();assert.equal(await search.inputValue(),raw);assert.ok(await search.evaluate(e=>e===document.activeElement));
  assert.deepEqual(await rows.locator("strong").allTextContents(),ranked(query).map(a=>a.name));
  assert.deepEqual(await rows.evaluateAll(els=>els.map(e=>e.dataset.app)),ranked(query).map(a=>a.id));
 }
 assert.deepEqual(queries,["\ufeffReview","Review","Review","\ufeff",""]);
 assert.equal(await draft.inputValue(),"Keep this fictional draft.");assert.deepEqual(writes,[]);
 assert.ok(!requests.some(r=>["call","share","vote","tools"].includes(r.action)));
});

for(const width of [320,1180])for(const mode of ["FEFF exact","FEFF alone","NEL edges","NEL alone","raw over limit","plain"])
test("Apps chooser exact Python edge normalization "+width+" "+mode,async t=>{
 const {p,dm,writes,requests,app,state}=await mount(t,{width,height:640});await dm();
 const draft=p.locator("#draft"),menu=p.locator(".apps-chooser");await draft.fill("Keep this draft.");
 await p.locator("#send .apps-add").click();await menu.locator(".apps-result").first().waitFor();
 const search=menu.getByRole("searchbox"),rows=menu.locator(".apps-result");
 const raw={ "FEFF exact":"\ufeffrelease","FEFF alone":"\ufeff","NEL edges":"\u0085release\u0085","NEL alone":"\u0085","raw over limit":" "+"R".repeat(160),"plain":" release "}[mode];
 const expected={"FEFF exact":"\ufeffrelease","FEFF alone":"\ufeff","NEL edges":"release","NEL alone":"","plain":"release"}[mode];
 state.hook=d=>d.action==="catalog"?{items:[app],pins:[],next:null}:null;
 const n=requests.length;await search.focus();await p.keyboard.insertText(raw);assert.equal(await search.inputValue(),raw);
 await p.clock.fastForward(160);
 if(mode==="raw over limit"){
  const rejected=await menu.getByText("Use up to 160 characters.",{exact:true}).count();
  console.log("PICKER_RAW_LIMIT",JSON.stringify({width,rejected,requests:requests.slice(n)}));
  assert.equal(rejected,1);assert.equal(await rows.count(),0);assert.equal(requests.length,n);
 }else{
  await rows.first().waitFor();const observed=requests.slice(n);
  console.log("PICKER_EDGE",JSON.stringify({width,mode,raw,observed}));
  assert.deepEqual(observed.map(d=>[d.action,d.query]),[["catalog",expected]]);
 }
 assert.equal(await search.inputValue(),raw);assert.equal(await draft.inputValue(),"Keep this draft.");assert.deepEqual(writes,[]);
});

for(const width of [320,1180])for(const [mode,raw] of [["raw VT","\x0brelease"],["raw FF","release\x0c"]])
test("Apps chooser raw validation before normalization "+width+" "+mode,async t=>{
 const {p,dm,writes,requests,app,state}=await mount(t,{width,height:640});await dm();
 const draft=p.locator("#draft"),menu=p.locator(".apps-chooser");await draft.fill("Keep this draft.");
 await p.locator("#send .apps-add").click();await menu.locator(".apps-result").first().waitFor();
 const search=menu.getByRole("searchbox"),rows=menu.locator(".apps-result");
 state.hook=d=>d.action==="catalog"?{items:[app],pins:[],next:null}:null;
 const n=requests.length;await search.focus();await p.keyboard.insertText(raw);assert.equal(await search.inputValue(),raw);
 await p.clock.fastForward(160);
 const status=menu.getByText("Use plain text for search.",{exact:true});
 console.log("PICKER_RAW_VALIDATION",JSON.stringify({width,mode,raw,requests:requests.slice(n),status:await status.count()}));
 assert.equal(await status.count(),1);assert.equal(await rows.count(),0);assert.equal(requests.length,n);assert.ok(await search.evaluate(e=>e===document.activeElement));
 await search.selectText();await p.keyboard.insertText(" release ");await p.clock.fastForward(160);
 await rows.first().waitFor();assert.deepEqual(requests.slice(n).map(d=>[d.action,d.query]),[["catalog","release"]]);
 assert.equal(await draft.inputValue(),"Keep this draft.");assert.deepEqual(writes,[]);
});

for(const width of [320,1180])test("Apps picker native IME does not query a paused composition "+width,async t=>{
  if(browser.browserType().name()!=="chromium"){t.skip("Chromium CDP native IME required");return;}
  const {p,dm,writes,requests,app,state}=await mount(t,{width,height:640});await dm();
  const draft=p.locator("#draft"),menu=p.locator(".apps-chooser");
  await draft.fill("Keep this draft.");await p.locator("#send .apps-add").click();
  const rows=menu.locator(".apps-result"),search=menu.getByRole("searchbox");
  await rows.first().waitFor();await search.focus();
  await search.evaluate(e=>{window.imeTrace=[];for(const type of ["compositionstart","compositionend","input","keydown"])
    e.addEventListener(type,event=>imeTrace.push({type,event:event.key||event.data||"",value:e.value,trusted:event.isTrusted,composing:event.isComposing,keyCode:event.keyCode}));});
  const held=Promise.withResolvers(),entered=Promise.withResolvers();
  state.hook=d=>{
    if(d.action!=="catalog")return null;
    if(width===1180&&d.query==="stale"){entered.resolve();return held.promise;}
    return {items:[{...app,name:d.query||app.name}],pins:[],next:null};
  };
  if(width===1180){
    // An already in-flight result must not reappear during the composition.
    await search.fill("stale");await p.clock.fastForward(160);await entered.promise;await search.selectText();
    t.after(()=>held.resolve({items:[{...app,name:"Older result"}],pins:[],next:null}));
  }
  const cdp=await p.context().newCDPSession(p);t.after(()=>cdp.detach().catch(()=>{}));
  const before=requests.length,partial="にほ",final="日本";
  await cdp.send("Input.imeSetComposition",{text:partial,selectionStart:partial.length,selectionEnd:partial.length});
  assert.equal(await search.inputValue(),partial);
  if(width===1180)held.resolve({items:[{...app,name:"Older result"}],pins:[],next:null});
  await p.clock.fastForward(160);await p.waitForTimeout(100);
  const paused=requests.slice(before),trace=await p.evaluate(()=>imeTrace);
  console.log("APPS_PICKER_REAL_IME",JSON.stringify({width,partial,paused,trace,rows:await rows.count()}));
  assert.ok(trace.some(e=>e.type==="input"&&e.trusted&&e.composing),JSON.stringify(trace));
  assert.deepEqual(paused,[]);assert.equal(await rows.count(),0);
  await p.keyboard.press("ArrowDown");assert.ok(await search.evaluate(e=>e===document.activeElement));
  await cdp.send("Input.insertText",{text:final});assert.equal(await search.inputValue(),final);
  await p.clock.fastForward(160);await rows.first().waitFor();
  assert.deepEqual(requests.slice(before).map(d=>[d.action,d.query]),[["catalog",final]]);
  assert.equal(await rows.first().locator("strong").textContent(),final);assert.ok(await search.evaluate(e=>e===document.activeElement));
  assert.deepEqual(await search.evaluate(e=>[e.selectionStart,e.selectionEnd]),[final.length,final.length]);
  await p.clock.fastForward(160);assert.equal(requests.length,before+1);
  await search.press("ArrowDown");assert.ok(await rows.first().evaluate(e=>e===document.activeElement));
  assert.equal(await draft.inputValue(),"Keep this draft.");assert.deepEqual(writes,[]);
});

for(const width of [320,1180])for(const order of ["end first","input first"])
test("Apps picker mounted composition event ordering "+width+" "+order,async t=>{
  const {p,dm,writes,requests,app,state}=await mount(t,{width,height:640});await dm();
  const draft=p.locator("#draft"),menu=p.locator(".apps-chooser");await draft.fill("Keep this draft.");
  await p.locator("#send .apps-add").click();const rows=menu.locator(".apps-result"),search=menu.getByRole("searchbox");
  await rows.first().waitFor();await search.focus();
  state.hook=d=>d.action==="catalog"?{items:[{...app,name:d.query||app.name}],pins:[],next:null}:null;
  const before=requests.length;
  // WebKit does not expose a native IME automation protocol. This separate
  // mounted event-order control exercises actual portal listeners, not native IME.
  await search.evaluate(e=>{
    e.dispatchEvent(new CompositionEvent("compositionstart",{bubbles:true,data:""}));
    e.value="にほ";e.dispatchEvent(new InputEvent("input",{bubbles:true,isComposing:true,inputType:"insertCompositionText",data:"にほ"}));
  });
  await p.clock.fastForward(160);await p.waitForTimeout(100);
  console.log("APPS_PICKER_COMPOSITION_EVENTS",JSON.stringify({width,order,paused:requests.slice(before),rows:await rows.count()}));
  assert.deepEqual(requests.slice(before),[]);assert.equal(await rows.count(),0);
  await search.evaluate((e,order)=>{
    e.value="日本";e.setSelectionRange(2,2);
    const end=()=>e.dispatchEvent(new CompositionEvent("compositionend",{bubbles:true,data:"日本"}));
    const input=()=>e.dispatchEvent(new InputEvent("input",{bubbles:true,isComposing:false,inputType:"insertText",data:"日本"}));
    if(order==="end first"){end();input();}else{input();end();}
  },order);
  await p.clock.fastForward(160);await rows.first().waitFor();
  assert.deepEqual(requests.slice(before).map(d=>[d.action,d.query]),[["catalog","日本"]]);
  assert.equal(await rows.first().locator("strong").textContent(),"日本");
  assert.ok(await search.evaluate(e=>e===document.activeElement));assert.deepEqual(await search.evaluate(e=>[e.selectionStart,e.selectionEnd]),[2,2]);
  await p.clock.fastForward(160);assert.equal(requests.length,before+1);
  await search.press("ArrowDown");assert.ok(await rows.first().evaluate(e=>e===document.activeElement));
  assert.equal(await draft.inputValue(),"Keep this draft.");assert.deepEqual(writes,[]);
});

// Full owner Apps catalog, not the already un-clamped quick attachment
// picker. Two real source keys deliberately share all human-facing titles,
// provider, enablement and description; no app is opened or invoked.
const catalogSourceIds=["release-tracker-north-america-east-sandbox","release-tracker-north-america-east-production"];
const catalogSourceSuffixes=["sandbox","production"];
for(const width of [320,1180])for(const scale of [1,2,3])for(const dir of ["ltr","rtl"])
test(`Full Apps catalog exact installation source paint ${width} ${scale} ${dir}`,async t=>{
 const {p,state,app,requests,writes}=await mount(t,{width,height:640,useClock:false,rasterScreenshot:true});
 const description="Review the current release checklist and compare the approved references before opening this installation. ".repeat(5).trim();
 const items=catalogSourceIds.map(id=>({...app,id,name:"Release calendar",provider:"Dev Forge",description,pinned:false}));
 state.hook=d=>d.action==="catalog"?{items,pins:[],next:null}:null;
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 await button(p,"Find & apps").click();
 const rows=p.locator(".ap-list .ap-row");await rows.nth(1).waitFor();assert.equal(await rows.count(),2);
 if(scale!==1)await p.evaluate(scale=>{
   const panel=document.querySelector(".ap-panel"),els=[panel,...panel.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));
   els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
 },scale);
 const raster=async(label,visible)=>{
   if(!visible.length)return [];
   const originalColor=await label.evaluate(e=>[e.style.getPropertyValue("color"),e.style.getPropertyPriority("color")]);
   const viewport=p.viewportSize(),x=Math.max(0,Math.floor(Math.min(...visible.map(g=>g.left)))),y=Math.max(0,Math.floor(Math.min(...visible.map(g=>g.top))));
   const clip={x,y,width:Math.min(viewport.width,Math.ceil(Math.max(...visible.map(g=>g.right))))-x,height:Math.min(viewport.height,Math.ceil(Math.max(...visible.map(g=>g.bottom))))-y};
   assert.ok(clip.width>0&&clip.height>0);
   const shot=()=>p.screenshot({clip,scale:"css"});
   const layout=()=>label.evaluate(e=>e.getBoundingClientRect().toJSON()),originalLayout=await layout();
   let before,blank;
   try{before=await shot();await label.evaluate(e=>e.style.setProperty("color","transparent","important"));blank=await shot();}
   finally{await label.evaluate((e,[value,priority])=>value?e.style.setProperty("color",value,priority):e.style.removeProperty("color"),originalColor);}
   assert.deepEqual(await layout(),originalLayout);
   return p.evaluate(async ([bytes,glyphs,clip])=>{
     const decode=async bytes=>{const im=await createImageBitmap(new Blob([new Uint8Array(bytes)],{type:"image/png"}));const c=new OffscreenCanvas(im.width,im.height),ctx=c.getContext("2d");ctx.drawImage(im,0,0);im.close();return {w:c.width,h:c.height,d:ctx.getImageData(0,0,c.width,c.height).data};};
     const [a,b]=await Promise.all(bytes.map(decode));if(a.w!==b.w||a.h!==b.h)throw Error("Raster viewport changed");
     return glyphs.map(g=>{let ink=0;for(let y=Math.max(0,Math.floor(g.top-clip.y));y<Math.min(a.h,Math.ceil(g.bottom-clip.y));y++)for(let x=Math.max(0,Math.floor(g.left-clip.x));x<Math.min(a.w,Math.ceil(g.right-clip.x));x++){const j=(y*a.w+x)*4;if(Math.max(...[0,1,2].map(k=>Math.abs(a.d[j+k]-b.d[j+k])))>16)ink++;}return {i:g.i,ink};});
   },[[[...before],[...blank]],visible,clip]);
 };
 const records=[];
 for(const [i,row] of (await rows.all()).entries()){
   const id=catalogSourceIds[i],suffix=catalogSourceSuffixes[i],label=row.locator(".ap-copy small").first();
   assert.equal(await row.locator(".ap-copy strong").textContent(),"Release calendar");
   const exact="Dev Forge · "+id+" · Enabled for you",text=await label.textContent();assert.ok(text.includes(exact),text);
   assert.match(await row.ariaSnapshot(),new RegExp(id));
   await row.focus();await nextAction(p,true);await nextAction(p);
   assert.ok(await row.evaluate(el=>el===document.activeElement&&el.matches(":focus-visible")));
   const sample=()=>label.evaluate((e,{suffix,exact})=>{
     const row=e.closest(".ap-row"),pane=e.closest(".ap-scroll"),frame=pane.closest(".ap-panel"),r=e.getBoundingClientRect(),pr=pane.getBoundingClientRect(),fr=frame.getBoundingClientRect();
     const clip={top:Math.max(0,pr.top+pane.clientTop,fr.top+frame.clientTop),bottom:Math.min(innerHeight,pr.top+pane.clientTop+pane.clientHeight,fr.top+frame.clientTop+frame.clientHeight),left:Math.max(0,pr.left+pane.clientLeft,fr.left+frame.clientLeft),right:Math.min(innerWidth,pr.left+pane.clientLeft+pane.clientWidth,fr.left+frame.clientLeft+frame.clientWidth)};
     const n=e.firstChild,start=n.data.indexOf(exact),tail=n.data.indexOf(suffix);if(start<0||tail<0)throw Error("missing source metadata");
     const glyphs=[];for(let i=start;i<start+exact.length;i++){if(/\s/.test(n.data[i]))continue;const q=new Range();q.setStart(n,i);q.setEnd(n,i+1);const g=q.getBoundingClientRect(),within=g.width>0&&g.height>0&&g.top>=r.top-.5&&g.bottom<=r.bottom+.5&&g.left>=r.left-.5&&g.right<=r.right+.5;
       const hit=row.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)),visible=within&&g.top>=clip.top-.5&&g.bottom<=clip.bottom+.5&&g.left>=clip.left-.5&&g.right<=clip.right+.5&&hit;
       glyphs.push({i,suffix:i>=tail&&i<tail+suffix.length,text:n.data[i],top:g.top,bottom:g.bottom,left:g.left,right:g.right,width:g.width,height:g.height,within,hit,visible});}
     return {scroll:pane.scrollTop,max:pane.scrollHeight-pane.clientHeight,clip,rect:r.toJSON(),glyphs,focused:row===document.activeElement,clamp:getComputedStyle(e).webkitLineClamp,descriptionClamp:getComputedStyle(row.querySelector(".ap-copy small:last-child")).webkitLineClamp,overflow:pane.scrollWidth-pane.clientWidth};
   },{suffix,exact});
   const initial=await sample(),seen=new Set(),samples=[];let s=initial,prior=-1;
   // Use the actual current glyph geometry to visit each reachable line in
   // the native local reader. A clamped suffix never becomes reachable just
   // because a Range still reports its unpainted layout rectangle.
   for(let attempt=0;attempt<12;attempt++){
     const visible=s.glyphs.filter(g=>g.visible&&!seen.has(g.i));
     const ink=await raster(label,visible);
     for(const g of ink)if(g.ink>0)seen.add(g.i);
     samples.push({scroll:s.scroll,visible:visible.map(g=>g.i),ink});
     const missing=s.glyphs.find(g=>g.within&&!seen.has(g.i)&&!g.visible);
     if(!missing||seen.size===initial.glyphs.length)break;
     const desired=Math.max(0,Math.min(s.max,Math.round(s.scroll+(missing.top+missing.bottom-s.clip.top-s.clip.bottom)/2)));
     if(desired===s.scroll||desired===prior)break;prior=desired;
     const pane=p.locator(".ap-scroll"),delta=desired-s.scroll;
     const point=await pane.evaluate(e=>{const r=e.getBoundingClientRect(),x=(Math.max(0,r.left)+Math.min(innerWidth,r.right))/2,y=(Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2;return {x,y,hit:e.contains(document.elementFromPoint(x,y))};});
     assert.ok(point.hit,JSON.stringify(point));
     await pane.evaluate(e=>{window.catalogSourceWheel={trusted:false,end:false,start:e.scrollTop};e.addEventListener("wheel",ev=>{if(ev.isTrusted)catalogSourceWheel.trusted=true;},{once:true,passive:true});e.addEventListener("scrollend",ev=>{if(ev.isTrusted&&ev.target===e&&catalogSourceWheel.trusted&&e.scrollTop!==catalogSourceWheel.start)catalogSourceWheel.end=true;},{once:true,passive:true});});
     await p.mouse.move(point.x,point.y);await p.mouse.wheel(0,delta);
     await p.waitForFunction(()=>catalogSourceWheel.trusted&&catalogSourceWheel.end);
     s=await sample();assert.ok(s.focused);
   }
   // Independent negative paint check on the same physical first row. A
   // fully hidden distinguishing tail cannot change any pixel of the
   // visible metadata, even though its native accessible name differs.
   let identicalPaint=null;
   if(i===0&&initial.glyphs.filter(g=>g.suffix).every(g=>!g.within)){
     const {rasterChange}=require("./support/static_raster.cjs");
     const before=await p.screenshot({scale:"css"}),r=await sample();
     assert.ok(r.rect.width>0&&r.rect.height>0);
     let second;try{await label.evaluate((e,other)=>e.textContent=e.textContent.replace("sandbox",other),"production");const changed=await label.evaluate(e=>e.getBoundingClientRect().toJSON());assert.deepEqual(changed,r.rect);second=await p.screenshot({scale:"css"});}
     finally{await label.evaluate((e,original)=>e.textContent=original,text);}
     assert.deepEqual(await sample(),r);
     const c={left:Math.ceil(Math.max(r.clip.left,r.rect.left)),right:Math.floor(Math.min(r.clip.right,r.rect.right)),top:Math.ceil(Math.max(r.clip.top,r.rect.top)),bottom:Math.floor(Math.min(r.clip.bottom,r.rect.bottom))};
     if(c.right>c.left&&c.bottom>c.top)identicalPaint=(await rasterChange(p,before,second,c)).insideChanged===0;
   }
   const desc=row.locator(".ap-copy small:last-child");
   assert.ok((await desc.textContent()).includes(description));
   const descriptionClipped=await desc.evaluate(e=>e.scrollHeight>e.clientHeight);
   records.push({id,suffix,exact,initial,descriptionClipped,seen:[...seen],suffixSeen:initial.glyphs.filter(g=>g.suffix&&seen.has(g.i)).length,samples,identicalPaint,descriptionClamp:s.descriptionClamp,overflow:s.overflow});
 }
 console.log("CATALOG_EXACT_SOURCE",JSON.stringify({width,scale,dir,records}));
 for(const r of records){assert.ok(r.initial.glyphs.length===[...r.exact].filter(c=>!/\s/.test(c)).length&&r.initial.glyphs.every(g=>g.width>0&&g.height>0));assert.equal(r.suffixSeen,r.suffix.length,"Exact installation suffix must be fully readable and painted");assert.equal(r.seen.length,r.initial.glyphs.length,"Full source and enabled status must be readable and painted");assert.ok(r.overflow<=1);assert.equal(r.descriptionClamp,"3");assert.ok(r.descriptionClipped,"The long description stays a bounded preview");}
 assert.ok(requests.length&&requests.every(d=>d.action==="catalog"));assert.deepEqual(writes,[]);
});

for(const [role,width] of [["owner",320],["participant",1320]])for(const outcome of ["lost","saved","draft"])
test("Inline poll retry survives a peer tally · "+role+" "+width+" "+outcome,async t=>{
  const {p,dm,card,channel,writes}=await mount(t,{role,width});
  if(role==="owner")await dm();
  const row=p.locator((role==="owner"?"#messages":".ph-main .ph-feed")+' [data-message="39"]');
  const choices=row.locator(".ap-choice"),retry=row.getByRole("button",{name:"Retry same vote"});
  const draft=p.locator(role==="owner"?"#draft":".ph-main .ph-compose textarea");
  const votes=[],held=Promise.withResolvers(),started=Promise.withResolvers();
  t.after(()=>held.resolve());
  await p.route("**/api/studio?op=apps",async route=>{
    const body=route.request().postDataJSON();
    if(body.action!=="vote")return route.fallback();
    votes.push(body);
    if(votes.length===1)return route.abort();
    started.resolve();
    await held.promise;
    if(outcome!=="saved")return route.abort();
    // This ACK predates the other person's vote. Keep the fresher total.
    const item={...card,counts:[1,1],choice:0,stamp:"s2",updated:card.updated-1};
    Object.assign(card,{counts:[5,3],choice:0,stamp:"s2"});
    return route.fulfill({json:{item}});
  });
  await choices.first().press("Enter");
  await retry.waitFor();await retry.focus();await retry.scrollIntoViewIfNeeded();
  await p.keyboard.press("Enter");await started.promise;
  const notice=row.getByText("Saving vote…",{exact:true});
  await notice.waitFor();
  const active=el=>el.evaluate(e=>document.activeElement===e);
  assert.ok(await active(notice));
  if(outcome==="draft"){
    await draft.fill("Keep this draft");await draft.evaluate(e=>e.setSelectionRange(2,7,"backward"));
  }
  card.counts=[4,3];card.updated++;channel.app_revision++;
  await p.clock.fastForward(6000);
  await row.locator(".ap-choice strong").filter({hasText:/^4$/}).waitFor();
  const pending=await active(outcome==="draft"?draft:notice);
  held.resolve();
  if(outcome==="saved")await row.locator('.ap-choice[aria-pressed="true"]').waitFor();
  else await retry.waitFor();
  const target=outcome==="draft"?draft:outcome==="saved"?choices.first():retry;
  const resumed=await active(target);
  assert.deepEqual({pending,resumed},{pending:true,resumed:true});
  assert.deepEqual(await row.locator(".ap-choice strong").allTextContents(),outcome==="saved"?["5","3"]:["4","3"]);
  if(outcome==="draft")assert.deepEqual(await draft.evaluate(e=>[e.value,e.selectionStart,e.selectionEnd,e.selectionDirection]),["Keep this draft",2,7,"backward"]);
  assert.equal(votes.length,2);assert.deepEqual(votes[1],votes[0]);assert.equal(votes[0].choice,0);
  assert.deepEqual(writes,[]);
});

// A refused Pin is a real status in the header, outside the normal App
// reader. Keep the full refusal and both header/control destinations visible.
for(const [width,height,scale] of [[320,118,3],[568,118,3],[320,180,3],[320,640,1],[1180,640,1]])for(const dir of ["ltr","rtl"])
test("App pin refusal · native header status reader "+[width,height,scale,dir].join(" "),async t=>{
 const {p,app,requests,writes}=await mount(t,{width,height:640});
 const panel=p.locator(".apps-host"),message="Pin change refused. Refresh the app before trying again.";
 app.preference_stamp="reviewed";
 await button(p,"Find & apps").press("Enter");await panel.locator(".ap-row").first().press("Enter");
 const pin=button(panel,"Pin app"),close=button(panel,"Close Apps"),note=panel.locator(".ap-top>.ap-setting-status");
 const held=Promise.withResolvers(),started=Promise.withResolvers(),saves=[];t.after(()=>held.resolve());
 await p.route("**/api/studio?op=apps",async route=>{
  const body=route.request().postDataJSON();if(body.action!=="preferences")return route.fallback();
  saves.push(body);started.resolve();await held.promise;
  return route.fulfill({status:403,json:{error:message}});
 });
 await pin.press("Enter");await started.promise;await note.waitFor();
 await p.setViewportSize({width,height});
 await p.evaluate(({scale,dir})=>{
  document.documentElement.dir=dir;
  const root=document.querySelector(".apps-host .ap-panel"),els=[root,...root.querySelectorAll("*")].filter(e=>e instanceof HTMLElement),sizes=els.map(e=>parseFloat(getComputedStyle(e).fontSize));
  if(scale!==1)els.forEach((e,i)=>e.style.setProperty("font-size",sizes[i]*scale+"px","important"));
  window.pinWheels=[];root.addEventListener("wheel",e=>pinWheels.push({trusted:e.isTrusted,delta:e.deltaY}),{passive:true,capture:true});
 },{scale,dir});
 held.resolve();await note.filter({hasText:message}).waitFor();assert.equal(await note.textContent(),message);
 const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 await settle();
 const sample=()=>note.evaluate(e=>{
  const frame=e.closest(".ap-panel"),host=e.closest(".apps-host"),head=e.parentElement;
  const box=n=>{const r=n.getBoundingClientRect();return {left:r.left+n.clientLeft,right:r.left+n.clientLeft+n.clientWidth,top:r.top+n.clientTop,bottom:r.top+n.clientTop+n.clientHeight}};
  const p=box(frame),h=box(host),n=box(e),clip={left:Math.max(0,p.left,h.left),right:Math.min(innerWidth,p.right,h.right),top:Math.max(0,p.top,h.top),bottom:Math.min(innerHeight,p.bottom,h.bottom)};
  const text=e.firstChild,seen=[],rows=[];
  for(const m of text.data.matchAll(/\S/gu)){const r=new Range();r.setStart(text,m.index);r.setEnd(text,m.index+m[0].length);const g=r.getBoundingClientRect();
   rows.push({i:m.index,y:g.y+g.height/2,h:g.height});
   if(g.width>0&&g.height>0&&g.left>=clip.left-.5&&g.right<=clip.right+.5&&g.top>=clip.top-.5&&g.bottom<=clip.bottom+.5&&e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)))seen.push(m.index);
  }
  const control=el=>{const r=el.getBoundingClientRect();return {rect:r.toJSON(),hit:r.top>=clip.top-.5&&r.bottom<=clip.bottom+.5&&r.left>=clip.left-.5&&r.right<=clip.right+.5&&el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),focus:el===document.activeElement}};
  const c=head.querySelector('[data-panel-control="pin"]'),close=head.querySelector('[data-panel-control="close"]');
  return {clip,note:n,frame:{scroll:frame.scrollTop,max:frame.scrollHeight-frame.clientHeight,client:frame.clientHeight},host:{scroll:host.scrollTop,max:host.scrollHeight-host.clientHeight},head:{scroll:head.scrollTop,max:head.scrollHeight-head.clientHeight},local:{scroll:e.scrollTop,max:e.scrollHeight-e.clientHeight},pin:control(c),close:control(close),rows,seen};
 });
 let current=await sample(),initial=current,seen=new Set(current.seen);
 // Follow remaining glyph lines by real wheel only, from inside the host.
 for(let i=0;i<50&&seen.size<current.rows.length;i++){
   const target=current.rows.find(r=>!seen.has(r.i)),room=current.clip.bottom-current.clip.top;
   if(!target||target.h>room+.5)break;
   const x=(current.clip.left+current.clip.right)/2,y=(current.clip.top+current.clip.bottom)/2,move=Math.round(target.y-y);
   if(!move)break;
   const prior=[current.frame.scroll,current.host.scroll,current.head.scroll,current.local.scroll];
   await p.mouse.move(x,y);await p.mouse.wheel(0,move);
   try{await p.waitForFunction(old=>{const frame=document.querySelector(".apps-host .ap-panel"),host=frame.closest(".apps-host"),head=frame.querySelector(".ap-top"),note=head.querySelector(".ap-setting-status");return [frame.scrollTop,host.scrollTop,head.scrollTop,note.scrollTop].some((v,i)=>Math.abs(v-old[i])>.5);},prior,{timeout:1300});}catch{break;}
   await settle();current=await sample();current.seen.forEach(i=>seen.add(i));
 }
 console.log("PIN_REFUSAL_APERTURE",JSON.stringify({width,height,scale,dir,initial:{...initial,rows:undefined},tail:{...current,rows:undefined},ink:seen.size,total:current.rows.length}));
 assert.equal(seen.size,current.rows.length,"Every refusal glyph is reachable by native reading");
 assert.ok(initial.pin.focus&&initial.pin.hit,"Original Pin remains the visible keyboard recovery target: "+JSON.stringify(initial.pin));
 for(let i=0;i<3&&!await close.evaluate(e=>e===document.activeElement);i++)await p.keyboard.press("Tab");
 const after=await sample();assert.ok(after.close.focus&&after.close.hit,"Close remains reachable after reading the refusal: "+JSON.stringify(after.close));
 assert.ok(await p.evaluate(()=>pinWheels.every(e=>e.trusted)));
 assert.deepEqual(saves,[{action:"preferences",app:app.id,revision:app.revision,preference_stamp:"reviewed",pinned:true}]);
 assert.equal(app.pinned,false);assert.deepEqual(writes,[]);assert.ok(!requests.some(d=>["call","share","vote","respond"].includes(d.action)));
});

// A short phone or tablet may not fit the whole refusal beside the
// installation header. A deliberate native wheel return to the top is a
// reading choice, not an instruction to re-reveal the old error.
for(const [width,height,scale,dir="ltr"] of [[280,160,1],[280,180,2],[320,160,1],[568,180,1],[568,220,2],[568,240,1],[568,180,1,"rtl"]])
test("App late body refusal · preserve trusted short reader and keyboard recovery "+[width,height,scale,dir].join(" "),async t=>{
 const {p,app,requests,writes}=await mount(t,{width,height});p.setDefaultTimeout(10000);await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 app.enabled=true;app.preference_stamp="old";
 const panel=p.locator(".apps-host"),pane=panel.locator(".ap-scroll"),region=panel.getByRole("region",{name:"Save error"});
 const text="App access changed. Refresh Apps before changing this setting. Check the current sharing permissions.";
 const saves=[],catalogHeld=Promise.withResolvers(),catalogEntered=Promise.withResolvers(),toolsHeld=Promise.withResolvers(),toolsEntered=Promise.withResolvers();
 t.after(()=>{catalogHeld.resolve();toolsHeld.resolve()});
 await button(p,"Find & apps").press("Enter");await panel.locator(".ap-row").first().press("Enter");await panel.locator(".ap-settings summary").press("Enter");
 await p.route("**/api/studio?op=apps",async route=>{
  const b=route.request().postDataJSON();
  if(b.action==="preferences"){
   saves.push(b);app.preference_stamp="current";app.permissions.present=false;
   return route.fulfill({status:409,json:{error:text}});
  }
  if(b.action==="catalog"&&b.query===app.id&&saves.length){catalogEntered.resolve();await catalogHeld.promise;}
  if(b.action==="tools"&&saves.length){toolsEntered.resolve();await toolsHeld.promise;}
  return route.fallback();
 });
 await button(panel,"Follow updates").press("Enter");await catalogEntered.promise;await region.waitFor();
 catalogHeld.resolve();await toolsEntered.promise;
 const heading=panel.locator(".ap-heading");await heading.waitFor();
 const paint=()=>p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
 await paint();
 if(scale>1)await enlargeComposerText(p,scale,".apps-host .ap-preference-refusal");
 const currentHeading=await heading.elementHandle();
 assert.ok(await currentHeading.evaluate(e=>e===document.activeElement));
 const before=await pane.evaluate(e=>({top:e.scrollTop,max:e.scrollHeight-e.clientHeight,height:e.clientHeight}));
 assert.ok(before.max>0,JSON.stringify(before));assert.equal(before.top,0);
 const wheel=async delta=>{
  const box=await pane.boundingBox();await p.mouse.move(box.x+5,box.y+box.height/2);
  const y=await pane.evaluate(e=>{window.pass122Wheel=[];window.pass122End=false;e.addEventListener("wheel",ev=>pass122Wheel.push([ev.isTrusted,ev.deltaY]),{once:true,passive:true});e.addEventListener("scrollend",ev=>{if(ev.isTrusted)pass122End=true;},{once:true});return e.scrollTop;});
  await p.mouse.wheel(0,delta);
  await p.waitForFunction(y=>window.pass122End&&document.querySelector(".apps-host .ap-scroll").scrollTop!==y,y);
  assert.deepEqual(await p.evaluate(()=>pass122Wheel),[[true,delta]]);
  return pane.evaluate(e=>e.scrollTop);
 };
 assert.ok(await wheel(500)>0);assert.equal(await wheel(-500),0);
 const visibleRefusal=()=>region.evaluate(async e=>{const g=(await import("/ui.js")).elementPlacement(e),r=e.getBoundingClientRect(),c=g?.clip;
   return {full:g?.full,rect:r.toJSON(),clip:c,hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
 });
 const beforeRead=await visibleRefusal();
 assert.ok(beforeRead.full&&beforeRead.hit,"Refusal readable before the late footer: "+JSON.stringify(beforeRead));
 toolsHeld.resolve();await panel.locator(".ap-form input").first().waitFor();await paint();
 const after=await pane.evaluate(e=>({top:e.scrollTop,max:e.scrollHeight-e.clientHeight,height:e.clientHeight,footer:e.closest(".ap-panel").querySelector(".ap-bar").parentElement.className}));
 const afterRead=await visibleRefusal();
 assert.equal(after.top,0,"Late form must not override the deliberate return to top");
 assert.ok(await currentHeading.evaluate(e=>e===document.activeElement),"Exact same heading kept");
 const reach=async()=>region.evaluate(e=>e===document.activeElement);
 for(let i=0;i<12&&!await reach();i++)await nextAction(p);
 assert.ok(await reach(),"Native Tab reaches the exact refusal reader");await paint();
 const focused=await region.evaluate(async e=>{const b=e.getBoundingClientRect(),g=(await import("/ui.js")).elementPlacement(e),c=g?.clip;
  const x=(Math.max(b.left,c?.left??0)+Math.min(b.right,c?.right??innerWidth))/2,y=(Math.max(b.top,c?.top??0)+Math.min(b.bottom,c?.bottom??innerHeight))/2;
  return {rect:b.toJSON(),clip:c,hit:e.contains(document.elementFromPoint(x,y)),keyboard:e.matches(":focus-visible"),height:e.clientHeight,scroll:e.scrollHeight};
 });
 assert.ok(focused.hit&&focused.keyboard&&focused.height>0,JSON.stringify(focused));
 if(focused.scroll>focused.height){await p.keyboard.press("End");await p.waitForFunction(()=>{const e=document.activeElement;return e.scrollTop+e.clientHeight>=e.scrollHeight-1;});}
 const end=await region.evaluate(e=>{const range=new Range();range.selectNodeContents(e);const glyphs=[...range.getClientRects()],last=glyphs.at(-1),b=e.getBoundingClientRect(),port=e.closest(".ap-scroll").getBoundingClientRect();return {last:last?.toJSON(),region:b.toJSON(),port:port.toJSON(),hit:last&&e.contains(document.elementFromPoint(last.x+last.width/2,last.y+last.height/2)),text:e.textContent,scroll:e.scrollTop};});
 console.log("PASS122_LATE_REFUSAL",JSON.stringify({width,height,scale,dir,before,beforeRead,after,afterRead,focused,end}));
 assert.ok(afterRead.full&&afterRead.hit,"Keep the previously readable refusal at the reader top after the form arrives: "+JSON.stringify({beforeRead,afterRead}));
 if(width===568&&height===240)assert.equal(after.footer,"ap-panel","An ordinary fitting footer stays pinned");
 assert.equal(end.text,text);assert.ok(end.last&&end.hit&&end.last.top>=Math.max(end.region.top,end.port.top)-1&&end.last.bottom<=Math.min(end.region.bottom,end.port.bottom)+1,JSON.stringify(end));
 // The refusal row does not conceal Settings or the actual operation.
 for(const target of [panel.locator(".ap-settings summary"),panel.locator(".ap-form input").first()]){
   for(let i=0;i<10&&!await target.evaluate(e=>e===document.activeElement);i++)await nextAction(p);
   assert.ok(await target.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
   await paint();
   assert.ok(await target.evaluate(async e=>{const g=(await import("/ui.js")).elementPlacement(e),r=e.getBoundingClientRect(),c=g?.clip;if(!c)return false;const left=Math.max(r.left,c.left),right=Math.min(r.right,c.right),top=Math.max(r.top,c.top),bottom=Math.min(r.bottom,c.bottom);return right>left&&bottom>top&&e.contains(document.elementFromPoint((left+right)/2,(top+bottom)/2));}));
 }
 assert.deepEqual(saves.map(b=>b.preference_stamp),["old"]);assert.equal(app.subscribed,false);
 assert.deepEqual(writes,[]);assert.ok(!requests.some(b=>["call","share","vote","respond"].includes(b.action)));
});

// The ordinary wider form has no refusal row. Its exact geometry is a
// negative control for the short tablet grid exception.
test("App late body refusal · ordinary tablet untouched geometry",async t=>{
 const {p,writes,requests}=await mount(t,{width:568,height:240});
 const panel=p.locator(".apps-host");await button(p,"Find & apps").press("Enter");await panel.locator(".ap-row").first().press("Enter");
 const field=panel.locator(".ap-form input").first();await field.waitFor();
 await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
 const initial=await panel.evaluate(root=>{const rect=n=>{const r=n.getBoundingClientRect();return [r.x,r.y,r.width,r.height]};return {
  footer:root.querySelector(".ap-bar").parentElement.className,form:rect(root.querySelector(".ap-form")),field:rect(root.querySelector(".ap-form input")),
  settings:rect(root.querySelector(".ap-settings summary")),reader:rect(root.querySelector(".ap-scroll")),scroll:root.querySelector(".ap-scroll").scrollTop
 };});
 console.log("PASS122_ORDINARY_TABLET",JSON.stringify(initial));assert.equal(initial.footer,"ap-panel");assert.ok(initial.field[2]>0&&initial.field[3]>=44&&initial.settings[3]>=44);
 for(let i=0;i<12&&!await field.evaluate(e=>e===document.activeElement);i++)await nextAction(p);
 assert.ok(await field.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 assert.deepEqual(writes,[]);assert.ok(!requests.some(b=>["call","share","vote","respond","preferences"].includes(b.action)));
});

// Exact private form controls on both owner and participant cards. No
// response is submitted; the native keyboard reaches Send and Cancel.
for(const role of ["owner","participant"])for(const [width,height,scale] of [[240,640,3],[320,640,3],[390,640,1],[1180,640,1]])for(const dir of ["ltr","rtl"])
test("Private response · compressed action aperture "+[role,width,height,scale,dir].join(" "),async t=>{
 const starting=role==="participant"?Math.max(390,width):Math.max(320,width);
 const {p,dm,card,history,channel,requests,writes}=await mount(t,{role,width:starting,height:640});
 if(role==="participant"){
  await p.locator('.ph-main [data-message="39"] .ap-card').waitFor();signedPrivateCard(card,history);card.audience="#Infrastructure · 3 people";
  channel.app_revision++;await p.clock.fastForward(6100);
 }else{signedPrivateCard(card,history);await dm();}
 const row=p.locator((role==="owner"?"#messages":".ph-main")+' [data-message="39"]'),box=row.locator(".ap-card");
 const choose=button(row,"Choose build"),field=row.getByLabel("Build",{exact:true}),send=button(row,"Send privately"),cancel=button(row,"Cancel");
 await choose.press("Enter");await field.selectOption({label:"B"});await p.setViewportSize({width,height});
 await box.evaluate((e,{scale,dir})=>{
  document.documentElement.dir=dir;const els=[e,...e.querySelectorAll("*")].filter(n=>n instanceof HTMLElement),sizes=els.map(n=>parseFloat(getComputedStyle(n).fontSize));
  if(scale!==1)els.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*scale+"px","important"));
 },{scale,dir});
 const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 await settle();await field.focus();await p.keyboard.press("Tab");
 const measure=async target=>{await target.scrollIntoViewIfNeeded();await settle();return target.evaluate(e=>{
  const reader=e.closest("#messages,.ph-feed"),editor=e.closest(".ap-inline"),card=e.closest(".ap-card"),r=e.getBoundingClientRect(),b=reader.getBoundingClientRect(),q=editor.getBoundingClientRect(),a=card.getBoundingClientRect();
  const clip={left:Math.max(0,b.left+reader.clientLeft,a.left),right:Math.min(innerWidth,b.left+reader.clientLeft+reader.clientWidth,a.right),top:Math.max(0,b.top+reader.clientTop),bottom:Math.min(innerHeight,b.top+reader.clientTop+reader.clientHeight)};
  const n=e.firstChild;let total=0,ink=0;
  for(const m of n.data.matchAll(/\S/gu)){const range=new Range();range.setStart(n,m.index);range.setEnd(n,m.index+m[0].length);const g=range.getBoundingClientRect();total++;
   ink+=Number(g.width>0&&g.height>0&&g.left>=Math.max(clip.left,r.left)-.5&&g.right<=Math.min(clip.right,r.right)+.5&&g.top>=Math.max(clip.top,r.top)-.5&&g.bottom<=Math.min(clip.bottom,r.bottom)+.5&&e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2)));
  }
  return {text:e.textContent,total,ink,focus:e===document.activeElement,focusVisible:e.matches(":focus-visible"),hit:e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),width:r.width,height:r.height,rect:r.toJSON(),editor:q.toJSON(),card:a.toJSON(),clip,spill:editor.scrollWidth-editor.clientWidth};
 });};
 const first=await measure(send);await p.keyboard.press("Tab");const second=await measure(cancel);
 console.log("PRIVATE_RESPONSE_APERTURE",JSON.stringify({role,width,height,scale,dir,first,second}));
 assert.deepEqual([first.text,second.text],["Send privately","Cancel"]);
 assert.ok([first,second].every(x=>x.ink===x.total&&x.total>0&&x.width>=44&&x.height>=44&&x.hit&&x.focus&&x.focusVisible&&x.spill<=1),JSON.stringify({first,second}));
 assert.equal(await field.inputValue(),"1");assert.deepEqual(writes,[]);assert.ok(!requests.some(d=>["respond","call","vote","share"].includes(d.action)));
});

for(const role of ["owner","participant"])for(const dir of ["ltr","rtl"])
test("Private result table overflow hint follows actual resize "+role+" "+dir,async t=>{
 const {p,dm,card,history,channel,requests,writes}=await mount(t,{role,width:role==="owner"?320:390,height:640});
 if(role==="participant"){
   await p.locator('.ph-main [data-message="39"] .ap-card').waitFor();signedPrivateCard(card,history);card.audience="#Infrastructure · 3 people";
   channel.app_revision++;await p.clock.fastForward(6100);
 }else{signedPrivateCard(card,history);await dm();}
 const row=p.locator((role==="owner"?"#messages":".ph-main")+' [data-message="39"]'),box=row.locator(".ap-card");
 const table=box.locator(".ap-table");
 await table.waitFor();await p.setViewportSize({width:320,height:640});
 await p.evaluate(dir=>document.documentElement.dir=dir,dir);
 const settle=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
 const sample=()=>table.evaluate(e=>{
   const hint=e.nextElementSibling,clipped=e.clientWidth>0&&e.scrollWidth>e.clientWidth+1;
   return {clipped,width:e.clientWidth,total:e.scrollWidth,hidden:hint.hidden,id:hint.id,described:e.getAttribute("aria-describedby")};
 });
 const match=()=>p.waitForFunction(()=>{const e=document.querySelector(".ap-card .ap-table");if(!e)return false;const hint=e.nextElementSibling,clipped=e.clientWidth>0&&e.scrollWidth>e.clientWidth+1;return hint.hidden===!clipped&&e.getAttribute("aria-describedby")===(clipped?hint.id:null);});
 await match();await settle();const initial=await sample();assert.ok(!initial.clipped,JSON.stringify(initial));
 await box.evaluate(e=>{const els=[e,...e.querySelectorAll("*")].filter(n=>n instanceof HTMLElement),sizes=els.map(n=>parseFloat(getComputedStyle(n).fontSize));window.tableSizes=els.map(n=>[n,n.style.getPropertyValue("font-size"),n.style.getPropertyPriority("font-size")]);els.forEach((n,i)=>n.style.setProperty("font-size",sizes[i]*3+"px","important"));});
 await match();await settle();const enlarged=await sample();assert.ok(enlarged.clipped&&!enlarged.hidden&&enlarged.described===initial.id,JSON.stringify(enlarged));
 await p.evaluate(()=>{for(const [n,value,priority] of tableSizes){if(value)n.style.setProperty("font-size",value,priority);else n.style.removeProperty("font-size");}});
 await match();await settle();const restored=await sample();assert.ok(!restored.clipped&&restored.hidden&&restored.described===null&&restored.id===initial.id,JSON.stringify(restored));
 console.log("PRIVATE_TABLE_OVERFLOW_HINT",JSON.stringify({role,dir,initial,enlarged,restored}));
 assert.deepEqual(writes,[]);assert.ok(!requests.some(d=>["call","share","vote","respond","preferences"].includes(d.action)));
});

for(const role of ["owner","participant"])for(const dir of ["ltr","rtl"])
test("Apps dock · native logical chat seam and roundtrip "+role+" "+dir,async t=>{
  const {p,dm,pick,writes,requests}=await mount(t,{role,width:1320,height:846,rasterScreenshot:true});
  const owner=role==="owner";if(owner)await dm();
  await p.evaluate(d=>document.documentElement.dir=d,dir);
  const draft=p.locator(owner?"#draft":".ph-main textarea");
  await draft.fill("Keep this exact draft");await draft.evaluate(e=>e.setSelectionRange(2,8));
  await pick(owner?"#send":".ph-main");
  const host=p.locator(".apps-host"),form=host.locator(".ap-form");
  await p.waitForSelector(".apps-host[open]:not(:modal)");await form.waitFor();
  const exact=await form.elementHandle(),beforeRequests=requests.length;
  async function geometry(){
    return host.evaluate((el,owner)=>{
      const r=el.getBoundingClientRect(),other=document.querySelector(owner?"#chat-body":".ph-main").getBoundingClientRect(),s=getComputedStyle(el);
      return {host:r.toJSON(),other:other.toJSON(),direction:s.direction,left:s.borderLeftWidth,right:s.borderRightWidth,
        start:s.borderInlineStartWidth,end:s.borderInlineEndWidth,color:s.borderInlineStartColor,modal:el.matches(":modal")};
    },owner);
  }
  async function paint(){
    const bytes=await host.screenshot({animations:"disabled",scale:"css",caret:"hide"});
    const raster=await browser.newPage();
    try{return await raster.evaluate(async bytes=>{
      const im=new Image();im.src="data:image/png;base64,"+btoa(bytes.map(b=>String.fromCharCode(b)).join(""));await im.decode();
      const c=document.createElement("canvas");c.width=im.naturalWidth;c.height=im.naturalHeight;const ctx=c.getContext("2d");ctx.drawImage(im,0,0);
      const y=Math.floor(c.height*.63),measure=x=>{const r=ctx.getImageData(x,y-10,1,21).data;return Array.from({length:21},(_,i)=>r[i*4]===41&&r[i*4+1]===54&&r[i*4+2]===50).filter(Boolean).length;};
      return {width:c.width,left:measure(0),right:measure(c.width-1)};
    },[...bytes]);}finally{await raster.close();}
  }
  async function check(){
    const g=await geometry(),pixels=await paint();
    console.log("APP_DOCK_LOGICAL_SEAM",JSON.stringify({role,dir,g,pixels}));
    assert.equal(g.direction,dir);assert.equal(g.modal,false);
    assert.ok(Math.abs(dir==="ltr"?g.host.left-g.other.right:g.host.right-g.other.left)<1,"actual chat and app adjacency");
    assert.deepEqual([g.left,g.right],dir==="ltr"?["1px","0px"]:["0px","1px"]);
    assert.equal(g.start,"1px");assert.equal(g.end,"0px");assert.equal(g.color,"rgb(41, 54, 50)");
    assert.equal(dir==="ltr"?pixels.left:pixels.right,21);assert.ok((dir==="ltr"?pixels.right:pixels.left)<21);
  }
  await check();
  await p.setViewportSize({width:980,height:700});await p.waitForSelector(".apps-host:modal");
  const modal=await geometry();assert.equal(modal.modal,true);
  assert.ok(await exact.evaluate(el=>el.isConnected));
  await p.setViewportSize({width:1320,height:846});await p.waitForSelector(".apps-host[open]:not(:modal)");
  assert.ok(await exact.evaluate(el=>el.isConnected));await check();
  assert.equal(await draft.inputValue(),"Keep this exact draft");assert.deepEqual(await draft.evaluate(e=>[e.selectionStart,e.selectionEnd]),[2,8]);
  assert.equal(requests.length,beforeRequests);assert.deepEqual(writes,[]);
});

for(const width of [320,820])test("Native top-layer reader ignores outer clip but retains its own scrollport "+width,async t=>{
  const {p,writes}=await mount(t,{width,height:420});
  const state=await p.evaluate(async()=>{
    const {elementPlacement}=await import("/ui.js");
    const outer=document.createElement("div");
    Object.assign(outer.style,{position:"absolute",left:"10px",top:"10px",width:"100px",height:"100px",overflow:"hidden",zIndex:"9999"});
    const normal=document.createElement("button");
    Object.assign(normal.style,{position:"absolute",left:"15px",top:"130px",width:"70px",height:"44px"});normal.textContent="Ordinary";
    outer.append(normal);document.body.append(outer);
    const observe=el=>{
      const p=elementPlacement(el),r=p.rect;
      return {full:p.full,visible:p.visible,rect:r.toJSON(),clip:p.clip,center:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),
        first:el.contains(document.elementFromPoint(r.x+r.width/2,r.top+1)),last:el.contains(document.elementFromPoint(r.x+r.width/2,r.bottom-1))};
    };
    const clipped=observe(normal);
    const dialog=document.createElement("dialog");
    Object.assign(dialog.style,{position:"fixed",left:"30px",top:"30px",width:"240px",height:"180px",margin:"0",border:"0",padding:"0",overflow:"hidden",background:"white"});
    const button=document.createElement("button");button.textContent="Modal command";
    Object.assign(button.style,{position:"absolute",left:"20px",top:"100px",width:"130px",height:"44px"});
    const crop=document.createElement("div");
    Object.assign(crop.style,{position:"absolute",left:"20px",top:"20px",width:"130px",height:"24px",overflow:"hidden"});
    const inside=document.createElement("button");inside.textContent="Locally clipped";
    Object.assign(inside.style,{position:"absolute",left:"0",top:"0",width:"130px",height:"44px"});
    crop.append(inside);dialog.append(button,crop);outer.append(dialog);dialog.showModal();
    const layer=dialog.matches(":modal"),shown=observe(button),local=observe(inside);
    dialog.close();outer.remove();
    return {layer,clipped,shown,local};
  });
  console.log("NATIVE_MODAL_GEOMETRY",JSON.stringify({width,state}));
  assert.ok(state.layer&&state.shown.center&&state.shown.first&&state.shown.last);
  assert.ok(!state.clipped.visible&&!state.clipped.full&&!state.clipped.first&&!state.clipped.last);
  assert.ok(state.local.visible&&!state.local.full&&state.local.first&&!state.local.last);
  assert.ok(state.shown.full&&state.shown.visible,JSON.stringify(state));
  assert.deepEqual(writes,[]);
});

for(const [width,height,dir] of [[320,760,"rtl"],[320,340,"ltr"],[1180,760,"ltr"]])
test("Quote in chat · distinguish identical drafts for ordinary posts and Apps at "+width+"x"+height,async t=>{
  const {p,dm,history,card,writes}=await mount(t,{width,height});
  history[36].body=history[37].body="Same answer.";
  const ids=[71234567890121,71234567890122];
  for(const id of ids)history.push({...history.at(-1),id,app_card:{...card,event:id,mode:"snapshot",
    choices:[],summary:"Checks complete",stamp:String(id).padStart(64,"0"),data:{checks:3}}});
  await dm();await p.locator("#detail").evaluate((e,d)=>e.dir=d,dir);
  const draft=p.locator("#draft"),strip=p.locator("#quote");
  for(const id of [37,38,39,...ids]){
    const row=p.locator('#messages article[data-message="'+id+'"]'),reference="Message #"+id;
    const source=history.find(m=>m.id===id);
    if(source.app_card)await row.locator('.apps-inline[data-app-event="'+id+'"] .ap-card').waitFor();
    await row.locator(".message-more").press("Enter");
    await row.getByRole("menuitem",{name:"Quote in chat",exact:true}).press("Enter");
    assert.ok(await draft.evaluate(e=>e===document.activeElement));
    for(const text of [await strip.innerText(),await strip.ariaSnapshot()]){
      assert.match(text,/Sam/);assert.ok(text.includes(source.body));
      assert.deepEqual(text.match(/Message #\d+/g),[reference]);
    }
    const marker=strip.locator("bdi"),excerpt=strip.locator(".quoted > span");
    assert.equal(await marker.textContent(),reference);
    assert.equal(await marker.getAttribute("dir"),"ltr");
    await draft.fill("My unsent reply");
    assert.ok(await marker.evaluate(e=>e.id&&document.querySelector("#draft").getAttribute("aria-describedby")===e.id));
    if(dir==="rtl")await strip.locator(".quoted").evaluate(e=>e.style.fontSize=2*parseFloat(getComputedStyle(e).fontSize)+"px");
    for(const part of [marker,excerpt])assert.ok(await part.evaluate(e=>{
      const q=e.closest("#quote"),r=q.getBoundingClientRect(),range=new Range();
      if(q.scrollWidth>q.clientWidth+1)return false;
      const copy=e.matches("bdi")?e.textContent:e.textContent.slice(0,4);
      return [...copy].every((c,i)=>{
        if(c===" ")return true;
        range.setStart(e.firstChild,i);range.setEnd(e.firstChild,i+1);
        const g=range.getBoundingClientRect();
        return g.width>0&&g.height>0&&g.left>=r.left-.5&&g.right<=r.right+.5&&
          g.top>=r.top-.5&&g.bottom<=r.bottom+.5&&e.contains(document.elementFromPoint(g.x+g.width/2,g.y+g.height/2));
      });
    }));
  }
  await strip.getByRole("button",{name:"Cancel reply",exact:true}).press("Enter");
  assert.ok(await strip.isHidden());assert.ok(await draft.evaluate(e=>e===document.activeElement));
  assert.equal(await draft.inputValue(),"My unsent reply");
  assert.equal(await draft.getAttribute("aria-describedby"),null);
  assert.deepEqual(writes,[]);assert.ok(await fits(p));
});

// A trusted keyboard press in progress belongs to an unchanged pinned
// shortcut even when its sibling's catalog ordering changes. Intercept
// only the final click locally; no App/provider action is requested.
for(const width of [320,1180])for(const mode of ["reorder","stationary"])
test("Pinned Apps · exact held shortcut through sibling catalog redraw "+width+" "+mode,async t=>{
 const {p,app,channel,state,requests,writes}=await mount(t,{width,height:640});
 app.pinned=true;const second={...app,id:"second",name:"Another app"};let items=[second,app];
 state.hook=d=>d.action==="catalog"?{items,pins:items,next:null}:null;
 await button(p,"Find & apps").click();await p.locator(".ap-row").first().waitFor();await button(p,"Close Apps").click();
 const nav=p.locator("#nav .apps-nav"),pin=nav.locator('.apps-pin[data-app="lab"]');await button(p,"Find & apps").focus();await nextAction(p);await nextAction(p);
 assert.ok(await pin.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 const handle=await pin.elementHandle();
 await p.evaluate(()=>{window.heldShortcutClicks=[];document.addEventListener("click",e=>{const pin=e.target.closest("#nav .apps-pin");if(pin&&e.isTrusted){heldShortcutClicks.push(pin.dataset.app);e.preventDefault();e.stopImmediatePropagation();}},true);});
 await p.keyboard.down("Space");
 const held=await pin.evaluate(e=>({active:e.matches(":active"),focus:e===document.activeElement}));
 assert.ok(held.active&&held.focus,JSON.stringify(held));
 items=mode==="reorder"?[app,{...second,name:"Another revised app"}]:[{...second,name:"Another revised app"},app];
 const response=p.waitForResponse(r=>r.url().includes("op=snapshot"));channel.app_revision++;
 await p.clock.fastForward(6500);await response;
 await p.waitForFunction(([first,second])=>{const rows=document.querySelectorAll("#nav .apps-pin");return rows[0]?.dataset.app===first&&rows[1]?.dataset.app===second&&[...rows].some(r=>r.textContent==="Another revised app");},items.map(x=>x.id));
 const after=await pin.evaluate((e,old)=>({same:e===old,connected:old.isConnected,active:e.matches(":active"),focus:e===document.activeElement}),handle);
 await p.keyboard.up("Space");await p.clock.runFor(34);
 const clicks=await p.evaluate(()=>heldShortcutClicks);
 console.log("PASS154_PIN_HELD",JSON.stringify({width,mode,held,after,clicks}));
 assert.ok(after.same&&after.connected&&after.focus,JSON.stringify(after));
 assert.deepEqual(clicks,["lab"]);
 assert.ok(!requests.some(r=>["call","share","vote","respond"].includes(r.action)));assert.deepEqual(writes,[]);
});

// The same exact current native shortcut owns the press. The local
// capture observer runs after the target's normal destination guard and
// before the App onclick; no actual App or provider action is invoked.
for(const width of [320,1180])for(const driver of ["Space","pointer"])for(const mode of ["unchanged","renamed","provider changed","changed then returned","removed"])
test("Pinned Apps · own destination native press "+[width,driver,mode].join(" "),async t=>{
 const {p,app,channel,state,requests,writes}=await mount(t,{width,height:640});
 app.pinned=true;const second={...app,id:"second",name:"Another app"};let items=[second,app];
 state.hook=d=>d.action==="catalog"?{items,pins:items,next:null}:null;
 await button(p,"Find & apps").click();await p.locator(".ap-row").first().waitFor();await button(p,"Close Apps").click();
 const nav=p.locator("#nav .apps-nav"),pin=nav.locator('.apps-pin[data-app="lab"]');
 await button(p,"Find & apps").focus();await nextAction(p);await nextAction(p);
 assert.ok(await pin.evaluate(e=>e===document.activeElement&&e.matches(":focus-visible")));
 const handle=await pin.elementHandle();
 await pin.evaluate(el=>{
   window.ownPinTrace={clicks:[],downs:[],others:[]};
   document.addEventListener("click",e=>{const other=e.target.closest("#nav .apps-pin");if(e.isTrusted&&other&&other!==el){ownPinTrace.others.push(other.dataset.app);e.preventDefault();e.stopImmediatePropagation();}},true);
   el.addEventListener("pointerdown",e=>{if(e.isTrusted)ownPinTrace.downs.push({primary:e.isPrimary,button:e.button});},true);
   el.addEventListener("click",e=>{if(e.isTrusted){ownPinTrace.clicks.push({id:el.dataset.app,name:el.textContent,title:el.title,detail:e.detail});e.preventDefault();e.stopImmediatePropagation();}},true);
 });
 const box=await pin.boundingBox(),point={x:box.x+box.width/2,y:box.y+box.height/2};
 assert.ok(await pin.evaluate((e,p)=>e.contains(document.elementFromPoint(p.x,p.y)),point));
 if(driver==="Space")await p.keyboard.down("Space");else{await p.mouse.move(point.x,point.y);await p.mouse.down();}
 const before=await pin.evaluate(e=>({active:e.matches(":active"),focus:e===document.activeElement,name:e.textContent,title:e.title}));
 assert.ok(before.active&&(driver==="pointer"||before.focus),JSON.stringify(before));
 if(driver==="pointer")assert.deepEqual(await p.evaluate(()=>ownPinTrace.downs),[{primary:true,button:0}]);
 async function update(next,step){
   // Change the sibling catalog metadata without changing its visible width.
   // The same physical pointer must continue to hit the exact current pin.
   const sibling={...second,provider:"Sibling service "+step,revision:"s"+step};
   items=next?[sibling,next]:[sibling];
   const response=p.waitForResponse(r=>r.url().includes("op=snapshot"));channel.app_revision++;
   await p.clock.fastForward(6500);await (await response).finished();
   await p.waitForFunction(names=>{const rows=document.querySelectorAll("#nav .apps-pin");return rows.length===names.length&&[...rows].every((r,i)=>r.dataset.app===names[i].id&&r.textContent===names[i].name&&r.title.includes(names[i].provider));},items.map(({id,name,provider})=>({id,name,provider})));
 }
 const changed={...app,name:"Build review",revision:"r2"};
 await update(mode==="removed"?null:mode==="provider changed"?{...app,provider:"Other Lab",revision:"r2"}:mode==="renamed"||mode==="changed then returned"?changed:app,1);
 if(mode==="changed then returned")await update(app,2);
 const observed=await handle.evaluate((e,point)=>({connected:e.isConnected,active:e.matches(":active"),focus:e===document.activeElement,
   name:e.textContent,title:e.title,rect:e.getBoundingClientRect().toJSON(),hit:e.contains(document.elementFromPoint(point.x,point.y)),hitId:document.elementFromPoint(point.x,point.y)?.closest(".apps-pin")?.dataset.app||null}),point);
 if(driver==="pointer"&&mode!=="removed")assert.ok(observed.connected&&observed.hit,JSON.stringify({width,driver,mode,point,observed}));
 if(driver==="Space")await p.keyboard.up("Space");else await p.mouse.up();
 await p.clock.runFor(34);
 const trace=await p.evaluate(()=>ownPinTrace),clicks=trace.clicks;
 assert.deepEqual(trace.others,[]);
 console.log("PIN_NATIVE_OWN_DESTINATION",JSON.stringify({width,driver,mode,before,observed,clicks}));
 if(mode==="unchanged"){
   assert.ok(observed.connected&&observed.active&&(driver==="pointer"?observed.hit:observed.focus),JSON.stringify(observed));
   assert.equal(clicks.length,1);assert.equal(clicks[0].id,"lab");assert.equal(clicks[0].name,before.name);assert.equal(clicks[0].title,before.title);assert.equal(clicks[0].detail===0,driver==="Space");
 }else{
   if(mode==="removed")assert.equal(observed.connected,false);
   assert.deepEqual(clicks,[],"A changed/removed current destination cannot consume an old press, even if it returns");
 }
 assert.ok(!requests.some(r=>["call","share","vote","respond"].includes(r.action)));assert.deepEqual(writes,[]);
});

for(const [width,height,scale] of [[320,340,2],[568,300,2],[1180,844,1],[1180,340,2]])
test("Mounted participant · exact interactive choices and private response at "+[width,height,scale].join(" "),async t=>{
 const {p,card,history,channel,requests,writes,state}=await mount(t,{role:"participant",width,height});
 const row=p.locator('.ph-main [data-message="39"]');
 await row.locator(".ap-card").waitFor();
 signedPrivateCard(card,history);
 const response=(id,label)=>({id,label,inputSchema:{type:"object",additionalProperties:false,properties:{note:{type:"string",title:"Your note"}},required:["note"]}});
 Object.assign(card,{name:"Release decision",summary:"Describe the next check.",data:{status:"ready"},actions:[response("choose","Suggest a check"),response("decline","Request a revision")],audience:"#Infrastructure · 3 people",sent:false});
 channel.app_revision++;await p.clock.fastForward(6100);
 const responses=new Map();
 state.hook=d=>{if(d.action==="respond"){const result={event:card.event,submitted:true};responses.set(d.request_id,result);return result;}};
 const first=button(row,"Suggest a check"),second=button(row,"Request a revision");
 await first.waitFor();
 async function pointer(control,label){
   await control.scrollIntoViewIfNeeded();
   const geometry=await control.evaluate(el=>{const r=el.getBoundingClientRect(),card=el.closest(".ap-card"),hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);return {rect:r.toJSON(),hit:el.contains(hit),target:hit?.outerHTML.slice(0,200),card:[card.scrollWidth,card.clientWidth]};});
   assert.ok(geometry.hit,JSON.stringify(geometry));
   await control.click();
 }
 await pointer(first,"first");await pointer(second,"second");await pointer(first,"first again");
 const note=row.getByLabel("Your note",{exact:true});await note.fill("Keep the existing timing evidence.");
 if(scale===2)await row.locator(".ap-card").evaluate(card=>{
   const entries=[...card.querySelectorAll("button,input,.ap-hint")].map(e=>[e,parseFloat(getComputedStyle(e).fontSize)]);
   for(const [e,size] of entries)e.style.setProperty("font-size",size*2+"px","important");
 });
 const old=await note.elementHandle();await pointer(first,"same draft");
 assert.equal(await note.inputValue(),"Keep the existing timing evidence.");
 assert.ok(await old.evaluate(e=>e.isConnected&&document.activeElement===e));
 await pointer(second,"other choice");
 assert.equal(await note.inputValue(),"Keep the existing timing evidence.");
 await row.getByText("Finish or cancel this response before choosing another.",{exact:true}).waitFor();
 assert.ok(await old.evaluate(e=>e.isConnected));
 const cancel=button(row,"Cancel");assert.ok(await cancel.evaluate(e=>document.activeElement===e));
 assert.equal(requests.filter(r=>r.action==="respond").length,0);
 const cardSize=await row.locator(".ap-card").evaluate(e=>({width:e.clientWidth,scroll:e.scrollWidth,children:[...e.children].map(i=>({cls:i.className,width:i.clientWidth,scroll:i.scrollWidth}))}));
 assert.ok(cardSize.scroll<=cardSize.width+1,JSON.stringify(cardSize));
 await cancel.press("Enter");assert.equal(await note.count(),0);
 await second.press("Enter");await note.fill("Use the other check.");
 assert.equal(requests.filter(r=>r.action==="respond").length,0);
 await pointer(button(row,"Send privately"),"send");
 await row.getByText("Sent privately.",{exact:true}).waitFor();
 const sent=requests.filter(r=>r.action==="respond");assert.equal(sent.length,1);assert.equal(sent[0].button,"decline");assert.equal(sent[0].event,card.event);assert.equal(sent[0].stamp,card.stamp);assert.deepEqual(sent[0].values,{note:"Use the other check."});
 assert.ok(sent[0].request_id);assert.equal(responses.size,1);
 assert.equal(await note.count(),0);assert.equal(requests.filter(r=>r.action==="call").length,0);assert.deepEqual(writes,[]);
});
