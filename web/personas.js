"use strict";
(() => {
  const $=id=>document.getElementById(id);
  const drafts=new Map(), status=new Map(), pending=new Set(), checkModes=new Map();
  let state={personas:[],openai_available:false}, selected="", revision=0, poll=0;
  function liveLabel(){return state.model_provider==="codex"?"Codex plan":"OpenAI API";}
  let renderedEditor="", timelineSignature="", notesSignature="", inboxSignature="", rosterSignature="", memorySignature="";
  const labels={idle:"Stayed idle",research:"Started research",field_note:"Field note",consult:"Consulted a desk",error:"Decision error"};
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
  function key(kind,id=selected){return id+":"+kind;}
  function setMessage(id,kind,message,error=false){
    status.set(key(kind,id),{message,error});if(id===selected)showMessages();
  }
  function showMessages(){
    [["check","check-status","check"],["note","note-status","add-note"],["config","config-status","save"]].forEach(([kind,label,button])=>{
      const info=status.get(key(kind));$(label).textContent=info?.message||"";$(label).classList.toggle("error",Boolean(info?.error));
      $(button).disabled=pending.has(key(kind)) || kind==="check"&&$("check-mode").value==="openai"&&!state.openai_available;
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
  function decisions(items){
    const box=$("decisions");box.replaceChildren();
    const records=chronological(items);
    if(!records.length){box.append(elem("p","The first check will appear here.","empty"));return;}
    records.forEach(record=>{
      const entry=elem("article",null,"entry"), head=elem("div",null,"row");
      const actionName=Object.hasOwn(labels,record.action)?labels[record.action]:"Decision";
      const modeName=record.mode==="openai"?(record.model_provider==="codex"?"Codex plan":record.model_provider==="api"?"OpenAI API":"Live"):record.mode==="demo"?"Local demo":"";
      head.append(elem("span",actionName+(modeName?" · "+modeName:""),"action"),elem("time",when(record.created_at),"time"));entry.append(head);
      if(record.subject)entry.append(elem("h3",record.subject));
      if(record.reason)entry.append(elem("p",record.reason));
      if(record.note)entry.append(elem("p",record.note,"note"));
      if(record.syscoin_value)entry.append(elem("p","Reader benefit · "+record.syscoin_value,"memory-meta"));
      if(/^[a-f0-9]{32}$/.test(record.run_id || "")){
        const link=elem("a","Follow research run ↗");link.href="/?run="+record.run_id+"#runs";entry.append(link);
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
  function configFromFields(){
    return {mode:$("mode").value,voice:$("voice").value,beat:$("beat").value,enabled:$("enabled").checked,hours:$("hours").value};
  }
  function retain(){
    if(!renderedEditor)return;
    drafts.set(renderedEditor,{note:$("note").value,config:configFromFields()});checkModes.set(renderedEditor,$("check-mode").value);
  }
  function display(reset=false){
    const people=state.personas;
    if(!people.some(p=>p.id===selected))selected=people[0]?.id||"";
    $("workspace").hidden=!people.length;
    const signature=JSON.stringify(people.map(p=>[p.id,p.name]));
    if(signature!==rosterSignature){rosterSignature=signature;$("roster").replaceChildren();
      people.forEach(p=>{const b=elem("button",p.name || p.id);b.type="button";b.dataset.editor=p.id;b.addEventListener("click",()=>{if(selected!==p.id){retain();selected=p.id;display();}});$("roster").append(b);});
    }
    [...$("roster").children].forEach(b=>b.setAttribute("aria-current",String(b.dataset.editor===selected)));
    const p=current();$("editor").hidden=!p;if(!p)return;
    const switched=p.id!==renderedEditor;
    const next=p.enabled&&p.next_due?when(p.next_due):"";
    $("schedule-state").textContent=p.enabled?"Checks every "+p.hours+" h"+(p.mode==="openai"&&!state.openai_available?" · Awaiting "+liveLabel()+" access":next?" · Next "+next:""):"Schedule paused";
    $("name").textContent=p.name || p.id;$("beat-copy").textContent=p.beat || "";
    $("voice-copy").textContent=p.voice?"Voice · "+p.voice:"";
    $("interest-copy").textContent=p.interest?"Currently curious about · "+p.interest:"";$("interest-copy").hidden=!p.interest;
    if(switched||reset){
      const draft=drafts.get(selected),settings=draft?.config||p;
      $("voice").value=settings.voice || "";$("beat").value=settings.beat || "";$("hours").value=settings.hours??24;
      $("enabled").checked=Boolean(settings.enabled);$("mode").value=settings.mode==="openai"?"openai":"demo";
      $("check-mode").value=checkModes.get(selected) || (p.mode==="openai"&&state.openai_available?"openai":"demo");
      $("note").value=draft?.note || "";renderedEditor=p.id;
    }
    Array.from($("check-mode").options).find(o=>o.value==="openai").disabled=!state.openai_available;
    const d=JSON.stringify(p.decisions || []),n=JSON.stringify(p.notes || []);
    if(switched||timelineSignature!==d){timelineSignature=d;decisions(p.decisions);}
    if(switched||notesSignature!==n){notesSignature=n;notebook(p.notes);}
    inbox(p);memories();showMessages();
  }
  async function load(reset=false){
    const attempt=++revision;
    try{
      const fresh=await api("/api/personas");if(attempt!==revision)return;
      if(!Array.isArray(fresh.personas))throw new Error("The persona desk returned an unreadable roster.");
      state=fresh;
      for(const select of [$("mode"),$("check-mode")])select.querySelector('option[value="openai"]').textContent=liveLabel();
      $("memory-mode").querySelector('option[value="openai"]').textContent="Live";
      $("connection").textContent=state.personas.length?"":"No editors have been configured.";
      $("connection").classList.remove("error");display(reset);
    }catch(error){if(attempt!==revision)return;$("connection").textContent=error.message || "Could not reach the local persona desk.";$("connection").classList.add("error");}
  }
  async function perform(kind,endpoint,payload,busy,done,onSuccess){
    const id=selected,k=key(kind,id);if(!id||pending.has(k))return;
    pending.add(k);setMessage(id,kind,busy);
    try{
      const result=await api(endpoint,{id,...payload});onSuccess?.(id,result);
      if(kind==="check"&&result?.action==="error")setMessage(id,kind,result.reason || "The editor reported an error.",true);
      else setMessage(id,kind,done);
      await load();
    }catch(err){setMessage(id,kind,err.message || "Request failed.",true);}
    finally{pending.delete(k);if(id===selected)showMessages();}
  }
  $("check-mode").addEventListener("change",()=>{checkModes.set(selected,$("check-mode").value);memories();showMessages();});
  $("memory-mode").addEventListener("change",memories);
  $("check-form").addEventListener("submit",e=>{
    e.preventDefault();const mode=$("check-mode").value;
    perform("check","/api/personas/check",{mode},"Checking sources and deciding what to do…","Check finished. The latest decision appears in the record.");
  });
  $("note-form").addEventListener("submit",e=>{
    e.preventDefault();const body=$("note").value.trim();if(!body){setMessage(selected,"note","Enter an observation first.",true);return;}
    perform("note","/api/personas/note",{body,mode:$("check-mode").value},"Saving observation…","Observation saved.",id=>{
      const d=drafts.get(id);if(d?.note.trim()===body)d.note="";
      if(selected===id&&$("note").value.trim()===body)$("note").value="";
    });
  });
  $("settings-form").addEventListener("submit",e=>{
    e.preventDefault();const f=configFromFields(),hours=Number(f.hours),voice=f.voice.trim(),beat=f.beat.trim();
    if(!voice||!beat||!Number.isInteger(hours)||hours<1){setMessage(selected,"config","Enter a voice, a coverage beat and whole hours between checks.",true);return;}
    perform("config","/api/personas/config",{voice,beat,hours,enabled:f.enabled,mode:f.mode},"Saving editor settings…","Editor settings saved.",id=>{
      const draft=drafts.get(id);if(draft)delete draft.config;
    });
  });
  function startPolling(){clearInterval(poll);if(!document.hidden){load();poll=setInterval(()=>load(),12000);}}
  document.addEventListener("visibilitychange",startPolling);startPolling();
})();
