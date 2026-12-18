import { $, node, text } from "./ui.js";

// Proposed targets are selectable only before Start. Running work shows receipts only.
export function modelOptions(config){
  const plan=config.inference_routes;
  if(!plan?.revision||!plan.choices?.length)return [];
  if(!config.enabled)return plan.choices;
  return config.authorized?plan.choices.filter(choice=>plan.active?.includes(choice.id)):[];
}

export function modelAccess(name,teams){
  const panel=$("model-options"), list=$("model-choices");
  let identity,revision;
  const selected=()=>Array.from(list.querySelectorAll("input:checked"),item=>item.value);
  function count(){
    const n=selected().length;
    text("model-state",n?n+" selected":"Optional");
  }
  list.oninput=()=>{$("confirm").checked=false;count();};
  function reset(){
    if(!identity)return;
    identity=revision=null;
    panel.hidden=true;panel.open=false;
    list.replaceChildren();
    $("confirm").checked=false;
  }
  function draw(config,busy,fresh){
    const options=modelOptions(config);
    if(!options.length){reset();return;}
    const run=config.enabled, plan=config.inference_routes;
    const tag=JSON.stringify([config.version,config.key.revision,config.model,plan.revision,run,options]);
    if(identity!==tag){
      identity=tag;
      revision=run?null:plan.revision;
      $("confirm").checked=false;
      panel.hidden=false;
      list.replaceChildren(...options.map(choice=>{
        const row=node(run?"div":"label","consent"), description=node("span");
        if(!run){
          const input=node("input");
          input.type="checkbox";input.value=choice.id;input.autocomplete="off";
          row.append(input);
        }
        const provider={openai:"OpenAI",anthropic:"Anthropic",llama:"Local llama.cpp"}[choice.provider]||choice.provider;
        const audience=choice.actors.length?choice.actors.map(name):choice.sectors.map(team=>teams[team]||team);
        const scope=choice.primary?(choice.initial?"Primary from first turn":"Optional primary")
          :choice.member?"Private checks and reviewed upgrades":"Private checks only";
        description.append(node("strong","",provider+" · "+choice.model),
          node("small","",audience.join(", ")+" · "+scope+" · "+choice.efforts.join(", ")));
        if(choice.primary)description.append(node("small","",
          "This provider can receive private messages and context for full work turns. Members can switch within approved limits."));
        row.append(description);
        return row;
      }));
      if(run)text("model-state",options.length+" active");
    }
    if(run)return;
    const locked=!fresh||!config.key.configured||config.worker_online===false;
    for(const input of list.querySelectorAll("input")){
      if(locked)input.checked=false;
      input.disabled=busy||locked;
    }
    count();
  }
  function grant(){
    const routes=selected();
    return revision&&routes.length?{revision,routes}:null;
  }
  return {draw,reset,grant};
}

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

// Confirm one standing allowance. Stop remains available without fresh approval.
export function managedAccess(save){
  let current, identity, blocked=true, configured=false;
  const panel=$("managed-card"), amount=$("managed-budget");
  const enable=$("managed-enable"), disable=$("managed-disable");
  const names={studio:"Studio",engineering:"Engineering",developers:"Developers",marketing:"Marketing",community:"Community"};
  const fields=new Map();
  for(const [key,name] of Object.entries(names)){
    const label=node("label","",name),field=node("input");
    field.id="managed-cap-"+key;field.inputMode="decimal";field.placeholder="Shared";
    label.append(field);$("managed-fields").append(label);fields.set(key,field);
  }
  function cents(input){
    if(!/^\d{1,6}([.]\d{1,2})?$/.test(input.value))return null;
    const n=Math.round(Number(input.value)*100);
    return n<=10000000 ? n : null;
  }
  function limits(){
    const daily=cents(amount),team_caps={};
    let invalidTeam=false;
    for(const [key,input] of fields){
      const n=cents(input);
      const invalid=input.value!==""&&(n===null||(daily>0&&n>daily));
      input.setCustomValidity(invalid?"Enter USD from zero to the shared allowance or leave blank.":"");
      if(invalid)invalidTeam=true;
      if(input.value!=="")team_caps[key]=n;
    }
    const count=Object.keys(team_caps).length;
    text("managed-cap-summary",count?"Team limits ("+count+")":"Optional team limits");
    $("managed-cap-error").hidden=!invalidTeam;
    return daily&&!invalidTeam ? (count?{daily,team_caps}:{daily}) : null;
  }
  function breakdown(plan){
    const totals=$("managed-totals");
    totals.replaceChildren();
    let unknown=0;
    for(const [key,name] of Object.entries(names)){
      const row=plan.teams?.[key], cap=plan.team_caps?.[key];
      if(!row)continue;
      const pending=row.unknown??Object.values(row.models||{}).reduce((n,m)=>n+(m.unknown||0),0);
      unknown+=pending;
      if(!plan.daily&&!row.reserved&&!pending)continue;
      const parts=[name,!plan.daily?"Off":cap==null?"Shared":dollars(cap)+" limit",dollars(row.reserved)+" reserved"];
      if(plan.daily)parts.push(dollars(row.remaining)+" available");
      totals.append(node("p","",parts.join(" · ")));
      for(const [model,m] of Object.entries(row.models||{})){
        const usage=[model];
        if(m.reported!=null)usage.push(dollars(m.reported)+" reported");
        if(m.unknown)usage.push(m.unknown+" unconfirmed");
        if(m.inputs!=null)usage.push(m.inputs.toLocaleString()+" input tokens");
        if(m.outputs!=null)usage.push(m.outputs.toLocaleString()+" output tokens");
        if(m.usage_unknown)usage.push(m.usage_unknown+" awaiting usage");
        totals.append(node("p","",usage.join(" · ")));
      }
    }
    $("managed-breakdown").hidden=!totals.childElementCount;
    const summary=[];
    if(plan.reserved)summary.push(dollars(plan.reserved)+" reserved");
    if(unknown)summary.push(unknown+" unconfirmed "+(unknown===1?"cost":"costs"));
    if(plan.daily&&plan.reserved>plan.daily)summary.push("Above allowance");
    if(!plan.daily&&plan.active)summary.push("Charges may still arrive");
    text("managed-reserve",summary.join(" · "));
    $("managed-reserve").hidden=!summary.length;
  }
  function lock(){
    enable.disabled=disable.disabled=true;
    blocked=true;
  }
  function refresh(){
    const valid=limits();
    enable.disabled=blocked||!valid;
    text("managed-enable",valid?"Review "+dollars(valid.daily)+" allowance":"Set allowance");
    text("managed-hint",amount.value&&cents(amount)===null?
      "Enter up to $100,000 with at most two decimal places.":"Zero keeps sessions off.");
  }
  function status(config,plan,fresh){
    if(!plan.daily){
      const reason=!config.key.configured?" Save a default key to enable sessions.":
        !config.worker_online?" Connect the worker to enable sessions.":
        !fresh?" Confirm with Google to set an allowance.":"";
      return "Let members choose longer tasks and helpers. Chat and voice memory work without managed sessions."+reason;
    }
    const limit=dollars(plan.daily)+" per rolling 24 hours. ";
    return limit+(plan.model&&plan.model!==config.model?"Model changed. Stop managed sessions and approve an allowance for the new model.":
      !config.enabled?"Host stopped. Applies on the next start.":
      !config.authorized?"Host authorization changed. Review hosted work.":
      !config.worker_online?"The worker is offline.":!config.key.configured?"Check the default key.":
      plan.reserved>=plan.daily?"The allowance is fully reserved.":
      [...fields.keys()].every(key=>plan.teams?.[key]?.remaining===0)?"No team has spending room left.":
      "Members decide when to request longer tasks and helpers.");
  }
  function draw(config, busy, fresh){
    const plan=config.sessions;
    panel.hidden=!plan;
    if(!plan){lock();return;}
    const tag=[plan.revision,config.key.revision,config.version,config.model].join("/");
    if(!plan.daily&&configured)amount.value="";
    configured=!!plan.daily;
    if(plan.daily&&tag!==identity){
      amount.value=(plan.daily/100).toFixed(2);
      for(const [key,input] of fields){
        const cap=plan.team_caps?.[key];
        input.value=cap==null?"":(cap/100).toFixed(2);
      }
    }
    identity=tag;
    current={revision:plan.revision,model:config.model,key_revision:config.key.revision};
    blocked=busy||!config.worker_online||!config.key.configured||!fresh||plan.daily>0;
    amount.disabled=busy;
    for(const input of fields.values())input.disabled=busy;
    breakdown(plan);
    $("managed-form").hidden=!!plan.daily;
    disable.hidden=!plan.daily;
    disable.disabled=busy||!plan.daily;
    text("managed-state",plan.daily?"Allowance saved":"Off");
    text("managed-status",status(config,plan,fresh));
    text("managed-details",plan.daily?"Usage and limits":"Set allowance");
    text("measured-usage",usageReport(config.usage));
    refresh();
  }
  for(const input of [amount,...fields.values()])input.oninput=refresh;
  $("managed-form").onkeydown=e=>{if(e.key==="Enter"&&e.target.tagName==="INPUT")e.preventDefault();};
  $("managed-form").onsubmit=e=>{
    e.preventDefault();
    const values=limits();
    if(!current||enable.disabled||e.submitter!==enable||!values)return;
    const caps=Object.entries(values.team_caps||{}).map(([team,limit])=>names[team]+" · "+dollars(limit));
    if(!confirm(["Allow members to spend "+dollars(values.daily)+" per rolling 24 hours on OpenAI sessions, tools and helpers?",
      ...caps,"This stays enabled until you stop managed sessions or change a key. Charges in progress may exceed the allowance."].join("\n")))return;
    lock();
    save({...current,...values,confirm_spend:true});
  };
  disable.onclick=()=>{
    if(!current||disable.disabled||disable.hidden)return;
    lock();
    save({revision:current.revision,daily:0});
  };
  function reset(){
    lock();current=identity=null;configured=false;panel.hidden=true;$("managed").open=false;amount.value="";
    for(const input of fields.values())input.value="";
    $("managed-caps").open=$("managed-breakdown").open=false;
    $("managed-totals").replaceChildren();
    text("managed-status","");text("managed-state","");text("managed-reserve","");text("measured-usage","");
  }
  return {draw,lock,reset};
}
