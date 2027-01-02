import {node,citation,citationURL,showProgress,watchReaderScroll,renderedEndGap,elementPlacement,fullyInReader,memberDisplayName,visibleName,identitySuffixes} from "./ui.js";
import {mediaViewer,validMedia,isDocument} from "./media.js";

const categories={media:"Files & media",links:"Links"};
// Local dispatch order shared with the conversation reader; no wall clock.
let readOrder=0;
export const conversationReadOrder=()=>++readOrder;
const positive=value=>Number.isSafeInteger(value)&&value>0;
const endings={"image/jpeg":"jpg","audio/mpeg":"mp3","audio/mp4":"m4a","video/quicktime":"mov"};

// A link list can be read independently of the surrounding message buttons.
// Keep one marker per exact destination across the shelf, even if two
// messages list the same lookalike links in opposite orders.
function linkLabelChanges(links){
  const choices=links.map(row=>row.shelfTime);
  if(choices.length<2)return [];
  const initial=new Map(choices.filter(link=>link.marker).map(link=>[link.id,link.marker]));
  const used=new Set(initial.values());
  let ordinal=0;
  function nextLabel(){
    let label;
    do{label="Link "+(++ordinal);}while(used.has(label));
    return label;
  }
  const marks=identitySuffixes(choices,link=>link.raw,nextLabel,{
    initial,labels:(link,mark)=>[[link.host,link.raw,mark].filter(Boolean).join(" ")]
  });
  return choices.filter(link=>marks.has(link.id)&&link.marker!==marks.get(link.id))
    .map(link=>[link,marks.get(link.id)]);
}

function button(cls,text){
  const b=node("button",cls,text);
  b.type="button";
  return b;
}

function save(title,filename,source){
  const b=button("shelf-save","↓");
  b.title=b.ariaLabel="Download "+title;
  let loading=false;
  b.onclick=async()=>{
    if(loading||b.disabled||!b.isConnected)return;
    // Keep the exact keyboard launcher focused while its original read
    // is in flight. Repeated activation is guarded without disabling it.
    loading=true;b.setAttribute("aria-disabled","true");
    b.title=b.ariaLabel="Downloading "+title;
    try{
      const url=await source();
      if(!url||!b.isConnected)return;
      const a=node("a");
      a.href=url;a.download=filename;
      a.click();
      b.textContent="↓";b.title=b.ariaLabel="Download "+title;
    }catch{
      if(b.isConnected){b.textContent="↻";b.title=b.ariaLabel="Retry download "+title;}
    }finally{
      loading=false;b.removeAttribute("aria-disabled");
      if(b.ariaLabel==="Downloading "+title)b.title=b.ariaLabel="Download "+title;
    }
  };
  return b;
}

function validate(data,thread,category,before){
  if(data?.thread!==thread||data.category!==category||!Array.isArray(data.items)||
     data.before!==0&&(!positive(data.before)||before&&data.before>=before))throw Error();
  let last=before;
  for(const item of data.items){
    if(!positive(item.id)||last&&item.id>=last||data.before>item.id||
       typeof item.member_id!=="string"||!item.member_id||!Number.isFinite(item.created_at)||
       category==="media"&&!Array.isArray(item.media)||category==="links"&&!Array.isArray(item.links))throw Error();
    last=item.id;
  }
}

// One authenticated page at a time. A change of chat, category or page
// releases every frame. A refresh keeps unchanged players in the DOM.
export function threadFiles({root,api,name,jump}){
  const shell=node("div","thread-shelf"),tabs=node("div","shelf-tabs"),panel=node("div","shelf-panel");
  const list=node("div","shelf-list"),status=node("small","shelf-status"),nav=node("div","shelf-nav");
  const older=button("shelf-older","Earlier"),newer=button("shelf-newer","Newer"),retry=button("shelf-retry","Retry");
  const keys=Object.keys(categories);
  let thread="",category="",pages=[],next=0,scope,busy=false,again=false,entries=new Map(),readerFocus,explicitTab;
  let pendingRead=null;
  const observed=new Map(),sourceKey=item=>JSON.stringify([item.id,item.member_id,item.created_at]);
  const displayAuthor=(item,readAt)=>{
    const fact=observed.get(sourceKey(item));
    return item.member_id==="owner"?"You":
      memberDisplayName((fact&&fact.at>readAt?fact.byline:item.byline)||name(item.member_id));
  };
  function pruneObserved(){
    const displayed=new Map([...entries.values()].map(row=>[sourceKey(row.source),row.source.readAt]));
    for(const [key,fact] of observed)
      if(fact.at<=(pendingRead??Infinity)&&fact.at<=(displayed.get(key)??Infinity))observed.delete(key);
  }
  const request=(op,body,query="")=>api(op,body,query,false,scope.signal);
  const viewer=mediaViewer(request,null,{root:null,readOnly:true,retirePhoto(control){
    // Only an exact modal source being retired calls this. Reuse the
    // shelf's normal reader parking and respect a newer focus during read.
    if(!entryControl(control))return;
    if(document.activeElement!==control)control.focus({preventScroll:true});
    parkReaderFocus(control);
  }});
  tabs.setAttribute("role","tablist");tabs.ariaLabel="Shared files and links";
  panel.id=(root.id||"thread-files")+"-page";panel.setAttribute("role","tabpanel");
  status.setAttribute("role","status");
  for(const key of keys){
    const tab=button("shelf-tab",categories[key]);
    tab.id=panel.id+"-"+key;tab.dataset.category=key;
    tab.setAttribute("role","tab");tab.setAttribute("aria-controls",panel.id);
    tab.onclick=event=>select(key,event.isTrusted?tab:null);
    tab.addEventListener("blur",()=>{if(explicitTab===tab)explicitTab=null;});
    tab.onkeydown=event=>{
      if(event.altKey||event.ctrlKey||event.metaKey||event.shiftKey)return;
      const i=keys.indexOf(key),step=getComputedStyle(tabs).direction==="rtl"?-1:1;
      const target={ArrowLeft:(i-step+keys.length)%keys.length,ArrowRight:(i+step+keys.length)%keys.length,Home:0,End:keys.length-1}[event.key];
      if(!Number.isInteger(target))return;
      event.preventDefault();const chosen=tabs.children[target];chosen.focus();select(keys[target],event.isTrusted?chosen:null);
    };
    tabs.append(tab);
  }
  nav.append(newer,retry,older);
  panel.append(list,status,nav);shell.append(tabs,panel);
  // Park only before a focused eligible control disappears or is disabled,
  // and never restore it after the reader moves elsewhere.
  function fullyVisible(el){return fullyInReader(el,root);}
  function clearReaderFocus(){
    if(readerFocus){
      panel.removeEventListener("blur",readerFocus.moved);
      window.removeEventListener("resize",readerFocus.resized);
      readerFocus.reader.close();
    }
    readerFocus=null;panel.removeAttribute("tabindex");
  }
  // Every category gives each entry a link back to its message.
  const entryControl=control=>list.contains(control)&&(
    control.matches(".shelf-jump")||
    category==="links"&&control.matches(".shelf-link")||
    category==="media"&&control.matches(".preview,.document-open,.shelf-save,audio,video"));
  const pagerControl=control=>[older,newer,retry].includes(control);
  const paneLimit=()=>Math.max(0,root.scrollHeight-root.clientHeight);
  const panePosition=()=>({scroll:root.scrollTop,limit:paneLimit(),viewport:[innerWidth,innerHeight,root.clientWidth,root.clientHeight].join(":")});
  // An oversized entry may already be readable while Tab is held. Track
  // actual reader gestures from focus arrival, before keyup fixes the
  // final position of the browser's own focus scroll.
  let entryVisit,entryTab;
  const entryMotion=watchReaderScroll({events:root,position:()=>root.scrollTop,limit:paneLimit,
    focused:()=>entryControl(document.activeElement)?document.activeElement:null,
    accepts:(event,_control,dir,from,sample)=>{
      // The compositor can deliver the scroll sample before the wheel.
      if(entryTab&&sampledWheel(event,from,sample)&&Math.sign(sample.to-sample.from)===dir)entryTab.wheel=event;
      return true;
    }});
  document.addEventListener("keydown",event=>{
    entryTab=shell.isConnected&&event.isTrusted&&event.key==="Tab"&&!event.altKey&&!event.ctrlKey&&!event.metaKey?
      {event,scroll:root.scrollTop,moved:false}:null;
  },true);
  root.addEventListener("focusin",event=>{
    // A later focus change during the same keypress ends the visit.
    if(entryTab)entryTab.control=entryTab.control===undefined?event.target:null;
  });
  const tabbedEntry=(start,control)=>start&&start.control===control&&start.event.target!==control&&
    !start.event.defaultPrevented&&entryControl(control)&&control.matches(":focus-visible")&&
    !entryMotion.snapshot()&&(!start.wheel||start.wheel.defaultPrevented);
  function clearEntryVisit(){entryVisit=null;}
  root.addEventListener("focusout",clearEntryVisit);
  root.addEventListener("scroll",()=>{
    if(entryTab&&root.scrollTop!==entryTab.scroll)entryTab.moved=true;
    if(entryVisit&&root.scrollTop!==entryVisit.scroll)clearEntryVisit();
  },{passive:true});
  root.addEventListener("keyup",event=>{
    const control=document.activeElement,start=entryTab;entryTab=null;
    if(!event.isTrusted||event.key!=="Tab"||!start)return;
    // A poll can retire a partially visible result while Tab is down.
    // Only its unchanged, still-focused replacement owns the release.
    if(readerFocus?.release===start&&control===panel){readerFocus.reveal=true;return;}
    if(entryVisit?.release===start){
      const visit=entryVisit;clearEntryVisit();
      if(visit.control===control&&visit.scroll===root.scrollTop&&control.matches(":focus-visible"))
        revealReaderControl(control);
      return;
    }
    if(!tabbedEntry(start,control))return;
    clearEntryVisit();
    if(fullyVisible(control))return;
    // Native Tab can focus an entry before its default scroll. Finish only
    // that unchanged keyboard placement, even before it enters the pane.
    if(!start.moved&&root.scrollTop===start.scroll)
      control.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
    if(fullyVisible(control)||!elementPlacement(control)?.visible)return;
    entryVisit={control,scroll:root.scrollTop};
  });
  const currentEntryVisit=control=>entryVisit?.control===control&&!entryVisit.release&&entryVisit.scroll===root.scrollTop&&
    !entryMotion.focused()&&elementPlacement(control)?.visible;
  // A resize can hide a focused page button without the reader moving.
  // Follow it only for this focus lifetime, using the same scroll and
  // resize-clamp rules as the pending read.
  let pagerView,pagerWatch;
  const pagerPosition=control=>({control,reveal:true,...panePosition()});
  function samplePager(){
    const control=document.activeElement;
    if(!pagerControl(control))return;
    if(fullyVisible(control))pagerView=pagerPosition(control);
    else if(pagerView?.control===control)rememberPanePosition(pagerView);
    else pagerView=null;
  }
  nav.addEventListener("focusin",event=>{
    // Enter may arrive before the browser scrolls a newly focused button
    // into view. Track this position so a later reader move still wins.
    pagerView=pagerPosition(event.target);
    if(pagerWatch)return;
    pagerWatch=new AbortController();
    const options={passive:true,signal:pagerWatch.signal};
    root.addEventListener("scroll",samplePager,options);
    window.addEventListener("resize",samplePager,options);
  });
  nav.addEventListener("focusout",clearPager);
  function clearPager(){
    pagerWatch?.abort();pagerWatch=null;pagerView=null;
  }
  function parkReaderFocus(control,explicitReveal=false){
    if(document.activeElement!==control||
       !pagerControl(control)&&!entryControl(control))return;
    clearReaderFocus();
    const parked={control,category,reveal:explicitReveal||fullyVisible(control)||currentEntryVisit(control),...panePosition(),clampEnd:null,
      moved:()=>{if(readerFocus===parked)clearReaderFocus();},
      resized:()=>{
        if(readerFocus!==parked)return;
        const next=panePosition();
        if(next.viewport!==parked.viewport)rememberPanePosition(parked,next);
      }};
    if(!parked.reveal&&tabbedEntry(entryTab,control)&&elementPlacement(control)?.visible)parked.release=entryTab;
    panel.tabIndex=-1;panel.focus({preventScroll:true});
    if(document.activeElement!==panel){clearReaderFocus();return;}
    readerFocus=parked;panel.addEventListener("blur",parked.moved);
    parked.reader=watchReaderScroll({events:root,focused:()=>readerFocus===parked&&document.activeElement===panel?panel:null,
      position:()=>root.scrollTop,limit:paneLimit,accepts:(event,_row,dir,from,sample)=>acceptReaderGesture(parked,event,dir,from,sample),
      sampled:sample=>sampleReaderScroll(parked,sample)});
    window.addEventListener("resize",parked.resized,{passive:true});
    return parked;
  }
  function rememberPanePosition(parked,next=panePosition()){
    parked.outward=null;
    // After a resize clamps the pane, the browser can keep it pinned to
    // the bottom when the viewport changes back. Require the recorded
    // clamp and an exact new end. Any reader motion still wins.
    const same=next.scroll===parked.scroll;
    const shrank=parked.scroll>next.limit&&next.scroll<parked.scroll&&Math.abs(next.scroll-next.limit)<=1;
    const stayedAtEnd=parked.clampEnd===parked.limit&&Math.abs(parked.scroll-parked.limit)<=1&&
      next.limit>parked.limit&&next.scroll===next.limit;
    const clamp=next.viewport!==parked.viewport&&(shrank||stayedAtEnd);
    if(parked.readerMoved||!(same||clamp))parked.reveal=parked.followPager=false;
    parked.clampEnd=parked.reveal&&(clamp||same&&next.viewport===parked.viewport&&next.limit===parked.clampEnd)?next.limit:null;
    Object.assign(parked,next);
  }
  function atClampedEnd(parked,next){
    return parked.clampEnd!==null&&next.viewport===parked.viewport&&next.limit===parked.clampEnd&&
      Math.abs(parked.scroll-next.limit)<=1&&Math.abs(next.scroll-next.limit)<=1;
  }
  function adoptBoundaryRounding(parked,next){
    const step=parked.scroll-next.scroll;
    if(!atClampedEnd(parked,next)||step<=0||step>1)return;
    // CSSOM scrollHeight/clientHeight round separately. Treat a step
    // closer to the unrounded rendered end as reaching the boundary,
    // not as departing from it. A near-end step away is different.
    const gap=renderedEndGap(root,shell);
    if(gap===null)return;
    if(Math.abs(gap)<Math.abs(gap-step))parked.scroll=next.scroll;
    // A later rebound to the same offset must not erase a sampled departure.
    else if(Math.abs(gap)>Math.abs(gap-step))parked.reveal=parked.followPager=false;
  }
  const boundaryWheelWindow=500; // Same bounded wheel-motion window as watchReaderScroll.
  function sampledWheel(event,from,sample){
    return event.type==="wheel"&&sample?.to===from&&from===root.scrollTop&&
      event.timeStamp<sample.stamp&&sample.stamp-event.timeStamp<=boundaryWheelWindow;
  }
  function acceptReaderGesture(parked,event,dir,from,sample){
    // A trusted outward wheel at a resize clamp can round backwards one
    // CSS pixel. The compositor may move before or after wheel delivery.
    // Apply the same boundary policy to an already sampled raw move only
    // if input creation preceded that exact sample; ordering is not proof of cause.
    parked.outward=null;
    if(parked.clampEnd===null||!(dir>0)||event.defaultPrevented)return true;
    const next=panePosition();
    if(!atClampedEnd(parked,next))return true;
    const origin=from===parked.scroll;
    const delayedWheel=sample?.from===parked.scroll&&sampledWheel(event,from,sample);
    if(origin&&next.scroll===parked.scroll&&event.type==="wheel")parked.outward=event;
    else if(origin||delayedWheel)adoptBoundaryRounding(parked,next);
    return true;
  }
  function sampleReaderScroll(parked,sample){
    // If wheel delivery preceded its native default scroll, consume just
    // the next changed sample within the shared wheel-motion window. A
    // canceled gesture, different offset/geometry or unsampled raw change
    // cannot qualify.
    const wheel=parked.outward;parked.outward=null;
    if(!wheel||wheel.defaultPrevented||!sample||sample.from!==parked.scroll||
       sample.stamp<wheel.timeStamp||sample.stamp-wheel.timeStamp>boundaryWheelWindow)return;
    const next=panePosition();
    if(sample.to===next.scroll)adoptBoundaryRounding(parked,next);
  }
  function rememberReaderScroll(){
    if(!readerFocus)return;
    // A genuine reader move still counts when the reader returns to the
    // starting offset before this delayed response. Let layout anchor or
    // clamp the pane naturally rather than imposing the prior reveal.
    if(readerFocus.reader.snapshot())readerFocus.readerMoved=true;
    rememberPanePosition(readerFocus);
  }
  function revealReaderControl(target){
    // Both immediate restoration and a held Tab release own this scroll.
    if(fullyVisible(target)&&(!pagerControl(target)||elementPlacement(target)?.full))return;
    // Nearest can leave the center of a tall control outside the reader.
    const area=elementPlacement(target);
    const oversized=area&&area.rect.height>area.clip.bottom-area.clip.top;
    target.scrollIntoView({block:oversized?"center":"nearest",inline:"nearest",behavior:"instant"});
    if(!pagerControl(target)||document.activeElement!==target)return;
    // Nearest can round a fitting button past the pane or a clipping ancestor.
    const placement=elementPlacement(target);
    if(!placement)return;
    const {rect:r,clip:{top,bottom}}=placement;
    const delta=r.top<top?Math.floor(r.top-top):r.bottom>bottom?Math.ceil(r.bottom-bottom):0;
    if(r.height<=bottom-top&&delta&&Math.abs(delta)<=1)root.scrollTop+=delta;
    // Keep our own landing as the origin for an oversized Retry.
    // Only a subsequent reader move should abandon the next reveal.
    if(placement.visible)pagerView=pagerPosition(target);
  }
  function restoreReaderFocus(){
    const parked=readerFocus,owned=parked&&category===parked.category&&document.activeElement===panel&&panel.isConnected;
    clearReaderFocus();if(!owned)return;
    const available=el=>el.isConnected&&!el.disabled&&!el.hidden&&el.getClientRects().length>0;
    const control=parked.control;
    const target=available(control)?control:available(retry)?retry:
      control===older&&available(newer)?newer:control===newer&&available(older)?older:
      tabs.querySelector('[data-category="'+parked.category+'"]');
    target.focus({preventScroll:true});
    if(document.activeElement!==target)return;
    // Restoring parked focus is not a new navigation. Carry forward
    // only the same pager's intent when the reader left it out of view.
    if(pagerView&&!parked.reveal&&!fullyVisible(target))
      pagerView.reveal=target===control&&parked.followPager;
    if(parked.reveal)revealReaderControl(target);
    else if(!parked.readerMoved&&!parked.anchored&&root.scrollTop!==parked.scroll)root.scrollTop=parked.scroll;
    if(parked.release&&parked.release===entryTab&&!parked.readerMoved&&document.activeElement===target)
      entryVisit={control:target,scroll:root.scrollTop,release:entryTab};
  }
  function dispose(focusRoot){
    scope?.abort();scope=null;busy=again=false;
    pendingRead=null;observed.clear();
    // A closing modal can return focus to its launcher during disposal.
    for(const row of entries.values())row.release?.(false,focusRoot);
    entries.clear();viewer.reset();list.replaceChildren();
  }
  function reset(focusRoot){
    entryTab=null;clearEntryVisit();clearPager();clearReaderFocus();dispose(focusRoot);thread=category="";pages=[];next=0;
    explicitTab=null;status.classList.remove("sr");status.textContent="";shell.remove();
  }
  function readingAnchor(rows){
    if(readerFocus?.reveal||root.scrollTop<=0)return;
    for(const [id,row] of entries){
      if(!elementPlacement(row)?.visible)continue;
      if(rows.has(id))return row;
      // If the clipped control's own row vanished, keep its old offset.
      if(readerFocus&&row.contains(readerFocus.control))return;
    }
  }
  function relabel(row,when,date,day,relabels,metadataRelabels){
    const media=row.mediaName;
    if(media&&media.when!==when){
      media.when=when;media.day=day(date);media.open=media.openPrefix+when;
      relabels.push([media,row.source.id]);
    }
    const metadata=row.shelfTime;
    if(metadata&&metadata.when!==when){
      metadata.when=when;metadataRelabels.push([metadata,row.source.id]);
    }
  }
  // Each pass picks up timezone changes. Only new or changed media
  // captions need a day label, and they can all share one formatter.
  function dayFormatter(){
    const dayOptions={day:"numeric",month:"short"};
    let formatDay;
    return date=>Number.isFinite(date.getTime())?(formatDay??=new Intl.DateTimeFormat([],dayOptions).format)(date):date.toLocaleDateString([],dayOptions);
  }
  function render(items,readAt=conversationReadOrder()){
    rememberReaderScroll();
    const rows=new Map(),knownNames=new Map([...entries.values()].map(row=>row.mediaName).filter(Boolean).map(row=>[row.identity,row]));
    const usedNames=new Set([...knownNames.values()].map(row=>row.filename));
    const relabels=[],metadataRelabels=[],day=dayFormatter();
    for(const item of items){
      if(item.held||item.simulated)continue;
      const author=displayAuthor(item,readAt);
      const date=new Date(item.created_at*1000),when=author+" · "+date.toLocaleString();
      function card(identity,build){
        const id=JSON.stringify([item.id,item.member_id,item.created_at,identity]);
        if(rows.has(id))return;
        const row=entries.get(id)||node("article","shelf-entry");
        rows.set(id,row);
        // Local time or the byline can change while the exact media and reader stay put.
        row.source={id:item.id,member_id:item.member_id,created_at:item.created_at,readAt};
        relabel(row,when,date,day,relabels,metadataRelabels);
        if(entries.has(id))return;
        row.dataset.event=item.id;
        const footer=node("div","shelf-meta");
        const back=button("shelf-jump",category==="media"?day(date):when);
        back.title=back.ariaLabel="Go to message #"+item.id+" · "+when;
        back.onclick=()=>{if(list.contains(row))jump(item.id);};
        if(category!=="media")row.shelfTime={back,when};
        footer.append(back);build(row,footer);row.append(footer);
      }
      if(category==="media"){
        for(const [index,file] of item.media.entries()){
          if(!validMedia(file))continue;
          if(isDocument(file)){
            card([file.id,file.mime,file.size,file.filename,file.sha256],(row,footer)=>{
              const frame=viewer.render(item,file),back=footer.firstElementChild;
              back.textContent=when+" · Message #"+item.id;
              back.title=back.ariaLabel="Go to message #"+item.id+" · "+when;
              row.shelfTime={back,when,marked:true};
              row.append(frame);row.release=frame.release;row.fileId=file.id;
            });
            continue;
          }
          card([file.id,file.mime,file.size],(row,footer)=>{
            const [kind,subtype]=file.mime.split("/"),ext=endings[file.mime]||subtype;
            const frame=viewer.render(item,file);
            const title=kind==="image"?"photo":kind;
            const openPrefix=(kind==="image"?"Open ":"Play ")+title+" · ",open=openPrefix+when;
            const size=file.size<1048576?Math.ceil(file.size/1024)+" KiB":(file.size/1048576).toFixed(1)+" MiB";
            const caption=title+" · "+size;
            // A retained file keeps the exact generated name captured by
            // its existing download closure even if a sibling disappears.
            const identity=JSON.stringify([item.id,item.member_id,item.created_at,file.id,file.mime,file.size]);
            const prior=knownNames.get(identity);
            let ordinal=index+1,filename=prior?.filename;
            if(!filename){
              do{filename="attachment-"+item.id+"-"+ordinal+"."+ext;ordinal++;}while(usedNames.has(filename));
              usedNames.add(filename);
            }
            const back=footer.firstElementChild;
            row.mediaName={identity,open,openPrefix,when,download:"Download "+caption,filename,back,
              day:back.textContent,audio:kind==="audio",marked:prior?.marked,setOpenLabel:frame.setOpenLabel};
            if(prior?.marked)back.textContent=row.mediaName.day+" · "+filename.slice("attachment-".length);
            frame.setOpenLabel(open+" · "+filename,filename);
            back.title=back.ariaLabel+" · "+filename;back.ariaLabel=back.title;
            footer.append(save(caption+" · "+filename,filename,frame.original));
            row.append(frame);row.release=frame.release;row.fileId=file.id;
          });
        }
      }else{
        for(const raw of item.links){
          const url=citationURL(raw);
          if(!url)continue;
          card(url.href,row=>{
            const a=citation(raw);
            a.className="shelf-link";
            const host=url.host+" ↗";
            Object.assign(row.shelfTime,{raw,id:url.href,anchor:a,host});
            a.replaceChildren(node("strong","",host),node("small","",raw));
            row.append(a);
          });
        }
      }
    }
    return applyRows(rows,relabels,metadataRelabels);
  }
  // A copied passage belongs to its exact visible Links text, not a later
  // caption with the same row or URL key. Native Ranges can silently include
  // changed interior text even while their endpoints and focus stay intact.
  function linkPassage(){
    if(category!=="links")return;
    const selection=document.getSelection();
    if(selection?.rangeCount!==1||!selection.toString()||
       !list.contains(selection.anchorNode)||!list.contains(selection.focusNode))return;
    const range=selection.getRangeAt(0),copy=selection.toString();
    const backward=selection.anchorNode===range.endContainer&&selection.anchorOffset===range.endOffset;
    function pieces(r){
      const out=[],walker=document.createTreeWalker(list,NodeFilter.SHOW_TEXT);
      for(let n=walker.nextNode();n;n=walker.nextNode())if(r.intersectsNode(n)){
        const from=n===r.startContainer?r.startOffset:0,to=n===r.endContainer?r.endOffset:n.length;
        if(to>from)out.push([n,from,to,n.data.slice(from,to)]);
      }
      return out;
    }
    const prior=pieces(range);
    if(!prior.length)return;
    // Retain the original exact boundary. An empty edge of a changed
    // caption can instead map to its surviving caption's new text edge.
    const edge=(n,at,start)=>({n,at,parent:n.parentNode,
      zero:n.nodeType===Node.TEXT_NODE&&(start?at===n.length:at===0),
      child:n.nodeType!==Node.TEXT_NODE?n.childNodes[start?at:at-1]:null,
      length:n.nodeType===Node.TEXT_NODE?n.length:n.childNodes.length});
    const start=edge(range.startContainer,range.startOffset,true),end=edge(range.endContainer,range.endOffset,false);
    function resolve({n,at,parent,zero,child,length},first){
      if(list.contains(n)){
        if(n.nodeType===Node.TEXT_NODE)return at<=n.length?[n,at]:null;
        if(child?.parentNode===n)return [n,[...n.childNodes].indexOf(child)+(first?0:1)];
        if(at===0)return [n,0];
        if(at===length)return [n,n.childNodes.length];
        return at<=n.childNodes.length?[n,at]:null;
      }
      if(zero&&list.contains(parent)&&parent.matches(".shelf-jump,.shelf-link-key")&&
         parent.childNodes.length===1&&parent.firstChild.nodeType===Node.TEXT_NODE){
        const text=parent.firstChild;
        return [text,first?text.length:0];
      }
      return null;
    }
    return ()=>{
      // This repair follows the same synchronous redraw and focus handoff.
      // An already newer, nonempty selection outside Links is not ours.
      if(selection!==document.getSelection()||category!=="links"||
         selection.rangeCount&&(!list.contains(selection.anchorNode)||!list.contains(selection.focusNode))&&selection.toString())return;
      const a=resolve(start,true),b=resolve(end,false);
      let same=false;
      if(a&&b)try{
        const next=document.createRange();next.setStart(...a);next.setEnd(...b);
        const current=pieces(next);
        same=!next.collapsed&&current.length===prior.length&&
          current.every((part,i)=>part.every((value,j)=>value===prior[i][j]));
      }catch{}
      if(!same){selection.removeAllRanges();return;}
      const [anchor,from]=backward?b:a,[focus,to]=backward?a:b;
      if(selection.isCollapsed||selection.anchorNode!==anchor||selection.anchorOffset!==from||
         selection.focusNode!==focus||selection.focusOffset!==to||selection.toString()!==copy)
        selection.setBaseAndExtent(anchor,from,focus,to);
      if(selection.isCollapsed||selection.anchorNode!==anchor||selection.anchorOffset!==from||
         selection.focusNode!==focus||selection.focusOffset!==to||selection.toString()!==copy)selection.removeAllRanges();
    };
  }
  function applyRows(rows,relabels,metadataRelabels){
    // In the compact grid, distinguish otherwise matching open/download
    // controls with the same generated name the save handler uses. Once
    // shown, keep that file label during this visit even if a sibling leaves.
    const media=[...rows.values()].map(row=>row.mediaName).filter(Boolean),counts=new Map(),audioDays=new Map();
    for(const row of media){
      for(const label of [row.open,row.download])counts.set(label,(counts.get(label)||0)+1);
      // Audio previews all paint the same generic caption and compact day.
      // Full time and size distinguish accessible names, not visible rows.
      if(row.audio)audioDays.set(row.day,(audioDays.get(row.day)||0)+1);
    }
    const markers=media.filter(row=>!row.marked&&(counts.get(row.open)>1||counts.get(row.download)>1||
      row.audio&&audioDays.get(row.day)>1));
    // Repeated URLs can come from distinct messages. When their visible
    // author, timestamp and URL coincide, show the existing exact message
    // reference. Keep that distinction for retained rows during this visit.
    const links=[...rows.values()].filter(row=>row.shelfTime?.raw!==undefined),linkCounts=new Map();
    // Use the visible text equivalence only for collision detection.
    // Raw URL, actual href and authored source caption remain unchanged.
    const linkKey=row=>JSON.stringify([visibleName(row.shelfTime.raw),visibleName(row.shelfTime.when)]);
    for(const row of links){const key=linkKey(row);linkCounts.set(key,(linkCounts.get(key)||0)+1);}
    const linkMarkers=links.filter(row=>!row.shelfTime.marked&&linkCounts.get(linkKey(row))>1);
    const linkChanges=linkLabelChanges(links);
    const linkCaption=(metadata,event)=>metadata.when+(metadata.marked?" · Message #"+event:"");
    // An unchanged page needs no layout measurements or DOM edits.
    if(!markers.length&&!linkMarkers.length&&!linkChanges.length&&!relabels.length&&!metadataRelabels.length&&rows.size===entries.size&&[...rows.values()].every((row,i)=>list.children[i]===row))return;
    const finishPassage=linkPassage();
    const active=document.activeElement;
    if(entryControl(active)&&
       Array.from(entries).some(([id,row])=>!rows.has(id)&&row.contains(active)))parkReaderFocus(active);
    // Scrolling away from a focused control before or during a poll
    // has the same meaning. Preserve the first visible row that survives.
    const anchor=readingAnchor(rows);
    const top=anchor&&anchor.getBoundingClientRect().top;
    for(const [row,event] of relabels){
      const caption=row.day+(row.marked?" · "+row.filename.slice("attachment-".length):"");
      if(row.back.textContent!==caption)row.back.textContent=caption;
      row.back.title=row.back.ariaLabel="Go to message #"+event+" · "+row.when+" · "+row.filename;
      row.setOpenLabel(row.open+" · "+row.filename);
    }
    for(const [row,event] of metadataRelabels){
      row.back.textContent=linkCaption(row,event);
      row.back.title=row.back.ariaLabel="Go to message #"+event+" · "+row.when;
    }
    for(const row of markers){row.back.textContent=row.day+" · "+row.filename.slice("attachment-".length);row.marked=true;}
    for(const row of linkMarkers){const metadata=row.shelfTime;metadata.marked=true;metadata.back.textContent=linkCaption(metadata,row.dataset.event);}
    for(const [link,mark] of linkChanges){
      if(!link.badge){
        link.badge=node("small","shelf-link-key");link.badge.dir="ltr";link.anchor.append(link.badge);
      }
      link.marker=link.badge.textContent=mark;
    }
    for(const [id,row] of entries)if(!rows.has(id)){row.release?.(true);row.remove();}
    entries=rows;
    let i=0;
    for(const row of rows.values()){
      if(list.children[i]!==row)list.insertBefore(row,list.children[i]||null);
      i++;
    }
    if(anchor){
      if(readerFocus)readerFocus.anchored=true;
      const shift=anchor.getBoundingClientRect().top-top;
      // Native anchoring may move partway, or removing rows may briefly
      // clamp the pane before insertions. Correct only the remaining drift.
      // A fractional correction can settle one pixel later in WebKit,
      // after focus returns. Complete it in the same layout.
      if(Math.abs(shift)>1)root.scrollBy({top:Math.round(shift),behavior:"instant"});
    }
    return finishPassage;
  }
  async function load(path,keep=false,revealTarget=null,tab=null){
    if(!thread)return;
    explicitTab=tab;
    if(status.classList.contains("sr")){
      status.textContent="";status.classList.remove("sr");
    }
    const active=document.activeElement;
    const pager=pagerControl(active);
    const link=category==="links"&&!keep&&list.contains(active)&&active.matches(".shelf-link,.shelf-entry .shelf-jump");
    // A poll can disable a resized, partially visible button. Preserve
    // the next keyboard action without scrolling during the poll.
    if(keep&&pager)samplePager();
    const followPager=keep&&pager&&pagerView?.control===active&&pagerView.reveal;
    const recovering=keep&&!retry.hidden;
    const parked=pager||link?parkReaderFocus(active,active===revealTarget):null;
    if(parked)parked.followPager=followPager;
    const categoryLabel=category==="media"?"files and media":category;
    if(!keep){
      dispose();scope=new AbortController();
      pages=path;next=0;older.hidden=newer.hidden=true;
      showProgress(status,"Loading…","Still loading "+categoryLabel+"…",{announce:false});
    }else if(recovering){
      // A passive recovery owns this previously failed read. Do not leave
      // the old refusal displayed beside a temporarily hidden Retry.
      showProgress(status,"Checking "+categoryLabel+"…","Still checking "+categoryLabel+"…",{announce:false});
    }
    const current=scope,before=path.at(-1)||0,readAt=conversationReadOrder();
    pendingRead=readAt;pruneObserved();
    busy=true;retry.hidden=true;older.disabled=newer.disabled=true;
    panel.setAttribute("aria-busy","true");
    // Synchronous page teardown may clamp the pane before the read starts.
    // Only a later scroll (while parked) supersedes the original reveal intent.
    if(parked&&readerFocus===parked){Object.assign(parked,panePosition());parked.reader.reset();}
    let finishPassage;
    try{
      const data=await request("thread_files",null,"&member="+encodeURIComponent(thread)+
        "&category="+category+(before?"&before="+before:""));
      if(scope!==current||again)return;
      validate(data,thread,category,before);
      finishPassage=render(data.items,readAt);
      next=data.before;
      // The exact explicitly selected tab owns a nonempty page completion.
      // Keep the existing live root, with no new visible summary or poll echo.
      if(entries.size&&explicitTab&&document.hasFocus()&&document.activeElement===explicitTab&&
         explicitTab.dataset.category===category&&explicitTab.getAttribute("aria-selected")==="true"){
        const unit=category==="links"?(entries.size===1?"link":"links"):(entries.size===1?"attachment":"attachments");
        status.classList.add("sr");status.textContent=entries.size+" "+unit+" on this page.";
      }else status.textContent=entries.size?"":"No "+(category==="media"?"files or media":category)+(before||next?" on this page.":" yet.");
    }catch{
      if(scope!==current||again)return;
      finishPassage=render([]);next=0;
      status.textContent="Couldn’t load "+categoryLabel+".";
      retry.hidden=false;
    }finally{
      if(scope===current){
        pendingRead=null;pruneObserved();busy=false;
        // A removal can replace an unfinished read. Carry the choice
        // forward unless focus left the tab while the read was pending.
        if(again){again=false;return load(path,true,null,explicitTab);}
        explicitTab=null;
        panel.setAttribute("aria-busy","false");
        older.hidden=!next;newer.hidden=!pages.length;
        older.disabled=newer.disabled=false;
        restoreReaderFocus();finishPassage?.();
      }
    }
  }
  function select(key,tab=null){
    if(!thread||category===key)return;
    // Like paging, a trusted category choice owns focus even when the
    // browser does not focus buttons on a pointer click.
    tab?.focus({preventScroll:true});
    clearReaderFocus();category=list.dataset.category=key;
    for(const tab of tabs.children){
      const active=category===tab.dataset.category;
      tab.setAttribute("aria-selected",String(active));tab.tabIndex=active?0:-1;
      if(active)panel.setAttribute("aria-labelledby",tab.id);
    }
    return load([],false,null,tab);
  }
  function turnPage(event,path){
    // WebKit doesn't focus buttons on click. Give explicit page actions
    // the same focus handoff for touch, mouse and keyboard.
    const trigger=event?.isTrusted?event.currentTarget:null;
    trigger?.focus({preventScroll:true});
    // A direct tap can hit a partially visible control. Keyboard focus
    // may remain on it after the reader has intentionally scrolled away.
    samplePager();
    const reveal=event?.detail>0||pagerView?.reveal;
    return load(path,false,reveal?trigger:null);
  }
  newer.onclick=event=>turnPage(event,pages.slice(0,-1));
  older.onclick=event=>turnPage(event,[...pages,next]);
  retry.onclick=event=>turnPage(event,pages);
  return {
    reset,
    observe(list,readAt){
      if(!thread)return;
      // Keep the latest accepted evidence for the exact event, including
      // an explicit missing byline. A different page cannot replace it.
      // Keep only facts relevant to the current read or displayed rows;
      // the existing abort/timeout and scope settlement retire the rest.
      for(const item of list.items||[]){
        if(!item.id||item.held||item.simulated||item.inferred)continue;
        const key=sourceKey(item),prior=observed.get(key);
        if(!prior||readAt>=prior.at)
          observed.set(key,{at:readAt,byline:Object.hasOwn(list.names||{},item.member_id)?list.names[item.member_id]:null});
      }
      pruneObserved();
      const relabels=[],metadataRelabels=[],day=dayFormatter();
      for(const row of entries.values()){
        const item=row.source,fact=item&&observed.get(sourceKey(item));
        if(!fact||fact.at!==readAt||readAt<=item.readAt)continue;
        const date=new Date(item.created_at*1000),author=displayAuthor(item,item.readAt);
        relabel(row,author+" · "+date.toLocaleString(),date,day,relabels,metadataRelabels);
      }
      if(relabels.length||metadataRelabels.length){
        rememberReaderScroll();
        applyRows(entries,relabels,metadataRelabels)?.();
      }
    },
    rememberReader(){
      if(!scope||!root.clientHeight||root.scrollTop<=0)return;
      const saved=scope,row=[...entries.values()].find(row=>elementPlacement(row)?.visible);
      if(!row)return;
      const offset=row.getBoundingClientRect().top-root.getBoundingClientRect().top;
      // Chats hides this scrollport, so a passive list update cannot
      // anchor it. Resume only the same connected row in the same visit.
      return ()=>{
        if(scope!==saved||!root.clientHeight||!list.contains(row))return;
        const delta=row.getBoundingClientRect().top-root.getBoundingClientRect().top-offset;
        if(Math.abs(delta)>1)root.scrollBy({top:Math.round(delta),behavior:"instant"});
      };
    },
    removed(event,id){
      if(category!=="media")return;
      for(const [key,row] of entries){
        if(row.fileId===id&&Number(row.dataset.event)===event){
          // A confirmed removal can land while the reader is focused on
          // this shared copy. Park its exact control before retirement,
          // just as a passive refresh does, without acquiring newer focus.
          const active=document.activeElement;
          if(row.contains(active)&&entryControl(active))parkReaderFocus(active);
          row.release(true);row.remove();entries.delete(key);
        }
      }
      // Discard a read started before deletion and refill the page.
      pruneObserved();
      if(busy)again=true;
      else return load(pages,true);
    },
    open(id){
      if(thread===id)return;
      reset();
      if(!id)return;
      thread=id;root.append(shell);
      return select("media");
    },
    refresh(passive=false){
      if(!thread)return;
      // A timer is not evidence that the in-flight page became invalid.
      // Do not starve slow reads; known changes still force fresh metadata.
      if(busy){if(!passive)again=true;return;}
      return load(pages,true);
    }
  };
}
