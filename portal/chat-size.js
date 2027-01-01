import {$,node,elementPlacement,focusChatReader,watchReaderScroll,readablePosts,readerAtEnd,readerPositions} from "./ui.js";

// Keep both reading positions, including "at latest", across viewport and
// pane reflows. Don't carry a saved position into a different conversation.
function follow(box,{mediaOnly=false,navigation=false,fitQuotes}={}){
  const id=row=>row.dataset.message||row.dataset.threadRoot;
  const atEnd=()=>readerAtEnd(box);
  let width,height,top,lastLimit,end,pendingClamp,anchor,offset,origin,keepFocus,article,articleHeight,tabbed;
  const anchoredRow=()=>anchor&&Array.from(box.children).find(n=>id(n)===anchor);
  const mediaControl=target=>target?.matches(".chat-file :is(video,audio,.delete-file,.photo-preview)");
  function focusedControl(){
    const target=document.activeElement;
    return target!==box&&box.contains(target)&&(!mediaOnly||mediaControl(target))?target:null;
  }
  // Wheel and touch can move the log before its scroll event, even when
  // the draft or the log itself has focus.
  const motion=watchReaderScroll({events:box,focused:()=>focusedControl()||(navigation||mediaOnly?null:box),
    position:()=>box.scrollTop,limit:()=>Math.max(0,box.scrollHeight-box.clientHeight),
    // A passive input can expose actual travel before its scroll event.
    // Keep that position if the next layout clamps it out of reach.
    sampled:(scroll,owner)=>{if(!scroll&&owner&&!mediaOnly&&!navigation&&!changed())save(false,true);}});
  const paneResized=()=>width!==box.clientWidth||height!==box.clientHeight;
  const changed=()=>pendingClamp||paneResized()||articleHeight!==article?.offsetHeight;
  // Follow the bottom controls on tall recordings. When only one row
  // fits, keep the adjacent Remove target and playback row together.
  function controlOffset(target,{rect,clip}){
    const height=clip.bottom-clip.top;
    const next=target.nextElementSibling?.getBoundingClientRect();
    if(rect.height>height){
      if(target.matches(".photo-preview"))return Math.round((rect.top+rect.bottom-clip.top-clip.bottom)/2);
      const bottom=Math.ceil(rect.bottom-clip.bottom);
      if(!target.matches("video")||!next||next.height>height)return bottom;
      const row=rect.top+(rect.height-next.height)/2;
      return Math.min(bottom,Math.floor(row-clip.top));
    }
    const warning=target.matches(".delete-file")&&next&&next.bottom-rect.top<height;
    const bottom=warning?Math.max(rect.bottom,next.bottom):rect.bottom;
    if(bottom>clip.bottom)return Math.ceil(bottom-clip.bottom);
    if(rect.top<clip.top)return Math.floor(rect.top-clip.top);
    return 0;
  }
  function inView(target){
    const placement=elementPlacement(target);
    return placement&&(placement.full||target.matches("video,.photo-preview")&&controlOffset(target,placement)===0);
  }
  function save(restoring=false,sampling=false){
    pendingClamp=false;
    // A taller pane can expose a control the reader already scrolled past.
    // Layout alone does not make it the reading position again.
    if(!restoring||!anchor||keepFocus)keepFocus=inView(focusedControl());
    articleHeight=article?.offsetHeight;
    width=box.clientWidth;height=box.clientHeight;top=box.scrollTop;
    if(mediaOnly||navigation)return;
    lastLimit=box.scrollHeight-height;
    // Avoid resetting an input while its movement is being sampled.
    // After that, only a focused child retains scroll ownership.
    if(!sampling&&!focusedControl())motion.reset();
    // A taller pane can force a reader to the end. Keep the requested
    // row and offset until they fit again or the reader moves.
    if(restoring&&anchor&&!end&&!keepFocus&&atEnd()){
      // The requested offset can differ from the clamped location.
      const row=anchoredRow();
      origin=row&&row.getBoundingClientRect().top-box.getBoundingClientRect().top+top;
      return;
    }
    end=atEnd()&&!!box.querySelector("[data-message],[data-thread-root]");
    const previous=anchor;
    anchor=null;
    // The pane may shrink before a direct scroll reaches the next poll.
    // Keep a reference row even at the end to distinguish it from reflow.
    const bounds=box.getBoundingClientRect();
    for(const {id,rect} of readablePosts(box,bounds)){
      anchor=id;
      // Keep the original position through fractional line heights. Rounding
      // scrollTop on every resize otherwise moves the reader a little each time.
      const next=rect.top-bounds.top;
      origin=next+top;
      if(previous!==anchor||Math.abs(next-offset)>.5)offset=next;
      break;
    }
  }
  if(!mediaOnly&&!navigation)readerPositions.set(box,{save,sync,transfer(target){
    motion.park(target,()=>target.focus({preventScroll:true}));
  },held(){
    // A poll can run before the resize observer or the scroll event.
    // Keep only an unchanged position or a new clamp, never a scroll down.
    if(!anchor||end||keepFocus||box.scrollTop!==top&&(!paneResized()||box.scrollTop>top))return;
    if(anchoredRow())return {anchor,offset};
  }});
  box.addEventListener("scroll",()=>{
    // A temporary resize can clamp the log and return to the old size
    // before the observer runs. Keep the original row and offsets until
    // layout settles. A scroll away from that clamp still owns the log.
    if(!box.clientHeight)return;
    if(!changed())return save(box.scrollTop===top);
    if(!atEnd())return;
    const focus=focusedControl();
    if(end?!mediaControl(focus):anchor&&!keepFocus&&!focus&&box.scrollTop<top){
      pendingClamp=true;
      top=box.scrollTop;
    }
  },{passive:true});
  let photoOrigin;
  function revealPhoto(target,placement=elementPlacement(target)){
    if(placement&&!placement.full)box.scrollTop+=controlOffset(target,placement);
  }
  // Capture a direct tap on the photo edge before a cached original
  // can open the viewer and take focus.
  box.addEventListener("click",event=>{
    const active=event.target.closest(".photo-preview");
    if(!active)return;
    const placement=elementPlacement(active);
    if(!placement?.visible)return;
    if(!event.detail&&!placement.full){
      // Native focus can align a tall photo to either pane edge. Center
      // that fresh choice, but leave a scrolled reader where it is.
      const {rect,clip}=placement;
      const aligned=Math.abs(rect.top-clip.top)<=.5||Math.abs(rect.bottom-clip.bottom)<=.5;
      if(motion.focused()||!aligned)return;
    }
    motion.reset();
    revealPhoto(active,placement);
    save();
  },true);
  // Tab can reach a button in the new layout before the resize observer
  // runs. Its visible position supersedes the previous reading anchor.
  box.addEventListener("focusin",({target,relatedTarget})=>{
    if(target.closest(":popover-open"))return;
    if(mediaOnly&&!mediaControl(target))return;
    // The inactive reader can reflow while its image is open. Follow only
    // the launcher the browser actually returned to when the viewer closed.
    if(target===photoOrigin&&relatedTarget?.closest("#photo-view"))revealPhoto(target);
    photoOrigin=null;
    // A parked replacement keeps the reading position until a new focus.
    keepFocus=target!==box&&!motion.focused()&&inView(target);
    // Text zoom can reflow messages after the pane has settled.
    article=navigation?target:target.closest("article");
    articleHeight=article?.offsetHeight;
    if(article)resize.observe(article);
    // When focus returns to the reader, adopt its current position
    // before a pending resize can restore the old one.
    if(keepFocus||target===box)save();
  });
  // Native End can lose to an earlier wheel animation during a resize.
  // Handle it once on the focused log. A later gesture can precede keyup.
  if(!mediaOnly&&!navigation)box.addEventListener("keydown",e=>{
    if(e.key!=="End"||e.target!==box||document.activeElement!==box||!e.isTrusted||!e.cancelable||
       e.defaultPrevented||e.isComposing||e.keyCode===229||e.shiftKey||e.altKey||e.ctrlKey||e.metaKey)return;
    e.preventDefault();
    if(!atEnd())box.scrollTop=box.scrollHeight;
    save();
  });
  // WebKit may reveal the new target between focusin and Tab release,
  // with its scroll event still pending when a resize starts.
  box.addEventListener("keyup",e=>{
    if(e.key==="Tab"&&e.target===focusedControl()){tabbed=e.target;save();}
  });
  box.addEventListener("focusout",({target})=>{
    // Losing keyboard focus can shrink the pane before focusout runs.
    // Preserve the launcher's last visible position only if the reader
    // hasn't moved since that measurement.
    photoOrigin=target.matches(".photo-preview")&&
      (inView(target)||keepFocus&&box.scrollTop===top&&paneResized())?target:null;
    if(article)resize.unobserve(article);
    article=articleHeight=tabbed=undefined;
  });
  // A redraw can need the new reading position before observer delivery.
  function sync(marked=false){
    if(!box.clientHeight||!marked&&!changed())return;
    // The top-layer menu places its own command. Moving the log now can
    // hide its trigger, closing the menu while the reader is using it.
    const active=focusedControl(),file=mediaControl(active);
    if(active?.closest(":popover-open"))return save();
    // Widening can expose a pending status the reader already passed.
    // Only restore through that status if still pinned at the new limit.
    // A scroll away or native anchoring can land before this observer.
    const limit=box.scrollHeight-box.clientHeight,clamped=top>limit;
    const reading=anchor&&!end&&!keepFocus&&paneResized()&&clamped;
    if(reading&&!atEnd())return save();
    if(!reading&&active?.matches("[role=status]")&&inView(active))return save();
    const row=anchoredRow();
    const rect=(row||(mediaOnly?article:null))?.getBoundingClientRect(),edge=box.getBoundingClientRect().top;
    // Travel can continue across a redraw without another input event.
    // If the post stayed at the same point in the log, a changed scroll
    // position away from the clamp belongs to the reader even after reflow.
    // The half-pixel tolerance is for layout rounding. A confirmed wheel or
    // key movement can be smaller and still cross the last-pixel boundary.
    const measured=row&&Math.abs(box.scrollTop-top)>.5&&Math.abs(rect.top-edge+box.scrollTop-origin)<=.5;
    const away=!atEnd(),travel=away&&box.scrollTop!==top&&
      (active?measured&&width===box.clientWidth:measured||motion.snapshot()===box);
    // Travel can reach or stay within the last pixel before the pane shrinks.
    if(away&&!active&&(end||travel&&box.scrollTop>top)&&Math.abs(lastLimit-box.scrollTop)<1){
      box.scrollTop=box.scrollHeight;
      return save();
    }
    if(travel)return save();
    // Native anchoring can move the log while keeping the same message
    // in view. Respect a gesture or a direct scroll to another message
    // even if its scroll event hasn't arrived yet.
    const moved=box.scrollTop!==top&&!clamped&&
      (motion.snapshot()||!rect||rect.bottom<=edge||rect.top>=edge+box.clientHeight);
    // A refresh can close a menu and then grow its message. Keep the
    // returned trigger in view through that reflow. On an actual pane
    // resize, a reader following the tail still follows it after Escape.
    const action=active&&(active===tabbed||active.matches("button,a[href]")&&
      (!active.popoverTargetElement||!paneResized()));
    if((file||action)&&keepFocus&&!motion.snapshot()){
      // Reveal only in this pane, leaving outer panels alone.
      const placement=elementPlacement(active);
      if(!moved&&placement&&placement.clip.bottom>placement.clip.top){
        const delta=controlOffset(active,placement);
        if(delta)box.scrollTop+=delta;
      }
      return save();
    }
    if(mediaOnly||navigation)return save();
    if(end){
      // An incoming post can hide the intermediate scroll event. If the
      // saved position no longer fits the new width the browser clamped it.
      if(box.scrollTop!==limit&&(box.scrollTop>=top||(width!==box.clientWidth&&clamped)))
        box.scrollTop=box.scrollHeight;
    }else if(rect&&!moved){
      // A wider column can make the current reply much shorter. Keep
      // its last line visible if the old offset would hide it completely.
      const target=offset+rect.height<=0?22-rect.height:offset;
      // A write at the clamp can interrupt ongoing native scrolling.
      const delta=rect.top-edge-target;
      if(delta&&(delta<0||away))box.scrollTop+=delta;
    }
    // While reading history, its first row can stay put while a focused
    // control moves past an edge. Preserve deliberate following of the
    // newest message and never scroll an outer reader.
    const control=!file&&!end&&anchor&&keepFocus&&!moved&&active;
    if(control){
      const rect=control.getBoundingClientRect(),bounds=box.getBoundingClientRect();
      const first=bounds.top+box.clientTop,last=Math.min(bounds.bottom,first+box.clientHeight);
      if(rect.height<=last-first){
        // Round outwards so fractional line heights leave the full hit area.
        if(rect.top<first)box.scrollTop+=Math.floor(rect.top-first);
        else if(rect.bottom>last)box.scrollTop+=Math.ceil(rect.bottom-last);
      }
    }
    save(row&&!moved&&!control);
  }
  const resize=new ResizeObserver(entries=>sync(fitQuotes?.(entries,resize)));
  resize.observe(box);
  return resize;
}

function compactTools(modal){
  const more=$("chat-tools"),tools=$("chat-actions");
  const open=()=>more.getAttribute("aria-expanded")==="true";
  const header=more.closest(".chat-head");
  const fixed=()=>[...header.querySelectorAll(":scope > button,.chat-options > button")];
  let last,lift=0;
  const currentTool=()=>tools.contains(document.activeElement)&&document.activeElement.parentElement===tools&&
    document.activeElement.matches("button")?document.activeElement:null;
  const limit=()=>Math.max(0,tools.scrollWidth-tools.clientWidth);
  const motion=watchReaderScroll({events:tools,focused:currentTool,horizontal:true,limit,
    position:()=>tools.scrollLeft+(getComputedStyle(tools).direction==="rtl"?limit():0)});
  function revealTool(target){
    if(!open()||!target||target!==currentTool()||!limit())return;
    const r=target.getBoundingClientRect(),box=tools.getBoundingClientRect();
    const left=box.left+tools.clientLeft,right=left+tools.clientWidth;
    const delta=r.left<left?Math.floor(r.left-left):r.right>right?Math.ceil(r.right-right):0;
    if(delta)tools.scrollBy({left:delta,behavior:"instant"});
  }
  function setLift(next){
    if(next===lift)return;
    lift=next;
    if(lift)tools.style.setProperty("--tools-lift",lift+"px");
    else tools.style.removeProperty("--tools-lift");
  }
  // A locally enlarged tool row can be taller than the space below the
  // header, even though it fits inside the dialog. Shift only this popup
  // just far enough to fit, without scrolling the conversation underneath.
  function fitTools(){
    if(!open()||!more.clientWidth||!tools.clientHeight)return;
    const scroll=tools.scrollLeft;
    const measure=()=>{
      const r=tools.getBoundingClientRect(),box=modal.getBoundingClientRect();
      const top=Math.max(0,box.top+modal.clientTop),
        bottom=Math.min(innerHeight,box.top+modal.clientTop+modal.clientHeight);
      const needed=Math.max(0,Math.ceil(r.bottom+lift-bottom)),
        room=Math.max(0,Math.floor(r.top+lift-top));
      const next=Math.min(needed,room),edge=r.top+lift-next;
      return {next,overlap:fixed().some(el=>el.clientWidth&&el.getBoundingClientRect().bottom>edge)};
    };
    // A lifted popup shares the header's vertical space. Align its fixed
    // controls at the top once, and compact the row only if that still
    // cannot fit. Recheck a compact row's preferred stacked size after
    // reflow, but do not toggle an already fitted top-aligned header.
    if(header.dataset.toolsFit==="row")header.dataset.toolsFit="top";
    let fit=measure();
    if(fit.next||fit.overlap){
      if(header.dataset.toolsFit!=="top"){
        header.dataset.toolsFit="top";
        fit=measure();
      }
      if(fit.overlap){
        header.dataset.toolsFit="row";
        fit=measure();
      }
    }else if(header.hasAttribute("data-tools-fit")){
      header.removeAttribute("data-tools-fit");
      fit=measure();
    }
    setLift(fit.next);
    if(tools.scrollLeft!==scroll)tools.scrollLeft=scroll;
  }
  const close=restore=>{
    if(!open())return;
    if(restore)more.focus({preventScroll:true});
    more.setAttribute("aria-expanded","false");
    setLift(0);header.removeAttribute("data-tools-fit");
  };
  more.onclick=()=>{
    if(open())close(true);
    else{
      more.focus({preventScroll:true});
      more.setAttribute("aria-expanded","true");
      fitTools();
    }
  };
  // Return from secondary dialogs to the visible launcher. The original
  // controls still handle the actions, including their permission checks.
  modal.addEventListener("click",event=>{
    if(tools.contains(event.target))last=event.target.closest("button");
    if(!more.contains(event.target))close(tools.contains(event.target));
  },true);
  modal.addEventListener("focusin",event=>{
    if(tools.contains(event.target)){
      last=event.target;
      // Native Tab can leave a partially clipped tool focused. Reveal only
      // this new keyboard target inside the popup, not the outer chat.
      if(last.matches("button:focus-visible"))revealTool(last);
    }
    // WebKit focuses the dialog between a tap and its eventual click.
    else if(event.target!==more&&event.target!==modal)close(false);
  });
  modal.addEventListener("keydown",event=>{
    if(open()&&event.key==="Escape"){
      event.preventDefault();event.stopPropagation();close(true);
    }
  },true);
  // A viewport change can retire either the launcher or an inline tool.
  // Transfer only that control's focus, never a newer focus or dialog.
  function transfer(from){
    if(!modal.open||!document.hasFocus()||from.getClientRects().length)return;
    const actual=document.activeElement;
    if(actual!==from&&actual!==document.body)return;
    const to=from===more?[last,...tools.children,$("close")].find(el=>el?.clientWidth&&!el.disabled):more;
    if(to?.clientWidth)to.focus({preventScroll:true});
  }
  for(const el of [more,...tools.children])el.addEventListener("blur",event=>{
    if(!event.relatedTarget&&!el.getClientRects().length)queueMicrotask(()=>transfer(el));
  });
  modal.addEventListener("close",()=>{last=null;motion.reset();close(false);});
  // Fitting the popup can resize the row being observed. Apply the new
  // geometry outside observer delivery, using the current reader and focus.
  let pendingFit=null;
  function refit(){
    pendingFit=null;
    if(!open())return;
    fitTools();
    // Reflow can clip the same focused tool without another focus event.
    // Follow it locally unless the reader has deliberately moved away.
    const target=currentTool();
    if(target&&!motion.focused())revealTool(target);
  }
  const size=new ResizeObserver(()=>{
    if(!more.clientWidth)close(false);
    const active=document.activeElement;
    if(active===more||tools.contains(active))transfer(active);
    if(open()&&pendingFit===null)pendingFit=requestAnimationFrame(refit);
  });
  for(const el of [more,more.closest(".chat-head"),tools,modal])size.observe(el);
}

export function sizeChat({resize,fitQuotes}){
  const modal=$("detail"),side=$("chat-side"),body=$("chat-body"),main=$("chat-main");
  compactTools(modal);
  // Status changes can push the focused composer past the dialog edge.
  // Follow the keyboard through reflow until the reader scrolls away.
  const focused=()=>modal.contains(document.activeElement)?document.activeElement:null;
  const motion=watchReaderScroll({events:modal,focused,position:()=>modal.scrollTop,
    limit:()=>Math.max(0,modal.scrollHeight-modal.clientHeight)});
  function revealFocus(){
    const target=focused();
    if(!target?.matches(":focus-visible")||modal.scrollHeight<=modal.clientHeight||motion.focused())return;
    // Shared and Work own their reading position, including focus restored
    // without scrolling after an update. Only follow the active chat.
    if(!main.contains(target)&&target!==$("close"))return;
    if(getComputedStyle(modal).overflowY!=="auto"||(!side.hidden&&!main.querySelector(":scope > .row:not([hidden])")))return;
    const top=modal.getBoundingClientRect().top+modal.clientTop,box=target.getBoundingClientRect();
    if(box.top<top||box.bottom>top+modal.clientHeight)
      target.scrollIntoView({block:box.height>modal.clientHeight?"start":"center",inline:"nearest",behavior:"instant"});
  }
  modal.addEventListener("focusin",revealFocus);
  modal.addEventListener("input",e=>{
    if(e.target===focused()){motion.reset();revealFocus();}
  });
  // Use the same Close thread button in both layouts, directly before
  // the thread reader in the tab order. Leave notices with the reader.
  const context=$("thread-context"),header=context.closest(".chat-head");
  const exit=$("side-close"),sideHeader=exit.parentElement;
  function placeExit(){
    // A hidden title cannot tell us if the exit fits. Keep it in
    // place while Chats covers the thread, then measure on return.
    if(modal.classList.contains("rail-only"))return;
    const next=modal.dataset.side==="discussion"&&context.getClientRects().length?header:sideHeader;
    if(exit.parentElement===next)return;
    if(next.moveBefore)next.moveBefore(exit,null);
    else{
      const focused=document.activeElement===exit;
      next.append(exit);
      if(focused)exit.focus({preventScroll:true});
    }
  }
  // Move before layout observers run. Moving a button between observed
  // headers inside a resize callback can invalidate that same delivery.
  new MutationObserver(placeExit).observe(modal,{attributeFilter:["open","class","data-side","style"]});
  window.addEventListener("resize",placeExit);
  // WebKit can deliver focus before resize. Put the exit in its
  // current header before the browser scrolls to the focused control.
  $("side-discussion").addEventListener("focusin",placeExit,true);
  // Work and Shared replace the main conversation on compact layouts.
  // Retire only the focus actually hidden by that change, not a newer
  // control or an ordinary pointer dismissal.
  const chat=$("chat");
  function handoffHiddenChatFocus(target){
    if(!modal.open||!["work","shared"].includes(modal.dataset.side)||!chat.contains(target)||
       chat.clientWidth||!side.clientWidth||!side.clientHeight)return;
    if(document.activeElement!==target&&document.activeElement!==document.body)return;
    side.tabIndex=-1;
    side.focus({preventScroll:true});
  }
  window.addEventListener("resize",()=>handoffHiddenChatFocus(document.activeElement));
  chat.addEventListener("focusout",e=>{
    if(e.relatedTarget||chat.clientWidth)return;
    queueMicrotask(()=>handoffHiddenChatFocus(e.target));
  });
  main.addEventListener("focusout",e=>{
    if(e.relatedTarget||modal.dataset.side!=="discussion")return;
    queueMicrotask(()=>{
      if(!main.clientWidth&&modal.dataset.side==="discussion"&&document.activeElement===document.body)focusChatReader();
    });
  });
  const expand=$("expand-chat"),desktop=matchMedia("(min-width:860px)"),compactHeader=matchMedia("(max-width:405px)");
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
    if(expand.dataset.maximized===String(full))return;
    // Maximize/Restore names are explicit commands, not a fixed-name toggle.
    expand.dataset.maximized=String(full);
    expand.dataset.tool=full?"Restore":"Maximize";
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
    // Arrow keys and drags move the visible edge in physical coordinates.
    if(getComputedStyle(grip).direction==="rtl")dx=-dx;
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
    // A native drag can take over a later resize and swallow the release.
    grip.ondragstart=e=>e.preventDefault();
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
  // A primary press may blur the keyboard-focused button before click.
  // Keep that same button in place until its action runs.
  $("messages").addEventListener("mousedown",e=>{
    if(!e.button&&e.target.closest("button:focus-visible"))e.preventDefault();
  });
  const readers=new Map();
  for(const log of [$("messages"),modal.querySelector(".discussion-list")])readers.set(log,follow(log,{fitQuotes}));
  follow($("side-shared"),{mediaOnly:true});
  follow($("rail-scroll"),{navigation:true});
  // Keep the previous cap through layout. The resolved grid row includes
  // the new header, while the nested composer can settle before the log grows.
  window.addEventListener("resize",()=>{
    if(modal.open&&desktop.matches)main.style.setProperty("--chat-body-height",getComputedStyle(body).height);
  });
  let width;
  const observer=new ResizeObserver(entries=>{
    for(const entry of entries)if(entry.target===body){
      const h=entry.contentRect.height;
      main.style.setProperty("--chat-body-height",h?h+"px":"");
    }
    if(side.offsetWidth){
      bar.ariaValueMin=String(minSide);
      bar.ariaValueMax=String(maxSide());
      bar.ariaValueNow=String(side.offsetWidth);
      bar.ariaValueText=side.offsetWidth+" pixels";
    }
    const next=main.clientWidth;
    if(next&&next!==width){width=next;resize();}
    revealFocus();
  });
  for(const part of [modal,side,body,main])observer.observe(part);
  // Toggling a row can shift an unchanged chat pane without resizing its
  // container. Measure after the synchronous update, before the next key.
  const rows=new MutationObserver(revealFocus);
  for(const row of main.children)rows.observe(row,{attributeFilter:["hidden"]});

  // On some phones a software keyboard changes only the visual viewport.
  const view=window.visualViewport;
  function keyboard(){
    const reduced=view.scale===1&&view.height<innerHeight-1;
    for(const dialog of [modal,$("knowledge")]){
      dialog.classList.toggle("keyboard",reduced);
      if(reduced){
        dialog.style.setProperty("--visible-height",view.height+"px");
        dialog.style.setProperty("--visible-top",view.offsetTop+"px");
      }else{
        dialog.style.removeProperty("--visible-height");
        dialog.style.removeProperty("--visible-top");
      }
    }
  }
  view?.addEventListener("resize",keyboard);
  // WebKit may deliver visual viewport resize and measure the picker
  // before window resize. Use the current header for those measurements.
  view?.addEventListener("resize",placeExit);
  view?.addEventListener("resize",revealFocus);
  view?.addEventListener("scroll",keyboard);
  if(view)keyboard();
  // Desktop grips and the compact rail header retire at different widths.
  // Keep the same dialog's keyboard path, not an invisible control or BODY.
  const retires=grip=>grip===expand?compactHeader.matches&&!expand.hidden&&!$("rail-toggle").hidden:!desktop.matches;
  function retiredGrip(grip){
    if(!retires(grip)||!modal.open||grip.getClientRects().length||grip===expand&&!document.hasFocus())return;
    const currentSide=modal.dataset.side==="knowledge"?$("knowledge-close"):$("side-close");
    const choices=grip===bar?[currentSide,expand,$("rail-toggle"),$("close")]:[expand,$("rail-toggle"),$("close")];
    const target=choices.find(el=>!el.disabled&&elementPlacement(el)?.visible);
    target?.focus({preventScroll:true});
  }
  desktop.addEventListener("change",()=>{
    syncSize();
    const active=document.activeElement;
    if(active===corner||active===bar)retiredGrip(active);
  });
  compactHeader.addEventListener("change",()=>{
    if(document.activeElement===expand)retiredGrip(expand);
  });
  // Some browsers blur a newly hidden control before the media event.
  // A first blur to a newer target is never ours to reclaim.
  for(const grip of [corner,bar,expand])grip.addEventListener("blur",event=>{
    if(retires(grip)&&!event.relatedTarget&&!grip.getClientRects().length)
      queueMicrotask(()=>{if(document.activeElement===document.body)retiredGrip(grip);});
  });
  return {syncSize,restoreDock,readers};
}
