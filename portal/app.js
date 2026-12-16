"use strict";
const $ = id => document.getElementById(id);
const text = (id,value) => { $(id).textContent=value; };
function node(tag, cls, value) {
  const item=document.createElement(tag);
  if(cls) item.className=cls;
  if(value != null) item.textContent=value;
  return item;
}
const teamNames={studio:"Coordination",engineering:"Engineering",marketing:"Marketing",community:"Community",developers:"Developers"};
const labels={progress:"Reported progress",blocked:"Needs help",waiting:"Waiting for input",work:"Added work",interruption:"Turn interrupted"};
let session, state, config, view="team", filter="", selected=null, currentUser, busy=false, retired=false;
let tick, version=0, refreshNumber=0, revealNumber=0, hideTimer, pendingPost=null, pendingControl=null;
let roster=new Map();
let messageCursor=null;
const owner=()=>session?.role==="owner";
function notice(value=""){text("alert",value); $("alert").hidden=!value;}
function hideKey(){
  revealNumber++;
  clearTimeout(hideTimer);
  $("secret").hidden=true;
  text("secret",""); text("show","Reveal for 15s");
}
function clean(){
  retired=true; version++; hideKey(); clearTimeout(tick);
  $("newkey").value=$("draft").value=$("goal").value="";
  $("workspace").hidden=$("profile").hidden=$("nav").hidden=true;
  $("detail").close(); $("messages").replaceChildren(); $("recent").replaceChildren();
  pendingPost=pendingControl=state=config=session=null;
}
function signedOut(){
  clean(); location.replace("/signin.html");
}
async function api(op, body, query=""){
  const res=await fetch("/api/studio?op="+op+query, {method:body?"POST":"GET",
    headers:{"X-Studio-Request":"1",...(body?{"Content-Type":"application/json"}:{})},
    body:body?JSON.stringify(body):undefined,cache:"no-store",redirect:"error",signal:AbortSignal.timeout(18000)});
  if(res.status===401){signedOut();throw Error("Session expired.");}
  if(res.status===428){
    hideKey();$("reauth").hidden=false;
    notice("Confirm your Google account to reveal or change the key or start paid work.");
  }
  const item=await res.json();
  if(!res.ok) throw Object.assign(Error(item.error||"Request failed."),{status:res.status});
  return item;
}
function elapsed(t){
  if(!t) return "No shared updates";
  const s=Math.max(0,state.now-t);
  return s<60?"Just now":s<3600?Math.floor(s/60)+"m ago":s<86400?Math.floor(s/3600)+"h ago":Math.floor(s/86400)+"d ago";
}
function avatar(p){
  return node("span","avatar",p.name.split(/\s+/u).slice(0,2).map(s=>s[0]).join(""));
}
function personCard(p,cls=""){
  const b=node("button","person "+cls);
  b.dataset.member=p.id; b.dataset.sector=p.sector;
  const body=node("span","copy");
  body.append(node("strong","",p.name),node("small","",p.role));
  const reports=cls?state.members.filter(m=>m.manager_id===p.id).length:0;
  const detail=p.working?"Working now":(reports?reports+" direct reports":elapsed(p.last_at));
  body.append(node("span","time"+(p.working?" active":""),detail));
  b.append(avatar(p),body);
  b.onclick=()=>inspect(p.id);
  return b;
}
function directory(){
  const term=$("find").value.trim().toLowerCase();
  const people=state.members.filter(p=>(!filter||p.sector===filter) && (p.name+" "+p.role).toLowerCase().includes(term));
  $("people").replaceChildren(...people.map(p=>personCard(p)));
  if(!people.length) $("people").append(node("p","","No matching members."));
}
function listRow(p,title,when){
  const row=node(p?"button":"div","lineitem");
  if(p) {row.onclick=()=>inspect(p.id); row.dataset.sector=p.sector; row.append(avatar(p));}
  const copy=node("span","copy");
  copy.append(node("strong","",title),node("small","",p?.name||"Unassigned"));
  row.append(copy,node("small","",elapsed(when)));
  return row;
}
function render(){
  const active=document.activeElement?.dataset?.member;
  text("running",state.enabled?"Enabled":"Stopped");
  $("running").classList.toggle("on",state.enabled);
  text("sync","Updated "+new Date().toLocaleTimeString([], {hour:"2-digit",minute:"2-digit",second:"2-digit"}));
  text("members",roster.size);
  text("working",state.members.filter(p=>p.working).length);
  text("budget",state.usage.calls+" / "+(state.usage.budget||"—"));
  if(view==="team"){
    const first=roster.get("coordinator");
    $("root").replaceChildren(...(first?[personCard(first,"leader")]:[]));
    $("branches").replaceChildren(...state.members.filter(p=>p.manager_id==="coordinator").map(p=>personCard(p,"lead")));
    const groups=[...new Set(["",...state.members.map(p=>p.sector)])];
    $("filters").replaceChildren(...groups.map(group=>{
      const b=node("button","",teamNames[group]||group||"Everyone");
      b.setAttribute("aria-pressed",String(group===filter));b.dataset.group=group;
      b.onclick=()=>{filter=group;for(const s of $("filters").children)s.setAttribute("aria-pressed",String(s===b)); directory();};
      return b;
    }));
    directory();
  }
  if(view==="activity"){
    $("timeline").replaceChildren(...state.activity.map(e=>listRow(roster.get(e.member_id),labels[e.kind]||"Activity",e.at)));
    if(!state.activity.length) $("timeline").append(node("p","empty","Shared updates will appear here as the team works."));
    const work=[...state.projects,...state.cases].sort((a,b)=>b.updated_at-a.updated_at);
    $("jobs").replaceChildren(...work.map(j=>listRow(roster.get(j.lead_id),j.title+" · "+j.status.replaceAll("_"," "),j.updated_at)));
    if(!work.length) $("jobs").append(node("p","empty","No shared projects or cases yet."));
  }
  if(active && !$("detail").open) [...document.querySelectorAll("[data-member]")].find(b=>b.dataset.member===active)?.focus({preventScroll:true});
}
function waitForSettings(){
  $("go").disabled=$("confirm").disabled=true;
  $("confirm").checked=false;
  $("heartbeat").hidden=$("worker-warning").hidden=true;
}
function drawWorker(next){
  const offline=next.worker_online===false;
  $("heartbeat").hidden=typeof next.worker_online!=="boolean";
  text("heartbeat",(offline?"Worker offline":"Worker online")+" · "+
    (next.last_seen?"Last heartbeat "+elapsed(next.last_seen).toLowerCase():"No heartbeat yet"));
  $("worker-warning").hidden=!offline;
  if(offline){
    text("worker-warning","In Vercel, open Daemons → studio-worker → Scale. Set iad1 to 1 when ready to run. Check the Vercel daemon and its connection to Neon. "+
      (next.enabled?"Select Stop work to prevent new calls when the worker reconnects.":"Start is unavailable until the worker reconnects."));
    $("confirm").checked=false;
  }
  $("confirm").disabled=offline;
  let status="Stopped.";
  if(next.enabled){
    status=next.authorized?"Work enabled. "+next.active+(next.active===1?" call":" calls")+" in flight.":
      "Start authorization changed. Stop and confirm the new settings.";
    if(next.budget>0&&state.usage.calls>=next.budget)status+=" Rolling limit reached. New calls wait until earlier calls leave the 24-hour window.";
  }else if(next.active)status+=" Waiting for outstanding calls.";
  else if(next.failures>=3)status="Stopped after repeated failures. Check Activity and provider settings.";
  else if(!next.key.configured)status+=" Save an OpenAI key to start.";
  text("status",status+(next.provider_issue?" "+next.provider_issue:""));
}
function drawSettings(next,reset=false){
  const changed=config && (config.key.revision!==next.key.revision||config.version!==next.version||config.model!==next.model);
  if(changed) {
    hideKey(); $("confirm").checked=false;
    if($("newkey").value) {
      $("newkey").value="";
      notice("Settings changed in another tab. Review the updated settings before entering a key.");
    }
  }
  if(!config||changed||reset){
    $("goal").value=next.goal; $("limit").value=next.budget||""; $("confirm").checked=false;
  }
  config=next;
  const active=next.enabled||next.active>0;
  text("model",next.model+" · "+next.workers+(next.workers===1?" worker":" workers"));
  text("keyhint",next.key.configured?"Saved "+next.key.hint+" · "+new Date(next.key.updated_at*1000).toLocaleString():"No key saved.");
  $("show").hidden=$("remove").hidden=!next.key.configured;
  $("save").disabled=$("remove").disabled=$("newkey").disabled=active||busy;
  text("save",next.key.configured?"Replace key":"Save key");
  $("start").hidden=next.enabled; $("stop").hidden=!next.enabled;
  $("stop").disabled=busy;
  $("reauth").hidden=session.fresh_until*1000>Date.now();
  $("go").disabled=!next.key.configured||busy||active||next.worker_online===false||!$("reauth").hidden;
  $("show").disabled=!$("reauth").hidden||busy;
  drawWorker(next);
}
function inspect(id){
  const p=roster.get(id);if(!p)return;
  selected=id; version++;pendingPost=null;messageCursor=null;$("pages").hidden=true;
  text("person",p.name);text("sector",teamNames[p.sector]||p.sector);
  const manager=roster.get(p.manager_id);
  text("description",p.role+(manager?" · Reports to "+manager.name:"")+" · "+(p.working?"Working now":elapsed(p.last_at)));
  const reports=state.members.filter(m=>m.manager_id===id);
  $("reports").replaceChildren();
  if(reports.length){
    $("reports").append(node("h3","","Direct reports"));
    for(const m of reports) {
      const b=node("button","sub",m.name);
      b.onclick=()=>{if(!$("draft").value||confirm("Discard the unsent draft?"))inspect(m.id);};
      $("reports").append(b);
    }
  }
  $("draft").value="";$("chat").hidden=!owner();
  $("messages").replaceChildren(); $("recent").replaceChildren(); text("receipt","");
  if(!$("detail").open)$("detail").showModal();
  if(owner()) refresh();
}
$("close").onclick=()=>{if(!$("draft").value||confirm("Discard the unsent draft?"))$("detail").close();};
$("detail").oncancel=e=>{if($("draft").value&&!confirm("Discard the unsent draft?"))e.preventDefault();};
$("detail").onclose=()=>{selected=null; version++;pendingPost=null;$("draft").value="";$("messages").replaceChildren();$("recent").replaceChildren();};
function openPage(cursor){
  messageCursor=cursor;version++;$("pages").hidden=true;
  $("messages").replaceChildren(node("p","empty","Loading messages…"));
  refresh();
}
function drawMessages(list){
  if(list.member!==selected)return;
  $("pages").hidden=!list.before&&!messageCursor;
  $("older").hidden=!list.before;
  $("latest").hidden=!messageCursor;
  $("older").onclick=()=>openPage(list.before);
  $("latest").onclick=()=>openPage(null);
  const last=list.reports?.[0];
  $("recent").replaceChildren();
  if(last)$("recent").append(node("h3","","Latest report · "+elapsed(last.created_at)),node("p","",last.title));
  const box=$("messages");
  const atEnd=box.scrollHeight-box.scrollTop-box.clientHeight<35;
  const entries=list.items.map(item=>{
    const article=node("article",item.member_id==="owner"?"mine":"");
    article.append(node("small","",(item.member_id==="owner"?"You":roster.get(selected)?.name)+" · "+elapsed(item.created_at)),node("p","",item.body));
    return article;
  });
  box.replaceChildren(...entries);
  if(!entries.length)box.append(node("p","empty","Your private conversation will appear here."));
  if(atEnd)box.scrollTop=box.scrollHeight;
}
async function refresh(){
  if(retired||document.hidden)return;
  const seq=++refreshNumber, v=version, member=selected;
  clearTimeout(tick);
  try{
    const [user,next,prefs,chat]=await Promise.all([api("session"),api("snapshot"),
      owner()&&view==="settings"?api("settings"):null,
      owner()&&member?api("messages",null,"&member="+encodeURIComponent(member)+(messageCursor?"&before="+messageCursor:"")):null]);
    if(retired||v!==version||seq!==refreshNumber)return;
    if(currentUser && (currentUser!==user.email||session.role!==user.role)){clean();location.reload();return;}
    session=user;currentUser=user.email;state=next;
    roster=new Map(next.members.map(p=>[p.id,p]));
    text("account",user.email+" · "+user.role);
    $("prefs").hidden=!owner();$("profile").hidden=$("workspace").hidden=$("nav").hidden=false;
    if($("alert").dataset.offline){notice();delete $("alert").dataset.offline;}
    render();
    if(prefs)drawSettings(prefs);
    if(chat)drawMessages(chat);
  }catch(e){
    if(seq!==refreshNumber||v!==version||retired)return;
    if(e.status===403&&currentUser){clean();location.reload();return;}
    if(view==="settings")waitForSettings();
    $("alert").dataset.offline="true";notice("Connection interrupted. The last update may be stale. Reconnecting…");
  }finally{
    if(seq===refreshNumber&&!retired)tick=setTimeout(refresh,member?3500:5000);
  }
}
function navigate(){
  let target=location.hash.slice(1);
  if(!["team","activity"].includes(target)&&!(target==="settings"&&owner()))target="team";
  version++;hideKey();
  if(view==="settings"&&target!==view){$("newkey").value="";$("confirm").checked=false;}
  if(target==="settings")waitForSettings();
  view=target;
  text("heading",{team:"The team",activity:"Activity",settings:"Settings"}[view]);
  for(const b of $("nav").children){
    $(b.dataset.view).hidden=b.dataset.view!==view;
    if(b.dataset.view===view)b.setAttribute("aria-current","page");else b.removeAttribute("aria-current");
  }
  if(state)render();
  refresh();
}
for(const b of $("nav").children)b.onclick=()=>location.hash=b.dataset.view;
window.addEventListener("hashchange",navigate);
$("find").oninput=directory;
async function change(fn){
  if(busy||retired)return;
  busy=true;version++;notice();$("post").disabled=true;
  if(config)drawSettings(config);
  try{await fn();}
  catch(e){const msg=e.status?e.message:"No confirmation received. Refresh to check before retrying.";
    if(selected)text("receipt",msg);else notice(msg);}
  finally{busy=false; $("post").disabled=false; if(!retired)refresh();}
}
$("credential").onsubmit=e=>{
  e.preventDefault();
  if(!config||busy||!owner()||e.submitter!==$("save"))return;
  if(config.key.configured&&!confirm("Replace the stored provider key?"))return;
  const value=$("newkey").value.trim(),revision=config.key.revision;
  $("newkey").value="";
  change(async()=>{hideKey();await api("save-key",{value,revision});notice("API key saved. Workers are still stopped.");});
};
$("remove").onclick=()=>{
  if(config&&confirm("Remove this provider key from Studio?"))change(async()=>{
    hideKey();await api("save-key",{value:null,revision:config.key.revision});notice("Key removed.");});
};
$("show").onclick=async()=>{
  if(!$("secret").hidden){hideKey();return;}
  const req=++revealNumber;
  try{
    const result=await api("reveal-key",{});
    if(req!==revealNumber||view!=="settings"||document.hidden||retired)return;
    text("secret",result.value||""); $("secret").hidden=false;text("show","Hide key");
    hideTimer=setTimeout(hideKey,15000);
  }catch(e){if(req===revealNumber)notice(e.message);}
};
function control(fields){
  const payload={...fields,version:config.version}, fingerprint=JSON.stringify(payload);
  if(pendingControl?.fingerprint!==fingerprint)pendingControl={fingerprint,id:crypto.randomUUID()};
  const command={...payload,request_id:pendingControl.id};
  change(async()=>{
    await api("control",command); pendingControl=null;
    notice(fields.action==="start"?"Start confirmed.":"Stop confirmed. Outstanding calls may still incur usage.");
  });
}
$("start").onsubmit=e=>{
  e.preventDefault();
  if(config&&owner()&&!$("go").disabled&&e.submitter===$("go")&&$("confirm").checked)control({action:"start",budget:Number($("limit").value),goal:$("goal").value,
    confirm_spend:true,model:config.model,key_revision:config.key.revision});
};
for (const form of [$("credential"),$("start")]) form.addEventListener("keydown",e=>{
  if(e.key==="Enter" && e.target.tagName==="INPUT")e.preventDefault();
});
$("limit").oninput=$("goal").oninput=()=>{$("confirm").checked=false;};
$("stop").onclick=()=>{if(config&&!busy)control({action:"stop"});};
$("send").onsubmit=e=>{
  e.preventDefault();
  if(!selected||busy||!owner())return;
  const member=selected,body=$("draft").value;
  if(!body.trim())return;
  if(pendingPost?.member_id!==member||pendingPost.body!==body){
    pendingPost={member_id:member,body,version:state.version,request_id:crypto.randomUUID()};
  }
  const request=pendingPost;
  change(async()=>{
    try{await api("message",request);}
    catch(e){
      if(pendingPost!==request){
        if(!retired)notice("Could not confirm the message to "+(roster.get(member)?.name||"the previous member")+". Check that conversation before retrying.");
        return;
      }
      if(e.status===409)pendingPost=null;
      throw e;
    }
    if(pendingPost!==request)return;
    pendingPost=null;
    if(selected!==member)return;
    if($("draft").value===body)$("draft").value="";
    if(messageCursor)openPage(null);
    text("receipt",state.enabled?"Message saved.":"Saved. The team is stopped.");
  });
};
$("logout").onclick=async()=>{
  clean();
  try{await api("logout",{});location.replace("/signin.html");}
  catch{notice("Could not confirm sign-out. Retry before leaving this device.");$("profile").hidden=false;}
};
document.addEventListener("visibilitychange",()=>{
  if(document.hidden){hideKey();$("newkey").value="";clearTimeout(tick);}else refresh();
});
window.addEventListener("pagehide",clean);
window.addEventListener("pageshow",e=>{if(e.persisted)location.reload();});
(async()=>{
  try{session=await api("session");currentUser=session.email;notice();navigate();}
  catch{if(!retired) {notice("Studio is unavailable. Refresh to reconnect.");}}
})();
