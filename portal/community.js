import { $, node, button, ownedReader, watchReaderScroll, watchFreshTabLanding, elementPlacement, localTimestamp as date, statusText, identitySuffixes, line, trimUnicodeWhitespace, validateEmailLength } from "./ui.js";

// Each existing measure has its own sample unit. Withdrawals are people
// even on question-level measures, not omitted or withdrawn questions.
const feedbackUnit=["question with requester feedback recorded in the measurement window",
  "questions with requester feedback recorded in the measurement window"];
const missingFeedback=["question without requester feedback recorded in the measurement window",
  "questions without requester feedback recorded in the measurement window"];
const stats={
  return_7d:["Community follow-ups",["initial participant","initial participants"],
    ["initial participant pending observation","initial participants pending observation"]],
  question_resolution:["Confirmed resolutions",feedbackUnit,missingFeedback],
  repeat_questions:["Asked again",feedbackUnit,missingFeedback]
};
const withUnit=(n,[one,many])=>n+" "+(n===1?one:many);
const labels={invited:"Invited",active:"Participating",withdrawn:"Withdrawn",declined:"Declined",revoked:"Removed",cancelled:"Cancelled"};
const fieldChecks=new WeakMap();
// The phase label is unchanged when only its local dates are reformatted.
// Keep its live Text offsets. A range that includes any replaced date is
// no longer the same reading selection; do not retain a misleading fragment.
function updateScheduleCaption(label,value,prefix){
  if(label.textContent===value)return;
  const text=label.firstChild;
  if(!prefix||!(text instanceof Text)||text.nextSibling||
     !text.data.startsWith(prefix)||!value.startsWith(prefix)){
    statusText(label,value);return;
  }
  const selection=window.getSelection(),oldEnd=text.length;
  let boundary;
  if(selection&&!selection.isCollapsed&&selection.rangeCount){
    const range=selection.getRangeAt(0);
    const start=range.startContainer===text?range.startOffset:0;
    const end=range.endContainer===text?range.endOffset:oldEnd;
    if(range.intersectsNode(text)&&start<oldEnd&&end>Math.max(start,prefix.length))
      selection.removeAllRanges();
    else if(range.startContainer===text&&start===oldEnd)
      boundary=[selection.anchorNode,selection.anchorOffset,selection.focusNode,selection.focusOffset];
  }
  text.replaceData(prefix.length,oldEnd-prefix.length,value.slice(prefix.length));
  // A range beginning exactly at the old end includes no date characters.
  // Move only that empty endpoint to the new end, retaining its direction.
  if(boundary){
    const [anchor,a,focus,f]=boundary;
    selection.setBaseAndExtent(anchor,anchor===text?text.length:a,focus,focus===text?text.length:f);
  }
}
function field(form,title,name,limit=0,choices=null,required=true){
  const label=node("label","",title);
  const input=node(choices?"select":limit>100&&name!=="email"?"textarea":"input");
  if(choices)for(const [key,value] of Object.entries(choices))input.add(new Option(value,key));
  input.required=required;input.name=name;
  if(name==="email")input.type="email";
  if(!choices){
    // Keep the full draft intact so a user can correct it before submitting.
    // Store.clean validates other raw controls and trimmed Unicode codepoints.
    const check=()=>{
      if(name==="email")return validateEmailLength(input);
      const raw=input.value,trimmed=trimUnicodeWhitespace(raw);
      input.setCustomValidity(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\uD800-\uDFFF]/u.test(raw)?"Use plain text.":
        [...trimmed].length>limit?"Use up to "+limit+" characters.":
        raw&&!trimmed&&(required||name==="source")?"Enter text.":"");
      if(input.validity.customError)input.setAttribute("aria-invalid","true");
      else input.removeAttribute("aria-invalid");
    };
    fieldChecks.set(input,check);
    input.addEventListener("input",check);
  }
  label.append(input);form.append(label);
  return input;
}
// Titles are authored independently of the exact project identifier.
// The selected cohort leads with its marker, unlike the option and summary.
// Reserve all three forms so authored text cannot imitate a generated label.
function projectLabels(projects,stamp=date){
  const rows=projects.filter(p=>typeof p.id==="string"&&p.id).map(p=>({id:p.id,label:p.label,when:stamp(p.start)}));
  const marks=identitySuffixes(rows,p=>p.label,p=>"Project "+p.id,{
    labels:(p,mark)=>[line(p.label,mark),line(p.label,p.when,mark),line(mark,p.label,p.when)]
  });
  return new Map(rows.map(p=>{
    const marker=marks.get(p.id),description=line(p.label,p.when);
    return [p.id,{when:p.when,marker,description,baseline:line(description,marker)}];
  }));
}
// A closed native select may clip an otherwise distinct option suffix.
function baselineContext(select,projectNames){
  const context=node("small","community-baseline-context");
  context.id="community-baseline-context";
  select.parentElement.after(context);
  const sync=()=>{
    const selected=select.selectedOptions.length&&projectNames.get(select.value),mark=selected?.marker;
    context.hidden=!selected;
    if(selected){
      context.replaceChildren("Selected cohort · ");
      if(mark)context.append(node("bdi","",mark)," · ");
      context.append(node("bdi","",selected.description));
      select.setAttribute("aria-describedby",context.id);
    }else{
      context.textContent="";select.removeAttribute("aria-describedby");
    }
  };
  select.addEventListener("input",sync);
  select.addEventListener("change",sync);
  sync();return sync;
}
// Read-only projects often share phase boundaries. Format a local instant
// once per current draw; the next draw can observe a changed local format.
function projectDateReader(passive){
  if(!passive)return date;
  const dates=new Map();
  return seconds=>{
    if(!dates.has(seconds))dates.set(seconds,date(seconds));
    return dates.get(seconds);
  };
}
function section(title,authored=false,marker){
  const box=node("details","trace"),summary=node("summary","",authored?undefined:title);
  if(authored)summary.append(node("bdi","",title));
  if(marker)summary.append(" · ",node("bdi","",marker));
  box.append(summary);
  return box;
}
function form(title,save){
  const f=node("form","initiative"),submit=node("button","primary",title);
  submit.type="submit";
  f.onsubmit=e=>{
    e.preventDefault();
    for(const control of f.elements)fieldChecks.get(control)?.();
    if(f.reportValidity())save(Object.fromEntries(new FormData(f)));
  };
  return [f,submit];
}

export function communityPanel(api){
  const root=$("community"),panel=$("community-panel");
  const parking=root.querySelector(":scope > summary");
  let account,seq=0,busy=false,last="",checked=0;
  // Only a receipt for the exact write can settle an uncertain request.
  const unconfirmed=new Map();
  const readingProjects=new WeakSet(),readerRows=new WeakMap(),carriedMotion=new WeakSet(),projectActions=new WeakMap();
  const actionRows=new WeakMap(),fieldAnchors=new WeakMap();
  const baselineContexts=new WeakMap();
  const info=node("p"),readInfo=node("p");
  info.setAttribute("role","status");readInfo.setAttribute("role","status");
  readInfo.dataset.communityRead="true";
  const refreshControl=()=>panel.querySelector("[data-community-refresh]");
  function refreshButton(){
    const refresh=button("Refresh projects",()=>update(),"quiet");
    refresh.dataset.communityRefresh="true";return refresh;
  }
  function restoreFocus(target,from=document.body,reveal=true){
    if(document.activeElement!==from||!target?.getClientRects().length||target.disabled)return;
    target.focus({preventScroll:true});
    if(!reveal)return;
    target.scrollIntoView({block:"nearest",behavior:"instant"});
    // Nearest scrolling may round to a CSS pixel. Finish only an intended
    // reveal of the actual focused control if it still has a clipped edge.
    if(document.activeElement!==target)return;
    const bounds=target.getBoundingClientRect();
    if(bounds.height<=innerHeight){
      const correction=bounds.top<0?Math.floor(bounds.top):bounds.bottom>innerHeight?Math.ceil(bounds.bottom-innerHeight):0;
      if(correction)scrollBy({top:correction,behavior:"instant"});
    }
  }
  const projectBoxes=()=>[...panel.querySelectorAll(":scope > [data-project]")];
  const projectSummary=box=>box.querySelector(":scope > summary");
  function uniqueProject(boxes,id){
    const matches=boxes.filter(box=>box.dataset.project===id);
    return id&&matches.length===1?matches[0]:null;
  }
  // A duplicate exact identity cannot be selected as a unique row.
  function uniqueIndex(items,key){
    const index=new Map();
    for(const item of items){
      const id=key(item);
      if(id)index.set(id,index.has(id)?null:item);
    }
    return index;
  }
  const indexedProjects=boxes=>uniqueIndex(boxes,box=>box.dataset.project);
  const draftField=field=>field?.matches("input,select,textarea")&&panel.contains(field)&&field.closest("[data-key]");
  const projectMotion=watchReaderScroll({events:document,scrollEvents:window,focused:()=>{
    if(!account||root.hidden||!root.open||panel.inert)return null;
    const summary=document.activeElement,box=summary?.parentElement;
    if(draftField(summary))return summary;
    if(projectActions.has(summary)&&panel.contains(summary))return summary;
    return box?.parentElement===panel&&box.dataset.project&&projectSummary(box)===summary?summary:null;
  },position:()=>scrollY,limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight),
     sampled(){
       // Native scroll samples can distinguish a real away-and-back reading
       // gesture from the fractional correction we recorded after layout.
       const field=document.activeElement,anchor=fieldAnchors.get(field);
       if(anchor&&scrollY!==anchor.scroll)fieldAnchors.delete(field);
     }});
  // A reverse native Tab can align the last line of an oversized summary.
  // Show its first title line on the fresh visit only, never on a later wheel
  // or a new focus choice; a fitting summary keeps native placement.
  const projectVisible=()=>!!account&&!root.hidden&&root.open&&!panel.inert;
  watchFreshTabLanding(document,{start:event=>projectVisible()&&!event.target.closest?.("dialog"),current:projectVisible,
    trustedMotion:true,within:target=>panel.contains(target),
    accept:target=>target.matches(":focus-visible")&&target.parentElement?.parentElement===panel&&
      !!target.parentElement.dataset.project&&projectSummary(target.parentElement)===target},target=>{
    const place=elementPlacement(target);
    if(!place||place.rect.height<=place.clip.bottom-place.clip.top)return;
    const range=new Range();range.selectNodeContents(target);
    const first=[...range.getClientRects()].find(box=>box.width>0&&box.height>0);
    if(!first||first.top>=place.clip.top&&first.bottom<=place.clip.bottom)return;
    target.scrollIntoView({block:"start",inline:"nearest",behavior:"instant"});
  });
  panel.addEventListener("focusout",event=>fieldAnchors.delete(event.target));
  panel.addEventListener("input",event=>{
    // A fresh edit resumes the exact form visit, even after reading elsewhere.
    if(event.isTrusted&&event.target===document.activeElement&&draftField(event.target)){
      projectMotion.reset();carriedMotion.delete(event.target);fieldAnchors.delete(event.target);
    }
  });
  function visibleProjectMarker(index,candidate,exclude){
    const id=candidate?.dataset.project;
    if(!candidate||candidate===exclude||index.get(id)!==candidate)return null;
    const summary=projectSummary(candidate),bounds=summary.getBoundingClientRect();
    if(bounds.top<0||bounds.bottom>innerHeight||bounds.width<=0||bounds.height<=0)return null;
    if(!summary.contains(document.elementFromPoint(bounds.left+bounds.width/2,bounds.top+bounds.height/2)))return null;
    return {id,text:summary.textContent,top:bounds.top};
  }
  function projectMarker(boxes,exclude,index){
    for(const candidate of boxes){
      const marker=visibleProjectMarker(index,candidate,exclude);
      if(marker)return marker;
    }
  }
  function restoreProjectMarker(marker,boxes){
    const box=marker&&uniqueProject(boxes,marker.id),summary=box&&projectSummary(box);
    if(!summary||summary.textContent!==marker.text)return false;
    const delta=summary.getBoundingClientRect().top-marker.top;
    if(Math.abs(delta)>1)scrollBy({top:delta,behavior:"instant"});
    return true;
  }
  const fieldAperture=()=>[innerWidth,innerHeight,window.visualViewport?.width,window.visualViewport?.height,
    window.visualViewport?.offsetLeft,window.visualViewport?.offsetTop].join(":");
  function parkedFieldReading(motionOwner){
    const field=document.activeElement;
    if(!document.hasFocus()||!draftField(field)||
       motionOwner!==field&&!carriedMotion.has(field))return null;
    const boxes=projectBoxes(),index=indexedProjects(boxes),exclude=field.closest("[data-project]"),aperture=fieldAperture(),prior=fieldAnchors.get(field);
    const retained=prior&&prior.scroll===scrollY&&prior.aperture===aperture&&
      visibleProjectMarker(index,index.get(prior.marker.id),exclude);
    // Keep the original desired coordinate across integral native scroll
    // rounding; sampling each slightly shifted top would accumulate drift.
    const marker=retained&&retained.text===prior.marker.text?prior.marker:projectMarker(boxes,exclude,index);
    return {field,marker,scroll:scrollY,aperture};
  }
  function restoreParkedField(reading,target){
    if(!reading||document.activeElement!==target)return;
    fieldAnchors.delete(target);
    const marker=reading.marker,box=marker&&uniqueProject(projectBoxes(),marker.id),summary=box&&projectSummary(box);
    if(!summary||summary.textContent!==marker.text){
      if(scrollY!==reading.scroll)scrollTo({top:reading.scroll,behavior:"instant"});
      return;
    }
    const delta=summary.getBoundingClientRect().top-marker.top,ideal=scrollY+delta;
    const limit=Math.max(0,document.scrollingElement.scrollHeight-innerHeight);
    if(Math.abs(delta)>.5)
      scrollTo({top:Math.max(0,Math.min(limit,Math.round(ideal))),behavior:"instant"});
    if(document.activeElement===target&&fieldAperture()===reading.aperture&&ideal>=0&&ideal<=limit&&
       Math.abs(summary.getBoundingClientRect().top-marker.top)<=1)
      fieldAnchors.set(target,{marker,scroll:scrollY,aperture:reading.aperture});
  }
  function projectReading(boxes,focused,motionOwner,index){
    const box=boxes.find(box=>projectSummary(box)===focused);
    if(!box)return null;
    const r=focused.getBoundingClientRect(),moved=motionOwner===focused||carriedMotion.has(focused);
    const reveal=!moved&&r.top>=0&&r.bottom<=innerHeight;
    const marker=moved||r.bottom<=0||r.top>=innerHeight?projectMarker(boxes,box,index):null;
    const id=box.dataset.project;
    return {id,unique:index.get(id)===box,moved,reveal,scroll:scrollY,marker};
  }
  function restoreProjectReading(reading){
    if(!reading||root.hidden||!root.open)return;
    const boxes=projectBoxes(),box=reading.unique&&uniqueProject(boxes,reading.id);
    const target=box?projectSummary(box):refreshControl(),active=document.activeElement;
    if(active!==document.body&&active!==target)return;
    if(active!==target){
      restoreFocus(target,document.body,reading.reveal);
      // Carry actual motion through the same unique project's replacement,
      // not a fallback, clipped-only reader or later deliberate refocus.
      if(box&&reading.moved&&document.activeElement===target){
        carriedMotion.add(target);
        target.addEventListener("blur",()=>carriedMotion.delete(target),{once:true});
      }
    }else if(reading.reveal){
      const r=target.getBoundingClientRect();
      if(r.top<0||r.bottom>innerHeight)restoreFocus(target,target,true);
    }
    if(document.activeElement!==target||reading.reveal)return;
    if(!restoreProjectMarker(reading.marker,boxes)&&scrollY!==reading.scroll)
      scrollTo({top:reading.scroll,behavior:"instant"});
  }
  function updateReaderRows(children,actionProject=null){
    // A current selection belongs to its actual retained DOM, not saved text.
    // Move surrounding rows rather than detaching that row.
    const selection=window.getSelection(),active=document.activeElement;
    const retained=children.filter(row=>row.parentElement===panel&&readerRows.has(row));
    const selected=retained.find(row=>selection&&!selection.isCollapsed&&
      row.contains(selection.anchorNode)&&row.contains(selection.focusNode));
    const pinned=actionProject||selected||retained.find(row=>row.contains(active));
    const endpoints=selected&&[selection.anchorNode,selection.anchorOffset,selection.focusNode,selection.focusOffset];
    const wanted=new Set(children);
    for(const row of [...panel.children])if(!wanted.has(row))row.remove();
    if(pinned){
      const i=children.indexOf(pinned);
      let next=pinned;
      for(let j=i-1;j>=0;j--){
        const row=children[j];
        if(row.parentElement!==panel||row.nextElementSibling!==next)panel.insertBefore(row,next);
        next=row;
      }
      let previous=pinned;
      for(let j=i+1;j<children.length;j++){
        const row=children[j];
        if(previous.nextElementSibling!==row)panel.insertBefore(row,previous.nextElementSibling);
        previous=row;
      }
      // Keep the exact live range through this synchronous redraw. Restore
      // after the existing focus handoff, which can clear it in WebKit.
      return endpoints&&(()=>{
        if(selection.isCollapsed&&selected.isConnected&&
           selected.contains(endpoints[0])&&selected.contains(endpoints[2]))
          selection.setBaseAndExtent(...endpoints);
      });
    }
    for(let i=0;i<children.length;i++)
      if(panel.children[i]!==children[i])panel.insertBefore(children[i],panel.children[i]||null);
  }
  function clear(){
    projectMotion.reset();account=null;seq++;busy=false;last="";unconfirmed.clear();checked=0;
    parking.removeAttribute("aria-description");
    root.hidden=true;root.open=false;panel.replaceChildren();
    info.replaceChildren();readInfo.replaceChildren();
  }
  function writeFeedback(copy,link){
    if(!unconfirmed.size&&!link){info.textContent=copy;return;}
    info.replaceChildren(node("span","",copy));
    if(link)info.append(link);
    const multiple=unconfirmed.size>1;
    for(const [signature,entry] of unconfirmed){
      const {action,project,label,email,member,post,brief,body,credit,baseline,source,revision}=entry.payload;
      const title=({answer:"Share reply",question:"Question",proposal:"Proposal",join:"Join voluntarily",
        decline:"Decline invitation",return:"Record return",resolve:"Confirm resolution",
        reopen:"Request more help",revoke:"Remove participant or invitation",withdraw:"Withdraw"})[action]||action;
      const quoted=(name,value)=>value?name+': "'+String(value).replace(/["\\]/g,"\\$&")+'"':"";
      const destination=action==="invite"?line(project?"Project "+project:quoted("Project",label),quoted("Recipient",email)):
        line("Contributor #"+member,post&&"Post #"+post);
      // Quote actual field values, so authored separators or label-like
      // text cannot impersonate another field. Preserve literal line breaks.
      const context=line(action==="invite"?"Invite in Studio":title,destination,
        quoted("Brief",brief),quoted("Text",body),quoted("Credit",credit),
        baseline&&"Earlier cohort "+baseline,quoted("Source",source),
        revision&&"Revision "+revision);
      const check=button("Retry original update",()=>{
        if(unconfirmed.get(signature)===entry&&entry.control===check)update(entry.payload,false,"",true);
      },"quiet");
      entry.control=check;
      check.dataset.communityRetry="true";
      if(context)check.ariaDescription=context;
      // Once named among independent retries, keep that accessible identity
      // until this exact update settles, even after its sibling retires.
      if(multiple)entry.named=true;
      if(entry.named)check.ariaLabel=line(check.textContent,context);
      const original=node("small","",action==="invite"?"Original invitation · ":"Original update · ");
      original.append(node("bdi","",context));
      original.style.overflowWrap="anywhere";
      original.style.whiteSpace="pre-wrap";
      info.append(" ",check," ",original);
    }
  }
  async function update(payload,passive=false,question="",replaying=false){
    if(!account||busy)return;
    const signature=JSON.stringify(payload),previous=unconfirmed.get(signature);
    // A new invitation can create a second project even if its label and
    // email are the same. Never replace an unconfirmed receipt implicitly.
    if(payload&&!previous&&unconfirmed.size){
      const duplicate=payload.action==="invite"&&!payload.project&&
        Array.from(unconfirmed.values()).some(({payload})=>payload.action==="invite"&&!payload.project);
      const caution=duplicate?"The earlier invitation may already have created a project. Send this as a separate project and invitation?":
        "The previous update may already have been saved. Send this as a separate update instead of checking the original receipt?";
      question=[question,caution].filter(Boolean).join("\n\n");
    }
    if(question&&!confirm(question))return;
    const call=++seq;
    checked=Date.now();
    busy=!passive;if(busy)projectMotion.reset();
    const entry=previous||(payload&&{payload,request:{...payload,request_id:crypto.randomUUID()}});
    // An explicit read makes the whole panel inert. Park only the focused
    // read launcher on its visible outer disclosure, then return on settle
    // if the reader has not used another control or closed the disclosure.
    const source=replaying?previous.control:!payload&&!passive?refreshControl():null;
    const explicitRead=!payload&&!passive&&source;
    if(explicitRead)parking.ariaDescription="Refreshing projects…";
    const reader=source?ownedReader(source,{
      current:()=>seq===call&&!!account&&root.open&&!root.hidden}):null;
    let hiddenOwned=null,retiredRead=null;
    if(reader){
      const tab=parking.getAttribute("tabindex");
      reader.park(parking,()=>{
        // The disclosure remains a native keyboard stop while reading.
        if(tab===null)parking.removeAttribute("tabindex");else parking.setAttribute("tabindex",tab);
        panel.inert=busy;
      });
      parking.addEventListener("click",reader.close);
    }else panel.inert=busy;
    // The old projection remains readable visually while the existing panel
    // is inert. Label only the explicit read and its parked disclosure.
    if(explicitRead)statusText(source,"Refreshing projects…");
    try{
      const data=payload?await api("contribute",entry.request):await api("community");
      if(call!==seq||!account||data.owner!==(account.role==="owner"))return;
      reader?.beforeApply();
      if(payload)unconfirmed.delete(signature);
      const phase=data.projects.map(p=>[data.now<p.initial_end,data.now<p.end,
        p.members.some(m=>m.first_action&&data.now>=m.first_action+86400)]);
      const format=Intl.DateTimeFormat([], {hour:"numeric"}).resolvedOptions();
      const tag=JSON.stringify([data.can_invite,data.projects,phase,format]);
      // Both successful read and contribution responses contain the fresh
      // projects view. Clear only the obsolete read warning. If its
      // confirmation was the focused control, return to the read launcher.
      const redraw=payload||tag!==last||!passive;
      const restoreRead=readInfo.contains(document.activeElement);
      const restoreRefresh=!payload&&passive&&redraw&&document.activeElement===refreshControl();
      const bounds=restoreRefresh&&document.activeElement.getBoundingClientRect();
      // A valid empty read hides the whole disclosure, including any
      // control the reader deliberately moved back to during the request.
      // Only the actual current focus inside that disappearing surface
      // needs a fallback; a surviving outside control keeps its focus.
      if(!payload&&redraw&&!data.can_invite&&!data.projects.length&&
         root.contains(document.activeElement))hiddenOwned=document.activeElement;
      const motionOwner=!payload&&passive?projectMotion.snapshot():null;
      // Removing the old warning is already a layout change. Sample the
      // exact parked field and its visible landmark before that mutation.
      const fieldReading=!payload&&passive&&(redraw||readInfo.isConnected)?parkedFieldReading(motionOwner):null;
      readInfo.replaceChildren();readInfo.remove();
      if(redraw){
        last=tag;draw(data,payload,!payload&&passive,motionOwner,fieldReading,JSON.stringify(format));
      }else if(fieldReading)restoreParkedField(fieldReading,fieldReading.field);
      if(restoreRead)restoreFocus(refreshControl());
      else if(restoreRefresh)restoreFocus(refreshControl(),document.body,bounds.top>=0&&bounds.bottom<=innerHeight);
    }catch(e){
      if(call!==seq||!account)return;
      if(payload&&(!e.status||e.status===408||e.status===429||e.status>=500))
        unconfirmed.set(signature,entry);
      reader?.beforeApply();
      if(!payload&&[401,403].includes(e?.status)){
        // An authoritative reader refusal retires this private projection,
        // unlike a connection failure or refusal of one attempted write.
        const active=document.activeElement,launcher=refreshControl()||refreshButton();
        if(panel.contains(active)&&active!==launcher&&active!==readInfo)
          retiredRead={control:active,reveal:elementPlacement(active)?.full};
        projectMotion.reset();last="";unconfirmed.clear();info.replaceChildren();
        readInfo.textContent="Community access is unavailable. Refresh to check your access.";
        root.hidden=false;
        if(panel.childNodes.length!==2||panel.firstChild!==readInfo||panel.lastChild!==launcher){
          if(active===launcher)retiredRead={control:active,reveal:elementPlacement(active)?.full};
          panel.replaceChildren(readInfo,launcher);
        }
        return;
      }
      const fieldReading=!payload&&passive?parkedFieldReading(projectMotion.snapshot()):null;
      const feedback=payload?info:readInfo;
      const restoreRead=!payload&&readInfo.contains(document.activeElement);
      if(e.status===428){
        const login=node("a","","Confirm with Google");
        login.href="/signin.html?confirm=1#activity";
        const prefix=payload?"Confirm before sharing. ":"Confirm to refresh projects. ";
        // A repeated passive refusal is the same reader, not a new notice.
        if(payload)writeFeedback(prefix,login);
        else if(!passive||feedback.childNodes.length!==2||
           feedback.firstChild.nodeType!==Node.TEXT_NODE||feedback.firstChild.data!==prefix||
           !feedback.lastChild.isEqualNode(login))feedback.replaceChildren(prefix,login);
      }else if(!payload){
        const copy=e.status===403?"Check your invitation and the exact viewer address.":
          "Could not refresh projects. Try again.";
        if(!passive||feedback.childNodes.length!==1||feedback.firstChild.nodeType!==Node.TEXT_NODE||
           feedback.firstChild.data!==copy)feedback.textContent=copy;
      }else{
        writeFeedback(e.status===409?"This project changed. Refresh before continuing.":
          e.status===403?"Check your invitation and the exact viewer address.":
          e.status===400?"Check the text and the invitation. An optional source must be a public GitHub issue or pull request, X post or canonical Reddit comment link.":
          "Could not confirm the update. Try again or refresh.");
      }
      if(!feedback.isConnected)panel.prepend(feedback);
      // Before the first accepted projection, a read failure is not an empty list.
      if(!payload&&!last){
        root.hidden=false;
        if(!refreshControl())panel.append(refreshButton());
      }
      if(fieldReading)restoreParkedField(fieldReading,fieldReading.field);
      if(restoreRead)restoreFocus(readInfo.querySelector("a")||refreshControl());
    }finally{
      if(reader)parking.removeEventListener("click",reader.close);
      if(seq===call){
        if(explicitRead){
          statusText(source,"Refresh projects");
          parking.removeAttribute("aria-description");
        }
        busy=false;panel.inert=false;
        const active=document.activeElement;
        if(hiddenOwned&&root.hidden&&(active===document.body||active===hiddenOwned&&!active.getClientRects().length)){
          const heading=$("heading");heading.tabIndex=-1;restoreFocus(heading,active);
        }else if(retiredRead&&[retiredRead.control,document.body].includes(active)){
          restoreFocus(refreshControl(),active,retiredRead.reveal);
        }else reader?.handoff(replaying&&unconfirmed.get(signature)?.control||refreshControl());
      }
      reader?.close();
    }
  }
  function invitation(project,projects,now,projectNames){
    const box=section(project?"Invite one more viewer":"Start an opt-in project");
    box.dataset.key=project?.id||"new";
    const [f,go]=form("Invite in Studio",body=>update({...body,...(!project?{kind:"general"}:{}),action:"invite",project:project?.id||"",approved:true},false,
      "Share this brief with "+body.email+" in Studio? No email will be sent."));
    f.append(node("small","","Only a named Google viewer can accept."));
    if(!project){
      field(f,"Project or cohort name","label",80);
      const brief=field(f,"Invitation for this group","brief",600);
      const hint=node("small","","Describe the purpose and what feedback you are inviting.");hint.id="community-brief-hint";
      brief.setAttribute("aria-describedby",hint.id);f.append(hint);
      const baseline=field(f,"Earlier cohort","baseline",0,{},false);
      baseline.add(new Option("No baseline",""));
      for(const p of projects)if(p.end<=now)
        baseline.add(new Option(projectNames.get(p.id)?.baseline??(p.label+" · "+date(p.start)),p.id));
      baseline.parentElement.hidden=baseline.length===1;
      baselineContexts.set(baseline,baselineContext(baseline,projectNames));
    }
    field(f,"Approved viewer email","email",254);
    projectActions.set(go,{project:project?String(project.id):"",
      key:JSON.stringify(["invite",project?.id,project?.label,project?.brief]),baseline:f.elements.namedItem("baseline")});
    f.append(go);box.append(f);return box;
  }
  function memberAction(control,p,m,action,post=null){
    projectActions.set(control,{project:String(p.id),key:JSON.stringify([p.id,m.id,m.revision,action,post?.id])});
    return control;
  }
  const draftFields=box=>[...box.querySelectorAll("input,textarea,select")].some(field=>
    field.localName==="select"?field.selectedIndex>0:!!field.value);
  function participation(box,p,m,send,now,draft){
    if(m.state==="invited"){
      if(now<p.initial_end){
        const [f,go]=form("Join voluntarily",body=>send("join",{...body,consent:true}));
        f.dataset.key="join-"+m.id;
        f.append(node("small","","Optional. The owner sees your contributions. Studio shares case topics with its AI team and measures outcomes in aggregate. You can withdraw."));
        field(f,"Credit name, optional","credit",60,null,false);
        f.append(memberAction(go,p,m,"join"));box.append(f);
      }
      box.append(memberAction(button("Decline",()=>send("decline")),p,m,"decline"));
      return;
    }
    const initial=now<p.initial_end;
    if(initial||draft){
      // The complete member post list includes both questions and proposals.
      // A closed invitation can keep an existing unsent draft, but cannot submit.
      const full=m.posts.length>=20,blocked=!initial||full;
      const [f,go]=form("Share with the owner",({action,...body})=>{if(!blocked)send(action,body);});
      f.dataset.key="post-"+m.id;
      if(blocked){
        go.disabled=true;
        f.append(node("small","",initial?"This invitation has reached its 20-contribution limit. You can still review replies or withdraw.":
          "The initial contribution period has ended. You can still copy your unsent draft."));
      }
      field(f,"Your contribution","action",0,{question:"Question",proposal:"Proposal"});
      field(f,"Leave out personal details and account data.","body",800);
      field(f,"Public GitHub issue or pull request, X post or canonical Reddit comment link (optional)","source",500,null,false);
      f.append(blocked?go:memberAction(go,p,m,"contribute"));box.append(f);
    }
    if(!initial&&m.first_action&&now<p.end&&!m.returned){
      const from=Math.max(p.initial_end,m.first_action+86400);
      if(now>=from)box.append(memberAction(button("I returned to this project",()=>send("return",{confirmed:true})),p,m,"return"));
      else box.append(node("small","","Return from "+date(from)));
    }
    if(m.returned)box.append(node("small","needed","Return recorded"));
  }
  function member(p,m,owner,now,forms){
    const box=node("article","initiative");
    const send=(action,values={},question="")=>update({...values,action,member:m.id,revision:m.revision},false,question);
    box.append(node("strong","",(m.credit?m.credit+" · ":"")+"Contributor #"+m.id+" · "+labels[m.state]));
    const distinguishReplies=!owner&&m.posts.filter(post=>post.state==="replied").length>1;
    if(!owner){
      const old=forms.get("post-"+m.id);
      const draft=m.state==="active"&&old?.closest("[data-project]")?.dataset.project===String(p.id)&&draftFields(old);
      participation(box,p,m,send,now,draft);
    }
    const distinguishProposals=m.posts.filter(post=>post.kind==="proposal").length>1;
    const genericOwnerReplies=owner?m.posts.filter(post=>["pending","reopened"].includes(post.state)&&
      (post.kind==="question"||!distinguishProposals)).length:0;
    for(const post of m.posts){
      const part=node("div","initiative");
      const marked=post.kind==="proposal"&&distinguishProposals;
      const name=post.kind==="question"?"Question"+" · #"+post.ticket:marked?"Proposal · #"+post.id:"Proposal";
      part.append(node("strong","",name),node("p","answer",post.body));
      if(post.source)part.append(node("small","",post.source));
      if(post.reply)part.append(node("small","","Owner reply"),node("p","answer",post.reply));
      if(post.state==="resolved")part.append(node("strong","needed","Confirmed by requester"));
      if(post.state==="reopened")part.append(node("strong","","More help requested"));
      if(owner&&["pending","reopened"].includes(post.state)){
        const target="Contributor #"+m.id+" · Project "+p.id+" · "+
          (post.kind==="question"?"Question #"+post.ticket+" · Post #"+post.id:"Proposal #"+post.id);
        const [f,go]=form("Share reply",body=>send("answer",{...body,post:post.id,approved:true},
          "Share this reply only with this contributor in Studio?\n\n"+target));
        f.dataset.key="reply-"+post.id+"-"+post.state;
        const reply=field(f,"Reply visible to this contributor","body",1200);
        if(marked||post.kind==="question"&&genericOwnerReplies>1){
          reply.setAttribute("aria-label","Reply visible to this contributor · "+name);
          go.setAttribute("aria-label","Share reply · "+name);
        }
        reply.ariaDescription=target;go.ariaDescription=target;
        f.append(memberAction(go,p,m,"answer",post));part.append(f);
      }else if(!owner&&post.state==="replied"){
        const buttons=node("div","buttons");
        const actions=[memberAction(button("That resolved it",()=>send("resolve",{post:post.id})),p,m,"resolve",post),
          memberAction(button("I still need help",()=>send("reopen",{post:post.id})),p,m,"reopen",post)];
        if(distinguishReplies)for(const action of actions)action.ariaLabel=action.textContent+" · "+name;
        buttons.append(...actions);
        part.append(buttons);
      }
      box.append(part);
    }
    if(m.state==="active"||owner&&m.state==="invited"){
      const action=owner?(m.state==="active"?"Remove participant":"Remove invitation"):"Withdraw";
      const contributor="Contributor #"+m.id,project="Project "+p.id;
      const target=contributor+" · "+project+" · "+p.label;
      const remove=button(action,()=>send(owner?"revoke":"withdraw",{},
        action+" — "+target+"?\n\nThis removes participation, posts, credit and outcomes from this project."),"quiet");
      remove.ariaDescription=target;
      box.append(memberAction(remove,p,m,owner?"revoke":"withdraw"));
    }
    return box;
  }
  function draw({owner,can_invite,projects,now},sent,passive=false,motionOwner=null,parkedReading=null,formatKey){
    root.hidden=!can_invite&&!projects.length;
    const passiveReader=passive&&!owner&&!can_invite;
    // Rebuild current controls before deciding whether a focused action
    // or a read-only project can keep its original DOM.
    const previous=projectBoxes(),priorProjects=indexedProjects(previous),currentProjects=uniqueIndex(projects,p=>String(p.id));
    const reading=passive&&!root.hidden?projectReading(previous,document.activeElement,motionOwner,priorProjects):null;
    // Carry a draft only to the same form, topic and audience. The account's
    // whole panel is cleared when the user or permission changes.
    const forms=new Map(),focused=document.activeElement;
    const fieldReading=passive&&document.hasFocus()&&draftField(focused);
    const fieldMoved=fieldReading&&(motionOwner===focused||carriedMotion.has(focused));
    const fieldReveal=fieldReading&&!fieldMoved&&elementPlacement(focused)?.full;
    const fieldAnchor=fieldMoved&&parkedReading?.field===focused?parkedReading:null;
    let parkedField=null,retainedActionProject=null;
    const action=passive&&document.hasFocus()&&panel.contains(focused)&&projectActions.get(focused);
    const actionMoved=action&&(motionOwner===focused||carriedMotion.has(focused));
    const bounds=action&&focused.getBoundingClientRect();
    const actionReveal=action&&!actionMoved&&bounds.top>=0&&bounds.bottom<=innerHeight;
    for(const box of panel.querySelectorAll("[data-key]")){
      if(sent&&(sent.action==="invite"&&box.dataset.key===(sent.project||"new")||
         ["proposal","question"].includes(sent.action)&&box.dataset.key==="post-"+sent.member)){
        const form=box.matches("form")?box:box.querySelector("form");
        // A retry button can settle the original after a newer draft was
        // typed. Clear only the authored fields that actually went through.
        if(form&&[...new FormData(form)].every(([name,value])=>sent[name]===value))continue;
      }
      forms.set(box.dataset.key,box);
    }
    const open=new Set([...panel.querySelectorAll("[data-project][open]")].map(box=>box.dataset.project));
    const sectionTitle=root.querySelector("summary");
    if(sectionTitle.textContent!=="Community projects")sectionTitle.textContent="Community projects";
    // A refreshed list is not a receipt for a pending submission.
    if(sent||!unconfirmed.size)writeFeedback(sent?.action==="invite"?"Invitation saved in Studio.":
      sent?.action==="answer"?"Reply shared with the contributor.":"");
    const children=[info,refreshButton()];
    if(readInfo.textContent)children.unshift(readInfo);
    const date=projectDateReader(passiveReader),projectNames=projectLabels(projects,date);
    // Replacing a button between press and release cancels native activation.
    // Keep its row only for one unchanged action in the same current projection.
    function actionRow(box,same,project){
      actionRows.set(box,{owner,can_invite,project});
      const prior=actionRows.get(same);
      if(!action||!prior||!same.contains(focused)||prior.owner!==owner||prior.can_invite!==can_invite||
         JSON.stringify(prior.project)!==JSON.stringify(project))return box;
      const matching=row=>[...row.querySelectorAll("button")].filter(b=>projectActions.get(b)?.key===action.key);
      const matches=matching(box);
      if(matches.length!==1||matching(same).length!==1)return box;
      const baseline=projectActions.get(matches[0]).baseline;
      if(baseline){
        baseline.value=action.baseline.value;
        if(baseline.value!==action.baseline.value)return box;
        baselineContexts.get(baseline)();
      }
      if(!same.isEqualNode(box))return box;
      retainedActionProject=same;
      return same;
    }
    if(can_invite){
      const box=invitation(null,projects,now,projectNames),old=forms.get(box.dataset.key);
      const same=old?.parentElement===panel&&old;
      if(same)box.open=same.open;
      children.push(actionRow(box,same,null));
    }
    for(const p of projects){
      const readOnly=!owner&&!can_invite&&!p.members.length;
      const id=String(p.id),same=!sent&&currentProjects.get(id)===p&&priorProjects.get(id);
      const known=readOnly&&same&&readingProjects.has(same)?same:null;
      const prior=passiveReader&&known;
      const projection=readOnly&&account?.role==="viewer"?JSON.stringify(p):null;
      const marker=projectNames.get(p.id)?.marker,previousReader=prior&&readerRows.get(prior);
      // Only the exact passive viewer row, its current collision marker and
      // the already sampled local format may skip detached reconstruction.
      if(projection!==null&&previousReader?.projection===projection&&
         previousReader.marker===marker&&previousReader.formatKey===formatKey){
        children.push(prior);continue;
      }
      const box=section(p.label,true,projectNames.get(p.id)?.marker);
      box.dataset.project=p.id;
      if(readOnly)readingProjects.add(box);
      // A sole new project opens initially. Preserve a surviving unique
      // project's deliberate disclosure state on a read, even
      // when the participant's current answers or membership are changing.
      const choice=same;
      box.open=choice?choice.open:open.has(p.id)||(!owner&&projects.length===1)||sent?.project===p.id;
      box.append(node("p","answer",p.brief));
      box.append(node("small","","Initial week · "+(projectNames.get(p.id)?.when??date(p.start))+" – "+date(p.initial_end)),
        node("small","","Follow-up · "+date(p.initial_end)+" – "+date(p.end)));
      if(owner){
        if(can_invite&&now<p.initial_end){
          const invite=invitation(p,projects,now,projectNames),old=forms.get(invite.dataset.key);
          if(old&&same&&same.contains(old))invite.open=old.open;
          box.append(invite);
        }
        for(const r of p.evidence){
          const [label,sample,missing]=Object.hasOwn(stats,r.metric)?stats[r.metric]:
            [r.metric,["observation","observations"],["missing observation","missing observations"]];
          const pending=r.metric==="return_7d"&&now<p.end;
          const count=pending?r.recorded+" recorded from "+withUnit(r.initial,sample)+" so far":
            r.numerator+" of "+withUnit(r.denominator,sample);
          const status=now<r.ended_at?"Period open":r.value==null?"Inconclusive":"";
          box.append(node("small","",[label,count,pending?"":withUnit(r.missing,missing),
            withUnit(r.withdrawn,["participant withdrawn","participants withdrawn"]),status].filter(Boolean).join(" · ")));
        }
      }
      for(const m of p.members)box.append(member(p,m,owner,now,forms));
      if(projection!==null){
        const nextReader={projection,marker,formatKey};
        readerRows.set(box,nextReader);
        if(prior&&previousReader?.projection===projection){
          // A new local format changes only the projected dates when the
          // exact project and its current disambiguated summary agree.
          if(projectSummary(prior).isEqualNode(projectSummary(box))){
            const old=prior.querySelectorAll(":scope > small");
            box.querySelectorAll(":scope > small").forEach((label,i)=>{
              if(old[i])updateScheduleCaption(old[i],label.textContent,["Initial week · ","Follow-up · "][i]);
            });
          }
          if(prior.isEqualNode(box)){readerRows.set(prior,nextReader);children.push(prior);continue;}
        }
      }
      children.push(readOnly?box:actionRow(box,same,p));
    }
    let restoreSelection;
    if(retainedActionProject||passiveReader&&children.some(row=>row.parentElement===panel&&readerRows.has(row)))
      restoreSelection=updateReaderRows(children,retainedActionProject);
    else panel.replaceChildren(...children);
    const retainedReadingProject=reading?.unique&&uniqueProject(projectBoxes(),reading.id);
    for(const box of panel.querySelectorAll("[data-key]")){
      const old=forms.get(box.dataset.key);
      if(!old||old===box)continue;
      if(old.open)box.open=true;
      const fields="input,select,textarea";
      const current=box.querySelectorAll(fields);
      old.querySelectorAll(fields).forEach((field,i)=>{
        if(current[i]?.name!==field.name)return;
        const replacement=current[i];
        if(field.name==="baseline"&&![...replacement.options].some(o=>o.value===field.value)){
          // A retired cohort is no longer selectable. Keep the replacement
          // selector only if visible; otherwise return to the invitation brief.
          if(field===focused)restoreFocus(replacement.getClientRects().length?replacement:box.querySelector('[name="brief"]'));
          return;
        }
        replacement.value=field.value;
        fieldChecks.get(replacement)?.();
        baselineContexts.get(replacement)?.();
        if(field===focused){
          if(fieldReading){
            // Follow a stationary exact field only. A genuine reading
            // gesture still owns the viewport, including across replacement.
            const from=document.activeElement;
            if(from===document.body||from===focused||from===replacement)
              restoreFocus(replacement,from,fieldReveal);
            if(fieldMoved&&document.activeElement===replacement&&replacement!==focused){
              parkedField=replacement;
              carriedMotion.add(replacement);
              replacement.addEventListener("blur",()=>carriedMotion.delete(replacement),{once:true});
            }
          }else replacement.focus({preventScroll:true});
        }
        // A reader can move from an exact draft to its project disclosure
        // before a refresh; preserve the draft's selection for their return.
        if((field===focused||retainedReadingProject&&retainedReadingProject.contains(replacement))&&field.selectionStart!=null)
          replacement.setSelectionRange(field.selectionStart,field.selectionEnd,field.selectionDirection);
      });
    }
    // The parked editor's exact visit still owns the reading position.
    // DOM replacement and native anchoring vary by engine; preserve the
    // same visible project summary, not merely the old absolute offset.
    if(parkedField)restoreParkedField(fieldAnchor,parkedField);
    restoreProjectReading(reading);
    // The passive read may replace an unchanged authorized contribution
    // action while another project changed. Only its exact current revision
    // can regain focus; changed/removed actions return to a neutral reader.
    if(action&&!root.hidden&&root.open&&document.activeElement===document.body){
      const same=[...panel.querySelectorAll("button")].filter(b=>{
        const current=projectActions.get(b);
        return current?.key===action.key&&current.baseline?.value===action.baseline?.value;
      });
      const boxes=projectBoxes().filter(box=>box.dataset.project===action.project);
      const target=same.length===1?same[0]:boxes.length===1?projectSummary(boxes[0]):refreshControl();
      restoreFocus(target,document.body,actionReveal);
      if(same.length===1&&actionMoved&&document.activeElement===target){
        carriedMotion.add(target);
        target.addEventListener("blur",()=>carriedMotion.delete(target),{once:true});
      }
    }
    if(retainedActionProject&&actionReveal&&document.activeElement===focused&&!elementPlacement(focused)?.full)
      restoreFocus(focused,focused);
    restoreSelection?.();
  }
  function sync(user){
    if(!user){if(account)clear();return;}
    if(account&&account.email===user.email&&account.role===user.role){
      if(Date.now()-checked>=20000)update(null,true);
      return;
    }
    clear();account=user;
    panel.inert=false;update();
  }
  function hasDraft(){
    return unconfirmed.size>0||draftFields(panel);
  }
  return {sync,clear,hasDraft};
}
