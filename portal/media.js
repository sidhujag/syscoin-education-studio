import { $, node, countLabel, pathIcon, showProgress, elementPlacement, focusChatReader, watchFocusedReader, identitySuffixes, authoredDisplayName, line } from "./ui.js";

import {byteLabel,documentSummary,canPreviewDocument,openDocumentReader,closeDocumentReader,fileIcon,downloadIcon} from "./document-reader.js";

const chunk=256*1024, maxBytes=24*1024*1024;
const previewTypes=new Set(["image/jpeg","image/png","image/webp","image/gif","video/mp4","video/quicktime","video/webm"]);
const formats=new Set([...previewTypes,"audio/wav","audio/mpeg","audio/mp4","audio/webm","audio/ogg"]);
const normalize=type=>type.split(";")[0].toLowerCase();
const documentTypes=new Set(["text/plain","text/markdown","application/json","text/csv","application/pdf","application/octet-stream"]);
const filenameBytes=new TextEncoder();
function safeFilename(value){
  let name=String(value||"Attachment").replace(/[\\/\p{Cc}\p{Cf}\p{Cs}]/gu,"_").trim();
  if(!name||name==="."||name==="..")name="Attachment";
  if(filenameBytes.encode(name).length<=240)return name;
  let prefix="",size=0;
  for(const char of name){size+=filenameBytes.encode(char).length;if(size>240)break;prefix+=char;}
  return prefix.trimEnd()||"Attachment";
}
export const isDocument=file=>!!file&&Number.isSafeInteger(file.size)&&file.size>0&&file.size<=maxBytes&&
  documentTypes.has(file.mime)&&typeof file.filename==="string"&&
  !!file.filename.trim()&&file.filename!=="."&&file.filename!==".."&&filenameBytes.encode(file.filename).length<=240&&
  !/[\\/\p{Cc}\p{Cf}\p{Cs}]/u.test(file.filename)&&/^[a-f0-9]{64}$/.test(file.sha256);
const documentMime=file=>documentTypes.has(normalize(file.type))?normalize(file.type):"application/octet-stream";
export {byteLabel};
async function digest(blob){
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",await blob.arrayBuffer())),b=>b.toString(16).padStart(2,"0")).join("");
}
export async function readDocumentBlob(file,read,valid){
  if(!isDocument(file))throw Error("Invalid file.");
  const parts=[];
  for(let part=0;part*chunk<file.size;part++){
    if(!valid())return;
    const data=await read(part);
    if(!valid())return;
    const expected=Math.min(chunk,file.size-part*chunk);
    if(typeof data!=="string"||data.length>Math.ceil(expected/3)*4)throw Error("Incomplete file.");
    const bytes=Uint8Array.from(atob(data),x=>x.charCodeAt(0));
    if(bytes.length!==expected)throw Error("Incomplete file.");
    parts.push(bytes);
  }
  const blob=new Blob(parts,{type:"application/octet-stream"});
  if(await digest(blob)!==file.sha256)throw Error("File integrity check failed.");
  return valid()?blob:undefined;
}
export function downloadDocumentURL(url,filename){
  const a=node("a");a.href=url;a.download=filename;a.click();
}

function encode(blob){
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onerror=()=>reject(Error("Couldn’t read this file."));
    reader.onload=()=>resolve(reader.result.split(",")[1]);
    reader.readAsDataURL(blob);
  });
}

const previewFailure="Your browser can’t preview this file.";
function wait(el,event) {
  return new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>el.onerror(),12000);
    el.onerror=()=>{clearTimeout(timer);reject(Error(previewFailure));};
    el["on"+event]=()=>{clearTimeout(timer);resolve();};
  });
}

const unsupportedVisual=file=>/^(?:image|audio|video)\//.test(normalize(file.type));
function discardWarning(entry,label){
  // A paste or its edits can exist only in this draft. A selected disk file stays on disk.
  return entry.pasted===undefined?"":label+" from this draft? The pasted text and any edits will be lost.";
}
function documentEntry(file,order,pasted){
  return {id:crypto.randomUUID(),order,file,document:true,mime:documentMime(file),filename:safeFilename(file.name),pasted,
    next:0,prepared:digest(file)};
}
// A generated caption is ordinary text, never an attachment's authored filename.
export function attachmentCaption(files){
  return files.length>1?files.length+" attachments":files[0]?.document?"File attached.":
    files[0]?.file.type.startsWith("video/")?"Video":files.length?"Photo":"";
}
function attachmentLabels(visible){
  const authored=entry=>authoredDisplayName(entry.filename||entry.file.name),ordinal=entry=>"Attachment "+entry.order;
  const display=(entry,mark)=>line(authored(entry),mark),labelOf=(entry,mark)=>"Remove "+display(entry,mark);
  const initial=new Map(visible.filter(entry=>!authored(entry)).map(entry=>[entry.id,ordinal(entry)]));
  const marks=identitySuffixes(visible,authored,ordinal,{initial,labels:(entry,mark)=>[labelOf(entry,mark)]});
  return visible.map(entry=>({name:display(entry,marks.get(entry.id)),mark:marks.get(entry.id)}));
}
function documentChip(entry,name,remove,{files,locked,replace}){
  const frame=node("span","thumb document-thumb"),info=node("bdi","document-name",name);
  const size=node("small","document-size",byteLabel(entry.file.size)+" · "+entry.mime);
  info.title=name;
  if(canPreviewDocument(entry.mime,entry.filename)){
    const source=node("button","document-open");
    const editing=entry.pasted!==undefined;
    source.type="button";source.setAttribute("aria-haspopup","dialog");
    source.append(info,size);
    const valid=()=>files().includes(entry);
    source.onclick=()=>!locked()&&openDocumentReader({source,filename:info.textContent,mime:entry.mime,blob:entry.file,valid,
      pasted:entry.pasted,onSave(value){
        if(locked())return "This draft is temporarily unavailable. Try saving again.";
        if(value===entry.pasted)return true;
        if(!value)return "To remove this file, close the editor and use Remove.";
        const file=new File([value],entry.filename,{type:entry.mime});
        if(files().reduce((total,f)=>total+(f===entry?file.size:f.file.size),0)>maxBytes)
          return "These files exceed 24 MiB. Shorten the text to save it.";
        return replace(file,value);
      }});
    frame.append(source);
    frame.refreshName=()=>{source.ariaLabel=(editing?"Edit ":"Preview ")+info.textContent+" · "+size.textContent;};
    frame.refreshName();
    frame.closeReader=()=>closeDocumentReader(source);
  }else frame.append(info,size);
  frame.append(remove);return frame;
}
export async function uploadAttachments(files,valid,write,hint=()=>{}){
  const total=files.reduce((n,f)=>n+f.file.size,0);
  let done=0;
  for(const f of files){
    if(!valid())return false;
    const prepared=await f.prepared;
    if(prepared==null)return false;
    for(;f.next*chunk<f.file.size;f.next++){
      const offset=f.next*chunk,data=await encode(f.file.slice(offset,offset+chunk));
      if(!valid())return false;
      hint("Uploading · "+Math.floor(100*(done+offset)/total)+"%");
      await write({id:f.id,part:f.next,data,...(f.next?{}:{mime:f.mime,size:f.file.size,
        ...(f.document?{filename:f.filename,sha256:prepared}:{preview:prepared})})});
    }
    done+=f.file.size;
  }
  return valid();
}
// Reveal a new attachment without scrolling the conversation or moving the
// caret. A redraw or a completed upload must respect a later manual scroll.
function revealAddedFile(strip){
  if(strip.childElementCount>1&&strip.scrollWidth>strip.clientWidth)
    strip.scrollLeft=getComputedStyle(strip).direction==="rtl"?-strip.scrollWidth:strip.scrollWidth;
}

// The composer owns the draft and its existing permission/receipt rules.
// This shared adapter only stages inert documents and reconciles chip DOM.
export function documentDraft({input,holder,files,update,locked,feedback,pasteOver}){
  const strip=node("div","document-draft-files"),chooser=node("input"),attach=node("button","icon document-add");
  strip.hidden=true;chooser.type="file";chooser.multiple=true;chooser.hidden=true;chooser.className="document-picker";
  attach.type="button";attach.ariaLabel=attach.title="Add files";
  attach.append(pathIcon("M12 4v16M4 12h16"));
  const rows=new Map();
  strip.addEventListener("focusin",({target})=>{
    if(target.matches(":focus-visible")&&!elementPlacement(target)?.full)target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
  });
  function draw(){
    const list=files(),labels=attachmentLabels(list),disabled=locked(),keep=new Set();
    for(const [i,f] of list.entries()){
      let row=rows.get(f);
      if(!row){
        const remove=node("button","remove");remove.type="button";remove.append(pathIcon("M6 6l12 12M18 6 6 18"));
        remove.onclick=()=>{
          if(locked()||!files().includes(f))return;
          const warning=discardWarning(f,remove.ariaLabel);
          if(warning&&!confirm(warning))return;
          const focused=document.activeElement===remove;update(files().filter(entry=>entry!==f));
          if(focused)input.focus({preventScroll:true});
        };
        const frame=documentChip(f,labels[i].name,remove,{files,locked,replace(file,value){
          // An edited attachment starts at part zero with a fresh upload identity.
          const next=prepare(file,f.order,value);
          update(files().map(entry=>entry===f?next:entry));
          rows.get(next)?.frame.querySelector(".document-open")?.focus({preventScroll:true});
          return true;
        }});
        row={frame,remove};rows.set(f,row);
      }
      const name=row.frame.querySelector(".document-name");
      if(name.textContent!==labels[i].name){name.textContent=labels[i].name;name.title=labels[i].name;}
      const label="Remove "+labels[i].name,title=labels[i].mark?label:"";
      if(row.remove.ariaLabel!==label)row.remove.ariaLabel=label;if(row.remove.title!==title)row.remove.title=title;
      if(row.remove.disabled!==disabled)row.remove.disabled=disabled;
      const size=row.frame.querySelector(".document-size");
      const caption=byteLabel(f.file.size)+" · "+f.mime+(f.failed?" · File failed":"");
      if(size.textContent!==caption)size.textContent=caption;
      const open=row.frame.querySelector(".document-open");
      if(open){
        if(open.disabled!==disabled)open.disabled=disabled;
        row.frame.refreshName();
      }
      if(!row.frame.parentNode)strip.insertBefore(row.frame,strip.children[i]||null);
      keep.add(f);
    }
    for(const [f,row] of rows)if(!keep.has(f)){row.frame.closeReader?.();rows.delete(f);row.frame.remove();}
    if(strip.hidden!==!list.length)strip.hidden=!list.length;
    if(attach.disabled!==disabled)attach.disabled=disabled;if(chooser.disabled!==disabled)chooser.disabled=disabled;
  }
  function reject(reason){feedback(reason);return false;}
  function prepare(file,order,pasted){
    const f=documentEntry(file,order,pasted);
    f.prepared=f.prepared.catch(error=>{
      f.failed=true;if(files().includes(f)){feedback(error.message||"File failed.");draw();}
    });
    return f;
  }
  function add(list,pasted){
    if(locked())return false;
    const chosen=Array.from(list),prior=files();
    if(!chosen.length)return false;
    if(chosen.some(f=>!f.size))return reject("Empty file.");
    if(chosen.some(unsupportedVisual))return reject("Choose a document. Visual attachments aren’t available here.");
    if(prior.length+chosen.length>4||[...prior.map(f=>f.file),...chosen].reduce((n,f)=>n+f.size,0)>maxBytes)
      return reject("Use up to four attachments, 24 MiB total.");
    let order=Math.max(0,...prior.map(f=>f.order));
    const staged=chosen.map(file=>prepare(file,++order,pasted));
    update([...prior,...staged]);input.focus({preventScroll:true});
    revealAddedFile(strip);
    return true;
  }
  attach.onclick=()=>{if(!locked())chooser.click();};
  chooser.onchange=()=>{add(chooser.files);chooser.value="";};
  input.addEventListener("paste",e=>{
    if(e.clipboardData?.files.length){if(add(e.clipboardData.files))e.preventDefault();return;}
    const value=e.clipboardData?.getData("text/plain");
    if(value&&pasteOver(value)&&add([new File([value],"Pasted text.txt",{type:"text/plain"})],value))e.preventDefault();
  });
  for(const host of [holder,strip]){
    host.addEventListener("dragover",e=>{if(e.dataTransfer?.types.includes("Files"))e.preventDefault();});
    host.addEventListener("drop",e=>{if(e.dataTransfer?.files.length){e.preventDefault();e.stopPropagation();add(e.dataTransfer.files);}});
  }
  return {strip,chooser,attach,draw};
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
    if(!width||!height)throw Error(previewFailure);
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
    throw Error("Try a smaller file.");
  }finally{
    source.onerror=null;source.removeAttribute("src");
    if(video)source.load();
  }
}

export function mediaDraft({api,hint,canRemoveFile,feedback,previewError,locked,changed,remember,pasteOver}) {
  let entries=[],mode="none",revision=0;
  // An in-flight draft can finish uploading while the next one is typed.
  // Only its own restore action can put those files back in the composer.
  const parked=new Set();
  const kept=f=>entries.includes(f)||parked.has(f);
  const input=$("files"),strip=$("attachments"),attach=$("attach");
  const notice=$("preview-scope"),access=$("preview-access"),details=$("preview-details");
  access.onclick=()=>{
    if(strip.hidden||details.open)return;
    access.focus({preventScroll:true});
    details.showModal();
  };
  // The launcher may vanish during rotation, a late preview failure or
  // a refused channel read. Leave any newer focus alone.
  const returnFromNotice=()=>{
    if(details.open||!$("detail").open||access.clientWidth)return;
    const active=document.activeElement;
    if(active!==document.body&&active!==access&&!details.contains(active))return;
    focusAttachment();
  };
  // The browser queues close for a later frame. If the opener is gone,
  // hand off now so the next Tab starts in the visible conversation.
  details.oncancel=details.onsubmit=event=>{
    if(access.clientWidth)return;
    event.preventDefault();
    details.close();
    returnFromNotice();
  };
  details.onclose=returnFromNotice;
  access.onblur=event=>{
    if(!event.relatedTarget&&!access.clientWidth)queueMicrotask(returnFromNotice);
  };
  const failed=$("failed-file"),removeFailed=$("remove-failed"),bar=failed.parentElement;
  const previews=$("file-previews"),cross=pathIcon("M6 6l12 12M18 6 6 18");
  removeFailed.replaceChildren(cross);
  // Native Tab can leave just a sliver of the newly focused photo in view.
  previews.addEventListener("focusin",event=>{
    if(previews.scrollWidth>previews.clientWidth&&event.target.matches(":focus-visible"))
      event.target.scrollIntoView({inline:"center",block:"nearest",behavior:"instant"});
  });
  const visual=()=>mode==="channel"||mode==="previews";
  const available=(files=[])=>mode!=="none"&&files.every(f=>f.document||visual());
  function setMode(next){
    if(mode===next)return;
    mode=next;revision++;
    input.disabled=!available();
    attach.title=visual()?"Add files · Photos and videos use previews":"Add files · Visual previews unavailable";
    if(entries.length)draw();
    if(!available()&&document.activeElement===attach)focusAttachment();
  }
  const labels=attachmentLabels;
  function draw(failure){
    const restore=remember?.();
    // The preview explanation can change which row fits beside the draft.
    // Include it before measuring the warning and revealing the editor.
    if(failure)previewError(failure,true);
    paint();
    restore?.();
  }
  function paint(){
    const errors=entries.filter(f=>f.failed);
    const cleared=!failed.hidden&&!errors.length;
    failed.hidden=!errors.length;
    if(errors.length){
      $("file-warning").textContent=errors.length===1?"File failed":errors.length+" failed";
      removeFailed.ariaLabel="Remove failed "+(errors.length===1?"file ":"files ")+errors.map(f=>f.file.name).join(", ");
      $("post").setAttribute("aria-disabled","true");
      $("post").setAttribute("aria-describedby","file-warning");
    }else{
      $("post").removeAttribute("aria-disabled");
      $("post").removeAttribute("aria-describedby");
      removeFailed.removeAttribute("aria-label");
      previewError();
    }
    // A sibling can finish decoding while Remove has focus. Keep each
    // surviving thumbnail and avoid collapsing the strip between paints.
    const keep=new Set(),visible=entries.filter(entry=>!entry.failed);
    const names=labels(visible);
    for(const [i,entry] of visible.entries()){
      const {mark,name}=names[i],label="Remove "+name;
      if(!entry.frame){
        let frame;const image=entry.document?null:node("img"),remove=node("button","remove");
        remove.append(cross.cloneNode(true));
        entry.remove=remove;
        if(image)image.alt="Preparing…";
        remove.type="button";
        remove.onclick=()=>{
          // The warning must name the current exact local attachment,
          // not a filename captured before another thumbnail was added.
          if(!canRemoveFile(entry.id,remove.ariaLabel,{warning:discardWarning(entry,remove.ariaLabel)}))return;
          // A tap can focus the chat dialog instead of the button.
          const active=document.activeElement;
          discard([entry]);
          if(active===remove||active===$("detail"))focusAttachment();
        };
        if(entry.document)frame=documentChip(entry,name,remove,{files:()=>entries,locked,replace(file,value){
          if(!canRemoveFile(entry.id,remove.ariaLabel,{editing:true}))return "The original attachment is unchanged.";
          const next=documentEntry(file,entry.order,value);
          entries[entries.indexOf(entry)]=next;
          watch(next);
          rejection=null;feedback();draw();
          next.frame.querySelector(".document-open").focus({preventScroll:true});
          return true;
        }});
        else{
          frame=node("span","thumb");frame.append(image,remove);
          if(entry.file.type.startsWith("video"))frame.append(node("span","","▶"));
        }
        entry.frame=frame;
      }
      // A second file may share the first one's name. Keep the exact local
      // ordinal through sibling changes and update only its presentation.
      if(entry.remove.ariaLabel!==label)entry.remove.ariaLabel=label;
      const title=mark?label:"";
      if(entry.remove.title!==title)entry.remove.title=title;
      const image=entry.frame.querySelector("img");
      if(entry.document){
        const label=entry.frame.querySelector(".document-name");
        if(label.textContent!==name){label.textContent=name;label.title=name;entry.frame.refreshName?.();}
      }else if(entry.poster){
        if(image.alt!==name)image.alt=name;
        if(!image.src)image.src=entry.poster;
      }
      if(!entry.frame.parentNode)previews.insertBefore(entry.frame,previews.children[i]||null);
      keep.add(entry.frame);
    }
    for(const frame of strip.querySelectorAll(".thumb"))if(!keep.has(frame)){frame.closeReader?.();frame.remove();}
    strip.hidden=!keep.size;
    if(strip.hidden&&!cleared)strip.classList.remove("keep-space");
    const hasDocuments=visible.some(f=>f.document),hasVisual=visible.some(f=>!f.document);
    const previewNotice=mode==="channel"?
      "People in this channel and tagged agents with preview access can see images or silent video stills. Originals stay in Studio.":
      visual()?"This agent can receive image previews and silent video stills only. Originals stay in Studio.":
      "Previews unavailable. Remove the attachments to send text.";
    notice.textContent=[hasDocuments?"Files are shared with the message’s recipients and can be downloaded.":null,
      hasVisual||!hasDocuments?previewNotice:null].filter(Boolean).join(" ");
    const permitted=available(visible);
    const scope=!permitted?"No access":hasDocuments?(hasVisual?"Files & previews":"Files"):"Previews only";
    access.classList.toggle("unavailable",!permitted);
    access.querySelector("span").textContent=scope;
    bar.dataset.kept=countLabel(keep.size,"file");
    $("file-count").textContent=keep.size>1?(hasDocuments?bar.dataset.kept:String(keep.size)):"";
    access.title=$("preview-title").textContent=hasDocuments?"Attachment access":"Preview access";
    const close=details.querySelector("button");if(close)close.ariaLabel=hasDocuments?"Close attachment details":"Close preview details";
    access.ariaLabel=scope+" · "+access.title+(keep.size>1?" · "+keep.size+" attachments":"");
    $("preview-description").textContent=notice.textContent;
    if(strip.hidden&&details.open)details.close();
    changed?.();
  }
  // Removing an upload can still cancel a send. Once the message is
  // on its way, the attached files belong to that delivery.
  function lockRemoval(files,active){
    for(const f of files){
      if(active&&document.activeElement===f.remove)$("draft").focus();
      f.remove.disabled=active;
      const open=f.frame?.querySelector(".document-open");
      if(open){if(active)f.frame.closeReader();open.disabled=active;}
    }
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
      if(f.url)URL.revokeObjectURL(f.url);
      if(f.poster)URL.revokeObjectURL(f.poster);
    }
    entries=entries.filter(f=>!files.includes(f));draw();
  }
  // A rejection can outlive the layout it first appeared in. Use the
  // concise explanation if both warnings, the draft and Send cannot fit. A
  // later resize must never start scrolling a reader back to the draft.
  let rejection;
  function fitRejection(){
    if(!rejection?.label.isConnected)return;
    const {label,short}=rejection;
    const where=elementPlacement(label);
    if(!where)return;
    const top=Math.min($("post").getBoundingClientRect().top,$("draft").getBoundingClientRect().top,
      failed.hidden?Infinity:failed.getBoundingClientRect().top);
    if(where.rect.bottom-top>where.clip.bottom-where.clip.top){
      label.textContent=" "+short;
      rejection=null;
    }
  }
  function reject(reason,short=reason){
    // A direct paste, drop or selection failed before staging. Reveal just
    // this feedback now, without following later reads or stealing focus.
    if(!entries.length)strip.classList.remove("keep-space");
    const label=feedback(reason);
    label.className="file-rejection";
    rejection=short===reason?null:{label,short};
    fitRejection();
    const where=elementPlacement(label);
    if(!where||where.full&&elementPlacement($("post"))?.full)return;
    const {rect,clip}=where;
    const top=$("post").getBoundingClientRect().top;
    if(rect.bottom>clip.bottom)$("chat").scrollTop+=Math.ceil(rect.bottom-clip.bottom);
    else if(top<clip.top)$("chat").scrollTop+=Math.floor(top-clip.top);
  }
  function watch(f){
    f.prepared=(f.document?f.prepared:sample(f)).then(async blob=>{
      if(f.document)return kept(f)?blob:undefined;
      if(!kept(f))return;
      f.poster=URL.createObjectURL(blob);
      draw();
      return encode(blob);
    }).catch(error=>{
      if(!kept(f))return;
      // Keep the failure with its draft, including a parked draft. Losing
      // a preview must never turn the next Send into a caption-only post.
      f.failed=true;
      if(entries.includes(f)){
        const focus=document.activeElement;
        draw(error.message);
        if(focus===attach||f.frame?.contains(focus)||focus===access&&strip.hidden)removeFailed.focus();
      }
    });
  }
  function add(list,pasted){
    if(locked()||!available())return;
    const files=Array.from(list);
    // An empty chooser return is a cancellation. Preserve the prior
    // rejection, the draft and the control that opened the chooser.
    if(!files.length)return;
    if(files.some(f=>!f.size))return reject("Empty file.");
    // Visual uploads retain the existing preview consent and format rules.
    // Other files are inert downloads; a misleading visual MIME cannot
    // bypass the original preview boundary by using a document chip.
    if(files.some(f=>unsupportedVisual(f)&&
      (!visual()||!previewTypes.has(normalize(f.type)))))
      return reject(!visual()?"Visual previews unavailable. You can still attach files.":
        "Choose a photo or video. Media uses visual previews only; other files can be attached.",!visual()?"Visual previews unavailable.":"Photo, video, file.");
    const tooMany=entries.length+files.length>4;
    if(tooMany||[...entries.map(f=>f.file),...files].reduce((n,f)=>n+f.size,0)>maxBytes)
      return reject("Use up to four attachments, 24 MiB total.",tooMany?"Max four files.":"24 MiB maximum.");
    strip.classList.remove("keep-space");
    rejection=null;feedback();
    for(const file of files){
      const order=Math.max(0,...entries.map(entry=>entry.order))+1;
      const documentFile=!previewTypes.has(normalize(file.type));
      const f=documentFile?documentEntry(file,order,pasted):{id:crypto.randomUUID(),order,file,document:false,mime:normalize(file.type),url:URL.createObjectURL(file),next:0};
      entries.push(f);
      watch(f);
    }
    draw();$("draft").focus();
    revealAddedFile(previews);
    // The attachment strip can push Send below the focused text.
    const form=elementPlacement($("send"));
    if(form&&form.rect.bottom>form.clip.bottom)$("chat").scrollTop+=Math.ceil(form.rect.bottom-form.clip.bottom);
    return true;
  }
  // Apps replaces the single Attach button with a shared launcher. Resolve
  // the current control when focus returns, including after a slow load.
  const launcher=()=>attach.form.querySelector(".apps-add")||attach;
  function focusAttachment(){
    if(!$("send").clientWidth)return focusChatReader();
    const next=failed.hidden?available()&&launcher():removeFailed;
    (next?.clientWidth&&!next.disabled?next:$("draft")).focus();
  }
  // Touch adjustment can redirect a tap in the cleared gap to a nearby
  // message. Check the actual contact before the browser moves its click.
  let touch;
  $("chat").addEventListener("pointerdown",e=>{
    touch=e.pointerType==="touch"?[e.clientX,e.clientY]:null;
  });
  $("chat").addEventListener("mousedown",e=>{
    if(e.button||!strip.classList.contains("keep-space")||!bar.contains(document.activeElement))return;
    const hit=touch?document.elementFromPoint(...touch):e.target;
    const warning=touch&&$("receipt").querySelector(".file-rejection");
    if(hit===attach.form||hit===bar||hit===strip||touch&&hit===e.currentTarget||
       warning&&(hit===warning||hit===$("receipt")))e.preventDefault();
  });
  // Give a cleared, otherwise empty row back to the editor once the
  // user returns to it. A remaining refusal still needs the shared row.
  $("draft").addEventListener("focus",()=>{
    removeFailed.form.style.removeProperty("--removed-edge");
    strip.classList.remove("pair-start","pair-end","flush");
    if(strip.hidden&&failed.hidden&&!$("receipt").querySelector(".file-rejection"))strip.classList.remove("keep-space");
  });
  removeFailed.onclick=()=>{
    // Leave the cleared target inert beside surviving photos or a
    // separate refusal. A second touch must not select the caption.
    // A wide composer can keep Remove beside the draft even when there
    // is height for a separate row. Preserve the space it actually used.
    const place=elementPlacement(removeFailed);
    if(!place)return;
    const {rect,clip}=place,field=$("draft").getBoundingClientRect();
    const inline=rect.bottom>field.top;
    // Scrolling up to Remove can leave the next row below the fold. Keep
    // the old button's column clear when focus brings that row back.
    const gap=parseFloat(getComputedStyle(bar).getPropertyValue("--touch-space"));
    const shifted=!inline&&clip.bottom-rect.bottom<Math.max(field.height,rect.height)+gap;
    if(strip.hidden&&inline)failed.classList.remove("own-row");
    strip.classList.add("keep-space");
    discard(entries.filter(f=>f.failed));
    // A lone failure leaves its gap at the start. Among photos it was
    // between Preview and the trailing controls. Measure the restored bar.
    const box=bar.getBoundingClientRect(),ltr=getComputedStyle(bar).direction==="ltr";
    // Apps can share the row with Remove. Reserve the entire gap from
    // the restored launcher to the far edge of the old button.
    if(inline){
      const add=launcher().getBoundingClientRect();
      const width=ltr?rect.right-add.right:add.left-rect.left;
      bar.style.setProperty("--cleared-label-width",width+"px");
    }else bar.style.removeProperty("--cleared-label-width");
    const edge=strip.hidden===ltr?rect.right-box.left:box.right-rect.left;
    // Pair Emoji with Send when there is no room for two buttons past
    // the gap. Use the leading inset if needed to keep two on each row.
    const photos=!strip.hidden&&shifted;
    const paired=photos&&edge<3*rect.width+gap&&box.width-edge>=2*rect.width-gap;
    strip.classList.toggle("pair-start",paired);
    strip.classList.toggle("pair-end",photos&&!paired);
    strip.classList.toggle("flush",paired&&box.width-edge<2*rect.width+gap);
    removeFailed.form.style.setProperty("--removed-edge",shifted||!inline&&!strip.hidden?edge+"px":"");
    focusAttachment();
  };
  attach.onclick=()=>{if(!locked()&&available())input.click();};
  input.onchange=()=>{add(input.files);input.value="";};
  $("draft").onpaste=e=>{
    if(e.clipboardData?.files.length){e.preventDefault();add(e.clipboardData.files);return;}
    const value=e.clipboardData?.getData("text/plain");
    if(!value||!pasteOver(value))return;
    // Preserve the textarea and its native selection/undo state. Only
    // consume clipboard text after a complete local attachment is staged.
    if(add([new File([value],"Pasted text.txt",{type:"text/plain"})],value))e.preventDefault();
  };
  $("detail").ondragover=e=>{if(e.dataTransfer.types.includes("Files"))e.preventDefault();};
  $("detail").ondrop=e=>{
    if(e.dataTransfer?.files.length){e.preventDefault();if(!$("send").hidden)add(e.dataTransfer.files);}
  };
  async function upload(files,valid){
    const current=revision;
    // Removing any attachment cancels this whole send. A parked draft
    // still owns all its files while the next message is being typed.
    const active=()=>valid()&&available(files)&&(!files.some(f=>!f.document)||revision===current)&&files.every(f=>kept(f)&&!f.failed);
    return uploadAttachments(files,active,body=>api("upload",body),hint);
  }
  return {labels,list:()=>entries.slice(),reset:()=>discard([...entries,...parked]),upload,lockRemoval,park,restore,discard,setMode,available,visual,fitRejection};
}

export function validMedia(file){
  return file&&typeof file.id==="string"&&file.id.length>0&&(isDocument(file)||formats.has(file.mime)&&!file.filename&&!file.sha256)&&
    Number.isSafeInteger(file.size)&&file.size>0&&file.size<=maxBytes;
}

// The latest local recording action owns automatic playback across Chats,
// threads and Shared. Older valid reads may still mount a paused player.
let recordingIntent;
function chooseRecording(){
  // Native resume changes paused before its queued play event arrives.
  // Those earlier resumes do not cancel the new request.
  const players=document.querySelectorAll(".chat-file :is(audio,video)");
  return recordingIntent=new WeakSet([...players].filter(player=>!player.paused));
}
export function mediaViewer(api,refresh,{root=$("messages"),readOnly=false,removed,retirePhoto}={}){
  const urls=new Set(),pending=new Set();
  let documentSource;
  let generation=0;
  const clearPhoto=()=>{$("photo-full").removeAttribute("src");$("photo-view").ariaLabel="Attached image";};
  const close=()=>{$("photo-view").close();clearPhoto();};
  if(!readOnly){
    $("photo-close").onclick=close;
    $("photo-view").onclose=()=>{if(!$("photo-view").open)clearPhoto();};
  }
  const observer=new IntersectionObserver(changes=>{
    for(const {target,isIntersecting} of changes)if(isIntersecting){
      observer.unobserve(target);
      target.loadPreview?.();
    }
  },{root,rootMargin:"120px"});
  function reset(){
    generation++;observer.disconnect();
    if(documentSource){closeDocumentReader(documentSource);documentSource=null;}
    for(const open of pending)open.abort();
    if(!readOnly||urls.has($("photo-full").src))close();
    for(const url of urls)URL.revokeObjectURL(url);
    urls.clear();
  }
  function render(item,file){
    const gen=generation,documentFile=isDocument(file),video=file.mime.startsWith("video/"),audio=file.mime.startsWith("audio/");
    const frame=node("div",documentFile?"chat-file document-file":"chat-file"),button=node("button",documentFile?"preview document-download":"preview");
    const picture=!documentFile&&!audio&&!video;
    const preview=documentFile&&canPreviewDocument(file.mime,file.filename)?node("button","document-open"):null;
    if(picture){
      button.classList.add("photo-preview");
    }
    const open=documentFile?"Download":readOnly?"":"Open";
    const image=node("img"),label=node("span","",audio?"▶ Audio":video?(readOnly?"▶":"▶ Play"):open);
    image.alt=video?"Video preview":"Image preview";
    button.type="button";
    if(documentFile){
      if(preview){
        preview.type="button";preview.setAttribute("aria-haspopup","dialog");
        frame.append(preview);
      }
      const primary=preview||button,details=node("span","document-details");
      details.append(node("bdi","document-name",file.filename),node("small","document-size",documentSummary(file.size,file.mime,file.filename)));
      primary.classList.add("document-primary");
      primary.append(fileIcon(file.filename),details);
      button.append(downloadIcon());
      button.title="Download "+file.filename;
      label.className="document-action";
    }else if(audio)button.classList.add("audio-file");else button.append(image);
    button.append(label);
    const remove=node("button","delete-file");
    remove.type="button";
    const ordinal=item.media?.indexOf(file),attachment=ordinal>=0&&item.id?"attachment "+(ordinal+1)+" from message #"+item.id:"attachment";
    remove.title=remove.ariaLabel="Remove "+(documentFile?file.filename+" · "+attachment:attachment);
    if(documentFile){
      if(preview){
        preview.title=file.filename;
        preview.ariaLabel="Preview "+file.filename+" · "+attachment;
        preview.setAttribute("aria-description",byteLabel(file.size)+" · "+file.mime);
      }
      button.ariaLabel="Download "+file.filename+" · "+byteLabel(file.size)+" · "+file.mime+" · "+attachment;
    }
    else if(!readOnly)button.ariaLabel=(audio?"Play audio":video?"Play video":"Open image")+" · "+attachment;
    frame.append(button);
    if(!readOnly){
      const bin=pathIcon("M3 6h18M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2M5 6l1 13a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2l1-13M10 10v7m4-7v7");
      Object.assign(bin.style,{display:"block",margin:"auto",width:"20px",height:"20px",fill:"none",
        stroke:"currentColor",strokeWidth:"1.75",strokeLinecap:"round",strokeLinejoin:"round"});
      remove.append(bin);frame.append(remove);
    }
    let released=false,opening;
    const valid=()=>!released&&gen===generation&&frame.isConnected;
    const local=new Set();
    function revoke(url){
      URL.revokeObjectURL(url);local.delete(url);urls.delete(url);
    }
    frame.release=(retiring=false,focusRoot=root)=>{
      if(released)return;
      released=true;opening?.abort();
      const ownedDocument=preview&&documentSource===preview&&closeDocumentReader(preview);
      if(preview&&documentSource===preview)documentSource=null;
      const dialog=$("photo-view"),photo=local.has($("photo-full").src);
      const ownedPhoto=photo&&dialog.open&&dialog.contains(document.activeElement);
      // The modal returns focus to its source only when it closes. Sample
      // that return before the caller retires the exact attachment frame.
      if(photo)close();
      const active=document.activeElement;
      const retiringFocus=frame.contains(active)||ownedDocument&&active===document.body||
        ownedPhoto&&(active===document.body||dialog.contains(active));
      if(focusRoot&&retiringFocus){
        if(!focusRoot.hasAttribute("tabindex"))focusRoot.tabIndex=-1;
        focusRoot.focus({preventScroll:true});
      }else if(retiring&&(ownedPhoto||ownedDocument)&&retiringFocus)retirePhoto?.(ownedDocument?preview:button);
      observer.unobserve(button);
      for(const url of local)revoke(url);
      const player=frame.querySelector("video,audio");
      if(player){player.pause();player.removeAttribute("src");player.load();}
    };
    // Keep removal feedback with its attachment. A message or thread
    // delivery receipt can be waiting for confirmation at the same time.
    const status=node("small","remove-status");
    status.setAttribute("role","status");
    remove.onclick=async()=>{
      if(!valid()||remove.ariaDisabled==="true")return;
      if(!confirm(remove.ariaLabel+"? The attachment will be permanently removed from Studio. The message and previous replies will stay."))return;
      remove.ariaDisabled="true";
      frame.append(showProgress(status,"Removing…","Still removing…",{announce:false}));
      try{
        await api("remove-media",{id:file.id,event_id:item.id,confirm:true});
      }catch(error){
        if(valid()){
          remove.removeAttribute("aria-disabled");
          status.textContent=error.status?error.message:"Removal unconfirmed. Check this chat and try again.";
        }
        return;
      }
      removed?.(item.id,file.id);
      if(valid()){frame.release();frame.remove();refresh();}
    };
    async function load(preview){
      if(documentFile){
        const blob=await readDocumentBlob(file,async part=>(await api("media",{event_id:item.id,id:file.id,part})).data,valid);
        if(!blob||!valid())return;
        verified=blob;
        const url=URL.createObjectURL(blob);local.add(url);urls.add(url);return url;
      }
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
    if(!audio&&!documentFile)observer.observe(button);
    let original,action,recordingName,verified;
    function failed(){
      label.textContent="Try again";
      if(picture)label.classList.add("photo-retry");
      else label.classList.add("media-retry");
      button.ariaLabel="Try again · "+(action??=button.ariaLabel);
    }
    const full=()=>original??=load(false).catch(error=>{original=null;throw error;});
    if(readOnly){
      frame.original=full;
      // A retained shelf entry can get a new local time without losing the
      // retry state or replacing its player or original attachment.
      frame.setOpenLabel=(value,name)=>{
        // The shelf assigns a stable generated file name, independent of
        // later sibling removal or a time/author caption change.
        if(name!==undefined)recordingName=name;
        const retry=action!==undefined&&button.ariaLabel==="Try again · "+action;
        if(action!==undefined)action=value;
        button.ariaLabel=(retry?"Try again · ":"")+value;
      };
    }
    if(preview){
      const notice=node("small","document-notice");
      notice.setAttribute("role","status");frame.append(notice);
      preview.onclick=async()=>{
        if(!valid()||preview.ariaDisabled==="true")return;
        // Moving on during a fetch cancels the open, even if focus returns.
        preview.focus({preventScroll:true});
        const guard=new AbortController();
        const abandon=()=>guard.abort();
        pending.add(guard);
        preview.addEventListener("blur",abandon,{once:true,signal:guard.signal});
        document.addEventListener("visibilitychange",abandon,{once:true,signal:guard.signal});
        preview.ariaDisabled="true";notice.textContent="Opening…";
        try{
          await full();
          if(!valid()||guard.signal.aborted||document.activeElement!==preview||document.hidden)return;
          notice.textContent="";
          documentSource=preview;
          openDocumentReader({source:preview,filename:file.filename,mime:file.mime,blob:verified,valid});
        }catch{
          if(valid()&&!guard.signal.aborted)notice.textContent="Couldn’t preview this file. Try again.";
        }finally{
          pending.delete(guard);guard.abort();preview.removeAttribute("aria-disabled");
          if(notice.textContent==="Opening…")notice.textContent="";
        }
      };
    }
    button.onclick=async()=>{
      if(opening||!valid())return;
      // A WebKit tap can leave focus on the dialog instead of its photo.
      if(picture&&document.activeElement===button.closest("dialog"))button.focus({preventScroll:true});
      // Keep the focused launcher available to the keyboard during its
      // original read, but never let a repeated activation start another.
      const guard=opening=new AbortController(),prior=document.activeElement;
      const intent=video||audio?chooseRecording():null;
      pending.add(guard);guard.signal.addEventListener("abort",()=>pending.delete(guard),{once:true});
      // A late thumbnail can grow below the log edge in the very frame
      // that the original arrives, before the resize observer runs.
      const launch=video&&root&&prior===button&&!image.naturalWidth&&elementPlacement(button);
      const reader=launch?.full?watchFocusedReader(button,{port:root}):null;
      if(reader)guard.signal.addEventListener("abort",reader.close,{once:true});
      let owned=true,settleScroll=()=>{};
      const abandon=()=>{owned=false;};
      const options={capture:true,passive:true,signal:guard.signal};
      if(picture){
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
      const progress=showProgress(node("small"),documentFile?"Downloading…":"Opening…","Loading…");
      label.replaceWith(progress);
      try{
        const url=await full();
        if(!valid())return;
        if(documentFile){
          downloadDocumentURL(url,file.filename);
          label.textContent=open;label.classList.remove("media-retry");
          if(action)button.ariaLabel=action;
        }else if(video||audio){
          const player=node(audio?"audio":"video");
          // A successful read can still fail to decode. Retire only this
          // original so Play and Download can share the next explicit read.
          player.addEventListener("error",()=>{
            if(!valid()||!frame.contains(player))return;
            const focused=document.activeElement===player;
            original=null;revoke(url);failed();player.replaceWith(button);
            if(focused)button.focus({preventScroll:true});
          },{once:true});
          player.controls=true;player.playsInline=true;player.src=url;
          const currentPlayer=()=>valid()&&frame.contains(player);
          const choose=e=>{if(e.isTrusted&&currentPlayer())recordingIntent=null;};
          player.addEventListener("pointerdown",choose);
          player.addEventListener("keydown",e=>{if(e.key===" "||e.key==="Enter")choose(e);});
          // Native controls can consume input internally. A later resume
          // still supersedes a pending start. Our own play() is not a resume.
          let initialPlay=false;
          player.addEventListener("pause",()=>{
            if(player.paused)recordingIntent?.delete(player);
          });
          player.addEventListener("play",()=>{
            if(initialPlay){initialPlay=false;return;}
            if(currentPlayer()&&!player.paused&&!recordingIntent?.has(player))recordingIntent=null;
          });
          const recording=readOnly?recordingName:attachment;
          player.ariaLabel=(audio?"Audio recording":"Video recording")+(recording?" · "+recording:"");
          const focused=document.activeElement===button,placed=focused&&elementPlacement(button);
          const reveal=placed&&(placed.full||placed.visible&&reader?.reveal()&&placed.rect.height>launch.rect.height);
          button.replaceWith(player);
          if(focused)player.focus({preventScroll:!reveal});
          if(intent===recordingIntent&&currentPlayer()){
            initialPlay=true;
            player.play().catch(()=>{initialPlay=false;});
          }
        }else{
          // A complete response can still contain an unreadable image.
          // Check it before taking focus. Only an explicit retry reads again.
          const photo=node("img");
          photo.src=url;
          try{await photo.decode();}
          catch{
            if(valid()){original=null;revoke(url);failed();}
            return;
          }
          if(!valid())return;
          // The original is cached for another explicit Open if the reader
          // chose a different focus while it was loading.
          settleScroll();
          if(owned&&document.activeElement===prior&&!document.hidden){
            const name=readOnly?recordingName:attachment;
            $("photo-view").ariaLabel="Attached image"+(name?" · "+name:"");
            $("photo-full").src=url;
            $("photo-view").showModal();
          }
          label.textContent=open;
          label.classList.remove("photo-retry");
          if(action)button.ariaLabel=action;
        }
      }catch{failed();}
      finally{
        if(intent===recordingIntent)recordingIntent=null;
        guard.abort();opening=null;progress.replaceWith(label);button.removeAttribute("aria-disabled");
      }
    };
    return frame;
  }
  return {render,reset};
}
