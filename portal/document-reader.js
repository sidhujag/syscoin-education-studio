// Only local drafts and already verified downloads enter the reader.
import {previewPDF} from "./pdf-reader.js";
import {pathIcon} from "./ui.js";

export const byteLabel=size=>size<1024?size+" B":size<1048576?Math.ceil(size/1024)+" KiB":(size/1048576).toFixed(1)+" MiB";
const typeNames=new Map([
  ["text/plain","TXT"],["text/markdown","Markdown"],["text/csv","CSV"],
  ["application/json","JSON"],["application/pdf","PDF"]
]);
export function documentSummary(bytes,mime,name){
  const extension=/\.([a-z0-9]{1,8})$/i.exec(name)?.[1].toUpperCase();
  const type=typeNames.get(mime)||extension||"File";
  return byteLabel(bytes)+" · "+type;
}

export function fileIcon(name){
  const detail=/\.zip$/i.test(name)?"M10 3v2h2v2h-2v2h2v2h-2v2h2v3h-2v-3":
    /\.(?:patch|diff)$/i.test(name)?"M7 11h5m-2.5-2.5v5M8 17h7":"M8 12h8m-8 4h6";
  const icon=pathIcon("M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6v6h6"+detail);
  icon.classList.add("file-icon");
  return icon;
}
export function downloadIcon(){
  const icon=pathIcon("M12 3v12m-5-5 5 5 5-5M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4");
  icon.classList.add("download-icon");
  return icon;
}

const limit=128*1024;
const pdfFile=(type,name)=>type==="application/pdf"||
  (!type||type==="application/octet-stream")&&/\.pdf$/i.test(name);
export function canPreviewDocument(mime,filename=""){
  const type=(mime||"").split(";")[0].trim().toLowerCase();
  return pdfFile(type,filename)||["text/plain","text/markdown","text/csv","application/json"].includes(type)||
    (!type||type==="application/octet-stream")&&/\.(txt|md|markdown|json|jsonl|csv|tsv|log|patch|diff)$/i.test(filename);
}

let current;
export function closeDocumentReader(source){
  if(!current||current.source!==source)return false;
  const owned=current.dialog.contains(document.activeElement);
  current.close();
  return owned;
}

export function openDocumentReader({source,filename,mime,blob,valid=()=>true,pasted,onSave}){
  const dialog=document.getElementById("document-reader");
  if(!dialog||dialog.open||!source?.isConnected||source.disabled||!valid()||
     !(blob instanceof Blob)||!canPreviewDocument(mime,filename))return null;
  const title=document.getElementById("document-title"),info=document.getElementById("document-info");
  const status=document.getElementById("document-status"),text=document.getElementById("document-text");
  const editor=document.getElementById("document-editor"),save=document.getElementById("document-save");
  const pdf=document.getElementById("document-pdf"),more=document.getElementById("document-more");
  let dispose;
  const editing=typeof pasted==="string"&&typeof onSave==="function";
  // A native pointer activation need not have focused the launcher.
  source.focus({preventScroll:true});
  if(!source.isConnected||!valid())return null;
  // Closing an underlying chat or retiring its exact attachment also ends the view.
  const life=new MutationObserver(()=>{
    // A private paste can stay open while its composer rechecks membership.
    // A retired draft, closed parent or hidden preview always clears the view.
    if(!source.isConnected||source.closest("dialog:not([open])")||
       source.closest("[hidden]")&&!(editing&&valid()))close();
  });
  function close(){
    if(current?.close!==close)return;
    life.disconnect();
    current=null;
    dispose?.();
    dialog.onclose=dialog.oncancel=dialog.onsubmit=editor.oninput=save.onclick=more.onclick=null;
    pdf.hidden=more.hidden=true;pdf.replaceChildren();
    title.title=title.textContent=info.title=info.textContent=status.textContent=text.textContent=editor.value="";
    if(dialog.open)dialog.close();
  }
  function active(){
    if(current?.close!==close||!dialog.open)return false;
    if(source.isConnected&&valid())return true;
    close();return false;
  }
  current?.close();
  current={source,dialog,close};
  life.observe(document.body,{subtree:true,childList:true,attributes:true,attributeFilter:["hidden","open"]});
  // A queued close event from the last visit must not clear a reopened dialog.
  // Retire the canvas and editor immediately, before the browser queues close.
  dialog.oncancel=dialog.onsubmit=event=>{
    event.preventDefault();
    if(editing&&editor.value!==initial&&!confirm("Discard unsaved changes to "+filename+"?"))return;
    close();
  };
  dialog.onclose=()=>{if(!dialog.open)close();};
  title.title=title.textContent=filename;
  const describe=bytes=>{
    info.textContent=editing?byteLabel(bytes)+" · "+mime:documentSummary(bytes,mime,filename);
    info.title=bytes.toLocaleString("en")+(bytes===1?" byte":" bytes")+" · "+mime;
  };
  describe(blob.size);
  status.textContent=editing?"":"Reading file…";
  text.textContent="";
  const isPDF=pdfFile((mime||"").split(";")[0].trim().toLowerCase(),filename);
  pdf.hidden=!isPDF;more.hidden=true;
  editor.hidden=save.hidden=!editing;
  editor.value=editing?pasted:"";
  // A textarea normalizes CRLF. An unchanged draft keeps the original string.
  const initial=editor.value;
  dialog.showModal();
  title.scrollLeft=title.parentElement.scrollLeft=0;
  text.parentElement.scrollTop=0;
  if(editing){
    editor.oninput=()=>{
      status.textContent="";
      describe(editor.value===initial?blob.size:new Blob([editor.value]).size);
    };
    save.onclick=()=>{
      if(!active())return;
      const result=onSave(editor.value===initial?pasted:editor.value);
      if(result===true){close();return;}
      if(!active())return;
      status.textContent=result||"Couldn’t save changes.";
      status.scrollIntoView({block:"nearest"});
    };
    editor.setSelectionRange(0,0);
    editor.focus({preventScroll:true});
    editor.scrollTop=editor.scrollLeft=0;
    return close;
  }
  if(isPDF){
    dispose=previewPDF({blob,container:pdf,status,valid:active});
    return close;
  }
  // Decode contiguous pages, retaining a split UTF-8 character for the next read.
  const decoder=new TextDecoder("utf-8",{fatal:true});
  let offset=0;
  async function next(){
    if(!active()||more.ariaDisabled==="true")return;
    more.ariaDisabled="true";
    const end=Math.min(blob.size,offset+limit),partial=end<blob.size;
    let hasMore=false;
    try{
      const bytes=await blob.slice(offset,end).arrayBuffer();
      if(!active())return;
      const value=decoder.decode(bytes,{stream:partial});
      if(/[\x00-\x08\x0b\x0e-\x1f\x7f]/.test(value))throw Error();
      // Keep a single text run across page boundaries. Reflowing adjacent
      // pieces of one long line can stall WebKit on the next page.
      if(text.firstChild)text.firstChild.appendData(value);
      else text.append(document.createTextNode(value));
      offset=end;
      status.textContent=partial?"Showing the first "+(end/1024).toLocaleString("en")+" KiB.":text.textContent?"":"This file is empty.";
      hasMore=partial;
    }catch{
      if(active()){
        status.textContent=offset?"The rest of this file isn’t valid UTF-8 text.":"Can’t read this file as UTF-8 text.";
      }
    }finally{
      if(active()){
        more.removeAttribute("aria-disabled");
        // Hiding the focused button can send keyboard focus to the page.
        if(!hasMore&&document.activeElement===more)text.parentElement.focus({preventScroll:true});
        if(active())more.hidden=!hasMore;
      }
    }
  }
  more.onclick=next;
  more.removeAttribute("aria-disabled");
  next();
  return close;
}
