import { $, node, button, elementPlacement, localTimestamp as stamp } from "./ui.js";
import { dollars, operations } from "./learning.js";

const names={...operations,private_patch:"Prepare a private patch",ordinary:"Historical hosted model calls",helper:"Historical hosted child calls",
  tasks:"Reviewed tasks",unscored:"Other tasks",tools:"Tool adoptions",tool_runs:"Tool runs",
  voice:"Voice",studies:"Studies",compute:"Compute",rentals:"Rentals"};
const state={active:"Granted",paused:"Needs new approval",daily_limit:"Daily limit reached",budget_limit:"Budget limited",
  unavailable:"Target unavailable",private:"Private",pending:"Awaiting review",checked:"Awaiting approval",
  rejected:"Rejected",approved:"Approved",rolled_back:"Rolled back",withdrawn:"Withdrawn",failed:"Tests failed"};
const decision={next:"Next turn",objective:"Objective",measured:"Based on checks",submit:"Submitted",
  checked:"Checked",rejected:"Tests failed",reject:"Requested changes",endorse:"Signed off",
  approve:"Approved for Studio",rollback:"Rolled back",withdraw:"Withdrew"};
const money=n=>n==null?"Price unknown":dollars(n);

function line(heading,...fields){
  const item=node("p");
  item.append(node("strong","",heading),node("small","",fields.filter(Boolean).join(" · ")));
  return item;
}
function group(label,rows){
  const area=node("details");
  area.append(node("summary","",label+" · "+rows.length));
  area.append(...rows);
  return area;
}
function version(t){
  const scope=t.scope==="review"?"For review":t.shared?"Shared now":t.personal?"Personal use":"Inactive";
  const approval=t.review_changed||t.review_closed?"Review closed":
    t.state==="approved"&&!t.shared?"Previously approved":state[t.state];
  return line(t.name+" · v"+t.version,approval,scope,
    t.review_changed&&"Reporting line changed. Submit a new revision",
    t.review_closed&&"Check the latest version",
    t.awaiting&&(t.reviews_left===1?"Final review by ":"Next review by ")+(t.reviewer_name||t.awaiting),
    t.reviews_left>1&&t.reviews_left+" sign-offs left",
    t.tested!=null&&"Author tests "+t.passed+"/"+t.tested,
    t.independent&&"Independent "+t.independent.passed+"/"+t.independent.tested,
    t.regression&&(t.regression.tested?"Previous cases "+t.regression.passed+"/"+t.regression.tested:
      "Previous cases unavailable"),
    t.restored!=null&&(t.restored?"Restored v"+t.restored:"Disabled on rollback"),"ID "+t.id.slice(0,8));
}
function choice(item){
  const label=decision[item.action]||item.action;
  const title=item.kind==="model"?label+" · "+item.route:
    item.kind==="tool"?label+" tool "+item.tool+" v"+item.version:"Team assessment · "+label;
  return line(title,stamp(item.at));
}
function permission(p){
  return line("#"+p.id+" · "+names[p.action],state[p.status],p.team?"Team":"Individual",
    p.managed&&"Managed tasks",p.calls_left+" left in 24h window",
    p.max_micros?dollars(p.remaining_micros)+" left, up to "+dollars(p.max_micros)+" per call":null,
    "Expires "+stamp(p.expires_at));
}
function usageCost(r){
  if(!r.unknown)return money(r.reported_micros);
  const unpriced=r.unknown-(r.unallocated_attempts||0);
  return [unpriced&&unpriced+" unpriced",r.unallocated_attempts&&"Shared cost split unknown",
    r.reported_micros>0&&dollars(r.reported_micros)+" reported"].filter(Boolean).join(" · ");
}

const repairState={checked:"Checked",mismatch:"Mismatch",unconfirmed:"Needs evidence"};
export function repairLabel(item){
  return "Calculation #"+item.work+" · "+repairState[item.status];
}

export function repairScope(item,version){
  return JSON.stringify([version,item.work,item.failed_work,item.repaired_version,item.failed_version,
    item.revision,item.status,item.method,item.can_check,item.can_recheck]);
}

function repairResults(item){
  const results=node("div","repair-results");
  const method={owner:"Owner examples",arithmetic:"Arithmetic checks",none:"Execution only"};
  results.append(node("small","","Work #"+item.failed_work+" · v"+item.failed_version+" → v"+item.repaired_version+
    " · "+method[item.method]));
  if(item.requirement)results.append(node("p","",item.requirement));
  else if(item.method==="arithmetic")results.append(node("p","","The check keeps the original ratio and expects null "+
    "when division is undefined."+(item.can_check?" If you need a different result, enter your own examples.":"")));
  if(!item.cases.length)results.append(node("p","","No saved results to compare."));
  for(const [index,test] of item.cases.entries()){
    const row=node("div","repair-result");
    const outcome=test.passed===true?"Matched":test.passed===false?"Mismatch":"Unchecked";
    row.append(node("strong","",(test.origin==="failure"?"Original failure":"Case "+index)+" · "+outcome));
    for(const [key,label] of [["input","Input"],["expected","Expected"],["actual",test.derived?"Derived":"Actual"]]){
      const value=Object.hasOwn(test,key)?JSON.stringify(test[key]):"Unavailable";
      row.append(node("small","",label),node("code","",value));
    }
    if(test.derived)row.append(node("small","derived","Derived from the saved formula without running it again."));
    results.append(row);
  }
  return results;
}

// Keep typed examples and one exact pending request outside the polled profile.
export function reviewRepair({api,item,version,active,refresh,closed,saved}){
  const dialog=node("dialog","learn review-editor repair-review"),title=node("h2","",repairLabel(item));
  dialog.setAttribute("aria-label","Calculation review");
  title.tabIndex=-1;title.autofocus=true;
  const content=node("div"),status=node("p","learn-message"),buttons=node("div","buttons");
  const form=node("form"),fields=node("fieldset"),submit=node("button","primary","Check repair");
  const close=button("Close",()=>dialog.close());
  status.setAttribute("role","status");
  const body=node("div","review-body");
  body.addEventListener("focusin",e=>{
    if(e.target.matches("input,select,textarea"))e.target.scrollIntoView({block:"nearest"});
  });
  content.append(repairResults(item));body.append(title,content);
  form.append(body);dialog.append(form);
  buttons.append(close);
  let pending,waiting=false,done=false,confirmed,scope=repairScope(item,version);
  function focusFeedback(target,reveal){
    target.focus({preventScroll:true});
    if(reveal&&!elementPlacement(target)?.full)target.scrollIntoView({block:"nearest",inline:"nearest"});
  }
  function update(data){
    const latest=data?.calculation_repairs?.find(row=>row.work===item.work&&row.failed_work===item.failed_work);
    if(!active()||!latest){done=true;dialog.close();return;}
    if(waiting)return;
    const next=repairScope(latest,data.version);
    if(scope===next)return;
    scope=next;
    const prior=document.activeElement,removing=content.contains(prior)||fields.contains(prior)||prior===submit;
    const reveal=removing&&elementPlacement(prior)?.full;
    title.textContent=repairLabel(latest);
    content.replaceChildren(repairResults(latest));
    if(!done||(confirmed&&latest.status!==confirmed)){
      confirmed=null;
      status.textContent="This evidence changed. Reopen the review to use the latest version.";
      done=true;fields.hidden=submit.hidden=true;
      // Only a control removed by this revision needs the safe Close
      // launcher. A reader already on the title or receipt stays there.
      if(removing&&[prior,document.body].includes(document.activeElement)&&!prior.getClientRects().length)
        focusFeedback(close,reveal);
    }
  }
  const replace=item.status==="checked"&&item.can_recheck===true;
  if((replace||item.can_check&&item.status!=="checked")&&Number.isSafeInteger(item.revision)&&Number.isSafeInteger(version)){
    fields.append(node("strong","","Check the revised calculation"),
      node("small","","Use small JSON values without private text. Give 2–4 new inputs with different expected results."));
    function input(area,caption,example){
      const wrap=node("label","",caption),el=node("input");
      el.required=true;el.autocomplete="off";el.spellcheck=false;el.placeholder=example;
      el.oninput=()=>el.setCustomValidity("");
      wrap.append(el);area.append(wrap);
      return el;
    }
    const expected=input(fields,"Expected result for work #"+item.failed_work,"e.g. 3");
    const cases=node("div","repair-cases"),more=node("button","","Add a case"),less=node("button","","Remove last");
    more.type=less.type="button";
    function adjust(){
      more.hidden=cases.children.length===4;
      less.hidden=cases.children.length===2;
    }
    function add(){
      const number=cases.children.length+1;
      const row=node("div","learn-fields");
      const first=input(row,"Case "+number+" input",number===1?"[1,3,5]":"[2,4,6]");
      input(row,"Case "+number+" expected",number===1?"3":"4");
      cases.append(row);
      adjust();
      return first;
    }
    add();add();
    more.onclick=()=>add().focus();
    less.onclick=()=>{cases.lastChild.remove();adjust();if(less.hidden)more.focus();};
    const actions=node("div","buttons");actions.append(more,less);
    fields.append(cases,actions,node("small","","This runs locally. Matching results can restore assignment priority and standing."));
    const action=replace?"Replace check":"Check repair";
    submit.textContent=action;
    function unconfirmed(){
      status.textContent="Check unconfirmed. Retry the same request to verify it.";
      fields.disabled=true;submit.textContent="Check receipt";submit.disabled=false;
    }
    function edit(){
      if(replace)fields.prepend(node("p","","A new check replaces the current evidence. A mismatch removes repair credit."));
      body.append(fields);buttons.prepend(submit);
      if(saved){
        while(cases.children.length<(saved.values.length-1)/2)add();
        fields.querySelectorAll("input").forEach((el,i)=>el.value=saved.values[i]);
        pending=saved.pending;
        if(pending)unconfirmed();
      }
    }
    if(replace&&!saved){
      const revise=button("Revise examples",()=>{revise.remove();edit();expected.focus();});
      content.append(revise);
    }else edit();
    form.onsubmit=async e=>{
      e.preventDefault();
      if(waiting||done||!active()||!dialog.open)return;
      if(!pending){
        for(const el of fields.querySelectorAll("input")){
          try{JSON.parse(el.value);}
          catch{el.setCustomValidity("Enter a JSON value, such as 4 or [2,4,6].");el.reportValidity();return;}
        }
        // Keep the original JSON precision. The server also checks duplicate keys.
        const controls=Array.from(cases.children,row=>{
          const [a,b]=row.querySelectorAll("input");
          return '{"input":'+a.value.trim()+',"expected":'+b.value.trim()+'}';
        });
        pending={request_id:crypto.randomUUID(),work:item.work,failed_work:item.failed_work,version,
          revision:item.revision,expected:expected.value.trim(),controls:"["+controls.join(",")+"]"};
      }
      const prior=document.activeElement;
      let owned=prior===submit||fields.contains(prior),reveal=owned&&elementPlacement(prior)?.full;
      const moved=()=>{owned=false;};
      status.textContent="Checking…";
      // Park only the submitted focus, revealing it if the prior control
      // was in view. A short or enlarged form can also scroll its footer.
      if(owned){
        status.tabIndex=-1;focusFeedback(status,reveal);
        owned=document.activeElement===status;
        if(owned)status.addEventListener("blur",moved,{once:true});
      }
      waiting=fields.disabled=submit.disabled=close.disabled=true;
      const outer=dialog.scrollTop,inner=body.scrollTop;
      // Capture before rendering the result: a changed status or hidden
      // fields can reflow the form without a newer reading action.
      const keepReveal=()=>{reveal=reveal&&dialog.scrollTop===outer&&body.scrollTop===inner;};
      try{
        const result=await api("calculation-check",pending);
        if(!active()||!dialog.open)return;
        if(!result?.ok||result.work!==item.work||typeof result.passed!=="boolean"||result.version!==version)throw Error();
        keepReveal();done=true;fields.hidden=submit.hidden=true;
        confirmed=result.passed?"checked":"mismatch";
        status.textContent=result.passed?"All results matched.":"Results differed. Repair credit remains on hold.";
      }catch(error){
        if(!active()||!dialog.open)return;
        keepReveal();
        if(error.status===409){
          done=true;fields.hidden=submit.hidden=true;
          status.textContent="The work changed. Reopen the review to check the latest version.";
        }else if(error.status===400){
          pending=null;fields.disabled=submit.disabled=false;submit.textContent=action;
          status.textContent="Check the JSON values. Use fresh inputs, varied results and up to 512 bytes per value.";
        }else if(error.status===403){done=true;dialog.close();refresh();return;}
        else unconfirmed();
      }finally{
        waiting=close.disabled=false;
        status.removeEventListener("blur",moved);
      }
      if(owned&&document.activeElement===status&&active()&&dialog.open)
        focusFeedback(done?close:submit,reveal);
      if(done)refresh();
    };
  }
  form.append(status,buttons);
  dialog.oncancel=e=>{if(waiting)e.preventDefault();};
  dialog.onclose=()=>{const retry=pending&&draft();dialog.remove();closed(retry);};
  document.body.append(dialog);dialog.showModal();
  function draft(){
    if(done||!fields.isConnected)return;
    const values=Array.from(fields.querySelectorAll("input"),el=>el.value);
    if(pending||values.some(Boolean))return {work:item.work,scope,pending,values};
  }
  return {work:item.work,update,close:()=>dialog.close(),draft};
}

function report(data){
  const m=data.model;
  const head=node("section","inspection-head");
  head.append(node("strong","","Agent-managed model"),
    node("small","",m.reason||"The agent chooses its own model and provider account."),
    node("small","","Private tools, inference history and costs stay with the agent. This owner view shows Studio-recorded activity and access."));
  const permissions=data.permissions.map(permission);
  const usage=data.usage.map(r=>line(names[r.kind]||r.kind,
    r.attempts+(r.attempts===1?" attempt":" attempts"),r.outcomes>0&&r.outcomes+(r.outcomes===1?" outcome":" outcomes"),
    r.negative>0&&r.negative+" negative",r.adopted>0&&r.adopted+" adopted",r.failed>0&&r.failed+" failed",
    (r.inputs>0||r.outputs>0||(!r.missing_usage&&r.inputs===0))&&r.inputs+" in / "+r.outputs+" out",
    r.seconds>0&&r.seconds+" seconds",r.missing_usage>0&&"Usage incomplete",
    r.pending>0&&r.pending+" pending",usageCost(r),
    r.held_micros>0&&dollars(r.held_micros)+" held",
    r.per_outcome_micros!=null&&(r.reported_micros>0&&!Number(r.per_outcome_micros)?
      "Under $0.000001 per outcome":dollars(r.per_outcome_micros)+" per outcome")));
  const costs=usage.length?group("Recorded usage and outcomes",usage):null;
  if(costs)costs.querySelector("summary").after(node("p","","Studio-recorded attempts only. Categories can overlap."));
  const calls=m.recent.map(r=>line("#"+r.turn+" · "+r.route,r.at&&stamp(r.at),r.step,r.status,r.effort+" effort",
    r.input_tokens==null||r.output_tokens==null?"Token count unknown":r.input_tokens+" in / "+r.output_tokens+" out",
    r.elapsed_ms!=null&&r.elapsed_ms+" ms",money(r.cost_micros)));
  const sections=[head,...data.attention.map(note=>node("p","inspection-note",note))];
  if(calls.length)sections.push(group("Historical hosted model receipts",calls));
  if(data.decisions.length)sections.push(group("Recorded decisions",data.decisions.map(choice)));
  if(data.tools.length)sections.push(group("Studio tool records",data.tools.map(version)));
  sections.push(permissions.length?group("Studio operation grants",permissions):
    line("Studio operation grants","No current operation grants."));
  if(costs)sections.push(costs);
  return sections;
}

// Deliberate read only. Closing, signing out and switching identities invalidate
// the request even if the owner returns to the same member before it resolves.
export function memberInspection(api,member){
  const panel=$("member-inspection"),status=$("inspection-status");
  const body=$("inspection-report"),refresh=$("inspection-refresh"),pane=$("person-more");
  let generation=0,releaseFocus=null;
  function fullyVisible(control){
    const r=control.getBoundingClientRect(),box=pane.getBoundingClientRect();
    const top=box.top+pane.clientTop,bottom=top+pane.clientHeight;
    return r.height>0&&r.top>=Math.max(0,top)-1&&r.bottom<=Math.min(innerHeight,bottom)+1;
  }
  function clear(){
    releaseFocus?.();generation++;panel.open=false;status.textContent="";body.replaceChildren();refresh.disabled=false;
  }
  function reset(){clear();panel.hidden=true;}
  function show(id){
    if(!id||id!==member())reset();
    else panel.hidden=false;
  }
  async function read(){
    const actor=member();
    if(!actor||!panel.open||panel.hidden||refresh.disabled)return;
    const key=++generation;
    const current=()=>generation===key&&actor===member()&&panel.open&&!panel.hidden;
    const restore=document.activeElement===refresh,wasVisible=restore&&fullyVisible(refresh);
    status.textContent="Checking…";
    // Disable duplicate reads without discarding the keyboard's return
    // point. A deliberate move elsewhere takes precedence over recovery.
    if(restore){status.tabIndex=-1;status.focus({preventScroll:true});}
    let owned=restore&&document.activeElement===status;
    const abandon=()=>{
      owned=false;status.removeEventListener("blur",abandon);
      if(releaseFocus===abandon)releaseFocus=null;
    };
    if(owned){releaseFocus=abandon;status.addEventListener("blur",abandon,{once:true});}
    refresh.disabled=true;body.replaceChildren();
    const parkedScroll=wasVisible?pane.scrollTop:0;
    let reveal=false;
    // Read the return point before changing the result. If the reader moved
    // the pane so the owned status or Refresh is clipped, keep that position
    // rather than scrolling back merely because keyboard focus is restored.
    const ownsVisiblePosition=()=>owned&&wasVisible&&document.activeElement===status&&
      (Math.abs(pane.scrollTop-parkedScroll)<1||fullyVisible(status)&&fullyVisible(refresh));
    try{
      const data=await api("member-inspection",null,"&member="+encodeURIComponent(actor));
      if(!current())return;
      if(data.member!==actor)throw Error();
      reveal=ownsVisiblePosition();
      body.replaceChildren(...report(data));
      status.textContent="As of "+stamp(data.as_of);
    }catch{
      if(current()){reveal=ownsVisiblePosition();status.textContent="Couldn’t verify this profile. Refresh to retry.";}
    }finally{
      const returnFocus=owned&&document.activeElement===status;
      abandon();
      if(current()){
        refresh.disabled=false;
        if(returnFocus){
          refresh.focus({preventScroll:true});
          if(reveal&&!fullyVisible(refresh))refresh.scrollIntoView({block:"nearest",behavior:"instant"});
        }
      }
    }
  }
  panel.ontoggle=()=>panel.open?read():clear();
  refresh.onclick=read;
  return {show,reset,clear};
}
