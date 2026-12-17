import { $, node, text, citation } from "./ui.js";

const count=(n,item)=>n+" "+item+(n===1?"":"s");

// A failed response must never be an invitation to submit the same action again.
function outcome(data,result){
  const a=result.accounts.find(item=>item.provider===data.provider);
  if(a?.revision===data.revision+1){
    if(data.action==="remove"&&a.state==="disconnected")return "Disconnected. Existing public posts stay online.";
    if(data.action==="save"&&a.state!=="disconnected"&&["member_id","account_id","handle","subreddit","purpose","custodian","fee"]
      .every(name=>a[name]===data[name])&&Boolean(a.writable)===data.writable)return "Connection saved.";
  }
  const p=result.posts.find(item=>item.id===data.post_id&&item.digest===data.digest);
  if(data.action==="cancel"&&p?.state==="declined")return "Post cancelled before sending.";
  if(data.action==="reconcile"&&p?.candidate===data.remote)return "ID saved for verification. Nothing was reposted.";
  const q=result.questions.find(item=>item.case_id===data.case_id);
  if(data.action==="confirm"&&q?.revision===data.revision&&q.confirmed)return "Requester confirmation recorded.";
  if(q?.revision===data.revision+1){
    if(data.action==="draft_answer"&&q.draft===data.draft.trim())return "Draft saved locally. A person must post the reply.";
    if(data.action==="verify_answer")return q.status==="uncertain"?"Answer differs from the draft. Check the discussion.":
      q.reply_url?"Reply checked against the draft. Requester confirmation is separate.":"";
  }
}

export function projectAccounts({api,members,fresh,visible,saved}){
  const section=$("project-accounts"), form=$("project-connect"), setup=$("project-enable");
  const selector=$("project-service"), token=$("project-access"), operator=$("project-operator");
  const provider=()=>selector.value;
  let state, busy=false, locked=true, uncertain=false, epoch=0;
  const selected=()=>state?.accounts.find(a=>a.provider===provider());
  const editing=()=>busy||setup.open||!!token.value;
  const blocked=()=>locked||busy||uncertain||!fresh()||!state||!visible();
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
    ++epoch;busy=uncertain=false;state=null;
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
    selector.disabled=locked||busy||!state;
    $("project-permissions").disabled=selector.disabled||uncertain;
    for(const el of $("project-receipts").querySelectorAll("button"))el.disabled=blocked();
  }
  async function send(data){
    if(blocked()||!section.open)return;
    const start=epoch;
    busy=true;lock();
    text("project-result","Saving…");
    try{
      const result=await api("public",data);
      if(start!==epoch||!visible())return;
      const message=outcome(data,result);
      if(!message)throw Error();
      saved(result);setup.open=false;clear();
      draw(result);
      feedback(message);
    }catch(error){
      if(start!==epoch||!visible())return;
      uncertain=!error.status||error.status>=500||[408,409].includes(error.status);
      if(uncertain){setup.open=false;clear();}
      feedback(uncertain?"No confirmation. Refresh Resources to check the saved state before trying again.":error.message);
    }finally{
      delete data.value;
      if(start===epoch){busy=false;lock();}
    }
  }
  function button(label,fn){
    const b=node("button","",label);
    b.type="button";b.onclick=()=>{if(!blocked())fn();};
    return b;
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
    for(const p of state.posts.filter(p=>p.provider===provider())){
      const status={sent:"provider accepted",review:"awaiting manager review",unknown:"delivery unconfirmed"}[p.state]||p.state;
      const block=item(p,"Post #"+p.id,status);
      block.append(node("p","",[p.prior&&"Correction to #"+p.prior,"By "+name(p.author),
        "Reviewer "+name(p.reviewer)].filter(Boolean).join(" · ")),node("p","project-copy",p.text));
      if(p.issue)block.append(node("p","",p.issue));
      if(p.url)block.append(citation(p.url,"Post"));
      for(const s of p.samples){
        const measures=Object.entries(s.counters).map(([k,v])=>k.replaceAll("_"," ")+" "+v).join(" · ");
        block.append(node("p","",new Date(s.at*1000).toLocaleString()+" · "+(measures||"Content verified, counters unavailable")));
      }
      const base={post_id:p.id,digest:p.digest,approved:true};
      const sameCommunity=p.provider!=="reddit"||Boolean(p.subreddit&&
        p.subreddit.toLowerCase()===account?.subreddit?.toLowerCase());
      const current=account?.account_id===p.account_id&&account?.state==="ready"&&sameCommunity;
      if(p.state==="unknown"){
        block.append(node("p","",!sameCommunity&&p.subreddit?"Reconnect this account to r/"+p.subreddit+" to verify the original post. Do not repost.":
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
    for(const q of state.questions.filter(q=>q.provider===provider())){
      const base={case_id:q.case_id,revision:q.revision};
      const block=item(q,"Question #"+q.case_id,q.confirmed?"requester confirmed":
        q.status==="answered"?"reply checked":q.status);
      block.append(citation(q.url,"Original discussion"));
      if(q.draft)block.append(node("p","",q.draft),citation(q.citation,"Source"));
      if(q.reply_url)block.append(citation(q.reply_url,"Observed reply"));
      if(q.confirmed)block.append(citation(q.evidence,"Custodian confirmed requester feedback"));
      else if(q.status==="answered")block.append(button("Record requester confirmation",()=>{
        const evidence=prompt("After verifying the requester explicitly confirmed the resolution, paste the separate public acknowledgement link.");
        if(evidence)send({...base,action:"confirm",evidence,approved:true});
      }));
      else{
        block.append(button("Save local answer",()=>{
          const draft=prompt("Write the exact public answer. This does not send it.",q.draft);
          if(!draft)return;
          const evidence=prompt("Cite the supporting public Syscoin or GitHub page.",q.citation);
          if(evidence)send({...base,action:"draft_answer",draft,evidence});
        }));
        if(q.draft)block.append(button("Check my published answer",()=>{
          const reply_url=prompt("After posting and checking the reply manually, paste the reply link in the original discussion.");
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
    text("project-next",!connected?"Connect an account first. Reads, posts and corrections each need separate permission.":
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
    form.reset();selector.value=id;setup.open=false;$("project-totals").open=false;clear();
    if(!uncertain)text("project-result","");
    draw(state);
  };
  setup.ontoggle=()=>{if(!setup.open)clear();};
  $("project-permissions").addEventListener("click",()=>{setup.open=false;clear();});
  section.ontoggle=()=>{if(!section.open){setup.open=false;clear();}};
  $("project-remove").onclick=()=>{
    if(!blocked()&&selected()&&confirm("Disconnect this account and hold unsent drafts? This does not remove public posts.")){
      clear();send({action:"remove",provider:provider(),revision:selected().revision});
    }
  };
  form.onsubmit=e=>{
    e.preventDefault();
    if(blocked()||!setup.open||!section.open)return;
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
  return {draw,lock,editing,reset};
}
