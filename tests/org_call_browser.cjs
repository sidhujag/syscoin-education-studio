// Real room + local capture UI with synthetic samples, receipts and audio only.
// No live microphone, Studio, speech model, Meet, speakers or network.
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");

let browser;
before(async()=>{browser=await chromium.launch({executablePath:process.env.CHROME_PATH,args:["--mute-audio"]});});
after(async()=>browser?.close());

async function fixture(t,config={}) {
  const p=await browser.newPage({serviceWorkers:"block",viewport:{width:config.width||1100,height:800}});
  const errors=[];
  t.after(async()=>{ await p.close(); assert.deepEqual(errors,[]); });
  p.on("pageerror",err=>errors.push(err.message));
  p.setDefaultTimeout(5000);
  const origin="http://localhost:39539";
  const assets=["organization.css","org-room.css","org-listen.css","org-portraits.js","org-listen.js","org-room.js"];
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
  await p.addInitScript(config=>{
    const f=window.f={tracks:[],clips:[],writes:[],plays:[],errors:[]};
    f.live=()=>f.tracks.some(track=>track.enabled && track.readyState==="live");
    Object.defineProperty(navigator,"mediaDevices",{value:{
      enumerateDevices:async()=>[],
      getUserMedia:async()=>{
        const track={kind:"audio",enabled:true,readyState:"live",stop(){this.readyState="ended";}};
        f.tracks.push(track);
        return {getTracks:()=>[track]};
      }
    }});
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
    f.feed=(ms,volume=0)=>{
      // A 16 kHz worklet sends 128-sample blocks. Alternate polarity to avoid DC.
      for (let n=0;n<16*ms;n+=128) {
        const samples=new Int16Array(128);
        if (volume) for (let i=0;i<128;i++) samples[i]=i%32<16 ? volume : -volume;
        f.port.onmessage?.({data:samples.buffer});
      }
    };
    f.say=()=>{f.feed(1000,5200);f.feed(1800);};
    window.Audio=class {
      async play(){
        if (this.src?.startsWith("data:")) return;
        if (f.live()) f.errors.push("mic still on during playback");
        f.plays.push(this.src);f.audio=this;
        this.onplaying?.();
      }
      pause(){this.paused=true;}
      removeAttribute(){this.src="";}
      load(){}
    };
    f.request=async(route,data,options)=>{
      if (route==="/organization/room") return structuredClone({
        items:f.items,enabled:false,can_listen:true,can_ask:!f.items.some(i=>i.status==="pending")
      });
      if (route!=="/organization/transcribe") {
        f.errors.push("Unexpected route "+route);
        throw Error("Unexpected route");
      }
      if (!(options?.signal instanceof AbortSignal)) f.errors.push("Uncancellable transcription");
      if (f.live()) f.errors.push("mic still on during transcription");
      f.clips.push(atob(data.pcm).length);
      if (config.hold) await new Promise(resolve=>{f.release=resolve;});
      return {text:config.empty ? " " : "Question "+f.clips.length};
    };
    f.act=async(payload,options)=>{
      f.writes.push(payload);
      if (payload.action==="cancel_ask") {
        if (config.lateCancel) {
          f.answer();
          await f.update();
          throw Object.assign(Error("This question has already ended."),{status:409});
        }
        f.items[0].status="cancelled";
        await f.update();
        return {ok:true,item_id:payload.item_id};
      }
      const id=f.items[0].id+1, request_id=crypto.randomUUID();
      options.onRequestId?.(request_id,()=>{});
      const item={id,request_id,member_id:payload.member_id,question:payload.body,status:"pending",at:1797448000};
      if (config.reject==="unrelated request") item.request_id=crypto.randomUUID();
      f.items.unshift(item);
      if (config.instant || config.reject) f.answer();
      if (config.reject==="withheld answer") item.status="withheld";
      await f.update();
      return {ok:true,item_id:id,replayed:config.reject==="replayed receipt"};
    };
    f.answer=()=>Object.assign(f.items[0],{status:"answered",answer:"An answer."});
  },config);
  await p.goto(origin);
  await p.evaluate(async()=>{
    f.items=[{id:9,member_id:"coordinator",status:"answered",at:1797447999,question:"Question 1",answer:"An older answer."}];
    f.members=[
      {id:"coordinator",rank:"coordinator",sector:"studio",name:"Aster Venn",role:"Studio coordinator"},
      {id:"engineering",parent_id:"coordinator",rank:"manager",sector:"engineering",name:"Mika Soren",role:"Engineering manager"}
    ];
    f.view=StudioRoom.mount(document.getElementById("room"),{request:f.request,act:f.act,select(){}});
    f.update=(id="coordinator")=>f.view.update({members:f.members,config:{enabled:false}},id);
    await f.update();
  });
  return p;
}
const button=(p,name)=>p.getByRole("button",{name,exact:true});
async function start(p) {
  await p.getByRole("button",{name:/^Call Aster\b/}).click();
  const start=button(p,"Start voice call");
  const consent=p.locator(".ol-listen input[type=checkbox]");
  assert.ok(await start.isDisabled());
  await consent.press("Enter");
  await consent.check();
  await start.evaluate(b=>b.click()); // synthetic event must not open a microphone
  assert.equal(await p.evaluate(()=>f.tracks.length),0);
  await start.click();
  await p.waitForFunction(()=>f.live() && f.port?.onmessage);
}
const snapshot=p=>p.evaluate(()=>({tracks:f.tracks.map(t=>t.readyState),plays:f.plays,writes:f.writes,
  clips:f.clips,errors:f.errors}));

test("Call Aster alternates two voice turns while stopped and keeps the typed draft private",async t=>{
  const p=await fixture(t,{width:390});
  const draft=p.locator(".or-question");
  await draft.fill("Unsent notes");
  await start(p);
  for (let n=1;n<=2;n++) {
    await p.evaluate(()=>f.say());
    await p.waitForFunction(n=>f.writes.length===n,n);
    assert.equal(await p.evaluate(()=>f.live()),false);
    assert.equal((await snapshot(p)).plays.length,n-1);
    await p.evaluate(async()=>{f.answer();await f.update();});
    await p.waitForFunction(n=>f.plays.length===n,n);
    assert.equal(await p.evaluate(()=>f.live()),false);
    await p.evaluate(()=>{f.audio.onended();});
    await p.waitForFunction(()=>f.live() && f.port?.onmessage);
  }
  await button(p,"End call").click();
  const s=await snapshot(p);
  assert.deepEqual(s.errors,[]);
  assert.ok(s.tracks.every(state=>state==="ended"));
  assert.deepEqual(s.plays,["/api/private/organization/voice?item=10","/api/private/organization/voice?item=11"]);
  assert.deepEqual(s.writes,[1,2].map(n=>({action:"ask",member_id:"coordinator",body:"Question "+n})));
  assert.equal(s.clips.length,2);
  assert.ok(s.clips.every(bytes=>bytes>=32000 && bytes<=96000));
  assert.equal(await draft.inputValue(),"Unsent notes");
});

for (const lateCancel of [true,false]) {
  test("Cancel question ends the voice session even when cancellation "+(lateCancel ? "loses the race" : "succeeds"),async t=>{
    const p=await fixture(t,{lateCancel});
    await start(p);
    await p.evaluate(()=>f.say());
    await button(p,"Cancel question").click();
    if (lateCancel) {
      await p.getByText("This question has already ended.",{exact:true}).waitFor();
      await p.locator('[data-item="10"] .or-play').waitFor();
    }
    await p.waitForFunction(()=>f.writes.length===2);
    await p.waitForTimeout(825); // cross the 700 ms voice receipt poll
    const s=await snapshot(p);
    assert.deepEqual(s.plays,[]);
    assert.deepEqual(s.tracks,["ended"]);
    assert.deepEqual(s.writes.map(w=>w.action),["ask","cancel_ask"]);
    assert.equal(s.clips.length,1);
    assert.ok(await button(p,"Call Aster").isEnabled());
  });
}

test("Silence never reaches the local recognizer or the question queue",async t=>{
  const p=await fixture(t);
  await start(p);
  await p.evaluate(()=>f.feed(5000));
  await button(p,"End call").click();
  const s=await snapshot(p);
  assert.deepEqual([s.clips,s.writes,s.plays],[[],[],[]]);
  assert.ok(s.tracks.every(state=>state==="ended"));
});

for (const action of ["end","change member","hide"]) {
  test(action+" while transcribing discards late text and releases the microphone",async t=>{
    const p=await fixture(t,{hold:true});
    await start(p);
    await p.evaluate(()=>f.say());
    await p.waitForFunction(()=>Boolean(f.release));
    if (action==="end") await button(p,"End call").click();
    else if (action==="hide") await p.evaluate(()=>f.view.hide());
    else await p.evaluate(()=>f.update("engineering"));
    await p.evaluate(()=>f.release());
    const s=await snapshot(p);
    assert.ok(s.tracks.every(state=>state==="ended"));
    assert.deepEqual([s.writes,s.plays],[[],[]]);
  });
}

test("An empty transcription cannot trigger a model call",async t=>{
  const p=await fixture(t,{empty:true});
  await start(p);
  await p.evaluate(()=>f.say());
  await p.waitForFunction(()=>f.clips.length===1);
  assert.deepEqual((await snapshot(p)).writes,[]);
});

test("Ending during an answer silences playback and late audio completion cannot restart listening",async t=>{
  const p=await fixture(t,{instant:true});
  await start(p);
  await p.evaluate(()=>f.say());
  await p.waitForFunction(()=>f.audio?.onended);
  await p.evaluate(()=>{f.late=f.audio.onended;});
  await button(p,"End call").click();
  await p.evaluate(()=>f.late());
  const s=await snapshot(p);
  assert.equal(await p.evaluate(()=>f.audio.paused),true);
  assert.ok(s.tracks.every(state=>state==="ended"));
  assert.equal(s.writes.length,1);
  assert.equal(s.plays.length,1);
});

test("Withdrawal during a private call immediately clears audio and ends listening",async t=>{
  const p=await fixture(t,{instant:true});
  await start(p);
  await p.evaluate(()=>f.say());
  await p.waitForFunction(()=>!!f.audio?.onended);
  await p.evaluate(async()=>{
    const late=f.audio.onended;
    Object.assign(f.items[0],{status:"withheld",answer:""});
    await f.update();
    late();
  });
  assert.deepEqual(await p.evaluate(()=>[f.audio.paused,f.audio.src,f.tracks[0].readyState]),[true,"","ended"]);
  assert.equal((await snapshot(p)).writes.length,1);
});

for (const reject of ["unrelated request","replayed receipt","withheld answer"]) {
  test("Spoken words match but no playback for "+reject,async t=>{
    const p=await fixture(t,{reject});
    await start(p);
    await p.evaluate(()=>f.say());
    await p.waitForFunction(()=>f.writes.length===1 && f.tracks.every(track=>track.readyState==="ended"));
    assert.deepEqual((await snapshot(p)).plays,[]);
  });
}

test("The eighth reply ends the call without reopening the microphone",async t=>{
  const p=await fixture(t,{instant:true});
  await start(p);
  for (let n=1;n<=8;n++) {
    await p.waitForFunction(()=>f.live() && f.port?.onmessage);
    await p.evaluate(()=>f.say());
    await p.waitForFunction(n=>f.plays.length===n,n);
    await p.evaluate(()=>f.audio.onended());
  }
  const s=await snapshot(p);
  assert.equal(s.writes.length,8);
  assert.deepEqual(s.errors,[]);
  assert.ok(s.tracks.every(state=>state==="ended"));
  await p.getByRole("button",{name:/^Call Aster\b/}).waitFor();
});
