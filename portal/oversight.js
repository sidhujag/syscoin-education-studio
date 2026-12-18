import { $, node } from "./ui.js";
import { dollars, operations } from "./learning.js";

const names={...operations,private_patch:"Prepare a private patch",ordinary:"Model calls",helper:"Child calls",
  tasks:"Reviewed tasks",unscored:"Other tasks",tools:"Tool adoptions",tool_runs:"Tool runs",
  voice:"Voice",studies:"Studies",compute:"Compute",rentals:"Rentals"};
const state={active:"Granted",daily_limit:"Daily limit reached",budget_limit:"Budget limited",
  unavailable:"Target unavailable",private:"Private",pending:"Awaiting review",checked:"Awaiting approval",
  rejected:"Rejected",approved:"Approved",rolled_back:"Rolled back",withdrawn:"Withdrawn",failed:"Tests failed"};
const decision={next:"Next turn",objective:"Objective",measured:"Based on checks",submit:"Submitted",
  checked:"Checked",rejected:"Rejected",approve:"Approved",rollback:"Rolled back",withdraw:"Withdrew"};
const stamp=t=>new Date(t*1000).toLocaleString();
const money=n=>n==null?"Price unknown":dollars(n);

function line(heading,...fields){
  const item=node("p");
  item.append(node("strong","",heading),node("small","",fields.filter(Boolean).join(" · ")));
  return item;
}
function group(label,rows,empty){
  const area=node("details");
  area.append(node("summary","",label+" · "+rows.length));
  if(!rows.length)area.append(node("p","",empty));
  else area.append(...rows);
  return area;
}
function version(t){
  const scope=t.scope==="review"?"For review":t.shared?"Shared now":t.personal?"Personal use":"Inactive";
  const approval=t.state==="approved"&&!t.shared?"Previously approved":state[t.state];
  return line(t.name+" · v"+t.version,approval,scope,
    t.tested!=null&&"Author tests "+t.passed+"/"+t.tested,
    t.independent&&"Independent "+t.independent.passed+"/"+t.independent.tested,
    t.regression&&(t.regression.tested?"Previous cases "+t.regression.passed+"/"+t.regression.tested:
      "Previous cases unavailable"),
    t.restored!=null&&(t.restored?"Restored v"+t.restored:"Disabled on rollback"),"ID "+t.id.slice(0,8));
}
function choice(item){
  const label=decision[item.action]||item.action;
  const title=item.kind==="model"?label+" · "+item.route:
    item.kind==="tool"?label+" tool "+item.tool+" v"+item.version:"Team assessment · "+label;
  return line(title,stamp(item.at));
}
function permission(p){
  return line("#"+p.id+" · "+names[p.action],state[p.status],p.team?"Team":"Individual",
    p.managed&&"Managed tasks",p.calls_left+" left in 24h window",
    p.max_micros?dollars(p.remaining_micros)+" left, up to "+dollars(p.max_micros)+" per call":null,
    "Expires "+stamp(p.expires_at));
}
function usageCost(r){
  if(!r.unknown)return money(r.reported_micros);
  const unpriced=r.unknown-(r.unallocated_attempts||0);
  return [unpriced&&unpriced+" unpriced",r.unallocated_attempts&&"Shared cost split unknown",
    r.reported_micros>0&&dollars(r.reported_micros)+" reported"].filter(Boolean).join(" · ");
}
function report(data){
  const m=data.model,s=data.settings;
  const mode=data.mode==="stopped"?"Stopped · one-off replies only":data.mode==="restart"?
    "Restart needed":m.available?"Selected model":"Unavailable";
  const access=[m.context==="full"?"Full context":"Current context",
    m.tools.includes("search_studio")?"Lookup on":"Lookup off",
    m.tools.includes("infer")?"Child calls on":"Child calls off"];
  const head=node("div","inspection-model");
  head.append(line(m.route,mode,m.effort+" effort",m.reason),node("small","",access.join(" · ")),
    node("small","","Saved voice "+s.voice+" · Memory "+s.recall));
  if(m.shared)head.append(node("small","","Studio calls in 24h · "+m.shared.calls+" of "+m.shared.limit));
  if(m.retry_at)head.append(node("p","inspection-note","All teams paused. Wait until "+stamp(m.retry_at)+" before retrying."));
  if(m.choices?.length)head.append(node("small","","Other approved models · "+m.choices.join(", ")));
  for(const check of m.checks){
    const task=check.task==="owner"?"Owner messages":check.task==="legacy"?"Earlier turns":check.task;
    head.append(node("small","",["Independent checks",check.route,check.effort&&check.effort+" effort",
      task,check.passed+"/"+check.checked].filter(Boolean).join(" · ")));
  }
  const permissions=data.permissions.map(permission);
  if(data.managed_cents!=null)permissions.unshift(line("Managed tasks",dollars(data.managed_cents*10000)+" available for this team"));
  const usage=data.usage.map(r=>line(names[r.kind]||r.kind,
    r.attempts+(r.attempts===1?" attempt":" attempts"),r.outcomes>0&&r.outcomes+(r.outcomes===1?" outcome":" outcomes"),
    r.negative>0&&r.negative+" negative",r.adopted>0&&r.adopted+" adopted",r.failed>0&&r.failed+" failed",
    (r.inputs>0||r.outputs>0||(!r.missing_usage&&r.inputs===0))&&r.inputs+" in / "+r.outputs+" out",
    r.seconds>0&&r.seconds+" seconds",r.missing_usage>0&&"Usage incomplete",
    r.pending>0&&r.pending+" pending",usageCost(r),
    r.held_micros>0&&dollars(r.held_micros)+" held",
    r.per_outcome_micros!=null&&(r.reported_micros>0&&!Number(r.per_outcome_micros)?
      "Under $0.000001 per outcome":dollars(r.per_outcome_micros)+" per outcome")));
  const costs=group("Usage and outcomes",usage,"No recorded usage.");
  if(usage.length)costs.querySelector("summary").after(node("p","","All recorded attempts. Categories can overlap."));
  const calls=m.recent.map(r=>line("#"+r.turn+" · "+r.route,r.at&&stamp(r.at),r.step,r.status,r.effort+" effort",
    r.input_tokens==null||r.output_tokens==null?"Token count unknown":r.input_tokens+" in / "+r.output_tokens+" out",
    r.elapsed_ms!=null&&r.elapsed_ms+" ms",money(r.cost_micros)));
  return [head,...data.attention.map(note=>node("p","inspection-note",note)),
    group("Recent calls",calls,"No model receipts yet."),
    group("Recent decisions",data.decisions.map(choice),"No recorded choices yet."),
    group("Executable tools",data.tools.map(version),"No executable tools."),
    group("Permissions",permissions,"No current operation grants."),costs];
}

// Deliberate read only. Closing, signing out and switching identities invalidate
// the request even if the owner returns to the same member before it resolves.
export function memberInspection(api,member){
  const panel=$("member-inspection"),status=$("inspection-status");
  const body=$("inspection-report"),refresh=$("inspection-refresh");
  let generation=0;
  function clear(){
    generation++;panel.open=false;status.textContent="";body.replaceChildren();refresh.disabled=false;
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
    refresh.disabled=true;status.textContent="Checking…";body.replaceChildren();
    try{
      const data=await api("member-inspection",null,"&member="+encodeURIComponent(actor));
      if(!current())return;
      if(data.member!==actor)throw Error();
      body.replaceChildren(...report(data));
      status.textContent="As of "+stamp(data.as_of);
    }catch{
      if(current())status.textContent="Couldn’t verify this profile. Refresh to retry.";
    }finally{
      if(current())refresh.disabled=false;
    }
  }
  panel.ontoggle=()=>panel.open?read():clear();
  refresh.onclick=read;
  $("profile-toggle").addEventListener("click",()=>{if($("person-more").hidden)clear();});
  return {show,reset};
}
