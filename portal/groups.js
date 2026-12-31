import { $, node, text, setMemberName, memberRole, projectMemberLabels, identitySuffixes, authoredDisplayName, line, channelTitle, memberMatcher, elementPlacement, watchReaderScroll, trimUnicodeWhitespace, validateEmailLength } from "./ui.js";

// Native maxlength counts UTF-16 units; the server counts trimmed codepoints.
// Send the exact raw name; only the UI length/empty check uses server whitespace.
// Syntax, controls and normalization remain the server’s decision.
function boundedName(input,limit){
  const value=input.value,trimmed=trimUnicodeWhitespace(value);
  input.setCustomValidity(value&&!trimmed?"Enter a name.":[...trimmed].length>limit?"Use up to "+limit+" characters.":"");
  return input.validity.customError?null:value;
}

export function groups({api,opened,refresh,state,allowed,session,updated=refresh,confirmPeople}){
  const dialog=$("group-picker"),search=$("group-find"),title=$("group-name");
  const start=$("group-start"),guidance=start.textContent;
  const panel=$("people-form"),humans=$("group-humans"),person=$("people-name"),email=$("people-email");
  const confirm=$("people-confirm"),copy=$("people-copy"),roster=$("people-list");
  const selected=new Set(),expanded=new Set();
  let group,mode,pending,version,epoch=0,saving=false,people=[],reports,labelProjection,teamLabels,listProjection;
  const controls=()=>Array.from($("group-form").querySelectorAll("input,button"));
  const editing=()=>panel&&!panel.hidden;
  // A lost creation receipt may follow a commit. Keep this reviewed draft
  // unchanged until its exact request is checked or the owner closes it.
  const retryCreation=()=>mode==="create"&&pending?.uncertain===true;
  const expired=()=>!(session?.()?.fresh_until*1000>Date.now());
  function resetPeople(){panel.reset();boundedName(person,60);validateEmailLength(email);}
  function clearPeople(message=""){
    if(!panel)return;
    resetPeople();roster.replaceChildren();
    text("people-status",message);copy.hidden=confirm.hidden=true;
  }
  function switchPanel(show){
    if(!panel)return;
    panel.hidden=!show;
    for(const el of [search,$("group-people"),$("group-save").parentElement,$("group-notice")])el.hidden=show;
    humans.setAttribute("aria-pressed",String(show));
    for(const v of ["add","remove"])$("group-"+v).setAttribute("aria-pressed",String(!show&&mode===v));
  }
  function namedPeople(){
    const members=group.people||[],marks=identitySuffixes(members,p=>p.name,p=>p.id);
    return members.map(p=>({id:p.id,label:line(authoredDisplayName(p.name),marks.get(p.id))}));
  }
  function showPeople(message="",renew=expired(),members=namedPeople()){
    const archived=!!group.status?.archived,actions=new Map();
    const rows=members.map(p=>{
      const row=node("div","contact"),remove=node("button","sub","Remove");
      remove.type="button";remove.ariaLabel="Remove "+p.label;
      remove.onclick=()=>{if(remove.isConnected)savePerson(p);};
      actions.set(p.id,remove);
      row.append(setMemberName(node("strong","copy"),p.label),remove);
      return row;
    });
    roster.replaceChildren(...(rows.length?rows:[node("small","","No people added yet.")]));
    confirm.hidden=archived||!renew;
    copy.hidden=archived||!members.length;
    panel.querySelectorAll("input,button").forEach(el=>el.disabled=el!==copy&&el!==confirm&&(archived||renew));
    text("people-status",archived?"Restore the channel to add people.":
      renew?"Confirm with Google before changing access.":message);
    return actions;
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
      const d=dialog.getBoundingClientRect();
      const top=Math.max(0,b.top+pane.clientTop,d.top+dialog.clientTop),bottom=Math.min(innerHeight,b.top+pane.clientTop+pane.clientHeight,d.top+dialog.clientTop+dialog.clientHeight);
      const left=Math.max(0,r.left,b.left+pane.clientLeft,d.left+dialog.clientLeft),right=Math.min(innerWidth,r.right,b.left+pane.clientLeft+pane.clientWidth,d.left+dialog.clientLeft+dialog.clientWidth);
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
        }
        if(!visible(el))el.scrollIntoView({block:"center",behavior:"instant"});
      }
    };
    const moved=()=>{owned=false;};
    text("people-status","Updating access…");
    if(owned){
      status.tabIndex=-1;focus(status);
      owned=document.activeElement===status;
      if(owned)status.addEventListener("blur",moved,{once:true});
    }
    const offsets=()=>[dialog.scrollTop,panel.scrollTop];
    let scroll=offsets(),reading;
    // A reader who came back to this status owns its position. Keep the
    // same line in place when rows above it are rebuilt without refocusing.
    const position=()=>status.getBoundingClientRect().top-panel.getBoundingClientRect().top;
    const restore=()=>{
      if(reading!=null&&document.activeElement===status)panel.scrollTop+=position()-reading;
    };
    return {
      // Both the short dialog and its People reader can now be scrolled.
      // Compare before changing the result; a rebuilt roster may clamp scroll.
      check(){
        reveal=reveal&&offsets().every((value,i)=>Math.abs(value-scroll[i])<1);
        reading=!owned&&document.activeElement===status&&visible(status)?position():null;
      },
      drawn(){restore();if(owned&&document.activeElement===status)focus(status);scroll=offsets();},
      finish(target){
        restore();
        status.removeEventListener("blur",moved);
        if(owned&&document.activeElement===status&&target&&!target.disabled&&!target.hidden)focus(target);
      }
    };
  }
  async function savePerson(remove){
    if(!dialog.open||!editing()||!allowed()||saving||group.status?.archived||$("people-add").disabled)return;
    if(expired()){showPeople("",true);confirm.focus();return;}
    const name=remove?null:boundedName(person,60);
    if(!remove&&name===null){person.reportValidity();return;}
    if(!remove){validateEmailLength(email);if(!email.reportValidity())return;}
    const here=epoch,{id,revision}=group,confirmation=session?.()?.fresh_until;
    const data={group_id:id,revision,...(remove?{action:"remove",id:remove.id}:
      {action:"add",name,email:email.value.trim()})};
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
      // A refused old request did not change this channel. Keep its
      // details, but do not require a second sign-in after a newer one.
      const renewed=status===428&&session?.()?.fresh_until>confirmation&&!expired();
      showPeople(renewed?"The earlier access change was not confirmed. Your sign-in is current. Review before trying again.":
        "Check the Google email and choose a distinct display name.",status===428&&!renewed||expired());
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
    // Removals refer to the selected row. Additions use the confirmed new list.
    const members=namedPeople(),saved=confirmed&&members.find(p=>p.id===receipt.id);
    let note="No confirmation. Check the current list before trying again.";
    if(status===409)note="Membership changed or that name is taken. Check the current list.";
    if(verified&&!confirmed)note="Membership changed again. Check the current list.";
    if(confirmed&&remove&&!saved)note=remove.label+" no longer has access to this channel.";
    if(saved&&!remove)note=saved.label+" added. Share the Studio link so they can sign in.";
    const present=remove&&members.find(p=>p.id===remove.id);
    if(remove&&!confirmed&&(!verified||present)){
      const target=remove.label;
      note=(verified?"Membership changed again. ":status===409?"Membership changed. ":"Removal unconfirmed. ")+
        (present?"Review "+target+" in the current list before removing access.":"The selected membership ("+target+") is no longer in the current list.");
    }
    const actions=showPeople(note,expired(),members);
    // Read-back may keep the original removal target at a different row,
    // or retire it altogether. Never return an uncertain removal to the
    // unrelated Add person editor or another namesake's removal control.
    const removal=remove&&!confirmed?actions.get(remove.id):null;
    const recovery=remove&&!confirmed?(removal&&!removal.disabled?removal:$("people-status")):person;
    handoff.finish(!confirm.hidden?confirm:saved&&!remove&&!copy.hidden?copy:recovery);
    updated();
  }
  // Follow an actual text field visit or edit immediately. A later Tab
  // release must not reverse a scroll, and either pending receipt owns its
  // own return. Membership checkbox navigation remains unchanged.
  function revealField({target,relatedTarget,isComposing,isTrusted}){
    if(isTrusted&&!isComposing&&relatedTarget!==$("group-notice")&&(!panel||relatedTarget!==$("people-status"))&&
       target===document.activeElement&&[title,search,person,email].includes(target)&&!elementPlacement(target)?.full)
      target.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
  }
  for(const form of [$("group-form"),panel])if(form){
    form.addEventListener("focusin",revealField);
    form.addEventListener("input",revealField);
  }
  if(panel){
    humans.onclick=openPeople;
    person.oninput=()=>boundedName(person,60);
    email.oninput=()=>validateEmailLength(email);
    panel.onsubmit=e=>{e.preventDefault();if(e.submitter===$("people-add"))savePerson();};
    confirm.onclick=()=>{
      if(!saving&&editing()&&allowed()&&confirmPeople(group.id,!!(person.value||email.value)))resetPeople();
    };
    copy.onclick=async()=>{
      const here=epoch,room=group,url=location.origin+"/",status=$("people-status");
      // Preserve the current text, but only this clipboard request owns its node.
      // A later access validation or another Copy can replace it.
      const receipt=document.createTextNode(status.textContent);status.replaceChildren(receipt);
      let note="Studio link copied.";
      try{await navigator.clipboard.writeText(url);}
      catch{note="Share "+url+" so they can sign in.";}
      if(here===epoch&&room===group&&editing()&&!saving&&status.firstChild===receipt)receipt.data=note;
    };
  }
  function count(members=new Set(group?.members)){
    const locked=retryCreation();title.readOnly=locked;
    const inherited=new Set(),queue=Array.from(expanded),visited=new Set(expanded);
    for(const key of queue)for(const id of reports.get(key)||[]){
      inherited.add(id);
      if(!visited.has(id)){visited.add(id);queue.push(id);}
    }
    const ids=new Set([...selected,...inherited]);
    // Whole-team selection is additive. A report cannot be excluded
    // individually while its ancestor's whole team is selected.
    for(const row of $("group-people").querySelectorAll("[data-member]")){
      const id=row.dataset.member,viaTeam=inherited.has(id),[pick,team]=row.querySelectorAll("input");
      let note=row.querySelector(".group-inherited");
      if(viaTeam&&!note){
        note=node("small","group-inherited","Selected by Whole team");
        note.id="group-inherited-"+id;row.querySelector(".copy").append(note);
      }else if(!viaTeam)note?.remove();
      for(const [input,checked] of [[pick,ids.has(id)],[team,viaTeam||expanded.has(id)]])if(input){
        input.checked=checked;input.disabled=saving||locked||viaTeam;
        if(viaTeam)input.setAttribute("aria-describedby",note.id);
        else input.removeAttribute("aria-describedby");
      }
    }
    const n=Array.from(ids).filter(id=>mode==="create"||members.has(id)===(mode==="remove")).length;
    const create=mode==="create";
    $("group-save").disabled=saving||(create?!trimUnicodeWhitespace(title.value):!n);
    if(create)text("group-save",locked?"Retry":n?"Create":"Create and add people");
    if(locked)$("group-save").ariaLabel="Retry original channel creation";
    else $("group-save").removeAttribute("aria-label");
    text("group-total",create&&!n?"":n+" "+(n===1?"person":"people"));
  }
  function list(retain=false){
    const term=search.value,members=new Set(group?.members);
    const peopleShown=people.filter(p=>mode==="remove"?members.has(p.id):
      !members.has(p.id)||reports.has(p.id)).filter(memberMatcher(term));
    const prior=labelProjection,{labels}=labelProjection=projectMemberLabels(people,prior);
    // The visible phrase is also the start of the AX name. Reserve every
    // primary checkbox name so an authored member name cannot shadow a
    // whole-team action, even when that member is outside the current search.
    if(prior!==labelProjection){
      const primary=p=>[p.name,labels.get(p.id)].filter(Boolean).join(", ");
      const teams=people.filter(p=>reports.has(p.id)).map(p=>({id:p.id,label:"Whole team · "+primary(p)}));
      const marks=identitySuffixes(teams,p=>p.label,p=>p.id,{reserved:people.map(p=>[p.id,primary(p)])});
      teamLabels=new Map(teams.map(p=>[p.id,line(p.label,marks.get(p.id))]));
    }
    const visible=peopleShown.slice(0,100),more=peopleShown.length>visible.length;
    const key=JSON.stringify([mode,visible.map(p=>[p.id,members.has(p.id)]),more]);
    // Typing can leave the same ordered native choices on screen. Keep
    // their exact controls and handlers; explicit mode or group changes
    // still rebuild, and any changed roster projection retires old rows.
    if(retain&&prior===labelProjection&&key===listProjection)return count(members);
    const content=visible.map(p=>{
      const row=node("div","contact"),label=node("label"),pick=node("input"),copy=node("span","copy");
      row.dataset.member=p.id;
      pick.type="checkbox";pick.checked=selected.has(p.id);
      const detail=labels.get(p.id),current=members.has(p.id);
      pick.ariaLabel=[p.name,detail].filter(Boolean).join(", ");
      copy.append(setMemberName(node("strong"),p.name),node("small","",current&&mode==="add"?
        ["Already here · add team",detail].filter(Boolean).join(" · "):detail||memberRole(p)));
      label.append(pick,copy);row.append(label);
      if(reports.has(p.id)){
        const plus=node("label","expand"),team=node("input");
        team.type="checkbox";team.checked=expanded.has(p.id);
        team.ariaLabel=teamLabels.get(p.id);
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
    if(more)content.push(node("small","","Search by name to see more people."));
    $("group-people").replaceChildren(...content);listProjection=key;
    count(members);
  }
  function setMode(value){
    // Reopening initializes the draft; choosing the already active mode does not.
    if(saving||dialog.open&&mode===value&&!editing())return;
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
    $("group-people").replaceChildren();title.value=search.value="";boundedName(title,72);
    people=[];labelProjection=undefined;teamLabels=undefined;listProjection=undefined;selected.clear();expanded.clear();group=pending=reports=null;
  }
  function open(current,section){
    if(!allowed()||!state()||dialog.open)return;
    epoch++;group=current;version=state().version;people=state().members;labelProjection=undefined;
    reports=new Map();
    for(const p of people){
      if(!p.manager_id)continue;
      if(!reports.has(p.manager_id))reports.set(p.manager_id,[]);
      reports.get(p.manager_id).push(p.id);
    }
    text("group-title",current?channelTitle(current.title,current.id,"","Channel #"+current.id):"New channel");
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
  search.oninput=()=>list(true);
  search.onkeydown=e=>{if(e.key==="Enter"&&!e.isComposing&&e.keyCode!==229)e.preventDefault();};
  title.oninput=()=>{boundedName(title,72);if(mode==="create")$("group-save").disabled=saving||!trimUnicodeWhitespace(title.value);else count();};
  $("group-add").onclick=()=>setMode("add");$("group-remove").onclick=()=>setMode("remove");
  $("group-close").onclick=close;
  dialog.onclose=()=>{if(!dialog.open&&reports)close();};
  dialog.oncancel=e=>{e.preventDefault();if(!saving)close();};
  $("new-group").onclick=()=>open(null);
  $("group-form").onsubmit=async e=>{
    e.preventDefault();
    if(!allowed()||saving||editing()||e.submitter!==$("group-save")||$("group-save").disabled)return;
    const name=group?null:boundedName(title,72);
    if(!group&&name===null){title.reportValidity();return;}
    const draft={action:mode+"_group",members:Array.from(selected),teams:Array.from(expanded),
                 ...(group?{group_id:group.id,revision:group.revision}:{title:name})};
    const signature=JSON.stringify(draft);
    if(retryCreation()&&signature!==pending.signature)return;
    if(signature!==pending?.signature)pending={signature,body:{...draft,version,request_id:crypto.randomUUID()}};
    const active=document.activeElement,status=$("group-notice"),members=$("group-people"),here=epoch;
    let follow=controls().includes(active),reveal=follow&&elementPlacement(active)?.full;
    saving=true;text("group-notice","Saving…");
    const focus=(el,show=reveal)=>{
      el.focus({preventScroll:true});
      if(!show||document.activeElement!==el)return;
      if(!elementPlacement(el)?.full)el.scrollIntoView({block:"nearest",behavior:"instant"});
      // Keep the recovery reason with its action when the complete pair
      // fits, rather than clipping a wrapped explanation below the fold.
      const place=el!==status&&elementPlacement(el);
      if(place){
        const r=status.getBoundingClientRect(),top=Math.min(r.top,place.rect.top),bottom=Math.max(r.bottom,place.rect.bottom);
        const {clip}=place;
        if(bottom-top<=clip.bottom-clip.top){
          const delta=top<clip.top?Math.floor(top-clip.top):bottom>clip.bottom?Math.ceil(bottom-clip.bottom):0;
          if(delta)dialog.scrollBy({top:delta,behavior:"instant"});
        }
      }
    };
    // Park only the actual control being disabled. Keep the reader's
    // chosen viewport if it was already clipped or subsequently moved.
    if(follow){status.tabIndex=-1;focus(status);follow=document.activeElement===status;}
    controls().forEach(el=>el.disabled=true);
    const guard=new AbortController(),options={capture:true,passive:true,signal:guard.signal};
    const offsets=()=>[dialog.scrollTop,members.scrollTop];
    const layout=()=>[innerWidth,innerHeight,dialog.clientWidth,dialog.clientHeight,members.clientWidth,members.clientHeight].join(":");
    let scroll=offsets(),size=layout();
    const reader=follow?watchReaderScroll({events:dialog,focused:()=>follow&&document.activeElement===status?status:null,
      position:()=>dialog.scrollTop+members.scrollTop,
      limit:()=>Math.max(0,dialog.scrollHeight-dialog.clientHeight)+Math.max(0,members.scrollHeight-members.clientHeight)}):null;
    const remember=()=>{
      const next=offsets(),viewport=layout(),resized=viewport!==size;
      if(reader?.snapshot()||!resized&&next.some((n,i)=>n!==scroll[i]))reveal=false;
      size=viewport;
      // A native resize can move the still-owned pending status outside
      // the dialog. Do not wait for the response to make it readable.
      if(resized&&reveal&&follow&&document.activeElement===status&&!elementPlacement(status)?.full){
        status.scrollIntoView({block:"nearest",behavior:"instant"});reader?.reset();
      }
      scroll=offsets();
    };
    if(follow){
      status.addEventListener("blur",()=>{follow=reveal=false;},{once:true,signal:guard.signal});
      dialog.addEventListener("scroll",()=>{if(layout()===size)remember();},options);
      window.addEventListener("resize",()=>{if(layout()!==size)remember();},options);
    }
    const restore=el=>{if(follow&&document.activeElement===status&&!el.disabled)focus(el);};
    try{
      const received=await api("group",pending.body);
      if(here!==epoch)return;
      const row=group?null:{title:draft.title,thread:"group:"+received.group_id,people:!draft.members.length};
      close();if(row)opened(row);else refresh();
    }catch(error){
      if(here!==epoch)return;
      remember();
      saving=false;
      if(mode==="create"&&(!error.status||error.status>=500||[408,429].includes(error.status)))pending.uncertain=true;
      const locked=retryCreation();
      controls().forEach(el=>el.disabled=false);
      if(error.status===409){
        // A refreshed version can include people the owner never saw.
        // The picker must rebuild the team expansion before the next edit.
        pending=null;refresh();
        const closeButton=$("group-close");
        controls().forEach(el=>el.disabled=el!==closeButton);
        // The only available action is now at the top of the picker.
        // Keep the existing live reason beside it, including on short displays.
        const reading=document.activeElement===status,stayed=follow&&reading,show=reveal;
        $("group-title").parentElement.after(status);
        closeButton.setAttribute("aria-describedby","group-notice");
        text("group-notice","The team changed or that name is taken. Close and reopen to check the latest roster."+(locked?" Check Chats for the earlier channel.":""));
        if(stayed&&[status,document.body].includes(document.activeElement))focus(closeButton,show);
        else if(reading&&document.activeElement===document.body)status.focus({preventScroll:true});
        return;
      }
      text("group-notice",locked?(error.status&&error.message?error.message.replace(/[.!?]+$/,"")+". May exist.":"Channel may exist. Check Chats."):
        error.status?error.message:"No confirmation. Retry to check the same request.");
      count();
      restore($("group-save"));
    }finally{guard.abort();reader?.close();}
  };
  return {open,close};
}
