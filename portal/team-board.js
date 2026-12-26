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
function showWhen(el,at,elapsed){
  el.textContent=elapsed(at);
  if(at){
    el.dateTime=new Date(at*1000).toISOString();
    el.title="Updated "+localTimestamp(at);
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
  if(state==="help_requested")return by+line("Help requested",item.commitments.find(c=>c.member===reporter)?.progress?.intervention?.when||next||update);
  if(state==="changes"||state==="revise")return line("Changes requested"+(reporter?" by "+name(reporter):""),update);
  if(state==="question")return line("Needs clarification",update);
  if(reviewer)return reviewer==="owner"?"Waiting for your review.":"Waiting for "+name(reviewer)+" to review.";
  if(state==="accepted"&&!item.closed)return "Accepted. No update yet.";
  if(state==="claimed")return "Claimed. No update yet.";
  if(state==="approved")return "Contribution approved. Task still open.";
  if(state==="submitted")return "Submitted for review.";
  if(state==="offered"||!assignees.length&&item.commitments.some(c=>c.state==="offered"))return "Awaiting acceptance.";
  if(update||next)return by+(update||next);
  if(state==="open")return assignees.length?"No update yet.":"Open for someone to take.";
  if(state==="working")return "Progress reported.";
  return taskLabel(state);
}

export function teamBoard({api,visible,now,person,avatar,contact,elapsed,task,decision}){
  const root=$("team-board"),status=$("board-status"),questions=$("board-questions"),columns=$("board-lanes");
  let latest,day,flight,again=false,showQuestions=false;
  const pages=new Map();
  // Keep keyboard and screen-reader order in step with the visual order
  // when a window narrows, including while a task is open.
  const stacked=matchMedia("(max-width:819px)");
  stacked.addEventListener("change",()=>draw());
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
    const owners=assigned.map(who);
    const people=assigned.map(person).filter(Boolean);
    const place=assigned.length?people:[person(item.creator)].filter(Boolean);
    const sectors=[...new Set(place.map(p=>departmentName(p.sector)).filter(Boolean))];
    const location=sectors.length>1?sectors.length+" departments":sectors[0]||"";
    const b=button("",()=>task(item.key,b),"team-card");
    b.dataset.taskKey=item.key;b.setAttribute("aria-haspopup","dialog");
    const title=copy("strong","team-objective",item.title);
    const note=copy("span","team-progress",reason(item,who));
    title.title=title.textContent;note.title=note.textContent;
    const faces=node("span","team-faces");
    if(!assigned.length)faces.append(pathIcon(unassigned));
    for(const member of people.slice(0,2))faces.append(avatar(member));
    const worker=node("span","team-owner");
    const label=owners.length>2?owners[0]+" +"+(owners.length-1):owners.join(" & ")||"Unassigned";
    worker.append(faces,copy("b","",label));
    if(owners.length>1)worker.ariaLabel=worker.title=owners.join(", ");
    const sector=copy("span","team-place",location);
    sector.title=(!assigned.length&&location?"Created in ":"")+sectors.join(", ");
    b.append(title,note,worker,sector,showWhen(node("time"),item.updated,elapsed));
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
    const text=copy("b","",label+" needs your decision");
    by.append(text,node("span","",line(lead&&departmentName(lead.sector),elapsed(item.updated_at))));
    b.title=item.title;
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
        if(!showQuestions)pages.delete(key);
        draw();
      });
      if(!showQuestions)return buttons;
    }
    const trail=pages.get(key)||[];
    if(trail.length)add("previous",trail.length===1?"Show less":"Previous",()=>turn(key,trail.slice(0,-1)));
    if(more?.before)add("next","Next",()=>turn(key,[...trail,more.before]));
    else if(!trail.length&&group.before)add("next","Show more",()=>turn(key,[group.before]));
    return buttons;
  }
  function section(key,overview,extra){
    const group=key==="decisions"?overview.decisions:overview.lanes.find(l=>l.id===key);
    const more=key==="decisions"?extra?.decisions:extra?.lanes[0];
    const el=node("section","team-lane");
    el.dataset.lane=key;
    const questions=key==="decisions";
    const [heading,icon]=questions?["Your decisions"]:lanes[key];
    el.setAttribute("aria-label",heading);
    if(!questions){
      const bar=node("div","lane-title"),h=node("h2","lane-heading");
      const count=node("span","lane-count",group.count);
      count.ariaLabel=group.count+(group.count===1?" task":" tasks");
      h.append(pathIcon(icon),node("span","",heading),count);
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
    if(!group.count&&!questions)entries.append(node("p","empty-lane",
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
    const first=!prior&&scrollY>0&&[...root.querySelectorAll(".team-card,.board-decision")].find(el=>{
      const r=el.getBoundingClientRect();return r.bottom>0&&r.top<innerHeight;
    });
    const anchor=first&&[marker(first),first.getBoundingClientRect().top];
    draw();
    if(!prior&&!first)return;
    const controls=[...root.querySelectorAll("button")];
    if(!prior){
      const next=controls.find(b=>marker(b)===anchor[0]);
      if(next)scrollBy({top:next.getBoundingClientRect().top-anchor[1],behavior:"instant"});
      return;
    }
    const target=(move&&move())||controls.find(b=>focus&&marker(b)===focus)||root.querySelector(".board-retry")||$("team-work");
    if(document.activeElement!==target)target.focus({preventScroll:true});
    if(document.activeElement!==target)return;
    if(!move&&place&&marker(target)===focus)
      scrollBy({top:target.getBoundingClientRect().top-place.rect.top,behavior:"instant"});
    if((move||place?.full)&&!elementPlacement(target)?.full)target.scrollIntoView({block:"nearest",behavior:"instant"});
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
      const empty=!overview.lanes.some(l=>l.count);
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
    refresh({key,trail});
  }
  async function refresh(change=null,retry=false){
    if(!visible()||document.hidden)return;
    const bounds=localDay(now());
    if(day&&day!==bounds)clear();
    if(flight){again=true;return;}
    day=bounds;
    const controller=flight=new AbortController();
    const read=(lane,cursor)=>api("team-board",null,bounds+(lane?
      "&lane="+lane+"&before="+encodeURIComponent(cursor):""),false,controller.signal);
    const current=()=>controller===flight&&visible();
    root.setAttribute("aria-busy","true");
    if(!latest&&status.hidden){
      status.hidden=false;
      showProgress(status,"Loading work…","Still loading work…");
    }
    const active=new Map(pages);
    if(change){
      if(change.trail.length)active.set(change.key,change.trail);else active.delete(change.key);
    }
    const extra=new Map();
    let error="";
    try{
      const overview=await read();
      if(!current())return;
      const group=(body,key)=>key==="decisions"?body.decisions:body.lanes.find(g=>g.id===key);
      const valid=g=>g&&Number.isSafeInteger(g.count)&&Array.isArray(g.items)&&g.count>=g.items.length;
      if(![...Object.keys(lanes),"decisions"].every(key=>valid(group(overview,key))))throw Error();
      const identities=new Set([...overview.lanes,overview.decisions].flatMap(g=>g.items.map(item=>item.key||item.id)));
      await Promise.all([...active].map(async([key,trail])=>{
        const base=group(overview,key);
        if(!base.before||base.before!==trail[0]){active.delete(key);return;}
        try{
          const body=await read(key,trail.at(-1));
          const more=group(body,key);
          if(!valid(more)||more.count!==base.count||!more.items.length||
             more.items.some(item=>identities.has(item.key||item.id))){
            active.delete(key);return;
          }
          extra.set(key,body);
          for(const item of more.items)identities.add(item.key||item.id);
        }catch(e){
          if(e.status===403||e.status===401)throw e;
          if(e.status===400||e.status===409)active.delete(key);
          else error="Couldn’t load additional tasks or questions.";
        }
      }));
      if(!current())return;
      pages.clear();for(const [key,trail] of active)pages.set(key,trail);
      latest={overview,extra};
      const origin=document.activeElement;
      const clicked=change&&origin.dataset.boardAction?.startsWith(change.key+"-");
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
