import { $, node } from "./ui.js";

const operations={
  draft_pr:"Open a draft pull request",social_read:"Read social activity",publish:"Publish a post",
  correct:"Correct a post",rpc_rollout:"Roll out an RPC update",
  service_read:"Read from a service",service_write:"Write to a service",service_compute:"Run service compute",
  email_reply:"Reply to an inquiry",email_send:"Email an opted-in contact"
};
const email=action=>action==="email_reply"||action==="email_send";
const date=seconds=>new Date(seconds*1000).toLocaleString();
function dollars(micros){
  if(micros==null)return "Unknown";
  const digits=String(micros).padStart(7,"0");
  return "$"+Number(digits.slice(0,-6)).toLocaleString("en-US")+"."+
    digits.slice(-6).replace(/0+$/,"").padEnd(2,"0");
}
const label=s=>String(s||"").replaceAll("_"," ");
const identity=(people,id)=>people.has(id)?people.get(id).name+" ("+id+")":id;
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
    if(request&&e.submitter===submit&&!submit.disabled)commit(...request);
  };
  area.append(submit);form.append(area);box.append(form);valid();
  return box;
}
function referenceField(area){
  const ref=field(area,"source_ref","Report reference");
  ref.placeholder="e.g. onboarding-es-07";ref.maxLength=100;
  return ()=>{
    const value=ref.value.trim();
    return /^[\p{L}\p{N}_][\p{L}\p{N}_ .:/#-]{1,99}$/u.test(value)&&!value.includes("://")?value:null;
  };
}
function finalCost(item,commit){
  return editor("Record final cost","Confirm cost",commit,area=>{
    area.append(note("Record the total once. Enter 0 only for confirmed free work. Leave it blank if unknown."));
    const cost=field(area,"cost","Final cost in USD","usd"),reference=referenceField(area);
    area.append(note("Use an aggregate reference without names or links. Recording a cost resets reviews."));
    return ()=>{
      const source_ref=reference(),cost_micros=micros(cost);
      if(!source_ref||!Number.isSafeInteger(cost_micros))return;
      return [{action:"observe",id:item.id,revision:item.revision,source_ref,cost_micros},
        "Record a final cost of "+dollars(cost_micros)+" for #"+item.id+" · "+item.title+"?\n"+
        item.subject+" · "+source_ref+"\nThis resets reviews."+
        (cost_micros>item.budget_micros?" The amount exceeds the budget and stops this experiment.":"")];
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
    const warning=note("");area.append(warning);
    return ()=>{
      if(now()<item.start||now()>=item.end){
        warning.textContent="Outside the observation window. Refresh to check this experiment.";
        return;
      }
      const numerator=n.valueAsNumber,denominator=d.valueAsNumber,source_ref=reference(),cost_micros=micros(cost);
      n.setCustomValidity(numerator>denominator?"Outcomes cannot exceed the total.":"");
      if(!source_ref||!n.validity.valid||!d.validity.valid||Number.isNaN(cost_micros))return;
      return [{action:"observe",id:item.id,revision:item.revision,numerator,denominator,source_ref,cost_micros},
        "Record "+numerator+" of "+denominator+" for #"+item.id+" · "+item.title+"?\n"+
        item.subject+" · "+item.metric+"\nReport "+source_ref+" · Cost "+dollars(cost_micros)];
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
  box.append(facts([
    ["Lead",lead],["Hypothesis",item.hypothesis],["Cohort",item.subject],
    ["Metric",[label(item.metric),item.unit].filter(Boolean).join(" · ")],["Source",item.source==="owner"?"Owner report":label(item.source)],
    ["Window",date(item.start)+" – "+date(item.end)],["Minimum sample",item.minimum],
    ["Target",item.threshold!=null?(item.direction==="down"?"Decrease":"Increase")+" by "+item.threshold+" percentage points":null],
    ...(item.simulated?[]:[["Baseline",quantity(item.baseline)],["Baseline source",label(item.baseline_source)],
      ["Observed",quantity(item.observed)],
      ["Missing at baseline",item.baseline?.missing],["Missing now",item.observed?.missing],
      ["Evidence",item.verified?"Verified":"Unverified"],["Budget",item.budget_micros==null?null:dollars(item.budget_micros)],
      ["Spent",dollars(item.spend_micros)],
      ["Cost per success",item.spend_micros>0&&item.cost_per_success_micros===0?"Less than $0.000001":dollars(item.cost_per_success_micros)],
      ["Artifact",item.evidence_verified==null?null:item.evidence_verified?"Verified":"Unverified"],
      ["Method version",item.method_version||null],["Method use",label(item.method_use)],
      ["Reused from",item.reused_from?"Experiment #"+item.reused_from:null]]),
    ["Stop rule",item.stop_rule],["Decision",label(item.decision)],["Reason",item.reason],["Lesson",item.lesson]
  ]));
  for(const r of item.reviewers||[])box.append(brief(r.name,[label(r.decision),r.reason].filter(Boolean).join(" · ")));
  const others=includes.map(id=>"#"+id).join(", ");
  if(others)box.append(brief("Overlap",others));
  const buttons=node("div","buttons");
  const question=(others&&active?"Please review the overlap with "+others+" and suggest how to separate the cohorts for ":
    "What does the evidence show for ")+"experiment #"+item.id+" — "+item.title+"?";
  for(const actor of new Set(["coordinator",item.lead_id])){
    if(people.has(actor))buttons.append(button(actor==="coordinator"?"Ask Aster":"Ask lead",()=>ask(actor,question)));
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
function studies(body,data,people,commit,now,ask){
  const current=[],history=[];
  for(const item of data.studies){
    const open=["proposed","running","review"].includes(item.status);
    (open?current:history).push(study(item,people,ask,commit,now));
  }
  if(current.length)body.append(node("h3","","Current"),...current);
  if(data.outcomes?.length){
    body.append(node("h3","","Outcomes"));
    for(const outcome of data.outcomes){
      const row=detail(outcome.title,[label(outcome.status),label(outcome.source)].filter(Boolean).join(" · "));
      if(outcome.detail)row.append(node("p","",outcome.detail));
      body.append(row);
    }
  }
  if(history.length)body.append(node("h3","","Past experiments"),...history);
  if(!body.childElementCount)body.append(node("p","","No experiments or outcomes yet. Ask Aster about a question you want the team to test."));
}

function grantForm(targets,people,commit,now,token){
  return editor("New permission","Review permission",commit,area=>{
    const selection=field(area,"target","Action and target","select");
    targets.forEach((t,i)=>selection.add(new Option(operations[t.action]+" · "+t.label,String(i))));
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
      if(target){
        info.push(operations[target.action],target.label);
        if(!target.label.includes(target.target)&&!target.action.startsWith("service_")&&!email(target.action))info.push(target.target);
        info.push("Minimum per action "+dollars(target.minimum_micros));
        if(target.operator)info.push("Requires "+identity(people,target.operator));
        if(target.action.startsWith("service_"))info.push("Covers this category on this connection only. The per-action cap also applies.");
        if(target.action==="publish"||target.action==="correct")info.push("A manager’s approval can send the post publicly.");
        if(target.action==="email_reply")info.push("Replies go to the sender. Calendar replies go only to the verified organizer.");
        if(target.contact)info.push(target.contact.address,target.contact.purpose,"Consent ends "+date(target.contact.expires_at));
      }
      description.textContent=info.join(" · ");
    }
    chooseMember();
    const numbers=node("div","learn-fields");area.append(numbers);
    const rate=field(numbers,"day_limit","Daily actions","number","1");rate.min="1";rate.max="1000";
    const hours=field(numbers,"hours","Hours valid","number","24");hours.min="2";hours.max="2160";
    const total=field(numbers,"limit","Total USD","usd","0"),max=field(numbers,"max","USD per action","usd","0");
    const included=confirmation(area,"included","I confirmed my plan includes this email at no extra charge.");
    selection.onchange=()=>{included.checked=false;chooseMember();};
    actor.onchange=()=>{team.checked=included.checked=false;};
    team.onchange=()=>{included.checked=false;};
    const price=note("");area.append(price);
    area.append(note("1–1,000 actions a day for 2–2,160 hours. Use up to six decimal places."));
    const proof=field(area,"evidence","Evidence required"),remedy=field(area,"remedy","How to undo or correct it");
    area.append(note("Use a brief instruction for each. Leave out credentials and personal data."));
    return ()=>{
      const target=targets[selection.value],actorId=actor.value,person=people.get(actorId);
      const reports=person&&person.rank!=="staff"&&!email(target?.action)?branch(people,actorId,true):[];
      const simulated=reports.some(id=>people.get(id).simulated);
      include.hidden=reports.length<2||simulated;
      if(include.hidden)team.checked=false;
      const ids=!person?[]:team.checked?reports:[actorId];
      const missing=target?.operator&&!ids.includes(target.operator);
      who.textContent=person?audience(ids)+(simulated?" · Cannot include a team with simulated members.":"")+
        (missing?" · Include the account operator.":""):"";
      const limit_micros=micros(total),max_micros=micros(max);
      const zero=email(target?.action)&&max_micros===0;
      included.parentNode.hidden=!zero;
      if(!zero)included.checked=false;
      const warning=max_micros>limit_micros?"The per-action limit cannot exceed the total.":
        target?.contact?.expires_at<=now()?"This contact’s consent expired. Refresh the list.":
        target&&max_micros<target.minimum_micros?"Allow at least "+dollars(target.minimum_micros)+" per action.":"";
      price.textContent=warning;max.setCustomValidity(warning);
      const evidence=proof.value.trim(),correction=remedy.value.trim();
      if(!target||!person||person.simulated||missing||(zero&&!included.checked)||!evidence||!correction||!hours.validity.valid||!rate.validity.valid||
        !total.validity.valid||!max.validity.valid||!Number.isSafeInteger(limit_micros)||!Number.isSafeInteger(max_micros))return;
      const day_limit=rate.valueAsNumber,expires_at=now()+hours.valueAsNumber*3600;
      return [{action:"grant",scope:token,actor:actorId,team:team.checked,operation:target.action,target:target.target,
        day_limit,expires_at,limit_micros,max_micros,evidence,remedy:correction,confirm:true,...(zero?{included:true}:{})},
        "Allow this action without asking each time?\n\n"+scope(people,actorId,team.checked)+"\n"+
        operations[target.action]+" · "+target.label+"\n"+target.target+
        (target.contact?"\n"+target.contact.address+" · "+target.contact.purpose+"\nConsent ends "+date(target.contact.expires_at):"")+
        (zero?"\nIncluded email pricing confirmed.":"")+
        "\nUp to "+day_limit+" per day until "+date(expires_at)+"\n"+dollars(limit_micros)+" total · "+
        dollars(max_micros)+" per action\n"+audience(ids)+"\nEvidence · "+evidence+"\nCorrection · "+correction];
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

function permissions(body,data,people,commit,now){
  const targets=grantTargets(data,people,now());
  if(!data.grants.length)body.append(node("p","","No standing permissions. Each permission covers one action on one target."));
  for(const g of data.grants){
    const op=operations[g.action]||label(g.action),actor=identity(people,g.actor);
    const status=g.expires_at<=now()&&g.status!=="revoked"?"expired":g.status;
    const saved=audience(g.members),target=targets.find(t=>t.target===g.target&&t.action===g.action);
    const title=target?.label||(email(g.action)?"":g.target);
    const box=detail("#"+g.id+" · "+op,status+(g.available?"":" · Target unavailable")+" · "+actor+(title?" · "+title:""));
    box.append(facts([["Approved people",saved],["Target",g.target],["Expires",date(g.expires_at)],
      ["Actions per day",g.day_limit],["Total",dollars(g.limit_micros)],["Per action",dollars(g.max_micros)],
      ["Spent",dollars(g.spent_micros)],["Held",dollars(g.held_micros)],["Evidence",g.evidence],["Correction",g.remedy]]));
    if(g.team)box.append(note("Only the approved reporting paths qualify. Later hires are excluded."));
    if(email(g.action)&&g.included)box.append(note("Included email pricing confirmed."));
    if(status==="paused")box.append(note("To re-enable access, revoke this permission and create a new one."));
    const buttons=node("div","buttons");
    for(const action of status==="active"?["pause","revoke"]:status==="paused"?["revoke"]:[]){
      const title=action==="pause"?"Pause":"Revoke";
      buttons.append(button(title,()=>commit({action,id:g.id,revision:g.revision},
        title+" permission #"+g.id+"?\n"+actor+"\n"+saved+"\n"+op+" · "+g.target),"learn-change"));
    }
    if(buttons.childElementCount)box.append(buttons);
    body.append(box);
  }
  if(targets.length&&[...people.values()].some(p=>!p.simulated))body.append(grantForm(targets,people,commit,now,data.scope));
  else body.append(node("p","","No eligible targets. Connect a project account or configure a supported integration."));
  correspondence(body,data.mail,targets,people,commit,now);
  body.append(button("Project accounts · X and Reddit",()=>{
    const resources=$("resources"),accounts=$("project-accounts");
    resources.open=accounts.open=true;
    const entry=accounts.hidden?resources:accounts;
    entry.querySelector("summary").focus();entry.scrollIntoView({block:"start"});
  },"quiet"));
}

function matchesGrant(grant,intent){
  const b=intent.body;
  return grant.action===b.operation&&(!b.included||grant.included===true)&&["actor","team","target","expires_at","day_limit","limit_micros",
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
    return "Opt-in recorded. Use New permission to allow email to this contact.";
  }
  if(row.status!==expected)throw Error();
  return cancel?"Email #"+r.id+" cancelled before sending.":"Consent withdrawn for contact #"+r.id+".";
}
function receipt(data,intent){
  const b=intent.body,r=data.result,study=b.action==="observe"||b.action==="stop_study";
  if(data.request_id!==b.request_id||!Number.isSafeInteger(r?.id)||r.id<1||(b.id!=null&&r.id!==b.id))throw Error();
  if(b.action.startsWith("mail_"))return mailReceipt(data,intent);
  if(!Number.isSafeInteger(r.revision)||r.revision<1)throw Error();
  const row=(study?data.studies:data.grants).find(item=>item.id===r.id);
  const costOnly=b.action==="observe"&&!("numerator" in b);
  if(b.action==="grant"){
    if(!row||r.revision!==1||!matchesGrant(row,intent))throw Error();
  }else if(r.revision!==(b.revision+1)&&!(b.action==="observe"&&r.revision===b.revision+2))throw Error();
  if(study&&!row)return "Receipt #"+r.id+" · revision "+r.revision+". This experiment is outside the current list.";
  if(!Number.isSafeInteger(row?.revision)||row.revision<r.revision)throw Error();
  if(costOnly&&row.revision===r.revision&&row.spend_micros!==b.cost_micros)throw Error();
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
  let team="",timer,offset=0,board,refreshOnReturn=false;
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
    for(const item of body.querySelectorAll("fieldset,.learn-change"))item.disabled=!available()||!!pending;
  }
  function show(data){
    if(!valid(data))throw Error();
    board=data;
    const people=roster(data);
    team=signature(people);offset=data.now*1000-Date.now();
    asOf.textContent="Updated "+date(data.now);
    const mailOpen=body.querySelector("#correspondence")?.open;
    stale=false;dirty=false;body.replaceChildren();
    draw(body,data,people,commit,now,ask);
    if(mailOpen&&$("correspondence"))$("correspondence").open=true;
  }
  async function read(manual=false){
    if(!here()||loading||saving)return;
    if(manual&&dirty&&!pending&&!confirm("Discard unsaved changes and refresh?"))return;
    const seq=++serial;
    loading=true;controls();message.textContent="Loading…";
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
  function commit(payload,question,withdraw=false){
    if(!available()||pending)return;
    const ids=payload.action==="grant"?branch(roster(board),payload.actor,payload.team):[];
    const sender=payload.action==="mail_contact"?board.mail.inquiries.find(q=>q.id===payload.source&&q.actor===payload.actor)?.sender:null;
    send({body:{...payload,request_id:crypto.randomUUID()},question,team,ids,sender,withdraw});
  }
  async function send(intent){
    if(!intent||!available()||!sameScope(intent)||!confirm(intent.question)||!available())return;
    const seq=++serial,request=intent.body,wasUnknown=!!pending;
    pending=intent;saving=true;controls();message.textContent="Saving…";
    try{
      const data=await api("learning_action",request);
      if(!valid(data))throw Error();
      const copy=receipt(data,intent);
      if(pending!==intent)return;
      pending=null;
      if(seq!==serial)return;
      if(!here()){refreshOnReturn=true;return;}
      show(data);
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
  body.oninput=()=>{dirty=true;if(available()&&!pending)message.textContent="";};
  box.ontoggle=()=>{if(box.open)read();else reset();};
  return {
    hasDraft:()=>dirty||!!pending,
    review(){
      if(box.hidden||!owner())return;
      if(!box.open)box.open=true;
      else if(!pending&&!dirty)read();
      box.querySelector("summary").focus();box.scrollIntoView({block:"start"});
    },
    update(visible){
      box.hidden=!visible;
      if(!visible)return;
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
    hasDraft:()=>work.hasDraft()||settings.hasDraft(),
    update(view){
      work.update(access.owner()&&view==="activity");
      settings.update(access.owner()&&view==="settings");
    },
    leave(){work.leave();settings.leave();},
    clear(){work.leave(true);settings.leave(true);},
    lock(){work.lock();settings.lock();}
  };
}
