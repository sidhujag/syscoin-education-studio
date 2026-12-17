import { $, node, text, answerWithSources } from "./ui.js";

const labels={
  active:"In progress",proposed:"Proposed",done:"Done",accepted:"Reviewed",
  blocked:"Blocked",paused:"Paused",answered:"Answered",unanswered:"In progress",waiting_release:"Awaiting release",
  draft:"Draft",drafted:"Drafted",uncertain:"Needs a check",queued:"Queued",working:"In progress",
  testing:"Testing",revision_requested:"Changes requested",historical:"Earlier version",failed:"Needs attention",
  running:"In progress",starting:"Starting",stopping:"Stopping",completed:"Done",cancelled:"Cancelled",
  unresolved:"No final receipt · allowance held",
  unknown:"Checking provider receipt",limit:"Session budget reached",rejected:"Provider declined"
};

function receipt(item){
  const detail=node("details","trace");
  detail.append(node("summary","",item.answer?"Read result":"Execution details"));
  if(item.answer)detail.append(answerWithSources(item.answer));
  const facts=[];
  if(item.effort)facts.push(item.effort==="persistent"?"Persistent requested":"Max reasoning requested");
  if(item.verify)detail.append(node("p","", "Success test · "+item.verify));
  if(item.helpers&&!item.helper_count)facts.push("Up to "+item.helpers+" helpers requested");
  if(item.turn_count)facts.push(item.turn_count+(item.turn_count===1?" turn":" turns"));
  if(item.helper_count)facts.push(item.helper_count+(item.helper_count===1?" helper answered":" helpers answered"));
  if(item.quality){
    const q=item.quality;
    const label={pending:"Awaiting assessment",met:"Criterion met",uncertain:"Evidence inconclusive",
      revise:"Another check requested",escalate:"Escalated",archived:"Review archived"}[q.status];
    const scope=q.route?" · "+q.route+" up to $"+(q.cents/100).toFixed(2):"";
    detail.append(node("p","",label+scope+(q.followup?" · Task #"+q.followup:"")));
  }
  if(item.searches)facts.push(item.searches+(item.searches===1?" search":" searches"));
  if(item.commands)facts.push(item.commands+(item.commands===1?" command":" commands"));
  if(item.cached!=null)facts.push(item.cached.toLocaleString()+" cached input tokens");
  facts.push(item.spent!=null?"$"+(item.spent/100).toFixed(2)+" reported":"Cost unconfirmed");
  detail.append(node("small","",facts.join(" · ")));
  if(item.session)detail.append(node("code","pin",item.session));
  return detail;
}

function brief(item,load,memberName){
  const detail=node("details","trace"),body=node("div");
  detail.append(node("summary","","Details · "+item.category+" #"+item.id),body);
  let serial=0;
  detail.ontoggle=async()=>{
    const request=++serial;
    if(!detail.open){body.replaceChildren();return;}
    body.replaceChildren(node("small","","Loading…"));
    try{
      const data=await load(item);
      if(!detail.isConnected||serial!==request||!detail.open)return;
      if(data.id!==item.id||data.revision!==item.revision||data.updated_at!==item.updated_at||data.lead_id!==item.lead_id||
         data.status!==item.status||data.title!==item.title)throw Error("This item changed. Refresh Work.");
      const parts=[];
      const section=(heading,content)=>{
        if(content)parts.push(node("small","",heading),node("p","",content));
      };
      if(item.category==="Project"){
        section("Brief",data.body);
        if(data.latest&&data.latest!==data.body&&data.latest!==data.blocker)
          section("Latest update"+(data.updated_by?" · "+memberName(data.updated_by):""),data.latest);
        section("Blocked by",data.blocker);
        if(data.work) section("Work #"+data.work.id+" · "+data.work.title,data.work.body);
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
      if(detail.isConnected&&serial===request)body.replaceChildren(node("p","",error.message||"Reopen Details to retry."));
    }
  };
  return detail;
}

export function initiative(item,{memberName,elapsed,review,ask,available,browser,details}){
  const card=node("article","initiative");
  card.dataset.key=item.category+"-"+item.id;
  card.append(node("small",item.review?"needed":"",item.review?"Ready for your review":
      (labels[item.status]||item.status.replaceAll("_"," "))),
    node("strong","",item.title),node("small","",memberName(item.lead_id)+" · "+elapsed(item.updated_at)));
  if(item.category==="Task")card.append(receipt(item));
  if(details&&["Project","Case"].includes(item.category))card.append(brief(item,details,memberName));
  const buttons=node("div","buttons");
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
    const btn=node("button","",actor==="coordinator"?"Ask Aster":"Ask lead");
    btn.onclick=()=>ask(actor,(item.case_id?"case #"+item.case_id:item.category.toLowerCase()+" #"+item.id),item.title);
    buttons.append(btn);
  }
  card.append(buttons);
  return card;
}

export function drawWork(items,actions){
  const previous=new Map(Array.from($("initiatives").querySelectorAll("details[open]"),
    detail=>[detail.closest("article").dataset.key,detail]));
  const cards=items.map(item=>{
    const card=initiative(item,actions),detail=card.querySelector("details"),old=previous.get(card.dataset.key);
    if(detail){
      const key=JSON.stringify([item.title,item.lead_id,item.status,item.updated_at,item.revision]);
      detail.dataset.version=key;
      if(old&&old.dataset.version===key&&item.category!=="Task")detail.replaceWith(old);
      else if(old)detail.open=true;
    }
    return card;
  });
  $("initiatives").replaceChildren(...(cards.length?cards:[node("p","empty","Team initiatives will appear here.")]));
}

const delivery={queued:"Queued",sending:"Sending",accepted:"Received by session",
  missed:"Finished before delivery",cancelled:"Cancelled",declined:"Update declined",
  unconfirmed:"Delivery unconfirmed"};

export function deliveryLabel(receipt) {
  return receipt?" · Task #"+receipt.task+" · "+(delivery[receipt.status]||"Checking delivery"):"";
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
