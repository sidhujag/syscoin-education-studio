import { paintPortrait } from "./portraits.js";
import { buttonAction, $, countLabel, node, text, statusText, button, answerWithSources, memberRole, memberIdentity, memberDisplayName, setMemberName, memberSearchText, mentionChoices, mentionButton, mentionPreview, channelTitle, channelPrefix, avatarInitials, avatarHue, graphemeBudget, rememberPosition, pageListOption, elementPlacement, watchReaderScroll, pathIcon, shortTimeFormatter, trimUnicodeWhitespace } from "./ui.js";
import { mediaDraft, mediaViewer, isDocument, attachmentCaption } from "./media.js";
import { displayPosts, editable, messageAt, revision } from "./message-edits.js";

// A quote keeps the displayed filename, but its only destination is the source message.
export function quoteText(body){
  return body?.includes("://")?answerWithSources(body).textContent:body;
}

// This belongs to the appointment, including independent workers whose
// private voice and memory settings are controlled by their own operator.
export function roleGuidance(api,member){
  const panel=$("member-guidance"),field=$("role-brief"),save=$("role-save");
  const undo=$("role-reset"),keep=$("role-keep"),compare=$("role-conflict");
  const note=$("role-note"),draftHint=$("role-draft-error"),pane=$("person-more"),summary=panel.querySelector(":scope > summary");
  note.tabIndex=-1;
  let saved=null,pending=null,uncertain=null,conflict=false,parked=null;
  note.onblur=()=>{parked=null;};
  const visible=el=>{
    const r=el.getBoundingClientRect(),p=pane.getBoundingClientRect();
    return r.height>0&&r.top>=Math.max(0,p.top+pane.clientTop)&&r.bottom<=Math.min(innerHeight,p.top+pane.clientTop+pane.clientHeight);
  };
  function focusOn(target,reveal){
    target.focus({preventScroll:true});
    if(reveal&&document.activeElement===target)target.scrollIntoView({block:"nearest",behavior:"instant"});
  }
  const valid=row=>row&&row.member===member()&&row.member&&typeof row.assignment==="string"&&
    !!row.assignment&&Number.isSafeInteger(row.revision)&&row.revision>=0&&typeof row.text==="string";
  const draftText=()=>trimUnicodeWhitespace(field.value);
  const draftError=body=>/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\uD800-\uDFFF]/u.test(field.value)?
    "Use plain text for role guidance.":[...body].length>800?"Use up to 800 characters for role guidance.":"";
  const editing=()=>!!saved&&!!(pending||uncertain||conflict||draftText()!==saved.text);
  function controls(message=""){
    const focused=document.activeElement,onSave=focused===save,park=!!pending&&onSave;
    const enter=(onSave||focused===undo||focused===keep)&&visible(focused);
    const returnFocus=!pending&&parked&&focused===note;
    // Compare before changing the layout, not after the browser anchors it.
    const reveal=returnFocus&&parked.reveal&&Math.abs(pane.scrollTop-parked.scroll)<2;
    const body=draftText(),error=draftError(body);
    field.setCustomValidity(error);
    if(error)field.setAttribute("aria-invalid","true");else field.removeAttribute("aria-invalid");
    field.setAttribute("aria-describedby",error?"role-hint role-draft-error":"role-hint");
    statusText(draftHint,error);draftHint.hidden=!error;
    save.disabled=!!pending||conflict||!editing()||!!error;
    save.textContent=saved?.text&&!body?"Clear guidance":"Save guidance";
    undo.hidden=!!pending||!editing();
    compare.hidden=!conflict;
    text("role-current",conflict?saved.text||"No saved guidance.":"");
    text("role-note",pending?"Saving…":message);
    if(park){
      // A disabled Save cannot retain the keyboard. Park on the actual
      // pending status, then return only while that focus is still owned.
      focusOn(note,enter);
      if(document.activeElement===note)parked={scroll:pane.scrollTop,reveal:enter};
    }else if(!pending&&parked){
      parked=null;
      if(returnFocus&&panel.open&&!panel.hidden)focusOn(save.disabled?field:save,reveal);
    }else if((onSave&&save.disabled||focused===undo&&undo.hidden||focused===keep&&compare.hidden)&&
       panel.open&&!panel.hidden&&[focused,document.body].includes(document.activeElement)){
      // A confirmed read or an explicit draft choice can remove a focused
      // action. Return to the current editable guidance, not a new action.
      focusOn(field,enter);
    }
  }
  function reset(){
    parked=null;saved=pending=uncertain=null;
    conflict=false;field.value="";
    panel.hidden=true;panel.open=false;
    controls();
  }
  function draw(row,receipt=null){
    if(!valid(row)){
      const focused=document.activeElement,owned=saved&&saved.member===member()&&panel.contains(focused);
      reset();
      // Withdrawal must erase the old scope, including its focused editor.
      // The same current profile retains a safe navigation control.
      if(owned&&[focused,document.body].includes(document.activeElement))focusOn($("side-close"),false);
      return;
    }
    if(saved&&row.revision<saved.revision)return;
    const changed=saved&&row.assignment!==saved.assignment;
    if(!saved||changed){
      const focused=document.activeElement,owned=changed&&panel.contains(focused),reveal=owned&&visible(focused);
      reset();panel.hidden=false;
      saved=row;field.value=row.text;
      controls(changed?"Assignment changed. Check the new role before editing.":"");
      if(owned)focusOn(summary,reveal);
      return;
    }
    // An unchanged explicit Save can be acknowledged without a revision bump.
    // Equal-revision passive reads still cannot settle a pending write.
    if(row.revision===saved.revision&&!(receipt&&receipt===pending&&
      row.text===saved.text&&row.text===receipt.text))return;
    const sent=pending||uncertain;
    const confirmed=sent&&sent.text===row.text;
    const dirty=editing()&&draftText()!==row.text;
    saved=row;pending=uncertain=null;
    conflict=dirty&&!confirmed;
    if(!dirty&&field.value!==row.text&&(!confirmed||document.activeElement!==field))field.value=row.text;
    controls(conflict?"Changed elsewhere. Compare the two versions.":
      confirmed?(dirty?"Earlier draft saved.":row.text?"Saved.":"Guidance cleared."):"Updated elsewhere.");
  }
  field.oninput=()=>controls(conflict?"Compare the two versions before saving.":"");
  undo.onclick=()=>{
    if(!saved||pending)return;
    field.value=saved.text;uncertain=null;conflict=false;controls();
  };
  keep.onclick=()=>{if(conflict){conflict=false;controls("Draft kept. Save to replace the current guidance.");}};
  save.onclick=async()=>{
    if(!saved||saved.member!==member()||!panel.open||panel.hidden||save.disabled)return;
    const body=draftText();if(draftError(body)){controls();return;}
    const request=pending={...saved,text:body};
    uncertain=null;controls();
    try{
      const {role_brief:row}=await api("role-brief",request);
      if(pending!==request||member()!==request.member)return;
      if(!valid(row)||row.assignment!==saved.assignment||row.text!==request.text||
        row.revision<saved.revision||row.revision===saved.revision&&row.text!==saved.text)throw Error();
      draw(row,request);
    }catch(error){
      if(pending!==request||member()!==request.member)return;
      pending=null;
      if(error.status===400){controls("Use plain work guidance without private details.");return;}
      // A fresh conversation read can still confirm a lost response. Only
      // another explicit save can write, always against the displayed revision.
      uncertain=request;
      controls(error.status===409?"Assignment or guidance changed. Check the next update.":
        "Save unconfirmed. Your draft is here.");
    }
  };
  return {draw,reset,editing};
}

function sender(article,id,name){
  const face=node("span","post-face");
  face.ariaHidden="true";
  face.dataset.hue=avatarHue(id);
  face.dataset.author=id;
  face.dataset.initials=avatarInitials(name||"?");
  article.classList.add("message-post");
  article.append(face);
}

function linkPreview(body){
  const link=body.querySelector("a.citation:not(.document-link)");
  if(!link)return;
  const url=new URL(link.href),card=link.cloneNode(false);
  card.className="link-card";
  let path=url.pathname.split("/").filter(Boolean).at(-1)||"";
  try{path=decodeURIComponent(path).replace(/[-_]+/g," ");}catch{}
  card.append(node("strong","",url.host+" ↗"));
  if(path)card.append(node("small","",graphemeBudget(path,90)));
  return card;
}

const liveDelivery=new Map([
  ["pending","Waiting for Live"],["received","Received by Live"],
  ["unconfirmed","Live delivery unconfirmed"],["missed","Didn’t reach Live"]
]);

const taskDelivery={queued:"Queued",sending:"Sending",accepted:"Received by session",
  missed:"Finished before delivery",cancelled:"Cancelled",declined:"Update declined",
  unconfirmed:"Delivery unconfirmed"};

function deliveryLabel(receipt) {
  return receipt?" · Task #"+receipt.task+" · "+(taskDelivery[receipt.status]||"Checking delivery"):"";
}

function describePostTime(stamp,time,direction){
  const title=time.toLocaleString(),label=title+deliveryLabel(direction);
  if(stamp.title!==title)stamp.title=title;
  if(stamp.ariaLabel!==label)stamp.ariaLabel=label;
}

// Keep the original instant, media and message controls when only the
// reader's local clock changes. A routed message keeps its delivery label.
export function refreshPostTime(article,item,list,shortTime){
  const stamp=article.querySelector(".message-byline > time");
  if(!stamp?.dateTime)return;
  const time=new Date(stamp.dateTime),direction=item.direction||list.directions?.[item.id];
  statusText(stamp,shortTime(time)+deliveryLabel(direction));
  describePostTime(stamp,time,direction);
}

// Native textarea lines aren't exposed to Range. Lay out the text at the
// saved or current width without touching the selection or undo history.
function measureDraft(value,style,visit){
  const lines=node("div");
  Object.assign(lines.style,{position:"fixed",inset:"0 auto auto 0",visibility:"hidden",...style});
  lines.textContent=value;
  document.body.append(lines);
  try{
    const range=document.createRange();
    return visit(pos=>{
      range.setStart(lines.firstChild,pos);
      range.setEnd(lines.firstChild,pos+1);
      const rect=range.getBoundingClientRect();
      return rect.y+rect.height/2;
    });
  }finally{lines.remove();}
}

export function draftReader(input,{reveal,port=input}={}){
  let layout,reading,top,tabEntry,editScroll=false;
  // A page key can keep scrolling past the next edit. The edit can
  // itself emit scrollend before the keyboard animation finishes.
  let pageKey,following,navigation;
  function stopFollowing(){
    navigation=pageKey=null;following?.close();following=null;
  }
  function followCaret(move){
    if(navigation!==move||move.defaultPrevented||document.activeElement!==input)return;
    reading=null;
    if(input.scrollHeight>input.clientHeight)fit();
    reveal?.();
  }
  input.addEventListener("keydown",e=>{
    if(!e.isTrusted||e.isComposing)return;
    if(["PageUp","PageDown","Home","End"].includes(e.key)){
      stopFollowing();
      if(input.scrollHeight>input.clientHeight)pageKey=e;
    }
    // A native caret can be visible while its line is clipped. Fit that
    // line after the move. A newer scroll takes precedence, even if the
    // reader is still holding the key.
    if(!["Home","End","ArrowUp","ArrowDown","ArrowLeft","ArrowRight"].includes(e.key))return;
    navigation=e;
    requestAnimationFrame(()=>followCaret(e));
  });
  // WebKit can finish scrolling the native caret after the first paint.
  // Only finish the same move. A wheel, pointer or edit ends its ownership.
  input.addEventListener("keyup",e=>{
    if(!e.isTrusted||e.isComposing||navigation?.key!==e.key)return;
    followCaret(navigation);
    navigation=null;
  });
  port.addEventListener("wheel",stopFollowing,{passive:true});
  input.addEventListener("blur",stopFollowing);
  port.addEventListener("pointerdown",stopFollowing);
  input.addEventListener("scrollend",()=>{
    if(!following)return;
    if(following.focused()||document.activeElement!==input)return stopFollowing();
    reading=null;fit();
  });
  const activeEnd=()=>input.selectionDirection==="backward"?input.selectionStart:input.selectionEnd;
  function changed(){
    return !layout||layout.width!==input.clientWidth||layout.height!==input.clientHeight||
      layout.total!==input.scrollHeight||layout.style.fontSize!==getComputedStyle(input).fontSize;
  }
  function remember(){
    const current=getComputedStyle(input),width=input.clientWidth;
    // Preserve fractional widths while excluding any native scrollbar.
    const style={width:input.offsetWidth===width?current.width:width+"px"};
    for(const key of ["padding","fontFamily","fontWeight","fontSize","fontStyle","lineHeight","letterSpacing",
      "wordSpacing","whiteSpace","overflowWrap","wordBreak","tabSize","direction"])style[key]=current[key];
    layout={width,height:input.clientHeight,total:input.scrollHeight,style,
      line:parseFloat(current.lineHeight),pad:parseFloat(current.paddingTop),bottom:parseFloat(current.paddingBottom)};
    top=input.scrollTop;
  }
  // Ignore native clamping during reflow and our own scroll restoration.
  function scrolled(){
    editScroll=false;
    if(top===input.scrollTop||!input.value||changed())return;
    top=input.scrollTop;
    reading={end:activeEnd(),length:input.value.length,top};
  }
  input.addEventListener("scroll",scrolled);
  function center(pos,at){
    if(!pos)return layout.pad+layout.line/2;
    if(pos===input.value.length)return layout.total-layout.bottom-layout.line/2;
    return at?at(pos):measureDraft(input.value,layout.style,measure=>measure(pos));
  }
  function anchor(){
    const {end,top}=reading,{line,height,style}=layout;
    // Resolve the first readable line only on reflow, never on each wheel
    // or touch event. Follow the same character through subsequent rewraps.
    return measureDraft(input.value,style,at=>{
      const caret=center(end,at);
      if(caret>=top&&caret<=top+height)return null;
      const target=top+Math.min(line/2,(height-line)/2);
      let lo=0,hi=input.value.length;
      while(lo<hi){
        const mid=Math.floor((lo+hi)/2);
        if(at(mid)<target)lo=mid+1;
        else hi=mid;
      }
      return {...reading,pos:lo,offset:center(lo,at)-layout.pad-top};
    });
  }
  function fit(){
    if(!input.value)return reset();
    if(!input.clientHeight)return;
    const end=activeEnd();
    if(reading&&(reading.end!==end||reading.length!==input.value.length))reading=null;
    if(reading&&reading.pos===undefined)reading=anchor();
    remember();
    const {height,total,line,pad,bottom}=layout;
    if(total<=height+1)return;
    const y=center(reading?reading.pos:end);
    if(reading){
      const offset=Math.max(line/2,Math.min(reading.offset+pad,height-line/2));
      input.scrollTop=Math.round(y-offset);
    }else if(y<pad+line)input.scrollTop=0;
    else if(y>total-bottom-line)input.scrollTop=total-height;
    else if(y-line/2<top||y+line/2>top+height)input.scrollTop=Math.round(y-height/2);
    top=input.scrollTop;
  }
  function reset(){stopFollowing();reading=layout=tabEntry=null;editScroll=false;}
  // Rapid reflow can restore the dimensions between observer samples
  // but leave a different scroll offset. An intentional scroll updates top.
  function resize(){
    // A delayed viewport notification can precede the edit's scroll
    // event. Don't undo a newer reading position in the same layout.
    if(!layout||!changed()&&(top===input.scrollTop||editScroll))return;
    editScroll=false;
    const clamped=input.scrollTop<Math.min(top,input.scrollHeight-input.clientHeight);
    fit();
    return clamped;
  }
  function edit(){
    navigation=null;
    if(pageKey&&!pageKey.defaultPrevented&&document.activeElement===input){
      following=watchComposer(input,()=>document.activeElement===input?input:null);
      pageKey=null;
    }
    // Native scrolling can precede the scroll event during an edit.
    const follow=reading||changed()||top!==input.scrollTop;
    reading=null;
    if(follow&&document.activeElement===input){
      const before=input.scrollTop;
      fit();
      if(before!==input.scrollTop)editScroll=true;
    }
  }
  // The caller restores only the same authorized draft. Keep the old
  // wrapping too, in case the window changes while access is checked.
  function park(){
    scrolled();
    const prior=layout,passage=reading,y=input.scrollTop;
    return ()=>{
      layout=prior;reading=passage;
      input.scrollTop=y;top=input.scrollTop;
      resize();
    };
  }
  // WebKit can move a textarea's selection to zero even after focusin.
  // Resume on the next turn, or before an earlier key reaches the draft.
  // Releasing a modifier before Tab must preserve the same selection.
  function keepTabSelection(panel,current){
    let usedTab=false;
    const cancel=()=>{tabEntry=null;};
    function resume(){
      const saved=tabEntry;
      cancel();
      if(saved&&document.activeElement===input&&!input.selectionEnd&&
          current()===saved.visit&&input.value===saved.value){
        input.setSelectionRange(...saved.range);
        saved.restore();
      }
    }
    panel.addEventListener("pointerdown",cancel,true);
    input.addEventListener("blur",()=>{cancel();usedTab=false;});
    input.addEventListener("keydown",resume,true);
    panel.addEventListener("keyup",e=>{if(e.key==="Tab")usedTab=false;resume();});
    panel.addEventListener("keydown",e=>{
      cancel();
      if(e.key!=="Tab")return;
      if(e.target===input){
        // A Tab that chose a mention must not also move focus to Send
        // when the key repeats after the choices close.
        if(e.repeat&&usedTab)e.preventDefault();
        usedTab=e.defaultPrevented;
        return;
      }
      if(e.defaultPrevented||!input.selectionEnd)return;
      const saved=tabEntry={visit:current(),value:input.value,restore:park(),
        range:[input.selectionStart,input.selectionEnd,input.selectionDirection]};
      setTimeout(()=>{if(tabEntry===saved)resume();});
    });
  }
  // WebKit restores the previous selection after dispatching focus.
  input.addEventListener("focus",()=>{if(!layout)remember();});
  return {resize,reset,edit,park,keepTabSelection};
}
function watchComposer(port,focused,accepts){
  return watchReaderScroll({events:port,focused,accepts,
    position:()=>port.scrollTop,limit:()=>Math.max(0,port.scrollHeight-port.clientHeight)});
}
// A draft and its surrounding history scroll independently. Honor reading
// in either one until the owner edits again or moves focus.
export function trackDraft(input,pane,send,review){
  const section=input.form.parentElement;
  const draft=draftReader(input);
  // A picker or the conversation may temporarily own keyboard focus.
  // Keep the draft's reading position independent of the outer pane.
  new ResizeObserver(draft.resize).observe(input);
  let target,outer,frame;
  const focused=()=>document.activeElement===target?target:null;
  function reveal(field=target||input){
    // Dialogs may return focus without scrolling. Measure the outer pane,
    // since a thumbnail strip can be exactly as tall as its buttons.
    const box=elementPlacement(field.form||field);
    if(!box||!field.getClientRects().length)return;
    const {clip}=box,room=clip.bottom-clip.top;
    let {top,bottom}=field.getBoundingClientRect();
    function include(el){
      if(!el||!el.getClientRects().length)return;
      const r=el.getBoundingClientRect();
      const start=Math.min(top,r.top),end=Math.max(bottom,r.bottom);
      if(end-start<=room){top=start;bottom=end;}
    }
    const refusal=section.querySelector(".file-rejection");
    // Keep the edit, Send and an active file error together before making
    // room for thumbnails. A file chooser can return to + or to the draft.
    if(field===input||field.closest(".composer-bar,#attachments")){
      include(send);
      include(input);
      const warning=section.querySelector(".mention-warning");
      if(warning&&!section.querySelector(".mention-inline")?.clientWidth){
        // A scrollport using whole pixels can round down its last step.
        const height=room+top-warning.getBoundingClientRect().top;
        warning.style.setProperty("--warning-room",Math.floor(height-1)+"px");
        include(warning);
      }
      include(refusal);
      if(refusal)include(section.querySelector("#file-warning"));
    }
    if(field===input){
      include(input.form);
      include(review);
    }
    // Leave room for the focus outline where it fits. A warning that
    // already fills the remaining space takes priority over the gap.
    const gap=field===input&&!refusal?0:Math.max(0,Math.min(5,Math.floor((room-(bottom-top))/2)));
    if(bottom-top>room||field===input&&bottom>=clip.bottom)
      pane.scrollTop+=(top+bottom-clip.top-clip.bottom)/2;
    else if(top-gap<clip.top)pane.scrollTop-=Math.ceil(clip.top-top+gap);
    else if(bottom+gap>clip.bottom)pane.scrollTop+=Math.ceil(bottom+gap-clip.bottom);
  }
  function fit(){
    frame=undefined;
    if(!focused())return stop();
    // While an emoji is being chosen the tray owns this row. A long
    // rejection below Send must not scroll the choices out of reach.
    if(target.id==="emoji"&&target.ariaExpanded==="true")return;
    if(outer.focused())return;
    const before=pane.scrollTop,reader=outer;
    reveal();
    // Rotation can restore the old position a frame after layout.
    if(pane.scrollTop!==before)requestAnimationFrame(()=>{
      if(reader===outer&&focused()&&pane.scrollTop===before&&!outer.focused())reveal();
    });
  }
  const schedule=()=>{if(outer&&frame===undefined)frame=requestAnimationFrame(fit);};
  // Reveal controls in the resized layout before paint. Waiting for a
  // later animation frame can leave the warning below the viewport.
  function fitNow(){
    if(!outer)return;
    if(frame!==undefined)cancelAnimationFrame(frame);
    fit();
  }
  function viewport(event){
    if(focused()===input)draft.resize();
    if(event.currentTarget===window)fitNow();
    else schedule();
  }
  const resize=new ResizeObserver(fitNow);
  function watch(el){
    if(document.activeElement!==el)return;
    if(target!==el)stop();
    target=el;
    if(!outer){
      // A gesture confined to the editor cannot scroll the surrounding
      // pane. A later resize can clamp the pane in that same direction.
      outer=watchComposer(pane,focused,e=>e.target!==input||getComputedStyle(input).overscrollBehaviorY==="auto");
      // Text zoom can enlarge the history or a notice above a fixed-height
      // composer, moving the buttons without resizing the input or pane.
      for(const part of [el,pane,...section.children])resize.observe(part);
      // A keyboard can open and close between two ResizeObserver samples.
      // The pane can return to its original size with its scroll reset.
      window.addEventListener("resize",viewport);
      // A quick rotation can clamp the chat scroll and return to the
      // same window size. Only the visual viewport may report the change.
      window.visualViewport?.addEventListener("resize",viewport);
    }else outer.reset();
    schedule();
  }
  function stop(){
    window.removeEventListener("resize",viewport);
    window.visualViewport?.removeEventListener("resize",viewport);
    resize.disconnect();outer?.close();outer=target=null;
    if(frame!==undefined)cancelAnimationFrame(frame);
    frame=undefined;
  }
  section.addEventListener("focusin",({target:el})=>{
    // A quote or photo can move even an empty field off screen. Follow
    // focus across the whole composer, including a restored preview button.
    if(el===input||el===review||el.matches(".discussion-status button")||
       el.form===input.form&&el.matches("button")&&!el.closest("#emoji-tray"))watch(el);
  });
  input.addEventListener("input",()=>{draft.edit();watch(input);});
  section.addEventListener("focusout",e=>{if(e.target===target)stop();});
  return {stop,reveal,schedule,fitNow,edit:draft.edit,park:draft.park,
    keepTabSelection:draft.keepTabSelection,reset(){stop();draft.reset();}};
}

// Match the server's Unicode character limit. Native maxlength clips pasted
// text before the writer can review it and counts some characters twice.
export function messageSize(value,limit=Number($("draft")?.dataset.limit||1200)){
  const trimmed=trimUnicodeWhitespace(value),left=limit-Array.from(trimmed).length;
  const invalid=/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\uD800-\uDFFF]/u.test(value);
  return {empty:!trimmed,invalid,over:left<0,hint:invalid?"Use plain text for the message.":
    left<0?"Shorten your message to "+limit.toLocaleString("en")+" characters.":
    left<100?left+(left===1?" character left":" characters left"):""};
}
const mentionName=value=>memberSearchText(value).replace(/\p{White_Space}+/gu," ");
const continuesName=text=>/^[\p{L}\p{M}\p{N}_'‘’‛ʼʻ-]/u.test(text);
// Equivalent spellings can occupy different numbers of code units. Measure
// the span in the draft and replace only a complete matching name.
function mentionSuffix(typed,rest,name){
  if(!typed)return 0;
  const full=mentionName(name);
  let end=0;
  for(const ch of rest){
    if(ch==="\n")break;
    end+=ch.length;
    if(/\p{White_Space}/u.test(ch)||continuesName(rest.slice(end)))continue;
    const candidate=mentionName(typed+rest.slice(0,end));
    if(candidate===full)return end;
    if(!full.startsWith(candidate))break;
  }
  return 0;
}
// The display token is ordinary text; only an explicitly selected span
// carries an identity. Do not infer identities from edits or pasted text.
export function mentionDraft(input,members,author){
  let slots=[],previous=input.value,edit=null;
  function clear(){slots=[];previous=input.value;edit=null;}
  function clean(){
    slots=slots.filter(t=>input.value.slice(t.start,t.end)===t.text);
  }
  function sync(){
    if(previous!==input.value){slots=[];previous=input.value;}
    clean();
  }
  function before(e){
    sync();
    edit={start:input.selectionStart,end:input.selectionEnd,type:e?.inputType};
  }
  function update(){
    if(!edit)return sync();
    const old=previous,next=input.value;
    let {start,end,type}=edit;
    edit=null;
    if(start===end&&type?.startsWith("delete")&&next.length<old.length){
      if(type.endsWith("Backward"))start=Math.max(0,start+next.length-old.length);
      else if(type.endsWith("Forward"))end=Math.min(old.length,end+old.length-next.length);
    }
    const added=next.length-old.length+(end-start),after=start+added;
    if(added<0||next.slice(0,start)!==old.slice(0,start)||next.slice(after)!==old.slice(end)){
      slots=[];
    }else{
      slots=slots.flatMap(t=>t.end<=start?[t]:t.start>=end?
        [{...t,start:t.start+after-end,end:t.end+after-end}]:[]);
    }
    previous=next;clean();
  }
  function replace(value,start,end){
    before();edit={start,end};input.setRangeText(value,start,end,"end");update();
  }
  function target(){
    const end=input.selectionStart;
    if(input.disabled||end!==input.selectionEnd)return;
    const typed=input.value.slice(0,end).match(/(?:^|[\p{White_Space}(,¿¡«“])@([\p{L}\p{N}\p{M}'‘’‛ʼʻ._-]*(?: [\p{L}\p{M}'‘’‛ʼʻ.-]+)?)$/u)?.[1];
    return {end,typed,start:typed===undefined?end:end-typed.length-1,query:mentionName(typed||"")};
  }
  // Typed suggestions own their original token. An explicit picker follows
  // the current caret, but cannot replace a selection or a different name.
  const ownsCaret=(origin,current=target())=>!origin||current&&origin.end===current.end&&origin.typed===current.typed;
  const matches=(name,query)=>name.startsWith(query)||name.split(" ").some(word=>word.startsWith(query));
  function choices({query}){
    // Reserve ambiguous labels against the whole channel before filtering.
    return mentionChoices(members().map(id=>({id,name:author(id)}))).filter(p=>matches(mentionName(p.name),query));
  }
  function choose({id,name},origin){
    const current=target();
    if(!current||!ownsCaret(origin,current)||!matches(mentionName(name),current.query)||
       !members().includes(id)||author(id)!==name)return false;
    const {start,end,typed}=current,rest=input.value.slice(end);
    const prefix=start===end&&end&&!/\p{White_Space}/u.test(input.value[end-1])?" ":"";
    const suffix=mentionSuffix(typed,rest,name);
    const space=/^[\p{White_Space},.:;!?)]/u.test(rest.slice(suffix))?"":" ";
    replace(prefix+"@"+name+space,start,end+suffix);
    const offset=start+prefix.length;
    slots.push({id,start:offset,end:offset+1+name.length,text:"@"+name});clean();
    return true;
  }
  function selected(report){
    sync();
    slots=slots.filter(t=>(!t.start||/[\p{White_Space}(,¿¡«“]/u.test(input.value[t.start-1]))&&
      !continuesName(input.value.slice(t.end)));
    if(!slots.length)return [];
    if(slots.some(t=>!members().includes(t.id)||"@"+author(t.id)!==t.text)){
      report("A selected mention is no longer current. Edit or select it again.");return null;
    }
    // Explicit and raw name addressing must never silently mix.
    for(const match of input.value.matchAll(/(?:^|[\p{White_Space}(,¿¡«“])@(?=[\p{L}\p{N}_])/gu)){
      const start=match.index+match[0].length-1;
      if(!slots.some(t=>t.start===start)){
        report("Select each @mention when using selected recipients.");return null;
      }
    }
    return [...new Set(slots.map(t=>t.id))];
  }
  return {before,update,replace,clear,selected,target,ownsCaret,choices,choose,
    snapshot(){sync();return slots.map(t=>({...t}));},
    restore(next){slots=next.map(t=>({...t}));previous=input.value;edit=null;clean();}};
}

export function mentionPicker({input,menu,status,members,author,ready,changed,beforeShow=()=>{}}){
  const warning=node("span","mention-warning"),inline=node("span","mention-inline","Edit @");
  inline.ariaHidden="true";
  warning.append(node("span","sr","Mention choices are out of view. "),"Edit @mention",node("span","sr"," or press Escape."));
  function warn(){
    if(!lost||warning.isConnected)return;
    status.prepend(warning);input.before(inline);
  }
  const draft=mentionDraft(input,members,author);
  let choice=0,prefix;
  let placementEvents=null,shift=0,lost=null;
  const preview=mentionPreview(menu,input),fitting=new ResizeObserver(fit);
  function unplaced(){
    const pending=document.activeElement===input&&menu.children.length?
      {value:input.value,start:input.selectionStart,end:input.selectionEnd}:null;
    dismiss();lost=pending;return false;
  }
  function fit(){
    if(menu.hidden)return false;
    if(!menu.isConnected||!elementPlacement(input)?.visible)return unplaced();
    const placement=elementPlacement(menu);
    if(!placement)return unplaced();
    const {rect,clip}=placement;
    const bottom=rect.bottom+shift;
    const nextShift=Math.max(0,bottom-clip.bottom);
    const available=Math.floor(Math.min(bottom,clip.bottom)-clip.top);
    if(available<=0)return unplaced();
    if(nextShift!==shift){shift=nextShift;menu.style.marginBottom=shift?shift+"px":"";}
    const cap=available+"px";
    if(menu.style.getPropertyValue("--mention-clip")!==cap)menu.style.setProperty("--mention-clip",cap);
    return preview.place(menu.children[choice],true)||unplaced();
  }
  function outerScroll(e){if(e.target!==menu)fit();}
  function watchPlacement(){
    placementEvents=new AbortController();
    const options={passive:true,signal:placementEvents.signal};
    window.addEventListener("scroll",outerScroll,{...options,capture:true});
    window.visualViewport?.addEventListener("resize",fit,options);
    window.visualViewport?.addEventListener("scroll",fit,options);
    for(let el=menu;el;el=el.parentElement)fitting.observe(el);
  }
  function dismiss(){
    preview.clear();
    placementEvents?.abort();placementEvents=null;fitting.disconnect();shift=0;lost=null;
    warning.remove();inline.remove();
    menu.hidden=true;menu.replaceChildren();menu.style.removeProperty("--mention-clip");menu.style.removeProperty("margin-bottom");
  }
  function highlight(i){
    preview.clear();
    choice=(i+menu.children.length)%menu.children.length;
    [...menu.children].forEach((b,index)=>b.setAttribute("aria-selected",String(index===choice)));
    const button=menu.children[choice];
    if(!fit())return false;
    preview.show(button,prefix);return true;
  }
  function suggest(){
    dismiss();const slots=draft.snapshot();
    if(!ready())return;
    const origin=draft.target();
    if(origin?.typed===undefined||slots.some(t=>t.start===origin.start&&t.end===origin.end))return;
    // Limit the height of the menu, not the recipients. Typing more of a
    // shared name cannot bring a later match into a truncated list.
    for(const option of draft.choices(origin)){
      if(mentionName(option.name)===origin.query&&!option.marked&&!slots.length)continue;
      const button=mentionButton(option);
      button.id=menu.id+"-option-"+menu.children.length;
      button.setAttribute("role","option");
      button.onclick=()=>{
        if(menu.hidden||button.parentElement!==menu)return;
        if(!elementPlacement(input)?.visible||!preview.place(button,false)){unplaced();warn();return;}
        if(!ready()||!draft.choose(option,origin))return dismiss();
        dismiss();changed();input.focus();
      };
      menu.append(button);
    }
    if(!menu.children.length)return;
    prefix=origin.query;beforeShow();menu.hidden=false;
    if(highlight(0))watchPlacement();
  }
  function key(e){
    if(!menu.hidden&&input.selectionStart!==input.selectionEnd)dismiss();
    if(e.isComposing||e.keyCode===229)return false;
    if(menu.hidden){
      // A passive resize must not turn the pending choice into a message.
      if(lost&&(input.value!==lost.value||input.selectionStart!==lost.start||input.selectionEnd!==lost.end))dismiss();
      if(lost&&e.key==="Enter"&&!e.shiftKey){
        e.preventDefault();if(!e.repeat)warn();return true;
      }
      if(lost&&e.key==="Escape"){e.stopPropagation();e.preventDefault();dismiss();return true;}
      if(lost&&["ArrowLeft","ArrowRight","Home","End","Tab"].includes(e.key))dismiss();
      return false;
    }
    if(e.key==="Escape"){e.stopPropagation();e.preventDefault();dismiss();return true;}
    if(["ArrowDown","ArrowUp"].includes(e.key)){
      // Modified arrows belong to native textarea editing, not recipient choice.
      if(e.shiftKey||e.ctrlKey||e.altKey||e.metaKey){dismiss();return false;}
      e.preventDefault();highlight(choice+(e.key==="ArrowDown"?1:-1));return true;
    }
    if(!e.shiftKey&&!e.ctrlKey&&!e.altKey&&!e.metaKey&&["PageDown","PageUp"].includes(e.key)&&
       menu.children[choice]?.getBoundingClientRect().height>menu.clientHeight){
      // Let Page Up leave the snapped center of a long name. Keep snapping
      // when only the padding overflows, so a wheel still lands on full text.
      e.preventDefault();
      const option=menu.children[choice],label=new Range();
      label.selectNodeContents(option);
      if(label.getBoundingClientRect().height>menu.clientHeight+.5)menu.style.scrollSnapType="none";
      pageListOption(menu,option,e.key==="PageDown"?1:-1,label);return true;
    }
    if(!e.shiftKey&&(e.key==="Enter"||e.key==="Tab"&&!e.ctrlKey&&!e.altKey&&!e.metaKey)){
      e.preventDefault();if(!e.repeat)menu.children[choice].click();return true;
    }
    if(["ArrowLeft","ArrowRight","Home","End"].includes(e.key))dismiss();
    return false;
  }
  return {...draft,suggest,key,dismiss,warning,clear(){draft.clear();dismiss();}};
}

// Each command stays with its authorized message. A native popover keeps
// the menu above the two scrolling readers without moving the message.
function messageMenu(article){
  const trigger=node("button","message-more"),menu=node("div","message-actions");
  trigger.type="button";trigger.title="More actions";
  trigger.ariaLabel="More actions for message "+article.dataset.message;
  trigger.ariaHasPopup="menu";trigger.ariaExpanded="false";
  trigger.append(pathIcon("M5 12h.01M12 12h.01M19 12h.01"));
  menu.popover="auto";menu.setAttribute("role","menu");menu.ariaLabel="Message actions";
  trigger.popoverTargetElement=menu;
  const head=article.querySelector(".message-head,.ph-meta");
  if(head.classList.contains("ph-meta"))trigger.dataset.postAction="more:"+article.dataset.message;
  head.append(trigger,menu);
  let listening,previous;
  const open=()=>menu.matches(":popover-open");
  function dismiss(){
    if(open())menu.hidePopover();
    trigger.focus({preventScroll:true});
  }
  // A top-layer menu escapes the log's clip. When its message scrolls out,
  // park on the reader before closing so native focus return can't scroll back.
  function anchorOrClose(){
    const log=article.closest("[role=log],.ph-feed");
    let placement=elementPlacement(trigger);
    if(log&&placement){
      const width=log.clientWidth,height=log.clientHeight,row=article.offsetHeight;
      // While a command has focus, keep its Escape destination in the
      // same reader across a resize or a change in text size.
      if(previous?.full&&!placement.full&&menu.contains(document.activeElement)&&
         (width!==previous.width||height!==previous.height||row!==previous.row)){
        const {rect,clip}=placement,limit=log.scrollHeight-height;
        // A shorter transcript can clamp the previous offset. Respect any
        // other scroll, even when the resize is delivered first.
        const stayed=log.scrollTop===Math.min(previous.top,limit);
        if(stayed&&rect.height<=clip.bottom-clip.top){
          if(rect.top<clip.top)log.scrollTop+=Math.floor(rect.top-clip.top);
          else if(rect.bottom>clip.bottom)log.scrollTop+=Math.ceil(rect.bottom-clip.bottom);
          placement=elementPlacement(trigger);
        }
      }
      previous={width,height,row,top:log.scrollTop,full:placement?.full};
    }
    if(placement?.visible)return placement.rect;
    if(menu.contains(document.activeElement)||document.activeElement===trigger){
      const reader=elementPlacement(log)?.visible?log:article.closest("#chat,#chat-side");
      if(reader){
        if(!reader.hasAttribute("tabindex"))reader.tabIndex=-1;
        reader.focus({preventScroll:true});
      }
    }
    if(open())menu.hidePopover();
  }
  function place(event,select=false){
    if(!open()){stop();return;}
    if(event?.target===menu)return;
    const rect=anchorOrClose();
    if(!rect)return;
    const left=visualViewport.offsetLeft+8,right=left+visualViewport.width-16;
    const top=visualViewport.offsetTop+8,bottom=top+visualViewport.height-16;
    // A trial layout can collapse a scrolled menu to one row. Keep the
    // reader's offset until we have the final bounds for this placement.
    const offset=menu.scrollTop;
    menu.style.maxWidth=Math.max(0,right-left)+"px";
    menu.style.width="";menu.classList.remove("message-actions-compact");
    const above=rect.top-top-4,below=bottom-rect.bottom-4,vertical=Math.max(above,below),height=bottom-top;
    menu.style.maxHeight="";
    if(matchMedia("(any-pointer:coarse),(max-width:700px)").matches){
      menu.setAttribute("aria-orientation","horizontal");
      if(menu.scrollWidth>menu.clientWidth||menu.offsetHeight>vertical||menu.scrollHeight>menu.clientHeight)
        menu.removeAttribute("aria-orientation");
    }else menu.removeAttribute("aria-orientation");
    let w=menu.offsetWidth;
    const sideLeft=rect.left-left-4,sideRight=right-rect.right-4;
    const space=Math.max(sideLeft,sideRight);
    let h=Math.min(menu.scrollHeight+menu.offsetHeight-menu.clientHeight,height);
    let side=sideLeft>=w?-1:sideRight>=w?1:0;
    // When there isn't room above or below, keep the trigger exposed.
    // A second tap on it must never choose a command.
    let beside=vertical<h&&!!side;
    let limit=beside?height:vertical;
    const commandHeight=()=>Math.max(...[...menu.children].map(b=>b.offsetHeight))+menu.offsetHeight-menu.clientHeight+2;
    if((commandHeight()>limit||beside&&menu.scrollHeight>height)&&space>=96){
      // A full-sized menu can leave less than one command line. Try the
      // larger physical side with its actual width and retain the user's
      // text size and command icons, with closer spacing.
      menu.style.width=Math.min(space,right-left)+"px";
      menu.classList.add("message-actions-compact");
      // A tall wrapped command can still be read line by line. Only use
      // this fallback when the wider aperture fits a complete text line.
      const lineHeight=Math.max(...[...menu.children].map(b=>parseFloat(getComputedStyle(b).lineHeight)||0));
      const lineAperture=lineHeight+menu.offsetHeight-menu.clientHeight+8;
      if(commandHeight()<=height||height>limit&&height>=lineAperture){
        w=menu.offsetWidth;h=Math.min(menu.scrollHeight+menu.offsetHeight-menu.clientHeight,height);
        side=sideLeft>=sideRight?-1:1;beside=true;limit=height;
      }else{
        menu.style.width="";menu.classList.remove("message-actions-compact");
      }
    }
    const up=above>=h||below<h&&above>below;
    menu.style.maxHeight=Math.max(0,limit)+"px";
    const x=beside?(side<0?rect.left-w-4:rect.right+4):rect.right-w;
    menu.style.left=Math.max(left,Math.min(right-w,x))+"px";
    menu.style.top=(beside?Math.max(top,Math.min(bottom-h,rect.top-h/2)):
      up?rect.top-Math.min(limit,h)-4:rect.bottom+4)+"px";
    if(menu.scrollTop!==offset)menu.scrollTop=offset;
    // A resize or arrow key can leave a command partly clipped. Move only the menu.
    if(menu.contains(document.activeElement)){
      const item=document.activeElement.getBoundingClientRect(),box=menu.getBoundingClientRect();
      // Keep the focus ring inside the border, including when the browser
      // rounds a fractional scroll offset down to a whole pixel.
      const start=box.top+menu.clientTop,end=start+menu.clientHeight;
      if(item.height>end-start){
        // Keep the existing keyboard center-hit safeguard usable for a
        // command taller than the menu. A local wheel still reads its ends.
        if(select===true||item.bottom<=start||item.top>=end)menu.scrollTop+=Math.round((item.top+item.bottom-start-end)/2);
      }else if(item.top<start)menu.scrollTop-=Math.ceil(start-item.top);
      else if(item.bottom>end)menu.scrollTop+=Math.ceil(item.bottom-end);
    }
    return true;
  }
  function stop(){
    trigger.ariaExpanded="false";
    listening?.abort();listening=previous=null;
  }
  function show(event){
    if(!trigger.isConnected||!menu.childElementCount)return;
    // A fresh keyboard request can arrive after the log followed a new message.
    if(!event.detail&&document.activeElement===trigger&&!elementPlacement(trigger)?.full)
      trigger.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    const last=event.key==="ArrowUp";
    menu.showPopover({source:trigger});trigger.ariaExpanded="true";
    listening=new AbortController();
    const {signal}=listening;
    const resize=new ResizeObserver(place),visibility=new IntersectionObserver(place);
    resize.observe(menu);resize.observe(trigger);resize.observe(article);visibility.observe(trigger);
    const log=article.closest("[role=log],.ph-feed");
    if(log)resize.observe(log);
    signal.addEventListener("abort",()=>{resize.disconnect();visibility.disconnect();});
    addEventListener("resize",place,{signal});
    visualViewport.addEventListener("resize",place,{signal});
    visualViewport.addEventListener("scroll",place,{signal});
    addEventListener("scroll",place,{signal,capture:true});
    if(!place())return;
    menu.scrollTop=last?menu.scrollHeight:0;
    (last?menu.lastElementChild:menu.firstElementChild).focus({preventScroll:true});
    if(document.activeElement.getBoundingClientRect().height>menu.clientHeight)place(undefined,true);
  }
  // Back may temporarily land here until the reader gets an inline action.
  // Any new visit or interaction belongs to More itself.
  const clearReturn=()=>{delete trigger.dataset.returnAction;};
  trigger.addEventListener("blur",clearReturn);
  trigger.addEventListener("pointerdown",clearReturn);
  trigger.onclick=e=>{clearReturn();e.preventDefault();if(open())dismiss();else show(e);};
  trigger.onkeydown=e=>{
    clearReturn();
    if(["ArrowDown","ArrowUp"].includes(e.key)){
      e.preventDefault();show(e);
    }
  };
  menu.onbeforetoggle=e=>{if(e.newState==="closed")stop();};
  menu.onkeydown=e=>{
    if(!anchorOrClose()){e.preventDefault();e.stopPropagation();return;}
    const item=document.activeElement,first=menu.firstElementChild,last=menu.lastElementChild;
    if(e.key==="Tab"){dismiss();return;}
    if(e.key==="Escape"){e.preventDefault();e.stopPropagation();dismiss();return;}
    let key=e.key;
    if(menu.getAttribute("aria-orientation")==="horizontal"&&(key==="ArrowLeft"||key==="ArrowRight"))
      key=(key==="ArrowRight")!==(getComputedStyle(menu).direction==="rtl")?"ArrowDown":"ArrowUp";
    const next={ArrowDown:item.nextElementSibling||first,ArrowUp:item.previousElementSibling||last,
      Home:first,End:last}[key];
    if(next){e.preventDefault();next.focus({preventScroll:true});place(undefined,true);}
  };
  menu.addEventListener("click",e=>{
    const command=e.target.closest("button");
    if(!command)return;
    // Scroll and resize observers may still be pending at activation time.
    if(!open()||!anchorOrClose()){e.preventDefault();e.stopImmediatePropagation();return;}
    const r=command.getBoundingClientRect();
    if(!e.detail&&!command.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))){
      e.preventDefault();e.stopImmediatePropagation();dismiss();return;
    }
    dismiss();
  },true);
  return menu;
}

export function checkChannelButton(run,cls){
  const check=button("Check latest",run,cls);
  check.ariaLabel="Check latest channel messages";
  return check;
}

// After a channel read, browsers can redirect a tap over empty space
// to a nearby button and rewrite its click coordinates. WebKit can even
// dispatch the original touch to the empty space, so listen on the container.
export function guardChatActions(dialog,actions){
  const at=event=>document.elementFromPoint(event.clientX,event.clientY)?.closest(actions);
  let press=null;
  function begin(event){
    const touch=event.pointerType==="touch",button=touch?at(event):event.target.closest(actions);
    press={id:event.pointerId,touch,start:button?.matches(":enabled:not([aria-disabled=true])")?button:null,
      action:buttonAction(button)};
  }
  dialog.addEventListener("pointerdown",event=>{
    if(event.isPrimary&&event.button===0)begin(event);
  },true);
  // After a native text drop WebKit can deliver the next mouse press
  // without pointerdown. Capture its start, never replacing a held press.
  dialog.addEventListener("mousedown",event=>{
    if(!press&&event.button===0)begin(event);
  },true);
  dialog.addEventListener("pointerup",event=>{
    if(!event.isPrimary||event.button!==0)return;
    // A second pointer can have completed its own click in the meantime.
    const mouse=press&&press.id===undefined&&event.pointerType==="mouse";
    if(!mouse&&press?.id!==event.pointerId)press={touch:event.pointerType==="touch"};
    press.end=at(event);
  },true);
  // An independent activation can turn Review into Reply while a pointer
  // is still down. Retire the old press through its click, even if the
  // same button stays focused. WebKit parks mouse focus on the dialog.
  function cancel(){if(press)press.start=null;}
  dialog.addEventListener("pointercancel",cancel,true);
  dialog.addEventListener("submit",cancel,true);
  dialog.addEventListener("input",cancel,true);
  dialog.addEventListener("focusin",event=>{
    if(event.target!==dialog&&event.target!==press?.start)cancel();
  },true);
  function check(event){
    if(!press)return;
    if(!event.detail)return cancel();
    if(event.type==="mousedown"&&!press.touch)return;
    const contact=press,button=event.target.closest(actions);
    if(event.type==="click")press=null;
    if(button&&(contact.start!==button||contact.end!==button||contact.action!==buttonAction(button))){
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  }
  dialog.addEventListener("mousedown",check,true);
  // WebKit can focus the scrolling ancestor of a pressed button. Focus
  // the valid action itself without moving it or relaxing cancellation.
  dialog.addEventListener("mousedown",event=>{
    const button=press?.start;
    if(event.button||event.defaultPrevented||!button?.contains(event.target)||!button.parentElement?.closest("[tabindex]"))return;
    event.preventDefault();button.focus({preventScroll:true});
  });
  dialog.addEventListener("click",check,true);
}

export function messageAction(article,item,icon,first=false){
  const menu=article.querySelector(".message-actions")||messageMenu(article);
  item.type="button";item.tabIndex=-1;item.setAttribute("role","menuitem");
  item.title=item.ariaLabel;
  item.prepend(pathIcon(icon));
  // A thread summary can turn back into a Reply command on refresh.
  if(first)menu.insertBefore(item,menu.querySelector(":scope > :not(.copy-response)"));
  else menu.append(item);
}

// The menu remains the keyboard and touch entry point. Pointer shortcuts
// reuse those exact actions, so a reader never gains another command.
export function responseActions(article){
  const menu=article.querySelector(".message-actions");
  const bar=node("div","response-actions");
  for(const item of menu.children){
    if(item.classList.contains("link-to-task"))continue;
    const shortcut=button("",item.onclick);
    shortcut.title=shortcut.ariaLabel=item.ariaLabel;shortcut.tabIndex=-1;
    if(item.dataset.postAction)shortcut.dataset.postAction="inline:"+item.dataset.postAction;
    shortcut.append(item.querySelector("svg").cloneNode(true));
    bar.append(shortcut);
  }
  const prior=article.querySelector(".response-actions");
  if(prior)prior.replaceWith(bar);
  else (article.querySelector(".ph-message")||article).append(bar);
}

export function chatPanel({api,edits,name,portrait,busy,refresh,ready,references,names:directory,meetReference,sharedVoice,sharedMeet,removed,openDiscussion,openQuote,focusMessage,apps,canRemoveFile}){
  const box=$("messages"),input=$("draft"),tray=$("emoji-tray");
  guardChatActions($("detail"),
    "#profile-work,#group-status button,[data-side=profile] #side-close,.discussion-restore,#discussion-send,#post,#audience");
  const hint=value=>text("receipt",value);
  // Independent prompts can clear themselves without clearing a delivery
  // result or another active warning.
  function prompt(){
    const label=node("span");
    return (value,preview=false)=>{
      if(!value)return label.remove();
      label.className=preview?"preview-error":"";
      label.textContent=" "+value;$("receipt").append(label);return label;
    };
  }
  const withPaste=value=>input.value.slice(0,input.selectionStart)+
    value+input.value.slice(input.selectionEnd);
  const media=mediaDraft({api,hint,canRemoveFile,feedback:prompt(),previewError:prompt(),remember:()=>rememberPosition(box),
    pasteOver:value=>messageSize(withPaste(value)).over,
    changed(){
      showDelivery();previewPost();
      // Place the warning before a disappearing thumbnail can reset the chat scroll.
      if(!$("failed-file").hidden&&$("attachments").hidden){
        fitDraft();
        editor.fitNow();
      }
    },
    locked:()=>!active?.owner||input.readOnly||busy()||$("send").hidden});
  const viewer=mediaViewer(api,refresh,{removed});
  let people=new Map(),humanPortraits=new Map();
  function repaintFaces(){
    for(const face of box.querySelectorAll("[data-author]")){
      const id=face.dataset.author;
      paintPortrait(face,portrait(id)||humanPortraits.get(id));
    }
  }
  const author=id=>id==="owner"?"You":people.get(id)||name(id);
  let target=null,signature="",active=null,speaking=null,draftVisit,threadDay,displayFormat;
  const unsent=new Map();
  let unsentMediaSerial=0,unsentTextSerial=0;
  const clearFirst=prompt();
  // Remember only references explicitly picked for this draft. A pasted
  // snippet, copied line or ordinary mention remains normal message text.
  let cited=new Map();
  function activeReferences(){
    if(!cited.size)return [];
    const lines=new Set(input.value.split("\n").map(row=>row.trim()));
    for(const [key,r] of cited)if(!lines.has(r.line))cited.delete(key);
    return [...cited].map(([key,r])=>({key,status:r.status}));
  }
  function addCitation(item,line){
    if(!active?.owner||input.disabled||input.readOnly||input.closest("[hidden]")||busy()||sending)
      return "Open the main composer first, or copy the reference.";
    activeReferences();
    if(!cited.has(item.key)&&cited.size===8)return "Use up to eight references in one message.";
    const append=input.value.split("\n").some(row=>row.trim()===line)?"":(input.value&&!input.value.endsWith("\n")?"\n":"")+line;
    if(messageSize(input.value+append).over)return "The reference won’t fit in the draft. Copy it instead.";
    cited.set(item.key,{line,status:item.status});
    if(append){
      mentions.replace(append,input.value.length,input.value.length);
      input.dispatchEvent(new Event("input",{bubbles:true}));
    }
  }
  let sending=null;
  function showDelivery(){
    const visit=meetReference();
    const live=visit&&!media.list().length&&(draftVisit===undefined||draftVisit===visit);
    $("meet-guidance").hidden=!live;
    const descriptions=[live&&"meet-guidance",target&&$("quote-reference")?.id].filter(Boolean);
    if(descriptions.length)input.setAttribute("aria-describedby",descriptions.join(" "));
    else input.removeAttribute("aria-describedby");
  }
  const menu=$("mentions");
  let members=[];
  function validTags(raw,report){
    for(const match of raw.matchAll(/(?:^|[\p{White_Space}(,¿¡«“])@(?=[\p{L}\p{N}_])/gu)){
      const tail=mentionName(raw.slice(match.index+match[0].length));
      const exact=label=>tail.startsWith(label)&&!/^[\p{L}\p{N}_'-]/u.test(tail.slice(label.length));
      const names=members.map(id=>mentionName(author(id)));
      if(!names.some(exact)&&(names.filter(label=>exact(label.split(" ")[0])).length!==1||
        directory().some(n=>exact(mentionName(n))))){
        (report||hint)("Check the @mention. Pick a current channel member or edit the name.");
        if(!report)input.focus();
        return false;
      }
    }
    return true;
  }
  const mentions=mentionPicker({input,menu,status:$("receipt"),members:()=>members,author,
    ready:()=>ready()&&active?.group&&$("audience").hidden,
    changed:resize,beforeShow:()=>emojis(false)});
  const dismiss=mentions.dismiss,suggest=mentions.suggest;
  // Width can change independently of the chat pane (attachment access,
  // the rail, a hidden composer). Short layouts also change its padding.
  let measured=null,restoreScroll=null;
  function fitDraft(){
    const main=$("chat-main"),strip=$("attachments"),failure=$("failed-file");
    if(!active?.owner||!input.clientWidth){
      main.style.removeProperty("--caption-size");main.style.removeProperty("--file-label-size");
      measured=null;return;
    }
    const style=getComputedStyle(input);
    // The caption can have its own text zoom. Keep its reservation current
    // through removal until the next attachment selection.
    const reserve=!failure.hidden||strip.classList.contains("keep-space");
    main.style.setProperty("--caption-size",reserve?style.fontSize:"");
    // A locally enlarged warning can require a second row for the buttons.
    const label=reserve?parseFloat(getComputedStyle($("file-warning")).fontSize):0;
    const enlarged=reserve&&label>parseFloat(getComputedStyle(main).fontSize);
    main.style.setProperty("--file-label-size",enlarged?label+"px":"");
    if(!failure.hidden&&strip.hidden){
      // Reserve two compact lines, or one wide line and touch clearance.
      // Use the row’s line spacing at the label’s text size. Opening
      // the picker or wrapping the label must not change this decision.
      const clear=!input.readOnly&&$("quote").hidden&&$("draft-size").hidden&&$("audience").hidden&&
        !$("receipt").offsetHeight;
      const row=getComputedStyle(failure);
      const warning=2*parseFloat(row.lineHeight)*Math.max(1,label/parseFloat(row.fontSize));
      const line=Number(style.getPropertyValue("--file-caption-line"));
      const caption=parseFloat(style.fontSize)*line;
      const target=$("remove-failed").offsetHeight;
      const frame=input.form.offsetHeight-input.parentElement.offsetHeight;
      const required=Math.max(target,warning)+Math.max(target,caption);
      failure.classList.toggle("own-row",clear&&2*caption>target&&pane.clientHeight-frame>=required);
    }
    // Keep native Home and End when the chat already fits.
    input.classList.toggle("in-scroll-pane",pane.scrollHeight>pane.clientHeight);
    const width=input.offsetWidth,padding=style.paddingTop;
    const font=style.fontSize+" "+style.fontFamily,wrap=style.whiteSpace;
    const placeholder=active.group?"Message "+channelTitle(active.title,active.groupId,"#"):"Message "+memberDisplayName(active.title.split(" ")[0])+"…";
    if(measured&&measured.width===width&&measured.padding===padding&&measured.font===font&&measured.wrap===wrap&&
       measured.placeholder===placeholder&&measured.value===input.value)return;
    measured={width,padding,font,wrap,placeholder,value:input.value};
    // The temporary shrink can clamp even a deliberately scrolled log.
    const top=box.scrollTop,pinned=box.scrollHeight-box.clientHeight-top<1;
    const native=style.fieldSizing==="content";
    const priorPrompt=input.placeholder;
    if(!native||!input.value)input.style.height="0";
    if(input.placeholder!==placeholder)input.placeholder=placeholder;
    // A compact photo row can keep the prompt on one line. Check both
    // dimensions, including when enlarged text only leaves room for a hint.
    const clipped=()=>input.scrollWidth>input.clientWidth+1||input.scrollHeight>input.clientHeight+1;
    if(!input.value&&clipped()){
      input.placeholder="Message…";
      if(clipped())input.placeholder="Type";
      if(clipped())input.placeholder="";
    }
    // Native sizing follows text-only zoom even when the pane width and
    // previous line count stay fixed. Keep the measured fallback elsewhere.
    if(native)input.style.removeProperty("height");
    else input.style.height=Math.min(138,input.scrollHeight)+"px";
    if(restoreScroll){restoreScroll();restoreScroll=null;}
    box.scrollTop=pinned?box.scrollHeight:top;
    // Text zoom may return to the previously observed size between two
    // frames. Sample the next layout even if the box ends up the same size.
    if(input.placeholder!==priorPrompt){
      space.unobserve(input);space.observe(input);
    }
  }
  // Fit the composer after the browser settles its own scroll on resize.
  let fitFrame;
  function scheduleFit(){
    if(fitFrame===undefined)fitFrame=requestAnimationFrame(()=>{fitFrame=undefined;fitDraft();media.fitRejection();fitEmoji();});
  }
  const pane=$("chat"),space=new ResizeObserver(scheduleFit);
  for(const el of [input,pane,$("receipt"),$("draft-size"),$("file-warning")])space.observe(el);
  input.addEventListener("focus",fitDraft);
  // The open picker owns focus while the normal draft follower waits.
  // Fit it with the warning before paint so a tap cannot meet a moving row.
  window.addEventListener("resize",()=>{
    media.fitRejection();
    fitEmoji();
  });
  const editor=trackDraft(input,pane,$("post"),$("audience"));
  function resize(){
    const size=messageSize(input.value);
    $("draft-size").hidden=!size.hint;
    text("draft-size",size.hint);
    // A draft started outside Meet stays private even if the member joins.
    if(size.empty)draftVisit=undefined;
    else if(draftVisit===undefined)draftVisit=meetReference();
    showDelivery();
    fitDraft();
  }
  let emojiReader,trayReader;
  function pickerFocus(){
    const el=document.activeElement;
    return el===$("emoji")||tray.contains(el)?el:null;
  }
  function emojis(show){
    emojiReader?.close();emojiReader=null;
    trayReader?.close();trayReader=null;
    tray.hidden=!show;
    $("emoji").setAttribute("aria-expanded",String(show));
    if(!show)return;
    // A touch in WebKit can leave focus on the dialog. Keep the launcher
    // as the starting point for Tab and for a resize while picking.
    $("emoji").focus({preventScroll:true});
    tray.scrollTop=0;
    revealEmoji();
    emojiReader=watchComposer(pane,pickerFocus);
    trayReader=watchComposer(tray,pickerFocus);
  }
  // An open tray can outlive its focus. Resizing shouldn't scroll the
  // reader back to Send after they moved away or scrolled the chat.
  function fitEmoji(){
    const reader=emojiReader,choice=pickerFocus();
    if(!reader||!choice||reader.focused())return;
    const before=pane.scrollTop;
    revealEmoji();
    // On rotation the browser can restore the old scroll after layout.
    // Recheck once, only if it went back and the same choice still owns focus.
    if(pane.scrollTop!==before)requestAnimationFrame(()=>{
      if(emojiReader===reader&&pickerFocus()===choice&&pane.scrollTop===before&&!reader.focused())revealEmoji();
    });
  }
  function revealEmoji(){
    // The chat can scroll with a photo staged. Rotation can also reflow
    // the focused choice onto a different row inside the tray.
    const controls=[$("send"),$("post"),tray];
    if(tray.contains(document.activeElement))controls.push(document.activeElement);
    // Reflow can snap a different row into view. Keep the first choice
    // beside its launcher until the reader scrolls the picker.
    else if(document.activeElement===$("emoji")&&!trayReader?.focused())controls.push(tray.firstElementChild);
    for(const control of controls){
      if(!elementPlacement(control)?.full)control.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    }
  }
  // A stacked profile returns when the picker closes. Keep the draft in
  // view unless the reader has moved to a different control or scrolled away.
  function closePicker(target,inserted=false){
    const owned=inserted||target===$("emoji")||pickerFocus(),reveal=owned&&!emojiReader?.focused();
    emojis(false);
    if(inserted)resize();
    if(!owned)return;
    // Revealing the outer pane must not also scroll the text to an old caret.
    target.focus({preventScroll:true});
    if(inserted)editor.edit();
    if(reveal)editor.reveal();else editor.stop();
  }
  $("emoji").onclick=()=>tray.hidden?emojis(true):closePicker($("emoji"));
  tray.addEventListener("focusin",scheduleFit);
  for(const emoji of ["👍","❤️","😂","🙌","🔥","🎉","🚀","💯","👀","✅","🙏","👏","🤔","🙂","💡","👋"]){
    const pick=node("button","",emoji);
    pick.type="button";
    pick.onclick=()=>{
      nextDraft();
      const {selectionStart:a,selectionEnd:b}=input;
      mentions.replace(emoji,a,b);
      closePicker(input,true);
    };
    tray.append(pick);
  }
  function quote(item,display=author){
    const block=node("span","quoted");
    block.append(setMemberName(node("strong"),display(item.member_id)),node("span","",quoteText(item.body)));
    return block;
  }
  function reply(item,focus=true){
    target=item;
    const strip=$("quote");
    strip.replaceChildren();strip.hidden=!item;
    if(item){
      const clear=node("button","icon");
      clear.append(pathIcon("M5 5l14 14M19 5 5 19"));
      clear.ariaLabel="Cancel reply";clear.type="button";
      clear.onclick=()=>reply(null);
      const preview=quote(item);
      preview.lastElementChild.dir="auto";
      // The same sender and text can point to different events, even across pages.
      if(Number.isSafeInteger(item.id)&&item.id>0){
        const reference=node("bdi","","Message #"+item.id);
        reference.id="quote-reference";reference.dir="ltr";
        preview.prepend(reference," ");
      }
      strip.append(preview,clear);
    }
    showDelivery();
    if(focus)input.focus();
  }
  function hasDraft(){
    return !!(input.value||target||media.list().length||unsent.size);
  }
  // Only uncomplicated root text can be parked across conversations.
  // Quotes, attachments, selected mentions, citations and Meet targets keep
  // their existing explicit discard/recovery behavior.
  function plainDraft(){
    if(!active?.owner||!input.value||input.readOnly||target||media.list().length||unsent.size||sending||
       cited.size||draftVisit||mentions.snapshot().length||
       (active.group&&/(?:^|[\p{White_Space}(,¿¡«“])@(?=[\p{L}\p{N}_])/u.test(input.value)))return null;
    return {body:input.value,start:input.selectionStart,end:input.selectionEnd,
      direction:input.selectionDirection,restore:editor.park()};
  }
  function restorePlain(draft){
    if(!active?.owner||input.readOnly||sending||hasDraft()||!draft)return false;
    input.value=draft.body;draftVisit=null;
    mentions.clear();input.setSelectionRange(draft.start,draft.end,draft.direction);
    restoreScroll=draft.restore;
    resize();return true;
  }
  function previewPost(){
    if(active?.independent)
      $("post").disabled=busy()||input.readOnly||!media.available(media.list())&&media.list().length>0;
  }
  function previews(allowed){
    if(!active?.independent)return;
    media.setMode(active.owner?allowed===true?"previews":"documents":"none");
    $("attach").hidden=!media.available();
  }
  function focusComposer(){
    if(!active?.owner||input.readOnly)return;
    if(!$("send").hidden){
      // A keyboard return can remove the review button and resize the
      // pane in the same event. Show the new focus before the next key.
      input.focus({preventScroll:true});
      if(document.activeElement===input)editor.reveal();
    }else if(active.group){
      // Wait for the first channel membership read. Moving focus elsewhere
      // while it loads cancels the jump to the composer.
      active.anchor=$("profile-toggle");
      active.anchor.focus({preventScroll:true});
    }
  }
  function identifyContact(id){
    const separate=id&&(!active?.group||id!==$("person").textContent);
    statusText($("chat-member-key"),id);$("chat-member-key").hidden=!separate;
    if(separate)$("profile-toggle").setAttribute("aria-describedby","chat-member-key");
    else $("profile-toggle").removeAttribute("aria-describedby");
  }
  // Keep a complete identity when the compact heading runs out of room.
  function fitProfile(channelTitle){
    const heading=$("person"),detail=$("profile-name");
    const name=active?.dm&&heading.scrollWidth>heading.clientWidth?memberDisplayName(active.title):"";
    if(detail.textContent!==name)detail.textContent=name;
    if(active?.group){
      const title=$("profile-channel"),reader=$("person-more");
      const value=channelTitle??title.textContent;
      const repeated=heading.textContent===value&&heading.scrollWidth<=heading.clientWidth&&!!elementPlacement(heading)?.full;
      if(title.textContent!==value||title.classList.contains("in-heading")!==repeated){
        // A full title can appear, wrap or disappear above the recipients.
        // Anchor the roster only once the reader has passed the title.
        const top=reader.scrollTop,before=title.offsetHeight;
        if(title.textContent!==value)title.textContent=value;
        title.classList.toggle("in-heading",repeated);
        if(top>0&&top>=before)reader.scrollTop=top+title.offsetHeight-before;
      }
    }
    const status=$("sector"),activity=$("description").querySelector(".profile-activity");
    if(!activity)return;
    const repeated=!!active?.dm&&activity.textContent===" · "+status.textContent&&
      status.scrollWidth<=status.clientWidth&&!!elementPlacement(status)?.full;
    if(activity.hidden!==repeated)activity.hidden=repeated;
  }
  const profileSize=new ResizeObserver(()=>fitProfile());
  // Focusing a profile action can scroll the dialog and clip the heading without resizing it.
  $("detail").addEventListener("scroll",()=>{if(active?.group)fitProfile();});
  for(const el of [$("person"),$("sector"),$("person-more")])profileSize.observe(el);
  function channelHeading(title){
    const heading=$("person"),label=channelTitle(title,active.groupId);
    const prefix=channelPrefix(title,"# ");
    if(heading.dataset.prefix!==prefix)heading.dataset.prefix=prefix;
    if(heading.textContent!==label)text("person",label);
    return label;
  }
  function markChannel(title,identity){
    // Directory updates can add an ID to the current title. Only a successful
    // channel read can restore the title after a refusal or confirm a rename.
    if(!active?.group||active.title!==title)return;
    if(title&&active.marker?.title!==title)active.marker=null;
    if(identity)active.marker={title,identity};
    identifyContact(title&&active.marker?.identity||"");
  }
  function markPrivate(thread,identity="",title){
    // History can revise the visible title and collision mark without reopening
    // the exact current read-only private reader. Never transfer them to another visit.
    if(active?.privateMarker?.thread!==thread)return;
    if(title!==undefined&&active.title!==title){
      active.title=title;
      if($("person").textContent!==title)text("person",title);
      const initials=avatarInitials(title);
      if($("chat-avatar").textContent!==initials)text("chat-avatar",initials);
    }
    if(active.privateMarker.identity!==identity){
      active.privateMarker={thread,identity};
      identifyContact(identity);
    }
  }
  function channelIdentity(title,identity){
    if(!active?.group)return;
    active.title=title;
    const label=channelHeading(title);
    markChannel(title,identity);
    // A refused read retires the profile title. The heading still identifies the selected route.
    fitProfile(title?label:"");
  }
  function begin({title,sub,groupId=null,person=false,owner=true,independent=false,channel=false,identity="",privateMarker=null}){
    const group=groupId!=null;
    active={title,group,groupId,owner,independent,channel,dm:owner&&person&&!group,privateMarker};
    media.setMode(owner&&(group||person)?channel?"channel":"documents":"none");
    $("attach").hidden=!media.available();
    if(person&&!group)setMemberName($("person"),title);
    else{
      if(group)channelHeading(title);
      else text("person",title);
      $("person").removeAttribute("title");
    }
    text("sector",sub);$("sector").removeAttribute("title");
    if(group)markChannel(title,identity);
    else identifyContact(privateMarker?.identity||identity);
    paintPortrait($("chat-avatar"),null);
    text("chat-avatar",group?"#":avatarInitials(title));
    $("detail").classList.toggle("channel-chat",group);
    $("detail").classList.toggle("view-only",!owner);
    $("profile-toggle").disabled=!person;
    $("profile-toggle").setAttribute("aria-expanded",String(!owner));
    $("person-more").hidden=owner;
    $("manage-group").hidden=true;
    fitDraft();
  }
  function closePickers(){
    dismiss();emojis(false);
    if($("preview-details").open)$("preview-details").close();
  }
  function reset(){
    sending=null;unsent.clear();unsentMediaSerial=unsentTextSerial=0;cited.clear();
    members=[];people.clear();humanPortraits.clear();closePickers();editor.reset();
    edits.reset();
    active=speaking=target=null;signature="";draftVisit=undefined;
    viewer.reset();media.reset();
    $("quote").hidden=true;$("quote").replaceChildren();
    $("person-more").hidden=true;$("manage-group").hidden=true;
    text("profile-channel","");text("profile-name","");
    measured=restoreScroll=null;
    input.value="";input.placeholder="Message…";mentions.clear();input.style.removeProperty("height");
    $("draft-size").hidden=true;
    $("post").title="Send";$("attach").hidden=true;
    hint("");
  }
  // Keep the submitted copy until confirmation or the first new edit.
  // Even identical wording belongs to a separate draft and visit.
  function nextDraft(inserted){
    if(!sending||sending.edited)return;
    if(inserted!==undefined)input.value=inserted;
    else if(input.value===sending.raw)input.value="";
    if(sending.files.length)media.park(sending.files);
    if(target&&target===sending.quote)reply(null,false);
    else sending.quote=null;
    sending.edited=true;draftVisit=undefined;cited.clear();mentions.clear();
  }
  // A composition owns its range. For ordinary edits, wait for the native
  // insertion. Clearing the field during beforeinput makes WebKit discard
  // the first keystroke or an entire paste.
  input.addEventListener("compositionstart",()=>nextDraft());
  input.onbeforeinput=e=>{
    if(sending&&!sending.edited)sending.start=input.selectionStart;
    mentions.before(e);
  };
  input.oninput=e=>{
    if(sending&&!sending.edited)nextDraft(e.data??input.value.slice(sending.start??0,input.selectionEnd));
    mentions.update();if(cited.size)activeReferences();resize();suggest();
  };
  input.onclick=suggest;
  input.onselect=()=>{if(input.selectionStart!==input.selectionEnd)dismiss();};
  input.onkeydown=e=>{
    if(input.readOnly)return;
    if(mentions.key(e))return;
    if(e.key==="Enter"&&!e.isComposing&&!e.shiftKey&&e.keyCode!==229){
      e.preventDefault();
      if(!e.repeat&&!busy()&&!$("post").disabled)$("send").requestSubmit($("post"));
    }
  };
  editor.keepTabSelection($("detail"),()=>active);
  $("detail").addEventListener("keydown",e=>{
    if(e.key!=="Escape"||e.defaultPrevented)return;
    // Closing a layer can move focus. A held key must not dismiss the
    // newly focused layer or remove the reply target underneath it.
    if(e.isComposing||e.keyCode===229||e.repeat){e.preventDefault();return;}
    if(e.target.closest("#chat-rail")){
      const search=$("rail-search");
      if(search.value){
        // Clear the filter before leaving Chats, even from a result that
        // disappears when the normal search input handler refreshes the list.
        e.preventDefault();
        search.value="";search.focus();
        search.dispatchEvent(new Event("input",{bubbles:true}));
      }else if(!$("rail-toggle").hidden){
        e.preventDefault();$("rail-toggle").click();
      }
      return;
    }
    if(!tray.hidden||target&&!$("detail").dataset.side&&!$("detail").classList.contains("maximized")){
      e.preventDefault();
      if(!tray.hidden)closePicker(input);else reply(null);
    }
  });
  $("detail").addEventListener("click",e=>{
    // An unavailable choice removes its own button before this click bubbles.
    // Keep its Enter guard until the owner deliberately leaves the picker.
    if(e.target!==input&&!e.composedPath().includes(menu))dismiss();
    if(!e.target.closest("#emoji,#emoji-tray"))emojis(false);
  });
  function page(){
    showDelivery();
    viewer.reset();signature="";
  }
  function meetReceipt(item,list){
    const dm=list.member&&!list.thread||list.thread?.startsWith("dm:");
    if(item.member_id==="owner"&&active?.owner&&dm&&!active.group&&!item.held&&!item.simulated)
      return liveDelivery.get(item.meet_delivery);
  }
  function renderPost(item,list,container=box,files=viewer,allowReply=false,shortTime=shortTimeFormatter()){
    const display=id=>Object.hasOwn(list.names||{},id)?list.names[id]:author(id);
    const direction=item.direction||list.directions?.[item.id];
    const mine=item.member_id==="owner",article=node("article",mine?"mine":"");
    if(item.id)article.dataset.message=item.id;
    const edit=revision(item);
    if(edit){
      article.dataset.current=edit.current;
      article.dataset.original=edit.original;
      article.dataset.versions=item.versions.join(" ");
    }
    const head=node("div","message-head");
    const time=new Date(item.created_at*1000);
    const stamp=node("time",direction?"routed":"",shortTime(time)+deliveryLabel(direction));
    if(Number.isFinite(time.getTime()))stamp.dateTime=time.toISOString();
    describePostTime(stamp,time,direction);
    const who=display(item.member_id);
    if(container===box)sender(article,item.member_id,who);
    const byline=node("span","message-byline");
    byline.append(setMemberName(node("strong"),who+(item.simulated?" · Reader exercise":"")),stamp);
    head.append(byline);
    const human=item.member_id?.startsWith("human-")&&item.subject==="Human participant: "+who;
    if(human)byline.append(node("small","","Human"));
    article.append(head);
    if(item.id&&!item.held&&allowReply){
      const choose=node("button","reply-action","Quote");
      choose.ariaLabel="Quote in chat";
      choose.onclick=()=>reply(edit?{...item,id:edit.current}:item);
      messageAction(article,choose,"M10 11H5v6h5v-6M5 11Q5 5 10 5m9 6h-5v6h5v-6m-5 0q0-6 5-6");
    }
    if(active?.owner&&editable(item)&&(allowReply||list.root&&!list.root.held)&&!list.group?.status?.restore_required){
      const change=node("button","edit-action","Edit");
      change.ariaLabel="Edit message";
      change.onclick=()=>edits.open(item,container);
      messageAction(article,change,"m4 16-1 5 5-1L21 7l-4-4zM14 6l4 4");
    }
    const amended=item.superseded_by||item.superseded;
    const correction=amended?item.superseded_by:item.supersedes;
    if(edit){
      const history=node("button","correction-reference edit-history","Edited");
      history.type="button";history.title="View edit history · Message #"+edit.original;history.ariaLabel="Edited · "+history.title;
      history.onclick=()=>edits.inspect(item,container);
      byline.append(history);
    }else if(correction||amended){
      const label=amended?"Amended":"Correction",mark=node("small","");
      if(container===box&&active?.owner&&!item.held&&Number.isSafeInteger(correction)){
        const jump=node("button","correction-reference",label);
        jump.type="button";jump.title=(amended?"Open correction":"Open original message")+" · Message #"+correction;
        jump.ariaLabel=label+" · "+jump.title;
        jump.onclick=()=>openQuote(correction,article,"Back to message");
        mark.append(jump);
      }else mark.textContent=label;
      byline.append(mark);
    }
    const bubble=node("div","bubble");
    if(item.subject&&!human)bubble.append(node("strong","",item.subject),node("br"));
    if(item.reply&&(!list.root||item.reply.id!==list.root.id)){
      const back=node("button","quote");back.dataset.quote=item.reply.id;
      const quoted=quote(item.reply,display);
      back.append(quoted);back.title="View quoted message";
      if(Number.isSafeInteger(item.reply.id+1)&&item.reply.id>0){
        // The authored preview is not the identity of the quoted destination.
        // Distinguish the actual reference before any authored text.
        back.title+=" · Message #"+item.reply.id;
        back.ariaLabel=[back.title,quoted.firstElementChild.textContent,quoted.lastElementChild.textContent].join(" · ");
      }
      back.onclick=()=>{
        if(container===box)return openQuote(item.reply.id,article);
        const origin=messageAt(container,item.reply.id);
        if(!origin&&list.root)return openDiscussion(list.root.id,item.reply.id);
        if(!origin){hint("This message is on another page. Use Earlier messages or Back to latest.");return;}
        focusMessage(origin,Math.max(0,(container.clientHeight-origin.offsetHeight)/2));
      };
      bubble.append(back);
    }
    let documents;
    if(item.media?.length){
      const frames=node("div","frames");
      for(const file of item.media){
        if((file.filename!==undefined||file.sha256!==undefined)&&!isDocument(file))continue;
        const frame=files.render(item,file);frame.dataset.file=file.id;
        if(isDocument(file)&&Number.isInteger(file.slot))frame.dataset.fileSlot=String(file.slot);
        frames.append(frame);
      }
      if(item.media.every(isDocument)){
        frames.classList.add("document-list");
        frames.setAttribute("role","group");frames.ariaLabel=countLabel(frames.children.length,"attachment");
        documents=frames;
      }
      else bubble.append(frames);
    }
    if(item.app_card&&!item.held){
      // A projected summary remains readable if the optional module fails.
      // Treat it strictly as text, never as references or a link preview.
      if(apps())apps().card(bubble,item,container!==box);
      else bubble.append(node("p","",item.app_card.summary||item.body));
    }else{
      const body=answerWithSources(item.body),link=linkPreview(body);
      if(active?.owner&&!item.held&&!item.simulated)references?.(body);
      bubble.append(body);
      if(link)bubble.append(link);
    }
    // Keep a file's short answer ahead of its supporting material.
    if(documents)bubble.append(documents);
    article.append(bubble);
    const delivery=meetReceipt(item,list);
    if(delivery)article.append(node("small","meet-delivery",delivery));
    return article;
  }
  function threadTime(stamp,date,day,shortTime){
    const when=date.toDateString()===day?shortTime(date):shortTime.day(date);
    statusText(stamp,(stamp.dataset.threadEdited?"· Updated ":"· Last reply ")+when);
    const link=stamp.parentElement;
    if(link?.classList.contains("thread-summary")){
      const label=link.querySelector("strong").textContent+" "+stamp.textContent+" · Message #"+link.dataset.root;
      if(link.ariaLabel!==label)link.ariaLabel=label;
    }
  }
  function threadLink(article,id,info,day,shortTime){
    const link=article.querySelector(".thread-open, .thread-summary")||node("button");
    link.type="button";link.setAttribute("aria-controls","side-discussion");link.dataset.root=id;
    link.onclick=()=>openDiscussion(id);
    const prior=link.classList.contains("thread-open");
    if(!info?.count){
      if(prior)return;
      link.className="thread-open";
      link.ariaLabel="Reply in thread";
      link.textContent="Reply";
      messageAction(article,link,"M8 15H6a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3h12a3 3 0 0 1 3 3v5a3 3 0 0 1-3 3h-5l-5 5z",true);
    }else{
      if(link.closest(".message-actions")){
        const menu=link.parentElement;
        if(document.activeElement===link)menu.previousElementSibling.focus({preventScroll:true});
        if(menu.matches(":popover-open"))menu.hidePopover();
        link.removeAttribute("role");link.removeAttribute("tabindex");article.append(link);
      }
      const faces=node("span","thread-faces"),date=new Date(info.updated_at*1000);
      faces.ariaHidden="true";
      for(const who of info.participants){
        const face=node("span","thread-face",avatarInitials(author(who),{compact:true}));
        face.dataset.author=who;face.title=author(who);faces.append(face);
      }
      const stamp=node("time");
      if(info.edited)stamp.dataset.threadEdited="1";
      stamp.title=date.toLocaleString();stamp.dateTime=date.toISOString();
      link.className="thread-summary";link.removeAttribute("aria-label");link.removeAttribute("title");
      link.replaceChildren(faces,node("strong","",info.count+(info.count===1?" reply":" replies")),stamp);
      threadTime(stamp,date,day,shortTime);
    }
    if(!link.parentNode)article.append(link);
    if(prior!==link.classList.contains("thread-open")&&article.querySelector(".response-actions"))responseActions(article);
  }
  function draw(list,decorate,visible,restore){
    edits.observe(list,box);
    const current=list.group?.people||[];
    fitDraft();
    // Updating the channel header or recipients can move the editor without
    // resizing it. Honor the same reader and focus checks as a resize.
    editor.schedule();
    people=new Map([...Object.entries(list.names||{}),...current.map(p=>[p.id,p.name])]);
    humanPortraits=new Map(current.map(p=>[p.id,p.portrait]));
    const next=[...(list.group?.members||[]),...current.map(p=>p.id)];
    if(!ready()||JSON.stringify(next)!==JSON.stringify(members)||!$("audience").hidden) dismiss();
    members=next;
    const allowReply=!input.readOnly&&!$("send").hidden&&$("audience").hidden;
    if(active?.anchor){
      if(allowReply&&document.activeElement===active.anchor&&!$("detail").dataset.side)input.focus({preventScroll:true});
      active.anchor=null;
    }
    showDelivery();
    const changes=list.group?.changes||[];
    const names=new Set([...next,...list.items.map(i=>i.member_id),...changes.flatMap(c=>[c.actor,...c.members])]);
    const shell=apps();
    shell?.updateQuestion(list);
    const key=JSON.stringify([list.items,list.directions,allowReply,changes,list.names,Array.from(names,author),!!shell,list.group?.revision]);
    const today=new Date().toDateString(),shortTime=shortTimeFormatter(),format=shortTime.key();
    const same=key===signature,formatChanged=format!==displayFormat;
    if(same){
      if(today!==threadDay||formatChanged){
        for(const stamp of box.querySelectorAll(".thread-summary > time")){
          const date=new Date(stamp.dateTime);
          if(formatChanged){
            const title=date.toLocaleString();
            if(stamp.title!==title)stamp.title=title;
          }
          threadTime(stamp,date,today,shortTime);
        }
        threadDay=today;
      }
      // Changing zones can split or join days, even with identical posts.
      if(!formatChanged){repaintFaces();restore?.();return;}
    }
    // A new history pager can resize the log before this draw. Use that
    // earlier position once, while the exact replacement is still known.
    restore??=rememberPosition(box);
    const answers=shell?.rememberResponses(box);
    const action=document.activeElement;
    // A first reply can replace the hovered shortcuts while their message stays.
    const origin=box.contains(action)&&action.matches("article[data-message],.message-more,.response-actions button,.edit-history,.quote,.linked-task")&&action.closest("article");
    const summary=box.contains(action)&&action.matches(".thread-summary");
    const pending=origin&&action.dataset.returnAction;
    const returnTo=summary?Number(action.dataset.root):origin&&Number(origin.dataset.original||origin.dataset.message);
    const reveal=returnTo&&(action===visible||elementPlacement(action)?.full);
    // Fold only replies the server has associated with a real group root.
    // Keep the first row for an off-page root, so it stays easy to reach.
    const group=active?.group&&list.group&&openDiscussion,shown=new Set();
    const posts=displayPosts(list.items);
    const rows=group?posts.filter(item=>{
      const root=item.discussion?.root||revision(item)?.original||item.id;
      if(!root)return true;
      if(shown.has(root))return false;
      shown.add(root);return true;
    }):posts;
    // A changing reply count should never interrupt playback on the root.
    const previous=new Map(Array.from(box.children,n=>[n.key,n]));
    const occurrences=new Map();
    // Passive readouts have no message action, but their selected text also
    // belongs to the reader. Retain only the same exact caption/occurrence.
    function passiveMarker(kind,identity,caption,title=""){
      const signature=JSON.stringify([kind,identity,caption]),number=occurrences.get(signature)||0;
      occurrences.set(signature,number+1);
      const key=signature+":"+number,marker=previous.get(key)||node("p",kind,caption);
      marker.key=key;
      if(marker.title!==title)marker.title=title;
      return marker;
    }
    const lines=rows.map((item,i)=>{
      const {discussion,app_card,tasks,...content}=item;
      const original=revision(item)?.original||item.id;
      if(group&&discussion&&discussion.root!==original){
        const name=author(discussion.member_id);
        const key=JSON.stringify(["excerpt",discussion.root,discussion.member_id,name,discussion.body]);
        const excerpt=previous.get(key)||node("article","thread-origin");
        if(!previous.has(key)){
          excerpt.key=key;
          excerpt.dataset.threadRoot=discussion.root;
          sender(excerpt,discussion.member_id,name);
          const head=node("div","message-head");
          head.append(setMemberName(node("strong"),name));
          excerpt.append(head,node("p","thread-excerpt",quoteText(discussion.body)));
        }
        if(!same)threadLink(excerpt,discussion.root,discussion,today,shortTime);
        return excerpt;
      }
      // The recognized receipt is passive, but its presence also retires
      // Edit. Keep that distinction in the exact row key, not its caption.
      const delivery=meetReceipt(item,list);
      if(delivery)content.meet_delivery=true;
      const id=JSON.stringify([item.id||i,content,shell?!!app_card:app_card?.summary,list.directions?.[item.id],author(item.member_id),
        item.reply&&author(item.reply.member_id),allowReply,!!list.group?.status?.restore_required,app_card&&list.group?.revision,!!delivery]);
      const article=previous.get(id)||renderPost(item,list,box,viewer,allowReply,shortTime);
      if(delivery&&previous.has(id))statusText(article.querySelector(":scope > .meet-delivery"),delivery);
      if(formatChanged&&previous.has(id))refreshPostTime(article,item,list,shortTime);
      if(!same&&app_card&&previous.has(id))shell?.updateCard(article,app_card);
      article.key=id;
      if(!same&&group&&item.id&&!item.held&&!item.inferred&&!item.simulated&&(!item.kind||item.kind==="group"))
        threadLink(article,original,discussion,today,shortTime);
      return article;
    });
    // A marker is ordered after the last post visible when membership changed.
    // It is never a selectable reply target or a separate unread message.
    for(const change of [...changes].reverse()){
      const who=memberDisplayName(author(change.actor)),others=change.members.filter(id=>id!==change.actor);
      const names=others.map(id=>memberDisplayName(author(id))).join(", ");
      const verb=change.action==="created"?"created the channel"+(names?" with "+names:""):
        change.action==="left"?"left the channel":change.action==="removed"?
        (names?"removed "+names:"left the channel"):(names?"added "+names:"joined the channel");
      const caption=change.action==="concluded"?
        (change.actor?"Concluded · Everyone agreed":"Concluded · Everyone left"):
        change.action==="checked"?who+" asked "+names+" for an update":who+" "+verb;
      const marker=passiveMarker("membership",[change.revision,change.after_event,change.created_at,change.actor,change.action,change.members],
        caption,new Date(change.created_at*1000).toLocaleString());
      const position=rows.findIndex(item=>item.id>change.after_event);
      lines.splice(position<0?rows.length:position,0,marker);
    }
    const entries=[];
    // One changed history page can span many days. Keep the current local
    // date format for this synchronous draw instead of constructing it per day.
    let index=0,day,dayFormat;
    for(const line of lines){
      if(line.tagName==="ARTICLE"){
        const date=new Date(rows[index++].created_at*1000);
        if(Number.isFinite(date.getTime())&&date.toDateString()!==day){
          day=date.toDateString();
          entries.push(passiveMarker("message-day",day,(dayFormat??=new Intl.DateTimeFormat([],{month:"short",day:"numeric",year:"numeric"})).format(date)));
        }
      }
      entries.push(line);
    }
    entries.push(...unsent.keys());
    for(const old of Array.from(box.children))if(!entries.includes(old)){
      for(const file of old.querySelectorAll(".chat-file"))file.release();
      // If a refresh retires the active command, keep keyboard focus in
      // the reader. A replacement row may have different permissions.
      const focused=document.activeElement;
      if(old.contains(focused)&&focused.closest(".message-actions,.apps-inline,.correction-reference:not(.edit-history)")){
        box.tabIndex=-1;box.focus({preventScroll:true});
      }
      old.remove();
    }
    entries.forEach((article,i)=>{if(box.children[i]!==article)box.insertBefore(article,box.children[i]||null);});
    answers?.();
    if(!entries.length)box.append(node("p","empty",active?.group?"No messages yet.":"Your private conversation will appear here."));
    // Task chips affect row height. Finish the row before restoring the
    // anchor or the latest lines can be pushed below the composer.
    repaintFaces();
    decorate(box,posts);
    // Edits and thread updates can replace the row after its launcher has
    // regained focus. Follow the same message or thread, never a neighbour.
    const inline=(summary||pending===String(returnTo))&&box.querySelector('.thread-summary[data-root="'+returnTo+'"]');
    if(returnTo&&(document.activeElement===document.body||inline&&document.activeElement===action)){
      const row=messageAt(box,returnTo)||box.querySelector('article[data-original="'+returnTo+'"]');
      const quoted=action.matches(".quote"),quoteId=Number(action.dataset.quote);
      const replacement=summary||inline?inline:
        action===origin?row:action.matches(".linked-task")?
          [...row?.querySelectorAll(":scope > .linked-task")||[]].find(chip=>chip.dataset.workLink===action.dataset.workLink):
        row?.querySelector(quoted?".quote":action.matches(".edit-history")?".edit-history":".message-more");
      // A source marker depends on the other quotes on this page. Compare
      // the authored lines separately, even if they contain separators.
      const sameLine=selector=>replacement.querySelector(selector).textContent===action.querySelector(selector).textContent;
      const next=replacement&&(!quoted||Number.isSafeInteger(quoteId)&&quoteId>0&&
        replacement.dataset.quote===action.dataset.quote&&sameLine(".quoted > strong")&&sameLine(".quoted > span"))?replacement:box;
      if(next===box||next===row)next.tabIndex=-1;
      // Restore the offset before observers sample focus in the new row.
      restore(next===box?null:next);
      if(reveal&&next!==box&&!elementPlacement(next)?.full)next.scrollIntoView({block:"nearest",behavior:"instant"});
      next.focus({preventScroll:true});
      if(pending&&next.matches(".message-more"))next.dataset.returnAction=pending;
    }else restore();
    signature=key;threadDay=today;displayFormat=format;
    // A hold also withdraws the quote from a draft waiting for its
    // receipt or parked for later restoration.
    const held=item=>item&&list.items.some(i=>i.id===item.id&&i.held);
    for(const draft of [sending,...unsent.values()])if(held(draft?.quote))draft.quote=null;
    if(held(target)){
      // A passive hold retires the quote, not the owner's newer reading
      // or editing focus. Only a focused control in that quote needs a return.
      reply(null,$("quote").contains(document.activeElement));
      hint("The quoted message is on hold. Your draft is still here.");
    }else if(target&&list.items.some(i=>i.id===target.id&&(i.superseded||i.superseded_by))){
      // A quote pins its exact event, including across a lost send receipt.
      // Rebinding it to a newer edit would silently create a second delivery.
      const byline=$("quote").querySelector("strong");
      if(byline)byline.textContent=memberDisplayName(author(target.member_id))+" · Earlier version";
    }
  }
  function capture(){
    const files=media.list(),raw=input.value;
    if(files.some(f=>f.failed)){
      $("remove-failed").focus();
      return;
    }
    const size=messageSize(raw);
    if(size.over||size.invalid){resize();input.focus();return;}
    if(files.length&&!media.available(files)){
      hint("Preview access changed. Remove the attachments or wait for access to return.");
      return;
    }
    const body=!size.empty?raw:attachmentCaption(files);
    if(!body||active?.group&&!size.empty&&!validTags(body))return;
    const selectedMentions=active?.group?mentions.selected(msg=>{hint(msg);input.focus();}):[];
    if(selectedMentions===null)return;
    const quote=target,visit=draftVisit;
    const citations=activeReferences(),submitted={raw,files,quote,cited:new Map(cited),mentions:mentions.snapshot()};
    let row;
    function forget(){
      if(!row)return;
      unsent.delete(row);row.remove();row=null;
    }
    function restore(){
      forget();
      input.value=raw;cited=submitted.cited;draftVisit=visit;mentions.restore(submitted.mentions);
      if(submitted.edited){
        if(files.length)media.restore(files);
        if(submitted.quote)reply(submitted.quote,false);
      }
      submitted.edited=false;resize();
    }
    return {
      visit:files.length?null:visit,
      fields:{body,...(selectedMentions.length?{mentions:selectedMentions}:{}),...(citations.length?{citations}:{}),...(target?{reply_to:target.id}:{}),...(files.length?{media:files.map(f=>f.id)}:{}),
              ...(active?.channel&&files.some(f=>!f.document)?{share_previews:true}:{}),
},
      separateDraft:()=>submitted.edited,
      changed(){
        const current=media.list();
        return !submitted.edited&&(input.value!==raw||target?.id!==quote?.id||
          current.length!==files.length||files.some((f,i)=>current[i]!==f)||
          JSON.stringify(mentions.snapshot())!==JSON.stringify(submitted.mentions)||
          JSON.stringify(activeReferences())!==JSON.stringify(citations));
      },
      freshMedia(replace){
        return files.map(f=>{
          if(replace(f.id)){f.id=crypto.randomUUID();f.next=0;}
          return f.id;
        });
      },
      restart(){media.lockRemoval(files,false);for(const f of files)f.next=0;},
      dispatched:()=>media.lockRemoval(files,true),
      upload:async valid=>!files.length||media.upload(files,valid),
      sending(){
        dismiss();sending=submitted;
      },
      failed(uncertain,resume){
        media.lockRemoval(files,false);
        if(!submitted.edited&&input.value!==raw)nextDraft();
        sending=null;
        if(!submitted.edited)return;
        if(!input.value&&!target&&!media.list().length)restore();
        else{
          // Never overwrite the next draft or present an unconfirmed copy
          // as a saved post. These rows live only in this open chat.
          row=node("article","unsent");
          const head=node("div","message-head"),remove=node("button","icon","×");
          remove.type="button";remove.ariaLabel="Dismiss unsent copy";
          remove.onclick=()=>{
            if(document.activeElement===remove){box.tabIndex=-1;box.focus({preventScroll:true});}
            forget();clearFirst();if(files.length)media.discard(files);
          };
          head.append(node("strong","",uncertain?"Delivery unconfirmed":"Not sent"),remove);
          row.append(head,node("p","bubble",raw||body));
          const recover=node("button","quiet","Restore draft");
          recover.type="button";
          if(files.length){
            // Parked copies need the same local file identity as the active
            // composer. A stable draft number also distinguishes two pastes
            // with the same authored name, without exposing a request key.
            const ordinal="Draft "+(++unsentMediaSerial),label=node("p","bubble",ordinal);
            const names=media.labels(files).map(label=>label.name);
            for(const name of names){
              const value=node("bdi","",name);value.dir="auto";label.append(" · ",value);
            }
            row.append(label);
            const context=[ordinal,...names].join(" · ");
            remove.ariaLabel="Dismiss unsent copy · "+context;
            recover.ariaLabel="Restore draft · "+context;
          }else{
            // Keep the original quote identity, not the possibly withdrawn
            // quote text or a promise that the current quote can be restored.
            submitted.textOrdinal=++unsentTextSerial;
            submitted.originalQuote=Number.isSafeInteger(quote?.id)&&quote.id>0?quote.id:null;
            submitted.markParked=label=>{
              submitted.parkedLabel=label;
              recover.before(node("p","bubble",label));
              remove.ariaLabel="Dismiss unsent copy · "+label;
              recover.ariaLabel="Restore draft · "+label;
            };
          }
          recover.onclick=()=>{
            if(busy()||!active?.owner||input.readOnly||input.disabled)return;
            if(input.value||target||media.list().length)return clearFirst("Send or clear the current draft first.");
            clearFirst();
            if(!resume())return hint("Check the previous delivery before restoring this draft.");
            restore();input.focus();
          };
          row.append(recover);
          unsent.set(row,submitted);
          if(!files.length){
            // The body already distinguishes ordinary text drafts. Only
            // matching bodies need an extra recovery identity; once named,
            // a surviving draft keeps that exact marker as siblings retire.
            const textDrafts=[...unsent.values()].filter(d=>d.markParked),matches=textDrafts.filter(d=>d.raw===raw);
            if(matches.length>1){
              const used=new Set(textDrafts.map(d=>d.parkedLabel).filter(Boolean));
              for(const d of matches)if(!d.parkedLabel){
                const context=d.originalQuote?"Original quote · Message #"+d.originalQuote:"No original quote";
                const numbered=used.has(context)||matches.filter(other=>other.originalQuote===d.originalQuote).length>1;
                const label=numbered?"Text draft "+d.textOrdinal+(d.originalQuote?" · "+context:""):context;
                d.markParked(label);used.add(label);
              }
            }
          }
          box.append(row);box.scrollTop=box.scrollHeight;
        }
      },
      saved(){
        sending=null;forget();
        if(!submitted.edited&&input.value===raw){dismiss();input.value="";cited.clear();mentions.clear();resize();}
        if(!submitted.edited&&target&&target===quote)reply(null,false);
        media.discard(files);
        box.scrollTop=box.scrollHeight;
      }
    };
  }
  function presence(roster,selected,thread,memberLabels){
    if(!active)return;
    // A header repaint can briefly give the chat and picker extra height
    // in WebKit. Keep both offsets, including a deliberate reader scroll.
    const top=emojiReader&&pane.scrollTop,row=emojiReader&&tray.scrollTop;
    const p=roster.get(selected);
    const phase=speaking===selected?"Speaking":p?.live?.map(job=>job.label).join(" · ");
    if(p&&p.name!==active.title){
      active.title=p.name;
      setMemberName($("person"),p.name);text("chat-avatar",avatarInitials(p.name));
      fitDraft();
    }
    if(p)$("chat-avatar").dataset.hue=avatarHue(selected);
    paintPortrait($("chat-avatar"),p?.portrait);
    repaintFaces();
    const detail=!thread&&p?memberLabels?.get(p.id)||"":"";
    if(p){
      const status=p.independent?(sharedVoice()?"Independent worker · Studio voice":
        sharedMeet()?"Independent worker · Meet":
        media.visual()?"Independent worker · Previews":
        sharedVoice()===false?"Independent worker · Text & files":"Independent worker"):
        phase||(!p.live&&p.working?"Working now":memberRole(p));
      statusText($("sector"),status);$("sector").title=status;
    }else if(active.independent){statusText($("sector"),"Former member");$("sector").removeAttribute("title");}
    if(!active.group)identifyContact(detail?memberIdentity(p,detail)||p.id:
      thread&&active.privateMarker?.thread===thread?active.privateMarker.identity:"");
    $("sector").classList.toggle("independent",!!p?.independent);
    $("sector").classList.toggle("live",!!phase);
    fitProfile();
    if(top&&pane.scrollTop!==top)pane.scrollTop=top;
    if(row&&tray.scrollTop!==row)tray.scrollTop=row;
  }
  return {reset,begin,channelIdentity,markChannel,markPrivate,draw,renderPost,validTags,capture,addCitation,hasDraft,plainDraft,restorePlain,resize,presence,page,showDelivery,previews,previewPost,focusComposer,closePickers,
          revealComposer:()=>editor.reveal(input),
          speaker:id=>{speaking=id;}};
}
