import { $, node, text, readablePosts, watchFocusedReader, ownedReader, elementPlacement, trimUnicodeWhitespace } from "./ui.js";

// Display one bubble per authorized chain, in the first slot on this page.
// Keep the event IDs for quote jumps and the original thread. Only the server
// can join versions across a page boundary or decide that history is visible.
const id=n=>Number.isSafeInteger(n)&&n>0&&Number.isSafeInteger(n+1);
export function revision(item){
  const v=item?.edit;
  if(v&&item.member_id==="owner"&&!item.held&&!item.simulated&&!item.inferred&&!item.superseded&&
    id(v.original)&&id(v.current)&&id(v.previous)&&v.original<=v.previous&&v.previous<v.current&&
    v.original<=item.id&&item.id<=v.current&&typeof v.body==="string"&&trimUnicodeWhitespace(v.body))return v;
}
export function displayPosts(items){
  const shown=new Map(),rows=[];
  for(const source of items){
    const v=revision(source);
    if(!v){rows.push(source);continue;}
    let row=shown.get(v.original);
    if(!row){
      row={...source,body:v.body,versions:[],tasks:[]};
      if(row.reply?.id===row.supersedes)delete row.reply;
      shown.set(v.original,row);rows.push(row);
    }
    row.versions.push(source.id);
    // The first visible version can change as the page rolls forward.
    // Keep the event that actually carries each task link.
    for(const task of source.tasks||[])if(!row.tasks.some(t=>t.key===task.key))
      row.tasks.push({...task,sourceId:source.id});
  }
  return rows;
}
export function messageAt(log,key){
  if(!id(key))return null;
  return log.querySelector('article[data-message="'+key+'"],article[data-versions~="'+key+'"]');
}
export function editable(item){
  return id(item?.id)&&item.member_id==="owner"&&item.editable!==false&&!item.held&&!item.simulated&&!item.inferred&&
    !item.app_card&&!item.meet_delivery&&!item.media?.length&&
    (!item.kind||item.kind==="message"||item.kind==="group")&&!!trimUnicodeWhitespace(item.body||"")&&
    (!item.superseded&&!item.superseded_by&&!item.supersedes||!!revision(item));
}

// The editor owns only plain text. Neither composer (nor a pending attachment,
// citation, call, selected mention or quote) participates in an edit.
export function messageEdits({api,draftReader,scope,sameAudience,confirmed,size,refresh}){
  const dialog=$("message-edit"),field=$("edit-body"),save=$("edit-save"),cancel=$("edit-cancel");
  const history=$("message-history"),versions=$("edit-versions"),more=$("versions-more");
  const restoreDraft=$("edit-restore");
  let active,returning,interrupted,changeLabel;
  const draft=draftReader(field,{port:dialog,reveal:revealEditor});
  function revealEditor(){
    const place=elementPlacement(field);
    if(place&&!place.full&&place.rect.height<=place.clip.bottom-place.clip.top)
      field.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
  }
  new ResizeObserver(draft.resize).observe(field);
  draft.keepTabSelection(dialog,()=>active);
  // The composer also carries delivery and audience updates. Retire only
  // this editor's notice when its recovery offer is consumed or withdrawn.
  function changeNotice(target,message){
    changeLabel?.remove();changeLabel=null;
    if(target){
      changeLabel=document.createTextNode(message);
      $(target).replaceChildren(changeLabel);
    }
  }
  function release(){
    returning?.reader.close();returning=null;
  }
  // Saving the oldest visible message can move the edited bubble to the
  // opposite end of the next page. Wait for its actual, authorized row.
  function handoff(list,log){
    const saved=returning;
    if(!saved||saved.log!==log)return;
    if(!saved.reader.reveal()){release();return;}
    const matches=row=>revision(row)?.current===saved.id;
    if(!matches(list.root)&&!list.items.some(matches))return;
    release();
    return ()=>{
      const button=log.querySelector('article[data-current="'+saved.id+'"] .message-more');
      if(!button||document.activeElement!==log)return;
      button.focus({preventScroll:true});
      button.scrollIntoView({block:"nearest",inline:"nearest"});
    };
  }
  // WebKit can traverse backwards into the previous modal. Keep only
  // the actual underlying message reader inert for this edit/history visit.
  function showLayer(s){
    const prior=s.log.closest("dialog:modal");
    s.modal.showModal();
    if(prior&&!prior.inert){s.covered=prior;prior.inert=true;}
  }
  function closeLayer(s){
    if(s.covered){s.covered.inert=false;delete s.covered;}
    if(s.modal.open)s.modal.close();
  }
  // A browser can move scrollTop to keep the same line in place when an
  // earlier message grows. Check that line before applying the saved page.
  function readingPost(log){
    const bounds=log.getBoundingClientRect();
    for(const {id,rect} of readablePosts(log,bounds))return {id,y:rect.top-bounds.top};
  }
  function close(restore=true,saved){
    const s=active;
    if(!s)return;
    active=null;s.historyReader?.close();draft.reset();
    closeLayer(s);
    if(s.modal===history)text("versions-title","Edit history");
    field.value="";field.hidden=$("edit-note").hidden=false;versions.replaceChildren();
    restoreDraft.hidden=true;
    text("edit-note","");text("edit-status","");text("versions-status","");
    if(!restore||!s.log.isConnected)return;
    const row=saved?s.log.querySelector('article[data-current="'+saved+'"]'):
      messageAt(s.log,s.id)||messageAt(s.log,s.anchor)||
      s.log.querySelector('article[data-original="'+s.original+'"]');
    const target=row?.querySelector(s.modal===history?".edit-history":".message-more")||s.log;
    if(target===s.log&&!target.hasAttribute("tabindex"))target.tabIndex=-1;
    target.focus({preventScroll:true});
    if(document.activeElement===target)target.scrollIntoView({block:"nearest",inline:"nearest"});
    if(saved&&!row&&document.activeElement===s.log){
      const log=s.log,post=readingPost(log);
      const anchored=()=>{
        const next=readingPost(log);
        return !!post&&next?.id===post.id&&Math.abs(next.y-post.y)<=.5;
      };
      returning={id:saved,log,reader:watchFocusedReader(log,{port:log,anchored})};
    }
  }
  function same(s,now){
    return now?.key===s.key&&(!s.group||now.group&&sameAudience(s.group,now.group));
  }
  function start(item,log,modal){
    const now=scope(),v=revision(item);
    if(!now||active||!log.isConnected||!messageAt(log,item.id))return;
    release();
    const s={...now,modal,log,anchor:item.id,original:v?.original||item.id,id:v?.current||item.id,initial:v?.body||item.body};
    const matching=interrupted&&same(interrupted,s)&&interrupted.original===s.original;
    // An exact read can see a newer version before the conversation does.
    // Keep the correction until that version (or a successor) is on screen.
    if(matching&&s.id<interrupted.id){
      if(changeLabel)changeLabel.data=interrupted.value?
        "New version. Reopen once it appears to restore your draft.":"New version. Reopen once it appears.";
      refresh();
      return;
    }
    // Reading history can reveal another revision without consuming the offer.
    if(matching&&interrupted.value&&trimUnicodeWhitespace(interrupted.value)!==trimUnicodeWhitespace(s.initial))s.draft=interrupted.value;
    if(modal===dialog)interrupted=null;
    if(!interrupted)changeNotice();
    return active=s;
  }
  function controls(status=""){
    const s=active;
    if(s?.modal!==dialog)return;
    const info=size(field.value),body=trimUnicodeWhitespace(field.value),pending=!!s.request;
    if(s.busy&&document.activeElement===save)s.resumeSave=true;
    field.readOnly=!!(s.busy||pending);
    restoreDraft.hidden=!s.draft||field.readOnly||!!s.parked;
    cancel.disabled=!!s.busy;
    cancel.textContent=pending&&!s.busy?"Close":"Cancel";
    save.textContent=s.check?"Check status":pending?"Retry save":"Save";
    save.disabled=!!(s.busy||!s.check&&(!body||body===trimUnicodeWhitespace(s.initial)||info.over||info.invalid));
    const tag=/(?:^|[\p{White_Space}(,¿¡«“])@(?=[\p{L}\p{N}_])/u;
    const mention=s.group&&(tag.test(body)||tag.test(s.initial));
    const cue=status||info.hint||(mention?"To notify someone new, @mention them in a reply.":"");
    if($("edit-status").textContent!==cue)text("edit-status",cue);
    if(!s.busy&&s.resumeSave){
      s.resumeSave=false;
      // Disabling the pressed Save button drops focus to the document.
      // Restore the next action unless the reader moved elsewhere.
      if(!document.hidden&&dialog.open&&!save.disabled&&
         (document.activeElement===document.body||document.activeElement===dialog))save.focus();
    }
  }
  function open(item,log){
    if(!editable(item))return;
    const s=start(item,log,dialog);
    if(!s)return;
    field.value=s.initial;
    $("edit-note").replaceChildren(node("bdi","",s.destination)," · Earlier versions stay in history.");
    controls();
    showLayer(s);field.focus();
    field.setSelectionRange(field.value.length,field.value.length);
  }
  // Read the exact original event. A receipt alone cannot authorize displaying
  // a version, and a failed write response can arrive after a successful save.
  async function read(s,event){
    const group=!!s.group,member=group?s.key:s.key.slice(3);
    const result=await api(group?"conversation":"messages",null,
      "&member="+encodeURIComponent(member)+"&before="+(event+1));
    if(active!==s||!same(s,scope())||(group?result.thread:result.member)!==member||
       group&&(!result.group||!sameAudience(s.group,result.group)))return;
    return result.items.find(row=>row.id===event&&row.member_id==="owner"&&!row.held&&!row.simulated&&!row.inferred);
  }
  function changed(s,row){
    if(active!==s)return;
    // Reading another message's history doesn't start an edit. If that
    // history goes stale, close it without replacing the original offer.
    if(s.modal===history&&interrupted&&interrupted.original!==s.original&&same(interrupted,scope()))
      return close();
    // Only a verified newer version with the same audience can carry an
    // unsent correction into the next edit. Never carry a pending request.
    const v=revision(row),newer=v?.original===s.original&&v.current>s.id;
    // A hidden tab clears the field. Only the authorized recheck can
    // bring its unsent text back, even if the message changed meanwhile.
    const value=s.draft??s.parked?.value??field.value;
    const draft=newer&&!s.request&&!s.receipt&&trimUnicodeWhitespace(value)&&value!==s.initial&&trimUnicodeWhitespace(value)!==trimUnicodeWhitespace(v.body)?value:null;
    interrupted=newer&&editable(row)&&!document.hidden&&same(s,scope())?
      {key:s.key,group:s.group,original:s.original,id:v.current,value:draft}:null;
    close();
    // The main receipt is hidden while a narrow thread is open. Keep the
    // explanation in that thread, separate from any unsent reply or retry.
    if(s.log.closest("#side-discussion")&&s.log.getClientRects().length){
      const reason=newer?"New version.":"Message or audience changed.";
      changeNotice("thread-edit-status",interrupted?.value?"New version. Reopen to restore your draft.":
        reason+(s.modal===dialog?" Edit closed.":" History closed."));
      $("thread-edit-status").scrollIntoView({block:"nearest",inline:"nearest"});
    }else changeNotice("receipt",interrupted?.value?"New version. Reopen Edit message to restore your draft.":
      "The message or its audience changed. Reopen it to see the latest version.");
  }
  const denied=error=>[401,403,404,410].includes(error.status);
  async function check(s){
    if(document.hidden){s.busy=false;return;}
    s.busy=true;controls("Checking the saved message…");
    try{
      const item=await read(s,s.id);
      if(active!==s)return;
      if(document.hidden){s.busy=false;return;}
      const v=revision(item);
      if(v&&v.previous===s.id&&v.body===s.request?.body&&(!s.receipt||s.receipt===v.current)){
        confirmed(s.id,v.current,s.responders);
        close(true,v.current);refresh();return;
      }
      if(!editable(item)||(v?.current||item.id)!==s.id||item.body!==s.initial){
        changed(s,item);refresh();return;
      }
      if(s.parked){
        const {value,start,end,direction}=s.parked;
        s.parked=null;field.value=value;field.hidden=$("edit-note").hidden=false;
        field.setSelectionRange(start,end,direction);
        if(document.activeElement===document.body||document.activeElement===dialog)field.focus();
      }
      s.check=!!s.receipt;
      s.busy=false;
      controls(s.receipt?"Saved. Check again to see the latest version.":s.request?"Save unconfirmed. Retry this edit or close.":s.refusal);
    }catch(error){
      if(active!==s)return;
      if(denied(error))return changed(s);
      s.busy=false;s.check=true;
      controls("Couldn’t check this message. Check again when connected.");
    }
  }
  $("edit-form").onsubmit=async e=>{
    e.preventDefault();
    const s=active,now=scope();
    if(s?.modal!==dialog||s.busy||save.disabled||e.submitter!==save)return;
    if(!same(s,now))return changed(s);
    if(s.check)return check(s);
    if(!now.writable){controls("Check this conversation before saving.");return;}
    if(!s.request){
      const body=trimUnicodeWhitespace(field.value),info=size(field.value);
      if(!body||body===trimUnicodeWhitespace(s.initial)||info.over||info.invalid)return controls();
      const address=s.group?{group_id:s.group.id,revision:s.group.revision}:{member_id:s.key.slice(3)};
      s.refusal="";
      s.request={...address,body,reply_to:s.id,supersedes:s.id,version:now.version,request_id:crypto.randomUUID()};
    }
    s.verifying=null;
    s.busy=true;controls("Saving…");
    try{
      const result=await api(s.group?"group-message":"message",s.request);
      if(id(result.event_id)){
        s.receipt=result.event_id;
        s.responders=result.responders;
      }
    }catch(error){
      if(active!==s)return;
      if(denied(error))return changed(s);
      // Studio checks a matching receipt before reporting a version conflict.
      // A transient failure cannot release this exact retry in the same way.
      if(error.status===409||!s.uncertain&&error.status>=400&&error.status<500&&error.status!==408){
        s.request=null;s.busy=s.uncertain=false;
        s.refusal=error.message||"Couldn’t save. Review your edit.";
        if(error.status===409)refresh();
        if(s.parked||error.status===409)return check(s);
        controls(s.refusal);
        return;
      }
      s.uncertain=true;
    }
    if(active===s)await check(s);
  };
  // Keep the focused editor in view when the keyboard changes the available
  // height. The dialog reader releases on blur or deliberate scrolling.
  field.onfocus=()=>{
    if(!field.matches(":focus-visible"))return;
    field.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    ownedReader(field,{port:dialog,revealOrigin:true})?.follow();
  };
  field.oninput=()=>{
    draft.edit();
    revealEditor();
    if(active){active.refusal="";active.draft=null;}
    controls();
  };
  restoreDraft.onclick=()=>{
    const s=active;
    if(document.hidden||!s?.draft||restoreDraft.hidden||field.value!==s.initial||s.busy||s.request||s.parked)return;
    if(!same(s,scope()))return changed(s);
    field.value=s.draft;s.draft=null;controls();field.focus();
    field.setSelectionRange(field.value.length,field.value.length);
  };
  cancel.onclick=()=>close();
  dialog.oncancel=e=>{e.preventDefault();if(!active?.busy)close();};
  function addVersion(label,body,stamp){
    const article=node("article"),line=node("small"),date=new Date(stamp*1000);
    line.append(node("strong","",label),node("time","",date.toLocaleString()));
    article.append(line,node("p","",body));versions.append(article);
    return article;
  }
  async function previous(s,focus=false){
    if(active!==s||s.busy||!s.before)return;
    const status=$("versions-status");
    // Explicit pagination owns the current reader, not any later choice of
    // Close, another control, or a deliberate reading position.
    if(focus&&document.hasFocus()&&document.activeElement!==more)more.focus({preventScroll:true});
    const reader=focus?ownedReader(more,{port:history,current:()=>active===s&&history.open&&!document.hidden&&document.hasFocus()}):null;
    s.historyReader=reader;
    s.busy=true;text("versions-status","Loading previous version…");
    if(reader)reader.park(status,()=>{more.disabled=true;});else more.disabled=true;
    const preserve=y=>()=>{history.scrollTop=Math.min(y,Math.max(0,history.scrollHeight-history.clientHeight));};
    try{
      const row=await read(s,s.before),v=revision(row);
      if(active!==s)return;
      if(!v||v.current!==s.id||v.original!==s.original||row.superseded_by!==s.parent)return changed(s,row);
      const first=row.id===s.original;
      if(!first&&!(id(row.supersedes)&&row.supersedes<row.id))return changed(s);
      const reveal=reader?.beforeApply(),y=history.scrollTop;
      s.parent=row.id;s.before=first?null:row.supersedes;
      const article=addVersion(first?"Original":"Previous",row.body,row.created_at);
      more.hidden=first;more.textContent="Earlier version";more.disabled=false;text("versions-status","");
      if(reader){
        const target=first||reveal?article:more;
        if(target===article)article.tabIndex=-1;
        reader.handoff(target,preserve(y));
        // An entire long version may not fit. Reveal its beginning only
        // for a reader who stayed with the explicit earlier-version action.
        if(reveal&&document.activeElement===article){
          const label=article.querySelector("small");
          if(!elementPlacement(label)?.full)label.scrollIntoView({block:"nearest",inline:"nearest"});
        }
      }
    }catch(error){
      if(active!==s)return;
      if(denied(error))return changed(s);
      reader?.beforeApply();const y=history.scrollTop;
      text("versions-status","Couldn’t load this version.");more.hidden=false;more.textContent="Retry";more.disabled=false;
      reader?.handoff(more,preserve(y));
    }finally{
      reader?.close();
      if(active===s){s.busy=false;more.disabled=false;if(s.historyReader===reader)s.historyReader=null;}
    }
  }
  function inspect(item,log){
    const v=revision(item);
    if(!v)return;
    const s=start(item,log,history);
    if(!s)return;
    s.parent=v.current;s.before=v.previous;
    text("versions-title","Edit history · Message #"+s.original);
    more.hidden=true;
    addVersion("Current",v.body,v.created_at);
    showLayer(s);history.scrollTop=0;previous(s);
  }
  more.onclick=()=>previous(active,true);
  $("versions-close").onclick=()=>close();
  history.oncancel=e=>{e.preventDefault();close();};
  function reconcile(s,row){
    if(!row||row.editable===false||row.held||row.superseded||row.simulated||row.inferred||row.member_id!=="owner")return changed(s);
    if(s.busy||s.request)return;
    const v=revision(row);
    if((v?.current||row.id)!==s.id||(v?.body||row.body)!==s.initial||row.superseded_by&&!v)return changed(s,row);
  }
  function observe(list,log){
    if(interrupted&&(!same(interrupted,scope())||interrupted.group&&
       (!list.group||!sameAudience(interrupted.group,list.group)))){
      interrupted=null;
      changeNotice();
    }
    const s=active;
    if(!s||document.hidden)return;
    if(!same(s,scope())||s.group&&(!list.group||!sameAudience(s.group,list.group)))return changed(s);
    const rows=list.root?[list.root,...list.items]:list.items;
    const row=rows.find(i=>i.id===s.id||i.id===s.anchor);
    if(!row&&s.log!==log)return;
    // New messages can push a perfectly valid source past the page edge.
    // Check that ID without locking the field while the author is typing.
    if(!row&&list.before>s.anchor){
      if(s.verifying||s.busy||s.parked||s.request)return;
      const token=s.verifying={};
      read(s,s.id).then(source=>{
        if(active===s&&s.verifying===token)reconcile(s,source);
      },error=>{
        if(active===s&&s.verifying===token&&denied(error))changed(s);
      }).finally(()=>{if(s.verifying===token)s.verifying=null;});
      return;
    }
    s.verifying=null;
    reconcile(s,row);
  }
  // A parked editor resumes only after checking the same author, source
  // and audience. A hidden page must never retry a write on its own.
  function visibility(){
    if(document.hidden)release();
    const s=active;
    if(!s)return;
    if(!document.hidden){
      if(s.parked&&!s.busy)check(s);
      return;
    }
    if(s.modal===history)return close(false);
    s.verifying=null;
    if(!s.parked)s.parked={value:field.value,start:field.selectionStart,end:field.selectionEnd,direction:field.selectionDirection};
    draft.reset();field.value="";field.hidden=$("edit-note").hidden=true;
    save.disabled=true;text("edit-status","Checking message…");
  }
  return {open,inspect,observe,visibility,handoff,pending:id=>active?.id===id&&!!active.request,reset(){interrupted=null;changeNotice();release();close(false);},unavailable(error){
    if(denied(error)){interrupted=null;changeNotice();}
    release();
    if(active&&denied(error))changed(active);
  }};
}
