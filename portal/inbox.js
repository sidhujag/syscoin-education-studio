import { $, node, text } from "./ui.js";

function decisionLabel(title){
  if(!title)return "Decision needed";
  return title==="Decision needed"||title.startsWith("Decision needed · ")?title:"Decision needed · "+title;
}

// One inbox per owner, shared across browsers. Only a local opt-in and numeric
// notification watermark live on this device. Never put chat text in OS alerts.
export function inboxPanel({api,owner,name,open,reading,refresh,canSwitch,version}){
  const dialog=$("chat-inbox"),alerts=new Map(),reads=new Map(),sent=new Map();
  const opt="studio.chat.alerts",mark="studio.chat.last",list=$("inbox-items");
  let current=[],ready=false,hiddenTimer,serial=0,rendered="",cleanupSeq=0;
  let unavailable=false,watching=null,releaseLock,offpage=0;
  function supported(){return !unavailable&&typeof Notification==="function"&&typeof Notification.requestPermission==="function";}
  function enabled(){
    try{return supported()&&Notification.permission==="granted"&&localStorage.getItem(opt)==="1";}catch{return false;}
  }
  function permissions(){
    const btn=$("inbox-notify");
    const ok=supported()&&Notification.permission!=="denied";
    btn.disabled=!ok;
    btn.setAttribute("aria-pressed",String(enabled()));
    btn.textContent=enabled()?"Alerts on":"Enable alerts";
    text("inbox-hint",unavailable?"Browser alerts are unavailable. Your inbox still works.":
      !supported()?"Use this inbox to see new messages.":
      !ok?"Allow notifications in your browser’s site settings to enable alerts.":
      "Browser alerts work while Studio is open. Message text stays private.");
  }
  $("inbox-notify").onclick=async()=>{
    if(!owner())return;
    try{
      if(enabled()){
        localStorage.removeItem(opt);
        closeAlerts();
      }else{
        const granted=Notification.permission==="granted"||await Notification.requestPermission()==="granted";
        if(!owner())return;
        if(granted){
          localStorage.setItem(mark,String(current[0]?.id||0));
          localStorage.setItem(opt,"1");
        }
      }
      permissions();
    }catch{text("inbox-hint","Browser alerts are unavailable. Your inbox still works.");}
  };
  function closeAlerts(){
    for(const alert of alerts.values())alert.close();
    alerts.clear();
  }
  async function jump(row){
    window.focus();
    if(!owner())return;
    if(!canSwitch(row.thread)){
      text("inbox-hint","Finish the current conversation before opening this message.");
      return;
    }
    if(dialog.open)dialog.close();
    open(row);
  }
  // A hidden tab may poll first. Publish the open conversation only while
  // it is focused at the latest message. The shared lock dies with the tab.
  function release(){releaseLock?.();releaseLock=null;watching=null;}
  function presence(){
    if(!navigator.locks?.query)return;
    const key=owner()&&enabled()?reading():null;
    if(key===watching)return;
    release();
    if(!key)return;
    watching=key;
    const open=new Promise(resolve=>{releaseLock=resolve;});
    navigator.locks.request("studio-reading-"+key,{mode:"shared"},()=>open).catch(()=>{});
  }
  function announce(rows){
    if(!rows.length||!enabled())return;
    const work=async()=>{
      const active=await navigator.locks?.query?.().catch(()=>null);
      if(!owner()||!enabled())return;
      const previous=Number(localStorage.getItem(mark)||0);
      if(rows[0].id<=previous)return;
      localStorage.setItem(mark,String(rows[0].id));
      for(const row of rows){
        if(row.id<=previous)break;
        if(reading()===row.thread||row.id<=(reads.get(row.thread)||0)||
           active?.held.some(lock=>lock.name==="studio-reading-"+row.thread))continue;
        const message=row.kind==="decision"?"Your decision is needed":
          row.kind==="dm"?"New direct message":row.kind==="mention"?"You were mentioned":"New reply to you";
        let alert;
        try{alert=new Notification("Syscoin Studio",{body:message,tag:"studio-"+row.thread});}
        catch{unavailable=true;permissions();release();return;}
        alerts.get(row.thread)?.close();
        alerts.set(row.thread,alert);
        alert.onclick=()=>{alert.close();jump(row);};
        alert.onclose=()=>{if(alerts.get(row.thread)===alert)alerts.delete(row.thread);};
      }
    };
    try{
      if(navigator.locks)navigator.locks.request("studio-inbox",work).catch(()=>{});
      else work().catch(()=>{});
    }catch{/* The durable inbox remains usable when site storage is disabled. */}
  }
  function render(total){
    for(const id of ["work-count","team-count","inbox-count"]){
      $(id).hidden=!total;text(id,total>99?"99+":total||"");
    }
    $("open-inbox").setAttribute("aria-label",total?"Inbox, "+total+" unread":"Inbox");
    const key=JSON.stringify(current.map(r=>[r.id,r.count,name(r.sender),r.title]));
    if(key===rendered)return;
    rendered=key;
    const focused=list.contains(document.activeElement)?document.activeElement.dataset.thread:null;
    const rows=current.map(row=>{
      const button=node("button","lineitem"),copy=node("span","copy");
      button.dataset.thread=row.thread;
      const group=row.title||"group #"+row.thread.slice(6);
      copy.append(node("strong","",name(row.sender)),node("small","",
        row.kind==="decision"?decisionLabel(row.title):
          row.kind==="dm"?"Direct message":(row.kind==="mention"?"Mentioned you in ":"Replied in ")+group));
      button.append(copy,node("small","count",row.count));
      button.onclick=()=>jump(row);
      return button;
    });
    list.replaceChildren(...(rows.length?rows:[node("p","empty","You’re caught up.")]));
    if(focused)(rows.find(b=>b.dataset.thread===focused)||$("inbox-close")).focus();
  }
  function seen(){
    presence();
    const thread=reading(false);
    if(!thread||!owner()||!ready)return;
    const row=current.find(r=>r.thread===thread);
    if(!row||sent.has(thread))return;
    const box=$("messages");
    const last=row.id,post=box.querySelector('article[data-message="'+last+'"]');
    if(!post||(reading()!==thread&&post!==document.activeElement))return;
    const area=box.getBoundingClientRect(),bounds=post.getBoundingClientRect();
    if(bounds.bottom<=area.top||bounds.top>=area.bottom)return;
    sent.set(thread,last);
    api("seen",{thread,through:last}).then(()=>{
      if(!owner())return;
      reads.set(thread,Math.max(last,reads.get(thread)||0));
      const prior=current.find(r=>r.thread===thread);
      if(prior&&prior.id<=last){
        alerts.get(thread)?.close();
        current=current.filter(r=>r!==prior);
        render(current.reduce((sum,r)=>sum+r.count,offpage));
      }
    }).catch(()=>{}).finally(()=>sent.delete(thread));
  }
  function update(inbox){
    if(!inbox||!owner())return;
    serial++;
    $("open-inbox").hidden=false;
    offpage=Math.max(0,inbox.unread-inbox.latest.reduce((sum,r)=>sum+r.count,0));
    current=inbox.latest.filter(r=>r.id>(reads.get(r.thread)||0));
    for(const [thread,alert] of alerts)if(!current.some(r=>r.thread===thread))alert.close();
    render(inbox.unread-inbox.latest.filter(r=>r.id<=(reads.get(r.thread)||0)).reduce((s,r)=>s+r.count,0));
    if(ready)announce(current);
    else if(enabled()){
      try{localStorage.setItem(mark,String(Math.max(current[0]?.id||0,Number(localStorage.getItem(mark)||0))));}catch{}
    }
    ready=true;
    seen();
  }
  function visibility(){
    presence();
    clearTimeout(hiddenTimer);
    if(!owner()||!document.hidden||!enabled())return;
    hiddenTimer=setTimeout(async()=>{
      const seq=serial;
      try{
        const data=await api("inbox");
        if(seq===serial&&document.hidden)update(data);
      }catch{}finally{visibility();}
    },15000);
  }
  $("messages").addEventListener("scroll",seen,{passive:true});
  window.addEventListener("focus",seen);
  window.addEventListener("blur",release);
  window.addEventListener("storage",event=>{
    if(event.key!==opt||!owner())return;
    if(!enabled())closeAlerts();
    permissions();visibility();
  });
  $("open-inbox").onclick=()=>{
    if(!owner())return;
    permissions();
    dialog.showModal();
  };
  $("inbox-close").onclick=()=>dialog.close();
  dialog.onclose=()=>{
    $("organize").open=false;
    $("cleanup-results").replaceChildren();cleanupSeq++;
  };
  function quietGroups(rows,execute){
    const panel=node("details"),list=node("div"),all=node("input"),label=node("label","trash-row");
    const submit=node("button","","Archive groups");
    list.id="quiet-list";
    all.type="checkbox";
    label.append(all,node("strong","","Select all quiet groups"));
    const checks=rows.map(row=>{
      const entry=node("label","trash-row"),copy=node("span"),box=node("input");
      box.type="checkbox";box.value=row.key;box.onchange=count;
      copy.append(node("strong","",row.title),node("small","","Group #"+row.group_id+" · "+name(row.sender)),
        node("small","",row.preview));
      entry.append(box,copy);list.append(entry);return box;
    });
    const selected=()=>checks.filter(c=>c.checked).map(c=>c.value);
    function count(){
      const n=selected().length;
      all.checked=n===rows.length;all.indeterminate=n>0&&!all.checked;
      submit.disabled=!n;
      submit.textContent=n?"Archive "+n+(n===1?" group":" groups"):"Archive groups";
    }
    all.onchange=()=>{for(const c of checks)c.checked=all.checked;count();};
    count();
    panel.append(node("summary","","Quiet groups ("+rows.length+")"),
      node("p","","One agent post at least an hour ago, with no assigned reply pending. A new post brings the group back. Restore it anytime under Archived."),label,list,submit);
    submit.onclick=()=>execute({action:"archive_quiet",selected:selected(),version:version(),request_id:crypto.randomUUID()},"group");
    return panel;
  }
  async function review(){
    const section=$("cleanup-results"),seq=++cleanupSeq;
    if(!owner()||!$("organize").open)return;
    section.replaceChildren(node("p","","Checking recent chats…"));
    const live=()=>owner()&&seq===cleanupSeq&&dialog.open;
    try{
      const {items,digest,deleted,reminders=[],quiet=[]}=await api("cleanup");
      if(!live())return;
      section.replaceChildren(node("p","",items.length?
        "Inbox checks since the last start. Review the messages before moving them to Trash. Owner chats stay put.":
        "No matching inbox checks since the last start."));
      const status=node("p","");status.setAttribute("role","status");
      const execute=async (data,op="cleanup")=>{
        section.querySelectorAll("button,input").forEach(b=>b.disabled=true);
        try{
          const result=await api(op,data);
          refresh();
          if(live()){
            await review();
            if(op==="group"&&owner()&&dialog.open&&$("organize").open)
              section.prepend(node("p","","Archived "+result.archived+(result.archived===1?" group.":" groups.")));
          }
        }catch(e){
          if(!live())return;
          status.textContent=e.message;
          const retry=node("button","quiet","Refresh list");
          retry.onclick=review;
          section.prepend(status,retry);
        }
      };
      section.append(status);
      if(quiet.length)section.prepend(quietGroups(quiet,execute));
      if(items.length){
        const all=node("input");all.type="checkbox";
        const label=node("label","trash-row");label.append(all,node("strong","","Select all ("+items.length+")"));
        const action=node("button","danger","Move to Trash");
        const selected=()=>boxes.filter(b=>b.checked).map(b=>b.value);
        const count=()=>{
          const n=selected().length;
          all.checked=n===items.length;all.indeterminate=n>0&&!all.checked;
          action.disabled=!n;action.textContent=n?"Move "+n+" to Trash":"Move to Trash";
        };
        section.append(label);
        const boxes=items.map(item=>{
          const row=node("div","trash-row"),box=node("input"),details=node("details");
          const first=item.posts[0],peer=item.thread.split(":").slice(1).find(id=>id!==first.actor);
          const title=(item.revision?"# "+item.title:name(first.actor)+" → "+name(peer)+" · "+item.title)
            +" · #"+first.id;
          box.type="checkbox";box.value=item.key;box.ariaLabel=title;
          box.onchange=count;
          details.append(node("summary","",title+" ("+item.posts.length+")"));
          for(const post of item.posts)details.append(node("p","",name(post.actor)+" · "+post.body));
          row.append(box,details);section.append(row);return box;
        });
        all.onchange=()=>{for(const box of boxes)box.checked=all.checked;count();};
        count();
        if(reminders.length){
          const list=node("details");
          list.append(node("summary","",reminders.length+" matching reminder"+(reminders.length===1?"":"s")));
          for(const title of reminders)list.append(node("p","",title));
          section.append(list);
        }
        section.append(node("small","","Stop work first. Selecting all also clears matching reminders, reflections, focus and progress updates. You can restore this batch."),action);
        action.onclick=()=>execute({digest,selected:selected()});
      }
      if(deleted.length)section.append(node("h3","","Trash"));
      for(const entry of deleted){
        const counts=[entry.rooms&&(entry.rooms+" group"+(entry.rooms===1?"":"s")),
          entry.posts+" message"+(entry.posts===1?"":"s")].filter(Boolean);
        const pair=entry.recipient&&entry.posts===1?name(entry.sender)+" → "+name(entry.recipient)+" · ":"";
        const b=node("button","quiet","Restore "+counts.join(" · ")+" · "+pair+"#"+entry.first_message);
        b.onclick=()=>execute({restore:entry.id});
        section.append(b);
      }
    }catch(e){if(live())section.replaceChildren(node("p","",e.message));}
  }
  $("organize").ontoggle=review;
  return {update,seen,visibility,release,clear(){
    release();
    serial++;clearTimeout(hiddenTimer);current=[];ready=false;reads.clear();sent.clear();closeAlerts();
    dialog.close();list.replaceChildren();$("open-inbox").hidden=true;
  }};
}
