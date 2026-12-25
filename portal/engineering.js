import { $, node, text, button, line, labelPair } from "./ui.js";

export function engineeringPanel({api,access,notice}){
  let board=null,beforeJob=null,opened=null;
  let rows=new Map();
  const sectionHeading=$("engineering-board").querySelector("h2"),emptyHeading=$("review-empty");
  const pagers=[$("older-jobs"),$("latest-jobs")];
  const jobOnPage=id=>board?.jobs.find(j=>j.id===id);
  const sameJob=(a,b)=>a&&b&&["id","case_id","revision","repo","base","registration","head","status","closed"].every(k=>a[k]===b[k]);
  const jobStatus=j=>line(j.repo,j.closed?"closed":j.status.replaceAll("_"," "),j.historical&&j.repo?"previous deployment":"");
  const changed="This job changed. Close it and reopen the latest version.";
  function reviewHeading(){
    const heading=$("engineering-board").hidden?emptyHeading:sectionHeading;
    heading.tabIndex=-1;
    return heading;
  }
  function revealFocused(target){
    target.scrollIntoView({block:"nearest",behavior:"instant"});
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
    opened=null;$("job").close();$("job-content").replaceChildren();text("job-alert","");text("job-title","");
    if(restore&&reading?.opener&&access.visible()){
      const row=rows.get(reading.job.id);
      const target=sameJob(reading.job,jobOnPage(reading.job.id))&&row?.button.getClientRects().length?
        row.button:reviewHeading();
      target.focus();
    }
  }
  function clearEngineering(){
    closeJob();board=beforeJob=null;rows.clear();$("job-list").replaceChildren();
    $("engineering-board").hidden=true;
  }
  function currentJob(){
    return opened&&opened.version===board?.version&&sameJob(opened.job,jobOnPage(opened.job.id));
  }
  function updateEngineering(explicit=false){
    const active=document.activeElement,waiting=access.busy()||!board;
    const park=waiting&&pagers.includes(active),reveal=park&&(explicit||inView(active));
    for(const pager of pagers)pager.disabled=waiting;
    // An explicit page action reveals its safe heading. A passive failure
    // only reveals it when the previously focused pager was fully visible.
    if(park)focusHeading(reveal);
    const current=currentJob(),locked=access.busy()||!current;
    if(opened){
      const message=!board?"Couldn’t check this job. Reconnecting…":!current?changed:opened.message;
      if($("job-alert").textContent!==message)text("job-alert",message);
    }
    for(const b of $("job-content").querySelectorAll("button")){
      b.disabled=locked;
      if(locked&&b===active&&$("job").open)$("close-job").focus();
    }
  }
  // One pending archive read can retain a reader's actual viewport intent.
  // A trusted scroll gesture without motion, or a newer focus choice, is
  // not permission to suppress the normal reveal of a visible selection.
  function watchReading(){
    if(!board||!access.visible()||$("job").open)return;
    const reader=()=>access.visible()&&!$("job").open&&[...rows.values()].some(row=>row.button===document.activeElement)?document.activeElement:null;
    let intent=null,motion=null,touch=null,viewport=scrollY;
    const confirm=()=>{
      const y=scrollY;
      if(intent&&performance.now()-intent.at>500)intent=null;
      if(intent&&reader()===intent.row&&Math.sign(y-intent.y)===intent.dir)motion=intent.row;
      viewport=y;
    };
    const begin=(e,dir,from=viewport)=>{
      const row=reader();
      if(!e.isTrusted||!dir||!row)return;
      const y=scrollY,end=Math.max(0,document.scrollingElement.scrollHeight-innerHeight);
      if(dir<0&&from<=0&&y<=0||dir>0&&from>=end&&y>=end){intent=null;return;}
      // Passive wheel/touch input may reach the DOM just after compositor
      // motion. Compare with the last observed viewport, not the event's y.
      intent={row,dir,y:from,at:performance.now()};confirm();
    };
    const direction={ArrowUp:-1,PageUp:-1,Home:-1,ArrowDown:1,PageDown:1,End:1};
    const wheel=e=>{if(!e.ctrlKey)begin(e,Math.sign(e.deltaY));};
    const key=e=>{if(!e.ctrlKey&&!e.metaKey&&!e.altKey&&Object.hasOwn(direction,e.key))begin(e,direction[e.key]);};
    const startTouch=e=>{const row=reader();touch=e.isTrusted&&e.touches.length===1&&row?{row,y:e.touches[0].clientY,scroll:viewport}:null;};
    const moveTouch=e=>{
      if(!e.isTrusted||!touch||e.touches.length!==1||reader()!==touch.row){touch=null;return;}
      const y=e.touches[0].clientY;begin(e,Math.sign(touch.y-y),touch.scroll);touch.y=y;touch.scroll=scrollY;
    };
    const endTouch=()=>{touch=null;};
    const moved=e=>{if(e.target!==(motion||intent?.row||touch?.row)){intent=motion=touch=null;}viewport=scrollY;};
    const guard=new AbortController(),options={capture:true,passive:true,signal:guard.signal};
    for(const [type,fn] of [["wheel",wheel],["keydown",key],["touchstart",startTouch],["touchmove",moveTouch],["touchend",endTouch],["touchcancel",endTouch],["focusin",moved]])
      document.addEventListener(type,fn,options);
    window.addEventListener("scroll",confirm,options);
    return {focused(){confirm();return reader()===motion?motion:null;},close(){guard.abort();}};
  }
  function drawEngineering(next,readerFocus){
    const active=document.activeElement;
    const sectionFocus=[sectionHeading,emptyHeading,...pagers].includes(active);
    const focused=[...rows.values()].find(row=>row.button===active);
    const focusVisible=(focused||sectionFocus)&&inView(active)&&active!==readerFocus;
    $("setup").hidden=!!next?.jobs?.length||!!beforeJob;
    if(!next)return;
    // Keep the archive's unchanged list projection and row identity in place.
    // Detail-only fields are read freshly when a reader opens a row.
    const previous=board?.jobs;
    const redraw=!previous||previous.length!==next.jobs.length||next.jobs.some((job,i)=>
      !sameJob(previous[i],job)||previous[i].title!==job.title||previous[i].historical!==job.historical);
    board=next;$("engineering-board").hidden=!next.jobs.length&&!beforeJob;
    $("review-empty").hidden=!$("engineering-board").hidden;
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
    },offline(){board=null;updateEngineering();},leave(){
      closeJob();board=null;$("setup").hidden=$("engineering-board").hidden=true;
    }};
}
