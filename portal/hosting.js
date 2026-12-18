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
export function hostingPanel({api,visible,fresh,freshUntil,settings}){
  const panel=$("hosting"), pick=$("meet-pick"), toggle=$("meet-toggle"), prepare=$("prepare-profiles");
  let generation=0, inFlight=false, host=null, profiles=null, timer;
  const active=()=>panel.open&&visible()&&!document.hidden;
  const selected=()=>host?.options.find(option=>option.slot===pick.value);
  const form=$("form-team"), invite=$("invite-agent"), value=$("invitation-value");
  let team=null, secret=null, forget;
  const assembling=()=>["enrolling","planning","review"].includes(team?.state);
  const mayForm=()=>typeof team?.preview==="string"&&team.preview&&Number.isSafeInteger(team.cap)&&
    (team.cap>0||team.cap===0&&team.state==="held"&&team.publish_only===true)&&
    (team.state==="new"||team.state==="held"&&team.reason==="retry");
  const mayInvite=()=>team?.invite===true&&typeof team.batch==="string"&&team.batch.length>0;
  const stopped=()=>settings()?.enabled===false&&settings().active===0;
  const recent=()=>active()&&fresh()&&Date.now()<freshUntil();
  const say=message=>text("assembly-message",message);
  function hideInvitation(){
    clearTimeout(forget);
    secret=null;
    value.textContent="";
    value.hidden=$("invitation").hidden=true;
    $("invitation-reveal").hidden=false;
    $("invitation-copy").disabled=false;
    text("invitation-expiry","");
    invite.hidden=!mayInvite();
  }
  function validSecret(){
    if(secret&&recent()&&secret.batch===team?.batch&&Date.now()<secret.until)return true;
    hideInvitation();
    return false;
  }
  function received(result){
    const until=Math.min(result?.expires*1000,freshUntil());
    if(!recent()||!settings()||!Number.isSafeInteger(result?.expires)||until<=Date.now()||
       typeof result.invitation!=="string"||!result.invitation.trim())
      throw Error("Invitation unavailable.");
    secret={value:result.invitation,batch:team.batch,until};
    invite.hidden=true;
    $("invitation").hidden=false;
    text("invitation-expiry","Expires "+new Date(result.expires*1000).toLocaleString()+".");
    forget=setTimeout(hideInvitation,Math.max(0,until-Date.now()));
    say("");
  }
  $("invitation-reveal").onclick=()=>{
    if(!validSecret())return;
    value.textContent=secret.value;
    value.hidden=false;
    $("invitation-reveal").hidden=true;
  };
  $("invitation-dismiss").onclick=()=>{hideInvitation();say("");};
  $("invitation-copy").onclick=async()=>{
    if(!validSecret())return;
    const current=secret;
    $("invitation-copy").disabled=true;
    try{
      await navigator.clipboard.writeText(current.value);
      if(current!==secret||!validSecret())return;
      hideInvitation();
      say("Copied. Send the invitation privately to the operator.");
    }catch{
      if(current!==secret||!validSecret())return;
      $("invitation-copy").disabled=false;
      say("Copy unavailable. Select the revealed invitation to copy it manually.");
    }
  };
  function cost(){
    if(team.publish_only)return "Use Aster’s saved plan without another model call.";
    const budget=settings()?.budget;
    const limit=budget?budget.toLocaleString()+(budget===1?" call":" calls")+" per rolling 24 hours":"";
    return "Up to "+team.cap+" paid Aster call"+(team.cap===1?"":"s")+(team.model?" on "+team.model:"")+
      (limit?" within the current limit of "+limit:"")+".";
  }
  function showTeam(data,problem=""){
    const stages={new:"Demo team",enrolling:"Applying",planning:"Planning",review:"Reviewing",
      active:"Team formed",held:"Needs attention"};
    team=data&&Object.hasOwn(stages,data.state)?data:null;
    if(!mayInvite()||secret?.batch!==team.batch)hideInvitation();
    $("assembly").hidden=!team&&!problem;
    text("assembly-state",team?stages[team.state]:"Unavailable");
    const counts=["hosted","submitted","placed","declined","pending"].filter(k=>Number.isSafeInteger(team?.[k]));
    text("assembly-counts",counts.map(k=>team[k]+" "+k).join(" · "));
    const formed=team?.state==="active";
    prepare.parentElement.hidden=!!profiles?.managed||!!team&&team.state!=="new";
    const detail=mayForm()?"Aster organizes hosted profiles through the same application process as independent agents. "+
      cost()+" Routine work stays stopped.":formed?"Independent agents run on their own workers. Aster considers applications during normal work.":
      assembling()?"Aster is organizing the team. Routine work stays stopped.":"";
    const direction=mayForm()&&team.goal?"Saved direction for Aster — "+team.goal:"";
    text("assembly-detail",[detail,direction,team?.issue].filter(Boolean).join(" "));
    form.hidden=!mayForm();
    form.textContent=team?.state==="held"?"Retry team formation":"Form team with Aster";
    invite.hidden=!mayInvite()||!!secret;
    $("assembly-team").hidden=!formed;
    say(problem);
  }
  function observe(response){
    const failure=response.status==="rejected"&&![400,404].includes(response.reason?.status);
    showTeam(response.value,failure?"Couldn’t check team formation. Refresh hosting.":"");
  }
  form.onclick=()=>{
    if(inFlight||!mayForm()||!recent()||!stopped())return;
    const preview=team.preview, retry=team.state==="held";
    const question=(retry?"Retry this team’s unfinished formation?":"Replace the demo team once?")+
      " This permanently clears demo conversations and work, including new transcripts and queued requests. "+
      "Verified accounts, private agent records, spend and limits stay.";
    const count=Number.isSafeInteger(team.hosted)?team.hosted+" ":"";
    if(confirm(question+"\n\nAster will organize "+count+"hosted profiles automatically. They apply just like independent agents. "+
       cost()+" Routine work stays stopped.")&&preview===team?.preview&&recent()&&stopped())
      request("assembly",{action:"form",preview});
  };
  invite.onclick=()=>{
    if(!inFlight&&!secret&&recent()&&settings()&&mayInvite())
      request("assembly",{action:"invite",batch:team.batch});
  };
  const lock=()=>{
    if(secret)validSecret();
    form.disabled=inFlight||!mayForm()||!recent()||!stopped();
    invite.disabled=inFlight||!mayInvite()||!recent()||!settings();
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
    showTeam(null);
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
      prepare.parentElement.hidden=!!profiles.managed||!!team&&team.state!=="new";
      text("profile-summary",profiles.paused+" of "+profiles.members+" personal profiles prepared and paused. "+
          (profiles.reason|| (profiles.missing?profiles.missing+" still to prepare.":"")));
      prepare.hidden=!!profiles.managed||!profiles.preview;
      prepare.textContent="Prepare "+profiles.missing+" paused profile"+(profiles.missing===1?"":"s");
    }
    lock();
  }
  async function request(kind="read",body=null){
    if(!active()||inFlight)return;
    const call=++generation, last=selected(), full=kind==="read";
    inFlight=true;clearTimeout(timer);lock();
    if(kind==="assembly")say(body.action==="form"?"Sending to Aster…":"Preparing invitation…");
    else if(kind!=="pulse")text("hosting-message",body?"Saving…":"Checking…");
    try{
      if(full||kind==="pulse"){
        const checkHost=full||host?.slot, checkTeam=full||assembling();
        const [h,p,a]=await Promise.allSettled([
          checkHost&&api("meet-host"),full&&api("personal-profiles"),checkTeam&&api("assembly")
        ]);
        if(call!==generation||!active())return;
        if(checkHost){
          host=h.value;
          if(!host){toggle.hidden=true;pick.replaceChildren();text("host-summary","Refresh to check the Meet host.");}
        }
        if(full){
          profiles=p.value;
          if(!profiles){prepare.hidden=true;text("profile-summary","Refresh to check personal profiles.");}
        }
        if(checkTeam)observe(a);
        if(checkHost&&!host||full&&!profiles)throw h.reason||p.reason||Error("Hosting unavailable.");
        if(full)text("hosting-message","");
      }else{
        const result=await api(kind,body);
        if(call!==generation||!active())return;
        if(kind==="assembly"){
          if(body.action==="invite")received(result);
          else showTeam(result,result?.state?"":"Refresh hosting to check team formation.");
        }else if(kind==="prepare-profiles"){
          profiles=result;
          text("hosting-message",result.created+" profiles prepared. No work started.");
          const [a]=await Promise.allSettled([api("assembly")]);
          if(call===generation&&active())observe(a);
        }else{
          host=result;
          text("hosting-message",result.slot?"Saved. The worker will check the host.":"Meet disconnected. Active attendance is closing.");
        }
      }
    }catch(err){
      if(call!==generation||!active())return;
      if(kind==="assembly"){
        showTeam(null,err.status===409?"The team changed. Refresh hosting to review it.":
          "No confirmation received. Refresh hosting before trying again.");
        return;
      }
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
        if(active()&&(host?.slot||assembling()))timer=setTimeout(()=>request("pulse"),15000);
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
  return {hideInvitation,reset(){panel.open=false;reset();},update(){if(panel.open)lock();}};
}
