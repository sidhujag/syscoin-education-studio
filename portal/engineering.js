import { $, node, text } from "./ui.js";

export function engineeringPanel({api,access,change,notice}){
  // Fetch the list on this owner tab only. Open one exact job to request its source diff.
  let board=null, beforeJob=null, opened=null, revisionJob=null, pendingAssignment=null, grant=null;
  const jobOnPage=id=>board?.jobs.find(j=>j.id===id);
  const pinned=()=>board?.repositories.find(r=>r.registration===$("repository").value);
  const fresh=()=>access.expires()>Date.now();
  function sameJob(a,b){
    return a&&b&&["id","case_id","revision","repo","base","registration","head","status","current",
      "historical","cancellable","reviewable","reassignable","dismissible","closed"].every(k=>a[k]===b[k]);
  }
  const jobStatus=j=>[j.repo,j.closed?"closed":j.status.replaceAll("_"," "),
    j.historical&&j.repo?"previous deployment":""].filter(Boolean).join(" · ");
  function closeJob(){
    opened=null;$("job").close();$("job-content").replaceChildren();text("job-alert","");text("job-title","");
  }
  function clearIssue(){
    revisionJob=grant=null;
    $("issue").value="";$("share").checked=false;$("reset-issue").hidden=true;
    $("issue").required=true;
    text("assignment-title","Assign an issue");text("assign","Assign issue");
  }
  function clearEngineering(){
    closeJob();clearIssue();
    board=beforeJob=pendingAssignment=null;
    $("job-list").replaceChildren();$("repository").replaceChildren();delete $("repository").dataset.entries;
    $("engineering-board").hidden=true;
    for(const id of ["engineering-status","cost","pin"])text(id,"");
  }
  function currentJob(){
    return opened&&opened.version===board?.version&&sameJob(opened.job,jobOnPage(opened.job.id));
  }
  function approvalContext(){
    return JSON.stringify([board?.version,board?.model,board?.key_revision,board?.max_calls,pinned(),
      board?.draft_targets?.includes(pinned()?.registration),revisionJob?.id,$("issue").value]);
  }
  function updateEngineering(){
    const repo=pinned();
    const valid=!revisionJob||sameJob(revisionJob,jobOnPage(revisionJob.id));
    const ready=access.owner()&&access.enabled()&&board?.ready&&board.online&&board.enabled&&fresh()&&valid;
    $("engineering-auth").hidden=fresh();
    $("repository").disabled=access.busy()||!!revisionJob;
    $("reset-issue").hidden=!revisionJob;
    $("issue").disabled=$("reset-issue").disabled=access.busy();
    $("share").disabled=$("assign").disabled=access.busy()||!ready||!repo;
    const profile=board?.profiles?.[repo?.registration];
    const draft=board?.draft_targets?.includes(repo?.registration);
    text("pin",!valid?"This job changed. Reopen the latest job before reassigning.":repo?
      "Commit "+repo.base+(profile?" · "+profile+" · up to 7 minutes per sandbox":"")+
        (draft?" · With standing permission, tested changes may open a public draft pull request.":""):"");
    if(!ready||!repo||grant!==approvalContext())$("share").checked=false;
    $("older-jobs").disabled=$("latest-jobs").disabled=access.busy()||!board;
    if(opened){
      const stale=!currentJob();
      if(stale)text("job-alert","This job changed. Close it and reopen the latest version.");
      for(const b of $("job-content").querySelectorAll("button")){
        b.disabled=stale||access.busy()||(b.id==="reassign"&&!ready)||(b.id==="dismiss-job"&&!fresh())||
          (["accept","revise"].includes(b.id)&&(!fresh()||!access.enabled()));
      }
      if($("review-note"))$("review-note").disabled=access.busy();
    }
  }
  function drawEngineering(next){
    $("setup").hidden=!!access.enabled()||!next;
    if(!next)return;
    const prior=pinned(),options=$("repository");
    const redraw=JSON.stringify(board?.jobs)!==JSON.stringify(next.jobs);
    board=next;$("engineering-board").hidden=!access.enabled()&&!next.jobs.length&&!beforeJob;
    $("assignment").hidden=$("assignment-title").parentElement.hidden=!access.enabled();
    $("review-empty").hidden=!$("engineering-board").hidden;
    if(JSON.stringify(next.repositories)!==options.dataset.entries){
      options.dataset.entries=JSON.stringify(next.repositories);
      options.replaceChildren(new Option("Choose a repository",""),...next.repositories.map(r=>new Option(r.name,r.registration)));
      if(prior&&next.repositories.some(r=>r.registration===prior.registration&&r.name===prior.name&&r.base===prior.base))
        options.value=prior.registration;
      else if(prior)notice("The pinned repository changed. Choose it again and confirm the commit.");
    }
    text("engineering-status",next.reason||next.remaining+" calls left in the shared budget.");
    text("cost","Up to "+next.max_calls+" calls to "+next.model+" from the shared budget and up to 10 short-lived Vercel test sandboxes.");
    const list=$("job-list");
    if(redraw){
      const rows=next.jobs.map(j=>{
        const b=node("button");
        b.append(node("strong","","#"+j.id+" · "+j.title),node("small","",j.reviewable?"Ready for review · "+j.repo:jobStatus(j)));
        b.onclick=()=>openJob(j);
        return b;
      });
      list.replaceChildren(...(rows.length?rows:[node("p","empty","No jobs here yet.")]));
    }
    $("older-jobs").hidden=!next.before;
    $("latest-jobs").hidden=!beforeJob;
    updateEngineering();
  }
  async function openJob(row){
    if(!board||access.busy()||!sameJob(row,jobOnPage(row.id)))return;
    const reading=opened={job:row,version:board.version};
    text("job-title","#"+row.id+" · "+row.title);
    text("job-alert","Loading job…");
    $("job-content").replaceChildren();$("job").showModal();
    try{
      const data=await api("engineering",null,"&job="+row.id);
      if(opened!==reading)return;
      const job=data.jobs[0];
      if(!currentJob()||data.version!==reading.version||!sameJob(row,job)){
        text("job-alert","This job changed. Close it and reopen the latest version.");return;
      }
      text("job-alert","");
      const box=$("job-content"),buttons=node("div","buttons");
      const context={case_id:job.case_id,revision:job.revision,job_id:job.id};
      function button(id,label,handler){
        const b=node("button","",label);b.id=id;b.onclick=handler;buttons.append(b);
      }
      box.append(node("strong","",job.reviewable?"Ready for review":jobStatus(job)));
      if(job.reviewable)box.append(node("small",""," · 5 checks passed"));
      for(const value of [job.summary||job.detail,job.review_note])if(value)box.append(node("p","",value));
      const details=node("details");
      details.append(node("summary","",job.patch?"See the patch and checks":"See run details"));
      const starts=job.sandbox_starts;
      const usage=[job.engineer,job.calls+(job.calls===1?" API call":" API calls")];
      if(Number.isInteger(starts))usage.push(starts+(starts===1?" sandbox attempt":" sandbox attempts"));
      details.append(node("p","",usage.filter(Boolean).join(" · ")));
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
        button("download","Download patch",()=>{
          const link=node("a");
          link.download="studio-job-"+job.id+".patch";
          link.href=URL.createObjectURL(new Blob([job.patch],{type:"text/plain"}));
          link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
        });
      }
      if(job.dismissible)button("dismiss-job","Close without approval",()=>{
        if(confirm("Close this Studio assignment without approving a patch? The record stays under Review."))
          submitAssignment({action:"close_improvement",...context,approved:true,...(job.head?{head:job.head}:{})});
      });
      if(job.cancellable)button("cancel-job","Cancel job",()=>{
        if(confirm("Cancel job #"+job.id+"? Work already started may still incur charges."))submitAssignment({action:"cancel_coding",...context});
      });
      if(job.status==="ready"&&job.reviewable&&job.current&&job.head&&job.patch&&receipt?.current&&
        receipt.phase==="tested"&&receipt.patch_review==="pending"&&receipt.head===job.head&&
        receipt.base===job.base&&checks.every(k=>receipt[k]==="passed")){
        const note=node("textarea");note.id="review-note";note.maxLength=800;
        note.oninput=()=>{
          if(note.value.trim()&&$("job-alert").textContent==="Describe the changes first.")text("job-alert","");
        };
        const label=node("label","","Review note (required for changes)");label.htmlFor=note.id;
        box.append(label,note);
        for(const decision of ["accept","revise"]){
          const title=decision==="accept"?"Accept patch":"Request changes";
          button(decision,title,()=>{
            if(decision==="revise"&&!note.value.trim()){text("job-alert","Describe the changes first.");note.focus();return;}
            if(confirm(title+" for job #"+job.id+"? This records your decision in Studio only. No push or new run."))
              submitAssignment({action:"review_code",...context,decision,note:note.value.trim(),head:job.head,approved:true});
          });
        }
      }
      if(job.reassignable&&board.repositories.some(r=>r.registration===job.registration&&r.base===job.base&&r.name===job.repo)){
        button("reassign","Prepare another run",()=>{
          if($("issue").value&&!confirm("Discard the unsent issue?"))return;
          clearIssue();revisionJob=job;
          $("repository").value=job.registration;
          text("assignment-title","Revise job #"+job.id);text("assign","Assign revision");
          $("issue").required=false;
          closeJob();updateEngineering();$("issue").focus();
        });
      }
      box.append(buttons);updateEngineering();
    }catch(e){if(opened===reading)text("job-alert",e.status?e.message:"Could not load this job. Close it and try again.");}
  }
  function submitAssignment(fields){
    if(!board||access.busy()||!access.owner()||!access.visible())return;
    if(!access.enabled()&&!["cancel_coding","close_improvement"].includes(fields.action))return;
    if(fields.action!=="code_issue"&&!currentJob())return;
    if(fields.action!=="cancel_coding"&&!fresh()){updateEngineering();return;}
    const body={...fields,version:board.version},signature=JSON.stringify(body);
    if(pendingAssignment?.signature!==signature)pendingAssignment={signature,id:crypto.randomUUID()};
    body.request_id=pendingAssignment.id;
    const original=opened;
    change(async()=>{
      updateEngineering();
      try{
        const result=await api("assignment",body);
        if(access.retired())return;
        pendingAssignment=null;
        if(fields.action==="code_issue"){clearIssue();beforeJob=null;}
        if(original&&original===opened)closeJob();
        notice("Job #"+result.job_id+" · "+({code_issue:"Assignment confirmed.",cancel_coding:"Cancellation recorded.",
          close_improvement:"Closed without approval.",review_code:"Review recorded in Studio."})[fields.action]);
      }catch(e){
        if(access.retired())return;
        const msg=e.status?e.message:"No confirmation received. Check the job list before retrying.";
        if(e.status===409){$("share").checked=false;pendingAssignment=null;}
        if(original&&original===opened)text("job-alert",msg);else notice(msg);
      }
    });
  }
  $("assignment").onsubmit=e=>{
    e.preventDefault();
    const repo=pinned();
    if(e.submitter!==$("assign")||!repo||$("assign").disabled||!$("share").checked||grant!==approvalContext())return;
    const request={action:"code_issue",repo:repo.name,base:repo.base,registration:repo.registration,model:board.model,
      key_revision:board.key_revision,description:$("issue").value.trim(),approved:true,confirm_source:true,confirm_sandbox:true,
      background:true};
    if(!request.description&&!revisionJob)return;
    if(revisionJob)Object.assign(request,{case_id:revisionJob.case_id,revision:revisionJob.revision,previous_job_id:revisionJob.id});
    submitAssignment(request);
  };
  $("share").onkeydown=e=>{if(e.key==="Enter")e.preventDefault();};
  $("share").onchange=()=>{grant=$("share").checked?approvalContext():null;};
  $("repository").onchange=()=>{$("share").checked=false;updateEngineering();};
  $("issue").oninput=()=>{$("share").checked=false;};
  $("reset-issue").onclick=()=>{if(!$("issue").value||confirm("Discard these instructions?")){clearIssue();updateEngineering();}};
  $("close-job").onclick=closeJob;
  $("job").oncancel=e=>{e.preventDefault();closeJob();};
  function pageJobs(cursor){
    if(access.busy())return;
    beforeJob=cursor;board=null;updateEngineering();access.reload();
  }
  $("older-jobs").onclick=()=>pageJobs(board?.before);
  $("latest-jobs").onclick=()=>pageJobs(null);
  return {
    clear:clearEngineering,
    before:()=>beforeJob?"&before="+beforeJob:"",
    select(id){beforeJob=id+1;},
    show(next,focus){
      drawEngineering(next);
      if(focus&&next){
        const job=jobOnPage(focus);
        if(job)openJob(job);
        else notice("The review changed. Check the latest work.");
      }
    },
    offline(){board=null;updateEngineering();},
    leave(){
      closeJob();board=null;$("share").checked=false;
      $("setup").hidden=$("engineering-board").hidden=true;
    }
  };
}
