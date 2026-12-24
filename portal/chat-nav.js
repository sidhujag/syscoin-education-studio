import { paintPortrait } from "./portraits.js";
import { $, node, text, showProgress, memberRole, avatarInitials, avatarHue, rememberPosition } from "./ui.js";
import { knowledge } from "./knowledge.js";

// A navigation read carries titles and recent member IDs. Opening the list
// never reads a conversation or advances a message receipt.
export function chatNavigation({api,allowed,roster,thread,tools,addCitation,choose,create,close,history,seen,team,switchReason,createReason}){
  const modal=$("detail"),rail=$("chat-rail"),toggle=$("rail-toggle"),start=$("rail-start");
  const query=$("rail-search"),scroller=$("rail-scroll"),phone=matchMedia("(max-width: 859px)");
  const exit=$("rail-close"),listHead=$("rail-title").parentElement,boardHead=$("rail-back").parentElement;
  let request,timer,loaded=0,limit=40,stack=[],page,signature="",counts=new Map();
  let hidden=false,showList=false,restore,expanded=false;
  const sections=rail.querySelectorAll(".rail-label h3 button"),more=$("rail-expand");
  function expand(button,open){
    $(button.getAttribute("aria-controls")).hidden=!open;
    button.setAttribute("aria-expanded",String(open));
  }
  for(const button of sections)button.onclick=()=>expand(button,button.getAttribute("aria-expanded")!=="true");
  more.onclick=()=>{
    expanded=!expanded;draw();
    if(!expanded){
      $("rail-channels").querySelector("[aria-current]")?.scrollIntoView({block:"nearest"});
      more.scrollIntoView({block:"nearest"});
    }
  };
  const current=()=>modal.open&&allowed();
  const library=knowledge({api,allowed,thread,addCitation,
    dock:done=>current()&&!!thread()&&!phone.matches&&tools.dockKnowledge(done),
    dismiss:()=>tools.closeKnowledge(),
    task:(key,back)=>tools.openTask(key,back),
    showChat(){if(current()&&phone.matches&&showList)toggleList(false);}
  });
  const fold=s=>s.normalize("NFKD").replace(/\p{M}/gu,"").toLowerCase();
  function visible(){
    return current()&&!rail.hidden;
  }
  // Keep only the check that caused this warning. Settling a send or a
  // call can update the reason, but must never repeat a navigation action.
  let warning;
  function blocked(check){
    const reason=check?.()||"";
    warning=reason?check:null;
    if($("rail-notice").textContent!==reason)text("rail-notice",reason);
    return !!reason;
  }
  function recheck(){
    if(warning)blocked(warning);
  }
  function labelExit(button,resume=false){
    const tab=document.querySelector("[data-view][aria-current=page]");
    const label=resume?"Resume chat":tab?"Back to "+tab.firstChild.textContent.trim():"Close chats";
    if(button.title===label)return;
    button.title=button.ariaLabel=label;
    button.firstElementChild.textContent=label;
    if(button===exit)button.querySelector("path").setAttribute("d",resume?"m9 5 7 7-7 7":"M6 6l12 12M18 6 6 18");
  }
  function layout(){
    const ready=current(),chat=!!thread(),narrow=phone.matches;
    if(ready)recheck();
    const open=ready&&(narrow?showList:!chat||!hidden);
    const moveFocus=ready&&chat&&!open&&rail.contains(document.activeElement);
    rail.hidden=!open;
    toggle.hidden=!ready||!chat;
    start.hidden=!ready||chat;
    modal.classList.toggle("with-rail",open);
    modal.classList.toggle("rail-only",open&&narrow);
    modal.classList.toggle("board-only",!start.hidden);
    modal.setAttribute("aria-labelledby",!chat||open&&narrow?"rail-title":"person");
    toggle.setAttribute("aria-expanded",String(open));
    toggle.title=toggle.ariaLabel=narrow?"Back to Chats":open?"Hide chats":"Open chats";
    // One exit for the overview. A phone list over a live conversation
    // returns to its existing composer without closing the dialog.
    const head=narrow&&open?listHead:boardHead;
    if(exit.parentElement!==head)head.append(exit);
    labelExit(exit,chat&&narrow&&open);
    $("rail-back").hidden=!narrow;
    // A hidden contact can keep focus for one frame. A quick Escape
    // belongs to the conversation that has just opened.
    if(moveFocus)toggle.focus({preventScroll:true});
    if(!start.hidden&&(!open||!narrow))tools.board();
    if(open&&(!page||Date.now()-loaded>12000)&&!request)load();
  }
  function toggleList(value,keyboard=false){
    const log=$("messages");
    if(log.clientHeight)restore=rememberPosition(log);
    showList=value;hidden=!value;
    layout();draw();
    if(log.clientHeight&&restore){restore();restore=null;}
    if(value){
      // A tap should reveal the available chats without a software keyboard.
      const touch=phone.matches&&!keyboard&&matchMedia("(pointer:coarse)").matches;
      (touch?$("rail-close"):query).focus({preventScroll:true});
    }else if(thread()){
      toggle.focus({preventScroll:true});
      seen();
    }
  }
  function button(row,person){
    const b=node("button","rail-link");
    b.type="button";b.dataset.thread=row.thread;
    if(person){
      const mark=node("span","rail-face",avatarInitials(person.name));
      mark.ariaHidden="true";
      mark.dataset.hue=avatarHue(person.id);
      b.dataset.sector=person.sector;
      b.append(paintPortrait(mark,person.portrait));b.title=person.name+" · "+memberRole(person);
    }else{
      const ns="http://www.w3.org/2000/svg",mark=document.createElementNS(ns,"svg");
      mark.setAttribute("viewBox","0 0 24 24");mark.setAttribute("aria-hidden","true");
      mark.setAttribute("width","19");mark.setAttribute("height","19");
      const hash=document.createElementNS(ns,"path");
      hash.setAttribute("d","M10 3 6 21M18 3l-4 18M3 9h18M2 15h18");
      mark.append(hash);
      b.append(mark);b.title=row.title;
    }
    b.append(node("span","rail-name",row.title));
    const unread=counts.get(row.thread);
    if(unread)b.append(node("span","count",unread>99?"99+":unread));
    b.onclick=event=>{
      if(!current()||!b.isConnected)return;
      if(thread()===row.thread){blocked(null);if(phone.matches)toggleList(false);return;}
      if(!blocked(switchReason))choose(row,event.detail===0);
    };
    return b;
  }
  function highlight(){
    for(const b of rail.querySelectorAll("[data-thread]")){
      if(thread()===b.dataset.thread)b.setAttribute("aria-current","true");
      else b.removeAttribute("aria-current");
    }
    $("rail-tasks").classList.toggle("current",!thread()&&!phone.matches);
  }
  function draw(){
    if(!visible())return;
    const people=roster(),order=new Set([...(page?.recent||[]),...people.keys()]);
    const term=fold(query.value.trim());
    const contacts=Array.from(order,id=>people.get(id)).filter(p=>p&&(!term||fold(p.name+" "+memberRole(p)).includes(term)));
    const list=contacts.slice(0,limit);
    const next=JSON.stringify([page,term,expanded,thread(),list.map(p=>[p.id,p.name,p.role,p.sector,p.portrait]),contacts.length,[...counts]]);
    if(next===signature){highlight();return;}
    signature=next;
    const items=Array.from(rail.querySelectorAll("[data-thread]"));
    const focus=document.activeElement?.dataset?.thread;
    const top=scroller.getBoundingClientRect().top;
    const anchor=scroller.scrollTop&&items.find(b=>b.getBoundingClientRect().bottom>top);
    const y=anchor&&anchor.getBoundingClientRect().top;
    const rooms=page?.channels||[];
    const recent=rooms.filter((c,i)=>i<6||thread()==="group:"+c.id);
    const extra=rooms.length-recent.length;
    more.hidden=!extra||!!term;
    more.setAttribute("aria-expanded",String(expanded));
    more.textContent=expanded?"Show fewer channels":"Show "+extra+" more";
    const channels=(more.hidden||expanded?rooms:recent).map(c=>button({thread:"group:"+c.id,title:c.title}));
    $("rail-channels").replaceChildren(...(channels.length?channels:
      [page?node("p","rail-empty",term?"No matching channels":"No channels yet"):
        showProgress(node("p","rail-empty"),"Loading…","Still loading channels…")]));
    $("rail-more").hidden=!page?.before||(!more.hidden&&!expanded);
    $("rail-newer").hidden=!stack.length;
    $("rail-contacts").hidden=contacts.length<=limit;
    $("rail-dms").replaceChildren(...(list.length?list.map(p=>button({thread:"dm:"+p.id,title:p.name},p)):
      [node("p","rail-empty","No matching people")]));
    highlight();
    for(const b of rail.querySelectorAll("[data-thread]")){
      if(focus===b.dataset.thread)b.focus({preventScroll:true});
      if(anchor&&anchor.dataset.thread===b.dataset.thread)scroller.scrollTop+=b.getBoundingClientRect().top-y;
    }
  }
  async function load(next=stack){
    if(!visible())return;
    clearTimeout(timer);
    request?.abort();
    const op=request=new AbortController();
    const params=new URLSearchParams(),term=query.value.trim();
    if(term)params.set("search",term);
    if(next.length)params.set("before",next.at(-1));
    $("rail-retry").hidden=true;
    $("rail-channels").setAttribute("aria-busy","true");
    try{
      const result=await api("conversations",null,params.size?"&"+params:"",false,op.signal);
      if(!current()||op!==request)return;
      if(next!==stack){scroller.scrollTop=0;expanded=true;}
      stack=next;page=result;loaded=Date.now();draw();
    }catch(e){
      if(op!==request||!current())return;
      $("rail-retry").hidden=false;
      if(!page)$("rail-channels").replaceChildren(node("p","rail-empty","Channels unavailable"));
    }finally{
      if(request===op){
        request=null;
        $("rail-channels").removeAttribute("aria-busy");
      }
    }
  }
  function resetSearch(){
    clearTimeout(timer);
    request?.abort();request=null;
    stack=[];page=null;limit=40;signature="";loaded=0;expanded=false;
    for(const button of sections)expand(button,true);
    scroller.scrollTop=0;
  }
  query.oninput=()=>{
    resetSearch();draw();
    timer=setTimeout(()=>load(),150);
  };
  $("rail-more").onclick=()=>{if(page?.before)load([...stack,page.before]);};
  $("rail-newer").onclick=()=>load(stack.slice(0,-1));
  $("rail-contacts").onclick=()=>{limit+=40;draw();};
  $("rail-retry").onclick=()=>load();
  $("rail-home").onclick=()=>{if(current()&&!blocked(switchReason))team();};
  const shortcut=$("rail-shortcut"),key=/Mac|iPhone|iPad/.test(navigator.platform)?"⌘ K":"Ctrl K";
  shortcut.firstElementChild.textContent=key;
  shortcut.title="Search Knowledge ("+key+")";
  shortcut.onclick=()=>{if(current())library.find();};
  $("rail-inbox").onclick=()=>{if(current())$("open-inbox").click();};
  $("rail-history").onclick=()=>{if(current()&&!blocked(switchReason))history();};
  $("rail-new").onclick=()=>{if(current()&&!blocked(createReason))create();};
  $("rail-tasks").onclick=()=>{
    if(!current())return;
    if(phone.matches)toggleList(false);
    if(thread())tools.tasks();
    else if(!phone.matches)tools.board(true);
  };
  exit.onclick=()=>thread()?toggleList(false):close();
  $("rail-back").onclick=e=>toggleList(true,!e.detail);
  toggle.onclick=e=>toggleList(rail.hidden,!e.detail);
  phone.addEventListener("change",()=>{
    if(!current())return;
    if(phone.matches)library.undock();
    showList=!thread();layout();draw();
  });
  $("show-chats").onclick=()=>{
    if(!allowed()||modal.open)return;
    showList=true;hidden=false;
    modal.classList.remove("view-only");
    modal.setAttribute("aria-labelledby","rail-title");
    modal.showModal();layout();draw();
    if(!phone.matches)query.focus({preventScroll:true});
  };
  function clear(){
    library.clear();
    if(!thread()&&modal.open&&!start.hidden)modal.close();
    resetSearch();
    restore=null;showList=hidden=false;
    query.value="";
    tools.clearBoard();
    text("rail-channels","");text("rail-dms","");blocked(null);
    more.hidden=true;more.textContent="";
    modal.classList.remove("with-rail","rail-only","board-only");
    rail.hidden=start.hidden=toggle.hidden=true;
    modal.setAttribute("aria-labelledby","person");
  }
  return {
    clear,recheck,reference:library.reference,
    begin(fresh=false){
      labelExit($("close"));
      if(!allowed())return clear();
      library.chatChanged();
      showList=false;restore=null;
      tools.clearBoard();blocked(null);
      if(fresh||(!page&&!request))resetSearch();
      if(fresh)query.value="";
      layout();draw();
    },
    unread(total,rows){
      counts=new Map(rows.map(row=>[row.thread,row.count]));
      for(const id of ["chat-count","rail-count"]){$(id).hidden=!total;text(id,total>99?"99+":total||"");}
      draw();
    },
    update(){
      $("show-chats").hidden=$("open-knowledge").hidden=!allowed();
      if(!allowed())return clear();
      if(!modal.open)return;
      layout();draw();
    },
    back(){
      if(library.back())return true;
      if(!current()||!phone.matches)return false;
      if((!thread()&&!showList)||(thread()&&showList)){toggleList(!showList);return true;}
      return false;
    }
  };
}
