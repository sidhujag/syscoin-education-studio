import { $, node, statusText, button, ownedReader, localTimestamp as stamp } from "./ui.js";
import { dollars, hasReportedCost, operations } from "./learning.js";

const names={...operations,private_patch:"Prepare a private patch",ordinary:"Historical hosted model calls",helper:"Historical hosted child calls",
  tasks:"Reviewed tasks",unscored:"Other tasks",tools:"Tool adoptions",tool_runs:"Tool runs",
  voice:"Voice",studies:"Studies",compute:"Compute",rentals:"Rentals"};
const state={active:"Granted",paused:"Needs new approval",daily_limit:"Daily limit reached",budget_limit:"Budget limited",
  unavailable:"Target unavailable",private:"Private",pending:"Awaiting review",checked:"Awaiting approval",
  rejected:"Rejected",approved:"Approved",rolled_back:"Rolled back",withdrawn:"Withdrawn",failed:"Tests failed"};
const decision={next:"Next turn",objective:"Objective",measured:"Based on checks",submit:"Submitted",
  checked:"Checked",rejected:"Tests failed",reject:"Requested changes",endorse:"Signed off",
  approve:"Approved for Studio",rollback:"Rolled back",withdraw:"Withdrew"};
const money=n=>n==null?"Price unknown":dollars(n);

function line(heading,...fields){
  const item=node("p");
  item.append(node("strong","",heading),node("small","",fields.filter(Boolean).join(" · ")));
  return item;
}
function group(label,rows){
  const area=node("details");
  area.append(node("summary","",label+" · "+rows.length));
  area.append(...rows);
  return area;
}
function version(t){
  const scope=t.scope==="review"?"For review":t.shared?"Shared now":t.personal?"Personal use":"Inactive";
  const approval=t.review_changed||t.review_closed?"Review closed":
    t.state==="approved"&&!t.shared?"Previously approved":state[t.state];
  return line(t.name+" · v"+t.version,approval,scope,
    t.review_changed&&"Reporting line changed. Submit a new revision",
    t.review_closed&&"Check the latest version",
    t.awaiting&&(t.reviews_left===1?"Final review by ":"Next review by ")+(t.reviewer_name||t.awaiting),
    t.reviews_left>1&&t.reviews_left+" sign-offs left",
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
    hasReportedCost(r)&&dollars(r.reported_micros)+" reported"].filter(Boolean).join(" · ");
}

const repairState={checked:"Checked",mismatch:"Mismatch",unconfirmed:"Needs evidence"};
export function repairLabel(item){
  return "Calculation #"+item.work+" · "+repairState[item.status];
}

export function repairScope(item){
  return JSON.stringify([item.work,item.failed_work,item.repaired_version,item.failed_version,
    item.revision,item.status,item.method]);
}

function repairResults(item){
  const results=node("div","repair-results");
  const method={owner:"Owner examples",arithmetic:"Arithmetic checks",none:"Execution only"};
  results.append(node("small","","Work #"+item.failed_work+" · v"+item.failed_version+" → v"+item.repaired_version+
    " · "+method[item.method]));
  if(item.requirement)results.append(node("p","",item.requirement));
  if(!item.cases.length)results.append(node("p","","No saved results to compare."));
  for(const [index,test] of item.cases.entries()){
    const row=node("div","repair-result");
    const outcome=test.passed===true?"Matched":test.passed===false?"Mismatch":"Unchecked";
    row.append(node("strong","",(test.origin==="failure"?"Original failure":"Case "+index)+" · "+outcome));
    for(const [key,label] of [["input","Input"],["expected","Expected"],["actual",test.derived?"Derived":"Actual"]]){
      const value=Object.hasOwn(test,key)?JSON.stringify(test[key]):"Unavailable";
      row.append(node("small","",label),node("code","",value));
    }
    if(test.derived)row.append(node("small","derived","Derived from the saved formula without running it again."));
    results.append(row);
  }
  return results;
}

// This view only reads saved evidence for the two linked revisions.
export function reviewRepair({item,closed}){
  const dialog=node("dialog","learn review-editor repair-review"),title=node("h2","",repairLabel(item));
  dialog.setAttribute("aria-label","Calculation review");
  title.tabIndex=-1;title.autofocus=true;
  title.setAttribute("aria-live","polite");
  const body=node("div","review-body"),buttons=node("div","buttons"),form=node("form");
  form.method="dialog";
  body.tabIndex=0;
  body.append(title,repairResults(item));
  buttons.append(button("Close",()=>dialog.close()));
  form.append(body,buttons);dialog.append(form);
  let scope=repairScope(item);
  function update(data){
    const latest=data.calculation_repairs?.find(row=>row.work===item.work&&row.failed_work===item.failed_work);
    if(!latest){dialog.close();return;}
    const next=repairScope(latest);
    if(scope===next)return;
    scope=next;
    title.textContent=repairLabel(latest);
    body.lastElementChild.replaceWith(repairResults(latest));
  }
  dialog.onclose=()=>{dialog.remove();closed();};
  document.body.append(dialog);dialog.showModal();
  return {work:item.work,update,close:()=>dialog.close()};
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
  const calls=m.recent.map(r=>line("#"+r.turn+" · "+r.route,r.at&&stamp(r.at),r.step,r.status,r.effort+" effort",
    r.input_tokens==null||r.output_tokens==null?"Token count unknown":r.input_tokens+" in / "+r.output_tokens+" out",
    r.elapsed_ms!=null&&r.elapsed_ms+" ms",money(r.cost_micros)));
  const sections=[head,...data.attention.map(note=>node("p","inspection-note",note))];
  if(calls.length)sections.push(group("Historical hosted model receipts",calls));
  if(data.decisions.length)sections.push(group("Recorded decisions",data.decisions.map(choice)));
  if(data.tools.length)sections.push(group("Studio tool records",data.tools.map(version)));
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
  let generation=0,releaseFocus=null;
  function clear(){
    releaseFocus?.();releaseFocus=null;generation++;panel.open=false;status.textContent="";body.replaceChildren();refresh.disabled=false;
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
    statusText(status,"Checking…");
    // The exact member read owns only its disabled keyboard launcher.
    const begin=()=>{refresh.disabled=true;body.replaceChildren();};
    if(reader){releaseFocus=reader.close;reader.park(status,begin);}else begin();
    try{
      const data=await api("member-inspection",null,"&member="+encodeURIComponent(actor));
      if(!current())return;
      if(data.member!==actor)throw Error();
      reader?.beforeApply();
      body.replaceChildren(...report(data));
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
