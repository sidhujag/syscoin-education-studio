// Aster's private weekly review. The parent owns polling and command receipts.
(() => {
  "use strict";
  const goals={returning_readers:"Returning readers",successful_quickstarts:"Successful quickstarts",
    repeat_questions:"Repeat questions",response_seconds:"Average verification time (seconds)",
    unresolved_deliveries:"Unresolved deliveries"};
  const measures={returning_readers:goals.returning_readers,unique_readers:"Unique readers",
    new_readers:"New readers",readers:"Readers",followers:"Followers",subscribers:"Subscribers"};
  const platforms={x:"X",youtube:"YouTube",linkedin:"LinkedIn",tiktok:"TikTok"};
  const states={running:"In progress",due:"Review due",reviewed:"Reviewed",cancelled:"Cancelled"};
  const open=new Set(["unanswered","drafted","waiting_release","reopened","uncertain"]);
  const count=n=>Number.isSafeInteger(n) && n>=0;
  const show=n=>count(n) ? n.toLocaleString() : "Unavailable";
  const date=n=>new Date(n*1000).toLocaleString(undefined,{month:"short",day:"numeric",year:"numeric",
    hour:"numeric",minute:"2-digit"});
  function duration(n) {
    if (!count(n)) return "Unavailable";
    return [Math.floor(n/3600)+"h",Math.floor(n%3600/60)+"m",n%60+"s"]
      .filter(x=>x[0]!=="0").join(" ") || "0s";
  }
  function el(tag,cls,...kids) {
    const n=document.createElement(tag);
    if (cls) n.className="swk-"+cls;
    n.append(...kids);
    return n;
  }
  function button(label,click,primary=false) {
    const b=el("button",null,label);
    b.type="button";
    if (primary) b.className="primary";
    b.onclick=e=>{if (e.isTrusted && !b.disabled) click(b);};
    return b;
  }
  function metric(list,label,value) {
    list.append(el("dt",null,label),el("dd",null,value));
  }
  function account(row) {
    const platform=platforms[row.platform] || row.platform[0].toUpperCase()+row.platform.slice(1);
    return platform+" #"+row.account+" · "+row.source;
  }
  function evidence(w) {
    const support=el("dl","stats");
    metric(support,"Verified replies",show(w.responses));
    metric(support,"Average time to verification",duration(w.response_seconds));
    metric(support,"Repeat questions",show(w.repeat_questions));
    const current=el("dl","stats");
    metric(current,"Unanswered threads",show(w.unanswered));
    const partial=count(w.uncertain_replies)!==count(w.flagged_media);
    metric(current,partial ? "Known unresolved deliveries" : "Unresolved deliveries",show(w.unresolved_deliveries));
    const part=el("section","evidence",el("h3",null,"Last seven days"),
      el("p","note",date(w.from_at)+" – "+date(w.to_at)),support,el("h3",null,"Open now"),current);
    if (w.topics?.length) part.append(el("p","note","Top unanswered topics · "+
      w.topics.map(t=>t.topic+" ("+show(t.count)+")").join(", ")));
    if (count(w.unresolved_deliveries)) part.append(el("p","note","Uncertain replies · "+show(w.uncertain_replies)+
      "   /   Flagged media · "+show(w.flagged_media)));
    return part;
  }
  function accounts(w) {
    const rows=[];
    for (const row of w.accounts || []) {
      const stats=el("dl","stats");
      for (const [key,label] of Object.entries(measures)) {
        const item=row.metrics[key];
        if (!count(item?.total)) continue;
        const delta=item.delta;
        const change=Number.isSafeInteger(delta) ? (delta>0?"+":"")+delta.toLocaleString() : "No comparison";
        metric(stats,label,el("span",null,show(item.total),el("small","note",change)));
      }
      rows.push(el("div","account",el("strong",null,account(row)),
        el("div","note",row.from+" – "+row.to),stats.childNodes.length ? stats : "No reader or follower counts reported."));
    }
    if (!rows.length) rows.push(el("p","note","No completed account reports yet."));
    else rows.unshift(el("p","note","Each account shows its latest completed week and change from the prior week. Follower and subscriber changes are net."));
    if (w.more_accounts) rows.push(el("p","note","Showing the six most recent account reports."));
    return rows;
  }
  function integerInput() {
    const n=el("input");
    n.inputMode="numeric";
    n.autocomplete="off";
    n.pattern="[0-9]+";
    n.title="Enter a whole number, zero or greater.";
    n.oninput=()=>n.setCustomValidity(n.value && !count(Number(n.value)) ? n.title : "");
    return n;
  }

  function mount({act}) {
    const heading=el("span","summary"), badge=el("span","badge");
    const summary=el("summary","toggle",el("strong",null,"Weekly review"),heading,badge);
    const controls=el("fieldset","controls"), notice=el("p","notice");
    notice.role="status";
    const reports=el("details","reports",el("summary",null,"Audience by account"));
    const rows=el("div","rows");
    reports.append(rows);
    const notes=el("details","notes",el("summary",null,"How the counts work"),el("p","note"));
    const priority=el("span"),action=el("p"),reason=el("p","note");
    const plan=button("Go to experiment form",()=>{
      if (!caseField || caseField.disabled || pending) return;
      caseField.focus();
      controls.scrollIntoView({block:"center"});
    });
    plan.className="jump";
    const disclosure=el("summary"),measure=el("p"),comparisons=el("ul","note");
    const details=el("details","notes",disclosure,measure,comparisons,plan);
    const suggestion=el("section","adoption",
      el("h3",null,el("span","badge","Next experiment")," · ",priority),action,reason,details);
    const signals=el("div"),left=el("div",null,suggestion,signals,reports,notes);
    const root=el("details","weekly",summary,el("div","layout",left,el("section","experiment",controls,notice)));
    root.hidden=true;
    let last,experimentKey,cases="",pending=null,disposed=false;
    let caseField,elapsed,caseTitle;
    function recommend(a) {
      suggestion.hidden=!a?.next_action;
      if (suggestion.hidden) details.open=false;
      priority.textContent=a?.priority || "";
      action.textContent=a?.next_action || "";
      reason.textContent=a?.why || "";
      measure.textContent=a?.measure || "";
      const items=a?.evidence || [];
      comparisons.hidden=!items.length;
      disclosure.textContent=items.length ? "Measurement and evidence" : "How to measure it";
      comparisons.replaceChildren(...items.map(text=>el("li",null,text)));
    }
    function announce(text,error=false) {
      notice.textContent=text;
      notice.classList.toggle("swk-error",error);
    }
    async function save(payload,trigger) {
      if (pending || disposed || root.hidden || !root.open || !controls.contains(trigger)) return;
      const attempt=pending={};
      controls.disabled=true;
      announce("Saving…");
      try {
        const result=await act(payload,trigger);
        if (pending!==attempt) return;
        const status=payload.decision==="review" ? "reviewed" : payload.decision==="cancel" ? "cancelled" : "running";
        if (!result || result.error || result.ok===false || result.case_id!==payload.case_id ||
            !count(result.experiment_id) || !result.experiment_id || result.status!==status ||
            (payload.experiment_id && result.experiment_id!==payload.experiment_id)) throw Error(result?.error);
        announce("Saved. Waiting for the latest report…");
        // The desk's next snapshot unlocks the next experiment. Never enable
        // another submission against an already consumed decision.
      } catch (e) {
        if (pending!==attempt) return;
        pending=null;
        controls.disabled=false;
        announce(e.message || "Couldn’t confirm the change. Check the latest report.",true);
      }
    }
    function assign() {
      caseField=el("select");
      caseField.required=true;
      const goal=el("select",null,new Option("Choose a measure",""));
      goal.required=true;
      for (const [key,label] of Object.entries(goals)) goal.add(new Option(label,key));
      const target=integerInput();
      target.required=true;
      target.placeholder="Whole number";
      const start=button("Assign experiment",b=>{
        if (!caseField.reportValidity() || !goal.reportValidity() || !target.reportValidity()) return;
        const [case_id,revision]=caseField.value.split("/").map(Number);
        save({action:"assign_experiment",case_id,revision,goal:goal.value,target:Number(target.value)},b);
      },true);
      controls.append(el("h3",null,"One experiment for the next seven days"),
        el("label",null,"Open case",caseField),el("label",null,"Measure",goal),
        el("label",null,"Target",target),start);
    }
    function choices(list) {
      const entries=list.filter(c=>open.has(c.status)).map(c=>[c.id+"/"+c.revision,
        "#"+c.id+" · "+c.title+(c.lead_name ? " · "+c.lead_name : "")]);
      const key=JSON.stringify(entries);
      if (cases===key) return;
      cases=key;
      const prior=caseField.value;
      caseField.replaceChildren(new Option(entries.length ? "Choose a case" : "Open a case in Daily work first",""),
        ...entries.map(([id,title])=>new Option(title,id)));
      caseField.disabled=!entries.length;
      controls.querySelector("button").disabled=!entries.length;
      if (prior && entries.some(([id])=>id===prior)) caseField.value=prior;
      else if (prior) announce("The case changed. Check the latest plan and select it again.",true);
    }
    function experiment(exp) {
      controls.replaceChildren();
      caseField=elapsed=caseTitle=null;
      cases="";
      if (!exp) return assign();
      caseTitle=el("h3");
      controls.append(caseTitle,
        el("p",null,goals[exp.goal]+" · Target "+show(exp.target)),
        el("p","note",date(exp.start)+" – "+date(exp.end)));
      if (exp.status==="reviewed") {
        const saved=el("dl","stats");
        metric(saved,"Quickstarts reported by owner",show(exp.successful_quickstarts));
        metric(saved,"Repeat questions",show(exp.repeat_questions));
        metric(saved,"Verified replies",show(exp.responses));
        metric(saved,"Average time to verification",duration(exp.response_seconds));
        metric(saved,"Unresolved at review",show(exp.unresolved_deliveries));
        for (const a of exp.accounts || []) metric(saved,"Returning readers · "+account(a)+" · "+a.ends_on,show(a.returning_readers));
        if (!exp.accounts?.length) metric(saved,"Returning readers","Unavailable");
        controls.append(el("details","notes",el("summary",null,"Results saved at review"),
          el("p","note","These counts cover the team. They don’t establish what caused a change."),saved));
        return assign();
      }
      if (exp.status==="cancelled") return assign();
      const decide=(decision,b,value)=>save({action:"review_experiment",case_id:exp.case_id,experiment_id:exp.id,
        decision,...(value!==undefined ? {successful_quickstarts:value} : {})},b);
      const actions=el("div","actions");
      if (exp.status==="due") {
        const result=integerInput();
        const field=el("label",null,"Successful quickstarts (optional)",result,
          el("span","note","Leave blank if unmeasured."));
        result.setAttribute("aria-label","Successful quickstarts (optional)");
        controls.append(exp.goal==="successful_quickstarts" ? field :
          el("details","notes",el("summary",null,"Also record quickstarts"),field),
          el("p","note","Review saves the available counts for the experiment week. Open deliveries are counted at review."));
        actions.append(button("Save review",b=>{
          if (!result.validity.valid && field.parentElement.tagName==="DETAILS") field.parentElement.open=true;
          if (result.reportValidity()) decide("review",b,result.value==="" ? undefined : Number(result.value));
        },true));
      } else {
        elapsed=el("progress");
        elapsed.max=exp.end-exp.start;
        elapsed.setAttribute("aria-label","Time elapsed");
        controls.append(elapsed,el("p","note","Review opens after seven days."));
      }
      actions.append(button("Cancel experiment",b=>{
        if (confirm("Cancel this experiment without recording a result?")) decide("cancel",b);
      }));
      controls.append(actions);
    }
    function update(board) {
      if (disposed) return;
      const w=board?.signals?.weekly;
      if (!w) return hide();
      root.hidden=false;
      const list=board.cases?.cases || [], exp=w.experiment || null;
      const linked=list.find(c=>c.id===exp?.case_id);
      const key=JSON.stringify(exp);
      if (key!==experimentKey) {
        experimentKey=key;
        controls.disabled=false;
        pending=null;
        announce("");
        experiment(exp);
      }
      const title=exp && "Case #"+exp.case_id+(linked ? " · "+linked.title : "");
      if (caseTitle && caseTitle.textContent!==title) caseTitle.textContent=title;
      if (caseField) choices(list);
      plan.hidden=!caseField || caseField.disabled;
      if (elapsed) elapsed.value=Math.max(0,w.to_at-exp.start);
      badge.textContent=states[exp?.status] || (caseField?.disabled ? "View evidence" : "Plan an experiment");
      const stamp=JSON.stringify({...w,from_at:Math.floor(w.from_at/60),to_at:Math.floor(w.to_at/60)});
      if (stamp===last) return;
      last=stamp;
      heading.textContent=[count(w.responses) ? show(w.responses)+" verified in the last 7 days" : "",
        count(w.unanswered) ? show(w.unanswered)+" unanswered now" : ""].filter(Boolean).join(" · ");
      badge.classList.toggle("swk-due",exp?.status==="due");
      recommend(w.adoption);
      signals.replaceChildren(evidence(w));
      rows.replaceChildren(...accounts(w));
      notes.lastChild.textContent=w.note || "";
      notes.hidden=!w.note;
    }
    function hide() {
      root.hidden=true;
      root.open=false;
      pending=last=experimentKey=null;
      controls.replaceChildren();
      rows.replaceChildren();
      recommend(null);
      signals.replaceChildren();
      announce("");
      heading.textContent=badge.textContent=notes.lastChild.textContent="";
      reports.open=notes.open=false;
      caseField=elapsed=caseTitle=null;
    }
    return {root,update,hide,destroy(){disposed=true;hide();root.replaceChildren();root.remove();}};
  }
  window.StudioWeekly={mount};
})();
