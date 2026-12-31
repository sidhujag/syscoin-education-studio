import { $, text, node, elementPlacement, watchReaderScroll, ownedReader, identitySuffixes, authoredDisplayName, line } from "./ui.js";

const addServerLabel="+ Add a server";
// A provider token has up to 1,000 core characters and optional padding.
const validProviderKey=value=>/^[A-Za-z0-9._+/-]{16,1000}={0,2}$/.test(value)&&
  !/^(-----|ssh-|sr_|sk-|b3BlbnNzaC1rZXkt)/.test(value);
const serverLabel=(id,item)=>id==="new"?"":item?.label||id.charAt(0).toUpperCase()+id.slice(1);
function serverLabels(servers){
  const rows=Object.entries(servers).map(([id,item])=>({id,label:serverLabel(id,item)}));
  const marks=identitySuffixes([...rows].sort((a,b)=>a.id<b.id?-1:a.id>b.id?1:0),
    row=>row.label,row=>row.id,{reserved:[["new",addServerLabel]]});
  return new Map(rows.map(row=>[row.id,line(authoredDisplayName(row.label),marks.get(row.id))]));
}

export function resourcePanel({api,visible,expires}){
  const fresh=()=>expires()>Date.now();
  // Each resource has an independent revision. Never retry a pairing or reveal in the background.
  let inventory=null, resourceEpoch=0, requesting=false, concealTimer, resourceTimer, readingControl, readingRefresh;
  const refresh=$("resource-refresh"),status=$("resource-status"),help=$("report-help").querySelector(":scope > summary"),serverControl=$("server");
  const tokenFile=()=>$("inbox-token").files[0];
  const keyInput=$("compute-key"),keyHint=$("compute-key-hint");
  // Keep the native validity check, but show the error beside the field.
  // The browser bubble can cover Save during subsequent edits.
  keyInput.oninvalid=event=>{
    if(keyInput.validity.customError){event.preventDefault();keyInput.focus();}
  };
  function checkedTypedKey(){
    const value=keyInput.value.trim(),valid=validProviderKey(value);
    const hint=keyInput.value&&!valid?"Enter one provider API key with up to 1,000 characters plus optional padding.":"";
    keyInput.setCustomValidity(hint);
    if(hint)keyInput.setAttribute("aria-invalid","true");else keyInput.removeAttribute("aria-invalid");
    if(keyHint.textContent!==hint)keyHint.textContent=hint;
    return valid?value:null;
  }
  const keyEditing=()=>!!keyInput.value||!!tokenFile();
  const resourceVisible=()=>visible() && !document.hidden && $("resources").open;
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
  function captureFocus(){
    const control=document.activeElement;
    return resourceVisible()&&$("resources").contains(control)?{control,reveal:elementPlacement(control)?.full}:null;
  }
  function update(prior){
    // A Settings refresh can retire editing rights without a new report.
    const active=document.activeElement;
    const retiring=!fresh()&&resourceVisible()&&$("resources").contains(active)&&
      active.matches("button,input,select,textarea");
    // A newly shown confirmation notice may reflow an otherwise visible
    // reader before its editing rights are retired. Keep that same visit.
    const reveal=retiring&&(prior?.control===active?prior.reveal:elementPlacement(active)?.full);
    if(retiring&&removal(active)){
      refresh.focus({preventScroll:true});
      if(reveal&&document.activeElement===refresh)revealResourceControl(refresh);
    }
    resourceControls();
    // Expiry can close the editor or disable a provider control. Refresh
    // may only become available after that reconciliation clears the form.
    if(retiring&&resourceVisible()&&[active,document.body].includes(document.activeElement)&&
       (active.disabled||!active.getClientRects().length)){
      const next=[refresh,$("reauth").querySelector("a"),summary]
        .find(el=>!el.disabled&&el.getClientRects().length);
      next?.focus({preventScroll:true});
      if(next&&reveal&&document.activeElement===next&&!elementPlacement(next)?.full)
        revealResourceControl(next);
    }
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
  // The server counts trimmed Unicode codepoints, not UTF-16 code units.
  function checkServerLabel(){
    const input=$("ssh-label");
    // Preserve the existing outbound trim, then account for Python strip's
    // additional edge whitespace (including U+001C–1F).
    const value=input.value.trim(),space=/[\p{White_Space}\x1c-\x1f]/u;
    let start=0,end=value.length;
    while(start<end&&space.test(value[start]))start++;
    while(end>start&&space.test(value[end-1]))end--;
    const label=value.slice(start,end);
    input.setCustomValidity([...label].length>47?"Use up to 47 characters.":"");
    return input.validity.customError?null:label;
  }
  $("ssh-label").addEventListener("input",checkServerLabel);
  function closeLogin(){
    const close=()=>{
      if($("ssh").contains(status))placeStatus(refresh,true);
      $("ssh").reset();
      checkServerLabel();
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
      $("ssh-label").value=serverLabel($("server").value,server);
      checkServerLabel();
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
    const labels=[...serverLabels(inventory.servers),["new",addServerLabel]],options=control.options;
    // A capacity report does not change a current server choice. Retain the
    // exact native choices only while the complete projected inventory agrees.
    if(options.length!==labels.length||labels.some(([id,label],i)=>{
      const option=options[i];
      return option.value!==id||option.textContent!==label||option.disabled||option.defaultSelected||option.hasAttribute("label");
    }))control.replaceChildren(...labels.map(([id,label])=>new Option(label,id)));
    if(selected==="new"||Object.hasOwn(inventory.servers,selected))control.value=selected;
    else control.selectedIndex=0;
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
    const label=checkServerLabel();
    if(label===null){$("ssh-label").reportValidity();return;}
    const epoch=++resourceEpoch;
    const payload=reporter?{slot,revision,action:"pair",label}:
      {slot,revision,action:login?"connect":"update",unit:$("ssh-unit").value.trim(),
      label,jobs:$("ssh-jobs").checked};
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
      inventory={servers:result.servers,providers:result.providers};
      close=true;selected=result.selected;
      if(reporter)pairing=result.token;
      outcome=reporter?"Paired. Waiting for a report.":"SSH login verified. Server saved.";
    }catch(e){
      if(!current())return;
      // Once the write is dispatched, a gateway or interrupted receipt
      // cannot establish that a new server was not created. Its one-time
      // pairing code is not recoverable by re-sending the enrollment.
      const uncertain=clear&&(!e.status||e.status>=500||[408,429].includes(e.status));
      outcome=uncertain||!e.status?"No confirmation. Refresh before trying again.":e.message;
      if(uncertain||!e.status||e.status===409){close=true;inventory=null;}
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
  function clearControlFocus(){
    if(!readingControl)return;
    const {label,tabIndex,reader}=readingControl;
    reader.close();
    if(tabIndex===null)label.removeAttribute("tabindex");else label.setAttribute("tabindex",tabIndex);
    readingControl=null;
  }
  function captureControlFocus(poll,epoch){
    const control=document.activeElement;
    if(!poll||control.disabled||!control.getClientRects().length)return;
    const selector=control===serverControl||control===$("provider");
    const serverAction=["ssh-open","ssh-remove","pair","revoke","prepare-cpu"].includes(control.id);
    const providerAction=["compute-check","compute-show","compute-key","inbox-token"].includes(control.id);
    const label=removal(control)?control.parentElement:selector?control.labels[0]:control===refresh?$("resources").querySelector(":scope > p"):
      serverAction?$("server-state"):providerAction?(control.id==="compute-key"?control.labels[0]:$("provider-state")):null;
    if(!label)return;
    // A report disables the controls. Park beside the exact current reader.
    // Reused action buttons must not retarget a replacement server or key.
    const identity=control===removeKey||providerAction?providerIdentity:serverAction?()=>{
      const slot=serverControl.value,item=inventory?.servers[slot];
      return JSON.stringify([slot,item?.revision,item?.mode]);
    }:()=>control.value;
    const value=identity(),reader=ownedReader(control,{current:()=>resourceVisible()&&epoch===resourceEpoch});
    if(reader)readingControl={control,label,same:()=>identity()===value,tabIndex:label.getAttribute("tabindex"),reader};
    return readingControl;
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
    return {slot:serverControl.value,reveal:elementPlacement(help)?.full&&!moved,position:moved?scrollY:null};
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
    if(document.activeElement!==target)return;
    if(prior.position!==null&&scrollY!==prior.position)
      scrollTo({top:prior.position,behavior:"instant"});
    else if(prior.reveal)revealResourceControl(target);
  }
  function resetResources(){
    // Reconfirmation can close an owned request while Settings stays open.
    const pending=readingRefresh||readingControl?.reader;
    pending?.beforeApply();pending?.handoff(summary);
    clearControlFocus();clearRefreshFocus();helpScroll.reset();
    resourceEpoch++;requesting=false;inventory=null;
    placeStatus();
    clearTimeout(resourceTimer);hideResources();closeLogin();
    $("resources").open=false;
    $("compute-key").value=$("inbox-token").value="";
    checkedTypedKey();
    drawRetired(true);
    $("resource-body").hidden=true;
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
    checkedTypedKey();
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
  function drawServer(){
    const target=$("server").value, s=inventory.servers[target]||{};
    const ssh=s.mode==="ssh";
    $("report-mode").hidden=ssh||target==="new"||!$("ssh").hidden;
    $("ssh-remove").hidden=!ssh||!$("ssh").hidden;
    text("ssh-open",ssh?"Edit server":target==="new"?"Connect a server":"Connect with SSH");
    // A native select can clip a long team label at narrow or enlarged
    // layouts. Keep the selected identity readable beside the server actions.
    const label=target==="new"?"":$("server").selectedOptions[0]?.textContent||"";
    const identity=[label,s.hostname!==serverLabel(target,s)?s.hostname:""].filter(Boolean),m=s.metrics||{};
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
  function drawResources(){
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
    const typed=action==="save"&&!token?checkedTypedKey():null;
    if(action==="save"&&!token&&!typed){keyInput.reportValidity();return;}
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
    if(action==="save"&&!token&&checkedTypedKey()!==typed)return;
    const epoch=++resourceEpoch;
    const readFocus=origin?ownedReader(origin,{current:()=>resourceVisible()&&epoch===resourceEpoch}):null;
    clearTimeout(resourceTimer);hideResources();
    const parked=captureControlFocus(poll,epoch);
    const busy=()=>{requesting=true;resourceControls();};
    if(!poll){placeStatus(action==="check"?$("compute").querySelector(".buttons"):refresh);text("resource-status",action?"Checking…":"Refreshing…");}
    if(readFocus){
      readingRefresh=readFocus;readFocus.park(status,busy);
    }else if(parked)parked.reader.park(parked.label,busy);
    else busy();
    let helpFocus,parkedFocused,revealCheck=false,reportRefused=false,reportMessage;
    // Sample the reader's actual viewport before the response changes the
    // status or collapses/restores the resource body.
    const captureViewport=()=>{
      if(!reportRefused&&readFocus?.beforeApply()&&action==="check")revealCheck=true;
      parked?.reader.beforeApply();
      parkedFocused??=parked&&document.activeElement===parked.label;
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
          if(!validProviderKey(payload.value))throw Error();
        }catch{
          if(epoch===resourceEpoch)text("resource-status","Choose a .token file containing one provider API key.");
          return;
        }
        if(!stillSelected())return;
        $("inbox-token").value="";
      }else if(action==="save"){
        // A replace confirmation can outlive the recent authorization.
        // The busy-state controls may already have cleared the draft.
        if(!stillSelected()||checkedTypedKey()!==typed)return;
        payload.value=typed;keyInput.value="";checkedTypedKey();
      }
      const result=await api(action?"resource":"resources",payload);
      if(!resourceVisible()||epoch!==resourceEpoch)return;
      captureViewport();
      if(retired){if(!result.providers||Object.hasOwn(result.providers,slot))throw Error();}
      else if(action&&!(action==="revoke"&&!result[area][slot])&&result[area][slot].revision!==prev.revision+(["check","reveal"].includes(action)?0:1))throw Error();
      inventory={servers:result.servers,providers:result.providers};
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
      if(epoch===resourceEpoch){
        requesting=false;
        if(reportRefused){
          // Keep the exact surviving receipt through the whole refusal,
          // including the native clamp when the previous body is hidden.
          const apply=()=>{placeStatus(refresh,true);text("resource-status",reportMessage);drawResources();};
          if(readFocus){readFocus.relocate(apply);readFocus.beforeApply();}
          else apply();
        }else drawResources();
        if(parked&&readingControl===parked){
          const same=parked.control.isConnected&&!parked.control.disabled&&parked.same()&&parked.control.getClientRects().length;
          // A removed server or failed read must never move focus to an
          // unrelated selected value. Use the visible, read-only retry.
          const next=same?parked.control:refresh;
          parked.reader.handoff(next);
          // A deliberate later focus on this temporary label does not revive
          // its old reveal ownership, but removing tabindex must not lose it.
          if(parkedFocused&&resourceVisible()&&[parked.label,document.body].includes(document.activeElement)&&
             (document.activeElement===parked.label||!parked.label.getClientRects().length)&&
             !next.disabled&&next.getClientRects().length)next.focus({preventScroll:true});
          clearControlFocus();
        }
        if(readingRefresh===readFocus){
          const same=action==="check"&&inventory&&current()===slot&&selectedProvider().revision===prev.revision&&
            !origin.hidden&&!origin.disabled;
          // A healthy passive report is not a new action: leave the reader
          // alone. Only its refusal relocates the same current receipt.
          const next=reportStatus?(reportRefused&&!elementPlacement(status)?.full?status:null):same?origin:refresh;
          readFocus?.handoff(next);
          // A later focus on the temporary Refresh status is a new reader
          // choice. If success empties that exact label, keep keyboard
          // context on the current Refresh without reviving its old reveal.
          if(!action&&!poll&&readFocus&&resourceVisible()&&document.activeElement===status&&
             !status.textContent&&!refresh.disabled&&refresh.getClientRects().length)
            refresh.focus({preventScroll:true});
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
    if($("resources").open){closeLogin();hideResources();$("inbox-token").value="";}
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
  return {reset:resetResources,hide:hideResources,update,captureFocus};
}
