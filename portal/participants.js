import {paintPortrait,portraitPicker} from "./portraits.js";
import {draftReader,mentionDraft,guardChatActions,messageSize,messageAction,responseActions,quoteText} from "./chat.js";
import {documentSummary,fileIcon,downloadIcon,canPreviewDocument,openDocumentReader,closeDocumentReader} from "./document-reader.js";
import {isDocument,byteLabel,readDocumentBlob,downloadDocumentURL,documentDraft,uploadAttachments,attachmentCaption} from "./media.js";
import {avatarHue,avatarInitials,memberDisplayName,setMemberName,recipientList,recipientLines,mentionButton,mentionPreview,pageListOption,line,node,channelPrefix,channelLabel,channelDisambiguators,identitySuffixes,visibleName,authoredDisplayName,memberMatcher,memberDiscoveryText,rememberPosition,watchReaderScroll,elementPlacement,readerBounds as visibleBounds,fullyInReader as fullyVisible,showProgress,pathIcon,setButtonDestination,button as baseButton,countLabel as count,taskLabel as taskState,shortTimeFormatter,statusText,trimUnicodeWhitespace,selectedChildRange,spliceSelectedText,answerWithSources,copyChatLink,copyChatResponse,clearChatCopy} from "./ui.js";

const paths={
  copy:"M9 9h11v12H9zM15 6V3H4v12h2",
  link:"M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.8 1.8M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.8-1.8",
  mention:"M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0M16 8v5a3 3 0 0 0 6 0v-1a10 10 0 1 0-4 8",
  picture:"M4 4h16v16H4zM4 17l5-5 4 4 3-3 4 4M16 9a1.5 1.5 0 1 1-3 0 1.5 1.5 0 1 1 3 0",
  still:"M4 4h16v16H4zM4 8h16M4 16h16M9 4v4m6-4v4M9 16v4m6-4v4",
  menu:"M3 5h18M3 12h18M3 19h18",back:"M19 12H5m6-6-6 6 6 6",
  search:"M16 16l5 5M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0",
  tasks:"M9 11l3 3 8-9M12 4H5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-7",
  send:"M12 20V4m-7 7 7-7 7 7",reply:"M8 5l-5 5 5 5M3 10h9a8 8 0 0 1 8 8",
  people:"M15 20v-2a6 5 0 0 0-12 0v2M12.5 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0M16 4a3 3 0 0 1 0 6m1 4q4 0 4 6"
};
const icon=name=>pathIcon(paths[name]);
const noListedMembers="No listed members";
function button(cls,label,click,glyph){
  const el=baseButton(label,click,cls);
  if(glyph)el.prepend(icon(glyph));
  return el;
}
function control(label,click,glyph){
  const el=button("ph-control","",click,glyph);
  el.setAttribute("aria-label",label);el.title=label;
  return el;
}
function face(name,id,portrait){
  const el=node("span","post-face ph-face",avatarInitials(name));
  el.dataset.hue=avatarHue(id);el.ariaHidden="true";
  return paintPortrait(el,portrait);
}
function status(){
  const el=node("div","ph-notice");el.setAttribute("role","status");
  return el;
}
function time(seconds,shortTime,el=node("time")){
  const date=new Date(seconds*1000);
  const iso=date.toISOString(),title=date.toLocaleString();
  if(el.dateTime!==iso)el.dateTime=iso;
  if(el.title!==title)el.title=title;
  statusText(el,shortTime(date));
  return el;
}
function warning(event){event.preventDefault();event.returnValue="";}
const visual=/^(?:image\/(?:jpeg|gif|png|webp)|video\/(?:mp4|quicktime|webm))$/;
function previews(post){
  if(post?.member_id!=="owner"||!Array.isArray(post.previews)||post.previews.length>4)return [];
  return post.previews.filter(v=>v&&Number.isInteger(v.slot)&&v.slot>=0&&v.slot<4&&
    visual.test(v.mime)&&/^[a-f0-9]{64}$/.test(v.preview));
}
function documents(post){
  if(post?.held||post?.simulated||!Array.isArray(post?.files)||post.files.length>4)return [];
  const files=post.files.filter(f=>isDocument(f)&&Number.isInteger(f.slot)&&f.slot>=0&&f.slot<4);
  return new Set(files.map(f=>f.slot)).size===files.length?files:[];
}
function sameDocument(current,file){
  return current&&current.slot===file.slot&&current.sha256===file.sha256&&current.filename===file.filename&&
    current.mime===file.mime&&current.size===file.size;
}
async function jpeg(data,expected){
  if(typeof data!=="string"||data.length>65536)throw Error();
  const bytes=Uint8Array.from(atob(data),c=>c.charCodeAt(0));
  if(bytes.length>48*1024||bytes[0]!==255||bytes[1]!==216||bytes[2]!==255||
    bytes.at(-2)!==255||bytes.at(-1)!==217)throw Error();
  const hash=await crypto.subtle.digest("SHA-256",bytes);
  if(Array.from(new Uint8Array(hash),n=>n.toString(16).padStart(2,"0")).join("")!==expected)throw Error();
  return new Blob([bytes],{type:"image/jpeg"});
}

// Keep untouched articles in the document. Removing and re-attaching
// every loaded page disrupts reading, keyboard focus and text selection.
function updateRows(feed,rows){
  const keep=new Set(rows);
  for(const old of Array.from(feed.children))if(!keep.has(old))old.remove();
  // Re-inserting a pressed button cancels native activation even if it ends
  // up at exactly the same position. Order the siblings around it instead.
  const held=feed.querySelector(":scope > button:active")||document.activeElement;
  const pivot=held?.parentElement===feed?rows.indexOf(held):-1;
  let before=held;
  for(let i=pivot-1;i>=0;i--){
    if(rows[i].nextSibling!==before)feed.insertBefore(rows[i],before);
    before=rows[i];
  }
  let next=pivot<0?feed.firstChild:held.nextSibling;
  for(let i=pivot+1;i<rows.length;i++){
    if(rows[i]===next)next=next.nextSibling;
    else feed.insertBefore(rows[i],next);
  }
}


// A native Range can follow an insertBefore into unrelated task text.
// Retain a selection only when its exact selected passage still exists.
// Lists supply their next rows. A detail can span the heading and body,
// so verify the complete passage after any in-place caption splice.
function preserveTaskSelection(pane,rows){
  if(!document.getSelection)return;
  if(rows&&(!document.hasFocus()||pane.children.length===rows.length&&rows.every((row,i)=>pane.children[i]===row)))return;
  const owner=pane.parentElement,localFocus=()=>document.activeElement===document.body||owner?.contains(document.activeElement);
  const selection=document.getSelection();
  if((rows&&!localFocus())||selection?.rangeCount!==1||
     !pane.contains(selection.anchorNode)||!pane.contains(selection.focusNode)||!selection.toString())return;
  // Local search, heading or Close can own focus while the exact task
  // passage is selected. Capture the Range directly without requiring a
  // task row to be the active control.
  const range=selection.getRangeAt(0),children=[...pane.children],
    first=children.findIndex(row=>row.contains(range.startContainer)),last=children.findIndex(row=>row.contains(range.endContainer));
  const selected=!rows?[pane]:first>=0&&last>=first?children.slice(first,last+1):[];
  const channelRow=row=>row.matches(".ph-nav[data-anchor]")&&row.dataset.anchor.startsWith("channel:");
  const channels=pane.matches?.(".ph-list")&&selected.length&&selected.every(channelRow);
  if(!selected.length||rows&&!channels&&!selected.every(row=>row.matches(".ph-task[data-anchor]")))return;
  const {startContainer:start,startOffset:from,endContainer:end,endOffset:to}=range;
  const {anchorNode:anchor,anchorOffset:a,focusNode:focus,focusOffset:f}=selection;
  const copy=selection.toString();
  function pieces(r,items){
    const parts=[];
    for(const item of items){
      const walker=document.createTreeWalker(item,NodeFilter.SHOW_TEXT);
      for(let n=walker.nextNode();n;n=walker.nextNode())if(r.intersectsNode(n)){
        const left=n===r.startContainer?r.startOffset:0,right=n===r.endContainer?r.endOffset:n.length;
        if(right>left)parts.push([n,left,right,n.data.slice(left,right)]);
      }
    }
    return parts;
  }
  const prior=pieces(range,selected);
  if(!prior.length)return;
  // A visible detail may have lost focus. Validate the browser's passage
  // without restoring a range or taking focus. A heading splice can move
  // the offsets of surviving text without changing its contribution.
  if(!rows)return ()=>{
    if(selection.rangeCount!==1||!pane.contains(selection.anchorNode)||!pane.contains(selection.focusNode))return;
    const after=pieces(selection.getRangeAt(0),selected);
    if(selection.anchorNode!==anchor||selection.focusNode!==focus||selection.toString()!==copy||
       after.length!==prior.length||after.some(([n,,,text],i)=>n!==prior[i][0]||text!==prior[i][3]))
      selection.removeAllRanges();
  };
  // A selected channel passage can end at the empty edge of an adjacent
  // caption. Only its positive characters belong to the selected passage.
  // Resolve an empty retired edge to the exact surviving channel boundary
  // (or the nearest retained positive edge when that channel disappears).
  const emptyEdge=row=>!prior.some(([n])=>row.contains(n))?row.dataset.anchor:null;
  const startEdge=channels?emptyEdge(selected[0]):null,endEdge=channels?emptyEdge(selected.at(-1)):null;
  function channelBoundary(n,at,key,first){
    if(pane.contains(n))return [n,at];
    if(!key)return null;
    const matches=[...pane.children].filter(row=>channelRow(row)&&row.dataset.anchor===key);
    if(matches.length>1)return null;
    const part=first?prior[0]:prior.at(-1);
    const positive=[...pane.children].find(row=>row.contains(part[0]));
    // The removed empty edge contributed only native block separation.
    // An immediately adjacent channel can carry that same empty edge;
    // the positive pieces and exact native copy must still agree below.
    const adjacent=first?positive?.previousElementSibling:positive?.nextElementSibling;
    const boundary=matches[0]||(adjacent&&channelRow(adjacent)?adjacent:null);
    if(boundary){
      const walker=document.createTreeWalker(boundary,NodeFilter.SHOW_TEXT);
      let text=walker.nextNode();
      if(first)for(let next=walker.nextNode();next;next=walker.nextNode())text=next;
      return text?[text,first?text.length:0]:null;
    }
    return pane.contains(part[0])?[part[0],part[first?1:2]]:null;
  }
  return ()=>{
    if(!document.hasFocus()||!localFocus()||document.getSelection()!==selection)return;
    // A synchronous focus repair may clear the native Range. An actual
    // newer nonempty selection outside this pane is not ours to change.
    if(selection.rangeCount&&(!pane.contains(selection.anchorNode)||!pane.contains(selection.focusNode))&&selection.toString())return;
    if(channels){
      const left=channelBoundary(start,from,startEdge,true),right=channelBoundary(end,to,endEdge,false);
      let same=false;
      if(left&&right)try{
        const children=[...pane.children],first=children.findIndex(row=>row.contains(left[0])),
          last=children.findIndex(row=>row.contains(right[0]));
        const current=first>=0&&last>=first?children.slice(first,last+1):[];
        if(current.length&&current.every(channelRow)){
          const next=document.createRange();next.setStart(...left);next.setEnd(...right);
          const after=pieces(next,current);
          same=!next.collapsed&&next.startContainer===left[0]&&next.startOffset===left[1]&&
            next.endContainer===right[0]&&next.endOffset===right[1]&&
            after.length===prior.length&&after.every((part,i)=>part.every((value,j)=>value===prior[i][j]));
        }
      }catch{}
      if(!same){selection.removeAllRanges();return;}
      const backward=anchor===end&&a===to;
      const [newAnchor,newA]=backward?right:left,[newFocus,newF]=backward?left:right;
      if(selection.isCollapsed||selection.toString()!==copy||selection.anchorNode!==newAnchor||
         selection.anchorOffset!==newA||selection.focusNode!==newFocus||selection.focusOffset!==newF)
        selection.setBaseAndExtent(newAnchor,newA,newFocus,newF);
      if(selection.isCollapsed||selection.toString()!==copy||selection.anchorNode!==newAnchor||
         selection.anchorOffset!==newA||selection.focusNode!==newFocus||selection.focusOffset!==newF)
        selection.removeAllRanges();
      return;
    }
    let same=false;
    if(pane.contains(start)&&pane.contains(end)){
      const children=[...pane.children],first=children.findIndex(row=>row.contains(start)),
        last=children.findIndex(row=>row.contains(end));
      const current=first>=0&&last>=first?children.slice(first,last+1):[];
      if(current.length===selected.length&&current.every((row,i)=>row===selected[i]))try{
        const next=document.createRange();next.setStart(start,from);next.setEnd(end,to);
        const after=pieces(next,current);
        same=!next.collapsed&&next.startContainer===start&&next.startOffset===from&&
          next.endContainer===end&&next.endOffset===to&&after.length===prior.length&&
          after.every((part,i)=>part.every((value,j)=>value===prior[i][j]));
      }catch{}
    }
    if(!same){selection.removeAllRanges();return;}
    // Some native retargeting reports collapsed even with unrelated copied
    // text. Restore only the verified original exact Text passage.
    if(selection.isCollapsed||selection.toString()!==copy||selection.anchorNode!==anchor||selection.anchorOffset!==a||selection.focusNode!==focus||selection.focusOffset!==f)
      selection.setBaseAndExtent(anchor,a,focus,f);
    if(selection.isCollapsed||selection.toString()!==copy)selection.removeAllRanges();
  };
}

function uniqueAnchors(rows){
  const keys=new Map();
  for(const row of rows){
    const key=row.dataset.anchor;
    if(key)keys.set(key,keys.has(key)?null:row);
  }
  return keys;
}

// A public navigation button opens the current record by stable ID. Reuse it
// only while its destination, label and presented state are all unchanged.
function retainActions(container,rows){
  const previous=uniqueAnchors(container.children),current=uniqueAnchors(rows);
  return rows.map(row=>{
    const key=row.dataset.anchor,old=previous.get(key);
    return current.get(key)===row&&old?.isEqualNode(row)?old:row;
  });
}

// A filtered directory can keep many existing members while other rows
// disappear. Compare the exact rendered inputs before constructing a row.
function directoryMemberRows(container,people,names,marks,build){
  const previous=uniqueAnchors(container.children),counts=new Map();
  for(const person of people)counts.set(person.id,(counts.get(person.id)||0)+1);
  return people.map(person=>{
    const {label,suffix}=names.get(person.id);
    const fields=[person.id,person.name,person.role,person.portrait,label,suffix];
    const old=counts.get(person.id)===1&&previous.get("member:"+person.id);
    const prior=old&&marks.get(old);
    if(prior&&fields.every((value,i)=>Object.is(value,prior[i])))return old;
    const fresh=build(person);
    // A changed raw value can still have exactly the old presentation.
    const row=old&&old.isEqualNode(fresh)?old:fresh;
    marks.set(row,fields);
    return row;
  });
}

// Channel search keeps exact surviving navigation labels. A changed member
// match must not reconstruct every unchanged channel before reconciliation.
function directoryChannelRows(container,channels,labels,marks,current,build){
  if(!channels.length)return [];
  const previous=uniqueAnchors(container.children),counts=new Map();
  for(const group of channels)counts.set(group.id,(counts.get(group.id)||0)+1);
  return channels.map(group=>{
    const fields=[group.id,group.title,labels.get(group.id),current===group.id];
    const old=counts.get(group.id)===1&&previous.get("channel:"+group.id);
    const prior=old&&marks.get(old);
    if(prior&&fields.every((value,i)=>Object.is(value,prior[i])))return old;
    const fresh=build(group);
    const row=old&&old.isEqualNode(fresh)?old:fresh;
    marks.set(row,fields);
    return row;
  });
}

// Keep a native press on an unchanged page destination. Each page button
// includes its label and full cursor path, so a new path gets a new control.
function retainPager(pager,next){
  if(!pager)return next;
  const previous=[...pager.children];
  updateRows(pager,[...next.children].map(button=>previous.find(old=>old.isEqualNode(button))||button));
  return pager;
}

function restoreRowFocus(control,reveal,pane){
  control.focus({preventScroll:true});
  if(!reveal||document.activeElement!==control||fullyVisible(control,pane))return;
  // Reveal only within the pane that used to contain a fully visible row.
  // Integer scroll positions need an outward rounding at fractional edges.
  if(pane){
    const r=control.getBoundingClientRect(),b=visibleBounds(pane);
    const delta=r.top<b.top?Math.floor(r.top-b.top):r.bottom>b.bottom?Math.ceil(r.bottom-b.bottom):0;
    if(delta)pane.scrollBy({top:delta,behavior:"instant"});
  }else control.scrollIntoView({block:"nearest",behavior:"instant"});
}

// Detail content and the surrounding page can both scroll in a short window.
function restoreDetailRowFocus(row,reveal,pane){
  restoreRowFocus(row,reveal,pane);
  if(reveal&&document.activeElement===row){
    const r=row.getBoundingClientRect();
    if(r.top<0||r.bottom>innerHeight)
      window.scrollBy({top:r.top<0?Math.floor(r.top):Math.ceil(r.bottom-innerHeight),behavior:"instant"});
  }
}

// Preserve actual motion for the focused directory row, including across
// a passive replacement of its exact key. Native blur ends that choice.
function watchDirectoryReader(list){
  const carried=new WeakSet();
  const reader=watchReaderScroll({events:list,focused:()=>{
    const active=document.activeElement;
    return list.contains(active)&&(active.dataset.anchor||active.dataset.pageKey)?active:null;
  },position:()=>list.scrollTop,limit:()=>Math.max(0,list.scrollHeight-list.clientHeight)});
  return {
    moved(control){return reader.snapshot()===control||carried.has(control);},
    carry(control){carried.add(control);control.addEventListener("blur",()=>carried.delete(control),{once:true});},
    close:reader.close
  };
}
// Recent activity can send a channel to the top. Follow the rows that
// stayed together, even when the moving channel was itself visible.
function replaceDirectory(list,rows,fallback,reader){
  const scroll=list.scrollTop,bounds=list.getBoundingClientRect(),anchors=new Map();
  const active=document.activeElement,focus=list.contains(active)&&active.dataset.anchor;
  const pageFocus=list.contains(active)&&active.dataset.pageKey;
  // A native keyboard landing can leave a subpixel edge beyond the
  // rounded pane. Use the shared visual tolerance for this prior sample;
  // a deliberate parked reader still owns its position.
  const moved=reader.moved(active),placement=(focus||pageFocus)&&elementPlacement(active);
  const reveal=placement?.visible&&placement.full&&!moved;
  if(scroll&&bounds.height){
    for(const row of list.children){
      const box=row.getBoundingClientRect();
      if(box.top>=bounds.bottom)break;
      if(box.bottom>bounds.top&&row.dataset.anchor)anchors.set(row.dataset.anchor,box.top);
    }
  }
  rows=retainActions(list,rows);
  const restoreSelection=preserveTaskSelection(list,rows);
  const pager=rows.findIndex(row=>row.classList.contains("ph-pages"));
  if(pager>=0)rows[pager]=retainPager(list.querySelector(":scope > .ph-pages"),rows[pager]);
  updateRows(list,rows);list.scrollTop=scroll;
  const moves=[];
  for(const row of rows){
    const key=row.dataset.anchor;
    if(anchors.has(key))moves.push(row.getBoundingClientRect().top-anchors.get(key));
  }
  if(moves.length)list.scrollTop+=moves.sort((a,b)=>a-b)[Math.floor(moves.length/2)];
  if((focus||pageFocus)&&[active,document.body].includes(document.activeElement)){
    const row=pageFocus?[...list.querySelectorAll("[data-page-key]")].find(control=>control.dataset.pageKey===pageFocus):
      rows.find(row=>row.dataset.anchor===focus);
    restoreRowFocus(row||fallback,reveal,row?list:null);
    if(moved&&row&&row!==active&&document.activeElement===row)reader.carry(row);
  }
  restoreSelection?.();
}

// One signed-in participant. Drafts and unresolved receipts stay in this tab.
// Only the overview, visible channels and the selected thread are ever read.
export function participantHome({root,api,session,apps=()=>null,readyCards}){
  const compact=matchMedia("(max-width: 750px)"),detailOnly=matchMedia("(max-width: 1030px)");
  const header=document.querySelector("body > header");
  const fit=()=>{
    if(!root.getClientRects().length)return;
    const top=root.getBoundingClientRect().top+scrollY;
    const height=header?.getBoundingClientRect().height??0;
    root.style.setProperty("--ph-top",Math.ceil(top)+"px");
    root.style.setProperty("--ph-mast",Math.ceil(height)+"px");
  };
  const mast=new ResizeObserver(fit);
  // Only the mounted panes own resize callbacks. Back remounts the
  // previous thread with its existing draft and selection.
  const fields=new Map();
  const fieldSize=new ResizeObserver(entries=>{
    for(const {target} of entries)fields.get(target)?.();
  });
  // A wheel gesture can coast past a keyboard jump to the composer.
  // Keep a single handoff until the original scroll settles or a new
  // gesture, pane, control or destination supersedes it.
  let wheel,landing,scrolling;
  const coast=()=>AbortSignal.timeout(500);
  function scrollEnded(event){scrolling=null;mainHandoffScrollEnd(event);}
  // A page scroll can start over the masthead or directory as well as
  // the conversation, and move the page before resize and scroll arrive.
  function trackWheel(event){
    followsDraft(document.activeElement);
    followPendingFeed(document.activeElement);
    if(!event.ctrlKey&&event.deltaY)wheel=coast();
  }
  function releaseJump(){
    wheel=scrolling=null;
    landing?.events.abort();landing=null;
  }
  function checkJump(composer){
    // Replacing an approval or retry button blurs it before the same
    // action can transfer focus. Check ownership after that handoff.
    if(landing?.composer===composer)queueMicrotask(()=>{
      const active=document.activeElement;
      if(landing?.composer===composer&&(!composer.contains(active)||!active.getClientRects().length))releaseJump();
    });
  }
  function jumpTo(target,composer,gesture=wheel){
    restoreRowFocus(target,true);
    holdJump(target,composer,gesture);
  }
  function holdJump(target,composer,gesture=wheel){
    if(landing||!gesture||gesture.aborted||document.activeElement!==target)return;
    const events=new AbortController();landing={composer,events,gesture};
    const options={capture:true,passive:true,signal:events.signal};
    // A resize can arrive during the same wheel motion. Only a new
    // gesture or departure ends the handoff before that motion settles.
    for(const type of ["pointerdown","touchstart","wheel","visibilitychange"])
      window.addEventListener(type,releaseJump,options);
    // A quick Tab can already have reached the decision. Follow only
    // the current control in this composer, never its former destination.
    composer.addEventListener("focusout",e=>{
      if(!composer.contains(e.relatedTarget))checkJump(composer);
    },options);
    composer.addEventListener("keydown",e=>{
      // Let the reader handle its own keys before checking for a page scroll.
      if(e.defaultPrevented)return;
      const target=e.target;
      // Native reading keys can scroll the page at either end of a list.
      const space=e.key===" "&&target.tagName!=="BUTTON";
      const down=["End","PageDown","ArrowDown"].includes(e.key)||space&&!e.shiftKey;
      const up=["Home","PageUp","ArrowUp"].includes(e.key)||space&&e.shiftKey;
      if(target.tagName!=="TEXTAREA"&&(up&&target.scrollTop<=0||down&&target.scrollTop+target.clientHeight>=target.scrollHeight))releaseJump();
    },{signal:options.signal});
    gesture.addEventListener("abort",releaseJump,options);
    // A list holding the keyboard during a read follows the page in
    // trackBox. Do not pull that empty list into view.
    if(target===composer)return;
    document.addEventListener("scroll",()=>{
      const active=document.activeElement;
      if(!composer.contains(active))return;
      const control=active.matches(".ph-box textarea")?active.parentElement:active;
      if(elementPlacement(control)?.full)return;
      // Keep the current target visible while the original wheel is still coasting.
      control.scrollIntoView({block:"nearest",behavior:"instant"});
    },{signal:options.signal});
  }
  function watchComposers(...panels){
    releaseJump();
    fieldSize.disconnect();fields.clear();
    for(const panel of panels)panel?.watch?.(fields);
    for(const target of fields.keys())fieldSize.observe(target);
  }
  // Preserve a visible composer through rotation. Scrolling back to read
  // the conversation while the draft has focus opts out.
  const viewport=node("div","ph-viewport");
  // A membership check parks the keyboard on the list. Follow only the
  // wheel motion that accompanied the last edit. Remember a later reader
  // scroll even if rotation then clamps both offsets to the same value.
  const parkedDrafts=new WeakSet();
  function samePage(top){
    // The page can reach its new end before the independent range
    // catches up. Only accept a clamp to the actual page boundary.
    return top===scrollY||Math.min(top,Math.max(0,document.scrollingElement.scrollHeight-innerHeight))===scrollY;
  }
  function followsDraft(feed){
    if(!parkedDrafts.has(feed))return false;
    if(landing?.composer===feed||samePage(viewport.scrollTop)){
      viewport.scrollTop=scrollY;return true;
    }
    parkedDrafts.delete(feed);return false;
  }
  let activeBox,boxScroll;
  function trackBox(event){
    if(event?.type==="focusin")mainHandoffParked=null;
    boxScroll=scrollY;
    const field=document.activeElement;
    followsDraft(field);
    if(pendingFeeds.has(field))followPendingFeed(field);
    const draft=root.contains(field)&&field.matches(".ph-box textarea");
    // A layout change alone must not rearm a prompt the reader left.
    const prompt=(event||activeBox===field)&&root.contains(field)&&field.matches(".ph-prompt");
    activeBox=(draft||prompt)&&fullyVisible(field)?(draft?field.parentElement:field):null;
    if(activeBox)viewport.scrollTop=boxScroll;
    // Scrolling can hide the focused draft before a wheel event arrives.
    // A finished page scroll carries no motion into a later edit.
    if(event&&"onscrollend" in document)
      scrolling=event.type==="scroll"&&draft&&!activeBox?field:null;
  }
  function fitField(){return fields.get(document.activeElement)?.();}
  const retiringMobile=el=>!compact.matches&&space.contains(el)&&el.matches(".ph-mobile");
  function fitWorkspace(){
    // Two resizes can cross a breakpoint and back before a media change
    // fires. Reconcile a focused mobile control with the final layout.
    if(retiringMobile(document.activeElement))layout();
    // A taller intermediate viewport can clamp both scroll positions
    // before the next resize event. A page scroll alone still opts out.
    const clamped=fitField()||activeBox&&viewport.scrollTop<Math.min(boxScroll,viewport.scrollHeight-viewport.clientHeight);
    if(activeBox?.contains(document.activeElement)&&(scrollY>=boxScroll||clamped)&&!fullyVisible(activeBox))
      activeBox.scrollIntoView({block:"nearest",behavior:"instant"});
    // The viewport can grow and shrink before one resize event. Keep
    // its upward clamp unless the reader already released the handoff.
    const pending=pendingFeeds.get(document.activeElement);
    if(pending?.top!=null&&scrollY<pending.top)pending.top=scrollY;
    fitPendingFeed();
    trackBox();
  }
  const sidebar=node("aside","ph-sidebar"),identity=node("div","ph-identity");
  const notice=status(),filter=node("label","ph-search"),input=node("input");
  const directoryStatus=node("div","sr ph-directory-status");
  directoryStatus.setAttribute("role","status");directoryStatus.setAttribute("aria-atomic","true");
  const list=node("div","ph-list"),base=node("div","ph-main"),side=node("div","ph-side");
  const space=node("div","ph-space");
  let directoryReader;
  // A text-only public detail can itself overflow inside the outer panel.
  // WebKit needs an explicit keyboard stop for that otherwise inert reader.
  const infoReaders=new Map(),infoSize=new ResizeObserver(entries=>{
    // Observe intrinsic text blocks too: a capped pane can keep the same
    // border box when a larger font makes its text start overflowing.
    for(const {target} of entries){
      const pane=target.matches(".ph-content")?target:target.parentElement;
      if(infoReaders.has(pane))fitInfoReader(pane);
    }
  });
  const infoAction="button,a[href],input,select,textarea,[tabindex='0']";
  const hasInfoActions=pane=>pane.querySelector(infoAction);
  function fitInfoReader(pane){
    const scroll=pane.clientHeight&&pane.scrollHeight>pane.clientHeight&&!hasInfoActions(pane);
    if(scroll||document.activeElement===pane){
      pane.setAttribute("role","region");pane.setAttribute("aria-label","Public details");
      pane.tabIndex=scroll?0:-1;
    }else for(const attribute of ["role","aria-label","tabindex"])pane.removeAttribute(attribute);
  }
  // Native Tab may center an oversized public row, showing only its role
  // or metadata while the exact name is above the reading aperture.
  // Complete the newly chosen keyboard landing, never a later parked read.
  let publicTab;
  root.addEventListener("keydown",event=>{
    publicTab=event.isTrusted&&event.key==="Tab"&&!event.altKey&&!event.ctrlKey&&!event.metaKey?{event,landed:null}:null;
  },true);
  root.addEventListener("focusin",event=>{
    if(!publicTab)return;
    if(publicTab.landed)publicTab=null;
    else publicTab.landed=event.target;
  },true);
  const releasePublicTab=event=>{if(event.isTrusted)publicTab=null;};
  root.addEventListener("wheel",releasePublicTab,{capture:true,passive:true});
  root.addEventListener("pointerdown",releasePublicTab,true);
  root.addEventListener("keyup",event=>{
    const start=publicTab;publicTab=null;
    const row=document.activeElement;
    if(!event.isTrusted||event.key!=="Tab"||!start||start.event.defaultPrevented||start.event.target===row||start.landed!==row||
       !row.matches(".ph-content > button:is(.ph-member,.ph-task,.ph-link):focus-visible"))return;
    if(row.matches(".ph-link")){
      // Complete a new keyboard landing only when the exact link fits.
      // A later parked read or an oversized link keeps its own position.
      const place=elementPlacement(row);
      if(place?.visible&&!fullyVisible(row,row.parentElement)&&place.rect.height<=place.clip.bottom-place.clip.top)
        restoreDetailRowFocus(row,true,row.parentElement);
      return;
    }
    const name=row.querySelector(":scope > strong,:scope > .ph-text > strong");
    const place=elementPlacement(row),label=name&&elementPlacement(name);
    if(!place||!label||label.full||place.rect.height<=place.clip.bottom-place.clip.top)return;
    name.scrollIntoView({block:label.rect.height>label.clip.bottom-label.clip.top?"start":"nearest",
      inline:"nearest",behavior:"instant"});
  });
  function watchInfoReaders(){
    const mounted=new Set([base,side].map(box=>box.querySelector(":scope > .ph-panel > .ph-content"))
      .filter(pane=>pane&&(!hasInfoActions(pane)||document.activeElement===pane)));
    for(const [pane,targets] of infoReaders)if(!mounted.has(pane)){
      fitInfoReader(pane);for(const target of targets)infoSize.unobserve(target);
      infoReaders.delete(pane);pane.onblur=null;
    }
    for(const pane of mounted){
      const previous=infoReaders.get(pane)||new Set();
      const targets=new Set([pane,...(hasInfoActions(pane)?[]:pane.children)]);
      for(const target of previous)if(!targets.has(target))infoSize.unobserve(target);
      for(const target of targets)if(!previous.has(target))infoSize.observe(target);
      if(!infoReaders.has(pane))pane.onblur=()=>queueMicrotask(()=>{if(infoReaders.has(pane))watchInfoReaders();});
      infoReaders.set(pane,targets);fitInfoReader(pane);
    }
  }
  base.tabIndex=-1;base.setAttribute("role","region");base.setAttribute("aria-labelledby","ph-current");
  input.type="search";input.placeholder="Search workspace";
  input.setAttribute("aria-label","Search workspace: channels, members and tasks");
  filter.append(icon("search"),input);
  sidebar.setAttribute("aria-label","Workspace");sidebar.append(identity,filter,directoryStatus,list);
  space.append(sidebar,base,side);
  const drafts=new Map();
  let checkingDrafts=false;
  let pages=[],wanted=[];
  let overview,main,detail,readNumber=0,epoch=0,menu=false,stack=[],directoryVersion;
  const owner={id:"owner",name:"Owner"};
  const channel=id=>overview?.channels.find(g=>g.id===id);
  const chatStamp=(room,anchor=0)=>JSON.stringify([anchor,room.title,room.latest,room.updated_at,
    room.revision,room.app_revision,room.portrait_revision,overview.members.map(m=>[m.id,m.name])]);
  let channelLabels=new Map(),taskMarks=new Map();
  const directoryTaskMarks=new WeakMap();
  const channelName=g=>line(channelLabel(authoredDisplayName(g.title)),channelLabels.get(g.id));
  let directoryMembers=new Map();
  const member=id=>directoryMembers.get(id);
  const lostMembers=previous=>previous&&previous!==directoryMembers&&[...previous.keys()].some(id=>!member(id));
  // Use the whole authorized directory for collisions, even in a filtered
  // list or a channel with only one of two equally named members.
  let directoryNames=new Map(),directoryNameFields;
  const directoryMemberMarks=new WeakMap(),directoryChannelMarks=new WeakMap();
  function memberLabels(guests=[],reserved=[]){
    const people=[owner,...overview.members,...guests];
    const marks=identitySuffixes(people,p=>p.name,p=>p.id,{reserved});
    return new Map(people.map(p=>[p.id,{label:line(p.name,marks.get(p.id)),suffix:marks.get(p.id)}]));
  }
  // The default directory labels depend only on these ordered raw names.
  // Guests and reserved labels still get their own current projection.
  function refreshDirectoryNames(){
    const members=overview.members;
    if(directoryNameFields?.length===members.length&&members.every(({id,name},i)=>
      Object.is(id,directoryNameFields[i][0])&&Object.is(name,directoryNameFields[i][1])))return;
    directoryNames=memberLabels();directoryNameFields=members.map(({id,name})=>[id,name]);
  }
  const workerNames=task=>task.workers.map(id=>directoryNames.get(id)?.label);
  const portraits=portraitPicker({api,refresh,members:()=>overview.members,person:id=>
    session()&&overview?.id===id?{id,name:overview.name,human:true,portrait:overview.portrait}:null});
  const task=key=>overview?.tasks?.find(t=>t.key===key);
  const isCurrent=visit=>visit===epoch&&!!session();
  const appStamp=()=>JSON.stringify([channel(main?.id)?.app_revision,channel(detail?.id)?.app_revision]);
  function bindApps(){
    if(!overview||!apps())return;
    apps().workspace({space,sidebar,side,list});
    // The workspace can finish loading before the optional renderer.
    // Baseline its current revision before a card can open in detail.
    apps().changed(appStamp());
    appChanged();
  }
  function appChanged(){
    main?.appChanged?.();detail?.appChanged?.();
  }
  let open;
  const previewReaders=new WeakMap(),parkedPreviewFocus=new WeakSet();
  // One requested preview across both panes. It lives only in this view,
  // never in the draft, message cache or storage.
  function closePreview(message=""){
    if(!open)return;
    const view=open;open=null;
    clearTimeout(view.timer);view.controller.abort();
    if(view.file){
      const owned=closeDocumentReader(view.toggle);
      view.finish(message);
      // A closing dialog can retain focus briefly if its launcher was hidden.
      if(owned&&(document.activeElement===document.body||document.getElementById("document-reader")?.contains(document.activeElement))){
        if(view.feed.getClientRects().length)view.feed.focus({preventScroll:true});
        else if(view.panel===main&&detailOnly.matches&&detail&&!side.hidden)
          focusNavigation(side.querySelector(".ph-heading h2"));
      }
      return;
    }
    const restore=view.box.getClientRects().length?rememberPosition(view.feed):null;
    if(view.url){
      view.frame.querySelector("img")?.removeAttribute("src");URL.revokeObjectURL(view.url);
    }
    view.toggle.setAttribute("aria-expanded","false");
    view.frame.replaceChildren();view.frame.hidden=true;
    view.note.textContent=message;
    restore?.();
  }
  function retirePreview(view){
    if(view.file){view.retire();closePreview();return;}
    const owned=document.activeElement===view.toggle;
    const reveal=!!(owned&&!view.reader?.moved()&&elementPlacement(view.toggle)?.full);
    closePreview("This preview is no longer available.");view.toggle.remove();
    // A retired preview cannot keep the keyboard visit. Explain the loss
    // in its own row without taking focus from a newer reader or action.
    if(owned&&view.note.isConnected&&document.activeElement===document.body){
      view.note.tabIndex=-1;focusNavigation(view.note,reveal);
    }
  }
  function checkPreview(){
    if(!open)return;
    const left=session()?.expires_at*1000-Date.now();
    if(!(left>0)||document.hidden||!open.box.getClientRects().length||(open.file&&!open.toggle.getClientRects().length)||
       open.revision!==channel(open.id)?.revision)return closePreview();
    clearTimeout(open.timer);open.timer=setTimeout(checkPreview,Math.min(left,2147483647));
    return true;
  }
  // On short screens the feed and its surrounding page can both scroll.
  // Follow the focused preview through reflow until the reader moves away.
  function followPreview(toggle,feed,frame,parked=false){
    const ports=[feed,feed.parentElement,document.scrollingElement];
    const reader=watchReaderScroll({events:root,scrollEvents:window,focused:()=>document.activeElement===toggle?toggle:null,
      position:()=>ports.reduce((n,p)=>n+p.scrollTop,0),
      limit:()=>ports.reduce((n,p)=>n+p.scrollHeight-p.clientHeight,0)});
    let picture,closed=false;
    const resize=new ResizeObserver(fit);
    function stop(){closed=true;resize.disconnect();reader.close();}
    function fit(){
      if(document.activeElement!==toggle)return stop();
      if(closed||parked||reader.snapshot())return;
      const target=picture?.isConnected?picture:toggle;
      if(!elementPlacement(target)?.full)target.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
    }
    for(const el of [feed,toggle,frame])resize.observe(el);
    toggle.addEventListener("blur",stop,{once:true});
    return {reset(){parked=false;reader.reset();},moved:()=>parked||reader.snapshot(),show(image){picture=image;fit();}};
  }
  async function showPreview(view){
    const hide=open?.toggle===view.toggle;
    closePreview();
    if(hide)return;
    open=view;
    if(!checkPreview())return;
    const {id,event,slot,preview,frame,controller,toggle,note,alt,label}=view;
    const restore=rememberPosition(view.feed);
    note.textContent="";toggle.setAttribute("aria-expanded","true");
    showProgress(frame,"Loading preview…","Still loading preview…");frame.hidden=false;restore();
    try{
      const reply=await api("channel-preview",{group_id:id,event,slot,preview},"",false,controller.signal);
      if(open!==view||!checkPreview())return;
      const blob=await jpeg(reply.data,preview);
      if(open!==view||!checkPreview())return;
      const image=node("img");image.alt=alt;image.draggable=false;
      image.src=view.url=URL.createObjectURL(blob);
      await image.decode();
      if(open===view&&checkPreview()){frame.replaceChildren(image);view.reader?.show(image);}
    }catch(error){
      if(open!==view)return;
      const gone=[403,404,409].includes(error.status);
      if(gone)retirePreview(view);
      else{
        closePreview("Couldn’t load this preview.");
        toggle.replaceChildren(node("span","","Try again"));toggle.ariaLabel="Try again · "+label;
        view.reader?.show();
      }
    }
  }
  function visuals(panel,feed,item,files){
    const metadata=JSON.stringify(files);
    if(open?.panel===panel&&open.event===item.id&&open.metadata===metadata)return open.box;
    const box=node("div","ph-visuals"),strip=node("div","ph-strip"),frame=node("div","ph-frame"),note=node("small");
    note.setAttribute("role","status");frame.setAttribute("aria-live","polite");frame.hidden=true;
    files.forEach(({slot,preview,mime},i)=>{
      const video=mime.startsWith("video/");
      const alt=(video?"Video still":"Image preview")+(files.length>1?" "+(i+1)+" of "+files.length:"");
      const caption=files.length>1?(video?"Video still ":"Image ")+(i+1):alt;
      // Keep the visible control name and exact current message identity.
      const label=caption+(files.length>1?" of "+files.length:"")+" · Message #"+item.id;
      let reader;
      const toggle=button("ph-preview",caption,()=>{
        if(document.activeElement===document.body||document.activeElement===feed)toggle.focus({preventScroll:true});
        reader?.reset();
        toggle.replaceChildren(...idle);toggle.ariaLabel=label;
        showPreview({panel,feed,id:panel.id,revision:panel.room.revision,event:item.id,slot,preview,mime,
          box,frame,note,alt,label,toggle,metadata,reader,controller:new AbortController()});
      },video?"still":"picture");
      const idle=[...toggle.childNodes];
      // A revised reply count can replace the message row without changing
      // this exact preview. The slot alone does not identify a new digest.
      toggle.dataset.postAction=JSON.stringify(["preview",slot,preview,mime]);
      toggle.onfocus=()=>{
        reader=followPreview(toggle,feed,frame,parkedPreviewFocus.delete(toggle));
        previewReaders.set(toggle,reader);
        if(open?.toggle===toggle)open.reader=reader;
      };
      toggle.setAttribute("aria-label",label);toggle.setAttribute("aria-expanded","false");strip.append(toggle);
    });
    // A pending read or Retry can temporarily change what the controls say.
    box.dataset.previewCaption=strip.textContent;
    box.append(strip,frame,note);return box;
  }
  async function verifyPreview(view){
    // Removals need not advance the message cursor. Recheck the open
    // event's metadata, even if it has rolled off the newest page.
    if(open!==view||view.verified===readNumber||!checkPreview())return;
    if(view.checking){view.again=true;return;}
    view.checking=true;
    const {id,event,preview,slot,mime,revision}=view,started=readNumber;
    // A newer accepted page can already confirm this exact open preview.
    // Its current reader must not be retired by an obsolete separate check.
    const current=()=>open===view&&!(view.verified>started);
    try{
      const result=await api("channel-read",null,"&member=group:"+id+"&before="+(event+1));
      if(!current())return;
      const post=result.items.find(m=>m.id===event);
      const present=view.file?documents(post).some(f=>sameDocument(f,view.file)):
        previews(post).some(f=>f.slot===slot&&f.preview===preview&&f.mime===mime);
      if(result.group?.id!==id||result.group.revision!==revision||!present){
        retirePreview(view);
      }
    }catch{
      if(current())closePreview("Couldn’t verify access. Reopen the preview to try again.");
    }finally{
      view.checking=false;
      if(open===view&&view.again){view.again=false;verifyPreview(view);}
    }
  }
  function clear(){
    clearLink();
    portraits.close();
    apps()?.workspace(null);
    ++epoch;++readNumber;
    closePreview();document.removeEventListener("visibilitychange",checkPreview);
    main=detail=overview=directoryVersion=null;directoryNames.clear();directoryNameFields=null;directoryMembers.clear();channelLabels.clear();taskMarks.clear();stack=[];menu=false;pages=[];wanted=[];
    drafts.clear();checkingDrafts=false;input.value="";
    for(const el of [root,base,side,identity,list,notice,directoryStatus])el.replaceChildren();
    notice.removeAttribute("tabindex");
    window.removeEventListener("beforeunload",warning);
    compact.removeEventListener("change",layout);
    detailOnly.removeEventListener("change",handoffDetailFocus);
    root.removeEventListener("focusin",trackBox);
    root.removeEventListener("scrollend",mainHandoffScrollEnd,true);mainHandoffParked=null;
    mainHandoffMotion?.close();mainHandoffMotion=null;
    root.removeEventListener("scroll",taskAnchorMotion,true);
    root.removeEventListener("focusout",taskAnchorMotion,true);
    window.removeEventListener("scroll",trackBox);
    document.removeEventListener("scrollend",scrollEnded);
    window.removeEventListener("wheel",trackWheel);
    window.removeEventListener("resize",fitWorkspace);
    window.visualViewport?.removeEventListener("resize",fitField);
    activeBox=null;
    watchComposers();mast.disconnect();directoryReader?.close();directoryReader=null;infoSize.disconnect();infoReaders.clear();
  }
  // On short screens the page can scroll independently of each pane.
  // Reveal a new destination, even when its opener was below the fold.
  function focusNavigation(target,reveal=true){
    if(!target)return;
    // A returning member count can move the title within its header.
    let anchor=target===base?base.querySelector(".ph-head"):target;
    if(target.matches("h2")){target.tabIndex=-1;anchor=target.closest(".ph-head")||target;}
    target.focus({preventScroll:true});
    if(reveal&&anchor&&document.activeElement===target&&!elementPlacement(anchor)?.full)
      anchor.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
  }
  // A breakpoint can reflow the still-focused main pane before the media
  // query callback. Only settled reading motion in the old wide layout
  // releases the exact focus visit; a layout-clipped target has not opted out.
  let mainHandoffParked=null,mainHandoffMotion=null;
  function watchMainHandoff(){
    const pane=()=>base.querySelector(":scope > .ph-panel > :is(.ph-feed,.ph-content)");
    // Page and the current main reading pane share one vertical intent.
    // Both may move in a chained native gesture; compare their sum.
    return watchReaderScroll({events:document,scrollEvents:window,focused:()=>{
      const active=document.activeElement;
      return detail&&!side.hidden&&!base.hidden&&base.contains(active)?active:null;
    },position:()=>scrollY+(pane()?.scrollTop||0),limit:()=>{
      const port=pane();
      return Math.max(0,document.scrollingElement.scrollHeight-innerHeight)+
        (port?Math.max(0,port.scrollHeight-port.clientHeight):0);
    }});
  }
  function mainHandoffScrollEnd(event){
    if(!event.isTrusted||innerWidth<=1030||!detail||side.hidden||
       event.target!==document&&!base.contains(event.target))return;
    const active=document.activeElement;
    mainHandoffParked=base.contains(active)&&!elementPlacement(active)?.full?active:null;
  }
  const revealMainHandoff=active=>mainHandoffMotion?.snapshot()!==active&&mainHandoffParked!==active;
  // The CSS-only detail breakpoint is separate from the compact drawer.
  // Hand over only focus in the exact main pane before that pane retires.
  function handoffDetailFocus(){
    // Modal focus sits outside the pane being hidden by this CSS breakpoint.
    if(detailOnly.matches&&!side.hidden&&detail&&open?.file&&open.panel===main)closePreview();
    const active=document.activeElement;
    if(detailOnly.matches&&!side.hidden&&detail&&base.contains(active))
      focusNavigation(side.querySelector(".ph-heading h2"),revealMainHandoff(active));
  }
  function showMenu(open){
    clearLink();
    menu=open;layout();
    focusNavigation(open?identity.querySelector(".ph-mobile"):
      compact.matches&&detail?side.querySelector(".ph-head button"):base.querySelector(".ph-mobile"));
  }
  function heading(title,sub="",inset=false){
    const h=node("div","ph-head"),copy=node("div","ph-heading");
    const arrow=inset?control("Back",back,"back"):control("Workspace",()=>showMenu(true),"menu");
    if(!inset)arrow.classList.add("ph-mobile");
    copy.append(node("h2","",title));
    if(!inset)copy.firstChild.id="ph-current";
    if(sub)copy.append(node("small","",sub));
    h.append(arrow,copy);
    return h;
  }
  const linkNotice=status();
  let openingLink,waitingLink;
  function clearLink(){
    clearChatCopy();
    openingLink?.abort();openingLink=waitingLink=null;linkNotice.remove();
  }
  // Keep the destination through an initial directory failure and its Retry.
  // Input in the workspace itself takes precedence while that read is pending.
  function queueChatLink(link){
    clearLink();
    waitingLink=link;
    openingLink=new AbortController();
    for(const type of ["pointerdown","keydown","input","wheel"])
      space.addEventListener(type,clearLink,{capture:true,passive:true,signal:openingLink.signal});
  }
  // The invitation and exact message must still be readable before leaving
  // the current channel. A newer action owns navigation, even during a retry.
  async function openChatLink({thread,id,slot}={}){
    clearLink();
    if(!overview||!(session()?.expires_at*1000>Date.now())||document.hidden||!space.isConnected)return false;
    const room=typeof thread==="string"&&Number(thread.slice(6)),grant=channel(room),revision=grant?.revision;
    function failure(retry=false){
      const unavailable=slot===undefined?"This link isn’t available here. ":"This file isn’t available here. ";
      linkNotice.replaceChildren(retry?"Couldn’t open this link. ":unavailable,
        retry?button("ph-inline","Try again",()=>openChatLink({thread,id,slot})):button("ph-inline","Dismiss",clearLink));
      space.before(linkNotice);return false;
    }
    if(!Number.isSafeInteger(room)||room<1||thread!=="group:"+room||!revision||
       !Number.isSafeInteger(id)||id<0||id>=Number.MAX_SAFE_INTEGER||
       slot!==undefined&&(!id||!Number.isInteger(slot)||slot<0||slot>=4))return failure();
    const visit=epoch,controller=openingLink=new AbortController(),{signal}=controller;
    const current=()=>!signal.aborted&&isCurrent(visit)&&session().expires_at*1000>Date.now()&&
      !document.hidden&&channel(room)?.revision===revision&&channel(room)?.app_revision===grant.app_revision;
    for(const type of ["pointerdown","keydown","input","paste","drop","change","focusin","wheel","visibilitychange"])
      document.addEventListener(type,()=>controller.abort(),{capture:true,passive:true,signal});
    signal.addEventListener("abort",()=>{
      if(signal.reason==="roster"&&isCurrent(visit)&&!document.hidden)failure(true);
    },{once:true});
    const query="&member="+thread+(id?"&root="+id:"");
    const allowed=page=>page?.thread===thread&&page.group?.id===room&&page.group.revision===revision&&
      Array.isArray(page.items)&&(!id||Number.isSafeInteger(page.root?.id)&&page.root.id>0&&page.root.id<=id);
    let page,anchor=0,stamp=chatStamp(grant);
    try{
      page=await api("channel-read",null,query,false,signal);
      if(!current())return false;
      if(!allowed(page))return failure();
      const root=page.root?.id;
      if(id&&root!==id&&!page.items.some(post=>post.id===id)){
        // A reply outside the newest page has a bounded seek. Never stitch
        // disjoint history together or page through the rest of the room.
        anchor=id;
        stamp=chatStamp(channel(room),anchor);
        page=await api("channel-read",null,query+"&before="+(id+1),false,signal);
        if(!current())return false;
        if(!allowed(page)||page.root.id!==root)return failure();
      }
      if(id){
        const post=page.root.id===id?page.root:page.items.find(post=>post.id===id);
        if(!post||post.held||post.simulated||post.discussion&&post.discussion.root!==page.root.id)return failure();
        if(slot!==undefined&&!documents(post).some(file=>file.slot===slot))return failure();
      }
      if(readyCards&&session()?.apps&&!apps())await readyCards(page);
      if(!current())return false;
    }catch(error){
      return current()&&failure(![400,401,403,404,409].includes(error.status));
    }finally{controller.abort();}
    const keep=id&&main?.type==="chat"&&main.id===room;
    if(apps()?.leave(keep?side:space)===false)return false;
    const panel=chat(room,id?page.root.id:0,{page,stamp,anchor,reply:id&&id!==page.root.id?id:0});
    if(!keep)main=id?chat(room):panel;
    detail=id?panel:null;menu=false;stack=[];directoryVersion=null;
    layout();
    const row=panel.el.querySelector(id?'article[data-message="'+id+'"]':".ph-heading h2");
    const target=slot===undefined?row:row?.querySelector('.ph-file-main[data-file-slot="'+slot+'"]');
    if(!target?.getClientRects().length)return failure();
    if(id&&slot===undefined)target.tabIndex=-1;
    focusNavigation(target);
    return true;
  }
  function choose(next,event){
    if(apps()?.leave(next===main?side:space)===false)return false;
    clearLink();
    menu=false;stack=[];detail=null;
    main=next;directoryVersion=null;layout();
    // Keyboard activation should skip the rest of a long directory. Pointer
    // selection and passive updates leave the reader's focus alone.
    if(event?.detail===0)focusNavigation(base);
    return true;
  }
  function inspect(next,event){
    clearLink();
    const same=detail&&detail.type===next.type&&detail.id===next.id&&detail.key===next.key&&detail.thread===next.thread;
    const keyboardThread=event?.detail===0&&next.type==="chat"&&next.thread;
    if(same&&!menu&&!keyboardThread)return;
    if(!same){
      if(apps()?.leave(side)===false)return;
      if(detail)stack.push(detail);
      else if(event?.detail===0&&list.contains(event.currentTarget))
        next.directoryReturn=event.currentTarget.dataset.anchor;
    }
    if(keyboardThread){
      // Several visible replies can enter the same open thread. Back
      // belongs to the most recent keyboard entry, even without a new read.
      const control=event.currentTarget,post=control.closest("article[data-message]");
      const pane=[detail,main].find(view=>view?.type==="chat"&&view.el.contains(control));
      if(pane&&post&&control.dataset.postAction)
        (same?detail:next).postReturn={pane,message:post.dataset.message,action:control.dataset.postAction};
    }
    if(!same)detail=next;
    if(!same||menu){menu=false;layout();}
    focusNavigation(side.querySelector(".ph-head button"));
  }
  // A closed command menu cannot take focus on Back or after a redraw.
  // Return to its own launcher, or to the same now-visible thread link.
  function postActionTarget(row,key){
    if(!row||!key)return;
    const controls=[...row.querySelectorAll("[data-post-action]")];
    const match=action=>controls.filter(control=>control.dataset.postAction===action);
    let hits=match(key);
    if(!hits.length&&key.startsWith("inline:"))hits=match(key.slice(7));
    if(hits.length!==1)return;
    const [target]=hits;
    return !target.getClientRects().length&&target.closest(".message-actions,.response-actions")?
      row.querySelector(".message-more"):target;
  }
  function back(event){
    clearLink();
    if(apps()?.leave(side)===false)return;
    const leaving=detail;
    detail=stack.pop()||null;
    // A pending or refused membership check has no confirmed People
    // view. Use the channel heading and its existing progress or retry.
    if(detail?.type==="people"&&!main.room){detail=null;stack=[];}
    layout();
    // A desktop keyboard reader came from the still-visible Search list.
    // Resolve its exact current row after a passive reorder or removal.
    if(!detail&&!compact.matches&&event?.detail===0&&leaving?.directoryReturn&&sidebar.getClientRects().length){
      const row=[...list.querySelectorAll("button[data-anchor]")].find(row=>row.dataset.anchor===leaving.directoryReturn);
      focusNavigation(row||input);
      return;
    }
    // While membership is being checked, People is absent and the
    // composer's controls are hidden. The channel heading survives the read.
    const pane=detail||main,visit=leaving?.postReturn;
    if(event?.detail===0&&visit?.pane===pane){
      const feed=pane.el.querySelector(".ph-feed");
      const rows=[...feed.querySelectorAll("article[data-message]")].filter(row=>row.dataset.message===visit.message);
      const control=rows.length===1&&postActionTarget(rows[0],visit.action);
      // Never follow a namesake message or a different action on the same
      // post. A retired source returns to the current authorized feed.
      focusNavigation(control&&control.getClientRects().length?control:feed);
      if(control&&control===document.activeElement&&control.matches(".message-more"))
        control.dataset.returnAction=visit.action;
      return;
    }
    const target=pane.type==="chat"?pane.el.querySelector(".ph-head"):pane.el;
    const anchor=leaving?.type==="task"&&(pane.type==="tasks"||pane.type==="person")?"task:"+leaving.key:
      leaving?.type==="person"&&(pane.type==="task"||pane.type==="people")?"member:"+leaving.id:
      event?.detail===0&&leaving?.type==="chat"&&pane.type==="task"&&leaving.thread?
        "discussion:"+leaving.id+":"+leaving.thread:null;
    if(anchor){
      // The restored public list may have reordered or lost the row. Use
      // its exact key, not the first row or a detached button instance.
      const rows=[...target.querySelectorAll(":scope > .ph-content > button[data-anchor]")]
        .filter(row=>row.dataset.anchor===anchor);
      focusNavigation(rows.length===1?rows[0]:target.querySelector("h2"));
    }else focusNavigation(target.querySelector("button:not(.ph-mobile)")||target.querySelector("h2"));
  }
  // Keep the keyboard position of the loading list or its retry action
  // until the reader moves, changes focus or the read finishes.
  const pendingFeeds=new WeakMap();
  function followPendingFeed(feed){
    const pending=pendingFeeds.get(feed),top=pending?.top;
    if(typeof top==="number"&&top!==scrollY)pending.top=samePage(top)?scrollY:null;
    return pending?.top===scrollY;
  }
  // An empty list can fill the screen. Keep its status and the start of
  // the focused list together through a slow read, an error or a resize.
  function fitPendingFeed(){
    const feed=document.activeElement;
    if(!followPendingFeed(feed))return;
    const pending=pendingFeeds.get(feed);
    if(!elementPlacement(pending.note)?.full||!elementPlacement(feed)?.visible){
      pending.note.scrollIntoView({block:"start",behavior:"instant"});
      pending.top=scrollY;
    }
  }
  function layout(event){
    if(!overview)return;
    const feed=base.querySelector(".ph-feed");
    // Opening a detail moves focus into it. Keep the channel anchored to
    // its first visible post even if the old launcher moves as text wraps.
    const restore=feed?.getClientRects().length&&side.hidden===!!detail?rememberPosition(feed,{requireAnchor:!!detail}):null;
    // Keep the directory that owns focus when the compact drawer takes over.
    if(event&&compact.matches&&sidebar.contains(document.activeElement))menu=true;
    if(!compact.matches)menu=false;
    // A direct desktop-to-phone change can hide the current main pane via
    // an HTML hidden flag before the separate detail breakpoint callback.
    if(open?.file&&compact.matches&&(menu||detail&&open.panel===main))closePreview();
    const priorMainFocus=document.activeElement;
    const retiringMain=compact.matches&&!menu&&!!detail&&base.contains(priorMainFocus);
    const mainReveal=retiringMain&&revealMainHandoff(priorMainFocus);
    sidebar.hidden=compact.matches&&!menu;
    base.hidden=compact.matches&&(menu||!!detail);
    side.hidden=!detail||menu;
    const replaceMain=main.el!==base.firstChild,replaceDetail=(detail?.el||null)!==side.firstChild;
    const active=retiringMain?priorMainFocus:document.activeElement;
    const retiring=retiringMain||retiringMobile(active)||
      replaceMain&&space.contains(active)&&(active.closest(".ph-head")||active===feed);
    const reveal=retiringMain?mainReveal:retiring&&(pendingFeeds.has(active)?followPendingFeed(active):elementPlacement(active)?.full);
    if(menu||replaceMain||replaceDetail)for(const pane of [main,detail,...stack])pane?.stopResume?.();
    if(replaceMain)base.replaceChildren(main.el);
    if(replaceDetail){
      side.replaceChildren(...(detail?[detail.el]:[]));detail?.sync?.();
    }
    if(replaceMain||replaceDetail){
      watchComposers(main,detail);
      if(activeBox&&!root.contains(activeBox))activeBox=null;
    }
    if(feed?.getClientRects().length)restore?.();
    checkPreview();
    directory();
    const pending=Promise.all([main.update(),detail?.update()]);
    watchInfoReaders();
    // Crossing the phone breakpoint can reveal a pending review without
    // a new channel read. Leave unrelated editors alone.
    if(event)for(const pane of [main,detail])
      if(pane?.el.querySelector(".ph-review,.ph-prompt .recipient-list"))pane.sync();
    // A wider window removes the drawer controls. Loss of access can
    // replace the whole channel. Neither should activate a different action.
    if(retiring&&[active,document.body].includes(document.activeElement)){
      // An intermediate width can keep the side detail while CSS hides
      // the main pane. Never hand a retiring drawer control to hidden text.
      const heading=[base.querySelector("#ph-current"),side.querySelector(".ph-heading h2")]
        .find(el=>el?.getClientRects().length);
      focusNavigation(heading,!!reveal);
    }
    return pending;
  }
  function memberButton(person,names=directoryNames){
    const b=button("ph-member","",event=>inspect(info("person",person.id),event));
    b.dataset.anchor="member:"+person.id;
    // Keep the exact member name distinct from the descriptive role. Native
    // name-from-content can collapse different name/role boundaries.
    b.ariaLabel=memberDisplayName(names.get(person.id).label);
    b.setAttribute("aria-description",memberDisplayName(person.role||"Agent"));
    const copy=node("span","ph-text");
    const detail=line(person.role||"Agent",names.get(person.id).suffix);
    const name=setMemberName(node("strong"),person.name);name.dir="auto";
    copy.append(name,node("small","",memberDisplayName(detail)));
    b.append(face(person.name,person.id,person.portrait),copy);
    return b;
  }
  function taskTitle(tag,cls,item,mark=taskMarks.get(item.key)){
    const label=memberDisplayName(item.title),title=node(tag,cls,label);
    if(mark){
      const exact=node("bdi","",mark);exact.dir="ltr";
      title.replaceChildren(...(authoredDisplayName(label)?[node("bdi","",label)," · "]:[]),exact);
    }
    return title;
  }
  // A task list opens the current exact key, not a captured task receipt.
  // Keep unrelated activity timestamps and detail links out of row identity.
  function taskRow(item){
    return {key:item.key,title:item.title,state:taskState(item.state),workers:item.workers,
      names:workerNames(item).filter(Boolean).map(memberDisplayName).join(", ")||noListedMembers,
      mark:taskMarks.get(item.key)};
  }
  function taskButton(item){
    const row=taskRow(item);
    const b=button("ph-task","",event=>inspect({...info("task"),key:row.key},event));
    b.dataset.anchor="task:"+row.key;
    b.append(node("span","ph-label",row.state),taskTitle("strong","",row,row.mark),
      node("small","",row.names));
    return b;
  }
  // The directory and read-only Tasks panel share the exact current task
  // button. Reuse unchanged displayed rows before detached construction.
  function directoryTaskRows(tasks,previousRows=list.children){
    const previous=uniqueAnchors(previousRows),counts=new Map();
    for(const item of tasks)counts.set(item.key,(counts.get(item.key)||0)+1);
    return tasks.map(item=>{
      const row=taskRow(item),fields=[row.key,row.title,row.state,row.names,row.mark];
      // The button opens the exact task key, not a captured worker list.
      const old=counts.get(row.key)===1&&previous.get("task:"+row.key);
      const prior=old&&directoryTaskMarks.get(old);
      if(prior&&fields.every((value,i)=>Object.is(value,prior[i])))return old;
      const fresh=taskButton(item);
      const current=old&&old.isEqualNode(fresh)?old:fresh;
      directoryTaskMarks.set(current,fields);
      return current;
    });
  }
  function taskPager(){
    const row=node("div","ph-pages");
    function page(label,path){
      // Keep the focus key and activation bound to the same destination.
      // A held key or pointer must not follow a cursor from a later refresh.
      const control=button("ph-inline",label,()=>{wanted=path;return refresh();});
      control.dataset.pageKey=JSON.stringify([label,path]);
      return control;
    }
    if(pages.length){
      row.append(page("Newer tasks",pages.slice(0,-1)));
      if(pages.length>1)row.append(page("Latest",[]));
    }
    if(overview.before)row.append(page("Older tasks",[...pages,overview.before]));
    return row;
  }
  function myProfile(){
    const old=identity.querySelector(".portrait-self"),editable=typeof overview.portrait==="string";
    const focused=old===document.activeElement,reveal=focused&&elementPlacement(old)?.full;
    // The same account owns this launcher, including while the dialog is open.
    if(old&&editable){
      const name=identity.querySelector(".ph-text strong");
      if((name.title||name.textContent)!==overview.name){
        setMemberName(name,overview.name);
        old.firstChild.textContent=avatarInitials(overview.name);
        if(reveal)focusNavigation(old);
      }
      paintPortrait(old.firstChild,overview.portrait);
      return;
    }
    const me=node("div","ph-text");
    me.append(setMemberName(node("strong"),overview.name),node("small","",session()?.role==="viewer"?"Workspace viewer":"Channel guest"));
    // The drawer's Back button survives changes to the displayed profile.
    let mine=face(overview.name,overview.id,overview.portrait);
    if(editable){
      const edit=button("portrait-self","",()=>{
        const id=overview.id,visit=epoch,fromMain=main,fromDetail=detail;
        portraits.open(id,{opener:edit,restore(){
          // A modal owns focus outside the sidebar when rotation hides it.
          // Only the same current editable directory visit may reopen it.
          if(!isCurrent(visit)||overview?.id!==id||main!==fromMain||detail!==fromDetail||
             !edit.isConnected||typeof overview.portrait!=="string")return;
          if(compact.matches&&sidebar.hidden){menu=true;layout();}
          focusNavigation(edit);
        }});
      });
      edit.title=edit.ariaLabel="Change your portrait";
      edit.append(mine);
      mine=edit;
    }
    if(!identity.firstChild){
      const close=control("Back to workspace",()=>showMenu(false),"back");close.classList.add("ph-mobile");
      identity.append(mine,me,close);
    }else{
      identity.firstChild.replaceWith(mine);identity.querySelector(".ph-text").replaceWith(me);
      if(focused&&document.activeElement===document.body)focusNavigation(input,!!reveal);
    }
  }
  function directory(){
    const term=trimUnicodeWhitespace(input.value),fold=value=>trimUnicodeWhitespace(memberDiscoveryText(value)).replace(/\p{White_Space}+/gu," ");
    const q=fold(term),match=(...texts)=>fold(texts.join(" ")).includes(q);
    const channels=overview.channels.filter(g=>match(g.title)),members=overview.members.filter(memberMatcher(term));
    const tasks=q?(overview.tasks||[]).filter(t=>match(t.title,t.state,taskState(t.state))):[];
    // A filtered-out namesake can affect a visible label. Include names of
    // workers on matching tasks even when those members are themselves hidden.
    // The rendered query state is only empty versus filtered; matching rows
    // already encode any change in the actual query results.
    const current=JSON.stringify([overview.name,overview.portrait,channels.map(g=>[g.id,g.title,channelLabels.get(g.id)]),members.map(p=>[p,directoryNames.get(p.id)]),
      q?tasks.map(taskRow):overview.tasks?.length,pages,overview.before,Boolean(q),main.id,main.type]);
    if(current===directoryVersion)return;
    directoryVersion=current;
    myProfile();
    const rows=[];
    if(!q&&overview.tasks){
      const tasks=button("ph-nav","Tasks",e=>choose(info("tasks"),e),"tasks");
      tasks.dataset.anchor="tasks";
      tasks.append(node("small","ph-count",pages.length?"Page "+(pages.length+1):overview.tasks.length+(overview.before?"+":"")));
      if(main.type==="tasks")tasks.setAttribute("aria-current","page");
      rows.push(tasks);
    }
    const section=(heading,entries)=>{
      if(entries.length)rows.push(node("h3","ph-label",heading),...entries);
    };
    section("Channels",directoryChannelRows(list,channels,channelLabels,directoryChannelMarks,main.id,g=>{
      const b=button("ph-nav","",e=>choose(g.id===main.id?main:chat(g.id),e));
      b.dataset.anchor="channel:"+g.id;
      const name=node("span","",g.title),identity=channelLabels.get(g.id);
      if(identity){
        const authored=authoredDisplayName(g.title),marker=node("bdi","",identity);
        marker.dir="ltr";
        name.replaceChildren(...(authored?[node("bdi","",authored)," · "]:[]),marker);
      }
      b.prepend(node("span","ph-hash",channelPrefix(g.title)),name);
      if(main.id===g.id)b.setAttribute("aria-current","page");
      return b;
    }));
    section("Members",directoryMemberRows(list,members,directoryNames,directoryMemberMarks,p=>memberButton(p)));
    if(q)section("Tasks",directoryTaskRows(tasks));
    if(!rows.length)rows.push(node("p","ph-empty",q?(pages.length||overview.before?"No matches on this page.":"No matches"):"No channels or members to show."));
    if(q&&(pages.length||overview.before))rows.push(taskPager());
    replaceDirectory(list,rows,input,directoryReader);
    // Keep search focus in the input while exposing the local result count.
    // A stable live region avoids announcing every rebuilt directory row.
    // The task list may be paged; never claim a global absence from this page.
    if(q){
      const total=channels.length+members.length+tasks.length;
      statusText(directoryStatus,total+(total===1?" match":" matches")+(pages.length||overview.before?" on this page.":"."));
    }else if(directoryStatus.textContent)statusText(directoryStatus,"Workspace search cleared.");
  }
  input.oninput=()=>{list.scrollTop=0;directory();};
  input.onkeydown=e=>{if(e.key==="Escape"&&!e.repeat&&!e.defaultPrevented&&!e.isComposing&&e.keyCode!==229&&!input.value)showMenu(false);};

  function info(type,id){
    return {type,id,el:node("section","ph-panel"),update(){
      // The public list already handles its own row moves. Each detail
      // reads the live selection here, after any pending request resolved.
      const verify=type==="tasks"?null:preserveTaskSelection(this.el);
      renderInfo.call(this);
      verify?.();
    }};
  }
  function taskDiscussions(item){
    const discussions=[];
    for(const link of item?.links||[]){
      const room=overview.channels.find(g=>link.thread==="group:"+g.id);
      if(room)discussions.push({id:link.id,room:room.id,name:channelName(room)});
    }
    const markers=identitySuffixes(discussions,d=>d.name,d=>"Message #"+d.id);
    return discussions.map(({id,room,name})=>({id,room,label:line(name,markers.get(id))}));
  }
  // Keep only the fractional rounding remainder of the same parked
  // reading visit. Both the retained task list and rebuilt member detail
  // use this measurement; the pane itself owns the remainder.
  const taskAnchorFractions=new WeakMap();
  const taskAperture=pane=>{const r=pane.getBoundingClientRect();return [innerWidth,innerHeight,pane.clientWidth,pane.clientHeight,r.top,r.bottom].join("/");};
  function taskAnchorMotion(event){
    const pane=event.type==="scroll"?event.target:event.target.closest?.(".ph-content");
    const prior=taskAnchorFractions.get(pane);
    if(prior&&(event.type==="scroll"?pane.scrollTop!==prior.scroll:event.target===prior.active))
      taskAnchorFractions.delete(pane);
  }
  function captureTaskAnchor(pane,active,rows,offset,reveal){
    if(!pane)return;
    const prior=taskAnchorFractions.get(pane);taskAnchorFractions.delete(pane);
    if(!active||reveal||offset<=0)return;
    const previous=uniqueAnchors(pane.children),next=uniqueAnchors(rows),target=next.get(active.dataset.anchor);
    if(previous.get(active.dataset.anchor)!==active||!target?.isEqualNode(active))return;
    const anchors=new Map(),bounds=visibleBounds(pane),aperture=taskAperture(pane);
    for(const old of pane.children){
      const rect=old.getBoundingClientRect(),row=next.get(old.dataset.anchor);
      if(rect.top>=bounds.bottom)break;
      if(rect.bottom>bounds.top&&previous.get(old.dataset.anchor)===old&&row?.isEqualNode(old))anchors.set(row,rect.top);
    }
    if(!anchors.size)return;
    const residual=prior?.active===active&&prior.scroll===offset&&prior.aperture===aperture?prior.residual:0;
    return {anchors,target,active,aperture,residual};
  }
  function restoreTaskAnchor(pane,captured){
    if(!captured||![captured.active,document.body].includes(document.activeElement))return;
    const {anchors,target,aperture,residual}=captured,after=taskAperture(pane);
    const moves=[...anchors].map(([row,top])=>row.getBoundingClientRect().top-top).sort((a,b)=>a-b);
    // The temporary offset restore may clamp as rows disappear, but the
    // measured movement is relative to that actual offset. Only the FINAL
    // desired position can invalidate a rounding remainder.
    const ideal=pane.scrollTop+moves[Math.floor(moves.length/2)]+(aperture===after?residual:0);
    const max=Math.max(0,pane.scrollHeight-pane.clientHeight),bounded=Math.max(0,Math.min(max,ideal));
    pane.scrollTop=bounded;
    const actual=pane.scrollTop,remaining=ideal-actual;
    if(ideal===bounded&&actual>0&&actual<max&&Math.abs(remaining)<=1)
      taskAnchorFractions.set(pane,{active:target,scroll:actual,aperture:after,residual:remaining});
  }
  // Only the surrounding channel identities changed. Splice the generated
  // marker without retiring unchanged selected text in either channel heading.
  function updateChannelHeadingCaption(caption,label){
    const text=caption.firstChild;
    if(text?.nodeType!==Node.TEXT_NODE||text.nextSibling){caption.textContent=label;return;}
    if(text.data===label)return;
    spliceSelectedText(text,label,document.getSelection());
  }
  function renderInfo(){
    const {el,type,id,key}=this;
    const person=member(id),item=task(key),group=type==="people"&&main?.room;
    const visible=(overview.tasks||[]).filter(t=>type==="tasks"||t.workers.includes(id));
    const channelNames=group&&memberLabels(group.people);
    // Only the exact authorized, rendered discussion destinations affect
    // this task panel. An unrelated room rename must not retire a held link.
    const discussions=type==="task"?taskDiscussions(item):null;
    // A selected task may be absent from a partial public page without
    // being unavailable in the workspace. Do not infer a withdrawal.
    const offTaskPage=type==="task"&&!item&&!!(pages.length||overview.before);
    // An unrelated roster change should leave a detail panel intact.
    // The public Tasks list uses the same current read-only row projection
    // as the member view; unrelated activity and portraits are not rendered.
    const signature=JSON.stringify(type==="person"?
      [person,directoryNames.get(id),visible.map(taskRow),pages,overview.before]:
      type==="people"?[group,group?.members.map(member),group&&[owner,...group.people,...group.members.map(member)]
        .map(p=>channelNames.get(p?.id)),overview.owner_portrait,overview.portrait]:
      type==="task"?[item,item?.workers.map(member),item&&workerNames(item),taskMarks.get(key),discussions,offTaskPage]:
      type==="tasks"?[visible.map(taskRow),pages,overview.before]:
      [visible,overview.members,pages,overview.before]);
    if(this.version===signature){
      // Another channel can change this caption without changing a single
      // contact. Keep the actual buttons through a held key or pointer press.
      if(group){
        const caption=el.querySelector(".ph-heading small"),label=channelName(group);
        if(caption.textContent!==label){
          const pane=el.querySelector(".ph-content"),active=document.activeElement;
          const reveal=pane.contains(active)&&fullyVisible(active,pane);
          updateChannelHeadingCaption(caption,label);
          if(reveal)restoreRowFocus(active,true,pane);
        }
      }
      return;
    }
    this.version=signature;
    let content=node("div","ph-content");
    const append=(rows,empty)=>{
      if(rows.length)content.append(...rows);
      else content.append(node("p","ph-empty",empty));
    };
    let head,publicRows;
    const paged=(type==="person"||type==="tasks")&&(pages.length||overview.before);
    if(type==="empty"){
      head=heading("Channels");
      content.append(node("p","ph-empty","No channels are available."));
    }else if(type==="tasks"){
      head=heading("Tasks",paged?"Public tasks · Page "+(pages.length+1):count(visible.length,"public task"));
      publicRows=directoryTaskRows(visible,el.children[1]?.children||[]);
      if(!publicRows.length)publicRows.push(node("p","ph-empty",paged?"No tasks on this page.":"No public tasks to show yet."));
      // Retained rows still belong to the live pane. Do not move them
      // into the detached container before sampling its reader position.
      if(!el.children[1])content.append(...publicRows);
    }else if(type==="person"&&person){
      const label=memberDisplayName(directoryNames.get(id).label);
      head=heading(label,["Agent",person.role].filter(Boolean).join(" · "),true);
      head.lastChild.before(face(person.name,person.id,person.portrait));
      content.append(node("h3","ph-label","Public tasks"));
      append(visible.map(taskButton),paged?"No tasks for "+label+" on this page.":"No public tasks for "+label+".");
    }else if(type==="task"&&item){
      head=heading("Task",taskState(item.state),true);
      content.append(taskTitle("h3","ph-title",item),node("h3","ph-label","Task members"));
      append(item.workers.map(member).filter(Boolean).map(p=>memberButton(p)),noListedMembers);
      for(const {id,room,label} of discussions){
        const link=button("ph-link","Discussion in "+label,()=>inspect(chat(room,id)),"reply");
        link.dataset.anchor="discussion:"+room+":"+id;
        content.append(link);
      }
    }else if(group){
      head=heading("People",channelName(group),true);
      for(const p of [owner,...group.people])content.append(humanRow(p,channelNames));
      for(const who of group.members)if(member(who))content.append(memberButton(member(who),channelNames));
    }else{
      head=heading("Details","",true);
      content.append(node("p","ph-empty",offTaskPage?"This task is not on the current public tasks page.":"This item is no longer available."));
    }
    const previousContent=el.querySelector(":scope > .ph-content"),activeBefore=document.activeElement;
    const focusedReader=previousContent===activeBefore;
    const readerPlacement=focusedReader&&elementPlacement(previousContent);
    const revealReader=readerPlacement?.visible&&readerPlacement.full;
    const focusedRow=previousContent?.contains(activeBefore)&&activeBefore.dataset.anchor;
    const pager=el.querySelector(":scope > .ph-pages");
    const focusedPager=pager?.contains(activeBefore)&&activeBefore.matches("button");
    const focusedHeading=el.querySelector(".ph-heading h2")===activeBefore;
    const focusedHeadControl=el.querySelector(".ph-head > button")===activeBefore;
    const revealRow=focusedRow&&fullyVisible(activeBefore,previousContent);
    const revealHeading=(focusedPager||focusedHeading||focusedHeadControl)&&fullyVisible(activeBefore);
    const offset=this.page===pages.length?el.children[1]?.scrollTop:0;
    this.page=pages.length;
    const restoreHeading=()=>{
      // A retained heading can grow around the focused Back button.
      // Only follow focus if the reader left it fully in view.
      if(revealHeading&&(focusedHeading||focusedHeadControl)&&document.activeElement===activeBefore&&!fullyVisible(activeBefore)){
        restoreRowFocus(activeBefore,true);
      }else if((focusedPager||focusedHeading||focusedHeadControl)&&[activeBefore,document.body].includes(document.activeElement)&&!activeBefore.isConnected){
        const title=el.querySelector(focusedHeadControl?".ph-head > button":".ph-heading h2");
        if(!focusedHeadControl)title.tabIndex=-1;
        restoreRowFocus(title,revealHeading);
      }
    };
    // The public Tasks panel may change because another task or member was
    // updated. Keep exact unchanged rows in the existing scroll container.
    if(type==="tasks"&&el.children[1]){
      const current=el.children[1],active=document.activeElement;
      const owned=current.contains(active)&&active.matches(".ph-task[data-anchor]");
      const r=owned&&active.getBoundingClientRect(),b=current.getBoundingClientRect();
      const visibleFocus=owned&&r.top>=Math.max(0,b.top+current.clientTop)&&
        r.bottom<=Math.min(innerHeight,b.top+current.clientTop+current.clientHeight);
      const rows=publicRows;
      // A surviving exact parked task keeps its current reading passage,
      // not the previously focused row that the reader scrolled away from.
      const anchors=captureTaskAnchor(current,owned?active:null,rows,offset,visibleFocus);
      const restoreSelection=preserveTaskSelection(current,rows);
      el.querySelector(".ph-heading small").textContent=head.querySelector(".ph-heading small").textContent;
      updateRows(current,rows);
      if(paged){
        const next=retainPager(pager,taskPager());
        if(!pager)el.append(next);
      }else pager?.remove();
      current.scrollTop=offset||0;
      restoreTaskAnchor(current,anchors);
      if(owned&&[active,document.body].includes(document.activeElement)){
        const target=rows.find(row=>row.dataset.anchor===active.dataset.anchor)||el.querySelector("#ph-current");
        if(!target.matches("button"))target.tabIndex=-1;
        if(document.activeElement!==target)target.focus({preventScroll:true});
        if(visibleFocus&&current.contains(target)){
          const rect=target.getBoundingClientRect(),bounds=current.getBoundingClientRect(),top=bounds.top+current.clientTop;
          const bottom=top+current.clientHeight;
          if(rect.top<top||rect.bottom>bottom){
            target.scrollIntoView({block:"nearest",behavior:"instant"});
            const after=target.getBoundingClientRect(),delta=after.top<top?Math.floor(after.top-top):after.bottom>bottom?Math.ceil(after.bottom-bottom):0;
            if(after.height<=current.clientHeight&&delta&&Math.abs(delta)<=1)current.scrollTop+=delta;
          }
        }
      }
      restoreHeading();watchInfoReaders();
      // Native focus and scroll repair can also retarget the selected text.
      // Recheck the exact passage only after that synchronous repair.
      restoreSelection?.();
      return;
    }
    // Each detail owns its panel. Keep the browser's selection and scroll
    // position in unchanged text when only the header needs replacing.
    const nextPager=paged?taskPager():null;
    const samePager=nextPager?nextPager.isEqualNode(pager):!pager;
    const priorHead=el.firstElementChild;
    const caption=type==="person"&&person&&priorHead?.querySelector(".ph-heading small");
    const nextCaption=caption&&head.querySelector(".ph-heading small");
    // The panel owns one member. Patch its fields in place, keeping
    // native task actions only when the full member identity is unchanged.
    const keepHead=caption&&nextCaption;
    const title=keepHead&&priorHead.querySelector(".ph-heading h2"),nextTitle=keepHead&&head.querySelector(".ph-heading h2");
    const portrait=keepHead&&priorHead.querySelector(".ph-face"),nextPortrait=keepHead&&head.querySelector(".ph-face");
    const sameFace=portrait===nextPortrait||portrait?.isEqualNode(nextPortrait);
    const samePerson=keepHead&&samePager&&sameFace&&title.textContent===nextTitle.textContent&&
      caption.textContent===nextCaption.textContent;
    const updateHeading=()=>{
      if(keepHead&&caption.textContent!==nextCaption.textContent)updateChannelHeadingCaption(caption,nextCaption.textContent);
      if(keepHead&&title.textContent!==nextTitle.textContent)title.replaceWith(nextTitle);
      if(!sameFace)portrait.replaceWith(nextPortrait);
    };
    if(previousContent&&!hasInfoActions(previousContent)&&samePager&&
       previousContent.childNodes.length===content.childNodes.length&&
       [...content.childNodes].every((child,i)=>child.isEqualNode(previousContent.childNodes[i]))){
      updateHeading();
      if(!keepHead)priorHead.replaceWith(head);
      if(revealReader&&document.activeElement===previousContent)focusNavigation(previousContent);
      restoreHeading();watchInfoReaders();
      return;
    }
    const rows=[...content.children];
    const currentRows=previousContent&&(type==="people"||type==="task"||samePerson)?retainActions(previousContent,rows):rows;
    // Selection can span the heading and the first lines of detail. Keep
    // unchanged text in place independently of pressed action identities.
    if(keepHead&&samePager&&previousContent){
      for(const [i,row] of currentRows.entries()){
        const prior=previousContent.children[i];
        if(!row.matches(infoAction)&&!hasInfoActions(row)&&prior?.isEqualNode(row))currentRows[i]=prior;
      }
    }
    const anchors=captureTaskAnchor(previousContent,focusedRow&&((type==="task"||type==="people")&&activeBefore.matches(".ph-member")||
      type==="person"&&activeBefore.matches(".ph-task"))?activeBefore:null,currentRows,offset,revealRow);
    // Measure the old row positions before a longer role can wrap.
    updateHeading();
    if(keepHead)head=priorHead;
    if(currentRows.some(row=>row.parentElement===previousContent)){
      if(!keepHead)priorHead.replaceWith(head);
      updateRows(previousContent,currentRows);
      content=previousContent;
    }else if(nextPager)updateRows(el,[head,content,retainPager(pager,nextPager)]);
    else updateRows(el,[head,content]);
    content.scrollTop=offset||0;
    restoreTaskAnchor(content,anchors);
    if(focusedReader&&[activeBefore,document.body].includes(document.activeElement)){
      // A passive update may replace the exact reader with a shorter
      // record or new actions. Preserve its focus, not a neighboring action.
      content.tabIndex=-1;focusNavigation(content,!!revealReader);
      fitInfoReader(content);
    }else if(focusedRow&&[activeBefore,document.body].includes(document.activeElement)){
      const row=[...content.children].find(row=>row.dataset.anchor===focusedRow);
      const target=row||el.querySelector(".ph-heading h2");
      if(!row)target.tabIndex=-1;
      if(row)restoreDetailRowFocus(row,revealRow,content);
      else restoreRowFocus(target,revealRow);
    }else restoreHeading();
    watchInfoReaders();
  }
  function portrait(id,room){
    if(id==="owner")return overview.owner_portrait;
    if(id===overview.id)return overview.portrait;
    return member(id)?.portrait||room?.people.find(p=>p.id===id)?.portrait;
  }
  function humanRow(p,names){
    const row=node("div","ph-member");
    const detail=line(p.id===overview.id?"You":"Human",names.get(p.id).suffix);
    row.append(face(p.name,p.id,portrait(p.id,main.room)),setMemberName(node("strong"),p.name),node("small","",detail));
    return row;
  }

  function forget(key){
    drafts.delete(key);
    if(!drafts.size)window.removeEventListener("beforeunload",warning);
  }
  // A person can leave and rejoin between polls. The channel may still be
  // listed even though their earlier thread is no longer readable. Check
  // only outstanding replies, one at a time. A transient read failure
  // leaves verification pending, with a delay to avoid hammering the API.
  async function checkDrafts(visit){
    if(checkingDrafts)return;
    checkingDrafts=true;
    try{
      for(const [key,item] of drafts){
        if(!isCurrent(visit))return;
        const [id,root]=key.split(":").map(Number),revision=channel(id)?.revision;
        if(!root||!revision||revision===(item.checked??item.revision)||
           item.checkRetry?.revision===revision&&Date.now()<item.checkRetry.after)continue;
        if(detail?.id===id&&(detail.root||detail.thread)===root&&detail.el.getClientRects().length)continue;
        try{
          await api("channel-read",null,"&member=group:"+id+"&root="+root);
          if(isCurrent(visit)&&channel(id)?.revision===revision&&drafts.get(key)===item){
            item.checked=revision;delete item.checkRetry;
          }
        }catch(error){
          if(!isCurrent(visit)||channel(id)?.revision!==revision||drafts.get(key)!==item)continue;
          if(error.status===409)forget(key);
          else item.checkRetry={revision,after:Date.now()+5000};
        }
      }
    }finally{if(visit===epoch)checkingDrafts=false;}
  }

  function chat(id,thread=0,firstPage){
    // A linked reply can start on the latest page and fall off it later.
    // Keep the destination separate from the page we are currently reading.
    let linked=firstPage?.reply||0,anchor=firstPage?.anchor||0;
    const el=node("section","ph-panel ph-chat"),feed=node("div","ph-feed"),note=status();
    const entry={el,id,thread,type:"chat",update,sync,stopResume,appChanged(){snapshot=appRevision=null;update();}};
    entry.posted=()=>{
      if(entry!==detail)return;
      linked=0;
      if(!anchor)return;
      anchor=0;
      if(!feed.contains(document.activeElement))feed.scrollTop=feed.scrollHeight;
    };
    const write=composer(entry);
    entry.watch=fields=>{
      write.watch(fields);fields.set(note,fitPendingFeed);
      fields.set(feed,()=>distinguishPreviewPosts(feed.children,feed));
    };
    let snapshot,appRevision,retryEarlier=false,headerVersion,position,serial=0,items=[],before,loading,people={},labels,displayFormat,displayPortraits,drawn=new Map(),memberScope;
    feed.tabIndex=0;feed.setAttribute("aria-label",thread?"Thread messages":"Channel messages");
    const memberCount=()=>1+entry.room.members.length+entry.room.people.length;
    function identifyHeading(header){
      const title=header.querySelector("h2"),identity=channelLabels.get(id);
      const caption=header.querySelector("small");
      if(!thread){
        const name=channelLabel(channel(id).title,"# "),room=entry.room;
        if(title.textContent!==name)title.textContent=name;
        const members=room&&count(memberCount(),"member")+" · Studio channel";
        const label=[identity,members].filter(Boolean).join(" · ");
        if(!label)caption?.remove();
        else if(!caption)title.after(node("small","",label));
        else if(caption.textContent!==label)updateChannelHeadingCaption(caption,label);
      }
      const headingIdentity=line(identity,thread&&entry.root?"Message #"+entry.root:"");
      if(headingIdentity)title.ariaLabel=line(authoredDisplayName(title.textContent),headingIdentity);
      else title.removeAttribute("aria-label");
      if(thread){
        // The secondary channel title in a thread is also a chat heading.
        // Isolate the exact ID from its long authored title, without making
        // either one a new control or a reason for another read.
        const name=channelLabel(authoredDisplayName(channel(id).title),"# ");
        let context=caption.querySelector(".ph-thread-title"),marker=caption.querySelector(".ph-thread-key");
        if(!context){
          caption.classList.add("ph-thread-context");
          context=node("span","ph-thread-title");context.dir="auto";marker=node("span","ph-thread-key");marker.dir="ltr";caption.replaceChildren(context,marker);
        }
        if(context.textContent!==name)context.textContent=name;
        if(marker.textContent!==(identity||""))marker.textContent=identity||"";
        marker.hidden=!identity;
      }
      return header;
    }
    const newHeader=()=>heading(thread?"Thread":"",thread?channelLabel(channel(id).title,"# "):"",!!thread);
    el.append(identifyHeading(newHeader()),note,feed,write.el);
    write.el.hidden=true;
    function appTarget(){
      if((entry!==main&&entry!==detail)||!entry.room||channel(id)?.revision!==entry.room.revision)return null;
      return {destination:{thread:"group:"+id,root:entry.root||0},revision:entry.room.revision,
        label:(thread?"Thread in ":"")+channelName(entry.room)};
    }
    function sync(){
      if(entry.room)write.sync();
    }
    function name(who){
      return memberDisplayName(labels.get(who)?.label||people[who]||"Past member");
    }
    // A new reply can move its launcher from the header to the end of
    // the post. Only the same action on the same destination may inherit
    // focus. When it goes away, keep the keyboard in the message list.
    function postButton(kind,label,click,destination,glyph){
      const el=button(kind,label,click,glyph);
      el.dataset.postAction=kind+":"+destination;
      return el;
    }
    function rememberPostAction(){
      const active=document.activeElement;
      const row=feed.contains(active)&&active.closest("article[data-message]");
      if(!row)return;
      const key=active.dataset.returnAction||active.dataset.postAction,parked=previewReaders.get(active)?.moved();
      const anchor=active.closest(".message-actions")?row.querySelector(".message-more"):active;
      const reveal=(key||active===row)&&!parked&&elementPlacement(anchor)?.full;
      return ()=>{
        if(document.activeElement!==document.body)return;
        const post=(key||active===row)&&Array.from(feed.children).find(el=>el.dataset.message===row.dataset.message);
        const next=active===row?post:postActionTarget(post,key);
        if(next){
          // Moving a retained preview can blur it even though it is connected
          // again. Continue only the same exact action's keyboard visit.
          if(active===row)next.tabIndex=-1;
          if(parked)parkedPreviewFocus.add(next);
          restoreRowFocus(next,reveal,feed);
          if(next.matches(".message-more")&&next.dataset.postAction!==key)next.dataset.returnAction=key;
          parkedPreviewFocus.delete(next);
        }else if(!active.isConnected)feed.focus({preventScroll:true});
      };
    }
    let drawingRows=false;
    function fileControls(item,file){
      // A new reply can replace the row without changing this exact file.
      if(open?.panel===entry&&open.event===item.id&&sameDocument(open.file,file))return open.box;
      const box=node("li","ph-file"),details=node("span","ph-file-details");
      const size=byteLabel(file.size),key=[file.slot,file.sha256,file.filename,file.mime,file.size];
      const label="Download "+file.filename+" · "+size+" · "+file.mime+" · Message #"+item.id+" · file "+(file.slot+1);
      const previewLabel="Preview "+file.filename;
      const preview=node("button","ph-preview document-open"),download=node("button","ph-preview ph-document");
      const progress=node("small","ph-file-status");
      progress.setAttribute("role","status");
      details.append(node("bdi","ph-file-name",file.filename),node("small","ph-file-size",documentSummary(file.size,file.mime,file.filename)),progress);
      const primary=canPreviewDocument(file.mime,file.filename)?preview:download;
      primary.classList.add("ph-file-main");
      primary.dataset.fileSlot=file.slot;
      primary.append(fileIcon(file.filename),details);
      if(primary===preview){
        preview.type="button";preview.ariaLabel=preview.title=previewLabel;
        preview.setAttribute("aria-haspopup","dialog");
        preview.setAttribute("aria-description",size+" · "+file.mime+" · Message #"+item.id+" · file "+(file.slot+1));
        preview.dataset.postAction=JSON.stringify(["document-preview",...key]);
        preview.onclick=()=>readFile(true);
        box.append(preview);
      }
      download.type="button";download.ariaLabel=label;download.title="Download "+file.filename;
      download.dataset.postAction=JSON.stringify(["document",...key]);
      download.append(downloadIcon());
      box.append(download);
      download.onclick=()=>readFile(false);
      let pending,retired=false;
      function retire(){
        retired=true;
        progress.textContent="File unavailable";
        preview.ariaLabel="File unavailable · "+previewLabel;
        download.ariaLabel="File unavailable · "+label;
        preview.ariaDisabled=download.ariaDisabled="true";
      }
      async function readFile(show){
        if(pending||retired||!box.isConnected)return;
        const source=show?preview:download,action=show?previewLabel:label;
        const visit=epoch,revision=entry.room?.revision,controller=new AbortController();
        const valid=()=>!controller.signal.aborted&&isCurrent(visit)&&session().expires_at*1000>Date.now()&&!document.hidden&&
          !!revision&&revision===entry.room?.revision&&revision===channel(id)?.revision&&
          source.isConnected&&source.getClientRects().length>0;
        if(!valid())return;
        function finish(message){
          if(pending!==controller&&(pending||!message))return;
          pending=null;
          if(retired)return;
          preview.removeAttribute("aria-disabled");download.removeAttribute("aria-disabled");
          progress.textContent=message||"";
          source.ariaLabel=message?message+" · "+action:action;
        }
        // A later keyboard or pointer action owns focus, even if the reader
        // returns to this button before the last file part arrives.
        function cancel(){if(open?.controller===controller)closePreview();}
        // Moving the same launcher into a refreshed post can fire blur.
        // rememberPostAction restores only the exact, still-authorized action.
        function blur(){if(!drawingRows)cancel();}
        if(show){
          closePreview();
          preview.focus({preventScroll:true});
          if(document.activeElement!==preview||!valid())return;
          open={panel:entry,feed,id,event:item.id,file,box,toggle:preview,revision,controller,finish,retire};
          if(!checkPreview())return;
          preview.addEventListener("blur",blur,{signal:controller.signal});
        }
        let shown=false;
        pending=controller;
        preview.ariaLabel=previewLabel;download.ariaLabel=label;
        preview.ariaDisabled=download.ariaDisabled="true";progress.textContent=show?"Loading…":"Downloading…";
        try{
          const blob=await readDocumentBlob(file,async part=>{
            const reply=await api("channel-file",{group_id:id,event:item.id,slot:file.slot,part,sha256:file.sha256},"",false,controller.signal);
            if(reply.event!==item.id||reply.part!==part||!sameDocument(reply.file,file))throw Error("File changed.");
            return reply.data;
          },valid);
          if(!blob||!valid())return;
          if(show){
            preview.removeEventListener("blur",blur);
            if(document.activeElement!==preview)return;
            finish();
            if(!openDocumentReader({source,filename:file.filename,mime:file.mime,blob,valid}))return;
            const dialog=document.getElementById("document-reader");
            dialog.addEventListener("close",()=>{if(!dialog.open)cancel();},{signal:controller.signal});
            shown=true;
            return;
          }
          const url=URL.createObjectURL(blob);
          try{downloadDocumentURL(url,file.filename);}finally{URL.revokeObjectURL(url);}
          finish();
        }catch(error){
          if(!valid())return;
          if([403,404,409].includes(error.status))retire();
          else finish("Try again");
        }finally{
          if(!shown){
            finish();
            if(show)cancel();else controller.abort();
          }
        }
      }
      return box;
    }
    function copyControl(message=0,answer){
      const action=control(answer?"Copy "+answer.kind.toLowerCase():message?"Copy message link":"Copy chat link",event=>{
        const source=event.currentTarget;
        if(!source.isConnected||!entry.room||!(session()?.expires_at*1000>Date.now())||entry.room.revision!==channel(id)?.revision)return;
        if(answer)copyChatResponse("group:"+id,message,answer.body,answer.files,source,answer.kind);
        else copyChatLink("group:"+id,message,source);
      },message?null:"link");
      if(message){
        action.className=answer?"ph-copy-response":"ph-copy-message";
        action.textContent=answer?"Copy":"Copy link";
        action.dataset.postAction=(answer?"response:":"copy:")+message;
        action.setAttribute("aria-description","Message #"+message);
      }else action.classList.add("ph-copy-chat");
      return action;
    }
    function postRow(item,original,shortTime){
      const who=item.member_id,person=member(who),label=name(who);
      const human=who==="owner"||who.startsWith("human-")||who===overview.id;
      const row=node("article",original?"ph-post ph-original":"ph-post");
      row.dataset.message=item.id;
      const text=node("div","ph-message"),meta=node("div","ph-meta");
      const author=person?postButton("ph-author",label,()=>inspect(info("person",who)),who):node("strong","ph-author",label);
      const kind=who===overview.id?"You":human?"Human":"Agent";
      meta.append(author,time(item.created_at,shortTime),node("small","ph-kind",kind));
      // A root can have the same author, time and body as another thread.
      // Keep its exact current message reference in the existing metadata,
      // rather than consuming another line in the compact thread header.
      if(original)meta.append(node("small","ph-kind ph-thread-root","Message #"+item.id));
      text.append(meta);
      const target=item.discussion?.root||item.id;
      const open=event=>inspect(chat(id,target),event);
      if(item.reply&&!original&&item.reply.id!==entry.root){
        const author=name(item.reply.member_id),quote=author+" · "+quoteText(item.reply.body);
        const quoted=thread?node("span","ph-quote",quote):postButton("ph-quote",quote,open,target);
        if(!thread)quoted.ariaLabel="View thread · Message #"+target+" · "+quote;
        quoted.dataset.quoteAuthor=author;
        text.append(quoted);
      }
      if(item.app_card&&!item.held&&apps())apps().card(text,item,appTarget);
      else{
        const body=!item.held&&item.app_card?.summary||item.body;
        const copy=!item.held&&!item.simulated&&!item.app_card&&/https?:\/\//i.test(body)?answerWithSources(body):node("p","",body);
        copy.className="ph-body";copy.dir="auto";text.append(copy);
        if(copy.childElementCount)for(const [i,link] of copy.querySelectorAll("a").entries())
          link.dataset.postAction=JSON.stringify(["url",i,link.href]);
      }
      const files=previews(item);
      if(files.length)text.append(visuals(entry,feed,item,files));
      const docs=documents(item);
      if(docs.length){
        const list=node("ul","ph-documents");
        list.setAttribute("role","list");list.ariaLabel="Attachments · Message #"+item.id;
        for(const file of docs)list.append(fileControls(item,file));
        text.append(list);
      }
      row.append(face(label,who),text);
      if(!thread){
        const n=item.discussion?.count||0;
        const caption=target!==item.id?"View thread":n?(n===1?"1 reply":n+" replies"):"";
        const action=postButton("ph-reply",caption||"Reply",open,target,caption?"reply":null);
        // The exact thread root distinguishes otherwise identical
        // controls, without exposing additional message content.
        action.title=(n?target===item.id?"View thread · "+caption:"View thread":"Reply to "+label)+" · Message #"+target;
        action.setAttribute("aria-label",action.title);
        if(caption)text.append(action);
        else messageAction(row,action,paths.reply);
      }
      if(!item.held&&!item.simulated){
        messageAction(row,copyControl(item.id),paths.link);
        if(!item.inferred&&!item.app_card&&(item.body||docs.length)){
          messageAction(row,copyControl(item.id,{body:item.body||"",files:docs,kind:human?"Message":"Response"}),paths.copy,true);
          responseActions(row);
        }
      }
      return row;
    }
    function refreshHeading(){
      // Back belongs to this pane for its entire visit, including the first
      // read and rechecks. Update the channel identity in place.
      if(thread){identifyHeading(el.firstChild);return;}
      // People opens the current roster, so a new display name keeps
      // the same action. The first successful read adds it in place.
      const room=entry.room,prior=el.firstChild;
      const roster=directoryMembers;
      const stamp=room&&JSON.stringify([channel(id).title,room.revision,session()?.role,
        room.members.map(id=>[id,roster.get(id)?.role]),room.people.map(p=>[p.id,p.role])]);
      if(stamp===headerVersion)return;
      const header=identifyHeading(headerVersion?newHeader():prior);
      headerVersion=stamp;
      if(room){
        const b=button("ph-people","People",()=>inspect(info("people")),"people");
        b.setAttribute("aria-label","People · "+count(memberCount(),"channel member"));header.append(b,copyControl());
      }
      if(header===prior)return;
      const active=document.activeElement,owned=prior.contains(active),reveal=owned&&elementPlacement(active)?.full;
      // A current reader can select the exact channel title while the
      // surrounding roster changes. Keep only that connected text; controls
      // still come from the new authorized header.
      const title=prior.querySelector("h2"),nextTitle=header.querySelector("h2");
      const selection=document.getSelection();
      if(room&&(document.hasFocus()||!document.hidden)&&[base,title,document.body].includes(active)&&selection?.rangeCount===1&&!selection.isCollapsed&&
         title.contains(selection.anchorNode)&&title.contains(selection.focusNode)&&title.textContent===nextTitle.textContent&&
         title.getAttribute("aria-label")===nextTitle.getAttribute("aria-label")){
        identifyHeading(prior);
        prior.firstElementChild.replaceWith(header.firstElementChild);
        prior.querySelector(".ph-people")?.remove();
        prior.querySelector(".ph-copy-chat")?.remove();
        prior.append(header.querySelector(".ph-people"),header.querySelector(".ph-copy-chat"));
        if(active===title&&reveal)focusNavigation(title);
        return;
      }
      prior.replaceWith(header);
      if(owned&&document.activeElement===document.body){
        const selector=active.matches(".ph-mobile")?".ph-mobile":room&&active.matches(".ph-people")?".ph-people":
          room&&active.matches(".ph-copy-chat")?".ph-copy-chat":"h2";
        focusNavigation(header.querySelector(selector),!!reveal);
      }
    }
    // A membership recheck drops older pages. Resume only as the reader
    // requests each authorized page, never by fetching history in the background.
    const cue=node("small","ph-label","Load earlier messages to return to your place.");
    cue.setAttribute("role","status");
    let resume;
    function stopResume(){
      if(position)position.feed=null;
      if(!resume)return;
      const restore=rememberPosition(feed);
      resume=null;cue.remove();restore();
    }
    function checkResume(){
      if(resume&&feed.scrollTop!==resume.top)stopResume();
    }
    feed.addEventListener("scroll",checkResume);
    // Tabbing through the feed to Earlier messages can reveal several
    // authors. Only follow that focus movement until a page is requested.
    el.addEventListener("keydown",event=>{
      checkResume();
      if(resume){
        const tab=event.key==="Tab"&&!event.defaultPrevented;
        resume.tab=tab&&!loading?.cursor&&!loading?.earlier?event.target:null;
      }
    });
    feed.addEventListener("focusin",({target,relatedTarget})=>{
      if(resume?.tab&&resume.tab===relatedTarget){
        resume.tab=null;
        // WebKit can scroll the feed after focusin. Reveal the control
        // before recording the new position so a later scroll still wins.
        if(target!==feed)target.scrollIntoView({block:"nearest",behavior:"instant"});
        resume.top=feed.scrollTop;
      }else if(target.closest("[data-message]"))stopResume();
    });
    feed.addEventListener("click",({target})=>{if(target.closest("[data-message]"))stopResume();},true);
    // A read can finish before Tab is released. WebKit repeats its focus
    // scroll after focusin, so reveal the target before tracking its position.
    function pendingFocus(target,status=target){
      if(entry.room||!target.matches(":focus-visible"))return;
      target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
      pendingFeeds.set(target,{note:status,top:scrollY});
      requestAnimationFrame(fitPendingFeed);
    }
    // A passive refresh retires the retry button. Keep a reader's scroll
    // through the focus transfer. Activating the button starts a fresh read.
    note.addEventListener("focusin",({target})=>pendingFocus(target));
    note.addEventListener("click",({target})=>pendingFeeds.delete(target.closest("button")),true);
    feed.addEventListener("focus",({relatedTarget})=>{
      if(!loading)return;
      if(note.contains(relatedTarget)&&pendingFeeds.has(relatedTarget)&&!followPendingFeed(relatedTarget))return;
      pendingFocus(feed,note);
    });
    feed.addEventListener("blur",()=>{
      pendingFeeds.delete(feed);parkedDrafts.delete(feed);
      if(position)position.post=null;
      if(landing?.composer===feed)releaseJump();
    });
    function render(page,older,version){
      checkResume();
      const action=rememberPostAction();
      const save=position?.feed||older&&resume?.restore||rememberPosition(feed);
      const pager=older&&drawn.get("older")?.row;
      const paging=pager&&pager===document.activeElement;
      if(older)stopResume();
      entry.room=page.group;entry.root=page.root?.id;people={...people,...page.names};
      labels=memberLabels(page.group.people);
      refreshHeading();
      if(older){
        items=page.items.concat(items);before=page.before;
      }else if(page.items.length&&items.some(m=>m.id===page.items[0].id)){
        const kept=items.filter(m=>m.id<page.items[0].id);
        if(!kept.length)before=page.before;
        items=kept.concat(page.items);
      }else{
        items=page.items;before=page.before;
      }
      apps()?.updateQuestion(page,items);
      const answers=apps()?.rememberResponses(feed);
      drawingRows=true;
      try{drawRows(shortTimeFormatter(),page);}finally{drawingRows=false;}
      answers?.();
      if(open?.panel===entry&&checkPreview()&&
         (page.root?.id===open.event||page.items.some(item=>item.id===open.event)))open.verified=version;
      write.el.hidden=false;write.sync();
      if(save()===false&&before){
        drawn.get("older").row.before(cue);
        feed.scrollTop+=cue.getBoundingClientRect().top-feed.getBoundingClientRect().top;
        resume={restore:save,top:feed.scrollTop};
      }else if(paging&&!fullyVisible(pager,feed)){
        // Respect a newer read even when the user has scrolled the pager
        // away while waiting. Keep the next Tab in the restored feed.
        feed.focus({preventScroll:true});
      }
      action?.();
      const post=position?.post;
      if(post&&document.activeElement===feed&&!document.hidden){
        const item=page.root?.id===post.id?page.root:page.items.find(m=>m.id===post.id);
        const row=drawn.get(post.id)?.row;
        if(row&&item&&!item.held&&!item.simulated){
          row.tabIndex=-1;
          restoreRowFocus(row,post.reveal,feed);
        }
      }
      position?.draft();position=null;
      if(detail?.type==="people")detail.update();
    }
    // Agent and current-account portraits already come from the authoritative
    // workspace overview. Other channel guests still need the room's read
    // and its portrait revision to refresh their images.
    function portraitProjection(){
      return JSON.stringify([overview.portrait,overview.owner_portrait,overview.members.map(m=>[m.id,m.portrait])]);
    }
    function refreshFaces(){
      const images=portraitProjection();
      if(images===displayPortraits)return;
      displayPortraits=images;
      for(const {row,author} of drawn.values())
        if(author)paintPortrait(row.firstChild,portrait(author,entry.room));
    }
    function distinguishPreviewPosts(rows,reader){
      const groups=new Map(),updates=[];
      const captionPart=el=>visibleName(el.dataset.previewCaption??el.textContent);
      for(const row of rows){
        if(!row.matches("article[data-message]:not(.ph-original)"))continue;
        const message=row.querySelector(":scope > .ph-message"),meta=message?.querySelector(":scope > .ph-meta");
        const preview=!!row.querySelector(".ph-preview"),quote=message?.querySelector(":scope > .ph-quote");
        // A preview belongs to its post. A quote alone opens the thread,
        // so several turns with the same root need no extra identifier.
        const source=preview?row.dataset.message:quote?.dataset.postAction?.slice("ph-quote:".length);
        if(!meta||!/^\d+$/.test(source||""))continue;
        const kind=preview?"ph-preview-source":"ph-quote-source";
        const prior=meta.querySelector(":scope > ."+kind);
        const caption=[...message.children].map(child=>child===meta?
          [...meta.children].filter(el=>el!==prior).map(captionPart):
          child===quote?[visibleName(quote.dataset.quoteAuthor)]:captionPart(child));
        const key=JSON.stringify([kind,caption]);
        let group=groups.get(key);if(!group)groups.set(key,group=[]);
        group.push({source,meta,kind,prior,quote,preview});
      }
      // Measure only competing destinations under the same displayed
      // author and post context. Finish all reads before updating labels.
      for(const group of groups.values()){
        const compare=group.some(row=>row.source!==group[0].source),captions=new Map();
        for(const row of group){
          const q=compare?row.quote:null,width=q?.clientWidth;
          const text=q&&(!width||q.scrollWidth<=width)?captionPart(q):null;
          let ids=captions.get(text);if(!ids)captions.set(text,ids=new Set());
          ids.add(row.source);row.ids=ids;updates.push(row);
        }
      }
      // A new reference can wrap above the reader after the pane resize.
      const restore=reader&&updates.some(({prior,ids})=>!!prior!==(ids.size>1))?rememberPosition(reader):null;
      for(const {source,meta,kind,prior,preview,ids} of updates){
        if(ids.size<2){prior?.remove();continue;}
        const label=(preview?"":"Thread · ")+"Message #"+source;
        if(prior){if(prior.textContent!==label)prior.textContent=label;continue;}
        const marker=node("small","ph-kind "+kind,label);marker.dir="ltr";meta.append(marker);
      }
      restore?.();
    }
    function drawRows(shortTime,page){
      const rows=thread||items.length?[write.skip]:[],next=new Map();
      // Format each successful draw in the current local timezone. Keep
      // existing message nodes when only their local timestamp changes.
      const dayLabel=new Intl.DateTimeFormat([], {weekday:"short",month:"short",day:"numeric",year:"numeric"});
      const format=shortTime.key(),formatChanged=displayFormat!==format;
      displayFormat=format;
      const [selected]=selectedChildRange(feed,row=>row.matches("article[data-message]"),true);
      const selectedBody=selected?.querySelector(":scope > .ph-message > .ph-body");
      const selection=document.getSelection();
      const reading=selectedBody&&selectedBody.contains(selection.anchorNode)&&selectedBody.contains(selection.focusNode)?selectedBody:null;
      function keep(key,version,create){
        const prior=drawn.get(key);
        const cell=prior?.version===version?prior:{version,row:create()};
        rows.push(cell.row);next.set(key,cell);
      }
      function display(post,original=false){
        if(!page){
          // Local clock change only. Keep the current row, including its
          // actions and App state, without re-reading or replaying a card.
          const id=original?entry.root:post.id,cell=drawn.get(id);
          rows.push(cell.row);next.set(id,cell);
          const stamp=cell.row.querySelector(".ph-meta>time");
          time(Date.parse(stamp.dateTime)/1000,shortTime,stamp);
          return;
        }
        // Recheck names and current author eligibility as well as message
        // content. The server can revise a quote or discussion count in place.
        const {app_card,...message}=post;
        const version=JSON.stringify([message,apps()?!!app_card:app_card?.summary,original,name(post.member_id),!!member(post.member_id),
          post.reply&&name(post.reply.member_id)]);
        keep(post.id,version,()=>{
          const fresh=postRow(post,original,shortTime);
          if(reading&&selected===drawn.get(post.id)?.row&&selected.className===fresh.className&&
             !post.held&&!app_card&&!previews(post).length){
            const body=fresh.querySelector(":scope > .ph-message > .ph-body");
            // Keep the selected plain text connected; all surrounding author,
            // quote and discussion actions belong to the current projection.
            if(body?.isEqualNode(reading)){
              const text=reading.parentElement;
              updateRows(text,[...body.parentElement.children].map(child=>child===body?reading:child));
              updateRows(selected,[fresh.firstChild,text]);
              return selected;
            }
          }
          return fresh;
        });
        const cell=next.get(post.id),row=cell.row;
        cell.author=post.member_id;
        if(formatChanged&&drawn.get(post.id)?.row===row)time(post.created_at,shortTime,row.querySelector(".ph-meta>time"));
        paintPortrait(row.firstChild,portrait(post.member_id,entry.room));
        if(app_card)apps()?.updateCard(row,app_card);
      }
      if(thread&&entry.root)display(page?.root,true);
      if(before){
        if(resume)rows.push(cue);
        keep("older",true,()=>button("ph-older","Earlier messages",event=>{
          // A pointer can focus the feed but leave native Tab navigation
          // anchored to this button. Give the request one focus owner.
          if(document.activeElement===feed)event.currentTarget.focus({preventScroll:true});
          read(before);
        }));
      }else stopResume();
      let day;
      for(const post of items){
        if(post.id===entry.root)continue;
        const instant=new Date(post.created_at*1000),localDay=instant.toDateString();
        if(day!==localDay){
          day=localDay;const date=dayLabel.format(instant);
          keep("day:"+post.id,date,()=>node("div","ph-day",date));
        }
        display(post);
      }
      if(anchor)keep("latest",entry.root,()=>button("ph-older","Latest replies",()=>openChatLink({thread:"group:"+id,id:entry.root})));
      if(!items.length&&!thread)rows.push(node("p","ph-empty",entry.room.members.some(member)?
        "No messages yet. Type @ to ask an agent for a reply.":"No messages yet. Start the conversation."));
      updateRows(feed,rows);drawn=next;
      distinguishPreviewPosts(rows);
      if(page)displayPortraits=portraitProjection();
    }
    function reset(recheck=false){
      stopResume();
      if(open?.panel===entry)closePreview();
      // Park the keyboard on the surviving reader. Remember only the
      // focused message's identity, never its old content or controls.
      const active=document.activeElement;
      const post=recheck&&active.parentElement===feed&&active.matches("article[data-message]")&&
        {id:Number(active.dataset.message),reveal:fullyVisible(active,feed)};
      if(post||recheck&&feed.contains(active)&&active.matches(".document-open"))feed.focus({preventScroll:true});
      // Retain only local reading and editing positions until a fresh page
      // confirms this room. A refusal or mismatched page cancels the return.
      if(!recheck)position=null;
      else if(entry.room&&el.getClientRects().length)position={...write.pause(feed),post};
      ++serial;loading=snapshot=entry.room=labels=null;retryEarlier=false;items=[];before=null;people={};
      drawn.clear();feed.replaceChildren();note.replaceChildren();write.reset(recheck);
      refreshHeading();
    }
    function readError(unavailable,...content){
      if(unavailable&&open?.file&&open.panel===entry)closePreview();
      const interrupted=position,reveal=followPendingFeed(feed);
      const active=document.activeElement;
      const owned=unavailable&&active!==feed&&(feed.contains(active)||write.el.contains(active))&&el.getClientRects().length;
      if(unavailable){
        const people=entry===main&&detail?.type==="people"?detail:null;
        if(people){
          const selection=document.getSelection();
          if(selection?.rangeCount===1&&!selection.isCollapsed&&selection.getRangeAt(0).intersectsNode(people.el))
            selection.removeAllRanges();
        }
        reset();
        // The terminal read can arrive after layout already updated People
        // against the previous room. Retire its projection now, without a new read.
        people?.update();
      }
      note.replaceChildren(...content);
      interrupted?.reveal(note);
      // A terminal read retires current message actions and the composer.
      // A hidden editor can remain connected. Keep only that exact retired
      // keyboard stop in the empty named reader, never a later focus.
      const retired=owned&&(!active.isConnected||write.el.hidden&&write.el.contains(active)&&!active.getClientRects().length);
      if(owned&&retired&&[active,document.body].includes(document.activeElement))
        focusNavigation(feed,false);
      if(reveal&&document.activeElement===feed)fitPendingFeed();
    }
    function update(){
      const current=channel(id);
      apps()?.composer(write.box,appTarget,write.attach);
      // A former channel member can still author eligible history while
      // globally active. A roster withdrawal can hide their older posts
      // and descendants without changing this room's membership revision.
      const recheck=lostMembers(memberScope)&&(loading||entry.room&&(thread||items.some(post=>
        memberScope.has(post.member_id)&&!member(post.member_id)||post.reply||post.discussion)));
      memberScope=directoryMembers;
      // A branch's unpaged ancestry and counts cannot be safely pruned by
      // its current author alone. Reauthorize the latest page before reuse.
      if(recheck||(loading&&loading.revision!==current.revision)||
         (entry.room&&(entry.room.revision!==current.revision||entry.room.members.some(m=>!member(m)))))reset(true);
      // People depends on the main room even while a nested member
      // hides it. Recheck only a missing roster, never hidden history.
      const needsRoster=entry===main&&!entry.room&&stack.some(p=>p.type==="people");
      if(!el.getClientRects().length&&!needsRoster){firstPage=null;return;}
      if(entry.room?.title===current.title)identifyHeading(el.firstChild);
      // A poll can see the submitted reply before its receipt arrives. Switching
      // from linked history to latest still needs a fresh page in that case.
      const stamp=chatStamp(current,anchor);
      if(firstPage){
        // The linked read represents the room at request time. A reply can
        // arrive while it is in flight, just as during an ordinary read.
        const {page,stamp:requested}=firstPage;
        firstPage=null;snapshot=requested;appRevision=current.app_revision;
        render(page,false,readNumber);
        if(stamp!==snapshot)return read(0,stamp);
        return;
      }
      // Recheck a deferred answer on return even if the question and
      // channel revision stayed the same while this tab was hidden.
      if(!loading&&!document.hidden&&apps()?.needsResponseCheck(feed))retryEarlier=true;
      // Retained rows already have known authors. Apply the accepted overview
      // even if an independent history read is still pending or later fails.
      if(drawn.size)refreshFaces();
      if(stamp!==snapshot||retryEarlier&&!loading)return read(0,stamp);
      if(!loading&&drawn.size){
        const shortTime=shortTimeFormatter();
        if(shortTime.key()!==displayFormat){
          const save=rememberPosition(feed);
          drawRows(shortTime);
          save();
        }
      }
    }
    async function read(cursor=0,stamp=snapshot){
      // A push and a click for history can cross in either order. Finish the
      // current page first, then use the live cursor and latest overview.
      if(loading){
        if(cursor&&!loading.cursor)loading.earlier=true;
        if(!cursor&&stamp!==loading.stamp)loading.refresh=true;
        return;
      }
      const visit=epoch,ticket=++serial,version=readNumber;
      const root=entry.root||thread;
      const seek=!cursor&&anchor,until=cursor||(seek&&anchor+1);
      const pending=loading={cursor,stamp,revision:channel(id).revision,appRevision:channel(id).app_revision};
      // A focused retry disappears as soon as the read starts.
      if(note.contains(document.activeElement))feed.focus({preventScroll:true});
      if(entry.room)note.replaceChildren();
      else showProgress(note,"Loading messages…","Still loading messages…",{announce:false});
      const current=()=>isCurrent(visit)&&serial===ticket&&el.isConnected&&channel(id);
      const superseded=()=>seek&&seek!==anchor;
      try{
        const page=await api("channel-read",null,"&member=group:"+id+(until?"&before="+until:"")+(root?"&root="+(seek||root):""));
        if(readyCards&&session()?.apps&&!apps())await readyCards(page);
        if(!current())return;
        if(superseded()){pending.refresh=true;return;}
        if(page.group?.id!==id||page.group.revision!==channel(id).revision||thread&&!page.root||
           seek&&(page.root.id!==root||!page.items.some(post=>post.id===seek))){
          readError(true,"This channel changed. ",button("ph-inline","Refresh",()=>refresh()));return;
        }
        // Don't replace the linked reply with a disjoint tail. Reuse the
        // same bounded, authorized read as an initially historical link.
        if(!cursor&&!seek&&linked&&page.before&&page.items[0]?.id>linked&&
           !items.some(post=>post.id===page.items[0].id)){
          anchor=linked;pending.refresh=true;return;
        }
        if(!cursor&&(retryEarlier||appRevision!==pending.appRevision)&&page.items.length){
          const first=page.items[0].id,index=items.findIndex(m=>m.id===first);
          if(index>0){
            // Without the optional renderer we can't recheck off-page cards.
            // Drop their previous projections rather than reuse a stale summary.
            const kept=items.slice(0,index);
            const older=apps()?await apps().earlier(kept,current):{rows:kept.map(({app_card,...post})=>post)};
            if(!current())return;
            if(pending.appRevision!==channel(id).app_revision){pending.refresh=true;return;}
            items.splice(0,index,...older.rows);
            pending.retry=older.retry;
          }
        }
        if(superseded()||pending.appRevision!==channel(id).app_revision){pending.refresh=true;return;}
        // Let the next normal workspace refresh retry an interrupted
        // batch even if the channel and Apps revisions stayed the same.
        if(!cursor){appRevision=pending.appRevision;retryEarlier=!!pending.retry;}
        const reveal=followPendingFeed(feed);pendingFeeds.delete(feed);
        note.replaceChildren();render(page,!!cursor,version);snapshot=stamp;
        if(reveal&&document.activeElement===feed&&!elementPlacement(feed)?.full)
          feed.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
      }catch(error){
        if(!current())return;
        if(superseded()){pending.refresh=true;return;}
        if([403,404,409].includes(error.status)){
          if(root&&!seek&&error.status===409)forget(id+":"+root);
          readError(true,"This conversation is no longer available.");
        }else readError(false,"Messages couldn’t load. ",button("ph-inline","Try again",()=>read(cursor,stamp)));
      }finally{
        if(serial===ticket){
          loading=null;
          if(current()&&el.getClientRects().length){
            if(pending.earlier&&before)read(before);
            if(pending.refresh)update();
          }
        }
      }
    }
    return entry;
  }

  function composer(panel){
    const el=node("div","ph-compose"),box=node("div","ph-box"),draft=node("textarea");
    const note=status(),choices=node("div","ph-choices"),counter=node("small","ph-counter");
    const preview=mentionPreview(choices,draft);
    choices.id="ph-mentions-"+panel.id+"-"+panel.thread;choices.role="listbox";choices.ariaLabel="Mention an agent";
    const send=control("Send message",()=>submit(),"send"),mention=control("Mention an agent",()=>offer(true),"mention");
    mention.classList.add("ph-mention");
    choices.hidden=true;draft.rows=1;
    el.append(choices,note,box,node("small","ph-visibility","Visible to channel members"));
    box.append(mention,draft,counter,send);
    // A press begun on disabled Send cannot approve a new audience, even
    // if the keyboard finishes the review before that pointer comes up.
    guardChatActions(el,".ph-box .ph-control,.ph-options button");
    // Keep the audience count in the decision’s space until the next
    // edit or mention. A second tap there must not move the caret.
    const reviewed=node("div","ph-reviewed");
    reviewed.onmousedown=e=>{if(e.button===0)e.preventDefault();};
    let option=0,key,implicit,discarding,confirmed;
    const draftFiles=()=>drafts.get(key)?.files||[];
    function clearReview(){confirmed=undefined;reviewed.remove();}
    const agents=()=>panel.room.members.map(member).filter(Boolean);
    // Reserve the last approved labels for this draft. If a person leaves
    // the directory their replacement cannot silently reuse that label.
    function recipients(previous){
      const {people}=panel.room,labels=memberLabels(people,previous);
      return [owner,...people,...agents()].map(p=>[p.id,labels.get(p.id).label]);
    }
    const mentions=mentionDraft(draft,()=>agents().map(a=>a.id),id=>member(id)?.name||"");
    const message=node("span","ph-prompt"),reviewList=recipientList([]);
    let place;
    // Keep both ends of a long recipient list in view. At its boundary a
    // native Home or End can scroll the page away from the focused reader.
    message.onkeydown=e=>{
      if(e.defaultPrevented||e.isComposing||e.keyCode===229||e.altKey||e.ctrlKey||e.metaKey||e.shiftKey||
         (e.key!=="Home"&&e.key!=="End")||message.scrollHeight<=message.clientHeight)return;
      e.preventDefault();
      message.scrollTop=e.key==="Home"?0:message.scrollHeight;
      place=e.key==="End"?{top:message.scrollTop,end:true}:null;
      if(!fullyVisible(message))message.scrollIntoView({block:"nearest",behavior:"instant"});
    };
    // Skip the message actions, never a pending decision. Resolve the
    // current destination in this pane when the shortcut is activated.
    const skipTarget=()=>note.contains(message)?message:draft.disabled?note:draft;
    const skip=button("ph-skip","",()=>{
      const review=note.querySelector(".ph-review");
      if(review)review.click();
      else jumpTo(skipTarget(),el);
    });
    // WebKit blurs the focus-only button on mouse down, even after a tap.
    // Keep it visible through release and let the native click decide.
    skip.onmousedown=e=>{if(e.button===0)e.preventDefault();};
    const shortcut=node("div","ph-shortcut");
    shortcut.append(skip);
    note.tabIndex=-1;
    // Reflow can move a name to a different line or clamp the old scroll
    // before ResizeObserver runs. Keep the reader's name or End position.
    let layout;
    const size=()=>[message.clientWidth,message.clientHeight,message.scrollHeight].join();
    message.onscroll=()=>{
      if(!reviewList.isConnected||layout!==size()||message.scrollTop===place?.top)return;
      const top=message.scrollTop;
      if(!top){place=null;return;}
      if(top+message.clientHeight>=message.scrollHeight-1){place={top,end:true};return;}
      const edge=message.getBoundingClientRect().top;
      for(const row of reviewList.children){
        const box=row.getBoundingClientRect();
        if(box.bottom>edge+1){place={top,row,offset:box.top-edge};break;}
      }
    };
    function fitPrompt(){
      message.tabIndex=message.scrollHeight>message.clientHeight?0:-1;
      if(!reviewList.isConnected||!message.clientHeight||layout===size())return;
      layout=size();
      if(!place)return;
      if(place.end)message.scrollTop=message.scrollHeight;
      else message.scrollTop+=place.row.getBoundingClientRect().top-message.getBoundingClientRect().top-place.offset;
      place.top=message.scrollTop;
    }
    function action(label,click,description=label){
      const item=drafts.get(key),request=item?.request;
      const el=button("ph-inline",label,e=>{
        if(!e.currentTarget.getClientRects().length||!note.contains(e.currentTarget)||!session()||
           !item||item!==drafts.get(key)||item.sending||item.request!==request)return;
        click(e);
      });
      if(description!==label)el.setAttribute("aria-label",description);
      return el;
    }
    function confirmDiscard(request){
      discarding=request;
      sync();
      const back=note.querySelector(".ph-options button:last-child");
      if(back)restoreRowFocus(back,true);
    }
    function sameAction(a,b){
      return a.textContent===b.textContent&&a.ariaLabel===b.ariaLabel&&a.disabled===b.disabled;
    }
    function promptAction(text,...actions){
      // Keep focus and the reader's position through unrelated arrivals.
      // The latest draft and room checks still belong to the new handlers.
      const [previous,row]=note.children;
      const heading=compact.matches?"Who can see this":"Channel members changed.";
      const same=typeof text==="string"?previous?.textContent===text:
        previous?.contains(reviewList)&&reviewList.childElementCount===text.length&&
        text.every((label,i)=>reviewList.children[i].textContent===recipientLines([label]));
      if(same&&row?.childElementCount===actions.length&&
         actions.every((el,i)=>sameAction(row.children[i],el))){
        if(typeof text!=="string"&&message.firstChild.data!==heading)message.firstChild.data=heading;
        actions.forEach((el,i)=>row.children[i].onclick=el.onclick);
        return;
      }
      place=layout=null;
      if(typeof text==="string")message.textContent=text;
      else{
        reviewList.replaceChildren(...recipientList(text).childNodes);
        message.replaceChildren(heading,reviewList);
      }
      const buttons=node("div","ph-options");
      buttons.append(...actions);
      note.replaceChildren(message,buttons);
      message.scrollTop=0;
      fitPrompt();
    }
    const reader=draftReader(draft);
    function watch(fields){
      // Text zoom can add lines without resizing the capped scrollport.
      // A focus-only shortcut can wrap when the reader enlarges text.
      fields.set(skip,()=>{
        const reveal=document.activeElement===skip&&fullyVisible(skip);
        shortcut.parentElement?.style.setProperty("--ph-skip-height",Math.ceil(skip.getBoundingClientRect().height)+"px");
        // The larger feed can move the focused shortcut above the screen.
        if(reveal&&!fullyVisible(skip))skip.scrollIntoView({block:"nearest",behavior:"instant"});
      });
      fields.set(message,fitPrompt);fields.set(reviewList,fitPrompt);fields.set(draft,reader.resize);
    }
    function resize(){
      const top=draft.scrollTop;
      draft.style.height="auto";
      if(draft.value)draft.style.height=Math.min(124,draft.scrollHeight)+"px";
      else if(draft.scrollHeight>draft.clientHeight+1)draft.placeholder="Write a message";
      draft.scrollTop=top;
    }
    function save(nextFiles=draftFiles()){
      if(!draft.value&&!nextFiles.length)forget(key);
      else{
        const saved=drafts.get(key)||{revision:panel.room.revision,audience:recipients()};
        const next={...saved,body:draft.value,mentions:mentions.snapshot(),error:"",standalone:false};
        if(nextFiles.length)next.files=nextFiles;else delete next.files;
        drafts.set(key,next);
        window.addEventListener("beforeunload",warning);
      }
      sync();
    }
    const splice=value=>draft.value.slice(0,draft.selectionStart)+value+draft.value.slice(draft.selectionEnd);
    const fileDraft=documentDraft({input:draft,holder:el,files:draftFiles,update:save,
      locked:()=>!key||!panel.room||!session()||draft.disabled||!el.isConnected,
      feedback(message){const item=drafts.get(key);if(item){item.error=message;sync();}else note.textContent=message;},
      pasteOver:value=>messageSize(splice(value),1200).over
    });
    fileDraft.attach.classList.add("ph-control");
    box.prepend(fileDraft.chooser,fileDraft.attach);box.before(fileDraft.strip);
    function dismiss(){preview.clear();choices.hidden=true;choices.replaceChildren();option=0;implicit=null;}
    function pause(feed){
      const destination=key,item=drafts.get(key),restore=reader.park();
      const selection=[draft.selectionStart,draft.selectionEnd,draft.selectionDirection];
      // The message list stays mounted while access is checked. Leaving it,
      // even briefly, ends the keyboard handoff.
      const gesture=landing?.composer===el?landing.gesture:null;
      const active=document.activeElement,decision=note.contains(active),request=item?.request;
      const owns=active===draft||active===skip||decision;
      const focus=owns&&(gesture||fullyVisible(active));
      const following=()=>focus&&document.activeElement===feed&&!document.hidden&&followsDraft(feed);
      // A clipped editor is also about to disappear. Keep Tab in the
      // conversation without returning to a field the reader scrolled away.
      if(owns)feed.focus({preventScroll:true});
      if(focus){
        viewport.scrollTop=scrollY;parkedDrafts.add(feed);
        if(gesture){releaseJump();holdJump(feed,feed,gesture);}
      }
      return {
        feed:rememberPosition(feed,{requireAnchor:true}),
        reveal(status){
          if(!following()||fullyVisible(status))return;
          status.scrollIntoView({block:"nearest",behavior:"instant"});
          viewport.scrollTop=scrollY;
        },
        draft(){
          if(key!==destination||drafts.get(key)!==item)return;
          // Chromium can keep a document caret in the cleared field after
          // blur. Release it before restoring the private selection, or
          // the next click can copy the cleared range over the new one.
          const caret=getSelection();
          if(document.activeElement!==draft&&caret?.isCollapsed&&caret.anchorNode===box&&box.childNodes[caret.anchorOffset]===draft)
            caret.removeAllRanges();
          if(!draft.disabled)draft.setSelectionRange(...selection);
          if(following()){
            // Restore only the same action on the same unresolved request.
            // A replacement in the same slot must never inherit focus.
            let target=active;
            if(decision)target=request&&item.request===request?
              [...note.querySelectorAll("button")].find(button=>sameAction(active,button)):null;
            if(target?.isConnected&&!target.disabled)
              jumpTo(target,el,landing?.composer===feed?landing.gesture:null);
          }
          if(!draft.disabled)restore();
        }
      };
    }
    function reset(recheck){
      if(landing?.composer===el)releaseJump();
      clearReview();
      dismiss();reader.reset();discarding=undefined;draft.value="";mentions.clear();
      // Keep the same private draft mounted during reauthorization. The room
      // is absent, so saving and sending stay locked until the read returns.
      if(!recheck)key=undefined;
      counter.textContent="";note.replaceChildren();fileDraft.draw();el.hidden=true;
    }
    const recheck=()=>{if(implicit&&!mentions.ownsCaret(implicit))dismiss();};
    function selectMention(pick,selected){
      pick.classList.toggle("ph-selected",selected);
      pick.setAttribute("aria-selected",String(selected));
    }
    function offer(explicit=false){
      dismiss();
      const offered=mentions.target();
      if(!offered||(!explicit&&offered.typed===undefined))return;
      const origin=explicit?null:offered;
      for(const agent of mentions.choices(offered)){
        const pick=mentionButton(agent,()=>{
          if(!mentions.choose(agent,origin))return dismiss();
          dismiss();save();draft.focus();
        },"ph-pick");
        pick.id=choices.id+"-option-"+choices.childElementCount;
        pick.role="option";selectMention(pick,false);
        choices.append(pick);
      }
      choices.hidden=!choices.childElementCount;
      if(!choices.hidden){
        if(confirmed)clearReview();
        implicit=origin;selectMention(choices.firstChild,true);
        preview.show(choices.firstChild,offered.query);
      }
    }
    draft.onclick=draft.onselect=recheck;
    draft.onbeforeinput=e=>mentions.before(e);
    draft.oninput=()=>{
      mentions.update();save();offer();
      // The counter can narrow the field after the browser reveals the caret.
      reader.edit();
      // A paste or keyboard suggestion can edit without a keydown that
      // brings the composer back into view after scrolling or rotation.
      if(document.activeElement===draft){
        if(!fullyVisible(box))box.scrollIntoView({block:"nearest",behavior:"instant"});
        holdJump(draft,el,scrolling===draft?coast():wheel);
      }
    };
    draft.onblur=e=>{if(!choices.contains(e.relatedTarget))dismiss();};
    // A held Enter can follow focus from a decision or a mention into the
    // draft. Only a fresh key press may activate the next control.
    el.addEventListener("keydown",e=>{
      if(e.isComposing||e.keyCode===229)return;
      if(e.key==="Enter"&&e.repeat)e.preventDefault();
    },true);
    reader.keepTabSelection(panel.el,()=>drafts.get(key));
    draft.onkeydown=e=>{
      if(e.defaultPrevented||e.isComposing||e.keyCode===229)return;
      recheck();
      if(implicit&&["ArrowLeft","ArrowRight","Home","End"].includes(e.key))dismiss();
      if(!choices.hidden){
        if(e.key==="Escape"){dismiss();return;}
        if(["ArrowUp","ArrowDown"].includes(e.key)){
          // Modified arrows belong to native textarea editing, not recipient choice.
          if(e.shiftKey||e.ctrlKey||e.altKey||e.metaKey){dismiss();return;}
          e.preventDefault();
          preview.clear();
          selectMention(choices.children[option],false);
          option=(option+(e.key==="ArrowUp"?-1:1)+choices.childElementCount)%choices.childElementCount;
          const selected=choices.children[option];selectMention(selected,true);
          selected.scrollIntoView({block:"nearest"});
          preview.show(selected,mentions.target()?.query||"");return;
        }
        const pick=choices.querySelector(".ph-selected");
        if(pick&&!e.shiftKey&&!e.ctrlKey&&!e.altKey&&!e.metaKey&&["PageDown","PageUp"].includes(e.key)&&
           pick.getBoundingClientRect().height>choices.clientHeight){
          // Read a wrapped name without moving the caret or changing the recipient.
          e.preventDefault();
          if(!fullyVisible(choices))choices.scrollIntoView({block:"start",behavior:"instant"});
          const label=new Range();label.selectNodeContents(pick);
          pageListOption(choices,pick,e.key==="PageDown"?1:-1,label);return;
        }
        const tab=e.key==="Tab"&&!e.altKey&&!e.ctrlKey&&!e.metaKey;
        if(pick&&!e.shiftKey&&(e.key==="Enter"||tab)){
          e.preventDefault();
          if(e.repeat)return;
          // Scrolling or reflow can hide the active choice. Reveal it
          // before a fresh press commits that recipient.
          if(!preview.place(pick,false)){
            pick.scrollIntoView({block:"nearest"});
            preview.show(pick,mentions.target()?.query||"");return;
          }
          pick.click();return;
        }
      }
      if(e.key==="Enter"&&!e.shiftKey&&(!compact.matches||e.metaKey||e.ctrlKey)){
        e.preventDefault();if(!send.disabled)submit();
      }
    };
    function sync(park=false){
      // A task can link to a reply. Share its draft and receipt with the
      // normalized root returned by the server, however it was opened.
      const prior=key;key=panel.id+":"+(panel.root||0);
      const item=drafts.get(key),group=panel.room,body=item?.body||"",documents=item?.files||[];
      if(item)item.checked=group.revision;
      if(prior!==key||draft.value!==body){dismiss();reader.reset();draft.value=body;mentions.restore(item?.mentions||[]);}
      // Match the server's raw plain-text check before Unicode trimming.
      // Never send an altered message or discard the reader's raw draft.
      const invalid=/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\uD800-\uDFFF]/u.test(body);
      const size=[...trimUnicodeWhitespace(body)].length;
      const error=invalid?"Use plain text for your message.":size>1200?"Shorten your message to 1,200 characters.":"";
      draft.setCustomValidity(error);
      const pending=item?.request,changed=item&&(item.revision!==group.revision||item.review);
      const stale=item?.staleAudience&&item.revision===group.revision;
      const label=panel.thread?"Reply in thread":"Message "+channelLabel(group.title);
      const destination=pending?"Skip to delivery status":changed?"Review recipients":
        item?.standalone?"Review draft":panel.thread?"Skip to reply":"Skip to message box";
      if(skip.textContent!==destination)skip.textContent=destination;
      draft.placeholder=label;
      draft.setAttribute("aria-label",label);
      counter.textContent=size>1100?String(1200-size):"";
      if(confirmed&&(confirmed!==item||changed||pending))clearReview();
      if(discarding!==pending||item?.sending)discarding=undefined;
      if(pending){
        dismiss();
        if(item.sending)note.textContent="Sending…";
        else if(discarding)promptAction("Forget draft? It may already have been sent.",
          action("Forget",()=>{draft.value="";forget(key);sync();},"Forget this draft"),
          action("Cancel",()=>confirmDiscard()));
        else promptAction("Delivery unknown. Retry won’t post twice.",
          action("Retry",()=>submit(pending),"Retry same message"),
          action("Dismiss",()=>confirmDiscard(pending)));
      }else if(stale){
        dismiss();
        promptAction("Refresh to check who can see this message.",
          action("Refresh",()=>refresh()));
      }else if(changed){
        dismiss();
        const audience=recipients(item.audience),names=audience.map(([,label])=>memberDisplayName(label));
        const approve=action("Confirm",e=>{
          if(item!==drafts.get(key)||panel.room!==group)return;
          const decision=e.detail&&e.currentTarget.getBoundingClientRect();
          if(decision){
            confirmed=item;
            reviewed.textContent="Visible to "+count(names.length,"member");
            const together=!fullyVisible(send);
            // When the decision is at the foot of the screen, use
            // available room above it for the editor and leave the
            // rest of that row to the count and Send.
            const above=together&&decision.top>=box.offsetHeight;
            reviewed.classList.toggle("after-draft",above);
            const end=above?innerHeight:box.getBoundingClientRect().top;
            reviewed.style.minHeight=Math.ceil(end-decision.top)+"px";
            if(together)box.prepend(reviewed);
            else box.before(reviewed);
          }
          item.review=item.staleAudience=false;item.revision=group.revision;item.audience=audience;sync();
          if(!decision)restoreRowFocus(draft,true);
          else if(reviewed.classList.contains("after-draft"))reviewed.scrollIntoView({block:"end",behavior:"instant"});
          else{
            // A user may have moved the approval to the bottom of the page.
            // Retain the part of the decision they could actually touch.
            const delta=()=>Math.floor(reviewed.getBoundingClientRect().bottom-Math.min(innerHeight,decision.bottom));
            if(delta()<0)el.closest(".ph-chat").scrollTop+=delta();
            if(delta()<0)scrollBy({top:delta(),behavior:"instant"});
            if(!fullyVisible(send))send.scrollIntoView({block:"nearest",behavior:"instant"});
          }
        },"Confirm recipients");
        const label=node("span","","Confirm");
        label.append(node("span","ph-confirm-detail"," recipients"));
        approve.replaceChildren(label);
        // Retain an active selection through a click or tap. Focusing an
        // inactive editor here could instead open a reader's keyboard.
        approve.onmousedown=e=>{if(e.button===0&&document.activeElement===draft)e.preventDefault();};
        // Keep a disclosed list open through edits, new posts and rotation.
        // Checking a different membership revision clears the notice in reset.
        const show=()=>promptAction(names,approve);
        if(compact.matches&&!note.contains(reviewList)){
          const review=action("Review",()=>{
            if(panel.room!==group)return;
            show();
            if(document.activeElement!==draft)jumpTo(message,el);
            else if(!fullyVisible(message))message.scrollIntoView({block:"nearest",behavior:"instant"});
          });
          review.classList.add("ph-review");
          review.onmousedown=approve.onmousedown;
          promptAction("Members changed",review);
        }else{
          const focused=note.contains(document.activeElement)&&document.activeElement.matches(".ph-review");
          show();
          if(focused)jumpTo(message,el);
        }
      }else if(item?.standalone){
        const target=panel.id+":0";
        promptAction(item.error,action("Review as channel post",e=>{
          if(item!==drafts.get(key)||panel.room!==group||!session()||channel(panel.id)?.revision!==group.revision)return;
          if(drafts.has(target)){
            note.textContent=item.error+" Finish your existing channel draft first.";
            return;
          }
          // The destination changes only after the reader accepts leaving the thread.
          if(!choose(main.id===panel.id?main:chat(panel.id),e))return;
          drafts.set(target,{body:item.body,revision:item.revision,mentions:item.mentions,audience:item.audience,...(documents.length?{files:documents}:{})});
          forget(key);
          main.sync();
        }));
      }else if(error)note.textContent=error;
      else note.textContent=item?.error||"";
      // Move focus before disabling the editor. Otherwise a later keystroke
      // in the message list can still edit the re-enabled field.
      if(park)note.focus({preventScroll:true});
      draft.disabled=!!pending;
      checkJump(el);
      mention.hidden=!agents().length;mention.disabled=!!pending;
      send.disabled=!size&&!documents.length||!!error||!!pending||!!changed||!!item?.standalone||documents.some(f=>f.failed);
      fileDraft.draw();resize();
    }
    async function submit(retry){
      // A membership refresh detaches the editor while checking access.
      // Settle only the exact draft that started this request.
      const destination=key,item=drafts.get(destination);
      if(!item||item.sending||!panel.room||!session())return;
      if(retry?item.request!==retry:item.request||send.disabled)return;
      const visit=epoch;
      const selected=retry?[]:mentions.selected(msg=>{item.error=msg;sync();draft.focus();});
      if(selected===null)return;
      const documents=item.files||[];
      const body=trimUnicodeWhitespace(item.body)||attachmentCaption(documents);
      const request=retry??{group_id:panel.id,revision:item.revision,request_id:crypto.randomUUID(),
        body,...(selected.length?{mentions:selected}:{}),...(panel.thread?{reply_to:panel.root}:{}),
        ...(documents.length?{files:documents.map(f=>f.id)}:{})};
      // The submitting control is disabled or replaced while delivery is
      // pending. Keep the keyboard in this composer until the user leaves.
      const keyboard=el.contains(document.activeElement)&&document.activeElement.matches(":focus-visible");
      item.request=request;item.sending=true;sync(keyboard);
      let dispatched=!!retry;
      try{
        if(!retry&&documents.length){
          const valid=()=>isCurrent(visit)&&item===drafts.get(destination)&&item.request===request&&
            channel(panel.id)?.revision===request.revision&&documents.every(f=>!f.failed);
          if(!await uploadAttachments(documents,valid,async body=>{
            try{return await api("channel-upload",{group_id:panel.id,...body});}
            catch(error){if(error.status===409){const f=documents.find(f=>f.id===body.id);if(f){f.id=crypto.randomUUID();f.next=0;}}throw error;}
          },
            message=>{if(valid())note.textContent=message;})||!valid())throw Error("Review your draft before sending.");
        }
        dispatched=true;
        if(!retry&&documents.length)note.textContent="Sending…";
        const receipt=await api("channel-post",request);
        if(!receipt.event_id)throw Error("Missing receipt");
        if(!isCurrent(visit)||item!==drafts.get(destination))return;
        forget(destination);
        panel.posted();
      }catch(error){
        if(!isCurrent(visit)||item!==drafts.get(destination))return;
        item.sending=false;
        // Only a refusal issued after the server checks the original receipt
        // can unlock an uncertain send. An untyped conflict proves nothing.
        const unavailable=!!request.reply_to&&error.status===409&&error.code==="thread_unavailable";
        const staleAudience=error.status===409&&error.code==="audience_changed";
        if(!dispatched||unavailable||staleAudience||!retry&&[400,403,404,409,422].includes(error.status)){
          if(!retry&&error.code==="expired")for(const f of documents)f.next=0;
          item.staleAudience=staleAudience;
          item.request=null;
          item.standalone=unavailable;
          item.review=error.status===409&&!item.standalone;

          // The audience review owns this refusal. A second copy would
          // resurface after the sender had already approved the recipients.
          item.error=staleAudience?"":error.message||"Check your message and try again.";
        }
      }
      const resume=keyboard&&key===destination&&document.activeElement===note&&!document.hidden&&
        (landing?.composer===el||fullyVisible(note));
      main.sync?.();detail?.sync?.();
      if(resume&&!draft.disabled)restoreRowFocus(draft,true);
      await refresh();
    }
    return {el,box,attach:fileDraft.attach,skip:shortcut,sync,reset,watch,pause};
  }

  let retryPane;
  function setRetryPending(button,pending){
    // Preserve focus, but a press belongs to the action available at press time.
    setButtonDestination(button,pending?null:"retry");
    if(pending)button.setAttribute("aria-disabled","true");
    else button.removeAttribute("aria-disabled");
  }
  async function refresh(){
    if(!session()){clear();return;}
    const serial=++readNumber,visit=epoch;
    if(!space.isConnected){
      // Clear ends the old directory reader lifetime. Re-arm the same
      // passive list only for this new mounted workspace.
      directoryReader=watchDirectoryReader(list);
      // A retry may already own the neutral status. Do not detach it.
      if(!notice.isConnected)root.append(notice);
      root.append(space,viewport);
      showProgress(notice,"Loading workspace…","Still loading workspace…",{announce:false});space.hidden=true;
      compact.addEventListener("change",layout);
      detailOnly.addEventListener("change",handoffDetailFocus);
      root.addEventListener("focusin",trackBox);
      root.addEventListener("scrollend",mainHandoffScrollEnd,{capture:true,passive:true});
      mainHandoffMotion=watchMainHandoff();
      root.addEventListener("scroll",taskAnchorMotion,{capture:true,passive:true});
      root.addEventListener("focusout",taskAnchorMotion,true);
      window.addEventListener("scroll",trackBox);
      document.addEventListener("scrollend",scrollEnded);
      window.addEventListener("wheel",trackWheel,{passive:true});
      window.addEventListener("resize",fitWorkspace);
      window.visualViewport?.addEventListener("resize",fitField);
      document.addEventListener("visibilitychange",checkPreview);
      for(const el of document.querySelectorAll("body > header,#alert"))mast.observe(el);
      fit();
    }
    const path=wanted,cursor=path.at(-1);
    // Keep the exact Retry and its focus while this read owns recovery.
    // An ordinary poll may already be checking the same requested page.
    const retry=notice.querySelector("button");
    if(retry&&retry.getAttribute("aria-disabled")!=="true"){
      setRetryPending(retry,true);
      const progress=showProgress(node("span"),"Checking your workspace…","Still checking your workspace…",{announce:false});
      notice.firstChild.replaceWith(progress);
    }
    let next;
    try{
      next=cursor?await api("channel-list",null,"&before="+encodeURIComponent(cursor)):await api("channel-list");
    }catch(error){
      if(serial!==readNumber||!isCurrent(visit))return;
      closePreview();
      const active=document.activeElement,owned=root.contains(active)||portraits.contains(active);
      const reveal=owned&&elementPlacement(active)?.full;
      if([401,403].includes(error.status)){
        retryPane=null;
        clear();root.append(notice);notice.textContent="This workspace is unavailable.";
        // Only the retired workspace's current keyboard stop belongs to
        // this terminal notice. A newer outside focus remains current.
        if(owned&&document.activeElement===document.body){
          notice.tabIndex=-1;focusNavigation(notice,!!reveal);
        }
      }else if(!notice.querySelector("button")){
        // Keep the same retry through failed polls. The warning takes
        // space from the panes and can clip a previously visible control.
        const active=document.activeElement;
        retryPane=[sidebar,side,base].find(pane=>pane.contains(active));
        const reveal=retryPane&&elementPlacement(active)?.full&&
          !(list.contains(active)&&directoryReader.moved(active));
        const retry=button("ph-inline","Try again",()=>{
          if(retry.getAttribute("aria-disabled")!=="true")refresh();
        });
        setRetryPending(retry,false);
        notice.replaceChildren("Couldn’t update your workspace. ",retry);
        if(reveal&&!elementPlacement(active)?.full)active.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
      }else{
        // Repeated failure restores the same action, without replacing the
        // keyboard stop that a previous recovery had temporarily disabled.
        const retry=notice.querySelector("button");
        notice.firstChild.replaceWith(document.createTextNode("Couldn’t update your workspace. "));
        setRetryPending(retry,false);
        if(active===retry&&reveal)focusNavigation(retry);
      }
      return;
    }
    if(serial!==readNumber||!isCurrent(visit))return;
    if(overview&&next.id!==overview.id){clear();return refresh();}
    const beforeRecovery=document.activeElement;
    // A compact guest header can retire as the workspace becomes visible.
    // Sample the exact visible focus before that CSS transition.
    const headerFocus=space.hidden&&beforeRecovery?.closest("body > header")&&
      elementPlacement(beforeRecovery)?.visible?beforeRecovery:null;
    const retryFocused=notice.contains(beforeRecovery);
    const revealRetry=retryFocused&&elementPlacement(beforeRecovery)?.full;
    notice.replaceChildren();notice.removeAttribute("tabindex");space.hidden=false;
    const previousMembers=directoryMembers;
    overview=next;pages=path;directoryMembers=new Map(overview.members.map(p=>[p.id,p]));
    // A linked read has no mounted reader yet to invalidate its pending page.
    // Withdraw it on the same roster loss, even if the room revision is unchanged.
    if(openingLink&&!waitingLink&&!openingLink.signal.aborted&&lostMembers(previousMembers))openingLink.abort("roster");
    portraits.update();
    refreshDirectoryNames();channelLabels=channelDisambiguators(overview.channels);
    // Keep exact identity across filtered directory and member-specific task
    // views, using only the current authorized page.
    taskMarks=identitySuffixes((overview.tasks||[]).map(({key,title})=>({id:key,title})),
      row=>row.title,row=>row.id);
    apps()?.workspace({space,sidebar,side,list});
    if(open?.file)checkPreview();
    // Capture the current keyboard stop in a pane that is being withdrawn,
    // before hiding or replacing it. The response owns only this exact
    // retired target, never a later directory or composer selection.
    const active=document.activeElement,focusedPane=[main,detail].find(pane=>pane?.el.contains(active));
    const retiringDetail=[detail,...stack].some(d=>d?.type==="chat"&&!channel(d.id));
    const withdrawn=focusedPane&&(main?.type==="chat"&&!channel(main.id)||
      focusedPane===detail&&retiringDetail);
    const revealWithdrawn=withdrawn&&elementPlacement(active)?.full;
    // If a channel disappears, no stale posts, queued sends or thread previews survive.
    for(const key of drafts.keys())if(!channel(Number(key.split(":")[0])))forget(key);
    if(!main||main.id&&!channel(main.id)||main.type==="tasks"&&!overview.tasks||
       main.type==="empty"&&(overview.channels.length||overview.tasks)){
      detail=null;stack=[];
      main=overview.channels.length?chat(overview.channels[0].id):info(overview.tasks?"tasks":"empty");
    }
    if(retiringDetail){detail=null;stack=[];}
    let returnToChannel;
    if(detail?.type==="people"&&main.room?.revision!==channel(main.id)?.revision){
      if(detail.el.contains(document.activeElement))returnToChannel=main;
      detail=null;
    }
    apps()?.changed(appStamp());
    const view=open;
    // The People panel closes before the replacement channel header arrives.
    // Keep focus in its named region unless the reader chooses another target.
    const pending=layout();
    // The successful read retires Try again. Return only its own focus
    // to a safe place in the original pane, or a visible one after rotation.
    if(retryFocused&&[document.body,notice].includes(document.activeElement)){
      const pane=[retryPane,side,base,sidebar].find(el=>el?.getClientRects().length);
      focusNavigation(pane===sidebar?input:pane?.querySelector(".ph-heading h2"),!!revealRetry);
    }
    // A connected header button may be hidden by compact recovery rather
    // than removed. Preserve still-visible outside focus and any new stop.
    if(headerFocus?.isConnected&&!headerFocus.getClientRects().length&&
       [document.body,headerFocus].includes(document.activeElement)){
      const heading=[base.querySelector("#ph-current"),side.querySelector(".ph-heading h2")]
        .find(el=>el?.getClientRects().length);
      focusNavigation(heading);
    }
    if(returnToChannel&&document.activeElement===document.body)base.focus({preventScroll:true});
    if(withdrawn&&!active.isConnected&&document.activeElement===document.body&&!menu){
      const heading=[base.querySelector("#ph-current"),side.querySelector(".ph-heading h2")]
        .find(el=>el?.getClientRects().length);
      focusNavigation(heading,!!revealWithdrawn);
    }
    await pending;
    if(returnToChannel===main&&serial===readNumber&&isCurrent(visit)&&!detail&&!menu&&document.activeElement===base){
      const heading=base.querySelector("#ph-current");
      heading.tabIndex=-1;
      restoreRowFocus(heading,true);
    }
    if(view&&serial===readNumber&&isCurrent(visit))await verifyPreview(view);
    if(drafts.size&&serial===readNumber&&isCurrent(visit))await checkDrafts(visit);
    if(waitingLink&&serial===readNumber&&isCurrent(visit)&&!document.hidden)await openChatLink(waitingLink);
  }
  return {refresh,clear,clearLink,queueChatLink,openChatLink,bindApps,appChanged,hasDraft:()=>drafts.size>0};
}
