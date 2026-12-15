// Private daily plan. All changes use the desk's versioned command and receipt path.
(() => {
  "use strict";
  const states={unanswered:"Unanswered", waiting_release:"Waiting for release",
    drafted:"Draft ready", uncertain:"Needs verification", answered:"Answered", reopened:"Reopened"};
  const labels={create:"New case", plan:"Edit plan", link:"Link thread", evidence:"Add evidence",
    decision:"Request decision", resolve:"Record decision", wait:"Wait for release", draft:"Draft reply",
    uncertain:"Flag uncertainty", verify:"Verify public reply", reopen:"Reopen"};
  const history={create:"Case opened",plan:"Plan changed",link:"Thread linked",evidence:"Evidence added",
    decision:"Decision requested",resolve:"Decision recorded",wait:"Waiting for release",draft:"Draft saved",
    uncertain:"Uncertainty flagged",verify:"Reply checked by owner",reopen:"Reopened"};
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
  function engineering(receipt) {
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
    group("Local checks",{patch_review:"Patch review",reproduction:"Reproduction",build:"Build",repeat:"Repeat",
      focused:"Focused tests",full:"Full suite"});
    group("Owner observations",{ci:"CI",draft_pr:"Pull request",review:"Review",merge:"Merge",
      release:"Release inclusion",deployment:"Deployment"});
    panel.append(el("p","oc-sub","The owner’s local tool refreshes this receipt. External observations keep their original dates."));
    return panel;
  }

  function mount(host, options) {
    const {act}=options || host;
    const root=el("section","oc-board");
    root.hidden=true;
    root.setAttribute("aria-label","Daily work queue");
    const top=el("div","oc-bar");
    const add=button("New case",()=>edit("create"),"primary");
    top.append(el("h2","","Daily work"),add);
    const tools=el("div","oc-tools");
    const search=el("input");
    search.type="search";
    search.placeholder="Find a case or lead";
    search.setAttribute("aria-label",search.placeholder);
    let filter="open", limit=5, data, signature, editor, disposed=false;
    const filters=new Map(), versions=new WeakMap();
    let receipt;
    const reveal=button("View case",()=>{
      const item=data.cases.find(c=>c.id===receipt?.case_id);
      if (!item) return;
      filter=groups.open(item)?"open":"answered";
      search.value="#"+item.id;
      draw();
      const panel=list.querySelector(".oc-card");
      if (panel) { panel.open=true; panel.querySelector("summary").focus(); }
    },"jump");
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
    root.append(top,tools,notice,reveal,list,more,dialog);
    if (options) host.append(root);

    function card(c, expanded) {
      const panel=el("details","oc-card");
      panel.dataset.caseId=c.id;
      panel.open=expanded;
      const head=el("summary");
      const info=el("div","oc-info");
      info.append(el("strong","",c.title),el("span","oc-sub","#"+c.id+" · "+c.lead_name+
        " · "+c.remaining_calls+" of "+c.call_budget+" calls left (est.)"));
      const due=el("div","oc-due");
      due.append(el("span",c.status==="uncertain"?"oc-alert":"oc-state",states[c.status]),
        el("span",c.overdue?"oc-alert":"oc-sub",c.status==="answered"?"Checked "+when(c.answered_at || c.updated_at):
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
      for (const item of c.threads) {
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
      block("Public threads",threads);
      if (c.draft) {
        const copy=el("div");
        copy.append(el("p","",c.draft));
        if (c.citation) copy.append(link(c.citation));
        block("Local draft",copy,"oc-draft");
      }
      if (c.engineering) body.append(engineering(c.engineering));
      const actions=el("div","oc-actions");
      const operations=c.status==="answered"?["reopen","link"]:
        [c.decision?"resolve":"decision","plan","link","evidence","draft","wait","uncertain"];
      if (c.status!=="answered" && !c.decision && c.draft) operations.unshift("verify");
      for (const op of operations) {
        const b=button(labels[op],()=>edit(op,c),op==="resolve" || op==="verify"?"primary":"");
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
        if (event.evidence) entry.append(link(event.evidence));
        if (event.request_id) entry.append(el("small","oc-sub","Receipt "+event.request_id));
        records.append(entry);
      }
      body.append(records);
      panel.append(head,body);
      return panel;
    }

    function draw() {
      const all=data.cases;
      reveal.hidden=!all.some(c=>c.id===receipt?.case_id && c.revision>=receipt.revision);
      const q=search.value.trim().toLowerCase();
      tools.hidden=!all.length&&!q;
      for (const [key,b] of filters) {
        const title={open:"Open",decisions:"Your decision",overdue:"Overdue",answered:"Recently answered"}[key];
        b.textContent=title+" "+all.filter(groups[key]).length;
        b.setAttribute("aria-pressed",String(key===filter));
      }
      const rows=all.filter(groups[filter]).filter(c=>/^#[0-9]+$/.test(q)?q==="#"+c.id:!q ||
        ["#"+c.id,c.title,c.lead_name,c.decision,c.next_action,states[c.status],...c.threads.flatMap(t=>[t.url,t.reply_url,...(t.sources || []).map(s=>s.url)])]
          .some(s=>s?.toLowerCase().includes(q)));
      rows.sort(filter==="answered"?(a,b)=>b.answered_at-a.answered_at:
        (a,b)=>Number(!!b.decision)-Number(!!a.decision)||a.due_at-b.due_at||a.id-b.id);
      const previous=new Map([...list.querySelectorAll(".oc-card")].map(p=>[+p.dataset.caseId,p]));
      const nodes=rows.slice(0,limit).map(c=>{
        const prior=previous.get(c.id);
        const version=JSON.stringify(c);
        if (prior && versions.get(prior)===version) return prior;
        const node=card(c,prior?.open || false);
        versions.set(node,version);
        for (const selector of [".oc-history",".oc-engineering"]) {
          const panel=node.querySelector(selector);
          if (panel) panel.open=prior?.querySelector(selector)?.open || false;
        }
        return node;
      });
      if (!nodes.length) nodes.push(el("p","oc-sub",!all.length?
        "Add a public issue or question to assign a lead and plan a reply.":q?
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
    function edit(op,c) {
      if (disposed || editor) return;
      notice.textContent="";
      reveal.hidden=true;
      receipt=null;
      const priorIds=op==="create"?new Set(data.cases.map(row=>row.id)):null;
      const title=el("h2","",labels[op]);
      title.id="oc-title";
      const form=el("form","oc-form");
      form.onsubmit=e=>e.preventDefault();
      const fields=el("fieldset");
      const hint=el("p","oc-sub","Records stay in the private desk. Saving doesn’t send a reply or start a model call.");
      const error=el("p","oc-alert");
      error.role="alert";
      const controls=el("div","oc-actions");
      const cancel=button("Cancel",close);
      const save=button(({create:"Add case",link:"Link thread",draft:"Save draft",
        verify:"Record verified reply",reopen:"Reopen case",resolve:"Record decision"})[op] || "Save",submit,"primary");
      const saveLabel=save.textContent;
      controls.append(cancel,save);
      form.append(title);
      if (c) form.append(el("strong","","#"+c.id+" · "+c.title+" · v"+c.revision));
      form.append(hint,fields,error,controls);
      dialog.replaceChildren(form);
      function confirmed(result) {
        close();
        receipt=result;
        const existed=priorIds && (priorIds.has(result.case_id) || result.revision>1);
        notice.textContent="Case #"+result.case_id+" · revision "+result.revision+" confirmed."+
          (existed?" This discussion already had a case. The existing plan was kept.":"");
        reveal.hidden=!data.cases.some(row=>row.id===result.case_id && row.revision>=result.revision);
      }
      let requestId, forget, retry;
      const current=editor={busy:false, check(){
        if (requestId) {
          for (const row of data.cases) {
            if (c && c.id!==row.id) continue;
            const event=row.history?.find(item=>item.request_id===requestId);
            if (event) {
              forget?.();
              confirmed({case_id:row.id,revision:event.revision});
              return;
            }
          }
        }
        if (retry || current.busy) return;
        if (inputs.lead_id?.value && !data.leads.some(m=>m.id===inputs.lead_id.value)) {
          save.disabled=true;
          error.textContent="The selected lead is no longer active. Copy any edits, then reopen to choose an active lead.";
          return;
        }
        const latest=c && data?.cases.find(row=>row.id===c.id);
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
          // Approval belongs to the exact public links and observed text on screen.
          if (inputs.approved && ["url","reply_url","observed"].includes(name)) inputs.approved.checked=false;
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
        error.textContent="";
        if (retry) return send(retry);
        const values={};
        for (const [key,node] of Object.entries(inputs)) {
          node.setCustomValidity("");
          if (node.type==="checkbox") values[key]=node.checked;
          else if (node.type==="number") values[key]=node.valueAsNumber;
          else if (key==="due_at") {
            const seconds=new Date(node.value).getTime()/1000;
            if (!Number.isFinite(seconds) || localInput(seconds)!==node.value)
              node.setCustomValidity("Select a valid local date and time.");
            values[key]=c && node.value===localInput(c.due_at)?c.due_at:seconds;
          } else {
            values[key]=key==="observed"?node.value:node.value.trim();
            if (!values[key]) node.setCustomValidity("Complete this field.");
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
        try {
          const result=await act(action,{onRequestId(id,clear){ requestId=id; forget=clear; }});
          if (editor===current) confirmed(result);
        } catch (e) {
          if (editor!==current) return;
          current.busy=save.disabled=cancel.disabled=false;
          retry=e.status || !requestId?null:action;
          fields.disabled=!!retry;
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
        data=value;
        root.hidden=false;
        editor?.check();
        const next=JSON.stringify(value);
        if (next!==signature) { signature=next; draw(); }
      },
      hide:close,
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
