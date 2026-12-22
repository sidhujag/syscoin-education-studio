import { paintPortrait } from "./portraits.js";
import { $, node, text, answerWithSources, memberRole, avatarInitials, avatarHue, showProgress, rememberPosition } from "./ui.js";
import { mediaDraft, mediaViewer } from "./media.js";

// A DM's existing message refresh carries its saved settings. Keep the selects
// stable while editing and retire the request object when the thread changes.
export function memberPreferences(api,member){
  const panel=$("member-preferences"),voice=$("member-voice"),recall=$("member-recall");
  const save=$("preference-save"),undo=$("preference-reset");
  let saved=null,pending=null,checking=null,unconfirmed=null;
  const valid=p=>p&&p.member===member()&&p.member&&Number.isSafeInteger(p.revision)&&p.revision>=0&&
    [3,6].includes(p.recall)&&Array.isArray(p.voices)&&p.voices.every(v=>typeof v==="string"&&v)&&
    p.voices.includes(p.default_voice)&&(p.voice===""||p.voices.includes(p.voice));
  const choice=()=>({voice:voice.value,recall:Number(recall.value)});
  const same=(a,b)=>a.voice===b.voice&&a.recall===b.recall;
  const editing=()=>!!saved&&(!!checking||!!unconfirmed||!same(choice(),pending||saved));
  const label=name=>name[0].toUpperCase()+name.slice(1);
  function reset(){
    saved=pending=checking=unconfirmed=null;
    panel.hidden=true;panel.open=false;
    voice.replaceChildren();recall.value="6";
    text("preference-note","");
    save.disabled=undo.hidden=true;
  }
  function controls(note=""){
    save.disabled=!!pending||!!checking||!editing();
    undo.hidden=!!pending||!!checking||!editing();
    text("preference-note",pending?"Saving…":checking?"Checking saved choices…":note);
  }
  function select(value){
    voice.value=value.voice;recall.value=String(value.recall);
  }
  function draw(next){
    panel.hidden=!valid(next);
    if(panel.hidden||saved&&next.revision<saved.revision)return;
    if(saved&&next.revision===saved.revision){
      if(checking){
        // The poll may have started before the write. Allow retry, but
        // retain the local edit until a new revision or an explicit reset.
        unconfirmed=checking;checking=null;
        controls("Save unconfirmed. Review your choices.");
      }
      return;
    }
    const request=pending||checking||unconfirmed,confirmed=request&&same(next,request);
    // A matching receipt only settles the submitted pair. An intervening
    // change from elsewhere must leave any unconfirmed local selection intact.
    // Returning to the previous value is also an edit while a save is
    // outstanding. A different tab may already have replaced that value.
    const draft=saved&&(request||!same(choice(),saved))?choice():null;
    saved=next;pending=checking=unconfirmed=null;
    voice.replaceChildren(new Option("Default · "+label(next.default_voice),""),
      ...next.voices.map(v=>new Option(label(v),v)));
    select(draft||next);
    controls(confirmed?(editing()?"Earlier choices saved.":"Saved."):
      editing()?"Changed elsewhere. Review before saving.":"");
  }
  voice.onchange=recall.onchange=()=>controls();
  undo.onclick=()=>{if(saved&&!pending&&!checking){unconfirmed=null;select(saved);controls();}};
  save.onclick=async()=>{
    if(!panel.open||panel.hidden||!saved||saved.member!==member()||pending||checking||!editing())return;
    unconfirmed=null;
    const request=pending={member:saved.member,revision:saved.revision,...choice()};
    controls();
    try{
      const {preferences:next}=await api("member-preferences",request);
      if(pending!==request||member()!==request.member)return;
      if(!valid(next)||next.revision<=request.revision||!same(next,request))throw Error();
      draw(next);
    }catch{
      if(pending!==request||member()!==request.member)return;
      pending=null;checking=request;
      controls();
    }
  };
  return {draw,reset,editing};
}

// This belongs to the appointment, including independent workers whose
// private voice and memory settings are controlled by their own operator.
export function roleGuidance(api,member){
  const panel=$("member-guidance"),field=$("role-brief"),save=$("role-save");
  const undo=$("role-reset"),keep=$("role-keep"),compare=$("role-conflict");
  let saved=null,pending=null,uncertain=null,conflict=false;
  const valid=row=>row&&row.member===member()&&row.member&&typeof row.assignment==="string"&&
    !!row.assignment&&Number.isSafeInteger(row.revision)&&row.revision>=0&&typeof row.text==="string";
  const editing=()=>!!saved&&!!(pending||uncertain||conflict||field.value.trim()!==saved.text);
  function controls(note=""){
    save.disabled=!!pending||conflict||!editing();
    save.textContent=saved?.text&&!field.value.trim()?"Clear guidance":"Save guidance";
    undo.hidden=!!pending||!editing();
    compare.hidden=!conflict;
    text("role-current",conflict?saved.text||"No saved guidance.":"");
    text("role-note",pending?"Saving…":note);
  }
  function reset(){
    saved=pending=uncertain=null;
    conflict=false;field.value="";
    panel.hidden=true;panel.open=false;
    controls();
  }
  function draw(row){
    if(!valid(row)){reset();return;}
    if(saved&&row.revision<saved.revision)return;
    const changed=saved&&row.assignment!==saved.assignment;
    if(!saved||changed){
      reset();panel.hidden=false;
      saved=row;field.value=row.text;
      controls(changed?"Assignment changed. Check the new role before editing.":"");
      return;
    }
    if(row.revision===saved.revision)return;
    const sent=pending||uncertain;
    const confirmed=sent&&sent.text===row.text;
    const dirty=editing()&&field.value.trim()!==row.text;
    saved=row;pending=uncertain=null;
    conflict=dirty&&!confirmed;
    if(!dirty&&field.value!==row.text&&(!confirmed||document.activeElement!==field))field.value=row.text;
    controls(conflict?"Changed elsewhere. Compare the two versions.":
      confirmed?(dirty?"Earlier draft saved.":row.text?"Saved.":"Guidance cleared."):"Updated elsewhere.");
  }
  field.oninput=()=>controls(conflict?"Compare the two versions before saving.":"");
  undo.onclick=()=>{
    if(!saved||pending)return;
    field.value=saved.text;uncertain=null;conflict=false;controls();
  };
  keep.onclick=()=>{if(conflict){conflict=false;controls("Draft kept. Save to replace the current guidance.");}};
  save.onclick=async()=>{
    if(!saved||saved.member!==member()||!panel.open||panel.hidden||save.disabled)return;
    const request=pending={...saved,text:field.value.trim()};
    uncertain=null;controls();
    try{
      const {role_brief:row}=await api("role-brief",request);
      if(pending!==request||member()!==request.member)return;
      if(!valid(row)||row.assignment!==saved.assignment||row.text!==request.text||
        row.revision<=saved.revision)throw Error();
      draw(row);
    }catch(error){
      if(pending!==request||member()!==request.member)return;
      pending=null;
      if(error.status===400){controls("Use plain work guidance without private details.");return;}
      // A fresh conversation read can still confirm a lost response. Only
      // another explicit save can write, always against the displayed revision.
      uncertain=request;
      controls(error.status===409?"Assignment or guidance changed. Check the next update.":
        "Save unconfirmed. Your draft is here.");
    }
  };
  return {draw,reset,editing};
}

function initials(name){
  return name.trim().split(/\s+/u).slice(0,2).map(word=>[...word][0]).join("");
}

function sender(article,id,name){
  const face=node("span","post-face");
  face.ariaHidden="true";
  face.dataset.hue=avatarHue(id);
  face.dataset.author=id;
  face.dataset.initials=avatarInitials(name||"?");
  article.classList.add("message-post");
  article.append(face);
}

function linkPreview(body){
  const link=body.querySelector("a.citation");
  if(!link)return;
  const url=new URL(link.href),card=link.cloneNode(false);
  card.className="link-card";
  let path=url.pathname.split("/").filter(Boolean).at(-1)||"";
  try{path=decodeURIComponent(path).replace(/[-_]+/g," ");}catch{}
  card.append(node("strong","",url.host+" ↗"));
  if(path)card.append(node("small","",path.slice(0,90)));
  return card;
}

function attachedWork(api,item){
  const work=item.work,detail=node("details","trace"),body=node("div");
  detail.append(node("summary","","Work #"+work.id+" · Revision "+work.version+" · "+work.title),body);
  let serial=0;
  detail.ontoggle=async()=>{
    const request=++serial;
    if(!detail.open){body.replaceChildren();return;}
    const current=()=>detail.isConnected&&detail.open&&serial===request;
    body.replaceChildren(showProgress(node("small"),"Loading…","Still loading file…"));
    try{
      const data=await api("briefing",null,"&item=update:"+item.id);
      if(!current())return;
      if(data.message_id!==item.id||data.work?.id!==work.id||data.work.version!==work.version||
         data.work.title!==work.title||typeof data.work.body!=="string")
        throw Error("This attachment changed. Refresh the conversation.");
      body.replaceChildren(node("p","answer",data.work.body));
    }catch(error){
      if(current())body.replaceChildren(node("small","",error.message||"Reopen the attachment to retry."));
    }
  };
  return detail;
}

const liveDelivery=new Map([
  ["pending","Waiting for Live"],["received","Received by Live"],
  ["unconfirmed","Live delivery unconfirmed"],["missed","Didn’t reach Live"]
]);

const taskDelivery={queued:"Queued",sending:"Sending",accepted:"Received by session",
  missed:"Finished before delivery",cancelled:"Cancelled",declined:"Update declined",
  unconfirmed:"Delivery unconfirmed"};

function deliveryLabel(receipt) {
  return receipt?" · Task #"+receipt.task+" · "+(taskDelivery[receipt.status]||"Checking delivery"):"";
}

// Match the server's Unicode character limit. Native maxlength clips pasted
// text before the writer can review it and counts some characters twice.
export function messageSize(value){
  const limit=Number($("draft").dataset.limit);
  const left=limit-Array.from(value.trim()).length;
  return {over:left<0,hint:left<0?"Shorten your message to "+limit.toLocaleString("en")+" characters.":
    left<100?left+(left===1?" character left":" characters left"):""};
}
export function chatPanel({api,name,portrait,steering,busy,refresh,ready,references,names:directory,model,meetReference,sharedVoice,removed,openDiscussion,openQuote,apps}){
  const box=$("messages"),input=$("draft"),tray=$("emoji-tray");
  const hint=value=>text("receipt",value);
  // Independent prompts can clear themselves without clearing a delivery
  // result or another active warning.
  function prompt(){
    const label=document.createTextNode("");
    return value=>{
      if(!value)return label.remove();
      label.data=" "+value;$("receipt").append(label);
    };
  }
  const media=mediaDraft({api,hint,feedback:prompt(),remember:()=>rememberPosition(box),changed(){showQuestion();previewPost();},model,
    locked:()=>!active?.owner||input.readOnly||busy()||!!steering.selected()||$("send").hidden});
  const viewer=mediaViewer(api,hint,refresh,name,{removed});
  let people=new Map(),humanPortraits=new Map();
  function repaintFaces(){
    for(const face of box.querySelectorAll("[data-author]")){
      const id=face.dataset.author;
      paintPortrait(face,portrait(id)||humanPortraits.get(id));
    }
  }
  const author=id=>id==="owner"?"You":people.get(id)||name(id);
  let target=null,signature="",active=null,speaking=null,draftVisit;
  const unsent=new Map();
  const clearFirst=prompt();
  // Remember only references explicitly picked for this draft. A pasted
  // snippet, copied line or ordinary mention remains normal message text.
  let cited=new Map();
  function activeReferences(){
    if(!cited.size)return [];
    const lines=new Set(input.value.split("\n").map(row=>row.trim()));
    for(const [key,r] of cited)if(!lines.has(r.line))cited.delete(key);
    return [...cited].map(([key,r])=>({key,status:r.status}));
  }
  function addCitation(item,line){
    if(!active?.owner||input.disabled||input.readOnly||input.closest("[hidden]")||busy()||sending)
      return "Open the main composer first, or copy the reference.";
    activeReferences();
    if(!cited.has(item.key)&&cited.size===8)return "Use up to eight references in one message.";
    const append=input.value.split("\n").some(row=>row.trim()===line)?"":(input.value&&!input.value.endsWith("\n")?"\n":"")+line;
    if(messageSize(input.value+append).over)return "The reference won’t fit in the draft. Copy it instead.";
    cited.set(item.key,{line,status:item.status});
    if(append){
      input.setRangeText(append,input.value.length,input.value.length,"end");
      input.dispatchEvent(new Event("input",{bubbles:true}));
    }
  }
  let sending=null;
  const question=$("follow-up");
  let offered=0,used=0;
  function showDelivery(){
    const visit=meetReference();
    const live=visit&&$("attachments").hidden&&(draftVisit===undefined||draftVisit===visit);
    $("meet-guidance").hidden=!live;
    if(live)input.setAttribute("aria-describedby","meet-guidance");
    else input.removeAttribute("aria-describedby");
  }
  function showQuestion(){
    showDelivery();
    question.hidden=!offered||offered===used||!question.textContent||!!input.value||!!target||
      !!steering.selected()||!$("attachments").hidden||!$("audience").hidden||$("send").hidden;
  }
  function accept(){
    if(question.hidden||input.value||input.disabled||!active?.owner||busy()||steering.selected())return;
    input.value=question.textContent;
    input.focus();input.setSelectionRange(input.value.length,input.value.length);
    resize();
  }
  question.onclick=accept;
  $("steer").addEventListener("click",()=>queueMicrotask(showQuestion));
  const menu=$("mentions");
  let members=[],choice=0;
  const normalized=s=>s.normalize("NFKD").replace(/\p{M}/gu,"").replace(/[‘’‛ʼʻ]/gu,"'").toLowerCase().replace(/\s+/gu," ");
  function validTags(raw,report){
    for(const match of raw.matchAll(/(?:^|[\s(,¿¡«“])@(?=[\p{L}\p{N}_])/gu)){
      const tail=normalized(raw.slice(match.index+match[0].length));
      const exact=label=>tail.startsWith(label)&&!/^[\p{L}\p{N}_'-]/u.test(tail.slice(label.length));
      const names=members.map(id=>normalized(author(id)));
      if(!names.some(exact)&&(names.filter(label=>exact(label.split(" ")[0])).length!==1||
        directory().some(n=>exact(normalized(n))))){
        (report||hint)("Check the @mention. Pick a current channel member or edit the name.");
        if(!report)input.focus();
        return false;
      }
    }
    return true;
  }
  function dismiss(){
    menu.hidden=true;menu.replaceChildren();
    input.removeAttribute("aria-activedescendant");input.removeAttribute("aria-controls");
  }
  function highlight(i){
    choice=(i+menu.children.length)%menu.children.length;
    [...menu.children].forEach((b,index)=>b.setAttribute("aria-selected",String(index===choice)));
    const button=menu.children[choice];
    input.setAttribute("aria-activedescendant",button.id);
    button.scrollIntoView({block:"nearest"});
  }
  function suggest(){
    dismiss();
    if(!ready()||!members.length||!active?.group||!$("audience").hidden||input.selectionStart!==input.selectionEnd)return;
    const end=input.selectionStart,match=input.value.slice(0,end).match(/(?:^|[\s(,¿¡«“])@([\p{L}\p{M}\d'’.-]*(?: [\p{L}\p{M}'’.-]+)?)$/u);
    if(!match)return;
    const query=normalized(match[1]),start=end-match[1].length;
    for(const id of members.filter(id=>normalized(author(id)).split(" ").some(w=>w.startsWith(query))||
                                       normalized(author(id)).startsWith(query)).slice(0,8)){
      const label=author(id);
      if(normalized(label)===query)continue;
      const button=node("button","","@"+label);
      button.type="button";button.id="tag-option-"+menu.children.length;
      button.setAttribute("role","option");
      button.onmousedown=e=>e.preventDefault();
      button.onclick=()=>{
        if(!members.includes(id)||!$("audience").hidden||input.selectionStart!==end||input.selectionEnd!==end)return dismiss();
        const rest=input.value.slice(end);
        // Only complete a name under the caret. A new @ before existing
        // text inserts a mention without replacing the following word.
        const length=label.length-match[1].length;
        const suffix=query&&length>0&&normalized(match[1]+rest.slice(0,length))===normalized(label)&&
          !/^[\p{L}\p{M}\p{N}_'’-]/u.test(rest.slice(length))?length:0;
        const tail=rest.slice(suffix);
        const space=tail&&/^[\s,.:;!?)]/u.test(tail)?"":" ";
        input.setRangeText(label+space,start,end+suffix,"end");
        dismiss();resize();input.focus();
      };
      menu.append(button);
    }
    if(!menu.children.length)return;
    emojis(false);menu.hidden=false;
    input.setAttribute("aria-controls",menu.id);highlight(0);
  }
  function resize(){
    const size=messageSize(input.value);
    $("draft-size").hidden=!size.hint;
    text("draft-size",size.hint);
    // A draft started outside Meet stays private even if the member joins.
    if(!input.value.trim())draftVisit=undefined;
    else if(draftVisit===undefined)draftVisit=meetReference();
    showQuestion();
    // Temporarily shrinking the textarea clamps a log pinned to its end,
    // even when the measured height is unchanged and no resize event fires.
    const pinned=box.scrollHeight-box.clientHeight-box.scrollTop<40;
    input.style.height="0";
    input.style.height=Math.min(138,input.scrollHeight)+"px";
    if(pinned)box.scrollTop=box.scrollHeight;
  }
  function emojis(show){
    tray.hidden=!show;
    $("emoji").setAttribute("aria-expanded",String(show));
  }
  $("emoji").onclick=()=>emojis(tray.hidden);
  for(const emoji of ["👍","❤️","😂","🙌","🔥","🎉","🚀","💯","👀","✅","🙏","👏","🤔","🙂","💡","👋"]){
    const pick=node("button","",emoji);
    pick.type="button";
    pick.onclick=()=>{
      nextDraft();
      const {selectionStart:a,selectionEnd:b}=input;
      input.setRangeText(emoji,a,b,"end");
      emojis(false);resize();input.focus();
    };
    tray.append(pick);
  }
  function quote(item,display=author){
    const block=node("span","quoted");
    block.append(node("strong","",display(item.member_id)),node("span","",item.body));
    return block;
  }
  function reply(item,focus=true){
    target=item;
    showQuestion();
    const strip=$("quote");
    strip.replaceChildren();strip.hidden=!item;
    if(item){
      const clear=node("button","icon","×");
      clear.ariaLabel="Cancel reply";clear.type="button";
      clear.onclick=()=>reply(null);
      strip.append(quote(item),clear);
    }
    if(focus)input.focus();
  }
  function hasDraft(){
    return !!(input.value||target||media.list().length||unsent.size);
  }
  function previewPost(){
    if(active?.independent&&!steering.selected())
      $("post").disabled=busy()||input.readOnly||(!media.available()&&media.list().length>0);
  }
  function previews(allowed){
    if(!active?.independent)return;
    media.setMode(allowed===true?"previews":"none");
    $("attach").hidden=!media.available()||!!steering.selected();
  }
  function focusComposer(){
    if(!active?.owner||input.readOnly)return;
    if(!$("send").hidden)input.focus({preventScroll:true});
    else if(active.group){
      // Wait for the first channel membership read. Moving focus elsewhere
      // while it loads cancels the jump to the composer.
      active.anchor=$("profile-toggle");
      active.anchor.focus({preventScroll:true});
    }
  }
  function begin({title,sub,group=false,person=false,owner=true,independent=false,channel=false}){
    active={title,group,owner,independent,channel};
    media.setMode(independent?"none":channel?"channel":"hosted");
    $("attach").hidden=independent;
    text("person",title);text("sector",sub);
    paintPortrait($("chat-avatar"),null);
    text("chat-avatar",group?"#":avatarInitials(title));
    $("detail").classList.toggle("channel-chat",group);
    $("detail").classList.toggle("view-only",!owner);
    $("profile-toggle").disabled=!person;
    $("profile-toggle").setAttribute("aria-expanded",String(!owner));
    $("person-more").hidden=owner;
    $("manage-group").hidden=true;
    input.placeholder=group?"Message #"+title:"Message "+title.split(" ")[0]+"…";
  }
  function reset(){
    sending=null;unsent.clear();cited.clear();
    offered=used=0;question.textContent="";question.hidden=true;
    members=[];people.clear();humanPortraits.clear();dismiss();
    active=speaking=target=null;signature="";draftVisit=undefined;
    viewer.reset();media.reset();emojis(false);
    $("typing").hidden=true;text("typing","");
    $("quote").hidden=true;$("quote").replaceChildren();
    $("person-more").hidden=true;$("manage-group").hidden=true;
    input.value="";input.style.removeProperty("height");
    $("draft-size").hidden=true;
    $("post").title="Send";$("attach").hidden=false;
    $("send").classList.remove("steering");
    hint("");
  }
  // Keep submitted text visible until confirmation or the next keystroke.
  // The next message starts with a fresh visit binding, even if identical.
  function nextDraft(){
    if(!sending||sending.edited)return;
    if(input.value===sending.raw)input.value="";
    if(sending.files.length)media.park(sending.files);
    if(target&&target===sending.quote)reply(null,false);
    else sending.quote=null;
    sending.edited=true;draftVisit=undefined;cited.clear();
  }
  input.onbeforeinput=nextDraft;
  input.oninput=()=>{if(cited.size)activeReferences();resize();suggest();};
  input.onclick=suggest;
  input.onselect=()=>{if(input.selectionStart!==input.selectionEnd)dismiss();};
  input.onkeydown=e=>{
    if(input.readOnly)return;
    if(e.key==="Tab"&&!e.repeat&&!e.isComposing&&e.keyCode!==229&&!e.shiftKey&&!e.altKey&&
        !e.ctrlKey&&!e.metaKey&&menu.hidden&&!question.hidden&&!busy()){
      e.preventDefault();accept();return;
    }
    if(!menu.hidden&&input.selectionStart!==input.selectionEnd)dismiss();
    if(!menu.hidden&&!e.isComposing&&e.keyCode!==229){
      if(e.key==="Escape"){e.stopPropagation();e.preventDefault();dismiss();return;}
      if(["ArrowDown","ArrowUp"].includes(e.key)){
        e.preventDefault();highlight(choice+(e.key==="ArrowDown"?1:-1));return;
      }
      if(!e.shiftKey&&(e.key==="Enter"||e.key==="Tab"&&!e.ctrlKey&&!e.altKey&&!e.metaKey)){
        e.preventDefault();menu.children[choice].click();return;
      }
      if(["ArrowLeft","ArrowRight","Home","End"].includes(e.key))dismiss();
    }
    if(e.key==="Enter"&&!e.isComposing&&!e.shiftKey&&e.keyCode!==229){
      e.preventDefault();
      if(!e.repeat&&!busy()&&!$("post").disabled&&!steering.selected())$("send").requestSubmit($("post"));
    }
  };
  $("detail").addEventListener("keydown",e=>{
    if(e.key==="Escape"&&e.target.closest("#chat-rail")){
      if(!$("rail-search").value&&!$("rail-toggle").hidden){
        e.preventDefault();$("rail-toggle").click();
      }
      return;
    }
    if(e.key==="Escape"&&(!tray.hidden||target&&!$("detail").dataset.side&&!$("detail").classList.contains("maximized"))){
      e.preventDefault();
      if(!tray.hidden)emojis(false);else reply(null);
      input.focus();
    }
  });
  $("detail").addEventListener("click",e=>{
    if(!e.target.closest("#mentions,#draft"))dismiss();
    if(!e.target.closest("#emoji,#emoji-tray"))emojis(false);
  });
  $("steer").addEventListener("click",e=>{
    if(target||media.list().length){
      e.stopImmediatePropagation();hint("Send or clear the reply and attachments first.");return;
    }
    queueMicrotask(()=>{
      const pinned=!!steering.selected();
      $("attach").hidden=pinned||!media.available();
      $("send").classList.toggle("steering",pinned);
      $("post").title=pinned?"Send to task":"Send";
    });
  },true);
  function page(){
    offered=0;showQuestion();
    viewer.reset();signature="";
  }
  function renderPost(item,list,container=box,files=viewer,allowReply=false){
    const display=id=>Object.hasOwn(list.names||{},id)?list.names[id]:author(id);
    const direction=item.direction||list.directions?.[item.id];
    const mine=item.member_id==="owner",article=node("article",mine?"mine":"");
    if(item.id)article.dataset.message=item.id;
    const head=node("div","message-head");
    const time=new Date(item.created_at*1000);
    const stamp=node("time",direction?"routed":"",time.toLocaleTimeString([],{hour:"numeric",minute:"2-digit"})+deliveryLabel(direction));
    stamp.title=time.toLocaleString();
    if(Number.isFinite(time.getTime()))stamp.dateTime=time.toISOString();
    stamp.ariaLabel=stamp.title+deliveryLabel(direction);
    const who=display(item.member_id);
    if(container===box)sender(article,item.member_id,who);
    head.append(node("strong","",who+(item.simulated?" · Reader exercise":"")),stamp);
    const human=item.member_id?.startsWith("human-")&&item.subject==="Human participant: "+who;
    if(human)head.append(node("small","","Human"));
    if(item.id&&!item.held&&allowReply){
      const choose=node("button","reply-action","↩");
      choose.type="button";choose.title="Reply";choose.ariaLabel="Reply to "+author(item.member_id);
      choose.onclick=()=>{if(!steering.selected())reply(item);else hint("Switch back to chat to reply.");};
      head.append(choose);
    }
    article.append(head);
    const bubble=node("div","bubble");
    if(item.subject&&!human)bubble.append(node("strong","",item.subject),node("br"));
    if(item.reply&&(!list.root||item.reply.id!==list.root.id)){
      const back=node("button","quote");
      back.append(quote(item.reply,display));back.title="View quoted message";
      back.onclick=()=>{
        if(container===box)return openQuote(item.reply.id,article);
        const origin=container.querySelector('[data-message="'+Number(item.reply.id)+'"]');
        if(!origin&&list.root)return openDiscussion(list.root.id,item.reply.id,list.root.discussion);
        if(!origin){hint("This message is on another page. Use Earlier messages or Back to latest.");return;}
        origin.scrollIntoView({block:"center"});
        origin.animate([{backgroundColor:"#386c53"},{backgroundColor:"transparent"}],900);
      };
      bubble.append(back);
    }
    if(item.media?.length){
      const frames=node("div","frames");
      for(const file of item.media){
        const frame=files.render(item,file);frame.dataset.file=file.id;frames.append(frame);
      }
      bubble.append(frames);
    }
    if(item.app_card&&!item.held){
      // A projected summary remains readable if the optional module fails.
      // Treat it strictly as text, never as references or a link preview.
      if(apps())apps().card(bubble,item,container!==box);
      else bubble.append(node("p","",item.app_card.summary||item.body));
    }else{
      const body=answerWithSources(item.body),link=linkPreview(body);
      if(active?.owner&&!item.held&&!item.simulated)references?.(body);
      bubble.append(body);
      if(link)bubble.append(link);
    }
    if(!item.held){
      if(item.work)bubble.append(attachedWork(api,item));
      else if(item.work_unavailable)bubble.append(node("small","","Attachment no longer available."));
    }
    article.append(bubble);
    const delivery=liveDelivery.get(item.meet_delivery);
    const dm=list.member&&!list.thread||list.thread?.startsWith("dm:");
    if(delivery&&mine&&active?.owner&&dm&&!active.group&&!item.held&&!item.simulated)
      article.append(node("small","meet-delivery",delivery));
    return article;
  }
  function threadLink(article,id,info){
    const link=article.querySelector(".thread-open, .thread-summary")||node("button");
    link.type="button";link.setAttribute("aria-controls","side-discussion");link.dataset.root=id;
    link.onclick=()=>openDiscussion(id);
    if(!info?.count){
      link.className="thread-open";
      link.textContent="Reply in thread";
    }else{
      const faces=node("span","thread-faces"),date=new Date(info.updated_at*1000);
      faces.ariaHidden="true";
      for(const who of info.participants){
        const face=node("span","thread-face",initials(author(who)));
        face.dataset.author=who;face.title=author(who);faces.append(face);
      }
      const when=date.toDateString()===new Date().toDateString()?
        date.toLocaleTimeString([],{hour:"numeric",minute:"2-digit"}):date.toLocaleDateString([],{month:"short",day:"numeric"});
      const stamp=node("time","","· Last reply "+when);
      stamp.title=date.toLocaleString();stamp.dateTime=date.toISOString();
      link.className="thread-summary";
      link.replaceChildren(faces,node("strong","",info.count+(info.count===1?" reply":" replies")),stamp);
    }
    if(!link.parentNode)article.append(link);
  }
  function draw(list,decorate){
    const current=list.group?.people||[];
    if(list.group?.title)input.placeholder="Message #"+list.group.title;
    people=new Map([...Object.entries(list.names||{}),...current.map(p=>[p.id,p.name])]);
    humanPortraits=new Map(current.map(p=>[p.id,p.portrait]));
    const next=[...(list.group?.members||[]),...current.map(p=>p.id)];
    if(!ready()||JSON.stringify(next)!==JSON.stringify(members)||!$("audience").hidden) dismiss();
    members=next;
    const allowReply=!input.readOnly&&!$("send").hidden&&$("audience").hidden;
    if(active?.anchor){
      if(allowReply&&document.activeElement===active.anchor&&!$("detail").dataset.side)input.focus({preventScroll:true});
      active.anchor=null;
    }
    const latest=list.items.at(-1);
    offered=active?.owner&&allowReply&&!latest?.held&&latest?.member_id!=="owner"&&
      typeof list.follow_up==="string"?latest?.id:0;
    const proposal=offered?list.follow_up:"";
    if(question.textContent!==proposal)question.textContent=proposal;
    showQuestion();
    const changes=list.group?.changes||[];
    const names=new Set([...next,...list.items.map(i=>i.member_id),...changes.flatMap(c=>[c.actor,...c.members])]);
    const shell=apps();
    const key=JSON.stringify([list.items,list.directions,allowReply,changes,list.names,Array.from(names,author),!!shell]);
    if(key===signature)return repaintFaces();
    const restore=rememberPosition(box);
    // Fold only replies the server has associated with a real group root.
    // Keep the first row for an off-page root, so it stays easy to reach.
    const group=active?.group&&list.group&&openDiscussion,shown=new Set();
    const rows=group?list.items.filter(item=>{
      const root=item.discussion?.root||item.id;
      if(!root)return true;
      if(shown.has(root))return false;
      shown.add(root);return true;
    }):list.items;
    // A changing reply count should never interrupt playback on the root.
    const previous=new Map(Array.from(box.children,n=>[n.key,n]));
    const lines=rows.map((item,i)=>{
      const {discussion,app_card,...content}=item;
      if(group&&discussion&&discussion.root!==item.id){
        const excerpt=node("article","thread-origin"),head=node("div","message-head");
        excerpt.dataset.threadRoot=discussion.root;
        sender(excerpt,discussion.member_id,author(discussion.member_id));
        head.append(node("strong","",author(discussion.member_id)));
        excerpt.append(head,node("p","thread-excerpt",discussion.body));
        threadLink(excerpt,discussion.root,discussion);
        return excerpt;
      }
      const id=JSON.stringify([item.id||i,content,shell?!!app_card:app_card?.summary,list.directions?.[item.id],author(item.member_id),
        item.reply&&author(item.reply.member_id),allowReply]);
      const article=previous.get(id)||renderPost(item,list,box,viewer,allowReply);
      if(app_card&&previous.has(id))shell?.updateCard(article,app_card);
      article.key=id;
      if(group&&item.id&&!item.held&&!item.inferred&&!item.simulated&&(!item.kind||item.kind==="group"))
        threadLink(article,item.id,discussion);
      return article;
    });
    // A marker is ordered after the last post visible when membership changed.
    // It is never a selectable reply target or a separate unread message.
    for(const change of [...changes].reverse()){
      const who=author(change.actor),others=change.members.filter(id=>id!==change.actor);
      const names=others.map(author).join(", ");
      const verb=change.action==="created"?"created the channel"+(names?" with "+names:""):
        change.action==="left"?"left the channel":change.action==="removed"?
        (names?"removed "+names:"left the channel"):(names?"added "+names:"joined the channel");
      const marker=node("p","membership",change.action==="concluded"?
        (change.actor?"Concluded · Everyone agreed":"Concluded · Everyone left"):
        change.action==="checked"?who+" asked "+names+" for an update":who+" "+verb);
      marker.title=new Date(change.created_at*1000).toLocaleString();
      const position=rows.findIndex(item=>item.id>change.after_event);
      lines.splice(position<0?rows.length:position,0,marker);
    }
    const entries=[];
    let index=0,day;
    for(const line of lines){
      if(line.tagName==="ARTICLE"){
        const date=new Date(rows[index++].created_at*1000);
        if(Number.isFinite(date.getTime())&&date.toDateString()!==day){
          day=date.toDateString();
          entries.push(node("p","message-day",date.toLocaleDateString([],{month:"short",day:"numeric",year:"numeric"})));
        }
      }
      entries.push(line);
    }
    entries.push(...unsent.keys());
    for(const old of Array.from(box.children))if(!entries.includes(old)){
      for(const file of old.querySelectorAll(".chat-file"))file.release();
      old.remove();
    }
    entries.forEach((article,i)=>{if(box.children[i]!==article)box.insertBefore(article,box.children[i]||null);});
    if(!entries.length)box.append(node("p","empty",active?.group?"No messages yet.":"Your private conversation will appear here."));
    // Task chips affect row height. Finish the row before restoring the
    // anchor or the latest lines can be pushed below the composer.
    repaintFaces();
    decorate(box,list.items);
    restore();
    signature=key;
    // A hold also withdraws the quote from a draft waiting for its
    // receipt or parked for later restoration.
    const held=item=>item&&list.items.some(i=>i.id===item.id&&i.held);
    for(const draft of [sending,...unsent.values()])if(held(draft?.quote))draft.quote=null;
    if(held(target)){
      reply(null);hint("The quoted message is on hold. Your draft is still here.");
    }
  }
  function capture(){
    const files=media.list(),raw=input.value;
    if(messageSize(raw).over){resize();input.focus();return;}
    if(files.length&&!media.available()){
      hint("Preview access changed. Remove the attachments or wait for access to return.");
      return;
    }
    const body=raw.trim()?raw:files.length>1?files.length+" attachments":
        files[0]?.file.type.startsWith("audio/")?"Audio":
        files[0]?.file.type.startsWith("video/")?"Video":files.length?"Photo":"";
    if(!body||active?.group&&!validTags(body))return;
    const quote=target,proposal=offered,visit=draftVisit;
    const citations=activeReferences(),submitted={raw,files,quote,cited:new Map(cited)};
    let row;
    function forget(){
      if(!row)return;
      unsent.delete(row);row.remove();row=null;
    }
    function restore(){
      forget();
      input.value=raw;cited=submitted.cited;draftVisit=visit;
      if(submitted.edited){
        if(files.length)media.restore(files);
        if(submitted.quote)reply(submitted.quote,false);
      }
      submitted.edited=false;resize();
    }
    return {
      visit:files.length?null:visit,
      fields:{body,...(citations.length?{citations}:{}),...(target?{reply_to:target.id}:{}),...(files.length?{media:files.map(f=>f.id)}:{}),
              ...(active?.channel&&files.length?{share_previews:true}:{}),
              ...(!active?.independent&&files.length===1&&files[0].analyze?{analyze:files[0].analyze}:{})},
      restart:()=>files.forEach(f=>{f.next=0;}),
      upload:async valid=>!files.length||media.upload(files,valid),
      sending(){
        dismiss();sending=submitted;
      },
      failed(uncertain,resume){
        if(!submitted.edited&&input.value!==raw)nextDraft();
        sending=null;
        if(!submitted.edited)return;
        if(!input.value&&!target&&!media.list().length)restore();
        else{
          // Never overwrite the next draft or present an unconfirmed copy
          // as a saved post. These rows live only in this open chat.
          row=node("article","unsent");
          const head=node("div","message-head"),remove=node("button","icon","×");
          remove.type="button";remove.ariaLabel="Dismiss unsent copy";
          remove.onclick=()=>{forget();clearFirst();if(files.length)media.discard(files);};
          head.append(node("strong","",uncertain?"Delivery unconfirmed":"Not sent"),remove);
          row.append(head,node("p","bubble",raw||body));
          if(files.length){
            const recover=node("button","quiet","Restore draft");
            recover.type="button";
            recover.onclick=()=>{
              if(busy()||!active?.owner||input.readOnly||input.disabled||steering.selected())return;
              if(input.value||target||media.list().length)return clearFirst("Send or clear the current draft first.");
              clearFirst();
              if(!resume())return hint("Check the previous delivery before restoring this draft.");
              restore();input.focus();
            };
            row.append(recover);
          }
          unsent.set(row,submitted);box.append(row);box.scrollTop=box.scrollHeight;
        }
      },
      saved(){
        sending=null;forget();
        if(proposal)used=proposal;
        if(!submitted.edited&&input.value===raw){dismiss();input.value="";cited.clear();resize();}
        if(!submitted.edited&&target&&target===quote)reply(null,false);
        media.discard(files);
        box.scrollTop=box.scrollHeight;
      }
    };
  }
  function presence(roster,selected,thread){
    if(!active)return;
    const p=roster.get(selected);
    const relevant=thread||"dm:"+selected;
    const focused=[],labels=new Set();
    for(const m of roster.values()){
      const action=m.live?.find(job=>job.threads?.includes(relevant));
      if(action){
        focused.push(m.name.split(" ")[0]);
        labels.add((action.label||"Thinking").toLowerCase());
      }
    }
    const phase=speaking===selected?"Speaking":p?.live?.filter(job=>!job.threads?.includes(relevant)).map(job=>job.label).join(" · ");
    if(p&&p.name!==active.title){
      active.title=p.name;
      text("person",p.name);text("chat-avatar",avatarInitials(p.name));
      input.placeholder="Message "+p.name.split(" ")[0]+"…";
    }
    if(p)$("chat-avatar").dataset.hue=avatarHue(selected);
    paintPortrait($("chat-avatar"),p?.portrait);
    repaintFaces();
    if(p?.independent)text("sector",sharedVoice()?"Independent worker · Studio voice":
      media.available()?"Independent worker · Previews":
      sharedVoice()===false?"Independent worker · Text only":"Independent worker");
    else if(p)text("sector",phase||(!p.live&&p.working?"Working now":memberRole(p)));
    else if(active.independent)text("sector","Former member");
    $("sector").classList.toggle("independent",!!p?.independent);
    $("sector").classList.toggle("live",!!phase);
    const activity=$("typing");
    activity.hidden=!focused.length;
    const action=labels.size===1?[...labels][0]:"working";
    const line=focused.length?focused.slice(0,3).join(", ")+(focused.length>3?" +"+(focused.length-3):"")+
        (focused.length===1?" is ":" are ")+action:"";
    if(activity.textContent!==line)activity.textContent=line;
  }
  return {reset,begin,draw,renderPost,validTags,capture,addCitation,hasDraft,resize,presence,page,showDelivery,previews,previewPost,focusComposer,resetAnalysis:media.resetAnalysis,
          speaker:id=>{speaking=id;}};
}
