import { $, node, text, watchFocusedReader } from "./ui.js";

// Display one bubble per authorized chain, in the first slot on this page.
// Keep the event IDs for quote jumps and the original thread. Only the server
// can join versions across a page boundary or decide that history is visible.
const id=n=>Number.isSafeInteger(n)&&n>0&&Number.isSafeInteger(n+1);
export function revision(item){
  const v=item?.edit;
  if(v&&item.member_id==="owner"&&!item.held&&!item.simulated&&!item.inferred&&!item.superseded&&
    id(v.original)&&id(v.current)&&id(v.previous)&&v.original<=v.previous&&v.previous<v.current&&
    v.original<=item.id&&item.id<=v.current&&typeof v.body==="string"&&v.body.trim())return v;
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
    for(const task of source.tasks||[])if(!row.tasks.some(t=>t.key===task.key))row.tasks.push(task);
  }
  return rows;
}
export function messageAt(log,key){
  if(!id(key))return null;
  return log.querySelector('article[data-message="'+key+'"],article[data-versions~="'+key+'"]');
}
export function editable(item){
  return id(item?.id)&&item.member_id==="owner"&&item.editable!==false&&!item.held&&!item.simulated&&!item.inferred&&
    !item.work&&!item.work_unavailable&&!item.app_card&&!item.meet_delivery&&!item.media?.length&&
    (!item.kind||item.kind==="message"||item.kind==="group")&&!!item.body?.trim()&&
    (!item.superseded&&!item.superseded_by&&!item.supersedes||!!revision(item));
}

// The editor owns only plain text. Neither composer (nor a pending attachment,
// citation, call, selected mention or quote) participates in an edit.
export function messageEdits({api,scope,sameAudience,confirmed,size,refresh}){
  const dialog=$("message-edit"),field=$("edit-body"),save=$("edit-save"),cancel=$("edit-cancel");
  const history=$("message-history"),versions=$("edit-versions"),more=$("versions-more");
  let active,returning;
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
  function close(restore=true,saved){
    const s=active;
    if(!s)return;
    active=null;
    if(s.modal.open)s.modal.close();
    field.value="";field.hidden=$("edit-note").hidden=false;versions.replaceChildren();
    text("edit-note","");text("edit-status","");text("versions-status","");
    if(!restore||!s.log.isConnected)return;
    const row=saved?s.log.querySelector('article[data-current="'+saved+'"]'):
      messageAt(s.log,s.id)||messageAt(s.log,s.anchor)||
      s.log.querySelector('article[data-original="'+s.original+'"]');
    const target=row?.querySelector(s.modal===history?".edit-history":".message-more")||s.log;
    if(target===s.log&&!target.hasAttribute("tabindex"))target.tabIndex=-1;
    target.focus({preventScroll:true});
    if(document.activeElement===target)target.scrollIntoView({block:"nearest",inline:"nearest"});
    if(saved&&!row&&document.activeElement===s.log)
      returning={id:saved,log:s.log,reader:watchFocusedReader(s.log,{port:s.log})};
  }
  function same(s,now){
    return now?.key===s.key&&(!s.group||now.group&&sameAudience(s.group,now.group));
  }
  function start(item,log,modal){
    const now=scope(),v=revision(item);
    if(!now||active||!log.isConnected||!messageAt(log,item.id))return;
    release();
    return active={...now,modal,log,anchor:item.id,original:v?.original||item.id,id:v?.current||item.id,initial:v?.body||item.body};
  }
  function controls(status=""){
    const s=active;
    if(s?.modal!==dialog)return;
    const info=size(field.value),body=field.value.trim(),pending=!!s.request;
    field.readOnly=!!(s.busy||pending);
    cancel.disabled=!!s.busy;
    cancel.textContent=pending&&!s.busy?"Close":"Cancel";
    save.textContent=s.check?"Check status":pending?"Retry save":"Save";
    save.disabled=!!(s.busy||!s.check&&(!body||body===s.initial.trim()||info.over));
    const tag=/(?:^|[\s(,¿¡«“])@(?=[\p{L}\p{N}_])/u;
    const mention=s.group&&(tag.test(body)||tag.test(s.initial));
    const cue=status||info.hint||(mention?"To notify someone new, @mention them in a reply.":"");
    if($("edit-status").textContent!==cue)text("edit-status",cue);
  }
  function open(item,log){
    if(!editable(item))return;
    const s=start(item,log,dialog);
    if(!s)return;
    field.value=s.initial;
    $("edit-note").replaceChildren(node("bdi","",s.destination)," · Earlier versions stay in history.");
    controls();
    dialog.showModal();field.focus();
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
  function retire(s,message){
    if(active!==s)return;
    close();text("receipt",message);
  }
  function changed(s){
    retire(s,"The message or its audience changed. Reopen it to see the latest version.");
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
        changed(s);refresh();return;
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
      const body=field.value.trim();
      if(!body||body===s.initial.trim()||size(body).over)return controls();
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
  // Native keyboard focus can reveal just the caret on a short screen.
  field.onfocus=()=>{if(field.matches(":focus-visible"))field.scrollIntoView({block:"nearest"});};
  field.oninput=()=>{if(active)active.refusal="";controls();};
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
    s.busy=true;more.disabled=true;text("versions-status","Loading previous version…");
    try{
      const row=await read(s,s.before),v=revision(row);
      if(active!==s)return;
      if(!v||v.current!==s.id||v.original!==s.original||row.superseded_by!==s.parent)return changed(s);
      const first=row.id===s.original;
      if(!first&&!(id(row.supersedes)&&row.supersedes<row.id))return changed(s);
      s.parent=row.id;s.before=first?null:row.supersedes;
      const article=addVersion(first?"Original":"Previous",row.body,row.created_at);
      more.hidden=first;more.textContent="Earlier version";text("versions-status","");
      if(focus){article.tabIndex=-1;article.focus();article.scrollIntoView({block:"nearest"});}
    }catch(error){
      if(active!==s)return;
      if(denied(error))return changed(s);
      text("versions-status","Couldn’t load this version.");more.hidden=false;more.textContent="Retry";
    }finally{
      if(active===s){s.busy=false;more.disabled=false;}
    }
  }
  function inspect(item,log){
    const v=revision(item);
    if(!v)return;
    const s=start(item,log,history);
    if(!s)return;
    s.parent=v.current;s.before=v.previous;
    more.hidden=true;
    addVersion("Current",v.body,v.created_at);
    history.showModal();history.scrollTop=0;previous(s);
  }
  more.onclick=()=>previous(active,true);
  $("versions-close").onclick=()=>close();
  history.oncancel=e=>{e.preventDefault();close();};
  function reconcile(s,row){
    if(!row||row.editable===false||row.held||row.superseded||row.simulated||row.inferred||row.member_id!=="owner")return changed(s);
    if(s.busy||s.request)return;
    const v=revision(row);
    if((v?.current||row.id)!==s.id||(v?.body||row.body)!==s.initial||row.superseded_by&&!v)return changed(s);
  }
  function observe(list,log){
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
    field.value="";field.hidden=$("edit-note").hidden=true;
    save.disabled=true;text("edit-status","Checking message…");
  }
  return {open,inspect,observe,visibility,handoff,pending:id=>active?.id===id&&!!active.request,reset(){release();close(false);},unavailable(error){
    release();
    if(active&&denied(error))changed(active);
  }};
}
