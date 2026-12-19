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

export function mediaDraft({api,hint,feedback,locked,changed,model,remember}) {
  let entries=[],mode="hosted",revision=0;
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
    const limited=mode!=="hosted";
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
    if(mode!=="hosted"){
      strip.append(node("small","",available()?
        "This agent can receive image previews and silent video stills only. Originals stay in Studio.":
        "Previews unavailable. Remove the attachments to send text."));
      return;
    }
    const entry=entries[0],recording=entries.some(e=>!e.mime.startsWith("image/"));
    if(!recording){strip.append(node("small","","Members get image previews."));return;}
    if(entries.length!==1||entry.file.size>8*1024*1024||!/^gpt-6\.3-astra(?:-\d{4}-\d{2}-\d{2})?$/.test(model?.()||"")){
      strip.append(node("small","","Members get previews and silent video stills. Audio stays in Studio. "+
        "For analysis, attach one recording up to 8 MiB on GPT-6.3 Astra."));
      return;
    }
    const label=node("label","analyze"),toggle=node("input");
    toggle.type="checkbox";toggle.checked=!!entry.analyze;
    toggle.onchange=()=>{
      if(locked()){toggle.checked=!!entry.analyze;return;}
      if(toggle.checked&&!confirm("Share this original with OpenAI once per current recipient using "+model()+" within 24 hours? "+
        "Other routes receive neither the original nor a preview. Check Analysis for each recipient. "+
        "This can increase token costs for each reply. "+
        (entry.mime.startsWith("video/")?
          "Video and sound use unrestricted hosted processing. Studio requests file deletion after the reply and a 1-hour file expiry. ":
          "Audio goes inline with the model request. ")+
        "Normal provider retention may apply. Share only with permission.")){
        toggle.checked=false;
      }
      entry.analyze=toggle.checked?model():"";
    };
    label.append(toggle,document.createTextNode(entry.mime.startsWith("video/")?
      "Analyze original video and audio · paid":"Analyze original audio · paid"));
    strip.append(label,node("small","",entry.mime.startsWith("audio/")?
      "Unchecked, audio stays in Studio. Up to 20 minutes for analysis.":
      "Unchecked, members get silent video stills only."));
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
    if(files.some(f=>!formats.has(normalize(f.type))||!f.size||mode!=="hosted"&&f.type.startsWith("audio/")))
      return feedback(mode==="channel"?"Choose a photo or video. Channels share visual previews only.":
        mode==="previews"?"Choose a photo or video. This agent receives visual previews only.":
        "Choose a photo, MP4, MOV, WebM, WAV, MP3, M4A or Ogg.");
    if(entries.length+files.length>4||[...entries.map(f=>f.file),...files].reduce((n,f)=>n+f.size,0)>maxBytes)
      return feedback("Use up to four attachments, 24 MiB total.");
    feedback();
    for(const entry of entries)entry.analyze="";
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
  function resetAnalysis(){
    const all=[...entries,...parked];
    if(!all.some(f=>f.analyze))return false;
    for(const entry of all)entry.analyze="";
    draw();
    return true;
  }
  return {list:()=>entries.slice(),reset:()=>discard([...entries,...parked]),upload,park,restore,discard,resetAnalysis,setMode,available};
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
  const stamp=n=>Number(n.toFixed(3))+"s";
  for(const row of rows){
    const lines=[name(row.actor)+" · "+(descriptions[row.state]||"Unknown")];
    if(row.state==="unavailable"&&row.reason)lines.push(row.reason);
    if(row.duration!=null)lines.push(stamp(row.duration)+(row.has_audio?" · audio track":" · no audio track"));
    for(const sample of row.samples||[]){
      const pics=sample.frames.map(stamp);
      if(pics.length<sample.count)pics.push("+"+(sample.count-pics.length));
      lines.push(pics.length?"Frames at "+pics.join(", "):"No observed frames");
      if(row.has_audio!==false||sample.audio_start!=null)
        lines.push(sample.audio_start==null?"No audio confirmed":"Audio starts at "+stamp(sample.audio_start));
    }
    if(row.gaps)lines.push("Some requested coverage could not be verified.");
    if(row.cleanup)lines.push(row.cleanup==="removed"?"Temporary file deleted":
      "Deletion unconfirmed · 1-hour file expiry requested");
    detail.append(node("p","",lines.join("\n")));
  }
  return detail;
}

export function validMedia(file){
  return file&&typeof file.id==="string"&&file.id.length>0&&formats.has(file.mime)&&
    Number.isSafeInteger(file.size)&&file.size>0&&file.size<=maxBytes;
}

export function mediaViewer(api,hint,refresh,name,{root=$("messages"),readOnly=false,removed}={}){
  const urls=new Set();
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
    let released=false;
    const valid=()=>!released&&gen===generation&&frame.isConnected;
    const local=new Set();
    frame.release=()=>{
      if(released)return;
      released=true;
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
      button.disabled=true;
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
          $("photo-full").src=url;
          $("photo-view").showModal();
          label.textContent=open;
        }
      }catch{label.textContent="Try again";}
      finally{progress.replaceWith(label);button.disabled=false;}
    };
    return frame;
  }
  return {render,reset};
}
