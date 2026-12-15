// Private daily plan. All changes use the desk's versioned command and receipt path.
(() => {
  "use strict";
  const states={unanswered:"Unanswered", waiting_release:"Waiting for release",
    drafted:"Draft ready", uncertain:"Needs verification", answered:"Answered", reopened:"Reopened"};
  const labels={create:"New case", plan:"Edit plan", link:"Link thread", evidence:"Add evidence",
    decision:"Request decision", resolve:"Record decision", wait:"Wait for release", draft:"Draft reply",
    uncertain:"Flag uncertainty", verify:"Verify public reply", reopen:"Reopen",
    code_issue:"Code this issue", cancel_coding:"Cancel coding", retry_pr:"Open pull request",
    accept_code:"Accept work",revise_code:"Request changes",brief_code:"Send to Marketing",
    improve_studio:"Studio fixes",close_improvement:"Close without a fix"};
  const jobStates={queued:"Queued",working:"Coding",testing:"Testing",submitting:"Opening pull request",
    ready:"Local patch ready",opened:"Pull request open",failed:"Coding failed",stale:"Out of date",
    cancelled:"Cancelled",uncertain:"Check pull request",accepted:"Accepted locally",revision_requested:"Changes requested"};
  const localSuite=runner=>runner==="native"?"Registered native suite":runner==="python"?"Python unittest discovery":"";
  const cancellable=job=>["queued","working","testing"].includes(job?.status);
  // An uncertain GitHub handoff still needs verification after a case change.
  const canStart=job=>!job || ["cancelled","failed","stale","revision_requested"].includes(job.status) ||
    (job.current===false && !job.pr_url && ["ready","opened","accepted"].includes(job.status));
  const allowsPR=repo=>repo?.can_submit===true && !!repo.registration;
  const studioRepo="sidhujag/syscoin-education-studio";
  const studioPR=new RegExp("^https://github[.]com/"+studioRepo+"/pull/([1-9][0-9]*)$","i");
  const fixMode=s=>!s.enabled?"Off":s.submit_pr?"GitHub review":"Local only";
  const samePermission=(a,b)=>a.enabled===b.enabled && a.submit_pr===b.submit_pr &&
    (a.continuous ?? false)===(b.continuous ?? false);
  const canPublish=(job,repo)=>job?.current===true && ["ready","uncertain"].includes(job.status) &&
    job.head && repo?.can_submit===true && repo.base===job.base && (!job.target || repo.target===job.target);
  const openForCode=c=>c.status!=="answered" && !c.decision && !c.needs_assignment;
  const canReview=(c,revise=false)=>openForCode(c) && !c.threads?.length && c.coding?.current===true &&
    c.coding.head && (c.coding.status==="ready" || (!revise && c.coding.status==="opened"));
  const canBrief=job=>job?.current===true && job.head && job.pr_url &&
    ["opened","accepted"].includes(job.status) && !job.marketing_project;
  const projectId=id=>Number.isSafeInteger(id) && id>0;
  const fixIds=j=>projectId(j.id) && projectId(j.case_id) && projectId(j.case_revision);
  const canCloseFix=j=>j?.closeable===true && !j.head && !j.pr_url && fixIds(j);
  const canRetire=j=>j?.current===false && j.dismissible===true && fixIds(j) &&
    ["ready","opened"].includes(j.status) && typeof j.head==="string" && /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(j.head);
  const reviewKey=j=>[j.case_id,j.id,j.case_revision,j.head].join(":");
  const marketingScope="Use this for release, adoption or design work. Skip routine fixes. "+
    "Marketing chooses the angle and channels. Aster reviews drafts and can accept them for private use if you delegate review. "+
    "Only you can approve publication. Drafting uses separate organization turns. No posts are published.";
  const briefStages={plan:"With Aster",marketing:"With Marketing",check_marketing:"Draft review",
    owner:"Available for your review",accepted:"Accepted locally",archived:"Closed"};
  const completed=c=>c.status==="answered" && !c.threads?.length;
  const reviewed=job=>["accepted","revision_requested"].includes(job.status);
  const history={create:"Case opened",plan:"Plan changed",link:"Thread linked",evidence:"Evidence added",
    decision:"Decision requested",resolve:"Decision recorded",wait:"Waiting for release",draft:"Draft saved",
    uncertain:"Uncertainty flagged",verify:"Reply checked by owner",reopen:"Reopened",
    accepted:"Work accepted locally",revision_requested:"Changes requested",close_improvement:"Closed without a fix"};
  function el(tag, cls, text) {
    const node=document.createElement(tag);
    if (cls) node.className=cls;
    if (text!=null) node.textContent=text;
    return node;
  }
  function button(label, click, cls) {
    const b=el("button",cls,label);
    b.type="button";
    b.addEventListener("click",event=>{
      if (event.isTrusted && b.isConnected && !b.disabled && !b.closest("[hidden]")) click();
    });
    return b;
  }
  function link(url, title) {
    try {
      const u=new URL(url);
      if (u.protocol==="https:" && !u.username && !u.password) {
        const a=el("a","",title || url);
        a.href=u.href;
        a.target="_blank";
        a.rel="noopener noreferrer";
        a.title=url;
        return a;
      }
    } catch {}
    return el("span","oc-sub","Link unavailable");
  }
  function when(seconds) {
    return new Date(seconds*1000).toLocaleString(undefined,{month:"short",day:"numeric",
      year:"numeric",hour:"numeric",minute:"2-digit"});
  }
  function localInput(seconds) {
    const d=new Date(seconds*1000);
    return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16);
  }
  function fixList(fields,label,render) {
    const panel=el("details","oc-history"), summary=el("summary");
    fields.append(panel);
    let current;
    return (items=[])=>{
      const key=JSON.stringify(items);
      if (current===key) return;
      current=key;
      panel.hidden=!items.length;
      if (panel.hidden) { panel.open=false; panel.replaceChildren(); return; }
      summary.textContent=label+" · "+items.length;
      if (!panel.children.length) panel.append(summary);
      while (panel.lastChild!==summary) panel.lastChild.remove();
      for (const item of items) {
        const row=el("div");
        render(row,item);
        panel.append(row);
      }
    };
  }
  function voiceSignals(fields) {
    const panel=el("details","oc-history oc-voice");
    const summary=el("summary","","Voice signals");
    const guide=el("p","oc-sub","Listening counts as a turn. The latest day and week include the current partial hour. Handoff runs from reply processing to connector acceptance. Playback time is unknown. Feedback cues are hints from words. Studio doesn’t infer vocal tone.");
    const outcomes={queued:"Replies queued",clarified:"Clarifying questions queued",direct_listen:"Listened on direct prompts",
      listening:"Chose to listen",superseded:"Conversation changed",expired:"Expired",unavailable:"Reply unavailable",
      lookup_failed:"Lookup failed",unsuitable:"Unsuitable for speech",repeat:"Repeat skipped",interrupted:"Interrupted",
      allowance:"Allowance reached",guest_unavailable:"Guest unavailable",delivery_failed:"Delivery failed"};
    const timings={under_5s:"Under 5 s",under_15s:"5 to under 15 s",under_30s:"15 to under 30 s",
      over_30s:"30 s or more",unknown:"Time unknown"};
    const cues={delay:"Delay",missed_reply:"Missed reply",misunderstanding:"Misunderstanding",
      lost_context:"Lost context",incorrect_result:"Incorrect result",voice_quality:"Voice quality",recovered:"Recovery"};
    const periods={recent:"Latest 24 hours",previous:"Previous 24 hours",week:"Last 7 days"};
    // Use only known numeric fields. Missing measurements are not zeros.
    const describe=(values,labels)=>Object.entries(labels)
      .filter(([key])=>Number.isSafeInteger(values?.[key]) && values[key]>0)
      .map(([key,label])=>label+" ("+values[key]+")").join(" · ");
    fields.append(panel);
    let current;
    return voice=>{
      const sections=[];
      let active=false;
      for (const [key,name] of Object.entries(periods)) {
        const period=voice?.[key];
        if (!period) continue;
        const total=Number.isSafeInteger(period.total) && period.total>=0 ? period.total : null;
        const lines=[describe(period.counts,outcomes),describe(period.handoff,timings),describe(period.feedback,cues)];
        if (total===null && !lines.some(Boolean)) continue;
        if (total || lines.some(Boolean)) active=true;
        const title=name+(total===null?"":" · "+total+(total===1?" turn":" turns"));
        sections.push({title,lines});
      }
      const key=JSON.stringify(sections);
      if (current===key) return;
      current=key;
      panel.hidden=!active;
      if (panel.hidden) { panel.open=false; panel.replaceChildren(); return; }
      if (!panel.children.length) panel.append(summary,guide);
      panel.querySelectorAll("div").forEach(row=>row.remove());
      for (const {title,lines} of sections) {
        const row=el("div");
        row.append(el("strong","",title));
        lines.forEach((line,i)=>{
          if (!line) return;
          const p=el("p");
          if (i) p.append(el("span","oc-sub",i===1?"Handoff timing · ":"Feedback cues · "));
          p.append(line);
          row.append(p);
        });
        panel.append(row);
      }
    };
  }
  function engineering(receipt,job) {
    const panel=el("details","oc-engineering");
    const title=el("summary",receipt.current?"":"oc-alert","Engineering receipt #"+receipt.id+
      " · "+(receipt.current?receipt.phase:"Review required"));
    panel.append(title,el("p","oc-sub","Receipt updated "+when(receipt.at)+" · case revision "+receipt.case_revision),
      el("code","","Base "+receipt.base),el("code","","Head "+receipt.head));
    if (!receipt.current) {
      panel.append(el("p","oc-alert","This receipt is out of date. Review the current case and code again."));
      return panel;
    }
    function group(name,labels) {
      const list=el("dl");
      for (const [key,label] of Object.entries(labels)) {
        const pair=el("div");
        const text=(receipt[key] || "unknown").replaceAll("_"," ");
        const result=el("dd","",text);
        const at=receipt.observed_at?.[key];
        if (text!=="unknown" && Number.isSafeInteger(at) && at>0 && at<=253402300799) {
          const date=el("time","oc-sub","Observed "+when(at));
          date.dateTime=new Date(at*1000).toISOString();
          result.append(el("br"),date);
        }
        pair.append(el("dt","oc-sub",label),result);
        list.append(pair);
      }
      panel.append(el("h4","",name),list);
    }
    const suite=job?.current && job.head===receipt.head && localSuite(job.runner);
    group("Local checks",{patch_review:"Human patch review",reproduction:"Reproduction",build:"Build",repeat:"Repeat",
      focused:"Focused tests",full:suite || "Full suite"});
    group("Owner observations",{ci:"CI",draft_pr:"Pull request",review:"Review",merge:"Merge",
      release:"Release inclusion",deployment:"Deployment"});
    panel.append(el("p","oc-sub","The owner’s local tool refreshes this receipt. External observations keep their original dates."));
    return panel;
  }

  function previousReview(previous) {
    const panel=el("details","oc-previous");
    const body=el("div");
    panel.append(el("summary","","Previous review · Job #"+previous.id+" · private"),body);
    panel.ontoggle=()=>{
      body.replaceChildren();
      if (!panel.open) return;
      body.append(el("code","","Previous commit "+previous.head),
        el("h4","","Changes requested by owner"),el("p","",previous.review_note));
      if (previous.patch) body.append(el("h4","","Previous patch"),el("pre","",previous.patch));
      for (const draft of previous.drafts || [])
        body.append(el("h4","","Previous draft · "+draft.channel),el("p","",draft.text));
    };
    return panel;
  }

  function coding(job) {
    const box=el("section","oc-coding");
    box.dataset.jobId=job.id;
    const destination=job.submit_pr?"GitHub · "+job.repo+(job.target?" → "+job.target:""):"Local · "+job.repo;
    box.append(el("strong","",destination+" · Job #"+job.id),
      el("span","oc-sub",job.engineer+" · "+when(job.updated_at)));
    const scope=localSuite(job.runner);
    const pending=job.current && job.head && ["ready","opened","submitting","uncertain"].includes(job.status);
    if (scope || pending) box.append(el("p","oc-sub",
      [scope && "Local checks · "+scope,pending && "Human review pending"].filter(Boolean).join(" · ")));
    if (!job.current && !reviewed(job)) box.append(el("p","oc-alert","This job is out of date. Review the case and repository before using its results."));
    if (job.detail) box.append(el("p",["failed","uncertain"].includes(job.status)?"oc-alert":"oc-sub",job.detail));
    if (job.summary) box.append(el("p","",job.summary));
    if (job.reviewed_at) box.append(el("strong","","Owner review · "+when(job.reviewed_at)));
    if (job.review_note) box.append(el("p","",job.review_note));
    if (job.pr_url) box.append(link(job.pr_url,"View pull request on GitHub ↗"));
    if (projectId(job.marketing_project)) {
      const phase=job.marketing_phase;
      const tab=["accepted","archived"].includes(phase)?"History":phase?"Open":"Open or History";
      box.append(el("p","oc-sub","Marketing · Aster brief #"+job.marketing_project+
        (briefStages[phase]?" · "+briefStages[phase]:"")+". See "+tab+" in Aster’s briefs below."));
    } else if (job.marketing_requested) {
      const note=canBrief(job)?"Choose Send to Marketing to create the brief.":
        !job.current || ["cancelled","failed","stale"].includes(job.status)?"Review the job before continuing.":
        "Waiting for pull request confirmation.";
      box.append(el("p",canBrief(job)?"oc-alert":"oc-sub","Marketing requested. No brief yet. "+note));
    }
    if (job.description) {
      const issue=el("details","oc-issue");
      const text=el("p");
      issue.append(el("summary","","Original issue · private"),text);
      issue.ontoggle=()=>{text.textContent=issue.open?job.description:"";};
      box.append(issue);
    }
    const review=el("details","oc-patch");
    review.append(el("summary","",job.patch?"Review patch":"Commit details"),
      el("code","","Base "+job.base));
    if (job.branch) review.append(el("code","",(job.status==="opened" || job.pr_url?"PR branch ":"Proposed PR branch ")+job.branch));
    if (job.head) review.append(el("code","","Head "+job.head));
    if (job.artifacts) {
      const files=el("div","oc-files");
      const status=el("span","oc-sub");
      status.role="status";
      const copy=button("Copy path",async()=>{
        copy.disabled=true;
        try {
          await navigator.clipboard.writeText(job.artifacts);
          status.textContent="Path copied.";
        } catch {
          status.textContent="Select the path above and copy it manually.";
        } finally { copy.disabled=false; }
      });
      files.append(el("p","oc-sub","Private folder · detached checkout, change.patch and logs"),
        el("code","",job.artifacts),copy,status);
      review.append(files);
    }
    if (job.patch) review.append(el("pre","",job.patch));
    box.append(review);
    if (job.drafts?.length) {
      const drafts=el("details","oc-copies");
      drafts.append(el("summary","","Local drafts · "+job.drafts.length));
      for (const draft of job.drafts)
        drafts.append(el("h4","",draft.channel),el("p","",draft.text));
      box.append(drafts);
    }
    if (!job.head && job.previous?.head && job.previous.id<job.id) box.append(previousReview(job.previous));
    return box;
  }

  function mount(host, options) {
    const {act}=options || host;
    const root=el("section","oc-board");
    root.hidden=true;
    root.setAttribute("aria-label","Daily work queue");
    const top=el("div","oc-bar");
    const add=button("New case",()=>edit("create"),"primary");
    const assign=button("Assign issue",()=>edit("code_issue"));
    const fixes=button("",()=>edit("improve_studio"));
    fixes.setAttribute("aria-haspopup","dialog");
    const shortcuts=el("div","oc-actions");
    shortcuts.append(fixes,assign,add);
    top.append(el("h2","","Daily work"),shortcuts);
    const setup=el("details","oc-setup oc-sub");
    setup.append(el("summary","","Set up a repository to code issues"),
      el("p","","Run once from the Studio folder, then refresh."),
      el("code","","python3 -m studio.org_coding register --repo /path/to/checkout --name owner/repo"),
      el("p","","Each repository stays pinned to its current commit until you register it again. To allow GitHub pull requests, add --allow-pr --target main."));
    const paused=el("p","oc-sub","Start the organization with Codex to assign coding work.");
    const tools=el("div","oc-tools");
    const search=el("input");
    search.type="search";
    search.placeholder="Find a case or lead";
    search.setAttribute("aria-label",search.placeholder);
    let filter="open", limit=5, data, signature, editor, disposed=false;
    const filters=new Map(), versions=new WeakMap(), briefReceipts=new Map();
    const fixRevisions=new Map();
    // A receipt can arrive before the next refresh of the review queue.
    const retiredReviews=new Set();
    const pendingReviews=s=>(s?.pending_reviews || []).filter(j=>!retiredReviews.has(reviewKey(j)));
    const retireAllowed=j=>{
      if (!canRetire(j)) return false;
      const item=data.cases.find(row=>row.id===j.case_id);
      return !item || (item.status!=="answered" && item.revision===j.case_revision &&
        item.coding?.id===j.id && item.coding.head===j.head);
    };
    let receipt, waitingSettings, closedFix;
    function matchesReceipt(c) {
      return c.id===receipt?.case_id && c.revision>=receipt.revision &&
        (!receipt.job_id || (c.coding?.id===receipt.job_id &&
          (!receipt.request_id || c.coding.request_id===receipt.request_id) &&
          (!receipt.project_id || c.coding.marketing_project===receipt.project_id)));
    }
    function showCase(item) {
      if (!item) return;
      filter=groups.open(item)?"open":"answered";
      search.value="#"+item.id;
      draw();
      const panel=list.querySelector(".oc-card");
      if (panel) { panel.open=true; panel.querySelector("summary").focus(); }
    }
    const reveal=button("View case",()=>showCase(data.cases.find(matchesReceipt)),"jump");
    reveal.hidden=true;
    const list=el("div","oc-list"), notice=el("p","oc-notice");
    notice.role="status";
    const more=button("Show more",()=>{limit+=10; draw();});
    const dialog=el("dialog","oc-dialog");
    dialog.setAttribute("aria-labelledby","oc-title");
    const groups={
      open:c=>c.status!=="answered",
      decisions:c=>Boolean(c.decision),
      overdue:c=>c.overdue,
      answered:c=>c.status==="answered"
    };
    for (const key of Object.keys(groups)) {
      const item=button("",()=>{filter=key; limit=5; draw();});
      filters.set(key,item);
      tools.append(item);
    }
    search.oninput=()=>{limit=5; draw();};
    tools.append(search);
    root.append(top,setup,paused,tools,notice,reveal,list,more,dialog);
    if (options) host.append(root);

    function card(c, expanded) {
      const panel=el("details","oc-card");
      panel.dataset.caseId=c.id;
      panel.open=expanded;
      const head=el("summary");
      const info=el("div","oc-info");
      const job=c.coding;
      const usage=job?job.calls+" of "+(job.max_calls || 5)+" Codex calls":c.remaining_calls+" of "+c.call_budget+" calls left (est.)";
      info.append(el("strong","",c.title),el("span","oc-sub","#"+c.id+" · "+c.lead_name+" · "+usage));
      if (job) {
        const stale=!job.current && !reviewed(job);
        info.append(el("span",stale || ["uncertain","failed","revision_requested"].includes(job.status)?"oc-alert":"oc-state",
          "Code · "+(stale && job.status!=="uncertain"?"Out of date":jobStates[job.status])));
      }
      const due=el("div","oc-due");
      const closed=completed(c) && c.history?.some(e=>e.revision===c.revision && e.operation==="close_improvement");
      due.append(el("span",c.status==="uncertain"?"oc-alert":"oc-state",closed?history.close_improvement:completed(c)?"Completed":states[c.status]),
        el("span",c.overdue?"oc-alert":"oc-sub",c.status==="answered"?(completed(c)?"":"Checked ")+when(c.answered_at || c.updated_at):
          (c.overdue?"Overdue · ":"Due ")+when(c.due_at)));
      head.append(info,due);
      if (c.decision) head.append(el("div","oc-decision","Your decision · "+c.decision));
      if (c.needs_assignment && c.status!=="answered")
        head.append(el("div","oc-decision","Lead retired · edit the plan to assign a new lead."));
      const body=el("div","oc-body");
      function block(title,text,cls) {
        const part=el("div",cls);
        part.append(el("h4","",title),typeof text==="string"?el("p","",text):text);
        body.append(part);
      }
      block("Next action",c.next_action);
      block("Acceptance criteria",c.criteria);
      if (c.evidence) block("Latest evidence",link(c.evidence));
      const threads=el("div","oc-threads");
      for (const item of c.threads || []) {
        const row=el("div");
        row.append(el("span","oc-sub",states[item.status]+" · "),link(item.url));
        if (item.reply_url) row.append(" · ",link(item.reply_url,"Public reply ↗"));
        for (const source of item.sources || []) {
          if (source.url===item.url || source.url===item.reply_url) continue;
          const extra=el("div","oc-sub");
          extra.append(source.kind==="reply"?"Earlier reply · ":"Question · ",link(source.url));
          row.append(extra);
        }
        threads.append(row);
      }
      if (threads.childElementCount) block("Public threads",threads);
      if (c.draft) {
        const copy=el("div");
        copy.append(el("p","",c.draft));
        if (c.citation) copy.append(link(c.citation));
        block("Local draft",copy,"oc-draft");
      }
      if (c.engineering) body.append(engineering(c.engineering,job));
      if (job) body.append(coding(job));
      const actions=el("div","oc-actions");
      const operations=c.status==="answered"?["reopen","link"]:
        [c.decision?"resolve":"decision","plan","link","evidence","draft","wait","uncertain"];
      if (c.status!=="answered" && !c.decision && c.draft && c.threads?.length) operations.unshift("verify");
      if (cancellable(job)) operations.unshift("cancel_coding");
      else if (openForCode(c) && data.repositories?.length) {
        if (canStart(job)) operations.unshift("code_issue");
        else if (canPublish(job,data.repositories.find(r=>r.name===job.repo))) operations.unshift("retry_pr");
      }
      if (canReview(c,true)) operations.unshift("revise_code");
      if (canReview(c)) operations.unshift("accept_code");
      if (canBrief(job)) operations.push("brief_code");
      for (const op of operations) {
        const label=op==="retry_pr" && job.status==="uncertain"?"Check and retry PR":labels[op];
        const b=button(label,()=>edit(op,c),["resolve","verify","accept_code"].includes(op)?"primary":"");
        if (op==="code_issue" || op==="retry_pr") b.disabled=data.coding_enabled!==true;
        b.dataset.operation=op;
        actions.append(b);
      }
      body.append(actions);
      const records=el("details","oc-history");
      records.append(el("summary","","Recent activity · revision "+c.revision));
      for (const event of c.history || []) {
        const entry=el("div");
        entry.append(el("strong","",history[event.operation] || event.operation),
          el("span","oc-sub"," · v"+event.revision+" · "+when(event.at)));
        if (event.note) entry.append(el("p","",event.note));
        if (event.evidence) entry.append(["accepted","revision_requested"].includes(event.operation)?
          el("code","","Head "+event.evidence):link(event.evidence));
        if (event.request_id) entry.append(el("small","oc-sub","Receipt "+event.request_id));
        records.append(entry);
      }
      body.append(records);
      panel.append(head,body);
      return panel;
    }

    function draw() {
      const all=data.cases;
      const settings=data.improvement;
      fixes.hidden=!settings;
      if (settings) {
        if (settings.registration!==waitingSettings?.registration || settings.revision!==waitingSettings?.revision)
          waitingSettings=null;
        const waiting=!!waitingSettings;
        fixes.disabled=waiting || !Number.isSafeInteger(settings.revision) || settings.revision<0 ||
          typeof settings.enabled!=="boolean" || (!settings.enabled && (!settings.registration || !settings.base));
        const pending=pendingReviews(settings).length;
        fixes.textContent="Studio fixes · "+(waiting?"Checking…":fixMode(settings)+
          (settings.enabled && settings.continuous?" · Continuous":"")+(pending?" · "+pending+" to review":""));
      }
      assign.hidden=!data.repositories?.length;
      assign.disabled=data.coding_enabled!==true;
      setup.hidden=!Array.isArray(data.repositories) || !!data.repositories.length;
      paused.hidden=assign.hidden || !assign.disabled;
      reveal.hidden=!all.some(matchesReceipt);
      const q=search.value.trim().toLowerCase();
      tools.hidden=!all.length&&!q;
      for (const [key,b] of filters) {
        const title={open:"Open",decisions:"Your decision",overdue:"Overdue",
          answered:all.some(completed)?"Recently completed":"Recently answered"}[key];
        b.textContent=title+" "+all.filter(groups[key]).length;
        b.setAttribute("aria-pressed",String(key===filter));
      }
      const rows=all.filter(groups[filter]).filter(c=>/^#[0-9]+$/.test(q)?q==="#"+c.id:!q ||
        ["#"+c.id,c.title,c.lead_name,c.decision,c.next_action,states[c.status],c.coding?.repo,...(c.threads || []).flatMap(t=>[t.url,t.reply_url,...(t.sources || []).map(s=>s.url)])]
          .some(s=>s?.toLowerCase().includes(q)));
      rows.sort(filter==="answered"?(a,b)=>b.answered_at-a.answered_at:
        (a,b)=>Number(!!b.decision)-Number(!!a.decision)||a.due_at-b.due_at||a.id-b.id);
      const previous=new Map([...list.querySelectorAll(".oc-card")].map(p=>[+p.dataset.caseId,p]));
      const nodes=rows.slice(0,limit).map(c=>{
        // A confirmed brief can precede the next poll. Keep an old snapshot
        // from offering a second handoff for the same commit.
        const sent=briefReceipts.get(c.coding?.id);
        if (sent && sent.case_id===c.id && sent.head===c.coding.head && sent.url===c.coding.pr_url && !c.coding.marketing_project)
          c={...c,coding:{...c.coding,marketing_project:sent.project_id}};
        const prior=previous.get(c.id);
        const version=JSON.stringify([c,data.coding_enabled,data.repositories]);
        if (prior && versions.get(prior)===version) return prior;
        const node=card(c,prior?.open || false);
        versions.set(node,version);
        const sameJob=c.coding && prior?.querySelector(".oc-coding")?.dataset.jobId===String(c.coding.id);
        const keep=[".oc-history",".oc-engineering"];
        if (sameJob) keep.push(".oc-issue",".oc-patch",".oc-copies",".oc-previous");
        for (const selector of keep) {
          const panel=node.querySelector(selector);
          if (panel) panel.open=prior?.querySelector(selector)?.open || false;
        }
        return node;
      });
      if (!nodes.length) nodes.push(el("p","oc-sub",!all.length?
        (assign.hidden?"Add a public issue or question to assign a lead and plan a reply.":
          "Assign an issue to Engineering or open a case for a public question."):q?
          "No matches in this view.":"No cases in this view."));
      const focused=document.activeElement?.closest(".oc-card");
      const kept=new Set(nodes);
      for (const old of [...list.children]) if (!kept.has(old)) old.remove();
      nodes.forEach((node,index)=>{
        if (list.children[index]!==node) list.insertBefore(node,list.children[index] || null);
      });
      if (focused && !focused.isConnected)
        nodes.find(node=>node.dataset.caseId===focused.dataset.caseId)?.querySelector("summary").focus({preventScroll:true});
      more.hidden=limit>=rows.length;
      more.textContent="Show more ("+Math.max(0,rows.length-limit)+" left)";
    }

    function close() {
      editor=null;
      if (dialog.open) dialog.close();
      dialog.replaceChildren();
    }
    function edit(op,c,{changeSettings=false,retire=null}={}) {
      if (disposed || editor) return;
      const improve=op==="improve_studio", closing=op==="close_improvement";
      const settings=(improve || closing) && {...data.improvement};
      const last=retire || settings.last_job;
      function sameFix(state) {
        if (retire) return pendingReviews(state).some(j=>retireAllowed(j) && reviewKey(j)===reviewKey(retire) &&
          j.status===retire.status && j.pr_url===retire.pr_url);
        const next=state.last_job;
        return canCloseFix(next) && next.id===last.id && next.case_id===last.case_id &&
          next.case_revision===last.case_revision && next.status===last.status && next.head===last.head;
      }
      const enabling=improve && (!settings.enabled || changeSettings);
      const start=op==="code_issue", publish=op==="retry_pr", stop=op==="cancel_coding";
      const revise=op==="revise_code", reviewing=revise || op==="accept_code";
      const brief=op==="brief_code";
      const codingAction=start || publish || stop || reviewing || brief;
      const repos=data.repositories || [], job=c?.coding;
      const repoAtOpen=name=>repos.find(r=>r.name===name);
      if ((start || publish) && data.coding_enabled!==true) return;
      notice.textContent="";
      reveal.hidden=true;
      receipt=null;
      const priorIds=op==="create"?new Set(data.cases.map(row=>row.id)):null;
      const title=el("h2","",retire?"Retire Studio review":start && !c?"Assign issue":labels[op]);
      title.id="oc-title";
      const form=el("form","oc-form");
      form.onsubmit=e=>e.preventDefault();
      const fields=el("fieldset");
      const hint=el("p","oc-sub","Records stay in the private desk. Saving doesn’t send a reply or start a model call.");
      const error=el("p","oc-alert");
      error.role="alert";
      const controls=el("div","oc-actions");
      const cancel=button(stop?"Keep working":"Cancel",close);
      const save=button(({create:"Add case",link:"Link thread",draft:"Save draft",
        improve_studio:changeSettings?"Save Studio settings":enabling?"Enable Studio fixes":"Disable Studio fixes",
        close_improvement:retire?"Retire review":"Close case",
        code_issue:"Start coding",cancel_coding:"Cancel job",retry_pr:job?.status==="uncertain"?"Check and retry PR":"Open pull request",
        accept_code:"Mark complete",revise_code:"Save request",brief_code:"Create brief",
        verify:"Record verified reply",reopen:"Reopen case",resolve:"Record decision"})[op] || "Save",submit,"primary");
      const saveLabel=save.textContent;
      controls.append(cancel,save);
      form.append(title);
      if (c) form.append(el("strong","","#"+c.id+" · "+c.title+" · v"+c.revision));
      form.append(hint,fields,error,controls);
      dialog.replaceChildren(form);
      function confirmed(result) {
        close();
        if (closing) {
          if (retire) {
            retiredReviews.add(reviewKey(retire));
            draw();
            notice.textContent="Case #"+last.case_id+" · Job #"+last.id+" · Studio review retired. No approval recorded. GitHub is unchanged.";
            return;
          }
          closedFix={id:last.id,case_id:last.case_id,case_revision:last.case_revision};
          notice.textContent="Case #"+last.case_id+" · Job #"+last.id+" closed without a fix.";
          return;
        }
        receipt=codingAction?{...result,request_id:requestId}:result;
        const existed=priorIds && (priorIds.has(result.case_id) || result.revision>1);
        const message={code_issue:"Coding request confirmed.",cancel_coding:"Cancellation request recorded.",
          retry_pr:"GitHub check requested.",accept_code:"Completed locally.",
          brief_code:"Marketing · Aster brief #"+result.project_id+". See Open in Aster’s briefs below.",
          revise_code:"Changes saved. Choose Code this issue to assign another run."};
        if (brief) {
          briefReceipts.set(job.id,{...result,head:job.head,url:job.pr_url});
          draw();
        }
        notice.textContent="Case #"+result.case_id+" · "+(codingAction?
          "Job #"+result.job_id+" · "+message[op]:
          "revision "+result.revision+" confirmed."+(existed?" This discussion already had a case. The existing plan was kept.":""));
        reveal.hidden=!data.cases.some(matchesReceipt);
      }
      function codingChange(latest) {
        if (c && (latest?.revision!==c.revision || latest.coding?.id!==job?.id))
          return "This case or coding job changed.";
        if (stop) return cancellable(latest.coding)?"":"This job can no longer be cancelled.";
        if (reviewing) return canReview(latest,revise) && latest.coding.head===job.head &&
          latest.coding.status===job.status?"":"This patch changed.";
        if (brief || publish) {
          const next=latest.coding;
          if (next.head!==job.head || next.status!==job.status || next.repo!==job.repo || next.pr_url!==job.pr_url ||
              next.marketing_requested!==job.marketing_requested || next.marketing_project!==job.marketing_project ||
              next.request_id!==job.request_id) return "The pull request or Marketing request changed.";
          if (brief) return canBrief(next)?"":"The pull request is no longer current.";
        }
        if (data.coding_enabled!==true) return "The organization stopped.";
        if (c && (!openForCode(latest) || (start && !canStart(latest.coding)))) return "This case changed.";
        const name=publish?job.repo:inputs.repo.value;
        if (!name) return "";
        const prior=repoAtOpen(name), repo=data.repositories?.find(r=>r.name===name);
        if (!prior || !repo || prior.base!==repo.base || prior.target!==repo.target || prior.runner!==repo.runner ||
            prior.can_submit!==repo.can_submit || prior.registration!==repo.registration)
          return "The repository settings or base commit changed.";
        if (publish && !canPublish(latest.coding,repo)) return "The pull request or commit changed.";
        return "";
      }
      let requestId, forget, retry, submitted, updateOutcome, stale="";
      const current=editor={busy:false, check(){
        if (improve || closing) {
          // The board can refresh before, after or instead of the POST response.
          const next=data.improvement;
          const same=next && next.base===settings.base && next.registration===settings.registration &&
            next.repo===settings.repo && next.target===settings.target &&
            next.can_submit===settings.can_submit;
          const unchanged=same && next.revision===settings.revision && samePermission(next,settings);
          if (improve) updateOutcome(!stale && unchanged?next:null);
          if (closing && requestId) {
            const row=data.cases.find(r=>r.id===last.case_id);
            const outcome=next?.last_job;
            if ((!retire && outcome?.id===last.id && outcome.case_id===last.case_id &&
                 outcome.case_revision===last.case_revision+1 && outcome.owner_review==="closed") ||
                (row?.coding?.id===last.id && (!retire || row.coding.head===last.head) &&
                 row.history?.some(e=>e.request_id===requestId &&
                 e.operation==="close_improvement" && e.revision===last.case_revision+1))) {
              forget?.();
              confirmed();
              return;
            }
          }
          if (improve && !stale && submitted && same && next.revision===settings.revision+1 &&
              samePermission(next,submitted)) {
            forget?.();
            close();
            notice.textContent="Studio fix settings updated.";
          } else if (stale || !unchanged || (closing && !sameFix(next))) {
            stale ||= closing?"The Studio case or its settings changed.":"Studio settings changed.";
            save.disabled=fields.disabled=true;
            if (inputs.approved) inputs.approved.checked=false;
            error.textContent=stale+" Reopen Studio fixes to review the current settings.";
          }
          return;
        }
        if (requestId) {
          for (const row of data.cases) {
            if (c && c.id!==row.id) continue;
            if (codingAction) {
              const saved=row.coding;
              if (saved?.request_id!==requestId || saved.case_id!==row.id ||
                  (start?saved.id===job?.id:saved.id!==job.id)) continue;
              if (reviewing && (row.revision!==c.revision+1 || saved.head!==job.head ||
                  saved.status!==(revise?"revision_requested":"accepted"))) continue;
              if (brief && (row.revision!==c.revision || saved.head!==job.head || saved.pr_url!==job.pr_url ||
                  !projectId(saved.marketing_project))) continue;
              if (publish && (row.revision!==c.revision || saved.head!==job.head)) continue;
              if (inputs.marketing?.checked && !saved.marketing_requested && !projectId(saved.marketing_project)) continue;
              forget?.();
              confirmed({case_id:row.id,revision:row.revision,job_id:saved.id,
                ...(brief?{project_id:saved.marketing_project}:{})});
              return;
            }
            const event=row.history?.find(item=>item.request_id===requestId);
            if (event) {
              forget?.();
              confirmed({case_id:row.id,revision:event.revision});
              return;
            }
          }
        }
        if (current.busy) return;
        const latest=c && data?.cases.find(row=>row.id===c.id);
        if (codingAction) {
          const reason=codingChange(latest);
          if (reason) {
            save.disabled=true;
            if (inputs.approved) inputs.approved.checked=false;
            error.textContent=reason+" Copy any edits, then reopen to review.";
          }
          return;
        }
        if (retry) return;
        if (inputs.lead_id?.value && !data.leads.some(m=>m.id===inputs.lead_id.value)) {
          save.disabled=true;
          error.textContent="The selected lead is no longer active. Copy any edits, then reopen to choose an active lead.";
          return;
        }
        if (c && latest?.revision!==c.revision) {
          save.disabled=true;
          error.textContent="This case changed. Copy any edits, then reopen the current version.";
        } else if (c && ["draft","verify"].includes(op) &&
            (latest.engineering?.id!==c.engineering?.id || latest.engineering?.current!==c.engineering?.current)) {
          save.disabled=true;
          error.textContent="Engineering evidence changed. Copy any edits, then reopen to review the latest receipt.";
        }
      }};
      dialog.oncancel=e=>{e.preventDefault(); if (!current.busy) close();};
      const inputs={};
      function field(name,label,type="text",initial="",limit=500) {
        const wrap=el("label");
        const node=el(type==="textarea" || type==="select"?type:"input");
        if (node.tagName==="INPUT") node.type=type;
        node.name=name;
        node.required=true;
        if (type==="checkbox") {
          if (improve || closing) node.autocomplete="off";
          wrap.className="oc-confirm";
          wrap.append(node,el("span","",label));
        } else {
          if (type==="number") { node.min=0; node.max=10000; }
          else if (type!=="select") node.maxLength=limit;
          node.value=initial;
          wrap.append(el("span","",label),node);
        }
        node.oninput=()=>{
          node.setCustomValidity("");
          // Approval belongs to the exact inputs the owner reviewed.
          if (inputs.approved && (((codingAction || improve) && name!=="approved") ||
              ["url","reply_url","observed"].includes(name))) inputs.approved.checked=false;
        };
        fields.append(wrap);
        inputs[name]=node;
        return node;
      }
      function select(name,label,choices,value) {
        const node=field(name,label,"select");
        node.append(new Option("Select…",""));
        for (const [id,text] of choices) node.append(new Option(text,id));
        node.value=value || "";
        return node;
      }
      function marketingOption(pending=false) {
        const label=pending?"Already requested. Marketing drafts wait for PR confirmation.":
          "Optional. Request Marketing drafts after PR confirmation.";
        const node=field("marketing",label+" "+marketingScope,"checkbox");
        node.required=false;
        node.checked=node.disabled=pending;
        return node;
      }
      if (retire) {
        hint.textContent="This only retires the out-of-date review in Studio. It records no approval and makes no changes on GitHub.";
        fields.append(el("strong","","Case #"+last.case_id+" · Job #"+last.id+" · "+jobStates[last.status]),
          el("code","oc-base","Head "+last.head));
        field("approved","I want to retire this Studio review.","checkbox");
      } else if (closing) {
        hint.textContent="Close this Studio case locally without accepting a patch. This won’t rerun tests, open a pull request or change future assignments.";
        fields.append(el("strong","","Case #"+last.case_id+" · Job #"+last.id+" · "+(jobStates[last.status] || last.status)));
        field("approved","I reviewed this job and want to close the case without a fix.","checkbox");
      }
      if (improve) {
        function cadence(continuous) {
          hint.textContent="While the organization runs, Aster can assign "+(continuous?
            "another independent fix as soon as a tested patch or pull request awaits review.":
            "at most one issue per 24 hours.")+
            " Each fix uses up to 5 Codex calls from the shared allowance in an isolated checkout. No merge or deployment.";
        }
        cadence(settings.enabled && settings.continuous);
        fields.append(el("strong","","Private · "+studioRepo),
          el("code","oc-base",(settings.target?settings.target+" · ":"")+"Base "+settings.base));
        const reason=el("p","oc-sub"), outcome=el("p");
        const closeFix=button(labels.close_improvement,()=>{
          if (editor!==current || current.busy || stale || !canCloseFix(data.improvement?.last_job)) return;
          close();
          edit("close_improvement");
        });
        fields.append(reason,outcome,closeFix);
        const reviewCase=job=>data.cases.find(item=>item.id===job.case_id && item.coding?.id===job.id &&
          item.coding.head===job.head);
        const showReviews=fixList(fields,"Awaiting review",(row,{job,title,showRetire})=>{
          const jump=button("Case #"+job.case_id,()=>{
            const item=reviewCase(job);
            if (editor!==current || current.busy || stale || !item) return;
            close();
            showCase(item);
          },"jump");
          jump.disabled=title==null;
          const links=el("div","oc-bar");
          links.append(jump);
          const pr=job.status==="opened" && studioPR.exec(job.pr_url);
          if (pr) links.append(link(job.pr_url,"GitHub PR #"+pr[1]+" ↗"));
          if (showRetire) links.append(button("Retire review for case #"+job.case_id,()=>{
            if (editor!==current || current.busy || stale || !retireAllowed(job)) return;
            close();
            edit("close_improvement",null,{retire:job});
          }));
          const status=job.current?jobStates[job.status]:jobStates.stale;
          const head=typeof job.head==="string" && job.head.slice(0,10);
          row.append(el("strong","",title ?? "Case unavailable"),
            el("p",job.current?"oc-sub":"oc-alert","Job #"+job.id+" · "+status+(head?" · "+head:"")),links);
        });
        const showVoice=voiceSignals(fields);
        const showIdeas=fixList(fields,"Possible fixes",(idea,item)=>{
          idea.append(el("strong","",item.title+(item.count>1?" · "+item.count+" times":"")),
            el("p","oc-sub",item.criteria));
        });
        updateOutcome=state=>{
          const reviews=pendingReviews(state);
          showReviews(reviews.map(job=>({job,title:reviewCase(job)?.title,showRetire:retireAllowed(job)})));
          showVoice(state?.voice);
          showIdeas(state?.opportunities);
          if (!state) { reason.hidden=outcome.hidden=closeFix.hidden=true; return; }
          const job=state.last_job;
          // A successful closure receipt can beat the board refresh.
          const recorded=job && closedFix && closedFix.id===job.id && closedFix.case_id===job.case_id &&
            closedFix.case_revision===job.case_revision;
          const wait=state.enabled && !state.continuous && state.next_at>Date.now()/1000;
          reason.textContent=[!recorded && state.reason,wait && "Current 24-hour limit ends "+when(state.next_at)+"."].filter(Boolean).join(" ");
          reason.hidden=!reason.textContent;
          outcome.hidden=!state.active_job && (!job || reviews.some(row=>row.id===job.id) || retiredReviews.has(reviewKey(job)));
          const status=job && (recorded || job.owner_review==="closed"?history.close_improvement:
            job.current===false && !reviewed(job) && !canCloseFix(job)?jobStates.stale:jobStates[job.status] || job.status);
          outcome.textContent=state.active_job && state.active_job!==job?.id?"Active job #"+state.active_job:
            job?"Case #"+job.case_id+" · Job #"+job.id+" · "+status:"";
          closeFix.hidden=recorded || !canCloseFix(job);
        };
        updateOutcome(settings);
        if (enabling) {
          fields.append(el("p","oc-sub","Studio sends the issue and selected source code to Codex. "+
            (allowsPR(settings)?"Patches stay local unless you allow GitHub pull requests.":"Patches stay local.")));
          const pr=allowsPR(settings) && field("submit_pr","Push branches and open GitHub pull requests for human review.","checkbox");
          const continuous=field("continuous","Let Aster start the next independent fix while reviews wait. This removes the 24-hour limit.","checkbox");
          continuous.required=false;
          continuous.checked=changeSettings && settings.continuous===true;
          const approval=field("approved","","checkbox");
          function scope() {
            approval.checked=false;
            cadence(continuous.checked);
            approval.nextElementSibling.textContent=(pr?.checked?"I approve recurring fixes and GitHub pull requests":
              "I approve recurring local fixes")+(continuous.checked?" without the 24-hour limit.":" within these limits.");
          }
          if (pr) {
            pr.required=false;
            pr.checked=changeSettings && settings.submit_pr;
            pr.onchange=scope;
          }
          continuous.onchange=scope;
          scope();
        } else {
          fields.append(button("Change settings",()=>{
            if (editor!==current || current.busy || stale) return;
            close();
            edit(op,null,{changeSettings:true});
          }),el("p","","Disabling stops future assignments. Existing jobs can still finish."));
        }
      }
      if (start) {
        hint.textContent=(job?.status==="revision_requested"?"The original issue and requested changes are included. ":
          c?"The case plan is included. ":"Engineering will own the new case. ")+
          "Studio sends the issue and selected source code to Codex to prepare and test a patch.";
        const repo=select("repo","Repository",repos.map(r=>[r.name,r.name]),repos.length===1?repos[0].name:"");
        const base=el("code","oc-base");
        const suite=el("p","oc-sub");
        fields.append(base,suite);
        const description=field("description",c?"Additional instructions (optional)":"Issue description","textarea","",4000);
        description.required=!c;
        description.placeholder=c?"Add any constraints or test expectations.":"What went wrong? What should happen instead?";
        const pr=field("submit_pr","Push the branch and open a pull request on GitHub","checkbox");
        pr.required=false;
        const destination=el("p","oc-sub");
        fields.append(destination);
        const marketing=marketingOption();
        const approval=field("approved","","checkbox");
        function review() {
          const target=repoAtOpen(repo.value);
          marketing.checked=approval.checked=false;
          marketing.parentElement.hidden=marketing.disabled=!pr.checked;
          destination.textContent=pr.checked?"GitHub · "+target.name+" → "+target.target+". Open for review only. No merge.":
            target && !allowsPR(target)?"Local only. This repository has no GitHub submission configured.":
            "Local only. Nothing will be pushed to GitHub.";
          approval.nextElementSibling.textContent=pr.checked?"I approve opening this pull request and up to 5 Codex calls for coding.":
            "I approve up to 5 Codex calls for a local patch.";
        }
        repo.onchange=()=>{
          const target=repoAtOpen(repo.value);
          base.textContent=target?target.target+" · Base "+target.base:"";
          suite.textContent=localSuite(target?.runner);
          suite.hidden=!suite.textContent;
          pr.checked=approval.checked=false;
          pr.disabled=!allowsPR(target);
          review();
          current.check();
        };
        pr.onchange=review;
        repo.onchange();
      }
      if (publish) {
        const target=repoAtOpen(job.repo);
        hint.textContent="Use the existing commit for job #"+job.id+". No new coding run or merge.";
        fields.append(el("strong","","GitHub · "+job.repo+" → "+target.target),
          el("code","oc-base","Head "+job.head));
        if (job.status==="uncertain") fields.append(el("p","oc-alert",
          "The last submission was unconfirmed. Studio will check GitHub before retrying."));
        marketingOption(job.marketing_requested===true);
        field("approved","I approve pushing this branch and opening a pull request on GitHub.","checkbox");
      }
      if (brief) {
        hint.textContent=marketingScope+" If the organization is stopped, the brief waits until you start it.";
        fields.append(el("strong","",job.repo+" · Job #"+job.id),link(job.pr_url),el("code","oc-base","Head "+job.head));
        field("approved","I approve sending this pull request to Marketing for drafts.","checkbox");
      }
      if (stop) hint.textContent="Stop job #"+job.id+" in "+job.repo+"? Calls already made still count."+
        (job.head && job.submit_pr?" Check GitHub separately. A previous submission may still have opened a pull request.":"");
      if (reviewing) {
        hint.textContent=revise?"Save your feedback now. A new run requires a separate coding assignment.":
          "Complete this case locally. Nothing will be published or merged."+
          (job.status==="ready" && canPublish(job,repoAtOpen(job.repo))?" If you want a GitHub pull request, open it before completing the case.":"");
        fields.append(el("strong","",job.repo+" · Job #"+job.id),el("code","oc-base","Head "+job.head));
        field("note",revise?"Requested changes":"Review note (optional)","textarea","",800).required=revise;
        field("approved",revise?"I reviewed this patch and want these changes.":"I reviewed this patch and accept the work.","checkbox");
      }
      if (c?.draft && op==="plan")
        hint.textContent="Changing the lead, acceptance criteria or next action clears the draft and citation. Editing the due date or call estimate keeps both.";
      if (c?.draft && (op==="wait" || op==="link"))
        hint.textContent="This can clear the current draft. Copy anything you want to keep before continuing.";
      if (op==="create" || op==="link") {
        if (!c) field("title","Issue or question","text","",120);
        field("url","Public thread URL","url").placeholder="https://github.com/syscoin/syscoin/issues/42";
        fields.append(el("p","oc-sub","Use a Syscoin GitHub issue, pull request, comment or X post. Link related questions to the same case."));
        field("approved","I approve adding this public link to the team’s queue.","checkbox");
      }
      if (op==="create" || op==="plan") {
        select("lead_id","Assigned lead",data.leads.map(m=>[m.id,m.name+" · "+m.role]),c?.lead_id);
        field("due_at","Due date and time · "+Intl.DateTimeFormat().resolvedOptions().timeZone,
          "datetime-local",c?localInput(c.due_at):"");
        field("criteria","Acceptance criteria","textarea",c?.criteria);
        field("next_action","Next action","textarea",c?.next_action);
        field("call_budget","Call budget (estimate)","number",c?.call_budget ?? 0);
        if (c) field("remaining_calls","Estimated calls remaining","number",c.remaining_calls);
        fields.append(el("p","oc-sub","Estimates only. This plan grants no spending authority."));
      }
      if (op==="verify" || op==="reopen") {
        const threads=c.threads.filter(t=>op==="reopen" || t.status!=="answered");
        if (threads.length) {
          const picker=select("url","Public thread",threads.map(t=>[t.url,t.url]),threads.length===1?threads[0].url:"");
          const show=el("div","oc-sub");
          picker.onchange=()=>show.replaceChildren(picker.value?link(picker.value):"");
          picker.onchange();
          fields.append(show);
        }
      }
      if (op==="verify") {
        hint.textContent="Check the public reply yourself. Studio records your check without reading the platform. Flag uncertainty if you can’t confirm the exact answer.";
        fields.append(el("strong","","Saved draft"),el("p","oc-quote",c.draft));
        if (c.citation) fields.append(link(c.citation));
        field("reply_url","Public reply URL","url");
        field("observed","Paste the exact public reply","textarea","",1800);
        field("approved","I checked the linked public reply and its text matches this draft.","checkbox");
      }
      if (op==="draft") {
        hint.textContent="Save a cited draft here. The case remains open until you check the public answer for each thread.";
        field("draft","Reply draft","textarea",c.draft,1800);
      }
      if (op==="resolve") fields.append(el("p","oc-quote",c.decision));
      const question={evidence:"What did you confirm?",decision:"What needs your decision?",
        resolve:"Your decision",wait:"What release are you waiting for?",
        uncertain:"What still needs verification?",reopen:"Why is this open again?"}[op];
      if (question) field("note",question,"textarea","",800);
      if (op==="evidence" || op==="draft") {
        field("evidence","Evidence URL","url",op==="draft"?c.citation || c.evidence:"");
        fields.append(el("p","oc-sub","Use an HTTPS link to GitHub or a Syscoin site."));
      }
      dialog.showModal();
      async function submit() {
        if (current!==editor || current.busy || save.disabled) return;
        if (codingAction || improve || closing) {
          current.check();
          if (current!==editor || save.disabled) return;
        }
        error.textContent="";
        if (retry) return send(retry);
        const values={};
        for (const [key,node] of Object.entries(inputs)) {
          node.setCustomValidity("");
          if (key==="marketing" && (!node.checked || (start && !inputs.submit_pr.checked))) continue;
          if (node.type==="checkbox") values[key]=node.checked;
          else if (node.type==="number") values[key]=node.valueAsNumber;
          else if (key==="due_at") {
            const seconds=new Date(node.value).getTime()/1000;
            if (!Number.isFinite(seconds) || localInput(seconds)!==node.value)
              node.setCustomValidity("Select a valid local date and time.");
            values[key]=c && node.value===localInput(c.due_at)?c.due_at:seconds;
          } else {
            values[key]=key==="observed"?node.value:node.value.trim();
            if (node.required && !values[key]) node.setCustomValidity("Complete this field.");
          }
        }
        if (values.remaining_calls>values.call_budget)
          inputs.remaining_calls.setCustomValidity("Remaining calls cannot exceed the budget.");
        if (op==="verify" && values.observed!==c.draft) {
          error.textContent="The reply differs from this draft. Check the text or flag uncertainty.";
          inputs.observed.focus();
          return;
        }
        if (!form.reportValidity()) return;
        if (closing) {
          if (values.approved) return send({action:op,approved:true,case_id:last.case_id,
            job_id:last.id,revision:last.case_revision,...(retire?{head:retire.head}:{})});
          return;
        }
        if (improve) {
          if (enabling && (!values.approved || (values.submit_pr && !allowsPR(settings)))) return;
          const command={action:op,revision:settings.revision,registration:settings.registration,base:settings.base,
            enabled:enabling,approved:true,submit_pr:enabling && values.submit_pr===true};
          if (enabling && values.continuous) command.continuous=true;
          if (changeSettings && samePermission(settings,command)) {
            error.textContent="Change a setting before saving.";
            return;
          }
          return send(command);
        }
        if (codingAction) {
          const command={action:op,...(c?{case_id:c.id,revision:c.revision}:{}),...values};
          if (start) {
            const target=repoAtOpen(values.repo);
            if (!target || (values.submit_pr && !allowsPR(target))) return;
            command.base=target.base;
            if (target.registration || values.submit_pr || target.runner==="native") command.registration=target.registration;
            if (c) command.previous_job_id=job?.id || 0;
          } else {
            command.job_id=job.id;
            if (publish || reviewing || brief) command.head=job.head;
            if (reviewing) {
              command.action="review_code";
              command.decision=revise?"revise":"accept";
            }
          }
          return send(command);
        }
        if (op==="plan") {
          for (const key of Object.keys(values)) if (values[key]===c[key]) delete values[key];
          if (!Object.keys(values).length) {
            error.textContent="Change at least one part of the plan.";
            return;
          }
        }
        const action=c?{action:"case_update",case_id:c.id,revision:c.revision,operation:op,...values}:
          {action:"case_create",...values};
        await send(action);
      }
      async function send(action) {
        current.busy=fields.disabled=save.disabled=cancel.disabled=true;
        submitted=action;
        try {
          const result=await act(action,{onRequestId(id,clear){ requestId=id; forget=clear; }});
          if (editor!==current) return;
          if (improve) {
            current.busy=cancel.disabled=false;
            cancel.textContent="Close";
            waitingSettings={registration:settings.registration,revision:settings.revision};
            draw();
            error.textContent="Waiting for refreshed Studio settings…";
            current.check();
            return;
          }
          if (closing && (result?.case_id!==last.case_id || result.job_id!==last.id ||
              (retire && result.head!==undefined && result.head!==retire.head) ||
              result.revision!==last.case_revision+1)) {
            current.busy=cancel.disabled=false;
            error.textContent="Couldn’t confirm closure. Check the Studio case before retrying.";
            return;
          }
          if (codingAction && (!result?.job_id || !result.case_id || !result.revision ||
              (brief && !projectId(result.project_id)) ||
              (c && (result.case_id!==c.id || result.revision!==c.revision+(reviewing?1:0))) ||
              (start?result.job_id===job?.id:result.job_id!==job.id))) {
            current.busy=cancel.disabled=false;
            error.textContent="Couldn’t confirm the coding receipt. Check the case before retrying.";
            return;
          }
          confirmed(result);
        } catch (e) {
          if (editor!==current) return;
          current.busy=save.disabled=cancel.disabled=false;
          retry=e.status || !requestId?null:action;
          if ((improve || closing) && !retry) {
            submitted=null;
            if (e.status===409) stale=e.message || "Studio settings changed.";
          }
          fields.disabled=!!retry;
          if ((codingAction || improve || closing) && !retry && inputs.approved) inputs.approved.checked=false;
          if (retry) save.textContent="Retry same request";
          else save.textContent=saveLabel;
          error.textContent=e.message || "Couldn’t confirm this change. Check the latest activity before retrying.";
          current.check();
        }
      }
    }
    return {
      root,
      update(board) {
        if (disposed) return;
        const value=Array.isArray(board?.cases)?board:board?.cases;
        if (!Array.isArray(value?.cases)) {
          close();
          root.hidden=true;
          signature=data=null;
          list.replaceChildren();
          return;
        }
        // Re-pinning can start a new revision sequence. Ignore older permissions for the same checkout.
        const {registration,revision,repo}=value.improvement || {};
        const older=Number.isSafeInteger(revision) && revision<(fixRevisions.get(registration) ?? -1);
        data=older || (repo!==undefined && repo!==studioRepo)?{...value,improvement:null}:value;
        if (data.improvement && Number.isSafeInteger(revision)) fixRevisions.set(registration,revision);
        root.hidden=false;
        editor?.check();
        const next=JSON.stringify(data);
        if (next!==signature) { signature=next; draw(); }
      },
      hide() {
        close();
        for (const panel of list.querySelectorAll(".oc-previous[open]")) panel.open=false;
      },
      destroy() {
        disposed=true;
        close();
        data=signature=null;
        root.replaceChildren();
        root.remove();
      }
    };
  }
  window.StudioCases={mount};
})();
