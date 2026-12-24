import { $, text, citation } from "./ui.js";
import { callMedia, canShareVideo, callButton } from "./call-media.js";
import * as turn from "./turn.js";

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

// WebRTC carries the caller’s sound and optional camera/screen. A worker can return a
// separate view over the authorized call. A device request may outlive this dialog.
export function voicePanel(api,speaker=()=>{},sessionEnd=()=>Infinity,messageSaved=()=>{},portrait=()=>null) {
  let member, active, inMeet=false,latest=0;
  const finishing=new Map();
  const caller=$("call"), status=value=>text("call-status",value);
  // The Live event can precede the negotiated answer. Never offer capture
  // until both belong to this open call.
  function media(c){
    if(!c?.ready||!c.negotiated||active!==c||c.avatar&&!c.relayQualified)return;
    c.media??=callMedia(c,(request,signal)=>
      api("voice",{action:"screen",ticket:c.ticket,request},"",false,signal));
    c.media.connected(c.peer.connectionState!=="disconnected");
  }
  const deliveryWarning="Still connected. A message hasn’t reached this call. It’s saved in chat.";
  const audible=c=>c&&c===active&&(!c.avatar||c.relayQualified);
  function playSound(c,manual=false){
    if(!audible(c))return;
    const attempt=c.soundAttempt={};
    const current=()=>audible(c)&&c.soundAttempt===attempt;
    c.audio.play().then(()=>{
      if(current())$("hear").hidden=true;
      else if(!audible(c))c.audio.pause();
    }).catch(()=>{if(current()){
      $("hear").hidden=false;
      if(manual)status("Enable sound in this browser.");
    }});
  }
  function clearSources(){
    const list=$("call-sources");
    if(list){list.textContent="";list.hidden=true;}
  }
  function sources(c,event){
    const list=$("call-sources");
    if(!list||active!==c||member?.id!==c.member.id)return;
    const items=event.type==="response.output_item.done"?[event.item]:
        (event.type==="response.completed"?event.response?.output:[]);
    for(const item of items||[]){
      if(item?.type!=="message"||item.role!=="assistant")continue;
      for(const part of item.content||[])for(const ref of part.annotations||[]){
        if(ref.type!=="url_citation"||c.sources.size>=24)continue;
        const link=citation(ref.url,ref.title);
        if(!link||c.sources.has(link.href))continue;
        c.sources.add(link.href);
        list.append(link);list.hidden=false;
      }
    }
  }
  function view(call) {
    caller.hidden=!!call||!member;
    caller.disabled=inMeet||finishing.has(member?.id);
    $("hangup").hidden=!call;
    $("mute").hidden=!call?.ready;
    $("call-bar").classList.toggle("live",!!call?.ready);
    callButton($("mute"),call?.muted?"Unmute":"Mute",call?.muted?"micOff":"mic");
    callButton($("hangup"),"End call","end");
    media(call);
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
          c.media?.speaking(talking);
        }
      }catch{}finally{checking=false;}
    },250);
  }
  // A poll can refresh the profile while the last call events are in flight.
  function finalStatus(c,message){
    if(!active&&finishing.get(member?.id)===c)status(message);
  }
  function finish(c,confirmed=false){
    if(c.finished)return;
    c.finished=true;
    clearTimeout(c.drain);
    clearTimeout(c.flush);
    c.peer?.close();
    if(c.started){
      flush(c,[],c.seconds!==c.reported||!!c.receipts.length);
      if(!confirmed&&c.ready)finalStatus(c,"Call ended. Final usage unconfirmed.");
      c.queue.finally(()=>end(c,confirmed&&!c.unsaved)).catch(()=>{
        finalStatus(c,"Call ended. Studio could not confirm the final update.");
      }).finally(()=>{finishing.delete(c.member.id);view(active);});
    }
  }
  function close(message="Call ended.",confirmed=false){
    const c=active;
    if(!c)return;
    active=null;
    c.ending=true;
    clearTimeout(c.timeout);
    clearTimeout(c.deadline);
    clearTimeout(c.flush);
    clearTimeout(c.disconnect);
    clearInterval(c.watch);clearInterval(c.meter);
    speaker(null,c.member.id);
    c.media?.close();
    c.mic?.getTracks().forEach(t=>t.stop());
    c.audio.muted=true;
    c.audio.pause();c.audio.srcObject=null;
    $("hear").hidden=true;
    if(c.started)finishing.set(c.member.id,c);
    view(null);status(message);
    if(c.ready&&!confirmed&&!c.remoteClosed&&c.events?.readyState==="open"){
      // The mic and sound are off. Give final transcript and cumulative usage
      // a moment to arrive. Never start another tool on a draining connection.
      c.drain=setTimeout(()=>finish(c),1500);
      try{c.events.send(JSON.stringify({type:"session.close"}));return;}catch{}
    }
    finish(c,confirmed);
  }
  async function end(c,confirmed=false){
    await api("voice",{action:"end",ticket:c.ticket,confirmed});
  }
  // A DM is only a wake-up. Studio decides what this ticket may receive,
  // including any quotes, held sources and messages from another tab.
  function observed(id,event){
    if(member?.id!==id||!Number.isSafeInteger(event)||event<=latest)return;
    latest=event;
    const c=active;
    if(c?.started&&c.member.id===id){
      c.wanted=event;
      if(c.ready&&!c.mail?.sending&&event>(c.through||0))flush(c,[],true);
    }
  }
  async function beforeMessage(id){
    const c=active||finishing.get(id);
    if(!c?.started||c.member.id!==id||member?.id!==id)return;
    // Drain speech already received, including deltas that arrive behind
    // a pending save. A slow call must not indefinitely block the DM.
    let timer,slow=false;
    const limit=new Promise(resolve=>{timer=setTimeout(()=>{slow=true;resolve();},1500);});
    do{
      if(c.words.length)flush(c);
      if(!c.speech||slow)break;
      await Promise.race([c.speech,limit]);
    }while(member?.id===id&&(c===active||finishing.get(id)===c));
    clearTimeout(timer);
    return event=>{
      if(c!==active)return;
      observed(id,event);
      if(slow&&c.speech){
        const warning="Message saved. Recent speech may still be syncing.";
        status(warning);
        c.speech.then(()=>{
          if(c===active&&$("call-status").textContent===warning)status("On the call · "+c.member.name);
        });
      }
    };
  }
  // A successful data-channel send only queues the command. Live acknowledges
  // context once it reaches the session timeline. Keep the batch in order.
  function nextMessage(c){
    const batch=c.mail;
    if(!batch||batch.sending||c!==active)return;
    if(!batch.items.length){
      // No transcript batch spans a DM acknowledgement. Earlier speech
      // keeps the previous position even if its save waits in the queue.
      if(c.words.length)flush(c);
      const prior=c.through||0;
      c.through=batch.through;
      c.mail=null;
      // A newer DM arrived while the prior append was awaiting its receipt.
      if(c.wanted>c.through&&c.through>prior)flush(c,[],true);
      return;
    }
    batch.sending=crypto.randomUUID();
    c.events.send(JSON.stringify({...batch.items[0],event_id:batch.sending}));
  }
  function flush(c,tools=[],check=false) {
    clearTimeout(c.flush);
    c.flush=0;
    const lines=c.privateTranscript?[]:c.words.splice(0).filter(line=>line.text.trim());
    if(c.privateTranscript)c.words.length=0;
    if(!lines.length&&!tools.length&&!check)return;
    const batch={...(c.privateTranscript?{}:{lines}),tools,seconds:c.seconds,responses:c.receipts,
      ...(c.meter?{speaking:!!c.talking&&!c.ending}:{})};
    c.reported=c.seconds;
    c.receipts=[];
    const through=c.through;
    c.queue=c.queue.then(async()=>{
      const request={action:"update",ticket:c.ticket,payload:JSON.stringify({...batch,through})};
      let data;
      try{data=await api("voice",request);}
      catch(error){
        // Update IDs and tool receipts are stable. Never retry a call opening.
        if(error.status&&![502,503,504].includes(error.status))throw error;
        data=await api("voice",request);
      }
      if(data.message_id&&member?.id===c.member.id)messageSaved();
      if(c!==active)return;
      if(data.leaving){close(c.member.name+" ended the call.");return;}
      if(data.agent_camera_id)c.media?.camera(data.agent_camera_id,data.agent_camera,data.agent_gesture);
      if(data.presentation_id)c.media?.offer(data.presentation_id,data.presentation);
      const inbound=data.events.filter(e=>e.type==="session.thinking.append");
      if(!c.mail&&through===c.through){
        if(data.through)c.mail={items:inbound,through:data.through};
        else {
          // Optional progress hints must never hold up a new DM. Unlike
          // mail these are snapshots, with no delivery cursor or replay.
          for(const [key,content] of Object.entries(data.progress||{})){
            if(c.progress.get(key)===content)continue;
            c.progress.set(key,content);
            c.events.send(JSON.stringify({type:"session.thinking.append",delegation_id:null,
              event_id:"work-"+crypto.randomUUID(),content}));
          }
        }
      }
      nextMessage(c);
      for(const event of data.events)if(event.type!=="session.thinking.append")c.events.send(JSON.stringify(event));
    }).catch(()=>{
      c.unsaved=true;
      if(active===c)close(c.privateTranscript?"Call connection lost.":"Connection lost. Some recent speech may be missing from memory.");
      else finalStatus(c,c.privateTranscript?"Call ended. Final update unconfirmed.":"Call ended. The last words may not have saved.");
    });
    if(lines.length){
      const saved=c.speech=c.queue;
      saved.then(()=>{if(c.speech===saved)c.speech=null;});
    }
  }
  function message(c, raw){
    if(c.finished||c!==active&&!c.ending)return;
    const e=JSON.parse(raw);
    if(c.ending&&!["session.closed","session.usage.updated","session.input_transcript.delta",
        "session.output_transcript.delta","session.output_draft.delta","response.event"].includes(e.type))return;
    if(e.type==="session.started"){
      c.ready=true;clearTimeout(c.timeout);view(c);
      status("On the call · "+c.member.name);
      if(c.wanted)flush(c,[],true);
    }else if(e.type==="session.resumed"){
      c.media?.resume();
    }else if(e.type==="session.usage.updated"||e.type==="session.closed"){
      const seconds=e.usage?.seconds;
      const confirmed=Number.isSafeInteger(seconds)&&seconds>=(c.seconds??0);
      if(confirmed)c.seconds=seconds;
      if(e.type==="session.usage.updated")return;
      if(c.ending)finish(c,confirmed);
      else {c.remoteClosed=true;close("Call ended.",confirmed);}
    }else if(e.type==="session.thinking.appended"){
      if(e.client_event_id&&c.mail?.sending===e.client_event_id){
        if(c.mail.retried&&$("call-status").textContent===deliveryWarning)status("On the call · "+c.member.name);
        c.mail.items.shift();
        c.mail.sending=null;
        c.mail.retried=false;
        nextMessage(c);
      }
    }else if(e.type==="error"){
      const rejected=e.error?.client_event_id||e.client_event_id;
      if(typeof rejected==="string"&&(rejected.startsWith("work-")||rejected.startsWith("screen-")))return;
      if(rejected&&c.mail?.sending===rejected){
        // Only an explicit rejection allows one more attempt on the next
        // update. Never infer acceptance or resend after an ambiguous timeout.
        if(!c.mail.retried){c.mail.sending=null;c.mail.retried=true;}
        status(deliveryWarning);
        return;
      }
      if(e.error?.type==="invalid_request_error"||e.error?.code==="responses_validation_failed"){
        status("Still connected. One update failed.");
        return;
      }
      close("Voice service interrupted. Check the project’s model access and usage.");
    }else if(["session.input_transcript.delta","session.output_transcript.delta","session.output_draft.delta"].includes(e.type)){
      if(!e.delta||e.event_id&&c.seen.has(e.event_id))return;
      if(e.event_id)c.seen.add(e.event_id);
      const role=e.type==="session.output_draft.delta"?"draft":e.type.includes(".input_")?"user":"assistant";
      // Only signal the turn. No words or mic samples enter the camera.
      if(role==="user"&&!c.ending)c.media?.listening();
      // The worker/browser peer already has these captions. Never enqueue
      // them for the shared Studio API on an actor-local private call.
      if(c.privateTranscript)return;
      let part=c.words.at(-1);
      if(!part||role==="draft"||part.role!==role||part.text.length+e.delta.length>1050||
         e.start_ms<part.from||e.start_ms-part.to>900){
        if(c.words.length>=12)flush(c);
        part={id:e.event_id||crypto.randomUUID(),role,from:e.start_ms,to:e.start_ms,text:""};
        c.words.push(part);
      }
      part.text+=e.delta;
      part.to=Math.max(part.to,e.end_ms);
      clearTimeout(c.flush);
      if(!c.ending)c.flush=setTimeout(()=>flush(c),1200);
    }else if(e.type==="response.event"){
      if(e.event)sources(c,e.event);
      if(["response.completed","response.incomplete","response.failed"].includes(e.event?.type)){
        const r=e.event.response,u=r?.usage;
        if(!c.ending&&e.event.type!=="response.completed")
          status("Still connected. The last request didn’t finish.");
        if(r?.id){
          c.receipts.push({id:r.id,inputs:u?.input_tokens,outputs:u?.output_tokens,
            cached:u?.input_tokens_details?.cached_tokens});
          flush(c,[],true);
        }
        return;
      }
      if(c.ending)return;
      const item=e.event?.item;
      if(e.event?.type==="response.output_item.done"&&item?.type==="function_call"&&!c.seen.has(item.call_id)){
        c.seen.add(item.call_id);
        flush(c,[{name:item.name,call_id:item.call_id,arguments:item.arguments}]);
      }
    }
  }
  async function negotiate(c,track,wantScreen){
    const peer=c.peer=new RTCPeerConnection(c.avatar?{
      iceServers:[c.transport.ice],iceTransportPolicy:"relay",bundlePolicy:"max-bundle"}:undefined);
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
      const sdp=c.avatar?await turn.gathered(peer,c.transport.relay):peer.localDescription.sdp;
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
    clearSources();
    const c=active={member,avatar:!!member.avatar,privateTranscript:true,ticket:crypto.randomUUID(),audio:new Audio(),words:[],receipts:[],sources:new Set(),
                    seen:new Set(),progress:new Map(),queue:Promise.resolve()};
    const limit=remaining<3630?" · About "+Math.floor((remaining-30)/60)+" min before sign-in expires":"";
    view(c);status("Waiting for microphone access…"+limit);
    try{
      const mic=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true}});
      if(c!==active||!$("detail").open){mic.getTracks().forEach(t=>t.stop());return;}
      c.mic=mic;
      c.timeout=setTimeout(()=>{if(active===c)close("Voice took too long to connect.");},25000);
      status("Connecting to "+c.member.name+"…"+limit);
      const track=mic.getAudioTracks()[0];
      if(c.avatar)track.enabled=false;
      track.onended=()=>{if(c===active)close("Microphone disconnected.");};
      if(c.avatar){
        c.transport=turn.preparation(await api("voice",{action:"prepare",ticket:c.ticket,member:c.member.id}));
        if(c!==active||!$("detail").open)return;
      }
      const {peer,events,display,sdp}=await negotiate(c,track,canShareVideo());
      if(c!==active||!$("detail").open)return;
      peer.ontrack=e=>{
        if(c!==active)return;
        if(e.track?.kind==="video"){
          if(c.avatar){e.track.enabled=!!c.relayQualified;c.video=new MediaStream([e.track]);}
          return;
        }
        c.audio.srcObject=e.streams[0]||new MediaStream([e.track]);
        if(c.avatar)c.audio.srcObject.getAudioTracks().forEach(t=>{t.enabled=!!c.relayQualified;});
        watchAudio(c);
        playSound(c);
      };
      const lost=()=>{if(c.ending)finish(c);else if(c===active)close("Voice disconnected. You can call again.");};
      let checking=null;
      const connected=()=>c===active&&peer.connectionState==="connected"&&["connected","completed"].includes(peer.iceConnectionState);
      const pauseRelay=()=>{
        c.relayQualified=false;c.soundAttempt=null;track.enabled=false;c.audio.pause();$("hear").hidden=true;
        c.audio.srcObject?.getAudioTracks().forEach(t=>{t.enabled=false;});
        c.video?.getVideoTracks().forEach(t=>{t.enabled=false;});
        c.media?.connected(false);
      };
      const invalidateRelay=()=>{if(c.avatar&&c===active){checking=null;pauseRelay();}};
      const qualify=async(edge=false)=>{
        if(!c.avatar||!connected())return;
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
      events.onmessage=e=>{
        try{
          if(c.avatar&&!c.relayQualified&&!c.ending){
            c.relayPending??=[];
            if(c.relayPending.length>=32)throw new Error();
            c.relayPending.push(e.data);
          }else message(c,e.data);
        }catch{lost();}
      };
      events.onclose=events.onerror=lost;
      c.started=true;
      if(c.avatar&&Date.now()/1000>=c.transport.expires)throw new Error();
      if(c.avatar){
        clearTimeout(c.timeout);
        c.timeout=setTimeout(()=>{if(active===c)close("Voice took too long to connect.");},25000);
      }
      const opening=api("voice",{action:"start",ticket:c.ticket,member:c.member.id,
                                 sdp,confirm:true,demos:true,...(c.avatar?{relay:c.transport.proof}:{}),
                                 ...(display?{screen:true}:{})});
      // A hangup during admission must close this ticket exactly once,
      // after Studio has had a chance to record the opening request.
      c.queue=opening.then(()=>{},()=>{});
      const res=await opening;
      if(c!==active)return;
      // Default to private even with a missing/older server field.
      c.privateTranscript=c.member.privateTranscript===true||res.private_transcript!==false;
      if(c.avatar)turn.sanitize(res.sdp,c.transport.relay,false);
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
        else {qualify();flush(c,[],true);}
      },12000);
    }catch(e){
      if(active===c&&e.status===428)$("call-renew").hidden=false;
      if(active===c)close(!c.mic?"Microphone unavailable. Check site permissions.":
        e.status===428?"Your Studio session is ending.":
        e.status===401?"Session expired. Sign in to call again.":
        e.status===409?"That member is already on a call or the settings changed.":
        c.avatar?"Couldn’t connect. Check this agent’s Anam settings and call relay.":
        c.member.independent?"Couldn’t connect. Check this agent’s voice service.":
        "Couldn’t connect. Check your API key and Live model access.");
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
    for(const t of active.mic.getAudioTracks())t.enabled=!active.muted&&(!active.avatar||active.relayQualified);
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
    beforeMessage,observed,
    select(person){
      if(member?.id!==person?.id){latest=0;inMeet=false;close();clearSources();status("");$("call-renew").hidden=true;}
      member=person;
      view(active);
      $("call-bar").hidden=!person;
      if(person){
        caller.setAttribute("aria-label","Call "+person.name);
        caller.title="Private call with "+(person.avatar?"Anam":"OpenAI Live")+
          (person.privateTranscript?" · Private transcript stays on the agent.":" · Studio saves the transcript.");
      }
    }
  };
}
