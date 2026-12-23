// One opt-in visual for a call. Only the approved portrait and its own silent
// performance enter this canvas. Playout and the display track stay separate.
function localAsset(path,kind){
  if(typeof path!=="string"||!path.trim())throw Error("Missing call visual");
  const url=new URL(path,location.href);
  if((url.origin===location.origin&&["https:","http:","blob:"].includes(url.protocol))||
      url.protocol==="data:"&&path.startsWith("data:"+kind+"/"))return url.href;
  throw Error("Call visuals must be local");
}

// Estimate the speaker's mouth shape independently of playback volume.
// Match speech_pose in cloud_meet_stage using short windows near 8 kHz.
function speechPose(samples,rate){
  let energy=0;
  for(const x of samples)energy+=x*x;
  const rms=Math.sqrt(energy/samples.length);
  if(rms<.01)return 0;
  const level=rms>=.14?3:rms>=.05?2:1;
  const stride=Math.max(1,Math.round(rate/8000));
  if(samples.length<rate/100)return level;
  let power=0,slope=0,bend=0,last=0,delta=0;
  for(let i=0;i+stride<=samples.length;i+=stride){
    let value=0;
    for(let j=i;j<i+stride;j++)value+=samples[j];
    const step=value-last;
    power+=value*value;
    if(i)slope+=step*step;
    if(i>stride)bend+=(step-delta)**2;
    last=value;delta=step;
  }
  // A narrow tone only carries a gain cue. With speech, stronger high
  // frequencies suggest spread lips, lower ones a more rounded vowel.
  if(!slope)return level;
  const brightness=slope/power, upper=bend/slope;
  if(upper<=brightness+.04)return level;
  if(upper>.9+.5*brightness)return 2;
  return brightness>.13?3:1;
}

// Tap the existing remote stream only. The player retains its own audio path.
// No clone, recorder, local input, connection to a speaker or retained samples.
function playoutMeter(audio,onLevel,onFailure){
  const context=new AudioContext();
  let input,analyser,track;
  const samples=new Float32Array(1024);
  function detach(){
    input?.disconnect();
    input=analyser=track=null;
  }
  function sample(){
    try{
      const stream=audio.srcObject;
      const tracks=stream instanceof MediaStream?stream.getAudioTracks():[];
      const current=tracks.length===1?tracks[0]:null;
      if(context.state!=="running"||!current||current.readyState!=="live"||current.muted||!current.enabled||
          audio.muted||!audio.volume||audio.paused||audio.ended||audio.readyState<2){
        detach();
        return onLevel(null);
      }
      if(track!==current){
        if(track)onLevel(null);
        detach();
        track=current;
        input=context.createMediaStreamSource(stream);
        analyser=context.createAnalyser();
        analyser.fftSize=samples.length;
        input.connect(analyser);
      }
      analyser.getFloatTimeDomainData(samples);
      const pose=speechPose(samples,context.sampleRate);
      samples.fill(0);
      onLevel(pose);
    }catch{onFailure();}
  }
  const timer=setInterval(sample,20);
  if(context.state==="suspended")context.resume().catch(onFailure);
  return ()=>{
    clearInterval(timer);
    detach();
    context.close().catch(()=>{});
  };
}

// An expressive take starts and ends at the same quiet, forward-facing pose.
// Play a whole take before choosing the next one. The single video holds
// eight 64-frame takes and aligned speech crops. One decoder and one clock.
const performanceFrames=64,performanceRate=24;
function repertoire(clip){
  return clip.videoWidth===640&&clip.videoHeight===512;
}

function direction({part,prior,now,heard,spoke},chance){
  // These are turn timings, not a guess at the speaker’s feelings.
  const other=heard>spoke&&now-heard<1400;
  const answering=now-spoke<620&&!other;
  const pause=heard>spoke&&now-heard>=1400&&now-heard<4200;
  // 0 welcome, 1 quiet, 2 glance at notes, 3 interest, 4 acknowledge,
  // 5 emphasis, 6 focused attention, 7 relaxed.
  const choices=other?[1,3,6,3,6,7]:
    answering?[1,4,5,5,7,6]:
    pause?[2,2,6,1,7]:
    [1,1,6,7,7,2,3];
  const options=choices.filter(i=>i!==part&&i!==prior);
  return options[Math.floor(chance*options.length)];
}

// A static host can serve a complete WebM with no HTTP range support.
// Make the approved local asset seekable on every browser. Keep one copy
// for this call only. A failed or cancelled download leaves audio alone.
export async function callVideo(url,signal){
  const limit=8*1024*1024;
  const response=await fetch(url,{signal,credentials:"omit",mode:"same-origin",redirect:"error"});
  if(response.status!==200||!response.body||Number(response.headers.get("content-length"))>limit)
    throw Error("Call visual unavailable");
  let size=0;
  const reader=response.body.getReader(),chunks=[];
  try{
    for(;;){
      const {done,value}=await reader.read();
      if(done)break;
      size+=value.byteLength;
      if(size>limit)throw Error("Call visual too large");
      chunks.push(value);
    }
  }finally{
    reader.releaseLock();
  }
  return new Blob(chunks,{type:"video/webm"});
}

function inTake(clip,acting,mediaTime,now){
  if(clip.seeking||!Number.isFinite(mediaTime))return false;
  if(Math.abs(clip.duration-performanceFrames*8/performanceRate)>.05)
    throw Error("Invalid call performance duration");
  const frame=Math.round(mediaTime*performanceRate)-acting.part*performanceFrames;
  // A decoded frame from before a seek can arrive after "seeked".
  // Wait for the requested segment before choosing another one.
  if(acting.pending){
    if(frame<0||frame>=performanceFrames){
      if(now-acting.pending>1500)throw Error("Call visual did not advance");
      return false;
    }
    acting.pending=0;
  }
  return true;
}

function nextTake(clip,acting,mediaTime,now){
  const frame=Math.round(mediaTime*performanceRate)-acting.part*performanceFrames;
  if(frame>=0&&frame<performanceFrames-1)return;
  const cue=acting.gesture;
  acting.gesture=0;
  const part=cue&&cue!==acting.part?cue:direction({...acting,now},Math.random());
  acting.prior=acting.part;
  acting.part=part;
  acting.pending=now;
  clip.playbackRate=.93+.14*Math.random();
  clip.currentTime=part*performanceFrames/performanceRate+.001;
}

function drawTake(ctx,clip,acting,level,mouthOnly){
  if(mouthOnly)ctx.drawImage(clip,244,122,160,136,488,244,320,272);
  else ctx.drawImage(clip,0,0,640,360,0,0,1280,720);
  const now=performance.now();
  if(!level&&(!acting.jaw||now-acting.spoke>150)){
    acting.jaw=null;
    return;
  }
  // Follow the same jaw trajectory as Meet. The nearest recorded shapes
  // carry the lip, teeth and skin together on the current camera frame.
  if(!acting.jaw){
    acting.opening=0;
    acting.tick=now-1000/performanceRate;
  }
  const keep=Math.exp(-Math.min(50,Math.max(0,now-acting.tick))/50);
  acting.tick=now;
  const opening=level||(now-acting.spoke<50?1:0);
  acting.opening=keep*acting.opening+(1-keep)*opening;
  const weights=[0,1,2,3].map(i=>Math.max(.001,Math.abs(i-acting.opening))**-3);
  const sum=weights.reduce((a,b)=>a+b,0);
  acting.jaw=weights.map(w=>w/sum);
  if(!level){
    acting.jaw[4]=acting.jaw[1];
    acting.jaw[1]=0;
  }
  let total=0;
  for(let i=0;i<acting.jaw.length;i++){
    const weight=acting.jaw[i];
    if(i&&weight<1/255)continue;
    total+=weight;
    if(i){
      ctx.globalAlpha=weight/total;
      ctx.drawImage(clip,(i-1)*160+6,374,148,124,500,256,296,248);
    }
  }
  ctx.globalAlpha=1;
}

// source is supplied by the approved registry, never inferred from messages.
// A dedicated video track transfers ownership. Recorded performances are
// either two loops or one synchronized sheet of four jaw positions.
export function createPresence({portrait,image,source,audio,onChange=()=>{}}){
  const canvas=document.createElement("canvas");
  canvas.width=1280;
  canvas.height=720;
  const ctx=canvas.getContext("2d",{alpha:false});
  const still=new Image(),clips=[];
  // portraitImage() can designate a single tile on a shared sprite sheet.
  const {url,x=0,y=0,grid=1}=typeof image==="string"?{url:image}:image||{};
  let state="loading",hasPortrait=false,talking=false,blend=0,last=0,watch,resolve;
  const ready=new Promise(done=>{resolve=done;});
  const track=source?.track;
  const articulated=source?.articulation!==undefined;
  let position=0,stopMeter,playing=false;
  const download=new AbortController();
  let asset,frame;
  const acting={part:0,prior:-1,pending:0,heard:-Infinity,spoke:-Infinity,jaw:null};
  const ownsVideo=track?.kind==="video"&&typeof MediaStreamTrack!=="undefined"&&track instanceof MediaStreamTrack;
  function setState(next){
    if(state==="stopped"||state===next)return;
    state=next;
    resolve(next);
    onChange(next);
  }
  function clear(){
    ctx.fillStyle="#161e25";
    ctx.fillRect(0,0,canvas.width,canvas.height);
  }
  // Preserve the whole frame even for a portrait or a square performance.
  function draw(frame,width,height,left=0,top=0){
    const scale=Math.min(canvas.width/width,canvas.height/height);
    const w=width*scale,h=height*scale;
    ctx.drawImage(frame,left,top,width,height,(canvas.width-w)/2,(canvas.height-h)/2,w,h);
  }
  function paintPortrait(){
    const width=still.naturalWidth/grid,height=still.naturalHeight/grid;
    // Leave a one-pixel gutter inside each tile. Browser interpolation can
    // otherwise sample a neighbour's pixels while scaling a shared sheet.
    const inset=grid>1?1:0;
    draw(still,width-inset*2,height-inset*2,width*x+inset,height*y+inset);
  }
  function release(){
    download.abort();
    stopMeter?.();
    stopMeter=null;
    still.onload=still.onerror=null;
    clearTimeout(watch);
    for(const clip of clips){
      clip.onerror=clip.onended=clip.onloadeddata=null;
      if(clip.callback!==undefined){
        if(clip.cancelVideoFrameCallback)clip.cancelVideoFrameCallback(clip.callback);
        else cancelAnimationFrame(clip.callback);
      }
      clip.pause();
      clip.srcObject=null;
      clip.removeAttribute("src");
      clip.load();
    }
    clips.length=0;
    if(asset)URL.revokeObjectURL(asset);
    asset=null;
    frame=null;
    if(ownsVideo){
      track.removeEventListener("ended",failed);
      track.stop();
    }
  }
  function stop(){
    if(state==="stopped")return;
    release();
    still.removeAttribute("src");
    hasPortrait=false;
    clear();
    setState("stopped");
  }
  function failed(){
    if(state==="stopped"||state==="error")return;
    release();
    ctx.globalAlpha=1;
    clear();
    if(hasPortrait)paintPortrait();
    setState("error");
  }
  function paintPosition(clip,mouthOnly=false){
    if(repertoire(clip)){
      if(frame)drawTake(ctx,frame.canvas,acting,position,mouthOnly);
      return;
    }
    const w=clip.videoWidth/2,h=clip.videoHeight/2;
    if(!Number.isInteger(w)||!Number.isInteger(h)||h<=2||w*9!==h*16)throw Error("Invalid call performance");
    // Keep a gutter between the four views, retaining the 16:9 aspect.
    const left=position%2*w,top=Math.floor(position/2)*h;
    draw(clip,w-2*w/h,h-2,left+w/h,top+1);
  }
  function setLevel(value,muted=false){
    if(!articulated||state==="stopped"||state==="error"||
        !Number.isInteger(value)||value<0||value>3)return;
    if(value)acting.spoke=performance.now();
    if(position===value&&!(muted&&acting.jaw))return;
    position=value;
    if(muted)acting.jaw=null;
    // A cue can fall between video frames. Muting also clears any
    // remaining articulation right away, without seeking or pausing.
    if(state==="ready"&&(frame||clips[0].readyState>=2)){
      try{paintPosition(clips[0],true);}catch{failed();}
    }
  }
  function paintLoop(now){
    // A short dissolve between full frames can reverse on interruption.
    const active=clips[1]&&talking?1:0,step=(now-last)/110;
    blend=last?blend+Math.max(-step,Math.min(step,active-blend)):active;
    last=now;
    clear();
    for(const [i,v] of clips.entries()){
      if(i===0&&blend===1||i===1&&blend===0)continue;
      ctx.globalAlpha=i===1?blend:1;
      draw(v,v.videoWidth,v.videoHeight);
    }
    ctx.globalAlpha=1;
  }
  // Only declare video ready after actual presentation of decoded frames. In
  // particular, a newly bound track may be live without delivering any pixels.
  function watchFrame(clip){
    const next=(now,info)=>{
      if(!clips.length)return;
      if(track?.readyState==="ended")return failed();
      watchFrame(clip);
      if(clip.paused||clip.readyState<2||!clip.videoWidth)return;
      if(!clip.requestVideoFrameCallback&&clip.currentTime===clip.previous)return;
      clip.previous=clip.currentTime;
      clip.frame=now;
      if(clips.some(v=>v.frame==null))return;
      if(clip!==clips[0]&&last)return;
      if(clips.some(v=>now-v.frame>5000))return failed();
      try{
        if(articulated){
          // Listening motion is independent of remote audio. Mute and
          // pause clear the mouth cue without freezing the whole camera.
          if(repertoire(clip)){
            const time=info?.mediaTime??clip.currentTime,at=performance.now();
            if(!inTake(clip,acting,time,at))return;
            // Decode a frame once, then use that exact image for both the
            // body and every speech pose until the next frame arrives.
            if(!frame){
              const sheet=document.createElement("canvas");
              sheet.width=640;
              sheet.height=512;
              frame=sheet.getContext("2d",{alpha:false});
            }
            frame.drawImage(clip,0,0);
            paintPosition(clip);
            nextTake(clip,acting,time,at);
          }else if(!stopMeter||playing)paintPosition(clip);
          if(audio&&!stopMeter)stopMeter=playoutMeter(audio,value=>{
            playing=value!==null;
            setLevel(value??0,!playing);
          },failed);
        }else paintLoop(now);
      }catch{return failed();}
      clearTimeout(watch);
      watch=setTimeout(failed,5000);
      setState("ready");
    };
    clip.callback=clip.requestVideoFrameCallback?clip.requestVideoFrameCallback(next):requestAnimationFrame(next);
  }
  function playTogether(){
    // Downloads can settle at different times. Start the two performances
    // together so an edit between them does not jump forward in the scene.
    if(!track&&clips.some(v=>v.readyState<2))return;
    for(const video of clips){
      video.onloadeddata=null;
      watchFrame(video);
      video.play().catch(failed);
    }
  }
  async function start(){
    if(state==="stopped"||state==="error")return;
    if(grid>1&&Math.min(still.naturalWidth,still.naturalHeight)<=grid*2)return failed();
    hasPortrait=true;
    clearTimeout(watch);
    paintPortrait();
    if(!source)return setState("portrait");
    try{
      watch=setTimeout(failed,8000);
      if(source.portrait!==portrait)throw Error();
      let urls;
      if(articulated){
        if(track||!/^p(?:0[1-9]|1[0-6])$/.test(portrait)||
            source.articulation!=="/motion/"+portrait+"-articulation.webm")throw Error();
        const data=await callVideo(source.articulation,download.signal);
        if(download.signal.aborted)return;
        asset=URL.createObjectURL(data);
        urls=[asset];
      }else if(track){
        if(!ownsVideo||track.readyState!=="live")throw Error();
        track.addEventListener("ended",failed);
        urls=[null];
      }else urls=[source.listening,source.speaking].map(url=>localAsset(url,"video"));
      for(const url of urls){
        const video=document.createElement("video");
        video.muted=video.defaultMuted=video.playsInline=true;
        video.loop=!track;
        video.onerror=video.onended=failed;
        clips.push(video);
        if(track)video.srcObject=new MediaStream([track]);
        else{
          video.preload="auto";
          video.onloadeddata=playTogether;
          video.src=url;
        }
      }
      if(track)playTogether();
    }catch{failed();}
  }
  clear();
  queueMicrotask(()=>{
    if(state==="stopped")return;
    if(!portrait||![grid,x,y].every(Number.isInteger)||x<0||x>=grid||y<0||y>=grid)return failed();
    still.onload=start;
    still.onerror=failed;
    watch=setTimeout(failed,8000);
    try{still.src=localAsset(url,"image");}
    catch{failed();}
  });
  return {canvas,ready,stop,speaking(value){talking=!!value;},
    gesture(value){acting.gesture=Number.isInteger(value)&&value>=1&&value<8?value:0;},
    level(value){if(!audio)setLevel(value);},
    listening(){if(state==="ready"&&articulated)acting.heard=performance.now();},
    get state(){return state;},get hasPortrait(){return hasPortrait;}};
}
