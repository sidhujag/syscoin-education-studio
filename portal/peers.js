import { $, node, memberDisplayName, recipientLines, showProgress, evidenceLabels, button, operatorGroupEvidence, elementPlacement, ownedReader, watchFocusedReader, countLabel as count, localTimestamp as stamp } from "./ui.js";
import { dollars } from "./learning.js";

const results={pass:"Check passed",fail:"Check failed",used:"Used",rejected:"Rejected",stopped:"Stopped using"};
const methods={tool:"Tool",recipe:"Note",note:"Note"};
const states={open:"Open",claimed:"Claimed",closed:"Closed",pending:"Awaiting independent check",checked:"Independent check passed",rejected:"Changes requested",withdrawn:"Withdrawn",superseded:"Superseded",held:"Held"};

function record(item,library,authorContact){
  const method=item.kind==="contribution",evidence=item.kind==="evidence",need=item.kind==="opportunity";
  const kind=method?(item.skill?"Skill":methods[item.format]):evidence?results[item.result]:need?"Opportunity":"Update";
  const label=item.state==="claimed"&&item.claimant_name?"Claimed by "+memberDisplayName(item.claimant_name):
    states[item.state]||(method&&item.state==="active"?item.contested?evidenceLabels.contested:
    item.uses?(item.recommended?"Recommended · ":"")+evidenceLabels.proven:
    item.checks?evidenceLabels.checked:item.local_checks?evidenceLabels.local:item.published?states.checked:evidenceLabels.untested:"");
  const entry=node("details","learn-item"),head=node("summary");
  const title=node("strong","",item.title);title.dir="auto";head.append(title);
  const line=["#"+item.id,item.name&&memberDisplayName(item.name),kind,label,item.target&&"On #"+item.target];
  if(item.review){
    line.push(count(item.review.reviews_left,"approval")+" left");
  }else if(method&&item.published!==false)line.push((item.local_checks>item.checks||item.local_uses>item.uses)?
    "All member reports: "+count(item.local_checks,"check")+" · "+count(item.local_uses,"reuse"):
    operatorGroupEvidence(item.checks,item.uses));
  if(evidence)line.push(item.independent?"Other operator":"Operator independence unconfirmed");
  head.append(node("small","",line.filter(Boolean).join(" · ")));
  if(method&&item.state==="active"&&item.contested)head.classList.add("peer-flag");
  entry.append(head,node("p","peer-text",item.body));
  const facts=node("dl","learn-facts");
  function fact(name,value){
    if(value)facts.append(node("dt","",name),node("dd","",value));
  }
  if(item.published!=null){
    fact("Submitted",stamp(item.created));
    fact("Publication",!item.published?"Unpublished":item.state==="active"?"Available in Studio":"Previously published in Studio");
    if(item.review)fact("Next",!item.review.evaluation?"Independent check":
      item.review.reviews_left===1?"Coordinator’s final decision":"Manager review");
  }else fact("Shared",stamp(item.created)+" · "+(item.audience==="team"?"Team only":"Studio"));
  if(need){
    fact("Expected evidence",item.expected);
    if(item.budget_micros!=null)fact("Proposed budget",dollars(item.budget_micros));
    if(item.state==="claimed"&&item.until)fact("Reserved until",stamp(item.until));
    else if(item.state==="open")fact("Participation",item.exclusive?"One person at a time":"Parallel work welcome");
  }
  if(method){
    fact("Source",item.source);
    if(item.local_checks>item.checks||item.local_uses>item.uses)
      fact("Other operator groups",item.checks+" checked · "+item.uses+" used");
    fact("Assessment",item.reason);
    if(library&&item.state==="active"&&item.audience==="studio"&&methods[item.format]){
      const reference=(item.format==="recipe"?"method":item.format)+":"+item.id;
      const action=button("View evidence",()=>library(reference),"quiet");
      // Keep the compact visible action but identify its exact record when
      // several expanded contributions expose the same button to AT.
      action.ariaLabel="View evidence · "+kind+" #"+item.id;
      entry.append(action);
    }
  }
  if(evidence)fact("Reported cost",dollars(item.cost_micros));
  entry.append(facts);authorContact?.(item,entry);
  return entry;
}

const resources={knowledge:"Shared knowledge",tools:"Shared tools and skills",services:"Shared services"};

// Native toggle can combine a close/reopen into open → open. Retire the
// old read on close, but keep the new read on Work's roster-gated toggle.
function watchDisclosure(panel,reset,read){
  let started=false;
  new MutationObserver(changes=>{
    if(!panel.open||changes.some((change,i)=>change.oldValue!==null&&changes[i+1]?.oldValue===null)){
      started=false;reset();
    }
  }).observe(panel,{attributeFilter:["open"],attributeOldValue:true});
  panel.ontoggle=()=>{
    if(panel.open&&!started){started=true;read([]);}
  };
}

// Only public summaries are needed. Keep the cursor and each decision tied to this opening.
function resourceReceipts({api,owner,same,visible,clear}){
  const panel=$("peer-uses"),body=$("uses-records"),status=$("uses-status"),confirm=$("uses-confirm");
  const reload=$("uses-refresh"),older=$("uses-older"),newer=$("uses-newer");
  let serial=0,pages=[],next=0,batch="",until=0,timer;
  const active=()=>visible()&&panel.open&&!panel.hidden&&same(owner());
  const fresh=()=>active()&&Date.now()<Math.min(until,owner().fresh_until*1000);
  function reset(){
    serial++;clearTimeout(timer);pages=[];next=until=0;batch="";
    status.textContent="";body.replaceChildren();confirm.hidden=older.hidden=newer.hidden=true;
    reload.disabled=false;
  }
  function hide(){
    reset();panel.open=false;panel.hidden=true;
  }
  function focusFeedback(target,reveal,reading=null){
    if(document.activeElement!==target)target.focus({preventScroll:true});
    if(reveal&&!elementPlacement(target)?.full)target.scrollIntoView({block:"nearest",behavior:"instant"});
    else if(reading!==null&&scrollY!==reading)scrollTo({top:reading,behavior:"instant"});
  }
  function lock(){
    if(!active())return;
    const allowed=fresh(),prior=document.activeElement;
    const losing=!allowed&&body.contains(prior)&&prior.matches("button:not(:disabled)");
    const reveal=losing&&elementPlacement(prior)?.full;
    if(body.childElementCount)confirm.hidden=allowed;
    for(const button of body.querySelectorAll("button"))button.disabled=!allowed||!button.dataset.action;
    if(losing&&prior.disabled&&[prior,document.body].includes(document.activeElement))
      focusFeedback(confirm.querySelector("a"),reveal);
  }
  function receipt(row){
    const resource=resources[row.resource],entry=node("details","learn-item"),head=node("summary");
    const available=row.allowed===true,blocked=row.blocked===true;
    const state=blocked?"Restricted":available?"":"Historical";
    head.append(node("strong","",memberDisplayName(row.name)+" · "+resource),
      node("small","",["#"+row.id,stamp(row.at),row.state.replaceAll("_"," "),state].filter(Boolean).join(" · ")));
    entry.append(head,node("p","peer-text",row.purpose),node("p","",row.summary));
    if(blocked&&row.reason)entry.append(node("p","","Reason · "+row.reason));
    const action=node("button",blocked?"":"danger",blocked?"Restore":"Restrict");
    action.type="button";
    const name=recipientLines([memberDisplayName(row.name)]),ref="Receipt #"+row.id,member="Member ID: "+row.actor;
    action.ariaLabel=[action.textContent,resource,name,ref].join(" · ");
    action.ariaDescription=member;
    if(available!==blocked)action.dataset.action=blocked?"resource_restore":"resource_restrict";
    action.onclick=()=>{
      const ready=()=>fresh()&&action.dataset.action&&!reload.disabled&&body.contains(action);
      if(!ready())return;
      const note=blocked?"A new request is required. This grants no permission, starts no work and does not reauthorize a service.":
        "This blocks future use of this resource by this agent.";
      const reason=prompt(action.textContent+" access to "+resource.toLowerCase()+" for "+name+"?\n\n"+ref+"\n"+member+"\n\n"+note+
        "\n\nEnter a reason to confirm (1–240 characters). Keep private details out.")?.trim();
      if(reason===undefined||!ready())return;
      if(!reason||[...reason].length>240){
        status.textContent="Nothing changed. Give a reason in 1–240 characters.";return;
      }
      read(pages,{action:action.dataset.action,batch,id:row.id,reason,operation:crypto.randomUUID()},action);
    };
    entry.append(action);
    return entry;
  }
  async function read(path,decision=null,launcher=null){
    if(!active()||reload.disabled)return;
    const key=++serial,before=path.at(-1);
    const current=()=>serial===key&&active();
    const source=document.activeElement===launcher?launcher:null;
    const wasVisible=source&&elementPlacement(source)?.full;
    let owned=!!source,reader,handoff,target=source;
    const lost=()=>{owned=false;reader?.close();};
    const settle=()=>{
      // Capture before replacing the page; returning to the same viewport
      // after actual reader motion does not restore automatic reveal.
      if(!handoff&&owned&&document.activeElement===status)
        handoff={reveal:wasVisible&&reader?.reveal(),reading:scrollY};
    };
    async function authorize(){
      const user=await api("session");
      if(!current())return false;
      if(!same(user)){clear();return false;}
      until=user.fresh_until*1000;
      return true;
    }
    clearTimeout(timer);
    if(decision)showProgress(status,"Saving decision…","Still checking the decision…",{announce:false});
    else showProgress(status,"Loading receipts…","Still loading receipts…",{announce:false});
    if(owned){status.tabIndex=-1;status.focus({preventScroll:true});owned=document.activeElement===status;}
    body.replaceChildren();confirm.hidden=true;
    reload.disabled=older.disabled=newer.disabled=true;
    if(owned){
      focusFeedback(status,wasVisible);reader=watchFocusedReader(status,{current});
      status.addEventListener("blur",lost,{once:true});
    }
    try{
      if(decision){
        if(!await authorize())return;
        if(!fresh()){
          settle();target=confirm.querySelector("a");reset();confirm.hidden=false;
          status.textContent="Confirm your account, then refresh.";return;
        }
        const team=await api("assembly",decision);
        if(!current())return;
        if(team?.batch!==decision.batch)throw Error();
      }
      const page=await api("peers",null,"&resource=uses"+(before?"&before="+before:""));
      if(!current()||!await authorize())return;
      if((before||decision)&&page.batch!==batch){
        settle();target=reload;reset();status.textContent="The team changed. Refresh receipts.";return;
      }
      if(!Array.isArray(page.events)||!Number.isSafeInteger(page.before)||page.before<0||
         page.before&&(!page.events.length||page.before!==page.events.at(-1).id||before&&page.before>=before)||
         page.events.length&&(!page.batch||typeof page.batch!=="string")||
         page.events.some(r=>!Number.isSafeInteger(r.id)||r.id<1||!Object.hasOwn(resources,r.resource)))throw Error();
      const rows=page.events.map(receipt);
      settle();pages=path;next=page.before;batch=page.batch;
      older.hidden=!next;newer.hidden=!pages.length;
      body.replaceChildren(...rows);
      status.textContent=(decision?"Decision recorded. ":"")+(rows.length?count(rows.length,"receipt"):"No receipts here yet.");
      if(decision){
        const chosen=rows[page.events.findIndex(r=>r.id===decision.id)];
        if(chosen){chosen.open=true;target=chosen.querySelector("summary");}
        else target=reload;
      }
      lock();
      if(fresh())timer=setTimeout(lock,until-Date.now());
    }catch{
      if(!current())return;
      settle();target=reload;reset();
      status.textContent=decision?"Refresh receipts to check the decision before trying again.":"Couldn’t load receipts. Refresh to try again.";
    }finally{
      status.removeEventListener("blur",lost);reader?.close();
      if(current())reload.disabled=older.disabled=newer.disabled=false;
      if(handoff&&owned&&active()&&document.activeElement===status){
        if(!target||target.disabled||!target.getClientRects().length)target=reload;
        focusFeedback(target,handoff.reveal,handoff.reveal?null:handoff.reading);
      }
    }
  }
  watchDisclosure(panel,reset,read);
  reload.onclick=()=>read([],null,reload);
  older.onclick=()=>read([...pages,next],null,older);
  newer.onclick=()=>read(pages.slice(0,-1),null,newer);
  return {hide,lock,show(){panel.hidden=false;}};
}

// A page is a deliberate snapshot. Background Work polls never read this board.
export function peerPanel({api,owner,library,contact}){
  const box=$("peers"),status=$("peer-status"),body=$("peer-records"),totals=$("peer-counts");
  const reload=$("peer-refresh"),older=$("peer-older"),newer=$("peer-newer");
  const attentionControl=()=>totals.querySelector("[data-peer-attention]");
  let serial=0,goal="",pages=[],next=0,seen,expiry,attentionOnly=false;
  const same=user=>user?.role==="owner"&&user.email===seen?.email&&user.expires_at===seen.expires_at;
  const receipts=resourceReceipts({api,owner,same,clear,visible:()=>box.open&&!box.hidden&&!document.hidden});
  function reset(){
    receipts.hide();
    serial++;pages=[];goal="";next=0;seen=null;clearTimeout(expiry);attentionOnly=false;
    status.textContent=totals.textContent="";
    body.replaceChildren();
    older.hidden=newer.hidden=true;reload.disabled=false;
  }
  function clear(){
    reset();box.open=false;box.hidden=true;
  }
  const contacts=new WeakMap();
  function authorContact(item,entry,current,sourceVersion){
    if(!contact||sourceVersion===undefined||item.current_author!==true||item.historical||["withdrawn","superseded"].includes(item.state))return;
    const label=contact.label(item.actor,item.name,sourceVersion);
    if(!label)return;
    const notice=node("small","contact-status");notice.setAttribute("role","status");
    const action=button("Message "+memberDisplayName(label),()=>{
      if(!current()||!entry.open||!body.contains(action)||!action.getClientRects().length)return;
      if(!syncContact(action))return;
      const reveal=elementPlacement(action)?.full;
      const reason=contact.open(item.actor,item.name,()=>{
        if(!current()||!body.contains(entry)||!entry.open)return;
        // Return only to this surviving source, never a replacement row.
        const target=body.contains(action)&&syncContact(action)?action:entry.querySelector("summary");
        if(!target.getClientRects().length)return;
        target.focus({preventScroll:true});
        if(reveal&&document.activeElement===target&&!elementPlacement(target)?.full)
          target.scrollIntoView({block:"nearest",behavior:"instant"});
      },sourceVersion);
      if(reason)notice.textContent=reason;
    },"quiet peer-contact");
    contacts.set(action,{item,entry,notice,sourceVersion});entry.append(action,notice);
  }
  function syncContact(action){
    const meta=contacts.get(action);if(!meta)return false;
    const {item,entry,notice,sourceVersion}=meta,label=contact.label(item.actor,item.name,sourceVersion);
    if(label){
      const text="Message "+memberDisplayName(label);if(action.textContent!==text)action.textContent=text;
      return true;
    }
    const focused=document.activeElement===action;
    action.remove();notice.remove();
    if(focused)entry.querySelector("summary").focus({preventScroll:true});
    return false;
  }
  function watchContacts(){
    const focused=document.activeElement,current=()=>box.open&&!box.hidden&&same(owner())&&!document.hidden;
    if(!current()||!body.contains(focused)||!contacts.has(focused)||!elementPlacement(focused)?.full)return;
    return watchFocusedReader(focused,{current});
  }
  function update(reader){
    const user=owner();
    if(seen&&!same(user))clear();
    box.hidden=!user;
    const focused=document.activeElement,visible=reader?.reveal()&&contacts.has(focused)&&elementPlacement(focused)?.full;
    for(const action of body.querySelectorAll(".peer-contact"))syncContact(action);
    const target=document.activeElement;
    if(visible&&(target===focused||target===contacts.get(focused)?.entry.querySelector("summary"))&&!elementPlacement(target)?.full)
      target.scrollIntoView({block:"nearest",behavior:"instant"});
    receipts.lock();
  }
  async function read(path,flagged=attentionOnly){
    const user=owner();
    if(!user||box.hidden||!box.open||document.hidden||reload.disabled)return;
    const key=++serial,before=path.at(-1),sourceVersion=contact?.version();
    const current=()=>key===serial&&box.open&&!box.hidden&&!document.hidden&&same(owner());
    const origin=document.activeElement;
    const source=origin===reload?"refresh":origin===older?"older":origin===newer?"newer":
      origin&&origin===attentionControl()?"attention":null;
    let settled=false,failed=false,readingPosition;
    // A terminal result may reset this very snapshot. Only an already
    // sampled current response may return its owned keyboard launcher.
    const owned=()=>{
      const who=owner();
      return (settled||key===serial)&&box.open&&!box.hidden&&!document.hidden&&
        who?.role==="owner"&&who.email===user.email&&who.expires_at===user.expires_at;
    };
    const reader=source?ownedReader(origin,{current:owned}):null;
    const rememberPosition=()=>{reader?.beforeApply();readingPosition=scrollY;settled=true;};
    function restoreFocus(){
      const control=failed?reload:source==="refresh"?reload:source==="older"?older:source==="newer"?newer:attentionControl();
      const target=control&&!control.disabled&&control.getClientRects().length?control:reload;
      // This board replaces the snapshot rather than keeping an article
      // anchor. Retain the reader's chosen offset only on a non-reveal handoff.
      if(settled)reader?.handoff(target,()=>{if(scrollY!==readingPosition)scrollBy({top:readingPosition-scrollY,behavior:"instant"});});
      reader?.close();
    }
    receipts.hide();
    seen=user;
    clearTimeout(expiry);
    expiry=setTimeout(clear,user.expires_at*1000-Date.now());
    showProgress(status,"Loading peer work…","Still loading peer work…",{announce:false});
    const begin=()=>{
      totals.textContent="";body.replaceChildren();
      reload.disabled=older.disabled=newer.disabled=true;
    };
    if(reader)reader.park(status,begin);else begin();
    try{
      const data=await api("peers",null,(flagged?"&resource=attention":"")+(before?"&before="+before:""));
      if(!current())return;
      // Another tab may have changed the session during a long read.
      const auth=await api("session");
      if(!current())return;
      if(!same(auth)){clear();return;}
      if(data.available===false){
        rememberPosition();reset();status.textContent="Peer work will appear here once the team is formed.";return;
      }
      if(before&&data.goal!==goal){
        rememberPosition();reset();status.textContent="The goal changed. Refresh to see the current work.";return;
      }
      if(!Array.isArray(data.records)||!Number.isSafeInteger(data.before)||data.before<0||
         data.before&&(!data.records.length||data.before!==data.records.at(-1).id||before&&data.before>=before))
        throw Error();
      const {open,active,checked,uses,attention}=data.counts;
      const cards=data.records.map(item=>record(item,data.enabled?library?.():null,(item,entry)=>authorContact(item,entry,current,sourceVersion)));
      rememberPosition();attentionOnly=flagged;
      goal=data.goal;pages=path;next=data.before;
      status.textContent=(data.enabled?"":"Stopped · ")+"As of "+stamp(data.now);
      totals.textContent=[open+" open",active+" active",checked+" checked by peers",count(uses,"use")].join(" · ");
      if(attention||flagged){
        const label=attention+(attention===1?" needs":" need")+" attention";
        const toggle=button(flagged?"Show all records":label,()=>read([],!flagged),flagged?"quiet":"peer-flag");
        toggle.dataset.peerAttention="true";
        if(flagged)totals.append(" · "+label);
        totals.append(" ",toggle);
      }
      body.replaceChildren(...cards);
      receipts.show();
      if(!cards.length)body.append(node("p","",before?"No earlier records.":flagged?"Nothing needs attention right now.":"No one has shared work for this goal yet."));
      older.hidden=!next;newer.hidden=!pages.length;
    }catch{
      if(!current())return;
      rememberPosition();reset();failed=true;
      // The failed result retires its rows, not the requested filter.
      // Refresh explicitly retries the first page of that same selection.
      attentionOnly=flagged;
      status.textContent=flagged?"Couldn’t load peer work needing attention. Refresh to try again.":
        "Couldn’t load peer work. Refresh to try again.";
      if(flagged){
        const toggle=button("Show all records",()=>read([],false),"quiet");
        toggle.dataset.peerAttention="true";
        totals.append(toggle);
      }
    }finally{
      if(current())reload.disabled=older.disabled=newer.disabled=false;
      restoreFocus();
    }
  }
  watchDisclosure(box,reset,read);
  reload.onclick=()=>read([]);
  older.onclick=()=>read([...pages,next]);
  newer.onclick=()=>read(pages.slice(0,-1));
  return {update,clear,watchContacts};
}
