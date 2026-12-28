import { preventRepeatedActivation, $, node, text, channelLabel, memberDisplayName, showProgress, rememberPosition, button as control, facts, citation, pathIcon, operatorGroupEvidence, countLabel as count, watchFocusedReader, watchReaderScroll, taskLabel as label, elementPlacement, searchResultFocus, setAriaDisabled, recipientLines } from "./ui.js";
import { threadFiles } from "./thread-files.js";
import { trackDraft, messageSize, mentionPicker, messageAction, checkChannelButton } from "./chat.js";
import { displayPosts, messageAt, revision } from "./message-edits.js";
import { mediaViewer } from "./media.js";
import { sizeChat } from "./chat-size.js";
import { repairLabel, repairScope, reviewRepair } from "./oversight.js";

const types={peer:"Shared task",project:"Project",session:"Assignment",work:"Submission",job:"Engineering",case:"Support",research:"Research"};
// The assignment receipt calls acceptance "working". Only a current Work
// projection distinguishes that from progress, a blocker or pending help.
const workLabels={working:"In progress",offered:"Awaiting acceptance",submitted:"Submitted for review",
  approved:"Contribution approved · Task open",contested:"Evidence disputed"};
const projectLabels={owner:"Your review",check_engineering:"Engineering review",check_marketing:"Marketing review"};
const caseLabels={waiting_release:"Waiting for release",uncertain:"Needs confirmation"};
const attention=new Set(["blocked","help_requested","changes","contested","question","revise","paused","needs_decision","needs_assignment","waiting_release","uncertain"]);
const workState=card=>!card.closed&&!card.historical&&typeof card.work_state==="string"&&card.work_state;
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
function relativeTime(at,now){
  const date=new Date(at*1000),s=Math.max(0,now-at);
  return s<60?"Just now":s<3600?Math.floor(s/60)+"m ago":s<86400?Math.floor(s/3600)+"h ago":
    s<604800?Math.floor(s/86400)+"d ago":date.toLocaleDateString(undefined,{month:"short",day:"numeric",year:"numeric"});
}
function time(at,now){
  const date=new Date(at*1000),t=node("time","",relativeTime(at,now));
  t.dateTime=date.toISOString();t.title=date.toLocaleString();t.dataset.taskTime=at;
  return t;
}
function validReport(source){
  return Number.isSafeInteger(source?.id)&&source.id>0&&Number.isSafeInteger(source.at)&&source.at>0&&
    Number.isFinite(new Date(source.at*1000).getTime());
}
// A commitment report describes an actor's stated plan, not a verified
// scheduler state. Preserve null (unknown) versus an explicit empty field.
function commitmentProgress(progress,source,now){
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
    provenance.append("Agent-reported · Report #"+source.id+" · ",time(source.at,now));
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
export function taskBrowser({root,api,name,openChat,current,changed,contact}){
  let page,request,busy=false,linking=false,signature="",lastRead=0,member="",selection=null;
  const team=root.id==="team-task-work";
  const taskList=team&&$("team-task-list");
  if(taskList)taskList.onclick=()=>{
    if(!taskList.hidden&&current()&&page?.item&&page.parent&&!linking)load(page.parent,false,page.anchor);
  };
  let suspended,pendingReturn;
  const display=(names,key)=>memberDisplayName(names?.[key]||name(key)||key);
  const embedded=root.id==="directory-work";
  const scroller=embedded?document.scrollingElement:root;
  // A held key must not activate a replacement control after a refresh.
  root.addEventListener("keydown",preventRepeatedActivation);
  const searchBar=node("form","task-search"),taskQuery=node("input");
  taskQuery.type="search";taskQuery.placeholder="Title or ID";taskQuery.ariaLabel="Search tasks by title or ID";
  taskQuery.maxLength=100;taskQuery.autocomplete="off";
  const searchSubmit=node("button","task-action","Search");searchSubmit.type="submit";
  const searchStatus=node("span","sr");searchStatus.setAttribute("role","status");
  let searchVersion=0;
  const clearSearchStatus=()=>{searchVersion++;searchStatus.textContent="";};
  taskQuery.addEventListener("input",clearSearchStatus);
  searchBar.addEventListener("focusout",clearSearchStatus);
  searchBar.append(taskQuery,searchSubmit,searchStatus);
  searchBar.onsubmit=e=>{
    e.preventDefault();
    if(!page||page.item||page.message||linking||!current())return;
    const search=taskQuery.value.trim();
    if(!busy||search!==(page.search||"")||page.path.length)load(home(page.filter,search),false,null,"",search?searchVersion:null);
  };
  // Search is explicit. Down may follow an existing read, never submit one.
  const currentSearch=()=>current()&&page&&!page.item&&!page.message&&!linking&&
    taskQuery.value.trim()===(page.search||"");
  const resultFocus=searchResultFocus(taskQuery,
    ()=>!busy&&currentSearch()&&root.querySelector(".task-card:enabled"),
    ()=>busy&&currentSearch()&&request);
  // Keep the one list search field mounted through page reads. An older
  // read or passive refresh must not replace a newer draft or its caret.
  function render(...children){
    if(page&&!page.item&&!page.message){
      if(searchBar.parentElement!==root)root.prepend(searchBar);
      for(const child of [...root.children])if(child!==searchBar)child.remove();
      root.append(...children);
    }else root.replaceChildren(...children);
    if(team)showTaskList(!!page?.item&&!page.message&&!!root.querySelector(".task-context"));
  }
  const outputKeys=new WeakMap();
  const offset=el=>el.getBoundingClientRect().top-(embedded?0:root.getBoundingClientRect().top);
  // Remember a position and an identifier, not the old list or its contents.
  // Only a fresh authorized page can supply the card or source on return.
  function readingBounds(){
    const r=root.getBoundingClientRect(),top=embedded?0:r.top+root.clientTop,left=embedded?0:r.left+root.clientLeft;
    return {top:Math.max(0,top),bottom:Math.min(innerHeight,embedded?innerHeight:top+root.clientHeight),
      left:Math.max(0,left),right:Math.min(innerWidth,embedded?innerWidth:left+root.clientWidth)};
  }
  function fullyVisible(el){
    const r=el.getBoundingClientRect(),b=readingBounds();
    return r.width>0&&r.height>0&&r.left>=b.left&&r.right<=b.right&&r.top>=b.top&&r.bottom<=b.bottom;
  }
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
      el.scrollIntoView({block:"nearest",behavior:"instant"});
      const r=el.getBoundingClientRect(),b=readingBounds();
      const delta=r.top<b.top?Math.floor(r.top-b.top):r.bottom>b.bottom?Math.ceil(r.bottom-b.bottom):0;
      if(delta&&Math.abs(delta)<=1)scroller.scrollBy({top:delta,behavior:"instant"});
    }
  }
  // A visual reading position can differ from keyboard focus. Keep an exact
  // current article, not a raw scroll offset, when offscreen detail focus survives.
  function outputAnchor(){
    const rows=[...root.querySelectorAll(".task-update")].filter(row=>outputKeys.has(row));
    const b=readingBounds();
    for(const row of rows){
      const r=row.getBoundingClientRect(),top=Math.max(r.top,b.top),bottom=Math.min(r.bottom,b.bottom),
        left=Math.max(r.left,b.left),right=Math.min(r.right,b.right);
      if(top>=bottom||left>=right||!row.contains(document.elementFromPoint((left+right)/2,(top+bottom)/2)))continue;
      const key=outputKeys.get(row);
      if(rows.filter(el=>outputKeys.get(el)===key).length===1)return {key,y:offset(row)};
    }
  }
  function restoreOutputAnchor(box,at){
    if(!at)return false;
    const rows=[...box.querySelectorAll(".task-update")].filter(row=>outputKeys.get(row)===at.key);
    if(rows.length===1){
      const delta=offset(rows[0])-at.y;
      if(Math.abs(delta)>1)scroller.scrollTop+=delta;
      return true;
    }
    return false;
  }
  function anchor(el){
    const action=el.dataset.workControl,at={key:el.dataset.key,source:el.dataset.source,action,y:offset(el)};
    const detailControl=action?.startsWith("detail:")||team&&at.source||
      (page?.item&&!signature.startsWith("error:")&&(action==="refresh"||action==="back"||/^(links|outputs|events):(older|newer):/.test(action||"")));
    if(detailControl)at.reading=readingFocus(el);
    if(at.reading?.offscreen)at.article=outputAnchor();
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
    if(el.matches(":focus-visible"))followReading(el);
    else revealControl(el);
  }
  function position(box,at,focusPage,reveal=true){
    if(!root.getClientRects().length)return;
    if(team&&at?.action==="back"&&!taskList.hidden){
      taskList.focus({preventScroll:true});return;
    }
    const row=at&&Array.from(box.querySelectorAll(".task-card,.task-conversation,[data-work-control]")).find(el=>
      at.key?el.dataset.key===at.key:at.source?el.dataset.source===at.source:at.action&&el.dataset.workControl===at.action);
    if(row&&!row.disabled){
      if(at.reading&&reveal){
        if(at.reading.fullyVisible)scroller.scrollTop+=offset(row)-at.y;
        const keepAnchor=at.reading.offscreen&&!!at.article;
        focusReading(row,at.reading,keepAnchor);
        if(keepAnchor&&document.activeElement===row&&!restoreOutputAnchor(box,at.article))
          scroller.scrollTop=at.reading.scroll;
        return;
      }
      if(reveal)scroller.scrollTop+=offset(row)-at.y;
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
        if((team||root.id==="side-work")&&!at&&focusPage&&reveal&&target.matches(".task-title"))
          focusReading(target,{fullyVisible:true});
        else target.focus({preventScroll:true});
        if(page.search&&target.matches(".task-card:focus-visible"))followTask(target);
      }
    }
  }
  function reset(){
    if(team&&page?.message)text("team-task-close","‹ Back to Team");
    if(team)showTaskList(false);
    request?.abort();suspended=request=page=pendingReturn=null;
    signature="";busy=linking=false;lastRead=0;selection=null;member="";
    taskQuery.value="";clearSearchStatus();root.replaceChildren();root.removeAttribute("aria-busy");
  }
  // A chat or hidden tab can outlive both the assignment and permissions.
  // Keep navigation coordinates only. A discussion returns through a fresh
  // task read and an exact source match, never cached message content.
  function suspend(){
    if(!page)return;
    const focused=document.activeElement;
    const at=page.message?page.anchor:focused===taskList?{action:"back"}:
      root.contains(focused)&&focused.matches(".task-card,.task-conversation,[data-work-control]")?anchor(focused):null;
    const saved={member,page:page.message?page.parent:page,at,query:taskQuery.value};
    reset();suspended=saved;
  }
  function offline(){
    if(linking||!current()||root.querySelector("[data-work-control=resume]"))return;
    const owned=root.contains(document.activeElement);
    suspend();
    const retry=action("Retry",()=>{if(current()&&root.contains(retry))changed();},"resume");
    const warning=node("p","task-warning","Couldn’t check your access. Reconnecting…");
    warning.setAttribute("role","status");
    root.replaceChildren(warning,retry);
    if(owned)retry.focus({preventScroll:true});
  }
  function resume(){
    if(!suspended||!current())return;
    const saved=suspended;
    member=saved.member;suspended=null;
    const read=load(saved.page,false,saved.at);
    if(!saved.page.item)taskQuery.value=saved.query;
    return read;
  }
  const home=(who=member,search="")=>({filter:who,path:[],...(search?{search}:{})});
  function controls(parent,previous,next,caption="Older",scope="path"){
    if(!previous&&!next)return;
    const bar=node("div","task-nav");
    const key=(dir,target)=>scope+":"+dir+":"+JSON.stringify(target[scope]||[]);
    if(previous)bar.append(action("Newer",()=>load(previous),key("newer",previous)));
    if(next)bar.append(action(caption,()=>load(next),key("older",next)));
    parent.append(bar);
  }
  function title(card,now,showKey=false){
    const head=node("div","task-byline"),kind=types[card.key.split(":")[0]]||"Task";
    head.append(node("span","",showKey?kind+" · "+card.key:kind),time(card.updated,now));
    return head;
  }
  function status(card){
    const state=workState(card)||card.state;
    const labels=card.key.startsWith("project:")?projectLabels:card.key.startsWith("case:")?caseLabels:workState(card)?workLabels:{};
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
    const layout=()=>[scroller.clientWidth,scroller.clientHeight,scroller.scrollHeight].join();
    let prior; // Native focus can center the card before the first layout sample.
    const motion=watchReaderScroll({events,scrollEvents:embedded?window:root,focused,
      position:()=>scroller.scrollTop,limit:()=>Math.max(0,scroller.scrollHeight-scroller.clientHeight),
      sampled:scroll=>{if(scroll&&layout()===prior)stop();}});
    const size=new ResizeObserver(follow);
    const owned=()=>focused()&&!motion.focused();
    function stop(){
      motion.close();size.disconnect();readingIds.delete(target);
      window.removeEventListener("resize",follow);
    }
    function follow(){
      if(!owned())return stop();
      reveal();motion.reset();prior=layout();
    }
    readingIds.set(target,owned);
    size.observe(root);size.observe(label);size.observe(container);
    window.addEventListener("resize",follow);
    target.addEventListener("blur",stop,{once:true});
  }
  function list(box,data){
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
    if(!data.items.length)box.append(node("p","task-empty",page.search?"No matching tasks. Try a shorter title or exact ID.":
      filter&&!page.path.length&&!data.before?"No assignments or submissions recorded yet.":"No tasks on this page."));
    const grid=node("div","task-cards");
    for(const card of data.items){
      const item=button(null,()=>selection?link(card,selection,true,anchor(item),item):
        load({item:card.key,parent:page,anchor:anchor(item)}),"task-card");
      item.dataset.key=card.key;
      item.append(title(card,data.now,!!page.search),node("strong","",card.title));
      const sub=node("div","task-byline");
      const people=responsibleMembers(card).map(id=>display(data.names,id));
      sub.append(status(card),node("span","task-team",people.join(", ")||"No assignee"));
      item.append(sub);
      if(selection&&card.historical)item.disabled=true;
      if(selection&&!card.historical)item.append(node("span","task-choose","Link here"));
      grid.append(item);
    }
    box.append(grid);
    const path=page.path;
    controls(box,path.length?{...page,path:path.slice(0,-1)}:null,
      data.before?{...page,path:[...path,data.before]}:null,"Earlier tasks");
    return grid;
  }
  function paginator(box,field,cursor){
    const path=page[field]||[];
    controls(box,path.length?{...page,[field]:path.slice(0,-1)}:null,
      cursor?{...page,[field]:[...path,cursor]}:null,"Older",field);
  }
  // Contact is offered only by a view that can return to this exact task.
  // A recorded name alone never grants a current contact.
  function contactLabel(b,label){
    b.ariaLabel=b.title="Message "+label;
    if(team)b.replaceChildren(pathIcon("M20 11a8 8 0 0 1-8 8H7l-4 2 1.5-5A8 8 0 1 1 20 11ZM8 11h.01M12 11h.01M16 11h.01"),node("bdi","",memberDisplayName(label)));
    else b.textContent=memberDisplayName(label);
  }
  function memberFacts(card,names){
    const notice=node("small","contact-status");notice.setAttribute("role","status");
    const people=(role,ids)=>{
      if(!ids.length)return role==="responsible"?"No assignee":"";
      if(!contact||card.historical||card.closed)return ids.map(id=>display(names,id)).join(", ");
      const content=document.createDocumentFragment();
      ids.forEach((id,i)=>{
        if(i&&!team)content.append(", ");
        const expected=names?.[id],label=expected&&contact.label(id,expected);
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
    const list=facts([
      ["Created by",people("creator",card.creator?[card.creator]:[])],
      ...(team?[]:[responsible]),
      [workState(card)==="needs_assignment"?"Previous lead":card.closed?"Other participants":"Earlier contributors",previous.join(", ")],
      ["Supervisor",people("supervisor",card.supervisor?[card.supervisor]:[])],
      ["Shared with",card.audience==="team"?"Team":card.audience==="studio"?"Studio":""]
    ],"task-facts");
    const rows=[];
    if(team){
      rows.push(facts([responsible],"task-facts task-responsible"));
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
  function currentProgress(box,{card,names,commitments=[],events,now,current}){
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
          if(at)by.append(" · ",time(at,now));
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
      if(sourceKnown)by.append(" · ",time(source.at,now));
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
  function detail(box,data){
    const {card,names,now,links}=data;
    if(card.key!==page.item)throw Error();
    const nav=heading(box);
    const headingText=node(team?"h2":"h4","task-title",card.title);
    headingText.tabIndex=-1;headingText.dataset.workControl="detail:title:"+card.key;
    if(team){
      const meta=title(card,now);
      const refresh=nav.querySelector(".task-refresh");
      refresh.title=refresh.ariaLabel="Refresh task";
      refresh.replaceChildren(pathIcon("M20 11a8 8 0 1 0-2 6M20 5v6h-6"));
      nav.classList.add("task-context");
      meta.append(status(card));refresh.before(meta);box.append(headingText);
    }else box.append(title(card,now),headingText,status(card));
    currentProgress(box,data);
    box.append(...memberFacts(card,names));
    if(card.historical)box.append(node("p","task-caption","Previous coordination · record retained. Start fresh work with a current assignment."));
    let summary=data.summary;
    // Older case descriptions include the same next step after the criteria.
    const next=data.current?.next_action;
    if(card.key.startsWith("case:")&&next&&summary?.endsWith("\n"+next))summary=summary.slice(0,-next.length-1);
    if(summary&&(team||workState(card)))box.append(node("strong","task-kicker","Task description"));
    if(summary)box.append(node("p","task-copy",summary));
    if(data.expected)box.append(node("strong","task-kicker","Expected result"),node("p","task-copy",data.expected));
    box.append(node("h4","",team?"Linked discussions":"Discussions"));
    if(!links.items.length)box.append(node("p","task-caption",card.historical?"No visible messages linked.":"No linked messages to show. In a chat, open ••• on a message and choose Link to task."));
    for(const m of links.items){
      const row=node("div","task-source"),go=button(null,()=>{
        if(root.contains(go)&&page?.item===card.key)load({message:m,parent:page,anchor:anchor(go)});
      },"task-conversation");
      go.dataset.source=m.thread+":"+m.id;
      const by=node("div","task-byline");
      by.append(node("strong","",team?discussionTitle(m):m.title),time(m.created_at,now));
      if(m.superseded_by||m.superseded)by.append(node("small","","Amended · historical discussion"));
      const author=team&&m.member_id==="owner"?"You":display(names,m.member_id);
      go.append(by,node("span","task-sample",author+" · "+m.body));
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
          by.append(time(c.at,now));
        box.append(by);
        if(!card.historical&&c.progress){
          if((card.closed||c.state!=="working")&&validReport(c.progress_source))
            box.append(node("small","task-past-report","Earlier report"));
          box.append(commitmentProgress(c.progress,c.progress_source,now));
        }
      }
    }
    if(data.outputs?.length||page.outputs?.length){
      box.append(node("h4","","Submissions"));
      for(const out of data.outputs){
        const post=node("article","task-update");
        if(Number.isSafeInteger(out.id)&&Number.isSafeInteger(out.version))outputKeys.set(post,JSON.stringify([out.id,out.version]));
        post.append(node("strong","",out.title),node("small","",out.name+" · v"+out.version),node("p","task-copy",out.body));
        const assessment=out.contested?"Contested":out.recommended?"Used by a peer":"Reported";
        post.append(node("small","",assessment+" · "+operatorGroupEvidence(out.checks,out.uses)));
        if(out.source){
          const sourceLink=citation(out.source,"Open source");
          // Same text or URL on a different output isn't the same source.
          if(sourceLink)sourceLink.dataset.workControl="detail:source:"+JSON.stringify([out.id,out.version,out.source]);
          post.append(sourceLink||node("small","","Source · "+out.source));
        }
        box.append(post);
      }
      paginator(box,"outputs",data.outputs_before);
    }
    if(data.events.length||page.events?.length)box.append(node("h4","","Updates"));
    for(const e of data.events){
      const post=node("article","task-update"),by=node("div","task-byline");
      by.append(node("strong","",display(names,e.actor)),time(e.at,now));
      post.append(by,node("small","",label(e.kind)+(e.member?" · "+display(names,e.member):"")));
      if(e.body)post.append(node("p","task-copy",e.body));
      box.append(post);
    }
    paginator(box,"events",data.before);
  }
  function discussionTitle(m,title=m.title||"Discussion"){
    return m.thread.startsWith("group:")?channelLabel(title):title;
  }
  function discussion(box,data){
    const m=page.message;
    if(data.thread!==m.thread)throw Error();
    const nav=heading(box);
    const source=data.items.find(i=>i.id===m.id);
    if(!source||source.held||source.simulated){
      box.append(node("p","task-caption","This message is no longer available."));
      return;
    }
    const title=data.group?.title||m.title;
    if(team)nav.prepend(node("h2","task-title",discussionTitle(m,title)));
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
    if(team)row.append(node("strong","task-kicker","Linked message #"+m.id));
    row.append(open);
    box.append(row);
    box.append(warning);
    const log=node("div","task-context");
    const start=data.items.indexOf(source);
    for(const item of data.items.slice(Math.max(0,start-5),start+1)){
      const post=node("article","task-update");
      post.classList.toggle("task-target",item.id===m.id);
      post.append(node("strong","",item.member_id==="owner"?"You":display(data.names,item.member_id)),
        node("small","",new Date(item.created_at*1000).toLocaleString()),
        node("p","task-copy",item.held?"Message on hold":item.body));
      if(team&&item.id===m.id)box.append(post);
      else log.append(post);
    }
    if(team&&log.childElementCount){
      const earlier=node("details","task-roles"),summary=node("summary","","Earlier messages"),here=page;
      summary.dataset.workControl="detail:earlier:"+m.thread+":"+m.id;
      earlier.open=!!here.earlier;
      earlier.ontoggle=()=>{if(page===here&&root.contains(earlier))here.earlier=earlier.open;};
      earlier.append(summary,log);box.append(earlier);
    }else if(!team)box.append(log);
  }
  async function load(next,quiet=false,at=null,warning="",announceSearch=null){
    if(!current())return;
    resultFocus.cancel();
    request?.abort();
    const cycle=request=new AbortController();
    const valid=()=>cycle===request&&current();
    let origin=document.activeElement;
    let resultNotice;
    // A direct task can replace its opener (for example, a profile review).
    // Move focus only if the user hasn't moved on during the request.
    const focusPage=!!next.back||(!page&&!!next.item)||(!searchBar.contains(origin)&&origin?.matches("button:focus-visible"));
    const previous=page;
    if(!next.item&&!next.message&&(!previous||previous.item||previous.message||previous.search!==next.search))
      taskQuery.value=next.search||"";
    // Opening Work also loads its embedded task index. A first list read
    // is not a request to move the workspace viewport or keyboard focus.
    const firstIndex=embedded&&!previous&&!next.item&&!next.message&&!next.back;
    // The persistent header and Escape always take the same step, even
    // while a linked message is loading or its access check failed.
    if(team&&!!previous?.message!==!!next.message)text("team-task-close",next.message?"‹ Back to task":"‹ Back to Team");
    page=next;busy=true;
    if(!quiet){
      searchStatus.textContent="";
      // Keep a keyboard action in this pane while its button is replaced.
      // Otherwise a held Space can start scrolling the document mid-read.
      const park=root.contains(origin)&&!searchBar.contains(origin)&&origin.matches("button:focus-visible");
      const progress=showProgress(node("p","task-caption"),"Loading…","Still loading…");
      render(progress);
      if(park&&document.activeElement===document.body){
        progress.tabIndex=-1;
        progress.onkeydown=e=>{if(e.repeat&&e.key===" "&&!e.isComposing&&e.keyCode!==229)e.preventDefault();};
        focusControl(progress,true);origin=progress;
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
    const ownsFocus=focus=>returning?pendingReturn===returning&&focus===returning.target&&document.hasFocus():
      focus===origin||focus===document.body;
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
      const {now:observed,...projection}=data,mark=JSON.stringify(projection);
      lastRead=Date.now();
      if(mark===signature&&previous===page){
        // A clock-only read has new labels, not a new page or focus target.
        if(Number.isFinite(observed))for(const t of root.querySelectorAll("time[data-task-time]")){
          const label=relativeTime(Number(t.dataset.taskTime),observed);
          if(t.textContent!==label)t.textContent=label;
        }
        return;
      }
      const box=node("div","task-page");
      let grid;
      if(m)discussion(box,data);
      else if(page.item)detail(box,data);
      else grid=list(box,data);
      const top=root.scrollTop,focus=document.activeElement;
      const active=quiet&&root.contains(focus)&&focus.matches(".task-card,.task-conversation,[data-work-control]")?anchor(focus):null;
      if(active?.key&&page.search){
        if(readingIds.get(focus)?.())active.followId=true;
        else active.reading={fullyVisible:false,scroll:scroller.scrollTop};
      }
      // Recover Retry, Tasks or Back without revealing deliberately offscreen
      // focus from the failed view. Explicit navigation keeps its usual reveal.
      const reveal=!active||!signature.startsWith("error:")||inView(focus);
      render(...(warning?[node("p","task-warning",warning)]:[]),box);
      if(!m&&!page.item)resultNotice=data.items.length?count(data.items.length,"matching task")+" on this page.":
        "No tasks matched this search.";
      if(!searchBar.contains(document.activeElement)){
        if(quiet&&!active)root.scrollTop=top;
        else if(!firstIndex&&(quiet||ownsFocus(focus)))position(box,active||at,focusPage,reveal);
      }
      // Restore the reader's position first. Subsequent keyboard focus can
      // enter the grid from either side, including filters and pagination.
      box.querySelector(".task-refresh")?.addEventListener("focus",followControl);
      grid?.addEventListener("focusin",({target})=>{
        if(target.matches(".task-card:focus-visible"))followTask(target);
      });
      signature=mark;
    }catch(e){
      if(valid()){
        const message=e.status?e.message:"Couldn’t refresh this view.",mark="error:"+message;
        if(quiet&&previous===page&&signature===mark)return;
        signature=mark;
        const focus=document.activeElement,owned=quiet&&root.contains(focus)&&!searchBar.contains(focus);
        // A keyboard-selected task can be taller than its pane.
        const reveal=owned&&(inView(focus)||readingIds.get(focus)?.());
        const retry=action("Retry",()=>load(next,false,at),"retry");
        const back=team&&next.message?null:next.parent?backButton(next):action("Tasks",()=>{selection=null;load(home());},"tasks");
        const actions=node("div","buttons task-error-actions");actions.append(retry);if(back)actions.append(back);
        render(...(warning?[node("p","task-warning",warning)]:[]),node("p","task-caption",message),actions);
        resultNotice="Could not search tasks. Use Retry to check the same query.";
        if(owned)focusControl(back&&focus.dataset.workControl===back.dataset.workControl?back:retry,reveal);
        // Preserve a passive reader's position above. Follow fresh keyboard
        // focus on the recovery controls through reflow until the reader moves.
        actions.addEventListener("focusin",followControl);
        if(!firstIndex&&!quiet&&!searchBar.contains(document.activeElement)&&ownsFocus(document.activeElement))
          position(actions,null,focusPage);
      }
    }finally{
      if(valid()){
        pendingReturn=null;busy=false;root.removeAttribute("aria-busy");
        // The stable live region reports only this explicit, still-owned
        // search after the current result is no longer busy.
        if(resultNotice!==undefined)searchStatus.textContent=announceSearch!==null&&announceSearch===searchVersion&&
          searchBar.contains(origin)&&document.activeElement===origin&&document.hasFocus()&&
          taskQuery.value.trim()===(next.search||"")?resultNotice:"";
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
    contactFocus(){
      const b=document.activeElement;
      if(contact&&page?.item&&root.contains(b)&&b.matches(".task-contact"))return {item:page.item,at:anchor(b)};
    },
    restoreContact(saved){
      if(contact&&current()&&page?.item===saved.item)position(root,saved.at,false);
    },
    watchContacts,
    refresh(reader,workChanged=false){
      if(suspended)return resume();
      refreshContacts(reader);
      if(page&&!selection&&!linking&&(workChanged||!busy&&(team||Date.now()-lastRead>12000)))return load(page,true);
    }
  };
}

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
  trackDraft(input,pane,submit);
  const revealForm=()=>form.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
  form.addEventListener("focusin",({target})=>{
    // Release the reserved space on re-entry to the draft. Keep Reply
    // still if it receives focus during a tap.
    if(target===input&&checkedChannel&&status.firstChild===checkedChannel){clearNotice();controls();}
    if(target===input||target===submit)revealForm();
  });
  // Keep the same reviewed revision pin with its known recipient labels.
  let group,root,page,cursor,request,reviewed,pending,readAt,progress,sending=false,notice="";
  // A linked reply belongs to a page in the current channel, not just to
  // its first network request. Only an explicit action renews reader intent.
  let requestedReply,restorePage,reload;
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
  const hasDraft=()=>!!(input.value||pending);
  // Archiving a native channel does not change the membership revision.
  // Wait for both the channel and the thread to clear the posting restriction.
  const restricted=g=>g?.status?.restore_required===true;
  function keepRestricted(view){
    view.group.status={...view.group.status,restore_required:true};
  }
  const archived=()=>channelRestricted(group)||restricted(page?.group);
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
    action.onkeydown=preventRepeatedActivation;
    if(previous&&previous===document.activeElement)focusStatus();
    status.replaceChildren(label,action);
  }
  // A tap can land on a button that already has keyboard focus.
  let keyboardReply=false;
  submit.onclick=e=>{keyboardReply=!e.detail;};
  function controls(){
    const checking=pending&&!sending;
    const review=reviewed!=null&&reviewed.revision!==group?.revision;
    const waiting=!ready()||!group||!page||page.group.revision!==group.revision;
    const closed=page?.root.held||!hasRecipients();
    input.readOnly=!!pending||waiting||closed;
    // Disabling the focused button can send the next Tab out of the dialog.
    // The read-only draft keeps Retry one Tab away if delivery is uncertain.
    if(sending&&keyboardReply&&document.activeElement===submit)input.focus({preventScroll:true});
    const size=messageSize(input.value);
    submit.disabled=!!sending||!!checkHistory||!checking&&(input.readOnly||archived()||size.over||!input.value.trim());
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
    if(sending)return showProgress(status,"Sending…","Still sending…");
    if(operation)return showProgress(status,"Loading thread…","Still loading thread…");
    if(checkHistory||!checking&&!waiting&&!closed&&channelRestricted(group)&&
      (restricted(group)||channelAction()?.check))return offerChannelAction();
    if(current()&&document.activeElement===status.querySelector("button")){
      if(document.activeElement.check)focusStatus();else input.focus();
    }
    const message=checking?"Delivery unconfirmed. Retry checks the original reply.":
      !page?notice||(failed?"":"Loading thread…"):waiting?"Updating channel members…":
      closed?"Replies are unavailable.":archived()?"Checking channel status…":size.over?size.hint:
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
      status.textContent=message;
    }
  }
  function clearPage(){
    page=reload=null;
    for(const file of log.querySelectorAll(".chat-file"))file.release();
    log.replaceChildren();
  }
  function rememberReader(){
    const restore=rememberPosition(log),active=document.activeElement;
    if(!log.contains(active)||active===log)return restore;
    // Remember only stable identifiers. Restore a replacement action only
    // if focus is still parked on the log after the authorized read.
    const {message,threadPage,workTrigger}=active.dataset;
    const wasVisible=elementPlacement(active)?.full;
    return ()=>{
      restore();
      if(document.activeElement!==log)return;
      const target=message?[...log.children].find(row=>row.dataset.message===message):
        [...log.querySelectorAll("button")].find(b=>threadPage&&b.dataset.threadPage===threadPage||
          workTrigger&&b.dataset.workTrigger===workTrigger);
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
    if(!temporary)requestedReply=restorePage=null;
    else{
      // Hide private rows immediately. A new audience, cursor or refusal
      // discards both the saved position and any outstanding reply target.
      if(page)restorePage=rememberReader();
      if(requestedReply&&reload&&document.activeElement===reload)requestedReply.follow=true;
      if(log.contains(document.activeElement))log.focus({preventScroll:true});
    }
    clearPage();controls();
  }
  function reset(){
    text("thread-edit-status","");
    root=cursor=reviewed=pending=checkHistory=null;sending=false;input.value="";clearNotice();mentions.clear();
    suspend();
  }
  function canLeave(){
    if(sending)return false;
    return !hasDraft()||confirm(pending?"Delivery is unconfirmed. Leave without checking this reply?":"Discard the unsent thread reply?");
  }
  function pageButton(label,before){
    const channel=thread(),parent=root,at=cursor;
    const action=button(label,()=>{
      if(!current()||!action.isConnected||!log.contains(action)||thread()!==channel||root!==parent||cursor!==at)return;
      // Pointer activation can leave focus elsewhere. Give the log this read
      // only while the reader stays there, and retire the action immediately.
      log.focus({preventScroll:true});
      const retry=action===reload;
      (retry?action.parentElement:action).remove();
      load(before,retry?requestedReply?.id||null:null,!!at&&!before);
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
    if(!divider.firstChild){
      divider.append(document.createTextNode(label));
      if(cursor)divider.append(pageButton("Back to latest",null));
    }else if(divider.firstChild.data!==label)divider.firstChild.data=label;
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
    const previous=new Map([...log.children].map(n=>[n.key,n]));
    const retrying=reload&&document.activeElement===reload;
    if(retrying)log.focus({preventScroll:true});
    const focus=requestedReply?.id;
    const follow=retrying||requestedReply?.follow&&document.activeElement===log&&!motion.snapshot();
    requestedReply=restorePage=reload=null;
    const divider=dividerFor(next);
    const author=id=>Object.hasOwn(next.names||{},id)?next.names[id]:name(id);
    const rows=displayPosts([next.root,...next.items]),entries=rows.map(item=>{
      const {discussion,app_card,tasks,...post}=item;
      const key=JSON.stringify([post,apps()?!!app_card:app_card?.summary,author(item.member_id),item.reply&&author(item.reply.member_id),
        !!next.root.held,!!next.group?.status?.restore_required]);
      if(previous.has(key)){
        const saved=previous.get(key);
        if(app_card)apps()?.updateCard(saved,app_card);
        return saved;
      }
      const article=renderPost(item,next,log,files);
      article.key=key;
      if(item.id===root)article.classList.add("discussion-root");
      return article;
    });
    entries.splice(1,0,divider);
    for(const old of [...log.children])if(!entries.includes(old)){
      if(old.contains(document.activeElement))log.focus({preventScroll:true});
      for(const file of old.querySelectorAll(".chat-file"))file.release();
      old.remove();
    }
    entries.forEach((entry,i)=>{if(entry!==log.children[i])log.insertBefore(entry,log.children[i]||null);});
    decorate(log,rows);page=next;readAt=Date.now();controls();
    if(focus){
      const target=messageAt(log,focus);
      if(target)focusMessage(target,follow);
      else status.textContent="This reply is no longer available.";
    }else if(end&&(!restore||!log.contains(document.activeElement)))log.scrollTop=log.scrollHeight;
    else if(restore)restore();
    else log.scrollTop=0;
    edited?.();
    seen();
  }
  function unavailable(transient){
    // Retain only the reading position and the requested reply across
    // transport failures. Retire both on a refusal or scope change.
    if(!transient)requestedReply=restorePage=null;
    else if(page)restorePage=rememberReader();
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
      requestedReply=focus?{id:focus,follow:true}:null;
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
  function open(id,focus,info,audience=group){
    if(root&&root!==id&&!canLeave())return;
    group=audience;
    if(!root||id!==root){
      text("thread-edit-status","");
      suspend();input.value="";clearNotice();mentions.clear();pending=reviewed=cursor=null;root=id;
    }
    show();log.focus({preventScroll:true});
    load(focus&&info?.latest!==focus?focus+1:null,focus||null);
  }
  input.onbeforeinput=e=>mentions.before(e);
  input.oninput=()=>{
    mentions.update();reviewed=input.value?reviewed??rememberAudience(group):null;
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
      if(!validate(input.value,msg=>{notice=msg;controls();input.focus();}))return;
      const selected=mentions.selected(msg=>{notice=msg;controls();input.focus();});
      if(selected===null)return;
      clearNotice();
      pending={body:input.value,...(selected.length?{mentions:selected}:{}),reply_to:root,group_id:group.id,revision:reviewed.revision,version:version(),request_id:crypto.randomUUID()};
    }
    // A lost response may follow a commit. Only an explicit retry can
    // replay that exact request, even when the channel has since changed.
    const sent=pending;
    let saved;
    sending=true;controls();
    try{
      saved=await api("group-message",sent);
    }catch(error){
      if(pending!==sent)return;
      sending=false;
      // Studio checks the exact receipt before returning a channel conflict.
      // An access or transport refusal can precede that lookup.
      if(error.status===409||!retry&&error.status>=400&&error.status<500&&error.status!==408){
        pending=null;notice=error.message;
      }
      controls();settled();
      if(error.status===409){
        if(error.code==="thread_unavailable")input.focus();
        changed();
      }
      return;
    }
    if(sent!==pending)return;
    pending=reviewed=null;sending=false;input.value="";mentions.clear();fit();
    receipt.event=saved.event_id;notice=receipt;controls();settled();
    if(!cursor&&page?.items.some(item=>item.id===saved.event_id)){
      if(!log.contains(document.activeElement))log.scrollTop=log.scrollHeight;
    }else load(null,null,true);
    posted();
  };
  log.onscroll=seen;
  return {
    open,suspend,reset,canLeave,hasDraft,busy:()=>sending,uncertain:()=>!!pending&&!sending,log,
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
    appTarget(){
      if(!current()||!page||page.root.id!==root||!group||page.group.revision!==group.revision)return null;
      return {destination:{thread:thread(),root},label:"Thread in #"+group.title,
        revision:group.revision,readOnly:!ready()||archived()||!!page.root.held||!hasRecipients()};
    },
    trigger(){
      const link=$("messages").querySelector('button[data-root="'+root+'"]');
      return link?.matches(".thread-open")?link.closest("article").querySelector(".message-more"):link;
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

function standingReport(data,name,assigned,openTask,openRepair,before,page){
  const box=document.createDocumentFragment(),{work,assessment,reputation,credits,advances,reassessment}=data;
  const line=(...items)=>{
    const row=node("div"),detail=node("small");
    detail.append(...items);row.append(detail);box.append(row);
  };
  if(Number.isSafeInteger(data.joined_at)&&data.joined_at>0)line("Joined · ",time(data.joined_at,data.as_of));
  if(work){
    const reviewed=[work.approved&&work.approved+" approved",work.changes&&work.changes+" changes requested",
      work.awaiting&&work.awaiting+" awaiting review"].filter(Boolean);
    if(reviewed.length)line(reviewed.join(" · "));
    if(work.latest){
      const {key,title,outcome,reviewer,at}=work.latest;
      const review=button(null,()=>openTask(key));
      review.dataset.key=key;
      if(key!==assigned)review.append(title,node("br"));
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
  if(assessment){
    const decision={advance:"Advancement",continue:"Continue",support:"Support",escalate:"Escalated",waiting:"Waiting"};
    line("Last manager review · "+decision[assessment.outcome]+" · "+memberDisplayName(name(assessment.manager))+" · ",time(assessment.at,data.as_of));
  }
  if(advances)line(count(advances,"verified advancement"));
  if(reassessment)line(reassessment+" awaiting reassessment");
  if(reputation||credits)line("Prior workflow · "+count(reputation,"verified adopter")+" · "+count(credits,"workflow credit"));
  if(data.withdrawn_uses)line(count(data.withdrawn_uses,"workflow use")+" withdrawn");
  for(const item of data.calculation_repairs||[]){
    const review=button(repairLabel(item),()=>openRepair(item),"task-action repair-link");
    review.dataset.key="repair:"+item.work;
    review.dataset.scope=repairScope(item,data.version);
    box.append(review);
  }
  function navigate(caption,cursor){
    const action=button(caption,()=>page(cursor),"task-action repair-link");
    action.dataset.key="repairs:"+cursor;
    box.append(action);
  }
  if(data.repair_before)navigate("Older calculations",data.repair_before);
  if(before)navigate("Latest calculations",null);
  if(!box.childElementCount)line("No current reviews or verified reuse.");
  return box;
}

// One explicit owner retirement request, with an exact retry after a lost
// response even if the member has disappeared from the current roster.
export function memberRetirement({api,session,actor,name,ready,change,reauth}){
  const control=$("member-retire"),profile=$("member-retirement");
  const global=$("retirement-recovery"),note=$("member-retirement-note"),summary=$("retirement-recovery-note");
  const checks=[$("member-retirement-check"),$("retirement-recovery-check")];
  const dismisses=[$("member-retirement-dismiss"),$("retirement-recovery-dismiss")];
  const reason="Owner ended this workspace assignment.",storageKey="studio.member-retirement.pending.v1";
  let offer=null,ownerKey=null,pending=null,posting=null,result="",needsAuth=false;
  const owner=()=>{const u=session();return u?.role==="owner"&&Date.now()<u.expires_at*1000?u:null;};
  const label=id=>name(id)||id;
  const validOffer=(value,id)=>value&&value.member_id===id&&typeof value.batch==="string"&&
    Number.isSafeInteger(value.version)&&value.version>=0&&Number.isSafeInteger(value.reports)&&value.reports>=0&&
    typeof value.placement==="string"&&/^[a-f0-9]{64}$/.test(value.placement);
  function write(){
    try{
      if(pending&&ownerKey)sessionStorage.setItem(storageKey,JSON.stringify({owner:ownerKey,body:pending}));
      else sessionStorage.removeItem(storageKey);
    }catch{} // The original receipt remains in memory for this document.
  }
  function readOwner(){
    const user=owner(),key=user?location.origin+"\n"+user.email:null;
    if(!key&&ownerKey===null){pending=posting=null;write();return;}
    if(key===ownerKey)return;
    offer=pending=posting=null;result="";needsAuth=false;ownerKey=key;
    if(!key){write();return;}
    try{
      const saved=JSON.parse(sessionStorage.getItem(storageKey)||"null"),body=saved?.body;
      if(saved?.owner===key&&body?.action==="member_retire"&&body.reason===reason&&
          typeof body.member_id==="string"&&/^[a-z0-9_-]{1,100}$/.test(body.member_id)&&
          typeof body.request_id==="string"&&/^[a-f0-9-]{36}$/.test(body.request_id)&&
          validOffer({...body,reports:0},body.member_id)&&Object.keys(body).length===7)pending=body;
      else write();
    }catch{write();}
  }
  function paint(){
    const user=owner(),current=!!user&&validOffer(offer,actor());
    const blocked=current&&offer.reports>0;
    profile.hidden=!user||!(current||pending||result);
    global.hidden=!user||$("detail").open||!(pending||result);
    control.hidden=!current||!!pending;
    control.disabled=!!blocked||!ready()||!!posting;
    const message=!user?"":pending?
      (posting?"Checking retirement of "+label(pending.member_id)+"…":
      needsAuth?"Confirm your sign-in to check the original retirement request.":
      "Retirement of "+label(pending.member_id)+" is unconfirmed. Check the original request."):
      blocked?"Reassign "+offer.reports+" direct "+(offer.reports===1?"report":"reports")+" before retiring this member.":result;
    if(note.textContent!==message)note.textContent=message;
    if(summary.textContent!==message)summary.textContent=message;
    for(const check of checks){
      check.hidden=!pending;check.disabled=!!posting||!ready();
      const caption=needsAuth?"Confirm sign-in":"Check retirement";
      if(check.textContent!==caption)check.textContent=caption;
    }
    for(const dismiss of dismisses)dismiss.hidden=!!pending||!result;
  }
  function setOffer(value,id){
    readOwner();offer=validOffer(value,id)&&id===actor()?value:null;paint();
  }
  function clearOffer(){offer=null;paint();}
  async function post(button){
    if(!pending||posting||!owner()||!ready())return;
    if(needsAuth||Date.now()>=owner().fresh_until*1000){
      needsAuth=true;paint();reauth(pending.member_id);return;
    }
    const body=pending,owned=document.activeElement===button,key=ownerKey,email=owner().email;
    // Late work belongs to this exact owner and request, even if the
    // account or document has been cleared before the response arrives.
    const sameOwner=()=>ownerKey===key&&owner()?.email===email;
    const owns=()=>sameOwner()&&posting===body;
    const current=()=>owns()&&pending===body;
    let finished=false;
    posting=body;result="";paint();
    const status=button===checks[1]?summary:note;
    if(owned){status.tabIndex=-1;status.focus({preventScroll:true});}
    await change(async()=>{
      try{
        const receipt=await api("assembly",body);
        if(!current())return;
        if(receipt?.state!=="retired"||receipt.member!==body.member_id||
           !Number.isSafeInteger(receipt.version)||receipt.version<=body.version)throw Error();
        pending=null;offer=null;needsAuth=false;result="Retired from workspace: "+label(body.member_id)+".";
        write();
      }catch(error){
        if(!current())return;
        if(error.status===428)needsAuth=true;
        else if([400,403,409].includes(error.status)){
          pending=null;offer=null;needsAuth=false;result=error.message||"Retirement was refused. Review the current placement.";
          write();
        }
        // No confirmation is not a refusal. Preserve the original body.
      }finally{
        if(owns()){posting=null;finished=true;paint();}
      }
    });
    if(!finished||!sameOwner()||posting||pending&&pending!==body)return;
    paint();
    if(document.activeElement===status){
      const target=pending?(status===summary?checks[1]:checks[0]):(status===summary?dismisses[1]:dismisses[0]);
      if(!target.hidden&&!target.disabled){
        target.focus({preventScroll:true});
        if(!elementPlacement(target)?.full)target.scrollIntoView({block:"nearest"});
      }
    }
  }
  control.onclick=()=>{
    readOwner();
    const id=actor(),user=owner(),target=offer;
    if(!user||pending||posting||!ready()||!validOffer(target,id)||target.reports)return;
    if(Date.now()>=user.fresh_until*1000){reauth(id);return;}
    if(!confirm("Retire "+label(id)+" from this workspace? Their current Studio access ends. Their private worker data and historical receipts stay with their original identity. No replacement is created."))return;
    if(actor()!==id||offer!==target||!ready())return;
    pending={action:"member_retire",member_id:id,batch:target.batch,version:target.version,
      placement:target.placement,request_id:crypto.randomUUID(),reason};
    write();post(control);
  };
  for(const check of checks)check.onclick=()=>post(check);
  for(const button of [control,...checks])button.onkeydown=e=>{if(e.key==="Enter"&&e.repeat)e.preventDefault();};
  for(const dismiss of dismisses)dismiss.onclick=()=>{
    const focus=document.activeElement===dismiss;
    result="";paint();
    if(focus){
      const available=el=>el&&!el.disabled&&el.getClientRects().length;
      const launcher=$("workspace-work"),back=$("work-back"),tab=$("team-work");
      const team=document.body.classList.contains("team-overview");
      const local=team&&available(tab)&&elementPlacement(tab)?.visible?tab:null;
      const nav=document.querySelector("#nav [aria-current=page]");
      const preferred=$("detail").open?[$("profile-toggle"),$("close")]:
        available(back)?[back,nav,launcher]:team?[local,nav,launcher]:[launcher,nav];
      const target=preferred.find(available);
      if(target){target.focus({preventScroll:true});if(!elementPlacement(target)?.full)target.scrollIntoView({block:"nearest",behavior:"instant"});}
    }
  };
  // The temporary recovery belongs to the workspace, not behind an open dialog.
  new MutationObserver(paint).observe($("detail"),{attributeFilter:["open"]});
  return {offer:setOffer,clearOffer,sync(){readOwner();paint();},clear(preserve=false){
    if(!preserve){pending=null;write();}
    offer=null;result="";needsAuth=false;posting=null;ownerKey=null;
    note.textContent=summary.textContent="";
    profile.hidden=global.hidden=true;
  }};
}

export function conversationTools({api,name,recipientLabels,rememberAudience,thread,session,openChat,changed,posted=changed,settled,resize,clearInspection,retirement,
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
  let pendingReview,repair,nextReview=0,saved,repairBefore=null;
  // Memory only. The profile, account and session teardown paths discard it.
  function closeReview(temporary){
    if(!temporary)saved=null;
    else if(repair)saved=repair.draft();
    repair?.close();repair=null;
  }
  function clearStanding(temporary=false){
    pendingReview?.abort();pendingReview=null;nextReview=0;
    closeReview(temporary);
    if(!temporary)repairBefore=null;
    standing.hidden=true;standing.replaceChildren();retirement?.clearOffer();
  }
  function showStanding(report){
    const title=node("h3","","Reviews and credit");
    title.tabIndex=-1;
    const next=document.createDocumentFragment();
    next.append(title);
    if(saved)next.append(node("small","","Calculation #"+saved.work+
      (saved.pending?" · Check unconfirmed":" · Draft kept")));
    next.append(report);
    // An unchanged read must not disturb a selection or a focused task.
    if(next.children.length===standing.children.length&&
        [...next.children].every((el,i)=>el.isEqualNode(standing.children[i])))return;
    const focus=standing.contains(document.activeElement)?document.activeElement:null;
    const top=targets.profile.scrollTop;
    standing.replaceChildren(next);
    if(focus){
      const same=focus.tagName==="BUTTON"&&Array.from(standing.querySelectorAll("button"))
        .find(action=>action.dataset.key===focus.dataset.key);
      (same||title).focus({preventScroll:true});
    }
    targets.profile.scrollTop=top;
  }
  async function loadStanding(actor,background=false,before=repairBefore){
    const active=()=>actor&&inside()&&session().standing===true&&panel==="profile"&&person===actor;
    if(!active())return clearStanding();
    repairBefore=before;
    pendingReview?.abort();
    const cycle=pendingReview=new AbortController();
    const valid=()=>pendingReview===cycle&&active();
    if(!background||standing.hidden)showStanding(showProgress(node("small"),"Checking…","Still checking…"));
    standing.hidden=false;
    try{
      const data=await api("member-standing",null,query({member:actor,before}),false,cycle.signal);
      if(!valid())return;
      if(data.member!==actor){closeReview(false);throw Error();}
      retirement?.offer(data.retirement,actor);
      // New calculations may have pushed the active review onto an older page.
      const target=repair?.work||saved?.work;
      if(target&&target<data.repair_before&&before!==target+1)return loadStanding(actor,true,target+1);
      if(saved&&!data.calculation_repairs?.some(row=>repairScope(row,data.version)===saved.scope))saved=null;
      repair?.update(data);
      showStanding(standingReport(data,name,assignment?.(actor)?.key,
        key=>{if(active())setPanel("work",key);},item=>{
          if(!active()||repair)return;
          const resume=saved?.work===item.work?saved:null;
          if(resume)saved=null;
          const review=repair=reviewRepair({api,item,version:data.version,active,saved:resume,
            refresh:()=>loadStanding(actor,true),closed:unconfirmed=>{
              if(repair!==review)return;
              if(unconfirmed)saved=unconfirmed;
              repair=null;
              // A refreshed result may have replaced the button that opened this dialog.
              if(active()&&(document.activeElement===document.body||document.activeElement===modal)){
                const trigger=standing.querySelector('[data-key="repair:'+item.work+'"]');
                (trigger||standing.querySelector("h3"))?.focus({preventScroll:true});
              }
            }});
        },before,cursor=>{
          if(!active()||repair)return;
          saved=null;loadStanding(actor,false,cursor);
        }));
    }catch(error){
      if(valid()){
        closeReview(!error.status||error.status>=500||error.status===429);
        retirement?.clearOffer();
        showStanding(button("Retry reviews",()=>loadStanding(actor)));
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
  const {syncSize,restoreDock}=sizeChat({resize});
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
  function setPanel(next,item="",message=null,member=person,back=null,source=null){
    const prior=panel,log=$("messages");
    let trigger=prior==="discussion"?discussion.trigger():tabs[prior];
    if(!next&&prior==="work"&&workOrigin){
      trigger=Array.from(log.querySelectorAll("[data-work-trigger]")).find(b=>b.dataset.workTrigger===workOrigin)||trigger;
    }
    if(next!==panel){
      if(panel==="knowledge")undock();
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
      work.reset();gallery.reset();
      if(panel==="profile"){clearInspection();clearStanding();}
    }
    workOrigin=next==="work"&&log.contains(document.activeElement)?document.activeElement.dataset.workTrigger:null;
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
    if(panel==="profile")loadStanding(person);
    if(panel==="work")work.show(member,item,message,back);
    if(panel==="shared"){gallery.open(identity);mediaRefresh=Date.now();}
    const launcher=$("chat-tools");
    if((panel==="work"||panel==="shared")&&document.activeElement===launcher)
      $("side-close").focus({preventScroll:true});
    if(!panel&&launcher.clientWidth&&$("chat-actions").contains(trigger))trigger=launcher;
    // Knowledge returns to its opener, or the composer after a citation.
    if(!panel&&prior&&prior!=="knowledge"){
      const target=trigger||log.querySelector(".read-retry button")||$("draft");
      // A linked reply can open the thread before its channel summary
      // has ever been in view. Reveal only a clipped return target.
      if(log.contains(target)&&!elementPlacement(target)?.full)
        target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
      target.focus({preventScroll:true});
    }
  }
  const expand=$("expand-chat");
  function maximize(active){
    reposition(()=>{
      if(!active)restoreDock();
      modal.classList.toggle("maximized",active);
      syncSize();
    });
  }
  expand.onclick=()=>maximize(expand.getAttribute("aria-pressed")!=="true");
  function closePanel(){
    if(threadTask)discussion.resume();
    else setPanel("");
  }
  $("side-close").onclick=closePanel;
  for(const [key,trigger] of Object.entries(tabs))trigger.onclick=()=>{
    if(modal.classList.contains("view-only"))return;
    if(panel===key)closePanel();else setPanel(key);
  };
  $("profile-work").onkeydown=preventRepeatedActivation;
  $("profile-work").onclick=()=>setPanel("work",assignment?.(person)?.key||"");
  function reset(keepSize=false){
    undock();
    work.reset();gallery.reset();discussion.reset();
    if(panel==="profile"){clearInspection();clearStanding();}
    panel=identity=person=modal.dataset.side="";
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
  function decoratePosts(container,items){
    // Keep the existing article and its players while adding task references.
    const rows=new Map(items.map(m=>[String(m.id),m]));
    for(const article of container.querySelectorAll("article[data-message]")){
      const row=rows.get(article.dataset.message);
      if(!row||row.held||row.simulated)continue;
      if(!article.querySelector(".link-to-task")){
        const b=button("Link to task…",()=>postTask(article.querySelector(".message-more"),"",
          {thread:identity,id:revision(row)?.current||row.id}),"link-to-task");
        messageAction(article,b,"m9 15 6-6m-5-1 3-3a4.24 4.24 0 0 1 6 6l-3 3m-2 2-3 3a4.24 4.24 0 1 1-6-6l3-3");
        article.querySelector(".message-more").dataset.workTrigger=String(row.id);
      }
      // Links change independently of the source. Keep the open menu, media
      // and any focused task in place while refreshing the links alone.
      const links=new Map([...article.querySelectorAll(":scope > .linked-task")].map(chip=>[chip.dataset.workTrigger,chip]));
      if(!links.size&&!row.tasks?.length)continue;
      const active=document.activeElement;
      let next=null;
      for(const ref of (row.tasks||[]).slice().reverse()){
        const key=row.id+":"+ref.key;
        const chip=links.get(key)||button(ref.title,()=>postTask(chip,ref.key),"linked-task");
        links.delete(key);
        chip.dataset.workTrigger=key;
        if(chip.textContent!==ref.title)chip.textContent=ref.title;
        chip.title="Open task · "+ref.title;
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
  function updateSide(list){
    discussion.update(list);
    if(panel==="work")work.refresh();
    if(panel==="shared"&&Date.now()-mediaRefresh>12000){mediaRefresh=Date.now();gallery.refresh();}
  }
  function hide(temporary=false){
    clearStanding(temporary&&session()?.standing===true&&panel==="profile");
    clearTimeout(expires);board.reset();opening=null;
    directory.open=false;directory.hidden=true;all.reset();
    if(panel==="discussion")discussion.suspend(temporary);
    if(threadTask)work.suspend();
    else if(panel==="shared"||panel==="work")setPanel("");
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
      if(directory.hidden||all.linking())return false;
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
    workContactFocus:all.contactFocus,restoreWorkContact:all.restoreContact,watchWorkContacts:all.watchContacts,
    reset,begin,decoratePosts,updateSide,hide,openTask,hasDraft:discussion.hasDraft,busy:discussion.busy,uncertain:discussion.uncertain,
    tasks(item=""){setPanel("work",item,null,item?person:"");},
    board(restart){
      if(restart||!$("rail-board").hasChildNodes())board.show();
      else board.refresh();
    },
    clearBoard:board.reset,
    discussion:discussion.open,reading:()=>panel==="discussion"?discussion.log:null,
    appThread:discussion.appTarget,historyChanged:discussion.historyChanged,historyUnavailable:discussion.historyUnavailable,
    removed(event,id){gallery.removed(event,id);discussion.removed(event,id);},
    focusReply(list,id){
      const info=list.group&&list.items.find(item=>item.id===id)?.discussion;
      if(!info||info.root===id)return false;
      discussion.open(info.root,id,info,list.group);return true;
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
        if(session().standing!==true)clearStanding();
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
