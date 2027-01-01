import { $, node, text, setMemberName, memberDisplayName, channelTitle, channelDisambiguators, identitySuffixes, line, watchReaderScroll, elementPlacement, watchFreshTabLanding, ownedReader, statusText, authoredDisplayName } from "./ui.js";

function decisionLabel(title){
  if(!title)return "Decision needed";
  return title==="Decision needed"||title.startsWith("Decision needed · ")?title:"Decision needed · "+title;
}

// One inbox per owner, shared across browsers. Only a local opt-in and numeric
// notification watermark live on this device. Never put chat text in OS alerts.
export function inboxPanel({api,owner,name,open,reading,refresh,canSwitch,version,unread}){
  const dialog=$("chat-inbox"),alerts=new Map(),reads=new Map(),sent=new Map();
  const opt="studio.chat.alerts",mark="studio.chat.last",list=$("inbox-items"),readingMarks=new WeakMap();
  let current=[],ready=false,hiddenTimer,serial=0,rendered="",cleanupSeq=0;
  let unavailable=false,watching=null,releaseLock,offpage=0,permissionRequest=null,railReturn=null,workReturn=false;
  const rowMotion=new WeakSet(),listReader=watchReaderScroll({
    events:dialog,focused:()=>list.contains(document.activeElement)&&document.activeElement.dataset.thread?document.activeElement:null,
    position:()=>list.scrollTop+dialog.scrollTop,
    limit:()=>Math.max(0,list.scrollHeight-list.clientHeight)+Math.max(0,dialog.scrollHeight-dialog.clientHeight)
  });
  function supported(){return !unavailable&&typeof Notification==="function"&&typeof Notification.requestPermission==="function";}
  function enabled(){
    try{return supported()&&Notification.permission==="granted"&&localStorage.getItem(opt)==="1";}catch{return false;}
  }
  function permissions(message="",allowReveal=true){
    const btn=$("inbox-notify"),hint=$("inbox-hint"),pending=!!permissionRequest;
    const ok=supported()&&Notification.permission!=="denied",on=enabled();
    const retiring=!pending&&!ok&&dialog.open&&document.activeElement===btn;
    const wasVisible=retiring&&allowReveal&&fullyVisible(btn);
    btn.disabled=!pending&&!ok;
    if(pending)btn.setAttribute("aria-disabled","true");else btn.removeAttribute("aria-disabled");
    btn.setAttribute("aria-pressed",String(on));
    btn.textContent=pending?"Waiting…":on?"Alerts on":"Enable alerts";
    const note=pending?"Waiting for browser notification permission…":
      unavailable?"Browser alerts are unavailable. Your inbox still works.":
      !supported()?"Use this inbox to see new messages.":
      !ok?"Allow notifications in your browser’s site settings to enable alerts.":
      message||"Browser alerts work while Studio is open. Message text stays private.";
    if(hint.textContent!==note)hint.textContent=note;
    // A denial can retire the exact focused control; do not follow a reader
    // who already moved to another part of the inbox or closed it.
    if(retiring&&[btn,document.body].includes(document.activeElement)){
      hint.focus({preventScroll:true});if(wasVisible&&document.activeElement===hint)reveal(hint);
    }
  }
  $("inbox-notify").onclick=async()=>{
    if(!owner()||permissionRequest)return;
    const failed="Browser alerts are unavailable. Your inbox still works.";
    if(enabled()){
      try{localStorage.removeItem(opt);closeAlerts();permissions();}
      catch{permissions(failed);}
      return;
    }
    if(!supported()||Notification.permission==="denied"){permissions();return;}
    const request={};permissionRequest=request;permissions();
    const scroll=dialog.scrollTop;let message="";
    try{
      const granted=Notification.permission==="granted"||await Notification.requestPermission()==="granted";
      if(permissionRequest!==request||!owner())return;
      if(granted){
        localStorage.setItem(mark,String(current[0]?.id||0));
        localStorage.setItem(opt,"1");
      }else message="Alerts were not enabled. Try again when you’re ready.";
    }catch{message=failed;}
    finally{
      if(permissionRequest===request){
        permissionRequest=null;if(owner())permissions(message,dialog.scrollTop===scroll);
      }
    }
  };
  function closeAlerts(){
    for(const alert of alerts.values())alert.close();
    alerts.clear();
  }
  async function jump(row){
    window.focus();
    if(!owner())return;
    if(!canSwitch(row.thread)){
      const hint=$("inbox-hint");
      text("inbox-hint","Finish the current conversation before opening this message.");
      // Make the current refusal visible without transferring focus from
      // the chosen row. A notification outside the dialog must not scroll it.
      if(dialog.open&&hint.getClientRects().length)reveal(hint);
      return;
    }
    const active=document.activeElement;
    const railDecision=row.kind==="decision"&&!dialog.open&&active.dataset.inbox===row.thread&&
      ($("rail-priority").contains(active)||$("rail-summary").contains(active));
    railReturn=null;
    if(dialog.open)dialog.close();
    open(row,railDecision);
  }
  // A hidden tab may poll first. Publish the open conversation only while
  // it is focused at the latest message. The shared lock dies with the tab.
  function release(){releaseLock?.();releaseLock=null;watching=null;}
  function presence(){
    if(!navigator.locks?.query)return;
    const key=owner()&&enabled()?reading():null;
    if(key===watching)return;
    release();
    if(!key)return;
    watching=key;
    const open=new Promise(resolve=>{releaseLock=resolve;});
    navigator.locks.request("studio-reading-"+key,{mode:"shared"},()=>open).catch(()=>{});
  }
  function announce(){
    if(!current.length||!enabled())return;
    const work=async()=>{
      const active=await navigator.locks?.query?.().catch(()=>null);
      if(!owner()||!enabled()||!current.length)return;
      // A queued browser lock can outlive the unread projection that
      // requested it. Only announce the latest accepted current heads.
      const rows=current;
      const previous=Number(localStorage.getItem(mark)||0);
      if(rows[0].id<=previous)return;
      localStorage.setItem(mark,String(rows[0].id));
      for(const row of rows){
        if(row.id<=previous)break;
        if(reading()===row.thread||row.id<=(reads.get(row.thread)||0)||
           active?.held.some(lock=>lock.name==="studio-reading-"+row.thread))continue;
        const message=row.kind==="decision"?"Your decision is needed":
          row.kind==="dm"?"New direct message":row.kind==="mention"?"You were mentioned":"New reply to you";
        let alert;
        try{alert=new Notification("Syscoin Studio",{body:message,tag:"studio-"+row.thread});}
        catch{unavailable=true;permissions();release();return;}
        alerts.get(row.thread)?.close();
        alerts.set(row.thread,alert);
        alert.onclick=()=>{alert.close();jump(row);};
        alert.onclose=()=>{if(alerts.get(row.thread)===alert)alerts.delete(row.thread);};
      }
    };
    try{
      if(navigator.locks)navigator.locks.request("studio-inbox",work).catch(()=>{});
      else work().catch(()=>{});
    }catch{/* The durable inbox remains usable when site storage is disabled. */}
  }
  // The list scrolls inside the dialog. A focused row may deliberately be
  // clipped or outside its scrollport while the operator reads another row.
  function scrollBounds(box){
    const r=box.getBoundingClientRect();
    return {top:Math.max(0,r.top+box.clientTop),bottom:Math.min(innerHeight,r.bottom-box.clientTop)};
  }
  function fullyVisible(target){
    const r=target.getBoundingClientRect();
    return [list,dialog].filter(box=>box.contains(target)).every(box=>{
      const {top,bottom}=scrollBounds(box);
      return r.top>=top&&r.bottom<=bottom;
    });
  }
  function reveal(target){
    if(fullyVisible(target))return;
    target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    // Nearest scrolling can leave a fractional edge clipped in either
    // scrollport, even when the row or Close button fits.
    for(const box of [list,dialog]){
      if(!box.contains(target))continue;
      const r=target.getBoundingClientRect(),{top,bottom}=scrollBounds(box);
      if(r.height>bottom-top)continue;
      const delta=r.top<top?Math.floor(r.top-top):r.bottom>bottom?Math.ceil(r.bottom-bottom):0;
      if(delta&&Math.abs(delta)<=1)box.scrollTop+=delta;
    }
  }
  function readingClip(){
    const a=scrollBounds(list),b=scrollBounds(dialog),l=list.getBoundingClientRect(),d=dialog.getBoundingClientRect();
    return {top:Math.max(a.top,b.top),bottom:Math.min(a.bottom,b.bottom),
      left:Math.max(0,l.left+list.clientLeft,d.left+dialog.clientLeft),
      right:Math.min(innerWidth,l.left+list.clientLeft+list.clientWidth,d.left+dialog.clientLeft+dialog.clientWidth)};
  }
  // A fresh keyboard traversal of an oversized Inbox row should begin at its
  // actual first name line, not the browser's center of the entire wrapped row.
  watchFreshTabLanding(dialog,{current:()=>dialog.open,close:true,allowAlt:true,
    accept:target=>target.matches("#inbox-items > .lineitem:focus-visible")},target=>{
    const title=target.querySelector(":scope > .copy > strong"),clip=readingClip(),r=target.getBoundingClientRect();
    if(!title||r.height<=clip.bottom-clip.top)return;
    const range=new Range();range.selectNodeContents(title);
    const first=[...range.getClientRects()].find(box=>box.width>0&&box.height>0);
    if(!first||first.top>=clip.top&&first.bottom<=clip.bottom)return;
    title.scrollIntoView({block:title.getBoundingClientRect().height<=clip.bottom-clip.top?"center":"start",inline:"nearest",behavior:"instant"});
  });
  // An offscreen keyboard selection is not the record the reader is
  // looking at. Retain a unique, actually visible, unchanged head only.
  function readingMarkers(prior,moved=false){
    const clip=readingClip(),r=prior?.getBoundingClientRect();
    // Preserve the existing clipped-row behavior until actual reader motion.
    // An old focused row can move while the reader is looking elsewhere.
    if(!moved&&r&&r.bottom>clip.top&&r.top<clip.bottom)return [];
    const rows=[...list.querySelectorAll("button[data-thread]")],markers=[];
    for(const row of rows){
      if(moved&&row===prior)continue;
      const b=row.getBoundingClientRect(),top=Math.max(b.top,clip.top),bottom=Math.min(b.bottom,clip.bottom),
        left=Math.max(b.left,clip.left),right=Math.min(b.right,clip.right);
      if(top>=bottom||left>=right||!row.contains(document.elementFromPoint((left+right)/2,(top+bottom)/2)))continue;
      const thread=row.dataset.thread,key=readingMarks.get(row)?.reading;
      if(key!==undefined&&rows.filter(el=>el.dataset.thread===thread).length===1)markers.push({thread,key,top:b.top,clipTop:clip.top,centered:row.contains(document.elementFromPoint((clip.left+clip.right)/2,(clip.top+clip.bottom)/2))});
    }
    return markers;
  }
  function restoreReadingMarker(rows,markers,preferCenter=false){
    const retained=[];
    for(const anchor of markers){
      const matches=rows.filter(row=>row.dataset.thread===anchor.thread);
      if(matches.length===1&&readingMarks.get(matches[0])?.reading===anchor.key)retained.push({anchor,row:matches[0]});
    }
    if(!retained.length)return;
    const {anchor,row}=retained[0];
    const delta=row.getBoundingClientRect().top-anchor.top;
    if(Math.abs(delta)>1)list.scrollTop+=delta;
    // A changing unread-count notice moves the nested list's visible window.
    // Old screen coordinates can then leave an unchanged reading row wholly
    // clipped. Keep the relative window instead when its central exact marker is lost.
    const clip=readingClip(),shift=clip.top-anchor.clipTop;
    const central=preferCenter&&retained.find(item=>item.anchor.centered);
    const middle=(central||retained[Math.floor(retained.length/2)]).row,r=middle.getBoundingClientRect(),
      top=Math.max(r.top,clip.top),bottom=Math.min(r.bottom,clip.bottom),
      left=Math.max(r.left,clip.left),right=Math.min(r.right,clip.right);
    if(Math.abs(shift)>1&&(top>=bottom||left>=right||
       !middle.contains(document.elementFromPoint((left+right)/2,(top+bottom)/2)))){
      list.scrollTop-=shift;
    }
    // Even ordinary scroll restoration can round by half a pixel. Keep
    // the original marker across the notice so reconnects cannot add drift.
    return middle;
  }
  function updateCounts(total){
    // All decision rows are returned, even when there are more than 64
    // unread conversations. Subtract them from the durable total once.
    const decisions=current.filter(row=>row.kind==="decision");
    const messages=total-decisions.length;
    const pending=decisions.length?decisions.length+" open decision"+(decisions.length===1?"":"s"):"";
    const label=["Inbox",messages?messages+" unread":"",pending].filter(Boolean).join(", ");
    unread?.(total===null?null:{messages,decisions,rows:current,offpage,label,name,jump,directLabels});
    for(const [id,n] of [["work-count",decisions.length],["inbox-count",total]]){
      $(id).hidden=!n;text(id,n>99?"99+":n||"");
    }
    const work=$("work-count").closest("button");
    if(work){
      if(pending)work.title=work.ariaLabel="Work, "+pending;
      else {work.removeAttribute("title");work.removeAttribute("aria-label");}
    }
    $("open-inbox").title=label;
    $("open-inbox").setAttribute("aria-label",label);
    return decisions;
  }
  function render(total){
    const active=document.activeElement,prior=list.contains(active)?active:null;
    const focused=prior?.dataset.thread,moved=focused&&(rowMotion.has(prior)||listReader.focused()===prior);
    const decision=prior?.dataset.decisionIdentity;
    const wasVisible=prior&&fullyVisible(prior)&&!moved;
    const partlyVisible=prior&&!moved&&!wasVisible&&prior.matches(":focus-visible")&&elementPlacement(prior)?.visible;
    const scroll=dialog.open?list.scrollTop:0,outer=dialog.open?dialog.scrollTop:0;
    // At the very top, new unread heads should remain available immediately.
    const markers=dialog.open&&!wasVisible&&scroll>0?readingMarkers(prior,moved):[];
    const decisions=updateCounts(total);
    // The server returns only the newest conversation heads, not every
    // unread message. Explain the remainder without replacing focused rows.
    const windowStatus=$("inbox-window"),remainder=offpage===1?
      "1 unread message in another conversation is not shown in this list.":
      offpage>1?offpage+" unread messages in other conversations are not shown in this list.":"";
    if(windowStatus.textContent!==remainder)windowStatus.textContent=remainder;
    windowStatus.hidden=!remainder;
    const key=JSON.stringify([current.map(r=>[r.thread,r.id,r.kind,r.sender,r.count,name(r.sender),r.title]),!current.length&&!!offpage]);
    if(key===rendered){
      if(wasVisible&&document.activeElement===prior)reveal(prior);
      else if(dialog.open&&document.activeElement===active&&markers.length)
        restoreReadingMarker([...list.querySelectorAll("button[data-thread]")],markers);
      return;
    }
    rendered=key;
    const {directMarks,directLabel}=directLabels(current);
    // Keep decisions reachable above the newest conversations without
    // reordering the notification watermark's source.
    const groups=channelDisambiguators(current.filter(row=>row.thread.startsWith("group:"))
      .map(row=>({id:row.thread.slice(6),title:row.title||""})));
    // The Inbox can contain several independent questions from the same
    // agent. Reserve complete displayed decision labels, including an
    // authored title that already looks like an exact reference.
    const decisionRows=decisions.map(row=>({...row,id:row.thread}));
    const decisionMarks=identitySuffixes(decisionRows,row=>decisionLabel(row.title),row=>"Decision #"+row.thread.slice(9),{
      labels:(row,mark)=>[memberDisplayName(name(row.sender))+" "+line(decisionLabel(row.title),mark)]
    });
    const owned=focused&&document.activeElement===prior;
    // A pressed pointer need not focus its button. Keep that native press
    // attached to the same action even when another head moves above it.
    const held=list.querySelector(":scope > button:active")||(owned?prior:null);
    const heldAction=readingMarks.get(held)?.action;
    const ordered=[...decisions,...current.filter(row=>row.kind!=="decision")];
    // A receipt can remove earlier rows and expose older ones at the end.
    // Drop only the vanished rows when the survivors still lead the list.
    // The selection belongs to the open dialog, even when its Close button
    // has focus. Still require both ordered Range endpoints inside rows.
    const ownsReading=()=>dialog.open&&document.hasFocus()&&
      (document.activeElement===document.body||dialog.contains(document.activeElement));
    const selection=ownsReading()?document.getSelection():null;
    const selectedInboxRows=()=>{
      if(selection?.rangeCount!==1||selection.isCollapsed&&!selection.toString())return [];
      const range=selection.getRangeAt(0),children=[...list.children];
      const first=children.findIndex(row=>row.contains(range.startContainer));
      const last=children.findIndex(row=>row.contains(range.endContainer));
      if(first<0||last<first)return [];
      const rows=children.slice(first,last+1);
      return rows.every(row=>!!row.dataset.thread)?rows:[];
    };
    const selectedRows=selectedInboxRows();
    const selectedReading=selectedRows.length&&{
      anchor:selection.anchorNode,anchorOffset:selection.anchorOffset,
      focus:selection.focusNode,focusOffset:selection.focusOffset,text:selection.toString()
    };
    const live=new Set(ordered.map(row=>row.thread)),before=[...list.children];
    const kept=before.filter(el=>live.has(el.dataset.thread));
    if(kept.length<before.length&&kept.every((el,i)=>ordered[i]?.thread===el.dataset.thread))
      for(const el of before)if(!live.has(el.dataset.thread))el.remove();
    // A newer ordinary unread head can move to the front while every
    // other exact conversation head stays unchanged. Locate surviving
    // rows by their unique thread before comparing the existing action key.
    let priorThreads,currentThreads;
    if(ordered.some((row,i)=>list.children[i]&&list.children[i].dataset.thread!==row.thread)){
      priorThreads=new Map();currentThreads=new Map();
      for(const el of before){
        const thread=el.dataset.thread;
        if(thread)priorThreads.set(thread,priorThreads.has(thread)?null:el);
      }
      for(const row of ordered)currentThreads.set(row.thread,(currentThreads.get(row.thread)||0)+1);
    }
    const rows=ordered.map((row,i)=>{
      const groupId=row.thread.startsWith("group:")?row.thread.slice(6):"",groupMark=groups.get(groupId);
      const group=groupId?channelTitle(row.title,groupId,"",groupMark):row.title||"channel #"+row.thread.slice(6);
      const decision=row.kind==="decision"?line(decisionLabel(row.title),decisionMarks.get(row.thread)):null;
      const sender=name(row.sender),fields=[row.thread,row.id,row.sender,sender,row.kind,row.title,decision||group];
      // A receipt can change the count or remove another same-name head.
      // Keep the held action while reading anchors track the full label.
      const action=JSON.stringify(fields),mark=JSON.stringify([...fields,row.count,directMarks.get(row.thread)]);
      const sameThread=row.kind!=="decision"&&currentThreads?.get(row.thread)===1&&priorThreads.get(row.thread);
      const previous=heldAction===action?held:sameThread||list.children[i],saved=readingMarks.get(previous);
      if(previous&&saved?.action===action){
        if(saved.reading!==mark){
          if(row.kind==="dm")directLabel(previous.querySelector(".copy small"),row);
          const badge=previous.querySelector(":scope > .count");
          if(badge)statusText(badge,String(row.count));
          readingMarks.set(previous,{action,reading:mark});
        }
        return previous;
      }
      const button=node("button","lineitem"),copy=node("span","copy");
      button.dataset.thread=row.thread;
      // A conversation can keep its focus through a new head. A decision
      // may continue a keyboard visit only for the same exact question.
      if(row.kind==="decision")button.dataset.decisionIdentity=JSON.stringify([row.id,row.sender]);
      readingMarks.set(button,{action,reading:mark});
      const subtitle=node("small");
      if(row.kind==="dm")directLabel(subtitle,row);
      else if(row.kind==="decision"){
        const caption=decisionLabel(row.title),prefix="Decision needed";
        subtitle.append(prefix);
        if(caption.length>prefix.length)subtitle.append(" · ",node("bdi","",caption.slice(prefix.length+3)));
        const marker=decisionMarks.get(row.thread);
        if(marker){const exact=node("bdi","",marker);exact.dir="ltr";subtitle.append(" · ",exact);}
      }else if(groupId){
        const prefix=row.kind==="mention"?"Mentioned you in ":"Replied in ",title=authoredDisplayName(row.title||"");
        subtitle.append(prefix);
        if(title)subtitle.append(node("bdi","",channelTitle(title,groupId,"")));
        const mark=title?groupMark:group;
        if(mark){const exact=node("bdi","",mark);exact.dir="ltr";if(title)subtitle.append(" · ");subtitle.append(exact);}
      }else subtitle.textContent=(row.kind==="mention"?"Mentioned you in ":"Replied in ")+group;
      copy.append(setMemberName(node("strong"),sender),subtitle);
      button.append(copy);
      if(row.kind!=="decision")button.append(node("small","count",row.count));
      button.onclick=()=>jump(row);
      return button;
    });
    const next=rows.length?rows:[node("p","empty",offpage?"No unread conversations in this list.":"You’re caught up.")];
    // A held Inbox action belongs to its exact head. Keep unchanged rows
    // attached while another conversation changes; a new head or decision
    // revision still retires the old button and requires a fresh press.
    const retained=next.indexOf(held),reordered=next.some((row,i)=>row.parentElement===list&&list.children[i]!==row);
    if(reordered&&retained>=0){
      // Move only the surrounding heads. Reparenting the unchanged pressed
      // button itself would cancel its native held keyboard activation.
      for(const old of [...list.children])if(!next.includes(old))old.remove();
      for(let i=retained-1,after=held;i>=0;i--){
        const row=next[i];
        if(row.nextElementSibling!==after)after.before(row);
        after=row;
      }
      for(let i=retained+1,before=held;i<next.length;i++){
        const row=next[i];
        if(row.previousElementSibling!==before)before.after(row);
        before=row;
      }
    }else if(reordered){
      const keep=new Set(next);
      for(const old of [...list.children])if(!keep.has(old))old.remove();
      // The unchanged ordinary heads retain their relative newest-first
      // order. Insert new heads around them rather than replacing by index,
      // so an unchanged text node stays attached while the page reorders.
      let before=list.firstElementChild;
      for(const row of next){
        if(row===before)before=before.nextElementSibling;
        else list.insertBefore(row,before);
      }
    }else{
      for(const [i,row] of next.entries()){
        const old=list.children[i];
        if(old&&readingMarks.get(old)?.reading===readingMarks.get(row)?.reading&&old.isEqualNode(row))next[i]=old;
        else if(old)old.replaceWith(row);else list.append(row);
      }
      while(list.children.length>next.length)list.lastElementChild.remove();
    }
    // A removal may retarget a live Range to the list boundary. Do not
    // silently extend its copied text over another newly arrived head.
    // A collapsed report with nonempty copied text is still meaningful.
    if(selectedReading&&ownsReading()&&document.getSelection()===selection&&selection.rangeCount===1&&(!selection.isCollapsed||selection.toString())&&
       list.contains(selection.anchorNode)&&list.contains(selection.focusNode)){
      const localEndpoint=node=>node===list||selectedRows.some(row=>row.contains(node));
      if(localEndpoint(selection.anchorNode)&&localEndpoint(selection.focusNode)){
        const after=selectedInboxRows();
        if(selection.isCollapsed||selection.anchorNode!==selectedReading.anchor||selection.anchorOffset!==selectedReading.anchorOffset||
           selection.focusNode!==selectedReading.focus||selection.focusOffset!==selectedReading.focusOffset||
           selection.toString()!==selectedReading.text||
           after.length!==selectedRows.length||after.some((row,i)=>row!==selectedRows[i]))
          selection.removeAllRanges();
      }
    }
    if(dialog.open){
      list.scrollTop=scroll;dialog.scrollTop=outer;
    }
    if(owned&&(document.activeElement===prior||document.activeElement===document.body)){
      const equivalent=rows.includes(prior)?prior:rows.find(b=>b.dataset.thread===focused&&b.dataset.decisionIdentity===decision);
      const target=equivalent||$("inbox-close"),refocus=document.activeElement!==target;
      if(refocus)target.focus({preventScroll:true});
      if(document.activeElement===target){
        if(wasVisible||partlyVisible&&(target===$("inbox-close")||!elementPlacement(target)?.visible))reveal(target);
        else restoreReadingMarker(rows,markers);
      }
      // A passive replacement of the same row does not end its reader motion.
      // A real later focus change does.
      if(moved&&target===equivalent&&refocus&&document.activeElement===target){
        rowMotion.add(target);
        target.addEventListener("blur",()=>rowMotion.delete(target),{once:true});
      }
    }else if(!prior&&dialog.open&&document.activeElement===active)restoreReadingMarker(rows,markers);
  }
  // A briefing can resolve a former name between the two views' draws.
  // Compute the marks against the names each view is rendering now.
  function directLabels(rows){
    // Former members do not participate in the live roster's name marks.
    // Give otherwise identical direct conversation heads the existing
    // exact message reference, regardless of the changing unread count.
    const caption="Direct message",directRows=rows.filter(row=>row.kind==="dm").map(row=>({id:row.thread,message:row.id,sender:row.sender}));
    const directMarks=identitySuffixes(directRows,row=>memberDisplayName(name(row.sender)),row=>"Message #"+row.message,{
      labels:(row,mark)=>[memberDisplayName(name(row.sender))+" "+line(caption,mark)]
    });
    function directLabel(subtitle,row,withCount=false){
      const mark=directMarks.get(row.thread),count=withCount?" · "+row.count+" unread":"";
      if(subtitle.textContent===line(caption,mark)+count)return;
      // A count-only receipt preserves a selected message reference.
      if(withCount&&mark&&subtitle.querySelector("bdi")?.textContent===mark){
        subtitle.lastChild.data=count;return;
      }
      subtitle.textContent=caption;
      if(mark){const exact=node("bdi","",mark);exact.dir="ltr";subtitle.append(" · ",exact);}
      if(count)subtitle.append(count);
    }
    return {directMarks,directLabel};
  }
  function seen(){
    presence();
    const thread=reading(false);
    if(!thread||!owner()||!ready)return;
    const row=current.find(r=>r.thread===thread);
    if(!row||sent.has(thread))return;
    const inThread=$("detail").dataset.side==="discussion";
    const box=inThread?document.querySelector("#side-discussion .discussion-list"):$("messages");
    if(!box?.clientHeight)return;
    const last=row.id,post=box.querySelector('article[data-message="'+last+'"]');
    if(!post||(!inThread&&reading()!==thread&&post!==document.activeElement))return;
    const area=box.getBoundingClientRect(),bounds=post.getBoundingClientRect();
    if(bounds.bottom<=area.top||bounds.top>=area.bottom)return;
    sent.set(thread,last);
    api("seen",{thread,through:last}).then(()=>{
      if(!owner())return;
      reads.set(thread,Math.max(last,reads.get(thread)||0));
      const prior=current.find(r=>r.thread===thread);
      if(prior&&prior.id<=last){
        alerts.get(thread)?.close();
        current=current.filter(r=>r!==prior);
        render(current.reduce((sum,r)=>sum+r.count,offpage));
      }
    }).catch(()=>{}).finally(()=>sent.delete(thread));
  }
  let noticeRead=null;
  function invalidateNoticeRead(){
    if(noticeRead&&(noticeRead.active!==document.activeElement||noticeRead.scroll!==list.scrollTop||
       noticeRead.outer!==dialog.scrollTop))noticeRead=null;
  }
  dialog.addEventListener("scroll",invalidateNoticeRead,{capture:true,passive:true});
  dialog.addEventListener("focusin",invalidateNoticeRead);
  function stale(value=true){
    const notice=$("inbox-stale"),hidden=!value;
    $("rail-stale").hidden=hidden;
    if(notice.hidden===hidden)return;
    // The reconnect notice changes the same reading window as the unread
    // count. Retain the current visible row, or the reader's exact marker.
    const active=document.activeElement,prior=list.contains(active)?active:null;
    const moved=prior?.dataset.thread&&(rowMotion.has(prior)||listReader.focused()===prior);
    const wasVisible=dialog.open&&prior&&fullyVisible(prior)&&!moved;
    const previous=noticeRead,clip=readingClip();noticeRead=null;
    const stationary=hidden&&previous&&previous.active===active&&previous.scroll===list.scrollTop&&
      previous.outer===dialog.scrollTop&&previous.row.isConnected&&readingMarks.get(previous.row)?.reading===previous.key&&
      Object.keys(clip).every(k=>clip[k]===previous.clip[k]);
    // Restore the original position only while the reader remains there.
    const markers=dialog.open&&!wasVisible&&list.scrollTop>0?(stationary?previous.markers:readingMarkers(prior,moved)):[];
    notice.hidden=hidden;
    if(!dialog.open||document.activeElement!==active)return;
    if(wasVisible)reveal(prior);
    else if(markers.length){
      const row=restoreReadingMarker([...list.querySelectorAll("button[data-thread]")],markers,true);
      if(value&&row)noticeRead={active,scroll:list.scrollTop,outer:dialog.scrollTop,row,key:readingMarks.get(row)?.reading,clip:readingClip(),markers};
    }
  }
  function update(inbox){
    if(!owner())return;
    if(!inbox){if(ready)clear(true);return;}
    stale(false);
    serial++;
    $("open-inbox").hidden=false;
    offpage=Math.max(0,inbox.unread-inbox.latest.reduce((sum,r)=>sum+r.count,0));
    current=inbox.latest.filter(r=>r.id>(reads.get(r.thread)||0));
    for(const [thread,alert] of alerts)if(!current.some(r=>r.thread===thread))alert.close();
    render(inbox.unread-inbox.latest.filter(r=>r.id<=(reads.get(r.thread)||0)).reduce((s,r)=>s+r.count,0));
    if(ready)announce();
    else if(enabled()){
      try{localStorage.setItem(mark,String(Math.max(current[0]?.id||0,Number(localStorage.getItem(mark)||0))));}catch{}
    }
    ready=true;
    seen();
  }
  function visibility(){
    presence();
    clearTimeout(hiddenTimer);
    if(!owner()||!document.hidden||!enabled())return;
    hiddenTimer=setTimeout(async()=>{
      const seq=serial;
      try{
        const data=await api("inbox");
        if(seq===serial&&document.hidden)update(data);
      }catch{}finally{visibility();}
    },15000);
  }
  $("messages").addEventListener("scroll",seen,{passive:true});
  window.addEventListener("focus",seen);
  // Native modal focus retires the shared reading lock before the next poll.
  // Closing it can restore that same exact conversation. Never mark on focus alone.
  document.addEventListener("focusin",presence);
  window.addEventListener("blur",release);
  window.addEventListener("storage",event=>{
    if(event.key!==opt||!owner())return;
    if(!enabled())closeAlerts();
    permissions();visibility();
  });
  $("open-inbox").onclick=()=>{
    if(!owner()||dialog.open)return;
    const active=document.activeElement;
    railReturn=active===$("rail-inbox")||$("rail-priority").contains(active)?active:null;
    workReturn=active===$("open-inbox")||active===$("work-attention-open");
    permissions();
    dialog.showModal();release();
  };
  function closeInbox(){
    const opener=railReturn,work=workReturn;railReturn=null;workReturn=false;
    dialog.close();
    // Native return works while the launching decision shortcut survives.
    // If a refresh removed it during this dialog, return to Inbox itself.
    const fallback=$(opener?$("chat-rail").hidden?"rail-toggle":"rail-inbox":"open-inbox");
    if((opener?$("detail").open&&(!opener.isConnected||!opener.getClientRects().length):work)&&
        (document.activeElement===document.body||dialog.contains(document.activeElement))&&owner()&&
        !fallback.disabled&&fallback.getClientRects().length){
      fallback.focus({preventScroll:true});
      if(document.activeElement===fallback&&!elementPlacement(fallback)?.full)
        fallback.scrollIntoView({block:"nearest",inline:"nearest"});
    }
  }
  $("inbox-close").onclick=closeInbox;
  dialog.oncancel=event=>{event.preventDefault();closeInbox();};
  dialog.onclose=()=>{
    noticeRead=null;
    $("organize").open=false;
    $("cleanup-results").replaceChildren();cleanupSeq++;
  };
  function groupChecks(rows,list,count,disabled=false){
    list.classList.add("cleanup-channels");
    return rows.map(row=>{
      const entry=node("label","trash-row"),copy=node("span"),box=node("input");
      box.type="checkbox";box.value=row.key;box.onchange=count;box.disabled=disabled;
      copy.append(node("strong","",row.title),node("small","","Channel #"+row.group_id+" · "+memberDisplayName(name(row.sender))),
        node("small","",row.preview));
      entry.append(box,copy);list.append(entry);return box;
    });
  }
  function quietGroups(rows,execute){
    const panel=node("details"),list=node("div"),all=node("input"),label=node("label","trash-row");
    const submit=node("button","","Archive channels");
    list.id="quiet-list";panel.dataset.cleanupKind="quiet";
    all.type="checkbox";
    label.append(all,node("strong","","Select all quiet channels"));
    const checks=groupChecks(rows,list,count);
    const selected=()=>checks.filter(c=>c.checked).map(c=>c.value);
    function count(){
      const n=selected().length;
      all.checked=n===rows.length;all.indeterminate=n>0&&!all.checked;
      submit.disabled=!n;
      submit.textContent=n?"Archive "+n+(n===1?" channel":" channels"):"Archive channels";
    }
    all.onchange=()=>{for(const c of checks)c.checked=all.checked;count();};
    count();
    panel.append(node("summary","","Quiet channels ("+rows.length+")"),
      node("p","","One agent post at least an hour ago, with no assigned reply pending. Restore a channel anytime under Archived."),label,list,submit);
    submit.onclick=event=>execute({action:"archive_quiet",selected:selected(),version:version(),request_id:crypto.randomUUID()},"group",event.isTrusted?submit:null);
    return panel;
  }
  function emptyArchives({total,rows,digest,page=1,pages=1},execute,retry){
    const locked=typeof digest!=="string"||!/^[a-f0-9]{64}$/.test(digest);
    const panel=node("details"),list=node("div"),remove=node("button","danger");
    const all=node("button","danger","Delete all empty archives ("+total+")");
    panel.id="empty-archives";panel.dataset.cleanupKind="archives";
    panel.append(node("summary","","Empty archives ("+total+")"),
      node("p","","Archived channels with at most one agent post. Your messages, replies, linked work and pending requests are excluded."));
    const navigation=[];
    if(rows.length<total){
      const viewed=page===1?"Showing the first "+rows.length+" of "+total:"Page "+page+" of "+pages;
      panel.append(node("small","",viewed+". Delete all includes every page."));
      for(const [direction,title,n] of [["previous","Previous archives",page-1],["next","Next archives",page+1]]){
        if(n<1||n>pages)continue;
        const button=node("button","quiet",title);
        button.dataset.archiveDirection=direction;
        button.onclick=()=>review("",n,digest,{from:button,direction});
        navigation.push(button);
        panel.append(button);
      }
    }
    if(locked)panel.append(node("small","","Refresh the archive list before deleting."),retry);
    const checks=groupChecks(rows,list,count,locked);
    const selected=()=>checks.filter(c=>c.checked).map(c=>c.value);
    function count(){
      const n=selected().length;
      for(const button of navigation)button.disabled=n>0;
      remove.disabled=locked||!n;
      remove.textContent="Delete selected ("+n+")";
    }
    function move(every,trigger){
      const keys=selected();
      if(locked||(!every&&!keys.length))return;
      const scope=every?(total===1?"1 empty archive (all pages)":"all "+total+" empty archives across every page"):
        keys.length+" selected empty archive"+(keys.length===1?"":"s");
      if(confirm("Move "+scope+" to Trash? Other conversations and reminders stay put. You can restore this batch.")){
        execute(every?{archives:digest,all:true}:{archives:digest,selected:keys},"cleanup",trigger);
      }
    }
    count();all.disabled=locked;
    remove.onclick=event=>move(false,event.isTrusted?remove:null);all.onclick=event=>move(true,event.isTrusted?all:null);
    panel.append(list,remove,all,node("small","","Restore deleted channels from Trash."));
    return panel;
  }
  async function review(notice="",page=1,prior="",read=null){
    const section=$("cleanup-results"),seq=++cleanupSeq;
    if(!owner()||!$("organize").open)return;
    const owned=read?.from===document.activeElement,visible=owned&&(read.reveal??fullyVisible(read.from));
    let follow=owned&&!read.statusOnly;
    const originalScroll=read?.scroll??dialog.scrollTop;
    const status=node("p","",notice),loading=node("p","","Checking recent chats…");
    status.setAttribute("role","status");
    loading.setAttribute("role","status");
    // Keep a pending operation’s disabled list in place until its already
    // requested fresh read returns. The temporary loading row cannot clamp
    // a deliberate reader position by removing the entire list.
    if(read?.outcome&&read.from?.parentNode===section)read.from.replaceWith(status,loading);
    else section.replaceChildren(status,loading);
    // Only an owned page read follows its disappearing launcher. A reader
    // who uses another control or scrolls during the read takes precedence.
    if(owned){
      loading.tabIndex=-1;loading.focus({preventScroll:true});if(visible)reveal(loading);
      // A deliberate return to this status is a new reading position,
      // not a second activation of the original pager or retry.
      loading.addEventListener("blur",()=>{follow=false;},{once:true});
    }
    else if(notice&&!read)status.scrollIntoView({block:"nearest"});
    const parked=dialog.scrollTop;
    const live=()=>owner()&&seq===cleanupSeq&&dialog.open&&$("organize").open;
    const summaryFocus=()=>{
      const active=document.activeElement;
      if(read?.outcome&&active.matches("summary")&&active.parentElement?.parentElement===section&&
         active.parentElement.dataset.cleanupKind)return active;
    };
    const motion=read?.outcome?watchReaderScroll({events:dialog,
      focused:()=>live()?(summaryFocus()||(document.activeElement===loading?loading:null)):null,
      position:()=>dialog.scrollTop,limit:()=>Math.max(0,dialog.scrollHeight-dialog.clientHeight)}):null;
    const handoff=()=>{
      const summary=summaryFocus();
      // A newer disclosure focus during the held read supersedes the
      // operation handoff. Carry only its current kind and reader position.
      if(summary)return {kind:summary.parentElement.dataset.cleanupKind,open:summary.parentElement.open,
        reveal:fullyVisible(summary)&&!motion?.snapshot(),scroll:dialog.scrollTop};
      return owned&&document.activeElement===loading?{from:loading,statusOnly:!follow,
        reveal:follow&&visible&&dialog.scrollTop===parked&&!motion?.snapshot(),
        scroll:follow&&dialog.scrollTop===parked?originalScroll:dialog.scrollTop}:null;
    };
    const finish=(target,position,current=status)=>{
      if(!position||!live()||document.activeElement!==document.body)return;
      const summary=position.kind&&section.querySelector(`:scope > details[data-cleanup-kind="${position.kind}"] > summary`);
      if(summary){target=summary;summary.parentElement.open=position.open;}
      else if(position.kind||position.statusOnly||read?.outcome&&target!==retry){
        target=current;target.tabIndex=-1;target.setAttribute("role","status");
        if(!target.textContent)target.textContent="Archive list refreshed.";
      }
      if(!target?.getClientRects().length)return;
      target.focus({preventScroll:true});
      if(position.reveal)reveal(target);else dialog.scrollTop=position.scroll;
    };
    const retry=node("button","quiet","Refresh list");
    retry.onclick=()=>review(notice,1,"",{from:retry});
    try{
      const {deleted,quiet=[],empty_archives}=await api("cleanup",null,page>1?"&page="+page:"");
      if(!live())return;
      const position=handoff();
      if(prior&&prior!==empty_archives?.digest)
        return review("The archive list changed. Review it again from the first page.",1,"",position||{});
      section.replaceChildren(status);
      let pending=false;
      const execute=async (data,op="cleanup",trigger)=>{
        if(!live()||pending)return;
        pending=true;
        // WebKit does not focus a pressed button. A deliberate accepted
        // operation owns its feedback just like an explicit pager action.
        trigger?.focus({preventScroll:true});
        const reader=ownedReader(trigger,{port:dialog,current:live});
        status.textContent=data.restore?"Restoring this batch…":data.archives?"Moving archives to Trash…":"Archiving channels…";
        const disable=()=>section.querySelectorAll("button,input").forEach(b=>b.disabled=true);
        if(reader)reader.park(status,disable);else disable();
        const resultRead=()=>({outcome:true,from:status,reveal:reader?.beforeApply()===true,scroll:dialog.scrollTop});
        try{
          const result=await api(op,data);
          let receipt="";
          if(data.archives){
            const n=data.all?empty_archives.total:data.selected.length;
            if(!result?.deleted||result.count!==n)throw Error("Missing deletion receipt.");
            receipt="Moved "+n+" empty archive"+(n===1?"":"s")+" to Trash.";
          }else if(op==="group")receipt="Archived "+result.archived+(result.archived===1?" channel.":" channels.");
          else if(data.restore&&result?.restored===true)receipt="Restored this batch.";
          refresh();
          if(live())await review(receipt,1,"",resultRead());
        }catch(e){
          if(!live())return;
          if(data.archives){
            refresh();
            return review(e.status>=400&&e.status<500?e.message:
              "Deletion unconfirmed. Check Trash and the refreshed list before trying again.",1,"",resultRead());
          }
          const position=resultRead();
          status.textContent=e.message;
          status.after(retry);
          reader?.handoff(status,()=>{dialog.scrollTop=position.scroll;});
        }finally{reader?.close();}
      };
      if(empty_archives?.total>0){
        const archives=emptyArchives(empty_archives,execute,retry);
        archives.open=!!prior;
        section.append(archives);
      }
      if(quiet.length)section.append(quietGroups(quiet,execute));
      if(!empty_archives?.total&&!quiet.length&&!deleted.length)
        section.append(node("p","","No quiet channels or empty archives to review."));
      if(deleted.length)section.append(node("h3","","Trash"));
      for(const entry of deleted){
        const counts=[entry.rooms&&(entry.rooms+" channel"+(entry.rooms===1?"":"s")),
          entry.posts+" message"+(entry.posts===1?"":"s")].filter(Boolean);
        const pair=entry.recipient&&entry.posts===1?memberDisplayName(name(entry.sender))+" → "+memberDisplayName(name(entry.recipient))+" · ":"";
        const b=node("button","quiet","Restore "+counts.join(" · ")+" · "+pair+"#"+entry.first_message);
        b.onclick=event=>execute({restore:entry.id},"cleanup",event.isTrusted?b:null);
        section.append(b);
      }
      // A missing direction is not permission to switch to another action.
      finish((read?.direction&&section.querySelector(`[data-archive-direction="${read.direction}"]:enabled`))||
        $("empty-archives")?.querySelector(":scope > summary")||$("organize").querySelector(":scope > summary"),position);
    }catch(e){
      if(live()){
        const position=handoff(),error=node("p","",e.message);
        section.replaceChildren(status,error,retry);finish(retry,position,error);
      }
    }finally{motion?.close();}
  }
  $("organize").ontoggle=()=>review();
  function clear(passive=false){
    const opener=$("open-inbox"),active=document.activeElement;
    // Only an accepted current owner projection can retire this Work
    // launcher or the Inbox visit it actually opened. Session cleanup and
    // rail launchers keep their established focus handling.
    const owned=passive&&owner()&&(active===opener||workReturn&&dialog.open&&dialog.contains(active));
    const revealWork=owned&&elementPlacement(active)?.full&&!rowMotion.has(active)&&listReader.snapshot()!==active;
    release();
    serial++;permissionRequest=null;railReturn=null;workReturn=false;clearTimeout(hiddenTimer);current=[];ready=false;offpage=0;rendered="";reads.clear();sent.clear();closeAlerts();
    $("inbox-window").hidden=true;text("inbox-window","");
    dialog.close();list.replaceChildren();opener.hidden=true;
    stale(false);updateCounts(null);
    const heading=$("work-tools-heading");
    if(owned&&heading.getClientRects().length&&[document.body,opener,$("work-attention-open")].includes(document.activeElement)){
      heading.tabIndex=-1;heading.focus({preventScroll:true});
      if(revealWork&&document.activeElement===heading&&!elementPlacement(heading)?.full)
        heading.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    }
  }
  return {update,seen,visibility,release,clear,stale};
}
