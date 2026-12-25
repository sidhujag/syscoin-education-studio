import { $, node, text, button, line, labelPair } from "./ui.js";

export function engineeringPanel({api,access,notice}){
  let board=null,beforeJob=null,opened=null;
  const jobOnPage=id=>board?.jobs.find(j=>j.id===id);
  const sameJob=(a,b)=>a&&b&&["id","case_id","revision","repo","base","registration","head","status","closed"].every(k=>a[k]===b[k]);
  const jobStatus=j=>line(j.repo,j.closed?"closed":j.status.replaceAll("_"," "),j.historical&&j.repo?"previous deployment":"");
  function closeJob(){
    opened=null;$("job").close();$("job-content").replaceChildren();text("job-alert","");text("job-title","");
  }
  function clearEngineering(){
    closeJob();board=beforeJob=null;$("job-list").replaceChildren();
    $("engineering-board").hidden=true;
  }
  function currentJob(){
    return opened&&opened.version===board?.version&&sameJob(opened.job,jobOnPage(opened.job.id));
  }
  function updateEngineering(){
    $("older-jobs").disabled=$("latest-jobs").disabled=access.busy()||!board;
    if(opened&&!currentJob())text("job-alert","This job changed. Close it and reopen the latest version.");
    for(const b of $("job-content").querySelectorAll("button"))b.disabled=access.busy()||!currentJob();
  }
  function drawEngineering(next){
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
      const rows=next.jobs.map(j=>{
        const b=button(null,()=>openJob(j));
        b.append(...labelPair("#"+j.id+" · "+j.title,jobStatus(j)));return b;
      });
      $("job-list").replaceChildren(...(rows.length?rows:[node("p","empty","No earlier jobs.")]));
    }
    $("older-jobs").hidden=!next.before;$("latest-jobs").hidden=!beforeJob;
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
    }catch(e){if(opened===reading)text("job-alert",e.status?e.message:"Could not load this job. Close it and try again.");}
  }
  $("close-job").onclick=closeJob;
  $("job").oncancel=e=>{e.preventDefault();closeJob();};
  function pageJobs(cursor){
    if(access.busy())return;
    beforeJob=cursor;board=null;updateEngineering();access.reload();
  }
  $("older-jobs").onclick=()=>pageJobs(board?.before);
  $("latest-jobs").onclick=()=>pageJobs(null);
  return {clear:clearEngineering,before:()=>beforeJob?"&before="+beforeJob:"",
    select(id){beforeJob=id+1;},show(next,focus){
      drawEngineering(next);
      if(focus&&next){const job=jobOnPage(focus);if(job)openJob(job);else notice("The review changed. Check the latest work.");}
    },offline(){board=null;updateEngineering();},leave(){
      closeJob();board=null;$("setup").hidden=$("engineering-board").hidden=true;
    }};
}
