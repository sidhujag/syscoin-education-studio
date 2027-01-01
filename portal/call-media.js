import {$, node, pathIcon, elementPlacement, ownedReader, watchFocusedReader} from "./ui.js";
import {portraitImage} from "./portraits.js";
import {createPortrait} from "./presence.js";
import {createStage} from "./stage.js";

// Check capabilities without enumerating devices or prompting for permission.
// A phone can support camera capture without supporting a display picker.
function cameraAvailable(){
  const devices=navigator.mediaDevices;
  return !!(devices?.getUserMedia && devices.getSupportedConstraints?.().width &&
    document.featurePolicy?.allowsFeature("camera")!==false);
}
export function canShareVideo(){
  if(!navigator.mediaDevices?.getDisplayMedia&&!cameraAvailable())return false;
  try{
    const codecs=window.RTCRtpSender?.getCapabilities?.("video")?.codecs;
    return !codecs||codecs.some(codec=>codec.mimeType.toLowerCase()==="video/h264");
  }catch{return false;}
}

function button(id,label){
  const item=node("button","",label);
  item.type="button";
  item.id=id;
  return item;
}

// These are the agent's outgoing Meet permissions, separate from sharing the
// caller's devices. Only opening this disclosure reads them, never a DM poll.
export function meetVideoSettings(api,member){
  const panel=$("meet-video"),options=$("meet-video-options"),status=$("meet-video-status"),summary=panel.querySelector("summary");
  const pane=$("person-more");
  const camera=$("meet-camera"),present=$("meet-present"),save=$("meet-video-save");
  const retry=$("meet-video-retry"),confirm=$("meet-video-confirm");
  const writing=new Map();
  let person,voice,saved,readback,generation=0;
  const active=()=>person&&person.id===member()&&panel.open&&!panel.hidden&&
    $("detail").open&&!pane.hidden;
  const same=(a,b)=>a.camera===b.camera&&a.present===b.present;
  const choice=()=>({camera:camera.checked,present:present.checked});
  const valid=data=>Number.isSafeInteger(data?.revision)&&data.revision>=0&&
    typeof data.binding==="string"&&data.binding&&typeof data.camera==="boolean"&&
    typeof data.present==="boolean"&&(!person.portrait||data.portrait===person.portrait);
  function close(){
    generation++;
    saved=readback=null;panel.open=false;
    camera.checked=present.checked=false;
    options.hidden=save.hidden=retry.hidden=confirm.hidden=true;
    status.textContent="";
  }
  function show(p,allowed){
    let prior,reveal;
    if(person?.id!==p?.id||person?.portrait!==p?.portrait||person?.role!==p?.role||
       person?.manager_id!==p?.manager_id||voice!==allowed){
      if(p&&person?.id===p.id&&active()&&panel.contains(document.activeElement)){
        prior=document.activeElement;reveal=visibleOwner(prior);
      }
      close();
    }
    person=p;voice=allowed;
    panel.hidden=!p;
    // A changed binding erases the old choices. Only its actually hidden
    // focus returns to this same, still-current member's disclosure.
    if(prior&&prior!==summary&&!panel.open&&!pane.hidden&&$("detail").open&&
       [prior,document.body].includes(document.activeElement))focusInPane(summary,reveal);
  }
  function controls(note=""){
    const unchanged=same(saved,choice());
    // Allow both outputs to be turned off even if voice is no longer available.
    camera.disabled=!voice&&!saved.camera;
    present.disabled=!voice&&!saved.present;
    save.disabled=unchanged||!voice&&(camera.checked||present.checked);
    status.textContent=note||(!voice?"Meet voice is unavailable. You can still turn both off.":
      unchanged?"":"Unsaved");
  }
  function display(data,note){
    saved=data;
    camera.checked=data.camera;present.checked=data.present;
    options.hidden=save.hidden=false;
    controls(note);
  }
  // On a phone the disclosure can be the last visible line in Profile.
  // Reveal controls inside that pane only, without moving chat or focus.
  function reveal(){
    const top=panel.getBoundingClientRect().top-pane.getBoundingClientRect().top;
    pane.scrollTop+=Math.max(0,Math.min(top-6,top+panel.offsetHeight-pane.clientHeight+6));
  }
  // A submitted control becomes disabled or hidden. Keep its keyboard
  // place on the current status, and reveal only inside the Profile pane.
  function paneBounds(){
    const b=pane.getBoundingClientRect();return {top:Math.max(0,b.top+pane.clientTop),
      bottom:Math.min(innerHeight,b.top+pane.clientTop+pane.clientHeight)};
  }
  function visibleOwner(el){
    const placement=elementPlacement(el);
    if(placement?.full)return true;
    if(!placement?.visible)return false;
    // Enlarged text can make a button taller than the whole pane. Only
    // treat it as visible when it meaningfully fills that pane and is hit.
    const r=placement.rect,{top,bottom}=paneBounds(),overlap=Math.min(r.bottom,bottom)-Math.max(r.top,top);
    return r.height>bottom-top&&overlap>=bottom-top-1&&el.contains(document.elementFromPoint(
      (r.left+r.right)/2,(Math.max(top,r.top)+Math.min(bottom,r.bottom))/2));
  }
  function focusInPane(el,reveal){
    el.focus({preventScroll:true});
    if(!reveal||document.activeElement!==el)return;
    const r=el.getBoundingClientRect(),{top,bottom}=paneBounds();
    if(r.top<top||r.height>bottom-top)pane.scrollTop+=Math.floor(r.top-top);
    else if(r.bottom>bottom)pane.scrollTop+=Math.ceil(r.bottom-bottom);
  }
  function progressFocus(trigger,setup){
    // The status can wrap past the entire pane at large text sizes. Reveal
    // its nearest readable lines even when the full control cannot fit.
    const reader=ownedReader(trigger,{port:pane,current:active,
      revealOrigin:visibleOwner(trigger),revealHeight:()=>Infinity});
    if(reader)reader.park(status,setup);
    else setup();
    return reader;
  }
  async function read(submitted,reader=null,fromRetry=false){
    if(!active()){reader?.close();return;}
    const id=person.id,turn=++generation;
    const current=()=>generation===turn&&active();
    const loading=()=>{
      status.textContent=submitted?"Checking saved settings…":"Loading settings…";
      saved=null;options.hidden=retry.hidden=save.hidden=confirm.hidden=true;
    };
    if(reader)reader.relocate(loading);
    else if(fromRetry)reader=progressFocus(retry,loading);
    else loading();
    if(!submitted&&!reader)reveal();
    const visit=!reader&&(!submitted||fromRetry)?watchFocusedReader(document.activeElement,{port:pane,current}):null;
    // Reopening the same member during a save must not read ahead of it.
    const pending=writing.get(id);
    if(pending)await pending.catch(()=>{});
    if(!current()){reader?.close();visit?.close();return;}
    try{
      const data=await api("voice",{action:"visuals",member:id});
      if(!current())return;
      if(!valid(data))throw Error();
      let message="";
      if(submitted){
        if(data.binding!==submitted.binding||data.revision>submitted.revision&&!same(submitted,data))
          message="Settings changed. Review the current choices.";
        else if(data.revision>submitted.revision)message="Confirmed.";
        else message="Save unconfirmed. Current choices shown.";
      }
      readback=null;
      reader?.beforeApply();display(data,message);
      if(reader)reader.handoff(submitted&&!fromRetry?status:!camera.disabled?camera:!present.disabled?present:summary);
      else if(visit?.reveal())reveal();
    }catch{
      if(!current())return;
      // An explicit check again must retain the exact unresolved save comparison.
      readback=submitted||null;
      reader?.beforeApply();status.textContent=submitted?"Save unconfirmed. Check the settings.":"Couldn’t load settings.";
      retry.hidden=false;reader?.handoff(retry);
    }finally{reader?.close();visit?.close();}
  }
  panel.ontoggle=()=>panel.open?read():close();
  retry.onclick=()=>read(readback,null,true);
  camera.onchange=present.onchange=()=>{if(saved)controls();};
  save.onclick=async()=>{
    if(!active()||document.hidden||!saved||save.disabled||writing.has(person.id)||same(saved,choice()))return;
    const turn=generation,{revision,binding}=saved;
    const request={action:"visuals",member:person.id,revision,binding,...choice()};
    let reader=progressFocus(save,()=>{
      status.textContent="Saving…";
      save.disabled=camera.disabled=present.disabled=confirm.hidden=true;
    });
    const pending=api("voice",request);
    writing.set(request.member,pending);
    try{
      const data=await pending;
      if(turn!==generation||!active())return;
      if(!valid(data)||data.binding!==binding||data.revision!==revision+1||!same(data,request))throw Error();
      reader?.beforeApply();display(data,"Saved.");reader?.handoff(status);
    }catch(error){
      if(turn!==generation||!active())return;
      if(error.status===428){
        reader?.beforeApply();display(saved,"Confirm your sign-in before enabling video.");
        confirm.hidden=false;reader?.handoff(confirm);
      }else if(error.status===400||error.status===403){
        reader?.beforeApply();display(saved,"Not saved. Check this agent’s Meet voice permission.");reader?.handoff(status);
      }else{read(request,reader);reader=null;}
    }finally{
      reader?.close();writing.delete(request.member);
    }
  };
  return {show,close};
}

// Start decoding in a visible player. A detached or clipped player can
// stay at HAVE_NOTHING even when the device is producing live frames.
function player(host,source){
  const video=node("video");
  video.muted=video.defaultMuted=video.playsInline=true;
  video.setAttribute("aria-hidden","true");
  host.append(video);
  let observer,cancel;
  const ready=new Promise((resolve,reject)=>{
    cancel=reject;
    observer=new IntersectionObserver(()=>{
      if(!video.isConnected||video.srcObject||!elementPlacement(video)?.visible)return;
      observer.disconnect();
      video.onerror=reject;
      video.onstalled=()=>{if(!source.track.muted)reject();};
      try{
        video.srcObject=source.stream;
        video.play().then(resolve,reject);
      }catch(error){reject(error);}
    },{threshold:Number.EPSILON});
    observer.observe(video);
  });
  return {video,track:source.track,ready,cancel,stop(){
    observer.disconnect();cancel();video.onstalled=video.onerror=null;
    video.onloadeddata=video.oncanplay=video.onplaying=video.onresize=null;
    video.pause();video.srcObject=null;video.remove();
  }};
}

function drawable({video,track}){
  return !video.error&&!track.muted&&track.readyState!=="ended"&&video.readyState>=2&&video.videoWidth&&video.videoHeight;
}

// Keep the entire selected view readable. The smaller camera goes in its
// own column rather than covering a corner of the caller's screen.
function composite(screen,camera){
  const canvas=node("canvas");
  canvas.width=1280;canvas.height=720;
  const ctx=canvas.getContext("2d",{alpha:false});
  function fit(input,left,width){
    if(!drawable(input))return;
    const {video}=input;
    const scale=Math.min(width/video.videoWidth,720/video.videoHeight);
    const w=video.videoWidth*scale,h=video.videoHeight*scale;
    ctx.drawImage(video,left+(width-w)/2,(720-h)/2,w,h);
    return true;
  }
  function paint(){
    ctx.fillStyle="#0b1412";
    ctx.fillRect(0,0,1280,720);
    const left=fit(screen,0,1024),right=fit(camera,1032,248);
    return left&&right;
  }
  if(!paint())throw Error("Missing an input frame");
  const [track]=canvas.captureStream(10).getVideoTracks();
  if(!track)throw Error("Cannot combine these views");
  const timer=setInterval(paint,100);
  return {canvas,track,stop(){clearInterval(timer);track.stop();}};
}

function sharing({display,member,events,screenNote},preview){
  const screen=$("share-screen"),camera=button("share-camera","Share camera");
  const group=$("call-screen"),status=$("screen-status");
  group.prepend(camera);
  camera.setAttribute("aria-describedby",status.id);
  const choices={screen,camera};
  const picked={screen:null,camera:null};
  let online=false,closed=false,lastNotice="",note="",mix,version=0,queue=Promise.resolve();

  // A local track can outlive its outgoing canvas. Until the sender accepts
  // the replacement, that track is only a preview.
  function sending(source){
    const track=display?.track;
    return source?.track&&source.track.readyState!=="ended"&&track&&track.readyState!=="ended"&&
      (track===source.track||track===mix?.track);
  }

  function show(){
    if(closed)return;
    const enabled=online&&!!display;
    screen.hidden=!enabled||!navigator.mediaDevices?.getDisplayMedia;
    camera.hidden=!enabled||!cameraAvailable();
    group.hidden=!screenNote&&screen.hidden&&camera.hidden;
    for(const [kind,control] of Object.entries(choices)){
      // A granted device can be stopped even while its first frame is pending.
      const source=picked[kind],active=!!source?.track;
      control.disabled=!!source&&!active;
      control.setAttribute("aria-pressed",String(active));
      if(kind==="screen")callButton(control,active?"Stop sharing":"Share screen",active?"sharing":"screen");
      else callButton(control,active?"Stop camera":"Share camera",active?"camera":"cameraOff");
    }
    const live=Object.values(picked).filter(sending);
    const paused=live.some(s=>s.track.muted);
    const dual=live.length===2,solo=picked.camera;
    const missing=!dual&&sending(solo)&&!solo.preview&&!solo.track.muted;
    if(solo?.preview)solo.preview.video.hidden=dual;
    preview.setAttribute("aria-label",dual?"Your shared screen and camera":"Your camera");
    preview.hidden=dual?live.every(s=>s.track.muted):!solo?.preview||solo.track.muted;
    const label=missing?"Camera preview unavailable. Still sharing your camera with ":"Sharing with ";
    const state=live.length?label+member.name+" · Mute only stops audio.":"";
    const pending=Object.entries(picked).filter(([,s])=>s?.track&&!sending(s)).map(([kind])=>kind);
    const starting=pending.length?"Starting "+pending.join(" and ")+"…":"";
    status.textContent=screenNote||[note,starting,paused?"Video paused by the browser. It will resume when available.":"",state]
      .filter(Boolean).join(" ");
  }
  function notice(force=false){
    if(closed||events.readyState!=="open")return;
    const live=s=>sending(s)&&!s.track.muted;
    const video=live(picked.camera),displayed=live(picked.screen);
    if(!video&&!displayed&&!lastNotice)return;
    const content=video&&displayed?"The caller is sharing a screen on the left and a camera on the right.":
      video?"Only the caller’s camera is being shared now. Use only the current view.":
      displayed?"A screen is being shared now. Use only the current view.":
      "Video sharing stopped. Earlier images are history. You have no live view now.";
    if(!force&&content===lastNotice)return;
    lastNotice=content;
    try{
      events.send(JSON.stringify({type:"session.input_video",active:!!(video||displayed)}));
    }catch{} // A context hint must not block media teardown.
  }

  // Release the actual device and invalidate the compositor immediately.
  // Sender operations are serialized and may settle after the call closes.
  function drop(kind){
    const source=picked[kind];
    picked[kind]=null;
    if(!source?.track)return;
    mix?.canvas?.remove();
    mix?.stop();mix=null;
    const {track}=source;
    source.preview?.stop();
    track.onended=track.onmute=track.onunmute=null;
    track.stop();
  }
  function attached(...sources){
    for(const source of sources)if(source?.track){
      // Keep the mirror connected across screen changes.
      if(!source.preview)source.showPreview?.();
    }
    if(mix?.canvas)preview.append(mix.canvas);
    notice();show();
  }
  function sync(added){
    const current=++version;
    notice();show();
    queue=queue.then(async()=>{
      if(current!==version)return;
      const {camera,screen}=picked;
      const both=camera?.track&&screen?.track;
      try{
        if(both){
          // An earlier replacement can settle after its canvas was stopped.
          // Restore the surviving source before waiting on either decoder.
          const survivor=added==="screen"?camera:screen;
          if(display.track!==survivor.track){
            await display.replaceTrack(survivor.track);
            if(current!==version)return;
          }
          attached(survivor);
          // A later failure of the local mirror must not stop this camera.
          camera.triedMix=true;
          // Use the two live share controls as source monitors. The full
          // camera preview can be scrolled out of view independently.
          const left=player(choices.screen,screen);
          let right,wake;
          const stop=()=>{left.stop();right?.stop();wake?.();};
          mix={stop,changed(){wake?.();}};
          // Keep sending the first track until both inputs can be drawn.
          await left.ready;
          if(current!==version)return;
          right=player(choices.camera,camera);
          // The first play promise has settled. A decoder failure must
          // also interrupt the pending start of the other monitor.
          left.video.onerror=right.cancel;
          await right.ready;
          if(current!==version)return;
          // A track may resume before its decoder has a frame. A stop also
          // wakes this wait so a permanently paused source cannot hold the queue.
          while(!drawable(left)||!drawable(right)){
            if(left.video.error||right.video.error)throw Error("Video playback failed");
            await new Promise((resolve,reject)=>{
              wake=resolve;
              for(const {video} of [left,right]){
                video.onloadeddata=video.oncanplay=video.onplaying=video.onresize=resolve;
                video.onerror=reject;
              }
            });
            if(current!==version)return;
          }
          const output=composite(left,right);
          mix={...output,inputs:{screen:left.video,camera:right.video},stop(){output.stop();stop();}};
          mix.track.onended=()=>{
            if(current!==version)return;
            release();
            note="Video sharing stopped. You can share again.";
            show();
          };
        }
        const next=mix?.track||screen?.track||camera?.track||null;
        if(display.track!==next)await display.replaceTrack(next);
      }catch{
        if(current!==version||!camera?.track&&!screen?.track)return;
        if(both)drop(added||"camera");
        else drop(camera?.track?"camera":"screen");
        note=both?"Couldn’t combine views.":"Couldn’t share. Your voice call continues.";
        sync();
        return;
      }
      // A cancelled switch can still change the sender before recovery runs.
      if(current!==version){notice();show();return;}
      if(both){
        // Until the switch succeeds, rejection keeps the original sender.
        // Then release each failed decoder's device, including errors that
        // arrived during replacement. Pauses and empty frames can recover.
        const {inputs}=mix;
        const failed=()=>{
          if(current!==version)return;
          const lost=Object.keys(inputs).filter(kind=>inputs[kind].error);
          if(!lost.length)return;
          for(const kind of lost)drop(kind);
          const label=lost.length===2?"Video":lost[0]==="camera"?"Camera":"Screen";
          note=label+" sharing stopped.";
          sync();
        };
        for(const video of Object.values(inputs))video.onerror=failed;
        failed();
        if(current!==version)return;
      }
      attached(camera,screen);
    });
  }
  function release(){
    if(!picked.camera&&!picked.screen)return;
    const sending=picked.camera?.track||picked.screen?.track;
    drop("camera");drop("screen");
    note="";
    if(sending)sync();
    else show();
  }
  async function toggle(kind){
    if(!online||closed||!display)return;
    note="";
    if(picked[kind]){
      if(picked[kind].track){drop(kind);sync();}
      return;
    }
    const source=picked[kind]={};
    const camera=kind==="camera";
    note=camera?"Waiting for camera permission.":"Choose what to share. Hide passwords and keys.";
    show();
    try{
      // Each device needs a separate, direct gesture. Never take system audio.
      const stream=await (camera?navigator.mediaDevices.getUserMedia({audio:false,video:{
        facingMode:"user",width:{ideal:640},height:{ideal:480},frameRate:{ideal:15}}}):
        navigator.mediaDevices.getDisplayMedia({audio:false,video:true}));
      const [track]=stream.getVideoTracks();
      for(const other of stream.getTracks())if(other!==track)other.stop();
      if(picked[kind]!==source||!$("detail").open){track?.stop();return;}
      if(!track||track.readyState==="ended")throw Error("No video");
      source.track=track;
      source.stream=stream;
      const end=reason=>{
        if(picked[kind]!==source)return;
        note=reason;drop(kind);sync();
      };
      track.onended=()=>end("");
      track.onmute=track.onunmute=()=>{
        if(picked[kind]!==source)return;
        mix?.changed?.();notice();show();
      };
      if(camera)source.showPreview=()=>{
        const view=source.preview=player(preview,source);
        function failed(starting=false){
          if(picked.camera!==source||source.preview!==view)return;
          if(starting&&!source.triedMix)return end("Video playback interrupted. Try again.");
          view.stop();source.preview=null;
          show();
        }
        view.ready.then(()=>{
          // A hidden mirror can fail after play resolves. Retire it so a
          // return to camera-only can rebuild the preview without stopping capture.
          if(picked.camera!==source||source.preview!==view)return;
          view.video.onerror=()=>failed();
          if(view.video.error)failed();
        },()=>failed(true));
      };
      note="";
      sync(kind);
    }catch(error){
      if(picked[kind]!==source)return;
      drop(kind);
      note=["NotAllowedError","AbortError"].includes(error.name)?
        (camera?"Camera not shared.":"Screen not shared."):
        (camera?"Camera unavailable. Check permissions.":"Couldn’t share. Your voice call continues.");
      show();
    }
  }
  for(const [kind,control] of Object.entries(choices))control.onclick=()=>toggle(kind);
  return {
    connected(value){
      if(online===value)return;
      online=value;
      if(!online)release();
      show();
    },
    resume(){if(lastNotice)notice(true);},
    close(){
      closed=true;online=false;
      release();
      screen.onclick=camera.onclick=null;
      screen.hidden=group.hidden=true;
      status.textContent="";
      camera.remove();
    }
  };
}

const symbols={
  mic:"M9 6a3 3 0 1 1 6 0v6a3 3 0 0 1-6 0z M5 11v1a7 7 0 0 0 14 0v-1 M12 19v3",
  micOff:"M3 3l18 18 M9.3 5A3 3 0 0 1 15 6v5 M9 9v3a3 3 0 0 0 4 2.8 M5 11v1a7 7 0 0 0 11.5 5.3 M19 11v1l-.3 2 M12 19v3",
  camera:"M3 8a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M15 10l6-3v10l-6-3",
  cameraOff:"M2 2l20 20 M9 6h4a2 2 0 0 1 2 2v3l6-4v10l-2-1.5 M3 6.5v9.5a2 2 0 0 0 2 2h10",
  screen:"M3 6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M8 21h8 M12 14V8 M8.5 11.5 12 8l3.5 3.5",
  sharing:"M3 6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M8 21h8 M10 9h4v4h-4z",
  more:"M5 12h.01 M12 12h.01 M19 12h.01",
  end:"M2 13Q12 4 22 13V16L17 17L15.5 13.5Q12 12 8.5 13.5L7 17L2 16Z"
};
export function callButton(el,name,symbol){
  if(el.dataset.symbol===symbol&&el.title===name)return;
  const svg=pathIcon(symbols[symbol]);
  el.dataset.symbol=symbol;
  el.title=name;
  el.setAttribute("aria-label",name);
  el.replaceChildren(svg,node("span","sr",name));
}

export function callMedia(call,readScreen){
  const {member,portrait,motion}=call;
  const panel=node("div"),visual=node("div"),stageHost=node("div"),controls=node("div");
  panel.id="call-media";visual.id="call-visual";controls.id="call-controls";
  stageHost.id="call-presentation";stageHost.hidden=controls.hidden=true;
  const room=node("div","call-room"),preview=node("div","call-preview");
  preview.setAttribute("role","img");
  preview.hidden=room.hidden=true;
  visual.append(room,preview,stageHost);
  panel.append(visual);
  const bar=$("call-bar"),tools=$("call-tools");
  // The outer conversation can retain its width while a profile/rail
  // takes part of this pane. Observe the bar's full box, not its padded tracks.
  function fitPane(){
    bar.classList.toggle("call-pane-wide",bar.getBoundingClientRect().width>=541);
    // A scrollable lesson must fit through the actual call bar.
    const height=bar.clientHeight;
    stageHost.style.setProperty("--call-height",height?height+"px":"");
  }
  // The wide layout can itself resize the observed bar. Apply the class
  // after the observer's delivery cycle, using the current physical width.
  let paneFrame=null;
  const paneObserver=new ResizeObserver(()=>{
    if(paneFrame!==null)return;
    paneFrame=requestAnimationFrame(()=>{paneFrame=null;fitPane();});
  });
  fitPane();paneObserver.observe(bar,{box:"border-box"});
  const feedback=node("div","call-feedback"),notice=node("span"),retry=button("retry-video",call.avatar?"Retry video":"Retry portrait");
  notice.setAttribute("role","status");
  feedback.hidden=true;
  feedback.append(notice,retry);
  tools.before(feedback,panel,controls);
  const more=button("call-more","");
  callButton(more,"More call options","more");
  more.setAttribute("aria-controls",controls.id);
  $("hangup").before(more);
  const capture=sharing(call,preview);
  const camera=button("agent-camera",""),image=portraitImage(portrait);
  camera.hidden=true;
  controls.append(camera);
  const seen=new Map();
  const recorded=(id,kind,value)=>seen.get(id)===JSON.stringify([kind,value]);
  function refresh(restore=false,withdrawnScreen=false){
    const empty=!controls.querySelector("button:not([hidden])");
    if(empty){
      if(restore||controls.contains(document.activeElement)||document.activeElement===more)$("mute").focus({preventScroll:true});
      options(false);
    }else if(restore&&withdrawnScreen){
      // The retired screen has no replacement action. Keep a neutral
      // launcher instead of choosing the surviving portrait/video option.
      more.hidden=false;
      options(false);
      more.focus({preventScroll:true});
    }else if(restore)options(true);
    more.hidden=empty;
  }
  const stage=createStage(stageHost,{controls,name:member.name,onChange:refresh,readScreen});
  function options(open){
    const restore=controls.contains(document.activeElement);
    controls.hidden=!open;
    more.setAttribute("aria-expanded",String(open));
    const target=open?controls.querySelector("button:not([hidden])"):restore?more:null;
    if(!target)return;
    target.focus({preventScroll:true});
    // In a short bar, options and their launcher can be in different rows.
    // Move only this call's scrollport to expose the newly focused button.
    const placed=elementPlacement(target);
    if(!placed||placed.full)return;
    const {rect,clip}=placed;
    if(rect.top<clip.top)bar.scrollTop+=Math.floor(rect.top-clip.top);
    else if(rect.bottom>clip.bottom)bar.scrollTop+=Math.ceil(rect.bottom-clip.bottom);
  }
  more.onclick=()=>options(controls.hidden);
  controls.onclick=e=>{if(e.target.closest("button"))options(false);};
  function escape(e){
    if(e.key==="Escape"&&!controls.hidden){
      e.preventDefault();e.stopPropagation();options(false);
    }
  }
  bar.addEventListener("keydown",escape,true);
  options(false);refresh();
  let current,hiddenByCaller=false;
  const visualName=call.avatar?"video":"portrait";
  function videoOption(visible){
    const restore=!visible&&document.activeElement===camera;
    camera.hidden=!visible;
    refresh(restore);
  }
  function unavailable(canRetry){
    room.hidden=true;
    room.replaceChildren();
    videoOption(false);
    current=null;
    retry.hidden=!canRetry;
    feedback.hidden=false;
    notice.textContent=member.name+"’s "+visualName+" is unavailable.";
  }
  function video(enabled){
    if(document.activeElement===retry)$("mute").focus({preventScroll:true});
    feedback.hidden=true;
    notice.textContent="";
    current?.stop();current=null;
    room.replaceChildren();room.hidden=true;
    camera.textContent=(hiddenByCaller?"Show ":"Hide ")+member.name+"’s "+visualName;
    if(!enabled){videoOption(false);return;}
    if(call.avatar){
      if(!motion?.stream||!call.video)return unavailable(false);
      const player=node("video");
      player.setAttribute("aria-label",member.name+"’s video");
      player.autoplay=player.muted=player.playsInline=true;
      current={stop(){
        player.onplaying=player.onerror=null;
        player.pause();player.srcObject=null;
      }};
      player.onplaying=()=>{room.hidden=hiddenByCaller;videoOption(true);};
      player.onerror=()=>{current?.stop();unavailable(true);};
      player.srcObject=call.video;
      room.append(player);
      player.play().catch(()=>player.onerror?.());
      return;
    }
    if(!image||motion?.portrait!==portrait||Object.keys(motion).length!==1)return unavailable(false);
    current=createPortrait(image,state=>{
      if(state!=="portrait")return unavailable(true);
      room.hidden=hiddenByCaller;
      videoOption(true);
    });
    current.canvas.setAttribute("role","img");
    current.canvas.setAttribute("aria-label",member.name+"’s portrait (audio only)");
    room.append(current.canvas,node("span","portrait-audio","Portrait · audio only"));

  }
  retry.onclick=()=>{if(!feedback.hidden)video(true);};
  camera.onclick=()=>{
    room.hidden=hiddenByCaller=!room.hidden;
    camera.textContent=(room.hidden?"Show ":"Hide ")+member.name+"’s "+visualName;
  };
  return {
    camera(id,value){
      if(typeof id!=="string"||typeof value!=="boolean")return false;
      if(seen.has(id))return recorded(id,"camera",value);
      seen.set(id,JSON.stringify(["camera",value]));
      if(value!==!!current||!feedback.hidden)video(value);
      return true;
    },
    connected:capture.connected,
    resume:capture.resume,
    offer(id,deck){
      if(typeof id!=="string")return false;
      if(seen.has(id))return recorded(id,"deck",deck);
      if(!stage.offer(deck,id))return false;
      seen.set(id,JSON.stringify(["deck",deck]));
      return true;
    },
    close(){
      paneObserver.disconnect();
      if(paneFrame!==null)cancelAnimationFrame(paneFrame);
      bar.classList.remove("call-pane-wide");
      capture.close();
      bar.removeEventListener("keydown",escape,true);
      current?.stop();
      stage.destroy();
      feedback.remove();panel.remove();more.remove();controls.remove();
    }
  };
}
