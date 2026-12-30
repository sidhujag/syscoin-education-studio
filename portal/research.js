import { $, node, button, elementPlacement, ownedReader, watchReaderScroll } from "./ui.js";

const checks={observe:"Observe results",equal_output:"Match outputs",target:"Numeric target",
  meet_target:"Meet benchmark",miss_target:"Miss benchmark"};
const perBenchmark={meet_target:"Every run must meet its own benchmark target.",
  miss_target:"Every run must miss its own benchmark target."};
const comparisons={lt:"< Less than",lte:"≤ At most",eq:"= Exactly",gte:"≥ At least",gt:"> Greater than"};

// Only compare uncomplicated ASCII and their established full-width variants
// locally. Studio's authoritative subject_key also handles full Unicode
// casefold and balanced wrappers; a browser approximation must not reject them.
function plainSubjectKey(value){
  if(!/^[A-Za-z0-9 \u3000\uFF10-\uFF19\uFF21-\uFF3A\uFF41-\uFF5A]+$/u.test(value))return null;
  return value.normalize("NFKC").trim().replace(/ +/g," ").toLowerCase()||null;
}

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
function measurement(names,registry){
  if(!names.length)return "All runs must share a metric and unit.";
  const labels=new Set(names.map(name=>registry?.[name]).filter(Boolean).map(m=>m.metric+" ("+m.unit+")"));
  if(labels.size>1)return "Choose benchmarks with the same metric and unit.";
  return labels.size?"Measures "+[...labels][0]+".":"";
}

export function researchEvidence(parent,{trial_rule:rule,trial_rule_error:error,trial_approved,benchmark_minimums},registry){
  if(error)parent.append(node("small","research-hold","Evidence on hold · "+error));
  if(!rule){
    if(!error)parent.append(node("small","",rule===null?"No compute runs required by this scope.":
      "Evidence requirements haven’t been confirmed."));
    return;
  }
  const condition={...perBenchmark,equal_output:"All outputs must match.",observe:"Report the observed results. Outputs may differ.",
    target:comparisons[rule.comparator]&&Number.isFinite(rule.target)&&
      "Every value "+comparisons[rule.comparator][0]+" "+rule.target+"."};
  const prefix=error?"Recorded requirement · ":trial_approved?"Owner selected · ":"";
  parent.append(node("p","research-evidence",prefix+"Minimum distinct executions · "+rule.minimum_executions+
    " · "+(condition[rule.trial_check]||"Review the measurement requirement.")));
  if(["target","equal_output"].includes(rule.trial_check)){
    const label=measurement(Object.keys(benchmark_minimums||{}),registry);
    if(label)parent.append(node("small","",label));
  }
  const runs=Object.entries(benchmark_minimums||{}).map(([name,count])=>name+" × "+count);
  if(!runs.length&&benchmark_minimums&&!error)
    parent.append(node("p","research-evidence","Any eligible benchmark counts toward the total."));
  if(runs.length){
    parent.append(node("p","research-evidence","Required runs by benchmark · "+runs.join(", ")));
    const remaining=rule.minimum_executions-Object.values(benchmark_minimums).reduce((sum,n)=>sum+n,0);
    if(!error&&remaining>0){
      const where=runs.length===1?"that benchmark":runs.length===2?"either benchmark":"the listed benchmarks";
      parent.append(node("small","",`To reach ${rule.minimum_executions} total, add ${remaining} more ${remaining===1?"run":"runs"} on ${where}.`));
    }
  }
}

function evidenceEditor(fields,item,amend,benchmarks,registry){
  const reviewing=item?.decision==="verify";
  const previous=reviewing?null:item?.trial_rule;
  const group=node("div","research-rule"),options=node("div","research-options"),help=node("small");
  function field(caption,id,values,parent=options){
    const wrap=node("div"),label=node("label","",caption),el=node(values?"select":"input");
    label.htmlFor=el.id="research-"+id;
    if(values)for(const [key,value] of Object.entries(values))el.add(new Option(value,key));
    wrap.append(label,el);parent.append(wrap);
    return el;
  }
  const preserve=amend&&item.decision!=="propose"&&!item.trial_rule_error&&(previous===null||!!item.benchmark_minimums);
  const prompt=reviewing?"Choose the original check":preserve?"Keep existing terms":"Choose evidence…";
  const check=field("Compute evidence","trial_check",{"":prompt,...(reviewing&&item.trial_rule?{}:{none:"Reading only"}),...checks});
  check.required=!preserve;
  if(preserve&&previous===null)check.value="none";
  const count=field("Minimum distinct runs","minimum_executions",{});
  for(let i=1;i<=8;i++)count.add(new Option(i,i));
  const compare=field("Comparator","comparator",{"":"Choose…",...comparisons});
  const target=field("Target","target");
  target.type="number";target.step="any";target.min=-Number.MAX_SAFE_INTEGER;target.max=Number.MAX_SAFE_INTEGER;
  target.oninput=()=>target.setCustomValidity("");
  compare.required=target.required=true;
  if(previous){
    if((!amend||item.trial_approved)&&!item.trial_rule_error)check.value=previous.trial_check;
    count.value=previous.minimum_executions;
    if(check.value==="target"){
      compare.value=previous.comparator;
      target.value=previous.target;
    }
  }
  const split=node("div","research-rule"),rows=node("div","research-options measured");
  const any=node("input"),label=node("label","consent"),eligibility=node("small");
  any.type="checkbox";
  any.checked=!!previous&&item.trial_approved&&!Object.keys(item.benchmark_minimums||{}).length;
  label.append(any," Any eligible benchmark");
  split.append(node("strong","","Minimum runs by benchmark"),eligibility,rows,label);
  const minima=benchmarks.map((name,i)=>{
    const input=field(name,"benchmark-"+i,{"":"—"},rows);
    for(let n=1;n<=8;n++)input.add(new Option(n,n));
    input.value=previous&&item.benchmark_minimums?.[name]||"";
    return [name,input];
  });
  let automatic=!previous;
  count.onchange=()=>{automatic=false;};
  split.onchange=update;
  function update(){
    const kind=check.value,numeric=kind==="target";
    const measured=Object.hasOwn(checks,kind);
    split.hidden=!measured||!minima.length;
    count.parentNode.hidden=count.disabled=!measured;
    for(const input of [compare,target])input.parentNode.hidden=input.disabled=!numeric;
    eligibility.textContent=any.checked?"Choose one benchmark or a mix. No minimum applies to an individual benchmark.":
      "Only selected benchmarks count. The total can be higher.";
    for(const [,input] of minima)input.disabled=any.checked;
    count.options[0].disabled=kind==="equal_output";
    const total=any.checked?Number(count.value):minima.reduce((sum,[,input])=>sum+Number(input.value),0);
    if(automatic||count.selectedOptions[0]?.disabled)
      count.value=String(Math.min(8,Math.max(count.options[0].disabled?2:1,total)));
    options.classList.toggle("measured",measured);
    help.textContent={
      "":reviewing?"Use the original approved requirements.":previous?"The recorded requirements above will stay in effect.":
        "Choose reading only or how to check local runs.",
      none:"Use existing information. No local runs are required.",
      observe:"Report the results even when the outputs differ.",
      equal_output:"Require identical outputs from at least two distinct runs.",
      target:"Every run must return a single value that satisfies this comparison.",
      ...perBenchmark
    }[kind];
    if(numeric||kind==="equal_output"){
      const selected=any.checked?[]:minima.filter(([,el])=>el.value).map(([name])=>name);
      help.textContent+=" "+measurement(selected,registry);
    }
  }
  check.onchange=update;update();
  group.append(options,help,split);
  if(previous)group.append(node("small","",amend?"To replace or relax a check, update the success criterion too.":
    "To replace or relax this check, use Amend scope."));
  const warning=node("small","research-hold");
  warning.setAttribute("role","alert");warning.hidden=true;
  // Changing the terms can invalidate a minimum even without touching
  // the compute controls. Discard the message with the old draft.
  fields.addEventListener("input",()=>{warning.hidden=true;});
  group.append(warning);fields.append(group);
  function explain(message,field,reveal=true){
    warning.textContent=message;warning.hidden=false;
    const minimum=!count.disabled&&field==="minimum_executions";
    const control=field==="criterion"&&amend?fields.elements.namedItem(field):
      field==="benchmark_minimums"&&minima.length?minima[0][1]:minimum?count:check;
    control.after(warning);
    if(typeof reveal==="function")reveal(control);
    else if(reveal){control.focus();control.parentElement.scrollIntoView({block:"nearest"});}
    return false;
  }
  return {group,explain,apply(body){
    warning.hidden=true;
    if(!check.value)return preserve||explain("Choose the evidence requirement.",check);
    const rule=check.value==="none"?null:{trial_check:check.value,minimum_executions:Number(count.value)};
    if(rule&&split.hidden)return explain("No benchmarks are available. Refresh the assignment.");
    if(rule){
      const counts=any.checked?{}:Object.fromEntries(minima.filter(([,input])=>input.value).map(([key,input])=>[key,Number(input.value)]));
      if(!any.checked&&!Object.keys(counts).length)
        return explain("Set runs by benchmark or allow any eligible benchmark.","benchmark_minimums");
      rule.benchmark_minimums=counts;
    }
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
          "Use Amend scope to change the approved check.",amend?"criterion":"trial_check");
    }
    body.trial_rule=rule;
    return true;
  }};
}

// Ask the same calculator that freezes the rule on approval. Only a
// deliberate request sends the draft. Never send private review notes,
// subjects, or the idempotency key for a real save.
function runPreview({api,form,fields,evidence,item,decision,registry,current,changed}){
  const result=node("div");
  result.hidden=true;
  result.setAttribute("role","status");
  const check=button("Check required runs",async()=>{
    if(!current()||request)return;
    if(stale){changed();result.scrollIntoView({block:"nearest"});return;}
    clear();
    const draft={decision};
    for(const name of ["brief","criterion"]){
      const control=form.elements.namedItem(name);
      if(!control.reportValidity())return;
      draft[name]=control.value.trim();
    }
    Object.assign(draft,{member_id:item.author,scope_id:item.scope_id,scope_revision:item.scope_revision});
    if(!evidence.apply(draft))return;
    const job=request=new AbortController(),owner=document.activeElement,pane=fields.closest(".review-body");
    let follow=owner!==check||elementPlacement(check)?.full,reveal=false,newer=null;
    // Keep keyboard focus on the control. The request guard also covers
    // repeated Enter/Space events until this check ends or the draft changes.
    check.setAttribute("aria-disabled","true");
    check.textContent="Checking…";
    const layout=()=>[innerWidth,innerHeight,pane.clientWidth,pane.clientHeight].join(":");
    const limit=()=>Math.max(0,pane.scrollHeight-pane.clientHeight);
    let scroll=pane.scrollTop,size=layout(),end=limit();
    const guard=new AbortController(),options={passive:true,signal:guard.signal};
    document.addEventListener("focusin",()=>{follow=false;},options);
    const reader=watchReaderScroll({events:form,scrollEvents:pane,
      focused:()=>follow&&document.activeElement===owner?owner:null,position:()=>pane.scrollTop,limit});
    const remember=()=>{
      const y=pane.scrollTop,next=layout(),max=limit(),resized=next!==size;
      const boundary=resized&&Math.abs(y-max)<=1&&(scroll>max||Math.abs(scroll-end)<=1);
      follow=follow&&(y===scroll||boundary)&&!reader.snapshot();
      // The still-focused native button can move out of the reading pane
      // during a resize. Keep the pending check readable without replacing
      // its native keyboard focus or following a newer reader choice.
      if(resized&&follow&&owner===check&&document.activeElement===check&&!elementPlacement(check)?.full){
        check.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});reader.reset();
      }
      scroll=pane.scrollTop;size=layout();end=limit();
    };
    window.addEventListener("resize",()=>{if(layout()!==size)remember();},options);
    pane.addEventListener("scroll",()=>{if(layout()===size&&pane.scrollTop!==scroll)remember();},options);
    const stop=()=>{guard.abort();reader.close();};
    job.signal.addEventListener("abort",stop,{once:true});
    const canReveal=()=>{
      remember();
      const active=document.activeElement;
      if(active!==owner&&fields.contains(active)&&active.matches("input,select,textarea")){
        const place=elementPlacement(active);
        if(place?.full)newer={target:active,top:place.rect.top};
      }
      return follow&&active===owner;
    };
    try{
      const reading=await api("research-preview",draft,"",false,job.signal);
      if(request!==job||!current())return;
      const rule=reading?.trial_rule,split=reading?.benchmark_minimums;
      if(typeof reading?.trial_approved!=="boolean"||!split||typeof split!=="object"||Array.isArray(split)||
         (rule!==null&&(!Object.hasOwn(checks,rule?.trial_check)||
            !Number.isInteger(rule?.minimum_executions)||rule.minimum_executions<1))||
         (rule===null&&Object.keys(split).length)||
         Object.values(split).some(n=>!Number.isInteger(n)||n<1))throw Error();
      reveal=canReveal();
      researchEvidence(result,reading,registry);
    }catch(error){
      if(request!==job||!current())return;
      reveal=canReveal();
      if(error.code==="trial_rule")return evidence.explain(error.message,error.field,reveal);
      if(error.status===409&&item){
        stale=true;
        changed();
      }
      result.textContent=error.status===403?
        "Couldn’t check the required runs. Only the owner can check research assignments. Your draft hasn’t been saved.":
        error.status===409?"The assignment changed. Close this form and review the latest version on the board.":
        "Couldn’t check the required runs. Your draft hasn’t been saved.";
    }finally{
      stop();
      if(request===job){
        request=null;
        check.removeAttribute("aria-disabled");
        check.textContent="Check required runs";
      }
    }
    result.hidden=false;
    if(reveal){
      result.scrollIntoView({block:"nearest",behavior:"instant"});
      // If both fit after a compact resize, retain the visible keyboard
      // launcher as well as its requested result. Prefer the result when
      // the complete pair needs more than the available reading pane.
      const place=owner===check&&document.activeElement===check?elementPlacement(check):null;
      if(place&&place.rect.top<place.clip.top){
        const delta=Math.floor(place.rect.top-place.clip.top);
        if(result.getBoundingClientRect().bottom-delta<=place.clip.bottom)
          pane.scrollBy({top:delta,behavior:"instant"});
      }
    }else if(newer&&current()&&document.activeElement===newer.target){
      // A late result can insert above a newer focused field. Compensate
      // only if the insertion clips that previously visible field; keep
      // its chosen reading position rather than revealing an older action.
      const place=elementPlacement(newer.target);
      if(place&&!place.full)
        pane.scrollBy({top:place.rect.top-newer.top,behavior:"instant"});
    }
  });
  let request,stale=false;
  function clear(){
    request?.abort();
    request=null;
    check.removeAttribute("aria-disabled");
    check.textContent="Check required runs";
    if(stale)return;
    result.hidden=true;
    result.replaceChildren();
  }
  fields.addEventListener("input",clear);
  evidence.group.append(check,result);
  return clear;
}

// Work is polled. Keep edits and the exact request for an unconfirmed save
// outside the refreshed list. A newer version can never inherit an old vote.
export function researchPanel({api,refresh,ready,version,memberName}){
  let dialog,receiptDialog,shown,benchmarks=[],registry,rendered,renderedContext;
  const outdated=new Map();
  const panel=$("research-scopes"),rowKeys=new WeakMap();
  let boardReader,boardMotion;
  const focusedBoardAction=()=>{
    const active=document.activeElement;
    return !panel.hidden&&panel.contains(active)&&active.matches('button[data-action]:not([data-action^="decline-"])')?active:null;
  };
  function closeBoardReader(){boardReader?.close();boardReader=boardMotion=null;}
  const boardMoved=control=>boardMotion===control||boardReader?.snapshot()===control;
  const actionIdentity=(key,item)=>item&&JSON.stringify([key,item.author,item.job]);
  function controlIdentity(control){
    const key=control&&rowKeys.get(control.closest("article"));
    return key?actionIdentity(control.dataset.action,JSON.parse(key)[0]):undefined;
  }
  function boardIdentity(control){
    const identity=controlIdentity(control);
    // Revisions and labels can change; an exact different job or author
    // cannot inherit the old action, including rows sharing a scope ID.
    if(identity&&[...panel.querySelectorAll("button[data-action]")].filter(b=>
      b.dataset.action===control.dataset.action&&controlIdentity(b)===identity).length===1)return identity;
  }
  panel.addEventListener("focusin",()=>{
    closeBoardReader();
    const control=focusedBoardAction();
    if(control)boardReader=watchReaderScroll({events:document,scrollEvents:window,
      focused:()=>focusedBoardAction()===control?control:null,position:()=>scrollY,
      limit:()=>Math.max(0,document.scrollingElement.scrollHeight-innerHeight)});
  });
  panel.addEventListener("focusout",closeBoardReader);
  function clear(){
    closeBoardReader();
    shown=null;receiptDialog=null;benchmarks=[];registry=null;rendered=renderedContext=null;
    outdated.clear();
    if(dialog){dialog.close();dialog.remove();dialog=null;}
    panel.hidden=true;
    panel.replaceChildren();
  }
  function edit(decision,item){
    // A dialog closes synchronously, but the browser can fire its close
    // event after the next activation of the button on the board.
    if(dialog&&!dialog.open){dialog.remove();dialog=null;}
    if(dialog||!ready()||!item)return;
    const amend=decision==="amend",decline=decision==="decline",verify=decision==="verify";
    // The authoritative list may contain line breaks inside a single subject.
    // One visible editor line must still stand for one exact original entry.
    const subjectLines=!decline&&!verify?item.subjects.map(subject=>subject.replace(/[\r\n\u0085\u2028\u2029]+/g," ")):[];
    const caption={confirm:"Confirm subjects",amend:"Save new version",decline:"Close assignment",verify:"Confirm original terms"}[decision];
    const modal=dialog=node("dialog","learn review-editor research-editor"),form=node("form"),fields=node("fieldset");
    const body=node("div","review-body"),title=node("h2","",caption);
    let correcting=false;
    body.addEventListener("focusin",e=>{
      if(!correcting&&e.target.matches("input,select,textarea"))e.target.scrollIntoView({block:"nearest"});
    });
    if(item){title.tabIndex=-1;title.autofocus=true;}
    modal.setAttribute("aria-label",caption);
    body.append(title);
    if(item){
      body.append(node("p","",memberName(item.author)+" · #"+item.scope_id+" v"+item.scope_revision+" · "+item.title));
      if(!amend&&!decline)body.append(node("p","",item.brief),node("p","","Success criterion · "+item.criterion));
      if(item.decision!=="unavailable"&&(!verify||item.trial_rule))researchEvidence(body,item,registry);
    }
    if(verify)body.append(node("p","","The original split was missing. Enter the terms you approved for work #"+item.job+
      ". This checks the saved receipts once. It cannot change the original vote or charges."));
    else if(!decline)body.append(node("small","","Use public information only. The researcher chooses the tests and works within their existing allowance."));
    function field(label,name,max,value="",tag="textarea"){
      const el=node(tag),wrap=node("label","",label);
      el.name=name;el.required=true;
      if(max)el.maxLength=max;
      if(value)el.value=value;
      if(tag==="textarea")el.rows=name==="brief"||name==="subjects"?3:2;
      wrap.append(el);fields.append(wrap);
      return el;
    }
    if(amend){
      field("Public brief","brief",2000,item?.brief);
      field("Success criterion","criterion",300,item?.criterion);
    }
    if(!decline&&!verify){
      // HTML maxlength counts UTF-16 units. Allow room for eight 60-character
      // subjects even when every character is a supplementary Unicode point.
      field("Required subjects · one per line, up to eight","subjects",1000,subjectLines.join("\n"));
      if(amend)fields.append(node("small","","If removing a subject, update the brief or criterion to match."));
    }
    const evidence=!decline&&evidenceEditor(fields,item,amend,benchmarks,registry);
    field("Reason for this decision","reason",350);
    const status=node("p","learn-message"),save=node("button","primary",caption),buttons=node("div","buttons");
    status.setAttribute("role","status");
    save.type="submit";
    const cancel=button("Cancel",()=>modal.close());
    body.append(fields);buttons.append(save,cancel);form.append(body,status,buttons);modal.append(form);
    let waiting=false,pending;
    function invalid(field,message,focus=control=>{
      control.focus();control.scrollIntoView({block:"center"});
    }){
      status.textContent=message;
      focus(form.elements.namedItem(field));
    }
    fields.addEventListener("input",()=>{if(!pending)status.textContent="";});
    modal.onclose=()=>{
      modal.remove();
      if(receiptDialog===modal)receiptDialog=null;
      if(dialog!==modal)return;
      dialog=null;
      if(document.activeElement===document.body){
        const key=decision+"-"+(item?.scope_id||0);
        restore(key,actionIdentity(key,item));
      }
    };
    modal.oncancel=e=>{if(waiting)e.preventDefault();};
    const at=version();
    if(amend){
      const clear=runPreview({api,form,fields,evidence,item,decision,registry,
        changed(){
          // The owner can still read and copy the draft. Never put it on a
          // different revision or reopen a version the server just rejected.
          save.disabled=true;
          outdated.set(item.scope_id,item.scope_revision);
          if(shown)draw(shown);
          refresh();
        },
        current:()=>dialog===modal&&modal.open&&!fields.disabled&&ready()});
      form.addEventListener("submit",clear);
      modal.addEventListener("close",clear,{once:true});
    }
    form.onsubmit=async e=>{
      e.preventDefault();
      if(waiting||dialog!==modal||!ready()||save.disabled)return;
      if(!pending){
        status.textContent="";
        const body=Object.fromEntries(new FormData(form));
        for(const k in body)if(k!=="subjects")body[k]=body[k].trim();
        if(verify){
          body.job=item.job;
          if(!evidence.apply(body))return;
        }else if(!decline){
          body.subjects=body.subjects.split(/\r?\n/).map(v=>{
            const i=subjectLines.indexOf(v);
            // Match the exact displayed entry before cleaning a new line.
            // JavaScript trim also erases U+FEFF, which is not server whitespace.
            return i<0?v.replace(/^\p{White_Space}+|\p{White_Space}+$/gu,""):item.subjects[i];
          }).filter(Boolean);
          const names=body.subjects.map(plainSubjectKey),plain=names.filter(name=>name!==null);
          if(!names.length||names.length>8||new Set(body.subjects).size!==names.length||
             new Set(plain).size!==plain.length||body.subjects.some(v=>[...v].length>60)){
            return invalid("subjects","Use 1–8 distinct subjects, up to 60 characters each.");
          }
          const before=item.subjects.map(plainSubjectKey);
          if(plain.length===names.length&&before.every(name=>name!==null)&&before.some(name=>!plain.includes(name))){
            if(!amend)return invalid("subjects","Use Amend scope to remove a proposed subject.");
            if(body.brief===item.brief&&body.criterion===item.criterion){
              return invalid("criterion","Update the brief or criterion to reflect this change.");
            }
          }
          if(!evidence.apply(body))return;
        }
        Object.assign(body,{member_id:item.author,scope_id:item.scope_id,scope_revision:item.scope_revision});
        pending={...body,decision,version:at,request_id:crypto.randomUUID()};
        receiptDialog=modal;
      }
      const origin=document.activeElement;
      const reader=origin===save||fields.contains(origin)?ownedReader(origin,{port:body,current:()=>dialog===modal&&modal.open}):null;
      status.textContent="Saving…";
      const lock=()=>{waiting=fields.disabled=save.disabled=cancel.disabled=true;};
      if(reader)reader.park(status,lock);else lock();
      status.tabIndex=0;
      let preservedControl;
      const correctionAnchor=()=>{
        const pane=elementPlacement(body);
        if(!pane)return null;
        const top=Math.max(pane.rect.top,pane.clip.top),bottom=Math.min(pane.rect.bottom,pane.clip.bottom);
        let partial;
        for(const label of fields.querySelectorAll("label")){
          const r=label.getBoundingClientRect();
          if(!r.height||r.bottom<=top||r.top>=bottom)continue;
          const mark={label,offset:r.top-pane.rect.top};
          if(r.top>=top&&r.bottom<=bottom)return mark;
          partial??=mark;
        }
        return partial;
      };
      const correct=(control,container=control,block="center")=>{
        // The owned handoff, not the native input-focus handler, decides
        // whether a submitted correction may reveal its field.
        correcting=true;
        try{reader?.handoff(control,()=>{preservedControl=control;});}
        finally{correcting=false;}
        if(!preservedControl&&document.activeElement===control)container.scrollIntoView({block});
      };
      try{
        const result=await api("research-scope",pending);
        if(dialog!==modal)return;
        if(!result?.ok||result.decision!==decision||!Number.isSafeInteger(result.scope_id)||
           (item&&result.scope_id!==item.scope_id)||result.scope_revision!==(item?.scope_revision||0)+(verify?0:1)||
           (verify&&(result.job!==item.job||typeof result.accepted!=="boolean")))
          throw Error("Unconfirmed");
        reader?.beforeApply();
        if(verify){
          status.textContent=result.accepted?"The saved receipts meet the confirmed terms.":
            "The saved receipts do not meet the confirmed terms. This work remains uncredited.";
          waiting=cancel.disabled=false;save.hidden=true;cancel.textContent="Done";reader?.handoff(cancel);
        }else modal.close();
        refresh();
      }catch(error){
        if(dialog!==modal)return;
        reader?.beforeApply();
        const anchor=error.status===400&&["trial_rule","research_subjects"].includes(error.code)&&
          reader&&document.activeElement===status?correctionAnchor():null;
        if(error.status===409||error.status===403){
          save.textContent=caption;
          status.textContent=error.status===403?"Only the owner can edit research. Close this form and check your access.":
            "The assignment changed. Close this form and review the latest version.";
          refresh();
        }else if(error.status===400){
          pending=null;receiptDialog=null;fields.disabled=save.disabled=false;save.textContent=caption;
          if(evidence&&error.code==="trial_rule"){
            evidence.explain(error.message,error.field,control=>correct(control,control.parentElement,"nearest"));
            // A deliberately refocused status is still a reader's control.
            // Do not hide it merely because the detailed warning is inline.
            status.textContent=document.activeElement===status?error.message:"";
          }else if(error.code==="research_subjects"&&["subjects","criterion"].includes(error.field)&&form.elements.namedItem(error.field)){
            invalid(error.field,error.message,correct);
          }else status.textContent="Check the fields and limits, then try again.";
        }else{
          status.textContent="Save unconfirmed. Retry to check the same request.";
          save.textContent="Check save";save.disabled=false;
        }
        waiting=cancel.disabled=false;
        reader?.handoff(save.disabled?cancel:save);
        // An inline warning can shift a later visible field even when the
        // browser elects not to anchor it. Preserve that semantic position
        // only for the same nonrevealing owned correction.
        if(anchor&&preservedControl&&preservedControl===document.activeElement&&body.contains(anchor.label)&&anchor.label.getClientRects().length){
          const delta=anchor.label.getBoundingClientRect().top-body.getBoundingClientRect().top-anchor.offset;
          if(Math.abs(delta)>1)body.scrollTop+=delta;
        }
      }finally{
        reader?.close();status.tabIndex=-1;
      }
    };
    document.body.append(modal);modal.showModal();
  }
  function restore(key,identity){
    const matches=[...panel.querySelectorAll("button[data-action]")].filter(b=>
      b.dataset.action===key&&(identity===undefined||controlIdentity(b)===identity));
    const action=identity===undefined||matches.length===1?matches[0]:null;
    (action||panel.querySelector("summary"))?.focus({preventScroll:true});
  }
  function revealBoardReader(target){
    target.scrollIntoView({block:"nearest",behavior:"instant"});
    const r=target.getBoundingClientRect();
    const delta=r.top<0?Math.floor(r.top):r.bottom>innerHeight?Math.ceil(r.bottom-innerHeight):0;
    if(delta&&Math.abs(delta)<=1)scrollBy({top:delta,behavior:"instant"});
  }
  function draw(items,names=benchmarks,measurements=registry){
    if(!items?.length){
      // The last historical review may disappear on refresh before its exact
      // receipt arrives (or while the owner reads an accepted/uncredited result).
      // Hide the empty board, but keep only that pending/result dialog. Explicit
      // navigation/role/session reset still calls clear and closes everything.
      if(!dialog?.open||receiptDialog!==dialog||!ready()){
        const summary=panel.querySelector(":scope > summary"),focused=document.activeElement;
        const legacy=focused===summary||panel.contains(focused)&&focused.matches('button[data-action^="decline-"]');
        const action=document.hasFocus()&&focusedBoardAction(),owned=legacy||action;
        const rect=owned&&focused.getBoundingClientRect(),reveal=owned&&rect.top>=0&&rect.bottom<=innerHeight&&
          (!action||!boardMoved(action));
        const y=scrollY;
        clear();
        if(owned){
          const heading=$("initiatives-title");
          heading.tabIndex=-1;heading.focus({preventScroll:true});
          if(reveal)revealBoardReader(heading);
          else if(legacy&&scrollY!==y)scrollTo({top:y,behavior:"instant"});
        }
        return;
      }
      shown=null;benchmarks=[];registry=null;rendered=renderedContext=null;outdated.clear();
      panel.hidden=true;panel.replaceChildren();
      return;
    }
    benchmarks=names;registry=measurements;
    shown=items;
    for(const [id,revision] of outdated){
      if(!items.some(v=>v.scope_id===id&&v.scope_revision===revision))outdated.delete(id);
    }
    // Other Work updates need not replace this historical reading pane.
    // Compare the complete scope/registry and displayed roster labels so an
    // unchanged projection keeps its text selection and existing controls.
    const context=JSON.stringify([benchmarks,registry]);
    const entries=items.map(item=>{
      const author=memberName(item.author),reviewer=item.reason?(item.reviewer==="owner"?"You":memberName(item.reviewer)):null;
      return {item,author,reviewer,key:JSON.stringify([item,author,reviewer,outdated.has(item.scope_id)])};
    });
    const projection=JSON.stringify([context,entries.map(entry=>entry.key)]);
    if(rendered===projection&&!panel.hidden&&panel.childElementCount)return;
    rendered=null;
    const active=document.activeElement,focused=panel.contains(active)?active.dataset.action||"":"";
    // A fresh card can still offer the same action. Remember its reader
    // independently of whether the old evidence can stay on screen.
    const previous=focusedBoardAction(),owner=boardIdentity(previous),readerMoved=owner&&boardMoved(active);
    const focusAt=owner&&!readerMoved&&document.hasFocus()&&active.matches(":focus-visible:not(:active)")?
      elementPlacement(active):null;
    const prior=[...panel.children].filter(row=>rowKeys.has(row)),selection=document.getSelection();
    // A genuine newer keyboard focus owns its exact card even when the
    // browser retains an older text range. With no focused card, preserve
    // the same unambiguous selection for the reader.
    const reading=prior.find(row=>row.contains(active))||(selection?.rangeCount===1&&!selection.isCollapsed&&prior.find(row=>
      row.contains(selection.anchorNode)&&row.contains(selection.focusNode)));
    const key=rowKeys.get(reading),candidate=key&&
      prior.filter(row=>rowKeys.get(row)===key).length===1&&entries.filter(entry=>entry.key===key).length===1?reading:null;
    let anchor=renderedContext===context?candidate:null;
    const range=candidate&&document.hasFocus()&&active===document.body&&selection?.rangeCount===1&&
      !selection.isCollapsed&&candidate.contains(selection.anchorNode)&&candidate.contains(selection.focusNode)?
      selection.getRangeAt(0):null;
    const placement=range&&elementPlacement(candidate),fragments=range&&Array.from(range.getClientRects()).filter(r=>r.width>0&&r.height>0);
    const fragment=placement?fragments.findIndex(r=>
      r.top>=placement.clip.top&&r.bottom<=placement.clip.bottom&&r.left>=placement.clip.left&&r.right<=placement.clip.right&&
      candidate.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))):-1;
    const selected=fragment>=0?{top:fragments[fragment].top,start:range.startContainer,end:range.endContainer,
      from:range.startOffset,to:range.endOffset}:null;
    function action(label,decision,item,cls){
      const el=button(label,()=>edit(decision,item),cls);
      el.dataset.action=decision+"-"+(item?.scope_id||0);
      return el;
    }
    const review=items.filter(v=>v.decision==="propose"||v.decision==="verify").length;
    panel.hidden=false;
    const heading=node("summary","","Earlier research assignments"+(review?" · "+review+" awaiting review":""));
    heading.dataset.action="heading";const desired=[heading];
    function appendRow(row,identity){
      // The registry may change another card without changing this exact
      // reader's evidence or controls. Compare the freshly rendered row.
      if(!anchor&&candidate&&identity===key&&candidate.isEqualNode(row))anchor=candidate;
      desired.push(anchor&&identity===key?anchor:row);
    }
    for(const {item,author,reviewer,key:identity} of entries){
      if(anchor&&identity===key){desired.push(anchor);continue;}
      const row=node("article","initiative"),buttons=node("div","buttons");
      rowKeys.set(row,identity);
      row.append(node("strong","",item.title),
        node("small","",author+" · #"+item.scope_id+" v"+item.scope_revision));
      if(item.decision==="verify"){
        row.append(node("small","needed","Past work #"+item.job+" · Confirm the original requirements to check credit."),
          action("Review earlier evidence","verify",item));
        appendRow(row,identity);
        continue;
      }
      if(outdated.has(item.scope_id)){
        const retry=button("Refresh assignments",()=>refresh());
        retry.dataset.action="refresh-"+item.scope_id;
        row.append(node("small","","Assignment changed. Refresh to see the latest version."),retry);
        appendRow(row,identity);
        continue;
      }
      if(item.decision==="unavailable"){
        row.append(node("small","","Member or supporting evidence no longer available."));
      }else{
        const proposed=item.decision==="propose";
        if(!item.trial_rule_error)row.append(node("small","needed",proposed?"Awaiting independent scope review":
          item.waiting||"Earlier assignment · review or close"));
        row.append(node("p","",item.brief),node("p","","Success criterion · "+item.criterion),
          node("p","",(proposed?"Proposed":"Required")+" subjects · "+item.subjects.join(", ")));
        researchEvidence(row,item,registry);
        if(item.reason)row.append(node("small","",reviewer+" · "+item.reason));
        if(proposed&&!item.trial_rule_error)buttons.append(action("Review subjects","confirm",item,"primary"));
        buttons.append(action("Amend scope","amend",item));
      }
      buttons.append(action("Close assignment","decline",item));
      row.append(buttons);appendRow(row,identity);
    }
    if(anchor){
      for(const child of [...panel.children])if(child!==anchor)child.remove();
      const at=desired.indexOf(anchor);
      desired.forEach((row,i)=>{if(row!==anchor)panel.insertBefore(row,i<at?anchor:null);});
    }else{
      panel.replaceChildren();for(const row of desired)panel.append(row);
    }
    if(selected&&document.hasFocus()&&document.activeElement===active&&anchor?.isConnected&&
       selection.rangeCount===1&&selection.getRangeAt(0)===range&&
       range.startContainer===selected.start&&range.endContainer===selected.end&&
       range.startOffset===selected.from&&range.endOffset===selected.to){
      const next=Array.from(range.getClientRects()).filter(r=>r.width>0&&r.height>0);
      if(next.length===fragments.length){
        const delta=next[fragment].top-selected.top;
        if(Math.abs(delta)>1)scrollBy({top:delta,behavior:"instant"});
      }
    }
    const retired=focused&&!active.isConnected&&document.activeElement===document.body;
    if(retired){
      restore(focused,previous?owner??null:undefined);
      // A removed action's fallback is the still-current board summary.
      // Reveal it only for the visible, unmoved keyboard reader we own.
      if(focusAt?.full&&document.hasFocus()&&document.activeElement===heading&&
         !elementPlacement(heading)?.full)revealBoardReader(heading);
    }
    const current=focusedBoardAction();
    if(owner&&(retired||current===active)&&boardIdentity(current)===owner){
      // Only our own restoration inherits motion. Layout may already
      // have anchored a retained button at its previous position.
      if(retired&&readerMoved)boardMotion=current;
      if(focusAt?.full&&document.hasFocus()){
        const delta=current.getBoundingClientRect().top-focusAt.rect.top;
        if(Math.abs(delta)>1)scrollBy({top:delta,behavior:"instant"});
      }
    }
    rendered=projection;renderedContext=context;
  }
  return {draw,clear};
}
