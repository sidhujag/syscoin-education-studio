"use strict";
function ownerBrowserSession({ready,clear,message}){
  const element=name=>document.getElementById(name);
  const ownerPath="/owner";
  const gate=element("gate"), pairing=element("owner-pairing"), unlock=element("unlock");
  const requests=new Set();
  let epoch=0,timer=0,code=null,signed=false,authenticating=false;
  const status=text=>{element("gate-status").textContent=text;};
  async function request(path,data,bearer,options){
    const cycle=epoch,controller=new AbortController();requests.add(controller);
    const stop=()=>controller.abort(), signal=options?.signal;
    if(signal?.aborted)stop();
    else signal?.addEventListener("abort",stop,{once:true});
    const timeout=data===undefined?setTimeout(stop,9000):
      path==="/organization/transcribe"?setTimeout(stop,35000):
      path==="/organization"?setTimeout(stop,30000):0;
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
    }finally{clearTimeout(timeout);requests.delete(controller);signal?.removeEventListener("abort",stop);}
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
    const command=element("organization-only") ? result.approval_command : "python3 -m studio.local_session approve "+code+" --owner"+port;
    element("owner-pair-command").textContent=code&&command?command:"";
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
const narrow=matchMedia("(max-width: 760px)");
const filterButtons=Array.from(id("filter").querySelectorAll("button"));
const notes=new Map(), questions=new Map(), saving=new Set();
let selected=0,list=[],page=null,daybreak=false,view="open";
let generation=0,listGeneration=0,ownerGeneration=0,searchTimer=0,voiceGeneration=0;
let loadingList=false,revision=0;

function selectionFromURL(){
  const value=new URLSearchParams(location.search).get("item")||"";
  return /^[1-9][0-9]{0,15}$/.test(value)&&Number.isSafeInteger(Number(value))?Number(value):0;
}
function rememberSelection(value,push=false){
  const url=location.pathname+(value?"?item="+value:"");
  if(url===location.pathname+location.search)return;
  if(push)history.pushState({fromInbox:true},"",url);
  else history.replaceState(null,"",url);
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
function message(text,error=true){
  id("status").textContent=text;
  id("notice").classList.toggle("error",error);
  id("notice").hidden=!text;
}
function actionButton(label,fn,secondary=false){
  const button=make("button",label,secondary?"secondary":"");
  button.type="button";
  button.onclick=async()=>{
    button.disabled=true;
    try{await fn();}catch(error){session.report(error);}
    finally{button.disabled=false;}
  };
  return button;
}
function section(host,title,content){
  if(!content)return;host.append(make("h3",title),typeof content==="string"?make("div",content,"entry"):content);
}
function placeholder(host,text,action){
  const box=make("div","","placeholder");box.append(make("p",text));
  if(action)box.append(action);
  host.replaceChildren(box);
}
function byline(item,detail=false){
  const row=make("div","","byline"),info=make("span");
  const group=item.group;
  const label=group==="activity"?(item.mode==="demo"?"Demo review request":"GitHub review request"):
    group==="network"?(item.network_notice?"Network report · Historical bridge readings":"Network report"):group==="discussion"?"Discussion":
    group==="review"?(item.triage_id||item.category==="security"?"Security review":"Preview review"):
    categories[item.category]||"Decision";
  const kind=make("span",label,"kind "+group);
  if(item.unread){
    kind.classList.add("unread-mark");
    if(!detail)kind.prepend(make("span","Unread · ","sr-only"));
  }
  info.append(kind);
  const status={open:"Open",acknowledged:"Acknowledged",resolved:"Resolved",pending:"Pending",processing:"Processing"}[item.status];
  if(group!=="activity"&&(detail||item.status!=="open"))info.append(" · "+(status||"Pending"));
  if(detail&&item.unread)info.append(" · Unread");
  if(!detail&&(group==="discussion"||group==="activity")&&item.speaker&&item.speaker!=="unknown"){
    info.append(" · "+item.speaker.slice(0,32)+(item.speaker.length>32?"…":""));
  }
  row.append(info);
  if(item.updated_at){
    const date=new Date(item.updated_at*1000),today=new Date();
    const sameDay=date.toDateString()===today.toDateString();
    const format=sameDay?{hour:"numeric",minute:"2-digit"}:{month:"short",day:"numeric",year:date.getFullYear()===today.getFullYear()?undefined:"numeric"};
    const time=make("time",date.toLocaleString(undefined,format));time.dateTime=date.toISOString();time.title=date.toLocaleString();row.append(time);
  }
  return row;
}
function highlight(){
  for(const button of id("items").querySelectorAll("button.item")){
    button.setAttribute("aria-pressed",String(Number(button.dataset.item)===selected));
  }
}
function reviewGroups(){
  return page?.view==="activity"&&!page.history;
}
function firstItem(){
  return narrow.matches||reviewGroups()?0:list[0]?.id||0;
}
function renderList(keepPosition){
  const host=id("items"),previous=host.scrollTop;
  host.replaceChildren();
  if(!list.length){
    const empty={open:"No open items.",priority:"No open decisions, reviews or network reports.",discussion:"No open discussions.",
      resolved:"No resolved items yet.",unread:"You have no unread items.",all:"Your inbox is empty.",
      activity:"No automated review requests."};
    placeholder(host,page.q?"No matches in this view.":empty[view],page.q?actionButton("Clear search",clearSearch,true):
      view==="open"&&page.counts.activity?actionButton("View review activity",()=>browse("activity"),true):
      view!=="all"&&page.counts.all?actionButton("View all items",()=>browse("all"),true):null);
  }
  for(const item of list){
    const button=make("button","","item"+(item.unread?" unread":""));
    const activity=item.review_activity;
    button.type="button";
    if(reviewGroups()&&activity){
      button.dataset.history=item.id;
      const label=activity.count+" request"+(activity.count===1?"":"s")+" →";
      button.append(byline(item),make("span",activity.repository,"subject"),make("span",label,"activity-count"));
      button.onclick=()=>browse("activity",0,null,item.id);
      host.append(button);continue;
    }
    button.dataset.item=item.id;button.setAttribute("aria-controls","current");
    button.append(byline(item),make("span",activity?.pr||item.title||"Private item "+item.id,"subject"));
    button.onclick=event=>{
      message("");
      rememberSelection(item.id,narrow.matches);
      inspect(item.id,true,narrow.matches||event.detail===0);
    };
    host.append(button);
  }
  host.scrollTop=keepPosition?previous:0;
  if(selected&&!keepPosition){
    const button=host.querySelector('[data-item="'+selected+'"]');
    if(button)host.scrollTop=button.offsetTop-host.offsetTop;
  }
}
function draft(area,map,key){
  area.value=map.get(key)||"";
  area.oninput=()=>area.value?map.set(key,area.value):map.delete(key);
}
function setBusy(key){
  if(selected!==key)return;
  for(const control of id("current").querySelectorAll("button,input,textarea"))control.disabled=saving.has(key);
}
async function update(item,submit,done,after){
  if(saving.has(item.id))return;
  const owner=ownerGeneration;
  saving.add(item.id);setBusy(item.id);message("");
  try{
    const response=await submit();
    if(owner!==ownerGeneration)return;
    if(after)after();
    revision++;
    const stillHere=selected===item.id;
    if(stillHere){
      // The write succeeded. Retire the form immediately, even if the next read fails.
      generation++;
      placeholder(id("current"),"Saved. Refresh to see the updated item.");
    }
    // A pending navigation owns its destination and will recheck its results.
    const refreshed=loadingList||await reload({locate:!stillHere&&Boolean(selectionFromURL()),keepPosition:true,preserveDetail:!stillHere});
    if(owner===ownerGeneration&&refreshed!==undefined){
      const text=typeof done==="function"?done(response):done;
      message(text+(refreshed?"":" Refresh to update the list."),!refreshed);
    }
  }finally{
    if(owner===ownerGeneration){saving.delete(item.id);setBusy(item.id);}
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
  const label=make("label","Question for the security reviewer"),area=make("textarea");
  area.maxLength=1200;draft(area,questions,item.id);label.append(area);host.append(label);
  const actions=make("div","","action-row");
  actions.append(actionButton("Queue private follow-up",async()=>{
    if(!area.value.trim()){area.focus();throw Error("Enter a question for the reviewer.");}
    await update(item,()=>api("/followup",{id:item.triage_id,question:area.value}),
      result=>"Private follow-up queued as report "+result.id+".",()=>questions.delete(item.id));
  },true));
  if(daybreak&&report.status!=="reviewed")actions.append(actionButton("Run private security review",()=>
    update(item,()=>api("/review",{id:item.triage_id}),result=>result.status==="checking_source_references"?
      "Checking source references. Refresh to check the review status.":"Private review status updated.")));
  host.append(actions);
}
async function inspect(key,reading,focus=false){
  const version=++generation,host=id("current");
  selected=key;highlight();
  id("desk").classList.toggle("reading",reading);
  if(!key){
    placeholder(host,reviewGroups()&&list.length?
      "Choose a group to see each @codex review request. A request alone gives no review result or approval.":
      list.length?"Choose an inbox item to read it here.":"No item selected.");
    return;
  }
  placeholder(host,"Loading selected item…");
  if(focus)host.focus({preventScroll:true});
  try{
    const item=await api("/attention/"+key);
    if(version!==generation)return;
    if(item.id!==key)throw Error("The item no longer matches your selection.");
    item.group=list.find(row=>row.id===key)?.group||item.group;
    await drawItem(host,item,version);
    if(version===generation)setBusy(key);
  }catch(error){
    if(version!==generation)return;
    placeholder(host,error.status===404?"This inbox item is unavailable.":"This item could not be opened.",
      error.status===404?null:actionButton("Try again",()=>inspect(key,reading),true));
  }
}
async function drawItem(host,item,version){
  const activity=item.review_activity;
  const title=make("h2",activity?.pr||item.title);
  host.replaceChildren(byline(item,true),title);
  if(document.activeElement===host){title.tabIndex=-1;title.focus({preventScroll:true});}
  host.scrollTop=0;
  if(item.network_notice)host.append(make("p",item.network_notice,"network-notice"));
  const attribution=[item.speaker,item.speaker_role?.replaceAll("_"," "),item.origin].filter(Boolean).join(" · ");
  const quote=make("blockquote",item.body);section(host,"What prompted this",quote);
  if(attribution)host.append(make("small",attribution));
  section(host,activity?"Why this is in Activity":"Why it reached you",item.reason);
  if(activity?.original){
    const original=activity.original, details=make("details","","original-decision");
    details.append(make("summary",activity.archived?"Archived locally · previously open":
      "Original classification · "+original.status+(original.unread?" · unread":"")));
    if(original.reason)details.append(make("p",original.reason));
    const receipt=item.receipt;
    if(receipt?.method)details.append(make("p","Recorded by "+receipt.method+
      (Number.isInteger(receipt.input_tokens)&&Number.isInteger(receipt.output_tokens)?
        " · "+receipt.input_tokens+" input and "+receipt.output_tokens+" output tokens":"")));
    host.append(details);
  }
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
  if(activity){
    const row=make("div","","action-row");
    row.append(actionButton("Move this request to Open",()=>update(item,
      ()=>api("/attention/action",{id:item.id,action:"open_activity"}),"This request is now in Open."),true));
    host.append(row);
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
  if(activity)return;
  const reply=make("div","","reply"),label=make("label","Your follow-up"),note=make("textarea");
  note.maxLength=1500;draft(note,notes,item.id);label.append(note);reply.append(label);
  const canSave=item.status!=="resolved"&&!item.triage_id&&item.category!=="security";
  const check=make("input");check.type="checkbox";
  if(canSave){
    const remember=make("label","Save my reply as an approved voice example when I resolve this item.","check");
    remember.prepend(check);reply.append(remember);
  }
  if(item.status!=="resolved"&&item.triage_id)reply.append(make("small","Any security hold stays in place when you resolve this notice."));
  const row=make("div","","action-row");
  async function act(action){
    const saveExample=canSave&&action==="resolve"&&check.checked;
    if(saveExample&&!note.value.trim()){note.focus();throw Error("Enter your reply before saving a voice example.");}
    const done={resolve:"Resolved privately.",reopen:"Item reopened.",security:"Referred for private security review.",acknowledge:"Item acknowledged."};
    const owner=ownerGeneration;
    await update(item,()=>api("/attention/action",{id:item.id,action,note:note.value,save_voice:saveExample}),
      saveExample?"Resolved privately. Approved voice example saved.":done[action],()=>notes.delete(item.id));
    if(saveExample&&owner===ownerGeneration)await loadVoice();
  }
  if(item.status==="resolved")row.append(actionButton("Reopen",()=>act("reopen"),true));
  else{
    if(item.status==="open")row.append(actionButton("Acknowledge",()=>act("acknowledge"),true));
    if(!item.triage_id)row.append(actionButton("Refer to security review",()=>act("security"),true));
    row.append(actionButton("Resolve privately",()=>act("resolve")));
  }
  reply.append(row);host.append(reply);
}
function selectView(name){
  view=name;
  for(const button of filterButtons)button.setAttribute("aria-pressed",String(button.dataset.view===view));
}
function pageControls(loading=false){
  loadingList=loading;
  id("previous").disabled=loading||!page||!page.offset;
  id("next").disabled=loading||!page||page.offset+page.limit>=page.total;
  id("refresh").disabled=loading;
  id("activity-back").hidden=!page?.history;
  id("activity-back").disabled=loading;
  id("count").textContent=loading?"Loading…":!page?"Unavailable":page.total?
    (page.offset+1)+"–"+(page.offset+list.length)+" of "+page.total+
    (reviewGroups()?(page.total===1?" group":" groups"):""):"0 results";
  id("items").setAttribute("aria-busy",String(loading));
  id("items").inert=loading;
}
async function reload({offset=page?.offset||0,target=selected,locate=Boolean(selectionFromURL()),keepPosition=false,preserveDetail=false,snapshot,series=page?.history}={}){
  clearTimeout(searchTimer);
  const request=++listGeneration,query=id("query").value.trim(),before=revision;
  const bookmarked=selectionFromURL();
  const params=new URLSearchParams({view,offset,q:query});
  if(view==="activity"&&series)params.set("history",series);
  if(locate&&target)params.set("selected",target);
  if(snapshot)params.set("snapshot",snapshot);
  if(target&&target!==selected){
    generation++;selected=target;highlight();
    id("desk").classList.toggle("reading",locate);
    placeholder(id("current"),"Loading selected item…");
  }
  pageControls(true);
  let data;
  try{
    data=await api("/attention?"+params);
    if(!data.page)throw Error("Inbox pagination unavailable.");
  }catch(error){
    if(request!==listGeneration)return;
    if(error.status===409&&snapshot){
      message("Inbox changed. Showing the first page again.",false);
      return reload({offset:0,target:0,locate:false});
    }
    pageControls();
    message("Could not refresh the inbox. Try again.");
    if(target&&locate){
      generation++;
      placeholder(id("current"),"This item could not be loaded.",actionButton("Retry item",refresh,true));
    }
    if(!page||view!==page.view||query!==page.q||offset!==page.offset){
      list=[];page=null;pageControls();
      placeholder(id("items"),"This page could not be loaded.",actionButton("Try again",()=>{
        message("");return reload({offset,target,locate,snapshot,series});
      },true));
    }
    return false;
  }
  if(request!==listGeneration)return;
  // A mobile reader can return to the list while Refresh is still pending.
  if(bookmarked&&!selectionFromURL()){target=0;locate=false;}
  if(before!==revision)return reload({offset,target,locate,keepPosition,snapshot,series});
  list=data.items;page=data.page;daybreak=data.daybreak;
  selectView(page.view);
  if(query!==page.q)id("query").value=page.q;
  id("clear-query").hidden=!id("query").value;
  for(const button of filterButtons){
    const count=page.counts[button.dataset.view]||0;
    if(button.dataset.view==="activity")button.hidden=!count&&view!=="activity";
    button.querySelector("span").textContent=count;
    button.classList.toggle("waiting",count>0);
  }
  const feeds=id("sources");feeds.replaceChildren();
  for(const f of data.sources?.feeds||[])feeds.append(make("p",f.label+" · "+f.status+(f.error?" · "+f.error:"")));
  if(!data.sources?.x_enabled)feeds.append(make("p","Owned X mentions require a read credential."));
  if(!feeds.childElementCount)feeds.append(make("p","No monitored discussions yet."));
  if(!locate&&target&&!list.some(item=>item.id===target)){
    target=0;rememberSelection(0);
  }
  selected=target||firstItem();
  renderList(keepPosition);pageControls();
  const reading=Boolean(target&&selectionFromURL());
  if(preserveDetail&&target)highlight();
  else await inspect(selected,reading);
  return true;
}
function browse(name,offset=0,snapshot,series=0){
  message("");rememberSelection(0);selectView(name);
  generation++;selected=0;id("desk").classList.remove("reading");
  id("current").replaceChildren();
  return reload({offset,target:0,locate:false,snapshot,series});
}
function clearSearch(){
  id("query").value="";id("clear-query").hidden=true;
  id("query").focus();return searchView();
}
function searchView(){return browse(view,0,null,page?.history);}
function backToList(){
  const previous=selected;
  rememberSelection(0);
  if(!narrow.matches){inspect(firstItem(),false);return;}
  inspect(0,false);
  const button=id("items").querySelector('[data-item="'+previous+'"]');
  (button||id("items")).focus({preventScroll:true});
  button?.scrollIntoView({block:"nearest"});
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
  const request=++voiceGeneration;
  if(withGuide)id("guide").disabled=id("voice").querySelector("button").disabled=true;
  const voice=await api("/voice");
  if(request!==voiceGeneration)return;
  if(withGuide){
    id("guide").value=voice.guide;
    id("guide").disabled=id("voice").querySelector("button").disabled=false;
  }
  const approved=Array.isArray(voice.examples)?voice.examples.map(example=>make("blockquote",example.body)):[];
  id("examples").replaceChildren(...(approved.length?approved:[make("p","You haven’t saved any approved replies yet.")]));
  drawReasoning(voice.public_reasoning_examples);
}
function refresh(){
  message("");
  return reload({target:selectionFromURL()||selected,keepPosition:true});
}
for(const button of filterButtons)button.onclick=()=>browse(button.dataset.view);
id("activity-back").onclick=()=>browse("activity");
id("query").oncompositionend=id("query").oninput=event=>{
  id("clear-query").hidden=!event.target.value;
  clearTimeout(searchTimer);listGeneration++;pageControls(true);
  if(!event.isComposing)searchTimer=setTimeout(searchView,260);
};
id("search").onsubmit=event=>{event.preventDefault();searchView();};
id("clear-query").onclick=clearSearch;
id("refresh").onclick=refresh;
id("dismiss").onclick=()=>message("");
async function turnPage(direction){
  const sameView=page.view===view&&page.q===id("query").value.trim();
  const fromPager=id("pager").contains(document.activeElement);
  await browse(view,page.offset+direction*page.limit,sameView?page.snapshot:null,page.history);
  if(fromPager&&document.activeElement===document.body)id("items").focus({preventScroll:true});
}
id("previous").onclick=()=>turnPage(-1);
id("next").onclick=()=>turnPage(1);
id("items").onkeydown=event=>{
  if(event.altKey||event.ctrlKey||event.metaKey||event.shiftKey||!event.target.matches(".item"))return;
  const button=event.target;
  const next={ArrowDown:button.nextElementSibling,ArrowUp:button.previousElementSibling,
    Home:id("items").firstElementChild,End:id("items").lastElementChild}[event.key];
  if(next){event.preventDefault();next.focus();}
};
id("current").onkeydown=event=>{
  if(event.key!=="Escape"||event.target.matches("input,textarea"))return;
  if(narrow.matches)id("back").click();
  else id("items").querySelector('[aria-pressed="true"]')?.focus();
};
id("back").onclick=()=>history.state?.fromInbox?history.back():backToList();
window.addEventListener("popstate",()=>{
  if(id("desk").hidden)return;
  const key=selectionFromURL();
  if(key)reload({target:key,locate:true});else backToList();
});
narrow.addEventListener("change",()=>{
  if(id("desk").hidden||!page||selectionFromURL())return;
  inspect(firstItem(),false);
});
const more=id("more");
document.addEventListener("click",event=>{if(!more.contains(event.target))more.open=false;});
document.addEventListener("keydown",event=>{
  if(event.key==="Escape"&&more.open){more.open=false;more.querySelector("summary").focus();}
});
for(const button of document.querySelectorAll("[data-open]"))button.onclick=()=>{
  if(more.open){more.open=false;more.querySelector("summary").focus();}
  const dialog=id(button.dataset.open);
  dialog.showModal();
  if(dialog===id("preferences")&&id("guide").disabled)loadVoice(true).catch(session.report);
};
for(const button of document.querySelectorAll("[data-close]"))button.onclick=()=>button.closest("dialog").close();
function onSubmit(name,submit){
  const form=id(name),button=form.querySelector("button"),output=form.querySelector("output");
  const fields=form.querySelectorAll("input,textarea");
  form.onsubmit=async event=>{
    event.preventDefault();
    if(button.disabled)return;
    const owner=ownerGeneration;
    for(const field of fields)field.readOnly=true;
    button.disabled=true;output.textContent="Saving…";output.classList.remove("error");
    try{
      const result=await submit(form);
      if(owner===ownerGeneration)output.textContent=result||"";
    }catch(error){
      if(owner===ownerGeneration){output.classList.add("error");output.textContent=error.message;}
    }finally{
      if(owner===ownerGeneration){
        for(const field of fields)field.readOnly=false;
        button.disabled=false;
      }
    }
  };
}
onSubmit("intake",async form=>{
  const result=await api("/attention/add",Object.fromEntries(new FormData(form)));
  revision++;form.reset();id("discussion").close();
  rememberSelection(result.id,narrow.matches&&!selected);
  const refreshed=await reload({target:result.id,locate:true});
  if(refreshed!==undefined)message(refreshed?"Discussion added.":"Discussion added. Refresh to see it.",!refreshed);
});
onSubmit("voice",async()=>{await api("/voice",{guide:id("guide").value});return "Response guide saved.";});
const session=ownerBrowserSession({
  ready:async()=>{
    id("desk").hidden=id("owner-nav").hidden=false;
    await Promise.all([reload({target:selectionFromURL(),locate:true}),loadVoice(true)]);
  },
  clear:()=>{
    ownerGeneration++;generation++;listGeneration++;voiceGeneration++;clearTimeout(searchTimer);
    selected=0;list=[];page=null;daybreak=false;loadingList=false;notes.clear();questions.clear();saving.clear();
    for(const dialog of document.querySelectorAll("dialog[open]"))dialog.close();
    id("desk").hidden=id("owner-nav").hidden=true;id("desk").classList.remove("reading");more.open=false;
    for(const form of document.forms){
      form.reset();
      for(const field of form.querySelectorAll("input,textarea"))field.readOnly=false;
      for(const button of form.querySelectorAll("button"))button.disabled=false;
      for(const output of form.querySelectorAll("output"))output.textContent="";
    }
    id("clear-query").hidden=true;selectView("open");
    for(const button of filterButtons){
      button.querySelector("span").textContent="";button.classList.remove("waiting");
      if(button.dataset.view==="activity")button.hidden=true;
    }
    id("activity-back").hidden=true;
    for(const name of ["current","examples","reasoning-examples","items","sources","count"])id(name).replaceChildren();
    message("");
  },message
});
session.activate();
})();
