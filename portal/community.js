import { $, node, button, ownedReader, localTimestamp as date } from "./ui.js";

const steps={guide:"Encontrar la guía",network:"Identificar la red de prueba",explorer:"Consultar el explorador",other:"Otro paso"};
// Each existing measure has its own sample unit. Withdrawals are people
// even on question-level measures, not omitted or withdrawn questions.
const feedbackUnit=["question with requester feedback recorded in the measurement window",
  "questions with requester feedback recorded in the measurement window"];
const missingFeedback=["question without requester feedback recorded in the measurement window",
  "questions without requester feedback recorded in the measurement window"];
const stats={
  onboarding_completion:["Reported task completions",["reported outcome","reported outcomes"],
    ["participant without a reported outcome","participants without a reported outcome"]],
  return_7d:["Community follow-ups",["initial participant","initial participants"],
    ["initial participant pending observation","initial participants pending observation"]],
  question_resolution:["Confirmed resolutions",feedbackUnit,missingFeedback],
  repeat_questions:["Asked again",feedbackUnit,missingFeedback]
};
const withUnit=(n,[one,many])=>n+" "+(n===1?one:many);
// Mark only generated, known-language reader text, never its authored container.
const spanishReadWarning="No se pudieron actualizar los proyectos. Inténtalo de nuevo.";
function readerLanguage(el,spanish){
  if(spanish)el.lang="es";else el.removeAttribute("lang");
  return el;
}
function readerPhase(spanish,es,en,dates){
  const row=node("small");
  if(spanish)row.append(readerLanguage(node("span","",es),true),dates);
  else row.textContent=en+dates;
  return row;
}
const labels={invited:"Invited",active:"Participating",withdrawn:"Withdrawn",declined:"Declined",revoked:"Removed",cancelled:"Cancelled"};
function field(form,title,name,limit=0,choices=null,required=true){
  const label=node("label","",title);
  const input=node(choices?"select":limit>100&&name!=="email"?"textarea":"input");
  if(choices)for(const [key,value] of Object.entries(choices))input.add(new Option(value,key));
  else input.maxLength=limit;
  input.required=required;input.name=name;
  if(name==="email")input.type="email";
  label.append(input);form.append(label);
  return input;
}
function section(title){
  const box=node("details","trace");
  box.append(node("summary","",title));
  return box;
}
function form(title,save){
  const f=node("form","initiative"),submit=node("button","primary",title);
  submit.type="submit";
  f.onsubmit=e=>{e.preventDefault();save(Object.fromEntries(new FormData(f)));};
  return [f,submit];
}

export function communityPanel(api){
  const root=$("community"),panel=$("community-panel");
  let account,seq=0,busy=false,last="",retry=null,checked=0;
  let readSpanish=false;
  const readingProjects=new WeakSet(),readerRows=new WeakMap();
  const info=node("p"),readInfo=node("p");
  info.setAttribute("role","status");readInfo.setAttribute("role","status");
  readInfo.dataset.communityRead="true";
  const refreshControl=()=>panel.querySelector("[data-community-refresh]");
  function restoreFocus(target,from=document.body,reveal=true){
    if(document.activeElement!==from||!target?.getClientRects().length||target.disabled)return;
    target.focus({preventScroll:true});
    if(!reveal)return;
    target.scrollIntoView({block:"nearest",behavior:"instant"});
    // Nearest scrolling may round to a CSS pixel. Finish only an intended
    // reveal of the actual focused control if it still has a clipped edge.
    if(document.activeElement!==target)return;
    const bounds=target.getBoundingClientRect();
    if(bounds.height<=innerHeight){
      const correction=bounds.top<0?Math.floor(bounds.top):bounds.bottom>innerHeight?Math.ceil(bounds.bottom-innerHeight):0;
      if(correction)scrollBy({top:correction,behavior:"instant"});
    }
  }
  const projectBoxes=()=>[...panel.querySelectorAll(":scope > [data-project]")];
  const projectSummary=box=>box.querySelector(":scope > summary");
  function uniqueProject(boxes,id){
    const matches=boxes.filter(box=>box.dataset.project===id);
    return matches.length===1&&readingProjects.has(matches[0])?matches[0]:null;
  }
  function watchProjectMotion(){
    const guard=new AbortController(),options={capture:true,passive:true,signal:guard.signal};
    let owner=null,intent=null,touch=null;
    const focused=()=>{
      const summary=document.activeElement,box=summary?.parentElement;
      return box?.parentElement===panel&&readerRows.has(box)&&projectSummary(box)===summary?summary:null;
    };
    // Input alone is not a viewport decision (for example at a scroll edge).
    // Observe actual motion for the same current reader during this read.
    const remember=()=>{
      if(intent&&focused()===intent.control&&scrollY!==intent.y)owner=intent.control;
    };
    let observedControl=focused(),observedY=scrollY;
    const observe=()=>{observedControl=focused();observedY=scrollY;};
    const start=control=>{
      remember();
      // A compositor wheel scroll can land before its wheel event is
      // delivered. Compare with the last observed viewport for this control.
      intent={control,y:observedControl===control?observedY:scrollY};
      remember();
    };
    window.addEventListener("focusin",()=>{
      const current=focused();
      if(owner!==current)owner=null;
      if(intent?.control!==current)intent=null;
      if(touch?.control!==current)touch=null;
      observe();
    },options);
    window.addEventListener("wheel",event=>{
      const control=focused();
      if(event.isTrusted&&event.deltaY&&control)start(control);
    },options);
    window.addEventListener("keydown",event=>{
      const control=focused();
      if(event.isTrusted&&control&&["ArrowUp","ArrowDown","PageUp","PageDown","Home","End"].includes(event.key))start(control);
    },options);
    window.addEventListener("touchstart",event=>{
      const control=focused();
      if(event.isTrusted&&control&&event.touches.length===1)touch={control,y:scrollY};
    },options);
    window.addEventListener("touchmove",event=>{
      if(event.isTrusted&&touch&&focused()===touch.control)intent=touch;
    },options);
    window.addEventListener("touchend",event=>{
      if(!event.isTrusted)return;
      remember();if(intent===touch)intent=null;touch=null;
    },options);
    // A native scroll may cancel touch delivery before its motion lands.
    window.addEventListener("touchcancel",event=>{if(event.isTrusted)touch=null;},options);
    window.addEventListener("scroll",()=>{remember();observe();},options);
    return {current(){remember();return owner===focused()?owner:null;},clear:()=>guard.abort()};
  }
  function projectReading(boxes,focused,motionOwner){
    const box=boxes.find(box=>readingProjects.has(box)&&projectSummary(box)===focused);
    if(!box)return null;
    const r=focused.getBoundingClientRect(),moved=motionOwner===focused;
    const reveal=!moved&&r.top>=0&&r.bottom<=innerHeight;
    let marker;
    if(moved||r.bottom<=0||r.top>=innerHeight){
      for(const candidate of boxes){
        if(candidate===box||uniqueProject(boxes,candidate.dataset.project)!==candidate)continue;
        const summary=projectSummary(candidate),bounds=summary.getBoundingClientRect();
        if(bounds.top<0||bounds.bottom>innerHeight||bounds.width<=0||bounds.height<=0)continue;
        if(!summary.contains(document.elementFromPoint(bounds.left+bounds.width/2,bounds.top+bounds.height/2)))continue;
        marker={id:candidate.dataset.project,text:summary.textContent,top:bounds.top};
        break;
      }
    }
    return {id:box.dataset.project,unique:uniqueProject(boxes,box.dataset.project)===box,reveal,scroll:scrollY,marker};
  }
  function restoreProjectReading(reading){
    if(!reading||root.hidden||!root.open)return;
    const boxes=projectBoxes(),box=reading.unique&&uniqueProject(boxes,reading.id);
    const target=box?projectSummary(box):refreshControl(),active=document.activeElement;
    if(active!==document.body&&active!==target)return;
    if(active!==target)restoreFocus(target,document.body,reading.reveal);
    else if(reading.reveal){
      const r=target.getBoundingClientRect();
      if(r.top<0||r.bottom>innerHeight)restoreFocus(target,target,true);
    }
    if(document.activeElement!==target||reading.reveal)return;
    const marker=box&&reading.marker&&uniqueProject(boxes,reading.marker.id);
    const summary=marker&&projectSummary(marker);
    if(summary&&summary.textContent===reading.marker.text){
      const delta=summary.getBoundingClientRect().top-reading.marker.top;
      if(Math.abs(delta)>1)scrollBy({top:delta,behavior:"instant"});
    }else if(scrollY!==reading.scroll)scrollTo({top:reading.scroll,behavior:"instant"});
  }
  function updateReaderRows(children){
    // A current selection belongs to its actual retained DOM, not to saved
    // text or offsets. Move surrounding rows rather than detaching that row.
    const selection=window.getSelection(),active=document.activeElement;
    const retained=children.filter(row=>row.parentElement===panel&&readerRows.has(row));
    const pinned=retained.find(row=>selection&&!selection.isCollapsed&&
      row.contains(selection.anchorNode)&&row.contains(selection.focusNode))||
      retained.find(row=>row.contains(active));
    const wanted=new Set(children);
    for(const row of [...panel.children])if(!wanted.has(row))row.remove();
    if(pinned){
      const i=children.indexOf(pinned);
      let next=pinned;
      for(let j=i-1;j>=0;j--){
        const row=children[j];
        if(row.parentElement!==panel||row.nextElementSibling!==next)panel.insertBefore(row,next);
        next=row;
      }
      let previous=pinned;
      for(let j=i+1;j<children.length;j++){
        const row=children[j];
        if(previous.nextElementSibling!==row)panel.insertBefore(row,previous.nextElementSibling);
        previous=row;
      }
      return;
    }
    for(let i=0;i<children.length;i++)
      if(panel.children[i]!==children[i])panel.insertBefore(children[i],panel.children[i]||null);
  }
  function clear(){
    account=null;seq++;busy=false;last="";retry=null;checked=0;
    root.hidden=true;root.open=false;panel.replaceChildren();
    info.replaceChildren();readInfo.replaceChildren();readerLanguage(readInfo,false);readSpanish=false;
  }
  async function update(payload,passive=false,spanish=false){
    if(!account||busy)return;
    const call=++seq;
    checked=Date.now();
    busy=!passive;
    const signature=JSON.stringify(payload);
    if(payload&&retry?.signature!==signature)retry={signature,request:{...payload,request_id:crypto.randomUUID()}};
    // An explicit read makes the whole panel inert. Park only the focused
    // read launcher on its visible outer disclosure, then return on settle
    // if the reader has not used another control or closed the disclosure.
    const parking=root.querySelector(":scope > summary");
    const reader=!payload&&!passive?ownedReader(refreshControl(),{
      current:()=>seq===call&&!!account&&root.open&&!root.hidden}):null;
    let hiddenOwned=null;
    if(reader){
      const tab=parking.getAttribute("tabindex");
      reader.park(parking,()=>{
        // The disclosure remains a native keyboard stop while reading.
        if(tab===null)parking.removeAttribute("tabindex");else parking.setAttribute("tabindex",tab);
        panel.inert=busy;
      });
      parking.addEventListener("click",reader.close);
    }else panel.inert=busy;
    const motion=!payload&&passive&&account.role==="viewer"?watchProjectMotion():null;
    try{
      const data=payload?await api("contribute",retry.request):await api("community");
      if(call!==seq||!account||data.owner!==(account.role==="owner"))return;
      reader?.beforeApply();
      if(payload)retry=null;
      const phase=data.projects.map(p=>[data.now<p.initial_end,data.now<p.end,
        p.members.some(m=>m.first_action&&data.now>=m.first_action+86400)]);
      const tag=JSON.stringify([data.can_invite,data.projects,phase]);
      // Both successful read and contribution responses contain the fresh
      // projects view. Clear only the obsolete read warning. If its
      // confirmation was the focused control, return to the read launcher.
      const redraw=payload||tag!==last||!passive;
      const restoreRead=readInfo.contains(document.activeElement);
      const restoreRefresh=!payload&&passive&&redraw&&document.activeElement===refreshControl();
      const bounds=restoreRefresh&&document.activeElement.getBoundingClientRect();
      // A valid empty read hides the whole disclosure, including any
      // control the reader deliberately moved back to during the request.
      // Only the actual current focus inside that disappearing surface
      // needs a fallback; a surviving outside control keeps its focus.
      if(!payload&&redraw&&!data.can_invite&&!data.projects.length&&
         root.contains(document.activeElement))hiddenOwned=document.activeElement;
      const motionOwner=motion?.current();
      motion?.clear();
      readInfo.replaceChildren();readerLanguage(readInfo,false);readInfo.remove();
      if(redraw){
        last=tag;draw(data,payload,!payload&&passive,motionOwner);
      }
      if(restoreRead)restoreFocus(refreshControl());
      else if(restoreRefresh)restoreFocus(refreshControl(),document.body,bounds.top>=0&&bounds.bottom<=innerHeight);
    }catch(e){
      if(call!==seq||!account)return;
      reader?.beforeApply();
      const feedback=payload?info:readInfo;
      const restoreRead=!payload&&readInfo.contains(document.activeElement);
      if(e.status===428){
        const login=node("a","","Confirm with Google");
        login.href="/signin.html?confirm=1#activity";
        feedback.replaceChildren(payload?"Confirm before sharing. ":"Confirm to refresh projects. ",login);
      }else if(!payload){
        feedback.textContent=e.status===403?"Check your invitation and the exact viewer address.":
          readSpanish?spanishReadWarning:"Could not refresh projects. Try again.";
      }else{
        info.textContent=e.status===409?"This project changed. Refresh before continuing.":
          e.status===403?"Check your invitation and the exact viewer address.":
          e.status===400&&payload?.action==="developer_result"?"Check the observer’s signature, sample, challenge and submission window.":
          e.status===400&&payload?.kind==="zksys-build"?"Check the observer’s public key and project details.":
          e.status===400?(spanish?"Revisa el texto y la invitación. La fuente opcional debe ser un enlace público a una incidencia o pull request de GitHub, una publicación en X o un comentario canónico de Reddit.":
            "Check the text and the invitation. An optional source must be a public GitHub issue or pull request, X post or canonical Reddit comment link."):
          "Could not confirm the update. Try again or refresh.";
      }
      if(!payload)readerLanguage(readInfo,readInfo.textContent===spanishReadWarning);
      if(!feedback.isConnected)panel.prepend(feedback);
      if(restoreRead)restoreFocus(readInfo.querySelector("a")||refreshControl());
    }finally{
      motion?.clear();
      if(reader)parking.removeEventListener("click",reader.close);
      if(seq===call){
        busy=false;panel.inert=false;
        const active=document.activeElement;
        if(hiddenOwned&&root.hidden&&(active===document.body||active===hiddenOwned&&!active.getClientRects().length)){
          const heading=$("heading");heading.tabIndex=-1;restoreFocus(heading,active);
        }else reader?.handoff(refreshControl());
      }
      reader?.close();
    }
  }
  function invitation(project,projects,now){
    const box=section(project?"Invite one more viewer":"Start an opt-in project");
    box.dataset.key=project?.id||"new";
    const [f,go]=form("Invite in Studio",body=>{
      if(confirm("Share this brief with "+body.email+" in Studio? No email will be sent."))
        update({...body,action:"invite",project:project?.id||"",approved:true});
    });
    f.append(node("small","","Only a named Google viewer can accept."));
    if(!project){
      field(f,"Project or cohort name","label",80);
      const kind=field(f,"Project","kind",0,{general:"Community feedback","es-zksys":"Spanish zkSYS testnet onboarding","zksys-build":"zkSYS local build and return"});
      const brief=field(f,"Invitation for this group","brief",600);
      const hint=node("small");hint.id="community-brief-hint";
      brief.setAttribute("aria-describedby",hint.id);f.append(hint);
      const observer=field(f,"Independent observer’s public key","observer",72);
      observer.placeholder="ed25519:…";
      observer.pattern="ed25519:[a-f0-9]{64}";
      const rules=node("small","","An independent observer checks each local run. Keep their private key off Studio. Enroll first-time developers during the first 24 hours. A comparison needs all first attempts witnessed, at least five successful builders and a 60% build rate in each group.");
      f.append(rules);
      const baseline=field(f,"Earlier cohort","baseline",0,{},false);
      kind.onchange=()=>{
        const dev=kind.value==="zksys-build";
        hint.textContent=kind.value==="es-zksys"?"Include the testnet guide in Spanish.":
          dev?"Describe the witnessed local build and later return task.":"Describe the purpose and what feedback you are inviting.";
        observer.disabled=rules.hidden=observer.parentElement.hidden=!dev;
        observer.required=dev;
        if(!dev)observer.value="";
        baseline.replaceChildren(new Option("No baseline",""));
        for(const p of projects)if(p.kind===kind.value&&p.end<=now&&!p.archived)
          baseline.add(new Option(p.label+" · "+date(p.start),p.id));
        baseline.parentElement.hidden=baseline.length===1;
      };
      kind.onchange();
    }
    field(f,"Approved viewer email","email",254);
    f.append(go);box.append(f);return box;
  }
  function developer(box,p,m,send,now){
    if(m.state==="invited"){
      if(now<p.enroll_until&&!p.archived){
        box.append(node("p","","Optional. Join one cohort for this version. An independent observer witnesses your local build and later diagnosis. Studio checks the signed observations and timing and shares aggregate results with the team. You can withdraw."),
          button("Consent and join the exercise",()=>{
            if(confirm("Allow verification of this sample and comparison of your participation across cohorts?"))
              send("join",{consent:true,developer_consent:true});
          }));
      }
      box.append(button("Decline",()=>send("decline")));
      return;
    }
    const d=m.developer;
    if(!d)return;
    const state={enrolling:"Enrollment open. Check back after "+date(d.opens)+".",
      build:"Build the local sample with the network in the guide. Keep the zipapp for your return.",
      built:"First build verified. Return from "+date(d.opens)+" until "+date(d.closes)+".",
      "wrong-network":"This first build used the other network. You can practice again offline.",
      diagnose:"Use the same zipapp to diagnose the second transaction batch for the observer.",
      unverified:"Studio could not recheck this observation. Ask the observer for help.",
      returned:"Return diagnosis verified.",closed:"No exercise is open. Refresh to check for an update."};
    box.append(node("p","",state[d.state]));
    if(!d.challenge)return;
    box.append(node("small","","Use the Studio checkout and the network ID in your guide. Share this challenge only with the observer."),
      node("p","answer",d.challenge),node("p","answer",d.state==="build"?
        'python -B -m scripts.developer_sample build --app reader.pyz --challenge "$CHALLENGE" --chain-id "$CHAIN_ID"':
        'python -B -m scripts.developer_sample run --app reader.pyz --challenge "$CHALLENGE"'),
      node("small","","Set CHALLENGE to the value above. See docs/developer-builds.md for the observer steps. Submit before "+date(d.closes)+"."));
    const [f,go]=form("Verify observation",body=>{
      let receipt;
      try{receipt=JSON.parse(body.receipt);}
      catch{info.textContent="Paste the observer’s complete JSON receipt.";return;}
      send("developer_result",{receipt});
    });
    f.dataset.key="developer-"+m.id+"-"+m.revision;
    field(f,"Signed JSON receipt","receipt",2048);
    f.append(go);box.append(f);
  }
  function participation(box,p,m,send,spanish,now){
    if(p.kind==="zksys-build")return developer(box,p,m,send,now);
    const t=(en,es)=>spanish?es:en;
    if(m.state==="invited"){
      if(now<p.initial_end){
        const [f,go]=form(t("Join voluntarily","Quiero participar"),body=>send("join",{...body,consent:true}));
        f.dataset.key="join-"+m.id;
        f.append(node("small","",t(
          "Optional. The owner sees your contributions. Studio shares case topics with its AI team and measures outcomes in aggregate. You can withdraw.",
          "Participar es opcional. El responsable ve tus aportes. Studio comparte el tema de tu caso con su equipo de IA y mide resultados agregados. Puedes retirarte.")));
        field(f,t("Credit name, optional","Nombre para el crédito, opcional"),"credit",60,null,false);
        f.append(go);box.append(f);
      }
      box.append(button(t("Decline","No participar"),()=>send("decline")));
      return;
    }
    if(now<p.initial_end){
      if(spanish){
        if(m.tutorial?.scope){
          const version=m.tutorial.revisions.map(v=>"v"+v).join(", ");
          box.append(node("small","","Puedes empezar sin confirmar la lectura. Studio contará en conjunto cuántas personas que leyeron esta guía finalizaron la prueba o volvieron la segunda semana. Al retirarte, se elimina la confirmación."),
            button("Leí la guía de arriba · "+version,()=>{
              if(confirm("¿Confirmas que leíste esta versión antes de empezar y aceptas incluir tu resultado en el recuento del grupo?"))
                send("confirm_tutorial",{scope:m.tutorial.scope,confirmed:true});
            }));
        }else if(m.tutorial?.confirmed)box.append(node("small","needed","Lectura confirmada."));
        box.append(node("p","","Con la guía del proyecto, busca la red de prueba de zkSYS y abre un bloque público en el explorador. No conectes una cartera ni firmes nada."));
        if(!m.attempted)box.append(button("Ya empecé la prueba",()=>send("attempt")));
        else if(!m.completed){
          const [f,go]=form("Registrar resultado",body=>send("outcome",body));
          field(f,m.stopped?"Si ya terminaste":"¿Dónde te detuviste por primera vez?","step",0,
            {"":"Elige un resultado",...(!m.stopped?steps:{}),completed:"Pude ver un bloque de prueba"});
          f.append(go);box.append(f);
        }else box.append(node("small","needed","Prueba completada según tu informe."));
      }
      const [f,go]=form(t("Share with the owner","Enviar al responsable"),({action,...body})=>send(action,body));
      f.dataset.key="post-"+m.id;
      field(f,t("Your contribution","Tu aporte"),"action",0,{question:t("Question","Pregunta"),proposal:t("Proposal","Propuesta")});
      field(f,t("Leave out personal details and account data.","No incluyas datos personales ni de cuentas."),"body",800);
      field(f,t("Public GitHub issue or pull request, X post or canonical Reddit comment link (optional)","Enlace público a una incidencia o pull request de GitHub, publicación en X o comentario canónico de Reddit (opcional)"),"source",500,null,false);
      f.append(go);box.append(f);
    }else if(m.first_action&&now<p.end&&!m.returned){
      const from=Math.max(p.initial_end,m.first_action+86400);
      if(now>=from)box.append(button(t("I returned to this project","Volví a participar en el proyecto"),()=>send("return",{confirmed:true})));
      else box.append(node("small","",t("Return from ","Vuelve a partir de ")+date(from)));
    }
    if(m.returned)box.append(node("small","needed",t("Return recorded","Regreso registrado")));
  }
  function exchange(box,post,send,owner,es){
    const x=post.exchange;
    if(!x)return;
    const t=(en,spanish)=>es?spanish:en;
    const act=(action,values={})=>send(action,{post:post.id,scope:x.scope,...values});
    const role=t("Earlier AI exchange","Intercambio anterior con IA");
    box.append(node("strong","",role+(x.topic?" · "+x.topic:"")));
    if(x.opening)box.append(node("p","answer",x.opening));
    if(x.detail)box.append(node("small","",x.kind==="teach"?t("Contributor insight","Aporte del participante"):
      t("Contributor challenge","Objeción del participante")),node("p","answer",x.detail));
    if(x.answer)box.append(node("small","",x.state==="review"?"AI draft · visible only to you":role),
      node("p","answer",x.answer));
    const note={
      waiting:t("Earlier unanswered request. Ask the owner or close this record.","Solicitud anterior sin respuesta. Consulta al responsable o cierra este registro."),
      working:t("Earlier reply remains unconfirmed. Studio won’t resend.","La respuesta anterior no está confirmada. Studio no repetirá el envío."),
      unconfirmed:t("No confirmed reply. Ask the owner for help. Studio won’t resend.","No hay respuesta confirmada. Consulta al responsable. Studio no repetirá el envío."),
      checking:t("Earlier note. Ask the owner directly or close this record.","Aporte anterior. Consulta al responsable directamente o cierra este registro."),
      ready:t("Earlier approved note. No AI reply is scheduled.","Aporte anterior aprobado. No hay ninguna respuesta de IA programada."),
      review:t("The owner must review the reply first.","El responsable debe revisar la respuesta."),
      declined:t("No reply was shared. The owner can still help.","No se compartió una respuesta. El responsable aún puede ayudarte."),
      ended:t("This exchange is no longer active.","Este intercambio ha terminado.")
    }[x.state];
    if(note)box.append(node("small","",note));
    if(owner&&x.state==="review"){
      box.append(button("Share reviewed reply",()=>{
        if(confirm("I checked the reply for accuracy and privacy. Share this exact recorded text in Studio with this contributor?"))
          act("approve_exchange",{approved:true});
      }));
    }
    if(!owner&&["invited","answered"].includes(x.state))
      box.append(button(t("Confirm resolution","Confirmar solución"),()=>{
        if(confirm(t("Did this resolve your question?","¿Se resolvió tu duda?")))
          act("confirm_exchange",{confirmed:true});
      }));
    if(!owner||x.state!=="resolved")box.append(button(owner?"Close exchange":t("Withdraw exchange","Retirar intercambio"),()=>{
      if(confirm(t("Remove this exchange and its confirmation? The original question stays. An earlier send to the AI provider cannot be recalled.",
        "¿Quitar el intercambio y su confirmación? La pregunta original se conserva. Un envío previo al proveedor de IA no se puede deshacer.")))
        act("withdraw_exchange");
    },"quiet"));
  }
  function member(p,m,owner,now){
    const box=node("article","initiative"),es=p.kind==="es-zksys"&&!owner;
    const send=(action,values={})=>update({...values,action,member:m.id,revision:m.revision},false,es);
    box.append(node("strong","",(m.credit?m.credit+" · ":"")+(es?"Participante":"Contributor")+" #"+m.id+" · "+
      (es?(m.state==="active"?"Participando":"Invitación"):labels[m.state])));
    if(!owner)participation(box,p,m,send,es,now);
    if(m.stopped)box.append(node("small","",(es?"Primer obstáculo · ":"First stop · ")+steps[m.stopped]));
    for(const post of m.posts){
      const part=node("div","initiative");
      const name=post.kind==="question"?(es?"Pregunta":"Question")+" · #"+post.ticket:(es?"Propuesta":"Proposal");
      part.append(node("strong","",name),node("p","answer",post.body));
      if(post.source)part.append(node("small","",post.source));
      if(post.reply)part.append(node("small","",es?"Respuesta del responsable":"Owner reply"),node("p","answer",post.reply));
      exchange(part,post,send,owner,es);
      if(post.state==="resolved")part.append(node("strong","needed",es?"Confirmaste la solución":"Confirmed by requester"));
      if(post.state==="reopened")part.append(node("strong","",es?"Sigue pendiente":"More help requested"));
      if(owner&&["pending","reopened"].includes(post.state)){
        const [f,go]=form("Share reply",body=>{
          if(confirm((post.exchange?"This closes the optional exchange. ":"")+"Share this reply only with this contributor in Studio?"))
            send("answer",{...body,post:post.id,approved:true});
        });
        f.dataset.key="reply-"+post.id+"-"+post.state;
        field(f,"Reply visible to this contributor","body",1200);
        f.append(go);part.append(f);
      }else if(!owner&&post.state==="replied"){
        const buttons=node("div","buttons");
        buttons.append(button(es?"Se resolvió":"That resolved it",()=>send("resolve",{post:post.id})),
          button(es?"Sigo con la duda":"I still need help",()=>send("reopen",{post:post.id})));
        part.append(buttons);
      }
      box.append(part);
    }
    if(m.state==="active"||owner&&m.state==="invited")
      box.append(button(owner?"Remove invitation":es?"Retirarme del proyecto":"Withdraw",()=>{
        if(confirm(es?"¿Retirar tus aportes y dejar de participar?":"Remove participation, posts, credit and outcomes from this project?"))
          send(owner?"revoke":"withdraw");
      },"quiet"));
    return box;
  }
  function draw({owner,can_invite,projects,now},sent,passive=false,motionOwner=null){
    root.hidden=!can_invite&&!projects.length;
    const passiveReader=passive&&!owner&&!can_invite;
    const previous=passiveReader?projectBoxes():[];
    const reading=passiveReader&&!root.hidden?projectReading(previous,document.activeElement,motionOwner):null;
    // Carry a draft only to the same form, topic and audience. The account's
    // whole panel is cleared when the user or permission changes.
    const forms=new Map(),focused=document.activeElement;
    for(const box of panel.querySelectorAll("[data-key]")){
      if(sent?.action==="invite"&&box.dataset.key===(sent.project||"new"))continue;
      if(["proposal","question"].includes(sent?.action)&&box.dataset.key==="post-"+sent.member)continue;
      forms.set(box.dataset.key,box);
    }
    const open=new Set([...panel.querySelectorAll("[data-project][open]")].map(box=>box.dataset.project));
    const spanish=!owner&&projects.length&&projects.every(p=>p.kind==="es-zksys");
    readSpanish=Boolean(spanish);
    readerLanguage(root.querySelector("summary"),spanish).textContent=spanish?"Proyectos comunitarios":"Community projects";
    // A refreshed list is not a receipt for a pending submission.
    if(sent||!retry)info.textContent=sent?.action==="invite"?"Invitation saved in Studio.":sent?.action==="answer"?"Reply shared with the contributor.":"";
    const refresh=readerLanguage(button(spanish?"Actualizar proyectos":"Refresh projects",()=>update(),"quiet"),spanish);
    refresh.dataset.communityRefresh="true";
    const children=[info,refresh];
    if(readInfo.textContent)children.unshift(readInfo);
    if(can_invite)children.push(invitation(null,projects,now));
    for(const p of projects){
      const es=p.kind==="es-zksys",box=section(p.label);
      if(es)box.querySelector("summary").append(readerLanguage(node("span",""," · zkSYS en español"),true));
      box.dataset.project=p.id;
      const readOnly=!owner&&!can_invite&&!p.members.length;
      if(readOnly)readingProjects.add(box);
      const prior=passiveReader&&readOnly&&projects.filter(item=>String(item.id)===box.dataset.project).length===1&&
        uniqueProject(previous,box.dataset.project);
      box.open=prior?prior.open:open.has(p.id)||(!owner&&projects.length===1)||sent?.project===p.id;
      box.append(node("p","answer",p.brief));
      if(p.kind==="zksys-build")box.append(
        node("small","",p.protocol.sample+" · Enrollment closes "+date(p.enroll_until)),
        node("small","","First build by "+date(p.initial_end)+". Return 24 hours to seven days after the witnessed build."),
        node("small","","Observation closes "+date(p.end)),
        node("p","answer","Observer · "+p.observer));
      else box.append(readerPhase(es&&!owner,"Primera semana · ","Initial week · ",date(p.start)+" – "+date(p.initial_end)),
        readerPhase(es&&!owner,"Seguimiento · ","Follow-up · ",date(p.initial_end)+" – "+date(p.end)));
      if(p.archived)box.append(readerLanguage(node("small","",es&&!owner?"Esta muestra o invitación cambió. Ya no se aceptan nuevos envíos.":
        "This sample or invitation changed. New submissions are closed."),es&&!owner));
      if(owner){
        if(can_invite&&!p.archived&&now<(p.enroll_until??p.initial_end))box.append(invitation(p,projects,now));
        for(const r of p.evidence){
          if(r.metric==="developer_retention_7d"){
            box.append(node("small","",r.attempts+" of "+r.enrolled+" first attempts observed · "+r.builds+" built · "+
              r.recorded+" completed the later diagnosis · "+r.withdrawn+" withdrawn"));
            if(r.reason)box.append(node("small","",r.reason));
            continue;
          }
          const [label,sample,missing]=Object.hasOwn(stats,r.metric)?stats[r.metric]:
            [r.metric,["observation","observations"],["missing observation","missing observations"]];
          const pending=r.metric==="return_7d"&&now<p.end;
          const count=pending?r.recorded+" recorded from "+withUnit(r.initial,sample)+" so far":
            r.numerator+" of "+withUnit(r.denominator,sample);
          const status=now<r.ended_at?"Period open":r.value==null?"Inconclusive":"";
          box.append(node("small","",[label,count,pending?"":withUnit(r.missing,missing),
            withUnit(r.withdrawn,["participant withdrawn","participants withdrawn"]),status].filter(Boolean).join(" · ")));
        }
      }
      for(const m of p.members)box.append(member(p,m,owner,now));
      if(readOnly&&account?.role==="viewer"){
        const projection=JSON.stringify(p);
        readerRows.set(box,projection);
        if(prior&&readerRows.get(prior)===projection&&prior.isEqualNode(box)){children.push(prior);continue;}
      }
      children.push(box);
    }
    if(passiveReader&&children.some(row=>row.parentElement===panel&&readerRows.has(row)))updateReaderRows(children);
    else panel.replaceChildren(...children);
    for(const box of panel.querySelectorAll("[data-key]")){
      const old=forms.get(box.dataset.key);
      if(!old)continue;
      if(old.open)box.open=true;
      const fields="input,select,textarea";
      const current=box.querySelectorAll(fields);
      old.querySelectorAll(fields).forEach((field,i)=>{
        if(current[i]?.name!==field.name)return;
        const replacement=current[i];
        if(field.name==="baseline"&&![...replacement.options].some(o=>o.value===field.value)){
          // A retired cohort is no longer selectable. Keep the replacement
          // selector only if visible; otherwise return to the project kind.
          if(field===focused)restoreFocus(replacement.getClientRects().length?replacement:box.querySelector('[name="kind"]'));
          return;
        }
        replacement.value=field.name==="kind"&&!Array.from(replacement.options).some(o=>o.value===field.value)?"general":field.value;
        // Only the invitation's project kind repopulates a baseline list.
        if(field.name==="kind")replacement.onchange?.();
        if(field===focused){
          replacement.focus({preventScroll:true});
          if(field.selectionStart!=null)
            replacement.setSelectionRange(field.selectionStart,field.selectionEnd,field.selectionDirection);
        }
      });
    }
    restoreProjectReading(reading);
  }
  function sync(user){
    if(!user){if(account)clear();return;}
    if(account&&account.email===user.email&&account.role===user.role){
      if(Date.now()-checked>=20000)update(null,true);
      return;
    }
    clear();account=user;
    panel.inert=false;update();
  }
  function hasDraft(){
    return !!retry||[...panel.querySelectorAll("input,textarea,select")].some(field=>
      field.localName==="select"?field.selectedIndex>0:!!field.value);
  }
  return {sync,clear,hasDraft};
}
