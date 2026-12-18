import { $, node, text } from "./ui.js";
import { threadFiles } from "./thread-files.js";

const types={peer:"Shared task",project:"Project",session:"Assignment",work:"Submission",job:"Engineering",case:"Support",research:"Research"};
const labels={offered:"Invited",offer:"Invited",working:"Accepted",update:"Progress",volunteer:"Volunteered",submit:"Submitted",
  approve:"Approved",changes:"Changes requested",decline:"Declined",interest:"Role request",transfer:"Offered handoff",
  accept:"Accepted",question:"Needs clarification",answer:"Clarified",useful:"Useful",revise:"Revision requested",duplicate:"Duplicate"};
const label=key=>labels[key]||key.replaceAll("_"," ").replace(/^./,c=>c.toUpperCase());
const button=(caption,run,cls="task-action")=>{
  const b=node("button",cls,caption);
  b.type="button";b.onclick=run;
  return b;
};
function time(at,now){
  const date=new Date(at*1000),s=Math.max(0,now-at);
  const elapsed=s<60?"Just now":s<3600?Math.floor(s/60)+"m ago":s<86400?Math.floor(s/3600)+"h ago":
    s<604800?Math.floor(s/86400)+"d ago":date.toLocaleDateString(undefined,{month:"short",day:"numeric",year:"numeric"});
  const t=node("time","",elapsed);
  t.dateTime=date.toISOString();t.title=date.toLocaleString();
  return t;
}
function query(fields){
  const params=new URLSearchParams();
  for(const [k,value] of Object.entries(fields))if(value)params.set(k,value);
  return params.size?"&"+params:"";
}

// One browser is also used on Work. Only a selected task or one page is held.
// No background task edits, drafts, work records or messages in browser storage.
function browser({root,api,name,openChat,current,changed}){
  let page,request,busy=false,signature="",lastRead=0,member="",selection=null;
  const display=(names,key)=>names?.[key]||name(key)||key;
  function reset(){
    request?.abort();request=page=null;
    signature="";busy=false;lastRead=0;selection=null;member="";
    root.replaceChildren();root.removeAttribute("aria-busy");
  }
  const home=(who=member)=>({filter:who,path:[]});
  function controls(parent,previous,next,caption="Older"){
    if(!previous&&!next)return;
    const bar=node("div","task-nav");
    if(previous)bar.append(button("Newer",()=>load(previous)));
    if(next)bar.append(button(caption,()=>load(next)));
    parent.append(bar);
  }
  function title(card,now){
    const head=node("div","task-byline");
    head.append(node("span","",types[card.key.split(":")[0]]||"Task"),time(card.updated,now));
    return head;
  }
  function status(card){
    const badge=node("span","task-state",label(card.state));
    badge.classList.toggle("closed",card.closed);
    return badge;
  }
  function heading(box,caption,back){
    const row=node("div","task-nav");
    if(back)row.append(button("‹ "+back,()=>load(page.parent),"task-back"));
    if(caption)row.append(node("strong","",caption));
    row.append(button("Refresh",()=>load(page,true),"task-refresh"));
    box.append(row);
  }
  function list(box,data){
    if(page.filter!==data.member)throw Error();
    heading(box,selection?"Choose a task":page.filter?display(data.names,page.filter):"All tasks");
    const filter=page.filter;
    if(member||selection){
      const bar=node("div","task-filter");
      if(member){
        for(const who of [member,""]){
          const b=button(who?"This member":"Everyone",()=>load(home(who)));
          b.setAttribute("aria-pressed",String(who===filter));bar.append(b);
        }
      }
      if(selection)bar.append(button("Cancel",()=>{selection=null;load(home());}));
      box.append(bar);
    }
    if(selection)box.append(node("p","task-caption","Link message #"+selection.id+". Links keep existing chat access."));
    if(!data.items.length)box.append(node("p","task-empty",filter?"No assignments or submissions recorded yet.":"No tasks on this page."));
    const grid=node("div","task-cards");
    for(const card of data.items){
      const item=button(null,()=>selection?link(card,selection,true):load({item:card.key,parent:page}),"task-card");
      item.dataset.key=card.key;
      item.append(title(card,data.now),node("strong","",card.title));
      const sub=node("div","task-byline");
      const people=card.assignees.map(id=>display(data.names,id));
      sub.append(status(card),node("span","task-team",people.join(", ")||"No assignee"));
      item.append(sub);
      if(selection)item.append(node("span","task-choose","Link here"));
      grid.append(item);
    }
    box.append(grid);
    const path=page.path;
    controls(box,path.length?{...page,path:path.slice(0,-1)}:null,
      data.before?{...page,path:[...path,data.before]}:null,"Earlier tasks");
  }
  function paginator(box,field,cursor){
    const path=page[field]||[];
    controls(box,path.length?{...page,[field]:path.slice(0,-1)}:null,
      cursor?{...page,[field]:[...path,cursor]}:null);
  }
  function detail(box,data){
    const {card,names,now,links}=data;
    if(card.key!==page.item)throw Error();
    heading(box,"","Tasks");
    box.append(title(card,now),node("h4","task-title",card.title),status(card));
    const facts=node("dl","task-facts");
    function fact(k,v){
      if(v)facts.append(node("dt","",k),node("dd","",v));
    }
    fact("Created by",card.creator&&display(names,card.creator));
    fact("Responsible",card.assignees.map(id=>display(names,id)).join(", ")||"No assignee");
    fact("Supervisor",card.supervisor&&display(names,card.supervisor));
    fact("Shared with",card.audience==="team"?"Team":card.audience==="studio"?"Studio":"");
    box.append(facts);
    if(data.summary)box.append(node("p","task-copy",data.summary));
    if(data.expected)box.append(node("strong","task-kicker","Expected result"),node("p","task-copy",data.expected));
    box.append(node("h4","","Discussions"));
    if(!links.items.length)box.append(node("p","task-caption","No visible messages linked. Use the link icon on a chat message."));
    for(const m of links.items){
      const row=node("div","task-source"),go=button(null,()=>load({message:m,parent:page}),"task-conversation");
      const by=node("div","task-byline");
      by.append(node("strong","",m.title),time(m.created_at,now));
      go.append(by,node("span","task-sample",display(names,m.member_id)+" · "+m.body));
      row.append(go);
      if(m.explicit){
        const remove=button("Unlink",()=>link(card,m,false),"task-unlink");
        remove.setAttribute("aria-label","Unlink message "+m.id);
        row.append(remove);
      }
      box.append(row);
    }
    paginator(box,"links",links.before);
    if(data.commitments?.length){
      box.append(node("h4","","Participation"));
      for(const c of data.commitments){
        const by=node("div","task-byline");
        by.append(node("span","",display(names,c.member)),node("span","",label(c.state)));
        box.append(by);
      }
    }
    if(data.outputs?.length||page.outputs?.length){
      box.append(node("h4","","Submissions"));
      for(const out of data.outputs){
        const post=node("article","task-update");
        post.append(node("strong","",out.title),node("small","",out.name+" · v"+out.version),node("p","task-copy",out.body));
        const assessment=out.contested?"Contested":out.recommended?"Used by a peer":"Reported";
        post.append(node("small","",assessment+" · "+out.checks+" independent checks · "+out.uses+" independent uses"));
        box.append(post);
      }
      paginator(box,"outputs",data.outputs_before);
    }
    if(data.events.length||page.events?.length)box.append(node("h4","","Updates"));
    for(const e of data.events){
      const post=node("article","task-update"),by=node("div","task-byline");
      by.append(node("strong","",display(names,e.actor)),time(e.at,now));
      post.append(by,node("small","",label(e.kind)+(e.member?" · "+display(names,e.member):"")));
      if(e.body)post.append(node("p","task-copy",e.body));
      box.append(post);
    }
    paginator(box,"events",data.before);
  }
  function discussion(box,data){
    const m=page.message;
    if(data.thread!==m.thread)throw Error();
    heading(box,"","Task");
    const source=data.items.find(i=>i.id===m.id);
    if(!source||source.held)throw Error("This message is no longer available.");
    box.append(node("h4","task-title",data.group?.title||m.title));
    const row=node("div","task-nav");
    row.append(button("Open conversation",()=>openChat(m),"task-open"));
    box.append(row);
    const log=node("div","task-context");
    const start=data.items.indexOf(source);
    for(const item of data.items.slice(Math.max(0,start-5),start+1)){
      const post=node("article","task-update");
      post.classList.toggle("task-target",item.id===m.id);
      post.append(node("strong","",item.member_id==="owner"?"You":name(item.member_id)),
        node("small","",new Date(item.created_at*1000).toLocaleString()),
        node("p","task-copy",item.held?"Message on hold":item.body));
      log.append(post);
    }
    box.append(log);
  }
  async function load(next,quiet=false){
    if(!current())return;
    request?.abort();
    const cycle=request=new AbortController();
    const valid=()=>cycle===request&&current();
    const previous=page;
    page=next;busy=true;
    if(!quiet){
      root.replaceChildren(node("p","task-caption","Loading…"));
      signature="";
    }
    root.setAttribute("aria-busy","true");
    try{
      const m=page.message;
      const data=await api(m?"conversation":"worklog",null,m?query({member:m.thread,before:m.id+1}):
        page.item?query({item:page.item,before:page.events?.at(-1),linked_before:page.links?.at(-1),
          outputs_before:page.outputs?.at(-1)}):query({member:page.filter,before:page.path.at(-1)}),false,cycle.signal);
      if(!valid())return;
      const mark=JSON.stringify({...data,now:Math.floor(data.now/60)});
      lastRead=Date.now();
      if(mark===signature&&previous===page)return;
      const box=node("div","task-page");
      if(m)discussion(box,data);
      else if(page.item)detail(box,data);
      else list(box,data);
      const top=root.scrollTop;
      root.replaceChildren(box);
      root.scrollTop=quiet?top:0;
      signature=mark;
    }catch(e){
      if(valid()){
        signature="";
        root.replaceChildren(node("p","task-caption",e.status?e.message:"Couldn’t refresh this view."),
          button("Retry",()=>load(next)),button("Tasks",()=>{selection=null;load(home());}));
      }
    }finally{
      if(valid()){busy=false;root.removeAttribute("aria-busy");}
    }
  }
  async function link(card,m,adding){
    if(busy||!current())return;
    const cycle=request=new AbortController();
    const body={operation:crypto.randomUUID(),key:card.key,stamp:card.stamp,thread:m.thread,event:m.id,link:adding};
    busy=true;root.setAttribute("aria-busy","true");
    root.replaceChildren(node("p","task-caption",adding?"Linking message…":"Removing link…"));
    let warning="";
    try{
      await api("task-link",body,"",false,cycle.signal);
    }catch(e){
      warning=e.status?e.message:"Check the refreshed discussion for this message before retrying.";
    }
    if(cycle!==request||!current())return;
    selection=null;
    const dst={item:card.key,parent:adding?page:page.parent};
    await load(dst);
    if(warning&&current()&&page===dst)root.prepend(node("p","task-warning",warning));
    changed();
  }
  return {
    reset,
    show(who="",item="",message=null){
      reset();member=who;selection=message;
      const start=home();
      return load(item?{item,parent:start}:start);
    },
    refresh(){
      if(page&&!busy&&!selection&&Date.now()-lastRead>12000)return load(page,true);
    }
  };
}

export function conversationTools({api,name,thread,session,openChat,changed,resize,clearInspection}){
  const modal=$("detail"),side=$("chat-side"),directory=$("task-directory");
  const tabs={profile:$("profile-toggle"),work:$("open-work"),shared:$("open-shared")};
  const targets={profile:$("person-more"),work:$("side-work"),shared:$("side-shared")};
  let panel="",person="",identity="",mediaRefresh=0,expires=0;
  const current=()=>!!session()&&!document.hidden&&Date.now()<session().expires_at*1000;
  const inside=()=>current()&&identity===thread()&&modal.open;
  const service={api,name,openChat,changed};
  const work=browser({...service,root:targets.work,current:()=>inside()&&panel==="work"});
  const all=browser({...service,root:$("directory-work"),current:()=>current()&&directory.open&&!directory.hidden});
  const gallery=threadFiles({root:targets.shared,api,name,jump:id=>openChat({id,thread:identity})});
  // On a narrow screen a sheet temporarily takes the log's place. A poll may
  // replace the article in the meantime, so retain its message ID and offset.
  let anchor=null;
  function reposition(fn){
    const log=$("messages");
    if(log.clientHeight){
      const top=log.getBoundingClientRect().top;
      const first=Array.from(log.children).find(row=>row.getBoundingClientRect().bottom>top);
      anchor={first,id:first?.dataset.message,offset:first?.getBoundingClientRect().top-top,
        end:log.scrollHeight-log.clientHeight-log.scrollTop<40,scroll:log.scrollTop};
    }
    fn();resize();
    if(!log.clientHeight||!anchor)return;
    const first=anchor.first?.isConnected?anchor.first:
      anchor.id&&Array.from(log.children).find(row=>row.dataset.message===anchor.id);
    if(anchor.end)log.scrollTop=log.scrollHeight;
    else if(first)log.scrollTop+=first.getBoundingClientRect().top-log.getBoundingClientRect().top-anchor.offset;
    else log.scrollTop=anchor.scroll;
    anchor=null;
  }
  function setPanel(next,item="",message=null){
    const prior=panel;
    if(next!==panel){
      work.reset();gallery.reset();
      if(panel==="profile")clearInspection();
    }
    panel=next;
    reposition(()=>{
      modal.dataset.side=panel;
      side.hidden=!panel;
      for(const [key,pane] of Object.entries(targets)){
        pane.hidden=key!==panel;
        tabs[key].setAttribute("aria-expanded",String(key===panel));
      }
      text("side-title",({profile:identity.startsWith("group:")?"Group details":identity.startsWith("pair:")?"Participants":"Profile",
        work:"Work",shared:"Shared"})[panel]||"");
    });
    if(panel==="work")work.show(person,item,message);
    if(panel==="shared"){gallery.open(identity);mediaRefresh=Date.now();}
    if(!panel&&prior)tabs[prior].focus({preventScroll:true});
  }
  const expand=$("expand-chat");
  function maximize(active){
    reposition(()=>{
      modal.classList.toggle("maximized",active);
      expand.setAttribute("aria-pressed",String(active));
      expand.title=expand.ariaLabel=active?"Restore chat":"Maximize chat";
    });
  }
  expand.onclick=()=>maximize(!modal.classList.contains("maximized"));
  $("side-close").onclick=()=>setPanel("");
  for(const [key,trigger] of Object.entries(tabs))trigger.onclick=()=>{
    if(!modal.classList.contains("view-only"))setPanel(panel===key?"":key);
  };
  $("profile-work").onclick=()=>setPanel("work");
  function reset(){
    work.reset();gallery.reset();
    if(panel==="profile")clearInspection();
    panel=identity=person=modal.dataset.side="";
    side.hidden=$("profile-work").hidden=true;
    for(const target of Object.values(targets))target.hidden=true;
    for(const trigger of Object.values(tabs))trigger.setAttribute("aria-expanded","false");
    maximize(false);
    anchor=null;
  }
  function begin(){
    identity=thread()||"";
    const owner=current(),profile=modal.classList.contains("view-only");
    person=identity.startsWith("dm:")?identity.slice(3):"";
    $("profile-work").hidden=!owner||!person;
    $("open-work").hidden=$("open-shared").hidden=expand.hidden=!owner;
    $("side-close").hidden=profile;
    if(profile)setPanel("profile");
  }
  function decorate(list){
    // Keep the existing article and its players while adding task references.
    const rows=new Map(list.items.map(m=>[String(m.id),m]));
    for(const article of $("messages").querySelectorAll("article[data-message]")){
      const row=rows.get(article.dataset.message);
      if(!row||row.held||row.simulated||article.querySelector(".link-to-task"))continue;
      const b=button(null,()=>setPanel("work","",{thread:identity,id:row.id}),"link-to-task");
      b.title=b.ariaLabel="Link message "+row.id+" to a task";
      const ns="http://www.w3.org/2000/svg",svg=document.createElementNS(ns,"svg");
      for(const [key,value] of Object.entries({width:"15",height:"15",viewBox:"0 0 24 24","aria-hidden":"true"}))
        svg.setAttribute(key,value);
      const path=document.createElementNS(ns,"path");
      path.setAttribute("d","m9 15 6-6m-5-1 3-3a4.24 4.24 0 0 1 6 6l-3 3m-2 2-3 3a4.24 4.24 0 1 1-6-6l3-3");
      svg.append(path);b.append(svg);article.querySelector(".message-head")?.append(b);
      for(const ref of row.tasks||[]){
        const chip=button(ref.title,()=>setPanel("work",ref.key),"linked-task");
        chip.title="Open task · "+ref.title;
        article.append(chip);
      }
    }
    if(panel==="work")work.refresh();
    if(panel==="shared"&&Date.now()-mediaRefresh>12000){mediaRefresh=Date.now();gallery.refresh();}
  }
  function hide(){
    clearTimeout(expires);
    directory.open=false;directory.hidden=true;all.reset();
    if(panel==="shared"||panel==="work")setPanel("");
  }
  directory.ontoggle=()=>directory.open&&!directory.hidden?all.show():all.reset();
  return {
    reset,begin,decorate,hide,
    profile(){if(panel!=="profile")setPanel("profile");},
    collapse(){
      if(panel&&!modal.classList.contains("view-only")){setPanel("");return true;}
      if(modal.classList.contains("maximized")){maximize(false);return true;}
      return false;
    },
    update(visible){
      if(!current())return hide();
      clearTimeout(expires);
      expires=setTimeout(hide,Math.min(2147483647,session().expires_at*1000-Date.now()));
      directory.hidden=!visible;
      if(!visible){directory.open=false;all.reset();}
      else if(directory.open)all.refresh();
    }
  };
}
