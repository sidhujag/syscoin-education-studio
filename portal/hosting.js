import { $, node, text, ownedReader, elementPlacement, restoreRetiredLauncher, watchReaderScroll, followFocus, identitySuffixes, authoredDisplayName, line, validateEmailLength } from "./ui.js";
import { peerCompute } from "./peer-compute.js";

const states={
  off:"No Meet host selected.",
  changed:"The server or calendar connection changed. Disconnect Meet and review it again.",
  waiting:"Waiting for the worker to verify the host.",
  connecting:"Checking the participant service and private audio connection.",
  busy:"Another worker is still using the host. Waiting for it to release the connection.",
  transport:"Can’t reach this host. Check the saved SSH connection and the Meet installation.",
  participant:"The local participant service did not respond. Check the API and its project.",
  audio:"The two-way audio check failed. Check the private relay and certificate.",
  calendar:"The host answered, but Calendar couldn’t verify the invitations.",
  connected:"Calendar and the two-way audio connection checked in. The meeting host controls admission.",
  stopped:"The worker released the connection."
};

const hostPrompt="Choose a Meet host";
// The operator description, native option and confirmation can collapse
// different server names to the same visible text. Resolve labels once
// per response. Selection and approval still use the original slot and proof.
function hostView(data){
  if(!data)return data;
  const rows=data.options.map(({slot:id,label})=>({id,label}));
  const marks=identitySuffixes(rows,row=>row.label,row=>row.id,{reserved:[["",hostPrompt]]});
  if(!marks.size)return data;
  return {...data,options:data.options.map(option=>({
    ...option,label:line(authoredDisplayName(option.label),marks.get(option.slot))
  }))};
}

// Reads are explicit. Approval always binds the roster or host shown on screen.
export function hostingPanel({api,visible,fresh,freshUntil,settings,coordinator,goalChanged}){
  const panel=$("hosting"), pick=$("meet-pick"), toggle=$("meet-toggle");
  let generation=0, inFlight=false, host=null, timer, setupEntry="";
  const active=()=>panel.open&&visible()&&!document.hidden;
  // Closing the panel retires its contents. The summary itself remains usable.
  const inside=el=>panel.contains(el)&&el!==panel.querySelector(":scope > summary");
  let pendingFocus;
  const selected=()=>host?.options.find(option=>option.slot===pick.value);
  const invite=$("invite-agent"), value=$("invitation-value"), invitation=$("invitation"), reveal=$("invitation-reveal"), copy=$("invitation-copy");
  const heading=$("assembly-heading"), assembly=$("assembly"), refresh=$("hosting-refresh");
  text("invitation-site",location.origin);
  let team=null, secret=null, forget, invitationFocus;
  const independent=()=>team?.independent===true||settings()?.independent===true;
  const pauseState=()=>"shared work is paused";
  const founder=()=>team?.independent===true&&team.founder_pending===true;
  const founderFields=()=>founder()?{founder:true,founder_revision:team.founder_revision}:{};
  const manualPending=()=>founder()&&team.founder_manual_expires>0;
  const validScope=()=>!founder()||Number.isSafeInteger(team.founder_revision);
  const mayInvite=()=>team?.invite===true&&validScope()&&typeof team.batch==="string"&&team.batch.length>0;
  const recent=()=>active()&&fresh()&&Date.now()<freshUntil();
  const canView=()=>recent()&&settings();
  const cpu=peerCompute({freshUntil,settings,canView,followFocus,ready:()=>!inFlight&&canView(),
    send:(fields,beforeInspect)=>{hideInvitation();return request("assembly",{batch:team.batch,...fields},beforeInspect);}});
  const say=message=>text("assembly-message",message);
  const address=$("invite-address"), suggestion=$("invite-proposal"), invitations=$("email-invitations");
  const message=$("invite-message"), send=$("email-send");
  address.oninput=()=>validateEmailLength(address);
  const invitationAction=new WeakMap(),invitationRows=new WeakMap();
  const mail=()=>team?.state==="active"&&team.batch&&Array.isArray(team.email?.invites)?team.email:null;
  const emailPending=()=>founder()&&mail()?.invites.some(i=>i.state==="pending");
  const maySend=()=>mayInvite()&&mail()?.enabled===true&&!manualPending();
  const newEmail=()=>maySend()&&!emailPending();
  const mayManual=()=>mayInvite()&&!emailPending();
  const watching=()=>team?.succession_pending||manualPending()||emailPending()||mail()?.invites.some(i=>i.state==="pending"&&["queued","sending"].includes(i.delivery));
  const ready=()=>!inFlight&&!waitingDraft&&validScope()&&mail()&&recent()&&settings();
  const date=stamp=>Number.isSafeInteger(stamp)&&stamp>0?new Date(stamp*1000).toLocaleString():"";
  function sendMail(action,fields){
    if(!ready()||(!maySend()&&action!=="email_revoke"&&action!=="email_dismiss"))return;
    hideInvitation();
    request("assembly",{action,batch:team.batch,request_id:crypto.randomUUID(),...founderFields(),...fields});
  }
  const proposalFor=(source,choice)=>source?.email?.proposals?.find(item=>String(item.id)===choice);
  function offer(){
    const selected=proposalFor(team,suggestion.value);
    $("dismiss-proposal").hidden=!selected;
    $("invite-selected-role").hidden=!selected;
    text("invite-selected-role",selected?.role||"");
    text("invite-reason",selected?.reason||"");
    return selected;
  }
  suggestion.onchange=offer;
  $("dismiss-proposal").onclick=()=>{
    const pick=offer();
    if(ready()&&pick&&confirm("Dismiss this suggestion from the coordinator? No email will be sent."))
      sendMail("email_dismiss",{proposal:pick.id});
  };
  const noteHint=$("invite-message-hint"),noteHelp=noteHint.textContent;
  function checkNote(){
    const note=message.value.trim();
    // Match the server's Unicode character count, even for emoji.
    message.setCustomValidity([...note].length>240?"Use up to 240 characters.":
      // Python isprintable() rejects separators other than ordinary space.
      /[^\p{L}\p{M}\p{N}\p{P}\p{S} ]/u.test(note)?"Use one line of printable text.":
      /[\p{C}\p{Zl}\p{Zp}<>@]|:\/\/|www\.|join1_/iu.test(note.normalize("NFKC"))?
      "Use plain text without addresses, links or codes.":"");
    const invalid=message.validity.customError;
    if(invalid)message.setAttribute("aria-invalid","true");
    else message.removeAttribute("aria-invalid");
    const hint=invalid?message.validationMessage:noteHelp;
    if(noteHint.textContent!==hint)noteHint.textContent=hint;
    send.textContent=note?"Review invitation":"Invite by email";
    return note;
  }
  message.oninput=checkNote;
  // Keep validation in the existing description. A floating browser warning
  // can cover the next action after the user corrects a long draft.
  message.oninvalid=event=>{event.preventDefault();message.focus();};
  // A passive read can put focus back on a control the reader scrolled
  // away from. Only reveal a new keyboard destination.
  let restoring;
  $("email-invite").addEventListener("focusin",({target})=>{
    if(target!==restoring&&target.matches(":focus-visible"))
      target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
  });
  // Only the invitation target survives a failed read in JS. The unsent
  // address and note stay in their original, disabled controls.
  let waitingDraft;
  function draftTarget(source,choice){
    const p=proposalFor(source,choice);
    return JSON.stringify([source?.batch,source?.founder_pending,source?.founder_revision,choice,p?.role,p?.created]);
  }
  function clearDraft(){
    waitingDraft=null;
    address.value=message.value="";
    validateEmailLength(address);
    checkNote();
  }
  $("email-invite").onsubmit=event=>{
    event.preventDefault();
    if(!ready()||!newEmail())return;
    validateEmailLength(address);
    if(!address.reportValidity())return;
    const source=team,proposal=offer(),email=address.value.trim(),note=checkNote();
    if(!email||suggestion.value&&!proposal||!message.reportValidity())return;
    if(note&&!confirm("Send this invitation to "+email+"?\n\n"+note))return;
    if(!ready()||!newEmail()||source!==team||proposal!==offer()||
       email!==address.value.trim()||note!==message.value.trim())return;
    clearDraft();
    sendMail("email_invite",{email,...(proposal?{proposal:proposal.id}:{}),...(note?{note}:{})});
  };
  function inviteIdentity(item){
    const valid=typeof item.ref==="string"&&/^[a-f0-9]{32}$/.test(item.ref)&&Number.isSafeInteger(item.revision)&&item.revision>0;
    const mask=/^.•••@.•••\.[a-z0-9-]+$/i.test(item.masked)?item.masked:"Invitation";
    return {item,id:valid?item.ref:"",mask};
  }
  const inviteLabel=({id,mask},mark)=>line(mask,mark||id.slice(0,8));
  function inviteRow(row,source,mark,prior){
    const {item,id}=row,valid=!!id,label=inviteLabel(row,mark);
    const delivery={queued:"queued",sending:"sending",sent:"sent",unknown:"delivery unconfirmed",failed:"delivery failed"};
    const terminal={revoked:"Revoked",expired:"Expired",claimed:"Claimed"};
    const pending=item.state==="pending", proof=item.stage==="proof";
    const state=pending?(proof?"Inbox verification ":"Invitation ")+
      (Object.hasOwn(delivery,item.delivery)?delivery[item.delivery]:"awaiting delivery status"):
      Object.hasOwn(terminal,item.state)?terminal[item.state]:"Refresh to check status";
    const details=[item.state==="expired"&&date(item.expires)?"Expired "+date(item.expires):state];
    // Claim and revocation each consume one revision independently of reissue.
    const final=item.state==="claimed"||item.state==="revoked";
    if(item.revision>(final?2:1))details.push(final?"Previously reissued":"Reissued");
    if(pending&&proof&&date(item.proof_expires))details.push("Verification expires "+date(item.proof_expires));
    if(pending&&date(item.expires))details.push("Invitation expires "+date(item.expires));
    const current=!founder()||team.founder_email_ref===item.ref;
    const reissue=valid&&current&&maySend()&&(pending||item.state==="expired"&&!emailPending());
    const revoke=valid&&current&&pending;
    const readOnly=valid&&Object.hasOwn(terminal,item.state)&&!reissue&&!revoke;
    const projection=readOnly?JSON.stringify([label,details]):null;
    const previous=invitationRows.get(prior);
    if(readOnly&&previous?.readOnly&&previous.ref===item.ref&&previous.revision===item.revision&&
       previous.projection===projection)return prior;
    const card=node("article"),summary=node("div"),actions=node("div","buttons");
    summary.append(node("strong","",label),node("small","",details.join(" · ")));
    card.append(summary);
    function button(action,title,question){
      const b=node("button",action==="email_revoke"?"danger":"",title);
      b.type="button";
      b.ariaLabel=title+" invitation for "+label;
      invitationAction.set(b,{ref:item.ref,revision:item.revision,action});
      b.onclick=()=>{
        if(ready()&&source===mail()&&confirm(question))
          sendMail(action,{ref:item.ref,revision:item.revision});
      };
      actions.append(b);
    }
    if(reissue)
      button("email_reissue","Reissue","Send a fresh invitation to "+label+"? Any original note stays the same. Previous invitation codes will stop working.");
    if(revoke)button("email_revoke","Revoke","Revoke the invitation for "+label+"?");
    if(actions.childElementCount)card.append(actions);
    invitationRows.set(card,{ref:item.ref,revision:item.revision,
      readOnly,projection});
    return card;
  }
  function drawInvitations(current,previous){
    const entries=(current?.invites||[]).map(inviteIdentity);
    // Keep short references unless two final labels look the same.
    const marks=identitySuffixes(entries.filter(row=>row.id),row=>row.mask,row=>row.id,
      {labels:(row,mark)=>[inviteLabel(row,mark)]});
    const prior=[...invitations.children],selection=document.getSelection();
    // A stable ordered batch can keep exactly equal terminal receipts while
    // binding every actionable row to the fresh response. Other list changes
    // continue through the existing selected-receipt reconciliation below.
    const stable=current&&previous?.batch===team.batch&&canView()&&prior.length===entries.length&&
      new Set(entries.map(row=>row.id)).size===entries.length&&
      entries.every((row,i)=>row.id&&invitationRows.get(prior[i])?.ref===row.id);
    const rows=entries.map((row,i)=>inviteRow(row,current,marks.get(row.id),stable?prior[i]:null));
    if(stable&&rows.some((row,i)=>row===prior[i])){
      rows.forEach((row,i)=>{if(row!==prior[i])prior[i].replaceWith(row);});
      return;
    }
    // Only the exact current read-only receipt may remain attached. All
    // actionable cards retain freshly bound handlers from this response.
    const selected=current&&previous?.batch===team.batch&&canView()&&document.hasFocus()&&
      selection?.rangeCount===1&&!selection.isCollapsed&&prior.find(row=>
        row.contains(selection.anchorNode)&&row.contains(selection.focusNode));
    const stamp=invitationRows.get(selected);
    if(stamp?.readOnly){
      const same=row=>invitationRows.get(row)?.ref===stamp.ref;
      const fresh=rows.filter(same),next=invitationRows.get(fresh[0]);
      if(prior.filter(same).length===1&&fresh.length===1&&next?.readOnly&&
         next.revision===stamp.revision&&selected.isEqualNode(fresh[0])){
        const at=rows.indexOf(fresh[0]);
        for(const row of prior)if(row!==selected)row.remove();
        selected.before(...rows.slice(0,at));
        selected.after(...rows.slice(at+1));
        return;
      }
    }
    invitations.replaceChildren(...rows);
  }
  function drawMail(previous,unavailable){
    const current=mail(),prior=waitingDraft?.choice??suggestion.value;
    const target=waitingDraft?.target??draftTarget(previous,prior);
    const proposals=founder()?[]:current?.proposals||[];
    $("email-joining").hidden=!current;
    $("email-invite").hidden=!newEmail();
    invite.classList.toggle("primary",founder()&&!newEmail()&&!manualPending());
    invite.textContent=manualPending()?"Replace private code":founder()?"Create a private code":
      current?"Create manual invitation":"Invite independent agent";
    $("coordinator-manual").hidden=!manualPending();
    text("coordinator-expiry",manualPending()?"Private code expires "+date(team.founder_manual_expires)+".":"");
    text("invite-note",!current||manualPending()||emailPending()?"":founder()&&mayInvite()?
      (maySend()?"The agent verifies its inbox. You can also share a private code with its operator.":
        "Email is unavailable. Give the agent’s operator a private code instead."):maySend()?
      "The agent verifies its inbox and identity. Applying grants no spending or server access.":
      mayInvite()?"Email delivery is unavailable. You can still send a manual invitation.":"Invitations are paused.");
    suggestion.replaceChildren(new Option("Invite directly",""),...proposals.map(p=>new Option(p.role,String(p.id))));
    $("invite-suggestions").hidden=!proposals.length;
    const same=target===draftTarget(team,prior);
    suggestion.value=same&&proposals.some(p=>String(p.id)===prior)?prior:"";
    if(unavailable&&recent()&&(address.value||message.value)){
      waitingDraft={choice:prior,target};
    }else{
      waitingDraft=null;
      if(!newEmail()||!same||prior!==suggestion.value)clearDraft();
    }
    offer();
    drawInvitations(current,previous);
    invitations.hidden=!invitations.childElementCount;
  }
  function lockMail(){
    if(!recent())clearDraft();
    else if(!settings()&&team&&(address.value||message.value)){
      // Keep only a reference to the reviewed target until it can be
      // checked again. The unsent values stay in the disabled form.
      const choice=suggestion.value;
      waitingDraft={choice,target:draftTarget(team,choice)};
    }
    message.disabled=address.disabled=!!waitingDraft||!newEmail()||!canView();
    send.disabled=address.disabled||inFlight;
    suggestion.disabled=inFlight||!canView()||!!waitingDraft;
    const locked=!ready();
    $("dismiss-proposal").disabled=locked;
    for(const b of invitations.querySelectorAll("button"))b.disabled=locked;
  }
  function trackInvitationFocus(restore=()=>{}){
    invitationFocus?.(false);
    return invitationFocus=captureFocus(restore);
  }
  // Ownership begins when the invitation receives focus, not just on Copy.
  invitation.addEventListener("focusin",()=>{if(secret)trackInvitationFocus();});
  function hideInvitation(explicit=false){
    const focused=invitation.contains(document.activeElement)&&(explicit||invitationFocus?.owns());
    invitationFocus?.(false);invitationFocus=null;
    clearTimeout(forget);secret=null;
    value.textContent="";value.hidden=invitation.hidden=true;
    reveal.hidden=copy.disabled=false;
    text("invitation-expiry","");
    invite.hidden=!mayManual();
    if(focused)focusOn(heading,assembly);
  }
  function secretScope(){
    return secret?.succession?team?.succession_pending&&secret.founder===team.founder_revision:
      mayManual()&&secret?.founder===founderFields().founder_revision;
  }
  function validSecret(explicit=false){
    if(secret&&recent()&&secret.batch===team?.batch&&secretScope()&&Date.now()<secret.until)return true;
    hideInvitation(explicit);
    return false;
  }
  function received(result,succession=false){
    const until=Math.min(result?.expires*1000,freshUntil());
    if(!recent()||!settings()||!Number.isSafeInteger(result?.expires)||until<=Date.now()||
       typeof result.invitation!=="string"||!result.invitation.trim())
      throw Error("Invitation unavailable.");
    secret={value:result.invitation,batch:team.batch,founder:succession?team.founder_revision:founderFields().founder_revision,succession,until};
    invite.hidden=true;
    invitation.hidden=false;
    text("invitation-expiry","Expires "+new Date(result.expires*1000).toLocaleString()+".");
    forget=setTimeout(hideInvitation,Math.max(0,until-Date.now()));
    say("");
  }
  reveal.onclick=()=>{
    if(!validSecret(true))return;
    const focused=document.activeElement===reveal;
    value.textContent=secret.value;value.hidden=false;reveal.hidden=true;
    if(focused)focusOn(copy.disabled?value:copy,invitation);
  };
  $("invitation-dismiss").onclick=()=>{hideInvitation(true);say("");};
  copy.onclick=async()=>{
    if(!validSecret(true))return;
    // Keep focus inside the invitation while Copy is disabled, so expiry
    // can hand it to the heading even before the clipboard settles.
    if(document.activeElement===copy)invitation.focus({preventScroll:true});
    const current=secret, restore=trackInvitationFocus(()=>focusOn(secret?(value.hidden?reveal:value):heading,secret?invitation:assembly));
    let settled=false;copy.disabled=true;
    try{
      await navigator.clipboard.writeText(current.value);
      if(current!==secret||!validSecret())return;
      settled=true;hideInvitation();
      say("Copied. Send the code privately with the workspace address and setup guide above.");
    }catch{
      if(current!==secret||!validSecret())return;
      settled=true;copy.disabled=false;
      say(value.hidden?"Copy unavailable. Use Reveal once, then select and copy the code manually.":
        "Copy unavailable. Copy the revealed invitation manually.");
    }finally{restore(settled);}
  };
  const goal=$("shared-goal"), save=$("shared-save"), pause=$("shared-pause"), useSaved=$("shared-reset");
  const focusedGoalAction=()=>[save,pause,useSaved].includes(document.activeElement)?document.activeElement:null;
  // The invitation action shares this Settings reader. Sample its actual
  // motion before a poll temporarily disables the focused control.
  const focusedHostingAction=()=>focusedGoalAction()||
    (document.activeElement===$("dismiss-proposal")?document.activeElement:null);
  const goalReader=watchReaderScroll({events:document,scrollEvents:window,focused:focusedHostingAction,
    position:()=>scrollY,limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight)});
  const goalLayout=()=>[innerWidth,innerHeight].join(":");
  let goalViewport;
  $("shared-work").addEventListener("focusin",()=>{
    const target=focusedGoalAction();
    // Native Tab can reveal its destination after focusin. Measure travel
    // from the visible button, keeping real gestures with goalReader.
    goalViewport=target?{target,y:elementPlacement(target)?.full?scrollY:null,layout:goalLayout(),moved:false}:null;
  });
  const sampleGoalViewport=()=>{
    if(!goalViewport||focusedGoalAction()!==goalViewport.target)return;
    const layout=goalLayout();
    // Remember same-viewport scrollbar/raw motion as well as trusted reader
    // gestures. A native resize is not a new choice of scroll position.
    if(goalViewport.y!==null&&layout===goalViewport.layout&&scrollY!==goalViewport.y)goalViewport.moved=true;
    if(goalViewport.y!==null||elementPlacement(goalViewport.target)?.full)goalViewport.y=scrollY;
    goalViewport.layout=layout;
  };
  window.addEventListener("scroll",sampleGoalViewport,{passive:true});
  window.addEventListener("resize",sampleGoalViewport,{passive:true});
  let latest=null, unavailableAt=null, settingsAccess=null, edited=null, checking=null, suspended=null;
  const goalInput=()=>{
    const raw=goal.value;
    // The server checks controls and lone surrogates before Python strip.
    // For accepted text Unicode White_Space is that trim set (including
    // NEL, not FEFF). Keep invalid drafts intact for correction or reset.
    const invalid=/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f\ud800-\udfff]/u.test(raw);
    if(invalid)return {draft:raw,invalid};
    const space=/\p{White_Space}/u;
    let first=0,last=raw.length;
    // White_Space is BMP. Scan each edge once, even on a long pasted draft.
    while(first<last&&space.test(raw[first]))first++;
    while(last>first&&space.test(raw[last-1]))last--;
    return {draft:raw.slice(first,last),invalid};
  };
  const goalDraft=()=>edited!==null&&goalInput().draft!==team?.access?.goal;
  const hasDraft=()=>Boolean(goalDraft()||checking||suspended&&(suspended.edited!==null||suspended.checking));
  function preserveGoal(){
    if(team?.access&&!founder()&&(goalDraft()||checking))
      suspended={batch:team.batch,value:goal.value,edited,
        checking:checking&&{enabled:checking.enabled,goal:checking.goal}};
  }
  // WebKit does not implicitly tab into overflowing text. Give the saved
  // overview a named local reader only while it can actually scroll.
  const overviewReader=$("shared-overview"),overviewText=overviewReader.firstElementChild;
  function fitOverviewReader(){
    const overflow=overviewReader.clientHeight&&overviewReader.scrollHeight>overviewReader.clientHeight;
    if(overflow||document.activeElement===overviewReader){
      overviewReader.setAttribute("role","region");
      overviewReader.setAttribute("aria-label","Shared work overview");
      overviewReader.tabIndex=overflow?0:-1;
    }else{
      overviewReader.setAttribute("role","paragraph");
      overviewReader.removeAttribute("aria-label");overviewReader.removeAttribute("tabindex");
    }
  }
  // The capped scrollport can keep its size when text grows. Observe the
  // stable intrinsic block as well as the outer reader.
  const overviewSize=new ResizeObserver(fitOverviewReader);
  overviewSize.observe(overviewReader);overviewSize.observe(overviewText);
  overviewReader.addEventListener("blur",()=>queueMicrotask(fitOverviewReader));
  function overview(data,received=true){
    text("meet-pause",pauseState());
    if(received&&data?.explicit===false){
      // Missing state is not a new revision. Preserve the newest known
      // revision and fence any older access snapshot until a newer one.
      if(!checking&&unavailableAt===null)text("shared-notice","");
      unavailableAt=Math.max(unavailableAt??0,latest?.revision??0);
    }else if(received&&data?.explicit===true&&(!latest||data.revision>=latest.revision)){
      if(latest&&!checking&&unavailableAt===null&&(data.revision!==latest.revision||data.enabled!==latest.enabled||data.goal!==latest.goal))
        text("shared-notice","");
      const {enabled,explicit,goal,revision}=data;
      latest={enabled,explicit,goal,revision};
      if(unavailableAt!==null&&revision>unavailableAt&&team?.access?.explicit!==false)
        unavailableAt=null;
    }
    const unavailable=unavailableAt!==null;
    const pending=team?.independent?founder():settings()?.founder_pending;
    panel.classList.toggle("first-invite",!!pending);
    $("sharing-title").textContent=pending?"Invite your first agent":"Manage work & team";
    $("jump-goal").hidden=!!pending||panel.hidden;
    $("jump-goal").textContent=latest?.goal?"Edit goal":"Set goal";
    $("jump-invite").hidden=panel.hidden;
    $("jump-invite").textContent=pending?"Invite first agent":"Invite agent";
    $("shared-state").hidden=(!latest&&!unavailable)||!!pending;
    $("first-joined").hidden=!(team?.independent&&team.founder_pending===false&&team.placed===1&&!unavailable&&latest?.explicit===true&&latest.enabled===false);
    if(!pending)text("shared-state",unavailable?"Unavailable":latest?(latest.enabled?"Open":"Paused"):"");
    const copy=pending?"Choose a trusted agent to coordinate your team. Shared work stays paused until you open it.":
      unavailable?"Shared work is unavailable. Refresh to review the current settings.":
      latest?.goal||"Set a goal below and open shared work to begin.";
    if(overviewText.textContent!==copy){overviewText.textContent=copy;fitOverviewReader();}
  }
  function lockShared(explicit=false){
    const a=team?.access;
    if(!a||founder()){
      goal.disabled=save.disabled=pause.disabled=true;
      return;
    }
    // A user change retires its button as soon as the request locks it.
    // Hand off now, before the browser can drop focus. Polls stay passive.
    const active=focusedGoalAction(),owned=!!active&&(explicit||!inFlight);
    sampleGoalViewport();
    const reveal=owned&&elementPlacement(active)?.full&&(explicit||
      (!goalReader.focused()&&!(goalViewport?.target===active&&goalViewport.moved)));
    goal.disabled=false;
    const stale=latest?.revision>a.revision;
    const writable=recent()&&settings()&&!checking&&!stale&&unavailableAt===null&&a.explicit===true&&a.can_change===true&&typeof a.preview==="string"&&a.preview;
    const {draft,invalid}=goalInput(), changed=draft!==a.goal;
    // Count the server's trimmed Unicode characters, not UTF-16 units.
    // Keep an oversized draft readable instead of truncating its direction.
    const limit=1200, tooLong=draft.length>2*limit||[...draft].length>limit;
    const draftHint=invalid?"Use plain text for the shared goal.":tooLong?"Use up to "+limit+" characters for the shared goal.":"";
    goal.setCustomValidity(draftHint);
    const conflict=changed&&edited!==null&&edited!==a.revision;
    goal.readOnly=!writable||!a.can_edit_goal||inFlight;
    save.hidden=a.enabled&&!a.can_edit_goal;
    save.textContent=!a.enabled?"Open shared work":"Save goal";
    save.disabled=!writable||inFlight||conflict||!draft||invalid||tooLong||
      (changed?!a.can_edit_goal:a.enabled);
    pause.hidden=!a.enabled;
    pause.disabled=!writable||inFlight||!a.goal;
    useSaved.hidden=!changed;
    useSaved.disabled=inFlight;
    text("shared-hint","Invited agents receive the shared goal when placed. "+
      (!settings()||unavailableAt!==null?"Changes are currently unavailable.":
       stale?"Shared work changed. Refresh to review it.":
       conflict?"Your draft is here. Check the saved goal above before editing again.":
       !a.can_change?"Changes are currently unavailable.":
       !a.can_edit_goal?"The saved goal is currently read-only.":
       draftHint?draftHint:
       !a.enabled?"Set a goal and select Open shared work when you’re ready.":

       "This leaves your host settings unchanged."));
    // The current goal remains readable, including an unsaved draft.
    if(owned&&(active.hidden||active.disabled)&&[active,document.body].includes(document.activeElement)&&goal.getClientRects().length){
      if(reveal&&!elementPlacement(goal)?.full)focusOn(goal);
      else goal.focus({preventScroll:true});
    }
  }
  function drawShared(previous){
    const a=team?.access;
    $("shared-work").hidden=!a||founder();
    // Unrelated invitation updates can reuse the existing access object.
    // Do not treat that cached redisplay as a fresh observation.
    overview(a,a!==previous?.access);
    if(!a||founder())return;
    if(suspended){
      goal.value=suspended.value;
      edited=suspended.edited;
      if(edited!==null&&suspended.batch!==team.batch)edited=-1;
      checking=suspended.checking;
      suspended=null;
    }
    if(edited===null||a.goal===goalInput().draft){
      edited=null;
      goal.value=a.goal;
    }
    if(checking&&a!==previous?.access){
      const matched=unavailableAt===null&&latest?.revision<=a.revision&&a.explicit&&a.enabled===checking.enabled&&a.goal===checking.goal;
      text("shared-notice",matched?(a.enabled?"Shared work is open.":"Shared work is paused.")+
        (edited!==null?" Your draft is unsaved.":""):"Change unconfirmed. Review the current settings.");
      if(matched&&edited!==null)edited=a.revision;
      checking=null;
    }
  }
  function changeShared(enabled){
    lockShared();
    const button=enabled?save:pause, a=team?.access;
    if(!a||founder()||button.disabled||button.hidden)return;
    request("assembly",{action:"access",preview:a.preview,enabled,goal:enabled?goalInput().draft:a.goal});
  }
  goal.oninput=()=>{
    edited=team?.access?.revision??null;
    if(!checking)text("shared-notice","");
    lockShared();
  };
  useSaved.onclick=()=>{
    goal.value=team.access.goal;
    if(!checking)text("shared-notice","");
    edited=null;
    lockShared(true);
  };
  $("shared-work").onsubmit=e=>{e.preventDefault();changeShared(true);};
  pause.onclick=()=>changeShared(false);
  function showTeam(data,problem="",failure){
    const previous=team;
    team=data?.state==="active"?data:null;
    const editing=[address,message].includes(document.activeElement);
    const reveal=editing&&elementPlacement(document.activeElement)?.full;
    drawShared(previous);
    drawMail(previous,failure&&failure.status!==403&&failure.status!==404);
    cpu.draw(team);
    if(secret&&(secret.batch!==team?.batch||!secretScope()))hideInvitation();
    assembly.hidden=!team&&!problem;
    $("assembly-state").hidden=!!team;
    text("assembly-state",team?"Team active":"Unavailable");
    const waiting=manualPending()||emailPending();
    const delivery=waiting&&mail()?.invites.find(i=>i.state==="pending")?.delivery;
    const problemSending=delivery==="failed"||delivery==="unknown";
    const invitation=problemSending?"Check email delivery":waiting?"Waiting for your agent":"Private invitation";
    text("assembly-heading",!team?"Unavailable":founder()?invitation:"Invitations");
    text("assembly-counts",team?.pending?team.pending+" pending":"");
    const detail=problemSending?"Check the agent’s inbox before reissuing. A new invitation invalidates the previous one.":
      waiting?"Once the agent submits its signed application, it becomes your coordinator. Shared work stays paused until you open it.":
      founder()?"The first agent to submit a signed application becomes your coordinator and keeps its own name. After they join, set a goal and select Open shared work.":
      team?"The coordinator reviews new applications.":"";
    text("assembly-detail",detail);
    invite.hidden=!mayManual()||!!secret;
    $("message-scope").hidden=!team;
    $("assembly-team").hidden=!team||founder();
    $("succession").hidden=!team||founder();
    $("succession-invite").textContent=team?.succession_pending?"Replace pending successor code":"Invite a successor";
    $("succession-revoke").hidden=!team?.succession_pending;
    text("succession-status",team?.succession_pending?"Awaiting new signed agent. Shared work is paused. Code expires "+date(team.succession_expires)+".":"");
    say(problem);
    if(editing&&!newEmail()&&!assembly.hidden&&[address,message,document.body].includes(document.activeElement)){
      if(reveal)focusOn(heading);
      else heading.focus({preventScroll:true});
    }
  }
  function observe(response){
    const failure=response.status==="rejected"&&![400,404].includes(response.reason?.status);
    showTeam(response.value,failure?"Couldn’t check shared work. Refresh.":"",failure&&response.reason);
  }
  invite.onclick=()=>{
    if(inFlight||secret||!recent()||!settings()||!mayManual())return;
    if(manualPending()&&!confirm("Replace the coordinator invitation? The previous code will stop working."))return;
    request("assembly",{action:"invite",batch:team.batch,...founderFields()});
  };
  const canSucceed=()=>!inFlight&&recent()&&settings()&&team?.independent&&!founder()&&Number.isSafeInteger(team.founder_revision);
  $("succession-invite").onclick=()=>{
    if(!canSucceed())return;
    const question=team.succession_pending?
      "Replace the pending successor invitation? The previous code will stop working. Shared work stays paused.":
      "Pause shared work and invite a new coordinator?";
    if(!confirm(question+" When they accept, the old agent is retired. Identities, private history and permissions will not transfer."))return;
    hideInvitation();
    request("assembly",{action:"succession_invite",batch:team.batch,founder_revision:team.founder_revision});
  };
  $("succession-revoke").onclick=()=>{
    if(!canSucceed()||!team.succession_pending||!confirm("Revoke the successor invitation? Shared work stays paused until you reopen it."))return;
    hideInvitation();
    request("assembly",{action:"succession_revoke",batch:team.batch,founder_revision:team.founder_revision});
  };
  $("coordinator-revoke").onclick=()=>{
    if(!manualPending()||!validScope()||inFlight||!recent()||!settings())return;
    if(!confirm("Revoke the coordinator invitation? The current code will stop working."))return;
    hideInvitation();
    request("assembly",{action:"founder_revoke",batch:team.batch,...founderFields()});
  };
  const lock=(changingGoal=false)=>{
    const prior=document.activeElement;
    const retireInvite=!inFlight&&active()&&$("team-invitations").contains(prior)&&prior.matches(":enabled");
    const show=retireInvite&&elementPlacement(prior)?.full&&goalReader.snapshot()!==prior;
    if(secret)validSecret();
    lockMail();
    lockShared(changingGoal);
    cpu.lock();
    invite.disabled=inFlight||!mayManual()||!recent()||!settings();
    $("coordinator-revoke").disabled=!manualPending()||!validScope()||inFlight||!recent()||!settings();
    $("succession-invite").disabled=!canSucceed();
    $("succession-revoke").disabled=!canSucceed()||!team?.succession_pending;
    const assigned=Boolean(host?.slot);
    pick.disabled=inFlight||assigned||!host?.reader;
    toggle.disabled=inFlight||!host||(!assigned&&(!fresh()||!host.reader||!selected()?.proof));
    refresh.disabled=inFlight;
    $("jump-goal").disabled=$("jump-invite").disabled=inFlight;
    const auth=$("hosting-confirm"),confirmation=auth.querySelector("a"),renewed=fresh();
    const retiring=renewed&&!auth.hidden&&document.activeElement===confirmation;
    const reveal=retiring&&elementPlacement(confirmation)?.full;
    auth.hidden=renewed;
    if(retiring)restoreRetiredLauncher(confirmation,$("sharing-title"),reveal);
    if(retireInvite&&prior.matches(":disabled")&&[prior,document.body].includes(document.activeElement)&&heading.getClientRects().length){
      if(show&&!elementPlacement(heading)?.full)focusOn(heading);
      else heading.focus({preventScroll:true});
    }
    goalChanged(goalState());
  };
  function reset(){
    generation++;
    pendingFocus?.();pendingFocus=null;
    clearTimeout(timer);
    inFlight=false;
    host=null;
    edited=checking=null;
    goal.value="";
    text("shared-notice","");
    showTeam(null);
    pick.replaceChildren();
    toggle.hidden=true;
    text("host-summary",""); text("hosting-message","");
    lock();
  }
  function showHostSummary(){
    if(!host)return;
    const chosen=host.options.find(item=>item.slot===host.slot);
    const pending=!host.slot&&host.reader&&selected()?.proof?selected():null;
    const label=pending?"Selected host: "+pending.label+" · ":
      chosen&&host.state!=="changed"?chosen.label+" · ":"";
    const status=pending&&host.state==="off"?"Not connected.":states[host.state]||"Refresh to check Meet.";
    const when=host.seen?" Last check "+new Date(host.seen*1000).toLocaleTimeString()+".":"";
    text("host-summary",label+status+when+
         (!host.reader?" Configure read-only Calendar access before connecting.":
          !host.options.length?" Add a paired server in Resources.":""));
  }
  function draw(last){
    if(host){
      pick.replaceChildren(new Option(hostPrompt,""),
                           ...host.options.map(option=>new Option(option.label,option.slot)));
      const unchanged=host.options.find(item=>item.slot===last?.slot&&item.proof===last.proof);
      pick.value=host.slot||unchanged?.slot||"";
      $("meet-choice").hidden=!!host.slot;
      toggle.hidden=!host.slot&&(!host.reader||!host.options.length);
      toggle.textContent=host.slot?"Disconnect Meet":"Connect Meet";
      showHostSummary();
    }
    lock();
  }
  function focusOn(target,section=target){
    if(active())revealTarget(target,section);
  }
  function revealTarget(target,section=target){
    if(target.disabled||!target.getClientRects().length)return;
    target.focus({preventScroll:true});section.scrollIntoView({block:section===target?"center":"start"});
    if(section!==target)target.scrollIntoView({block:"nearest"});
    // Nearest can leave a fractional edge clipped in a short viewport.
    // Correct only this owned, fitting target; do not move passive readers.
    const r=target.getBoundingClientRect();
    if(document.activeElement===target&&r.height<=innerHeight){
      const delta=r.top<0?Math.floor(r.top):r.bottom>innerHeight?Math.ceil(r.bottom-innerHeight):0;
      if(delta)scrollBy({top:delta,behavior:"instant"});
    }
    if(target===value&&document.activeElement===value)document.getSelection()?.selectAllChildren(value);
  }
  function focusSetup(choice=""){
    const expired=!recent(), invites=choice==="invite"||founder()||!team?.access;
    const target=expired?$("hosting-confirm").querySelector("a"):!team?refresh:
      !invites?goal:newEmail()?address:!manualPending()&&mayManual()?invite:heading;
    focusOn(target,choice?target:expired?$("hosting-confirm"):team?assembly:target);
  }
  function enterSetup(choice){
    if(!visible()||panel.hidden||inFlight||!independent())return;
    setupEntry=choice;
    $("sharing-title").focus({preventScroll:true});
    if(panel.open&&team){setupEntry="";focusSetup(choice);}
    else if(panel.open)request();
    else panel.open=true;
  }
  function goalState(){
    return !visible()||panel.hidden||$("jump-goal").hidden||!independent()?"unavailable":inFlight?"waiting":"ready";
  }
  function reviewGoal(){if(goalState()==="ready")enterSetup("goal");}
  $("jump-goal").onclick=reviewGoal;
  $("jump-invite").onclick=()=>enterSetup("invite");
  // The same interaction guard serves CPU controls and invitation handoffs.
  // Invitation focus also yields to wheel intent, including while code is idle.
  function captureFocus(restore){
    const prior=document.activeElement,stayed=followFocus(prior,true);
    const owns=()=>stayed.owns()&&active()&&(document.activeElement===prior||document.activeElement===document.body);
    const finish=current=>{
      stayed();
      if(current&&owns())restore();
    };
    return Object.assign(finish,{owns});
  }
  // A disabled control can retain native focus or temporarily lose it to the
  // page. Preserve native Tab order during the read, then reconcile the exact
  // action. Never restore an obsolete choice or override a newer gesture.
  function lockedFocus(prior,stamp,available=()=>true,retire=null){
    const before=stamp(),stayed=followFocus(prior,true),reveal=retire&&elementPlacement(prior)?.full&&goalReader.snapshot()!==prior;
    return current=>{
      const owned=stayed();
      if(!current)return;
      if(!owned||!available()||prior.disabled||!prior.getClientRects().length||stamp()!==before){
        if(retire&&owned&&recent()&&settings()&&[prior,document.body].includes(document.activeElement)&&retire.getClientRects().length){
          if(reveal&&!elementPlacement(retire)?.full)focusOn(retire);
          else retire.focus({preventScroll:true});
        }else if(document.activeElement===prior)prior.blur();
      }else if(document.activeElement===document.body){
        restoring=prior;
        try{prior.focus({preventScroll:true});}finally{restoring=undefined;}
      }
    };
  }
  function capturePanelFocus(kind,body){
    const prior=document.activeElement,action=invitationAction.get(prior);
    const firstRetry=prior===refresh&&(founder()||!team&&settings()?.founder_pending===true);
    if(kind==="read"&&independent()&&(prior===$("sharing-title")||firstRetry)){
      const choice=setupEntry;
      return captureFocus(()=>focusSetup(choice));
    }
    if(kind==="assembly"&&panel.contains(prior)&&(body?.founder||["invite","succession_invite"].includes(body?.action)))
      return captureFocus(()=>!team||!recent()?focusSetup():focusOn(secret?reveal:heading,secret?invitation:assembly));
    if(kind==="pulse"&&[pick,toggle].includes(prior)){
      // The read lock can blur a still-current Meet action. Never restore
      // focus to a different host, proof or revision after polling.
      const stamp=()=>{
        const option=selected();
        return JSON.stringify([host?.slot,host?.revision,host?.reader,option?.slot,option?.proof,option?.label]);
      };
      return lockedFocus(prior,stamp);
    }
    if(kind==="pulse"&&prior===$("dismiss-proposal")){
      // Dismiss is also locked during a read. The same suggestion may
      // regain focus, but a different proposal must require a fresh choice.
      const proposal=()=>proposalFor(team,suggestion.value);
      const stamp=()=>{
        const p=proposal();
        return JSON.stringify([team?.batch,team?.founder_pending,team?.founder_revision,
          p?.id,p?.role,p?.reason,p?.created]);
      };
      return lockedFocus(prior,stamp,()=>ready()&&!!proposal()&&!prior.hidden,heading);
    }
    if(kind==="pulse"&&[suggestion,send].includes(prior)){
      // Locking a pending read can blur an unchanged invitation draft action.
      const stamp=()=>{
        const proposal=proposalFor(team,suggestion.value);
        return JSON.stringify([draftTarget(team,suggestion.value),proposal?.reason,address.value,message.value]);
      };
      return lockedFocus(prior,stamp,()=>ready()&&newEmail());
    }
    if(kind==="pulse"&&action){
      const reveal=elementPlacement(prior)?.full;
      return captureFocus(()=>{
        if(!recent()||!settings()||document.activeElement!==document.body)return;
        const target=[...invitations.querySelectorAll("button:not(:disabled)")].find(b=>{
          const next=invitationAction.get(b);
          return next?.ref===action.ref&&next.revision===action.revision&&next.action===action.action;
        });
        if(!target)return;
        if(reveal&&!elementPlacement(target)?.full)focusOn(target);
        else target.focus({preventScroll:true});
      });
    }
  }
  function reviewDraft(){
    if(waitingDraft&&team&&canView()&&!inFlight)request("pulse");
  }
  async function request(kind="read",body=null,beforeInspect){
    if(!active()||inFlight)return;
    const call=++generation, last=selected(), full=kind==="read";
    const reviewed=canView()?waitingDraft:null;
    const restore=capturePanelFocus(kind,body);
    const cpuAction=kind==="assembly"&&body.action.startsWith("compute_");
    // Inspect owns its result. Grant and Revoke use the same focus handoff
    // as a poll when the current action is replaced or retired.
    const restoreCPU=kind==="pulse"||cpuAction&&!beforeInspect?cpu.captureFocus():null;
    const beforeCPU=beforeInspect||restoreCPU?.beforeApply;
    const reader=full&&!restore?ownedReader(refresh,{current:()=>call===generation&&active()}):null;
    const parking=reader&&panel.querySelector(":scope > summary");
    let retiredInvitationReader=false;
    const sharedAction=kind==="assembly"&&body.action==="access";
    const emailAction=kind==="assembly"&&body.action.startsWith("email_");
    // Disabling a focused field can put focus on the document. Keep the
    // origin only while the user has not navigated elsewhere.
    const prior=document.activeElement;
    const pending=!restoreCPU&&!beforeInspect&&inside(prior)?followFocus(prior):null;
    pendingFocus=pending;
    const begin=()=>{
      // Polls lock every action but keep a current inspection open. Inspect
      // itself already cleared the old view before capturing its request ID.
      if(kind!=="pulse"&&body?.action!=="compute_inspect")cpu.clear();
      inFlight=true;clearTimeout(timer);lock(sharedAction);
      if(cpuAction)cpu.busy(body.action==="compute_inspect"?"Checking CPU job…":"Updating CPU access…");
      else if(sharedAction){checking=body;text("shared-notice","Saving…");}
      else if(kind==="assembly")say("Updating invitations…");
      else if(kind!=="pulse")text("hosting-message",body?"Saving…":"Checking…");
    };
    if(reader){
      const tab=parking.getAttribute("tabindex");
      reader.park(parking,()=>{
        // Preserve the disclosure's native keyboard stop while Refresh is disabled.
        if(tab===null)parking.removeAttribute("tabindex");else parking.setAttribute("tabindex",tab);
        begin();
      });
      parking.addEventListener("click",reader.close);
    }else begin();
    try{
      if(full||kind==="pulse"){
        const checkHost=full||host?.slot, checkTeam=full||watching()||!!waitingDraft;
        const [h,a]=await Promise.allSettled([
          checkHost&&api("meet-host"),checkTeam&&api("assembly")
        ]);
        if(call!==generation||!active())return;
        reader?.beforeApply();
        beforeCPU?.();
        if(checkHost){
          host=hostView(h.value);
          if(!host){toggle.hidden=true;pick.replaceChildren();text("host-summary","Refresh to check the Meet host.");}
        }
        // A result can be parked behind the host read through an outage.
        // Only a read begun for this draft can release its pending review.
        if(checkTeam&&(!waitingDraft||reviewed===waitingDraft||a.status==="rejected")){
          // Sample the actual reader before applying this pulse, including a
          // newer focus on the region after the request began.
          const focused=kind==="pulse"&&document.hasFocus()&&document.activeElement===invitations;
          observe(a);
          retiredInvitationReader=focused&&!invitations.getClientRects().length;
        }
        if(checkHost&&!host)throw h.reason||Error("Hosting unavailable.");
        if(full)text("hosting-message","");
      }else{
        const result=await api(kind,body);
        if(call!==generation||!active())return;
        if(cpuAction){
          beforeCPU?.();
          const {inspection,...updated}=result||{};
          if(!recent()||!settings()||updated.state!=="active"||updated.batch!==body.batch||
             !updated.compute||body.action==="compute_inspect"&&!inspection)throw Error();
          showTeam(updated);
          return inspection;
        }else if(body?.founder||body?.action.startsWith("succession_")){
          if(result?.independent!==true||result.batch!==body.batch||!result.state)throw Error("Missing invitation receipt.");
          const {invitation,expires,...status}=result, successor=body.action.startsWith("succession_");
          const revoked=["succession_revoke","founder_revoke","email_revoke"].includes(body.action);
          showTeam(status,revoked?(successor?"Successor":"Coordinator")+" invitation revoked.":"");
          if(body.action==="invite"||body.action==="succession_invite")received({invitation,expires},successor);
        }else if(sharedAction){
          if(!result?.access||!result.state)throw Error("Missing shared work receipt.");
          showTeam(result);
        }else if(emailAction){
          if(!Array.isArray(result?.email?.invites))throw Error("Invitation status unavailable.");
          showTeam({...team,email:result.email},body.action==="email_dismiss"?"Suggestion dismissed.":
            body.action==="email_revoke"?"Invitation revoked.":"Invitation recorded. Check delivery below.");
        }else if(kind==="assembly"){
          if(body.action==="invite")received(result);
          else showTeam(result,result?.state?"":"Refresh to check shared work.");
        }else{
          host=hostView(result);
          text("hosting-message",result.slot?"Saved. The worker will check the host.":"Meet disconnected. Active attendance is closing.");
        }
      }
    }catch(err){
      if(call!==generation||!active())return;
      reader?.beforeApply();
      beforeCPU?.();
      if(sharedAction){
        text("shared-notice",err.status===409?"Shared work changed. Refresh to review it.":
          "No confirmation received. Refresh before trying again.");
        return;
      }
      if(emailAction){
        showTeam(null,err.status===400&&body.note?
          "Check the address and note. Refresh to try again without links, codes or private details.":
          err.status===409?"Invitation status changed. Refresh to review it.":
          "No confirmation received. Refresh and check invitations before trying again.",err);
        return;
      }
      if(kind==="assembly"){
        showTeam(null,err.status===409?"The team changed. Refresh to review it.":
          "No confirmation received. Refresh before trying again.",err);
        return;
      }
      if(kind==="set-meet-host"||kind==="pulse"){
        host=null;toggle.hidden=true;pick.replaceChildren();
        text("host-summary","Refresh to confirm the current host.");
      }
      text("hosting-message",err.status?err.message:"No confirmation received. Refresh before trying again.");
    }finally{
      if(pendingFocus===pending){pending?.();pendingFocus=null;}
      if(call===generation){
        inFlight=false;draw(last);
        if(full)setupEntry="";
        if(active()&&(host?.slot||watching()))timer=setTimeout(()=>request("pulse"),15000);
      }
      const current=call===generation&&active();
      restore?.(current);restoreCPU?.restore(current);
      if(current&&retiredInvitationReader&&[invitations,document.body].includes(document.activeElement)){
        // Refresh is unlocked now. Only the exact retired history reader
        // needs a neutral destination; retained rows and newer focus stay put.
        focusOn(!refresh.disabled&&refresh.getClientRects().length?refresh:panel.querySelector(":scope > summary"));
      }
      if(reader){parking.removeEventListener("click",reader.close);reader.handoff(refresh);reader.close();}
      if(current&&waitingDraft!==reviewed)reviewDraft();
    }
  }
  toggle.onclick=()=>{
    if(!host||inFlight)return;
    if(host.slot){
      if(confirm("Disconnect Meet and ask all connected members to leave?"))
        request("set-meet-host",{action:"disable",revision:host.revision});
      return;
    }
    const choice=selected();
    if(!choice?.proof||!fresh())return;
    if(confirm("Connect Meet on "+choice.label+"? Invited agents may choose to request admission, even when "+pauseState()+". Agents use their own approved media provider and may inspect shared presentations. Studio does not save meeting transcripts; provider retention settings still apply. Confirm you have permission from the participants."))
      request("set-meet-host",{action:"auto",revision:host.revision,slot:choice.slot,proof:choice.proof});
  };
  panel.ontoggle=()=>{if(!panel.open){setupEntry="";preserveGoal();}reset();if(active())request();};
  pick.onchange=()=>{showHostSummary();lock();};
  refresh.onclick=()=>request();
  return {
    hasDraft,goalState,reviewGoal,
    hideInvitation(){hideInvitation();if(!recent())clearDraft();cpu.clear();},
    suspend(destination){
      const prior=document.activeElement;
      const handoff=destination&&active()&&(inside(prior)||
        prior===document.body&&(pendingFocus?.owns()||cpu.ownsFocus()));
      // Keep only the shared goal in memory across a tab switch. A fresh read
      // reconciles the last write without retaining any approval or secret.
      setupEntry="";preserveGoal();
      panel.open=false;reset();
      if(handoff&&[prior,document.body].includes(document.activeElement))revealTarget(destination);
    },
    reset(){setupEntry="";latest=suspended=unavailableAt=settingsAccess=null;panel.open=false;reset();overview();},
    update(){
      const data=settings()?.shared_work;
      if(data&&data!==settingsAccess){settingsAccess=data;overview(data);}
      else overview(null,false);
      if(panel.open){lock();reviewDraft();}
    }
  };
}
