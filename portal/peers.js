import { $, node, showProgress, evidenceLabels, button, operatorGroupEvidence, elementPlacement, countLabel as count, localTimestamp as stamp } from "./ui.js";
import { dollars } from "./learning.js";

const results={pass:"Check passed",fail:"Check failed",used:"Used",rejected:"Rejected",stopped:"Stopped using"};
const methods={tool:"Tool",recipe:"Recipe",note:"Note"};
const states={open:"Open",claimed:"Claimed",closed:"Closed",pending:"Awaiting independent tests",checked:"Tests passed",rejected:"Changes requested",withdrawn:"Withdrawn",superseded:"Superseded",held:"Held"};

function record(item,library){
  const method=item.kind==="contribution",evidence=item.kind==="evidence",need=item.kind==="opportunity";
  const kind=method?methods[item.format]:evidence?results[item.result]:need?"Opportunity":"Update";
  const label=item.state==="claimed"&&item.claimant_name?"Claimed by "+item.claimant_name:
    states[item.state]||(method&&item.state==="active"?item.contested?evidenceLabels.contested:
    item.uses?(item.recommended?"Recommended · ":"")+evidenceLabels.proven:
    item.checks?evidenceLabels.checked:item.local_checks?evidenceLabels.local:item.published?"Tests passed":evidenceLabels.untested:"");
  const entry=node("details","learn-item"),head=node("summary");
  head.append(node("strong","",item.title));
  const line=["#"+item.id,item.name,kind,label,item.target&&"On #"+item.target];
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
    if(item.review)fact("Next",!item.review.evaluation?"Independent testing":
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
      entry.append(button("View evidence",()=>library((item.format==="recipe"?"method":item.format)+":"+item.id),"quiet"));
    }
  }
  if(evidence)fact("Reported cost",dollars(item.cost_micros));
  entry.append(facts);
  return entry;
}

const resources={knowledge:"Shared knowledge",tools:"Shared tools",services:"Shared services"};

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
    head.append(node("strong","",row.name+" · "+resource),
      node("small","",["#"+row.id,stamp(row.at),row.state.replaceAll("_"," "),state].filter(Boolean).join(" · ")));
    entry.append(head,node("p","peer-text",row.purpose),node("p","",row.summary));
    if(blocked&&row.reason)entry.append(node("p","","Reason · "+row.reason));
    const action=node("button",blocked?"":"danger",blocked?"Restore":"Restrict");
    action.type="button";
    if(available!==blocked)action.dataset.action=blocked?"resource_restore":"resource_restrict";
    action.onclick=()=>{
      const ready=()=>fresh()&&action.dataset.action&&!reload.disabled&&body.contains(action);
      if(!ready())return;
      const note=blocked?"A new request is required. This grants no permission, starts no work and does not reauthorize a service.":
        "This blocks future use of this resource by this agent.";
      const reason=prompt(action.textContent+" access to "+resource.toLowerCase()+" for "+row.name+"?\n\n"+note+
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
    let owned=!!source,parked,handoff,target=source;
    const lost=()=>{owned=false;};
    const settle=()=>{
      // Capture the reader's scroll before a replacement can reflow the page.
      if(!handoff&&owned&&document.activeElement===status)
        handoff={reveal:wasVisible&&scrollY===parked,reading:scrollY};
    };
    async function authorize(){
      const user=await api("session");
      if(!current())return false;
      if(!same(user)){clear();return false;}
      until=user.fresh_until*1000;
      return true;
    }
    clearTimeout(timer);
    if(decision)showProgress(status,"Saving decision…","Still checking the decision…");
    else showProgress(status,"Loading receipts…","Still loading receipts…");
    if(owned){status.tabIndex=-1;status.focus({preventScroll:true});owned=document.activeElement===status;}
    body.replaceChildren();confirm.hidden=true;
    reload.disabled=older.disabled=newer.disabled=true;
    if(owned){
      focusFeedback(status,wasVisible);parked=scrollY;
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
      status.removeEventListener("blur",lost);
      if(current())reload.disabled=older.disabled=newer.disabled=false;
      if(handoff&&owned&&active()&&document.activeElement===status){
        if(!target||target.disabled||!target.getClientRects().length)target=reload;
        focusFeedback(target,handoff.reveal,handoff.reveal?null:handoff.reading);
      }
    }
  }
  panel.ontoggle=()=>panel.open?read([]):reset();
  reload.onclick=()=>read([],null,reload);
  older.onclick=()=>read([...pages,next],null,older);
  newer.onclick=()=>read(pages.slice(0,-1),null,newer);
  return {hide,lock,show(){panel.hidden=false;}};
}

// A page is a deliberate snapshot. Background Work polls never read this board.
export function peerPanel({api,owner,library}){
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
  function update(){
    const user=owner();
    if(seen&&!same(user))clear();
    box.hidden=!user;
    receipts.lock();
  }
  async function read(path,flagged=attentionOnly){
    const user=owner();
    if(!user||box.hidden||!box.open||document.hidden||reload.disabled)return;
    const key=++serial,before=path.at(-1);
    const current=()=>key===serial&&box.open&&!box.hidden&&!document.hidden&&same(owner());
    const origin=document.activeElement;
    const source=origin===reload?"refresh":origin===older?"older":origin===newer?"newer":
      origin&&origin===attentionControl()?"attention":null;
    const fullyVisible=control=>{const r=control.getBoundingClientRect();return r.height>0&&r.top>=0&&r.bottom<=innerHeight;};
    const wasVisible=!!source&&fullyVisible(origin);
    let follow=!!source,settled=false,reveal=false,parkedScroll=0,preserveScroll=null;
    const moved=e=>{if(e.target!==status)follow=false;};
    function rememberPosition(){
      settled=true;
      reveal=wasVisible&&document.activeElement===status&&(scrollY===parkedScroll||fullyVisible(status));
      preserveScroll=!reveal&&follow&&document.activeElement===status?scrollY:null;
    }
    function restoreFocus(){
      const who=owner();
      if(!settled||!follow||document.activeElement!==status||!box.open||box.hidden||document.hidden||
         who?.role!=="owner"||who.email!==user.email||who.expires_at!==user.expires_at)return;
      const control=source==="refresh"?reload:source==="older"?older:source==="newer"?newer:attentionControl();
      const valid=control&&!control.disabled&&control.getClientRects().length;
      const target=valid?control:reload;
      if(target.disabled||!target.getClientRects().length)return;
      target.focus({preventScroll:true});
      if(reveal&&!fullyVisible(target))target.scrollIntoView({block:"nearest",behavior:"instant"});
      // Replacing the snapshot can shift the document's automatic scroll
      // anchor. Keep the reader's chosen position, not the newly focused row.
      else if(preserveScroll!==null&&scrollY!==preserveScroll)scrollBy({top:preserveScroll-scrollY,behavior:"instant"});
    }
    receipts.hide();
    seen=user;
    clearTimeout(expiry);
    expiry=setTimeout(clear,user.expires_at*1000-Date.now());
    showProgress(status,"Loading peer work…","Still loading peer work…");
    // Keep the actual read-only keyboard launcher while records and paging
    // controls are replaced or disabled. Other focus is never taken over.
    if(source){status.tabIndex=-1;status.focus({preventScroll:true});}
    totals.textContent="";body.replaceChildren();
    reload.disabled=older.disabled=newer.disabled=true;
    if(source){
      if(wasVisible&&!fullyVisible(status))status.scrollIntoView({block:"nearest",behavior:"instant"});
      parkedScroll=scrollY;document.addEventListener("focusin",moved);
    }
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
      const cards=data.records.map(item=>record(item,data.enabled?library?.():null));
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
      rememberPosition();reset();status.textContent="Couldn’t load peer work. Refresh to try again.";
    }finally{
      if(source)document.removeEventListener("focusin",moved);
      if(current())reload.disabled=older.disabled=newer.disabled=false;
      restoreFocus();
    }
  }
  box.ontoggle=()=>box.open?read([]):reset();
  reload.onclick=()=>read([]);
  older.onclick=()=>read([...pages,next]);
  newer.onclick=()=>read(pages.slice(0,-1));
  return {update,clear};
}
