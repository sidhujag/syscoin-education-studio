// Shared with the Meet video surface. The only asset a presentation can
// select is a published Studio clip. A presentation never supplies a URL.
export const STEP_SECONDS=8, CLIP_SECONDS=80, CLIP_TIMEOUT=8000;

export function parsePresentation(raw){
  if(!raw||!Object.hasOwn(raw,"clip"))return parseDeck(raw);
  if(Array.isArray(raw)||Object.keys(raw).length!==1||typeof raw.clip!=="string"||
     !/^[a-z][a-z0-9-]{0,39}$/.test(raw.clip))return null;
  return {clip:raw.clip,src:"/clips/"+raw.clip+".webm"};
}

function label(value,limit){
  return typeof value==="string"&&value.length<=2*limit&&[...value].length<=limit&&
    !/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/.test(value)&&value.trim();
}

export function parseDeck(raw){
  if(!label(raw?.title,80)||!Array.isArray(raw.steps)||!raw.steps.length||raw.steps.length>10)return null;
  const steps=[];
  for(const step of raw.steps){
    if(!label(step?.title,64)||!label(step.text,240))return null;
    const {visual="steps",items=[]}=step;
    if(!["steps","flow","code"].includes(visual)||!Array.isArray(items)||items.length>4||
       !items.every(item=>label(item,36)))return null;
    steps.push({title:step.title,text:step.text,visual,items:[...items]});
  }
  return {title:raw.title,steps};
}

const ink="#f4f5eb",mint="#a5edc7",amber="#ffce8e",muted="#bed2ca";
const sans='"Helvetica Neue", system-ui, sans-serif',mono='ui-monospace, Menlo, monospace';

// Fit the complete copy, including long tokens and scripts without spaces.
function paragraph(ctx,text,x,y,width,height,start,weight,color){
  const words=text.trim().split(/\s+/u);
  for(let size=start;size>=12;size-=2){
    ctx.font=weight+" "+size+"px "+sans;
    const lines=[];
    let line="";
    for(const word of words){
      const joined=line?line+" "+word:word;
      if(ctx.measureText(joined).width<=width){line=joined;continue;}
      if(line)lines.push(line);
      line="";
      for(const char of word){
        if(ctx.measureText(line+char).width>width){lines.push(line);line="";}
        line+=char;
      }
    }
    lines.push(line);
    const spacing=size*1.24;
    if(lines.length*spacing>height)continue;
    ctx.fillStyle=color;
    for(const [i,part] of lines.entries())ctx.fillText(part,x,y+i*spacing,width);
    return lines.length*spacing;
  }
  return 0;
}

// The caller owns the clock and transform. Draw only within this 16:9 tile.
export function drawStep(ctx,deck,index,progress){
  const {title,text,visual,items}=deck.steps[index],count=deck.steps.length;
  const t=Math.max(0,Math.min(progress,1)),active=Math.min(items.length-1,Math.floor(t*items.length));
  const box=(x,y,w,h,r,color)=>{
    ctx.fillStyle=color;
    ctx.beginPath();ctx.roundRect(x,y,w,h,r);ctx.fill();
  };
  const type=(value,x,y,font,color,width)=>{
    ctx.font=font;ctx.fillStyle=color;ctx.fillText(value,x,y,width);
  };
  ctx.save();
  ctx.beginPath();ctx.rect(0,0,1280,720);ctx.clip();
  ctx.textAlign="left";ctx.textBaseline="top";
  const bg=ctx.createLinearGradient(0,0,1280,720);
  bg.addColorStop(0,"#142e27");bg.addColorStop(1,"#0b191b");
  ctx.fillStyle=bg;ctx.fillRect(0,0,1280,720);
  box(54,50,12,30,6,amber);
  type(deck.title,84,48,"600 28px "+sans,mint,906);
  type("STEP "+String(index+1).padStart(2,"0")+" / "+String(count).padStart(2,"0"),
    1030,48,"600 26px "+mono,ink,200);
  box(54,114,1172,2,1,"#3c594f");
  const w=items.length?550:1100;
  const heading=paragraph(ctx,title,54,166,w,165,items.length?54:66,650,ink);
  paragraph(ctx,text,54,196+heading,w,408-heading,items.length?34:42,400,muted);
  if(visual==="code"&&items.length){
    box(652,160,574,420,24,"#081412");
    type("CODE",686,191,"600 22px "+mono,muted,380);
    for(const [i,item] of items.entries()){
      const y=245+76*i;
      if(active===i)box(664,y-14,550,58,8,"#1e4033");
      type(String(i+1),685,y,"24px "+mono,muted,30);
      type(item,730,y,"25px "+mono,active===i?amber:mint,462);
    }
  }else if(items.length){
    const flow=visual==="flow",origin=365-((items.length-1)*112)/2;
    if(flow)box(695,origin,4,112*(items.length-1),2,"#688779");
    for(const [i,item] of items.entries()){
      const y=origin+i*112,on=i===active;
      box(650,y-44,576,88,18,on?mint:"#233e36");
      box(672,y-25,50,50,flow?25:11,on?"#16362c":"#10241e");
      type(String(i+1),689,y-14,"600 26px "+mono,on?amber:mint,28);
      type(item,743,y-17,"600 30px "+sans,on?"#0b241c":ink,455);
    }
  }
  const span=1184/count;
  for(let i=0;i<count;i++){
    box(54+i*span,646,span-12,12,6,i<index?mint:"#3b554d");
    if(i===index&&t>0)box(54+i*span,646,(span-12)*t,12,6,amber);
  }
  ctx.restore();
}

// A private call owns one instance, including any object URLs. The player
// doesn't upload clips, attach tracks to the call or access the microphone.
export function createStage(container,{controls,follow=false,returnFocus,onChange=()=>{},onStop=()=>{}}){
  function make(tag,cls="",text=""){
    const el=document.createElement(tag);
    el.className=cls;el.textContent=text;
    return el;
  }
  function button(text,click,cls=""){
    const el=make("button",cls,text);
    el.type="button";el.onclick=click;
    return el;
  }
  const toggle=button("",()=>stage.active?stop():open(),"stage-toggle");
  toggle.setAttribute("aria-pressed","false");
  controls.append(toggle);
  container.hidden=true;
  container.classList.add("studio-stage");
  const notice=make("small","stage-notice"),blank=make("p","stage-empty");
  notice.setAttribute("role","status");
  const player=make("div","stage-player"),canvas=make("canvas");
  canvas.width=1280;canvas.height=720;
  canvas.setAttribute("role","img");
  const back=button("Previous",()=>jump(-1)),play=button("Play",resume,"primary"),
    next=button("Next",()=>jump(1)),end=button("Stop",stop);
  const position=make("input"),clock=make("span","stage-clock");
  position.type="range";position.min=0;position.step=0.1;
  position.setAttribute("aria-label","Walkthrough position");
  const timeline=make("div","stage-timeline");
  timeline.append(position,clock);
  const transport=make("div","stage-actions");
  transport.append(back,play,next,end);
  const caption=make("article","stage-text");
  const format=button("",()=>readable(caption.hidden));
  function readable(on){
    canvas.hidden=on;caption.hidden=!on;
    format.textContent=on?"Show slide":"Read step";
  }
  player.append(canvas,caption,timeline,transport);
  const clips=make("div","stage-clip"),picker=make("input");
  picker.type="file";picker.accept="video/mp4,video/webm,video/quicktime";picker.hidden=true;
  picker.setAttribute("aria-label","Local video file");
  let use=button("",null);
  const choose=button("Choose clip",()=>picker.click()),create=button("Create video",record),
    download=make("a","stage-download","Download video");
  const actions=make("div","stage-actions");
  actions.append(use,format,choose,create,download,picker);
  const privacy=make("small","stage-privacy");
  container.replaceChildren(blank,player,clips,notice,actions,privacy);

  let offered,deck,video,published,loading,recording,disposed=false;
  let time=0,step=-1,frame=0,start=0,dismissed=false;
  const stage={offer,stop,destroy,canvas,get active(){return !disposed&&!container.hidden;}};
  const duration=()=>deck.steps.length*STEP_SECONDS;
  const stamp=t=>Math.floor(t/60)+":"+String(Math.floor(t%60)).padStart(2,"0");
  const message=text=>notice.textContent=text;
  function controlsView(){
    const ready=!!offered&&!stage.active;
    toggle.classList.toggle("ready",ready);
    toggle.textContent=stage.active?(deck?"Hide walkthrough":"Hide player"):ready?
      (offered.clip?"View shared clip":"View walkthrough"):"View a clip";
    toggle.setAttribute("aria-label",toggle.textContent);
    toggle.setAttribute("aria-pressed",String(stage.active));
    player.hidden=!deck;clips.hidden=!video;blank.hidden=!!(deck||video);
    blank.textContent=offered?.clip?"Your agent offered a silent Studio clip.":
      "Ask for a walkthrough in the call or choose a clip from this device.";
    use.hidden=!offered||offered===deck||offered===published;
    use.textContent=offered?.clip?"Play clip · "+offered.clip:deck?"Open new walkthrough":"Open walkthrough";
    create.hidden=format.hidden=!deck;
    create.textContent=recording?"Cancel video":"Create video";
    download.hidden=!download.hasAttribute("href");
    use.disabled=choose.disabled=position.disabled=play.disabled=!!recording;
    back.disabled=!!recording||step<=0;
    next.disabled=!!recording||!deck||step>=deck.steps.length-1;
    play.textContent=frame?"Pause":deck&&time>=duration()?"Replay":"Play";
    privacy.textContent=deck?"Video saves only these steps, without call audio or camera.":
      "Choose a clip you can show. If you share this screen, others may see it.";
  }
  function offer(raw){
    if(disposed)return false;
    if(raw===null){
      offered=null;
      if(deck||published)stop(false);
      controlsView();
      return true;
    }
    const parsed=parsePresentation(raw);
    if(!parsed)return false;
    if(JSON.stringify(parsed)===JSON.stringify(offered))return true;
    offered=parsed;
    // A press begun on one offer must never load a replacement clip.
    const select=button("",()=>{
      if(offered!==parsed)return;
      if(parsed.clip)showClip(parsed);
      else showDeck();
    });
    use.replaceWith(select);
    use=select;
    // Follow the speaker once. Never steal focus, replace the user's own
    // playback or undo an explicit dismissal when another update arrives.
    if(follow&&!stage.active&&!dismissed){
      open();
      if(offered.clip)showClip(offered);
    }else if(stage.active&&!deck&&!video&&!offered.clip)showDeck();
    else controlsView();
    return true;
  }
  function open(){
    if(disposed)return;
    container.hidden=false;
    if(offered&&!offered.clip)showDeck();
    else controlsView();
    onChange(stage);
  }
  function pause(){
    cancelAnimationFrame(frame);frame=0;
    video?.pause();
  }
  function clear(){
    pause();
    if(recording)cancel();
    if(video){
      clearTimeout(loading);
      video.onloadeddata=video.onerror=video.onvolumechange=null;
      video.ondurationchange=video.ontimeupdate=null;
      if(!published)URL.revokeObjectURL(video.src);
      video.removeAttribute("src");video.load();
      clips.replaceChildren();video=published=null;
    }
    if(download.hasAttribute("href")){
      URL.revokeObjectURL(download.href);download.removeAttribute("href");
    }
    canvas.getContext("2d").clearRect(0,0,1280,720);
    canvas.removeAttribute("aria-label");
    position.removeAttribute("aria-valuetext");
    deck=null;step=-1;time=0;
    caption.replaceChildren();
    picker.value="";message("");
  }
  function stop(explicit=true){
    if(!stage.active)return;
    if(explicit)dismissed=true;
    const inside=container.contains(document.activeElement);
    container.hidden=true;clear();controlsView();
    if(inside)(returnFocus||toggle).focus({preventScroll:true});
    onChange(stage);onStop();
  }
  function destroy(){
    if(disposed)return;
    disposed=true;offered=null;
    document.removeEventListener("visibilitychange",hide);
    window.removeEventListener("pagehide",hide);
    clear();container.hidden=true;
    container.replaceChildren();toggle.remove();
  }
  function hide(){
    if(!stage.active)return;
    pause();
    if(recording)cancel("Video cancelled when you left the page. Start it again here.");
    controlsView();
  }
  document.addEventListener("visibilitychange",hide);
  window.addEventListener("pagehide",hide);

  function showDeck(){
    if(!stage.active||!offered||recording)return;
    const explicit=document.activeElement===use;
    clear();deck=offered;
    // At phone sizes a scaled 720p frame is too small to read. Keep the
    // same timing and highlight in a reflowable view, with the frame on demand.
    readable(container.clientWidth<540);
    position.max=duration();paint(0);controlsView();
    if(explicit)play.focus();
  }
  function paint(value){
    time=Math.max(0,Math.min(value,duration()));
    const i=Math.min(Math.floor(time/STEP_SECONDS),deck.steps.length-1);
    if(i!==step){
      step=i;
      const item=deck.steps[i];
      canvas.setAttribute("aria-label",deck.title+" · "+(i+1)+". "+item.title+". "+item.text+" "+item.items.join(". "));
      caption.replaceChildren(make("small","",String(i+1)+" / "+deck.steps.length+" · "+deck.title),
        make("strong","",item.title),make("p","",item.text));
      if(item.items.length){
        const list=make("ol",item.visual);
        for(const line of item.items)list.append(make("li","",line));
        caption.append(list);
      }
      controlsView();
    }
    const progress=time/STEP_SECONDS-i;
    const lines=caption.querySelectorAll("li");
    const active=Math.min(lines.length-1,Math.floor(progress*lines.length));
    lines.forEach((line,n)=>line.classList.toggle("current",n===active));
    drawStep(canvas.getContext("2d"),deck,i,progress);
    position.value=time;
    clock.textContent=stamp(time)+" / "+stamp(duration());
    position.setAttribute("aria-valuetext","Step "+(i+1)+" of "+deck.steps.length+", "+stamp(time));
  }
  function tick(now){
    if(!deck||!frame)return;
    const elapsed=(now-start)/1000;
    if(elapsed-time>=1/15||elapsed>=duration())paint(elapsed);
    if(time<duration())frame=requestAnimationFrame(tick);
    else{
      frame=0;
      if(recording&&recording.recorder.state!=="inactive")recording.recorder.stop();
      controlsView();
    }
  }
  function resume(){
    if(frame)pause();
    else{
      if(time>=duration())paint(0);
      start=performance.now()-time*1000;frame=requestAnimationFrame(tick);
    }
    controlsView();
  }
  function seek(value){
    if(!deck||recording)return;
    paint(value);start=performance.now()-time*1000;
    if(time===duration())pause();
    controlsView();
  }
  function jump(delta){
    const el=document.activeElement;
    seek((step+delta)*STEP_SECONDS);
    if((el===back||el===next)&&el.disabled)play.focus();
  }
  position.oninput=()=>seek(Number(position.value));

  picker.onchange=()=>{
    const file=picker.files[0];
    picker.value="";
    if(!file||!stage.active||recording)return;
    if(!file.size||!picker.accept.split(",").includes(file.type)){
      message("Choose an MP4, WebM or MOV video.");return;
    }
    showClip(null,file);
  };

  // Only a followed live share or explicit playback can load a published clip. A new offer
  // leaves the current player alone until the caller makes a choice.
  function showClip(source,file){
    if(!stage.active||recording)return;
    const focused=document.activeElement===use;
    clear();
    published=source;
    const clip=video=make("video");
    clip.playsInline=clip.controls=clip.muted=true;
    clip.disableRemotePlayback=clip.disablePictureInPicture=true;
    clip.setAttribute("aria-label",source?"Studio clip · "+source.clip:"Local video");
    function failed(text){
      if(clip!==video)return;
      const inside=clips.contains(document.activeElement);
      clear();controlsView();
      message(text);
      if(inside)(use.hidden?choose:use).focus();
    }
    clip.onerror=()=>failed(source?"This Studio clip is unavailable. Try again or choose a local clip.":
      "This clip could not play. Try another MP4 or WebM.");
    if(source){
      clip.defaultMuted=true;
      clip.onvolumechange=()=>{if(!clip.muted)clip.muted=true;};
      loading=setTimeout(clip.onerror,CLIP_TIMEOUT);
      clip.onloadeddata=()=>clearTimeout(loading);
      clip.ondurationchange=clip.ontimeupdate=()=>{
        // Some WebM recordings only report duration at the end of the file.
        if((Number.isFinite(clip.duration)&&clip.duration>CLIP_SECONDS)||clip.currentTime>CLIP_SECONDS)
          failed("This Studio clip exceeds "+CLIP_SECONDS+" seconds.");
      };
    }
    clip.src=source?source.src:URL.createObjectURL(file);
    const skips=make("div","stage-actions");
    for(const delta of [-10,10]){
      const skip=button(delta<0?"Back 10 s":"Forward 10 s",()=>{
        if(clip===video)clip.currentTime=Math.max(0,clip.currentTime+delta);
      });
      skips.append(skip);
    }
    skips.append(button("Stop",stop));
    clips.append(clip,skips);controlsView();
    message(source?"Studio clip · "+source.clip:"On this device · "+file.name);
    if(source){
      if(focused)clip.focus();
      clip.play().catch(error=>{
        if(clip===video&&error.name!=="AbortError")clip.onerror();
      });
    }
  }

  // Only canvas pixels enter the recorder. Never request camera, microphone
  // or display. Detach all pending chunks on cancellation or call teardown.
  function cancel(reason="Video cancelled."){
    const job=recording;
    recording=null;
    pause();
    if(job?.recorder&&job.recorder.state!=="inactive")job.recorder.stop();
    for(const track of job?.stream?.getTracks()||[])track.stop();
    controlsView();message(reason);
  }
  function record(){
    if(recording)return cancel();
    if(!deck||!stage.active)return;
    pause();
    const job=recording={};
    const failed=()=>{if(job===recording)cancel("This browser couldn’t create the video. You can still play the steps.");};
    try{
      const chunks=[];
      const mimeType=["video/webm;codecs=vp8","video/webm","video/mp4"].find(type=>MediaRecorder.isTypeSupported(type));
      if(!mimeType)return failed();
      paint(0);
      job.stream=canvas.captureStream(15);
      const recorder=job.recorder=new MediaRecorder(job.stream,{mimeType,videoBitsPerSecond:2000000});
      recorder.ondataavailable=event=>{
        if(job===recording&&event.data.size)chunks.push(event.data);
      };
      recorder.onerror=failed;
      recorder.onstop=()=>{
        if(job!==recording)return;
        if(!chunks.length||time!==duration())return failed();
        if(download.hasAttribute("href"))URL.revokeObjectURL(download.href);
        download.href=URL.createObjectURL(new Blob(chunks,{type:recorder.mimeType}));
        download.download="studio-walkthrough."+(mimeType.startsWith("video/mp4")?"mp4":"webm");
        cancel("Your silent walkthrough is ready to download.");
        if(document.activeElement===create)download.focus();
      };
      recorder.start();resume();
      message("Creating a silent video. Keep this page visible for "+duration()+" seconds.");
    }catch{failed();}
  }
  controlsView();
  return stage;
}
