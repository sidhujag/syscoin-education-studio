// One current projection. The owner task reader and decision prompt retain
// authority over exact evidence, conversations and any subsequent action.
import {$,button,countLabel,departmentName,departmentKeyMark,evidenceLabels,operatorGroupEvidence,elementPlacement, watchFreshTabLanding,identitySuffixes,line,localTimestamp,memberDisplayName,node,pathIcon,showProgress,taskLabel,visibleName,watchReaderScroll} from "./ui.js";

const lanes={
  ready:["Ready","M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0Z"],
  working:["Working","M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 6v6l4 2"],
  attention:["Needs attention","M10.3 4a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3ZM12 9v5m0 3v.1"],
  review:["In review","M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Zm13 0a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z"],
  done:["Done today","M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM8 12l3 3 5-6"],
};
const toolGroups={tool_reviews:"in review",approved_tools:"approved"};
const reviewNote="Managers review each version locally and sign their findings. The coordinator gives final approval.";
const usageNote="Agents use approved versions locally with their existing permissions.";
const toolNotes={tool_reviews:reviewNote,approved_tools:usageNote,
  about:"Agents share code as tools and instructions as skills. "+reviewNote+" "+usageNote};
function toolVersion(key){
  const match=typeof key==="string"&&/^peer:([1-9]\d{0,15}):([1-9]\d{0,15})$/.exec(key);
  return match&&Number.isSafeInteger(Number(match[1]))?Number(match[2]):0;
}
const groups=[...Object.keys(lanes),"decisions",...Object.keys(toolGroups)];
const groupFor=(overview,key)=>lanes[key]?overview.lanes.find(g=>g.id===key):overview[key];
const unassigned="M15 8a3 3 0 1 1-6 0 3 3 0 1 1 6 0ZM5 20a7 7 0 0 1 14 0";
const localDay=now=>{
  // Advance the civil date. A DST change makes adding 24 hours incorrect.
  const date=new Date(now*1000);
  date.setHours(0,0,0,0);
  const start=date.getTime()/1000;
  date.setDate(date.getDate()+1);
  // A skipped midnight can normalize the opening hour to 01:00.
  // Establish the next date’s own midnight, not that inherited hour.
  date.setHours(0,0,0,0);
  return "&start="+start+"&end="+date.getTime()/1000;
};
// Angle brackets are reserved by the department name validator. Mark the
// root and visually normalized raw keys consistently across owner changes;
// ordinary authored names only need exact marks when their labels collide.
function departmentTitles(sectors){
  if(sectors.length<2)return sectors.map(departmentName);
  const root=departmentName("studio")+" <studio>";
  const authored=sectors.filter(id=>id!=="studio").sort().map(id=>({id}));
  const label=(item,mark)=>mark?item.id+" "+mark:item.id;
  const exact=item=>departmentKeyMark(item.id);
  const initial=new Map(authored.filter(item=>visibleName(item.id)!==item.id).map(item=>[item.id,exact(item)]));
  const marks=identitySuffixes(authored,item=>item.id,exact,{
    initial,reserved:sectors.includes("studio")?[["studio",root]]:[],
    labels:(item,mark)=>[label(item,mark)]
  });
  return sectors.map(id=>id==="studio"?root:label({id},marks.get(id)));
}
// Board captions share the same printable fallback and shaping as names.
// Keep the full authored key in the title when only the paint changes.
function departmentCaption(key){
  const title=departmentName(key)||"";
  if(!title)return {text:"",title};
  // Start the compact label at the first visible character. A leading
  // run of blank cells could otherwise consume the entire line.
  let start=0;
  for(const char of title){
    if(visibleName(char))return {text:memberDisplayName(title.slice(start)),title};
    start+=char.length;
  }
  const text=departmentKeyMark(key);
  return {text,title:line("Department",text),blank:true};
}
// Reserve the current contact labels on this board. A new response can
// include names for members the local roster has not received yet.
function boardLabels(names,person,contact){
  const ids=Object.keys(names);
  const pending=ids.filter(id=>typeof names[id]==="string"&&!person(id)).map(id=>({id,name:names[id]}));
  if(!pending.length)return names;
  const reserved=[];
  for(const id of ids){
    const member=person(id);
    if(member)reserved.push([id,contact(member,true)]);
  }
  const marks=identitySuffixes(pending,p=>p.name,p=>p.id,{reserved});
  if(!marks.size)return names;
  const labels={...names};
  for(const [id,mark] of marks)labels[id]=line(visibleName(names[id])&&names[id],mark);
  return labels;
}
function boardMemberName(names,id){
  const name=Object.hasOwn(names,id)&&names[id];
  return typeof name==="string"?name:"Former member";
}
function copy(tag,cls,value){
  const el=node(tag,cls,value);el.dir="auto";return el;
}
function showWhen(el,at,elapsed,label="Updated",explicit=false){
  const age=elapsed(at);
  const description=label+" "+(age==="Just now"?"just now":age);
  el.textContent=explicit?description:age;
  el.ariaLabel=description;
  if(at){
    el.dateTime=new Date(at*1000).toISOString();
    el.title=label+" "+localTimestamp(at);
  }
  return el;
}
function reason(item,name){
  const {state,blocker,next_action:next,update,reviewer,reporter,assignees}=item;
  const by=reporter&&(assignees.length>1||!assignees.includes(reporter))?name(reporter)+" · ":"";
  if(state==="paused")return "Work paused.";
  if(state==="contested")return "Evidence disputed. Review the submission.";
  if(state==="needs_assignment")return blocker?line("Needs a new lead and a decision",blocker):"Needs a new lead.";
  if(state==="needs_decision")return line("Decision needed",blocker||next);
  if(state==="blocked")return by+(blocker||next||update||"Waiting for help.");
  if(state==="help_requested")return by+line("Help requested",item.help_when||next||update);
  if(state==="changes"||state==="revise")return line("Changes requested"+(reporter?" by "+name(reporter):""),update);
  if(state==="question")return line("Needs clarification"+(reporter?" from "+name(reporter):""),update);
  if(reviewer)return reviewer==="owner"?"Waiting for your review.":"Waiting for "+name(reviewer)+" to review.";
  if(state==="accepted"&&!item.closed)return "Accepted. No update yet.";
  if(state==="claimed")return "Claimed. No update yet.";
  if(state==="approved")return "Contribution approved. Task still open.";
  if(state==="submitted")return "Submitted for review.";
  if(state==="offered")return "Awaiting acceptance.";
  if(update||next)return by+(update||next);
  if(state==="open")return assignees.length?"No update yet.":"Open for someone to take.";
  if(state==="working")return "Progress reported.";
  return taskLabel(state);
}

export function teamBoard({api,visible,now,person,avatar,contact,elapsed,task,decision,evidence}){
  const root=$("team-board"),status=$("board-status"),questions=$("board-questions"),columns=$("board-lanes");
  const catalog=$("board-tools");
  let latest,day,flight,again=false,showQuestions=false,questionPage=0,openTools=null,toolPage=0;
  // Keep the last successful pages separate from the reader's next turn.
  // A failed poll may replace Retry without changing its destination.
  const pages=new Map();
  let pendingTurn=null;
  function resetPages(){
    pages.clear();pendingTurn=null;
  }
  const focused=()=>root.contains(document.activeElement)?document.activeElement:null;
  const focusedAction=()=>document.activeElement?.closest("#team-all button,#workspace-work,#work-back");
  const motion=watchReaderScroll({events:document,scrollEvents:window,focused:()=>focused()||focusedAction(),
    position:()=>scrollY,limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight)});
  // Keep keyboard and screen-reader order in step with the visual order
  // when a window narrows, including while a task is open.
  const stacked=matchMedia("(max-width:819px)");
  let vertical=stacked.matches,reading,carried,focusVisit=0,replacing=null;
  function remember(){
    const el=focused();
    if(!el){reading=null;return;}
    // A reader can scroll past the last card of the focused lane.
    // Remember the other lanes too, before stacking changes their order.
    const lane=el.closest("#board-lanes [data-lane]")||root,rows=[],others=[],y=scrollY;
    for(const item of root.querySelectorAll(".team-card,.board-decision")){
      if(item===el)continue;
      const r=item.getBoundingClientRect();
      if(!r.height||!r.width)continue;
      const group=lane.contains(item)?rows:others;
      group.push({item,top:r.top+y,bottom:r.bottom+y});
    }
    const rect=el.getBoundingClientRect();
    reading={id:focusMarker(el),width:innerWidth,height:innerHeight,rows,others,
      top:rect.top+y,bottom:rect.bottom+y};
    rememberLayout();
  }
  root.addEventListener("focusin",remember);
  root.addEventListener("focusout",event=>{
    if(event.target!==replacing)focusVisit++;
    reading=carried=null;
  });
  function rememberLayout(){
    // The browser can scroll the new layout before dispatching resize.
    if(reading?.width!==innerWidth||reading.height!==innerHeight)return;
    const el=focused();
    const moved=el===carried||motion.focused();
    if(moved)reading.position=scrollY;
    // A focused card can fill the whole screen at enlarged text sizes.
    // Keep it in view across reflow until the reader scrolls elsewhere.
    reading.visible=el&&!moved&&elementPlacement(el)?.visible;
  }
  // Record the same document scroll as watchReaderScroll, before another
  // listener can change the layout. Ignore nested readers.
  window.addEventListener("scroll",event=>{
    if(event.target===document)rememberLayout();
  },{capture:true,passive:true});
  // A passive wheel can arrive after the compositor has moved the page.
  document.addEventListener("wheel",rememberLayout,{capture:true,passive:true});
  window.addEventListener("scrollend",rememberLayout,{passive:true});
  // Native Tab can center a card larger than the viewport and hide its
  // exact task title. Follow only the new keyboard landing; a subsequent
  // wheel, pointer or different focus keeps its own reading position.
  watchFreshTabLanding(document,{start:event=>visible()&&!event.target.closest?.("dialog"),current:visible,
    within:target=>root.contains(target),accept:target=>target.matches(".team-card:focus-visible")&&root.contains(target)},target=>{
    const title=target.querySelector(":scope > .team-objective"),place=elementPlacement(target);
    if(!title||!place||place.rect.height<=place.clip.bottom-place.clip.top)return;
    const range=new Range();range.selectNodeContents(title);
    const first=[...range.getClientRects()].find(box=>box.width>0&&box.height>0);
    if(!first||first.top>=place.clip.top&&first.bottom<=place.clip.bottom)return;
    title.scrollIntoView({block:title.getBoundingClientRect().height<=place.clip.bottom-place.clip.top?"center":"start",
      inline:"nearest",behavior:"instant"});
    rememberLayout();
  });
  // Native Tab can reveal the target after focusin but defer the scroll
  // event until the next layout. Record the result while it is still current.
  root.addEventListener("keyup",event=>{if(event.key==="Tab")rememberLayout();});
  function align(el,top){
    const delta=el.getBoundingClientRect().top-top;
    // Reflow can align twice as the lanes stack. Avoid compounding fractional scroll truncation.
    if(Math.abs(delta)>.5)scrollBy({top:Math.round(delta),behavior:"instant"});
  }
  // These controls survive both the route snapshot and the later board
  // redraw. Follow a fully visible action only while its reader stays put.
  function retainAction(previouslyVisible=null){
    const el=focusedAction();
    if(!el||motion.snapshot()===el)return;
    const before=elementPlacement(el);
    if(before?.full)return ()=>{
      if(focusedAction()===el&&el.getClientRects().length)align(el,before.rect.top);
    };
    // An exact History launcher can be clipped by the new viewport before
    // its breakpoint moves it. Reuse this reader's existing motion guard.
    if(previouslyVisible===el)return ()=>{
      if(focusedAction()===el&&el.getClientRects().length&&!elementPlacement(el)?.full)
        el.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    };
  }
  function reflow(){
    // A wheel can move the page before the old layout reports scrolling.
    const before=motion.focused()||carried?null:reading;
    let anchor;
    if(!before&&reading&&reading.width!==innerWidth){
      const y=reading.position??scrollY;
      const visibleRow=rows=>rows.find(r=>r.top>=y&&r.bottom<=y+reading.height&&r.top<y+innerHeight)||
        rows.find(r=>r.top<=y&&r.bottom>y);
      const above=reading.bottom<=y,below=reading.top>=y+reading.height;
      // In a grid, an unrelated lane should not move a reader who has
      // returned to the focused row. Follow it only after scrolling away.
      const row=visibleRow(reading.rows)??(stacked.matches||above||below?visibleRow(reading.others):null);
      if(row?.item.isConnected)anchor={key:marker(row.item),top:row.top-y,above,below};
      // If no prior row is available, restore the raw starting position
      // before draw's ordinary visible-row alignment.
      // Do not overwrite that later reader anchor with the old offset.
      else if(y!==scrollY)scrollTo({top:y,behavior:"instant"});
    }
    if(vertical!==stacked.matches){vertical=stacked.matches;draw();}
    if(anchor){
      // Stacking lanes can replace or move the old card. Restore the same
      // reading row in the final layout, before sampling its new geometry.
      const row=anchor.key&&[...root.querySelectorAll(".team-card,.board-decision")].find(item=>marker(item)===anchor.key);
      if(row){
        let top=anchor.top;
        // When lanes come alongside each other, rows can now share space
        // with the control left behind. Stop short of revealing it again.
        const focus=focused();
        if(!vertical&&focus&&(anchor.above||anchor.below)){
          const rect=focus.getBoundingClientRect(),start=row.getBoundingClientRect().top;
          if(anchor.above)top=Math.min(top,start-Math.ceil(rect.bottom));
          if(anchor.below)top=Math.max(top,start-Math.floor(rect.top-innerHeight));
        }
        align(row,top);
      }
    }
    const current=document.activeElement;
    if(before?.visible&&root.contains(current)&&focusMarker(current)===before.id&&!elementPlacement(current)?.full)
      current.scrollIntoView({block:"nearest",behavior:"instant"});
    remember();
  }
  window.addEventListener("resize",reflow);
  // WebKit may notify the new breakpoint after the window resize.
  stacked.addEventListener("change",reflow);
  // Display only one continuation per lane at a time. Even a very large
  // workspace has a bounded overview, keyboard order and refresh cost.
  function cancel(){
    flight?.abort();flight=null;again=false;
    root.removeAttribute("aria-busy");
  }
  function clear(){
    cancel();resetPages();latest=day=openTools=null;showQuestions=false;
    motion.reset();reading=carried=null;
    for(const target of [columns,catalog,questions,status])target.replaceChildren();
    status.hidden=true;
    root.removeAttribute("aria-busy");
    $("board-times").hidden=true;
  }
  function action(label,run,style){
    // A pointer activation needn't focus the button. Give the user's turn
    // a real focus origin and ignore a repeated click during its own read.
    let pending;
    const b=button(label,()=>{
      if(!root.contains(b)||!visible()||document.hidden||flight&&flight===pending)return;
      b.focus({preventScroll:true});
      const prior=flight;
      run();
      if(flight!==prior)pending=flight;
    },style);
    return b;
  }
  function card(item,names){
    const who=id=>person(id)?contact(person(id),true):boardMemberName(names,id);
    const assigned=item.assignees.filter(Boolean);
    const owners=assigned.map(who),total=item.assignee_count??owners.length;
    const members=assigned.map(person),people=members.filter(Boolean);
    const place=assigned.length?people:[person(item.creator)].filter(Boolean);
    const sectors=[...new Set(place.map(p=>p.sector).filter(Boolean))];
    const departments=total>owners.length?item.department_count:sectors.length;
    const single=departments===1?departmentCaption(sectors[0]):null;
    const location=departments>1?departments+" departments":single?.text||"";
    const b=action("",()=>task(item.key,b),"team-card");
    b.dataset.taskKey=item.key;b.setAttribute("aria-haspopup","dialog");
    const title=copy("strong","team-objective",item.title);
    const note=copy("span","team-progress",reason(item,id=>memberDisplayName(who(id))));
    title.title=title.textContent;note.title=note.textContent;
    const summary=node("span","team-update");
    summary.append(note);
    // An unrelated update from another contributor can be much newer than
    // the blocker or report that still describes the task. Show both clocks.
    const distinct=item.reported_at&&item.updated>item.reported_at;
    if(distinct)summary.append(showWhen(node("time","team-reported"),item.reported_at,elapsed,"Reported",true));
    const faces=node("span","team-faces");
    if(!assigned.length)faces.append(pathIcon(unassigned));
    for(const member of people.slice(0,2)){
      const face=avatar(member);
      face.replaceChildren(node("span","team-face-mark",face.textContent));
      faces.append(face);
    }
    const worker=node("span","team-owner");
    const description=owners.join(", ")+(total>owners.length?" and "+(total-owners.length)+" more":"");
    const owner=node("b");
    owner.append(copy("bdi","",memberDisplayName(owners[0]||"Unassigned")));
    if(total>2)owner.append(" +"+(total-1));
    else if(owners.length===2)owner.append(" ",copy("bdi","","& "+memberDisplayName(owners[1])));
    if(description)owner.title=description;
    worker.append(faces,owner);
    const meta=node("span","team-meta");
    if(location){
      const sector=copy("span","team-place",location);
      const completeLocation=single?.title||location;
      if(single?.blank)sector.prepend(node("span","sr","Department · "));
      // Owner identities are already shown on this card. Newlines and @
      // cannot occur within validated names, so each pair stays readable
      // across assignment changes, including literal commas.
      if(total>owners.length)sector.title=completeLocation;
      else if(departments===1)sector.title=(!assigned.length?"Created in ":"")+completeLocation;
      else{
        const labels=departmentTitles(sectors),titles=new Map(sectors.map((key,i)=>[key,labels[i]]));
        const rows=members.flatMap((member,i)=>titles.has(member?.sector)?
          [owners[i]+" @ "+titles.get(member.sector)]:[]);
        sector.title=[...new Set(rows)].join("\n");
      }
      meta.append(sector);
    }
    // Clamped authored text can hide the only difference between two cards.
    // Keep the exact task reference with existing metadata, not a layout scan.
    const stamp=node("span","team-stamp");
    stamp.append(showWhen(node("time","team-updated"),item.updated,elapsed,item.closed?"Completed":"Updated",distinct),
      copy("small","team-task-identity",item.key));
    meta.append(stamp);
    b.append(title,summary,worker,meta);
    return b;
  }
  function question(item,names){
    const lead=person(item.lead_id);
    const label=lead?contact(lead,true):boardMemberName(names,item.lead_id);
    const b=action("",()=>decision(item,()=>{
      if(!visible()||document.activeElement!==document.body)return;
      const same=[...questions.querySelectorAll(".board-decision")].find(el=>
        el.dataset.decisionId===String(item.id)&&el.dataset.revision===String(item.revision));
      const target=same||$("team-work");
      target.focus({preventScroll:true});
      if(!elementPlacement(target)?.full)target.scrollIntoView({block:"nearest",behavior:"instant"});
    }),"board-decision");
    b.dataset.decisionId=item.id;b.dataset.revision=item.revision;b.dataset.lead=item.lead_id;
    // The Board projection pins these exact source fields for the fresh
    // Owner decision read; visible captions alone cannot distinguish them.
    b.dataset.decisionKey=JSON.stringify([item.id,item.revision,item.lead_id,item.title,item.question]);
    b.setAttribute("aria-haspopup","dialog");
    if(lead)b.append(avatar(lead));
    const by=node("span","decision-who");
    const text=node("b"),name=copy("bdi","decision-name",memberDisplayName(label));
    name.title=label;
    text.append(name," needs your decision");
    // The collapsed first question stays compact. When choosing between
    // multiple questions, identify each by its exact decision reference,
    // even if the visible prompt prefix and author are indistinguishable.
    const identity=showQuestions?"Decision #"+item.id:"";
    const department=departmentCaption(lead?.sector);
    const detail=node("span");
    detail.append(showWhen(node("time","decision-updated"),item.updated_at,elapsed));
    if(identity)detail.append(" · ",identity);
    if(department.text){
      const place=copy("bdi","decision-place",department.text);
      place.title=department.title;
      if(department.blank)place.prepend(node("span","sr","Department · "));
      detail.prepend(place," · ");
    }
    by.append(text,detail);
    b.title=line(label,item.title,identity);
    const review=node("span","decision-review","Review");
    review.append(node("span",""," question"),pathIcon("m9 5 7 7-7 7"));
    const prompt=copy("strong","decision-prompt",item.question||item.title);
    prompt.title=prompt.textContent;
    b.append(by,prompt,review);
    return b;
  }
  function toolFocus(key,identity){
    if(!visible())return;
    const target=[...catalog.querySelectorAll("button")].find(b=>marker(b)===identity)||
      catalog.querySelector('[data-board-action="'+key+'-toggle"]')||catalog.querySelector("button")||$("team-work");
    target.focus({preventScroll:true});
    if(!elementPlacement(target)?.full)target.scrollIntoView({block:"nearest",behavior:"instant"});
  }
  function nextStep(item,name){
    const {state,reviewer,reviews_left:left}=item;
    if(state==="approved")return "Approved";
    const step=state==="pending"?"Independent check":left===1?"Final review":"Manager review";
    return reviewer?step+" by "+name(reviewer):step;
  }
  const toolLabel=(item,name)=>line("View details",item.kind==="skill"?"Skill":"Tool",item.title,"v"+item.version,name(item.author));
  function toolRow(key,item,name,mark){
    const row=node("article","board-tool");
    row.dataset.toolKey=item.key;
    const main=node("div","tool-main"),title=node("h3");
    title.append(copy("bdi","",item.title),node("span","","v"+item.version));
    const author=node("span","tool-author");
    const creator=person(item.author);
    if(creator)author.append(avatar(creator));
    author.append(item.kind==="skill"?"Skill by ":"Tool by ",copy("bdi","",name(item.author)));
    main.append(title,author);
    if(mark)main.append(copy("bdi","tool-release-id",mark));
    const facts=node("div","tool-facts");
    const stage=copy("strong","",nextStep(item,name));
    facts.append(stage);
    if(item.state!=="approved"){
      facts.append(node("span","",line(item.state==="checked"&&"Independent check passed",
        item.reviews_left>0&&countLabel(item.reviews_left,"approval")+" left")));
    }else if(item.checks!=null){
      const reputation=item.contested?evidenceLabels.contested:
        item.recommended?(item.uses?"Recommended":"Used by a peer"):null;
      if(reputation)stage.append(node("span",item.contested?"tool-disputed":""," · "+reputation));
      facts.append(node("span","",operatorGroupEvidence(item.checks,item.uses)));
    }
    const identity=key+"-open-"+item.key;
    const b=action("View details",()=>evidence(item.key,()=>toolFocus(key,identity)),"quiet tool-open");
    b.ariaLabel=line(toolLabel(item,name),mark);
    b.dataset.boardAction=identity;b.setAttribute("aria-haspopup","dialog");
    row.append(main,facts,b);
    return row;
  }
  function toggleTools(key){
    // An old page belongs to this opening of the list, even if its
    // response arrives after the user has closed and reopened it.
    if(openTools){
      if(pendingTurn?.key===openTools)pendingTurn=null;
      pages.delete(openTools);latest.extra.delete(openTools);
    }
    openTools=openTools===key?null:key;
    toolPage++;
    draw();
  }
  // Keep unchanged controls attached through a passive update to another
  // item. The key includes the action's exact current identity.
  // Relative age is presentation, not a different action. The exact
  // timestamp, absolute tooltip and every other part of the row must agree.
  function sameRow(old,next){
    if(old.isEqualNode(next))return true;
    const selector="time.team-updated,time.team-reported,time.decision-updated";
    const prior=[...old.querySelectorAll(selector)],fresh=[...next.querySelectorAll(selector)];
    if(!prior.length||prior.length!==fresh.length)return false;
    const matching=next.cloneNode(true),ages=[...matching.querySelectorAll(selector)];
    for(let i=0;i<prior.length;i++){
      const a=prior[i],b=fresh[i],c=ages[i];
      if(!a.dateTime||a.dateTime!==b.dateTime||a.childNodes.length!==1||b.childNodes.length!==1||
         a.firstChild.nodeType!==3||b.firstChild.nodeType!==3)return false;
      c.firstChild.data=a.firstChild.data;c.ariaLabel=a.ariaLabel;
    }
    if(!old.isEqualNode(matching))return false;
    for(let i=0;i<prior.length;i++){
      const a=prior[i],b=fresh[i];
      if(a.firstChild.data!==b.firstChild.data)a.firstChild.data=b.firstChild.data;
      if(a.ariaLabel!==b.ariaLabel)a.ariaLabel=b.ariaLabel;
    }
    return true;
  }
  function keepRows(oldRows,nextRows,key){
    const existing=new Map([...oldRows.children].filter(row=>row.dataset[key]).map(row=>[row.dataset[key],row]));
    const desired=[...nextRows.children].map(row=>{
      const same=existing.get(row.dataset[key]);
      return same&&sameRow(same,row)?same:row;
    });
    const focused=desired.find(row=>row.contains(document.activeElement)),keep=new Set(desired);
    for(const row of [...oldRows.children])if(!keep.has(row))row.remove();
    let anchor=null;
    for(let i=desired.length-1;i>=0;i--){
      const row=desired[i];
      if(row!==focused&&(row.parentNode!==oldRows||row.nextSibling!==anchor))oldRows.insertBefore(row,anchor);
      anchor=row;
    }
  }
  function drawTools(overview,extra){
    const keys=Object.keys(toolGroups).filter(key=>overview[key]?.count);
    if(!keys.length)keys.push("about");
    if(!keys.includes(openTools))openTools=null;
    const section=node("section","team-tools"),bar=node("div","tools-summary");
    const heading=node("h2","","Tools & skills");
    heading.id="team-tools-title";section.setAttribute("aria-labelledby",heading.id);
    bar.append(heading);
    const name=id=>memberDisplayName(person(id)?contact(person(id),true):boardMemberName(overview.names,id));
    const list=node("div","tool-list");
    list.id="team-versions";list.hidden=!openTools;
    for(const key of keys){
      const title=key==="about"?"How it works":overview[key].count+" "+toolGroups[key];
      const b=action(title,()=>toggleTools(key),"quiet tool-toggle");
      b.dataset.boardAction=key+"-toggle";
      b.setAttribute("aria-expanded",String(openTools===key));b.setAttribute("aria-controls",list.id);
      b.append(pathIcon("m6 9 6 6 6-6"));bar.append(b);
    }
    if(openTools==="about"){
      list.append(node("p","tools-empty","No tools or skills to show here."));
    }else if(!openTools&&keys[0]!=="about"){
      const first=overview[keys[0]].items[0],preview=node("span","tool-preview");
      preview.append(copy("bdi","",first.title)," v"+first.version+" · ",copy("bdi","",nextStep(first,name)));
      bar.append(preview);
    }else if(openTools){
      const key=openTools,group=overview[key],more=extra.get(key)?.page;
      list.dataset.lane=key;
      const entries=node("div","lane-items");
      // Authored titles and version numbers are not unique across peer
      // releases. Only matching visible labels need the existing exact key.
      const shown=[...group.items,...(more?.items||[])].map(item=>({id:item.key,item}));
      const marks=identitySuffixes(shown,row=>toolLabel(row.item,name),row=>"Release "+row.id,{
        labels:(row,mark)=>[line(toolLabel(row.item,name),mark)]
      });
      for(const item of group.items)entries.append(toolRow(key,item,name,marks.get(item.key)));
      if(more){
        if(more.offset>group.items.length)entries.append(node("p","lane-range",
          (more.offset+1)+"–"+(more.offset+more.items.length)+" of "+more.count));
        for(const item of more.items)entries.append(toolRow(key,item,name,marks.get(item.key)));
      }
      list.append(entries);
      if(group.before||more)list.append(controls(key,group,more));
    }
    if(openTools)list.append(node("p","tools-note",toolNotes[openTools]));
    section.append(bar,list);
    const prior=catalog.firstElementChild;
    if(prior?.isEqualNode(section))return;
    const oldList=prior?.querySelector(".tool-list");
    const oldRows=oldList?.querySelector(".lane-items"),nextRows=list.querySelector(".lane-items");
    if(!oldList){catalog.replaceChildren(section);return;}
    const oldBar=prior.firstElementChild;
    if(!oldBar.isEqualNode(bar))keepRows(oldBar,bar,"boardAction");
    if(!oldRows||!nextRows||oldList.dataset.lane!==list.dataset.lane){oldList.replaceWith(list);return;}
    keepRows(oldRows,nextRows,"toolKey");
    // The pager retains its existing current-snapshot/cursor behavior.
    for(const child of [...oldList.children])if(child!==oldRows)child.remove();
    for(const child of [...list.children])if(child!==nextRows)oldList.append(child);
  }
  catalog.addEventListener("keydown",e=>{
    if(e.key!=="Escape"||!openTools||e.defaultPrevented||e.isComposing)return;
    e.preventDefault();e.stopPropagation();
    const key=openTools;toggleTools(key);toolFocus(key,key+"-toggle");
  });
  function marker(el){
    return el?.dataset.taskKey||el?.dataset.decisionId||el?.dataset.boardAction;
  }
  // Reading anchors may follow the same card's position across a revision.
  // A keyboard visit may continue only on the exact current decision.
  function focusMarker(el){
    return el?.dataset.decisionId?JSON.stringify([el.dataset.decisionId,el.dataset.revision,el.dataset.lead]):marker(el);
  }
  function controls(key,group,more){
    const name=key==="decisions"?"questions":toolGroups[key]?"tools and skills "+toolGroups[key]:lanes[key][0].toLowerCase()+" tasks";
    const buttons=node("div","lane-pages");
    function add(kind,label,run){
      const b=action(label,run,"quiet");
      b.ariaLabel=label+" · "+name;
      b.dataset.boardAction=key+"-"+kind;
      buttons.append(b);
    }
    if(key==="decisions"&&group.count>1){
      add("expand",showQuestions?"Show fewer questions":(group.count-1)+" more question"+(group.count>2?"s":""),()=>{
        showQuestions=!showQuestions;
        if(!showQuestions){
          // A delayed page from the previous expansion must stay retired,
          // even if the owner expands the questions again before it arrives.
          questionPage++;
          if(pendingTurn?.key===key)pendingTurn=null;
          pages.delete(key);
          latest.extra.delete(key);
        }
        draw();
      });
      if(!showQuestions)return buttons;
    }
    if(latest.pendingDay)return buttons;
    const trail=latest.extra.get(key)?.trail||[];
    if(trail.length)add("previous",trail.length===1?"Show less":"Previous",()=>turn(key,false));
    if(more?.before)add("next","Next",()=>turn(key,true));
    else if(!trail.length&&group.before)add("next","Show more",()=>turn(key,true));
    return buttons;
  }
  function section(key,overview,extra){
    const group=groupFor(overview,key);
    const more=extra?.page;
    const el=node("section","team-lane");
    el.dataset.lane=key;
    const questions=key==="decisions";
    const pending=key==="done"&&latest.pendingDay;
    const [heading,icon]=questions?["Your decisions"]:lanes[key];
    el.setAttribute("aria-label",heading);
    if(!questions){
      const bar=node("div","lane-title"),h=node("h2","lane-heading");
      const count=node("span","lane-count",group.count+(group.count===1?" task":" tasks"));
      h.append(pathIcon(icon),node("span","",heading));
      if(!pending)h.append(count);
      bar.append(h);el.append(bar);
      const queue=overview.lanes.find(g=>g.id==="ready");
      if(key==="attention"&&stacked.matches&&queue.count){
        const label=queue.count+(queue.count===1?" ready task":" ready tasks");
        const jump=action(label,()=>{
          const first=columns.querySelector('[data-lane="ready"] .team-card');
          if(!first)return;
          first.focus({preventScroll:true});
          first.closest(".team-lane").scrollIntoView({block:"start",behavior:"instant"});
          // Keep the heading when it leaves room for the focused task.
          const place=elementPlacement(first);
          if(place&&Math.min(place.rect.bottom,place.clip.bottom)-Math.max(place.rect.top,place.clip.top)<
              Math.min(44,place.rect.height,place.clip.bottom-place.clip.top))
            first.scrollIntoView({block:"start",behavior:"instant"});
        },"quiet ready-jump");
        jump.append(pathIcon("M12 4v15m-6-6 6 6 6-6"));
        jump.ariaLabel="Jump to "+label;
        jump.dataset.boardAction="jump-ready";
        bar.append(jump);
      }
    }
    const entries=node("div","lane-items");
    const visible=questions&&!showQuestions?group.items.slice(0,1):group.items;
    const append=(items,names)=>{
      for(const item of items)entries.append(questions?question(item,names):card(item,names));
    };
    append(visible,overview.names);
    if(more){
      // Keep the newest three visible. Mark the gap when the next slice
      // is no longer adjacent, using the position in the current snapshot.
      if(more.offset>visible.length)entries.append(node("p","lane-range",
        (more.offset+1)+"–"+(more.offset+more.items.length)+" of "+more.count));
      append(more.items,overview.names);
    }
    if(!group.count&&!questions)entries.append(node("p","empty-lane",pending?"Not updated yet":
      ({working:"No progress reported",attention:"Nothing blocked",ready:"Nothing queued",review:"Nothing to review",done:"Nothing completed yet"})[key]));
    const content=node("div","lane-content");
    content.append(entries);
    if(group.before||more||questions&&group.count>1)content.append(controls(key,group,more));
    el.append(content);
    return el;
  }
  function updateLane(old,next,key){
    if(!old||old.dataset.lane!==next.dataset.lane)return false;
    const content=old.querySelector(".lane-content"),fresh=next.querySelector(".lane-content");
    const rows=content?.querySelector(".lane-items"),nextRows=fresh?.querySelector(".lane-items");
    if(!rows||!nextRows)return false;
    keepRows(rows,nextRows,key);
    // Other controls retain their existing snapshot and cursor replacement.
    for(const child of [...content.children])if(child!==rows)child.remove();
    for(const child of [...fresh.children])if(child!==nextRows)content.append(child);
    if(old.firstElementChild!==content)old.firstElementChild.replaceWith(next.firstElementChild);
    return true;
  }
  // Match native controls by their stable identities, never their old index.
  // Restore an intentionally clipped keyboard position as well as a visible one.
  function maintain(draw,move){
    const retain=retainAction();
    if(retain){draw();retain();return;}
    const prior=focused();
    const focus=focusMarker(prior),place=elementPlacement(prior);
    const lane=prior?.closest("[data-lane]")?.dataset.lane;
    const inCatalog=catalog.contains(prior);
    // A reader may scroll away and back without changing keyboard focus.
    // Keep a neighboring visible row in place when their task changes lanes.
    const moved=prior&&(motion.snapshot()===prior||carried===prior);
    const follow=place?.visible&&!moved;
    const position=scrollY;
    const anchors=[];
    if(!follow&&position>0){
      const vp=window.visualViewport,top=vp?.offsetTop||0,bottom=top+(vp?.height||innerHeight);
      for(const el of root.querySelectorAll(".team-card,.board-decision")){
        if(el===prior)continue;
        const r=el.getBoundingClientRect();
        if(r.bottom>top&&r.top<bottom)anchors.push({id:marker(el),lane:el.closest("[data-lane]").dataset.lane,top:r.top});
      }
    }
    // Removing a focused row during redraw can fire focusout synchronously.
    // Restoring its equivalent below continues the same keyboard visit.
    replacing=prior;
    try{draw();}finally{replacing=null;}
    if(!prior&&!anchors.length)return;
    const controls=[...root.querySelectorAll("button")];
    if(prior){
      const equivalent=controls.find(b=>focus&&focusMarker(b)===focus);
      // A changed or retired decision is not a request for another page.
      // Return to neutral Work even when the expanded lane has a pager.
      const retiredDecision=prior.dataset.decisionId&&!equivalent;
      const target=retiredDecision?$("team-work"):(follow&&move&&move())||equivalent||
        root.querySelector(".board-retry")||(inCatalog&&(controls.find(b=>b.dataset.boardAction===lane+"-toggle")||catalog.querySelector("button")))||
        controls.find(b=>b.dataset.boardAction===lane+"-next")||$("team-work");
      if(document.activeElement!==target)target.focus({preventScroll:true});
      if(document.activeElement!==target)return;
      // When a reader has scrolled away and back, retiring Retry should
      // preserve the visible row below instead of revealing the Work tab.
      // A passive decision retirement also respects genuine reader motion,
      // even when the exact old decision still fitted before the update.
      if(follow||place?.full&&focus!=="retry"&&focusMarker(target)!==focus&&!(retiredDecision&&moved)){
        if(!move&&focusMarker(target)===focus)align(target,place.rect.top);
        if((move||place.full)&&!elementPlacement(target)?.full)target.scrollIntoView({block:"nearest",behavior:"instant"});
        return;
      }
      // A render may replace the button, but retain genuine motion until
      // focus actually changes or the reader requests a new page.
      if(moved&&focusMarker(target)===focus){carried=target;remember();}
    }
    for(const anchor of anchors){
      const next=controls.find(b=>marker(b)===anchor.id);
      if(next?.closest("[data-lane]")?.dataset.lane===anchor.lane){align(next,anchor.top);return;}
    }
    if(moved&&scrollY!==position)scrollTo({top:position,behavior:"instant"});
  }
  // A passive read already retains equivalent lane DOM. Avoid creating
  // a second detached lane when every current card and pager input agrees.
  // The task action captures only its exact key. As in card(), portraits
  // use name/sector/portrait, while contact() supplies the current label.
  // Retain the raw task and pager inputs and both current displayed clocks.
  const laneVersions=new WeakMap();
  function laneVersion(id,overview,extra){
    const group=groupFor(overview,id),more=extra?.page;
    const cards=[...group.items,...(more?.items||[])];
    const members=new Set(cards.flatMap(item=>[...item.assignees,item.creator,item.reporter,item.reviewer].filter(Boolean)));
    return JSON.stringify([id,group,extra,latest.pendingDay,stacked.matches,
      id==="attention"&&stacked.matches?groupFor(overview,"ready").count:0,
      [...members].map(id=>{
        const p=person(id);
        return p?[id,p.name,p.sector,p.portrait,contact(p,true)]:[id,overview.names[id]];
      }),
      cards.map(({updated,reported_at})=>[elapsed(updated),updated&&localTimestamp(updated),
        elapsed(reported_at),reported_at&&localTimestamp(reported_at)])]);
  }
  function draw(move){
    if(!visible()||!latest)return;
    const {overview:read,extra}=latest;
    const overview={...read,names:boardLabels(read.names,person,contact)};
    maintain(()=>{
      drawTools(overview,extra);
      const group=overview.decisions;
      if(group.count<2)showQuestions=false;
      if(group.count){
        const next=section("decisions",overview,extra.get("decisions"));
        if(!questions.firstChild?.isEqualNode(next)&&!updateLane(questions.firstElementChild,next,"decisionKey"))questions.replaceChildren(next);
      }else if(questions.childNodes.length)questions.replaceChildren();
      const empty=!latest.pendingDay&&!overview.lanes.some(l=>l.count);
      $("board-times").hidden=empty;
      if(empty){
        const message=node("div","empty-board");
        const start=$("team-chat").hidden?"New assignments and progress will appear here.":
          "Message the coordinator to request an assignment.";
        message.append(node("strong","","No current tasks"),node("p","",start+" Earlier work is in History."));
        if(!columns.firstChild?.isEqualNode(message))columns.replaceChildren(message);
        return;
      }
      if(columns.querySelector(".empty-board"))columns.replaceChildren();
      const order=stacked.matches?["attention","working","review","ready","done"]:Object.keys(lanes);
      for(const [i,id] of order.entries()){
        const old=columns.children[i],page=extra.get(id),version=laneVersion(id,overview,page);
        if(old&&laneVersions.get(old)===version)continue;
        const next=section(id,overview,page);
        if(!old){columns.append(next);laneVersions.set(next,version);}
        else if(!old.isEqualNode(next)){
          if(updateLane(old,next,"taskKey"))laneVersions.set(old,version);
          else{old.replaceWith(next);laneVersions.set(next,version);}
        }
        else laneVersions.set(old,version);
      }
    },move);
  }
  const retryTargets=new WeakMap();
  function notify(message){
    // Keep an identical failure only while Retry still owns the exact pending turn.
    if(!status.hidden&&status.firstElementChild?.textContent===message&&retryTargets.get(status.lastElementChild)===pendingTurn)return;
    const note=node("p","",message);
    note.setAttribute("role","status");
    const retry=action("Retry",()=>{cancel();refresh(pendingTurn,true);},"quiet board-retry");
    retry.dataset.boardAction="retry";
    retryTargets.set(retry,pendingTurn);
    status.hidden=false;
    status.replaceChildren(note,retry);
  }
  function turn(key,forward){
    if(!visible())return;
    // A direct user request takes precedence over a passive read.
    cancel();
    // An unchanged button can outlive its cursor after a workspace change.
    const {page,trail:shown=[]}=latest.extra.get(key)||{};
    const trail=forward?[...shown,(page||groupFor(latest.overview,key)).before]:shown.slice(0,-1);
    pendingTurn={key,trail,action:document.activeElement.dataset.boardAction};
    refresh(pendingTurn);
  }
  async function refresh(change=null,retry=false){
    if(!visible()||document.hidden)return;
    // A keyboard activation can arrive before the browser reveals the
    // focused control. Establish the starting point now. Any subsequent
    // reader movement or focus change still takes precedence.
    if(change||retry){
      const origin=focused();
      if(origin&&!elementPlacement(origin)?.visible)origin.scrollIntoView({block:"nearest",behavior:"instant"});
      motion.reset();carried=null;remember();
    }
    const bounds=localDay(now());
    if(day&&day!==bounds){
      // Yesterday's completions and every continuation cursor expire
      // together. Keep open work and questions while the new day loads.
      cancel();resetPages();
      if(latest){
        latest.pendingDay=true;
        latest.extra.delete("done");
        Object.assign(latest.overview.lanes.find(g=>g.id==="done"),{count:0,items:[],before:""});
        draw();
      }
    }
    if(flight){again=true;return;}
    day=bounds;
    const controller=flight=new AbortController();
    const read=(query="")=>api("team-board",null,bounds+query,false,controller.signal);
    const current=()=>controller===flight&&!document.hidden&&visible();
    root.setAttribute("aria-busy","true");
    if(!latest&&status.hidden){
      status.hidden=false;
      showProgress(status,"Loading work…","Still loading work…");
    }
    const active=new Map(pages),requestedPage=questionPage,requestedTools=toolPage;
    if(pendingTurn){
      const {key,trail}=pendingTurn;
      if(trail.length)active.set(key,trail);else active.delete(key);
    }
    // A turn and a passive refresh both read the overview and every
    // requested slice from one snapshot, including the newly selected page.
    const expanded=new URLSearchParams();
    for(const key of groups)if(active.has(key))expanded.set(key,active.get(key).at(-1));
    const extra=new Map();
    // Tab away and back starts a new visit, even on the same DOM button.
    const visit=focusVisit;
    const ownsTurn=()=>{
      const origin=document.activeElement;
      return change&&change===pendingTurn&&visit===focusVisit&&(retry?origin.classList.contains("board-retry"):
        origin.dataset.boardAction===change.action&&change.action?.startsWith(change.key+"-"));
    };
    try{
      let overview;
      try{
        overview=await read(expanded.size?"&"+expanded:"");
      }catch(e){
        if(!current()||!expanded.size||![400,409].includes(e.status))throw e;
        // The workspace or authority changed since those cursors were issued.
        active.clear();resetPages();overview=await read();
      }
      if(!current())return;
      // Commit the complete snapshot only after checking its visible slices.
      if(!overview.names||typeof overview.names!=="object")throw Error();
      const identities=new Set();
      function check(key,page){
        if(!Number.isSafeInteger(page?.count)||!Array.isArray(page.items)||
           page.count<page.items.length||typeof page.before!=="string")throw Error();
        if(toolGroups[key]&&page.count&&!page.items.length&&page.offset==null)throw Error();
        for(const item of page.items){
          const id=key==="decisions"?item.id:item.key;
          if(!id||identities.has(id)||lanes[key]&&!Array.isArray(item.assignees))throw Error();
          if(toolGroups[key]&&(!["tool","skill"].includes(item.kind)||!item.title||!item.author||
            !Number.isSafeInteger(item.version)||item.version<1||
            !(key==="approved_tools"?item.state==="approved":["pending","checked"].includes(item.state))||
            toolVersion(id)!==item.version))throw Error();
          identities.add(id);
        }
      }
      for(const key of groups){
        if(toolGroups[key]&&!Object.hasOwn(overview,key))continue;
        check(key,groupFor(overview,key));
      }
      for(const [key,trail] of active){
        const base=groupFor(overview,key);
        if(key==="decisions"&&requestedPage!==questionPage)continue;
        if(!base?.before||base.before!==trail[0]||toolGroups[key]&&(requestedTools!==toolPage||openTools!==key)){
          active.delete(key);continue;
        }
        const page=overview.expanded?.[key];
        check(key,page);
        const end=page.offset+page.items.length;
        if(page.count!==base.count||!Number.isSafeInteger(page.offset)||page.offset<base.items.length||
           end>page.count||!!page.before!==(end<page.count)||trail.includes(page.before))throw Error();
        if(!page.items.length){active.delete(key);continue;}
        extra.set(key,{page,trail});
      }
      if(requestedPage!==questionPage){
        active.delete("decisions");extra.delete("decisions");
      }
      // Unlike a pager, Retry disappears on recovery. The reader may have
      // reached it during the request, so check the current focus here.
      const onRetry=focused()?.classList.contains("board-retry");
      const destination=ownsTurn()||onRetry?pendingTurn:null;
      resetPages();for(const [key,trail] of active)pages.set(key,trail);
      latest={overview,extra};
      draw(destination?()=>{
        const section=root.querySelector('[data-lane="'+destination.key+'"]');
        const rows=section?.querySelectorAll(".lane-items button");
        return rows?.[destination.trail.length?groupFor(overview,destination.key).items.length:0]||rows?.[0];
      }:onRetry?()=>root.querySelector(".board-decision,.team-card"):null);
      maintain(()=>{status.hidden=true;status.replaceChildren();});
    }catch(e){
      if(!current())return;
      maintain(()=>{
        // A refused or expired scope must never leave private cards behind.
        if(e.status===403||e.status===401){
          latest=openTools=null;resetPages();catalog.replaceChildren();questions.replaceChildren();columns.replaceChildren();
        }
        $("board-times").hidden=!latest;
        notify(latest?"Work may be out of date. Couldn’t refresh.":"Couldn’t load work. Try again.");
      },ownsTurn()?()=>{
        // The failed page's control can be several screens below Retry.
        status.scrollIntoView({block:"nearest",behavior:"instant"});
        return status.querySelector(".board-retry");
      }:null);
    }finally{
      if(controller===flight){
        root.removeAttribute("aria-busy");flight=null;
        if(again){again=false;refresh();}
      }
    }
  }
  return {refresh,cancel,clear,draw,retainAction};
}
