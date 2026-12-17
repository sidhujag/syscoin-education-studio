import { $, node, text, answerWithSources } from "./ui.js";
import { deliveryLabel } from "./work.js";
import { mediaDraft, mediaViewer } from "./media.js";

function initials(name){
  return name.trim().split(/\s+/u).slice(0,2).map(word=>[...word][0]).join("");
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

export function chatPanel({api,name,steering,busy,refresh}){
  const box=$("messages"),input=$("draft"),tray=$("emoji-tray");
  const hint=value=>text("receipt",value);
  const media=mediaDraft({api,hint,locked:()=>!!steering.selected()||$("send").hidden});
  const viewer=mediaViewer(api,hint,refresh);
  const author=id=>id==="owner"?"You":name(id);
  let target=null,signature="",active=null,speaking=null;
  function resize(){
    input.style.height="0";
    input.style.height=Math.min(138,input.scrollHeight)+"px";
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
      const {selectionStart:a,selectionEnd:b}=input;
      if(input.value.length+emoji.length+a-b<=input.maxLength)input.setRangeText(emoji,a,b,"end");
      emojis(false);resize();input.focus();
    };
    tray.append(pick);
  }
  function quote(item){
    const block=node("span","quoted");
    block.append(node("strong","",author(item.member_id)),node("span","",item.body));
    return block;
  }
  function reply(item){
    target=item;
    const strip=$("quote");
    strip.replaceChildren();strip.hidden=!item;
    if(item){
      const clear=node("button","icon","×");
      clear.ariaLabel="Cancel reply";clear.type="button";
      clear.onclick=()=>reply(null);
      strip.append(quote(item),clear);
    }
    input.focus();
  }
  function hasDraft(){
    return !!(input.value||target||media.list().length);
  }
  function begin({title,sub,group=false,person=false,owner=true}){
    active={title,sub,group,person,owner};
    text("person",title);text("sector",sub);
    text("chat-avatar",group?"#":initials(title));
    $("detail").classList.toggle("view-only",!owner);
    $("profile-toggle").disabled=!person;
    $("profile-toggle").setAttribute("aria-expanded",String(!owner));
    $("person-more").hidden=owner;
    $("manage-group").hidden=true;
    input.placeholder=group?"Message group…":"Message "+title.split(" ")[0]+"…";
  }
  $("profile-toggle").onclick=()=>{
    const expanded=$("person-more").hidden;
    $("profile-toggle").setAttribute("aria-expanded",String(expanded));
    $("person-more").hidden=!expanded;
  };
  function reset(){
    active=speaking=target=null;signature="";
    viewer.reset();media.reset();emojis(false);
    $("typing").hidden=true;text("typing","");
    $("quote").hidden=true;$("quote").replaceChildren();
    $("person-more").hidden=true;$("manage-group").hidden=true;
    input.value="";input.style.removeProperty("height");
    $("post").title="Send";$("attach").hidden=false;
    $("send").classList.remove("steering");
    hint("");
  }
  input.oninput=resize;
  input.onkeydown=e=>{
    if(e.key==="Enter"&&!e.isComposing&&!e.shiftKey&&e.keyCode!==229){
      e.preventDefault();
      if(!e.repeat&&!busy()&&!$("post").disabled&&!steering.selected())$("send").requestSubmit($("post"));
    }
  };
  $("detail").addEventListener("keydown",e=>{
    if(e.key==="Escape"&&(!tray.hidden||target)){
      e.preventDefault();
      if(!tray.hidden)emojis(false);else reply(null);
      input.focus();
    }
  });
  $("detail").addEventListener("click",e=>{
    if(!e.target.closest("#emoji,#emoji-tray"))emojis(false);
  });
  $("steer").addEventListener("click",e=>{
    if(target||media.list().length){
      e.stopImmediatePropagation();hint("Send or clear the reply and attachments first.");return;
    }
    queueMicrotask(()=>{
      const pinned=!!steering.selected();
      $("attach").hidden=pinned;
      $("send").classList.toggle("steering",pinned);
      $("post").title=pinned?"Send to task":"Send";
    });
  },true);
  function page(){
    viewer.reset();signature="";
  }
  function draw(list){
    const allowReply=!$("send").hidden&&$("audience").hidden;
    const key=JSON.stringify([list.items,list.directions,allowReply]);
    if(key===signature)return;
    const atEnd=box.scrollHeight-box.scrollTop-box.clientHeight<40;
    const top=box.scrollTop;
    // Reuse unchanged articles so a playing clip survives polling and new replies.
    const previous=new Map(Array.from(box.children,n=>[n.key,n]));
    const entries=list.items.map((item,i)=>{
      const direction=item.direction||list.directions?.[item.id];
      const id=JSON.stringify([item.id||i,item,direction,author(item.member_id),allowReply]);
      if(previous.has(id))return previous.get(id);
      const mine=item.member_id==="owner",article=node("article",mine?"mine":"");
      article.key=id;
      if(item.id)article.dataset.message=item.id;
      const head=node("div","message-head");
      const time=new Date(item.created_at*1000);
      const stamp=node("time","",time.toLocaleTimeString([],{hour:"numeric",minute:"2-digit"})+deliveryLabel(direction));
      stamp.title=time.toLocaleString();
      head.append(node("strong","",author(item.member_id)),stamp);
      if(item.id&&!item.held&&allowReply){
        const choose=node("button","reply-action","↩");
        choose.type="button";choose.title="Reply";choose.ariaLabel="Reply to "+author(item.member_id);
        choose.onclick=()=>{if(!steering.selected())reply(item);else hint("Switch back to chat to reply.");};
        head.append(choose);
      }
      article.append(head);
      const bubble=node("div","bubble");
      if(item.reply){
        const back=node("button","quote");
        back.append(quote(item.reply));back.title="View quoted message";
        back.onclick=()=>{
          const origin=box.querySelector('[data-message="'+Number(item.reply.id)+'"]');
          if(!origin){hint("This message is on another page. Use Earlier messages or Back to latest.");return;}
          origin.scrollIntoView({block:"center"});
          origin.animate([{backgroundColor:"#386c53"},{backgroundColor:"transparent"}],900);
        };
        bubble.append(back);
      }
      if(item.media?.length){
        const frames=node("div","frames");
        frames.append(...item.media.map(file=>viewer.render(item,file)));
        bubble.append(frames);
      }
      const body=answerWithSources(item.body),link=linkPreview(body);
      bubble.append(body);
      if(link)bubble.append(link);
      article.append(bubble);
      return article;
    });
    for(const old of previous.values())if(!entries.includes(old)){
      for(const file of old.querySelectorAll(".chat-file"))file.release();
      old.remove();
    }
    entries.forEach((article,i)=>{if(box.children[i]!==article)box.insertBefore(article,box.children[i]||null);});
    if(!entries.length)box.append(node("p","empty",active?.group?"No messages yet.":"Your private conversation will appear here."));
    box.scrollTop=atEnd?box.scrollHeight:top;
    signature=key;
    if(target&&list.items.some(i=>i.id===target.id&&i.held)){
      reply(null);hint("The quoted message is on hold. Your draft is still here.");
    }
  }
  function capture(){
    const files=media.list(),raw=input.value;
    const body=raw.trim()?raw:files.length>1?files.length+" attachments":
        files[0]?.file.type.startsWith("video/")?"Video":files.length?"Photo":"";
    if(!body)return;
    const quote=target;
    return {
      fields:{body,...(target?{reply_to:target.id}:{}),...(files.length?{media:files.map(f=>f.id)}:{})},
      restart:()=>files.forEach(f=>{f.next=0;}),
      upload:async valid=>!files.length||media.upload(files,valid),
      saved(){
        if(input.value===raw){input.value="";resize();}
        if(target&&target===quote)reply(null);
        media.discard(files);
      }
    };
  }
  function presence(roster,selected,thread){
    if(!active)return;
    const p=roster.get(selected);
    const relevant=thread||"dm:"+selected;
    const focused=[];
    for(const m of roster.values()){
      const action=m.live?.find(job=>job.threads?.includes(relevant));
      if(action)focused.push(m.name.split(" ")[0]);
    }
    const phase=speaking===selected?"Speaking":p?.live?.filter(job=>!job.threads?.includes(relevant)).map(job=>job.label).join(" · ");
    if(p)text("sector",phase||(!p.live&&p.working?"Working now":active.sub));
    $("sector").classList.toggle("live",!!phase);
    const activity=$("typing");
    activity.hidden=!focused.length;
    const line=focused.length?focused.slice(0,3).join(", ")+(focused.length>3?" +"+(focused.length-3):"")+
        (focused.length===1?" is thinking":" are thinking"):"";
    if(activity.textContent!==line)activity.textContent=line;
  }
  return {reset,begin,draw,capture,hasDraft,resize,presence,page,
          speaker:id=>{speaking=id;}};
}
