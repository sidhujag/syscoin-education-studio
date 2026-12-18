import { $, node } from "./ui.js";

// Work is polled. Keep edits and the exact request for an unconfirmed save
// outside the refreshed list. A newer version can never inherit an old vote.
export function researchPanel({api,refresh,ready,members,version,memberName}){
  let dialog;
  const panel=$("research-scopes");
  function clear(){
    if(dialog){dialog.close();dialog.remove();dialog=null;}
    panel.hidden=true;
    panel.replaceChildren();
  }
  function button(label,fn,cls=""){
    const b=node("button",cls,label);b.type="button";b.onclick=fn;
    return b;
  }
  function measurement(parent,rule){
    if(!rule)return;
    const check={equal_output:"All outputs must match.",meet_target:"Every run must meet its target.",
      miss_target:"Every run must miss its target.",observe:"Report the observed results."};
    parent.append(node("p","","Minimum distinct executions · "+rule.minimum_executions+" · "+check[rule.trial_check]));
  }
  function edit(items,decision,item){
    if(dialog||!ready())return;
    const assign=decision==="assign",amend=decision==="amend",decline=decision==="decline";
    const caption={assign:"Assign research",confirm:"Confirm subjects",amend:"Save new version",decline:"Close assignment"}[decision];
    const modal=dialog=node("dialog","learn"),form=node("form"),fields=node("fieldset");
    modal.setAttribute("aria-label",caption);
    modal.append(node("h2","",caption));
    if(item){
      modal.append(node("p","",memberName(item.author)+" · #"+item.scope_id+" v"+item.scope_revision+" · "+item.title));
      if(!amend&&!decline)modal.append(node("p","",item.brief),node("p","",item.criterion));
      measurement(modal,item.trial_rule);
      if(amend&&item.trial_rule)modal.append(node("small","","Changing the criterion replaces the measurement requirement. Include any required check in the new criterion."));
    }
    if(!decline)modal.append(node("small","","Use public information only. This sets the scope. The member chooses the tests and may request a task within their existing allowance."));
    function field(label,name,max,value="",tag="textarea"){
      const el=node(tag),wrap=node("label","",label);
      el.name=name;el.required=true;
      if(max)el.maxLength=max;
      if(value)el.value=value;
      if(tag==="textarea")el.rows=4;
      wrap.append(el);fields.append(wrap);
      return el;
    }
    if(assign){
      const people=field("Researcher","member_id",0,"","select");
      people.append(new Option("Choose a member",""));
      for(const person of members()){
        if(!items.some(row=>row.author===person.id))
          people.append(new Option(person.name+" · "+person.role,person.id));
      }
      field("Assignment title","title",100,"","input");
    }
    if(assign||amend){
      field("Public brief","brief",2000,item?.brief);
      field("Success criterion","criterion",300,item?.criterion);
    }
    if(!decline){
      field("Required subjects · one per line, up to eight","subjects",500,item?.subjects.join("\n"));
      if(amend)fields.append(node("small","","If removing a subject, update the brief or criterion to match."));
    }
    if(!assign)field("Reason for this decision","reason",350);
    const status=node("p","learn-message"),save=node("button","primary",caption),buttons=node("div","buttons");
    status.setAttribute("role","status");
    save.type="submit";
    const cancel=button("Cancel",()=>modal.close());
    buttons.append(save,cancel);form.append(fields,status,buttons);modal.append(form);
    let waiting=false,pending;
    modal.onclose=()=>{modal.remove();if(dialog===modal)dialog=null;};
    modal.oncancel=e=>{if(waiting)e.preventDefault();};
    const at=version();
    form.onsubmit=async e=>{
      e.preventDefault();
      if(waiting||dialog!==modal||!ready())return;
      if(!pending){
        const body=Object.fromEntries(new FormData(form));
        for(const k in body)body[k]=body[k].trim();
        if(!decline){
          body.subjects=body.subjects.split(/\r?\n/).map(v=>v.trim()).filter(Boolean);
          const normalize=s=>s.normalize("NFKC").toLowerCase().replace(/\s+/g," ")
            .replace(/^[ .,:;!?¡¿。！？、，’‘“”«»'"*~`]+|[ .,:;!?¡¿。！？、，’‘“”«»'"*~`]+$/gu,"");
          const names=body.subjects.map(normalize);
          if(!names.length||names.length>8||new Set(names).size!==names.length||body.subjects.some(v=>v.length>60)){
            status.textContent="Use 1–8 distinct subjects, up to 60 characters each.";return;
          }
          if(item?.subjects.some(s=>!names.includes(normalize(s)))){
            if(!amend){status.textContent="Use Amend scope to remove a proposed subject.";return;}
            if(body.brief===item.brief&&body.criterion===item.criterion){
              status.textContent="Update the brief or criterion to reflect this change.";return;
            }
          }
        }
        if(!assign)Object.assign(body,{member_id:item.author,scope_id:item.scope_id,scope_revision:item.scope_revision});
        pending={...body,decision,version:at,request_id:crypto.randomUUID()};
      }
      waiting=fields.disabled=save.disabled=cancel.disabled=true;
      status.textContent="Saving…";
      try{
        const result=await api("research-scope",pending);
        if(!result?.ok||result.decision!==decision||!Number.isSafeInteger(result.scope_id)||
           (item&&result.scope_id!==item.scope_id)||result.scope_revision!==(item?.scope_revision||0)+1)
          throw Error("Unconfirmed");
        modal.close();refresh();
      }catch(error){
        if(dialog!==modal)return;
        if(error.status===409){
          status.textContent="The assignment changed. Close this form and review the latest version.";
          refresh();
        }else if(error.status===400){
          pending=null;fields.disabled=save.disabled=false;save.textContent=caption;
          status.textContent="Check the fields and limits, then try again.";
        }else{
          status.textContent="Save unconfirmed. Retry to check the same request.";
          save.textContent="Check save";save.disabled=false;
        }
        waiting=cancel.disabled=false;
      }
    };
    document.body.append(modal);modal.showModal();
  }
  function draw(items){
    if(!items)return clear();
    const review=items.filter(v=>v.decision==="propose").length;
    panel.hidden=false;
    panel.replaceChildren(node("summary","","Research assignments"+(review?" · "+review+" awaiting review":"")));
    const actions=node("div","buttons");
    actions.append(button("Assign public research",()=>edit(items,"assign")));
    panel.append(actions);
    for(const item of items){
      const row=node("article","initiative"),buttons=node("div","buttons");
      row.append(node("strong","",item.title),
        node("small","",memberName(item.author)+" · #"+item.scope_id+" v"+item.scope_revision));
      if(item.decision==="unavailable"){
        row.append(node("small","","Member or supporting evidence no longer available."));
      }else{
        const proposed=item.decision==="propose";
        row.append(node("small","needed",proposed?"Awaiting independent scope review":item.waiting||"Ready for a test plan"),
          node("p","",item.brief),node("p","","Success criterion · "+item.criterion),
          node("p","",(proposed?"Proposed":"Required")+" subjects · "+item.subjects.join(", ")));
        measurement(row,item.trial_rule);
        if(item.reason)row.append(node("small","",(item.reviewer==="owner"?"You":memberName(item.reviewer))+" · "+item.reason));
        if(proposed)buttons.append(button("Review subjects",()=>edit(items,"confirm",item),"primary"));
        buttons.append(button("Amend scope",()=>edit(items,"amend",item)));
      }
      buttons.append(button("Close assignment",()=>edit(items,"decline",item)));
      row.append(buttons);panel.append(row);
    }
  }
  return {draw,clear};
}
