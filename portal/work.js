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

export function initiative(item,{memberName,elapsed,review,ask,available}){
  const card=node("article","initiative");
  card.dataset.key=item.category+"-"+item.id;
  card.append(node("small",item.review?"needed":"",item.review?"Ready for your review":
      (labels[item.status]||item.status.replaceAll("_"," "))),
    node("strong","",item.title),node("small","",memberName(item.lead_id)+" · "+elapsed(item.updated_at)));
  if(item.category==="Task")card.append(receipt(item));
  const buttons=node("div","buttons");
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
  const keep=new Set(Array.from($("initiatives").querySelectorAll("details[open]"),
    detail=>detail.closest("article").dataset.key));
  const cards=items.map(item=>initiative(item,actions));
  for(const card of cards){
    const detail=card.querySelector("details");
    if(detail&&keep.has(card.dataset.key))detail.open=true;
  }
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
