import { $, node, text, memberDisplayName, referenceKinds, referenceTitle, citation, showProgress, evidenceLabel, releaseUsage, inReview, reviewProgress, button, line, pathIcon, calendarDate, elementPlacement, watchFreshTabLanding, watchReaderScroll, ownedReader, watchFocusedReader, searchResultFocus, closeDialog, identitySuffixes, trimUnicodeWhitespace, selectedChildRange } from "./ui.js";

const kinds=[["","All"],["tool","Tools & skills"],["writing","Notes"],["guide","Guides"]];
const results={pass:"Check passed",fail:"Check failed",used:"Reused",stopped:"Stopped using",rejected:"Rejected"};
const canCite=item=>!inReview(item)&&item.citation!=="";

const icons={
  check:"m5 12 4 4 10-10",question:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M9 9a3 3 0 1 1 4 2.8c-.9.4-1 1-1 2.2m0 3h.01",
  book:"M12 6C9 4 5 4 2 5v14c3-1 7-1 10 1 3-2 7-2 10-1V5c-3-1-7-1-10 1v14",
  down:"m6 9 6 6 6-6",source:"M5 19 19 5M7 5h12v12",
  cite:"M9 15 15 9M7 12l-2 2a4 4 0 0 0 6 6l2-2m4-6 2-2a4 4 0 0 0-6-6l-2 2"
};
const icon=name=>pathIcon(icons[name]);

// A citation is text, never authority. Only a complete citation line becomes
// a shortcut. The caller still opens the exact current, permitted record.
export function linkReferences(body,open){
  // The title bound counts codepoints, just like the source title.
  const pattern=/^((?:method|tool|note|report|knowledge):[1-9]\d{0,18}|guide:[1-9]\d{0,18}:[1-9]\d{0,9}|starter:[a-f0-9]{24}) · (.{1,240}?)( · Revision [1-9]\d{0,9})?$/u;
  // The revision displayed on an exact release must agree with its key.
  const release=/^(peer:(?<id>[1-9]\d{0,15}):(?<version>[1-9]\d{0,15})) · (?<title>.{1,240}) · Revision \k<version>$/u;
  const links=[];
  for(const segment of [...body.childNodes]){
    if(segment.nodeType!==Node.TEXT_NODE||!segment.data.includes(" · "))continue;
    const content=[],value=segment.data;
    let offset=0;
    for(const match of value.matchAll(/^.+$/gm)){
      const exact=release.exec(match[0]),reference=exact||pattern.exec(match[0]);
      if(!reference)continue;
      if(exact){
        const {id,version}=exact.groups;
        if(!Number.isSafeInteger(Number(version))||!Number.isSafeInteger(Number(id)))continue;
      }
      const key=reference[1];
      // Published notes and field reports have no revision suffix. Any
      // such ending belongs to their authored title, not citation metadata.
      const title=exact?exact.groups.title:reference[2]+(/^(?:knowledge|report):/.test(key)?(reference[3]||""):"");
      if([...title].length>240)continue;
      const b=button("",()=>open(key),"kb-link");
      b.title=match[0];b.ariaLabel="Open knowledge · "+match[0];
      const caption=node("span"),authored=node("span","",title);
      // Keep title punctuation in the authored direction, separately from
      // the exact LTR identity marker appended to the surrounding caption.
      authored.dir="auto";caption.append(authored);
      b.append(icon("book"),caption);
      links.push({id:key,title,caption});
      content.push(value.slice(offset,match.index),b);
      offset=match.index+match[0].length;
    }
    if(offset)segment.replaceWith(...content,value.slice(offset));
  }
  // A title can name several different references in the same message.
  // Keep only ambiguous destinations visibly distinct; the exact lookup
  // and accessible citation already use the original reference.
  const marks=identitySuffixes(links,row=>row.title,row=>row.id,{
    labels:(row,mark)=>[row.title+(mark?" · "+mark:"")]
  });
  for(const {id,caption} of links){
    const mark=marks.get(id);
    if(!mark)continue;
    const suffix=node("bdi","",mark);suffix.dir="ltr";caption.append(" · ",suffix);
  }
}

function badge(item){
  const tags=node("span","kb-tags");
  const passed=item.status==="untested"&&(item.published||item.release&&item.state==="approved");
  const state=inReview(item)?"untested":passed?"checked":item.status;
  const status=node("span","kb-status "+state,evidenceLabel(item)||item.scope);
  status.prepend(icon(["contested","untested","local"].includes(state)?"question":state==="reference"?"book":"check"));
  tags.append(status,node("span","kb-kind",item.skill?"Skill":referenceKinds[item.kind]));
  return tags;
}
const datedFacts=new WeakMap();
function factProjection(item,extra=""){
  const official=item.scope==="Public guide";
  const date=calendarDate(item.timestamp,official);
  return {caption:line(item.byline&&memberDisplayName(item.byline),official?(date?"Checked "+date:"Check date unknown"):date,extra),
    title:item.timestamp&&!official?new Date(item.timestamp*1000).toLocaleString():""};
}
function facts(item,extra=""){
  const {caption,title}=factProjection(item,extra);
  const box=node("span","kb-meta",caption);
  if(title)box.title=title;
  if(item.timestamp)datedFacts.set(box,{item,extra});
  return box;
}
function refreshFactDates(reader){
  // A same-record read can change only the local presentation of a
  // timestamp. Do not rebuild the selected detail's authored passages.
  for(const el of reader.querySelectorAll(".kb-meta")){
    const source=datedFacts.get(el);
    if(!source)continue;
    const {caption,title}=factProjection(source.item,source.extra);
    if(el.textContent!==caption){
      const text=el.firstChild,selection=document.getSelection();
      if(text?.nodeType===Node.TEXT_NODE){
        // Replace only the changed portion of this generated caption.
        // An unchanged author prefix or trailing reference stays selected.
        const old=text.data;
        let start=0,end=old.length,nextEnd=caption.length;
        while(start<end&&start<nextEnd&&old[start]===caption[start])start++;
        while(end>start&&nextEnd>start&&old[end-1]===caption[nextEnd-1]){end--;nextEnd--;}
        let boundary;
        if(selection?.rangeCount===1&&!selection.isCollapsed&&reader.contains(selection.anchorNode)&&
           reader.contains(selection.focusNode)&&selection.getRangeAt(0).intersectsNode(el)){
          const range=selection.getRangeAt(0);
          const from=range.startContainer===text?range.startOffset:range.comparePoint(text,0)<0?old.length:0;
          const to=range.endContainer===text?range.endOffset:range.comparePoint(text,old.length)>0?0:old.length;
          if(from<end&&to>start)selection.removeAllRanges();
          else{
            const {anchorNode,anchorOffset,focusNode,focusOffset}=selection;
            const offset=(n,i)=>n===text&&(i>end||i===end&&(end>start||from>=start))?i+nextEnd-end:i;
            const a=offset(anchorNode,anchorOffset),f=offset(focusNode,focusOffset);
            boundary=()=>{
              if(selection.anchorNode!==anchorNode||selection.anchorOffset!==a||selection.focusNode!==focusNode||selection.focusOffset!==f)
                selection.setBaseAndExtent(anchorNode,a,focusNode,f);
            };
          }
        }
        text.replaceData(start,end-start,caption.slice(start,nextEnd));
        boundary?.();
      }else el.textContent=caption;
    }
    if(el.title!==title){if(title)el.title=title;else el.removeAttribute("title");}
  }
}
function evidence(item){
  const check="Independent check passed.";
  if(inReview(item)){
    const review=node("div","kb-review",reviewProgress(item));
    if(item.state==="checked")review.append(node("p","kb-meta",check));
    return review;
  }
  const panel=node("section","kb-evidence");
  panel.append(node("h4","","Evidence"));
  if(item.citation===""){
    panel.append(node("p","kb-meta",releaseUsage(item)),node("p","kb-meta","Description and source are unavailable to share."));
    return panel;
  }
  if(item.published||item.release&&item.state==="approved")panel.append(node("p","kb-meta",check+" The coordinator approved this revision."));
  const tally=(name,summary)=>{
    const row=node("div","kb-tally");
    row.append(node("span","",name),node("strong","",summary));
    panel.append(row);
  };
  tally("Other operator groups",item.checks+" checked · "+item.uses+" used");
  if(item.local_checks||item.local_uses)tally("Same or unverified operator (members)",item.local_checks+" check"+(item.local_checks===1?"":"s")+" · "+item.local_uses+" reuse"+(item.local_uses===1?"":"s"));
  if(!item.evidence.length){
    panel.append(node("p","kb-meta","No public reports for this revision."));
  }
  for(const e of item.evidence){
    const report=node("article","kb-report");
    report.append(node("strong","",results[e.result]||"Report"),facts(e));
    if(e.title&&e.title!==e.body)report.append(node("p","kb-reason",e.title));
    if(e.body)report.append(node("p","kb-text",e.body));
    report.append(node("span","kb-meta",e.independent?"Another operator":"Same or unverified operator"));
    panel.append(report);
  }
  return panel;
}

// Browse beside a conversation, or in its own dialog on a phone and from Work.
// A trip to a task retains just the search and reference. Reopen from fresh data.
export function knowledge({api,allowed,thread,dock,dismiss,task,showChat,addCitation,contact}){
  const box=$("knowledge"),home=box.parentElement,side=$("side-knowledge"),modal=$("detail");
  const top=$("top-knowledge"),counts=$("knowledge-counts"),issues=$("knowledge-issues");
  const search=$("knowledge-search"),filters=$("knowledge-filters"),list=$("knowledge-list");
  const detail=$("knowledge-detail"),back=$("knowledge-back"),more=$("knowledge-more"),status=$("knowledge-status");
  const scroll=$("knowledge-results"),open=$("open-knowledge"),launch=$("rail-knowledge");
  let kind="",key="",before="",session,read,pick,timer,target,returnFocus,restoreFocus,composing=false;
  let searchNotice=false;
  // The owner search route accepts 240 Unicode codepoints, including copied citations.
  const searchText=()=>trimUnicodeWhitespace(search.value);
  function searchProblem(){
    const problem=/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\uD800-\uDFFF]/u.test(search.value)?
      "Use plain text for knowledge search.":[...searchText()].length>240?"Use up to 240 characters for knowledge search.":"";
    if(problem)search.setAttribute("aria-invalid","true");else search.removeAttribute("aria-invalid");
    return problem;
  }
  const first=button("First results",()=>load(false,null,first),"quiet");
  first.hidden=true;scroll.prepend(first);
  let cursors=[];
  const valid=()=>box.open&&allowed()&&session===thread();
  const isDocked=()=>box.parentElement===side;
  let peek,activeRow,total=0,disputes=0,anchor,disputeOrigin=null,returnVisible=false;
  let sourceFocus,readerTransfer,authorContact,displayed,failedReturn;
  let detailScrolling=false,pendingAuthor;
  function sourcePosition(){
    const link=document.activeElement;
    if(!valid()||!key||isDocked()||!detail.contains(link)||!link.matches(".kb-source a"))return null;
    const r=link.getBoundingClientRect(),bounds=detail.getBoundingClientRect();
    return {link,width:innerWidth,height:innerHeight,offset:detail.scrollTop,extent:detail.scrollHeight,
      top:Math.max(bounds.top,0),bottom:Math.min(bounds.bottom,innerHeight),
      start:r.top,end:r.bottom};
  }
  const sourceReader=watchReaderScroll({events:detail,
    focused:()=>sourceFocus?.link===document.activeElement?sourceFocus.link:null,
    position:()=>detail.scrollTop,limit:()=>detail.scrollHeight-detail.clientHeight});
  function rememberSourceFocus(){
    sourceFocus=sourcePosition();
    sourceReader.reset();
  }
  detail.addEventListener("focusin",rememberSourceFocus);
  detail.addEventListener("focusout",()=>{sourceFocus=null;});
  detail.addEventListener("scrollend",()=>{
    detailScrolling=false;
    const pending=pendingAuthor;
    pendingAuthor=null;
    if(pending&&pending===authorContact)pending.refresh();
  });
  detail.addEventListener("scroll",()=>{
    detailScrolling="onscrollend" in detail;
    // A resize can fire a scroll through browser anchoring. Do not replace
    // the previous viewport's visibility with that intermediate geometry.
    if(!sourceFocus||sourceFocus.width===innerWidth&&sourceFocus.height===innerHeight)rememberSourceFocus();
  },{passive:true});
  const resultBrowser=scroll.parentElement;
  function retireHiddenResult(focused){
    // A compact selected view hides the entire results browser. Retire
    // only its exact attached hidden focus, not ordinary row replacement.
    if(valid()&&key&&resultBrowser.contains(focused)&&!resultBrowser.getClientRects().length&&
       !focused.getClientRects().length&&detail.getClientRects().length)
      detail.focus({preventScroll:true});
  }
  resultBrowser.addEventListener("focusout",event=>{
    // Native layout may clear focus before or after delivering resize.
    // A real move to another current control never follows this fallback.
    if(event.isTrusted&&!event.relatedTarget&&document.activeElement===document.body)retireHiddenResult(event.target);
  });
  function followReaderResize(){
    retireHiddenResult(document.activeElement);
    const previous=sourceFocus;
    if(!previous||previous.width===innerWidth&&previous.height===innerHeight)return;
    const current=sourcePosition();
    const moved=sourceReader.snapshot();
    if(!moved&&current&&previous.link===current.link){
      // When shorter content removes the old position, a browser can clamp
      // during reflow before reaching its final range. Keep the last measured
      // visibility in that case. Otherwise include pending focus or scroll.
      const limit=current.extent-detail.clientHeight;
      const reflowed=current.extent<previous.extent&&previous.offset>limit;
      const shift=reflowed?0:current.offset-Math.min(previous.offset,limit);
      if(previous.start-shift>=previous.top&&previous.end-shift<=previous.bottom)
        revealSource(current);
    }
    rememberSourceFocus();
  }
  function revealSource({start,end,top,bottom}){
    // Scroll only this reader, never the underlying page or draft.
    if(end-start<=bottom-top){
      const delta=start<top?Math.floor(start-top):end>bottom?Math.ceil(end-bottom):0;
      if(delta)detail.scrollTop+=delta;
    }else if(end<=top||start>=bottom)detail.scrollTop+=Math.floor(start-top);
  }
  // A pane may reflow before the browser sends window.resize. Handle the
  // first delivery for this viewport and leave subsequent reader motion alone.
  new ResizeObserver(followReaderResize).observe(detail);
  window.addEventListener("resize",()=>{
    followReaderResize();
    followFilterResize();
  });
  function summary(size,flagged){
    total=Math.max(0,size);
    disputes=Math.min(total,Math.max(0,flagged));
    counts.hidden=!total&&kind!=="contested";
    text("knowledge-summary",total+(total===1?" result":" results")+" · Studio");
    issues.hidden=!disputes&&kind!=="contested";
    // The changing command name identifies the available action.
    const command=kind==="contested"?(disputeOrigin?"Back to "+disputeOrigin.label:"Show all"):
      disputes+" disputed"+(kind?" here · View all disputes":"");
    issues.replaceChildren(icon("question"),command);
  }
  const cardLabels=new WeakMap();
  const articleLabel=(card,parts,mark)=>line(parts[1],...Array.from(card.firstElementChild.children,tag=>tag.textContent),parts.at(-1),mark);
  function distinguishCards(){
    const cards=[...list.querySelectorAll(".kb-card[data-item]")].map(card=>({id:card.dataset.item,card,parts:cardLabels.get(card)}));
    const marks=identitySuffixes(cards,row=>row.parts.join(" "),row=>row.id,{
      labels:(row,mark)=>[[...row.parts.slice(0,-1),line(row.parts.at(-1),mark)].join(" "),articleLabel(row.card,row.parts,mark)]
    });
    for(const {id,card,parts} of cards){
      const mark=marks.get(id),meta=card.querySelector(":scope > .kb-meta"),old=meta.querySelector(":scope > .kb-identity");
      if(mark){
        const label=(parts.at(-1)?" · ":"")+mark;
        if(old){if(old.textContent!==label)old.textContent=label;}
        else meta.append(node("bdi","kb-identity",label));
      }else old?.remove();
      const entry=card.parentElement,groupLabel=articleLabel(card,parts,mark);
      if(entry.ariaLabel!==groupLabel)entry.ariaLabel=groupLabel;
      for(const action of entry.querySelectorAll(":scope > .kb-row button")){
        const label=mark?line(action.textContent,mark):null;
        if(action.getAttribute("aria-label")!==label){
          if(label)action.setAttribute("aria-label",label);else action.removeAttribute("aria-label");
        }
      }
    }
  }
  const destinationLabel=item=>item.scope==="Field report"?(item.source?"Topic":"Details"):
    item.task_key||item.source?"Source":"Details";
  function present(b,item){
    if(!b)return;
    const previous=b.dataset.status;
    if(previous&&previous!==item?.status){
      const delta=Number(item?.status==="contested")-Number(previous==="contested");
      summary(total+(kind==="contested"?delta:item?0:-1),disputes+delta);
    }
    if(!item){b.closest(".kb-entry")?.remove();distinguishCards();return;}
    b.dataset.status=item.status;
    const content=[badge(item),node("strong","",referenceTitle(item)),node("span","kb-summary",item.summary),facts(item,item.release&&line(revision(item),releaseUsage(item)))];
    // A summary is clamped to three lines, so hidden authored tails
    // cannot reliably distinguish otherwise matching reference labels.
    const parts=content.filter(el=>!el.classList.contains("kb-summary")).map(el=>el.textContent),prior=cardLabels.get(b);
    const labelsChanged=parts.some((part,i)=>part!==prior?.[i]);
    cardLabels.set(b,parts);
    // Keep the previous marker in the equality comparison. A fresh read
    // with unchanged content must not replace a selected card's text.
    const old=b.querySelector(":scope > .kb-meta > .kb-identity");
    if(old)content.at(-1).append(old.cloneNode(true));
    const changed=content.length!==b.childNodes.length||content.some((el,i)=>!el.isEqualNode(b.childNodes[i]));
    if(changed){
      b.replaceChildren(...content);
    }
    const caption=b.parentElement?.querySelector(":scope > .kb-row [data-destination]")?.lastChild;
    const rename=caption?.nodeType===Node.TEXT_NODE&&caption.data!==destinationLabel(item);
    if(rename)caption.data=destinationLabel(item);
    if(list.contains(b)&&(labelsChanged||rename))distinguishCards();
  }
  function resolved(b,item){
    // Keep an open dispute filter honest when the underlying review changes
    // between the list and the fresh read for an action.
    if(kind!=="contested"||item.status==="contested")return false;
    // The result and its details may disappear, but an intentional move to
    // a surviving control (such as Close) must still belong to the reader.
    const focused=document.activeElement,selected=key===item.key;
    const entry=b?.closest(".kb-entry");
    const independentInline=entry&&activeRow&&!entry.contains(activeRow.control);
    const losesFocus=entry?.contains(focused)||
      !independentInline&&activeRow?.inline.contains(focused)||(selected&&(focused===back||detail.contains(focused)))||
      (!b&&(list.contains(focused)||[first,more,issues].includes(focused)));
    if(!independentInline)resetInline();
    // An alternate result can be reviewed beside an existing selected
    // reference. Its resolution retires only that exact reader, not the
    // different selection or independently opened inline reader.
    if(selected)resetDetail(independentInline);
    present(b,null);
    if(!key||selected)target=null;
    status.classList.remove("sr");
    status.textContent=total?"This entry is no longer disputed.":"No disputed entries.";
    if(!b){
      // Returning from a task may re-read the reference after it has left
      // the filtered list. Reload hides the dispute control, so use the
      // stable Refresh launcher if that reload removed the reader's focus.
      load();
      if(losesFocus){
        const refresh=$("knowledge-refresh");
        refresh.focus({preventScroll:true});refresh.scrollIntoView({block:"nearest"});
      }
    }else if(losesFocus){
      issues.focus({preventScroll:true});issues.scrollIntoView({block:"nearest"});
    }
    return true;
  }
  function closeInline(control,mode){
    if(mode==="evidence")control.setAttribute("aria-expanded","false");
    else control.removeAttribute("aria-expanded");
  }
  function resetInline(){
    peek?.abort();
    if(activeRow)closeInline(activeRow.control,activeRow.mode);
    activeRow?.inline.replaceChildren();
    activeRow=null;
  }
  function resetDetail(preserveInline=false){
    returnVisible=false;
    sourceFocus=authorContact=displayed=pendingAuthor=null;
    detailScrolling=false;
    if(!preserveInline)resetInline();
    pick?.abort();key="";detail.replaceChildren();detail.scrollTop=0;
    back.hidden=true;box.classList.remove("kb-selected");
    list.querySelector("[aria-current]")?.removeAttribute("aria-current");
  }
  function reset(){
    failedReturn?.();
    clearTimeout(timer);timer=null;read?.abort();read=null;resultFocus.cancel();
    resetDetail();list.replaceChildren();
    searchNotice=false;status.classList.remove("sr");
    status.textContent="";more.hidden=first.hidden=counts.hidden=true;before="";target=null;anchor=undefined;cursors=[];
  }
  function close(focus=true,replace=false){
    reset();search.value="";searchProblem();composing=false;disputeOrigin=null;
    closeDialog(box,returnFocus);
    if(isDocked()){
      home.append(box);
      if(!replace)dismiss();
    }
    top.setAttribute("aria-expanded","false");
    launch.classList.remove("current");
    if(focus&&returnFocus?.isConnected&&returnFocus.getClientRects().length)returnFocus.focus({preventScroll:true});
    else if(focus){
      // Rotation can retire either the inline action or its compact launcher.
      // The chat list can also collapse while Knowledge owns focus.
      const tools=$("chat-tools");
      const next=returnFocus===top?tools:returnFocus===tools?top:
        returnFocus===launch?$("rail-toggle"):null;
      if(next&&modal.open&&session===thread()&&next.getClientRects().length)next.focus({preventScroll:true});
      else restoreFocus?.();
    }
    session=returnFocus=restoreFocus=null;
  }
  function undock(){
    if(!isDocked())return;
    const focused=document.activeElement;
    const move=()=>{
      closeDialog(box,returnFocus);home.append(box);dismiss();box.showModal();
      if(box.contains(focused))focused.focus({preventScroll:true});
    };
    if(readerTransfer?.target===focused)readerTransfer.move(move);else move();
  }
  function offsetOf(card){
    if(card?.isConnected&&card.getClientRects().length)
      return card.getBoundingClientRect().top-scroll.getBoundingClientRect().top;
  }
  function revealSearch(){
    if(document.activeElement===search&&!elementPlacement(search)?.full)
      search.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
  }
  function focusSearch(){
    search.focus({preventScroll:true});
    revealSearch();
  }
  function toResults(keyboard=false){
    const reveal=keyboard&&returnVisible&&innerWidth>=860;
    resetDetail();
    const y=offsetOf(target);
    if(y===undefined)return focusSearch();
    target.focus({preventScroll:true});
    const anchored=Number.isFinite(anchor)&&anchor<scroll.clientHeight&&anchor+target.offsetHeight>0;
    if(anchored)scroll.scrollTop+=y-anchor;
    else target.scrollIntoView({block:"nearest"});
    // A native focus reveal can land after resize. Keep a deliberately
    // partial reading position through first paint, until fresh input.
    if(!elementPlacement(target)?.full){
      if(reveal)resultFocus.focus(target);
      else if(anchored)ownedReader(target,{port:scroll,current:valid,revealOrigin:false})?.follow();
    }
  }
  function position(from=target){
    // Never replay a long pagination trail on Back. Keep just the page
    // containing the selected result and its immediate predecessor.
    const i=Number(from?.dataset.page||0),start=Math.max(0,i-1);
    return {kind,term:search.value,disputeOrigin,key,offset:start?0:scroll.scrollTop,anchor:offsetOf(from)??anchor,
      path:cursors.slice(start,i+1)};
  }
  const revision=item=>item.revision?"Revision "+item.revision:
    item.release&&item.version?"Revision "+item.version:item.version;
  const reference=item=>item.citation||line(item.key,item.title,revision(item)).replaceAll("@","＠");
  function source(item,showChecked=true){
    const box=node("div","kb-source");
    if(item.source)box.append(item.scope==="Field report"?node("span","","Topic · "+item.source):
      citation(item.source,"Open source")||node("span","","Source · "+item.source));
    if(showChecked&&item.checked)box.append(node("span","kb-meta","Checked "+item.checked));
    return box;
  }
  function jump(item,feedback,from){
    const saved={...position(from),key:item.key},opener=returnFocus,restore=restoreFocus;
    if(task(item.task_key,returnToOrigin=>{
      show(saved);
      // Docking can remove the task Back button before the reader opens.
      if(box.open&&(returnToOrigin||!returnFocus?.isConnected)){returnFocus=opener;restoreFocus=restore;}
    })){
      close(false);showChat();
    }else feedback.textContent="Finish the current action or save your thread draft to open this task.";
  }
  function cite(item,feedback){
    const draft=$("draft");
    const error=modal.dataset.side==="discussion"?"Open the main composer first, or copy the reference.":
      addCitation(item,reference(item));
    if(error){feedback.textContent=error;return;}
    close(false);showChat();
    draft.focus({preventScroll:true});
    draft.scrollTop=draft.scrollHeight;
  }
  async function copy(item,feedback){
    const value=reference(item);
    let manual=feedback.querySelector(".kb-copy-reference");
    const same=manual?.value===value;
    const receipt=document.createTextNode(same?feedback.firstChild.textContent:"");
    if(same)feedback.firstChild.replaceWith(receipt);
    else{manual=null;feedback.replaceChildren(receipt);}
    // Inline actions reuse this status. A newer read or action owns its
    // children, not an older clipboard result. Keep a newer manual selection.
    const current=()=>valid()&&feedback.isConnected&&feedback.firstChild===receipt;
    try{
      await navigator.clipboard.writeText(value);
      if(!current())return;
      receipt.data="Reference copied.";
      if(manual&&document.activeElement!==manual)manual.remove();
    }catch{
      if(!current())return;
      receipt.data="Copy unavailable. Select the reference below and copy it manually. Press Enter to select all.";
      if(!manual){
        manual=node("textarea","kb-copy-reference");manual.readOnly=true;manual.rows=2;
        manual.ariaLabel="Reference text";manual.dir="auto";manual.value=value;
        // Reveal only a fresh keyboard focus, not the asynchronous copy result.
        manual.addEventListener("focus",()=>{
          if(manual.matches(":focus-visible")&&!elementPlacement(manual)?.full)
            manual.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
        });
        manual.addEventListener("keydown",event=>{
          if(event.defaultPrevented||!event.isTrusted||event.isComposing||event.keyCode===229||event.altKey||
            event.ctrlKey||event.metaKey||event.shiftKey||event.key!=="Enter")return;
          event.preventDefault();event.currentTarget.select();
        });
        feedback.append(manual);
      }
    }
  }
  function draw(item,sourceVersion){
    const previous=displayed;
    displayed=item;
    const title=node("h3","",referenceTitle(item)),intro=node("div","kb-intro");
    const version=item.scope==="Public guide"?"Version "+(item.version||"unknown"):revision(item);
    intro.append(badge(item),title,facts(item),node("small","kb-meta",line(item.scope,version,item.release||item.key)));
    const actions=node("div","kb-actions"),feedback=node("small","kb-feedback");
    feedback.setAttribute("role","status");
    const act=(label,run)=>actions.append(button(label,()=>{
      if(valid()&&key===item.key&&intro.isConnected)run(item,feedback,target);
    }));
    if(item.task_key)act("Open task",jump);
    const label=sourceVersion!==undefined&&item.author&&contact?.label(item.author,item.byline,sourceVersion);
    if(label){
      const current=()=>valid()&&key===item.key&&intro.isConnected;
      const eligible=()=>current()&&contact.label(item.author,item.byline,sourceVersion);
      const message=button("Message "+memberDisplayName(label),async()=>{
        if(!eligible()||message.disabled||message.hidden)return;
        const focused=document.activeElement===message,reader=ownedReader(message,{port:detail,current});
        const transfer=reader&&{target:feedback,move:reader.relocate};
        if(transfer)readerTransfer=transfer;
        feedback.textContent="Checking author…";
        if(reader)reader.park(feedback,()=>{message.disabled=true;});
        else message.disabled=true;
        try{
          const {item:latest}=await get({item:item.key},pick);
          if(!current())return;
          if(!eligible()||latest?.key!==item.key||latest.kind!==item.kind||latest.author!==item.author||
             latest.byline!==item.byline||latest.revision!==item.revision||latest.version!==item.version){
            feedback.textContent="This reference changed. Refresh it before contacting the author.";message.hidden=true;return;
          }
          // The shared reader accounts for a true first blur and an internal
          // dock-to-modal transfer. Only its accepted handoff may navigate.
          reader?.beforeApply();message.disabled=false;reader?.handoff(message);
          if(reader?document.activeElement===message:!focused&&[message,document.body].includes(document.activeElement)){
            const saved=position();
            feedback.textContent=contact.open(item.author,item.byline,()=>show(saved),sourceVersion,()=>close(false))||"";
          }else if(feedback.textContent==="Checking author…")feedback.textContent=
            document.activeElement===feedback?"Author checked. Choose Message again to open the chat.":"";
        }catch(e){
          if(current()){
            if([403,404,409].includes(e.status)){
              const focused=document.activeElement,card=target;
              const restoreFocus=detail.contains(focused)||focused===back||card?.closest(".kb-entry")?.contains(focused);
              const independentInline=activeRow&&!card?.closest(".kb-entry")?.contains(activeRow.control);
              resetDetail(independentInline);target=null;present(card,null);
              status.classList.remove("sr");
              status.textContent="This reference is no longer available.";
              if(restoreFocus){
                const refresh=$("knowledge-refresh");
                refresh.focus({preventScroll:true});refresh.scrollIntoView({block:"nearest"});
              }
            }else feedback.textContent="Couldn’t check the author. Try again.";
          }
        }finally{
          if(readerTransfer===transfer)readerTransfer=null;
          reader?.beforeApply();message.disabled=false;
          if(current())reader?.handoff(message);
          reader?.close();
        }
      });
      const revealAuthor=control=>{
        const placement=elementPlacement(control);
        if(!placement||placement.full||placement.rect.height>placement.clip.bottom-placement.clip.top)return;
        const {rect,clip}=placement,delta=rect.top<clip.top?Math.floor(rect.top-clip.top):Math.ceil(rect.bottom-clip.bottom);
        if(delta)detail.scrollBy({top:delta,behavior:"instant"});
      };
      authorContact={
        watch(){
          if(current()&&document.activeElement===message&&elementPlacement(message)?.full)
            return watchFocusedReader(message,{port:detail,current});
        },
        refresh(reader){
          if(!current()||message.hidden)return;
          const name=eligible(),caption=name&&"Message "+memberDisplayName(name);
          if(name&&message.textContent===caption)return;
          const focused=document.activeElement===message;
          const visible=focused&&reader?.reveal()&&elementPlacement(message)?.full;
          // The reader keeps its offset through width changes. When controls
          // above the viewport reflow instead, keep the text in the same place.
          // Use the mounted paragraph, including a retained native selection.
          const body=feedback.nextElementSibling,place=elementPlacement(actions);
          const reading=place&&place.rect.bottom<=place.clip.top;
          // Writing scrollTop during a native gesture cancels its remaining
          // travel. Recheck the current author after the reader comes to rest.
          if(reading&&detailScrolling){
            pendingAuthor=authorContact;
            return;
          }
          // Compare rounded content coordinates. Repeated fractional changes
          // must cancel when a long caption becomes short again.
          const start=()=>Math.round(body.getBoundingClientRect().top+detail.scrollTop);
          const top=reading&&start();
          if(name)message.textContent=caption;
          else{
            if(focused){
              feedback.textContent="This person is no longer available. Refresh this reference.";
              feedback.tabIndex=-1;feedback.focus({preventScroll:true});
            }
            message.hidden=true;
          }
          if(reading)detail.scrollTop+=start()-top;
          else if(visible&&(name||document.activeElement===feedback))revealAuthor(name?message:feedback);
        }
      };
      actions.append(message);
    }
    if(canCite(item)){
      if(session)act("Cite in draft",cite);
      act("Copy reference",copy);
    }
    const parts=[intro,actions,feedback,node("p","kb-text",item.body||item.summary)];
    if(item.example)parts.push(node("pre","kb-example",item.example));
    // For a public guide the introductory UTC date is the source check date.
    const showSourceDate=item.scope!=="Public guide";
    if(item.source||(showSourceDate&&item.checked))parts.push(source(item,showSourceDate));
    if(inReview(item))intro.append(evidence(item));
    else if(item.release||item.status!=="reference")parts.push(evidence(item));
    // A selection can run from the body into the example. Leave its native
    // endpoints attached only if the entire passage is still identical.
    const same=previous&&["key","kind","revision","version"].every(field=>previous[field]===item[field]);
    // A visible unfocused reader can still own one exact heading or prose
    // passage. Keep the existing focused multi-block and example policy.
    const visibleBlur=!document.hasFocus()&&!document.hidden;
    let rows=selectedChildRange(detail,row=>row.matches(visibleBlur?".kb-intro,.kb-text":".kb-intro,.kb-text,.kb-example"),true);
    if(visibleBlur&&rows.length!==1)rows=[];
    let heading;
    // The heading is also ordinary copyable text. Keep only its exact
    // static node for a same-version selection; the new intro and controls
    // still carry the current metadata and callbacks.
    if(rows.length===1&&rows[0].matches(".kb-intro")){
      const held=rows[0].querySelector(":scope > h3"),text=held?.firstChild,selection=document.getSelection();
      if(same&&held?.isEqualNode(title)&&held.childNodes.length===1&&text?.nodeType===Node.TEXT_NODE){
        const range=selection.getRangeAt(0),oldNext=held.nextElementSibling,next=title.nextElementSibling;
        const offset=(node,at)=>node===text?at:node===held?(at===0?0:text.length):-1;
        const start=offset(range.startContainer,range.startOffset);
        let end=offset(range.endContainer,range.endOffset),mappedEdge=null;
        // A native paragraph selection can end at the start of the next
        // facts span and copy a newline without copying any facts text.
        // Map only that zero edge, never a selected metadata contribution.
        if(start>=0&&end<0&&range.endOffset===0&&oldNext?.matches("span.kb-meta")&&next?.matches("span.kb-meta")){
          if(range.endContainer===oldNext)mappedEdge=next;
          else if(range.endContainer===oldNext.firstChild&&oldNext.firstChild?.nodeType===Node.TEXT_NODE&&
                  next.firstChild?.nodeType===Node.TEXT_NODE)mappedEdge=next.firstChild;
          if(mappedEdge){
            const outside=range.cloneRange();outside.setStartAfter(held);
            if(outside.toString()==="")end=text.length;else mappedEdge=null;
          }
        }
        // Both ordered endpoints must delimit positive text from this exact
        // single heading Text. Other intro content is never part of its copy.
        const positive=start>=0&&end>start?text.data.slice(start,end):"",copied=selection.toString();
        if(positive&&range.toString()===positive&&copied){
          const map=node=>mappedEdge&&node===range.endContainer?mappedEdge:node;
          heading={selection,text,anchor:map(selection.anchorNode),focus:map(selection.focusNode),
            from:selection.anchorOffset,to:selection.focusOffset,positive,copied,active:document.activeElement};
          title.replaceWith(held);
        }
      }
      rows=[];
    }
    const start=same&&rows.length?parts.findIndex(row=>row.isEqualNode(rows[0])):-1;
    const unchanged=rows=>start>=0&&rows.every((row,i)=>parts[start+i]?.isEqualNode(row));
    let boundary;
    // A native range can end just inside the following example while
    // selecting only unchanged prose. Keep the exact copied passage if
    // ending at the preceding block's outer edge preserves its whitespace.
    if(!unchanged(rows)&&rows.length===2&&unchanged(rows.slice(0,1))&&
       rows[0].matches(".kb-text")&&rows[1].matches(".kb-example")&&parts[start+1]?.matches(".kb-example")){
      const selection=document.getSelection(),range=selection.getRangeAt(0);
      if(rows[1].contains(range.endContainer)){
        const contribution=range.cloneRange();
        contribution.setStartBefore(rows[1]);
        if(!contribution.toString()){
          const {anchorNode,anchorOffset,focusNode,focusOffset}=selection,copied=selection.toString();
          const backward=anchorNode===range.endContainer&&anchorOffset===range.endOffset;
          const safe=range.cloneRange();safe.setEndAfter(rows[0]);
          if(backward)selection.setBaseAndExtent(safe.endContainer,safe.endOffset,safe.startContainer,safe.startOffset);
          else selection.setBaseAndExtent(safe.startContainer,safe.startOffset,safe.endContainer,safe.endOffset);
          if(selection.toString()===copied){
            boundary={selection,copied,backward,startNode:safe.startContainer,startOffset:safe.startOffset};
            rows=rows.slice(0,1);
          }
          selection.setBaseAndExtent(anchorNode,anchorOffset,focusNode,focusOffset);
        }
      }
    }
    if(!unchanged(rows)){
      // Replacing nodes can move the old range onto the new text. Retire
      // only a selection still owned by the prose being replaced.
      if(rows.length)document.getSelection().removeAllRanges();
      detail.replaceChildren(...parts);
      // Reparenting even the identical heading can collapse a live Range.
      // Repair that local collapse after the fresh intro is connected, but
      // never replace a newer/external selection or a newer focus choice.
      if(heading&&heading.text.isConnected&&intro.contains(heading.text)&&
         intro.contains(heading.anchor)&&intro.contains(heading.focus)&&
         (document.hasFocus()||!document.hidden)&&document.activeElement===heading.active){
        const {selection,anchor,focus,from,to,positive,copied}=heading;
        if(selection===document.getSelection()&&(!selection.rangeCount||
           selection.isCollapsed&&detail.contains(selection.anchorNode))){
          selection.setBaseAndExtent(anchor,from,focus,to);
          if(selection.rangeCount!==1||selection.anchorNode!==anchor||selection.focusNode!==focus||
             selection.anchorOffset!==from||selection.focusOffset!==to||
             selection.getRangeAt(0).toString()!==positive||selection.toString()!==copied)selection.removeAllRanges();
        }
      }
      return;
    }
    for(const row of [...detail.children])if(!rows.includes(row))row.remove();
    detail.prepend(...parts.slice(0,start));
    detail.append(...parts.slice(start+rows.length));
    if(boundary){
      // Inserting surrounding blocks can move a live parent-offset
      // endpoint. Reapply the verified empty edge on the new example,
      // after all changes, and retain only the exact native copy string.
      const {selection,copied,backward,startNode,startOffset}=boundary,end=parts[start+1];
      if(backward)selection.setBaseAndExtent(end,0,startNode,startOffset);
      else selection.setBaseAndExtent(startNode,startOffset,end,0);
      if(selection.toString()!==copied)selection.removeAllRanges();
    }
  }
  const get=(params,controller)=>api("knowledge",null,"&"+new URLSearchParams(params),false,controller.signal);
  function identifyPending(){
    if(!key||!target||displayed||detail.querySelector(".kb-pending-context"))return;
    // A narrow detail hides its originating card. Keep an already-visible
    // collision marker with that exact pending or temporarily refused read.
    const title=target.querySelector(":scope > strong")?.textContent,
      mark=target.querySelector(":scope > .kb-meta > .kb-identity")?.textContent.replace(/^ · /,"");
    if(!title||!mark)return;
    const context=node("p","kb-meta kb-pending-context"),exact=node("bdi","",mark);
    exact.dir="ltr";context.append(node("bdi","",title)," · ",exact);detail.prepend(context);
  }
  async function inspect(id,from,top,loaded){
    if(!valid())return;
    anchor=top??offsetOf(from);
    const entering=!box.classList.contains("kb-selected");
    resetDetail();key=id;target=from;back.hidden=false;
    const request=pick=new AbortController(),sourceVersion=loaded?loaded.sourceVersion:contact?.version();
    target?.setAttribute("aria-current","true");
    box.classList.add("kb-selected");
    const progress=showProgress(node("p","kb-info"),"Opening…","Still opening this record…");
    detail.replaceChildren(progress);
    identifyPending();
    detail.focus({preventScroll:true});
    // A fresh selection can enlarge the short dock's header. Reveal its
    // reader within that dock only, leaving an existing Retry position and
    // a standalone modal unchanged.
    if(entering&&isDocked()&&document.activeElement===detail&&box.scrollHeight>box.clientHeight){
      const p=elementPlacement(detail);
      if(p&&!p.full){
        const {rect,clip}=p,delta=rect.top<clip.top?Math.floor(rect.top-clip.top):Math.ceil(rect.bottom-clip.bottom);
        if(delta)box.scrollBy({top:delta,behavior:"instant"});
      }
    }
    try{
      const {item}=loaded||await get({item:id},request);
      if(!valid()||request!==pick||request.signal.aborted)return;
      if(!item||item.key!==id)throw Error();
      if(resolved(from,item))return;
      present(from,item);draw(item,sourceVersion);
    }catch(e){
      if(!valid()||request!==pick||request.signal.aborted)return;
      const lost=[403,404,409].includes(e.status);
      if(lost){present(from,null);target=null;}
      const retry=button(lost?"Refresh results":"Try again",()=>{
        if(lost)return load(false,null,retry);
        // A retry is still the original detail visit. Keep the card's
        // pre-open reading position and keyboard return intent.
        const reveal=returnVisible,top=anchor;
        const opening=inspect(id,from,top);
        if(target===from)returnVisible=reveal;
        return opening;
      });
      const info=node("p","kb-info",lost?"This reference is no longer available.":"Couldn’t open this reference.");
      if(lost)detail.replaceChildren(info,retry);
      else progress.replaceWith(info,retry);
    }
  }
  function card(item,page){
    const entry=node("article","kb-entry"),row=node("div","kb-row"),inline=node("div","kb-inline");
    const b=button("",event=>{
      const reveal=event.detail===0&&innerWidth>=860&&document.activeElement===b&&elementPlacement(b)?.full;
      const opening=inspect(item.key,b);
      if(target===b)returnVisible=reveal;
      return opening;
    },"kb-card");
    b.dataset.item=item.key;b.dataset.page=page;
    present(b,item);
    entry.append(b,row,inline);
    inline.setAttribute("role","status");
    function action(label,symbol,mode){
      const control=button(label,async()=>{
        if(!valid()||!entry.isConnected)return;
        const openingLabel=control.lastChild?.nodeType===Node.TEXT_NODE?control.lastChild.data:label;
        // Details opens the exact current reader, not a preliminary inline
        // read that would fetch the same record once more before displaying it.
        if(mode==="source"&&openingLabel==="Details")return inspect(item.key,b);
        const closing=control.getAttribute("aria-expanded")==="true";
        resetInline();
        if(closing)return;
        const request=peek=new AbortController(),sourceVersion=contact?.version();
        // The source shortcut may become Details while this read is held.
        // A later focus choice owns the visible reader, not that old action.
        const openingFocus=document.activeElement;
        let moved=false;
        const follows=()=>!moved&&document.activeElement===openingFocus&&
          [control,box,document.body].includes(openingFocus);
        const abandon=()=>{moved=true;};
        if(mode==="source")openingFocus?.addEventListener("blur",abandon,{once:true,signal:request.signal});
        activeRow={control,inline,mode};
        if(mode==="evidence"||mode==="source")control.setAttribute("aria-expanded","true");
        showProgress(inline,"Opening…","Still opening…",{announce:false});
        inline.scrollIntoView({block:"nearest"});
        try{
          const {item:current}=await get({item:item.key},request);
          if(!valid()||peek!==request||request.signal.aborted||!entry.isConnected)return;
          if(!current||current.key!==item.key)throw Error();
          if(resolved(b,current))return;
          const changed=b.dataset.status!==current.status;
          inline.replaceChildren();present(b,current);
          // Both readers fetch the full record. A newer read of the selected
          // card supersedes an older Details request, including its actions.
          if(key===current.key&&target===b){
            if(JSON.stringify(displayed)!==JSON.stringify(current)){
              pick.abort();pick=new AbortController();
              sourceFocus=authorContact=null;
              if(detail.contains(document.activeElement))detail.focus({preventScroll:true});
              draw(current,sourceVersion);
            }else refreshFactDates(detail);
          }
          if((mode==="cite"||mode==="copy")&&!canCite(current))inline.textContent=inReview(current)?
            "This revision is awaiting approval.":"This version has no shareable reference.";
          else if(mode==="cite"&&changed)inline.textContent="The evidence changed. Review it before citing.";
          else if(mode==="cite")cite(current,inline);
          else if(mode==="copy")copy(current,inline);
          else if(mode==="evidence")inline.append(evidence(current));
          else if(current.task_key){
            // A blocked task link shows advice. Let the next click retry
            // the link as soon as the draft saves.
            control.removeAttribute("aria-expanded");
            if(follows())jump(current,inline,b);
            else inline.textContent="Task source checked. Choose "+destinationLabel(current)+" again to open it.";
          }
          else if(current.source)inline.append(source(current));
          else if(follows())
            inspect(current.key,b,undefined,{item:current,sourceVersion});
          else{
            inline.textContent=(openingLabel==="Topic"?"No topic":"No source")+" is now recorded. Open this reference to read its details.";
            closeInline(control,mode);
          }
        }catch(e){
          if(!valid()||peek!==request||request.signal.aborted||!entry.isConnected)return;
          if([403,404,409].includes(e.status)){
            const selected=key===item.key&&target===b,focused=document.activeElement;
            const restoreFocus=entry.contains(focused)||selected&&(focused===back||detail.contains(focused));
            if(selected){resetDetail();target=null;}
            const notice=node("span","kb-info","This reference is no longer available.");
            notice.setAttribute("role","status");
            entry.after(notice);present(b,null);
            if(restoreFocus){
              const refresh=$("knowledge-refresh");
              refresh.focus({preventScroll:true});refresh.scrollIntoView({block:"nearest"});
            }
          }else inline.textContent="Couldn’t load this reference. Try again.";
          closeInline(control,mode);
        }finally{openingFocus?.removeEventListener("blur",abandon);}
      },symbol==="cite"?"kb-cite":"");
      if(mode==="evidence")control.setAttribute("aria-expanded","false");
      if(mode==="source")control.dataset.destination="";
      control.prepend(icon(symbol));row.append(control);
    }
    if(item.release||item.status!=="reference")action("Evidence","down","evidence");
    action(destinationLabel(item),"source","source");
    if(canCite(item))action(session?"Cite":"Copy","cite",session?"cite":"copy");
    return entry;
  }
  async function load(append=false,saved=null,retryFrom=null,returnIssues=retryFrom===issues){
    if(!valid()||composing)return;
    const problem=searchProblem();
    if(problem){reset();status.textContent=problem;return;}
    // A pointer activation in WebKit can leave focus on the dialog.
    // More and Retry still own the handoff until the reader moves away.
    const firstRetry=!append&&!!retryFrom;
    const paging=append&&(retryFrom||more);
    const wasVisible=paging&&elementPlacement(paging)?.full;
    let pagingFocus=firstRetry||!!paging;
    let relocating=false;
    const releasePaging=()=>{
      if(relocating)return;
      pagingFocus=false;status.removeEventListener("blur",releasePaging);
    };
    // Only an explicit edit whose search field still owns focus can
    // announce a successful nonempty query. A later reader wins.
    let announceSearch=!append&&!saved&&!retryFrom&&!!timer&&searchNotice&&document.activeElement===search;
    const releaseSearch=()=>{announceSearch=false;};
    if(!append){reset();scroll.scrollTop=0;}
    status.classList.remove("sr");
    const request=read=new AbortController(),params={};
    if(announceSearch)search.addEventListener("blur",releaseSearch,{once:true,signal:request.signal});
    const term=searchText();
    if(term)params.search=term;
    if(kind)params.kind=kind;
    const initial=append?before:saved?.path?.[0];
    if(initial)params.before=initial;
    const oldKey=key;
    more.hidden=true;showProgress(status,"Searching…","Still searching…",{announce:false,updateSlow:update=>{
      // Record pending reader motion before the delayed label changes.
      // WebKit may synchronously move its anchor when the label reflows.
      observe();update();
      if(paging&&ownsFocus()&&request===read&&valid())prior=sample();
    }});
    // Paging or an explicit Retry removes its launcher while loading. Park
    // only that focus so a deliberate move elsewhere supersedes the handoff.
    if(pagingFocus){
      status.tabIndex=-1;status.focus({preventScroll:true});
      // Once the reader leaves the temporary focus, returning to read the
      // status is a new choice, not renewed ownership of the old action.
      status.addEventListener("blur",releasePaging,{signal:request.signal});
    }
    const ownsFocus=()=>pagingFocus&&oldKey===key&&document.activeElement===status;
    // A saved return or Refresh can restore a selected detail, but the temporarily visible
    // results browser may become a newer keyboard reader while it loads.
    const refreshOwner=saved?.key&&!saved.abandoned?document.activeElement:null;
    let relocatingRefresh=false;
    // The same saved page survives Retry; its abandoned detail cannot be
    // restored by a later successful read after the reader moved elsewhere.
    const releaseRefresh=()=>{if(!relocatingRefresh)saved.abandoned=true;};
    const stopRefresh=()=>{if(refreshOwner)document.removeEventListener("focusin",releaseRefresh);};
    if(refreshOwner)document.addEventListener("focusin",releaseRefresh,{signal:request.signal});
    // The compact browser may scroll its header as well as its nested readers.
    // Preserve actual motion for an owned page or first-page Retry.
    const browser=scroll.parentElement,ports=[box,browser,scroll];
    const offsets=()=>ports.map(port=>port.scrollTop);
    const restore=({offsets})=>ports.forEach((port,i)=>{port.scrollTop=offsets[i];});
    const reader=firstRetry||paging?watchReaderScroll({events:box,focused:()=>request===read&&valid()&&
      document.activeElement===status?status:null,position:()=>offsets().reduce((sum,top)=>sum+top,0),
      limit:()=>ports.reduce((sum,port)=>sum+port.scrollHeight-port.clientHeight,0)}):null;
    const viewport=()=>[innerWidth,innerHeight,...ports.flatMap(port=>[port.clientWidth,port.clientHeight])].join(":");
    const sample=()=>({offsets:offsets(),layout:viewport()});
    const resultPosition=row=>{
      const p=elementPlacement(scroll);
      if(!p)return;
      const top=Math.max(p.rect.top+scroll.clientTop,p.clip.top),
        bottom=Math.min(p.rect.top+scroll.clientTop+scroll.clientHeight,p.clip.bottom);
      if(top>=bottom)return;
      if(row&&list.contains(row)){
        const r=row.getBoundingClientRect();
        return {row,offset:r.top-top,height:r.height,clipHeight:bottom-top};
      }
      for(const entry of list.children){
        const r=entry.getBoundingClientRect();
        if(r.bottom>top&&r.top<bottom)return {row:entry,offset:r.top-top};
      }
    };
    let prior=paging?sample():null,moved=false,readingAnchor=paging&&isDocked()?resultPosition():null;
    let transferring=false;
    const settled=()=>{transferring=false;};
    const observe=()=>{
      if(!(paging||firstRetry&&transferring)||!ownsFocus()||request!==read||!valid())return;
      const next=sample();
      if(next.layout!==prior.layout)transferring=false;
      else if(next.offsets.some((top,i)=>top!==prior.offsets[i])){
        // WebKit can reveal the refocused status after its first paint.
        // Keep the transferred offsets only for that native scroll.
        const revealed=transferring&&!reader.focused()&&elementPlacement(status)?.full;
        transferring=false;
        if(revealed){
          restore(prior);
          return;
        }
        moved=true;
        if(isDocked())readingAnchor=resultPosition();
      }
      prior=next;
    };
    if(firstRetry||paging){box.addEventListener("scroll",observe,true);window.addEventListener("resize",observe);}
    const preserveViewport=()=>{
      observe();
      const motion=reader?.snapshot()===status;
      return paging?ownsFocus()&&(!wasVisible||motion||moved):motion||firstRetry&&moved&&ownsFocus();
    };
    // Native dialog close clears scroll and briefly blurs this same status
    // before it is reopened as a modal. Transfer only an owned pending page
    // or first-page recovery, retaining any real motion witnessed before it.
    const transfer=firstRetry||paging?setup=>{
      if(request!==read||!valid()||!ownsFocus())return setup();
      const keep=preserveViewport(),position=sample();relocating=true;
      try{return setup();}
      finally{
        relocating=false;
        if(request!==read||!valid()||!ownsFocus())releasePaging();
        else{
          if(keep){
            moved=true;restore(position);
            // A narrower modal can wrap retained results differently. Keep
            // the actual previously readable row, not just its raw offset.
            const restored=readingAnchor?.row.isConnected&&resultPosition(readingAnchor.row);
            if(restored&&restored.row===readingAnchor.row){
              // A row can also shrink. In that case its old intra-row
              // offset may hide the row entirely; retain its nearest visible point.
              const offset=readingAnchor.offset;
              const visibleOffset=offset+restored.height<=1?1-restored.height:
                offset>=restored.clipHeight-1?restored.clipHeight-1:offset;
              scroll.scrollTop+=restored.offset-visibleOffset;
            }
            transferring=!elementPlacement(status)?.full;
            if(transferring)scroll.addEventListener("scrollend",settled,{once:true});
          }else if(!elementPlacement(status)?.full)status.scrollIntoView({block:"nearest",behavior:"instant"});
          prior=sample();reader.reset();
        }
      }
    }:null;
    const relocate=setup=>transfer?transfer(setup):setup();
    const moveReader=refreshOwner?setup=>{
      if(saved.abandoned||request!==read||!valid()||document.activeElement!==refreshOwner)return relocate(setup);
      // Undocking briefly focuses intermediate controls. Suppress those
      // events only during a transfer of this exact, still-owned control.
      relocatingRefresh=true;
      try{return relocate(setup);}
      finally{
        relocatingRefresh=false;
        if(request!==read||!valid()||document.activeElement!==refreshOwner)releaseRefresh();
      }
    }:transfer;
    if(moveReader)readerTransfer={target:refreshOwner||status,move:moveReader};
    // A native resize can still reveal the focused element after undocking.
    // Keep the status and its scroll guard through that layout before handoff.
    const settling=()=>transferring&&request===read&&valid()&&ownsFocus();
    try{
      const known=new Set([...list.querySelectorAll("[data-item]")].map(b=>b.dataset.item)),rows=[];
      let data;
      for(let i=0;i<(saved?.path?.length||1);i++){
        data=await get(params,request);
        if(settling())await new Promise(requestAnimationFrame);
        if(!valid()||request!==read||request.signal.aborted)return;
        const page=cursors.push(params.before||"")-1;
        for(const item of data.items){
          if(!known.has(item.key))rows.push(card(item,page));
          known.add(item.key);
        }
        before=data.before;
        if(!before||known.has(saved?.key))break;
        params.before=before;
      }
      const retained=preserveViewport()&&sample();
      // A reader can tab back into the existing list during a page read.
      // Snapshot that visit at render time, after any deliberate scrolling.
      const focused=append&&list.contains(document.activeElement)?document.activeElement:null;
      const reading=focused&&sample();
      const revealStatus=firstRetry&&!pagingFocus&&document.activeElement===status&&
        elementPlacement(status)?.full&&!retained;
      first.hidden=!cursors[0];
      list.append(...rows);distinguishCards();
      // A page requested before opening a result can reveal a new duplicate.
      if(append)identifyPending();
      const cards=rows.map(row=>row.querySelector("[data-item]"));
      more.hidden=!before;
      summary(data.total??list.childElementCount,data.disputed??list.querySelectorAll(".contested").length);
      stopRefresh();
      const restoreSaved=saved&&!saved.abandoned;
      const handoff=ownsFocus();
      const readingStatus=(append||retryFrom)&&!handoff&&document.activeElement===status;
      const empty=({tool:"No tools or skills found.",writing:"No notes found.",
        guide:"No guides found.",contested:"No disputed entries."})[kind]||"Nothing shared here yet.";
      status.textContent=list.childElementCount?(readingStatus?(append?
        (rows.length?"More results loaded.":"No additional results on this page."):"Results loaded."):""):
        data.total>0&&(initial||before)?"No results on this page.":term?"No matches. Try a shorter search.":empty;
      if(list.childElementCount&&term&&announceSearch&&document.activeElement===search&&searchText()===term){
        // The visible summary already shows this count. Finish the same
        // polite status without adding another visible row or live region.
        status.classList.add("sr");
        status.textContent=total+(total===1?" result.":" results.");
      }
      if(handoff){
        const next=returnIssues&&!issues.hidden?issues:cards[0]||(!more.hidden?more:list.querySelector(".kb-entry:last-child .kb-card"))||search;
        if(retained){
          // Clearing a focused status can clamp the old scroll range before
          // WebKit lays out the new rows. Keep the reader's chosen offsets.
          next.focus({preventScroll:true});
          restore(retained);
        }else if(next===search)focusSearch();
        else resultFocus.focus(next);
      }else if(focused&&document.activeElement===focused&&list.contains(focused)&&viewport()===reading.layout){
        // WebKit can shift the surrounding panes as the status disappears.
        // Never write to the list during a native wheel or touch gesture.
        ports.forEach((port,i)=>{
          if(port!==scroll&&port.scrollTop!==reading.offsets[i])port.scrollTop=reading.offsets[i];
        });
      }else if(revealStatus&&readingStatus&&!elementPlacement(status)?.full)
        status.scrollIntoView({block:"nearest",behavior:"instant"});
      resultFocus.loaded(request);
      if(restoreSaved){
        scroll.scrollTop=saved.offset;
        if(saved.key)inspect(saved.key,cards.find(b=>b.dataset.item===saved.key),saved.anchor);
      }
    }catch(e){
      const invalidated=[403,409].includes(e.status);
      if(!invalidated&&settling())await new Promise(requestAnimationFrame);
      if(!valid()||request!==read||request.signal.aborted)return;
      stopRefresh();
      const preservePosition=preserveViewport();
      const handoff=ownsFocus();
      if(invalidated){
        // A changed library removes the results, details and their controls,
        // including any result reached while this page was pending.
        const focused=document.activeElement;
        const losesFocus=[first,more,back,issues].includes(focused)||
          list.contains(focused)||detail.contains(focused)||(focused!==status&&status.contains(focused));
        reset();status.textContent="The library changed. Refresh to see current results.";
        if(handoff||losesFocus)$("knowledge-refresh").focus({preventScroll:preservePosition});
      }else{
        const retry=button("Try again",()=>load(append,saved,retry,returnIssues));
        status.textContent="Couldn’t load results. ";status.append(retry);
        if(handoff)retry.focus({preventScroll:preservePosition});
        // A settled failure still offers the same saved return. Direct Retry
        // keeps it, but a newer reader must not revive the old selection.
        if(refreshOwner&&!saved.abandoned){
          let moving=false;
          const transfer={target:document.activeElement,move:setup=>{
            moving=true;
            try{return setup();}
            finally{
              moving=false;
              if(document.activeElement!==transfer.target)abandon();
            }
          }};
          const stop=()=>{
            document.removeEventListener("focusin",moved);
            if(readerTransfer===transfer)readerTransfer=null;
            if(failedReturn===stop)failedReturn=null;
          };
          const abandon=()=>{saved.abandoned=true;stop();};
          const moved=event=>{
            if(moving)return;
            if(event.target===retry)transfer.target=retry;
            else abandon();
          };
          failedReturn=stop;readerTransfer=transfer;
          document.addEventListener("focusin",moved);
        }
      }
    }finally{
      if(request===read){read=null;resultFocus.cancel();}
      reader?.close();status.removeEventListener("blur",releasePaging);search.removeEventListener("blur",releaseSearch);
      stopRefresh();
      if(readerTransfer?.move===moveReader)readerTransfer=null;
      scroll.removeEventListener("scrollend",settled);
      if(firstRetry||paging){box.removeEventListener("scroll",observe,true);window.removeEventListener("resize",observe);}
    }
  }
  function filter(value,origin=null){
    kind=value;disputeOrigin=origin;
    for(const b of filters.children)b.setAttribute("aria-pressed",String(b.dataset.kind===kind));
  }
  function show({kind:type="",term="",disputeOrigin:origin,key:id="",offset=0,path=[],anchor,restore,opener}={}){
    if(!allowed())return;
    session=thread();
    if(!box.open||opener){returnFocus=opener||document.activeElement;restoreFocus=restore;}
    filter(type,origin);search.value=term;
    if(!box.open){
      if(dock(()=>{if(isDocked())close(false,true);})){
        side.append(box);box.show();
      }else box.showModal();
    }
    top.setAttribute("aria-expanded","true");
    launch.classList.add("current");
    load(false,id?{key:id,offset,path,anchor}:null);
    if(!id&&matchMedia("(pointer:fine)").matches){search.focus();revealSearch();}
  }
  for(const [value,label] of kinds){
    const b=button(label,()=>{filter(value);load();});
    b.dataset.kind=value;filters.append(b);
  }
  // A new keyboard focus should show its complete filter label. Correct
  // only the horizontal strip; subsequent deliberate scroll is the reader's.
  let filterFocus;
  function filterPosition(){
    const control=document.activeElement;
    if(!valid()||control?.parentElement!==filters||!control.matches("button:focus-visible"))return null;
    const r=control.getBoundingClientRect(),b=filters.getBoundingClientRect(),left=b.left+filters.clientLeft,
      right=left+filters.clientWidth;
    if(!r.width||!r.height||!filters.clientWidth)return null;
    return {control,r,left,right,layout:[innerWidth,innerHeight,filters.clientWidth].join("/"),
      full:r.left>=left-.5&&r.right<=right+.5};
  }
  function revealFilter(position){
    if(!position)return;
    const {r,left,right}=position;
    if(r.width>right-left)return;
    const delta=r.left<left?Math.floor(r.left-left):r.right>right?Math.ceil(r.right-right):0;
    if(delta)filters.scrollBy({left:delta,behavior:"instant"});
  }
  function followFilterResize(){
    const previous=filterFocus,current=filterPosition();
    // Resizing need not dispatch a new focus event. Preserve the formerly
    // wholly visible current label, never a deliberately clipped label.
    if(previous&&current&&previous.control===current.control&&previous.layout!==current.layout&&previous.full)
      revealFilter(current);
    filterFocus=filterPosition();
  }
  filters.addEventListener("focusin",event=>{
    if(!event.isTrusted||event.target!==document.activeElement)return;
    revealFilter(filterPosition());filterFocus=filterPosition();
  });
  filters.addEventListener("focusout",()=>{filterFocus=null;});
  filters.addEventListener("scroll",()=>{
    const current=filterPosition();
    // Native anchoring may report scroll before resize. Keep the old
    // viewport's visibility until that layout change is reconciled.
    if(!filterFocus||current?.layout===filterFocus.layout)filterFocus=current;
  },{passive:true});
  function editSearch(event){
    // A resize can clip an already focused field. Follow an actual edit,
    // leaving a parked reader alone during resize or a delayed response.
    if(event?.isTrusted)revealSearch();
    reset();
    if(composing||event?.isComposing)return;
    const problem=searchProblem();
    status.textContent=problem||"Searching…";
    if(!problem){searchNotice=document.activeElement===search;timer=setTimeout(()=>load(),150);}
  }
  search.oninput=editSearch;
  search.addEventListener("blur",()=>{searchNotice=false;});
  search.addEventListener("compositionstart",()=>{composing=true;clearTimeout(timer);timer=null;});
  search.addEventListener("compositionend",()=>{composing=false;editSearch();});
  const firstResult=()=>list.querySelector("[data-item]");
  const resultFocus=searchResultFocus(search,firstResult,()=>{
    if(timer)load();
    return read;
  },"strong");
  // An oversized result can receive native focus at its summary rather
  // than its title. Use the existing result reveal only for the exact
  // fresh Tab landing; a later reader gesture or focus takes precedence.
  watchFreshTabLanding(document,{start:valid,current:valid,within:target=>box.contains(target),
    capture:true,trustedMotion:true,accept:target=>list.contains(target)&&target.matches(".kb-card:focus-visible")},target=>{
    const title=target.querySelector("strong"),place=elementPlacement(target);
    if(!title||!place||place.rect.height<=place.clip.bottom-place.clip.top)return;
    const range=new Range();range.selectNodeContents(title);
    const first=[...range.getClientRects()].find(r=>r.width>0&&r.height>0);
    if(first&&(first.top<place.clip.top-.5||first.bottom>place.clip.bottom+.5))
      resultFocus.focus(target);
  });
  // A fresh native Tab into the short scrolling header may leave the
  // input's last line clipped. Do not follow a programmed, parked reader.
  let searchTab,searchReveal;
  const cancelSearchReveal=()=>{searchTab=null;cancelAnimationFrame(searchReveal);};
  box.addEventListener("keydown",event=>{
    cancelSearchReveal();
    if(event.isTrusted&&event.key==="Tab"&&!event.altKey&&!event.ctrlKey&&!event.metaKey){
      searchTab=event;
      requestAnimationFrame(()=>{if(searchTab===event)searchTab=null;});
    }
  },true);
  box.addEventListener("focusin",event=>{
    const tab=searchTab;cancelSearchReveal();
    if(event.target!==search||!tab||tab.defaultPrevented||tab.target!==event.relatedTarget||
       box.scrollHeight<=box.clientHeight||!valid())return;
    revealSearch();
    searchReveal=requestAnimationFrame(()=>{if(valid())revealSearch();});
  });
  // A newer reader gesture supersedes an ArrowDown waiting on the search,
  // even when scrolling the compact results browser leaves the field focused.
  for(const type of ["wheel","touchstart","pointerdown"])box.addEventListener(type,e=>{
    if(e.isTrusted){resultFocus.cancel();cancelSearchReveal();}
  },{capture:true,passive:true});
  search.onkeydown=e=>{
    if(e.defaultPrevented||composing||e.isComposing||e.keyCode===229)return;
    if(e.key==="Enter"){e.preventDefault();const b=firstResult();if(b)b.click();else if(!read)load();}
  };
  more.onclick=()=>load(true);
  $("knowledge-refresh").onclick=()=>load(false,key?{...position(),refresh:true}:null);
  $("knowledge-close").onclick=()=>close();
  back.onclick=e=>toResults(e.detail===0);
  top.onclick=launch.onclick=open.onclick=()=>box.open?close():show();
  issues.onclick=()=>{
    if(kind==="contested"){
      const origin=disputeOrigin;
      filter(origin?.kind||"");
      if(origin)search.value=origin.term;
    }else{
      // Counts describe the current category and query. The disputes view
      // spans categories, so keep only a transient return to that explicit origin.
      const label=kind&&kinds.find(([value])=>value===kind)?.[1];
      const origin=label?{kind,term:search.value,label}:null;
      filter("contested",origin);
    }
    load(false,null,document.activeElement===issues?issues:null);
  };
  box.oncancel=e=>{e.preventDefault();if(key)toResults(true);else close();};
  box.onkeydown=e=>{
    if(e.key!=="Escape")return;
    e.stopPropagation();e.preventDefault();
    // Keep the native dialog cancel from closing a composing search.
    if(e.repeat||e.isComposing||e.keyCode===229)return;
    if(key)toResults(true);
    else if(e.target===search&&search.value){search.value="";load();}
    else close();
  };
  function find(){
    if(!allowed())return;
    if(!box.open)show();
    if(key)toResults();
    search.focus();search.select();revealSearch();
  }
  document.addEventListener("keydown",e=>{
    if(e.isComposing||e.keyCode===229||e.defaultPrevented)return;
    // The composer gets Escape first for its mention and emoji menus.
    if(e.key==="Escape"&&e.target===$("draft")&&isDocked()){
      e.preventDefault();close(false);return;
    }
    if(!(e.ctrlKey||e.metaKey)||e.altKey||e.shiftKey||e.key.toLowerCase()!=="k"||!allowed())return;
    if(document.querySelector("dialog[open]:not(#detail,#knowledge)"))return;
    e.preventDefault();find();
  });
  return {
    find,reference:(key,restore,opener)=>show({key,term:key,restore,opener}),
    watchContacts:()=>authorContact?.watch(),updateContact:reader=>authorContact?.refresh(reader),
    clear(){close(false);open.hidden=top.hidden=true;},
    chatChanged(){
      top.hidden=!thread()||!allowed();
      if(box.open&&session!==thread())close(false);
    },
    back(){if(!box.open)return false;if(key)toResults();else close();return true;},
    undock
  };
}
