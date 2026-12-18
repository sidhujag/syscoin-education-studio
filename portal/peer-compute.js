import { $, node } from "./ui.js";

const stamp=t=>new Date(t*1000).toLocaleString();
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
function capacity(host){
  if(!host)return "";
  return [host.cores&&host.cores+(host.cores===1?" core":" cores"),host.load100!=null&&"Load "+(host.load100/100).toFixed(2),
    host.ram_available_mib!=null&&host.ram_available_mib+" MiB available"+
      (host.ram_total_mib?" of "+host.ram_total_mib+" MiB":"")].filter(Boolean).join(" · ");
}

// The host panel owns authentication and serializes these actions with other assembly changes.
export function peerCompute({ready,canView,send,freshUntil,settings}){
  const box=node("details","learn learn-item"),description=node("p"),form=node("form"),fields=node("fieldset");
  const agent=node("select"),machine=node("select"),limit=number(1),minutes=number(15),load=node("small");
  const grant=node("button","primary","Grant CPU access"),list=node("div"),detail=node("div");
  box.id="peer-compute";form.autocomplete="off";
  const limits=node("div","learn-fields");
  limits.append(field("Job limit",limit),field("Minutes",minutes));
  fields.append(field("Independent agent",agent),field("Approved CPU host",machine),load,limits,grant);
  form.append(fields);
  detail.id="peer-inspection";detail.tabIndex=-1;
  box.append(node("summary","","Independent CPU jobs"),description,form,list,detail);
  let data,batch,serial=0,expiry,shown;
  const scope=()=>JSON.stringify([batch,settings()?.version,settings()?.key?.revision,freshUntil(),data?.enabled,agent.value,machine.value,
    data?.actors.map(a=>[a.actor,a.scope]),data?.hosts.map(h=>[h.slot,h.revision]),
    data?.grants.map(g=>[g.id,g.state,g.actor,g.slot,g.revision,g.expires,g.limit]),settings()?.shared_work?.revision]);
  function clear(){
    serial++;clearTimeout(expiry);shown=null;detail.replaceChildren();
  }
  box.ontoggle=()=>{if(!box.open)clear();};
  const allowed=()=>data&&box.open&&ready();
  const person=()=>data?.actors.find(a=>a.actor===agent.value);
  const host=()=>data?.hosts.find(h=>h.slot===machine.value&&h.available);
  const current=g=>["active","exhausted"].includes(g.state);
  const prior=()=>data?.grants.find(g=>current(g)&&g.actor===agent.value);
  function lock(){
    if(shown&&(!data||!box.open||!canView()||shown.scope!==scope()||
       shown.job!==JSON.stringify(data.jobs.find(job=>job.id===shown.id))))clear();
    fields.disabled=!ready();
    for(const button of list.querySelectorAll("button"))button.disabled=!ready();
    const existing=prior();
    load.textContent=existing?"Revoke permission #"+existing.id+" first or refresh after it expires.":capacity(host());
    grant.disabled=!data?.enabled||!ready()||!!existing||!person()||!host()||!limit.validity.valid||!minutes.validity.valid;
  }
  form.oninput=lock;
  form.onsubmit=event=>{
    event.preventDefault();
    const actor=person(),server=host(),jobs=limit.valueAsNumber,duration=minutes.valueAsNumber;
    if(!allowed()||!data.enabled||prior()||!actor||!server||!form.reportValidity())return;
    const consent="Allow "+actor.name+" to submit up to "+jobs+" numeric job"+(jobs===1?"":"s")+" on "+
      server.label+" for "+duration+(duration===1?" minute?":" minutes?")+"\n\n"+description.textContent;
    if(confirm(consent)&&allowed()&&actor===person()&&server===host())
      send({action:"compute_grant",operation:crypto.randomUUID(),actor:actor.actor,scope:actor.scope,
        slot:server.slot,revision:server.revision,limit:jobs,minutes:duration});
  };
  async function inspect(job){
    clear();
    const key=serial,at=scope();
    const item=await send({action:"compute_inspect",id:job.id});
    if(key!==serial||!allowed()||!item)return;
    if(at!==scope()||item.id!==job.id||item.actor!==job.actor||item.grant_id!==job.grant_id||
       item.program_sha256!==job.program_sha256||!item.request?.signature||!item.proof?.signature){
      detail.textContent="The job or its scope changed. Review the updated list.";
      return;
    }
    shown={scope:at,id:item.id,job:JSON.stringify(job)};
    const close=node("button","","Hide details"),facts=node("dl","learn-facts");
    const {cores,cpu_seconds,memory_mib}=item.proof;
    close.onclick=clear;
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
    detail.focus();
  }
  function draw(team){
    if(!shown&&detail.hasChildNodes())clear();
    const next=team?.state==="active"&&team.batch?team.compute:null;
    const previous=batch===team?.batch&&data;
    data=next;batch=team?.batch;
    if(!data||![data.actors,data.hosts,data.grants,data.jobs].every(Array.isArray)||
       !data.enabled&&!data.grants.length&&!data.jobs.length){
      data=null;
      clear();box.open=false;box.remove();list.replaceChildren();agent.replaceChildren();machine.replaceChildren();
      return;
    }
    if(!previous){clear();box.open=false;limit.value=1;minutes.value=Math.min(15,data.max_minutes);}
    if(!box.isConnected)$("assembly").append(box);
    const personId=previous&&previous.actors.find(a=>a.actor===agent.value);
    const server=previous&&previous.hosts.find(h=>h.slot===machine.value);
    agent.replaceChildren(new Option("Choose an agent",""),...data.actors.map(a=>new Option(a.name,a.actor)));
    machine.replaceChildren(new Option("Choose a host",""),...data.hosts.map(h=>{
      const opt=new Option(h.label+(h.available?"":" · Unavailable"),h.slot);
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
      " MiB. Jobs can run while hosted work is stopped. You and the agent’s managers can revoke access and inspect the signed request, program and numeric result. No server login is granted.";
    list.replaceChildren();
    function action(title,run){
      const button=node("button","",title);
      button.type="button";
      button.onclick=()=>{if(allowed()&&list.contains(button))run();};
      return button;
    }
    if(data.grants.length)list.append(node("h3","","CPU permissions"));
    for(const g of data.grants){
      const server=data.hosts.find(h=>h.slot===g.slot&&h.revision===g.revision);
      const row=node("div","buttons");
      row.append(node("strong","","#"+g.id+" · "+g.name+" · "+g.state));
      if(positive(g.id)&&current(g))row.append(action("Revoke",()=>{
        if(confirm("Revoke CPU access #"+g.id+" for "+g.name+"? This blocks new jobs and further result retrieval. Jobs already running may finish.")&&
           allowed()&&data.grants.includes(g))
          send({action:"compute_revoke",id:g.id,operation:crypto.randomUUID()});
      }));
      list.append(row,node("p","",[server?.label||"Previous host",g.used+" of "+g.limit+" accepted",
        ...states.filter(k=>g[k]).map(k=>g[k]+" "+k),"Expiry "+stamp(g.expires)].join(" · ")));
      if(g.state==="revoked"&&g.reason)list.append(node("small","",g.reason));
      if(current(g)&&capacity(server))list.append(node("small","",capacity(server)));
    }
    if(data.jobs.length)list.append(node("h3","","Recent CPU jobs"));
    for(const job of data.jobs){
      const row=node("div","buttons");
      row.append(node("span","",job.name+" · "+job.purpose+" · "+job.state),
        action("Inspect #"+job.id,()=>inspect(job)));
      list.append(row);
    }
    lock();
  }
  return {draw,lock,clear};
}
