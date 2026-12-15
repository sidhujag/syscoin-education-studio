// Real Standup controls, synthetic members and a memory-only Studio.
// Intercept every request. No microphone, speech provider or meeting is used.
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");

let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH,args:["--mute-audio"]});});
after(async()=>browser?.close());

async function fixture(t,config={}) {
  const p=await browser.newPage({serviceWorkers:"block",viewport:{width:config.width||1100,height:840}});
  const errors=[];
  t.after(async()=>{await p.close();assert.deepEqual(errors,[]);});
  p.on("pageerror",e=>errors.push(e.message));
  p.on("dialog",d=>d.accept());
  p.setDefaultTimeout(4000);
  const origin="http://localhost:39537";
  const assets=["organization.css","org-room.css","org-listen.css","org-portraits.js","org-listen.js",
    "org-huddle.js","org-room.js"];
  await p.route("**/*",route=>{
    const url=route.request().url();
    if (url===origin+"/") return route.fulfill({contentType:"text/html; charset=utf-8",body:
      '<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">'+
      assets.map(f=>f.endsWith(".css") ? '<link rel="stylesheet" href="/'+f+'">' : '<script src="/'+f+'"></script>').join("")+
      '<main class="shell"><div id="room"></div></main>'});
    const file=assets.find(f=>url===origin+"/"+f);
    if (file) return route.fulfill({path:path.join(__dirname,"../web",file)});
    errors.push("Unexpected request "+url);
    return route.abort();
  });
  await p.addInitScript(()=>{
    const f=window.f={tracks:[],plays:[],writes:[],clips:0};
    Object.defineProperty(navigator,"mediaDevices",{value:{getUserMedia:async()=>{
      const track={kind:"audio",enabled:true,readyState:"live",stop(){this.readyState="ended";}};
      f.tracks.push(track);
      return {getTracks:()=>[track]};
    }}});
    window.MediaStream=class {};
    window.AudioContext=class {
      constructor(){this.sampleRate=16000;this.audioWorklet={addModule:async()=>{}};}
      async resume(){this.state="running";}
      async close(){this.state="closed";}
      createMediaStreamSource(){return {connect(){},disconnect(){}};}
    };
    window.AudioWorkletNode=class {
      constructor(){this.port=f.port={close(){}};}
      disconnect(){}
    };
    f.say=()=>{
      // A second of synthetic sound, then enough silence to end a voice turn.
      for(let i=0;i<350;i++) {
        const frame=new Int16Array(128);
        if(i<125) for(let j=0;j<128;j++) frame[j]=j%32<16 ? 5100 : -5100;
        f.port.onmessage?.({data:frame.buffer});
      }
    };
    window.Audio=class {
      async play(){
        if(this.src.startsWith("data:")) return;
        f.plays.push(this.src);
        f.audio=this;
        this.onplaying?.();
      }
      pause(){this.paused=true;}
      load(){}
      removeAttribute(){this.src="";}
    };
  });
  await p.goto(origin);
  await p.evaluate(async config=>{
    const at=1797448000;
    const members=[
      {id:"coordinator",rank:"coordinator",sector:"studio",name:"Aster Venn",role:"Studio coordinator"},
      {id:"engineering",parent_id:"coordinator",rank:"manager",sector:"engineering",name:"Mika Soren",role:"Engineering manager"},
      {id:"marketing",parent_id:"coordinator",rank:"manager",sector:"marketing",name:"Romi Lee",role:"Marketing manager"}
    ];
    const items=f.items=[{id:10,member_id:"coordinator",status:"answered",at,question:"Private question",answer:"Private reply"}];
    let next=40;
    f.open=()=>({id:++next,version:7,messages:[],members:[]});
    f.huddle=null;
    if(config.join) {
      f.huddle=f.open();
      f.huddle.members=config.seats || [{id:"coordinator",mode:"voice"}];
      f.huddle.messages.push({id:1,member_id:"owner",body:"For the team",at});
    }
    f.selected="coordinator";
    const request=async route=>{
      if(route==="/organization/room") return structuredClone({
        enabled:false,can_listen:true,can_ask:true,items,huddle:f.huddle
      });
      if(route!=="/organization/transcribe") throw Error("Unexpected route "+route);
      f.clips++;
      if(config.hold) await new Promise(resolve=>{f.release=resolve;});
      return {text:"From the microphone"};
    };
    const act=async(payload,opts)=>{
      f.writes.push(payload);
      const {action,member_id,body,mode,floor_id}=payload;
      const h=f.huddle;
      const result={ok:true};
      if(action==="open_huddle") {
        f.huddle ||= f.open();
        result.huddle_id=f.huddle.id;
      } else {
        if(!h || h.id!==payload.huddle_id) throw Error("Wrong room");
        if(h.version!==payload.version) throw Error("The room changed.");
        if(action==="close_huddle") f.huddle=null;
        else if(action==="invite_huddle" || action==="remove_huddle") {
          h.version++;
          h.members=h.members.filter(m=>m.id!==member_id);
          if(action==="invite_huddle") h.members.push({id:member_id,mode});
          if(config.slowInvite) {
            await new Promise(resolve=>{f.release=resolve;});
            return {...result,version:h.version};
          }
        } else if(action==="post_huddle") {
          result.message_id=h.messages.length+1;
          result.huddle_id=h.id;
          h.messages.push({id:result.message_id,member_id:"owner",body,at});
        } else if(action==="ask") {
          if(!h.members.some(m=>m.id===member_id)) throw Error("Not in this room");
          const latest=h.messages.findLast(m=>m.member_id==="owner");
          if(latest?.id!==floor_id || latest.body!==body)
            throw Error("Question did not match this floor");
          const request_id=crypto.randomUUID(),id=items[0].id+1;
          opts?.onRequestId?.(request_id,()=>{});
          result.item_id=id;
          result.huddle_id=h.id;
          result.floor_id=floor_id;
          const passed=config.pass===member_id;
          const answer=passed ? "" : "Shared reply "+id;
          const item={id,request_id,member_id,question:body,status:"answered",answer,at,huddle_id:h.id,
            floor_id,passed,issue:passed ? "Passed" : ""};
          if(config.mismatch==="request_id") item.request_id=crypto.randomUUID();
          else if(config.mismatch==="replay") result.replayed=true;
          else if(config.mismatch) item[config.mismatch]++;
          items.unshift(item);
          if(!passed) h.messages.push({id:h.messages.length+1,item_id:id,floor_id,member_id,body:answer,at});
        } else throw Error("Unexpected action "+action);
      }
      if(action==="open_huddle" && config.cold) {
        await new Promise(resolve=>{f.release=resolve;});
      } else await f.update();
      return result;
    };
    const view=StudioRoom.mount(document.querySelector("#room"),{request,act,select(){},onSpeaker:id=>f.selected=id});
    f.update=()=>view.update({members,config:{enabled:false}},f.selected);
    await f.update();
  },config);
  return p;
}

const button=(p,name)=>p.getByRole("button",{name,exact:true});
const draft=p=>p.locator(".or-question:visible");
const writes=p=>p.evaluate(()=>f.writes);
const call=p=>button(p,"Start group call");
async function start(p) {
  await button(p,"Join team room").click();
  await call(p).click();
  await p.locator(".ol-listen input[type=checkbox]").check();
  await button(p,"Start voice call").click();
  await p.waitForFunction(()=>f.tracks.some(t=>t.readyState==="live") && f.port?.onmessage);
}

test("One click stops the private mic and opens a room even when the roster read lags the write",async t=>{
  const p=await fixture(t,{cold:true});
  await button(p,"Call Aster").click();
  await p.locator(".ol-listen input[type=checkbox]").check();
  await button(p,"Start voice call").click();
  await p.waitForFunction(()=>f.port?.onmessage);
  await button(p,"Open team room").click();
  await p.waitForFunction(()=>!!f.release);
  assert.equal(await p.evaluate(()=>f.tracks[0].readyState),"ended");
  await p.evaluate(()=>{f.say();f.release();});
  await button(p,"Invite to voice").waitFor();
  assert.deepEqual((await writes(p)).map(w=>w.action),["open_huddle"]);
  assert.equal(await p.evaluate(()=>f.clips),0);
});

test("Withdrawing a spoken reply stops playback and a late completion cannot advance to the next speaker",async t=>{
  const p=await fixture(t,{join:true,seats:[{id:"coordinator",mode:"voice"},{id:"engineering",mode:"voice"}]});
  await start(p);
  await p.evaluate(()=>f.say());
  await p.waitForFunction(()=>!!f.audio?.onended);
  await p.evaluate(async()=>{
    const late=f.audio.onended;
    Object.assign(f.items[0],{status:"withheld",answer:""});
    f.huddle.messages.at(-1).body="On hold";
    await f.update();
    late();
  });
  await call(p).waitFor();
  assert.deepEqual(await p.evaluate(()=>[f.audio.paused,f.audio.src,f.tracks[0].readyState,f.plays.length]),[true,"","ended",1]);
  assert.deepEqual((await writes(p)).filter(w=>w.action==="ask").map(w=>w.member_id),["coordinator"]);
});

test("Private text and a team draft each stay with their own conversation",async t=>{
  const p=await fixture(t,{width:390});
  await draft(p).fill("Private draft");
  await p.getByText("Private reply",{exact:true}).waitFor();
  await button(p,"Open team room").click();
  await p.getByText("Only you are here",{exact:true}).waitFor();
  await button(p,"Invite to voice").click();
  await call(p).waitFor();
  assert.equal(await draft(p).inputValue(),"");
  assert.doesNotMatch(await p.locator("#room").innerText(),/Private question|Private reply/);
  await draft(p).fill("Shared draft");
  await button(p,"Private").click();
  await p.getByText("Private reply",{exact:true}).waitFor();
  assert.equal(await draft(p).inputValue(),"Private draft");
  await button(p,"Join team room").click();
  await call(p).waitFor();
  assert.equal(await draft(p).inputValue(),"Shared draft");
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual((await writes(p)).map(w=>w.action),["open_huddle","invite_huddle"]);
});

test("New text waits for the invited audience even when the general update arrives first",async t=>{
  const p=await fixture(t,{slowInvite:true});
  await button(p,"Open team room").click();
  await button(p,"Invite to chat").click();
  await p.waitForFunction(()=>typeof f.release==="function");
  assert.equal(await draft(p).isDisabled(),true);
  await p.evaluate(()=>f.release());
  await draft(p).fill("Ready to begin?");
  await button(p,"Switch to voice").waitFor();
  p.removeAllListeners("dialog");
  await button(p,"Ask room").click();
  await p.waitForFunction(()=>f.writes.some(w=>w.action==="ask"));
  const log=await writes(p);
  assert.deepEqual(log.map(w=>w.action),["open_huddle","invite_huddle","post_huddle","ask"]);
  assert.equal(log.at(-1).version,log[1].version+1);
});

test("Invitation, membership changes and a room comment do not ask a model",async t=>{
  const p=await fixture(t);
  await button(p,"Open team room").click();
  await button(p,"Invite to chat").click();
  await button(p,"Switch to voice").waitFor();
  assert.match(await p.locator(".or-huddle").innerText(),/Switch a member to voice/);
  assert.equal(await call(p).isVisible(),false);
  await draft(p).fill("An update without a question");
  await button(p,"Post to room").click();
  await p.getByText("An update without a question",{exact:true}).first().waitFor();
  await button(p,"Switch to voice").click();
  await call(p).waitFor();
  await button(p,"Switch to chat").click();
  await button(p,"Switch to voice").waitFor();
  assert.equal(await call(p).isVisible(),false);
  await button(p,"Remove").click();
  await button(p,"Invite to voice").waitFor();
  await button(p,"Close room").click();
  await button(p,"Open team room").waitFor();
  const log=await writes(p);
  assert.deepEqual(log.map(w=>w.action),["open_huddle","invite_huddle","post_huddle","invite_huddle",
    "invite_huddle","remove_huddle","close_huddle"]);
  assert.ok(log.slice(1).every(w=>w.huddle_id===41));
  assert.deepEqual(log.filter(w=>w.mode).map(w=>w.mode),["chat","voice","chat"]);
  assert.equal(log[2].body,"An update without a question");
  assert.deepEqual(await p.evaluate(()=>[f.tracks.length,f.plays.length]),[0,0]);
});

test("A text question gives each member a turn on one floor and stays silent",async t=>{
  const p=await fixture(t,{join:true});
  await button(p,"Join team room").click();
  await p.locator('.or-member[data-member="engineering"]').click();
  await button(p,"Invite to chat").click();
  await p.getByRole("textbox",{name:"Message to room"}).fill("How is the release?");
  await button(p,"Ask room").evaluate(b=>b.click());
  assert.deepEqual((await writes(p)).map(w=>w.action),["invite_huddle"]);
  await button(p,"Ask room").click();
  await p.getByText("Shared reply 12",{exact:true}).first().waitFor();
  const log=await writes(p);
  assert.deepEqual(log.map(w=>w.action),["invite_huddle","post_huddle","ask","ask"]);
  assert.equal(log[0].member_id,"engineering");
  assert.deepEqual(log.slice(2).map(w=>w.member_id).sort(),["coordinator","engineering"]);
  assert.ok(log.every(w=>w.huddle_id===41));
  assert.ok(log.slice(1).every(w=>w.body==="How is the release?"));
  assert.ok(log.slice(1).every(w=>w.version===8));
  assert.ok(log.slice(2).every(w=>w.floor_id===2));
  assert.deepEqual(await p.evaluate(()=>f.plays),[]);
  await draft(p).fill("Does anyone have a blocker?");
  await button(p,"Ask room").click();
  await p.getByText("Shared reply 14",{exact:true}).first().waitFor();
  const speakers=(await writes(p)).filter(w=>w.action==="ask").map(w=>w.member_id);
  assert.deepEqual(speakers.slice(2),speakers.slice(0,2).reverse());
});

for (const action of ["Post to room","Ask room"]) {
  test(action+" confirms a changed roster before sharing a draft",async t=>{
    const p=await fixture(t,{join:true});
    await button(p,"Join team room").click();
    await draft(p).fill("Draft for Aster");
    await button(p,"Private").click();
    await p.evaluate(async()=>{
      f.huddle.members.push({id:"engineering",mode:"chat"});
      f.huddle.version++;
      await f.update();
    });
    await button(p,"Join team room").click();
    p.removeAllListeners("dialog");
    let question;
    p.once("dialog",d=>{question=d.message();return d.dismiss();});
    await button(p,action).click();
    assert.match(question,/Mika Soren/);
    assert.deepEqual(await writes(p),[]);
    assert.equal(await draft(p).inputValue(),"Draft for Aster");
    p.once("dialog",d=>d.accept());
    await button(p,action).click();
    await p.waitForFunction(n=>f.writes.length===n,action==="Ask room"?3:1);
    assert.ok((await writes(p)).every(w=>w.version===8));
  });
}

test("The mic controls replace the composer during a call and restore its unsent draft",async t=>{
  const p=await fixture(t,{join:true,width:390});
  await button(p,"Join team room").click();
  await draft(p).fill("Review before sending");
  await call(p).click();
  await p.locator(".ol-listen input[type=checkbox]").check();
  await button(p,"Start voice call").click();
  const end=button(p,"End call");
  await end.waitFor();
  assert.equal(await draft(p).count(),0);
  assert.equal(await button(p,"Ask room").isVisible(),false);
  assert.ok(await end.evaluate(node=>node.getBoundingClientRect().bottom<=innerHeight));
  await end.click();
  assert.equal(await draft(p).inputValue(),"Review before sending");
  assert.deepEqual(await writes(p),[]);
});

test("Voice turns are scoped to the correct member and room",async t=>{
  const p=await fixture(t,{join:true});
  await start(p);
  await p.evaluate(()=>f.say());
  await p.waitForFunction(()=>f.plays.length===1);
  await button(p,"End call").click();
  assert.deepEqual(await writes(p),[
    {action:"post_huddle",huddle_id:41,version:7,body:"From the microphone"},
    {action:"ask",huddle_id:41,version:7,member_id:"coordinator",body:"From the microphone",floor_id:2}
  ]);
  assert.deepEqual(await p.evaluate(()=>f.plays),["/api/private/organization/voice?item=11"]);
});

test("A pass does not block the next speaker and chat-only replies never play",async t=>{
  const seats=[{id:"coordinator",mode:"voice"},{id:"engineering",mode:"chat"},{id:"marketing",mode:"voice"}];
  const p=await fixture(t,{join:true,seats,pass:"coordinator"});
  await start(p);
  await p.evaluate(()=>f.say());
  await p.waitForFunction(()=>f.plays.length===1);
  await p.evaluate(()=>f.audio.onended());
  await p.waitForFunction(()=>f.writes.length===4 && f.tracks.some(t=>t.enabled && t.readyState==="live"));
  await button(p,"End call").click();
  const asks=(await writes(p)).slice(1);
  assert.deepEqual(asks.map(w=>w.member_id).sort(),["coordinator","engineering","marketing"]);
  assert.ok(asks.every(w=>w.floor_id===2 && w.huddle_id===41));
  const messages=await p.evaluate(()=>f.huddle.messages.filter(m=>m.item_id));
  assert.deepEqual(messages.map(m=>m.member_id).sort(),["engineering","marketing"]);
  const voice=messages.find(m=>m.member_id==="marketing");
  assert.deepEqual(await p.evaluate(()=>f.plays),["/api/private/organization/voice?item="+voice.item_id]);
});

for(const mismatch of ["huddle_id","floor_id","request_id","replay"]) {
  test("Reject a stale voice receipt for "+mismatch,async t=>{
    const p=await fixture(t,{join:true,mismatch});
    await start(p);
    await p.evaluate(()=>f.say());
    await p.waitForFunction(()=>f.writes.length===2 && f.tracks.every(t=>t.readyState==="ended"));
    assert.deepEqual(await p.evaluate(()=>f.plays),[]);
  });
}

test("Closing a live room stops its microphone before a late worklet block arrives",async t=>{
  const p=await fixture(t,{join:true});
  await start(p);
  await p.evaluate(async()=>{
    const deliver=f.port.onmessage;
    f.huddle=null;
    await f.update();
    deliver({data:new Int16Array(128).fill(4800).buffer});
  });
  await p.waitForFunction(()=>f.tracks.every(t=>t.readyState==="ended"));
  assert.deepEqual(await p.evaluate(()=>[f.clips,f.writes,f.plays]),[0,[],[]]);
});

test("Browsing a different member never includes them in an existing voice round",async t=>{
  const p=await fixture(t,{join:true,hold:true});
  await start(p);
  await p.evaluate(()=>f.say());
  await p.waitForFunction(()=>Boolean(f.release));
  await p.locator('.or-member[data-member="engineering"]').click();
  await p.evaluate(()=>f.release());
  await p.waitForFunction(()=>f.plays.length===1);
  await button(p,"End call").click();
  const log=await writes(p);
  assert.deepEqual(log.map(w=>w.action),["post_huddle","ask"]);
  assert.deepEqual(log.filter(w=>w.member_id).map(w=>w.member_id),["coordinator"]);
});

for(const change of ["removed","chat only","closed","new room","private"]) {
  test("Late speech stays discarded when the room changes — "+change,async t=>{
    const p=await fixture(t,{join:true,hold:true});
    await start(p);
    await p.evaluate(()=>f.say());
    await p.waitForFunction(()=>Boolean(f.release));
    if(change==="private") await button(p,"Private").click();
    await p.evaluate(async change=>{
      if(change==="removed") f.huddle.members=[];
      if(change==="chat only") f.huddle.members[0].mode="chat";
      if(change==="closed") f.huddle=null;
      if(change==="new room") f.huddle={...f.open(),members:[...f.huddle.members]};
      await f.update();
      f.release();
    },change);
    await p.waitForFunction(()=>f.tracks.every(t=>t.readyState==="ended"));
    assert.deepEqual(await writes(p),[]);
    assert.deepEqual(await p.evaluate(()=>f.plays),[]);
  });
}
