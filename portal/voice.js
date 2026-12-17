import { $, text, citation } from "./ui.js";

// WebRTC carries the sound. Only completed text fragments and local tool calls
// cross the Studio API. A pending microphone permission may outlive this dialog.
export function voicePanel(api,speaker=()=>{},sessionEnd=()=>Infinity,messageSaved=()=>{}) {
  let member, active, inMeet=false;
  const finishing=new Map();
  const caller=$("call"), status=value=>text("call-status",value);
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
  // A successful data-channel send only queues the command. Live acknowledges
  // context once it reaches the session timeline. Keep the batch in order.
  function nextMessage(c){
    const batch=c.mail;
    if(!batch||batch.sending||c!==active)return;
    if(!batch.items.length){
      // No transcript batch spans a DM acknowledgement. Earlier speech
      // keeps the previous position even if its save waits in the queue.
      if(c.words.length)flush(c);
      c.through=batch.through;
      c.mail=null;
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
  }
  function message(c, raw){
    if(c.finished||c!==active&&!c.ending)return;
    const e=JSON.parse(raw);
    if(c.ending&&!["session.closed","session.usage.updated","session.input_transcript.delta",
        "session.output_transcript.delta","response.event"].includes(e.type))return;
    if(e.type==="session.started"){
      c.ready=true;clearTimeout(c.timeout);view(c);
      status("On the call · "+c.member.name);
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
      if(typeof rejected==="string"&&rejected.startsWith("work-"))return;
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
      const peer=c.peer=new RTCPeerConnection();
      const track=mic.getAudioTracks()[0];
      track.onended=()=>{if(c===active)close("Microphone disconnected.");};
      peer.addTrack(track,mic);
      peer.ontrack=e=>{
        if(c!==active)return;
        c.audio.srcObject=e.streams[0]||new MediaStream([e.track]);
        watchAudio(c);
        c.audio.play().catch(()=>{if(c===active)$("hear").hidden=false;});
      };
      const lost=()=>{if(c.ending)finish(c);else if(c===active)close("Voice disconnected. You can call again.");};
      peer.onconnectionstatechange=()=>{
        clearTimeout(c.disconnect);
        if(peer.connectionState==="disconnected")c.disconnect=setTimeout(lost,3500);
        if(["closed","failed"].includes(peer.connectionState))lost();
      };
      const events=c.events=peer.createDataChannel("oai-events");
      events.onmessage=e=>{try{message(c,e.data);}catch{lost();}};
      events.onclose=events.onerror=lost;
      await peer.setLocalDescription(await peer.createOffer());
      if(c!==active||!$("detail").open)return;
      c.started=true;
      const opening=api("voice",{action:"start",ticket:c.ticket,member:c.member.id,
                                 sdp:peer.localDescription.sdp,confirm:true});
      // A hangup during admission must close this ticket exactly once,
      // after Studio has had a chance to record the opening request.
      c.queue=opening.then(()=>{},()=>{});
      const res=await opening;
      if(c!==active)return;
      await peer.setRemoteDescription({type:"answer",sdp:res.sdp});
      if(c!==active)return;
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
    sent(id){
      if(active?.ready&&active.member.id===id)flush(active,[],true);
    },
    select(person){
      if(member?.id!==person?.id){inMeet=false;close();clearSources();status("");$("call-renew").hidden=true;}
      member=person;
      view(active);
      $("call-bar").hidden=!person;
      if(person)caller.setAttribute("aria-label","Call "+person.name);
    }
  };
}
