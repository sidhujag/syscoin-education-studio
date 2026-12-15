// node --test tests/org_room_browser.cjs with playwright-core and optional CHROME_PATH.
// Synthetic records only. No microphone, installed voice, model, account or live server.
const {test,before,after} = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright-core");
const origin="http://localhost:39531";
let browser;
before(async()=>{browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH,args:["--mute-audio"]});});
after(async()=>browser?.close());

async function fixture(t,{width=1180,viewport=1240,enabled=true,selected="coordinator",speech=true,native=false,nativeStage=false,
  listen=false}={}) {
  const context=await browser.newContext({viewport:{width:viewport,height:840},isMobile:viewport<600,serviceWorkers:"block"});
  const page=await context.newPage();
  page.setDefaultTimeout(3500);
  const errors=[],voices=[];
  context.on("weberror",e=>errors.push(e.error().message));
  t.after(async()=>{await context.close();assert.deepEqual(errors,[]);});
  const files=["/organization.css","/org-portraits.js","/org-room.js","/org-room.css"];
  if (listen) {
    files.push("/org-listen.js","/org-listen.css");
    await page.addInitScript(()=>{
      // Explicitly replace every input device and audio processing API before loading the room.
      const stream=kind=>{
        const f=window.fixture;
        f.device=kind;
        const audio=f.track={kind:"audio",readyState:"live",enabled:true,stop(){this.readyState="ended";}};
        const video={kind:"video",stop(){},getSettings(){return {displaySurface:"browser"};}};
        return {getTracks:()=>kind==="tab" ? [video,audio] : [audio]};
      };
      Object.defineProperty(navigator,"mediaDevices",{value:{
        getUserMedia:async()=>stream("mic"),getDisplayMedia:async()=>stream("tab")
      }});
      window.CaptureController=class {setFocusBehavior(){}};
      window.MediaStream=class {};
      window.AudioContext=class {
        constructor() {this.audioWorklet={addModule:async()=>{}};this.sampleRate=16000;this.state="running";}
        async resume(){}
        async close(){}
        createMediaStreamSource(){return {connect(){},disconnect(){}};}
      };
      window.AudioWorkletNode=class {
        constructor(){this.port=window.fixture.port={close(){}};}
        disconnect(){}
      };
    });
  }
  await page.context().route("**/*",route=>{
    const url=new URL(route.request().url());
    if (url.href===origin+"/organization/") return route.fulfill({contentType:"text/html",body:
      '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">' +
      '<link rel="stylesheet" href="/organization.css"><link rel="stylesheet" href="/org-room.css">' +
      (listen ? '<link rel="stylesheet" href="/org-listen.css"><script src="/org-listen.js"></script>' : '')+
      '<script src="/org-portraits.js"></script><script src="/org-room.js"></script>' +
      '<button id="lock-owner" hidden>Lock</button><main style="width:'+width+'px;margin:18px auto"><section id="room"></section></main>'});
    if (url.origin===origin && url.pathname==="/organization/stage/") {
      return route.fulfill({contentType:"text/html",body:'<!doctype html><title>Fixture speaker</title>'});
    }
    if (url.origin===origin && files.includes(url.pathname)) return route.fulfill({path:path.join(__dirname,"../web",url.pathname)});
    if (native && [9,10].some(id=>url.href===origin+"/api/private/organization/voice?item="+id)) {
      voices.push(url.href);
      // A muted, silent PCM asset exercises the browser's media request.
      const wave=Buffer.alloc(16044);
      wave.write("RIFF"); wave.writeUInt32LE(wave.length-8,4); wave.write("WAVEfmt ",8);
      wave.writeUInt32LE(16,16); wave.writeUInt16LE(1,20); wave.writeUInt16LE(1,22);
      wave.writeUInt32LE(8000,24); wave.writeUInt32LE(16000,28); wave.writeUInt16LE(2,32); wave.writeUInt16LE(16,34);
      wave.write("data",36); wave.writeUInt32LE(wave.length-44,40);
      return route.fulfill({contentType:"audio/wav",body:wave});
    }
    errors.push("Unexpected request "+url.href);
    return route.abort();
  });
  await page.goto(origin+"/organization/");
  await page.evaluate(async ({enabled,selected,speech,native,nativeStage,listen})=>{
    const members=[
      ["coordinator",null,"studio","coordinator","Aster Venn","Studio coordinator"],
      ["engineering","coordinator","engineering","manager","Mika Soren","Engineering manager"],
      ["marketing","coordinator","marketing","manager","Romi Tejada","Marketing lead"],
      ["community","coordinator","community","manager","Idris Noll","Community lead"],
      ["developers","coordinator","developers","manager","Suki Verne","Product development lead"],
      ["writer","community","community","staff","Zoë River","Workshop editor","Canada"],
      ["desk","marketing","marketing","manager","Jules Tree","Publishing manager","Belgium"]
    ].map(([id,parent_id,sector,rank,name,role,region])=>({id,parent_id,sector,rank,name,role,region,working:enabled && id==="engineering"}));
    const items=[
      {id:9,member_id:"engineering",question:"What changed since the last review?",
       answer:"We checked the latest results. Two examples still need an independent review."},
      {id:8,member_id:"coordinator",question:"What should we cover today?",
       answer:"Start with the workshop notes, then give each team a chance to flag what they need."},
      {id:7,member_id:"former",name:"Retired speaker",role:"Former writer",question:"Where is the draft?",answer:"",status:"cancelled"}
    ].map((item,i)=>({at:1797444000-3600*i,status:"answered",voice:"Fixture",rate:160,
      name:members.find(m=>m.id===item.member_id)?.name,role:members.find(m=>m.id===item.member_id)?.role,...item}));
    const f=window.fixture={members,items,enabled,selected,reads:[],writes:[],selections:[],audio:[],mic:[],broadcast:[]};
    if (listen) { f.canListen=true;f.canAsk=true; }
    if (!native) window.Audio=class {
      play() {
        f.audio.push(["play",this.src]); f.lastAudio=this;
        if (f.failPlay) return Promise.reject(Error("No voice"));
        if (f.delayPlay) return new Promise(resolve=>{ f.releaseAudio=()=>{this.onplaying?.();resolve();}; });
        this.onplaying?.();
        return Promise.resolve();
      }
      pause() { f.audio.push(["pause",this.src]); }
      removeAttribute() { this.src=""; }
      load() {}
    };
    window.SpeechRecognition=window.webkitSpeechRecognition=speech ? class {
      start() { f.rec=this;f.mic.push("start"); if (f.denied) throw Error("No microphone"); }
      stop() { f.mic.push("stop"); this.onend?.(); }
      abort() { f.mic.push("abort"); }
    } : undefined;
    if (!nativeStage) window.BroadcastChannel=class {
      constructor(name){f.channelName=this.name=name;f.channel=this;}
      postMessage(payload){
        if (this.name==="studio-speaker-view") f.global=payload;
        else if (payload.paired) f.paired=payload;
        else f.broadcast.push(structuredClone(payload));
      }
      close(){this.closed=true;f.closed=true;}
    };
    const callbacks={
      request:async (route,data,options)=>{
        f.reads.push(route);
        if (route==="/organization/transcribe" && listen) {
          if (f.track?.readyState!=="ended" || !data?.pcm || !(options?.signal instanceof AbortSignal)) throw Error();
          return {text:"What changed at the workshop?"};
        }
        if (route!=="/organization/room") throw Error("Unexpected local route");
        const result=structuredClone({items:f.items,enabled:f.enabled,can_ask:f.canAsk,reason:f.reason,can_listen:f.canListen,
          meet:f.meet,next_at:Date.UTC(2026,11,16,19)/1000});
        if (f.delayRead) {f.delayRead=false;await new Promise(resolve=>f.releaseRead=resolve);}
        if (f.failRead) throw Error("Unavailable");
        return result;
      },
      act:async (payload,options)=>{
        f.writes.push(payload);
        if (f.delayWrite) {f.delayWrite=false;await new Promise(resolve=>f.releaseWrite=resolve);}
        if (f.failWrite) throw Error("The request was interrupted.");
        if (payload.action==="cancel_ask") {
          const item=f.items.find(entry=>entry.id===payload.item_id);
          if (item.status!=="pending") throw Error("The question is no longer pending.");
          item.status="cancelled";
          if (!f.noRefresh) f.update();
          return {ok:true};
        }
        if (f.replay) return {ok:true,item_id:f.replay};
        const item_id=f.items[0].id+1;
        const request_id=crypto.randomUUID();
        options.onRequestId(request_id,()=>{ f.released=request_id; });
        f.items.unshift({id:item_id,request_id,member_id:payload.member_id,at:1797448000,question:payload.body,answer:"",status:"pending"});
        if (f.dropResponse) throw Error("The response was dropped.");
        if (f.lostReceipt) {
          f.submitted=request_id;
          await new Promise(resolve=>options.signal.addEventListener("abort",resolve,{once:true}));
          f.aborted=true;
          const confirmed=options.confirmed();
          if (!confirmed) throw Error("The request was interrupted.");
          return {ok:true,item_id:confirmed,recovered:true};
        }
        if (f.immediate) Object.assign(f.items[0],{status:"answered",answer:"Immediate reply."});
        if (!f.noRefresh) f.update();
        return {ok:true,item_id};
      },
      select:id=>f.selections.push(id)
    };
    f.attach=()=>{ f.view=StudioRoom.mount(document.getElementById("room"),callbacks); };
    f.update=()=>f.view.update({members:f.members,config:{enabled:f.enabled}},f.selected);
    f.attach();
    await f.update();
  },{enabled,selected,speech,native,nativeStage,listen});
  return {
    page,voices,question:page.locator(".or-question"),
    row:id=>page.locator('[data-item="'+id+'"]'),
    person:id=>page.locator('[data-member="'+id+'"]'),
    state:key=>page.evaluate(k=>window.fixture[k],key),
    set:data=>page.evaluate(values=>{Object.assign(window.fixture,values);},data),
    update:()=>page.evaluate(()=>window.fixture.update()),
    guarded:()=>page.evaluate(()=>!window.dispatchEvent(new Event("beforeunload",{cancelable:true}))),
    async fits(){
      assert.ok(await page.evaluate(()=>{
        const host=document.getElementById("room");
        return host.scrollWidth<=host.clientWidth && document.documentElement.scrollWidth<=innerWidth;
      }));
    },
    async shot(name){
      if (process.env.ORG_ROOM_SHOTS) await page.screenshot({path:path.join(process.env.ORG_ROOM_SHOTS,name+".png"),fullPage:true});
    }
  };
}
const btn=(root,name)=>root.getByRole("button",{name,exact:true});

async function openSpeaker(page) {
  const [popup]=await Promise.all([page.context().waitForEvent("page"),
    page.getByRole("link",{name:"Present an answer",exact:true}).click()]);
  popup.setDefaultTimeout(3500);
  await popup.waitForLoadState();
  assert.ok(await popup.evaluate(()=>opener===null));
  assert.match(new URL(popup.url()).hash,/^#[a-f0-9-]{36}$/);
  await page.bringToFront();
  return popup;
}

async function connectSpeaker(popup) {
  await popup.evaluate(()=>{
    const path="studio-speaker-view:"+location.hash.slice(1);
    const stage=crypto.randomUUID(), discovery=new BroadcastChannel(path);
    const channel=window.channel=new BroadcastChannel(path+":"+stage);
    window.locks=[];
    window.lockChannel=new BroadcastChannel("studio-speaker-view");
    window.lockChannel.onmessage=event=>window.locks.push(event.data);
    window.packets=[];
    channel.onmessage=event=>window.packets.push(event.data);
    discovery.postMessage({ready:true,stage});
    discovery.close();
  });
}

for (const [width,viewport] of [[1180,1240],[300,320],[366,390],[710,1040]]) {
  test("Private standup and speaker selection at "+width+"px inside "+viewport+"px",async t=>{
    const app=await fixture(t,{width,viewport});
    const {page,person,row,question}=app;
    assert.deepEqual(await app.state("reads"),["/organization/room"]);
    assert.deepEqual(await app.state("audio"),[]);
    assert.deepEqual(await app.state("mic"),[]);
    assert.deepEqual(await app.state("broadcast"),[]);
    assert.equal(await page.locator(".or-member").count(),5);
    assert.match(await page.locator(".or-timing").innerText(),/11 AM Pacific/);
    assert.match(await page.locator(".or-schedule").innerText(),/Wed, Dec 16/);
    assert.equal(await page.locator(".or-speakers svg").count(),5);
    assert.equal(await row(7).getByText("Retired speaker").count(),1);
    assert.equal(await row(7).locator("button:visible").count(),0);
    await app.fits();
    await app.shot("room-"+width);
    if (width<=770) await page.locator(".or-change").click();
    await person("engineering").click();
    assert.equal(await question.getAttribute("aria-label"),"Question for Mika Soren");
    await question.fill("Check one thing.");
    if (width<=770) await page.locator(".or-change").click();
    await page.getByRole("searchbox").fill("Canada");
    await app.shot("search-"+width);
    await person("writer").click();
    assert.equal(await question.inputValue(),"");
    assert.equal(await question.getAttribute("aria-label"),"Question for Zoë River");
    await btn(page,"Profile").click();
    assert.deepEqual(await app.state("selections"),["writer"]);
    await btn(page,"Resume draft for Mika Soren").click();
    assert.equal(await question.inputValue(),"Check one thing.");
    await app.fits();
  });
}

test("Only confirmed admission shows Aster in Meet, and a failed refresh clears it",async t=>{
  const app=await fixture(t);
  const status=app.page.locator(".or-intro .or-fine");
  assert.equal(await status.textContent(),"");
  for (const [participant,label] of [
    ["preparing","Aster is preparing to join Meet."],
    ["connecting","Aster is connecting to Meet."],
    ["joining","Aster is joining Meet."],
    ["waiting for admission","Aster is waiting to be admitted to Meet."],
    ["joined","Aster is in Meet."],
    ["ended","Aster left Meet."],
    ["no current confirmation",""],
    ["unknown",""]
  ]) {
    await app.set({meet:{participant}});
    await app.update();
    assert.equal(await status.textContent(),label,participant);
  }
  await app.set({meet:{participant:"joined"}});
  await app.update();
  assert.equal(await status.textContent(),"Aster is in Meet.");
  await app.set({failRead:true});
  await app.update();
  assert.equal(await status.textContent(),"");
});

test("Standalone setup evidence and missing voice input do not imply attendance",async t=>{
  const app=await fixture(t);
  const meet={participant:"no current confirmation",local_check:"voice and local participant API verified",
    recent_invitation_seen:true};
  await app.set({canListen:false,meet});
  await app.update();
  const status=app.page.locator(".or-intro .or-fine");
  assert.match(await status.textContent(),/Local Meet check passed.*Calendar invite received.*unconfirmed/);
  assert.match(await app.page.locator("#room").innerText(),/Voice input is unavailable.*Type your question/);
  await app.set({meet:{...meet,participant:"joined"}});
  await app.update();
  assert.equal(await status.textContent(),"Aster is in Meet.");
  assert.deepEqual(await app.state("writes"),[]);
});

test("Overlapping polls show the newest completed room read before the next one finishes",async t=>{
  const app=await fixture(t);
  const status=app.page.locator(".or-intro .or-fine");
  await app.page.evaluate(async()=>{
    const f=window.fixture;
    f.meet={participant:"joined"};
    f.delayRead=true;
    const first=f.update(), releaseFirst=f.releaseRead;
    f.meet={participant:"ended"};
    f.delayRead=true;
    f.second=f.update();
    releaseFirst();
    await first;
  });
  assert.equal(await status.textContent(),"Aster is in Meet.");
  await app.page.evaluate(async()=>{window.fixture.releaseRead();await window.fixture.second;});
  assert.equal(await status.textContent(),"Aster left Meet.");
});

test("Meet presence expires after 30 seconds even when a delayed read eventually returns",async t=>{
  const app=await fixture(t);
  const {page}=app;
  const status=page.locator(".or-intro .or-fine");
  await page.clock.install();
  await app.set({meet:{participant:"joined"}});
  await app.update();
  await page.clock.fastForward(20000);
  await app.update();
  await page.clock.fastForward(15000);
  assert.equal(await status.textContent(),"Aster is in Meet.");
  await page.evaluate(()=>{
    const f=window.fixture;
    f.delayRead=true;
    f.inFlight=f.update();
  });
  await page.clock.fastForward(31000);
  assert.equal(await status.textContent(),"");
  await page.evaluate(async()=>{window.fixture.releaseRead();await window.fixture.inFlight;});
  assert.equal(await status.textContent(),"");
});

test("One pending question across the team, retaining edits through automatic refresh",async t=>{
  const app=await fixture(t,{selected:"writer"});
  const {page,question,person,row}=app;
  assert.equal(await question.getAttribute("aria-label"),"Question for Zoë River");
  await question.fill("  Ready for tomorrow?  ");
  assert.equal(await app.guarded(),true);
  await app.set({delayWrite:true});
  await btn(page,"Ask").click();
  await page.locator(".or-composer").evaluate(form=>form.requestSubmit());
  await question.fill("Another thought");
  await page.evaluate(()=>window.fixture.releaseWrite());
  await row(10).getByText("Waiting for an Astra turn…").waitFor();
  assert.deepEqual(await app.state("writes"),[{action:"ask",member_id:"writer",body:"Ready for tomorrow?"}]);
  assert.equal((await app.state("reads")).length,2);
  assert.equal(await question.inputValue(),"Another thought");
  assert.deepEqual(await row(10).locator("button:visible").allTextContents(),["Cancel question"]);
  await person("coordinator").click();
  await question.fill("Any news?");
  assert.equal(await btn(page,"Ask").isDisabled(),true);
  await page.evaluate(async()=>{
    const f=window.fixture;
    Object.assign(f.items[0],{status:"answered",answer:"The workshop is ready."});
    await f.update();
  });
  await row(10).getByText("The workshop is ready.").waitFor();
  await page.getByRole("status").filter({hasText:"Zoë River replied."}).waitFor({state:"attached"});
  assert.equal(await btn(page,"Ask").isEnabled(),true);
  assert.equal(await question.inputValue(),"Any news?");
  assert.deepEqual(await app.state("audio"),[]);
  await btn(page,"Resume draft for Zoë River").click();
  assert.equal(await question.inputValue(),"Another thought");
});

test("Typed questions work without voice support and are held while stopped",async t=>{
  const app=await fixture(t,{speech:false,enabled:false});
  const {page,question,row}=app;
  assert.equal(await btn(page,"Dictate").count(),0);
  await question.fill("What did we finish?");
  await page.getByText(/Start the organization above/).waitFor();
  assert.equal(await btn(page,"Ask").isDisabled(),true);
  assert.deepEqual(await app.state("writes"),[]);
  await app.set({enabled:true,noRefresh:true,failWrite:true});
  await app.update();
  await btn(page,"Ask").click();
  await page.getByText("The request was interrupted.").waitFor();
  assert.equal(await question.inputValue(),"What did we finish?");
  await app.set({failWrite:false});
  await btn(page,"Ask").click();
  await row(10).waitFor();
  assert.equal(await question.inputValue(),"");
  assert.equal(await app.guarded(),false);
  assert.equal(await page.getByText("The request was interrupted.").count(),0);
  assert.deepEqual(await app.state("mic"),[]);
});

test("Delayed reads, outage recovery and the departure of a speaker never redirect an unsent question",async t=>{
  const app=await fixture(t,{selected:"writer"});
  const {page,question,row}=app;
  await question.fill("An important question");
  await question.evaluate(el=>el.setSelectionRange(3,5));
  await page.evaluate(async()=>{
    const f=window.fixture;
    f.delayRead=true;
    const old=f.update();
    f.items[0].answer="Corrected answer.";
    await f.update();
    f.releaseRead();await old;
  });
  await row(9).getByText("Corrected answer.").waitFor();
  assert.deepEqual(await question.evaluate(el=>[el===document.activeElement,el.selectionStart,el.selectionEnd]),[true,3,5]);
  await app.set({failRead:true});
  await app.update();
  await page.getByText(/Couldn’t refresh/).waitFor();
  assert.equal(await btn(page,"Ask").isDisabled(),true);
  await app.set({failRead:false});
  await btn(page,"Retry").click();
  assert.equal(await btn(page,"Ask").isEnabled(),true);
  assert.equal(await page.getByText(/Couldn’t refresh/).count(),0);
  await page.evaluate(async()=>{
    const f=window.fixture;
    f.members=f.members.filter(p=>p.id!=="writer");
    f.selected="coordinator";
    await f.update();
  });
  assert.equal(await question.inputValue(),"");
  await page.locator(".or-saved summary").click();
  assert.equal(await page.locator(".or-saved textarea").inputValue(),"An important question");
  assert.equal(await page.locator(".or-saved textarea").evaluate(a=>a.readOnly),true);
  assert.deepEqual(await app.state("writes"),[]);
  page.once("dialog",d=>d.accept());
  await btn(page,"Discard draft").click();
  assert.equal(await app.guarded(),false);
});

test("Dictation needs a new opt-in every time and never sends a question on its own",async t=>{
  const app=await fixture(t,{width:300,viewport:320});
  const {page,question}=app;
  await question.fill("Please check");
  await btn(page,"Dictate").click();
  await page.getByText(/Your browser may send audio to its speech recognition provider/).waitFor();
  await app.shot("consent-300");
  assert.deepEqual(await app.state("mic"),[]);
  await btn(page,"Cancel").click();
  assert.deepEqual(await app.state("mic"),[]);
  await btn(page,"Dictate").click();
  await btn(page,"Start dictation").click();
  assert.equal(await btn(page,"Ask").isDisabled(),true);
  await page.evaluate(()=>window.fixture.rec.onresult({results:[[{transcript:"the field notes."}]]}));
  await btn(page,"Stop listening").click();
  assert.equal(await question.inputValue(),"Please check the field notes.");
  assert.deepEqual(await app.state("mic"),["start","stop"]);
  assert.deepEqual(await app.state("writes"),[]);
  await btn(page,"Dictate").click();
  assert.deepEqual(await app.state("mic"),["start","stop"]);
  await app.set({denied:true});
  await btn(page,"Start dictation").click();
  await page.getByText(/Dictation is unavailable/).waitFor();
  assert.equal(await question.inputValue(),"Please check the field notes.");
  assert.equal(await btn(page,"Ask").isEnabled(),true);
  await app.fits();
});

test("Late dictation results are ignored after switching member, hiding, losing visibility or locking",async t=>{
  const app=await fixture(t);
  const {page,person,question}=app;
  const start=async()=>{
    await btn(page,"Dictate").click();
    await btn(page,"Start dictation").click();
    await page.evaluate(()=>{const f=window.fixture;f.oldResult=f.rec.onresult;});
  };
  const late=()=>page.evaluate(()=>window.fixture.oldResult({results:[[{transcript:"late"}]]}));
  await start();
  await person("engineering").click();
  await late();
  assert.equal(await question.inputValue(),"");
  await start();
  await page.evaluate(()=>window.fixture.view.hide());
  await app.update();
  await late();
  assert.equal(await question.inputValue(),"");
  await start();
  await page.evaluate(()=>{
    Object.defineProperty(document,"hidden",{configurable:true,value:true});
    document.dispatchEvent(new Event("visibilitychange"));
    delete document.hidden;
  });
  await late();
  assert.equal(await question.inputValue(),"");
  await start();
  await page.evaluate(()=>document.getElementById("lock-owner").click());
  await late();
  assert.deepEqual(await app.state("mic"),Array(4).fill(["start","abort"]).flat());
  assert.equal(await question.inputValue(),"");
  assert.deepEqual(await app.state("writes"),[]);
});

test("Playback is explicit, singular, stoppable and isolated from presenting",async t=>{
  const app=await fixture(t);
  const {page,row}=app;
  await app.set({delayPlay:true});
  await btn(row(9),"Play answer").click();
  assert.deepEqual(await app.state("audio"),[["play","/api/private/organization/voice?item=9"]]);
  await row(9).getByText("Preparing audio…").waitFor();
  await btn(row(9),"Stop").click();
  await page.evaluate(()=>window.fixture.releaseAudio());
  assert.equal(await btn(row(9),"Play answer").isVisible(),true);
  await app.set({delayPlay:false});
  await btn(row(9),"Play answer").click();
  await app.update();
  assert.equal(await btn(row(9),"Stop").isVisible(),true);
  await btn(row(8),"Play answer").click();
  assert.equal(await btn(row(9),"Stop").count(),0);
  assert.equal(await btn(row(8),"Stop").isVisible(),true);
  await page.evaluate(()=>window.fixture.lastAudio.onended());
  assert.equal(await btn(row(8),"Play answer").isVisible(),true);
  assert.deepEqual((await app.state("audio")).map(([kind])=>kind),["play","pause","play","pause","play","pause"]);
  assert.deepEqual(await app.state("broadcast"),[]);
  await app.set({failPlay:true});
  await btn(row(8),"Play answer").click();
  await row(8).getByText(/Audio unavailable/).waitFor();
  assert.equal(await btn(row(8),"Play answer").isVisible(),true);
  assert.match(await row(8).locator(".or-answer").textContent(),/workshop notes/);
});

test("Only the owner's button requests an intercepted same-origin WAV in a muted browser",async t=>{
  const app=await fixture(t,{native:true});
  assert.deepEqual(app.voices,[]);
  await btn(app.row(9),"Play answer").click();
  await app.row(9).getByText("Playing",{exact:true}).waitFor();
  await btn(app.row(9),"Stop").click();
  assert.deepEqual(app.voices,[origin+"/api/private/organization/voice?item=9"]);
  await app.update();
  assert.equal(app.voices.length,1);
});

test("Audio stops on visibility change, leaving the room, and lock without resuming",async t=>{
  const app=await fixture(t);
  const {page,row}=app;
  await btn(row(9),"Play answer").click();
  await page.evaluate(()=>{
    Object.defineProperty(document,"hidden",{configurable:true,value:true});
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await row(9).locator(".or-play").evaluate(b=>b.click());
  await page.evaluate(()=>{delete document.hidden; document.dispatchEvent(new Event("visibilitychange"));});
  await app.update();
  assert.deepEqual((await app.state("audio")).map(a=>a[0]),["play","pause"]);
  await btn(row(9),"Play answer").click();
  await page.evaluate(()=>window.fixture.view.hide());
  await row(8).locator(".or-play").evaluate(b=>b.click());
  await app.update();
  assert.deepEqual((await app.state("audio")).map(a=>a[0]),["play","pause","play","pause"]);
  await btn(row(9),"Play answer").click();
  await page.evaluate(()=>document.getElementById("lock-owner").click());
  assert.equal(await btn(row(9),"Play answer").isVisible(),true);
  await btn(row(8),"Play answer").click();
  await page.evaluate(()=>window.fixture.view.destroy());
  assert.equal(await page.locator("#room").innerHTML(),"");
  assert.deepEqual((await app.state("audio")).map(a=>a[0]),Array(4).fill(["play","pause"]).flat());
});

test("Only the chosen answer ID goes to the speaker tab. Opening, refreshing and late acknowledgments reveal nothing.",async t=>{
  const app=await fixture(t,{width:300,viewport:320});
  const {page,row}=app;
  const link=page.getByRole("link",{name:"Present an answer",exact:true});
  assert.equal(await link.getAttribute("href"),"/organization/stage/");
  assert.equal(await link.getAttribute("target"),"_blank");
  assert.equal(await page.locator("a").count(),1);
  assert.ok(await btn(row(9),"Present this answer").isDisabled());
  const popup=await openSpeaker(page);
  const path="studio-speaker-view:"+new URL(popup.url()).hash.slice(1);
  assert.equal(await app.state("channelName"),path);
  const incoming=data=>page.evaluate(msg=>window.fixture.channel.onmessage({data:msg}),data);
  await incoming({ready:true});
  assert.ok(await btn(row(9),"Present this answer").isDisabled());
  const stage=await page.evaluate(()=>crypto.randomUUID());
  await incoming({ready:true,stage});
  assert.equal(await app.state("channelName"),path+":"+stage);
  assert.deepEqual(await app.state("paired"),{paired:true});
  await app.update();
  assert.deepEqual(await app.state("broadcast"),[]);
  await btn(row(9),"Present this answer").click();
  assert.deepEqual(await app.state("broadcast"),[{item_id:9,selection:1}]);
  assert.deepEqual(await app.state("audio"),[]);
  await incoming({presenting:8,selection:1});
  assert.equal(await page.getByText("In speaker view",{exact:true}).count(),0);
  await incoming({presenting:9,selection:1});
  await row(9).getByText("In speaker view",{exact:true}).waitFor();
  assert.ok(await btn(row(9),"Play answer").isDisabled());
  await app.fits();
  await app.shot("present-300");
  await btn(row(8),"Present this answer").click();
  await incoming({presenting:9,selection:1});
  assert.equal(await page.getByText("In speaker view",{exact:true}).count(),0);
  await btn(page,"Clear speaker view").click();
  await incoming({presenting:8,selection:1});
  assert.ok(await btn(row(9),"Play answer").isEnabled());
  assert.deepEqual(await app.state("broadcast"),[{item_id:9,selection:1},{item_id:8,selection:2},{blank:true}]);
  await btn(row(9),"Present this answer").click();
  await page.evaluate(()=>window.fixture.view.destroy());
  assert.deepEqual((await app.state("broadcast")).slice(-2),[{item_id:9,selection:3},{clear:true}]);
  assert.equal(await app.state("closed"),true);
});

test("A locked room drops pending loads, edits and voice state and retains no browser storage",async t=>{
  const app=await fixture(t);
  const {page,question}=app;
  await question.fill("Owner's private question");
  await btn(page,"Dictate").click();
  await btn(page,"Start dictation").click();
  await page.evaluate(async()=>{
    const f=window.fixture;
    f.delayRead=true; const old=f.update();
    f.view.destroy(); f.releaseRead(); await old;
  });
  assert.deepEqual(await app.state("mic"),["start","abort"]);
  assert.equal(await app.guarded(),false);
  assert.equal(await page.locator("#room").textContent(),"");
  assert.equal(await page.evaluate(()=>sessionStorage.length+localStorage.length),0);
  await page.evaluate(()=>window.fixture.attach());
  await app.update();
  assert.equal(await question.inputValue(),"");
});

test("Long and literal transcript text fits a phone and older answers remain reachable",async t=>{
  const app=await fixture(t,{width:300,viewport:320});
  const {page,row}=app;
  await page.evaluate(async()=>{
    const f=window.fixture;
    f.members[0].name="M".repeat(84);
    f.members[0].role="R".repeat(112);
    f.items[0].answer="<script>alert('x')</script>"+"y".repeat(750);
    f.items[0].question="<iframe src=bad>"+"x".repeat(740);
    f.items[0].name="N".repeat(80);
    f.items.push(...Array.from({length:6},(_,i)=>({...f.items[1],id:6-i,answer:"Answer "+(6-i)})));
    await f.update();
  });
  assert.equal(await page.locator("#room iframe, #room script").count(),0);
  assert.match(await row(9).locator(".or-answer").textContent(),/<script>/);
  assert.equal(await page.locator(".or-entry").count(),5);
  await btn(page,"Show earlier questions").click();
  await row(1).getByText("Answer 1").waitFor();
  await app.fits();
});

test("A real same-origin channel receives one ID on demand and clears when the owner session ends",async t=>{
  const app=await fixture(t,{nativeStage:true});
  const {page,row}=app;
  const popup=await openSpeaker(page);
  await connectSpeaker(popup);
  await page.getByText(/Speaker view is open/).waitFor();
  await popup.waitForFunction(()=>window.packets.length===1);
  assert.deepEqual(await popup.evaluate(()=>window.packets),[{paired:true}]);
  await btn(row(8),"Present this answer").click();
  await popup.waitForFunction(()=>window.packets.length===2);
  assert.deepEqual(await popup.evaluate(()=>window.packets),[{paired:true},{item_id:8,selection:1}]);
  await popup.evaluate(()=>window.channel.postMessage({presenting:8,selection:1}));
  await row(8).getByText("In speaker view").waitFor();
  await page.evaluate(()=>window.fixture.view.destroy());
  await popup.waitForFunction(()=>window.packets.length===3);
  assert.deepEqual(await popup.evaluate(()=>window.packets),[{paired:true},{item_id:8,selection:1},{clear:true}]);
});

test("Only the newest speaker can receive an answer. Closing an idle room is local and Lock covers the session",async t=>{
  const app=await fixture(t,{nativeStage:true});
  const {page,row}=app;
  const first=await openSpeaker(page);
  await connectSpeaker(first);
  await first.waitForFunction(()=>window.packets[0]?.paired);
  const second=await openSpeaker(page);
  await connectSpeaker(second);
  await first.waitForFunction(()=>window.packets[1]?.clear);
  await second.waitForFunction(()=>window.packets[0]?.paired);
  const copy=await page.context().newPage();
  await copy.goto(second.url());
  await connectSpeaker(copy);
  await page.bringToFront();
  await btn(row(8),"Present this answer").click();
  await second.waitForFunction(()=>window.packets[1]?.item_id===8);
  await first.evaluate(()=>window.channel.postMessage({presenting:8,selection:1}));
  await copy.evaluate(()=>window.channel.postMessage({closed:true}));
  await second.evaluate(()=>window.channel.postMessage({presenting:8,selection:1}));
  await row(8).getByText("In speaker view").waitFor();
  assert.deepEqual(await first.evaluate(()=>window.packets),[{paired:true},{clear:true}]);
  assert.deepEqual(await copy.evaluate(()=>window.packets),[]);
  const idle=await page.context().newPage();
  await idle.goto(origin+"/organization/");
  await idle.evaluate(()=>{
    const room=StudioRoom.mount(document.querySelector("#room"),{});
    window.addEventListener("pagehide",room.destroy);
  });
  await idle.close();
  await page.bringToFront();
  await btn(row(9),"Present this answer").click();
  await second.waitForFunction(()=>window.packets[2]?.item_id===9);
  assert.deepEqual(await second.evaluate(()=>window.locks),[]);
  await page.evaluate(()=>document.getElementById("lock-owner").click());
  await second.waitForFunction(()=>window.locks.length===1);
  assert.deepEqual(await second.evaluate(()=>window.locks),[{clear:true}]);
  assert.deepEqual(await second.evaluate(()=>window.packets),[{paired:true},{item_id:8,selection:1},{item_id:9,selection:2},{clear:true}]);
});

test("Speaker Clear and close release local playback. A stale Clear cannot release another answer",async t=>{
  const app=await fixture(t,{nativeStage:true});
  const {page,row}=app;
  const popup=await openSpeaker(page);
  await connectSpeaker(popup);
  await popup.waitForFunction(()=>window.packets[0]?.paired);
  await btn(row(8),"Present this answer").click();
  await popup.waitForFunction(()=>window.packets[1]?.item_id===8);
  await popup.evaluate(()=>{
    window.channel.postMessage({cleared:9,selection:1});
    window.channel.postMessage({presenting:8,selection:1});
  });
  await row(8).getByText("In speaker view").waitFor();
  assert.ok(await btn(row(8),"Play answer").isDisabled());
  await popup.evaluate(()=>window.channel.postMessage({cleared:8,selection:1}));
  await page.getByText("Speaker view is clear.").waitFor();
  assert.ok(await btn(row(8),"Play answer").isEnabled());
  assert.equal(await page.getByText("In speaker view").count(),0);
  await readAloud(app).check();
  await sendQuestion(app);
  await finish(app);
  await btn(row(10),"Stop").waitFor();
  await btn(row(9),"Present this answer").click();
  await popup.waitForFunction(()=>window.packets[2]?.item_id===9);
  await popup.evaluate(()=>window.channel.postMessage({closed:true}));
  await page.getByText("Speaker view disconnected.").waitFor();
  assert.deepEqual((await app.state("audio")).map(a=>a[0]),["play","pause"]);
  assert.ok(await btn(row(9),"Play answer").isEnabled());
  assert.ok(await btn(row(9),"Present this answer").isDisabled());
  assert.deepEqual(await popup.evaluate(()=>window.packets),[{paired:true},{item_id:8,selection:1},{item_id:9,selection:2}]);
});

test("A confirmed receipt survives a failed refresh without allowing duplicate asks",async t=>{
  const app=await fixture(t);
  const {page,question}=app;
  await app.set({failRead:true});
  await question.fill("Please summarize.");
  await btn(page,"Ask").click();
  await page.getByText(/Couldn’t refresh/).waitFor();
  assert.equal(await question.inputValue(),"");
  await question.fill("My next question");
  assert.equal(await btn(page,"Ask").isEnabled(),false);
  await app.set({failRead:false});
  await btn(page,"Retry").click();
  assert.equal(await btn(page,"Ask").isEnabled(),false);
  await page.evaluate(async()=>{
    const f=window.fixture;
    f.items[0].status="cancelled"; await f.update();
  });
  assert.equal(await btn(page,"Ask").isEnabled(),true);
  assert.equal(await question.inputValue(),"My next question");
  assert.equal((await app.state("writes")).length,1);
});

const readAloud=app=>app.page.getByRole("checkbox",{name:"Speak replies here",exact:true});
for (const edited of [false,true]) test("A lost receipt matches the exact request and allows Cancel with "+
    (edited?"a newer typed draft":"a fresh voice draft"),async t=>{
  const app=await fixture(t,{listen:true,enabled:false});
  const {page,row,question}=app;
  await app.set({lostReceipt:true});
  await readAloud(app).check();
  await question.fill("First question");
  await btn(page,"Ask").click();
  await btn(page,"Asking…").waitFor();
  assert.ok(await btn(page,"Microphone").isDisabled());
  await page.evaluate(async()=>{
    const f=window.fixture;
    f.items[0].request_id=crypto.randomUUID();
    await f.update();
  });
  assert.equal(await app.state("aborted"),undefined);
  assert.equal(await question.inputValue(),"First question");
  if (edited) await question.fill("New draft");
  await page.evaluate(async()=>{
    const f=window.fixture;
    f.items[0].request_id=f.submitted;
    await f.update();
  });
  await btn(page,"Ask").waitFor();
  assert.ok(await app.state("aborted"));
  assert.equal(await question.inputValue(),edited?"New draft":"");
  assert.ok(await btn(page,"Microphone").isEnabled());
  assert.ok(await btn(row(10),"Cancel question").isEnabled());
  if (!edited) {
    await btn(page,"Microphone").click();
    await page.getByRole("checkbox",{name:/Everyone who may be heard/}).check();
    await btn(page,"Start microphone").click();
    await btn(page,"Finish question").waitFor();
    await page.evaluate(()=>window.fixture.port.onmessage({data:new Int16Array(16000).fill(1).buffer}));
    await btn(page,"Finish question").click();
    await btn(page,"Transcribe on this Mac").click();
    await page.getByText("Review the question, then press Ask.").waitFor();
    assert.equal(await question.inputValue(),"What changed at the workshop?");
  }
  await btn(row(10),"Cancel question").click();
  await row(10).getByText("Question cancelled.").waitFor();
  await app.set({lostReceipt:false});
  if (!edited) await question.fill("First question");
  await btn(page,"Ask").click();
  await row(11).waitFor();
  assert.deepEqual(await app.state("writes"),[
    {action:"ask",member_id:"coordinator",body:"First question"},
    {action:"cancel_ask",item_id:10},
    {action:"ask",member_id:"coordinator",body:edited?"New draft":"First question"}
  ]);
  assert.deepEqual(await app.state("audio"),[]);
});

test("A matching GET after a dropped POST releases its old receipt and preserves later edits",async t=>{
  const app=await fixture(t);
  const {page,question}=app;
  await app.set({dropResponse:true,delayRead:true});
  await question.fill("First question");
  await btn(page,"Ask").click();
  await page.getByText("The response was dropped.").waitFor();
  await question.fill("New question");
  await page.evaluate(()=>window.fixture.releaseRead());
  await btn(app.row(10),"Cancel question").waitFor();
  assert.equal(await app.state("released"),(await app.state("items"))[0].request_id);
  assert.equal(await question.inputValue(),"New question");
  assert.ok(await btn(app.row(10),"Cancel question").isEnabled());
  assert.equal((await app.state("writes")).length,1);
});

test("An unanswered request times out without spending again or losing the unconfirmed draft",async t=>{
  const app=await fixture(t);
  const {page,question}=app;
  await page.clock.install();
  await app.set({lostReceipt:true});
  await question.fill("Hold for review");
  await btn(page,"Ask").click();
  await page.evaluate(()=>window.fixture.items.shift());
  await page.clock.fastForward(35000);
  await page.getByText("The request was interrupted.").waitFor();
  assert.deepEqual(await app.state("writes"),[{action:"ask",member_id:"coordinator",body:"Hold for review"}]);
  assert.equal(await question.inputValue(),"Hold for review");
  assert.ok(await btn(page,"Ask").isEnabled());
});

test("Only a deliberate Ask can spend allowance. Keyboard, form and voice controls preserve the draft",async t=>{
  const app=await fixture(t,{enabled:false,listen:true});
  const {page,question}=app;
  await question.fill("Please keep this draft.");
  await page.keyboard.press("Tab");
  assert.ok(await readAloud(app).evaluate(el=>document.activeElement===el));
  await page.keyboard.press("Enter");
  await page.keyboard.press("Space");
  assert.ok(await readAloud(app).isChecked());
  await page.keyboard.press("Space");
  await page.locator(".or-composer").evaluate(form=>form.requestSubmit());
  await btn(page,"Ask").evaluate(el=>el.click());
  await btn(page,"Microphone").click();
  await page.locator(".ol-permission input").press("Enter");
  assert.deepEqual(await app.state("writes"),[]);
  assert.equal(await question.inputValue(),"Please keep this draft.");
  await btn(page,"Ask").press("Enter");
  await app.row(10).waitFor();
  assert.deepEqual(await app.state("writes"),[{action:"ask",member_id:"coordinator",body:"Please keep this draft."}]);
});
async function sendQuestion(app,body="What happens next?") {
  await app.question.fill(body);
  await btn(app.page,"Ask").click();
  await app.row(10).waitFor();
}
async function finish(app) {
  await app.page.evaluate(async()=>{
    const f=window.fixture;
    Object.assign(f.items[0],{status:"answered",answer:"Here’s the next step."});
    await f.update();
  });
}

for (const [width,viewport] of [[300,320],[1180,1240]]) {
  test("One isolated question while stopped, specific refusal while running, cancellation at "+width+"px",async t=>{
    const app=await fixture(t,{width,viewport,enabled:false});
    const {page,row,question}=app;
    await app.set({canAsk:true});
    await app.update();
    await question.fill("A single question");
    await page.getByText(/One Astra reply uses your Codex allowance. The rest of the team stays stopped/).waitFor();
    assert.equal(await btn(page,"Ask").isEnabled(),true);
    await app.fits();
    await app.shot("isolated-"+width);
    await btn(page,"Ask").click();
    await row(10).getByText("Waiting for an Astra turn…").waitFor();
    await app.shot("pending-"+width);
    const bounds=await btn(row(10),"Cancel question").boundingBox();
    assert.ok(bounds.width>95 && bounds.height<52);
    await question.fill("Draft for later");
    await app.set({delayWrite:true});
    await btn(row(10),"Cancel question").click();
    assert.equal(await btn(row(10),"Cancelling…").isDisabled(),true);
    await page.locator(".or-composer").evaluate(form=>form.requestSubmit());
    await app.update();
    await page.evaluate(()=>window.fixture.releaseWrite());
    await row(10).getByText("Question cancelled.").waitFor();
    assert.equal(await btn(row(10),"Cancel question").count(),0);
    assert.equal(await question.inputValue(),"Draft for later");
    assert.equal(await btn(page,"Ask").isEnabled(),true);
    assert.deepEqual(await app.state("writes"),[
      {action:"ask",member_id:"coordinator",body:"A single question"},
      {action:"cancel_ask",item_id:10}
    ]);
    await app.set({enabled:true,canAsk:false,reason:"Astra is waiting for more allowance."});
    await app.update();
    await page.getByText("Astra is waiting for more allowance.",{exact:true}).waitFor();
    assert.equal(await btn(page,"Ask").isEnabled(),false);
    assert.deepEqual(await app.state("audio"),[]);
    await app.fits();
  });
}

test("Speak replies starts off and plays the matching new answer once, never old or unrelated answers",async t=>{
  const app=await fixture(t);
  const {page,row}=app;
  assert.equal(await readAloud(app).isChecked(),false);
  await readAloud(app).check();
  await app.update();
  assert.deepEqual(await app.state("audio"),[]);
  await sendQuestion(app);
  await app.update();
  assert.deepEqual(await app.state("audio"),[]);
  await page.evaluate(async()=>{
    const f=window.fixture;
    f.items[1].answer="Unrelated answer changed.";
    await f.update();
  });
  assert.deepEqual(await app.state("audio"),[]);
  await finish(app);
  await app.update();
  assert.deepEqual(await app.state("audio"),[["play","/api/private/organization/voice?item=10"]]);
  assert.deepEqual(await app.state("broadcast"),[]);
  await btn(row(10),"Stop").click();
  await app.update();
  assert.equal((await app.state("audio")).length,2);
  await page.evaluate(async()=>{const f=window.fixture;f.view.destroy();f.attach();await f.update();});
  assert.equal(await readAloud(app).isChecked(),false);
  assert.equal((await app.state("audio")).length,2);
});

test("Turning on sound while a question is pending cannot opt that question in retrospectively",async t=>{
  const app=await fixture(t);
  await sendQuestion(app);
  await readAloud(app).check();
  await finish(app);
  assert.deepEqual(await app.state("audio"),[]);
});

test("A fast answer arriving before its receipt is played only after confirmation. Unchecking stops playback.",async t=>{
  const app=await fixture(t);
  await readAloud(app).check();
  await app.set({immediate:true});
  await sendQuestion(app);
  await btn(app.row(10),"Stop").waitFor();
  await readAloud(app).uncheck();
  assert.deepEqual((await app.state("audio")).map(a=>a[0]),["play","pause"]);
  assert.deepEqual(await app.state("broadcast"),[]);
});

test("Cancellation that fails to refresh never enables another paid question until the room confirms",async t=>{
  const app=await fixture(t);
  const {page,row,question}=app;
  await readAloud(app).check();
  await sendQuestion(app);
  await app.set({failRead:true});
  await btn(row(10),"Cancel question").click();
  await page.getByText(/Couldn’t refresh/).waitFor();
  await question.fill("Another question");
  assert.equal(await btn(page,"Ask").isEnabled(),false);
  assert.equal(await btn(row(10),"Checking cancellation…").isDisabled(),true);
  await app.set({failRead:false});
  await btn(page,"Retry").click();
  assert.equal(await btn(page,"Ask").isEnabled(),true);
  assert.equal((await app.state("writes")).length,2);
  assert.deepEqual(await app.state("audio"),[]);
});

test("Blocked automatic playback offers a manual Play answer button, with no replay on refresh",async t=>{
  const app=await fixture(t);
  await readAloud(app).check();
  await sendQuestion(app);
  await app.set({failPlay:true});
  await finish(app);
  await app.row(10).getByText(/Press Play answer/).waitFor();
  await app.set({failPlay:false});
  await app.update();
  assert.equal((await app.state("audio")).length,2);
  await btn(app.row(10),"Play answer").click();
  assert.equal((await app.state("audio")).length,3);
});

for (const transition of ["hide","tab","lock","retry","uncheck","failed read","cancel attempt"]) {
  test("A pending reply never starts speaking after "+transition,async t=>{
    const app=await fixture(t);
    const {page,row}=app;
    await readAloud(app).check();
    if (transition==="retry") {
      await app.set({failWrite:true});
      await app.question.fill("What happens next?");
      await btn(page,"Ask").click();
      await page.getByText("The request was interrupted.").waitFor();
      await app.set({failWrite:false});
    }
    await sendQuestion(app);
    if (transition==="hide") {
      await page.evaluate(()=>window.fixture.view.hide());
      await app.update();
    } else if (transition==="tab") {
      await page.evaluate(()=>{
        Object.defineProperty(document,"hidden",{configurable:true,value:true});
        document.dispatchEvent(new Event("visibilitychange")); delete document.hidden;
        document.dispatchEvent(new Event("visibilitychange"));
      });
    } else if (transition==="lock") {
      await page.evaluate(()=>document.getElementById("lock-owner").click());
    } else if (transition==="uncheck") {
      await readAloud(app).uncheck();
      await readAloud(app).check();
    } else if (transition==="failed read") {
      await app.set({failRead:true});
      await app.update();
      await app.set({failRead:false});
    } else if (transition==="cancel attempt") {
      await app.set({failWrite:true});
      await btn(row(10),"Cancel question").click();
      await page.getByText("The request was interrupted.").waitFor();
    }
    await finish(app);
    await app.update();
    await btn(row(10),"Play answer").waitFor();
    assert.deepEqual(await app.state("audio"),[]);
    assert.deepEqual(await app.state("broadcast"),[]);
  });
}

test("A receipt for a historical item never replays that item, even with the same question",async t=>{
  const app=await fixture(t);
  await readAloud(app).check();
  await app.set({replay:8});
  await app.question.fill("What should we cover today?");
  await btn(app.page,"Ask").click();
  await app.update();
  assert.deepEqual(await app.state("audio"),[]);
});

test("Muted native playback requests only the new answer after one explicit opt-in",async t=>{
  const app=await fixture(t,{native:true,enabled:false});
  await app.set({canAsk:true});
  await app.update();
  await readAloud(app).check();
  await sendQuestion(app);
  assert.deepEqual(app.voices,[]);
  await finish(app);
  await app.row(10).getByText("Playing",{exact:true}).waitFor();
  await btn(app.row(10),"Stop").click();
  await app.update();
  assert.deepEqual(app.voices,[origin+"/api/private/organization/voice?item=10"]);
  assert.deepEqual(await app.state("broadcast"),[]);
});

test("A failed turn shows the server's specific issue and never speaks",async t=>{
  const app=await fixture(t);
  await readAloud(app).check();
  await sendQuestion(app);
  await app.page.evaluate(async()=>{
    const f=window.fixture;
    Object.assign(f.items[0],{status:"cancelled",issue:"Reply timed out. Ask again when ready."});
    await f.update();
  });
  await app.row(10).getByText("Reply timed out. Ask again when ready.").waitFor();
  assert.deepEqual(await app.state("audio"),[]);
});

// Isolate the owner form contract from the separate local capture component.
// No browser capture APIs or audio devices are used.
async function localInput(app) {
  await app.page.evaluate(async()=>{
    const f=window.fixture;
    f.sessions=[];
    f.canListen=true;
    window.StudioListen={
      mount(host,handlers) {
        const record={handlers,stops:0,destroyed:false};
        f.sessions.push(record);
        f.current=record;
        const start=document.createElement("button");
        start.type="button";start.textContent="Fixture capture";
        start.onclick=()=>{record.began=handlers.begin();};
        host.append(start);
        return {
          stop(){ record.stops++; handlers.end(); },
          destroy(){ record.destroyed=true; host.replaceChildren(); },
          update(){ record.allowed=handlers.canListen(); }
        };
      }
    };
    await f.update();
  });
}

test("Local capture keeps typed text, allows review only, and survives polling while controls are disabled",async t=>{
  const app=await fixture(t,{width:300,viewport:320});
  const {page,row,question}=app;
  await localInput(app);
  assert.equal(await btn(page,"Dictate").count(),0);
  await question.fill("Typed first.");
  await btn(row(9),"Play answer").click();
  await btn(page,"Fixture capture").click();
  assert.deepEqual((await app.state("audio")).map(entry=>entry[0]),["play","pause"]);
  assert.equal(await btn(row(9),"Play answer").isDisabled(),true);
  assert.equal(await btn(row(9),"Present this answer").isDisabled(),true);
  assert.equal(await btn(page,"Ask").isDisabled(),true);
  await page.locator(".or-composer").evaluate(form=>form.requestSubmit());
  await app.update();
  assert.deepEqual(await page.evaluate(()=>{
    const s=window.fixture.current;
    return [s.began,s.allowed,s.handlers.canListen(),s.handlers.begin(),typeof s.handlers.request];
  }),[true,true,true,false,"function"]);
  await question.fill("Typed during transcription.");
  const results=await page.evaluate(()=>{
    const {transcript,end}=window.fixture.current.handlers;
    const first=transcript(" Spoken words. ");
    const duplicate=transcript("Should be ignored");
    end(); return [first,duplicate,transcript("Also ignored")];
  });
  assert.deepEqual(results,[true,false,false]);
  assert.equal(await question.inputValue(),"Typed during transcription. Spoken words.");
  assert.equal(await btn(page,"Ask").isEnabled(),true);
  assert.equal(await btn(row(9),"Play answer").isEnabled(),true);
  assert.deepEqual(await app.state("writes"),[]);
  assert.deepEqual(await app.state("mic"),[]);
  assert.deepEqual(await app.state("broadcast"),[]);
  await app.fits();
  await btn(page,"Ask").click();
  assert.deepEqual(await app.state("writes"),[
    {action:"ask",member_id:"coordinator",body:"Typed during transcription. Spoken words."}
  ]);
});

test("Stale captures cannot write to another member, hidden room, newer recording, or locked session",async t=>{
  const app=await fixture(t);
  const {page,question,person}=app;
  await localInput(app);
  await question.fill("Coordinator only.");
  await btn(page,"Fixture capture").click();
  await person("engineering").click();
  await btn(page,"Fixture capture").click();
  assert.deepEqual(await page.evaluate(()=>{
    const [old,current]=window.fixture.sessions;
    old.handlers.end();
    return [old.stops,old.destroyed,old.handlers.canListen(),old.handlers.transcript("late"),current.handlers.canListen()];
  }),[1,true,false,false,true]);
  assert.equal(await question.inputValue(),"");
  await question.fill("Engineering only.");
  await page.evaluate(()=>window.fixture.view.hide());
  await app.update();
  await btn(page,"Fixture capture").click();
  assert.equal(await page.evaluate(()=>window.fixture.sessions[1].handlers.transcript("after hide")),false);
  assert.equal(await question.inputValue(),"Engineering only.");
  assert.equal(await btn(page,"Ask").isDisabled(),true);
  await page.evaluate(()=>window.fixture.view.destroy());
  assert.deepEqual(await page.evaluate(()=>{
    const latest=window.fixture.current;
    return [latest.stops,latest.destroyed,latest.handlers.canListen(),latest.handlers.transcript("after lock")];
  }),[1,true,false,false]);
  assert.equal(await page.locator("#room").innerHTML(),"");
  assert.deepEqual(await app.state("writes"),[]);
});

test("An explicit local voice policy never falls back to browser speech recognition",async t=>{
  const app=await fixture(t);
  const {page,question}=app;
  await question.fill("Keep this text.");
  await btn(page,"Dictate").click();
  await btn(page,"Start dictation").click();
  await app.set({canListen:true});
  await app.update();
  assert.equal(await btn(page,"Dictate").count(),0);
  assert.deepEqual(await app.state("mic"),["start","abort"]);
  await localInput(app);
  await btn(page,"Fixture capture").click();
  await app.set({canListen:false});
  await app.update();
  assert.equal(await btn(page,"Dictate").count(),0);
  assert.equal(await btn(page,"Fixture capture").count(),0);
  assert.equal(await page.evaluate(()=>window.fixture.current.handlers.transcript("late")),false);
  assert.equal(await question.inputValue(),"Keep this text.");
  assert.equal(await btn(page,"Ask").isEnabled(),true);
});

test("Overlength local text remains reviewable, with Ask disabled until shortened",async t=>{
  const app=await fixture(t);
  const {page,question}=app;
  await localInput(app);
  await question.fill("Keep.");
  await btn(page,"Fixture capture").click();
  await page.evaluate(()=>{
    const {transcript,end}=window.fixture.current.handlers;
    transcript("a".repeat(800)); end();
  });
  assert.equal(await question.inputValue(),"Keep. "+"a".repeat(800));
  assert.equal(await btn(page,"Ask").isDisabled(),true);
  await page.getByText(/Shorten the question to 800/).waitFor();
  await question.fill("Reviewed version.");
  assert.equal(await btn(page,"Ask").isEnabled(),true);
  assert.deepEqual(await app.state("writes"),[]);
});

for (const [device,width,viewport] of [["mic",300,320],["tab",1180,1240]]) {
  test("Integrated local "+device+" controls use simulated capture and leave a reviewable question",async t=>{
    const app=await fixture(t,{width,viewport,listen:true,enabled:false});
    const {page,question}=app;
    await app.shot("local-"+width);
    assert.equal(await btn(page,"Dictate").count(),0);
    await question.fill("Before we begin.");
    await btn(page,device==="mic"?"Microphone":"Meet tab audio").click();
    const start=btn(page,device==="mic"?"Start microphone":"Choose Meet tab");
    assert.equal(await start.isDisabled(),true);
    assert.equal(await app.state("device"),undefined);
    await app.fits();
    await app.shot("local-consent-"+width);
    await page.getByRole("checkbox",{name:/Everyone who may be heard/}).check();
    await start.click();
    await btn(page,"Finish question").waitFor();
    assert.equal(await btn(page,"Ask").isDisabled(),true);
    assert.equal(await app.state("device"),device);
    await app.update();
    await page.evaluate(()=>window.fixture.port.onmessage({data:new Int16Array(16000).fill(1).buffer}));
    await btn(page,"Finish question").click();
    assert.equal(await page.evaluate(()=>window.fixture.track.readyState),"ended");
    assert.deepEqual(await app.state("reads"),["/organization/room","/organization/room"]);
    await btn(page,"Transcribe on this Mac").click();
    await page.getByText("Review the question, then press Ask.").waitFor();
    assert.equal(await question.inputValue(),"Before we begin. What changed at the workshop?");
    assert.equal((await app.state("reads")).at(-1),"/organization/transcribe");
    assert.deepEqual(await app.state("writes"),[]);
    await app.fits();
    await app.shot("local-review-"+width);
    await btn(page,"Ask").click();
    await btn(app.row(10),"Cancel question").waitFor();
    await app.shot("local-pending-"+width);
    assert.deepEqual(await app.state("writes"),[
      {action:"ask",member_id:"coordinator",body:"Before we begin. What changed at the workshop?"}
    ]);
  });
}

test("A late Clear cannot dismiss a second selection of the same answer",async t=>{
  const app=await fixture(t,{nativeStage:true});
  const {page,row}=app;
  const popup=await openSpeaker(page);
  await connectSpeaker(popup);
  await popup.waitForFunction(()=>window.packets[0]?.paired);
  await btn(row(8),"Present this answer").click();
  await popup.waitForFunction(()=>window.packets[1]?.selection===1);
  await btn(row(8),"Present this answer").click();
  await popup.waitForFunction(()=>window.packets[2]?.selection===2);
  await popup.evaluate(()=>{
    window.channel.postMessage({cleared:8,selection:1});
    window.channel.postMessage({presenting:8,selection:2});
  });
  await row(8).getByText("In speaker view").waitFor();
  assert.ok(await btn(row(8),"Play answer").isDisabled());
  assert.ok(await btn(page,"Clear speaker view").isVisible());
  await popup.evaluate(()=>window.channel.postMessage({cleared:8,selection:2}));
  await page.getByText("Speaker view is clear.").waitFor();
  assert.ok(await btn(row(8),"Play answer").isEnabled());
});
