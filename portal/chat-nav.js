import { paintPortrait } from "./portraits.js";
import { $, node, text, channelLabel, showProgress, memberRole, channelDisambiguators, authoredDisplayName, memberDisplayName, setMemberName, memberMatcher, avatarInitials, avatarHue, rememberPosition, pathIcon, elementPlacement, watchFreshTabLanding, searchResultFocus, trimUnicodeWhitespace, watchFocusedReader, watchReaderScroll, statusText } from "./ui.js";
import { knowledge } from "./knowledge.js";

// A navigation read carries titles and recent member IDs. Opening the list
// never reads a conversation or advances a message receipt.
export function chatNavigation({api,allowed,roster,memberLabels,thread,tools,addCitation,choose,focusComposer,create,close,history,seen,team,switchReason,createReason,identifyChannel,contact}){
  const modal=$("detail"),rail=$("chat-rail"),toggle=$("rail-toggle"),start=$("rail-start");
  const query=$("rail-search"),scroller=$("rail-scroll"),phone=matchMedia("(max-width: 859px)");
  const summary=$("rail-summary"),priority=$("rail-priority"),inbox=$("rail-inbox");
  inbox.hidden=true;
  const exit=$("rail-close"),listHead=$("rail-title").parentElement,boardHead=$("rail-back").parentElement;
  let request,timer,loaded=0,limit=40,stack=[],page,signature="",counts=new Map(),failed=null,retryRequest=null;
  let hidden=false,showList=false,restore,sharedReturn,expanded=false,attention,composing=false;
  const sections=rail.querySelectorAll(".rail-label h3 button"),more=$("rail-expand"),retry=$("rail-retry");
  const searchTooLong="Use up to 128 characters for chat search.";
  const searchText=()=>trimUnicodeWhitespace(query.value);
  // The server counts Unicode code points, not native input UTF-16 units.
  function searchProblem(term=searchText()){
    let count=0;
    for(const _ of term)if(++count>128)return searchTooLong;
    return "";
  }
  function searchState(problem){
    query.setCustomValidity(problem);
    if(problem){
      query.setAttribute("aria-invalid","true");query.setAttribute("aria-errormessage","rail-search-error");
    }else{
      query.removeAttribute("aria-invalid");query.removeAttribute("aria-errormessage");
    }
  }
  const rowKeys=new WeakMap();
  function expand(button,open){
    $(button.getAttribute("aria-controls")).hidden=!open;
    button.setAttribute("aria-expanded",String(open));
  }
  for(const button of sections)button.onclick=()=>expand(button,button.getAttribute("aria-expanded")!=="true");
  more.onclick=()=>{
    expanded=!expanded;
    if(expanded){
      const rooms=$("rail-channels"),shown=new Set([...rooms.children].map(b=>b.dataset.thread));
      draw(more,()=>[...rooms.children].find(b=>!shown.has(b.dataset.thread)));
    }else{
      draw();
      $("rail-channels").querySelector("[aria-current]")?.scrollIntoView({block:"nearest"});
      more.scrollIntoView({block:"nearest"});
    }
  };
  const current=()=>modal.open&&allowed();
  function showChat(){
    if(!current()||!showList)return;
    if(phone.matches)toggleList(false);
    else showList=false;
  }
  const library=knowledge({api,allowed,thread,addCitation,contact,
    dock:done=>current()&&!!thread()&&!phone.matches&&tools.dockKnowledge(done),
    dismiss:()=>tools.closeKnowledge(),
    task:(key,back)=>{
      const opened=tools.openTask(key,back);
      if(opened&&visible()&&!thread())highlight();
      return opened;
    },showChat
  });
  function visible(){
    return current()&&!rail.hidden;
  }
  // Keep only the check that caused this warning. Settling a send or a
  // call can update the reason, but must never repeat a navigation action.
  let warning;
  function blocked(check){
    const reason=check?.()||"";
    warning=reason?check:null;
    if($("rail-notice").textContent!==reason)text("rail-notice",reason);
    return !!reason;
  }
  function recheck(){
    if(warning)blocked(warning);
  }
  function labelExit(button,resume=false){
    const tab=document.querySelector("[data-view][aria-current=page]");
    const label=resume?"Resume chat":modal.hasAttribute("data-team-task")?"Back to task":
      tab?"Back to "+tab.firstChild.textContent.trim():"Close chats";
    if(button.title===label)return;
    button.title=button.ariaLabel=label;
    button.firstElementChild.textContent=label;
    if(button===exit)button.querySelector("path").setAttribute("d",resume?"m9 5 7 7-7 7":"M6 6l12 12M18 6 6 18");
  }
  function route(){
    if(!modal.open)return;
    labelExit($("close"));
    labelExit(exit,!!thread()&&phone.matches&&showList);
  }
  function layout(refreshBoard=true,refreshRail=true){
    const ready=current(),chat=!!thread(),narrow=phone.matches;
    if(ready)recheck();
    const open=ready&&(narrow?showList:!chat||!hidden);
    const moveFocus=ready&&chat&&!open&&rail.contains(document.activeElement);
    rail.hidden=!open;
    toggle.hidden=!ready||!chat;
    start.hidden=!ready||chat;
    modal.classList.toggle("with-rail",open);
    modal.classList.toggle("rail-only",open&&narrow);
    modal.classList.toggle("board-only",!start.hidden);
    modal.setAttribute("aria-labelledby",!chat||open&&narrow?"rail-title":"person");
    toggle.setAttribute("aria-expanded",String(open));
    toggle.title=toggle.ariaLabel=narrow?"Back to Chats":open?"Hide chats":"Open chats";
    // One exit for the overview. A phone list over a live conversation
    // returns to its existing composer without closing the dialog.
    const head=narrow&&open?listHead:boardHead;
    if(exit.parentElement!==head){
      // Moving the exit between headers drops native focus. Resume chat
      // disappears when both panes fit, leaving the chat list toggle.
      const focused=document.activeElement===exit;
      head.append(exit);
      if(focused)(chat?toggle:exit).focus({preventScroll:true});
    }
    route();
    $("rail-back").hidden=!narrow;
    // A hidden contact can keep focus for one frame. A quick Escape
    // belongs to the conversation that has just opened.
    if(moveFocus)toggle.focus({preventScroll:true});
    if(refreshBoard&&!start.hidden&&(!open||!narrow)&&$("rail-board").hasChildNodes())tools.board();
    if(refreshRail&&open&&(!page||Date.now()-loaded>12000)&&!request)load();
  }
  const queryFocus=()=>visible()&&document.activeElement===query?query:null;
  const railLimit=()=>Math.max(0,rail.scrollHeight-rail.clientHeight);
  const motion=watchReaderScroll({events:rail,focused:queryFocus,position:()=>rail.scrollTop,limit:railLimit});
  let queryTop=null;
  function followQuery(){
    motion.reset();
    queryTop=queryFocus()&&elementPlacement(query)?.full?rail.scrollTop:null;
  }
  query.addEventListener("focus",followQuery);
  query.addEventListener("blur",()=>{queryTop=null;});
  // The header, field and available height can change independently.
  // A resize can reset the pane when the last position no longer fits.
  const querySize=new ResizeObserver(()=>{
    if(queryTop===null||!queryFocus()||motion.focused())return;
    if(rail.scrollTop!==queryTop&&queryTop<=railLimit()){queryTop=null;return;}
    queryTop=rail.scrollTop;
    const place=elementPlacement(query);
    if(!place||place.full||place.rect.height>place.clip.bottom-place.clip.top)return;
    const {rect,clip}=place,delta=rect.top<clip.top?Math.floor(rect.top-clip.top):
      rect.bottom>clip.bottom?Math.ceil(rect.bottom-clip.bottom):0;
    if(delta){
      rail.scrollBy({top:delta,behavior:"instant"});
      followQuery();
    }
  });
  for(const part of [rail,listHead,query.closest(".rail-find")])querySize.observe(part);
  function focusList(keyboard){
    // A tap should reveal the available chats without a software keyboard.
    const touch=phone.matches&&!keyboard&&matchMedia("(pointer:coarse)").matches;
    // The outer rail also scrolls on short desktops. Reveal the new focus
    // without moving the list of conversations inside it.
    rail.scrollTop=0;
    const target=touch?exit:query;
    target.focus({preventScroll:true});
    if(document.activeElement===target&&!elementPlacement(target)?.full)
      target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    if(target===query)followQuery();
  }
  function toggleList(value,keyboard=false){
    if(value&&phone.matches)sharedReturn=tools.rememberSharedReader();
    const log=$("messages"),pane=$("side-discussion");
    if(log.clientHeight)restore=rememberPosition(log);
    // A phone thread replaces the main log. Preserve the outer
    // scroll position of the current reply or receipt on Resume.
    else if(pane.clientHeight){
      const top=pane.scrollTop;
      restore=()=>{pane.scrollTop=top;};
    }
    showList=value;hidden=!value;
    // The action opening Tasks owns its read. Toggling the phone list
    // must not also resume the task being replaced.
    layout(false);draw();
    if((log.clientHeight||pane.clientHeight)&&restore){restore();restore=null;}
    if(!value){
      const resume=sharedReturn;sharedReturn=null;
      if(phone.matches)resume?.();
    }
    if(value)focusList(keyboard);
    else if(thread()){
      toggle.focus({preventScroll:true});
      seen();
    }
  }
  function face(person){
    const mark=node("span","rail-face",avatarInitials(person.name));
    mark.ariaHidden="true";
    mark.dataset.hue=avatarHue(person.id);
    return paintPortrait(mark,person.portrait);
  }
  function activate(row,keyboard){
    const same=thread()===row.thread;
    if(blocked(same?null:switchReason))return;
    if(same)showChat();
    else choose(row);
    if(thread()!==row.thread)return; // The reader kept the current draft.
    // Keep the chosen conversation when the panes collapse. A pointer
    // activation should not open a software keyboard.
    toggle.focus({preventScroll:true});
    if(keyboard)focusComposer();
  }
  function updateUnread(b,row,person,detail){
    const unread=counts.get(row.thread),count=unread>99?"99+":unread;
    const badge=b.querySelector(":scope > .count");
    if(unread){
      if(badge)statusText(badge,String(count));
      else b.append(node("span","count",count));
    }else badge?.remove();
    const label=detail||unread?[!person&&detail?b.title:row.title,person?detail:"",unread?count+" unread":""].filter(Boolean).join(", "):null;
    if(label!==b.getAttribute("aria-label")){
      if(label!==null)b.ariaLabel=label;
      else b.removeAttribute("aria-label");
    }
  }
  function button(row,person,detail){
    const b=node("button","rail-link");
    b.type="button";b.dataset.thread=row.thread;
    if(person){
      b.dataset.sector=person.sector;
      b.append(face(person));b.title=person.name+" · "+(detail||memberRole(person));
    }else{
      const mark=pathIcon("M10 3 6 21M18 3l-4 18M3 9h18M2 15h18");
      mark.setAttribute("width","19");mark.setAttribute("height","19");
      b.append(mark);b.title=[detail?authoredDisplayName(row.title):row.title,detail].filter(Boolean).join(" · ");
    }
    const channelName=person?memberDisplayName(row.title):detail?authoredDisplayName(row.title):row.title;
    const name=node("span","rail-name",channelName);
    if(!person)name.dir="auto";
    if(detail){
      const copy=node("span","rail-contact-name");
      const identity=node("small","rail-contact-detail",person?memberDisplayName(detail):detail);if(!person)identity.dir="ltr";
      copy.append(name,identity);b.append(copy);
    }else b.append(name);
    updateUnread(b,row,person,detail);
    b.onclick=event=>{
      if(!current()||!b.isConnected)return;
      activate(row,event.detail===0);
    };
    return b;
  }
  // Retain rows whose presentation and destination are unchanged. A poll
  // can refresh timestamps, reorder rooms or change an unrelated agent
  // without replacing every keyboard control or portrait.
  function drawRows(target,rows,empty){
    const existing=new Map([...target.children].map(el=>[el.dataset.thread,el]));
    const desired=rows.map(([row,person,detail])=>{
      const key=JSON.stringify([row.title,person?.role,person?.sector,person?.portrait,detail]);
      const previous=existing.get(row.thread);
      // The unread badge describes this exact conversation, but changes
      // neither its destination nor the native press already on the row.
      if(previous&&rowKeys.get(previous)===key){updateUnread(previous,row,person,detail);return previous;}
      const next=button(row,person,detail);rowKeys.set(next,key);return next;
    });
    if(!desired.length){
      const previous=target.firstElementChild;
      if(!previous||rowKeys.get(previous)!==empty){
        const status=node("p","rail-empty");
        if(empty==="loading")showProgress(status,"Loading…","Still loading channels…");
        else status.textContent=empty;
        if(empty===searchTooLong){status.id="rail-search-error";status.setAttribute("role","status");}
        rowKeys.set(status,empty);target.replaceChildren(status);
      }
      return;
    }
    reconcile(target,desired);
  }
  function reconcile(target,desired){
    const keep=new Set(desired);
    for(const child of [...target.children])if(!keep.has(child))child.remove();
    // Duplicate node references keep the original indexed behavior.
    if(keep.size!==desired.length){
      desired.forEach((item,i)=>{if(target.children[i]!==item)target.insertBefore(item,target.children[i]||null);});
      return;
    }
    // A moved row invalidates the live children index. Walk the same
    // element boundary directly, preserving the exact insertion order.
    let current=target.firstElementChild;
    for(const item of desired){
      if(item===current)current=current.nextElementSibling;
      else target.insertBefore(item,current);
    }
  }
  // Only the existing snapshot supplies unread heads and decision identities.
  // Recent DMs come from the authorized navigation page, never a guessed
  // roster order. Reading this overview opens no messages or tasks.
  function drawInbox(people,term){
    if(thread())return;
    const narrow=phone.matches,target=narrow?priority:summary;
    const active=document.activeElement,owned=summary.contains(active)||priority.contains(active);
    const reveal=owned&&elementPlacement(active)?.full;
    const previous=new Map([...target.children].map(el=>[rowKeys.get(el),el]));
    const desired=[];
    function add(key,create){
      const el=previous.get(key)||create();
      rowKeys.set(el,key);desired.push(el);return el;
    }
    function line(label,tag="h4"){
      add(tag+label,()=>node(tag,"",label));
    }
    const directLabel=!narrow&&attention?.messages?attention.directLabels(attention.rows).directLabel:null;
    function entry(row,sender,title,info,recent=false){
      const person=people.get(row.sender);
      const key=JSON.stringify([row.thread,row.id,row.kind,row.sender,person?.portrait,title,info]);
      const button=add(key,()=>{
        const b=node("button","inbox-entry"),copy=node("span","copy");
        b.type="button";b.dataset.inbox=row.thread;
        if(!recent)b.dataset.head=row.id;
        copy.append(setMemberName(node("strong"),title),node("small","",memberDisplayName(info)));
        b.append(face(person||{name:sender,id:row.sender}),copy);
        b.onfocus=()=>{
          const name=copy.firstElementChild;
          if(summary.contains(b)&&b.matches(":focus-visible")&&!elementPlacement(name)?.full)
            name.scrollIntoView({block:"nearest"});
        };
        b.onclick=e=>{
          if(!current()||thread()||!b.isConnected)return;
          if(recent)activate(row,!e.detail);
          else if(!blocked(switchReason))attention.jump(row);
        };
        return b;
      });
      if(row.kind==="dm")directLabel(button.querySelector(".copy small"),row,true);
    }
    if(!attention){
      line("Inbox unavailable. You can still find a channel or person.","p");
    }else if(!narrow||!term){
      const {decisions,messages,rows,offpage,name}=attention;
      if(decisions.length&&!narrow)line("Needs your decision · "+decisions.length);
      for(const row of narrow?decisions.slice(0,1):decisions){
        const sender=name(row.sender);
        entry(row,sender,narrow?sender+" needs your decision":sender,
          [row.title,"Decision #"+row.thread.slice(9)].filter(Boolean).join(" · "));
      }
      if(narrow&&decisions.length>1){
        add("more"+decisions.length,()=>{
          const more=node("button","quiet","View all "+decisions.length+" decisions");
          more.type="button";more.onclick=()=>inbox.click();
          return more;
        });
      }
      if(!narrow&&messages){
        line("Unread messages · "+messages);
        const rooms=new Map((page?.channels||[]).map(c=>[String(c.id),{id:String(c.id),title:c.title}]));
        for(const row of rows)if(row.thread.startsWith("group:")){
          const id=row.thread.slice(6);
          rooms.set(id,{id,title:row.title||""});
        }
        const roomKeys=channelDisambiguators(rooms.values());
        for(const row of rows){
          if(row.kind==="decision")continue;
          const sender=name(row.sender),direct=row.kind==="dm";
          const room=row.title&&authoredDisplayName(row.title);
          const title=direct?sender:[channelLabel(room),roomKeys.get(row.thread.slice(6))].filter(Boolean).join(" · ");
          const info=direct?"":sender+(row.kind==="mention"?" mentioned you":" replied to you")+" · "+row.count+" unread";
          entry(row,sender,title,info);
        }
        if(offpage)line(offpage+" more unread message"+(offpage===1?"":"s")+" in other conversations.","p");
      }
      if(!narrow&&!messages&&!decisions.length){
        line("You’re caught up.","p");
        const recent=term?[]:(page?.recent||[]).filter(id=>people.has(id)).slice(0,5);
        if(recent.length){
          line("Recent direct messages");
          for(const id of recent){
            const person=people.get(id);
            entry({thread:"dm:"+id,sender:id,title:person.name},person.name,name(id),memberRole(person),true);
          }
        }else line("Choose a channel or person to start a conversation.","p");
      }
    }
    const reader=start.scrollTop?start:summary;
    const anchor=!narrow&&reader.scrollTop&&desired.find(el=>previous.has(rowKeys.get(el))&&elementPlacement(el)?.visible);
    const top=anchor&&anchor.getBoundingClientRect().top;
    (narrow?summary:priority).replaceChildren();
    reconcile(target,desired);
    if(anchor)reader.scrollTop+=anchor.getBoundingClientRect().top-top;
    if(owned){
      // A changed label or phone layout can replace the button. Recover
      // only the same event, never a new decision for the same thread.
      const same=active.dataset.inbox&&desired.find(el=>el.dataset.inbox===active.dataset.inbox&&
        el.dataset.head===active.dataset.head);
      const next=active.isConnected?active:same||(inbox.hidden?exit:inbox);
      if(next!==document.activeElement)next.focus({preventScroll:true});
      if(reveal&&!elementPlacement(next)?.full)next.scrollIntoView({block:"nearest"});
    }
  }
  function markShortcut(button,current){
    button.classList.toggle("current",current);
    if(current)button.setAttribute("aria-current","true");else button.removeAttribute("aria-current");
  }
  function highlight(){
    for(const b of rail.querySelectorAll("[data-thread]")){
      if(thread()===b.dataset.thread)b.setAttribute("aria-current","true");
      else b.removeAttribute("aria-current");
    }
    const board=$("rail-board").hasChildNodes();
    markShortcut($("rail-tasks"),!thread()&&board);
    markShortcut(inbox,!thread()&&!board&&!phone.matches);
  }
  const searchStatus=$("rail-search-status");
  // Remote room results and local people have independent completeness.
  // Keep one live node; unchanged counts and ordinary polling stay silent.
  function announceSearch(peopleCount){
    if(!searchText()||composing||searchProblem()){statusText(searchStatus,"");return;}
    const people=peopleCount+" matching "+(peopleCount===1?"person":"people")+".";
    let channels;
    if(retryRequest&&retryRequest===request||!page&&!failed)channels="Searching channels.";
    else if(failed)channels=page?"Couldn’t load requested channel page. Previous results are still shown.":"Couldn’t load channels.";
    else{
      const total=page.channels?.length||0;
      channels=total+" matching channel"+(total===1?"":"s")+(page.before||stack.length?" on this page.":".");
    }
    statusText(searchStatus,channels+" "+people);
  }
  function draw(expander,firstNewRow){
    if(!visible())return;
    const people=roster(),order=new Set([...(page?.recent||[]),...people.keys()]);
    const term=searchText(),problem=searchProblem(term),matches=memberMatcher(term);
    const contacts=problem?[]:Array.from(order,id=>people.get(id)).filter(p=>p&&matches(p));
    announceSearch(contacts.length);
    const list=contacts.slice(0,limit);
    const labels=memberLabels(),detail=p=>labels.get(p.id)||"";
    const heads=!thread()&&attention?.rows.map(r=>[r,attention.name(r.sender),people.get(r.sender)?.portrait]);
    const next=JSON.stringify([page,stack.length,problem,problem?"":term,composing,expanded,thread(),list.map(p=>[p.id,p.name,p.role,p.sector,p.portrait,detail(p)]),contacts.length,[...counts],failed,heads,attention?.offpage,phone.matches]);
    if(next===signature){highlight();return;}
    signature=next;searchState(problem);
    const items=Array.from(rail.querySelectorAll("[data-thread]"));
    const active=document.activeElement;
    const focus=active?.dataset?.thread;
    const section=active?.closest("#rail-room-list,#rail-person-list");
    const inView=el=>{
      const r=el.getBoundingClientRect(),bounds=scroller.getBoundingClientRect();
      return r.top>=bounds.top-1&&r.bottom<=bounds.bottom+1;
    };
    const focusVisible=section&&elementPlacement(active)?.full;
    const top=scroller.getBoundingClientRect().top;
    const anchor=scroller.scrollTop&&items.find(b=>b.getClientRects().length&&b.getBoundingClientRect().bottom>top);
    const y=anchor&&anchor.getBoundingClientRect().top;
    drawInbox(people,term);
    const rooms=problem?[]:page?.channels||[];
    const recent=rooms.filter((c,i)=>i<6||thread()==="group:"+c.id);
    const extra=rooms.length-recent.length;
    more.hidden=!extra||!!term;
    more.setAttribute("aria-expanded",String(expanded));
    more.textContent=expanded?"Show fewer channels":"Show "+extra+" more";
    const roomLabels=channelDisambiguators(rooms);
    const selected=rooms.find(c=>thread()==="group:"+c.id);
    if(selected&&roomLabels.has(selected.id))identifyChannel?.(selected,roomLabels.get(selected.id));
    const channels=(more.hidden||expanded?rooms:recent).map(c=>{
      const identity=roomLabels.get(c.id);
      return [{thread:"group:"+c.id,title:c.title,identity},null,identity];
    });
    // Identical returned rows can belong to different cursor positions.
    // An empty older page must not claim that the entire list is empty.
    const empty=stack.length?(term?"No matching channels on this page":"No channels on this page"):
      term?"No matching channels":"No channels yet";
    drawRows($("rail-channels"),channels,problem||(composing?"Finish typing to search channels.":page?empty:
      failed?"Channels unavailable":"loading"));
    $("rail-more").hidden=!page?.before||(!more.hidden&&!expanded);
    $("rail-newer").hidden=!stack.length;
    $("rail-contacts").hidden=contacts.length<=limit;
    retry.hidden=!failed;
    drawRows($("rail-dms"),list.map(p=>[{thread:"dm:"+p.id,title:p.name},p,detail(p)]),term?"No matching people":"No people yet");
    highlight();
    let restored;
    for(const b of rail.querySelectorAll("[data-thread]")){
      if(focus===b.dataset.thread&&b.getClientRects().length)restored=b;
      if(anchor&&anchor.dataset.thread===b.dataset.thread&&b.getClientRects().length)scroller.scrollTop+=b.getBoundingClientRect().top-y;
    }
    // An explicit local expansion continues at the first newly revealed row,
    // not at the pager or beyond the whole new group of rows.
    if(expander&&active===expander){
      const next=firstNewRow();
      if(next?.getClientRects().length){
        next.focus({preventScroll:true});
        if(document.activeElement===next){
          if(!inView(next))next.scrollIntoView({block:"nearest",behavior:"instant"});
          return;
        }
      }
    }
    // If a member, channel or page action is gone, do not silently leave
    // keyboard focus on the body or move it to a different conversation.
    // The section's own disclosure is a safe return point, but a reader
    // who moved a row or action out of view has not requested a reveal.
    if(section&&(!active.isConnected||!active.getClientRects().length||document.activeElement!==active)){
      const target=restored||[...sections].find(b=>b.getAttribute("aria-controls")===section.id);
      if(target&&document.activeElement!==target){
        target.focus({preventScroll:true});
        if(focusVisible)target.scrollIntoView({block:"nearest"});
      }
    }else if(focusVisible&&!elementPlacement(active)?.full){
      // Moving other rows can keep the focused node connected yet clip it.
      // Reveal just that row when a refresh displaced visible keyboard focus.
      active.scrollIntoView({block:"nearest"});
    }
  }
  function firstResult(){
    if(composing)return null;
    return rail.querySelector("#rail-room-list:not([hidden]) [data-thread],#rail-person-list:not([hidden]) [data-thread]");
  }
  const resultFocus=searchResultFocus(query,firstResult,()=>{
    if(composing||page||failed)return;
    if(!request)load();
    return request;
  });
  // The rail can scroll while the search stays focused. A newer reader
  // gesture supersedes a delayed Down just as in other search readers.
  for(const type of ["wheel","touchstart","pointerdown"])rail.addEventListener(type,e=>{
    if(e.isTrusted)resultFocus.cancel();
  },{capture:true,passive:true});
  // Keep the focused Retry node; its visible caption distinguishes an owned retry
  // from the last failed read while the existing request is pending.
  const retryLabel=pending=>statusText(retry,pending?"Retrying channels…":"Retry channels");
  async function load(next=stack,retryCurrent=false){
    if(!visible()||composing)return;
    const term=searchText();
    if(searchProblem(term))return;
    clearTimeout(timer);
    request?.abort();
    const op=request=new AbortController(),moving=next!==stack;
    retryRequest=retryCurrent?op:null;
    retryLabel(retryCurrent);
    if(retryCurrent)draw();
    // Keep an explicit failed destination through ordinary refreshes of
    // the last good page. A different paging action supersedes that intent.
    if(moving&&failed&&failed!==next){failed=null;draw();}
    const reader=moving&&document.activeElement?watchFocusedReader(document.activeElement,{
      port:scroller,current:()=>current()&&request===op}):null;
    const params=new URLSearchParams();
    if(term)params.set("search",term);
    if(next.length)params.set("before",next.at(-1));
    $("rail-channels").setAttribute("aria-busy","true");
    retry.setAttribute("aria-disabled","true");
    try{
      const result=await api("conversations",null,params.size?"&"+params:"",false,op.signal);
      if(!current()||op!==request)return;
      if(moving){if(!reader||reader.reveal())scroller.scrollTop=0;expanded=true;}
      if(moving||failed===next)failed=null;
      stack=next;page=result;loaded=Date.now();retryRequest=null;draw();
      if(visible())resultFocus.loaded(op);
    }catch(e){
      if(op!==request||!current())return;
      if(moving||!failed)failed=next;
      retryRequest=null;draw();
    }finally{
      reader?.close();
      if(request===op){
        request=null;resultFocus.cancel();
        $("rail-channels").removeAttribute("aria-busy");
        retry.removeAttribute("aria-disabled");retryLabel(false);
      }
    }
  }
  function cancelRead(){
    clearTimeout(timer);
    request?.abort();request=null;resultFocus.cancel();
    $("rail-channels").removeAttribute("aria-busy");retry.removeAttribute("aria-disabled");retryLabel(false);
  }
  function resetSearch(){
    cancelRead();
    // A new search needs its own loading status and delay, not the
    // placeholder (and elapsed timer) belonging to a canceled read.
    const previous=$("rail-channels").firstElementChild;
    if(rowKeys.get(previous)==="loading")previous.remove();
    stack=[];page=null;limit=40;signature="";loaded=0;expanded=false;failed=null;
    for(const button of sections)expand(button,true);
    scroller.scrollTop=0;
  }
  // An IME candidate is still local editing, not a channel search. Cancel
  // the old read even when a valid intermediate composition is held.
  function editSearch(){
    resetSearch();draw();
    if(!composing&&!searchProblem())timer=setTimeout(()=>load(),150);
  }
  query.oninput=e=>{composing=!!e.isComposing;editSearch();};
  query.addEventListener("compositionstart",()=>{composing=true;editSearch();});
  query.addEventListener("compositionend",()=>{composing=false;editSearch();});
  $("rail-more").onclick=()=>{if(page?.before)load([...stack,page.before]);};
  $("rail-newer").onclick=()=>load(stack.slice(0,-1));
  $("rail-contacts").onclick=()=>{
    const first=limit;limit+=40;
    draw($("rail-contacts"),()=>$("rail-dms").children[first]);
  };
  retry.onclick=()=>{
    if(request||!failed)return;
    // WebKit can focus the dialog on click. Let draw hand off only if
    // the reader is still on Retry when the response arrives.
    retry.focus({preventScroll:true});
    load(failed,true);
  };
  $("rail-home").onclick=e=>{if(current()&&!blocked(switchReason))team(!e.detail);};
  const shortcut=$("rail-knowledge"),key=/Mac|iPhone|iPad/.test(navigator.platform)?"⌘ K":"Ctrl K";
  shortcut.querySelector("kbd").textContent=key;
  shortcut.title="Search Knowledge ("+key+")";
  inbox.onclick=()=>{if(current()&&attention)$("open-inbox").click();};
  $("rail-history").onclick=()=>{if(current())history();};
  $("rail-new").onclick=()=>{if(current()&&!blocked(createReason))create();};
  $("rail-tasks").onclick=()=>{
    if(!current())return;
    showChat();
    if(thread())tools.tasks();
    else{
      text("rail-board-title","Tasks");
      markShortcut(inbox,false);
      markShortcut($("rail-tasks"),true);tools.board(true);
    }
  };
  exit.onclick=()=>thread()?toggleList(false):close();
  $("rail-back").onclick=e=>toggleList(true,!e.detail);
  toggle.onclick=e=>toggleList(rail.hidden,!e.detail);
  // Both panes fit on desktop. Remember which one the reader uses so
  // shrinking keeps an explicit Tasks selection, including a pending read.
  function preferPane({target}){
    if(phone.matches||thread())return;
    if(rail.contains(target))showList=true;
    else if($("rail-board").contains(target))showList=false;
  }
  // A reverse Tab can show only the unread badge of a channel taller
  // than the current rail aperture. Reveal its name only for that native
  // landing; later focus or deliberate reader movement always wins.
  watchFreshTabLanding(document,{start:visible,current:visible,within:target=>rail.contains(target),
    capture:true,trustedMotion:true,accept:target=>target.matches("#rail-channels .rail-link:focus-visible")},target=>{
    const title=target.querySelector(".rail-name"),place=elementPlacement(target);
    if(!title||!place||place.rect.height<=place.clip.bottom-place.clip.top)return;
    const range=new Range();range.selectNodeContents(title);
    const first=()=>[...range.getClientRects()].find(r=>r.width>0&&r.height>0);
    const line=first();
    if(!line||line.top>=place.clip.top-.5&&line.bottom<=place.clip.bottom+.5)return;
    // Follow only the two rail scrollports, never the page behind Chats.
    scroller.scrollBy({top:Math.floor(line.top-place.clip.top),behavior:"instant"});
    const next=first(),shown=elementPlacement(target);
    if(next&&shown&&(next.top<shown.clip.top-.5||next.bottom>shown.clip.bottom+.5))
      rail.scrollBy({top:Math.floor(next.top-shown.clip.top),behavior:"instant"});
  });
  modal.addEventListener("focusin",preferPane);
  modal.addEventListener("pointerdown",preferPane);
  phone.addEventListener("change",()=>{
    // When both panes fit, consume the hidden reader once. A later
    // collapse over the rail must start at the reader's new position.
    const resume=sharedReturn;sharedReturn=null;
    if(!current())return;
    const railWasHidden=rail.hidden;
    const keepRail=phone.matches&&!railWasHidden&&rail.contains(document.activeElement);
    if(keepRail&&thread())sharedReturn=tools.rememberSharedReader();
    if(phone.matches)library.undock();
    if(thread())showList=keepRail;
    // A resize can expose a hidden pane. Leave a visible pane's
    // pending read or Retry alone until the next normal refresh.
    layout(modal.classList.contains("rail-only"),railWasHidden);draw();
    if(!phone.matches)resume?.();
  });
  $("show-chats").onclick=e=>{
    if(!allowed()||modal.open)return;
    // Pointer activation need not focus a button. Give the native dialog
    // the same return point for a tap, a click and a keyboard activation.
    e.currentTarget.focus({preventScroll:true});
    showList=true;hidden=false;
    modal.classList.remove("view-only");
    modal.setAttribute("aria-labelledby","rail-title");
    modal.showModal();layout();draw();start.scrollTop=0;
    // The native modal opened while the rail was hidden; explicitly move
    // focus inside its visible content without opening a keyboard on tap.
    focusList(!e.detail);
  };
  function clear(){
    library.clear();
    if(!thread()&&modal.open&&!start.hidden)modal.close();
    composing=false;resetSearch();
    restore=sharedReturn=null;showList=hidden=false;
    query.value="";searchState("");statusText(searchStatus,"");
    tools.clearBoard();text("rail-board-title","Inbox");
    summary.replaceChildren();priority.replaceChildren();text("rail-outcome","");
    text("rail-channels","");text("rail-dms","");blocked(null);
    more.hidden=true;more.textContent="";
    modal.classList.remove("with-rail","rail-only","board-only");
    rail.hidden=start.hidden=toggle.hidden=true;
    modal.setAttribute("aria-labelledby","person");
  }
  return {
    clear,recheck,showChat,route,reference:library.reference,watchContacts:library.watchContacts,
    channelIdentity(id,title){
      const rooms=page?.channels||[];
      if(rooms.some(c=>c.id===id&&c.title===title))return channelDisambiguators(rooms).get(id);
    },
    begin(fresh=false){
      labelExit($("close"));
      if(!allowed())return clear();
      library.chatChanged();
      showList=false;restore=sharedReturn=null;
      tools.clearBoard();text("rail-board-title","Inbox");blocked(null);
      summary.replaceChildren();priority.replaceChildren();text("rail-outcome","");
      if(fresh||!page)resetSearch();
      else {cancelRead();failed=null;}
      if(fresh){composing=false;query.value="";}
      layout();draw();
    },
    unread(next){
      attention=next;
      const total=next?.messages||0;
      counts=new Map((next?.rows||[]).filter(r=>r.kind!=="decision").map(row=>[row.thread,row.count]));
      const chats=$("show-chats");
      chats.title=chats.ariaLabel=total?"Chats, "+total+" unread message"+(total===1?"":"s"):"Chats";
      if(!next&&document.activeElement===inbox&&visible())exit.focus({preventScroll:true});
      inbox.hidden=!next;
      inbox.title=inbox.ariaLabel=next?.label||"Inbox";
      for(const id of ["chat-count","rail-count"]){$(id).hidden=!total;text(id,total>99?"99+":total||"");}
      draw();
    },
    update(reader){
      $("show-chats").hidden=$("open-knowledge").hidden=!allowed();
      if(!allowed())return clear();
      library.updateContact(reader);
      if(!modal.open)return;
      layout();draw();
    },
    back(){
      if(library.back())return true;
      if(!current()||!phone.matches)return false;
      if((!thread()&&!showList)||(thread()&&showList)){toggleList(!showList);return true;}
      return false;
    }
  };
}
