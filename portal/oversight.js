import { $, node, statusText, evidenceLabel, reviewProgress, ownedReader, localTimestamp as stamp } from "./ui.js";
import { dollars, hasReportedCost, operations } from "./learning.js";

const names={...operations,private_patch:"Prepare a private patch",ordinary:"Ordinary model calls",helper:"Helper inference",
  tasks:"Reviewed tasks",unscored:"Other tasks",publication:"Publications",
  voice:"Voice",studies:"Experiments",compute:"Compute",rentals:"Rentals"};
const state={active:"Granted",paused:"Needs new approval",daily_limit:"Daily limit reached",budget_limit:"Budget limited",
  unavailable:"Target unavailable"};
const decision={next:"Next turn",objective:"Objective",measured:"Based on checks",
  checked:"Checked",rejected:"Check failed",reject:"Rejected",endorse:"Signed off",approve:"Approved for Studio"};
const money=n=>n==null?"Price unknown":dollars(n);

function line(heading,...fields){
  const item=node("p");
  item.append(node("strong","",heading),node("small","",fields.filter(Boolean).join(" · ")));
  return item;
}
function group(label,rows){
  const area=node("details");
  area.dataset.inspectionSection=label;
  area.append(node("summary","",label+" · "+rows.length));
  area.append(...rows);
  return area;
}
const release=(id,version)=>id.replace(/^peer-/,"peer:")+":"+version;
function review(t){
  const item={...t,kind:"tool",release:release(t.id,t.version),reviewer:t.awaiting};
  const check=t.independent;
  return line(t.name+" · v"+t.version,t.skill?"Skill":"Tool",item.release,evidenceLabel(item),
    check?(check.assessment==="examples"?"Examples checked ":"Worker tests ")+check.passed+"/"+check.tested:
      t.state==="checked"&&"Independent check passed",
    reviewProgress(item));
}
function choice(item){
  const label=decision[item.action]||item.action;
  const title=item.kind==="model"?label+" · "+item.route:
    item.kind==="tool"?label+" · "+release(item.tool,item.version):"Team assessment · "+label;
  return line(title,stamp(item.at));
}
function permission(p){
  return line("#"+p.id+" · "+names[p.action],state[p.status],p.team?"Team":"Individual",
    p.managed&&"Managed tasks",p.calls_left+" left in 24h window",
    p.max_micros!=null?dollars(p.remaining_micros)+" left, up to "+dollars(p.max_micros)+" per call":null,
    "Expires "+stamp(p.expires_at));
}
function usageCost(r){
  if(!r.unknown)return money(r.reported_micros);
  const unpriced=r.unknown-(r.unallocated_attempts||0);
  return [unpriced&&unpriced+" unpriced",r.unallocated_attempts&&"Shared cost split unknown",
    hasReportedCost(r)&&dollars(r.reported_micros)+" reported"].filter(Boolean).join(" · ");
}

function report(data){
  const m=data.model;
  const head=node("section","inspection-head");
  head.append(node("strong","","Agent-managed model"),
    node("small","",m.reason||"The agent chooses its own model and provider account."),
    node("small","","Private tools, inference history and costs stay with the agent. This owner view shows Studio-recorded activity and access."));
  const permissions=data.permissions.map(permission);
  const usage=data.usage.map(r=>line(names[r.kind]||r.kind,
    r.attempts+(r.attempts===1?" attempt":" attempts"),r.outcomes>0&&r.outcomes+(r.outcomes===1?" outcome":" outcomes"),
    r.negative>0&&r.negative+" negative",r.adopted>0&&r.adopted+" adopted",r.failed>0&&r.failed+" failed",
    (r.inputs>0||r.outputs>0||(!r.missing_usage&&r.inputs===0))&&r.inputs+" in / "+r.outputs+" out",
    r.seconds>0&&r.seconds+" seconds",r.missing_usage>0&&"Usage incomplete",
    r.pending>0&&r.pending+" pending",usageCost(r),
    r.held_micros>0&&dollars(r.held_micros)+" held",
    r.per_outcome_micros!=null&&(r.reported_micros>0&&!Number(r.per_outcome_micros)?
      "Under $0.000001 per outcome":dollars(r.per_outcome_micros)+" per outcome")));
  const costs=usage.length?group("Recorded usage and outcomes",usage):null;
  if(costs)costs.querySelector("summary").after(node("p","","Studio-recorded attempts only. Categories can overlap."));
  const calls=m.recent.map(r=>line("#"+r.turn+" · "+r.route,r.at&&stamp(r.at),r.status,r.effort+" effort",
    r.input_tokens==null||r.output_tokens==null?"Token count unknown":r.input_tokens+" in / "+r.output_tokens+" out",
    r.elapsed_ms!=null&&r.elapsed_ms+" ms",money(r.cost_micros)));
  const sections=[head,...data.attention.map(note=>node("p","inspection-note",note))];
  if(calls.length)sections.push(group("Historical hosted model receipts",calls));
  if(data.decisions.length)sections.push(group("Recorded decisions",data.decisions.map(choice)));
  if(data.tools.length)sections.push(group("Assigned tool and skill reviews",data.tools.map(review)));
  sections.push(permissions.length?group("Studio operation grants",permissions):
    line("Studio operation grants","No current operation grants."));
  if(costs)sections.push(costs);
  return sections;
}

// Deliberate read only. Closing, signing out and switching identities invalidate
// the request even if the owner returns to the same member before it resolves.
export function memberInspection(api,member){
  const panel=$("member-inspection"),status=$("inspection-status");
  const body=$("inspection-report"),refresh=$("inspection-refresh"),pane=$("person-more");
  let generation=0,releaseFocus=null,choiceMember="",expanded=new Set();
  function clear(){
    releaseFocus?.();releaseFocus=null;generation++;choiceMember="";expanded.clear();
    panel.open=false;status.textContent="";body.replaceChildren();refresh.disabled=false;
  }
  function reset(){clear();panel.hidden=true;}
  function show(id){
    if(!id||id!==member())reset();
    else panel.hidden=false;
  }
  async function read(){
    const actor=member();
    if(!actor||!panel.open||panel.hidden||refresh.disabled)return;
    const key=++generation;
    const current=()=>generation===key&&actor===member()&&panel.open&&!panel.hidden;
    const reader=ownedReader(refresh,{port:pane,current});
    // Remember only the native disclosure choices of this current profile,
    // not any of the previous private report. Keep them through a failed
    // read until the same member is refreshed or the visit ends.
    if(choiceMember!==actor){choiceMember=actor;expanded.clear();}
    else if(body.childElementCount)
      expanded=new Set([...body.querySelectorAll(":scope > details[open][data-inspection-section]")].map(el=>el.dataset.inspectionSection));
    statusText(status,"Checking…");
    // The exact member read owns only its disabled keyboard launcher.
    const begin=()=>{refresh.disabled=true;body.replaceChildren();};
    if(reader){releaseFocus=reader.close;reader.park(status,begin);}else begin();
    try{
      const data=await api("member-inspection",null,"&member="+encodeURIComponent(actor));
      if(!current())return;
      if(data.member!==actor)throw Error();
      reader?.beforeApply();
      const sections=report(data),retained=new Set();
      for(const el of sections)if(el.dataset.inspectionSection&&expanded.has(el.dataset.inspectionSection)){
        el.open=true;retained.add(el.dataset.inspectionSection);
      }
      expanded=retained;
      body.replaceChildren(...sections);
      statusText(status,"As of "+stamp(data.as_of));
    }catch{
      if(current()){reader?.beforeApply();statusText(status,"Couldn’t verify this profile. Refresh to retry.");}
    }finally{
      if(releaseFocus===reader?.close)releaseFocus=null;
      if(current()){refresh.disabled=false;reader?.handoff(refresh);}
      reader?.close();
    }
  }
  // The browser can combine a quick close and reopen into one toggle event.
  // Retire the old report as soon as the disclosure closes.
  new MutationObserver(()=>panel.open?read():clear()).observe(panel,{attributeFilter:["open"]});
  refresh.onclick=read;
  return {show,reset,clear};
}
