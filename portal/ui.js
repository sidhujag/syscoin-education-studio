export const $ = id => document.getElementById(id);
export const text = (id,value) => { $(id).textContent=value; };
// Accept only a local chat address. Message paging uses an exclusive event cursor.
export function parseChatLink(hash){
  if(typeof hash!=="string"||!hash.startsWith("#chat=")||hash.length>248)return null;
  const params=new URLSearchParams(hash.slice(1)),thread=params.get("chat"),message=params.get("message");
  const file=params.get("file");
  if(file!==null&&(message===null||!/^[0-3]$/.test(file)||!hash.endsWith("&file="+file)))return null;
  if("#"+params!==hash||params.size!==(file!==null?3:message===null?1:2))return null;
  const pair=/^pair:([a-z0-9_-]{1,100}):([a-z0-9_-]{1,100})$/.exec(thread);
  const peer=pair&&pair[1]<pair[2]&&![pair[1],pair[2]].some(id=>id==="owner"||id==="studio");
  if(!peer&&!/^dm:[a-z0-9_-]{1,100}$/.test(thread)&&
     !(/^group:[1-9][0-9]{0,15}$/.test(thread)&&Number.isSafeInteger(Number(thread.slice(6)))))return null;
  if(message!==null&&(!/^[1-9][0-9]{0,15}$/.test(message)||!Number.isSafeInteger(Number(message)+1)))return null;
  return {thread,id:Number(message),...(file===null?{}:{slot:Number(file)})};
}
// Copy only the destination. Session, invite and current page parameters stay out of the address.
let copyInProgress;
export function clearChatCopy(){
  const prior=copyInProgress;
  copyInProgress=null;
  prior?.waiting?.abort();
  prior?.observer?.disconnect();
  prior?.feedback?.close?.();
  prior?.feedback?.remove();
}
function chatAddress(thread,id,slot){
  const params=new URLSearchParams({chat:thread});
  if(id)params.set("message",String(id));
  if(slot!==undefined)params.set("file",String(slot));
  if(!parseChatLink("#"+params))return "";
  const url=new URL("/",location.origin);
  url.hash=params;
  return url.href;
}
export function copyChatLink(thread,id,source){
  return copyChatText(source,chatAddress(thread,id),id?"Message link":"Chat link");
}
export function copyChatResponse(thread,id,body,files,source,kind){
  const links=[];
  for(const file of files){
    if(!Number.isInteger(file.slot))continue;
    const url=chatAddress(thread,id,file.slot);
    if(url)links.push("["+file.filename.replace(/[\\[\]*_\x60<>@]/g,"\\$&")+"]("+url+")");
  }
  return copyChatText(source,[body,links.join("\n")].filter(Boolean).join("\n\n"),kind,true);
}
async function copyChatText(source,value,label,multiline=false){
  if(!source?.isConnected||!value)return;
  const root=source.closest("dialog[open],#participant-home")||document.body;
  clearChatCopy();
  const waiting=new AbortController(),current=copyInProgress={waiting};
  const destination=destinations.get(source);
  const active=()=>copyInProgress===current&&source.isConnected&&!document.hidden&&
    !root.matches("dialog:not([open]),[hidden]")&&destination===destinations.get(source);
  function show(item){
    current.source=source;current.feedback=item;
    root.append(item);
    // A passive membership or message update can retire the source without
    // a navigation event. Watch only while the feedback is on screen.
    current.observer=new MutationObserver(()=>{if(current===copyInProgress&&!active())clearChatCopy();});
    current.observer.observe(root,{childList:true,subtree:true});
  }
  // A permission prompt can outlive the action. A newer interaction owns
  // focus, including typing into a draft that already had focus on touch.
  for(const type of ["pointerdown","keydown","input","paste","drop","change","focusin","visibilitychange"])
    document.addEventListener(type,clearChatCopy,{capture:true,passive:true,signal:waiting.signal});
  let copied=false;
  try{
    await navigator.clipboard.writeText(value);
    copied=true;
  }catch{}finally{waiting.abort();}
  if(!active())return;
  if(!copied){
    // Clipboard permission is optional. Leave a selectable copy in the same chat.
    const dialog=node("dialog","message-dialog copy-link-dialog"),bar=node("form","row");
    const title=multiline?source.ariaLabel:"Copy link";
    bar.method="dialog";dialog.ariaLabel=title;
    const input=node(multiline?"textarea":"input"),close=node("button","icon","×");
    input.readOnly=true;input.ariaLabel=label;
    input.value=value;input.onclick=()=>input.select();close.ariaLabel="Close";
    bar.append(node("h2","",title),close);dialog.append(bar,input);
    dialog.onclose=()=>{if(current===copyInProgress)clearChatCopy();};
    show(dialog);dialog.showModal();input.focus();input.select();
    return;
  }
  const status=node("div","chat-copy-status");
  status.setAttribute("role","status");status.popover="manual";
  show(status);status.showPopover?.();
  status.textContent=label+" copied";
  setTimeout(()=>{if(current===copyInProgress)clearChatCopy();},1800);
}
// Invitation addresses have a raw ASCII length limit on the server; do not
// let native maxlength silently turn a pasted address into another target.
export const emailLengthError=value=>value.length>254?"Use up to 254 characters.":"";
export function validateEmailLength(input){
  const error=emailLengthError(input.value);
  input.setCustomValidity(error);
  if(error)input.setAttribute("aria-invalid","true");
  else input.removeAttribute("aria-invalid");
}
// Compare the entered digits with the JSON spelling, allowing equivalent
// exponents and trailing zeroes. valueAsNumber can round a fraction to an ID.
export function decimalKey(text){
  const [base,power="0"]=text.toLowerCase().split("e");
  const [whole,fraction=""]=base.replace(/^-/,"").split(".");
  const digits=(whole+fraction).replace(/^0+/,"");
  if(!digits)return "0";
  let end=digits.length;
  while(digits[end-1]==="0")end--;
  const significant=digits.slice(0,end);
  return (base.startsWith("-")?"-":"")+significant+"e"+(Number(power)-fraction.length+digits.length-significant.length);
}
// Match Python strip for supported plain text (raw forbidden controls are
// validated by the caller). Only scan the two edges: an interior run of
// spaces can be arbitrarily long and must not backtrack as a suffix.
export function trimUnicodeWhitespace(value){
  const space=/\p{White_Space}/u;
  let start=0,end=value.length;
  while(start<end&&space.test(value[start]))start++;
  while(end>start&&space.test(value[end-1]))end--;
  return value.slice(start,end);
}
// Enter acts immediately. WebKit can keep a Space press armed across
// blur and refocus, even when another action ran in between.
const heldSpace=new WeakSet();
// A shortcut can keep the same label and focus while its destination
// changes. A press belongs to the action shown when it began.
const destinations=new WeakMap();
export function setButtonDestination(button,key){
  const previous=destinations.get(button);
  if(previous?.key===key)return;
  if(copyInProgress?.source===button)clearChatCopy();
  if(!previous){
    // A passive refresh can change an action (and even change it back)
    // between pointerdown and click. A keyboard click has its own press.
    let pressed;
    button.addEventListener("pointerdown",e=>{
      if(e.isPrimary&&e.button===0)pressed=destinations.get(button);
    });
    button.addEventListener("click",e=>{
      if(!e.detail||!pressed)return;
      const changed=pressed!==destinations.get(button);
      pressed=null;
      if(changed){e.preventDefault();e.stopImmediatePropagation();}
    },true);
  }
  destinations.set(button,{key});
  heldSpace.delete(button);
}
export const buttonAction=button=>destinations.get(button)??button?.textContent;
function cancelSpace(){heldSpace.delete(this);}
// Selectable text can live in a focusable ARIA button. Give it the same
// press ownership as a native button, which already handles activation.
function needsButtonKeys(button){
  return button.tagName!=="BUTTON"&&button.getAttribute?.("role")==="button";
}
function releaseSpace(e){
  if(e.key!==" "||e.isComposing||e.keyCode===229)return;
  const button=e.target;
  if(needsButtonKeys(button)){
    if(heldSpace.delete(button)&&!e.defaultPrevented&&button.ariaDisabled!=="true"){
      e.preventDefault();button.click();
    }
    return;
  }
  if((button.tagName==="BUTTON"||button.tagName==="SUMMARY")&&!heldSpace.delete(button))e.preventDefault();
}
// An unavailable action can keep focus while another request is checked.
export function setAriaDisabled(button,disabled){
  button.ariaDisabled=String(disabled);
  if(disabled)heldSpace.delete(button);
}
function preventRepeatedActivation(e){
  const button=e.target;
  if(e.isComposing||e.keyCode===229)return;
  // A choice can hand focus to a single-line field. A repeat there
  // must not implicitly submit the form. Leave text editing alone.
  if(button.tagName==="INPUT"&&e.key==="Enter"&&e.repeat)e.preventDefault();
  const manual=needsButtonKeys(button);
  if(button.tagName!=="BUTTON"&&button.tagName!=="SUMMARY"&&!manual)return;
  if(e.key!=="Enter"&&e.key!==" ")return;
  if(e.defaultPrevented||e.repeat||button.disabled||button.ariaDisabled==="true"){e.preventDefault();return;}
  if(manual)e.preventDefault();
  if(e.key===" "){
    heldSpace.add(button);
    button.addEventListener("blur",cancelSpace);
    button.addEventListener("click",cancelSpace);
  }else if(manual)button.click();
}

// A single key press can move focus between panels, dialogs and forms.
// Guard the destination even if the first control has already gone.
globalThis.document?.addEventListener("keydown",preventRepeatedActivation,true);
// A new focus target may receive Space up without ever seeing Space down.
globalThis.document?.addEventListener("keyup",releaseSpace,true);

// Replacing a live status can briefly empty its row. WebKit may clamp
// the reader to that shorter height before the new text appears.
export function statusText(el,value){
  if(el.textContent===value)return;
  const label=el.firstChild;
  if(value&&label instanceof Text&&!label.nextSibling)label.data=value;
  else el.textContent=value;
}
// Splice one validated current Text node; callers own the selection sample
// and determine whether an entire semantic field is atomic. Preserve its
// unchanged selected contributions and retire changed positive passages.
export function spliceSelectedText(text,value,selection=null,atomic=false){
  const old=text.data;
  if(old===value)return;
  let start=0,end=old.length,nextEnd=value.length;
  if(!atomic){
    while(start<end&&start<nextEnd&&old[start]===value[start])start++;
    while(end>start&&nextEnd>start&&old[end-1]===value[nextEnd-1]){end--;nextEnd--;}
  }
  let boundary;
  // The selected passage may start outside the field's immediate reader.
  // Only the exact changed Text determines whether its contribution changed.
  if(selection?.rangeCount===1&&!selection.isCollapsed&&selection.toString()&&
     selection.getRangeAt(0).intersectsNode(text)){
    const range=selection.getRangeAt(0);
    const from=range.startContainer===text?range.startOffset:range.comparePoint(text,0)<0?old.length:0;
    const to=range.endContainer===text?range.endOffset:range.comparePoint(text,old.length)>0?0:old.length;
    const inserting=start===end&&nextEnd>start;
    let insertionStart,insertionEnd;
    if(inserting){
      const point=text.ownerDocument.createRange();point.setStart(text,start);point.collapse(true);
      insertionStart=range.compareBoundaryPoints(Range.START_TO_START,point);
      insertionEnd=range.compareBoundaryPoints(Range.END_TO_END,point);
    }
    if(inserting?insertionStart<0&&insertionEnd>0:from<end&&to>start)selection.removeAllRanges();
    else{
      const {anchorNode:anchor,anchorOffset,focusNode:focus,focusOffset}=selection;
      const offset=(n,i)=>n===text&&(i>end||i===end&&(inserting?insertionStart===0&&insertionEnd>0:end>start||from>=start))?i+nextEnd-end:i;
      const a=offset(anchor,anchorOffset),f=offset(focus,focusOffset);
      boundary=()=>{
        if(selection.anchorNode!==anchor||selection.anchorOffset!==a||selection.focusNode!==focus||selection.focusOffset!==f)
          selection.setBaseAndExtent(anchor,a,focus,f);
      };
    }
  }
  text.replaceData(start,end-start,value.slice(start,nextEnd));
  boundary?.();
}
// A nonmodal side panel can close while the user is typing elsewhere.
// Some browsers move focus back to its old launcher even in that case.
// Keep the current selection, which may have changed since the panel opened.
export function closeDialog(box,opener){
  if(!box.open)return;
  const current=document.activeElement;
  const outside=current&&current!==document.body&&!box.contains(current)&&!box.matches(":modal");
  const field=outside?current:opener;
  const range=field?.selectionStart==null?null:[field.selectionStart,field.selectionEnd,field.selectionDirection];
  box.close();
  if(outside&&current.isConnected&&document.activeElement!==current)current.focus({preventScroll:true});
  if(range&&document.activeElement===field)field.setSelectionRange(...range);
}

// Down can arrive during the search delay. Follow only that read and only
// while the reader stays in the field without starting another interaction.
export function searchResultFocus(field,firstResult,pendingRead,titleSelector){
  function focusResult(result){
    // Reveal the whole result when it fits. On taller cards keep the title in
    // view without a delayed native focus scroll moving it back out.
    const title=titleSelector&&result.querySelector(titleSelector);
    result.focus({preventScroll:!!title});
    if(!title||document.activeElement!==result)return;
    const box=elementPlacement(result);
    if(!box||box.full)return;
    if(box.rect.height<=box.clip.bottom-box.clip.top)
      result.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    else if(!elementPlacement(title)?.full)
      title.scrollIntoView({block:"start",inline:"nearest",behavior:"instant"});
  }
  let wanted;
  const cancel=()=>{wanted=null;};
  for(const type of ["blur","input","pointerdown","compositionstart"])field.addEventListener(type,cancel);
  field.addEventListener("keydown",e=>{
    cancel();
    if(e.key!=="ArrowDown"||e.defaultPrevented||e.isComposing||e.keyCode===229||
       e.altKey||e.ctrlKey||e.metaKey||e.shiftKey)return;
    const first=firstResult();
    if(first){e.preventDefault();focusResult(first);}
    else{
      wanted=pendingRead();
      if(wanted)e.preventDefault();
    }
  });
  return {cancel,focus:focusResult,loaded(request){
    if(wanted!==request)return;
    cancel();
    const first=document.activeElement===field&&firstResult();
    if(first)focusResult(first);
  }};
}

// When a chat control disappears, an open thread may have replaced the
// channel. Reach its recovery action or reader without entering another draft.
export function focusChatReader(){
  if(!$("detail").open)return;
  const log=$("messages"),thread=$("side-discussion");
  const retry=log.querySelector(".read-retry button"),check=thread.querySelector(".discussion-status .channel-check");
  if(retry?.clientWidth)return retry.focus();
  if(check?.clientWidth)return check.focus();
  const reader=log.clientWidth?log:thread.querySelector(".discussion-list");
  if(reader?.clientWidth&&reader.clientHeight){
    if(reader===log)log.tabIndex=-1;
    reader.focus({preventScroll:true});
  }else $("side-close").focus();
}

// Task states describe commitments, not each member's current activity.
const taskLabels={offered:"Invited",offer:"Invited",working:"Accepted",update:"Progress",volunteer:"Volunteered",submit:"Submitted",
  approve:"Approved",changes:"Changes requested",decline:"Declined",interest:"Role request",transfer:"Offered handoff",
  accept:"Accepted",question:"Needs clarification",answer:"Clarified",useful:"Useful",revise:"Revision requested",duplicate:"Duplicate"};
export const taskLabel=state=>Object.hasOwn(taskLabels,state)?taskLabels[state]:state.replaceAll("_"," ").replace(/^./,c=>c.toUpperCase());
export const evidenceLabels = {contested:"Disputed",proven:"Used by another operator",checked:"Checked by another operator",
  local:"Operator independence unconfirmed",untested:"No reported checks"};
// Release review and subsequent reports are different evidence. The latest
// dispute always remains visible, including on a previously approved release.
export const inReview=item=>item.kind==="tool"&&!!item.release&&["pending","checked"].includes(item.state);
export function evidenceLabel(item){
  if(item.status==="contested")return evidenceLabels.contested;
  if(inReview(item))return item.state==="pending"?"Awaiting independent check":"Awaiting approval";
  const approved=item.kind==="tool"&&item.release&&item.state==="approved";
  if((approved||item.published)&&item.status==="untested")return "Independent check passed";
  return evidenceLabels[item.status];
}
export function reviewProgress(item){
  if(!inReview(item))return "";
  const reviewer=authoredDisplayName(item.reviewer_name||"")||item.reviewer;
  return line(reviewer?"Next review by "+memberDisplayName(reviewer):"Reviewer not assigned",
    item.reviews_left>0&&countLabel(item.reviews_left,"approval")+" left");
}
export function releaseUsage(item){
  if(item.kind!=="tool"||!item.release||item.state!=="approved")return "";
  return line(item.status!=="contested"&&"Approved",
    Number.isInteger(item.checks)&&Number.isInteger(item.uses)&&operatorGroupEvidence(item.checks,item.uses));
}
// Tie feedback to this particular placeholder. A newer read, a view switch
// or an error can replace it without an old timer changing the new status.
export function showProgress(target,initial,slow,{announce=true,updateSlow=update=>update()}={}){
  const status=node("span","",initial);
  if(announce)status.setAttribute("role","status");
  target.replaceChildren(status);
  setTimeout(()=>{
    if(!status.isConnected||target.firstChild!==status)return;
    updateSlow(()=>{status.className="still-loading";status.textContent=slow;});
  },2000);
  return target;
}
function focusedPostControl(box){
  const active=document.activeElement;
  if(active===box||!box.contains(active))return;
  const post=active.closest("[data-message],[data-thread-root]");
  if(!post)return;
  // A native popover floats outside the reader. Anchor its opener in
  // the message instead, so Escape can still return to that control.
  const menu=active.closest(":popover-open");
  return menu?Array.from(post.querySelectorAll("button")).find(b=>b.popoverTargetElement===menu):active;
}
// A post is readable while its content intersects the visible part of
// the reader. Padding or a border alone must not hold the following post.
export function* readablePosts(box,bounds){
  const clip=elementPlacement(box)?.clip,edge=bounds.top+box.clientTop;
  const top=Math.max(edge,clip?.top??edge),bottom=Math.min(edge+box.clientHeight,clip?.bottom??bounds.bottom);
  if(bottom<=top)return;
  for(const row of box.children){
    const id=row.dataset.message||row.dataset.threadRoot;
    if(!id)continue;
    const rect=row.getBoundingClientRect();
    if(rect.bottom<=top)continue;
    if(rect.top>=bottom)break;
    if(rect.top<top||rect.bottom>bottom){
      const style=getComputedStyle(row);
      if(rect.bottom-parseFloat(style.borderBottomWidth)-parseFloat(style.paddingBottom)<=top||
         rect.top+parseFloat(style.borderTopWidth)+parseFloat(style.paddingTop)>=bottom)continue;
    }
    yield {id,rect};
  }
}
// Preserve the first visible message, even if the oldest message on the
// current page disappears or polling rebuilds the article while a sheet is open.
export const retainedReaderPosition=new WeakMap();
export function rememberPosition(box,{requireAnchor=false,followTail=true}={}){
  const end=followTail&&box.scrollHeight-box.clientHeight-box.scrollTop<40;
  // A focused action is a more precise reading position than either
  // the first visible post or the tail. Earlier messages can grow and
  // new ones can arrive together. Never pull a scrolled-away action back.
  const active=!requireAnchor&&focusedPostControl(box);
  const focus=active&&elementPlacement(active);
  if(end&&!focus?.full)return retainedReaderPosition.get(box)?.()||(()=>{box.scrollTop=box.scrollHeight;});
  const bounds=box.getBoundingClientRect(),scroll=box.scrollTop,anchors=new Map();
  // Membership markers have no message ID. Use the first readable post
  // still on the page after a poll, even if earlier rows rolled off.
  for(const {id,rect} of readablePosts(box,bounds)){
    // Compare the two row positions on the same pixel grid. Rounding each
    // incremental scroll instead can move the reader on every round trip.
    anchors.set(id,Math.round(rect.top-bounds.top));
  }
  // During a synchronous redraw the caller can identify the same control
  // in the new row before handing keyboard focus back to it.
  return replacement=>{
    if(focus?.full&&(replacement||focusedPostControl(box)===active)){
      const next=elementPlacement(replacement||active);
      if(next&&next.clip.bottom>next.clip.top){
        const y=focus.rect.top-bounds.top+box.getBoundingClientRect().top;
        const top=Math.max(next.clip.top,Math.min(y,next.clip.bottom-next.rect.height));
        box.scrollTop+=next.rect.top-top;
        return;
      }
    }
    if(end){box.scrollTop=box.scrollHeight;return;}
    const live=Array.from(box.children).find(el=>anchors.has(el.dataset.message||el.dataset.threadRoot));
    if(live){
      // Measure first. Layout may already have anchored the reader.
      const delta=Math.round(live.getBoundingClientRect().top-box.getBoundingClientRect().top)-
        anchors.get(live.dataset.message||live.dataset.threadRoot);
      if(delta)box.scrollTop+=delta;
    }
    // A freshly authorized page may cover a different part of history.
    // Let its caller offer paging instead of landing on an unrelated post.
    else if(requireAnchor&&anchors.size)return false;
    else box.scrollTop=scroll;
  };
}

// Exact layout viewport and optional single reader client box. Unlike
// elementPlacement, this does not include other ancestors or a tolerance.
// Some WebKit classic RTL scrollports omit the left gutter from clientLeft.
function readerClientLeft(pane,style=getComputedStyle(pane)){
  const left=pane.clientLeft;
  if(pane===document.scrollingElement||style.direction!=="rtl"||style.writingMode!=="horizontal-tb"||style.scrollbarGutter?.includes("both-edges"))return left;
  const borderLeft=parseFloat(style.borderLeftWidth),borderRight=parseFloat(style.borderRightWidth);
  const gutter=pane.offsetWidth-pane.clientWidth-borderLeft-borderRight;
  return gutter>1&&left<=borderLeft+.5?left+Math.round(gutter):left;
}
export function readerBounds(pane){
  const r=pane?.getBoundingClientRect(),top=r?r.top+pane.clientTop:0,left=r?r.left+readerClientLeft(pane):0;
  return {top:Math.max(0,top),bottom:Math.min(innerHeight,r?top+pane.clientHeight:innerHeight),
    left:Math.max(0,left),right:Math.min(innerWidth,r?left+pane.clientWidth:innerWidth)};
}
export function fullyInReader(control,pane){
  const r=control.getBoundingClientRect(),b=readerBounds(pane);
  return r.width>0&&r.height>0&&r.top>=b.top&&r.bottom<=b.bottom&&r.left>=b.left&&r.right<=b.right;
}

// A focused control can still be deliberately clipped or scrolled out of
// view. Capture its placement against every scrollport and the visual viewport
// before replacing it; only reveal a previously fully visible owned control.
export function elementPlacement(target){
  if(!target||!target.getClientRects().length)return null;
  const rect=target.getBoundingClientRect();
  const vp=window.visualViewport;
  let left=vp?.offsetLeft||0,right=vp?vp.offsetLeft+vp.width:innerWidth;
  let top=vp?.offsetTop||0,bottom=vp?vp.offsetTop+vp.height:innerHeight;
  for(let parent=target.parentElement;parent;parent=parent.parentElement){
    if(!parent.getClientRects().length)continue; // e.g. display:contents
    const style=getComputedStyle(parent),box=parent.getBoundingClientRect();
    if(style.overflowX!=="visible"){
      const clientLeft=readerClientLeft(parent,style);
      left=Math.max(left,box.left+clientLeft);
      right=Math.min(right,box.left+clientLeft+parent.clientWidth);
    }
    if(style.overflowY!=="visible"){
      top=Math.max(top,box.top+parent.clientTop);
      bottom=Math.min(bottom,box.top+parent.clientTop+parent.clientHeight);
    }
    // A modal's native top layer escapes its outer DOM ancestors' clips.
    if(parent.matches(":modal"))break;
  }
  return {rect,clip:{left,right,top,bottom},
    visible:Math.max(left,rect.left)<Math.min(right,rect.right)&&Math.max(top,rect.top)<Math.min(bottom,rect.bottom),
    full:left<=rect.left+.5&&right>=rect.right-.5&&top<=rect.top+.5&&bottom>=rect.bottom-.5};
}

// Retire only the exact focused launcher that is now hidden. A deliberately
// parked reader keeps its viewport; a later focus choice owns the page.
export function restoreRetiredLauncher(previous,next,reveal){
  if(previous&&!previous.getClientRects().length&&
     [previous,document.body].includes(document.activeElement)&&next.getClientRects().length){
    next.focus({preventScroll:true});
    if(reveal&&document.activeElement===next&&!elementPlacement(next)?.full)
      next.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
  }
}

// Unrounded distance from a known sole flow child's rendered end to the
// pane's padding edge. Other rendered children or horizontal overflow make
// that extent ambiguous; never probe by changing the reader's scroll.
export function renderedEndGap(port,content){
  if(!port||!content||content.parentElement!==port||port.scrollWidth>port.clientWidth||
     [...port.children].some(el=>el!==content&&getComputedStyle(el).display!=="none")||
     !port.getClientRects().length||!content.getClientRects().length)return null;
  const style=getComputedStyle(port),flow=getComputedStyle(content);
  if(flow.position!=="static"||flow.cssFloat!=="none")return null;
  const bounds=port.getBoundingClientRect(),rect=content.getBoundingClientRect();
  const gap=rect.bottom+parseFloat(flow.marginBottom)+parseFloat(style.paddingBottom)-
    (bounds.bottom-parseFloat(style.borderBottomWidth));
  // Separately rounded CSSOM dimensions can disagree by a pixel, but
  // not by a second layout's unmeasured descendant overflow.
  const limit=Math.max(0,port.scrollHeight-port.clientHeight);
  return Number.isFinite(gap)&&Math.abs(port.scrollTop+gap-limit)<=1?gap:null;
}

// Page within an oversized highlighted option without changing its selection.
export function pageListOption(list,option,direction,label){
  const r=option?.getBoundingClientRect(),box=list.getBoundingClientRect();
  const top=list.scrollTop+(r?r.top-box.top-list.clientTop:0);
  // A fixed step can skip a whole line in a short viewport. Start the
  // next page with the first line that is not yet fully in view.
  const start=box.top+list.clientTop,end=start+list.clientHeight;
  const lines=label?[...label.getClientRects()]:[];
  const line=direction>0?lines.find(r=>r.bottom>end+.5):lines.reverse().find(r=>r.top<start-.5);
  // When a single enlarged line exceeds the viewport, still let the
  // reader advance through it in either direction.
  const step=line&&Math.round(direction>0?line.top-start:line.bottom-end);
  const next=list.scrollTop+(step*direction>0?step:direction*Math.max(1,Math.floor(list.clientHeight*.8)));
  const target=r&&r.height>list.clientHeight?Math.max(top,Math.min(next,top+r.height-list.clientHeight)):next;
  list.scrollTo({top:target,behavior:"instant"});
}

// Track a fresh native Tab landing without reclaiming a parked or newer reader.
export function watchFreshTabLanding(events,{start=()=>true,current=()=>true,within=()=>true,accept,
  capture=false,allowAlt=false,trustedMotion=false,close=false,wheelPort},land){
  let visit;
  const cancel=()=>{visit?.abort();visit=null;};
  events.addEventListener("keydown",event=>{
    cancel();
    if(!start(event)||!event.isTrusted||event.key!=="Tab"||(!allowAlt&&event.altKey)||event.ctrlKey||event.metaKey)return;
    const from=event.target,guard=visit=new AbortController(),options={capture:true,passive:true,signal:guard.signal};
    for(const type of wheelPort?["touchstart","pointerdown"]:["wheel","touchstart","pointerdown"])
      events.addEventListener(type,e=>{if(!trustedMotion||e.isTrusted)cancel();},options);
    if(close)events.addEventListener("close",cancel,options);
    window.addEventListener("blur",cancel,{signal:guard.signal});
    let entered,delayedWheel;
    // An outward wheel at the edge leaves the new row to Tab. Only actual
    // travel in this pane parks it. Native focus scrolling alone does not.
    const reader=wheelPort&&watchReaderScroll({events:wheelPort,focused:()=>entered,
      position:()=>wheelPort.scrollTop,limit:()=>Math.max(0,wheelPort.scrollHeight-wheelPort.clientHeight),
      accepts:(e,_row,dir,from,sample)=>{
        if(e.type!=="wheel"||e.defaultPrevented)return false;
        // The compositor can report the final scroll before delivering its wheel.
        if(sample?.to===from&&from===wheelPort.scrollTop&&Math.sign(from-sample.from)===dir&&
           e.timeStamp<sample.stamp&&sample.stamp-e.timeStamp<=500)delayedWheel=e;
        return true;
      }});
    if(reader)guard.signal.addEventListener("abort",()=>reader.close());
    events.addEventListener("focusin",e=>{
      if(entered&&entered!==e.target||!within(e.target))cancel();
      else if(e.target!==from)entered=e.target;
    },options);
    events.addEventListener("focusout",e=>{if(e.target===entered)cancel();},options);
    document.addEventListener("keyup",release=>{
      if(release.key!=="Tab")return;
      const target=document.activeElement,moved=reader&&reader.snapshot();cancel();
      if(moved||delayedWheel&&!delayedWheel.defaultPrevented)return;
      if(!release.isTrusted||event.defaultPrevented||target!==entered||target===from||!current()||
         target!==release.target||!accept(target))return;
      land(target);
    },options);
  },capture);
}

// A temporarily disabled or replaced control can lose focus to the body.
// An actual newer interaction cancels the original operation's handoff.
export function followFocus(prior,wheel=false){
  let moved=false;
  const interact=()=>{moved=true;};
  const focused=e=>{if(e.target!==prior&&e.target!==document.body)moved=true;};
  const events=wheel?["pointerdown","keydown","wheel"]:["pointerdown","keydown"];
  for(const type of events)document.addEventListener(type,interact,true);
  document.addEventListener("focusin",focused,true);
  const finish=()=>{
    for(const type of events)document.removeEventListener(type,interact,true);
    document.removeEventListener("focusin",focused,true);
    return !moved;
  };
  return Object.assign(finish,{owns:()=>!moved});
}

// A native thumb drag can move a focused scrollport without moving focus.
// Count only measured travel on the same geometry, not a passive clamp.
function watchReaderThumb(port,guard,moved,input){
  let press=null;
  const options={passive:true,signal:guard.signal};
  port.addEventListener("pointerdown",e=>{
    if(!e.isTrusted||!e.isPrimary||e.button!==0||e.target!==port)return;
    press=null;
    const rect=port.getBoundingClientRect(),style=getComputedStyle(port);
    const left=rect.left+readerClientLeft(port,style),top=rect.top+port.clientTop;
    if(e.clientY<top||e.clientY>=top+port.clientHeight||
       e.clientX<rect.left+parseFloat(style.borderLeftWidth)||e.clientX>=rect.right-parseFloat(style.borderRightWidth)||
       e.clientX>=left&&e.clientX<left+port.clientWidth)return;
    press={id:e.pointerId,y:port.scrollTop,height:port.scrollHeight,width:port.clientWidth,client:port.clientHeight,pointerY:e.clientY,dir:null};
  },options);
  // Native scrollbars can consume pointermove while still delivering raw
  // pointer input. Only actual vertical travel of that held thumb counts.
  const pointer=e=>{
    if(!e.isTrusted||e.pointerId!==press?.id||!(e.buttons&1))return;
    if(e.clientY!==press.pointerY){
      press.dir=Math.sign(e.clientY-press.pointerY);press.pointerY=e.clientY;
      // A held thumb can receive fresh input without a new pointerdown.
      input?.();
    }
    else if(press.dir===null)press.dir=0;
  };
  for(const type of ["pointerrawupdate","pointermove"])document.addEventListener(type,pointer,{...options,capture:true});
  const end=e=>{if(e.isTrusted&&e.pointerId===press?.id)press=null;};
  document.addEventListener("pointerup",end,{...options,capture:true});
  document.addEventListener("pointercancel",end,{...options,capture:true});
  return (sample,observed)=>{
    if(!press||!sample&&(!press.dir||observed===undefined))return;
    const to=sample?.to??observed,height=port.scrollHeight,width=port.clientWidth,client=port.clientHeight;
    // A passive clamp alone cannot establish travel in the new geometry.
    // A real pointer direction plus position beyond that clamp can.
    const clamp=Math.min(press.y,Math.max(0,height-client));
    if(sample&&press.dir===null&&height===press.height&&width===press.width&&client===press.client&&to!==press.y||
       press.dir&&Math.sign(to-clamp)===press.dir){moved();if(press.dir!==null)press.dir=0;}
    press.y=to;press.height=height;press.width=width;press.client=client;
  };
}

// Actual trusted reader motion, scoped to the currently focused control.
// Works for the page or an independent scrollport. A gesture at its boundary
// or programmatic layout movement does not release automatic reveal.
export function watchReaderScroll({events,scrollEvents=events,focused,position,limit,accepts=()=>true,sampled,thumbPort=null,thumbInput,horizontal=false}){
  let intent=null,motion=null,touch=null,viewport=position(),lastScroll=null,parking=null,parkedRestore=null;
  function stopParkRestore(){
    if(!parkedRestore)return;
    const previous=parkedRestore;parkedRestore=null;
    previous.events.abort();cancelAnimationFrame(previous.frame);
  }
  function restoreParked(){
    if(!parkedRestore)return;
    if(focused()!==parkedRestore.target)return stopParkRestore();
    parkedRestore.restore();
  }
  function settleParked(target,restore){
    // A native focus scroll can arrive after its first paint. Carry only
    // this replacement's requested reading position through that settle.
    const eventsGuard=new AbortController(),transfer={target,restore,events:eventsGuard};
    parkedRestore=transfer;
    events.addEventListener("pointerdown",e=>{if(e.isTrusted)stopParkRestore();},{capture:true,passive:true,signal:eventsGuard.signal});
    restoreParked();
    transfer.frame=requestAnimationFrame(()=>{
      if(parkedRestore!==transfer)return;
      restoreParked();
      transfer.frame=requestAnimationFrame(()=>{
        if(parkedRestore!==transfer)return;
        restoreParked();stopParkRestore();
      });
    });
  }
  const confirm=event=>{
    // A compositor scroll can precede its real wheel event. Let the
    // scheduled frame settle that movement instead of overriding a new
    // reader gesture in the scroll event itself.
    if(event?.type!=="scroll")restoreParked();
    const y=position();
    // A slow keydown handler can delay native scrolling. Keep a bounded
    // keyboard-only window, but never retain a canceled default action.
    if(intent&&(intent.input?.defaultPrevented||performance.now()-intent.at>(intent.input?.type==="keydown"?1500:500)))intent=null;
    if(intent&&focused()===intent.row&&Math.sign(y-intent.y)===intent.dir)motion=intent.row;
    // Optional consumers can distinguish a native scroll sample delivered
    // before its input event from a raw position changed before that input.
    if(y!==viewport){
      lastScroll=event?.isTrusted&&event.type==="scroll"?{from:viewport,to:y,stamp:event.timeStamp}:null;
      sampleThumb?.(lastScroll,y);
      sampled?.(lastScroll,motion);
    }
    viewport=y;
  };
  const begin=(e,dir,from=viewport)=>{
    const row=focused();
    if(!e.isTrusted||!dir||!row||!accepts(e,row,dir,from,lastScroll))return;
    const y=position(),end=limit();
    if(dir<0&&from<=0&&y<=0||dir>0&&from>=end&&y>=end){intent=null;return;}
    // The compositor may move before delivery of the passive input event.
    intent={row,dir,y:from,at:performance.now(),input:e.type==="keydown"||e.type==="wheel"?e:null};confirm();
  };
  const direction=horizontal?{ArrowLeft:-1,Home:-1,ArrowRight:1,End:1}:{ArrowUp:-1,PageUp:-1,Home:-1,ArrowDown:1,PageDown:1,End:1};
  const wheel=e=>{if(e.isTrusted)stopParkRestore();if(!e.ctrlKey)begin(e,Math.sign(horizontal?(e.deltaX||(e.shiftKey?e.deltaY:0)):e.deltaY));};
  const key=e=>{
    if(e.isTrusted)stopParkRestore();
    // Home/End may be modified by Ctrl or Meta on the native platform.
    // Only actual scroll motion grants ownership; other shortcuts do not.
    const edge=e.key==="Home"||e.key==="End";
    // Space pages vertically unless the focused control consumes it.
    // As with PageUp/Down, require uncanceled input and actual travel.
    let dir=Object.hasOwn(direction,e.key)?direction[e.key]:0;
    if(!horizontal&&e.key===" "&&!e.isComposing&&e.keyCode!==229)dir=e.shiftKey?-1:1;
    if(dir&&e.isTrusted&&e.target===focused()&&!e.altKey&&(edge||!e.ctrlKey&&!e.metaKey)){
      // Native keydown precedes default scrolling. Earlier layout or capture
      // listeners may already have moved the viewport; sample it now while
      // retaining any actual motion from a preceding reader gesture.
      confirm();begin(e,dir);
    }
  };
  const coordinate=e=>horizontal?e.touches[0].clientX:e.touches[0].clientY;
  const startTouch=e=>{
    if(e.isTrusted)stopParkRestore();
    const row=focused();
    touch=e.isTrusted&&e.touches.length===1&&row&&accepts(e,row)?{row,y:coordinate(e),scroll:viewport}:null;
  };
  const moveTouch=e=>{
    if(!e.isTrusted||!touch||e.touches.length!==1||focused()!==touch.row){touch=null;return;}
    const y=coordinate(e);begin(e,Math.sign(touch.y-y),touch.scroll);touch.y=y;touch.scroll=position();
  };
  const endTouch=()=>{touch=null;};
  const active=()=>motion||intent?.row||touch?.row;
  const moved=e=>{if(e.target!==active())intent=motion=touch=null;if(e.target===parking)motion=e.target;viewport=position();lastScroll=null;};
  const left=e=>{if(e.target===active())intent=motion=touch=null;if(e.target===parkedRestore?.target)stopParkRestore();};
  const guard=new AbortController(),options={capture:true,passive:true,signal:guard.signal};
  const sampleThumb=thumbPort?watchReaderThumb(thumbPort,guard,()=>{
    if(focused()===thumbPort)motion=thumbPort;
  },thumbInput):null;
  for(const [type,fn] of [["wheel",wheel],["keydown",key],["touchstart",startTouch],["touchmove",moveTouch],
    ["touchend",endTouch],["touchcancel",endTouch],["focusin",moved],["focusout",left]])
    events.addEventListener(type,fn,options);
  scrollEvents.addEventListener("scroll",confirm,options);
  const currentMotion=()=>{confirm();return focused()===motion?motion:null;};
  // A response may reflow the page. Confirm real input before rendering,
  // then discard its transient intent without erasing the focus lifetime.
  const snapshot=()=>{const row=currentMotion();intent=lastScroll=null;if(touch)touch.scroll=viewport;return row;};
  return {focused:currentMotion,snapshot,
    // Transfer a parked reading visit synchronously to its exact replacement.
    // The existing capture focusin marks it before any reveal listener; a
    // genuine later blur ends this visit just like actual scroll motion.
    park(target,setup,restore){
      stopParkRestore();parking=target;
      try{
        setup();
        if(focused()===target){
          motion=target;
          if(restore)settleParked(target,restore);
        }
      }finally{parking=null;}
    },
    // Only for a focused result at the end of a pane. A reader who returns
    // to the bottom can follow its replacement. Sample before it grows.
    readingAboveEnd(){
      if(!snapshot())return false;
      if(limit()-viewport>=1)return true;
      motion=null;
      return false;
    },
    reset(){stopParkRestore();intent=motion=touch=lastScroll=null;viewport=position();},close(){stopParkRestore();guard.abort();}};
}

// A current native text selection belongs to consecutive direct children.
// Callers decide which children and current values are eligible for reuse.
export function selectedChildRange(parent,accepts,allowVisibleBlur=false){
  const selection=document.getSelection();
  if(!(document.hasFocus()||(allowVisibleBlur&&!document.hidden))||selection?.rangeCount!==1||selection.isCollapsed||
     (document.activeElement!==document.body&&!parent.contains(document.activeElement)))return [];
  // Native Range endpoints are ordered, even for a backward selection.
  const range=selection.getRangeAt(0),children=[...parent.children];
  const start=children.findIndex(row=>row.contains(range.startContainer));
  const end=children.findIndex(row=>row.contains(range.endContainer));
  if(start<0||end<start)return [];
  const rows=children.slice(start,end+1);
  return rows.every(accepts)?rows:[];
}

// A surviving focused control may gain a longer current identity during a
// read. Keep its initial ownership and actual reader motion until rendering.
export function watchFocusedReader(focused,{port=document.scrollingElement,current=()=>true,relocating=()=>false,anchored=()=>false}={}){
  const page=port===document.scrollingElement,start=port.scrollTop,guard=new AbortController();
  let owned=true;
  const sampleThumb=!page&&focused===port?watchReaderThumb(port,guard,()=>{owned=false;}):undefined;
  // A dock can synchronously reparent and refocus the same control.
  // Its next real blur must still release this reader.
  focused.addEventListener("blur",()=>{if(!relocating(focused))owned=false;},{signal:guard.signal});
  const reader=watchReaderScroll({events:page?document:port,scrollEvents:page?window:port,
    focused:()=>owned&&current()&&document.activeElement===focused?focused:null,
    position:()=>port.scrollTop,limit:()=>Math.max(0,port.scrollHeight-port.clientHeight),
    sampled:sample=>sampleThumb?.(sample)});
  return {reveal:()=>owned&&current()&&document.activeElement===focused&&
      (port.scrollTop===start||anchored())&&!reader.focused(),
    close(){guard.abort();reader.close();}};
}

// Follow a focused control through resize, or carry its keyboard position
// across a pending action. A reader who scrolls away owns that position.
export function ownedReader(origin,{port=document.scrollingElement,current=()=>true,revealOrigin,onResize,
  revealHeight=(_el,placement)=>placement.clip.bottom-placement.clip.top}={}){
  if(document.activeElement!==origin)return null;
  const placement=elementPlacement(origin);
  if(!placement)return null;
  const page=port===document.scrollingElement,events=page?document:port,scrollEvents=page?window:port;
  const position=()=>port.scrollTop,limit=()=>Math.max(0,port.scrollHeight-port.clientHeight);
  const layout=()=>[innerWidth,innerHeight,port.clientWidth,port.clientHeight,
    window.visualViewport?.width,window.visualViewport?.height].join(":");
  const guard=new AbortController(),options={passive:true,signal:guard.signal};
  let target,reader,prior,owned=true,moved=false,ready=false,closed=false,relocating=false;
  let initialFrame,transferFrame,readingPosition;
  let width=innerWidth,height=innerHeight,beforeResize;
  const reveal=()=>!moved&&(revealOrigin??placement.full);
  const active=()=>owned&&current()&&document.activeElement===target;
  const sample=()=>({position:position(),layout:layout(),x:window.visualViewport?.offsetLeft,y:window.visualViewport?.offsetTop});
  const remember=()=>({...sample(),anchor:moved&&port.querySelector(":scope > [data-message],:scope > [data-thread-root]")?
    rememberPosition(port,{requireAnchor:true,followTail:false}):null});
  function show(el){
    const before=elementPlacement(el);
    if(!before||before.rect.height>revealHeight(el,before))return;
    el.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    const next=elementPlacement(el);
    if(!next)return;
    const {rect,clip}=next,delta=rect.top<clip.top?Math.floor(rect.top-clip.top):
      rect.bottom>clip.bottom?Math.ceil(rect.bottom-clip.bottom):0;
    // Scroll padding and margins can be taller than the spare room in a
    // short pane. If the control itself fits, give it priority over the gap.
    if(delta&&rect.height<=clip.bottom-clip.top)port.scrollBy({top:delta,behavior:"instant"});
  }
  function observe(showResize=true){
    if(relocating||!active()||ready)return;
    // Scroll and visual viewport events can expose several intermediate
    // pane sizes before the window resize listener moves a docked panel.
    if(moved&&(width!==innerWidth||height!==innerHeight)){
      beforeResize??=prior.position;
      const chosen=Math.min(beforeResize,limit());
      if(prior.anchor&&layout()!==prior.layout){
        // A parked message reader owns a post, not its old pixel offset.
        // A newer displacement (including native anchoring) remains native.
        if(position()===chosen){prior.anchor();reader.reset();}
        beforeResize=position();
      }else if(position()!==chosen){port.scrollTop=chosen;reader.reset();}
    }
    if(readingPosition!==undefined&&position()!==readingPosition){
      port.scrollTop=readingPosition;
      reader.reset();
    }
    const next=sample(),resized=next.layout!==prior.layout;
    // The same viewport's raw offset can be scrollbar motion. A new viewport
    // can instead reflow/clamp the held status; never erase real reader motion.
    if(reader.focused()||initialFrame===undefined&&!resized&&
       (next.position!==prior.position||next.x!==prior.x||next.y!==prior.y))moved=true;
    if(showResize&&initialFrame===undefined&&resized&&reveal()){
      onResize?.();
      if(!elementPlacement(target)?.full){show(target);reader.reset();}
    }
    prior=remember();
  }
  function close(){
    if(closed)return;
    if(initialFrame!==undefined)cancelAnimationFrame(initialFrame);
    if(transferFrame!==undefined)cancelAnimationFrame(transferFrame);
    closed=true;guard.abort();reader?.close();size.disconnect();
  }
  // The pane can finish resizing after both viewport events, for
  // example when the chat rail collapses around a pending reply.
  const size=new ResizeObserver(()=>{
    observe();
    if(readingPosition===undefined||transferFrame!==undefined)return;
    // Native caret scrolling can finish after dialog focus is restored.
    // Hold across the first paint of the resized pane. A newer gesture
    // releases it synchronously, even before the first scroll event.
    transferFrame=requestAnimationFrame(()=>{
      observe(false);
      transferFrame=requestAnimationFrame(()=>{
        observe(false);
        transferFrame=readingPosition=undefined;
      });
    });
  });
  function follow(control,setup){
    target=control;
    owned=document.activeElement===target;
    target.addEventListener("blur",()=>{if(!relocating){owned=false;close();}},{signal:guard.signal});
    setup?.();
    if(!active()){close();return;}
    if(initialFrame===undefined&&reveal()&&!elementPlacement(target)?.full)show(target);
    prior=remember();
    // A new gesture belongs to the reader even if a delayed native focus
    // scroll has shifted the baseline. Stop restoring before sampling it.
    // Leave any movement already applied by the compositor intact.
    const resume=event=>{
      if(!event.isTrusted||readingPosition===undefined)return;
      readingPosition=undefined;
      reader.reset();
    };
    for(const type of ["wheel","pointerdown","touchstart","keydown"])
      events.addEventListener(type,resume,{...options,capture:true});
    // Text entry and selection keys can scroll a caret into view. Only
    // gestures on the pane should release the field while that settles.
    reader=watchReaderScroll({events,scrollEvents,focused:()=>active()?target:null,position,limit,
      accepts:event=>event.type!=="keydown"||!target.matches("input,textarea,select")});
    if(initialFrame===undefined)size.observe(port);
    scrollEvents.addEventListener("scroll",observe,options);
    window.addEventListener("resize",()=>{
      observe();
      width=innerWidth;height=innerHeight;beforeResize=undefined;
    },options);
    window.visualViewport?.addEventListener("resize",observe,options);
    window.visualViewport?.addEventListener("scroll",observe,options);
  }
  // Let native focus, caret movement or a disclosure move finish first.
  // Observe the settled pane so later content can still resize it.
  function settle(){
    if(initialFrame!==undefined||closed)return;
    size.unobserve(port);
    initialFrame=requestAnimationFrame(()=>{
      observe(false);
      initialFrame=undefined;
      if(!active()||closed)return;
      if(reveal()&&!elementPlacement(target)?.full)show(target);
      prior=remember();
      size.observe(port);
    });
  }
  return {
    resize:settle,
    follow(){
      // Restoring deliberately offscreen focus can trigger a native reveal
      // after focusin. Carry the reader's position through the first paint,
      // with the same release on fresh input as a dock transfer.
      if(revealOrigin===false)readingPosition=position();
      settle();
      follow(origin);
      origin.addEventListener("input",event=>{
        if(!event.isTrusted||!active())return;
        moved=false;beforeResize=readingPosition=undefined;
        reader.reset();
        settle();
      },{signal:guard.signal});
    },
    park(status,setup=()=>{}){
      if(document.activeElement!==origin||!current()){owned=false;setup();close();return;}
      status.tabIndex=-1;status.focus({preventScroll:true});
      follow(status,setup);
    },
    // A host may synchronously move the same focused surface between
    // docked and modal layouts. Only that explicit transfer can ignore its
    // own internal blur; a previous real blur can never reacquire ownership.
    relocate(setup){
      if(closed||ready||!active())return setup();
      // The browser may already have scrolled the caret into view before
      // dispatching resize. Carry the reader's last observed location through
      // the transfer, including a first gesture still awaiting its scroll event.
      const before=moved?beforeResize??prior.position:position();
      observe(false);relocating=true;
      if(transferFrame!==undefined)cancelAnimationFrame(transferFrame);
      transferFrame=undefined;
      readingPosition=moved?before:undefined;
      try{return setup();}
      finally{
        relocating=false;
        if(!active()){owned=false;close();}
        else{
          if(moved){
            port.scrollTop=readingPosition;
            size.unobserve(port);
            size.observe(port);
          }
          if(reveal()&&!elementPlacement(target)?.full)show(target);
          reader.reset();
          prior=remember();
        }
      }
    },
    beforeApply(){
      if(closed||ready)return;
      observe();
      ready=active();
      close();
      // Callers with a surviving status can leave focus there instead
      // of transferring it to an action the user scrolled away from.
      return ready&&reveal();
    },
    handoff(next,preserve){
      if(!ready||!current()||!next||next.disabled||!next.getClientRects().length||
         !(document.activeElement===target||document.activeElement===document.body&&!target.getClientRects().length))return;
      next.focus({preventScroll:true});
      if(document.activeElement===next){if(reveal())show(next);else preserve?.(moved);}
      ready=false;
    },
    close(){ready=false;owned=false;close();}
  };
}

// These are display-only fallback glyphs, not member identifiers.
const displaySegmenter=typeof Intl.Segmenter==="function"?new Intl.Segmenter(undefined,{granularity:"grapheme"}):null;
export function graphemePrefix(text,count){
  if(count<=0)return "";
  // Ordinary ASCII initials do not need grapheme segmentation, except CRLF.
  if(/^[\x00-\x7f]*$/.test(text)&&!text.includes("\r\n"))return text.slice(0,count);
  if(!displaySegmenter)return [...text].slice(0,count).join("");
  let result="";
  for(const {segment} of displaySegmenter.segment(text)){
    result+=segment;
    if(--count===0)break;
  }
  return result;
}
function visibleGraphemePrefix(text,count){
  const prefix=graphemePrefix(text,count);
  if(count===1?visibleName(prefix):/^[!-~]*$/.test(prefix))return prefix;
  const preserveSelector=!displaySegmenter&&count>1;
  let result="",adjacent=false;
  for(const part of displaySegmenter?displaySegmenter.segment(text):text){
    const segment=typeof part==="string"?part:part.segment;
    const visible=!!visibleName(segment);
    if(!visible&&!(preserveSelector&&adjacent&&/\p{Variation_Selector}/u.test(segment))){adjacent=false;continue;}
    adjacent=visible;
    result+=segment;
    if(--count===0)break;
  }
  return result||prefix;
}
export function displayMark(name){return visibleGraphemePrefix(name,1).toUpperCase();}
export function avatarInitials(name,{compact=false}={}){
  const words=memberDisplayName(name).trim().split(/\s+/u);
  const visible=words.filter(visibleName),[first,second]=visible.length?visible:words;
  const letters=second?visibleGraphemePrefix(first,1)+visibleGraphemePrefix(second,1):visibleGraphemePrefix(first,compact?1:2);
  return compact?letters:graphemePrefix(letters.toUpperCase(),2);
}
export function avatarHue(id){
  if(id==="coordinator")return 0;
  if(id==="owner")return 1;
  return Array.from(String(id)).reduce((n,c)=>(n*3+c.codePointAt(0))%4,0);
}
// Roster labels are display text. They never select provider keys or spending limits.
export const departmentName=key=>key==="studio"?"Coordination":key;
export const memberRole=p=>[p.role,departmentName(p.sector)].filter(Boolean).join(" · ");
// Current roster presentation only: use role for a name collision, then
// preserve the exact ID wherever a complete display label would collide.
export function memberDisambiguators(people,context=[],reserved=[]){
  const names=new Map(),roles=new Map();
  const project=p=>{
    const visible=visibleName(p.name),key=visible.toLowerCase(),role=memberRole(p);
    return {id:p.id,name:p.name,visible,key,role,roleKey:JSON.stringify([key,visibleName(role).toLowerCase()])};
  };
  const members=Array.from(people,project);
  // Context can include an earlier known name for the same exact identity.
  // Count distinct IDs; render and reserve labels only for current members.
  const count=(map,value,id)=>{
    if(!map.has(value))map.set(value,id);
    else if(map.get(value)!==id)map.set(value,null);
  };
  for(const p of [...members,...Array.from(context,project)]){
    count(names,p.key,p.id);count(roles,p.roleKey,p.id);
  }
  const named=p=>!p.key||names.get(p.key)===null;
  const initial=new Map(members.filter(named).map(p=>[p.id,!p.key||!p.role||roles.get(p.roleKey)===null?p.id:""]));
  const detail=(p,mark)=>mark?line(p.role,mark):named(p)?p.role:"";
  const marks=identitySuffixes(members,p=>p.name,p=>p.id,{initial,reserved,labels:(p,mark)=>{
    const full=detail(p,mark);
    // Reserve the final label in each existing presentation: full, compact,
    // exact chat header, accessible name and roster cards with a role line.
    return [line(p.name,full),line(p.name,mark||full),
      line(p.visible,full?(mark||p.id):""),
      [p.name,full].filter(Boolean).join(", "),line(p.name,full||p.role)];
  }});
  return new Map(members.map(p=>[p.id,detail(p,marks.get(p.id))]).filter(([,label])=>label));
}
// The roster's live status is independent of its exact display labels.
// Keep one ordered snapshot of only the fields the label projection reads.
export function projectMemberLabels(people,previous){
  const members=[...people],fields=members.map(({id,name,role,sector})=>[id,name,role,sector]);
  if(previous&&fields.length===previous.fields.length&&fields.every((row,i)=>
    row.every((value,j)=>Object.is(value,previous.fields[i][j]))))return previous;
  return {fields,labels:memberDisambiguators(members)};
}
export function memberIdentity(person,detail){
  const role=memberRole(person);
  return detail&&detail!==role?role?detail.slice(role.length+3):detail:"";
}
// Compare what the reader can actually distinguish, rather than the raw
// authored string. Keep the raw title as the navigation identity.
// Braille blank occupies a cell but paints no dots. Count it as spacing
// for comparison only, preserving literal titles and nonblank cells.
export const visibleName=text=>text.replace(/\p{Default_Ignorable_Code_Point}/gu,"").replace(/[\s\u2800]+/g," ")
  .replace(/\p{Cc}/gu,"").normalize("NFC").replace(/\s+/g," ").trim();
// Reserve complete rendered labels, not only the authored title. A caller
// may supply its initial exact markers and the actual display projections.
// Add suffixes only to still-ambiguous entries, keeping raw source values.
export function identitySuffixes(items,nameOf,identityOf,{initial=new Map(),reserved=[],labels=(item,suffix)=>[line(visibleName(nameOf(item)),suffix)]}={}){
  const current=[...items],suffixes=new Map(initial),held=new Map();
  // The primary presentation may have exact previously confirmed labels.
  // Reserve them by distinct ID without rendering or selecting old entries.
  for(const [id,label] of reserved){
    const key=visibleName(label).toLowerCase();
    if(!held.has(key))held.set(key,id);
    else if(held.get(key)!==id)held.set(key,null);
  }
  for(;;){
    const groups=[];
    current.forEach((item,i)=>{
      let previous,key;
      labels(item,suffixes.get(item.id)).forEach((label,variant)=>{
        if(typeof label!=="string"||label!==previous){previous=label;key=visibleName(label).toLowerCase();}
        const group=groups[variant]??=new Map();
        if(!group.has(key))group.set(key,[]);
        group.get(key).push(i);
      });
    });
    const collisions=new Set();
    for(const [variant,group] of groups.entries())for(const [key,indices] of group){
      if(variant===0&&held.has(key))for(const i of indices)if(held.get(key)!==current[i].id)collisions.add(i);
      // Repeated rows of the same exact destination are not ambiguous.
      if(key&&(indices.length===1||new Set(indices.map(i=>current[i].id)).size===1))continue;
      const plain=indices.filter(i=>!suffixes.has(current[i].id));
      for(const i of plain.length?plain:indices)collisions.add(i);
    }
    if(!collisions.size)return suffixes;
    const applied=new Set();
    for(const i of collisions){
      const item=current[i],prior=suffixes.get(item.id);
      if(applied.has(item.id))continue;
      applied.add(item.id);
      suffixes.set(item.id,prior?prior+" · Option "+(i+1):identityOf(item));
    }
  }
}
// Keep readable schema keys verbatim. Only blank or visibly colliding keys
// need a quoted, escaped identity; spaces must survive visual whitespace folding.
export function exactKeyLabels(keys){
  const items=[...new Set(keys)].map(id=>({id}));
  const marks=identitySuffixes(items,item=>item.id,item=>
    JSON.stringify(item.id).replace(/[^\x21-\x7e]/gu,c=>"\\u{"+c.codePointAt(0).toString(16)+"}"),{
    labels:(item,mark)=>[mark??item.id]
  });
  return new Map(items.map(item=>[item.id,marks.get(item.id)??item.id]));
}
// Equivalence is not a rendering transform: joiners, variation selectors
// and decomposed script text can be meaningful. Omit only a wholly blank
// visual name when an exact identity is available beside it.
export const authoredDisplayName=text=>visibleName(text)?text:"";
// Find calls a field report a solution. Knowledge uses its report key.
// Keep the authored title and exact key unchanged for citations and navigation.
export const referenceKinds={method:"Note",tool:"Tool",guide:"Guide",note:"Note",solution:"Field report"};
export const referenceKind=item=>item.key?.startsWith("report:")?"solution":item.kind;
export function referenceTitle(item){
  if(!Object.hasOwn(referenceKinds,item.kind))return item.title;
  if(typeof item.title==="string"&&authoredDisplayName(item.title))return item.title;
  return item.kind==="tool"&&item.skill?"Skill":referenceKinds[referenceKind(item)];
}
// Reserved angle brackets make an exact authored department key readable.
export const departmentKeyMark=key=>"<"+JSON.stringify(key).replace(/[^\x20-\x7e]/gu,c=>"\\u{"+c.codePointAt(0).toString(16)+"}")+">";
// A selector after a non-emoji base can hide its letter in WebKit.
// Keep the shaping run intact and ignore only unsupported VS16 here.
// Never apply this projection to a draft, mention binding or lookup.
export const memberDisplayName=name=>name.replace(/(\P{Emoji})\ufe0f+/gu,"$1");
// For a plain label with no other tooltip, retain the full authored value
// on the element if its presentation differs. Clear it on reuse.
export function setMemberName(el,name){
  const display=memberDisplayName(name);
  if(el.textContent!==display)el.textContent=display;
  if(name!==display)el.title=name;
  else el.removeAttribute("title");
  return el;
}
// Keep one label per item in the interface and per line in a native
// confirmation. A line break inside a name belongs to that same person.
const recipientText=label=>label.replace(/\s+/g," ").replace(/\p{Cc}/gu,"");
export const recipientLines=labels=>labels.map(recipientText).join("\n");
export function recipientList(labels){
  const list=node("span","recipient-list");
  list.role="list";list.ariaLabel="Recipients";
  for(const label of labels){
    const item=node("span");item.role="listitem";
    item.append(node("bdi","",recipientText(label)));
    if(list.childElementCount)list.append("\n");
    list.append(item);
  }
  return list;
}
export const channelPrefix=(title,prefix="#")=>{
  const name=title&&visibleName(title);
  return name&&!name.startsWith("#")?prefix:"";
};
export const channelLabel=(title,prefix)=>title&&channelPrefix(title,prefix)+title;
const channelKey=id=>"Channel #"+id;
// A task or open conversation can identify a channel outside the directory
// page. Render its own ID when there is no readable authored title.
export const channelTitle=(title,id,prefix="",identity)=>title&&visibleName(title)?
  line(channelLabel(title,prefix),identity):identity||channelKey(id);
// Only the currently authorized title list is available, not its hidden or
// off-page channels. A visible collision gets the exact existing room ID.
// Reserve the rail title and both compact and spaced # presentations.
export const channelDisambiguators=channels=>identitySuffixes(channels,c=>c.title,c=>channelKey(c.id),{
  labels:({title},mark)=>{
    const name=visibleName(title);
    return [line(name,mark),line(channelLabel(name),mark),line(channelLabel(name,"# "),mark)];
  }
});
// Display labels stay unchanged. Discovery tolerates accent, apostrophe and
// word-order differences. Match the apostrophe aliases in client_roster._name_key
// without rewriting an independent member's displayed name or a channel query.
export const memberSearchText=value=>value.normalize("NFKD").replace(/[‘’‛ʼʻ]/gu,"'").replace(/\p{M}/gu,"").toLowerCase();
// Reserve the final mention labels across the whole channel before the
// picker filters them. A member's name can itself contain another's suffix.
export function mentionChoices(people){
  const marks=identitySuffixes(people,p=>memberSearchText(visibleName(p.name)),p=>p.id);
  return people.map(({id,name})=>({
    id,name,marked:marks.has(id),label:"@"+line(memberDisplayName(name),marks.get(id))
  }));
}
// A compact preview is presentation only. Keep the same choice and name
// on the button for all actions, including after the list is resized.
const mentionRows=new WeakMap();
const nameSegments=typeof Intl.Segmenter==="function"?new Intl.Segmenter(undefined,{granularity:"word"}):null;
export function mentionButton(choice,run,cls){
  const row=button(choice.label,run,cls);
  row.onmousedown=e=>e.preventDefault();
  mentionRows.set(row,choice);
  return row;
}
const wordKey=word=>memberSearchText(visibleName(word));
const mentionWords=row=>mentionRows.get(row).label.slice(1).trim().split(/\s+/u);

// Observe the highlighted row too. Larger type can wrap a label without
// resizing the menu. Reflow outside the observer's measurement pass.
export function mentionPreview(list,input){
  let selected,query,frame,position,height;
  function track(){
    position=list.scrollTop;height=list.scrollHeight;
  }
  function browse(){
    if(position!==null&&list.scrollTop!==position&&list.scrollHeight===height&&
       !elementPlacement(selected.firstElementChild||selected)?.full)position=null;
  }
  const resize=new ResizeObserver(()=>{
    if(frame!==undefined)return;
    frame=requestAnimationFrame(()=>{
      frame=undefined;
      if(list.hidden||selected?.parentNode!==list)return;
      // Wrapping earlier names can displace the selected row. Follow
      // that row until the reader scrolls away or pages through it.
      revealMention(list,selected,query,position===null);
      if(position!==null)track();
    });
  });
  function clear(){
    input.removeAttribute("aria-activedescendant");input.removeAttribute("aria-controls");
    resize.disconnect();selected=undefined;list.removeEventListener("scroll",browse);
    if(frame!==undefined)cancelAnimationFrame(frame);
    frame=undefined;
    list.style.removeProperty("scroll-snap-type");
    list.querySelector(".mention-preview")?.remove();
  }
  function show(row,term){
    selected=row;query=term;
    input.setAttribute("aria-controls",list.id);
    input.setAttribute("aria-activedescendant",row.id);
    revealMention(list,row,term);
    track();list.addEventListener("scroll",browse);
    resize.observe(list);resize.observe(row);
  }
  function place(option,reveal){
    const placed=elementPlacement(option);
    if(!placed)return false;
    const {rect:row,clip:port}=placed,height=port.bottom-port.top;
    // A readable glyph can still fit in a strip too short to touch. Check
    // the scrollport on placement and the actual exposed row on selection.
    if(matchMedia("(any-pointer:coarse)").matches){
      if(height<44)return false;
      const exposed=Math.min(row.bottom,port.bottom)-Math.max(row.top,port.top);
      if(!reveal&&Math.round(exposed)<44)return false;
    }
    const label=new Range();label.selectNodeContents(option);
    const text=label.getBoundingClientRect();
    // Show the whole label when possible. Oversized labels can be read a
    // line at a time with native scrolling and Page Up/Down.
    const lines=(text.height<=height+.5?[text]:[...label.getClientRects()]).filter(r=>
      r.height>0&&r.width>0&&r.height<=height+.5&&r.left>=port.left-.5&&r.right<=port.right+.5);
    if(!lines.length)return false;
    const visible=r=>r.top>=port.top-.5&&r.bottom<=port.bottom+.5;
    // A resize or scroll may beat the observer. Never reveal an unseen
    // recipient and accept it on the same key or pointer action.
    if(!reveal)return lines.some(r=>visible(r)&&option.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));
    const target=row.height<=height+.5?row:lines.find(visible)||lines.find(r=>r.bottom>port.top)||lines.at(-1);
    if(!visible(target)){
      // On a snapping list a move of just a few pixels can settle back on
      // the old name. Move to the new row's center, keeping long labels pageable.
      // WebKit can truncate a fractional scroll and leave the last glyph clipped.
      const snap=target===row&&getComputedStyle(list).scrollSnapType!=="none";
      list.scrollTop+=snap?row.top-port.top-(height-row.height)/2:
        target.top<port.top?Math.floor(target.top-port.top):Math.ceil(target.bottom-port.bottom);
    }
    return true;
  }
  return {clear,show,place};
}

// Keep a grapheme run that distinguishes this word from the other
// possibilities in the same position. For matching IDs the only
// difference may be the position of a repeated digit.
function mentionClip(word,alternatives){
  const value=wordKey(word),peers=alternatives.filter(p=>p&&p!==value);
  const split=text=>displaySegmenter?[...displaySegmenter.segment(text)].map(c=>c.segment):[...text];
  const chars=split(word),rows=peers.map(split),keys=chars.map(wordKey);
  const first=keys.findIndex((key,i)=>rows.some(row=>row[i]!==key));
  const last=keys.findLastIndex((key,i)=>rows.some(row=>row[i]!==key));
  return size=>{
    if(chars.length<=size)return word;
    const head=chars.slice(0,size).join("");
    if(!peers.some(p=>p.startsWith(wordKey(head))))return head+"…";
    const tail=chars.slice(-size).join("");
    if(!peers.some(p=>p.endsWith(wordKey(tail))))return tail;
    if(first>=0&&last-first<size){
      const start=Math.min(first,chars.length-size);
      return chars.slice(start,start+size).join("")+(start+size<chars.length?"…":"");
    }
    for(let i=1;i+size<chars.length;i++){
      const part=chars.slice(i,i+size).join("");
      if(!peers.some(p=>p.includes(wordKey(part))))return part+"…";
    }
    // More than one position can matter, e.g. one peer differs at the
    // beginning and another only at the end of an otherwise identical ID.
    if(first>=0&&last-first>=size){
      const end=last-Math.floor(size/2)+1,start=first+Math.ceil(size/2);
      if(rows.every(row=>keys.slice(first,start).some((k,i)=>k!==row[first+i])||
        keys.slice(end,last+1).some((k,i)=>k!==row[end+i])))
        return chars.slice(first,start).join("")+"…"+chars.slice(end,last+1).join("");
    }
    return "";
  };
}

// If no short substring identifies a repeated ID, show the same positions
// for all namesakes. Keep a character only if it separates a remaining tie.
function mentionID(list,choice,all=false){
  const name=wordKey(choice.name);
  const ids=Array.from(list.children,row=>mentionRows.get(row))
    .filter(peer=>all||wordKey(peer.name)===name).map(peer=>peer.id);
  if(ids.length<2)return;
  let count=1,part="",keys=ids.map(()=>"");
  for(let i=0;i<choice.id.length;i++){
    // A shorter ID contributes no more characters once it ends.
    const next=keys.map((key,j)=>key+ids[j].charAt(i)),groups=new Set(next).size;
    if(groups===count){
      if(part&&!part.endsWith("…"))part+="…";
    }else{
      part+=choice.id[i];count=groups;keys=next;
    }
  }
  if(part)return "ID "+part;
}

// Treat the words of a compound surname like other name parts. Keep
// the matched word intact, along with any ID used to resolve a tie.
function mentionParts(row,prefix){
  const choice=mentionRows.get(row),words=[];
  let match;
  for(const word of mentionWords(row)){
    if(match===undefined&&wordKey(word).startsWith(prefix)){
      match=words.length;
      words.push(word);
    }else{
      const parts=nameSegments&&word!==choice.id&&/\p{P}/u.test(word)&&
        [...nameSegments.segment(word)].filter(s=>s.isWordLike).map(s=>s.segment);
      if(parts?.length>1)words.push(...parts);
      else words.push(word);
    }
  }
  return {words,match:match??0};
}

// Compare words in order from the end. Two people may have both
// surnames in common but use them in a different order.
function mentionDetail(list,option,prefix){
  const {words,match}=mentionParts(option,prefix),title=words[match];
  const otherTitles=[],others=[];
  for(const row of list.children){
    if(row===option)continue;
    const parts=mentionParts(row,prefix);
    const keys=parts.words.map(wordKey);
    others.push(keys);otherTitles.push(keys[parts.match]);
  }
  const key=wordKey(title);
  // Different matching words already separate their groups. A surname
  // can identify one person within this group even if another uses it.
  const group=others.filter((_,i)=>otherTitles[i]===key);
  let peers=group;
  const unique=peers.length===0;
  const keys=words.map(wordKey),common=keys.slice().reverse(),frequency=new Map();
  for(const row of [keys,...group]){
    for(const word of new Set(row))frequency.set(word,(frequency.get(word)||0)+1);
    common.forEach((word,i)=>{if(row.at(-1-i)!==word)common[i]=null;});
  }
  // A unique word only helps the reader if we actually show it.
  const distinctWord=row=>row.findLastIndex(word=>word!==key&&word!=="·"&&frequency.get(word)===1);
  const distinct=distinctWord(keys);
  const detail=[];
  if(!unique&&distinct>=0)detail.push(distinct);
  else for(let i=words.length-1;i>=0&&peers.length;i--){
    if(i===match||words[i]==="·")continue;
    const same=peers.filter(peer=>peer.at(i-words.length)===wordKey(words[i]));
    if(same.length===peers.length)continue;
    detail.unshift(i);
    peers=detail.length===1?peers.filter(peer=>peer.includes(wordKey(words[i]))):same;
  }
  // When every other match has a word of its own, this one can show
  // a readable pair instead of shrinking a long list of shared names.
  if(detail.length>2&&group.every(row=>row.some(word=>word!=="·"&&frequency.get(word)===1)))detail.length=2;
  if(!detail.length&&!peers.length&&words.length>1)detail.push(match?0:words.length-1);
  // The match itself can be what distinguishes two people. Do not
  // abbreviate it to their shared prefix to make a surname fit.
  let length=Math.max(3,prefix.length),short=graphemePrefix(title,length);
  while(short!==title&&otherTitles.some(other=>other!==key&&other.startsWith(wordKey(short))))
    short=graphemePrefix(title,++length);
  // Check the words a peer can show without fitting every button into
  // the selected row. Pair the match with a unique word, otherwise
  // only differing positions. A single letter can include its neighbour.
  function repeated(text){
    const letters=s=>s.replace(/[^\p{L}\p{N}]/gu,""),shown=letters(wordKey(text));
    return others.some((row,i)=>{
      if(otherTitles[i]===key){
        const at=distinctWord(row);
        const parts=row.filter((word,j)=>word===key||(at>=0?j===at:!common[row.length-1-j]));
        if(parts.length>1&&parts.every(word=>word.length>1))row=parts;
      }
      let n=0;
      const full=letters(row.join(""));
      for(let j=0;j<full.length&&n<shown.length;j++)if(full[j]===shown[n])n++;
      return n===shown.length;
    });
  }
  return {words,match,title,short,detail,others,otherTitles,unique,repeated};
}

// A person may match on a middle name even when they're the only result.
// Keep that word and the parts that tell the choices apart in view.
function revealMention(list,option,query,reading=false){
  if(!option)return;
  const label=option.lastChild,height=list.clientHeight,range=new Range();
  range.selectNodeContents(label);
  const prior=option.firstElementChild;
  const top=list.getBoundingClientRect().top+list.clientTop;
  if(!height||range.getBoundingClientRect().height<=height+.5){
    prior?.remove();
    const rect=range.getBoundingClientRect();
    if(height&&!reading&&(rect.top<top-.5||rect.bottom>top+height+.5))
      list.scrollTop+=Math.round(rect.top-top+(rect.height-height)/2);
    return;
  }
  if(reading){
    // A reader can be further down the name or browsing other options.
    const rect=(prior||option).getBoundingClientRect();
    // Zoom can snap a previously short name to the middle before the
    // first preview is measured. Paging disables snapping explicitly.
    const snapped=!prior&&rect.top<top&&rect.bottom>top+height&&getComputedStyle(list).scrollSnapType!=="none";
    if(!snapped&&(rect.bottom<=top||rect.top<top-1||rect.top>=top+height))return;
  }
  // A tall row cannot snap to its center and show its beginning too.
  // Disable snapping even if a preview won't fit.
  if(getComputedStyle(list).scrollSnapType!=="none")list.style.scrollSnapType="none";
  const prefix=wordKey(query).split(" ")[0];
  if(list.childElementCount===1&&!mentionParts(option,prefix).match){prior?.remove();return;}
  const preview=prior||node("span","mention-preview");
  preview.ariaHidden="true";preview.dir="auto";
  if(!prior)option.prepend(preview);
  if(!fitMention(list,option,prefix,preview,height)){
    preview.remove();
    const first=range.getClientRects()[0];
    if(first&&!reading)list.scrollTop+=Math.floor(first.top-top);
    return;
  }
  preview.style.setProperty("--mention-center",height/2+"px");
  const rect=preview.getBoundingClientRect();
  list.scrollTop+=Math.round(rect.top-top+(rect.height-height)/2);
}
function fitMention(list,option,prefix,preview,height){
  const {words,match,title,short,detail,others,otherTitles,unique,repeated}=mentionDetail(list,option,prefix);
  const positions=[...detail,match].sort((a,b)=>a-b);
  function fits(word,parts,compact=false){
    const text=positions.map((i,n)=>{
      const gap=n===0?"":positions[n-1]===i-1?" ":compact?"…":" … ";
      return gap+(i===match?word:parts[detail.indexOf(i)]);
    }).join("").replace(/…{2,}/g,"…");
    return measure(text,compact);
  }
  function measure(text,compact=false){
    preview.classList.remove("wrapped");
    preview.textContent="@"+text;
    if(preview.scrollWidth<=preview.clientWidth)return true;
    // Keep complete words on multiple lines when there is room.
    // Keep the whole preview inside the list, including rounding slack.
    preview.classList.add("wrapped");
    if(compact)preview.textContent="@"+text.replace(/…(?=\S)/gu,"… ");
    if(preview.scrollWidth<=preview.clientWidth&&preview.getBoundingClientRect().height+1<=height)return true;
    preview.classList.remove("wrapped");
    if(!compact)return false;
    // Keep more of the actual name before abbreviating two surnames.
    preview.textContent=text;
    return preview.scrollWidth<=preview.clientWidth;
  }
  // Measure the actual available line. When possible, keep the whole
  // matching word and abbreviate only the other parts of the name.
  const names=detail.map(i=>words[i]);
  function bestFit(limit,show){
    let low=Math.min(3,limit),high=limit+1;
    // A repeated sequence can require more than three letters to identify.
    let fits=show(low);
    while(fits===undefined&&low<limit)fits=show(++low);
    if(!fits)return false;
    while(low+1<high){
      const size=(low+high)>>1;
      if(show(size))low=size;
      else high=size;
    }
    return show(low);
  }
  function reserve(){
    const choice=mentionRows.get(option),rows=Array.from(list.children,row=>mentionRows.get(row));
    function show(phrase,before=false){
      const label=word=>before?phrase+" … "+word:word+" … "+phrase;
      return measure(label(title))||measure(label(short));
    }
    // Prefer the shortest complete phrase with its original separators.
    const pieces=mentionWords(option),at=pieces.indexOf(title);
    const peers=rows.filter(peer=>peer!==choice).map(peer=>wordKey(peer.name));
    if(!choice.marked)for(let n=1;n<pieces.length;n++){
      for(let i=pieces.length-n;i>=0;i--){
        if(i<=at&&i+n>at)continue;
        const phrase=pieces.slice(i,i+n).join(" "),key=wordKey(phrase);
        if(!peers.some(name=>name.includes(key))&&show(phrase,i<at))return true;
      }
    }
    // Otherwise keep a genuine, unambiguous part of the ID.
    const id=choice.id;
    for(let n=3;n<=id.length;n++){
      const suffix=id.slice(-n);
      if(rows.some(peer=>peer!==choice&&peer.id.endsWith(suffix)))continue;
      if(show("ID "+(n<id.length?"…":"")+suffix))return true;
      break;
    }
    const part=mentionID(list,choice,true);
    if(!part)return false;
    if(show(part))return true;
    // Break a long projection only at an actual omission.
    const text=short+" "+part,mid=Math.ceil(text.length/2);
    if(text[mid]!=="…"&&text[mid-1]!=="…")return false;
    preview.classList.add("wrapped");
    preview.textContent=text.slice(0,mid)+" "+text.slice(mid);
    return preview.scrollWidth<=preview.clientWidth&&preview.getBoundingClientRect().height+1<=height;
  }
  function present(){
    // Show the next word for context when the only difference is one letter.
    if(names.length===1&&names[0].length===1&&detail[0]+1<words.length&&detail[0]+1!==match&&
       fits(title,[names[0]+" "+words[detail[0]+1]]))return true;
    if(names.length&&fits(title,names))return true;
    if(!names.length)preview.classList.remove("wrapped");
    if(unique&&others.length){
      preview.textContent=(match?"… ":"@")+title+(match<words.length-1?" …":"");
      if(preview.scrollWidth<=preview.clientWidth)return true;
    }
    // A single long word may need both its beginning and its distinct
    // ending. Revisit the authored text if only punctuation differs.
    if(!names.length||unique&&others.length){
      const label=row=>mentionRows.get(row).label.slice(1);
      const text=unique?title:label(option);
      const peers=unique?otherTitles:[...list.children].map(row=>wordKey(label(row)));
      const different=mentionClip(text,peers);
      const initial=graphemePrefix(title,Math.max(3,prefix.length));
      if(bestFit(text.length,size=>{
        const piece=different(size);
        if(!piece)return;
        const part=piece.startsWith(initial)?piece:initial+"…"+piece;
        preview.textContent="@"+part;
        return preview.scrollWidth<=preview.clientWidth;
      }))return true;
    }
    if(!names.length)return false;
    if(fits(title,names,true)||short!==title&&fits(short,names,true))return true;
    const choice=mentionRows.get(option);
    // Prefer the distinguishing ID positions over fitting a long
    // sequence of repeated characters for every ID in the room.
    if(choice.marked&&names.length===1&&names[0]===choice.id){
      const id=mentionID(list,choice);
      if(id&&(fits(title,[id])||fits(short,[id])))return true;
    }
    // A single distinguishing word can move within a name. Its
    // abbreviation must still distinguish it in the other positions.
    const clips=detail.map(i=>mentionClip(words[i],detail.length===1&&!choice.marked?
      others.flat():others.map(row=>row.at(i-words.length))));
    const limit=Math.max(...names.map(name=>name.length));
    for(const word of new Set([title,short])){
      if(bestFit(limit,size=>{
        const parts=clips.map(clip=>clip(size));
        if(!parts.includes(""))return fits(word,parts,true);
      }))return true;
    }
    return false;
  }
  return present()&&!repeated(preview.textContent)||list.childElementCount>1&&reserve();
}
// Prepare one query per list traversal; exact IDs and blank searches
// still avoid reading or normalizing any displayed member fields.
// Unicode 16.0 post-lower casefold delta for discovery only, generated from
// Python 3.14: for c with NFKD(c)==c and category(c)[0]!="M", set
// k=c.lower(); when k.casefold()!=k, map k to k.casefold(). Keep raw
// memberSearchText for names, mentions, and other search projections.
const memberCasefoldDelta={"ß":"ss","ς":"σ","ᏸ":"Ᏸ","ᏹ":"Ᏹ","ᏺ":"Ᏺ","ᏻ":"Ᏻ","ᏼ":"Ᏼ","ᏽ":"Ᏽ","ᲀ":"в","ᲁ":"д","ᲂ":"о","ᲃ":"с","ᲄ":"т","ᲅ":"т","ᲆ":"ъ","ᲇ":"ѣ","ᲈ":"ꙋ","ꭰ":"Ꭰ","ꭱ":"Ꭱ","ꭲ":"Ꭲ","ꭳ":"Ꭳ","ꭴ":"Ꭴ","ꭵ":"Ꭵ","ꭶ":"Ꭶ","ꭷ":"Ꭷ","ꭸ":"Ꭸ","ꭹ":"Ꭹ","ꭺ":"Ꭺ","ꭻ":"Ꭻ","ꭼ":"Ꭼ","ꭽ":"Ꭽ","ꭾ":"Ꭾ","ꭿ":"Ꭿ","ꮀ":"Ꮀ","ꮁ":"Ꮁ","ꮂ":"Ꮂ","ꮃ":"Ꮃ","ꮄ":"Ꮄ","ꮅ":"Ꮅ","ꮆ":"Ꮆ","ꮇ":"Ꮇ","ꮈ":"Ꮈ","ꮉ":"Ꮉ","ꮊ":"Ꮊ","ꮋ":"Ꮋ","ꮌ":"Ꮌ","ꮍ":"Ꮍ","ꮎ":"Ꮎ","ꮏ":"Ꮏ","ꮐ":"Ꮐ","ꮑ":"Ꮑ","ꮒ":"Ꮒ","ꮓ":"Ꮓ","ꮔ":"Ꮔ","ꮕ":"Ꮕ","ꮖ":"Ꮖ","ꮗ":"Ꮗ","ꮘ":"Ꮘ","ꮙ":"Ꮙ","ꮚ":"Ꮚ","ꮛ":"Ꮛ","ꮜ":"Ꮜ","ꮝ":"Ꮝ","ꮞ":"Ꮞ","ꮟ":"Ꮟ","ꮠ":"Ꮠ","ꮡ":"Ꮡ","ꮢ":"Ꮢ","ꮣ":"Ꮣ","ꮤ":"Ꮤ","ꮥ":"Ꮥ","ꮦ":"Ꮦ","ꮧ":"Ꮧ","ꮨ":"Ꮨ","ꮩ":"Ꮩ","ꮪ":"Ꮪ","ꮫ":"Ꮫ","ꮬ":"Ꮬ","ꮭ":"Ꮭ","ꮮ":"Ꮮ","ꮯ":"Ꮯ","ꮰ":"Ꮰ","ꮱ":"Ꮱ","ꮲ":"Ꮲ","ꮳ":"Ꮳ","ꮴ":"Ꮴ","ꮵ":"Ꮵ","ꮶ":"Ꮶ","ꮷ":"Ꮷ","ꮸ":"Ꮸ","ꮹ":"Ꮹ","ꮺ":"Ꮺ","ꮻ":"Ꮻ","ꮼ":"Ꮼ","ꮽ":"Ꮽ","ꮾ":"Ꮾ","ꮿ":"Ꮿ"};
const memberCasefoldPattern=new RegExp("["+Object.keys(memberCasefoldDelta).join("")+"]","gu");
export function memberDiscoveryText(value){return memberSearchText(value).replace(memberCasefoldPattern,c=>memberCasefoldDelta[c]);}
export function memberMatcher(term){
  const query=trimUnicodeWhitespace(term);let words;
  return p=>{
    if(query===p.id||typeof term==="string"&&query==="")return true;
    const searchable=memberDiscoveryText([p.name,p.role,departmentName(p.sector)].join(" "));
    words??=trimUnicodeWhitespace(memberDiscoveryText(term)).split(/\p{White_Space}+/u);
    return words.every(word=>searchable.includes(word));
  };
}
export function matchesMember(p,term){return memberMatcher(term)(p);}

// Keep the first eight display matches without sorting or materializing the
// roster. Exact IDs retain priority, even if they appear late in the list.
function memberOptions(people,term){
  const exact=[],ordinary=[],lower=term.toLowerCase();let match;
  for(const person of people){
    if(person.id===term){exact.push(person);if(exact.length===8)break;}
    else if(ordinary.length<8&&(person.id.toLowerCase().includes(lower)||(match??=memberMatcher(term))(person)))ordinary.push(person);
  }
  return [...exact,...ordinary].slice(0,8);
}

// Shared current Studio member selector. Callers supply only the locally
// authorized roster; picking changes the exact input, never grants access.
const memberFields=new WeakMap();
function reportMemberError(event){
  // The browser reports the first uncanceled invalid control. When that
  // would be a member, show its error inline so the popup cannot cover
  // the matches, and keep later controls from stealing the same attempt.
  const input=event.target;
  const first=input.form?.querySelector("input:invalid,select:invalid,textarea:invalid")||input;
  if(!memberFields.has(first))return;
  event.preventDefault();
  if(input!==first)return;
  input.setAttribute("aria-invalid","true");refreshMemberLookup(input);input.focus();
}
export function memberLookup(input,members){
  const selected=node("div","ap-member-selected");selected.id="app-member-"+crypto.randomUUID();selected.hidden=true;
  selected.setAttribute("role","status");input.setAttribute("aria-describedby",selected.id);
  const list=node("div","ap-member-options");list.id="app-members-"+crypto.randomUUID();list.hidden=true;
  list.setAttribute("role","listbox");list.ariaLabel="Matching members";
  input.setAttribute("role","combobox");input.setAttribute("aria-autocomplete","list");
  input.setAttribute("aria-controls",list.id);input.setAttribute("aria-expanded","false");
  input.placeholder="Name, role or member ID";
  let options=[],index=-1,shown,selectedProjection;
  const people=()=>members()??null;
  const validate=()=>{
    const value=input.value,roster=people(),person=roster?.get(value);
    // The exact value remains in the native input, whose long ID can be
    // clipped. Keep the same current roster disambiguation in the wrapping
    // selected status after the option list closes.
    selectedProjection=person?projectMemberLabels(roster.values(),selectedProjection):null;
    input.setCustomValidity(value&&!person?"Choose a current member from the matches.":"");
    if(input.validity.valid)input.removeAttribute("aria-invalid");
    const error=input.hasAttribute("aria-invalid")?input.validationMessage:"";
    selected.classList.toggle("invalid",!!error);
    const label=error||(person?line("Selected",memberDisplayName(person.name),
      selectedProjection.labels.get(person.id)||memberRole(person)):"");
    if(selected.textContent!==label)selected.textContent=label;
    selected.hidden=!label;
    return input.validity.valid;
  };
  (input.form||input.closest("fieldset")||input).addEventListener("invalid",reportMemberError,true);
  function close(){
    list.hidden=true;input.setAttribute("aria-expanded","false");
    input.removeAttribute("aria-activedescendant");index=-1;
  }
  function fitPopup(){
    // Fit the same bounded list to its actual ancestor scrollport (which
    // can be shorter than the visual viewport or the default CSS maximum).
    const clip=elementPlacement(list)?.clip;
    if(clip&&clip.bottom>clip.top)
      list.style.setProperty("--member-viewport",Math.floor(clip.bottom-clip.top)+"px");
  }
  function highlight(next){
    fitPopup();index=next;
    options.forEach((option,i)=>option.setAttribute("aria-selected",String(i===index)));
    if(index>=0){
      input.setAttribute("aria-activedescendant",options[index].id);
      options[index].scrollIntoView({block:"nearest"});
    }
  }
  function select(person){
    // Do not rebind an old result to another member, even with the same name.
    if(input.matches(":disabled")){close();return;}
    if(!people()?.has(person.id)){show();validate();return;}
    input.value=person.id;input.dispatchEvent(new Event("input",{bubbles:true}));close();validate();
  }
  function show(keep=false){
    if(input.matches(":disabled")){close();return;}
    const previous=keep&&options[index]?.dataset.member;
    const roster=people(),term=trimUnicodeWhitespace(input.value);
    const matches=memberOptions(roster?.values()||[],term);
    const signature=JSON.stringify([!!roster,matches.map(person=>[person.id,person.name,memberRole(person)])]);
    if(keep&&shown===signature)return;
    shown=signature;
    options=matches.map((person,i)=>{
      const option=node("div","ap-member-option");
      option.append(setMemberName(node("strong"),person.name),node("span","",line(memberRole(person),person.id)));
      option.dataset.member=person.id;
      option.id=list.id+"-"+i;option.setAttribute("role","option");option.setAttribute("aria-selected","false");
      // Keep focus in the field on mouse down. Canceling the touch pointer
      // itself can suppress the click that confirms the choice in WebKit.
      option.onmousedown=e=>e.preventDefault();option.onclick=()=>select(person);
      return option;
    });
    list.replaceChildren(...(options.length?options:[node("p","ap-hint",!roster?"Loading members…":"No matching members.")]));
    list.hidden=false;fitPopup();input.setAttribute("aria-expanded","true");
    input.removeAttribute("aria-activedescendant");index=-1;
    const current=previous?options.findIndex(option=>option.dataset.member===previous):-1;
    if(current>=0)highlight(current);
  }
  list.addEventListener("wheel",fitPopup,{passive:true});
  list.addEventListener("touchstart",fitPopup,{passive:true});
  input.addEventListener("focus",()=>{validate();show();});input.addEventListener("blur",close);
  input.addEventListener("input",()=>{
    input.removeAttribute("aria-invalid");validate();
    if(document.activeElement===input)show();
  });
  function revealField(){
    // Keyboard traversal can scroll the focused field away while bringing an
    // option into view. Only an explicit keyboard close owns its return.
    const placement=elementPlacement(input);
    if(list.hidden&&document.activeElement===input&&!input.matches(":disabled")&&placement&&!placement.full)
      input.scrollIntoView({block:"nearest",inline:"nearest"});
  }
  input.addEventListener("keydown",e=>{
    // IME navigation/confirmation belongs to the composing input, never
    // to the member suggestion list (including legacy keyCode 229).
    if(e.defaultPrevented||e.isComposing||e.keyCode===229)return;
    if(e.key==="Escape"&&!list.hidden){e.preventDefault();e.stopPropagation();close();revealField();}
    else if(e.key==="ArrowDown"||e.key==="ArrowUp"){
      // Modified arrows belong to native input editing, not member choice.
      if(e.shiftKey||e.ctrlKey||e.altKey||e.metaKey){if(!list.hidden)close();return;}
      e.preventDefault();if(list.hidden)show();
      if(options.length)highlight(index<0?(e.key==="ArrowDown"?0:options.length-1):
        (index+(e.key==="ArrowDown"?1:-1)+options.length)%options.length);
    }else if((e.key==="PageDown"||e.key==="PageUp")&&!list.hidden){
      if(e.shiftKey||e.ctrlKey||e.altKey||e.metaKey){close();return;}
      // A single wrapped result may be taller than the popup; read it
      // without changing the highlighted member or sending the form.
      e.preventDefault();fitPopup();list.scrollIntoView({block:"nearest",inline:"nearest"});
      const option=options[index],label=option?.getBoundingClientRect().height>list.clientHeight?{
        getClientRects:()=>[...option.children].flatMap(child=>{
          const range=new Range();range.selectNodeContents(child);return [...range.getClientRects()];
        }).filter(rect=>rect.width&&rect.height)
      }:null;
      pageListOption(list,option,e.key==="PageDown"?1:-1,label);
    }else if(e.key==="Enter"&&!e.defaultPrevented&&!list.hidden&&index>=0){
      e.preventDefault();options[index].click();revealField();
    }
  });
  memberFields.set(input,()=>{validate();if(!list.hidden&&document.activeElement===input)show(true);});
  return {list,selected,validate};
}
export function refreshMemberLookup(input){memberFields.get(input)?.();}

export function node(tag, cls, value) {
  const item=document.createElement(tag);
  if(cls) item.className=cls;
  if(value != null) item.textContent=value;
  return item;
}

// Native buttons suppress selection in some engines. Keep one keyboard
// stop for the whole row and use the shared Enter/Space handling above.
export function selectableButton(control,activate){
  control.setAttribute("role","button");
  control.tabIndex=0;
  // A press inside selected text can leave the old range intact. Only
  // selecting new text consumes the click, regardless of pointer travel.
  const selected=()=>{
    const s=document.getSelection();
    if(s?.rangeCount&&!s.isCollapsed&&(control.contains(s.anchorNode)||control.contains(s.focusNode)))
      return s.getRangeAt(0);
  };
  let pressed;
  control.onpointerdown=()=>{pressed=selected()?.cloneRange();};
  control.onclick=event=>{
    if(!control.isConnected)return;
    const range=event.detail&&selected();
    if(range&&(!pressed||range.compareBoundaryPoints(Range.START_TO_START,pressed)||
                         range.compareBoundaryPoints(Range.END_TO_END,pressed)))return;
    return activate(event);
  };
  return control;
}

// Presentation only: callers supply labels, data and already-authorized handlers.
export function button(label,run,cls=""){
  const b=node("button",cls,label);b.type="button";b.onclick=run;
  return b;
}
export function pathIcon(d){
  const ns="http://www.w3.org/2000/svg",svg=document.createElementNS(ns,"svg"),path=document.createElementNS(ns,"path");
  svg.setAttribute("viewBox","0 0 24 24");svg.setAttribute("aria-hidden","true");
  path.setAttribute("d",d);svg.append(path);return svg;
}
export const line=(...items)=>items.filter(Boolean).join(" · ");
export const countLabel=(n,noun)=>n+" "+noun+(n===1?"":"s");
export const operatorGroupEvidence=(checks,uses)=>"Other operator groups: "+checks+" checked · "+uses+" used";
export const localTimestamp=seconds=>new Date(seconds*1000).toLocaleString();
// Share lazy native short-time and short-date formatting for one synchronous reader draw.
export function shortTimeFormatter(){
  const options={hour:"numeric",minute:"2-digit"};
  let clock,day;
  const current=()=>clock??=new Intl.DateTimeFormat([],options);
  const format=date=>Number.isFinite(date.getTime())?current().format(date):date.toLocaleTimeString([],options);
  // Retained rows share the same locale, calendar, hour cycle and zone
  // as a newly drawn row. The current DST offset is not a format change.
  format.key=()=>JSON.stringify(current().resolvedOptions());
  const dayOptions={month:"short",day:"numeric"};
  format.day=date=>Number.isFinite(date.getTime())?(day??=new Intl.DateTimeFormat([],dayOptions)).format(date):date.toLocaleDateString([],dayOptions);
  return format;
}
export const calendarDate=(seconds,utc=false)=>seconds?new Date(seconds*1000).toLocaleDateString(undefined,{
  month:"short",day:"numeric",year:"numeric",timeZone:utc?"UTC":undefined}):"";
export const labelPair=(title,subtitle)=>[node("strong","",title),node("small","",subtitle)];
export function facts(rows,cls="learn-facts"){
  const list=node("dl",cls);
  for(const [name,value] of rows)if(value!=null&&value!==""){
    const detail=node("dd");
    if(globalThis.Node&&value instanceof Node)detail.append(value);else detail.textContent=value;
    list.append(node("dt","",name),detail);
  }
  return list;
}

export function waitTime(seconds){
  const s=Math.max(0,Math.floor(seconds));
  if(s<60)return s+"s";
  if(s<3600)return Math.floor(s/60)+"m"+(s%60?" "+s%60+"s":"");
  const h=Math.floor(s/3600),m=Math.floor(s%3600/60);
  return (h>=24?Math.floor(h/24)+"d ":"")+h%24+"h"+(m?" "+m+"m":"");
}

// Retain the existing display budget without cutting a translated character,
// accent or emoji in half. Older browsers still never split a surrogate pair.
export function graphemeBudget(text,limit){
  if(text.length<=limit)return text;
  const segments=displaySegmenter?displaySegmenter.segment(text):text;
  let end=0;
  for(const part of segments){
    const piece=typeof part==="string"?part:part.segment;
    if(end+piece.length>limit)break;
    end+=piece.length;
  }
  return text.slice(0,end);
}
function citationTitle(value){
  return graphemeBudget(typeof value==="string"?value.trim():"",140);
}
// Keep normalization independent of creating the visible citation, so a
// current read can compare its exact destination before allocating DOM.
export function citationURL(raw){
  if(typeof raw!=="string"||raw.length>2048||!/^https?:\/\//i.test(raw))return;
  try{
    const url=new URL(raw);
    if(url.username||url.password)return;
    return url;
  }catch{return;}
}
export function citation(raw,title=""){
  const url=citationURL(raw);
  if(!url)return;
  try{
    const shown=citationTitle(title),label=shown?shown+" · "+url.host:raw;
    const a=node("a","citation",label);
    a.href=url.href;a.target="_blank";a.rel="noopener noreferrer";
    return a;
  }catch{return;}
}

function linkEnd(text,start,wrapper){
  const pairs={")":"(","]":"[","}":"{","）":"（","］":"［","｝":"｛","】":"【","」":"「","』":"『","》":"《","〉":"〈"};
  const openers=Object.values(pairs),depth={};
  // Pair brackets in reading order. A literal closer earlier in the path
  // must not unpair a later suffix.
  let end=start,cut=start,boundary;
  for(;end<text.length&&!/[\s\u0085<>"\x60]/.test(text[end]);end++){
    const c=text[end],open=pairs[c];
    if(openers.includes(c)){
      if(boundary!==undefined&&/^https?:\/\//i.test(text.slice(end+1,end+9)))break;
      depth[c]=(depth[c]||0)+1;
    }else if(open){
      if(!depth[open]){
        if(open===wrapper){
          boundary=cut;
          if(!"/?#".includes(text[end+1]))break;
        }
        continue;
      }
      depth[open]--;
    }else if(/[.,!?:;’”»'。，、！？،؛؟۔]/u.test(c))continue;
    cut=end+1;
  }
  return text.slice(start,wrapper==="<"&&text[end]===">"?end:(boundary??cut));
}

export function answerWithSources(answer){
  const value=node("p","answer"),documents=[];
  let offset=0;
  // Same ASCII scheme-prefix boundary as the Shared Links reader. A URL
  // may directly follow a word in multilingual prose, but not another scheme.
  const links=/(^|[^A-Za-z0-9_+.-])https?:\/\//gi;
  let match;
  while((match=links.exec(answer))){
    const start=match.index+match[1].length;
    const raw=linkEnd(answer,start,match[1]);
    links.lastIndex=start+raw.length;
    // Preserve the Shared Links reader's literal spelling checks before
    // URL construction can normalize a different raw destination.
    const authority=raw.match(/^https?:\/\/([^/?#]+)/i)?.[1];
    const a=authority&&!/[\\\p{Cc}\p{Cf}\p{Cs}]/u.test(raw)&&!/[%@]/.test(authority)&&!/:0+$/.test(authority)?citation(raw):null;
    if(a){
      let prefix=answer.slice(offset,start);
      offset=start+raw.length;
      // Render a copied document line by filename. Other URLs keep their
      // literal destinations visible, including lookalikes and external links.
      if(match[1]==="("&&answer[offset]===")"&&raw.startsWith(globalThis.location?.origin+"/#chat=")&&
          parseChatLink(a.hash)?.slot!==undefined){
        const label=prefix.match(/(?:^|\n)\[((?:[^\[\]\\\r\n]|\\[\\[\]*_\x60<>@])+)\]\($/u);
        if(label&&(!answer[offset+1]||/[\r\n]/.test(answer[offset+1]))){
          prefix=prefix.slice(0,-label[1].length-3);
          a.textContent=label[1].replace(/\\(.)/gu,"$1");
          a.classList.add("document-link");
          a.title=raw;
          documents.push({id:raw,link:a});
          offset++;
        }
      }
      value.append(prefix,a);
    }
  }
  value.append(answer.slice(offset));
  // As in Shared Links, distinguish destinations, including files copied
  // from different messages that happen to share the same attachment slot.
  if(documents.length>1){
    let ordinal=0;
    const marks=identitySuffixes(documents,d=>d.link.textContent,()=>"Link "+(++ordinal));
    for(const {id,link} of documents)if(marks.has(id))link.append(" · ",node("bdi","",marks.get(id)));
  }
  return value;
}
