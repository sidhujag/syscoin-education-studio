import { $, node, text, waitTime, showProgress, watchReaderScroll, ownedReader, setButtonDestination, identitySuffixes, line, selectedChildRange, trimUnicodeWhitespace, authoredDisplayName, spliceSelectedText } from "./ui.js";

const labels={
  needs_decision:"Your decision needed",
  active:"In progress",proposed:"Proposed",done:"Done",accepted:"Reviewed",
  blocked:"Blocked",paused:"Paused",answered:"Answered",unanswered:"In progress",waiting_release:"Awaiting release",
  draft:"Draft",drafted:"Drafted",uncertain:"Needs a check",queued:"Queued",working:"In progress",
  testing:"Testing",revision_requested:"Changes requested",historical:"Earlier version",failed:"Needs attention",
  running:"In progress",starting:"Starting",stopping:"Stopping",completed:"Done",cancelled:"Cancelled",
  unresolved:"No final receipt · allowance held",
  unknown:"Checking provider receipt",limit:"Session budget reached",rejected:"Provider declined"
};

const waitHistoryProjection=new WeakMap(),waitHistoryRows=new WeakMap();
function selectedHistory(panel,history){
  const rows=selectedChildRange(panel,row=>waitHistoryRows.has(row));
  if(!rows.length)return [];
  const old=[...panel.children].filter(row=>waitHistoryRows.has(row)),prior=rows.map(row=>waitHistoryRows.get(row));
  const ids=new Set(prior.map(([id])=>id)),at=history.findIndex(([id])=>id===prior[0][0]);
  // Keep the passage only while it remains unique, contiguous and unchanged,
  // including every decision between the endpoints.
  if(at<0||ids.size!==rows.length||
     old.filter(row=>ids.has(waitHistoryRows.get(row)[0])).length!==rows.length||
     history.filter(([id])=>ids.has(id)).length!==rows.length||
     JSON.stringify(history.slice(at,at+rows.length))!==JSON.stringify(prior))return [];
  return rows;
}

export function decisionWait(info,now,memberName){
  const panel=$("owner-wait");
  if(!info||!(info.open||info.history.length)){
    // Explicit teardown supplies no clock. Only a current passive read
    // transfers focus from the retired summary to its neutral Work heading.
    const summary=now!=null&&focusedDecisionSummary();
    const reveal=summary&&visibleWorkRead(summary)&&watchWorkReader().focused()!==summary;
    waitHistoryProjection.delete(panel);
    panel.hidden=true;panel.open=false;panel.replaceChildren();
    if(summary&&document.activeElement===document.body){
      const heading=$("initiatives-title");heading.tabIndex=-1;
      focusWorkRead(heading,reveal);
    }
    return;
  }
  const reader=watchWorkReader();
  panel.hidden=false;
  const stats=[info.answered_30d+" answered"];
  if(info.mean_seconds_30d!=null)stats.push(waitTime(info.mean_seconds_30d)+" average wait");
  if(info.superseded_30d)stats.push(info.superseded_30d+" superseded");
  const history=info.history.map(row=>{
    const label="Decision #"+row.id;
    if(row.status!=="answered")return [row.id,label+" · "+(row.status==="superseded"?"Superseded":"Unavailable")];
    const via=row.route==="direct"?"direct":"via the coordinator";
    return [row.id,label+" · "+memberName(row.lead_id)+" · "+via+" · "+row.title,
      "Answered in "+waitTime(row.wait_seconds)+" · "+new Date(row.answered_at*1000).toLocaleString()];
  });
  // Other Work reads need not replace unchanged historical report content.
  const projection=JSON.stringify([stats,info.unavailable||0,history]);
  let summary=panel.firstChild;
  if(!summary||waitHistoryProjection.get(panel)!==projection){
    if(!summary){summary=node("summary");panel.append(summary);}
    // Rebuild around the selected nodes. Moving them would clear the range.
    const selected=selectedHistory(panel,history);
    const retained=new Set(selected.map(row=>waitHistoryRows.get(row)[0]));
    for(const child of [...panel.childNodes])if(child!==summary&&!selected.includes(child))child.remove();
    let before=selected[0]||null;
    const add=child=>panel.insertBefore(child,before);
    add(node("small","","Past 30 days · "+stats.join(" · ")));
    add(node("small","","Time starts when a member asks you directly or the coordinator refers the question to you."));
    if(info.unavailable)add(node("small","",info.unavailable+" unavailable · Excluded from answer times"));
    for(const row of history){
      const [key,headline,detail]=row;
      if(retained.has(key)){before=null;continue;}
      const line=node("small","",headline);
      if(detail)line.append(node("br"),document.createTextNode(detail));
      waitHistoryRows.set(line,row);
      add(line);
    }
    waitHistoryProjection.set(panel,projection);
  }
  const heading="Owner decisions · "+(info.open?
    info.open+" waiting · oldest "+waitTime(now-info.oldest_at):"None waiting");
  if(summary.textContent!==heading){
    const reveal=summary===focusedDecisionSummary()&&visibleWorkRead(summary)&&reader.snapshot()!==summary;
    summary.textContent=heading;
    if(reveal&&document.activeElement===summary)focusWorkRead(summary,true);
  }
  for(const label of $("initiatives").querySelectorAll("[data-wait]")){
    const value="Waiting "+waitTime(now-Number(label.dataset.wait));
    if(label.textContent!==value)label.textContent=value;
  }
}

function workStatus(item){
  return labels[item.status]||item.status.replaceAll("_"," ");
}

const decisionSources=new WeakMap(),directAskSources=new WeakMap();
function brief(item,load,memberName,ask,available){
  const detail=node("details","trace"),body=node("div");
  detail.append(node("summary","","Details · "+item.category+" #"+item.id),body);
  let serial=0;
  detail.ontoggle=async()=>{
    const request=++serial;
    if(!detail.open){body.replaceChildren();return;}
    body.replaceChildren(showProgress(node("small"),"Loading…","Still loading details…"));
    try{
      const data=await load(item);
      if(!detail.isConnected){delete detail.dataset.version;return;}
      if(serial!==request||!detail.open)return;
      if(data.id!==item.id||data.revision!==item.revision||data.updated_at!==item.updated_at||data.lead_id!==item.lead_id||
         data.status!==item.status||data.title!==item.title||
         JSON.stringify(data.held_fields)!==JSON.stringify(item.held_fields))throw Error("This item changed. Refresh Work.");
      const parts=[];
      const section=(heading,content)=>{
        if(content)parts.push(node("small","",heading),node("p","",content));
      };
      if(item.category==="Project"){
        section("Brief",data.body);
        if(data.latest&&data.latest!==data.body&&data.latest!==data.blocker)
          section("Latest update"+(data.updated_by?" · "+memberName(data.updated_by):""),data.latest);
        section("Blocked by",data.blocker);
        if(data.work) section((data.unconfirmed_work?"Earlier link · unconfirmed · ":"")+
          "Work #"+data.work.id+" · "+data.work.title,data.work.body);
        if(data.reconfirmation){
          const {notice,actor,draft,stage}=data.reconfirmation;
          parts.push(node("small","needed",notice));
          if(actor&&draft&&available(actor)){
            const request=node("button","",stage==="submit"?"Draft message to author":"Draft message to manager");
            contactAction(request,actor,"reconfirmation",stage);
            request.onclick=()=>ask(actor,"project #"+item.id,item.title,draft);
            parts.push(request);
          }
        }
        if(data.manager_id!==data.lead_id)parts.push(node("small","","Managed by "+memberName(data.manager_id)));
      }else{
        section("What needs checking",data.criteria);
        section("Next step",data.next_action);
        section("Decision",data.decision);
        section("Evidence",data.evidence);
        if(data.due_at&&data.status!=="answered")parts.push(node("small","","Due "+new Date(data.due_at*1000).toLocaleString()));
      }
      body.replaceChildren(...(parts.length?parts:[node("p","","No further details yet.")]));
    }catch(error){
      if(!detail.isConnected)delete detail.dataset.version;
      else if(serial===request){
        body.replaceChildren(node("p","",error.message||"Reopen Details to retry."));
      }
    }
  };
  return detail;
}

// Direct initiative actions have a semantic identity, not a button ordinal
// or display label. The identity never activates an action.
const initiativeActions=new WeakMap(),carriedActionMotion=new WeakSet();
const identifyAction=(button,...parts)=>initiativeActions.set(button,JSON.stringify(parts));
function contactAction(button,actor,...parts){
  identifyAction(button,...parts,actor);
  button.dataset.workContact=actor;
}
export function returnDecisionFocus(source){
  const cards=[...$("initiatives").children].filter(card=>card.dataset.key==="Decision-"+source.id);
  const key=JSON.stringify(["answer",source.lead_id,source.revision,source.work_id,source.work_version,source.route]);
  const button=cards.length===1&&[...cards[0].querySelectorAll("button")].find(b=>initiativeActions.get(b)===key);
  if(button&&!button.disabled&&button.getClientRects().length){focusWorkRead(button,true);return;}
  const title=$("initiatives-title");
  if(title.getClientRects().length){title.tabIndex=-1;focusWorkRead(title,true);}
}
function focusedInitiativeAction(){
  const active=document.activeElement;
  return initiativeActions.has(active)&&active.closest("#initiatives")?active:null;
}
function focusedInitiativeTitle(){
  const active=document.activeElement;
  return active.matches("#initiatives > .initiative > strong[tabindex]")?active:null;
}
function focusedInitiativeSummary(){
  const active=document.activeElement;
  return active.matches("#initiatives > .initiative > details > summary")?active:null;
}
let initiativeReader;
function focusedDecisionSummary(){
  const active=document.activeElement;
  return active.matches("#owner-wait > summary")?active:null;
}
function focusedWorkPager(){
  const active=document.activeElement;
  return active===$("project-back")||active===$("show-more")?active:null;
}
function focusedWorkAttention(){
  const active=document.activeElement;
  return active===$("work-attention-open")&&!$("work-attention").hidden?active:null;
}
function watchWorkReader(){
  return initiativeReader??=watchReaderScroll({events:document,scrollEvents:window,
    focused:()=>focusedInitiativeAction()||focusedInitiativeTitle()||focusedInitiativeSummary()||focusedDecisionSummary()||focusedWorkPager()||focusedWorkAttention(),
    position:()=>scrollY,limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight)});
}
// A passive read can retire either page control. Capture its ownership
// before reflow, and preserve deliberate reader motion even if it returns.
export function captureWorkPager(){
  const pager=focusedWorkPager();
  if(!pager)return;
  const moved=watchWorkReader().snapshot()===pager,reveal=visibleWorkRead(pager)&&!moved;
  return ()=>{
    if(!pager.hidden||![pager,document.body].includes(document.activeElement))return;
    const title=$("initiatives-title");title.tabIndex=-1;
    focusWorkRead(title,reveal);
  };
}

// The direct question launcher retires when the accepted count reaches
// zero. This is independent of an Inbox dialog's own return visit.
export function captureWorkAttention(){
  const control=focusedWorkAttention();
  if(!control)return;
  const reveal=visibleWorkRead(control)&&watchWorkReader().snapshot()!==control;
  return ()=>{
    if(!$("work-attention").hidden||![control,document.body].includes(document.activeElement))return;
    const inbox=$("open-inbox"),heading=$("work-tools-heading");
    const target=!inbox.hidden&&!inbox.disabled&&inbox.getClientRects().length?inbox:heading;
    if(!target.getClientRects().length)return;
    if(target===heading)heading.tabIndex=-1;
    focusWorkRead(target,reveal);
  };
}

function initiative(item,{memberName,elapsed,ask,available,details,decide,coordinator},decisionMark){
  const card=node("article","initiative");
  card.dataset.key=item.category+"-"+item.id;
  const clock=node("span","",elapsed(item.updated_at)),byline=node("small");
  if(item.category!=="Decision")clock.dataset.initiativeUpdated=String(item.updated_at||0);
  byline.append(memberName(item.lead_id)+" · ",clock);
  const title=line(["Project","Case"].includes(item.category)?
    authoredDisplayName(item.title)||item.category+" #"+item.id:item.title,decisionMark);
  card.append(node("small","",workStatus(item)),node("strong","",title),byline);
  if(item.held_fields?.length)card.append(node("small","needed","Some details are hidden because their evidence changed."));
  if(details&&["Project","Case"].includes(item.category))card.append(brief(item,details,memberName,ask,available));
  const buttons=node("div","buttons");
  if(item.category==="Decision"){
    const since=node("span","",elapsed(item.updated_at));
    since.dataset.wait=String(item.updated_at);
    card.lastChild.replaceChildren(memberName(item.lead_id)+" · ",since);
    const answer=node("button","primary","Answer");
    if(decisionMark)answer.ariaLabel=line("Answer",title,memberName(item.lead_id));
    identifyAction(answer,"answer",item.lead_id,item.revision,item.work_id,item.work_version,item.route);
    decisionSources.set(card,JSON.stringify(item));
    answer.onclick=()=>decide(item);
    buttons.append(answer);
    card.append(buttons);
    return card;
  }
  directAskSources.set(card,JSON.stringify(item));
  for(const actor of new Set([coordinator,item.lead_id])){
    if(!available(actor))continue;
    const btn=node("button","",actor===coordinator?"Ask "+memberName(actor):"Ask lead");
    const ref=item.case_id?"case #"+item.case_id:item.category.toLowerCase()+" #"+item.id;
    contactAction(btn,actor,"ask",ref);
    btn.onclick=()=>ask(actor,ref,item.title);
    buttons.append(btn);
  }
  card.append(buttons);
  return card;
}

export function expandedWork(){
  return new Map(Array.from($("initiatives").querySelectorAll("details[open]"),
    detail=>[detail.closest("article").dataset.key,detail]));
}
// A stable briefing can age without replacing its cards or open details.
export function refreshWorkTimes(elapsed){
  let sampled=false,selection;
  const sample=()=>{
    if(!sampled){sampled=true;selection=document.getSelection();}
    return selection;
  };
  for(const clock of $("initiatives").querySelectorAll("[data-initiative-updated]"))
    updateInitiativeClock(clock,elapsed(Number(clock.dataset.initiativeUpdated)),sample);
}
function updateInitiativeClock(clock,label,sample){
  if(clock.textContent===label)return;
  const text=clock.firstChild;
  if(text?.nodeType!==Node.TEXT_NODE||text.nextSibling){clock.textContent=label;return;}
  spliceSelectedText(text,label,sample());
}
export function visibleWorkRead(control){
  const r=control.getBoundingClientRect();
  return r.width>0&&r.height>0&&r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight;
}
export function focusWorkRead(control,reveal){
  control.focus({preventScroll:true});
  if(!reveal||document.activeElement!==control||visibleWorkRead(control))return;
  control.scrollIntoView({block:"nearest",behavior:"instant"});
  const r=control.getBoundingClientRect(),delta=r.top<0?Math.floor(r.top):r.bottom>innerHeight?Math.ceil(r.bottom-innerHeight):0;
  if(delta&&Math.abs(delta)<=1)scrollBy({top:delta,behavior:"instant"});
}
// A retained detail is an authorized historical read, not a current
// contact grant. Remove only the stale action, without refetching its text.
export function reconcileWorkContacts(available,root=$("initiatives")){
  const active=document.activeElement;
  for(const button of root.querySelectorAll("[data-work-contact]")){
    if(available(button.dataset.workContact))continue;
    const owned=button===active,detail=button.closest("details");
    const moved=owned&&(carriedActionMotion.has(button)||initiativeReader?.focused()===button);
    const reveal=owned&&!moved&&visibleWorkRead(button);
    button.remove();
    if(!owned||document.activeElement!==document.body)continue;
    const target=detail?.querySelector(":scope > summary")||$("initiatives-title");
    if(!detail)target.tabIndex=-1;
    focusWorkRead(target,reveal);
    if(moved&&document.activeElement===target){
      carriedActionMotion.add(target);
      target.addEventListener("blur",()=>carriedActionMotion.delete(target),{once:true});
    }
  }
}
export function drawWork(items,actions,previous=expandedWork()){
  const root=$("initiatives"),active=document.activeElement,action=focusedInitiativeAction(),title=focusedInitiativeTitle();
  watchWorkReader();
  const tracked=action||title||focusedInitiativeSummary();
  const prior=root.contains(active)&&tracked&&active.closest("article.initiative");
  const uniquePrior=prior&&[...root.children].filter(card=>card.dataset.key===prior.dataset.key).length===1;
  const moved=carriedActionMotion.has(active)||tracked&&initiativeReader.focused()===active;
  const reveal=prior&&visibleWorkRead(active)&&!moved;
  const selection=document.getSelection();
  // A current closed-card reading passage need not own keyboard focus.
  // Keep only an exact contiguous sequence of unique current plain cards.
  const selectedRange=selection?.rangeCount===1&&!selection.isCollapsed&&selection.toString()&&selection.getRangeAt(0);
  const priorRows=selectedRange&&root.contains(selectedRange.startContainer)&&root.contains(selectedRange.endContainer)?[...root.children]:[];
  const selectionStart=selectedRange?priorRows.findIndex(row=>row.contains(selectedRange.startContainer)):-1;
  const selectionEnd=selectedRange?priorRows.findIndex(row=>row.contains(selectedRange.endContainer)):-1;
  const passage=selectionStart>=0&&selectionEnd>=selectionStart?priorRows.slice(selectionStart,selectionEnd+1):[];
  const keyCounts=(rows,keyFor)=>{
    const counts=new Map();
    for(const row of rows){const key=keyFor(row);counts.set(key,(counts.get(key)||0)+1);}
    return counts;
  };
  const closedPassage=passage.length&&passage.every(row=>directAskSources.has(row)&&row.querySelector(":scope > details:not([open])"));
  const priorCounts=closedPassage&&keyCounts(priorRows,row=>row.dataset.key);
  const selectedClosedCards=closedPassage&&passage.every(row=>priorCounts.get(row.dataset.key)===1)?passage:[];
  const selectedSet=selectedClosedCards.length?new Set(selectedClosedCards):null;
  const currentCounts=selectedSet&&keyCounts(items,item=>item.category+"-"+item.id);
  const reader=document.hasFocus()&&selection?.rangeCount===1&&!selection.isCollapsed&&
    root.contains(selection.anchorNode)&&root.contains(selection.focusNode)&&[...root.children].find(row=>{
      const detail=row.querySelector(":scope > details[open]");
      return detail&&detail.contains(selection.anchorNode)&&detail.contains(selection.focusNode)&&
        (active===document.body||detail.contains(active));
    });
  const readerKey=reader?.dataset?.key;
  const uniqueReader=readerKey&&[...root.children].filter(card=>card.dataset.key===readerKey).length===1&&
    items.filter(item=>item.category+"-"+item.id===readerKey).length===1;
  let anchor;
  // Questions can share the same title and lead. The waiting clock ages,
  // so it is not a reliable distinction between exact decision identities.
  const decisionMarks=identitySuffixes(items.filter(item=>item.category==="Decision"),item=>item.title,item=>"Decision #"+item.id,{
    labels:(item,mark)=>[line(workStatus(item),line(item.title,mark),actions.memberName(item.lead_id))]
  });
  function prepare(item){
    const old=previous.get(item.category+"-"+item.id);
    const card=initiative(item,actions,item.category==="Decision"?decisionMarks.get(item.id):undefined),detail=card.querySelector("details");
    const key=detail&&JSON.stringify([item.title,item.lead_id,item.status,item.updated_at,item.revision,item.held_fields]);
    if(detail)detail.dataset.version=key;
    return {item,old,card,detail,key};
  }
  const prepared=selectedSet?items.map(prepare):null;
  function retainedCard(held,{old,card,detail,key}){
    const askKey=directAskSources.get(card),attached=held?.querySelector?.(":scope > details");
    if(!held||!askKey||directAskSources.get(held)!==askKey||
       (currentCounts?currentCounts.get(held.dataset.key):items.filter(item=>item.category+"-"+item.id===held.dataset.key).length)!==1||
       attached?.dataset.version!==key||old&&old!==attached)return null;
    const oldClock=held.querySelector("[data-initiative-updated]"),clock=card.querySelector("[data-initiative-updated]"),label=clock.textContent;
    clock.textContent=oldClock.textContent;
    const before=[...held.children].filter(child=>child!==attached),after=[...card.children].filter(child=>child!==detail);
    const exactActions=[...held.querySelectorAll(":scope > .buttons > button")],freshActions=[...card.querySelectorAll(":scope > .buttons > button")];
    const exact=before.length===after.length&&before.every((child,i)=>child.isEqualNode(after[i]))&&
      exactActions.length===freshActions.length&&exactActions.every((button,i)=>initiativeActions.get(button)===initiativeActions.get(freshActions[i]));
    clock.textContent=label;
    return exact?{held,attached,oldClock,label}:null;
  }
  // Preflight the entire selected block before changing attached children.
  // Unrelated cards may shift the exact block, but never change its order.
  const selectedAt=selectedClosedCards.length?prepared.findIndex(({card})=>card.dataset.key===selectedClosedCards[0].dataset.key):-1;
  const selectedPlans=selectedAt>=0?selectedClosedCards.map((row,i)=>{
    const fresh=prepared[selectedAt+i];
    if(!fresh||fresh.card.dataset.key!==row.dataset.key)return null;
    const plan=retainedCard(row,fresh);
    if(!plan)return null;
    const summary=plan.attached.querySelector(":scope > summary"),nextSummary=fresh.detail.querySelector(":scope > summary");
    return summary&&selectedRange.intersectsNode(summary)&&(!nextSummary||!summary.isEqualNode(nextSummary))?null:plan;
  }):[];
  const retainPassage=selectedClosedCards.length&&selectedPlans.length===selectedClosedCards.length&&selectedPlans.every(Boolean);
  if(selectedClosedCards.length&&!retainPassage)selection.removeAllRanges();
  const closedReplacements=[];
  const cards=items.map((item,index)=>{
    const {old,card,detail,key}=prepared?prepared[index]:prepare(item);
    if(detail){
      // Keep a native press on the exact unchanged direct Ask launcher.
      // An unrelated card update must not interrupt that local draft choice.
      const focusedPrior=action?.parentElement===prior?.querySelector?.(":scope > .buttons")&&uniquePrior&&
        prior===root.children[index]?prior:null;
      const retained=retainPassage&&selectedPlans[index-selectedAt]||focusedPrior&&retainedCard(focusedPrior,{old,card,detail,key});
      if(retained){
        const {held,attached,oldClock,label}=retained;
        updateInitiativeClock(oldClock,label,()=>selection);
        // Only an open brief keeps its previous controls. Closed details
        // always get a fresh reader; selected plain summary text is below.
        if(old)reconcileWorkContacts(actions.available,old);
        else closedReplacements.push({held,attached,detail});
        return held;
      }
      if(old&&old.dataset.version===key){
        // Returning Work can retain the exact historical detail off-DOM.
        // Recheck its current contacts before putting it back on the page.
        if(!old.isConnected)reconcileWorkContacts(actions.available,old);
        if(["Project","Case"].includes(item.category)&&uniqueReader&&reader.dataset.key===card.dataset.key&&old.parentElement===reader){
          // Moving a selected brief through a detached card clears native
          // selection. Keep that
          // exact current brief attached; refresh only surrounding controls.
          reconcileWorkContacts(actions.available,old);
          if(selection?.rangeCount===1&&!selection.isCollapsed&&old.contains(selection.anchorNode)&&old.contains(selection.focusNode)){
            const children=[...card.children],at=children.indexOf(detail);
            for(const child of [...reader.children])if(child!==old)child.remove();
            children.forEach((child,i)=>{if(child!==detail)reader.insertBefore(child,i<at?old:null);});
            anchor=reader;
            return reader;
          }
        }
        detail.replaceWith(old);
      }
      else if(old)detail.open=true;
    }
    return card;
  });
  // Clock splices have already adjusted exact unchanged endpoints or
  // retired changed contributions. Never reconstruct a cleared passage.
  let settlePassage;
  const remaining=retainPassage&&selection?.rangeCount===1&&!selection.isCollapsed&&selection.toString()&&
    selectedClosedCards.some(row=>row.contains(selection.anchorNode))&&selectedClosedCards.some(row=>row.contains(selection.focusNode))&&selection.getRangeAt(0);
  if(remaining){
    const {anchorNode,anchorOffset,focusNode,focusOffset}=selection,copy=selection.toString();
    const forward=anchorNode===remaining.startContainer&&anchorOffset===remaining.startOffset;
    const parts=r=>{
      const contributions=[];
      for(const row of selectedClosedCards){
        const closed=row.querySelector(":scope > details:not([open])"),summary=closed?.querySelector(":scope > summary");
        const walker=document.createTreeWalker(row,NodeFilter.SHOW_TEXT);
        for(let text;(text=walker.nextNode());){
          // A recently closed body can still await its toggle cleanup.
          // Only the static direct summary contributes visible text.
          if(closed?.contains(text)&&!summary?.contains(text)||!r.intersectsNode(text))continue;
          const from=text===r.startContainer?r.startOffset:0,to=text===r.endContainer?r.endOffset:text.length;
          if(to>from)contributions.push([text,from,to,text.data.slice(from,to)]);
        }
      }
      return contributions;
    };
    const before=parts(remaining),live=remaining.cloneRange();
    // Retain the exact static selected summary, not a stale detail body or
    // handler. Plan every summary before moving the first one.
    for(const entry of closedReplacements){
      if(!selectedSet.has(entry.held))continue;
      const summary=entry.attached.querySelector(":scope > summary"),fresh=entry.detail.querySelector(":scope > summary");
      if(summary&&fresh&&summary.isEqualNode(fresh)&&remaining.intersectsNode(summary))Object.assign(entry,{summary,fresh});
    }
    settlePassage=()=>{
      const activeNow=document.activeElement;
      if(activeNow!==active&&activeNow!==document.body&&!root.contains(activeNow)&&activeNow!==$("initiatives-title"))return;
      const current=selection.rangeCount===1&&selection.getRangeAt(0);
      const sameMove=current&&current.startContainer===live.startContainer&&current.startOffset===live.startOffset&&
        current.endContainer===live.endContainer&&current.endOffset===live.endOffset;
      // Native focus repair can also collapse the old range. Never replace a
      // distinct newer nonempty selection, including one outside this view.
      if(selection.toString()&&!sameMove)return;
      if(!root.contains(anchorNode)||!root.contains(focusNode)){selection.removeAllRanges();return;}
      const restored=document.createRange();
      restored.setStart(forward?anchorNode:focusNode,forward?anchorOffset:focusOffset);
      restored.setEnd(forward?focusNode:anchorNode,forward?focusOffset:anchorOffset);
      const after=parts(restored);
      if(!before.length||before.length!==after.length||!before.every((part,i)=>part.every((value,j)=>value===after[i][j]))){
        selection.removeAllRanges();return;
      }
      const exact=()=>selection.anchorNode===anchorNode&&selection.anchorOffset===anchorOffset&&
         selection.focusNode===focusNode&&selection.focusOffset===focusOffset&&selection.toString()===copy;
      if(!exact())selection.setBaseAndExtent(anchorNode,anchorOffset,focusNode,focusOffset);
      if(!exact())selection.removeAllRanges();
    };
  }
  for(const {attached,detail,summary,fresh} of closedReplacements){
    if(summary)fresh.replaceWith(summary);
    attached.replaceWith(detail);
  }
  if(anchor){
    for(const child of [...root.children])if(child!==anchor)child.remove();
    const at=cards.indexOf(anchor);
    cards.forEach((card,i)=>{if(card!==anchor)root.insertBefore(card,i<at?anchor:null);});
  }else{
    const old=[...root.children];
    let retained=false;
    // Preserve a held Answer on the exact current decision when only a
    // sibling changes. Its displayed identity and full source must agree.
    for(const [i,card] of cards.entries()){
      const key=decisionSources.get(card),previous=old[i];
      if(card===previous){retained=true;continue;}
      if(!key||decisionSources.get(previous)!==key)continue;
      // The waiting clock is refreshed separately from the card identity.
      const clock=card.querySelector("[data-wait]"),label=clock.textContent;
      clock.textContent=previous.querySelector("[data-wait]").textContent;
      if(previous.isEqualNode(card)){cards[i]=previous;retained=true;}
      else clock.textContent=label;
    }
    if(retainPassage){
      // The selected block remains attached even when unrelated earlier
      // cards enter or leave. Reconcile only its surrounding siblings.
      const retainedRows=new Set(cards);
      for(const row of old)if(!retainedRows.has(row))row.remove();
      let before=selectedClosedCards[0];
      for(let i=selectedAt-1;i>=0;i--){
        const row=cards[i];if(row.nextElementSibling!==before)root.insertBefore(row,before);before=row;
      }
      let after=selectedClosedCards[selectedClosedCards.length-1].nextElementSibling;
      for(let i=selectedAt+selectedClosedCards.length;i<cards.length;i++){
        const row=cards[i];if(row!==after)root.insertBefore(row,after);
        after=row.nextElementSibling;
      }
    }else if(retained){
      for(const [i,card] of cards.entries()){
        if(old[i]===card)continue;
        if(old[i])old[i].replaceWith(card);else root.append(card);
      }
      while(root.children.length>cards.length)root.lastElementChild.remove();
    }else root.replaceChildren(...(cards.length?cards:[node("p","empty","Team initiatives will appear here.")]));
  }
  if(prior&&(document.activeElement===document.body||document.activeElement===active)){
    const matches=cards.filter(item=>item.dataset.key===prior.dataset.key),card=matches[0];
    const equivalent=action&&uniquePrior&&matches.length===1?[...card.querySelectorAll(":scope > .buttons > button")]
      .filter(button=>initiativeActions.get(button)===initiativeActions.get(action)):[];
    let current=action?(equivalent.length===1?equivalent[0]:null):title?
      (uniquePrior&&matches.length===1?card.querySelector(":scope > strong"):null):card?.querySelector(":scope > details > summary");
    // An expanded, unchanged brief retains its exact authorized controls.
    // A changed brief returns to its summary rather than a new draft action.
    if(action?.closest("details"))current=uniquePrior&&matches.length===1?
      (card.contains(action)?action:card.querySelector(":scope > details > summary")):null;
    const target=current||$("initiatives-title");
    if(!current||title)target.tabIndex=-1;
    if(document.activeElement!==target)focusWorkRead(target,reveal);
    else if(reveal&&!visibleWorkRead(target))focusWorkRead(target,true);
    // Replacing the exact control does not end a reader's deliberate scroll
    // lifetime. An actual later blur/refocus does.
    if(moved&&current&&document.activeElement===current&&!carriedActionMotion.has(current)){
      carriedActionMotion.add(current);
      current.addEventListener("blur",()=>carriedActionMotion.delete(current),{once:true});
    }
  }
  settlePassage?.();
}

// Inbox and Work open the same question. No ordinary chat or read receipt
// can resolve it. Keep text and the request ID across a lost response.
export function decisionPrompt({api,refresh,notice,memberName,version,ready}){
  let current;
  // Session-only drafts. A fresh detail read must match the original
  // question, recipient, recommendation and linked work before restoring.
  const drafts=new Map();
  const validId=value=>Number.isSafeInteger(value)&&value>0;
  // A temporary response cannot settle an outstanding decision. Use the
  // same classification for the read and the user-initiated write.
  const temporary=status=>!status||status===408||status===429||status>=500;
  const waitAdvice="Wait before retrying.";
  function close(){
    if(current){
      current.layout.disconnect();
      current.controlReader?.close();
      current.pendingReader?.close();
      current.dialog.close();current.dialog.remove();current=null;
    }
  }
  function matches(source,card){
    return card?.category==="Decision"&&card.status==="needs_decision"&&
      ["id","revision","lead_id","title","work_id","work_version","question","recommendation","route"]
        .every(key=>!(key in source)||source[key]===card[key]);
  }
  function listed(inbox,source){
    return !inbox||inbox.latest.some(row=>row.kind==="decision"&&row.thread==="decision:"+source.id&&
      row.id===source.revision&&row.sender===source.lead_id&&row.title===source.title);
  }
  function check(inbox,cards){
    for(const [id,{source}] of drafts)
      if(!memberName(source.lead_id)||!listed(inbox,source)||cards&&!cards.some(row=>matches(source,row)))drafts.delete(id);
    if(!current||current.changed)return;
    const source=current.source;
    if(!current.contact()||!listed(inbox,source))return current.stale();
    if(cards){
      const card=cards.find(row=>matches(source,row));
      if(!card)return current.stale();
      current.source=card;
    }
  }
  async function open(source,inbox,cards,returnFocus){
    if(!ready()||current)return;
    const {id,revision,lead_id}=source;
    const author=node("bdi"),recipient=node("bdi");
    // An edit can be rejected while a previous answer is still in flight
    // at the server. Only this dialog, with its pinned question and recipient,
    // may reuse those requests. Never persist them as drafts.
    const unconfirmed=new Map();
    let who,data,pinned,last,serial=0;
    const dialog=node("dialog","site-request"),content=node("div","decision-body"),status=node("p");
    const progress=(initial,slow)=>showProgress(status,initial,slow,{announce:false});
    const loading=()=>progress("Loading…","Still loading the decision…");
    const form=node("form"),buttons=node("div","buttons"),later=node("button","","Later");
    const send=node("button","primary","Send decision"),input=node("textarea"),retry=node("button","quiet","Retry");
    retry.type="button";
    const draftHint=node("small","", "");
    draftHint.id="decision-draft-error";draftHint.hidden=true;draftHint.setAttribute("role","status");
    const item=current={source,dialog,contact(){
      // A namesake can join while the owner types. Update only the labels
      // for this exact lead, preserving the question, answer and request.
      const label=memberName(lead_id);
      if(!label)return false;
      if(label!==who)author.textContent=recipient.textContent=who=label;
      return true;
    },stale(){
      drafts.delete(id);
      item.changed=true;
      const retiring=content.contains(document.activeElement)||document.activeElement===send;
      // Move focus before removing the field or hiding/disabling Send.
      // WebKit can keep a hidden control focused after the layout changes.
      if(retiring&&!item.sending&&(document.activeElement!==send||unconfirmed.size!==1))
        later.focus({preventScroll:true});
      if(item.sending&&retiring){
        // The reader may have returned to linked work while the write
        // was pending. That summary is about to leave the dialog too.
        item.pendingReader?.close();
        item.pendingReader=ownedReader(document.activeElement,{port:dialog,current:live});
        item.pendingReader?.park(status);
      }
      content.replaceChildren();
      input.value="";input.disabled=true;
      if(item.sending)return;
      // A successful write also removes its source. With the text hidden
      // we cannot ask the owner to pick between several possible answers.
      item.replay=unconfirmed.size===1?unconfirmed.values().next().value:null;
      updateActions();
      send.hidden=unconfirmed.size>1;
      // A conflict can leave the opposite answer as the only retry. The
      // action itself must identify it even when the notice is offscreen.
      const numbered=item.replay&&serial>1;
      send.textContent=numbered?"Retry answer "+item.replay.number:item.replay?"Retry same answer":"Send decision";
      later.textContent=unconfirmed.size?"Close":"Later";
      const reader=retry.isConnected?ownedReader(retry,{port:dialog,current:live}):null;
      const draw=()=>{
        const check="Check "+who+"’s private chat";
        if(!unconfirmed.size)status.textContent="This request is no longer current. Check Work before answering.";
        else if(!item.replay)status.textContent="Multiple answers unconfirmed. "+check+".";
        else{
          const answer=numbered?"Answer "+item.replay.number:"Answer";
          const caution=item.replay.limited?waitAdvice:item.replay.error?"Retry declined.":"";
          // Keep the instruction on the line immediately above the action.
          // A short reader may only have room for that line and the buttons.
          const guidance=caution?check+".\n"+caution:
            numbered?check+" before resending.":check+" or retry the original answer.";
          status.textContent=answer+" unconfirmed. "+guidance;
        }
      };
      if(reader){reader.park(status,draw);if(reader.beforeApply())reader.handoff(later);}
      else draw();
      if(retiring&&document.activeElement===document.body)later.focus({preventScroll:true});
    }};
    const live=()=>item===current;
    // A press on a draft must not become a retry of an earlier answer
    // when refresh retires the question. Keep private text out of the key.
    let draftRevision=0;
    function attemptFor(body){
      return unconfirmed.get(body)??(last?.request.body===body?last:null);
    }
    function feedback(body){
      const attempt=attemptFor(body),error=attempt?.error;
      if(!unconfirmed.size)return error||"";
      if(unconfirmed.has(body)){
        const which=serial>1?"Answer "+attempt.number:"Answer";
        if(error)return which+" unconfirmed. "+error;
        return "No confirmation received for answer "+attempt.number+"."+
          (attempt.limited?"\n"+waitAdvice:" Send retries it.");
      }
      const warning=unconfirmed.size>1?"Multiple answers unconfirmed.":"Earlier answer unconfirmed.";
      return body?warning+" "+(error||"Send uses your edit."):warning;
    }
    const answerText=()=>trimUnicodeWhitespace(input.value);
    function validateDraft(body){
      const error=/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\uD800-\uDFFF]/u.test(input.value)?
        "Use plain text for your answer.":[...body].length>1200?"Use up to 1200 characters for your answer.":"";
      input.setCustomValidity(error);
      if(error)input.setAttribute("aria-invalid","true");else input.removeAttribute("aria-invalid");
      input.setAttribute("aria-describedby",error?"decision-scope decision-draft-error":"decision-scope");
      if(draftHint.textContent!==error)draftHint.textContent=error;
      draftHint.hidden=!error;
      return error;
    }
    function updateActions(){
      const pending=!!item.sending,body=answerText(),error=validateDraft(body);
      input.disabled=pending||!!item.changed;
      later.disabled=pending;
      send.disabled=pending||(item.changed?!item.replay:!body||!!error);
      setButtonDestination(send,send.disabled?null:item.replay?.request.request_id??draftRevision);
      setButtonDestination(later,pending?null:item.changed&&unconfirmed.size?"close":"later");
      // Match the same trimmed answer used on submit. Announce a change of
      // action only once, even if the field has scrolled above the buttons.
      if(last&&!pending&&!item.changed){
        const message=feedback(body);
        if(status.textContent!==message)status.textContent=message;
      }
    }
    // Native dialog dismissal restores a surviving launcher. A live board
    // can replace it while the prompt is open. Only that invocation may
    // recover the origin, never an account teardown or superseding prompt.
    function finish(){
      if(!live())return;
      close();
      if(document.activeElement===document.body)returnFocus?.();
    }
    function dismiss(){
      if(!live()||item.sending)return;
      if(!item.changed&&!unconfirmed.size&&data&&answerText())
        drafts.set(id,{source:data,body:input.value});
      finish();
      if(unconfirmed.size)notice("Answer unconfirmed. Check "+who+"’s private chat.");
    }
    dialog.setAttribute("aria-label","Owner decision");
    dialog.oncancel=e=>{e.preventDefault();dismiss();};
    later.type="button";later.onclick=dismiss;
    send.type="submit";updateActions();
    // The backend limit counts trimmed Unicode code points. Native UTF-16
    // maxlength would silently discard part of a valid private direction.
    input.required=true;input.rows=3;input.dir="auto";
    input.oninput=()=>{draftRevision++;updateActions();};
    status.id="decision-status";
    status.setAttribute("role","status");
    loading();
    buttons.append(later,send);form.append(content,status,buttons);dialog.append(form);
    document.body.append(dialog);dialog.showModal();later.focus();
    // Labels, progress and errors can wrap inside a fixed-height dialog.
    // Follow the actual form layout, keeping any deliberate scroll-away.
    item.layout=new MutationObserver(()=>{
      item.controlReader?.resize();
      item.pendingReader?.resize();
    });
    item.layout.observe(form,{subtree:true,childList:true,attributeFilter:["open"]});
    function watchControl(control,revealOrigin){
      item.controlReader?.close();
      item.controlReader=ownedReader(control,{port:dialog,current:live,revealOrigin});
      item.controlReader?.follow();
    }
    // WebKit can dispatch focusin before scrolling a newly tabbed button
    // into view. A parked handoff already owns its reveal decision.
    form.addEventListener("focusin",({target})=>{
      if(target.matches(":is(summary,button):focus-visible"))
        watchControl(target,true);
    });
    check(inbox,cards);
    async function read(trigger){
      if(!live()||item.changed||!ready()||trigger&&!trigger.isConnected)return;
      // No answer exists yet. A deliberate retry rechecks the same question,
      // just as reopening did; a later submitted receipt keeps this pin.
      pinned=version();
      const reader=trigger?ownedReader(trigger,{port:dialog,current:live}):null;
      item.pendingReader=reader;
      if(reader)reader.park(status,loading);
      else if(trigger)loading();
      try{data=await api("briefing",null,"&item=decision:"+id);}
      catch(e){
        if(!live()||item.changed){reader?.close();return;}
        // The error stays on the parked status. If the reader scrolled
        // away, retain it there until they explicitly navigate again.
        const resume=reader?.beforeApply();
        status.textContent=e.message||"Couldn’t load this request.";
        if(temporary(e.status)){
          status.append(" ",retry);
          if(resume)reader.handoff(retry);
        }else{
          drafts.delete(id);
          if(resume)reader.handoff(later);
        }
        return;
      }
      if(!live()||item.changed){reader?.close();return;}
      const resume=reader?.beforeApply();
      const direct=data.route==="direct"&&revision===id&&data.recommendation==="";
      if(!matches(item.source,data)||!validId(id)||!validId(revision)||(!direct&&revision<=id)||!data.lead_id){
        item.stale();if(resume)reader.handoff(later);return;
      }
      const linked=data.work?validId(data.work_id)&&validId(data.work_version):data.work_id===0&&data.work_version===0;
      if(!linked){item.stale();if(resume)reader.handoff(later);return;}
      item.source=data;
      const draft=drafts.get(id);
      drafts.delete(id);
      if(draft&&matches(draft.source,data)&&matches(data,draft.source)){
        input.value=draft.body;updateActions();
      }
      const by=node("small"),question=node("h2","",data.question);
      by.append(author," · Decision #"+id);
      if(data.title&&data.title!==data.question)by.append(" · ",node("bdi","",data.title));
      question.dir="auto";question.tabIndex=-1;
      content.append(by,question);
      if(!direct){
        const advice=node("p","",data.recommendation);
        advice.dir="auto";content.append(node("strong","","Coordinator’s recommendation"),advice);
      }
      if(data.work){
        const work=node("details","trace");
        work.append(node("summary","","Work #"+data.work_id+" · Revision "+data.work_version+" · "+data.work.title),
                    node("p","answer",data.work.body));
        content.append(work);
      }
      const label=node("label"),destination=node("span","","Your answer to ");
      destination.append(recipient);
      label.append(destination,input);
      const scope=node("small","","Private direction only. Permissions and external systems stay unchanged.");
      scope.id="decision-scope";
      content.append(label,scope,draftHint);
      status.textContent="";
      // On a short screen the initial Later button can be below the fold
      // once the question loads. Start at the question, without opening a
      // software keyboard or interfering with an explicit Retry handoff.
      if(!trigger&&document.activeElement===later&&dialog.scrollHeight>dialog.clientHeight)
        question.focus({preventScroll:true});
      if(resume)reader.handoff(input);
      // Native focus may expose just the first caret in a short dialog.
      // A retry already owns its handoff. Only a new focus should reveal
      // the field unconditionally, then let the reader scroll away.
      if(document.activeElement===input)watchControl(input);
      input.onfocus=()=>{
        input.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
        watchControl(input);
      };
      // A deliberate return to the parked status cannot reacquire the old
      // keyboard handoff. Keep that current focus meaningful instead.
      if(document.activeElement===status){
        status.after(content);
        status.textContent="Decision loaded. Enter your answer below.";
      }
    }
    retry.onclick=()=>read(retry);
    await read();
    form.onsubmit=async e=>{
      e.preventDefault();
      if(!live()||!ready()||!data||item.sending)return;
      const body=item.changed?item.replay?.request.body:answerText();
      if(!body||!item.changed&&validateDraft(body))return;
      last=attemptFor(body)??{number:++serial,request:{request_id:crypto.randomUUID(),version:pinned,event_id:id,
        revision,member_id:data.lead_id,work_id:data.work_id,work_version:data.work_version,body}};
      const {request}=last;
      // Keep keyboard focus in the dialog before disabling the submitter.
      // A later Tab or scroll still belongs to the user.
      if(e.submitter===send&&document.activeElement!==send)send.focus({preventScroll:true});
      item.pendingReader=ownedReader(send,{port:dialog,current:live});
      // A reader can keep the loading notice above the question. Submission
      // feedback belongs next to Send. Move it before park gives it focus.
      if(status.nextElementSibling!==buttons)buttons.before(status);
      send.setAttribute("aria-describedby",status.id);
      const pending=()=>{
        item.sending=true;updateActions();
        progress("Sending…","Still sending…");
      };
      if(item.pendingReader)item.pendingReader.park(status,pending);
      else pending();
      try{
        const receipt=await api("decision",request);
        if(receipt?.ok!==true||receipt.version!==request.version||receipt.question_id!==id||
           receipt.member_id!==request.member_id||!validId(receipt.event_id)||
           receipt.event_id<=revision||("request_id" in receipt&&receipt.request_id!==request.request_id))
          throw Error("No matching decision receipt.");
        if(live()){finish();notice("Decision sent to "+who+".");}
      }catch(e){
        if(!live())return;
        const resume=item.pendingReader?.beforeApply();
        item.sending=false;
        // A conflict ends just the attempted request. Other refusals do
        // not settle a previous attempt, including an identical replay.
        const uncertain=temporary(e.status);
        last.limited=e.status===429;
        last.error=!uncertain&&e.status>=400&&e.status<500?e.message:"";
        if(e.status===409)unconfirmed.delete(body);
        else if(uncertain)unconfirmed.set(body,last);
        if(e.status===409||item.changed)item.stale();
        else updateActions();
        if(resume)item.pendingReader.handoff(send.disabled?later:send);
      }finally{item.pendingReader?.close();refresh();}
    };
  }
  return {open,close(){drafts.clear();close();},check};
}
