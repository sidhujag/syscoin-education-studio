import { $, text } from "./ui.js";

const states={
  off:"No paired Meet host is selected.",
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

// Reads are explicit. Approval always binds the roster or host shown on screen.
export function hostingPanel({api,visible,fresh}){
  const panel=$("hosting"), pick=$("meet-pick"), toggle=$("meet-toggle"), prepare=$("prepare-profiles");
  let generation=0, inFlight=false, host=null, profiles=null, timer;
  const active=()=>panel.open&&visible()&&!document.hidden;
  const selected=()=>host?.options.find(option=>option.slot===pick.value);
  const lock=()=>{
    const assigned=Boolean(host?.slot);
    pick.disabled=inFlight||assigned||!host?.reader;
    toggle.disabled=inFlight||!host||(!assigned&&(!fresh()||!host.reader||!selected()?.proof));
    prepare.disabled=inFlight||!profiles?.preview||!fresh();
    $("hosting-refresh").disabled=inFlight;
    $("hosting-confirm").hidden=fresh();
  };
  function reset(){
    generation++;
    clearTimeout(timer);
    inFlight=false;
    host=profiles=null;
    pick.replaceChildren();
    toggle.hidden=prepare.hidden=true;
    text("host-summary",""); text("profile-summary",""); text("hosting-message","");
    lock();
  }
  function draw(last){
    if(host){
      const chosen=host.options.find(item=>item.slot===host.slot);
      const label=chosen&&host.state!=="changed"?chosen.label+" · ":"";
      const when=host.seen?" Last check "+new Date(host.seen*1000).toLocaleTimeString()+".":"";
      text("host-summary",label+(states[host.state]||"Refresh to check Meet.")+when+
           (!host.reader?" Configure read-only Calendar access before connecting.":
            !host.options.length?" Add a paired server in Resources.":""));
      pick.replaceChildren(new Option("Choose a prepared server",""),
                           ...host.options.map(option=>new Option(option.label,option.slot)));
      const unchanged=host.options.find(item=>item.slot===last?.slot&&item.proof===last.proof);
      pick.value=host.slot||unchanged?.slot||"";
      $("meet-choice").hidden=!!host.slot;
      toggle.hidden=!host.slot&&(!host.reader||!host.options.length);
      toggle.textContent=host.slot?"Disconnect Meet":"Connect Meet";
    }
    if(profiles){
      text("profile-summary",profiles.paused+" of "+profiles.members+" personal profiles prepared and paused. "+
          (profiles.reason|| (profiles.missing?profiles.missing+" still to prepare.":"")));
      prepare.hidden=!profiles.preview;
      prepare.textContent="Prepare "+profiles.missing+" paused profile"+(profiles.missing===1?"":"s");
    }
    lock();
  }
  async function request(kind="read",body=null){
    if(!active()||inFlight)return;
    const call=++generation, last=selected();
    inFlight=true; clearTimeout(timer);lock();
    if(kind!=="pulse")text("hosting-message",body?"Saving…":"Checking…");
    try{
      if(kind==="read"){
        const [h,p]=await Promise.allSettled([api("meet-host"),api("personal-profiles")]);
        if(call!==generation||!active())return;
        host=h.value;profiles=p.value;
        if(!host){toggle.hidden=true;pick.replaceChildren();text("host-summary","Refresh to check the Meet host.");}
        if(!profiles){prepare.hidden=true;text("profile-summary","Refresh to check personal profiles.");}
        if(!host||!profiles)throw (h.reason||p.reason);
        text("hosting-message","");
      }else{
        const result=await api(kind==="pulse"?"meet-host":kind,body);
        if(call!==generation||!active())return;
        if(kind==="prepare-profiles"){
          profiles=result;
          text("hosting-message",result.created+" profiles prepared. No work started.");
        }else{
          host=result;
          if(body)text("hosting-message",result.slot?"Saved. The worker will check the host.":"Meet disconnected. Active attendance is closing.");
        }
      }
    }catch(err){
      if(call!==generation||!active())return;
      if(kind==="set-meet-host"||kind==="pulse"){
        host=null;toggle.hidden=true;pick.replaceChildren();
        text("host-summary","Refresh to confirm the current host.");
      }
      if(kind==="prepare-profiles"){
        profiles=null;prepare.hidden=true;text("profile-summary","Refresh to confirm the current profiles.");
      }
      text("hosting-message",err.status?err.message:"No confirmation received. Refresh before trying again.");
    }finally{
      if(call===generation){
        inFlight=false;draw(last);
        if(active()&&host?.slot)timer=setTimeout(()=>request("pulse"),15000);
      }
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
    if(confirm("Connect Meet on "+choice.label+"? Invited members will request admission automatically, even with team work stopped. This uses paid GPT Live audio, lets admitted members inspect shared presentations via OpenAI and saves transcripts. Confirm you have permission from the participants."))
      request("set-meet-host",{action:"auto",revision:host.revision,slot:choice.slot,proof:choice.proof});
  };
  prepare.onclick=()=>{
    if(!profiles?.preview||!fresh()||inFlight)return;
    if(confirm("Create "+profiles.missing+" encrypted personal profiles in the current database? They start paused. No messages, private notes, credentials or permissions are copied."))
      request("prepare-profiles",{preview:profiles.preview});
  };
  panel.ontoggle=()=>{reset();if(active())request();};
  pick.onchange=lock;
  $("hosting-refresh").onclick=()=>request();
  return {reset(){panel.open=false;reset();},update(){if(panel.open)lock();}};
}
