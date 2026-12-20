import { $, node, waitTime, showProgress } from "./ui.js";

export const operations={
  draft_pr:"Open a draft pull request",social_read:"Read social activity",publish:"Publish a post",
  correct:"Correct a post",rpc_rollout:"Roll out an RPC update",
  service_read:"Read from a service",service_write:"Write to a service",service_compute:"Run service compute",
  email_reply:"Reply to an inquiry",email_send:"Email an opted-in contact"
};
const email=action=>action==="email_reply"||action==="email_send";
const date=seconds=>new Date(seconds*1000).toLocaleString();
export function dollars(micros){
  if(micros==null)return "Unknown";
  const digits=String(micros).padStart(7,"0");
  return "$"+digits.slice(0,-6).replace(/\B(?=(\d{3})+(?!\d))/g,",")+"."+
    digits.slice(-6).replace(/0+$/,"").padEnd(2,"0");
}
const unitCost=(amount,spent)=>spent>0&&amount===0?"Less than $0.000001":dollars(amount);
const label=s=>String(s||"").replaceAll("_"," ");
const identity=(people,id)=>people.has(id)?people.get(id).name+" ("+id+")":id;
const receiptMember=(people,row)=>row.member==null?"Multiple members":identity(people,row.member);
const scope=(people,actor,team)=>identity(people,actor)+(team?" and their team":" only");
const roster=data=>new Map(data.roster.map(person=>[person.id,person]));
function signature(people){
  return JSON.stringify([...people].map(([id,p])=>[id,p.name,p.role,p.manager_id||""]).sort());
}
function branch(people,actor,team){
  const ids=new Set([actor]);
  if(team){
    const children=new Map();
    for(const p of people.values()){
      if(!children.has(p.manager_id))children.set(p.manager_id,[]);
      children.get(p.manager_id).push(p.id);
    }
    for(const id of ids)for(const child of children.get(id)||[])ids.add(child);
  }
  return [...ids].sort();
}
function audience(ids){
  return ids.length+(ids.length===1?" person":" people")+" · "+ids.join(", ");
}
const brief=(title,copy)=>node("p","",title+" · "+copy);
const note=copy=>node("small","",copy);
function button(title,click,style=""){
  const b=node("button",style,title);
  b.type="button"; b.onclick=click;
  return b;
}
function detail(title,subtitle){
  const box=node("details","learn-item"),top=node("summary");
  top.append(node("strong","",title));
  if(subtitle)top.append(note(subtitle));
  box.append(top);
  return box;
}
function facts(rows){
  const dl=node("dl","learn-facts");
  for(const [name,value] of rows){
    if(value!=null&&value!=="")dl.append(node("dt","",name),node("dd","",value));
  }
  return dl;
}
function quantity(data){
  if(!data||!data.denominator)return "No sample";
  const rate=(data.numerator*100/data.denominator).toLocaleString(undefined,{maximumFractionDigits:2});
  return data.numerator+" of "+data.denominator+" ("+rate+"%)";
}
function comparison(box,data){
  const result=value=>!value?"Inconclusive":value.missing?
    value.numerator+" of "+value.denominator+" · "+value.missing+" missing · inconclusive":quantity(value);
  const pair=(key,format=result)=>[data.baseline,data.observed].map(row=>format(row[key])).join(" → ");
  const changed=data.differences;
  box.append(brief("Baseline → current cohort",data.baseline_study?"Baseline study #"+data.baseline_study:
    "Earlier study design unknown"),facts([
    ["Reported attempts",pair("attempts",n=>n??"Inconclusive")],
    ["Completed setup",pair("onboarding_completion")],["Reopened questions",pair("repeat_questions")],
    ["Returned in week two",pair("return_7d")],["Reported study cost",pair("cost_micros",dollars)]
  ]));
  if(changed.length)box.append(note("Recorded differences include "+changed.join(", ")+"."));
  box.append(note(changed.length>1?"Several inputs differ. This comparison cannot isolate their effects.":
    "This comparison cannot establish what caused a change."));
}
function micros(field){
  const raw=field.value.trim();
  if(!raw&&!field.required)return null;
  const [whole,part=""]=raw.split(".");
  const value=Number(whole+part.padEnd(6,"0"));
  return /^\d+(\.\d{1,6})?$/.test(raw)&&Number.isSafeInteger(value)?value:NaN;
}
function field(parent,name,title,kind="text",initial=""){
  const wrap=node("label","",title),el=node(kind==="select"?"select":"input");
  el.name=name;el.required=true;
  if(kind==="select")el.add(new Option("Choose…",""));
  else{
    el.type=kind==="number"?"number":"text";
    el.value=initial;el.maxLength=240;
    if(kind==="number"){el.min="0";el.max="9007199254740991";el.inputMode="numeric";}
    if(kind==="usd"){el.inputMode="decimal";el.pattern="[0-9]+([.][0-9]{1,6})?";}
  }
  wrap.append(el);parent.append(wrap);
  return el;
}
function confirmation(area,name,title){
  const wrap=node("label","consent"),box=node("input");
  box.name=name;box.type="checkbox";wrap.append(box,title);area.append(wrap);
  return box;
}
function editor(title,save,commit,build){
  const box=detail(title),form=node("form"),area=node("fieldset"),submit=node("button","primary",save);
  form.autocomplete="off";
  const collect=build(area);
  function valid(){
    submit.disabled=!collect();
  }
  form.oninput=form.onchange=valid;
  form.onkeydown=e=>{if(e.key==="Enter"&&e.target.tagName==="INPUT")e.preventDefault();};
  form.onsubmit=e=>{
    e.preventDefault();
    const request=collect();
    if(request&&e.submitter===submit&&!submit.disabled)commit(request[0],request[1],request[2],form);
  };
  area.append(submit);form.append(area);box.append(form);valid();
  return box;
}
function referenceField(area,name="source_ref"){
  const ref=field(area,name,"Report reference");
  ref.placeholder="e.g. onboarding-es-07";ref.maxLength=100;
  return ()=>{
    const value=ref.value.trim();
    return /^[\p{L}\p{N}_][\p{L}\p{N}_ .:/#-]{1,99}$/u.test(value)&&!value.includes("://")?value:null;
  };
}
function expenseFields(area){
  const shared=detail("Shared invoice or allocation");
  const ref=field(shared,"expense_ref","Invoice reference (optional)");
  ref.maxLength=100;ref.required=false;
  const share=field(shared,"allocation","This study’s share in USD (optional)","usd");share.required=false;
  shared.append(note("Enter the full invoice as cost. Use one invoice reference across reports. "+
    "Leave the share blank to count the invoice once across metrics. If splitting, specify a share on every report. "+
    "If Studio already recorded the charge, enter usage: followed by the usage reference, e.g. usage:turn:12."));
  area.append(shared);
  return amount=>{
    const expense_ref=ref.value.trim(),allocation_micros=micros(share);
    if(!expense_ref&&allocation_micros==null)return {};
    if(!/^[\p{L}\p{N}_][\p{L}\p{N}_ .:/#-]{1,99}$/u.test(expense_ref)||expense_ref.includes("://")||
       (allocation_micros!=null&&(!Number.isSafeInteger(allocation_micros)||amount==null||allocation_micros>amount)))return;
    return allocation_micros==null?{expense_ref}:{expense_ref,allocation_micros};
  };
}
function allocationText(fields){
  if(!fields.expense_ref)return "";
  const split=fields.allocation_micros;
  return "\nInvoice "+fields.expense_ref+(split==null?" · Shared in full":" · Study share "+dollars(split));
}
function finalCost(item,commit){
  return editor("Record final cost","Confirm cost",commit,area=>{
    area.append(note("Record the total once. Enter 0 only for confirmed free work. Leave it blank if unknown."));
    const cost=field(area,"cost","Final cost in USD","usd"),reference=referenceField(area);
    area.append(note("Use an aggregate reference without names or links. Recording a cost resets reviews."));
    const invoice=expenseFields(area);
    return ()=>{
      const source_ref=reference(),cost_micros=micros(cost);
      const fields=invoice(cost_micros);
      if(!source_ref||!Number.isSafeInteger(cost_micros)||!fields)return;
      return [{action:"observe",id:item.id,revision:item.revision,source_ref,cost_micros,...fields},
        "Record a final cost of "+dollars(cost_micros)+" for #"+item.id+" · "+item.title+"?\n"+
        item.subject+" · "+source_ref+allocationText(fields)+"\nThis resets reviews."+
        ((fields.allocation_micros??cost_micros)>item.budget_micros?" The amount exceeds the budget and stops this experiment.":"")];
    };
  });
}
function observe(item,commit,now){
  return editor("Add observation","Record observation",commit,area=>{
    area.append(note("One aggregate report for "+item.subject+". Use a unique reference. Leave out names, links and raw records."));
    const pair=node("div","learn-fields");area.append(pair);
    const n=field(pair,"numerator","Matching outcomes","number"),d=field(pair,"denominator","Total observed","number");
    d.min="1";n.max=d.max=String(1e9-item.observed.denominator-item.observed.missing);
    const reference=referenceField(area);
    const cost=field(area,"cost","Cost in USD (optional)","usd");cost.required=false;cost.placeholder="Unknown";
    const invoice=expenseFields(area);
    const warning=note("");area.append(warning);
    return ()=>{
      if(now()<item.start||now()>=item.end){
        warning.textContent="Outside the observation window. Refresh to check this experiment.";
        return;
      }
      const numerator=n.valueAsNumber,denominator=d.valueAsNumber,source_ref=reference(),cost_micros=micros(cost);
      n.setCustomValidity(numerator>denominator?"Outcomes cannot exceed the total.":"");
      const fields=invoice(cost_micros);
      if(!source_ref||!n.validity.valid||!d.validity.valid||Number.isNaN(cost_micros)||!fields)return;
      return [{action:"observe",id:item.id,revision:item.revision,numerator,denominator,source_ref,cost_micros,...fields},
        "Record "+numerator+" of "+denominator+" for #"+item.id+" · "+item.title+"?\n"+
        item.subject+" · "+item.metric+"\nReport "+source_ref+" · Cost "+dollars(cost_micros)+allocationText(fields)];
    };
  });
}
function study(item,people,ask,commit,now){
  const active=["proposed","running","review"].includes(item.status);
  const lead=identity(people,item.lead_id), includes=item.conflicts||[];
  const needsCost=!item.simulated&&item.source==="community"&&item.status==="review"&&now()>=item.end&&
    item.budget_micros!=null&&item.spend_micros===null;
  const state=(item.simulated?"Simulation · ":"")+label(item.status);
  const box=detail("#"+item.id+" · "+item.title,state+" · "+item.subject+
    (needsCost?" · Cost unconfirmed":"")+
    (active&&includes.length?" · Overlap needs review":""));
  if(item.simulated)box.append(note("Simulated exercise. Excluded from measured results."));
  const version=item.deployment,work=item.deliverable;
  box.append(facts([
    ["Lead",lead],["Hypothesis",item.hypothesis],["Cohort",item.subject],
    ["Metric",[label(item.metric),item.unit].filter(Boolean).join(" · ")],["Source",item.source==="owner"?"Owner report":label(item.source)],
    ["Window",date(item.start)+" – "+date(item.end)],["Minimum sample",item.minimum],
    ["Target",item.threshold!=null?(item.direction==="down"?"Decrease":"Increase")+" by "+item.threshold+" percentage points":null],
    ...(item.simulated?[]:[["Baseline",quantity(item.baseline)],["Baseline source",label(item.baseline_source)],
      ["Observed",quantity(item.observed)],
      ["Change",item.change_pp==null?null:(item.change_pp>0?"+":"")+item.change_pp+
        " percentage points · target "+(item.meets_threshold?"met":"missed")],
      ["Missing at baseline",item.baseline?.missing],["Missing now",item.observed?.missing],
      ["Evidence",item.verified?"Verified":"Unverified"],["Budget",item.budget_micros==null?null:dollars(item.budget_micros)],
      ["Spent",dollars(item.spend_micros)],
      ["Baseline per success",item.baseline_cost_per_success_micros==null?null:
        unitCost(item.baseline_cost_per_success_micros,item.baseline_cost_micros)],
      ["Cost per success",unitCost(item.cost_per_success_micros,item.spend_micros)],
      ["Artifact",item.evidence_verified==null?null:item.evidence_verified?"Verified":"Unverified"],
      ["Deliverable",work?[work.kind,work.title,work.version?"v"+work.version:null].filter(Boolean).join(" · "):null],
      ["Deployment",version?version.repo+" · "+version.tag+" · "+version.environment:null],
      ["Release commit",version?.release],
      ["Observed deployment",version?"#"+version.id+" · PR #"+version.pull+" · "+date(version.observed_at):null],
      ["Method",item.method],
      ["Method version",item.method_version||null],["Method use",label(item.method_use)],
      ["Reused from",item.reused_from?"Experiment #"+item.reused_from:null]]),
    ["Stop rule",item.stop_rule],["Decision",label(item.decision)],["Reason",item.reason],["Lesson",item.lesson]
  ]));
  if(!item.simulated&&version)box.append(note("Studio observed this deployment by the start of the study. The comparison alone cannot establish what caused a change."));
  if(!item.simulated&&item.comparison)comparison(box,item.comparison);
  if(!item.simulated&&item.developer){
    const d=item.developer,p=d.protocol;
    const counts=group=>group.enrolled==null?"No sample":
      group.attempts+"/"+group.enrolled+" witnessed · "+group.builds+" built · "+group.recorded+" returned";
    box.append(brief("Verified local exercises",p.sample),facts([
      ["Earlier cohort",counts(d.baseline)],["Current cohort",counts(d.observed)],
      ["Elapsed",Math.floor(d.elapsed_seconds/3600)+" hours"],["Owner study actions",d.owner_study_actions],
      ["Build requirement",p.coverage_percent+"% observed · at least "+p.completion_floor_percent+"% built"],
      ["Return task","Diagnose a new transaction batch on the same build after 24 hours and before day seven"]
    ]));
    if(d.observed.reason)box.append(note(d.observed.reason));
    if(d.retired)box.append(note("A later verified repeat retired this recommendation. The original decision stays in the history."));
    if(item.completion_regressed)box.append(note("The number or share of successful builders fell. Higher retention alone cannot support adoption."));
    box.append(note("Local exercises use offline data. They do not establish testnet activity or causation."));
  }else if(item.metric==="return_7d"){
    box.append(note("A community follow-up records a voluntary visit. It does not verify a build or developer retention."));
  }
  const reading=item.exposure;
  if(reading){
    const measure=reading.metric==="return_7d"?"returned in week two":"reported completing setup";
    box.append(brief("Tutorial v"+reading.revision+" · optional reading confirmations",
      reading.status==="observed"?reading.confirmed+" people confirmed reading. "+reading.numerator+" of "+
        reading.denominator+" readers who started "+measure+". This comparison cannot establish cause.":
        reading.status==="pending"?"Waiting for the study to close.":"Too few complete observations for a reader comparison."));
    if(reading.prior)box.append(note("Earlier experiment #"+reading.prior.study+" · method v"+reading.prior.method_version+
      " · "+reading.prior.numerator+" of "+reading.prior.denominator+" "+measure+"."));
    if(reading.rpc)box.append(note("Operations observed zkSYS testnet block "+reading.rpc.head+" on "+
      date(reading.rpc.checked_at)+". This sample does not verify participant activity."));
  }
  for(const r of item.reviewers||[])box.append(brief(r.name,[label(r.decision),r.reason].filter(Boolean).join(" · ")));
  const others=includes.map(id=>"#"+id).join(", ");
  if(others)box.append(brief("Overlap",others));
  const buttons=node("div","buttons");
  const question=(others&&active?"Please review the overlap with "+others+" and suggest how to separate the cohorts for ":
    "What does the evidence show for ")+"experiment #"+item.id+" — "+item.title+"?";
  for(const actor of new Set(["coordinator",item.lead_id])){
    if(people.has(actor))buttons.append(button(actor==="coordinator"?"Ask "+people.get(actor).name:"Ask lead",()=>ask(actor,question)));
  }
  box.append(buttons);
  if(item.status==="running"&&item.source==="owner"&&!item.simulated)box.append(observe(item,commit,now));
  if(needsCost)box.append(finalCost(item,commit));
  // A reviewed rejection is a completed result. An early stop has no result to withdraw.
  const withdraw=item.decision!=="stop"&&(["kept","revised","inconclusive"].includes(item.status)||
    (item.status==="stopped"&&item.decision==="reject"));
  if(active||withdraw){
    const action=withdraw?"Withdraw result":"Stop experiment";
    box.append(editor(action,action,commit,area=>{
      const effect="Studio will stop using this result and its lesson. Related experiments may lose their findings.";
      if(withdraw)area.append(note(effect));
      const why=field(area,"reason",withdraw?"Reason for withdrawal":"Reason for stopping");
      why.maxLength=500;
      return ()=>why.value.trim()&&[{action:"stop_study",id:item.id,revision:item.revision,reason:why.value.trim()},
        (withdraw?"Withdraw result for #":"Stop #")+item.id+" · "+item.title+"?\n"+item.subject+"\n"+
          why.value.trim()+(withdraw?"\n"+effect:""),withdraw];
    }));
  }
  return box;
}
function progressView(progress,findings){
  const {studies:s,owner_wait:w}=progress;
  const headline=[s?.running&&s.running+" running",s?.review&&s.review+" in review",
    w?.open&&w.open+" waiting on you"].filter(Boolean);
  const box=detail("Studies and decisions",headline.join(" · "));
  if(s||findings)box.append(facts([
    ["Proposed",s?.proposed],["Running",s?.running],["In review",s?.review],
    ["Verified findings",findings?.outcomes],["Of those, negative",findings?.negative],
    ["Adopted",findings?.adopted]
  ]));
  if(w){
    box.append(facts([
      ["Waiting on you",w.open],["Oldest wait",w.oldest_seconds==null?null:waitTime(w.oldest_seconds)],
      ["Answered in 30 days",w.answered_30d],
      ["Average wait",w.mean_seconds_30d==null?null:waitTime(w.mean_seconds_30d)],
      ["Superseded in 30 days",w.superseded_30d||null],["Unavailable",w.unavailable||null]
    ]),note("The average covers questions you answered in the last 30 days. Open Work to review decisions."));
  }
  return box;
}
function objectiveView(data,people,commit){
  const box=detail("Cost by objective","USD · Includes failed attempts and retries");
  box.append(note("The average uses independently verified results. A pending attempt or missing price keeps it unknown. "+
    "Each receipt counts once. Use separate invoice references only for additional expenses."));
  for(const row of data.objectives){
    const title=row.current?"Current objective":row.objective==="unattributed"?"Unattributed":"Prior or connected objective";
    const result=row.outcomes?unitCost(row.per_outcome_micros,row.reported_micros):null;
    const item=detail(title,result?result+" per verified result":"No verified results");
    item.append(facts([
      ["ID",row.objective],["Attempts",row.attempts],["Failed or interrupted",row.failed||null],
      ["Pending",row.pending||null],["Charges",row.charges],["Known costs",dollars(row.reported_micros)],
      ["Prices unconfirmed",row.unknown||null],["Additional hold",row.held_micros?dollars(row.held_micros):null],
      ["Verified results",row.outcomes],["Per verified result",result],
      ["Measured tokens",row.inputs+" in · "+row.outputs+" out"],["Live seconds",row.seconds||null],
      ["Missing usage",row.missing_usage||null],
      ...Object.entries(row.kinds).map(([k,n])=>[label(k),n])
    ]));
    box.append(item);
  }
  if(data.confirmed_usage?.length){
    const list=detail("Recent confirmed charges","References for study invoices");
    list.append(note("To use an existing charge in a study, copy its full invoice reference and amount."));
    for(const row of data.confirmed_usage)
      list.append(facts([["Invoice reference","usage:"+row.usage_ref],["Cost",dollars(row.cost_micros)],
        ["Member",receiptMember(people,row)],["Started",date(row.started)],["Objective",row.objective]]));
    box.append(list);
  }
  if(data.unpriced_studies?.length)box.append(editor("Record a late study invoice","Confirm invoice",commit,area=>{
    const item=field(area,"price_study","Study","select");
    for(const id of data.unpriced_studies){
      const study=data.studies.find(row=>row.id===id);
      item.add(new Option("#"+id+(study?" · "+study.title:""),id));
    }
    const reference=referenceField(area,"price_ref");
    const cost=field(area,"price_total","Confirmed total in USD","usd");
    area.append(note("Use the original report reference. The final amount updates accounting across all metrics "+
      "on the same invoice. The original study evidence and decisions stay unchanged."));
    return ()=>{
      const id=Number(item.value),source_ref=reference(),cost_micros=micros(cost);
      if(!data.unpriced_studies.includes(id)||!source_ref||!Number.isSafeInteger(cost_micros))return;
      return [{action:"study_price",id,source_ref,cost_micros},
        "Record "+dollars(cost_micros)+" for the invoice on study #"+id+" · "+source_ref+"? This price is final."];
    };
  }));
  if(data.unpriced?.length)box.append(editor("Record a missing price","Confirm price",commit,area=>{
    const usage=field(area,"usage_ref","Usage reference","select");
    for(const row of data.unpriced)
      usage.add(new Option(row.usage_ref+" · "+receiptMember(people,row)+" · "+label(row.kind),row.usage_ref));
    const earlier=data.unpriced.length===50?field(area,"earlier_usage","Other usage reference (optional)"):null;
    if(earlier){earlier.required=false;usage.required=false;}
    const cost=field(area,"receipt_cost","Confirmed cost in USD","usd");
    area.append(note("Showing up to 50 recent unpriced uses. Enter only the final price for this usage. "+
      "Use zero for confirmed free work. Recording a receipt cannot authorize spending or rerun work."));
    return ()=>{
      const usage_ref=earlier?.value.trim()||usage.value,cost_micros=micros(cost);
      if(!usage_ref||!Number.isSafeInteger(cost_micros))return;
      return [{action:"cost_receipt",usage_ref,cost_micros},
        "Record "+dollars(cost_micros)+" for "+usage_ref+"? This receipt is final."];
    };
  }));
  return box;
}
function costView(costs,people){
  const box=detail("Cost per outcome","All recorded attempts · USD");
  box.append(note("Each category includes failed attempts. Costs can overlap across categories. "+
    "An average needs every price. Amounts use recorded expenses only. Calls and time have no estimated price."));
  const kinds={
    studies:["Study findings","Verified findings","Lead"],
    tasks:["Managed tasks with criteria","Verified tasks","Member"],
    unscored:["Other managed tasks",null,"Member"],
    tools:["Shared tools","Current adoptions","Author"],
    ordinary:["Ordinary model calls",null,"Member"],helper:["Helper inference",null,"Member"],
    voice:["Voice calls",null,"Member"],compute:["Compute executions",null,"Member"],
    rentals:["Compute leases",null,"Member"],tool_runs:["Tool executions",null,"Member"]
  };
  for(const [key,c] of Object.entries(costs)){
    const [title,outcome,role]=kinds[key]||[operations[key]||label(key),"Confirmed operations","Member"];
    const price=r=>r.unknown&&!r.reported_micros?"Unknown":dollars(r.reported_micros);
    const line=r=>facts([
      ["Attempts",r.attempts],[key==="studies"?"Stopped":"Failed or cancelled",r.failed||null],
      ["Pending",r.pending||null],[outcome,outcome?r.outcomes:null],
      [key==="studies"?"Negative findings":"With negative findings",r.negative||null],
      ["Decisions to adopt",r.adopted||null],["Verified repeats",r.repeats||null],
      ["Measured improvements",r.improved||null],
      [["tasks","unscored"].includes(key)?"Peak reports":"Reported",price(r)],
      ["Charges",r.charges||null],["Shared invoices",r.shared_invoices||null],
      ["Includes existing charges",r.linked_charges||null],
      ["Unallocated",r.unallocated_micros?dollars(r.unallocated_micros):null],
      ["Input tokens",r.inputs||null],["Output tokens",r.outputs||null],
      ["Live seconds",r.seconds||null],["Missing usage",r.missing_usage||null],
      ["Costs unknown",r.unknown-(r.unallocated_attempts||0)||null],
      ["Attempts with unknown shares",r.unallocated_attempts||null],
      ["Additional hold",r.held_micros?dollars(r.held_micros):null],
      ["Per outcome",r.outcomes?unitCost(r.per_outcome_micros,r.reported_micros):null],
      ["Per adoption",r.adopted?unitCost(r.per_adoption_micros,r.reported_micros):null]
    ]);
    const section=detail(title,c.outcomes?c.per_outcome_micros==null?"Cost unconfirmed":
      unitCost(c.per_outcome_micros,c.reported_micros)+" per outcome":
      outcome?"No confirmed outcome":"Unscored");
    section.append(line(c));
    if(key==="tools")section.append(note("These are internal adoptions. Timing and priority credits have no dollar price."));
    if(["tasks","unscored"].includes(key))section.append(note("Each task uses its highest provider report. A missing or lower final amount remains unconfirmed."));
    for(const m of c.members){
      const member=detail(role+" · "+identity(people,m.member),m.unallocated_attempts?"Shared cost split unknown":price(m));
      member.append(line(m));section.append(member);
    }
    box.append(section);
  }
  return box;
}
function studies(body,data,people,commit,now,ask){
  const current=[],history=[];
  for(const item of data.studies){
    const open=["proposed","running","review"].includes(item.status);
    (open?current:history).push(study(item,people,ask,commit,now));
  }
  if(data.progress?.studies||data.progress?.owner_wait)body.append(progressView(data.progress,data.costs?.studies));
  if(current.length)body.append(node("h3","","Current"),...current);
  if(data.objectives?.length)body.append(objectiveView(data,people,commit));
  if(data.costs&&Object.keys(data.costs).length)body.append(costView(data.costs,people));
  if(data.outcomes?.length){
    body.append(node("h3","","Outcomes"));
    for(const outcome of data.outcomes){
      const row=detail(outcome.title,[label(outcome.status),label(outcome.source)].filter(Boolean).join(" · "));
      if(outcome.detail)row.append(node("p","",outcome.detail));
      body.append(row);
    }
  }
  if(history.length)body.append(node("h3","","Past experiments"),...history);
  if(!body.childElementCount)body.append(node("p","","No experiments or outcomes yet."+
    (people.has("coordinator")?" Ask the coordinator about a question you want the team to test.":"")));
}

const permissionName=t=>t.initiative?"Propose a private patch":
  t.action==="draft_pr"&&t.target?.startsWith("draft-revision:")?"Publish a reviewed draft correction":
    operations[t.action]||label(t.action);
function patchFields(area){
  const section=node("fieldset");section.hidden=section.disabled=true;area.append(section);
  const category=field(section,"category","Category","select"),goal=field(section,"goal","Goal");
  const count=field(section,"proposals","Total proposals, including declines","number","1");
  count.min="1";count.max="10";
  const attempts=field(section,"attempts","If checks fail","select");
  attempts.add(new Option("Stop after one attempt","1"));
  attempts.add(new Option("Allow one repair","2"));
  const cost=note("");section.append(cost);
  const confirmed=confirmation(section,"private_patch","I approve source sharing with the model and the cost of isolated tests.");
  section.oninput=e=>{if(e.target!==confirmed)confirmed.checked=false;};
  return {
    clear(){confirmed.checked=false;},
    reset(spec){
      section.hidden=section.disabled=!spec;
      category.replaceChildren(new Option("Choose…",""));
      for(const name of spec?.categories||[])category.add(new Option(name,name));
      goal.value="";count.value=attempts.value="1";confirmed.checked=false;
    },
    collect(spec){
      const proposals=count.valueAsNumber,tries=Number(attempts.value);
      cost.textContent="Independent Engineering review first. Each approved job uses up to "+spec.calls+
        " coding calls from the current plan and "+spec.phases*tries+" paid Sandbox starts. Only the owner can accept a tested patch. No publication.";
      if(!goal.value.trim()||!category.value||!count.validity.valid||!attempts.value||!confirmed.checked)return;
      return {category:category.value,goal:goal.value.trim(),proposals,attempts:tries,confirm_source:true,confirm_sandbox:true};
    }
  };
}
const managedService=action=>["service_read","service_compute"].includes(action);
const managedScope="Approved members can also use this service in their managed tasks under the same limits. Only the parent can request it for helpers.";

function grantForm(targets,people,commit,now,token,independent){
  const managed=action=>!independent&&managedService(action);
  return editor("New permission","Review permission",commit,area=>{
    const selection=field(area,"target","Action and target","select");
    targets.forEach((t,i)=>selection.add(new Option(permissionName(t)+" · "+t.label,String(i))));
    const description=note("");area.append(description);
    const actor=field(area,"actor","Member","select");
    const team=confirmation(area,"team","Include all current reports"),include=team.parentNode;
    const who=note("");who.setAttribute("role","status");
    area.append(who);
    const peopleList=[...people.values()].filter(p=>!p.simulated).sort((a,b)=>a.name.localeCompare(b.name));
    function chooseMember(){
      const target=targets[selection.value],previous=actor.value;
      actor.replaceChildren(new Option("Choose…",""));
      for(const p of peopleList){
        if(target?.operator&&target.operator!==p.id){
          if(email(target.action)||p.rank==="staff")continue;
          const ids=branch(people,p.id,true);
          if(!ids.includes(target.operator)||ids.some(id=>people.get(id).simulated))continue;
        }
        actor.add(new Option(identity(people,p.id)+" · "+p.role,p.id));
      }
      actor.value=target?.operator||previous;
      actor.parentNode.hidden=email(target?.action);
      if(target?.operator)team.checked=false;
      if(!actor.value){actor.value="";team.checked=false;}
      const info=[];
      if(target?.initiative){
        const spec=target.initiative;
        info.push(spec.repo,spec.base,spec.checks,spec.model,"Only during this Start");
      }else if(target){
        info.push(permissionName(target),target.label);
        if(!target.label.includes(target.target)&&!target.action.startsWith("service_")&&!email(target.action))info.push(target.target);
        info.push("Minimum per action "+dollars(target.minimum_micros));
        if(target.operator)info.push("Requires "+identity(people,target.operator));
        if(target.action.startsWith("service_"))info.push("Covers this category on this connection only. The per-action cap also applies.");
        if(managed(target.action))info.push(managedScope);
        if(target.action==="publish"||target.action==="correct")info.push("A manager’s approval can send the post publicly.");
        if(target.action==="email_reply")info.push("Replies go to the sender. Calendar replies go only to the verified organizer.");
        if(target.contact)info.push(target.contact.address,target.contact.purpose,"Consent ends "+date(target.contact.expires_at));
      }
      description.textContent=info.join(" · ");
    }
    chooseMember();
    const patches=targets.some(t=>t.initiative)?patchFields(area):null;
    const numbers=node("div","learn-fields");area.append(numbers);
    const rate=field(numbers,"day_limit","Daily actions","number","1");rate.min="1";rate.max="1000";
    const hours=field(numbers,"hours","Hours valid","number","24");hours.min="2";hours.max="2160";
    const total=field(numbers,"limit","Total USD","usd","0"),max=field(numbers,"max","USD per action","usd","0");
    const included=confirmation(area,"included","I confirmed my plan includes this email at no extra charge.");
    selection.onchange=()=>{
      included.checked=false;chooseMember();
      const spec=targets[selection.value]?.initiative;
      patches?.reset(spec);
      for(const item of [total,max])item.parentNode.hidden=item.disabled=!!spec;
    };
    actor.onchange=()=>{team.checked=included.checked=false;patches?.clear();};
    team.onchange=()=>{included.checked=false;patches?.clear();};
    const price=note("");area.append(price);
    area.append(note("1–1,000 actions a day for 2–2,160 hours. Use up to six decimal places."));
    const proof=field(area,"evidence","Evidence required"),remedy=field(area,"remedy","How to undo or correct it");
    area.append(note("Use a brief instruction for each. Leave out credentials and personal data."));
    return ()=>{
      const target=targets[selection.value],actorId=actor.value,person=people.get(actorId);
      const reports=!independent&&person&&person.rank!=="staff"&&!email(target?.action)?branch(people,actorId,true):[];
      const simulated=reports.some(id=>people.get(id).simulated);
      include.hidden=reports.length<2||simulated;
      if(include.hidden)team.checked=false;
      const ids=!person?[]:team.checked?reports:[actorId];
      const missing=target?.operator&&!ids.includes(target.operator);
      who.textContent=person?audience(ids)+(simulated?" · Cannot include a team with simulated members.":"")+
        (missing?" · Include the account operator.":""):"";
      const spec=target?.initiative,initiative=spec&&patches.collect(spec);
      const noReviewer=spec&&ids.length&&!ids.some(id=>spec.reviewers.some(r=>r!==id));
      if(noReviewer)who.textContent+=" · Choose another proposer. This member is the only Engineering reviewer.";
      const limit_micros=spec?0:micros(total),max_micros=spec?0:micros(max);
      const zero=email(target?.action)&&max_micros===0;
      included.parentNode.hidden=!zero;
      if(!zero)included.checked=false;
      const warning=max_micros>limit_micros?"The per-action limit cannot exceed the total.":
        target?.contact?.expires_at<=now()?"This contact’s consent expired. Refresh the list.":
        target&&max_micros<target.minimum_micros?"Allow at least "+dollars(target.minimum_micros)+" per action.":"";
      price.textContent=warning;max.setCustomValidity(warning);
      const evidence=proof.value.trim(),correction=remedy.value.trim();
      if(!target||!person||person.simulated||missing||noReviewer||(spec&&!initiative)||(zero&&!included.checked)||!evidence||!correction||!hours.validity.valid||!rate.validity.valid||
        !total.validity.valid||!max.validity.valid||!Number.isSafeInteger(limit_micros)||!Number.isSafeInteger(max_micros))return;
      const day_limit=rate.valueAsNumber,expires_at=now()+hours.valueAsNumber*3600;
      const terms=initiative?initiative.category+" · "+initiative.goal+"\nTotal proposal limit · "+initiative.proposals+"\n"+
        "Each approved job may share source with "+spec.model+", use up to "+spec.calls+" coding calls and "+
        spec.phases*initiative.attempts+" paid Sandbox starts. Publishing a reviewed correction requires separate permission.":
        dollars(limit_micros)+" total · "+dollars(max_micros)+" per action";
      return [{action:"grant",scope:token,actor:actorId,team:team.checked,operation:target.action,target:target.target,
        day_limit,expires_at,limit_micros,max_micros,evidence,remedy:correction,confirm:true,...(zero?{included:true}:{}),
        ...(initiative?{initiative:true,...initiative}:{}),
        ...(managed(target.action)?{managed:true}:{})},
        "Allow this action without asking each time?\n\n"+scope(people,actorId,team.checked)+"\n"+
        permissionName(target)+" · "+target.label+"\n"+(spec?spec.base+" · "+spec.checks:target.target)+
        (managed(target.action)?"\n"+managedScope:"")+
        (target.contact?"\n"+target.contact.address+" · "+target.contact.purpose+"\nConsent ends "+date(target.contact.expires_at):"")+
        (zero?"\nIncluded email pricing confirmed.":"")+
        "\nUp to "+day_limit+" per day until "+date(expires_at)+"\n"+terms+
        "\n"+audience(ids)+"\nEvidence · "+evidence+"\nCorrection · "+correction];
    };
  });
}

const week=7*86400;
function grantTargets(data,people,now){
  const offered=data.targets.filter(t=>Object.hasOwn(operations,t.action)&&data.actions.includes(t.action)&&
    t.target&&t.label&&Number.isSafeInteger(t.minimum_micros)&&t.minimum_micros>=0&&
    (!t.operator||people.has(t.operator)&&!people.get(t.operator).simulated));
  const replies=offered.filter(t=>t.action==="email_reply"&&t.operator&&t.target.startsWith("agentmail:"));
  return offered.flatMap(t=>{
    if(t.action==="email_reply")return replies.includes(t)?[t]:[];
    if(t.action!=="email_send")return [t];
    const contact=data.mail?.contacts.find(c=>c.actor===t.operator&&c.status==="active"&&c.expires_at>now&&
      replies.some(r=>r.operator===c.actor&&t.target===r.target+":"+c.id));
    return contact?[{...t,contact}]:[];
  });
}

function contactForm(inquiries,people,commit,now){
  return editor("Record a contact’s opt-in","Review opt-in",commit,area=>{
    const source=field(area,"source","Recent inquiry","select");
    for(const q of inquiries)source.add(new Option(q.sender+" · "+identity(people,q.actor)+" · "+date(q.at),String(q.id)));
    const detail=note("");area.append(detail);
    const name=field(area,"name","Contact name"),purpose=field(area,"purpose","Agreed purpose");
    name.maxLength=64;purpose.maxLength=160;
    area.append(note("Leave out links, addresses and private details."));
    const hours=field(area,"hours","Hours of consent","number","24");
    hours.min="1";hours.max="168";
    const end=note("");area.append(end);
    const consent=confirmation(area,"consent","The sender explicitly opted in for this purpose and period.");
    source.onchange=()=>{name.value=purpose.value="";consent.checked=false;};
    for(const el of [name,purpose,hours])el.oninput=()=>{consent.checked=false;};
    return ()=>{
      const item=inquiries.find(q=>String(q.id)===source.value);
      detail.textContent=item?item.sender+" → "+identity(people,item.actor)+" · "+date(item.at):"";
      const expires_at=item&&hours.validity.valid?Math.min(now()+hours.valueAsNumber*3600,item.at+week):0;
      end.textContent=expires_at?expires_at<=now()?"This inquiry expired. Refresh the list.":
        "Ends "+date(expires_at)+" · At most seven days after the inquiry.":"";
      const person=name.value.trim(),reason=purpose.value.trim();
      if(!item||expires_at<=now()||!consent.checked||!reason||!/\p{L}/u.test(person)||/[@<>]/.test(person+reason))return;
      return [{action:"mail_contact",actor:item.actor,source:item.id,name:person,purpose:reason,expires_at,confirm:true},
        "Record explicit opt-in for "+person+" ("+item.sender+")?\n"+identity(people,item.actor)+" · Inquiry #"+item.id+
        "\n"+reason+"\nEnds "+date(expires_at)+". A separate permission is required to send email."];
    };
  });
}

function correspondence(body,mail,targets,people,commit,now){
  if(!mail)return;
  const operators=new Set(targets.filter(t=>t.action==="email_reply").map(t=>t.operator));
  const {contacts,items}=mail;
  if(!operators.size&&!contacts.length&&!items.length)return;
  const inquiries=mail.inquiries.filter(q=>operators.has(q.actor)&&q.at<=now()&&q.at+week>now());
  const box=detail("Email contacts and activity");
  box.id="correspondence";
  if(operators.size)box.append(node("p","","AgentMail replies need permission. Follow-up email needs the sender’s opt-in and a separate permission for that contact. BotsInbox only receives mail."));
  if(inquiries.length)box.append(contactForm(inquiries,people,commit,now));
  for(const c of contacts){
    const status=c.status==="active"&&c.expires_at<=now()?"expired":c.status;
    const who=identity(people,c.actor),row=detail(c.name+" · "+label(status),who);
    row.append(facts([["Address",c.address],["Purpose",c.purpose],["Inquiry","#"+c.source],
      ["Confirmed",c.confirmed_at?date(c.confirmed_at):null],["Consent ends",date(c.expires_at)],
      ["Withdrawn",c.withdrawn?date(c.withdrawn):null]]));
    if(status!=="withdrawn")row.append(button("Withdraw consent",()=>commit({action:"mail_withdraw",id:c.id},
      "Withdraw consent for "+c.name+" ("+c.address+")?\n"+who+" · "+c.purpose+
      "\nThis cancels unsent mail for this inquiry. A message already sent cannot be recalled."),"learn-change"));
    box.append(row);
  }
  for(const item of items){
    const who=identity(people,item.actor),type=item.action==="meeting"?"Calendar reply":operations[item.action]||label(item.action);
    const status={accepted:"provider accepted",unknown:"delivery unconfirmed"}[item.status]||label(item.status);
    const row=detail("Email #"+item.id+" · "+status,who+" · "+type);
    row.append(facts([["Created",date(item.created)],["Finished",item.finished?date(item.finished):null],
      ["Cost limit",dollars(item.max_micros)],["Receipt",item.receipt],["Note",item.issue]]));
    if(["queued","checking"].includes(item.status)&&!item.finished)
      row.append(button("Cancel unsent email",()=>commit({action:"mail_cancel",id:item.id},
        "Cancel email #"+item.id+" before sending?\n"+who+" · "+type+" · "+date(item.created)),"learn-change"));
    box.append(row);
  }
  body.append(box);
}

function serviceReviews(body,rows,people,commit){
  if(!rows?.length)return;
  const box=detail("Unconfirmed service requests");
  box.append(note("Only record a unique match. A local observation cannot confirm delivery, release a hold or send another request."));
  for(const row of rows){
    const title="Request #"+row.id+" · "+row.connection+" · "+row.operation;
    const who=identity(people,row.actor)+" · Permission #"+row.grant_id;
    const card=detail(title,who+" · "+(row.state==="unknown"?"unconfirmed":label(row.state)));
    card.append(facts([["Action",operations[row.action]],["Requested",date(row.created)],
      ["Last update",date(row.updated)],["Maximum",dollars(row.max_micros)],
      ["Reported cost",dollars(row.spent_micros)],["Owner observation",row.observation],
      ["Reviewed",row.checked?date(row.checked):null],["Evidence SHA-256",row.evidence]]));
    if(row.binding){
      const draft=editor("Record a local observation","Review observation",commit,area=>{
      const observation=field(area,"observation","What does the provider record show?","select");
      observation.add(new Option("Request recorded","recorded"));
      observation.add(new Option("Request declined","declined"));
      const file=node("input"),label=node("label","","Provider record · up to 1 MiB"),status=note("");
      file.type="file";file.required=true;label.append(file);
      area.append(label,note("Only a SHA-256 fingerprint leaves this device. Keep the original for review."),status);
      const confirmed=confirmation(area,"confirm","I matched this record to this exact service attempt.");
      let evidence="",checked;
      observation.onchange=()=>{confirmed.checked=false;};
      file.onchange=async()=>{
        evidence="";checked=null;confirmed.checked=false;
        const selected=file.files[0];
        if(!selected||!selected.size||selected.size>1048576){
          status.textContent="Select a nonempty provider record up to 1 MiB.";return;
        }
        try{
          const bytes=await crypto.subtle.digest("SHA-256",await selected.arrayBuffer());
          if(file.files[0]!==selected)return;
          checked=selected;
          evidence=Array.from(new Uint8Array(bytes),b=>b.toString(16).padStart(2,"0")).join("");
          status.textContent="SHA-256 · "+evidence;
          file.dispatchEvent(new Event("input",{bubbles:true}));
        }catch{status.textContent="Could not read the record. Choose the file again.";}
      };
      return ()=>{
        if(!observation.value||!confirmed.checked||!evidence||checked!==file.files[0])return;
        return [{action:"service_review",id:row.id,binding:row.binding,
          observation:observation.value,evidence,confirm:true},
          "Save this local observation?\n"+title+"\n"+who+"\nRequest "+observation.value+
          "\nSHA-256 · "+evidence+"\nThis cannot retry the call or release the cost hold."];
      };
      });
      draft.dataset.attempt=JSON.stringify([row.id,row.binding,who]);
      card.append(draft);
    }
    box.append(card);
  }
  body.append(box);
}

function permissions(body,data,people,commit,now){
  const targets=grantTargets(data,people,now());
  const independent=$("settings").dataset.independent==="true";
  body.append(node("p","",(data.grants.length?"":"No standing permissions. ")+(independent?
    "Let one agent read from a shared service or run a computation without asking each time.":
    "A permission lets a member or team repeat one approved action on a specific resource.")));
  for(const g of data.grants){
    const op=permissionName(g),actor=identity(people,g.actor),spec=g.initiative;
    const status=g.expires_at<=now()&&g.status!=="revoked"?"expired":g.status;
    const saved=audience(g.members),target=targets.find(t=>t.target===g.target&&t.action===g.action);
    const title=target?.label||spec?.repo||(email(g.action)?"":g.target);
    const box=detail("#"+g.id+" · "+op,status+(g.available?"":" · Target unavailable")+" · "+actor+(title?" · "+title:""));
    const address=spec?spec.repo+" · "+spec.base:g.target;
    const limits=spec?[["Category",spec.category],["Goal",spec.goal],["Testing",spec.terms],["Proposals",spec.used+" of "+spec.proposals],
      ["Attempts per job",spec.attempts],["Latest",spec.latest]]:
      [["Total",dollars(g.limit_micros)],["Per action",dollars(g.max_micros)],
       ["Spent",dollars(g.spent_micros)],["Held",dollars(g.held_micros)]];
    box.append(facts([["Approved people",saved],["Target",address],["Expires",date(g.expires_at)],
      ["Actions per day",g.day_limit],...limits,["Evidence",g.evidence],["Correction",g.remedy]]));
    if(g.team)box.append(note("Only the approved reporting paths qualify. Later hires are excluded."));
    if(email(g.action)&&g.included)box.append(note("Included email pricing confirmed."));
    if(!independent&&managedService(g.action))box.append(note(g.managed===true?managedScope:"Ordinary member turns only. Revoke and grant again to include managed tasks."));
    if(g.pause)box.append(note(identity(people,g.pause.actor)+" paused this permission on "+date(g.pause.at)+" for "+g.pause.cause+"."));
    if(status==="paused")box.append(note("To re-enable access, revoke this permission and create a new one."));
    const buttons=node("div","buttons");
    for(const action of status==="active"?["pause","revoke"]:status==="paused"?["revoke"]:[]){
      const title=action==="pause"?"Pause":"Revoke";
      buttons.append(button(title,()=>commit({action,id:g.id,revision:g.revision},
        title+" permission #"+g.id+"?\n"+actor+"\n"+saved+"\n"+op+" · "+address),"learn-change"));
    }
    if(buttons.childElementCount)box.append(buttons);
    body.append(box);
  }
  const offered=independent?targets.filter(t=>managedService(t.action)&&!Object.hasOwn(t,"operator")):targets;
  const eligible=new Set(Array.isArray(data.service_members)?data.service_members:[]);
  const recipients=independent?new Map([...people].filter(([id])=>eligible.has(id))):people;
  if(offered.length&&[...recipients.values()].some(p=>!p.simulated)){
    const form=grantForm(offered,recipients,commit,now,data.scope,independent);
    if(independent)form.id="service-permission";
    body.append(form);
  }else if(!independent)body.append(node("p","","No eligible targets. Connect a project account or configure a supported integration."));
  else if(!offered.length)body.append(node("p","","No shared services are available."));
  if(independent&&offered.length)body.append(node("p","sharing-needed"));
  serviceReviews(body,data.service_reviews,people,commit);
  correspondence(body,data.mail,targets,people,commit,now);
  if(!independent)body.append(button("Project accounts · X and Reddit",()=>{
    const resources=$("resources"),accounts=$("project-accounts");
    resources.open=accounts.open=true;
    const entry=accounts.hidden?resources:accounts;
    entry.querySelector("summary").focus();entry.scrollIntoView({block:"start"});
  },"quiet"));
}

function matchesGrant(grant,intent){
  const b=intent.body;
  if(!!b.initiative!==!!grant.initiative||b.initiative&&
    !["category","goal","proposals","attempts"].every(k=>grant.initiative[k]===b[k]))return false;
  return grant.action===b.operation&&(b.managed===true)===(grant.managed===true)&&(!b.included||grant.included===true)&&["actor","team","target","expires_at","day_limit","limit_micros",
    "max_micros","evidence","remedy"].every(k=>grant[k]===b[k])&&
    JSON.stringify([...grant.members].sort())===JSON.stringify(intent.ids);
}

function matchesContact(row,intent){
  const b=intent.body;
  return row.address===intent.sender&&["actor","source","name","purpose","expires_at"].every(k=>row[k]===b[k]);
}
function mailReceipt(data,intent){
  const b=intent.body,r=data.result,cancel=b.action==="mail_cancel";
  const expected={mail_contact:"active",mail_withdraw:"withdrawn",mail_cancel:"cancelled"}[b.action];
  if(!expected||r.status!==expected||!data.mail)throw Error();
  const row=(cancel?data.mail.items:data.mail.contacts).find(item=>item.id===r.id);
  if(!row)return "Receipt #"+r.id+" recorded. Refresh to review recent email activity.";
  if(b.action==="mail_contact"){
    if(!matchesContact(row,intent))throw Error();
    if(row.status!=="active")return "Contact #"+r.id+" · Current state · "+label(row.status)+".";
    return "Opt-in recorded. Sending to this contact needs a separate permission.";
  }
  if(row.status!==expected)throw Error();
  return cancel?"Email #"+r.id+" cancelled before sending.":"Consent withdrawn for contact #"+r.id+".";
}
function receipt(data,intent){
  const b=intent.body,r=data.result,study=b.action==="observe"||b.action==="stop_study";
  if(data.request_id!==b.request_id)throw Error();
  if(b.action==="cost_receipt"){
    if(r?.usage_ref!==b.usage_ref||r.cost_micros!==b.cost_micros)throw Error();
    return "Recorded "+dollars(r.cost_micros)+" for "+r.usage_ref+".";
  }
  if(!Number.isSafeInteger(r?.id)||r.id<1||(b.id!=null&&r.id!==b.id))throw Error();
  if(b.action==="study_price"){
    if(r.cost_micros!==b.cost_micros)throw Error();
    return "Invoice recorded for study #"+r.id+" · "+dollars(r.cost_micros)+".";
  }
  if(b.action==="service_review"){
    if(r.status!=="reviewed"||r.observation!==b.observation||r.evidence!==b.evidence)throw Error();
    return "Local observation saved for request #"+r.id+". No resend or change to billing.";
  }
  if(b.action.startsWith("mail_"))return mailReceipt(data,intent);
  if(!Number.isSafeInteger(r.revision)||r.revision<1)throw Error();
  const row=(study?data.studies:data.grants).find(item=>item.id===r.id);
  const costOnly=b.action==="observe"&&!("numerator" in b);
  if(b.action==="grant"){
    if(!row||r.revision!==1||!matchesGrant(row,intent))throw Error();
  }else if(r.revision!==(b.revision+1)&&!(b.action==="observe"&&r.revision===b.revision+2))throw Error();
  if(study&&!row)return "Receipt #"+r.id+" · revision "+r.revision+". This experiment is outside the current list.";
  if(!Number.isSafeInteger(row?.revision)||row.revision<r.revision)throw Error();
  if(costOnly&&row.revision===r.revision&&row.spend_micros!==(b.allocation_micros??b.cost_micros))throw Error();
  const expected={grant:"active",pause:"paused",revoke:"revoked",stop_study:intent.withdraw?"withdrawn":"stopped"};
  if(b.action==="stop_study"&&row.revision===r.revision&&row.status!==expected.stop_study)throw Error();
  if(row.revision!==r.revision||expected[b.action]&&row.status!==expected[b.action]||
    (!study&&!row.available&&row.status==="active")){
    return "Receipt #"+r.id+" · revision "+r.revision+". Current state · "+label(row.status)+
      " · revision "+row.revision+(!study&&!row.available?" · Target unavailable":"")+".";
  }
  const copy={grant:"Permission granted",pause:"Permission paused",revoke:"Permission revoked",
    observe:costOnly?"Final cost recorded · "+label(row.status):"Observation recorded",
    stop_study:intent.withdraw?"Result withdrawn":"Experiment stopped"};
  return copy[b.action]+" · #"+r.id+" · revision "+r.revision+".";
}

// One read on expansion. Normal workspace polls only renew the access checks.
// A missing receipt can be retried explicitly with the original, immutable request.
function section(box,draw,{api,expires,members,owner,ask}){
  const refresh=button("Refresh",()=>read(true),"quiet");
  const retry=button("Retry same request",()=>send(pending));
  const forget=button("Clear retry",()=>{
    if(!pending||saving||!confirm("Forget the retry? This cannot undo a change that already went through."))return;
    pending=null;read();
  },"quiet");
  const toolbar=node("div","buttons"),asOf=note(""),message=node("p","learn-message"),auth=node("p");
  const signIn=node("a","","Confirm with Google");
  signIn.href="/signin.html?confirm=1"+(box.id==="experiments"?"#activity":"");
  auth.append("Recent confirmation is required for changes. ",signIn);
  message.setAttribute("role","status");
  const body=node("div"),actions=node("div","buttons");actions.append(retry,forget);
  toolbar.append(asOf,refresh);box.append(toolbar,auth,body,message,actions);
  let serial=0,loading=false,saving=false,pending=null,stale=false,dirty=false,blocked=false;
  let team="",timer,offset=0,board,refreshOnReturn=false,sharing=false;
  const now=()=>Math.floor((Date.now()+offset)/1000);
  const here=()=>owner()&&!box.hidden&&box.open&&!document.hidden;
  const fresh=()=>here()&&expires()>Date.now()&&!blocked;
  const available=()=>fresh()&&!saving&&!loading&&!stale;
  const valid=data=>Number.isSafeInteger(data?.now)&&Array.isArray(data.studies)&&
    typeof data.scope==="string"&&data.scope.length&&Array.isArray(data.roster)&&
    data.roster.every(p=>p.id&&p.name&&typeof p.simulated==="boolean")&&
    Array.isArray(data.grants)&&data.grants.every(g=>Array.isArray(g.members))&&
    Array.isArray(data.actions)&&Array.isArray(data.targets)&&
    (!data.mail||["contacts","items","inquiries"].every(key=>Array.isArray(data.mail[key])));
  function sameScope(intent){
    const b=intent.body;
    if(b.action==="mail_contact"){
      const mail=board?.mail;
      return !!mail&&(mail.contacts.some(c=>matchesContact(c,intent))||
        (intent.team===team&&b.expires_at>now()&&mail.inquiries.some(q=>
          q.actor===b.actor&&q.id===b.source&&q.sender===intent.sender)));
    }
    if(b.action!=="grant")return true;
    if(!board||intent.team!==signature(members())||intent.team!==team)return false;
    // The grant itself rotates the scope. Retry only the original payload to
    // retrieve its receipt when the exact permission is already in the list.
    return board.targets.some(t=>t.target===b.target&&t.action===b.operation)&&
      (b.scope===board.scope||board.grants.some(g=>matchesGrant(g,intent)));
  }
  function feedback(copy){
    message.textContent=copy;
    if(copy&&here())message.scrollIntoView({block:"nearest"});
  }
  function controls(){
    clearTimeout(timer);
    if(!here())return;
    const remaining=expires()-Date.now();
    if(remaining>0)timer=setTimeout(controls,remaining+1);
    auth.hidden=remaining>0;
    if(team&&team!==signature(members())&&!loading&&!stale){
      stale=true;
      message.textContent="The team changed. Refresh and check the selected member before continuing.";
    }
    refresh.disabled=loading||saving;
    actions.hidden=!pending||saving;
    retry.disabled=!available()||!pending||!sameScope(pending);
    if(pending&&!loading&&!saving&&!stale&&!sameScope(pending))
      message.textContent="The team or target changed. Check existing permissions, then clear the retry.";
    forget.disabled=loading||saving;
    for(const item of body.querySelectorAll("form>fieldset,.learn-change"))item.disabled=!available()||!!pending;
    const needed=body.querySelector(".sharing-needed");
    if(needed){
      const form=body.querySelector("#service-permission fieldset");
      needed.hidden=sharing&&!!form;
      needed.textContent=sharing?"No eligible agents. Refresh to check again.":"Open shared work, then refresh to grant access.";
      if(form&&!sharing)form.disabled=true;
    }
  }
  function show(data,saved=null){
    if(!valid(data))throw Error();
    // A file picker cannot be restored from text. Keep the existing editor
    // only while the server still offers exactly that independent attempt.
    const drafts=new Map();
    if(saved)for(const form of body.querySelectorAll("form[data-edited]")){
      const editor=form.closest("[data-attempt]");
      if(editor)drafts.set(editor.dataset.attempt,editor);
    }
    board=data;
    const people=roster(data);
    team=signature(people);offset=data.now*1000-Date.now();
    asOf.textContent="Updated "+date(data.now);
    const mailOpen=body.querySelector("#correspondence")?.open;
    stale=false;dirty=false;body.replaceChildren();
    draw(body,data,people,commit,now,ask);
    for(const editor of body.querySelectorAll("[data-attempt]")){
      const prior=drafts.get(editor.dataset.attempt);
      if(!prior)continue;
      const [id]=JSON.parse(editor.dataset.attempt);
      if(saved?.action==="service_review"&&saved.id===id)continue;
      editor.replaceWith(prior);
      dirty=true;
      if(prior.open)for(let node=prior.parentElement;node!==body;node=node.parentElement){
        if(node.tagName==="DETAILS")node.open=true;
      }
    }
    if(mailOpen&&$("correspondence"))$("correspondence").open=true;
  }
  async function read(manual=false){
    if(!here()||loading||saving)return;
    if(manual&&dirty&&!pending&&!confirm("Discard unsaved changes and refresh?"))return;
    const seq=++serial;
    loading=true;controls();showProgress(message,"Loading…","Still loading experiments…");
    try{
      const data=await api("learning");
      if(seq!==serial)return;
      if(!here()){refreshOnReturn=true;return;}
      show(data);
      message.textContent=pending?"Still awaiting confirmation. Check the list before retrying.":"";
    }catch{
      if(seq!==serial)return;
      stale=true;
      message.textContent="Could not refresh. Check your connection and try again.";
    }finally{
      if(seq===serial){loading=false;controls();}
    }
  }
  function commit(payload,question,withdraw=false,source=null){
    if(!available()||pending)return;
    if([...body.querySelectorAll("form[data-edited]")].some(form=>form!==source&&!form.closest("[data-attempt]")))
      question+="\nSaving will discard changes in other unfinished forms.";
    const ids=payload.action==="grant"?branch(roster(board),payload.actor,payload.team):[];
    const sender=payload.action==="mail_contact"?board.mail.inquiries.find(q=>q.id===payload.source&&q.actor===payload.actor)?.sender:null;
    send({body:{...payload,request_id:crypto.randomUUID()},question,team,ids,sender,withdraw});
  }
  async function send(intent){
    if(!intent||!available()||!sameScope(intent)||!confirm(intent.question)||!available())return;
    const seq=++serial,request=intent.body,wasUnknown=!!pending;
    pending=intent;saving=true;controls();showProgress(message,"Saving…","Still saving…");
    try{
      const data=await api("learning_action",request);
      if(!valid(data))throw Error();
      const copy=receipt(data,intent);
      if(pending!==intent)return;
      pending=null;
      if(seq!==serial)return;
      if(!here()){refreshOnReturn=true;return;}
      show(data,request);
      feedback(copy);
    }catch(error){
      if(pending!==intent)return;
      const certain=!wasUnknown&&error.status>=400&&error.status<500&&error.status!==408;
      if(certain)pending=null;
      if(seq!==serial||!here())return;
      stale=error.status===409||error.status===428;
      feedback(!certain?"No confirmation. Retry sends the same request.":stale?
        "Access or the record changed. Refresh and review it again.":"Could not save. Check the selected scope and values.");
    }finally{
      saving=false;
      if(seq!==serial&&here())read();
      controls();
    }
  }
  function reset(){
    serial++;clearTimeout(timer);
    loading=stale=dirty=refreshOnReturn=false;team="";board=null;asOf.textContent=message.textContent="";
    body.replaceChildren();
  }
  body.oninput=event=>{
    const form=event.target.closest("form");
    if(form)form.dataset.edited="yes";
    dirty=true;
    if(available()&&!pending)message.textContent="";
  };
  const editing=()=>dirty&&!pending;
  box.querySelector("summary").addEventListener("click",event=>{
    if(box.open&&editing()&&!confirm("Discard unsaved changes and close this section?"))event.preventDefault();
  });
  box.ontoggle=()=>{if(box.open)read();else reset();};
  return {
    editing,
    hasDraft:()=>dirty||!!pending,
    review(){
      if(box.hidden||!owner())return;
      if(!box.open)box.open=true;
      else if(!pending&&!dirty)read();
      box.querySelector("summary").focus();box.scrollIntoView({block:"start"});
    },
    update(visible,sharedWork){
      box.hidden=!visible;
      if(!visible)return;
      sharing=sharedWork?.enabled===true&&sharedWork.explicit===true;
      blocked=false;
      if(refreshOnReturn&&here()){refreshOnReturn=false;read();}
      controls();
    },
    lock(){blocked=true;controls();},
    leave(clear){
      if(clear)pending=null;
      box.hidden=true;box.open=false;reset();
    }
  };
}
export function learningPanel(access){
  const work=section($("experiments"),studies,access),settings=section($("permissions"),permissions,access);
  $("project-permissions").onclick=settings.review;
  return {
    editing:()=>work.editing()||settings.editing(),
    hasDraft:()=>work.hasDraft()||settings.hasDraft(),
    update(view,sharedWork){
      work.update(access.owner()&&view==="activity");
      settings.update(access.owner()&&view==="settings",sharedWork);
    },
    leave(){work.leave();settings.leave();},
    clear(){work.leave(true);settings.leave(true);},
    lock(){work.lock();settings.lock();}
  };
}
