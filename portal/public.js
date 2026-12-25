import { $, node, text, citation, showProgress, button as baseButton, countLabel as count, elementPlacement, watchReaderScroll } from "./ui.js";
import { video } from "./storyboard.js";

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
  }
  const p=result.posts.find(item=>item.id===data.post_id&&item.digest===data.digest);
  if(data.action==="media_withdraw"&&p?.media?.withdrawn)return "Handoff withdrawn. Check downloaded copies and any native post.";
  if(data.action==="media_confirm"&&p?.state==="attested"&&p.remote===data.remote&&
      p.media?.file_sha256===data.sha256)return "Custodian report recorded. Studio has not verified publication.";
  if(data.action==="cancel"&&p?.state==="declined")return "Post cancelled before sending.";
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
  const section=$("project-accounts"), form=$("project-connect");
  const selector=$("project-service");
  const provider=()=>selector.value;
  let state, history, locked=true, uncertain=false, epoch=0, readOnlyMark=null;
  const selected=()=>state?.accounts.find(a=>a.provider===provider());
  const editing=()=>section.open&&(history?.page>1||!!history?.changed);
  const blocked=()=>locked||uncertain||!fresh()||!state||section.hidden||!visible();
  const name=id=>members().get(id)?.name||id;
  function feedback(message){
    text("project-result",message);
    if(section.open)$("project-result").scrollIntoView({block:"nearest"});
  }
  function returnPageNotice(){
    const list=$("project-receipts"),notice=$("project-result");
    if(notice.parentElement===list)list.before(notice);
  }
  function pageFeedback(message){
    text("project-result",message);
    const nav=$("project-receipts").querySelector("[data-question-position]")?.parentElement;
    if(message&&nav)nav.before($("project-result"));
    else returnPageNotice();
  }

  const receiptKey=row=>row.dataset.channelReceipt||row.dataset.historyReceipt;
  // A pending report observes only its current receipt reader.
  function watchReader(){
    if(!visible()||section.hidden)return;
    const focused=()=>{
      const active=document.activeElement;
      return visible()&&!section.hidden&&active?.matches("#project-accounts > summary,#project-receipts > details > summary")?active:null;
    };
    return watchReaderScroll({events:document,scrollEvents:window,focused,
      position:()=>scrollY,limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight)});
  }
  function focusedReceipt(motion){
    const summary=document.activeElement;
    if(!summary?.matches("#project-receipts > details > summary"))return;
    const key=receiptKey(summary.parentElement);
    if(key)return {key,placement:summary===motion?null:elementPlacement(summary)};
  }
  function showReceiptFocus(target,same,placement,from=null){
    const active=document.activeElement;
    // A summary may remain active until the browser processes its hidden
    // ancestor. Permit only that exact hidden prior element, not newer focus.
    if(active!==document.body&&(!from||active!==from||active.getClientRects().length))return;
    if(!target?.getClientRects().length)return;
    target.focus({preventScroll:true});
    if(!placement?.full)return;
    // Preserve a visible receipt's reading position, not an intentionally
    // clipped or offscreen focus. A retired identity uses the safe heading.
    if(same&&scrollY)scrollBy(0,target.getBoundingClientRect().top-placement.rect.top);
    const after=target.getBoundingClientRect();
    if(after.top<0||after.bottom>innerHeight){
      target.scrollIntoView({block:"nearest",behavior:"instant"});
      // Complete only this intended reveal if nearest scrolling rounds a
      // fractional edge outside the viewport. Deliberate scroll stays put.
      if(document.activeElement!==target)return;
      const revealed=target.getBoundingClientRect();
      if(revealed.height<=innerHeight){
        const correction=revealed.top<0?Math.floor(revealed.top):revealed.bottom>innerHeight?Math.ceil(revealed.bottom-innerHeight):0;
        if(correction)scrollBy({top:correction,behavior:"instant"});
      }
    }
  }
  function reset(motion){
    const previous=document.activeElement;
    const follow=visible()&&(focusedReceipt(motion)||previous===section.querySelector(":scope > summary")&&{placement:previous===motion?null:elementPlacement(previous)});
    ++epoch;uncertain=false;state=history=readOnlyMark=null;
    section.open=false;
    section.hidden=true;
    form.reset();returnPageNotice();
    $("project-receipts").replaceChildren();
    $("project-totals").open=false;$("project-measures").replaceChildren();
    text("project-current","");text("project-result","");text("project-next","");
    if(follow)showReceiptFocus($("resources").querySelector(":scope > summary"),false,follow.placement,previous);
  }
  function lock(value=locked){
    locked=value;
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
      saved(result);
      draw(result);
      if(provider()===target)feedback(message);
    }catch(error){
      if(start!==epoch||!visible())return;
      uncertain=!error.status||error.status>=500||[408,409].includes(error.status);
      if(uncertain||provider()===target)feedback(uncertain?"No confirmation. Refresh Resources to check the saved state before trying again.":error.message);
    }finally{
      delete data.value;
      if(start===epoch)saving(false);
    }
  }
  function button(label,fn){
    return baseButton(label,()=>{if(!blocked())fn();});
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
  async function browse(page,direction){
    const start=epoch,id=provider(),version=(history||state).question_versions?.[id];
    const current=()=>start===epoch&&visible()&&section.open&&fresh()&&id===provider();
    const load=page=>api("public",{action:"questions",provider:id,page});
    const list=$("project-receipts"),position=list.querySelector("[data-question-position]"),source=document.activeElement;
    const parked=source.dataset.questionDirection===direction&&source.parentElement===position?.parentElement;
    const wasVisible=parked&&elementPlacement(source)?.full,caption=position?.textContent;
    let ownsPark=parked,parkedScroll,settledScroll,reveal=false,restore=false,newerPosition=false,restarted=false;
    let reader,lastScroll,lastLayout,readerMoved=false;
    const abandon=()=>{ownsPark=false;};
    const layout=()=>[innerWidth,innerHeight].join(":");
    const observe=()=>{
      if(!ownsPark||!current()||document.activeElement!==position)return;
      const y=scrollY,next=layout();
      if(next===lastLayout&&y!==lastScroll)readerMoved=true;
      lastScroll=y;lastLayout=next;
    };
    if(parked){
      // Keep the owned read launcher beside the questions while native
      // paging buttons are disabled. A first blur ends this ownership, even
      // if the reader deliberately focuses this status again.
      showProgress(position,"Loading questions…","Still loading questions…");
      position.focus({preventScroll:true});
      ownsPark=document.activeElement===position;
      if(ownsPark)position.addEventListener("blur",abandon,{once:true});
      if(wasVisible&&!elementPlacement(position)?.full)position.scrollIntoView({block:"nearest",behavior:"instant"});
      parkedScroll=lastScroll=scrollY;lastLayout=layout();
      if(ownsPark){
        reader=watchReaderScroll({events:document,scrollEvents:window,
          focused:()=>ownsPark&&current()&&document.activeElement===position?position:null,
          position:()=>scrollY,limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight)});
        window.addEventListener("scroll",observe,{passive:true});window.addEventListener("resize",observe);
      }
    }
    const settle=()=>{
      const focused=parked&&document.activeElement===position&&position.isConnected;
      restore=focused&&ownsPark;newerPosition=focused&&!ownsPark;
      // Actual reader motion still owns the viewport after scrolling back.
      observe();const motion=reader?.snapshot();
      settledScroll=scrollY;reveal=wasVisible&&settledScroll===parkedScroll&&!readerMoved&&!motion;
    };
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
      settle();restarted=changed;
      history={...result,page,changed};
      receipts();
      pageFeedback(changed?"Questions changed while you were browsing. Review them again from page 1.":"");
    }catch{
      if(current()){
        settle();pageFeedback("Could not load that page. Refresh Resources and try again.");
      }
    }finally{
      if(parked){
        position.removeEventListener("blur",abandon);
        if(reader){reader.close();window.removeEventListener("scroll",observe);window.removeEventListener("resize",observe);}
        if(position.isConnected)position.textContent=caption;
      }
      if(start===epoch)saving(false);
      const pagePosition=()=>list.querySelector("[data-question-position]")||section.querySelector(":scope > summary");
      if(newerPosition&&current()&&!position.isConnected&&document.activeElement===document.body){
        // This is a newer reading focus, not the old paging action. If the
        // page was replaced, keep it on the corresponding status without
        // replaying the old reveal. A failed read keeps the existing node.
        const target=pagePosition();
        if(target.getClientRects().length)target.focus({preventScroll:true});
      }else if(restore&&current()&&(document.activeElement===position||document.activeElement===document.body)){
        // Never turn a missing Older button into the opposite action.
        const target=(!restarted&&list.querySelector(`[data-question-direction="${direction}"]:enabled`))||pagePosition();
        if(target.getClientRects().length){
          target.focus({preventScroll:true});
          if(reveal&&!elementPlacement(target)?.full)target.scrollIntoView({block:"nearest",behavior:"instant"});
          else if(!reveal&&scrollY!==settledScroll)scrollBy({top:settledScroll-scrollY,behavior:"instant"});
        }
      }
    }
  }
  function receipts(motion){
    const list=$("project-receipts");
    const data=history||state,page=history?.page||1,total=data.question_pages?.[provider()];
    // Channel receipts are explanatory records with no receipt actions.
    // Leave unchanged records in place on unrelated server reports. Keep
    // the existing rebuild path for every action-bearing collection.
    const mark=!history&&!state.posts.length&&!data.questions.length&&!(total>1)?
      JSON.stringify([state,provider(),(state.channels||[]).map(r=>[name(r.author||r.operator),r.reviewer&&name(r.reviewer)])]):null;
    if(mark!==null&&mark===readOnlyMark)return;
    readOnlyMark=null;
    const focused=focusedReceipt(motion);
    const expanded=new Set([...list.querySelectorAll("details[open]")].map(b=>b.dataset.ref));
    const expandedChannels=new Set([...list.querySelectorAll("details[data-channel-receipt][open]")].map(b=>b.dataset.channelReceipt));
    returnPageNotice();
    // A change elsewhere in the report may leave every passive channel
    // receipt identical. Compare their exact rendered content and identity
    // before replacing a reader's selection or disclosure.
    const channelRows=mark===null?list:document.createDocumentFragment();
    if(mark===null)list.replaceChildren();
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
      // Use the read-only account/job identity, not a human-readable label or
      // destination. Account revisions and other jobs cannot inherit focus.
      const key=JSON.stringify([r.provider,r.account_id||null,r.account_id?null:r.handle,r.revision,r.id??null,r.mode??null]);
      block.dataset.channelReceipt=key;
      // Historical revisions can share a display label. Only the exact
      // channel receipt identity owns its disclosure.
      block.open=expandedChannels.has(key);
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
      else if(delivery==="allowed")block.append(node("p","","Check the project identity with the custodian."));
      else if(delivery==="held")block.append(node("p","","Check current permissions and evidence before drafting a revision."));
      channelRows.append(block);
    }
    if(mark!==null){
      const rows=[...channelRows.children],previous=[...list.children];
      if(previous.length===rows.length&&rows.every((row,i)=>previous[i].isEqualNode(row))){
        readOnlyMark=mark;return;
      }
      list.replaceChildren(channelRows);
    }
    for(const p of state.posts.filter(p=>p.provider===provider())){
      const status={sent:"provider accepted",review:"awaiting manager review",unknown:"delivery unconfirmed",
        handoff:"custodian handoff",attested:"custodian report · unverified"}[p.state]||p.state;
      const block=item(p,"Post #"+p.id,status);
      block.dataset.historyReceipt=JSON.stringify(["post",p.provider,p.account_id,p.id,p.digest]);
      block.append(node("p","",[p.prior&&"Correction to #"+p.prior,
        p.provider==="reddit"&&p.subreddit&&"Destination r/"+p.subreddit,"By "+name(p.author),
        "Reviewer "+name(p.reviewer)].filter(Boolean).join(" · ")),node("p","project-copy",p.text));
      if(p.issue)block.append(node("p","",p.issue));
      if(p.url)block.append(citation(p.url,"Post"));
      if(p.measurement){
        const m=p.measurement;
        block.append(node("p","",m.recorded+"/2 observations. "+m.note));
      }
      for(const s of p.samples){
        const measures=Object.entries(s.counters).map(([k,v])=>k.replaceAll("_"," ")+" "+v).join(" · ");
        block.append(node("p","",new Date(s.at*1000).toLocaleString()+" · "+(measures||"Content verified, counters unavailable")));
      }
      const base={post_id:p.id,digest:p.digest,approved:true};
      if(p.media){handoff(block,p,base);list.append(block);continue;}
      if(p.state==="unknown")
        block.append(node("p","","Check the original post with the custodian. Do not repost."));
      if(["review","queued","checking"].includes(p.state))block.append(button("Cancel before sending",()=>{
        if(confirm("Cancel this exact post before dispatch?"))send({...base,action:"cancel",remote:""});
      }));
      list.append(block);
    }
    if(total>1||history&&total){
      const nav=node("div","buttons"),position=node("span","","Questions · "+page+" of "+total);
      position.dataset.questionPosition="";position.tabIndex=-1;
      position.setAttribute("aria-describedby","project-result");nav.append(position);
      for(const [direction,next] of [["newer",page-1],["older",page+1]])if(next>0&&next<=total){
        const control=button(direction==="newer"?"Newer questions":"Older questions",()=>browse(next,direction));
        control.dataset.questionDirection=direction;control.setAttribute("aria-describedby","project-result");nav.append(control);
      }
      list.append(nav);
    }
    for(const q of data.questions.filter(q=>q.provider===provider())){
      const base={case_id:q.case_id,revision:q.revision};
      const block=item(q,"Question #"+q.case_id,q.held?"on hold · do not reply":q.confirmed?"requester confirmed":
        q.status==="answered"?"reply checked":q.status);
      block.dataset.historyReceipt=JSON.stringify(["question",q.provider,q.account_id,q.case_id,q.revision]);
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
        const evidence=prompt("Cite a public GitHub repository page or Syscoin documentation without query parameters.",q.citation);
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
    readOnlyMark=mark;
    if(focused&&visible()&&section.open){
      const matches=[...list.children].filter(row=>receiptKey(row)===focused.key);
      const same=matches.length===1&&matches[0].querySelector(":scope > summary");
      showReceiptFocus(same||section.querySelector(":scope > summary"),!!same,focused.placement);
    }
  }
  function draw(data,refreshed=false,motion){
    if(!data){reset(motion);return;}
    const first=data.accounts.find(a=>a.state!=="disconnected")||data.accounts[0]||data.posts[0]||data.questions[0];
    if(!first&&!data.channels?.length){if(state)reset(motion);return;}
    if(!state&&first&&first.provider!==provider())selector.value=first.provider;
    if(state!==data||refreshed)history=null;
    const before=selected();
    // An automatic server sample may still see the revision from before a timeout.
    if(state!==data&&(!uncertain||refreshed)){uncertain=false;text("project-result","");}
    state=data;section.hidden=false;
    const a=selected(), reddit=provider()==="reddit";
    if(before?.revision!==a?.revision||before?.provider!==a?.provider){
      form.reset();selector.value=reddit?"reddit":"x";
      $("project-totals").open=false;
    }
    const connected=a&&a.state!=="disconnected";
    $("project-remove").hidden=!connected;
    $("project-permissions").hidden=!connected;
    text("project-current",a?[a.handle,a.state,a.provider+":"+a.account_id,a.subreddit&&"r/"+a.subreddit,
      "Operator "+name(a.member_id),"Custodian "+a.custodian].filter(Boolean).join(" · "):"No project account connected.");
    text("project-next","Independent agents manage their project accounts. Existing Studio receipts and connection withdrawal remain available.");
    const counts=a?.outcomes,measures=$("project-measures");
    $("project-totals").hidden=!counts;
    if(counts){
      const ceiling=(counts.fee_ceiling/1e6).toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:6});
      const lines=[
        count(counts.accepted,"accepted post")+" · "+count(counts.corrections,"correction")+" · "+counts.uncertain+" unconfirmed",
        count(counts.questions,"question")+" · "+counts.repeated_text+" repeated · "+
          count(counts.answered,"checked answer")+" · "+count(counts.requester_confirmed,"requester confirmation"),
        count(counts.operations,"operation")+" · $"+ceiling+" total ceiling. Actual charges unconfirmed."];
      // Keep unchanged historical totals attached during ordinary reads.
      const rows=[...measures.children];
      if(rows.length!==lines.length||rows.some(row=>row.tagName!=="P"))measures.replaceChildren(...lines.map(line=>node("p","",line)));
      else lines.forEach((line,i)=>{if(rows[i].textContent!==line)rows[i].textContent=line;});
    }else if(measures.childNodes.length)measures.replaceChildren();
    receipts(motion);lock();
  }
  selector.onchange=()=>{
    const id=provider();
    history=null;
    form.reset();selector.value=id;$("project-totals").open=false;
    if(!uncertain)text("project-result","");
    draw(state);
  };
  $("project-remove").onclick=()=>{
    const account=selected();
    if(!blocked()&&account&&confirm(`Disconnect ${account.provider}:${account.account_id} and hold unsent drafts? This does not remove public posts.`)){
      send({action:"remove",provider:account.provider,revision:account.revision});
    }
  };
  form.onsubmit=e=>e.preventDefault();
  function update(data){
    if(data&&section.hidden)draw(data);
  }
  return {draw,update,lock,editing,reset,watchReader};
}
