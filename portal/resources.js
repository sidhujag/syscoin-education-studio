import { $, text } from "./ui.js";

export function resourcePanel({api,visible,expires}){
  const fresh=()=>expires()>Date.now();
  // Each resource has an independent revision. Never retry a pairing or reveal in the background.
  let inventory=null, resourceEpoch=0, requesting=false, concealTimer, resourceTimer;
  const resourceVisible=()=>visible() && !document.hidden && $("resources").open;
  function hideResources(){
    clearTimeout(concealTimer);
    $("pairing").hidden=$("compute-secret").hidden=$("compute-hide").hidden=true;
    text("enrollment","");text("compute-secret","");
  }
  function resetResources(){
    resourceEpoch++;requesting=false;inventory=null;
    clearTimeout(resourceTimer);hideResources();
    $("resources").open=false;
    $("rent-ok").checked=false;$("compute-budget").value="";
    $("compute-key").value="";
    $("resource-body").hidden=true;
    for(const id of ["server-state","provider-state","resource-status"])text(id,"");
  }
  function resourceControls(){
    const wait=requesting||!fresh()||!inventory;
    for(const id of ["revoke","pair","compute-save","compute-show","compute-remove","compute-check","compute-key"]){
      $(id).disabled=wait;
    }
    if(!fresh())$("compute-key").value="";
    for(const id of ["provider","server","resource-refresh"])$(id).disabled=requesting;
    $("rent-off").disabled=requesting;
    $("rent-start").disabled=wait||!$("rent-ok").checked||!!$("compute-key").value;
    for(const id of ["rent-ok","currency","compute-budget"])$(id).disabled=wait||!!$("compute-key").value;
    if($("compute-key").value){
      $("provider").disabled=$("compute-show").disabled=$("compute-remove").disabled=$("compute-check").disabled=true;
      $("resource-refresh").disabled=$("pair").disabled=$("revoke").disabled=true;
    }
  }
  function drawResources(){
    $("resource-body").hidden=!inventory;
    if(!inventory){resourceControls();return;}
    const target=$("server").value, provider=$("provider").value;
    const s=inventory.servers[target], p=inventory.providers[provider];
    const label=s.hostname?s.hostname+" · ":"", m=s.metrics||{};
    const detail=[];
    if(s.online){
      if(m.cores)detail.push(m.cores+" CPUs");
      if(m.load100!=null)detail.push("load "+(m.load100/100).toFixed(2));
      if(m.ram_available_mib!=null)detail.push((m.ram_available_mib/1024).toFixed(1)+" GiB RAM available");
      if(m.disk_free_mib!=null)detail.push((m.disk_free_mib/1024).toFixed(1)+" GiB disk free");
    }
    const badge=!s.configured?"Unpaired":!s.last_seen?"Waiting for first report":
      (s.online?"Reporting":"Report overdue")+" · "+new Date(s.last_seen*1000).toLocaleTimeString();
    text("server-state",label+[badge,...detail].join(" · "));
    text("pair",s.configured?"Replace code":"Pair server");
    $("revoke").hidden=!s.configured;
    text("reporter","python3 scripts/studio_reporter.py --slot "+target+" --origin "+location.origin);
    text("provider-state",p.configured?"Saved "+p.hint:"No key saved");
    const mail=provider==="agentmail"||provider==="botsinbox";
    text("provider-help",mail?"Members can request their own inbox on this account. While work runs, Studio creates and checks inboxes within your provider plan. Provider limits and charges apply.":
      provider==="runpod"?"Check access lists pods. A key with pods:read is enough.":
      "Checking access lists orders. Rentals also need order creation permission.");
    const compute=inventory.compute;
    $("rent").hidden=provider!=="clore"||!p.configured||!compute;
    if(!$("rent").hidden){
      text("rent-state",compute.enabled?"Enabled":"Off");
      $("rent-enable").hidden=compute.enabled;
      $("rent-off").hidden=!compute.enabled;
      const active=compute.leases?.[0];
      const usage=active?" Latest order · "+active.state+" · estimated "+active.amount+" "+active.currency.toUpperCase()+".":"";
      text("rent-note",compute.enabled?
        (compute.allowance?compute.allowance+" "+compute.currency.toUpperCase()+" rolling estimate. ":"Uses the available "+compute.currency.toUpperCase()+" balance. ")+
        "Existing rentals end after their one-hour term."+usage+" "+compute.issue:
        "The team reuses capacity before choosing a low-cost one-hour rental. No auto-renewal. Allowances include estimated fees."+usage);
    }
    text("compute-save",mail?(p.configured?"Replace inbox key":"Save and enable inboxes"):(p.configured?"Replace key":"Save key"));
    for(const id of ["compute-show","compute-remove","compute-check"])$(id).hidden=!p.configured;
    resourceControls();
  }
  function nextReport(){
    clearTimeout(resourceTimer);
    if(resourceVisible()&&inventory?.servers[$("server").value]?.configured){
      resourceTimer=setTimeout(()=>{
        if(!resourceVisible())return;
        if(requesting||$("compute-key").value||!$("pairing").hidden||!$("compute-secret").hidden)nextReport();
        else resourcesRequest("",true);
      },30000);
    }
  }
  async function resourcesRequest(action="",poll=false){
    if(!resourceVisible()||requesting||action&&(!fresh()||!inventory))return;
    if(action!=="save"&&$("compute-key").value)return;
    const server=["pair","revoke"].includes(action), area=server?"servers":"providers";
    const target=$(server?"server":"provider"), slot=target.value;
    const prev=inventory?.[area][slot], name=target.selectedOptions[0].textContent;
    if(prev?.configured&&["save","pair","revoke","remove"].includes(action)&&
        !confirm(({pair:"Replace the pairing code for ",revoke:"Revoke reporting for ",save:"Replace the saved key for ",
          remove:"Remove the saved key for "})[action]+name+"?"))return;
    const epoch=++resourceEpoch;
    clearTimeout(resourceTimer);hideResources();
    requesting=true; resourceControls();
    if(!poll)text("resource-status",action?"Checking…":"Refreshing…");
    try{
      const payload=action?{action,slot,revision:prev.revision}:null;
      if(action==="save"){payload.value=$("compute-key").value.trim();$("compute-key").value="";}
      const result=await api(action?"resource":"resources",payload);
      if(!resourceVisible()||epoch!==resourceEpoch)return;
      if(action&&result[area][slot].revision!==prev.revision+(["check","reveal"].includes(action)?0:1))throw Error();
      if(inventory?.providers.clore.revision!==result.providers.clore.revision||
         inventory?.compute?.revision!==result.compute?.revision)$("rent-ok").checked=false;
      inventory={servers:result.servers,providers:result.providers,compute:result.compute};
      let message=({pair:"Paired. Waiting for a report.",revoke:"Pairing revoked.",save:"Key saved.",
        remove:"Key removed.",reveal:"",check:""})[action]||"";
      if(action==="check"){
        const c=result.check;
        message=name+(c.status==="ok"?" connected · "+c.count+(c.more?"+":"")+(slot==="runpod"?" pods":slot==="clore"?" orders":" inboxes"):
          c.status==="denied"?" denied access. Check the key and its permissions.":" could not be reached. Try again later.");
      }
      if(action==="pair"||action==="reveal"){
        const pair=action==="pair", secret=pair?result.token:result.value;
        if(fresh()&&slot===target.value&&secret){
          text(pair?"enrollment":"compute-secret",secret);
          if(pair)$("pairing").hidden=false;
          else $("compute-secret").hidden=$("compute-hide").hidden=false;
          concealTimer=setTimeout(hideResources,Math.min(pair?60000:15000,expires()-Date.now()));
        }else message=pair?"Confirm your account and replace the code.":"Confirm your account to reveal this key.";
      }
      if(!poll)text("resource-status",message);
    }catch(e){
      if(epoch!==resourceEpoch||!resourceVisible())return;
      inventory=null;
      text("resource-status",e.status?e.message:"No confirmation. Refresh before trying again.");
    }finally{
      if(epoch===resourceEpoch){
        requesting=false;drawResources();nextReport();
      }
    }
  }
  $("resources").ontoggle=()=>{
    if(resourceVisible())resourcesRequest();
    else resetResources();
  };
  for(const id of ["server","provider"])$(id).onchange=()=>{
    $("rent-ok").checked=false;
    hideResources();text("resource-status","");drawResources();nextReport();
  };
  for(const id of ["currency","compute-budget","compute-key"])$(id).addEventListener("input",()=>{
    $("rent-ok").checked=false;
    resourceControls();
  });
  $("rent-ok").onchange=resourceControls;
  async function rentalPermission(enable){
    if(!resourceVisible()||!inventory?.compute||requesting||$("provider").value!=="clore")return;
    if(enable&&(!fresh()||!$("rent-ok").checked||$("compute-key").value))return;
    const payload={action:enable?"allow":"disable",revision:inventory.compute.revision};
    if(enable)Object.assign(payload,{confirm_spend:true,key_revision:inventory.providers.clore.revision,
       currency:$("currency").value,budget:$("compute-budget").value.trim()});
    const epoch=++resourceEpoch;
    hideResources();requesting=true;$("rent-ok").checked=false;resourceControls();
    try{
      const next=await api("compute",payload);
      if(epoch!==resourceEpoch||!resourceVisible())return;
      if(next.revision!==payload.revision+1||next.enabled!==enable)throw Error();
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
  return {reset:resetResources,hide:hideResources,update:resourceControls};
}
