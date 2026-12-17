import { $, node } from "./ui.js";

const date=t=>new Date(t*1000).toLocaleString();
const steps={guide:"Encontrar la guía",network:"Identificar la red de prueba",explorer:"Consultar el explorador",other:"Otro paso"};
const stats={onboarding_completion:"Task completed",return_7d:"Recorded returns",question_resolution:"Confirmed resolutions",repeat_questions:"Asked again"};
const labels={invited:"Invited",active:"Participating",withdrawn:"Withdrawn",declined:"Declined",revoked:"Removed",cancelled:"Cancelled"};
function button(name,fn,cls=""){
  const b=node("button",cls,name);
  b.type="button";b.onclick=fn;
  return b;
}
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
function form(title,save,kind="primary"){
  const f=node("form","initiative"),submit=node("button",kind,title);
  submit.type="submit";
  f.onsubmit=e=>{e.preventDefault();save(Object.fromEntries(new FormData(f)));};
  return [f,submit];
}

export function communityPanel(api){
  const root=$("community"),panel=$("community-panel");
  let account,seq=0,busy=false,last="",retry=null,checked=0;
  const info=node("p");
  info.setAttribute("role","status");
  function clear(){
    account=null;seq++;busy=false;last="";retry=null;checked=0;
    root.hidden=true;root.open=false;panel.replaceChildren();
    info.replaceChildren();
  }
  async function update(payload,passive=false){
    if(!account||busy)return;
    const call=++seq;
    checked=Date.now();
    busy=!passive;
    const signature=JSON.stringify(payload);
    if(payload&&retry?.signature!==signature)retry={signature,request:{...payload,request_id:crypto.randomUUID()}};
    panel.inert=busy;
    try{
      const data=payload?await api("contribute",retry.request):await api("community");
      if(call!==seq||!account||data.owner!==(account.role==="owner"))return;
      if(payload)retry=null;
      const phase=data.projects.map(p=>[data.now<p.initial_end,data.now<p.end,
        p.members.some(m=>m.first_action&&data.now>=m.first_action+86400)]);
      const tag=JSON.stringify([data.can_invite,data.projects,phase]);
      if(payload||tag!==last||!passive){
        last=tag;draw(data,payload);
      }
    }catch(e){
      if(call!==seq||!account)return;
      if(e.status===428){
        const login=node("a","","Confirm with Google");
        login.href="/signin.html?confirm=1#activity";
        info.replaceChildren("Confirm before sharing. ",login);
      }else{
        info.textContent=e.status===409?"This project changed. Refresh before continuing.":
          e.status===403?"Check your invitation and the exact viewer address.":
          e.status===400?"Check the text and the invitation. Use a public Syscoin GitHub or X link, or leave it blank.":
          "Could not confirm the update. Try again or refresh.";
      }
      if(!info.isConnected)panel.prepend(info);
    }finally{
      if(seq===call){busy=false;panel.inert=false;}
    }
  }
  function invitation(project,projects,now){
    const box=section(project?"Invite one more viewer":"Start an opt-in project");
    box.dataset.key=project?.id||"new";
    const [f,go]=form("Invite in Studio",body=>{
      if(confirm("Share this brief with "+body.email+" in Studio? No email will be sent."))
        update({...body,action:"invite",project:project?.id||"",approved:true});
    });
    f.append(node("small","","Only a named Google viewer can accept. The first week is for contributions and the second for voluntary returns."));
    if(!project){
      field(f,"Project or cohort name","label",80);
      const kind=field(f,"Project","kind",0,{"es-zksys":"Spanish zkSYS testnet onboarding",general:"Community feedback"});
      field(f,"Invitation for this group. For onboarding, include the testnet guide in Spanish.","brief",600);
      const baseline=field(f,"Earlier cohort","baseline",0,{},false);
      kind.onchange=()=>{
        baseline.replaceChildren(new Option("No baseline",""));
        for(const p of projects)if(p.kind===kind.value&&p.end<=now)
          baseline.add(new Option(p.label+" · "+date(p.start),p.id));
        baseline.parentElement.hidden=baseline.length===1;
      };
      kind.onchange();
    }
    field(f,"Approved viewer email","email",254);
    f.append(go);box.append(f);return box;
  }
  function participation(box,p,m,send,spanish,now){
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
      field(f,t("Public Syscoin GitHub or X link, optional","Enlace público de Syscoin en GitHub o X, opcional"),"source",500,null,false);
      f.append(go);box.append(f);
    }else if(m.first_action&&now<p.end&&!m.returned){
      const from=Math.max(p.initial_end,m.first_action+86400);
      if(now>=from)box.append(button(t("I returned to this project","Volví a participar en el proyecto"),()=>send("return",{confirmed:true})));
      else box.append(node("small","",t("Return from ","Vuelve a partir de ")+date(from)));
    }
    if(m.returned)box.append(node("small","needed",t("Return recorded","Regreso registrado")));
  }
  function member(p,m,owner,now){
    const box=node("article","initiative"),es=p.kind==="es-zksys"&&!owner;
    const send=(action,values={})=>update({...values,action,member:m.id,revision:m.revision});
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
      if(post.state==="resolved")part.append(node("strong","needed",es?"Confirmaste la solución":"Confirmed by requester"));
      if(post.state==="reopened")part.append(node("strong","",es?"Sigue pendiente":"More help requested"));
      if(owner&&["pending","reopened"].includes(post.state)){
        const [f,go]=form("Share reply",body=>{
          if(confirm("Share this reply only with this contributor in Studio?"))send("answer",{...body,post:post.id,approved:true});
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
  function draw({owner,can_invite,projects,now},sent){
    root.hidden=!can_invite&&!projects.length;
    // Carry a draft only to the same form, topic and audience. The account's
    // whole panel is cleared when the user or permission changes.
    const forms=new Map();
    for(const box of panel.querySelectorAll("[data-key]")){
      if(sent?.action==="invite"&&box.dataset.key===(sent.project||"new"))continue;
      if(["proposal","question"].includes(sent?.action)&&box.dataset.key==="post-"+sent.member)continue;
      forms.set(box.dataset.key,box);
    }
    const open=new Set([...panel.querySelectorAll("[data-project][open]")].map(box=>box.dataset.project));
    const spanish=!owner&&projects.length&&projects.every(p=>p.kind==="es-zksys");
    root.querySelector("summary").textContent=spanish?"Proyectos comunitarios":"Community projects";
    info.textContent=sent?.action==="invite"?"Invitation saved in Studio.":sent?.action==="answer"?"Reply shared with the contributor.":"";
    panel.replaceChildren(info,button(spanish?"Actualizar proyectos":"Refresh projects",()=>update(),"quiet"));
    if(can_invite)panel.append(invitation(null,projects,now));
    for(const p of projects){
      const es=p.kind==="es-zksys",box=section(p.label+(es?" · zkSYS en español":""));
      box.dataset.project=p.id;
      box.open=open.has(p.id)||(!owner&&projects.length===1)||sent?.project===p.id;
      box.append(node("p","answer",p.brief),node("small","",
        (es&&!owner?"Primera semana · ":"Initial week · ")+date(p.start)+" – "+date(p.initial_end)),
        node("small","",(es&&!owner?"Seguimiento · ":"Follow-up · ")+date(p.initial_end)+" – "+date(p.end)));
      if(owner){
        if(can_invite&&now<p.initial_end)box.append(invitation(p,projects,now));
        for(const r of p.evidence){
          const pending=r.metric==="return_7d"&&now<p.end;
          const count=pending?r.recorded+" recorded from "+r.initial+" so far":r.numerator+"/"+r.denominator;
          const status=now<r.ended_at?" · Period open":r.value==null?" · Inconclusive":"";
          box.append(node("small","",stats[r.metric]+" · "+count+" · "+
            (pending?"":r.missing+" missing · ")+r.withdrawn+" withdrawn"+status));
        }
      }
      for(const m of p.members)box.append(member(p,m,owner,now));
      panel.append(box);
    }
    for(const box of panel.querySelectorAll("[data-key]")){
      const old=forms.get(box.dataset.key);
      if(!old)continue;
      if(old.open)box.open=true;
      const fields="input,select,textarea";
      const current=box.querySelectorAll(fields);
      old.querySelectorAll(fields).forEach((field,i)=>{
        if(current[i]?.name!==field.name)return;
        if(field.name==="baseline"&&![...current[i].options].some(o=>o.value===field.value))return;
        current[i].value=field.value;
        if(field.name==="kind")current[i].onchange();
      });
    }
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
