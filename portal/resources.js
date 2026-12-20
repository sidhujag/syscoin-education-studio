import { $, text, node } from "./ui.js";
import { projectAccounts } from "./public.js";

export function resourcePanel({api,visible,expires,members}){
  const fresh=()=>expires()>Date.now();
  // Each resource has an independent revision. Never retry a pairing or reveal in the background.
  let inventory=null, resourceEpoch=0, requesting=false, concealTimer, resourceTimer;
  const tokenFile=()=>$("provider").value==="botsinbox"&&$("inbox-file").files.length&&$("inbox-token").files[0];
  const keyEditing=()=>!!$("compute-key").value||!!tokenFile();
  const resourceVisible=()=>visible() && !document.hidden && $("resources").open;
  const projects=projectAccounts({api,members,fresh,visible:resourceVisible,
    // Resources includes public receipts. Serialize edits with reads so an older draft cannot replace a checked reply.
    saving:value=>{requesting=value;resourceControls();},
    saved:result=>{if(inventory)inventory.public=result;}});
  const mailService=()=>["agentmail","botsinbox"].includes($("provider").value);
  const serviceSlot=()=>$("provider").value+(mailService()&&$("mail-member").value?":"+$("mail-member").value:"");
  const formerMember=()=>mailService()&&!!$("mail-member").value&&!members().has($("mail-member").value);
  function placeStatus(inForm=false){
    if(inForm)$("compute").append($("resource-status"));
    else $("resource-refresh").before($("resource-status"));
  }
  const selectedProvider=()=>inventory?.providers[serviceSlot()]||{revision:0,configured:false};
  const signup=$("mail-signup"),entry=$("signup-entry"),actionButton=$("signup-action");
  const steps={
    approve_registration:["Allow registration","AgentMail username","text",32],
    revoke_registration:["Withdraw permission"],
    attach_registration:["Request verification","Your verification email","email",254],
    verify_registration:["Confirm code","Six-digit AgentMail code","password",6]
  };
  const registrationStates={
    available:["New account · Optional","Off until you approve. No API key needed. The member or their manager can request one account. You handle verification."],
    allowed:["Registration approved","The member or their manager can request registration."],
    queued:["Registration queued","You can withdraw permission before registration starts."],
    registering:["Registration in progress","Refresh Resources to check the result."],
    receive_only:["Receive only","Use your own email to complete AgentMail verification. Only you can enter the code."],
    attaching:["Verification requested","Wait for AgentMail, then refresh Resources."],
    pending:["Verification needed","Enter the code AgentMail sent to you. Never share it in chat."],
    verifying:["Checking verification","Refresh Resources to check the result."],
    verified:["Account verified","Email replies and follow-ups still need separate permissions."],
    revoked:["Registration permission withdrawn","Registration is off."],
    expired:["Registration permission expired","Registration is off."],
    refused:["Registration declined","Check with AgentMail before taking further action."],
    unknown:["Registration unconfirmed","Check directly with AgentMail. Studio will not retry."],
    held:["Registration on hold","Check directly with AgentMail. Studio will not retry."]
  };
  const registration=()=>$("provider").value==="agentmail"&&$("mail-member").value?
    inventory?.registration?.[$("mail-member").value]:null;
  const managed=r=>r&&!["available","expired","revoked","refused","verified"].includes(r.status);
  // An unconfirmed registration can outlive its member without ever creating a provider slot.
  const formerRegistrations=()=>Object.entries(inventory?.registration||{}).filter(
    ([id,r])=>r?.actor===id&&managed(r)&&!members().has(id));
  let signupIdentity="";
  function registrationAction(r){
    const actor=$("mail-member").value, person=members().get(actor);
    if(!r||!person||person.simulated||r.actor!==actor||r.name!==person.name||
       !Number.isSafeInteger(r.revision)||r.revision<0||typeof r.scope!=="string"||!r.scope)return;
    if(["allowed","queued"].includes(r.status))return "revoke_registration";
    if(r.status==="receive_only")return "attach_registration";
    if(r.status==="pending")return "verify_registration";
    if(r.can_approve===true&&["available","expired","revoked"].includes(r.status)&&
       !selectedProvider().configured&&!inventory.providers["botsinbox:"+actor]?.configured)return "approve_registration";
  }
  function validEntry(action){
    if(action==="approve_registration")return /^(?=.{3,32}$)[a-z0-9]+(-[a-z0-9]+)*$/.test(entry.value);
    if(action==="attach_registration")return !!entry.value&&entry.validity.valid;
    if(action==="verify_registration")return /^[0-9]{6}$/.test(entry.value);
    return action==="revoke_registration";
  }
  function drawRegistration(wait){
    const r=registration(),action=registrationAction(r),step=steps[action];
    const show=action||r&&r.actor===$("mail-member").value&&r.status!=="available";
    const key=show?JSON.stringify([r.actor,r.status,r.revision,r.scope,action]):"";
    if(key!==signupIdentity){
      signupIdentity=key;entry.value="";
      signup.open=!!(key&&managed(r));
      if(!key){
        text("signup-title","");text("signup-note","");
      }else{
        const [title,note]=registrationStates[r.status]||registrationStates.unknown;
        text("signup-title",title);
        const deadline=["allowed","queued"].includes(r.status)&&r.expires_at?" Until "+new Date(r.expires_at*1000).toLocaleString()+".":"";
        text("signup-note",(r.username&&action!=="approve_registration"?r.username+" · ":"")+note+deadline);
        actionButton.hidden=!step;
        text("signup-action",step?.[0]||"");
        $("signup-field").hidden=!step?.[1];
        text("signup-label",step?.[1]||"");
        $("signup-format").hidden=action!=="approve_registration";
        entry.setAttribute("aria-describedby",$("signup-format").hidden?"signup-note":"signup-note signup-format");
        entry.type=step?.[2]||"text";
        // Keep one excess character so a pasted code or name cannot be silently shortened into a valid one.
        entry.maxLength=(step?.[3]||32)+(entry.type==="email"?0:1);
        entry.inputMode=entry.type==="password"?"numeric":entry.type==="email"?"email":"text";
      }
    }
    signup.hidden=!key||keyEditing();
    $("compute").hidden=!!managed(r);
    if(!fresh()||signup.hidden||!resourceVisible())entry.value="";
    entry.disabled=wait||signup.hidden||!step?.[1];
    actionButton.disabled=wait||signup.hidden||!validEntry(action);
  }
  entry.oninput=()=>resourceControls();
  $("signup-title").onclick=()=>{if(signup.open)entry.value="";};
  signup.ontoggle=()=>resourceControls();
  actionButton.onclick=async()=>{
    const r=registration(),action=registrationAction(r);
    if(!action||!resourceVisible()||!signup.open||signup.hidden||!fresh()||requesting||keyEditing()||
       !$("ssh").hidden||actionButton.disabled||!validEntry(action))return;
    const who=r.name+" ("+r.actor+")";
    const question=action==="approve_registration"?
      "Allow one AgentMail registration for "+who+" as "+entry.value+"?\nThe member or their manager can request it. You complete verification. This does not allow sending email.":
      action==="revoke_registration"?"Withdraw registration permission for "+who+"?":
      action==="attach_registration"?"Ask AgentMail to send a verification code to your email for "+who+"?":
      "Submit your code to AgentMail to verify the account for "+who+"?";
    if(!confirm(question)||!fresh()||!resourceVisible()||r!==registration()){
      if(action!=="approve_registration")entry.value="";
      resourceControls();return;
    }
    const payload={action,actor:r.actor,revision:r.revision,scope:r.scope,confirm:true};
    if(action==="approve_registration")payload.username=entry.value;
    if(action==="attach_registration")payload.human_email=entry.value;
    if(action==="verify_registration")payload.otp_code=entry.value;
    entry.value="";
    const epoch=++resourceEpoch;
    clearTimeout(resourceTimer);hideResources();requesting=true;resourceControls();
    placeStatus();text("resource-status","Checking registration…");
    try{
      const result=await api("resource",payload);
      if(epoch!==resourceEpoch||!resourceVisible())return;
      const next=result.registration?.[r.actor];
      if(!next||next.actor!==r.actor||!Number.isSafeInteger(next.revision)||next.revision<=r.revision||!next.scope||next.scope===r.scope||
        (payload.username&&next.username!==payload.username))throw Error();
      inventory=result;
      syncServers();syncMail();text("resource-status","");
    }catch(error){
      if(epoch!==resourceEpoch||!resourceVisible())return;
      inventory=null;
      text("resource-status",error.status===428?"Confirm with Google, then refresh Resources.":
        "Registration not confirmed. Refresh Resources to check its status before taking another action.");
    }finally{
      delete payload.otp_code;delete payload.human_email;
      if(epoch===resourceEpoch){requesting=false;drawResources();nextReport();}
    }
  };
  let mailRoster, unconfirmedLink;
  function update(){
    projects.update(inventory?.public);
    // A dashboard poll already has the current roster, even without a paired server.
    // Keep the picker and any draft untouched when its labels and IDs have not changed.
    if(inventory&&mailService()){
      const current=members(), selected=$("mail-member").value;
      if(current.size!==mailRoster?.size||[...current].some(([id,p])=>{
        const old=mailRoster.get(id);
        return !old||old.name!==p.name||old.role!==p.role;
      })){
        if(selected&&mailRoster?.has(selected)&&!current.has(selected)&&!requesting)text("resource-status","");
        syncMail();
      }
    }
    resourceControls();
  }
  function syncMail(){
    $("mail-scope").hidden=!mailService();
    if(!mailService())return;
    const select=$("mail-member"), selected=select.value, prefix=$("provider").value+":";
    mailRoster=members();
    const people=new Map(mailRoster);
    // A refresh during editing must never broaden a personal connection.
    if(selected&&!people.has(selected))people.set(selected,{name:"Former member",role:selected});
    for(const slot of Object.keys(inventory.providers)){
      if(slot.startsWith(prefix)&&inventory.providers[slot].configured&&!people.has(slot.slice(prefix.length))){
        people.set(slot.slice(prefix.length),{name:"Former member",role:slot.slice(prefix.length)});
      }
    }
    if(prefix==="agentmail:"){
      for(const [id,r] of formerRegistrations()){
        people.set(id,{name:r.name||id,role:"Former member · Registration",inspect:true});
      }
    }
    const choices=[new Option("Whole team","")];
    for(const [id,person] of [...people].sort((a,b)=>a[1].name.localeCompare(b[1].name))){
      const saved=inventory.providers[prefix+id]?.configured;
      const option=new Option(person.name+(person.role?" · "+person.role:"")+(saved?" · Saved":""),id);
      option.disabled=!saved&&!mailRoster.has(id)&&!person.inspect;
      choices.push(option);
    }
    select.replaceChildren(...choices);
    select.value=selected;
  }
  function closeLogin(){
    $("ssh").reset();
    $("ssh").hidden=true;
    $("ssh-open").hidden=false;
    $("ssh-key").value=$("ssh-phrase").value="";
  }
  let loginRevision;
  function showLogin(replace=false){
    if(!fresh()||requesting||!inventory)return;
    placeStatus();
    const server=inventory.servers[$("server").value];
    if(!replace){
      loginRevision=server?.revision||0;
      $("ssh-label").value=server?.label||($("server").value==="new"?"":$("server").selectedOptions[0].textContent);
      $("ssh-host").value=server?.host||"";
      $("ssh-user").value=server?.username||"ubuntu";
      $("ssh-unit").value=server?.unit||"";
      $("ssh-jobs").checked=server?.jobs??true;
    }
    const login=replace||server?.mode!=="ssh";
    $("ssh-login").hidden=!login;
    $("ssh-replace").hidden=login;
    for(const id of ["ssh-host","ssh-key","ssh-user"])$(id).required=login;
    text("ssh-save",login?"Verify and connect":"Save changes");
    $("ssh-open").hidden=$("report-mode").hidden=true;
    $("ssh").hidden=false;
    hideResources();
    resourceControls();
  }
  function syncServers(selected=$("server").value){
    const control=$("server");
    const options=Object.entries(inventory.servers).map(([id,item])=>
      new Option(item.label||id.charAt(0).toUpperCase()+id.slice(1),id));
    control.replaceChildren(...options,new Option("+ Add a server","new"));
    if(selected==="new"||Object.hasOwn(inventory.servers,selected))control.value=selected;
  }
  async function connectServer(event){
    event.preventDefault();
    if(requesting||!fresh()||!resourceVisible()||!inventory||$("ssh").hidden)return;
    const slot=$("server").value;
    const server=inventory.servers[slot];
    const revision=server?.revision||0, login=!$("ssh-login").hidden;
    if(revision!==loginRevision){
      text("resource-status","This server changed while you were editing. Cancel and reopen the editor to review it.");
      return;
    }
    const epoch=++resourceEpoch;
    const payload={slot,revision,action:login?"connect":"update",unit:$("ssh-unit").value.trim(),
      label:$("ssh-label").value.trim(),jobs:$("ssh-jobs").checked};
    const current=()=>epoch===resourceEpoch&&resourceVisible()&&fresh()&&slot===$("server").value;
    requesting=true;clearTimeout(resourceTimer);resourceControls();
    let clear=false;
    try{
      if(login){
        const file=$("ssh-key").files[0];
        if(!file||file.size>16384||!file.size){
          text("resource-status","Choose a private key file up to 16 KiB.");return;
        }
        const host=$("ssh-host").value.trim();
        text("resource-status","Checking the server identity…");
        const {host_key,fingerprint}=await api("resource",{action:"identify",slot,revision,host});
        if(!current()||!fingerprint||!host_key)return;
        const changed=server?.fingerprint&&server.fingerprint!==fingerprint;
        const warning=changed?"The host key changed. Verify the new key before replacing this login.\n\n":"";
        if(!confirm(warning+"Check the fingerprint for "+host+" with your server administrator.\n\n"+
            fingerprint+"\n\nDoes it match? Confirm to test the login and save the encrypted key for "+payload.label+".")){
          text("resource-status","No login saved.");return;
        }
        Object.assign(payload,{host,username:$("ssh-user").value.trim(),host_key,fingerprint,
          passphrase:$("ssh-phrase").value,key:await file.text()});
        if(!current())return;
      }
      clear=true;
      $("ssh-key").value=$("ssh-phrase").value="";
      text("resource-status","Testing the server…");
      const result=await api("resource",payload);
      if(!current())return;
      if(result.servers?.[result.selected]?.revision!==revision+1)throw Error();
      inventory=result;
      closeLogin();syncServers(result.selected);
      text("resource-status","SSH login verified. Server saved.");
    }catch(e){
      if(!current())return;
      text("resource-status",e.status?e.message:"No confirmation. Refresh before trying again.");
      if(!e.status||e.status===409){closeLogin();inventory=null;}
    }finally{
      delete payload.key; delete payload.passphrase;
      if(resourceEpoch===epoch){
        requesting=false;
        if(clear||!fresh())$("ssh-key").value=$("ssh-phrase").value="";
        if(!fresh())closeLogin();
        drawResources();nextReport();
      }
    }
  }
  $("ssh").onsubmit=connectServer;
  $("ssh-open").onclick=()=>showLogin();
  $("ssh-cancel").onclick=()=>{closeLogin();drawResources();nextReport();};
  $("ssh-replace").onclick=()=>showLogin(true);
  $("ssh-remove").onclick=()=>resourcesRequest("revoke");
  // A report can confirm capacity, but cannot confirm the outcome of a lost
  // preparation request. Keep that receipt with its server and login revision.
  const preparations=new Map(), prepare=$("prepare-cpu");
  const uncertainImage="Image preparation unconfirmed. Check the server before trying again. No automatic retry.";
  // During a download the original reading can still be visible without its
  // Prepare button. Only that reading can be superseded by a late success.
  const awaitingReport=(s,current)=>current?.state==="ready"&&!s.available&&
    s.last_seen===current.observed&&s.cpu_reason==="Local python:3.12-slim image missing";
  function preparation(){
    const slot=$("server").value, s=inventory?.servers[slot], receipt=preparations.get(slot);
    if(!receipt||receipt.until!==expires()||receipt.revision!==s?.revision)return;
    // Capacity limits alone do not contradict a verified image. An overdue
    // report can invalidate it even without advancing last_seen.
    const capacityOnly=s.cpu_reason==="Insufficient spare capacity"||
      s.cpu_reason==="Available memory or CPU load was not reported";
    if(receipt.state==="ready"&&(!s.online||!s.configured||!s.jobs||s.mode!=="ssh"||
        (!s.available&&!capacityOnly&&!awaitingReport(s,receipt)))){
      preparations.delete(slot);return;
    }
    return receipt;
  }
  // A read after reopening Resources can be newer for only some servers.
  // With tied timestamps accept a withdrawal, never a new offer.
  function newerReport(next,prior){
    if(next.revision!==prior.revision)return next.revision>prior.revision;
    if(next.last_seen!==prior.last_seen)return next.last_seen>prior.last_seen;
    return prior.online&&(!next.online||((prior.available||prior.prepare_cpu)&&!next.available&&!next.prepare_cpu));
  }
  function preparationControls(wait){
    const slot=$("server").value, s=inventory?.servers[slot];
    const current=preparation();
    prepare.hidden=slot==="new"||!$("ssh").hidden||s?.prepare_cpu!==true||s.mode!=="ssh"||
      s.configured!==true||s.online!==true||s.jobs!==true||s.available||!Number.isSafeInteger(s.revision)||
      s.revision<0||!Number.isSafeInteger(s.last_seen)||s.last_seen<=0||awaitingReport(s,current);
    prepare.disabled=prepare.hidden||wait||keyEditing()||current?.state==="pending"||current?.observed>=s.last_seen;
    const message=current&&({
      pending:"Preparing the CPU job image…",
      ready:s.available?"CPU job image ready.":"Image ready. CPU availability is checked separately.",
      busy:"The server was busy. Check its status before trying again.",
      failed:"Image preparation failed. Check the server before trying again.",
      changed:"Server report changed. Preparation unconfirmed. Check the server before trying again.",
      unconfirmed:uncertainImage
    })[current.state];
    $("cpu-status").hidden=!message;
    text("cpu-status",message||"");
  }
  prepare.onclick=async()=>{
    const slot=$("server").value, server=inventory?.servers[slot];
    const allowed=()=>{
      preparationControls(requesting||!fresh());
      return resourceVisible()&&!prepare.disabled&&slot===$("server").value&&server===inventory?.servers[slot];
    };
    if(!allowed())return;
    const name=$("server").selectedOptions[0].textContent;
    if(!confirm("Prepare CPU jobs on "+name+"?\n\nDownload the pinned official Python 3.12 slim image once from Docker Hub. "+
      "No services will restart. CPU jobs already enabled on this server can run when capacity is available. "+
      "This makes no purchases or permission changes.")||!allowed())return;
    const epoch=++resourceEpoch, revision=server.revision, observed=server.last_seen;
    const receipt={revision,observed,until:expires(),state:"pending"};
    const current=()=>resourceVisible()&&receipt.until===expires()&&
      inventory?.servers[slot]?.revision===revision&&preparations.get(slot)===receipt;
    preparations.set(slot,receipt);
    clearTimeout(resourceTimer);requesting=true;resourceControls();
    try{
      const result=await api("resource",{action:"prepare_cpu",slot,revision,confirm:true,observed});
      const row=result.servers?.[slot];
      if(result.selected!==slot||row?.revision!==revision||row.mode!=="ssh"||
         !["ready","busy","unconfirmed","failed"].includes(result.preparation))throw Error();
      receipt.state=result.preparation;
      if(receipt.state!=="ready"&&row.last_seen>observed)receipt.observed=row.last_seen;
      // Other hosts may have changed while the image downloaded. Apply the
      // server snapshot without replacing account settings or rental drafts.
      if(!current())return;
      if(epoch===resourceEpoch&&slot===$("server").value){
        inventory.servers=result.servers;
        syncServers(slot);
      }else{
        // Keep the reopened view's selection, roster and preparation target.
        for(const [id,prior] of Object.entries(inventory.servers)){
          const next=result.servers[id];
          if(id!==slot&&next&&newerReport(next,prior))inventory.servers[id]=next;
        }
        syncServers();
      }
    }catch(error){
      receipt.state=error.status===409?"changed":"unconfirmed";
    }finally{
      if(epoch===resourceEpoch){
        requesting=false;drawServer();resourceControls();nextReport();
      }else if(current()){
        drawServer();preparationControls(requesting||!fresh());
      }
    }
  };
  function hideResources(){
    entry.value="";
    clearTimeout(concealTimer);
    $("pairing").hidden=$("compute-secret").hidden=$("compute-hide").hidden=true;
    text("enrollment","");text("compute-secret","");
  }
  function resetResources(){
    projects.reset();
    resourceEpoch++;requesting=false;inventory=null;mailRoster=null;unconfirmedLink=null;
    placeStatus();
    clearTimeout(resourceTimer);hideResources();closeLogin();
    $("resources").open=false;
    $("rent-ok").checked=false;$("compute-budget").value="";
    $("compute-key").value=$("inbox-file").value=$("inbox-token").value="";
    $("mail-member").replaceChildren(new Option("Whole team",""));
    drawRegistration(true);
    $("resource-body").hidden=true;
    $("compute-receipts").open=false;
    drawReceipts([]);
    preparationControls(true);
    for(const id of ["server-state","provider-state","resource-status"])text(id,"");
  }
  function resourceControls(){
    projects.lock(requesting || !inventory);
    if(!fresh()&&!$("ssh").hidden)closeLogin();
    const editing=!$("ssh").hidden;
    const wait=requesting||!fresh()||!inventory||editing;
    preparationControls(wait);
    for(const el of $("ssh").elements)el.disabled=requesting||!fresh();
    const inactive=formerMember();
    if(!fresh()||inactive)$("compute-key").value=$("inbox-file").value=$("inbox-token").value="";
    $("ssh-open").disabled=$("ssh-remove").disabled=wait||keyEditing();
    for(const id of ["revoke","pair","compute-save","compute-show","compute-remove","compute-check","inbox-file","inbox-token"]){
      $(id).disabled=wait;
    }
    $("inbox-token-picker").hidden=$("provider").value!=="botsinbox"||!$("inbox-file").files.length;
    $("compute-key").disabled=wait||inactive||!!tokenFile();
    if(!tokenFile()&&!$("compute-key").value.trim())$("compute-save").disabled=true;
    if(inactive){
      $("compute-save").disabled=$("inbox-token").disabled=$("inbox-file").disabled=true;
      $("inbox-token-picker").hidden=true;
      text("provider-help",managed(registration())?
        "This member has left. Their registration is read-only. New registrations are paused until this is resolved.":
        "This member has left. Choose another member before saving a connection.");
    }
    for(const id of ["provider","server","resource-refresh","mail-member"])$(id).disabled=requesting||editing;
    if(keyEditing())$("mail-member").disabled=true;
    $("rent-off").disabled=requesting||editing;
    $("rent-start").disabled=wait||!$("rent-ok").checked||!!$("compute-key").value;
    for(const id of ["rent-ok","currency","compute-budget"])$(id).disabled=wait||!!$("compute-key").value;
    if(keyEditing()){
      $("provider").disabled=$("compute-show").disabled=$("compute-remove").disabled=$("compute-check").disabled=true;
      $("resource-refresh").disabled=$("pair").disabled=$("revoke").disabled=true;
    }
    drawRegistration(wait);
    if($("compute").hidden){
      for(const id of ["compute-save","compute-key","compute-check","compute-show","compute-remove"])$(id).disabled=true;
    }
  }
  function drawReceipts(jobs){
    const list=$("compute-results"), expanded=new Set(
      Array.from(list.querySelectorAll("details[open]"),item=>item.dataset.job));
    $("compute-receipts").hidden=!jobs.length;
    list.replaceChildren(...jobs.map(job=>{
      const row=node("details");
      row.dataset.job=String(job.id);
      row.open=expanded.has(row.dataset.job);
      const state=job.reused?(job.execution_id?"reused #"+job.execution_id:"reused · original unknown"):job.state;
      row.append(node("summary",null,"#"+job.id+" · "+state+" · "+job.purpose));
      const info=[job.device,job.execution_id?"Run #"+job.execution_id:""];
      if(job.replication_of)info.push("Repeat of #"+job.replication_of);
      if(job.same_worker)info.push("Same worker");
      if(job.finished)info.push(new Date(job.finished*1000).toLocaleString());
      if(job.seed!=null)info.push("Seed "+job.seed);
      row.append(node("p",null,info.filter(Boolean).join(" · ")));
      if(job.benchmark&&job.value!=null){
        const score=job.unit==="cases"?job.value+"/"+job.target+" synthetic cases matched":
          job.value+"× speedup · target "+job.target+"×";
        row.append(node("p",null,job.benchmark+" · "+job.outcome+" · "+score));
      }
      if(job.output)row.append(node("code","pin",job.output));
      if(job.artifact_sha256){
        const provenance=node("details");
        provenance.append(node("summary",null,"Run details"),node("code","pin",JSON.stringify({
          inputs:job.inputs,seeds:job.seeds,environment:job.environment,code_commit:job.code_commit,code_sha256:job.code_sha256,
          input_sha256:job.input_sha256,artifact_sha256:job.artifact_sha256,
          fixture:job.fixture,failed_cases:job.failed_cases})));
        row.append(provenance);
      }
      return row;
    }));
  }
  function drawServer(){
    const target=$("server").value, s=inventory.servers[target]||{};
    const ssh=s.mode==="ssh";
    $("report-mode").hidden=ssh||target==="new"||!$("ssh").hidden;
    $("ssh-remove").hidden=!ssh||!$("ssh").hidden;
    text("ssh-open",ssh?"Edit server":target==="new"?"Connect a server":"Connect with SSH");
    const label=s.hostname?s.hostname+" · ":"", m=s.metrics||{};
    const detail=[];
    if(s.online){
      if(m.cores)detail.push(m.cores+" CPUs");
      if(m.load100!=null)detail.push("load "+(m.load100/100).toFixed(2));
      if(m.ram_available_mib!=null)detail.push((m.ram_available_mib/1024).toFixed(1)+" GiB RAM available");
      if(m.disk_free_mib!=null)detail.push((m.disk_free_mib/1024).toFixed(1)+" GiB disk free");
    }
    if(s.service)detail.push("Service "+s.service);
    if(s.issue)detail.push(s.issue);
    if(ssh&&awaitingReport(s,preparation()))detail.push("CPU availability pending");
    else if(ssh){
      detail.push(!s.jobs?"Monitor only":s.online&&s.available?"CPU available":"CPU unavailable");
      if(s.online&&s.jobs&&!s.available&&s.cpu_reason)detail.push(s.cpu_reason);
    }
    const badge=target==="new"?"Add a labeled machine for monitoring or shared compute.":!s.configured?"Unpaired":!s.last_seen?"Waiting for first report":
      (s.online?"Reporting":"Report overdue")+" · "+new Date(s.last_seen*1000).toLocaleTimeString();
    text("server-state",label+[badge,...detail].join(" · "));
    text("pair",s.configured?"Replace code":"Pair server");
    $("revoke").hidden=!s.configured;
    text("reporter","python3 scripts/studio_reporter.py --slot "+target+" --origin "+location.origin);
  }
  function drawResources(refreshed=false){
    projects.draw(inventory?.public,refreshed);
    $("resource-body").hidden=!inventory;
    drawReceipts(inventory?.compute?.jobs||[]);
    if(!inventory){resourceControls();return;}
    drawServer();
    const provider=$("provider").value, p=selectedProvider();
    text("provider-state",p.configured?"Saved "+p.hint+(p.existing_only?" · Existing inboxes only":""):"No key saved");
    const mail=mailService();
    $("inbox-reconnect").hidden=provider!=="botsinbox";
    const linking=provider==="botsinbox"&&$("inbox-file").files.length>0;
    const pod=provider==="runpod";
    const previous=provider==="agentmail"&&!$("mail-member").value&&formerRegistrations()[0]?.[1];
    text("provider-help",previous?"New registrations are paused. Select "+(previous.name||previous.actor)+" to review the former member’s registration.":
      linking?"Studio will verify every address and check existing inboxes only. No new inboxes will be created.":
      p.existing_only?"Studio checks linked inboxes. Saving a key without a file allows members to create inboxes on your plan.":
      mail?($("mail-member").value?"Only this member can use this connection. ":"Members can use this shared connection. ")+
        (provider==="agentmail"?"For independent agents, approve an inbox in Apps → Mail. Sending needs separate permission. ":
          "While work runs, Studio creates and checks inboxes on request. ")+"Provider limits and charges apply.":
      pod?"Check access lists pods. Rentals need balance, catalog, pod creation and termination access.":
      "Check access lists orders. Rentals need wallet, marketplace and order creation access.");
    const compute=inventory.compute;
    $("rent").hidden=mail||!p.configured||!compute;
    if(!$("rent").hidden){
      const granted=pod?compute.runpod:compute.enabled;
      const allowance=pod?compute.runpod_limit:compute.allowance;
      const currency=pod?"USD":(compute.currency||"").toUpperCase();
      text("rent-state",granted?"Enabled":"Off");
      $("rent-enable").hidden=!!granted;
      $("rent-off").hidden=!granted;
      $("currency").hidden=$("currency-label").hidden=pod;
      const active=compute.leases?.find(item=>(item.provider||"clore")===provider);
      const usage=active?" Latest request · "+active.state+" · estimated "+active.amount+" "+active.currency.toUpperCase()+".":"";
      text("rent-note",(granted?(allowance?allowance+" "+currency+" rolling estimate. ":"Uses available "+currency+" funds. "):"")+
        (pod?"Prepaid CPU or GPU pods. Stop scheduled within one hour. Actual rates may vary. ":
          "One-hour GPU orders with estimated fees. No auto-renewal. ")+usage+
          (granted?" "+compute.issue:""));
    }
    text("compute-save",linking?"Verify and reconnect":p.existing_only?"Save and allow new inboxes":
      mail?(p.configured?"Replace inbox key":"Save and enable inboxes"):(p.configured?"Replace key":"Save key"));
    for(const id of ["compute-show","compute-remove","compute-check"])$(id).hidden=!p.configured;
    resourceControls();
  }
  function nextReport(){
    clearTimeout(resourceTimer);
    if(resourceVisible()&&inventory?.servers[$("server").value]?.configured){
      resourceTimer=setTimeout(()=>{
        if(!resourceVisible())return;
        if(requesting||projects.editing()||!$("ssh").hidden||keyEditing()||entry.value||!$("pairing").hidden||!$("compute-secret").hidden)nextReport();
        else resourcesRequest("",true);
      },30000);
    }
  }
  async function resourcesRequest(action="",poll=false){
    if(!resourceVisible()||requesting||!$("ssh").hidden||action&&(!fresh()||!inventory))return;
    if(action==="save"&&formerMember())return;
    if(action!=="save"&&keyEditing())return;
    const server=["pair","revoke"].includes(action), area=server?"servers":"providers";
    if(action&&!server&&(managed(registration())||signup.open&&!signup.hidden))return;
    const target=$(server?"server":"provider"), current=()=>server?target.value:serviceSlot(), slot=current();
    const prev=server?inventory?.servers[slot]:selectedProvider();
    const name=target.selectedOptions[0].textContent+(!server&&mailService()?" · "+$("mail-member").selectedOptions[0].textContent.replace(/ · Saved$/,""):"");
    const file=action==="save"&&target.value==="botsinbox"&&$("inbox-file").files[0];
    const token=file&&tokenFile();
    if(prev?.configured&&["save","pair","revoke","remove"].includes(action)&&
        !confirm(({pair:"Replace the pairing code for ",revoke:prev.mode==="ssh"?"Disconnect and delete the saved login for ":"Revoke reporting for ",save:"Replace the saved key for ",
          remove:"Remove the saved key for "})[action]+name+"?"))return;
    const epoch=++resourceEpoch;
    clearTimeout(resourceTimer);hideResources();
    requesting=true; resourceControls();
    const inline=!!action&&!server&&mailService();
    if(!poll){
      placeStatus(inline);
      text("resource-status",action?"Checking…":"Refreshing…");
    }
    try{
      const payload=action?{action,slot,revision:prev.revision}:null;
      function stillSelected(){
        if(epoch!==resourceEpoch||!resourceVisible())return false;
        if(fresh()&&!formerMember()&&current()===slot&&file===$("inbox-file").files[0]&&
           (!token||token===tokenFile()))return true;
        text("resource-status","Reconnect canceled. Nothing was sent.");
        return false;
      }
      if(file){
        try{
          if(file.size>16384)throw Error();
          const rows=JSON.parse(await file.text());
          const fields=["account_id","address","member_id","name"];
          if(!Array.isArray(rows)||!rows.length||rows.length>64||rows.some(row=>
             !row||Object.keys(row).length!==fields.length||fields.some(k=>typeof row[k]!=="string"||!row[k])||
             !row.address.endsWith("@botsinbox.com")))throw Error();
          if(!stillSelected())return;
          const member=$("mail-member").value;
          if(member&&(rows.length!==1||rows[0].member_id!==member)){
            text("resource-status","Choose a reconnect file for this member only. Nothing was sent.");
            return;
          }
          payload.reconnect=JSON.stringify(rows);
        }catch{
          if(epoch===resourceEpoch)text("resource-status","Choose a Studio reconnect file with member names, IDs and BotsInbox addresses.");
          return;
        }
      }
      if(token){
        // This selection is valid for just this verified reconnect. Never
        // copy it into a form field or fall back to granting provisioning.
        try{
          if(!token.name.endsWith(".token")||token.size>1004)throw Error();
          payload.value=(await token.text()).trim();
          if(!/^[A-Za-z0-9._+/-]{16,1000}={0,2}$/.test(payload.value)||
             /^(-----|ssh-|sr_|sk-|b3BlbnNzaC1rZXkt)/.test(payload.value))throw Error();
        }catch{
          if(epoch===resourceEpoch)text("resource-status","Choose a BotsInbox .token file containing one provider key.");
          return;
        }
        if(!stillSelected())return;
        $("inbox-token").value="";
      }else if(action==="save"){payload.value=$("compute-key").value.trim();$("compute-key").value="";}
      const result=await api(action?"resource":"resources",payload);
      if(!resourceVisible()||epoch!==resourceEpoch)return;
      if(action&&!(action==="revoke"&&!result[area][slot])&&result[area][slot].revision!==prev.revision+(["check","reveal"].includes(action)?0:1))throw Error();
      if(inventory?.providers.clore.revision!==result.providers.clore.revision||
         inventory?.providers.runpod.revision!==result.providers.runpod.revision||
         inventory?.compute?.revision!==result.compute?.revision)$("rent-ok").checked=false;
      inventory={servers:result.servers,providers:result.providers,compute:result.compute,public:result.public,registration:result.registration};
      if(poll&&prev?.revision!==selectedProvider().revision)text("resource-status","");
      syncServers();syncMail();
      let message=({pair:"Paired. Waiting for a report.",revoke:prev?.mode==="ssh"?"Server disconnected.":"Pairing revoked.",save:"Key saved.",
        remove:"Key removed.",reveal:"",check:""})[action]||"";
      if(file){
        if(!result.reconnected)throw Error();
        unconfirmedLink=null;
        $("inbox-file").value="";
        message="Reconnected "+result.reconnected+(result.reconnected===1?" inbox.":" inboxes.");
      }else if(!action&&unconfirmedLink?.slot===slot){
        const provider=selectedProvider();
        if(provider.configured&&provider.existing_only&&provider.revision===unconfirmedLink.revision&&
           unconfirmedLink.file===$("inbox-file").files[0]&&!keyEditing()){
          $("inbox-file").value="";
          message="Existing inboxes only. The connection changed. Check the linked addresses before retrying.";
        }
        unconfirmedLink=null;
      }
      if(action==="check"){
        const c=result.check;
        const one=c.count===1&&!c.more;
        const unit=slot==="runpod"?(one?" pod":" pods"):slot==="clore"?(one?" order":" orders"):(one?" inbox":" inboxes");
        message=(formerMember()?"Former member’s saved key":name)+(c.status==="ok"?" connected · "+c.count+(c.more?"+":"")+unit:
          c.status==="denied"?" denied access. Check the key and its permissions.":" could not be reached. Try again later.");
      }
      if(action==="pair"||action==="reveal"){
        const pair=action==="pair", secret=pair?result.token:result.value;
        if(fresh()&&slot===current()&&secret){
          text(pair?"enrollment":"compute-secret",secret);
          if(pair)$("pairing").hidden=false;
          else $("compute-secret").hidden=$("compute-hide").hidden=false;
          concealTimer=setTimeout(hideResources,Math.min(pair?60000:15000,expires()-Date.now()));
        }else message=pair?"Confirm your account and replace the code.":"Confirm your account to reveal this key.";
      }
      if(!poll)text("resource-status",message);
    }catch(e){
      if(epoch!==resourceEpoch||!resourceVisible())return;
      if(file&&e.status===400){
        text("resource-status","Couldn’t verify all the inboxes. Check the key, team and reconnect file. Nothing was saved.");
        return;
      }
      if(file)unconfirmedLink={slot,revision:prev.revision+1,file};
      placeStatus();
      const pendingImage=!action&&preparation()?.state==="unconfirmed";
      inventory=null;
      text("resource-status",pendingImage?uncertainImage+" Refresh Resources for the latest report.":
        e.status?e.message:"No confirmation. Refresh before trying again.");
    }finally{
      if(epoch===resourceEpoch){
        requesting=false;drawResources(!action&&!poll);nextReport();
        if(inline&&resourceVisible()&&$("resource-status").textContent)$("resource-status").scrollIntoView({block:"nearest"});
      }
    }
  }
  // The toggle event is deferred. Clear the file selection on the closing click.
  $("resources").querySelector("summary").addEventListener("click",()=>{
    if($("resources").open){projects.reset();closeLogin();hideResources();$("inbox-file").value=$("inbox-token").value="";}
  });
  $("resources").ontoggle=()=>{
    if(resourceVisible())resourcesRequest();
    else resetResources();
  };
  for(const id of ["server","provider","mail-member"])$(id).onchange=()=>{
    $("rent-ok").checked=false;
    if(id==="provider"||id==="mail-member"){
      unconfirmedLink=null;
      $("compute-budget").value=$("inbox-file").value=$("inbox-token").value=$("compute-key").value="";
      if(id==="provider"){
        $("mail-member").value="";
        if(inventory)syncMail();
      }
    }
    placeStatus();closeLogin();hideResources();text("resource-status","");drawResources();nextReport();
    if(id==="server"&&$("server").value==="new")showLogin();
  };
  for(const id of ["currency","compute-budget","compute-key"])$(id).addEventListener("input",()=>{
    $("rent-ok").checked=false;
    resourceControls();
  });
  $("rent-ok").onchange=resourceControls;
  $("inbox-file").onchange=()=>{$("inbox-token").value="";hideResources();text("resource-status","");drawResources();};
  $("inbox-token").onchange=()=>{
    if(tokenFile())$("compute-key").value="";
    hideResources();text("resource-status","");drawResources();
  };
  async function rentalPermission(enable){
    const provider=$("provider").value, pod=provider==="runpod";
    if(!resourceVisible()||!inventory?.compute||requesting||!(pod||provider==="clore"))return;
    if(enable&&(!fresh()||!$("rent-ok").checked||$("compute-key").value))return;
    const payload={action:enable?"allow":"disable",revision:inventory.compute.revision};
    if(pod)payload.provider=provider;
    if(enable)Object.assign(payload,{confirm_spend:true,key_revision:inventory.providers[provider].revision,
       currency:pod?"usd":$("currency").value,budget:$("compute-budget").value.trim()});
    const epoch=++resourceEpoch;
    hideResources();requesting=true;$("rent-ok").checked=false;resourceControls();
    try{
      const next=await api("compute",payload);
      if(epoch!==resourceEpoch||!resourceVisible())return;
      if(next.revision!==payload.revision+1||(pod?next.runpod:next.enabled)!==enable)throw Error();
      inventory.compute=next;
      text("resource-status",enable?"Rentals enabled.":"New rentals disabled.");
    }catch(e){
      if(epoch!==resourceEpoch)return;
      inventory=null;
      text("resource-status",e.status?e.message:"Refresh to confirm the current rental permission.");
    }finally{
      if(epoch===resourceEpoch){requesting=false;drawResources();nextReport();}
    }
  }
  $("rent-start").onclick=()=>rentalPermission(true);
  $("rent-off").onclick=()=>rentalPermission(false);
  $("resource-refresh").onclick=()=>resourcesRequest();
  $("compute-key").oninput=()=>{hideResources();resourceControls();};
  $("compute").onsubmit=e=>{e.preventDefault();resourcesRequest("save");};
  $("dismiss-code").onclick=$("compute-hide").onclick=hideResources;
  for(const [id,action] of Object.entries({pair:"pair",revoke:"revoke","compute-check":"check",
    "compute-show":"reveal","compute-remove":"remove"}))$(id).onclick=()=>resourcesRequest(action);
  return {reset:resetResources,hide:hideResources,update};
}
