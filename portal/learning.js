import { $, node, waitTime, showProgress, button, facts, elementPlacement, restoreRetiredLauncher, memberLookup, watchReaderScroll, watchFocusedReader, localTimestamp as date, trimUnicodeWhitespace, identitySuffixes } from "./ui.js";

export const operations={
  draft_pr:"Open a draft pull request",social_read:"Read social activity",publish:"Publish a post",
  correct:"Correct a post",rpc_rollout:"Roll out an RPC update",
  service_read:"Read from a service",service_write:"Write to a service",service_compute:"Run service compute",
  email_reply:"Reply to an inquiry",email_send:"Email an opted-in contact"
};
const email=action=>action==="email_reply"||action==="email_send";
export function dollars(micros){
  if(micros==null)return "Unknown";
  const digits=String(micros).padStart(7,"0");
  return "$"+digits.slice(0,-6).replace(/\B(?=(\d{3})+(?!\d))/g,",")+"."+
    digits.slice(-6).replace(/0+$/,"").padEnd(2,"0");
}
// A known free subset still has a reported subtotal. A zero peak with
// every attempt unpriced does not establish a reported price.
export const hasReportedCost=r=>r.reported_micros!=null&&
  (!r.unknown||r.reported_micros>0||r.unknown<r.attempts);
const unitCost=(amount,spent)=>spent>0&&amount===0?"Less than $0.000001":dollars(amount);
const label=s=>String(s||"").replaceAll("_"," ");
const identity=(people,id)=>people.has(id)?people.get(id).name+" ("+id+")":id;
const receiptMember=(people,row)=>row.member==null?"Multiple members":identity(people,row.member);
const roster=data=>new Map(data.roster.map(person=>[person.id,person]));
function signature(people){
  return JSON.stringify([...people].map(([id,p])=>[id,p.name,p.role,p.manager_id||""]).sort());
}
function audience(ids){
  return ids.length+(ids.length===1?" person":" people")+" · "+ids.join(", ");
}
const brief=(title,copy)=>node("p","",title+" · "+copy);
const note=copy=>node("small","",copy);
function detail(title,subtitle){
  const box=node("details","learn-item"),top=node("summary");
  top.append(node("strong","",title));
  if(subtitle)top.append(note(subtitle));
  box.append(top);
  return box;
}
// Keep authored punctuation in its own direction, separate from a fixed ID.
function authoredDetail(prefix,title,subtitle){
  const box=detail(prefix,subtitle);
  box.querySelector("summary > strong").append(node("bdi","",title));
  return box;
}
function quantityFormatter(){
  let format;
  return data=>{
    if(!data||!data.denominator)return "No sample";
    const percent=data.numerator*100/data.denominator;
    format??=new Intl.NumberFormat(undefined,{maximumFractionDigits:2}).format;
    // Preserve the distinction between a measured endpoint and a rare outcome
    // that would otherwise round to it in a two-decimal display.
    const threshold=data.denominator/10000,missing=data.denominator-data.numerator;
    const rate=data.numerator>0&&data.numerator<threshold?"<"+format(0.01):
      missing>0&&missing<threshold?">"+format(99.99):format(percent);
    return data.numerator+" of "+data.denominator+" ("+rate+"%)";
  };
}
function micros(field){
  const raw=field.value.trim();
  if(!raw&&!field.required)return null;
  const match=/^(\d+)(?:\.(\d{1,6}))?$/.exec(raw);
  if(!match)return NaN;
  // Leading zeroes do not change the amount. Bound the significant dollars
  // before converting to the exact, safe integer number of micro-units.
  const whole=match[1].replace(/^0+/,""),part=match[2]||"";
  if(whole.length>10)return NaN;
  const value=Number(whole+part.padEnd(6,"0"));
  return Number.isSafeInteger(value)?value:NaN;
}
function field(parent,name,title,kind="text",initial=""){
  const wrap=node("label","",title),el=node(kind==="select"?"select":"input");
  el.name=name;el.required=true;
  if(kind==="select")el.add(new Option("Choose…",""));
  else{
    el.type=kind==="number"?"number":"text";
    el.value=initial;if(kind!=="usd")el.maxLength=240;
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
const editors=new WeakMap();
function editor(title,save,commit,build,period){
  const box=detail(title),form=node("form"),area=node("fieldset"),submit=node("button","primary",save);
  form.autocomplete="off";
  const collect=build(area,submit),state={period,submit,valid,checking:false};
  function valid(parked=false){
    const request=collect(parked===true);
    submit.disabled=state.checking||!request;
    return request;
  }
  form.oninput=form.onchange=valid;
  let composingEnter=null;
  form.onkeydown=e=>{
    composingEnter=null;
    if(e.key!=="Enter"||e.target.tagName!=="INPUT")return;
    if(!e.isComposing&&e.keyCode!==229){e.preventDefault();return;}
    // Let the IME finish its text, but not the browser's implicit submit
    // from that same composing press. A later deliberate action is independent.
    composingEnter=e;
    setTimeout(()=>{if(composingEnter===e)composingEnter=null;});
  };
  form.onpointerdown=()=>{composingEnter=null;};
  form.onsubmit=e=>{
    e.preventDefault();
    if(composingEnter||e.submitter!==submit||submit.disabled)return;
    const request=valid();
    if(request)commit(request[0],request[1],request[2],form);
  };
  editors.set(form,state);
  area.append(submit);form.append(area);box.append(form);valid();
  return box;
}
// Aggregate references are exact report/invoice identities. The backend
// counts Unicode code points; native maxlength counts UTF-16 units and
// can silently truncate a valid reference into a different one.
const validReference=value=>/^[\p{L}\p{N}_][\p{L}\p{N}_ .:/#-]{1,99}$/u.test(value)&&!value.includes("://");
const invalidPlainText=/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\uD800-\uDFFF]/u;
let hintId=0;
function fieldFeedback(area,input){
  const hint=note("");
  hint.id="learning-field-hint-"+(++hintId);hint.hidden=true;
  hint.setAttribute("role","status");input.setAttribute("aria-describedby",hint.id);area.append(hint);
  return error=>{
    if(hint.textContent===error)return;
    input.setCustomValidity(error);
    if(error)input.setAttribute("aria-invalid","true");else input.removeAttribute("aria-invalid");
    hint.hidden=!error;hint.textContent=error;
  };
}
// These owner instructions use the backend's clean() codepoint limit.
// Do not let native UTF-16 maxlength silently drop an authored condition.
function plainField(area,name,title,limit,{required=true,validate=()=>""}={}){
  const input=field(area,name,title),explain=fieldFeedback(area,input);
  input.required=required;input.removeAttribute("maxlength");
  return ()=>{
    const raw=input.value,value=trimUnicodeWhitespace(raw);
    const error=invalidPlainText.test(raw)?"Use plain text.":
      [...value].length>limit?"Use up to "+limit+" characters.":validate(value);
    explain(error);
    return error?null:value;
  };
}
function aggregateField(area,name,title,required=true){
  const input=field(area,name,title),explain=fieldFeedback(area,input);
  input.required=required;input.removeAttribute("maxlength");
  function value(missing=""){
    const raw=input.value,value=trimUnicodeWhitespace(raw),plain=!invalidPlainText.test(raw),valid=plain&&validReference(value);
    const error=!plain?"Use plain text.":!value&&missing?missing:valid||(!value&&(!required||!raw))?"":value.includes("://")?
      "Use an aggregate reference, not a link.":!/^.{2,100}$/u.test(value)?"Use 2–100 characters.":
      "Start with a letter, number or underscore. Use letters, numbers, spaces or _ . : / # -.";
    explain(error);
    return !plain?null:valid?value:value?null:"";
  }
  return {input,value};
}
function referenceField(area,name="source_ref"){
  const ref=aggregateField(area,name,"Report reference");
  ref.input.placeholder="e.g. report-07";
  return ref.value;
}
function expenseFields(area){
  const shared=detail("Shared invoice or allocation");
  const ref=aggregateField(shared,"expense_ref","Invoice reference (optional)",false);
  const share=field(shared,"allocation","This experiment’s share in USD (optional)","usd");share.required=false;
  const explain=fieldFeedback(shared,share);
  shared.append(note("Enter the full invoice as cost. Use one invoice reference across reports. "+
    "Leave the share blank to count the invoice once across metrics. If splitting, specify a share on every report. "+
    "If Studio already recorded the charge, enter usage: followed by the usage reference, e.g. usage:voice:12."));
  area.append(shared);
  return amount=>{
    const allocation_micros=micros(share),split=allocation_micros!=null;
    const expense_ref=ref.value(split?"Enter the invoice reference for this share.":"");
    const error=!split?"":
      !Number.isSafeInteger(allocation_micros)?"Enter a dollar amount with up to six decimal places.":
      !Number.isSafeInteger(amount)?"Enter the full invoice cost above.":
      allocation_micros>amount?"The share cannot exceed the full invoice cost.":"";
    explain(error);
    if(expense_ref===""&&!split)return {};
    if(!expense_ref||error)return;
    return allocation_micros==null?{expense_ref}:{expense_ref,allocation_micros};
  };
}
function allocationText(fields){
  if(!fields.expense_ref)return "";
  const split=fields.allocation_micros;
  return "\nInvoice "+fields.expense_ref+(split==null?" · Shared in full":" · Experiment share "+dollars(split));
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
  return editor("Add observation","Record observation",commit,(area,submit)=>{
    area.append(note("One aggregate report for "+item.subject+". Use a unique reference. Leave out names, links and raw records."));
    const pair=node("div","learn-fields");area.append(pair);
    const n=field(pair,"numerator","Matching outcomes","number"),d=field(pair,"denominator","Total observed","number"),
      missing=field(pair,"missing","Missing outcomes (optional)","number");
    const remaining=1e9-item.observed.denominator-item.observed.missing;
    missing.required=false;n.max=d.max=missing.max=String(remaining);
    area.append(note("Count unavailable outcomes separately, not as unsuccessful outcomes."));
    const countWarning=note("");countWarning.setAttribute("role","status");countWarning.hidden=true;area.append(countWarning);
    const reference=referenceField(area);
    const cost=field(area,"cost","Cost in USD (optional)","usd");cost.required=false;cost.placeholder="Unknown";
    const invoice=expenseFields(area);
    const warning=note("");warning.setAttribute("role","status");warning.tabIndex=-1;area.append(warning);
    return parked=>{
      const numerator=n.valueAsNumber,denominator=d.valueAsNumber,missingCount=missing.value===""?0:missing.valueAsNumber,
        source_ref=reference(),cost_micros=micros(cost);
      n.setCustomValidity(numerator>denominator?"Outcomes cannot exceed the total.":"");
      const countProblem=remaining<=0?"The experiment has reached its maximum sample size.":
        denominator+missingCount>remaining?"Observed and missing outcomes exceed the remaining sample size.":
        denominator===0&&missingCount===0?"Record a known denominator or a missing outcome.":"";
      missing.setCustomValidity(countProblem);
      if(countWarning.textContent!==countProblem){countWarning.textContent=countProblem;countWarning.hidden=!countProblem;}
      const fields=invoice(cost_micros),time=now();
      if(time<item.start||time>=item.end){
        if(!warning.textContent){
          const owned=document.activeElement===submit,reveal=owned&&!parked&&elementPlacement(submit)?.full;
          warning.textContent="Outside the observation window. Refresh to check this experiment.";
          if(owned)warning.focus({preventScroll:!reveal});
        }
        return;
      }
      if(warning.textContent)warning.textContent="";
      if(!source_ref||!n.validity.valid||!d.validity.valid||!missing.validity.valid||Number.isNaN(cost_micros)||!fields)return;
      const absent=missingCount+" missing outcome"+(missingCount===1?"":"s"),observed=numerator+" of "+denominator;
      return [{action:"observe",id:item.id,revision:item.revision,numerator,denominator,...(missingCount?{missing:missingCount}:{}),source_ref,cost_micros,...fields},
        "Record "+(denominator?observed:absent+" (no observed outcomes)")+" for #"+item.id+" · "+item.title+"?\n"+
        item.subject+" · "+item.metric+"\n"+(denominator&&missingCount?absent+"\n":"")+
        "Report "+source_ref+" · Cost "+dollars(cost_micros)+allocationText(fields)];
    };
  },item);
}
function study(item,people,ask,commit,now,quantity,coordinator){
  const active=["proposed","running","review"].includes(item.status);
  const lead=identity(people,item.lead_id), includes=item.conflicts||[];
  const needsCost=!item.simulated&&item.source==="community"&&item.status==="review"&&now()>=item.end&&
    item.budget_micros!=null&&item.spend_micros===null;
  const state=(item.simulated?"Simulation · ":"")+label(item.status);
  const box=authoredDetail("#"+item.id+" · ",String(item.title),state+" · "+item.subject+
    (needsCost?" · Cost unconfirmed":"")+
    (active&&includes.length?" · Overlap needs review":""));
  if(Number.isSafeInteger(item.id))box.dataset.studyId=String(item.id);
  if(item.simulated)box.append(note("Simulated exercise. Excluded from measured results."));
  const version=item.deployment,work=item.deliverable;
  // The comparison is rounded for display; the target verdict uses exact counts.
  const roundedMiss=item.meets_threshold===false&&
    item.change_pp===(item.direction==="down"?-item.threshold:item.threshold);
  box.append(facts([
    ["Lead",lead],["Hypothesis",item.hypothesis],["Cohort",item.subject],
    ["Metric",[label(item.metric),item.unit].filter(Boolean).join(" · ")],["Source",item.source==="owner"?"Owner report":label(item.source)],
    ["Window",date(item.start)+" – "+date(item.end)],["Minimum sample",item.minimum],
    ["Target",item.threshold!=null?(item.direction==="down"?"Decrease":"Increase")+" by "+item.threshold+" percentage points":null],
    ...(item.simulated?[]:[["Baseline",quantity(item.baseline)],
      ["Baseline source",item.baseline_source==="previous_study"?"Previous experiment":label(item.baseline_source)],
      ["Observed",quantity(item.observed)],
      ["Change",item.change_pp==null?null:(item.change_pp>0?"+":"")+item.change_pp+
        " percentage points"+(roundedMiss?" (rounded)":"")+" · target "+(item.meets_threshold==null?"not assessed":item.meets_threshold?"met":"missed")],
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
  if(!item.simulated&&version)box.append(note("Studio observed this deployment by the start of the experiment. The comparison alone cannot establish what caused a change."));
  if(!item.simulated&&item.metric==="return_7d"){
    box.append(note("A community follow-up records a voluntary visit."));
  }
  for(const r of item.reviewers||[])box.append(brief(r.name,[label(r.decision),r.reason].filter(Boolean).join(" · ")));
  const others=includes.map(id=>"#"+id).join(", ");
  if(others)box.append(brief("Overlap",others));
  const buttons=node("div","buttons");
  const question=(others&&active?"Please review the overlap with "+others+" and suggest how to separate the cohorts for ":
    "What does the evidence show for ")+"experiment #"+item.id+" — "+item.title+"?";
  for(const actor of new Set([coordinator,item.lead_id])){
    if(people.has(actor))buttons.append(button(actor===coordinator?"Ask "+people.get(actor).name:"Ask lead",()=>ask(actor,question)));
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
      const why=plainField(area,"reason",withdraw?"Reason for withdrawal":"Reason for stopping",500);
      return ()=>{
        const reason=why();
        return reason&&[{action:"stop_study",id:item.id,revision:item.revision,reason},
          (withdraw?"Withdraw result for #":"Stop #")+item.id+" · "+item.title+"?\n"+item.subject+"\n"+
            reason+(withdraw?"\n"+effect:""),withdraw];
      };
    }));
  }
  return box;
}
function progressProjection({progress,costs}){
  const {studies:s,owner_wait:w}=progress||{},findings=costs?.studies;
  if(!s&&!w)return null;
  // Identity is the rendered text, including empty-vs-absent fact groups.
  // In particular, waitTime can display the same minute across many reads.
  const shown=rows=>rows.filter(([,value])=>value!=null&&value!=="").map(([label,value])=>[label,String(value)]);
  const headline=[s?.running&&s.running+" running",s?.review&&s.review+" in review",
    w?.open&&w.open+" waiting on you"].filter(Boolean).join(" · ");
  const studies=s||findings?shown([
    ["Proposed",s?.proposed],["Running",s?.running],["In review",s?.review],
    ["Verified findings",findings?.outcomes],["Of those, negative",findings?.negative],
    ["Adopted",findings?.adopted]
  ]):null;
  const wait=w?shown([
    ["Waiting on you",w.open],["Oldest wait",w.oldest_seconds==null?null:waitTime(w.oldest_seconds)],
    ["Answered in 30 days",w.answered_30d],["Average wait",w.mean_seconds_30d==null?null:waitTime(w.mean_seconds_30d)],
    ["Superseded in 30 days",w.superseded_30d||null],["Unavailable",w.unavailable||null]
  ]):null;
  return {headline,studies,wait};
}
function progressView({headline,studies,wait}){
  const box=detail("Experiments and decisions",headline);box.classList.add("learn-progress");
  if(studies)box.append(facts(studies));
  if(wait)box.append(facts(wait),note("The average covers questions you answered in the last 30 days. Open Work to review decisions."));
  return box;
}
function objectiveView(data,people,commit){
  const box=detail("Cost by objective","USD · Includes failed attempts and retries");
  box.append(note("The average uses independently verified results. A pending attempt or missing price keeps it unknown. "+
    "Each receipt counts once. Use separate invoice references only for additional expenses."));
  const labels=data.objectives.map(row=>({id:row.objective,title:row.current?"Current objective":
    row.objective==="unattributed"?"Unattributed":"Prior or connected objective"}));
  const markers=identitySuffixes(labels,row=>row.title,row=>row.id);
  for(const [index,row] of data.objectives.entries()){
    const {title,id}=labels[index],marker=markers.get(id);
    const result=row.outcomes?unitCost(row.per_outcome_micros,row.reported_micros):null;
    const item=detail(marker?title+" · "+marker:title,result?result+" per verified result":"No verified results");
    item.append(facts([
      ["ID",row.objective],["Attempts",row.attempts],["Failed or interrupted",row.failed||null],
      ["Pending",row.pending||null],["Charges",row.charges],["Known costs",dollars(row.reported_micros)],
      ["Prices unconfirmed",row.unknown||null],["Additional hold",row.held_micros?dollars(row.held_micros):null],
      ["Verified results",row.outcomes],["Per verified result",result],
      ["Measured tokens",row.inputs+" in · "+row.outputs+" out"],["Live seconds",row.seconds||null],
      ["Missing usage",row.missing_usage||null],
      ...Object.entries(row.kinds).map(([k,n])=>[k==="studies"?"Experiments":label(k),n])
    ]));
    box.append(item);
  }
  if(data.confirmed_usage?.length){
    const list=detail("Recent confirmed charges","References for experiment invoices");
    list.append(note("To use an existing charge in an experiment, copy its full invoice reference and amount."));
    for(const row of data.confirmed_usage)
      list.append(facts([["Invoice reference","usage:"+row.usage_ref],["Cost",dollars(row.cost_micros)],
        ["Member",receiptMember(people,row)],["Started",date(row.started)],["Objective",row.objective]]));
    box.append(list);
  }
  if(data.unpriced_studies?.length)box.append(editor("Record a late experiment invoice","Confirm invoice",commit,area=>{
    const item=field(area,"price_study","Experiment","select");
    for(const id of data.unpriced_studies){
      const study=data.studies.find(row=>row.id===id);
      item.add(new Option("#"+id+(study?" · "+study.title:""),id));
    }
    const reference=referenceField(area,"price_ref");
    const cost=field(area,"price_total","Confirmed total in USD","usd");
    area.append(note("Use the original report reference. The final amount updates accounting across all metrics "+
      "on the same invoice. The experiment’s evidence and decisions stay unchanged."));
    return ()=>{
      const id=Number(item.value),source_ref=reference(),cost_micros=micros(cost);
      if(!data.unpriced_studies.includes(id)||!source_ref||!Number.isSafeInteger(cost_micros))return;
      return [{action:"study_price",id,source_ref,cost_micros},
        "Record "+dollars(cost_micros)+" for the invoice on experiment #"+id+" · "+source_ref+"? This price is final."];
    };
  }));
  if(data.unpriced?.length)box.append(editor("Record a missing price","Confirm price",commit,area=>{
    const usage=field(area,"usage_ref","Usage reference","select");
    for(const row of data.unpriced)
      usage.add(new Option(row.usage_ref+" · "+receiptMember(people,row)+" · "+label(row.kind),row.usage_ref));
    const earlier=data.unpriced.length===50?plainField(area,"earlier_usage","Other usage reference (optional)",180,{
      required:false,validate:value=>value&&!/^[a-zA-Z0-9][a-zA-Z0-9_.:-]*$/.test(value)?"Enter the exact usage reference.":""}):null;
    if(earlier)usage.required=false;
    const cost=field(area,"receipt_cost","Confirmed cost in USD","usd");
    area.append(note("Showing up to 50 recent unpriced uses. Enter only the final price for this usage. "+
      "Use zero for confirmed free work. Recording a receipt cannot authorize spending or rerun work."));
    return ()=>{
      const entered=earlier?earlier():"",usage_ref=entered||usage.value,cost_micros=micros(cost);
      if(entered===null||!usage_ref||!Number.isSafeInteger(cost_micros))return;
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
    studies:["Experiment findings","Verified findings","Lead"],
    tasks:["Managed tasks with criteria","Verified tasks","Member"],
    unscored:["Other managed tasks",null,"Member"],
    publication:["Publications",null,"Member"],
    ordinary:["Ordinary model calls",null,"Member"],helper:["Helper inference",null,"Member"],
    voice:["Voice calls",null,"Member"],compute:["Compute executions",null,"Member"],
    rentals:["Compute leases",null,"Member"]
  };
  for(const [key,c] of Object.entries(costs)){
    const [title,outcome,role]=kinds[key]||[operations[key]||label(key),"Confirmed operations","Member"];
    const price=r=>hasReportedCost(r)?dollars(r.reported_micros):"Unknown";
    const line=r=>facts([
      ["Attempts",r.attempts],[key==="studies"?"Stopped":"Failed or cancelled",r.failed||null],
      ["Pending",r.pending||null],[outcome,outcome?r.outcomes:null],
      [key==="studies"?"Negative findings":"With negative findings",r.negative||null],
      ["Decisions to adopt",r.adopted||null],["Verified repeats",r.repeats||null],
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
    if(["tasks","unscored"].includes(key))section.append(note("Each task uses its highest provider report. A missing or lower final amount remains unconfirmed."));
    for(const m of c.members){
      const member=detail(role+" · "+identity(people,m.member),m.unallocated_attempts?"Shared cost split unknown":price(m));
      member.append(line(m));section.append(member);
    }
    box.append(section);
  }
  return box;
}
// These read-only report rows have no record IDs. Reuse only their complete
// rendered values; after a list change, duplicates cannot establish identity.
const reportKeys=new WeakMap();
function outcomeKey(item){
  return JSON.stringify([String(item.title??""),label(item.status),label(item.source),item.detail?String(item.detail):null]);
}
const progressKey=projection=>projection?"progress:"+JSON.stringify(projection):null;
function renderedReport(row,kind){
  // Compare the complete fresh rendering, not the reader's open
  // disclosures or selected text. Never register interactive editors.
  reportKeys.set(row,kind+":"+row.outerHTML);
  return row;
}
// Read-only reports have deterministic text from the current projection.
// Include exact inputs and formatted local receipt dates; never cache
// interactive editors or carry input keys across sessions.
const reportInputs=new WeakMap();
const costInputKey=(data,people)=>"cost:"+JSON.stringify([data.scope,data.costs,
  [...people].map(([id,person])=>[id,person.name])]);
const objectiveInputKey=(data,people)=>data.objectives?.length&&!data.unpriced_studies?.length&&!data.unpriced?.length?
  "objective:"+JSON.stringify([data.scope,data.objectives,(data.confirmed_usage??[]).map(row=>
    [row,receiptMember(people,row),date(row.started)])]):null;
function inputReport(row,kind,input){
  reportInputs.set(row,input);
  return renderedReport(row,kind);
}
function costReport(data,people,input){
  if(!data.costs||!Object.keys(data.costs).length)return null;
  return inputReport(costView(data.costs,people),"cost",input??costInputKey(data,people));
}
function objectiveReport(data,people,input=objectiveInputKey(data,people)){
  return input?inputReport(objectiveView(data,people),"objective",input):null;
}
function reportPlan(body,data,people){
  const prior=[...body.children].filter(row=>reportKeys.has(row));
  // Singleton reports are separate from the Outcome list identity.
  // Their updates must not make unchanged duplicate Outcomes ambiguous.
  const input=data.costs&&Object.keys(data.costs).length?costInputKey(data,people):null;
  const objectiveInput=objectiveInputKey(data,people);
  const reuse=(key,build)=>key&&prior.find(row=>reportInputs.get(row)===key)||build(data,people,key);
  const cost=reuse(input,costReport),objective=reuse(objectiveInput,objectiveReport),first=[];
  const plan=(same,rows)=>({same,objective,cost,rows});
  let sameReports=true;
  for(const [prefix,key,inputKey] of [["progress:",progressKey(progressProjection(data))],
      ["objective:",objective&&reportKeys.get(objective),objectiveInput],["cost:",cost&&reportKeys.get(cost),input]]){
    const previous=prior[0]&&reportKeys.get(prior[0]).startsWith(prefix)?prior.shift():null;
    const kept=previous&&reportKeys.get(previous)===key?previous:null;
    if(key)first.push(kept);
    if(inputKey&&kept)reportInputs.set(kept,inputKey);
    sameReports&&=key?!!kept:!previous;
  }
  const keys=(Array.isArray(data.outcomes)?data.outcomes:[]).map(outcomeKey);
  const same=prior.length===keys.length&&prior.every((row,i)=>reportKeys.get(row)===keys[i]);
  if(same)return plan(sameReports,[...first,...prior]);
  const unique=new Map(),counts=new Map();
  for(const row of prior){const key=reportKeys.get(row);unique.set(key,unique.has(key)?null:row);}
  for(const key of keys)counts.set(key,(counts.get(key)||0)+1);
  return plan(same,[...first,...keys.map(key=>counts.get(key)===1?unique.get(key):null)]);
}
function staticReport(body,data,plan){
  return plan?.same&&plan.rows.length&&!data.studies.length&&(!data.objectives?.length||plan.objective)&&
    body.childElementCount===plan.rows.length+Number(!!data.outcomes?.length)&&
    (!data.outcomes?.length||body.querySelector(":scope > h3")?.textContent==="Outcomes");
}
// Reconcile the report around exact retained read-only nodes. A unique row
// owning the reader's current text selection stays physically connected,
// even if another row changes or its position moves.
function reconcileReport(body,plan,desired,studyAnchor=null){
  const reports=desired.filter(row=>reportKeys.has(row));
  if(reports.length!==plan.rows.length)return false;
  const retained=plan.rows.filter(Boolean);
  if(retained.some(row=>row.parentElement!==body)||new Set(retained).size!==retained.length||
     plan.rows.some((row,i)=>row&&row!==reports[i]))return false;
  const selection=document.getSelection();
  let anchor=null;
  if(selection?.rangeCount===1&&!selection.isCollapsed){
    const selected=retained.find(row=>row.contains(selection.anchorNode)&&row.contains(selection.focusNode));
    if(selected){
      const key=reportKeys.get(selected);
      const unique=rows=>rows.filter(row=>reportKeys.get(row)===key).length===1;
      if(unique([...body.children])&&unique(reports))anchor=selected;
    }
  }
  // A selection is never reconstructed from text or an older snapshot.
  // Keep the currently focused exact row attached when no selection owns it.
  anchor||=studyAnchor||retained.find(row=>row.contains(document.activeElement));
  reconcileRowsAround(body,desired,anchor);
  return true;
}
function reconcileRowsAround(body,desired,anchor){
  const keep=new Set(desired);
  for(const row of [...body.children])if(!keep.has(row))row.remove();
  if(anchor){
    const at=desired.indexOf(anchor);
    let cursor=anchor;
    for(let i=at-1;i>=0;i--){
      const row=desired[i];if(row.nextSibling!==cursor)body.insertBefore(row,cursor);cursor=row;
    }
    cursor=anchor;
    for(let i=at+1;i<desired.length;i++){
      const row=desired[i];if(cursor.nextSibling!==row)body.insertBefore(row,cursor.nextSibling);cursor=row;
    }
  }else desired.forEach((row,i)=>{if(body.children[i]!==row)body.insertBefore(row,body.children[i]||null);});
}
function retainSummary(body,rows,prior,key){
  if(!prior||prior.parentElement!==body)return null;
  const id=prior.dataset[key],summary=prior.firstElementChild;
  const matches=rows.filter(row=>row.dataset[key]===id);
  if(matches.length!==1||[...body.children].filter(row=>row.dataset[key]===id).length!==1||
     summary!==document.activeElement||!summary.isEqualNode(matches[0].firstElementChild))return null;
  // The exact unchanged summary keeps a native press. Every other child
  // comes from the current read, including fresh action handlers.
  const fresh=matches[0],nextSummary=fresh.firstElementChild;
  for(const child of [...prior.childNodes])if(child!==summary)child.remove();
  prior.append(...[...fresh.childNodes].filter(child=>child!==nextSummary));
  rows[rows.indexOf(fresh)]=prior;
  return prior;
}
function studies(body,data,people,commit,now,ask,plan){
  const current=[],history=[],quantity=quantityFormatter();
  let coordinator;
  // One current roster supplies every row in this synchronous draw.
  for(const person of people.values())if(person.rank==="coordinator"){coordinator=person.id;break;}
  for(const item of data.studies){
    const open=["proposed","running","review"].includes(item.status);
    (open?current:history).push(study(item,people,ask,commit,now,quantity,coordinator));
  }
  let index=0;
  const {rows:previousRows=[],cost=costReport(data,people),objective=objectiveReport(data,people)}=plan??{};
  // Build the next order in memory. Retained rows stay in the document
  // even when studies beside them need fresh controls and evidence.
  const rows=[];
  const progress=progressProjection(data),key=progressKey(progress);
  if(key){
    let row=previousRows[index++];
    if(!row){row=progressView(progress);reportKeys.set(row,key);}
    rows.push(row);
  }
  if(current.length)rows.push(node("h3","","Current"),...current);
  if(objective)rows.push(previousRows[index++]||objective);
  else if(data.objectives?.length)rows.push(objectiveView(data,people,commit));
  if(cost)rows.push(previousRows[index++]||cost);
  if(data.outcomes?.length){
    rows.push(node("h3","","Outcomes"));
    for(const outcome of data.outcomes){
      let row=previousRows[index++];
      if(!row){
        row=authoredDetail("",outcome.title,[label(outcome.status),label(outcome.source)].filter(Boolean).join(" · "));
        if(outcome.detail)row.append(node("p","",outcome.detail));
        reportKeys.set(row,outcomeKey(outcome));
      }
      rows.push(row);
    }
  }
  if(history.length)rows.push(node("h3","","Past experiments"),...history);
  const studyAnchor=retainSummary(body,rows,plan?.study,"studyId");
  if((studyAnchor||previousRows.some(Boolean))&&reconcileReport(body,plan,rows,studyAnchor))return true;
  body.replaceChildren(...rows);
  if(!body.childElementCount)body.append(node("p","","No experiments or outcomes yet."+
    (!!coordinator?" Ask the coordinator about a question you want the team to test.":"")));
}

const permissionName=t=>t.initiative?"Propose a private patch":
  t.action==="draft_pr"&&t.target?.startsWith("draft-revision:")?"Publish a reviewed draft correction":
    operations[t.action]||label(t.action);
const managedService=action=>["service_read","service_compute"].includes(action);

function grantForm(targets,people,commit,now,token){
  return editor("New permission","Review permission",commit,area=>{
    const selection=field(area,"target","Action and target","select");
    targets.forEach((t,i)=>selection.add(new Option(permissionName(t)+" · "+t.label,String(i))));
    const description=note("");area.append(description);
    const actor=field(area,"actor","Member");
    const eligible=new Map([...people].filter(([,p])=>!p.simulated).sort((a,b)=>a[1].name.localeCompare(b[1].name)));
    const picker=memberLookup(actor,()=>eligible);
    area.append(picker.selected,picker.list);
    const who=note("");who.setAttribute("role","status");area.append(who);
    const numbers=node("div","learn-fields");area.append(numbers);
    const rate=field(numbers,"day_limit","Daily actions","number","1");rate.min="1";rate.max="1000";
    const hours=field(numbers,"hours","Hours valid","number","24");hours.min="2";hours.max="2160";
    const total=field(numbers,"limit","Total USD","usd","0"),max=field(numbers,"max","USD per action","usd","0");
    const price=note("");area.append(price);
    area.append(note("1–1,000 actions a day for 2–2,160 hours. Use up to six decimal places."));
    const proof=plainField(area,"evidence","Evidence required",240),remedy=plainField(area,"remedy","How to undo or correct it",240);
    area.append(note("Use a brief instruction for each. Leave out credentials and personal data."));
    return ()=>{
      const target=targets[selection.value],actorId=actor.value,person=eligible.get(actorId);
      description.textContent=target?permissionName(target)+" · "+target.label+" · Minimum per action "+
        dollars(target.minimum_micros)+" · Covers this category on this connection only. The per-action cap also applies.":"";
      const ids=person?[actorId]:[];
      who.textContent=person?audience(ids):"";
      const limit_micros=micros(total),max_micros=micros(max);
      const warning=max_micros>limit_micros?"The per-action limit cannot exceed the total.":
        target&&max_micros<target.minimum_micros?"Allow at least "+dollars(target.minimum_micros)+" per action.":"";
      price.textContent=warning;max.setCustomValidity(warning);
      const evidence=proof(),correction=remedy();
      if(!target||!person||person.simulated||!evidence||!correction||!hours.validity.valid||!rate.validity.valid||
        !total.validity.valid||!max.validity.valid||!Number.isSafeInteger(limit_micros)||!Number.isSafeInteger(max_micros))return;
      const day_limit=rate.valueAsNumber,expires_at=now()+hours.valueAsNumber*3600;
      return [{action:"grant",scope:token,actor:actorId,team:false,operation:target.action,target:target.target,
        day_limit,expires_at,limit_micros,max_micros,evidence,remedy:correction,confirm:true},
        "Allow this action without asking each time?\n\n"+identity(people,actorId)+" only\n"+
        permissionName(target)+" · "+target.label+"\n"+target.target+
        "\nUp to "+day_limit+" per day until "+date(expires_at)+"\n"+
        dollars(limit_micros)+" total · "+dollars(max_micros)+" per action"+
        "\n"+audience(ids)+"\nEvidence · "+evidence+"\nCorrection · "+correction];
    };
  });
}

function grantTargets(data,people){
  return data.targets.filter(t=>!["email_reply","email_send"].includes(t.action)&&Object.hasOwn(operations,t.action)&&
    data.actions.includes(t.action)&&t.target&&t.label&&Number.isSafeInteger(t.minimum_micros)&&t.minimum_micros>=0&&
    (!t.operator||people.has(t.operator)&&!people.get(t.operator).simulated));
}

function serviceReviews(body,rows,people,commit){
  if(!rows?.length)return;
  // A local observation is not a provider receipt. Expose the owner's
  // remaining review queue independently of the raw delivery state.
  const awaiting=rows.filter(row=>row.binding).length, reviewed=rows.filter(row=>row.checked!=null).length;
  const box=detail("Unconfirmed service requests","Shown · "+awaiting+" awaiting local observation · "+reviewed+" recorded locally");
  box.dataset.serviceRequests="";
  box.append(note("Only record a unique match. A local observation cannot confirm delivery, release a hold or send another request."));
  for(const row of rows){
    const title="Request #"+row.id+" · "+row.connection+" · "+row.operation;
    const who=identity(people,row.actor)+" · Permission #"+row.grant_id;
    const delivery=row.state==="unknown"?"unconfirmed":label(row.state);
    const local=row.binding?"Needs local observation":row.checked!=null?"Local observation recorded":"";
    const card=detail(title,[who,delivery,local].filter(Boolean).join(" · "));
    card.dataset.serviceRequestId=String(row.id);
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
        }catch{if(file.files[0]===selected)status.textContent="Could not read the record. Choose the file again.";}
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

// Retain a native selection only in a reviewed receipt with no editor or
// operation. Every other child is freshly rendered, including all actions.
function retainServiceReceipt(body,next){
  const selection=document.getSelection();
  if(!document.hasFocus()||selection?.rangeCount!==1||selection.isCollapsed||
     document.activeElement!==document.body)return false;
  const range=selection.getRangeAt(0),oldList=body.querySelector(":scope > details[data-service-requests]"),
    newList=[...next.children].find(row=>row.matches("details[data-service-requests]"));
  if(!oldList?.open||!newList)return false;
  const receipts=list=>[...list.children].filter(row=>row.hasAttribute("data-service-request-id"));
  const rows=receipts(oldList),selected=rows.find(row=>row.contains(range.startContainer)&&row.contains(range.endContainer));
  if(!selected?.open||selected.querySelector("form,button,input,select,textarea,a,details"))return false;
  const id=selected.dataset.serviceRequestId,unique=rows.filter(row=>row.dataset.serviceRequestId===id),
    current=receipts(newList).filter(row=>row.dataset.serviceRequestId===id);
  if(unique.length!==1||current.length!==1)return false;
  const replacement=current[0];replacement.open=true;
  if(!selected.isEqualNode(replacement)){replacement.open=false;return false;}
  // Keep the exact selected receipt and its containing disclosure mounted.
  // Rebuild around it; never restore selection from old offset/text.
  const freshRows=[...newList.children],index=freshRows.indexOf(replacement);
  for(const row of [...oldList.children])if(row!==selected)row.remove();
  for(const [i,row] of freshRows.entries())if(i!==index)oldList.insertBefore(row,i<index?selected:null);
  const fresh=[...next.children],at=fresh.indexOf(newList);
  for(const row of [...body.children])if(row!==oldList)row.remove();
  for(const [i,row] of fresh.entries())if(i!==at)body.insertBefore(row,i<at?oldList:null);
  return true;
}

const grantExpiryRows=new WeakMap();
function permissions(body,data,people,commit,now,_ask,plan,retainReceipt=false){
  const next=document.createDocumentFragment();
  const targets=grantTargets(data,people,now());
  next.append(node("p","",(data.grants.length?"":"No standing permissions. ")+
    "Let one agent read from a shared service or run a computation without asking each time."));
  for(const g of data.grants){
    const op=permissionName(g),actor=identity(people,g.actor),spec=g.initiative;
    const status=g.expires_at<=now()&&g.status!=="revoked"?"expired":g.status;
    const saved=audience(g.members),target=targets.find(t=>t.target===g.target&&t.action===g.action);
    const title=target?.label||spec?.repo||(email(g.action)?"":g.target);
    const caption=state=>state+(g.available?"":" · Target unavailable")+" · "+actor+(title?" · "+title:"");
    const box=detail("#"+g.id+" · "+op,caption(status));
    if(Number.isSafeInteger(g.id))box.dataset.standingPermissionId=String(g.id);
    const address=spec?spec.repo+" · "+spec.base:g.target;
    const limits=spec?[["Category",spec.category],["Goal",spec.goal],["Testing",spec.terms],["Proposals",spec.used+" of "+spec.proposals],
      ["Attempts per job",spec.attempts],["Latest",spec.latest]]:
      [["Total",dollars(g.limit_micros)],["Per action",dollars(g.max_micros)],
       ["Spent",dollars(g.spent_micros)],["Held",dollars(g.held_micros)]];
    box.append(facts([["Approved people",saved],["Target",address],["Expires",date(g.expires_at)],
      ["Actions per day",g.day_limit],...limits,["Evidence",g.evidence],["Correction",g.remedy]]));
    if(g.team)box.append(note("Only the approved reporting paths qualify. Later hires are excluded."));
    if(email(g.action)&&g.included)box.append(note("Included email pricing confirmed."));
    if(g.pause)box.append(note(identity(people,g.pause.actor)+" paused this permission on "+date(g.pause.at)+" for "+g.pause.cause+"."));
    const paused=status==="paused"?note("To re-enable access, revoke this permission and create a new one."):null;
    if(paused)box.append(paused);
    const buttons=node("div","buttons");
    for(const action of status==="active"?["pause","revoke"]:status==="paused"?["revoke"]:[]){
      const title=action==="pause"?"Pause":"Revoke";
      const control=button(title,()=>commit({action,id:g.id,revision:g.revision},
        title+" permission #"+g.id+"?\n"+actor+"\n"+saved+"\n"+op+" · "+address),"learn-change");
      control.ariaLabel=title+" permission #"+g.id+" for "+actor;
      buttons.append(control);
    }
    if(buttons.childElementCount){
      box.append(buttons);
      grantExpiryRows.set(box,{buttons,retire(row){
        row.querySelector(":scope > summary > small").textContent=caption("expired");
        paused?.remove();buttons.remove();grantExpiryRows.delete(row);
      }});
    }
    next.append(box);
  }
  const offered=targets.filter(t=>managedService(t.action)&&!Object.hasOwn(t,"operator"));
  const eligible=new Set(Array.isArray(data.service_members)?data.service_members:[]);
  const recipients=new Map([...people].filter(([id])=>eligible.has(id)));
  if(offered.length&&[...recipients.values()].some(p=>!p.simulated)){
    const form=grantForm(offered,recipients,commit,now,data.scope);
    form.id="service-permission";next.append(form);
  }else if(!offered.length)next.append(node("p","","No shared services are available."));
  if(offered.length)next.append(node("p","sharing-needed"));
  serviceReviews(next,data.service_reviews,people,commit);
  if(retainReceipt&&retainServiceReceipt(body,next))return;
  const rows=[...next.children],fresh=rows.find(row=>row.dataset.standingPermissionId===plan?.permission?.dataset.standingPermissionId&&row.hasAttribute("data-standing-permission-id"));
  const anchor=retainReceipt&&retainSummary(body,rows,plan?.permission,"standingPermissionId");
  if(anchor){
    // retainSummary moves the fresh children onto the original focused
    // disclosure. The new action retirement record must follow them too.
    const metadata=grantExpiryRows.get(fresh);
    if(metadata)grantExpiryRows.set(anchor,metadata);else grantExpiryRows.delete(anchor);
    reconcileRowsAround(body,rows,anchor);
  }else body.replaceChildren(next);
}

function matchesGrant(grant,intent){
  const b=intent.body;
  return !grant.initiative&&grant.managed!==true&&grant.action===b.operation&&
    ["actor","team","target","expires_at","day_limit","limit_micros",
    "max_micros","evidence","remedy"].every(k=>grant[k]===b[k])&&
    JSON.stringify([...grant.members].sort())===JSON.stringify(intent.ids);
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
    return "Invoice recorded for experiment #"+r.id+" · "+dollars(r.cost_micros)+".";
  }
  if(b.action==="service_review"){
    if(r.status!=="reviewed"||r.observation!==b.observation||r.evidence!==b.evidence)throw Error();
    return "Local observation saved for request #"+r.id+". No resend or change to billing.";
  }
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
function section(box,draw,{api,expires,members,owner,ask,reviewSharing,sharingState}){
  const refresh=button("Refresh",()=>read(true),"quiet");
  const retry=button("Retry same request",()=>send(pending));
  const forget=button("Clear retry",()=>{
    if(!pending||saving||!confirm("Forget the retry? This cannot undo a change that already went through."))return;
    pending=null;read(false,forget);
  },"quiet");
  const toolbar=node("div","buttons"),asOf=note(""),message=node("p","learn-message"),auth=node("p");
  const signIn=node("a","","Confirm with Google");
  signIn.href="/signin.html?confirm=1"+(box.id==="experiments"?"#activity":"");
  auth.append("Recent confirmation is required for changes. ",signIn);
  message.setAttribute("role","status");
  const body=node("div"),actions=node("div","buttons"),access=box.id==="permissions";actions.append(retry,forget);
  const pages=node("div","buttons learn-pages"),latest=button("Back to latest experiments",()=>read(true,latest,""),"quiet"),
    older=button("Older experiments",()=>read(true,older,olderStudies),"quiet");
  pages.hidden=true;pages.append(latest,older);
  toolbar.append(asOf,refresh);box.append(toolbar,auth,body,pages,message,actions);
  let serial=0,loading=false,saving=false,pending=null,stale=false,dirty=false,blocked=false,keyboardRead=null;
  let team="",timer,offset=0,board,refreshOnReturn=false,sharing=false,draftReader,studyPage="",olderStudies="";
  let grantDeadlines=new Map();
  const studyRead=before=>api("learning",null,before?"&study_before="+encodeURIComponent(before):"");
  const now=()=>Math.floor((Date.now()+offset)/1000);
  const here=()=>owner()&&!box.hidden&&box.open&&!document.hidden;
  const editable=()=>here()&&expires()>Date.now()&&!saving&&!loading&&!stale;
  const available=()=>editable()&&!blocked;
  const valid=data=>Number.isSafeInteger(data?.now)&&Array.isArray(data.studies)&&
    typeof data.scope==="string"&&data.scope.length&&Array.isArray(data.roster)&&
    data.roster.every(p=>p.id&&p.name&&typeof p.simulated==="boolean")&&
    Array.isArray(data.grants)&&data.grants.every(g=>Array.isArray(g.members))&&
    Array.isArray(data.actions)&&Array.isArray(data.targets);
  function sameScope(intent){
    const b=intent.body;
    if(b.action!=="grant")return true;
    if(!board||intent.team!==signature(members())||intent.team!==team)return false;
    // The grant itself rotates the scope. Retry only the original payload to
    // retrieve its receipt when the exact permission is already in the list.
    return board.targets.some(t=>t.target===b.target&&t.action===b.operation)&&
      (b.scope===board.scope||board.grants.some(g=>matchesGrant(g,intent)));
  }
  function revealControl(target){
    if(!target.getClientRects().length)return;
    target.scrollIntoView({block:"nearest",behavior:"instant"});
    const r=target.getBoundingClientRect();
    const delta=r.top<0?Math.floor(r.top):r.bottom>innerHeight?Math.ceil(r.bottom-innerHeight):0;
    if(delta&&r.height<=innerHeight)scrollBy({top:delta,behavior:"instant"});
  }
  // Keep the exact confirmation/receipt path. Only the explicit launcher
  // being disabled may park focus on the visible status.
  function actionProgress(action,reading,initial,slow,navigating=false){
    const active=document.activeElement,owned=active===action;
    // Explicit navigation brings the destination into view even when the
    // browser has not yet scrolled the keyboard launcher into frame.
    let follow=owned,show=!owned||navigating||elementPlacement(active)?.full;
    const location=reading?auth:actions;
    if(message.nextElementSibling!==location)box.insertBefore(message,location);
    showProgress(message,initial,slow,{announce:false});
    function reveal(target){if(show)revealControl(target);}
    const moved=()=>{follow=show=false;};
    if(owned){
      message.tabIndex=-1;message.focus({preventScroll:true});
      follow=document.activeElement===message;
      if(follow){reveal(message);message.addEventListener("blur",moved);}
    }
    const park=document.activeElement,limit=()=>Math.max(0,document.documentElement.scrollHeight-innerHeight);
    const visual=window.visualViewport;
    // Pinch and software-keyboard changes can resize the visual viewport
    // without changing the layout viewport. A same-size pan is still motion.
    const viewport=()=>[innerWidth,innerHeight,visual?.width,visual?.height].join(":");
    const position=()=>[scrollX,scrollY,visual?.offsetLeft,visual?.offsetTop].join(":");
    let scroll=position(),layout=viewport(),readingY;
    const reader=watchReaderScroll({events:document,scrollEvents:window,
      focused:()=>document.activeElement===park?park:null,position:()=>scrollY,limit});
    const rawScroll=()=>{
      // Record a chosen same-size offset before responsive layout can
      // anchor or clamp it away. Actual trusted motion also counts.
      const at=position();
      if(viewport()===layout&&at!==scroll){show=false;scroll=at;}
    };
    const resized=()=>{
      const next=viewport();
      if(next===layout||!follow||document.activeElement!==message)return;
      show=show&&!reader.snapshot();
      layout=next;
      // A viewport transition may move an otherwise still-owned status.
      // Keep it readable while the request is pending, not just at receipt.
      if(show&&here()&&!elementPlacement(message)?.full){reveal(message);reader.reset();}
      scroll=position();
    };
    window.addEventListener("resize",resized);
    window.addEventListener("scroll",rawScroll,{passive:true});
    visual?.addEventListener("resize",resized);
    visual?.addEventListener("scroll",rawScroll,{passive:true});
    return {
      placeholder:message.firstChild,
      beforeApply(){
        resized();
        show=show&&document.activeElement===park&&position()===scroll&&!reader.snapshot();
        if(!show&&follow&&document.activeElement===message)readingY=scrollY;
        return show;
      },
      finish(target=message){
        window.removeEventListener("resize",resized);window.removeEventListener("scroll",rawScroll);reader.close();
        visual?.removeEventListener("resize",resized);visual?.removeEventListener("scroll",rawScroll);
        const current=follow&&document.activeElement===message;
        message.removeEventListener("blur",moved);
        if(!target||!here())return;
        // A synchronous redraw can briefly shorten the page below its final
        // height. Keep the reader's position if the same status still has focus.
        if(current&&target===message&&readingY!==undefined){
          const top=Math.min(readingY,limit());
          if(scrollY!==top)scrollTo({top,behavior:"instant"});
        }else if(current&&target!==message){target.focus({preventScroll:true});if(document.activeElement===target)reveal(target);}
        else if(current||!owned&&document.activeElement===park)reveal(target);
      }
    };
  }
  const draftControl=target=>!target.matches(":disabled")&&(target===retry||
    body.contains(target)&&!!target.closest("form>fieldset,.learn-change"));
  function watchDraft(){
    return draftReader??=watchReaderScroll({events:document,scrollEvents:window,focused:()=>{
      const target=document.activeElement;
      return here()&&(draftControl(target)||body.querySelector(".sharing-needed button")===target)?target:null;
    },position:()=>scrollY,limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight)});
  }
  // An exact standing permission ends on the server's declared deadline,
  // independently of recent account confirmation or the next manual read.
  // Map each expiry once. A queued refresh can observe a later server
  // clock, so subtracting its remaining life at dispatch can also cut it short.
  function recordGrantDeadlines(data,readAt){
    const next=new Map();
    for(const g of data.grants){
      if(g.status!=="active"&&g.status!=="paused"||!Number.isSafeInteger(g.expires_at))continue;
      if(g.expires_at<=data.now)continue;
      const old=grantDeadlines.get(g.id);
      next.set(g.id,old?.expires===g.expires_at?old:
        {expires:g.expires_at,end:readAt+(g.expires_at-data.now)*1000});
    }
    grantDeadlines=next;
  }
  function grantDeadline(row){return grantDeadlines.get(Number(row.dataset.standingPermissionId))?.end;}
  function canStart(intent){
    const {action,id,revision}=intent.body;
    if(action!=="pause"&&action!=="revoke")return true;
    const g=board?.grants.find(row=>row.id===id&&row.revision===revision);
    return !!g&&(g.status==="active"||action==="revoke"&&g.status==="paused")&&
      grantDeadlines.get(id)?.end>performance.now();
  }
  function controls(){
    clearTimeout(timer);
    if(!here())return;
    const time=Date.now(),remaining=expires()-time,active=document.activeElement,reader=watchDraft();
    // A recent confirmation can expire without a new Learning read. Retire
    // only the visible draft control that still owns its reading position.
    const expiredFocus=remaining<=0&&auth.hidden&&draftControl(active)&&
      elementPlacement(active)?.full&&!reader.snapshot()?active:null;
    // One section timer for confirmation, permission and observation deadlines.
    let next=remaining>0?remaining:Infinity,parked,grantDelay=Infinity;
    const monotonic=performance.now();
    if(access)for(const row of body.querySelectorAll(":scope > details[data-standing-permission-id]")){
      const item=grantExpiryRows.get(row),deadline=grantDeadline(row);
      if(!item||!Number.isFinite(deadline))continue;
      if(deadline>monotonic){grantDelay=Math.min(grantDelay,deadline-monotonic);continue;}
      const owned=item.buttons.contains(active),reveal=owned&&elementPlacement(active)?.full&&!reader.snapshot();
      item.retire(row);
      if(owned)restoreRetiredLauncher(active,row.querySelector(":scope > summary"),reveal);
    }
    for(const form of body.querySelectorAll("form")){
      const state=editors.get(form);
      if(!state)continue;
      const checking=blocked==="checking";
      if(!state.period&&state.checking===checking)continue;
      state.checking=checking;
      if(parked===undefined)parked=reader.focused();
      state.valid(parked===state.submit);
      if(!state.period)continue;
      for(const at of [state.period.start,state.period.end]){
        const delay=at*1000-offset-time;
        if(delay>0)next=Math.min(next,delay);
      }
    }
    const delay=Math.min(next+1,grantDelay);
    if(Number.isFinite(delay))timer=setTimeout(controls,Math.min(Math.ceil(delay),2147483647));
    const renewedFocus=remaining>0&&!auth.hidden&&active===signIn;
    const renewalReveal=renewedFocus&&elementPlacement(signIn)?.full;
    auth.hidden=remaining>0;
    let retiring;
    if(team&&team!==signature(members())&&!loading&&!stale){
      const active=document.activeElement;
      if(access&&body.querySelector("#service-permission fieldset")?.contains(active)&&
         !active.matches(":disabled")&&elementPlacement(active)?.full)retiring=active;
      stale=true;
      message.textContent="The team changed. Refresh and check the selected member before continuing.";
    }
    if(!stale)refresh.removeAttribute("aria-describedby");
    // Keep the actual keyboard-owned passive launcher visible while busy.
    // The read's existing loading guard still rejects repeat activation.
    const retain=box.id==="experiments"&&keyboardRead&&loading&&!saving&&document.activeElement===refresh;
    refresh.disabled=(loading||saving)&&!retain;
    if(retain)refresh.setAttribute("aria-disabled","true");
    else if(box.id==="experiments")refresh.removeAttribute("aria-disabled");
    actions.hidden=!pending||saving;
    retry.disabled=!available()||!pending||!sameScope(pending);
    if(pending&&!loading&&!saving&&!stale&&!sameScope(pending))
      message.textContent="The team or target changed. Check existing permissions, then clear the retry.";
    forget.disabled=loading||saving;
    pages.hidden=access||!studyPage&&!olderStudies;
    latest.hidden=!studyPage;older.hidden=!olderStudies;
    latest.disabled=older.disabled=loading||saving||!!pending;
    // A workspace recheck pauses dispatch. Keep local input, focus and
    // selection intact until the draft itself loses its scope or expires.
    for(const area of body.querySelectorAll("form>fieldset"))
      area.disabled=!editable()||blocked==="locked"||!!pending;
    for(const item of body.querySelectorAll(".learn-change"))item.disabled=!available()||!!pending;
    if(access)sharingControls();
    if(expiredFocus?.matches(":disabled")&&[expiredFocus,document.body].includes(document.activeElement)){
      signIn.focus({preventScroll:true});
      if(document.activeElement===signIn)revealControl(signIn);
    }
    if(renewedFocus)restoreRetiredLauncher(signIn,box.querySelector(":scope>summary"),renewalReveal);
    // A visible field just lost its authority. Keep the existing recovery
    // action and the actual reason together; never refresh or retarget a draft.
    if(retiring&&!refresh.disabled&&[retiring,document.body].includes(document.activeElement)){
      message.id="permission-stale-status";box.insertBefore(message,auth);
      refresh.setAttribute("aria-describedby",message.id);
      refresh.focus({preventScroll:true});
      if(document.activeElement===refresh){
        if(message.getBoundingClientRect().bottom-refresh.getBoundingClientRect().top<=innerHeight)revealControl(message);
        if(!elementPlacement(refresh)?.full)revealControl(refresh);
      }
    }
  }
  function sharingControls(state=sharingState()){
    if(!here())return;
    const needed=body.querySelector(".sharing-needed");if(!needed)return;
    const form=body.querySelector("#service-permission fieldset"),prior=needed.querySelector("button"),active=document.activeElement;
    // The same passive shared-work reader can own either its review
    // launcher or a current draft field before that fieldset is disabled.
    const fieldRetires=!sharing&&form?.contains(active)&&!active.matches(":disabled");
    const retiring=fieldRetires?active:prior===active&&(sharing||state==="unavailable")?prior:null;
    const reveal=retiring&&elementPlacement(retiring)?.full&&!watchDraft().snapshot();
    needed.hidden=sharing&&!!form;
    const copy=sharing?"No eligible agents. Refresh to check again.":"Open shared work, then refresh to grant access.";
    if(sharing){if(needed.textContent!==copy)needed.textContent=copy;}
    else{
      if(!prior)needed.replaceChildren(copy+" ",button("Review shared work",reviewSharing));
      const review=needed.querySelector("button");review.hidden=state==="unavailable";
      if(state==="waiting")review.setAttribute("aria-disabled","true");else review.removeAttribute("aria-disabled");
    }
    if(form&&!sharing)form.disabled=true;
    if(retiring&&[retiring,document.body].includes(document.activeElement)){
      const target=form&&(fieldRetires||sharing)?body.querySelector("#service-permission > summary"):box.querySelector(":scope > summary");
      target.focus({preventScroll:true});if(reveal&&document.activeElement===target)revealControl(target);
    }
  }
  function permissionReaders(id){
    return [...body.querySelectorAll(":scope > details[data-standing-permission-id]")]
      .filter(row=>row.dataset.standingPermissionId===id);
  }
  function serviceDisclosure(control){
    const row=control?.tagName==="SUMMARY"?control.parentElement:null;
    if(!row||control!==row.querySelector(":scope > summary"))return null;
    if(row.parentElement===body&&row.hasAttribute("data-standing-permission-id"))return row;
    const list=body.querySelector(":scope > details[data-service-requests]");
    return list&&(row===list||row.parentElement===list&&row.hasAttribute("data-service-request-id"))?row:null;
  }
  function restoreServiceReader(visit){
    if(!visit)return;
    if(visit.permission!==undefined&&document.activeElement===visit.control&&visit.control.isConnected){
      if(!visit.reveal&&scrollY!==visit.y)scrollTo({top:visit.y,behavior:"instant"});
      return;
    }
    if(document.activeElement!==document.body)return;
    const list=body.querySelector(":scope > details[data-service-requests]");
    let row=list;
    if(visit.permission!==undefined){
      // Only the exact unique current permission's fresh disclosure may
      // inherit the reader. All its displayed facts and controls are new.
      const matches=permissionReaders(visit.permission);
      row=matches.length===1?matches[0]:null;
      if(row)row.open=visit.open;
    }else if(list){
      if(visit.id===undefined)list.open=visit.open;
      else{
        list.open=true;
        const matches=[...list.children].filter(el=>el.dataset.serviceRequestId===visit.id);
        if(matches.length===1){row=matches[0];row.open=visit.open;}
      }
    }
    const target=row?.querySelector(":scope > summary")||box.querySelector(":scope > summary");
    target.focus({preventScroll:true});
    if(document.activeElement===target){
      if(visit.reveal)revealControl(target);
      else if(scrollY!==visit.y)scrollTo({top:visit.y,behavior:"instant"});
    }
  }
  function studyDisclosure(control){
    const row=control?.tagName==="SUMMARY"?control.closest("details[data-study-id]"):null;
    return row?.parentElement===body?row:null;
  }
  function studyPassages(row){
    // Only fresh readable blocks in the outer disclosure, never an editor
    // or a nested disclosure that a save intentionally closes.
    return [...row.children].flatMap(el=>el.matches("dl,ul,ol")?[...el.children]:[el])
      .filter(el=>!el.matches("summary,details,form,button")&&
        !el.querySelector("details,form,button,input,select,textarea")&&el.textContent.trim());
  }
  function visibleStudyPassage(row){
    let partial=null;
    for(const [index,el] of studyPassages(row).entries()){
      const place=elementPlacement(el);
      if(!place?.visible)continue;
      const {rect:r,clip:c}=place;
      const x=(Math.max(r.left,c.left)+Math.min(r.right,c.right))/2;
      const y=(Math.max(r.top,c.top)+Math.min(r.bottom,c.bottom))/2;
      if(!el.contains(document.elementFromPoint(x,y)))continue;
      const anchor={index,tag:el.tagName,text:el.textContent,top:r.top};
      if(place.full)return anchor;
      partial??=anchor;
    }
    return partial;
  }
  function reportControl(){
    const active=document.activeElement;
    if(active?.tagName!=="SUMMARY"||!body.contains(active))return null;
    // Only exact read-only reports participate, at any disclosure depth.
    for(let row=active.parentElement;row!==body;row=row.parentElement)
      if(reportKeys.has(row))return active;
    return null;
  }
  function show(data,saved=null,scrollOwner=null,nestedReveal=false,partialStudyVisit=null,readAt=performance.now()){
    if(!valid(data))throw Error();
    // A file picker cannot be restored from text. Keep the existing editor
    // only while the server still offers exactly that independent attempt.
    const drafts=new Map();
    if(saved)for(const form of body.querySelectorAll("form[data-edited]")){
      const editor=form.closest("[data-attempt]");
      if(editor)drafts.set(editor.dataset.attempt,editor);
    }
    const previousStudies=board?.studies,previousGrants=board?.grants;
    board=data;
    const people=roster(data);
    team=signature(people);offset=data.now*1000-Date.now();
    if(access)recordGrantDeadlines(data,readAt);
    asOf.textContent="Updated "+date(data.now);
    // Restore only the reader's study disclosures within this section. Do not
    // keep the old evidence or reopen nested editors after a new snapshot.
    const reading=!saved&&box.id==="experiments",focused=document.activeElement;
    const outerFocused=reading&&focused===box.querySelector(":scope > summary");
    const outerReader=outerFocused&&(focused===scrollOwner||!elementPlacement(focused)?.full);
    const reader=studyDisclosure(focused);
    // A save must retire its editor and changed evidence. Preserve only the
    // exact unchanged study summary the reader currently owns.
    const unchangedReader=(()=>{
      if(box.id!=="experiments"||!reader||focused.parentElement!==reader)return false;
      const id=Number(reader.dataset.studyId);
      const before=previousStudies?.filter(item=>item.id===id),after=data.studies.filter(item=>item.id===id);
      return before?.length===1&&after.length===1&&JSON.stringify(before[0])===JSON.stringify(after[0]);
    })();
    const savedReader=!!saved&&unchangedReader&&saved.id!==Number(reader.dataset.studyId);
    const openStudies=reading?new Set([...body.querySelectorAll(":scope > details[data-study-id][open]")]
      .map(item=>item.dataset.studyId)):savedReader?new Set(reader.open?[reader.dataset.studyId]:[]):null;
    const focusedStudyRow=reading||savedReader?reader:null;
    const focusedStudy=focusedStudyRow?.dataset.studyId;
    const focusedReport=reading&&reportControl();
    const previous=focusedStudy!==undefined?focused.getBoundingClientRect():null;
    const reveal=previous&&(savedReader?elementPlacement(focused)?.full:
      previous.top>=0&&previous.bottom<=innerHeight)&&(focused.parentElement===focusedStudyRow?focused!==scrollOwner:nestedReveal);
    // PageDown may leave the summary focused while a fact is now being
    // read. Preserve that in-view passage, not the retired editor or a
    // summary the reader scrolled away from.
    const savedPassage=savedReader&&reader.open&&!reveal?visibleStudyPassage(reader):null;
    const studyViewport=reading&&(previous&&!reveal||outerReader)?(()=>{
      const rows=[...body.querySelectorAll(":scope > details[data-study-id]")];
      const marker=rows.find(row=>{
        const summary=row.querySelector(":scope > summary"),r=summary?.getBoundingClientRect();
        return summary!==focused&&r&&r.top>=0&&r.bottom<=innerHeight&&
          rows.filter(other=>other.dataset.studyId===row.dataset.studyId).length===1;
      });
      return {top:scrollY,left:scrollX,height:body.getBoundingClientRect().height,marker:marker?{
        id:marker.dataset.studyId,text:marker.textContent,open:marker.open,
        top:marker.querySelector(":scope > summary").getBoundingClientRect().top}:null};
    })():null;
    const reportRect=focusedReport?focused.getBoundingClientRect():null;
    const revealReport=focused!==scrollOwner&&reportRect&&reportRect.width>0&&reportRect.height>0&&reportRect.top>=0&&
      reportRect.bottom<=innerHeight&&reportRect.left>=0&&reportRect.right<=innerWidth;
    const report=reading?reportPlan(body,data,people):null;
    let plan=report;
    if(report&&unchangedReader)report.study=reader;
    if(access&&!saved){
      const permission=serviceDisclosure(focused),id=Number(permission?.dataset.standingPermissionId);
      if(Number.isSafeInteger(id)&&permission.parentElement===body){
        const before=previousGrants?.filter(g=>g.id===id),after=data.grants.filter(g=>g.id===id);
        if(before?.length===1&&after.length===1&&JSON.stringify(before[0])===JSON.stringify(after[0]))
          plan={permission};
      }
    }
    stale=false;dirty=false;
    const retained=!staticReport(body,data,report)&&draw(body,data,people,commit,now,ask,plan,!saved);
    function restoreStudyViewport(){
      // Keeping an unrelated report row attached can change the browser's
      // scroll anchor when the surrounding Study rows are replaced.
      // Do not reveal a clipped/offscreen summary or reclaim newer focus.
      if(!retained||!studyViewport)return;
      const {top,left,height,marker}=studyViewport;
      if(Math.abs(body.getBoundingClientRect().height-height)<1){
        if(scrollY!==top||scrollX!==left)scrollTo({top,left,behavior:"instant"});
      }else if(marker){
        const matches=[...body.querySelectorAll(":scope > details[data-study-id]")].filter(row=>row.dataset.studyId===marker.id);
        if(matches.length===1&&matches[0].textContent===marker.text&&matches[0].open===marker.open){
          const r=matches[0].querySelector(":scope > summary").getBoundingClientRect();
          if(Math.abs(r.top-marker.top)>1)scrollBy({top:r.top-marker.top,behavior:"instant"});
        }
      }
    }
    if(openStudies){
      let studySummary=null;
      for(const item of body.querySelectorAll(":scope > details[data-study-id]")){
        if(openStudies.has(item.dataset.studyId))item.open=true;
        if(focusedStudy===item.dataset.studyId)studySummary=item.querySelector(":scope > summary");
      }
      if(focusedStudy!==undefined&&(document.activeElement===document.body||
         studySummary===focused&&document.activeElement===focused)){
        const target=studySummary||box.querySelector(":scope > summary");
        if(document.activeElement!==target)target.focus({preventScroll:true});
        if(reveal&&document.activeElement===target){
          if(savedReader)scrollBy({top:target.getBoundingClientRect().top-previous.top,behavior:"instant"});
          if(target!==focused||!elementPlacement(target)?.full)target.scrollIntoView({block:"nearest",behavior:"instant"});
          const r=target.getBoundingClientRect();
          const delta=r.top<0?Math.floor(r.top):r.bottom>innerHeight?Math.ceil(r.bottom-innerHeight):0;
          if(r.height<=innerHeight&&delta&&Math.abs(delta)<=1)scrollBy({top:delta,behavior:"instant"});
        }else if(!studySummary&&partialStudyVisit===focused&&document.activeElement===target)revealControl(target);
        else if(savedPassage&&studySummary&&document.activeElement===target){
          const anchor=studyPassages(studySummary.parentElement)[savedPassage.index];
          if(anchor?.tagName===savedPassage.tag&&anchor.textContent===savedPassage.text&&anchor.getClientRects().length)
            scrollBy({top:anchor.getBoundingClientRect().top-savedPassage.top,behavior:"instant"});
        }else if(document.activeElement===target)restoreStudyViewport();
      }
    }
    // The outer disclosure can remain focused while the reader wheels into
    // the Studies. Only a moved/clipped reader follows that Study passage;
    // a stationary visible disclosure must not follow a reordered marker.
    if(outerFocused&&document.activeElement===focused){
      if(outerReader){if(studyViewport?.marker)restoreStudyViewport();}
      else if(!elementPlacement(focused)?.full)revealControl(focused);
    }
    if(focusedReport&&(document.activeElement===document.body||document.activeElement===focused)){
      const target=focusedReport.isConnected?focusedReport:box.querySelector(":scope > summary");
      if(document.activeElement!==target)target.focus({preventScroll:true});
      if(revealReport&&document.activeElement===target){
        const prior=target.getBoundingClientRect();
        if(prior.top<0||prior.bottom>innerHeight||prior.left<0||prior.right>innerWidth){
          target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
          const r=target.getBoundingClientRect();
          const delta=r.top<0?Math.floor(r.top):r.bottom>innerHeight?Math.ceil(r.bottom-innerHeight):0;
          if(r.height<=innerHeight&&delta&&Math.abs(delta)<=1)scrollBy({top:delta,behavior:"instant"});
        }
      }
    }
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
  }
  // Clearing the temporary read status can shrink the page above an already
  // selected passage. Only compensate an exact visible text range that this
  // synchronous removal would otherwise move completely out of sight.
  function clearReadStatus(){
    const selection=document.getSelection(),range=box.id==="experiments"&&
      document.hasFocus()&&document.activeElement===document.body&&selection?.rangeCount===1&&!selection.isCollapsed?
      selection.getRangeAt(0):null;
    const text=range?.startContainer,parent=text?.parentElement;
    const rect=range&&text===range.endContainer&&text.nodeType===Node.TEXT_NODE&&
      parent?.closest("#activity")&&!box.contains(text)&&
      (box.compareDocumentPosition(text)&Node.DOCUMENT_POSITION_FOLLOWING)?range.getBoundingClientRect():null;
    // One text node can have multiple visible fragments, for example from
    // line wrapping or mixed reading directions. Hit-test each fragment
    // rather than the enclosing rectangle, which may include empty space.
    const fragments=rect?Array.from(range.getClientRects()).filter(r=>r.width>0&&r.height>0):[];
    const statusBottom=fragments.length?message.getBoundingClientRect().bottom:0;
    const visible=fragments.length>0&&fragments.every(r=>r.top>=0&&r.bottom<=innerHeight&&
      r.left>=0&&r.right<=innerWidth&&statusBottom<=r.top&&
      parent.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)));
    const start=range?.startOffset,end=range?.endOffset;
    message.textContent="";
    if(!visible||!document.hasFocus()||document.activeElement!==document.body||!text.isConnected||
       selection.rangeCount!==1||selection.getRangeAt(0)!==range||range.startContainer!==text||
       range.endContainer!==text||range.startOffset!==start||range.endOffset!==end)return;
    const next=range.getBoundingClientRect();
    if(next.width>0&&next.height>0&&next.bottom<=0)
      scrollBy({top:next.top-rect.top,behavior:"instant"});
  }
  function retireRead(notice="Owner access is unavailable. Refresh to check your access."){
    // An explicit refusal retires the private projection, not merely its
    // action controls. A settled write remains settled.
    const active=document.activeElement,focus=body.contains(active)||pages.contains(active)||actions.contains(active)?
      {control:active,reveal:elementPlacement(active)?.full}:null;
    stale=true;board=pending=null;team=studyPage=olderStudies="";dirty=false;grantDeadlines.clear();
    asOf.textContent="";body.replaceChildren();message.textContent=notice;
    return focus;
  }
  function restoreRetiredRead(focus){
    if(focus&&[focus.control,document.body].includes(document.activeElement)&&here()){
      refresh.focus({preventScroll:true});
      if(focus.reveal&&document.activeElement===refresh)revealControl(refresh);
    }
  }
  async function read(manual=false,action=manual?refresh:null,page=null){
    if(!here()||loading||saving||page!==null&&pending)return;
    if(manual&&dirty&&!pending&&!confirm(page===null?"Discard unsaved changes and refresh?":"Discard unsaved changes and change experiment page?"))return;
    const seq=++serial,before=access?"":page??studyPage;
    const movingPage=page!==null&&document.activeElement===action;
    const disclosureReader=watchReaderScroll({events:document,scrollEvents:window,focused:()=>{
      if(!here()||seq!==serial)return null;
      const active=document.activeElement;
      if(access)return serviceDisclosure(active)?active:null;
      const row=studyDisclosure(active);
      return active===box.querySelector(":scope > summary")||row&&active.parentElement===row?active:null;
    },position:()=>scrollY,limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight)});
    let scrollOwner=null,readerMotion=null,touchStart=null,nestedReader=null,studyTab=null,partialStudy=null;
    const clearPartialStudy=()=>{partialStudy?.reader.close();partialStudy=null;};
    const scrollGuard=new AbortController(),options={capture:true,passive:true,signal:scrollGuard.signal};
    const rememberMotion=()=>{
      if(readerMotion&&reportControl()===readerMotion.control&&scrollY!==readerMotion.y)
        scrollOwner=readerMotion.control;
    };
    if(box.id==="experiments"){
      // A genuine Tab into an oversized study is an owned keyboard visit,
      // not a reader who subsequently chose to clip the old disclosure.
      document.addEventListener("keydown",event=>{
        studyTab=event.isTrusted&&event.key==="Tab"&&!event.altKey&&!event.ctrlKey&&!event.metaKey?
          {event,y:scrollY}:null;
      },options);
      document.addEventListener("keyup",event=>{
        const active=document.activeElement,start=studyTab;studyTab=null;
        if(!event.isTrusted||event.key!=="Tab"||!start||start.event.defaultPrevented||start.event.target===active||
           active.parentElement!==studyDisclosure(active)||!active.matches(":focus-visible"))return;
        clearPartialStudy();
        let place=elementPlacement(active);
        // Native Tab can focus an oversized summary before the browser
        // delivers its default scroll. Complete that keyboard placement
        // now, before taking the reader's scroll baseline. Subsequent
        // reader or raw motion must still relinquish this visit.
        if(place&&!place.full&&scrollY===start.y&&disclosureReader.focused()!==active){
          active.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
          place=elementPlacement(active);
        }
        if(place?.visible&&!place.full)
          partialStudy={control:active,reader:watchFocusedReader(active,{current:()=>here()&&seq===serial})};
      },options);
      document.addEventListener("focusout",clearPartialStudy,options);
      window.addEventListener("scroll",()=>{if(partialStudy&&!partialStudy.reader.reveal())clearPartialStudy();},options);
      // A tap on nonfocusable report text can leave the temporary loading
      // status focused. Relinquish only that parked focus to the reader.
      if(movingPage)body.addEventListener("pointerdown",event=>{
        if(event.isTrusted&&event.isPrimary&&event.button===0&&document.activeElement===message)
          message.blur();
      },options);
      const watchNested=()=>{
        nestedReader?.close();nestedReader=null;
        const active=document.activeElement,row=studyDisclosure(active);
        if(row&&active.parentElement!==row&&elementPlacement(active)?.full)
          nestedReader=watchFocusedReader(active,{current:()=>here()&&seq===serial});
      };
      watchNested();window.addEventListener("focusin",watchNested,options);
      // Preserve the reader's chosen viewport even while the report fits.
      // Key and touch intent must be accompanied by actual viewport motion.
      window.addEventListener("focusin",()=>{
        const control=reportControl();
        if(scrollOwner!==control)scrollOwner=null;
        if(readerMotion?.control!==control)readerMotion=null;
        if(touchStart?.control!==control)touchStart=null;
      },options);
      window.addEventListener("wheel",event=>{
        const control=reportControl();
        if(event.isTrusted&&(event.deltaX||event.deltaY)&&control)scrollOwner=control;
      },options);
      window.addEventListener("keydown",event=>{
        const control=reportControl();
        if(event.isTrusted&&control&&["ArrowUp","ArrowDown","PageUp","PageDown","Home","End"].includes(event.key))
          readerMotion={control,y:scrollY};
      },options);
      window.addEventListener("touchstart",event=>{
        const control=reportControl();
        if(event.isTrusted&&control&&event.touches.length===1)
          touchStart={control,y:scrollY};
      },options);
      window.addEventListener("touchmove",event=>{
        if(event.isTrusted&&touchStart&&reportControl()===touchStart.control)
          readerMotion=touchStart;
      },options);
      window.addEventListener("touchend",event=>{
        if(!event.isTrusted)return;
        rememberMotion();
        if(readerMotion===touchStart)readerMotion=null;
        touchStart=null;
      },options);
      // The browser cancels touch delivery when it takes over scrolling;
      // retain a trusted movement candidate until that viewport motion lands.
      window.addEventListener("touchcancel",event=>{if(event.isTrusted)touchStart=null;},options);
      window.addEventListener("scroll",rememberMotion,options);
    }
    // The exact native keyboard launcher remains the focus owner until
    // actual blur. Pointer launches and later focus use native disabling.
    const reader=box.id==="experiments"&&action===refresh&&document.activeElement===refresh&&refresh.matches(":focus-visible")?{}:null;
    const leaveReader=()=>{
      if(!reader||keyboardRead!==reader)return;
      keyboardRead=null;
      refresh.removeAttribute("aria-disabled");
      refresh.disabled=loading||saving;
    };
    if(reader){
      keyboardRead=reader;
      refresh.addEventListener("blur",leaveReader,{once:true});
    }
    const readerFullyVisible=()=>{
      const place=elementPlacement(refresh),r=place?.rect,vp=window.visualViewport;
      const left=vp?.offsetLeft||0,top=vp?.offsetTop||0;
      return !!place?.full&&r.width>0&&r.height>0&&r.left>=left&&r.top>=top&&
        r.right<=left+(vp?.width||innerWidth)&&r.bottom<=top+(vp?.height||innerHeight);
    };
    const readerVisible=reader&&readerFullyVisible(),readerX=scrollX,readerY=scrollY;
    const readerScroll=reader?watchReaderScroll({events:document,scrollEvents:window,
      focused:()=>keyboardRead===reader&&document.activeElement===refresh?refresh:null,
      position:()=>scrollY,limit:()=>Math.max(0,document.documentElement.scrollHeight-innerHeight)}):null;
    let revealReader=false;
    loading=true;
    const slow=access?"Still loading access…":"Still loading experiments…";
    const progress=action&&(access||movingPage)?actionProgress(action,access,"Loading…",slow,movingPage):null;
    controls();if(!progress)showProgress(message,"Loading…",slow,{announce:false});
    let clearMessage=false,deniedRead=false,readingY,serviceVisit,summaryVisit,retiredReadFocus;const readingAnchors=[];
    try{
      const readAt=performance.now(),data=await studyRead(before);
      if(seq!==serial)return;
      if(!here()){refreshOnReturn=true;return;}
      if(!valid(data))throw Error();
      studyPage=before;olderStudies=typeof data.older_studies==="string"?data.older_studies:"";
      rememberMotion();
      const revealPage=progress?.beforeApply();
      // Once the reader moves away, keep their position through synchronous
      // report replacement. A newly focused control owns its own placement.
      if(movingPage&&!revealPage&&(document.activeElement===document.body||document.activeElement===message)){
        readingY=scrollY;
        for(const row of body.children){
          const heading=row.tagName==="H3",marker=heading?row:reportKeys.has(row)?row.querySelector(":scope > summary"):null;
          const place=elementPlacement(marker);
          if(!place?.full||place.rect.top<0||place.rect.bottom>innerHeight)continue;
          readingAnchors.push({row,heading:heading?row.textContent:null,marker,top:place.rect.top});
        }
      }
      // A first successful timestamp can wrap the toolbar and move the
      // still-owned button out of view. Capture ownership before that layout.
      revealReader=readerVisible&&keyboardRead===reader&&document.activeElement===refresh&&
        !readerScroll?.focused()&&scrollX===readerX&&scrollY===readerY&&readerFullyVisible();
      const partial=partialStudy?.reader.reveal()&&elementPlacement(partialStudy.control)?.visible?partialStudy.control:null;
      const motion=disclosureReader.snapshot(),active=document.activeElement,row=access&&serviceDisclosure(active);
      const permission=row?.dataset?.standingPermissionId;
      const visit=row?{id:row.dataset.serviceRequestId,
        permission:permission===undefined?undefined:permissionReaders(permission).length===1?permission:null,
        open:row.open,y:scrollY,reveal:motion!==active&&elementPlacement(active)?.full,control:active}:null;
      const summaryRow=access?(permission!==undefined?row:null):studyDisclosure(active);
      const placement=summaryRow&&active.parentElement===summaryRow&&motion!==active&&scrollOwner!==active&&elementPlacement(active);
      if(placement?.full)summaryVisit={control:active,top:placement.rect.top,width:innerWidth,height:innerHeight};
      show(data,null,motion||scrollOwner,nestedReader?.reveal(),partial,readAt);
      serviceVisit=visit;
      // A successful read hides the empty status. Hand focus back before
      // hiding it so a disabled Refresh never loses the keyboard to BODY.
      clearMessage=!!progress&&!pending;
      if(!clearMessage){
        if(pending)message.textContent="Still awaiting confirmation. Check the list before retrying.";
        else clearReadStatus();
      }
    }catch(error){
      if(seq!==serial)return;
      progress?.beforeApply();stale=true;
      if([401,403].includes(error?.status)){
        deniedRead=true;retiredReadFocus=retireRead();
      }else message.textContent="Could not refresh. Check your connection and try again.";
    }finally{
      scrollGuard.abort();readerScroll?.close();nestedReader?.close();disclosureReader.close();clearPartialStudy();
      if(seq===serial){
        const reveal=!!revealReader&&keyboardRead===reader&&document.activeElement===refresh;
        loading=false;leaveReader();controls();
        // Page reads use the same owned status/reader handoff as access
        // reads. A deliberate scroll or newer focus cannot reclaim it.
        const target=!deniedRead&&movingPage?(stale?action:body.querySelector(":scope > details[data-study-id] > summary")||(!latest.hidden?latest:refresh)):refresh;
        progress?.finish(target);
        restoreRetiredRead(retiredReadFocus);
        if(reveal&&here()&&document.activeElement===refresh){
          const place=elementPlacement(refresh),r=place?.rect;
          if(r&&(!place.full||r.top<0||r.bottom>innerHeight||r.left<0||r.right>innerWidth)){
            refresh.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
            const next=refresh.getBoundingClientRect();
            const delta=next.top<0?Math.floor(next.top):next.bottom>innerHeight?Math.ceil(next.bottom-innerHeight):0;
            if(delta&&Math.abs(delta)<=1&&next.height<=innerHeight)scrollBy({top:delta,behavior:"instant"});
          }
        }
        if(clearMessage&&message.firstChild===progress.placeholder){
          // A newer deliberate focus on the status itself still needs a
          // safe launcher when that particular status is about to disappear.
          if(document.activeElement===message)refresh.focus({preventScroll:true});
          message.textContent="";
        }
        restoreServiceReader(serviceVisit);
        // A visible, still-selected summary can keep a native press only
        // while it stays at the reader's actual viewport position.
        // Do not follow an old row or reclaim a deliberately parked reader.
        if(summaryVisit&&here()&&summaryVisit.control===document.activeElement&&summaryVisit.control.isConnected&&
           summaryVisit.width===innerWidth&&summaryVisit.height===innerHeight){
          const delta=summaryVisit.control.getBoundingClientRect().top-summaryVisit.top;
          if(Math.abs(delta)>.5)scrollBy({top:delta,behavior:"instant"});
        }
        if(readingY!==undefined){
          // A stable visible section or exact report can move above/below a
          // different page of studies. Keep its position, not the old pixels.
          let top=readingY;
          for(const anchor of readingAnchors){
            let marker=anchor.marker;
            if(anchor.heading){
              const matches=[...body.children].filter(row=>row.tagName==="H3"&&row.textContent===anchor.heading);
              marker=matches.length===1?matches[0]:null;
            }else if(anchor.row.parentElement!==body)marker=null;
            if(marker?.isConnected){top=scrollY+marker.getBoundingClientRect().top-anchor.top;break;}
          }
          if(scrollY!==top)scrollTo({top,behavior:"instant"});
        }
      }else progress?.finish(null);
      refresh.removeEventListener("blur",leaveReader);
      leaveReader();
    }
  }
  function commit(payload,question,withdraw=false,source=null){
    if(!available()||pending)return;
    if([...body.querySelectorAll("form[data-edited]")].some(form=>form!==source&&!form.closest("[data-attempt]")))
      question+="\nSaving will discard changes in other unfinished forms.";
    const ids=payload.action==="grant"?[payload.actor]:[];
    send({body:{...payload,request_id:crypto.randomUUID()},question,team,ids,withdraw});
  }
  async function send(intent){
    if(!intent||!available()||!sameScope(intent))return;
    if(!pending&&!canStart(intent)){controls();return;}
    if(!confirm(intent.question)||!available())return;
    if(!pending&&!canStart(intent)){controls();return;}
    const seq=++serial,request=intent.body,wasUnknown=!!pending;
    pending=intent;saving=true;
    const active=document.activeElement,action=active===retry||body.contains(active)&&active.matches("form button,.learn-change")?active:null;
    const progress=actionProgress(action,false,"Saving…","Still saving…");
    let deniedRead=false,retiredReadFocus;
    controls();
    try{
      const readAt=performance.now();
      let data=await api("learning_action",request);
      if(!valid(data))throw Error();
      let copy=receipt(data,intent);
      if(pending!==intent)return;
      pending=null;
      if(seq!==serial)return;
      if(!here()){refreshOnReturn=true;return;}
      // The receipt is settled already. Refresh the selected older page as
      // a separate GET; a connection failure can retain the confirmed latest
      // snapshot, but an explicit owner read denial retires that projection.
      if(!access&&studyPage){
        try{
          const current=await studyRead(studyPage);
          if(!valid(current))throw Error();
          copy=receipt({...current,result:data.result,request_id:data.request_id},intent);
          data=current;
        }catch(error){
          if(seq===serial){
            if([401,403].includes(error?.status)){
              progress.beforeApply();deniedRead=true;
              retiredReadFocus=retireRead("Change confirmed. Owner access is unavailable. Refresh to check your access.");
              if(!here())refreshOnReturn=true;
              return;
            }
            studyPage="";copy+=" Latest experiments shown.";
          }
        }
        if(seq!==serial)return;
        if(!here()){refreshOnReturn=true;return;}
      }
      olderStudies=typeof data.older_studies==="string"?data.older_studies:"";
      progress.beforeApply();show(data,request,null,false,null,readAt);
      message.textContent=copy;
    }catch(error){
      if(pending!==intent)return;
      const limited=error.status===429;
      // A rate limit is transient, not a validation refusal. Keep the same
      // immutable reviewed request for a deliberate retry and receipt check.
      const certain=!wasUnknown&&error.status>=400&&error.status<500&&error.status!==408&&!limited;
      if(certain)pending=null;
      if(seq!==serial||!here())return;
      progress.beforeApply();stale=error.status===409||error.status===428;
      message.textContent=!certain?(limited?"No confirmation. Rate limited. Wait before retrying the same request.":
        "No confirmation. Retry sends the same request."):stale?
        "Access or the record changed. Refresh and review it again.":"Could not save. Check the selected scope and values.";
    }finally{
      saving=false;
      if(seq!==serial&&here())read();
      controls();progress.finish(seq===serial?(deniedRead?refresh:message):null);
      if(seq===serial)restoreRetiredRead(retiredReadFocus);
    }
  }
  function reset(){
    serial++;clearTimeout(timer);draftReader?.close();draftReader=null;
    loading=stale=dirty=refreshOnReturn=false;team=studyPage=olderStudies="";board=null;grantDeadlines.clear();asOf.textContent=message.textContent="";
    pages.hidden=true;body.replaceChildren();refresh.removeAttribute("aria-describedby");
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
    editing,sharingControls,
    hasDraft:()=>dirty||!!pending,
    update(visible,sharedWork){
      box.hidden=!visible;
      if(!visible)return;
      sharing=sharedWork?.enabled===true&&sharedWork.explicit===true;
      blocked=false;
      if(refreshOnReturn&&here()){refreshOnReturn=false;read();}
      controls();
    },
    lock({checking=false}={}){
      // Returning to a tab cannot reopen a draft already locked by a
      // failed workspace read. Only a successful update can unlock it.
      blocked=checking&&blocked!=="locked"?"checking":"locked";
      controls();
    },
    leave(clear){
      if(clear)pending=null;
      box.hidden=true;box.open=false;reset();
    }
  };
}
export function learningPanel(access){
  const work=section($("experiments"),studies,access),settings=section($("permissions"),permissions,access);
  return {
    editing:()=>work.editing()||settings.editing(),
    sharingChanged:settings.sharingControls,
    hasDraft:()=>work.hasDraft()||settings.hasDraft(),
    update(view,sharedWork){
      work.update(access.owner()&&view==="activity");
      settings.update(access.owner()&&view==="settings",sharedWork);
    },
    leave(){work.leave();settings.leave();},
    clear(){work.leave(true);settings.leave(true);},
    lock(options){work.lock(options);settings.lock(options);}
  };
}
