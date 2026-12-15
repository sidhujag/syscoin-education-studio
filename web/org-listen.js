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

  function mount(root,{canListen,begin,end,transcript,request,call}) {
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
      if (turn.playing) {
        const source=call.item(turn.playing.id);
        if (!source || source.status!=="answered" || source.passed ||
            ["request_id","member_id","huddle_id","floor_id","question","answer"].some(key=>source[key]!==turn.playing[key])) {
          settle(turn,"Call ended. That reply is no longer available.");
          return false;
        }
      }
      if (ready()) return true;
      stop();
      return false;
    }
    function idle(message="") {
      if (dead) return;
      content.replaceChildren();
      if (mic && call) content.append(button(call.group ? "Start group call" : "Call "+call.name,()=>consent("call"),"call"));
      if (!call?.group) {
        if (mic) content.append(button("Microphone",()=>consent("mic")));
        if (tab) content.append(button("Meet tab audio",()=>consent("tab")));
        if (mic && tab && !message) message="Use Microphone for your voice. Meet tab audio captures other speakers.";
      }
      status.textContent=tab || mic ? message : fallback;
      update();
    }
    function release(turn) {
      clearTimeout(turn.deadline);
      if (turn.audio) {
        turn.audio.onended=turn.audio.onerror=null;
        turn.audio.pause();
        turn.audio.removeAttribute("src");
        turn.audio.load();
      }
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
        current(active);
      } else {
        for (const b of content.querySelectorAll("button"))
          b.disabled=!canListen() || (b.classList.contains("ol-call") && !call.ready());
      }
    }
    function consent(mode) {
      if (active || !ready()) return;
      const turn=active={mode,phase:"consent",approved:false,calling:mode==="call",count:0};
      const share=mode==="tab";
      const note=el("p","note",turn.calling ?
        "Talk to "+call.name+" here. Pause when you finish. Studio mutes your mic during each reply, then listens again." : share ?
        "Choose a Meet tab with other people speaking and share tab audio. For your own voice, use Microphone. Studio discards the video immediately." :
        "The microphone can pick up anyone nearby.");
      const limits=el("p","note",turn.calling ?
        (call.group ? "Up to 8 rounds ("+8*call.group+" Codex turns including passes)" : "Up to 8 replies")+
        " or 10 minutes. This Mac transcribes up to 30 seconds at a time. Text goes to Codex automatically and stays in Studio. Each turn uses your allowance." :
        "Capture one question, up to 30 seconds. Audio stays in this tab until you choose to transcribe it on this Mac or discard it.");
      const check=el("input");
      check.type="checkbox";
      check.autocomplete="off";
      check.onkeydown=event=>{ if (event.key==="Enter") event.preventDefault(); };
      const label=el("label","permission");
      label.append(check,turn.calling ? "Everyone here agrees to voice capture, automatic questions and spoken replies." :
        "Everyone who may be heard knows and agrees to capturing and transcribing this question.");
      const start=button(turn.calling ? "Start voice call" : share ? "Choose Meet tab" : "Start microphone",()=>{
        if (turn.approved && check.checked && current(turn)) capture(turn);
      },"primary");
      start.disabled=true;
      check.onclick=event=>{
        if (!event.isTrusted) { event.preventDefault(); return; }
        turn.approved=check.checked;
        start.disabled=!turn.approved;
      };
      content.replaceChildren(note,limits,label,start,button("Cancel",stop));
      if (turn.calling && call.invite) {
        turn.invites=true;
        const explanation=el("p","note");
        const toggle=button("Spoken invitations",()=>{
          turn.invites=!turn.invites;
          describe();
        });
        function describe() {
          toggle.setAttribute("aria-pressed",String(turn.invites));
          toggle.textContent="Spoken invitations "+(turn.invites ? "on" : "off");
          explanation.textContent=turn.invites ?
            "Say “Invite Romi to this call” to add Studio members. Only new speech goes to the team. Each guest can use another turn per round." :
            "Voice won’t add anyone to this call.";
        }
        describe();
        content.insertBefore(toggle,label);
        content.insertBefore(explanation,label);
      }
      if (!share && devices.enumerateDevices) {
        devices.enumerateDevices().then(items=>{
          if (active!==turn || turn.phase!=="consent") return;
          const inputs=items.filter(d=>d.kind==="audioinput" && d.deviceId && d.deviceId!=="default");
          if (!inputs.length) return;
          const select=el("select","device");
          select.setAttribute("aria-label","Microphone input");
          select.append(new Option("Default microphone",""));
          inputs.forEach((d,i)=>select.append(new Option(d.label||"Microphone "+(i+1),String(i))));
          select.onchange=()=>{turn.device=inputs[select.value]?.deviceId;};
          content.insertBefore(select,label);
        }).catch(()=>{});
      }
      status.textContent="";
      check.focus();
    }
    function problem(error,step,share) {
      if (step==="permission") {
        if (share) return "Tab sharing was canceled or blocked. Choose a Chrome tab with audio, or use Microphone for your own voice.";
        switch(error?.name) {
          case "NotAllowedError": case "SecurityError":
            return "Microphone access is blocked. Open this address in Chrome, allow Microphone for this site and check System Settings → Privacy & Security → Microphone on this Mac.";
          case "NotFoundError": case "OverconstrainedError":
            return "No matching microphone. Check System Settings → Sound → Input and try the default microphone.";
          case "NotReadableError": case "AbortError":
            return "The microphone couldn’t start. Check the input level under System Settings → Sound → Input, or choose another microphone.";
          default: return "The browser couldn’t open the microphone. Try this address in Chrome. "+fallback;
        }
      }
      return "Couldn’t start "+step+" in this browser. Open this address in Chrome. "+fallback;
    }
    async function capture(turn) {
      if (turn.phase!=="consent" || !turn.approved || !current(turn)) return;
      if (turn.calling && !call.ready()) return settle(turn,"Finish the current question or presentation first.");
      const share=turn.mode==="tab";
      let step="audio";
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
        if (turn.calling) {
          turn.audio=new Audio();
          turn.audio.preload="none";
          turn.until=performance.now()+600000;
          armDeadline(turn);
        }
        try { turn.context=new AudioContext({sampleRate:RATE,sinkId:{type:"none"}}); }
        catch { turn.context=new AudioContext({sampleRate:RATE}); }
        const ctx=turn.context;
        if (ctx.sampleRate!==RATE || !ctx.audioWorklet) throw Error();
        const resumed=ctx.resume().then(()=>true,()=>false);
        step="permission";
        const stream=await (share ? devices.getDisplayMedia({
          controller,video:{displaySurface:"browser"},audio:{suppressLocalAudioPlayback:false},
          preferCurrentTab:false,selfBrowserSurface:"exclude",surfaceSwitching:"exclude",
          monitorTypeSurfaces:"exclude",systemAudio:"exclude",windowAudio:"exclude"
        }) : devices.getUserMedia({video:false,audio:{channelCount:1,echoCancellation:true,
          ...(turn.device ? {deviceId:{exact:turn.device}} : {})}}));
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
        step="the local audio processor";
        turn.timer=setTimeout(()=>settle(turn,"Audio setup timed out. "+fallback),10000);
        const [running]=await Promise.all([resumed,ctx.audioWorklet.addModule(location.origin+"/org-listen.js")]);
        if (!current(turn)) return;
        if (!running || !turn.track || turn.track.readyState!=="live" || ctx.state!=="running") throw Error();
        step="microphone input";
        turn.source=ctx.createMediaStreamSource(new MediaStream([turn.track]));
        listen(turn);
      } catch (error) {
        settle(turn,problem(error,step,share));
      }
    }
    function armDeadline(turn) {
      turn.deadline=setTimeout(()=>settle(turn,"Call ended after 10 minutes."),turn.until-performance.now());
    }
    // Transfer only a muted stream, never the preceding audio or transcript.
    // Keep the original time limit, round count and End call behavior.
    function adopt(turn,message) {
      if (active || !ready() || !call.group || !call.ready() || performance.now()>=turn.until ||
          turn.track.readyState!=="live" || turn.track.enabled || !begin()) throw Error();
      active=turn;
      turn.track.onended=turn.track.onmute=()=>settle(turn,"Audio stopped.");
      armDeadline(turn);
      status.textContent=message || "The invited members are here.";
      content.replaceChildren(el("strong","live","Joining the team…"),button("End call",stop));
      resume(turn);
    }
    function resume(turn) {
      turn.phase="resuming";
      clearTimeout(turn.timer);
      turn.timer=setTimeout(()=>{
        if (!current(turn)) return;
        try { listen(turn); } catch { settle(turn,"Couldn’t resume the microphone."); }
      },350);
    }
    function listen(turn) {
        const ctx=turn.context, share=turn.mode==="tab";
        if (!current(turn) || turn.track.readyState!=="live" || ctx.state!=="running") return settle(turn,"Audio stopped.");
        clearTimeout(turn.timer);
        turn.track.enabled=true;
        const until=performance.now()+30000;
        turn.timer=setTimeout(()=>finish(turn),30000);
        turn.node=new AudioWorkletNode(ctx,PROCESSOR,{numberOfInputs:1,numberOfOutputs:0,
          channelCount:1,channelCountMode:"explicit",channelInterpretation:"speakers"});
        turn.bytes=new Uint8Array(LIMIT*2);
        turn.size=0;
        turn.phase="listening";
        const interrupted=()=>settle(turn,"Audio stopped. The question was discarded.");
        turn.node.onprocessorerror=interrupted;
        turn.voiced=turn.quiet=0;
        let peak=0;
        turn.node.port.onmessage=event=>{
          if (turn.phase!=="listening" || !current(turn)) return;
          const block=new Uint8Array(event.data);
          if (block.byteLength%2 || block.byteLength>turn.bytes.length-turn.size) { interrupted(); return; }
          turn.bytes.set(block,turn.size);
          turn.size+=block.length;
          const pcm=new Int16Array(event.data);
          let power=0;
          for (const sample of pcm) power+=sample*sample;
          const rms=Math.sqrt(power/pcm.length)/32768;
          peak=Math.max(peak,rms);
          if (rms>0.009) { turn.voiced+=pcm.length; turn.quiet=0; }
          else turn.quiet+=pcm.length;
          block.fill(0);
          if (turn.size===turn.bytes.length || (turn.calling && turn.voiced>=RATE*.2 && turn.quiet>=RATE*1.35)) finish(turn);
        };
        turn.source.connect(turn.node);
        const clock=el("span","clock");
        const meter=el("meter","level");
        meter.setAttribute("aria-label",share ? "Tab level" : "Microphone level");
        const count=()=>{
          clock.textContent=Math.max(0,Math.ceil((until-performance.now())/1000))+"s left";
          meter.value=Math.min(1,Math.sqrt(peak*5));
          peak=0;
        };
        count(); turn.tick=setInterval(count,150);
        const done=button(turn.calling ? "Send now" : "Finish question",()=>finish(turn),"primary");
        content.replaceChildren(el("strong","live",turn.calling ? "Listening · "+call.name : share ? "Listening to tab" : "Microphone on"),
          meter,clock,done,button(turn.calling ? "End call" : "Discard",stop));
        if (!turn.calling) done.focus();
    }
    function finish(turn) {
      if (!current(turn)) return;
      if (!turn.bytes || turn.size<RATE || !turn.bytes.subarray(0,turn.size).some(v=>v)) {
        settle(turn,turn.mode==="tab" ? "The tab was silent or the clip was too short. Use Microphone for your own voice." :
          "No audio or less than half a second captured. Check the microphone input level and try again.");
        return;
      }
      if (turn.calling) {
        if (turn.voiced<RATE*.2) return settle(turn,"No clear voice detected. Check the input level and call again.");
        converse(turn);
        return;
      }
      release(turn);
      turn.phase="review";
      const length=Math.ceil(turn.size/(2*RATE));
      content.replaceChildren(el("span","note","Audio stopped. This "+length+"s clip expires in 1 minute."),
        button("Transcribe on this Mac",()=>transcribe(turn),"primary"),button("Discard",stop));
      turn.timer=setTimeout(()=>settle(turn,"Audio discarded."),60000);
    }
    // Half duplex. Detach the processor and disable the input until the
    // matching reply finishes playing. No captured frames span two turns.
    async function converse(turn) {
      if (!current(turn) || turn.phase!=="listening") return;
      turn.phase="reply";
      const controller=turn.controller=new AbortController();
      const state=el("strong","live","Transcribing on this Mac…");
      content.replaceChildren(state,button("End call",stop));
      clearTimeout(turn.timer);
      clearInterval(turn.tick);
      const timeout=(ms,message)=>{
        clearTimeout(turn.timer);
        turn.timer=setTimeout(()=>settle(turn,message),ms);
      };
      let message="Couldn’t transcribe that question. Check your microphone level.";
      try {
        turn.track.enabled=false;
        turn.node.onprocessorerror=turn.node.port.onmessage=null;
        turn.node.port.close();
        turn.node.disconnect();
        turn.source.disconnect();
        turn.node=null;
        timeout(35000,message);
        const pending=request("/organization/transcribe",{pcm:base64(turn.bytes.subarray(0,turn.size))},
          {signal:controller.signal});
        wipe(turn);
        const result=await pending;
        if (!current(turn)) return;
        const body=typeof result?.text==="string" && result.text.trim();
        if (!body || body.length>800) return settle(turn,"Try a shorter, clearer question. Nothing was sent to Codex.");
        if (!call.ready()) return settle(turn,"Another request is active or the room is on hold.");
        message="Call ended. Check the transcript before asking again.";
        timeout(125000,message);
        state.textContent="Waiting for "+call.name+"…";
        content.prepend(el("p","note",body));
        if (turn.invites && call.invite) {
          let response;
          try { response=await call.invite(body,controller.signal,turn.clarifying); }
          catch { return settle(turn,"Call ended. Check the team room before inviting again."); }
          if (!current(turn)) return;
          if (response?.connect) {
            // No await between releasing the old listener and taking over
            // the same muted stream in the verified room.
            active=null;
            clearTimeout(turn.timer);
            clearTimeout(turn.deadline);
            turn.controller=null;
            try {
              end();
              response.connect().adopt(turn,response.message);
            } catch { release(turn); }
            return;
          }
          turn.clarifying=!!response?.message;
          if (turn.clarifying) {
            status.textContent=response.message;
            state.textContent="Getting ready to listen…";
            return resume(turn);
          }
          status.textContent="";
        }
        const play=(item,name)=>new Promise((resolve,reject)=>{
          turn.playing=item;
          if (!current(turn)) return reject();
          timeout(90000,"Playback stopped. Check the transcript.");
          const audio=turn.audio;
          state.textContent=name+" is replying";
          const done=success=>{
            if (turn.playing!==item) return;
            audio.onended=audio.onerror=null;
            controller.signal.removeEventListener("abort",cancel);
            if (!success || !current(turn)) return reject();
            turn.playing=null;
            timeout(125000,message);
            state.textContent="Waiting for "+call.name+"…";
            resolve();
          };
          const cancel=()=>done(false);
          controller.signal.addEventListener("abort",cancel,{once:true});
          audio.onerror=cancel;
          audio.onended=()=>done(true);
          audio.src="/api/private/organization/voice?item="+item.id;
          audio.play()?.catch(cancel);
        });
        const item=await call.reply(body,controller.signal,play);
        if (!current(turn)) return;
        if (item?.clarification) {
          status.textContent=item.clarification;
          state.textContent="Getting ready to listen…";
          return resume(turn);
        }
        if (item) await play(item,call.name);
        if (!current(turn)) return;
        turn.count++;
        if (turn.count>=8) return settle(turn,call.group ? "Call ended after 8 rounds." : "Call ended after 8 replies.");
        if (!call.ready()) return settle(turn,"Call ended. Wait for the room to be ready.");
        state.textContent="Getting ready to listen…";
        resume(turn);
      } catch { settle(turn,message); }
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
    return {stop,update,adopt,destroy(){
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
