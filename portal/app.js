import { parseChatLink, clearChatCopy, selectableButton, setAriaDisabled, setButtonDestination, $, node, text, statusText, spliceSelectedText, channelTitle, channelDisambiguators, pathIcon, showProgress, departmentName, departmentKeyMark, memberRole, memberDisambiguators, projectMemberLabels, identitySuffixes, memberIdentity, memberDisplayName, setMemberName, authoredDisplayName, memberMatcher, trimUnicodeWhitespace, avatarInitials, avatarHue, rememberPosition, watchReaderScroll, followFocus, elementPlacement, watchFreshTabLanding, restoreRetiredLauncher, ownedReader, recipientList, recipientLines, line } from "./ui.js";
import { paintPortrait, workspacePortraits } from "./portraits.js";
import { communityPanel } from "./community.js";
import { chatPanel, roleGuidance, messageSize, checkChannelButton, draftReader } from "./chat.js";
import { messageEdits, messageAt } from "./message-edits.js";
import { inboxPanel } from "./inbox.js";
import { memberInspection } from "./oversight.js";
import { groups } from "./groups.js";
import { drawWork, reconcileWorkContacts, expandedWork, refreshWorkTimes, visibleWorkRead, focusWorkRead, returnDecisionFocus, decisionWait, decisionPrompt, captureWorkPager, captureWorkAttention } from "./work.js";
import { voicePanel } from "./voice.js";
import { meetVideoSettings } from "./call-media.js";
import { learningPanel } from "./learning.js";
import { peerPanel } from "./peers.js";
import { assignmentStage, conversationTools, taskBrowser } from "./worklog.js";
import { chatNavigation } from "./chat-nav.js";
import { conversationReadOrder } from "./thread-files.js";
import { linkReferences } from "./knowledge.js";
import { hostingPanel } from "./hosting.js";
import { resourcePanel } from "./resources.js";
import { teamBoard } from "./team-board.js";

const labels={progress:"Reported progress",blocked:"Needs help",waiting:"Waiting for input",work:"Added work",interruption:"Turn interrupted"};
let session, state, config, view="team", filter="", selected=null, currentUser, busy=false, retired=false;
let tick,viewRead,version=0,refreshNumber=0,pendingPost=null;
let sessionTimer,freshTimer,activityTimer,lastWorkspaceUpdate="";
let reportDeadlines=new Map();
let roster=new Map(), reportsByManager=new Map(), rosterLabels=new Map();
let rosterLabelProjection;
const branchChoices=new Map();
const operatingRoster=()=>session?.team_board===true&&hasRail();
const directReports=id=>reportsByManager.get(id)||[];
const rosterRole=p=>rosterLabels.get(p.id)||memberRole(p);
const rosterContact=(p,compact=false)=>{
  const detail=rosterLabels.get(p.id);
  // The exact key is enough when even the role collides.
  return [p.name,compact?memberIdentity(p,detail)||detail:detail].filter(Boolean).join(" · ");
};
const coordinatorId=()=>[...roster.values()].find(p=>p.rank==="coordinator")?.id;
let messageCursor=null,pageTrail=[];
// Unsent plain root drafts live only in this authorized page/session.
// Group drafts retain their confirmed audience until explicit re-review.
const plainDrafts=new Map();
let draftTouched=false;
const draftWarning=e=>{if(plainDrafts.size){e.preventDefault();e.returnValue="";}};
function forgetPlain(key){
  plainDrafts.delete(key);
  if(messageCursor&&key===conversation())text("latest","Back to latest");
  if(!plainDrafts.size)window.removeEventListener("beforeunload",draftWarning);
}
function parkable(){
  return owner()&&!retired&&!busy&&!voice.active()&&!pendingPost&&!tools.hasDraft()&&!profileEdits()&&!plainDrafts.has(conversation())&&
    (thread?thread.startsWith("group:")&&audience&&!waitingRoster:roster.has(selected))&&chat.plainDraft();
}
function parkPlain(){
  const draft=parkable(),key=conversation();
  if(!draft||!key)return false;
  plainDrafts.set(key,{draft,audience:thread?audience:null});
  window.addEventListener("beforeunload",draftWarning);
  return true;
}
function restorePlain(key){
  const saved=plainDrafts.get(key);
  if(!saved||key!==conversation()||messageCursor||!owner()||retired||draftTouched)return null;
  // A reply or attachment can start a new draft without an
  // input event. Keep the earlier copy for the next visit in that case.
  if(pendingPost||!chat.restorePlain(saved.draft)){draftTouched=true;return null;}
  forgetPlain(key);
  return saved;
}

let chatSequence=0,shownSequence=0,watching=null,waitingRoster=null;
const channelChanges=new Map();
let channelPress=null;
// Only a native channel can report restore_required. Keep that fact
// after it reopens, so a missing or contradictory flag cannot lift a hold.
const nativeChannels=new Map();
// A newer vote or message can invalidate the channel actions while
// everyone is still allowed to post. Only a new channel read clears it.
let stalePreview=null;
let returnMember=null,returnChannel=null,pendingChatLink=null,linkWarning=null;
let memberDetails=null;
let calendarTime,calendarTimer;
const calendarNow=()=>calendarTime?calendarTime.now+(performance.now()-calendarTime.at)/1000:state?.now;
const owner=()=>session?.role==="owner";
const sharedPaused=()=>owner()&&state?.shared_work?.enabled===false;
const sharedWarning="Shared work is paused. Agents can still exchange messages.";
// A restored draft has its own audience. A newer post or a temporary
// composer hint says nothing about which workers can receive this one.
function workKind(ids){
  const agents=ids.map(id=>roster.get(id)).filter(Boolean);
  return agents.length?"shared":null;
}
let delivery;
function workReceipt(kind,restored=""){
  delivery={label:document.createTextNode(""),kind,restored,late:!!$("draft").value};
  $("receipt").replaceChildren(delivery.label);
  refreshReceipt();
}
// A plain confirmation belongs to the sent post, never to the next draft.
// Keep delivery problems and the paused-work warning until resolved.
function clearSaved(){
  if(!delivery||delivery.restored||delivery.kind==="shared"&&sharedPaused())return;
  delivery.label.remove();delivery=null;
}
function refreshReceipt(){
  if(!delivery)return;
  const {label,kind,restored,late}=delivery;
  const warning=kind==="shared"&&sharedPaused()?sharedWarning:"";
  if(!warning&&!restored&&!late&&$("draft").value)return clearSaved();
  const status=restored||(warning?"Saved.":late?"Previous message saved.":"Message saved.");
  const message=warning?status+" "+warning:status;
  if(!message)label.remove();
  else if(label.data!==message)label.data=message;
}
let participant,apps,appLoad;
const privateResponse=(scope=$("detail"))=>apps?.hasDraft(scope);
// Optional, including its code and stylesheet. Neither a slow asset nor an
// obsolete account's callback should hold up or replace a working chat.
function syncApps(){
  const allowed=()=>!retired&&session?.apps===true&&(owner()||session.channels)&&Date.now()<session.expires_at*1000;
  if(!allowed()){
    appLoad=null;apps?.clear();apps=null;
    $("profile-methods").hidden=true;
    return;
  }
  if(apps||appLoad)return;
  const load=appLoad=import("./apps-shell.js");
  load.then(({appShell})=>{
    if(load!==appLoad||!allowed())return;
    apps=appShell({allowed,api:data=>api("apps",data),owner:owner(),questionRead,
      confirmation:()=>session?.fresh_until,
      members:()=>allowed()&&owner()&&state?roster:null,
      memberLabel:(id,name)=>memberContact.label(id,name),
      knowledge:owner()&&session.conversations?key=>api("knowledge",null,"&item="+encodeURIComponent(key)):null,
      openReference(key,restore,opener){
        if(!hasRail())return "Knowledge isn’t available in this view.";
        apps.leave();rail.reference(key,restore,opener);
      },
      openPerson(id,profile=true,restore){
        if(!allowed())return "This person is no longer available.";
        return openMemberContact(id,profile,restore,restore?()=>apps.leave():undefined);
      },
      changed(card){
        if(channelsOnly())participant?.appChanged(card);
        else if(selected)refresh();
      },
      target(inThread){
        if(!owner()||!selected||!$("detail").open||$("detail").classList.contains("former"))return null;
        if(inThread)return tools.appThread(conversationLabel);
        if(thread&&(!thread.startsWith("group:")||!audience||waitingRoster))return null;
        return {destination:{thread:thread||"owner:"+selected,root:0},revision:audience?.revision,
          label:conversationLabel(thread?audience:null),
          readOnly:$("send").hidden||!$("audience").hidden||channelRestricted(audience)};
      }
    });
    if(channelsOnly())participant?.bindApps();
    else if(owner()){
      if(selected&&!thread)memberStatus();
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
  document.title="Channels · Syscoin Studio";
  $("profile").hidden=root.hidden=false;
  $("account").hidden=$("workspace").hidden=true;
  $("human-channels").hidden=user.role!=="viewer"||!user.channels;
  $("nav").hidden=user.role==="participant";
  participant??=participantHome({root,api,apps:()=>apps,readyCards,session:()=>!retired&&channelsOnly()?session:null});
  clearOfflineNotice();
  if($("workspace-notice").querySelector(".opening-workspace"))notice();
  if(pendingChatLink)followChatLink();
  await participant?.refresh();
}
function closeChannels(){
  participant?.clear();participant=null;
  $("participant-home").hidden=true;
  $("account").hidden=false;
}
const expires=()=>session?.fresh_until*1000;
const decisions=decisionPrompt({api,refresh,notice:decisionNotice,version:()=>state.version,
  memberName:id=>roster.has(id)?memberDisplayName(rosterContact(roster.get(id),true)):null,
  ready:()=>owner()&&!busy&&!retired});
const community=communityPanel(api);
const memberContact={
  version:()=>state?.version,
  label(id,expected,sourceVersion=state?.version){
    const person=roster.get(id);
    if(!owner()||retired||sourceVersion!==state?.version||Date.now()>=session.expires_at*1000||!person||person.name!==expected)return null;
    return rosterContact(person,true);
  },
  open(id,expected,restore,sourceVersion,beforeOpen){
    if(!memberContact.label(id,expected,sourceVersion))return "This person is no longer available.";
    return openMemberContact(id,false,restore,beforeOpen);
  }
};
const peers=peerPanel({api,contact:memberContact,library:()=>hasRail()?rail.reference:null,owner:()=>!retired&&owner()&&view==="activity"&&
  Date.now()<session.expires_at*1000?session:null});
const portraits=workspacePortraits({api,refresh,owner,state:()=>state,member:id=>roster.get(id)});
const edits=messageEdits({api,draftReader,refresh,sameAudience,confirmed:editedReply,size:messageSize,
  scope(){
    if(!owner()||retired||!selected||!$("detail").open||Date.now()>=session.expires_at*1000)return null;
    if(thread?!audience||thread!=="group:"+audience.id:!roster.has(selected))return null;
    return {key:conversation(),group:thread?audience:null,version:state.version,
      destination:conversationLabel(thread?audience:null),
      writable:!document.hidden&&!busy&&!waitingRoster&&!tools.busy()&&!$("send").hidden&&$("audience").hidden&&
        (!thread||!channelRestricted(audience)&&!checkingDelivery(audience)&&!!(audience.members.length||audience.people?.length))};
  }
});
// Warn before changing an unconfirmed photo message. A separate draft
// may use its own files while the original is parked.
function unconfirmedFile(id){
  return pendingPost?.uncertain&&pendingPost.payload.media?.includes(id);
}
const chat=chatPanel({api,edits,name:memberName,apps:()=>apps,busy:()=>busy,refresh,
  canRemoveFile(id,label,{editing=false,warning=""}={}){
    if(!unconfirmedFile(id)||pendingPost.fileRemoved)return !warning||confirm(warning);
    const change=editing?"Replace this file":"Remove this file";
    if(!confirm("Your message may have arrived. "+change+" and make your next send a new message?\n\n"+(warning||recipientLines([label]))))return false;
    pendingPost.fileRemoved=true;
    return true;
  },
  portrait:id=>id==="owner"?state?.owner_portrait:roster.get(id)?.portrait,
  references:body=>{if(hasRail())linkReferences(body,rail.reference);},
  sharedVoice:()=>memberDetails?.sharedVoice,sharedMeet:meetAllowed,
  openDiscussion:(root,id)=>tools.discussion(root,id),openQuote,focusMessage,
  ready:()=>!waitingRoster,meetReference:liveVisit,removed:(event,id)=>tools.removed(event,id),
  names:()=>[...roster.values(),...(briefing?.retired||[])].map(person=>person.name)});
const currentMember=()=>owner()&&!retired&&!thread&&roster.has(selected)?selected:null;
const guidance=roleGuidance(api,currentMember);
const profileEdits=()=>guidance.editing();
const inspection=memberInspection(api,currentMember);
const meetVideo=meetVideoSettings(api,()=>Date.now()<session?.expires_at*1000?currentMember():null);
const picker=groups({api,state:()=>state,allowed:()=>owner()&&!busy&&!retired,refresh,
  session:()=>session,updated:()=>refresh(),opened:row=>{parkPlain();showConversation(row,true);},
  confirmPeople(id,editing){
    if(selected!=="group:"+id||pendingPost||!canConfirmAccount(editing))return false;
    location.assign("/signin.html?confirm=1#channel="+encodeURIComponent(id));
    return true;
  }
});
const voice=voicePanel(api,(id,ended)=>{
  chat.speaker(id);
  if(ended)rail.recheck();
  if(selected)chat.presence(roster,selected,thread,rosterLabels);
},()=>session?.expires_at,id=>roster.get(id)?.portrait,(id,ref,expires)=>{
  closedCalls.set(ref,expires);
  const member=roster.get(id);
  if(!member)return;
  const before=activityLabel(member);
  clearCallActivity(member);
  // Finish closing the call before updating its profile and roster.
  if(activityLabel(member)!==before)queueMicrotask(()=>{
    if(!retired&&owner()&&roster.get(id)===member)repaintActivity(member);
  });
});
// A roster can still contain a closed call while its final receipt is pending.
const closedCalls=new Map();
function clearCallActivity(member){
  const live=member.live?.filter(a=>!closedCalls.has(a.call_ref));
  if(!live||live.length===member.live.length)return;
  member.live=live;
  member.working=!!live.length;
}
let inboxTarget=null;
// A history read can finish after the owner has returned to a draft or
// another control. Still reveal the source, but leave that newer focus alone.
function keepChatFocus(){
  if(inboxTarget&&!inboxTarget.keepFocus)inboxTarget={...inboxTarget,keepFocus:true};
}
$("detail").addEventListener("focusin",keepChatFocus);
$("detail").addEventListener("input",keepChatFocus);
// New typing during a delayed authorized read wins this visit. Keep the
// earlier parked copy for the next open; never silently overwrite either.
function keepNewDraft(){
  if(draftTouched||!plainDrafts.has(conversation()))return;
  draftTouched=true;
  if(messageCursor)text("latest","Back to latest");
}
$("draft").addEventListener("input",keepNewDraft);
$("draft").addEventListener("input",clearSaved);
const switchingBusy="Finish the current operation before switching chats.";
const conversation=()=>selected&&(thread||"dm:"+selected);
const tools=conversationTools({api,name:memberName,
  // The review caption may distinguish two current reviewers with the same
  // display name, without qualifying an absent or unambiguous member.
  reviewerName:id=>roster.has(id)?rosterContact(roster.get(id),true):memberName(id),
  recipientLabels:audienceLabels,rememberAudience,thread:conversation,apps:()=>apps,
  clearInspection(){inspection.clear();meetVideo.close();},
  session:()=>owner()&&!retired?session:null,resize:chat.resize,changed:refresh,
  posted:()=>stream.live()?stream.posted():refresh(),settled:()=>rail.recheck(),
  version:()=>state.version,busy:()=>busy,ready:()=>!waitingRoster,
  channelActionState,channelRestricted,acceptThreadStatus,
  renderPost:chat.renderPost,edits,seen:()=>inbox.seen(),validate:chat.validTags,
  // Center inside the thread log only. On a short screen the surrounding
  // panel scrolls independently to reach the composer and its warnings.
  focusMessage(post,follow,destination){
    const takeFocus=document.activeElement===tools.reading();
    if(destination.slot!==undefined)return focusFile(post,destination,follow,takeFocus);
    if(follow)focusMessage(post,Math.max(0,(post.parentNode.clientHeight-post.offsetHeight)/2),takeFocus);
    else markMessage(post);
    return true;
  },
  assignment:id=>roster.get(id)?.assignment,
  workContact:memberContact,
  openContextTask:(key,back)=>openTeamTask(key,null,{back}),
  openChat:openTaskChat
});
function openTaskChat(row,fromLink=false){
  if(!owner()||retired)return;
  const cursor=row.id?row.id+1:null;
  const request=row.id?{thread:row.thread,id:row.id,slot:fromLink?row.slot:undefined,fromLink}:null;
  if(conversation()!==row.thread){
    const reason=switchReason();
    if(reason||!canLeaveChat())return reason;
    showConversation(row,false,cursor);
    inboxTarget=request;
    return;
  }
  if(busy||tools.busy())return switchingBusy;
  if($("detail").dataset.side){
    tools.collapse();
    if($("detail").dataset.side)return; // Kept a thread draft at the discard prompt.
  }
  if(fromLink)rail.showChat();
  const target=!fromLink&&messageAt($("messages"),row.id);
  if(target){focusMessage(target);inboxTarget=null;}
  else if(openPage(cursor,[],null,false,request)!==false&&!request)inboxTarget=null;
}
// A current contact is a navigation action, not a send or a new permission.
function openMemberContact(id,profile=true,restore,beforeOpen){
  if(!owner()||retired||!roster.has(id)||Date.now()>=session.expires_at*1000)return "This person is no longer available.";
  const reason=switchReason();
  if(reason)return reason;
  if(profileEdits())return "Save or discard your profile changes first.";
  if(tools.hasDraft()||selected!==id&&(privateResponse()||chat.hasDraft()&&!parkPlain()))
    return profile?"Finish or clear your draft before opening a profile.":"Finish or clear your draft before opening this chat.";
  const opening=!$("detail").open;
  beforeOpen?.();
  if(selected!==id){
    inspect(id);
  }
  else{
    apps?.leave();
    if($("detail").dataset.side==="discussion")tools.collapse();
  }
  if(restore&&(opening||beforeOpen)&&$("detail").open){returnHistory=null;returnMemberFocus={restore};}
  if(profile)tools.profile();else chat.focusComposer();
}
// A prefilled request is only a draft, not permission to replace another
// message. The existing exact DM navigation restores its parked draft.
function openDraftContact(actor,question){
  const existing=plainDrafts.has("dm:"+actor)||conversation()==="dm:"+actor&&chat.hasDraft();
  const reason=openMemberContact(actor,false);
  if(reason){
    if($("detail").open)text("receipt",reason);else notice(reason);
    return;
  }
  if(existing){
    text("receipt","Your existing draft is preserved. Finish or clear it before starting this request.");
    return;
  }
  $("draft").value=question;
  chat.resize();
}
function switchReason(){
  // Once the exact post is on the wire, its late receipt already belongs
  // to the captured request and original conversation. A deliberately
  // cleared draft can leave; do not unlock sending or unresolved drafts.
  const sent=busy&&pendingPost?.dispatched&&!pendingPost.uncertain&&
    !chat.hasDraft()&&!tools.hasDraft()&&!profileEdits();
  if((busy&&!sent)||tools.busy())return switchingBusy;
  if(voice.active())return "Finish the current call before switching chats.";
  if(pendingPost?.uncertain)return "Delivery is unconfirmed. Close this panel and check the last message before switching chats.";
  if(pendingPost&&!sent)return "Finish sending the current message before switching chats.";
}
function createReason(){
  if(busy)return switchingBusy;
  const reason=switchReason();
  if(reason)return reason;
  if(profileEdits())return "Save or discard your profile changes first.";
  if(privateResponse()||chat.hasDraft()&&!parkable()||tools.hasDraft())return "Finish or clear your draft before creating a channel.";
}
function hasRail(){
  return owner()&&!retired&&session.conversations===true&&state&&!state.founder_pending&&Date.now()<session.expires_at*1000;
}
// Team has its own task reader. Selecting an assignment is never a request
// for the assignee's private history, even on desktops with space for both.
let teamTask=null;
const taskDialog=$("team-task");
const teamTaskBackLabel=()=>teamTask?.back?"‹ Back to Knowledge":"‹ Back to Team";
const teamTaskAllowed=()=>teamTask&&view==="team"&&hasRail()&&(!teamTask.board||session.team_board===true);
const teamReader=taskBrowser({root:$("team-task-work"),api,name:memberName,openChat:openTaskChat,
  contact:memberContact,changed:refresh,backLabel:teamTaskBackLabel,current:()=>taskDialog.open&&!document.hidden&&teamTaskAllowed()});
function openTeamTask(key,opener,{restore,back}={}){
  const placement=elementPlacement(opener),board=!!opener?.closest("#team-board");
  const reference=typeof back==="function"&&$("knowledge").open;
  if(view!=="team"||!hasRail()||!key||document.hidden||teamTask||$("detail").open||
     board&&session.team_board!==true||!reference&&(!placement||!$("team").contains(opener)||opener.dataset.taskKey!==key))return false;
  const source=board||reference?null:memberFocus(opener);
  teamTask={key,board,source,restore,top:placement?.rect.top,visible:placement?.visible,back:reference?back:null};
  text("team-task-close",teamTaskBackLabel());
  taskDialog.showModal();
  teamReader.show(source?.id||"",key);
  return true;
}
function closeTeamTask(refocus=true){
  if(!teamTask)return;
  const {key,board,source,restore,top,visible,back}=teamTask;
  teamTask=null;teamReader.reset();taskDialog.close();
  delete $("detail").dataset.teamTask;
  if($("detail").open)rail.route();
  if(!refocus||view!=="team"||$("detail").open)return;
  if(back&&hasRail()){back(true);return;}
  // The roster may have been rebuilt or a board card moved stages. Never
  // follow a replacement assignment, a neighboring card or an old DOM node.
  const task=restore?restore():board?[...document.querySelectorAll("#team-board [data-task-key]")].find(
    b=>b.dataset.taskKey===key&&b.getClientRects().length):source&&memberControl(source);
  const target=[task,board&&$("team-work"),$("find"),document.querySelector('[data-view="team"]')]
    .find(b=>b&&!b.disabled&&b.getClientRects().length);
  if(!target)return;
  target.focus({preventScroll:true});
  if(document.activeElement!==target)return;
  if(target.dataset.taskKey===key)scrollBy({top:target.getBoundingClientRect().top-top,behavior:"instant"});
  if((visible||target!==task)&&!elementPlacement(target)?.full)target.scrollIntoView({block:"nearest",behavior:"instant"});
}
function backFromTeamTask(){
  if(!teamReader.backToTask())closeTeamTask();
}
$("team-task-close").onclick=backFromTeamTask;
taskDialog.oncancel=e=>{e.preventDefault();backFromTeamTask();};
const rail=chatNavigation({api,tools,switchReason,allowed:hasRail,roster:()=>roster,memberLabels:()=>rosterLabels,thread:conversation,seen:()=>inbox.seen(),contact:memberContact,
  addCitation(item,line){
    if(pendingPost)return pendingPost.uncertain?"Check the previous delivery before adding a reference.":
      "Wait for the current message to send.";
    return chat.addCitation(item,line);
  },
  identifyChannel(room,identity){
    if(thread==="group:"+room.id&&audience?.id===room.id&&audience.title===room.title)
      chat.markChannel(room.title,identity);
  },
  choose(row){if(canLeaveChat())showConversation(row);},
  focusComposer:chat.focusComposer,
  createReason,
  create:()=>picker.open(null),
  close:leaveChat,
  team(keyboard){
    // Confirm the section change while the current chat and draft are still
    // intact. Closing a chat before a canceled route would lose its context.
    const from=view,sectionDraft=workspaceSectionDraft("team");
    if(sectionDraft&&!confirmSectionDiscard())return;
    leaveChat(false);
    if(!$("detail").open){
      // The hashchange is the same accepted route, not a second consent.
      // Scope the one-use permit to this exact origin and destination.
      if(sectionDraft&&from===view&&location.hash!=="#team")
        routeFocus={target:"team",confirmedFrom:from};
      location.hash="team";
      window.scrollTo(0,0);
      const teamLink=document.querySelector('[data-view="team"]');
      teamLink.focus({preventScroll:true});
      if(keyboard&&document.activeElement===teamLink&&!elementPlacement(teamLink)?.full)
        teamLink.scrollIntoView({block:"center",behavior:"instant"});
    }
  },
  history(){
    openHistory();
  }
});
function focusMessage(post,offset,takeFocus=true){
  post.tabIndex=-1;
  if(takeFocus)post.focus({preventScroll:true});
  if(offset===undefined)post.scrollIntoView({block:"center"});
  else post.parentNode.scrollTop+=post.getBoundingClientRect().top-post.parentNode.getBoundingClientRect().top-offset;
  markMessage(post);
}
function focusFile(post,{id,slot},follow,takeFocus){
  // A revision can share a bubble, and removing a file can shift every
  // later row. Only the exact event and original slot identify its tile.
  if(post.dataset.message!==String(id))return false;
  const tile=post.querySelector('.document-file[data-file-slot="'+slot+'"]');
  const action=tile?.querySelector(".document-primary");
  if(!action?.getClientRects().length)return false;
  if(follow){
    if(takeFocus)action.focus({preventScroll:true});
    action.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
  }
  markMessage(tile);
  return true;
}
function markMessage(post){
  // Shared and quoted sources can resolve in place without a new fragment.
  clearChatLinkWarning();
  post.classList.add("target-message");
  setTimeout(()=>post.classList.remove("target-message"),2600);
}
const inbox=inboxPanel({api,name:id=>roster.has(id)?rosterContact(roster.get(id),true):memberName(id),unread:rail.unread,owner:()=>owner()&&!retired,refresh,version:()=>state.version,
  reading(latest=true){
    const side=tools.reading();
    if(side&&latest)return null;
    const box=side||$("messages");
    // A native overlay makes the chat inert even when its last row still fits.
    if(!selected||!$("detail").open||$("chat-history").open||$("chat-inbox").open||document.querySelector("dialog:modal:not(#detail)")||apps?.obscured()||document.hidden||!document.hasFocus()||
       waitingRoster||!box.clientHeight)return null;
    if(latest&&(messageCursor||box.scrollHeight-box.scrollTop-box.clientHeight>=40))return null;
    return conversation();
  },
  canSwitch(key){
    if(retired||!owner()||tools.busy()||tools.hasDraft())return false;
    if(conversation()===key)return !busy;
    if(busy&&key.startsWith("decision:"))return false;
    if(switchReason()||profileEdits()||privateResponse()||document.querySelector("dialog[open]:not(#chat-inbox):not(#detail)")||
       chat.hasDraft()&&(!(key.startsWith("dm:")||key.startsWith("group:"))||!parkPlain())){
      if($("detail").open)text("receipt","New message in your inbox. Finish here to open it.");
      return false;
    }
    return true;
  },
  open(row,railDecision=false){
    if(row.kind==="decision")return openDecision({id:Number(row.thread.slice(9)),revision:row.id,
      lead_id:row.sender,title:row.title},false,railDecision);
    if(conversation()===row.thread){
      if($("detail").dataset.side)tools.collapse();
      rail.showChat();
      if(messageCursor)openPage(null,[],null,false,row);
      else{inboxTarget=row;refresh();}
    }else{
      showConversation({...row,title:row.title||(row.thread.startsWith("group:")?"Channel":memberName(row.sender))});
      inboxTarget=row;
    }
  }
});
const learning=learningPanel({api,expires,members:()=>roster,owner:()=>owner()&&!retired,
  reviewSharing:()=>hosting.reviewGoal(),sharingState:()=>hosting.goalState(),
  ask:openDraftContact
});
let openSharing=null;
function clearSharing(){
  const pending=openSharing;openSharing=null;
  return typeof pending==="function"&&pending();
}
const hosting=hostingPanel({api,visible:()=>!retired&&owner()&&view==="settings",
  goalChanged:state=>learning.sharingChanged(state),
  coordinator:()=>roster.get(coordinatorId())?.name,
  fresh:()=>!!session&&Date.now()<expires()&&$("reauth").hidden,
  freshUntil:()=>Math.min(expires(),session?.expires_at*1000),
  settings:()=>config&&!busy&&!$("alert").dataset.offline?config:null});
function hasWorkspaceDraft({changingSection=false}={}){
  // Owner section changes retain both pending Learning requests and Apps
  // inputs. Leaving a guest workspace clears its Apps inputs.
  return (changingSection?learning.editing():learning.hasDraft())||
    community.hasDraft()||participant?.hasDraft()||hosting.hasDraft()||
    (!changingSection||channelsOnly())&&apps?.hasDraft();
}
const pool=resourcePanel({api,expires,visible:()=>!retired&&owner()&&view==="settings"});
function updateNotices(){
  $("alert").hidden=!$("workspace-notice").hasChildNodes()&&!$("alert").querySelector(".delivery-notice");
}
function notice(value=""){
  // A new connection warning can move an already-focused sticky Dismiss
  // before the deferred observer runs. Keep immediate keyboard focus visible,
  // but carry a newer deliberate reader gesture through that later observer.
  const focused=document.activeElement,sticky=focused?.matches("#alert:not(.delivery-flow) .dismiss-notice");
  const panel=$("alert");
  let row,offset,noticeReaderParked=false;
  if(sticky){
    const page=noticePageMotion.snapshot(),local=noticePanelMotion.snapshot();
    noticeReaderParked=!!(page||local);
    if(local){
      const bounds=panel.getBoundingClientRect();
      // Keep a visible surviving delivery at the reader's chosen offset.
      // In particular, WebKit need not anchor a nested sticky scrollport.
      row=focused.closest(".delivery-notice");
      const clip=elementPlacement(row)?.clip;
      const exposed=item=>{
        const box=item.getBoundingClientRect();
        return clip&&box.right>clip.left&&box.left<clip.right?
          Math.max(0,Math.min(box.bottom,clip.bottom)-Math.max(box.top,clip.top)):0;
      };
      let height=exposed(row);
      // A tiny sliver of the focused delivery is not a useful reading
      // anchor if another surviving delivery fills more of the scrollport.
      if(clip&&height<Math.min(focused.getBoundingClientRect().height,clip.bottom-clip.top)){
        for(const item of panel.querySelectorAll(".delivery-notice")){
          const shown=exposed(item);
          if(shown>height){row=item;height=shown;}
        }
      }
      if(height)offset=row.getBoundingClientRect().top-bounds.top;
      else row=null;
    }
  }
  text("workspace-notice",value);updateNotices();
  if(row&&document.activeElement===focused&&panel.contains(row)){
    const shift=row.getBoundingClientRect().top-panel.getBoundingClientRect().top-offset;
    if(Math.abs(shift)>1)panel.scrollTop+=shift;
  }else if(sticky&&!noticeReaderParked&&document.activeElement===focused)revealNoticeFocus();
}
function clearOfflineNotice(){
  const panel=$("alert");
  if(!panel.dataset.offline)return;
  if(panel.dataset.offline==="replaced"){delete panel.dataset.offline;return;}
  // A reader may have moved past the warning while reconnecting. Preserve
  // their place, accounting for any scroll anchoring the browser already did.
  const root=$("workspace"),top=root.getBoundingClientRect().top;
  notice();delete panel.dataset.offline;
  if(top<0){
    const shift=root.getBoundingClientRect().top-top;
    if(Math.abs(shift)>1)scrollBy({top:shift,behavior:"instant"});
  }
}
let signOutReader;
function revealNoticeFocus(){
  const button=document.activeElement,panel=$("alert"),retry=$("logout");
  const dismiss=panel.querySelector(".dismiss-notice");
  // The capped panel can keep its size during text-only enlargement.
  // Observe just its current control, releasing any detached predecessor.
  if(dismiss!==observedNotice){
    if(observedNotice)noticeSize.unobserve(observedNotice);
    observedNotice=dismiss;
    if(dismiss)noticeSize.observe(dismiss);
  }
  if(panel.contains(retry)&&(panel.contains(button)||retry.hidden&&button===document.body)){
    // A reader may have scrolled back to the start of a tall warning.
    if(signOutReader?.focused())return;
    // Keep the status and its retry together after rotation or text enlargement.
    const target=button===retry&&panel.offsetHeight>innerHeight?button:panel;
    target.scrollIntoView({block:"nearest",behavior:"instant"});
    return;
  }
  // A capped sticky reader cannot expose an enlarged control taller than
  // its whole scrollport. Use ordinary document flow only in that case.
  const flow=!!dismiss&&dismiss.getBoundingClientRect().height>innerHeight*.45;
  const changed=flow!==panel.classList.contains("delivery-flow");
  // A deferred observer can run after a newer gesture even if nothing
  // changed modes. Both readers already track the current focus lifetime.
  const page=changed?noticePageMotion.snapshot():noticePageMotion.focused();
  const local=changed?noticePanelMotion.snapshot():noticePanelMotion.focused();
  const motion=page||local;
  const parked=!flow&&motion;
  panel.classList.toggle("delivery-flow",flow);
  if(flow||parked){
    if(flow&&!motion&&panel.contains(button)){
      const box=button.getBoundingClientRect();
      if(box.top<6||box.bottom>innerHeight-6)button.scrollIntoView({block:"nearest",behavior:"instant"});
    }
    return;
  }
  if(!button||!dismiss)return;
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
let observedNotice=null;
const noticeFocus=()=>document.activeElement?.matches("#alert .dismiss-notice")?document.activeElement:null;
const noticePageMotion=watchReaderScroll({events:document,scrollEvents:window,focused:noticeFocus,
  position:()=>scrollY,limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight)});
const noticePanelMotion=watchReaderScroll({events:$("alert"),focused:noticeFocus,
  position:()=>$("alert").scrollTop,limit:()=>Math.max(0,$("alert").scrollHeight-$("alert").clientHeight)});
// Defer layout writes until outside ResizeObserver delivery. Coalesce
// multiple updated boxes; read the current focus and reader motion then.
let noticeFrame=null;
const noticeSize=new ResizeObserver(()=>{
  if(noticeFrame===null)noticeFrame=requestAnimationFrame(()=>{
    noticeFrame=null;revealNoticeFocus();
  });
});
noticeSize.observe($("workspace-notice"));
noticeSize.observe($("alert"),{box:"border-box"});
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
  return row;
}
function deliveryWarning(name,refused){
  return refused?"The message to "+name+" was not sent.":
    "Could not confirm the message to "+name+". Check that conversation before retrying.";
}
// The recipient may have left before a later contact takes the same name.
// Reserve current labels and older warnings, keeping the original send target.
function refreshDeliveryNames(){
  const rows=Array.from($("alert").children).filter(row=>row.dataset?.recipient);
  if(!rows.length)return;
  const reserved=Array.from(roster.values(),p=>[p.id,rosterContact(p,true)]);
  // A member's full display name can match a channel title and its key.
  for(const row of $("alert").children)if(row.dataset?.channelLabel)reserved.push([null,row.dataset.channelLabel]);
  for(const row of rows){
    const {recipient:id,destination,refused}=row.dataset;
    const mark=identitySuffixes([{id}],()=>destination,p=>p.id,{reserved}).get(id);
    const name=line(destination,mark);
    reserved.push([id,name]);
    const message=deliveryWarning(name,refused==="true");
    if(row.firstChild.textContent!==message){
      row.firstChild.textContent=message;
      row.lastElementChild.ariaDescription=message;
    }
  }
}
function decisionNotice(message){
  if($("detail").open)text("rail-outcome",message);
  const status=$("alert");
  // The decision replaces the warning. Only a fresh snapshot restores activity.
  if(status.dataset.offline)status.dataset.offline="replaced";
  notice(message);
  // Closing the dialog can restore focus to Inbox well below the receipt.
  if(view==="activity"&&!document.hidden&&!selected&&!document.querySelector("dialog[open]"))
    status.scrollIntoView({block:"nearest"});
}
// Only a fresh, authenticated portal stream can carry a chat request. The
// ordinary HTTP path stays available during the handshake and reconnects.
function portalStream(){
  const pending=new Map();
  let socket,ready=false,retry,deadline,id=0,delay=500;
  let chatTimer,workTimer,postTimer,reading=false,again=false,workReading=false,workAgain=false;
  const allowed=()=>!retired&&!document.hidden&&(owner()||channelsOnly())&&session.realtime===true&&
    Date.now()<session.expires_at*1000&&location.protocol==="https:";
  const live=()=>ready&&allowed()&&socket?.readyState===WebSocket.OPEN;
  function stop(reconnect=false){
    const previous=socket,wasReady=ready;
    ready=false;socket=null;
    clearTimeout(retry);clearTimeout(deadline);clearTimeout(chatTimer);clearTimeout(workTimer);
    clearTimeout(postTimer);
    retry=chatTimer=workTimer=postTimer=null;
    reading=again=workReading=workAgain=false;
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
  function scheduleWork(){
    if(workReading){workAgain=true;return;}
    workTimer??=setTimeout(async()=>{
      workTimer=null;
      if(!live()||channelsOnly()||busy)return;
      if(!tick){scheduleWork();return;}
      const current=socket;
      // A newer stream hint needs a fresh snapshot after the accepted read,
      // not another overlapping overview that invalidates its response.
      workReading=true;
      try{await refresh(session,true);}
      finally{
        if(current===socket){
          workReading=false;
          if(workAgain){workAgain=false;scheduleWork();}
        }
      }
    },400);
  }
  function changed(area){
    if(!live())return;
    const channels=channelsOnly();
    if(!channels){
      if(!selected||area!=="chat")scheduleWork();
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
  clearSharing();clearTimeout(meetTimer);clearTimeout(calendarTimer);calendarTime=null;
  edits.reset();
  channelChanges.clear();
  nativeChannels.clear();
  closeTeamTask(false);
  plainDrafts.clear();window.removeEventListener("beforeunload",draftWarning);
  workReturning=false;workOrigin="team";returnHistory=focusHistory=null;closeHistory(false);
  chatPage=1;chatKind="";maxChats=6;filterRemote=revealChats=false;
  portraits.close();
  clearTimeout(sessionTimer);clearTimeout(freshTimer);clearTimeout(activityTimer);reportDeadlines.clear();
  appLoad=null;apps?.clear();apps=null;
  for(const row of $("alert").querySelectorAll(".delivery-notice"))row.remove();
  notice();
  returnMemberFocus=null;
  board.clear();onlyWorking=false;
  branchChoices.clear();reportsByManager.clear();rosterLabels.clear();rosterLabelProjection=undefined;rosterMode="hierarchy";teamRendered=directoryRendered=null;sharedRowsRendered.clear();
  viewRead?.abort();
  stream.stop();closeChannels();rail.clear();
  decisions.close();
  community.clear();
  learning.clear();
  peers.clear();
  tools.hide();
  inbox.clear();
  voice.select(null);
  retired=true; version++;  clearTimeout(tick);
  pool.reset();hosting.reset();


  picker.close();clearBriefing();
   $("draft").value="";
  $("workspace").hidden=$("profile").hidden=$("nav").hidden=true;
  $("detail").close(); $("messages").replaceChildren(); $("recent").replaceChildren();

  $("workspace-goal").hidden=true;text("workspace-goal-text","");
  pendingPost=state=config=session=null;lastWorkspaceUpdate="";
}
function signedOut(){
  // A fragment can outlive its visit after a rail switch or a closed chat.
  // Carry it through the initial sign-in, never a later unrelated expiration.
  const hash=(!currentUser||pendingChatLink?.hash===location.hash)&&parseChatLink(location.hash)?location.hash:"";
  clean();location.replace("/signin.html"+hash);
}
function confirmationWarning(needed){
  const warning=$("reauth"),prior=needed&&warning.hidden?pool.captureFocus():null;
  warning.hidden=!needed;
  return prior;
}
// A slow response can postpone the next poll. Expire everything already
// on screen on its own clock, including an open conversation.
function useSession(user){
  if(retired)return;
  const unchanged=session&&session.expires_at===user.expires_at;
  const freshChanged=session?.fresh_until!==user.fresh_until;
  session=user;
  if(freshChanged){
    clearTimeout(freshTimer);
    const stamp=user.fresh_until;
    // A slow snapshot cannot extend the already known recent-confirmation
    // deadline. Retire its visible Settings controls without another read.
    function expireFresh(){
      if(retired||session?.fresh_until!==stamp)return;
      const left=stamp*1000-Date.now();
      if(left>0){freshTimer=setTimeout(expireFresh,Math.min(left,2147483647));return;}
      if(owner()&&view==="settings"){
        const prior=confirmationWarning(true);
        hosting.update();
        if($("resources").open)pool.update(prior);
      }
    }
    if(Number.isFinite(stamp))expireFresh();
  }
  if(teamEnabled&&!operatingRoster())teamLayout(false);
  if(teamTask&&!teamTaskAllowed())closeTeamTask();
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
// Order a chat page and a separate Apps read by dispatch, including pages
// requested before Apps finished loading. A cached redraw keeps its order.
const chatReads=new WeakMap();
let nextRead=0;
const questionRead=page=>page?chatReads.get(page)??0:++nextRead;
async function api(op, body, query="", keepalive=false,signal){
  const confirmation=session?.fresh_until;
  const read=["messages","conversation","channel-read"].includes(op)&&questionRead();
  const timeout=AbortSignal.timeout(op==="resource"&&body?.action==="prepare_cpu"?135000:18000);
  const sent=!keepalive&&!signal&&stream.request(op,body,query);
  const res=sent?await sent:await fetch("/api/studio?op="+op+query, {method:body?"POST":"GET",
    keepalive,
    headers:{"X-Studio-Request":"1",...(body?{"Content-Type":"application/json"}:{})},
    body:body?JSON.stringify(body):undefined,cache:"no-store",redirect:"error",
    signal:signal&&AbortSignal.any?AbortSignal.any([signal,timeout]):timeout});
  if(res.status===401){signedOut();throw Error("Session expired.");}
  // A refusal from before a newer accepted, still-current confirmation
  // belongs to its original request. Do not reset the renewed workspace.
  if(res.status===428&&!retired&&!(session?.fresh_until>confirmation&&Date.now()<expires())){
    $("reauth").hidden=false;
    pool.reset();hosting.suspend($("reauth").querySelector("a"));learning.lock();
    notice("You’re signed in. Confirm with Google for this change.");
  }
  const item=sent?res.data:["apps","messages","conversation","channel-read"].includes(op)?
    readJSON(await res.text()):await res.json();
  if(res.status<200||res.status>=300) throw Object.assign(Error(item.error||"Request failed."),{status:res.status,code:item.code,field:item.field});
  if(read&&item&&typeof item==="object")chatReads.set(item,read);
  return item;
}
function elapsed(t){
  if(!t) return "No shared updates";
  const s=Math.max(0,state.now-t);
  return s<60?"Just now":s<3600?Math.floor(s/60)+"m ago":s<86400?Math.floor(s/3600)+"h ago":Math.floor(s/86400)+"d ago";
}
function avatar(p){
  const face=node("span","avatar",avatarInitials(p.name));
  face.dataset.hue=p.sector==="studio"?0:avatarHue(p.sector||"");
  // The name is already part of the card. Initials and portraits are decorative.
  face.ariaHidden="true";
  return paintPortrait(face,p.portrait);
}
function lastActivity(p){
  if(p.assignment)return (p.assignment.active?"Assigned · ":"Last task · ")+elapsed(p.assignment.at);
  return p.last_at?"Shared "+elapsed(p.last_at):"No shared updates";
}
function hasActivitySignal(p){
  return p.working||p.live?.length||p.activity_status?.source==="reported";
}
function expireRosterActivity(){
  // Keep the last known assignments and reporting lines. Only a fresh
  // snapshot can restore a call phase or report, even if another notice
  // replaces the connection warning before the next read.
  for(const p of state.members){
    if(!hasActivitySignal(p))continue;
    p.working=false;
    delete p.live;
    p.activity_status={state:"unknown"};
  }
}
// A repeated report keeps its original deadline. Its remaining lifetime
// can reflect a later server sample than the dispatch of a queued read.
function recordReportDeadlines(readAt){
  const next=new Map(),now=state.now*1000;
  for(const p of state.members){
    const report=p.activity_status;
    if(report?.source!=="reported"||!Number.isFinite(report.expires))continue;
    const key=JSON.stringify([report.at,report.expires,report.state]),old=reportDeadlines.get(p.id);
    const remaining=report.expires*1000-now;
    next.set(p.id,old?.key===key&&remaining>0?old:{key,end:readAt+Math.max(0,remaining)});
  }
  reportDeadlines=next;
  expireReportedActivity(false);
}
function expireReportedActivity(repaint=true){
  clearTimeout(activityTimer);
  if(retired||!owner()||!state||document.hidden)return;
  const now=performance.now();
  let changed=false,next=Infinity,profile;
  for(const p of state.members){
    const deadline=reportDeadlines.get(p.id)?.end;
    if(p.activity_status?.source!=="reported"||!Number.isFinite(deadline))continue;
    if(deadline<=now){
      p.activity_status={state:"unknown"};changed=true;
      if(p.id===selected)profile=p;
    }else next=Math.min(next,deadline);
  }
  if(changed&&repaint)repaintActivity(profile);
  if(Number.isFinite(next))activityTimer=setTimeout(expireReportedActivity,Math.min(2147483647,Math.ceil(next-now)));
}
function repaintActivity(profile){
  if(profile&&profile.id===selected&&!thread&&$("detail").open)drawMemberDescription(profile);
  if(view==="team")render();
  else renderWorkingCount();
}
function reportedActivity(p){
  // A placement or an old report is not evidence of present activity.
  if(!owner()||!p.independent&&!p.activity_status)return null;
  const report=p.activity_status;
  if(!report||report.source!=="reported"||!(report.expires>state.now))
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
// The same render projection detects unchanged Team rows. Provider heartbeat
// timestamps and unrelated snapshot fields are not display state.
function cardState(p){
  const reports=directReports(p.id).length,manager=roster.get(p.manager_id);
  return {id:p.id,name:p.name,sector:p.sector,role:rosterRole(p),manager:p.manager_id,
    managerName:manager&&rosterContact(manager),
    portrait:p.portrait,reports,detail:activityLabel(p)||lastActivity(p),
    active:workingNow(p),phase:p.live?.[0]?.label,
    status:p.live?.length?"live":p.working?"working":reportedActivity(p)||"history",
    assignment:p.assignment&&{key:p.assignment.key,title:p.assignment.title,stage:assignmentStage(p.assignment),
      active:p.assignment.active,when:elapsed(p.assignment.at)}};
}
function personCard(p,cls="",depth=0,card=cardState(p)){
  const b=node("button","person "+cls);
  const taskKey=hasRail()&&card.assignment?.key;
  const compact=operatingRoster();
  b.dataset.member=card.id; b.dataset.sector=card.sector;
  const body=node("span","copy");
  body.append(setMemberName(node("strong"),card.name),node("small","",memberDisplayName(card.role)));
  // The open first layer already groups each person under their manager.
  // Keep the explicit names in People and in deeper, collapsible branches.
  if(!cls||cls==="leader"||cls==="report"&&(!compact||depth>2)){
    const structure=[card.managerName?"Reports to "+memberDisplayName(card.managerName):"",card.reports&&cls!=="report"?card.reports+" direct report"+(card.reports===1?"":"s"):""].filter(Boolean);
    if(structure.length)body.append(node("span","person-structure",structure.join(" · ")));
  }
  if(compact)b.title="Message "+rosterContact(p);
  else if(card.assignment)b.title=card.assignment.title+" · "+card.assignment.when;
  const activity=node("span","time"+(card.active?" active":""),card.detail);
  activity.dataset.state=card.status;
  if(!compact)body.append(activity);
  if(cls&&card.assignment&&!taskKey){
    const task=node("span","person-task",card.assignment.title);
    const label=(card.assignment.active?"Assigned":"Last task")+" · "+card.assignment.when;
    if(card.detail!==label)task.prepend(node("span","person-task-label",label));
    body.append(task);
  }
  if(card.phase)b.dataset.phase=card.phase;
  b.append(avatar(p),body);
  if(compact)b.append(activity);
  b.onclick=e=>{
    // A pointer needn't focus a button. Remember the card that opened the dialog.
    b.focus({preventScroll:true});
    inspect(card.id);
    if(!e.detail&&owner())chat.focusComposer();
  };
  if(compact&&!card.assignment){
    const row=node("div","directory-contact");
    // A missing shared-task headline says nothing about projects or cases.
    row.append(b,node("span","no-assignment","No shared task shown"));
    return row;
  }
  if(!taskKey)return b;
  // The same current assignment opens directly from either roster view.
  const row=node("div","directory-contact"),task=node("button","task-jump");
  const copy=node("span","",card.assignment.title);
  const label=(card.assignment.active?"Assigned":"Last task")+" · "+card.assignment.when;
  // A member's activity can refer to a different task. Keep a submitted
  // or blocked assignment distinct from their latest activity report.
  const stage=compact&&card.assignment.stage;
  if(stage)copy.prepend(node("span","person-task-label",stage));
  else if(card.detail!==label&&(!compact||!card.assignment.active))copy.prepend(node("span","person-task-label",label));
  task.append(copy);task.dataset.taskKey=taskKey;
  task.ariaLabel=(card.assignment.active?"Assigned to ":"Last task for ")+(compact?rosterContact(p):card.name)+" · "+card.assignment.title;
  if(stage)task.ariaLabel+=" · "+stage;
  task.title=task.ariaLabel+(compact?" · "+card.assignment.when:"");
  task.setAttribute("aria-haspopup","dialog");
  task.onclick=()=>{
    if(!hasRail()||roster.get(card.id)?.assignment?.key!==taskKey)return;
    openTeamTask(taskKey,task);
  };
  row.append(b,task);return row;
}
// Compare the complete visible hierarchy before constructing detached cards.
// A closed branch's current disclosure count is visible, but its descendants
// are drawn from the current roster when it opens.
const hierarchyVersions=new WeakMap();
function hierarchyCardMark(person,compact){
  return [cardState(person),compact?rosterContact(person):null];
}
function hierarchyBranchMark(person,ancestors,lead,compact){
  const path=new Set(ancestors).add(person.id);
  const children=directReports(person.id).filter(p=>!path.has(p.id));
  const open=!!children.length&&(branchChoices.get(person.id)??(lead&&compact));
  return [hierarchyCardMark(person,compact),children.length,children.length?rosterContact(person):null,open,
    open?children.map(p=>hierarchyBranchMark(p,path,false,compact)):[]];
}
// The shared manager index is also used by the directory and contact panel.
function reportBranch(person,ancestors=new Set(),lead=false){
  const branch=node("div","report-branch");
  branch.append(personCard(person,lead?"lead":"report",ancestors.size));
  const path=new Set(ancestors).add(person.id);
  const children=directReports(person.id).filter(p=>!path.has(p.id));
  if(!children.length)return branch;
  const tree=node("details","report-tree"),summary=node("summary","report-summary",
    children.length+" direct report"+(children.length===1?"":"s"));
  summary.dataset.reportBranch=person.id;
  summary.setAttribute("aria-label",(operatingRoster()?rosterContact(person):memberDisplayName(rosterContact(person)))+" · "+summary.textContent);
  const list=node("div","report-list");
  tree.append(summary,list);branch.append(tree);
  const show=()=>{
    if(tree.open)list.replaceChildren(...directReports(person.id).filter(p=>!path.has(p.id)).map(p=>reportBranch(p,path)));
    else list.replaceChildren();
  };
  // Open the first layer of reports once. A deliberate collapse must
  // survive polling, a search and a trip through the other Team views.
  tree.open=branchChoices.get(person.id)??(lead&&operatingRoster());
  branchChoices.set(person.id,tree.open);
  show();
  tree.ontoggle=()=>{
    if(!tree.isConnected)return;
    if(tree.open===branchChoices.get(person.id))return;
    // Before changing the saved disclosure choice, verify the complete
    // previously rendered branch against the current visible projection.
    // Only this exact local transition can update its retained version.
    const outer=tree.closest("#branches > .report-branch"),rootId=$("root").querySelector("[data-member]")?.dataset.member;
    const lead=roster.get(outer?.querySelector("[data-member]")?.dataset.member),compact=!!operatingRoster(),rail=!!hasRail();
    const version=()=>JSON.stringify([compact,rail,hierarchyBranchMark(lead,new Set([rootId]),true,compact)]);
    const same=outer&&rootId&&lead&&directReports(rootId).includes(lead)&&hierarchyVersions.get(outer)===version();
    branchChoices.set(person.id,tree.open);
    show();
    if(same&&tree.isConnected&&tree.closest("#branches > .report-branch")===outer)hierarchyVersions.set(outer,version());
    else hierarchyVersions.delete(outer);
  };
  return branch;
}
const plannedDepartments=()=>owner()?state.departments||[]:[];
let rosterMode="hierarchy",teamEnabled=false,onlyWorking=false;
const board=teamBoard({api,now:()=>state.now,person:id=>roster.get(id),contact:rosterContact,avatar,elapsed,
  visible:()=>operatingRoster()&&view==="team"&&rosterMode==="work"&&!$("team-board").hidden&&!$("detail").open&&!historyOpen(),
  evidence:(key,restore)=>rail.reference(key,restore),
  task:openTeamTask,decision:(item,returnFocus)=>{
    if(operatingRoster()&&view==="team")decisions.open(item,state.inbox,null,returnFocus);
  }
});
const toolbar=document.querySelector(".roster-toolbar"),mode=toolbar.querySelector(".roster-mode");
const finder=toolbar.querySelector(".search"),results=document.querySelector(".directory-results");
// Keep the existing launchers and their focus/return contracts. People and
// Hierarchy still share the directory, filters, contacts and reporting tree.
// Keep the existing history route beside the Team modes on a normal
// viewport. Short screens retain the compact decision and blocker view.
const shortTeamHistory=matchMedia("(max-height:460px)");
// Match the layout viewport immediately, even before a queued media
// query change has been delivered by the browser.
const teamHistoryHost=()=>innerHeight<=460?$("team-all"):toolbar;
let visibleHistoryHost=null;
function rememberTeamHistory(){
  if(!teamEnabled||view!=="team"||document.activeElement?.id!=="workspace-work"){
    visibleHistoryHost=null;return;
  }
  const work=document.activeElement,host=teamHistoryHost();
  // Resize can clip the previous toolbar before matchMedia moves it.
  // Keep the last visibility sample from the layout the reader chose.
  if(work.parentNode===host)visibleHistoryHost=elementPlacement(work)?.full?host:null;
}
document.addEventListener("focusin",rememberTeamHistory);
document.addEventListener("keyup",event=>{if(event.key==="Tab")rememberTeamHistory();});
window.addEventListener("scroll",rememberTeamHistory,{passive:true});
window.addEventListener("resize",()=>{placeTeamHistory();rememberTeamHistory();});
function placeTeamHistory(){
  if(!teamEnabled||view!=="team")return;
  const work=$("workspace-work"),host=teamHistoryHost();
  if(work.parentNode===host)return;
  const focused=document.activeElement===work,retain=board.retainAction(focused&&visibleHistoryHost===work.parentNode?work:null);
  if(host===$("team-all"))host.prepend(work);else host.append(work);
  if(focused&&document.activeElement===document.body&&work.getClientRects().length)
    work.focus({preventScroll:true});
  retain?.();
  rememberTeamHistory();
}
shortTeamHistory.addEventListener("change",placeTeamHistory);
function teamLayout(enabled){
  if(enabled!==teamEnabled){
    teamEnabled=enabled;teamRendered=null;
    rosterMode=enabled?"work":"hierarchy";onlyWorking=false;
    $("directory").classList.toggle("team-operating",enabled);
    for(const id of ["team-work","team-summary","team-size","team-all"])$(id).hidden=!enabled;
    if(enabled){
      mode.append($("team-hierarchy"));
      toolbar.after($("team-chat"));$("roster-query").prepend(finder);
      $("team-all").append($("team-sharing"));
      $("workspace-goal-link").ariaLabel="View shared goal in Settings";
      text("workspace-goal-link","Shared goal");
    }else{
      board.clear();$("team-board").hidden=true;
      $("team-working").replaceChildren();
      mode.append($("team-people"));
      $("team-threads").before($("team-sharing"));
      toolbar.before($("team-chat"));toolbar.prepend(finder);
      $("workspace-goal-link").removeAttribute("aria-label");
      text("workspace-goal-link","View goal");
    }
  }
  const here=enabled&&view==="team";
  if(!here)board.cancel();
  document.body.classList.toggle("team-overview",here);
  const goal=$("workspace-goal"),work=$("workspace-work"),count=$("work-count");
  // A decision badge belongs to the Work tab when browsing the roster.
  // The visible decision prompt already explains that count on the board.
  const launcher=here?$("team-work"):work;
  if(count.parentNode!==launcher){
    const prior=count.parentNode;
    for(const attr of ["aria-label","title"]){
      if(prior.hasAttribute(attr))launcher.setAttribute(attr,prior.getAttribute(attr));
      prior.removeAttribute(attr);
    }
    launcher.append(count);
  }
  if(here){
    if(goal.parentNode!==$("team-summary"))$("team-summary").prepend(goal);
    placeTeamHistory();
    if(work.firstChild.textContent!=="History")work.firstChild.textContent="History";
    if(work.getAttribute("aria-label")!=="All work & history")work.setAttribute("aria-label","All work & history");
  }else{
    if(work.getAttribute("aria-label")==="All work & history")work.removeAttribute("aria-label");
    if(goal.parentNode!==$("workspace"))$("team").before(goal);
    if($("directory").contains(work)){
      $("work-back").after(work);
      work.firstChild.textContent="Work";
    }
  }
}
function teamSummary(active,reported){
  const trigger=$("team-working"),count=active.length,observed=count-reported;
  const offline=$("alert").dataset.offline;
  const portraits=node("span","team-faces"),label=node("span","team-activity");
  if(count&&!offline){
    for(const p of active.slice(0,3))portraits.append(avatar(p));
    // Observations include calls still connecting. Keep them distinct from
    // reports of work, and count a member with both signals only once.
    if(observed&&reported)label.textContent=observed+" active now · "+reported+" reported working";
    else label.append(count+" ",node("span","team-unit",count===1?"member ":"members "),observed?"active now":"reported working");
  }else label.textContent=offline?"Activity unavailable":"View member activity";
  if(!trigger.firstChild?.isEqualNode(portraits)||!trigger.lastChild.isEqualNode(label))
    trigger.replaceChildren(portraits,label);
  trigger.hidden=false;
  const action=!count||offline?"View all members":observed?"Show active members":"Show working members";
  trigger.title=trigger.ariaLabel=label.textContent+". "+action;
  const size=" · "+roster.size;
  if($("team-size").textContent!==size)text("team-size",size);
}
// WebKit can clamp a scrolled document when pending layout and a row
// replacement coincide. Settle the current page before changing rows, but
// only for an already visible exact owner control in a passive People read.
function settleOwnerPeopleLayout(list){
  const active=document.activeElement,port=document.scrollingElement;
  if(!operatingRoster()||view!=="team"||$("detail").open||taskDialog.open||!list.contains(active)||
     !active.matches("button.person[data-member],button.task-jump[data-task-key]")||!port.scrollTop)return;
  if(elementPlacement(active)?.full)void port.scrollHeight;
}
function directory(passive=false){
  const showing=teamEnabled&&rosterMode==="work";
  $("team-board").hidden=!showing;
  $("team-work").setAttribute("aria-pressed",String(showing));
  for(const el of [finder,$("roster-query"),results])el.hidden=showing;
  if(showing){
    $("team-people").setAttribute("aria-pressed","false");
    $("team-hierarchy").setAttribute("aria-pressed","false");
    $("team-hierarchy").disabled=!coordinatorId();
    $("team-map").hidden=$("people").hidden=$("department-purpose").hidden=true;
    directoryRendered=null;
    for(const id of ["root","branches","people"])if($(id).childElementCount)$(id).replaceChildren();
    board.draw();
    return;
  }
  board.cancel();
  const term=trimUnicodeWhitespace($("find").value);
  const team=filter?state.members.filter(p=>p.sector===filter):state.members;
  const purpose=plannedDepartments().find(d=>d.name===filter)?.purpose;
  $("department-purpose").hidden=!purpose;
  text("department-purpose",purpose||"");
  const matches=memberMatcher(term),people=team.filter(p=>(!onlyWorking||workingNow(p))&&matches(p));
  const filtered=!!(term||filter||onlyWorking);
  // Keep the exact department visible even when a native picker clips its label.
  const scope=teamEnabled&&filter?$("filters").querySelector('option:checked,button[aria-pressed="true"]')?.textContent:"";
  const unavailable=onlyWorking&&$("alert").dataset.offline;
  // The current filtered count can mix observations and self-reports.
  // Describe the matching rows, not unrelated members outside the filter.
  const observed=onlyWorking&&people.some(p=>p.working),reported=onlyWorking&&people.some(p=>!p.working);
  const activity=!onlyWorking?"":observed&&reported?"Active or reported working · ":
    observed?"Active · ":reported?"Reported working · ":"Working · ";
  const total=(filtered?people.length+" of "+state.members.length:people.length)+(scope?"":state.members.length===1?" member":" members");
  const count=(scope?scope+" · ":"")+(unavailable?"Active members":activity+total);
  if($("directory-count").textContent!==count)text("directory-count",count);
  $("directory-clear").hidden=!filtered;
  const first=roster.get(coordinatorId());
  for(const tree of $("branches").querySelectorAll(".report-tree")){
    const id=tree.firstElementChild.dataset.reportBranch;
    if(directReports(id).length)branchChoices.set(id,tree.open);else branchChoices.delete(id);
  }
  const hierarchy=!!first&&!filtered&&rosterMode==="hierarchy";
  $("team-hierarchy").disabled=!first;
  $("team-hierarchy").setAttribute("aria-pressed",String(hierarchy));
  $("team-people").setAttribute("aria-pressed",String(!hierarchy));
  $("team-map").hidden=!hierarchy;
  $("people").hidden=hierarchy;
  if(hierarchy){
    directoryRendered=null;
    $("people").replaceChildren();
    const sameRoot=$("root").querySelector("[data-member]")?.dataset.member===first.id;
    const compact=!!operatingRoster(),rail=!!hasRail();
    const replace=(id,rows)=>{
      const target=$(id);
      // The exact current member and task keys own these actions. Keep
      // equivalent branches attached when another branch changes; a
      // different coordinator must rebuild the captured ancestor paths.
      if(!sameRoot){
        target.replaceChildren(...rows.map(({mark,build})=>{
          const row=build();hierarchyVersions.set(row,mark);return row;
        }));return;
      }
      for(const [i,{mark,build}] of rows.entries()){
        const prior=target.childNodes[i];
        if(passive&&prior&&hierarchyVersions.get(prior)===mark)continue;
        const row=build();
        if(!prior)target.append(row);
        else if(!row.isEqualNode(prior))prior.replaceWith(row);
        hierarchyVersions.set(target.childNodes[i],mark);
      }
      while(target.childNodes.length>rows.length)target.lastChild.remove();
    };
    replace("root",[{mark:JSON.stringify([compact,rail,hierarchyCardMark(first,compact)]),build:()=>personCard(first,"leader")}]);
    const path=new Set([first.id]);
    replace("branches",directReports(first.id).map(p=>({
      mark:JSON.stringify([compact,rail,hierarchyBranchMark(p,path,true,compact)]),build:()=>reportBranch(p,path,true)
    })));
    return;
  }
  $("root").replaceChildren();
  $("branches").replaceChildren();
  const empty=unavailable?"Activity unavailable.":!team.length?(filter?"No members in this department yet.":"No agents have joined yet."):
    onlyWorking&&!term?"No members currently show as working.":"No matching members.";
  // Only the filtered, passive viewer directory can reuse this projection.
  // Owner/task controls and the hierarchy keep their current rendering paths.
  const visibleMark=filtered&&!owner()&&!hasRail()?JSON.stringify([people.map(cardState),empty]):null;
  if(visibleMark!==null&&visibleMark===directoryRendered&&$("people").childElementCount)return;
  directoryRendered=null;
  const list=$("people"),rows=people.length?people:[null];
  // Each card action captures only its exact member and current task key.
  // Reuse an unchanged display projection at any position, not the old slot.
  const compact=!!operatingRoster(),rail=!!hasRail();
  let settled=!passive;
  const beforeChange=()=>{if(!settled){settled=true;settleOwnerPeopleLayout(list);}};
  const existing=new Map([...list.children].map(row=>[personDirectoryVersions.get(row),row]));
  const desired=rows.map((p,i)=>{
    const card=p&&cardState(p),mark=JSON.stringify([compact,rail,card,p?(compact?rosterContact(p):null):empty]);
    const same=existing.get(mark);
    if(same)return same;
    const row=p?personCard(p,"",0,card):node("p","",empty),prior=list.children[i];
    const current=prior?.isEqualNode(row)?prior:row;
    personDirectoryVersions.set(current,mark);
    return current;
  });
  const active=document.activeElement,focused=desired.find(row=>row.contains(active)),keep=new Set(desired);
  for(const row of [...list.children])if(!keep.has(row)){beforeChange();row.remove();}
  // As in direct reports, move surrounding rows, never the exact focus.
  let anchor=null;
  for(let i=desired.length-1;i>=0;i--){
    const row=desired[i];
    if(row!==focused&&(row.parentNode!==list||row.nextSibling!==anchor)){beforeChange();list.insertBefore(row,anchor);}
    anchor=row;
  }
  directoryRendered=visibleMark;
}
const narrowRoster=matchMedia("(max-width:959px)");
const fullSearchHint=$("find").placeholder;
function departmentControls(){
  const occupied=new Set(state.members.map(p=>p.sector));
  const groups=[...new Set(["",...occupied,...plannedDepartments().map(d=>d.name)])];
  if(!groups.includes(filter))filter="";
  const aliases=new Set(groups.filter(key=>departmentName(key)!==key).map(departmentName));
  aliases.add("Everyone");
  const menu=teamEnabled&&(narrowRoster.matches||groups.length>5||groups.some(name=>name?.length>15));
  if(teamEnabled)aliases.add("All departments");
  const hint=teamEnabled&&narrowRoster.matches?"Search":fullSearchHint;
  if($("find").placeholder!==hint)$("find").placeholder=hint;
  const filters=$("filters");
  filters.hidden=teamEnabled&&groups.length===1;
  // Longer escape sequences can obscure the difference between native options.
  // Keep a readable mark for short blank names and rank longer ones by exact key.
  const blankLabels=new Map();let long=0;
  for(const group of groups.filter(group=>group&&!authoredDisplayName(group)).sort()){
    const mark=departmentKeyMark(group);
    blankLabels.set(group,mark.length>24?"Department <"+(++long)+">":"Department · "+mark);
  }
  const baseLabel=group=>blankLabels.get(group)||(aliases.has(group)?"Department · "+group:departmentName(group)||(menu?"All departments":"Everyone"));
  const vacancy=group=>group&&!occupied.has(group)?" · Vacant":"";
  const labelOf=(group,mark)=>baseLabel(group)+(mark?" · "+mark:"");
  const markers=identitySuffixes(groups.filter(group=>group&&group!=="studio").map(id=>({id})),
    item=>baseLabel(item.id),item=>blankLabels.get(item.id)||item.id,{
      reserved:groups.filter(group=>!group||group==="studio").map(group=>[group,baseLabel(group)+vacancy(group)]),
      labels:(item,mark)=>[labelOf(item.id,mark)+vacancy(item.id)]
    });
  const controls=groups.map(group=>{
    const label=labelOf(group,markers.get(group));
    const vacant=group&&!occupied.has(group);
    if(menu){
      const option=node("option","",label+(vacant?" · Vacant":""));option.value=group;return option;
    }
    const b=node("button","",label);
    if(vacant)b.append(node("small",""," · Vacant"));
    b.setAttribute("aria-pressed",String(group===filter));b.dataset.group=group;
    b.onclick=()=>selectDepartment(group);
    return b;
  });
  // A new status should not close a department chooser or detach a focused filter.
  let host=filters;
  if(menu){
    host=filters.querySelector("select");
    if(!host){
      host=node("select");host.ariaLabel="Department";host.setAttribute("aria-controls","people");
      host.onchange=()=>selectDepartment(host.value);
      filters.replaceChildren(host);
    }
  }
  if(controls.length!==host.childElementCount||controls.some((control,i)=>!control.isEqualNode(host.children[i])))
    host.replaceChildren(...controls);
  if(menu&&(host.value!==filter||host.dataset.group!==filter))host.dataset.group=host.value=filter;
}
// A native Tab may stop on a sliver of a filter in the compact strip.
// Reveal only fresh keyboard navigation, not a passive focus restoration.
document.addEventListener("keydown",event=>{
  if(!event.isTrusted||event.key!=="Tab"||event.altKey||event.ctrlKey||event.metaKey)return;
  const filters=$("filters");
  if(filters.scrollWidth<=filters.clientWidth)return;
  const reveal=({target})=>{
    if(event.defaultPrevented||target.parentElement!==filters||!target.matches("button:focus-visible"))return;
    const bounds=filters.getBoundingClientRect(),r=target.getBoundingClientRect();
    if(!r.width||r.width>bounds.width)return;
    const delta=r.left<bounds.left?Math.floor(r.left-bounds.left):r.right>bounds.right?Math.ceil(r.right-bounds.right):0;
    if(delta)filters.scrollBy({left:delta,behavior:"instant"});
  };
  filters.addEventListener("focusin",reveal,{once:true});
  setTimeout(()=>filters.removeEventListener("focusin",reveal),0);
});
// An exact focused filter owns a breakpoint handoff unless the reader
// moved away. Do not depend on a visible sample before native resize.
let filterBreakpoint=narrowRoster.matches,parkedFilter=null;
document.addEventListener("focusin",()=>{parkedFilter=null;});
document.addEventListener("scrollend",event=>{
  // A queued media-query event can still report the old breakpoint.
  // Only a settled offscreen position in the old viewport is reader motion.
  if(!event.isTrusted||(innerWidth<=959)!==filterBreakpoint||
     event.target!==document&&event.target!==$("filters"))return;
  const focused=directoryReaderControl();
  parkedFilter=focused?.closest("#filters")&&!directoryFocusVisible(focused)?focused:null;
},{capture:true,passive:true});
narrowRoster.addEventListener("change",()=>{
  if(!teamEnabled||!state){filterBreakpoint=narrowRoster.matches;parkedFilter=null;return;}
  const anchor=teamDirectoryFocus();
  if(anchor?.group!=null)anchor.visible=!anchor.moved&&anchor.focused!==parkedFilter;
  departmentControls();
  if(anchor)restoreTeamDirectoryFocus(anchor);
  filterBreakpoint=narrowRoster.matches;
});
function selectDepartment(group){
  filter=group;
  for(const b of $("filters").children){
    if(b.tagName==="SELECT")b.dataset.group=b.value=group;
    else b.setAttribute("aria-pressed",String(b.dataset.group===group));
  }
  directory();
}
function sharedRowMember(key,p){
  return p?.name?rosterContact(p,true):!p&&key.startsWith("event:")?"Member not listed":"Unassigned";
}
function listRow(key,p,title,when){
  const row=node(p?"button":"div","lineitem");
  row.dataset.sharedRow=key;
  if(p){
    row.type="button";row.dataset.member=p.id;
    row.onclick=()=>inspect(p.id);row.dataset.sector=p.sector;row.append(avatar(p));
  }
  const copy=node("span","copy");
  copy.append(node("strong","",title),setMemberName(node("small"),sharedRowMember(key,p)));
  row.append(copy,node("small","",elapsed(when)));
  return row;
}
// Preserve the public Work rows when nothing displayed has changed. When a
// row changes, its stable record key and current assignee govern focus, not
// its index in the newly sorted list.
const sharedRowsRendered=new Map(),viewerSharedMarks=new WeakMap(),ownerSharedMarks=new WeakMap();
const sharedRowMark=([key,person,title])=>JSON.stringify([
  key,person?.id,person?.name,sharedRowMember(key,person),person?.sector,person?.portrait,title]);
function sharedAge(row,at,beforeChange){
  // Keep the same text node when it is the reader's scroll anchor.
  const age=row.lastElementChild.firstChild,label=elapsed(at);
  if(age.data===label)return false;
  beforeChange?.();age.data=label;return true;
}
// Only the current public Work list owns a native copied passage. Capture
// before the first actual Text or row change, not on an equal poll.
function viewerSharedReadingGuard(list){
  const localFocus=()=>document.activeElement===document.body||
    $("shared-activity").contains(document.activeElement)||document.activeElement===$("work-back");
  return readingPassageGuard(list,localFocus,true);
}
// Each list may own only one sampled passage during this render. A
// changed passage retired in the first list must not be captured again
// when focus moves in the second list.
function captureSharedReading(list,readings){
  if(!readings.has(list))readings.set(list,viewerSharedReadingGuard(list));
}
// A native focus handoff can clear a selection in the other visible public
// Work list even if its projection is unchanged. Capture only immediately
// before moving or removing the actual current focused direct row.
function capturePeerSharedReading(list,row,readings){
  if(row!==document.activeElement||row?.parentElement!==list||view!=="activity"||$("detail")?.open)return;
  const shared=$("shared-activity"),peer=list.id==="timeline"?$("jobs"):$("timeline");
  if(!shared||shared.hidden||!shared.contains(list)||!shared.contains(peer)||
     !list.getClientRects().length||!peer?.getClientRects().length)return;
  captureSharedReading(peer,readings);
}
// Settle all exact contributions before focus repair, including a peer
// list captured before its own later mutation in this same render.
function settleSharedReading(readings){
  for(const [list,finish] of readings)readings.set(list,finish?.());
}
// The public viewer rows have no mutable controls. Reuse exact unchanged
// display projections and update the relative time independently.
function viewerSharedRows(id,rows,empty,readingRepairs=new Map()){
  const target=$(id),marks=rows.map(sharedRowMark);
  const signature=JSON.stringify(marks);
  const beforeChange=()=>captureSharedReading(target,readingRepairs);
  if(sharedRowsRendered.get(id)===signature&&target.childElementCount===(rows.length||1)){
    let changed=false;
    rows.forEach((item,i)=>{changed=sharedAge(target.children[i],item[3],beforeChange)||changed;});return changed;
  }
  beforeChange();sharedRowsRendered.set(id,signature);
  if(!rows.length){
    capturePeerSharedReading(target,document.activeElement,readingRepairs);
    target.replaceChildren(node("p","empty",empty));return true;
  }
  const unique=new Map(),counts=new Map();
  for(const row of target.children){
    const mark=viewerSharedMarks.get(row);
    if(mark!==undefined)unique.set(mark,unique.has(mark)?null:row);
  }
  for(const mark of marks)counts.set(mark,(counts.get(mark)||0)+1);
  const next=rows.map((item,i)=>{
    const mark=marks[i],same=counts.get(mark)===1&&unique.get(mark);
    const row=same||listRow(...item);viewerSharedMarks.set(row,mark);sharedAge(row,item[3]);return row;
  });
  const keep=new Set(next);
  for(const row of [...target.children])if(!keep.has(row)){
    capturePeerSharedReading(target,row,readingRepairs);row.remove();
  }
  next.forEach((row,i)=>{
    if(target.children[i]!==row){
      capturePeerSharedReading(target,row,readingRepairs);target.insertBefore(row,target.children[i]||null);
    }
  });
  return true;
}
function sharedRows(id,rows,empty,readingRepairs){
  if(!owner())return viewerSharedRows(id,rows,empty,readingRepairs);
  const target=$(id);
  const marks=rows.map(sharedRowMark);
  const signature="owner:"+JSON.stringify(marks);
  if(sharedRowsRendered.get(id)===signature&&target.childElementCount===(rows.length||1)){
    let changed=false;
    rows.forEach((item,i)=>{changed=sharedAge(target.children[i],item[3])||changed;});
    return changed;
  }
  sharedRowsRendered.set(id,signature);
  // A sibling's current update must not detach an exact owner action
  // already under the pointer. Different record, actor or display retires
  // it; relative time still follows the current report.
  if(!rows.length)target.replaceChildren(node("p","empty",empty));
  else{
    for(const [i,item] of rows.entries()){
      const mark=marks[i],old=target.children[i];
      if(ownerSharedMarks.get(old)===mark){sharedAge(old,item[3]);continue;}
      const row=listRow(...item);ownerSharedMarks.set(row,mark);
      if(old)old.replaceWith(row);else target.append(row);
    }
    while(target.children.length>rows.length)target.lastElementChild.remove();
  }
  return true;
}
// A refresh can replace the member buttons. The same person can appear in
// the org chart, directory and shared Work, so restore the original row too.
let returnMemberFocus=null,teamRendered=null,directoryRendered=null;
const personDirectoryVersions=new WeakMap();
function memberFocus(button=document.activeElement){
  const workContact=tools.workContactFocus();if(workContact)return {workContact};
  const section=button?.closest("#root,#branches,#people,#filters,#timeline,#jobs");
  if(!section)return;
  if(button.dataset.sharedRow&&button.dataset.member){
    const r=button.getBoundingClientRect();
    const retained=owner()&&button===document.activeElement&&r.width>0&&r.height>0&&
      r.top>=0&&r.bottom<=innerHeight&&r.left>=0&&r.right<=innerWidth&&
      button.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))?button:null;
    return {section,row:button.dataset.sharedRow,id:button.dataset.member,top:r.top,retained};
  }
  if(section.id==="filters")return {section,group:button.dataset.group};
  if(button.dataset.reportBranch)return {section,id:button.dataset.reportBranch,disclosure:true};
  const task=button.classList.contains("task-jump")&&button.dataset.taskKey;
  const id=(task?button.previousElementSibling:button)?.dataset.member;
  if(id){
    const r=task&&button.getBoundingClientRect();
    const taskVisible=!!r&&r.top>=0&&r.bottom<=innerHeight;
    // The exact parked owner task is a keyboard stop, not the visible
    // passage being read. Capture its current surviving People landmarks.
    const parkedTask=task&&!taskVisible&&section.id==="people"&&owner()&&hasRail()&&button===document.activeElement?
      {control:button,reading:directoryReadingMarker(button,true),scroll:scrollY,scope:directoryReaderScope()}:null;
    return {section,id,task,taskVisible,parkedTask};
  }
}
function memberControl(anchor){
  const person=[...anchor.section.querySelectorAll("[data-member]")].find(b=>b.dataset.member===anchor.id);
  const currentTask=anchor.task&&person?.closest(".directory-contact")?.querySelector(".task-jump");
  const task=currentTask&&currentTask.dataset.taskKey===anchor.task?currentTask:null;
  const disclosure=anchor.disclosure&&[...anchor.section.querySelectorAll("[data-report-branch]")].find(b=>b.dataset.reportBranch===anchor.id);
  return disclosure||task||person;
}
function restoreMemberFocus(anchor,fromChat=false){
  if(!anchor||$("detail").open)return;
  if(anchor.restore){anchor.restore();return;}
  if(anchor.workContact){if(view==="activity")tools.restoreWorkContact(anchor.workContact);return;}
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
  if(anchor.row){
    if(view!=="activity"||$("shared-activity").hidden)return;
    const button=[...anchor.section.querySelectorAll("button[data-shared-row]")].find(b=>
      b.dataset.sharedRow===anchor.row&&b.dataset.member===anchor.id);
    const target=button||anchor.section.parentElement.querySelector("h2");
    if(target&&(document.activeElement!==target||fromChat&&button===anchor.retained&&!elementPlacement(target)?.full)){
      target.focus({preventScroll:true});
      if(button&&anchor.top>=0&&anchor.top<innerHeight)scrollBy(0,target.getBoundingClientRect().top-anchor.top);
      target.scrollIntoView({block:"nearest"});
    }else if(!fromChat&&button&&button===anchor.retained){
      const delta=button.getBoundingClientRect().top-anchor.top;
      if(Math.abs(delta)>1)scrollBy({top:delta,behavior:"instant"});
    }
    return;
  }
  if(view!=="team")return;
  if(anchor.section.id==="filters"){
    const rows=[...anchor.section.children];
    (rows.find(b=>b.dataset.group===anchor.group)||rows.find(b=>b.dataset.group===filter)||$("find")).focus({preventScroll:true});
    return;
  }
  const target=memberControl(anchor)||$("find"),parked=!fromChat&&anchor.parkedTask;
  if(parked&&![parked.control,document.body,target].includes(document.activeElement))return;
  target.focus({preventScroll:true});
  if(parked&&document.activeElement===target&&target.dataset.taskKey===anchor.task&&owner()&&hasRail()&&
     parked.scope===directoryReaderScope()){
    if(!parked.reading.some(reading=>restoreDirectoryReading(target,reading,true))){
      const top=Math.min(parked.scroll,Math.max(0,document.scrollingElement.scrollHeight-innerHeight));
      if(scrollY!==top)scrollTo({top,behavior:"instant"});
    }
  }
  // The viewport can shrink while a conversation is open. Reveal the
  // returning member once. Passive roster updates only follow a visible task.
  if((fromChat||anchor.task&&anchor.taskVisible)&&document.activeElement===target&&!elementPlacement(target)?.full)
    target.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
}
// Passive Team directory reads may reposition a visible selection but
// must not reclaim focus or scroll from a reader who moved elsewhere.
function directoryFocusVisible(control){
  const r=control.getBoundingClientRect(),strip=control.closest("#filters");
  const bounds=strip?.getBoundingClientRect();
  return r.height>0&&r.width>0&&r.top>=0&&r.bottom<=innerHeight&&
    r.left>=Math.max(0,bounds?.left??0)&&r.right<=Math.min(innerWidth,bounds?.right??innerWidth);
}
function directoryReaderControl(){
  if(view!=="team"||$("directory").hidden||$("detail").open)return null;
  const focused=document.activeElement;
  return focused.matches("#filters > [data-group],#directory-clear,#people button.person[data-member]")?focused:null;
}
let directoryReaders;
const directoryMotion=new WeakSet(),directoryReading=new WeakMap();
// Equal visible member controls can remain mounted during a read. A real
// blur still ends that exact visit and its fractional landmark.
$("people").addEventListener("focusout",e=>directoryReading.delete(e.target));
// A parked viewer reading a different card owns the visible card, not the
// numeric page offset. Keep its original top through native pixel rounding
// only while the same focus, scope, viewport and actual offset survive.
function directoryReaderScope(){return JSON.stringify([filter,$("find").value,onlyWorking,rosterMode,innerWidth,innerHeight]);}
function directoryReadingMarker(focused,all=false){
  const scope=directoryReaderScope();
  const prior=directoryReading.get(focused);
  const rows=[...$("people").querySelectorAll("button.person[data-member]")];
  const visible=row=>{
    const r=row.getBoundingClientRect();
    return directoryFocusVisible(row)&&row.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  };
  const retained=prior&&prior.scope===scope&&prior.scroll===scrollY&&rows.find(row=>row.dataset.member===prior.id&&row.textContent===prior.label&&visible(row));
  if(all){
    const candidates=rows.filter(row=>row!==focused&&visible(row)&&rows.filter(other=>other.dataset.member===row.dataset.member).length===1);
    return [...(retained&&candidates.includes(retained)?[retained]:[]),...candidates.filter(row=>row!==retained)].map(marker=>({
      id:marker.dataset.member,label:marker.textContent,scope,top:marker===retained?prior.top:marker.getBoundingClientRect().top}));
  }
  const marker=retained||rows.find(row=>row!==focused&&visible(row));
  if(!marker||rows.filter(row=>row.dataset.member===marker.dataset.member).length!==1){directoryReading.delete(focused);return;}
  return {id:marker.dataset.member,label:marker.textContent,scope,top:retained?prior.top:marker.getBoundingClientRect().top};
}
function restoreDirectoryReading(target,reading,ownerTask=false){
  directoryReading.delete(target);
  if((ownerTask?!(owner()&&hasRail()&&target.matches("#people .task-jump[data-task-key]")):owner()||hasRail())||
     document.activeElement!==target||reading.scope!==directoryReaderScope())return;
  const matches=[...$("people").querySelectorAll("button.person[data-member]")].filter(row=>row.dataset.member===reading.id);
  if(matches.length!==1||matches[0].textContent!==reading.label)return;
  const marker=matches[0],ideal=scrollY+marker.getBoundingClientRect().top-reading.top;
  const max=document.scrollingElement.scrollHeight-innerHeight;
  if(ideal<0||ideal>max)return;
  if(Math.abs(ideal-scrollY)>.5)scrollTo({top:Math.round(ideal),behavior:"instant"});
  if(Math.abs(marker.getBoundingClientRect().top-reading.top)<=1){
    directoryReading.set(target,{...reading,scroll:scrollY});return true;
  }
}
function watchDirectoryReaders(){
  const filters=$("filters");
  const filterLimit=()=>Math.max(0,filters.scrollWidth-filters.clientWidth);
  return [
    watchReaderScroll({events:document,scrollEvents:window,focused:directoryReaderControl,
      position:()=>scrollY,limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight),
      sampled:()=>{const row=directoryReaderControl(),reading=directoryReading.get(row);if(reading&&reading.scroll!==scrollY)directoryReading.delete(row);}}),
    watchReaderScroll({events:document,scrollEvents:filters,focused:()=>{
      const focused=directoryReaderControl();return filters.contains(focused)?focused:null;
    },position:()=>filters.scrollLeft+(getComputedStyle(filters).direction==="rtl"?filterLimit():0),limit:filterLimit,horizontal:true})
  ];
}
function teamDirectoryFocus(){
  if(view!=="team")return;
  directoryReaders??=watchDirectoryReaders();
  if($("directory").hidden)return;
  const focused=document.activeElement;
  const group=focused.closest("#filters")&&focused.dataset.group;
  // All plain directory rows share passive focus recovery; task shortcuts keep their exact return path.
  const id=focused.closest("#people")&&focused.dataset.member;
  const clear=focused===$("directory-clear");
  if(group==null&&!id&&!clear)return;
  const moved=directoryReaders.map(reader=>reader.snapshot()).includes(focused)||directoryMotion.has(focused);
  // A native Tab can leave a viewer member card within fractional-pixel
  // rounding of the viewport edge, while every glyph is still readable.
  // Treat that prior landing as fully visible; keep the strict reveal below.
  const placement=id&&!owner()&&!hasRail()?elementPlacement(focused):null;
  const visible=placement?placement.visible&&placement.full:directoryFocusVisible(focused);
  return {focused,group,id,clear,moved,visible:visible&&!moved,
    reading:!owner()&&!hasRail()&&id&&moved?directoryReadingMarker(focused):null};
}
function restoreTeamDirectoryFocus(anchor){
  if(view!=="team"||$("directory").hidden||$("detail").open)return;
  if(document.activeElement!==document.body&&document.activeElement!==anchor.focused)return;
  const available=el=>el&&!el.disabled&&el.getClientRects().length;
  const same=anchor.clear?$("directory-clear"):anchor.group!=null
    ?[...$("filters").children].find(el=>el.dataset.group===anchor.group)
    :[...$("people").querySelectorAll("[data-member]")].find(el=>el.dataset.member===anchor.id);
  const fallback=anchor.group!=null?$("filters").querySelector('select,[data-group=""]'):$("find");
  const target=available(same)?same:available(fallback)?fallback:$("find");
  if(!available(target))return;
  const rawParked=anchor.focused===parkedFilter&&target===same;
  if(document.activeElement!==target)target.focus({preventScroll:true});
  if(rawParked&&document.activeElement===target)parkedFilter=target;
  // A passive redraw of the same filter is not a new reader choice. Only
  // the exact surviving control inherits confirmed motion until native blur.
  if(anchor.moved&&target===same&&target!==anchor.focused&&document.activeElement===target){
    directoryMotion.add(target);
    target.addEventListener("blur",()=>{directoryMotion.delete(target);directoryReading.delete(target);},{once:true});
  }
  if(anchor.reading&&target===same)restoreDirectoryReading(target,anchor.reading);
  if(anchor.visible&&!directoryFocusVisible(target)){
    target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    const b=target.getBoundingClientRect(),delta=b.top<0?Math.floor(b.top):b.bottom>innerHeight?Math.ceil(b.bottom-innerHeight):0;
    if(delta&&Math.abs(delta)<=1)scrollBy({top:delta,behavior:"instant"});
  }
}
// Unlike a profile's explicit return, a passive Work refresh should never
// reveal a deliberately clipped or offscreen selection. The visible record
// being read is independent of keyboard focus.
function sharedViewerVisible(row){
  const r=row.getBoundingClientRect();return r.width>0&&r.height>0&&r.top>=0&&r.bottom<=innerHeight&&r.left>=0&&r.right<=innerWidth;
}
function sharedViewerIdentity(section,row){return {section,key:row.dataset.sharedRow,member:row.dataset.member};}
function sharedViewerMatches({section,key,member}){
  return [...section.querySelectorAll("[data-shared-row]")].filter(row=>row.dataset.sharedRow===key&&row.dataset.member===member);
}
function sharedViewerMarker(section,exclude){
  // Prefer a visible record in the reader's current section, then the
  // adjacent public list. Require an actual hit and an unambiguous key.
  for(const list of [section,$(section.id==="jobs"?"timeline":"jobs")])for(const row of list.querySelectorAll("[data-shared-row]")){
    if(row===exclude)continue;
    const r=row.getBoundingClientRect(),top=Math.max(0,r.top),bottom=Math.min(innerHeight,r.bottom),left=Math.max(0,r.left),right=Math.min(innerWidth,r.right);
    if(top>=bottom||left>=right||!row.contains(document.elementFromPoint((left+right)/2,(top+bottom)/2)))continue;
    const key=sharedViewerIdentity(list,row);
    if(sharedViewerMatches(key).length===1)return {...key,top:r.top};
  }
}
function sharedReaderControl(){
  if(view!=="activity"||$("detail").open||$("shared-activity").hidden)return null;
  const focused=document.activeElement;
  return focused.closest("#timeline,#jobs")&&focused.matches("button[data-shared-row][data-member]")?focused:null;
}
function sharingLauncher(){
  const focused=document.activeElement;
  return owner()&&(view==="team"||view==="activity")&&
    (focused?.matches("#work-paused a,#workspace-goal-link")||
      view==="team"&&focused?.id==="setup-coordinator")?focused:null;
}
// While an ordinary read is pending, deliberate reader scrolling releases
// automatic reveal for the actual focused row, even if it is still visible.
// A newer focus choice or a later read does not inherit that gesture.
function watchSharedScroll(){
  const owned=owner();
  if(owned?view!=="team"&&view!=="activity":view!=="activity"||$("shared-activity").hidden)return;
  return watchReaderScroll({events:document,scrollEvents:window,focused:owned?()=>sharingLauncher()||sharedReaderControl():sharedReaderControl,
    position:()=>scrollY,limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight)});
}
function sharedReaderFocus(scrollFocus){
  const focused=sharedReaderControl();if(!focused)return;
  const section=focused.closest("#timeline,#jobs"),scrolled=focused===scrollFocus;
  const reveal=sharedViewerVisible(focused)&&!scrolled;
  // Keep the owner’s existing stationary visible-row anchor. A parked
  // owner reader needs the same independent visible marker as a viewer.
  if(owner()&&reveal)return null;
  return {...sharedViewerIdentity(section,focused),focused,reveal,marker:!reveal?sharedViewerMarker(section,scrolled?focused:null):null};
}
function restoreSharedReaderFocus(anchor){
  if(view!=="activity"||$("detail").open||$("shared-activity").hidden)return;
  if(document.activeElement!==document.body&&document.activeElement!==anchor.focused)return;
  const rows=sharedViewerMatches(anchor),current=rows.length===1&&rows[0].matches("button")?rows[0]:null;
  const target=current||anchor.section.parentElement.querySelector("h2");
  if(!target?.getClientRects().length)return;
  if(document.activeElement!==target)target.focus({preventScroll:true});
  if(document.activeElement!==target)return;
  if(anchor.reveal&&!sharedViewerVisible(target)){
    target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    const r=target.getBoundingClientRect(),delta=r.top<0?Math.floor(r.top):r.bottom>innerHeight?Math.ceil(r.bottom-innerHeight):0;
    if(delta&&Math.abs(delta)<=1)scrollBy({top:delta,behavior:"instant"});
  }else if(!anchor.reveal&&anchor.marker){
    const matches=sharedViewerMatches(anchor.marker);
    if(matches.length===1){
      const delta=matches[0].getBoundingClientRect().top-anchor.marker.top;
      if(Math.abs(delta)>1)scrollBy({top:delta,behavior:"instant"});
    }
  }
}
function renderWorkingCount(replaceCaption=workspaceCaptionWriter()){
  const members=state?.members||[],activeMembers=members.filter(workingNow);
  // The public roster omits private activity. Missing signals cannot establish a zero.
  const unavailable=$("alert").dataset.offline||!owner()&&!activeMembers.length;
  const value=unavailable?"–":String(activeMembers.length);
  replaceCaption("working",value,true);
  // The roster distinguishes Studio-observed activity from self-reports.
  const reported=activeMembers.filter(p=>!p.working).length;
  // The total includes independent self-reports, not just observations.
  // Keep that distinction visible for touch readers, not only in a tooltip.
  const caption=unavailable?"Activity unavailable":!reported?"Active now":
    reported===activeMembers.length?"Reported working":"Active or reported working";
  replaceCaption("working-label",caption);
  const counts=["idle","waiting","paused","unknown"].map(kind=>
    members.filter(p=>!p.working&&reportedActivity(p)===kind).length+" "+kind);
  const summary=unavailable?caption:members.some(p=>p.independent||p.activity_status)?activeMembers.length-reported+" observed · "+reported+
    " reported working · "+counts.join(" · "):"Studio-observed activity";
  if($("working").title!==summary)$("working").title=summary;
  if($("working").ariaLabel!==summary)$("working").ariaLabel=summary;
  return {activeMembers,reported};
}
function workspaceCaptionWriter(){
  // Visible fields can change in an accepted workspace snapshot. Preserve
  // unchanged selected text, not a partial passage after an activity change.
  let sampled=false,selection;
  return (id,value,atomic=false)=>{
    const field=$(id),current=field.firstChild;
    if(field.textContent===value)return;
    if(!current||current.nodeType!==Node.TEXT_NODE||current.nextSibling){text(id,value);return;}
    if(!sampled){sampled=true;selection=document.getSelection();}
    spliceSelectedText(current,value,selection,atomic);
  };
}
function render(scrollFocus=null,updatedAt="",directoryFocus=teamDirectoryFocus()){
  const sharedFocus=sharedReaderFocus(scrollFocus),active=memberFocus();
  if(updatedAt)text("sync","Updated "+updatedAt);
  const onboarding=owner()&&state.founder_pending===true;
  const replaceCaption=workspaceCaptionWriter();
  replaceCaption("members",String(roster.size),true);
  const outside=state.members.some(p=>p.independent);
  const pause=$("work-paused"),compact=view==="activity";
  // A saved goal can appear or disappear while Settings has keyboard
  // focus. Capture the link before hiding or moving its parent.
  const pauseLink=pause.querySelector("a"),goalLink=$("workspace-goal-link");
  const sharingFocus=sharingLauncher();
  const keepPause=sharingFocus===pauseLink,keepWelcome=sharingFocus===$("setup-coordinator");
  const revealSharing=sharingFocus&&sharingFocus!==scrollFocus&&elementPlacement(sharingFocus)?.full;
  const enabled=!!operatingRoster();
  teamLayout(enabled);
  const savedGoal=owner()&&!onboarding&&(outside||enabled)&&(view==="team"||compact)&&typeof state.shared_work?.goal==="string"
    ?state.shared_work.goal:"";
  $("workspace-goal").hidden=!savedGoal;
  $("workspace-goal-link").hidden=sharedPaused();
  if(enabled){
    const team=view==="team",label=team?"View shared goal in Settings":"View goal in Settings";
    text("workspace-goal-link",team?"Shared goal":"View goal");
    if(goalLink.ariaLabel!==label)goalLink.ariaLabel=label;
  }
  if($("workspace-goal-text").textContent!==savedGoal)text("workspace-goal-text",savedGoal);
  if(enabled&&view==="team"&&savedGoal)$("workspace-goal-link").title=savedGoal;
  else $("workspace-goal-link").removeAttribute("title");
  pause.hidden=!outside||onboarding||!sharedPaused()||!(view==="team"||compact);
  const nextToGoal=enabled&&view==="team"&&savedGoal;
  const noticeHost=compact?$("sync").parentNode:nextToGoal?$("workspace-goal"):$("workspace");
  const movePause=!pause.hidden&&pause.parentNode!==noticeHost;
  // Keep the full explanation and the current visible link cue in its name.
  const pauseCue=movePause?(compact||nextToGoal?"Shared work paused · Settings":"Settings"):pauseLink.textContent;
  const pauseContext="Shared work is paused. Agents can still exchange messages. Review shared work in Settings.";
  const pauseName=pauseCue==="Settings"?pauseContext:pauseCue+". "+pauseContext;
  if(!pause.hidden&&pauseLink.ariaLabel!==pauseName)pauseLink.ariaLabel=pauseName;
  if(movePause){
    if(compact)$("sync").after(pause);
    else if(nextToGoal)noticeHost.prepend(pause);
    else $("team").before(pause);
    pauseLink.textContent=pauseCue;
    if(keepPause&&document.activeElement===document.body&&pauseLink.getClientRects().length)
      pauseLink.focus({preventScroll:true});
  }
  if(!keepWelcome)restoreRetiredLauncher(sharingFocus,keepPause?goalLink:pauseLink,revealSharing);
  const {activeMembers,reported}=renderWorkingCount(replaceCaption);
  $("team-threads").hidden=!historyAllowed()||hasRail();
  $("rail-history").hidden=!historyAllowed();
  $("new-group").hidden=hasRail();
  if(!historyAllowed())closeHistory(false);
  portraits.update();
  $("welcome").hidden=!onboarding;
  $("directory").hidden=onboarding;
  $("remote-chat").hidden=$("team-chat").hidden=onboarding||!owner()||!coordinatorId();
  const first=roster.get(coordinatorId());
  $("team-sharing").hidden=!first?.independent;
  const leader=memberDisplayName(first?.name||"coordinator"),ask=$("ask-aster");
  if(enabled){
    if(!ask.firstElementChild||ask.textContent!=="Message "+leader){
      const label=node("span");
      label.append(node("span","team-unit","Message "),leader);
      ask.replaceChildren(pathIcon("M7 18l-4 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4v7a4 4 0 0 1-4 4H7ZM8 10.5h.1m3.9 0h.1m3.9 0h.1"),label);
    }
    ask.title=ask.ariaLabel="Message "+rosterContact(first||{name:leader},true);
  }else{
    ask.removeAttribute("aria-label");ask.removeAttribute("title");
    text("ask-aster","Message "+leader);
  }
  text("remote-chat","Chat with "+leader);
  if(enabled&&view==="team")teamSummary(activeMembers,reported);
  // A recovered activity filter can have the same unknown member states
  // as an outage, but the empty result and count are now meaningful.
  const teamProjection=view==="team"?JSON.stringify([hasRail(),session?.team_board===true,first?.id,
    onlyWorking&&!!$("alert").dataset.offline,plannedDepartments(),state.members.map(cardState)]):null;
  const teamChanged=view==="team"&&teamProjection!==teamRendered;
  if(teamChanged){
    departmentControls();
    directory(true);
    teamRendered=teamProjection;
  }
  if(view==="activity"){
    workSections();
    const sharedReadingRepairs=new Map();
    const timeline=sharedRows("timeline",state.activity.map(e=>["event:"+(e.id??JSON.stringify([e.member_id,e.kind,e.at])),
      roster.get(e.member_id),labels[e.kind]||"Activity",e.at]),"Shared updates will appear here as the team works.",sharedReadingRepairs);
    let jobsChanged=false;
    if(!$("shared-projects").hidden){
      // Case and project IDs are allocated independently; never confuse them
      // when a poll changes their ordering or lead.
      const work=[...state.projects.map(j=>["project",j]),...state.cases.map(j=>["case",j])]
        .sort(([,a],[,b])=>b.updated_at-a.updated_at);
      jobsChanged=sharedRows("jobs",work.map(([kind,j])=>[kind+":"+(j.id??j.title),roster.get(j.lead_id),
        j.title+" · "+j.status.replaceAll("_"," "),j.updated_at]),"No shared projects or cases yet.",sharedReadingRepairs);
    }else{
      // Detailed owners already see their projects in the briefing.
      $("jobs").replaceChildren();sharedRowsRendered.delete("jobs");
    }
    settleSharedReading(sharedReadingRepairs);
    if(!sharedFocus&&active?.row&&active.section.id==="jobs"&&jobsChanged)restoreMemberFocus(active);
    if(sharedFocus&&(timeline||jobsChanged))restoreSharedReaderFocus(sharedFocus);
    else if(!sharedFocus&&active?.row&&active.section.id==="timeline"&&timeline)restoreMemberFocus(active);
    sharedReadingRepairs.forEach(repair=>repair?.());
  }
  if(teamChanged){
    if(directoryFocus)restoreTeamDirectoryFocus(directoryFocus);
    else restoreMemberFocus(active);
  }
  // The first coordinator may join in another client. The current goal
  // launcher is only available after the welcome and roster have changed.
  if(keepWelcome)restoreRetiredLauncher(sharingFocus,$("team-sharing"),revealSharing);
}
function waitForSettings(failed=false){
  config=null;
  delete $("settings").dataset.ready;
  const prior=owner()&&Date.now()>=expires()?confirmationWarning(true):null;
  if($("resources").open)pool.update(prior);
  hosting.hideInvitation();
  drawConnections();
  const heartbeat=failed?"Studio service status unavailable. Reconnecting…":"Checking Studio service…";
  if($("heartbeat").textContent!==heartbeat)text("heartbeat",heartbeat);
  $("worker-warning").hidden=true;
  $("media-usage").hidden=true;text("media-usage","");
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
  const help=" Review Meet in Manage work & team.";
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
function drawConnections(next){
  for(const [id,copy] of [
    ["invitation-health",next?invitationStatus(next.invitation_check):"Invitation status unavailable."],
    ["calendar-health",next?meetHealth(next.calendar?.state,next.calendar?.seen):"Meet connector status unavailable."]
  ])if($(id).textContent!==copy)text(id,copy);
}
function drawSettings(next){
  config=next;
  $("settings").dataset.ready="true";
  $("hosting").hidden=false;
  if(openSharing&&clearSharing()){
    $("hosting").open=true;
    $("sharing-title").focus({preventScroll:true});
    $("sharing-title").scrollIntoView({block:"start"});
  }
  const reauth=$("reauth"),renewed=session.fresh_until*1000>Date.now(),confirmation=reauth.querySelector("a");
  const retiring=renewed&&!reauth.hidden&&document.activeElement===confirmation;
  const reveal=retiring&&elementPlacement(confirmation)?.full;
  const prior=confirmationWarning(!renewed);
  // Renewal in another client can retire the focused confirmation link.
  // Hand off to the next neutral Settings heading without following a parked reader.
  if(retiring){
    const heading=$("collaboration").querySelector("h2");
    heading.tabIndex=-1;
    restoreRetiredLauncher(confirmation,heading,reveal);
  }
  $("remote-chat").hidden=!!next.founder_pending||!coordinatorId();
  drawConnections(next);
  const offline=next.worker_online===false;
  const heartbeat=(offline?"Studio service offline":"Studio service online")+" · "+
    (next.last_seen?"Last heartbeat "+elapsed(next.last_seen).toLowerCase():"No heartbeat yet");
  if($("heartbeat").textContent!==heartbeat)text("heartbeat",heartbeat);
  $("worker-warning").hidden=!offline;
  const warning="Check the Studio service and its database connection. Independent agents can continue working locally.";
  if(offline&&$("worker-warning").textContent!==warning)text("worker-warning",warning);
  $("media-usage").hidden=!next.media?.bytes;
  if(next.media){
    const usage="Chat attachments · "+(next.media.bytes/1048576).toFixed(1)+" of "+next.media.limit/1048576+" MiB";
    if($("media-usage").textContent!==usage)text("media-usage",usage);
  }
  hosting.update();
  if($("resources").open)pool.update(prior);
}

let thread=null, audience=null, briefing=null, maxWork=6, maxChats=6, chatKind="";
let chatPage=1,filterRemote=false,revealChats=false;
let projectPage=1,projectRevealFocus;
function clearProjectRevealFocus(){
  projectRevealFocus?.abort();projectRevealFocus=null;
}
$("team-threads").onclick=openHistory;
// Display-only consumers can use the readable label directly. Contact and
// mention bindings still compare the original member name.
function memberCaption(id){return memberDisplayName(memberName(id));}
function memberName(id){
  return roster.get(id)?.name||briefing?.retired.find(p=>p.id===id)?.name||
    (waitingRoster?.list.group.members.includes(id)?"Loading name…":"Former member");
}
let openingHistory,historyPager;
function clearHistoryPager(){historyPager?.reader?.close();historyPager=null;}
// A later deliberate focus on the temporary status does not inherit the
// launcher's reveal entitlement. Repair only an exact focused retiring node.
function retiringHistoryFocus(pager){
  const active=document.activeElement;
  return pager?.current()&&pager.loading.contains(active)?active:null;
}
function retireHistoryFocus(pager,prior,target){
  if(!prior||prior.isConnected||!pager.current()||document.activeElement!==document.body||
     !target.getClientRects().length||target.disabled)return false;
  target.focus({preventScroll:true});
  return document.activeElement===target;
}
function parkHistoryPage(preferred,origin,loading,current,mount,finish){
  clearHistoryPager();
  const reader=origin&&ownedReader(origin,{port:$("chat"),current});
  mount();
  const lock=()=>{finish?.();if(!reader&&document.activeElement===preferred)preferred.blur();$("pages").inert=true;};
  if(reader)reader.park(loading.firstChild,lock);else lock();
  if(preferred)historyPager={preferred,reader,current,loading};
}
function resetThread(){
  clearChatCopy();
  clearChatLinkWarning();
  clearHistoryPager();
  stalePreview=null;
  delete $("reports").dataset.pairSource;
  draftTouched=false;
  apps?.leave();
  openingHistory?.abort();
  openingHistory=null;
  delivery=null;
  tools.reset(!!selected&&$("detail").open);
  profileAssignment(null);
  profileStale(false);
  guidance.reset();inspection.reset();portraits.show(null);
  // Release the local previews before revoking the previous member's
  // preview mode. Otherwise teardown redraws an image during pagehide.
  chat.reset();
  clearSchedule();
  clearTimeout(meetReadTimer);
  meetRead=null;
  setFormer(false);
  drawMeet();
  channelPress=null;
  $("group-status").hidden=true;$("group-status").replaceChildren();
  inboxTarget=null;pageTrail=[];inbox.release();
  stopWatching();
  waitingRoster=null;
  voice.select(null);
  thread=null;audience=null;
  $("audience").hidden=true;$("send").hidden=false;
  text("chat-label","Private messages");text("chat-badge","Owner only");
}
function clearBriefing(){
  resetThread();briefing=null;returningWork=undefined;
  maxWork=maxChats=6;chatPage=1;filterRemote=revealChats=false;
  projectPage=1;clearProjectRevealFocus();
  $("initiatives").removeAttribute("aria-busy");
  decisionWait(null);
  $("initiatives").replaceChildren();$("conversations").replaceChildren();
  $("description").textContent=$("person").textContent="";
}
function threadTitle(row){
  return row.title||row.thread.split(":").slice(1).map(memberName).join(" & ");
}
function loadingMessages(){
  return showProgress(node("div","chat-loading"),"Loading messages…","Still loading messages…",{announce:false});
}
function focusMessages(){
  const log=$("messages");
  log.tabIndex=-1;log.focus({preventScroll:true});
}
function chatUnavailable(){
  const log=$("messages"),loading=log.querySelector(".chat-loading");
  if(!loading||loading.querySelector(".read-retry"))return;
  const pager=historyPager?.loading===loading&&historyPager.current()?historyPager:null;
  const retiring=retiringHistoryFocus(pager);
  pager?.reader?.beforeApply();
  const line=node("div","read-retry"),retry=node("button","","Retry");
  retry.type="button";
  retry.onclick=e=>{
    if(!log.contains(retry)||pager&&!pager.current())return;
    const next=loadingMessages();
    if(pager)parkHistoryPage(pager.preferred,e.detail===0?retry:null,next,pager.current,()=>loading.before(next),()=>loading.remove());
    else{
      // Activating Retry resumes the original link even in browsers where
      // tapping a button leaves focus elsewhere. A later focus or edit wins.
      if(inboxTarget?.thread===conversation()){
        focusMessages();
        inboxTarget={...inboxTarget,keepFocus:false};
      }else if(document.activeElement===retry)focusMessages();
      loading.replaceWith(next);
    }
    requestHistory();
  };
  line.append("Couldn’t load messages.",retry);
  loading.replaceChildren(line);
  refreshChannelActions();
  if(inboxTarget&&!inboxTarget.keepFocus&&document.activeElement===log)retry.focus({preventScroll:true});
  if(pager){
    pager.reader?.handoff(retry);pager.reader?.close();
    // A newer focus on the retiring status gets a nonrevealing Retry, not
    // renewed ownership of the original navigation on passive recovery.
    const retired=retireHistoryFocus(pager,retiring,retry);
    // A later authorized poll may recover without pressing Retry. Track
    // an originally owned keyboard stop without replacing or disabling it.
    pager.reader=retired?null:ownedReader(retry,{port:$("chat"),current:pager.current});
    pager.reader?.park(retry,()=>retry.removeAttribute("tabindex"));
  }
}
function openConversation(fresh=false){
  if(!$("detail").open){
    if(taskDialog.open){
      teamReader.suspend();taskDialog.close();
      $("detail").dataset.teamTask="";
    }
    const source=document.activeElement?.closest("#conversations [data-thread]");
    returnMemberFocus=teamTask?null:source?{thread:source.dataset.thread}:memberFocus();
    board.cancel();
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
  refreshChannelActions();
  // A DM draft also needs a fresh roster on Back to latest and Retry.
  if(!thread&&plainDrafts.has(conversation())&&!draftTouched)return refresh();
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
function showConversation(row,fresh=false,cursor=null,privateIdentity=""){
  returnHistory=null;
  const [kind,id]=row.thread.split(":");
  // A pending People return belongs to this exact channel visit, not to
  // another conversation chosen while its initial reader was still pending.
  if(returnChannel!==row.thread)returnChannel=null;
  if(row.people&&kind==="group")returnChannel=row.thread;
  if(kind==="dm"&&roster.has(id)){inspect(id,cursor);return;}
  resetThread();thread=row.thread;selected=thread;version++;
  messageCursor=cursor;pendingPost=null;
  chat.begin({title:kind==="group"?row.title||"":threadTitle(row),sub:kind==="group"?"Channel":kind==="pair"?"Between agents · Read only":"Direct conversation · Read only",groupId:kind==="group"?id:null,person:kind==="group",
    channel:kind==="group"&&session.channel_previews===true,identity:kind==="group"?row.identity:"",
    privateMarker:kind==="group"?null:{thread:row.thread,identity:privateIdentity||row.identity||""}});
  tools.begin();
  text("description","Loading conversation…");
  text("chat-label","Messages");text("chat-badge",kind==="group"?"Channel":"Read only");
  $("draft").value="";$("reports").replaceChildren();$("messages").replaceChildren();$("recent").replaceChildren();
  text("receipt","");
  $("pages").hidden=$("send").hidden=true;$("chat").hidden=false;
  openConversation(fresh);
}
const groupReceipts={restore:"Back in Channels.",archive:"Archived. Restore it anytime.",
  done:"Concluded.",vote:"Your agreement was recorded."};
const savingChannel={restore_group:"Restoring channel…",archive_group:"Archiving channel…",conclude_group:"Saving agreement…"};
const unconfirmedChannel={restore_group:"Channel still archived.",archive_group:"Channel still open.",conclude_group:"Agreement unconfirmed."};
// Profile and the thread share a checkpoint. After a write both must
// wait for a channel read that started after the request finished.
function channelActionState(group){
  const room="group:"+group.id,attempt=channelChanges.get(room);
  const unconfirmed=attempt&&attempt.phase!=="ready";
  // A thread can invalidate the channel's checkpoint, never authorize a
  // replacement. Check the channel before offering a new write or retry.
  const changed=!unconfirmed&&(nativeChannels.get(room)||stalePreview?.room===room&&stalePreview);
  if(!unconfirmed&&!changed&&(!group.status?.archived||!group.status.checkpoint))return null;
  // A thread and its parent can be on different pages. openPage clears the
  // parent cursor before the server has confirmed the new page.
  const loading=$("messages").querySelector(".chat-loading");
  const stale=!loading&&attempt?.phase==="stale";
  const failed=loading?!!loading.querySelector(".read-retry"):attempt?.phase==="offline";
  const checking=!!loading||attempt?.phase==="rechecking"||
    !!messageCursor&&(attempt?.phase==="posting"||attempt?.phase==="checking");
  if(changed||messageCursor||checking||failed||stale)return {check:true,disabled:checking&&!failed,
    message:stale?"Awaiting update.":failed?"Couldn’t load channel messages.":checking?"Checking channel…":
      changed?.uncertain?"Channel changed.":"Channel archived.",
    run:()=>{
      if(changed||loading||messageCursor&&!unconfirmed)return openPage(null);
      // Check an outstanding change in place. The reader may have
      // paged back while the request was underway.
      attempt.after=chatSequence;attempt.phase="rechecking";
      requestHistory();
    }};
  if(unconfirmed)return {check:false,disabled:true,
    message:attempt.phase==="posting"?savingChannel[attempt.body.action]:"Checking channel…"};
  const message=attempt?.body.action==="restore_group"?attempt.error:"Channel archived.";
  return {check:false,disabled:false,message,run:()=>changeGroupStatus(group,"restore_group")};
}
// Agreement and archive use the same channel checkpoint as Restore.
// Keep Check latest usable while all writes based on that page wait.
function channelActionReady(action,state){
  return state?!state.disabled&&!state.check:action!=="restore_group";
}
function syncChannelActions(){
  $("group-status").querySelector(".buttons")?.sync();
}
function refreshChannelActions(){
  keepChannelActionVisible();
  syncChannelActions();
  tools.historyChanged();
}
function disablePost(disabled){
  const button=$("post");
  if(disabled&&document.activeElement===button)focusMessages();
  button.disabled=disabled;
}
function setChannelPost(allowed){
  disablePost(busy||!allowed);
  // A hidden composer keeps its draft, never an open choice from the old page.
  if($("send").hidden)chat.closePickers();
  // A later read can reopen the composer, but only an explicit send may
  // resume uploads. Keep the request intact for any receipt already due.
  if(!allowed&&pendingPost)pendingPost.interrupted=true;
}
function retireChannelPage(){
  // A roster update can finish a deferred draw without reading the channel.
  // A refusal invalidates that page too, even with a restore still in flight.
  waitingRoster=null;
  stopWatching();
  // Focus may have moved since Check was pressed. Park only the control
  // being retired, in its own reader, without scrolling or repeating a write.
  const box=$("group-status"),log=$("messages"),loading=log.querySelector(".chat-loading");
  const active=document.activeElement;
  if(box.contains(active)||active?.closest("#side-discussion .discussion-list,#discussion-send"))focusChannelDetails();
  else if(active?.closest("#send,#pages,#manage-group,#audience")||!loading&&log.contains(active))focusMessages();
  box.hidden=true;box.replaceChildren();
  $("manage-group").hidden=true;
  text("description","Unavailable");
  text("sector","");
  $("send").hidden=$("pages").hidden=$("audience").hidden=true;
  setChannelPost(false);
  // Preserve an existing pager's keyboard handoff to Retry.
  if(!loading){
    chat.page();log.replaceChildren(loadingMessages());
  }
  tools.historyUnavailable(()=>{
    const failed=!!$("messages").querySelector(".read-retry");
    return {check:true,disabled:busy||!failed,message:busy||!failed?"Checking…":"Can’t load",run:()=>openPage(null)};
  });
}
function channelNotice(group,state){
  const attempt=channelChanges.get("group:"+group.id);
  if(stalePreview?.room==="group:"+group.id&&state?.check&&(!attempt||attempt.phase==="ready"))return "Channel changed.";
  if(!attempt)return "";
  const restore=attempt.body.action==="restore_group";
  if(attempt.phase==="posting")return restore?"Restoring…":"Saving…";
  if(state?.disabled)return "Checking…";
  if(state?.check)return attempt.phase==="stale"?state.message:"Check failed.";
  return restore&&attempt.uncertain?"Still archived.":attempt.error;
}
function consistentStatus(room,status){
  if(!nativeChannels.has(room)&&status?.restore_required!==true)return true;
  return typeof status?.archived==="boolean"&&status.restore_required===status.archived;
}
function channelRestricted(group){
  // Archive can remove invited people. Keep drafts local until the read
  // confirms the channel and audience. A vote alone never closes posting.
  const attempt=channelChanges.get(thread);
  return group?.status?.restore_required===true||!!nativeChannels.get(thread)||
    attempt?.body.action==="archive_group"&&attempt.phase!=="ready";
}
// A thread can learn about an archive before the channel poll. Apply
// its restriction immediately, without adopting the thread's recipients.
function acceptThreadStatus(group,status){
  if(thread!=="group:"+group.id||selected!==thread)return false;
  const valid=consistentStatus(thread,status)&&
    (group.status?.restore_required!==false||typeof status?.restore_required==="boolean");
  if(group.status?.restore_required===true){
    const uncertain=!valid||!status?.restore_required;
    if(group.status.archived&&(uncertain||status.checkpoint!==group.status.checkpoint)){
      nativeChannels.set(thread,{after:chatSequence,revision:group.revision,status:group.status,uncertain});
      refreshChannelActions();
    }
    return valid;
  }
  if(!valid)return false;
  if(status?.restore_required!==true){
    if(group.status?.checkpoint&&status?.checkpoint!==group.status.checkpoint){
      stalePreview={room:thread,after:chatSequence,uncertain:true};
      keepChannelActionVisible();
      syncChannelActions();
    }
    return true;
  }
  nativeChannels.set(thread,{after:chatSequence,revision:group.revision,status});
  group.status=status;
  // The channel header and Profile must agree with the thread even when
  // a draft is awaiting member review. Leave that review and its focus alone.
  if(!waitingRoster){
    keepChannelActionVisible();
    groupStatus(group);
  }
  refreshChannelActions();
  setChannelPost(false);
  apps?.check();
  return true;
}
function acceptChannelRead(room,seq,group){
  if(group&&stalePreview?.room===room&&seq>stalePreview.after)stalePreview=null;
  const archive=nativeChannels.get(room);
  // A read already in flight can still carry the selected page, but
  // it cannot reopen either composer or replace a newer checkpoint.
  if(group&&archive&&seq<=archive.after)
    group.status=group.revision===archive.revision?archive.status:{...group.status,restore_required:true};
  else if(group&&(archive||group.status?.restore_required))nativeChannels.set(room,null);
  const attempt=channelChanges.get(room);
  if(!attempt)return true;
  // A poll can see a commit while its acknowledgement is still in flight.
  // Don't let that page enable Reply ahead of the confirming read. Refusals
  // still retire both histories as soon as they arrive.
  if(seq<=attempt.after){
    if(!messageCursor||!group)return false;
    // The owner can read earlier posts during Restore. Keep this page's
    // posting restriction for the draft, thread and Apps until confirmed.
    if(attempt.required)group.status={...group.status,restore_required:true};
    return true;
  }
  if(!group){
    attempt.phase="offline";refreshChannelActions();
  }else if(messageCursor&&attempt.phase==="ready"){
    return true;
  }else if(group.status?.checkpoint===attempt.body.checkpoint&&group.revision===attempt.revision&&
           (attempt.body.action==="conclude_group"?group.status.can_agree:
             group.status.archived===(attempt.body.action==="restore_group"))){
    // The same action on the same checkpoint is safe to retry only after
    // a failure. An acknowledged write must never get a second receipt.
    attempt.phase=attempt.error?"ready":"stale";
  }else channelChanges.delete(room);
  return true;
}
function conversationLabel(group){
  const title=authoredDisplayName($("person").textContent);
  const key=$("chat-member-key");
  return [group?channelTitle(group.title,group.id,"#"):title,!key.hidden&&key.textContent].filter(Boolean).join(" · ")||
    (group?"Channel #"+group.id:memberName(selected));
}
function changeGroupStatus(group,action){
  if(busy||retired||!owner()||messageCursor||waitingRoster||selected!=="group:"+group.id)return;
  if(!channelActionReady(action,channelActionState(group)))return;
  if(action==="archive_group"&&(group.members.length||group.people?.length)){
    const channel=conversationLabel(group),people=group.people?.length;
    const effect=people?(people===1?"One person":people+" people")+
      " will lose access. Restoring the channel won’t add them back.":"Past messages are kept.";
    if(!confirm("Archive "+channel+" for everyone?\n"+effect))return;
  }
  const prior=channelChanges.get(selected);
  if(prior&&(prior.revision!==group.revision||prior.body.checkpoint!==group.status.checkpoint))return;
  // A lost response can follow a commit. Retry only by explicit action
  // with the same receipt key and the entire original body, including version.
  const body=prior?.uncertain&&prior.body.action===action?prior.body:
    {action,group_id:group.id,checkpoint:group.status.checkpoint,version:state.version,request_id:crypto.randomUUID()};
  const attempt={body,revision:group.revision,required:group.status.restore_required,
    phase:"posting",after:Infinity};
  channelChanges.set(selected,attempt);
  refreshChannelActions();
  if(action==="archive_group"){setChannelPost(false);apps?.check();}
  return change(async()=>{
    try{
      const result=await api("group",body);
      if(selected==="group:"+group.id&&!chat.hasDraft()&&!tools.hasDraft()&&!pendingPost){
        attempt.receipt=action==="restore_group"?groupReceipts.restore:action==="archive_group"?
          groupReceipts.archive:result.concluded?groupReceipts.done:groupReceipts.vote;
        text("receipt",attempt.receipt);
      }
    }catch(error){
      attempt.uncertain=!error.status||error.status>=500||[408,429].includes(error.status);
      attempt.error=attempt.uncertain?unconfirmedChannel[action]:error.message;
    }finally{
      attempt.after=chatSequence;attempt.phase="checking";refreshChannelActions();
    }
  });
}
function revealChannelAction(target){
  const at=elementPlacement(target);
  // A pressed action can inherit :focus-visible from a keyboard opener.
  // Don't move it under the pointer. Space also sets :active.
  if(!at||at.full||profilePointer&&target.matches(":active"))return;
  // Centering a tall action can leave two partial lines in a short reader.
  const block=at.rect.height>at.clip.bottom-at.clip.top?"start":
    target===$("profile-work")?"center":"nearest";
  target.scrollIntoView({block,inline:"nearest",behavior:"instant"});
  // WebKit can round the last fitting Copy border just outside the pane.
  if(target===$("copy-calendar-tag")&&document.activeElement===target){
    const next=elementPlacement(target);
    if(next&&!next.full){
      const {rect,clip}=next,delta=rect.top<clip.top?rect.top-clip.top:rect.bottom>clip.bottom?rect.bottom-clip.bottom:0;
      if(rect.height<=clip.bottom-clip.top&&delta&&Math.abs(delta)<1)
        channelReader.scrollBy({top:Math.sign(delta),behavior:"instant"});
    }
  }
}
const channelReader=$("person-more"),profileWork=$("profile-work");
function profileAction(){
  const action=document.activeElement;
  return action===profileWork||$("group-status").contains(action)||action?.matches("#person-more summary,#reports button[data-report],#copy-calendar-tag,#calendar-tag")?action:null;
}
// Keep a selected edge through reflow until the reader moves or focus leaves.
let profileEdge=null,profilePointer=false;
function showProfileEdge(){
  channelReader.scrollTop=profileEdge==="End"?channelReader.scrollHeight:0;
}
profileWork.addEventListener("keydown",event=>{
  if(!event.isTrusted||event.defaultPrevented||event.altKey)return;
  if(event.key==="Home"||event.key==="End"){
    event.preventDefault();
    profileEdge=event.key;
    showProfileEdge();
    channelMotion.reset();
  }else if(profileEdge&&!event.ctrlKey&&!event.metaKey&&!event.shiftKey){
    // WebKit can scroll the outer chat when the profile cannot go farther.
    const down=profileEdge==="End";
    if((event.key===(down?"ArrowDown":"ArrowUp")||event.key===(down?"PageDown":"PageUp"))&&
        !channelMotion.focused())event.preventDefault();
  }
});
profileWork.addEventListener("blur",()=>profileEdge=null);
channelReader.addEventListener("pointerdown",()=>{profileEdge=null;profilePointer=true;});
channelReader.addEventListener("keydown",()=>profilePointer=false);
const channelMotion=watchReaderScroll({
  events:channelReader,
  focused:()=>profileAction()||profileButton(),
  position:()=>channelReader.scrollTop,
  limit:()=>Math.max(0,channelReader.scrollHeight-channelReader.clientHeight)
});
// A tapped disclosure can move while it retains focus. Follow a fresh
// keyboard activation when it completes, including on Space release.
channelReader.addEventListener("click",event=>{
  if(event.detail||event.defaultPrevented||!event.target.matches("summary:focus"))return;
  channelMotion.reset();
  revealChannelAction(event.target);
});
// A narrower profile or a new status can move a focused action a whole
// row. Follow keyboard focus until the reader scrolls somewhere else.
function followChannelAction(){
  const action=profileAction();
  if(!action||channelMotion.focused())return;
  if(profileEdge&&action===profileWork)showProfileEdge();
  else if(action.matches(":focus-visible"))revealChannelAction(action);
}
// A fast rotation can clamp the scroll offset in an intermediate layout
// and return to the same dimensions before ResizeObserver runs.
function resizeChannelAction(){
  if(document.activeElement===profileWork)fitProfileWork();
  else if(profileButton())fitProfileControl(true);
  else followChannelAction();
}
window.addEventListener("resize",resizeChannelAction);
// WebKit can report the final scroll clamp only through the visual viewport.
window.visualViewport?.addEventListener("resize",resizeChannelAction);
function profileButton(){
  const button=document.activeElement;
  return button?.matches("#person-more :is(details,.portrait-profile) button,#copy-calendar-tag")?button:null;
}
let profileOffset=null;
function fitProfileControl(resized=false){
  const button=profileButton(),at=elementPlacement(button);
  if(!at)return;
  const side=$("chat-side"),before=channelReader.clientHeight;
  // A wider panel can move the entire button above the fold and clamp
  // the old scroll position. Leave a different reader position alone.
  const follow=at.visible||resized&&profileOffset!==null&&
    channelReader.scrollTop===Math.min(profileOffset,channelReader.scrollHeight-before);
  // Keep the border and any stacked heading outside the scrollable row.
  const height=Math.ceil(at.rect.height+side.offsetHeight-before)+"px";
  if(side.style.getPropertyValue("--profile-control")!==height)
    side.style.setProperty("--profile-control",height);
  if(follow&&(resized||before!==channelReader.clientHeight)&&button.matches(":focus-visible")&&
     !(profilePointer&&button.matches(":active"))&&!channelMotion.focused()){
    if(button===$("copy-calendar-tag"))revealChannelAction(button);
    else button.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
  }
  profileOffset=follow?channelReader.scrollTop:null;
}
channelReader.addEventListener("focusin",()=>fitProfileControl());
// Tab can finish before the browser scrolls to a newly focused control.
// Place that control for the next key, respecting a newer reader gesture.
channelReader.addEventListener("keyup",event=>{
  if(event.key==="Tab"&&(event.target===profileButton()||event.target===$("calendar-tag"))&&
     event.target===document.activeElement&&!channelMotion.focused())
    revealChannelAction(event.target);
});
// Closing a disclosure hides its actions. Don't treat that alone as
// a reason to reveal a deliberately offscreen summary.
const profileControlSize=new ResizeObserver(()=>{
  if(profileButton())requestAnimationFrame(()=>fitProfileControl());
});
for(const button of channelReader.querySelectorAll(":is(details,.portrait-profile) button,#copy-calendar-tag"))profileControlSize.observe(button);
const channelSize=new ResizeObserver(()=>{
  followChannelAction();
  // Fit on the next frame because the label can resize the observed button.
  if(!profileWork.hidden)requestAnimationFrame(fitProfileWork);
});
channelSize.observe(channelReader);
channelSize.observe($("group-status"));
channelSize.observe(profileWork);
for(const summary of channelReader.querySelectorAll("summary"))channelSize.observe(summary);
// A fast Tab can reach the button before the resize callback.
profileWork.addEventListener("focus",fitProfileWork);
// Activity or a new assignment can move the shortcut without resizing it.
channelSize.observe($("description"));
channelSize.observe($("profile-assignment"));
function keepChannelActionVisible(){
  // A wheel or touch scroll can leave focus on a button far below the
  // names being read. Check its position before changing the note or list.
  const box=$("group-status"),action=document.activeElement,room=selected;
  if(!box.contains(action))return;
  const at=elementPlacement(action);
  if(!at?.visible)return;
  // A tall button can expose its first line but never fit the reader.
  // Preserve that keyboard position without pulling a reader back from End.
  if(at.full){
    if(channelMotion.readingAboveEnd())return;
  }else if(at.rect.height<=at.clip.bottom-at.clip.top||!action.matches(":focus-visible")||channelMotion.focused())return;
  queueMicrotask(()=>{
    if(selected!==room||!box.getClientRects().length)return;
    if(document.activeElement===action)return revealChannelAction(action);
    if(document.activeElement!==$("chat-side"))return;
    const buttons=[...box.querySelectorAll("button:not([hidden])")];
    revealChannelAction(buttons.find(b=>b.dataset.channelAction===action.dataset.channelAction)||buttons.at(-1));
  });
}
function focusChannelDetails(){
  const panel=$("chat-side");
  panel.tabIndex=-1;panel.focus({preventScroll:true});
}
function groupStatus(group){
  const box=$("group-status"),s=group.status;
  // The owner is part of the audience, but never an additional recipient.
  const total=1+group.members.length+(group.people?.length||0);
  text("sector",total+(total===1?" member":" members"));
  box.hidden=!s;
  if(!s)return;
  const receipt=$("receipt").textContent;
  // A successful read can still show the pre-write checkpoint. Only a
  // reconciled channel can retire the receipt for that specific change.
  const replaced=receipt===groupReceipts.archive&&!s.archived||receipt===groupReceipts.restore&&s.archived||
    receipt===groupReceipts.done&&!s.concluded||receipt===groupReceipts.vote&&(!s.agreed||s.can_agree||s.concluded);
  if(replaced&&receipt!==channelChanges.get("group:"+group.id)?.receipt)text("receipt","");
  const labels=[s.concluded?"Concluded":s.stale?"Stale":"",s.archived?"Archived":""].filter(Boolean);
  if(labels.length)$("sector").textContent+=" · "+labels.join(" · ");
  const waiting=s.waiting?.map(memberCaption).join(", ");
  const info=[waiting?"Waiting for "+waiting+".":"",s.reason,
    !s.concluded&&s.agreed?s.agreed+" of "+s.total+" agreed to end this channel.":""].filter(Boolean).join(" ");
  const signature=JSON.stringify([group.id,group.revision,s,info,!!messageCursor]);
  if(box.dataset.key===signature&&box.childNodes.length)return;
  // Restore and Archive replace each other. Focus the labelled panel so
  // Enter cannot reverse the change. Short phones hide its heading.
  if(box.contains(document.activeElement))focusChannelDetails();
  box.dataset.key=signature;
  const actions=node("div","buttons");
  actions.addEventListener("focusin",({target})=>{
    if(target.matches(":focus-visible"))revealChannelAction(target);
  });
  box.replaceChildren();
  if(info)box.append(node("p","",info));
  if(messageCursor){
    box.append(node("small","","Return to the latest message to manage this discussion."));
    return;
  }
  const current=()=>box.contains(actions)&&box.dataset.key===signature;
  function option(action,label){
    const button=node("button","",label);
    button.type="button";
    button.dataset.channelAction=action;
    if(action==="restore_group")button.dataset.restore="";
    if(action==="conclude_group")button.title="Agree to end this channel";
    button.onclick=()=>{
      if(!current()||button.ariaDisabled==="true")return;
      rememberPress(button);
      changeGroupStatus(group,action);
    };
    actions.append(button);
  }
  if(s.can_agree)option("conclude_group","Agree to end");
  if(s.archived)option("restore_group","Restore channel");
  else if(s.can_archive!==false)option("archive_group","Archive channel");
  if(!actions.childElementCount)return;
  const writes=[...actions.children];
  // A second press on a read must never turn into a vote or a restore.
  const note=node("small"),check=checkChannelButton(()=>{
    const state=current()&&channelActionState(group);
    if(!state?.check||state.disabled)return;
    // WebKit may leave pointer focus on the previous control.
    check.focus({preventScroll:true});
    state.run();
  },"channel-check");
  check.hidden=true;
  // Keep a replacement action out of the last press's column. A stale
  // read can remove Check latest several polls before the vote appears.
  const offered=JSON.stringify([group.revision,s.checkpoint,writes.map(b=>b.dataset.channelAction)]);
  if(channelPress?.id===group.id){
    const {writesAtEnd,previousOffer}=channelPress;
    const changed=previousOffer!==null&&previousOffer!==offered;
    actions.classList.toggle("channel-end",changed?!writesAtEnd:writesAtEnd);
  }
  function rememberPress(button){
    channelPress={id:group.id,writesAtEnd:actions.classList.contains("channel-end"),
      previousOffer:button===check?null:offered};
  }
  // Checking with Enter leaves the last physical tap in place.
  actions.onpointerdown=({target})=>{
    const button=target.closest("button");
    if(button&&current())rememberPress(button);
  };
  note.role="status";
  box.append(note);
  // Put the read beside the first write in both visual and Tab order.
  if(actions.classList.contains("channel-end"))actions.prepend(check);
  else writes[0].after(check);
  actions.sync=()=>{
    const state=channelActionState(group);
    for(const button of writes)
      setAriaDisabled(button,!channelActionReady(button.dataset.channelAction,state));
    statusText(note,channelNotice(group,state));
    if(!state?.check&&document.activeElement===check)focusChannelDetails();
    check.hidden=!state?.check;
    setAriaDisabled(check,!!state?.disabled);
  };
  box.append(actions);
}
function checkingDelivery(group){
  return pendingPost?.uncertain&&pendingPost.payload.revision!==group?.revision;
}
// Retain only display identity from the exact confirmed audience. A draft
// may outlive an agent's current roster entry, but never its send authority.
function rememberAudience(group,labels){
  if(!group)return group;
  const shown=labels??audienceLabels(group);
  return {...group,knownMembers:(group.members||[]).map(id=>roster.get(id)).filter(Boolean)
    .map(({id,name,role,sector})=>({id,name,role,sector})),
    knownLabels:[...(group.members||[]),...(group.people||[]).map(p=>p.id)].map((id,i)=>[id,shown[i]])};
}
// Keep the visible recipient review as exact as the existing roster labels.
function audienceLabels(group,previous=audience){
  const people=group?.people||[],prior=previous?.id===group?.id?previous:null;
  // Previous confirmed labels can differ even if the identity stays in the
  // roster. Compare the old label without treating it as another recipient.
  const aliases=[...(prior?.knownMembers||[]),...(prior?.people||[])].filter(p=>{
    const current=roster.get(p.id)||people.find(other=>other.id===p.id);
    return !current||p.name!==current.name||p.role!==current.role||p.sector!==current.sector;
  });
  const reserved=prior?.knownLabels||[];
  const labels=aliases.length||people.length||reserved.length?memberDisambiguators([...roster.values(),...people],aliases,reserved):rosterLabels;
  return [...(group?.members||[]).map(id=>({id,name:memberName(id)})),...people]
    .map(p=>memberDisplayName([p.name,labels.get(p.id)].filter(Boolean).join(" · ")));
}
function sameAudience(a,b){
  const ids=group=>[...group.members,...(group.people||[]).map(person=>person.id)].sort();
  return a.id===b.id&&a.revision===b.revision&&JSON.stringify(ids(a))===JSON.stringify(ids(b));
}
// The receipt can also contain media feedback or a delivery result. Retire
// just our instruction when the owner accepts or the review is no longer needed.
const audienceReview=document.createTextNode("Membership changed. Review the recipients before sending.");
function audienceAction(check){
  const button=$("audience"),subject=check?"delivery":"members";
  if(button.lastElementChild?.textContent===subject)return;
  button.replaceChildren(check?"Check ":"Review ",node("span","",subject));
  button.ariaLabel=button.textContent;
}
function drawAudience(list,readAt){
  keepChannelActionVisible();
  if(!list.group?.id){
    text("description","");
    if(list.thread.startsWith("pair:")){
      const first=$("profile-toggle").disabled;
      $("profile-toggle").disabled=false;
      if(first)tools.profile();
      drawPairContacts(list.thread);
    }
    return;
  }
  const next=list.group;
  if(next.title)chat.channelIdentity(next.title,rail.channelIdentity(next.id,next.title));
  if(next.members.some(id=>!roster.has(id))){
    audienceReview.remove();
    const active=document.activeElement;
    if($("group-status").contains(active))focusChannelDetails();
    else if([$("audience"),$("manage-group")].includes(active)){
      if($("messages").checkVisibility())focusMessages();
      else focusChannelDetails();
    }
    $("group-status").hidden=true;
    setChannelPost(false);
    $("audience").hidden=true;
    $("manage-group").hidden=true;
    text("description","Refreshing channel members…");
    // Keep the last confirmed revision. Never silently rebase an unsent draft.
    waitingRoster={list,cursor:messageCursor,readAt};
    return;
  }
  waitingRoster=null;
  // A linked historical page may already have set the current audience.
  // Review the restored draft against its own last confirmed recipients.
  const saved=restorePlain(list.thread);
  if(saved?.audience)audience=saved.audience;
  const changed=audience&&!sameAudience(audience,next);
  const review=checkingDelivery(next)||changed&&!!(chat.hasDraft()||pendingPost);
  const recipients=audienceLabels(next);
  // Update the names before retiring any actions below them. WebKit can
  // clamp the reader to the end of an intermediate, shorter member list.
  const description=$("description"),names=recipients.length?recipientList(recipients):document.createTextNode("No current members");
  if(!description.firstChild?.isEqualNode(names))description.replaceChildren(names);
  groupStatus(next);
  $("manage-group").hidden=false;
  $("manage-group").onclick=()=>picker.open(next);
  if(returnChannel===list.thread&&owner()&&!busy){returnChannel=null;picker.open(next,"people");}
  const hideComposer=!recipients.length&&!chat.hasDraft();
  if((hideComposer&&$("send").contains(document.activeElement))||
     (!recipients.length&&document.activeElement===$("audience")))focusMessages();
  $("send").hidden=hideComposer;
  const returnToDraft=document.activeElement===$("audience");
  $("audience").hidden=!review||!recipients.length;
  setChannelPost(recipients.length&&!review&&!channelRestricted(next));
  if(!recipients.length){
    text("receipt","No active members. Add someone before sending.");
    if(!$("detail").dataset.side)tools.profile();
    return;
  }
  if($("receipt").textContent==="No active members. Add someone before sending.")text("receipt","");
  if(!review){
    audienceReview.remove();
    if(returnToDraft)chat.focusComposer();
    // A same-revision refresh must not rewrite the held draft's known labels.
    audience=audience&&!changed&&(chat.hasDraft()||pendingPost)?
      {...next,knownMembers:audience.knownMembers,knownLabels:audience.knownLabels}:rememberAudience(next,recipients);
    return;
  }
  tools.profile();
  const uncertain=pendingPost?.uncertain;
  if(uncertain)text("receipt","Delivery unconfirmed. Check the original message before sending to the new members.");
  else if(!audienceReview.parentNode)$("receipt").replaceChildren(audienceReview);
  audienceAction(uncertain);
  // Keep an active editor through pointer approval without opening a
  // keyboard when the owner has been reading somewhere else.
  $("audience").onmousedown=e=>{
    if(!pendingPost?.uncertain&&e.button===0&&document.activeElement===$("draft"))e.preventDefault();
  };
  $("audience").onclick=e=>{
    if(busy||retired||!owner()||waitingRoster||selected!==list.thread||$("audience").hidden)return;
    const prior=pendingPost;
    if(prior?.uncertain){
      // An old revision can only retrieve its receipt or conflict. It cannot
      // submit a new post to the changed group. Don't mint a second ID.
      change(async()=>{
        try{
          await api("group-message",prior.payload);
          if(prior!==pendingPost)return;
          pendingPost=null;
          // A receipt for the original must not clear a revised draft.
          const kept=prior.draft.changed();
          if(kept)prior.draft.freshMedia(()=>true);
          else prior.draft.saved();
          text("receipt","Already delivered to the earlier channel.");
          if(chat.hasDraft())$("receipt").append(" ",audienceReview);
        }catch(error){
          if(prior!==pendingPost)return;
          if(error.status!==409)throw error;
          prior.uncertain=false;pendingPost=null;$("receipt").replaceChildren(audienceReview);
        }
        // The next read may stall. The action has already changed.
        audienceAction(false);
      });
      return;
    }
    if(!confirm("Use this audience?\n"+recipientLines(recipients)))return;
    const resume=!e.detail&&document.activeElement===$("audience");
    audience=rememberAudience(next,recipients);pendingPost=null;$("audience").hidden=true;
    setChannelPost(!channelRestricted(next));
    audienceReview.replaceWith("Members reviewed.");
    // Show the held draft and Send after approval. A tap should not
    // open a software keyboard if the owner was reading elsewhere.
    if(resume)chat.focusComposer();
    else chat.revealComposer();
  };
}
function openDecision(source,fromWork=false,fromRail=false){
  const origin=currentUser,originView=view,originChat=conversation();
  const restore=fromWork||fromRail?()=>{
    if(currentUser!==origin||session?.email!==origin||!owner()||retired||Date.now()>=session.expires_at*1000)return;
    if(fromWork&&view==="activity"&&!document.querySelector("dialog[open]"))returnDecisionFocus(source);
    else if(fromRail&&view===originView&&conversation()===originChat&&$("detail").open&&!document.querySelector("dialog[open]:not(#detail)")){
      const fallback=$("rail-inbox");
      if(!fallback.disabled&&fallback.getClientRects().length){
        fallback.focus({preventScroll:true});
        if(document.activeElement===fallback&&!elementPlacement(fallback)?.full)fallback.scrollIntoView({block:"nearest",inline:"nearest"});
      }
    }
  }:undefined;
  return decisions.open(source,state.inbox,view==="activity"?briefing?.items:null,restore);
}
function showWorkspace(user){
  // Let an address wrap at its separators without changing the copied text.
  // Keep the text nodes attached while an unchanged address is selected.
  const account=$("account"),address=String(user.email),role=" · "+user.role;
  if(account.textContent!==address+role)
    account.replaceChildren(...address.split(/(?<=[@.])/).flatMap((part,i)=>i?[node("wbr"),part]:[part]),role);
  $("human-channels").hidden=user.role!=="viewer"||!user.channels;
  $("prefs").hidden=!owner();
  $("profile").hidden=$("workspace").hidden=$("nav").hidden=false;
}
function workSections(){
  $("work-tools").hidden=!owner();
  $("work-history").hidden=!historyAllowed()||hasRail();
  const detailed=!!(owner()&&session?.briefing);
  $("shared-activity").hidden=false;
  $("shared-projects").hidden=detailed;
  $("briefing").hidden=!detailed;
  if(!detailed)$("work-attention").hidden=true;
}
// A disclosure can open before we know the roster. Only defer its
// first read. Closing it or leaving Work cancels that intent.
$("activity").addEventListener("toggle",event=>{
  const box=event.target;
  if(box.parentNode!==$("work-tools")||!box.hasAttribute("data-work-tool")||!box.ontoggle)return;
  if(!state&&box.open){
    box.setAttribute("aria-busy","true");
    event.stopPropagation();
  }else box.removeAttribute("aria-busy");
},true);
function adoptRoster(next,readAt){
  // A delayed or rounded snapshot cannot turn a known occurrence back in time.
  calendarTime={now:Math.max(next.now,calendarNow()??next.now),at:performance.now()};
  // A reserved seat in an older snapshot is not a person the owner can contact.
  state=next.founder_pending?{...next,members:[]}:next;
  recordReportDeadlines(readAt);
  if(teamTask&&!teamTaskAllowed())closeTeamTask();
  roster=new Map(state.members.map(p=>[p.id,p]));
  for(const [ref,expires] of closedCalls)if(expires<=next.now)closedCalls.delete(ref);
  if(closedCalls.size)for(const member of roster.values())clearCallActivity(member);
  rosterLabelProjection=projectMemberLabels(roster.values(),rosterLabelProjection);
  if(rosterLabels!==rosterLabelProjection.labels){
    rosterLabels=rosterLabelProjection.labels;
    refreshDeliveryNames();
  }
  // A conversation read may have rendered before this authoritative roster.
  // Reconcile only the already opened and confirmed exact pair, never an
  // unselected, closed or still-loading historical source.
  if(thread&&selected===thread&&$("detail").open&&$("reports").dataset.pairSource===thread)drawPairContacts(thread);
  for(const key of plainDrafts.keys())if(key.startsWith("dm:")&&!roster.has(key.slice(3)))forgetPlain(key);
  reportsByManager=new Map();
  for(const p of roster.values()){
    if(!p.manager_id||!roster.has(p.manager_id))continue;
    if(!reportsByManager.has(p.manager_id))reportsByManager.set(p.manager_id,[]);
    reportsByManager.get(p.manager_id).push(p);
  }
  for(const id of branchChoices.keys())if(!directReports(id).length)branchChoices.delete(id);
  if(view!=="activity"||!owner()||document.hidden)return;
  for(const box of $("work-tools").querySelectorAll(":scope > details[data-work-tool][aria-busy]")){
    box.removeAttribute("aria-busy");
    if(box.open&&!box.hidden)box.ontoggle();
  }
}
let returningWork,workIntent=false;
let workReturning=false,workOrigin="team",returnHistory=null,focusHistory=null,historyWork=null;
let historyFilterRead;
function clearHistoryFilter(){
  if(!historyFilterRead)return;
  historyFilterRead.guard.abort();historyFilterRead.loading.remove();historyFilterRead=null;
}
function finishHistoryFilter(count,empty){
  const held=historyFilterRead;
  if(!held)return;
  if(held.done||held.version!==version||!held.owned||document.activeElement!==held.filter||
      !document.hasFocus()||!historyOpen()){
    clearHistoryFilter();return;
  }
  // Keep the same polite root mounted from Loading through its accepted
  // explicit filter result. The list's visible empty/count context stays put.
  held.done=true;held.loading.className="sr";
  const status=held.loading.firstElementChild;status.className="";
  statusText(status,count?count+" matching conversation"+(count===1?"":"s")+" on this page.":empty);
}
// Only this page's exact Work visit has an origin. A fresh link or reload
// starts at Team; browser Back/Forward restores the original route label.
const workDocument=crypto.randomUUID();
const historyAllowed=()=>owner()&&!retired&&session?.briefing===true&&state&&!state.founder_pending&&Date.now()<session.expires_at*1000;
function historyOpen(){return $("chat-history").open&&historyAllowed();}
function closeHistory(refocus=true,{preserveWork=refocus}={}){
  const dialog=$("chat-history");
  if(!dialog.open)return;
  // A drag may extend into the title and filters, which survive a reopen.
  const selection=document.getSelection();
  if(selection&&dialog.contains(selection.anchorNode)&&dialog.contains(selection.focusNode))
    selection.removeAllRanges();
  clearHistoryFilter();dialog.close();$("history-stale").hidden=true;$("conversations").replaceChildren();focusHistory=null;
  // A pending History read does not retire the accepted Work page.
  if(preserveWork&&historyAllowed()&&view==="activity"&&!briefing&&historyWork?.page===projectPage&&
     !$("briefing").hidden&&!$("briefing").inert)briefing=historyWork.briefing;
  historyWork=null;
  if(briefing)briefing={...briefing,threads:[]};
  revealChats=false;
  version++;
  if(refocus&&historyAllowed()){
    if(conversation()&&$("detail").classList.contains("rail-only")){
      $("rail-close").click(); // existing resume-chat path restores the composer/scroll
    }else{
      const target=$("detail").open?$(conversation()&&$("chat-rail").hidden?"rail-toggle":"rail-history"):view==="activity"?$("work-history"):$("team-threads");
      target.focus({preventScroll:true});
      if(document.activeElement===target&&!elementPlacement(target)?.full)
        target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    }
  }
}
function historyNotice(reason){
  text("history-notice",reason||"");$("history-notice").hidden=!reason;
}
function historyStale(value){
  const notice=$("history-stale"),dialog=$("chat-history"),hidden=!value;
  if(notice.hidden===hidden)return;
  const active=document.activeElement,prior=dialog.contains(active)&&elementPlacement(active);
  const wasVisible=prior?.full;
  // Preserve the current reading position only while the same dialog is
  // showing these rows. At the top, expose the new status immediately.
  const marker=dialog.open&&dialog.scrollTop>0&&[...$("conversations").querySelectorAll("[data-thread]")].find(row=>{
    const {rect:r,clip}=elementPlacement(row)||{};
    if(!r)return false;
    const top=Math.max(r.top,clip.top),bottom=Math.min(r.bottom,clip.bottom),
      left=Math.max(r.left,clip.left),right=Math.min(r.right,clip.right);
    return top<bottom&&left<right&&row.contains(document.elementFromPoint((left+right)/2,(top+bottom)/2));
  });
  const top=marker&&marker.getBoundingClientRect().top;
  notice.hidden=hidden;
  if(!dialog.open||document.activeElement!==active)return;
  if(marker?.isConnected){
    const delta=marker.getBoundingClientRect().top-top;
    if(Math.abs(delta)>1)dialog.scrollTop+=delta;
  }
  // A visible keyboard target can be pushed below the resized reader.
  // Do not reveal an intentionally clipped or offscreen selection.
  if(wasVisible){
    const at=elementPlacement(active);
    if(at&&!at.full&&at.rect.height<=at.clip.bottom-at.clip.top)
      active.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
  }
}
function historyLoading(filter=null){
  clearHistoryFilter();
  // Opening, paging and filtering History all replace the same read.
  // Retain the last visible Work page across repeated requests and retries.
  if(briefing){
    historyWork=view==="activity"&&!$("briefing").hidden&&!$("briefing").inert?{briefing,page:projectPage}:null;
    briefing=null;
  }
  $("history-stale").hidden=true;
  historyProjection=undefined;
  const focused=document.activeElement;
  if($("conversations").contains(focused)||focused===$("chat-back")||focused===$("chat-more")){
    $("work-history-title").focus({preventScroll:true});
    $("work-history-title").scrollIntoView({block:"nearest"});
  }
  const list=$("conversations");
  const explicit=filter&&document.activeElement===filter&&document.hasFocus();
  const loading=showProgress(node("p","empty"),"Loading…","Still loading conversations…",{
    updateSlow:update=>{if(!explicit||historyFilterRead?.loading===loading&&!historyFilterRead.done)update();}
  });
  if(explicit){
    const guard=new AbortController(),held=historyFilterRead={filter,loading,guard,version,owned:true,done:false};
    filter.addEventListener("blur",()=>{held.owned=false;if(held.done&&historyFilterRead===held)clearHistoryFilter();},{once:true,signal:guard.signal});
  }
  list.replaceChildren(loading);
  $("chat-back").hidden=$("chat-more").hidden=true;
}
function captureHistoryFocus(){
  const dialog=$("chat-history"),focused=document.activeElement;
  const rect=focused.getBoundingClientRect(),bounds=dialog.getBoundingClientRect(),scroll=dialog.scrollTop;
  const visible=rect.top>=bounds.top&&rect.bottom<=bounds.bottom;
  const restoreHistoryFocus=fallback=>{
    if(document.activeElement!==focused&&document.activeElement!==document.body)return;
    fallback?.focus({preventScroll:true});
    if(visible)fallback?.scrollIntoView({block:"nearest"});
    else dialog.scrollTop=scroll; // A deliberate clipped/offscreen position isn't a request to reveal.
  };
  return {dialog,focused,rect,bounds,visible,restoreHistoryFocus};
}
function historyFailed(){
  clearHistoryFilter();
  if(!historyOpen())return;
  if(briefing){historyStale(true);return;}
  const {focused,restoreHistoryFocus}=captureHistoryFocus();
  const replaceFocus=focused===$("work-history-title")||$("conversations").contains(focused);
  const retry=node("button","quiet","Retry history");
  retry.id="history-retry";
  retry.onclick=()=>{historyLoading();refresh(undefined,false,undefined,true);};
  const failed=node("p","empty","Conversation history couldn’t be loaded.");
  failed.setAttribute("role","status");
  historyProjection=undefined;
  $("conversations").replaceChildren(failed,retry);
  if(replaceFocus)restoreHistoryFocus(retry);
}
function openHistory(key=null){
  if(!historyAllowed()||historyOpen())return;
  focusHistory=null;
  revealChats=true;
  historyNotice("");
  for(const item of $("chat-filter").children)item.setAttribute("aria-pressed",String(chatKind===item.dataset.kind));
  historyLoading();
  $("new-group").hidden=hasRail();
  text("history-close",conversation()?"Back to chat":$("detail").open?"Back to Chats":view==="activity"?"Back to Work":"Back to Team");
  $("chat-history").showModal();$("chat-history").scrollTop=0;
  const close=$("history-close");
  close.focus({preventScroll:true});
  if(!elementPlacement(close)?.full)close.scrollIntoView({block:"nearest",behavior:"instant"});
  focusHistory=typeof key==="string"?key:null;
  version++;refresh(undefined,false,undefined,true);
}
// A reverse native Tab can center an oversized saved preview, hiding its
// actual conversation title. Follow only the new keyboard landing, not
// a subsequent pointer, wheel, selection of another control or closed view.
watchFreshTabLanding($("chat-history"),{current:()=>$("chat-history").open,close:true,
  accept:target=>target.matches("#conversations > .lineitem:focus-visible")},target=>{
  const title=target.querySelector(":scope > .copy > strong"),place=elementPlacement(target);
  if(!title||!place||place.rect.height<=place.clip.bottom-place.clip.top)return;
  const range=new Range();range.selectNodeContents(title);
  const first=[...range.getClientRects()].find(box=>box.width>0&&box.height>0);
  if(!first||first.top>=place.clip.top&&first.bottom<=place.clip.bottom)return;
  title.scrollIntoView({block:title.getBoundingClientRect().height<=place.clip.bottom-place.clip.top?"center":"start",
    inline:"nearest",behavior:"instant"});
});
// A viewport change can reflow the exact retained History row without
// another accepted read or a fresh Tab. Follow only a fully visible
// keyboard visit; an intentional reader gesture releases that visit.
function watchHistoryResize(dialog){
  let reader,frame,waiting,pagerVisit,pagerObserver;
  const stop=()=>{
    if(frame!==undefined)cancelAnimationFrame(frame);
    frame=undefined;waiting=null;reader?.close();reader=null;
    pagerObserver?.disconnect();pagerObserver=null;pagerVisit=undefined;
  };
  const pager=target=>["chat-back","chat-more"].includes(target.id)&&dialog.querySelector("#"+target.id)===target;
  const pagerMark=target=>JSON.stringify([chatPage,chatKind,filterRemote,maxChats,target.textContent,
    target.dataset.older??null,target.hidden,target.disabled]);
  const current=target=>dialog.open&&document.activeElement===target&&dialog.contains(target)&&
    !document.hidden&&document.hasFocus()&&(target.matches("#conversations > .lineitem:focus-visible")||
      pager(target)&&!target.hidden&&!target.disabled&&target.matches(":focus-visible")&&
      pagerVisit?.target===target&&pagerVisit.mark===pagerMark(target));
  const sample=()=>{
    if(pagerVisit&&!current(pagerVisit.target)){stop();return;}
    const target=waiting;
    if(!target||reader||frame!==undefined||!current(target))return;
    // Native Tab may first scroll the dialog. Sample its settled, visible
    // row, not an earlier clipped location during the focus event.
    frame=requestAnimationFrame(()=>{
      frame=undefined;
      if(waiting!==target||!current(target)){
        if(pagerVisit?.target===target)stop();
        return;
      }
      if(!elementPlacement(target)?.full)return;
      waiting=null;
      reader=ownedReader(target,{port:dialog,current:()=>current(target),onResize:()=>{
        if(pager(target)){
          // An already fitting pager can become taller than its reader.
          // Keep the first rendered label fragment reachable without
          // promising to display the whole oversized control at once.
          const place=elementPlacement(target);
          if(!place||place.rect.height<=place.clip.bottom-place.clip.top)return;
          const range=new Range();range.selectNodeContents(target);
          const first=[...range.getClientRects()].find(box=>box.width>0&&box.height>0);
          if(!first||first.top>=place.clip.top&&first.bottom<=place.clip.bottom)return;
          const delta=Math.floor(first.top-place.clip.top);
          if(delta)dialog.scrollBy({top:delta,behavior:"instant"});
          return;
        }
        const title=target.querySelector(":scope > .copy > strong"),place=elementPlacement(target);
        if(!title||!place||place.rect.height<=place.clip.bottom-place.clip.top)return;
        const range=new Range();range.selectNodeContents(title);
        const first=[...range.getClientRects()].find(box=>box.width>0&&box.height>0);
        if(!first||first.top>=place.clip.top&&first.bottom<=place.clip.bottom)return;
        title.scrollIntoView({block:title.getBoundingClientRect().height<=place.clip.bottom-place.clip.top?"center":"start",
          inline:"nearest",behavior:"instant"});
      }});
      reader?.follow();
    });
  };
  dialog.addEventListener("focusin",event=>{
    stop();
    const target=event.target;
    if(pager(target))pagerVisit={target,mark:pagerMark(target)};
    if(!current(target)){pagerVisit=undefined;return;}
    if(pagerVisit!==undefined){
      // Retire only a changed exact pager visit. An equal accepted read
      // may write the same caption or attributes without changing identity.
      const observer=new MutationObserver(()=>{if(pagerObserver===observer&&!current(target))stop();});
      pagerObserver=observer;
      observer.observe(target,{attributes:true,attributeFilter:["hidden","disabled","data-older"],childList:true,characterData:true,subtree:true});
    }
    waiting=target;sample();
  });
  // A new viewport can make an initially oversized row fully visible.
  // Only the same uninterrupted visit may arm there; never scroll while
  // merely waiting for a fitting layout.
  window.addEventListener("resize",sample);
  window.visualViewport?.addEventListener("resize",sample);
  // The initially oversized visit has not yet attached ownedReader's
  // keyboard motion guard. A native scroll key with room to travel
  // releases only that waiting visit, not a later focus or unrelated key.
  dialog.addEventListener("keydown",event=>{
    if(!waiting||event.target!==waiting||!event.isTrusted||event.defaultPrevented||
       event.altKey||event.isComposing)return;
    const key=event.key,edge=key==="Home"||key==="End";
    if(!edge&&(event.ctrlKey||event.metaKey))return;
    const dir=key==="ArrowUp"||key==="PageUp"||key==="Home"?-1:
      key==="ArrowDown"||key==="PageDown"||key==="End"?1:0;
    if(dir<0&&dialog.scrollTop>0||dir>0&&dialog.scrollTop<dialog.scrollHeight-dialog.clientHeight)stop();
  });
  dialog.addEventListener("focusout",stop);
  // A new direct reading gesture cancels a queued reveal immediately,
  // including one received before its compositor scroll is delivered.
  for(const type of ["wheel","touchstart","pointerdown"])
    dialog.addEventListener(type,event=>{if(event.isTrusted)stop();},{capture:true,passive:true});
  dialog.addEventListener("close",stop);
  window.addEventListener("blur",stop);
}
watchHistoryResize($("chat-history"));
// An intervening focus move releases this return, even if the reader
// moves back to Close before the authorized history read completes.
$("chat-history").addEventListener("focusin",e=>{
  if(e.target!==$("history-close"))focusHistory=null;
});
$("work-history").onclick=openHistory;
$("history-close").onclick=()=>closeHistory();
$("chat-history").oncancel=e=>{e.preventDefault();closeHistory();};
function workReturnTarget(){
  return owner()&&workOrigin==="settings"?"settings":"team";
}
function workEntry(){return {workDocument,workOrigin:workReturnTarget()};}
$("work-back").onclick=()=>{
  workReturning=true;moveToView(workReturnTarget(),$("work-back"));
};
let routeFocus;
function moveToView(target,launcher){
  if(location.hash==="#"+target)return;
  // A click can activate a button without focusing it. Remember the route
  // separately from the focus that may disappear before hashchange.
  routeFocus={target,launcher,focused:document.activeElement===launcher};
  location.hash=target;
}
function openWorkspaceWork(){
  if(view==="activity"){
    if(owner()&&session.conversations===true&&!$("task-directory").hidden)$("task-directory").open=true;
    return;
  }
  workIntent=true;moveToView("activity",$("workspace-work"));
}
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
  $("initiatives").removeAttribute("aria-busy");
  $("work-attention").hidden=true;
  for(const id of ["initiatives","conversations","timeline","jobs","owner-wait"])$(id).replaceChildren();
  for(const id of ["owner-wait","project-back","show-more","chat-back","chat-more",
    "stale-filter","archived-filter"])$(id).hidden=true;
  showWorkspace(session);
  workSections();
  learning.update(view);
  peers.update();
  tools.update(true);
  if(workIntent&&owner()&&session.conversations===true)$("task-directory").open=true;
  workIntent=false;
  $("activity").setAttribute("aria-busy","true");
  $("activity").classList.toggle("awaiting-knowledge",!state&&owner()&&session.conversations===true);
  if(!state)text("working-label","Activity");
  $("briefing").inert=true;
  showProgress($("sync"),"Loading work…","Still loading…");
}
let workProjection,historyProjection;
const historyRowMarks=new WeakMap();
function titleProjectPage(){
  const title=projectPage===1?"Work updates":"Work updates · page "+projectPage;
  if($("initiatives-title").textContent!==title)text("initiatives-title",title);
}
// Compare exact native Text contributions, not just copied words. A
// passive History reorder can leave both endpoint rows attached while a
// replaced or moved row silently changes what is in the selected passage.
function historyReadingGuard(list,allowVisibleBlur=false){
  const owner=list.closest("dialog"),localFocus=()=>document.activeElement===document.body||owner?.contains(document.activeElement);
  return readingPassageGuard(list,localFocus,false,allowVisibleBlur);
}
// Verify the same exact ordered native Text contributions and row identities
// in both passive readers. History settles once; public Work also needs
// to retire changed passages before its separate synchronous focus repair.
function readingPassageGuard(list,localFocus,twoPhase=false,allowVisibleBlur=false){
  const eligible=()=>document.hasFocus()||(allowVisibleBlur&&!document.hidden);
  if(!eligible()||!localFocus())return;
  const selection=document.getSelection(),inside=node=>node&&list.contains(node);
  if(selection?.rangeCount!==1||(twoPhase&&selection.isCollapsed)||!selection.toString()||
     !inside(selection.anchorNode)||!inside(selection.focusNode))return;
  const snapshot=range=>{
    const walker=document.createTreeWalker(list,NodeFilter.SHOW_TEXT),parts=[];
    for(let n=walker.nextNode();n;n=walker.nextNode())if(range.intersectsNode(n)){
      const start=range.startContainer===n?range.startOffset:0,end=range.endContainer===n?range.endOffset:n.length;
      if(end>start)parts.push([n,start,end,n.data.slice(start,end)]);
    }
    const rows=[...list.children].filter(row=>row.contains(range.startContainer)||row.contains(range.endContainer)||parts.some(([n])=>row.contains(n)));
    return {parts,rows};
  };
  const range=selection.getRangeAt(0),{startContainer:start,startOffset:from,endContainer:end,endOffset:to}=range;
  const {anchorNode:anchor,anchorOffset:a,focusNode:focus,focusOffset:f}=selection,copy=selection.toString(),before=snapshot(range);
  if(!before.parts.length)return;
  const exact=()=>!selection.isCollapsed&&selection.toString()===copy&&selection.anchorNode===anchor&&
    selection.anchorOffset===a&&selection.focusNode===focus&&selection.focusOffset===f;
  const local=node=>node===list||before.rows.some(row=>row.contains(node));
  const owned=()=>eligible()&&localFocus()&&document.getSelection()===selection;
  // A newer external selection is not owned by this draw. A collapsed
  // native Range can still contain copied unrelated text.
  const stillLocal=()=>!selection.rangeCount||!selection.toString()||inside(selection.anchorNode)&&inside(selection.focusNode)&&
    (selection.isCollapsed||local(selection.anchorNode)||local(selection.focusNode));
  const equivalent=()=>{
    if(!inside(start)||!inside(end))return false;
    try{
      const next=document.createRange();next.setStart(start,from);next.setEnd(end,to);
      const after=snapshot(next);
      return !next.collapsed&&next.startContainer===start&&next.startOffset===from&&next.endContainer===end&&next.endOffset===to&&
        before.rows.length===after.rows.length&&before.rows.every((row,i)=>row===after.rows[i])&&
        before.parts.length===after.parts.length&&before.parts.every((part,i)=>part.every((value,j)=>value===after.parts[i][j]));
    }catch{return false;}
  };
  const restore=()=>{
    if(!owned()||!stillLocal())return;
    if(!equivalent()){selection.removeAllRanges();return;}
    // Re-inserting an exact surviving row can collapse native endpoints.
    // Reconstruct only the verified unchanged passage after focus repair.
    if(!exact())selection.setBaseAndExtent(anchor,a,focus,f);
    if(!exact())selection.removeAllRanges();
  };
  if(!twoPhase)return restore;
  const current=()=>[selection.anchorNode,selection.anchorOffset,selection.focusNode,selection.focusOffset,selection.toString()];
  return ()=>{
    if(!owned()||!stillLocal())return;
    // Retire changed passages before the focus handoff. A later selection
    // then belongs to the reader, not to this old mutation.
    if(!equivalent()){selection.removeAllRanges();return;}
    const mutated=current();
    return ()=>{
      if(!owned()||!stillLocal())return;
      // Preserve a newer nonempty selection made during focus repair.
      if(!selection.isCollapsed&&selection.toString()&&!exact()&&current().some((value,i)=>value!==mutated[i]))return;
      restore();
    };
  };
}
function drawBriefing(next){
  if(historyOpen()&&chatPage>1&&!next.threads.length&&!next.more_threads){
    changePage(chatPage-1);
    return;
  }
  const cards=projectPage===1?next.items:next.items.filter(item=>item.category==="Project");
  if(projectPage>1&&!cards.length&&!next.more_projects){
    changeProjectPage(projectPage-1,true);
    return;
  }
  const head=coordinatorId(),coordinator=roster.get(head)?.name;
  const prior=briefing;
  briefing=next;
  if(view==="activity"){
    historyWork=null;
    $("initiatives").removeAttribute("aria-busy");
    const pagerHandoff=prior?captureWorkPager():null,attentionHandoff=prior?captureWorkAttention():null;
    reconcileWorkContacts(id=>roster.has(id));
    const visible=cards.slice(0,maxWork);
    // Only the displayed Work cards and their current labels/actions can
    // invalidate this reading surface. Conversation history and
    // owner waits have their own current projections.
    const projection=JSON.stringify([projectPage,visible,head,coordinator,
      visible.map(item=>[memberName(item.lead_id),roster.has(item.lead_id)])]);
    if(prior&&workProjection===projection&&$("initiatives").childNodes.length){
      refreshWorkTimes(elapsed);
    }else{
      titleProjectPage();
      drawWork(visible,{
        memberName:memberCaption, elapsed, available:id=>roster.has(id),coordinator:head,
        decide:source=>openDecision(source,true),
        details:item=>api("briefing",null,"&item="+item.category.toLowerCase()+":"+item.id),
        ask(actor,ref,title,prompt){
          if(!roster.has(actor))return;
          openDraftContact(actor,prompt||"Catch me up on "+ref+" — "+title+".");
        }
      },returningWork);
      returningWork=undefined;
      workProjection=projection;
    }
    decisionWait(next.owner_wait,state.now,memberCaption);
    const waiting=next.owner_wait?.open||0,attention=waiting+" question"+(waiting===1?"":"s")+" need"+(waiting===1?"s":"")+" your answer";
    $("work-attention").hidden=!waiting;
    if($("work-attention-count").textContent!==attention)text("work-attention-count",attention);
    $("project-back").hidden=projectPage===1;
    $("show-more").hidden=maxWork>=cards.length&&!next.more_projects;
    const more=maxWork>=cards.length&&next.more_projects?"More projects":"Show more";
    if($("show-more").textContent!==more)text("show-more",more);
    pagerHandoff?.();attentionHandoff?.();
    if(projectRevealFocus){
      const reveal=!projectRevealFocus.reader.snapshot();
      clearProjectRevealFocus();
      if(reveal)$("initiatives-title").scrollIntoView({block:"start"});
    }
  }
  if(!historyOpen())return;
  const channels=new Map();
  for(const row of next.threads)if(row.thread.startsWith("group:"))
    channels.set(row.thread,{id:row.thread.slice(6),title:row.title||""});
  const labels=channelDisambiguators(channels.values());
  // Exact direct and paired conversations can have the same readable
  // title. Reserve the actual History captions before local filtering.
  const privateRows=new Map(next.threads.filter(row=>!channels.has(row.thread))
    .map(row=>[row.thread,{id:row.thread,title:threadTitle(row)}]));
  const privateMarks=identitySuffixes(privateRows.values(),item=>item.title,item=>"Conversation "+item.id,{
    reserved:[...channels].map(([id,c])=>[id,channelTitle(c.title,c.id,"# ",labels.get(c.id))]),
    labels:(item,mark)=>[line((item.id.startsWith("pair:")?"↔ ":"")+item.title,mark)]
  });
  const filtered=next.threads.filter(row=>!chatKind||row.thread.startsWith(chatKind+":")||
    ((chatKind==="stale"||chatKind==="archived")&&row[chatKind]));
  // A newer conversation can move the return target below Show more.
  const returned=revealChats&&focusHistory&&document.activeElement===$("history-close");
  if(returned)maxChats=Math.max(maxChats,filtered.findIndex(row=>row.thread===focusHistory)+1);
  const presented=filtered.slice(0,maxChats).map(row=>{
    const channel=channels.get(row.thread),identity=channel?labels.get(channel.id):privateMarks.get(row.thread);
    return {row,identity,title:channel?channelTitle(channel.title,channel.id,"# ",identity):
      line(privateRows.get(row.thread).title,privateMarks.get(row.thread))};
  });
  // Only the current History projection can invalidate its selectable rows.
  // An unrelated Work update must not detach a reader's native selection.
  if(historyFilterRead?.done)clearHistoryFilter();
  const historyKey=JSON.stringify([chatPage,chatKind,maxChats,filterRemote,next.stale_groups||0,
    next.archived_groups||0,!!next.more_threads,filtered.length,presented]);
  if(historyProjection===historyKey&&!revealChats&&$("conversations").childElementCount){
    const list=$("conversations");let sampled=false,retireReading;
    for(const stamp of list.querySelectorAll("[data-work-conversation-at]")){
      const age=elapsed(Number(stamp.dataset.workConversationAt));
      if(stamp.textContent!==age){
        // The same page can change its copied passage when an embedded age
        // caption advances. Sample only before the first actual text write.
        if(!sampled){
          sampled=true;const active=document.activeElement;
          if(active===document.body||$("chat-history").contains(active))retireReading=historyReadingGuard(list,true);
        }
        stamp.textContent=age;
      }
    }
    retireReading?.();
    return;
  }
  historyProjection=historyKey;
  const {dialog,focused,rect,bounds,visible,restoreHistoryFocus}=captureHistoryFocus();
  const keep=dialog.contains(focused)&&!revealChats,top=keep&&rect.top;
  const list=$("conversations"),previous=[...list.children];
  const retireReading=prior&&!revealChats&&(keep||focused===document.body)?historyReadingGuard(list):null;
  let hiddenFocus=false;
  for(const kind of ["stale","archived"]){
    const count=next[kind+"_groups"]||0,filter=$(kind+"-filter");
    if(!count&&chatKind!==kind&&focused===filter)hiddenFocus=true;
    filter.hidden=!count&&chatKind!==kind;
    filter.textContent=(kind==="stale"?"Stale":"Archived")+" ("+count+")";
  }
  // History can include channels outside the rail page. Keep identities
  // stable across local filters and carry the selected label into chat.
  let retained=false;
  // A sibling's read must not interrupt a held current row or its native
  // text selection. Reconcile exact unique threads when a passive page
  // changes order; a retiring focused row keeps the existing handoff.
  const marks=prior&&keep?presented.map(({row,identity,title})=>JSON.stringify([row,identity,title])):[];
  const reordered=prior&&keep&&presented.some(({row},i)=>previous[i]?.dataset.thread!==row.thread);
  let byThread,counts;
  if(reordered){
    byThread=new Map();counts=new Map();
    for(const old of previous){
      const key=old.dataset.thread;
      if(key)byThread.set(key,byThread.has(key)?null:old);
    }
    for(const {row} of presented)counts.set(row.thread,(counts.get(row.thread)||0)+1);
  }
  const priorRow=(row,i)=>{
    const old=previous[i];
    if(!reordered||old?.dataset.thread===row.thread)return old;
    return counts.get(row.thread)===1?byThread.get(row.thread):null;
  };
  const at=previous.indexOf(focused),focusIndex=reordered&&at>=0?
    presented.findIndex(({row},i)=>priorRow(row,i)===focused):at;
  const sameFocus=at<0||focusIndex>=0&&historyRowMarks.get(focused)===marks[focusIndex];
  // An exact focused thread that leaves this visible slice has no current
  // row to replace. Keep other unchanged rows while the existing neutral
  // focus handoff runs. Changed or ambiguous same-key rows still rebuild.
  const retiredFocus=prior&&keep&&!sameFocus&&at>=0&&focused.dataset.thread&&
    previous.filter(row=>row.dataset.thread===focused.dataset.thread).length===1&&
    !presented.some(({row})=>row.thread===focused.dataset.thread);
  const retainRows=prior&&keep&&(sameFocus||retiredFocus);
  const rows=presented.map(({row,identity,title},i)=>{
    const old=priorRow(row,i);
    if(retainRows&&old&&historyRowMarks.get(old)===marks[i]){
      const stamp=old.lastElementChild,age=row.created_at?elapsed(row.created_at):"New";
      if(stamp.textContent!==age)stamp.textContent=age;
      retained=true;
      return old;
    }
    const btn=node("div","lineitem"),copy=node("span","copy");
    btn.dataset.thread=row.thread;
    historyRowMarks.set(btn,JSON.stringify([row,identity,title]));
    const caption=node("strong","",title);
    if(row.thread.startsWith("group:")&&authoredDisplayName(row.title||"")){
      // A channel's authored punctuation and exact room marker are separate
      // text runs, while the complete visible caption remains unchanged.
      caption.replaceChildren(node("bdi","",channelTitle(row.title,row.thread.slice(6),"# ")));
      if(identity){const exact=node("bdi","",identity);exact.dir="ltr";caption.append(" · ",exact);}
    }
    copy.append(caption,node("small","",row.preview||"New conversation"));
    if(row.thread.startsWith("pair:"))caption.prepend("↔ ");
    for(const kind of ["stale","concluded","archived"]){
      if(row[kind])copy.append(node("span","chat-state "+kind,kind[0].toUpperCase()+kind.slice(1)));
    }
    const stamp=node("small","",row.created_at?elapsed(row.created_at):"New");
    if(row.created_at)stamp.dataset.workConversationAt=row.created_at;
    btn.append(copy,stamp);
    const privateTitle=privateRows.get(row.thread)?.title;
    selectableButton(btn,e=>{
      if(!historyOpen())return;
      if(conversation()===row.thread){
        if(privateTitle!==undefined)chat.markPrivate(row.thread,identity,privateTitle);
        closeHistory();return;
      }
      const reason=switchReason();
      if(reason){historyNotice(reason);$("history-notice").scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});return;}
      if(!canLeaveChat())return;
      closeHistory(false);
      if(row.thread.startsWith("pair:"))showConversation(row,false,null,identity);
      else showConversation(identity?{...row,identity}:row);
      returnHistory=row.thread;
      if(!e.detail)chat.focusComposer();
    });
    return btn;
  });
  // A retained local filter can reopen on an incomplete unfiltered page.
  // An empty slice cannot establish that no older matching chats exist.
  const pageScope=!filterRemote&&(next.more_threads||chatPage>1)?" on this page.":".";
  const empty=({archived:"No archived channels.",stale:"No stale channels.",dm:"No direct conversations"+pageScope,
      group:"No channel conversations"+pageScope,pair:"No conversations between agents"+pageScope})[chatKind]||"Team chats will appear here.";
  if(retained&&reordered){
    const current=new Set(rows);
    for(const old of previous)if(!current.has(old))old.remove();
    const held=rows.indexOf(focused);
    if(held>=0){
      // Move surrounding rows, never the exact focused reader itself.
      for(let i=held-1,after=focused;i>=0;i--){
        const row=rows[i];
        if(row.nextElementSibling!==after)list.insertBefore(row,after);
        after=row;
      }
      for(let i=held+1,before=focused;i<rows.length;i++){
        const row=rows[i];
        if(row.previousElementSibling!==before)list.insertBefore(row,before.nextElementSibling);
        before=row;
      }
    }else for(const [i,row] of rows.entries()){
      if(list.children[i]!==row)list.insertBefore(row,list.children[i]||null);
    }
  }else if(retained){
    for(const [i,row] of rows.entries()){
      const old=previous[i];
      if(old===row)continue;
      if(old)old.replaceWith(row);else list.append(row);
    }
    while(list.children.length>rows.length)list.lastElementChild.remove();
  }else if(historyFilterRead?.loading.parentNode===list){
    // Keep the exact loading root connected while the accepted result
    // arrives. The usual loading layout remains unchanged until settlement.
    list.append(...(rows.length?rows:[node("p","empty",empty)]));
  }else list.replaceChildren(...(rows.length?rows:[node("p","empty",empty)]));
  finishHistoryFilter(rows.length,empty);
  $("chat-back").hidden=chatPage===1;
  $("chat-more").hidden=maxChats>=filtered.length&&!next.more_threads;
  $("chat-more").dataset.older=String(!!next.more_threads&&maxChats>=filtered.length);
  text("chat-more",maxChats>=filtered.length&&next.more_threads?"Older conversations":"Show more");
  const retiredPager=prior&&keep&&focused===$("chat-more")&&focused.hidden;
  if(hiddenFocus||retiredPager)
    restoreHistoryFocus(retiredPager&&rows.at(-1)||$("chat-filter").querySelector('[aria-pressed="true"]'));
  if(keep&&(document.activeElement===document.body||retained&&rows.includes(focused)&&document.activeElement===focused)){
    const current=focused.isConnected?focused:rows.find(b=>b.dataset.thread===focused.dataset.thread);
    if(current&&document.activeElement!==current)current.focus({preventScroll:true});
    if(current&&top>=0&&top<innerHeight)dialog.scrollTop+=current.getBoundingClientRect().top-top;
    // A surviving focused row can grow after an otherwise stationary read.
    // Preserve a deliberately clipped row, but reveal one previously visible.
    if(current&&focused.dataset.thread&&visible&&document.activeElement===current){
      const innerTop=bounds.top+dialog.clientTop,clipTop=Math.max(0,innerTop),clipBottom=Math.min(innerHeight,innerTop+dialog.clientHeight);
      const fresh=current.getBoundingClientRect();
      if(rect.top>=clipTop&&rect.bottom<=clipBottom&&fresh.height>0&&fresh.height<=clipBottom-clipTop){
        const delta=fresh.top<clipTop?Math.floor(fresh.top-clipTop):fresh.bottom>clipBottom?Math.ceil(fresh.bottom-clipBottom):0;
        if(delta)dialog.scrollTop+=delta;
      }
    }
    if(!current)restoreHistoryFocus($("chat-filter").querySelector('[aria-pressed="true"]'));
  }
  if(revealChats){
    revealChats=false;
    // A pending return or page owns focus only until the reader moves it.
    const paged=focused===$("work-history-title")||focused.id==="history-retry";
    const target=returned?rows.find(row=>row.dataset.thread===focusHistory):paged?rows[0]:null;
    focusHistory=null;
    if(returned||paged){
      dialog.scrollTop=0;
      const next=target||$("chat-filter").querySelector('[aria-pressed="true"]');
      next?.focus({preventScroll:true});next?.scrollIntoView({block:"nearest"});
    }
  }
  retireReading?.();
}
for(const b of $("chat-filter").children)b.onclick=()=>{
  if(!historyOpen())return;
  clearHistoryFilter();
  focusHistory=null;
  for(const item of $("chat-filter").children)item.setAttribute("aria-pressed",String(item===b));
  chatKind=b.dataset.kind;maxChats=6;
  if(!briefing||filterRemote||chatPage>1||briefing.more_threads||["archived","stale"].includes(chatKind)){
    filterRemote=!!chatKind;
    changePage(1,b);return;
  }
  const next=briefing;briefing=null;drawBriefing(next);
};
const projectPagePending=()=>$("initiatives").hasAttribute("aria-busy");
function loadProjectPage(){
  const list=$("initiatives");
  list.setAttribute("aria-busy","true");
  list.replaceChildren(showProgress(node("p","empty"),"Loading…","Still loading work items…"));
}
function changeProjectPage(next,passive=false,keyboard=false){
  // Explicit keyboard paging hides its own focused control too. Use the
  // same exact reader handoff as a passive page retirement.
  const pagerHandoff=passive||keyboard?captureWorkPager():null;
  historyWork=null;
  projectPage=next;maxWork=6;version++;
  // A passive empty-page fallback is not a new page-navigation gesture.
  // Keep an earlier explicit request, but never give the refresh ownership.
  // A fallback of an unresolved project page still has a current
  // requested page, but it must not inherit a new reveal entitlement.
  if(!passive||projectPagePending())titleProjectPage();
  if(!passive){
    clearProjectRevealFocus();
    // A previous failed page's retry cannot own a different page turn.
    clearWorkRetryOwner();$("workspace-notice").querySelector("[data-work-retry]")?.remove();
  }
  briefing=null;
  loadProjectPage();
  // The previous page is known before the response. Keep that escape
  // available and the list in place while the requested page loads.
  $("project-back").hidden=projectPage===1;
  $("show-more").hidden=true;
  pagerHandoff?.();
  const title=$("initiatives-title"),handedOff=keyboard&&pagerHandoff;
  if(!passive&&(!handedOff||document.activeElement===title)){
    // The keyboard visit ends on blur. A pointer turn leaves focus alone,
    // so the next focus choice ends its reveal. Both respect reader travel.
    const owner=projectRevealFocus=new AbortController();
    owner.reader=watchReaderScroll({events:document,scrollEvents:window,
      focused:()=>document.activeElement,position:()=>scrollY,
      limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight)});
    owner.signal.addEventListener("abort",()=>owner.reader.close(),{once:true});
    (handedOff?title:document).addEventListener(handedOff?"blur":"focusin",clearProjectRevealFocus,
      {capture:true,once:true,signal:owner.signal});
  }
  refresh();
}
$("project-back").onclick=e=>changeProjectPage(Math.max(1,projectPage-1),false,e.isTrusted&&e.detail===0);
$("show-more").onclick=e=>{
  if(!briefing)return;
  const count=projectPage===1?briefing.items.length:briefing.items.filter(i=>i.category==="Project").length;
  if(maxWork>=count&&briefing.more_projects){changeProjectPage(projectPage+1,false,e.isTrusted&&e.detail===0);return;}
  const previous=maxWork,focused=document.activeElement===$("show-more");
  maxWork+=10;const next=briefing;briefing=null;drawBriefing(next);
  if(focused){
    const first=$("initiatives").children[previous]?.querySelector(":scope > strong");
    if(first){first.tabIndex=-1;focusWorkRead(first,true);}
  }
};
function changePage(next,filter=null){
  chatPage=next;maxChats=12;version++;revealChats=true;
  historyLoading(filter);
  refresh(undefined,false,undefined,true);
}
$("chat-back").onclick=()=>changePage(Math.max(1,chatPage-1));
$("chat-more").onclick=()=>{
  if(!briefing)return;
  if($("chat-more").dataset.older==="true"){changePage(chatPage+1);return;}
  const previous=maxChats,focused=document.activeElement===$("chat-more");
  maxChats+=12;const next=briefing;briefing=null;drawBriefing(next);
  if(focused){
    const first=$("conversations").children[previous];
    first?.focus({preventScroll:true});first?.scrollIntoView({block:"nearest"});
  }
};
$("remote-chat").onclick=$("ask-aster").onclick=()=>{inspect(coordinatorId());$("draft").focus();};
function clearCalendarTagSelection(tag){
  const selection=getSelection();
  if(selection?.anchorNode&&selection.focusNode&&tag.contains(selection.anchorNode)&&tag.contains(selection.focusNode))selection.removeAllRanges();
}
function selectCalendarTag(event){
  if(event.defaultPrevented||!event.isTrusted||event.isComposing||event.keyCode===229||event.altKey||event.ctrlKey||event.metaKey||event.shiftKey||event.key!=="Enter")return;
  const selection=getSelection();if(!selection)return;
  event.preventDefault();
  const range=document.createRange();range.selectNodeContents(event.currentTarget);selection.removeAllRanges();selection.addRange(range);
}
$("calendar-tag").addEventListener("keydown",selectCalendarTag);
let calendarCopyReader;
function calendarTag(value=""){
  // Copy only the exact tag from this private read. It is independent of
  // connector health and does not grant admission or start voice.
  const panel=$("calendar-invite"),tag=$("calendar-tag"),button=$("copy-calendar-tag"),status=$("calendar-copy-status"),profile=$("person-more");
  if(typeof value!=="string")value="";
  const person=selected;
  // The current private tag is the destination of this press, not just
  // an unchanged button label. A replacement requires a fresh press.
  setButtonDestination(button,value?JSON.stringify([person,value]):null);
  if(tag.textContent===value)return;
  const focused=document.activeElement===status||!value&&(document.activeElement===button||document.activeElement===tag);
  const parked=value&&document.activeElement===status&&calendarCopyReader&&!calendarCopyReader.beforeApply();
  calendarCopyReader?.close();calendarCopyReader=null;
  clearCalendarTagSelection(tag);
  tag.textContent=value;
  panel.hidden=!value;
  status.textContent="";
  button.disabled=!value;
  if(focused){
    const next=value?button:$("side-close");
    if(next.getClientRects().length){
      const focus=()=>next.focus({preventScroll:true});
      if(parked)channelMotion.park(next,focus);else focus();
    }
  }
  button.onclick=!value?null:async function copy(){
    const current=()=>button.onclick===copy&&currentMember()===person&&!document.hidden&&$("detail").open&&
      !profile.hidden&&Date.now()<session.expires_at*1000;
    if(!current()||button.disabled)return;
    const reader=calendarCopyReader=ownedReader(button,{port:profile,current});
    status.textContent="Copying…";
    const pending=()=>{button.disabled=true;};
    if(reader)reader.park(status,pending);else pending();
    let receipt="Copied";
    try{await navigator.clipboard.writeText(value);}
    catch{receipt="Select the tag (Tab, then Enter) to copy it manually.";}
    if(button.onclick!==copy){reader?.close();return;}
    reader?.beforeApply();
    button.disabled=false;
    status.textContent=receipt;
    const returning=document.activeElement===status;
    let preserve=false;
    reader?.handoff(button,()=>{
      preserve=true;
      // The returned Copy control now shares the profile resize watcher.
      // A parked receipt remains the same parked reading visit.
      channelMotion.park(button,()=>{});
    });reader?.close();
    // Keep the existing whole-tag reveal when it fits the stationary
    // reader, never at the expense of a later deliberate focus or scroll.
    if(returning&&document.activeElement===button&&!preserve){
      const placement=elementPlacement(panel);
      if(placement&&placement.rect.height<=placement.clip.bottom-placement.clip.top)
        panel.scrollIntoView({block:"nearest",behavior:"instant"});
    }
    if(calendarCopyReader===reader)calendarCopyReader=null;
  };
}
function clearSchedule(){
  clearTimeout(calendarTimer);
  const focus=document.activeElement,close=$("side-close");
  // A retired member's private history stays open, but their Meet
  // disclosure disappears. Keep its focused reader on a safe exit.
  const retiring=owner()&&!retired&&selected&&!thread&&!roster.has(selected)&&
    $("detail").open&&$("meet-video").contains(focus);
  memberDetails=null;
  meetVideo.show(null);
  chat.previews(false);
  calendarTag();
  for(const id of ["member-calendar","member-meet","member-voice-note"]){
    $(id).hidden=true;
    text(id,"");
  }
  if(retiring&&[focus,document.body].includes(document.activeElement))
    (elementPlacement(close)?.full?close:$("close")).focus({preventScroll:true});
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
  const title=typeof next.item.title==="string"?authoredDisplayName(next.item.title.trim()):"";
  const label=title&&!/https?:\/\/|www\.|meet\.google\.com|@/i.test(title)?title:"Invitation";
  let meet=meetHealth(calendar.meet_connector);
  if(hasMeet)meet=calendar.meet_connector==="checked"?"Meet connector checked in. See attendance below.":
    "Meet connector needs attention. See current attendance below.";
  else if(calendar.meet_connector==="checked"&&next.start<=now)
    meet="Meet connector checked in. No current Meet invitation is confirmed for this member.";
  return ["Calendar · "+invitationTime(next.item,next.start,stamp)+" · "+label,meet];
}
// Keep the full name for assistive technology. Prefer the longest clear
// destination that fits the reader at the user's chosen text size.
let profileLabels=[];
function fitProfileWork(){
  const height=channelReader.clientHeight;
  if(!height||profileWork.hidden)return;
  for(const label of profileLabels){
    statusText(profileWork,label);
    if(profileWork.offsetHeight<=height)break;
  }
  followChannelAction();
}
function profileAssignment(task){
  // Age, exact current key and authored title are independent display fields.
  // A title can contain any apparent suffix; never infer identity from it.
  const line=$("profile-assignment");
  const marker=line.querySelector(":scope > [data-assignment-marker]");
  const key=task?.key||"";
  const age=task?(task.active?"Assigned":"Last task")+" · "+elapsed(task.at)+(key?" · ":""):"";
  const update=(field,value)=>{
    if(field.data===value)return;
    const restore=prepareProfileFieldChange(field);
    field.data=value;restore?.();
  };
  if(task){
    if(!line.firstChild){
      const identity=node("span");
      identity.dataset.assignmentMarker="";
      const exact=node("bdi");exact.append(key);identity.append(exact);
      line.append(age,identity," ",task.title);
    }else{
      update(line.firstChild,age);
      update(marker.lastChild.firstChild,key);
      update(line.lastChild,task.title);
    }
  }else if(line.firstChild){
    for(const child of line.childNodes)prepareProfileFieldChange(child);
    line.replaceChildren();
  }
  profileLabels=!task?["View tasks","Tasks"]:task.active?
    ["View assigned task","Assigned task","Task"]:["View last task","Last task","Task"];
  const [label]=profileLabels;
  setButtonDestination(profileWork,JSON.stringify([selected,task?.key,label]));
  if(profileWork.ariaLabel!==label){
    profileWork.ariaLabel=label;
    statusText(profileWork,label);
    fitProfileWork();
  }
}
function memberStatus(){
  // Keep visible reports in place when the description or task above them
  // changes while the reader is scrolling away from the focused shortcut.
  const reports=$("reports"),at=document.activeElement===profileWork&&channelMotion.focused()&&elementPlacement(reports);
  // A calendar or call update can push a visible disclosure out of view.
  const action=profileAction();
  const follow=action?.matches("summary:focus-visible")&&elementPlacement(action)?.full;
  updateMemberStatus();
  if(follow&&document.activeElement===action)followChannelAction();
  const shift=at?.visible?reports.getBoundingClientRect().top-at.rect.top:0;
  if(shift)channelReader.scrollTop+=shift;
}
// The workspace warning sits outside the active Profile dialog.
function profileStale(stale){
  const cue=$("profile-stale"),hidden=!(stale&&selected&&!thread);
  if(cue.hidden!==hidden)cue.hidden=hidden;
}
function updateMemberStatus(){
  profileStale($("alert").dataset.offline);
  const p=roster.get(selected);
  portraits.show(p);
  $("profile-methods").hidden=!(apps&&owner()&&!thread&&p);
  if(!thread&&!p&&selected&&profileDescriptionMember===selected){
    // The history can stay open. Retire the selected passage before its
    // assignment or reports disappear, only on the member's withdrawal.
    const box=$("description"),selection=profileSelection(box);
    if(selection?.getRangeAt(0).intersectsNode(box))selection.removeAllRanges();
    profileDescriptionMember=undefined;
  }
  profileAssignment(owner()&&!thread?p?.assignment:null);
  if(thread||!p)return clearSchedule();
  drawMemberDescription(p);
  if(!owner()||retired||memberDetails?.member!==p.id)return clearSchedule();
  calendarTag(p.independent?memberDetails.calendarTag:"");
  $("member-voice-note").hidden=false;
  statusText($("member-voice-note"),memberDetails.voiceUnavailable?
    "Private calls unavailable. Messages still work."+ (meetAllowed()?" Meet has its own connection.":" Check the agent’s voice connection and Studio’s relay setup."):memberDetails.avatar&&voiceAllowed()?
    (memberDetails.voiceProvider==="anam"?"Anam":"The agent’s own renderer")+
      " handles call audio and the agent’s video. Studio does not save call transcripts. The agent or its providers may retain call media. Calls can incur charges.":
    memberDetails.sharedVoice?
    "Calls use the agent’s own voice connection. Studio does not save call transcripts. The agent or its providers may retain call media. Calls can incur charges." :
    "Private Studio voice is unavailable. Independent agents can opt in from their own worker."+
    (meetAllowed()?" Meet has its own connection.":""));
  updateCalendarStatus();
  meetVideo.show(session.voice?p:null,meetAllowed());
}
function updateCalendarStatus(){
  clearTimeout(calendarTimer);
  if(retired||!owner()||thread||memberDetails?.member!==selected||!roster.has(selected))return;
  const stamp=t=>new Date(t*1000).toLocaleString([],{dateStyle:"medium",timeStyle:"short"});
  const now=calendarNow();
  const calendar=memberDetails.calendar;
  const [invitation,meet]=invitationDetails(calendar,now,stamp,memberDetails.hasMeet);
  $("member-meet").hidden=!meet||!meetAllowed();
  statusText($("member-meet"),meetAllowed()?meet:"");
  $("member-calendar").hidden=!invitation;
  statusText($("member-calendar"),invitation);
  // Advance only already-received timed occurrences, not connector health or
  // actual attendance. No extra requests or inferred call state.
  if(!document.hidden&&calendar?.state==="checked"&&Array.isArray(calendar.invitations)){
    let next=Infinity;
    for(const item of calendar.invitations){
      const start=Date.parse(item?.start)/1000,end=Date.parse(item?.end)/1000;
      if(end>now&&end>start)next=Math.min(next,end,start>now?start:Infinity);
    }
    if(Number.isFinite(next))calendarTimer=setTimeout(advanceCalendarStatus,
      Math.min(2147483647,Math.ceil((next-now)*1000)));
  }
}
function advanceCalendarStatus(){
  const reports=$("reports"),at=document.activeElement===profileWork&&channelMotion.focused()&&elementPlacement(reports);
  const action=profileAction(),follow=action?.matches("summary:focus-visible")&&elementPlacement(action)?.full;
  updateCalendarStatus();
  if(follow&&document.activeElement===action)followChannelAction();
  const shift=at?.visible?reports.getBoundingClientRect().top-at.rect.top:0;
  if(shift)channelReader.scrollTop+=shift;
}
// The reporting line is a contact path, not a new permission. Both directions
// use the current roster and the existing conversation/draft guards.
function openRelatedMember(from,id,name,manager=false,focus=manager){
  const person=roster.get(from),related=roster.get(id);
  if(selected!==from||thread||retired||!$("detail").open||!person||related?.name!==name||
     (manager?person.manager_id!==id:related.manager_id!==from))return;
  if(owner()){
    const reason=switchReason();
    if(reason){text("receipt",reason);return;}
  }
  if(!canLeaveChat())return;
  inspect(id);
  if(focus){
    if(owner())chat.focusComposer();
    else $("close").focus({preventScroll:true});
  }
}
const profileActivity=node("span","profile-activity"),reportingLine=node("span");
let profileDescriptionMember;
function profileSelection(box){
  const reader=$("person-more")||box,selection=document.getSelection();
  return selection?.rangeCount===1&&!selection.isCollapsed&&reader.contains(selection.anchorNode)&&
    reader.contains(selection.focusNode)?selection:null;
}
// A boundary inside a changed field can still select only adjacent prose.
// Move that empty contribution to the safe outer boundary before the
// field changes; the surviving passage and native direction stay intact.
function prepareProfileFieldChange(field){
  const selection=profileSelection(field),range=selection?.getRangeAt(0);
  if(!range)return;
  if(range.intersectsNode(field)){
    const part=range.cloneRange();
    if(!field.contains(part.startContainer))part.setStartBefore(field);
    if(!field.contains(part.endContainer))part.setEndAfter(field);
    if(part.toString()){selection.removeAllRanges();return;}
  }
  const start=field.contains(range.startContainer),end=field.contains(range.endContainer);
  // Native selection can already be normalized to the exact sibling
  // boundary after a previous change. It still needs a post-write restore.
  const parent=field.parentNode,adjacent=parent&&(
    range.startContainer===parent&&parent.childNodes[range.startOffset-1]===field||
    range.endContainer===parent&&parent.childNodes[range.endOffset]===field);
  if(!start&&!end&&!adjacent)return;
  const backward=selection.anchorNode===range.endContainer&&selection.anchorOffset===range.endOffset;
  const next=range.cloneRange();
  if(start)next.setStartAfter(field);
  if(end)next.setEndBefore(field);
  // Directly mutating the live Range can reverse a backward Selection.
  // Keep its original anchor/focus direction while moving only the empty edge.
  const restore=()=>{
    if(backward)selection.setBaseAndExtent(next.endContainer,next.endOffset,next.startContainer,next.startOffset);
    else selection.setBaseAndExtent(next.startContainer,next.startOffset,next.endContainer,next.endOffset);
  };
  if(start||end)restore();
  return restore;
}
function drawMemberDescription(person){
  const box=$("description"),manager=roster.get(person.manager_id);
  const same=profileDescriptionMember===person.id&&box.lastChild===profileActivity;
  profileDescriptionMember=person.id;
  const prior=box.querySelector("[data-manager]");
  // Sample the old keyboard stop before the new role or activity reflows it.
  const focused=document.activeElement===prior&&!!prior;
  const wasVisible=same&&focused&&prior.dataset.from===person.id&&prior.matches(":focus-visible")&&elementPlacement(prior)?.full;
  const role=rosterRole(person),suffix=" · "+(activityLabel(person)||lastActivity(person));
  const keep=same&&prior&&prior.dataset.from===person.id&&prior.dataset.manager===manager?.id;
  const label=manager&&rosterContact(manager);
  // Keep the role and activity mounted independently. A new reporting line
  // changes an existing selection only when it crosses the insertion point.
  const selection=same?profileSelection(box):null,range=selection?.getRangeAt(0);
  if(range){
    if(!prior&&manager&&range.intersectsNode(box.firstChild)&&range.intersectsNode(profileActivity))
      selection.removeAllRanges();
    else{
      if(box.firstChild.data!==role)prepareProfileFieldChange(box.firstChild);
      if(profileActivity.textContent!==suffix)prepareProfileFieldChange(profileActivity);
      if(prior&&!keep)prepareProfileFieldChange(reportingLine);
      else if(keep&&prior.textContent!==memberDisplayName(label))prepareProfileFieldChange(prior);
    }
  }
  if(profileActivity.textContent!==suffix)profileActivity.textContent=suffix;
  if(!same)box.replaceChildren(role,profileActivity);
  else if(box.firstChild.data!==role)box.firstChild.data=role;
  if(manager){
    const contact=keep?prior:node("button","quiet manager-contact");
    setMemberName(contact,label);
    contact.ariaLabel=(owner()?"Message manager ":"Open manager profile ")+label;
    contact.onclick=()=>{if(box.contains(contact))openRelatedMember(person.id,manager.id,manager.name,true);};
    if(keep){
      if(wasVisible&&document.activeElement===prior)revealChannelAction(prior);
      return;
    }
    contact.type="button";contact.dataset.manager=manager.id;contact.dataset.from=person.id;
    reportingLine.replaceChildren(" · Reports to ",contact);
    if(!same||!prior)profileActivity.before(reportingLine);
  }else reportingLine.remove();
  if(focused){
    box.tabIndex=-1;box.focus({preventScroll:true});
    if(wasVisible&&document.activeElement===box){
      const at=elementPlacement(box);
      // A shorter caption can leave the neutral focus entirely above the
      // reader. Keep a visible part of an oversized caption, not a jump.
      if(at&&(!at.visible||!at.full&&at.rect.height<=at.clip.bottom-at.clip.top))
        revealChannelAction(box);
    }
  }
}
// The exchange is historical and read-only. Its current participants can
// still be contacted individually, through the same guarded owner chat path.
function drawPairContacts(source){
  const box=$("reports"),existing=new Map([...box.querySelectorAll("button[data-pair-contact]")].map(b=>[b.dataset.pairContact,b]));
  box.dataset.pairSource=source;
  const desired=source.split(":").slice(1).flatMap(id=>{
    const person=roster.get(id),label=person&&memberContact.label(id,person.name);
    if(!label)return [];
    const b=existing.get(id)||node("button","sub");
    b.type="button";b.dataset.pairContact=id;
    setMemberName(b,"Message "+label);
    b.onclick=()=>{
      if(thread!==source||!b.isConnected||!memberContact.label(id,person.name))return;
      const back=returnHistory===source,problem=openMemberContact(id,false);
      if(problem)text("receipt",problem);
      else if(back&&selected===id)returnHistory=source;
    };
    return [b];
  });
  const keep=new Set(desired),focused=document.activeElement;
  for(const child of [...box.children])if(!keep.has(child))child.remove();
  desired.forEach((b,i)=>{if(box.children[i]!==b)box.insertBefore(b,box.children[i]||null);});
  if([...existing.values()].includes(focused)&&!keep.has(focused))$("profile-toggle").focus({preventScroll:true});
}
function drawReports(id){
  const box=$("reports"),reports=directReports(id),focused=document.activeElement;
  const existing=new Map([...box.querySelectorAll("button[data-report]")].filter(b=>b.dataset.from===id).map(b=>[b.dataset.report,b]));
  const owned=existing.get(focused?.dataset.report)===focused;
  const reveal=owned&&focused.matches(":focus-visible")&&elementPlacement(focused)?.full&&!channelMotion.focused();
  const desired=reports.length?[box.querySelector("h3")||node("h3","","Direct reports"),...reports.map(person=>{
    const label=rosterContact(person);
    let b=existing.get(person.id),restore;
    if(!b){
      b=node("button","sub");b.type="button";b.dataset.report=person.id;b.dataset.from=id;
    }else if(b.textContent!==memberDisplayName(label))restore=prepareProfileFieldChange(b);
    setMemberName(b,label);restore?.();
    b.onclick=e=>openRelatedMember(id,person.id,person.name,false,!e.detail);
    return b;
  })]:[];
  const keep=new Set(desired);
  for(const child of [...box.children])if(!keep.has(child)){
    prepareProfileFieldChange(child);
    child.remove();
  }
  // Reorder around keyboard focus rather than detaching its exact contact.
  let anchor=null;
  for(let i=desired.length-1;i>=0;i--){
    const child=desired[i];
    if(child!==focused&&(child.parentNode!==box||child.nextSibling!==anchor))box.insertBefore(child,anchor);
    anchor=child;
  }
  if(owned&&!keep.has(focused))channelReader.focus({preventScroll:true});
  else if(reveal&&document.activeElement===focused)revealChannelAction(focused);
}
function inspect(id,cursor=null){
  const p=roster.get(id);if(!p)return;
  returnChannel=null;returnHistory=null;
  resetThread();
  selected=id; version++;pendingPost=null;messageCursor=cursor;$("pages").hidden=true;
  chat.begin({title:p.name,sub:rosterRole(p),person:true,owner:owner(),independent:p.independent});
  tools.begin();
  chat.presence(roster,selected,thread,rosterLabels);
  memberStatus();
  drawReports(id);
  $("draft").value="";$("chat").hidden=!owner();
  $("messages").replaceChildren(); $("recent").replaceChildren(); text("receipt","");
  refreshComposer();
  openConversation();
}
function canLeaveChat(){
  if(tools.busy())return false;
  const response=privateResponse(),draft=response||chat.hasDraft()||tools.hasDraft();
  const warning=tools.uncertain()?"Delivery of your thread reply is unconfirmed. ":"";
  if(draft&&busy&&pendingPost?.dispatched)return confirm(warning+"Your message may still be delivered. Close this chat and discard any unsaved edits?");
  if(warning||pendingPost?.uncertain)return confirm(warning+(pendingPost?.uncertain?"Message delivery is unconfirmed. ":"")+
    (response||chat.hasDraft()||profileEdits()?"Leave without checking and discard unsaved edits?":"Leave without checking delivery?"));
  if(guidance.editing())return confirm("Leave this chat and discard unsaved profile and message drafts?");
  if(response){
    if(!confirm("Discard unsent private responses and other unsaved edits in this chat?"))return false;
    parkPlain();
    return true;
  }
  return !draft||parkPlain()||confirm(plainDrafts.has(conversation())?
    "Discard this draft? Your earlier draft will still be here when you reopen this chat.":"Discard the unsent draft?");
}
// Leaving the page also loses edits behind a dialog and parked conversations.
// Ask once for all of them, keeping the normal unload warning until consent.
function canLeaveWorkspace(question,formDraft=false){
  if(tools.busy())return false;
  const warning=(tools.uncertain()?"Delivery of your thread reply is unconfirmed. ":"")+
    (pendingPost?.uncertain?"Message delivery is unconfirmed. ":"");
  if((formDraft||warning||pendingPost||chat.hasDraft()||tools.hasDraft()||profileEdits()||
      plainDrafts.size||hasWorkspaceDraft())&&!confirm(warning+question))return false;
  window.removeEventListener("beforeunload",draftWarning);
  return true;
}
function canConfirmAccount(formDraft=false){
  return owner()&&!retired&&!busy&&canLeaveWorkspace("Discard unsaved edits and drafts to confirm your account?",formDraft);
}
function leaveChat(back=true){
  if(!canLeaveChat())return;
  const previousHistory=back&&returnHistory;returnHistory=null;
  selected=null;version++;pendingPost=null;
  $("messages").replaceChildren();$("recent").replaceChildren();$("reports").replaceChildren();
  returnChannel=null;rail.clear();resetThread();$("detail").close();
  // Reset the dialog and search results, but keep the authorized launcher.
  // Opening a conversation can invalidate a pending briefing. Resume an
  // interrupted Work view now instead of waiting for the next poll.
  if(!retired&&session)rail.update();
  if(teamTask){
    delete $("detail").dataset.teamTask;
    if(back&&!previousHistory&&teamTaskAllowed()){
      taskDialog.showModal();teamReader.resume();
    }else closeTeamTask(false);
  }
  // Explicit Team navigation is a destination, not Back to Find.
  if(back||!returnMemberFocus?.restore)restoreMemberFocus(returnMemberFocus,true);
  returnMemberFocus=null;
  if(previousHistory&&historyAllowed()){openHistory(previousHistory);return;}
  if(view==="activity"&&!briefing&&owner()&&session.briefing)readView();
  board.draw();board.refresh();
}
$("close").onclick=leaveChat;
$("detail").oncancel=e=>{e.preventDefault();if(!rail.back()&&!tools.collapse(true))leaveChat();};
document.addEventListener("click",event=>{
  if(event.defaultPrevented||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
  const link=event.target.closest?.("a[href]");
  if(!link||link.target&&link.target!=="_self"||link.origin!==location.origin)return;
  if(link.pathname==="/signin.html"&&new URLSearchParams(link.search).has("confirm")){
    if(!$(view)?.contains(link)||!canConfirmAccount())event.preventDefault();
  }else if(link.matches(".brand")&&!participant?.hasDraft()){
    // Participant messages already have their own browser unload warning.
    if(!canLeaveWorkspace("Discard unsaved edits and drafts to reload Studio?"))event.preventDefault();
  }
});
$("meet-video-confirm").onclick=$("call-renew").onclick=e=>{
  e.preventDefault();
  if(!selected||thread||!canConfirmAccount())return;
  // Only the roster ID travels through sign-in. Never store a private draft.
  location.assign("/signin.html?confirm=1#member="+encodeURIComponent(selected));
};
function openQuote(id,reply,returnLabel="Back to reply"){
  const box=$("messages");
  if(!owner()||retired||!box.contains(reply)||!Number.isSafeInteger(id+1)||id<=0)return;
  const post=messageAt(box,id);
  if(post)return focusMessage(post);
  // Keep only navigation state. Both pages are read with current access.
  const top=box.getBoundingClientRect().top,posts=[...box.querySelectorAll("article[data-message]")];
  const offset=reply.getBoundingClientRect().top-top;
  const pageStart=Number(posts.find(row=>row.getBoundingClientRect().bottom>top)?.dataset.message);
  const pageEnd=Number(posts.at(-1)?.dataset.message);
  openPage(id+1,[...pageTrail,{cursor:messageCursor,id:Number(reply.dataset.message),offset,pageStart,pageEnd,returnLabel}],
    null,false,{thread:conversation(),id,quote:true});
}
function openPage(cursor,trail=[],preferred=null,keyboard=false,target){
  // The history pager replaces only this log. Ask before changing the return
  // path or detaching a response, leaving other open readers untouched.
  if(apps?.canReplace($("messages"))===false)return false;
  if(target)inboxTarget=target;
  pageTrail=trail;
  meetRead=null;
  clearSchedule();
  text("latest","Back to latest");
  // Preserve the log height and the exact keyboard launcher before it
  // becomes inert. Quote and inbox routes own their own source focus.
  const v=version+1,member=selected,loading=loadingMessages();
  const current=()=>v===version&&member===selected&&cursor===messageCursor&&owner()&&!retired&&$("detail").open&&!document.hidden;
  const replace=()=>{
    chat.page();messageCursor=cursor;version++;
    if(!preferred)$("pages").inert=true;
    $("messages").replaceChildren(loading);
  };
  if(preferred)parkHistoryPage(preferred,keyboard?preferred:null,loading,current,replace);
  else{clearHistoryPager();replace();}
  requestHistory();
}
function setFormer(value){
  if(value){
    apps?.leave();
    // The read-only draft stays available for copying. Its controls disappear.
    if(document.activeElement?.closest("#send")&&document.activeElement!==$("draft"))focusMessages();
  }
  $("detail").classList.toggle("former",value);
  $("former-note").hidden=!value;
  $("draft").readOnly=value;
  disablePost(busy||value);
  if(value){
    chat.closePickers();
    guidance.reset();inspection.reset();portraits.show(null);
    clearSchedule();
    drawMeet();
  }
}
function refreshComposer(){
  chat.previewPost();
  $("post").title="Send";
}
let lastMeet=null,lastMeetMember=null,meetTimer,meetStale=false,meetRead=null,meetReadTimer;
function voiceAllowed(){
  return !memberDetails?.voiceUnavailable&&memberDetails?.member===selected&&memberDetails?.sharedVoice===true;
}
function meetAllowed(){
  return memberDetails?.member===selected&&memberDetails?.sharedMeet===true;
}
function liveVisit(){
  // Only a recent, displayed DM read can offer Live delivery. A delayed poll
  // or an old page cannot authorize a new visit.
  const now=Date.now();
  if(!meetRead||!meetAllowed()||meetRead.member!==currentMember()||messageCursor||
     document.hidden||!$("detail").open||$("meet-bar").hidden||
     $("alert").dataset.offline||now>=session.expires_at*1000||performance.now()>=meetRead.until||
     meetStale||voice.active()||lastMeet?.state!=="connected"||
     !Number.isSafeInteger(lastMeet.ends)||now>=lastMeet.ends*1000||
     typeof lastMeet.reference!=="string"||!/^[a-f0-9]{20}$/.test(lastMeet.reference)||
     meetRead.reference!==lastMeet.reference)return null;
  return lastMeet.reference;
}
function drawMeet(meet,stale=false){
  clearTimeout(meetTimer);
  // Retain only the exact last observation on this same owner DM when
  // a failed poll clears its current permissions. A fresh reported visit
  // may be withdrawing; liveVisit still separately requires permission.
  const prior=stale&&meet===lastMeet&&lastMeetMember===selected;
  if(retired||!owner()||thread||!roster.has(selected)||memberDetails?.member!==selected&&!prior)meet=null;
  lastMeet=meet||null;lastMeetMember=meet?selected:null;
  const expired=!!meet?.ends&&Date.now()>=meet.ends*1000;
  meetStale=stale||expired;
  if(meet?.ends&&!expired)
    meetTimer=setTimeout(()=>drawMeet(meet,true),meet.ends*1000-Date.now());
  if(["return","connected","connecting"].includes(meet?.state))voice.prepareTransfer();
  voice.meeting(meetStale?"loading":meet?.state);
  $("meet-bar").hidden=!meet;
  chat.showDelivery();
  const waiting=voice.active()&&["ready","return"].includes(meet?.state);
  const label=waiting?"waiting for your call to end":{offered:"invited",ready:"waiting to join",active:"connecting",return:"rejoining",decide:"disconnected",
    dropped:"checking connection",out:"out of call"}[meet?.state]||meet?.state;
  statusText($("meet-status"),!meet?"":meetStale?"Meet · status unconfirmed. Checking again.":"Meet · "+label);
}
function stoppedReceipt(ids){
  workReceipt(workKind(ids));
}
const recentReportKeys=new WeakMap();
function drawMessages(list,auth=session,readAt){
  if((thread?list.thread:list.member)!==selected)return;
  // A new audience review can shrink the log before chat.draw replaces
  // a focused row. Measure the action in the reader's original layout.
  const origin=document.activeElement;
  const visible=origin.matches("#messages :focus-visible")&&elementPlacement(origin)?.full?origin:null;
  const edited=edits.handoff(list,$("messages"));
  const pager=historyPager;historyPager=null;
  const retiring=retiringHistoryFocus(pager);
  // A passive recovery can also replace a focused Retry.
  if(!pager&&document.activeElement?.matches("#messages .read-retry button"))focusMessages();
  if(pager?.current())pager.reader?.beforeApply();else pager?.reader?.close();
  // Showing the first history controls shrinks the message pane. Capture
  // the reading position before that resize, including an owner at the end.
  const hidePages=!list.before&&!messageCursor;
  const restore=$("pages").hidden!==hidePages?rememberPosition($("messages")):null;
  const person=thread?null:roster.get(selected);
  if(!thread&&(list.role_brief||!messageCursor))guidance.draw(list.role_brief);
  if(thread)drawAudience(list,readAt);
  else inspection.show(person?.independent?selected:null);
  if(!thread){
    // Independent agents have no hosted preference record. Their own permission
    // comes from this private read, separately from any Calendar invitation.
    const voiceUnavailable=list.voice_provider==="unavailable"||
      list.voice===true&&list.voice_transport!=="worker_relay";
    const sharedVoice=!voiceUnavailable&&person?.independent&&auth.voice===true&&list.voice===true;
    const voiceProvider=list.voice_provider,avatar=list.voice_camera===true||voiceProvider==="anam";
    memberDetails=person?.independent?{
      member:selected,calendar:messageCursor?null:list.calendar,calendarTag:list.calendar_tag,hasMeet:!!list.meet,
      sharedVoice,sharedMeet:auth.voice===true&&list.meet_voice===true,avatar,voiceProvider,voiceUnavailable
    }:null;
    if(person&&auth.voice&&(!voiceAllowed()||!voice.active()))
      voice.select(voiceAllowed()?{...person,avatar,voiceProvider,voiceTransport:list.voice_transport}:null);
    memberStatus();
  }
  if(!thread)drawMeet(list.meet);
  chat.previews(person?.independent&&list.media_previews);
  refreshComposer();
  chat.presence(roster,selected,thread,rosterLabels);
  $("pages").hidden=hidePages;$("pages").inert=false;
  $("older").hidden=!list.before;
  $("latest").hidden=!messageCursor;
  const latest=messageCursor&&!waitingRoster&&!draftTouched&&plainDrafts.has(conversation())?
    "Back to latest · Draft":"Back to latest";
  if($("latest").textContent!==latest)text("latest",latest);
  const previous=pageTrail.at(-1);
  $("newer").hidden=!previous?.id&&!previous?.cursor;
  text("newer",previous?.returnLabel||"Newer");
  $("older").onclick=e=>openPage(list.before,[...pageTrail,{cursor:messageCursor}],$("older"),e.detail===0);
  $("newer").onclick=e=>{
    if(!previous)return;
    openPage(previous.cursor,pageTrail.slice(0,-1),previous.id?null:$("newer"),e.detail===0,
      previous.id?{thread:conversation(),...previous}:null);
  };
  $("latest").onclick=e=>openPage(null,[],$("latest"),e.detail===0);
  const last=list.reports?.[0],recent=$("recent"),title=recent.lastElementChild;
  // The latest report is independent of the current message page. Keep its
  // exact current title attached while unrelated reads update the history.
  const reportKey=owner()&&!thread&&last?.id!=null?
    JSON.stringify([session.email,selected,last.id,last.title,last.kind,last.created_at]):null;
  if(!reportKey||recentReportKeys.get(title)?.key!==reportKey){
    if(title)for(const child of recent.children)prepareProfileFieldChange(child);
    recent.replaceChildren();
    if(last){
      const heading=node("h3","","Latest report · "+elapsed(last.created_at)),body=node("p","",last.title);
      body.dir="auto";
      if(reportKey)recentReportKeys.set(body,{key:reportKey,at:last.created_at});
      recent.append(heading,body);
    }
  }
  if(inboxTarget?.thread===conversation()&&!waitingRoster){
    const {id,slot}=inboxTarget;
    // A busy chat can push even the row above the reply off the latest
    // page. Restore the original page edge to keep room on both sides.
    if(!messageCursor&&list.before&&(inboxTarget.pageStart||id)<list.before){
      if(openPage((inboxTarget.pageEnd||id)+1)===false)inboxTarget=null;
      return;
    }
    chat.draw(list,tools.decoratePosts);
    const post=messageAt($("messages"),id);
    const missing=slot===undefined?"This message is no longer available.":"This file is no longer available.";
    const unavailable=()=>inboxTarget.fromLink?chatLinkWarning(missing):text("receipt",missing);
    if((inboxTarget.quote||inboxTarget.fromLink)&&!list.items.some(i=>i.id===id&&!i.held))unavailable();
    else if(post&&slot!==undefined){
      if(!focusFile(post,inboxTarget,true,!inboxTarget.keepFocus))unavailable();
    }else if(post)focusMessage(post,inboxTarget.offset,!inboxTarget.keepFocus);
    else if(inboxTarget.keepFocus&&list.group&&list.items.some(i=>i.id===id&&i.discussion))
      chatLinkWarning("Open the thread to see this reply.");
    else if(!tools.focusReply(list,id,slot))unavailable();
    inboxTarget=null;
  }else{
    chat.draw(list,tools.decoratePosts,visible,restore);
  }
  if(pager?.reader&&pager.current()){
    // A disappearing action must not turn into its opposite on repeated Enter.
    // The nearby neutral pager group remains reachable even in short chats.
    const next=[pager.preferred,$("pages")].find(el=>el.getClientRects().length)||$("messages");
    if(next===$("messages"))next.tabIndex=-1;
    pager.reader.handoff(next);
  }
  if(retiring&&!retiring.isConnected&&pager.current()&&document.activeElement===document.body){
    const next=$("messages");next.tabIndex=-1;retireHistoryFocus(pager,retiring,next);
  }
  pager?.reader?.close();
  edited?.();
  syncChannelActions();
  tools.updateSide(list,readAt);
  apps?.check();
  inbox.seen();
  if(watching&&!messageCursor&&watching.member===selected){
    const {id,remaining,label}=watching;
    for(const item of list.items){
      if(thread&&(item.supersedes===id||item.id===id&&(item.held||item.superseded||item.superseded_by))){
        // A poll can beat the edit receipt. Hide the obsolete names now.
        // Only the exact save and its readback can name the new responders.
        if(edits.pending(id)){if(label)label.data="";return;}
        remaining.clear();
      }
      if(item.reply?.id===id||item.answers?.includes(id))remaining.delete(item.member_id);
    }
    if(list.group)for(const id of remaining)if(!list.group.members.includes(id))remaining.delete(id);
    // A busy group may have moved the entire exchange onto an older page.
    // The current window can no longer establish who is still expected to reply.
    if(thread&&list.before&&id<list.before)remaining.clear();
    if(label?.isConnected&&remaining.size){
      if(sharedPaused())stoppedReceipt([...remaining]);
      else showWaiting(watching);
    }
    if(!remaining.size||sharedPaused())stopWatching();
  }

}

// The conversation can render before the snapshot that advances state.now.
// Update the mounted heading with the other Profile ages on that snapshot.
function refreshReportAge(){
  const title=$("recent").lastElementChild,report=recentReportKeys.get(title);
  if(!report)return;
  const heading=title.previousElementSibling,label="Latest report · "+elapsed(report.at);
  if(heading.textContent===label)return;
  const restore=prepareProfileFieldChange(heading.firstChild);
  statusText(heading,label);
  restore?.();
}
function showWaiting({label,remaining}){
  const copy="Waiting for "+[...remaining].map(memberCaption).join(", ")+".";
  if(label.data!==copy)label.data=copy;
}
function editedReply(previous,current,responders){
  if(!thread||watching?.member!==selected||watching.id!==previous)return;
  if(!watching.label?.isConnected||!responders?.length||sharedPaused()||messageCursor)return stopWatching();
  watching.id=current;
  watching.remaining=new Set(responders);
  showWaiting(watching);
}
function stopWatching(){
  watching?.label?.remove();
  clearTimeout(watching?.timer);watching=null;
}
function staleMember(){
  clearSchedule();
  if(roster.get(selected)?.independent){
    // A failed read blocks new starts, but is not a revocation of a live call.
    voice.prepareTransfer();
    if(voice.active())voice.meeting("loading");else voice.select(null);
    chat.presence(roster,selected,thread,rosterLabels);
  }
  if(lastMeet)drawMeet(lastMeet,true);
}
async function readChat(user,signal){
  if(!owner()||!selected)return;
  const member=selected,room=thread,v=version,seq=++chatSequence,until=performance.now()+10000;
  const current=()=>!retired&&v===version&&seq>shownSequence&&member===selected&&owner();
  const cursor=messageCursor,attempt=channelChanges.get(room);
  const confirmFirst=cursor&&attempt&&seq>attempt.after&&attempt.phase!=="ready";
  let readAt;
  const read=async before=>{
    readAt=conversationReadOrder();
    const list=await api(room?"conversation":"messages",null,
      "&member="+encodeURIComponent(member)+(before?"&before="+before:""),false,signal);
    const group=list.group;
    if((room?list.thread:list.member)!==member||room?.startsWith("group:")&&
       (room!=="group:"+group?.id||!Number.isSafeInteger(group?.revision)))
      throw Error("Couldn’t confirm the conversation.");
    // Imported channels can be archived without a posting restriction.
    // A native restriction must be explicitly cleared by the new read.
    if(attempt&&(typeof group.status?.archived!=="boolean"||!group.status.checkpoint||
       typeof attempt.required==="boolean"&&typeof group.status.restore_required!=="boolean")||
       !consistentStatus(room,group?.status))
      throw Error("Couldn’t confirm the channel status.");
    return list;
  };
  let auth,list;
  try{
    // Check the latest messages once after a change, even if the reader
    // has paged back. Keep their cursor and display only the selected page.
    [auth,list]=await Promise.all([user,read(confirmFirst?null:cursor)]);
    if(confirmFirst){
      if(!current())return;
      const latest=list.group;
      list=await read(cursor);
      if(!sameAudience(latest,list.group)||latest.status.archived!==list.group.status.archived||
         latest.status.restore_required!==list.group.status.restore_required||
         latest.status.checkpoint!==list.group.status.checkpoint)
        throw Error("The channel changed. Check again.");
    }
    if(appLoad&&!apps)await readyCards(list);
  }catch(error){
    // A faster reply poll can already have replaced this read. Its older
    // transport failure must not mark the newly displayed chat offline.
    if(seq<shownSequence&&(!error.status||error.status>=500))return;
    if(current()){
      edits.unavailable(error);
      if(error.status===403||error.status===404||error.status===409){
        inboxTarget=null;
        forgetPlain(conversation());
        if(room?.startsWith("group:")){
          chat.channelIdentity("");
          retireChannelPage();
        }
      }
      shownSequence=seq;
      if(!thread)staleMember();
      acceptChannelRead(room,seq,null);
      chatUnavailable();tools.conversationFailed();
    }
    throw error;
  }
  if(!current()||!currentSession(auth,auth!==session)||!currentSession(session))return;
  shownSequence=seq;
  if(!acceptChannelRead(room,seq,list.group))return;
  clearTimeout(meetReadTimer);
  meetRead=!thread&&!messageCursor&&list.member===member&&list.meet?.state==="connected"?
    {member,reference:list.meet.reference,until}:null;
  if(meetRead){
    const remaining=Math.min(until-performance.now(),auth.expires_at*1000-Date.now());
    meetReadTimer=setTimeout(()=>{meetRead=null;chat.showDelivery();},Math.max(0,remaining));
  }
  drawMessages(list,auth,readAt);
  return member;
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

// Only this actually focused Work opening Retry owns its replacement.
// A reader moving away (even back later) releases that ownership.
let workRetryOwner=null;
function clearWorkRetryOwner(){
  const held=workRetryOwner;
  if(held){
    $("workspace-notice").removeEventListener("blur",held.moved);
    held.reader?.close();window.removeEventListener("resize",held.sample);
  }
  workRetryOwner=null;
}
function parkWorkRetry(retry){
  if(document.activeElement!==retry)return;
  clearWorkRetryOwner();
  const status=$("workspace-notice"),held={reveal:visibleWorkRead(retry),scroll:scrollY,version,
    moved:()=>{if(workRetryOwner===held)clearWorkRetryOwner();}};
  status.tabIndex=-1;status.focus({preventScroll:true});
  if(document.activeElement===status){
    workRetryOwner=held;status.addEventListener("blur",held.moved);
    // The same offset can be revisited while this exact read is pending.
    // Record real reader travel, not a layout anchor moving the page.
    const position=()=>({y:scrollY,w:innerWidth,h:innerHeight,top:status.getBoundingClientRect().top});
    let last=position();
    held.sample=()=>{
      const next=position();
      if(next.w===last.w&&next.h===last.h&&next.y!==last.y&&Math.abs(next.top-last.top)>.5)held.readerMoved=true;
      last=next;
    };
    held.reader=watchReaderScroll({events:document,scrollEvents:window,
      focused:()=>workRetryOwner===held&&held.version===version&&document.activeElement===status?status:null,
      position:()=>scrollY,limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight),sampled:held.sample});
    window.addEventListener("resize",held.sample);
  }
}
const workReadPending=()=>$("activity").hasAttribute("aria-busy")||projectPagePending()&&!historyOpen();
function takeWorkRetry(){
  if(view!=="activity"||!workReadPending()){clearWorkRetryOwner();return null;}
  const active=document.activeElement;
  if(active.matches("#workspace-notice [data-work-retry]"))parkWorkRetry(active);
  const held=workRetryOwner,status=$("workspace-notice");
  const owned=held&&held.version===version&&document.activeElement===status;
  const refocused=active===status&&status.querySelector("[data-work-retry]:disabled");
  if(owned){if(held.reader.snapshot())held.readerMoved=true;held.sample();}
  clearWorkRetryOwner();
  return owned?{reveal:held.reveal&&!held.readerMoved&&scrollY===held.scroll}:
    refocused?{reveal:false,retiredOnly:true}:null;
}
function returnWorkRetry(owned,target){
  const status=$("workspace-notice"),active=document.activeElement;
  if(!owned||![document.body,status].includes(active))return;
  // A deliberate later focus on the status has no old reveal entitlement.
  // Keep it if an error retains the status; otherwise avoid losing focus.
  if(owned.retiredOnly&&active===status&&status.getClientRects().length&&status.textContent)return;
  focusWorkRead(target,owned.reveal);
}
async function refresh(verified,overview=false,signal,skipMessages=false){
  if(retired||document.hidden)return;
  let pending=true,sharedScroll,retainAction;
  const seq=++refreshNumber, v=version, member=selected;
  const contactReader=owner()?(rail.watchContacts()||teamReader.watchContacts()||
    (view==="activity"?(tools.watchWorkContacts()||peers.watchContacts()):null)):null;
  const findReader=owner()?apps?.watchContacts():null;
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
    const messages=overview||skipMessages?null:readChat(auth);
    sharedScroll=watchSharedScroll();
    const snapshotStarted=performance.now(),snapshot=read("snapshot");
    // A slow briefing needn't stall an explicitly requested section.
    const early=!state&&view==="activity"&&owner()&&Promise.all([auth,snapshot]).then(([user,next])=>{
      if(!pending||v!==version||seq!==refreshNumber||!currentSession(user))return;
      adoptRoster(next,snapshotStarted);
      inbox.update(next.inbox);
      rail.update(contactReader);
    });
    const returning=historyOpen()&&document.activeElement===$("history-close")&&focusHistory;
    const [user,next,prefs,readMember,brief]=await Promise.all([auth,snapshot,
      owner()&&view==="settings"?read("settings"):null,
      messages,
      owner()&&session.briefing&&(view==="activity"||historyOpen())?read("briefing",(historyOpen()&&filterRemote?"&kind="+chatKind:"")+
        (historyOpen()&&chatPage>1?"&page="+chatPage:"")+(projectPage>1||historyOpen()&&chatPage>1?"&project_page="+projectPage:"")+
        (returning?"&thread="+encodeURIComponent(returning):"")):null,early]);
    if(retired||v!==version||seq!==refreshNumber)return;
    if(!currentSession(user))return;
    // A new goal or pause notice can move the focused launcher before
    // the board itself refreshes. Sample reader intent before rendering.
    if(teamEnabled)retainAction=board.retainAction();
    const scrollFocus=sharedScroll?.focused();
    stream.start();
    if(!early)adoptRoster(next,snapshotStarted);
    if(owner()&&apps?.changed(next.app_revision,findReader)&&overview&&selected)requestHistory();
    community.sync(view==="activity"&&user.community?user:null);
    if(member){
      if(!thread&&owner()&&!roster.has(member))setFormer(true);
      if(!thread){
        memberStatus();drawReports(member);refreshReportAge();
        if(readMember===member&&roster.has(member))restorePlain("dm:"+member);
      }
      refreshComposer();
      refreshReceipt();
    }
    learning.update(view,prefs?.shared_work);
    peers.update(contactReader);
    tools.update(view==="activity",overview,contactReader);
    if(taskDialog.open)teamReader.refresh(contactReader,overview);
    if(!early){
      inbox.update(next.inbox);
      rail.update(contactReader);
    }
    decisions.check(next.inbox,brief?.items);
    showWorkspace(user);
    const retryFocus=takeWorkRetry();
    if($("alert").querySelector(".opening-workspace"))notice();
    // The warning and the roster can both change height in one refresh.
    // Keep one reading position across both layout changes.
    const directoryFocus=teamDirectoryFocus();
    clearOfflineNotice();
    profileStale(false);
    // Local redraws also expire stale activity; only a successful current
    // snapshot may advance the workspace freshness clock. Stamp within the
    // existing render capture order so recovery keeps the reader anchored.
    const updatedAt=new Date().toLocaleTimeString([], {hour:"2-digit",minute:"2-digit",second:"2-digit"});
    render(scrollFocus,updatedAt,directoryFocus);
    lastWorkspaceUpdate=updatedAt;
    board.refresh();
    if(!owner()||!session.voice||!roster.has(selected))voice.select(null);
    if(prefs)drawSettings(prefs);
    if(brief){
      if(returning&&historyOpen()&&brief.thread_page&&brief.thread_page!==chatPage){
        // The reader may have released Back while this page was pending.
        // Fetch their original page instead of switching under a newer focus.
        if(focusHistory!==returning||document.activeElement!==$("history-close"))
          return refresh(undefined,false,undefined,true);
        chatPage=brief.thread_page;maxChats=12;
      }
      historyStale(false);drawBriefing(brief);
    }
    if(view==="activity"&&($("briefing").hidden||briefing)){
      $("activity").removeAttribute("aria-busy");
      $("activity").classList.remove("awaiting-knowledge");
      $("briefing").inert=false;
    }
    // An accepted empty project page may start an earlier-page read
    // without setting briefing. An owned Retry can return to its neutral
    // title now; a later focus change still wins before the next result.
    if(view==="activity"&&retryFocus&&!$("briefing").hidden&&!$("briefing").inert){
      const title=$("initiatives-title");title.tabIndex=-1;returnWorkRetry(retryFocus,title);
    }
    if(member&&waitingRoster&&waitingRoster.cursor===messageCursor)drawMessages(waitingRoster.list,session,waitingRoster.readAt);
    if(member)chat.presence(roster,member,thread,rosterLabels);
    if(pendingChatLink)return followChatLink();
    if(returnChannel&&view==="team"&&!selected&&owner())showConversation({thread:returnChannel,title:"Channel"});
    if(returnMember){
      const id=returnMember;returnMember=null;
      if(owner()&&session.voice&&view==="team"&&!selected&&roster.has(id))inspect(id);
    }
  }catch(e){
    if(seq!==refreshNumber||v!==version||retired)return;
    if(e.status===403&&currentUser){clean();location.reload();return;}
    if(teamEnabled)retainAction??=board.retainAction();
    board.cancel();
    if(owner())inbox.stale();
    if(taskDialog.open)teamReader.offline();
    historyFailed();
    learning.lock();
    if(view==="settings")waitForSettings(true);
    // A warning can push keyboard focus below the viewport even when
    // the directory itself does not redraw. Respect a parked reader.
    const control=directoryReaderControl();
    const prior=control&&!teamDirectoryFocus()?.moved&&elementPlacement(control);
    const freshness=lastWorkspaceUpdate?"Reconnecting… · Last updated "+lastWorkspaceUpdate:"Reconnecting…",sync=$("sync");
    if(sync.childNodes.length!==1||sync.firstChild.nodeType!==Node.TEXT_NODE||sync.firstChild.data!==freshness)text("sync",freshness);
    const retryFocus=takeWorkRetry();
    $("alert").dataset.offline="true";
    profileStale(true);
    const reconnect=lastWorkspaceUpdate?
      "Connection interrupted. The last update may be stale. Reconnecting…":
      "Connection interrupted before the first workspace update. Reconnecting…",copy=$("workspace-notice");
    if(copy.childNodes.length!==1||copy.firstChild.nodeType!==Node.TEXT_NODE||copy.firstChild.data!==reconnect)notice(reconnect);
    else updateNotices();
    // The accepted offline projection retires administration authority.
    // Reconcile its actual controls after the settings guard has changed.
    if(view==="settings")hosting.update();
    if(state&&(operatingRoster()||owner()&&state.members.some(hasActivitySignal))){
      expireRosterActivity();
      render();
      if(selected&&!thread){
        memberStatus();
        chat.presence(roster,selected,thread,rosterLabels);
      }
    }else renderWorkingCount();
    // A fractional strip edge can round either way. Never move the strip
    // or scroll the page farther than the control actually moved down.
    const inStrip=p=>p&&p.rect.left>=p.clip.left-1&&p.rect.right<=p.clip.right+1;
    if(inStrip(prior)&&prior.rect.top>=prior.clip.top&&prior.rect.bottom<=prior.clip.bottom&&
       directoryReaderControl()===control){
      const after=elementPlacement(control);
      const delta=inStrip(after)&&Math.ceil(Math.min(after.rect.bottom-after.clip.bottom,after.rect.top-prior.rect.top));
      if(delta>0)scrollBy({top:delta,behavior:"instant"});
    }
    if(view==="activity"&&workReadPending()){
      // A failed page has no current cards. Offer the existing exact Retry
      // and a real earlier-page escape, without reviving stale actions.
      if(projectPagePending()&&!historyOpen()){
        // The exact Retry owns its own return from here.
        clearProjectRevealFocus();
        titleProjectPage();
        $("project-back").hidden=projectPage===1;
        const copy=projectPage>1?"Could not load this page. Retry or go back.":"Could not load this page. Retry.";
        if($("initiatives").textContent!==copy)$("initiatives").replaceChildren(node("p","empty",copy));
      }
      const retry=node("button","quiet","Retry now");retry.dataset.workRetry="true";
      retry.onclick=()=>{parkWorkRetry(retry);retry.disabled=true;if(projectPagePending())loadProjectPage();refresh();};
      $("workspace-notice").append(" ",retry);returnWorkRetry(retryFocus,retry);
    }
  }finally{
    sharedScroll?.close();contactReader?.close();findReader?.close();
    pending=false;
    if(seq===refreshNumber&&!retired){
      retainAction?.();
      if(member)chat.showDelivery();
      const slower=stream.live()&&view!=="settings";
      if(!overview)tick=setTimeout(refresh,slower?(member?7000:12000):member?3500:5000);
    }
  }
}
function workspaceSectionDraft(target){
  return target!==view&&!retired&&hasWorkspaceDraft({changingSection:true});
}
function confirmSectionDiscard(){
  return confirm("Discard unsaved edits and drafts to leave this section?");
}
function clearChatLinkWarning(){
  $("chat").querySelector(":scope > .chat-link-warning")?.remove();
}
function chatLinkWarning(message){
  // A link warning must not replace a delivery receipt or audience review.
  if($("detail").open){
    clearChatLinkWarning();
    const status=node("small","chat-link-warning",message);
    status.setAttribute("role","status");
    $("messages").after(status);
  }else{
    notice(message);linkWarning=$("workspace-notice").firstChild;
  }
}
// A fragment selects a destination once. The ordinary account-specific
// history read still decides which events and reply ancestors are visible.
function followChatLink(){
  const visit=pendingChatLink;
  if(!visit||retired||document.hidden||visit.hash!==location.hash||!currentSession(session))return;
  pendingChatLink=null;
  const link=visit.link;
  if(!link)return chatLinkWarning("This chat link is invalid.");
  if(!owner()){
    if(!link.thread.startsWith("group:"))return chatLinkWarning("Only the owner can open private chats.");
    if(!channelsOnly()||!participant)return chatLinkWarning("This channel isn’t available to this account.");
    return participant.queueChatLink(link);
  }
  if(!hasRail())return chatLinkWarning("Chats aren’t available right now.");
  // An initial roster can arrive after the reader chose a different surface.
  if(document.activeElement!==visit.focus&&document.activeElement!==document.body||
     document.querySelector("dialog[open]:not(#detail)"))return;
  const reason=switchReason()||openTaskChat(link,true);
  if(reason)chatLinkWarning(reason);
}
function navigate(verified){
  if(!session||retired)return;
  clearChatCopy();
  participant?.clearLink();
  clearChatLinkWarning();
  if(linkWarning?.isConnected)notice();
  linkWarning=null;
  const hash=location.hash;
  pendingChatLink=hash.startsWith("#chat=")?{hash,link:parseChatLink(hash),focus:document.activeElement}:null;
  // A newer chat address owns the result even when invalid. Let an older
  // history read finish without taking focus or retiring the new warning.
  if(inboxTarget?.fromLink||pendingChatLink)inboxTarget=null;
  if(pendingChatLink){
    tools.cancelReplyJump();
    returnMember=returnChannel=routeFocus=null;
    if(owner()&&state&&!document.hidden)return followChatLink();
  }
  const invited=!owner()&&session.channels&&pendingChatLink?.link?.thread.startsWith("group:");
  let target=pendingChatLink?(invited?"channels":view):hash.slice(1);
  const route=routeFocus?.target===target?routeFocus:null,trigger=route?.focused?route.launcher:null;
  routeFocus=null;
  if(session?.role==="participant"){refresh(session);return;}
  if(!["team","activity"].includes(target)&&!(target==="channels"&&session?.channels)&&
     !(target==="settings"&&owner()))target="team";
  if(route?.confirmedFrom!==view&&workspaceSectionDraft(target)&&!confirmSectionDiscard()){
    pendingChatLink=null;
    workIntent=false;workReturning=false;
    if(target==="settings")clearSharing();
    history.replaceState(view==="activity"?workEntry():null,"","#"+view);
    if(document.activeElement===document.body&&trigger?.getClientRects().length)trigger.focus({preventScroll:true});
    return;
  }
  const prior=trigger||document.activeElement;
  const entry=history.state?.workDocument===workDocument?history.state:null;
  const outgoingFocus=target!==view&&$(view).contains(prior);
  if(target!=="activity")workIntent=false;
  if(target!==view){returnChannel=null;portraits.close();closeTeamTask(false);}
  if(channelsOnly()&&target!==view)closeChannels();
  version++;
  if(target!=="settings")clearSharing();
  if(view==="settings"&&target!==view){pool.reset();hosting.reset();}
  if(target==="settings")waitForSettings();
  const enteringWork=target==="activity"&&target!==view;
  if(enteringWork){
    if(entry?.workOrigin)
      workOrigin=entry.workOrigin;
    else
      workOrigin=route?.launcher===$("workspace-work")?view:"team";
    history.replaceState(workEntry(),"");
  }
  const traversingWork=!trigger&&target!==view&&([target,view].every(v=>v==="team"||v==="activity")||
    enteringWork&&view===workReturnTarget()||view==="activity"&&target===workReturnTarget());
  const returningFromWork=workReturning;
  workReturning=false;
  if(target!==view)closeHistory(false);
  if(target!==view){
    learning.leave();peers.clear();
    // History can change the section beneath an open conversation. Suspend
    // its rows only until the same thread and audience have been rechecked.
    tools.hide($("detail").open);
  }
  view=target;
  if(view!=="activity")community.clear();
  const heading={team:"The team",activity:"Work",channels:"Channels",settings:"Settings"}[view];
  text("heading",heading);
  $("workspace-work").hidden=view==="activity";
  $("workspace-work").firstChild.textContent="Work";
  $("work-back").hidden=view!=="activity";
  text("work-back","Back to "+({team:"Team",settings:"Settings"})[workReturnTarget()]);
  document.title=(view==="team"?"Team":heading)+" · Syscoin Studio";
  for(const b of document.querySelectorAll("[data-view]")){
    $(b.dataset.view).hidden=b.dataset.view!==view;
    if(b.dataset.view===view)b.setAttribute("aria-current","page");else b.removeAttribute("aria-current");
  }
  // A browser Back/Forward can change the underlying workspace while the
  // conversation and its draft remain open. Its exit must name that route.
  rail.route();
  if(state&&!channelsOnly())render();
  if(enteringWork){
    if($("alert").querySelector(".opening-workspace"))notice();
    prepareWork();
  }
  else if(!state&&view!=="activity")$("workspace").hidden=true;
  else if(state)showProgress($("sync"),"Updating…","Still updating…");
  // A link inside the old section disappears on
  // navigation. Keep keyboard users oriented at the new heading. Persistent
  // navigation controls retain their own focus.
  if(document.activeElement===document.body||document.activeElement===prior){
    // Following a fragment can scroll the new section above its own
    // navigation. Reveal the control only if it still owns focus.
    const launcher=returningFromWork?$("workspace-work"):
      enteringWork&&trigger===$("workspace-work")?$("work-back"):trigger;
    if(launcher?.getClientRects().length){
      launcher.focus({preventScroll:true});
      if(document.activeElement===launcher)launcher.scrollIntoView({block:"nearest",behavior:"instant"});
    }
    else if(traversingWork&&document.activeElement===document.body&&state){
      const launcher=$(enteringWork?"work-back":"workspace-work");
      if(launcher.getClientRects().length){
        launcher.focus({preventScroll:true});launcher.scrollIntoView({block:"nearest"});
      }
    }
    else if(outgoingFocus&&$("heading").getClientRects().length){
      $("heading").tabIndex=-1;
      $("heading").focus();
    }
  }
  if(view==="settings"&&openSharing===true)openSharing=followFocus(document.activeElement,true);
  readView(verified);

}
function readView(verified){
  viewRead?.abort();
  const active=viewRead=new AbortController();
  refresh(verified,false,active.signal).finally(()=>{if(viewRead===active)viewRead=null;});
}
for(const b of document.querySelectorAll("[data-view]"))b.onclick=()=>moveToView(b.dataset.view,b);
$("workspace-work").onclick=openWorkspaceWork;
$("new-group").onclick=()=>{
  if(!historyOpen())return;
  const reason=createReason();if(reason){historyNotice(reason);return;}
  // The picker remains in this workspace; preserve Work without refocusing History.
  closeHistory(false,{preserveWork:true});picker.open(null);
};
$("work-attention-open").onclick=()=>{if(owner()&&!retired&&view==="activity"&&!$("work-attention").hidden)$("open-inbox").click();};
$("profile-methods").onclick=()=>{
  const p=roster.get(selected);
  if(owner()&&!thread&&p)apps?.find($("profile-methods"),p.id);
};
window.addEventListener("hashchange",navigate);
// WebKit may scroll just the caret into view. Reveal the field on a
// direct focus move, leaving passive recovery from a removed row alone.
$("find").onfocus=({target,relatedTarget})=>{
  if(relatedTarget?.getClientRects().length)target.scrollIntoView({block:"nearest",behavior:"instant"});
};
$("find").oninput=directory;
$("team-work").onclick=()=>{
  if(!operatingRoster()||view!=="team")return;
  rosterMode="work";directory();board.refresh();
};
$("team-working").onclick=()=>{
  if(!operatingRoster())return;
  onlyWorking=!$("alert").dataset.offline&&state.members.some(workingNow);
  rosterMode="people";$("find").value="";selectDepartment("");
  const people=$("team-people");
  people.focus({preventScroll:true});
  if(document.activeElement===people&&!elementPlacement(people)?.full)
    people.scrollIntoView({block:"nearest",behavior:"instant"});
};
$("team-hierarchy").onclick=()=>{
  rosterMode="hierarchy";onlyWorking=false;
  $("find").value="";
  selectDepartment("");
};
$("team-people").onclick=()=>{rosterMode="people";directory();};
$("directory-clear").onclick=()=>{
  const field=$("find");
  onlyWorking=false;field.value="";
  // Move the actual keyboard stop before rendering hides Clear, so
  // native retirement does not move the reader to a different position.
  field.focus({preventScroll:true});
  selectDepartment("");
  if(document.activeElement===field&&!elementPlacement(field)?.full)
    field.scrollIntoView({block:"nearest",behavior:"instant"});
};
$("workspace-goal-link").onclick=$("work-paused").querySelector("a").onclick=()=>{openSharing=true;};
$("team-sharing").onclick=$("setup-coordinator").onclick=()=>{
  if(!owner()||view!=="team"||(!state?.founder_pending&&!roster.get(coordinatorId())?.independent))return;
  openSharing=true;
  location.hash="settings";
};
async function change(fn,chatOnly=false){
  if(busy||retired)return;
  busy=true;version++;notice();disablePost(true);
  if(config)drawSettings(config);
  try{await fn();}
  catch(e){chatOnly=false;const msg=e.status?e.message:"No confirmation received. Refresh to check before retrying.";
    if(selected)text("receipt",msg);else notice(msg);}
  finally{
    busy=false;
    if(!thread&&selected)disablePost($("draft").readOnly);
    if(!retired){
      rail.recheck();
      refreshComposer();
      if(chatOnly&&stream.live())stream.posted();else refresh();
    }
  }
}
$("send").onsubmit=e=>{
  e.preventDefault();
  if(!selected||busy||!owner()||$("send").hidden||!thread&&!roster.has(selected))return;
  const member=selected,draft=chat.capture();
  if(!draft||e.submitter!==$("post"))return;
  if(thread&&(waitingRoster||!audience||channelRestricted(audience)||checkingDelivery(audience)||!$("audience").hidden||(!audience.members.length&&!audience.people?.length)))return;
  keepNewDraft();
  const op=thread?"group-message":"message";
  const recipients=thread?[...audience.members]:[member];
  const fields={...draft.fields,...(thread?{group_id:audience.id,revision:audience.revision}:{member_id:member})};
  let signature=JSON.stringify(fields);
  // Identical payloads can belong to independently composed drafts.
  // Only the active original/explicitly restored copy can retry its ID.
  if(pendingPost?.signature!==signature||pendingPost?.draft.separateDraft()){
    // Editing the restored unconfirmed message is not an ordinary new
    // draft. The first delivery may already have committed. A separately
    // composed next draft has its original copy parked and identified.
    const reusedFile=fields.media?.some(unconfirmedFile);
    if(pendingPost?.uncertain&&!pendingPost.fileRemoved&&
       (reusedFile||!pendingPost.draft.separateDraft())&&
       !confirm("Your message may have arrived. Send these changes as a new message?"))return;
    if(reusedFile){
      // A delivered attachment is bound to its original message.
      fields.media=draft.freshMedia(unconfirmedFile);
      signature=JSON.stringify(fields);
    }
    // Bind only once. Retrying an unconfirmed save must replay the exact
    // request, even if Meet has started, ended or rejoined in the meantime.
    if(op==="message"&&draft.visit&&draft.visit===liveVisit())fields.meet_reference=draft.visit;
    // Keep the original destination for a late warning, even if the
    // owner switches chats and the recipient leaves the roster.
    pendingPost={signature,payload:{...fields,version:state.version,request_id:crypto.randomUUID()},
      destination:thread?channelTitle(audience.title,audience.id,"#","Channel #"+audience.id):
        memberDisplayName(rosterContact(roster.get(member),true))};
  }
  const request=pendingPost;
  request.draft=draft;
  request.interrupted=false;
  // A member leaving blocks further dispatch. The original request still
  // owns its outcome while this exact conversation remains open.
  const current=()=>!retired&&selected===member&&request===pendingPost;
  const canDispatch=()=>current()&&(thread||roster.has(member))&&!request.interrupted;
  // A later draft may already have been delivered. Restore the earlier
  // request ID only in its own chat, with the original recipient revision.
  const failed=()=>draft.failed(request.uncertain,()=>{
    if(retired||selected!==member||pendingPost&&pendingPost!==request)return false;
    if(request.uncertain){
      pendingPost=request;
      if(thread&&checkingDelivery(audience)){disablePost(true);refresh();}
    }
    if(!thread||(!waitingRoster&&$("audience").hidden&&!checkingDelivery(audience)))
      workReceipt(workKind(recipients),request.uncertain?"Draft restored. Delivery unconfirmed.":"Draft restored. Not sent.");
    return true;
  });
  if($("post").matches(":focus-visible"))chat.focusComposer();
  change(async()=>{
    let saved;
    draft.sending();
    try{
      for(let attempt=0;;attempt++){
        try{
          if(!await draft.upload(canDispatch)||!canDispatch()){
            if(current()){
              failed();
              if(!request.uncertain)pendingPost=null;
              if(request.interrupted)text("receipt",request.uncertain?
                "Delivery unconfirmed. Check the channel before retrying.":"Message not sent. Review the channel before trying again.");
              else text("receipt",request.uncertain?
                "Delivery unconfirmed. Check before retrying.":"Message not sent. Review your draft.");
            }
            return;
          }
          showProgress($("receipt"),"Sending…","Still sending…",{announce:false});
          request.dispatched=true;draft.dispatched();
          saved=await api(op,request.payload);
          break;
        }catch(error){
          if(error.code!=="expired"||attempt||!canDispatch()||!draft.fields.media)throw error;
          request.dispatched=!!request.uncertain;
          draft.restart();
        }
      }
    }catch(e){
      // Uploading an attachment cannot publish a message. A lost receipt
      // for the actual send, including on an earlier try, is different.
      if(!request.dispatched){
        if(!current())return;
        pendingPost=null;
        failed();
        text("receipt","Message not sent. "+(e.status?e.message:draft.fields.media?"Retry the attachment upload.":"Try again."));
        return;
      }
      // Only this exact text-only conflict proves the receipt was absent
      // under the server's writer lock. Generic/media conflicts do not.
      const refused=(!request.uncertain&&e.status>=400&&e.status<500&&e.status!==408)||
        (e.status===409&&e.code==="owner_message_version_changed"&&!request.payload.media);
      if(!current()){
        if(retired)return;
        const row=deliveryNotice(deliveryWarning(request.destination,refused));
        if(op==="message"){
          Object.assign(row.dataset,{recipient:member,destination:request.destination,refused:String(refused)});
        }else row.dataset.channelLabel=request.destination;
        refreshDeliveryNames();
        return;
      }
      // A rejected draft is still editable. An earlier lost receipt, however,
      // cannot be resolved by a subsequent request being refused.
      if(refused){pendingPost=null;request.uncertain=false;}
      else request.uncertain=true;
      failed();
      if(e.status===409&&e.code==="thread_unavailable")$("draft").focus();
      if(!e.status&&draft.fields.media)text("receipt","Delivery unconfirmed. Retry to check.");
      throw e;
    }
    if(!current())return;
    pendingPost=null;draft.saved();
    if(!thread&&!roster.has(member)){workReceipt(null);return;}
    if(messageCursor&&!privateResponse($("messages")))openPage(null);
    // A paused mailbox delays signed workers, not people or a current Live session.
    if(sharedPaused()&&!voice.active()&&!request.payload.meet_reference&&
       (thread?saved.responders||[]:[member]).some(id=>roster.get(id)?.independent)){
      workReceipt("shared");
      return;
    }
    if(!sharedPaused())watchReply(member,saved.event_id,thread?saved.responders||[]:[member]);
    if(sharedPaused())workReceipt(null);
    else if(thread&&watching){
      watching.label=document.createTextNode("");
      showWaiting(watching);
      $("receipt").replaceChildren(watching.label);
    }
    else workReceipt(null);
  },!draft.fields.media);
};
$("logout").onclick=async()=>{
  if(!canLeaveWorkspace("Discard your draft and sign out?"))return;
  clean();
  const retry=$("logout"),panel=$("alert");
  if(!signOutReader){
    signOutReader=watchReaderScroll({events:document,scrollEvents:window,
      focused:()=>panel.contains(document.activeElement)?document.activeElement:null,
      position:()=>scrollY,limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight)});
    // A fast rotation can clamp scroll without changing the final layout size.
    window.visualViewport?.addEventListener("resize",revealNoticeFocus);
  }
  text("account","");
  retry.hidden=true;
  panel.append(retry);
  notice("Signing out…");
  panel.scrollIntoView({block:"nearest",behavior:"instant"});
  try{await api("logout",{});location.replace("/signin.html");}
  catch{
    // The workspace has closed. Keep the account hidden and offer one
    // deliberate retry beside the explanation, even after rotation.
    notice("Sign-out unconfirmed");
    retry.className="primary";retry.hidden=false;retry.setAttribute("aria-describedby","workspace-notice");
    panel.tabIndex=-1;panel.focus({preventScroll:true});
  }
};
document.addEventListener("visibilitychange",()=>{
  // While the opening read is pending or failed, leave its status and explicit
  // retry in place. Visibility refresh belongs to the initialized workspace.
  if(!session||!currentUser)return;
  if(!document.hidden&&session&&!currentSession(session))return;
  edits.visibility();
  meetRead=null;chat.showDelivery();
  inbox.visibility();
  // Recheck known deadlines on return while the workspace read is pending.
  learning.lock({checking:true});
  if(document.hidden){
    board.cancel();
    if(taskDialog.open)teamReader.suspend();
    refreshNumber++;shownSequence=chatSequence;
    stream.stop();pool.reset();hosting.suspend();peers.clear();tools.hide(true);clearTimeout(tick);clearTimeout(activityTimer);clearTimeout(calendarTimer);
  }
  else{
    expireReportedActivity();
    if(voice.active())advanceCalendarStatus();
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
    $("workspace-notice").replaceChildren(showProgress(opening,"Checking your workspace…","Still connecting to Studio…",{announce:false}));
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
  catch{
    if(retired)return;
    notice("Studio is unavailable. Check your connection.");
    const retry=node("button","quiet","Retry now");retry.type="button";
    retry.onclick=()=>location.reload();
    $("workspace-notice").append(" ",retry);
  }
})();
