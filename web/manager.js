"use strict";
(() => {
  const el = id => document.getElementById(id);
  const rows = x => Array.isArray(x) ? x : [];
  const make = (tag, value, cls) => {
    const node = document.createElement(tag);
    if (typeof value === "string") node.textContent = value;
    if (cls) node.className = cls;
    return node;
  };
  const when = value => {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleString(undefined, {month:"short", day:"numeric", hour:"numeric", minute:"2-digit"});
  };
  const capital = value => typeof value === "string" ? value.charAt(0).toUpperCase()+value.slice(1) : "";
  const requests = new Set();
  const actions = {
    message: {form:"chat-form", fields:["prompt"], submit:"send", cancel:"cancel-message", status:"chat-status", normal:"Send message", retry:"Retry message"},
    commission: {form:"commission-form", fields:["desk","topic","count"], submit:"submit-commission", cancel:"cancel-commission", status:"commission-status", normal:"Commission desk", retry:"Retry commission"},
  };
  const attempts = new Map();
  let token = "", epoch = 0, read = 0, timer = 0, state = null, lastThread = "", lastDesks = "", lastStandup = "", lastReceipts = "";

  function message(id,text="",error=false) {
    const host=el(id);host.textContent=text;host.classList.toggle("error",error);
  }
  function lock(reason="") {
    epoch++;read++;token="";state=null;attempts.clear();clearInterval(timer);
    for (const controller of requests) controller.abort();
    requests.clear();lastThread="";lastDesks="";lastStandup="";lastReceipts="";
    el("workspace").hidden=true;el("owner-nav").hidden=true;el("gate").hidden=false;
    for (const id of ["thread","standup-report","standup-window","receipts","desk","provider"]) el(id).replaceChildren();
    for (const id of ["chat-status","commission-status","standup-status"]) message(id);
    el("chat-form").reset();el("commission-form").reset();el("commission").open=false;el("standup-refresh").disabled=false;
    for(const action of Object.values(actions)) {
      for(const id of action.fields) el(id).disabled=false;
      el(action.submit).textContent=action.normal;el(action.submit).disabled=false;el(action.cancel).hidden=true;
    }
    message("gate-status",reason);
  }
  function openInbox() {
    if(token&&!el("workspace").hidden) location.assign("/attention/#"+encodeURIComponent(token));
  }
  async function api(suffix,body,owner) {
    const controller=new AbortController();requests.add(controller);
    try {
      const response=await fetch("/api/private/manager"+suffix,{
        method:body===undefined?"GET":"POST",
        cache:"no-store", credentials:"omit", redirect:"error", referrerPolicy:"no-referrer", signal:controller.signal,
        headers:{"Authorization":"Bearer "+token,...(body===undefined?{}:{"Content-Type":"application/json"})},
        ...(body===undefined?{}:{body:JSON.stringify(body)})
      });
      if(owner!==epoch) throw Error("Owner changed.");
      if(response.status===401||response.status===403) {
        lock("Owner access has ended. Open the manager again using the local launcher.");
        throw Error("Owner access has ended.");
      }
      const data=await response.json();
      if(owner!==epoch) throw Error("Owner changed.");
      if(!response.ok) {
        const error=Error(typeof data.error==="string"?data.error:"The manager could not confirm the request.");
        error.status=response.status;throw error;
      }
      return data;
    } finally {requests.delete(controller);}
  }
  function link(url,label) {
    const a=make("a",label);a.href=url;a.referrerPolicy="no-referrer";return a;
  }
  function deskLink(id,label,desks) {
    const desk=desks.find(d=>d.id===id);
    return desk?link("/personas/?desk="+encodeURIComponent(id),label||desk.name||id):null;
  }
  function runLink(id,label="Campaign receipt") {
    return typeof id==="string"&&/^[a-f0-9]{32}$/.test(id)?link("/?run="+id+"#runs",label):null;
  }
  function attachLinks(host,items) {
    const links=items.filter(Boolean);
    if(!links.length)return;
    const line=make("div",null,"links");line.append(...links);host.append(line);
  }
  function commissionRow(row,desks) {
    const host=make("article",null,"entry");
    if(row.status==="withheld") {
      host.append(make("strong","Commission withheld"));
      const inbox=make("button","Open owner inbox","text-button");inbox.type="button";inbox.onclick=openInbox;
      attachLinks(host,[inbox]);return host;
    }
    host.append(make("strong",row.topic||"Research commission"));
    const count=Number.isSafeInteger(row.count)?String(row.count)+" assignment"+(row.count===1?"":"s"):"";
    host.append(make("p",[capital(row.status),count,row.mode==="openai"?"Live":"Local demo",when(row.updated_at||row.created_at)].filter(Boolean).join(" · "),"small"));
    if(row.detail)host.append(make("p",row.detail,"body"));
    attachLinks(host,[deskLink(row.desk_id,row.desk_name,desks),runLink(row.run_id)]);
    return host;
  }
  function drawChat(data) {
    const conversation=rows(data.conversation), commissions=rows(data.commissions), desks=rows(data.desks);
    const key=JSON.stringify([conversation,commissions.map(c=>[c.id,c.status,c.run_id]),desks.map(d=>[d.id,d.name])]);
    if(key===lastThread)return;lastThread=key;
    const host=el("thread"), atEnd=host.scrollHeight-host.scrollTop-host.clientHeight < 48;
    host.replaceChildren();
    if(!conversation.length)host.append(make("p","Your first message will appear here.","empty"));
    for(const entry of conversation){
      const item=make("article",null,entry.role==="owner"?"entry owner":"entry");
      const header=make("div",null,"byline");
      const source={local:"Studio records",api:"OpenAI API",codex:"Codex plan"}[entry.source]||"";
      header.append(make("strong",entry.role==="owner"?"Jag":"Manager"),make("span",source));
      const stamp=make("time",when(entry.created_at),"when");header.append(stamp);item.append(header);
      item.append(make("p",entry.text || (entry.status==="responding"?"Reply in progress…":""),"body"));
      const references=rows(entry.links).map(ref=>ref?.kind==="desk"?deskLink(ref.id,ref.label,desks):
        ref?.kind==="run"?runLink(ref.id,ref.label||"Campaign receipt"):null).filter(Boolean);
      const receiptIds=new Set([entry.commission_id,...rows(entry.commission_ids)].filter(Boolean));
      for(const receipt of commissions.filter(c=>receiptIds.has(c.id)&&c.status!=="withheld")){
        const campaignLabel=receiptIds.size>1&&receipt.desk_name?receipt.desk_name+" campaign":"Campaign receipt";
        references.push(deskLink(receipt.desk_id,receipt.desk_name,desks),runLink(receipt.run_id,campaignLabel));
      }
      const distinct=new Map(references.filter(Boolean).map(a=>[a.href,a]));
      attachLinks(item,[...distinct.values()]);
      host.append(item);
    }
    if(atEnd)host.scrollTop=host.scrollHeight;
  }
  function drawDesks(data) {
    const desks=rows(data.desks), enabled=desks.filter(d=>d.enabled&&d.mode==="openai");
    const key=JSON.stringify([enabled,data.max_assignments]);
    if(key===lastDesks)return;lastDesks=key;
    const select=el("desk"),chosen=select.value;select.replaceChildren();
    for(const desk of enabled){const opt=make("option",desk.name||desk.id);opt.value=desk.id;select.append(opt);}
    if(enabled.some(d=>d.id===chosen))select.value=chosen;
    else if(!enabled.length){const opt=make("option","No enabled live desk");opt.value="";select.append(opt);}
    if(Number.isSafeInteger(data.max_assignments)&&data.max_assignments>0)el("count").max=String(data.max_assignments);
    actionControls("commission");
  }
  function drawReceipts(data) {
    const commissions=rows(data.commissions);
    const key=JSON.stringify(commissions);if(key===lastReceipts)return;lastReceipts=key;
    const box=el("receipts");box.replaceChildren();
    if(commissions.length)box.append(make("h3","Recent commissions"));
    for(const c of [...commissions].sort((a,b)=>new Date(b.created_at)-new Date(a.created_at)).slice(0,12)) {
      box.append(commissionRow(c,rows(data.desks)));
    }
  }
  function group(host,title,items,empty,render) {
    const part=make("section",null,"report-group");part.append(make("h3",title));
    if(items.length){
      const ul=make("ul",null,"report-list");
      for(const row of items){const item=make("li",null,"report-item");render(item,row);ul.append(item);}
      part.append(ul);
    }else part.append(make("p",empty,"empty"));
    host.append(part);
  }
  function drawStandup(data) {
    const report=data.standup, desks=rows(data.desks);
    if(!report || typeof report!=="object")return;
    const key=JSON.stringify([report,desks.map(d=>[d.id,d.name])]);if(key===lastStandup)return;lastStandup=key;
    el("standup-window").textContent=[when(report.since),when(report.until)].filter(Boolean).join(" – ");
    const box=el("standup-report");box.replaceChildren();
    if(report.text)box.append(make("p",report.text,"body"));
    const campaigns=rows(report.campaigns), active=rows(report.active), checks=rows(report.check_ins), formations=rows(report.formations), editorial=rows(report.editorial), media=rows(report.media);
    const campaignById=new Map([...campaigns,...active].map(r=>[r.id,r]));
    const tally=report.counts||{};
    group(box,"Decisions and new desks",[...checks.map(value=>({check:value})),...formations.map(value=>({formation:value}))],
      "No desk decisions or formations were recorded in this window.",(li,row)=>{
        const item=row.check||row.formation;
        const label=row.check?({idle:"Stayed idle",research:"Commissioned research",field_note:"Filed a note",consult:"Consulted another desk",error:"Check interrupted",form_desk:"Commissioned a specialist"}[item.action]||"Desk check"):"Joined the roster";
        li.append(make("strong",label),make("p",[row.check?item.name:item.name+(item.parent_name?" · Commissioned by "+item.parent_name:""),when(item.at)].filter(Boolean).join(" · "),"small"));
        attachLinks(li,[deskLink(item.desk_id,item.name,desks),runLink(item.run_id)]);
      });
    const released=editorial.filter(r=>r.decision==="release"), rendered=media.filter(r=>r.status==="ready");
    const releaseIds=[...new Set([...released,...rendered].map(r=>r.run_id).filter(Boolean))];
    group(box,"Releases and videos",releaseIds,"No editorial releases or newly rendered videos were recorded.",(li,id)=>{
      const completed=rendered.some(r=>r.run_id===id);
      li.append(make("strong",campaignById.get(id)?.topic || (completed?"Rendered episode":"Editorial release")));
      const links=[runLink(id)];
      if(/^[a-f0-9]{32}$/.test(id)){
        links.push(link("/runs/"+id+"/episode/","Read episode"));
        if(completed)links.push(link("/runs/"+id+"/video.mp4","Watch video"));
      }
      attachLinks(li,links);
    });
    const blockedByRun=new Map(campaigns.filter(r=>["failed","paused","blocked","withheld"].includes(r.status))
      .map(r=>[r.id,{id:r.id,topic:r.topic,status:r.status}]));
    for(const r of editorial.filter(r=>["revise","salvage","discard","withhold","withheld"].includes(r.decision)||r.status==="withheld")){
      blockedByRun.set(r.run_id,{id:r.run_id,topic:campaignById.get(r.run_id)?.topic,status:r.decision||r.status,reason:r.reason});
    }
    for(const r of media.filter(r=>["failed","waiting"].includes(r.status)))if(!blockedByRun.has(r.run_id)){
      blockedByRun.set(r.run_id,{id:r.run_id,topic:campaignById.get(r.run_id)?.topic,status:"Media "+r.status});
    }
    const blockers=[...blockedByRun.values()];
    const failedTasks=Number.isSafeInteger(tally.tasks_failed)?tally.tasks_failed:0;
    if(failedTasks)blockers.push({status:failedTasks+" task"+(failedTasks===1?"":"s")+" failed in this window."});
    group(box,"Blockers and revisions",blockers,"No campaign blockers or requested revisions were recorded.",(li,r)=>{
      li.append(make("strong",r.topic||capital(r.status)));
      if(r.topic)li.append(make("p",capital(r.status),"small"));
      if(r.reason)li.append(make("p",r.reason,"body"));
      attachLinks(li,[runLink(r.id)]);
    });
    group(box,"Needs Jag",tally.open_attention>0?[tally.open_attention]:[],"No open items for the owner.",(li,count)=>{
      li.append(make("p",count+" open owner item"+(count===1?"":"s")+" awaiting judgment.","body"));
      const button=make("button","Read owner inbox","text-button");button.type="button";button.onclick=openInbox;attachLinks(li,[button]);
    });
    function campaignItem(li,r){
      li.append(make("strong",r.topic||"Campaign"),make("p",capital(r.status),"small"));
      attachLinks(li,[deskLink(r.desk_id,r.desk_name,desks),runLink(r.id)]);
    }
    group(box,"Active now",active,"No live campaign is currently active.",campaignItem);
    const activeIds=new Set(active.map(r=>r.id));
    group(box,"Recent campaigns",campaigns.filter(r=>!activeIds.has(r.id)),
      "No other live campaign activity was recorded.",campaignItem);
  }
  function render(data) {
    state=data;el("gate").hidden=true;el("workspace").hidden=false;el("owner-nav").hidden=false;
    const provider=data.provider||{};
    el("provider").textContent=provider.configured?(provider.provider==="codex"?"Codex plan":"OpenAI API"):"Studio records";
    for(const [kind,attempt] of attempts) {
      if(attempt.busy)continue;
      const confirmed=kind==="message"?rows(data.conversation).some(r=>r.request_id===attempt.payload.request_id&&r.role==="manager"&&r.status==="done"):
        rows(data.commissions).some(r=>r.request_id===attempt.payload.request_id);
      if(confirmed) {
        attempts.delete(kind);actionControls(kind);el(kind==="message"?"prompt":"topic").value="";
        message(actions[kind].status,kind==="message"?"Saved reply loaded.":"Saved commission loaded.");
      }
    }
    drawDesks(data);drawChat(data);drawStandup(data);drawReceipts(data);
  }
  async function refresh(focus=false) {
    if(!token)return;const owner=epoch, version=++read;
    try {
      const data=await api("",undefined,owner);
      if(owner!==epoch||version!==read)return;
      render(data);message("gate-status");
      if(focus){
        message("standup-status","Standup refreshed from studio records.");
        el("standup-title").focus();
      }
    } catch(error) {
      if(owner!==epoch||version!==read)return;
      message(state?"standup-status":"gate-status","Could not read the manager records. Try refreshing the manager.",true);
    }
  }
  function actionControls(kind) {
    const action=actions[kind], attempt=attempts.get(kind);
    for(const id of action.fields)el(id).disabled=Boolean(attempt);
    el(action.submit).disabled=Boolean(attempt?.busy)||(kind==="commission"&&!el("desk").value);
    el(action.submit).textContent=attempt&&!attempt.busy?action.retry:action.normal;
    el(action.cancel).hidden=!attempt||attempt.busy;
  }
  async function submit(kind) {
    const action=actions[kind],owner=epoch;if(!token||!state)return;
    let attempt=attempts.get(kind);
    if(attempt?.busy)return;
    if(!attempt){
      const payload=kind==="message"?{text:el("prompt").value.trim()}:
        {desk_id:el("desk").value,topic:el("topic").value.trim(),count:Number(el("count").value),mode:"openai"};
      if(!(payload.text||payload.topic)){message(action.status,"Enter a question first.",true);return;}
      attempt={payload:{...payload,request_id:crypto.randomUUID()},busy:false};attempts.set(kind,attempt);
    }
    attempt.busy=true;actionControls(kind);
    message(action.status,kind==="message"?"Waiting for the manager…":"Recording your commission…");
    try {
      const result=await api("/"+kind,attempt.payload,owner);
      if(owner!==epoch)return;
      if(kind==="message" && result?.reply?.status==="responding"){
        attempt.busy=false;actionControls(kind);
        message(action.status,"The manager is preparing the recorded reply.");
        await refresh();return;
      }
      attempts.delete(kind);actionControls(kind);
      el(kind==="message"?"prompt":"topic").value="";
      const commissioned=rows(result.commissions).length || (result.commission?1:0);
      if(kind==="message"&&commissioned)el("commission").open=true;
      message(action.status,kind==="message"?(commissioned?"Message saved. "+commissioned+" research commission"+(commissioned===1?"":"s")+" recorded.":"Message and reply saved."):
        "Commission recorded"+(result.desk_name?" for "+result.desk_name:"")+".");
      await refresh();
    } catch(error){
      if(owner!==epoch)return;
      attempt.busy=false;
      if(error.status>=400&&error.status<500){attempts.delete(kind);message(action.status,error.message,true);}
      else message(action.status,"The receipt could not be confirmed. Retry with the same request.",true);
      actionControls(kind);
    }
  }
  function activate(){
    const fragment=location.hash.slice(1);
    if(!fragment)return;
    history.replaceState(null,"","/manager/");
    lock();
    try{token=decodeURIComponent(fragment);}catch{message("gate-status","Invalid owner link.");return;}
    if(!token||token.length>256){lock("Invalid owner link.");return;}
    refresh();timer=setInterval(()=>{if(!document.hidden&&token)refresh();},15000);
  }
  for(const [kind,action] of Object.entries(actions)){
    el(action.form).addEventListener("submit",event=>{event.preventDefault();submit(kind);});
    el(action.cancel).addEventListener("click",()=>{attempts.delete(kind);actionControls(kind);message(action.status);});
  }
  el("standup-refresh").onclick=()=>refresh(true);el("standup-shortcut").onclick=()=>refresh(true);
  el("open-inbox").onclick=openInbox;el("lock").onclick=()=>lock("The manager workspace is locked.");
  window.addEventListener("hashchange",()=>{if(location.hash)activate();else lock();});
  window.addEventListener("pagehide",()=>lock());
  document.addEventListener("visibilitychange",()=>{if(!document.hidden&&token)refresh();});
  activate();
})();
