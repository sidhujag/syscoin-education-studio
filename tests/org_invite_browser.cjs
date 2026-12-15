// Local, intercepted room API with a synthetic microphone and in-memory audio.
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");

let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH,args:["--mute-audio"]});});
after(async()=>browser?.close());
const button=(page,name)=>page.getByRole("button",{name,exact:true});
const writes=page=>page.evaluate(()=>f.writes);
const listening=page=>page.waitForFunction(()=>f.track.enabled && !!f.port?.onmessage);
const say=(page,body)=>page.evaluate(body=>f.say(body),body);

async function setup(t,options={}) {
  const page=await browser.newPage({serviceWorkers:"block",viewport:{width:390,height:844}});
  const errors=[];
  page.on("pageerror",e=>errors.push(e.message));
  t.after(async()=>{await page.close();assert.deepEqual(errors,[]);});
  page.setDefaultTimeout(4000);
  const origin="http://localhost:39537/";
  const files=["organization.css","org-room.css","org-listen.css","org-portraits.js","org-listen.js","org-huddle.js","org-room.js"];
  await page.route("**/*",route=>{
    const url=route.request().url();
    if (url===origin) return route.fulfill({contentType:"text/html; charset=utf-8",body:
      '<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">'+
      files.map(f=>f.endsWith(".css") ? '<link rel="stylesheet" href="'+f+'">' : '<script src="'+f+'"></script>').join("")+
      '<main class="shell"><div id="room"></div></main>'});
    const file=files.find(f=>url===origin+f);
    if (file) return route.fulfill({path:path.join(__dirname,"../web",file)});
    errors.push("Unexpected request "+url);
    return route.abort();
  });
  await page.goto(origin);
  await page.evaluate(async opt=>{
    const f=window.f={writes:[],plays:[],starts:0,clips:0};
    Object.defineProperty(navigator,"mediaDevices",{value:{getUserMedia:async()=>{
      f.starts++;
      f.track={kind:"audio",enabled:true,readyState:"live",stop(){this.readyState="ended";}};
      return {getTracks:()=>[f.track]};
    }}});
    window.MediaStream=class {};
    window.AudioContext=class {
      sampleRate=16000;
      audioWorklet={addModule:async()=>{}};
      async resume(){this.state="running";}
      async close(){this.state="closed";}
      createMediaStreamSource(){return {connect(){},disconnect(){}};}
    };
    window.AudioWorkletNode=class {
      constructor(){this.port=f.port={close(){}};}
      disconnect(){}
    };
    window.Audio=class {
      async play(){f.audio=this;f.plays.push(this.src);}
      pause(){}
      load(){}
      removeAttribute(){this.src="";}
    };
    f.say=text=>{
      f.body=text;
      const post=f.port.onmessage;
      post({data:new Int16Array(16000).fill(5500).buffer});
      post({data:new Int16Array(24000).buffer});
    };
    const members=[
      {id:"coordinator",rank:"coordinator",sector:"studio",name:"Aster Venn",role:"Coordinator"},
      {id:"keiko",rank:"staff",sector:"engineering",name:"Keiko Tann",role:"Editor"},
      {id:"marketing",rank:"manager",sector:"marketing",name:"Romi Tejada",role:"Marketing lead"},
      {id:"other",rank:"staff",sector:"marketing",name:"Ollie West",role:"Writer"}
    ];
    if (opt.duplicate) members[3].name="Keiko West";
    const fresh=()=>({id:23,version:8,members:[{id:"coordinator",mode:"voice"}],messages:[]});
    const items=[{id:1,member_id:"coordinator",question:"Private first turn",answer:"Private reply",status:"answered"}];
    f.room=opt.team ? fresh() : null;
    if (opt.team) f.room.members.push({id:"other",mode:"chat"});
    const request=async route=>{
      if (route==="/organization/room" && f.holdRead) {
        f.holdRead=false;
        await new Promise(resolve=>{f.releaseRead=resolve;});
      }
      if (route==="/organization/room") return structuredClone({
        enabled:false,can_listen:true,can_ask:true,items,huddle:f.room
      });
      if (route!=="/organization/transcribe") throw Error(route);
      f.clips++;
      return {text:f.body};
    };
    const act=async(payload,options)=>{
      const {action,member_id,body,huddle_id}=payload;
      const request_id=crypto.randomUUID();
      f.writes.push(payload);
      options.onRequestId?.(request_id);
      if (action==="voice_invite") {
        if (opt.clarify) return {handled:true,huddle_id:0,members:[],message:"Please use the full name."};
        if (opt.ordinary) {
          if (opt.change) {
            f.room.version++;
            f.room.members.push({id:"marketing",mode:"voice"});
            await f.update();
          }
          return {handled:false};
        }
        const guests=(opt.duplicate ? [members[1],members[3]] : opt.keikoOnly ? [members[1]] :
          members.slice(opt.team ? 2 : 1,3)).map(({id,name})=>({id,name}));
        const room=f.room ||= fresh();
        room.version++;
        room.members.push(...guests.map(g=>({id:g.id,mode:"voice"})));
        const receipt={ok:true,handled:true,version:room.version,huddle_id:room.id,members:guests,
          roster:room.members.map(m=>m.id),message:guests.map(g=>g.name).join(" and ")+" joined."};
        if (opt.mismatch==="mode") room.members.at(-1).mode="chat";
        if (opt.mismatch==="version") room.version++;
        if (opt.mismatch==="room") room.id++;
        if (opt.mismatch==="extra") {
          room.members.push({id:"other",mode:"voice"});
          receipt.roster.push("other");
        }
        await f.update();
        if (opt.delay) await new Promise(resolve=>{f.release=resolve;});
        if (opt.holdRead) f.holdRead=true;
        return receipt;
      }
      if (action==="post_huddle" && opt.keikoOnly) return {message_id:1,huddle_id};
      if (action!=="ask") throw Error("Unwanted open floor");
      const id=items.length+1;
      items.unshift({id,request_id,member_id,question:body,answer:"Ready.",status:"answered",huddle_id,floor_id:payload.floor_id??null});
      await f.update();
      return {ok:true,item_id:id,huddle_id};
    };
    const view=StudioRoom.mount(document.querySelector("#room"),{request,act,select(){}});
    f.update=()=>view.update({members,config:{enabled:false}},"coordinator");
    await f.update();
  },options);
  if (options.team) {
    await button(page,"Join team room").click();
    if (options.draft) await page.locator(".or-question:visible").fill(options.draft);
  } else await page.locator(".or-question:visible").fill("Keep this draft private");
  await button(page,options.team ? "Start group call" : "Call Aster").click();
  if (options.off) await button(page,"Spoken invitations on").click();
  await page.locator(".ol-permission input").check();
  await button(page,"Start voice call").click();
  await listening(page);
  return page;
}

const command="Aster, bring Keiko and the marketing lead into this call";
for (const team of [false,true]) test((team ? "Team" : "Private")+" invites, verifies the audience and keeps one microphone for a named reply",async t=>{
  const p=await setup(t,{team,delay:true});
  const body=team ? "Invite Romi to this call" : command;
  await say(p,body);
  await p.waitForFunction(()=>!!f.release);
  assert.deepEqual(await p.evaluate(()=>[f.track.enabled,f.clips,f.starts]),[false,1,1]);
  await p.evaluate(()=>f.release());
  await listening(p);
  const scope=team ? {huddle_id:23,version:8} : {member_id:"coordinator",huddle_id:0};
  assert.deepEqual(await writes(p),[{action:"voice_invite",...scope,body}]);
  assert.doesNotMatch(await p.locator("#room").innerText(),/Private first turn|Private reply|Keep this draft private/);
  const question=team ? "Romi can you hear me?" : "Keiko, what's next?";
  await say(p,question);
  await p.waitForFunction(()=>!!f.audio?.onended);
  assert.deepEqual((await writes(p)).slice(1),[
    {action:"ask",version:9,huddle_id:23,member_id:team ? "marketing" : "keiko",body:question}]);
  assert.deepEqual(await p.evaluate(()=>f.plays),["/api/private/organization/voice?item=2"]);
  await p.evaluate(()=>f.audio.onended());
  await listening(p);
  await button(p,"End call").click();
  assert.deepEqual(await p.evaluate(()=>[f.starts,f.clips,f.track.readyState]),[1,2,"ended"]);
  if (!team) {
    await button(p,"Private").click();
    assert.equal(await p.locator(".or-question:visible").inputValue(),"Keep this draft private");
  }
});

test("Clarification keeps the call private without a model request",async t=>{
  const p=await setup(t,{clarify:true});
  await say(p,"Invite Sam");
  await p.getByText("Please use the full name.").waitFor();
  await listening(p);
  assert.equal((await writes(p)).length,1);
  assert.equal(await p.locator(".or-private-pane").isVisible(),true);
});

for (const [opt,body,actions] of [
  [{off:true},command,["ask"]],
  [{ordinary:true},"Bring Keiko a summary",["voice_invite","ask"]],
  [{},"Can you bring up the release notes?",["ask"]],
  [{},"Who handled the invitation yesterday?",["ask"]]
]) test("Exactly one ordinary ask for "+body,async t=>{
  const p=await setup(t,opt);
  await say(p,body);
  await p.waitForFunction(()=>f.plays.length===1);
  assert.deepEqual((await writes(p)).map(p=>p.action),actions);
});

for (const mismatch of ["mode","version","room","extra"]) test("Do not resume with an unexpected "+mismatch,async t=>{
  const p=await setup(t,{mismatch});
  await say(p,command);
  await p.waitForFunction(()=>f.track.readyState==="ended");
  assert.deepEqual(await p.evaluate(()=>[f.clips,f.starts,f.writes.length,f.plays.length]),[1,1,1,0]);
});

test("End call during the roster request discards the late handoff",async t=>{
  const p=await setup(t,{team:true,delay:true});
  await say(p,"Invite Romi");
  await p.waitForFunction(()=>!!f.release);
  await button(p,"End call").click();
  await p.evaluate(()=>f.release());
  await p.waitForFunction(()=>f.track.readyState==="ended");
  assert.deepEqual(await p.evaluate(()=>[f.starts,f.clips,f.plays.length]),[1,1,0]);
});

test("An unrelated roster change cannot receive a fallback question",async t=>{
  const p=await setup(t,{team:true,ordinary:true,change:true});
  await say(p,"Bring Keiko a summary");
  await p.waitForFunction(()=>f.track.readyState==="ended");
  assert.deepEqual((await writes(p)).map(w=>w.action),["voice_invite"]);
  assert.deepEqual(await p.evaluate(()=>f.plays),[]);
});

test("Spanish invitation and addressed reply use the new member’s voice",async t=>{
  const p=await setup(t,{team:true});
  await say(p,"Oye Áster, ¿puedes invitar a Romi a esta reunión?");
  await listening(p);
  await say(p,"Romi Tejada, ¿cómo estás?");
  await p.waitForFunction(()=>f.plays.length===1);
  assert.deepEqual((await writes(p)).map(w=>[w.action,w.member_id]),[
    ["voice_invite",undefined],["ask","marketing"]]);
});

for (const body of [
  "Keiko should we check the build again?",
  "Hey, Keiko, our build is 53X. Which check would you run first?",
  "Keiko. Our build is 53X. Which check would you run first?",
  "Keiko our build is 53X which check would you run first include the build code",
  "Keiko tienes una idea para el código 53X?"
]) test("One named voice reply after invitation · "+body,async t=>{
  const p=await setup(t,{keikoOnly:true});
  await say(p,"Aster, bring Keiko into this call.");
  await listening(p);
  await say(p,body);
  await p.waitForFunction(()=>!!f.audio?.onended);
  assert.deepEqual((await writes(p)).slice(1),[
    {action:"ask",version:9,huddle_id:23,member_id:"keiko",body}]);
  await p.getByText("Keiko Tann is replying",{exact:true}).waitFor();
  await p.evaluate(()=>f.audio.onended());
  await listening(p);
  assert.deepEqual(await p.evaluate(()=>[f.writes.length,f.plays,f.starts,f.clips]),
    [2,["/api/private/organization/voice?item=2"],1,2]);
});

for (const body of [
  "Keiko and Aster, should we run the check?",
  "Keiko will run the checks later. What do you think, everyone?"
]) test("An explicit group question stays on the open floor · "+body,async t=>{
  const p=await setup(t,{keikoOnly:true});
  await say(p,"Aster, bring Keiko into this call.");
  await listening(p);
  await say(p,body);
  await p.waitForFunction(()=>!!f.audio?.onended);
  assert.equal((await writes(p))[1].action,"post_huddle");
  await p.evaluate(()=>f.audio.onended());
  await p.waitForFunction(()=>f.plays.length===2);
  await p.evaluate(()=>f.audio.onended());
  await listening(p);
  assert.deepEqual((await writes(p)).slice(2).map(w=>[w.member_id,w.floor_id]),
    [["coordinator",1],["keiko",1]]);
});

test("End call while verifying an invite keeps the old draft behind the audience check",async t=>{
  const draft="For Aster and Ollie only.";
  const p=await setup(t,{team:true,holdRead:true,keikoOnly:true,draft});
  await say(p,"Aster, bring Keiko into this call.");
  await p.waitForFunction(()=>!!f.releaseRead);
  await button(p,"End call").click();
  const field=p.getByRole("textbox",{name:"Message to room"});
  assert.equal(await field.inputValue(),draft);
  assert.equal(await field.isDisabled(),true);
  for (const action of ["Start group call","Ask room","Post to room"])
    assert.equal(await button(p,action).isDisabled(),true,action);
  await p.evaluate(()=>f.releaseRead());
  await p.locator(".or-seats").getByText("Keiko Tann").waitFor();
  assert.equal(await field.isEnabled(),true);
  assert.equal(await button(p,"Start group call").isEnabled(),true);
  for (const action of ["Post to room","Ask room"]) {
    let message;
    p.once("dialog",d=>{message=d.message();return d.dismiss();});
    await button(p,action).click();
    assert.match(message,/Keiko Tann/);
    assert.equal(await field.inputValue(),draft);
  }
  assert.deepEqual((await writes(p)).map(w=>w.action),["voice_invite"]);
});

for (const duplicate of [true,false]) test(duplicate ? "Ambiguous name waits for a full name" :
    "An absent addressee is not a request to broadcast",async t=>{
  const p=await setup(t,{duplicate,keikoOnly:true});
  await say(p,duplicate ? "Invite Keiko Tann and Keiko West" : "Aster, bring Keiko into this call.");
  await listening(p);
  await say(p,duplicate ? "Keiko, which check would you run?" : "Romi, can you hear me?");
  await p.waitForFunction(()=>f.writes.length>1 || f.track.enabled);
  assert.deepEqual((await writes(p)).map(w=>w.action),["voice_invite"]);
  assert.deepEqual(await p.evaluate(()=>f.plays),[]);
  assert.match(await p.locator(".ol-status:visible").innerText(),duplicate ? /full name/i : /not in this room/i);
  await say(p,"Keiko Tann, which check would you run?");
  await p.waitForFunction(()=>!!f.audio?.onended);
  assert.deepEqual((await writes(p)).slice(1).map(w=>[w.action,w.member_id]),[["ask","keiko"]]);
});

test("A name alone after an unclear invitation never becomes a paid private question",async t=>{
  const p=await setup(t,{clarify:true});
  await say(p,"Invite Sam");
  await listening(p);
  await say(p,"Keiko Tann");
  await p.waitForFunction(()=>f.writes.length>1 || f.track.enabled);
  assert.deepEqual((await writes(p)).map(w=>w.action),["voice_invite"]);
  assert.match(await p.locator(".ol-status:visible").innerText(),/invite/i);
});
