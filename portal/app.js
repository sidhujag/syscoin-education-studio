import { $, node, text, showProgress, departmentName, memberRole, matchesMember, rememberPosition } from "./ui.js";
import { paintPortrait, workspacePortraits } from "./portraits.js";
import { researchPanel } from "./research.js";
import { communityPanel } from "./community.js";
import { chatPanel, memberPreferences, roleGuidance } from "./chat.js";
import { inboxPanel } from "./inbox.js";
import { memberInspection } from "./oversight.js";
import { groups } from "./groups.js";
import { drawWork, expandedWork, decisionWait, taskComposer, sitePrompt, decisionPrompt } from "./work.js";
import { managedAccess, modelAccess } from "./access.js";
import { voicePanel } from "./voice.js";
import { meetVideoSettings } from "./call-media.js";
import { learningPanel } from "./learning.js";
import { peerPanel } from "./peers.js";
import { conversationTools } from "./worklog.js";
import { chatNavigation } from "./chat-nav.js";
import { linkReferences } from "./knowledge.js";
import { hostingPanel } from "./hosting.js";
import { resourcePanel } from "./resources.js";
import { engineeringPanel } from "./engineering.js";

const labels={progress:"Reported progress",blocked:"Needs help",waiting:"Waiting for input",work:"Added work",interruption:"Turn interrupted"};
let session, state, config, view="team", filter="", selected=null, currentUser, busy=false, retired=false;
let tick, viewRead, version=0, refreshNumber=0, revealNumber=0, hideTimer, pendingPost=null, pendingControl=null;
let checkingSetting=null,sessionTimer;
let roster=new Map();
let messageCursor=null,pageTrail=[];
let chatSequence=0,shownSequence=0,watching=null,waitingRoster=null;
let returnMember=null,returnChannel=null;
let direct=null, memberDetails=null;
const replying=new Map();
const slotNames={openai:"Default",engineering:"Engineering",marketing:"Marketing",developers:"Developers",community:"Community"};
let slot="openai",editingRevision=null;
const edited=new Set();
const owner=()=>session?.role==="owner";
const sharedPaused=()=>owner()&&state?.shared_work?.enabled===false;
const sharedWarning="Open shared work in Settings for agents to pick up messages.";
const hostedWarning="Hosted work is stopped.";
// A restored draft has its own audience. A newer post or a temporary
// composer hint says nothing about which workers can receive this one.
function workKind(ids){
  const agents=ids.map(id=>roster.get(id)).filter(Boolean);
  return !agents.length?null:agents.some(m=>m.independent)?"shared":"hosted";
}
let delivery;
function workReceipt(kind,restored=""){
  delivery={label:document.createTextNode(""),kind,restored};
  $("receipt").replaceChildren(delivery.label);
  refreshReceipt();
}
function refreshReceipt(){
  if(!delivery)return;
  const {label,kind,restored}=delivery;
  const warning=kind==="shared"&&sharedPaused()?sharedWarning:kind==="hosted"&&!state.enabled?hostedWarning:"";
  const status=restored||(warning?"Saved.":kind==="hosted"?"":"Message saved.");
  const message=warning?status+" "+warning:status;
  if(!message)label.remove();
  else if(label.data!==message)label.data=message;
}
let participant,apps,appLoad;
// Optional, including its code and stylesheet. Neither a slow asset nor an
// obsolete account's callback should hold up or replace a working chat.
function syncApps(){
  const allowed=()=>!retired&&session?.apps===true&&(owner()||session.channels)&&Date.now()<session.expires_at*1000;
  if(!allowed()){
    appLoad=null;apps?.clear();apps=null;
    return;
  }
  if(apps||appLoad)return;
  const load=appLoad=import("./apps-shell.js");
  load.then(({appShell})=>{
    if(load!==appLoad||!allowed())return;
    apps=appShell({allowed,api:data=>api("apps",data),owner:owner(),
      knowledge:owner()&&session.conversations?key=>api("knowledge",null,"&item="+encodeURIComponent(key)):null,
      openReference(key){
        if(!hasRail())return "Knowledge isn’t available in this view.";
        apps.leave();rail.reference(key);
      },
      openPerson(id){
        if(!allowed()||!owner()||!roster.has(id))return "This person is no longer available.";
        const reason=switchReason();
        if(reason)return reason;
        if(tools.hasDraft()||profileEdits()||selected!==id&&chat.hasDraft())
          return "Finish your draft or save your changes before opening a profile.";
        if(selected!==id)inspect(id);
        else{
          apps.leave();
          if($("detail").dataset.side==="discussion")tools.collapse();
        }
        tools.profile();
      },
      changed(card){
        if(channelsOnly())participant?.appChanged(card);
        else if(selected)refresh();
      },
      target(inThread){
        if(!owner()||!selected||!$("detail").open||$("detail").classList.contains("former"))return null;
        if(inThread)return tools.appThread();
        if(thread&&(!thread.startsWith("group:")||!audience||waitingRoster))return null;
        return {destination:{thread:thread||"owner:"+selected,root:0},revision:audience?.revision,
          label:(thread?"#":"")+$("person").textContent,readOnly:$("send").hidden||!$("audience").hidden};
      }
    });
    if(channelsOnly())participant?.bindApps();
    else if(owner()){
      if(state)apps.changed(state.app_revision);
      if(selected&&$("messages").querySelector("article"))requestHistory();
    }
  }).catch(()=>{if(load===appLoad)appLoad=null;});
}
// Only a first page containing a card needs the optional renderer. Keep
// the normal loading row briefly instead of flashing a placeholder, then
// allow text-only chat to work even if the optional assets are unavailable.
async function readyCards(page){
  if(!appLoad||apps||!page.root?.app_card&&!page.items.some(m=>m.app_card))return;
  await Promise.race([appLoad.catch(()=>{}),new Promise(done=>setTimeout(done,900))]);
}
const channelsOnly=()=>session?.role==="participant"||session?.role==="viewer"&&session.channels&&view==="channels";
async function showChannels(user){
  const {participantHome}=await import("./participants.js");
  if(retired||!channelsOnly()||session!==user||document.hidden)return;
  const root=$("participant-home");
  $("profile").hidden=root.hidden=false;
  $("account").hidden=$("workspace").hidden=true;
  $("human-channels").hidden=user.role!=="viewer"||!user.channels;
  $("nav").hidden=user.role==="participant";
  participant??=participantHome({root,api,apps:()=>apps,readyCards,session:()=>!retired&&channelsOnly()?session:null});
  if($("alert").dataset.offline){notice();delete $("alert").dataset.offline;}
  await participant.refresh();
}
function closeChannels(){
  participant?.clear();participant=null;
  $("participant-home").hidden=true;
  $("account").hidden=false;
}
const expires=()=>session?.fresh_until*1000;
const steering=taskComposer(()=>busy);
const decisions=decisionPrompt({api,refresh,notice:decisionNotice,memberName,version:()=>state.version,
  ready:()=>owner()&&!busy&&!retired});
const research=researchPanel({api,refresh,memberName,version:()=>state.version,
  members:()=>[...roster.values()].filter(person=>!briefing?.research_readers?.includes(person.id)),
  ready:()=>owner()&&!busy&&!retired});
const community=communityPanel(api);
const peers=peerPanel({api,library:()=>hasRail()?rail.reference:null,owner:()=>!retired&&owner()&&view==="activity"&&
  Date.now()<session.expires_at*1000?session:null});
const site=sitePrompt(body=>change(async()=>{
  await api("browser",body);
  notice("Sent to the browser. Check the task for the outcome.");
}));
const portraits=workspacePortraits({api,refresh,owner,state:()=>state,member:id=>roster.get(id)});
const chat=chatPanel({api,name:memberName,steering,apps:()=>apps,busy:()=>busy,refresh,model:()=>session?.direct_model,
  portrait:id=>id==="owner"?state?.owner_portrait:roster.get(id)?.portrait,
  references:body=>{if(hasRail())linkReferences(body,rail.reference);},
  sharedVoice:()=>memberDetails?.sharedVoice,
  openDiscussion:(root,id,info)=>tools.discussion(root,id,info),openQuote,
  ready:()=>!waitingRoster,meetReference:liveVisit,removed:(event,id)=>tools.removed(event,id),
  names:()=>[...roster.values(),...(briefing?.retired||[])].map(person=>person.name)});
const currentMember=()=>owner()&&!retired&&!thread&&roster.has(selected)?selected:null;
const preferences=memberPreferences(api,currentMember);
const guidance=roleGuidance(api,currentMember);
const profileEdits=()=>preferences.editing()||guidance.editing();
const inspection=memberInspection(api,currentMember);
const meetVideo=meetVideoSettings(api,()=>Date.now()<session?.expires_at*1000?currentMember():null);
const picker=groups({api,state:()=>state,allowed:()=>owner()&&!busy&&!retired,refresh,
  session:()=>session,updated:()=>refresh(),opened:row=>showConversation(row,true),
  confirmPeople(id){
    if(!owner()||busy||retired||selected!=="group:"+id||pendingPost||!canLeaveChat())return;
    if((edited.size||$("issue").value||pendingControl||learning.hasDraft()||community.hasDraft())&&
      !confirm("Discard other unsaved edits to confirm your account?"))return;
    location.assign("/signin.html?confirm=1#channel="+encodeURIComponent(id));
  }
});
const voice=voicePanel(api,(id,ended)=>{
  if(ended&&roster.has(ended)){
    const member=roster.get(ended);
    member.live=member.live?.filter(a=>!["On a call","Speaking","Connecting"].includes(a.label))||[];
    member.working=!!member.live.length;
  }
  chat.speaker(id);
  if(ended)rail.recheck();
  if(selected)chat.presence(roster,selected,thread);
},()=>session?.expires_at,()=>{
  if(messageCursor)text("latest","New message · Back to latest");
  else refresh();
},id=>roster.get(id)?.portrait);
let inboxTarget=null;
// A history read can finish after the owner has returned to a draft or
// another control. Still reveal the source, but leave that newer focus alone.
function keepChatFocus(){
  if(inboxTarget&&!inboxTarget.keepFocus)inboxTarget={...inboxTarget,keepFocus:true};
}
$("detail").addEventListener("focusin",keepChatFocus);
$("detail").addEventListener("input",keepChatFocus);
const switchingBusy="Finish the current operation before switching chats.";
const conversation=()=>selected&&(thread||"dm:"+selected);
const tools=conversationTools({api,name:memberName,thread:conversation,apps:()=>apps,
  clearInspection(){inspection.clear();meetVideo.close();},
  session:()=>owner()&&!retired?session:null,resize:chat.resize,changed:refresh,
  posted:()=>stream.live()?stream.posted():refresh(),settled:()=>rail.recheck(),
  version:()=>state.version,busy:()=>busy,ready:()=>!waitingRoster,
  renderPost:chat.renderPost,seen:()=>inbox.seen(),validate:chat.validTags,
  focusMessage:post=>focusMessage(post,undefined,document.activeElement===tools.reading()),
  assignment:id=>roster.get(id)?.assignment,
  openChat(row){
    if(!owner()||retired)return;
    if(busy||tools.busy())return switchingBusy;
    if(conversation()!==row.thread){
      const reason=switchReason();
      if(reason||!canLeaveChat())return reason;
      showConversation(row,false,row.id+1);
      inboxTarget={thread:row.thread,id:row.id};
      return;
    }else if($("detail").dataset.side)tools.collapse();
    inboxTarget={thread:row.thread,id:row.id};
    const target=$("messages").querySelector('article[data-message="'+row.id+'"]');
    if(target){focusMessage(target);inboxTarget=null;}
    else openPage(row.id+1);
  }
});
function switchReason(){
  if(busy||tools.busy())return switchingBusy;
  if(voice.active())return "Finish the current call before switching chats.";
  if(pendingPost?.uncertain)return "Delivery is unconfirmed. Close this panel and check the last message before switching chats.";
  if(pendingPost)return "Finish sending the current message before switching chats.";
}
function hasRail(){
  return owner()&&!retired&&session.conversations===true&&state&&!state.founder_pending&&Date.now()<session.expires_at*1000;
}
const rail=chatNavigation({api,tools,switchReason,allowed:hasRail,roster:()=>roster,thread:conversation,seen:()=>inbox.seen(),
  addCitation(item,line){
    if(pendingPost)return pendingPost.uncertain?"Check the previous delivery before adding a reference.":
      "Wait for the current message to send.";
    return chat.addCitation(item,line);
  },
  choose(row,keyboard){
    if(!canLeaveChat())return;
    showConversation(row);
    if(keyboard)chat.focusComposer();
  },
  createReason(){
    const reason=switchReason();
    if(reason)return reason;
    if(chat.hasDraft()||tools.hasDraft()||profileEdits())return "Save or clear your draft before creating a channel.";
  },
  create:()=>picker.open(null),
  close:leaveChat,
  team(){
    leaveChat();
    if(!$("detail").open){
      location.hash="team";
      window.scrollTo(0,0);
      document.querySelector('[data-view="team"]').focus({preventScroll:true});
    }
  },
  history(){
    leaveChat();
    if($("detail").open)return;
    if(view==="activity")$("conversations").scrollIntoView();
    else $("team-threads").click();
  }
});
function focusMessage(post,offset,takeFocus=true){
  post.tabIndex=-1;
  if(takeFocus)post.focus({preventScroll:true});
  if(offset===undefined)post.scrollIntoView({block:"center"});
  else post.parentNode.scrollTop+=post.getBoundingClientRect().top-post.parentNode.getBoundingClientRect().top-offset;
  post.classList.add("target-message");
  setTimeout(()=>post.classList.remove("target-message"),2600);
}
const inbox=inboxPanel({api,name:memberName,unread:rail.unread,owner:()=>owner()&&!retired,refresh,version:()=>state.version,
  reading(latest=true){
    const side=tools.reading();
    if(side&&latest)return null;
    const box=side||$("messages");
    if(!selected||!$("detail").open||apps?.obscured()||document.hidden||!document.hasFocus()||
       waitingRoster||!box.clientHeight)return null;
    if(latest&&(messageCursor||box.scrollHeight-box.scrollTop-box.clientHeight>=40))return null;
    return conversation();
  },
  canSwitch(key){
    if(busy||retired||!owner()||tools.busy()||tools.hasDraft())return false;
    if(conversation()===key)return true;
    if(voice.active()||chat.hasDraft()||profileEdits()||pendingPost||document.querySelector("dialog[open]:not(#chat-inbox):not(#detail)")){
      if($("detail").open)text("receipt","New message in your inbox. Finish here to open it.");
      return false;
    }
    return true;
  },
  open(row){
    if(row.kind==="decision")return openDecision({id:Number(row.thread.slice(9)),revision:row.id,
      lead_id:row.sender,title:row.title});
    if(conversation()===row.thread){
      if($("detail").dataset.side)tools.collapse();
      inboxTarget=row;
      if(messageCursor)openPage(null);else refresh();
    }else{
      showConversation({...row,title:row.title||(row.thread.startsWith("group:")?"Channel":memberName(row.sender))});
      inboxTarget=row;
    }
  }
});
const learning=learningPanel({api,expires,members:()=>roster,owner:()=>owner()&&!retired,
  ask(actor,question){
    if(!roster.has(actor)||busy||retired||!owner())return;
    inspect(actor);
    $("draft").value=question;
    chat.resize();$("draft").focus();
  }
});
let openSharing=false;
const hosting=hostingPanel({api,visible:()=>!retired&&owner()&&view==="settings",
  coordinator:()=>roster.get("coordinator")?.name,
  fresh:()=>!!session&&Date.now()<expires()&&$("reauth").hidden,
  freshUntil:()=>Math.min(expires(),session?.expires_at*1000),
  settings:()=>config&&!busy&&!$("alert").dataset.offline?config:null});
const pool=resourcePanel({api,expires,members:()=>roster,visible:()=>!retired&&owner()&&view==="settings"});
const issues=engineeringPanel({api,change,notice,access:{
  expires,owner,enabled:()=>session?.engineering_enabled,visible:()=>view==="engineering",
  retired:()=>retired,busy:()=>busy,reload:()=>{version++;refresh();}
}});
function updateNotices(){
  $("alert").hidden=!$("workspace-notice").hasChildNodes()&&!$("alert").querySelector(".delivery-notice");
}
function notice(value=""){text("workspace-notice",value);updateNotices();}
function revealNoticeFocus(){
  const button=document.activeElement,panel=$("alert");
  if(!button||!panel.querySelector(".delivery-notice"))return;
  if(!panel.contains(button)){
    // A sticky stack can cover the next keyboard target. Keep its outline
    // clear of the stack even when rotating between portrait and landscape.
    if(!$("workspace").contains(button)||!button.matches(":focus-visible")||button.closest("dialog"))return;
    const target=button.getBoundingClientRect(),bounds=panel.getBoundingClientRect();
    if(!target.height)return;
    if(target.top<bounds.bottom+6)scrollBy(0,target.top-bounds.bottom-6);
    else if(target.bottom>innerHeight-6)scrollBy(0,target.bottom-innerHeight+6);
    return;
  }
  // Keep the directory in place. Scroll only the warning panel, leaving
  // room for the focus ring even if the whole message is taller than it.
  const row=button.closest(".delivery-notice")||button;
  const bounds=panel.getBoundingClientRect(),message=row.getBoundingClientRect();
  const target=message.height+12<=bounds.height?message:button.getBoundingClientRect();
  if(target.bottom>bounds.bottom-6)panel.scrollTop+=target.bottom-bounds.bottom+6;
  else if(target.top<bounds.top+6)panel.scrollTop+=target.top-bounds.top-6;
}
// A connection warning or its Retry button can move the focused message
// inside an already full panel without changing the panel's height.
const noticeSize=new ResizeObserver(revealNoticeFocus);
noticeSize.observe($("workspace-notice"));
noticeSize.observe($("alert"));
$("alert").addEventListener("focusin",revealNoticeFocus);
$("workspace").addEventListener("focusin",revealNoticeFocus);
window.addEventListener("resize",revealNoticeFocus);
// A successful refresh only confirms connectivity. Keep each unresolved
// delivery separate until the owner dismisses it, even behind another chat.
function deliveryNotice(message){
  const row=node("div","delivery-notice"),dismiss=node("button","quiet dismiss-notice","Dismiss");
  dismiss.ariaDescription=message;
  dismiss.onclick=()=>{
    const next=row.nextElementSibling||row.previousElementSibling;
    row.remove();updateNotices();
    next?.querySelector(".dismiss-notice")?.focus({preventScroll:true});
  };
  row.append(node("span","",message),dismiss);
  $("alert").append(row);
  updateNotices();
}
function decisionNotice(message){
  const status=$("alert");
  delete status.dataset.offline; // A reconnect must not clear this newer result.
  notice(message);
  // Closing the dialog can restore focus to Inbox well below the receipt.
  if(view==="activity"&&!document.hidden&&!selected&&!document.querySelector("dialog[open]"))
    status.scrollIntoView({block:"nearest"});
}
function hideKey(){
  revealNumber++;
  clearTimeout(hideTimer);
  $("secret").hidden=true;
  text("secret",""); text("show","Reveal for 15s");
}
function clearKeyEdit(){
  $("newkey").value="";
  editingRevision=null;
}
// Only a fresh, authenticated portal stream can carry a chat request. The
// ordinary HTTP path stays available during the handshake and reconnects.
function portalStream(){
  const pending=new Map();
  let socket,ready=false,retry,deadline,id=0,delay=500;
  let chatTimer,workTimer,postTimer,reading=false,again=false;
  const allowed=()=>!retired&&!document.hidden&&(owner()||channelsOnly())&&session.realtime===true&&
    Date.now()<session.expires_at*1000&&location.protocol==="https:";
  const live=()=>ready&&allowed()&&socket?.readyState===WebSocket.OPEN;
  function stop(reconnect=false){
    const previous=socket,wasReady=ready;
    ready=false;socket=null;
    clearTimeout(retry);clearTimeout(deadline);clearTimeout(chatTimer);clearTimeout(workTimer);
    clearTimeout(postTimer);
    retry=chatTimer=workTimer=postTimer=null;
    reading=again=false;
    previous?.close();
    // A write might have committed. Leave the exact request ID and draft
    // with the existing confirmation UI. Never replay it on a new pipe.
    for(const request of pending.values()){
      clearTimeout(request.timer);
      request.reject(Error("Connection interrupted."));
    }
    pending.clear();
    if(reconnect&&allowed()){
      retry=setTimeout(()=>{retry=null;start();},delay*(1+Math.random()/2));
      delay=Math.min(30000,delay*2);
      if(wasReady&&!busy)refresh();
    }
  }
  function send(frame){
    return new Promise((resolve,reject)=>{
      const key=++id;
      pending.set(key,{resolve,reject,timer:setTimeout(()=>stop(true),8000)});
      try{socket.send(JSON.stringify({type:"request",id:key,...frame}));}
      catch{stop(true);}
    });
  }
  function request(op,body,query){
    if(!live()||pending.size>=8)return;
    if(!body&&(op==="messages"||op==="conversation"||op==="channel-read")){
      const params=new URLSearchParams(query),before=params.get("before");
      const root=op!=="messages"&&params.get("root");
      return send({op,member:params.get("member"),...(before?{before}:{}),...(root?{root}:{})});
    }
    if(!body&&!query&&(op==="session"||op==="snapshot"||op==="channel-list"))return send({op});
    if((op==="message"||op==="group-message"||op==="channel-post")&&body&&!body.direct&&!("media" in body)&&!("analyze" in body))
      return send({op,body});
  }
  function posted(){
    // An owner's post normally sends its own change hint. Only fall back if
    // no fresh read starts. Keep every hint that arrives during a read.
    clearTimeout(postTimer);
    const member=selected;
    postTimer=setTimeout(()=>{
      postTimer=null;
      if(member===selected)changed("chat");
    },200);
  }
  function changed(area){
    if(!live())return;
    const channels=channelsOnly();
    if(!channels){
      if(!selected||area!=="chat"){
        workTimer??=setTimeout(()=>{
          workTimer=null;
          if(!live()||busy)return;
          if(tick)refresh(session,true);else changed("work");
        },400);
      }
      if(!selected||area==="work")return;
    }
    if(reading){again=true;return;}
    chatTimer??=setTimeout(async()=>{
      chatTimer=null;
      if(!live()||channels!==channelsOnly()||(!channels&&(busy||!selected)))return;
      const current=socket;
      clearTimeout(postTimer);postTimer=null;
      reading=true;
      try{
        if(channels)await participant?.refresh();
        else await readChat(session);
      }
      catch{if(current===socket)stop(true);}
      finally{
        if(current===socket){
          reading=false;
          if(again){again=false;changed("chat");}
        }
      }
    },channels?70:40);
  }
  function start(){
    if(!allowed())return stop();
    if(socket||retry||typeof WebSocket==="undefined")return;
    try{socket=new WebSocket("wss://"+location.host+"/api/studio?op=stream");}
    catch{return stop(true);}
    const current=socket;
    let welcomed=false;
    deadline=setTimeout(()=>stop(true),6000);
    current.onclose=e=>{
      if(current!==socket)return;
      if(e.code===4401)signedOut();else stop(true);
    };
    current.onmessage=async event=>{
      if(current!==socket)return;
      try{
        const data=readJSON(event.data);
        if(data.type==="ready"&&!welcomed){
          welcomed=true;
          const reply=await send({op:"session"});
          if(current!==socket)return;
          if(reply.status===401)return signedOut();
          if(reply.status!==200)return stop(true);
          if(!currentSession(reply.data))return;
          useSession(reply.data);
          if(!allowed())return stop();
          ready=true;delay=500;
          shownSequence=chatSequence;
          refresh(session);
        }else if(data.type==="ping")current.send(JSON.stringify({type:"pong"}));
        else if(data.type==="changed")changed(data.area);
        else if(data.type==="reply"){
          const request=pending.get(data.id);
          if(!request||!Number.isInteger(data.status)||!data.data)return stop(true);
          clearTimeout(request.timer);
          pending.delete(data.id);request.resolve(data);
        }
        if(ready){clearTimeout(deadline);deadline=setTimeout(()=>stop(true),40000);}
      }catch{if(current===socket)stop(true);}
    };
  }
  return {start,stop,request,live,posted,idle:()=>live()&&!pending.size};
}
const stream=portalStream();
function clean(){
  portraits.close();
  clearTimeout(sessionTimer);
  appLoad=null;apps?.clear();apps=null;
  for(const row of $("alert").querySelectorAll(".delivery-notice"))row.remove();
  notice();
  returnMemberFocus=null;
  viewRead?.abort();
  stream.stop();closeChannels();rail.clear();
  decisions.close();
  community.clear();
  learning.clear();
  peers.clear();
  tools.hide();
  inbox.clear();
  voice.select(null);
  retired=true; version++; hideKey(); clearTimeout(tick);
  pool.reset();hosting.reset();
  managed.reset();
  models.reset();
  picker.close();clearBriefing();
  issues.clear();
  clearKeyEdit(); $("draft").value=$("goal").value="";
  $("workspace").hidden=$("profile").hidden=$("nav").hidden=true;
  $("detail").close(); $("messages").replaceChildren(); $("recent").replaceChildren();
  replying.clear();
  pendingPost=pendingControl=checkingSetting=state=config=session=null;
}
function signedOut(){
  clean(); location.replace("/signin.html");
}
// A slow response can postpone the next poll. Expire everything already
// on screen on its own clock, including an open conversation.
function useSession(user){
  if(retired)return;
  const unchanged=session&&session.expires_at===user.expires_at;
  session=user;
  syncApps();
  if(unchanged)return;
  clearTimeout(sessionTimer);
  function expire(){
    if(retired||!session)return;
    const left=session.expires_at*1000-Date.now();
    if(!(left>0))return signedOut();
    sessionTimer=setTimeout(expire,Math.min(left,2147483647));
  }
  expire();
}
// A session read can settle before other pending requests in the same
// refresh. Retire the old view as soon as the identity or role changes.
function currentSession(user,superseded=false){
  if(retired)return;
  if(currentUser!==user.email||session.role!==user.role){
    clean();location.reload();return;
  }
  // A slower read from before a reconnect cannot expire or extend the
  // newer session. Identity changes and HTTP 401 still retire immediately.
  if(superseded&&user.expires_at!==session.expires_at)return false;
  if(user.expires_at*1000<=Date.now()){
    signedOut();return;
  }
  return true;
}
// Preserve the original integer token across the Apps form, API request,
// receipt and shared chat card. A JS Number cannot identify adjacent int64s.
function readJSON(text){
  if(!/\d{16}/.test(text))return JSON.parse(text);
  return JSON.parse(text,(_,value,context)=>{
    if(typeof value==="number"&&!Number.isSafeInteger(value)&&context?.source&&
       /^-?\d+$/.test(context.source)&&JSON.rawJSON&&JSON.isRawJSON)return JSON.rawJSON(context.source);
    return value;
  });
}
async function api(op, body, query="", keepalive=false,signal){
  const timeout=AbortSignal.timeout(op==="prepare-profiles"?90000:op==="resource"&&body?.action==="prepare_cpu"?135000:op==="reply"?50000:18000);
  const sent=!keepalive&&!signal&&stream.request(op,body,query);
  const res=sent?await sent:await fetch("/api/studio?op="+op+query, {method:body?"POST":"GET",
    keepalive,
    headers:{"X-Studio-Request":"1",...(body?{"Content-Type":"application/json"}:{})},
    body:body?JSON.stringify(body):undefined,cache:"no-store",redirect:"error",
    signal:signal&&AbortSignal.any?AbortSignal.any([signal,timeout]):timeout});
  if(res.status===401){signedOut();throw Error("Session expired.");}
  if(res.status===428){
    hideKey();managed.lock();models.reset();pool.reset();hosting.reset();learning.lock();$("reauth").hidden=false;
    notice("You’re signed in. Confirm with Google for this change.");
  }
  const item=sent?res.data:["apps","messages","conversation","channel-read"].includes(op)?
    readJSON(await res.text()):await res.json();
  if(res.status<200||res.status>=300) throw Object.assign(Error(item.error||"Request failed."),{status:res.status,code:item.code,field:item.field});
  return item;
}
function elapsed(t){
  if(!t) return "No shared updates";
  const s=Math.max(0,state.now-t);
  return s<60?"Just now":s<3600?Math.floor(s/60)+"m ago":s<86400?Math.floor(s/3600)+"h ago":Math.floor(s/86400)+"d ago";
}
function avatar(p){
  const face=node("span","avatar",p.name.split(/\s+/u).slice(0,2).map(s=>s[0]).join(""));
  if(p.portrait)face.ariaHidden="true";
  return paintPortrait(face,p.portrait);
}
function lastActivity(p){
  if(p.assignment)return (p.assignment.active?"Assigned · ":"Last task · ")+elapsed(p.assignment.at);
  if(!p.independent&&p.last_turn)return "Last turn · "+elapsed(p.last_turn);
  return p.last_at?"Shared "+elapsed(p.last_at):"No shared updates";
}
function reportedActivity(p){
  // A placement or an old report is not evidence of present activity.
  if(!owner()||!p.independent&&!p.activity_status)return null;
  const report=p.activity_status;
  if(!report||report.source!=="reported"||report.expires<=state.now||$("alert").dataset.offline)
    return "unknown";
  return ["working","waiting","idle","paused"].includes(report.state)?report.state:"unknown";
}
function activityLabel(p){
  const reported=reportedActivity(p);
  if(p.live?.length)return p.live.map(a=>a.label).join(" · ");
  if(p.working)return "Working now";
  if(reported)return ({working:"Working (reported)",waiting:"Waiting (reported)",
    idle:"Idle (reported)",paused:"Paused (reported)",unknown:"Activity unknown"})[reported];
  return "";
}
function workingNow(p){
  return p.working||reportedActivity(p)==="working";
}
function personCard(p,cls=""){
  const b=node("button","person "+cls);
  b.dataset.member=p.id; b.dataset.sector=p.sector;
  const body=node("span","copy");
  body.append(node("strong","",p.name),node("small","",memberRole(p)));
  const reports=cls?state.members.filter(m=>m.manager_id===p.id).length:0;
  const detail=activityLabel(p)||(reports?reports+" direct report"+(reports===1?"":"s"):lastActivity(p));
  if(p.assignment)b.title=p.assignment.title+" · "+elapsed(p.assignment.at);
  body.append(node("span","time"+(workingNow(p)?" active":""),detail));
  if(p.live?.length)b.dataset.phase=p.live[0].label;
  b.append(avatar(p),body);
  b.onclick=e=>{inspect(p.id);if(!e.detail&&owner())chat.focusComposer();};
  return b;
}
const plannedDepartments=()=>owner()?state.departments||[]:[];
function directory(){
  const term=$("find").value.trim().normalize().toLowerCase();
  const team=filter?state.members.filter(p=>p.sector===filter):state.members;
  const purpose=plannedDepartments().find(d=>d.name===filter)?.purpose;
  $("department-purpose").hidden=!purpose;
  text("department-purpose",purpose||"");
  const people=team.filter(p=>matchesMember(p,term));
  $("people").replaceChildren(...people.map(p=>{
    const person=personCard(p);
    if(!hasRail()||!p.assignment?.key)return person;
    const row=node("div","directory-contact");
    const task=node("button","task-jump",p.assignment.title);
    task.title=task.ariaLabel=(p.assignment.active?"Assigned to ":"Last task for ")+p.name+" · "+p.assignment.title;
    task.onclick=()=>{
      if(!hasRail()||!roster.has(p.id))return;
      inspect(p.id);tools.tasks(p.assignment.key);
    };
    row.append(person,task);return row;
  }));
  if(!people.length)$("people").append(node("p","",team.length?"No matching members.":
    filter?"No members in this department yet.":"No agents have joined yet."));
}
function listRow(p,title,when){
  const row=node(p?"button":"div","lineitem");
  if(p) {row.onclick=()=>inspect(p.id); row.dataset.sector=p.sector; row.append(avatar(p));}
  const copy=node("span","copy");
  copy.append(node("strong","",title),node("small","",p?.name||"Unassigned"));
  row.append(copy,node("small","",elapsed(when)));
  return row;
}
// A refresh replaces the member buttons. The same person can appear in
// the org chart and the directory, so restore the original section too.
let returnMemberFocus=null;
function memberFocus(){
  const button=document.activeElement,section=button?.closest("#root,#branches,#people");
  if(!section)return;
  const task=button.classList.contains("task-jump");
  const id=(task?button.previousElementSibling:button)?.dataset.member;
  if(id)return {section,id,task};
}
function restoreMemberFocus(anchor){
  if(!anchor||$("detail").open)return;
  if(anchor.thread){
    if(view!=="activity"||$("briefing").inert)return;
    const row=[...$("conversations").children].find(b=>b.dataset.thread===anchor.thread);
    const target=row||$("chat-filter").querySelector('[aria-pressed=true]');
    if(target){
      target.focus({preventScroll:true});
      target.scrollIntoView({block:"nearest"});
    }
    return;
  }
  if(view!=="team")return;
  const person=[...anchor.section.querySelectorAll("[data-member]")].find(b=>b.dataset.member===anchor.id);
  const task=anchor.task&&person?.closest(".directory-contact")?.querySelector(".task-jump");
  (task||person||$("find")).focus({preventScroll:true});
}
function render(){
  const active=memberFocus();
  text("sync","Updated "+new Date().toLocaleTimeString([], {hour:"2-digit",minute:"2-digit",second:"2-digit"}));
  const onboarding=owner()&&state.founder_pending===true;
  text("members",roster.size);
  const outside=state.members.some(p=>p.independent);
  const pause=$("work-paused"),compact=view==="activity";
  pause.hidden=!outside||onboarding||!sharedPaused()||!(view==="team"||compact);
  if(!pause.hidden&&compact!==$("sync").parentNode.contains(pause)){
    if(compact)$("sync").after(pause);else $("team").before(pause);
    pause.querySelector("a").textContent=compact?"Shared work paused · Settings":"Open shared work in Settings";
  }
  text("working-label","Working now");
  const activeMembers=state.members.filter(workingNow);
  text("working",activeMembers.length);
  // The roster distinguishes Studio-observed activity from self-reports.
  const reported=activeMembers.filter(p=>!p.working).length;
  const counts=["idle","waiting","paused","unknown"].map(kind=>
    state.members.filter(p=>!p.working&&reportedActivity(p)===kind).length+" "+kind);
  const summary=state.members.some(p=>p.independent||p.activity_status)?activeMembers.length-reported+" observed · "+reported+
    " reported working · "+counts.join(" · "):"Studio-observed activity";
  $("working").title=$("working").ariaLabel=summary;
  $("team-threads").hidden=!session.briefing;
  portraits.update();
  $("welcome").hidden=!onboarding;
  $("directory").hidden=onboarding;
  $("remote-chat").hidden=$("team-chat").hidden=onboarding||!owner()||!roster.has("coordinator");
  const first=roster.get("coordinator");
  $("team-sharing").hidden=!first?.independent||roster.size!==1;
  $("review-hosted").hidden=!first||first.independent===true;
  text("ask-aster","Message "+(first?.name||"coordinator"));
  text("remote-chat","Chat with "+(first?.name||"coordinator"));
  text("default-member",first?.name||"the coordinator");
  if(view==="team"){
    $("root").replaceChildren(...(first?[personCard(first,"leader")]:[]));
    $("branches").replaceChildren(...state.members.filter(p=>p.manager_id==="coordinator").map(p=>personCard(p,"lead")));
    const occupied=new Set(state.members.map(p=>p.sector));
    const groups=[...new Set(["",...occupied,...plannedDepartments().map(d=>d.name)])];
    if(!groups.includes(filter))filter="";
    const aliases=new Set(groups.filter(key=>departmentName(key)!==key).map(departmentName));
    aliases.add("Everyone");
    $("filters").replaceChildren(...groups.map(group=>{
      const b=node("button","",aliases.has(group)?"Department · "+group:departmentName(group)||"Everyone");
      if(group&&!occupied.has(group))b.append(node("small",""," · Vacant"));
      b.setAttribute("aria-pressed",String(group===filter));b.dataset.group=group;
      b.onclick=()=>{filter=group;for(const s of $("filters").children)s.setAttribute("aria-pressed",String(s===b)); directory();};
      return b;
    }));
    directory();
  }
  if(view==="activity"){
    workSections();
    $("timeline").replaceChildren(...state.activity.map(e=>listRow(roster.get(e.member_id),labels[e.kind]||"Activity",e.at)));
    if(!state.activity.length) $("timeline").append(node("p","empty","Shared updates will appear here as the team works."));
    const work=[...state.projects,...state.cases].sort((a,b)=>b.updated_at-a.updated_at);
    $("jobs").replaceChildren(...work.map(j=>listRow(roster.get(j.lead_id),j.title+" · "+j.status.replaceAll("_"," "),j.updated_at)));
    if(!work.length) $("jobs").append(node("p","empty","No shared projects or cases yet."));
  }
  restoreMemberFocus(active);
}
const models=modelAccess(id=>roster.get(id)?.name||id);
const managed=managedAccess(payload=>change(async()=>{
  if(await saveSetting("sessions",payload))
    notice(payload.daily?"Session allowance saved.":"Managed sessions off. Work already in progress may still incur charges.");
}));
function waitForSettings(){
  delete $("settings").dataset.ready;
  delete $("settings").dataset.independent;
  if($("resources").open)pool.update();
  hosting.hideInvitation();
  text("mail-health","Inbox status unavailable.");
  text("invitation-health","Invitation status unavailable.");
  text("calendar-health","Meet connector status unavailable.");
  managed.lock();
  models.reset();
  $("held-turns").hidden=true;
  $("maintenance").hidden=true;
  $("maintenance-enable").disabled=$("maintenance-disable").disabled=true;
  $("go").disabled=$("confirm").disabled=true;
  $("slot").disabled=$("show").disabled=$("save").disabled=$("remove").disabled=$("newkey").disabled=true;
  $("confirm").checked=false;
  $("heartbeat").hidden=$("worker-warning").hidden=$("recovery").hidden=true;
  hideKey();
}
function keyFor(id){
  return id==="openai"?config.key:config.routes[id];
}
function keyTarget(){
  const target={revision:config.key.revision};
  if(slot!=="openai")target.slot=slot;
  return target;
}
function drawKeys(){
  const slots=Object.keys(slotNames).filter(id=>id==="openai"||config.routes?.[id]);
  if(!slots.includes(slot)){
    hideKey();
    if($("newkey").value)notice("This team key is no longer available. Enter a new key for the selected team.");
    clearKeyEdit();slot="openai";
  }
  const count=slots.filter(id=>keyFor(id).configured).length;
  text("model",config.model+" · "+count+(count===1?" key saved":" keys saved"));
  $("routes").hidden=$("inheritance").hidden=!config.routes;
  const menu=$("slot");
  if(slots.join()!==Array.from(menu.options,o=>o.value).join()){
    menu.replaceChildren(...slots.map(id=>new Option(slotNames[id],id)));
  }
  for(const item of menu.options){
    const saved=keyFor(item.value).configured;
    const label=slotNames[item.value]+" · "+(saved?"Saved":item.value==="openai"?"Required":"Use default");
    if(item.text!==label)item.text=label;
  }
  if(menu.value!==slot)menu.value=slot;
  menu.disabled=busy;
  const key=keyFor(slot);
  const hint=key.configured?"Saved "+key.hint+" · "+new Date(key.updated_at*1000).toLocaleString():
    slot==="openai"?"No default key saved.":config.key.configured?"Uses the default key.":"No default key available.";
  text("keyhint",hint);
  $("show").hidden=$("remove").hidden=!key.configured;
  $("save").disabled=$("remove").disabled=$("newkey").disabled=config.enabled||config.active>0||busy||!$("reauth").hidden;
  $("show").disabled=!$("reauth").hidden||busy;
  text("save",key.configured?"Replace key":"Save key");
}
function drawCapacity(next){
  const cap=next.capacity, max=next.workers;
  text("turns","Up to "+max+(max===1?" simultaneous turn":" simultaneous turns")+" · "+next.active+" active");
  $("parallel").hidden=!cap;
  $("concurrency").disabled=!cap||busy;
  $("capacity").hidden=$("recovery").hidden=true;
  if(!cap)return;
  const select=$("concurrency");
  if(select.options.length!==max){
    const previous=select.value;
    select.replaceChildren(...Array.from({length:max},(_,i)=>new Option(String(i+1),String(i+1))));
    if(previous&&Number(previous)<=max)select.value=previous;
    else edited.delete("concurrency");
  }
  if(!edited.has("concurrency"))select.value=String(Math.min(max,cap.limit||2));
  const cooling=cap.retry_at>state.now;
  const reduced=cap.effective<cap.limit;
  $("capacity").hidden=!next.enabled&&!reduced&&!cooling;
  text("capacity","Current cap "+cap.effective+" · Approved limit "+cap.limit);
  $("recovery").hidden=!reduced&&!cooling;
  if(!$("recovery").hidden){
    const info=cooling?"Rate limit for all teams on this host. Next retry after "+new Date(cap.retry_at*1000).toLocaleString()+"."+
      (next.enabled?"":" Starting now keeps this pause."):
      "Studio is temporarily running fewer simultaneous turns.";
    text("recovery",info+(cap.reason?" "+cap.reason:""));
  }
}
function invitationStatus(check){
  if(!check)return "Invitation checks are not configured.";
  const when=check.seen?" "+elapsed(check.seen).toLowerCase():"";
  if(check.state==="checked"&&Number.isSafeInteger(check.matched)&&check.matched>=0){
    const count=check.matched;
    const matches=count?count+" eligible invitation"+(count===1?"":"s"):"No eligible invitations";
    return "Worker checked"+when+". "+matches+".";
  }
  return ({
    waiting:"Waiting for an invitation check.",
    stale:"Invitation results are out of date."+(when?" Last check"+when+".":""),
    failed:"Invitation check failed.",
    denied:"Calendar access denied. Check the worker’s read access.",
    limited:"The invitation list was incomplete. Check again later.",
    identity:"The worker could not sign in to Google."
  })[check.state]||"Invitation status unavailable.";
}
function meetHealth(status,seen){
  const when=seen?" "+elapsed(seen).toLowerCase():"";
  const help=" Check Meet setup below.";
  switch(status){
    case "checked":return "Meet connector checked in"+when+". Invited agents can request to join. Google Meet and the meeting host control admission.";
    case "unknown":return "Meet unavailable. The connector has never checked in."+help;
    case "stale":return "Meet unavailable. Connector check overdue."+(when?" Last check"+when+".":"")+help;
    case "stopped":return "Meet unavailable. The connector is stopped."+help;
    case "failed":return "Meet needs attention. The connector check failed."+help;
    case "different build":return "Meet unavailable. The connector is on a different release."+help;
    default:return "Meet connector status unavailable.";
  }
}
function drawWorker(next){
  text("running",next.enabled?"Enabled":"Stopped");
  $("running").classList.toggle("on",next.enabled);
  text("budget",state.usage.calls+" / "+(state.usage.budget||"—"));
  const offline=next.worker_online===false;
  drawConnections(next);
  drawHost(next,offline);
}
function drawConnections(next){
  const offline=next.worker_online===false;
  const mail=next.mail;
  if(mail)text("mail-health",!mail.linked?"No inboxes linked. Connect a provider in Resources.":
    mail.linked+" linked · "+mail.recent+" checked in the last 5 minutes"+
      (mail.attention?" · "+mail.attention+(mail.attention===1?" needs attention":" need attention"):"")+
      (offline?" · Checks paused":next.independent?" · Manage independent inboxes in Apps → Mail":
        !next.enabled?" · Checks paused":""));
  text("invitation-health",invitationStatus(next.invitation_check));
  text("calendar-health",meetHealth(next.calendar?.state,next.calendar?.seen));
}
function drawHost(next,offline){
  $("heartbeat").hidden=typeof next.worker_online!=="boolean";
  text("heartbeat",(offline?"Worker offline":"Worker online")+" · "+
    (next.last_seen?"Last heartbeat "+elapsed(next.last_seen).toLowerCase():"No heartbeat yet")+
    (next.readings?.summary?" · "+next.readings.summary:""));
  $("worker-warning").hidden=!offline;
  if(offline){
    text("worker-warning","Check the Studio worker and its connection to PostgreSQL. Run one worker for this release. "+
      (next.enabled?"Select Stop hosted work to prevent new calls when the worker reconnects.":"Start is unavailable until the worker reconnects."));
    $("confirm").checked=false;
  }
  $("confirm").disabled=offline;
  let status="Stopped.";
  if(next.enabled){
    status=next.authorized?"Work enabled.":
      "Start authorization changed. Stop and confirm the new settings.";
    const hold=next.authorized&&next.unspent_wait;
    if(hold&&hold.retry_at*1000>Date.now()){
      const member=roster.get(hold.member_id)?.name;
      status="New turns paused. "+hold.reason+(member?" Last attempt by "+member+".":"")+
        (hold.recent?" "+hold.recent+" uncharged attempt"+(hold.recent===1?"":"s")+" in 15 minutes.":"")+
        " Next check at "+new Date(hold.retry_at*1000).toLocaleTimeString()+".";
    }
    if(next.budget>0&&state.usage.calls>=next.budget)status+=" Rolling limit reached. New calls wait until earlier calls leave the 24-hour window.";
  }else if(next.active)status+=" Waiting for outstanding calls.";
  else if(next.failures>=3)status="Stopped after repeated failures. Check Work and provider settings.";
  else if(!next.key.configured)status+=" Save a default OpenAI key to start.";
  text("status",status+(next.provider_issue?" "+next.provider_issue:""));
}
function drawHeld(next){
  const box=$("held-turns"), held=next.held_turns||[];
  box.hidden=!held.length;
  box.replaceChildren();
  if(!held.length)return;
  box.append(node("p","","Studio couldn't save a confirmed result. Queued messages are safe. Resuming a member may repeat a paid call."));
  for(const item of held){
    const line=node("div","row"), button=node("button","","Resume member");
    const label=node("span","",item.name+" · Turn #"+item.turn_id);
    if(item.detail)label.append(node("br"),node("small","",item.detail));
    line.append(label,button);
    button.disabled=busy||!next.authorized||!$("reauth").hidden||next.worker_online===false;
    button.onclick=()=>{
      if(busy||view!=="settings"||config!==next||button.disabled||Date.now()>=expires())return;
      if(confirm("Resume "+item.name+" after turn #"+item.turn_id+"? The original call may have been billed. Another attempt uses your existing limit."))
        control({action:"resume_turn",turn_id:item.turn_id,confirm_spend:true});
    };
    box.append(line);
  }
}
// A lost response can be followed by a successful read. Report only the
// state we can verify, without replaying a write or crediting another edit.
const unconfirmedSetting="No confirmation received. Check the current settings before retrying.";
function settingResult(next,request){
  const keyMatches=next.key.configured&&next.key.revision===request.key_revision&&next.model===request.model;
  if(!request.action){
    const plan=next.sessions,actual=plan?.team_caps||{},expected=request.team_caps||{};
    if(plan?.revision!==request.revision+1||plan.daily!==request.daily||
       request.department_revision!==undefined&&plan.department_revision!==request.department_revision||
       Object.keys(actual).length!==Object.keys(expected).length||
       Object.keys(expected).some(team=>!Object.hasOwn(actual,team)||actual[team]!==expected[team]))return;
    if(!request.daily)return "Managed sessions are off. Work already in progress may still incur charges.";
    if(keyMatches)return "The saved session allowance matches your limits.";
  }else if(request.action==="resume_turn"){
    if(next.version===request.version&&next.enabled&&next.authorized&&next.held_turns&&
       !next.held_turns.some(item=>item.turn_id===request.turn_id))
      return "Turn #"+request.turn_id+" is no longer on hold.";
  }else if(next.version===request.version+1){
    if(request.action==="stop"&&!next.enabled)return "Hosted work is stopped. Outstanding calls may still incur usage.";
    const plan=next.inference_routes,grant=request.inference_routes;
    if(request.action==="start"&&next.enabled&&next.authorized&&keyMatches&&
       next.goal===request.goal.trim()&&next.budget===request.budget&&
       next.staffing===request.staffing&&next.capacity?.limit===request.concurrency&&
       (!grant||plan?.revision===grant.revision)&&JSON.stringify(plan?.active||[])===JSON.stringify(grant?.routes||[]))
      return "Work is enabled with the settings you selected.";
  }
}
function drawSettings(next){
  $("settings").dataset.ready="true";
  $("settings").dataset.independent=String(next.independent===true);
  $("hosting").hidden=false;
  $("agent-host").hidden=next.independent===true;
  if(openSharing){
    openSharing=false;
    $("hosting").open=true;
    $("sharing-title").focus({preventScroll:true});
    $("sharing-title").scrollIntoView({block:"start"});
  }
  if(next.independent){
    config=next;
    checkingSetting=pendingControl=null;
    $("agent-host").open=false;
    $("stop").hidden=$("start").hidden=$("maintenance").hidden=true;
    $("confirm").checked=false;
    $("go").disabled=$("stop").disabled=$("show").disabled=$("save").disabled=$("remove").disabled=true;
    $("reauth").hidden=session.fresh_until*1000>Date.now();
    $("remote-chat").hidden=!!next.founder_pending||!roster.has("coordinator");
    hideKey();clearKeyEdit();
    drawConnections(next);
    hosting.update();
    if($("resources").open)pool.update();
    return;
  }
  if(checkingSetting&&!busy){
    const request=checkingSetting, result=settingResult(next,request);
    const changed=request.action?next.version!==request.version:next.sessions?.revision!==request.revision;
    if(result){
      if(request.action==="start")edited.clear();
      if(request.request_id&&request.request_id===pendingControl?.id)pendingControl=null;
      notice(result);
    }else if(changed){
      notice(request.action?"Work settings changed. Check the current state before retrying.":
        "The session allowance changed. Check the current limits before retrying.");
    }else if(!$("workspace-notice").hasChildNodes())notice(unconfirmedSetting);
    if(result||changed)checkingSetting=null;
  }
  $("media-usage").hidden=!next.media?.bytes;
  if(next.media)text("media-usage","Chat attachments · "+(next.media.bytes/1048576).toFixed(1)+" of "+next.media.limit/1048576+" MiB");
  const changed=config && (config.key?.revision!==next.key.revision||config.version!==next.version||config.model!==next.model||
    config.workers!==next.workers||config.capacity?.limit!==next.capacity?.limit||!!config.routes!==!!next.routes);
  if(changed) {
    hideKey(); $("confirm").checked=false;
    if(editingRevision!==null&&editingRevision!==next.key.revision)notice("Saved keys changed. Review your entry before saving.");
    else if(edited.size)notice(next.enabled?"Work is running with different settings. Your edits are still here.":
      "Settings changed. Review your edits before starting work.");
  }
  if(!edited.has("goal"))$("goal").value=next.goal;
  if(!edited.has("limit"))$("limit").value=next.budget||"";
  if(!edited.has("staffing"))$("staffing").checked=next.staffing!==false;
  config=next;
  const active=next.enabled||next.active>0;
  $("start").hidden=next.enabled; $("stop").hidden=!next.enabled;
  $("staffing").disabled=$("goal").disabled=$("limit").disabled=busy;
  $("stop").disabled=busy;
  $("reauth").hidden=session.fresh_until*1000>Date.now();
  if(!$("reauth").hidden){hideKey();pool.hide();$("confirm").checked=false;}
  hosting.update();
  if($("resources").open) pool.update();
  $("go").disabled=!next.key.configured||busy||active||next.worker_online===false||!$("reauth").hidden;
  drawKeys();
  drawCapacity(next);
  drawWorker(next);
  drawHeld(next);
  models.draw(next,busy,$("reauth").hidden);
  managed.draw(next,busy,$("reauth").hidden);
  drawMaintenance(next);
}
function drawMaintenance(next){
  const item=next.maintenance;
  $("maintenance").hidden=!item;
  if(!item)return;
  text("maintenance-state",item.enabled?"Allowed":item.requested?"Review required":"Off");
  const pin=item.base?"Studio "+item.base.slice(0,10):"Current deployment";
  const summary=item.enabled?"Engineering can prepare private patches while hosted work is running.":
    item.ready?"Approval applies to this version and model.":"Verified source or isolated checks are unavailable.";
  text("maintenance-summary",pin+" · "+summary);
  $("maintenance-enable").hidden=item.enabled;
  $("maintenance-enable").disabled=busy||!item.ready||!next.key.configured||!$("reauth").hidden;
  $("maintenance-disable").hidden=!item.requested;
  $("maintenance-disable").disabled=busy;
}
function maintain(enabled){
  if(!owner()||busy||config?.independent||!config?.maintenance||view!=="settings")return;
  const {revision,base,registration}=config.maintenance;
  const data={enabled,revision};
  if(enabled){
    if($("maintenance-enable").disabled||$("maintenance-enable").hidden)return;
    if(!confirm("Allow ongoing private fixes for Studio "+base.slice(0,10)+"? Each job can use up to five "+
      config.model+" calls from the team's rolling limit and ten separately billed Vercel sandboxes. "+
      "Studio keeps one private source snapshot in Postgres, sends relevant files to OpenAI for "+
      "background processing with temporary storage and "+
      "runs the regression and six core Python suites in isolated sandboxes. No automatic merge or deployment."))return;
    Object.assign(data,{approved:true,base,registration,model:config.model,key_revision:config.key.revision,background:true});
  }else if(!$("maintenance-disable").hidden&&!$("maintenance-disable").disabled){
    if(!confirm("Stop new Studio fixes? Open Review for work already in progress."))return;
  }else return;
  change(async()=>{
    await api("maintenance",data);
    if(!retired)notice(enabled?"The coordinator can request Studio fixes on this version.":"New automatic fixes are off.");
  });
}
$("maintenance-enable").onclick=()=>maintain(true);
$("maintenance-disable").onclick=()=>maintain(false);
let thread=null, audience=null, briefing=null, focusJob=0, maxWork=6, maxChats=6, chatKind="";
let chatPage=1,filterRemote=false,revealChats=false;
let projectPage=1,revealProjects=false;
$("team-threads").onclick=()=>{
  chatPage=1;chatKind="";maxChats=6;filterRemote=false;revealChats=true;briefing=null;
  for(const item of $("chat-filter").children)item.setAttribute("aria-pressed",String(!item.dataset.kind));
  location.hash="activity";
};
function memberName(id){
  return roster.get(id)?.name||briefing?.retired.find(p=>p.id===id)?.name||
    (waitingRoster?.group?.members.includes(id)?"Loading name…":"Former member");
}
let openingHistory;
function resetThread(){
  apps?.leave();
  openingHistory?.abort();
  openingHistory=null;
  delivery=null;
  tools.reset(!!selected&&$("detail").open);
  preferences.reset();guidance.reset();inspection.reset();portraits.show(null);
  // Release the local previews before revoking the previous member's
  // preview mode. Otherwise teardown redraws an image during pagehide.
  steering.reset();chat.reset();
  clearSchedule();
  clearTimeout(meetReadTimer);
  meetRead=meetRequest=null;
  $("meet-notice").hidden=true;
  setFormer(false);
  drawMeet();
  $("group-status").hidden=true;$("group-status").replaceChildren();
  inboxTarget=null;pageTrail=[];inbox.release();
  text("reply-hold","");
  stopWatching();
  waitingRoster=null;
  direct=null;$("direct-mode").hidden=true;$("direct-now").checked=true;
  voice.select(null);
  thread=null;audience=null;
  $("audience").hidden=true;$("send").hidden=false;
  text("chat-label","Private messages");text("chat-badge","Owner only");
}
function clearBriefing(){
  site.close();research.clear();resetThread();briefing=null;returningWork=undefined;focusJob=0;
  maxWork=maxChats=6;chatPage=1;filterRemote=revealChats=false;
  projectPage=1;revealProjects=false;
  decisionWait(null);
  $("initiatives").replaceChildren();$("conversations").replaceChildren();
  $("description").textContent=$("person").textContent="";
}
function threadTitle(row){
  return row.title||row.thread.split(":").slice(1).map(memberName).join(" & ");
}
function loadingMessages(){
  return showProgress(node("div","chat-loading"),"Loading messages…","Still loading messages…");
}
function chatUnavailable(){
  const loading=$("messages").querySelector(".chat-loading");
  if(!loading)return;
  const line=node("div","read-retry"),retry=node("button","","Retry");
  retry.type="button";
  retry.onclick=()=>{
    loading.replaceWith(loadingMessages());
    requestHistory();
  };
  line.append("Couldn’t load messages.",retry);
  loading.replaceChildren(line);
}
function openConversation(fresh=false){
  if(!$("detail").open){
    const source=document.activeElement?.closest("#conversations [data-thread]");
    returnMemberFocus=source?{thread:source.dataset.thread}:memberFocus();
    $("detail").showModal();
  }
  rail.begin(fresh);
  if(!owner())return;
  // The owner may open a DM as soon as the roster arrives, before
  // the rest of Work has finished and started the live connection.
  stream.start();
  // History has its own server-side authorization. A thread switch shouldn't
  // restart the dashboard or queue behind a slow read on the serial socket.
  const box=$("messages");
  if(!box.childElementCount)box.append(loadingMessages());
  requestHistory(fresh);
}
function requestHistory(fresh=false){
  openingHistory?.abort();
  if(!fresh&&hasRail()){
    const opening=openingHistory=new AbortController();
    readChat(session,stream.idle()?undefined:opening.signal).catch(error=>{
      // A transport failure already has an in-place retry. A denial needs a
      // new permissions check before showing anything from this history.
      if(!retired&&!opening.signal.aborted&&error.status===403)refresh();
    }).finally(()=>{
      if(openingHistory===opening)openingHistory=null;
    });
  }else refresh();
}
function showConversation(row,fresh=false,cursor=null){
  const [kind,id]=row.thread.split(":");
  if(row.people&&kind==="group")returnChannel=row.thread;
  if(kind==="dm"&&roster.has(id)){inspect(id,cursor);return;}
  resetThread();thread=row.thread;selected=thread;version++;
  messageCursor=cursor;pendingPost=null;
  chat.begin({title:threadTitle(row),sub:kind==="group"?"Channel":"Private exchange · Read only",group:kind==="group",person:kind==="group",
    channel:kind==="group"&&session.channel_previews===true});
  tools.begin();
  text("description","Loading conversation…");
  text("chat-label","Messages");text("chat-badge",kind==="group"?"Channel":"Read only");
  $("draft").value="";$("reports").replaceChildren();$("messages").replaceChildren();$("recent").replaceChildren();
  text("receipt","");
  $("pages").hidden=$("send").hidden=true;$("chat").hidden=false;
  openConversation(fresh);
}
const groupReceipts={restore:"Back in Channels.",archive:"Archived. A new message will bring it back.",
  done:"Concluded.",vote:"Your agreement was recorded."};
function groupStatus(group,paused){
  const box=$("group-status"),s=group.status;
  box.hidden=!s;
  if(!s)return;
  const receipt=$("receipt").textContent;
  if((receipt===groupReceipts.archive&&!s.archived)||(receipt===groupReceipts.restore&&s.archived)||
     (receipt===groupReceipts.done&&!s.concluded)||
     (receipt===groupReceipts.vote&&(!s.agreed||s.can_agree||s.concluded)))text("receipt","");
  const labels=[s.concluded?"Concluded":s.stale?"Stale":"",s.archived?"Archived":""].filter(Boolean);
  if(labels.length)$("sector").textContent+=" · "+labels.join(" · ");
  const waiting=s.waiting?.filter(id=>!paused.includes(id)).map(memberName).join(", ");
  const info=[waiting?"Waiting for "+waiting+".":"",s.reason,
    !s.concluded&&s.agreed?s.agreed+" of "+s.total+" agreed to conclude.":""].filter(Boolean).join(" ");
  const signature=JSON.stringify([s,info,!!messageCursor]);
  if(box.dataset.key===signature&&box.childNodes.length)return;
  box.dataset.key=signature;
  const actions=node("div","buttons");
  box.replaceChildren();
  if(info)box.append(node("p","",info));
  if(messageCursor){
    box.append(node("small","","Return to the latest message to manage this discussion."));
    return;
  }
  function option(action,label){
    const button=node("button","",label);
    button.type="button";
    button.onclick=()=>{
      if(busy||retired||!owner()||selected!=="group:"+group.id||box.dataset.key!==signature)return;
      change(async()=>{
        const result=await api("group",{action,group_id:group.id,checkpoint:s.checkpoint,
          version:state.version,request_id:crypto.randomUUID()});
        if(selected==="group:"+group.id&&!chat.hasDraft()&&!tools.hasDraft()&&!pendingPost)
          text("receipt",action==="restore_group"?groupReceipts.restore:action==="archive_group"?
            groupReceipts.archive:result.concluded?groupReceipts.done:groupReceipts.vote);
      });
    };
    actions.append(button);
  }
  if(s.can_agree)option("conclude_group","Agree to conclude");
  if(s.archived)option("restore_group","Restore channel");
  else if(s.can_archive!==false)option("archive_group","Archive channel");
  box.append(actions);
}
function checkingDelivery(group){
  return pendingPost?.uncertain&&pendingPost.payload.revision!==group?.revision;
}
function drawAudience(list){
  if(!list.group?.id){
    text("description","");
    if(list.thread.startsWith("pair:")){
      const first=$("profile-toggle").disabled;
      $("profile-toggle").disabled=false;
      if(first)tools.profile();
      $("reports").replaceChildren(...list.thread.split(":").slice(1).filter(id=>roster.has(id)).map(id=>{
        const b=node("button","sub","Message "+memberName(id).split(" ")[0]);
        b.onclick=()=>inspect(id);return b;
      }));
    }
    return;
  }
  const next=list.group;
  if(next.title)text("person",next.title);
  if(next.members.some(id=>!roster.has(id))){
    $("group-status").hidden=true;
    $("post").disabled=true;
    $("audience").hidden=true;
    $("manage-group").hidden=true;
    text("description","Refreshing channel members…");
    // Keep the last confirmed revision. Never silently rebase an unsent draft.
    waitingRoster=list;
    return;
  }
  waitingRoster=null;
  const changed=audience&&(audience.revision!==next.revision||audience.id!==next.id);
  const review=checkingDelivery(next)||changed&&!!(chat.hasDraft()||pendingPost);
  const recipients=next.members.map(memberName).concat((next.people||[]).map(p=>p.name));
  // The owner is part of the audience, but never an additional recipient.
  const total=1+recipients.length;
  text("sector",total+(total===1?" member":" members"));
  groupStatus(next,list.reply_holds||[]);
  $("manage-group").hidden=false;
  $("manage-group").onclick=()=>picker.open(next);
  text("description",recipients.join(" · ")||"No current members");
  if(returnChannel===list.thread&&owner()&&!busy){returnChannel=null;picker.open(next,"people");}
  $("send").hidden=!recipients.length&&!chat.hasDraft();
  $("audience").hidden=!review||!recipients.length;
  $("post").disabled=busy||!recipients.length||!!review;
  if(!recipients.length){
    text("receipt","No active members. Add someone before sending.");
    if(!$("detail").dataset.side)tools.profile();
    return;
  }
  if($("receipt").textContent==="No active members. Add someone before sending.")text("receipt","");
  if(!review){audience=next;return;}
  tools.profile();
  const uncertain=pendingPost?.uncertain;
  text("receipt",uncertain?"Delivery unconfirmed. Check the original message before sending to the new members.":
    "Membership changed. Review the recipients before sending.");
  text("audience",uncertain?"Check delivery":"Review channel members");
  $("audience").onclick=()=>{
    if(busy||selected!==list.thread)return;
    const prior=pendingPost;
    if(prior?.uncertain){
      // An old revision can only retrieve its receipt or conflict. It cannot
      // submit a new post to the changed group. Don't mint a second ID.
      change(async()=>{
        try{
          await api("group-message",prior.payload);
          if(prior!==pendingPost)return;
          pendingPost=null;prior.saved();
          text("receipt","Already delivered to the earlier channel.");
        }catch(error){
          if(prior!==pendingPost)return;
          if(error.status!==409)throw error;
          prior.uncertain=false;pendingPost=null;text("receipt","Review the new members before sending.");
        }
      });
      return;
    }
    if(!confirm("Use this audience?\n"+recipients.join(", ")))return;
    audience=next;pendingPost=null;$("audience").hidden=true;$("post").disabled=false;
    text("receipt",chat.resetAnalysis()?"Recording analysis reset. Select it again to share with this channel.":"");
  };
}
function openDecision(source){
  return decisions.open(source,state.inbox,view==="activity"?briefing?.items:null);
}
function showWorkspace(user){
  text("account",user.email+" · "+user.role);
  $("human-channels").hidden=user.role!=="viewer"||!user.channels;
  $("prefs").hidden=$("engineering-tab").hidden=!owner();
  $("profile").hidden=$("workspace").hidden=$("nav").hidden=false;
}
function workSections(){
  $("shared-activity").hidden=!!(owner()&&session?.briefing);
  $("briefing").hidden=!$("shared-activity").hidden;
}
// A disclosure can open before we know the roster. Only defer its
// first read. Closing it or leaving Work cancels that intent.
$("activity").addEventListener("toggle",event=>{
  const box=event.target;
  if(box.parentNode!==$("activity")||!box.ontoggle)return;
  if(!state&&box.open){
    box.setAttribute("aria-busy","true");
    event.stopPropagation();
  }else box.removeAttribute("aria-busy");
},true);
function adoptRoster(next){
  // A reserved seat in an older snapshot is not a person the owner can contact.
  state=next.founder_pending?{...next,members:[]}:next;
  roster=new Map(state.members.map(p=>[p.id,p]));
  if(view!=="activity"||!owner()||document.hidden)return;
  for(const box of $("activity").querySelectorAll(":scope > details[aria-busy]")){
    box.removeAttribute("aria-busy");
    if(box.open&&!box.hidden)box.ontoggle();
  }
}
let returningWork;
function prepareWork(){
  if(!session||retired||Date.now()>=session.expires_at*1000){
    $("workspace").hidden=true;return;
  }
  // Only the section headings are known now. Don't paint a previous
  // visit's conversations or an empty result while checking this visit.
  // Keep edits in expanded cards off the page. drawWork only restores
  // a card after matching its current revision, evidence and media.
  returningWork??=expandedWork();
  briefing=null;
  for(const id of ["initiatives","conversations","timeline","jobs","owner-wait","research-scopes"])$(id).replaceChildren();
  for(const id of ["owner-wait","research-scopes","project-back","show-more","chat-back","chat-more",
    "stale-filter","archived-filter"])$(id).hidden=true;
  showWorkspace(session);
  workSections();
  learning.update(view);
  peers.update();
  tools.update(true);
  $("activity").setAttribute("aria-busy","true");
  $("activity").classList.toggle("awaiting-knowledge",!state&&owner()&&session.conversations===true);
  if(!state)text("working-label","Activity");
  $("briefing").inert=true;
  showProgress($("sync"),"Loading work…","Still loading…");
}
let briefingCoordinator;
function drawBriefing(next){
  if(chatPage>1&&!next.threads.length&&!next.more_threads){
    changePage(chatPage-1);
    return;
  }
  const cards=projectPage===1?next.items:next.items.filter(item=>item.category==="Project");
  if(projectPage>1&&!cards.length&&!next.more_projects){
    changeProjectPage(projectPage-1);
    return;
  }
  site.check(next.items,expires());
  const coordinator=roster.get("coordinator")?.name;
  const same=briefing&&briefingCoordinator===coordinator&&JSON.stringify(briefing)===JSON.stringify(next);
  briefingCoordinator=coordinator;
  briefing=next;
  if(same&&$("initiatives").childNodes.length)return decisionWait(next.owner_wait,state.now,memberName,true);
  const focused=document.activeElement;
  const keep=$("briefing").contains(focused)&&!revealProjects&&!revealChats;
  const top=keep&&focused.getBoundingClientRect().top;
  // Anchor the lower column when the user has scrolled far enough to
  // see the history rows, without moving someone reading an initiative.
  const historyPane=$("conversations").closest("section");
  const readingHistory=$("activity").hasAttribute("aria-busy")&&!selected&&!keep&&!revealProjects&&!revealChats&&
    scrollY>0&&!document.querySelector("dialog[open]")&&$("conversations").getBoundingClientRect().bottom<=innerHeight+1;
  const historyTop=readingHistory&&historyPane.getBoundingClientRect().top;
  text("initiatives-title",projectPage===1?"Initiatives":"Projects · page "+projectPage);
  research.draw(next.research,next.benchmarks,next.measurements);
  drawWork(cards.slice(0,maxWork),{
    measurements:next.measurements,memberName, elapsed, available:id=>roster.has(id),
    decide:openDecision,
    storyboard:body=>api("storyboard",body),
    details:item=>api("briefing",null,"&item="+item.category.toLowerCase()+":"+item.id),
    browser:item=>{
      if(!owner()||busy||retired)return;
      if(!(expires()>Date.now())){notice("Sign in again to review website access.");return;}
      site.open(item,memberName(item.lead_id),expires());
    },
    review:id=>{focusJob=id;issues.select(id);location.hash="engineering";},
    ask(actor,ref,title,prompt){
      inspect(actor);
      $("draft").value=prompt||"Catch me up on "+ref+" — "+title+".";
      chat.resize();$("draft").focus();
    }
  },returningWork);
  returningWork=undefined;
  decisionWait(next.owner_wait,state.now,memberName);
  $("project-back").hidden=projectPage===1;
  $("show-more").hidden=maxWork>=cards.length&&!next.more_projects;
  text("show-more",maxWork>=cards.length&&next.more_projects?"More projects":"Show more");
  if(revealProjects){
    revealProjects=false;
    $("initiatives-title").scrollIntoView({block:"start"});
  }
  for(const kind of ["stale","archived"]){
    const count=next[kind+"_groups"]||0,filter=$(kind+"-filter");
    filter.hidden=!count&&chatKind!==kind;
    filter.textContent=(kind==="stale"?"Stale":"Archived")+" ("+count+")";
  }
  const filtered=next.threads.filter(row=>!chatKind||row.thread.startsWith(chatKind+":")||
    ((chatKind==="stale"||chatKind==="archived")&&row[chatKind]));
  const rows=filtered.slice(0,maxChats).map(row=>{
    const btn=node("button","lineitem"),copy=node("span","copy");
    btn.dataset.thread=row.thread;
    copy.append(node("strong","",threadTitle(row)),node("small","",row.preview||"New conversation"));
    const badge=row.thread.startsWith("group:")?"# ":row.thread.startsWith("pair:")?"↔ ":"";
    if(badge)copy.firstChild.prepend(badge);
    for(const kind of ["stale","concluded","archived"]){
      if(row[kind])copy.append(node("span","chat-state "+kind,kind[0].toUpperCase()+kind.slice(1)));
    }
    btn.append(copy,node("small","",row.created_at?elapsed(row.created_at):"New"));
    btn.onclick=e=>{showConversation(row);if(!e.detail)chat.focusComposer();};return btn;
  });
  $("conversations").replaceChildren(...(rows.length?rows:[node("p","empty",
    chatKind==="archived"?"No archived channels.":chatKind==="stale"?"No stale channels.":"Team chats will appear here.")]));
  $("chat-back").hidden=chatPage===1;
  $("chat-more").hidden=maxChats>=filtered.length&&!next.more_threads;
  $("chat-more").dataset.older=String(!!next.more_threads&&maxChats>=filtered.length);
  text("chat-more",maxChats>=filtered.length&&next.more_threads?"Older conversations":"Show more");
  if(keep&&document.activeElement===document.body){
    const current=focused.isConnected?focused:rows.find(b=>b.dataset.thread===focused.dataset.thread);
    current?.focus({preventScroll:true});
    if(current&&scrollY&&top>=0&&top<innerHeight)scrollBy(0,current.getBoundingClientRect().top-top);
    if(!current&&focused.dataset.thread)restoreMemberFocus({thread:focused.dataset.thread});
  }
  if(readingHistory)scrollBy(0,historyPane.getBoundingClientRect().top-historyTop);
  if(revealChats){
    revealChats=false;
    $("chat-filter").closest("section").scrollIntoView({block:"start"});
  }
}
for(const b of $("chat-filter").children)b.onclick=()=>{
  if(!briefing)return;
  for(const item of $("chat-filter").children)item.setAttribute("aria-pressed",String(item===b));
  chatKind=b.dataset.kind;maxChats=6;
  if(filterRemote||chatPage>1||briefing.more_threads||["archived","stale"].includes(chatKind)){
    filterRemote=!!chatKind;
    changePage(1);return;
  }
  const next=briefing;briefing=null;drawBriefing(next);
};
function changeProjectPage(next){
  projectPage=next;maxWork=6;version++;revealProjects=true;
  briefing=null;
  $("initiatives").replaceChildren(showProgress(node("p","empty"),"Loading…","Still loading initiatives…"));
  $("project-back").hidden=$("show-more").hidden=true;
  refresh();
}
$("project-back").onclick=()=>changeProjectPage(Math.max(1,projectPage-1));
$("show-more").onclick=()=>{
  if(!briefing)return;
  const count=projectPage===1?briefing.items.length:briefing.items.filter(i=>i.category==="Project").length;
  if(maxWork>=count&&briefing.more_projects){changeProjectPage(projectPage+1);return;}
  maxWork+=10;const next=briefing;briefing=null;drawBriefing(next);
};
function changePage(next){
  chatPage=next;maxChats=12;version++;revealChats=true;
  briefing=null;
  $("conversations").replaceChildren(showProgress(node("p","empty"),"Loading…","Still loading conversations…"));
  $("chat-more").hidden=$("chat-back").hidden=true;
  refresh();
}
$("chat-back").onclick=()=>changePage(Math.max(1,chatPage-1));
$("chat-more").onclick=()=>{
  if(!briefing)return;
  if($("chat-more").dataset.older==="true"){changePage(chatPage+1);return;}
  maxChats+=12;const next=briefing;briefing=null;drawBriefing(next);
};
$("remote-chat").onclick=$("ask-aster").onclick=()=>{inspect("coordinator");$("draft").focus();};
function calendarTag(value=""){
  // Copy only the exact tag from this private read. It is independent of
  // connector health and does not grant admission or start voice.
  const panel=$("calendar-invite"),tag=$("calendar-tag"),button=$("copy-calendar-tag");
  if(typeof value!=="string")value="";
  if(tag.textContent===value)return;
  tag.textContent=value;
  panel.hidden=!value;
  text("calendar-copy-status","");
  button.disabled=!value;
  const person=selected;
  button.onclick=!value?null:async function copy(){
    if(currentMember()!==person||document.hidden||!$("detail").open||$("person-more").hidden||
       Date.now()>=session.expires_at*1000||button.disabled)return;
    button.disabled=true;
    let receipt="Copied";
    try{await navigator.clipboard.writeText(value);}
    catch{receipt="Select the tag to copy it manually.";}
    if(button.onclick!==copy)return;
    button.disabled=false;
    text("calendar-copy-status",receipt);
    if($("detail").open&&!$("person-more").hidden)panel.scrollIntoView({block:"nearest"});
  };
}
function clearSchedule(){
  memberDetails=null;
  meetVideo.show(null);
  chat.previews(false);
  calendarTag();
  for(const id of ["member-schedule","member-calendar","member-meet","member-voice-note"]){
    $(id).hidden=true;
    text(id,"");
  }
}
function invitationTime(item,instant,stamp){
  // Calendar supplies the offset in effect on this date. A browser may still
  // have older daylight-saving rules. Never shift the underlying instant.
  const local=item.local_start;
  if(typeof local==="string"&&item.time_zone===Intl.DateTimeFormat().resolvedOptions().timeZone&&
     /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d\d:\d\d$/.test(local)&&Date.parse(local)===instant*1000){
    return new Date(local.slice(0,19)+"Z").toLocaleString([],{dateStyle:"medium",timeStyle:"short",timeZone:"UTC"});
  }
  return stamp(instant);
}
function invitationDetails(calendar,now,stamp,hasMeet){
  if(calendar?.state==="unavailable")return ["Calendar unavailable.",""];
  if(calendar?.state!=="checked"||!Array.isArray(calendar.invitations))return ["",""];
  let next;
  for(const item of calendar.invitations){
    const start=Date.parse(item?.start)/1000,end=Date.parse(item?.end)/1000;
    if(end>now&&end>start&&(!next||start<next.start))next={start,item};
  }
  if(!next)return ["Calendar · No eligible invitations.",""];
  const title=typeof next.item.title==="string"?next.item.title.trim():"";
  const label=title&&!/https?:\/\/|www\.|meet\.google\.com|@/i.test(title)?title:"Invitation";
  let meet=meetHealth(calendar.meet_connector);
  if(hasMeet)meet=calendar.meet_connector==="checked"?"Meet connector checked in. See attendance below.":
    "Meet connector needs attention. See current attendance below.";
  else if(calendar.meet_connector==="checked"&&next.start<=now)
    meet="Meet connector checked in. No current Meet invitation is confirmed for this member.";
  return ["Calendar · "+invitationTime(next.item,next.start,stamp)+" · "+label,meet];
}
function memberStatus(){
  const p=roster.get(selected);
  portraits.show(p);
  if(thread||!p)return clearSchedule();
  const manager=roster.get(p.manager_id);
  text("description",memberRole(p)+(manager?" · Reports to "+manager.name:"")+
    " · "+(activityLabel(p)||lastActivity(p)));
  text("profile-work",p.assignment?(p.assignment.active?"Assigned":"Last task")+" · "+elapsed(p.assignment.at)+
    "\n"+p.assignment.title:"View tasks and discussions");
  if(!owner()||retired||memberDetails?.member!==p.id)return clearSchedule();
  calendarTag(p.independent?memberDetails.calendarTag:"");
  $("member-voice-note").hidden=!p.independent&&!memberDetails.avatar&&!memberDetails.voiceUnavailable;
  text("member-voice-note",memberDetails.voiceUnavailable?
    "Calls unavailable. Check the configured faces and voices. Messages still work.":memberDetails.avatar&&voiceAllowed()?
    "Anam handles call audio and the agent’s video. Private transcript stays on the agent. Calls can incur charges.":
    !p.independent?"":memberDetails.sharedVoice?
    (memberDetails.privateTranscript?"Calls use paid OpenAI voice. Private transcript stays on the agent.":
      "Calls use paid OpenAI voice. Studio saves call transcripts.") :
    "Studio voice is unavailable. Independent agents can opt in from their own worker.");
  const plan=memberDetails.schedule;
  const stamp=t=>new Date(t*1000).toLocaleString([],{dateStyle:"medium",timeStyle:"short"});
  const now=Math.max(plan?.at||0,state.now);
  const [invitation,meet]=invitationDetails(memberDetails.calendar,now,stamp,memberDetails.hasMeet);
  $("member-meet").hidden=!meet||!voiceAllowed();
  text("member-meet",voiceAllowed()?meet:"");
  meetVideo.show(session.voice?p:null,voiceAllowed());
  $("member-calendar").hidden=!invitation;
  text("member-calendar",invitation);
  if(!plan){
    $("member-schedule").hidden=true;
    text("member-schedule","");
    return;
  }
  const recent=check=>check&&check.at<=plan.at&&check.at>now-86400;
  const lines=[];
  if(!plan.enabled||!state.enabled)lines.push("Routine turns paused");
  else if(plan.held)lines.push("On hold for your review");
  else if(!p.working){
    if(plan.next_at==null)lines.push("No routine turn planned");
    else lines.push(plan.next_at<=now?"Routine turn due":
      "Next routine turn planned for "+stamp(plan.next_at));
  }
  if(manager&&recent(plan.included)&&plan.included.manager===manager.id)
    lines.push("Included in "+manager.name+"’s team check · "+stamp(plan.included.at));
  if(recent(plan.team)){
    const n=plan.team.reports;
    lines.push("Team check · "+n+" direct report"+(n===1?"":"s")+" · "+stamp(plan.team.at));
  }
  text("member-schedule",lines.join("\n"));
  $("member-schedule").hidden=!lines.length;
}
function drawReports(id){
  const reports=state.members.filter(m=>m.manager_id===id);
  const shown=$("reports").querySelectorAll("button");
  if(shown.length===reports.length&&reports.every((p,i)=>shown[i].dataset.report===p.id&&shown[i].textContent===p.name))return;
  $("reports").replaceChildren();
  if(reports.length){
    $("reports").append(node("h3","","Direct reports"));
    for(const m of reports) {
      const b=node("button","sub",m.name);
      b.dataset.report=m.id;
      b.onclick=()=>{if(canLeaveChat())inspect(m.id);};
      $("reports").append(b);
    }
  }
}
function inspect(id,cursor=null){
  const p=roster.get(id);if(!p)return;
  resetThread();
  if(owner()&&session.voice&&!p.independent){voice.select(p);voice.meeting("loading");}
  selected=id; version++;pendingPost=null;messageCursor=cursor;$("pages").hidden=true;
  chat.begin({title:p.name,sub:memberRole(p),person:true,owner:owner(),independent:p.independent});
  tools.begin();
  chat.presence(roster,selected,thread);
  memberStatus();
  drawReports(id);
  $("draft").value="";$("chat").hidden=!owner();
  $("messages").replaceChildren(); $("recent").replaceChildren(); text("receipt","");
  drawDirect();
  openConversation();
}
function canLeaveChat(){
  if(tools.busy())return false;
  const draft=chat.hasDraft()||tools.hasDraft();
  const warning=tools.uncertain()?"Delivery of your thread reply is unconfirmed. ":"";
  if(draft&&busy&&pendingPost?.dispatched)return confirm(warning+"Your message may still be delivered. Close this chat and discard any unsaved edits?");
  if(warning||pendingPost?.uncertain)return confirm(warning+(pendingPost?.uncertain?"Message delivery is unconfirmed. ":"")+
    (chat.hasDraft()||profileEdits()?"Leave without checking and discard unsaved edits?":"Leave without checking delivery?"));
  if(guidance.editing())return confirm("Leave this chat and discard unsaved profile and message drafts?");
  if(preferences.editing())return confirm(draft?
    "Discard your draft and unsaved voice and memory changes?":"Discard unsaved voice and memory changes?");
  return !draft||confirm("Discard the unsent draft?");
}
function leaveChat(){
  if(!canLeaveChat())return;
  selected=null;version++;pendingPost=null;
  $("messages").replaceChildren();$("recent").replaceChildren();$("reports").replaceChildren();
  returnChannel=null;rail.clear();resetThread();$("detail").close();
  // Reset the dialog and search results, but keep the authorized launcher.
  // Opening a conversation can invalidate a pending briefing. Resume an
  // interrupted Work view now instead of waiting for the next poll.
  if(!retired&&session)rail.update();
  restoreMemberFocus(returnMemberFocus);
  returnMemberFocus=null;
  if(view==="activity"&&!briefing&&owner()&&session.briefing)readView();
}
$("close").onclick=leaveChat;
$("detail").oncancel=e=>{e.preventDefault();if(!rail.back()&&!tools.collapse())leaveChat();};
$("activity").addEventListener("click",event=>{
  if(!event.target.closest('a[href="/signin.html?confirm=1#activity"]'))return;
  if(!owner()||retired||busy||view!=="activity"){event.preventDefault();return;}
  if((edited.size||$("issue").value||chat.hasDraft()||tools.hasDraft()||pendingPost||pendingControl||
      learning.hasDraft()||community.hasDraft())&&
    !confirm("Discard unsaved edits and drafts to confirm your account?"))event.preventDefault();
});
$("meet-video-confirm").onclick=$("call-renew").onclick=e=>{
  e.preventDefault();
  if(!owner()||!selected||thread||busy||retired)return;
  if(!canLeaveChat())return;
  // Only the roster ID travels through sign-in. Never store a private draft.
  location.assign("/signin.html?confirm=1#member="+encodeURIComponent(selected));
};
function openQuote(id,reply){
  const box=$("messages");
  if(!owner()||retired||!box.contains(reply)||!Number.isSafeInteger(id+1)||id<=0)return;
  const post=box.querySelector('article[data-message="'+id+'"]');
  if(post)return focusMessage(post);
  // Remember positions and IDs only. Both pages are read with current access.
  const top=box.getBoundingClientRect().top,posts=[...box.querySelectorAll("article[data-message]")];
  const offset=reply.getBoundingClientRect().top-top;
  const pageStart=Number(posts.find(row=>row.getBoundingClientRect().bottom>top)?.dataset.message);
  const pageEnd=Number(posts.at(-1)?.dataset.message);
  inboxTarget={thread:conversation(),id,quote:true};
  openPage(id+1,[...pageTrail,{cursor:messageCursor,id:Number(reply.dataset.message),offset,pageStart,pageEnd}]);
}
function openPage(cursor,trail=[]){
  pageTrail=trail;
  meetRead=null;
  clearSchedule();
  text("latest","Back to latest");
  // Preserve the log height. Loading a page must not look like a resize
  // at the end of an empty chat when Back will restore the very top.
  chat.page();messageCursor=cursor;version++;$("pages").inert=true;
  $("messages").replaceChildren(loadingMessages());
  requestHistory();
}
function setFormer(value){
  if(value)apps?.leave();
  $("detail").classList.toggle("former",value);
  $("former-note").hidden=!value;
  $("draft").readOnly=value;
  $("post").disabled=busy||value;
  if(value){
    preferences.reset();guidance.reset();inspection.reset();portraits.show(null);
    clearSchedule();
    $("direct-mode").hidden=true;
    drawMeet();
  }
}
function drawDirect(){
  const show=owner()&&session.direct_model&&roster.has(selected)&&!roster.get(selected).independent&&!thread&&!state.enabled&&!steering.selected();
  const bar=$("direct-mode");
  // A Stop in another tab must never turn a queued draft into a paid request.
  if(show&&bar.hidden&&chat.hasDraft())$("direct-now").checked=false;
  bar.hidden=!show;
  if(!show){
    chat.previewPost();
    $("post").title=steering.selected()?"Send to task":"Send";
    return;
  }
  const pending=replying.has(selected)||direct?.state==="pending";
  $("direct-now").disabled=busy||pending;
  $("direct-ask").hidden=pending||direct?.state!=="saved"||!!messageCursor;
  $("direct-ask").disabled=busy;
  $("post").disabled=busy||pending;
  $("post").title=$("direct-now").checked?"Send and request a reply · 1 API call":"Queue for team start";
}
$("direct-now").onchange=drawDirect;
$("steer").addEventListener("click",()=>queueMicrotask(drawDirect));
async function requestReply(member,id,revision,model){
  if(retired||!owner()||!roster.has(member)||replying.has(member)||!id)return;
  const here=()=>!retired&&selected===member&&!thread;
  $("receipt").dataset.reply=String(id);
  replying.set(member,id);
  if(here()){
    text("receipt","Waiting for "+memberName(member)+"…");
    drawDirect();
  }
  // The enclosing message save already refreshes the chat and dashboard.
  // A manual Get reply needs only the local waiting state until completion.
  try{
    const result=await api("reply",{member_id:member,event_id:id,version:revision,model,confirm_spend:true});
    if(!here())return;
    const fee=result.state==="unconfirmed"?" An API call may have been billed.":"";
    text("receipt",result.state==="answered"?"":result.state==="pending"?"Reply in progress…":
      (result.notice||"Reply unconfirmed.")+fee);
  }catch(error){
    if(here())text("receipt",error.status?"Message saved. "+error.message:
      "Message saved. Checking for a reply. No automatic retry.");
  }finally{
    replying.delete(member);
    if(!retired){version++;refresh();}
  }
}
$("direct-ask").onclick=()=>{
  if(!busy&&!$("direct-mode").hidden&&!$("direct-ask").hidden&&direct?.state==="saved"){
    requestReply(selected,direct.id,state.version,session.direct_model);
  }
};
let meetRequest=null,lastMeet=null,meetTimer,meetStale=false,meetRead=null,meetReadTimer;
function voiceAllowed(){
  return !memberDetails?.voiceUnavailable&&(!roster.get(selected)?.independent||memberDetails?.sharedVoice===true);
}
function liveVisit(){
  // Only a recent, displayed DM read can offer Live delivery. A delayed poll,
  // action receipt or an old page cannot authorize a new visit.
  const now=Date.now();
  if(!meetRead||!voiceAllowed()||meetRead.member!==currentMember()||messageCursor||steering.selected()||
     document.hidden||!$("detail").open||$("meet-bar").hidden||!$("meet-notice").hidden||
     $("alert").dataset.offline||now>=session.expires_at*1000||performance.now()>=meetRead.until||
     meetRequest||meetStale||voice.active()||lastMeet?.state!=="connected"||
     !Number.isSafeInteger(lastMeet.ends)||now>=lastMeet.ends*1000||
     typeof lastMeet.reference!=="string"||!/^[a-f0-9]{20}$/.test(lastMeet.reference)||
     meetRead.reference!==lastMeet.reference)return null;
  return lastMeet.reference;
}
$("meet-dismiss").onclick=()=>{$("meet-notice").hidden=true;chat.showDelivery();};
function drawMeet(meet,stale=false){
  // A fresh server observation supersedes the operation on the old visit.
  // A late response must neither redraw it nor unlock the next operation.
  const person=selected;
  clearTimeout(meetTimer);
  if(meetRequest?.person!==person)meetRequest=null;
  if(!roster.has(person))meet=null;
  // An existing Leave action stays available even after voice permission ends.
  const allowed=voiceAllowed();
  if(!allowed&&!meet?.actions.includes("leave"))meet=null;
  if(meetRequest&&(!meet||!allowed&&meetRequest.choice!=="leave")){
    // Losing the invitation does not confirm the outcome of this request.
    text("meet-warning","Earlier Meet "+(meetRequest.choice==="leave"?"Leave":"change")+" unconfirmed. Check Meet.");
    $("meet-notice").hidden=false;
    meetRequest=null;
  }
  lastMeet=meet||null;
  const expired=()=>!!meet?.ends&&Date.now()>=meet.ends*1000;
  meetStale=stale||expired();
  if(meet?.ends&&!expired()){
    meetTimer=setTimeout(()=>drawMeet(meet,true),meet.ends*1000-Date.now());
  }
  if(meetRequest&&meetRequest.reference!==meet.reference){
    if(meetRequest.choice!=="leave"||!meet.actions.includes("leave"))meetRequest=null;
    else meetRequest={person,reference:meet.reference,choice:"leave",failed:true};
  }
  const transferring=meetRequest&&!meetRequest.failed&&meetRequest.choice!=="leave";
  if(transferring||["return","connected","connecting"].includes(meet?.state))voice.prepareTransfer();
  voice.meeting(meetStale?"loading":transferring?"return":meet?.state);
  const bar=$("meet-bar"),leave=$("meet-leave"),back=$("meet-return");
  bar.hidden=!meet;
  chat.showDelivery();
  if(!meet){
    leave.onclick=back.onclick=null;
    text("meet-status","");
    return;
  }
  const waiting=voice.active()&&["ready","return"].includes(meet.state);
  const label=waiting?"waiting for your call to end":{ready:"waiting to join",active:"connecting",return:"rejoining",decide:"disconnected",
    waiting:"waiting for confirmation",dropped:"checking connection",out:"out of call"}[meet.state]||meet.state;
  const warning=meetRequest?.failed?" · "+(meetRequest.choice==="leave"?"Leave unconfirmed. Try again.":"Change unconfirmed. Try again."):"";
  text("meet-status",meetStale?"Meet · status unconfirmed. Checking again."+
    (meetRequest?.failed?" "+(meetRequest.choice==="leave"?"Leave":"Change")+" unconfirmed.":""):
    "Meet · "+(allowed?label:"Studio voice unavailable")+warning);
  leave.hidden=!meet.actions.includes("leave");
  const intent=meet.actions.includes("rejoin")?"rejoin":"join";
  back.hidden=!allowed||!meet.actions.includes(intent)||meet.state==="ready";
  text("meet-return",intent==="join"?"Join":"Rejoin");
  const pending=!!meetRequest&&!meetRequest.failed;
  // A scoped Leave can protect privacy until this exact invitation expires.
  leave.disabled=pending||expired()||(meetStale&&!meet.ends);
  back.disabled=pending||meetStale||!allowed;
  async function send(choice){
    if(retired||!owner()||thread||person!==selected||!roster.has(person)||meetRequest&&!meetRequest.failed||
       expired()||choice!=="leave"&&!voiceAllowed()||meetStale&&(choice!=="leave"||!meet.ends))return;
    if(choice!=="leave")voice.prepareTransfer();
    meetRead=null;
    const request=meetRequest={person,reference:meet.reference,choice};
    chat.showDelivery();
    leave.disabled=back.disabled=true;
    if(choice!=="leave")voice.meeting("return");
    try{
      const result=await api("voice",{action:"meet",member:person,reference:meet.reference,intent:choice});
      if(meetRequest!==request||retired||!owner()||person!==selected||thread)return;
      meetRequest=null;
      drawMeet(result.meet);
    }catch{
      if(meetRequest!==request||retired||!owner()||person!==selected||thread)return;
      request.failed=true;
      drawMeet(meet,meetStale);
    }
    version++;refresh();
  }
  leave.onclick=()=>send("leave");
  back.onclick=()=>send(intent);
}
function stoppedReceipt(ids){
  workReceipt(workKind(ids)==="hosted"?"hosted":null);
}
function drawMessages(list,auth=session){
  if((thread?list.thread:list.member)!==selected)return;
  // Showing the first history controls shrinks the message pane. Capture
  // the reading position before that resize, including an owner at the end.
  const hidePages=!list.before&&!messageCursor;
  const restore=$("pages").hidden!==hidePages?rememberPosition($("messages")):null;
  const person=thread?null:roster.get(selected);
  if(!thread&&(list.role_brief||!messageCursor))guidance.draw(list.role_brief);
  if(thread)drawAudience(list);
  else if(person?.independent){
    preferences.reset();inspection.reset();
  }else if(list.preferences||!messageCursor){
    preferences.draw(list.preferences);
    $("member-voice").closest("label").hidden=list.voice_provider==="anam";
    inspection.show(list.preferences?.member);
  }
  const paused=list.reply_holds||[];
  if(!thread){
    // Independent agents have no hosted preference record. Their own permission
    // comes from this private read, separately from any Calendar invitation.
    const voiceUnavailable=list.voice_provider==="unavailable";
    const sharedVoice=!voiceUnavailable&&person?.independent&&auth.voice===true&&list.voice===true;
    memberDetails=person?.independent||list.preferences?.member===selected?{
      member:selected,calendar:messageCursor?null:list.calendar,calendarTag:list.calendar_tag,hasMeet:!!list.meet,
      sharedVoice,avatar:list.voice_provider==="anam",voiceUnavailable,privateTranscript:list.private_transcript===true,
      schedule:!person?.independent&&list.schedule?.member===selected?{...list.schedule,held:paused.includes(selected)}:null
    }:null;
    if(person&&auth.voice&&(!voiceAllowed()||!voice.active()))
      voice.select(voiceAllowed()?{...person,avatar:list.voice_provider==="anam",privateTranscript:list.private_transcript===true}:null);
    if(!messageCursor&&person&&auth.voice&&voiceAllowed())voice.observed(selected,list.items.at(-1)?.id);
    memberStatus();
  }
  const people=paused.length>2?paused.length+" members":paused.map(memberName).join(" and ");
  const note=paused.length?"Chat replies from "+people+" are paused."+
    (paused.some(id=>roster.get(id)?.independent)?"":" Review in Settings → Agent host."):"";
  if($("reply-hold").textContent!==note)text("reply-hold",note);
  if(!thread)drawMeet(list.meet);
  if(!thread)steering.draw(list.task);
  chat.previews(person?.independent&&list.media_previews);
  direct=list.direct||null;
  drawDirect();
  chat.presence(roster,selected,thread);
  $("pages").hidden=hidePages;$("pages").inert=false;
  $("older").hidden=!list.before;
  $("latest").hidden=!messageCursor;
  const previous=pageTrail.at(-1);
  $("newer").hidden=!previous?.id&&!previous?.cursor;
  text("newer",previous?.id?"Back to reply":"Newer");
  $("older").onclick=()=>openPage(list.before,[...pageTrail,{cursor:messageCursor}]);
  $("newer").onclick=()=>{
    if(!previous)return;
    if(previous.id)inboxTarget={thread:conversation(),...previous};
    openPage(previous.cursor,pageTrail.slice(0,-1));
  };
  $("latest").onclick=()=>openPage(null);
  const last=list.reports?.[0];
  const expanded=$("recent").querySelector(".learning")?.open;
  $("recent").replaceChildren();
  if(!thread&&list.email)$("recent").append(node("p","member-email",list.email));
  if(last)$("recent").append(node("h3","","Latest report · "+elapsed(last.created_at)),node("p","",last.title));
  if (!thread && list.learning?.length) {
    const detail=node("details","learning");
    detail.open=!!expanded;
    detail.append(node("summary","","Goals and reflections"));
    for(const entry of list.learning){
      const view=node("article","viewpoint");
      view.append(node("strong","",entry.title),node("p","",entry.body));
      if(entry.previous)view.append(node("small","","Previously · "+entry.previous));
      if(entry.action){
        view.append(node("p","","Next step · "+entry.action.step));
        if(entry.action.lesson)view.append(node("small","",entry.action.applied?
          "Team lesson cited by "+entry.action.applied+(entry.action.applied===1?" teammate":" teammates"):
          "Shared a team lesson"));
      }
      view.append(node("small","",[entry.attention,entry.source,elapsed(entry.created_at)].filter(Boolean).join(" · ")));
      detail.append(view);
    }
    $("recent").append(detail);
  }
  if(inboxTarget?.thread===conversation()&&!waitingRoster){
    const id=inboxTarget.id;
    // A busy chat can push even the row above the reply off the latest
    // page. Restore the original page edge to keep room on both sides.
    if(!messageCursor&&list.before&&(inboxTarget.pageStart||id)<list.before){
      openPage((inboxTarget.pageEnd||id)+1);return;
    }
    chat.draw(list,tools.decoratePosts);
    const post=$("messages").querySelector('article[data-message="'+id+'"]');
    if(inboxTarget.quote&&!list.items.some(i=>i.id===id&&!i.held))text("receipt","This message is no longer available.");
    else if(post)focusMessage(post,inboxTarget.offset,!inboxTarget.keepFocus);
    else if(inboxTarget.keepFocus&&list.group&&list.items.some(i=>i.id===id&&i.discussion))
      text("receipt","Open the thread to see this reply.");
    else if(!tools.focusReply(list,id))text("receipt","This message is no longer available.");
    inboxTarget=null;
  }else{
    chat.draw(list,tools.decoratePosts);
    restore?.();
  }
  tools.updateSide(list);
  apps?.check();
  inbox.seen();
  if(watching&&!messageCursor&&watching.member===selected){
    const {id,remaining}=watching;
    for(const item of list.items){
      if(item.reply?.id===id||item.answers?.includes(id))remaining.delete(item.member_id);
    }
    if(list.group)for(const id of remaining)if(!list.group.members.includes(id))remaining.delete(id);
    for(const id of paused)remaining.delete(id);
    // A busy group may have moved the entire exchange onto an older page.
    // The current window can no longer establish who is still expected to reply.
    if(thread&&list.before&&id<list.before)remaining.clear();
    if($("receipt").textContent.startsWith("Waiting for ")&&thread){
      if(remaining.size&&!state.enabled)stoppedReceipt([...remaining]);
      else text("receipt",remaining.size?"Waiting for "+[...remaining].map(memberName).join(", ")+".":"");
    }
    if(!remaining.size||!state.enabled)stopWatching();
  }
  if(!thread&&!messageCursor&&!replying.has(selected)&&!busy){
    const receipt=$("receipt"),id=Number(receipt.dataset.reply);
    const waiting=/^(Reply in progress|Message saved\. Checking)/.test(receipt.textContent);
    if(direct?.state==="unconfirmed"&&(!receipt.textContent||(waiting&&direct.id===id)))
      text("receipt","Reply unconfirmed. An API call may have been billed. No automatic retry.");
    else if(waiting&&direct?.id===id&&direct.state==="saved")
      text("receipt","Saved privately. Choose Get reply to try again.");
    else if(waiting&&list.items.some(item=>item.member_id===selected&&(item.reply?.id===id||item.answers?.includes(id))))
      text("receipt","");
  }
}

function stopWatching(){
  clearTimeout(watching?.timer);watching=null;
}
function staleMember(){
  clearSchedule();
  if(roster.get(selected)?.independent){
    // A failed read blocks new starts, but is not a revocation of a live call.
    voice.prepareTransfer();
    if(voice.active())voice.meeting("loading");else voice.select(null);
    chat.presence(roster,selected,thread);
  }
  if(lastMeet)drawMeet(lastMeet,true);
}
async function readChat(user,signal){
  if(!owner()||!selected)return;
  const member=selected,v=version,seq=++chatSequence,until=performance.now()+10000;
  const current=()=>!retired&&v===version&&seq>shownSequence&&member===selected&&owner();
  let auth,list;
  try{
    [auth,list]=await Promise.all([user,api(thread?"conversation":"messages",null,
      "&member="+encodeURIComponent(member)+(messageCursor?"&before="+messageCursor:""),false,signal)]);
    if(appLoad&&!apps)await readyCards(list);
  }catch(error){
    // A faster reply poll can already have replaced this read. Its older
    // transport failure must not mark the newly displayed chat offline.
    if(seq<shownSequence&&(!error.status||error.status>=500))return;
    if(current()){
      shownSequence=seq;
      if(!thread)staleMember();
      chatUnavailable();
    }
    throw error;
  }
  if(!current()||!currentSession(auth,auth!==session)||!currentSession(session))return;
  shownSequence=seq;
  clearTimeout(meetReadTimer);
  meetRead=!thread&&!messageCursor&&list.member===member&&list.meet?.state==="connected"?
    {member,reference:list.meet.reference,until}:null;
  if(meetRead){
    const remaining=Math.min(until-performance.now(),auth.expires_at*1000-Date.now());
    meetReadTimer=setTimeout(()=>{meetRead=null;chat.showDelivery();},Math.max(0,remaining));
  }
  drawMessages(list,auth);
}
function watchReply(member,id,responders){
  stopWatching();
  if(!id||!responders.length)return;
  const pending=watching={member,id,remaining:new Set(responders)};
  // Keep the open chat moving even while a slower dashboard refresh is in flight.
  const start=Date.now();
  function schedule(){
    const age=Date.now()-start;
    if(age>240000||watching!==pending)return;
    pending.timer=setTimeout(async()=>{
      if(retired||member!==selected||watching!==pending)return;
      if(document.hidden||messageCursor||stream.live()){schedule();return;}
      try{await readChat(session);}catch{}finally{schedule();}
    },stream.live()?5000:age<500?700:age<30000?1400:4000);
  }
  schedule();
}

async function refresh(verified,overview=false,signal){
  if(retired||document.hidden)return;
  let pending=true;
  const seq=++refreshNumber, v=version, member=selected;
  // An overview hint must not postpone the periodic session and Meet checks.
  if(!overview){clearTimeout(tick);tick=null;}
  try{
    // An explicit view change can run these authorized reads side by side
    // instead of joining the serial queue behind a background socket refresh.
    const read=(op,query="")=>api(op,null,query,false,signal);
    const auth=verified===session?session:read("session").then(user=>{
      if(!currentSession(user,seq!==refreshNumber))throw Error("Session changed.");
      // Apply a confirmed renewal or shorter deadline even if another
      // read in this refresh is still waiting.
      if(seq===refreshNumber)useSession(user);
      return user;
    });
    if(channelsOnly()){
      const person=await auth;
      if(retired||v!==version||seq!==refreshNumber)return;
      if(person.email!==currentUser||person.role!==session.role||!person.channels){
        clean();location.reload();return;
      }
      stream.start();
      await showChannels(person);
      return;
    }
    const messages=overview?null:readChat(auth);
    const snapshot=read("snapshot");
    // A slow briefing needn't stall an explicitly requested section.
    const early=!state&&view==="activity"&&owner()&&Promise.all([auth,snapshot]).then(([user,next])=>{
      if(!pending||v!==version||seq!==refreshNumber||!currentSession(user))return;
      adoptRoster(next);
      inbox.update(next.inbox);
      rail.update();
    });
    const [user,next,prefs,,engineering,brief]=await Promise.all([auth,snapshot,
      owner()&&view==="settings"?read("settings"):null,
      messages,
      owner()&&"engineering_enabled" in session&&view==="engineering"?read("engineering",issues.before()):null,
      owner()&&session.briefing&&view==="activity"?read("briefing",(filterRemote?"&kind="+chatKind:"")+
        (chatPage>1?"&page="+chatPage:"")+(projectPage>1||chatPage>1?"&project_page="+projectPage:"")):null,early]);
    if(retired||v!==version||seq!==refreshNumber)return;
    if(!currentSession(user))return;
    stream.start();
    if(!early)adoptRoster(next);
    if(owner()&&apps?.changed(next.app_revision)&&overview&&selected)requestHistory();
    community.sync(view==="activity"&&user.community?user:null);
    if(member){
      if(!thread&&owner()&&!roster.has(member))setFormer(true);
      if(!thread){memberStatus();drawReports(member);}
      drawDirect();
      refreshReceipt();
    }
    learning.update(view,prefs?.shared_work);
    peers.update();
    tools.update(view==="activity",overview);
    if(!early){
      inbox.update(next.inbox);
      rail.update();
    }
    decisions.check(next.inbox,brief?.items);
    showWorkspace(user);
    if($("alert").querySelector(".opening-workspace"))notice();
    if($("alert").dataset.offline){notice();delete $("alert").dataset.offline;}
    render();
    if(!owner()||!session.voice||!roster.has(selected))voice.select(null);
    if(prefs)drawSettings(prefs);
    if(brief)drawBriefing(brief);
    if(view==="activity"&&($("briefing").hidden||briefing)){
      $("activity").removeAttribute("aria-busy");
      $("activity").classList.remove("awaiting-knowledge");
      $("briefing").inert=false;
    }
    if(member&&waitingRoster)drawMessages(waitingRoster);
    if(member)chat.presence(roster,member,thread);
    if(returnChannel&&view==="team"&&!selected&&owner())showConversation({thread:returnChannel,title:"Channel"});
    if(returnMember){
      const id=returnMember;returnMember=null;
      if(owner()&&session.voice&&view==="team"&&!selected&&roster.has(id))inspect(id);
    }
    if(view==="engineering"&&owner()){
      issues.show(engineering,focusJob);
      if(engineering)focusJob=0;
    }
  }catch(e){
    if(seq!==refreshNumber||v!==version||retired)return;
    if(e.status===403&&currentUser){clean();location.reload();return;}
    learning.lock();
    if(view==="settings")waitForSettings();
    if(view==="engineering"){issues.offline();}
    if($("sync").firstElementChild)text("sync","Reconnecting…");
    $("alert").dataset.offline="true";notice("Connection interrupted. The last update may be stale. Reconnecting…");
    if(state?.members.some(p=>p.activity_status?.source==="reported")){
      render();
      if(selected&&!thread)memberStatus();
    }
    if(view==="activity"&&$("activity").hasAttribute("aria-busy")){
      const retry=node("button","quiet","Retry now");
      retry.onclick=()=>{retry.disabled=true;refresh();};
      $("workspace-notice").append(" ",retry);
    }
  }finally{
    pending=false;
    if(seq===refreshNumber&&!retired){
      if(member)chat.showDelivery();
      const slower=stream.live()&&view!=="settings"&&view!=="engineering";
      if(!overview)tick=setTimeout(refresh,slower?(member?7000:12000):member?3500:5000);
    }
  }
}
function navigate(verified){
  let target=location.hash.slice(1);
  if(session?.role==="participant"){refresh(session);return;}
  if(!["team","activity"].includes(target)&&!(target==="channels"&&session?.channels)&&
     !(["settings","engineering"].includes(target)&&owner()))target="team";
  if(target!==view&&!retired&&(learning.editing()||community.hasDraft()||participant?.hasDraft())&&
     !confirm("Discard unsaved edits and drafts to leave this section?")){
    history.replaceState(null,"","#"+view);
    return;
  }
  if(target!==view)portraits.close();
  if(channelsOnly()&&target!==view)closeChannels();
  version++;hideKey();site.close();
  if(view==="settings"&&target!==view){openSharing=false;checkingSetting=null;managed.reset();models.reset();clearKeyEdit();pool.reset();hosting.reset();$("agent-host").open=false;$("confirm").checked=false;}
  if(target==="settings")waitForSettings();
  if(view==="engineering"||target==="engineering"){
    issues.leave();
  }
  const enteringWork=target==="activity"&&target!==view;
  if(target!==view){learning.leave();peers.clear();tools.hide();}
  view=target;
  if(view!=="activity")community.clear();
  if(view!=="engineering")focusJob=0;
  text("heading",{team:"The team",activity:"Work & conversations",channels:"Channels",engineering:"Review",settings:"Settings"}[view]);
  for(const b of $("nav").querySelectorAll("[data-view]")){
    $(b.dataset.view).hidden=b.dataset.view!==view;
    if(b.dataset.view===view)b.setAttribute("aria-current","page");else b.removeAttribute("aria-current");
  }
  if(state&&!channelsOnly())render();
  if(enteringWork){
    if($("alert").querySelector(".opening-workspace"))notice();
    prepareWork();
  }
  else if(!state&&view!=="activity")$("workspace").hidden=true;
  else if(state)showProgress($("sync"),"Updating…","Still updating…");
  readView(verified);
}
function readView(verified){
  viewRead?.abort();
  const active=viewRead=new AbortController();
  refresh(verified,false,active.signal).finally(()=>{if(viewRead===active)viewRead=null;});
}
for(const b of $("nav").querySelectorAll("[data-view]"))b.onclick=()=>location.hash=b.dataset.view;
window.addEventListener("hashchange",navigate);
$("find").oninput=directory;
$("work-paused").querySelector("a").onclick=()=>{openSharing=true;};
$("team-sharing").onclick=$("setup-coordinator").onclick=()=>{
  if(!owner()||view!=="team"||(!state?.founder_pending&&!roster.get("coordinator")?.independent))return;
  openSharing=true;
  location.hash="settings";
};
async function change(fn,chatOnly=false){
  if(busy||retired)return;
  checkingSetting=null;
  busy=true;version++;notice();$("post").disabled=true;
  if(config)drawSettings(config);
  try{await fn();}
  catch(e){chatOnly=false;const msg=e.status?e.message:"No confirmation received. Refresh to check before retrying.";
    if(selected)text("receipt",msg);else notice(msg);}
  finally{
    busy=false;steering.refresh();
    if(!retired){
      rail.recheck();
      drawDirect();
      if(chatOnly&&stream.live())stream.posted();else refresh();
    }
  }
}
$("newkey").oninput=()=>{
  editingRevision=$("newkey").value?(editingRevision??config.key.revision):null;
};
$("slot").onchange=()=>{
  const target=$("slot").value;
  if(target===slot)return;
  if(busy||!config?.routes?.[target]||($("newkey").value&&!confirm("Discard the unsaved "+slotNames[slot]+" key?"))){
    $("slot").value=slot;
    return;
  }
  hideKey();clearKeyEdit();slot=target;
  drawKeys();
};
function saveKey(value){
  const target=keyTarget(), label=slotNames[slot];
  hideKey();
  change(async()=>{
    await api("save-key",{...target,value});
    clearKeyEdit();
    notice(label+" key "+(value?"saved.":"removed."));
  });
}
$("agent-host").ontoggle=()=>{
  if($("agent-host").open)return;
  hideKey();
  clearKeyEdit();
  $("confirm").checked=false;
};
$("credential").onsubmit=e=>{
  e.preventDefault();
  if(!config||config.independent||!owner()||!$("agent-host").open||$("save").disabled||e.submitter!==$("save"))return;
  const value=$("newkey").value.trim();
  if(!value)return;
  const stale=editingRevision!==null&&editingRevision!==config.key.revision;
  if(stale||keyFor(slot).configured){
    const prefix=stale?"Saved keys changed while you were editing. ":"";
    if(!confirm(prefix+"Save your entry as the "+slotNames[slot]+" key?"))return;
  }
  saveKey(value);
};
$("remove").onclick=()=>{
  if(!owner()||config?.independent||!$("agent-host").open||$("remove").disabled||!keyFor(slot).configured)return;
  const impact=slot==="openai"?"A default key is required to start hosted work.":"This team will use the default key.";
  if(confirm("Remove the "+slotNames[slot]+" key? "+impact+($("newkey").value?" Your unsaved entry will be discarded.":"")))saveKey(null);
};
$("show").onclick=async()=>{
  if(!$("secret").hidden){hideKey();return;}
  if(!owner()||config?.independent||!$("agent-host").open||$("show").disabled||!keyFor(slot).configured)return;
  const req=++revealNumber, target=config.routes?keyTarget():{};
  try{
    const result=await api("reveal-key",target);
    if(req!==revealNumber||config?.independent||view!=="settings"||!$("agent-host").open||document.hidden||retired)return;
    text("secret",result.value||""); $("secret").hidden=false;text("show","Hide key");
    hideTimer=setTimeout(hideKey,15000);
  }catch(e){if(req===revealNumber)notice(e.message);}
};
async function saveSetting(op,payload){
  try{await api(op,payload);return !retired;}
  catch(e){
    if(retired||view!=="settings")return false;
    if(e.status&&e.status<500)throw e;
    checkingSetting=payload;
    notice(unconfirmedSetting);
    return false;
  }
}
function control(fields){
  if(config?.independent)return;
  const payload={...fields,version:config.version}, fingerprint=JSON.stringify(payload);
  if(pendingControl?.fingerprint!==fingerprint)pendingControl={fingerprint,id:crypto.randomUUID()};
  const command={...payload,request_id:pendingControl.id};
  change(async()=>{
    if(!await saveSetting("control",command))return;
    pendingControl=null;
    if(fields.action==="start")edited.clear();
    if(fields.action==="resume_turn")notice("Member resumed. Queued work follows the current limits.");
    else notice(fields.action==="start"?"Start confirmed.":"Stop confirmed. Outstanding calls may still incur usage.");
  });
}
$("start").onsubmit=e=>{
  e.preventDefault();
  if(!config||config.independent||!owner()||!$("agent-host").open||$("go").disabled||e.submitter!==$("go")||!$("confirm").checked)return;
  const request={action:"start",budget:Number($("limit").value),goal:$("goal").value,
    confirm_spend:true,model:config.model,key_revision:config.key.revision};
  if(config.capacity)request.concurrency=Number($("concurrency").value);
  if(typeof config.staffing==="boolean")request.staffing=$("staffing").checked;
  const grant=models.grant();
  if(grant)request.inference_routes=grant;
  control(request);
};
for (const form of [$("credential"),$("start")]) form.addEventListener("keydown",e=>{
  if(e.key==="Enter" && e.target.tagName==="INPUT")e.preventDefault();
});
for(const field of ["limit","goal","concurrency","staffing"])$(field).oninput=()=>{
  if(checkingSetting?.action==="start")checkingSetting=null;
  edited.add(field);$("confirm").checked=false;
};
$("stop").onclick=()=>{if(config&&!busy)control({action:"stop"});};
$("send").onsubmit=e=>{
  e.preventDefault();
  if(!selected||busy||!owner()||!steering.ready()||!thread&&!roster.has(selected))return;
  const member=selected,task=steering.selected(),draft=chat.capture();
  if(!draft||e.submitter!==$("post"))return;
  if(thread&&(waitingRoster||!audience||checkingDelivery(audience)||!$("audience").hidden||(!audience.members.length&&!audience.people?.length)))return;
  const op=thread?"group-message":task?"steer":"message";
  const recipients=thread?[...audience.members]:[member];
  if(op==="message"&&(replying.has(member)||direct?.state==="pending"))return;
  const instant=op==="message"&&!$("direct-mode").hidden&&$("direct-now").checked;
  const fields={...draft.fields,...(thread?{group_id:audience.id,revision:audience.revision}:{member_id:member}),
                ...(task?{task_id:task}:{}),...(instant?{direct:true}:{})};
  const signature=JSON.stringify(fields);
  if(pendingPost?.signature!==signature){
    // Bind only once. Retrying an unconfirmed save must replay the exact
    // request, even if Meet has started, ended or rejoined in the meantime.
    if(op==="message"&&draft.visit&&draft.visit===liveVisit())fields.meet_reference=draft.visit;
    pendingPost={signature,model:session.direct_model,payload:{...fields,version:state.version,request_id:crypto.randomUUID()}};
  }
  const request=pendingPost;
  request.saved=draft.saved;
  const valid=()=>!retired&&selected===member&&request===pendingPost&&(thread||roster.has(member));
  // A later draft may already have been delivered. Restore the earlier
  // request ID only in its own chat, with the original recipient revision.
  const failed=()=>draft.failed(request.uncertain,()=>{
    if(retired||selected!==member||pendingPost&&pendingPost!==request)return false;
    if(request.uncertain){
      pendingPost=request;
      if(thread&&checkingDelivery(audience)){$("post").disabled=true;refresh();}
    }
    if(!thread||(!waitingRoster&&$("audience").hidden&&!checkingDelivery(audience)))
      workReceipt(workKind(recipients),request.uncertain?"Draft restored. Delivery unconfirmed.":"Draft restored. Not sent.");
    return true;
  });
  change(async()=>{
    let saved,notifyCall;
    draft.sending();
    try{
      for(let attempt=0;;attempt++){
        try{
          if(!await draft.upload(valid)||!valid()){
            if(valid()){
              failed();
              if(!request.uncertain)pendingPost=null;
              text("receipt",roster.get(member)?.independent?
                "Attachment or access changed. Review your draft.":"Attachment removed. Review your draft.");
            }
            return;
          }
          showProgress($("receipt"),"Sending…","Still sending…");
          if(op==="message"){
            notifyCall=await voice.beforeMessage(member);
            if(!valid())return;
          }
          request.dispatched=true;
          saved=await api(op,request.payload);
          break;
        }catch(error){
          if(error.code!=="expired"||attempt||!valid()||!draft.fields.media)throw error;
          request.dispatched=!!request.uncertain;
          draft.restart();
        }
      }
    }catch(e){
      // Uploading an attachment cannot publish a message. A lost receipt
      // for the actual send, including on an earlier try, is different.
      if(!request.dispatched){
        if(!valid())return;
        pendingPost=null;
        failed();
        text("receipt","Message not sent. "+(e.status?e.message:draft.fields.media?"Retry the attachment upload.":"Try again."));
        return;
      }
      const refused=!request.uncertain&&e.status>=400&&e.status<500&&e.status!==408;
      if(!valid()){
        if(retired)return;
        const name=roster.get(member)?.name||"the previous conversation";
        const warning=refused?"The message to "+name+" was not sent.":
          "Could not confirm the message to "+name+". Check that conversation before retrying.";
        deliveryNotice(warning);
        return;
      }
      // A rejected draft is still editable. An earlier lost receipt, however,
      // cannot be resolved by a subsequent request being refused.
      if(refused)pendingPost=null;
      else request.uncertain=true;
      failed();
      if(e.status===409&&e.code==="thread_unavailable")$("draft").focus();
      if(!e.status&&draft.fields.media)text("receipt","Delivery unconfirmed. Retry to check.");
      throw e;
    }
    if(!valid())return;
    pendingPost=null;draft.saved();
    notifyCall?.(saved.event_id);
    if(messageCursor)openPage(null);
    if(instant){
      direct=null;
      text("receipt","Saved privately.");
      requestReply(member,saved.event_id,request.payload.version,request.model);
      return;
    }
    const queued=saved.responders?.map(memberName).join(", ");
    // A paused mailbox delays signed workers, not people or a current Live session.
    if(!task&&sharedPaused()&&!notifyCall&&!voice.active()&&!request.payload.meet_reference&&
       (thread?saved.responders||[]:[member]).some(id=>roster.get(id)?.independent)){
      workReceipt("shared");
      return;
    }
    if(!task&&state.enabled)watchReply(member,saved.event_id,thread?saved.responders||[]:[member]);
    if(task)text("receipt","Queued for task #"+task+".");
    else if(!state.enabled)stoppedReceipt(recipients);
    else if(queued)text("receipt","Waiting for "+queued+".");
    else workReceipt(null);
  },!task&&!instant&&!draft.fields.media);
};
$("logout").onclick=async()=>{
  if(tools.busy()||((tools.hasDraft()||chat.hasDraft()||participant?.hasDraft())&&!confirm("Discard your draft and sign out?")))return;
  clean();
  try{await api("logout",{});location.replace("/signin.html");}
  catch{notice("Could not confirm sign-out. Retry before leaving this device.");$("profile").hidden=false;}
};
document.addEventListener("visibilitychange",()=>{
  if(!document.hidden&&session&&!currentSession(session))return;
  meetRead=null;chat.showDelivery();
  inbox.visibility();
  if(document.hidden){
    refreshNumber++;shownSequence=chatSequence;
    stream.stop();site.close();hideKey();clearKeyEdit();pool.reset();hosting.suspend();learning.lock();peers.clear();tools.hide(true);clearTimeout(tick);
  }
  else{
    if(roster.get(currentMember())?.independent){
      shownSequence=chatSequence;
      if(voice.active())chat.previews(false);else staleMember();
    }
    refresh();
  }
});
window.addEventListener("pagehide",clean);
window.addEventListener("pageshow",e=>{if(e.persisted)location.reload();});
(async()=>{
  try{
    const opening=node("span","opening-workspace");
    $("workspace-notice").replaceChildren(showProgress(opening,"Checking your workspace…","Still connecting to Studio…"));
    useSession(await api("session"));
    if(retired)return;
    currentUser=session.email;
    if(!currentSession(session))return;
    if(owner()&&/^#channel=[1-9][0-9]{0,17}$/.test(location.hash)){
      returnChannel="group:"+location.hash.slice(9);
      history.replaceState(null,"","/#team");
    }
    if(location.hash.startsWith("#member=")){
      returnMember=new URLSearchParams(location.hash.slice(1)).get("member");
      history.replaceState(null,"","/#team");
    }
    if(channelsOnly()||location.hash==="#channels"&&session.channels)notice();
    navigate(session);
  }
  catch{if(!retired) {notice("Studio is unavailable. Refresh to reconnect.");}}
})();
