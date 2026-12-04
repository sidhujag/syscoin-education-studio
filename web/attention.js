"use strict";
function ownerBrowserSession({ready,clear,message}){
  const element=name=>document.getElementById(name);
  const ownerPath="/owner";
  const gate=element("gate"), pairing=element("owner-pairing"), unlock=element("unlock");
  const requests=new Set();
  let epoch=0,timer=0,code=null,signed=false,authenticating=false;
  const status=text=>{element("gate-status").textContent=text;};
  async function request(path,data,bearer){
    const cycle=epoch,controller=new AbortController();requests.add(controller);
    const timeout=data===undefined?setTimeout(()=>controller.abort(),9000):0;
    try{
      const response=await fetch("/api/private"+path,{method:data===undefined?"GET":"POST",credentials:"same-origin",cache:"no-store",redirect:"error",referrerPolicy:"no-referrer",signal:controller.signal,
        headers:{...(bearer?{Authorization:"Bearer "+bearer}:{}),...(data===undefined?{}:{"Content-Type":"application/json"})},
        ...(data===undefined?{}:{body:JSON.stringify(data)})});
      const result=await response.json();
      if(cycle!==epoch)throw new DOMException("Owner access changed.","AbortError");
      if(!response.ok){
        if(!path.startsWith(ownerPath+"/")&&[401,403].includes(response.status)){
          reset("Owner access has ended. Unlock this browser to continue.");schedule(0);
          throw new DOMException("Owner access ended.","AbortError");
        }
        const error=Error(result.error||"The private inbox could not confirm the request.");
        error.status=response.status;throw error;
      }
      return result;
    }finally{clearTimeout(timeout);requests.delete(controller);}
  }
  function reset(text=""){
    epoch++;clearTimeout(timer);signed=false;authenticating=false;code=null;
    for(const controller of requests)controller.abort();requests.clear();
    gate.hidden=false;unlock.disabled=true;pairing.hidden=true;pairing.open=false;
    element("owner-pair-command").textContent="";
    status(text);clear();
  }
  function report(error){if(error?.name!=="AbortError")message(error.message);}
  function schedule(wait){clearTimeout(timer);timer=setTimeout(poll,wait);}
  function receive(result){
    if(result.authenticated){
      if(signed)return;
      signed=true;gate.hidden=true;unlock.disabled=true;pairing.hidden=true;status("");
      Promise.resolve(ready()).catch(report);schedule(30000);return;
    }
    if(signed){reset("Owner access has ended. Unlock this browser to continue.");schedule(1800);}
    code=/^[A-F0-9]{8}$/.test(result.unlock_code||"")?result.unlock_code:null;
    pairing.hidden=!code;unlock.disabled=!code||!result.can_unlock||authenticating;
    const port=/^\d{1,5}$/.test(location.port)&&location.port!=="8765"?" --port "+location.port:"";
    element("owner-pair-command").textContent=code?"python3 -m studio.local_session approve "+code+" --owner"+port:"";
    if(code&&!result.can_unlock)pairing.open=true;
  }
  async function poll(){
    if(authenticating)return;
    const cycle=epoch;
    try{receive(await request(ownerPath+"/session"));}
    catch(error){if(cycle===epoch)status("Could not reach the local Studio. Trying again…");}
    finally{if(cycle===epoch)schedule(signed?30000:1800);}
  }
  async function activate(){
    const fragment=location.hash.slice(1);
    if(fragment)history.replaceState(null,"",location.pathname+location.search);
    reset();const cycle=epoch;
    if(fragment){
      try{
        const bearer=decodeURIComponent(fragment);
        if(!bearer||bearer.length>256)throw Error("Invalid owner link.");
        receive(await request(ownerPath+"/session",{},bearer));
      }catch(error){if(cycle===epoch)status("That link could not unlock this browser. Approve access on this Mac.");}
    }
    if(cycle===epoch&&!signed)schedule(0);
  }
  unlock.onclick=async()=>{
    if(authenticating||!code)return;
    const cycle=epoch;authenticating=true;unlock.disabled=true;status("Approve the request on your Mac.");
    try{
      const result=await request(ownerPath+"/unlock",{code});
      receive(result);
      if(!result.authenticated)status("Unlock was not approved. You can use the pairing code below.");
    }catch(error){if(cycle===epoch){status(error.message);if(code)pairing.open=true;}}
    finally{if(cycle===epoch){authenticating=false;if(!signed)schedule(0);}}
  };
  element("lock-owner").onclick=async()=>{
    const cycle=epoch;
    try{await request(ownerPath+"/logout",{});if(cycle===epoch){reset("Owner access is locked.");schedule(0);}}
    catch(error){if(cycle===epoch)message("Lock could not be confirmed. Try again.");}
  };
  window.addEventListener("hashchange",activate);
  window.addEventListener("pagehide",()=>reset());
  window.addEventListener("pageshow",event=>{if(event.persisted)activate();});
  document.addEventListener("visibilitychange",()=>{if(!document.hidden&&!authenticating)schedule(0);});
  return {request,report,activate};
}

if(document.getElementById("desk"))(()=>{
const id=name=>document.getElementById(name);
const categories={expert_disagreement:"Technical disagreement",owner_question:"Question for you",release_authority:"Release decision",personal_voice:"Your position or wording",security:"Private code concern",routine:"Resolved from sources"};
let selected=0;
let list=[];
let generation=0;
let listGeneration=0;
let ownerGeneration=0;
let daybreak=false;
function selectionFromURL(){
  const value=new URLSearchParams(location.search).get("item")||"";
  return /^[1-9][0-9]{0,15}$/.test(value)&&Number.isSafeInteger(Number(value))?Number(value):0;
}
function rememberSelection(value){
  const url=new URL(location.href);
  if(value)url.searchParams.set("item",String(value));else url.searchParams.delete("item");
  if(url.href!==location.href)history.replaceState(null,"",url.pathname+url.search);
}
function make(tag,text,cls){
  const n=document.createElement(tag);n.textContent=text||"";if(cls)n.className=cls;return n;
}
function link(text,url){
  try {
    const u=new URL(url);
    if(u.protocol!=="https:"||u.username||u.password)return make("span",text);
    const a=make("a",text);a.href=u.href;a.target="_blank";a.rel="noopener noreferrer";return a;
  } catch {return make("span",text);}
}
function previewLink(text,path){
  if(typeof path!=="string"||!/^\/(?:episodes\/(?:one-proof|proof-in-motion|syscoin-stack|syscoin-story)\/(?:[A-Za-z0-9_-]{1,64}\.mp4)?|runs\/[0-9a-f]{32}\/(?:episode\/|video\.mp4))$/.test(path))return null;
  const a=make("a",text);a.href=path;a.target="_blank";a.rel="noopener noreferrer";return a;
}
const api=(path,data)=>session.request(path,data);
function message(text){id("status").textContent=text;}
function actionButton(label,fn,secondary=false){
  const b=make("button",label, secondary?"secondary":"");
  b.type="button";b.onclick=async()=>{b.disabled=true;try{await fn();}catch(err){session.report(err);}finally{b.disabled=false;}};return b;
}
function section(host,title,content){
  if(!content)return;host.append(make("h3",title),typeof content==="string"?make("div",content,"entry"):content);
}
function meta(item){
  return (categories[item.category]||"Awaiting classification")+" · "+(item.status||"pending");
}
function renderList(){
  const host=id("items");
  const visible=list.filter(v=>id("filter").value==="all"||v.status!=="resolved");
  host.replaceChildren();
  if(!visible.length){host.append(make("p","No open questions."));return;}
  for(const item of visible){
    const b=actionButton(item.title||"Private item "+item.id,()=>inspect(item.id),true);
    b.setAttribute("aria-pressed",String(item.id===selected));b.append(make("small",meta(item)+(item.unread?" · new":"")));host.append(b);
  }
}
async function drawSecurity(host, item, version){
  const report=await api("/items/"+item.triage_id);
  if(generation!==version)return;
  section(host,"Security review",report.title+" · "+report.status);
  section(host,"Supplied evidence",report.evidence);
  if(report.result){
    for(const [key,label] of [["summary","Assessment"],["uncertainties","Remaining questions"],["mitigations","Defensive follow-up"]]){
      const v=report.result[key];if(v?.length)section(host,label,Array.isArray(v)?v.join("\n"):v);
    }
  } else if(report.error){section(host,"Review status",report.error);}
  const label=make("label","Question for the security reviewer");const area=make("textarea");area.maxLength=1200;label.append(area);host.append(label);
  host.append(actionButton("Queue private follow-up",async()=>{
    if(!area.value.trim())throw Error("Enter a question for the reviewer.");
    const result=await api("/followup",{id:item.triage_id,question:area.value});
    message("Private follow-up queued as report "+result.id+".");await reload();
  },true));
  if(daybreak&&report.status!=="reviewed")host.append(actionButton("Run private security review",async()=>{
    await api("/review",{id:item.triage_id});message("Private review status updated.");await reload();
  }));
}
async function inspect(key){
  selected=Number(key);rememberSelection(selected);const version=++generation;renderList();
  const host=id("current");host.replaceChildren(make("p","Loading selected item…"));
  let item;
  try{item=await api("/attention/"+selected);}
  catch(err){
    if(version===generation){
      host.replaceChildren(make("p",err.status===404?"This inbox item is unavailable.":"This item could not be opened."));
      if(err.status!==404)session.report(err);
    }
    return;
  }
  if(version!==generation)return;
  host.replaceChildren(make("small",meta(item)),make("h2",item.title));
  const attribution=[item.speaker,item.speaker_role,item.origin].filter(Boolean).join(" · ");
  const quote=make("blockquote",item.body);section(host,"What prompted this",quote);
  if(attribution)host.append(make("small",attribution));
  section(host,"Why it reached you",item.reason);
  if(item.preview_review){
    const review=item.preview_review,box=make("div");
    if(review.presentation_format!=="scroll-story")box.append(make("p","Intended X profile · "+review.profile));
    for(const link of [previewLink("Open presentation preview",review.preview_path),previewLink("Watch MP4",review.video_path)]){
      if(link){const row=make("p");row.append(link);box.append(row);}
    }
    if(review.caption){box.append(make("p","Caption for review"),make("blockquote",review.caption));}
    section(host,"Prepared preview",box);
  }
  if(item.refs?.length){
    const discussions=make("ul");
    for(const url of item.refs){const row=make("li");row.append(link(url,url));discussions.append(row);}
    section(host,"Original discussion",discussions);
  }
  if(item.citations?.length){
    const catalog=make("div");for(const c of item.citations)catalog.append(link(c.title||c.id,c.url),make("p",c.status||""));
    section(host,"Evidence considered",catalog);
  }
  if(item.code_refs){
    const refs=item.code_refs;const box=make("div");
    box.append(make("p",refs.status==="ambiguous"?"Several code revisions match. Use the reference from the discussion to identify the intended one.":refs.status==="resolved"?"Verified upstream revision":"The upstream revision remains unverified."));
    for(const c of refs.candidates||[]){
      const row=make("article");
      row.append(link(c.title||c.branch||c.ref||c.repo,c.pinned_url),make("p",[c.repo,c.kind,c.branch,c.sha].filter(Boolean).join(" · ")));
      if(c.base_sha)row.append(make("p",["Base",c.base_branch,c.base_sha].filter(Boolean).join(" · ")));
      if(c.qualification)row.append(make("small",c.qualification));
      if(c.original_url&&c.original_url!==c.pinned_url){
        const source=make("p");source.append(link("Original upstream reference",c.original_url));row.append(source);
      }
      box.append(row);
    }
    for(const u of refs.unresolved||[])box.append(make("p",u.reason||"Unverified reference"));
    section(host,"Code references",box);
  }
  if(item.draft)section(host,"Private draft",item.draft);
  if(item.triage_id)await drawSecurity(host,item,version);
  if(version!==generation)return;
  for(const a of item.actions||[])if(a.note) section(host,"Owner note · "+a.action,a.note);
  const label=make("label","Your follow-up");const note=make("textarea");note.maxLength=1500;label.append(note);host.append(label);
  const check=make("input");check.type="checkbox";const remember=make("label"," Save my reply as an approved voice example");remember.className="check";remember.prepend(check);
  if(item.category!=="security")host.append(remember);
  const row=make("div","","action-row");
  async function act(action){
    const saveExample=action==="resolve"&&check.checked;
    await api("/attention/action",{id:item.id,action,note:note.value,save_voice:saveExample});
    await reload();
    if(saveExample)await loadVoice();
    message(saveExample?"Inbox updated. Approved voice example saved.":"Inbox updated.");
  }
  if(item.status==="resolved")row.append(actionButton("Reopen",()=>act("reopen"),true));
  else{
    if(item.status==="open")row.append(actionButton("Acknowledge",()=>act("acknowledge"),true));
    if(!item.triage_id)row.append(actionButton("Refer to security review",()=>act("security"),true));
    row.append(actionButton("Resolve privately",()=>act("resolve")));
  }
  host.append(row);
}
async function reload(restoreSelection=false){
  const request=++listGeneration;
  const data=await api("/attention");
  if(request!==listGeneration)return;
  list=data.items;daybreak=data.daybreak;
  id("count").textContent=(data.summary.open||0)+" open";
  const feeds=id("sources");feeds.replaceChildren();
  for(const f of data.sources?.feeds||[])feeds.append(make("p",f.label+" · "+f.status+(f.error?" · "+f.error:"")));
  if(!data.sources?.x_enabled)feeds.append(make("p","Owned X mentions require a read credential."));
  if(restoreSelection&&list.some(item=>item.id===selected&&item.status==="resolved"))id("filter").value="all";
  const visible=list.filter(v=>id("filter").value==="all"||v.status!=="resolved");
  if((!restoreSelection||!selected)&&!visible.some(i=>i.id===selected))selected=visible[0]?.id||0;
  renderList();
  if(selected)await inspect(selected);else{rememberSelection(0);id("current").replaceChildren(make("p","New escalations will appear here."));generation++;}
}
function drawReasoning(examples){
  const host=id("reasoning-examples");
  host.replaceChildren();
  if(!Array.isArray(examples)||!examples.length){
    host.append(make("p","No public references loaded."));
    return;
  }
  for(const example of examples){
    const entry=make("article","","entry");
    entry.append(make("h4",example.title),make("p",example.approach));
    if(example.context)entry.append(make("p",example.context));
    if(/^https:\/\/x\.com\/realSidhuJag\/status\/[1-9][0-9]{0,19}$/.test(example.url)){
      entry.append(link("Read the public source ↗",example.url));
    }
    host.append(entry);
  }
}
async function loadVoice(withGuide=false){
  const owner=ownerGeneration;
  const voice=await api("/voice");
  if(owner!==ownerGeneration)return;
  if(withGuide)id("guide").value=voice.guide;
  const approved=Array.isArray(voice.examples)?voice.examples.map(example=>make("blockquote",example.body)):[];
  id("examples").replaceChildren(...(approved.length?approved:[make("p","You haven’t saved any approved replies yet.")]));
  drawReasoning(voice.public_reasoning_examples);
}
id("filter").onchange=()=>reload().catch(session.report);
id("refresh").onclick=()=>reload().catch(session.report);
id("intake").onsubmit=async e=>{e.preventDefault();try{
  const data=Object.fromEntries(new FormData(e.target));const r=await api("/attention/add",data);
  selected=r.id;e.target.reset();await reload();message("Discussion added.");}catch(err){session.report(err);}
};
id("voice").onsubmit=async e=>{e.preventDefault();try{await api("/voice",{guide:id("guide").value});message("Voice guide saved.");}catch(err){session.report(err);}};
const session=ownerBrowserSession({
  ready:async()=>{
    selected=selectionFromURL();
    id("desk").hidden=false;
    await Promise.all([reload(true),loadVoice(true)]);
  },
  clear:()=>{
    ownerGeneration++;generation++;listGeneration++;selected=0;list=[];daybreak=false;
    id("desk").hidden=true;id("guide").value="";id("intake").reset();id("filter").value="pending";
    for(const name of ["current","examples","reasoning-examples","items","sources","count"])id(name).replaceChildren();
    message("");
  },message
});
session.activate();
})();
