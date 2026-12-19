import { $, node, text, citation, showProgress } from "./ui.js";
import { video } from "./storyboard.js";

const count=(n,item)=>n+" "+item+(n===1?"":"s");
const editOriginal="Edit the original reply only. Do not post another.";
async function hash(file){
  const bytes=await crypto.subtle.digest("SHA-256",await file.arrayBuffer());
  return Array.from(new Uint8Array(bytes),b=>b.toString(16).padStart(2,"0")).join("");
}

// A failed response must never be an invitation to submit the same action again.
function outcome(data,result){
  const a=result.accounts.find(item=>item.provider===data.provider);
  if(a?.revision===data.revision+1){
    if(data.action==="remove"&&a.state==="disconnected")return "Disconnected. Existing public posts stay online.";
    if(data.action==="save"&&a.state!=="disconnected"&&["member_id","account_id","handle","subreddit","purpose","custodian","fee"]
      .every(name=>a[name]===data[name])&&Boolean(a.writable)===data.writable)return "Connection saved.";
  }
  const p=result.posts.find(item=>item.id===data.post_id&&item.digest===data.digest);
  if(data.action==="media_withdraw"&&p?.media?.withdrawn)return "Handoff withdrawn. Check downloaded copies and any native post.";
  if(data.action==="media_confirm"&&p?.state==="attested"&&p.remote===data.remote&&
      p.media?.file_sha256===data.sha256)return "Custodian report recorded. Studio has not verified publication.";
  if(data.action==="cancel"&&p?.state==="declined")return "Post cancelled before sending.";
  if(data.action==="reconcile"&&p?.candidate===data.remote)return "ID saved for verification. Nothing was reposted.";
  const q=result.questions.find(item=>item.case_id===data.case_id);
  if(data.action==="confirm"&&q?.revision===data.revision&&q.confirmed)return "Requester confirmation recorded.";
  if(q?.revision===data.revision+(data.correcting?2:1)){
    if(data.action==="draft_answer"&&q.draft===data.draft.trim())
      return "Draft saved locally. "+(q.original_reply||data.correcting?editOriginal:"Nothing was posted.");
    if(data.action==="verify_answer")return q.status==="uncertain"?"Answer differs from the draft. Check the discussion.":
      q.reply_url?"Reply checked against the draft. Requester confirmation is separate.":"";
  }
}

export function projectAccounts({api,members,fresh,visible,saving,saved}){
  const section=$("project-accounts"), form=$("project-connect"), setup=$("project-enable");
  const selector=$("project-service"), token=$("project-access"), operator=$("project-operator");
  const provider=()=>selector.value;
  let state, history, mode, locked=true, uncertain=false, epoch=0;
  const selected=()=>state?.accounts.find(a=>a.provider===provider());
  const editing=()=>setup.open||!!token.value||(section.open&&(history?.page>1||!!history?.changed));
  const blocked=()=>locked||uncertain||!fresh()||!state||section.hidden||!visible();
  const eligible=id=>id!=="coordinator"&&members().has(id)&&!members().get(id).simulated&&
    (!state.operators||state.operators.includes(id));
  const name=id=>members().get(id)?.name||id;
  function feedback(message){
    text("project-result",message);
    if(section.open)$("project-result").scrollIntoView({block:"nearest"});
  }

  function clear(){
    token.value="";
    $("project-approval").checked=$("project-write").checked=false;
  }
  function reset(){
    ++epoch;uncertain=false;state=history=null;
    mode=undefined;
    section.open=setup.open=false;
    section.hidden=true;
    form.reset();clear();
    operator.replaceChildren();
    $("project-links").replaceChildren();
    $("project-receipts").replaceChildren();
    $("project-totals").open=false;$("project-measures").replaceChildren();
    text("project-current","");text("project-result","");text("project-next","");
  }
  function lock(value=locked){
    locked=value;
    if(!fresh())clear();
    for(const el of form.elements)el.disabled=blocked();
    selector.disabled=locked||!state;
    $("project-permissions").disabled=selector.disabled||uncertain;
    for(const el of $("project-receipts").querySelectorAll("button"))el.disabled=blocked();
  }
  async function send(data){
    if(blocked()||!section.open)return;
    const start=epoch,target=provider();
    saving(true);
    showProgress($("project-result"),"Saving…","Still saving…");
    try{
      const result=await api("public",data);
      if(start!==epoch||!visible())return;
      const message=outcome(data,result);
      if(!message)throw Error();
      saved(result);setup.open=false;clear();
      draw(result);
      if(provider()===target)feedback(message);
    }catch(error){
      if(start!==epoch||!visible())return;
      uncertain=!error.status||error.status>=500||[408,409].includes(error.status);
      if(uncertain){setup.open=false;clear();}
      if(uncertain||provider()===target)feedback(uncertain?"No confirmation. Refresh Resources to check the saved state before trying again.":error.message);
    }finally{
      delete data.value;
      if(start===epoch)saving(false);
    }
  }
  function button(label,fn){
    const b=node("button","",label);
    b.type="button";b.onclick=()=>{if(!blocked())fn();};
    return b;
  }
  async function download(p,box,format){
    const m=p.media,start=epoch,base={post_id:p.id,digest:p.digest,approved:true};
    let left=false,encoding=false;
    const leave=()=>{left=true;};
    const active=()=>!left&&start===epoch&&fresh()&&visible()&&section.open&&box.isConnected&&box.open;
    if(blocked()||!active())return;
    window.addEventListener("hashchange",leave);
    document.addEventListener("visibilitychange",leave);
    saving(true);
    showProgress($("project-result"),"Checking the reviewed file…","Still checking the file…");
    try{
      const packet=await api("public",{...base,action:"media_export"});
      if(!active())return;
      if(packet.pin!==m.pin||packet.language!==m.language)throw Error();
      if(format==="webm"&&await hash(new Blob([JSON.stringify(packet.frames)]))!==m.panels_sha256)throw Error();
      encoding=format==="webm";
      const file=format==="webm"?await video(packet,active,pct=>text("project-result","Encoding locally · "+pct+"%")):
        new Blob([packet[format]],{type:format==="svg"?"image/svg+xml":"text/vtt"});
      encoding=false;
      if(!active()||!file)return;
      const sha256=await hash(file);
      if(!active())return;
      if(format!=="webm"&&sha256!==m[format+"_sha256"])throw Error();
      if(format!=="vtt"){
        const result=await api("public",{...base,action:"media_file",format,sha256,previous:m.file_sha256||""});
        if(!active())return;
        const receipt=result.posts.find(r=>r.id===p.id&&r.digest===p.digest);
        if(!receipt?.media?.available||receipt.media.file_sha256!==sha256||receipt.media.format!==format)throw Error();
        saved(result);draw(result);
      }
      const link=node("a");
      link.href=URL.createObjectURL(file);
      link.download="post-"+p.id+"-work-"+m.work_id+"-v"+m.version+"-"+m.language+"-"+sha256.slice(0,10)+"."+format;
      link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),10000);
      feedback("Download requested. Nothing was posted.");
    }catch(error){
      if(start===epoch&&visible()){
        uncertain=!encoding;
        feedback(uncertain?"File unconfirmed. Refresh Resources to check the current handoff.":error.message);
      }
    }finally{
      document.removeEventListener("visibilitychange",leave);
      window.removeEventListener("hashchange",leave);
      if(start===epoch)saving(false);
    }
  }
  function handoff(block,p,base){
    const m=p.media;
    block.append(node("p","","Work #"+m.work_id+" · v"+m.version+" · "+m.language.toUpperCase()+
      " · "+m.rights+" rights · "+m.review+" review #"+m.review_id));
    if(m.license)block.append(citation(m.license,"Check license and attribution"));
    if(m.file_sha256)block.append(node("small","",m.format==="webm"?"Browser-reported WebM SHA-256":"Reviewed SVG SHA-256"),
      node("code","pin",m.file_sha256));
    if(m.withdrawn||m.current===false||p.state==="held"){
      block.append(node("p","","Do not use this revision. Check exported copies and correct or remove any native post."));
    }else if(m.available){
      block.append(node("p","","Only the custodian may post. Check rights, captions, disclosure and source. Studio does not send media."));
      if(p.provider==="reddit")block.append(node("p","project-copy","Title · "+p.title));
      for(const [ext,label] of [["svg","Animated SVG"],["vtt","Subtitles (VTT)"],["webm","WebM"]]){
        if(ext!=="webm"||window.VideoEncoder)block.append(button("Download "+label,()=>download(p,block,ext)));
      }
      if(m.file_sha256)block.append(button("Record custodian report",()=>{
        const remote=prompt("Only after the custodian posted the exact copy and selected "+m.format.toUpperCase()+
          " on this account, enter its post ID. Reddit IDs start with t3_. Studio cannot verify this report.");
        if(remote)send({...base,action:"media_confirm",remote:remote.trim(),format:m.format,sha256:m.file_sha256});
      }));
    }else if(p.state==="handoff")block.append(node("p","","Waiting for the account’s daily posting window."));
    if(!m.withdrawn&&["review","handoff","attested"].includes(p.state))block.append(button("Withdraw handoff",()=>{
      if(confirm("Withdraw this handoff? Hold the storyboard in Work to block every channel. Check saved files and native posts separately.")){
        send({...base,action:"media_withdraw"});
      }
    }));
  }
  async function browse(page){
    const start=epoch,id=provider(),version=(history||state).question_versions?.[id];
    const current=()=>start===epoch&&visible()&&section.open&&fresh()&&id===provider();
    const load=page=>api("public",{action:"questions",provider:id,page});
    saving(true);
    try{
      let result=await load(page);
      if(!current())return;
      const changed=version!==result.question_versions?.[id];
      if(changed&&page!==1){
        page=1;
        result=await load(page);
        if(!current())return;
      }
      if(!result.questions?.length)throw Error();
      history={...result,page,changed};
      receipts();
      if(changed)feedback("Questions changed while you were browsing. Review them again from page 1.");
      else text("project-result","");
    }catch{
      if(current())feedback("Could not load that page. Refresh Resources and try again.");
    }finally{
      if(start===epoch)saving(false);
    }
  }
  function receipts(){
    const list=$("project-receipts");
    const expanded=new Set([...list.querySelectorAll("details[open]")].map(b=>b.dataset.ref));
    list.replaceChildren();
    const account=selected();
    function item(row,ref,status){
      const box=node("details"),old=row.account_id&&row.account_id!==account?.account_id;
      box.dataset.ref=ref;box.open=expanded.has(ref);
      box.append(node("summary","",ref+" · "+status+(old?" · Previous account "+row.account_id:"")));
      return box;
    }
    for(const r of state.channels||[]){
      const local=r.provider==="folder";
      const title=(local?"Local feed":"Mastodon")+" · @"+r.handle+(r.id?" · "+r.mode+" #"+r.id:"");
      const delivery=r.state||r.account_state;
      const block=item({},title,delivery==="verified"?(local?"local file verified":"status verified"):delivery);
      block.append(node("p","",[r.destination,r.account_id&&"Account "+r.account_id,r.revision&&"v"+r.revision,
        "By "+name(r.author||r.operator),r.reviewer&&"Reviewer "+name(r.reviewer),
        r.remote&&"Receipt "+r.remote,r.media&&"Attachment "+r.media].filter(Boolean).join(" · ")));
      if(["unknown","sending","uploading","checking"].includes(delivery))
        block.append(node("p","","Check the original account with the custodian before any further action."));
      else if(delivery==="verified"){
        const counts=Object.entries(r.counters||{}).map(([k,v])=>k.replaceAll("_"," ")+" "+v);
        block.append(node("p","",counts.join(" · ")||"No audience counters available."));
      }else if(delivery==="accepted")block.append(node("p","","Awaiting an independent read of the exact copy."));
      else if(delivery==="processing")block.append(node("p","","Check processing using the existing attachment ID."));
      else if(delivery==="requested")block.append(node("p","","The custodian must check the project identity and platform policy."));
      else if(delivery==="allowed")block.append(node("p","",setup.hidden?"Check the project identity with the custodian.":
        "Grant access in Learning and verify the project identity."));
      else if(delivery==="held")block.append(node("p","","Check current permissions and evidence before drafting a revision."));
      list.append(block);
    }
    for(const p of state.posts.filter(p=>p.provider===provider())){
      const status={sent:"provider accepted",review:"awaiting manager review",unknown:"delivery unconfirmed",
        handoff:"custodian handoff",attested:"custodian report · unverified"}[p.state]||p.state;
      const block=item(p,"Post #"+p.id,status);
      block.append(node("p","",[p.prior&&"Correction to #"+p.prior,"By "+name(p.author),
        "Reviewer "+name(p.reviewer)].filter(Boolean).join(" · ")),node("p","project-copy",p.text));
      if(p.issue)block.append(node("p","",p.issue));
      if(p.url)block.append(citation(p.url,"Post"));
      if(p.measurement){
        const m=p.measurement;
        const when=m.next_at&&["scheduled","retry"].includes(m.state)?
          " Next read from "+new Date(m.next_at*1000).toLocaleString()+".":"";
        block.append(node("p","",m.recorded+"/2 observations. "+m.note+when));
      }
      for(const s of p.samples){
        const measures=Object.entries(s.counters).map(([k,v])=>k.replaceAll("_"," ")+" "+v).join(" · ");
        block.append(node("p","",new Date(s.at*1000).toLocaleString()+" · "+(measures||"Content verified, counters unavailable")));
      }
      const base={post_id:p.id,digest:p.digest,approved:true};
      if(p.media){handoff(block,p,base);list.append(block);continue;}
      const sameCommunity=p.provider!=="reddit"||Boolean(p.subreddit&&
        p.subreddit.toLowerCase()===account?.subreddit?.toLowerCase());
      const current=account?.account_id===p.account_id&&account?.state==="ready"&&sameCommunity;
      if(p.state==="unknown"){
        block.append(node("p","",setup.hidden?"Check the original post with the custodian. Do not repost.":
          !sameCommunity&&p.subreddit?"Reconnect this account to r/"+p.subreddit+" to verify the original post. Do not repost.":
          p.candidate?"Waiting to verify the ID with read access. Do not post again.":
          current?"Check the platform before trying anything else. Do not repost.":"Reconnect this account to check the original post."));
      }
      if(p.state==="unknown"&&!p.candidate&&current)block.append(button("Check native post ID",()=>{
        const remote=prompt("Enter the exact platform ID of the original post. Reddit IDs start with t3_. This verifies the public copy without reposting.");
        if(remote)send({...base,action:"reconcile",remote:remote.trim()});
      }));
      if(["review","queued","checking"].includes(p.state))block.append(button("Cancel before sending",()=>{
        if(confirm("Cancel this exact post before dispatch?"))send({...base,action:"cancel",remote:""});
      }));
      list.append(block);
    }
    const data=history||state,page=history?.page||1,total=data.question_pages?.[provider()];
    if(total>1){
      const nav=node("div","buttons");
      nav.append(node("span","","Questions · "+page+" of "+total));
      if(page>1)nav.append(button("Newer questions",()=>browse(page-1)));
      if(page<total)nav.append(button("Older questions",()=>browse(page+1)));
      list.append(nav);
    }
    for(const q of data.questions.filter(q=>q.provider===provider())){
      const base={case_id:q.case_id,revision:q.revision};
      const block=item(q,"Question #"+q.case_id,q.held?"on hold · do not reply":q.confirmed?"requester confirmed":
        q.status==="answered"?"reply checked":q.status);
      block.append(citation(q.url,"Original discussion"));
      if(q.held){
        block.append(node("p","","The question changed or the requester opted out. Do not reply from this draft."));
        list.append(block);continue;
      }
      if(q.draft){
        if(q.drafter&&!q.reply_url)block.append(node("p","","Local draft by "+name(q.drafter)+". Check the question, source and permission before replying manually."));
        block.append(node("p","project-copy",q.draft),citation(q.citation,"Source"));
      }
      if(q.reply_url)block.append(citation(q.reply_url,"Observed reply"));
      else if(q.original_reply)block.append(citation(q.original_reply,editOriginal));
      const saveDraft=correcting=>{
        const draft=prompt(correcting?"Draft an in-place correction. Saving clears the prior verification and confirmation.":"Write the exact public answer. This does not send it.",q.draft);
        if(!draft)return;
        const evidence=prompt("Cite the supporting public Syscoin or GitHub page.",q.citation);
        if(evidence)send({...base,action:"draft_answer",draft,evidence,...(correcting?{correcting:true}:{})});
      };
      if(q.status==="answered")block.append(button("Draft a correction",()=>saveDraft(true)));
      if(q.confirmed)block.append(citation(q.evidence,"Custodian confirmed requester feedback"));
      else if(q.status==="answered")block.append(button("Record requester confirmation",()=>{
        const evidence=prompt("After verifying the requester explicitly confirmed the resolution, paste the separate public acknowledgement link.");
        if(evidence)send({...base,action:"confirm",evidence,approved:true});
      }));
      else{
        block.append(button("Save local answer",()=>saveDraft(false)));
        if(q.draft)block.append(button("Check my published answer",()=>{
          const reply_url=prompt("After verifying the project account, requester and permission, paste the exact reply link from the original discussion.");
          if(!reply_url)return;
          const observed=prompt("Paste the exact answer visible in the native discussion.");
          if(observed)send({...base,action:"verify_answer",reply_url,observed,approved:true});
        }));
      }
      list.append(block);
    }
  }
  function draw(data,refreshed=false){
    if(!data){reset();return;}
    // The inventory and Settings arrive independently. An unknown mode
    // cannot tell us which account to show or whether setup is available.
    const next=$("settings").dataset.independent;
    if(next===undefined){
      // A failed poll suspends access, not the owner's account selection.
      section.hidden=true;setup.open=false;clear();return;
    }
    const prior=mode;
    mode=next;
    const independent=mode==="true";
    setup.hidden=independent;
    if(independent){
      setup.open=false;clear();
      const first=data.accounts.find(a=>a.state!=="disconnected")||data.accounts[0]||data.posts[0]||data.questions[0];
      if(!first&&!data.channels?.length){
        if(state)reset();
        return;
      }
      if((!state||prior!=="true")&&first&&first.provider!==provider()){
        selector.value=first.provider;
        if(!uncertain)text("project-result","");
      }
    }
    if(state!==data||refreshed)history=null;
    const before=selected();
    // An automatic server sample may still see the revision from before a timeout.
    if(state!==data&&(!uncertain||refreshed)){uncertain=false;text("project-result","");}
    state=data;section.hidden=false;
    const a=selected(), reddit=provider()==="reddit";
    if(before?.revision!==a?.revision||before?.provider!==a?.provider){
      form.reset();selector.value=reddit?"reddit":"x";
      clear();setup.open=false;$("project-totals").open=false;
    }
    const links=$("project-links");
    links.replaceChildren(citation(reddit?"https://www.reddit.com/register/":"https://x.com/signup","Official signup"),
      document.createTextNode(" · "),citation(reddit?"https://developers.reddit.com/":"https://console.x.com/","Developer access"),
      document.createTextNode(" · "),citation(reddit?"https://support.reddithelp.com/hc/en-us/articles/42728983564564-Responsible-Builder-Policy":"https://docs.x.com/fundamentals/authentication/oauth-2-0/user-access-token","Authorization"));
    $("project-id").pattern=reddit?"[a-z0-9]{1,16}":"[1-9][0-9]{0,18}";
    $("project-id").placeholder=reddit?"Lowercase letters and digits":"Numeric ID";
    $("project-handle").pattern=reddit?"[a-zA-Z0-9_\\-]{1,20}":"[a-zA-Z0-9_]{1,15}";
    $("project-community").required=reddit;
    $("project-reddit").hidden=!reddit;
    text("project-cost",reddit?"External automation requires explicit Reddit approval. Use 0 only with confirmed free access.":"Metered API. Allow at least $0.385 per check or post. Verify your provider rate card and spending cap.");
    const current=operator.value;
    operator.replaceChildren(new Option("Choose operator",""));
    for(const [id,m] of members())if(eligible(id))operator.add(new Option(m.name+" · "+m.role,id));
    operator.value=current;
    const connected=a&&a.state!=="disconnected";
    $("project-remove").hidden=!connected;
    $("project-permissions").hidden=!connected;
    text("project-current",a?[a.handle,a.state,a.provider+":"+a.account_id,a.subreddit&&"r/"+a.subreddit,
      "Operator "+name(a.member_id),"Custodian "+a.custodian].filter(Boolean).join(" · "):"No project account connected.");
    text("project-next",independent?"Connecting or using a project account requires a Studio-hosted team.":
      !connected?"Connect an account first. Reads, posts and corrections each need separate permission.":
      !eligible(a.member_id)?"Choose an active operator and reconnect.":a.issue||
      (a.state==="pending"?"Verification needs Read social activity permission and a running team.":
       a.state==="ready"?a.writable?"Each post or correction needs permission and the operator’s manager must approve its text.":
         "Read only. Reconnect to allow posts and corrections.":"Check access and reconnect this account."));
    const counts=a?.outcomes;
    $("project-totals").hidden=!counts;
    if(counts){
      const ceiling=(counts.fee_ceiling/1e6).toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:6});
      $("project-measures").replaceChildren(
        node("p","",count(counts.accepted,"accepted post")+" · "+count(counts.corrections,"correction")+" · "+counts.uncertain+" unconfirmed"),
        node("p","",count(counts.questions,"question")+" · "+counts.repeated_text+" repeated · "+
          count(counts.answered,"checked answer")+" · "+count(counts.requester_confirmed,"requester confirmation")),
        node("p","",count(counts.operations,"operation")+" · $"+ceiling+" total ceiling. Actual charges unconfirmed."));
    }
    receipts();lock();
  }
  selector.onchange=()=>{
    const id=provider();
    history=null;
    form.reset();selector.value=id;setup.open=false;$("project-totals").open=false;clear();
    if(!uncertain)text("project-result","");
    draw(state);
  };
  setup.ontoggle=()=>{if(!setup.open)clear();};
  $("project-permissions").addEventListener("click",()=>{setup.open=false;clear();});
  section.ontoggle=()=>{if(!section.open){setup.open=false;clear();}};
  $("project-remove").onclick=()=>{
    const account=selected();
    if(!blocked()&&account&&confirm(`Disconnect ${account.provider}:${account.account_id} and hold unsent drafts? This does not remove public posts.`)){
      clear();send({action:"remove",provider:account.provider,revision:account.revision});
    }
  };
  form.onsubmit=e=>{
    e.preventDefault();
    if(blocked()||setup.hidden||!setup.open||!section.open)return;
    if(!eligible(operator.value)){
      clear();feedback("Refresh Resources to choose a current operator.");return;
    }
    const amount=$("project-budget").value.trim();
    if(!/^\d{1,3}(?:\.\d{1,6})?$/.test(amount)){
      feedback("Use a dollar amount with up to six decimal places.");return;
    }
    const fee=Math.round(Number(amount)*1000000);
    const minimum=provider()==="x"?385000:0;
    if(fee<minimum||fee>100000000){
      feedback("Use a confirmed cost between $"+minimum/1e6+" and $100 per operation.");return;
    }
    const data={action:"save",provider:provider(),revision:selected()?.revision||0,member_id:operator.value,
      custodian:$("project-custodian").value.trim(),account_id:$("project-id").value.trim(),
      handle:$("project-handle").value.trim(),purpose:$("project-purpose").value,fee,
      subreddit:provider()==="reddit"?$("project-community").value.trim():"",
      approved:$("project-approval").checked,writable:$("project-write").checked};
    if(!confirm(`Connect ${data.provider}:${data.account_id} for ${members().get(data.member_id).name}?\n${data.writable?"Posts and corrections allowed after permission and review.":"Read only."} Each permitted operation reserves up to $${amount}. Existing matching grants may apply immediately.`))return;
    if(blocked()){clear();return;}
    data.value=token.value.trim();
    clear();send(data);
  };
  function update(data){
    if(data&&(section.hidden||mode!==$("settings").dataset.independent))draw(data);
  }
  return {draw,update,lock,editing,reset};
}
