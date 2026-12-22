import { $, node } from "./ui.js";

const checks={observe:"Observe results",equal_output:"Match outputs",target:"Numeric target",
  meet_target:"Meet benchmark",miss_target:"Miss benchmark"};
const comparisons={lt:"< Less than",lte:"≤ At most",eq:"= Exactly",gte:"≥ At least",gt:"> Greater than"};

// Compare decimal values without rounding the owner's input to a JS number first.
// 0.50 and 5e-1 are equivalent, but 0.50000000000000001 must not silently become 0.5.
function decimal(value){
  const [number,power=0]=String(value).toLowerCase().split("e");
  const [integer,fraction=""]=number.replace("-","").split(".");
  const digits=(integer+fraction).replace(/^0+/,"");
  if(!digits)return "0";
  const significant=digits.replace(/0+$/,"");
  return (number.startsWith("-")?"-":"")+significant+"e"+(Number(power)-fraction.length+digits.length-significant.length);
}

// The same assigned version appears at intake, on the board and on the task receipt.
export function researchEvidence(parent,{trial_rule:rule,trial_rule_error:error,trial_approved,benchmark_minimums}){
  if(error)parent.append(node("small","research-hold","Evidence on hold · "+error));
  if(!rule){
    if(!error)parent.append(node("small","","No compute runs required by this scope."));
    return;
  }
  const condition={equal_output:"All outputs must match.",meet_target:"Every run must meet its benchmark target.",
    miss_target:"Every run must miss its benchmark target.",observe:"Report the observed results. Outputs may differ.",
    target:comparisons[rule.comparator]&&Number.isFinite(rule.target)&&
      "Every value "+comparisons[rule.comparator][0]+" "+rule.target+"."};
  const prefix=error?"Recorded requirement · ":trial_approved?"Owner selected · ":"";
  parent.append(node("p","research-evidence",prefix+"Minimum distinct executions · "+rule.minimum_executions+
    " · "+(condition[rule.trial_check]||"Review the measurement requirement.")));
  const runs=Object.entries(benchmark_minimums||{}).map(([name,count])=>name+" × "+count);
  if(runs.length)parent.append(node("p","research-evidence","Required runs by benchmark · "+runs.join(", ")));
}

function evidenceEditor(fields,item,amend){
  const previous=item?.trial_rule;
  // The displayed requirement can come from the wording alone. On amendment
  // only a saved owner choice should preselect an override of the new wording.
  const inferred=amend&&previous&&!item.trial_approved;
  const group=node("div","research-rule"),options=node("div","research-options"),help=node("small");
  function field(caption,id,values){
    const wrap=node("div"),label=node("label","",caption),el=node(values?"select":"input");
    label.htmlFor=el.id="research-"+id;
    if(values)for(const [key,value] of Object.entries(values))el.add(new Option(value,key));
    wrap.append(label,el);options.append(wrap);
    return el;
  }
  const check=field("Compute evidence","trial_check",{"":"Follow the brief",...checks});
  const count=field("Minimum distinct runs","minimum_executions",{});
  for(let i=1;i<=8;i++)count.add(new Option(i,i));
  const compare=field("Comparator","comparator",{"":"Choose…",...comparisons});
  const target=field("Target","target");
  target.type="number";target.step="any";target.min=-Number.MAX_SAFE_INTEGER;target.max=Number.MAX_SAFE_INTEGER;
  target.oninput=()=>target.setCustomValidity("");
  compare.required=target.required=true;
  if(previous){
    if(!item.trial_rule_error&&!inferred)check.value=previous.trial_check;
    count.value=previous.minimum_executions;
    if(check.value==="target"){
      compare.value=previous.comparator;
      target.value=previous.target;
    }
  }
  function update(){
    const kind=check.value,numeric=kind==="target";
    count.parentNode.hidden=count.disabled=!kind;
    for(const input of [compare,target])input.parentNode.hidden=input.disabled=!numeric;
    count.options[0].disabled=kind==="equal_output";
    if(count.selectedOptions[0]?.disabled)count.value="2";
    options.classList.toggle("measured",!!kind);
    help.textContent={
      "":item?.trial_rule_error?"Choose a check, or revise the brief and success criterion for public reading.":
        inferred?"Studio will check the revised brief and success criterion. Choose a check to set it yourself.":
        "Studio uses the brief and success criterion to work out which runs are required.",
      observe:"Report the results even when the outputs differ.",
      equal_output:"Require identical outputs from at least two distinct runs.",
      target:"Every run must return a single value that satisfies this comparison.",
      meet_target:"Every run must meet its own benchmark target.",
      miss_target:"Every run must miss its own benchmark target."
    }[kind];
  }
  check.onchange=update;update();
  group.append(options,help);
  if(previous)group.append(node("small","",amend?"To replace or relax a check, update the success criterion too.":
    "To replace or relax this check, use Amend scope."));
  const warning=node("small","research-hold");
  warning.setAttribute("role","alert");warning.hidden=true;
  // Changing the terms can invalidate a minimum even without touching
  // the compute controls. Discard the message with the old draft.
  fields.addEventListener("input",()=>{warning.hidden=true;});
  group.append(warning);fields.append(group);
  function explain(message,field){
    warning.textContent=message;warning.hidden=false;
    const minimum=!count.disabled&&field==="minimum_executions";
    group.scrollIntoView({block:"nearest"});
    (minimum?count:check).focus();
    return false;
  }
  return {group,explain,apply(body){
    warning.hidden=true;
    const rule=check.value?{trial_check:check.value,minimum_executions:Number(count.value)}:null;
    if(inferred&&!rule)return true;
    if(rule?.trial_check==="target"){
      const value=target.valueAsNumber;
      if(!Number.isFinite(value)||decimal(target.value)!==decimal(value)){
        target.setCustomValidity("Use a target Studio can save without rounding. Try fewer significant digits.");
        target.reportValidity();return false;
      }
      Object.assign(rule,{comparator:compare.value,target:value});
    }
    if(previous){
      const changed=previous.trial_check!==rule?.trial_check||previous.comparator!==rule?.comparator||
        previous.target!==rule?.target;
      const relaxing=!rule||previous.minimum_executions>rule.minimum_executions||
        (changed&&previous.trial_check!=="observe");
      if(relaxing&&(!amend||body.criterion===item.criterion))
        return explain(amend?"Update the success criterion to change the approved check.":
          "Use Amend scope to change the approved check.");
      if(!inferred&&!item.trial_rule_error&&(!amend||body.criterion===item.criterion)&&!changed&&
         previous.minimum_executions===rule.minimum_executions)
        return true;
    }
    // An explicit reset is distinct from leaving an ordinary research brief unmodified.
    if(rule||previous)body.trial_rule=rule;
    return true;
  }};
}

// Ask the same calculator that freezes the rule on approval. Only a
// deliberate request sends the draft. Never send private review notes,
// subjects, or the idempotency key for a real save.
function runPreview({api,button,form,fields,evidence,item,decision,current}){
  const result=node("div");
  result.hidden=true;
  result.setAttribute("role","status");
  const check=button("Check required runs",async()=>{
    if(!current()||request)return;
    clear();
    const draft={decision};
    for(const name of item?["brief","criterion"]:["title","brief","criterion"]){
      const control=form.elements.namedItem(name);
      if(!control.reportValidity())return;
      draft[name]=control.value.trim();
    }
    if(item)Object.assign(draft,{member_id:item.author,scope_id:item.scope_id,scope_revision:item.scope_revision});
    if(!evidence.apply(draft))return;
    const job=request=new AbortController();
    check.disabled=true;
    check.textContent="Checking…";
    try{
      const reading=await api("research-preview",draft,"",false,job.signal);
      if(request!==job||!current())return;
      const rule=reading?.trial_rule,split=reading?.benchmark_minimums;
      if(typeof reading?.trial_approved!=="boolean"||!split||typeof split!=="object"||Array.isArray(split)||
         (rule!==null&&(!Object.hasOwn(checks,rule?.trial_check)||
            !Number.isInteger(rule?.minimum_executions)||rule.minimum_executions<1))||
         (rule===null&&Object.keys(split).length)||
         Object.values(split).some(n=>!Number.isInteger(n)||n<1))throw Error();
      researchEvidence(result,reading);
    }catch(error){
      if(request!==job||!current())return;
      if(error.code==="trial_rule")return evidence.explain(error.message,error.field);
      result.textContent=error.status===409?"The assignment changed. Reopen it to check the new version.":
        "Couldn’t check the required runs. Your draft hasn’t been saved.";
    }finally{
      if(request===job){
        request=null;
        check.disabled=false;
        check.textContent="Check required runs";
      }
    }
    result.hidden=false;
    result.scrollIntoView({block:"nearest"});
  });
  let request;
  function clear(){
    request?.abort();
    request=null;
    check.disabled=false;
    check.textContent="Check required runs";
    result.hidden=true;
    result.replaceChildren();
  }
  fields.addEventListener("input",clear);
  evidence.group.append(check,result);
  return clear;
}

// Work is polled. Keep edits and the exact request for an unconfirmed save
// outside the refreshed list. A newer version can never inherit an old vote.
export function researchPanel({api,refresh,ready,members,version,memberName}){
  let dialog;
  const panel=$("research-scopes");
  function clear(){
    if(dialog){dialog.close();dialog.remove();dialog=null;}
    panel.hidden=true;
    panel.replaceChildren();
  }
  function button(label,fn,cls=""){
    const b=node("button",cls,label);b.type="button";b.onclick=fn;
    return b;
  }
  function edit(items,decision,item){
    if(dialog||!ready())return;
    const assign=decision==="assign",amend=decision==="amend",decline=decision==="decline";
    const caption={assign:"Assign research",confirm:"Confirm subjects",amend:"Save new version",decline:"Close assignment"}[decision];
    const modal=dialog=node("dialog","learn review-editor research-editor"),form=node("form"),fields=node("fieldset");
    const body=node("div","review-body"),title=node("h2","",caption);
    body.addEventListener("focusin",e=>{
      if(e.target.matches("input,select,textarea"))e.target.scrollIntoView({block:"nearest"});
    });
    if(item){title.tabIndex=-1;title.autofocus=true;}
    modal.setAttribute("aria-label",caption);
    body.append(title);
    if(item){
      body.append(node("p","",memberName(item.author)+" · #"+item.scope_id+" v"+item.scope_revision+" · "+item.title));
      if(!amend&&!decline)body.append(node("p","",item.brief),node("p","","Success criterion · "+item.criterion));
      if(item.decision!=="unavailable")researchEvidence(body,item);
    }
    if(!decline)body.append(node("small","","Use public information only. The researcher chooses the tests and works within their existing allowance."));
    function field(label,name,max,value="",tag="textarea"){
      const el=node(tag),wrap=node("label","",label);
      el.name=name;el.required=true;
      if(max)el.maxLength=max;
      if(value)el.value=value;
      if(tag==="textarea")el.rows=name==="brief"||name==="subjects"?3:2;
      wrap.append(el);fields.append(wrap);
      return el;
    }
    if(assign){
      const people=field("Researcher","member_id",0,"","select");
      people.append(new Option("Choose a member",""));
      for(const person of members()){
        if(!items.some(row=>row.author===person.id))
          people.append(new Option(person.name+" · "+person.role,person.id));
      }
      field("Assignment title","title",100,"","input");
    }
    if(assign||amend){
      field("Public brief","brief",2000,item?.brief);
      field("Success criterion","criterion",300,item?.criterion);
    }
    if(!decline){
      field("Required subjects · one per line, up to eight","subjects",500,item?.subjects.join("\n"));
      if(amend)fields.append(node("small","","If removing a subject, update the brief or criterion to match."));
    }
    const evidence=!decline&&evidenceEditor(fields,item,amend);
    if(!assign)field("Reason for this decision","reason",350);
    const status=node("p","learn-message"),save=node("button","primary",caption),buttons=node("div","buttons");
    status.setAttribute("role","status");
    save.type="submit";
    const cancel=button("Cancel",()=>modal.close());
    body.append(fields);buttons.append(save,cancel);form.append(body,status,buttons);modal.append(form);
    let waiting=false,pending;
    modal.onclose=()=>{
      modal.remove();
      if(dialog!==modal)return;
      dialog=null;
      if(document.activeElement===document.body)restore(decision+"-"+(item?.scope_id||0));
    };
    modal.oncancel=e=>{if(waiting)e.preventDefault();};
    const at=version();
    if(assign||amend){
      const clear=runPreview({api,button,form,fields,evidence,item,decision,
        current:()=>dialog===modal&&modal.open&&!fields.disabled&&ready()});
      form.addEventListener("submit",clear);
      modal.addEventListener("close",clear,{once:true});
    }
    form.onsubmit=async e=>{
      e.preventDefault();
      if(waiting||dialog!==modal||!ready())return;
      if(!pending){
        status.textContent="";
        const body=Object.fromEntries(new FormData(form));
        for(const k in body)body[k]=body[k].trim();
        if(!decline){
          body.subjects=body.subjects.split(/\r?\n/).map(v=>v.trim()).filter(Boolean);
          const normalize=s=>s.normalize("NFKC").toLowerCase().replace(/\s+/g," ")
            .replace(/^[ .,:;!?¡¿。！？、，’‘“”«»'"*~`]+|[ .,:;!?¡¿。！？、，’‘“”«»'"*~`]+$/gu,"");
          const names=body.subjects.map(normalize);
          if(!names.length||names.length>8||new Set(names).size!==names.length||body.subjects.some(v=>v.length>60)){
            status.textContent="Use 1–8 distinct subjects, up to 60 characters each.";return;
          }
          if(item?.subjects.some(s=>!names.includes(normalize(s)))){
            if(!amend){status.textContent="Use Amend scope to remove a proposed subject.";return;}
            if(body.brief===item.brief&&body.criterion===item.criterion){
              status.textContent="Update the brief or criterion to reflect this change.";return;
            }
          }
          if(!evidence.apply(body))return;
        }
        if(!assign)Object.assign(body,{member_id:item.author,scope_id:item.scope_id,scope_revision:item.scope_revision});
        pending={...body,decision,version:at,request_id:crypto.randomUUID()};
      }
      waiting=fields.disabled=save.disabled=cancel.disabled=true;
      status.textContent="Saving…";
      try{
        const result=await api("research-scope",pending);
        if(dialog!==modal)return;
        if(!result?.ok||result.decision!==decision||!Number.isSafeInteger(result.scope_id)||
           (item&&result.scope_id!==item.scope_id)||result.scope_revision!==(item?.scope_revision||0)+1)
          throw Error("Unconfirmed");
        modal.close();refresh();
      }catch(error){
        if(dialog!==modal)return;
        if(error.status===409||error.status===403){
          save.textContent=caption;
          status.textContent=error.status===403?"Only the owner can edit research. Close this form and check your access.":
            "The assignment changed. Close this form and review the latest version.";
          refresh();
        }else if(error.status===400){
          pending=null;fields.disabled=save.disabled=false;save.textContent=caption;
          if(evidence&&error.code==="trial_rule"){
            status.textContent="";
            evidence.explain(error.message,error.field);
          }else status.textContent="Check the fields and limits, then try again.";
        }else{
          status.textContent="Save unconfirmed. Retry to check the same request.";
          save.textContent="Check save";save.disabled=false;
        }
        waiting=cancel.disabled=false;
        if(save.disabled)cancel.focus();
        else if(pending)save.focus();
      }
    };
    document.body.append(modal);modal.showModal();
  }
  function restore(key){
    const action=Array.from(panel.querySelectorAll("button")).find(b=>b.dataset.action===key);
    (action||panel.querySelector("summary"))?.focus({preventScroll:true});
  }
  function draw(items){
    if(!items)return clear();
    const focused=panel.contains(document.activeElement)?document.activeElement.dataset.action||"":"";
    function action(label,decision,item,cls){
      const el=button(label,()=>edit(items,decision,item),cls);
      el.dataset.action=decision+"-"+(item?.scope_id||0);
      return el;
    }
    const review=items.filter(v=>v.decision==="propose").length;
    panel.hidden=false;
    const heading=node("summary","","Research assignments"+(review?" · "+review+" awaiting review":""));
    heading.dataset.action="heading";panel.replaceChildren(heading);
    const actions=node("div","buttons");
    actions.append(action("Assign public research","assign"));
    panel.append(actions);
    for(const item of items){
      const row=node("article","initiative"),buttons=node("div","buttons");
      row.append(node("strong","",item.title),
        node("small","",memberName(item.author)+" · #"+item.scope_id+" v"+item.scope_revision));
      if(item.decision==="unavailable"){
        row.append(node("small","","Member or supporting evidence no longer available."));
      }else{
        const proposed=item.decision==="propose";
        if(!item.trial_rule_error)row.append(node("small","needed",proposed?"Awaiting independent scope review":
          item.waiting||"Ready for a test plan"));
        row.append(node("p","",item.brief),node("p","","Success criterion · "+item.criterion),
          node("p","",(proposed?"Proposed":"Required")+" subjects · "+item.subjects.join(", ")));
        researchEvidence(row,item);
        if(item.reason)row.append(node("small","",(item.reviewer==="owner"?"You":memberName(item.reviewer))+" · "+item.reason));
        if(proposed&&!item.trial_rule_error)buttons.append(action("Review subjects","confirm",item,"primary"));
        buttons.append(action("Amend scope","amend",item));
      }
      buttons.append(action("Close assignment","decline",item));
      row.append(buttons);panel.append(row);
    }
    if(focused)restore(focused);
  }
  return {draw,clear};
}
