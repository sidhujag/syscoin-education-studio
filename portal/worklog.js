import { $, node, text, channelTitle, memberDisplayName, showProgress, rememberPosition, button as control, facts, citation, pathIcon, operatorGroupEvidence, countLabel as count, watchFocusedReader, watchReaderScroll, ownedReader, taskLabel as label, elementPlacement, readerBounds, fullyInReader, searchResultFocus, setAriaDisabled, recipientLines, shortTimeFormatter, identitySuffixes, authoredDisplayName, line, trimUnicodeWhitespace, selectedChildRange, visibleName, spliceSelectedText, copyChatLink, copyChatResponse, setButtonDestination } from "./ui.js";
import { threadFiles } from "./thread-files.js";
import { trackDraft, messageSize, mentionPicker, messageAction, responseActions, checkChannelButton, refreshPostTime } from "./chat.js";
import { displayPosts, messageAt, revision } from "./message-edits.js";
import { mediaViewer, documentDraft, uploadAttachments, attachmentCaption } from "./media.js";
import { sizeChat } from "./chat-size.js";

const types={peer:"Shared task",project:"Project",work:"Submission",case:"Support"};
// Keep an exact readable heading without changing the task key or authored title.
function visibleTaskTitle(card){
  const key=/^(project|case):([1-9]\d*)$/.exec(card.key);
  return key?authoredDisplayName(card.title)||(key[1]==="project"?"Project":"Case")+" #"+key[2]:card.title;
}
// The assignment receipt calls acceptance "working". Only a current Work
// projection distinguishes that from progress, a blocker or pending help.
const workLabels={working:"In progress",offered:"Awaiting acceptance",submitted:"Submitted for review",
  approved:"Contribution approved · Task open",contested:"Evidence disputed"};
const caseLabels={waiting_release:"Waiting for release",uncertain:"Needs confirmation"};
const attention=new Set(["blocked","help_requested","changes","contested","question","revise","paused","needs_decision","needs_assignment","waiting_release","uncertain"]);
const workState=card=>!card.closed&&!card.historical&&typeof card.work_state==="string"&&card.work_state;
export function assignmentStage(assignment){
  if(!assignment.active)return "";
  // A personal receipt on its own cannot establish the team's progress.
  const state=workState(assignment);
  if(!state)return assignment.state==="submitted"?"Submitted":"";
  if(state==="submitted")return "In review";
  if(state==="blocked")return "Task blocked";
  return Object.hasOwn(workLabels,state)?workLabels[state]:label(state);
}
function responsibleMembers(card){
  const state=workState(card);
  if(state==="needs_assignment")return [];
  // Closed shared tasks can have volunteers whose work wasn't part of the
  // approved delivery. They still appear under People and participation.
  // A live work state attached to an older closed receipt is stale.
  const delivered=card.closed&&!card.historical&&!card.work_state&&card.key?.startsWith("peer:");
  if((!state&&!delivered)||!Array.isArray(card.work_assignees))return card.assignees;
  const participants=new Set(card.assignees);
  return card.work_assignees.filter(id=>participants.has(id));
}
const button=(caption,run,cls="task-action")=>control(caption,run,cls);
const taskDateOptions={month:"short",day:"numeric",year:"numeric"};
// Match Date.toLocaleString()'s default date/time fields. A fresh formatter
// observes changes to the browser's zone, locale and hour cycle.
const taskClockFormatter=()=>new Intl.DateTimeFormat(undefined,{
  year:"numeric",month:"numeric",day:"numeric",hour:"numeric",minute:"numeric",second:"numeric"
});
const taskClockText=(clock,at)=>{
  const date=new Date(at*1000);
  return Number.isFinite(date.getTime())?clock.format(date):date.toLocaleString();
};
// An accepted clock-only read changes the date label, not its whole row.
function updateTaskTime(t,label,selection){
  const text=t.firstChild;
  if(text?.nodeType!==Node.TEXT_NODE||text.nextSibling){t.textContent=label;return;}
  spliceSelectedText(text,label,selection);
}
function relativeTime(at,now,day=null){
  const date=new Date(at*1000),s=Math.max(0,now-at);
  return s<60?"Just now":s<3600?Math.floor(s/60)+"m ago":s<86400?Math.floor(s/3600)+"h ago":
    s<604800?Math.floor(s/86400)+"d ago":day&&Number.isFinite(date.getTime())?day(date):date.toLocaleDateString(undefined,taskDateOptions);
}
function time(at,now,day,clock){
  const date=new Date(at*1000),t=node("time","",relativeTime(at,now,day));
  t.dateTime=date.toISOString();t.title=clock?clock.format(date):date.toLocaleString();t.dataset.taskTime=at;
  return t;
}
// A changed page can contain many older reports from the same task.
// Capture the local date formatter once for this synchronous render only.
function taskTimeFormatter(now,clock){
  let format;
  const day=date=>(format??=new Intl.DateTimeFormat(undefined,taskDateOptions).format)(date);
  return at=>time(at,now,day,clock);
}
function validReport(source){
  return Number.isSafeInteger(source?.id)&&source.id>0&&Number.isSafeInteger(source.at)&&source.at>0&&
    Number.isFinite(new Date(source.at*1000).getTime());
}
// A commitment report describes an actor's stated plan, not a verified
// scheduler state. Preserve null (unknown) versus an explicit empty field.
function commitmentProgress(progress,source,timestamp){
  const authored=value=>{
    if(typeof value!=="string")return "Not reported";
    if(!value)return "None reported";
    const item=node("span","task-report-text",value);item.dir="auto";return item;
  };
  const when=progress.intervention;
  let intervention="Not reported";
  if(when&&typeof when.when==="string"&&typeof when.requested==="boolean"){
    if(!when.when&&!when.requested)intervention="None reported";
    else{
      intervention=document.createDocumentFragment();
      intervention.append(node("span","",when.requested?"Intervention requested":"Conditional · Not requested"));
      if(when.when)intervention.append(" ",authored(when.when));
    }
  }
  let provenance="Report source unavailable";
  if(validReport(source)){
    provenance=document.createDocumentFragment();
    provenance.append("Agent-reported · Report #"+source.id+" · ",timestamp(source.at));
  }
  if([progress.next_action,progress.wake_reason,progress.evidence_outstanding,progress.blockers,when].every(value=>value==null)){
    // A written update can exist even when the plan fields are empty.
    const summary=node("p","task-caption","No plan details reported");
    if(provenance instanceof Node)summary.append(" · ",provenance);
    return summary;
  }
  return facts([
    ["Next action",authored(progress.next_action)],
    ["Wake reason",authored(progress.wake_reason)],
    ["Evidence outstanding",authored(progress.evidence_outstanding)],
    ["Blockers",authored(progress.blockers)],
    ["Intervention",intervention],
    ["Progress source",provenance]
  ],"task-facts task-progress");
}
function query(fields){
  const params=new URLSearchParams();
  for(const [k,value] of Object.entries(fields))if(value)params.set(k,value);
  return params.size?"&"+params:"";
}

// One browser is also used on Work. Only a selected task or one page is held.
// No background task edits, drafts, work records or messages in browser storage.
export function taskBrowser({root,api,name,openChat,current,changed,contact,backLabel=()=>"‹ Back to Team"}){
  let page,request,busy=false,linking=false,signature="",lastRead=0,member="",selection=null;
  let clockFormat;
  const team=root.id==="team-task-work";
  const dialog=root.closest("dialog");
  const taskList=team&&$("team-task-list");
  if(taskList)taskList.onclick=()=>{
    if(!taskList.hidden&&current()&&page?.item&&page.parent&&!linking)load(page.parent,false,page.anchor);
  };
  // A replacement read can keep the same loading control on screen.
  // Its focus belongs to the mounted control, not the request it outlives.
  let suspended,pendingReturn,parkedStatus;
  const display=(names,key)=>memberDisplayName(names?.[key]||name(key)||key);
  const embedded=root.id==="directory-work";
  const scroller=embedded?document.scrollingElement:root;
  const searchBar=node("form","task-search"),taskQuery=node("input");
  taskQuery.type="search";taskQuery.placeholder="Title or ID";taskQuery.ariaLabel="Search tasks by title or ID";
  taskQuery.autocomplete="off";
  // Match the server’s trimmed Unicode codepoint limit, not UTF-16 maxlength.
  const searchText=()=>trimUnicodeWhitespace(taskQuery.value);
  function checkSearch(){
    taskQuery.setCustomValidity(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\uD800-\uDFFF]/u.test(taskQuery.value)?
      "Use plain text for task search.":[...searchText()].length>100?"Use up to 100 characters for task search.":"");
    if(taskQuery.validity.customError)taskQuery.setAttribute("aria-invalid","true");
    else taskQuery.removeAttribute("aria-invalid");
  }
  const setSearch=value=>{taskQuery.value=value;checkSearch();};
  const searchSubmit=node("button","task-action","Search");searchSubmit.type="submit";
  const searchStatus=node("span","sr");searchStatus.setAttribute("role","status");
  let searchVersion=0,searchReader;
  const clearSearchStatus=()=>{searchVersion++;searchStatus.textContent="";};
  taskQuery.addEventListener("input",()=>{clearSearchStatus();checkSearch();});
  if(embedded){
    // Native Tab can deliver the first edit before scrolling the document.
    // Follow a new text-field visit or actual edit, not a passive receipt,
    // reader motion or the release of a previously held Tab.
    const revealSearch=({type,isTrusted,isComposing,relatedTarget})=>{
      if(isTrusted&&!isComposing&&current()&&document.activeElement===taskQuery&&
         (type!=="focus"||relatedTarget?.getClientRects().length&&relatedTarget!==parkedStatus))
        revealControl(taskQuery);
    };
    taskQuery.addEventListener("focus",revealSearch);
    taskQuery.addEventListener("input",revealSearch);
  }else if(root.id==="side-work"){
    // Native search focus can reveal only the caret, even after focus fires.
    // Show the field now and follow this visit through placement and resize.
    taskQuery.addEventListener("focus",()=>{
      if(!current()||!taskQuery.matches(":focus-visible"))return;
      searchReader?.close();
      revealControl(taskQuery);
      searchReader=ownedReader(taskQuery,{port:root,current,revealOrigin:true});
      searchReader?.follow();
    });
  }
  searchBar.addEventListener("focusout",clearSearchStatus);
  searchBar.append(taskQuery,searchSubmit,searchStatus);
  searchBar.onsubmit=e=>{
    e.preventDefault();
    if(!page||page.item||page.message||linking||!current())return;
    checkSearch();
    if(!taskQuery.reportValidity())return;
    const search=searchText();
    if(!busy||search!==(page.search||"")||page.path.length)load(home(page.filter,search),false,null,"",search?searchVersion:null);
  };
  // Search is explicit. Down may follow an existing read, never submit one.
  const currentSearch=()=>current()&&page&&!page.item&&!page.message&&!linking&&
    taskQuery.validity.valid&&searchText()===(page.search||"");
  const resultFocus=searchResultFocus(taskQuery,
    ()=>!busy&&currentSearch()&&root.querySelector(".task-card:enabled"),
    ()=>busy&&currentSearch()&&request);
  // A newer reader gesture supersedes a pending Down even when it does not
  // blur the search field. Embedded Work scrolls in the document itself.
  for(const type of ["wheel","touchstart","pointerdown"])
    (embedded?document:dialog||root).addEventListener(type,e=>{
      if(e.isTrusted)resultFocus.cancel();
    },{capture:true,passive:true});
  // Keep the one list search field mounted through page reads. An older
  // read or passive refresh must not replace a newer draft or its caret.
  function render(...children){
    if(page&&!page.item&&!page.message){
      if(searchBar.parentElement!==root)root.prepend(searchBar);
      if(children.length!==1||root.childNodes.length!==2||root.lastElementChild!==children[0]){
        for(const child of [...root.children])if(child!==searchBar)child.remove();
        root.append(...children);
      }
    }else if(children.length!==1||root.childNodes.length!==1||root.firstChild!==children[0])
      root.replaceChildren(...children);
    if(team)showTaskList(!!page?.item&&!page.message&&!!root.querySelector(".task-context"));
  }
  const outputKeys=new WeakMap();
  const offset=el=>el.getBoundingClientRect().top-(embedded?0:root.getBoundingClientRect().top);
  // Remember a position and an identifier, not the old list or its contents.
  // Only a fresh authorized page can supply the card or source on return.
  function readingBounds(){return readerBounds(embedded?null:root);}
  function fullyVisible(el){return fullyInReader(el,embedded?null:root);}
  function readingFocus(el){
    const r=el.getBoundingClientRect(),b=readingBounds();
    return {fullyVisible:fullyVisible(el),offscreen:r.bottom<=b.top||r.top>=b.bottom,scroll:scroller.scrollTop};
  }
  function focusReading(el,reading,keepAnchor=false){
    el.focus({preventScroll:true});
    if(document.activeElement!==el)return;
    if(!reading.fullyVisible){
      // An unchanged detail control can be offscreen while the reader
      // looks at evidence. Preserve that reading position, not auto-reveal.
      if(!keepAnchor)scroller.scrollTop=reading.scroll;
      return;
    }
    revealControl(el);
  }
  function revealControl(el){
    if(!fullyVisible(el)){
      // Nearest can leave both edges clipped when the title outgrows the pane.
      const b=readingBounds(),block=el.getBoundingClientRect().height>b.bottom-b.top?"start":"nearest";
      el.scrollIntoView({block,behavior:"instant"});
      const r=el.getBoundingClientRect();
      const delta=r.top<b.top?Math.floor(r.top-b.top):r.bottom>b.bottom?Math.ceil(r.bottom-b.bottom):0;
      if(delta&&Math.abs(delta)<=1)scroller.scrollBy({top:delta,behavior:"instant"});
    }
  }
  // A visual reading position can differ from keyboard focus. Keep an exact
  // current article, not a raw scroll offset, when offscreen detail focus survives.
  let outputRemainder;
  const outputAperture=()=>{
    const b=readingBounds();
    return [innerWidth,innerHeight,scroller.clientWidth,scroller.clientHeight,b.top,b.bottom,b.left,b.right].join("/");
  };
  // A genuine departure, even one followed by a return to the same offset,
  // starts a new read. A queued scroll from our own restoration sees its
  // already-recorded actual position and leaves the remainder intact.
  (embedded?document:root).addEventListener("scroll",()=>{
    if(outputRemainder&&scroller.scrollTop!==outputRemainder.scroll)outputRemainder=null;
  },{passive:true});
  root.addEventListener("focusout",e=>{
    if(outputRemainder?.active===e.target)outputRemainder=null;
  });
  function outputAnchor(active,carry){
    const old=outputRemainder;outputRemainder=null;
    const aperture=outputAperture(),prior=carry&&old?.active===active&&old.page===page&&old.scroll===scroller.scrollTop&&
      old.aperture===aperture?old:null;
    const rows=[...root.querySelectorAll(".task-update")].filter(row=>outputKeys.has(row));
    const b=readingBounds(),anchors=[];
    for(const row of rows){
      const r=row.getBoundingClientRect(),top=Math.max(r.top,b.top),bottom=Math.min(r.bottom,b.bottom),
        left=Math.max(r.left,b.left),right=Math.min(r.right,b.right);
      if(top>=bottom||left>=right||!row.contains(document.elementFromPoint((left+right)/2,(top+bottom)/2)))continue;
      const key=outputKeys.get(row);
      if(rows.filter(el=>outputKeys.get(el)===key).length===1)anchors.push({key,y:offset(row)});
    }
    return anchors.length?{anchors,prior,aperture,page,carry}:undefined;
  }
  function restoreOutputAnchor(box,captured,active){
    if(!captured)return false;
    const rows=[...box.querySelectorAll(".task-update")],aperture=outputAperture();
    for(const at of captured.anchors){
      const same=rows.filter(row=>outputKeys.get(row)===at.key);
      if(same.length!==1)continue;
      const delta=offset(same[0])-at.y;
      const carry=captured.carry&&captured.page===page&&captured.aperture===aperture&&captured.prior?.key===at.key?
        captured.prior.residual:0;
      const ideal=scroller.scrollTop+delta+carry,max=Math.max(0,scroller.scrollHeight-scroller.clientHeight);
      const bounded=Math.max(0,Math.min(max,ideal));
      scroller.scrollTop=bounded;
      const actual=scroller.scrollTop,residual=ideal-actual;
      if(captured.carry&&captured.page===page&&document.activeElement===active&&ideal===bounded&&actual>0&&actual<max&&Math.abs(residual)<=1)
        outputRemainder={active,page,key:at.key,scroll:actual,aperture,residual};
      return true;
    }
    return false;
  }
  // Retain native selections only across consecutive, exact current task
  // passages or outputs that remain completely unchanged in the same order.
  // Keep the selected nodes attached while rebuilding the fresh surrounding page.
  function selectedReadingPage(box){
    const old=root.childNodes.length===1&&root.firstElementChild;
    if(!old||!old.matches(".task-page"))return box;
    const keyFor=row=>outputKeys.get(row)??row.dataset.taskPassage;
    const linked=team&&page.message;
    // A visible unfocused embedded reader can still own one plain task
    // description or expected-result passage. Keep other selections under
    // the existing focused-reader policy and the exact row matcher below.
    const visibleBlur=embedded&&!document.hasFocus()&&!document.hidden&&document.activeElement===document.body;
    let selected=linked?[]:selectedChildRange(old,row=>keyFor(row)!==undefined&&
      (!visibleBlur||row.matches(".task-copy")&&row.dataset.taskPassage!==undefined),visibleBlur);
    if(visibleBlur&&selected.length!==1)selected=[];
    // Clicking passive prose in the Team modal focuses the dialog itself.
    // Its exact linked target is still this reader's native selection.
    if(linked&&[dialog,document.body].includes(document.activeElement)){
      const selection=document.getSelection(),target=old.querySelector(":scope > .task-target");
      if(target&&keyFor(target)!==undefined&&selection?.rangeCount===1&&!selection.isCollapsed&&
         target.contains(selection.anchorNode)&&target.contains(selection.focusNode))selected=[target];
    }
    if(!selected.length)return box;
    const prior=[...old.children],children=[...box.children];
    const at=children.findIndex(row=>keyFor(row)===keyFor(selected[0]));
    if(at<0||!selected.every((row,i)=>{
      const key=keyFor(row),same=el=>keyFor(el)===key,fresh=children[at+i];
      return prior.filter(same).length===1&&children.filter(same).length===1&&
        fresh&&same(fresh)&&row.isEqualNode(fresh);
    }))return box;
    for(const row of prior)if(!selected.includes(row))row.remove();
    selected[0].before(...children.slice(0,at));
    selected.at(-1).after(...children.slice(at+selected.length));
    return old;
  }
  // Keep only an unchanged focused read action in the same list. Reparenting
  // its button (even into the same grid) cancels a native held Space press.
  function retainedTaskPage(box,grid,focus){
    const oldGrid=focus?.parentElement,old=oldGrid?.parentElement;
    if(!focus?.matches(".task-card:enabled")||!oldGrid.matches(".task-cards")||
       !old?.matches(".task-page")||old.parentElement!==root||root.childNodes.length!==2||root.lastElementChild!==old)return;
    const prior=[...oldGrid.children],fresh=[...grid.children],same=row=>row.dataset.key===focus.dataset.key;
    const i=fresh.findIndex(same);
    if(prior.filter(same).length!==1||fresh.filter(same).length!==1||!fresh[i].isEqualNode(focus))return;
    for(const row of prior)if(row!==focus)row.remove();
    focus.before(...fresh.slice(0,i));focus.after(...fresh.slice(i+1));
    const children=[...box.children],at=children.indexOf(grid);
    for(const child of [...old.children])if(child!==oldGrid)child.remove();
    oldGrid.before(...children.slice(0,at));oldGrid.after(...children.slice(at+1));
    return old;
  }
  function anchor(el,carryOutput=false){
    // A focused Retry still belongs to the requested page of this stream.
    if(el.dataset.workControl==="retry"&&page.landing)return page.landing;
    const action=el.dataset.workControl,at={key:el.dataset.key,source:el.dataset.source,action,y:offset(el)};
    if(dialog)at.outer=dialog.scrollTop;
    // Carry keyboard tracking only while the reader still owns this control.
    // Replacing the page ends the original focus visit and its resize observer.
    if((action||at.source)&&readingIds.get(el)?.())at.followControl=true;
    else if(action?.startsWith("detail:")||at.source||action==="refresh"||
      (page?.item&&!signature.startsWith("error:")&&(action==="back"||/^(links|outputs|events):(older|newer):/.test(action||""))))
      at.reading=readingFocus(el);
    if(at.reading?.offscreen)at.article=outputAnchor(el,carryOutput);
    else outputRemainder=null;
    return at;
  }
  function action(caption,run,key,cls){
    const b=button(caption,run,cls);b.dataset.workControl=key;return b;
  }
  function inView(el){
    const r=el.getBoundingClientRect(),area=embedded?{top:0,bottom:innerHeight}:root.getBoundingClientRect();
    return r.height>0&&r.top>=Math.max(0,area.top)&&r.bottom<=Math.min(innerHeight,area.bottom);
  }
  function followControl({target}){
    if(target.matches("button:focus-visible"))followReading(target);
  }
  function focusControl(el,reveal){
    el.focus({preventScroll:true});
    if(!reveal||document.activeElement!==el)return;
    // Restored recovery actions can move again when the pane reflows.
    if(el.matches(':focus-visible,.task-title,[data-work-control^="detail:section:"]'))followReading(el);
    else revealControl(el);
  }
  function position(box,at,focusPage,reveal=true){
    if(!root.getClientRects().length)return;
    if(at?.section){
      // An explicit detail page belongs to one history stream, not to a
      // new task. Reveal its newly read section rather than the task title.
      const section=box.querySelector('[data-work-control="detail:section:'+at.section+'"]');
      if(section){
        section.focus({preventScroll:true});
        if(reveal&&document.activeElement===section){
          section.scrollIntoView({block:"start",behavior:"instant"});
          followReading(section);
        }
      }else{
        const safe=box.querySelector(".task-refresh");
        if(safe)focusControl(safe,reveal);
      }
      return;
    }
    if(team&&at?.action==="back"&&!taskList.hidden){
      taskList.focus({preventScroll:true});return;
    }
    let row=at&&Array.from(box.querySelectorAll(".task-card,.task-conversation,[data-work-control]")).find(el=>
      at.key?el.dataset.key===at.key:at.source?el.dataset.source===at.source:at.action&&el.dataset.workControl===at.action);
    // A contact can move into a closed disclosure when a task gains a
    // lead. Keep the reader at the disclosure without opening it.
    for(let group=row?.closest("details:not([open])");group;group=group.parentElement?.closest("details:not([open])")){
      const summary=group.querySelector(":scope > summary");
      if(!summary?.contains(row))row=summary;
    }
    if(row&&!row.disabled){
      // The header and reader can scroll together in a short dialog. The
      // inner offset is relative to that reader, not to the viewport.
      if(reveal&&at.outer!=null)dialog.scrollTop=at.outer;
      if(at.reading&&reveal){
        if(at.reading.fullyVisible)scroller.scrollTop+=offset(row)-at.y;
        const keepAnchor=at.reading.offscreen&&!!at.article;
        focusReading(row,at.reading,keepAnchor);
        if(keepAnchor&&document.activeElement===row&&!restoreOutputAnchor(box,at.article,row))
          scroller.scrollTop=at.reading.scroll;
        return;
      }
      if(reveal)scroller.scrollTop+=offset(row)-at.y;
      if(at.followControl)return focusControl(row,reveal);
      row.focus({preventScroll:true});
      if(at.followId&&document.activeElement===row)return followTask(row);
      const y=offset(row),height=embedded?innerHeight:root.clientHeight;
      if(reveal&&(y>=height||y+row.offsetHeight<=0))row.scrollIntoView({block:"nearest",behavior:"instant"});
      return;
    }
    if(at?.key||at?.action||team&&at?.source){
      // A historical result can keep its key but stop accepting links.
      // Use the same safe fallback as a removed control.
      const safe=box.querySelector(".task-refresh");
      if(safe){
        if(at.reading&&reveal)focusReading(safe,at.reading);
        else focusControl(safe,reveal);
      }
      return;
    }
    if(embedded){
      if(offset(root)<0||offset(root)>innerHeight-100)root.scrollIntoView({block:"start",behavior:"instant"});
    }else root.scrollTop=0;
    if(at||focusPage){
      const target=(!at&&box.querySelector(".task-title,.task-card:enabled"))||box.querySelector("button");
      if(target){
        if(target.tagName!=="BUTTON")target.tabIndex=-1;
        // An explicit new task or Retry can focus a title below the compact
        // toolbar. Reveal that owned title, not a previous reading anchor.
        if((team||embedded||root.id==="side-work")&&!at&&focusPage&&reveal&&target.matches(".task-title"))
          focusControl(target,true);
        else target.focus({preventScroll:true});
        if(page.search&&target.matches(".task-card:focus-visible"))followTask(target);
      }
    }
  }
  function reset(){
    searchReader?.close();searchReader=null;
    if(team&&page?.message)text("team-task-close",backLabel());
    if(team)showTaskList(false);
    request?.abort();suspended=request=page=pendingReturn=parkedStatus=null;
    signature="";busy=linking=false;lastRead=0;selection=null;member="";outputRemainder=null;
    setSearch("");clearSearchStatus();root.replaceChildren();root.removeAttribute("aria-busy");
  }
  // A chat or hidden tab can outlive both the assignment and permissions.
  // Keep navigation coordinates only. A discussion returns through a fresh
  // task read and an exact source match, never cached message content.
  function suspend(){
    if(!page)return;
    // Recheck the task ID before displaying its title again.
    delete page.selectedDisplay;
    const focused=document.activeElement;
    const at=page.message?page.anchor:focused===taskList?{action:"back"}:
      root.contains(focused)&&focused.matches(".task-card,.task-conversation,[data-work-control]")?anchor(focused):null;
    const saved={member,page:page.message?page.parent:page,at,query:taskQuery.value};
    if(focused===taskQuery)saved.caret=[taskQuery.selectionStart,taskQuery.selectionEnd,taskQuery.selectionDirection];
    reset();suspended=saved;
  }
  function describeRecovery(note,...controls){
    note.id=root.id+"-read-error";
    for(const control of controls)if(control)control.setAttribute("aria-describedby",note.id);
    return note;
  }
  function offline(){
    if(linking||!current()||root.querySelector("[data-work-control=resume]"))return;
    const owned=root.contains(document.activeElement)||document.activeElement===taskList;
    suspend();
    const retry=action("Retry",()=>{if(current()&&root.contains(retry))changed();},"resume");
    if(suspended)suspended.retry=retry;
    const warning=describeRecovery(node("p","task-warning","Couldn’t check your access. Reconnecting…"),retry);
    warning.setAttribute("role","status");
    root.replaceChildren(warning,retry);
    if(owned)retry.focus({preventScroll:true});
  }
  function resume(quiet=false){
    if(!suspended||!current())return;
    const saved=suspended;
    member=saved.member;suspended=null;
    const read=load(saved.page,quiet,quiet?null:saved.at);
    if(!saved.page.item){
      setSearch(saved.query);
      // Resume only the interrupted field. A deliberate Retry or a new
      // focus outside the reader owns the next keyboard action.
      if(saved.caret&&!saved.retry&&!quiet&&document.hasFocus()&&document.activeElement===document.body&&taskQuery.getClientRects().length){
        taskQuery.focus({preventScroll:true});
        taskQuery.setSelectionRange(...saved.caret);
      }
    }
    return read;
  }
  const home=(who=member,search="")=>({filter:who,path:[],...(search?{search}:{})});
  function controls(parent,previous,next,caption="Older",scope="path"){
    if(!previous&&!next)return;
    const bar=node("div","task-nav");
    const key=(dir,target)=>scope+":"+dir+":"+JSON.stringify(target[scope]||[]);
    // A detail can have three independent pagers. Keep the short
    // visible command but distinguish its exact section in native names.
    const section={links:team?"linked discussions":"discussions",outputs:"submissions",events:"updates"}[scope];
    const pageAction=(label,dir,target)=>{
      const control=action(label,()=>load(target),key(dir,target));
      if(section)control.ariaLabel=label+" "+section;
      return control;
    };
    if(previous)bar.append(pageAction("Newer","newer",previous));
    if(next)bar.append(pageAction(caption,"older",next));
    parent.append(bar);
  }
  function title(card,timestamp,showKey=false){
    const head=node("div","task-byline"),kind=types[card.key.split(":")[0]]||"Task";
    head.append(node("span","",showKey?kind+" · "+card.key:kind),timestamp(card.updated));
    return head;
  }
  function status(card){
    const state=workState(card)||card.state;
    const labels=card.key.startsWith("case:")?caseLabels:workState(card)?workLabels:{};
    const badge=node("span","task-state",Object.hasOwn(labels,state)?labels[state]:label(state));
    badge.classList.toggle("closed",card.closed);
    badge.classList.toggle("attention",!card.historical&&!card.closed&&attention.has(state));
    return badge;
  }
  function backCaption(here){
    if(!team)return "‹ "+(here.back?"Knowledge":here.message?"Task":"Tasks");
    if(here.anchor)return here.parent.search?"‹ Back to results":"‹ Back to tasks";
    const who=here.parent.filter;
    if(!who)return "All tasks";
    const person=contact.label(who,name(who));
    return person?"Tasks with "+memberDisplayName(person):"Member tasks";
  }
  function backButton(here){
    return action(backCaption(here),()=>{
      if(page!==here||!current())return;
      if(here.back)here.back();
      else load(here.parent,false,here.anchor);
    },"back","task-back");
  }
  // A task can come from a filtered member or a search. Keep that distinct
  // destination beside Back to Team while the report scrolls underneath.
  function showTaskList(visible){
    const active=visible&&!!page?.parent;
    const {search,filter}=active?page.parent:{};
    const short=active?(search?"Results":filter?"Member tasks":"All tasks"):"";
    const detail=search||filter&&contact.label(filter,name(filter));
    const label=detail?short+" for "+detail:short;
    taskList.hidden=!active;
    taskList.classList.toggle("task-back",active);
    if(taskList.title!==label)taskList.ariaLabel=taskList.title=label;
    if(taskList.textContent!==short)taskList.textContent=short;
  }
  function heading(box,caption){
    const row=node("div","task-nav");
    if(page.parent&&!(team&&(page.message||page.item)))row.append(backButton(page));
    if(caption)row.append(node("strong","",caption));
    row.append(action("Refresh",()=>load(page,true),"refresh","task-refresh"));
    box.append(row);
    return row;
  }
  const readingIds=new WeakMap();
  // A keyboard-selected task can outgrow the pane. Keep its distinguishing
  // suffix visible through reflow until the reader moves away.
  function followTask(target){
    const label=target.querySelector(page.search?".task-byline span":"strong");
    function reveal(){
      if(fullyVisible(label))return;
      const {top,bottom}=readingBounds();
      const block=page.search&&label.getBoundingClientRect().height>bottom-top?"end":"start";
      label.scrollIntoView({block,inline:"nearest",behavior:"instant"});
    }
    if(!page.search)return reveal();
    // Complete native focus positioning before tracking reader motion.
    // WebKit can otherwise scroll the card after the first layout sample.
    target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    followReading(target,label,reveal);
  }
  function followReading(target,label=target,reveal=()=>revealControl(target)){
    reveal();
    const container=target.parentElement,events=embedded?document:root;
    const focused=()=>current()&&document.activeElement===target?target:null;
    // A viewport change can also clamp the old scroll offset. A scrollbar
    // movement in an unchanged layout belongs to the reader instead.
    const section=target.dataset.workControl?.startsWith("detail:section:");
    const layout=()=>[scroller.clientWidth,scroller.clientHeight,scroller.scrollHeight,
      ...(section?[innerWidth,innerHeight,window.visualViewport?.width,window.visualViewport?.height]:[])].join();
    // Focus can center the card before the first layout sample. If the
    // reader instead scrolls it out of view, even before the scroll event,
    // neither the first sample nor a replacement should bring it back.
    const sample=()=>({layout:layout(),top:scroller.scrollTop,end:scroller.scrollHeight,height:innerHeight});
    let shown=sample(),ready=false;
    const limit=()=>Math.max(0,scroller.scrollHeight-scroller.clientHeight);
    const motion=watchReaderScroll({events,scrollEvents:embedded?window:root,focused,
      position:()=>scroller.scrollTop,limit,
      sampled:scroll=>{if(scroll&&ready&&layout()===shown.layout)stop();}});
    const size=new ResizeObserver(follow);
    const owned=()=>{
      if(!focused()||motion.focused())return false;
      const top=scroller.scrollTop;
      if(top===shown.top||!readingFocus(target).offscreen)return true;
      const changed=layout()!==shown.layout;
      // A docked section can scroll with the browser's native anchoring
      // before resize delivery, even far from the end. Its true reader
      // motion has already relinquished ownership above.
      if(section&&changed)return true;
      // Reflow can clamp the offset before the header and wrapping settle.
      // A jump farther from the end than either viewport is a reader move.
      return top<shown.top&&changed&&
        Math.min(shown.end,scroller.scrollHeight)-top<=Math.max(shown.height,innerHeight);
    };
    function stop(){
      motion.close();size.disconnect();readingIds.delete(target);
      window.removeEventListener("resize",follow);
    }
    function follow(){
      if(!owned())return stop();
      reveal();motion.reset();shown=sample();ready=true;
    }
    readingIds.set(target,owned);
    size.observe(root);size.observe(label);size.observe(container);
    window.addEventListener("resize",follow);
    target.addEventListener("blur",stop,{once:true});
  }
  function list(box,data,timestamp){
    if(page.filter!==data.member||(page.search||"")!==(data.search||""))throw Error();
    heading(box,selection?"Choose a task":page.filter?"Tasks with "+display(data.names,page.filter):"All tasks");
    const filter=page.filter;
    if(member||selection){
      const bar=node("div","task-filter");
      if(member){
        for(const who of [member,""]){
          const b=action(who?"This member":"Everyone",()=>load(home(who,page.search)),"filter:"+who);
          b.setAttribute("aria-pressed",String(who===filter));bar.append(b);
        }
      }
      if(selection)bar.append(action("Cancel",()=>{selection=null;load(home());},"cancel:"+selection.thread+":"+selection.id));
      box.append(bar);
    }
    if(selection)box.append(node("p","task-caption","Link message #"+selection.id+". Links keep existing chat access."));
    if(!data.items.length)box.append(node("p","task-empty",page.search?(
      page.path.length?"No matching tasks on this page. Choose Newer to review the previous page.":
      "No matching tasks. Try a shorter title or exact ID."):
      filter&&!page.path.length&&!data.before?"No assignments or submissions recorded yet.":"No tasks on this page."));
    const grid=node("div","task-cards"),projections=[];
    for(const card of data.items){
      const item=button(null,()=>selection?link(card,selection,true,anchor(item),item):
        load({item:card.key,parent:page,anchor:anchor(item),selectedDisplay:
          item.querySelector(".task-byline > span")?.textContent.includes(card.key)?
            {title:item.querySelector(":scope > strong").textContent,key:item.querySelector(".task-byline > span").textContent}:null}),"task-card");
      item.dataset.key=card.key;
      item.append(title(card,timestamp,!!page.search),node("strong","",visibleTaskTitle(card)));
      const sub=node("div","task-byline");
      const people=responsibleMembers(card).map(id=>display(data.names,id));
      sub.append(status(card),node("span","task-team",people.join(", ")||"No assignee"));
      item.append(sub);
      if(selection&&card.historical)item.disabled=true;
      if(selection&&!card.historical)item.append(node("span","task-choose","Link here"));
      grid.append(item);
      if(!page.search){
        const keyLabel=item.firstElementChild.firstElementChild;
        const parts=[...item.querySelectorAll(".task-byline > :not(time), :scope > strong, :scope > .task-choose")].map(el=>el.textContent);
        projections.push({id:card.key,keyLabel,parts});
      }
    }
    // Exact task keys distinguish otherwise identical visible task cards.
    // Relative age can converge during a clock-only read, so it cannot
    // distinguish a stable task identity. Unique remaining labels stay compact.
    const marks=identitySuffixes(projections,row=>row.parts.join(" "),row=>row.id,{
      labels:(row,mark)=>[[line(row.parts[0],mark),...row.parts.slice(1)].join(" ")]
    });
    for(const row of projections)if(marks.has(row.id))row.keyLabel.textContent=line(row.parts[0],marks.get(row.id));
    box.append(grid);
    const path=page.path;
    controls(box,path.length?{...page,path:path.slice(0,-1)}:null,
      data.before?{...page,path:[...path,data.before]}:null,"Earlier tasks");
    return grid;
  }
  function sectionHeading(box,field,caption){
    const heading=node("h4","",caption);
    heading.tabIndex=-1;heading.dataset.workControl="detail:section:"+field;
    box.append(heading);
  }
  function paginator(box,field,cursor){
    const path=page[field]||[];
    const target=values=>({...page,[field]:values,landing:{section:field}});
    controls(box,path.length?target(path.slice(0,-1)):null,cursor?target([...path,cursor]):null,"Older",field);
  }
  // Contact is offered only by a view that can return to this exact task.
  // A recorded name alone never grants a current contact.
  function contactLabel(b,label){
    b.ariaLabel=b.title="Message "+label;
    if(team)b.replaceChildren(pathIcon("M20 11a8 8 0 0 1-8 8H7l-4 2 1.5-5A8 8 0 1 1 20 11ZM8 11h.01M12 11h.01M16 11h.01"),node("bdi","",memberDisplayName(label)));
    else b.textContent=memberDisplayName(label);
  }
  function taskContacts(card,names){
    const labels=new Map();
    if(!contact||card.historical||card.closed)return labels;
    for(const id of new Set([...responsibleMembers(card),card.creator,card.supervisor])){
      const expected=id&&names?.[id],label=expected&&contact.label(id,expected);
      if(label)labels.set(id,label);
    }
    return labels;
  }
  function memberFacts(card,names,contacts){
    const notice=node("small","contact-status");notice.setAttribute("role","status");
    const people=(role,ids)=>{
      if(!ids.length)return role==="responsible"?"No assignee":"";
      if(!contact||card.historical||card.closed)return ids.map(id=>display(names,id)).join(", ");
      const content=document.createDocumentFragment();
      ids.forEach((id,i)=>{
        if(i&&!team)content.append(", ");
        const expected=names?.[id],label=contacts.get(id);
        if(!label){content.append(team?node("span","",display(names,id)):display(names,id));return;}
        const entry=node("span");entry.dataset.workContactMember=id;entry.dataset.workContactName=expected;
        const b=action("",()=>{
          if(!current()||page?.item!==card.key||!root.contains(b))return;
          if(team)b.focus({preventScroll:true});
          const reason=contact.open(id,expected);
          if(reason)notice.textContent=reason;
        },"detail:contact:"+role+":"+id,"quiet task-contact");
        contactLabel(b,label);entry.append(b);content.append(entry);
      });
      return content;
    };
    const currentIds=responsibleMembers(card);
    const responsible=["Responsible",people("responsible",currentIds)];
    const currentSet=new Set(currentIds);
    const previous=card.assignees.filter(id=>!currentSet.has(id)).map(id=>display(names,id));
    const created=["Created by",people("creator",card.creator?[card.creator]:[])];
    const supervisor=["Supervisor",people("supervisor",card.supervisor?[card.supervisor]:[])];
    // With no current lead, expose an existing route to ask about the
    // assignment. A previous contributor alone is never a contact.
    const ask=team&&!currentIds.length&&[supervisor,created].find(([,value])=>value?.querySelector?.(".task-contact"));
    const list=facts([
      ...(ask===created?[]:[created]),
      ...(team?[]:[responsible]),
      [workState(card)==="needs_assignment"?"Previous lead":card.closed?"Other participants":"Earlier contributors",previous.join(", ")],
      ...(ask===supervisor?[]:[supervisor]),
      ["Shared with",card.audience==="team"?"Team":card.audience==="studio"?"Studio":""]
    ],"task-facts");
    const rows=[];
    if(team){
      const primary=[responsible];
      if(ask)primary.push([ask===supervisor?"Ask supervisor":"Ask creator",ask[1]]);
      rows.push(facts(primary,"task-facts task-responsible"));
      if(list.childElementCount){
        const more=node("details","task-roles"),summary=node("summary","","People and sharing"),here=page;
        summary.dataset.workControl="detail:roles:"+card.key;
        more.open=!!here.roles;
        more.ontoggle=()=>{if(page===here&&root.contains(more))here.roles=more.open;};
        more.append(summary,list);rows.push(more);
      }
    }else rows.push(list);
    if(contact&&!card.historical&&!card.closed)rows.push(notice);
    return rows;
  }
  function watchContacts(){
    const focused=document.activeElement;
    if(!contact||!current()||!root.contains(focused)||!focused.matches(".task-contact")||!fullyVisible(focused))return;
    return watchFocusedReader(focused,{port:scroller,current});
  }
  function refreshContacts(reader){
    if(!contact||!current())return;
    const focused=document.activeElement;
    const reading=reader?.reveal()&&root.contains(focused)&&focused.matches(".task-contact")&&readingFocus(focused);
    if(team&&page?.item&&page.parent){
      if(!taskList.hidden)showTaskList(true);
      const back=root.querySelector(".task-back"),caption=backCaption(page);
      if(back&&back.textContent!==caption)back.textContent=caption;
    }
    for(const entry of root.querySelectorAll("[data-work-contact-member]")){
      const b=entry.querySelector("button");if(!b)continue;
      const {workContactMember:id,workContactName:expected}=entry.dataset,label=contact.label(id,expected);
      if(label){if(b.title!=="Message "+label)contactLabel(b,label);continue;}
      const at=document.activeElement===b?anchor(b):null;
      entry.textContent=memberDisplayName(expected);signature="";
      if(at)position(root,at,false);
    }
    // A label above the exact focused contact can reflow it too. Capture
    // visibility before any label changes, then reveal only the owned action.
    if(reading?.fullyVisible&&document.activeElement===focused&&!fullyVisible(focused))
      focusReading(focused,reading);
  }
  function currentProgress(box,{card,names,commitments=[],events,current},timestamp){
    const state=workState(card)||card.state;
    if(card.historical||card.closed||state==="paused"||!team&&!workState(card)&&!current)return;
    // Submission and review keep the previous progress receipt. Never
    // promote it to a new blocker or next action. Each report has its own
    // author and date, independent of the task's last activity.
    const reports=commitments.filter(c=>c.state==="working"&&c.progress);
    // The latest event could belong to a former contributor. Only the
    // selected current source can lead this view, including on older pages.
    const matches=(member,source)=>current&&state==="working"&&validReport(source)&&current.reporter===member&&
      current.event===source.id&&current.reported_at===source.at;
    if(current&&!reports.some(c=>matches(c.member,c.progress_source))){
      const {blocker,next_action:next,reviewer,reporter,reported_at:at,update}=current;
      const rows=[];
      if(reviewer)rows.push(["Reviewer",reviewer==="owner"?"You":display(names,reviewer)]);
      if(blocker)rows.push([card.key.startsWith("case:")?"Decision needed":"Blocked by",blocker]);
      const showNext=next&&!card.key.startsWith("peer:");
      if(showNext)rows.push(["Next action",next]);
      if(rows.length||update){
        const report=node("section","task-report");
        if(rows.length)report.append(reportFacts(rows));
        if(update&&update!==blocker&&(!showNext||update!==next))report.append(node("p","task-copy",update));
        if(reporter||at){
          const by=node("div","task-reporter",reporter?"Reported by "+display(names,reporter):"Requested");
          if(at)by.append(" · ",timestamp(at));
          report.append(by);
        }
        box.append(report);
      }
    }
    reports.sort((a,b)=>Number(!!b.progress.blockers)-Number(!!a.progress.blockers)||
      (b.progress_source?.at||0)-(a.progress_source?.at||0));
    for(const {member,progress,progress_source:source} of reports){
      const rows=[["Blockers",progress.blockers],
        ["Help requested",progress.intervention?.requested===true&&(progress.intervention.when||"Yes")],
        ["Next action",progress.next_action]].filter(([,value])=>typeof value==="string"&&value.trim());
      const sourceKnown=validReport(source);
      // Only the exact timeline receipt can supply accompanying text.
      // A commitment body or a later event might be unrelated.
      const event=sourceKnown&&events.find(e=>e.id===source.id&&e.actor===member&&e.at===source.at&&e.kind==="update");
      const body=event?.body||(matches(member,source)&&current.update);
      if(!rows.length&&!body)continue;
      const by=node("div","task-reporter","Reported by "+display(names,member));
      const report=node("section","task-report");
      if(sourceKnown)by.append(" · ",timestamp(source.at));
      if(rows.length)report.append(reportFacts(rows));
      if(body)report.append(node("p","task-copy",body));
      report.append(by);box.append(report);
    }
  }
  function reportFacts(rows){
    const list=facts(rows,"task-facts task-next");
    for(const value of list.querySelectorAll("dd"))value.dir="auto";
    return list;
  }
  function detail(box,data,contacts,timestamp){
    const {card,names,links}=data;
    if(card.key!==page.item)throw Error();
    const nav=heading(box);
    const headingText=node(team?"h2":"h4","task-title",visibleTaskTitle(card));
    headingText.tabIndex=-1;headingText.dataset.workControl="detail:title:"+card.key;
    if(team){
      const meta=title(card,timestamp,true);
      const refresh=nav.querySelector(".task-refresh");
      refresh.title=refresh.ariaLabel="Refresh task";
      refresh.replaceChildren(pathIcon("M20 11a8 8 0 1 0-2 6M20 5v6h-6"));
      nav.classList.add("task-context");
      meta.append(status(card));refresh.before(meta);box.append(headingText);
    }else box.append(title(card,timestamp,true),headingText,status(card));
    currentProgress(box,data,timestamp);
    box.append(...memberFacts(card,names,contacts));
    if(card.historical)box.append(node("p","task-caption","Previous coordination · record retained. Start fresh work with a current assignment."));
    let summary=data.summary;
    // Older case descriptions include the same next step after the criteria.
    const next=data.current?.next_action;
    if(card.key.startsWith("case:")&&next&&summary?.endsWith("\n"+next))summary=summary.slice(0,-next.length-1);
    const passage=(role,value)=>{
      const paragraph=node("p","task-copy",value);
      paragraph.dataset.taskPassage=JSON.stringify([card.key,role]);
      return paragraph;
    };
    if(summary&&(team||workState(card)))box.append(node("strong","task-kicker","Task description"));
    if(summary)box.append(passage("description",summary));
    if(data.expected)box.append(node("strong","task-kicker","Expected result"),passage("expected",data.expected));
    sectionHeading(box,"links",team?"Linked discussions":"Discussions");
    if(!links.items.length)box.append(node("p","task-caption",page.links?.length||links.before?"No linked messages on this page.":
      card.historical?"No visible messages linked.":"No linked messages to show. In a chat, open ••• on a message and choose Link to task."));
    // Age can converge and the three-line preview also clips the author.
    // Only the conversation title and amendment are always readable.
    const discussions=links.items.map(m=>({m,id:m.thread+":"+m.id,title:discussionTitle(m),
      author:team&&m.member_id==="owner"?"You":display(names,m.member_id),
      amended:m.superseded_by||m.superseded?"Amended · historical discussion":""}));
    const marks=identitySuffixes(discussions,row=>line(row.title,row.amended),row=>"Message #"+row.m.id,{
      labels:(row,mark)=>[line(row.title,row.amended,mark)]
    });
    for(const {m,id,title,author,amended} of discussions){
      const row=node("div","task-source"),go=button(null,()=>{
        if(root.contains(go)&&page?.item===card.key)load({message:m,parent:page,anchor:anchor(go)});
      },"task-conversation");
      go.dataset.source=id;
      const by=node("div","task-byline");
      by.append(node("strong","",title),timestamp(m.created_at));
      if(amended)by.append(node("small","",amended));
      const mark=marks.get(id);
      if(mark)by.append(node("small","task-source-id",mark));
      const sample=node("span","task-sample");
      sample.append(author+" · ",node("bdi","",String(m.body)));
      go.append(by,sample);
      row.append(go);
      if(m.explicit){
        const remove=action("Unlink",()=>link(card,m,false,null,remove),"unlink:"+m.thread+":"+m.id,"task-unlink");
        remove.setAttribute("aria-label","Unlink message "+m.id);
        row.append(remove);
      }
      box.append(row);
    }
    paginator(box,"links",links.before);
    if(data.commitments?.length){
      box.append(node("h4","","Participation"));
      // This packet already defines the authorized names and current
      // participation judgment. Never resolve a missing reviewer or
      // handoff sender through the wider roster (or expose an opaque ID).
      const known=id=>typeof id==="string"&&names&&Object.hasOwn(names,id)&&typeof names[id]==="string"&&names[id];
      for(const c of data.commitments){
        const by=node("div","task-byline");
        const reviewer=["approved","changes"].includes(c.state)&&known(c.reviewer);
        const sender=c.state==="offered"&&known(c.from_member);
        const context=reviewer?" · Reviewed by "+reviewer:sender?" · Handoff from "+sender:"";
        const state=workState(card)&&c.state==="working"?"Assignment accepted":label(c.state);
        by.append(node("span","",display(names,c.member)),node("span","",state+context));
        if(Number.isSafeInteger(c.at)&&c.at>0&&Number.isFinite(new Date(c.at*1000).getTime()))
          by.append(timestamp(c.at));
        box.append(by);
        if(!card.historical&&c.progress){
          if((card.closed||c.state!=="working")&&validReport(c.progress_source))
            box.append(node("small","task-past-report","Earlier report"));
          box.append(commitmentProgress(c.progress,c.progress_source,timestamp));
        }
      }
    }
    if(data.outputs?.length||page.outputs?.length){
      sectionHeading(box,"outputs","Submissions");
      for(const out of data.outputs){
        const post=node("article","task-update");
        if(Number.isSafeInteger(out.id)&&Number.isSafeInteger(out.version))outputKeys.set(post,JSON.stringify([out.id,out.version]));
        const byline=node("small","",out.name+" · v"+out.version);
        const title=node("strong","",out.title);title.dir="auto";
        post.append(title,byline,node("p","task-copy",out.body));
        const assessment=out.contested?"Contested":out.recommended?"Used by a peer":"Reported";
        post.append(node("small","",assessment+" · "+operatorGroupEvidence(out.checks,out.uses)));
        if(out.source){
          const sourceLink=citation(out.source,"Open source");
          // Same text or URL on a different output isn't the same source.
          if(sourceLink){
            sourceLink.dataset.workControl="detail:source:"+JSON.stringify([out.id,out.version,out.source]);
            if(outputKeys.has(post)&&out.id>0&&out.version>0){
              const exact="Submission #"+out.id+" · v"+out.version;
              sourceLink.ariaLabel=exact+" · "+sourceLink.textContent;
              // A sibling arriving or leaving must not change a selected row.
              const marker=node("bdi","",exact);marker.dir="ltr";
              byline.replaceChildren(out.name+" · ",marker);
            }
          }
          post.append(sourceLink||node("small","","Source · "+out.source));
        }
        box.append(post);
      }
      paginator(box,"outputs",data.outputs_before);
    }
    if(data.events.length||page.events?.length)sectionHeading(box,"events","Updates");
    for(const e of data.events){
      const post=node("article","task-update"),by=node("div","task-byline");
      by.append(node("strong","",display(names,e.actor)),timestamp(e.at));
      post.append(by,node("small","",label(e.kind)+(e.member?" · "+display(names,e.member):"")));
      if(e.body)post.append(node("p","task-copy",e.body));
      box.append(post);
    }
    paginator(box,"events",data.before);
  }
  function discussionTitle(m,title=m.title){
    return m.thread.startsWith("group:")?channelTitle(title,m.thread.slice(6),team?"#":""):title||"Discussion";
  }
  function discussion(box,data,clock){
    const m=page.message;
    if(data.thread!==m.thread)throw Error();
    const nav=heading(box);
    const source=data.items.find(i=>i.id===m.id);
    if(!source||source.held||source.simulated){
      box.append(node("p","task-caption","This message is no longer available."));
      return;
    }
    const title=discussionTitle(m,data.group?.title);
    if(team)nav.prepend(node("h2","task-title",title));
    else box.append(node("h4","task-title",title));
    const row=node("div","task-nav");
    const warning=node("p","task-warning");
    warning.hidden=true;warning.setAttribute("role","status");
    const open=action("Open conversation",()=>{
      if(!current()||!root.contains(open)||page?.message!==m)return;
      const message=openChat(m);
      warning.textContent=message||"";
      warning.hidden=!message;
    },"open:"+m.thread+":"+m.id,"task-open");
    const linked="Linked message #"+m.id;
    row.append(node("strong","task-kicker",linked));
    if(!team)open.ariaDescription=linked;
    row.append(open);
    box.append(row);
    box.append(warning);
    const log=node("div","task-context");
    const start=data.items.indexOf(source);
    for(const item of data.items.slice(Math.max(0,start-5),start+1)){
      const post=node("article","task-update");
      post.classList.toggle("task-target",item.id===m.id);
      const stamp=node("small","",taskClockText(clock,item.created_at));
      stamp.dataset.discussionTime=item.created_at;
      post.append(node("strong","",item.member_id==="owner"?"You":display(data.names,item.member_id)),stamp);
      // Earlier context also shows original bodies, including amended ones.
      if(item.superseded_by||item.superseded)
        post.append(node("small","","Amended · historical discussion"));
      post.append(node("p","task-copy",item.held?"Message on hold":item.body));
      if(team&&item.id===m.id){
        post.dataset.taskPassage=JSON.stringify([m.thread,m.id]);
        box.append(post);
      }else log.append(post);
    }
    if(team&&log.childElementCount){
      const earlier=node("details","task-roles"),summary=node("summary","","Earlier messages"),here=page;
      summary.dataset.workControl="detail:earlier:"+m.thread+":"+m.id;
      earlier.open=!!here.earlier;
      earlier.ontoggle=()=>{if(page===here&&root.contains(earlier))here.earlier=earlier.open;};
      earlier.append(summary,log);box.append(earlier);
    }else if(!team)box.append(log);
  }
  function selectedContext(note,here){
    const selected=here.selectedDisplay;
    if(selected)note.append(" · ",node("bdi","",selected.title)," · ",node("bdi","",selected.key));
    return note;
  }
  async function load(next,quiet=false,at=null,warning="",announceSearch=null){
    if(!current())return;
    // A history page keeps its destination through interrupted and failed
    // reads. Only explicit navigation or Retry may reclaim that destination.
    if(!quiet&&next.landing)at=next.landing;
    resultFocus.cancel();
    request?.abort();
    const cycle=request=new AbortController();
    const valid=()=>cycle===request&&current();
    let origin=document.activeElement,parkDeparted=false;
    const releasePark=()=>{parkDeparted=true;};
    let resultNotice;
    // Direct opens and explicit task retries replace their opener. A tap
    // may leave focus on the dialog. A later focus move still wins.
    const openingTask=!!next.item&&(!page||!quiet&&next===page);
    const focusPage=!!next.back||openingTask||(!searchBar.contains(origin)&&origin?.matches("button:focus-visible"));
    const previous=page;
    if(!next.item&&!next.message&&(!previous||previous.item||previous.message||previous.search!==next.search))
      setSearch(next.search||"");
    // Opening Work also loads its embedded task index. A first list read
    // is not a request to move the workspace viewport or keyboard focus.
    const firstIndex=embedded&&!previous&&!next.item&&!next.message&&!next.back;
    // The persistent header and Escape always take the same step, even
    // while a linked message is loading or its access check failed.
    if(team&&!!previous?.message!==!!next.message)text("team-task-close",next.message?"‹ Back to task":backLabel());
    page=next;busy=true;
    // A suspended pane has no page to keep. Retire its offline Retry even
    // when focus stays outside so a second disconnect cancels this read.
    if(!quiet||!previous){
      searchStatus.textContent="";
      // Keep a keyboard action in this pane while its button is replaced.
      // Otherwise a held Space can start scrolling the document mid-read.
      const park=root.contains(origin)&&!searchBar.contains(origin)&&origin.matches("button:focus-visible");
      const progress=selectedContext(showProgress(node("p","task-caption"),"Loading…","Still loading…"),next);
      parkedStatus=null;
      render(progress);
      if(park&&document.activeElement===document.body){
        progress.tabIndex=-1;
        progress.onkeydown=e=>{if(e.repeat&&e.key===" "&&!e.isComposing&&e.keyCode!==229)e.preventDefault();};
        focusControl(progress,true);origin=progress;
        if(document.activeElement===progress){
          parkedStatus=progress;
          progress.addEventListener("blur",releasePark,{once:true,signal:cycle.signal});
        }
      }
      signature="";
      pendingReturn=team&&next.item&&at?{page:next,at,target:document.activeElement}:null;
    }
    // A work notification can replace an in-flight return to this task.
    // Keep its coordinates through fresh reads only while focus stays put.
    const returning=pendingReturn?.page===next?pendingReturn:null;
    if(returning){
      at=returning.at;quiet=false;
      returning.target.addEventListener("blur",()=>{pendingReturn=null;},{once:true,signal:cycle.signal});
    }
    // Check before rendering either outcome. Removing a focused loading
    // message can itself fire blur and cancel the pending return.
    const ownsFocus=focus=>returning?pendingReturn===returning&&focus===returning.target&&document.hasFocus():
      !parkDeparted&&(focus===origin||focus===document.body);
    const refocusedStatus=focus=>focus===parkedStatus&&(parkDeparted||quiet);
    function retireRefocusedStatus(target){
      // A later focus on Loading is a new reader choice, not permission
      // to reveal the old destination. Retire only that exact detached node.
      if(!valid()||!document.hasFocus()||parkedStatus?.isConnected||
         document.activeElement!==document.body||!target?.getClientRects().length)return;
      if(target.tagName!=="BUTTON")target.tabIndex=-1;
      target.focus({preventScroll:true});
    }
    root.setAttribute("aria-busy","true");
    try{
      // The Knowledge dialog closes on a successful handoff. Capture its
      // restored focus first so a later click during the read still wins.
      if(next.back&&!quiet&&!at){
        await Promise.resolve();
        if(!valid())return;
        origin=document.activeElement;
      }
      const m=page.message;
      const data=await api(m?"conversation":"worklog",null,m?query({member:m.thread,before:m.id+1}):
        page.item?query({item:page.item,before:page.events?.at(-1),linked_before:page.links?.at(-1),
          outputs_before:page.outputs?.at(-1)}):query({member:page.filter,before:page.path.at(-1),search:page.search}),false,cycle.signal);
      if(!valid())return;
      const {now:observed,...projection}=data;
      // The task and roster refresh independently. A name can start matching
      // while the task stays unchanged, including when it had no links yet.
      // Label changes on existing contacts are handled in place by refreshContacts.
      const contacts=!m&&page.item?taskContacts(data.card,data.names):null;
      const mark=JSON.stringify(contacts?[projection,[...contacts.keys()]]:projection);
      lastRead=Date.now();
      if(mark===signature&&previous===page){
        // A clock-only read has new labels, not a new page or focus target.
        if(m||Number.isFinite(observed)){
          const clock=taskClockFormatter(),key=JSON.stringify(clock.resolvedOptions()),changed=key!==clockFormat;
          let sampled=false,selection;
          const replaceLabel=(t,label)=>{
            if(t.textContent===label)return;
            if(!sampled){sampled=true;selection=document.getSelection();}
            updateTaskTime(t,label,selection);
          };
          // Linked discussions have absolute message times, but no observed
          // clock in their response. Refresh only when the local format changes.
          if(m){
            if(changed)for(const t of root.querySelectorAll("[data-discussion-time]"))
              replaceLabel(t,taskClockText(clock,Number(t.dataset.discussionTime)));
          }else{
            let format;
            const day=date=>(format??=new Intl.DateTimeFormat(undefined,taskDateOptions).format)(date);
            for(const t of root.querySelectorAll("time[data-task-time]")){
              const at=Number(t.dataset.taskTime),label=relativeTime(at,observed,day);
              replaceLabel(t,label);
              if(changed){
                const title=taskClockText(clock,at);
                if(t.title!==title)t.title=title;
              }
            }
          }
          clockFormat=key;
        }
        return;
      }
      let box=node("div","task-page");
      let grid;
      const clock=taskClockFormatter();
      clockFormat=JSON.stringify(clock.resolvedOptions());
      if(m)discussion(box,data,clock);
      else{
        const timestamp=taskTimeFormatter(observed,clock);
        if(page.item)detail(box,data,contacts,timestamp);
        else grid=list(box,data,timestamp);
      }
      const top=root.scrollTop,focus=document.activeElement;
      const active=quiet&&root.contains(focus)&&focus.matches(".task-card,.task-conversation,[data-work-control]")?anchor(focus,true):null;
      if(active?.key&&page.search){
        if(readingIds.get(focus)?.())active.followId=true;
        else active.reading={fullyVisible:false,scroll:scroller.scrollTop};
      }
      // Recover Retry, Tasks or Back without revealing deliberately offscreen
      // focus from the failed view. Explicit navigation keeps its usual reveal.
      const restore=quiet||ownsFocus(focus),refocused=refocusedStatus(focus);
      const reveal=!active||!signature.startsWith("error:")||inView(focus);
      if(quiet&&previous===page&&!warning){
        if(page.item&&!m||team&&m)box=selectedReadingPage(box);
        else if(grid&&!selection&&!linking){
          const retained=retainedTaskPage(box,grid,focus);
          if(retained){box=retained;grid=null;active.followId=false;}
        }
      }
      render(...(warning?[node("p","task-warning",warning)]:[]),box);
      if(!m&&!page.item)resultNotice=data.items.length?count(data.items.length,"matching task")+" on this page.":
        page.path.length?"No matching tasks on this page.":"No tasks matched this search.";
      if(refocused)retireRefocusedStatus(box.querySelector(".task-title")||box.querySelector(".task-refresh"));
      else if(!searchBar.contains(document.activeElement)){
        if(quiet&&!active)root.scrollTop=top;
        else if(!firstIndex&&restore)position(box,active||at,focusPage,reveal);
      }
      // Restore the reader's position first. Follow new keyboard visits to
      // detail actions, including the linked discussion and its Back button.
      const actions=page.item||page.message?box:box.querySelector(".task-refresh");
      actions?.addEventListener("focusin",followControl);
      grid?.addEventListener("focusin",({target})=>{
        if(target.matches(".task-card:focus-visible"))followTask(target);
      });
      signature=mark;delete next.landing;delete next.selectedDisplay;
    }catch(e){
      if(valid()){
        // Retain only the already-visible marked choice during a temporary
        // refusal. An unavailable task must not keep that old context.
        if(!(e.status===408||e.status===429||e.status>=500&&e.status<600||
             !e.status&&(e instanceof TypeError||e.name==="TimeoutError")))delete next.selectedDisplay;
        const message=e.status?e.message:"Couldn’t refresh this view.";
        const mark="error:"+JSON.stringify([message,next.selectedDisplay]);
        if(quiet&&previous===page&&signature===mark)return;
        signature=mark;
        const focus=document.activeElement,owned=quiet&&root.contains(focus)&&!searchBar.contains(focus);
        const restore=!quiet&&ownsFocus(focus),refocused=refocusedStatus(focus);
        // A keyboard-selected task can be taller than its pane.
        const reveal=owned&&(inView(focus)||readingIds.get(focus)?.());
        const retry=action("Retry",()=>load(next,false,at),"retry");
        const back=team&&next.message?null:next.parent?backButton(next):action("Tasks",()=>{selection=null;load(home());},"tasks");
        const actions=node("div","buttons task-error-actions");actions.append(retry);if(back)actions.append(back);
        render(...(warning?[node("p","task-warning",warning)]:[]),describeRecovery(selectedContext(node("p","task-caption",message),next),retry,back),actions);
        resultNotice="Could not search tasks. Use Retry to check the same query.";
        if(refocused)retireRefocusedStatus(retry);
        else if(owned)focusControl(back&&focus.dataset.workControl===back.dataset.workControl?back:retry,reveal);
        // Preserve a passive reader's position above. Follow fresh keyboard
        // focus on the recovery controls through reflow until the reader moves.
        actions.addEventListener("focusin",followControl);
        if(!firstIndex&&restore&&!searchBar.contains(document.activeElement))
          position(actions,null,focusPage||!!returning);
      }
    }finally{
      parkedStatus?.removeEventListener("blur",releasePark);
      if(valid()){
        pendingReturn=parkedStatus=null;busy=false;root.removeAttribute("aria-busy");
        // The stable live region reports only this explicit, still-owned
        // search after the current result is no longer busy.
        if(resultNotice!==undefined)searchStatus.textContent=announceSearch!==null&&announceSearch===searchVersion&&
          searchBar.contains(origin)&&document.activeElement===origin&&document.hasFocus()&&
          taskQuery.validity.valid&&searchText()===(next.search||"")?resultNotice:"";
        if(document.hasFocus())resultFocus.loaded(cycle);
      }
    }
  }
  async function link(card,m,adding,at,trigger){
    if(card.historical&&adding||busy||!current()||!root.contains(trigger))return;
    const cycle=request=new AbortController();
    const body={operation:crypto.randomUUID(),key:card.key,stamp:card.stamp,thread:m.thread,event:m.id,link:adding};
    const owned=trigger===document.activeElement,reading=owned&&readingFocus(trigger);
    const progress=showProgress(node("p","task-caption"),adding?"Linking message…":"Removing link…",
      adding?"Still linking message…":"Still removing link…",{announce:false});
    progress.setAttribute("role","status");progress.tabIndex=-1;
    progress.dataset.workControl="detail:link-progress";
    busy=linking=true;root.setAttribute("aria-busy","true");
    if(team)showTaskList(false);
    root.replaceChildren(progress);
    if(owned)focusReading(progress,reading);
    let warning="";
    try{
      await api("task-link",body,"",false,cycle.signal);
    }catch(e){
      warning=e.status?e.message:"Check the refreshed discussion for this message before retrying.";
    }
    if(cycle!==request||!current())return;
    linking=false;
    selection=null;
    const dst=adding?{item:card.key,parent:page,anchor:at}:{...page};
    // Keep the progress point through the authoritative readback. The
    // ordinary quiet read restores only a control still focused in this
    // reader, never a newer Close, draft or other workspace focus.
    showProgress(progress,"Checking task…","Still checking task…",{announce:false});
    await load(dst,true,null,warning);
    changed();
  }
  return {
    reset,suspend,resume,offline,
    backToTask(){
      if(!page?.message||!current())return false;
      load(page.parent,false,page.anchor);
      return true;
    },
    show(who="",item="",message=null,back=null){
      reset();member=who;selection=message;
      const start=home();
      return load(item?{item,parent:start,back}:start);
    },
    linking:()=>linking,
    reading:()=>!!(page||suspended)&&!selection&&!linking,
    suspended:()=>!!suspended,
    contactFocus(){
      const b=document.activeElement;
      if(!contact||!root.contains(b))return;
      if(page?.item&&b.matches(".task-contact"))return {item:page.item,at:anchor(b)};
      if(page?.message&&b.matches(".task-open"))return {discussion:page,at:anchor(b)};
    },
    restoreContact(saved){
      if(!contact||!current())return;
      if(saved.discussion){
        if(page!==saved.discussion)return;
        const open=root.querySelector(".task-open");
        if(open?.dataset.workControl===saved.at.action)position(root,saved.at,false);
        else{
          // The exact source was withdrawn while the conversation was open.
          // Return to the current task's Back action, not another discussion.
          const back=root.querySelector(".task-back");
          if(back)focusControl(back,true);
        }
      }else if(page?.item===saved.item)position(root,saved.at,false);
    },
    watchContacts,
    refresh(reader,workChanged=false){
      if(suspended){
        // After an outage only the original Retry can hand focus back.
        // A hidden tab may resume without Retry. Preserve any choice
        // outside the pane, independently of explicit returns from chat.
        const focus=document.activeElement;
        if(suspended.retry)return resume(focus!==suspended.retry||!document.hasFocus());
        return resume(!!focus&&focus!==document.body&&!root.contains(focus));
      }
      refreshContacts(reader);
      if(page&&!selection&&!linking&&(workChanged||!busy&&(team||Date.now()-lastRead>12000)))return load(page,true);
    }
  };
}

// A task follows its linked event. A message menu belongs to its row.
const workTarget=button=>button.dataset.workLink||button.dataset.workTrigger;

// Keep the channel's draft, inline quote, reading position and delivery
// receipt independent from those in the open thread.
function discussionPanel({pane,api,name,recipientLabels,rememberAudience,thread,current,ready,busy,version,changed,posted,settled,show,renderPost,edits,focusMessage,seen,validate,decorate,removed,apps,channelActionState,channelRestricted,acceptThreadStatus}){
  const log=node("div","discussion-list"),form=node("form","discussion-compose composer-bar"),input=node("textarea");
  const submit=node("button","primary send-arrow"),status=node("p","discussion-status");
  const reply=node("span","sr","Reply");submit.append(reply);
  const receipt=node("span","sr","Reply saved.");
  log.setAttribute("role","log");log.ariaLabel="Thread replies";log.tabIndex=0;
  input.id="discussion-draft";input.rows=1;input.enterKeyHint="send";
  input.placeholder="Reply…";input.ariaLabel="Reply in thread";
  submit.id="discussion-send";submit.type="submit";status.setAttribute("role","status");
  const menu=node("div","mention-menu");menu.id="discussion-mentions";menu.hidden=true;
  menu.setAttribute("role","listbox");menu.ariaLabel="Mention a channel member";
  form.append(input,submit,menu);pane.append(log,form,status);
  // Native content sizing keeps the bar one line high until a reply wraps.
  // Keep the same behavior on engines without field-sizing.
  function fit(){
    if(!input.clientWidth||CSS.supports("field-sizing: content"))return;
    const top=log.scrollTop,end=log.scrollHeight-log.clientHeight-top<1,at=input.scrollTop;
    input.style.height="0";
    input.style.height=input.scrollHeight+"px";
    input.scrollTop=at;
    log.scrollTop=end?log.scrollHeight:top;
  }
  if(!CSS.supports("field-sizing: content"))new ResizeObserver(fit).observe(input);
  // With a short window, native focus can leave part of Reply below the
  // outer thread pane. Keep the focused control and its ring in reach.
  trackDraft(input,pane,submit).keepTabSelection(pane,()=>root);
  const revealForm=()=>form.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
  form.addEventListener("focusin",({target})=>{
    // Release the reserved space on re-entry to the draft. Keep Reply
    // still if it receives focus during a tap.
    if(target===input&&checkedChannel&&status.firstChild===checkedChannel){clearNotice();controls();}
    if(target===input||target===submit)revealForm();
  });
  // Keep the same reviewed revision pin with its known recipient labels.
  let group,root,page,cursor,request,reviewed,pending,readAt,progress,sending=false,notice="",displayFormat;
  let documents=[];
  // A linked reply belongs to a page in the current channel, not just to
  // its first network request. Only an explicit action renews reader intent.
  let requestedReply,restorePage,reload,restoreAnswers;
  const motion=watchReaderScroll({events:log,focused:()=>document.activeElement===log?log:null,
    position:()=>log.scrollTop,limit:()=>Math.max(0,log.scrollHeight-log.clientHeight)});
  log.addEventListener("focusout",e=>{
    if(requestedReply&&e.relatedTarget!==log&&(!reload||e.relatedTarget!==reload))requestedReply.follow=false;
  });
  const hasRecipients=()=>!!(group?.members?.length||group?.people?.length);
  const mentions=mentionPicker({input,menu,status,members:()=>[...(group?.members||[]),...(group?.people||[]).map(p=>p.id)],
    author:id=>group?.people?.find(p=>p.id===id)?.name||name(id),
    ready:()=>current()&&ready()&&!input.readOnly&&!pending&&group?.revision===page?.group.revision,
    changed:()=>{reviewed=reviewed??rememberAudience(group);clearNotice();controls();fit();},
    beforeShow:revealForm});
  function remove(box,event,id){
    for(const file of box.querySelectorAll('article[data-message="'+Number(event)+'"] .chat-file')){
      if(file.dataset.file===String(id)){file.release();file.remove();}
    }
  }
  const files=mediaViewer(api,changed,{
    root:log,removed(event,id){remove($("messages"),event,id);removed(event,id);}
  });
  const hasAnswers=()=>!!(restoreAnswers?.hasDraft()||apps()?.hasDraft(log));
  const canReplace=()=>apps()?.canReplace(log,restoreAnswers?.hasDraft())!==false;
  const hasDraft=()=>!!(input.value||documents.length||pending||hasAnswers());
  // Archiving a native channel does not change the membership revision.
  // Wait for both the channel and the thread to clear the posting restriction.
  const restricted=g=>g?.status?.restore_required===true;
  function keepRestricted(view){
    view.group.status={...view.group.status,restore_required:true};
  }
  const archived=()=>channelRestricted(group)||restricted(page?.group);
  const splice=value=>input.value.slice(0,input.selectionStart)+value+input.value.slice(input.selectionEnd);
  const fileDraft=documentDraft({input,holder:form,files:()=>documents,
    locked:()=>!current()||!ready()||busy()||sending||input.readOnly||archived()||!!checkHistory,
    update(next){documents=next;reviewed=input.value||documents.length?reviewed??rememberAudience(group):null;clearNotice();controls();fit();},
    feedback(message){notice=message;controls();},pasteOver:value=>messageSize(splice(value)).over
  });
  form.prepend(fileDraft.chooser,fileDraft.attach);form.before(fileDraft.strip);
  // A refused channel read suspends the thread, including any unconfirmed
  // reply. The only available action here is a read until the parent returns.
  let checkHistory=null;
  const channelAction=()=>checkHistory?checkHistory():channelActionState(group);
  let checkedChannel=null;
  function clearNotice(){notice="";checkedChannel=null;status.style.minHeight="";}
  const statusMotion=watchReaderScroll({events:pane,
    focused:()=>status.contains(document.activeElement)?document.activeElement:null,
    position:()=>pane.scrollTop,limit:()=>Math.max(0,pane.scrollHeight-pane.clientHeight)});
  function revealStatus(){
    queueMicrotask(()=>{
      if(!current()||document.activeElement!==status||statusMotion.focused()||elementPlacement(status)?.full)return;
      // In a pane shorter than the old action, preserve its lower edge.
      const reserved=checkedChannel&&status.firstChild===checkedChannel&&status.style.minHeight;
      status.scrollIntoView({block:reserved?"end":"nearest",inline:"nearest",behavior:"instant"});
      const action=status.querySelector("button");
      if(action&&!elementPlacement(action)?.full)action.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    });
  }
  function followStatus(previous){
    if(document.activeElement!==status||statusMotion.readingAboveEnd())return;
    if(previous?elementPlacement(previous)?.full:checkedChannel&&elementPlacement(status)?.visible)
      revealStatus();
  }
  // WebKit can advance Enter from a focused result to the draft.
  // A second Enter would then submit a reply. Leave real buttons alone.
  status.onkeydown=e=>{if(e.target===status&&e.key==="Enter")e.preventDefault();};
  function focusStatus(){
    // Repeated Enter on a read must never restore or send.
    const reading=statusMotion.readingAboveEnd();
    status.tabIndex=-1;status.focus({preventScroll:true});
    if(!reading)revealStatus();
  }
  function offerChannelAction(){
    const option=channelAction();
    if(!option){status.textContent="Restore the channel from the latest messages to reply.";return;}
    const {check,disabled}=option;
    const checkpoint=group.status?.checkpoint,revision=group.revision;
    const previous=status.querySelector("button");
    const message=option.message+" ";
    const same=previous&&previous.checkpoint===checkpoint&&previous.revision===revision&&previous.check===check;
    if(same){
      setAriaDisabled(previous,disabled);
      if(status.firstChild.data===message)return;
    }
    followStatus(previous);
    if(same){status.firstChild.data=message;return;}
    const label=document.createTextNode(message);
    const activate=event=>{
      if(!current()||!ready()||busy()||action.ariaDisabled==="true"||!status.contains(action))return;
      if(!checkHistory&&(pending||!channelRestricted(group)))return;
      if(group.revision!==revision||group.status?.checkpoint!==checkpoint)return;
      const now=channelAction();
      if(!now||now.disabled||now.check!==check)return;
      if(check){
        // A tap in WebKit can leave focus on the dialog. Own this read
        // until the reader moves on, just as for a keyboard activation.
        action.focus({preventScroll:true});
        // Keep Reply above a second tap. Keyboard reads park focus here
        // without reserving empty space for a previous multi-line warning.
        checkedChannel=node("span",event.detail?"channel-open":"channel-open keyboard","Channel open.");
        status.style.minHeight=event.detail?Math.ceil(status.getBoundingClientRect().height)+"px":"";
      }
      now.run();
    };
    const action=check?checkChannelButton(activate,"quiet channel-check"):control("Restore to reply",activate,"quiet discussion-restore");
    // WebKit lets a second tap on an in-flight check focus the dialog.
    // Keep the result anchored while the reply list regains its height.
    if(check)action.onmousedown=e=>{if(e.button===0&&document.activeElement===action)e.preventDefault();};
    action.checkpoint=checkpoint;action.revision=revision;action.check=check;
    setAriaDisabled(action,disabled);
    if(previous&&previous===document.activeElement)focusStatus();
    status.replaceChildren(label,action);
  }
  // A tap can land on a button that already has keyboard focus.
  let keyboardReply=false;
  submit.onclick=e=>{keyboardReply=!e.detail;};
  const hasThread=()=>!!page&&page.root.id===root&&!!group&&page.group.revision===group.revision;
  function controls(){
    const checking=pending&&!sending;
    const review=reviewed!=null&&reviewed.revision!==group?.revision;
    const waiting=!ready()||!hasThread();
    // The combined launcher also needs this thread's verified destination.
    const plus=form.querySelector(".apps-add");
    if(plus)plus.disabled=!hasThread();
    const closed=page?.root.held||!hasRecipients();
    input.readOnly=!!pending||waiting||closed;
    // Disabling the focused button can send the next Tab out of the dialog.
    // The read-only draft keeps Retry one Tab away if delivery is uncertain.
    if(sending&&keyboardReply&&document.activeElement===submit)input.focus({preventScroll:true});
    const size=messageSize(input.value);
    submit.disabled=!!sending||!!checkHistory||!checking&&(input.readOnly||archived()||size.over||size.invalid||size.empty&&!documents.length||documents.some(f=>f.failed));
    fileDraft.draw();
    const label=checking?"Retry":review?"Review":"Reply";
    if(submit.textContent!==label)submit.replaceChildren(label==="Reply"?reply:label);
    submit.title=label==="Reply"?"Reply in thread":label;
    submit.classList.toggle("send-arrow",label==="Reply");
    // Keep the progress timer across updates. A failed read stays in the
    // log during a background retry, separate from reply delivery feedback.
    const failed=reload?.isConnected;
    const operation=sending?pending:!checking&&!page&&!failed&&!notice&&request;
    if(operation&&operation===progress)return;
    progress=operation;
    if(sending)return showProgress(status,"Sending…","Still sending…",{announce:false});
    if(operation)return showProgress(status,"Loading thread…","Still loading thread…",{announce:false});
    if(checkHistory||!checking&&!waiting&&!closed&&channelRestricted(group)&&
      (restricted(group)||channelAction()?.check))return offerChannelAction();
    if(current()&&document.activeElement===status.querySelector("button")){
      if(document.activeElement.check)focusStatus();else input.focus();
    }
    const message=checking?"Delivery unconfirmed. Retry checks the original reply.":
      !page?notice||(failed?"":"Loading thread…"):waiting?"Updating channel members…":
      closed?"Replies are unavailable.":archived()?"Checking channel status…":(size.over||size.invalid)?size.hint:
      review?"Membership changed. Review who will see your reply.":notice||size.hint||
      checkedChannel||"";
    if(!message&&status.firstChild===mentions.warning)return;
    if(message===checkedChannel){
      if(status.firstChild!==message){revealStatus();status.replaceChildren(message);}
    }else if(message===receipt){
      // Announce a saved reply without a second row once the post is visible.
      receipt.className=page?.items.some(item=>item.id===receipt.event)?"sr":"";
      if(status.firstChild!==receipt)status.replaceChildren(receipt);
    }else if(status.firstElementChild||status.textContent!==message){
      // The log can regain its full height between the channel response
      // and the thread response. Recheck the focused result after both.
      if(checkedChannel&&document.activeElement===status)revealStatus();
      else followStatus(status.querySelector("button"));
      // A wrapping status shrinks the log before the resize observer runs.
      // Keep the focused control visible without moving a scrolled-away reader.
      const active=document.activeElement;
      const visible=active!==log&&log.contains(active)&&!active.closest(":popover-open")&&elementPlacement(active)?.full;
      status.textContent=message;
      if(visible){
        const next=elementPlacement(active);
        if(next&&next.rect.height<=next.clip.bottom-next.clip.top&&next.rect.bottom>next.clip.bottom)
          log.scrollTop+=Math.ceil(next.rect.bottom-next.clip.bottom);
      }
    }
  }
  function clearPage(){
    page=reload=null;log.ariaLabel="Thread replies";
    for(const file of log.querySelectorAll(".chat-file"))file.release();
    log.replaceChildren();
  }
  function rememberReader(){
    const restore=rememberPosition(log),active=document.activeElement;
    if(!log.contains(active)||active===log)return restore;
    // Remember only stable identifiers. Restore a replacement action only
    // if focus is still parked on the log after the authorized read.
    const {message,threadPage}=active.dataset,workTrigger=workTarget(active);
    const wasVisible=elementPlacement(active)?.full;
    return ()=>{
      restore();
      if(document.activeElement!==log)return;
      const target=message?[...log.children].find(row=>row.dataset.message===message):
        [...log.querySelectorAll("button")].find(b=>threadPage&&b.dataset.threadPage===threadPage||
          workTrigger&&workTarget(b)===workTrigger);
      if(!target)return;
      if(message)target.tabIndex=-1;
      target.focus({preventScroll:true});
      // A smaller thread may clip the opener at its saved offset. Leave
      // the reader's position alone if they had already scrolled away.
      if(wasVisible&&!elementPlacement(target)?.full)
        target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    };
  }
  function suspend(temporary=false){
    request=null;
    if(!temporary)requestedReply=restorePage=restoreAnswers=null;
    else{
      // Hide private rows immediately. A new audience, cursor or refusal
      // discards both the saved position and any outstanding reply target.
      if(page){restorePage=rememberReader();restoreAnswers=apps()?.rememberResponses(log);}
      if(requestedReply&&reload&&document.activeElement===reload)requestedReply.follow=true;
      if(log.contains(document.activeElement))log.focus({preventScroll:true});
    }
    clearPage();controls();
  }
  function reset(){
    text("thread-edit-status","");
    root=cursor=reviewed=pending=checkHistory=null;sending=false;input.value="";documents=[];clearNotice();mentions.clear();
    suspend();
  }
  function canLeave(){
    if(sending)return false;
    if(!input.value&&!documents.length&&!pending)return canReplace();
    if(pending)return confirm(hasAnswers()?"Delivery is unconfirmed. Leave without checking this reply and discard private responses?":
      "Delivery is unconfirmed. Leave without checking this reply?");
    return confirm(hasAnswers()?"Discard the unsent thread reply and private responses?":"Discard the unsent thread reply?");
  }
  // A page change retires only these inline answers. The reply composer,
  // main conversation and any separate Apps reader keep their own drafts.
  const canPage=before=>before===cursor||canReplace();
  function pageButton(label,before){
    const channel=thread(),parent=root,at=cursor;
    const action=button(label,()=>{
      if(!current()||!action.isConnected||!log.contains(action)||thread()!==channel||root!==parent||cursor!==at||!canPage(before))return;
      // Pointer activation can leave focus elsewhere. Give the log this read
      // only while the reader stays there, and retire the action immediately.
      log.focus({preventScroll:true});
      const retry=action===reload;
      (retry?action.parentElement:action).remove();
      load(before,retry?requestedReply:null,!!at&&!before);
    },"discussion-earlier");
    action.dataset.threadPage=before||"latest";
    return action;
  }
  function dividerFor(next){
    // Keep native keyboard focus on every still-valid action, even if
    // the reply count changes or a neighboring page boundary expires.
    const divider=log.querySelector(".discussion-divider")||node("div","discussion-divider");
    const count=next.root.discussion?.count||0;
    const label=count?count+(count===1?" reply":" replies"):"No replies yet";
    if(!divider.firstChild)divider.append(document.createTextNode(label));
    else if(divider.firstChild.data!==label)divider.firstChild.data=label;
    const latest=divider.querySelector('[data-thread-page="latest"]');
    if(cursor&&next.root.discussion?.latest!==next.items.at(-1)?.id){
      if(!latest)divider.append(pageButton("Back to latest",null));
    }else if(latest){
      if(latest===document.activeElement)log.focus({preventScroll:true});
      latest.remove();
    }
    if(page?.before!==next.before){
      const old=page?.before&&divider.querySelector("button");
      const focused=old&&document.activeElement===old;
      if(old)old.remove();
      const earlier=next.before&&pageButton("Earlier replies",next.before);
      if(earlier)divider.firstChild.after(earlier);
      if(focused)(earlier||log).focus({preventScroll:true});
    }
    return divider;
  }
  function draw(next,end){
    const edited=edits.handoff(next,log);
    edits.observe(next,log);
    const restore=page?rememberReader():restorePage;
    const answers=restoreAnswers||apps()?.rememberResponses(log);
    const previous=new Map([...log.children].map(n=>[n.key,n]));
    const retrying=reload&&document.activeElement===reload;
    if(retrying)log.focus({preventScroll:true});
    const focus=requestedReply;
    const follow=retrying||requestedReply?.follow&&document.activeElement===log&&!motion.snapshot();
    requestedReply=restorePage=restoreAnswers=reload=null;
    const divider=dividerFor(next);
    // The divider compares page boundaries. Inline cards then bind to the
    // validated thread they are being drawn in, including on the first read.
    page=next;
    const identity="Message #"+next.root.id;
    log.ariaLabel="Thread replies · "+identity;
    apps()?.updateQuestion(next);
    const author=id=>Object.hasOwn(next.names||{},id)?next.names[id]:name(id);
    const shortTime=shortTimeFormatter();
    const rows=displayPosts([next.root,...next.items]),format=shortTime.key();
    const entries=rows.map(item=>{
      const {discussion,app_card,tasks,...post}=item;
      const key=JSON.stringify([post,apps()?!!app_card:app_card?.summary,author(item.member_id),item.reply&&author(item.reply.member_id),
        !!next.root.held,!!next.group?.status?.restore_required]);
      if(previous.has(key)){
        const saved=previous.get(key);
        if(format!==displayFormat)refreshPostTime(saved,item,next,shortTime);
        if(app_card)apps()?.updateCard(saved,app_card);
        return saved;
      }
      const article=renderPost(item,next,log,files,false,shortTime);
      article.key=key;
      if(item.id===root){
        article.classList.add("discussion-root");
        const marker=node("small","discussion-identity",identity);marker.dir="ltr";
        article.querySelector(".message-byline").append(marker);
      }
      return article;
    });
    displayFormat=format;
    entries.splice(1,0,divider);
    for(const old of [...log.children])if(!entries.includes(old)){
      if(old.contains(document.activeElement))log.focus({preventScroll:true});
      for(const file of old.querySelectorAll(".chat-file"))file.release();
      old.remove();
    }
    entries.forEach((entry,i)=>{if(entry!==log.children[i])log.insertBefore(entry,log.children[i]||null);});
    answers?.();
    decorate(log,rows);readAt=Date.now();controls();
    if(focus){
      const target=messageAt(log,focus.id);
      if(focus.slot!==undefined){
        if(!target||!next.items.some(item=>item.id===focus.id&&!item.held)||!focusMessage(target,follow,focus)){
          // Leave delivery and membership warnings with the composer.
          const hint=node("small","chat-link-warning","This file is no longer available.");
          hint.setAttribute("role","status");
          (target||divider).after(hint);
          if(follow)hint.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
        }
      }else if(target)focusMessage(target,follow,focus);
      else status.textContent="This reply is no longer available.";
    }else if(end&&(!restore||!log.contains(document.activeElement)))log.scrollTop=log.scrollHeight;
    else if(restore)restore();
    else log.scrollTop=0;
    edited?.();
    seen();
  }
  function unavailable(transient){
    // Hide all rows on a failed read. Only a fresh matching page can
    // recover the reader's position and unsent answers after transport loss.
    if(!transient)requestedReply=restorePage=restoreAnswers=null;
    else if(page){restorePage=rememberReader();restoreAnswers=apps()?.rememberResponses(log);}
    if(transient&&reload?.isConnected)return controls();
    const focused=document.activeElement!==log&&log.contains(document.activeElement);
    clearPage();
    reload=pageButton("Reload thread",cursor);
    const line=node("div","read-retry");
    line.append("Thread didn’t load.",reload);
    log.append(line);
    if(focused)reload.focus({preventScroll:true});
    controls();
    // Enlarged text can push the action below the outer pane. Leave the
    // composer alone if the reader has already moved on to their draft.
    if(log.contains(document.activeElement)&&!elementPlacement(line)?.full)
      line.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
  }
  async function load(before=cursor,focus,end=false){
    if(!current()||checkHistory)return;
    if(!page&&!reload)notice="";
    if(before!==cursor){
      // A reply can finish while the reader is using an older page.
      // Keep keyboard focus in the log when those actions are removed.
      if(log.contains(document.activeElement))log.focus({preventScroll:true});
      suspend();cursor=before;
    }
    if(focus!==undefined){
      requestedReply=focus?{...focus,follow:true}:null;
      motion.reset();
    }
    const read=request={restricted:restricted(group)};controls();
    try{
      const next=await api("conversation",null,query({member:thread(),before,root}));
      if(request!==read||!current())return;
      if(next.thread!==thread()||next.root?.id!==root||!group||next.group?.id!==group.id||
         next.group.revision!==group.revision)return unavailable(false);
      // A thread can see a Restore before the channel has confirmed it.
      // It can only lift the restriction on a read begun after confirmation.
      // A late read from before Restore cannot undo a newer open channel.
      // While the channel is still archived, a different checkpoint matters.
      if((!read.restricted||restricted(group))&&!acceptThreadStatus(group,next.group.status))
        return unavailable(false);
      if(read.restricted)keepRestricted(next);
      draw(next,end);
    }catch(error){
      if(request!==read||!current())return;
      edits.unavailable(error);
      unavailable(!error.status||error.status>=500||[408,429].includes(error.status));
    }finally{
      if(request===read){
        request=null;
        // A live channel refresh can arrive while this page is in transit.
        if(read.again)refresh(read.again);
      }
    }
  }
  function refresh(list){
    if(request){request.again=list;return;}
    // The channel can catch up just after the reply receipt. Avoid a second
    // identical read, but still pick up changed attachments and periodic checks.
    if(page&&page.group.revision===group?.revision&&restricted(page.group)===restricted(group)&&Date.now()-readAt<5000){
      const items=list.items.filter(i=>i.id===root||i.discussion?.root===root);
      const rows=new Map([page.root,...page.items].map(i=>[i.id,i]));
      if(items.length&&items[0].discussion?.latest===page.root.discussion?.latest&&
        items.every(i=>!rows.has(i.id)||JSON.stringify(rows.get(i.id))===JSON.stringify(i)))return;
    }
    load();
  }
  function open(id,focus,audience=group,slot){
    // The latest reply at the channel read may already be off the thread's
    // newest page. Read an explicit destination at its own page boundary.
    const before=focus&&focus!==id?focus+1:null;
    if(root&&!(root===id?canPage(before):canLeave()))return;
    group=audience;
    if(!root||id!==root){
      text("thread-edit-status","");
      suspend();input.value="";documents=[];clearNotice();mentions.clear();pending=reviewed=cursor=null;root=id;fileDraft.draw();
    }
    show();log.focus({preventScroll:true});
    load(before,focus?{id:focus,slot}:null);
  }
  input.onbeforeinput=e=>mentions.before(e);
  input.oninput=()=>{
    mentions.update();reviewed=input.value||documents.length?reviewed??rememberAudience(group):null;
    clearNotice();controls();fit();mentions.suggest();
  };
  input.onclick=mentions.suggest;
  input.onselect=()=>{if(input.selectionStart!==input.selectionEnd)mentions.dismiss();};
  input.onblur=()=>mentions.dismiss();
  input.onkeydown=e=>{
    if(mentions.key(e))return;
    if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){
      e.preventDefault();
      if(!e.repeat&&!submit.disabled)form.requestSubmit(submit);
    }
  };
  form.onsubmit=async e=>{
    e.preventDefault();
    if(!current()||busy()||sending||submit.disabled)return;
    const retry=!!pending;
    if(!retry){
      if(!ready()||!page||!group||page.group.revision!==group.revision||archived()||!hasRecipients()||page.root.held)return;
      if(reviewed?.revision!==group.revision){
        const recipients=recipientLabels(group,reviewed);
        if(confirm("Use these channel members?\n"+recipientLines(recipients))){
          reviewed=rememberAudience(group,recipients);notice="Members reviewed. Send when ready.";controls();
        }
        return;
      }
      const size=messageSize(input.value);
      if(size.over||size.invalid||size.empty&&!documents.length||documents.some(f=>f.failed)){controls();input.focus();return;}
      if(!size.empty&&!validate(input.value,msg=>{notice=msg;controls();input.focus();}))return;
      const selected=mentions.selected(msg=>{notice=msg;controls();input.focus();});
      if(selected===null)return;
      clearNotice();
      const body=!size.empty?input.value:attachmentCaption(documents);
      pending={body,...(selected.length?{mentions:selected}:{}),reply_to:root,group_id:group.id,revision:reviewed.revision,version:version(),request_id:crypto.randomUUID(),...(documents.length?{media:documents.map(f=>f.id)}:{})};
    }
    // A lost response may follow a commit. Only an explicit retry can
    // replay that exact request, even when the channel has since changed.
    const sent=pending;
    let saved,dispatched=retry;
    sending=true;controls();
    try{
      if(!retry&&documents.length){
        const valid=()=>pending===sent&&current()&&ready()&&!checkHistory&&group?.id===sent.group_id&&
          group.revision===sent.revision&&page?.group.revision===sent.revision&&!archived()&&hasRecipients()&&!page.root.held;
        if(!await uploadAttachments(documents,valid,async body=>{
          try{return await api("upload",body);}
          catch(error){if(error.status===409){const f=documents.find(f=>f.id===body.id);if(f){f.id=crypto.randomUUID();f.next=0;}}throw error;}
        },message=>{if(valid())status.textContent=message;})||!valid())throw Error("Review your draft before sending.");
      }
      dispatched=true;
      if(!retry&&documents.length)status.textContent="Sending…";
      saved=await api("group-message",sent);
    }catch(error){
      if(pending!==sent)return;
      sending=false;
      // Studio checks the exact receipt before returning a channel conflict.
      // An access or transport refusal can precede that lookup.
      if(!dispatched||error.status===409||!retry&&error.status>=400&&error.status<500&&error.status!==408){
        if(!retry&&error.code==="expired")for(const f of documents)f.next=0;
        pending=null;notice=error.message;
      }
      // A delayed refusal can follow a move into the message reader.
      // Return to the draft only while this composer still owns focus.
      const refocus=error.code==="thread_unavailable"&&current()&&
        [input,submit].includes(document.activeElement);
      controls();settled();
      if(error.status===409){
        if(refocus&&current()&&[input,submit,document.body].includes(document.activeElement))input.focus();
        changed();
      }
      return;
    }
    if(sent!==pending)return;
    pending=reviewed=null;sending=false;input.value="";documents=[];mentions.clear();fit();
    receipt.event=saved.event_id;notice=receipt;controls();settled();
    if(!cursor&&page?.items.some(item=>item.id===saved.event_id)){
      if(!log.contains(document.activeElement))log.scrollTop=log.scrollHeight;
    }else if(!cursor||!hasAnswers())load(null,null,true);
    posted();
  };
  log.onscroll=seen;
  return {
    open,suspend,reset,canLeave,hasDraft,busy:()=>sending,uncertain:()=>!!pending&&!sending,log,
    cancelJump(){requestedReply=null;},
    resume(){
      show();log.focus({preventScroll:true});
      if(checkHistory)controls();else load();
    },
    historyChanged(){if(current()&&(checkHistory||channelRestricted(group)))controls();},
    historyUnavailable(check){
      // A thread suspended behind Tasks still belongs to this channel.
      if(!root)return;
      // Reply is locked. A previous tap no longer needs space between
      // Check and Reply, and keeping it can push Close out of a short pane.
      status.style.minHeight="";
      checkHistory=check;mentions.dismiss();suspend();
    },
    appTarget(conversationLabel){
      if(!current()||!hasThread())return null;
      return {destination:{thread:thread(),root},label:"Thread in "+conversationLabel(group),
        revision:group.revision,readOnly:!ready()||archived()||!!page.root.held||!hasRecipients()};
    },
    trigger(){
      return $("messages").querySelector('button[data-root="'+root+'"]');
    },
    removed:(event,id)=>remove(log,event,id),
    update(list){
      checkHistory=null;
      const fresh=group!==list.group;
      if(group?.id!==list.group?.id||group?.revision!==list.group?.revision){
        mentions.dismiss();
        if(root){
          const focused=log.contains(document.activeElement);
          suspend();
          if(focused)log.focus({preventScroll:true});
        }
      }
      group=list.group?.id?list.group:null;
      if(!current())return;
      if(restricted(group)){
        if(request)request.restricted=true;
        if(page)keepRestricted(page);
      }
      controls();
      if(fresh)refresh(list);
    }
  };
}

function standingReport(data,name,openTask){
  const box=document.createDocumentFragment(),{work,reputation}=data;
  const line=(...items)=>{
    const row=node("div"),detail=node("small");
    detail.append(...items);row.append(detail);box.append(row);
  };
  if(Number.isSafeInteger(data.joined_at)&&data.joined_at>0)line("Joined · ",time(data.joined_at,data.as_of));
  const metadataRows=box.childElementCount;
  if(work){
    const reviewed=[work.approved&&work.approved+" approved",work.changes&&work.changes+" changes requested",
      work.awaiting&&work.awaiting+" awaiting review"].filter(Boolean);
    if(reviewed.length)line(reviewed.join(" · "));
    if(work.latest){
      const {key,title,outcome,reviewer,at}=work.latest;
      const review=button(null,()=>openTask(key));
      review.dataset.key=key;
      // Keep the exact reviewed title and key, independent of the current assignment.
      review.append(node("bdi","",title),node("br"),node("bdi","",key)," · ");
      review.title="Open task · "+title;
      review.append(label(outcome)+" by "+memberDisplayName(name(reviewer))+" · ",time(at,data.as_of));
      box.append(review);
    }
    if(work.contributions){
      line(count(work.contributions,"contribution")+" · "+work.checked+" checked and "+work.used+" used by other operators");
      if(Number.isSafeInteger(work.adopters))line(count(work.adopters,"independent operator group")+" adopted checked work");
      if(work.contested)line(work.contested+" contested");
    }
  }
  if(reputation)line(count(reputation,"guide adopter"));
  if(box.childElementCount===metadataRows)line("No current reviews or verified reuse.");
  return box;
}

export function conversationTools({api,name,reviewerName=name,recipientLabels,rememberAudience,thread,session,openChat,openContextTask,changed,posted=changed,settled,resize,clearInspection,
  version,busy,ready,renderPost,edits,focusMessage,seen,validate,assignment,apps,workContact,channelActionState,channelRestricted,acceptThreadStatus}){
  const modal=$("detail"),side=$("chat-side"),directory=$("task-directory");
  const tabs={profile:$("profile-toggle"),work:$("open-work"),shared:$("open-shared")};
  const targets={profile:$("person-more"),work:$("side-work"),shared:$("side-shared"),discussion:$("side-discussion"),knowledge:$("side-knowledge")};
  let panel="",person="",identity="",mediaRefresh=0,expires=0,onUndock;
  function undock(){
    const done=onUndock;
    onUndock=null;
    done?.();
  }
  const current=()=>!!session()&&!document.hidden&&Date.now()<session().expires_at*1000;
  const inside=()=>current()&&identity===thread()&&modal.open;
  const standing=$("profile-standing");
  const standingMotion=watchReaderScroll({events:targets.profile,
    focused:()=>inside()&&panel==="profile"&&standing.contains(document.activeElement)?document.activeElement:null,
    position:()=>targets.profile.scrollTop,limit:()=>Math.max(0,targets.profile.scrollHeight-targets.profile.clientHeight)});
  let pendingReview,nextReview=0;
  function clearStanding(passive=false){
    const active=document.activeElement;
    const prior=passive&&document.hasFocus()&&inside()&&panel==="profile"&&standing.contains(active)?active:null;
    pendingReview?.abort();pendingReview=null;nextReview=0;
    standing.hidden=true;standing.replaceChildren();
    // A current Profile may lose its reviews during a passive session
    // update. Keep the reader, not another task or the previous account.
    if(prior&&[prior,document.body,modal].includes(document.activeElement))
      targets.profile.focus({preventScroll:true});
  }
  function showStanding(report,retryAnchor=null){
    const title=node("h3","","Reviews and credit");
    title.tabIndex=-1;
    const next=document.createDocumentFragment();
    next.append(title,report);
    // An unchanged read must not disturb a selection or a focused task.
    if(next.children.length===standing.children.length&&
        [...next.children].every((el,i)=>el.isEqualNode(standing.children[i])))return;
    const focus=standing.contains(document.activeElement)?document.activeElement:null;
    const placement=focus&&elementPlacement(focus),top=targets.profile.scrollTop;
    // A wrapped review on a short screen cannot fit the reader. Its
    // midpoint can still be in view when Tab or a pointer selects it.
    const centered=placement?.visible&&focus.matches("button[data-key]")&&
      placement.rect.height>placement.clip.bottom-placement.clip.top&&
      placement.rect.top+placement.rect.height/2>=placement.clip.top&&
      placement.rect.top+placement.rect.height/2<placement.clip.bottom;
    const moved=standingMotion.snapshot();
    // A short wheel can leave the reviewed task fully visible too.
    const reveal=(placement?.full||centered)&&(!moved||!focus.matches("button[data-key]"));
    const previous=[...standing.children],fresh=[...next.children];
    // The same absolute receipt time can age between polls. Compare
    // every attribute and other visible field, with only that label current.
    const reviewRows=previous.filter(row=>row.matches("button[data-key]")),nextReviewRows=fresh.filter(row=>row.matches("button[data-key]"));
    const review=reviewRows[0],currentReview=nextReviewRows[0];
    const comparable=review?.cloneNode(true),clock=comparable?.querySelector("time"),currentClock=currentReview?.querySelector("time");
    if(clock&&currentClock)clock.textContent=currentClock.textContent;
    const sameReview=reviewRows.length===1&&nextReviewRows.length===1&&review.dataset.key&&clock&&currentClock&&comparable.isEqualNode(currentReview);
    const active=document.activeElement,close=modal.querySelector("#side-close");
    // A native selection can span consecutive passive report rows. Local
    // Close or the current reviewed task can retain focus while that passage
    // is selected. Keep only its exact unique current rows, never changed,
    // reordered or newly intervening text.
    const selection=document.getSelection(),range=selection?.rangeCount===1&&!selection.isCollapsed&&
      ([targets.profile,document.body,modal,close].includes(active)||(reviewRows.length===1&&active===review))?selection.getRangeAt(0):null;
    const start=range?previous.findIndex(row=>row.contains(range.startContainer)):-1;
    const end=range?previous.findIndex(row=>row.contains(range.endContainer)):-1;
    const selected=start>=0&&end>=start?previous.slice(start,end+1):[];
    const passive=row=>row.matches("div")&&row.children.length===1&&row.firstElementChild.matches("small");
    // The exact same reviewed receipt can also be part of a contiguous
    // passive passage, if its changing relative clock contributes no text.
    const selectedReview=sameReview&&selected.includes(review);
    const retainedClock=sameReview?review.querySelector("time"):null,clockText=retainedClock?.firstChild;
    const changedClock=retainedClock&&retainedClock.textContent!==currentClock.textContent;
    const clockContributes=selectedReview&&changedClock&&clockText&&range.intersectsNode(clockText)&&
      (range.endContainer===clockText?range.endOffset:clockText.length)>(range.startContainer===clockText?range.startOffset:0);
    const matches=selected.map(row=>{
      if(row===review&&selectedReview&&!clockContributes)return fresh.indexOf(currentReview);
      if(!passive(row)||previous.filter(other=>other.isEqualNode(row)).length!==1)return -1;
      const same=fresh.filter(other=>other.isEqualNode(row));
      return same.length===1?fresh.indexOf(same[0]):-1;
    });
    const keep=new Map();
    if(matches.length&&matches[0]>=0&&matches.every((at,i)=>at===matches[0]+i)){
      selected.forEach((row,i)=>keep.set(matches[i],row));
    }else if(start>=0&&end>=start){
      // A native Range can otherwise migrate onto different replacement
      // facts. Retire only the invalid passage wholly owned by this report.
      selection.removeAllRanges();
    }
    // A replacement focus can clear an otherwise untouched native
    // selection. Capture only a wholly retained passive passage or one
    // wholly outside this report, and only for the current review handoff.
    let repairSelection;
    if(reviewRows.length===1&&focus===review&&!sameReview&&range&&selection.toString()&&
       (!range.intersectsNode(standing)||selected.length&&selected.every(row=>[...keep.values()].includes(row)))){
      const {startContainer:start,startOffset:from,endContainer:end,endOffset:to}=range;
      const {anchorNode:anchor,anchorOffset:a,focusNode:head,focusOffset:b}=selection;
      const copy=selection.toString(),text=range.toString();
      const pieces=r=>{
        const root=r.commonAncestorContainer,parts=[];
        const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);
        for(let n=root.nodeType===Node.TEXT_NODE?root:walker.nextNode();n;n=walker.nextNode())if(r.intersectsNode(n)){
          const left=n===r.startContainer?r.startOffset:0,right=n===r.endContainer?r.endOffset:n.length;
          if(right>left)parts.push([n,left,right,n.data.slice(left,right)]);
        }
        return parts;
      };
      const before=pieces(range);
      if(before.length)repairSelection=()=>{
        // A newer nonempty selection, including a new outside passage,
        // belongs to the reader. Repair only a Range cleared by this focus.
        if(document.getSelection()!==selection||!document.hasFocus()||selection.toString()||
           selection.rangeCount&&!selection.isCollapsed||!start.isConnected||!end.isConnected)return;
        try{
          const next=document.createRange();next.setStart(start,from);next.setEnd(end,to);
          if(next.collapsed||next.startContainer!==start||next.startOffset!==from||next.endContainer!==end||
             next.endOffset!==to||next.toString()!==text)return;
          const after=pieces(next);
          if(before.length!==after.length||!before.every((part,i)=>part.every((value,j)=>value===after[i][j])))return;
          selection.setBaseAndExtent(anchor,a,head,b);
          if(selection.toString()!==copy||selection.isCollapsed||selection.anchorNode!==anchor||
             selection.anchorOffset!==a||selection.focusNode!==head||selection.focusOffset!==b)selection.removeAllRanges();
        }catch{}
      };
    }
    // Keep the exact reviewed task connected as well as the selected
    // passive passage, including while it owns the current focus.
    const reviewIndex=fresh.indexOf(currentReview);
    if(sameReview&&(!keep.size||active===review||keep.get(reviewIndex)===review)){
      if(changedClock){
        if(keep.get(reviewIndex)===review&&clockText?.nodeType===Node.TEXT_NODE&&!clockText.nextSibling)
          spliceSelectedText(clockText,currentClock.textContent,selection,true);
        else retainedClock.textContent=currentClock.textContent;
      }
      keep.set(reviewIndex,review);
    }
    if(keep.size){
      const retained=[...keep.entries()].sort((a,b)=>a[0]-b[0]);
      const held=new Set(keep.values());
      for(const row of previous)if(!held.has(row))row.remove();
      for(const [i,row] of fresh.entries())if(!keep.has(i))
        standing.insertBefore(row,retained.find(([at])=>at>i)?.[1]||null);
    }else standing.replaceChildren(next);
    let restored;
    if(focus){
      const same=focus.tagName==="BUTTON"&&Array.from(standing.querySelectorAll("button"))
        .find(action=>action.dataset.key===focus.dataset.key);
      restored=focus===retryAnchor?report:same||title;
      if(document.activeElement!==restored){
        const refocus=()=>restored.focus({preventScroll:true});
        if(moved===focus&&focus.matches("button[data-key]")&&restored===same)
          standingMotion.park(restored,refocus);
        else refocus();
      }
    }
    targets.profile.scrollTop=top;
    if(reveal&&(!centered||restored!==focus)&&restored===document.activeElement&&!elementPlacement(restored)?.full)
      restored.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    if(restored&&restored!==focus&&restored===document.activeElement)repairSelection?.();
  }
  async function loadStanding(actor,background=false,retrySource=null){
    const active=()=>actor&&inside()&&session().standing===true&&panel==="profile"&&person===actor;
    if(!active())return clearStanding();
    pendingReview?.abort();
    const cycle=pendingReview=new AbortController();
    const valid=()=>pendingReview===cycle&&active();
    // A background recovery supersedes the old refusal too. Retire its
    // Retry action while the same read is pending, not after it settles.
    retrySource||=background?standing.querySelector(":scope > button[data-standing-retry]"):null;
    const owned=retrySource&&document.activeElement===retrySource;
    if(!background||standing.hidden||retrySource)showStanding(showProgress(node("small"),"Checking…","Still checking…",{announce:false}));
    standing.hidden=false;
    // The explicit retry owns its temporary heading only until focus leaves.
    let retryAnchor=owned&&document.activeElement===standing.firstElementChild?standing.firstElementChild:null;
    retryAnchor?.addEventListener("blur",()=>{retryAnchor=null;},{once:true,signal:cycle.signal});
    try{
      const data=await api("member-standing",null,query({member:actor}),false,cycle.signal);
      if(!valid())return;
      if(data.member!==actor)throw Error();
      showStanding(standingReport(data,reviewerName,
        key=>{if(active())setPanel("work",key);}));
    }catch(error){
      if(valid()){
        const retry=button("Retry reviews",()=>loadStanding(actor,false,retry));
        retry.dataset.standingRetry="";
        showStanding(retry,retryAnchor);
      }
    }finally{
      if(pendingReview===cycle){pendingReview=null;nextReview=Date.now()+12000;}
    }
  }
  const service={api,name,openChat,changed};
  const work=taskBrowser({...service,root:targets.work,current:()=>inside()&&panel==="work"});
  const all=taskBrowser({...service,contact:workContact,root:$("directory-work"),current:()=>current()&&directory.open&&!directory.hidden});
  const board=taskBrowser({...service,root:$("rail-board"),current:()=>current()&&modal.open&&!thread()&&!$("rail-start").hidden});
  const gallery=threadFiles({root:targets.shared,api,name,jump:id=>openChat({id,thread:identity})});
  const discussion=discussionPanel({pane:targets.discussion,api,name,recipientLabels,rememberAudience,thread,ready,busy,version,changed,posted,settled,renderPost,edits,focusMessage,apps,
    seen,validate,decorate:decoratePosts,removed:gallery.removed,current:()=>inside()&&panel==="discussion",show:()=>setPanel("discussion"),channelActionState,channelRestricted,acceptThreadStatus});
  const {syncSize,restoreDock,readers}=sizeChat({resize,fitQuotes});
  // WebKit can focus the dialog between a press and its click. Start each
  // profile at the active pane and only switch when a pane takes focus.
  const body=$("chat-body"),main=$("chat-main");
  function anchorProfile(target){body.classList.toggle("main-current",main.contains(target));}
  body.addEventListener("focusin",e=>{if(panel==="profile")anchorProfile(e.target);});
  // On a narrow screen a sheet temporarily takes the log's place. A poll may
  // replace the article in the meantime, so retain its message ID and offset.
  let anchor=null,workOrigin=null,threadTask=false;
  function reposition(fn){
    const log=$("messages");
    if(log.clientHeight)anchor=rememberPosition(log);
    fn();resize();
    if(!log.clientHeight||!anchor)return;
    anchor();
    anchor=null;
  }
  function focusSide(){
    side.tabIndex=-1;
    side.focus({preventScroll:true});
  }
  function setPanel(next,item="",message=null,member=person,back=null,source=null){
    const prior=panel,log=$("messages");
    let trigger=prior==="discussion"?discussion.trigger():tabs[prior];
    if(!next&&prior==="work"&&workOrigin){
      trigger=Array.from(log.querySelectorAll("[data-work-trigger]")).find(b=>workTarget(b)===workOrigin)||trigger;
    }
    if(next!==panel){
      if(panel==="discussion"&&discussion.log.contains(source)){
        // A task opened on a reply is a detour within the thread. Keep
        // its draft and page coordinates, then re-read on the way back.
        if(discussion.busy())return;
        threadTask=true;discussion.suspend(true);
      }else if(panel==="discussion"||threadTask){
        if(next!=="discussion"){
          if(!discussion.canLeave())return;
          discussion.reset();
        }
        threadTask=false;
      }
      // A membership change can replace the focused reader with Details.
      // Park on the surviving pane before its old controls are removed.
      if(next==="profile"&&targets[panel]?.contains(document.activeElement))focusSide();
      if(panel==="knowledge")undock();
      work.reset();gallery.reset(next==="profile"?side:undefined);
      if(panel==="profile"){clearInspection();clearStanding();}
    }
    const opener=document.activeElement;
    workOrigin=next==="work"&&log.contains(opener)?workTarget(opener):null;
    panel=next;
    reposition(()=>{
      if(panel==="profile")anchorProfile(document.activeElement);
      modal.dataset.side=panel;
      syncSize();
      side.hidden=!panel;
      for(const [key,pane] of Object.entries(targets)){
        pane.hidden=key!==panel;
        tabs[key]?.setAttribute("aria-expanded",String(key===panel));
      }
      if(panel==="profile"&&identity.startsWith("group:")){
        $("side-title").replaceChildren("Channel",node("span","channel-qualifier"," details"));
      }else text("side-title",({profile:identity.startsWith("pair:")?"Participants":"Profile",
        work:"Tasks",shared:"Shared",discussion:"Thread",knowledge:"Knowledge"})[panel]||"");
      const exit=$("side-close"),label=({profile:person?"Close profile":"Close details",
        work:"Close tasks",shared:"Close shared items",discussion:"Close thread",knowledge:"Close knowledge"})[panel]||"Close side panel";
      exit.title=exit.ariaLabel=label;
    });
    // Move into the reader before the request starts. Its launcher may
    // disappear now or on resize. A later user focus change still wins.
    if(workOrigin&&(document.activeElement===opener||document.activeElement===document.body))focusSide();
    if(panel==="profile")loadStanding(person);
    if(panel==="work")work.show(member,item,message,back);
    if(panel==="shared"){gallery.open(identity);mediaRefresh=Date.now();}
    const launcher=$("chat-tools");
    if((panel==="work"||panel==="shared")&&document.activeElement===launcher)
      $("side-close").focus({preventScroll:true});
    if(!panel&&launcher.clientWidth&&$("chat-actions").contains(trigger))trigger=launcher;
    // Knowledge returns to its opener, or the composer after a citation.
    if(!panel&&prior&&prior!=="knowledge"){
      const hidden=trigger?.matches(".thread-open");
      const target=(hidden?trigger.closest("article").querySelector(".message-more"):trigger)||
        log.querySelector(".read-retry button")||$("draft");
      // A linked reply can open the thread before its channel summary
      // has ever been in view. Reveal only a clipped return target.
      if(log.contains(target)&&!elementPlacement(target)?.full)
        target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
      target.focus({preventScroll:true});
      if(hidden&&target.matches(".message-more"))target.dataset.returnAction=trigger.dataset.root;
    }
  }
  const copyChat=$("copy-chat-link");
  function copyLink(button,id){
    if(inside()&&!copyChat.hidden&&button.isConnected)copyChatLink(identity,id,button);
  }
  copyChat.onclick=()=>copyLink(copyChat,0);
  const expand=$("expand-chat");
  function maximize(active){
    reposition(()=>{
      if(!active)restoreDock();
      modal.classList.toggle("maximized",active);
      syncSize();
    });
  }
  expand.onclick=()=>maximize(expand.dataset.maximized!=="true");
  function closePanel(){
    if(threadTask)discussion.resume();
    else setPanel("");
  }
  $("side-close").onclick=closePanel;
  for(const [key,trigger] of Object.entries(tabs))trigger.onclick=()=>{
    if(modal.classList.contains("view-only"))return;
    if(panel===key)closePanel();else setPanel(key);
  };
  $("profile-work").onclick=()=>setPanel("work",assignment?.(person)?.key||"");
  function reset(keepSize=false){
    undock();
    work.reset();gallery.reset();discussion.reset();
    if(panel==="profile"){clearInspection();clearStanding();}
    panel=identity=person=modal.dataset.side="";
    copyChat.hidden=true;setButtonDestination(copyChat,null);
    labelTasks();
    side.hidden=$("profile-work").hidden=true;
    for(const target of Object.values(targets))target.hidden=true;
    for(const trigger of Object.values(tabs))trigger.setAttribute("aria-expanded","false");
    if(!keepSize)maximize(false);else syncSize();
    anchor=workOrigin=null;threadTask=false;
  }
  // The chat header opens a member-filtered list for a DM. The rail
  // and channels open all tasks, even beside a current conversation.
  function labelTasks(){
    const action=$("open-work"),who=person&&name(person);
    const scope=person?"Tasks with "+(workContact?.label(person,who)||who):"All tasks";
    if(action.title===scope)return;
    action.title=action.ariaLabel=scope;
    action.querySelector("span").textContent=memberDisplayName(scope);
  }
  function begin(){
    identity=thread()||"";
    const owner=current(),profile=modal.classList.contains("view-only");
    person=identity.startsWith("dm:")?identity.slice(3):"";
    copyChat.hidden=!owner||!person&&!identity.startsWith("group:")&&!identity.startsWith("pair:");
    setButtonDestination(copyChat,identity);
    $("profile-work").hidden=!owner||!person;
    $("open-work").hidden=$("open-shared").hidden=expand.hidden=!owner;
    if(owner)labelTasks();
    $("side-close").hidden=profile;
    if(profile)setPanel("profile");
  }
  function postTask(source,item="",message=null){
    if(!inside()||!source.isConnected)return;
    source.focus({preventScroll:true});
    setPanel("work",item,message,person,null,source);
  }
  function distinguishQuotes(container,reader){
    const groups=new Map(),authors=new Map();
    for(const quote of container.querySelectorAll("article[data-message] > .bubble > button.quote[data-quote]")){
      const id=Number(quote.dataset.quote),copy=quote.querySelector(":scope > .quoted"),
        author=copy?.querySelector(":scope > strong"),body=copy?.querySelector(":scope > span");
      if(!Number.isSafeInteger(id)||id<=0||!author||!body)continue;
      const name=visibleName(author.textContent),key=JSON.stringify([name,visibleName(body.textContent)]);
      let sources=authors.get(name);if(!sources)authors.set(name,sources=new Set());
      let group=groups.get(key);if(!group)groups.set(key,group={ids:new Set(),copies:[],sources});
      sources.add(id);group.ids.add(id);group.copies.push({id,copy,body});
    }
    // Only compare different sources under the same displayed name.
    // Identical captions need references even without a visible reader.
    for(const {ids,copies,sources} of groups.values())for(const {id,copy,body} of copies){
      if(copy.querySelector(":scope > .quote-source-identity"))continue;
      if(ids.size>1)markQuote(copy,id);
      if(ids.size===1&&sources.size>1)reader?.observe(body);
      else reader?.unobserve(body);
    }
  }
  function markQuote(copy,id){
    const marker=node("small","quote-source-identity","Message #"+id);marker.dir="ltr";
    copy.prepend(marker);
  }
  // Measure in the reader's normal resize pass, before changing any labels.
  // A retained row keeps its reference after widening or a sibling leaving.
  function fitQuotes(entries,reader){
    const clipped=[];
    for(const {target} of entries)if(target.matches(".quoted > span")){
      if(!target.isConnected)reader.unobserve(target);
      else if(target.clientWidth&&target.scrollWidth>target.clientWidth)clipped.push(target);
    }
    for(const body of clipped){
      reader.unobserve(body);
      const copy=body.parentElement;
      markQuote(copy,copy.parentElement.dataset.quote);
    }
    return clipped.length>0;
  }
  // Confirmed removal retires a tile before history refreshes. Only copy the
  // documents still on this message, with their original attachment slots.
  function responseFiles(article,row){
    const files=[];
    for(const {dataset} of article.querySelectorAll(".document-file[data-file-slot]")){
      const file=row.media?.find(f=>f.id===dataset.file&&String(f.slot)===dataset.fileSlot);
      if(file)files.push(file);
    }
    return files;
  }
  function decoratePosts(container,items){
    distinguishQuotes(container,readers.get(container));
    // Keep the existing article and its players while adding task references.
    const rows=new Map(items.map(m=>[String(m.id),m]));
    for(const article of container.querySelectorAll("article[data-message]")){
      const row=rows.get(article.dataset.message);
      if(!row||row.held||row.simulated||row.inferred)continue;
      if(!article.querySelector(".link-to-task")){
        const id=revision(row)?.current||row.id;
        if(!copyChat.hidden&&Number.isSafeInteger(id)&&id>0&&id<Number.MAX_SAFE_INTEGER){
          if(row.member_id&&!row.app_card){
            const fromPerson=row.member_id==="owner"||row.member_id.startsWith("human-");
            if(row.body||responseFiles(article,row).length){
              const copy=button("Copy",event=>{
                if(inside()&&!copyChat.hidden)copyChatResponse(identity,id,row.body||"",responseFiles(article,row),event.currentTarget,fromPerson?"Message":"Response");
              },"copy-response");
              copy.ariaLabel=fromPerson?"Copy message":"Copy response";
              messageAction(article,copy,"M9 9h11v12H9zM15 6V3H4v12h2",true);
              if(!row.body){
                const observer=new MutationObserver(()=>{
                  if(responseFiles(article,row).length)return;
                  observer.disconnect();
                  if(document.activeElement===copy)copy.parentNode.hidePopover();
                  copy.remove();responseActions(article);
                });
                observer.observe(article.querySelector(".frames"),{childList:true});
              }
            }
          }
          const link=button("Copy link",event=>copyLink(event.currentTarget,id),"copy-message-link");
          link.ariaLabel="Copy message link";
          messageAction(article,link,"m9 15 6-6m-5-1 3-3a4.24 4.24 0 0 1 6 6l-3 3m-2 2-3 3a4.24 4.24 0 1 1-6-6l3-3");
        }
        const b=button("Link to task",()=>postTask(article.querySelector(".message-more"),"",
          {thread:identity,id}),"link-to-task");
        b.ariaLabel="Link to task…";
        messageAction(article,b,"M8 12l3 3 5-6M7 3h10q4 0 4 4v10q0 4-4 4H7q-4 0-4-4V7q0-4 4-4z");
        article.querySelector(".message-more").dataset.workTrigger=String(row.id);
        if(article.querySelector(".copy-response"))responseActions(article);
      }
      // Links change independently of the source. Keep the open menu, media
      // and any focused task in place while refreshing the links alone.
      const links=new Map([...article.querySelectorAll(":scope > .linked-task")].map(chip=>[chip.dataset.workLink,chip]));
      if(!links.size&&!row.tasks?.length)continue;
      const active=document.activeElement;
      let next=null;
      const refs=(row.tasks||[]).map(ref=>({...ref,id:ref.key}));
      // Distinct authored titles can share the same clipped prefix. Give
      // every choice in a multi-link message its exact visible destination.
      const initial=refs.length>1?new Map(refs.map(ref=>[ref.key,ref.key])):new Map();
      const marks=identitySuffixes(refs,ref=>ref.title,ref=>ref.key,{initial});
      for(const ref of refs.reverse()){
        const key=(ref.sourceId||row.id)+":"+ref.key;
        const mark=marks.get(ref.key),title=authoredDisplayName(ref.title),label=line(title,mark);
        const chip=links.get(key)||button(label,()=>postTask(chip,ref.key),"linked-task");
        links.delete(key);
        chip.dataset.workTrigger=row.id+":"+ref.key;
        chip.dataset.workLink=key;
        // Only the authored title owns its reading direction. When a key
        // is shown separately the button follows the surrounding layout.
        if(mark){
          chip.removeAttribute("dir");
          let titleText=chip.querySelector(":scope > .linked-task-title"),keyText=chip.querySelector(":scope > .linked-task-key");
          if(!titleText||!keyText){
            titleText=node("span","linked-task-title",title);titleText.dir="auto";
            keyText=node("small","linked-task-key",mark);
            chip.replaceChildren(titleText,keyText);
          }else{
            if(titleText.textContent!==title)titleText.textContent=title;
            if(keyText.textContent!==mark)keyText.textContent=mark;
          }
          chip.ariaLabel=label;
        }else{
          chip.dir="auto";
          if(chip.firstElementChild||chip.textContent!==label)chip.textContent=label;
          chip.removeAttribute("aria-label");
        }
        chip.classList.toggle("linked-task-identity",!!mark);
        chip.title="Open task · "+label;
        if(!chip.parentNode||chip.nextSibling!==next)article.insertBefore(chip,next);
        next=chip;
      }
      for(const chip of links.values()){
        if(active===chip){
          if(!container.hasAttribute("tabindex"))container.tabIndex=-1;
          container.focus({preventScroll:true});
        }
        chip.remove();
      }
      if(document.activeElement===document.body&&article.contains(active))active.focus({preventScroll:true});
    }
  }
  function updateSide(list,readAt){
    discussion.update(list);
    if(panel==="work")work.refresh();
    if(panel==="shared"&&inside()){
      gallery.observe(list,readAt);
      if(Date.now()-mediaRefresh>12000&&gallery.refresh(true))mediaRefresh=Date.now();
    }
  }
  function hide(temporary=false){
    clearStanding();
    clearTimeout(expires);opening=null;
    if(temporary&&$("rail-board").hasChildNodes()){
      // Keep the destination, not the task contents. A visible board
      // resumes through its usual refresh after access is checked.
      board.suspend();
      $("rail-board").replaceChildren(node("p","task-caption","Checking task access…"));
    }else board.reset();
    directory.open=false;directory.hidden=true;all.reset();
    if(panel==="discussion")discussion.suspend(temporary);
    if(threadTask)work.suspend();
    else if(temporary&&panel==="work"&&work.reading()){
      // Resume a reader after the same conversation is checked. A link
      // picker or in-flight change still closes on hide.
      work.suspend();
      targets.work.replaceChildren(node("p","task-caption","Checking task access…"));
    }else if(panel==="shared"||panel==="work")setPanel("");
  }
  let opening;
  directory.ontoggle=()=>{
    const target=opening;opening=null;
    if(directory.open&&!directory.hidden)all.show("",target?.item,null,target?.back);
    else all.reset();
  };
  function openTask(item,back){
    if(!current()||!item||typeof back!=="function"||busy()||discussion.busy()||discussion.hasDraft())return false;
    if(modal.open){
      if(modal.classList.contains("view-only"))return false;
      if(thread()){
        if(!inside()||work.linking())return false;
        setPanel("work",item,null,person,back);
      }else{
        if($("rail-start").hidden||board.linking())return false;
        text("rail-board-title","Tasks");board.show("",item,null,back);
      }
    }else{
      if(all.linking())return false;
      if(directory.hidden)return openContextTask?.(item,back)||false;
      if(directory.open&&!opening)all.show("",item,null,back);
      else{opening={item,back};directory.open=true;}
    }
    return true;
  }
  return {
    dockKnowledge(onClose){
      if(!inside()||panel==="discussion"||threadTask||work.linking()||modal.classList.contains("view-only"))return false;
      setPanel("knowledge");
      onUndock=onClose;
      return true;
    },
    closeKnowledge(){if(panel==="knowledge")setPanel("");},
    rememberSharedReader(){if(panel==="shared")return gallery.rememberReader();},
    workContactFocus:all.contactFocus,restoreWorkContact:all.restoreContact,watchWorkContacts:all.watchContacts,
    conversationFailed(){if(work.suspended())work.offline();},
    reset,begin,decoratePosts,updateSide,hide,openTask,hasDraft:discussion.hasDraft,busy:discussion.busy,uncertain:discussion.uncertain,
    tasks(item=""){setPanel("work",item,null,item?person:"");},
    board(restart){
      if(restart||!$("rail-board").hasChildNodes())board.show();
      else board.refresh();
    },
    clearBoard:board.reset,
    discussion:discussion.open,cancelReplyJump:discussion.cancelJump,reading:()=>panel==="discussion"?discussion.log:null,
    appThread:discussion.appTarget,historyChanged:discussion.historyChanged,historyUnavailable:discussion.historyUnavailable,
    removed(event,id){gallery.removed(event,id);discussion.removed(event,id);},
    focusReply(list,id,slot){
      const info=list.group&&list.items.find(item=>item.id===id)?.discussion;
      if(!info||info.root===id)return false;
      discussion.open(info.root,id,list.group,slot);return true;
    },
    profile(){if(panel!=="profile"&&panel!=="discussion")setPanel("profile");},
    collapse(back=false){
      if(panel&&!modal.classList.contains("view-only")){
        if(back)closePanel();else setPanel("");
        return true;
      }
      if(modal.classList.contains("maximized")){maximize(false);return true;}
      return false;
    },
    update(visible,workChanged=false,contactReader){
      if(!current())return hide();
      if(person)labelTasks();
      if(panel==="profile"&&person){
        if(session().standing!==true)clearStanding(true);
        // Reuse the regular overview poll. A coalesced work hint also
        // supersedes a read begun before the change.
        else if(inside()&&(workChanged||(!pendingReview&&Date.now()>=nextReview)))loadStanding(person,true);
      }
      clearTimeout(expires);
      expires=setTimeout(hide,Math.min(2147483647,session().expires_at*1000-Date.now()));
      directory.hidden=!visible;
      if(!visible){opening=null;directory.open=false;all.reset();}
      else if(directory.open)all.refresh(contactReader);
    }
  };
}
