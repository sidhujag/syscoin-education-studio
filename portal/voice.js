import { $, text } from "./ui.js";
import { callMedia, canShareVideo, callButton } from "./call-media.js";
import * as turn from "./turn.js";
import { parsePresentation } from "./stage.js";

// Require H.264 on the actual negotiated video m-line, not just a browser codec list.
function videoSection(sdp,answer=false,avatar=false,sharing=true){
  const sections=(sdp||"").split(/\r?\n(?=m=)/).filter(s=>s.startsWith("m=video "));
  if(sections.length!==1)return false;
  const [media,...attributes]=sections[0].split(/\r?\n/);
  const [_,port,proto,...payloads]=media.split(/\s+/);
  const dirs=attributes.filter(a=>/^a=(sendonly|recvonly|sendrecv|inactive)$/.test(a));
  if(!(Number(port)>0)||!proto?.includes("RTP/")||dirs.length!==1||
      !(avatar?[sharing?"a=sendrecv":answer?"a=sendonly":"a=recvonly"]:
        answer?["a=recvonly","a=sendrecv"]:["a=sendonly"]).includes(dirs[0]))return false;
  return attributes.some(a=>payloads.includes(a.match(/^a=rtpmap:(\d+)\s+H264\/90000$/i)?.[1]));
}

// A short call notice can be an independent scrollport. Keep its live
// status semantics and add a keyboard stop only when it actually scrolls.
function fitCallStatusReader(label){
  const overflow=label.clientHeight>0&&label.scrollHeight>label.clientHeight&&
    /^(auto|scroll)$/.test(getComputedStyle(label).overflowY);
  const next=overflow?0:-1;
  if(label.tabIndex!==next)label.tabIndex=next;
}

// WebRTC carries the caller’s sound and optional camera/screen. A worker can return a
// separate view over the authorized call. A device request may outlive this dialog.
export function voicePanel(api,speaker=()=>{},sessionEnd=()=>Infinity,portrait=()=>null,closed=()=>{}) {
  let member, active, inMeet=false;
  const finishing=new Map();
  const caller=$("call"),bar=$("call-bar"),hangup=$("hangup"),label=$("call-status");
  const status=value=>{text("call-status",value);fitCallStatusReader(label);};
  const statusSize=new ResizeObserver(()=>fitCallStatusReader(label));
  statusSize.observe(label);statusSize.observe(bar);
  const focus=target=>target.focus({preventScroll:true});
  // A short chat closes its tools before dispatching the call action.
  // Resolve the visible launcher again after a rotation or a late receipt.
  const launcher=()=>caller.clientWidth?caller:$("chat-tools");
  const openChat=()=>$("detail").open;
  const callFocused=()=>openChat()&&bar.contains(document.activeElement);
  // The Live event can precede the negotiated answer. Never offer capture
  // until both belong to this open call.
  function media(c){
    if(!c?.ready||!c.negotiated||active!==c||!c.relayQualified)return;
    c.media??=callMedia(c,(request,signal)=>
      api("voice",{action:"screen",ticket:c.ticket,request},"",false,signal));
    c.media.connected(c.peer.connectionState!=="disconnected");
    for(const e of c.displayPending?.splice(0)||[]) displayControl(c,e);
  }
  const audible=c=>c&&c===active&&c.relayQualified;
  function hideHear(){
    const hear=$("hear"),owned=openChat()&&document.activeElement===hear;
    hear.hidden=true;
    if(owned){
      const mute=$("mute"),target=mute.hidden||mute.disabled?hangup:mute;
      if(!target.hidden&&!target.disabled)focus(target);
    }
  }
  const soundPrompt="Enable sound in this browser.";
  function playSound(c,manual=false){
    if(!audible(c))return;
    const attempt=c.soundAttempt={};
    const current=()=>audible(c)&&c.soundAttempt===attempt;
    c.audio.play().then(()=>{
      if(current()){
        // Only replace this call’s stale local playback warning, not a
        // newer connection or session status.
        if(c.ready&&label.textContent===soundPrompt)status("On the call · "+c.member.name);
        hideHear();
      }
      else if(!audible(c))c.audio.pause();
    }).catch(()=>{if(current()){
      $("hear").hidden=false;
      if(manual)status(soundPrompt);
    }});
  }
  function view(call) {
    const launch=call&&!caller.hidden&&openChat()&&document.activeElement===launcher();
    caller.hidden=!!call||!member;
    caller.disabled=inMeet||finishing.has(member?.id);
    hangup.hidden=!call;
    $("mute").hidden=!call?.ready;
    bar.classList.toggle("live",!!call?.ready);
    if(!call)bar.classList.remove("reconnecting");
    callButton($("mute"),call?.muted?"Unmute":"Mute",call?.muted?"micOff":"mic");
    callButton(hangup,"End call","end");
    media(call);
    // The launcher disappears as soon as permission is requested. Keep the
    // cancellation control reachable while the call is still opening.
    if(launch)focus(hangup);
  }
  // WebRTC playout can lag transcript events. Only signal speech from
  // received audio levels while the player is actually active.
  function watchAudio(c){
    if(!c.peer.getStats||c.meter)return;
    let last=-Infinity,checking=false;
    c.meter=setInterval(async()=>{
      if(checking||c!==active)return;
      checking=true;
      try{
        const reports=await c.peer.getStats();
        if(c!==active)return;
        for(const report of reports.values())if(report.type==="inbound-rtp"&&report.kind==="audio"&&report.audioLevel>.009)
          last=Date.now();
        const talking=Date.now()-last<650&&!c.audio.muted&&!c.audio.paused;
        if(!!c.talking!==talking){
          c.talking=talking;
          speaker(talking?c.member.id:null);
        }
      }catch{}finally{checking=false;}
    },250);
  }
  const endLabel=c=>c.interrupted?"Call interrupted.":"Call ended.";
  // A poll can refresh the profile while the last call events are in flight.
  function finalStatus(c,message){
    if(!active&&finishing.get(member?.id)===c)status(message);
  }
  function finish(c,confirmed=false){
    if(c.finished)return;
    c.finished=true;
    clearTimeout(c.drain);
    c.peer?.close();
    if(c.started){
      if(!confirmed&&(c.ready||c.remoteClosed))finalStatus(c,endLabel(c)+" Final usage unconfirmed.");
      c.queue.finally(()=>end(c,confirmed&&!c.unsaved)).catch(()=>{
        finalStatus(c,endLabel(c)+" Studio could not confirm the final update.");
      }).finally(()=>{
        finishing.delete(c.member.id);view(active);
        // Only return the parked focus to this same open chat. A later
        // interaction or a different call must not inherit the old handoff.
        if(c.parked&&openChat()&&!active&&member?.id===c.member.id&&
           document.activeElement===label&&!caller.hidden&&!caller.disabled)focus(launcher());
      });
    }
  }
  function close(message="Call ended.",confirmed=false,restore=true){
    const c=active;
    if(!c)return;
    const focused=restore&&callFocused();
    active=null;
    c.ending=true;
    clearTimeout(c.timeout);
    clearTimeout(c.deadline);
    clearTimeout(c.disconnect);
    clearInterval(c.watch);clearInterval(c.meter);
    if(c.callRef)closed(c.member.id,c.callRef,c.expires);
    speaker(null,c.member.id);
    c.media?.close();
    c.mic?.getTracks().forEach(t=>t.stop());
    c.audio.muted=true;
    c.audio.pause();c.audio.srcObject=null;
    $("hear").hidden=true;
    if(c.started)finishing.set(c.member.id,c);
    view(null);status(message);
    if(focused){
      // The final usage receipt may temporarily disable the launcher. Park
      // on the actual status rather than the body or a disabled action.
      if(!caller.hidden&&!caller.disabled)focus(launcher());
      else {c.parked=true;focus(label);}
    }
    if(c.ready&&!confirmed&&!c.remoteClosed&&c.events?.readyState==="open"){
      // The mic and sound are off. Give cumulative usage
      // a moment to arrive. Never start another tool on a draining connection.
      c.drain=setTimeout(()=>finish(c),1500);
      try{c.events.send(JSON.stringify({type:"session.close"}));return;}catch{}
    }
    finish(c,confirmed);
  }
  async function end(c,confirmed=false){
    const receipt=await api("voice",{action:"end",ticket:c.ticket,confirmed});
    // The start answer can be lost even after admission.
    if(!c.callRef&&receipt?.call_ref)closed(c.member.id,receipt.call_ref,receipt.expires);
  }
  // The actor runs the conversation, tools and final usage settlement. The
  // browser renews only its current call's presence; no private context or
  // provider receipt ever travels from browser to the Studio control plane.
  function refreshCall(c){
    if(c!==active||c.polling)return;
    c.polling=true;
    c.queue=c.queue.then(async()=>{
      const request={action:"update",ticket:c.ticket,payload:JSON.stringify(
        {tools:[],responses:[],...(c.meter?{speaking:!!c.talking&&!c.ending}:{})})};
      let data;
      try{data=await api("voice",request);}
      catch(error){
        if(error.status&&![502,503,504].includes(error.status))throw error;
        data=await api("voice",request);
      }
      if(c!==active)return;
      if(data.events?.length||data.through||Object.keys(data.progress||{}).length)throw new Error();
      if(data.leaving){close(c.member.name+" ended the call.");return;}
    }).catch(()=>{
      c.unsaved=true;
      if(active===c)close("Call connection lost.");
      else finalStatus(c,endLabel(c)+" Final update unconfirmed.");
    }).finally(()=>{c.polling=false;});
  }
  function localControl(raw){
    if(typeof raw!=="string"||raw.length>16384)throw new Error();
    const e=JSON.parse(raw);
    if(!e||typeof e!=="object"||Array.isArray(e))throw new Error();
    if(e.type==="studio.display"){
      if(Object.keys(e).length!==3)throw new Error();
      const id=e.presentation_id??e.agent_camera_id;
      if(typeof id!=="string"||!/^[A-Za-z0-9_-]{1,180}$/.test(id))throw new Error();
      if(Object.hasOwn(e,"agent_camera")&&Object.hasOwn(e,"agent_camera_id")&&typeof e.agent_camera==="boolean")return e;
      if(!Object.hasOwn(e,"presentation")||!Object.hasOwn(e,"presentation_id"))throw new Error();
      const d=e.presentation;
      if(d!==null&&(!parsePresentation(d)||Array.isArray(d)||
          Object.keys(d).some(k=>!["clip","screen","title","steps"].includes(k))||
          (d.steps&&(!Array.isArray(d.steps)||Object.keys(d).some(k=>!["title","steps"].includes(k))||
            d.steps.some(step=>Object.keys(step).some(k=>!["title","text","visual","items"].includes(k)))))))throw new Error();
      return e;
    }
    if(raw.length>512)throw new Error();
    const fields={"session.started":["session"],"session.resumed":["session"],
      "session.closed":["usage","reason","status"],"session.usage.updated":["usage"],error:["status"]};
    if(!Object.hasOwn(fields,e.type)||Object.keys(e).some(k=>k!=="type"&&!fields[e.type].includes(k)))
      throw new Error();
    if(Object.hasOwn(e,"session")&&(!e.session||Object.keys(e.session).length!==1||
        !/^[A-Za-z0-9_-]{1,180}$/.test(e.session.id||"")))throw new Error();
    if(Object.hasOwn(e,"reason")&&!["close_requested","remote_hangup","expired","content","connection_lost"].includes(e.reason))
      throw new Error();
    if(Object.hasOwn(e,"status")&&e.status!=="interrupted")throw new Error();
    if(Object.hasOwn(e,"usage")&&(!e.usage||Object.keys(e.usage).length!==1||
        !Number.isSafeInteger(e.usage.seconds)||e.usage.seconds<0||e.usage.seconds>86400))throw new Error();
    return e;
  }
  function displayControl(c,e){
    if(!c.media){
      c.displayPending??=[];
      if(c.displayPending.length>=16)throw new Error();
      c.displayPending.push(e);return;
    }
    const id=e.presentation_id??e.agent_camera_id;
    const accepted=Object.hasOwn(e,"presentation")?c.media.offer(id,e.presentation):c.media.camera(id,e.agent_camera);
    if(!accepted)throw new Error();
    c.events.send(JSON.stringify({type:"studio.display.ack",id}));
  }
  function message(c, raw){
    if(c.finished||c!==active&&!c.ending)return;
    const e=localControl(raw);
    const receipt=e.type==="session.usage.updated"||e.type==="session.closed";
    if(c.ending){
      if(!receipt)return;
    }else if(!c.relayQualified&&!(c.ready&&receipt)){
      // Keep receipts in order on a previously qualified call even during
      // a relay recheck. All other controls still wait for qualification.
      c.relayPending??=[];
      if(c.relayPending.length>=32)throw new Error();
      c.relayPending.push(raw);
      return;
    }
    if(e.type==="session.started"){
      c.ready=true;clearTimeout(c.timeout);view(c);
      status("On the call · "+c.member.name);
    }else if(e.type==="session.resumed"){
      c.media?.resume();
    }else if(receipt){
      const seconds=e.usage?.seconds;
      const confirmed=Number.isSafeInteger(seconds)&&seconds>=(c.seconds??0);
      if(confirmed)c.seconds=seconds;
      if(e.type==="session.usage.updated")return;
      c.remoteClosed=true;
      c.interrupted=e.status==="interrupted"||e.reason==="connection_lost";
      if(c.ending){
        if(c.interrupted&&confirmed)finalStatus(c,endLabel(c));
        finish(c,confirmed);
      }else close(endLabel(c),confirmed);
    }else if(e.type==="studio.display"){
      displayControl(c,e);
    }else if(e.type==="error"){
      close("Voice service interrupted. Check this agent’s call service.");
    }
  }
  async function negotiate(c,track,wantScreen){
    const peer=c.peer=new RTCPeerConnection({
      iceServers:[c.transport.ice],iceTransportPolicy:"relay",bundlePolicy:"max-bundle"});
    peer.addTrack(track,c.mic);
    let display;
    try{
      if(wantScreen||c.avatar){
        const direction=c.avatar?(wantScreen?"sendrecv":"recvonly"):"sendonly";
        const transceiver=peer.addTransceiver("video",{direction});
        if(wantScreen){
          display=transceiver.sender;
          if(!display?.replaceTrack)throw new Error();
        }
        const codecs=window.RTCRtpSender?.getCapabilities?.("video")?.codecs;
        if(codecs&&transceiver.setCodecPreferences)
          transceiver.setCodecPreferences(codecs.filter(codec=>codec.mimeType.toLowerCase()==="video/h264"));
      }
      const events=peer.createDataChannel("oai-events");
      await peer.setLocalDescription(await peer.createOffer());
      const sdp=await turn.gathered(peer,c.transport.relay,!!display||c.avatar);
      if((display||c.avatar)&&!videoSection(sdp,false,c.avatar,wantScreen))throw new Error();
      return {peer,events,display,sdp};
    }catch(e){
      peer.close();
      // There has been no request to OpenAI. Never retry a paid opening.
      if(wantScreen&&c===active&&$("detail").open)return negotiate(c,track,false);
      throw e;
    }
  }
  async function open(remaining){
    if(active||!member)return;
    if(member.voiceTransport!=="worker_relay")return;
    const c=active={member,avatar:!!member.avatar,ticket:crypto.randomUUID(),audio:new Audio(),queue:Promise.resolve()};
    const limit=remaining<3630?" · About "+Math.floor((remaining-30)/60)+" min before sign-in expires":"";
    view(c);status("Waiting for microphone access…"+limit);
    try{
      const mic=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true}});
      if(c!==active||!$("detail").open){mic.getTracks().forEach(t=>t.stop());return;}
      c.mic=mic;
      c.timeout=setTimeout(()=>{if(active===c)close("Voice took too long to connect.");},25000);
      status("Connecting to "+c.member.name+"…"+limit);
      const track=mic.getAudioTracks()[0];
      track.enabled=false;
      track.onended=()=>{if(c===active)close("Microphone disconnected.");};
      const setup=await api("voice",{action:"prepare",ticket:c.ticket,member:c.member.id});
      if(setup.voice_transport!=="worker_relay")throw new Error();
      c.transport=turn.preparation(setup);
      if(c!==active||!$("detail").open)return;
      const {peer,events,display,sdp}=await negotiate(c,track,canShareVideo());
      if(c!==active||!$("detail").open)return;
      peer.ontrack=e=>{
        if(c!==active)return;
        if(e.track?.kind==="video"){
          if(c.avatar){e.track.enabled=!!c.relayQualified;c.video=new MediaStream([e.track]);}
          else {e.track.enabled=false;e.track.stop();lost();}
          return;
        }
        c.audio.srcObject=e.streams[0]||new MediaStream([e.track]);
        c.audio.srcObject.getAudioTracks().forEach(t=>{t.enabled=!!c.relayQualified;});
        watchAudio(c);
        playSound(c);
      };
      const lost=()=>{if(c.ending)finish(c);else if(c===active)close("Voice disconnected. You can call again.");};
      let checking=null;
      const connected=()=>c===active&&peer.connectionState==="connected"&&["connected","completed"].includes(peer.iceConnectionState);
      const relayStatus=()=>{
        if(c!==active||!c.ready)return;
        const paused=!c.relayQualified;
        if(bar.classList.contains("reconnecting")===paused)return;
        bar.classList.toggle("reconnecting",paused);
        status(paused?"Reconnecting · Microphone and sound paused.":"On the call · "+c.member.name);
      };
      const pauseRelay=()=>{
        c.relayQualified=false;c.soundAttempt=null;track.enabled=false;c.audio.pause();hideHear();
        c.audio.srcObject?.getAudioTracks().forEach(t=>{t.enabled=false;});
        c.video?.getVideoTracks().forEach(t=>{t.enabled=false;});
        c.media?.connected(false);
        relayStatus();
      };
      const invalidateRelay=()=>{if(c===active){checking=null;pauseRelay();}};
      const qualify=async(edge=false)=>{
        if(!connected())return;
        // A real ICE/connection change invalidates any earlier qualified
        // snapshot, even if its periodic recheck is still awaiting stats.
        if(edge&&c.relayQualified)invalidateRelay();
        if(checking)return;
        const attempt=checking={};
        const current=()=>checking===attempt&&connected();
        try{
          const ready=await turn.qualified(peer,c.transport.relay,{current,onPending:()=>{if(current())pauseRelay();}});
          if(!current())return;
          if(!ready)throw new Error();
          c.relayQualified=true;
          relayStatus();
          track.enabled=!c.muted;
          c.audio.srcObject?.getAudioTracks().forEach(t=>{t.enabled=true;});
          c.video?.getVideoTracks().forEach(t=>{t.enabled=true;});
          for(const raw of c.relayPending?.splice(0)||[])message(c,raw);
          if(c.audio.srcObject)playSound(c);
          media(c);
        }catch{if(current())lost();}
        finally{if(checking===attempt)checking=null;}
      };
      peer.oniceconnectionstatechange=()=>{
        if(!["connected","completed"].includes(peer.iceConnectionState))invalidateRelay();
        qualify(true);
      };
      peer.onconnectionstatechange=()=>{
        // ICE can be briefly disconnected during a network handoff. Keep
        // this one session and its receipts. Explicit hang-up stays immediate.
        if(peer.connectionState==="connected"){
          clearTimeout(c.disconnect);
          c.disconnect=null;
          qualify(true);
        }else{
          invalidateRelay();
          if(peer.connectionState==="disconnected"&&!c.disconnect)c.disconnect=setTimeout(lost,8000);
        }
        if(c===active)media(c);
        if(["closed","failed"].includes(peer.connectionState))lost();
      };
      c.events=events;
      events.onmessage=e=>{try{message(c,e.data);}catch{lost();}};
      events.onclose=events.onerror=lost;
      c.started=true;
      if(Date.now()/1000>=c.transport.expires)throw new Error();
      clearTimeout(c.timeout);
      c.timeout=setTimeout(()=>{if(active===c)close("Voice took too long to connect.");},25000);
      const opening=api("voice",{action:"start",ticket:c.ticket,member:c.member.id,
                                 sdp,confirm:true,demos:true,relay:c.transport.proof,
                                 ...(display?{screen:true}:{})});
      // A hangup during admission must close this ticket exactly once,
      // after Studio has had a chance to record the opening request.
      c.queue=opening.then(()=>{},()=>{});
      const res=await opening;
      // A cancelled opening can still be admitted while its answer is in flight.
      c.callRef=res.call_ref;c.expires=res.expires;
      if(c!==active){
        if(c.callRef)closed(c.member.id,c.callRef,c.expires);
        return;
      }
      // Default to private even with a missing/older server field.
      if(res.voice_transport!=="worker_relay")throw new Error();
      turn.sanitize(res.sdp,c.transport.relay,false,!!display||c.avatar);
      await peer.setRemoteDescription({type:"answer",sdp:res.sdp});
      if(c!==active)return;
      if(display){
        if(videoSection(res.sdp,true,c.avatar))c.display=display;
        else c.screenNote="Video sharing unavailable. This call is audio only.";
      }
      c.portrait=typeof res.portrait==="string"?res.portrait:(portrait(c.member.id)??c.member.portrait);
      c.motion=res.motion;
      c.negotiated=true;
      media(c);
      const expired=()=>{
        if(c!==active)return;
        const signin=(sessionEnd()??Infinity)-Date.now()/1000<90;
        $("call-renew").hidden=!signin;
        close(signin?"Your Studio session is ending. Sign in again to call.":"The voice session ended.");
      };
      c.deadline=setTimeout(expired,Math.max(0,res.expires*1000-Date.now()));
      c.watch=setInterval(()=>{
        if(Date.now()>=res.expires*1000)expired();
        else {qualify();refreshCall(c);}
      },12000);
    }catch(e){
      if(active===c&&e.status===428)$("call-renew").hidden=false;
      if(active===c)close(!c.mic?"Microphone unavailable. Check site permissions.":
        e.status===428?"Your Studio session is ending.":
        e.status===401?"Session expired. Sign in to call again.":
        e.status===409?"That member is already on a call or the settings changed.":
        "Couldn’t connect. Check this agent’s call service and relay.");
    }
  }
  caller.onclick=()=>{
    if(!member||active||inMeet||finishing.has(member.id))return;
    const remaining=(sessionEnd()??Infinity)-Date.now()/1000;
    $("call-renew").hidden=remaining>=90;
    if(remaining<90){status("Your Studio session is ending.");return;}
    open(remaining);
  };
  $("hangup").onclick=()=>close();
  $("mute").onclick=()=>{
    if(!active?.mic)return;
    active.muted=!active.muted;
    for(const t of active.mic.getAudioTracks())t.enabled=!active.muted&&active.relayQualified;
    view(active);
  };
  $("hear").onclick=()=>playSound(active,true);
  window.addEventListener("pagehide",()=>{
    close();
    // Timers and the data channel may disappear with the page. Release
    // outstanding tickets without pretending we got final usage.
    for(const call of finishing.values()){
      api("voice",{action:"end",ticket:call.ticket,confirmed:false},"",true).catch(()=>{});
    }
  });
  return {
    active:()=>!!active,
    prepareTransfer(){
      // A delayed permission result cannot start a private call over Meet.
      if(active&&!active.started)close("Private call cancelled.");
    },
    meeting(state){
      inMeet=["loading","connected","connecting","leaving","return"].includes(state);
      view(active);
    },
    select(person){
      const changed=member?.id!==person?.id;
      const focused=changed&&openChat()&&(document.activeElement===caller||callFocused());
      if(changed){inMeet=false;close("Call ended.",false,false);status("");$("call-renew").hidden=true;}
      member=person;
      view(active);
      bar.hidden=!person;
      // Some browsers keep focus on the hidden call control until layout.
      if(focused&&(document.activeElement===document.body||document.activeElement?.closest("[hidden]")))focus($("close"));
      if(person){
        caller.setAttribute("aria-label","Call "+person.name);
        caller.title="Private call with "+(person.avatar?(person.voiceProvider==="anam"?"Anam":"the agent’s own renderer"):"OpenAI Live")+
          " · Studio does not save call transcripts. The agent or provider may retain call media.";
      }
    }
  };
}
