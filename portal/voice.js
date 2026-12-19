import { $, text, citation } from "./ui.js";

// Require H.264 on the actual negotiated video m-line, not just a browser codec list.
function videoSection(sdp,answer=false){
  const sections=(sdp||"").split(/\r?\n(?=m=)/).filter(s=>s.startsWith("m=video "));
  if(sections.length!==1)return false;
  const [media,...attributes]=sections[0].split(/\r?\n/);
  const [_,port,proto,...payloads]=media.split(/\s+/);
  const dirs=attributes.filter(a=>/^a=(sendonly|recvonly|sendrecv|inactive)$/.test(a));
  if(!(Number(port)>0)||!proto?.includes("RTP/")||dirs.length!==1||
      !(answer?["a=recvonly","a=sendrecv"]:["a=sendonly"]).includes(dirs[0]))return false;
  return attributes.some(a=>payloads.includes(a.match(/^a=rtpmap:(\d+)\s+H264\/90000$/i)?.[1]));
}

function canShare(){
  if(!navigator.mediaDevices?.getDisplayMedia)return false;
  try{
    const codecs=window.RTCRtpSender?.getCapabilities?.("video")?.codecs;
    return !codecs||codecs.some(codec=>codec.mimeType.toLowerCase()==="video/h264");
  }catch{return false;}
}

// WebRTC carries the sound and, on request, a display track. Only completed text and local tool calls
// cross the Studio API. A pending microphone permission may outlive this dialog.
export function voicePanel(api,speaker=()=>{},sessionEnd=()=>Infinity,messageSaved=()=>{}) {
  let member, active, inMeet=false,latest=0;
  const finishing=new Map();
  const caller=$("call"), status=value=>text("call-status",value);
  const share=$("share-screen");
  const shareHint="Selected view goes to OpenAI · 7¢/min while sharing, plus tools.";
  function screenView(c){
    const visible=!!(c?.ready&&c.display&&c.peer?.connectionState!=="disconnected");
    const occupied=c?.capture, sharing=!!occupied?.attached;
    $("call-screen").hidden=!visible&&!c?.screenNote;
    share.hidden=!visible;
    share.disabled=!!occupied&&!sharing;
    share.setAttribute("aria-pressed",String(sharing));
    text("share-screen",sharing?"Stop sharing":"Share screen");
    text("screen-status",c?.screenNote||(visible?shareHint:""));
  }
  function screenNotice(c,on){
    if(c!==active||c.events?.readyState!=="open")return;
    c.sharedBefore=true;
    const content=on?"A screen is being shared now. Use only the current view.":
      "Screen sharing stopped. Earlier images are history. You have no live view now.";
    try{
      c.events.send(JSON.stringify({type:"session.thinking.append",delegation_id:null,
        event_id:"screen-"+crypto.randomUUID(),content:content+" Do not announce this update."}));
    }catch{} // Media teardown cannot depend on delivery of a context hint.
  }
  function stopScreen(c,note=""){
    const capture=c.capture;
    if(!capture)return;
    c.capture=null;
    // Release capture now, even if WebRTC is congested or the session is closing.
    if(capture.track){
      capture.track.onended=capture.track.onmute=capture.track.onunmute=null;
      capture.track.stop();
      try{c.display.replaceTrack(null).catch(()=>{});}catch{}
    }
    if(capture.attached)screenNotice(c,false);
    c.screenNote=note;
    if(c===active)screenView(c);
  }
  share.onclick=async()=>{
    const c=active;
    if(!c?.ready||!c.display||c.peer.connectionState==="disconnected")return;
    if(c.capture){
      if(c.capture.attached)stopScreen(c);
      return;
    }
    const capture=c.capture={};
    c.screenNote="Choose what to share. Hide passwords and keys.";
    screenView(c);
    try{
      // Only this direct user gesture opens the browser's display picker.
      const stream=await navigator.mediaDevices.getDisplayMedia({audio:false,video:true});
      const track=stream.getVideoTracks()[0];
      for(const item of stream.getTracks())if(item!==track)item.stop();
      if(c!==active||c.capture!==capture||!$("detail").open){
        track?.stop();
        return;
      }
      if(!track||track.readyState==="ended")throw new Error();
      capture.track=track;
      track.onended=()=>{if(c.capture===capture)stopScreen(c);};
      await c.display.replaceTrack(track);
      if(c!==active||c.capture!==capture)return;
      if(track.readyState==="ended")return stopScreen(c);
      capture.attached=true;
      const update=()=>{
        if(c!==active||c.capture!==capture)return;
        c.screenNote=track.muted?"Screen paused by the browser. Sharing will resume when the view returns.":
          "Sharing with "+c.member.name+" · 7¢/min plus tools. Mute only stops audio.";
        screenNotice(c,!track.muted);
        screenView(c);
      };
      track.onmute=track.onunmute=update;
      update();
    }catch(error){
      if(c===active&&c.capture===capture)stopScreen(c,
        ["NotAllowedError","AbortError"].includes(error.name)?"Screen not shared. "+shareHint:
        "Couldn’t share. Your voice call continues. "+shareHint);
    }
  };
  const deliveryWarning="Still connected. A message hasn’t reached this call. It’s saved in chat.";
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
    text("mute",call?.muted?"Unmute":"Mute");
    screenView(call);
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
  function finish(c,confirmed=false){
    if(c.finished)return;
    c.finished=true;
    clearTimeout(c.drain);
    clearTimeout(c.flush);
    c.peer?.close();
    if(c.started){
      flush(c,[],c.seconds!==c.reported||!!c.receipts.length);
      if(!confirmed&&c.ready&&!active&&member===c.member)
        status("Call ended. Final usage unconfirmed.");
      c.queue.finally(()=>end(c,confirmed&&!c.unsaved)).catch(()=>{
        if(!active&&member===c.member)status("Call ended. Studio could not confirm the final update.");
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
    stopScreen(c);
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
    const lines=c.words.splice(0).filter(line=>line.text.trim());
    if(!lines.length&&!tools.length&&!check)return;
    const batch={lines,tools,seconds:c.seconds,responses:c.receipts,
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
      if(active===c)close("Connection lost. Some recent speech may be missing from memory.");
      else if(!active&&member===c.member)status("Call ended. The last words may not have saved.");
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
        "session.output_transcript.delta","response.event"].includes(e.type))return;
    if(e.type==="session.started"){
      c.ready=true;clearTimeout(c.timeout);view(c);
      status("On the call · "+c.member.name);
      if(c.wanted)flush(c,[],true);
    }else if(e.type==="session.resumed"&&c.sharedBefore){
      screenNotice(c,c.capture?.attached&&!c.capture.track.muted);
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
    }else if(["session.input_transcript.delta","session.output_transcript.delta"].includes(e.type)){
      if(!e.delta||e.event_id&&c.seen.has(e.event_id))return;
      if(e.event_id)c.seen.add(e.event_id);
      const role=e.type.includes(".input_")?"user":"assistant";
      let part=c.words.at(-1);
      if(!part||part.role!==role||part.text.length+e.delta.length>1050||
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
    const peer=c.peer=new RTCPeerConnection();
    peer.addTrack(track,c.mic);
    let display;
    try{
      if(wantScreen){
        const transceiver=peer.addTransceiver("video",{direction:"sendonly"});
        display=transceiver.sender;
        if(!display?.replaceTrack)throw new Error();
        const codecs=window.RTCRtpSender?.getCapabilities?.("video")?.codecs;
        if(codecs&&transceiver.setCodecPreferences)
          transceiver.setCodecPreferences(codecs.filter(codec=>codec.mimeType.toLowerCase()==="video/h264"));
      }
      const events=peer.createDataChannel("oai-events");
      await peer.setLocalDescription(await peer.createOffer());
      if(display&&!videoSection(peer.localDescription.sdp))throw new Error();
      return {peer,events,display};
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
    const c=active={member,ticket:crypto.randomUUID(),audio:new Audio(),words:[],receipts:[],sources:new Set(),
                    seen:new Set(),progress:new Map(),queue:Promise.resolve()};
    const limit=remaining<1830?" · About "+Math.floor((remaining-30)/60)+" min before sign-in expires":"";
    view(c);status("Waiting for microphone access…"+limit);
    try{
      const mic=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true}});
      if(c!==active||!$("detail").open){mic.getTracks().forEach(t=>t.stop());return;}
      c.mic=mic;
      c.timeout=setTimeout(()=>{if(active===c)close("Voice took too long to connect.");},25000);
      status("Connecting to "+c.member.name+"…"+limit);
      const track=mic.getAudioTracks()[0];
      track.onended=()=>{if(c===active)close("Microphone disconnected.");};
      const {peer,events,display}=await negotiate(c,track,canShare());
      if(c!==active||!$("detail").open)return;
      peer.ontrack=e=>{
        if(c!==active||e.track?.kind==="video")return;
        c.audio.srcObject=e.streams[0]||new MediaStream([e.track]);
        watchAudio(c);
        c.audio.play().catch(()=>{if(c===active)$("hear").hidden=false;});
      };
      const lost=()=>{if(c.ending)finish(c);else if(c===active)close("Voice disconnected. You can call again.");};
      peer.onconnectionstatechange=()=>{
        clearTimeout(c.disconnect);
        if(peer.connectionState==="disconnected"){
          stopScreen(c);
          c.disconnect=setTimeout(lost,3500);
        }
        if(c===active)screenView(c);
        if(["closed","failed"].includes(peer.connectionState))lost();
      };
      c.events=events;
      events.onmessage=e=>{try{message(c,e.data);}catch{lost();}};
      events.onclose=events.onerror=lost;
      c.started=true;
      const opening=api("voice",{action:"start",ticket:c.ticket,member:c.member.id,
                                 sdp:peer.localDescription.sdp,confirm:true,...(display?{screen:true}:{})});
      // A hangup during admission must close this ticket exactly once,
      // after Studio has had a chance to record the opening request.
      c.queue=opening.then(()=>{},()=>{});
      const res=await opening;
      if(c!==active)return;
      await peer.setRemoteDescription({type:"answer",sdp:res.sdp});
      if(c!==active)return;
      if(display){
        if(videoSection(res.sdp,true))c.display=display;
        else c.screenNote="Screen sharing unavailable. This call is audio only.";
        screenView(c);
      }
      c.deadline=setTimeout(()=>{
        if(c===active)close("Time’s up. The call has ended.");
      },Math.max(0,res.expires*1000-Date.now()));
      c.watch=setInterval(()=>{
        if(Date.now()>=res.expires*1000)close("Time’s up. The call has ended.");
        else flush(c,[],true);
      },12000);
    }catch(e){
      if(active===c&&e.status===428)$("call-renew").hidden=false;
      if(active===c)close(!c.mic?"Microphone unavailable. Check site permissions.":
        e.status===428?"Your Studio session is ending.":
        e.status===401?"Session expired. Sign in to call again.":
        e.status===409?"That member is already on a call or the settings changed.":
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
    for(const t of active.mic.getAudioTracks())t.enabled=!active.muted;
    view(active);
  };
  $("hear").onclick=()=>active?.audio.play().then(()=>{$("hear").hidden=true;}).catch(()=>status("Enable sound in this browser."));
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
      if(person)caller.setAttribute("aria-label","Call "+person.name);
    }
  };
}
