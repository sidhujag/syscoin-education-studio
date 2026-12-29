import { $, node, text, button, line, labelPair, elementPlacement, watchReaderScroll } from "./ui.js";

export function engineeringPanel({api,access,notice}){
  let board=null,beforeJob=null,opened=null;
  let rows=new Map();
  const sectionHeading=$("engineering-board").querySelector("h2"),emptyHeading=$("review-empty"),setup=$("setup");
  const [emptyNote,emptyHelp]=setup.querySelectorAll("p");
  const pagers=[$("older-jobs"),$("latest-jobs")],dialog=$("job");
  const modalFocus=()=>dialog.open&&document.activeElement?.matches("#job-content summary,#job-content pre")?document.activeElement:null;
  const modalReader=watchReaderScroll({events:dialog,focused:modalFocus,position:()=>dialog.scrollTop,
    limit:()=>Math.max(0,dialog.scrollHeight-dialog.clientHeight)});
  const jobOnPage=id=>board?.jobs.find(j=>j.id===id);
  const sameJob=(a,b)=>a&&b&&["id","case_id","revision","repo","base","registration","head","status","closed"].every(k=>a[k]===b[k]);
  const jobStatus=j=>line(j.repo,j.closed?"closed":j.status.replaceAll("_"," "),j.historical&&j.repo?"previous deployment":"");
  const changed="This job changed. Close it and reopen the latest version.";
  function emptyState(state){
    const empty=state==="empty",checking=state==="checking";
    const title=empty?"Nothing to review yet":checking?"Checking reviews…":"Review unavailable";
    const note=empty?"Tested changes will appear here.":"Could not check earlier work. Studio will retry automatically.";
    if(emptyHeading.textContent!==title)emptyHeading.textContent=title;
    if(emptyNote.textContent!==note)emptyNote.textContent=note;
    emptyNote.hidden=checking;emptyHelp.hidden=!empty;
    setup.hidden=false;
  }
  function reviewHeading(){
    const heading=$("engineering-board").hidden?emptyHeading:sectionHeading;
    heading.tabIndex=-1;
    return heading;
  }
  function revealFocused(target){
    const heading=target===sectionHeading||target===emptyHeading;
    target.scrollIntoView({block:heading&&!inView(target)?"center":"nearest",behavior:"instant"});
    // Nearest scrolling can round a viewport edge to a whole CSS pixel.
    // Correct only the subpixel residue on the focus we meant to reveal.
    const correct=()=>{
      const r=target.getBoundingClientRect();
      if(document.activeElement===target&&r.height>0&&r.height<=innerHeight){
        const delta=r.top<0?Math.floor(r.top):r.bottom>innerHeight?Math.ceil(r.bottom-innerHeight):0;
        if(delta&&Math.abs(delta)<=1)scrollBy({top:delta,behavior:"instant"});
      }
    };
    correct();
    // A reconnect notice can reflow above the intentionally revealed heading
    // before the next paint. Recheck only its edge residue, not a newer scroll.
    const y=scrollY,top=target.getBoundingClientRect().top+y,guard=new AbortController();
    for(const type of ["pointerdown","keydown","wheel","focusin"])
      document.addEventListener(type,()=>guard.abort(),{capture:true,once:true,signal:guard.signal});
    requestAnimationFrame(()=>{
      const current=!guard.signal.aborted;guard.abort();
      if(current&&(scrollY===y||Math.abs(target.getBoundingClientRect().top+scrollY-top)>1))correct();
    });
  }
  function inView(el){
    const r=el.getBoundingClientRect();
    return r.height>0&&r.top>=0&&r.bottom<=innerHeight;
  }
  function focusHeading(reveal=true){
    const heading=reviewHeading();
    heading.focus({preventScroll:true});if(reveal)revealFocused(heading);
  }
  function closeJob(restore=false){
    const reading=opened;
    opened=null;dialog.close();modalReader.reset();$("job-content").replaceChildren();text("job-alert","");text("job-title","");
    if(restore&&reading?.opener&&access.visible()){
      const row=rows.get(reading.job.id);
      const target=sameJob(reading.job,jobOnPage(reading.job.id))&&row?.button.getClientRects().length?
        row.button:reviewHeading();
      target.focus();
    }
  }
  function clearEngineering(){
    closeJob();board=beforeJob=null;rows.clear();$("job-list").replaceChildren();
    $("engineering-board").hidden=setup.hidden=true;
  }
  function currentJob(){
    return opened&&opened.version===board?.version&&sameJob(opened.job,jobOnPage(opened.job.id));
  }
  function updateEngineering(explicit=false){
    const active=document.activeElement,waiting=access.busy()||!board;
    // A changing status above a historical disclosure can push its still
    // focused control out of the dialog. Only the stationary reader owns it.
    const follow=modalFocus()===active&&elementPlacement(active)?.full&&modalReader.snapshot()!==active;
    const park=waiting&&pagers.includes(active);
    if(park)confirmMotion();
    const reveal=park&&(explicit||inView(active)&&reader!==active);
    for(const pager of pagers)pager.disabled=waiting;
    // An explicit page action reveals its safe heading. A passive failure
    // only reveals it while the fully visible pager owns the viewport.
    if(park)focusHeading(reveal);
    const current=currentJob(),locked=access.busy()||!current;
    // An already clipped download no longer owns the reader’s viewport.
    // Retire its keyboard focus without undoing a newer reading position.
    const revealClose=locked&&active.matches("#job-content button")&&elementPlacement(active)?.full;
    if(opened){
      const message=!board?"Couldn’t check this job. Reconnecting…":!current?changed:opened.message;
      if($("job-alert").textContent!==message)text("job-alert",message);
    }
    for(const b of $("job-content").querySelectorAll("button")){
      b.disabled=locked;
      if(locked&&b===active&&$("job").open)$("close-job").focus({preventScroll:!revealClose});
    }
    if(follow&&modalFocus()===active&&!elementPlacement(active)?.full)
      active.scrollIntoView({block:"nearest",behavior:"instant"});
  }
  // Keyboard selection and the visible reading position have different
  // owners. Keep one actual viewport-motion observation for the current control,
  // not separate gesture histories attached to a particular pending read.
  let reader=null,motion=null,viewport=scrollY;
  const readingControl=()=>{
    if(!access.visible()||$("job").open)return;
    const active=document.activeElement;
    return pagers.includes(active)?active:[...rows.values()].find(row=>row.button===active)?.button;
  };
  function confirmMotion(){
    const y=scrollY,row=readingControl();
    if(reader!==row)reader=null;
    if(motion&&(motion.row!==row||motion.keyEvent?.defaultPrevented||performance.now()-motion.at>500))motion=null;
    if(motion&&y!==motion.y&&(!motion.dir||Math.sign(y-motion.y)===motion.dir)){
      reader=row;motion=null;
    }
    viewport=y;
  }
  const scrollingKey={ArrowUp:-1,PageUp:-1,Home:-1,ArrowDown:1,PageDown:1,End:1};
  function observeMotion(e){
    const row=readingControl();if(!e.isTrusted||!row)return;
    let dir=0,from=viewport;
    if(e.type==="wheel"){
      if(e.ctrlKey||!e.deltaY)return;
      dir=Math.sign(e.deltaY);
    }else if(e.type==="keydown"){
      // Like ordinary page movement, native Ctrl/Meta+Home/End only
      // releases the viewport when its actual scroll position changes.
      const edge=e.key==="Home"||e.key==="End";
      if(e.target!==row||e.altKey||(!edge&&(e.ctrlKey||e.metaKey))||!Object.hasOwn(scrollingKey,e.key))return;
      dir=scrollingKey[e.key];from=scrollY;
    }else if(e.touches.length!==1){motion=null;return;}
    else if(e.type==="touchstart")from=scrollY;
    const y=scrollY,end=Math.max(0,document.scrollingElement.scrollHeight-innerHeight);
    // A compositor scroll can precede delivery of the corresponding input.
    // A boundary gesture without any movement does not acquire the viewport.
    if(dir<0&&from<=0&&y<=0||dir>0&&from>=end&&y>=end){motion=null;return;}
    motion={row,y:from,at:performance.now(),dir,keyEvent:e.type==="keydown"?e:null};confirmMotion();
  }
  for(const type of ["wheel","keydown","touchstart","touchmove"])
    document.addEventListener(type,observeMotion,{capture:true,passive:true});
  const stopMotion=()=>{confirmMotion();motion=null;};
  for(const type of ["touchend","touchcancel"])
    document.addEventListener(type,stopMotion,{capture:true,passive:true});
  document.addEventListener("focusin",()=>{reader=motion=null;viewport=scrollY;},true);
  window.addEventListener("scroll",confirmMotion,{passive:true});
  function watchReading(){
    if(!access.visible()||$("job").open)return;
    if(!board){
      if(setup.hidden&&$("engineering-board").hidden)emptyState("checking");
      return;
    }
    // Observe the current position both before the first read and immediately
    // before response rendering; an unchanged poll can't consume ownership.
    confirmMotion();
    return {focused(){
      confirmMotion();const owned=readingControl()===reader?reader:null;
      // A later DOM reflow isn't evidence that an unresolved gesture moved.
      motion=null;return owned;
    }};
  }
  function drawEngineering(next,readerFocus){
    const active=document.activeElement;
    const sectionFocus=[sectionHeading,emptyHeading,...pagers].includes(active);
    const focused=[...rows.values()].find(row=>row.button===active);
    const focusVisible=(focused||sectionFocus)&&inView(active)&&active!==readerFocus;
    if(!next)return;
    setup.hidden=!!next.jobs.length||!!beforeJob;
    if(!setup.hidden)emptyState("empty");
    // Keep the archive's unchanged list projection and row identity in place.
    // Detail-only fields are read freshly when a reader opens a row.
    const previous=board?.jobs;
    const redraw=!previous||previous.length!==next.jobs.length||next.jobs.some((job,i)=>
      !sameJob(previous[i],job)||previous[i].title!==job.title||previous[i].historical!==job.historical);
    board=next;$("engineering-board").hidden=!next.jobs.length&&!beforeJob;
    if(redraw){
      const list=$("job-list");
      const updated=new Map(next.jobs.map(job=>{
        const old=rows.get(job.id);
        let b;
        if(sameJob(old?.job,job)&&old.job.title===job.title&&jobStatus(old.job)===jobStatus(job))
          b=old.button;
        else{
          b=button(null,()=>{if(b.isConnected)openJob(job);});
          b.append(...labelPair("#"+job.id+" · "+job.title,jobStatus(job)));
        }
        return [job.id,{job,button:b}];
      }));
      const desired=[...updated.values()].map(row=>row.button);
      if(!desired.length)desired.push(list.querySelector(".empty")||node("p","empty","No earlier jobs."));
      const keep=new Set(desired);
      for(const child of [...list.children])if(!keep.has(child))child.remove();
      desired.forEach((b,i)=>{if(list.children[i]!==b)list.insertBefore(b,list.children[i]||null);});
      rows=updated;
      if(focused){
        const row=rows.get(focused.job.id),same=sameJob(focused.job,row?.job);
        const target=same?row.button:reviewHeading();
        if(document.activeElement!==target)target.focus({preventScroll:true});
        if(same&&active===readerFocus&&document.activeElement===target)reader=target;
        // Passive reads must not undo deliberate scroll just because the
        // focused record vanished. Only reveal a previously visible target.
        if(focusVisible&&(!same||!inView(target)))revealFocused(target);
      }
    }
    $("older-jobs").hidden=!next.before;$("latest-jobs").hidden=!beforeJob;
    // A heading can itself disappear when the archive becomes empty or
    // records arrive. Follow it only if the reader was actually there.
    if(sectionFocus&&!active.getClientRects().length)focusHeading(focusVisible);
    updateEngineering();
  }
  async function openJob(row){
    if(!board||access.busy()||!sameJob(row,jobOnPage(row.id)))return;
    const reading=opened={job:row,version:board.version,opener:rows.get(row.id)?.button===document.activeElement,
      message:"Loading job…"};
    text("job-title","#"+row.id+" · "+row.title);
    text("job-alert",reading.message);
    $("job-content").replaceChildren();$("job").showModal();
    try{
      const data=await api("engineering",null,"&job="+row.id);
      if(opened!==reading)return;
      const job=data.jobs[0];
      if(!currentJob()||data.version!==reading.version||!sameJob(row,job)){
        reading.message=board?changed:"Could not confirm this job. Close it and try again.";
        updateEngineering();return;
      }
      reading.message="";
      const box=$("job-content"),buttons=node("div","buttons");
      box.append(node("strong","",jobStatus(job)));
      for(const value of [job.summary||job.detail,job.review_note])if(value)box.append(node("p","",value));
      const details=node("details");
      details.append(node("summary","",job.patch?"See the patch and checks":"See run details"));
      const starts=job.sandbox_starts;
      const usage=[job.engineer,job.calls+(job.calls===1?" API call":" API calls")];
      if(Number.isInteger(starts))usage.push(starts+(starts===1?" sandbox attempt":" sandbox attempts"));
      details.append(node("p","",line(...usage)));
      if(job.base)details.append(node("p","pin","Base "+job.base));
      for(const value of [job.description,job.summary&&job.detail])if(value)details.append(node("p","",value));
      if(job.head)details.append(node("p","pin","Head "+job.head));
      const receipt=job.receipt;
      const checks=["reproduction","build","repeat","focused","full"];
      if(job.scope)details.append(node("p","",job.scope));
      if(job.native)details.append(node("p","",job.native));
      if(job.pull){
        const pr=job.pull;
        box.append(node("p","","GitHub · "+pr.state+(pr.unconfirmed?" · status unconfirmed":"")));
        if(pr.url)box.append(node("p","pin",pr.url));
        if(pr.followup)box.append(node("p","",pr.followup));
        if(pr.prior)details.append(node("p","","Revision of #"+pr.prior));
        if(!pr.unconfirmed&&pr.ci){
          box.append(node("p","","Required checks · "+[pr.ci,...pr.failed].join(" · ")));
          if(pr.ci_note)box.append(node("p","",pr.ci_note));
          if(pr.merge)details.append(node("p","pin","Merge "+pr.merge));
          if(pr.tag)details.append(node("p","pin","Included in "+pr.tag+" · "+pr.release));
          if(pr.deployment)details.append(node("p","","Deployment #"+pr.deployment+" · "+pr.environment));
        }
      }
      if(receipt)details.append(node("p","",checks.map(k=>
        (job.scope&&k==="full"?"core suites":k)+" · "+receipt[k]).join("\n")));
      box.append(details);
      if(job.drafts?.length){
        const copies=node("details");
        copies.append(node("summary","","Engineering drafts · private"));
        for(const draft of job.drafts)copies.append(node("strong","",draft.channel),node("p","",draft.text));
        box.append(copies);
      }
      if(job.patch){
        const patch=node("pre","",job.patch);patch.tabIndex=0;
        details.append(node("strong","","Patch"),patch);
        const download=button("Download patch",()=>{
          const link=node("a");
          link.download="studio-job-"+job.id+".patch";
          link.href=URL.createObjectURL(new Blob([job.patch],{type:"text/plain"}));
          link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
        });
        download.id="download";buttons.append(download);
      }
      box.append(buttons);updateEngineering();
    }catch(e){
      if(opened!==reading)return;
      reading.message=e.status?e.message:"Could not load this job. Close it and try again.";
      updateEngineering();
    }
  }
  $("close-job").onclick=()=>closeJob(true);
  $("job").oncancel=e=>{e.preventDefault();closeJob(true);};
  function pageJobs(cursor){
    if(access.busy())return;
    beforeJob=cursor;board=null;updateEngineering(true);access.reload();
  }
  $("older-jobs").onclick=()=>pageJobs(board?.before);
  $("latest-jobs").onclick=()=>pageJobs(null);
  return {clear:clearEngineering,before:()=>beforeJob?"&before="+beforeJob:"",watchReading,
    select(id){beforeJob=id+1;},show(next,focus,readerFocus){
      drawEngineering(next,readerFocus);
      if(focus&&next){const job=jobOnPage(focus);if(job)openJob(job);else notice("The review changed. Check the latest work.");}
    },offline(){
      board=null;if($("engineering-board").hidden)emptyState("unavailable");updateEngineering();
    },leave(){
      closeJob();board=reader=motion=null;setup.hidden=$("engineering-board").hidden=true;
    }};
}
