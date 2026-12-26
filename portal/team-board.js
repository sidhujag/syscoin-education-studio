// One current projection. The owner task reader and decision prompt retain
// authority over exact evidence, conversations and any subsequent action.
import {$,button,departmentName,elementPlacement,line,localTimestamp,node,pathIcon,showProgress,taskLabel} from "./ui.js";

const lanes={
  ready:["Ready","M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0Z"],
  working:["Working","M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 6v6l4 2"],
  attention:["Needs attention","M10.3 4a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3ZM12 9v5m0 3v.1"],
  review:["In review","M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Zm13 0a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z"],
  done:["Done today","M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM8 12l3 3 5-6"],
};
const unassigned="M15 8a3 3 0 1 1-6 0 3 3 0 1 1 6 0ZM5 20a7 7 0 0 1 14 0";
const localDay=now=>{
  // Advance the civil date. A DST change makes adding 24 hours incorrect.
  const date=new Date(now*1000);
  date.setHours(0,0,0,0);
  const start=date.getTime()/1000;
  date.setDate(date.getDate()+1);
  return "&start="+start+"&end="+date.getTime()/1000;
};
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
  if(state==="needs_assignment")return "Needs a new lead.";
  if(state==="needs_decision")return blocker||next||"A decision is needed.";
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

export function teamBoard({api,visible,now,person,avatar,contact,elapsed,task,decision}){
  const root=$("team-board"),status=$("board-status"),questions=$("board-questions"),columns=$("board-lanes");
  let latest,day,flight,again=false,showQuestions=false,questionPage=0;
  const pages=new Map();
  // Keep keyboard and screen-reader order in step with the visual order
  // when a window narrows, including while a task is open.
  const stacked=matchMedia("(max-width:819px)");
  let vertical=stacked.matches,reading;
  function remember(){
    const el=document.activeElement;
    reading=root.contains(el)?{id:marker(el),width:innerWidth,height:innerHeight,full:elementPlacement(el)?.full}:null;
  }
  root.addEventListener("focusin",remember);
  root.addEventListener("focusout",()=>{reading=null;});
  window.addEventListener("scroll",()=>{
    // The browser can scroll the new layout before dispatching resize.
    if(reading?.width===innerWidth&&reading.height===innerHeight)remember();
  },{passive:true});
  window.addEventListener("resize",()=>{
    const before=reading;
    if(vertical!==stacked.matches){vertical=stacked.matches;draw();}
    const current=document.activeElement;
    if(before?.full&&root.contains(current)&&marker(current)===before.id&&!elementPlacement(current)?.full)
      current.scrollIntoView({block:"nearest",behavior:"instant"});
    remember();
  });
  // Display only one continuation per lane at a time. Even a very large
  // workspace has a bounded overview, keyboard order and refresh cost.
  function cancel(){
    flight?.abort();flight=null;again=false;
    root.removeAttribute("aria-busy");
  }
  function clear(){
    cancel();pages.clear();latest=day=null;showQuestions=false;
    for(const target of [columns,questions,status])target.replaceChildren();
    status.hidden=true;
    root.removeAttribute("aria-busy");
    $("board-times").hidden=true;
  }
  function card(item,names){
    const who=id=>person(id)?contact(person(id),true):Object.hasOwn(names,id)?names[id]:"Former member";
    const assigned=item.assignees.filter(Boolean);
    const owners=assigned.map(who),total=item.assignee_count??owners.length;
    const people=assigned.map(person).filter(Boolean);
    const place=assigned.length?people:[person(item.creator)].filter(Boolean);
    const sectors=[...new Set(place.map(p=>departmentName(p.sector)).filter(Boolean))];
    const departments=total>owners.length?item.department_count:sectors.length;
    const location=departments>1?departments+" departments":departments===1?sectors[0]||"":"";
    const b=button("",()=>task(item.key,b),"team-card");
    b.dataset.taskKey=item.key;b.setAttribute("aria-haspopup","dialog");
    const title=copy("strong","team-objective",item.title);
    const note=copy("span","team-progress",reason(item,who));
    title.title=title.textContent;note.title=note.textContent;
    const summary=node("span","team-update");
    summary.append(note);
    // An unrelated update from another contributor can be much newer than
    // the blocker or report that still describes the task. Show both clocks.
    const distinct=item.reported_at&&item.updated>item.reported_at&&elapsed(item.reported_at)!==elapsed(item.updated);
    if(distinct)summary.append(showWhen(node("time","team-reported"),item.reported_at,elapsed,"Reported",true));
    const faces=node("span","team-faces");
    if(!assigned.length)faces.append(pathIcon(unassigned));
    for(const member of people.slice(0,2))faces.append(avatar(member));
    const worker=node("span","team-owner");
    const label=total>2?owners[0]+" +"+(total-1):owners.join(" & ")||"Unassigned";
    const description=owners.join(", ")+(total>owners.length?" and "+(total-owners.length)+" more":"");
    const owner=copy("b","",label);
    if(description)owner.title=description;
    worker.append(faces,owner);
    const meta=node("span","team-meta");
    if(location){
      const sector=copy("span","team-place",location);
      sector.title=total>owners.length?location:(!assigned.length?"Created in ":"")+sectors.join(", ");
      meta.append(sector);
    }
    meta.append(showWhen(node("time","team-updated"),item.updated,elapsed,item.closed?"Completed":"Updated",distinct));
    b.append(title,summary,worker,meta);
    return b;
  }
  function question(item,names){
    const lead=person(item.lead_id);
    const label=lead?contact(lead,true):Object.hasOwn(names,item.lead_id)?names[item.lead_id]:"Former member";
    const b=button("",()=>decision(item,()=>{
      if(!visible()||document.activeElement!==document.body)return;
      const same=[...questions.querySelectorAll(".board-decision")].find(el=>
        el.dataset.decisionId===String(item.id)&&el.dataset.revision===String(item.revision));
      const target=same||$("team-work");
      target.focus({preventScroll:true});
      if(!elementPlacement(target)?.full)target.scrollIntoView({block:"nearest",behavior:"instant"});
    }),"board-decision");
    b.dataset.decisionId=item.id;b.dataset.revision=item.revision;b.dataset.lead=item.lead_id;
    b.setAttribute("aria-haspopup","dialog");
    if(lead)b.append(avatar(lead));
    const by=node("span","decision-who");
    const text=node("b"),name=copy("bdi","decision-name",label);
    name.title=label;
    text.append(name," needs your decision");
    by.append(text,node("span","",line(lead&&departmentName(lead.sector),elapsed(item.updated_at))));
    b.title=line(label,item.title);
    const review=node("span","decision-review","Review");
    review.append(node("span",""," question"),pathIcon("m9 5 7 7-7 7"));
    const prompt=copy("strong","decision-prompt",item.question||item.title);
    prompt.title=prompt.textContent;
    b.append(by,prompt,review);
    return b;
  }
  function marker(el){
    return el?.dataset.taskKey||el?.dataset.decisionId||el?.dataset.boardAction;
  }
  function controls(key,group,more){
    const name=key==="decisions"?"questions":lanes[key][0].toLowerCase()+" tasks";
    const buttons=node("div","lane-pages");
    function add(kind,label,run){
      const b=button(label,run,"quiet");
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
          pages.delete(key);
          latest.extra.delete(key);
        }
        draw();
      });
      if(!showQuestions)return buttons;
    }
    if(latest.pendingDay)return buttons;
    const trail=pages.get(key)||[];
    if(trail.length)add("previous",trail.length===1?"Show less":"Previous",()=>turn(key,trail.slice(0,-1)));
    if(more?.before)add("next","Next",()=>turn(key,[...trail,more.before]));
    else if(!trail.length&&group.before)add("next","Show more",()=>turn(key,[group.before]));
    return buttons;
  }
  function section(key,overview,extra){
    const group=key==="decisions"?overview.decisions:overview.lanes.find(l=>l.id===key);
    const more=extra?.page;
    const el=node("section","team-lane");
    el.dataset.lane=key;
    const questions=key==="decisions";
    const pending=key==="done"&&latest.pendingDay;
    const [heading,icon]=questions?["Your decisions"]:lanes[key];
    el.setAttribute("aria-label",heading);
    if(!questions){
      const bar=node("div","lane-title"),h=node("h2","lane-heading");
      const count=node("span","lane-count",group.count);
      count.ariaLabel=group.count+(group.count===1?" task":" tasks");
      h.append(pathIcon(icon),node("span","",heading));
      if(!pending)h.append(count);
      bar.append(h);el.append(bar);
      const queue=overview.lanes.find(g=>g.id==="ready");
      if(key==="attention"&&stacked.matches&&queue.count){
        const jump=button(queue.count+" ready",()=>{
          const first=columns.querySelector('[data-lane="ready"] .team-card');
          if(!first)return;
          first.focus({preventScroll:true});
          first.closest(".team-lane").scrollIntoView({block:"start",behavior:"instant"});
        },"quiet ready-jump");
        jump.append(pathIcon("M12 4v15m-6-6 6 6 6-6"));
        jump.ariaLabel="Jump to "+queue.count+" ready "+(queue.count===1?"task":"tasks");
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
      append(more.items,extra.names);
    }
    if(!group.count&&!questions)entries.append(node("p","empty-lane",pending?"Not updated yet":
      ({working:"No progress reported",attention:"Nothing blocked",ready:"Nothing queued",review:"Nothing to review",done:"Nothing completed yet"})[key]));
    el.append(entries);
    if(group.before||more||questions&&group.count>1)el.append(controls(key,group,more));
    return el;
  }
  // Match native controls by their stable identities, never their old index.
  // Restore an intentionally clipped keyboard position as well as a visible one.
  function maintain(draw,move){
    const prior=root.contains(document.activeElement)?document.activeElement:null;
    const focus=marker(prior),place=elementPlacement(prior);
    const lane=prior?.closest("[data-lane]")?.dataset.lane;
    // A wheel or touch reader can leave keyboard focus behind. Keep the
    // visible rows in place even if that offscreen control changes lanes.
    const anchors=[];
    if(!place?.visible&&scrollY>0){
      const vp=window.visualViewport,top=vp?.offsetTop||0,bottom=top+(vp?.height||innerHeight);
      for(const el of root.querySelectorAll(".team-card,.board-decision")){
        const r=el.getBoundingClientRect();
        if(r.bottom>top&&r.top<bottom)anchors.push({id:marker(el),lane:el.closest("[data-lane]").dataset.lane,top:r.top});
      }
    }
    draw();
    if(!prior&&!anchors.length)return;
    const controls=[...root.querySelectorAll("button")];
    const align=(el,top)=>{
      const delta=el.getBoundingClientRect().top-top;
      if(Math.abs(delta)>.5)scrollBy({top:delta,behavior:"instant"});
    };
    if(prior){
      const target=(place?.visible&&move&&move())||controls.find(b=>focus&&marker(b)===focus)||
        root.querySelector(".board-retry")||controls.find(b=>b.dataset.boardAction===lane+"-next")||$("team-work");
      if(document.activeElement!==target)target.focus({preventScroll:true});
      if(document.activeElement!==target)return;
      if(place?.visible){
        if(!move&&marker(target)===focus)align(target,place.rect.top);
        if((move||place.full)&&!elementPlacement(target)?.full)target.scrollIntoView({block:"nearest",behavior:"instant"});
      }
    }
    for(const anchor of anchors){
      const next=controls.find(b=>marker(b)===anchor.id);
      if(next?.closest("[data-lane]")?.dataset.lane===anchor.lane){align(next,anchor.top);break;}
    }
  }
  function draw(move){
    if(!visible()||!latest)return;
    const {overview,extra}=latest;
    maintain(()=>{
      const group=overview.decisions;
      if(group.count<2)showQuestions=false;
      if(group.count){
        const next=section("decisions",overview,extra.get("decisions"));
        if(!questions.firstChild?.isEqualNode(next))questions.replaceChildren(next);
      }else if(questions.childNodes.length)questions.replaceChildren();
      const empty=!latest.pendingDay&&!overview.lanes.some(l=>l.count);
      $("board-times").hidden=empty;
      if(empty){
        if(!columns.querySelector(".empty-board")){
          const message=node("div","empty-board");
          message.append(node("strong","","No current tasks"),node("p","","New assignments and progress will appear here. Earlier work is in All work & history."));
          columns.replaceChildren(message);
        }
        return;
      }
      if(columns.querySelector(".empty-board"))columns.replaceChildren();
      const order=stacked.matches?["attention","working","review","ready","done"]:Object.keys(lanes);
      for(const [i,id] of order.entries()){
        const next=section(id,overview,extra.get(id)),old=columns.children[i];
        if(!old)columns.append(next);
        else if(!old.isEqualNode(next))old.replaceWith(next);
      }
    },move);
  }
  function notify(message){
    const note=node("p","",message);
    note.setAttribute("role","status");
    const retry=button("Retry",()=>refresh(null,true),"quiet board-retry");
    retry.dataset.boardAction="retry";
    status.hidden=false;
    status.replaceChildren(note,retry);
  }
  function turn(key,trail){
    if(!visible())return;
    // A direct user request takes precedence over a passive read.
    cancel();
    refresh({key,trail,action:document.activeElement.dataset.boardAction});
  }
  async function refresh(change=null,retry=false){
    if(!visible()||document.hidden)return;
    const bounds=localDay(now());
    if(day&&day!==bounds){
      // Yesterday's completions and every continuation cursor expire
      // together. Keep open work and questions while the new day loads.
      cancel();pages.clear();change=null;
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
    const current=()=>controller===flight&&visible();
    root.setAttribute("aria-busy","true");
    if(!latest&&status.hidden){
      status.hidden=false;
      showProgress(status,"Loading work…","Still loading work…");
    }
    const active=new Map(pages),requestedPage=questionPage;
    if(change){
      if(change.trail.length)active.set(change.key,change.trail);else active.delete(change.key);
    }
    // A quiet refresh projects every visible slice in the same snapshot.
    // Only an explicit request for a new page needs a separate lane read.
    const direct=change?.key||[...active.keys()].find(key=>!latest?.extra.has(key));
    const expanded=new URLSearchParams();
    for(const [key,trail] of active)if(key!==direct)expanded.set(key,trail.at(-1));
    const extra=new Map();
    let error="";
    try{
      let overview;
      try{
        overview=await read(expanded.size?"&"+expanded:"");
      }catch(e){
        if(!current()||!expanded.size||![400,409].includes(e.status))throw e;
        // The workspace or authority changed since those cursors were issued.
        active.clear();overview=await read();
      }
      if(!current())return;
      const group=(body,key)=>key==="decisions"?body.decisions:body.lanes.find(g=>g.id===key);
      const valid=g=>g&&Number.isSafeInteger(g.count)&&Array.isArray(g.items)&&g.count>=g.items.length;
      if(![...Object.keys(lanes),"decisions"].every(key=>valid(group(overview,key))))throw Error();
      const identities=new Set([...overview.lanes,overview.decisions].flatMap(g=>g.items.map(item=>item.key||item.id)));
      for(const [key,trail] of active){
        const base=group(overview,key);
        if(key==="decisions"&&requestedPage!==questionPage)continue;
        if(!base.before||base.before!==trail[0]){active.delete(key);continue;}
        let page=overview.expanded?.[key],names=overview.names;
        if(key===direct){
          try{
            const body=await read("&lane="+key+"&before="+encodeURIComponent(trail.at(-1)));
            if(!current())return;
            page=group(body,key);names=body.names;
          }catch(e){
            if(e.status===403||e.status===401)throw e;
            if(e.status===400||e.status===409)active.delete(key);
            else if(key!=="decisions"||requestedPage===questionPage)error="Couldn’t load additional tasks or questions.";
            continue;
          }
        }
        if(!valid(page)||page.count!==base.count||!page.items.length||
           page.items.some(item=>identities.has(item.key||item.id))){
          active.delete(key);continue;
        }
        extra.set(key,{page,names});
        for(const item of page.items)identities.add(item.key||item.id);
      }
      if(!current())return;
      if(requestedPage!==questionPage){
        active.delete("decisions");extra.delete("decisions");
      }
      pages.clear();for(const [key,trail] of active)pages.set(key,trail);
      latest={overview,extra};
      const origin=document.activeElement;
      const clicked=change&&origin.dataset.boardAction===change.action&&change.action?.startsWith(change.key+"-");
      draw(clicked?()=>{
        const section=root.querySelector('[data-lane="'+change.key+'"]');
        const rows=section?.querySelectorAll(".lane-items button");
        return rows?.[change.trail.length?group(overview,change.key).items.length:0]||rows?.[0];
      }:retry&&origin.classList.contains("board-retry")?()=>root.querySelector(".board-decision,.team-card"):null);
      maintain(()=>{
        if(error)notify(error);
        else{status.hidden=true;status.replaceChildren();}
      });
    }catch(e){
      if(!current())return;
      maintain(()=>{
        // A refused or expired scope must never leave private cards behind.
        if(e.status===403||e.status===401){
          latest=null;pages.clear();questions.replaceChildren();columns.replaceChildren();
        }
        $("board-times").hidden=!latest;
        notify(latest?"Work may be out of date. Couldn’t refresh.":"Couldn’t load work. Try again.");
      });
    }finally{
      if(controller===flight){
        root.removeAttribute("aria-busy");flight=null;
        if(again){again=false;refresh();}
      }
    }
  }
  return {refresh,cancel,clear,draw};
}
