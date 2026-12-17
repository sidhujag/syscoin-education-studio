import { $, text } from "./ui.js";

const dollars = cents => (cents/100).toLocaleString("en-US",{style:"currency", currency:"USD"});

function usageReport(usage){
  if(!usage || (usage.inputs==null && !usage.unknown && usage.voice_seconds==null && !usage.voice_unreported))
    return "No usage recorded in the last 24 hours.";
  const parts = [];
  if(usage.inputs!=null) parts.push(usage.inputs.toLocaleString()+" input tokens");
  if(usage.outputs!=null) parts.push(usage.outputs.toLocaleString()+" output tokens");
  if(usage.measured>0 && usage.cached!=null)
    parts.push(usage.cached.toLocaleString()+" cached ("+Math.round(100*usage.cached/usage.measured)+"% of measured input)");
  if(usage.writes!=null) parts.push(usage.writes.toLocaleString()+" cache writes");
  if(usage.unknown) parts.push(usage.unknown+" awaiting usage");
  if(usage.voice_seconds!=null) parts.push(usage.voice_seconds.toLocaleString()+"s of reported voice");
  if(usage.voice_unreported) parts.push(usage.voice_unreported+" calls with unconfirmed duration");
  return parts.join(" · ");
}

// A refresh invalidates an old confirmation without erasing the owner's new amount.
export function managedAccess(save){
  let current, identity, blocked=true;
  const panel=$("managed"), amount=$("managed-budget"), agree=$("managed-agree");
  const enable=$("managed-enable"), disable=$("managed-disable");
  function cents(){
    if(!/^\d{1,6}([.]\d{1,2})?$/.test(amount.value))return 0;
    const n=Math.round(Number(amount.value)*100);
    return n<=10000000 ? n : 0;
  }
  function lock(){
    agree.checked=false;
    enable.disabled=disable.disabled=agree.disabled=true;
    blocked=true;
  }
  function refresh(){
    agree.disabled=blocked;
    enable.disabled=blocked||!agree.checked||!cents();
  }
  function draw(config, busy, fresh){
    const plan=config.sessions;
    panel.hidden=!plan;
    if(!plan){lock();return;}
    const tag=[plan.revision,config.key.revision,config.version,config.model].join("/");
    if(tag!==identity || !fresh)agree.checked=false;
    identity=tag;
    current={revision:plan.revision,model:config.model,key_revision:config.key.revision};
    blocked=busy||!config.worker_online||!config.key.configured||!fresh||plan.daily>0;
    amount.disabled=busy;
    $("managed-form").hidden=!!plan.daily;
    disable.hidden=!plan.daily;
    disable.disabled=busy||!plan.daily;
    text("managed-state",plan.daily ? dollars(plan.reserved)+" of "+dollars(plan.daily)+" reserved" : "Off");
    text("managed-status",plan.daily ? "Members can request sessions while work is running. Each session reserves its requested amount for 24 hours." :
      !config.key.configured ? "Save a default key to enable managed sessions." :
      !config.worker_online ? "Connect the worker to enable sessions." :
      "Members can choose research, reviews, sandboxes and browser tasks. Check Work for site approvals.");
    text("measured-usage",usageReport(config.usage));
    refresh();
  }
  amount.oninput=()=>{agree.checked=false;refresh();};
  agree.onchange=refresh;
  $("managed-form").onkeydown=e=>{if(e.key==="Enter"&&e.target.tagName==="INPUT")e.preventDefault();};
  $("managed-form").onsubmit=e=>{
    e.preventDefault();
    if(!current||enable.disabled||e.submitter!==enable||!agree.checked||!cents())return;
    lock();
    save({...current,daily:cents(),confirm_spend:true});
  };
  disable.onclick=()=>{
    if(!current||disable.disabled||disable.hidden)return;
    lock();
    save({revision:current.revision,daily:0});
  };
  function reset(){
    lock();current=identity=null;panel.hidden=true;panel.open=false;amount.value="";
    text("managed-status","");text("managed-state","");text("measured-usage","");
  }
  return {draw,lock,reset};
}
