import { $, node, text, memberRole, memberDisambiguators, matchesMember } from "./ui.js";

export function groups({api,opened,refresh,state,allowed,session,updated=refresh,confirmPeople}){
  const dialog=$("group-picker"),search=$("group-find"),title=$("group-name");
  const start=$("group-start"),guidance=start.textContent;
  const panel=$("people-form"),humans=$("group-humans"),person=$("people-name"),email=$("people-email");
  const confirm=$("people-confirm"),copy=$("people-copy"),roster=$("people-list");
  const selected=new Set(),expanded=new Set();
  let group,mode,pending,version,epoch=0,saving=false,people=[],reports;
  const controls=()=>Array.from($("group-form").querySelectorAll("input,button"));
  const editing=()=>panel&&!panel.hidden;
  const expired=()=>!(session?.()?.fresh_until*1000>Date.now());
  function clearPeople(message=""){
    if(!panel)return;
    panel.reset();roster.replaceChildren();
    text("people-status",message);copy.hidden=confirm.hidden=true;
  }
  function switchPanel(show){
    if(!panel)return;
    panel.hidden=!show;
    for(const el of [search,$("group-people"),$("group-save").parentElement,$("group-notice")])el.hidden=show;
    humans.setAttribute("aria-pressed",String(show));
    for(const v of ["add","remove"])$("group-"+v).setAttribute("aria-pressed",String(!show&&mode===v));
  }
  function showPeople(message="",renew=expired()){
    const members=group.people||[],archived=!!group.status?.archived;
    const rows=members.map(p=>{
      const row=node("div","contact"),remove=node("button","sub","Remove");
      remove.type="button";remove.ariaLabel="Remove "+p.name;
      remove.onclick=()=>{if(remove.isConnected)savePerson(p);};
      row.append(node("strong","copy",p.name),remove);
      return row;
    });
    roster.replaceChildren(...(rows.length?rows:[node("small","","No people added yet.")]));
    confirm.hidden=archived||!renew;
    copy.hidden=archived||!members.length;
    panel.querySelectorAll("input,button").forEach(el=>el.disabled=el!==copy&&el!==confirm&&(archived||renew));
    text("people-status",archived?"Restore the channel to add people.":
      renew?"Confirm with Google before changing access.":message);
  }
  function openPeople(){
    if(!panel||!group||!allowed()||saving||editing())return;
    switchPanel(true);showPeople();
    if(!confirm.hidden)confirm.focus();
    else if(!person.disabled)person.focus();
  }
  function peopleHandoff(){
    const status=$("people-status"),active=document.activeElement;
    const visible=el=>{
      const r=el.getBoundingClientRect(),pane=panel.contains(el)?panel:dialog,b=pane.getBoundingClientRect();
      const top=Math.max(0,b.top+pane.clientTop),bottom=Math.min(innerHeight,b.top+pane.clientTop+pane.clientHeight);
      const left=Math.max(0,r.left,b.left+pane.clientLeft),right=Math.min(innerWidth,r.right,b.left+pane.clientLeft+pane.clientWidth);
      if(!r.height||bottom<=top||right<=left)return false;
      // Enlarged type can make a field taller than the entire scrollport.
      // Filling that scrollport is visible focus, unlike a deliberately
      // clipped ordinary field or an oversized field scrolled to its edge.
      const fits=r.height<=bottom-top;
      if(fits?r.top<top||r.bottom>bottom:r.top>top||r.bottom<bottom)return false;
      return el.contains(document.elementFromPoint((left+right)/2,(Math.max(top,r.top)+Math.min(bottom,r.bottom))/2));
    };
    let owned=panel.contains(active)&&active.matches("input,button"),reveal=owned&&visible(active);
    const focus=el=>{
      el.focus({preventScroll:true});
      if(reveal&&document.activeElement===el&&!visible(el)){
        if(panel.contains(el)){
          const r=el.getBoundingClientRect(),b=panel.getBoundingClientRect();
          panel.scrollBy({top:(r.top+r.bottom)/2-(b.top+panel.clientTop+panel.clientHeight/2),behavior:"instant"});
        }else el.scrollIntoView({block:"center",behavior:"instant"});
      }
    };
    const moved=()=>{owned=false;};
    text("people-status","Updating access…");
    if(owned){
      status.tabIndex=-1;focus(status);
      owned=document.activeElement===status;
      if(owned)status.addEventListener("blur",moved,{once:true});
    }
    let scroll=panel.scrollTop;
    return {
      // Compare before changing the result; a rebuilt roster may clamp scroll.
      check(){reveal=reveal&&Math.abs(panel.scrollTop-scroll)<1;},
      drawn(){if(owned&&document.activeElement===status)focus(status);scroll=panel.scrollTop;},
      finish(target){
        status.removeEventListener("blur",moved);
        if(owned&&document.activeElement===status&&target&&!target.disabled&&!target.hidden)focus(target);
      }
    };
  }
  async function savePerson(remove){
    if(!dialog.open||!editing()||!allowed()||saving||group.status?.archived||$("people-add").disabled)return;
    if(expired()){showPeople("",true);confirm.focus();return;}
    const here=epoch,{id,revision}=group;
    const data={group_id:id,revision,...(remove?{action:"remove",id:remove.id}:
      {action:"add",name:person.value.trim(),email:email.value.trim()})};
    const current=()=>here===epoch&&dialog.open&&editing();
    saving=true;
    const handoff=peopleHandoff();
    controls().forEach(el=>el.disabled=true);
    panel.querySelectorAll("input,button").forEach(el=>el.disabled=true);
    let receipt,status;
    try{receipt=await api("channel-people",data);}
    catch(error){status=error.status;}
    if(!current()){handoff.finish();return;}
    handoff.check();
    function unlock(){
      saving=false;
      controls().forEach(el=>el.disabled=false);
      count();
    }
    if(status===400||status===428){
      unlock();
      showPeople("Check the Google email and choose a distinct display name.",status===428||expired());
      handoff.finish(confirm.hidden?person:confirm);
      return;
    }
    // An interrupted write may have committed. Never infer a receipt from a
    // name, reuse the address, or retry against a different group revision.
    clearPeople("Checking current access…");handoff.drawn();
    const verified=receipt?.group_id===id&&receipt.revision===revision+1&&
      (remove?receipt.id===remove.id:/^human-[a-f0-9]{32}$/.test(receipt.id));
    let latest;
    try{latest=(await api("conversation",null,"&member="+encodeURIComponent("group:"+id))).group;}
    catch{}
    if(!current()){handoff.finish();return;}
    handoff.check();
    if(latest?.id!==id||!Array.isArray(latest.members)||!Number.isSafeInteger(latest.revision)||
        latest.revision<(verified?receipt.revision:revision)||latest.members.some(id=>!people.some(p=>p.id===id))){
      saving=false;$("group-close").disabled=false;
      text("people-status","Could not check current access. Close and reopen Members to review.");
      handoff.finish($("group-close"));updated();return;
    }
    group=latest;pending=null;search.value="";selected.clear();expanded.clear();
    unlock();list();
    const confirmed=verified&&group.revision===receipt.revision;
    const saved=confirmed&&(group.people||[]).find(p=>p.id===receipt.id);
    let note="No confirmation. Check the current list before trying again.";
    if(status===409)note="Membership changed or that name is taken. Check the current list.";
    if(verified&&!confirmed)note="Membership changed again. Check the current list.";
    if(confirmed&&remove&&!saved)note=remove.name+" no longer has access to this channel.";
    if(saved&&!remove)note=saved.name+" added. Share the Studio link so they can sign in.";
    showPeople(note);
    handoff.finish(!confirm.hidden?confirm:saved&&!remove&&!copy.hidden?copy:person);
    updated();
  }
  if(panel){
    humans.onclick=openPeople;
    panel.onsubmit=e=>{e.preventDefault();if(e.submitter===$("people-add"))savePerson();};
    confirm.onclick=()=>{
      if(!saving&&editing()&&allowed()){panel.reset();confirmPeople(group.id);}
    };
    copy.onclick=async()=>{
      const here=epoch,room=group,url=location.origin+"/";
      let note="Studio link copied.";
      try{await navigator.clipboard.writeText(url);}
      catch{note="Share "+url+" so they can sign in.";}
      if(here===epoch&&room===group&&editing()&&!saving)text("people-status",note);
    };
  }
  function count(){
    const ids=new Set(selected),queue=Array.from(expanded),visited=new Set(expanded);
    for(const key of queue)for(const id of reports.get(key)||[]){
      ids.add(id);
      if(!visited.has(id)){visited.add(id);queue.push(id);}
    }
    const n=Array.from(ids).filter(id=>mode==="create"||group.members.includes(id)===(mode==="remove")).length;
    const create=mode==="create";
    $("group-save").disabled=saving||(create?!title.value.trim():!n);
    if(create)text("group-save",n?"Create":"Create and add people");
    text("group-total",create&&!n?"":n+" "+(n===1?"person":"people"));
  }
  function list(){
    const term=search.value.trim();
    const peopleShown=people.filter(p=>mode==="remove"?group.members.includes(p.id):
      !group?.members.includes(p.id)||reports.has(p.id)).filter(p=>matchesMember(p,term));
    const labels=memberDisambiguators(people);
    const content=peopleShown.slice(0,100).map(p=>{
      const row=node("div","contact"),label=node("label"),pick=node("input"),copy=node("span","copy");
      pick.type="checkbox";pick.checked=selected.has(p.id);
      const detail=labels.get(p.id),current=group?.members.includes(p.id);
      pick.ariaLabel=[p.name,detail].filter(Boolean).join(", ");
      copy.append(node("strong","",p.name),node("small","",current&&mode==="add"?
        ["Already here · add team",detail].filter(Boolean).join(" · "):detail||memberRole(p)));
      label.append(pick,copy);row.append(label);
      if(reports.has(p.id)){
        const plus=node("label","expand"),team=node("input");
        team.type="checkbox";team.checked=expanded.has(p.id);
        team.ariaLabel=["Include "+p.name+"’s team",detail].filter(Boolean).join(", ");
        plus.append(team,node("span","","Whole team"));
        row.append(plus);
        team.onchange=()=>{
          if(team.checked){expanded.add(p.id);selected.add(p.id);pick.checked=true;}
          else expanded.delete(p.id);
          count();
        };
        pick.onchange=()=>{if(!pick.checked){team.checked=false;expanded.delete(p.id);}};
      }
      pick.addEventListener("change",()=>{if(pick.checked)selected.add(p.id);else selected.delete(p.id);count();});
      return row;
    });
    if(!content.length)content.push(node("p","empty","No matching members."));
    if(peopleShown.length>content.length)content.push(node("small","","Search by name to see more people."));
    $("group-people").replaceChildren(...content);
    count();
  }
  function setMode(value){
    if(saving)return;
    if(editing()){
      switchPanel(false);clearPeople();
      if(mode===value){search.focus();return;}
    }
    mode=value;search.value="";selected.clear();expanded.clear();pending=null;
    $("group-form").append($("group-notice"));
    $("group-close").removeAttribute("aria-describedby");
    text("group-notice","");text("group-save",({create:"Create",add:"Add",remove:"Remove"})[mode]);
    for(const v of ["add","remove"])$("group-"+v).setAttribute("aria-pressed",String(v===mode));
    list();
  }
  function close(){
    epoch++;dialog.close();saving=false;
    clearPeople();switchPanel(false);
    $("group-people").replaceChildren();title.value=search.value="";
    people=[];selected.clear();expanded.clear();group=pending=reports=null;
  }
  function open(current,section){
    if(!allowed()||!state()||dialog.open)return;
    epoch++;group=current;version=state().version;people=state().members;
    reports=new Map();
    for(const p of people){
      if(!p.manager_id)continue;
      if(!reports.has(p.manager_id))reports.set(p.manager_id,[]);
      reports.get(p.manager_id).push(p.id);
    }
    text("group-title",current?.title||"New channel");
    $("group-label").hidden=!!current;title.required=!current;
    start.hidden=!!current;
    if(!current)start.textContent=people.length?guidance:"Next, add people with Google accounts. Studio sends no email.";
    search.hidden=$("group-people").hidden=!current&&!people.length;
    $("group-modes").hidden=!current;
    controls().forEach(el=>el.disabled=false);
    setMode(current?"add":"create");
    dialog.showModal();
    if(section==="people"&&current)openPeople();
    else (current?search:title).focus();
  }
  search.oninput=list;
  title.oninput=count;
  $("group-add").onclick=()=>setMode("add");$("group-remove").onclick=()=>setMode("remove");
  $("group-close").onclick=close;
  dialog.onclose=()=>{if(!dialog.open&&reports)close();};
  dialog.oncancel=e=>{e.preventDefault();if(!saving)close();};
  $("new-group").onclick=()=>open(null);
  $("group-form").onsubmit=async e=>{
    e.preventDefault();
    if(!allowed()||saving||editing()||e.submitter!==$("group-save")||$("group-save").disabled)return;
    const draft={action:mode+"_group",members:Array.from(selected),teams:Array.from(expanded),
                 ...(group?{group_id:group.id,revision:group.revision}:{title:title.value.trim()})};
    const signature=JSON.stringify(draft);
    if(signature!==pending?.signature)pending={signature,body:{...draft,version,request_id:crypto.randomUUID()}};
    saving=true;text("group-notice","Saving…");const here=epoch;
    const status=$("group-notice"),owned=controls().includes(document.activeElement);
    const focus=el=>{el.focus({preventScroll:true});el.scrollIntoView({block:"nearest",behavior:"instant"});};
    // Disabling the submitted form must not strand keyboard focus on the
    // body. Only return focus if the reader stayed with this status.
    if(owned){status.tabIndex=-1;focus(status);}
    const restore=el=>{if(owned&&document.activeElement===status&&!el.disabled)focus(el);};
    controls().forEach(el=>el.disabled=true);
    try{
      const received=await api("group",pending.body);
      if(here!==epoch)return;
      const row=group?null:{title:draft.title,thread:"group:"+received.group_id,people:!draft.members.length};
      close();if(row)opened(row);else refresh();
    }catch(error){
      if(here!==epoch)return;
      saving=false;
      controls().forEach(el=>el.disabled=false);
      if(error.status===409){
        // A refreshed version can include people the owner never saw.
        // The picker must rebuild the team expansion before the next edit.
        pending=null;refresh();
        const closeButton=$("group-close");
        controls().forEach(el=>el.disabled=el!==closeButton);
        // The only available action is now at the top of the picker.
        // Keep the existing live reason beside it, including on short displays.
        const stayed=owned&&document.activeElement===status;
        $("group-title").parentElement.after(status);
        closeButton.setAttribute("aria-describedby","group-notice");
        text("group-notice","The team changed or that name is taken. Close and reopen to check the latest roster.");
        if(stayed)focus(closeButton);
        return;
      }
      text("group-notice",error.status?error.message:"No confirmation. Retry to check the same request.");
      count();
      restore($("group-save"));
    }
  };
  return {open,close};
}
