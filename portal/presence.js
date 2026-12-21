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
  const timer=setInterval(sample,40);
  if(context.state==="suspended")context.resume().catch(onFailure);
  return ()=>{
    clearInterval(timer);
    detach();
    context.close().catch(()=>{});
  };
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
  function paintPosition(clip){
    const w=clip.videoWidth/2,h=clip.videoHeight/2;
    if(!Number.isInteger(w)||!Number.isInteger(h)||h<=2||w*9!==h*16)throw Error("Invalid call performance");
    // Keep a gutter between the four views, retaining the 16:9 aspect.
    const left=position%2*w,top=Math.floor(position/2)*h;
    draw(clip,w-2*w/h,h-2,left+w/h,top+1);
  }
  function setLevel(value){
    if(!articulated||state==="stopped"||state==="error"||position===value||
        !Number.isInteger(value)||value<0||value>3)return;
    position=value;
    // A speech cue can fall between video frames. Use the new
    // position at exactly the same point in the performance, without seeking.
    if(state==="ready"&&clips[0].readyState>=2){
      try{paintPosition(clips[0]);}catch{failed();}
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
    const next=now=>{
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
          // Keep a single closed-mouth frame until actual playout. Quiet
          // samples still animate the listening pose, a paused player doesn't.
          if(!stopMeter||playing)paintPosition(clip);
          if(audio&&!stopMeter)stopMeter=playoutMeter(audio,value=>{
            playing=value!==null;
            setLevel(value??0);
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
  function start(){
    if(state==="stopped")return;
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
        urls=[source.articulation];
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
    level(value){if(!audio)setLevel(value);},
    get state(){return state;},get hasPortrait(){return hasPortrait;}};
}
