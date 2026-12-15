"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const node = (tag, text, cls) => {
    const item = document.createElement(tag);
    if (cls) item.className = cls;
    if (text != null) item.textContent = text;
    return item;
  };
  const press = (label, fn, cls) => {
    const item = node("button",label,cls);
    item.type = "button";
    item.onclick = fn;
    return item;
  };
  const time = stamp => new Date(stamp * 1000).toLocaleString(undefined, {
    month:"short",day:"numeric",hour:"numeric",minute:"2-digit"
  });
  const tabs = [...document.querySelectorAll("[data-view]")];
  const query = new URLSearchParams(location.search);
  let selected = query.get("member") || "coordinator";
  let view = tabs.some(t=>t.dataset.view===query.get("view")) ? query.get("view") : "team";
  let rooms = {}, data, members = new Map(), locked = true, sending = false, planVersion;
  let epoch = 0, seq = 0, logSeq = 0, pollTimer, feedbackTimer, logLast = 0, logFirst = 0;
  const retries = new Map();
  const decisionRows=new WeakMap(), answered=new Set();
  let delegationChange, historyKey;
  const client = ownerBrowserSession({ready,clear,message:notice});
  const request = (path, data, options) => client.request(path, data, undefined, options);

  function notice(text, temporary=false) {
    clearTimeout(feedbackTimer);
    $("notice").textContent = text;
    $("notice").hidden = !text;
    if (temporary) feedbackTimer = setTimeout(()=>notice(""),4500);
  }
  function clear() {
    locked = true; epoch++; seq++; logSeq++;
    clearTimeout(pollTimer);
    for (const room of Object.values(rooms)) room.destroy();
    rooms = {}; data = null; members.clear(); retries.clear();
    answered.clear();
    resetDelegation();
    $("chat-badge").hidden = true;
    $("chat-badge").textContent = "";
    selected = "coordinator"; sending = false; logLast = logFirst = 0;
    $("settings").close(); $("plan").reset();
    $("inside").hidden = $("lock-owner").hidden = true;
    for (const key of ["goal","find","budget","reserve"]) $(key).value="";
    for (const key of ["log","questions","matches","metrics","badge","headline","takeaway","charter","purpose",
                       "point-count","mail-count","mail-progress","mail-existing","mail-policy","channel-totals","channel-note",
                       "outreach-guide","platforms","fieldwork","service-scope","service-totals","service-state",
                       "earning","uses","review-funding",
                       "running","issue","line","crumbs","responses","capacity","plan-status","show-detail"]) $(key).replaceChildren();
    closeSearch(true);
    notice("");
  }
  async function ready() {
    locked = false;
    selected = new URLSearchParams(location.search).get("member") || "coordinator";
    $("inside").hidden = $("lock-owner").hidden = false;
    const message = id => openChat("dm:"+id);
    if (window.StudioChat) rooms.chat = StudioChat.mount($("chats"), {request,act,select,openWork,openChat,navigate});
    if (window.AsterDesk) rooms.studio = AsterDesk.mount($("studio-overview"), {request,act,select,openWork,navigate,message});
    if (window.StudioRoom) rooms.room = StudioRoom.mount($("room"),{request,act,select,onSpeaker});
    rooms.tree = StudioTree.mount($("tree"), id=>select(id,false));
    rooms.info = StudioInspector.mount($("profile"), {request,act,select,memory,openWork,message});
    rooms.memory = StudioMemory.mount($("library"), {request,act,select});
    rooms.work = StudioWork.mount($("gallery"), {request,act,select});
    if (window.StudioProjects) rooms.projects = StudioProjects.mount($("projects"), {request,act,select,openWork});
    await refresh();
  }
  function schedule() {
    clearTimeout(pollTimer);
    if (!locked && !document.hidden) pollTimer = setTimeout(refresh, view==="room" ? 1800 :
      view==="chat" ? 3500 : data?.config.enabled ? 5000 : 15000);
  }
  async function refresh(foreground=false) {
    if (locked) return;
    const serial = ++seq;
    try {
      const next = await request("/organization");
      if (locked || serial !== seq) return;
      data = next; members = new Map(data.members.map(person=>[person.id,person]));
      if ($("notice").dataset.offline) {
        delete $("notice").dataset.offline;
        notice("");
      }
      if (!members.has(selected)) {
        selected = "coordinator";
        const locationNow = new URL(location.href);
        locationNow.searchParams.delete("member");
        history.replaceState(null, "", locationNow);
        notice("That member is no longer on the active team. Showing the coordinator.",true);
      }
      draw({foreground});
      // Coverage can change independently of the owner's unsaved priority.
      if ($("settings").open && data.markets) coverage(data.markets.coverage);
      const url = new URL(location.href);
      const direction=url.searchParams.get("direction");
      const panel=direction==="charter" ? $("principles") :
        direction==="regions" && data.markets ? $("markets") : null;
      if (direction==="1" || panel) {
        url.searchParams.delete("direction");
        history.replaceState(null,"",url);
        plan(false);
        if (panel) {
          panel.open=true;
          panel.querySelector("summary").focus({preventScroll:true});
          panel.scrollIntoView({block:"start"});
        }
      }
    } catch (error) {
      if (serial !== seq || locked) return;
      $("notice").dataset.offline="true";
      notice("Couldn’t refresh Studio. The last view may be stale. Retrying…");
      $("running").textContent = "Connection interrupted";
      $("running").classList.remove("on");
      if (data && view==="team") rooms.tree.update(data.members,selected,data.now,{enabled:false});
      if (data && view==="decisions") decisions();
      $("run").disabled = !data?.config.enabled;
    } finally {
      if (serial===seq) schedule();
    }
  }
  async function act(payload, options) {
    if (!data || locked || sending) throw Error("Wait for the current request to finish.");
    // Never reuse a control receipt across a new Start/Stop generation.
    const control = ["stop","start","configure"].includes(payload.action);
    const signature = JSON.stringify(control ? [data.config.epoch,payload] : payload);
    const command = retries.get(signature) || {version:data.config.version,...payload,request_id:crypto.randomUUID()};
    retries.set(signature,command);
    const active = epoch;
    sending = true;
    $("run").disabled = $("save").disabled = $("go").disabled = true;
    try {
      options?.onRequestId?.(command.request_id, () => {
        if (retries.get(signature)===command) retries.delete(signature);
      });
      const result = await client.request("/organization", command, undefined, options);
      if (active !== epoch) throw new DOMException("Owner access ended","AbortError");
      retries.delete(signature);
      if (payload.action==="retire" && selected===payload.member_id) {
        selected=result.member_id;
        const url = new URL(location.href);
        if (selected==="coordinator") url.searchParams.delete("member"); else url.searchParams.set("member",selected);
        history.replaceState(null,"",url);
      }
      await refresh();
      return result;
    } catch (error) {
      if (active !== epoch) throw error;
      if (error.status) retries.delete(signature);
      const recovered = () => {
        if (active !== epoch || error.status || payload.action !== "ask") return;
        const id = options?.confirmed?.();
        if (id) {
          retries.delete(signature);
          return {ok:true, item_id:id, recovered:true};
        }
      };
      // A pending item with this request ID is a durable receipt. Release
      // Cancel immediately even if the POST connection never closes.
      const found = recovered();
      if (found) return found;
      await refresh();
      const afterRefresh = recovered();
      if (afterRefresh) return afterRefresh;
      if (!error.status) throw Error("The response was interrupted. Repeat the same request to check its receipt.");
      throw error;
    } finally {
      if (active===epoch) {
        sending=false;
        $("run").disabled = $("save").disabled = $("go").disabled = false;
      }
    }
  }

  function openChat(thread) {
    navigate("chat",true,thread);
    if (matchMedia("(max-width:820px)").matches)
      document.querySelector(".sections").scrollIntoView({block:"start"});
    else $("chats").scrollIntoView({block:"nearest"});
  }
  function navigate(next, push=true, thread) {
    closeSearch(true);
    view = next;
    const url = new URL(location.href);
    if (next!=="chat" || thread==="") url.searchParams.delete("thread");
    else if (thread) url.searchParams.set("thread",thread);
    if (next==="chat") url.hash="";
    if (view==="team") url.searchParams.delete("view"); else url.searchParams.set("view",view);
    if (selected==="coordinator") url.searchParams.delete("member"); else url.searchParams.set("member",selected);
    if (url.href!==location.href) {
      if (push) history.pushState(null,"",url);
      else history.replaceState(null,"",url);
    }
    if (data) draw({switched:true});
  }
  function select(id, show=true) {
    if (!members.has(id)) { notice("This person is no longer active.",true); return; }
    selected = id;
    navigate("team");
    if (show) {
      const dest = matchMedia("(max-width:960px)").matches ? $("profile") : $("tree");
      dest.scrollIntoView({block:"nearest"});
    }
  }
  function onSpeaker(id) {
    if (view!=="room" || !members.has(id) || selected===id) return;
    selected=id;
    // A reload returns to this speaker without retaining any draft in the URL.
    const url=new URL(location.href);
    if (id==="coordinator") url.searchParams.delete("member"); else url.searchParams.set("member",id);
    history.replaceState(null,"",url);
  }
  function memory(id) {
    selected = id; navigate("memory"); rooms.memory.focusMember(id);
    $("library").scrollIntoView({block:"start"});
  }
  function openWork(id) {
    navigate("work"); rooms.work.open(id);
    $("gallery").scrollIntoView({block:"start"});
  }
  function summary() {
    const {config,active,usage,metrics,coordinator} = data;
    const ready = config.enabled;
    $("line").textContent = data.members.length.toLocaleString()+" digital members · 4 sectors";
    const label = ready ? "Stop" : "Start";
    if ($("run").textContent!==label) {
      // A held key must never change a Stop into a Start when another tab acts.
      const button = press(label,ready ? stop : ()=>plan(true),ready ? "stopping":"primary");
      button.id="run"; $("run").replaceWith(button);
    }
    $("run").onclick = ready ? stop : ()=>plan(true);
    const stale=Boolean($("notice").dataset.offline);
    $("run").disabled = sending || (stale && !ready);
    $("running").classList.toggle("on",ready && !stale);
    let message = "Stopped. Your teams keep their work and memories.";
    const turns=data.active_turns || (active ? [active] : []);
    const voice=turns.find(t=>t.lane==="voice");
    const jobs=turns.filter(t=>t.lane!=="voice");
    const name=turn=>members.get(turn.member_id)?.name || "A team member";
    if (ready) {
      if (jobs.length>1) {
        const running=jobs.filter(t=>t.status==="working").length;
        message=[running && running+" working",jobs.length-running && (jobs.length-running)+" preparing"].filter(Boolean).join(" · ");
      } else if (jobs.length) {
        message = name(jobs[0]) + (jobs[0].status==="working" ? " is working" : " is preparing a turn");
      } else if (voice) message="Running";
      else if (data.next_at > data.now+10) message = "Running · next check "+time(data.next_at);
      else message = "Running · choosing the next member";
    } else if (view==="room") {
      message = "Background work is stopped. You can still talk privately or open a team room.";
    } else if (view==="studio") {
      message = "Organization stopped. Studio desks keep their own schedules.";
    } else if (!config.started_at) message = "Ready when you are. Start to give your coordinator the first turn.";
    if (voice) message=(ready ? message : "Background work stopped")+" · "+name(voice)+
      (voice.status==="working" ? " is answering in standup" : " is preparing a standup reply");
    if (data.finishing) message += " Waiting for a previous call to finish. Its decisions won’t be applied.";
    $("running").textContent = stale ? "Connection interrupted" : message;
    $("issue").hidden = !config.issue && data.provider==="codex";
    $("issue").textContent = data.provider!=="codex" ? "This Studio is set to the API provider. Select Codex to run the organization." :
      (!ready && config.failures>=3 ? "Stopped after three failed turns. " : "") + config.issue;
    $("capacity").textContent = "Codex · "+usage.calls+(config.budget?" of "+config.budget:"")+" calls in 24 hours · "+
      (usage.input_tokens+usage.output_tokens).toLocaleString()+" recorded tokens";
    $("badge").textContent=metrics.decisions; $("badge").hidden=!metrics.decisions;
    $("brief").hidden = !(coordinator && selected==="coordinator");
    if (coordinator) { $("headline").textContent=coordinator.title; $("takeaway").textContent=coordinator.body; }
  }
  function team() {
    if (!$("matches").hidden) search();
    const args = [data.members,selected,data.now];
    rooms.tree.update(...args,$("notice").dataset.offline ? {enabled:false} :
      {enabled:data.config.enabled,active_turns:data.active_turns});
    rooms.info.update(...args);
    rooms.projects?.update(...args);
    $("show-detail").textContent = "View "+members.get(selected).name+" ↓";
    const parents = [];
    for (let p=members.get(selected); p && p.id!=="coordinator" && parents.length<20; p=members.get(p.parent_id))
      parents.unshift(press(p.name,()=>select(p.id,false),"jump"));
    $("crumbs").replaceChildren(...parents);
  }
  function draw({switched=false,foreground=false}={}) {
    summary();
    for (const tab of tabs) tab.setAttribute("aria-pressed",tab.dataset.view===view);
    for (const panel of document.querySelectorAll("[data-section]")) panel.hidden=panel.dataset.section!==view;
    $("chat-badge").hidden = !data.chat_unread;
    $("chat-badge").textContent = data.chat_unread ? String(data.chat_unread) : "";
    if (view==="chat") rooms.chat?.update(data);
    else rooms.chat?.hide();
    if (view==="room") rooms.room?.update(data,selected);
    else rooms.room?.hide();
    if (view==="studio") rooms.studio?.update(data);
    else rooms.studio?.hide();
    if (view==="team") team();
    else if (view==="memory") rooms.memory.update(data.members,selected,data.now,switched || foreground);
    else if (view==="work") rooms.work.update(data.members,selected,data.now);
    else if (view==="activity") {
      const stats = {active:"Contributors",work:"Work items",handoffs:"Handoffs",checkins:"Check-ins",hires:"Hires",exits:"Departures"};
      $("metrics").replaceChildren(...Object.keys(stats).map(k=>{
        const row=node("div"); row.append(node("dt",stats[k]),node("dd",data.metrics[k]));return row;
      }));
      const entries = data.readers?.items || [];
      $("encounters").hidden=!entries.length;
      $("responses").replaceChildren(...entries.map(item=>{
        const block=node("details","", "log-item");
        block.append(node("summary",item.name+" · "+item.outcome.replace("_"," ")),
          node("p",item.why),node("p",item.question),node("p",item.changed));
        return block;
      }));
      if (switched || !logFirst || (data.activity[0]?.id>logFirst && !logLast && !$("log").querySelector("[open]"))) loadLog();
    } else if (view==="decisions") decisions();
  }
  // Typing stays local. Profile matching is a separate, explicit submission.
  const find=$("find"), matches=$("matches"), finder=find.closest(".finder");
  const descriptions=press("By description",discover,"describe");
  const names=press("←",()=>{ closeSearch(); find.focus(); search(true); },"find-names");
  names.title="Back to name search";
  names.setAttribute("aria-label",names.title);
  finder.setAttribute("role","search");
  matches.setAttribute("role","group");
  matches.setAttribute("aria-label","Team matches");
  descriptions.setAttribute("aria-controls","matches");
  find.setAttribute("aria-controls","matches");
  find.enterKeyHint="search";
  find.before(names); find.after(descriptions);
  const normalized=new WeakMap();
  let discovery=null, exact=null, shown="";
  const tooLong = query => query.length>480 || (query.length>240 && [...query].length>240);
  const literal = s => (s||"").normalize("NFC").trim().replace(/\s+/g," ");
  const fold = s => s.replace(/[’‘‛ʼʻ＇]/g,"'").replace(/\p{Pd}/gu,"-").normalize("NFKD").replace(/\p{M}/gu,"").toLowerCase();

  function searchMode() {
    names.hidden=!discovery;
    find.placeholder=discovery ? "Describe a colleague" : "Name, role or region";
    find.setAttribute("aria-label",discovery ? "Describe skills, interests or personality" : "Find a member, role or region");
    descriptions.textContent=discovery ? "Search" : "By description";
    descriptions.title=discovery ? "Search team profiles" : "Find people by skills, interests or personality";
    descriptions.setAttribute("aria-disabled",String(!!discovery?.busy));
    descriptions.setAttribute("aria-expanded",String(!!discovery));
  }
  function closeSearch(clear=false) {
    discovery=exact=null; shown="";
    if (clear) find.value="";
    matches.hidden=true; matches.replaceChildren();
    searchMode();
  }
  function directMatches(query, typed) {
    const raw=literal(query), lower=raw.toLowerCase(), term=fold(raw);
    const order=[[],[],[],[],[],[]];
    if (term) for (const p of members.values()) {
      let text=normalized.get(p);
      if (!text) {
        const name=literal(p.name);
        text={name,lower:name.toLowerCase(),folded:fold(name),details:fold([p.role,p.region,p.sector].join("\n"))};
        normalized.set(p,text);
      }
      const key = text.name===raw ? 0 : text.lower===lower ? 1 : text.folded===term ? 2 :
        text.folded.startsWith(term) ? 3 : text.folded.includes(term) ? 4 : text.details.includes(term) ? 5 : -1;
      if (key>=0 && order[key].length<12) order[key].push(p);
    }
    // Only a unique full name can be opened directly. A refresh cannot enable
    // Enter for a different person, even if someone inherited the same name.
    const full=order.slice(0,3).find(bucket=>bucket.length);
    const id=full?.length===1 ? full[0].id : null;
    if (typed) exact=id;
    else if (exact!==id) exact=null;
    return order.flat().slice(0,12).map(person=>({person}));
  }

  async function discover() {
    if (locked || view!=="team" || discovery?.busy) return;
    const query=find.value.trim(), cycle=epoch;
    const current=discovery={};
    if (!query || tooLong(query)) {
      find.focus(); search();
      return;
    }
    current.busy=true;
    search();
    if (matchMedia("(pointer:coarse)").matches) find.blur();
    try {
      const result=await request("/organization/people?"+new URLSearchParams({q:query}));
      if (!Array.isArray(result.items)) throw Error();
      current.items=result.items.slice(0,6);
      current.search=result.search;
    } catch {
      current.error=true;
    }
    if (locked || epoch!==cycle || view!=="team" || discovery!==current ||
        find.value.trim()!==query || matches.hidden) return;
    current.busy=false;
    search();
  }

  function search(typed=false) {
    const query=find.value.trim();
    if (locked || view!=="team" || (!query && !discovery)) { closeSearch(); return; }
    let rows=[], hint="";
    if (tooLong(query)) {
      exact=null;
      hint="Use 240 characters or fewer.";
    } else if (discovery) {
      exact=null;
      if (discovery.busy) hint="Searching team profiles…";
      else if (discovery.error) hint="Couldn’t search profiles. Try again or return to name search.";
      else if (!discovery.items) hint="Describe skills, interests or personality. Try “a patient engineer who enjoys teaching.”";
      else {
        const seen=new Set();
        for (const item of discovery.items) {
          const person=members.get(item?.id);
          if (!person || seen.has(person.id)) continue;
          seen.add(person.id);
          rows.push({person,reason:typeof item.reason==="string" ? item.reason : ""});
        }
        const meta=discovery.search;
        hint=rows.length ? (meta?.used ? "Similar profiles" : "Profile matches") : "No matching profiles. Try a different description.";
        if (meta?.mode==="building" && meta.total)
          hint=(rows.length ? hint+" · " : "No matches yet. ")+meta.indexed+" of "+meta.total+" profiles indexed";
      }
    } else {
      rows=directMatches(query,typed);
      if (!rows.length) hint="No matching members. Try searching by description.";
      else if (!exact) hint="Choose a member";
    }

    const signature=JSON.stringify([query,!!discovery,hint,
      rows.map(({person:p,reason})=>[p.id,p.name,p.role,p.region,reason])]);
    if (shown===signature && !matches.hidden) return;
    shown=signature;
    const focused=matches.contains(document.activeElement) && document.activeElement.dataset.person;
    const results=rows.map(({person,reason})=>{
      const button=press(person.name,()=>{
        if (locked || view!=="team" || matches.hidden || !matches.contains(button) ||
            query!==find.value.trim() || members.get(person.id)?.name!==person.name) return;
        if (matchMedia("(pointer:coarse)").matches) find.blur();
        select(person.id);
      });
      button.dataset.person=person.id;
      button.append(node("small",[person.role,person.region].filter(Boolean).join(" · ")));
      if (reason) button.append(node("span",reason,"find-reason"));
      return button;
    });
    const status=node("p",hint);
    status.setAttribute("role","status");
    matches.replaceChildren(...(hint ? [status,...results] : results));
    matches.hidden=false;
    searchMode();
    if (focused) (results.find(btn=>btn.dataset.person===focused)||find).focus({preventScroll:true});
    else matches.scrollTop=0;
  }
  function resetDelegation() {
    delegationChange=historyKey=null;
    if (!$("delegation")) return;
    $("delegation").hidden=true;
    $("decision-scope").hidden=false;
    $("decision-history").open=false;
    for (const id of ["delegation-control","delegation-count","decision-records","delegation-feedback"])
      $(id).replaceChildren();
  }
  function delegation() {
    if (!$("delegation")) return;
    const policy=data.delegation;
    if (typeof policy?.enabled!=="boolean") { resetDelegation(); return; }
    $("delegation").hidden=false;
    $("decision-scope").hidden=true;
    const {enabled,waiting}=policy, version=data.config.version;
    const status=$("delegation-feedback");
    if (delegationChange?.waiting && (delegationChange.enabled===enabled || delegationChange.version!==version)) {
      status.textContent=delegationChange.enabled===enabled?"":"The setting changed again. Review the current choice.";
      delegationChange=null;
    }
    const key=version+"-"+enabled;
    let control=$("delegate");
    if (control?.dataset.key!==key) {
      // Replace the switch so releasing a held key cannot reverse another owner's choice.
      control=press("Let Aster handle routine questions",async e=>{
        if (!e.isTrusted || locked || sending || delegationChange || view!=="decisions" ||
            control.disabled || !control.isConnected || version!==data.config.version ||
            enabled!==data.delegation?.enabled) return;
        control.disabled=true;
        const pending=delegationChange={enabled:!enabled,version};
        status.textContent="Saving…";
        try {
          // Include the reviewed version in the retry key, including after an off/on cycle.
          await act({action:"delegate_decisions",enabled:!enabled,version});
          if (delegationChange!==pending) return;
          pending.waiting=true;
          status.textContent="Waiting for the latest settings…";
        } catch (error) {
          if (delegationChange!==pending) return;
          delegationChange=null;
          status.textContent=data.delegation?.enabled===!enabled ? "" : error.message;
        }
        if (!locked) delegation();
      });
      control.id="delegate";
      control.dataset.key=key;
      control.setAttribute("role","switch");
      control.setAttribute("aria-checked",String(enabled));
      control.setAttribute("aria-describedby","delegation-policy");
      control.onkeydown=e=>{ if (e.repeat && (e.key==="Enter" || e.key===" ")) e.preventDefault(); };
      $("delegation-control").replaceChildren(control);
    }
    control.disabled=!!delegationChange || !!$("notice").dataset.offline || !Number.isSafeInteger(version);
    $("delegation-count").textContent=enabled ?
      "On · "+waiting+" with Aster"+(data.config.enabled?"":" · Paused") : "Off";
    const records=(policy.history || []).slice(0,6);
    $("decision-history").hidden=!records.length;
    const names=records.map(r=>members.get(r.member_id)?.name || "Team member");
    const signature=JSON.stringify([records,names]);
    if (signature===historyKey) return;
    historyKey=signature;
    $("decision-records").replaceChildren(...records.map((r,i)=>{
      const entry=node("article");
      entry.append(node("div",(r.action==="resolve"?"Answered":"Escalated")+" · "+names[i]+" · "+time(r.created_at),"log-caption"),
        node("strong",r.title),node("p",r.body));
      return entry;
    }));
  }
  function logEntry(entry, decision=false) {
    const row=node("details",null,"log-item");
    const name=(entry.simulated?"Simulation · ":"")+entry.name+(entry.peer_name?" → "+entry.peer_name:"");
    const title=node("summary",entry.kind==="interruption" ? name+" · "+entry.title : entry.title);
    row.append(node("div",name+" · "+time(entry.created_at),"log-caption"),title,node("p",entry.body));
    const buttons=node("div",null,"log-buttons");
    if (members.has(entry.member_id)) buttons.append(press("View "+entry.name,()=>select(entry.member_id)));
    if (entry.work_id) buttons.append(press("Open work",()=>openWork(entry.work_id)));
    if (buttons.children.length) row.append(buttons);
    if (decision) {
      row.open=true;
      const owner=node("span",null,"decision-owner"), reason=node("p",null,"decision-reason");
      title.append(owner);
      title.after(reason);
      const form=node("form"), reply=node("textarea");
      form.onsubmit=e=>e.preventDefault();
      reply.placeholder="Give a decision or ask for a revision";
      reply.maxLength=1200;reply.setAttribute("aria-label","Reply to "+entry.name);
      const send=press("Send decision",e=>submit(e,"reply"),"primary");
      const ask=press("Ask Aster",e=>submit(e,"delegate"));
      ask.title=entry.kind==="owner"?"Get Aster’s recommendation. You keep the approval decision.":
        "Send the question and attached work to Aster. Your draft stays here.";
      const dismiss=press("Dismiss",e=>submit(e,"dismiss"));
      const discard=press("Discard draft",e=>{
        if (e.isTrusted && !discard.hidden && !busy) {row.remove(); decisions();}
      });
      const feedback=node("p","","muted"), draft=node("p","","draft-status");
      draft.role=feedback.role="status";
      let busy=false, awaiting;
      const matches=item=>item && ["id","member_id","title","body","created_at"].every(k=>entry[k]===item[k]);
      const eligible=item=>data.delegation?.enabled===true && members.has(entry.member_id) && item.can_delegate===true &&
        !item.with_aster && !item.escalation;
      const latest=()=>data.decisions.find(item=>item.id===entry.id);
      async function submit(event,choice) {
        if (!event.isTrusted || locked || busy || sending || view!=="decisions" ||
            !row.isConnected || $("notice").dataset.offline) return;
        const item=latest(), delegate=choice==="delegate";
        if (!matches(item) || answered.has(entry.id) || (delegate && (!eligible(item) || awaiting!=null))) return;
        if (choice==="reply" && (!members.has(entry.member_id) || !reply.value.trim())) return reply.focus();
        const version=data.config.version;
        const command=delegate?{action:"delegate_decision",event_id:entry.id}:
          {action:"resolve",event_id:entry.id,body:choice==="reply"?reply.value.trim():""};
        const active=epoch;
        busy=true;
        feedback.textContent="";
        update(item);
        try {
          const result=await act({...command,version});
          if (active!==epoch) return;
          if (result?.event_id!==entry.id) feedback.textContent="Couldn’t confirm this decision. Check the latest queue.";
          else if (delegate) awaiting=version;
          else {
            answered.add(entry.id);
            row.remove();
          }
        } catch(error) {
          if (active===epoch && !(delegate && latest()?.with_aster)) feedback.textContent=error.message;
        } finally {
          busy=false;
          if (active===epoch && view==="decisions") decisions();
        }
      }
      function update(item) {
        const live=!!matches(item), member=members.has(entry.member_id);
        if (!live && !reply.value) { row.remove(); return false; }
        const queued=live && item.with_aster===true;
        owner.textContent=queued?"With Aster":live && item.escalation?"For you":"";
        owner.classList.toggle("with-aster",queued);
        reason.textContent=live && item.escalation ? "Aster’s recommendation · "+item.escalation : "";
        reason.hidden=!reason.textContent;
        if (awaiting!=null && (!live || !eligible(item) || data.config.version!==awaiting)) awaiting=null;
        const hint=!live?"This question is no longer in this view. Copy your draft or discard it here.":
          !member?"This member has left. Their question is preserved in Activity.":
          awaiting!=null?"Waiting for Aster’s queue to refresh.":"";
        if (draft.textContent!==hint) draft.textContent=hint;
        draft.hidden=!draft.textContent;
        reply.readOnly=!live || !member;
        reply.hidden=!member && !reply.value;
        reply.disabled=busy;
        send.hidden=reply.readOnly;
        dismiss.hidden=!live;
        ask.hidden=!live || !eligible(item);
        discard.hidden=live;
        send.disabled=dismiss.disabled=busy || !live || !!$("notice").dataset.offline;
        ask.disabled=dismiss.disabled || awaiting!=null;
        discard.disabled=busy;
        return live;
      }
      form.append(draft,reply,send,ask,dismiss,discard,feedback);
      row.append(form);
      decisionRows.set(row,update);
      update(entry);
    }
    return row;
  }
  function decisions() {
    delegation();
    const box=$("questions"), live=new Map(data.decisions.filter(r=>!answered.has(r.id)).map(r=>[String(r.id),r]));
    for (const old of [...box.children]) {
      const update=decisionRows.get(old);
      if (!update) old.remove();
      else if (update(live.get(old.dataset.key))) live.delete(old.dataset.key);
    }
    for (const item of live.values()) {
      const row=logEntry(item,true);
      row.dataset.key=item.id;box.append(row);
    }
    if (!box.children.length) box.append(node("p","Nothing needs your decision.","muted"));
  }
  async function loadLog(older=false) {
    const serial=++logSeq;
    const params = new URLSearchParams({kind:$("filter").value});
    if (older) params.set("before",logLast);
    try {
      const {items} = await request("/organization/events?"+params);
      if (locked || serial!==logSeq) return;
      if (!older) { $("log").replaceChildren(); logFirst=items[0]?.id||0; }
      if (!older && !items.length) $("log").append(node("p","No matching activity yet.","muted"));
      $("log").append(...items.map(item=>logEntry(item)));
      logLast=items.length===50?items.at(-1).id:0;
      $("older").hidden=!logLast;
    } catch (error) { if (!locked) notice("Couldn’t refresh the activity log. Please retry."); }
  }
  function connectionCounts(id, counts, suffix="") {
    $(id).replaceChildren(...[["email","Email"],["x","X"],["reddit","Reddit"]].map(([key,label])=>{
      const group=node("div");
      group.append(node("dt",label),node("dd",counts[key]+suffix));
      return group;
    }));
  }
  function coverage({email,marketing,services}) {
    $("mail-count").textContent=email.linked+" of "+email.total+" inboxes linked";
    const counts=[
      [email.choosing,"yet to choose a personal provider"],[email.proposed,"awaiting connection"],
      [email.needs_manager,"asking for help"],[email.unassigned,"awaiting assignment"],
      [email.deferred,"deferred"],[email.attention,"linked with an issue"]
    ];
    const gaps=counts.filter(([n])=>n>0).map(([n,label])=>n+" "+label);
    const work=email.linked-email.personal;
    $("mail-existing").hidden=!work;
    $("mail-existing").textContent=work ? work+(work===1?" project address stays":" project addresses stay")+
      " connected for existing invitations. Personal choices are tracked separately." : "";
    $("mail-progress").textContent=gaps.join(" · ") || (email.total?"Every active member has a linked inbox.":"No active members.");
    connectionCounts("channel-totals",marketing," of "+marketing.total);
    $("channel-note").textContent=(marketing.attention?marketing.attention+(marketing.attention===1?" linked account needs attention. ":" linked accounts need attention. "):"")+
      "X and Reddit links read public notifications. Publishing requires separate approval.";
    if (!services) {
      $("service-totals").replaceChildren();
      $("service-state").textContent="All-team connection counts are unavailable.";
      return;
    }
    connectionCounts("service-totals",services);
    const issues=services.attention;
    const activity=data.config.enabled ? "Automatic inbox checks are enabled." :
      "Automatic inbox checks are off. A manual check still contacts the provider.";
    $("service-state").textContent=(issues ? issues+(issues===1?" link needs attention. ":" links need attention. "):"")+activity;
  }
  function guidance() {
    $("purpose").textContent=data.purpose;
    const hasBonus=data.charter.length===11;
    $("point-count").textContent=hasBonus?"10 rules + bonus":data.charter.length+" rules";
    $("charter").replaceChildren(...data.charter.map((line,i)=>{
      const li=node("li",line);
      if (hasBonus && i===10) {
        li.className="bonus";
        li.prepend(node("strong","Bonus "));
      }
      return li;
    }));
    const funding=data.funding;
    $("funding").hidden=!funding;
    if (funding) {
      $("earning").replaceChildren(...funding.earning.map(line=>node("p",line)));
      const roles={...funding.uses,managers:funding.managers};
      $("uses").replaceChildren(...Object.entries(roles).flatMap(([role,use])=>[
        node("dt",role[0].toUpperCase()+role.slice(1)),node("dd",use)
      ]));
      $("review-funding").textContent=funding.review;
    }
    const guide=data.markets;
    $("markets").hidden=$("channels").hidden=!guide;
    if (!guide) return;
    coverage(guide.coverage);
    $("mail-policy").textContent=guide.email_policy;
    $("service-scope").textContent=guide.service_scope||"";
    $("outreach-guide").replaceChildren(...guide.outreach.map(line=>node("p",line)));
    $("fieldwork").replaceChildren(...guide.fieldwork.map(line=>node("p",line)));
    $("platforms").replaceChildren(...guide.platforms.flatMap(([heading,services])=>[node("dt",heading),node("dd",services)]));
  }
  function plan(starting) {
    if (!data || $("settings").open) return;
    const {config} = data;
    planVersion=config.version;
    for (const name of ["goal","budget","reserve","staffing","testnet"]) {
      const el=$(name);
      if (el.type==="checkbox") el.checked=config[name]; else el.value=config[name]||"";
      el.disabled=config.enabled;
    }
    for (const section of $("plan").querySelectorAll("details")) section.open=false;
    guidance();
    $("go").hidden=!starting;
    $("save").classList.toggle("primary",!starting);
    $("dialog-title").textContent=starting?"Start organization":"Direction";
    $("plan-status").hidden=true;$("confirm-row").hidden=config.enabled;
    $("terms").textContent=config.enabled?"Stop the organization before changing these settings. You can give new instructions through a member’s Message button.":
      starting ? "Runs while Studio is online, including after restart, until you stop it. Work stays in Studio for review." :
      "Saving leaves the organization stopped. Use Start separately when you’re ready.";
    $("settings").showModal();
    $("settings").scrollTop=0;
  }
  async function configure(action) {
    if (!$("settings").open || !data || data.config.enabled || (action==="start" && $("go").hidden)) return;
    $("reserve").max=String(Math.max(0,Number($("budget").value)));
    if (!$("budget").validity.valid || !$("reserve").validity.valid) $("budget").closest("details").open=true;
    if (!$("plan").reportValidity()) return;
    try {
      await act({action,version:planVersion,goal:$("goal").value.trim(),
        budget:Number($("budget").value),reserve:Number($("reserve").value),
        staffing:$("staffing").checked,testnet:$("testnet").checked});
      $("settings").close();
      if (action==="configure") notice("Direction saved. The organization remains stopped.",true);
    } catch (error) {
      $("plan-status").hidden=false;$("plan-status").textContent=error.message;
    }
  }
  async function stop() {
    if (!data?.config.enabled) return;
    try { await act({action:"stop"}); }
    catch (error) { if (!locked) notice("Stop could not be confirmed. "+error.message); }
  }
  // Only the explicit Start confirmation can authorize a running organization.
  $("plan").onsubmit=e=>e.preventDefault();
  $("go").onclick=()=>configure("start");
  $("save").onclick=()=>configure("configure");
  $("close").onclick=()=>$("settings").close();
  $("direction").onclick=()=>plan(false);
  $("home").onclick=()=>select("coordinator",false);
  $("refresh").onclick=async()=>{await refresh(true); if (view==="activity") loadLog();};
  find.oninput=()=>{
    if (discovery) discovery=find.value.trim() ? {} : null;
    search(true);
  };
  find.onfocus=()=>search(matches.hidden);
  finder.addEventListener("keydown",event=>{
    if (event.isComposing || event.altKey || event.metaKey || event.ctrlKey) return;
    const {key,target}=event;
    if (key==="Escape" && !matches.hidden) {
      event.preventDefault(); find.focus(); closeSearch();
    } else if (key==="ArrowDown" || key==="ArrowUp") {
      if (matches.hidden) search(true);
      const buttons=[...matches.querySelectorAll("[data-person]")];
      const i=buttons.indexOf(target);
      event.preventDefault();
      if (key==="ArrowDown") buttons[i+1]?.focus();
      else if (i<0) buttons.at(-1)?.focus();
      else (buttons[i-1]||find).focus();
    } else if (key==="Enter" && target===find) {
      event.preventDefault();
      if (event.repeat || matches.hidden) return;
      if (discovery) {
        if (!discovery.items) discover();
      } else if (exact) {
        const first=matches.querySelector("[data-person]");
        if (first?.dataset.person===exact) first.click();
      }
    }
  });
  const outsideSearch=e=>{ if (!matches.hidden && !finder.contains(e.target)) closeSearch(); };
  document.addEventListener("click",outsideSearch);
  document.addEventListener("focusin",outsideSearch);
  $("show-detail").onclick=()=>{$("profile").focus();$("profile").scrollIntoView({block:"start"});};
  $("filter").onchange=()=>loadLog();
  $("older").onclick=()=>loadLog(true);
  tabs.forEach(button=>button.onclick=()=>navigate(button.dataset.view));
  window.addEventListener("popstate",()=>{
    const p = new URLSearchParams(location.search);
    selected=p.get("member")||"coordinator";
    if (!members.has(selected)) selected="coordinator";
    navigate(tabs.some(t=>t.dataset.view===p.get("view"))?p.get("view"):"team",false);
  });
  document.addEventListener("visibilitychange",()=>{if (!document.hidden) refresh(true);});
  client.activate();
})();
