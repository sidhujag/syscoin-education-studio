import {node} from "./ui.js";

// The dialog owns access checks and calls the returned cleanup on close or revocation.
// Only the current page is painted. Never mount a PDF viewer, annotation or form layer.
export function previewPDF({blob,container,status,valid}){
  const reader=node("div","pdf-reader"),bar=node("div","pdf-tools"),view=node("div","pdf-page");
  const pages=node("div"),size=node("div"),count=node("span");
  let loading,pdf,render,annotationMode,closed=false,revision=0,number=1,zoom=1,width=0;
  function control(group,text,label,action){
    const button=node("button","",text);
    button.type="button";button.title=button.ariaLabel=label;
    button.onclick=()=>{if(current()&&button.ariaDisabled!=="true"){action();draw();}};
    group.append(button);
    return button;
  }
  const prev=control(pages,"‹","Previous page",()=>number--);
  count.setAttribute("role","status");pages.append(count);
  const next=control(pages,"›","Next page",()=>number++);
  const less=control(size,"−","Zoom out",()=>zoom-=.25);
  const fit=control(size,"Fit","Fit to width",()=>zoom=1);
  const more=control(size,"+","Zoom in",()=>zoom+=.25);
  bar.append(pages,size);
  view.tabIndex=0;view.setAttribute("role","region");view.ariaLabel="PDF page";
  reader.append(bar,view);
  const keys=new Map([["PageUp",prev],["PageDown",next],["-",less],["+",more],["0",fit]]);
  reader.onkeydown=e=>{
    if(e.defaultPrevented||e.altKey||e.ctrlKey||e.metaKey)return;
    const button=keys.get(e.key);
    if(button){e.preventDefault();button.click();}
  };
  const resize=new ResizeObserver(()=>{if(width!==view.clientWidth)draw();});
  function close(){
    if(closed)return;
    closed=true;resize.disconnect();render?.cancel();reader.remove();
    loading?.destroy().catch(()=>{});
  }
  function current(id=revision){
    if(!closed&&!valid())close();
    return !closed&&revision===id;
  }
  function failed(error){
    if(!current())return;
    close();
    status.textContent=error?.name==="PasswordException"?
      "This PDF needs a password. Open the original in a PDF reader.":
      "Preview unavailable. Open the original in a PDF reader.";
  }
  async function draw(){
    if(!current()||!pdf||!view.clientWidth)return;
    const id=++revision;
    render?.cancel();render=null;
    width=view.clientWidth;
    prev.ariaDisabled=String(number===1);next.ariaDisabled=String(number===pdf.numPages);
    less.ariaDisabled=String(zoom===.5);more.ariaDisabled=String(zoom===3);
    fit.textContent=zoom===1?"Fit":zoom*100+"%";
    count.textContent=number+" / "+pdf.numPages;
    if(view.firstChild?.dataset.page!==String(number)){
      view.replaceChildren();view.scrollTop=view.scrollLeft=0;
    }
    view.ariaBusy="true";
    let page;
    try{
      page=await pdf.getPage(number);
      if(!current(id))return;
      const base=page.getViewport({scale:1}),w=Math.round(width*zoom),h=w*base.height/base.width;
      if(!(h>=1&&h<=32768))throw Error();
      // Bound both edges and the total pixel count even at high zoom and device scale.
      const density=Math.min(devicePixelRatio||1,2,4096/Math.max(w,h),Math.sqrt(8e6/(w*h)));
      const viewport=page.getViewport({scale:w*density/base.width});
      const canvas=node("canvas");
      canvas.width=Math.max(1,Math.floor(viewport.width));canvas.height=Math.max(1,Math.floor(viewport.height));
      canvas.style.width=w+"px";canvas.dataset.page=String(number);
      canvas.setAttribute("role","img");canvas.ariaLabel="Page "+number+" of "+pdf.numPages;
      render=page.render({canvas,viewport,annotationMode});
      await render.promise;
      if(!current(id))return;
      render=null;
      // PDF.js can finish rendering with a null image after a decoder error.
      // Check resolved dependencies before painting, including shared images.
      for(const objects of [page.objs,page.commonObjs]){
        for(const [,value] of objects)if(value===null)throw Error("Incomplete page.");
      }
      view.replaceChildren(canvas);view.ariaBusy="false";
      status.textContent="";
    }catch(error){if(current(id))failed(error);}
    finally{page?.cleanup();}
  }
  async function start(){
    if(!current())return;
    if(!(blob instanceof Blob))throw Error();
    status.textContent="Loading PDF…";
    const lib=await import("./pdf.mjs");
    if(!current())return;
    lib.GlobalWorkerOptions.workerSrc=new URL("./pdf.worker.mjs",import.meta.url).href;
    annotationMode=lib.AnnotationMode.DISABLE;
    const data=new Uint8Array(await blob.arrayBuffer());
    if(!current())return;
    // PDF.js locates its JavaScript image decoders through wasmUrl too.
    loading=lib.getDocument({data,useWasm:false,useWorkerFetch:false,wasmUrl:new URL("./",import.meta.url).href,
      enableXfa:false,stopAtErrors:true,canvasMaxAreaInBytes:32e6});
    pdf=await loading.promise;
    if(!current())return;
    if(!Number.isSafeInteger(pdf.numPages)||pdf.numPages<1)throw Error();
    container.append(reader);
    resize.observe(view);draw();
  }
  start().catch(failed);
  return close;
}
