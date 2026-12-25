import { $, node, showProgress } from "./ui.js";

const chunk=256*1024, maxBytes=24*1024*1024;
const formats=new Set(["image/jpeg","image/png","image/webp","image/gif","video/mp4","video/webm","video/quicktime",
  "audio/wav","audio/mpeg","audio/mp4","audio/webm","audio/ogg"]);
const normalize=type=>({"audio/x-wav":"audio/wav","audio/x-m4a":"audio/mp4"}[type]||type.split(";")[0]);

function encode(blob){
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onerror=()=>reject(Error("Couldn’t read this file."));
    reader.onload=()=>resolve(reader.result.split(",")[1]);
    reader.readAsDataURL(blob);
  });
}

function wait(el,event) {
  return new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>el.onerror(),12000);
    el.onerror=()=>{clearTimeout(timer);reject(Error("Your browser can’t preview this file."));};
    el["on"+event]=()=>{clearTimeout(timer);resolve();};
  });
}

// Sample locally. Defaults never include original video or audio in a model request.
async function sample(entry){
  const video=entry.file.type.startsWith("video/");
  const source=video?node("video"):new Image();
  const ready=wait(source,video?"loadeddata":"load");
  source.muted=true;source.playsInline=true;
  source.src=entry.url;
  try{
    await ready;
    const width=source.videoWidth||source.naturalWidth,height=source.videoHeight||source.naturalHeight;
    if(!width||!height)throw Error("Missing image dimensions.");
    const strip=video&&Number.isFinite(source.duration)&&source.duration>0.3;
    const stops=strip?[.1,.5,.9]:[0];
    const scale=Math.min(1,960/(width*stops.length),800/height);
    const w=Math.max(1,Math.round(width*scale)),h=Math.max(1,Math.round(height*scale));
    const canvas=node("canvas");
    canvas.width=w*stops.length;canvas.height=h;
    const ctx=canvas.getContext("2d");
    ctx.fillStyle="#fff";ctx.fillRect(0,0,canvas.width,h);
    for(const [i,stop] of stops.entries()){
      if(stop){
        const seeked=wait(source,"seeked");
        source.currentTime=source.duration*stop;
        await seeked;
      }
      ctx.drawImage(source,i*w,0,w,h);
    }
    for(const quality of [.82,.60,.4,.24,.12]){
      const preview=await new Promise(r=>canvas.toBlob(r,"image/jpeg",quality));
      if(preview?.size && preview.size<=48*1024)return preview;
    }
    throw Error("Try a smaller picture.");
  }finally{
    source.onerror=null;source.removeAttribute("src");
    if(video)source.load();
  }
}

export function mediaDraft({api,hint,feedback,locked,changed,remember}) {
  let entries=[],mode="none",revision=0;
  // An in-flight draft can finish uploading while the next one is typed.
  // Only its own restore action can put those files back in the composer.
  const parked=new Set();
  const kept=f=>entries.includes(f)||parked.has(f);
  const input=$("files"),strip=$("attachments"),attach=$("attach");
  const types=input.accept,title=attach.title,label=attach.ariaLabel;
  const available=()=>mode!=="none";
  function setMode(next){
    if(mode===next)return;
    mode=next;revision++;
    const limited=true;
    input.accept=limited?types.split(",").filter(t=>!t.startsWith("audio/")).join(","):types;
    input.disabled=!available();
    attach.title=limited?"Add photos or videos · Previews only":title;
    attach.ariaLabel=limited?"Attach photos or videos for preview":label;
    if(entries.length)draw();
  }
  function draw(){
    const restore=remember?.();
    paint();
    restore?.();
  }
  function paint(){
    strip.replaceChildren();strip.hidden=!entries.length;
    changed?.();
    for(const entry of entries){
      const frame=node("span","thumb"),image=node("img");
      image.alt=entry.file.name;
      if(entry.poster)image.src=entry.poster;
      else image.alt="Preparing…";
      const remove=node("button","remove","×");
      remove.type="button";remove.ariaLabel="Remove "+entry.file.name;
      remove.onclick=()=>discard([entry]);
      frame.append(entry.mime.startsWith("audio/")?node("b","audio-file","Audio"):image,remove);
      if(entry.file.type.startsWith("video"))frame.append(node("span","","▶"));
      strip.append(frame);
    }
    if(!entries.length)return;
    if(mode==="channel"){
      strip.append(node("small","","People in this channel and tagged agents with preview access can see images or silent video stills. Originals stay in Studio."));
      return;
    }
    strip.append(node("small","",available()?
      "This agent can receive image previews and silent video stills only. Originals stay in Studio.":
      "Previews unavailable. Remove the attachments to send text."));
  }
  function park(files){
    for(const f of files)if(entries.includes(f))parked.add(f);
    entries=entries.filter(f=>!parked.has(f));draw();
  }
  function restore(files){
    for(const f of files)if(parked.delete(f))entries.push(f);
    draw();
  }
  function discard(files){
    for(const f of files){
      parked.delete(f);
      URL.revokeObjectURL(f.url);
      if(f.poster)URL.revokeObjectURL(f.poster);
    }
    entries=entries.filter(f=>!files.includes(f));draw();
  }
  function add(list){
    if(locked()||!available())return;
    const files=Array.from(list);
    if(files.some(f=>!formats.has(normalize(f.type))||!f.size||f.type.startsWith("audio/")))
      return feedback(mode==="channel"?"Choose a photo or video. Channels share visual previews only.":
        "Choose a photo or video. This agent receives visual previews only.");
    if(entries.length+files.length>4||[...entries.map(f=>f.file),...files].reduce((n,f)=>n+f.size,0)>maxBytes)
      return feedback("Use up to four attachments, 24 MiB total.");
    feedback();
    for(const file of files){
      const f={id:crypto.randomUUID(),file,mime:normalize(file.type),url:URL.createObjectURL(file),next:0};
      entries.push(f);
      if(f.mime.startsWith("audio/")){f.prepared=Promise.resolve("");continue;}
      f.prepared=sample(f).then(async blob=>{
        if(!kept(f))return;
        f.poster=URL.createObjectURL(blob);
        draw();
        return encode(blob);
      }).catch(error=>{
        if(!kept(f))return;
        discard([f]);feedback(error.message);
      });
    }
    draw();$("draft").focus();
  }
  attach.onclick=()=>{if(!locked()&&available())input.click();};
  input.onchange=()=>{add(input.files);input.value="";};
  $("draft").onpaste=e=>{
    if(e.clipboardData?.files.length){e.preventDefault();add(e.clipboardData.files);}
  };
  $("detail").ondragover=e=>{if(e.dataTransfer.types.includes("Files"))e.preventDefault();};
  $("detail").ondrop=e=>{
    if(e.dataTransfer?.files.length){e.preventDefault();if(!$("send").hidden)add(e.dataTransfer.files);}
  };
  async function upload(files,valid){
    const current=revision;
    const total=files.reduce((n,x)=>n+x.file.size,0);
    let done=0;
    for(const f of files){
      const preview=await f.prepared;
      if(preview==null)throw Error("Choose a supported photo or recording.");
      for(;f.next*chunk<f.file.size;f.next++){
        const offset=f.next*chunk,data=await encode(f.file.slice(offset,offset+chunk));
        if(!valid()||!available()||revision!==current||!kept(f))return false;
        hint("Uploading · "+Math.floor(100*(done+offset)/total)+"%");
        await api("upload",{id:f.id,part:f.next,data,...(f.next?{}:{preview,mime:f.mime,size:f.file.size})});
      }
      done+=f.file.size;
    }
    return valid()&&available()&&revision===current&&files.every(kept);
  }
  return {list:()=>entries.slice(),reset:()=>discard([...entries,...parked]),upload,park,restore,discard,setMode,available};
}

function evidence(rows,name){
  const detail=node("details","analysis");
  const warning=(rows.some(r=>r.state==="unavailable")?" · original unavailable":"")+
    (rows.some(r=>r.cleanup==="expiry_requested")?" · check deletion":
    rows.some(r=>r.gaps||["unconfirmed","unknown"].includes(r.state))?" · incomplete":"");
  if(rows.some(r=>r.state==="unavailable"))detail.open=true;
  detail.append(node("summary","","Analysis · "+rows.length+(rows.length===1?" recipient":" recipients")+warning));
  const descriptions={pending:"Waiting for a reply",expired:"Permission expired",processing:"Reading",
    audio_sent:"Audio sent inline · no timeline receipt",unconfirmed:"Analysis unconfirmed",
    unavailable:"Original unavailable",unknown:"Coverage unknown",sampled:"Samples returned"};
  const validTime=n=>typeof n==="number"&&Number.isFinite(n)&&n>=0;
  const stamp=n=>Number(n.toFixed(3))+"s";
  for(const row of rows){
    const lines=[name(row.actor)+" · "+(descriptions[row.state]||"Unknown")];
    if(row.state==="unavailable"&&row.reason)lines.push(row.reason);
    // A retained receipt can omit or contain unreadable timing fields. Do
    // not let them hide the conversation or invent observations/deletion.
    let incomplete=false;
    if(row.duration!=null){
      if(validTime(row.duration))lines.push(stamp(row.duration)+(row.has_audio===true?" · audio track":
        row.has_audio===false?" · no audio track":" · audio track unknown"));
      else incomplete=true;
    }
    const samples=Array.isArray(row.samples)?row.samples:[];
    if(row.samples!=null&&!Array.isArray(row.samples))incomplete=true;
    for(const sample of samples){
      if(!sample||typeof sample!=="object"){incomplete=true;continue;}
      const frames=Array.isArray(sample.frames)?sample.frames:null;
      const pics=(frames||[]).filter(validTime).map(stamp);
      const count=sample.count,knownCount=Number.isSafeInteger(count)&&count>=0&&(!frames||count>=frames.length);
      // Preserve each recorded timestamp independently. A missing timestamp
      // is not proof that its frame was absent, and a missing count is not zero.
      if(!frames||pics.length!==frames.length||!knownCount)incomplete=true;
      if(pics.length)lines.push("Frames at "+pics.join(", "));
      if(knownCount){
        const remaining=count-pics.length;
        if(remaining)lines.push(remaining+(pics.length?" more ":" ")+"frame"+(remaining===1?"":"s")+
          " · "+(remaining===1?"timestamp":"timestamps")+" not shown");
        else if(!pics.length)lines.push("No observed frames");
      }else lines.push("Frame count unknown.");
      if(row.has_audio!==false||sample.audio_start!=null){
        if(sample.audio_start==null)lines.push("No audio confirmed");
        else if(validTime(sample.audio_start))lines.push("Audio starts at "+stamp(sample.audio_start));
        else incomplete=true;
      }
    }
    if(incomplete)lines.push("Recorded timing details unavailable.");
    if(row.gaps)lines.push("Some requested coverage could not be verified.");
    if(row.cleanup)lines.push(row.cleanup==="removed"?"Temporary file deleted":row.cleanup==="expiry_requested"?
      "Deletion unconfirmed · 1-hour file expiry requested":"Deletion status unknown");
    detail.append(node("p","",lines.join("\n")));
  }
  return detail;
}

export function validMedia(file){
  return file&&typeof file.id==="string"&&file.id.length>0&&formats.has(file.mime)&&
    Number.isSafeInteger(file.size)&&file.size>0&&file.size<=maxBytes;
}

export function mediaViewer(api,hint,refresh,name,{root=$("messages"),readOnly=false,removed}={}){
  const urls=new Set(),pending=new Set();
  let generation=0;
  const close=()=>{$("photo-view").close();$("photo-full").removeAttribute("src");};
  if(!readOnly){
    $("photo-close").onclick=close;
    $("photo-view").onclose=()=>{if(!$("photo-view").open)$("photo-full").removeAttribute("src");};
  }
  const observer=new IntersectionObserver(changes=>{
    for(const {target,isIntersecting} of changes)if(isIntersecting){
      observer.unobserve(target);
      target.loadPreview?.();
    }
  },{root,rootMargin:"120px"});
  function reset(){
    generation++;observer.disconnect();
    for(const open of pending)open.abort();
    if(!readOnly||urls.has($("photo-full").src))close();
    for(const url of urls)URL.revokeObjectURL(url);
    urls.clear();
  }
  function render(item,file){
    const gen=generation,video=file.mime.startsWith("video/"),audio=file.mime.startsWith("audio/");
    const frame=node("div","chat-file"),button=node("button","preview");
    const open=readOnly?"":"Open";
    const image=node("img"),label=node("span","",audio?"▶ Audio":video?(readOnly?"▶":"▶ Play"):open);
    image.alt=video?"Video preview":"Image preview";
    button.type="button";if(audio)button.classList.add("audio-file");else button.append(image);button.append(label);
    const remove=node("button","delete-file","×");
    remove.type="button";remove.title=remove.ariaLabel="Remove attachment";
    frame.append(button);
    if(!readOnly){
      frame.append(remove);
      if(file.analysis?.length)frame.append(evidence(file.analysis,name));
    }
    let released=false,opening;
    const valid=()=>!released&&gen===generation&&frame.isConnected;
    const local=new Set();
    frame.release=()=>{
      if(released)return;
      released=true;opening?.abort();
      observer.unobserve(button);
      if(local.has($("photo-full").src))close();
      for(const url of local){URL.revokeObjectURL(url);urls.delete(url);}
      local.clear();
      const player=frame.querySelector("video,audio");
      if(player){player.pause();player.removeAttribute("src");player.load();}
    };
    remove.onclick=async()=>{
      if(!confirm("Remove this attachment from Studio? The message and previous replies will stay."))return;
      remove.disabled=true;
      try{
        await api("remove-media",{id:file.id,event_id:item.id,confirm:true});
        removed?.(item.id,file.id);
        if(valid()){frame.release();frame.remove();refresh();}
      }catch(error){
        if(valid()){remove.disabled=false;hint(error.status?error.message:"Removal unconfirmed. Check this chat and try again.");}
      }
    };
    async function load(preview){
      const parts=[];
      for(let part=preview?-1:0;part*chunk<file.size;part++){
        if(!valid())return;
        const answer=await api("media",{event_id:item.id,id:file.id,part});
        if(!valid())return;
        const expected=preview?48*1024:Math.min(chunk,file.size-part*chunk);
        if(readOnly&&(typeof answer.data!=="string"||answer.data.length>Math.ceil(expected/3)*4))throw Error();
        const bytes=Uint8Array.from(atob(answer.data),x=>x.charCodeAt(0));
        if(readOnly&&(!bytes.length||(preview?bytes.length>expected:bytes.length!==expected)))throw Error();
        parts.push(bytes);
        if(preview)break;
      }
      if(!valid())return;
      const url=URL.createObjectURL(new Blob(parts,{type:preview?"image/jpeg":file.mime}));
      local.add(url);urls.add(url);return url;
    }
    button.loadPreview=async()=>{
      try{const url=await load(true);if(url)image.src=url;}
      catch{if(valid())image.alt="Preview unavailable";}
    };
    if(!audio)observer.observe(button);
    let original;
    const full=()=>original??=load(false).catch(error=>{original=null;throw error;});
    if(readOnly)frame.original=full;
    button.onclick=async()=>{
      if(opening||!valid())return;
      // Keep the focused launcher available to the keyboard during its
      // original read, but never let a repeated activation start another.
      const guard=opening=new AbortController(),prior=document.activeElement;
      pending.add(guard);guard.signal.addEventListener("abort",()=>pending.delete(guard),{once:true});
      let owned=true,settleScroll=()=>{};
      const abandon=()=>{owned=false;};
      const options={capture:true,passive:true,signal:guard.signal};
      if(!video&&!audio){
        prior?.addEventListener("blur",abandon,{once:true,signal:guard.signal});
        document.addEventListener("focusin",e=>{if(e.target!==prior)abandon();},options);
        document.addEventListener("input",e=>{if(e.isTrusted)abandon();},options);
        const positions=new Map(),keys={ArrowUp:-1,PageUp:-1,Home:-1,ArrowDown:1,PageDown:1,End:1};
        let intent;
        const capture=target=>{
          for(let el=target;el instanceof Element;el=el.parentElement)
            if(!positions.has(el))positions.set(el,[el.scrollLeft,el.scrollTop]);
        };
        capture(button);capture(document.scrollingElement);
        const remember=el=>{
          if(!positions.has(el))return;
          const [x,y]=positions.get(el),dx=el.scrollLeft-x,dy=el.scrollTop-y;
          positions.set(el,[el.scrollLeft,el.scrollTop]);
          if(intent&&performance.now()-intent.at<500&&
             (intent.touch?(dx||dy):dx&&Math.sign(dx)===intent.x||dy&&Math.sign(dy)===intent.y))abandon();
        };
        const motion=e=>{
          // Home/End can use Ctrl or Meta on native keyboards. Only actual
          // movement in that direction releases the pending reader.
          const edge=e.type==="keydown"&&(e.key==="Home"||e.key==="End");
          if(!e.isTrusted||e.altKey||!edge&&(e.ctrlKey||e.metaKey)||
             e.type==="wheel"&&!e.deltaX&&!e.deltaY||
             e.type==="touchmove"&&e.touches.length!==1||
             e.type==="keydown"&&(e.target!==prior||!Object.hasOwn(keys,e.key)))return;
          capture(e.target);
          // Native keyboard default scrolling starts after keydown. Reconcile
          // any earlier movement before assigning the new key its own intent;
          // wheel and touch may already have moved in the compositor.
          if(e.type==="keydown")for(const el of positions.keys())remember(el);
          intent={at:performance.now(),touch:e.type==="touchmove",x:Math.sign(e.deltaX||0),
            y:Math.sign(e.deltaY||0)||keys[e.key]};
          for(const el of positions.keys())remember(el);
        };
        for(const type of ["wheel","touchmove","keydown"])document.addEventListener(type,motion,options);
        // Confirm actual motion in the requested direction, not an edge
        // gesture or an opposite rounding adjustment in a scrollport.
        document.addEventListener("scroll",e=>remember(e.target===document?document.scrollingElement:e.target),options);
        settleScroll=()=>{for(const el of positions.keys())remember(el);};
      }
      button.ariaDisabled="true";
      const progress=showProgress(node("small"),"Opening…","Loading…");
      label.replaceWith(progress);
      try{
        const url=await full();
        if(!valid())return;
        if(video||audio){
          const player=node(audio?"audio":"video");
          player.controls=true;player.playsInline=true;player.src=url;
          button.replaceWith(player);
          player.play().catch(()=>{});
        }else{
          // The original is cached for another explicit Open if the reader
          // chose a different focus while it was loading.
          settleScroll();
          if(owned&&document.activeElement===prior&&!document.hidden){
            $("photo-full").src=url;
            $("photo-view").showModal();
          }
          label.textContent=open;
        }
      }catch{label.textContent="Try again";}
      finally{guard.abort();opening=null;progress.replaceWith(label);button.removeAttribute("aria-disabled");}
    };
    return frame;
  }
  return {render,reset};
}
