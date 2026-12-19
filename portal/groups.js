import { $, node, text, memberRole, matchesMember } from "./ui.js";

export function groups({api,opened,refresh,state,allowed}){
  const dialog=$("group-picker"),search=$("group-find"),title=$("group-name");
  const selected=new Set(),expanded=new Set();
  let group,mode,pending,version,epoch=0,saving=false,people=[],reports;
  const controls=()=>Array.from($("group-form").querySelectorAll("input,button"));
  function count(){
    const ids=new Set(selected),queue=Array.from(expanded),visited=new Set(expanded);
    for(const key of queue)for(const id of reports.get(key)||[]){
      ids.add(id);
      if(!visited.has(id)){visited.add(id);queue.push(id);}
    }
    const n=Array.from(ids).filter(id=>mode==="create"||group.members.includes(id)===(mode==="remove")).length;
    $("group-save").disabled=saving||n<(mode==="create"?2:1);
    text("group-total",n+" "+(n===1?"person":"people")+(mode==="create"?" · 2 minimum":""));
  }
  function list(){
    const term=search.value.trim().normalize().toLowerCase();
    const peopleShown=people.filter(p=>mode==="remove"?group.members.includes(p.id):
      !group?.members.includes(p.id)||reports.has(p.id)).filter(p=>matchesMember(p,term));
    const content=peopleShown.slice(0,100).map(p=>{
      const row=node("div","contact"),label=node("label"),pick=node("input"),copy=node("span","copy");
      pick.type="checkbox";pick.checked=selected.has(p.id);
      pick.ariaLabel=p.name;
      const current=group?.members.includes(p.id);
      copy.append(node("strong","",p.name),node("small","",current&&mode==="add"?"Already here · add team":memberRole(p)));
      label.append(pick,copy);row.append(label);
      if(reports.has(p.id)){
        const plus=node("label","expand"),team=node("input");
        team.type="checkbox";team.checked=expanded.has(p.id);
        team.ariaLabel="Include "+p.name+"’s team";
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
    mode=value;search.value="";selected.clear();expanded.clear();pending=null;
    text("group-notice","");text("group-save",({create:"Create",add:"Add",remove:"Remove"})[mode]);
    for(const v of ["add","remove"])$("group-"+v).setAttribute("aria-pressed",String(v===mode));
    list();
  }
  function close(){
    epoch++;dialog.close();saving=false;
    $("group-people").replaceChildren();title.value=search.value="";
    people=[];selected.clear();expanded.clear();group=pending=reports=null;
  }
  function open(current){
    if(!allowed()||!state()||dialog.open)return;
    epoch++;group=current;version=state().version;people=state().members;
    reports=new Map();
    for(const p of people){
      if(!p.manager_id)continue;
      if(!reports.has(p.manager_id))reports.set(p.manager_id,[]);
      reports.get(p.manager_id).push(p.id);
    }
    text("group-title",current?.title||"New group");
    $("group-label").hidden=!!current;title.required=!current;
    $("group-modes").hidden=!current;
    controls().forEach(el=>el.disabled=false);
    setMode(current?"add":"create");
    dialog.showModal();(current?search:title).focus();
  }
  search.oninput=list;
  $("group-add").onclick=()=>setMode("add");$("group-remove").onclick=()=>setMode("remove");
  $("group-close").onclick=close;
  dialog.oncancel=e=>{e.preventDefault();if(!saving)close();};
  $("new-group").onclick=()=>open(null);
  $("group-form").onsubmit=async e=>{
    e.preventDefault();
    if(!allowed()||saving||e.submitter!==$("group-save")||$("group-save").disabled)return;
    const draft={action:mode+"_group",members:Array.from(selected),teams:Array.from(expanded),
                 ...(group?{group_id:group.id,revision:group.revision}:{title:title.value.trim()})};
    const signature=JSON.stringify(draft);
    if(signature!==pending?.signature)pending={signature,body:{...draft,version,request_id:crypto.randomUUID()}};
    saving=true;text("group-notice","Saving…");const here=epoch;
    controls().forEach(el=>el.disabled=true);
    try{
      const received=await api("group",pending.body);
      if(here!==epoch)return;
      const row=group?null:{title:draft.title,thread:"group:"+received.group_id};
      close();if(row)opened(row);else refresh();
    }catch(error){
      if(here!==epoch)return;
      saving=false;
      controls().forEach(el=>el.disabled=false);
      if(error.status===409){
        // A refreshed version can include people the owner never saw.
        // The picker must rebuild the team expansion before the next edit.
        pending=null;refresh();
        controls().forEach(el=>el.disabled=el!==$("group-close"));
        text("group-notice","The team changed or that name is taken. Close and reopen to check the latest roster.");
        return;
      }
      text("group-notice",error.status?error.message:"No confirmation. Retry to check the same request.");
      count();
    }
  };
  return {open,close};
}
