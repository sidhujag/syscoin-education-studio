import { $, node } from "./ui.js";

const chunk=256*1024, maxBytes=24*1024*1024;
const formats=new Set(["image/jpeg","image/png","image/webp","image/gif","video/mp4","video/webm","video/quicktime"]);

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

// Sample locally. Only the preview, never the original video or audio, goes to the model.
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

export function mediaDraft({api,hint,locked,changed}) {
  let entries=[];
  const input=$("files"),strip=$("attachments");
  function draw(){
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
      frame.append(image,remove);
      if(entry.file.type.startsWith("video"))frame.append(node("span","","▶"));
      strip.append(frame);
    }
    if(entries.length)strip.append(node("small","","Members get previews and silent video stills."));
  }
  function discard(files){
    for(const f of files){
      URL.revokeObjectURL(f.url);
      if(f.poster)URL.revokeObjectURL(f.poster);
    }
    entries=entries.filter(f=>!files.includes(f));draw();
  }
  function add(list){
    if(locked())return;
    const files=Array.from(list);
    if(files.some(f=>!formats.has(f.type)||!f.size))return hint("Choose a JPG, PNG, GIF, WebP, MP4, MOV or WebM.");
    if(entries.length+files.length>4||[...entries.map(f=>f.file),...files].reduce((n,f)=>n+f.size,0)>maxBytes)
      return hint("Use up to four attachments, 24 MiB total.");
    hint("");
    for(const file of files){
      const f={id:crypto.randomUUID(),file,url:URL.createObjectURL(file),next:0};
      entries.push(f);
      f.prepared=sample(f).then(async blob=>{
        if(!entries.includes(f))return;
        f.poster=URL.createObjectURL(blob);
        draw();
        return encode(blob);
      }).catch(error=>{
        if(!entries.includes(f))return;
        discard([f]);hint(error.message);
      });
    }
    draw();$("draft").focus();
  }
  $("attach").onclick=()=>input.click();
  input.onchange=()=>{add(input.files);input.value="";};
  $("draft").onpaste=e=>{
    if(e.clipboardData?.files.length){e.preventDefault();add(e.clipboardData.files);}
  };
  $("detail").ondragover=e=>{if(e.dataTransfer.types.includes("Files"))e.preventDefault();};
  $("detail").ondrop=e=>{
    if(e.dataTransfer?.files.length){e.preventDefault();if(!$("send").hidden)add(e.dataTransfer.files);}
  };
  async function upload(files,valid){
    const total=files.reduce((n,x)=>n+x.file.size,0);
    let done=0;
    for(const f of files){
      const preview=await f.prepared;
      if(!preview)throw Error("Choose a supported photo or video.");
      for(;f.next*chunk<f.file.size;f.next++){
        const offset=f.next*chunk,data=await encode(f.file.slice(offset,offset+chunk));
        if(!valid()||!entries.includes(f))return false;
        hint("Uploading · "+Math.floor(100*(done+offset)/total)+"%");
        await api("upload",{id:f.id,part:f.next,data,...(f.next?{}:{preview,mime:f.file.type,size:f.file.size})});
      }
      done+=f.file.size;
    }
    return valid()&&files.every(f=>entries.includes(f));
  }
  return {list:()=>entries.slice(),reset:()=>discard(entries),upload,discard};
}

export function mediaViewer(api,hint,refresh){
  const urls=new Set();
  let generation=0;
  const close=()=>{$("photo-view").close();$("photo-full").removeAttribute("src");};
  $("photo-close").onclick=close;
  $("photo-view").onclose=()=>{if(!$("photo-view").open)$("photo-full").removeAttribute("src");};
  const observer=new IntersectionObserver(changes=>{
    for(const {target,isIntersecting} of changes)if(isIntersecting){
      observer.unobserve(target);
      target.loadPreview?.();
    }
  },{root:$("messages"),rootMargin:"120px"});
  function reset(){
    generation++;observer.disconnect();close();
    for(const url of urls)URL.revokeObjectURL(url);
    urls.clear();
  }
  function render(item,file){
    const gen=generation,video=file.mime.startsWith("video/");
    const frame=node("div","chat-file"),button=node("button","preview");
    const image=node("img"),label=node("span","",video?"▶ Play":"Open");
    image.alt=video?"Video preview":"Image preview";
    button.type="button";button.append(image,label);
    const remove=node("button","delete-file","×");
    remove.type="button";remove.title=remove.ariaLabel="Remove attachment";
    frame.append(button,remove);
    const valid=()=>gen===generation&&frame.isConnected;
    const local=new Set();
    frame.release=()=>{
      observer.unobserve(button);
      if(local.has($("photo-full").src))close();
      for(const url of local){URL.revokeObjectURL(url);urls.delete(url);}
      local.clear();
      const player=frame.querySelector("video");
      if(player){player.pause();player.removeAttribute("src");player.load();}
    };
    remove.onclick=async()=>{
      if(!confirm("Remove this attachment from Studio? The message and previous replies will stay."))return;
      remove.disabled=true;
      try{
        await api("remove-media",{id:file.id,event_id:item.id,confirm:true});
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
        parts.push(Uint8Array.from(atob(answer.data),x=>x.charCodeAt(0)));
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
    observer.observe(button);
    let original;
    button.onclick=async()=>{
      button.disabled=true;label.textContent="Opening…";
      try{
        original=original||await load(false);
        if(!valid())return;
        if(video){
          const player=node("video");
          player.controls=true;player.playsInline=true;player.src=original;
          button.replaceWith(player);
          player.play().catch(()=>{});
        }else{
          $("photo-full").src=original;
          $("photo-view").showModal();
          label.textContent="Open";
        }
      }catch{label.textContent="Try again";}
      finally{button.disabled=false;}
    };
    return frame;
  }
  return {render,reset};
}
