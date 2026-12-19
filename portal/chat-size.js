import {$,node} from "./ui.js";

// Keep both reading positions, including "at latest", across viewport and
// pane reflows. Don't carry a saved position into a different conversation.
function follow(box){
  const id=row=>row.dataset.message||row.dataset.threadRoot;
  let width,height,top,end,anchor,offset;
  function save(){
    width=box.clientWidth;height=box.clientHeight;top=box.scrollTop;
    end=box.scrollHeight-height-top<40&&!!box.querySelector("[data-message],[data-thread-root]");
    anchor=null;
    if(end)return;
    const edge=box.getBoundingClientRect().top;
    for(const row of box.children){
      if(!id(row))continue;
      const rect=row.getBoundingClientRect();
      if(rect.bottom>edge){
        anchor=id(row);offset=rect.top-edge;
        break;
      }
    }
  }
  box.addEventListener("scroll",()=>{
    if(width===box.clientWidth&&height===box.clientHeight&&height)save();
  },{passive:true});
  new ResizeObserver(()=>{
    if(!box.clientHeight)return;
    // Don't undo a scroll that arrived in the same frame as a keyboard resize.
    if(box.scrollTop===top||(end?box.scrollTop>top:width!==box.clientWidth)){
      const row=anchor&&Array.from(box.children).find(n=>id(n)===anchor);
      if(end)box.scrollTop=box.scrollHeight;
      else if(row){
        const r=row.getBoundingClientRect();
        // A wider column can make the current reply much shorter. Keep
        // its last line visible if the old offset would hide it completely.
        box.scrollTop+=r.top-box.getBoundingClientRect().top-Math.max(offset,22-r.height);
      }
    }
    save();
  }).observe(box);
}

export function sizeChat({resize}){
  const modal=$("detail"),side=$("chat-side"),body=$("chat-body");
  const expand=$("expand-chat"),desktop=matchMedia("(min-width:860px)");
  const corner=node("button","chat-size"),bar=node("div","side-size");
  corner.type="button";
  corner.ariaLabel="Resize chat";
  corner.title="Drag or use arrow keys to resize chat. Enter or double-click to reset.";
  bar.tabIndex=0;
  bar.setAttribute("role","separator");
  bar.setAttribute("aria-orientation","vertical");
  bar.setAttribute("aria-controls","chat-side");
  bar.ariaLabel="Side panel width";
  bar.title="Drag or use left and right arrows. Enter or double-click to reset.";
  side.append(bar);
  modal.append(corner);
  const minSide=286;
  // The docked library shares the dialog grid with the rail and chat header.
  const maxSide=()=>Math.max(minSide,(body.clientWidth||modal.clientWidth-$("chat-rail").offsetWidth)-360);
  const clamp=(n,lo,hi)=>Math.min(hi,Math.max(lo,n));
  const autoFull=()=>desktop.matches&&modal.dataset.side==="knowledge"&&!modal.classList.contains("sized");
  function syncSize(){
    const full=autoFull()||modal.classList.contains("maximized");
    if(expand.getAttribute("aria-pressed")===String(full))return;
    expand.setAttribute("aria-pressed",String(full));
    expand.title=expand.ariaLabel=full?"Restore chat":"Maximize chat";
  }
  function setSize(w,h){
    modal.style.setProperty("--chat-width",w+"px");
    modal.style.setProperty("--chat-height",h+"px");
    modal.classList.add("sized");
    syncSize();
  }
  function restoreDock(){
    // The first dock spans the window without discarding an earlier manual size.
    if(autoFull())setSize(Math.min(innerWidth*.92,1460),Math.min(innerHeight*.9,920));
  }
  function change(grip,{w,h},dx,dy){
    if(grip===bar){
      const width=clamp(w-dx,minSide,maxSide())+"px";
      if(modal.dataset.side==="knowledge")modal.style.setProperty("--knowledge-width",width);
      else{side.style.setProperty("--side-width",width);side.classList.add("sized");}
    }else{
      // The dialog stays centred, so each edge moves by half the size change.
      const rail=$("chat-rail").offsetWidth;
      const dock=modal.dataset.side==="knowledge";
      const width=clamp(w+2*dx,rail+(side.hidden?500:648),dock?innerWidth:innerWidth*.97);
      const height=clamp(h+2*dy,Math.min(510,innerHeight*.8),dock?innerHeight:innerHeight*.96);
      if(width!==w||height!==h)setSize(width,height);
    }
  }
  for(const grip of [bar,corner]){
    const target=grip===bar?side:modal;
    const size=()=>({w:target.offsetWidth,h:target.offsetHeight});
    const reset=()=>{
      if(grip===bar&&modal.dataset.side==="knowledge")modal.style.removeProperty("--knowledge-width");
      else target.classList.remove("sized");
      syncSize();
    };
    grip.ondblclick=reset;
    grip.onkeydown=e=>{
      if(e.key==="Enter"||e.key==="Home"||e.key===" ")reset();
      else{
        const dx=e.key==="ArrowLeft"?-1:e.key==="ArrowRight"?1:0;
        const dy=grip===bar?0:e.key==="ArrowUp"?-1:e.key==="ArrowDown"?1:0;
        if(!dx&&!dy)return;
        change(grip,size(),dx*16,dy*16);
      }
      e.preventDefault();
    };
    grip.onpointerdown=e=>{
      if(e.button||!e.isPrimary)return;
      const initial=size();
      grip.setPointerCapture(e.pointerId);
      grip.onpointermove=m=>{
        if(grip.hasPointerCapture(m.pointerId))change(grip,initial,m.clientX-e.clientX,m.clientY-e.clientY);
      };
      grip.onlostpointercapture=()=>{grip.onpointermove=null;};
    };
  }
  for(const log of [$("messages"),modal.querySelector(".discussion-list")])follow(log);
  let width;
  const observer=new ResizeObserver(()=>{
    if(side.offsetWidth){
      bar.ariaValueMin=String(minSide);
      bar.ariaValueMax=String(maxSide());
      bar.ariaValueNow=String(side.offsetWidth);
      bar.ariaValueText=side.offsetWidth+" pixels";
    }
    const next=$("chat-main").clientWidth;
    if(next&&next!==width){width=next;resize();}
  });
  for(const part of [modal,side,body,$("chat-main")])observer.observe(part);

  // On some phones a software keyboard changes only the visual viewport.
  const view=window.visualViewport;
  function keyboard(){
    const reduced=view.scale===1&&view.height<innerHeight-1;
    modal.classList.toggle("keyboard",reduced);
    if(reduced){
      modal.style.setProperty("--visible-height",view.height+"px");
      modal.style.setProperty("--visible-top",view.offsetTop+"px");
    }
  }
  view?.addEventListener("resize",keyboard);
  view?.addEventListener("scroll",keyboard);
  if(view)keyboard();
  desktop.addEventListener("change",syncSize);
  return {syncSize,restoreDock};
}
