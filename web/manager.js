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
    const date = new Date(typeof value==="number"&&Math.abs(value)<1e11?value*1000:value);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleString(undefined, {month:"short", day:"numeric", hour:"numeric", minute:"2-digit"});
  };
  const capital = value => typeof value === "string" ? value.charAt(0).toUpperCase()+value.slice(1) : "";
  const requests = new Set();
  const actions = {
    commission: {form:"commission-form", fields:["desk","topic","count"], submit:"submit-commission", cancel:"cancel-commission", status:"commission-status", normal:"Commission desk", retry:"Retry commission"},
    admin: {form:"admin-form", fields:["admin-action","admin-inputs"], submit:"submit-admin", cancel:"cancel-admin", status:"admin-status", normal:"Run action", retry:"Retry action"},
  };
  const attempts = new Map();
  let lastCapabilities="", lastAdminHistory="", lastReviews="", lastActivity="";
  let token="", epoch=0, timer=0, state=null, signed=false, pairing=null, pairingBusy=false;
  let syncing=false, checking=false, lastRefresh=0, connectionIssue="", queue=[];
  let lastDesks="", lastStandup="", lastReceipts="", scrollToLatest=true, reviewDraft=null;
  let following=true, activeCount=0, nextPoll=0, newResult="";
  const compact=window.matchMedia("(max-width:900px)");
  const previews=new Map(), chatNodes=new Map();
  const pendingKey="studio.manager.pending.message", queueKey="studio.manager.message-queue";
  const messageId=/^[a-f0-9-]{36}$/i, reviewId=/^[A-Za-z0-9_.:-]{1,128}$/;
  const queueLimit=10, messageLimit=2000, feedbackLimit=1400;
  const activeTurn=()=>queue[0];
  function storeQueue() {
    try {
      sessionStorage.removeItem(pendingKey);
      if(!queue.length){sessionStorage.removeItem(queueKey);return;}
      // Only keep a payload until Studio confirms that it owns the message.
      sessionStorage.setItem(queueKey,JSON.stringify(queue.map(({id,text,created_at,phase,saved,replays,error,investigate})=>
        ({id,text:saved?undefined:text,created_at,phase,saved,replays,error,investigate}))));
    } catch {}
  }
  function restoreQueue() {
    try {
      const legacy=sessionStorage.getItem(pendingKey);
      const stored=rows(JSON.parse(sessionStorage.getItem(queueKey)||"[]"));
      if(!stored.length&&messageId.test(legacy||""))stored.push({id:legacy,phase:"recovering"});
      const seen=new Set();
      return stored.slice(0,queueLimit).flatMap(item=>{
        if(!item||!messageId.test(item.id||"")||seen.has(item.id))return [];
        seen.add(item.id);
        const text=typeof item.text==="string"&&item.text.length<=messageLimit?item.text:undefined;
        const phase=item.phase==="failed"?"failed":item.phase==="queued"&&text?"queued":"recovering";
        return [{id:item.id,text,phase,saved:item.saved===true,created_at:item.created_at,investigate:item.investigate===true,
          replays:item.replays===1?1:0,error:typeof item.error==="string"?item.error.slice(0,350):undefined}];
      });
    } catch {return [];}
  }
  function message(id,text="",error=false) {
    const host=el(id);if(host.textContent!==text)host.textContent=text;host.classList.toggle("error",error);
  }
  function lock(reason="",forget=true) {
    epoch++;token="";state=null;signed=false;pairing=null;pairingBusy=false;syncing=false;checking=false;
    queue=[];lastRefresh=0;connectionIssue="";reviewDraft=null;
    if(forget)storeQueue();
    attempts.clear();previews.clear();chatNodes.clear();clearTimeout(timer);timer=0;nextPoll=0;
    for (const controller of requests) controller.abort();
    requests.clear();lastDesks="";lastStandup="";lastReceipts="";lastCapabilities="";lastAdminHistory="";scrollToLatest=true;
    el("workspace").hidden=true;el("owner-nav").hidden=true;el("gate").hidden=false;
    el("review-alert").hidden=true;el("review-alert").open=false;el("more").open=false;
    lastReviews="";lastActivity="";following=true;activeCount=0;newResult="";showActivity(false);
    for (const id of ["latest","results","welcome","inbox-count"])el(id).hidden=true;
    for (const id of ["thread","review-list","work-list","result-list","standup-report","standup-window","receipts","desk","admin-inputs","admin-action","admin-description","admin-history","pair-command"]) el(id).replaceChildren();
    for (const id of ["inbox-count","inbox-label","review-heading","manager-status","chat-status","announcement","commission-status","standup-status","admin-status"])message(id);
    el("chat-form").reset();el("commission-form").reset();el("tools").open=false;el("tool-view").selectedIndex=0;
    updateReviewDraft();
    el("recovery").hidden=true;el("unlock").disabled=true;el("pairing").hidden=true;el("pairing").open=false;
    for(const action of Object.values(actions)) {
      for(const id of action.fields)el(id).disabled=false;
      el(action.submit).textContent=action.normal;el(action.submit).disabled=false;el(action.cancel).hidden=true;
    }
    message("gate-status",reason);
  }
  function openInbox() {
    if(signed)location.assign("/attention/");
  }
  function inboxItemPath(value) {
    const id=String(value??"");
    return /^[1-9][0-9]{0,15}$/.test(id)&&Number.isSafeInteger(Number(id))?"/attention/?item="+id:"/attention/";
  }
  async function api(suffix,body,owner) {
    const controller=new AbortController();requests.add(controller);
    const timeout=body===undefined||suffix==="/message"?setTimeout(()=>controller.abort(),body===undefined?9000:18000):0;
    try {
      const response=await fetch("/api/private/manager"+suffix,{
        method:body===undefined?"GET":"POST",cache:"no-store",credentials:"same-origin",redirect:"error",
        referrerPolicy:"no-referrer",signal:controller.signal,
        headers:{...(token&&suffix==="/session"&&body!==undefined?{Authorization:"Bearer "+token}:{}),...(body===undefined?{}:{"Content-Type":"application/json"})},
        ...(body===undefined?{}:{body:JSON.stringify(body)})
      });
      const data=await response.json();
      if(owner!==epoch)throw Error("Owner changed.");
      if(!response.ok) {
        if([401,403].includes(response.status)&&suffix!=="/unlock"&&suffix!=="/session"){
          lock("Owner access has ended.");schedule(0);
        }
        const error=Error(typeof data.error==="string"?data.error:"The manager could not confirm the request.");
        error.status=response.status;throw error;
      }
      return data;
    } finally {clearTimeout(timeout);requests.delete(controller);}
  }
  function link(url,label) {
    const a=make("a",label);a.href=url;a.target="_blank";a.rel="noopener noreferrer";a.referrerPolicy="no-referrer";return a;
  }
  function reviewAsset(item,video=false) {
    const path=video?item.video_path:item.preview_path;
    if(typeof path!=="string")return null;
    if(item.run_id){
      if(!/^[a-f0-9]{32}$/.test(item.run_id))return null;
      return path==="/runs/"+item.run_id+(video?"/video.mp4":"/episode/")?path:null;
    }
    const deck=/^\/episodes\/(one-proof|proof-in-motion|syscoin-stack|syscoin-story)\/(?:index\.html)?$/.exec(item.preview_path||"");
    if(!deck)return null;
    const prefix="/episodes/"+deck[1]+"/";
    if(video)return path.startsWith(prefix)&&/^[A-Za-z0-9_-]{1,64}\.mp4$/.test(path.slice(prefix.length))?path:null;
    return path;
  }
  function updateBilling() {
    const provider=state?.provider?.provider;
    const allowance=provider==="codex"?"your Codex plan":provider==="api"?"OpenAI API credits":"your model allowance";
    // Only new work uses the allowance. A draft command may reopen an existing set.
    const work=reviewDraft?"AI revisions":"Live research, new drafts and AI replies";
    message("research-hint",signed?work+" use "+allowance+".":"");
    message("commission-hint",signed?"Live research uses "+allowance+".":"");
  }
  function updateReviewDraft() {
    const prompt=el("prompt"), badge=el("review-context");
    badge.hidden=!reviewDraft;
    el("review-context-title").textContent=reviewDraft?"Request changes to "+reviewDraft.title:"";
    prompt.placeholder=reviewDraft?"What should change?":"Message the manager…";
    prompt.maxLength=reviewDraft?feedbackLimit:messageLimit;
    el("investigate").hidden=Boolean(reviewDraft);
    updateBilling();
  }
  function reviewPrefix(id) {
    return "Revise preview ["+id+"]: ";
  }
  function openReviewDraft(item) {
    reviewDraft={id:item.request_id,title:item.title||"this preview"};
    showActivity(false);
    updateReviewDraft();updateComposer();el("prompt").focus();
  }
  function drawReviews(data) {
    const revisions=rows(data.preview_revisions), latest=new Map();
    const drafts=rows(data.preview_reviews).filter(item=>item&&["pending","open","acknowledged"].includes(item.inbox_status)&&reviewAsset(item));
    const currentIds=new Set(drafts.map(item=>item.request_id));
    for(const revision of revisions)if(revision?.preview_request_id&&!latest.has(revision.preview_request_id))latest.set(revision.preview_request_id,revision);
    const open=drafts.filter(item=>!currentIds.has(latest.get(item.request_id)?.replacement));
    const commissions=new Map(rows(data.commissions).map(row=>[row.id,row]));
    const signature=JSON.stringify(open.map(item=>{
      const revision=latest.get(item.request_id);
      const job=commissions.get(revision?.commission_id);
      return [item,revision,job?.status,job?.run_id];
    }));
    if(signature===lastReviews)return;
    const alert=el("review-alert"),host=el("review-list"), known=new Set();
    for(const details of host.querySelectorAll("details[open]"))known.add(details.dataset.id);
    const newReview=open.length&&alert.hidden;
    lastReviews=signature;alert.hidden=!open.length;host.replaceChildren();
    el("review-heading").textContent=open.length+" preview"+(open.length===1?"":"s")+" for review";
    if(!open.length)alert.open=false;
    if(!open.length)return;
    function entry(item) {
      const box=make("article",null,"review-item"),title=make("h3",item.title||"Presentation preview");
      const actions=make("div",null,"review-actions");
      const preview=link(reviewAsset(item),item.presentation_format==="scroll-story"?"Open scroll presentation":"Open preview");preview.className="review-primary";
      actions.append(preview);
      const video=reviewAsset(item,true);if(video)actions.append(link(video,"Watch MP4"));
      if(Number.isSafeInteger(item.attention_id)&&item.attention_id>0){
        actions.append(link(inboxItemPath(item.attention_id),"View in Owner inbox"));
      }
      if(reviewId.test(item.request_id||"")){
        const revise=make("button","Request changes","text-button");revise.type="button";
        revise.onclick=()=>openReviewDraft(item);actions.append(revise);
      }
      box.append(title,actions);
      const revision=latest.get(item.request_id);
      if(revision){
        const commission=commissions.get(revision.commission_id);
        const failed=["failed","error","blocked"].includes(revision.status)||commission?.status==="failed";
        const text=failed?"This revision stopped. You can request changes again.":revision.replacement?"The revised draft is ready.":
          commission?.status==="launched"||revision.status==="in_progress"?"Revision in progress.":"Changes requested. Waiting for a desk.";
        const status=make("p",text,"review-status small");
        const job=runLink(commission?.run_id,"View campaign progress");if(job)status.append(" ",job);
        box.append(status);
      }
      if(item.caption){
        const detail=make("details"),id="caption-"+item.request_id;
        detail.dataset.id=id;detail.open=known.has(id);
        detail.append(make("summary",item.profile?"Draft caption for "+item.profile:"Draft caption"),make("p",item.caption,"body"));
        box.append(detail);
      }
      return box;
    }
    for(const item of open)host.append(entry(item));
    if(newReview)message("announcement","A presentation is ready for your review.");
  }
  function deskLink(id,label,desks) {
    const desk=desks.find(d=>d.id===id);
    return desk?link("/personas/?desk="+encodeURIComponent(id),label||desk.name||id):null;
  }
  function runLink(id,label="Campaign receipt") {
    return typeof id==="string"&&/^[a-f0-9]{32}$/.test(id)?link("/?run="+id+"#runs",label):null;
  }
  function outreachLink(id,label="Prepare outreach",setId) {
    const valid=value=>typeof value==="string"&&/^[a-f0-9]{32}$/.test(value);
    if(!valid(id)||(setId!=null&&!valid(setId)))return null;
    const a=link("/outreach/?run="+id+(setId?"&set="+setId:""),label);
    a.title=setId?"Review this local draft set. Nothing was sent.":"Prepare a local draft for review. Nothing is sent.";
    return a;
  }
  const investigating=c=>c.presentation_format==="investigation"&&c.status!=="withheld";
  const active=c=>["queued","launching","running","launched"].includes(c.status);
  const settled=c=>["answered","unresolved"].includes(c.status);
  function releasedEpisode(run,editorial){
    const latest=editorial.find(r=>r.run_id===run?.id);
    return run?.mode==="openai"&&run.status==="done"&&latest?.status==="complete"&&latest.decision==="release";
  }
  function receiptLinks(row,label) {
    if(!investigating(row))return [runLink(row.run_id,label)];
    const links=[runLink(row.run_id,settled(row)?"View answer":active(row)?"View progress":"View run")];
    if(row.status==="answered"&&row.mode==="openai")links.push(outreachLink(row.run_id));
    return links;
  }
  function researchProgress(host,row){
    const {done,total}=row.progress||{};
    if(!active(row)||!Number.isInteger(done)||!Number.isInteger(total)||total<=0||done<0||done>total)return;
    const bar=make("progress");bar.max=total;bar.value=done;
    bar.setAttribute("aria-label","Research assignments completed");
    bar.setAttribute("aria-valuetext",done+" of "+total);
    bar.title=done+" of "+total+" research assignments complete";
    host.append(bar);
  }
  function showActivity(open){
    const button=el("activity-toggle");
    el("workspace").classList.toggle("show-activity",open);
    button.setAttribute("aria-expanded",String(open));
    button.textContent=open?"Chat":"Activity";
  }
  function jumpToMessage(key){
    const node=chatNodes.get(key)?.node;
    if(!node)return;
    showActivity(false);
    const thread=el("thread");
    thread.scrollTop+=node.getBoundingClientRect().top-thread.getBoundingClientRect().top-16;
    node.tabIndex=-1;node.focus({preventScroll:true});
    updateLatest();
  }
  function activityRow(row){
    const box=make("article",null,"entry");
    const key=row.request_id+"/manager";
    const title=row.topic||row.desk_name||"Research";
    let lead;
    if(investigating(row)&&chatNodes.has(key)){
      lead=make("button",title,"jump");lead.type="button";
      lead.onclick=()=>jumpToMessage(key);
      lead.title="Show in conversation";
    }else lead=runLink(row.run_id,title)||make("strong",title);
    lead.classList.add("summary-text");
    box.append(lead);
    const status=row.progress?.stage||capital(row.status);
    box.append(make("p",[row.desk_name,status].filter(Boolean).join(" · "),"small"));
    researchProgress(box,row);
    if(investigating(row))attachLinks(box,receiptLinks(row));
    else if(row.status==="released")attachLinks(box,[outreachLink(row.run_id)]);
    return box;
  }
  function drawActivity(data,commissions){
    const open=data.standup?.counts?.open_attention;
    const working=commissions.filter(active);
    const known=new Set(working.map(c=>c.run_id).filter(Boolean));
    for(const run of rows(data.standup?.active)){
      if(!run.id||known.has(run.id)||run.status==="withheld")continue;
      working.push({...run,run_id:run.id});
    }
    const results=commissions.filter(c=>investigating(c)&&!active(c));
    for(const run of rows(data.standup?.campaigns)){
      if(!run.id||run.mode!=="openai"||results.some(r=>r.run_id===run.id))continue;
      if(investigating(run)&&settled(run))results.push({...run,run_id:run.id});
      else if(releasedEpisode(run,rows(data.standup?.editorial)))results.push({...run,run_id:run.id,status:"released"});
    }
    const recent=results.sort((a,b)=>Date.parse(b.updated_at)-Date.parse(a.updated_at)).slice(0,3);
    activeCount=working.length;
    const signature=JSON.stringify([open,working,recent,connectionIssue,
      [...working,...recent].map(c=>chatNodes.has(c.request_id+"/manager"))]);
    if(signature===lastActivity)return;
    lastActivity=signature;
    const hasItems=Number.isSafeInteger(open)&&open>0;
    el("inbox-count").hidden=!hasItems;
    el("inbox-count").textContent=hasItems?String(open):"";
    el("inbox-label").textContent=hasItems?open+" open inbox item"+(open===1?"":"s"):
      open===0?"No open inbox items":"Open owner inbox";
    el("open-inbox").classList.toggle("pending",hasItems);
    const work=el("work-list"),moreOpen=work.querySelector("details")?.open;
    work.replaceChildren(...working.slice(0,3).map(activityRow));
    if(working.length>3){
      const more=make("details");more.open=Boolean(moreOpen);
      more.append(make("summary",String(working.length-3)+" more in progress"),...working.slice(3).map(activityRow));
      work.append(more);
    }
    if(!working.length)work.append(make("p",connectionIssue?"Checking activity…":"No active assignments.","empty"));
    el("results").hidden=!recent.length;
    el("result-list").replaceChildren(...recent.map(activityRow));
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
    attachLinks(host,[deskLink(row.desk_id,row.desk_name,desks),...receiptLinks(row)]);
    return host;
  }
  function chatLink(ref,desks,reviewed){
    if(ref?.kind==="desk")return deskLink(ref.id,ref.label,desks);
    if(ref?.kind==="run")return runLink(ref.id,ref.label||"Campaign receipt");
    if(ref?.kind==="contributors"){
      const id=ref.contributor_id||ref.id||"";
      if(id&&(typeof id!=="string"||!/^[a-f0-9]{32}$/.test(id)))return null;
      if(ref.contributor_id&&ref.id&&ref.contributor_id!==ref.id)return null;
      if(!["channels","ideas"].includes(ref.view))return null;
      const path="/contributors/?"+(id?"contributor="+id+"&":"")+"view="+ref.view;
      return link(path,ref.label||"Contributor desk");
    }
    if(ref?.kind==="columns"&&!ref.id){
      if(ref.contributor_id!=null&&(typeof ref.contributor_id!=="string"||!/^[a-f0-9]{32}$/.test(ref.contributor_id)))return null;
      return link("/columns/"+(ref.contributor_id?"?contributor="+ref.contributor_id:""),ref.label||"Write a column");
    }
    if(ref?.kind==="audience"&&!ref.id)return link("/audience/",ref.label||"Audience");
    if(ref?.kind==="organization"){
      if(ref.id===""&&ref.run_id==null)return link("/organization/","Open Organization");
      if(ref.id==="room"&&ref.run_id==null)return link("/organization/?view=room&member=coordinator","Open Standup");
      if(ref.id!=="studio"||ref.run_id!=null&&
          (typeof ref.run_id!=="string"||!/^[a-f0-9]{32}$/.test(ref.run_id)))return null;
      return link("/organization/?view=studio"+(ref.run_id?"&source="+ref.run_id:""),ref.label||"Open Aster’s overview");
    }
    if(ref?.kind==="pulse"&&!ref.id)return link("/#pulse",ref.label||"View studio activity");
    if(ref?.kind==="outreach"||ref?.kind==="profiles"){
      if(ref.channel!=null&&!["x","instagram","telegram","discord","reddit","developer","media","partnership"].includes(ref.channel))return null;
      const channel=ref.channel?"?channel="+ref.channel:"";
      if(ref.kind==="profiles"){
        if(ref.id||ref.run_id||ref.set_id!=null)return null;
        if(ref.contributor_id!=null){
          if(typeof ref.contributor_id!=="string"||!/^(?:new|[a-f0-9]{32})$/.test(ref.contributor_id))return null;
          return link("/profiles/?contributor="+ref.contributor_id,ref.label||"Contributor");
        }
        return link("/profiles/"+channel,ref.label||"Channel profiles");
      }
      if((ref.run_id&&ref.run_id!==ref.id)||(ref.set_id!=null&&!ref.id))return null;
      if(ref.id===""||ref.id==null)return link("/outreach/"+channel,ref.label||"Open outreach desk");
      const anchor=outreachLink(ref.id,ref.label||"Prepare outreach",ref.set_id);
      if(anchor&&ref.channel)anchor.setAttribute("href",anchor.getAttribute("href")+"&channel="+ref.channel);
      return anchor;
    }
    if(ref?.kind==="learning"&&!ref.id)return link("/learning/",ref.label||"Learning");
    if(ref?.kind==="preview"){
      const item=reviewed.get(ref.id);
      const asset=item&&reviewAsset(item);
      return asset?link(asset,ref.label||"Open preview"):null;
    }
    if(ref?.kind==="reference"&&/^https:\/\/(?:www\.)?x\.com\/[A-Za-z0-9_]{1,15}\/status\/[0-9]{8,22}$/.test(ref.id)){
      return link(ref.id,ref.label||"X reference");
    }
    if(ref?.kind==="mirror"&&ref.id==="https://vibecheck-the-last-boring-slide.vercel.app/"){
      return link(ref.id,ref.label||"Verified deck mirror");
    }
    if(ref?.kind==="inbox"){
      const button=make("button",ref.label||"Open owner inbox","text-button");button.type="button";
      button.onclick=()=>{if(signed)location.assign(inboxItemPath(ref.id));};
      return button;
    }
    return null;
  }
  function investigationRow(row,receipt){
    const block=make("section",null,"investigation");
    block.classList.toggle("warning",!active(row)&&row.status!=="answered");
    const heading=active(row)?"Investigating":row.status==="answered"?"Answer":
      row.status==="unresolved"?"Unresolved":"Investigation "+row.status;
    block.append(make("strong",[heading,row.desk_name].filter(Boolean).join(" · ")));
    if(row.detail)block.append(make("p",row.detail,"body"));
    researchProgress(block,row);
    if(receipt&&receipt!==row.detail){
      const original=make("details");
      original.append(make("summary","Original receipt"),make("p",receipt,"body"));
      block.append(original);
    }
    return block;
  }
  function chatRow(entry,commissions,desks,reviewed) {
    const item=make("article",null,entry.role==="owner"?"chat-row owner":"chat-row");
    const header=make("div",null,"byline");header.append(make("strong",entry.role==="owner"?"You":"Studio manager"));
    if(entry.created_at)header.append(make("time",when(entry.created_at)));
    const visible=commissions.filter(row=>row.status!=="withheld");
    const investigation=visible.find(row=>investigating(row)&&row.request_id===entry.request_id);
    if(entry.role==="owner"&&(entry.investigate||investigation))header.append(make("span","Investigation","review-label"));
    item.append(header);
    if(entry.status==="responding"){
      const work=make("p",null,"working"),dots=make("span",null,"dots");dots.setAttribute("aria-hidden","true");
      dots.append(make("i"),make("i"),make("i"));
      work.append(make("span",entry.workingLabel||"Manager is working…"),dots);item.append(work);
    }else if(entry.status==="queued")item.append(make("p","Queued to send after the current reply.","queue-label"));
    else if(entry.role==="manager"&&investigation)item.append(investigationRow(investigation,entry.text));
    else {
      const revision=entry.role==="owner"&&/^Revise preview \[[A-Za-z0-9_.:-]{1,128}\]:\s*/i.exec(entry.text||"");
      if(revision)header.append(make("span","Review feedback","review-label"));
      const observation=entry.role==="manager"&&rows(entry.links).some(ref=>ref?.kind==="pulse"&&ref.scope==="operations")
        &&/^(.+)\n\nLast check at ([^\n]+)\.\n([\s\S]+)$/.exec(entry.text||"");
      if(observation){
        const [,brief,stamp,readings]=observation,fold=make("details",null,"readings");
        fold.append(make("summary","Readings · "+stamp),make("p",readings,"body"));
        item.append(make("p",brief,"body"),fold);
      }else item.append(make("p",revision?entry.text.slice(revision[0].length):entry.text||"","body"));
    }
    const references=rows(entry.links).map(ref=>chatLink(ref,desks,reviewed)).filter(Boolean);
    if(entry.role==="manager")for(const receipt of visible){
      const label=visible.length>1&&receipt.desk_name?receipt.desk_name+" campaign":"Campaign receipt";
      references.push(deskLink(receipt.desk_id,receipt.desk_name,desks),...receiptLinks(receipt,label));
    }
    attachLinks(item,[...new Map(references.filter(Boolean).map(a=>[a.href||a,a])).values()]);
    if(entry.role==="manager")for(const admin of rows(entry.admin_receipts))item.append(adminReceipt(admin,desks));
    return item;
  }
  function updateLatest(){
    const host=el("thread");
    following=host.scrollHeight-host.scrollTop-host.clientHeight<24;
    const target=chatNodes.get(newResult)?.node;
    const top=target&&target.getBoundingClientRect().top-host.getBoundingClientRect().top;
    if(!target||(top>=-12&&top<host.clientHeight-48))newResult="";
    el("latest").hidden=following&&!newResult;
    el("latest").classList.toggle("new-result",Boolean(newResult));
    message("latest-label",newResult?"New result":"Latest");
    message("latest-arrow",newResult&&top<0?"↑":"↓");
  }
  function showLatest(){
    const host=el("thread");
    host.scrollTop=host.scrollHeight;
    updateLatest();
  }
  function firstVisible(host){
    const edge=host.getBoundingClientRect().top;
    for(const node of host.children){
      const rect=node.getBoundingClientRect();
      if(rect.bottom>edge)return {key:node.dataset.key,offset:rect.top-edge};
    }
    return null;
  }
  function drawChat() {
    if(!state)return;
    const host=el("thread"),anchor=following||scrollToLatest?null:firstVisible(host);
    const entries=new Map(),commissions=[...rows(state.commissions)],desks=rows(state.desks);
    const reviewed=new Map(rows(state.preview_reviews).map(item=>[item.request_id,item]));
    function add(entry,overlay=false) {
      if(!entry?.role)return;
      const key=(entry.request_id||entry.id)+"/"+entry.role, current=entries.get(key);
      if(!overlay||!current||(current.status==="responding"&&entry.status==="done"))entries.set(key,entry);
    }
    for(const entry of rows(state.conversation))add(entry);
    const held=new Set(commissions.filter(c=>c.status==="withheld").map(c=>c.id));
    for(const [id,result] of previews){
      if(rows(result.commissions).some(c=>held.has(c.id))){previews.delete(id);continue;}
      add(result.owner,true);add(result.reply,true);
      for(const row of rows(result.commissions)){
        // A status reply can already contain the run while the overview still says queued.
        const index=commissions.findIndex(c=>c.id===row.id),current=commissions[index];
        if(!current)commissions.push(row);
        else if(row.status==="withheld"||active(current)&&(!current.run_id&&row.run_id||!active(row)||
          Date.parse(row.updated_at)>Date.parse(current.updated_at)))commissions[index]=row;
      }
    }
    for(const pending of queue){
      const {id,created_at,phase,text}=pending;
      if(text)add({request_id:id,role:"owner",text,status:"done",created_at,investigate:pending.investigate},true);
      const workingLabel={sending:"Sending to Studio…",confirming:"Checking delivery…",recovering:"Restoring the message…"}[phase];
      add({request_id:id,role:"manager",created_at,status:["failed","queued"].includes(phase)?phase:"responding",
        text:phase==="failed"?pending.error:"",workingLabel},true);
    }
    for(const [key,record] of chatNodes)if(!entries.has(key)){record.node.remove();chatNodes.delete(key);}
    const ownerTimes=new Map([...entries.values()].filter(r=>r.role==="owner").map(r=>[r.request_id,r.created_at]));
    const time=entry=>{
      const stamp=ownerTimes.get(entry.request_id)||entry.created_at;
      return typeof stamp==="number"?(Math.abs(stamp)<1e11?stamp*1000:stamp):Date.parse(stamp)||0;
    };
    // Studio timestamps a follow-up when the server accepts it. Later follow-ups
    // may already have been typed, so keep the whole pending queue in send order.
    const order=new Map(queue.map((turn,i)=>[turn.id,i+1]));
    const ordered=[...entries].sort(([,a],[,b])=>(order.get(a.request_id)||0)-(order.get(b.request_id)||0)||time(a)-time(b)||
      (a.request_id===b.request_id?(a.role==="owner"?-1:1):0));
    let position=0,updatedReply=null;
    for(const [key,entry] of ordered) {
      const relevant=commissions.filter(c=>c.id===entry.commission_id||rows(entry.commission_ids).includes(c.id));
      const assets=rows(entry.links).filter(ref=>ref?.kind==="preview").map(ref=>reviewed.get(ref.id));
      const signature=JSON.stringify([entry,relevant,assets,desks.map(d=>[d.id,d.name])]);
      let record=chatNodes.get(key);
      if(!record||record.signature!==signature){
        const node=chatRow(entry,relevant,desks,reviewed);
        node.dataset.key=key;
        if(entry.role==="manager"&&entry.status==="done")updatedReply=node;
        const job=entry.role==="manager"&&relevant.find(c=>investigating(c)&&c.request_id===entry.request_id);
        if(record?.inProgress&&job&&settled(job)){
          newResult=key;message("announcement","An investigation has a new result.");
        }
        if(record){
          if(record.node.querySelector("details[open]")&&node.querySelector("details"))node.querySelector("details").open=true;
          record.node.replaceWith(node);
        }
        record={node,signature,inProgress:job&&active(job)};chatNodes.set(key,record);
      }
      if(host.children[position]!==record.node)host.insertBefore(record.node,host.children[position]||null);
      position++;
    }
    // Retry controls and queue notices change the room left for the thread.
    el("welcome").hidden=Boolean(entries.size||connectionIssue);
    drawActivity(state,commissions);
    updateComposer();
    // Hold the first visible turn steady when a result grows above it. Long new
    // answers open at the beginning, so the first line is never skipped.
    const retained=anchor&&chatNodes.get(anchor.key)?.node;
    if(retained)host.scrollTop+=retained.getBoundingClientRect().top-host.getBoundingClientRect().top-anchor.offset;
    else if(following||scrollToLatest){
      if(updatedReply&&updatedReply===host.lastElementChild&&updatedReply.offsetHeight>host.clientHeight-32){
        host.scrollTop+=updatedReply.getBoundingClientRect().top-host.getBoundingClientRect().top-16;
      }else host.scrollTop=host.scrollHeight;
    }
    scrollToLatest=false;updateLatest();
  }
  function updateComposer(){
    const pending=activeTurn(), failed=pending?.phase==="failed", waiting=Math.max(0,queue.length-1);
    const hasCapacity=signed&&queue.length<queueLimit;
    el("send").disabled=!hasCapacity||!el("prompt").value.trim();
    el("investigate").disabled=el("send").disabled||Boolean(reviewDraft);
    el("standup-shortcut").disabled=!hasCapacity;
    el("recovery").hidden=!failed;el("retry-message").hidden=!pending?.text;
    const queued=waiting>0?`${waiting} follow-up${waiting===1?"":"s"} queued.`:"";
    let detail=connectionIssue;
    if(failed)detail=pending.text?"Retry or dismiss the unsent message to continue.":"Dismiss the missing receipt to continue.";
    else if(queue.length>=queueLimit)detail="The send queue is full. Keep typing while the manager catches up.";
    else if(pending?.phase==="confirming")detail="Checking whether Studio received your message.";
    message("chat-status",[detail,queued].filter(Boolean).join(" "),Boolean(connectionIssue||failed));
    const replying=pending||rows(state?.conversation).some(r=>r.role==="manager"&&r.status==="responding");
    const status=connectionIssue?connectionIssue.startsWith("Loading")?"Connecting":"Reconnecting":
      failed?"Delivery failed":replying?"Replying":activeCount?activeCount+" in progress":"Ready";
    message("manager-status",status);
    el("manager-status").dataset.tone=failed||connectionIssue?"warn":replying||activeCount?"busy":"ready";
  }
  function drawDesks(data) {
    const desks=rows(data.desks), enabled=desks.filter(d=>d.enabled&&d.mode==="openai");
    const key=JSON.stringify([enabled,data.max_assignments]);
    if(key===lastDesks)return;lastDesks=key;
    const select=el("desk"),chosen=select.value;select.replaceChildren();
    for(const desk of enabled){const opt=make("option",desk.name||desk.id);opt.value=desk.id;select.append(opt);}
    if(enabled.some(d=>d.id===chosen))select.value=chosen;
    else if(!enabled.length||el("topic").value.trim()){
      // Keep a draft unassigned if its original desk was paused from chat.
      const opt=make("option",enabled.length?"Choose another live desk":"No enabled live desk");
      opt.value="";select.prepend(opt);select.value="";
    }
    if(Number.isSafeInteger(data.max_assignments)&&data.max_assignments>0)el("count").max=String(data.max_assignments);
    actionControls("commission");
  }
  function drawReceipts(data) {
    const commissions=rows(data.commissions);
    const key=JSON.stringify([commissions,rows(data.desks).map(d=>[d.id,d.name])]);
    if(key===lastReceipts)return;lastReceipts=key;
    const box=el("receipts");box.replaceChildren();
    if(commissions.length)box.append(make("h3","Recent commissions"));
    for(const c of [...commissions].sort((a,b)=>new Date(b.created_at)-new Date(a.created_at)).slice(0,12)) {
      box.append(commissionRow(c,rows(data.desks)));
    }
  }
  function adminDestination(ref,desks) {
    if(!ref || typeof ref.href!=="string" || !ref.href.startsWith("/") || ref.href.startsWith("//"))return null;
    let url;
    try {url=new URL(ref.href,location.origin);} catch {return null;}
    if(url.origin!==location.origin||url.username||url.password)return null;
    if(url.pathname==="/attention/"&&!url.search&&!url.hash){
      const b=make("button",ref.label||"Owner inbox","text-button");b.type="button";b.onclick=openInbox;return b;
    }
    if(url.pathname==="/"&&!url.search&&url.hash==="#sources")return link("/#sources",ref.label||"Research sources");
    if(url.pathname==="/learning/"&&!url.search&&!url.hash)return link("/learning/",ref.label||"Learning lab");
    if(url.pathname==="/personas/"&&!url.hash)return deskLink(url.searchParams.get("desk"),ref.label,desks);
    if(url.pathname==="/"&&(!url.hash||url.hash==="#runs"))return runLink(url.searchParams.get("run"),ref.label||"Campaign receipt");
    return null;
  }
  function titleFor(action) {
    return rows(state?.admin?.capabilities).find(c=>c.action===action)?.title || capital(String(action || "").replaceAll("_"," "));
  }
  function adminReceipt(receipt,desks) {
    const item=make("article",null,"entry");
    item.append(make("strong",titleFor(receipt.action)||"Studio action"));
    item.append(make("p",[capital(receipt.status),when(receipt.created_at)].filter(Boolean).join(" · "),"small"));
    if(receipt.summary)item.append(make("p",receipt.summary,"body"));
    const recorded=[];
    if(typeof receipt.enabled==="boolean"){
      recorded.push(receipt.enabled?"Schedule enabled":"Schedule paused");
      if(receipt.enabled&&Number.isSafeInteger(receipt.hours))recorded.push("Every "+receipt.hours+" h");
      if(receipt.enabled&&receipt.next_due)recorded.push("Next "+when(receipt.next_due));
    }
    if(Number.isSafeInteger(receipt.item_id))recorded.push("Inbox item #"+receipt.item_id);
    if(Number.isSafeInteger(receipt.note_id))recorded.push("Note #"+receipt.note_id);
    if(typeof receipt.source_id==="string")recorded.push("Source "+receipt.source_id);
    if(recorded.length)item.append(make("p",recorded.join(" · "),"small"));
    if(receipt.action==="owner_status"&&receipt.overview){
      const {inbox,desks:roster,learning}=receipt.overview, details=make("dl",null,"receipt-data");
      if(Number.isSafeInteger(inbox?.open)&&Number.isSafeInteger(inbox?.unread))
        details.append(make("dt","Owner inbox"),make("dd",inbox.open+" open · "+inbox.unread+" unread"));
      if(Number.isSafeInteger(roster?.total)&&Number.isSafeInteger(roster?.enabled))
        details.append(make("dt","Desks"),make("dd",roster.enabled+" enabled of "+roster.total));
      if(typeof learning?.enabled==="boolean") {
        const interval=Number.isSafeInteger(learning.hours)?" · every "+learning.hours+" h":"";
        details.append(make("dt","Learning schedule"),make("dd",learning.enabled?"Enabled"+interval:"Paused"));
      }
      if(details.childElementCount)item.append(details);
    }
    attachLinks(item,rows(receipt.links).map(r=>adminDestination(r,desks)));
    return item;
  }
  function adminCapability() {
    return rows(state?.admin?.capabilities).find(c=>c.action===el("admin-action").value);
  }
  const argumentLabels={desk_id:"Desk",sponsor_desk_id:"Sponsoring desk",enabled:"Scheduled checks enabled",
    hours:"Hours between checks",next_check_in_hours:"Hours until the next check",mode:"Mode",voice:"Editorial voice",
    beat:"Coverage beat",repo:"Repository",syscoin_value:"How this helps Syscoin readers",source_ids:"Public source IDs",
    body:"Note or question",interest:"Research interest",topic:"Topic",run_id:"Campaign ID",category:"Category"};
  function adminFields() {
    const cap=adminCapability(), host=el("admin-inputs");
    host.replaceChildren();el("admin-description").textContent=cap?.description||"";
    actions.admin.normal=cap?.mutates===false?"Read status":"Run action";
    if(!cap)return;
    const schema=cap.arguments||{}, required=new Set(rows(schema.required));
    for(const [name,field] of Object.entries(schema.properties||{})) {
      const label=make("label",(field.title||argumentLabels[name]||capital(name.replaceAll("_"," ")))+(required.has(name)?"":" (optional)"));
      const domId="admin-field-"+name;label.htmlFor=domId;
      const deskField=["desk_id","sponsor_desk_id"].includes(name);
      let input;
      if(deskField||Array.isArray(field.enum)||field.type==="boolean") {
        input=make("select");const empty=make("option",required.has(name)?"Choose a value":"Leave unspecified");empty.value="";input.append(empty);
        const options=deskField?rows(state.desks).map(d=>[d.id,d.name||d.id]):
          rows(field.enum || [true,false]).filter(v=>v!=="").map(v=>[String(v),typeof v==="boolean"?(v?"Yes":"No"):v==="openai"?"Live":v==="demo"?"Local demo":capital(String(v).replaceAll("_"," "))]);
        for(const [value,text] of options){const option=make("option",text);option.value=value;input.append(option);}
      } else if(field.type==="array"||["beat","voice","body","syscoin_value","interest","summary","excerpt"].includes(name)){
        input=make("textarea");input.rows=name==="excerpt"?6:field.type==="array"?2:3;
        if(field.type==="array")input.placeholder="One source ID per line";
      } else {
        input=make("input");input.type=field.type==="integer"?"number":name==="url"||field.format==="uri"?"url":"text";
        if(field.type==="integer")input.step="1";
      }
      input.id=domId;input.name=name;input.required=required.has(name)&&!(field.type==="string"&&field.minLength===0);input.autocomplete="off";
      if(Number.isInteger(field.minLength))input.minLength=field.minLength;
      if(Number.isInteger(field.maxLength))input.maxLength=field.maxLength;
      if(Number.isFinite(field.minimum))input.min=String(field.minimum);
      if(Number.isFinite(field.maximum))input.max=String(field.maximum);
      host.append(label,input);
      const sources=rows(state.admin?.sources);
      if(name==="source_ids"&&sources.length){
        const lookup=make("div",null,"actions source-lookup"), chooser=make("select");
        chooser.setAttribute("aria-label","Find a public source by title");
        for(const src of sources){
          if(typeof src.id!=="string")continue;
          const opt=make("option",(src.title||src.id)+" · "+src.id);opt.value=src.id;chooser.append(opt);
        }
        const add=make("button","Add source","secondary");add.type="button";
        add.onclick=()=>{
          const ids=input.value.split(/[\n,]+/).map(v=>v.trim()).filter(Boolean);
          if(chooser.value&&!ids.includes(chooser.value))ids.push(chooser.value);
          input.value=ids.join("\n");
        };
        lookup.append(chooser,add);host.append(lookup);
      }
      if(typeof field.description==="string"&&field.description){
        const hint=make("p",field.description,"small");hint.id=domId+"-hint";input.setAttribute("aria-describedby",hint.id);host.append(hint);
      }
    }
  }
  function adminPayload() {
    const cap=adminCapability();
    if(!cap)throw Error("Choose an available studio action.");
    const args={}, schema=cap.arguments||{}, required=new Set(rows(schema.required));
    for(const [name,field] of Object.entries(schema.properties||{})){
      const input=el("admin-field-"+name), raw=input.value.trim();
      if(!raw){
        if(required.has(name)){
          if(field.type==="string"&&field.minLength===0)args[name]="";
          else throw Error("Complete the required action settings.");
        }
        continue;
      }
      if(field.type==="boolean")args[name]=raw==="true";
      else if(field.type==="integer")args[name]=Number(raw);
      else if(field.type==="array"){
        args[name]=raw.split(/[\n,]+/).map(v=>v.trim()).filter(Boolean);
        if(field.uniqueItems&&new Set(args[name]).size!==args[name].length)throw Error("Each source ID must appear only once.");
        if(Number.isInteger(field.maxItems)&&args[name].length>field.maxItems)throw Error("Use at most "+field.maxItems+" source IDs.");
        if(Number.isInteger(field.minItems)&&args[name].length<field.minItems)throw Error("Choose at least "+field.minItems+" source IDs.");
      }else args[name]=raw;
    }
    return {action:cap.action,arguments:args};
  }
  function drawAdmin(data) {
    const caps=rows(data.admin?.capabilities), history=rows(data.admin?.history);
    el("tool-view").querySelector('[value="admin-panel"]').disabled=!caps.length&&!history.length;
    const signature=JSON.stringify([caps,rows(data.desks).map(d=>[d.id,d.name]),rows(data.admin?.sources)]);
    if(signature!==lastCapabilities&&!attempts.has("admin")){
      lastCapabilities=signature;const chooser=el("admin-action"),selected=chooser.value;
      const previous=Object.fromEntries([...el("admin-inputs").querySelectorAll("[name]")].map(input=>[input.name,input.value]));
      chooser.replaceChildren();const first=make("option","Choose an action");first.value="";chooser.append(first);
      for(const c of caps){const opt=make("option",c.title||c.action);opt.value=c.action;chooser.append(opt);}
      if(caps.some(c=>c.action===selected))chooser.value=selected;
      adminFields();
      if(chooser.value===selected)for(const input of el("admin-inputs").querySelectorAll("[name]")){
        if(Object.hasOwn(previous,input.name))input.value=previous[input.name];
      }
    }
    const key=JSON.stringify([history,caps.map(c=>[c.action,c.title]),rows(data.desks).map(d=>[d.id,d.name])]);
    if(key!==lastAdminHistory){
      lastAdminHistory=key;const box=el("admin-history");box.replaceChildren();
      box.append(make("h3","Recent admin receipts"));
      if(!history.length)box.append(make("p","No recorded admin action yet.","empty"));
      for(const receipt of [...history].sort((a,b)=>new Date(b.created_at)-new Date(a.created_at)).slice(0,12))box.append(adminReceipt(receipt,rows(data.desks)));
    }
    actionControls("admin");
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
    el("standup-window").textContent=[when(report.since),when(report.until)].filter(Boolean).join(" – ");
    const key=JSON.stringify([{...report,since:null,until:null},desks.map(d=>[d.id,d.name])]);
    if(key===lastStandup)return;lastStandup=key;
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
        if(releasedEpisode(campaignById.get(id),editorial))links.push(outreachLink(id));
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
    updateBilling();
    for(const [kind,attempt] of attempts) {
      if(attempt.busy)continue;
      const confirmed=(kind==="admin"?rows(data.admin?.history):rows(data.commissions))
        .some(r=>r.request_id===attempt.payload.request_id&&(kind!=="admin"||r.status==="done"));
      if(confirmed){
        attempts.delete(kind);actionControls(kind);
        if(kind==="admin")adminFields();else el("topic").value="";
        message(actions[kind].status,"Saved receipt loaded.");
      }
    }
    for(const r of rows(data.conversation))if(r.role==="manager"){
      const pending=activeTurn();
      if(r.status==="done"){
        previews.delete(r.request_id);
        if(pending?.id===r.request_id)finishTurn(pending,true);
      }else if(r.status==="responding"&&pending?.id===r.request_id){
        markSaved(pending);
      }
    }
    drawDesks(data);drawChat();drawReviews(data);drawReceipts(data);drawAdmin(data);selectView();
  }
  function finishTurn(pending,inOverview=false){
    if(activeTurn()!==pending)return;
    queue.shift();storeQueue();
    if(!inOverview&&!queue.length)lastRefresh=0;
    message("announcement","Manager replied.");schedule(0);
  }
  function selectView(){
    const chooser=el("tool-view");
    if(chooser.selectedOptions[0]?.disabled)chooser.selectedIndex=0;
    for(const id of ["standup","commission","admin-panel"])el(id).hidden=id!==chooser.value;
    if(state&&el("tools").open&&chooser.value==="standup")drawStandup(state);
  }
  function schedule(ms){
    // A slower refresh must never postpone an already scheduled queue handoff.
    const due=Date.now()+ms;
    if(timer&&nextPoll<=due)return;
    clearTimeout(timer);nextPoll=due;timer=setTimeout(poll,ms);
  }
  function markSaved(pending){
    pending.phase="responding";
    if(pending.saved)return;
    pending.saved=true;pending.text=undefined;storeQueue();
  }
  function receipt(pending,result){
    const id=pending.id;
    if(result?.reply?.request_id!==id||result?.owner?.request_id!==id||!["done","responding"].includes(result.reply.status))return false;
    const alreadySaved=rows(state?.conversation).some(r=>r.request_id===id&&r.role==="manager"&&r.status==="done");
    if(!alreadySaved){
      previews.set(id,result);
      if(previews.size>40)previews.delete(previews.keys().next().value);
    }
    if(result.reply.status==="done"||alreadySaved)finishTurn(pending,alreadySaved);
    else markSaved(pending);
    drawChat();return true;
  }
  async function recover(owner){
    const pending=activeTurn();
    if(!pending||pending.phase==="failed")return;
    if(pending.phase==="queued"){postMessage(pending);return;}
    if(checking)return;
    const saved=rows(state?.conversation).find(row=>row.role==="manager"&&row.request_id===pending.id);
    if(saved?.status==="done"){finishTurn(pending,true);drawChat();return;}
    checking=true;
    try{
      const exact=await api("/requests/message/"+encodeURIComponent(pending.id),undefined,owner);
      if(owner!==epoch||activeTurn()!==pending)return;
      if(exact.result)receipt(pending,exact.result);
    }catch(e){
      if(owner!==epoch||activeTurn()!==pending||e.status!==404||pending.busy||saved)return;
      if(!["confirming","recovering"].includes(pending.phase))return;
      if(pending.text&&!pending.saved&&pending.replays<1){pending.replays++;postMessage(pending);}
      else failTurn(pending,pending.text?"Studio could not confirm delivery of this message.":"Studio has no saved receipt for the previous message.");
    }finally{
      if(owner===epoch)checking=false;
    }
  }
  function failTurn(pending,detail){
    pending.phase="failed";pending.error=detail;storeQueue();message("announcement",detail);drawChat();
  }
  async function refresh(focus=false) {
    if(!signed||syncing)return;const owner=epoch;syncing=true;lastRefresh=Date.now();
    try{
      const data=await api("",undefined,owner);
      if(owner!==epoch)return;
      connectionIssue="";render(data);message("gate-status");
      if(focus){message("standup-status","Standup updated.");el("standup-title").focus();}
    }catch(e){
      if(owner!==epoch)return;
      connectionIssue="Connection interrupted. Reconnecting…";updateComposer();
    }finally{if(owner===epoch){syncing=false;if(lastRefresh===0)schedule(0);}}
  }
  async function enterWorkspace(){
    signed=true;pairing=null;el("unlock").disabled=true;el("pairing").hidden=true;
    if(!state){
      queue=restoreQueue();storeQueue();connectionIssue="Loading conversation…";
      render({conversation:[],commissions:[],desks:[]});
    }
    refresh();schedule(0);
  }
  async function session(owner,fragment=null){
    const result=await api("/session",fragment?{}:undefined,owner);
    if(owner!==epoch)return;
    if(result.authenticated){
      await enterWorkspace();
    }else {
      if(!pairingBusy)el("unlock").disabled=!result.can_unlock;
      pairing=result.unlock_code;el("pairing").hidden=!pairing;
      el("pair-command").textContent=pairing?"python3 -m studio.local_session approve "+pairing:"";
      if(!result.can_unlock&&pairing)el("pairing").open=true;
    }
  }
  async function poll(){
    timer=0;
    const owner=epoch;
    if(signed){
      const busy=activeCount>0||rows(state?.conversation).some(r=>r.status==="responding");
      if(Date.now()-lastRefresh>=(busy?4000:9000))refresh();
      recover(owner);
      schedule(activeTurn()&&activeTurn().phase!=="failed"?900:busy?4000:6000);
      return;
    }
    try{if(!pairingBusy)await session(owner);}
    catch{if(owner===epoch)message("gate-status","Could not reach the local Studio. Reconnecting…",true);}
    if(owner===epoch)schedule(signed?0:1800);
  }
  async function postMessage(pending){
    if(!signed||activeTurn()!==pending||pending.busy||!pending.text)return;
    const owner=epoch;pending.busy=true;pending.phase="sending";storeQueue();drawChat();schedule(250);
    try{
      const body={text:pending.text,request_id:pending.id};
      if(pending.investigate)body.investigate=true;
      const result=await api("/message",body,owner);
      if(owner!==epoch||activeTurn()!==pending)return;
      if(!receipt(pending,result))throw Error("Unconfirmed delivery.");
    }catch(e){
      if(owner!==epoch||activeTurn()!==pending||pending.saved)return;
      if(e.status>=400&&e.status<500&&![408,429].includes(e.status))failTurn(pending,e.message);
      else{pending.phase="confirming";storeQueue();drawChat();}
    }finally{
      if(owner===epoch){pending.busy=false;schedule(200);}
    }
  }
  function sendChat(text,fromComposer,investigate=false){
    const content=text.trim();
    if(!state||!signed||!content||queue.length>=queueLimit||investigate&&reviewDraft)return;
    const prefix=fromComposer&&reviewDraft?reviewPrefix(reviewDraft.id):"";
    if(content.length>(prefix?feedbackLimit:messageLimit)){message("chat-status",`Use at most ${prefix?feedbackLimit:messageLimit} characters.`,true);return;}
    const pending={id:crypto.randomUUID(),text:prefix+content,created_at:new Date().toISOString(),phase:"queued",replays:0,investigate};
    queue.push(pending);storeQueue();
    if(fromComposer){el("prompt").value="";reviewDraft=null;updateReviewDraft();el("prompt").focus({preventScroll:true});}
    scrollToLatest=true;drawChat();
    message("announcement",queue.length===1?"Sending your message.":"Follow-up queued.");
    if(queue.length===1)postMessage(pending);
  }
  function actionControls(kind) {
    const action=actions[kind], attempt=attempts.get(kind);
    for(const id of action.fields)el(id).disabled=Boolean(attempt);
    el(action.submit).disabled=Boolean(attempt?.busy)||(kind==="commission"&&!el("desk").value)||(kind==="admin"&&!el("admin-action").value);
    el(action.submit).textContent=attempt&&!attempt.busy?action.retry:action.normal;
    el(action.cancel).hidden=!attempt||attempt.busy;
  }
  async function submit(kind) {
    const action=actions[kind],owner=epoch;if(!signed||!state)return;
    let attempt=attempts.get(kind);
    if(attempt?.busy)return;
    if(!attempt){
      let payload;
      try{
        if(kind==="admin")payload=adminPayload();
        else payload={desk_id:el("desk").value,topic:el("topic").value.trim(),count:Number(el("count").value),mode:"openai"};
      }catch(error){message(action.status,error.message,true);return;}
      if(kind==="commission"&&!payload.topic){message(action.status,"Enter a question first.",true);return;}
      attempt={payload:{...payload,request_id:crypto.randomUUID()},busy:false};attempts.set(kind,attempt);
    }
    attempt.busy=true;actionControls(kind);
    message(action.status,kind==="admin"?"Running the local action…":"Recording your commission…");
    try {
      const result=await api("/"+kind,attempt.payload,owner);
      if(owner!==epoch)return;
      attempts.delete(kind);actionControls(kind);
      if(kind==="admin"){
        adminFields();lastAdminHistory="";
        el("admin-history").prepend(adminReceipt(result,rows(state.desks)));
        message(action.status,result.summary||"Action receipt recorded.");
      }else{
        el("topic").value="";message(action.status,"Commission recorded"+(result.desk_name?" for "+result.desk_name:"")+".");
      }
      lastRefresh=0;schedule(0);
    } catch(error){
      if(owner!==epoch)return;
      attempt.busy=false;
      if(error.status>=400&&error.status<500){attempts.delete(kind);message(action.status,error.message,true);}
      else message(action.status,"The receipt could not be confirmed. Retry with the same request.",true);
      actionControls(kind);
    }
  }
  async function activate(){
    const fragment=location.hash.slice(1);
    if(fragment)history.replaceState(null,"",location.pathname+location.search);
    lock("",Boolean(fragment));const owner=epoch;
    try{
      if(fragment){token=decodeURIComponent(fragment);if(!token||token.length>256)throw Error("Invalid owner link.");}
      await session(owner,fragment);
    }catch(e){
      if(owner!==epoch)return;
      token="";message("gate-status","Could not open this session. You can unlock it on this Mac.",true);
    }
    if(owner===epoch)schedule(signed?0:1200);
  }
  async function unlock(){
    if(pairingBusy||!pairing)return;
    const owner=epoch;pairingBusy=true;el("unlock").disabled=true;message("gate-status","Approve the pairing request on your Mac.");
    try{
      const result=await api("/unlock",{code:pairing},owner);
      if(owner!==epoch)return;
      if(result.authenticated)await enterWorkspace();
      else message("gate-status","Pairing was not approved. You can try again.");
    }catch(e){if(owner===epoch)message("gate-status",e.message||"Pairing was not approved.",true);}
    finally{if(owner===epoch){pairingBusy=false;schedule(0);}}
  }
  async function signOut(){
    const owner=epoch;
    try{await api("/logout",{},owner);if(owner!==epoch)return;lock("The manager is locked.");schedule(0);}
    catch{if(owner===epoch)message("chat-status","Lock could not be confirmed. Try Lock manager again.",true);}
  }
  el("chat-form").onsubmit=e=>{e.preventDefault();sendChat(el("prompt").value,true);};
  el("investigate").onclick=()=>sendChat(el("prompt").value,true,true);
  el("prompt").oninput=updateComposer;
  el("prompt").onkeydown=e=>{if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing&&!e.repeat){e.preventDefault();sendChat(el("prompt").value,true);}};
  el("clear-review-context").onclick=()=>{reviewDraft=null;updateReviewDraft();updateComposer();el("prompt").focus();};
  el("retry-message").onclick=()=>{const pending=activeTurn();if(pending?.text)postMessage(pending);};
  el("cancel-message").onclick=()=>{if(activeTurn()?.phase==="failed"){queue.shift();storeQueue();drawChat();schedule(0);}};
  for(const [kind,action] of Object.entries(actions)){
    el(action.form).addEventListener("submit",event=>{event.preventDefault();submit(kind);});
    el(action.cancel).addEventListener("click",()=>{attempts.delete(kind);actionControls(kind);message(action.status);});
  }
  el("desk").onchange=()=>actionControls("commission");
  el("admin-action").onchange=()=>{adminFields();actionControls("admin");message("admin-status");};
  document.querySelector(".skip").onclick=e=>{
    e.preventDefault();el("main").tabIndex=-1;el("main").focus();
  };
  el("tools").ontoggle=selectView;
  el("tool-view").onchange=selectView;el("standup-refresh").onclick=()=>refresh(true);
  el("standup-shortcut").onclick=()=>sendChat("Daily standup",false);
  el("lock").onclick=signOut;el("unlock").onclick=unlock;
  el("activity-toggle").onclick=()=>showActivity(el("activity-toggle").getAttribute("aria-expanded")!=="true");
  compact.addEventListener("change",()=>showActivity(false));
  el("latest").onclick=()=>{
    if(newResult){const key=newResult;newResult="";jumpToMessage(key);return;}
    showLatest();el("thread").focus({preventScroll:true});
  };
  el("thread").onscroll=updateLatest;
  new ResizeObserver(()=>{if(signed&&following)showLatest();}).observe(el("thread"));
  document.addEventListener("click",e=>{if(!el("more").contains(e.target))el("more").open=false;});
  document.addEventListener("keydown",e=>{
    if(e.key!=="Escape")return;
    if(el("more").open){el("more").open=false;el("more").querySelector("summary").focus();}
    else if(compact.matches&&el("workspace").classList.contains("show-activity")){
      showActivity(false);el("activity-toggle").focus();
    }
  });
  window.addEventListener("hashchange",activate);
  window.addEventListener("pagehide",()=>lock("",false));
  window.addEventListener("pageshow",e=>{if(e.persisted)activate();});
  document.addEventListener("visibilitychange",()=>{if(!document.hidden){lastRefresh=0;schedule(0);}});
  activate();
})();
