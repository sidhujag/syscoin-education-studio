// Real portal and Chromium. All assets and Studio responses stay in this process.
const {before,after,test}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");

const origin="https://studio.example.invalid",email="frank@example.org",name="Frank Lee";
const identity="human-"+"a".repeat(32),now=1800000000;
let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH});});
after(()=>browser?.close());

async function mount(t,width,options={}){
  // A touch viewport still works for WebKit, which disallows mouse wheels in mobile emulation.
  const mobile=width<500&&!(options.wheel&&browser.browserType().name()==="webkit");
  const p=await browser.newPage({viewport:{width,height:width===320?620:760},isMobile:mobile,
    hasTouch:width<500,offline:true,serviceWorkers:"block"});
  p.setDefaultTimeout(4000);
  await p.clock.install({time:new Date(now*1000)});
  const errors=[],posts=[];
  p.on("pageerror",e=>errors.push(e.message));
  p.on("console",m=>{if(m.text().includes(email))errors.push("Email in diagnostic output");});
  t.after(async()=>{await p.close();assert.deepEqual(errors,[]);});
  await p.addInitScript(rejectCopy=>{
    window.savedText=[];
    Object.defineProperty(navigator,"clipboard",{value:{writeText:async value=>{
      if(rejectCopy)throw Error("Clipboard unavailable");
      window.savedText.push(value);
    }}});
  },!!options.rejectCopy);
  const user={role:"owner",email:"owner@example.invalid",briefing:true,expires_at:now+3600,
              fresh_until:now+(options.expired?-1:300)};
  const members=options.noAgents?[]:[
    {id:"coordinator",rank:"coordinator",name:"Aster",role:"Coordinator",sector:"studio"},
    {id:"eng",name:"Ana Cruz",role:"Lead",sector:"engineering",manager_id:"coordinator"},
    {id:"dev",name:"Lee Reed",role:"Developer",sector:"engineering",manager_id:"eng"}];
  const group={id:42,revision:7,title:"Release planning",members:["eng","dev"],people:options.people||[]};
  if(options.archived)group.status={archived:true,reason:"Archived",waiting:[],agreed:0,total:2};
  const f={p,user,group,posts,mode:options.mode,unavailable:false,created:!options.create};
  let sent,reading;
  f.started=new Promise(resolve=>{sent=resolve;});
  f.readbackStarted=new Promise(resolve=>{reading=resolve;});
  await p.route("**/*",async route=>{
    const request=route.request(),url=new URL(request.url());
    try{
      if(url.href==="https://accounts.google.com/gsi/client")
        return route.fulfill({contentType:"text/javascript",body:`
          window.google={accounts:{id:{
            initialize(options){this.options=options;},
            renderButton(host){
              const button=document.createElement("button");
              button.textContent="Confirm synthetic account";
              button.onclick=()=>this.options.callback({credential:"test-confirmation"});
              host.append(button);
            }
          }}};
        `});
      assert.equal(url.origin,origin);
      if(url.pathname!=="/api/studio"){
        assert.match(url.pathname,/^\/(?:[a-z-]+\.(?:js|css|svg)|(?:p01|team)\.png|signin\.html)?$/);
        return route.fulfill({path:path.join(__dirname,"../portal",url.pathname==="/"?"index.html":url.pathname)});
      }
      assert.equal(request.headers()["x-studio-request"],"1");
      const op=url.searchParams.get("op"),ok=json=>route.fulfill({json});
      const fail=status=>route.fulfill({status,json:{error:"Check the current group."}});
      if(request.method()==="GET"){
        if(op==="session")return ok(user);
        if(op==="snapshot")return ok({now,version:5,members,enabled:false,usage:{calls:0,budget:0},activity:[],projects:[],cases:[]});
        if(op==="briefing")return ok({retired:[],items:[],threads:!f.created?[]:[
          {thread:"group:42",title:group.title,created_at:now,preview:"Ready."}]});
        if(op==="conversation"){
          assert.equal(url.searchParams.get("member"),"group:42");
          if(f.holdReadback&&f.peopleCommitted){
            f.holdReadback=false;await new Promise(resolve=>{f.releaseReadback=resolve;reading();});
          }
          const room={...group};
          if(!room.people.length)delete room.people;
          if(!room.members.length&&!room.people)
            room.status={archived:false,concluded:false,reason:"Ready to invite people or add agents.",waiting:[]};
          return f.unavailable?fail(503):ok({thread:"group:42",group:room,items:[]});
        }
      }
      assert.equal(request.method(),"POST");
      assert.equal(request.headers().origin,origin);
      const body=request.postDataJSON();
      if(op==="nonce")return ok({nonce:"test-nonce",client_id:"test-client"});
      if(op==="login"){
        assert.deepEqual(body,{credential:"test-confirmation"});
        user.fresh_until=now+300;
        return ok(user);
      }
      posts.push({op,body});
      if(op==="group"){
        if(body.action==="create_group"){
          assert.equal(f.created,false);f.created=true;
          Object.assign(group,{revision:1,title:body.title,members:body.members});
          return ok({group_id:group.id});
        }
        if(body.action==="remove_group")group.members=group.members.filter(id=>!body.members.includes(id));
        else group.members.push(...body.members);
        group.revision++;
        return ok({group_id:group.id});
      }
      if(op==="group-message"){
        assert.equal(body.group_id,group.id);
        assert.equal(body.revision,group.revision);
        assert.ok(group.members.length||group.people.length);
        return ok({event_id:11,responders:[]});
      }
      assert.equal(op,"channel-people");
      assert.equal(body.group_id,group.id);
      if(f.mode==="deny")return fail(428);
      if(f.mode==="invalid")return fail(400);
      if(f.mode==="conflict"){
        group.revision++;
        group.people.push({id:identity,name:"Rowan Hill"});
        f.mode=null;
        return fail(409);
      }
      if(f.mode==="wait"){
        await new Promise(resolve=>{f.release=resolve;sent();});
        if(f.afterWait)return fail(f.afterWait);
      }
      assert.equal(body.revision,group.revision);
      const id=body.action==="add"?identity:body.id;
      if(body.action==="add")group.people.push({id,name:body.name});
      else group.people=group.people.filter(person=>person.id!==id);
      group.revision++;f.peopleCommitted=true;
      if(f.mode==="lost"||f.mode==="offline"){
        f.unavailable=f.mode==="offline";f.mode=null;
        return route.abort();
      }
      const receipt={id,group_id:group.id,revision:group.revision};
      if(f.mode==="rejoined"){
        group.people.push({id:"human-"+"b".repeat(32),name});
        group.revision++;
      }
      return ok(receipt);
    }catch(error){errors.push(error.message);return route.abort();}
  });
  await p.goto(origin+"/#activity");
  await p.click("#work-history");await p.waitForSelector("#chat-history[open]");
  if(options.create){await p.click("#new-group");return f;}
  await p.click("#conversations button");
  await p.waitForSelector("#manage-group");
  return f;
}

async function open(p){
  await p.click("#manage-group");
  await p.click("#group-humans");
  await p.waitForSelector("#people-form");
}
async function enter(p){
  await p.fill("#people-name",name);
  await p.fill("#people-email",email);
  await p.press("#people-email","Enter");
}
const remove=(p,who=name)=>p.getByRole("button",{name:"Remove "+who,exact:true});
const status=(p,pattern)=>p.locator("#people-status").filter({hasText:pattern}).waitFor();
async function clean(p){
  assert.equal(await p.inputValue("#people-name"),"");
  assert.equal(await p.inputValue("#people-email"),"");
  const visible=await p.evaluate(()=>[location.href,document.body.innerText,sessionStorage,localStorage]);
  assert.ok(!JSON.stringify(visible).includes(email));
}
async function fits(p){
  const overflow=await p.evaluate(()=>{
    const box=document.querySelector("#group-picker").getBoundingClientRect();
    return [box.right-innerWidth,box.bottom-innerHeight,-box.left,-box.top,
      ...["#group-picker","#people-form","#people-list","#group-modes"].map(q=>{
        const item=document.querySelector(q);
        return item.scrollWidth-item.clientWidth;
      })];
  });
  assert.ok(overflow.every(n=>n<=1),JSON.stringify(overflow));
}

for(const width of [320,390,1280]){
  test("Owner grants and revokes access, copies only the Studio URL at "+width,async t=>{
    const {p,posts}=await mount(t,width);
    await open(p);
    await fits(p);
    assert.equal(await p.evaluate(()=>document.activeElement.id),"people-name");
    assert.match(await p.innerText("#people-note"),/email/i);
    await p.keyboard.insertText(name);
    await p.keyboard.press("Tab");
    assert.equal(await p.evaluate(()=>document.activeElement.id),"people-email");
    await p.keyboard.insertText(email);
    await p.keyboard.press("Enter");
    await status(p,/added/);
    await clean(p);await fits(p);
    assert.deepEqual(posts,[{op:"channel-people",body:{action:"add",group_id:42,revision:7,email,name}}]);
    assert.equal(await p.evaluate(()=>document.activeElement.id),"people-copy");
    assert.ok(await p.evaluate(()=>{
      const link=document.querySelector("#people-copy").getBoundingClientRect();
      return link.bottom<=document.querySelector("#people-form").getBoundingClientRect().bottom+1;
    }));
    await p.click("#people-copy");
    assert.deepEqual(await p.evaluate(()=>savedText),[origin+"/"]);
    await p.keyboard.press("Escape");
    await p.waitForSelector("#group-picker",{state:"hidden"});
    await clean(p);
    await open(p);
    await remove(p).click();
    await status(p,/no longer/);
    assert.deepEqual(posts[1],{op:"channel-people",body:{action:"remove",group_id:42,revision:8,id:identity}});
    assert.equal(posts.length,2);
    assert.ok(await p.isHidden("#people-copy"));
    assert.equal(await p.locator("#people-list button").count(),0);
  });
}

for(const width of [320,1280]){
  test("An unconfirmed add refreshes the list without a second write at "+width,async t=>{
    const {p,posts}=await mount(t,width,{mode:"lost"});
    await open(p);await enter(p);
    await status(p,/No confirmation/);
    await clean(p);
    assert.equal(posts.length,1);
    await remove(p).click();
    await status(p,/no longer/);
    assert.deepEqual(posts.map(r=>[r.body.action,r.body.revision]),[["add",7],["remove",8]]);
  });
  test("Stale roster reload and safe recovery after failed confirmation at "+width,async t=>{
    const f=await mount(t,width,{mode:"conflict"}),{p,posts}=f;
    await open(p);await enter(p);
    await status(p,/Membership changed/);
    await clean(p);
    assert.ok(await remove(p,"Rowan Hill").isVisible());
    assert.equal(posts.length,1);
    f.mode="offline";
    await remove(p,"Rowan Hill").click();
    await status(p,/Could not check/);
    assert.ok(await p.isDisabled("#people-add"));
    assert.ok(await p.isDisabled("#group-add"));
    assert.ok(await p.isEnabled("#group-close"));
    assert.equal(posts.length,2);
    await p.click("#group-close");await clean(p);
  });
}

test("Switching back preserves an agent selection and clears unsubmitted email",async t=>{
  const {p,posts}=await mount(t,390);
  await p.click("#manage-group");await p.click("#group-remove");
  await p.check('input[aria-label="Lee Reed"]');
  await p.click("#group-humans");
  await p.fill("#people-name",name);await p.fill("#people-email",email);
  await p.click("#group-remove");
  await clean(p);
  assert.ok(await p.isChecked('input[aria-label="Lee Reed"]'));
  await p.click("#group-save");
  await p.waitForSelector("#group-picker",{state:"hidden"});
  assert.deepEqual(posts.map(r=>[r.op,r.body.action,r.body.members]),[["group","remove_group",["dev"]]]);
  await p.click("#close");
  if(!await p.isVisible("#chat-history[open]"))await p.click("#work-history");
  await p.click("#new-group");
  assert.ok(await p.isHidden("#group-humans"));
  assert.ok(await p.isHidden("#people-form"));
});

for(const expired of [true,false]){
  test("Google confirmation uses only the current channel after "+(expired?"expiry":"428"),async t=>{
    const {p,posts}=await mount(t,390,{expired,mode:"deny",people:[{id:identity,name:"Alex Young"}]});
    await open(p);
    if(!expired)await enter(p);
    await p.waitForSelector("#people-confirm");
    assert.ok(await p.isDisabled("#people-add"));
    assert.equal(posts.length,expired?0:1);
    if(!expired){
      let warning;
      p.once("dialog",d=>{warning=d.message();return d.dismiss();});
      await p.click("#people-confirm");
      assert.match(warning,/Discard unsaved edits and drafts/);
      assert.equal(await p.inputValue("#people-name"),name);
      assert.equal(await p.inputValue("#people-email"),email);
      assert.equal(posts.length,1);
      p.once("dialog",d=>d.accept());
    }
    await p.click("#people-confirm");
    await p.waitForURL(/signin\.html\?confirm=1/);
    assert.equal(new URL(p.url()).hash,"#channel=42");
    assert.ok(!decodeURIComponent(p.url()).includes(email));
    assert.ok(!decodeURIComponent(p.url()).includes(name));
    assert.ok(!(await p.evaluate(()=>JSON.stringify([localStorage,sessionStorage]))).includes(email));
    await p.click("#google button");
    await p.waitForSelector("#people-form");
    await clean(p);
    assert.equal(await p.innerText("#group-title"),"Release planning");
    assert.ok(await remove(p,"Alex Young").isVisible());
    assert.ok(await p.isEnabled("#people-add"));
    assert.equal(posts.length,expired?0:1);
  });
}

test("Long names wrap and keyboard close discards a rejected entry",async t=>{
  const {p,posts}=await mount(t,320,{mode:"invalid",people:[{id:identity,name:"M".repeat(60)}]});
  await open(p);await fits(p);await enter(p);
  await status(p,/distinct display name/);
  await p.keyboard.press("Escape");await clean(p);
  await open(p);await clean(p);
  assert.equal(posts.length,1);
});

test("An archived room cannot grant access",async t=>{
  const {p,posts}=await mount(t,390,{archived:true});
  await open(p);await status(p,/Restore/);
  assert.ok(await p.isDisabled("#people-add"));
  assert.equal(posts.length,0);
});

test("No early receipt or resubmission and a draft waits for audience review",async t=>{
  const f=await mount(t,390,{mode:"wait"}),{p,posts}=f;
  await p.fill("#draft","Please review with the original group.");
  await open(p);await Promise.all([enter(p),f.started]);
  try{
    await status(p,/Updating/);
    assert.ok(await p.isDisabled("#people-add"));
    assert.equal(await p.locator("#people-list button").count(),0);
    await p.keyboard.press("Escape");
    assert.ok(await p.isVisible("#people-form"));
    await p.evaluate(()=>document.querySelector("#people-form").requestSubmit(document.querySelector("#people-add")));
  }finally{f.release();}
  await status(p,/added/);await clean(p);
  await p.keyboard.press("Escape");
  await p.waitForSelector("#audience");
  assert.ok(await p.isDisabled("#post"));
  assert.equal(await p.inputValue("#draft"),"Please review with the original group.");
  assert.equal(posts.length,1);
});

test("A newer grant wins over a late removal receipt",async t=>{
  const {p,posts}=await mount(t,390,{mode:"rejoined",people:[{id:identity,name}]});
  await open(p);await remove(p).click();
  await status(p,/Membership changed again/);
  assert.ok(await remove(p).isVisible());
  assert.doesNotMatch(await p.innerText("#people-status"),/no longer/);
  assert.equal(posts.length,1);
});

test("Clipboard fallback contains only a public link and native close clears both fields",async t=>{
  const {p,posts}=await mount(t,320,{rejectCopy:true,people:[{id:identity,name}]});
  await open(p);
  await p.fill("#people-name","Taylor");
  await p.fill("#people-email",email);
  await p.click("#people-copy");await status(p,/Share https/);
  assert.equal(await p.innerText("#people-status"),"Share "+origin+"/ so they can sign in.");
  await fits(p);
  await p.evaluate(()=>document.querySelector("#group-picker").close());
  await p.waitForFunction(()=>document.querySelector("#people-form").hidden);
  await clean(p);await open(p);await clean(p);
  assert.equal(posts.length,0);
});

for(const width of [320,1280]){
  test("Create a named channel, add a Google account and post with no agent at "+width,async t=>{
    const {p,posts}=await mount(t,width,{create:true,noAgents:width===320});
    assert.match(await p.innerText("#group-start"),/Google/);
    assert.equal(await p.isHidden("#group-find"),width===320);
    assert.equal(await p.isHidden("#group-people"),width===320);
    assert.ok(await p.isDisabled("#group-save"));
    await p.fill("#group-name","   ");
    assert.ok(await p.isDisabled("#group-save"));
    await p.fill("#group-name","Review circle");
    assert.equal(await p.innerText("#group-save"),"Create and add people");
    assert.ok(await p.isEnabled("#group-save"));
    await fits(p);
    await p.press("#group-name","Enter");
    await p.waitForSelector("#people-form");
    assert.equal(await p.innerText("#group-title"),"Review circle");
    assert.deepEqual(posts.map(r=>[r.op,r.body.action,r.body.members,r.body.teams]),
      [["group","create_group",[],[]]]);
    assert.ok(await p.isHidden("#send"));
    assert.ok(await p.isHidden("#group-start"));
    await enter(p);await status(p,/added/);
    await p.keyboard.press("Escape");
    await p.waitForSelector("#send");
    await p.fill("#draft","Can you review this?");
    await p.click("#post");
    await p.locator("#receipt").filter({hasText:"Message saved."}).waitFor();
    assert.deepEqual(posts.map(r=>[r.op,r.body.revision]),
      [["group",undefined],["channel-people",1],["group-message",2]]);
    assert.equal(posts.at(-1).body.body,"Can you review this?");
    assert.ok(!JSON.stringify(posts.at(-1)).includes(email));
  });
}

test("One selected agent still opens the ordinary group editor and chat",async t=>{
  const {p,posts}=await mount(t,390,{create:true});
  await p.fill("#group-name","Quick review");
  await p.check('input[aria-label="Ana Cruz"]');
  assert.equal(await p.innerText("#group-save"),"Create");
  await p.click("#group-save");
  await p.waitForSelector("#manage-group");
  assert.ok(await p.isHidden("#group-picker"));
  assert.ok(await p.isVisible("#send"));
  assert.deepEqual(posts.map(r=>[r.op,r.body.action,r.body.members]),[["group","create_group",["eng"]]]);
  await open(p);
  assert.ok(await p.isEnabled("#people-add"));
});

async function peopleFocus(el){
  return el.evaluate(el=>{
    const r=el.getBoundingClientRect(),pane=el.closest("#people-form")||el.closest("dialog"),b=pane.getBoundingClientRect();
    return {focus:document.activeElement===el,visible:el.matches(":focus-visible"),top:r.top,bottom:r.bottom,paneTop:b.top,paneBottom:b.bottom,
      hit:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))};
  });
}
const visiblePeopleFocus=state=>state.focus&&state.visible&&state.top>=state.paneTop&&state.bottom<=state.paneBottom&&state.hit;
for(const width of [320,1180])for(const action of ["add","remove"])test("Channel People focus · keyboard "+action+" parks on pending access status at "+width,async t=>{
  const f=await mount(t,width,{mode:"wait",people:action==="remove"?[{id:identity,name}]:[]}),{p,posts}=f;
  await p.setViewportSize({width,height:340});await open(p);
  if(action==="add"){await p.fill("#people-name",name);await p.fill("#people-email",email);}
  const trigger=action==="add"?p.locator("#people-add"):remove(p);
  await trigger.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
  await p.keyboard.press("Enter");await f.started;
  const note=p.locator("#people-status");
  try{
    await status(p,/Updating access/);
    const owned=await peopleFocus(note);assert.ok(visiblePeopleFocus(owned),JSON.stringify(owned));
    assert.equal(posts.length,1);f.holdReadback=true;
  }finally{f.release();}
  await f.readbackStarted;
  try{
    await status(p,/Checking current access/);
    const reading=await peopleFocus(note);
    assert.ok(visiblePeopleFocus(reading),JSON.stringify(reading));
    assert.equal(posts.length,1);
  }finally{f.releaseReadback();}
  await status(p,action==="add"?/added/:/no longer has access/);
  const target=p.locator(action==="add"?"#people-copy":"#people-name"),result=await peopleFocus(target);
  assert.ok(visiblePeopleFocus(result),JSON.stringify(result));
  assert.equal(posts.length,1);await clean(p);
});

// A wheel can deliver several deltas after the first offset change. Capture
// the reader's choice after that gesture ends, before releasing the response.
async function wheelReader(p,reader,delta){
 const r=await reader.boundingBox();
 await p.mouse.move(r.x+r.width/2,r.y+r.height/2);
 await reader.evaluate(port=>{
   window.readerWheel=new Promise(resolve=>port.addEventListener("wheel",()=>{
     port.addEventListener("scrollend",()=>resolve(true),{once:true});
   },{once:true,passive:true}));
 });
 await p.mouse.wheel(0,delta);
 await p.waitForFunction(()=>window.readerWheel);
}

for(const width of [320,1180])for(const mode of ["invalid","auth","lost","offline","newer","scroll"])test("Channel People focus · "+mode+" access response retains safe keyboard ownership at "+width,async t=>{
  const f=await mount(t,width,{mode:"wait",wheel:mode==="scroll"}),{p,posts}=f;
  await p.setViewportSize({width,height:340});await open(p);
  await p.fill("#people-name",name);await p.fill("#people-email",email);
  const trigger=p.locator("#people-add"),note=p.locator("#people-status"),panel=p.locator("#people-form");
  await trigger.evaluate(el=>{el.scrollIntoView({block:"center",behavior:"instant"});el.focus({preventScroll:true});});
  await p.keyboard.press("Enter");await f.started;
  let chosen;
  try{
    await status(p,/Updating access/);assert.ok(await note.evaluate(el=>el===document.activeElement));
    if(mode==="invalid")f.afterWait=400;
    else if(mode==="auth")f.afterWait=428;
    else if(["lost","offline"].includes(mode))f.mode=mode;
    else if(mode==="newer"){
      // A new pointer focus on the status after leaving its parking point
      // belongs to the reader, not the original pending operation.
      await p.locator("#group-title").click();assert.ok(await note.evaluate(el=>el!==document.activeElement));
      await note.click();assert.ok(await note.evaluate(el=>el===document.activeElement));
      await p.evaluate(()=>{
        window.peopleReveals=[];const original=Element.prototype.scrollIntoView;
        Element.prototype.scrollIntoView=function(...args){
          if(this.closest("#people-form")||this.id==="group-close")peopleReveals.push(this.id);
          return original.apply(this,args);
        };
      });
    }else{
      await wheelReader(p,panel,-3000);
      await p.waitForFunction(()=>document.querySelector("#people-form").scrollTop===0);
      chosen=await panel.evaluate(el=>el.scrollTop);
      assert.ok(await note.evaluate(el=>el===document.activeElement&&el.getBoundingClientRect().top>=el.closest("form").getBoundingClientRect().bottom));
    }
    assert.equal(posts.length,1);
  }finally{f.release();}
  const pattern={invalid:/distinct display name/,auth:/Confirm with Google/,lost:/No confirmation/,offline:/Could not check/,newer:/added/,scroll:/added/}[mode];
  await status(p,pattern);
  const target=mode==="auth"?p.locator("#people-confirm"):mode==="offline"?p.locator("#group-close"):mode==="newer"?note:
    mode==="scroll"?p.locator("#people-copy"):p.locator("#people-name");
  const after=await peopleFocus(target);
  assert.ok(after.focus,JSON.stringify(after));
  if(mode==="scroll")assert.ok(await panel.evaluate(el=>el.scrollTop)===chosen,JSON.stringify(after));
  else if(mode==="newer"){
    // The current live text can grow naturally. Do not replay the old
    // operation's reveal after the reader deliberately reclaimed this status.
    assert.ok(after.hit,JSON.stringify(after));assert.deepEqual(await p.evaluate(()=>peopleReveals),[]);
  }else assert.ok(visiblePeopleFocus(after),JSON.stringify(after));
  assert.equal(posts.length,1);
  if(mode==="invalid"||mode==="auth")assert.equal(f.group.people.length,0);
  else assert.equal(f.group.people.length,1);
});

async function enlargedPeople(t,width,height,wheel=false){
 const f=await mount(t,width===568?390:width,{mode:"wait",wheel}),{p}=f;
 await p.setViewportSize({width,height});await open(p);
 await p.locator("#group-picker").evaluate(dialog=>{
   const nodes=[dialog,...dialog.querySelectorAll("*")],sizes=nodes.map(el=>[el,parseFloat(getComputedStyle(el).fontSize)]);
   for(const [el,size] of sizes)el.style.setProperty("font-size",size*2+"px","important");
 });
 await p.fill("#people-name",name);await p.keyboard.press("Tab");
 const field=p.locator("#people-email");assert.ok(await field.evaluate(el=>el===document.activeElement));await p.keyboard.insertText(email);
 return Object.assign(f,{field,note:p.locator("#people-status"),copy:p.locator("#people-copy"),pane:p.locator("#people-form")});
}
const enlargedGeometry=el=>el.evaluate(el=>{
 const r=el.getBoundingClientRect(),pane=el.closest("#people-form,#group-form"),b=pane.getBoundingClientRect();
 const left=Math.max(0,r.left,b.left+pane.clientLeft),right=Math.min(innerWidth,r.right,b.left+pane.clientLeft+pane.clientWidth);
 const top=Math.max(r.top,b.top+pane.clientTop,0),bottom=Math.min(r.bottom,b.top+pane.clientTop+pane.clientHeight,innerHeight);
 return {focused:el===document.activeElement,focusVisible:el.matches(":focus-visible"),top:r.top,bottom:r.bottom,height:r.height,
   paneTop:b.top+pane.clientTop,paneBottom:b.top+pane.clientTop+pane.clientHeight,paneHeight:pane.clientHeight,
   overlap:Math.max(0,bottom-top),hit:bottom>top&&right>left&&el.contains(document.elementFromPoint((left+right)/2,(top+bottom)/2)),scroll:pane.scrollTop};
});
const enlargedUsable=g=>g.focused&&g.focusVisible&&g.hit&&(g.height>g.paneHeight||g.top>=g.paneTop&&g.bottom<=g.paneBottom);
for(const [width,height] of [[320,340],[568,300],[320,160]])test("Channel People focus · enlarged email Enter retains reachable status and receipt at "+width+"x"+height,async t=>{
 const f=await enlargedPeople(t,width,height),{p,posts,field,note,copy}=f;
 const before=await enlargedGeometry(field);assert.ok(before.focused&&before.hit&&(before.height>before.paneHeight?before.overlap>=before.paneHeight-1:before.top>=before.paneTop&&before.bottom<=before.paneBottom),JSON.stringify(before));
 await p.keyboard.press("Enter");await f.started;
 let pending,reading;
 try{await status(p,/Updating access/);pending=await enlargedGeometry(note);f.holdReadback=true;assert.equal(posts.length,1);}finally{f.release();}
 await f.readbackStarted;try{await status(p,/Checking current access/);reading=await enlargedGeometry(note);assert.equal(posts.length,1);}finally{f.releaseReadback();}
 await status(p,/added/);const after=await enlargedGeometry(copy);
 assert.equal(posts.length,1);assert.deepEqual(await p.evaluate(()=>savedText),[]);await clean(p);
 assert.ok(enlargedUsable(after),JSON.stringify({before,pending,reading,after}));
 assert.ok([pending,reading].every(enlargedUsable),JSON.stringify({pending,reading}));
 // When the two reader minima cannot fit, the dialog itself must scroll.
 // The receipt must be readable through *all* scrollports, including that one.
 const view=await copy.evaluate(async el=>{
   const d=el.closest("dialog"),{rect,clip,full}=(await import("/ui.js")).elementPlacement(el);
   const center=(Math.max(rect.top,clip.top)+Math.min(rect.bottom,clip.bottom))/2;
   const fills=rect.top<=clip.top&&rect.bottom>=clip.bottom&&rect.left>=clip.left&&rect.right<=clip.right;
   return {offset:d.scrollTop,overflow:d.scrollHeight>d.clientHeight,full,fills,
     hit:el.contains(document.elementFromPoint(rect.x+rect.width/2,center)),top:rect.top,bottom:rect.bottom,clip};
 });
 assert.ok(view.hit&&(view.full||view.fills)&&(view.overflow||view.offset===0),JSON.stringify(view));
 if(height>=300){
   // The header is an independent scrollport only when enlarged text
   // needs it. Keyboard navigation must still reach its Close action.
   for(let i=0;i<12&&await p.evaluate(()=>document.activeElement.id)!=="group-close";i++)await p.keyboard.press("Shift+Tab");
   assert.ok(enlargedUsable(await enlargedGeometry(p.locator("#group-close"))));
 }

});

for(const [width,height] of [[320,340],[568,300]])for(const mode of ["clipped before","wheel pending","newer status","header scroll"])test("Channel People focus · enlarged "+mode+" preserves intent at "+width,async t=>{
 const f=await enlargedPeople(t,width,height,mode==="wheel pending"||mode==="header scroll"),{p,posts,field,note,copy,pane}=f;
 if(mode==="clipped before"){
   await field.evaluate(el=>{const box=el.closest("form"),r=el.getBoundingClientRect(),b=box.getBoundingClientRect();box.scrollTop+=r.top-(b.top+box.clientTop+box.clientHeight-8);});
   const before=await enlargedGeometry(field);assert.ok(before.focused&&before.top<before.paneBottom&&before.bottom>before.paneBottom&&before.overlap<10,JSON.stringify(before));
 }
 const spy=()=>p.evaluate(()=>{
   window.peopleReveals=[];
   const into=Element.prototype.scrollIntoView,by=Element.prototype.scrollBy;
   Element.prototype.scrollIntoView=function(...args){if(this.closest("#people-form"))peopleReveals.push("into:"+this.id);return into.apply(this,args);};
   Element.prototype.scrollBy=function(...args){if(this.id==="people-form")peopleReveals.push("by:"+this.id);return by.apply(this,args);};
 });
 if(mode==="clipped before")await spy();
 await p.keyboard.press("Enter");await f.started;
 let headerScroll;
 try{
   await status(p,/Updating access/);assert.ok(await note.evaluate(el=>el===document.activeElement));
   if(mode==="wheel pending"){
     assert.ok(enlargedUsable(await enlargedGeometry(note)));await wheelReader(p,pane,-3000);
     await p.waitForFunction(()=>document.querySelector("#people-form").scrollTop===0);await spy();
   }else if(mode==="newer status"){
     await p.locator("#group-title").click();assert.ok(await note.evaluate(el=>el!==document.activeElement));await note.click();assert.ok(await note.evaluate(el=>el===document.activeElement));await spy();
   }else if(mode==="header scroll"){
     const header=p.locator("#group-form");assert.ok(await header.evaluate(e=>e.scrollHeight>e.clientHeight+10));
     await wheelReader(p,header,3000);await p.waitForFunction(()=>document.querySelector("#group-form").scrollTop>10);
     headerScroll=await header.evaluate(e=>e.scrollTop);
   }
   f.holdReadback=true;assert.equal(posts.length,1);
 }finally{f.release();}
 await f.readbackStarted;try{await status(p,/Checking current access/);}finally{f.releaseReadback();}
 await status(p,/added/);
 const target=mode==="newer status"?note:copy,after=await enlargedGeometry(target);assert.ok(after.focused,JSON.stringify(after));
 if(mode==="header scroll"){
   assert.ok(enlargedUsable(after),JSON.stringify(after));assert.equal(await p.locator("#group-form").evaluate(e=>e.scrollTop),headerScroll);
 }else{
   assert.deepEqual(await p.evaluate(()=>peopleReveals),[]);
   if(mode==="wheel pending")assert.equal(await pane.evaluate(e=>e.scrollTop),0);
 }
 assert.equal(posts.length,1);assert.deepEqual(await p.evaluate(()=>savedText),[]);await clean(p);
});
