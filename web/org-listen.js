// This same local asset also runs in AudioWorkletGlobalScope. The processor has
// one mono input, no output, and a sample budget independent of the UI timer.
(() => {
  "use strict";
  const RATE=16000, LIMIT=RATE*30, PROCESSOR="studio-question";
  if (typeof registerProcessor==="function" && typeof AudioWorkletProcessor==="function") {
    registerProcessor(PROCESSOR, class extends AudioWorkletProcessor {
      remaining=LIMIT;
      process(inputs) {
        if (!this.remaining || sampleRate!==RATE) return false;
        const samples=inputs[0]?.[0];
        if (!samples?.length) return true;
        const size=Math.min(this.remaining,samples.length);
        const bytes=new ArrayBuffer(size*2), pcm=new DataView(bytes);
        for (let i=0; i<size; i++) {
          const v=Math.min(1,Math.max(-1,samples[i]));
          pcm.setInt16(2*i,Math.round(v*(v<0 ? 32768 : 32767)),true);
        }
        this.port.postMessage(bytes,[bytes]);
        this.remaining-=size;
        return this.remaining>0;
      }
    });
    return;
  }

  function base64(bytes) {
    let encoded="";
    // Each intermediate block must end on a complete group of three bytes.
    for (let i=0; i<bytes.length; i+=12288)
      encoded+=btoa(String.fromCharCode(...bytes.subarray(i,i+12288)));
    return encoded;
  }

  function stopTracks(tracks) {
    for (const track of tracks) {
      try { track.stop(); } catch {}
    }
  }

  function mount(root,{canListen,begin,end,transcript,request}) {
    const local=window.isSecureContext && window===window.top &&
      ["localhost","127.0.0.1","[::1]"].includes(location.hostname) &&
      ["http:","https:"].includes(location.protocol) && typeof request==="function";
    const devices=navigator.mediaDevices;
    const audio=local && typeof AudioContext==="function" && typeof AudioWorkletNode==="function";
    const mic=audio && typeof devices?.getUserMedia==="function";
    const tab=audio && typeof devices?.getDisplayMedia==="function" &&
      typeof window.CaptureController?.prototype?.setFocusBehavior==="function" &&
      navigator.userAgentData?.brands?.some(b=>b.brand==="Chromium" && Number(b.version)>=119);
    const fallback="Type the question or use Mac Dictation in the text field.";
    const el=(tag,cls,text)=>{
      const n=document.createElement(tag);
      if (cls) n.className="ol-"+cls;
      if (text) n.textContent=text;
      return n;
    };
    const panel=el("div","listen"), content=el("div","content"), status=el("p","status");
    status.setAttribute("role","status");
    panel.append(content,status);
    root.replaceChildren(panel);
    let active=null, dead=false;

    function button(label,run,cls="action") {
      const b=el("button",cls,label);
      b.type="button";
      b.addEventListener("keydown",e=>{ if (e.repeat && (e.key==="Enter" || e.key===" ")) e.preventDefault(); });
      b.onclick=event=>{
        if (event.isTrusted && !dead && content.contains(b) && !b.disabled) run();
      };
      return b;
    }
    function ready() {
      return !dead && local && panel.isConnected && !panel.closest("[hidden]") &&
        !document.hidden && canListen()===true;
    }
    function current(turn) {
      if (active!==turn) return false;
      if (ready()) return true;
      stop();
      return false;
    }
    function idle(message="") {
      if (dead) return;
      content.replaceChildren();
      if (tab) content.append(button("Meet tab audio",()=>consent("tab")));
      if (mic) content.append(button("Microphone",()=>consent("mic")));
      status.textContent=tab || mic ? message : fallback;
      update();
    }
    function release(turn) {
      clearTimeout(turn.timer);
      clearInterval(turn.tick);
      if (turn.track) {
        turn.track.onended=turn.track.onmute=null;
        stopTracks([turn.track]);
        turn.track=null;
      }
      if (turn.node) {
        turn.node.onprocessorerror=turn.node.port.onmessage=null;
        turn.node.port.close();
        turn.node.disconnect();
        turn.node=null;
      }
      turn.source?.disconnect();
      turn.source=null;
      if (turn.context) {
        turn.context.close().catch(()=>{});
        turn.context=null;
      }
    }
    function wipe(turn) {
      turn.bytes?.fill(0);
      turn.bytes=null;
      turn.size=0;
    }
    function settle(turn,message="",text="") {
      if (turn!==active) return;
      active=null;
      release(turn);
      wipe(turn);
      turn.controller?.abort();
      try {
        if (text && ready() && transcript(text)===false) message="The speaker changed. Please type the question.";
      } finally {
        if (turn.begun) end();
        idle(message);
      }
    }
    function stop() {
      if (active) settle(active);
      else status.textContent=tab || mic ? "" : fallback;
    }
    function update() {
      if (dead) return;
      if (active) {
        if (!ready()) stop();
      } else {
        for (const b of content.querySelectorAll("button")) b.disabled=!canListen();
      }
    }
    function consent(mode) {
      if (active || !ready()) return;
      const turn=active={mode,phase:"consent",approved:false};
      const share=mode==="tab";
      const note=el("p","note",share ?
        "Choose the Meet tab and share tab audio. All voices and sounds on that tab are included. Studio discards the video immediately." :
        "The microphone can pick up anyone nearby.");
      const limits=el("p","note","Capture one question, up to 30 seconds. Audio stays in this tab until you choose to transcribe it on this Mac or discard it.");
      const check=el("input");
      check.type="checkbox";
      check.autocomplete="off";
      check.onkeydown=event=>{ if (event.key==="Enter") event.preventDefault(); };
      const label=el("label","permission");
      label.append(check,"Everyone who may be heard knows and agrees to capturing and transcribing this question.");
      const start=button(share ? "Choose Meet tab" : "Start microphone",()=>{
        if (turn.approved && check.checked && current(turn)) capture(turn);
      },"primary");
      start.disabled=true;
      check.onclick=event=>{
        if (!event.isTrusted) { event.preventDefault(); return; }
        turn.approved=check.checked;
        start.disabled=!turn.approved;
      };
      content.replaceChildren(note,limits,label,start,button("Cancel",stop));
      status.textContent="";
      check.focus();
    }
    async function capture(turn) {
      if (turn.phase!=="consent" || !turn.approved || !current(turn)) return;
      const share=turn.mode==="tab";
      turn.phase="choosing";
      turn.approved=false;
      try {
        turn.begun=begin()===true;
        if (!turn.begun || !current(turn)) { settle(turn); return; }
        content.replaceChildren(el("p","note",share ? "Choose a tab with audio in Chrome." : "Waiting for microphone access…"),
          button("Cancel",stop));
        turn.timer=setTimeout(()=>settle(turn,"Selection timed out. "+fallback),60000);
        // Keep Studio visible. Switching away cancels this question.
        const controller=share ? new CaptureController() : null;
        controller?.setFocusBehavior("no-focus-change");
        const ctx=turn.context=new AudioContext({sampleRate:RATE,sinkId:{type:"none"}});
        if (ctx.sampleRate!==RATE || !ctx.audioWorklet) throw Error();
        const stream=await (share ? devices.getDisplayMedia({
          controller,video:{displaySurface:"browser"},audio:{suppressLocalAudioPlayback:false},
          preferCurrentTab:false,selfBrowserSurface:"exclude",surfaceSwitching:"exclude",
          monitorTypeSurfaces:"exclude",systemAudio:"exclude",windowAudio:"exclude"
        }) : devices.getUserMedia({video:false,audio:{channelCount:1,echoCancellation:true}}));
        const tracks=stream.getTracks(), videos=tracks.filter(t=>t.kind==="video");
        let accepted=false;
        try {
          // Check only the surface type. Never render, sample or retain the video.
          const correctSurface=share ? videos.length===1 && videos[0].getSettings().displaySurface==="browser" : !videos.length;
          const [track]=tracks.filter(t=>t.kind==="audio");
          accepted=correctSurface && tracks.length===videos.length+1 && track?.readyState==="live" &&
            track.enabled && current(turn);
          if (accepted) turn.track=track;
        } finally {
          stopTracks(accepted ? videos : tracks);
        }
        if (!accepted) {
          settle(turn,share ? "Choose only a browser tab and enable tab audio. You can also type the question." : fallback);
          return;
        }
        const interrupted=()=>settle(turn,"Audio stopped. The question was discarded.");
        turn.track.onended=turn.track.onmute=interrupted;
        clearTimeout(turn.timer);
        const until=performance.now()+30000;
        turn.timer=setTimeout(()=>finish(turn),30000);
        await Promise.all([ctx.resume(),ctx.audioWorklet.addModule(location.origin+"/org-listen.js")]);
        if (!current(turn)) return;
        if (!turn.track || turn.track.readyState!=="live" || ctx.state!=="running") throw Error();
        turn.source=ctx.createMediaStreamSource(new MediaStream([turn.track]));
        turn.node=new AudioWorkletNode(ctx,PROCESSOR,{numberOfInputs:1,numberOfOutputs:0,
          channelCount:1,channelCountMode:"explicit",channelInterpretation:"speakers"});
        turn.bytes=new Uint8Array(LIMIT*2);
        turn.size=0;
        turn.phase="listening";
        turn.node.onprocessorerror=interrupted;
        turn.node.port.onmessage=event=>{
          if (turn.phase!=="listening" || !current(turn)) return;
          const block=new Uint8Array(event.data);
          if (block.byteLength%2 || block.byteLength>turn.bytes.length-turn.size) { interrupted(); return; }
          turn.bytes.set(block,turn.size);
          turn.size+=block.length;
          block.fill(0);
          if (turn.size===turn.bytes.length) finish(turn);
        };
        turn.source.connect(turn.node);
        const clock=el("span","clock");
        const count=()=>{ clock.textContent=Math.max(0,Math.ceil((until-performance.now())/1000))+"s left"; };
        count(); turn.tick=setInterval(count,500);
        const done=button("Finish question",()=>finish(turn),"primary");
        content.replaceChildren(el("strong","live",share ? "Listening to tab" : "Microphone on"),
          clock,done,button("Discard",stop));
        done.focus();
      } catch {
        settle(turn,"Audio unavailable or canceled. "+fallback);
      }
    }
    function finish(turn) {
      if (!current(turn)) return;
      release(turn);
      if (!turn.bytes || turn.size<RATE || !turn.bytes.subarray(0,turn.size).some(v=>v)) {
        settle(turn,"No audio or less than half a second captured. "+fallback);
        return;
      }
      turn.phase="review";
      const length=Math.ceil(turn.size/(2*RATE));
      content.replaceChildren(el("span","note","Audio stopped. This "+length+"s clip expires in 1 minute."),
        button("Transcribe on this Mac",()=>transcribe(turn),"primary"),button("Discard",stop));
      turn.timer=setTimeout(()=>settle(turn,"Audio discarded."),60000);
    }
    async function transcribe(turn) {
      if (turn.phase!=="review" || !current(turn)) return;
      turn.phase="transcribing";
      clearTimeout(turn.timer);
      turn.controller=new AbortController();
      turn.timer=setTimeout(()=>settle(turn,"Transcription timed out. "+fallback),35000);
      content.replaceChildren(el("span","note","Transcribing on this Mac…"),button("Cancel",stop));
      try {
        const pending=request("/organization/transcribe",{pcm:base64(turn.bytes.subarray(0,turn.size))},
          {signal:turn.controller.signal});
        wipe(turn);
        const result=await pending;
        if (!current(turn)) return;
        turn.controller=null;
        const text=typeof result?.text==="string" ? result.text.trim() : "";
        if (!text || text.length>1200) { settle(turn,"Try a shorter, clearer question. "+fallback); return; }
        settle(turn,"",text);
      } catch {
        settle(turn,"Couldn’t transcribe on this Mac. "+fallback);
      }
    }
    function hidden() { if (document.hidden) stop(); }
    document.addEventListener("visibilitychange",hidden);
    window.addEventListener("pagehide",stop);
    idle();
    return {stop,update,destroy(){
      if (dead) return;
      dead=true;
      document.removeEventListener("visibilitychange",hidden);
      window.removeEventListener("pagehide",stop);
      stop();
      panel.remove();
    }};
  }
  window.StudioListen={mount};
})();
