import {node,citation,citationURL,showProgress,watchReaderScroll,watchFocusedReader,renderedEndGap,elementPlacement,fullyInReader,visibleName,identitySuffixes} from "./ui.js";
import {mediaViewer,validMedia} from "./media.js";

const categories={media:"Media",files:"Files",links:"Links"};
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

function save(title,filename,source,label="↓"){
  const b=button("shelf-save",label);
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
      b.textContent=label;b.title=b.ariaLabel="Download "+title;
    }catch{
      if(b.isConnected){b.textContent="↻";b.title=b.ariaLabel="Retry download "+title;}
    }finally{
      loading=false;b.removeAttribute("aria-disabled");
      if(b.ariaLabel==="Downloading "+title)b.title=b.ariaLabel="Download "+title;
    }
  };
  return b;
}

function workFile(row,item,request){
  const work=item.work,details=node("details","shelf-work"),body=node("div");
  const top=node("summary"),revision="Work #"+work.id+" · Revision "+work.version;
  const label=work.title+" · "+revision;
  top.append(node("strong","",work.title),node("small","",revision));
  details.append(top,body);row.append(details);
  let serial=0,url,readerSize;
  function release(){
    readerSize?.disconnect();readerSize=null;
    serial++;
    if(url)URL.revokeObjectURL(url);
    url=null;body.replaceChildren();
  }
  row.release=release;
  details.ontoggle=async()=>{
    release();
    if(!details.open||!row.isConnected)return;
    const key=serial;
    const current=()=>key===serial&&details.open&&row.isConnected;
    // Keep one live region through a refused read so the recovery text
    // is announced without moving focus from the disclosure.
    const feedback=node("small");feedback.setAttribute("role","status");
    body.append(showProgress(feedback,"Loading file…","Still loading file…",{announce:false}));
    try{
      const data=await request("briefing",null,"&item=update:"+item.id);
      if(!current())return;
      if(data.message_id!==item.id||data.work?.id!==work.id||data.work.version!==work.version||
         data.work.title!==work.title||typeof data.work.body!=="string")throw Error();
      const text=data.work.body;
      const download=save("text file · "+label,"work-"+work.id+"-v"+work.version+".txt",()=>
        url??=URL.createObjectURL(new Blob([text],{type:"text/plain;charset=utf-8"})),"Download text");
      const reader=node("div","shelf-document"),reading=node("span","",text);
      reader.append(reading);
      // At either edge native Home/End can scroll the surrounding list
      // instead. Keep both keys in the text, including after a resize.
      reader.onkeydown=e=>{
        if(e.defaultPrevented||e.isComposing||e.keyCode===229||e.altKey||e.ctrlKey||e.metaKey||e.shiftKey)return;
        if(e.key!=="Home"&&e.key!=="End")return;
        e.preventDefault();
        reader.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
        reader.scrollTop=e.key==="Home"?0:reader.scrollHeight;
      };
      body.replaceChildren(reader,download);
      // A short document remains an ordinary paragraph. WebKit does not
      // implicitly tab to a scrolling view; give only overflowing text a
      // named local reader. Keep its focus through shrink until blur.
      function fitReader(){
        if(!current()||!reader.isConnected)return;
        const overflow=reader.clientHeight&&reader.scrollHeight>reader.clientHeight;
        if(overflow||document.activeElement===reader){
          reader.setAttribute("role","region");reader.ariaLabel="Text for "+label;
          reader.tabIndex=overflow?0:-1;
        }else{
          reader.setAttribute("role","paragraph");reader.removeAttribute("aria-label");reader.removeAttribute("tabindex");
        }
      }
      readerSize=new ResizeObserver(fitReader);
      readerSize.observe(reader);readerSize.observe(reading);
      reader.addEventListener("blur",()=>queueMicrotask(fitReader));
      fitReader();
    }catch{
      if(current())feedback.textContent="File unavailable. Reopen to try again.";
    }
  };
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
  let thread="",category="",pages=[],next=0,scope,busy=false,again=false,entries=new Map(),readerFocus;
  const request=(op,body,query="")=>api(op,body,query,false,scope.signal);
  const viewer=mediaViewer(request,null,{root:null,readOnly:true,retirePhoto(control){
    // Only an exact modal source being retired calls this. Reuse the
    // shelf's normal reader parking and respect a newer focus during read.
    if(!entryControl(control))return;
    if(document.activeElement!==control)control.focus({preventScroll:true});
    parkReaderFocus(control);
  }});
  tabs.setAttribute("role","tablist");tabs.ariaLabel="Conversation attachments";
  panel.id=(root.id||"thread-files")+"-page";panel.setAttribute("role","tabpanel");
  status.setAttribute("role","status");
  for(const key of keys){
    const tab=button("shelf-tab",categories[key]);
    tab.id=panel.id+"-"+key;tab.dataset.category=key;
    tab.setAttribute("role","tab");tab.setAttribute("aria-controls",panel.id);
    tab.onclick=()=>select(key);
    tab.onkeydown=event=>{
      if(event.altKey||event.ctrlKey||event.metaKey||event.shiftKey)return;
      const i=keys.indexOf(key),step=getComputedStyle(tabs).direction==="rtl"?-1:1;
      const target={ArrowLeft:(i-step+keys.length)%keys.length,ArrowRight:(i+step+keys.length)%keys.length,Home:0,End:keys.length-1}[event.key];
      if(!Number.isInteger(target))return;
      event.preventDefault();tabs.children[target].focus();select(keys[target]);
    };
    tabs.append(tab);
  }
  nav.append(newer,retry,older);
  panel.append(list,status,nav);shell.append(tabs,panel);
  // Preserve metadata paging in every category, Links and exact text Files.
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
    category==="media"&&control.matches(".preview,.shelf-save,audio,video")||
    category==="files"&&control.matches(".shelf-work > summary,.shelf-work[open] :is(.shelf-save,.shelf-document)"));
  const pagerControl=control=>[older,newer,retry].includes(control);
  const paneLimit=()=>Math.max(0,root.scrollHeight-root.clientHeight);
  const panePosition=()=>({scroll:root.scrollTop,limit:paneLimit(),viewport:[innerWidth,innerHeight,root.clientWidth,root.clientHeight].join(":")});
  // A newly tabbed oversized entry can be readable without fitting in the
  // pane. Preserve that genuine keyboard visit, not a clipped reader who
  // subsequently chose a different scroll position.
  let entryVisit,entryTab;
  document.addEventListener("keydown",event=>{
    entryTab?.intent.abort();
    entryTab=shell.isConnected&&event.isTrusted&&event.key==="Tab"&&!event.altKey&&!event.ctrlKey&&!event.metaKey?
      {event,scroll:root.scrollTop,moved:false,intent:new AbortController(),landing:null,canceled:false}:null;
    if(!entryTab)return;
    const visit=entryTab,options={capture:true,signal:visit.intent.signal};
    const cancel=()=>{visit.canceled=true;visit.intent.abort();};
    document.addEventListener("focusin",e=>{
      if(visit.landing||!root.contains(e.target))cancel();
      else visit.landing=e.target;
    },options);
    for(const type of ["wheel","touchstart","pointerdown"])
      document.addEventListener(type,e=>{if(e.isTrusted)cancel();},options);
    window.addEventListener("blur",cancel,{signal:visit.intent.signal});
    document.addEventListener("keyup",e=>{
      if(e.isTrusted&&e.key==="Tab"){visit.intent.abort();if(entryTab===visit)entryTab=null;}
    },{signal:visit.intent.signal});
  },true);
  function clearEntryVisit(){entryVisit?.reader.close();entryVisit=null;}
  root.addEventListener("focusout",clearEntryVisit);
  root.addEventListener("scroll",()=>{
    if(entryTab&&root.scrollTop!==entryTab.scroll)entryTab.moved=true;
    if(entryVisit&&!entryVisit.reader.reveal())clearEntryVisit();
  },{passive:true});
  root.addEventListener("keyup",event=>{
    if(!event.isTrusted||event.key!=="Tab")return;
    const control=document.activeElement,start=entryTab;entryTab=null;start?.intent.abort();
    if(!start||start.event.defaultPrevented||start.event.target===control||
       !entryControl(control)||!control.matches(":focus-visible"))return;
    clearEntryVisit();
    const placement=elementPlacement(control);
    if(fullyVisible(control)||!placement||placement.clip.bottom<=placement.clip.top)return;
    // The browser can finish placing an oversized entry after Tab release.
    // Reveal the exact focused heading even while it is still fully clipped.
    // A newer focus or deliberate reader gesture always wins.
    if(control.matches(".shelf-work > summary")&&placement.rect.height>placement.clip.bottom-placement.clip.top){
      if(start.canceled||start.landing!==control)return;
      const text=control.querySelector("strong")?.firstChild;
      const character=text?.nodeType===Node.TEXT_NODE?text.data.match(/\S/u):null;
      if(character){
        const first=new Range();first.setStart(text,character.index);first.setEnd(text,character.index+character[0].length);
        const glyph=first.getBoundingClientRect();
        if(glyph.top<placement.clip.top-.5||glyph.bottom>placement.clip.bottom+.5)
          control.scrollIntoView({block:"start",inline:"nearest",behavior:"instant"});
      }
      if(!elementPlacement(control)?.visible)return;
      entryVisit={control,reader:watchFocusedReader(control,{port:root,current:()=>entryVisit?.control===control})};
      return;
    }
    if(!placement.visible)return;
    // Native Tab can focus a partial entry before its default scroll.
    // Finish only that unchanged keyboard placement before watching it.
    if(!start.moved&&root.scrollTop===start.scroll){
      control.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
      if(fullyVisible(control)||!elementPlacement(control)?.visible)return;
    }
    entryVisit={control,reader:watchFocusedReader(control,{port:root,current:()=>entryVisit?.control===control})};
  });
  const currentEntryVisit=control=>entryVisit?.control===control&&entryVisit.reader.reveal()&&elementPlacement(control)?.visible;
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
    const delayedWheel=event.type==="wheel"&&sample?.from===parked.scroll&&
      sample.to===from&&from===next.scroll&&event.timeStamp<sample.stamp&&
      sample.stamp-event.timeStamp<=boundaryWheelWindow;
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
    // The shelf records reader movement. The landing button must also
    // fit the visible viewport and any ancestors that clip the shelf.
    if(parked.reveal&&(!fullyVisible(target)||pagerControl(target)&&!elementPlacement(target)?.full)){
      target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
      if(!pagerControl(control)||!pagerControl(target)||document.activeElement!==target)return;
      // Nearest can round a fitting button past the pane or a clipping ancestor.
      const placement=elementPlacement(target);
      if(!placement)return;
      const {rect:r,clip:{top,bottom}}=placement;
      const delta=r.top<top?Math.floor(r.top-top):r.bottom>bottom?Math.ceil(r.bottom-bottom):0;
      if(r.height<=bottom-top&&delta&&Math.abs(delta)<=1)root.scrollTop+=delta;
      samplePager();
    }else if(!parked.reveal&&!parked.readerMoved&&!parked.anchored&&root.scrollTop!==parked.scroll)root.scrollTop=parked.scroll;
  }
  function dispose(){
    scope?.abort();scope=null;busy=again=false;
    for(const row of entries.values())row.release?.();
    entries.clear();viewer.reset();list.replaceChildren();
  }
  function reset(){
    entryTab=null;clearEntryVisit();clearPager();clearReaderFocus();dispose();thread=category="";pages=[];next=0;
    status.textContent="";shell.remove();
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
  function render(items){
    rememberReaderScroll();
    const rows=new Map(),knownNames=new Map([...entries.values()].map(row=>row.mediaName).filter(Boolean).map(row=>[row.identity,row]));
    const usedNames=new Set([...knownNames.values()].map(row=>row.filename));
    const relabels=[],metadataRelabels=[],dayOptions={day:"numeric",month:"short"};let formatDay;
    const day=date=>Number.isFinite(date.getTime())?(formatDay??=new Intl.DateTimeFormat([],dayOptions).format)(date):date.toLocaleDateString([],dayOptions);
    for(const item of items){
      if(item.held||item.simulated)continue;
      const author=item.member_id==="owner"?"You":name(item.member_id);
      const date=new Date(item.created_at*1000),when=author+" · "+date.toLocaleString();
      function card(identity,build){
        const id=JSON.stringify([item.id,item.member_id,item.created_at,author,identity]);
        if(rows.has(id))return;
        const row=entries.get(id)||node("article","shelf-entry");
        rows.set(id,row);
        // Local time can change while the exact media and reader stay put.
        const media=row.mediaName;
        if(media&&media.when!==when){
          media.when=when;media.day=day(date);media.open=media.openPrefix+when;
          relabels.push([media,item.id]);
        }
        const metadata=row.shelfTime;
        if(metadata&&metadata.when!==when){
          metadata.when=when;metadataRelabels.push([metadata,item.id]);
        }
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
              day:back.textContent,marked:prior?.marked,setOpenLabel:frame.setOpenLabel};
            if(prior?.marked)back.textContent=row.mediaName.day+" · "+filename.slice("attachment-".length);
            frame.setOpenLabel(open+" · "+filename,filename);
            back.title=back.ariaLabel+" · "+filename;back.ariaLabel=back.title;
            footer.append(save(caption+" · "+filename,filename,frame.original));
            row.append(frame);row.release=frame.release;row.fileId=file.id;
          });
        }
      }else if(category==="files"){
        const w=item.work;
        if(positive(w?.id)&&positive(w.version)&&typeof w.title==="string")
          card([w.id,w.version,w.title],row=>workFile(row,item,request));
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
    // In the compact grid, distinguish otherwise matching open/download
    // controls with the same generated name the save handler uses. Once
    // shown, keep that file label during this visit even if a sibling leaves.
    const media=[...rows.values()].map(row=>row.mediaName).filter(Boolean),counts=new Map();
    for(const row of media)for(const label of [row.open,row.download])counts.set(label,(counts.get(label)||0)+1);
    const markers=media.filter(row=>!row.marked&&(counts.get(row.open)>1||counts.get(row.download)>1));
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
  }
  async function load(path,keep=false,revealTarget=null){
    if(!thread)return;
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
    if(!keep){
      dispose();scope=new AbortController();
      pages=path;next=0;older.hidden=newer.hidden=true;
      showProgress(status,"Loading…","Still loading "+category+"…");
    }else if(recovering){
      // A passive recovery owns this previously failed read. Do not leave
      // the old refusal displayed beside a temporarily hidden Retry.
      showProgress(status,"Checking "+category+"…","Still checking "+category+"…");
    }
    const current=scope,before=path.at(-1)||0;
    busy=true;retry.hidden=true;older.disabled=newer.disabled=true;
    panel.setAttribute("aria-busy","true");
    // Synchronous page teardown may clamp the pane before the read starts.
    // Only a later scroll (while parked) supersedes the original reveal intent.
    if(parked&&readerFocus===parked){Object.assign(parked,panePosition());parked.reader.reset();}
    try{
      const data=await request("thread_files",null,"&member="+encodeURIComponent(thread)+
        "&category="+category+(before?"&before="+before:""));
      if(scope!==current||again)return;
      validate(data,thread,category,before);
      render(data.items);
      next=data.before;
      status.textContent=entries.size?"":"No "+category+(before||next?" on this page.":" yet.");
    }catch{
      if(scope!==current||again)return;
      render([]);next=0;
      status.textContent="Couldn’t load "+category+".";
      retry.hidden=false;
    }finally{
      if(scope===current){
        busy=false;
        if(again){again=false;return load(path,true);}
        panel.setAttribute("aria-busy","false");
        older.hidden=!next;newer.hidden=!pages.length;
        older.disabled=newer.disabled=false;
        restoreReaderFocus();
      }
    }
  }
  function select(key){
    if(!thread||category===key)return;
    clearReaderFocus();category=list.dataset.category=key;
    for(const tab of tabs.children){
      const active=category===tab.dataset.category;
      tab.setAttribute("aria-selected",String(active));tab.tabIndex=active?0:-1;
      if(active)panel.setAttribute("aria-labelledby",tab.id);
    }
    return load([]);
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
