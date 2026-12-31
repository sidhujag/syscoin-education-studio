import { $, node, localTimestamp as stamp, watchReaderScroll, identitySuffixes, authoredDisplayName, line, decimalKey } from "./ui.js";

const positive=n=>Number.isSafeInteger(n)&&n>0;
const states=["queued","running","completed","failed","unknown","cancelled"];
function field(label,control){
  const box=node("label","",label);
  box.append(control);control.required=true;
  return box;
}
function number(value){
  const input=node("input");
  input.type="number";input.min="1";input.step="1";input.value=value;
  return input;
}
function wholeNumber(input){
  const n=input.valueAsNumber;
  input.setCustomValidity(input.value&&(!Number.isSafeInteger(n)||decimalKey(input.value)!==decimalKey(String(n)))?
    "Enter a whole number.":"");
  return input.validity.valid;
}
function capacity(host){
  if(!host)return "";
  return [host.cores&&host.cores+(host.cores===1?" core":" cores"),host.load100!=null&&"Load "+(host.load100/100).toFixed(2),
    host.ram_available_mib!=null&&host.ram_available_mib+" MiB available"+
      (host.ram_total_mib?" of "+host.ram_total_mib+" MiB":"")].filter(Boolean).join(" · ");
}

// Display only: preserve exact option values and use the same visible label
// for the choice and its reading context. Never display a scope or proof.
function choiceLabels(rows,prompt){
  const marks=identitySuffixes(rows,row=>row.label,row=>row.id,{reserved:[["",prompt]]});
  return new Map(rows.map(row=>[row.id,line(authoredDisplayName(row.label),marks.get(row.id))]));
}
const choiceLabel=control=>control.value?control.selectedOptions[0]?.textContent||"":"";
const choiceContext=(agent,machine)=>line(choiceLabel(agent)&&"Agent: "+choiceLabel(agent),choiceLabel(machine)&&"Host: "+choiceLabel(machine));

// The host panel owns authentication and serializes these actions with other assembly changes.
export function peerCompute({ready,editable,canView,send,freshUntil,settings,followFocus}){
  const box=node("details","learn learn-item"),description=node("p"),form=node("form"),fields=node("fieldset");
  const agent=node("select"),machine=node("select"),limit=number(1),minutes=number(15),load=node("small");
  const grant=node("button","primary","Grant CPU access"),list=node("div"),detail=node("div");
  box.id="peer-compute";form.autocomplete="off";
  const limits=node("div","learn-fields");
  limits.append(field("Job limit",limit),field("Minutes",minutes));
  fields.append(field("Independent agent",agent),field("Approved CPU host",machine),load,limits,grant);
  form.append(fields);
  detail.id="peer-inspection";detail.tabIndex=-1;
  const summary=node("summary","","Independent CPU jobs");
  // Put transient progress below the controls. A message above them would
  // displace the current reading row when it appears and disappears.
  const progress=node("p");
  progress.setAttribute("role","status");
  function busy(message=""){progress.textContent=message;progress.hidden=!message;}
  box.append(summary,description,form,list,detail,progress);
  const actions=new WeakMap();
  function actionKey(kind,item){
    const permission=kind==="inspect"?data?.grants.find(g=>g.id===item.grant_id):item;
    const actor=data?.actors.find(a=>a.actor===item.actor);
    const server=data?.hosts.find(h=>h.slot===permission?.slot);
    // Bind focus to this exact action and its own authority, not unrelated
    // grant/host updates. Inspection data still uses the full scope below.
    return JSON.stringify([batch,kind,item.id,item.actor,actor?.scope,permission?.id??item.grant_id,
      permission?.actor,permission?.slot,permission?.revision,permission?.state,permission?.expires,
      permission?.limit,server?.revision,item.program_sha256,item.state]);
  }
  const findAction=key=>[...list.querySelectorAll("button")].find(b=>actions.get(b)===key);
  // A pointer or keyboard operation may disable the actual focused control.
  // Never move someone's newer focus or replay a private receipt read.
  const owns=prior=>[prior,document.body].includes(document.activeElement);
  function focusTarget(target,reveal=true){
    if(!target?.getClientRects().length||target.matches(":disabled"))return false;
    target.focus({preventScroll:true});
    if(reveal){
      const block=target.getBoundingClientRect().height>innerHeight?"start":"nearest";
      target.scrollIntoView({block,behavior:"instant"});
      const r=target.getBoundingClientRect();
      if(document.activeElement===target&&r.height<=innerHeight){
        const delta=r.top<0?Math.floor(r.top):r.bottom>innerHeight?Math.ceil(r.bottom-innerHeight):0;
        if(delta&&Math.abs(delta)<=1)scrollBy({top:delta,behavior:"instant"});
      }
    }
    return document.activeElement===target;
  }
  function fallback(target,reveal=true){
    focusTarget(target,reveal)||focusTarget(summary,reveal)||
      focusTarget($("hosting-refresh"),reveal)||focusTarget($("hosting").querySelector(":scope > summary"),reveal);
  }
  const inView=r=>r.top>=0&&r.bottom<=innerHeight;
  const selectedField=el=>JSON.stringify([agent.value,person()?.scope,machine.value,host()?.revision,el.value]);
  // Some browsers keep a disabled control focused through removal. The
  // pending request owns that handoff until Refresh is enabled again.
  let pendingFocus;
  function keepFollowingSection(section,scrolling){
    const bounds=section?.getBoundingClientRect();
    if(!bounds?.height||bounds.bottom>0||section.style.blockSize)return;
    const correct=bottom=>{
      const current=section.getBoundingClientRect();
      const delta=Math.round(current.bottom-bottom);
      if(current.height&&delta)scrollBy({top:delta,behavior:"instant"});
    };
    if(!scrolling||!("onscrollend" in document))return ()=>correct(bounds.bottom);

    // An instant correction interrupts a native scroll. Apply the result now
    // but keep the offscreen section's space until the gesture finishes.
    section.style.blockSize=bounds.height+"px";
    section.style.overflow="clip";
    const guard=new AbortController();
    const release=()=>{
      guard.abort();
      const before=section.getBoundingClientRect();
      section.style.blockSize=section.style.overflow="";
      if(before.height&&before.bottom<=0)correct(before.bottom);
    };
    for(const type of ["scrollend","pointerdown","keydown","visibilitychange"])
      document.addEventListener(type,release,{signal:guard.signal});
    window.addEventListener("resize",release,{signal:guard.signal});
  }
  function trackFocus(prior){
    const stayed=followFocus(prior);
    const ownsOrigin=()=>stayed.owns()&&owns(prior);
    pendingFocus=ownsOrigin;
    // Count actual travel even if the reader returns to the starting offset.
    // Stop before the response changes layout or removes the control.
    const position=()=>({y:scrollY,w:innerWidth,h:innerHeight,top:prior.getBoundingClientRect().top});
    let last=position(),observing=true,moved=false,scrolling=false,restoreReading;
    const settled=()=>{scrolling=false;};
    document.addEventListener("scrollend",settled);
    const start=last.y;
    const sample=()=>{
      const next=position();
      if(next.w===last.w&&next.h===last.h&&next.y!==last.y&&Math.abs(next.top-last.top)>.5)moved=true;
      last=next;
    };
    const reader=watchReaderScroll({events:document,scrollEvents:window,
      focused:()=>ownsOrigin()?prior:null,position:()=>scrollY,
      limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight),
      sampled:travel=>{if(travel)scrolling=true;sample();}});
    window.addEventListener("resize",sample);
    function beforeApply(){
      if(!observing)return;
      observing=false;
      const motion=reader.snapshot();
      if(motion||Math.abs(scrollY-start)>=2)moved=true;
      sample();reader.close();window.removeEventListener("resize",sample);
      document.removeEventListener("scrollend",settled);
      // The parent survives a failed refresh that removes the entire panel.
      if(ownsOrigin())restoreReading=keepFollowingSection(box.parentElement,motion&&scrolling);
    }
    function finish(){
      beforeApply();
      if(pendingFocus===ownsOrigin)pendingFocus=null;
      return stayed()&&owns(prior);
    }
    return {beforeApply,finish,restoreReading:()=>restoreReading?.(),unmoved:()=>!moved};
  }
  function captureFocus(){
    const prior=document.activeElement,key=actions.get(prior);
    const field=form.contains(prior)&&prior.matches("input,select,button");
    if(!key&&!field)return null;
    const bounds=prior.getBoundingClientRect(),at=field&&selectedField(prior),reader=trackFocus(prior);
    function restore(current){
      if(!reader.finish()||!current)return;
      const reveal=inView(bounds)&&reader.unmoved();
      // Freshness may expire while the control is disabled. Hand off only
      // to safe visible navigation, never an action that lost authority.
      // A server replacement can keep the selector node but invalidate the
      // actual reviewed actor/host selection. Don't follow that stale field.
      const target=!canView()?$("hosting-confirm").querySelector("a"):
        field?(at===selectedField(prior)?prior:null):findAction(key);
      fallback(target,reveal);
      if(!reveal)reader.restoreReading();
    }
    return {beforeApply:reader.beforeApply,restore};
  }
  let data,batch,serial=0,expiry,shown,readouts=new Map();
  const scope=()=>JSON.stringify([batch,settings()?.version,settings()?.key?.revision,freshUntil(),data?.enabled,agent.value,machine.value,
    data?.actors.map(a=>[a.actor,a.scope]),data?.hosts.map(h=>[h.slot,h.revision]),
    data?.grants.map(g=>[g.id,g.state,g.actor,g.slot,g.revision,g.expires,g.limit]),settings()?.shared_work?.revision]);
  function clear(restore=true,explicit=false){
    const active=document.activeElement,focused=detail.contains(active);
    const reveal=explicit||focused&&inView(active.getBoundingClientRect());
    const same=shown&&shown.scope===scope()&&shown.job===JSON.stringify(data?.jobs.find(job=>job.id===shown.id));
    const target=same&&ready()?findAction(shown.action):null;
    serial++;clearTimeout(expiry);shown=null;detail.replaceChildren();
    if(restore&&focused)fallback(target,reveal);
  }
  box.ontoggle=()=>{if(!box.open)clear();};
  const allowed=()=>data&&box.open&&ready();
  const person=()=>data?.actors.find(a=>a.actor===agent.value);
  const host=()=>data?.hosts.find(h=>h.slot===machine.value&&h.available);
  const current=g=>["active","exhausted"].includes(g.state);
  const prior=()=>data?.grants.find(g=>current(g)&&g.actor===agent.value);
  function validNumbers(){
    const jobs=wholeNumber(limit),duration=wholeNumber(minutes);
    return jobs&&duration;
  }
  function lock(){
    if(shown&&(!data||!box.open||!canView()||shown.scope!==scope()||
       shown.job!==JSON.stringify(data.jobs.find(job=>job.id===shown.id))))clear();
    // A healthy passive observation locks dispatch, not local draft editing.
    fields.disabled=!editable();
    for(const button of list.querySelectorAll("button"))button.disabled=!ready();
    const existing=prior();
    load.textContent=line(choiceContext(agent,machine),existing?"Revoke permission #"+existing.id+" first or refresh after it expires.":capacity(host()));
    const valid=validNumbers();
    grant.disabled=!data?.enabled||!ready()||!!existing||!person()||!host()||!valid;
  }
  form.oninput=lock;
  form.onsubmit=event=>{
    event.preventDefault();validNumbers();
    const actor=person(),server=host(),jobs=limit.valueAsNumber,duration=minutes.valueAsNumber;
    if(!allowed()||!data.enabled||prior()||!actor||!server||!form.reportValidity())return;
    const consent="Allow "+JSON.stringify(choiceLabel(agent))+" to submit up to "+jobs+" numeric job"+(jobs===1?"":"s")+" on "+
      JSON.stringify(choiceLabel(machine))+" for "+duration+(duration===1?" minute?":" minutes?")+"\n\n"+description.textContent;
    if(confirm(consent)&&allowed()&&actor===person()&&server===host())
      send({action:"compute_grant",operation:crypto.randomUUID(),actor:actor.actor,scope:actor.scope,
        slot:server.slot,revision:server.revision,limit:jobs,minutes:duration});
  };
  async function inspect(job){
    clear();
    const key=serial,at=scope(),action=actionKey("inspect",job),y=scrollY;
    const reader=trackFocus(document.activeElement);
    let item,follow;
    try{item=await send({action:"compute_inspect",id:job.id},reader.beforeApply);}
    finally{follow=reader.finish();}
    const reveal=reader.unmoved()&&Math.abs(scrollY-y)<2;
    function present(target){
      if(!follow)return;
      fallback(target,reveal);
      if(!reveal)reader.restoreReading();
    }
    if(key!==serial||!allowed()||!item){
      present(box.isConnected?findAction(action):$("hosting-refresh"));
      return;
    }
    // The job can finish while Inspect is in flight. Keep the receipt tied
    // to the row returned with it, including the status the reader now sees.
    const sameJob=row=>row.id===job.id&&row.actor===job.actor&&row.grant_id===job.grant_id&&row.program_sha256===job.program_sha256;
    const current=data.jobs.find(sameJob);
    if(at!==scope()||!current||!sameJob(item)||item.state!==current.state||!item.request?.signature||!item.proof?.signature){
      detail.textContent="The job or its scope changed. Review the updated list.";
      present(detail);
      return;
    }
    shown={scope:at,id:item.id,job:JSON.stringify(current),action:actionKey("inspect",current)};
    const close=node("button","","Hide details"),facts=node("dl","learn-facts");
    const {cores,cpu_seconds,memory_mib}=item.proof;
    close.onclick=()=>clear(true,true);
    for(const [label,value] of [
      ["Permission","#"+item.grant_id+(item.grant_state?" · "+item.grant_state:"")],
      ["Submitted",item.created&&stamp(item.created)],
      ["Purpose",item.purpose],["Program",item.program],["Program SHA-256",item.program_sha256],
      ["Job limits",cores&&cpu_seconds&&memory_mib&&cores+" core"+(cores===1?"":"s")+" · "+cpu_seconds+" CPU seconds · "+memory_mib+" MiB"],
      ["Runner",item.image],["Started",item.started&&stamp(item.started)],["Finished",item.finished&&stamp(item.finished)],
      ["Output",item.output],["Output SHA-256",item.output_sha256]
    ])if(value)facts.append(node("dt","",label),node("dd","pin",value));
    detail.append(node("h3","","Job #"+item.id+" · "+item.name+" · "+item.state),facts);
    for(const [title,packet] of [["Signed request",item.request],["Signed receipt",item.proof]]){
      const row=node("details","trace");
      row.append(node("summary","",title),node("code","pin",JSON.stringify(packet)));
      detail.append(row);
    }
    detail.append(close);
    expiry=setTimeout(clear,Math.max(0,freshUntil()-Date.now()));
    present(detail);
  }
  function draw(team){
    busy();
    if(!shown&&detail.hasChildNodes())clear();
    const next=team?.state==="active"&&team.batch?team.compute:null;
    const previous=batch===team?.batch&&data;
    data=next;batch=team?.batch;
    if(!data||![data.actors,data.hosts,data.grants,data.jobs].every(Array.isArray)||
       !data.enabled&&!data.grants.length&&!data.jobs.length){
      const active=document.activeElement,focused=box.contains(active)&&!pendingFocus?.();
      const reveal=focused&&inView(active.getBoundingClientRect());
      data=null;
      clear(false);box.open=false;box.remove();list.replaceChildren();readouts.clear();agent.replaceChildren();machine.replaceChildren();
      if(focused)fallback($("hosting-refresh"),reveal);
      return;
    }
    if(!previous){clear();box.open=false;limit.value=1;minutes.value=Math.min(15,data.max_minutes);}
    if(!box.isConnected)$("assembly").append(box);
    const personId=previous&&previous.actors.find(a=>a.actor===agent.value);
    const server=previous&&previous.hosts.find(h=>h.slot===machine.value);
    const actorLabels=choiceLabels(data.actors.map(a=>({id:a.actor,label:a.name})),"Choose an agent");
    const hostLabels=choiceLabels(data.hosts.map(h=>({id:h.slot,label:h.label+(h.available?"":" · Unavailable")})),"Choose a host");
    agent.replaceChildren(new Option("Choose an agent",""),...data.actors.map(a=>new Option(actorLabels.get(a.actor),a.actor)));
    machine.replaceChildren(new Option("Choose a host",""),...data.hosts.map(h=>{
      const opt=new Option(hostLabels.get(h.slot),h.slot);
      opt.disabled=!h.available;
      return opt;
    }));
    if(personId&&data.actors.some(a=>a.actor===personId.actor&&a.scope===personId.scope))agent.value=personId.actor;
    if(server&&data.hosts.some(h=>h.available&&h.slot===server.slot&&h.revision===server.revision))machine.value=server.slot;
    limit.max=data.max_jobs;minutes.max=data.max_minutes;
    form.hidden=!data.enabled||!data.actors.length||!data.hosts.some(h=>h.available);
    description.textContent=!data.enabled?"Shared CPU access is off.":!data.actors.length?
      "No eligible independent agents.":form.hidden?"No approved CPU host is available. Check Resources.":
      "Each isolated job gets one core, "+data.cpu_seconds+" CPU seconds and "+data.memory_mib+
      " MiB. Requires shared-work approval. You and the agent’s managers can revoke access and inspect the signed request, program and numeric result. No server login is granted.";
    // Preserve exact passive text through an unrelated invitation poll.
    // Actions are still created from the current authoritative objects.
    const rows=[],nextReadouts=new Map(),policy=settings();
    const reuse=!!previous&&!!canView();
    const view=JSON.stringify([batch,data.enabled,freshUntil(),policy?.version,policy?.key?.revision,policy?.shared_work?.revision]);
    function retain(key,caption,make){
      const id=JSON.stringify([view,key]),old=reuse&&!nextReadouts.has(id)?readouts.get(id):null;
      const row=old?.caption===caption?old.row:make(caption);
      nextReadouts.set(id,{caption,row});rows.push(row);return row;
    }
    const text=(key,tag,caption)=>retain(key,caption,label=>node(tag,"",label));
    function actionRow(key,tag,caption,control){
      const row=retain(key,caption,label=>{
        const el=node("div","buttons");el.append(node(tag,"",label));return el;
      });
      row.querySelector(":scope > button")?.remove();
      if(control)row.append(control);
    }
    function action(title,key,run){
      const button=node("button","",title);
      actions.set(button,key);button.type="button";
      button.onclick=()=>{if(allowed()&&list.contains(button))run();};
      return button;
    }
    if(data.grants.length)text("permissions","h3","CPU permissions");
    for(const g of data.grants){
      const server=data.hosts.find(h=>h.slot===g.slot&&h.revision===g.revision),key=actionKey("revoke",g);
      const revoke=positive(g.id)&&current(g)?action("Revoke",key,()=>{
        if(confirm("Revoke CPU access #"+g.id+" for "+g.name+"? This blocks new jobs and further result retrieval. Jobs already running may finish.")&&
           allowed()&&data.grants.includes(g))
          send({action:"compute_revoke",id:g.id,operation:crypto.randomUUID()});
      }):null;
      if(revoke)revoke.setAttribute("aria-label","Revoke CPU access #"+g.id+" for "+g.name);
      actionRow(key+":permission","strong","#"+g.id+" · "+g.name+" · "+g.state,revoke);
      text(key+":usage","p",[server?.label||"Previous host",g.used+" of "+g.limit+" accepted",
        ...states.filter(k=>g[k]).map(k=>g[k]+" "+k),"Expiry "+stamp(g.expires)].join(" · "));
      if(g.state==="revoked"&&g.reason)text(key+":reason","small",g.reason);
      // The server projects sustained pressure for this exact grant, not
      // every grant on the same host. Display the observation as checked,
      // never as a current job result or an instruction to revoke.
      if(current(g)&&g.alert?.issue&&Number.isFinite(g.alert.since)&&Number.isFinite(g.alert.checked))
        text(key+":pressure","p","CPU pressure · "+g.alert.issue+" · Observed since "+stamp(g.alert.since)+" · Checked "+stamp(g.alert.checked));
      if(current(g)&&capacity(server))text(key+":capacity","small",capacity(server));
    }
    if(data.jobs.length)text("jobs","h3","Recent CPU jobs");
    for(const job of data.jobs){
      const key=actionKey("inspect",job);
      actionRow(key+":job","span",job.name+" · "+job.purpose+" · "+job.state,
        action("Inspect #"+job.id,key,()=>inspect(job)));
    }
    const kept=new Set(rows);
    for(const row of [...list.children])if(!kept.has(row))row.remove();
    for(const [i,row] of rows.entries())if(list.children[i]!==row)list.insertBefore(row,list.children[i]||null);
    readouts=canView()?nextReadouts:new Map();
    lock();
  }
  return {draw,lock,clear,captureFocus,busy,ownsFocus:()=>pendingFocus?.()};
}
