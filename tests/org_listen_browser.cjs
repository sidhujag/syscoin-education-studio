// No real capture devices, meetings, servers, saved audio or speech providers.
// One fixture runs the actual worklet against a silent-output, generated signal.
const {test,before,after}=require("node:test");
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright-core");
let browser;
before(async()=>{ browser=await chromium.launch({executablePath:process.env.CHROME_PATH}); });
after(async()=>{ await browser?.close(); });

async function fixture(t,config={}) {
  const p=await browser.newPage({serviceWorkers:"block",viewport:{width:config.width||640,height:760}});
  p.setDefaultTimeout(3500);
  const errors=[];
  p.on("pageerror",e=>errors.push(e.message));
  t.after(async()=>{ await p.close(); assert.deepEqual(errors,[]); });
  const origin=config.remote ? "https://room.invalid" : "http://localhost:39878";
  await p.route("**/*",r=>{
    const u=new URL(r.request().url());
    if (u.origin===origin && r.request().method()==="GET") {
      if (u.pathname==="/") return r.fulfill({contentType:"text/html; charset=utf-8",
        body:'<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">' +
          '<link rel="stylesheet" href="/organization.css"><link rel="stylesheet" href="/org-listen.css">' +
          '<script defer src="/org-listen.js"></script><main class="shell"><form><div id="host"></div></form></main>'});
      if (["/organization.css","/org-listen.js","/org-listen.css"].includes(u.pathname))
        return r.fulfill({path:path.join(__dirname,"../web",u.pathname)});
    }
    errors.push(r.request().method()+" "+u.href);
    return r.abort();
  });
  await p.addInitScript(config=>{
    const state=window.state={ok:true,begin:0,end:0,tracks:[],prompts:[],calls:[],texts:[],aborts:0,submitted:0};
    window.SpeechRecognition=window.webkitSpeechRecognition=class {
      constructor(){ throw Error("Browser recognition must never be used"); }
    };
    window.CaptureController=class { setFocusBehavior(v){ state.focus=v; } };
    const makeTrack=kind=>{
      const track={kind,enabled:true,readyState:"live",getSettings:()=>({displaySurface:config.surface||"browser"}),
        stop(){ this.readyState="ended"; }};
      state.tracks.push(track);
      return track;
    };
    const capture=async (mode,opts)=>{
      state.prompts.push({mode,opts});
      if (config.deny) throw new DOMException("Private data",config.deny===true ? "NotAllowedError" : config.deny);
      if (config.delay) await new Promise(resolve=>{ window.allow=resolve; });
      const tracks=mode==="tab" ? [makeTrack("video")] : [];
      if (config.signal) {
        const ctx=window.generator=new AudioContext({sampleRate:48000,sinkId:{type:"none"}});
        const merge=ctx.createChannelMerger(2), sink=ctx.createMediaStreamDestination();
        [0.25,0.5].forEach((value,index)=>{
          const source=ctx.createConstantSource();
          source.offset.value=value;
          source.connect(merge,0,index);
          source.start();
        });
        merge.connect(sink);
        await ctx.resume();
        const track=sink.stream.getAudioTracks()[0];
        state.tracks.push(track);
        tracks.push(track);
      } else {
        if (!config.noAudio) tracks.push(makeTrack("audio"));
        if (config.extra) tracks.push(makeTrack("audio"));
      }
      return {getTracks:()=>tracks};
    };
    Object.defineProperty(navigator,"mediaDevices",{value:{
      enumerateDevices:async()=>config.inputs || [],
      getDisplayMedia:opts=>capture("tab",opts),
      getUserMedia:opts=>capture("mic",opts)
    }});
    if (!config.signal) {
      window.MediaStream=class { constructor(tracks){ state.sources=tracks.map(t=>t.kind); } };
      window.AudioContext=class {
        constructor(options) {
          this.sampleRate=options.sampleRate; state.rate=this.sampleRate;
          this.audioWorklet={addModule:async url=>{
            if (config.noWorklet) throw Error("Audio worklet unavailable");
            state.module=url;
            if (config.stall) await new Promise(resolve=>{ window.loaded=resolve; });
          }};
        }
        async resume(){ this.state="running"; }
        createMediaStreamSource(){ return {connect(){},disconnect(){}}; }
        async close(){ state.closed=(state.closed||0)+1; }
      };
      window.AudioWorkletNode=class {
        constructor(ctx,name,opts) {
          state.options=opts;
          this.port=window.port={close(){}};
        }
        disconnect(){}
      };
      window.feed=(size=16000,value=97)=>{
        const buffer=new Uint8Array(size*2).fill(value);
        window.port.onmessage?.({data:buffer.buffer});
      };
    }
  },config);
  await p.goto(origin);
  if (config.clock) await p.clock.install();
  await p.evaluate(config=>{
    document.querySelector("form").onsubmit=e=>{ e.preventDefault(); state.submitted++; };
    window.listener=window.StudioListen.mount(document.getElementById("host"),{
      canListen:()=>state.ok,begin(){state.begin++; return !config.refuse;},end(){state.end++;},
      transcript(text){ state.texts.push(text); },
      request(path,body,{signal}){
        const pcm=atob(body.pcm), mid=Math.floor(pcm.length/4)*2;
        const sample=pcm.charCodeAt(mid)+256*pcm.charCodeAt(mid+1);
        state.calls.push({path,keys:Object.keys(body),bytes:pcm.length,sample,canonical:btoa(pcm)===body.pcm});
        signal.addEventListener("abort",()=>state.aborts++);
        return new Promise((resolve,reject)=>{ window.respond=resolve; window.fail=reject; });
      }
    });
  },config);
  return p;
}

const button=(p,name)=>p.getByRole("button",{name,exact:true});
async function start(p,mode="tab") {
  await button(p,mode==="tab" ? "Meet tab audio" : "Microphone").click();
  await p.getByRole("checkbox").check();
  await button(p,mode==="tab" ? "Choose Meet tab" : "Start microphone").click();
}
async function review(p) {
  await start(p);
  await button(p,"Finish question").waitFor();
  await p.evaluate(()=>feed());
  await button(p,"Finish question").click();
}
const snapshot=p=>p.evaluate(()=>({...state,tracks:state.tracks.map(t=>t.readyState)}));

test("Microphone errors name the blocked step without exposing device details",async t=>{
  for (const [options,reason] of [
    [{deny:true},/Privacy & Security/],
    [{deny:"NotFoundError"},/No matching microphone/],
    [{deny:"NotReadableError"},/microphone couldn’t start/],
    [{noWorklet:true},/local audio processor/]
  ]) {
    const p=await fixture(t,options);
    await start(p,"mic");
    await button(p,"Microphone").waitFor();
    assert.match(await p.textContent("#host"),reason);
    assert.doesNotMatch(await p.textContent("#host"),/Private data/);
    assert.equal((await snapshot(p)).calls.length,0);
  }
});

test("A microphone choice is local and silent Meet output points to the microphone",async t=>{
  const p=await fixture(t,{inputs:[{kind:"audioinput",deviceId:"micA",label:"Headset"}],width:320});
  await button(p,"Microphone").click();
  await p.getByLabel("Microphone input").selectOption({label:"Headset"});
  await p.getByRole("checkbox").check();
  await button(p,"Start microphone").click();
  await button(p,"Finish question").waitFor();
  assert.equal((await snapshot(p)).prompts[0].opts.audio.deviceId.exact,"micA");
  await p.evaluate(()=>feed());
  await p.waitForFunction(()=>document.querySelector("meter").value>0);
  await button(p,"Discard").click();
  await start(p);
  await button(p,"Finish question").waitFor();
  await p.evaluate(()=>feed(16000,0));
  await button(p,"Finish question").click();
  assert.match(await p.textContent("#host"),/Microphone for your own voice/);
  assert.equal((await snapshot(p)).calls.length,0);
});

test("Tab capture needs fresh consent, never uses video, and sends only on explicit transcription",async t=>{
  const p=await fixture(t,{width:320});
  await button(p,"Meet tab audio").click();
  const choose=button(p,"Choose Meet tab");
  assert.ok(await choose.isDisabled());
  await p.getByRole("checkbox").press("Enter");
  assert.equal((await snapshot(p)).submitted,0);
  await p.getByRole("checkbox").evaluate(el=>el.click());
  assert.ok(await choose.isDisabled());
  await p.getByRole("checkbox").check();
  await choose.evaluate(el=>el.click());
  assert.equal((await snapshot(p)).prompts.length,0);
  await choose.click();
  await button(p,"Finish question").waitFor();
  let s=await snapshot(p);
  assert.deepEqual(s.tracks,["ended","live"]);
  assert.equal(s.prompts.length,1);
  const opts=s.prompts[0].opts;
  assert.equal(opts.video.displaySurface,"browser");
  for (const option of ["surfaceSwitching","selfBrowserSurface","monitorTypeSurfaces","systemAudio","windowAudio"])
    assert.equal(opts[option],"exclude");
  assert.equal(s.focus,"no-focus-change");
  assert.deepEqual(s.sources,["audio"]);
  assert.equal(s.rate,16000);
  assert.equal(s.options.channelCount,1);
  assert.equal(s.options.numberOfOutputs,0);
  await p.evaluate(()=>feed());
  await button(p,"Finish question").click();
  s=await snapshot(p);
  assert.deepEqual(s.tracks,["ended","ended"]);
  assert.equal(s.calls.length,0);
  assert.equal(s.closed,1);
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  const transcribe=button(p,"Transcribe on this Mac");
  await transcribe.evaluate(b=>b.click());
  assert.equal((await snapshot(p)).calls.length,0);
  await transcribe.click();
  assert.deepEqual((await snapshot(p)).calls,[{path:"/organization/transcribe",keys:["pcm"],bytes:32000,sample:0x6161,canonical:true}]);
  await p.evaluate(()=>respond({text:"  What changed?  "}));
  await button(p,"Meet tab audio").waitFor();
  s=await snapshot(p);
  assert.deepEqual(s.texts,["What changed?"]);
  assert.deepEqual([s.begin,s.end,s.submitted,s.aborts],[1,1,0,0]);
  await button(p,"Meet tab audio").click();
  assert.ok(!(await p.getByRole("checkbox").isChecked()));
  assert.ok(await choose.isDisabled());
});

test("The actual worklet downmixes synthetic stereo to 16 kHz little-endian mono",async t=>{
  const p=await fixture(t,{signal:true});
  await p.evaluate(source=>{
    // Audio worklet module requests bypass page.route in Chromium. Exercise the
    // same module bytes in memory without opening a server or a real device.
    const load=AudioWorklet.prototype.addModule;
    AudioWorklet.prototype.addModule=async function(url) {
      if (url!==location.origin+"/org-listen.js") throw Error("Unexpected module");
      const local=URL.createObjectURL(new Blob([source],{type:"text/javascript"}));
      try { return await load.call(this,local); }
      finally { URL.revokeObjectURL(local); }
    };
  },require("node:fs").readFileSync(path.join(__dirname,"../web/org-listen.js"),"utf8"));
  await start(p,"mic");
  await button(p,"Finish question").waitFor();
  await p.waitForTimeout(900);
  await button(p,"Finish question").click();
  await button(p,"Transcribe on this Mac").click();
  const s=await snapshot(p);
  assert.equal(s.prompts[0].mode,"mic");
  assert.equal(s.prompts[0].opts.video,false);
  assert.deepEqual(s.tracks,["ended"]);
  assert.ok(s.calls[0].bytes>=16000 && s.calls[0].bytes<=60000,JSON.stringify(s.calls[0]));
  assert.ok(Math.abs(s.calls[0].sample-12288)<10,JSON.stringify(s.calls[0]));
  await p.evaluate(async()=>{ await generator.close(); respond({text:"A draft"}); });
});

test("Windows, missing audio, extra tracks and setup failures never trigger a mic fallback",async t=>{
  for (const options of [{surface:"window"},{surface:"monitor"},{noAudio:true},{extra:true},{deny:true},{noWorklet:true}]) {
    const p=await fixture(t,options);
    await start(p);
    await button(p,"Meet tab audio").waitFor();
    const s=await snapshot(p);
    assert.ok(s.tracks.every(state=>state==="ended"));
    assert.deepEqual(s.prompts.map(q=>q.mode),["tab"]);
    assert.deepEqual([s.calls.length,s.texts.length,s.end,s.closed],[0,0,1,1]);
  }
});

test("The 30-second boundary stops tracks without sending. The unsubmitted clip expires.",async t=>{
  const p=await fixture(t,{clock:true});
  await start(p,"mic");
  await button(p,"Finish question").waitFor();
  await p.evaluate(()=>feed());
  await p.clock.fastForward(30001);
  await button(p,"Transcribe on this Mac").waitFor();
  assert.deepEqual((await snapshot(p)).tracks,["ended"]);
  await p.clock.fastForward(60001);
  await button(p,"Meet tab audio").waitFor();
  assert.equal((await snapshot(p)).calls.length,0);
  await start(p);
  await button(p,"Finish question").waitFor();
  await p.evaluate(()=>feed(480000));
  await button(p,"Transcribe on this Mac").click();
  assert.equal((await snapshot(p)).calls[0].bytes,960000);
  await p.clock.fastForward(35001);
  await p.evaluate(()=>respond({text:"Too late"}));
  assert.equal((await snapshot(p)).aborts,1);
  assert.deepEqual((await snapshot(p)).texts,[]);
});

test("Opening the picker does not authorize late tracks after cancel or destruction",async t=>{
  for (const action of ["cancel","destroy"]) {
    const p=await fixture(t,{delay:true});
    await start(p);
    if (action==="cancel") await button(p,"Cancel").click();
    else await p.evaluate(()=>listener.destroy());
    await p.evaluate(()=>allow());
    const s=await snapshot(p);
    assert.deepEqual(s.tracks,["ended","ended"]);
    assert.equal(s.end,1);
    assert.equal(s.calls.length,0);
    if (action==="destroy") assert.equal(await p.locator("#host > *").count(),0);
  }
});

test("A stalled worklet cannot keep the audio source open or restart after timeout",async t=>{
  const p=await fixture(t,{clock:true,stall:true});
  await start(p);
  await p.waitForFunction(()=>!!window.loaded);
  assert.deepEqual((await snapshot(p)).tracks,["ended","live"]);
  await p.clock.fastForward(30001);
  await p.evaluate(()=>loaded());
  await button(p,"Meet tab audio").waitFor();
  const s=await snapshot(p);
  assert.deepEqual(s.tracks,["ended","ended"]);
  assert.deepEqual([s.end,s.closed,s.calls.length],[1,1,0]);
});

test("Discard, no audio, track loss, hiding the page and member changes erase buffered sound",async t=>{
  const p=await fixture(t);
  for (const action of ["discard","short","silence","ended","hidden","switch","pagehide"]) {
    await start(p);
    await button(p,"Finish question").waitFor();
    await p.evaluate(action=>{
      feed(action==="short" ? 7999 : 16000,action==="silence" ? 0 : 64);
      if (action==="ended") state.tracks.at(-1).onended();
      if (action==="hidden") {
        Object.defineProperty(document,"hidden",{configurable:true,value:true});
        document.dispatchEvent(new Event("visibilitychange"));
        delete document.hidden;
      }
      if (action==="switch") { state.ok=false; listener.update(); state.ok=true; listener.update(); }
      if (action==="pagehide") window.dispatchEvent(new PageTransitionEvent("pagehide"));
    },action);
    if (["discard","short","silence"].includes(action)) await button(p,"Finish question").click();
    if (action==="discard") await button(p,"Discard").click();
    await button(p,"Meet tab audio").waitFor();
    const s=await snapshot(p);
    assert.ok(s.tracks.every(track=>track==="ended"));
    assert.equal(s.calls.length,0);
    assert.equal(s.begin,s.end);
  }
});

test("Canceled or failed transcription cannot submit or deliver a late question",async t=>{
  const p=await fixture(t);
  for (const action of ["cancel","switch","server","empty","oversize","destroy"]) {
    await review(p);
    await button(p,"Transcribe on this Mac").click();
    if (action==="cancel") await button(p,"Cancel").click();
    await p.evaluate(action=>{
      if (action==="destroy") listener.destroy();
      if (action==="switch") { state.ok=false; listener.update(); state.ok=true; listener.update(); }
      if (action==="server") fail(Error("Private data"));
      else respond({text:action==="empty" ? "" : action==="oversize" ? "x".repeat(1201) : "Wrong speaker"});
    },action);
    if (action!=="destroy") await button(p,"Microphone").waitFor();
    assert.doesNotMatch(await p.textContent("#host"),/Private data/);
  }
  const s=await snapshot(p);
  assert.deepEqual([s.aborts,s.submitted,s.texts.length,s.begin,s.end],[4,0,0,6,6]);
});

test("Long review text stays editable and a canceled turn never populates its successor",async t=>{
  const p=await fixture(t);
  await review(p);
  await button(p,"Transcribe on this Mac").click();
  await p.evaluate(()=>{ window.older=respond; });
  await button(p,"Cancel").click();
  await review(p);
  await button(p,"Transcribe on this Mac").click();
  await p.evaluate(()=>older({text:"Canceled question"}));
  assert.deepEqual((await snapshot(p)).texts,[]);
  await p.evaluate(()=>respond({text:"x".repeat(900)}));
  const s=await snapshot(p);
  assert.deepEqual(s.texts,["x".repeat(900)]);
  assert.equal(s.submitted,0);
  assert.equal(await p.evaluate(()=>localStorage.length+sessionStorage.length),0);
});

test("Non-loopback origins and a refused owner session cannot start capture",async t=>{
  const remote=await fixture(t,{remote:true});
  assert.equal(await remote.locator("button").count(),0);
  assert.match(await remote.locator("#host").innerText(),/Mac Dictation/);
  const refused=await fixture(t,{refuse:true});
  await start(refused);
  assert.equal((await snapshot(refused)).prompts.length,0);
});
