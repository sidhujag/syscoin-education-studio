import { $, node, rememberPosition, showProgress, button, pathIcon, elementPlacement, watchReaderScroll, ownedReader, displayMark, focusChatReader, closeDialog, identitySuffixes, authoredDisplayName, line, trimUnicodeWhitespace, buttonAction, setButtonDestination } from "./ui.js";
import { appQueryError, appSource, createApps } from "./apps.js";

// Loaded only for an authenticated session with Apps. The generic panel
// receives an audience, never a draft, attachment, quote or session token.
await Promise.all(["/apps.css","/apps-shell.css"].map(href=>new Promise((resolve,reject)=>{
  const style=node("link");
  style.rel="stylesheet";style.href=href;
  style.onload=resolve;style.onerror=reject;
  document.head.append(style);
})));

function glyph(kind){
  return pathIcon({
    add:"M4 12h16M12 4v16",
    pin:"M15 3l6 6-3 1-4 5-1 5-9-9 5-1 5-4zM8 16l-5 5",
    file:"M20 11l-8.5 8.5a6 6 0 1 1-8.5-8.5l8-8a4 4 0 1 1 5.7 5.7l-8 8a2 2 0 0 1-2.9-2.8L13 7",
    shared:"M3 5h18v12H10l-5 4v-4H3zM7 9h10M7 13h6"
  }[kind]||"M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z");
}

export function appShell({owner,allowed,api,target,changed,knowledge,openReference,openPerson,members,memberLabel,questionRead,confirmation}){
  const chat=$("detail"),root=node("dialog","apps-host"),menu=node("dialog","apps-chooser");
  const nav=node("div","apps-nav"),sources=new WeakMap(),projections=new WeakMap();
  let epoch=0,retired=false,returnTo,active,picker,guest,expanded=false,leaving=false;
  let titleKey,revision,recent=[],reloadPins=false;
  const alive=()=>!retired&&allowed();
  const full=()=>root.matches(":modal");
  root.ariaLabel="Apps";menu.ariaLabel="Add to chat";
  document.body.append(menu,root);
  function readContext(source){
    if(!source)return {destination:null,label:""};
    return source();
  }
  function origin(launcher){
    if(root.contains(launcher)&&active)return active;
    const source=sources.get(launcher?.closest(".apps-source"));
    return {epoch,source,...readContext(source)};
  }
  function current(o){
    if(!alive()||!o||o.epoch!==epoch)return false;
    const now=readContext(o.source);
    return !!now&&now.destination?.thread===o.destination?.thread&&now.destination?.root===o.destination?.root&&
      now.revision===o.revision&&now.readOnly===o.readOnly;
  }
  const panel=createApps({root,origin,current,show,hide,pins,changed,paint,questionRead,revision:()=>revision,
    owner,knowledge,rememberApp,members,memberLabel,confirmation,
    openReference:openReference&&((key,restore,opener)=>{
      const context=active,launcher=returnTo?.launcher,closed=epoch+1;
      return openReference(key,restore&&(()=>{
        if(epoch===closed&&current({...context,epoch:closed})&&!root.open&&launcher?.isConnected&&launcher.getClientRects().length)
          restore(launcher);
      }),opener);
    }),
    openPerson:(id,profile,restore)=>openPerson(id,profile,restore&&(()=>{
      if(alive()&&!chat.open&&!root.open)restore(directory);
    })),
    api:data=>alive()?api(data):Promise.reject(Error("Session ended."))});

  // One directory and one shortcut per explicit pin. Move this same row
  // between the workspace and the active conversation's navigation.
  const directory=button("Find & apps",event=>panel.open(null,directory,
    !event.detail||!matchMedia("(pointer:coarse)").matches),"apps-directory");
  directory.prepend(glyph());directory.title="Find people, shared knowledge, services and apps";nav.append(directory);
  function rememberApp(app){
    // Remember only the order, not metadata or grant decisions. The next
    // picker always starts with a newly authorized catalog.
    recent=[app.id,...recent.filter(id=>id!==app.id)].slice(0,5);
  }
  function launch(app,launcher){
    rememberApp(app);
    panel.open(app,launcher);
  }
  // Native focus can leave a partially visible shortcut clipped. Keep a
  // pressed target still and respect the reader's scroll on catalog refresh.
  let restoringPin=false,readingPin,movedPin;
  const mast=owner?$("nav"):null;
  // Team scrolls the nested row; other mast views scroll the outer nav.
  // Sample the current port while the mast captures either reader's input.
  const pinPort=()=>nav.parentNode===mast&&getComputedStyle(nav).overflowX==="auto"?nav:mast;
  const pinLayout=()=>{const port=pinPort();return [innerWidth,innerHeight,port===nav,port.clientWidth,port.scrollWidth].join();};
  const pinLimit=(port=pinPort())=>Math.max(0,port.scrollWidth-port.clientWidth);
  const pinPosition=()=>{const port=pinPort();return port.scrollLeft+(getComputedStyle(port).direction==="rtl"?pinLimit(port):0);};
  const pinFocused=()=>readingPin&&alive()&&mast.contains(readingPin.pin)&&document.activeElement===readingPin.pin&&readingPin.pin.matches(":focus-visible")?readingPin.pin:null;
  const pinMotion=mast?watchReaderScroll({events:mast,focused:pinFocused,horizontal:true,
    position:pinPosition,limit:pinLimit,
    sampled:(_,motion)=>{
      // The reader may already have moved when a catalog refresh samples
      // the position, before the browser delivers the scroll event.
      if(motion)movedPin=motion;
      if(readingPin&&(motion||readingPin.layout===pinLayout()))readingPin=null;
    }}):null;
  function revealPin(pin){
    pin.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    if(!mast||!mast.contains(pin)||!pin.matches(":focus-visible"))return;
    const place=elementPlacement(pin);
    if(place&&place.rect.width<=place.clip.right-place.clip.left){
      const {rect,clip}=place,delta=rect.left<clip.left?Math.floor(rect.left-clip.left):rect.right>clip.right?Math.ceil(rect.right-clip.right):0;
      if(delta)pinPort().scrollLeft+=delta;
    }
  }
  function rememberPin(pin){
    if(!mast)return;
    readingPin=pin&&mast.contains(pin)&&pin.matches(":focus-visible")&&elementPlacement(pin)?.full?{pin,layout:pinLayout()}:null;
    pinMotion.reset();
  }
  function followPin(){
    const visit=readingPin;
    if(!visit||!pinFocused()||pinMotion.focused()||visit!==readingPin||visit.layout===pinLayout())return;
    revealPin(visit.pin);visit.layout=pinLayout();pinMotion.reset();
  }
  nav.addEventListener("focusin",({target})=>{
    if(restoringPin)return;
    movedPin=null;
    const pin=target.matches(".apps-pin:not(:active)")?target:null;
    if(pin)revealPin(pin);
    rememberPin(pin);
  });
  nav.addEventListener("focusout",({target})=>{
    if(target===readingPin?.pin)readingPin=null;
    if(target===movedPin)movedPin=null;
  });
  nav.addEventListener("pointerdown",e=>{if(e.isTrusted)readingPin=movedPin=null;});
  function pins(items){
    if(!alive())return;
    const key=JSON.stringify(items);
    if(key===titleKey)return;
    titleKey=key;
    const seen=new Set(),shortcuts=[],current=[];
    for(const app of items){const id=String(app.id);if(!seen.has(id)){seen.add(id);current.push({id,app});}}
    const marks=identitySuffixes(current,entry=>entry.app.name,entry=>entry.id,{reserved:[[directory,directory.textContent]]});
    const previous=new Map([...nav.querySelectorAll(".apps-pin")].map(b=>[b.dataset.app,b]));
    const focused=nav.contains(document.activeElement)&&document.activeElement.closest(".apps-pin");
    const visit=readingPin,follow=visit?.pin===focused&&!pinMotion.focused()&&visit===readingPin;
    const moved=movedPin===focused;
    const prior=elementPlacement(focused);
    let held;
    for(const {id,app} of current){
      const b=previous.get(id)||button("",null,"apps-pin");
      b.dataset.app=id;
      // Keep the same button (also the return target of an open panel),
      // but never keep an outdated catalog item in its click handler.
      const title=line(authoredDisplayName(app.name),marks.get(id)),mark=JSON.stringify([app,title]);
      const priorAction=buttonAction(b);
      setButtonDestination(b,mark);
      // Hold only the same current shortcut through an unrelated reorder.
      if(b===focused&&b.matches(":active")&&priorAction===buttonAction(b))held=b;
      b.onclick=()=>launch(app,b);
      if(!b.firstChild)b.append(glyph("pin"),node("span","",title));
      else if(b.lastElementChild.textContent!==title)b.lastElementChild.textContent=title;
      b.title=app.name+" · "+appSource(app);
      shortcuts.push(b);
    }
    for(const [id,pin] of previous)if(!seen.has(id))pin.remove();
    // Re-inserting the held node cancels its native Space/pointer press.
    // Instead order the siblings around that exact unchanged shortcut.
    const pivot=shortcuts.indexOf(held);
    let next=held;
    for(let i=pivot-1;i>=0;i--){
      const pin=shortcuts[i];
      if(pin.nextElementSibling!==next)nav.insertBefore(pin,next);
      next=pin;
    }
    let before=pivot<0?directory.nextElementSibling:held.nextElementSibling;
    for(let i=pivot+1;i<shortcuts.length;i++){
      const pin=shortcuts[i];
      if(pin!==before)nav.insertBefore(pin,before);
      before=pin.nextElementSibling;
    }
    if(focused){
      const next=focused.isConnected?focused:directory;
      if(next.getClientRects().length){
        if(document.activeElement!==next){
          restoringPin=true;
          try{next.focus({preventScroll:true});}finally{restoringPin=false;}
        }
        // A label change can move a partially visible pin without the
        // reader asking to follow it. Keep their scroll across that reflow.
        // A confirmed reader move owns the same focus lifetime even if
        // the shortcut was still visible when its catalog entry retired.
        if(prior?.visible&&(next!==focused||prior.full||follow)&&!(moved&&next!==focused)){
          const now=elementPlacement(next);
          if(now&&!now.full)revealPin(next);
        }
      }
      if(moved&&next===focused&&document.activeElement===next)movedPin=next;
      if(follow)rememberPin(next===focused&&document.activeElement===next?next:null);
    }
  }
  function placeNav(){
    if(!alive())return;
    const rail=owner&&chat.open&&!$("chat-rail").hidden;
    const box=guest?guest.sidebar:rail?$("rail-scroll"):$("nav");
    if(nav.parentNode===box)return;
    if(guest)guest.list.before(nav);
    else if(rail)box.prepend(nav);
    else $("human-channels").before(nav);
  }
  const compact=matchMedia("(max-width:750px)");
  function syncMention(plus){
    const mention=plus.parentElement?.querySelector(".ph-mention");
    if(!mention)return;
    // Transfer focus before hiding the inline control, including late Apps setup.
    const replace=compact.matches&&document.activeElement===mention;
    if(replace)plus.focus({preventScroll:true});
    plus.classList.toggle("apps-compact",compact.matches);
    if(replace)revealLauncher(plus);
    const available=compact.matches&&!mention.hidden&&!mention.disabled;
    plus.ariaLabel=plus.title=available?"Mentions and apps":"Use an app";
    if(picker?.plus!==plus||!picker.mention)return;
    if(!available&&document.activeElement===picker.mention)picker.search.focus({preventScroll:true});
    picker.mention.hidden=!available;
  }
  function syncMentions(){
    for(const plus of guest?.space.querySelectorAll(".ph-box .apps-add")||[])syncMention(plus);
  }
  function composer(box,source,attach=null){
    const prior=box.querySelector(".apps-add");
    if(prior&&sources.has(prior))return syncMention(prior);
    prior?.remove();
    const plus=button("",()=>choose(plus,attach),"apps-add apps-source");
    plus.append(glyph("add"));
    plus.ariaLabel=plus.title=attach&&!attach.hidden?"Attachments and apps":"Use an app";
    plus.setAttribute("aria-haspopup","dialog");plus.setAttribute("aria-expanded","false");
    sources.set(plus,source);
    const replace=attach&&document.activeElement===attach;
    box.prepend(plus);
    const mention=box.querySelector(".ph-mention");
    if(mention){
      observer.observe(mention,{attributes:true,attributeFilter:["hidden","disabled"]});
      syncMention(plus);
    }
    if(replace)plus.focus({preventScroll:true});
    if(attach)plus.onblur=e=>{
      if(!e.relatedTarget)queueMicrotask(()=>recoverLauncher(plus));
    };
  }
  // A late failure or a narrower layout can replace the focused plus
  // while the chooser is open. Leave newer focus and other composers alone.
  function recoverLauncher(plus){
    if(leaving||!alive()||document.activeElement!==document.body||plus.form!==$("send")||plus.clientWidth)return;
    if($("remove-failed").clientWidth)$("remove-failed").focus();
    else if(!$("send").clientWidth)focusChatReader();
  }
  // Only reveal a launcher that actually regained focus on dismissal.
  function revealLauncher(launcher){
    if(!launcher||launcher!==document.activeElement)return;
    const place=elementPlacement(launcher);
    if(!place||place.full)return;
    const composer=launcher.closest(".ph-compose");
    const target=composer&&composer.offsetHeight<=place.clip.bottom-place.clip.top?composer:launcher;
    target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
  }
  // WebKit can tab backwards into a previous modal. Cover it only while
  // the new modal is open, then release it before restoring the launcher.
  const covered=new WeakMap();
  function showLayer(box,launcher){
    const prior=launcher?.closest("dialog:modal");
    box.showModal();
    if(prior&&!prior.inert){
      covered.set(box,prior);
      prior.inert=true;
    }
  }
  function closeLayer(box,launcher){
    const prior=covered.get(box);
    if(prior){
      covered.delete(box);
      prior.inert=false;
    }
    closeDialog(box,launcher);
  }
  function dismiss(restore=false){
    if(!picker)return;
    const {plus,scope}=picker;
    clearTimeout(picker.timer);picker.stopReading?.();picker.motion?.close();plus.setAttribute("aria-expanded","false");
    picker=null;closeLayer(menu,plus);menu.replaceChildren();
    recoverLauncher(plus);
    if(restore&&current(scope))revealLauncher(plus);
  }
  function choose(plus,attach){
    const scope=origin(plus);
    if(!current(scope)||!scope.destination)return;
    dismiss();
    const view=picker={scope,plus};
    const action=(text,run,cls)=>button(text,()=>{
      if(view!==picker||!current(scope))return dismiss();
      dismiss();run();
    },cls);
    if(attach&&!attach.hidden&&!attach.disabled){
      const file=action(attach.ariaLabel,()=>attach.click(),"apps-file");
      file.prepend(glyph("file"));menu.append(file);
    }
    const search=node("input"),list=node("div","apps-found");
    search.type="search";search.autocomplete="off";
    search.ariaLabel=search.placeholder="Find an app";
    list.setAttribute("aria-live","polite");
    const browse=action("Browse apps",()=>panel.open(null,plus),"apps-browse");
    const shared=action("Shared in this chat",()=>panel.shared(plus),"apps-shared");
    const findFirst=!menu.childElementCount&&!matchMedia("(pointer:coarse)").matches;
    browse.prepend(glyph());shared.prepend(glyph("shared"));
    plus.setAttribute("aria-expanded","true");
    // A tap in WebKit can leave focus on the surrounding dialog. Give
    // the native chooser the same return target as keyboard activation.
    plus.focus({preventScroll:true});
    // Start at Attach or the dialog itself. Adding Search after opening
    // avoids summoning a touch keyboard or focusing a distant footer.
    showLayer(menu,plus);
    const mention=plus.parentElement.querySelector(".ph-mention");
    if(mention){
      const row=node("div","apps-search-row");
      const pick=action("",()=>{
        if(!compact.matches||mention.hidden||mention.disabled||!plus.isConnected)return;
        plus.parentElement.querySelector("textarea").focus();
        mention.click();
      },"apps-mention");
      pick.ariaLabel=pick.title=mention.ariaLabel;
      pick.append(mention.querySelector("svg").cloneNode(true));
      view.mention=pick;view.search=search;
      syncMention(plus);
      row.append(pick,search);menu.append(row);
    }else menu.append(search);
    menu.append(list,browse,shared);
    if(findFirst)search.focus({preventScroll:true});
    position();
    const selection=()=>{
      const field=document.activeElement;
      return list.contains(field)||field===browse||field===shared||field===view.mention?field:null;
    };
    const nested=()=>list.scrollHeight>list.clientHeight;
    const inView=({rect,clip})=>rect.top+rect.height/2>=clip.top&&rect.top+rect.height/2<=clip.bottom;
    const layout=()=>[innerWidth,innerHeight,nested()].join(":");
    let away,gestureLayout;
    const release=()=>{away=null;};
    // Browsing with the wheel leaves keyboard focus behind. Show a hidden
    // selection on the first press, then require a new press to open it.
    const guardOpen=e=>{
      if(e.key!==" "&&(e.key!=="Enter"||e.type==="keyup"))return;
      const row=selection();
      if(!row?.matches("button")||e.target!==row)return;
      if(e.repeat){e.preventDefault();return;}
      const place=elementPlacement(row);
      if(place&&inView(place))return;
      e.preventDefault();
      away=null;view.motion.reset();
      row.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
    };
    for(const area of [list,browse,shared,view.mention].filter(Boolean)){
      area.onfocusout=release;
      area.onkeydown=area.onkeyup=guardOpen;
    }
    view.motion=watchReaderScroll({events:menu,focused:selection,
      position:()=>menu.scrollTop+list.scrollTop,
      limit:()=>menu.scrollHeight-menu.clientHeight+list.scrollHeight-list.clientHeight,
      accepts:()=>{gestureLayout=layout();return true;},
      sampled:(_,motion)=>{
        // A small wheel movement can leave the selection in plain view.
        // Only follow a different row once the reader has moved away.
        const row=selection();
        // Rotation itself can clamp the previous scroll offset before
        // the resize listener runs. That isn't another reader gesture.
        if(!row||motion!==row||gestureLayout!==layout())return;
        const place=elementPlacement(row);
        if(!place)return;
        if(inView(place)){away=null;return;}
        // At a menu boundary the reader is looking at Attach and Search
        // or the two footer actions. Keep that edge when the menu shrinks.
        if(menu.scrollTop<=0&&list.scrollTop<=0){away={row};return;}
        if(!nested()&&menu.scrollHeight-menu.clientHeight-menu.scrollTop<1){
          away={row,mark:shared};return;
        }
        const {clip}=place;
        const bounds=list.getBoundingClientRect();
        const top=Math.max(clip.top,bounds.top),bottom=Math.min(clip.bottom,bounds.bottom);
        // The midpoint can land between two buttons. Keep the nearest
        // visible result as the reading position even in that gap.
        let mark=null,distance=Infinity;
        const middle=(top+bottom)/2;
        if(top<bottom)for(const item of list.querySelectorAll("button")){
          const box=item.getBoundingClientRect();
          if(box.bottom<=top)continue;
          if(box.top>=bottom)break;
          const delta=box.top+box.height/2-middle;
          if(Math.abs(delta)<distance){mark=item;distance=Math.abs(delta);}
          if(delta>=0)break;
        }
        away={row,mark};
      }});
    const revealMark=mark=>{
      if(mark===shared){list.scrollTop=list.scrollHeight;menu.scrollTop=menu.scrollHeight;return;}
      const place=elementPlacement(mark);
      if(place&&!inView(place))mark.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
    };
    view.keepReading=field=>{
      // A resize can clamp both scrollers. Retire the old gesture even
      // if a second rotation later restores the very same dimensions.
      if(gestureLayout&&gestureLayout!==layout()){
        gestureLayout=null;
        view.motion.reset();
      }else view.motion.focused();
      if(away?.row!==field)return false;
      // The catalog may settle before the menu receives its new height.
      // Check the same reading position again after the menu is laid out.
      revealMark(away.mark);
      return true;
    };
    let reading;
    view.pendingStatus=field=>reading?.status===field;
    const stopReading=view.stopReading=()=>{reading?.reader.close();reading=null;};
    function pending(query){
      const focused=document.activeElement;
      if(reading?.status===focused&&reading.query===query){
        showProgress(reading.status,"Looking for apps…","Still looking for apps…");return;
      }
      stopReading();
      const status=showProgress(node("small"),"Looking for apps…","Still looking for apps…");
      // A resize can clip the selection before its event is delivered.
      // Only a deliberate scroll transfers attention to a different app.
      view.motion.focused();
      const prior=away?.row===focused?away:null;
      const reader=list.contains(focused)&&ownedReader(focused,{port:menu,current:()=>view===picker&&current(scope),
        revealOrigin:focused.matches(".apps-result")?!prior:undefined,
        // The list and the menu can scroll independently. Their current
        // intersection may be shorter than a row that fits both scrollports.
        revealHeight:el=>Math.min(menu.clientHeight,list.contains(el)?list.clientHeight:Infinity)+.5});
      if(!reader){list.replaceChildren(status);alignFooter();return;}
      reading={reader,status,query,key:focused.dataset.app,scroll:list.scrollTop,
        browsing:prior&&{key:prior.mark?.dataset.app,end:prior.mark===shared,top:menu.scrollTop}};
      // Keep only the loading status, not a stale callable catalog row.
      list.append(status);reader.park(status,()=>{
        for(const child of [...list.children])if(child!==status)child.remove();
      });
    }
    function beforeReading(){
      if(!reading)return false;
      const focused=document.activeElement===reading.status;
      reading.reader.beforeApply();return focused;
    }
    // Loading and replacing the results also moves the two persistent
    // actions below them, without moving focus or resizing the window.
    function alignFooter(){
      if(document.activeElement===browse||document.activeElement===shared)position();
    }
    function restoreReading(focused){
      if(!reading)return alignFooter();
      const {reader,key,scroll,browsing}=reading;
      const rows=[...list.querySelectorAll(".apps-result")];
      const next=rows.find(row=>row.dataset.app===key)||search;
      reader.handoff(next,moved=>{
        list.scrollTop=scroll;
        if(moved||!browsing||next===search)return;
        // Short viewports scroll the menu, tall ones the result list.
        // Follow the visible app across a reorder or change of scrollport.
        menu.scrollTop=browsing.top;
        const mark=browsing.end?shared:rows.find(row=>row.dataset.app===browsing.key);
        away={row:next,mark};
        revealMark(mark);
      });
      // A deliberately re-focused loading status also retires, but does
      // not inherit the old result's focus ownership or reading offset.
      if(focused&&document.activeElement===document.body&&current(scope))search.focus({preventScroll:true});
      stopReading();
      if(focused&&document.activeElement===search)position();
      else alignFooter();
    }
    async function find(){
      if(composing)return;
      const raw=search.value,turn=++serial;
      const error=appQueryError(raw);
      if(error){
        const focused=beforeReading();
        list.replaceChildren(node("small","",error));
        restoreReading(focused);
        return;
      }
      const query=trimUnicodeWhitespace(raw);
      const valid=()=>view===picker&&turn===serial&&current(scope);
      const retry=()=>{
        if(!valid())return;
        // Keep the original query and position it against the new loading
        // row, not the outgoing results or failure message.
        search.focus({preventScroll:true});find();position();
      };
      pending(query);
      try{
        const page=await panel.catalog({query});
        if(!valid())return;
        const seen=new Set(),items=[...(query?[]:page.pins||[]),...page.items];
        if(!query&&recent.length){
          const rank=app=>recent.includes(app.id)?recent.indexOf(app.id):recent.length;
          items.sort((a,b)=>rank(a)-rank(b));
        }
        const focused=beforeReading();list.replaceChildren();
        for(const app of items){
          if(seen.has(app.id))continue;
          seen.add(app.id);
          const row=action("",()=>launch(app,plus),"apps-result");
          row.dataset.app=String(app.id);
          const title=authoredDisplayName(app.name)||String(app.id);
          const mark=node("span","apps-letter",displayMark(title));
          mark.ariaHidden="true";
          row.append(mark,node("strong","",title),node("small","",appSource(app)));
          row.title=title+" · "+appSource(app);
          list.append(row);
        }
        if(page.warming||page.partial){
          const again=button("Search again",retry,"apps-retry");
          list.append(node("small","",page.warming?"More matches may appear shortly.":"Showing text matches only."),again);
        }else if(!seen.size)list.append(node("small","",query?"No matching apps.":"No apps available."));
        restoreReading(focused);
      }catch{
        if(valid()){
          const focused=beforeReading();
          list.replaceChildren(button("Couldn’t load apps. Try again",retry,"apps-retry"));
          restoreReading(focused);
        }
      }
    }
    let serial=0,composing=false;
    const edit=()=>{
      ++serial;clearTimeout(view.timer);stopReading();list.replaceChildren();
      position();
      if(!composing)view.timer=setTimeout(find,120);
    };
    search.oninput=e=>{composing=e.isComposing;edit();};
    search.addEventListener("compositionstart",()=>{composing=true;edit();});
    search.addEventListener("compositionend",()=>{composing=false;edit();});
    search.onkeydown=e=>{
      if(e.key!=="ArrowDown"||e.isComposing||e.keyCode===229||e.altKey||e.ctrlKey||e.metaKey||e.shiftKey)return;
      const first=list.querySelector("button");
      if(first){
        // Moving focus already reveals the result. A second, native scroll
        // would tuck its name behind the search field.
        e.preventDefault();first.focus();
      }
    };
    view.refresh=()=>{clearTimeout(view.timer);find();};
    find();
  }
  function position(){
    const vp=window.visualViewport;
    // A software keyboard can shorten and pan the visible viewport while
    // the layout viewport (and 100dvh) remain unchanged.
    if(root.open&&full()&&vp&&vp.scale===1&&vp.height<innerHeight-1){
      root.style.setProperty("--visible-height",vp.height+"px");
      root.style.setProperty("--visible-top",vp.offsetTop+"px");
    }else{
      root.style.removeProperty("--visible-height");
      root.style.removeProperty("--visible-top");
    }
    // Resizing doesn't fire focusin again. Bring just the active field
    // back above the fixed actions without disturbing the underlying chat.
    const field=document.activeElement;
    if(root.open&&root.contains(field)&&field.matches("input,textarea,select")&&!panel.tracksSettings(field)&&!panel.keepsDirectoryReader(field)){
      field.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    }
    if(!picker)return;
    const box=picker.plus.getBoundingClientRect();
    const top=(vp?.offsetTop||0)+8,bottom=(vp?vp.offsetTop+vp.height:innerHeight)-8;
    const left=(vp?.offsetLeft||0)+8,right=(vp?vp.offsetLeft+vp.width:innerWidth)-8;
    menu.style.maxWidth=Math.max(0,right-left)+"px";
    menu.style.left=Math.max(left,Math.min(right-menu.offsetWidth,box.left-6))+"px";
    const above=Math.min(bottom,box.top-6),below=Math.max(top,box.bottom+6);
    // Prefer above the composer, but use the other side or the visible
    // viewport itself if the keyboard or a pan leaves too little room.
    if(above-top>=120&&above-top>=bottom-below){
      menu.style.top="auto";menu.style.bottom=(innerHeight-above)+"px";
      menu.style.maxHeight=(above-top)+"px";
    }else{
      const start=bottom-below>=120?below:top;
      menu.style.top=start+"px";menu.style.bottom="auto";
      menu.style.maxHeight=Math.max(0,bottom-start)+"px";
    }
    // The focused input can be clipped after a keyboard/zoom pan even
    // when the picker itself fits. Reveal it by scrolling only the menu,
    // without refocusing or moving the conversation underneath.
    // A parked catalog read already owns its focus and viewport lifetime.
    // Its reader, not this generic resize reveal, decides whether to scroll.
    if(menu.open&&field!==menu&&menu.contains(field)&&field.getClientRects().length&&!picker.pendingStatus?.(field)){
      if(field.matches("button")){
        if(picker.keepReading?.(field))return;
        const reveal=()=>{
          if(field===document.activeElement&&picker&&!picker.keepReading?.(field)&&!elementPlacement(field)?.full)
            field.scrollIntoView({block:"center",inline:"nearest",behavior:"instant"});
        };
        reveal();
        requestAnimationFrame(reveal);
        return;
      }
      const r=field.getBoundingClientRect(),bounds=menu.getBoundingClientRect();
      // Keep the focus ring clear of the rounded edge, including when
      // scaled rows land on fractional pixels.
      const gap=Math.max(0,Math.min(5,Math.floor((menu.clientHeight-r.height)/2)));
      const top=bounds.top+menu.clientTop+gap,bottom=top+menu.clientHeight-2*gap;
      if(r.top<top&&r.bottom<=bottom)menu.scrollTop+=Math.floor(r.top-top);
      else if(r.bottom>bottom&&r.top>=top)menu.scrollTop+=Math.ceil(r.bottom-bottom);
    }
  }
  menu.oncancel=e=>{e.preventDefault();dismiss(true);};
  menu.onclick=e=>{
    const r=menu.getBoundingClientRect();
    if(e.target===menu&&(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom))dismiss(true);
  };

  // Chat rows, composers and any existing side panel stay mounted. Dock
  // only beside a free, roomy chat. Expand and shrink the same dialog.
  function preserve(fn){
    const logs=document.querySelectorAll("#messages,.discussion-list,.ph-feed");
    const restore=Array.from(logs).filter(box=>box.clientHeight).map(rememberPosition);
    fn();for(const reset of restore)reset();
  }
  function dockTarget(){
    if(!active?.destination||expanded)return null;
    if(guest)return guest.side.hidden&&guest.space;
    if(!chat.open||chat.dataset.side||chat.classList.contains("rail-only"))return null;
    return chat;
  }
  function layout(event){
    if(!active)return;
    const modal=!dockTarget()||(guest?innerWidth<=1030:innerWidth<1000);
    if(root.open&&modal===full()){
      root.classList.toggle("apps-expanded",expanded);
      return;
    }
    // While a modal covers the conversation, preserve a fully visible card
    // launcher. A docked panel leaves the chat free for independent reading.
    const launcher=returnTo?.launcher;
    if(launcher?.closest(".apps-inline"))returnTo.reveal=modal&&elementPlacement(launcher)?.full;
    // Reopening a dock after another dialog closes must leave focus at
    // that dialog’s return target.
    const keep=root.contains(document.activeElement)||!modal&&event?.type==="close";
    const focus=keep?document.activeElement:null;
    panel.relocateFocus(focus,()=>preserve(()=>{
      // Move focus within the open dialog before changing its native mode.
      // Closing first can collapse the app while its field still owns focus.
      if(focus?.contentWindow&&root.contains(focus))root.focus({preventScroll:true});
      // Keep the destination panel's footprint through the native close.
      // If another dialog needs the space, leave no temporary panel behind.
      const docking=root.open&&!modal;
      if(docking)root.classList.add("apps-docking");
      try{
        closeLayer(root);
        // Set the final width only after leaving the old layout. Otherwise
        // an expanded app passes through a smaller dialog before it docks.
        root.classList.toggle("apps-expanded",expanded);
        // A modal can enter the top layer from its own conversation. Keep its
        // parent stable so resizing never reloads an open provider document.
        const parent=active.destination&&(guest?.space||chat.open&&chat)||document.body;
        if(root.parentNode!==parent)parent.append(root);
        // A dock can lose its space while the reader is in a newer dialog.
        // Keep the form mounted and let that dialog finish first.
        const above=Array.from(document.querySelectorAll("dialog:modal")).find(box=>
          !box.contains(root)&&!box.contains(launcher));
        if(above){above.addEventListener("close",layout,{once:true});return;}
        if(modal)showLayer(root,launcher);else root.show();
      }finally{
        if(docking)root.classList.remove("apps-docking");
      }
      focus?.focus({preventScroll:true});
      if(focus?.contentWindow)focus.contentWindow.postMessage({jsonrpc:"2.0",method:"ui/notifications/sandbox-focus"},"*");
      position();
    }));
  }
  function show(wide,launcher){
    if(launcher){
      const slot=launcher.closest(".apps-inline");
      returnTo={launcher,inline:slot?{event:slot.dataset.appEvent,stamp:slot.dataset.appStamp,key:launcher.dataset.returnKey}:null};
      active=origin(launcher);
    }
    expanded=wide;layout();
  }
  function inlineReturn(prior,context){
    if(!prior?.event||!prior.stamp||!prior.key||!context?.destination||!current(context))return null;
    const same=el=>{
      const now=origin(el);
      return current(now)&&now.destination?.thread===context.destination.thread&&
        now.destination?.root===context.destination.root&&now.revision===context.revision&&now.readOnly===context.readOnly;
    };
    const available=el=>el&&!el.disabled&&el.ariaDisabled!=="true"&&el.getClientRects().length;
    const matches=[...document.querySelectorAll(".apps-inline")].filter(slot=>
      slot.dataset.appEvent===prior.event&&slot.dataset.appStamp===prior.stamp&&same(slot))
      .flatMap(slot=>[...slot.querySelectorAll("[data-return-key]")].filter(el=>el.dataset.returnKey===prior.key&&available(el)));
    if(matches.length===1)return matches[0];
    const composers=[...document.querySelectorAll(".apps-add")].filter(el=>available(el)&&same(el));
    return composers.length===1?composers[0]:null;
  }
  function guestReturn(context){
    const available=el=>el&&!el.disabled&&el.ariaDisabled!=="true"&&el.getClientRects().length;
    const composer=[...guest.space.querySelectorAll(".apps-add")].find(el=>{
      if(!available(el))return false;
      if(!context?.destination)return true;
      const now=origin(el);
      return current(now)&&now.destination?.thread===context.destination.thread&&
        now.destination?.root===context.destination.root&&now.revision===context.revision&&now.readOnly===context.readOnly;
    });
    if(composer)return composer;
    // A compact detail may hide both the old drawer and its main composer.
    // Keep the reader in the visible pane, never another hidden destination.
    const heading=[...guest.space.querySelectorAll(".ph-heading h2")].find(available);
    if(heading){heading.tabIndex=-1;return heading;}
    return [...guest.sidebar.querySelectorAll("input[type=search]")].find(available);
  }
  function hide(){
    const {launcher:focus,reveal,inline}=returnTo||{},context=active;
    const restore=full()||root.contains(document.activeElement)||document.activeElement===document.body;
    returnTo=active=null;
    preserve(()=>{closeLayer(root,focus);document.body.append(root);});
    if(restore&&!leaving&&alive()){
      const replacement=focus?.getClientRects().length?null:inlineReturn(inline,context);
      const target=focus?.getClientRects().length?focus:replacement||(guest?guestReturn(context):chat.open?$("draft"):directory);
      if(owner&&chat.open&&!target?.clientWidth)focusChatReader();
      else{
        target?.focus({preventScroll:true});
        if(replacement||target?.matches(".apps-add")||guest&&target!==focus||reveal&&target===focus)revealLauncher(target);
      }
    }
  }
  function leave(replacing){
    if(replacing&&!panel.canDiscard(replacing))return false;
    ++epoch;leaving=true;dismiss();panel.close();leaving=false;
  }
  function check(){
    if(!alive())return;
    if(owner){
      const attach=$("attach"),plus=$("send").querySelector(".apps-add");
      if(plus)plus.ariaLabel=plus.title=attach.hidden?"Use an app":"Attachments and apps";
    }
    if(picker&&!current(picker.scope))dismiss();
    if(!owner)syncMentions();
    if(active&&!current(active))leave();
    // A narrower chat can hide the rail before the window resize arrives.
    // Keep the same app mounted for the switch from dock to dialog.
    if(active&&!full()&&!dockTarget())leave();
    placeNav();
  }
  function resize(){syncMentions();layout();position();followPin();}
  function escape(e){
    if(e.key!=="Escape"||e.isComposing||e.keyCode===229||e.defaultPrevented||!root.open||menu.open)return;
    if(e.target.matches?.('input[role="combobox"][aria-expanded="true"]'))return;
    const modal=e.target.closest("dialog:modal");
    if(modal&&modal!==root&&modal!==chat)return;
    if(e.target===$("draft")&&(!$("mentions").hidden||!$("emoji-tray").hidden))return;
    if(e.target.closest(".ph-compose")?.querySelector(".ph-choices:not([hidden])"))return;
    if(panel.escape()){e.preventDefault();e.stopPropagation();}
  }
  root.oncancel=e=>{e.preventDefault();panel.escape();};
  // Never treat a file dropped on a docked panel as an attachment to a DM.
  root.ondrop=e=>{e.preventDefault();e.stopPropagation();};
  document.addEventListener("keydown",escape,true);
  window.addEventListener("resize",resize);
  window.visualViewport?.addEventListener("resize",position);
  window.visualViewport?.addEventListener("scroll",position);
  const observer=new MutationObserver(check);
  if(owner){
    observer.observe(chat,{attributes:true,attributeFilter:["open","data-side"]});
    observer.observe($("chat-rail"),{attributes:true,attributeFilter:["hidden"]});
    observer.observe($("attach"),{attributes:true,attributeFilter:["hidden"]});
    composer($("send").querySelector(".composer-bar"),()=>target(false),$("attach"));
    const discussion=chat.querySelector(".discussion-compose");
    composer(discussion,()=>target(true),discussion.querySelector(".document-add"));
  }
  function paint(slot,card){
    if(!slot)return;
    const key=JSON.stringify(card??null);
    if(projections.get(slot)===key)return;
    projections.set(slot,key);
    const prior=document.activeElement,event=slot.dataset.appEvent;
    const owned=slot.contains(prior)&&event!==undefined&&(!card||event===String(card.event));
    const focus=owned&&slot.dataset.appStamp===card?.stamp&&prior.dataset.returnKey;
    const reveal=owned&&elementPlacement(prior)?.full;
    let fallback;
    if(card)panel.card(slot,card);
    else{
      // The withdrawn question leaves only this message to read. A held
      // key must not activate a different action or move to another post.
      fallback=node("p","",slot.fallback||"This shared item is no longer available.");
      fallback.tabIndex=-1;
      slot.replaceChildren(fallback);
    }
    // A changed projection can retire an action or an editor. Never use a
    // button position as identity, or move focus from a different reader.
    if(owned&&!prior.isConnected&&document.activeElement===document.body){
      const controls=[...slot.querySelectorAll("[data-return-key]")].filter(el=>!el.disabled&&el.ariaDisabled!=="true"&&el.getClientRects().length);
      const target=fallback||controls.find(el=>el.dataset.returnKey===focus)||controls.find(el=>el.dataset.returnKey==="open-card");
      target?.focus({preventScroll:true});
      if(reveal&&target===document.activeElement&&!elementPlacement(target)?.full)
        target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
    }
  }
  // A participant can keep older pages above the live page. Recheck those
  // projections in batches only after the host signals a change. No per-card
  // polling and no cached private fields on an unavailable or denied read.
  const orders=new WeakMap();
  async function earlier(rows,valid){
    const groups=new Map(),cards=new Map(),reads=new Map();
    let retry=false;
    for(const row of rows){
      // A failed batch removes the display, not the reference needed
      // to check this event again. Never keep its data or input fields.
      const dest=row.app_card?.destination??orders.get(row)?.destination;
      if(!dest)continue;
      const key=JSON.stringify(dest);
      if(!groups.has(key))groups.set(key,{destination:dest,ids:[]});
      groups.get(key).ids.push(row.id);
    }
    for(const {destination,ids} of groups.values()){
      while(ids.length&&alive()&&valid()){
        const events=ids.splice(0,50);
        let cursor=0,order;
        try{
          do{
            order=questionRead();
            // A failed batch cannot confirm a withdrawal. Keep its start
            // so it cannot erase a later successful read of the same row.
            for(const event of events)if(!cursor||event<cursor)reads.set(event,{order,checked:false,destination});
            const page=await api({action:"shared",destination,events,cursor});
            for(const card of page.items)if(events.includes(card.event))cards.set(card.event,card);
            // Only this slice of the descending page was actually checked.
            for(const event of events)
              if((!cursor||event<cursor)&&(!page.next||event>=page.next))reads.get(event).checked=true;
            if(!page.next||cursor&&page.next>=cursor)break;
            cursor=page.next;
          }while(alive()&&valid());
        }catch(error){
          if(!error.status||error.status>=500||error.status===408||error.status===429)retry=true;
          for(const event of ids)reads.set(event,{order,checked:false,destination});
          break;
        }
      }
    }
    const earlier=rows.map(row=>{
      const destination=row.app_card?.destination??orders.get(row)?.destination;
      if(!destination)return row;
      const next={...row,app_card:cards.get(row.id)};
      if(reads.has(row.id))orders.set(next,reads.get(row.id));
      return next;
    });
    return {rows:earlier,retry};
  }
  check();panel.catalog().catch(()=>{});
  return {
    composer,leave,check,earlier,find:(launcher,author)=>{if(alive())panel.find(launcher,author);},obscured:()=>full()||menu.open,
    workspace(view){
      if(guest?.space===view?.space)return;
      leave();
      if(guest){
        panel.clear();recent=[];revision=undefined;pins([]);reloadPins=true;
      }
      guest=view;placeNav();
      if(guest&&reloadPins){reloadPins=false;panel.catalog().catch(()=>{});}
    },
    // A workspace with no preferences yet omits its revision. Keep that
    // first snapshot distinct from a shell that has never had a snapshot.
    watchContacts:panel.watchContacts,hasDraft:panel.hasDraft,canReplace:panel.canReplace,rememberResponses:panel.rememberResponses,
    needsResponseCheck:panel.needsResponseCheck,
    updateQuestion(page,retained){panel.updateQuestion(page,retained,orders);},
    changed(value=null,reader){
      const stale=revision!==undefined&&revision!==value;
      revision=value;
      check();panel.refreshMembers(reader);
      if(stale){
        panel.refresh(value,!picker);
        picker?.refresh();
      }
      return stale;
    },
    card(box,item,where){
      const slot=node("div","apps-source apps-inline");
      const source=typeof where==="function"?where:()=>target(where);
      sources.set(slot,source);
      slot.fallback=item.body;
      box.append(slot);
      paint(slot,item.app_card);
    },
    updateCard(row,card){paint(row.querySelector(".apps-inline"),card);},
    clear(){
      // Only a closing modal owns a return to its launcher. A reader may
      // have scrolled away while the launcher itself still had focus.
      const field=document.activeElement;
      const launcher=menu.contains(field)?picker?.plus:full()&&root.contains(field)?returnTo?.launcher:null;
      retired=true;observer.disconnect();pinMotion?.close();readingPin=null;leave();panel.clear();
      window.removeEventListener("resize",resize);
      window.visualViewport?.removeEventListener("resize",position);
      window.visualViewport?.removeEventListener("scroll",position);
      document.removeEventListener("keydown",escape,true);
      nav.remove();root.remove();menu.remove();
      // Withdrawing Apps restores the inline action in this composer only.
      for(const plus of document.querySelectorAll(".apps-add")){
        const mention=plus===document.activeElement&&plus.classList.contains("apps-compact")&&
          plus.parentElement.querySelector(".ph-mention");
        plus.remove();
        if(mention&&document.activeElement===document.body&&!mention.hidden&&!mention.disabled&&
           mention.getClientRects().length&&readContext(sources.get(plus))?.destination){
          mention.focus({preventScroll:true});
          if(plus===launcher)revealLauncher(mention);
        }
      }
      for(const el of document.querySelectorAll(".apps-inline"))el.replaceWith(node("p","",el.fallback));
    }
  };
}
