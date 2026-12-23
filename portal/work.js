import { $, node, text, answerWithSources, waitTime, showProgress } from "./ui.js";
import { storyboardPanel } from "./storyboard.js";
import { researchEvidence } from "./research.js";

const labels={
  needs_decision:"Your decision needed",
  active:"In progress",proposed:"Proposed",done:"Done",accepted:"Reviewed",
  blocked:"Blocked",paused:"Paused",answered:"Answered",unanswered:"In progress",waiting_release:"Awaiting release",
  draft:"Draft",drafted:"Drafted",uncertain:"Needs a check",queued:"Queued",working:"In progress",
  testing:"Testing",revision_requested:"Changes requested",historical:"Earlier version",failed:"Needs attention",
  running:"In progress",starting:"Starting",stopping:"Stopping",completed:"Done",cancelled:"Cancelled",
  unresolved:"No final receipt · allowance held",
  unknown:"Checking provider receipt",limit:"Session budget reached",rejected:"Provider declined"
};

export function decisionWait(info,now,memberName,same){
  const panel=$("owner-wait");
  if(!info||!(info.open||info.history.length)){
    panel.hidden=true;panel.open=false;panel.replaceChildren();return;
  }
  panel.hidden=false;
  if(!same||!panel.firstChild){
    const stats=[info.answered_30d+" answered"];
    if(info.mean_seconds_30d!=null)stats.push(waitTime(info.mean_seconds_30d)+" average wait");
    if(info.superseded_30d)stats.push(info.superseded_30d+" superseded");
    panel.replaceChildren(node("summary"),node("small","","Past 30 days · "+stats.join(" · ")),
      node("small","","Time starts when a member asks you directly or the coordinator refers the question to you."));
    if(info.unavailable)panel.append(node("small","",info.unavailable+" unavailable · Excluded from answer times"));
    for(const row of info.history){
      const label="Decision #"+row.id;
      if(row.status!=="answered"){
        panel.append(node("small","",label+" · "+(row.status==="superseded"?"Superseded":"Unavailable")));
        continue;
      }
      const via=row.route==="direct"?"direct":"via the coordinator";
      const line=node("small","",label+" · "+memberName(row.lead_id)+" · "+via+" · "+row.title);
      line.append(node("br"),document.createTextNode("Answered in "+waitTime(row.wait_seconds)+" · "+
        new Date(row.answered_at*1000).toLocaleString()));
      panel.append(line);
    }
  }
  panel.firstChild.textContent="Owner decisions · "+(info.open?
    info.open+" waiting · oldest "+waitTime(now-info.oldest_at):"None waiting");
  for(const label of $("initiatives").querySelectorAll("[data-wait]"))
    label.textContent="Waiting "+waitTime(now-Number(label.dataset.wait));
}

function workStatus(item){
  if(item.review)return "Ready for your review";
  if(item.category==="Task"&&item.status==="completed"){
    if(item.research_scope?.trial_rule_error)return "Evidence on hold";
    const check=item.assessment?.status;
    if(check==="needs_revision")return "Check found gaps";
    if(check&&check!=="pass")return check==="pending"?"Check pending":"Check not confirmed";
    const review={unscored:"Unscored",pending:"Review pending",met:"Verified",uncertain:"Inconclusive",
      revise:"Follow-up requested",escalate:"Escalated",archived:"Review archived"}[item.quality?.status];
    if(review)return review;
  }
  return labels[item.status]||item.status.replaceAll("_"," ");
}

function receipt(item,memberName,measurements){
  const detail=node("details","trace");
  detail.append(node("summary","",item.answer?"Read result":"Execution details"));
  if(item.answer)detail.append(answerWithSources(item.answer));
  const facts=[];
  if(item.effort)facts.push(item.effort==="persistent"?"Persistent requested":"Max reasoning requested");
  if(item.verify)detail.append(node("p","", "Success test · "+item.verify));
  if(item.helpers&&!item.helper_count)facts.push("Up to "+item.helpers+" helpers requested");
  if(item.turn_count)facts.push(item.turn_count+(item.turn_count===1?" turn":" turns"));
  if(item.helper_count)facts.push(item.helper_count+(item.helper_count===1?" helper answered":" helpers answered"));
  if(item.assessment){
    const a=item.assessment;
    const verdict={pending:"Independent check pending",pass:"Independent check passed",
      needs_revision:"Independent check found gaps",cancelled:"Independent check cancelled"}[a.status];
    detail.append(node("p","",(verdict||"Independent check unconfirmed")+(a.revised?" · Revised once":"")));
  }
  if(item.research_scope){
    const r=item.research_scope;
    detail.append(node("p","","Scope #"+r.scope_id+" v"+r.scope_revision+" · "+r.subjects.join(", ")),
      node("small","","Required subjects confirmed by "+(r.reviewer==="owner"?"you":memberName(r.reviewer))+"."));
    if(item.owner_check){
      const check=item.owner_check;
      if(r.trial_rule){
        detail.append(node("strong","","Original requirement"));
        researchEvidence(detail,r,measurements);
      }
      detail.append(node("strong","",check.accepted?"Evidence met the confirmed requirements":
        "Unscored · Evidence did not meet the confirmed requirements"));
      researchEvidence(detail,check,measurements);
      detail.append(node("p","","Owner’s reason · "+check.reason));
    }else researchEvidence(detail,r,measurements);
  }else if(item.research_scope===null){
    detail.append(node("small","","No independently confirmed scope. Start a new assignment to qualify for credit."));
  }
  if(item.quality){
    const q=item.quality;
    const label={unscored:"Unscored",pending:"Awaiting manager review",met:"Criterion met",uncertain:"Evidence inconclusive",
      revise:"Another check requested",escalate:"Escalated",archived:"Review archived"}[q.status];
    if("credit" in q)detail.append(node("small","",q.credit?"Earned one research milestone.":"No additional research credit."));
    const scope=q.route?" · "+q.route+" up to $"+(q.cents/100).toFixed(2):"";
    const coverage=q.targets?" · "+(q.targets-q.unknown)+" of "+q.targets+" assessed":"";
    detail.append(node("p","",label+coverage+scope+(q.followup?" · Task #"+q.followup:"")));
  }
  if(item.searches)facts.push(item.searches+(item.searches===1?" search":" searches"));
  if(item.commands)facts.push(item.commands+(item.commands===1?" command":" commands"));
  if(item.cached!=null)facts.push(item.cached.toLocaleString()+" cached input tokens");
  facts.push(item.spent!=null?"$"+(item.spent/100).toFixed(2)+" reported":"Cost unconfirmed");
  detail.append(node("small","",facts.join(" · ")));
  if(item.session)detail.append(node("code","pin",item.session));
  return detail;
}

function brief(item,load,memberName,storyboard,ask,available){
  const detail=node("details","trace"),body=node("div");
  detail.append(node("summary","","Details · "+item.category+" #"+item.id),body);
  let serial=0;
  detail.ontoggle=async()=>{
    const request=++serial;
    if(!detail.open){body.replaceChildren();return;}
    body.replaceChildren(showProgress(node("small"),"Loading…","Still loading details…"));
    try{
      const data=await load(item);
      if(!detail.isConnected){delete detail.dataset.version;return;}
      if(serial!==request||!detail.open)return;
      if(data.id!==item.id||data.revision!==item.revision||data.updated_at!==item.updated_at||data.lead_id!==item.lead_id||
         data.status!==item.status||data.title!==item.title||
         JSON.stringify(data.held_fields)!==JSON.stringify(item.held_fields))throw Error("This item changed. Refresh Work.");
      const parts=[];
      const section=(heading,content)=>{
        if(content)parts.push(node("small","",heading),node("p","",content));
      };
      if(item.category==="Project"){
        section("Brief",data.body);
        if(data.latest&&data.latest!==data.body&&data.latest!==data.blocker)
          section("Latest update"+(data.updated_by?" · "+memberName(data.updated_by):""),data.latest);
        section("Blocked by",data.blocker);
        if(data.work) section((data.unconfirmed_work?"Earlier link · unconfirmed · ":"")+
          "Work #"+data.work.id+" · "+data.work.title,data.work.body);
        if(data.work_notice)parts.push(node("small","",data.work_notice));
        if(data.reconfirmation){
          const {notice,actor,draft,stage}=data.reconfirmation;
          parts.push(node("small","needed",notice));
          if(actor&&draft&&available(actor)){
            const request=node("button","",stage==="submit"?"Draft resubmission request":"Draft review request");
            request.onclick=()=>ask(actor,"project #"+item.id,item.title,draft);
            parts.push(request);
          }
        }
        if(data.work?.media&&storyboard){
          const m=data.work.media;
          if(m.project_id!==item.id||m.work_id!==data.work.id||
             JSON.stringify([m.pin,m.review_id])!==JSON.stringify(item.media_revision))
            throw Error("This storyboard changed. Refresh Work.");
          const lead=data.lead_id,original=lead===m.author;
          const prompt=original?"Please revise Work #"+m.work_id+" and attach the correction to Project #"+item.id+". ":
            "Please create your own corrected storyboard from Work #"+m.work_id+
            " and attach it to Project #"+item.id+". Keep the original citations. ";
          const revise=available(lead)&&(original||!data.unconfirmed_work)?
            ()=>ask(lead,"work #"+m.work_id,item.title,prompt):null;
          parts.push(storyboardPanel(data.work,storyboard,revise));
        }
        if(data.manager_id!==data.lead_id)parts.push(node("small","","Managed by "+memberName(data.manager_id)));
      }else{
        section("What needs checking",data.criteria);
        section("Next step",data.next_action);
        section("Decision",data.decision);
        section("Evidence",data.evidence);
        if(data.due_at&&data.status!=="answered")parts.push(node("small","","Due "+new Date(data.due_at*1000).toLocaleString()));
      }
      body.replaceChildren(...(parts.length?parts:[node("p","","No further details yet.")]));
    }catch(error){
      if(!detail.isConnected)delete detail.dataset.version;
      else if(serial===request)body.replaceChildren(node("p","",error.message||"Reopen Details to retry."));
    }
  };
  return detail;
}

function initiative(item,{memberName,measurements,elapsed,review,ask,available,browser,details,decide,storyboard}){
  const card=node("article","initiative");
  card.dataset.key=item.category+"-"+item.id;
  card.append(node("small",item.review?"needed":"",workStatus(item)),
    node("strong","",item.title),node("small","",memberName(item.lead_id)+" · "+elapsed(item.updated_at)));
  if(item.held_fields?.length)card.append(node("small","needed","Some details are hidden because their evidence changed."));
  if(item.category==="Task")card.append(receipt(item,memberName,measurements));
  if(details&&["Project","Case"].includes(item.category))card.append(brief(item,details,memberName,storyboard,ask,available));
  const buttons=node("div","buttons");
  if(item.category==="Decision"){
    const since=node("span","",elapsed(item.updated_at));
    since.dataset.wait=String(item.updated_at);
    card.lastChild.replaceChildren(memberName(item.lead_id)+" · ",since);
    const answer=node("button","primary","Answer");
    answer.onclick=()=>decide(item);
    buttons.append(answer);
    card.append(buttons);
    return card;
  }
  if(item.browser){
    const auth=item.browser.kind==="browser_authentication";
    if(item.browser.stage==="pending"){
      const open=node("button","primary",auth?"Review sign-in":"Review website");
      open.onclick=()=>browser(item);
      buttons.append(open);
    }else card.append(node("small","",item.browser.stage==="sent"?
      "Waiting for confirmation. Studio won’t resubmit.":"Response received. Waiting for the browser."));
  }
  if(item.review){
    const open=node("button","primary","Review patch");
    open.onclick=()=>review(item.id);
    buttons.append(open);
  }
  for(const actor of new Set(["coordinator",item.lead_id])){
    if(!available(actor))continue;
    const btn=node("button","",actor==="coordinator"?"Ask "+memberName(actor):"Ask lead");
    btn.onclick=()=>ask(actor,(item.case_id?"case #"+item.case_id:item.category.toLowerCase()+" #"+item.id),item.title);
    buttons.append(btn);
  }
  card.append(buttons);
  return card;
}

export function expandedWork(){
  return new Map(Array.from($("initiatives").querySelectorAll("details[open]"),
    detail=>[detail.closest("article").dataset.key,detail]));
}
export function drawWork(items,actions,previous=expandedWork()){
  const cards=items.map(item=>{
    const card=initiative(item,actions),detail=card.querySelector("details"),old=previous.get(card.dataset.key);
    if(detail){
      const key=JSON.stringify([item.title,item.lead_id,item.status,item.updated_at,item.revision,item.media_revision,item.held_fields]);
      detail.dataset.version=key;
      if(old&&old.dataset.version===key&&item.category!=="Task")detail.replaceWith(old);
      else if(old)detail.open=true;
    }
    return card;
  });
  $("initiatives").replaceChildren(...(cards.length?cards:[node("p","empty","Team initiatives will appear here.")]));
}

// Inbox and Work open the same question. No ordinary chat or read receipt
// can resolve it. Keep text and the request ID across a lost response.
export function decisionPrompt({api,refresh,notice,memberName,version,ready}){
  let current;
  const validId=value=>Number.isSafeInteger(value)&&value>0;
  function close(){
    if(current){
      current.dialog.close();current.dialog.remove();current=null;
    }
  }
  function matches(source,card){
    return card?.category==="Decision"&&card.status==="needs_decision"&&
      ["id","revision","lead_id","title","work_id","work_version","question","recommendation","route"]
        .every(key=>!(key in source)||source[key]===card[key]);
  }
  function check(inbox,cards){
    if(!current||current.changed)return;
    const source=current.source;
    if(inbox&&!inbox.latest.some(row=>row.kind==="decision"&&row.thread==="decision:"+source.id&&
       row.id===source.revision&&row.sender===source.lead_id&&row.title===source.title))return current.stale();
    if(cards){
      const card=cards.find(row=>matches(source,row));
      if(!card)return current.stale();
      current.source=card;
    }
  }
  async function open(source,inbox,cards){
    if(!ready()||current)return;
    const {id,revision}=source,who=memberName(source.lead_id);
    let data,request,unconfirmed=false;
    const dialog=node("dialog","site-request"),content=node("div"),status=showProgress(node("p"),"Loading…","Still loading the decision…");
    const form=node("form"),buttons=node("div","buttons"),later=node("button","","Later");
    const send=node("button","primary","Send decision"),input=node("textarea");
    const item=current={source,dialog,stale(){
      item.changed=true;
      content.replaceChildren();
      input.value="";input.disabled=true;
      if(item.sending)return;
      // A successful write also removes its source. Only replay the exact
      // original request, on demand, to retrieve its idempotent receipt.
      send.disabled=!unconfirmed;
      send.textContent=unconfirmed?"Retry same answer":"Send decision";
      later.textContent=unconfirmed?"Close":"Later";
      status.textContent=unconfirmed?"Answer unconfirmed. Check "+who+"’s private chat or retry the original answer.":
        "This request is no longer current. Check Work before answering.";
    }};
    const live=()=>item===current;
    const pinned=version();
    function dismiss(){
      if(item.sending)return;
      close();
      if(unconfirmed)notice("Answer unconfirmed. Check "+who+"’s private chat.");
    }
    dialog.setAttribute("aria-label","Owner decision");
    dialog.oncancel=e=>{e.preventDefault();dismiss();};
    later.type="button";later.onclick=dismiss;
    send.type="submit";send.disabled=true;
    input.required=true;input.rows=3;input.maxLength=1200;
    input.oninput=()=>{send.disabled=item.changed||!input.value.trim();};
    status.setAttribute("role","status");
    buttons.append(later,send);form.append(content,status,buttons);dialog.append(form);
    document.body.append(dialog);dialog.showModal();later.focus();
    check(inbox,cards);
    if(item.changed)return;
    try{data=await api("briefing",null,"&item=decision:"+id);}
    catch(e){if(live()&&!item.changed)status.textContent=e.message||"Reopen this request to try again.";return;}
    if(!live()||item.changed)return;
    const direct=data.route==="direct"&&revision===id&&data.recommendation==="";
    if(!matches(item.source,data)||!validId(id)||!validId(revision)||(!direct&&revision<=id)||!data.lead_id)return item.stale();
    const linked=data.work?validId(data.work_id)&&validId(data.work_version):data.work_id===0&&data.work_version===0;
    if(!linked)return item.stale();
    item.source=data;
    content.append(node("small","",who+" · Decision #"+id),node("h2","",data.title),
       node("p","",data.question));
    if(!direct)content.append(node("strong","","Coordinator’s recommendation"),node("p","",data.recommendation));
    if(data.work){
      const work=node("details","trace");
      work.append(node("summary","","Work #"+data.work_id+" · Revision "+data.work_version+" · "+data.work.title),
                  node("p","answer",data.work.body));
      content.append(work);
    }
    const label=node("label","","Your answer to "+who);
    label.append(input);
    content.append(label,node("small","","Private direction only. Permissions and external systems stay unchanged."));
    status.textContent="";
    form.onsubmit=async e=>{
      e.preventDefault();
      if(!live()||!ready()||item.sending||(item.changed&&!unconfirmed))return;
      const body=item.changed?request.body:input.value.trim();
      if(!body)return;
      if(request?.body!==body){
        unconfirmed=false;
        request={request_id:crypto.randomUUID(),version:pinned,event_id:id,
          revision,member_id:data.lead_id,work_id:data.work_id,work_version:data.work_version,body};
      }
      item.sending=send.disabled=later.disabled=input.disabled=true;
      showProgress(status,"Sending…","Still sending…");
      try{
        const receipt=await api("decision",request);
        if(receipt?.ok!==true||receipt.version!==request.version||receipt.question_id!==id||
           receipt.member_id!==request.member_id||!validId(receipt.event_id)||
           receipt.event_id<=revision||("request_id" in receipt&&receipt.request_id!==request.request_id))
          throw Error("No matching decision receipt.");
        if(live()){close();notice("Decision sent to "+who+".");}
      }catch(e){
        if(!live())return;
        item.sending=later.disabled=false;
        unconfirmed=e.status!==409&&(unconfirmed||!e.status||e.status>=500);
        if(e.status===409||item.changed)item.stale();
        else{
          send.disabled=input.disabled=false;
          status.textContent=unconfirmed?"No confirmation received. Retry the same answer to check.":e.message;
        }
      }finally{refresh();}
    };
  }
  return {open,close,check};
}

// A poll can replace the running task while a draft is open. Preserve the
// original target until the owner explicitly switches back to ordinary chat.
export function taskComposer(busy) {
  let active=null,pinned=null;
  function draw(current) {
    if(active?.id!==current?.id && document.activeElement===$("steer"))$("steer").blur();
    active=current;
    const stale=pinned&&pinned.id!==active?.id;
    $("task-option").hidden=!active&&!pinned;
    text("target-task",stale?"Task #"+pinned.id+" ended. Your draft is here.":
      active?"Task #"+active.id+" · "+active.title:"");
    text("steer",pinned?"Back to chat":"Steer task");
    text("composer",pinned?"Update for task #"+pinned.id:"Message");
    text("post",pinned?"Send to task":"Send");
    $("post").disabled=!!(busy()||stale);
    $("steer").disabled=busy();
  }
  $("steer").onclick=()=>{
    if(busy())return;
    pinned=pinned?null:active;
    draw(active);
    $("draft").focus();
  };
  return {draw,reset(){pinned=null;draw(null);},selected:()=>pinned?.id,
    ready:()=>!pinned||pinned.id===active?.id,refresh:()=>draw(active)};
}

// A provider request belongs to one task. The prompt lives outside the refreshed list.
export function sitePrompt(send){
  let dialog,deadline,current;
  function close(){
    clearTimeout(deadline);
    if(dialog){
      for(const el of dialog.querySelectorAll("input"))el.value="";
      dialog.close();dialog.remove();
    }
    dialog=current=null;
  }
  function check(items,until){
    if(current&&(!(until>Date.now())||!items.some(x=>x.category==="Task"&&x.id===current.id&&
       x.browser?.ticket===current.ticket&&x.browser.stage==="pending")))close();
  }
  function open(item,name,until){
    close();
    const p=item.browser, auth=p.kind==="browser_authentication";
    current={id:item.id,ticket:p.ticket};
    deadline=setTimeout(close,Math.max(0,until-Date.now()));
    dialog=node("dialog","site-request");
    const heading=auth?"Sign in for this task":"Allow website access?";
    dialog.setAttribute("aria-label",heading);
    dialog.oncancel=close;
    const form=node("form"),fields=node("div"),controls=node("div","buttons");
    form.autocomplete="off";
    form.append(node("small","",name+" · "+item.title),node("h2","",heading),node("strong","",p.origin));
    if(p.reason)form.append(node("p","",p.reason));
    form.append(node("small","",auth?
      "Verify the address first. Sign-in values go directly through Studio to OpenAI’s sign-in step and stay out of chat.":
      "This gives the member’s browser access to this site for this task. Actions on the site may happen without another prompt."));
    let method="",inputs=new Map();
    function draw(ids){
      fields.replaceChildren();inputs.clear();
      for(const id of ids){
        const f=p.fields[id],label=node("label","",f.label),input=node("input");
        input.required=f.required;input.maxLength=2048;input.type=f.kind==="email"?"email":"password";
        input.autocomplete="off";input.spellcheck=false;
        label.append(input);fields.append(label);inputs.set(id,input);
      }
    }
    if(auth){
      const options=Object.entries(p.options);
      if(options.length){
        const select=node("select"),label=node("label","","Sign-in method");
        select.add(new Option("Choose a method",""));select.required=true;
        for(const [key,o] of options)select.add(new Option(o.label,key));
        select.onchange=()=>{method=select.value;draw(p.options[method]?.fields||[]);};
        label.append(select);form.append(label);
      }else draw(Object.keys(p.fields));
    }
    const decline=node("button","",auth?"Cancel sign-in":"Deny");
    const approve=node("button","primary",auth?"Sign in":"Allow site");
    decline.type="button";approve.type="submit";
    function decide(decision){
      if(!(until>Date.now())||!current||p.ticket!==current.ticket)return close();
      const body={job:item.id,ticket:p.ticket,decision};
      if(decision==="submit"){
        body.method=method;
        body.fields=Object.fromEntries([...inputs].map(([key,input])=>[key,input.value]));
      }
      close();
      send(body);
    }
    decline.onclick=()=>decide(auth?"cancel":"deny");
    form.onsubmit=e=>{e.preventDefault();decide(auth?"submit":"approve");};
    const later=node("button","","Later");later.type="button";later.onclick=close;
    controls.append(later,decline,approve);form.append(fields,controls);dialog.append(form);
    document.body.append(dialog);dialog.showModal();later.focus();
  }
  return {open,close,check};
}
