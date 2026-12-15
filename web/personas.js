"use strict";
(() => {
  const $=id=>document.getElementById(id);
  const drafts=new Map(), status=new Map(), pending=new Set(), checkModes=new Map(), noteRequests=new Map();
  let state={personas:[],openai_available:false}, selected=new URLSearchParams(location.search).get("desk"), revision=0, poll=0;
  const perPage=12;
  let rosterPage=0, initialized=false;
  function liveLabel(){return state.model_provider==="codex"?"Codex plan":"OpenAI API";}
  let renderedEditor="", timelineSignature="", notesSignature="", inboxSignature="", rosterSignature="", memorySignature="", formationSignature="";
  const labels={idle:"Stayed idle",research:"Started research",field_note:"Field note",consult:"Consulted a desk",form_desk:"Commissioned a specialist",error:"Decision error"};
  const elem=(tag,text,cls)=>{const e=document.createElement(tag);if(typeof text==="string")e.textContent=text;if(cls)e.className=cls;return e;};
  function when(value){
    if(value===undefined||value===null||value==="")return "";
    const numeric=Number(value);
    const t=Number.isFinite(numeric)?new Date(Math.abs(numeric)<1e11?numeric*1000:numeric):new Date(value);
    return Number.isFinite(t.getTime())?new Intl.DateTimeFormat(undefined,{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"}).format(t):"";
  }
  function chronological(items){
    const time=value=>typeof value==="number"?value:Number(value)||Date.parse(value)||0;
    return (Array.isArray(items)?[...items]:[]).sort((a,b)=>time(b.created_at)-time(a.created_at));
  }
  function current(){return state.personas.find(p=>p.id===selected);}
  function deskUrl(id){
    const u=new URL("/personas/", location.origin);
    u.searchParams.set("desk",id);
    return u.pathname+u.search;
  }
  function chooseDesk(id,focus=false){
    if(!state.personas.some(p=>p.id===id))return;
    if(selected!==id){
      retain();
      selected=id;
      history.pushState(null,"",deskUrl(id));
    }
    const matches=matchingDesks();
    let index=matches.findIndex(d=>d.id===id);
    if(index<0){
      $("desk-search").value="";
      index=state.personas.findIndex(d=>d.id===id);
    }
    rosterPage=Math.floor(index/perPage);
    display();
    if(focus)$("name").focus();
  }
  function deskLink(id,label,decisionId=null){
    const target=state.personas.find(p=>p.id===id);
    if(!target)return elem("span",label || id || "");
    const link=elem("a",label || target.name || id);
    const decision=Number.isSafeInteger(decisionId)&&decisionId>0?"decision-"+decisionId:"";
    link.href=deskUrl(id)+(decision?"#"+decision:"");
    link.addEventListener("click",event=>{
      if(event.ctrlKey||event.metaKey||event.shiftKey||event.altKey||event.button!==0)return;
      event.preventDefault();
      chooseDesk(id,true);
      if(decision){
        const entry=$(decision);
        if(entry){
          history.replaceState(null,"",link.href);
          entry.focus();
        }
      }
    });
    return link;
  }
  function matchingDesks(){
    const query=$("desk-search").value.trim().toLocaleLowerCase();
    return query?state.personas.filter(p=>[p.name,p.id,p.beat].some(text=>typeof text==="string"&&text.toLocaleLowerCase().includes(query))):state.personas;
  }
  function renderRoster(){
    const list=matchingDesks();
    if(!initialized&&selected){
      const index=list.findIndex(p=>p.id===selected);
      if(index>=0)rosterPage=Math.floor(index/perPage);
    }
    initialized=true;
    const last=Math.max(0,Math.ceil(list.length/perPage)-1);
    rosterPage=Math.min(Math.max(rosterPage,0),last);
    const offset=rosterPage*perPage, page=list.slice(offset,offset+perPage);
    const capacity=Number.isSafeInteger(state.roster_limit)&&state.roster_limit>=state.personas.length?state.roster_limit:0;
    const signature=JSON.stringify([selected,offset,list.length,state.personas.length,capacity,page.map(p=>[p.id,p.name])]);
    if(signature===rosterSignature)return;
    rosterSignature=signature;
    const roster=$("roster");roster.replaceChildren();
    const total=state.personas.length;
    const summary=list.length!==total?list.length+" of "+total+" desks":capacity?total+" of "+capacity+" roster places":total+" "+(total===1?"desk":"desks");
    $("roster-count").textContent=!list.length?"No matching desks.":last?summary+" · showing "+(offset+1)+"–"+(offset+page.length):summary;
    $("pages").hidden=!last;$("previous").disabled=!rosterPage;$("next").disabled=rosterPage>=last;
    for(const p of page){
      const b=elem("button",p.name || p.id);b.type="button";b.dataset.editor=p.id;
      b.setAttribute("aria-current",String(p.id===selected));b.addEventListener("click",()=>chooseDesk(p.id,true));
      roster.append(b);
    }
  }
  function key(kind,id=selected){return id+":"+kind;}
  function setMessage(id,kind,message,error=false){
    status.set(key(kind,id),{message,error});if(id===selected)showMessages();
  }
  function showMessages(){
    [["check","check-status","check"],["note","note-status","add-note"],["config","config-status","save"]].forEach(([kind,label,button])=>{
      const info=status.get(key(kind));$(label).textContent=info?.message||"";$(label).classList.toggle("error",Boolean(info?.error));
      $(button).disabled=!current() || pending.has(key(kind)) || kind==="check"&&$("check-mode").value==="openai"&&!state.openai_available;
    });
  }
  async function api(url,data){
    const response=await fetch(url,data===undefined?{cache:"no-store"}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
    let payload={};try{payload=await response.json();}catch{}
    if(!response.ok)throw new Error(typeof payload.error==="string"?payload.error:"The studio could not complete that request ("+response.status+").");
    return payload;
  }
  function evidence(ref){
    try{
      const u=new URL(ref.url);if(!["http:","https:"].includes(u.protocol)||u.username||u.password)return null;
      const a=elem("a",ref.title || "Source");a.href=u.href;a.target="_blank";a.rel="noopener noreferrer";return a;
    }catch{return null;}
  }
  function formation(profile){
    const box=$("commission"), details=profile.formation;
    const parent=state.personas.find(d=>d.id===details?.parent_id);
    const hasDecision=Boolean(details&&parent?.decisions?.some(d=>d.id===details.decision_id));
    const signature=JSON.stringify([profile.id,details,hasDecision,parent?.name]);
    if(signature===formationSignature)return;
    formationSignature=signature;
    const ownerSponsored=details?.origin==="owner_manager";
    $("desk-type").textContent=ownerSponsored?"Owner-sponsored specialist":details?"Commissioned specialist":"Editorial desk";
    box.replaceChildren();box.hidden=!details;
    if(!details)return;
    const meta=elem("p",ownerSponsored?"Formed at Jag’s request · Sponsoring desk ":"Commissioned by ","memory-meta");
    meta.append(deskLink(details.parent_id,details.parent_name,hasDecision?details.decision_id:null));
    const at=when(details.created_at);
    if(at)meta.append(document.createTextNode(" · "+at));
    meta.append(document.createTextNode(details.mode==="demo"?" · Local demo":" · Live"));
    box.append(meta);
    if(details.reason)box.append(elem("p",details.reason));
    for(const ref of Array.isArray(details.sources)?details.sources:[]){
      const a=evidence(ref);if(a)box.append(a);
    }
  }
  function decisions(items){
    const box=$("decisions");box.replaceChildren();
    const records=chronological(items);
    if(!records.length){box.append(elem("p","The first check will appear here.","empty"));return;}
    records.forEach(record=>{
      const entry=elem("article",null,"entry"), head=elem("div",null,"row");
      if(Number.isSafeInteger(record.id)&&record.id>0){entry.id="decision-"+record.id;entry.tabIndex=-1;}
      const actionName=record.action==="form_desk"&&record.formation_origin==="owner_manager"?"Sponsored a specialist at Jag’s request":Object.hasOwn(labels,record.action)?labels[record.action]:"Decision";
      const modeName=record.mode==="openai"?(record.model_provider==="codex"?"Codex plan":record.model_provider==="api"?"OpenAI API":"Live"):record.mode==="demo"?"Local demo":"";
      head.append(elem("span",actionName+(modeName?" · "+modeName:""),"action"),elem("time",when(record.created_at),"time"));entry.append(head);
      if(record.subject)entry.append(elem("h3",record.subject));
      if(record.reason)entry.append(elem("p",record.reason));
      if(record.note)entry.append(elem("p",record.note,"note"));
      const assessment=record.team_assessment;
      const teamLabels={keep:"Current team is sufficient",reuse:"An existing desk can help",recruit:"A new specialist is warranted"};
      if(assessment&&Object.hasOwn(teamLabels,assessment.disposition)){
        entry.append(elem("p","Team assessment · "+teamLabels[assessment.disposition],"memory-meta"));
        if(assessment.reason)entry.append(elem("p",assessment.reason));
      }
      if(record.syscoin_value)entry.append(elem("p","Reader benefit · "+record.syscoin_value,"memory-meta"));
      if(/^[a-f0-9]{32}$/.test(record.run_id || "")){
        const link=elem("a","Follow research run ↗");link.href="/?run="+record.run_id+"#runs";entry.append(link);
      }
      if(record.formed_desk_id){
        const formed=state.personas.find(d=>d.id===record.formed_desk_id);
        if(formed)entry.append(deskLink(formed.id,"Open "+formed.name+" ↗"));
      }
      if(Array.isArray(record.evidence))record.evidence.forEach(ref=>{const a=evidence(ref);if(a)entry.append(a);});
      box.append(entry);
    });
  }
  function notebook(items){
    const box=$("notes");box.replaceChildren();
    const entries=chronological(items);
    if(!entries.length){box.append(elem("p","Observations you add will appear here.","empty"));return;}
    entries.forEach(note=>{const e=elem("article",null,"entry");const scope=note.mode==="openai"?"Live":note.mode==="demo"?"Local demo":"";e.append(elem("time",[scope,when(note.created_at)].filter(Boolean).join(" · "),"time"),elem("p",note.body,"note"));box.append(e);});
  }
  function inbox(profile){
    const messages=chronological(profile.messages);
    const names=new Map(state.personas.map(desk=>[desk.id,desk.name || desk.id]));
    const signature=JSON.stringify([profile.id,messages,[...names]]);
    if(signature===inboxSignature)return;
    inboxSignature=signature;
    let section=$("peer-inbox");
    if(!section){
      section=elem("section",null,"memory");
      section.id="peer-inbox";
      section.setAttribute("aria-labelledby","peer-heading");
      const title=elem("h2","Desk inbox");
      title.id="peer-heading";
      const body=elem("div");
      body.id="peer-messages";
      section.append(title,body);
      $("memory-heading").closest("section").before(section);
    }
    const box=$("peer-messages");
    box.replaceChildren();
    if(!messages.length){
      box.append(elem("p","Consultations with other editors will appear here.","empty"));
      return;
    }
    for(const message of messages){
      const article=elem("article",null,"entry");
      const head=elem("div",null,"row");
      const direction=message.from===profile.id?"Sent to ":"From ";
      const counterparty=message.from===profile.id?message.to:message.from;
      const scope=message.mode==="openai"?"Live":"Local demo";
      head.append(elem("span",direction+(names.get(counterparty) || counterparty),"action"),
                  elem("time",[scope,when(message.created_at)].filter(Boolean).join(" · "),"time"));
      article.append(head,elem("h3",message.subject));
      if(message.reason)article.append(elem("p",message.reason));
      if(message.response)article.append(elem("p",message.response,"note"));
      for(const ref of Array.isArray(message.sources)?message.sources:[]){
        const link=evidence(ref);if(link)article.append(link);
      }
      if(/^[a-f0-9]{32}$/.test(message.run_id || "")){
        const link=elem("a","Follow research run ↗");link.href="/?run="+message.run_id+"#runs";article.append(link);
      }
      const status=message.status?message.status.charAt(0).toUpperCase()+message.status.slice(1):"Recorded";
      const label=message.syscoin_value?status+" · Reader benefit: "+message.syscoin_value:status;
      article.append(elem("p",label,"memory-meta"));
      box.append(article);
    }
  }
  function memories(){
    const p=current();if(!p)return;
    $("note-label").textContent="Observation or question · "+($("check-mode").value==="openai"?liveLabel():"Local demo");
    const mode=$("memory-mode").value==="current"?$("check-mode").value:$("memory-mode").value;
    const entries=Array.isArray(p.memories?.[mode])?p.memories[mode]:[];
    const signature=JSON.stringify([p.id,mode,entries]);if(signature===memorySignature)return;
    memorySignature=signature;
    $("memory-hint").textContent=(mode==="openai"?"Live":"Local demo")+" recall guides the editor’s next decision. Decision records link the sources that support factual claims.";
    const box=$("memories");box.replaceChildren();
    if(!entries.length){box.append(elem("p","This editor has no stored memories in this mode.","empty"));return;}
    const index=new Map(entries.map(m=>[String(m.id),m]));
    entries.forEach(m=>{
      const entry=elem("article",null,"entry memory-entry");entry.id="memory-"+String(m.id);
      const heading=elem("div",null,"row");
      const types=[m.importance_label,m.kind,m.episode_kind].filter((s,i,a)=>typeof s==="string"&&s&&a.indexOf(s)===i);
      heading.append(elem("span",types.join(" · "),"action"),elem("span","#"+String(m.id),"time"));entry.append(heading);
      if(m.body)entry.append(elem("p",m.body,"note"));
      const meta=[];
      if(m.scope)meta.push(m.scope);if(Number.isFinite(m.access_count))meta.push("Recalled "+m.access_count+" times");
      if(meta.length)entry.append(elem("p",meta.join(" · "),"memory-meta"));
      if(Array.isArray(m.parent_ids)&&m.parent_ids.length){
        const parents=elem("p","Draws on ","memory-meta");
        m.parent_ids.forEach((id,i)=>{
          if(i)parents.append(document.createTextNode(", "));
          const token="#"+String(id);
          if(index.has(String(id))){
            const link=elem("a",token);link.href="#memory-"+encodeURIComponent(String(id));parents.append(link);
          }else parents.append(document.createTextNode(token));
        });entry.append(parents);
      }
      box.append(entry);
    });
  }
  function draftFor(id){
    if(!drafts.has(id))drafts.set(id,{edits:{},note:""});
    return drafts.get(id);
  }
  function settings(p){
    return {mode:p.mode==="openai"?"openai":"demo",voice:p.voice||"",beat:p.beat||"",enabled:Boolean(p.enabled),hours:p.hours??24};
  }
  function editSetting(event){
    const p=current(), field=event.target.id;
    if(!p||!Object.hasOwn(settings(p),field))return;
    const edits=draftFor(p.id).edits;
    const value=field==="enabled"?$(field).checked:$(field).value;
    const original=edits[field]?.original??settings(p)[field];
    if(String(value)===String(original)&&!pending.has(key("config")))delete edits[field];
    else edits[field]={original,value};
    if(!pending.has(key("config")))setMessage(p.id,"config",Object.keys(edits).length?"Unsaved changes.":"");
  }
  function retain(){
    if(!renderedEditor)return;
    draftFor(renderedEditor).note=$("note").value;
    checkModes.set(renderedEditor,$("check-mode").value);
  }
  function display(){
    const people=state.personas;
    if(selected===null&&people.length)selected=people[0].id;
    $("workspace").hidden=!people.length;
    renderRoster();
    const p=current();$("editor").hidden=!p;
    $("connection").textContent=p?"":people.length?"This desk is unavailable. Select an editor to continue.":"No editors have been configured.";
    $("connection").classList.toggle("error",!p&&people.length>0);
    if(!p){
      retain();renderedEditor="";showMessages();return;
    }
    formation(p);
    const switched=p.id!==renderedEditor;
    const next=p.enabled&&p.next_due?when(p.next_due):"";
    $("schedule-state").textContent=p.lifecycle?.state==="standby"?"On standby"+(p.lifecycle.reason?" · "+p.lifecycle.reason:""):
      p.enabled?"Checks every "+p.hours+" h"+(p.mode==="openai"&&!state.openai_available?" · Awaiting "+liveLabel()+" access":next?" · Next "+next:""):"Schedule paused by owner";
    $("name").textContent=p.name || p.id;$("beat-copy").textContent=p.beat || "";
    $("voice-copy").textContent=p.voice?"Voice · "+p.voice:"";
    $("interest-copy").textContent=p.interest?"Currently curious about · "+p.interest:"";$("interest-copy").hidden=!p.interest;
    const draft=draftFor(p.id);
    // Polls refresh untouched fields, including a pause made in another tab.
    for(const [field,saved] of Object.entries(settings(p))){
      const value=draft.edits[field]?.value??saved;
      if(field==="enabled")$(field).checked=value;
      else if($(field).value!==String(value))$(field).value=value;
    }
    if(switched){
      $("check-mode").value=checkModes.get(selected) || (p.mode==="openai"&&state.openai_available?"openai":"demo");
      $("note").value=draft.note;renderedEditor=p.id;
    }
    const demoOnly=p.formation?.mode==="demo";
    $("mode").querySelector('option[value="openai"]').disabled=demoOnly;
    $("check-mode").querySelector('option[value="openai"]').disabled=demoOnly||!state.openai_available;
    if(demoOnly){
      $("mode").value="demo";
      $("check-mode").value="demo";
    }
    const d=JSON.stringify(p.decisions || []),n=JSON.stringify(p.notes || []);
    if(switched||timelineSignature!==d){timelineSignature=d;decisions(p.decisions);}
    if(switched||notesSignature!==n){notesSignature=n;notebook(p.notes);}
    inbox(p);memories();showMessages();
    if(switched&&/^#decision-\d+$/.test(location.hash)){
      $(location.hash.slice(1))?.scrollIntoView({block:"nearest"});
    }
  }
  async function load(){
    const attempt=++revision;
    try{
      const fresh=await api("/api/personas");if(attempt!==revision)return;
      if(!Array.isArray(fresh.personas))throw new Error("The persona desk returned an unreadable roster.");
      state=fresh;
      for(const select of [$("mode"),$("check-mode")])select.querySelector('option[value="openai"]').textContent=liveLabel();
      $("memory-mode").querySelector('option[value="openai"]').textContent="Live";
      display();
    }catch(error){if(attempt!==revision)return;$("connection").textContent=error.message || "Could not reach the local persona desk.";$("connection").classList.add("error");}
  }
  async function perform(kind,endpoint,payload,busy,done,onSuccess){
    const id=selected,k=key(kind,id);if(!current()||renderedEditor!==id||pending.has(k))return;
    pending.add(k);setMessage(id,kind,busy);
    try{
      const data=typeof payload==="function"?await payload(id):payload;
      const result=await api(endpoint,{id,...data});
      if(kind!=="check"&&result?.saved!==true)throw new Error("Save not confirmed. Try again.");
      const message=onSuccess?.(id,result);
      if(kind==="check"&&result?.action==="error")setMessage(id,kind,result.reason || "The editor reported an error.",true);
      else setMessage(id,kind,message||done);
      await load();
    }catch(err){setMessage(id,kind,err.message || "Request failed.",true);}
    finally{pending.delete(k);if(id===selected)showMessages();}
  }
  $("desk-search").addEventListener("input",()=>{rosterPage=0;renderRoster();});
  $("previous").addEventListener("click",()=>{rosterPage--;renderRoster();});
  $("next").addEventListener("click",()=>{rosterPage++;renderRoster();});
  window.addEventListener("popstate",()=>{
    retain();selected=new URLSearchParams(location.search).get("desk");
    $("desk-search").value="";initialized=false;display();
  });
  $("check-mode").addEventListener("change",()=>{checkModes.set(selected,$("check-mode").value);memories();showMessages();});
  $("memory-mode").addEventListener("change",memories);
  $("check-form").addEventListener("submit",e=>{
    e.preventDefault();const mode=$("check-mode").value;
    perform("check","/api/personas/check",{mode},"Checking sources and deciding what to do…","Check finished. The latest decision appears in the record.");
  });
  $("note-form").addEventListener("submit",e=>{
    e.preventDefault();const body=$("note").value.trim();if(!body){setMessage(selected,"note","Enter an observation first.",true);return;}
    const mode=$("check-mode").value;
    let retryKey;
    perform("note","/api/personas/note",async id=>{
      // Keep an unanswered request across reloads without storing the notebook text.
      const bytes=new TextEncoder().encode(JSON.stringify([id,mode,body]));
      const digest=await crypto.subtle.digest("SHA-256",bytes);
      retryKey="studio-note:"+Array.from(new Uint8Array(digest),n=>n.toString(16).padStart(2,"0")).join("");
      let request_id=noteRequests.get(retryKey);
      try{request_id ||= sessionStorage.getItem(retryKey);}catch{}
      request_id ||= crypto.randomUUID();
      noteRequests.set(retryKey,request_id);
      try{sessionStorage.setItem(retryKey,request_id);}catch{}
      return {body,mode,request_id};
    },"Saving observation…","Observation saved.",id=>{
      noteRequests.delete(retryKey);
      try{sessionStorage.removeItem(retryKey);}catch{}
      const d=draftFor(id);if(d.note.trim()===body)d.note="";
      if(selected===id&&$("note").value.trim()===body)$("note").value="";
    });
  });
  $("settings-form").addEventListener("input",editSetting);
  $("settings-form").addEventListener("submit",e=>{
    e.preventDefault();if(!current())return;
    const hours=Number($("hours").value),voice=$("voice").value.trim(),beat=$("beat").value.trim();
    if(!voice||!beat||!Number.isInteger(hours)||hours<1){setMessage(selected,"config","Enter a voice, a coverage beat and whole hours between checks.",true);return;}
    const submitted={...draftFor(selected).edits};
    if(!Object.keys(submitted).length){setMessage(selected,"config","Editor settings are already saved.");return;}
    const values={voice,beat,hours,enabled:$("enabled").checked,mode:$("mode").value};
    const update={mode:values.mode,expected:{}};
    for(const [field,edit] of Object.entries(submitted)){
      update[field]=values[field];
      update.expected[field]=edit.original;
    }
    perform("config","/api/personas/config",update,"Saving editor settings…","Editor settings saved.",id=>{
      const edits=draftFor(id).edits,desk=state.personas.find(p=>p.id===id);
      for(const [field,edit] of Object.entries(submitted)){
        if(desk)desk[field]=values[field];
        // A later keystroke replaces the edit object, even while another desk is visible.
        if(edits[field]===edit)delete edits[field];
        else if(edits[field])edits[field].original=values[field];
      }
      if(Object.keys(edits).length)return "Earlier settings saved. Newer edits still need saving.";
    });
  });
  function startPolling(){clearInterval(poll);if(!document.hidden){load();poll=setInterval(()=>load(),12000);}}
  document.addEventListener("visibilitychange",startPolling);startPolling();
})();
