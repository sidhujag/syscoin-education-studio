/* Owner-only conversation browser. A read never acknowledges someone else's mail. */
(() => {
  "use strict";
  function el(tag,cls,...children) {
    const node=document.createElement(tag);
    node.className=cls;
    node.append(...children);
    return node;
  }
  function button(title,fn,cls="") {
    const b=el("button",cls,title);
    b.type="button";
    b.onclick=fn;
    return b;
  }
  function field(title,type="search") {
    const input=el("input","");
    input.type=type;
    input.placeholder=title;
    input.autocomplete="off";
    input.setAttribute("aria-label",title);
    return input;
  }
  const clock=at=>new Date(at*1000).toLocaleTimeString(undefined,{hour:"numeric",minute:"2-digit"});
  const day=at=>new Date(at*1000).toLocaleDateString(undefined,{month:"short",day:"numeric",year:"numeric"});
  const category=t=>t.split(":")[0];
  const direct=t=>t.split(":")[1];

  function mount(root,{request,act,select,openWork,openChat,navigate}) {
    let current="",mode="dm",visible=false,closed=false,serial=0,older=false;
    let data,people=new Map(),threads=[],loaded=null,signature="",listKey="",rows=[],cursor=null,limit=70;
    const pending=new Set(),drafts=new Map(),errors=new Map(),seen=new Map();
    const search=field("Find a conversation");
    const filters=el("div","ch-tabs");
    const list=el("div","ch-list");
    const newGroup=button("New group",()=>picker(false),"ch-link");
    const sidebar=el("aside","ch-side",el("div","ch-sidehead",el("h2","","Chats"),newGroup),search,filters,list);
    const header=el("div","ch-head");
    const timeline=el("div","ch-log");
    timeline.tabIndex=0;
    timeline.setAttribute("role","log");
    timeline.setAttribute("aria-label","Messages");
    const input=el("textarea","");
    input.rows=1;
    input.maxLength=1200;
    const send=button("Send",submit,"primary");
    const compose=el("div","ch-compose",input,send);
    const note=el("p","ch-note");
    const failure=el("p","ch-error");
    const alert=el("p","ch-error");
    failure.setAttribute("role","alert");
    alert.setAttribute("role","status");
    const empty=el("div","ch-blank",el("h2","","Choose a conversation"),
      el("p","muted","Start with a person or bring a team together."));
    const main=el("section","ch-main",header,timeline,failure,compose,note);
    const dialog=el("dialog","ch-dialog");
    dialog.setAttribute("aria-labelledby","ch-group-title");
    root.replaceChildren(alert,el("div","ch-layout",sidebar,main,empty),dialog);

    const active=id=>people.has(id)&&Boolean(people.get(id)?.rank);
    const name=id=>id==="owner"?"You":people.get(id)?.name||"Past member";
    function title(row) {
      const parts=row.thread.split(":");
      if (parts[0]==="group") return row.title;
      if (parts[0]==="pair") return name(parts[1])+" ↔ "+name(parts[2]);
      return name(parts[1]);
    }
    function face(thread,size=38) {
      const [kind,first,second]=thread.split(":");
      const avatar=(id,n)=>window.StudioPortrait?.create(id,n)||el("span","",name(id)[0]);
      if (kind==="group") return el("span","ch-hash","#");
      if (kind==="pair") return el("span","ch-pair",avatar(first,28),avatar(second,28));
      return avatar(first,size);
    }
    for (const [key,label] of [["dm","Mine"],["group","Groups"],["pair","Between members"]]) {
      const b=button(label,()=>{
        mode=key; search.value=""; limit=70; list.scrollTop=0; drawList();
      });
      b.dataset.filter=key;
      filters.append(b);
    }
    function drawList() {
      const q=search.value.trim().toLocaleLowerCase();
      const collection=threads.filter(t=>category(t.thread)===mode);
      if (mode==="dm") {
        const listed=new Set(collection.map(t=>t.thread));
        for (const m of data.members) {
          if (!listed.has("dm:"+m.id)) collection.push({thread:"dm:"+m.id,preview:m.role});
        }
      }
      const matches=collection.filter(t=>!q || [title(t),t.preview,people.get(direct(t.thread))?.role]
        .some(value=>value?.toLocaleLowerCase().includes(q)));
      const shown=matches.slice(0,limit);
      const key=JSON.stringify([mode,current,shown,matches.length,shown.map(t=>title(t)),[...drafts.keys()]]);
      if (key===listKey) return;
      listKey=key;
      for (const b of filters.children) b.setAttribute("aria-pressed",String(b.dataset.filter===mode));
      const prior=document.activeElement?.dataset.thread;
      list.replaceChildren();
      for (const t of shown) {
        const row=button("",()=>openChat(t.thread),"ch-item");
        row.dataset.thread=t.thread;
        if (current===t.thread) row.setAttribute("aria-current","true");
        const top=el("span","ch-name",el("strong","",title(t)));
        if (t.created_at) top.append(el("time","",day(t.created_at)===day(data.now)?clock(t.created_at):
          new Date(t.created_at*1000).toLocaleDateString(undefined,{day:"numeric",month:"short"})));
        const preview=el("span","ch-preview");
        if (drafts.has(t.thread)) preview.append(el("b","","Draft · "));
        else if (t.member_id && (mode!=="dm" || t.member_id==="owner")) preview.append(name(t.member_id)+" · ");
        preview.append(drafts.get(t.thread)?.text||t.preview||"Start the conversation");
        const sub=el("span","ch-name",preview);
        if (t.unread && (mode!=="pair"||t.thread!==current))
          sub.append(el("span","ch-count",String(t.unread)));
        row.append(face(t.thread),el("span","ch-snippet",top,sub));
        list.append(row);
        if (row.dataset.thread===prior) row.focus({preventScroll:true});
      }
      if (!matches.length) list.append(el("p","muted",q?"No matches.":mode==="group"?
        "Start a group to talk with several people.":"Member conversations appear here when colleagues exchange messages."));
      if (matches.length>limit) list.append(button("Show more",()=>{limit+=70;drawList();},"ch-link"));
    }
    search.oninput=()=>{limit=70;list.scrollTop=0;drawList();};

    function composer() {
      const group=category(current)==="group";
      const id=direct(current);
      const ready=loaded?.thread===current;
      const readonly=!ready||category(current)==="pair"||(!group&&!active(id))||
        (group&&!loaded.group.members.some(active));
      compose.hidden=readonly;
      failure.textContent=errors.get(current)||"";
      failure.hidden=!failure.textContent;
      const busy=pending.has(current);
      send.disabled=readonly||busy||!input.value.trim();
      send.textContent=busy?"Sending…":"Send";
      const draft=drafts.get(current);
      const changed=group&&draft&&draft.revision!==loaded?.group.revision;
      send.disabled=send.disabled||Boolean(changed);
      note.hidden=!ready;
      if (!ready) return;
      const label=group?loaded.group.title:name(id);
      input.placeholder="Message "+label;
      input.setAttribute("aria-label",input.placeholder);
      if (readonly&&group) note.textContent="Add people in Members to resume this chat.";
      else if (readonly) note.textContent=category(current)==="pair"?
         "You’re viewing their conversation. Select a name above to message them privately.":"This member has left. History is available.";
      else if (changed) note.replaceChildren("The group changed. Check who will see your draft. ",
        button("Review members",()=>picker(true,true),"ch-link"));
      else note.textContent=!data.config.enabled?"Organization stopped · Messages wait until it starts.":
        group?"Everyone in this group can reply on their next turn.": "Private chat · Replies arrive on their next turn.";
    }
    function drawHead(loading="Conversation") {
      const kind=category(current),id=direct(current);
      const back=button("‹ Chats",()=>openChat(""),"ch-link ch-back");
      header.replaceChildren(back);
      if (!loaded) {header.append(el("strong","",loading));return;}
      const group=loaded.group;
      const label=title({thread:current,...group});
      const intro=el("div","ch-who",el("strong","",label));
      if (kind==="dm") {
        const m=people.get(id);
        intro.append(el("span","",m?.working?"Working now":m?.role||"Past member"));
        header.append(face(current,42),intro);
        if (m?.parent_id) {
          const key="pair:"+[id,m.parent_id].sort().join(":");
          header.append(button("With manager",()=>openChat(key),"ch-link ch-line"));
        }
        if (active(id)) header.append(button("Profile",()=>select(id),"ch-link"));
      } else if (kind==="group") {
        const n=group.members.filter(active).length;
        intro.append(el("span","",n+" members",el("small","ch-by"," · Started by "+name(group.creator))));
        header.append(face(current),intro,button("Members",()=>picker(true),"ch-link"));
      } else {
        const second=current.split(":")[2];
        const links=el("div","ch-peers");
        for (const who of [id,second]) links.append(button(name(who),()=>openChat("dm:"+who),"ch-link"));
        header.append(face(current),links);
      }
    }
    function bubble(item) {
      const own=item.member_id==="owner";
      const info=el("div","ch-meta",el("strong","",name(item.member_id)),el("time","",clock(item.created_at)));
      if (item.simulated) info.append("Private simulation");
      if (own && category(current)==="dm") info.append(!active(direct(current))?"Archived":item.unread?"Queued":"Read");
      const content=el("div","ch-bubble",info);
      if (item.inferred) content.append(el("div","ch-caption","Activity after your message"));
      const reply=item.answers?.at(-1)||item.reply_to;
      if (reply) {
        const source=rows.find(m=>m.id===reply);
        if (source) content.append(button(source.body.slice(0,120),()=>{
          const original=timeline.querySelector('[data-event="'+reply+'"]');
          original?.scrollIntoView({block:"nearest"});
          original?.focus({preventScroll:true});
        },"ch-quote"));
      }
      if (item.held || (!own && (item.inferred || category(current)==="pair"))) content.append(el("b","",item.title));
      content.append(el("p","",item.body||"Decision closed"));
      if (item.work_id) content.append(button("Open work #"+item.work_id,()=>openWork(item.work_id),"ch-link"));
      if (item.decision) content.append(button("Review decision",()=>navigate("decisions"),"ch-link"));
      const row=el("div",own?"ch-row ch-mine":"ch-row",content);
      row.dataset.event=item.id;
      row.tabIndex=-1;
      return row;
    }
    function paint({prepend=false,reset=false}={}) {
      const atEnd=timeline.scrollHeight-timeline.clientHeight-timeline.scrollTop<50;
      const height=timeline.scrollHeight, top=timeline.scrollTop;
      const key=JSON.stringify([current,cursor,rows]);
      if (key!==signature) {
        signature=key;
        timeline.replaceChildren();
        if (cursor) timeline.append(button("Earlier messages",previous,"ch-link ch-older"));
        let date="";
        for (const item of rows) {
          const next=day(item.created_at);
          if (next!==date) timeline.append(el("p","ch-date",date=next));
          timeline.append(bubble(item));
        }
        if (!rows.length && loaded) timeline.append(el("p","ch-empty",
          category(current)==="pair"?"No messages between these members yet.":"Start the conversation here."));
        if (prepend) timeline.scrollTop=top+timeline.scrollHeight-height;
        else if (atEnd||reset) timeline.scrollTop=timeline.scrollHeight;
        else timeline.scrollTop=top;
      }
      markSeen();
    }
    function markSeen() {
      const id=rows.at(-1)?.id, thread=current;
      if (!visible||!thread||!id||document.hidden||timeline.scrollHeight-timeline.clientHeight-timeline.scrollTop>48 ||
          seen.get(thread)>=id || !threads.find(t=>t.thread===thread)?.unread) return;
      seen.set(thread,id);
      request("/organization",{action:"chat_seen",thread,through:id,version:data.config.version,
        request_id:crypto.randomUUID()}).then(()=>{
          if (closed) return;
          const t=threads.find(t=>t.thread===thread);
          if (t && t.last<=id) {t.unread=0;drawList();}
      }).catch(()=>{if (seen.get(thread)===id) seen.delete(thread);});
    }
    timeline.addEventListener("scroll",markSeen);
    function get(thread,before) {
      const qs=new URLSearchParams({thread});
      if (before) qs.set("before",before);
      return request("/organization/chat?"+qs);
    }
    async function previous() {
      if (!cursor||older) return;
      older=true;
      const stamp=++serial, id=current;
      try {
        const page=await get(id,cursor);
        if (serial!==stamp||page.thread!==id) return;
        rows=[...page.items,...rows];cursor=page.before;
        paint({prepend:true});
      } catch (_) {
        if (stamp===serial) alert.textContent="Couldn’t load earlier messages. Try again.";
      } finally {if (stamp===serial) older=false;}
    }
    async function update(state) {
      data=state;
      visible=true;
      const id=new URL(location.href).searchParams.get("thread")||"";
      const changed=id!==current;
      if (!changed&&older) return;
      if (changed) {
        dialog.close(); older=false;
        current=id;
        if (id) {mode=category(id); search.value="";limit=70;}
        rows=[]; signature=""; cursor=loaded=null;
        timeline.replaceChildren(el("p","ch-empty","Loading…"));
        input.value=drafts.get(id)?.text||"";
        input.style.height="";
        drawHead();composer();
      }
      root.dataset.open=String(Boolean(id));
      empty.hidden=Boolean(id);
      main.hidden=!id;
      const stamp=++serial;
      try {
        const [index,page]=await Promise.all([request("/organization/chats"),id?get(id):null]);
        if (stamp!==serial || closed || page&&page.thread!==id) return;
        alert.textContent="";
        people=new Map([...index.retired,...data.members].map(person=>[person.id,person]));
        threads=index.items;
        if (page) {
          const first=!loaded;
          const start=page.items[0]?.id;
          // Keep any history the owner loaded if this page overlaps. Never
          // stitch across a gap after resuming a tab that slept for hours.
          if (rows.some(row=>row.id===start)) {
            rows=[...rows.filter(row=>row.id<start),...page.items];
          } else {
            rows=page.items;
            cursor=page.before;
          }
          loaded=page;
          drawHead();composer();
          if (first&&!compose.hidden) resize();
          paint({reset:first});
        }
        drawList();
      } catch (_) {
        if (stamp===serial) alert.textContent="Couldn’t refresh chats. Check the connection or choose another chat.";
      }
    }

    function resize() {
      input.style.height="auto";
      input.style.height=Math.min(input.scrollHeight+2,124)+"px";
    }
    input.oninput=()=>{
      if (input.value) drafts.set(current,{text:input.value,
        revision:drafts.get(current)?.revision??loaded?.group.revision});
      else drafts.delete(current);
      errors.delete(current);
      resize();composer();drawList();
    };
    input.onkeydown=e=>{
      if (e.key!=="Enter"||e.shiftKey||e.isComposing||matchMedia("(pointer:coarse)").matches) return;
      e.preventDefault();
      if (!e.repeat&&!send.disabled) submit();
    };
    async function submit() {
      if (send.disabled||!loaded) return;
      const id=current, draft=drafts.get(id);
      if (!draft) return;
      const payload=category(id)==="dm"?{action:"message",member_id:direct(id)}:
        {action:"group_message",group_id:loaded.group.id,revision:draft.revision};
      pending.add(id);
      errors.delete(id);
      composer();
      try {
        await act({...payload,body:draft.text.trim()});
        if (closed) return;
        if (drafts.get(id)===draft) {
          drafts.delete(id);
          if (current===id) {input.value="";resize();}
        }
        if (visible&&id===current) timeline.scrollTop=timeline.scrollHeight;
      } catch (e) {
        if (!closed) errors.set(id,e.message);
      } finally {
        pending.delete(id);
        if (!closed&&visible) {drawList();composer();}
      }
    }

    function picker(adding,review=false) {
      const target=adding?loaded.group:null;
      const initial=new Set(target?.members||[]);
      const version=data.config.version;
      const roster=data.members;
      const children=new Map(), members=new Set(), teams=new Set();
      for (const p of roster) {
        if (!children.has(p.parent_id)) children.set(p.parent_id,[]);
        children.get(p.parent_id).push(p.id);
      }
      function collect(key,all) {
        if (all.has(key)) return;
        all.add(key);
        for (const child of children.get(key)||[]) collect(child,all);
      }
      const titleNode=el("h2","",adding?target.title:"New group");
      titleNode.id="ch-group-title";
      const close=button("Done",()=>dialog.close(),"ch-link");
      const nameField=field("Group name","text");
      nameField.maxLength=72;
      const filter=field("Find a member or manager");
      const options=el("div","ch-options");
      const status=el("p","ch-error"),summary=el("p","muted");
      const confirm=button(review?"Keep draft":adding?"Add members":"Create group",save,"primary");
      const preview=el("details","ch-preview-list");
      const who=el("summary","");
      const text=el("p","");
      preview.append(who,text);
      const content=el("div","ch-picker",el("div","ch-sidehead",titleNode,close));
      let removing=false;
      const explain=el("p","muted",review?"These members can see new messages.":adding?
        "New members see messages from the moment they join.":"Include team adds everyone currently reporting to that manager, at every level.");
      if (adding&&!review) {
        const tabs=el("div","ch-tabs");
        const pick=remove=>{
          removing=remove;members.clear();teams.clear();filter.value="";
          status.textContent="";options.scrollTop=0;
          tabs.firstChild.setAttribute("aria-pressed",String(!remove));
          tabs.lastChild.setAttribute("aria-pressed",String(remove));
          confirm.textContent=remove?"Remove members":"Add members";
          confirm.className=remove?"stopping":"primary";
          explain.textContent=remove?"Past messages stay here. Removed members stay on the team and stop receiving this chat.":
            "New members see messages from the moment they join.";
          render();
        };
        tabs.append(button("Add",()=>pick(false)),button("Remove",()=>pick(true)));
        tabs.firstChild.setAttribute("aria-pressed","true");
        content.append(tabs);
      }
      if (!adding) content.append(nameField);
      content.append(explain,filter,options,preview,status,el("div","ch-foot",summary,confirm));
      dialog.replaceChildren(content);
      let depth=60;
      function render() {
        const auto=new Set();
        for (const id of teams) collect(id,auto);
        const selected=new Set([...members,...auto]);
        for (const id of selected) if (removing!==initial.has(id)) selected.delete(id);
        const count=selected.size;
        const q=filter.value.trim().toLowerCase();
        const people=roster.filter(m=>(!(review||removing)||initial.has(m.id))&&
          (m.name+" "+m.role+" "+m.region).toLowerCase().includes(q));
        if (adding) people.sort((a,b)=>Number(initial.has(b.id))-Number(initial.has(a.id)));
        const previously=document.activeElement;
        const scroll=options.scrollTop;
        options.replaceChildren();
        function check(m,kind,checked,disabled,label,fn) {
          const box=el("input","");
          box.type="checkbox";box.checked=checked;box.disabled=disabled;
          box.dataset.key=m.id+kind;
          box.setAttribute("aria-label",kind==="team"?"Include team of "+m.name:m.name);
          box.onchange=()=>{fn(box.checked);render();};
          return el("label","ch-check",box,label);
        }
        for (const m of people.slice(0,depth)) {
          const prior=!removing&&initial.has(m.id);
          const member=check(m,"member",prior||selected.has(m.id),prior||auto.has(m.id),
            el("span","",el("strong","",m.name),el("small","",m.role)),on=>{
              if (on) members.add(m.id); else members.delete(m.id);
            });
          const row=el("div","ch-choice",member);
          if (!review&&m.rank!=="staff"&&children.has(m.id))
            row.append(check(m,"team",teams.has(m.id),false,"Include team",on=>{
              if (on) teams.add(m.id); else teams.delete(m.id);
            }));
          options.append(row);
        }
        if (depth<people.length) options.append(button("Show more",()=>{depth+=60;render();},"ch-link"));
        if (!people.length) options.append(el("p","muted","No matching members."));
        if (previously?.dataset.key) [...options.querySelectorAll("input")].find(box=>
          box.dataset.key===previously.dataset.key)?.focus({preventScroll:true});
        options.scrollTop=scroll;
        preview.hidden=!count;
        who.textContent="Preview "+count+" selected";
        text.textContent=[...selected].map(name).join(", ");
        summary.textContent=review?"":adding&&!removing?count+" new":count+" selected";
        confirm.disabled=!review && (adding?!count:count<2||!nameField.value.trim());
      }
      async function save() {
        if (review) {
          const draft=drafts.get(current);
          if (draft) draft.revision=target.revision;
          dialog.close();composer();return;
        }
        const command={version,members:[...members],teams:[...teams],...(adding?
          {action:removing?"remove_group":"add_group",group_id:target.id,revision:target.revision}:
          {action:"create_group",title:nameField.value.trim()})};
        content.inert=true;status.textContent="Saving…";
        try {
          const result=await act(command);
          if (!closed&&dialog.open&&content.isConnected) {
            dialog.close();
            // The save can finish before the chat refresh. Never compose or
            // reopen the picker against the audience we just replaced.
            if (target && loaded?.group?.id===target.id && loaded.group.revision===target.revision) {
              loaded=null;
              older=false;
              drawHead("Updating members…");
              composer();
            }
            openChat("group:"+result.group_id);
          }
        } catch (error) {
          content.inert=false;
          status.textContent=error.message;
        }
      }
      filter.oninput=()=>{depth=60;render();};
      nameField.oninput=render;
      render();
      dialog.showModal();
      (adding?filter:nameField).focus();
    }

    function hide() {
      if (!visible) return;
      visible=false;serial++;older=false;
      dialog.close();
    }
    return {update,hide,destroy(){
      hide();closed=true;drafts.clear();errors.clear();seen.clear();
      input.value="";people.clear();rows=[];threads=[];data=loaded=null;
      root.replaceChildren();
    }};
  }
  window.StudioChat={mount};
})();
