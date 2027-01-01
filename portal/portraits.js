import { $, node, avatarInitials, button, ownedReader, elementPlacement } from "./ui.js";
import {portraitImage,portraitStyle} from "./portrait-image.js";
export {portraitImage,portraitStyle};

// Paint over the initials. A missing image leaves the fallback intact.
export function paintPortrait(el,key){
  if(el.dataset.portrait===key)return el;
  const style=portraitStyle(key);
  if(style){
    el.dataset.portrait=key;
    el.style.setProperty("--portrait",style.backgroundImage+" "+style.backgroundPosition+" / "+style.backgroundSize+" no-repeat");
  }else if(el.dataset.portrait){
    delete el.dataset.portrait;
    el.style.removeProperty("--portrait");
  }
  return el;
}

// Describe the portraits by their visible features, without inferring identity.
const descriptions=[
  "Dark bob, navy top","Dark curls, gold earrings","Wavy black hair, dark jacket","Silver hair, red glasses",
  "Dark beard, short hair","Ginger hair and beard","Long dark curls","Gray beard, round glasses",
  "Red hair with bangs","Short dark hair, white top","Wavy silver hair and beard","Rose headscarf",
  "Dark curls and goatee","Silver hair, dark glasses","Long braids, gold hoops","Black curls and moustache"
];

// A fitting Save button can be rounded fractionally outside the dialog.
// Preserve its reader handoff only for a one-pixel edge with readable,
// actually hit-testable text, not for a deliberately clipped control.
function portraitSaveVisible(control){
  const placement=elementPlacement(control);
  if(!placement?.visible)return false;
  if(placement.full)return true;
  const {rect,clip}=placement;
  const fits=(r,edge)=>r.top>=clip.top-edge&&r.bottom<=clip.bottom+edge&&
    r.left>=clip.left-edge&&r.right<=clip.right+edge;
  if(!fits(rect,1))return false;
  const range=document.createRange();
  range.selectNodeContents(control);
  const lines=[...range.getClientRects()].filter(r=>r.width&&r.height);
  return lines.length>0&&lines.every(r=>fits(r,0)&&
    control.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)));
}

// The caller supplies only people in the current signed-in view. The server
// makes the same check and compares the prior portrait on each explicit save.
export function portraitPicker({api,refresh,person,members}){
  let active,holding,choiceNote;
  function close(){
    holding?.close();holding=choiceNote=null;
    if(active){active.close();active.remove();active=null;}
  }
  function open(id,returnTo){
    const initial=person(id);
    if(active||!initial||initial.appearance_managed)return;
    const {name,human}=initial,previous=initial.portrait||"";
    const modal=active=node("dialog","portrait-picker");
    modal.setAttribute("aria-labelledby",human?"portrait-heading":"portrait-heading portrait-target");
    // A passive profile change can retire the Settings launcher while the
    // dialog owns focus. Only its explicit dismissal may recover that
    // invocation; the exported close remains a teardown without a return.
    function dismiss(){
      if(active!==modal||pending)return;
      close();
      const opener=returnTo?.opener,focused=document.activeElement;
      if(opener&&!opener.getClientRects().length&&
         (focused===document.body||focused===opener||modal.contains(focused)))returnTo.restore();
      else if(opener&&focused===opener&&!elementPlacement(opener)?.full)
        opener.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    }
    modal.oncancel=e=>{e.preventDefault();dismiss();};
    const title=node("h2","",human?"Your portrait":name);
    title.id="portrait-heading";
    const head=node("div","portrait-heading"),preview=node("span","portrait-preview",avatarInitials(name));
    preview.ariaHidden="true";
    const label=node("div");
    const target=node("small","eyebrow",human?"Profile picture":"Agent · "+id);
    target.id="portrait-target";label.append(target,title);
    head.append(preview,label);
    const options=node("div","portrait-options"),choices=node("div","portrait-grid");
    const note=node("small","portrait-note");
    note.setAttribute("role","status");
    const save=button("Save portrait",submit),cancel=button("Cancel",dismiss);
    const footer=node("div","buttons");
    save.className="primary";save.disabled=true;
    footer.append(cancel,save);
    options.setAttribute("role","radiogroup");options.ariaLabel="Portrait";
    options.append(choices);
    let chosen=previous,pending=false;
    function updateChoiceNote(){
      if(active!==modal)return;
      const shared=chosen&&members().filter(m=>m.id!==id&&m.portrait===chosen);
      const caption=chosen?"Portrait "+Number(chosen.slice(1))+
        (shared.length?" · Also used by "+(shared.length===1?shared[0].name:shared.length+" agents"):""):"Use initials";
      if(note.textContent!==caption)note.textContent=caption;
    }
    function choose(key){
      chosen=key;
      paintPortrait(preview,chosen);
      choiceNote=updateChoiceNote;
      updateChoiceNote();
      save.disabled=chosen===previous;
    }
    function option(key){
      const label=node("label",key?"portrait-option":"portrait-initials");
      const radio=node("input");
      radio.type="radio";radio.name="portrait";radio.value=key;
      const number=Number(key.slice(1));
      radio.ariaLabel=key?"Portrait "+number+", "+descriptions[number-1]:"Use initials";
      radio.checked=radio.autofocus=key===previous;
      radio.onchange=()=>{
        choose(key);
        // A label click can change the selection before the radio gets
        // focus. Reveal the choice after the preview resizes, in either order.
        if(!elementPlacement(label)?.full)
          label.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
      };
      label.append(radio);
      if(key){
        const face=node("span","",number);
        face.ariaHidden="true";
        label.append(paintPortrait(face,key));
        choices.append(label);
      }else{
        label.append("Use initials");options.append(label);
      }
    }
    for(let i=1;i<=16;i++)option("p"+String(i).padStart(2,"0"));
    if(human)option("");
    choose(previous);
    options.prepend(node("small","portrait-help",human?
      "People in your workspace will see this picture. You can switch back to initials anytime.":
      "This picture appears in chats, on the team and in calls."));
    modal.append(head,options,note,footer);
    document.body.append(modal);
    modal.showModal();
    async function submit(){
      if(pending||save.disabled||active!==modal)return;
      choiceNote=null;
      if(person(id)?.portrait!==previous){
        options.inert=save.disabled=true;
        note.textContent="Portrait changed. Close and reopen to review.";
        cancel.textContent="Close";cancel.focus();return;
      }
      const reader=holding=ownedReader(save,{port:modal,current:()=>active===modal,revealOrigin:portraitSaveVisible(save)});
      note.textContent="Saving…";
      // Pending leaves no enabled control. Keep the current modal status
      // reachable until the receipt or read-back restores the next action.
      function park(){
        note.tabIndex=0;
        pending=save.disabled=cancel.disabled=options.inert=true;
      }
      if(reader)reader.park(note,park);else park();
      let status;
      try{
        const receipt=await api("portrait",{member_id:id,portrait:chosen,previous});
        if(receipt.member_id!==id||receipt.portrait!==chosen)throw Error();
        if(active===modal){close();refresh();}
        return;
      }catch(error){status=error.status;}
      if(active!==modal)return;
      const checking=()=>{note.textContent="Checking saved portrait…";};
      if(reader)reader.relocate(checking);else checking();
      await refresh();
      if(active!==modal)return;
      const now=person(id)?.portrait;
      if(now===chosen){close();return;}
      const statusFocused=document.hasFocus()&&document.activeElement===note;
      if(statusFocused)reader?.beforeApply();else reader?.close();
      cancel.disabled=pending=false;
      let next;
      if(status===409||now!==previous||[401,403,404].includes(status)){
        note.textContent="The profile changed. Close and reopen to review.";
        cancel.textContent="Close";next=cancel;
      }else{
        options.inert=save.disabled=false;
        note.textContent="Save unconfirmed. Review your choice and try again.";
        next=save;
      }
      if(statusFocused){
        reader?.handoff(next);
        // A reader can Tab back to the status after relinquishing the
        // original scroll handoff. Honor this current focus without reveal.
        if(document.activeElement===note||document.hasFocus()&&document.activeElement===document.body)
          next.focus({preventScroll:true});
      }
      // Removing tabindex can blur the connected status in Chromium.
      // It belongs to the pending reader until its current handoff finishes.
      note.removeAttribute("tabindex");
      reader?.close();holding=null;
    }
  }
  return {open,close,contains:el=>!!active?.contains(el),update:()=>choiceNote?.()};
}

// Owner side only. Reuse the same editor from setup, Settings and a profile.
export function workspacePortraits({api,refresh,owner,state,member}){
  const profile=node("div","portrait-profile"),setup=node("div","portrait-setup");
  const card=node("details","panel"),select=node("select"),thumb=node("span","avatar");
  const avatar=node("span","avatar"),name=node("strong"),agent=node("small");
  name.dir="auto";
  const who=id=>owner()&&id==="owner"?{id,name:"You",human:true,portrait:state()?.owner_portrait}:member(id);
  const picker=portraitPicker({api,refresh,person:id=>owner()&&who(id),members:()=>state().members});
  const edit=button("Change portrait",()=>picker.open(select.value,{opener:edit,restore(){
    if(select.disabled||!select.getClientRects().length)return;
    select.focus({preventScroll:true});
    if(document.activeElement===select&&!elementPlacement(select)?.full)
      select.scrollIntoView({block:"nearest",behavior:"instant"});
  }}));
  card.id="portraits";
  select.ariaLabel="Choose a profile";
  const row=node("div","portrait-row"),appearanceStatus=node("small");
  thumb.ariaHidden=avatar.ariaHidden="true";
  row.append(thumb,select,edit,appearanceStatus);
  card.append(node("summary","","Portraits"),row);
  $("settings").append(card);
  setup.append(button("Choose your portrait",()=>picker.open("owner")),
    node("small","","Your coordinator’s appearance is set when they join. You can choose your own in Settings."));
  $("welcome").append(setup);
  let currentProfile;
  const caption=node("div"),change=button("Change portrait",()=>{
    const id=profile.dataset.id;
    picker.open(id,{opener:change,restore(){
      const reader=$("person-more");
      if(!owner()||currentProfile!==id||!reader.getClientRects().length)return;
      reader.focus({preventScroll:true});
    }});
  });
  caption.append(name,agent);
  profile.append(avatar,caption,change);
  $("description").before(profile);
  setup.hidden=card.hidden=profile.hidden=true;
  function showChoice(){
    const p=who(select.value);
    if(!p)return;
    thumb.textContent=avatarInitials(p.name);
    paintPortrait(thumb,p.portrait);
    edit.textContent=p.portrait?"Change portrait":"Choose portrait";
    edit.hidden=!!p.appearance_managed;
    appearanceStatus.hidden=!p.appearance_managed;
    const status=p.appearance_status||(p.portrait?"Agent-managed appearance":"Awaiting reviewed appearance");
    if(appearanceStatus.textContent!==status)appearanceStatus.textContent=status;
  }
  select.onchange=showChoice;
  let signature;
  function update(){
    const data=state();
    if(owner())picker.update();
    card.hidden=!owner()||typeof data.owner_portrait!=="string";
    const fromSetup=setup.contains(document.activeElement);
    setup.hidden=card.hidden||!data.founder_pending||!!data.owner_portrait;
    if(fromSetup&&setup.hidden)$("setup-coordinator").focus({preventScroll:true});
    if(card.hidden)return;
    const members=data.members.map(p=>[p.name+" · "+p.id,p.id]);
    const next=JSON.stringify(members),id=select.value;
    const focused=document.activeElement===edit,before=focused&&edit.getBoundingClientRect();
    if(signature!==next){
      signature=next;
      select.replaceChildren(new Option("You · Owner","owner"),...members.map(args=>new Option(...args)));
      if(member(id))select.value=id;
    }
    showChoice();
    // A retired or agent-managed profile no longer owns the old edit action.
    // Return to the current selector without undoing a newer focus or scroll.
    if(focused&&(select.value!==id||edit.hidden)){
      select.focus({preventScroll:true});
      if(before.top>=0&&before.bottom<=innerHeight&&document.activeElement===select){
        const r=select.getBoundingClientRect();
        if(r.top<0||r.bottom>innerHeight)select.scrollIntoView({block:"center",behavior:"instant"});
      }
    }
  }
  function show(p){
    currentProfile=p?.id;
    // A passive appearance change can retire the focused profile action
    // itself, independently of any open portrait picker.
    const owned=document.activeElement===change&&profile.dataset.id===p?.id;
    const reveal=owned&&elementPlacement(change)?.full;
    const retire=()=>{
      const reader=$("person-more");
      if(!owned||!owner()||![change,document.body].includes(document.activeElement)||!reader.getClientRects().length)return;
      reader.focus({preventScroll:true});
      if(reveal&&document.activeElement===reader&&!elementPlacement(reader)?.full)
        reader.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    };
    profile.hidden=!(p?.appearance_managed||portraitImage(p?.portrait));
    if(profile.hidden){
      delete profile.dataset.id;
      name.textContent=agent.textContent=avatar.textContent="";
      paintPortrait(avatar,null);retire();return;
    }
    profile.dataset.id=p.id;
    // Preserve a selected name or exact ID across an identical profile read.
    if(name.textContent!==p.name)name.textContent=p.name;
    const label=p.appearance_managed?(p.appearance_status||(p.portrait?"Agent-managed appearance":"Awaiting reviewed appearance")):"AI agent · "+p.id;
    if(agent.textContent!==label)agent.textContent=label;
    const initials=avatarInitials(p.name);
    if(avatar.textContent!==initials)avatar.textContent=initials;
    paintPortrait(avatar,p.portrait);
    change.hidden=!owner()||!!p.appearance_managed;
    if(change.hidden)retire();
  }
  return {update,show,close:picker.close};
}
