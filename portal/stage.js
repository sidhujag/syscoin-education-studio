import {trimUnicodeWhitespace} from "./ui.js";

// A static host can serve a complete WebM with no HTTP range support.
// Make the approved local asset seekable on every browser. Keep one copy
// for this call only. A failed or cancelled download leaves audio alone.
async function callVideo(url,signal){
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


// One screen per call. A display request never supplies a URL or opens a device.
export const STEP_SECONDS=8, CLIP_SECONDS=80, CLIP_TIMEOUT=8000;

export function parsePresentation(raw){
  if(raw?.screen===true&&Object.keys(raw).length===1)return {screen:true};
  if(!raw||!Object.hasOwn(raw,"clip"))return parseDeck(raw);
  if(Array.isArray(raw)||Object.keys(raw).length!==1||typeof raw.clip!=="string"||
     !/^[a-z][a-z0-9-]{0,39}$/.test(raw.clip))return null;
  return {clip:raw.clip,src:"/clips/"+raw.clip+".webm"};
}

function label(value,limit){
  return typeof value==="string"&&value.length<=2*limit&&[...value].length<=limit&&
    !/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f\ud800-\udfff]/u.test(value)&&trimUnicodeWhitespace(value);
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

const paragraphSegmenter=typeof Intl.Segmenter==="function"?new Intl.Segmenter(undefined,{granularity:"grapheme"}):null;

// Fit the complete copy, including long tokens and scripts without spaces.
function measureParagraph(ctx,text,width,height,start,weight){
  const words=text.trim().split(/\s+/u);
  sizes:for(let size=start;size>=12;size-=2){
    ctx.font=weight+" "+size+"px "+sans;
    const lines=[];
    let line="";
    for(const word of words){
      const joined=line?line+" "+word:word;
      if(ctx.measureText(joined).width<=width){line=joined;continue;}
      if(line)lines.push(line);
      line="";
      for(const part of paragraphSegmenter&&/[^\x00-\x7f]/u.test(word)?paragraphSegmenter.segment(word):word){
        const char=typeof part==="string"?part:part.segment;
        if(ctx.measureText(line+char).width>width){
          if(line)lines.push(line);
          line="";
          // A single grapheme may be wider than the column. Try smaller
          // type first; at the final size retain it for fillText's width limit.
          if(size-2>=12&&ctx.measureText(char).width>width)continue sizes;
        }
        line+=char;
      }
    }
    lines.push(line);
    const spacing=size*1.24;
    if(lines.length*spacing>height)continue;
    return {font:ctx.font,lines,spacing};
  }
  return {font:ctx.font,lines:[],spacing:0};
}
function paragraph(ctx,text,x,y,width,height,start,weight,color,layout,key){
  const fit=layout?.[key]||measureParagraph(ctx,text,width,height,start,weight);
  if(layout)layout[key]=fit;
  ctx.font=fit.font;
  if(!fit.lines.length)return 0;
  ctx.fillStyle=color;
  for(const [i,part] of fit.lines.entries())ctx.fillText(part,x,y+i*fit.spacing,width);
  return fit.lines.length*fit.spacing;
}

// The caller owns the clock and transform. Draw only within this 16:9 tile.
export function drawStep(ctx,deck,index,progress){
  paintStep(ctx,deck,index,progress);
}
function paintStep(ctx,deck,index,progress,layout){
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
  const heading=paragraph(ctx,title,54,166,w,165,items.length?54:66,650,ink,layout,"heading");
  paragraph(ctx,text,54,196+heading,w,408-heading,items.length?34:42,400,muted,layout,"body");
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

// The receiver can inspect a shared picture without sending input to its author.
function view(picture,name){
  const port=document.createElement("div"),zoom=document.createElement("button");
  port.className="stage-viewport";
  zoom.type="button";
  zoom.ariaPressed="false";
  zoom.ariaLabel=zoom.title="Enlarge "+name+"’s screen on this device";
  zoom.append(picture);
  port.append(zoom);
  zoom.onclick=e=>{
    const fit=zoom.ariaPressed==="true";
    const r=picture.getBoundingClientRect();
    const scale=Math.min(r.width/16,r.height/9);
    const x=e.detail?(e.clientX-r.left-r.width/2)/(16*scale):0;
    const y=e.detail?(e.clientY-r.top-r.height/2)/(9*scale):0;
    zoom.ariaPressed=String(!fit);
    // x is physical image-relative; RTL scrollLeft starts at the right edge.
    const origin=getComputedStyle(port).direction==="rtl"?port.scrollWidth-port.clientWidth:0;
    port.scrollLeft=fit?0:(.5+x)*zoom.offsetWidth-port.clientWidth/2-origin;
    port.scrollTop=fit?0:(.5+y)*zoom.offsetHeight-port.clientHeight/2;
  };
  return port;
}

// One remote screen. Display changes never request access to local devices.
function live(container,name,read,retireFocus){
  const session=new AbortController();
  const notice=document.createElement("span");
  notice.className="stage-notice";
  notice.setAttribute("role","status");
  const canvas=document.createElement("canvas");
  canvas.width=1280;canvas.height=720;
  const viewport=view(canvas,name);
  let timer,expiry,reading=false,denied=false,frameUntil=0,retryDelay=0,retryAt=0;
  function clear(text){
    if(session.signal.aborted)return;
    clearTimeout(expiry);frameUntil=0;
    if(container.firstChild!==notice){
      const focused=document.hasFocus()&&viewport.contains(document.activeElement);
      container.replaceChildren(notice);
      if(focused)retireFocus();
    }
    if(notice.textContent!==text)notice.textContent=text;
  }
  async function refresh(){
    if(session.signal.aborted||document.hidden||reading||denied)return;
    const remaining=retryAt-performance.now();
    // Visibility must not bypass a current service backoff deadline.
    if(remaining>0){clearTimeout(timer);timer=setTimeout(refresh,remaining);return;}
    reading=true;
    const start=performance.now();
    try{
      const {frame}=await read(session.signal);
      // A background tab has no visible screen reader. Keep the existing
      // call and any live frame request, but skip decoding unseen images.
      if(session.signal.aborted)return;
      if(document.hidden){retryDelay=retryAt=0;return;}
      if(performance.now()-start>=2000)clear("Screen paused.");
      else if(!frame)clear("Waiting for "+name+"’s screen…");
      else{
        const bytes=Uint8Array.from(atob(frame),x=>x.charCodeAt(0));
        const picture=await createImageBitmap(new Blob([bytes],{type:"image/jpeg"}));
        try{
          if(session.signal.aborted)return;
          if(document.hidden){retryDelay=retryAt=0;return;}
          if(performance.now()-start<2000&&picture.width===1280&&picture.height===720){
            canvas.getContext("2d").drawImage(picture,0,0);
            if(container.firstChild!==viewport)container.replaceChildren(viewport);
            clearTimeout(expiry);frameUntil=performance.now()+2000;
            expiry=setTimeout(()=>clear("Screen paused."),2000);
          }
        }finally{picture.close();}
      }
      retryDelay=retryAt=0;
    }catch(error){
      if(session.signal.aborted)return;
      if(error.status>=400&&error.status<500&&![408,429].includes(error.status)){
        denied=true;clear("Screen unavailable.");
      }else{
        // Timeout or throttling does not withdraw this exact display.
        // Back off read-only retries, retaining the deadline while hidden.
        clear("Screen unavailable. Reconnecting…");
        retryDelay=retryDelay?Math.min(5000,retryDelay*2):1000;
        retryAt=performance.now()+retryDelay;
      }
    }finally{
      reading=false;
      if(!session.signal.aborted&&!document.hidden&&!denied)
        timer=setTimeout(refresh,Math.max(0,retryDelay?retryAt-performance.now():200-(performance.now()-start)));
    }
  }
  function visibility(){
    clearTimeout(timer);
    if(!document.hidden){
      // Visibility can return before a throttled expiry timer runs.
      if(frameUntil&&performance.now()>=frameUntil)clear("Screen paused.");
      refresh();
    }
  }
  document.addEventListener("visibilitychange",visibility,{signal:session.signal});
  clear("Waiting for "+name+"’s screen…");
  refresh();
  return ()=>{session.abort();clearTimeout(timer);clearTimeout(expiry);canvas.width=0;};
}

// WebKit does not implicitly tab to an overflowing text reader.
function textReader(container,caption,name,signal){
  const clear=()=>{
    container.removeAttribute("role");
    container.removeAttribute("aria-label");
    container.removeAttribute("tabindex");
  };
  // A short lesson can fit its pane but sit below the call controls.
  // Watch the first and last blocks so clipped padding adds no Tab stop.
  const bar=container.closest("#call-bar");
  const view=bar&&new IntersectionObserver(()=>fit(),{root:bar,threshold:1});
  if(view)signal.addEventListener("abort",()=>view.disconnect(),{once:true});
  function outsideBar(first,last){
    if(!bar||!first||bar.scrollHeight<=bar.clientHeight)return false;
    const top=bar.getBoundingClientRect().top+bar.clientTop;
    return first.getBoundingClientRect().top<top||last.getBoundingClientRect().bottom>top+bar.clientHeight;
  }
  function fit(step=false){
    if(signal.aborted)return;
    const first=caption.firstElementChild,last=caption.lastElementChild;
    if(step&&view){
      view.disconnect();
      view.observe(first);view.observe(last);
    }
    const overflow=caption.getClientRects().length&&container.clientHeight&&
      (container.scrollHeight>container.clientHeight||outsideBar(first,last));
    if(overflow||document.activeElement===container){
      container.setAttribute("role","region");
      container.ariaLabel=name+"’s presentation";
      container.tabIndex=overflow?0:-1;
    }else clear();
  }
  // A focused reader can shrink without moving the current keyboard stop.
  container.addEventListener("blur",()=>queueMicrotask(fit),{signal});
  signal.addEventListener("abort",clear,{once:true});
  return fit;
}

export function createStage(container,{controls,name,onChange,readScreen}){
  function element(tag,cls="",text=""){
    const el=document.createElement(tag);
    el.className=cls;
    el.textContent=text;
    return el;
  }
  const toggle=element("button","stage-toggle");
  toggle.type="button";
  if(container.id)toggle.setAttribute("aria-controls",container.id);
  toggle.hidden=container.hidden=true;
  controls.append(toggle);
  container.classList.add("studio-stage");
  let current,started,disposed=false,hidden=false,release,resumeClip;
  // Presenter time continues while the viewer hides the screen.
  const elapsed=()=>(performance.now()-started)/1000;
  function visibility(restoreReader=false){
    const restore=!current&&document.activeElement===toggle;
    toggle.hidden=!current;
    container.hidden=!current||hidden;
    toggle.textContent=(hidden?"Show ":"Hide ")+name+"’s screen";
    toggle.setAttribute("aria-expanded",String(!container.hidden));
    onChange(restore||restoreReader&&(!current||!toggle.getClientRects().length),!current);
    if(restoreReader&&current&&toggle.getClientRects().length)toggle.focus({preventScroll:true});
  }
  function render(restoreReader=false){
    release?.();
    release=resumeClip=null;
    container.replaceChildren();
    visibility(restoreReader);
    if(container.hidden)return;
    container.scrollTop=0;
    const source=current;
    if(source.screen){
      release=live(container,name,signal=>readScreen(source.id,signal),()=>{
        // Only an owned retiring screen control may reopen the existing
        // call options. Keep the current toggle, not a stale frame, in focus.
        if(toggle.hidden)return;
        if(!toggle.getClientRects().length)onChange(true);
        if(toggle.getClientRects().length)toggle.focus({preventScroll:true});
      });
      return;
    }
    if(source.clip){
      const video=element("video"),download=new AbortController();
      let asset;
      video.preload="auto";
      video.defaultMuted=video.muted=video.playsInline=true;
      video.disableRemotePlayback=video.disablePictureInPicture=true;
      video.setAttribute("aria-label",name+"’s screen");
      video.onvolumechange=()=>{if(!video.muted)video.muted=true;};
      function close(){
        clearTimeout(timer);
        download.abort();
        video.onloadedmetadata=video.onloadeddata=video.onerror=video.ontimeupdate=video.ondurationchange=null;
        video.pause();
        video.removeAttribute("src");
        video.load();
        if(asset)URL.revokeObjectURL(asset);
      }
      function failed(){
        if(release!==close)return;
        const focus=container.contains(document.activeElement);
        close();
        release=resumeClip=null;
        const notice=element("span","stage-notice",name+"’s screen is unavailable.");
        const retry=element("button","stage-retry","Retry screen");
        notice.setAttribute("role","status");
        retry.type="button";
        retry.onclick=()=>{
          if(disposed||hidden||current!==source||!container.contains(retry))return;
          render();
          container.querySelector(".stage-viewport button")?.focus({preventScroll:true});
        };
        container.replaceChildren(notice,retry);
        if(focus)retry.focus({preventScroll:true});
      }
      const timer=setTimeout(failed,CLIP_TIMEOUT);
      release=close;
      video.onerror=failed;
      function joinTimeline(initial=false){
        if(disposed||release!==close||!video.readyState)return;
        const at=elapsed(),target=Math.min(at,video.duration,CLIP_SECONDS);
        if(!Number.isFinite(target))return;
        // Some browsers suspend a hidden muted video's native clock.
        // Only catch up when revealing, and leave normal playback untouched.
        if(initial||video.currentTime+.1<target)video.currentTime=target;
        if(at<video.duration&&(initial||video.paused))video.play().catch(failed);
      }
      video.onloadedmetadata=()=>joinTimeline(true);
      resumeClip=()=>joinTimeline();
      video.onloadeddata=()=>clearTimeout(timer);
      video.ondurationchange=video.ontimeupdate=()=>{
        if(video.currentTime>CLIP_SECONDS||Number.isFinite(video.duration)&&video.duration>CLIP_SECONDS)failed();
      };
      container.append(view(video,name));
      // A replacement can start while hidden. Join the presenter's timeline
      // even if the original server can only return the complete file.
      callVideo(source.src,download.signal).then(data=>{
        if(download.signal.aborted)return;
        asset=URL.createObjectURL(data);
        video.src=asset;
      }).catch(failed);
      return;
    }
    const player=element("div","stage-player"),caption=element("article","stage-text");
    const canvas=element("canvas");
    canvas.width=1280;canvas.height=720;
    canvas.setAttribute("role","img");
    player.append(canvas,caption);
    container.append(player);
    const ctx=canvas.getContext("2d");
    // Keep the active line readable when the keyboard shortens the view.
    // Move only this pane, without changing focus or following every redraw.
    let index=-1,line,painted=false,layout;
    // Only the current visible step owns two measured paragraphs. The
    // uncached renderer remains the reference for standalone canvas draws.
    const fonts=document.fonts,changes=new AbortController(),options={signal:changes.signal};
    const fitReader=textReader(container,caption,name,changes.signal);
    const invalidate=()=>{layout=null;};
    for(const event of ["loading","loadingdone","loadingerror"])fonts?.addEventListener(event,invalidate,options);
    for(const event of ["contextlost","contextrestored"])canvas.addEventListener(event,invalidate,options);
    function measured(){
      // The tile uses system fonts. Document faces can be added or removed
      // without a loading event, so use the uncached fit whenever any exist.
      if(fonts?.status!=="loaded"||fonts.size||ctx.isContextLost?.()){invalidate();return;}
      // Font sizes and wrapping widths are fixed tile coordinates. Preserve
      // the native text shaping state, including inherited direction/language.
      const basis=JSON.stringify([canvas.width,canvas.height,devicePixelRatio,getComputedStyle(canvas).direction,
        canvas.closest("[lang]")?.lang,ctx.direction,ctx.lang,ctx.fontKerning,ctx.fontStretch,ctx.fontVariantCaps,
        ctx.letterSpacing,ctx.wordSpacing,ctx.textRendering]);
      if(layout?.basis!==basis)layout={basis};
      return layout;
    }
    function reveal(){
      if(!line?.offsetHeight)return;
      const pane=container.getBoundingClientRect(),row=line.getBoundingClientRect();
      container.scrollTop+=Math.min(row.top-pane.top,Math.max(0,row.bottom-pane.bottom));
    }
    const size=new ResizeObserver(entries=>{
      fitReader();
      // Caption-only reflow changes reader eligibility, not the frame.
      if(entries.every(entry=>entry.target===caption))return;
      invalidate();
      reveal();
      // A compact text reader does not need a raster. A width change can
      // reveal the canvas even after the presentation's clock has finished.
      if(!canvas.getClientRects().length)painted=false;
      else if(!painted)draw();
    });
    size.observe(container);
    size.observe(canvas);
    size.observe(caption);
    function draw(){
      const time=elapsed()/STEP_SECONDS;
      const i=Math.min(Math.floor(time),source.steps.length-1);
      const step=source.steps[i],progress=Math.min(1,time-i);
      if(i!==index){
        invalidate();
        index=i;
        container.scrollTop=0;
        const position=source.steps.length>1?"Step "+(i+1)+" of "+source.steps.length:"";
        canvas.setAttribute("aria-label",[source.title,...(position?[position]:[]),step.title,step.text,...step.items].join(". "));
        caption.replaceChildren(element("small","",source.title),element("strong","",step.title),
          element("p","",step.text));
        if(step.items.length){
          const list=element("ol",step.visual);
          for(const text of step.items)list.append(element("li","",text));
          caption.append(list);
        }
        // The compact text reader replaces the canvas, including its
        // visible position in a multi-step presentation.
        if(position)caption.firstElementChild.append(" · ",element("bdi","stage-position",position));
        fitReader(true);
      }
      const focus=Math.min(step.items.length-1,Math.floor(progress*step.items.length));
      const active=caption.querySelectorAll("li")[focus]||caption.querySelector("p");
      if(active!==line){
        line?.classList.remove("current");
        line?.removeAttribute("aria-current");
        line=active;
        line.classList.add("current");
        if(line.matches("li"))line.setAttribute("aria-current","step");
        reveal();
      }
      painted=!!canvas.getClientRects().length;
      if(painted)paintStep(ctx,source,i,progress,measured());
      else invalidate();
      if(time>=source.steps.length){
        clearInterval(timer);
        // The canvas can return at its last reported size before layout
        // runs. A fresh observation reports its next visible size even then.
        if(!painted){
          size.unobserve(canvas);
          size.observe(canvas);
        }
      }
    }
    const timer=setInterval(draw,100);
    release=()=>{changes.abort();size.disconnect();clearInterval(timer);};
    draw();
  }
  toggle.onclick=()=>{
    hidden=!hidden;
    // Keep an already playing clip muted and on the same timeline.
    // Hiding a live screen stops its frame requests.
    if(current?.clip&&release){
      visibility();
      if(!hidden)resumeClip?.();
    }else render();
  };
  return {
    offer(raw,id){
      if(disposed)return false;
      const parsed=raw===null?null:parsePresentation(raw);
      if(!parsed&&raw!==null)return false;
      if(parsed?.screen){
        if(!readScreen||!id)return false;
        parsed.id=id;
      }
      // A passive replacement can retire a focused Zoom or Retry. The
      // existing call options own the landing, not the incoming screen.
      const restoreReader=document.hasFocus()&&container.contains(document.activeElement);
      current=parsed;
      started=performance.now();
      render(restoreReader);
      return true;
    },
    destroy(){
      disposed=true;
      release?.();
      release=resumeClip=null;
      toggle.remove();
      container.replaceChildren();
      container.hidden=true;
    }
  };
}
