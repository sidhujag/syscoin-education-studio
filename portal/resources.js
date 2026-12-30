import { $, text, node, elementPlacement, watchReaderScroll, ownedReader } from "./ui.js";
import { projectAccounts } from "./public.js";

export function resourcePanel({api,visible,expires,members}){
  const fresh=()=>expires()>Date.now();
  // Each resource has an independent revision. Never retry a pairing or reveal in the background.
  let inventory=null, resourceEpoch=0, requesting=false, concealTimer, resourceTimer, readingSelector, readingRefresh;
  const refresh=$("resource-refresh"),status=$("resource-status"),help=$("report-help").querySelector(":scope > summary"),serverControl=$("server");
  const tokenFile=()=>$("inbox-token").files[0];
  const keyEditing=()=>!!$("compute-key").value||!!tokenFile();
  const resourceVisible=()=>visible() && !document.hidden && $("resources").open;
  const projects=projectAccounts({members,visible:resourceVisible});
  const serviceSlot=()=>$("provider").value;
  function placeStatus(before=refresh,keepFocus=false){
    const focused=keepFocus&&document.activeElement===status;
    if(status.nextElementSibling!==before)before.before(status);
    if(focused&&document.activeElement!==status)status.focus({preventScroll:true});
  }
  const selectedProvider=()=>inventory?.providers[serviceSlot()]||{revision:0,configured:false};
  const providerIdentity=()=>JSON.stringify([serviceSlot(),selectedProvider().revision]);
  const retiredList=$("retired-mail-items"),removeKey=$("compute-remove"),summary=$("resources").querySelector(":scope > summary");
  const removal=control=>control===removeKey||control.matches("#retired-mail-items button");
  function update(){
    projects.update(inventory?.public);
    // A Settings refresh can retire editing rights without a new report.
    const active=document.activeElement;
    if(!fresh()&&resourceVisible()&&removal(active)){
      const reveal=elementPlacement(active)?.full;
      refresh.focus({preventScroll:true});
      if(reveal&&document.activeElement===refresh)revealResourceControl(refresh);
    }
    resourceControls();
  }
  function drawRetired(wait){
    const previous=new Map([...retiredList.children].map(item=>[item.dataset.permission,item]));
    for(const [slot,p] of Object.entries(inventory?.providers||{})){
      if(!p.retired||!p.configured)continue;
      // A Settings tick can update availability without changing the permission.
      const revision=p.revision,key=JSON.stringify([slot,revision]);
      let item=previous.get(key);
      if(item)previous.delete(key);
      else{
        item=node("p",null,slot+" · Retired connection ");
        item.dataset.permission=key;
        const button=node("button",null,"Remove saved key");
        button.onclick=()=>resourcesRequest("remove",false,{button,slot,revision});
        item.append(button);retiredList.append(item);
      }
      item.querySelector("button").disabled=wait||keyEditing();
    }
    for(const item of previous.values())item.remove();
    $("retired-mail").hidden=!retiredList.childElementCount;
  }
  function closeLogin(){
    const close=()=>{
      if($("ssh").contains(status))placeStatus(refresh,true);
      $("ssh").reset();
      $("ssh").hidden=true;
      $("ssh-open").hidden=false;
      $("ssh-key").value=$("ssh-phrase").value="";
    };
    if($("ssh").contains(status)&&readingRefresh)readingRefresh.relocate(close);
    else close();
  }
  let loginRevision;
  function showLogin(replace=false,focus=false){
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
    $("server-mode-row").hidden=$("server").value!=="new";
    $("server-mode").value="ssh";
    $("ssh-options").hidden=false;
    const login=replace||server?.mode!=="ssh";
    $("ssh-login").hidden=!login;
    $("ssh-replace").hidden=login;
    for(const id of ["ssh-host","ssh-key","ssh-user"])$(id).required=login;
    text("ssh-save",login?"Verify and connect":"Save changes");
    $("ssh-open").hidden=$("report-mode").hidden=true;
    $("ssh").hidden=false;
    hideResources();
    resourceControls();
    if(focus)focusEditor($(replace?"ssh-host":"ssh-label"));
  }
  function syncServers(selected=$("server").value){
    const control=$("server");
    const options=Object.entries(inventory.servers).map(([id,item])=>
      new Option(item.label||id.charAt(0).toUpperCase()+id.slice(1),id));
    control.replaceChildren(...options,new Option("+ Add a server","new"));
    if(selected==="new"||Object.hasOwn(inventory.servers,selected))control.value=selected;
  }
  const saveOrigin=target=>target?.matches("#ssh :is(input,#ssh-save):focus-visible");
  // Keyboard submission can arrive before the browser scrolls a newly
  // focused field or Save into view. Leave later reader movement alone.
  $("ssh").addEventListener("focusin",({target})=>{
    if(saveOrigin(target)&&!elementPlacement(target)?.full)revealResourceControl(target);
  });
  $("server-mode").onchange=()=>{
    const reporter=$("server").value==="new"&&$("server-mode").value==="reporter";
    $("ssh-login").hidden=$("ssh-options").hidden=reporter;
    for(const id of ["ssh-host","ssh-key","ssh-user"])$(id).required=!reporter;
    $("ssh-key").value=$("ssh-phrase").value="";
    text("ssh-save",reporter?"Create pairing code":"Verify and connect");
  };
  async function connectServer(event){
    event.preventDefault();
    if(requesting||!fresh()||!resourceVisible()||!inventory||$("ssh").hidden)return;
    const slot=$("server").value;
    const server=inventory.servers[slot];
    const revision=server?.revision||0, login=!$("ssh-login").hidden;
    const reporter=slot==="new"&&$("server-mode").value==="reporter";
    if(revision!==loginRevision){
      text("resource-status","This server changed while you were editing. Cancel and reopen the editor to review it.");
      return;
    }
    const epoch=++resourceEpoch;
    const payload=reporter?{slot,revision,action:"pair",label:$("ssh-label").value.trim()}:
      {slot,revision,action:login?"connect":"update",unit:$("ssh-unit").value.trim(),
      label:$("ssh-label").value.trim(),jobs:$("ssh-jobs").checked};
    const current=()=>epoch===resourceEpoch&&resourceVisible()&&fresh()&&slot===$("server").value;
    const save=$("ssh-save"), origin=document.activeElement;
    const reader=event.isTrusted&&event.submitter===save&&saveOrigin(origin)?
      ownedReader(origin,{current:()=>epoch===resourceEpoch&&resourceVisible()}):null;
    const busy=()=>{requesting=true;clearTimeout(resourceTimer);resourceControls();};
    placeStatus(save.parentElement);
    text("resource-status",reporter?"Creating pairing code…":login?"Checking the server identity…":"Testing the server…");
    if(reader){readingRefresh=reader;reader.park(status,busy);}
    else busy();
    let clear=false, close=false, selected, outcome, pairing;
    try{
      if(login){
        const file=$("ssh-key").files[0];
        if(!file||file.size>16384||!file.size){
          outcome="Choose a private key file up to 16 KiB.";return;
        }
        const host=$("ssh-host").value.trim();
        const {host_key,fingerprint}=await api("resource",{action:"identify",slot,revision,host});
        if(!current()||!fingerprint||!host_key)return;
        const changed=server?.fingerprint&&server.fingerprint!==fingerprint;
        const warning=changed?"The host key changed. Verify the new key before replacing this login.\n\n":"";
        if(!confirm(warning+"Check the fingerprint for "+host+" with your server administrator.\n\n"+
            fingerprint+"\n\nDoes it match? Confirm to test the login and save the encrypted key for "+payload.label+".")){
          outcome="No login saved.";return;
        }
        Object.assign(payload,{host,username:$("ssh-user").value.trim(),host_key,fingerprint,
          passphrase:$("ssh-phrase").value,key:await file.text()});
        if(!current())return;
      }
      clear=true;
      $("ssh-key").value=$("ssh-phrase").value="";
      if(login){
        const testing=()=>text("resource-status","Testing the server…");
        if(reader)reader.relocate(testing);else testing();
      }
      const result=await api("resource",payload);
      if(!current())return;
      if(result.servers?.[result.selected]?.revision!==revision+1)throw Error();
      if(reporter&&(!/^server-[0-9a-f]{16}$/.test(result.selected)||
          result.servers[result.selected].mode!=="reporter"||
          result.servers[result.selected].label!==payload.label||
          !/^sr_[A-Za-z0-9_-]{43}$/.test(result.token)))throw Error();
      inventory={servers:result.servers,providers:result.providers,compute:result.compute,public:result.public};
      close=true;selected=result.selected;
      if(reporter)pairing=result.token;
      outcome=reporter?"Paired. Waiting for a report.":"SSH login verified. Server saved.";
    }catch(e){
      if(!current())return;
      outcome=e.status?e.message:"No confirmation. Refresh before trying again.";
      if(!e.status||e.status===409){close=true;inventory=null;}
    }finally{
      delete payload.key; delete payload.passphrase;
      if(resourceEpoch===epoch){
        requesting=false;
        if(clear||!fresh())$("ssh-key").value=$("ssh-phrase").value="";
        const finish=()=>{
          if(close||!fresh()){
            // An accepted edit retains the current server control. A refused
            // snapshot must keep its feedback outside the retired editor.
            placeStatus(inventory&&fresh()?$("ssh-open").parentElement:refresh,true);
            closeLogin();
            if(selected!==undefined)syncServers(selected);
          }
          if(outcome!==undefined)text("resource-status",outcome);
          drawResources();
          if(pairing&&fresh()&&resourceVisible()&&selected===$("server").value){
            text("enrollment",pairing);
            $("pairing").hidden=false;
            concealTimer=setTimeout(hideResources,Math.min(60000,expires()-Date.now()));
          }
        };
        if(reader){reader.relocate(finish);reader.beforeApply();}
        else finish();
        nextReport();
      }
      if(reader&&readingRefresh===reader)clearRefreshFocus();
    }
  }
  $("ssh").onsubmit=connectServer;
  const keyboardOwned=e=>e.isTrusted&&e.detail===0&&document.activeElement===e.currentTarget;
  function focusEditor(target){
    if(!resourceVisible()||target.disabled||!target.getClientRects().length)return;
    target.focus({preventScroll:true});
    if(document.activeElement===target&&!elementPlacement(target)?.full)revealResourceControl(target);
  }
  $("ssh-open").onclick=e=>showLogin(false,keyboardOwned(e));
  $("ssh-cancel").onclick=e=>{
    const focused=keyboardOwned(e);closeLogin();drawResources();nextReport();
    if(focused)focusEditor($("ssh-open"));
  };
  $("ssh-replace").onclick=e=>showLogin(true,keyboardOwned(e));
  $("ssh-remove").onclick=()=>resourcesRequest("revoke");
  // A report can confirm capacity, but cannot confirm the outcome of a lost
  // preparation request. Keep that receipt with its server and login revision.
  const preparations=new Map(), prepare=$("prepare-cpu");
  const uncertainImage="Image preparation unconfirmed. Check the server before trying again. No automatic retry.";
  // During a download the original reading can still be visible without its
  // Prepare button. Only that reading can be superseded by a late success.
  const awaitingReport=(s,current)=>current?.state==="ready"&&!s.available&&
    s.last_seen===current.observed&&s.cpu_reason_code==="image_missing";
  function preparation(){
    const slot=$("server").value, s=inventory?.servers[slot], receipt=preparations.get(slot);
    if(!receipt||receipt.until!==expires()||receipt.revision!==s?.revision)return;
    // Capacity limits alone do not contradict a verified image. An overdue
    // report can invalidate it even without advancing last_seen.
    const capacityOnly=s.cpu_reason_code==="capacity_insufficient"||
      s.cpu_reason_code==="capacity_unreported";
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
      // server snapshot without replacing account settings.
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
    clearTimeout(concealTimer);
    $("pairing").hidden=$("compute-secret").hidden=$("compute-hide").hidden=true;
    text("enrollment","");text("compute-secret","");
  }
  function clearSelectorFocus(){
    if(!readingSelector)return;
    const {label,tabIndex,reader}=readingSelector;
    reader.close();
    if(tabIndex===null)label.removeAttribute("tabindex");else label.setAttribute("tabindex",tabIndex);
    readingSelector=null;
  }
  function captureSelectorFocus(poll,epoch){
    const control=document.activeElement;
    if(!poll||control.disabled||!control.getClientRects().length)return;
    const label=removal(control)?control.parentElement:[serverControl,$("provider")].includes(control)&&control.labels[0];
    if(!label)return;
    // A report disables the controls. Park beside the current selection.
    // Retired rows have a distinct button per revision, but Remove key is reused.
    const identity=control===removeKey?providerIdentity:()=>control.value;
    const value=identity(),reader=ownedReader(control,{current:()=>resourceVisible()&&epoch===resourceEpoch});
    if(reader)readingSelector={control,label,same:()=>identity()===value,tabIndex:label.getAttribute("tabindex"),reader};
    return readingSelector;
  }
  function clearRefreshFocus(){
    readingRefresh?.close();readingRefresh=null;
  }
  function revealResourceControl(target){
    target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    const r=target.getBoundingClientRect(),vp=window.visualViewport,top=vp?.offsetTop||0,bottom=vp?top+vp.height:innerHeight;
    const delta=r.top<top?Math.floor(r.top-top):r.bottom>bottom?Math.ceil(r.bottom-bottom):0;
    if(delta&&Math.abs(delta)<=1)scrollBy({top:delta,behavior:"instant"});
  }
  // A focused help summary can survive many reports. Keep actual reader
  // motion across those reports, but never attribute their reflow to input.
  const helpFocused=()=>resourceVisible()&&document.activeElement===help?help:null;
  const helpScroll=watchReaderScroll({events:document,scrollEvents:window,focused:helpFocused,
    position:()=>scrollY,limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight)});
  function captureHelpFocus(){
    const moved=helpScroll.snapshot()===help;
    if(!helpFocused()||!help.getClientRects().length)return;
    return {slot:serverControl.value,reveal:elementPlacement(help)?.full&&!moved};
  }
  function restoreHelpFocus(prior){
    if(!prior||!resourceVisible()||help.getClientRects().length||
       ![help,document.body].includes(document.activeElement))return;
    // A failed report leaves only the read-only Refresh action. An SSH
    // replacement of the same server leaves its original selector.
    if(inventory&&inventory.servers[serverControl.value]?.mode!=="ssh")return;
    const target=inventory&&serverControl.value===prior.slot?serverControl:refresh;
    if(target.disabled||!target.getClientRects().length)return;
    target.focus({preventScroll:true});
    if(prior.reveal&&document.activeElement===target)revealResourceControl(target);
  }
  function resetResources(){
    // Reconfirmation can close an owned request while Settings stays open.
    const pending=readingRefresh||readingSelector?.reader;
    pending?.beforeApply();pending?.handoff(summary);
    projects.reset();clearSelectorFocus();clearRefreshFocus();helpScroll.reset();
    resourceEpoch++;requesting=false;inventory=null;
    placeStatus();
    clearTimeout(resourceTimer);hideResources();closeLogin();
    $("resources").open=false;
    $("compute-key").value=$("inbox-token").value="";
    drawRetired(true);
    $("resource-body").hidden=true;
    $("compute-receipts").open=false;
    drawReceipts([]);
    preparationControls(true);
    for(const id of ["server-state","provider-state","resource-status"])text(id,"");
  }
  function resourceControls(){
    if(!fresh()&&!$("ssh").hidden)closeLogin();
    const editing=!$("ssh").hidden;
    const wait=requesting||!fresh()||!inventory||editing;
    preparationControls(wait);
    for(const el of $("ssh").elements)el.disabled=requesting||!fresh();
    if(!fresh())$("compute-key").value=$("inbox-token").value="";
    $("ssh-open").disabled=$("ssh-remove").disabled=wait||keyEditing();
    for(const id of ["revoke","pair","compute-save","compute-show","compute-remove","compute-check","inbox-token"]){
      $(id).disabled=wait;
    }
    $("compute-key").disabled=wait||!!tokenFile();
    if(!tokenFile()&&!$("compute-key").value.trim())$("compute-save").disabled=true;
    for(const id of ["provider","server","resource-refresh"])$(id).disabled=requesting||editing;
    if(keyEditing()){
      $("provider").disabled=$("compute-show").disabled=$("compute-remove").disabled=$("compute-check").disabled=true;
      $("resource-refresh").disabled=$("pair").disabled=$("revoke").disabled=true;
    }
    drawRetired(wait);
  }
  const receiptStates=new WeakMap();
  function drawReceipts(jobs){
    const list=$("compute-results"),previous=new Map([...list.children].map(row=>[row.dataset.job,row]));
    const active=document.activeElement,focused=active?.closest("#compute-results > details");
    const section=$("compute-receipts"),launcher=section.querySelector(":scope > summary");
    const hidingLauncher=!jobs.length&&!section.hidden&&active===launcher&&launcher.getClientRects().length;
    const nested=focused&&active.parentElement!==focused;
    const visible=el=>{const r=el.getBoundingClientRect();return r.top>=-1&&r.bottom<=innerHeight+1;};
    const focusVisible=focused&&visible(active);
    const rows=jobs.map(job=>{
      const id=String(job.id),old=previous.get(id),prior=receiptStates.get(old);
      const signature=JSON.stringify(job);
      if(prior?.signature===signature)return old;
      const row=node("details");
      row.dataset.job=id;row.open=!!old?.open;
      receiptStates.set(row,{signature,artifact:job.artifact_sha256});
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
        provenance.open=!!old?.querySelector(":scope > details")?.open&&prior?.artifact===job.artifact_sha256;
        provenance.append(node("summary",null,"Run details"),node("code","pin",JSON.stringify({
          inputs:job.inputs,seeds:job.seeds,environment:job.environment,code_commit:job.code_commit,code_sha256:job.code_sha256,
          input_sha256:job.input_sha256,artifact_sha256:job.artifact_sha256,
          fixture:job.fixture,failed_cases:job.failed_cases})));
        row.append(provenance);
      }
      return row;
    });
    const keep=new Set(rows);
    for(const child of [...list.children])if(!keep.has(child))child.remove();
    rows.forEach((row,i)=>{if(list.children[i]!==row)list.insertBefore(row,list.children[i]||null);});
    section.hidden=!jobs.length;
    // Periodic server reports must not close a receipt under inspection or
    // leave keyboard focus in a detached row. Never transfer focus from an
    // old artifact to the detail of a different one.
    if(hidingLauncher&&resourceVisible()){
      const fallback=$("resources").querySelector("summary");
      fallback.focus({preventScroll:true});fallback.scrollIntoView({block:"nearest"});
    }else if(focused&&resourceVisible()){
      const row=rows.find(item=>item.dataset.job===focused.dataset.job);
      const sameArtifact=receiptStates.get(row)?.artifact===receiptStates.get(focused)?.artifact;
      const target=row&&(!nested||sameArtifact)&&row.querySelector(nested?":scope > details > summary":":scope > summary");
      if(document.activeElement!==active||!active.isConnected){
        const fallback=section.hidden?$("resources").querySelector("summary"):launcher;
        const next=target||fallback;
        next.focus({preventScroll:true});
        if(!target||focusVisible)next.scrollIntoView({block:"nearest"});
      }else if(focusVisible&&!visible(active))active.scrollIntoView({block:"nearest"});
    }
  }
  function drawServer(){
    const target=$("server").value, s=inventory.servers[target]||{};
    const ssh=s.mode==="ssh";
    $("report-mode").hidden=ssh||target==="new"||!$("ssh").hidden;
    $("ssh-remove").hidden=!ssh||!$("ssh").hidden;
    text("ssh-open",ssh?"Edit server":target==="new"?"Connect a server":"Connect with SSH");
    // A native select can clip a long team label at narrow or enlarged
    // layouts. Keep the selected identity readable beside the server actions.
    const label=target==="new"?"":$("server").selectedOptions[0]?.textContent||"";
    const identity=[label,s.hostname!==label?s.hostname:""].filter(Boolean),m=s.metrics||{};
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
    text("server-state",[...identity,badge,...detail].join(" · "));
    text("pair",s.configured?"Replace code":"Pair server");
    $("revoke").hidden=!s.configured;
    text("reporter","python3 scripts/studio_reporter.py --slot "+target+" --origin "+location.origin);
  }
  function drawResources(projectMotion){
    projects.draw(inventory?.public,projectMotion);
    drawReceipts(inventory?.compute?.jobs||[]);
    $("resource-body").hidden=!inventory;
    if(!inventory){resourceControls();return;}
    drawServer();
    const provider=$("provider").value, p=selectedProvider();
    text("provider-state",p.configured?"Saved "+p.hint+(p.existing_only?" · Existing inboxes only":""):"No key saved");
    const pod=provider==="runpod";
    text("provider-help",pod?"Check access lists pods. Studio does not automatically rent compute.":"Check access lists orders. Studio does not automatically rent compute.");
    text("compute-save",p.configured?"Replace key":"Save key");
    for(const id of ["compute-show","compute-remove","compute-check"])$(id).hidden=!p.configured;
    resourceControls();
  }
  function nextReport(){
    clearTimeout(resourceTimer);
    if(resourceVisible()&&inventory?.servers[$("server").value]?.configured){
      resourceTimer=setTimeout(()=>{
        if(!resourceVisible())return;
        if(requesting||!$("ssh").hidden||keyEditing()||!$("pairing").hidden||!$("compute-secret").hidden)nextReport();
        else resourcesRequest("",true);
      },30000);
    }
  }
  async function resourcesRequest(action="",poll=false,retired=null){
    if(!resourceVisible()||requesting||!$("ssh").hidden||action&&(!fresh()||!inventory))return;
    if(action!=="save"&&keyEditing())return;
    const server=["pair","revoke"].includes(action), area=server?"servers":"providers";
    const target=$(server?"server":"provider"), current=()=>server?target.value:serviceSlot(), slot=retired?.slot??current();
    const prev=retired?inventory.providers[slot]:server?inventory?.servers[slot]:selectedProvider();
    const name=target.selectedOptions[0].textContent;
    const token=action==="save"?tokenFile():undefined;
    const reportStatus=poll&&document.activeElement===status&&$("resource-body").contains(status)&&!!status.textContent;
    const origin=action==="remove"?retired?.button||removeKey:action==="check"?$("compute-check"):!action&&!poll?refresh:reportStatus?status:null;
    if(action==="remove"){
      const ready=()=>prev?.configured&&inventory?.providers[slot]===prev&&!requesting&&resourceVisible()&&fresh()&&
        !keyEditing()&&!origin.disabled&&(retired?retiredList.contains(origin)&&prev.retired&&prev.revision===retired.revision:current()===slot);
      const question=retired?"Remove the retired saved key for "+slot+"?":"Remove the saved key for "+name+"?";
      if(!ready()||!confirm(question)||!ready())return;
    }else if(prev?.configured&&["save","pair","revoke"].includes(action)&&
        !confirm(({pair:"Replace the pairing code for ",revoke:prev.mode==="ssh"?"Disconnect and delete the saved login for ":"Revoke reporting for ",
          save:"Replace the saved key for "})[action]+name+"?"))return;
    const epoch=++resourceEpoch;
    let projectReader=projects.watchReader(),projectMotion;
    const captureProjectMotion=()=>{
      if(!projectReader)return;
      projectMotion=projectReader.focused();projectReader.close();projectReader=null;
    };
    const readFocus=origin?ownedReader(origin,{current:()=>resourceVisible()&&epoch===resourceEpoch}):null;
    clearTimeout(resourceTimer);hideResources();
    const parked=captureSelectorFocus(poll,epoch);
    const busy=()=>{requesting=true;resourceControls();};
    if(!poll){placeStatus(action==="check"?$("compute").querySelector(".buttons"):refresh);text("resource-status",action?"Checking…":"Refreshing…");}
    if(readFocus){
      readingRefresh=readFocus;readFocus.park(status,busy);
    }else if(parked)parked.reader.park(parked.label,busy);
    else busy();
    let helpFocus,selectorFocused,revealCheck=false,reportRefused=false,reportMessage;
    // Sample the reader's actual viewport before the response changes the
    // status or collapses/restores the resource body.
    const captureViewport=()=>{
      captureProjectMotion();
      if(!reportRefused&&readFocus?.beforeApply()&&action==="check")revealCheck=true;
      parked?.reader.beforeApply();
      selectorFocused??=parked&&document.activeElement===parked.label;
      if(poll)helpFocus??=captureHelpFocus();
    };
    try{
      const payload=action?{action,slot,revision:prev.revision}:null;
      function stillSelected(){
        if(epoch!==resourceEpoch||!resourceVisible())return false;
        if(fresh()&&current()===slot&&
           selectedProvider().revision===prev.revision&&token===tokenFile())return true;
        text("resource-status","Key save canceled. Nothing was sent.");
        return false;
      }
      if(token){
        // Read the selected credential only for this explicit save.
        // Never copy the key into the form or reveal an existing saved key.
        try{
          if(!token.name.endsWith(".token")||token.size>1004)throw Error();
          payload.value=(await token.text()).trim();
          if(!/^[A-Za-z0-9._+/-]{16,1000}={0,2}$/.test(payload.value)||
             /^(-----|ssh-|sr_|sk-|b3BlbnNzaC1rZXkt)/.test(payload.value))throw Error();
        }catch{
          if(epoch===resourceEpoch)text("resource-status","Choose a .token file containing one provider API key.");
          return;
        }
        if(!stillSelected())return;
        $("inbox-token").value="";
      }else if(action==="save"){payload.value=$("compute-key").value.trim();$("compute-key").value="";}
      const result=await api(action?"resource":"resources",payload);
      if(!resourceVisible()||epoch!==resourceEpoch)return;
      captureViewport();
      if(retired){if(!result.providers||Object.hasOwn(result.providers,slot))throw Error();}
      else if(action&&!(action==="revoke"&&!result[area][slot])&&result[area][slot].revision!==prev.revision+(["check","reveal"].includes(action)?0:1))throw Error();
      inventory={servers:result.servers,providers:result.providers,compute:result.compute,public:result.public};
      if(poll&&prev?.revision!==selectedProvider().revision)text("resource-status","");
      syncServers();
      let message=({pair:"Paired. Waiting for a report.",revoke:prev?.mode==="ssh"?"Server disconnected.":"Pairing revoked.",save:"Key saved.",
        remove:retired?"Retired permission removed.":"Key removed.",reveal:"",check:""})[action]||"";
      if(action==="check"){
        const c=result.check;
        const one=c.count===1&&!c.more;
        const unit=slot==="runpod"?(one?" pod":" pods"):(one?" order":" orders");
        message=name+(c.status==="ok"?" connected · "+c.count+(c.more?"+":"")+unit:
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
      // A failed check hides its form. Move its existing status outside while
      // retaining only the current reader, before sampling the final handoff.
      reportRefused=reportStatus;
      if(action==="check"){
        if(readFocus)readFocus.relocate(()=>placeStatus(refresh,true));
        else placeStatus(refresh,true);
      }
      captureViewport();
      if(!reportRefused)placeStatus();
      const pendingImage=!action&&preparation()?.state==="unconfirmed";
      inventory=null;
      const message=pendingImage?uncertainImage+" Refresh Resources for the latest report.":
        retired?"No confirmation. Refresh Resources before trying again.":
        e.status?e.message:action?"No confirmation. Refresh before trying again.":"Could not load Resources. Refresh to try again.";
      if(reportRefused)reportMessage=message;
      else text("resource-status",message);
    }finally{
      captureProjectMotion();
      if(epoch===resourceEpoch){
        requesting=false;
        if(reportRefused){
          // Keep the exact surviving receipt through the whole refusal,
          // including the native clamp when the previous body is hidden.
          const apply=()=>{placeStatus(refresh,true);text("resource-status",reportMessage);drawResources(projectMotion);};
          if(readFocus){readFocus.relocate(apply);readFocus.beforeApply();}
          else apply();
        }else drawResources(projectMotion);
        if(parked&&readingSelector===parked){
          const same=parked.control.isConnected&&!parked.control.disabled&&parked.same()&&parked.control.getClientRects().length;
          // A removed server or failed read must never move focus to an
          // unrelated selected value. Use the visible, read-only retry.
          const next=same?parked.control:refresh;
          parked.reader.handoff(next);
          // A deliberate later focus on this temporary label does not revive
          // its old reveal ownership, but removing tabindex must not lose it.
          if(selectorFocused&&resourceVisible()&&[parked.label,document.body].includes(document.activeElement)&&
             (document.activeElement===parked.label||!parked.label.getClientRects().length)&&
             !next.disabled&&next.getClientRects().length)next.focus({preventScroll:true});
          clearSelectorFocus();
        }
        if(readingRefresh===readFocus){
          const same=action==="check"&&inventory&&current()===slot&&selectedProvider().revision===prev.revision&&
            !origin.hidden&&!origin.disabled;
          // A healthy passive report is not a new action: leave the reader
          // alone. Only its refusal relocates the same current receipt.
          const next=reportStatus?(reportRefused&&!elementPlacement(status)?.full?status:null):same?origin:refresh;
          readFocus?.handoff(next);
          // When the reader still owns a Check, keep its result and the
          // current action together whenever both fit in this viewport.
          const place=revealCheck&&document.activeElement===next&&elementPlacement(next);
          if(place){
            const {rect,clip}=place,feedback=status.getBoundingClientRect();
            const top=Math.min(rect.top,feedback.top),bottom=Math.max(rect.bottom,feedback.bottom);
            if(bottom-top<=clip.bottom-clip.top){
              const delta=top<clip.top?Math.floor(top-clip.top):bottom>clip.bottom?Math.ceil(bottom-clip.bottom):0;
              if(delta)scrollBy({top:delta,behavior:"instant"});
            }
          }
        }
        restoreHelpFocus(helpFocus);
        if(poll)helpScroll.snapshot(); // Rebase an ongoing gesture after the report layout.
        nextReport();
      }
      if(readFocus&&readingRefresh===readFocus)clearRefreshFocus();
    }
  }
  // The toggle event is deferred. Clear the file selection on the closing click.
  summary.addEventListener("keydown",e=>{
    if(e.repeat&&(e.key==="Enter"||e.key===" "))e.preventDefault();
  });
  summary.addEventListener("click",()=>{
    if($("resources").open){projects.reset();closeLogin();hideResources();$("inbox-token").value="";}
  });
  $("resources").ontoggle=()=>{
    if(resourceVisible())resourcesRequest();
    else resetResources();
  };
  let serverKeyboard=false;
  serverControl.addEventListener("keydown",e=>{serverKeyboard=e.isTrusted&&!e.isComposing&&e.key!=="Tab"&&e.key!=="Escape";});
  for(const type of ["pointerdown","blur"])serverControl.addEventListener(type,()=>{serverKeyboard=false;});
  for(const id of ["server","provider"])$(id).onchange=e=>{
    const adding=id==="server"&&serverControl.value==="new";
    const focus=adding&&e.isTrusted&&serverKeyboard&&document.activeElement===serverControl;
    if(id==="server")serverKeyboard=false;
    if(id==="provider")$("inbox-token").value=$("compute-key").value="";
    placeStatus();closeLogin();hideResources();text("resource-status","");drawResources();nextReport();
    if(adding)showLogin(false,focus);
  };
  $("inbox-token").onchange=()=>{
    if(tokenFile())$("compute-key").value="";
    hideResources();text("resource-status","");drawResources();
  };
  $("resource-refresh").onclick=()=>resourcesRequest();
  $("compute-key").oninput=()=>{hideResources();resourceControls();};
  $("compute").onsubmit=e=>{e.preventDefault();resourcesRequest("save");};
  $("dismiss-code").onclick=$("compute-hide").onclick=hideResources;
  // Pointer release can still click the same button after a report replaces the key.
  let pressedKey;
  removeKey.onpointerdown=()=>{pressedKey=providerIdentity();};
  removeKey.onclick=e=>{
    const changed=e.detail&&pressedKey&&pressedKey!==providerIdentity();
    pressedKey=null;
    if(!changed)resourcesRequest("remove");
  };
  for(const [id,action] of Object.entries({pair:"pair",revoke:"revoke","compute-check":"check",
    "compute-show":"reveal"}))$(id).onclick=()=>resourcesRequest(action);
  return {reset:resetResources,hide:hideResources,update};
}
